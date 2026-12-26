"""Observe persisted quick-turn events without owning or cancelling their execution."""

import asyncio

from nexuspilot_models.contracts import StreamEvent, StreamEventType
from sqlalchemy import func, select

from nexuspilot_api.core.errors import ResourceNotFoundError
from nexuspilot_api.models import LlmModelAttempt, LlmModelToolCall
from nexuspilot_api.models.quick_response import QuickResponseEvent, QuickResponseExecution
from nexuspilot_api.schemas.responses import QuickResponseFragment, QuickResponseProgress
from nexuspilot_api.services.quick_response_submission import read_request


async def read_quick_progress(db, storage, run_id, after_sequence, limit):
    """Project an owned whole-turn log, not the potentially incomplete first Attempt log.

    A cursor covers non-text events too, so reasoning/tool-only pages cannot stall a reader.
    Only the original submission stream may carry reasoning presentations or the full result.
    """
    row = await db.scalar(
        select(QuickResponseExecution).where(
            QuickResponseExecution.run_id == run_id,
            QuickResponseExecution.owner_user_id == db.info.get("authorized_user_id"),
        )
    )
    if row is None:
        raise ResourceNotFoundError("Response")
    execution_id = row.response_execution_id
    events = list(
        await db.scalars(
            select(QuickResponseEvent)
            .where(
                QuickResponseEvent.response_execution_id == execution_id,
                QuickResponseEvent.sequence > after_sequence,
            )
            .order_by(QuickResponseEvent.sequence)
            .limit(limit + 1)
        )
    )
    tool_count = await db.scalar(
        select(func.count())
        .select_from(LlmModelToolCall)
        .join(LlmModelAttempt, LlmModelAttempt.attempt_id == LlmModelToolCall.attempt_id)
        .where(LlmModelAttempt.run_id == run_id)
    )
    items = []
    for item in events[:limit]:
        event = StreamEvent.model_validate(await read_request(storage, item.body_uri))
        if event.sequence != item.sequence or event.run_id not in (None, run_id):
            raise ValueError("Saved quick event identity mismatch")
        source = event.data.get("source_attempt_id") or event.response_id
        items.append(
            QuickResponseFragment(
                sequence=item.sequence,
                attempt_id=source,
                tool_boundary=event.type == StreamEventType.TOOL_PROGRESS,
                text_delta=event.data.get("delta")
                if event.type == StreamEventType.TEXT_DELTA
                else None,
            )
        )
    return QuickResponseProgress(
        run_id=run_id,
        response_execution_id=execution_id,
        status=row.status,
        tool_call_count=tool_count,
        items=items,
        has_more=len(events) > limit,
        through_sequence=items[-1].sequence if items else after_sequence,
    )


async def observe_quick_response(factory, storage, owner, execution_id, *, after_sequence=0):
    """Replay committed events in order, then observe new ones in short read transactions.

    A disconnected observer has no execution reference to cancel. Ownership is
    checked on every read before an event body is opened.
    """
    cursor = after_sequence
    while True:
        async with factory() as db:
            row = await db.scalar(
                select(QuickResponseExecution).where(
                    QuickResponseExecution.response_execution_id == execution_id,
                    QuickResponseExecution.owner_user_id == owner,
                )
            )
            if row is None:
                raise ResourceNotFoundError("Response")
            status = row.status
            events = list(
                await db.scalars(
                    select(QuickResponseEvent)
                    .where(
                        QuickResponseEvent.response_execution_id == execution_id,
                        QuickResponseEvent.sequence > cursor,
                    )
                    .order_by(QuickResponseEvent.sequence)
                    .limit(100)
                )
            )
        for item in events:
            event = StreamEvent.model_validate(await read_request(storage, item.body_uri))
            cursor = item.sequence
            yield event
            if event.type in {StreamEventType.COMPLETED, StreamEventType.FAILED}:
                return
        if len(events) == 100:
            continue
        if status not in {"queued", "running", "waiting_for_input"}:
            yield StreamEvent(
                type=StreamEventType.FAILED,
                sequence=cursor + 1,
                data={"error": {"code": status, "message": "本次执行已结束，请查看运行状态。"}},
            )
            return
        await asyncio.sleep(0.25)
