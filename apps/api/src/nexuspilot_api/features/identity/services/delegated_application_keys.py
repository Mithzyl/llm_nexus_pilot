"""App-scoped credential management for logged-in people. Never trust a supplied issuer."""

from datetime import UTC
from typing import Literal

from fastapi import HTTPException
from pydantic import UUID4, BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from nexuspilot_api.features.identity.models.platform_access import (
    ApplicationApiKey,
    ApplicationKeyIssuance,
)
from nexuspilot_api.features.identity.services.application_keys import (
    AppKeyInput,
    AppKeyView,
    delegated_interfaces,
    stage_application_key,
)
from nexuspilot_api.features.identity.services.application_members import audit, check_management
from nexuspilot_api.models.base import utc_now

Environment = Literal["production", "development"]


class DelegatedKeyInput(AppKeyInput):
    """Require explicit environment and scope, unlike the trusted operator's legacy defaults."""

    environment: Environment
    scopes: list[Literal["read", "execute"]] = Field(min_length=1, max_length=2)
    interfaces: list[Literal["standard", "ecosystem"]] = Field(min_length=1, max_length=2)
    request_id: UUID4


class RotateKeyInput(BaseModel):
    """Rotation cannot renew, rename, or expand a credential."""

    model_config = ConfigDict(extra="forbid")
    request_id: UUID4


class ManagedKeyView(AppKeyView):
    """Non-secret record and action eligibility for the current member; no other login IDs."""

    environment: Environment
    rotated_from_key_id: str | None
    can_revoke: bool
    can_rotate: bool

    @field_validator("created_at", "last_used_at", "revoked_at", "expires_at")
    @classmethod
    def as_utc(cls, value):
        """Restore UTC on instants returned without offsets by SQLite and MySQL."""
        return value.replace(tzinfo=UTC) if value and not value.tzinfo else value


class ManagedKeyCreated(ManagedKeyView):
    """The sole response containing a newly minted plaintext."""

    key: str


def allowed_interfaces(policy, role):
    """Only owners may issue keys able to assert external identities, and only if delegated."""
    approved = delegated_interfaces(policy)
    if role == "owner":
        return approved
    return ["standard"] if role == "developer" and "standard" in approved else []


def manages_key(role, user_id, environment, issuer):
    """Developers do not control operator keys or another person's development keys."""
    return role == "owner" or (
        role == "developer" and environment == "development" and issuer == user_id
    )


def live(key, now):
    """Treat an expired or explicitly retired credential as unusable for rotation."""
    return not key.revoked_at and (not key.expires_at or key.expires_at.replace(tzinfo=UTC) > now)


def key_projection(app_id):
    """Read only masked metadata and operation provenance, never verification material."""
    return (
        select(
            *(getattr(ApplicationApiKey, f) for f in AppKeyView.model_fields),
            ApplicationKeyIssuance.environment,
            ApplicationKeyIssuance.issued_by,
            ApplicationKeyIssuance.rotated_from_key_id,
        )
        .outerjoin(
            ApplicationKeyIssuance, ApplicationKeyIssuance.key_id == ApplicationApiKey.key_id
        )
        .where(ApplicationApiKey.application_id == app_id)
    )


async def managed_keys(db, app, policy, role, user_id):
    """Determine which rows are in a rollover window without issuing or revoking any keys."""
    rows = (
        await db.execute(
            key_projection(app.application_id).order_by(
                ApplicationApiKey.created_at.desc(), ApplicationApiKey.key_id
            )
        )
    ).all()
    now = utc_now()
    active = {row.key_id for row in rows if live(row, now)}
    pending = {row.rotated_from_key_id for row in rows if row.key_id in active}
    interfaces = allowed_interfaces(policy, role)
    result = []
    for row in rows:
        env = row.environment or "production"
        permitted = manages_key(role, user_id, env, row.issued_by) and not row.revoked_at
        result.append(
            ManagedKeyView(
                **AppKeyView.model_validate(row).model_dump(),
                environment=env,
                rotated_from_key_id=row.rotated_from_key_id,
                can_revoke=permitted,
                can_rotate=bool(
                    permitted
                    and app.is_enabled
                    and row.key_id in active
                    and row.key_id not in pending
                    and row.rotated_from_key_id not in active
                    and set(row.interfaces) <= set(interfaces)
                ),
            )
        )
    return result


