"""Single-owner standard AI calls. Losing the lease permits accounting, never redispatch."""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexuspilot_api.features.identity.models.platform_access import RunApiAccess
from nexuspilot_api.models import (
    AttemptStatus,
    LlmModelAttempt,
    LlmRun,
    LlmRunModelRoute,
    RunStatus,
)
from nexuspilot_api.models.base import new_id, utc_now
from nexuspilot_api.models.operations import StandardExecution as Lease

LEASE_SECONDS = 60
RENEW_SECONDS = 10
logger = logging.getLogger(__name__)


async def register_standard_execution(db, payload):
    """Persist an unguessable owner in the Run transaction, never in the public request."""
    now = await db.scalar(select(func.current_timestamp()))
    payload._standard_owner = new_id()
    db.add(
        Lease(
            run_id=payload.run_id,
            owner=payload._standard_owner,
            expires_at=now + timedelta(seconds=LEASE_SECONDS),
        )
    )


def live(run_id, owner):
    """Use database time for all guards; an expired execution cannot revive itself."""
    return (
        Lease.run_id == run_id,
        Lease.owner == owner,
        Lease.closed_at.is_(None),
        Lease.expires_at > func.current_timestamp(),
    )


async def verify_standard_claim(db):
    """Fence commits including late provider failures, successful responses and failover."""
    claim = db.info.get("standard_claim")
    if not claim:
        return
    with db.no_autoflush:
        valid = await AsyncSession.scalar(
            db, select(Lease.run_id).where(*live(*claim)).with_for_update()
        )
    if not valid:
        await db.rollback()
        raise HTTPException(503, "Standard request ownership expired")


async def bind_standard_attempt(db, payload, attempt_id):
    """Advance the single slot only after the existing failover policy accepted a rejection."""
    claim = db.info.get("standard_claim")
    if claim != (payload.run_id, payload._standard_owner):
        raise HTTPException(503, "Missing standard request ownership")
    previous = (
        select(LlmRunModelRoute.rejected_attempt_id)
        .where(LlmRunModelRoute.run_id == payload.run_id)
        .scalar_subquery()
    )
    changed = await db.execute(
        update(Lease)
        .where(*live(*claim), Lease.attempt_id.is_(None) | (Lease.attempt_id == previous))
        .values(attempt_id=attempt_id, dispatch_permitted=False)
        .execution_options(synchronize_session=False)
    )
    if changed.rowcount != 1:
        raise HTTPException(503, "Standard request no longer dispatchable")


async def permit_standard_dispatch(db, attempt_id):
    """Fence the dispatch after all preflight waits; commit before entering provider code."""
    if not attempt_id:
        raise HTTPException(503, "Standard attempt ID required")
    changed = await db.execute(
        update(Lease)
        .where(
            *live(*db.info["standard_claim"]),
            Lease.attempt_id == attempt_id,
            Lease.dispatch_permitted.is_(False),
        )
        .values(dispatch_permitted=True)
        .execution_options(synchronize_session=False)
    )
    if changed.rowcount != 1:
        raise HTTPException(503, "Standard dispatch permission expired")
    await db.commit()


async def renew_standard_claim(factory, claim):
    """Refresh only live leases in an independent, short transaction."""
    async with factory() as db:
        now = await db.scalar(select(func.current_timestamp()))
        changed = await db.execute(
            update(Lease)
            .where(*live(*claim))
            .values(expires_at=now + timedelta(seconds=LEASE_SECONDS))
        )
        await db.commit()
        return changed.rowcount == 1


@asynccontextmanager
async def standard_ownership(db, payload):
    """Keep an idle or streaming HTTP execution alive until delivery or cancellation."""
    claim = (payload.run_id, payload._standard_owner)
    factory = async_sessionmaker(db.bind, expire_on_commit=False)
    db.info["standard_claim"] = claim

    async def heartbeat():
        """A failed heartbeat is not permission to retry the model or extend an expired lease."""
        while True:
            await asyncio.sleep(RENEW_SECONDS)
            try:
                if not await renew_standard_claim(factory, claim):
                    return
            except Exception:
                logger.warning("Standard request renewal failed; will recheck the same owner.")

    task = asyncio.create_task(heartbeat())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        db.info.pop("standard_claim", None)


async def close_standard_execution(db, run_id, *, status=None):
    """Atomically finish a live caller or fence an expired one. No agent or legacy takeover.

    A saved provider response does not prove that a validated public result was delivered.
    Preserve that attempt and fail the interrupted HTTP Run without replaying anything.
    """
    recovering = status is None
    if recovering:
        guards = (
            Lease.run_id == run_id,
            Lease.closed_at.is_(None),
            Lease.expires_at <= func.current_timestamp(),
            exists().where(RunApiAccess.run_id == run_id, RunApiAccess.interface == "standard"),
            exists().where(LlmRun.run_id == run_id, LlmRun.run_type == "standard_ai"),
        )
    else:
        claim = db.info.pop("standard_claim")
        guards = live(*claim)
    closed = await db.execute(
        update(Lease)
        .where(*guards)
        .values(closed_at=func.current_timestamp())
        .execution_options(synchronize_session=False)
    )
    if closed.rowcount != 1:
        await db.rollback()
        if not recovering and status == RunStatus.COMPLETED:
            raise HTTPException(503, "Standard response ownership expired")
        return 0

    lease = await db.get(Lease, run_id, populate_existing=True)
    count = 0
    if lease.attempt_id:
        possible = lease.dispatch_permitted
        changed = await db.execute(
            update(LlmModelAttempt)
            .where(
                LlmModelAttempt.attempt_id == lease.attempt_id,
                LlmModelAttempt.run_id == run_id,
                LlmModelAttempt.task_id.is_(None),
                LlmModelAttempt.request_type.in_(
                    ["standard_chat", "standard_stream", "standard_memory"]
                ),
                LlmModelAttempt.status == AttemptStatus.STARTED,
            )
            .values(
                status=AttemptStatus.OUTCOME_UNKNOWN if possible else AttemptStatus.CANCELLED,
                error_code="provider_outcome_unknown" if possible else "cancelled_before_dispatch",
                completed_at=utc_now(),
            )
            .execution_options(synchronize_session=False)
        )
        count = changed.rowcount
    if recovering:
        lease.interruption = (
            "before_dispatch"
            if not lease.dispatch_permitted
            else "outcome_unknown"
            if count
            else "after_attempt"
        )
    await db.execute(
        update(LlmRun)
        .where(LlmRun.run_id == run_id, LlmRun.status == RunStatus.RUNNING)
        .values(status=status or RunStatus.FAILED, completed_at=utc_now())
    )
    await db.execute(
        update(LlmRun)
        .where(LlmRun.run_id == run_id, LlmRun.status == RunStatus.CANCEL_REQUESTED)
        .values(status=RunStatus.CANCELLED, completed_at=utc_now())
    )
    await db.commit()
    return count


async def reconcile_standard_executions(factory):
    """Competing API processes may select the same bounded batch; only one update can win."""
    async with factory() as db:
        ids = list(
            await db.scalars(
                select(Lease.run_id)
                .where(Lease.closed_at.is_(None), Lease.expires_at <= func.current_timestamp())
                .order_by(Lease.expires_at)
                .limit(32)
            )
        )
    closed = 0
    for run_id in ids:
        async with factory() as db:
            closed += await close_standard_execution(db, run_id)
    return closed
