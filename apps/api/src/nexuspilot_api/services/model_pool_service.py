"""Maintain operator-owned pool configurations. No request or routing path consults these rows."""

from datetime import UTC

from nexuspilot_models.registry import ProviderRegistry
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.exc import StaleDataError

from nexuspilot_api.core.errors import (
    InvalidRequestError,
    ResourceConflictError,
    ResourceNotFoundError,
)
from nexuspilot_api.models import LlmModelPool, LlmModelPoolMember
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.schemas.model_pools import (
    BlockReason,
    MemberHealth,
    ModelPoolCreate,
    ModelPoolRead,
    ModelPoolSummary,
    ModelPoolUpdate,
    PoolMemberInput,
    PoolMemberRead,
    PoolRequirements,
)
from nexuspilot_api.schemas.prompt_catalog import ModelDirectoryEntryRead
from nexuspilot_api.services.default_model import model_directory
from nexuspilot_api.services.model_pool_health import recent_model_health


def _blocked_reasons(
    entry: ModelDirectoryEntryRead, pool: PoolRequirements, member: PoolRequirements
) -> list[BlockReason]:
    """Intersect directory eligibility with the stricter of the two requirement levels."""
    reasons: list[BlockReason] = []
    if entry.unavailable_reason:
        reasons.append(entry.unavailable_reason)
    if entry.context_window is None:
        if "capability_unknown" not in reasons:
            reasons.append("capability_unknown")
        return reasons
    if entry.context_window < max(pool.min_context_window, member.min_context_window):
        reasons.append("context_window_too_small")
    for capability in ("streaming", "tools", "structured_output", "vision", "caching"):
        required = getattr(pool, f"requires_{capability}") or getattr(
            member, f"requires_{capability}"
        )
        if required and not getattr(entry, f"supports_{capability}"):
            reasons.append(f"{capability}_unsupported")
    return reasons


def _member_inputs(pool: LlmModelPool) -> list[PoolMemberInput]:
    """Restore the editable fields without trusting client-supplied health or capabilities."""
    return [
        PoolMemberInput(
            model_id=m.model_id,
            priority=m.priority,
            enabled=m.enabled,
            max_concurrency=m.max_concurrency,
            requirements=m.requirements_json,
        )
        for m in pool.members
    ]


async def _describe_members(
    db: AsyncSession,
    registry: ProviderRegistry,
    requirements: PoolRequirements,
    members: list[PoolMemberInput],
) -> list[PoolMemberRead]:
    """Resolve stable IDs against local registrations, even for disabled drafts."""
    if not members:
        return []
    entries = {item.model_id: item for item in await model_directory(db, registry)}
    targets = {}
    for member in members:
        if member.model_id in targets:
            raise InvalidRequestError("Duplicate model in pool")
        entry = entries.get(member.model_id)
        if entry is None:
            raise InvalidRequestError("Pool member must reference a registered model")
        targets[member.model_id] = (entry.provider.value, entry.model_identifier)
    health = await recent_model_health(db, list(targets.values()))
    result = []
    for member in sorted(members, key=lambda m: (m.priority, m.model_id)):
        entry = entries[member.model_id]
        target = targets[member.model_id]
        result.append(
            PoolMemberRead(
                **member.model_dump(),
                provider=entry.provider.value,
                model_identifier=entry.model_identifier,
                display_name=entry.display_name,
                catalog_version_id=entry.catalog_version_id,
                blocked_reasons=_blocked_reasons(entry, requirements, member.requirements),
                health=health.get(target, MemberHealth()),
            )
        )
    return result


def _summary(pool: LlmModelPool) -> ModelPoolSummary:
    """Summarize configured enablement, not live availability or permission to invoke."""
    return ModelPoolSummary(
        pool_id=pool.pool_id,
        display_name=pool.display_name,
        enabled=pool.enabled,
        version=pool.version,
        requirements=pool.requirements_json,
        member_count=len(pool.members),
        enabled_member_count=sum(m.enabled for m in pool.members),
        updated_at=pool.updated_at.replace(tzinfo=UTC),
    )


async def list_model_pools(db: AsyncSession, limit: int, offset: int) -> list[ModelPoolSummary]:
    """Read a bounded page of pools and their member counts in one consistent snapshot."""
    query = (
        select(LlmModelPool)
        .options(joinedload(LlmModelPool.members))
        .order_by(LlmModelPool.pool_id)
        .limit(limit)
        .offset(offset)
    )
    return [_summary(pool) for pool in (await db.scalars(query)).unique()]


