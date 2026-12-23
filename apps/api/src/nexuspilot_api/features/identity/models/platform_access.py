"""Server-managed inbound applications and immutable per-Run usage attribution."""

from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from nexuspilot_api.models.base import Base, TimestampMixin, new_id, utc_now


class ApplicationAccessPolicy(TimestampMixin, Base):
    """Share an application budget across credentials; the service user cannot log in."""

    __tablename__ = "application_access_policies"
    application_id: Mapped[str] = mapped_column(
        ForeignKey("applications.application_id"), primary_key=True
    )
    service_user_id: Mapped[str] = mapped_column(ForeignKey("users.user_id"), unique=True)
    models: Mapped[list] = mapped_column(JSON)
    token_limit: Mapped[int | None] = mapped_column(BigInteger)
    requests_per_minute: Mapped[int | None]
    legacy_enabled: Mapped[bool]
    public_ai_enabled: Mapped[bool]
    version: Mapped[int]


class ApplicationApiKey(Base):
    """Store only a credential verifier, never a downstream client secret or callback token."""

    __tablename__ = "application_api_keys"
    key_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    application_id: Mapped[str] = mapped_column(
        ForeignKey("application_access_policies.application_id"), index=True
    )
    name: Mapped[str] = mapped_column(String(128))
    verifier: Mapped[str] = mapped_column(String(64))
    masked_key: Mapped[str] = mapped_column(String(80))
    interfaces: Mapped[list] = mapped_column(JSON)
    scopes: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunApiAccess(Base):
    """Distinguish standard, mapped App and personal calls even without an App mapping."""

    __tablename__ = "run_api_access"
    run_id: Mapped[str] = mapped_column(ForeignKey("llm_runs.run_id"), primary_key=True)
    interface: Mapped[str] = mapped_column(String(24))
    application_id: Mapped[str | None] = mapped_column(
        ForeignKey("applications.application_id"), index=True
    )
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.user_id"))
    key_id: Mapped[str | None] = mapped_column(String(36), index=True)
    policy_version: Mapped[int | None]
    models: Mapped[list | None] = mapped_column(JSON)
    tool_versions: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ApplicationTokenReservation(Base):
    """Reserve estimated tokens while actual usage has not yet been reported."""

    __tablename__ = "application_token_reservations"
    attempt_id: Mapped[str] = mapped_column(ForeignKey("llm_attempts.attempt_id"), primary_key=True)
    tokens: Mapped[int] = mapped_column(BigInteger)
