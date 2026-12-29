"""Reconcile lost model calls only after the execution owner has been fenced."""

import asyncio
import logging

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexuspilot_api.models import (
    AgentWorkflowStatus,
    AttemptStatus,
    LlmAgentWorkflowExecution,
    LlmModelAttempt,
    LlmRun,
    RunStatus,
)
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.models.quick_response import QuickResponseExecution

logger = logging.getLogger(__name__)


def quick_attempt_scope(execution_id: str, request_key: str):
    """Match both the original quick-response contract and automatic tool rounds."""
    attempt = LlmModelAttempt
    return and_(
        attempt.task_id.is_(None),
        or_(
            attempt.request_key == request_key,
            attempt.request_key.startswith(f"quick:{execution_id}:round:", autoescape=True),
        ),
    )


async def close_interrupted_attempts(
    db: AsyncSession,
    run_id: str,
    execution_id: str,
    *,
    quick_request_key: str | None = None,
) -> int:
    """Release only this execution's STARTED slots in the caller's locked transaction.

    Call after exclusive takeover or independently verified loss of the owner. Age,
    client disconnect and cancellation alone are not proof. A quick request can
    use its submission key or a server-owned round key; Agent keys include the
    workflow ID. Keep all receipts, partial usage, reservations and object links.
    """
    attempt = LlmModelAttempt
    if quick_request_key is None:
        owned = attempt.request_key.startswith(f"agent:{execution_id}:", autoescape=True)
    else:
        owned = quick_attempt_scope(execution_id, quick_request_key)
    result = await db.execute(
        update(attempt)
        .where(attempt.run_id == run_id, attempt.status == AttemptStatus.STARTED, owned)
        .values(
            status=AttemptStatus.OUTCOME_UNKNOWN,
            completed_at=utc_now(),
            error_code="provider_outcome_unknown",
            error_message=(
                "The executor was lost before a final provider result was recorded. "
                "Outcome and billing are unconfirmed; the request was not replayed."
            ),
        )
        .execution_options(synchronize_session=False)
    )
    return result.rowcount


