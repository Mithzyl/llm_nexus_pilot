"""Correlate stored Run, route, attempt and tool metadata without loading conversation bodies."""

from datetime import UTC

from sqlalchemy import case, exists, func, select

from nexuspilot_api.core.errors import ResourceNotFoundError
from nexuspilot_api.features.identity.models.applications import (
    ApplicationUserMapping,
    RunApplicationContext,
)
from nexuspilot_api.features.identity.models.platform_access import RunApiAccess
from nexuspilot_api.models import (
    AttemptStatus,
    RunStatus,
)
from nexuspilot_api.models import (
    LlmAgentWorkflowExecution as Workflow,
)
from nexuspilot_api.models import (
    LlmModelAttempt as Attempt,
)
from nexuspilot_api.models import (
    LlmModelToolCall as Tool,
)
from nexuspilot_api.models import (
    LlmRun as Run,
)
from nexuspilot_api.models import (
    LlmRunModelRoute as Route,
)
from nexuspilot_api.models.operations import StandardExecution
from nexuspilot_api.models.quick_response import QuickResponseExecution as Quick


def _with_times(row):
    """Return UTC timestamps and preserve unknown intervals as missing."""
    result = dict(row)
    for field in ("created_at", "started_at", "completed_at"):
        if result.get(field):
            result[field] = result[field].replace(tzinfo=UTC)
    if "started_at" in result and "completed_at" in result:
        start, end = result["started_at"], result["completed_at"]
        result["elapsed_ms"] = int((end - start).total_seconds() * 1000) if start and end else None
    return result


def _attempts(condition):
    """Filter on the physical calls of this exact Run, independent of its final status."""
    return exists().where(Attempt.run_id == Run.run_id, condition)


async def run_page(db, *, source=None, status=None, run_id=None, offset=0, limit=20):
    """Page one row per Run using pinned access; never trust caller-defined run_type as origin."""
    origin = case(
        (RunApiAccess.interface == "standard", "standard"),
        (RunApiAccess.interface == "ecosystem", "app"),
        (RunApplicationContext.run_id.is_not(None), "app"),
        (StandardExecution.entry_point == "standalone", "standalone"),
        (Workflow.run_id.is_not(None), "agent"),
        (Quick.run_id.is_not(None), "quick"),
        else_="other",
    )
    unknown = _attempts(Attempt.status == AttemptStatus.OUTCOME_UNKNOWN)
    active = _attempts(Attempt.status == AttemptStatus.STARTED)
    count = select(func.count()).where(Attempt.run_id == Run.run_id).scalar_subquery()
    tools = (
        select(func.count())
        .select_from(Attempt)
        .join(Tool, Tool.attempt_id == Attempt.attempt_id)
        .where(Attempt.run_id == Run.run_id)
        .scalar_subquery()
    )
    query = (
        select(
            Run.run_id,
            Run.status,
            Run.created_at,
            Run.started_at,
            Run.completed_at,
            origin.label("source"),
            func.coalesce(RunApiAccess.application_id, ApplicationUserMapping.application_id).label(
                "application_id"
            ),
            Workflow.workflow_execution_id,
            Workflow.status.label("workflow_status"),
            Quick.status.label("quick_status"),
            Route.target,
            Route.pool_id,
            Route.pool_version,
            Route.rejected_attempt_id,
            StandardExecution.interruption,
            count.label("attempt_count"),
            tools.label("tool_count"),
            unknown.label("has_unknown"),
            active.label("has_active"),
        )
        .select_from(Run)
        .outerjoin(RunApiAccess, RunApiAccess.run_id == Run.run_id)
        .outerjoin(RunApplicationContext, RunApplicationContext.run_id == Run.run_id)
        .outerjoin(
            ApplicationUserMapping,
            RunApplicationContext.mapping_id == ApplicationUserMapping.mapping_id,
        )
        .outerjoin(Workflow, Workflow.run_id == Run.run_id)
        .outerjoin(Quick, Quick.run_id == Run.run_id)
        .outerjoin(Route, Route.run_id == Run.run_id)
        .outerjoin(StandardExecution, StandardExecution.run_id == Run.run_id)
        .order_by(Run.created_at.desc(), Run.run_id.desc())
    )
    if run_id:
        query = query.where(Run.run_id == run_id)
    if source:
        query = query.where(origin == source)
    if status == "unknown":
        query = query.where(unknown)
    elif status == "active_call":
        query = query.where(active)
    elif status:
        query = query.where(Run.status == RunStatus(status))
    rows = (await db.execute(query.offset(offset).limit(limit + 1))).mappings().all()
    return {"items": [_with_times(r) for r in rows[:limit]], "has_more": len(rows) > limit}


async def run_details(db, run_id, *, offset=0, limit=50):
    """Show a confirmed rejection before its replacement even for equal SQL timestamps."""
    runs = await run_page(db, run_id=run_id, limit=1)
    if not runs["items"]:
        raise ResourceNotFoundError("Run")
    row = runs["items"][0]
    decisions = await db.scalar(select(Route.decisions_json).where(Route.run_id == run_id))
    attempts = await db.execute(
        select(
            Attempt.attempt_id,
            Attempt.provider,
            Attempt.model,
            Attempt.status,
            Attempt.input_tokens,
            Attempt.output_tokens,
            Attempt.estimated_cost,
            Attempt.error_code,
            Attempt.started_at,
            Attempt.completed_at,
        )
        .where(Attempt.run_id == run_id)
        .order_by(
            Attempt.started_at,
            case((Attempt.attempt_id == row["rejected_attempt_id"], 0), else_=1),
            Attempt.completed_at.is_(None),
            Attempt.completed_at,
            Attempt.attempt_id,
        )
        .offset(offset)
        .limit(limit)
    )
    tools = await db.execute(
        select(
            Tool.tool_call_id,
            Tool.attempt_id,
            Tool.tool_name,
            Tool.status,
            Tool.started_at,
            Tool.completed_at,
        )
        .join(Attempt, Attempt.attempt_id == Tool.attempt_id)
        .where(Attempt.run_id == run_id)
        .order_by(Tool.started_at, Tool.tool_call_id)
        .offset(offset)
        .limit(limit)
    )
    return {
        **row,
        "decisions": [
            {key: d.get(key) for key in ("selected", "eligible", "excluded", "reason")}
            for d in decisions or []
        ],
        "attempts": [_with_times(a) for a in attempts.mappings()],
        "tools": [_with_times(t) for t in tools.mappings()],
        "has_more": max(row["attempt_count"], row["tool_count"]) > offset + limit,
    }
