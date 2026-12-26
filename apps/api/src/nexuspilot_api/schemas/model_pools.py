"""Closed operator contracts for pool configuration and passive, read-only observations."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from nexuspilot_api.schemas.prompt_catalog import ModelUnavailableReason

PoolId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
BlockReason = ModelUnavailableReason | Literal["context_window_too_small", "caching_unsupported"]
HealthReason = Literal[
    "authentication_error",
    "rate_limited",
    "network_error",
    "provider_unavailable",
    "timeout",
    "provider_stream_incomplete",
    "provider_stream_failed",
]


class PoolRequirements(BaseModel):
    """Boolean requirements are additive; both levels must fit the registered context window."""

    model_config = ConfigDict(extra="forbid", strict=True)
    min_context_window: int = Field(default=1, ge=1, le=2_147_483_647)
    requires_streaming: bool = False
    requires_tools: bool = False
    requires_structured_output: bool = False
    requires_vision: bool = False
    requires_caching: bool = False


class PoolMemberInput(BaseModel):
    """Refer to an existing model; capacity is declared, not scheduled, in this phase."""

    model_config = ConfigDict(extra="forbid", strict=True)
    model_id: str = Field(min_length=1, max_length=36)
    priority: int = Field(ge=1, le=10000)
    enabled: bool = True
    max_concurrency: int | None = Field(default=None, ge=1, le=2_147_483_647)
    requirements: PoolRequirements = Field(default_factory=PoolRequirements)


PoolMembers = Annotated[list[PoolMemberInput], Field(max_length=64)]


class ModelPoolCreate(BaseModel):
    """New pools are disabled drafts unless explicitly enabled."""

    model_config = ConfigDict(extra="forbid", strict=True)
    pool_id: PoolId
    display_name: DisplayName
    enabled: bool = False
    requirements: PoolRequirements = Field(default_factory=PoolRequirements)
    members: PoolMembers = Field(default_factory=list)


class ModelPoolUpdate(BaseModel):
    """Only supplied fields change; members and requirements are complete replacements."""

    model_config = ConfigDict(extra="forbid", strict=True)
    expected_version: int = Field(ge=1)
    display_name: DisplayName | None = None
    enabled: bool | None = None
    requirements: PoolRequirements | None = None
    members: PoolMembers | None = None

    @model_validator(mode="after")
    def require_changes(self) -> "ModelPoolUpdate":
        """Reject nulls instead of treating an accidental clear as an omitted field."""
        changes = self.model_fields_set - {"expected_version"}
        if not changes or any(getattr(self, field) is None for field in changes):
            raise ValueError("At least one non-null change is required")
        return self


class MemberHealth(BaseModel):
    """Return only the last relevant provider signal, never a request ID or error text."""

    status: Literal["unknown", "healthy", "degraded"] = "unknown"
    reason: HealthReason | None = None
    observed_at: datetime | None = None


class PoolMemberRead(PoolMemberInput):
    """Report live configuration mismatches separately from past provider outcomes."""

    provider: str
    model_identifier: str
    display_name: str
    catalog_version_id: str | None
    blocked_reasons: list[BlockReason]
    health: MemberHealth


class ModelPoolSummary(BaseModel):
    """Summarize stored settings without loading health for every pool on the list page."""

    pool_id: str
    display_name: str
    version: int
    enabled: bool
    requirements: PoolRequirements
    member_count: int
    enabled_member_count: int
    updated_at: datetime


class ModelPoolRead(ModelPoolSummary):
    """A single revision and its members ordered for operators, not for model selection."""

    members: list[PoolMemberRead]
