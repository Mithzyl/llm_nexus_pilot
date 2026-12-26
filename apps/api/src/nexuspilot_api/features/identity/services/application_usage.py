"""Attribute requests to trusted principals and meter one row per actual model attempt."""

import json
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import and_, case, func, or_, select, update

from nexuspilot_api.features.identity.models.applications import Application
from nexuspilot_api.features.identity.models.platform_access import (
    ApplicationAccessPolicy,
    ApplicationTokenReservation,
    RunApiAccess,
)
from nexuspilot_api.models import LlmModelAttempt
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.models.enums import AttemptStatus
from nexuspilot_api.services.default_model import DEFAULT_MODEL


async def locked_policy(db, app_id):
    """Serialize quota admission on the same row in MySQL and SQLite until commit."""
    await db.execute(
        update(ApplicationAccessPolicy)
        .where(ApplicationAccessPolicy.application_id == app_id)
        .values(
            version=ApplicationAccessPolicy.version, updated_at=ApplicationAccessPolicy.updated_at
        )
    )
    return await db.get(
        ApplicationAccessPolicy, app_id, with_for_update=True, populate_existing=True
    )


async def bind_access(db, run, *, interface, application_id=None, versions=None):
    """Pin the original caller in the same transaction as the Run and any App mapping."""
    policy = await locked_policy(db, application_id) if application_id else None
    if application_id:
        app = await db.get(Application, application_id, populate_existing=True)
        if not app or not app.is_enabled or (db.info.get("platform_key_id") and not policy):
            raise HTTPException(403, "Application unavailable")
        if policy and policy.requests_per_minute:
            recent = await db.scalar(
                select(func.count())
                .select_from(RunApiAccess)
                .where(
                    RunApiAccess.application_id == application_id,
                    RunApiAccess.created_at >= utc_now() - timedelta(minutes=1),
                )
                .with_for_update()
            )
            if recent >= policy.requests_per_minute:
                raise HTTPException(429, "Application request limit reached")
    access = RunApiAccess(
        run_id=run.run_id,
        owner_id=run.user_id,
        interface=interface,
        application_id=application_id,
        key_id=db.info.get("platform_key_id"),
        policy_version=policy.version if policy else None,
        models=policy.models if policy else None,
        tool_versions=versions or {},
    )
    db.add(access)
    return access


def usage_statement(app_id):
    """Count unknown usage separately; a late update replaces the held reservation in place."""
    attempt = LlmModelAttempt
    # Only the pre-dispatch branch records CANCELLED. A dropped in-flight request is
    # OUTCOME_UNKNOWN and must retain its reservation until confirmed counters arrive.
    known = or_(
        and_(attempt.input_tokens.is_not(None), attempt.output_tokens.is_not(None)),
        attempt.status == AttemptStatus.CANCELLED,
        and_(
            attempt.status == AttemptStatus.FAILED,
            attempt.error_code == "object_storage_error",
            attempt.raw_request_uri.is_(None),
        ),
    )
    reported = func.coalesce(attempt.input_tokens, 0) + func.coalesce(attempt.output_tokens, 0)
    reserved = ApplicationTokenReservation.tokens
    outstanding = case((known, 0), (reserved > reported, reserved - reported), else_=0)
    return (
        select(
            func.count(attempt.attempt_id).label("attempts"),
            func.coalesce(func.sum(attempt.input_tokens), 0).label("input_tokens"),
            func.coalesce(func.sum(attempt.output_tokens), 0).label("output_tokens"),
            func.coalesce(func.sum(case((known, 0), else_=1)), 0).label("unconfirmed_attempts"),
            func.coalesce(func.sum(outstanding), 0).label("held_tokens"),
        )
        .select_from(attempt)
        .join(RunApiAccess, RunApiAccess.run_id == attempt.run_id)
        .outerjoin(
            ApplicationTokenReservation,
            ApplicationTokenReservation.attempt_id == attempt.attempt_id,
        )
        .where(RunApiAccess.application_id == app_id)
    )


