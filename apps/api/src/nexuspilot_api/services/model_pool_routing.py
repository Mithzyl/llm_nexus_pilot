"""Choose an authorized pool member for a new logical request, never for explicit models."""

import asyncio
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from fastapi import HTTPException
from nexuspilot_models.contracts import ReasoningEffort
from nexuspilot_models.errors import ModelProviderError
from sqlalchemy import select, tuple_, update

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.core.errors import ResourceConflictError, ResourceNotFoundError
from nexuspilot_api.features.identity.models.platform_access import (
    ApplicationAccessPolicy,
    RunApiAccess,
)
from nexuspilot_api.models import AttemptStatus, LlmModelAttempt, LlmModelPool, LlmRunModelRoute
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.schemas.model_pools import PoolRequirements
from nexuspilot_api.schemas.prompt_catalog import ModelDirectoryEntryRead, PoolReasoningOptions
from nexuspilot_api.services.default_model import DEFAULT_MODEL, model_directory, model_name
from nexuspilot_api.services.model_pool_health import recent_model_health
from nexuspilot_api.services.model_pool_service import _blocked_reasons, _load_pool, _member_inputs
from nexuspilot_api.services.tool_context import estimate_messages_tokens, estimate_text_tokens


@dataclass(frozen=True)
class RouteNeeds:
    """Non-sensitive admission constraints, including only roles that requested the alias."""

    stream: bool = False
    tools: bool = False
    structured: bool = False
    vision: bool = False
    context_tokens: int = 1
    reasoning: str | None = None
    roles: tuple[str, ...] = ()

    def blockers(self, entry: ModelDirectoryEntryRead) -> list[str]:
        """Treat request requirements as additional restrictions, not catalog overrides."""
        reasons = []
        if self.stream and not entry.supports_streaming:
            reasons.append("streaming_unsupported")
        if self.tools and not entry.supports_tools:
            reasons.append("tools_unsupported")
        if self.structured and not entry.supports_structured_output:
            reasons.append("structured_output_unsupported")
        if self.vision and not entry.supports_vision:
            reasons.append("vision_unsupported")
        if self.context_tokens > (entry.context_window or 0):
            reasons.append("context_window_too_small")
        if self.reasoning == "disabled":
            if not entry.reasoning_supports_disable:
                reasons.append("reasoning_disable_unsupported")
        elif self.reasoning and self.reasoning not in entry.reasoning_supported_efforts:
            reasons.append("reasoning_effort_unsupported")
        return reasons


def reasoning_requirement(reasoning) -> str | None:
    """Leave implicit reasoning to model policy; honor an explicit effort or disable request."""
    if reasoning is None:
        return None
    if not reasoning.enabled:
        return "disabled"
    return reasoning.effort.value if reasoning.effort else "medium"


def unavailable() -> ModelProviderError:
    """Keep internal exclusions and the provider inventory out of caller errors."""
    return ModelProviderError("provider_not_configured", "No eligible default model in the pool.")


@dataclass
class RouteChoice:
    """Keep the filtered candidates in priority order alongside the content-free audit record."""

    pool: LlmModelPool
    eligible: list[ModelDirectoryEntryRead]
    decision: dict

    @property
    def entry(self) -> ModelDirectoryEntryRead:
        """The first eligible entry is the default, not the only possible explicit effort."""
        return self.eligible[0]

    def reasoning_options(self) -> PoolReasoningOptions:
        """Summarize this preview only. Admission rechecks the user's requested effort."""
        efforts = {effort for item in self.eligible for effort in item.reasoning_supported_efforts}
        return PoolReasoningOptions(
            supported_efforts=[level for level in ReasoningEffort if level in efforts],
            supports_disable=any(item.reasoning_supports_disable for item in self.eligible),
        )


async def run_model_allowlist(db, run_id: str, *, replacing: str | None = None):
    """Intersect original and current App grants before selecting any physical target."""
    access = await db.get(RunApiAccess, run_id, populate_existing=True)
    if not access or not access.application_id:
        return None
    policy = await db.get(ApplicationAccessPolicy, access.application_id, populate_existing=True)
    if access.policy_version and not policy:
        raise HTTPException(403, "Application access withdrawn")
    saved = access.models
    if saved and DEFAULT_MODEL in saved:
        if saved != ([DEFAULT_MODEL, replacing] if replacing else [DEFAULT_MODEL]):
            raise HTTPException(403, "Default target already bound")
        if not policy or policy.models != [DEFAULT_MODEL]:
            raise HTTPException(403, "Default grant changed")
        return None
    if not policy:
        return saved
    if policy.models == [DEFAULT_MODEL]:
        raise HTTPException(403, "Default grant changed")
    return set(policy.models).intersection(saved) if saved is not None else policy.models


