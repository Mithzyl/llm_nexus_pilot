"""Authenticate server-issued App keys and narrowly preserve existing private credentials."""

import hashlib
import secrets
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from nexuspilot_api.features.identity.models.applications import Application
from nexuspilot_api.features.identity.models.platform_access import (
    ApplicationAccessPolicy,
    ApplicationApiKey,
)
from nexuspilot_api.models import User
from nexuspilot_api.models.base import new_id, utc_now
from nexuspilot_api.schemas.base import ApiModel
from nexuspilot_api.services.application_tools import application_tool_configurations
from nexuspilot_api.services.default_model import DEFAULT_MODEL


class AccessPolicyInput(BaseModel):
    """Replace the application-wide limits, never the registered outbound connection."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    models: list[
        Annotated[str, Field(pattern=r"^(default|[a-z][a-z0-9_]{0,63}/[^\s]{1,128})$")]
    ] = Field(default_factory=lambda: [DEFAULT_MODEL], min_length=1, max_length=100)
    token_limit: int | None = Field(None, gt=0, le=10**15, strict=True)
    requests_per_minute: int | None = Field(None, ge=1, le=1000000, strict=True)
    legacy_enabled: bool | None = Field(None, strict=True)
    delegated_interfaces: list[Literal["standard", "ecosystem"]] | None = Field(None, max_length=2)
    public_ai_enabled: bool = Field(True, strict=True)
    is_enabled: bool = Field(True, strict=True)

    @field_validator("models")
    @classmethod
    def separate_default_from_explicit_grants(cls, names: list[str]) -> list[str]:
        """Only the platform selects a default; legacy lists limit explicit model access."""
        if DEFAULT_MODEL in names and names != [DEFAULT_MODEL]:
            raise ValueError("Use either default or a list of qualified models")
        return names


class AppKeyInput(BaseModel):
    """Constrain an independently revocable inbound key to approved routes and actions."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=128)
    scopes: list[Literal["read", "execute"]] = Field(
        default_factory=lambda: ["read", "execute"], min_length=1, max_length=2
    )
    interfaces: list[Literal["standard", "ecosystem"]] = Field(
        default_factory=lambda: ["standard", "ecosystem"], min_length=1, max_length=2
    )
    expires_at: datetime | None = None

    @field_validator("expires_at")
    @classmethod
    def future_expiry(cls, value):
        """Accept only future instants with an explicit offset."""
        if value is not None and (not value.tzinfo or value <= utc_now()):
            raise ValueError("Expiry must be in the future with timezone")
        return value.astimezone(UTC) if value else None


class AppKeyView(ApiModel):
    """Publish only non-secret administrative metadata."""

    key_id: str
    application_id: str
    name: str
    masked_key: str
    interfaces: list[str]
    scopes: list[str]
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None


def delegated_interfaces(policy: ApplicationAccessPolicy) -> list[str]:
    """Only an operator can enable delegated deep access; [] disables all self-service issue."""
    return ["standard"] if policy.delegated_interfaces is None else policy.delegated_interfaces


async def configure_access(db, app_id, payload):
    """Keep old model restrictions on omission; new applications need no vendor configuration."""
    from sqlalchemy.exc import IntegrityError

    if app_id in {"native", "global"}:
        raise HTTPException(422, "Reserved application identifier")
    try:
        app = await db.get(Application, app_id, with_for_update=True)
        if app and app.application_id != app_id:
            raise HTTPException(409, "Application identifier mismatch")
        if not app:
            app = Application(application_id=app_id)
            db.add(app)
            await db.flush()
        policy = await db.get(ApplicationAccessPolicy, app_id, with_for_update=True)
        if policy is None:
            owner = User(user_id=new_id(), display_name="Application service", is_active=True)
            db.add(owner)
            await db.flush()
            policy = ApplicationAccessPolicy(
                application_id=app_id,
                service_user_id=owner.user_id,
                version=0,
                legacy_enabled=bool(
                    getattr(application_tool_configurations().get(app_id), "inbound_key", None)
                ),
            )
            db.add(policy)
        if payload.legacy_enabled is not None:
            policy.legacy_enabled = payload.legacy_enabled
        if payload.delegated_interfaces is not None:
            policy.delegated_interfaces = sorted(set(payload.delegated_interfaces))
        app.is_enabled = payload.is_enabled
        policy.public_ai_enabled = payload.public_ai_enabled
        if policy.version == 0 or "models" in payload.model_fields_set:
            policy.models = list(dict.fromkeys(payload.models))
        policy.requests_per_minute = payload.requests_per_minute
        policy.token_limit = payload.token_limit
        policy.version += 1
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Application configuration changed") from None
    return {
        "application_id": app_id,
        "version": policy.version,
        "models": policy.models,
        "public_ai_enabled": policy.public_ai_enabled,
        "token_limit": policy.token_limit,
        "requests_per_minute": policy.requests_per_minute,
        "is_enabled": app.is_enabled,
        "legacy_enabled": policy.legacy_enabled,
        "delegated_interfaces": delegated_interfaces(policy),
    }


