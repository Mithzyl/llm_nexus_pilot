"""Allowlisted browser operators; no proxy to deployment-key-only management routes."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.core.dependencies import ProviderRegistryDependency
from nexuspilot_api.features.identity.dependencies import AuthenticatedPrincipalDependency
from nexuspilot_api.features.identity.routers.personal_api_keys import check_key_mutation
from nexuspilot_api.features.identity.schemas.authentication import AuthenticatedPrincipalRead
from nexuspilot_api.models import AuthenticationAuditEvent
from nexuspilot_api.routers.common import DatabaseSessionDependency
from nexuspilot_api.schemas.model_pools import ModelPoolUpdate, PoolId, PoolMemberInput
from nexuspilot_api.services.model_pool_service import (
    list_model_pools,
    read_model_pool,
    update_model_pool,
)
from nexuspilot_api.services.pending_run_preview import (
    PreviewCategory,
    PreviewDecision,
    pending_run_preview,
)
from nexuspilot_api.services.platform_operations import application_page, overview, pool_diagnostics
from nexuspilot_api.services.run_diagnostics import run_details, run_page

router = APIRouter(prefix="/api/v1/me/operations", tags=["platform-operations"])
Offset = Annotated[int, Query(ge=0, le=1000000)]
Limit = Annotated[int, Query(ge=1, le=50)]


def _allowed(request: Request, response: Response, principal: AuthenticatedPrincipalRead):
    """The allowlist never grants rights to mixed, personal or application credentials."""
    response.headers["Cache-Control"] = "no-store"
    if any(
        header in request.headers
        for header in (
            "authorization",
            "x-internal-api-key",
            "x-application-id",
            "x-external-user-id",
        )
    ):
        raise HTTPException(403, "只允许浏览器登录身份。")
    return principal.user_id in get_settings().operations_user_ids


def require_operations(
    request: Request, response: Response, principal: AuthenticatedPrincipalDependency
):
    """Reauthorize each request independently from App memberships and UI visibility."""
    if not _allowed(request, response, principal):
        raise HTTPException(403, "未获平台运行管理权限。")
    return principal


Operator = Annotated[AuthenticatedPrincipalRead, Depends(require_operations)]


@router.get("/access")
async def access(request: Request, response: Response, principal: AuthenticatedPrincipalDependency):
    """Tell a signed-in account whether to offer the page without disclosing the allowlist."""
    return {"allowed": _allowed(request, response, principal)}


@router.get("/overview")
async def get_overview(operator: Operator, db: DatabaseSessionDependency):
    """Observe this API and persisted execution facts, not model availability probes."""
    return await overview(db)


@router.get("/applications")
async def applications(
    operator: Operator, db: DatabaseSessionDependency, offset: Offset = 0, limit: Limit = 20
):
    """List approved App capabilities, delegated access policy and quota totals."""
    return await application_page(db, offset, limit)


@router.get("/pools")
async def pools(
    operator: Operator, db: DatabaseSessionDependency, offset: Offset = 0, limit: Limit = 20
):
    """Page pool summaries without opening internal management or credential routes."""
    rows = await list_model_pools(db, limit + 1, offset)
    return {"items": rows[:limit], "has_more": len(rows) > limit}


@router.get("/pools/{pool_id}")
async def pool(
    pool_id: PoolId,
    operator: Operator,
    db: DatabaseSessionDependency,
    registry: ProviderRegistryDependency,
):
    """Inspect availability, including capacity shared with non-pool callers."""
    return await pool_diagnostics(db, registry, pool_id)


class MemberChange(BaseModel):
    """Only allow tuning one existing member; the server retains capability constraints."""

    model_config = ConfigDict(extra="forbid", strict=True)
    expected_version: int = Field(ge=1)
    model_id: str = Field(min_length=1, max_length=36)
    priority: int = Field(ge=1, le=10000)
    enabled: bool
    max_concurrency: int | None = Field(ge=1, le=2_147_483_647)


@router.patch("/pools/{pool_id}")
async def change_member(
    request: Request,
    pool_id: PoolId,
    payload: MemberChange,
    operator: Operator,
    db: DatabaseSessionDependency,
    registry: ProviderRegistryDependency,
):
    """Preserve membership and constraints; save the audit entry with the versioned update."""
    await check_key_mutation(request, db, operator)
    current = await read_model_pool(db, registry, pool_id)
    if current.version != payload.expected_version:
        raise HTTPException(409, "模型池配置已变化，请重新读取。")
    members = [
        PoolMemberInput.model_validate(m.model_dump(include=set(PoolMemberInput.model_fields)))
        for m in current.members
    ]
    member = next((m for m in members if m.model_id == payload.model_id), None)
    if not member:
        raise HTTPException(404, "未找到此模型池成员。")
    fields = {"enabled", "priority", "max_concurrency"}
    changes = payload.model_dump(include=fields)
    db.add(
        AuthenticationAuditEvent(
            user_id=operator.user_id,
            login_session_id=operator.login_session_id,
            event_type="pool_member_updated",
            outcome="succeeded",
            metadata_json={
                "pool_id": pool_id,
                "model_id": member.model_id,
                "from_version": current.version,
                "before": member.model_dump(include=fields),
                "after": changes,
            },
        )
    )
    members[members.index(member)] = member.model_copy(update=changes)
    return await update_model_pool(
        db,
        registry,
        pool_id,
        ModelPoolUpdate(
            expected_version=current.version,
            members=members,
        ),
    )


@router.get("/pending-run-preview")
async def preview(
    operator: Operator,
    db: DatabaseSessionDependency,
    category: PreviewCategory | None = None,
    decision: PreviewDecision | None = None,
    run_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
    min_age_hours: Annotated[int, Query(ge=1, le=87600)] = 24,
    offset: Offset = 0,
    limit: Limit = 20,
):
    """Read historical Run evidence; this endpoint has no apply or replay mode."""
    return await pending_run_preview(
        db,
        category=category,
        decision=decision,
        run_id=run_id,
        min_age_hours=min_age_hours,
        offset=offset,
        limit=limit,
    )


@router.get("/runs")
async def runs(
    operator: Operator,
    db: DatabaseSessionDependency,
    source: Literal["quick", "agent", "app", "standard", "standalone", "other"] | None = None,
    status: Literal[
        "pending",
        "running",
        "completed",
        "cancelled",
        "cancel_requested",
        "failed",
        "unknown",
        "active_call",
    ]
    | None = None,
    run_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
    offset: Offset = 0,
    limit: Limit = 20,
):
    """Filter exact Run IDs and distinguish unknown physical calls from failed Runs."""
    return await run_page(
        db, source=source, status=status, run_id=run_id, offset=offset, limit=limit
    )


@router.get("/runs/{run_id}")
async def run(
    run_id: str,
    operator: Operator,
    db: DatabaseSessionDependency,
    offset: Offset = 0,
    limit: Limit = 50,
):
    """Expose one execution's structural evidence only, never request or response bodies."""
    return await run_details(db, run_id, offset=offset, limit=limit)
