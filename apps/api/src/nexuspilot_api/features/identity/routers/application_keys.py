"""Separate internal App credential administration from delegated, masked browser reads."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel
from sqlalchemy import select

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.features.identity.dependencies import AuthenticatedPrincipalDependency
from nexuspilot_api.features.identity.models.applications import Application
from nexuspilot_api.features.identity.models.platform_access import (
    ApplicationAccessPolicy,
    ApplicationApiKey,
)
from nexuspilot_api.features.identity.services.application_keys import (
    AccessPolicyInput,
    AppKeyInput,
    AppKeyView,
    configure_access,
    issue_application_key,
    policy_for_management,
)
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.routers.common import DatabaseSessionDependency


class ApplicationUsageView(BaseModel):
    """Expose aggregate usage only, without request or end-user identifiers."""

    attempts: int
    input_tokens: int
    output_tokens: int
    held_tokens: int
    unconfirmed_attempts: int


class ApplicationKeyInventory(BaseModel):
    """Allow only service limits, aggregate counts and masked credential metadata."""

    application_id: str
    is_enabled: bool
    token_limit: int | None
    requests_per_minute: int | None
    models: list[str]
    keys: list[AppKeyView]
    usage: ApplicationUsageView


inventory_router = APIRouter(prefix="/api/v1/me", tags=["application-key-inventory"])


@inventory_router.get("/application-keys", response_model=list[ApplicationKeyInventory])
async def read_application_keys(
    response: Response, principal: AuthenticatedPrincipalDependency, db: DatabaseSessionDependency
):
    """Read only applications named for this browser account, never inferred from login links."""
    from nexuspilot_api.features.identity.services.application_usage import usage_statement

    response.headers["Cache-Control"] = "no-store"
    inventory = []
    for app_id, users in sorted(get_settings().application_key_viewers.items()):
        if principal.user_id not in users:
            continue
        policy = await db.get(ApplicationAccessPolicy, app_id)
        if not policy or policy.application_id != app_id:
            continue
        app = await db.get(Application, app_id)
        if not app or app.application_id != app_id:
            continue
        usage = (await db.execute(usage_statement(app_id))).mappings().one()
        inventory.append(
            ApplicationKeyInventory(
                application_id=app_id,
                is_enabled=app.is_enabled,
                token_limit=policy.token_limit,
                requests_per_minute=policy.requests_per_minute,
                models=policy.models,
                keys=await masked_keys(db, app_id),
                usage=ApplicationUsageView.model_validate(usage),
            )
        )
    return inventory


async def masked_keys(db, application_id: str) -> list[AppKeyView]:
    """Select only the fields used by both read views, excluding the credential verifier."""
    columns = [getattr(ApplicationApiKey, field) for field in AppKeyView.model_fields]
    rows = await db.execute(
        select(*columns)
        .where(ApplicationApiKey.application_id == application_id)
        .order_by(ApplicationApiKey.created_at.desc(), ApplicationApiKey.key_id)
    )
    return [AppKeyView.model_validate(row) for row in rows.mappings()]


def require_operator(request: Request, response: Response):
    """Do not combine administrator credentials with App or user identity assertions."""
    response.headers["Cache-Control"] = "no-store"
    if any(
        h in request.headers for h in ("x-application-id", "x-external-user-id", "authorization")
    ):
        raise HTTPException(403, "Application credentials cannot administer access")


router = APIRouter(
    prefix="/internal/applications",
    tags=["internal-application-access"],
    dependencies=[Depends(require_operator)],
)
ApplicationId = Annotated[str, Path(pattern=r"^[a-z][a-z0-9_]{0,63}$")]


@router.put("/{application_id}/access")
async def put_access(
    application_id: ApplicationId, payload: AccessPolicyInput, db: DatabaseSessionDependency
):
    """Onboard a client or replace its policy without changing existing mappings."""
    return await configure_access(db, application_id, payload)


@router.post("/{application_id}/keys", status_code=201)
async def create_key(
    application_id: ApplicationId, payload: AppKeyInput, db: DatabaseSessionDependency
):
    """Issue a credential; overlap two active keys during a planned rotation."""
    return await issue_application_key(db, application_id, payload)


@router.get("/{application_id}/keys", response_model=list[AppKeyView])
async def list_keys(application_id: ApplicationId, db: DatabaseSessionDependency):
    """List only masked keys of one explicitly selected service."""
    await policy_for_management(db, application_id)
    return await masked_keys(db, application_id)


@router.delete("/{application_id}/keys/{key_id}", status_code=204)
async def revoke_key(application_id: ApplicationId, key_id: str, db: DatabaseSessionDependency):
    """Revoke future access without rewriting previous attribution or interrupting the Agent."""
    key = await db.get(ApplicationApiKey, key_id, with_for_update=True)
    if not key or key.application_id != application_id:
        raise HTTPException(404, "Application credential not found")
    if not key.revoked_at:
        key.revoked_at = utc_now()
        await db.commit()


@router.get("/{application_id}/usage")
async def get_usage(application_id: ApplicationId, db: DatabaseSessionDependency):
    """Aggregate logical attempts once for the service and for each key."""
    from nexuspilot_api.features.identity.services.application_usage import application_usage

    await policy_for_management(db, application_id)
    return await application_usage(db, application_id)
