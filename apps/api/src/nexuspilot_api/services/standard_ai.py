"""Serve stateless text requests through the existing registry and durable model attempts."""

import asyncio
import json
from contextlib import aclosing
from time import time

from anyio import CancelScope
from fastapi import HTTPException
from nexuspilot_models.contracts import StreamEventType
from sqlalchemy import update

from nexuspilot_api.features.identity.models.platform_access import ApplicationAccessPolicy
from nexuspilot_api.features.identity.services.application_usage import bind_access
from nexuspilot_api.features.memory.services.standard_generation import (
    proposal_request,
    standard_suggestions,
)
from nexuspilot_api.models import LlmRun
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.models.enums import RunStatus
from nexuspilot_api.schemas.responses import ResponsesResult
from nexuspilot_api.services.application_tools import public_capabilities
from nexuspilot_api.services.prompt_catalog_service import list_model_directory


async def available_models(db, registry, identity):
    """Use only an enabled registration with a live provider and an allowed capability snapshot."""
    entries = await list_model_directory(
        db,
        registry,
        requires_streaming=False,
        requires_structured_output=False,
        requires_tools=False,
        requires_vision=False,
    )
    models = {
        f"{item.provider.value}/{item.model_identifier}": item
        for item in entries
        if item.selectable
    }
    if identity.models is not None:
        models = {name: models[name] for name in identity.models if name in models}
    if models:
        default = next(iter(models.values()))
        models["nexus-chat"] = default
        policy = (
            await db.get(ApplicationAccessPolicy, identity.application_id, populate_existing=True)
            if identity.application_id
            else None
        )
        if (
            not identity.application_id or (policy and policy.public_ai_enabled)
        ) and "memory.generate" in public_capabilities("standard"):
            models["nexus-memory"] = default
    return models


async def new_request(service, identity, body):
    """Persist an isolated request without native prompts, external mapping or workspace tools."""
    db = service.db_session
    route = (await available_models(db, service.registry, identity)).get(body.model)
    if not route:
        raise HTTPException(404, "Unavailable model")
    suggestions = body.model == "nexus-memory"
    if body.stream and (suggestions or not route.supports_streaming):
        raise HTTPException(400, "Streaming unavailable")
    run = LlmRun(
        user_id=identity.owner_id,
        user_request=body.messages[-1].content,
        run_type="standard_ai",
        status=RunStatus.RUNNING,
        started_at=utc_now(),
    )
    db.add(run)
    await db.flush()
    versions = {}
    if suggestions:
        capability = public_capabilities("standard")["memory.generate"]
        versions[capability.name] = capability.version
    await bind_access(
        db, run, interface="standard", application_id=identity.application_id, versions=versions
    )
    payload = body.to_invocation(run.run_id, route)
    if suggestions:
        payload = proposal_request(payload)
    await db.commit()
    return payload


async def finish_request(db, run_id, status):
    """Publish exactly one terminal state and preserve cancellation if it already won."""
    with CancelScope(shield=True):
        await db.rollback()
        await db.execute(
            update(LlmRun)
            .where(LlmRun.run_id == run_id, LlmRun.status == RunStatus.RUNNING)
            .values(status=status, completed_at=utc_now())
        )
        await db.commit()


def usage(result):
    """Never invent a zero token count for a provider with incomplete accounting."""
    inputs, outputs = result.usage.input_tokens, result.usage.output_tokens
    if inputs is None or outputs is None:
        return None
    return {"prompt_tokens": inputs, "completion_tokens": outputs, "total_tokens": inputs + outputs}


def finish_reason(result):
    """Do not project unexpected model tool requests as successful text."""
    if (
        result.tool_calls
        or not result.output_text
        or result.finish_reason not in {"stop", "length", "content_filter"}
    ):
        raise HTTPException(502, "Invalid text result")
    return result.finish_reason


def envelope(body, payload):
    """Use one stable, non-secret response ID for all chunks of this request."""
    return {
        "id": "chatcmpl-" + payload.run_id,
        "created": int(time()),
        "model": body.model,
        "object": "chat.completion.chunk" if body.stream else "chat.completion",
    }


async def complete(service, payload, body):
    """Commit normalized results using the existing provider and audit service."""
    status = RunStatus.FAILED
    try:
        suggesting = body.model == "nexus-memory"
        result = await service.generate(
            payload, request_type="standard_memory" if suggesting else "standard_chat"
        )
        reason = finish_reason(result)
        text = result.output_text
        if suggesting:
            text = await standard_suggestions(body, result)
        status = RunStatus.COMPLETED
        return {
            **envelope(body, payload),
            "usage": usage(result),
            "choices": [
                {
                    "index": 0,
                    "finish_reason": reason,
                    "message": {"role": "assistant", "content": text},
                }
            ],
        }
    except asyncio.CancelledError:
        status = RunStatus.CANCELLED
        raise
    finally:
        await finish_request(service.db_session, payload.run_id, status)


def event(value):
    """Encode a single SSE frame without upstream request bodies or reasoning."""
    return "data: " + json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n\n"


async def stream_completion(service, payload, body, factory):
    """Own the session across the preflight read and all chunks, past FastAPI teardown."""
    from nexuspilot_api.services.model_response_service import ModelInvocationService

    async with factory() as db:
        invocation = ModelInvocationService(
            registry=service.registry,
            prices=service.prices,
            storage=service.storage,
            db_session=db,
            settings=service.settings,
        )
        async with aclosing(_stream_frames(invocation, payload, body)) as frames:
            async for frame in frames:
                yield frame


async def _stream_frames(service, payload, body):
    """Delay HTTP success until public text exists and never append DONE to failed streams."""
    base = envelope(body, payload)
    sent = ""
    status = RunStatus.FAILED

    def chunk(delta, reason=None):
        """Serialize exactly one normalized public choice."""
        return event({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]})

    try:
        async with aclosing(
            service.stream(payload, record_events=False, request_type="standard_stream")
        ) as events:
            async for entry in events:
                if entry.type == StreamEventType.TEXT_DELTA:
                    delta = entry.data.get("delta", "")
                    if delta:
                        if not sent:
                            yield chunk({"role": "assistant"})
                        sent += delta
                        yield chunk({"content": delta})
                elif entry.type in {StreamEventType.FAILED, StreamEventType.TOOL_CALL_DELTA}:
                    raise HTTPException(502, "Model stream failed")
                elif entry.type == StreamEventType.COMPLETED:
                    result = ResponsesResult.model_validate(entry.data["response"])
                    reason = finish_reason(result)
                    if not result.output_text.startswith(sent):
                        raise HTTPException(502, "Inconsistent final response")
                    if not sent:
                        yield chunk({"role": "assistant"})
                    if tail := result.output_text[len(sent) :]:
                        yield chunk({"content": tail})
                    status = RunStatus.COMPLETED
                    await finish_request(service.db_session, payload.run_id, status)
                    yield chunk({}, reason)
                    if body.stream_options and body.stream_options.include_usage:
                        yield event({**base, "choices": [], "usage": usage(result)})
                    yield "data: [DONE]\n\n"
                    return
            raise HTTPException(502, "Stream ended without completion")
    except (asyncio.CancelledError, GeneratorExit):
        if status != RunStatus.COMPLETED:
            status = RunStatus.CANCELLED
        raise
    finally:
        if status != RunStatus.COMPLETED:
            await finish_request(service.db_session, payload.run_id, status)