async def owned_key(db, app_id, key_id, role, user_id):
    """Scope lookup to the authorized App before testing the developer's narrower access."""
    key = (
        await db.execute(
            key_projection(app_id).where(ApplicationApiKey.key_id == key_id).with_for_update()
        )
    ).one_or_none()
    if not key or key.key_id != key_id or key.application_id != app_id:
        raise HTTPException(404, "Application credential not found")
    if not manages_key(role, user_id, key.environment, key.issued_by):
        raise HTTPException(403, "Insufficient key access")
    return key


async def issue_delegated(
    db, app_id, principal, payload: DelegatedKeyInput | RotateKeyInput, key_id=None
):
    """Commit a new secret, its actor and its audit record atomically, keeping the old key live.

    Duplicate requests never redisplay a secret. Require the existing overlap to be resolved
    before rotating either side of a live pair again.
    """
    app, policy, role = await check_management(db, app_id, principal)
    if not app.is_enabled:
        raise HTTPException(403, "Application is disabled")
    request_id = str(payload.request_id)
    prior = await db.scalar(
        select(ApplicationKeyIssuance.key_id)
        .where(
            ApplicationKeyIssuance.issued_by == principal.user_id,
            ApplicationKeyIssuance.request_id == request_id,
        )
        .with_for_update()
    )
    if prior:
        raise HTTPException(409, "Already issued; check the masked list")
    if isinstance(payload, RotateKeyInput):
        source = await owned_key(db, app_id, key_id, role, principal.user_id)
        now = utc_now()
        adjacent = (
            await db.execute(
                key_projection(app_id)
                .where(
                    (ApplicationKeyIssuance.rotated_from_key_id == key_id)
                    | (ApplicationApiKey.key_id == source.rotated_from_key_id)
                )
                .with_for_update()
            )
        ).all()
        if not live(source, now) or any(live(row, now) for row in adjacent):
            raise HTTPException(409, "Key is inactive or already rotating")
        environment = source.environment or "production"
        parameters = source
    else:
        environment = payload.environment
        parameters = payload
    if environment == "development" and set(parameters.interfaces) != {"standard"}:
        raise HTTPException(403, "Development keys require the standard interface")
    if role == "developer" and environment != "development":
        raise HTTPException(403, "Developer access only")
    if not set(parameters.interfaces) <= set(allowed_interfaces(policy, role)):
        raise HTTPException(403, "Interface not delegated")
    row, secret = stage_application_key(db, app_id, parameters)
    try:
        await db.flush()
        db.add(
            ApplicationKeyIssuance(
                key_id=row.key_id,
                issued_by=principal.user_id,
                environment=environment,
                request_id=request_id,
                rotated_from_key_id=key_id,
            )
        )
        audit(
            db,
            app_id,
            principal,
            "app_key_rotated" if key_id else "app_key_issued",
            key_id=row.key_id,
            previous_key_id=key_id,
            environment=environment,
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Application credential request already handled") from None
    return ManagedKeyCreated(
        **AppKeyView.model_validate(row).model_dump(),
        key=secret,
        environment=environment,
        rotated_from_key_id=key_id,
        can_revoke=True,
        can_rotate=key_id is None,
    )


async def revoke_delegated(db, app_id, principal, key_id):
    """Stop future calls by this key only, even when the whole App is already disabled."""
    _, _, role = await check_management(db, app_id, principal)
    record = await owned_key(db, app_id, key_id, role, principal.user_id)
    if record.revoked_at is not None:
        return
    await db.execute(
        update(ApplicationApiKey)
        .where(ApplicationApiKey.application_id == app_id, ApplicationApiKey.key_id == key_id)
        .values(revoked_at=utc_now())
    )
    audit(db, app_id, principal, "app_key_revoked", key_id=key_id)
    await db.commit()