async def _active_counts(db, targets, *, lock=False):
    """Count unfinished physical requests, including other callers using the same target."""
    counts = {}
    if targets:
        a = LlmModelAttempt
        query = select(a.provider, a.model).where(
            tuple_(a.provider, a.model).in_(targets), a.status == AttemptStatus.STARTED
        )
        if lock:
            query = query.with_for_update()
        for key in await db.execute(query):
            counts[key] = counts.get(key, 0) + 1
    return counts


def _traffic_blocker(health, active, capacity):
    """Cool down after a failure, then allow one real request to try the recovering target."""
    if capacity is not None and active >= capacity:
        return "at_capacity"
    if health and health.status == "degraded":
        if (
            health.observed_at + timedelta(seconds=get_settings().model_pool_cooldown_seconds)
            > utc_now()
        ):
            return "cooldown"
        if active:
            return "recovery_in_progress"
    return None


async def choose_member(
    db, registry, needs: RouteNeeds, *, allowed=None, entries=None, previous=None
) -> RouteChoice:
    """Choose the highest priority eligible member without making any network calls.

    A retry is restricted to the original pool revision and candidate set. A pool that
    is missing, disabled or exhausted never falls through to a static target.
    """
    settings = get_settings()
    pool_id = settings.default_model_pool
    if not pool_id:
        raise unavailable()
    try:
        pool = await _load_pool(db, pool_id)
    except ResourceNotFoundError:
        raise unavailable() from None
    if not pool.enabled or (
        previous and (pool.pool_id != previous.pool_id or pool.version != previous.pool_version)
    ):
        raise unavailable()
    if entries is None:
        entries = await model_directory(db, registry)
    directory = {item.model_id: item for item in entries}
    requirements = PoolRequirements.model_validate(pool.requirements_json)
    members = sorted(_member_inputs(pool), key=lambda m: (m.priority, m.model_id))
    targets = [
        (e.provider.value, e.model_identifier)
        for m in members
        if (e := directory.get(m.model_id)) is not None
    ]
    health = await recent_model_health(db, targets)
    active = await _active_counts(db, targets)
    excluded, eligible = {}, []
    for member in members:
        entry = directory.get(member.model_id)
        if not entry:
            excluded[member.model_id] = ["unregistered"]
            continue
        name = model_name(entry)
        target = (entry.provider.value, entry.model_identifier)
        reasons = _blocked_reasons(entry, requirements, member.requirements)
        reasons.extend(needs.blockers(entry))
        if not member.enabled:
            reasons.append("disabled")
        if entry.provider.value not in settings.model_pool_allowed_providers:
            reasons.append("egress_denied")
        if allowed is not None and name not in allowed:
            reasons.append("not_granted")
        if previous and (
            previous.target == name or name not in previous.decisions_json[0]["eligible"]
        ):
            reasons.append("outside_retry_scope")
        blocker = _traffic_blocker(
            health.get(target), active.get(target, 0), member.max_concurrency
        )
        if blocker:
            reasons.append(blocker)
        if reasons:
            excluded[name] = list(dict.fromkeys(reasons))
        else:
            eligible.append(entry)
    if not eligible:
        if excluded and all("not_granted" in reasons for reasons in excluded.values()):
            raise HTTPException(403, "No pool member approved for this application")
        raise unavailable()
    decision = {
        "selected": model_name(eligible[0]),
        "eligible": [model_name(item) for item in eligible],
        "excluded": excluded,
    }
    return RouteChoice(pool, eligible, decision)


def bind_pool_route(db, run_id: str, choice: RouteChoice, needs: RouteNeeds, entry_point: str):
    """Persist the selection in the same transaction as the Run or its execution record."""
    db.add(
        LlmRunModelRoute(
            run_id=run_id,
            pool_id=choice.pool.pool_id,
            pool_version=choice.pool.version,
            target=model_name(choice.entry),
            entry_point=entry_point,
            requirements_json=asdict(needs),
            decisions_json=[choice.decision],
        )
    )