async def _load_pool(db: AsyncSession, pool_id: str) -> LlmModelPool:
    """Load a pool and all its members together so the revision describes the same rows."""
    query = (
        select(LlmModelPool)
        .options(joinedload(LlmModelPool.members))
        .where(LlmModelPool.pool_id == pool_id)
    )
    pool = await db.scalar(query)
    if pool is None:
        raise ResourceNotFoundError("Model pool")
    return pool


async def read_model_pool(
    db: AsyncSession, registry: ProviderRegistry, pool_id: str
) -> ModelPoolRead:
    """Recompute blockers and passive observations without modifying the pool revision."""
    pool = await _load_pool(db, pool_id)
    summary = _summary(pool)
    members = await _describe_members(db, registry, summary.requirements, _member_inputs(pool))
    return ModelPoolRead(**summary.model_dump(), members=members)


def _validate_activation(
    pool: LlmModelPool, requirements: PoolRequirements, members: list[PoolMemberRead]
) -> None:
    """Gate new activations and requirement changes without preventing removal after drift."""
    if not any(m.enabled for m in members):
        raise InvalidRequestError("An enabled pool requires at least one enabled member")
    previous = {}
    if pool.enabled and requirements == PoolRequirements.model_validate(pool.requirements_json):
        previous = {m.model_id: m for m in _member_inputs(pool) if m.enabled}
    for member in members:
        if not member.enabled or not member.blocked_reasons:
            continue
        old = previous.get(member.model_id)
        if old is None or old.requirements != member.requirements:
            reasons = ", ".join(member.blocked_reasons)
            raise InvalidRequestError(f"Cannot enable model {member.model_id}: {reasons}")


def _replace_members(pool: LlmModelPool, inputs: list[PoolMemberInput]) -> None:
    """Apply a validated replacement to the pool only; removing a member keeps its registration."""
    existing = {member.model_id: member for member in pool.members}
    members = []
    for item in inputs:
        member = existing.get(item.model_id) or LlmModelPoolMember(model_id=item.model_id)
        member.enabled = item.enabled
        member.priority = item.priority
        member.max_concurrency = item.max_concurrency
        member.requirements_json = item.requirements.model_dump()
        members.append(member)
    pool.members = members


async def _save_pool(
    db: AsyncSession, registry: ProviderRegistry, pool: LlmModelPool, config: ModelPoolCreate
) -> ModelPoolRead:
    """Validate the proposed snapshot before changing rows, then commit one version atomically.

    Touch the parent even for member-only edits so SQLAlchemy checks its version during
    flush. Two writers that read the same version cannot both replace the member set.
    """
    members = await _describe_members(db, registry, config.requirements, config.members)
    if config.enabled:
        _validate_activation(pool, config.requirements, members)
    pool.display_name = config.display_name
    pool.enabled = config.enabled
    pool.requirements_json = config.requirements.model_dump()
    pool.updated_at = utc_now()
    _replace_members(pool, config.members)
    db.add(pool)
    try:
        await db.commit()
    except (StaleDataError, IntegrityError) as exc:
        await db.rollback()
        raise ResourceConflictError("Pool already exists or its configuration changed") from exc
    return ModelPoolRead(**_summary(pool).model_dump(), members=members)


async def create_model_pool(
    db: AsyncSession, registry: ProviderRegistry, payload: ModelPoolCreate
) -> ModelPoolRead:
    """Create a new named pool; a duplicate identifier never updates the existing pool."""
    pool = LlmModelPool(pool_id=payload.pool_id, enabled=False, members=[])
    return await _save_pool(db, registry, pool, payload)


async def update_model_pool(
    db: AsyncSession, registry: ProviderRegistry, pool_id: str, payload: ModelPoolUpdate
) -> ModelPoolRead:
    """Merge supplied fields into the expected version, keeping omitted fields unchanged."""
    pool = await _load_pool(db, pool_id)
    if pool.version != payload.expected_version:
        raise ResourceConflictError("Model pool version changed; read the current configuration")
    config = ModelPoolCreate(
        pool_id=pool_id,
        display_name=payload.display_name or pool.display_name,
        enabled=pool.enabled if payload.enabled is None else payload.enabled,
        requirements=payload.requirements or pool.requirements_json,
        members=_member_inputs(pool) if payload.members is None else payload.members,
    )
    return await _save_pool(db, registry, pool, config)
