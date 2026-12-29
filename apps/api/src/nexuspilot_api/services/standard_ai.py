"""Serve stateless text requests through the existing registry and durable model attempts."""

import asyncio
import json
from contextlib import aclosing
from time import time

from anyio import CancelScope
from fastapi import HTTPException
from nexuspilot_models.contracts import StreamEventType
from nexuspilot_models.errors import ModelProviderError

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.features.identity.models.platform_access import ApplicationAccessPolicy
from nexuspilot_api.features.identity.services.application_usage import (
    bind_access,
    pin_default_grant,
    require_model_grant,
)
from nexuspilot_api.features.memory.services.standard_generation import (
    proposal_request,
    standard_suggestions,
)
from nexuspilot_api.models import LlmRun
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.models.enums import RunStatus
from nexuspilot_api.schemas.responses import ResponsesResult
from nexuspilot_api.services.application_tools import public_capabilities
from nexuspilot_api.services.default_model import (
    CHAT_ALIASES,
    DEFAULT_MODEL,
    MEMORY_ALIAS,
    model_directory,
    model_name,
    require_default,
)
from nexuspilot_api.services.model_pool_routing import RouteNeeds, bind_pool_route, choose_member
from nexuspilot_api.services.standard_ownership import (
    close_standard_execution,
    register_standard_execution,
    standard_ownership,
)
from nexuspilot_api.services.tool_context import estimate_text_tokens


async def available_models(db, registry, identity):
    """Expose allowed names without reserving a slot or creating a Run."""
    models, _ = await _standard_targets(db, registry, identity)
    return models


async def _standard_targets(db, registry, identity, *, requested=None, needs=None):
    """Filter physical names separately from the optional operator-selected pool.

    Listing hides unavailable aliases. An actual alias request must distinguish an outage
    from a denied legacy grant or a capability the application does not have.
    """
    selected = None
    entries = await model_directory(db, registry)
    models = {
        model_name(item): item
        for item in entries
        if item.selectable and (identity.models is None or model_name(item) in identity.models)
    }
    policy = (
        await db.get(ApplicationAccessPolicy, identity.application_id, populate_existing=True)
        if identity.application_id
        else None
    )
    aliases = list(CHAT_ALIASES)
    if (
        not identity.application_id or (policy and policy.public_ai_enabled)
    ) and "memory.generate" in public_capabilities("standard"):
        aliases.append(MEMORY_ALIAS)
    if get_settings().default_model_pool:
        if requested is None or requested in aliases:
            try:
                selected = await choose_member(
                    db,
                    registry,
                    needs or RouteNeeds(),
                    entries=entries,
                    allowed=None if identity.models == (DEFAULT_MODEL,) else identity.models,
                )
            except (ModelProviderError, HTTPException):
                if requested is not None:
                    raise
            else:
                models.update(dict.fromkeys(aliases, selected.entry))
    elif requested in aliases or any(m.is_default and m.selectable for m in entries):
        default = require_default(entries)
        if identity.models == (DEFAULT_MODEL,) or model_name(default) in models:
            models.update(dict.fromkeys(aliases, default))
        elif requested in aliases:
            raise HTTPException(403, "Default model not approved")
    return models, selected


async def new_request(service, identity, body):
    """Pin a logical target before dispatch, without opening a second App request on failure."""
    db = service.db_session
    needs = RouteNeeds(stream=body.stream)
    if get_settings().default_model_pool and body.model in (*CHAT_ALIASES, MEMORY_ALIAS):
        needs = RouteNeeds(
            stream=body.stream,
            context_tokens=sum(estimate_text_tokens(m.content) + 4 for m in body.messages)
            + (body.max_tokens or body.max_completion_tokens or 1)
            + (256 if body.model == MEMORY_ALIAS else 0),
        )
    routes, selected = await _standard_targets(
        db, service.registry, identity, requested=body.model, needs=needs
    )
    route = routes.get(body.model)
    if not route:
        raise HTTPException(404, "Unavailable model")
    suggestions = body.model == MEMORY_ALIAS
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
    access = await bind_access(
        db, run, interface="standard", application_id=identity.application_id, versions=versions
    )
    if identity.application_id:
        if body.model in CHAT_ALIASES or suggestions:
            pin_default_grant(access, model_name(route))
        policy = await db.get(ApplicationAccessPolicy, identity.application_id)
        require_model_grant(access, policy, model_name(route))
    payload = body.to_invocation(run.run_id, route)
    if selected:
        bind_pool_route(db, run.run_id, selected, needs, "standard")
        payload._pool_routed = True
    if suggestions:
        payload = proposal_request(payload)
    await register_standard_execution(db, payload)
    await db.commit()
    return payload


async def finish_request(db, run_id, status):
    """Publish exactly one terminal state and preserve cancellation if it already won."""
    with CancelScope(shield=True):
        await db.rollback()
        await close_standard_execution(db, run_id, status=status)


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
    """Keep ownership across admission, generation and publishing the validated result."""
    async with standard_ownership(service.db_session, payload):
        return await _complete(service, payload, body)


async def _complete(service, payload, body):
    """Commit normalized results using the existing provider and audit service."""
    status = RunStatus.FAILED
    try:
        suggesting = body.model == MEMORY_ALIAS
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
        async with (
            standard_ownership(db, payload),
            aclosing(_stream_frames(invocation, payload, body)) as frames,
        ):
            async for frame in frames:
                yield frame


async def _stream_frames(service, payload, body):
    """Keep timeout identity on either side of the first text frame without exposing details."""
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
                elif entry.type == StreamEventType.FAILED:
                    kind = entry.data.get("error", {}).get("type", "provider_stream_failed")
                    raise ModelProviderError(kind, "Model stream failed")
                elif entry.type == StreamEventType.TOOL_CALL_DELTA:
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