async def admit_run_default(db, registry, run_id: str, needs: RouteNeeds, entry_point: str):
    """Bind only a new Run. Recovery reads the original request rather than calling this."""
    if await db.get(LlmRunModelRoute, run_id):
        raise ResourceConflictError("Run already has a model pool binding")
    allowed = await run_model_allowlist(db, run_id)
    choice = await choose_member(db, registry, needs, allowed=allowed)
    bind_pool_route(db, run_id, choice, needs, entry_point)
    return choice.entry


async def check_dispatch_slot(db, registry, payload, request):
    """Serialize the last admission check with insertion of STARTED, not the provider wait.

    Never switch a pinned Run because the pool was reordered. Current revocation, lost
    capabilities or a competing last slot must still prevent a new dispatch.
    """
    route = await db.get(LlmRunModelRoute, payload.run_id, populate_existing=True)
    if not route or route.target != f"{request.provider.value}/{request.model}":
        raise ResourceConflictError("Pool dispatch does not match the saved binding")
    # SQLite ignores SELECT FOR UPDATE. A no-op update also serializes slot admission there.
    await db.execute(
        update(LlmModelPool)
        .where(LlmModelPool.pool_id == route.pool_id)
        .values(version=LlmModelPool.version, updated_at=LlmModelPool.updated_at)
    )
    pool = await _load_pool(db, route.pool_id)
    if (
        not pool.enabled
        or request.provider.value not in get_settings().model_pool_allowed_providers
    ):
        raise unavailable()
    entries = await model_directory(db, registry)
    entry = next((e for e in entries if model_name(e) == route.target), None)
    member = next((m for m in _member_inputs(pool) if entry and m.model_id == entry.model_id), None)
    if (
        not member
        or not member.enabled
        or _blocked_reasons(
            entry, PoolRequirements.model_validate(pool.requirements_json), member.requirements
        )
    ):
        raise unavailable()
    needs = RouteNeeds(**route.requirements_json)
    if (
        needs.blockers(entry)
        or (request.tools and not entry.supports_tools)
        or (request.output_schema is not None and not entry.supports_structured_output)
    ):
        raise unavailable()
    # Admission sees only the submitted input. Context, policies and native tools have
    # now been resolved, so enforce the actual projected request against this target.
    tokens = estimate_messages_tokens(request.messages) + estimate_text_tokens(
        json.dumps(
            {
                "system": request.system_instruction,
                "schema": request.output_schema,
                "tools": [tool.model_dump(mode="json") for tool in request.tools],
            },
            ensure_ascii=False,
        )
    )
    if tokens + (request.max_output_tokens or 1) > entry.context_window:
        raise ModelProviderError("unsupported_capability", "Routed request exceeds model context")
    target = (request.provider.value, request.model)
    active = await _active_counts(db, [target], lock=True)
    health = await recent_model_health(db, [target])
    if _traffic_blocker(health.get(target), active.get(target, 0), member.max_concurrency):
        raise unavailable()
    payload._retry_deadlines = None
    if route.rejected_attempt_id and not await db.scalar(
        select(LlmModelAttempt.attempt_id)
        .where(
            LlmModelAttempt.run_id == payload.run_id,
            LlmModelAttempt.attempt_id != route.rejected_attempt_id,
        )
        .limit(1)
    ):
        # Use durable UTC across Workers. Once admitted, monotonic time is authoritative.
        decision = route.decisions_json[-1]
        now = utc_now()
        started = asyncio.get_running_loop().time()
        first = (
            started + (datetime.fromisoformat(decision["first_progress_by"]) - now).total_seconds()
        )
        finish = decision["finish_by"]
        total = started + (datetime.fromisoformat(finish) - now).total_seconds() if finish else None
        payload._retry_deadlines = (first, total)
        dispatch_timeouts(payload, get_settings().model_idle_timeout_seconds)


def dispatch_timeouts(payload, idle: float) -> tuple[float | None, float]:
    """Use only the unspent time for an alternate target; later model rounds are independent."""
    overall = payload.timeout_seconds
    if payload._retry_deadlines is not None:
        first, finish = payload._retry_deadlines
        now = asyncio.get_running_loop().time()
        idle = min(idle, first - now)
        if finish is not None:
            overall = min(overall, finish - now) if overall is not None else finish - now
        if idle <= 0 or (overall is not None and overall <= 0):
            raise ModelProviderError("timeout", "Original model dispatch deadline expired.")
    return overall, idle