async def application_usage(db, app_id):
    """Project totals and key breakdown without retrieving customer prompts or secrets."""
    statement = usage_statement(app_id)
    totals = dict((await db.execute(statement)).mappings().one())
    rows = (
        await db.execute(statement.add_columns(RunApiAccess.key_id).group_by(RunApiAccess.key_id))
    ).mappings()
    return {"application_id": app_id, **totals, "keys": [dict(row) for row in rows]}


def pin_default_grant(access: RunApiAccess, target: str) -> None:
    """Narrow a logical Run grant once; a saved pair never grants direct name selection.

    Only the server's alias resolver calls this, before committing the request or workflow.
    Existing physical allowlists are never expanded by an alias.
    """
    if access.models == [DEFAULT_MODEL]:
        access.models = [DEFAULT_MODEL, target]


def require_model_grant(access, policy, model):
    """Check the actual target against both the saved Run scope and current authorization."""
    if policy and policy.models == [DEFAULT_MODEL]:
        if access.models != [DEFAULT_MODEL, model]:
            raise HTTPException(403, "Model not approved for this application")
        return
    if (
        (access.models is not None and model not in access.models)
        or (policy and model not in policy.models)
        or (access.policy_version and not policy)
    ):
        raise HTTPException(403, "Model not approved for this application")


async def check_workflow_models(db, run_id, body):
    """Reject a disallowed role before workflow creation; malformed bindings go to the schema."""
    access = await db.get(RunApiAccess, run_id)
    if not access or not access.application_id:
        return
    policy = await db.get(ApplicationAccessPolicy, access.application_id, populate_existing=True)
    bindings = body.get("role_bindings")
    if isinstance(bindings, dict):
        for item in bindings.values():
            if isinstance(item, dict) and item.get("model") and item.get("provider"):
                if access.models and DEFAULT_MODEL in access.models:
                    raise HTTPException(403, "Explicit models not approved for this application")
                require_model_grant(access, policy, f"{item['provider']}/{item['model']}")


async def pin_workflow_default(db, run_id: str, target: str) -> None:
    """Bind a newly admitted App workflow to one real model under its existing Run lock."""
    access = await db.get(RunApiAccess, run_id, populate_existing=True)
    if not access or not access.application_id:
        return
    policy = await locked_policy(db, access.application_id)
    pin_default_grant(access, target)
    require_model_grant(access, policy, target)


async def reserve_attempt(db, attempt, request):
    """Serialize admission across both interfaces before dispatch; late provider counts win."""
    from nexuspilot_api.services.tool_context import estimate_messages_tokens, estimate_text_tokens

    access = await db.get(RunApiAccess, attempt.run_id, populate_existing=True)
    is_standard = attempt.request_type in {"standard_chat", "standard_memory", "standard_stream"}
    if is_standard != bool(access and access.interface == "standard"):
        raise HTTPException(403, "Execution interface mismatch")
    if not access or not access.application_id:
        return
    if access.interface == "ecosystem":
        from nexuspilot_api.services.application_tools import authorized_application_context

        await authorized_application_context(db, attempt.run_id)
    app_id = access.application_id
    app = await db.get(Application, app_id, with_for_update=True, populate_existing=True)
    if not app or not app.is_enabled:
        raise HTTPException(403, "Application disabled")
    policy = await locked_policy(db, app_id)
    require_model_grant(access, policy, f"{attempt.provider}/{attempt.model}")
    if access.interface == "standard" and access.tool_versions and not policy.public_ai_enabled:
        raise HTTPException(403, "Application capability withdrawn")
    if not policy or not policy.token_limit:
        return
    used = (await db.execute(usage_statement(app_id).with_for_update())).mappings().one()
    available = policy.token_limit - int(
        used["input_tokens"] + used["output_tokens"] + used["held_tokens"]
    )
    estimate = estimate_messages_tokens(request.messages) + estimate_text_tokens(
        json.dumps(
            {
                "system": request.system_instruction,
                "tools": [t.model_dump(mode="json") for t in request.tools],
                "schema": request.output_schema,
            },
            ensure_ascii=False,
        )
    )
    if available <= estimate:
        raise HTTPException(429, "Application token allowance exhausted")
    output = min(request.max_output_tokens or 4096, available - estimate)
    request.max_output_tokens = output
    return ApplicationTokenReservation(attempt_id=attempt.attempt_id, tokens=estimate + output)