async def policy_for_management(db, app_id):
    """Never provision or silently reactivate an application during credential management."""
    policy = await db.get(ApplicationAccessPolicy, app_id)
    if not policy or policy.application_id != app_id:
        raise HTTPException(404, "Application policy not found")
    return policy


async def issue_application_key(db, app_id, payload):
    """Issue through the internal operator path without implicitly delegating control."""
    await policy_for_management(db, app_id)
    if not (await db.get(Application, app_id)).is_enabled:
        raise HTTPException(403, "Application is disabled")
    row, key = stage_application_key(db, app_id, payload)
    await db.commit()
    return {**AppKeyView.model_validate(row).model_dump(), "key": key}


def stage_application_key(db, app_id, payload) -> tuple[ApplicationApiKey, str]:
    """Stage a verifier. The caller must commit attribution before disclosing the secret once."""
    identifier = new_id()
    key = f"npa_{identifier}.{secrets.token_urlsafe(32)}"
    row = ApplicationApiKey(
        key_id=identifier,
        application_id=app_id,
        name=payload.name,
        masked_key=f"npa_{identifier}…{key[-4:]}",
        verifier=hashlib.sha256(key.encode()).hexdigest(),
        scopes=sorted(set(payload.scopes)),
        interfaces=sorted(set(payload.interfaces)),
        expires_at=payload.expires_at,
    )
    db.add(row)
    return row, key


async def authenticate_service(db, request, *, interface, scope, app_id=None):
    """Validate one transport identity before trusting an external subject or making a mapping."""
    if request.cookies.get("nexuspilot_session") or any(
        len(request.headers.getlist(h)) > 1
        for h in ("authorization", "x-application-id", "x-external-user-id")
    ):
        raise HTTPException(400, "Conflicting credentials")
    token = request.headers.get("authorization", "")
    denied = HTTPException(401, "Invalid application credential")
    if not token.startswith("Bearer npa_"):
        config = application_tool_configurations().get(app_id) if interface == "ecosystem" else None
        if (
            not config
            or not config.inbound_key
            or not secrets.compare_digest(
                token.encode(), ("Bearer " + config.inbound_key.get_secret_value()).encode()
            )
        ):
            raise denied
        policy = await db.get(ApplicationAccessPolicy, app_id)
        if policy and not policy.legacy_enabled:
            raise denied
        return app_id
    key = token.removeprefix("Bearer ")
    identifier, sep, secret = key[4:].partition(".")
    if len(identifier) != 36 or not sep or not secret or len(key) > 180:
        raise denied
    row = await db.get(ApplicationApiKey, identifier, populate_existing=True)
    now = utc_now()
    if (
        not secrets.compare_digest(
            row.verifier if row else "0" * 64, hashlib.sha256(key.encode()).hexdigest()
        )
        or not row
        or (app_id is not None and app_id != row.application_id)
        or row.revoked_at
        or (row.expires_at and row.expires_at.replace(tzinfo=UTC) <= now)
    ):
        raise denied
    policy = await db.get(ApplicationAccessPolicy, row.application_id, populate_existing=True)
    application = await db.get(Application, row.application_id, populate_existing=True)
    if (
        not policy
        or not application
        or not application.is_enabled
        or interface not in row.interfaces
        or scope not in row.scopes
    ):
        raise HTTPException(403, "Application access not allowed")
    db.info["platform_key_id"] = row.key_id
    row.last_used_at = now
    await db.commit()
    return row.application_id
