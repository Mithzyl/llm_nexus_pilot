"""Bounded, metadata-only operations queries. No request/response bodies or live probes."""

from datetime import UTC, timedelta

from sqlalchemy import and_, case, func, select

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.features.identity.models.applications import Application
from nexuspilot_api.features.identity.models.platform_access import (
    ApplicationAccessPolicy,
    ApplicationMember,
)
from nexuspilot_api.features.identity.services.application_keys import delegated_interfaces
from nexuspilot_api.features.identity.services.application_usage import usage_statement
from nexuspilot_api.models import (
    AgentWorkflowStatus,
    AttemptStatus,
    LlmAgentWorkflowExecution,
    LlmModelAttempt,
    LlmRun,
    RunStatus,
)
from nexuspilot_api.models.operations import StandardExecution, WorkerHeartbeat
from nexuspilot_api.models.quick_response import QuickResponseExecution
from nexuspilot_api.services.application_tools import connection_for, eligible_capabilities
from nexuspilot_api.services.model_pool_routing import _active_counts, _traffic_blocker
from nexuspilot_api.services.model_pool_service import read_model_pool
from nexuspilot_api.services.worker_heartbeat import FRESH_SECONDS


async def overview(db):
    """Separate pending Runs from accepted queue items and observations from process claims."""
    now = await db.scalar(select(func.current_timestamp()))
    fresh = now - timedelta(seconds=FRESH_SECONDS)
    pulse = WorkerHeartbeat
    workers, last = (
        await db.execute(
            select(
                func.count(case((and_(pulse.last_seen_at > fresh, pulse.stopped_at.is_(None)), 1))),
                func.max(pulse.last_seen_at),
            )
        )
    ).one()

    async def count(table, *where):
        """Count records in SQL without resolving private bodies from object storage."""
        return await db.scalar(select(func.count()).select_from(table).where(*where))

    q, w = QuickResponseExecution, LlmAgentWorkflowExecution
    settings = get_settings()
    return {
        "observed_at": now.replace(tzinfo=UTC),
        "environment": settings.environment,
        "backend": settings.workflow_execution_backend,
        "worker_count": workers,
        "worker_last_seen": last.replace(tzinfo=UTC) if last else None,
        "worker_window_seconds": FRESH_SECONDS,
        "default_pool": settings.default_model_pool,
        "queued": await count(q, q.status == "queued")
        + await count(w, w.status == AgentWorkflowStatus.PENDING, w.execution_backend == "worker"),
        "running": await count(LlmRun, LlmRun.status == RunStatus.RUNNING),
        "active_calls": await count(
            LlmModelAttempt, LlmModelAttempt.status == AttemptStatus.STARTED
        ),
        "unknown_calls": await count(
            LlmModelAttempt, LlmModelAttempt.status == AttemptStatus.OUTCOME_UNKNOWN
        ),
        "expired_standard": await count(
            StandardExecution,
            StandardExecution.entry_point == "standard",
            StandardExecution.closed_at.is_(None),
            StandardExecution.expires_at <= now,
        ),
        "expired_standalone": await count(
            StandardExecution,
            StandardExecution.entry_point == "standalone",
            StandardExecution.closed_at.is_(None),
            StandardExecution.expires_at <= now,
        ),
    }


async def pool_diagnostics(db, registry, pool_id):
    """Show the same registered targets, capacity counts and cooldown as new admissions."""
    pool = await read_model_pool(db, registry, pool_id)
    keys = [(m.provider, m.model_identifier) for m in pool.members]
    active = await _active_counts(db, keys)
    settings = get_settings()
    members = []
    for member, key in zip(pool.members, keys, strict=True):
        used = active.get(key, 0)
        reasons = list(member.blocked_reasons)
        if not pool.enabled or not member.enabled:
            reasons.append("disabled")
        if member.provider not in settings.model_pool_allowed_providers:
            reasons.append("egress_denied")
        blocker = _traffic_blocker(member.health, used, member.max_concurrency)
        if blocker:
            reasons.append(blocker)
        members.append(
            {
                **member.model_dump(),
                "active": used,
                "blocked_reasons": reasons,
                "cooldown_until": (
                    member.health.observed_at
                    + timedelta(seconds=settings.model_pool_cooldown_seconds)
                    if blocker == "cooldown"
                    else None
                ),
            }
        )
    return {**pool.model_dump(), "members": members}


async def application_page(db, offset, limit):
    """Report policies and quota, never the key inventory, emails or external user IDs."""
    rows = list(
        await db.scalars(
            select(Application).order_by(Application.application_id).offset(offset).limit(limit + 1)
        )
    )
    items = []
    for app in rows[:limit]:
        app_id = app.application_id
        policy = await db.get(ApplicationAccessPolicy, app_id)
        owners = await db.scalars(
            select(ApplicationMember.user_id)
            .where(
                ApplicationMember.application_id == app_id,
                ApplicationMember.role == "owner",
                ApplicationMember.revoked_at.is_(None),
            )
            .order_by(ApplicationMember.user_id)
        )
        config = await connection_for(db, app_id)
        usage = (await db.execute(usage_statement(app_id))).mappings().one()
        items.append(
            {
                "application_id": app_id,
                "enabled": app.is_enabled,
                "owners": list(owners),
                "models": policy.models if policy else None,
                "interfaces": delegated_interfaces(policy) if policy else None,
                "capabilities": sorted(eligible_capabilities(app_id, config)),
                "requests_per_minute": policy.requests_per_minute if policy else None,
                "token_limit": policy.token_limit if policy else None,
                "usage": dict(usage),
            }
        )
    return {"items": items, "has_more": len(rows) > limit}
