"""Database-owned execution leases and commit fencing, independent of message delivery."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexuspilot_api.core.errors import ResourceConflictError
from nexuspilot_api.models import AgentWorkflowStatus, LlmAgentWorkflowExecution, new_id
from nexuspilot_api.services.model_attempt_recovery import close_interrupted_attempts


@dataclass(frozen=True)
class WorkflowClaim:
    """Bind every execution write to a single database-assigned ownership version."""

    workflow_id: str
    owner: str
    version: int


@asynccontextmanager
async def inline_ownership(db, factory, workflow):
    """Lease a new inline runner without enabling Worker checkpoints or redispatch.

    Repeated HTTP requests are observers and never enter this path. A lost
    heartbeat stops local execution; the transaction fence rejects stale writes.
    """
    if workflow.execution_backend != "inline":
        yield
        return
    claim = WorkflowClaim(workflow.workflow_execution_id, f"inline-{new_id()}", 1)
    now = await db.scalar(select(func.current_timestamp()))
    w = LlmAgentWorkflowExecution
    acquired = await db.execute(
        update(w)
        .where(
            w.workflow_execution_id == claim.workflow_id,
            w.execution_backend == "inline",
            w.status == AgentWorkflowStatus.RUNNING,
            w.execution_owner.is_(None),
            w.execution_lease_version == 0,
        )
        .values(
            execution_owner=claim.owner,
            execution_lease_version=claim.version,
            execution_lease_expires_at=now + timedelta(seconds=60),
        )
    )
    if acquired.rowcount != 1:
        await db.rollback()
        raise ResourceConflictError("Inline workflow is no longer available")
    await db.commit()
    db.info["inline_execution_claim"] = claim
    runner = asyncio.current_task()

    async def renew():
        """Keep a slow but active provider call protected even when it emits no text."""
        try:
            while True:
                await asyncio.sleep(10)
                if not await renew_claim(factory, claim):
                    runner.cancel()
                    return
        except Exception:
            runner.cancel()
            raise

    heartbeat = asyncio.create_task(renew())
    try:
        yield
    finally:
        heartbeat.cancel()
        await asyncio.gather(heartbeat, return_exceptions=True)
        db.info.pop("inline_execution_claim", None)


async def claim_workflow(factory, workflow_id, owner, lease_seconds=60):
    """Replace an expired owner and close its unresolved calls in the same transaction."""
    if not owner or len(owner) > 128 or not 5 <= lease_seconds <= 300:
        raise ValueError("Invalid worker lease parameters")
    async with factory() as db:
        # Read columns only: ownership does not require loading private request objects.
        result = await AsyncSession.execute(db, select(
            LlmAgentWorkflowExecution.run_id,
            LlmAgentWorkflowExecution.status,
            LlmAgentWorkflowExecution.execution_backend,
            LlmAgentWorkflowExecution.execution_lease_version,
            LlmAgentWorkflowExecution.execution_lease_expires_at,
        ).where(LlmAgentWorkflowExecution.workflow_execution_id == workflow_id).with_for_update())
        row = result.first()
        now = await AsyncSession.scalar(db, select(func.current_timestamp()))
        if row is None or row.execution_backend != "worker" or row.status not in {
            AgentWorkflowStatus.PENDING, AgentWorkflowStatus.RUNNING,
        }:
            return None
        expiry = row.execution_lease_expires_at
        if expiry and expiry.replace(tzinfo=None) > now.replace(tzinfo=None):
            return None
        version = row.execution_lease_version + 1
        await AsyncSession.execute(db, update(LlmAgentWorkflowExecution).where(
            LlmAgentWorkflowExecution.workflow_execution_id == workflow_id,
        ).values(execution_owner=owner, execution_lease_version=version,
                 execution_lease_expires_at=now + timedelta(seconds=lease_seconds),
                 status=AgentWorkflowStatus.RUNNING))
        if expiry is not None and row.execution_lease_version > 0:
            await close_interrupted_attempts(db, row.run_id, workflow_id)
        await db.commit()
        return WorkflowClaim(workflow_id, owner, version)


async def verify_execution_claim(db):
    """Fence either execution backend under the row lock; do not affect HTTP observers."""
    claim = db.info.get("workflow_execution_claim") or db.info.get("inline_execution_claim")
    if claim is None:
        return
    result = await AsyncSession.execute(db, select(
        LlmAgentWorkflowExecution.workflow_execution_id,
    ).where(
        LlmAgentWorkflowExecution.workflow_execution_id == claim.workflow_id,
        LlmAgentWorkflowExecution.execution_owner == claim.owner,
        LlmAgentWorkflowExecution.execution_lease_version == claim.version,
        LlmAgentWorkflowExecution.execution_lease_expires_at > func.current_timestamp(),
    ).with_for_update())
    if result.first() is None:
        await db.rollback()
        raise ResourceConflictError("Workflow execution ownership expired or changed")


async def renew_claim(factory, claim, lease_seconds=60):
    """Extend only the still-current, unexpired running owner's lease."""
    async with factory() as db:
        now = await AsyncSession.scalar(db, select(func.current_timestamp()))
        result = await AsyncSession.execute(db, update(LlmAgentWorkflowExecution).where(
            LlmAgentWorkflowExecution.workflow_execution_id == claim.workflow_id,
            LlmAgentWorkflowExecution.status == AgentWorkflowStatus.RUNNING,
            LlmAgentWorkflowExecution.execution_owner == claim.owner,
            LlmAgentWorkflowExecution.execution_lease_version == claim.version,
            LlmAgentWorkflowExecution.execution_lease_expires_at > now,
        ).values(execution_lease_expires_at=now + timedelta(seconds=lease_seconds)))
        await db.commit()
        return result.rowcount == 1