async def reconcile_interrupted_executions(factory) -> int:
    """Close expired inline calls and terminal owners no longer eligible for Worker takeover.

    Never infer process loss from attempt age. Only a recorded, expired lease is
    eligible. Recheck under the owner lock before writing; use one outer transaction
    per execution since workflow finalization also commits node and child events.
    """
    w = LlmAgentWorkflowExecution
    q = QuickResponseExecution
    a = LlmModelAttempt
    expired = and_(
        w.execution_owner.is_not(None),
        w.execution_lease_version > 0,
        w.execution_lease_expires_at <= func.current_timestamp(),
        or_(
            and_(
                w.execution_backend == "inline",
                w.execution_owner.startswith("inline-"),
                w.status == AgentWorkflowStatus.RUNNING,
            ),
            w.status.in_(
                [
                    AgentWorkflowStatus.OUTCOME_UNKNOWN,
                    AgentWorkflowStatus.FAILED,
                    AgentWorkflowStatus.CANCELLED,
                ]
            ),
        ),
    )
    lost_inline_quick = and_(q.status == "running", q.execution_owner.startswith("inline-quick-"))
    expired_quick = and_(
        q.execution_owner.is_not(None),
        q.lease_version > 0,
        q.lease_expires_at <= func.current_timestamp(),
        or_(lost_inline_quick, q.status.in_(["failed", "cancelled", "outcome_unknown"])),
    )
    async with factory() as db:
        workflows = list(
            await db.scalars(
                select(w.workflow_execution_id)
                .where(
                    expired,
                    exists().where(
                        a.run_id == w.run_id,
                        a.status == AttemptStatus.STARTED,
                        a.request_key.startswith("agent:" + w.workflow_execution_id + ":"),
                    ),
                )
                .limit(16)
            )
        )
        quick = list(
            await db.scalars(
                select(q.response_execution_id)
                .where(
                    expired_quick,
                    or_(
                        lost_inline_quick,
                        exists().where(
                            a.run_id == q.run_id,
                            a.status == AttemptStatus.STARTED,
                            a.task_id.is_(None),
                            or_(
                                a.request_key == q.request_key,
                                a.request_key.startswith(
                                    "quick:" + q.response_execution_id + ":round:"
                                ),
                            ),
                        ),
                    ),
                )
                .limit(16)
            )
        )
        engine = db.bind
    from nexuspilot_api.services.standard_ownership import reconcile_standard_executions

    closed = await reconcile_standard_executions(factory)
    for identity in workflows:
        async with (
            engine.begin() as connection,
            factory(bind=connection, join_transaction_mode="create_savepoint") as db,
        ):
            row = (
                await db.execute(
                    select(w.run_id, w.status)
                    .where(w.workflow_execution_id == identity, expired)
                    .with_for_update()
                )
            ).first()
            if row is None:
                continue
            count = await close_interrupted_attempts(db, row.run_id, identity)
            if count and row.status == AgentWorkflowStatus.RUNNING:
                await _stop_lost_inline(db, identity)
            await db.commit()
            closed += count
    for identity in quick:
        async with factory() as db:
            row = await db.scalar(
                select(q)
                .where(q.response_execution_id == identity, expired_quick)
                .with_for_update()
            )
            if row:
                closed += await close_interrupted_attempts(
                    db, row.run_id, identity, quick_request_key=row.request_key
                )
                if row.status == "running":
                    # Only an expired inline lease reaches this branch. Independent worker
                    # claims remain recoverable by the normal checkpoint consumer.
                    run = await db.scalar(
                        select(LlmRun).where(LlmRun.run_id == row.run_id).with_for_update()
                    )
                    cancelled = run.status in {RunStatus.CANCEL_REQUESTED, RunStatus.CANCELLED}
                    row.status = "cancelled" if cancelled else "outcome_unknown"
                    if run.status in {
                        RunStatus.PENDING,
                        RunStatus.RUNNING,
                        RunStatus.CANCEL_REQUESTED,
                    }:
                        run.status = RunStatus.CANCELLED if cancelled else RunStatus.FAILED
                        run.completed_at = utc_now()
                await db.commit()
    return closed


async def _stop_lost_inline(db, workflow_id: str) -> None:
    """Finalize an expired inline workflow through normal event and task accounting only."""
    from nexuspilot_api.features.agent_runtime.schemas.agent_workflows import WorkflowErrorRead
    from nexuspilot_api.features.agent_runtime.services.workflow_definition_registry import (
        DEFAULT_WORKFLOW_DEFINITION_REGISTRY,
    )
    from nexuspilot_api.features.agent_runtime.services.workflow_execution_service import (
        load_execution_workflow,
    )
    from nexuspilot_api.features.agent_runtime.services.workflow_execution_state_service import (
        WorkflowExecutionStateService,
    )

    workflow = await load_execution_workflow(db, workflow_id)
    state = WorkflowExecutionStateService(
        db_session=db, workflow_definitions=DEFAULT_WORKFLOW_DEFINITION_REGISTRY
    )
    status = await db.scalar(
        select(LlmRun.status).where(LlmRun.run_id == workflow.run_id).with_for_update()
    )
    error = WorkflowErrorRead(
        error_code="agent_provider_outcome_unknown",
        error_type="execution_recovery",
        public_message="执行者已失联，无法确认供应商最终结果，未重新发起调用。",
        is_retryable=False,
        outcome_is_known=False,
    )
    if status in {RunStatus.CANCEL_REQUESTED, RunStatus.CANCELLED}:
        await state.cancel_workflow(workflow, error=error)
    elif status == RunStatus.RUNNING:
        await state.fail_workflow(workflow, error=error)


async def monitor_interrupted_executions(factory) -> None:
    """Check small batches independently of model routing, event replay and user requests."""
    while True:
        await asyncio.sleep(30)
        try:
            await reconcile_interrupted_executions(factory)
        except Exception:
            # A database/storage outage is not a successful recovery. Retry next pass
            # without logging SQL values or private evidence from the failed read.
            logger.error("Could not reconcile expired model executions; will retry.")
