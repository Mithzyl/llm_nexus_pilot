"""Keep internal operator authority separate from application-scoped browser grants."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel
from sqlalchemy import select

from nexuspilot_api.features.identity.dependencies import AuthenticatedPrincipalDependency
from nexuspilot_api.features.identity.models.applications import Application
from nexuspilot_api.features.identity.models.platform_access import (
    ApplicationAccessPolicy,
    ApplicationApiKey,
)
from nexuspilot_api.features.identity.routers.personal_api_keys import check_key_mutation
from nexuspilot_api.features.identity.schemas.authentication import AuthenticatedPrincipalRead
from nexuspilot_api.features.identity.services.application_keys import (
    AccessPolicyInput,
    AppKeyInput,
    AppKeyView,
    configure_access,
    issue_application_key,
    policy_for_management,
)
from nexuspilot_api.features.identity.services.application_members import (
    MemberChange,
    MemberGrant,
    MemberView,
    Role,
    list_members,
    set_membership,
    visible_roles,
)
from nexuspilot_api.features.identity.services.delegated_application_keys import (
    DelegatedKeyInput,
    ManagedKeyCreated,
    ManagedKeyView,
    RotateKeyInput,
    allowed_interfaces,
    issue_delegated,
    managed_keys,
    revoke_delegated,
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
    role: Role
    issuable_interfaces: list[str]
    keys: list[ManagedKeyView]
    usage: ApplicationUsageView


async def browser_member(
    request: Request,
    response: Response,
    principal: AuthenticatedPrincipalDependency,
    db: DatabaseSessionDependency,
):
    """Use the logged-in person only; every change needs a session-bound CSRF proof and Origin."""
    response.headers["Cache-Control"] = "no-store"
    if any(
        h in request.headers
        for h in ("x-external-user-id", "x-internal-api-key", "x-application-id")
    ):
        raise HTTPException(400, "Conflicting identities")
    if request.method not in {"GET", "HEAD"}:
        await check_key_mutation(request, db, principal)
    return principal


BrowserMember = Annotated[AuthenticatedPrincipalRead, Depends(browser_member)]


inventory_router = APIRouter(prefix="/api/v1/me", tags=["application-key-inventory"])


@inventory_router.get("/application-keys", response_model=list[ApplicationKeyInventory])
async def read_application_keys(principal: BrowserMember, db: DatabaseSessionDependency):
    """Read only applications named for this browser account, never inferred from login links."""
    from nexuspilot_api.features.identity.services.application_usage import usage_statement

    inventory = []
    for app_id, role in sorted((await visible_roles(db, principal.user_id)).items()):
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
                role=role,
                issuable_interfaces=allowed_interfaces(policy, role) if app.is_enabled else [],
                keys=await managed_keys(db, app, policy, role, principal.user_id),
                usage=ApplicationUsageView.model_validate(usage),
            )
        )
    return inventory


async def masked_keys(db, application_id: str) -> list[AppKeyView]:
    """Select only the approved operator fields, excluding the credential verifier."""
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


@router.get("/{application_id}/members", response_model=list[MemberView])
async def operator_members(application_id: ApplicationId, db: DatabaseSessionDependency):
    """Inspect current grants using operator credentials, including before the first grant."""
    return await list_members(db, application_id, None)


@router.put("/{application_id}/members", response_model=MemberView)
async def operator_assign(
    application_id: ApplicationId, payload: MemberGrant, db: DatabaseSessionDependency
):
    """Assign or restore an owner without exposing operator credentials to the browser."""
    return await set_membership(db, application_id, None, payload)


@router.post("/{application_id}/members/revoke", status_code=204)
async def operator_remove(
    application_id: ApplicationId, payload: MemberChange, db: DatabaseSessionDependency
):
    """Remove one authorization without revoking independently issued service keys."""
    await set_membership(db, application_id, None, payload)


@inventory_router.get("/applications/{application_id}/members", response_model=list[MemberView])
async def browser_members(
    application_id: ApplicationId, principal: BrowserMember, db: DatabaseSessionDependency
):
    """Only app owners may see the login IDs of other members."""
    return await list_members(db, application_id, principal)


@inventory_router.put("/applications/{application_id}/members", response_model=MemberView)
async def browser_assign(
    application_id: ApplicationId,
    payload: MemberGrant,
    principal: BrowserMember,
    db: DatabaseSessionDependency,
):
    """Grant a role only within the signed-in owner's existing application."""
    return await set_membership(db, application_id, principal, payload)


@inventory_router.post("/applications/{application_id}/members/revoke", status_code=204)
async def browser_remove(
    application_id: ApplicationId,
    payload: MemberChange,
    principal: BrowserMember,
    db: DatabaseSessionDependency,
):
    """Withdraw a member's management authorization while preserving service keys."""
    await set_membership(db, application_id, principal, payload)


@inventory_router.post(
    "/applications/{application_id}/keys", response_model=ManagedKeyCreated, status_code=201
)
async def browser_issue(
    application_id: ApplicationId,
    payload: DelegatedKeyInput,
    principal: BrowserMember,
    db: DatabaseSessionDependency,
):
    """Return one new secret only after successful App-scoped authorization."""
    return await issue_delegated(db, application_id, principal, payload)


@inventory_router.post(
    "/applications/{application_id}/keys/{key_id}/rotate",
    response_model=ManagedKeyCreated,
    status_code=201,
)
async def browser_rotate(
    application_id: ApplicationId,
    key_id: str,
    payload: RotateKeyInput,
    principal: BrowserMember,
    db: DatabaseSessionDependency,
):
    """Create a same-grant replacement; the old key remains valid until explicit revocation."""
    return await issue_delegated(db, application_id, principal, payload, key_id)


@inventory_router.delete("/applications/{application_id}/keys/{key_id}", status_code=204)
async def browser_revoke(
    application_id: ApplicationId,
    key_id: str,
    principal: BrowserMember,
    db: DatabaseSessionDependency,
):
    """Revoke the authorized key alone, never its replacement or sibling keys."""
    await revoke_delegated(db, application_id, principal, key_id)
