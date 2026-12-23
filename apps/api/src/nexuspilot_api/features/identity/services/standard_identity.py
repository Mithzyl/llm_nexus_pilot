"""Resolve a standard-only API subject without creating a synthetic external user mapping."""

from dataclasses import dataclass

from fastapi import HTTPException, Request

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.features.identity.models.platform_access import ApplicationAccessPolicy
from nexuspilot_api.features.identity.services.application_keys import authenticate_service
from nexuspilot_api.features.identity.services.personal_api_keys import resolve_personal_key
from nexuspilot_api.models import User
from nexuspilot_api.routers.common import DatabaseSessionDependency


@dataclass(frozen=True)
class StandardIdentity:
    """Separate API attribution from any identity in the submitted dialogue."""

    owner_id: str
    application_id: str | None = None
    models: tuple[str, ...] | None = None


async def standard_identity(request: Request, db: DatabaseSessionDependency):
    """Authenticate Bearer credentials only; workspace or deep App headers cannot upgrade them."""
    if (
        request.cookies.get("nexuspilot_session")
        or any(
            h in request.headers
            for h in (
                "x-application-id",
                "x-external-user-id",
                "x-internal-api-key",
            )
        )
        or len(request.headers.getlist("authorization")) > 1
    ):
        raise HTTPException(400, "Ambiguous identity")
    scope = "read" if request.method == "GET" else "execute"
    authorization = request.headers.get("authorization", "")
    if authorization.startswith("Bearer np_"):
        if not get_settings().authentication_enabled:
            raise HTTPException(403, "Personal access disabled")
        principal = await resolve_personal_key(db, authorization)
        if scope not in principal.scopes:
            raise HTTPException(403, "Permission denied")
        db.info["platform_key_id"] = principal.api_key_id
        return StandardIdentity(principal.user_id)
    app_id = await authenticate_service(db, request, interface="standard", scope=scope)
    policy = await db.get(ApplicationAccessPolicy, app_id)
    owner = await db.get(User, policy.service_user_id)
    if not owner or not owner.is_active:
        raise HTTPException(403, "Application disabled")
    return StandardIdentity(policy.service_user_id, app_id, tuple(policy.models))
