"""Allow one recorded, proven pre-generation rejection to move a new logical Run."""

import asyncio
from datetime import timedelta

from fastapi import HTTPException
from nexuspilot_models.errors import ModelProviderError
from sqlalchemy import select

from nexuspilot_api.features.identity.models.platform_access import RunApiAccess
from nexuspilot_api.features.identity.services.application_usage import (
    locked_policy,
    require_model_grant,
)
from nexuspilot_api.models import (
    AgentWorkflowStatus,
    AttemptStatus,
    LlmAgentWorkflowExecution,
    LlmModelAttempt,
    LlmModelToolCall,
    LlmRun,
    LlmRunModelRoute,
    RunStatus,
)
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.services.default_model import DEFAULT_MODEL, model_name
from nexuspilot_api.services.model_pool_routing import (
    RouteNeeds,
    choose_member,
    run_model_allowlist,
)


class AgentTargetChanged(Exception):
    """Return to node admission to reprice the same model round, not to the tool loop."""

    def __init__(self, entry, timeout_seconds):
        """Carry the already committed target and remaining time to the node's budget checks."""
        super().__init__("Agent model target changed before generation")
        self.entry = entry
        self.timeout_seconds = timeout_seconds


async def _rebind_application(db, run_id, previous, target):
    """Only move a server-bound logical grant; never add a model to an explicit list."""
    access = await db.get(RunApiAccess, run_id, populate_existing=True)
    if not access or not access.application_id:
        return
    policy = await locked_policy(db, access.application_id)
    if access.models == [DEFAULT_MODEL, previous]:
        if not policy or policy.models != [DEFAULT_MODEL]:
            raise HTTPException(403, "Application grant changed")
        access.models = [DEFAULT_MODEL, target]
    require_model_grant(access, policy, target)


async def replacement_request(service, payload, attempt_id, started, *, tool_messages):
    """Rebind only after the first confirmed rejection, before tools, output or continuation.

    Hold the original Run lock across the decision and persist both the new binding and
    the failed call's audit key. A replay cannot select a third model. Only model-level
    admission may resume, and Agent nodes must repeat their usual cost/call checks.
    """
    if (
        tool_messages
        or payload.continuation_from_attempt_id
        or (
            isinstance(payload.input, list)
            and any(
                m.role.value == "tool" or m.tool_calls or m._provider_continuation_state
                for m in payload.input
            )
        )
    ):
        return None
    db = service.db_session
    run = await db.get(LlmRun, payload.run_id, with_for_update=True, populate_existing=True)
    if not run or run.status not in (RunStatus.RUNNING, RunStatus.PENDING):
        return None
    route = await db.get(LlmRunModelRoute, run.run_id, with_for_update=True, populate_existing=True)
    if (
        not route
        or route.rejected_attempt_id
        or route.target != f"{payload.provider.value}/{payload.model}"
    ):
        return None
    first = await db.get(LlmModelAttempt, attempt_id, populate_existing=True)
    if not first or first.run_id != run.run_id or first.status != AttemptStatus.FAILED:
        return None
    if await db.scalar(
        select(LlmModelAttempt.attempt_id)
        .where(LlmModelAttempt.run_id == run.run_id, LlmModelAttempt.attempt_id != attempt_id)
        .limit(1)
    ) or await db.scalar(
        select(LlmModelToolCall.attempt_id)
        .where(LlmModelToolCall.attempt_id == attempt_id)
        .limit(1)
    ):
        return None
    workflow = None
    needs = RouteNeeds(**route.requirements_json)
    if route.entry_point == "agent":
        workflow = await db.scalar(
            select(LlmAgentWorkflowExecution)
            .where(LlmAgentWorkflowExecution.run_id == run.run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            not workflow
            or workflow.status != AgentWorkflowStatus.RUNNING
            or workflow.model_call_count != 1
            or payload.metadata.get("agent_role") not in needs.roles
            or (workflow.max_model_calls and workflow.model_call_count >= workflow.max_model_calls)
        ):
            return None
    allowed = await run_model_allowlist(db, run.run_id, replacing=route.target)
    try:
        choice = await choose_member(db, service.registry, needs, allowed=allowed, previous=route)
    except ModelProviderError:
        return None
    entry = choice.entry
    remaining = payload.timeout_seconds
    elapsed = asyncio.get_running_loop().time() - started
    if remaining is not None:
        remaining -= elapsed
        if remaining < 1:
            return None
    if elapsed >= service.settings.model_idle_timeout_seconds:
        return None
    await _rebind_application(db, run.run_id, route.target, model_name(entry))
    route.rejected_attempt_id = attempt_id
    route.target = model_name(entry)
    start_time = utc_now() - timedelta(seconds=asyncio.get_running_loop().time() - started)
    idle_end = start_time + timedelta(seconds=service.settings.model_idle_timeout_seconds)
    total_end = (
        start_time + timedelta(seconds=payload.timeout_seconds) if payload.timeout_seconds else None
    )
    route.decisions_json = [
        *route.decisions_json,
        {
            **choice.decision,
            "reason": first.error_code,
            "first_progress_by": idle_end.isoformat(),
            "finish_by": total_end.isoformat() if total_end else None,
        },
    ]
    if workflow is not None:
        bindings = dict(workflow.role_bindings_json)
        for role in needs.roles:
            bindings[role] = {
                **bindings[role],
                "provider": entry.provider.value,
                "model": entry.model_identifier,
            }
        workflow.role_bindings_json = bindings
        workflow.request_json = {**workflow.request_json, "role_bindings": bindings}
        # The workflow's existing node accounting includes every :round: record.
        prefix = first.request_key.split(":round:", 1)[0]
        first.request_key = f"{prefix}:round:rejected:{attempt_id}"
    elif first.request_key:
        first.request_key = f"rejected:{attempt_id}"
    await db.commit()
    if workflow is not None:
        raise AgentTargetChanged(entry, remaining)
    return payload.model_copy(
        update={
            "provider": entry.provider,
            "model": entry.model_identifier,
            "timeout_seconds": remaining,
        }
    )
