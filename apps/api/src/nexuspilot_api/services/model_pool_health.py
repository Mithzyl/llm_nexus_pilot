"""Read bounded historical signals without probing a provider or influencing dispatch."""

from datetime import UTC, timedelta
from typing import get_args

from sqlalchemy import and_, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from nexuspilot_api.models import AttemptStatus, LlmModelAttempt
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.schemas.model_pools import HealthReason, MemberHealth

OBSERVATION_WINDOW = timedelta(minutes=15)
ModelTarget = tuple[str, str]


async def recent_model_health(
    db: AsyncSession, targets: list[ModelTarget]
) -> dict[ModelTarget, MemberHealth]:
    """Find one recent, conclusive signal per provider/model in a single bounded query.

    Unknown outcomes, cancellations, and local or input errors do not indicate provider
    health. Only expose allowlisted classifications and timestamps, never per-Run data.
    """
    if not targets:
        return {}
    now = utc_now()
    attempt = LlmModelAttempt
    target = (attempt.provider, attempt.model)
    ranked = (
        select(
            *target,
            attempt.status,
            attempt.error_code,
            attempt.completed_at,
            func.row_number()
            .over(
                partition_by=target,
                order_by=(attempt.completed_at.desc(), attempt.attempt_id.desc()),
            )
            .label("position"),
        )
        .where(
            tuple_(*target).in_(targets),
            attempt.completed_at.between(now - OBSERVATION_WINDOW, now),
            or_(
                attempt.status.in_([AttemptStatus.COMPLETED, AttemptStatus.TIMED_OUT]),
                and_(
                    attempt.status == AttemptStatus.FAILED,
                    attempt.error_code.in_(get_args(HealthReason)),
                ),
            ),
        )
        .subquery()
    )
    rows = await db.execute(select(ranked).where(ranked.c.position == 1))
    observations = {}
    for row in rows:
        success = row.status == AttemptStatus.COMPLETED
        reason = "timeout" if row.status == AttemptStatus.TIMED_OUT else row.error_code
        observations[(row.provider, row.model)] = MemberHealth(
            status="healthy" if success else "degraded",
            reason=None if success else reason,
            observed_at=row.completed_at.replace(tzinfo=UTC),
        )
    return observations
