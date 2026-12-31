"""Provider-neutral model Responses controller."""

from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import StreamingResponse
from nexuspilot_models.contracts import StreamEvent, StreamEventType

from nexuspilot_api.core.dependencies import ModelInvocationServiceDependency
from nexuspilot_api.infrastructure.database import get_database_session_factory
from nexuspilot_api.routers.common import (
    ClosingStream,
    DatabaseSessionDependency,
    ObjectStorageDependency,
)
from nexuspilot_api.schemas.responses import (
    QuickResponseProgress,
    ResponsesRequest,
    ResponsesResult,
)
from nexuspilot_api.services.default_model import resolve_response_model
from nexuspilot_api.services.quick_response_observer import read_quick_progress
from nexuspilot_api.services.response_run_lifecycle import (
    ConversationResponseService,
    generate_standalone,
    stream_standalone,
)

router = APIRouter(tags=["responses"])


def _frame(event: StreamEvent) -> str:
    """Use the same Responses wire format for standalone and existing SSE callers."""
    return f"id: {event.sequence}\nevent: {event.type.value}\ndata: {event.model_dump_json()}\n\n"


@router.get("/runs/{run_id}/quick-response/events")
async def get_quick_response_events(
    run_id: str,
    response: Response,
    db: DatabaseSessionDependency,
    storage: ObjectStorageDependency,
    after_sequence: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
) -> QuickResponseProgress:
    """Read a saved turn without admitting a request, selecting a model or acquiring execution."""
    response.headers["Cache-Control"] = "private, no-store"
    return await read_quick_progress(db, storage, run_id, after_sequence, limit)


@router.post("/responses", response_model=None)
async def post_response(
    payload: ResponsesRequest,
    service: ModelInvocationServiceDependency,
    factory: Annotated[Any, Depends(get_database_session_factory)] = None,
) -> ResponsesResult | StreamingResponse:
    """Keep standalone ownership separate from durable turns and caller-managed steps."""

    if payload.run_lifecycle == "standalone":
        if not payload.stream:
            return await generate_standalone(service, payload)
        events = stream_standalone(service, payload, factory)
        first = await anext(events)  # Reject invalid ownership before sending HTTP 200.

        async def standalone_frames():
            """Close on disconnect and report post-header failures without upstream details."""
            async with aclosing(events):
                last = first
                yield _frame(first)
                try:
                    async for last in events:
                        yield _frame(last)
                except Exception:
                    yield _frame(
                        StreamEvent(
                            type=StreamEventType.FAILED,
                            sequence=last.sequence + 1,
                            run_id=payload.run_id,
                            data={
                                "error": {
                                    "type": "response_interrupted",
                                    "message": "Standalone response interrupted.",
                                }
                            },
                        )
                    )

        return ClosingStream(
            standalone_frames(),
            source=events,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    if (
        payload.stream
        and payload.current_user_message_id
        and payload.idempotency_key
        and not payload.task_id
        and not payload.tools
        and service.db_session.info.get("authorized_user_id")
    ):
        from nexuspilot_api.services.quick_response_observer import observe_quick_response
        from nexuspilot_api.services.quick_response_submission import accept_quick_response

        owner = service.db_session.info.get("authorized_user_id")
        accepted = await accept_quick_response(
            service.db_session, service.storage, owner, payload, registry=service.registry
        )
        if service.settings.workflow_execution_backend == "inline" and accepted.status == "queued":
            from nexuspilot_api.features.agent_runtime.services.workflow_execution_tasks import (
                workflow_execution_tasks,
            )
            from nexuspilot_api.services.quick_response_worker import execute_quick_response

            # Use a fresh session and the same SQL lease as an independent Worker, never the
            # request task. A replayed POST only attaches to the existing execution identity.
            workflow_execution_tasks.start(
                f"quick:{accepted.response_execution_id}",
                execute_quick_response(
                    factory,
                    service.storage,
                    service.registry,
                    service.prices,
                    accepted.response_execution_id,
                    inline=True,
                ),
            )

        async def durable_events():
            """Deliver saved events; closing this HTTP iterator never stops the Worker."""
            async for event in observe_quick_response(
                factory, service.storage, owner, accepted.response_execution_id
            ):
                yield _frame(event)

        return StreamingResponse(
            durable_events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    payload = await resolve_response_model(service.db_session, service.registry, payload)
    service = ConversationResponseService(service)
    if not payload.stream:
        return await service.generate(payload)

    async def event_source() -> AsyncIterator[str]:
        """Serialize provider-neutral stream events using the SSE wire format."""

        async for event in service.stream(payload):
            yield _frame(event)

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
