"""Delegate one registered App to exact Nexus login accounts, never to mapped App users."""

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.features.identity.models.applications import Application
from nexuspilot_api.features.identity.models.authentication import (
    AuthenticationAuditEvent,
    UserAuthenticationIdentity,
)
from nexuspilot_api.features.identity.models.platform_access import ApplicationMember
from nexuspilot_api.features.identity.services.application_usage import locked_policy
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.models.identity import User

Role = Literal["owner", "developer", "viewer"]


class MemberChange(BaseModel):
    """A versioned target, never the actor; version zero denotes a new or configured viewer."""

    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=128, pattern=r"^\S+$")
    expected_version: int = Field(ge=0, strict=True)


class MemberGrant(MemberChange):
    """Grant a role within one application, independently of account links."""

    role: Role


class MemberView(BaseModel):
    """Show team members to owners without revealing their email or login methods."""

    user_id: str
    display_name: str
    role: Role
    version: int
    is_active: bool


def audit(db, app_id, principal, event_type, **fields):
    """Stage a non-secret management event in the same transaction as the change."""
    db.add(
        AuthenticationAuditEvent(
            user_id=principal.user_id if principal else None,
            login_session_id=principal.login_session_id if principal else None,
            event_type=event_type,
            outcome="succeeded",
            metadata_json={
                "application_id": app_id,
                "actor": "browser" if principal else "operator",
                **fields,
            },
        )
    )


def viewer_ids(app_id: str) -> set[str]:
    """Return only legacy read grants; an explicit member decision always takes precedence."""
    return set(get_settings().application_key_viewers.get(app_id, []))


async def visible_roles(db, user_id):
    """Overlay stored decisions, including explicit removal, on the configured viewer list."""
    roles = {
        app_id: "viewer"
        for app_id, users in get_settings().application_key_viewers.items()
        if user_id in users
    }
    rows = await db.scalars(select(ApplicationMember).where(ApplicationMember.user_id == user_id))
    for member in rows:
        if member.user_id != user_id:
            continue
        if member.revoked_at is not None:
            roles.pop(member.application_id, None)
        else:
            roles[member.application_id] = member.role
    return roles


async def check_management(db, app_id, principal, *, members=False, write=True):
    """Resolve roles again on each request, serializing writes before reading current grants.

    A missing principal is reserved for routes authenticated with both operator credentials.
    Unknown and unrelated applications produce the same response.
    """
    missing = HTTPException(404, "Application unavailable")
    app = await db.get(Application, app_id, with_for_update=write, populate_existing=True)
    if not app or app.application_id != app_id:
        raise missing
    if write:
        policy = await locked_policy(db, app_id)
    else:
        from nexuspilot_api.features.identity.models.platform_access import ApplicationAccessPolicy

        policy = await db.get(ApplicationAccessPolicy, app_id)
    if not policy or policy.application_id != app_id:
        raise missing
    if principal is None:
        return app, policy, "owner"
    identifier = principal.user_id
    member = await db.get(
        ApplicationMember, (app_id, identifier), with_for_update=write, populate_existing=True
    )
    if not member:
        if identifier in viewer_ids(app_id):
            raise HTTPException(403, "Read-only viewer")
        raise missing
    if member.user_id != identifier or member.application_id != app_id or member.revoked_at:
        raise missing
    if member.role != "owner" and (members or member.role != "developer"):
        raise HTTPException(403, "Insufficient application role")
    return app, policy, member.role


async def verified_accounts(db, identifiers, *, lock=False):
    """Select existing verified logins only; never provision accounts by email or external ID."""
    if not identifiers:
        return {}
    statement = (
        select(User)
        .join(UserAuthenticationIdentity, UserAuthenticationIdentity.user_id == User.user_id)
        .where(User.user_id.in_(identifiers), UserAuthenticationIdentity.is_verified.is_(True))
    )
    if lock:
        statement = statement.order_by(User.user_id).with_for_update()
    users = await db.scalars(statement.execution_options(populate_existing=True))
    return {user.user_id: user for user in users if user.user_id in identifiers}


async def list_members(db, app_id, principal):
    """List explicit members and existing read grants for this App only."""
    await check_management(db, app_id, principal, members=True, write=False)
    members = {uid: ("viewer", 0) for uid in viewer_ids(app_id)}
    rows = await db.scalars(
        select(ApplicationMember).where(ApplicationMember.application_id == app_id)
    )
    for member in rows:
        if member.application_id != app_id:
            continue
        if member.revoked_at is None:
            members[member.user_id] = (member.role, member.version)
        else:
            members.pop(member.user_id, None)
    users = await verified_accounts(db, set(members))
    return [
        MemberView(
            user_id=uid,
            display_name=users[uid].display_name,
            is_active=users[uid].is_active,
            role=role,
            version=version,
        )
        for uid, (role, version) in sorted(members.items())
        if uid in users
    ]


async def set_membership(db, app_id, principal, change: MemberChange):
    """Grant, change or revoke one role by expected version; protect the last active owner."""
    app, _, _ = await check_management(db, app_id, principal, members=True)
    new_role = change.role if isinstance(change, MemberGrant) else None
    uid = change.user_id
    if new_role and not app.is_enabled:
        raise HTTPException(403, "Application is disabled")
    existing = await db.get(
        ApplicationMember, (app_id, uid), with_for_update=True, populate_existing=True
    )
    if existing and (existing.user_id != uid or existing.application_id != app_id):
        raise HTTPException(404, "Member unavailable")
    active = existing and existing.revoked_at is None
    version = existing.version if active else 0
    before = (
        existing.role
        if active
        else "viewer"
        if not existing and uid in viewer_ids(app_id)
        else None
    )
    if version != change.expected_version:
        raise HTTPException(409, "Member changed")
    if not new_role and not before:
        raise HTTPException(404, "Member unavailable")
    owners = set(
        await db.scalars(
            select(ApplicationMember.user_id)
            .where(
                ApplicationMember.application_id == app_id,
                ApplicationMember.role == "owner",
                ApplicationMember.revoked_at.is_(None),
            )
            .with_for_update()
        )
    )
    users = await verified_accounts(db, owners | {uid}, lock=True)
    account = users.get(uid)
    if new_role and (not account or not account.is_active):
        raise HTTPException(404, "Account unavailable")
    if (
        before == "owner"
        and new_role != "owner"
        and not any(users[other].is_active for other in owners - {uid} if other in users)
    ):
        raise HTTPException(409, "Keep at least one active application owner")
    if not existing:
        existing = ApplicationMember(application_id=app_id, user_id=uid, version=0)
        db.add(existing)
    existing.version += 1
    if new_role:
        existing.granted_by = principal.user_id if principal else None
    existing.role = new_role or before
    existing.revoked_at = None if new_role else utc_now()
    audit(
        db,
        app_id,
        principal,
        "app_member_changed",
        member_id=uid,
        previous_role=before,
        role=new_role,
        version=existing.version,
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Member changed") from None
    if new_role:
        return MemberView(
            user_id=uid,
            display_name=account.display_name,
            is_active=True,
            role=new_role,
            version=existing.version,
        )
