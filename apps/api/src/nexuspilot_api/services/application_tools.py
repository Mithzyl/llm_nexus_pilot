"""Static read-only App operations and private deployment configuration for the existing loop."""

import json
import re
from dataclasses import replace
from datetime import date
from typing import Annotated

from nexuspilot_models.contracts import ReasoningConfiguration
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.core.errors import ResourceNotFoundError
from nexuspilot_api.features.agent_runtime.schemas.agent_workflows import (
    AgentRole,
    AgentRoleBindings,
    DefaultAgentBinding,
)
from nexuspilot_api.features.identity.models.applications import (
    Application,
    ApplicationUserMapping,
    RunApplicationContext,
)
from nexuspilot_api.models import LlmRun, User
from nexuspilot_api.services.tool_catalog import RegisteredTool, ToolCatalog


class SearchArguments(BaseModel):
    """Accept only a bounded business query, never target or user identity."""

    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=1000)
    limit: int = Field(default=10, ge=1, le=20)
    cursor: str | None = Field(default=None, max_length=1024)


class ProductArguments(BaseModel):
    """Identify one product; the business backend still checks its visibility."""

    model_config = ConfigDict(extra="forbid")
    product_id: str = Field(min_length=1, max_length=128)


class CalendarArguments(BaseModel):
    """Bound a calendar query to an ordered date interval."""

    model_config = ConfigDict(extra="forbid")
    start_date: date
    end_date: date
    limit: int = Field(default=10, ge=1, le=20)
    cursor: str | None = Field(default=None, max_length=1024)

    @model_validator(mode="after")
    def validate_interval(self):
        """Reject reversed or excessive intervals before the business request."""
        if not 0 <= (self.end_date - self.start_date).days <= 366:
            raise ValueError("Invalid calendar interval")
        return self


class ListArguments(BaseModel):
    """Request a bounded first page of task summaries."""

    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=10, ge=1, le=20)
    cursor: str | None = Field(default=None, max_length=1024)


class BusinessReadResult(BaseModel):
    """Require a version-one read envelope; item fields remain business-owned JSON."""

    model_config = ConfigDict(extra="forbid")
    items: list[dict] = Field(max_length=20)
    next_cursor: str | None = Field(default=None, max_length=1024)


def registered_read(name, description, arguments):
    """Create a trusted read-only version using the existing RegisteredTool type."""
    owner = "retail" if name.startswith("retail_") else "personal_assistant"
    return RegisteredTool(
        name=name,
        version="1.0.0",
        description=description,
        arguments=arguments,
        output=BusinessReadResult,
        required_capabilities=frozenset({"app_read"}),
        timeout_seconds=10,
        max_result_bytes=65536,
        execution_type="remote_http",
        visibility="application_private",
        capability_id="app.read",
        interfaces=frozenset({"ecosystem"}),
        owner_application_id=owner,
        canonical_name=owner + "." + name.removeprefix(owner + "_"),
    )


STATIC_APP_TOOLS = {
    "retail": (
        registered_read(
            "retail_search_products",
            "Search products visible to the current user.",
            SearchArguments,
        ),
        registered_read(
            "retail_get_product_details", "Read one visible product's details.", ProductArguments
        ),
        registered_read(
            "retail_get_product_availability",
            "Read product availability for the current user.",
            ProductArguments,
        ),
    ),
    "personal_assistant": (
        registered_read(
            "personal_assistant_list_calendar_events",
            "Read the user's calendar interval.",
            CalendarArguments,
        ),
        registered_read(
            "personal_assistant_list_tasks", "Read the user's task summaries.", ListArguments
        ),
        registered_read(
            "personal_assistant_search_notes", "Search the user's own notes.", SearchArguments
        ),
    ),
}


AppCapability = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_.]*$")]
HOSTED_MEMORY_ENTRIES = frozenset({"personal_assistant", "retail"})
# Publishing a new workspace operation must not implicitly publish it to hosted applications.
HOSTED_MEMORY_NAMES = frozenset(
    {
        "query_memory",
        "save_memory",
        "propose_memory",
        "confirm_memory",
        "correct_memory",
        "forget_memory",
        "get_memory_settings",
        "set_memory_settings",
    }
)


class ApplicationConnection(BaseModel):
    """Keep legacy physical defaults or per-role limits on a single logical platform target."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    service_token: SecretStr | None = Field(default=None, min_length=16)
    base_url: str | None = None
    operations: dict[str, str] = Field(default_factory=dict)
    capabilities: frozenset[AppCapability] = frozenset()
    public_ai_enabled: bool = True
    response_processing_path: str | None = None
    workflow_role_bindings: AgentRoleBindings | dict[AgentRole, DefaultAgentBinding] | None = None
    workflow_reasoning: ReasoningConfiguration | None = None
    allow_local_http: bool = False
    login_redirect_uris: list[str] = Field(default_factory=list, max_length=10)


class ApplicationToolConfiguration(ApplicationConnection):
    """Keep callback and login settings after retiring a legacy inbound credential."""

    inbound_key: SecretStr | None = Field(default=None, min_length=32)


def application_tool_configurations():
    """Load only administrator-selected static operations; fail closed without echoing secrets."""
    from nexuspilot_api.services.remote_tool_adapter import RemoteToolAdapter

    try:
        raw = json.loads(get_settings().app_tools_json.get_secret_value())
        configs = {}
        for app_id, value in raw.items():
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", app_id) or app_id in {"native", "global"}:
                raise ValueError("Reserved or invalid application id")
            config = ApplicationToolConfiguration.model_validate(value)
            if not config.capabilities <= (
                set(public_capabilities("ecosystem")) | {"app.read", "memory.hosted"}
            ):
                raise ValueError("Unknown capability")
            if config.inbound_key and config.inbound_key.get_secret_value().startswith(
                ("np_", "npa_")
            ):
                raise ValueError("Application credentials cannot use the personal key prefix")
            allowed = {t.name for t in STATIC_APP_TOOLS.get(app_id, ())}
            if not set(config.operations) <= allowed:
                raise ValueError("Unknown operation")
            if "memory.hosted" in config.capabilities and app_id not in HOSTED_MEMORY_ENTRIES:
                raise ValueError("No registered hosted memory entry")
            if "app.read" in config.capabilities and not config.operations:
                raise ValueError("Missing read operations")
            if not (
                config.operations
                or config.response_processing_path
                or config.capabilities
                or config.login_redirect_uris
            ):
                raise ValueError("Application has no configured capability")
            if any(
                not path.startswith("/")
                or path.startswith("//")
                or ".." in path
                or any(c in path for c in "?#\\\r\n")
                for path in [
                    *config.operations.values(),
                    *([config.response_processing_path] if config.response_processing_path else []),
                ]
            ):
                raise ValueError("Invalid static operation path")
            if config.allow_local_http and get_settings().environment != "development":
                raise ValueError("Local HTTP requires development environment")
            if (
                config.operations
                or config.response_processing_path
                or config.base_url
                or config.service_token
            ):
                if not config.base_url or not config.service_token:
                    raise ValueError("Missing remote connection")
                RemoteToolAdapter(
                    base_url=config.base_url,
                    token=config.service_token.get_secret_value(),
                    allow_local_http=config.allow_local_http,
                )
            configs[app_id] = config
        keys = [c.inbound_key.get_secret_value() for c in configs.values() if c.inbound_key]
        if len(set(keys)) != len(keys):
            raise ValueError("Applications require distinct credentials")
        return configs
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("Invalid private App tool configuration") from None


def public_capabilities(interface):
    """Publish server-defined read-only transformations, never a caller-supplied tool."""
    from nexuspilot_api.features.memory.services.generation import APP_GENERATE_MEMORY

    catalog = ToolCatalog((APP_GENERATE_MEMORY,))
    return {
        t.capability_id: t
        for t in catalog.entries
        if t.visibility == "public_ai" and interface in t.interfaces
    }


async def connection_for(db, app_id):
    """Merge current publication policy with optional legacy connections, never credentials."""
    from nexuspilot_api.features.identity.models.platform_access import ApplicationAccessPolicy

    config = application_tool_configurations().get(app_id, ApplicationConnection())
    policy = await db.get(ApplicationAccessPolicy, app_id, populate_existing=True)
    if policy and not policy.public_ai_enabled:
        config = config.model_copy(update={"public_ai_enabled": False})
    return config


def eligible_capabilities(app_id, config):
    """Keep legacy allowlists restrictive, while new clients need no per-tool configuration."""
    from nexuspilot_api.features.memory.services.memory_tools import MEMORY_TOOLS

    groups = {}
    if config.public_ai_enabled:
        groups.update(
            {
                name: (tool,)
                for name, tool in public_capabilities("ecosystem").items()
                if "capabilities" not in config.model_fields_set or name in config.capabilities
            }
        )
    if config.operations:
        groups["app.read"] = tuple(
            t
            for t in STATIC_APP_TOOLS.get(app_id, ())
            if t.name in config.operations
            and t.visibility == "application_private"
            and t.owner_application_id == app_id
        )
    if "memory.hosted" in config.capabilities and app_id in HOSTED_MEMORY_ENTRIES:
        groups["memory.hosted"] = tuple(
            replace(
                t,
                visibility="restricted",
                capability_id="memory.hosted",
                interfaces=frozenset({"ecosystem"}),
                owner_application_id=app_id,
            )
            for t in MEMORY_TOOLS
            if t.name in HOSTED_MEMORY_NAMES
        )
    return groups


def application_grants(app_id, config, requested=None):
    """Require opt-in for published capabilities; preserve prior defaults on old deployments."""
    groups = eligible_capabilities(app_id, config)
    defaults = config.capabilities | ({"app.read"} if config.operations else set())
    selected = defaults & groups.keys() if requested is None else frozenset(requested)
    if not selected <= groups.keys():
        raise ResourceNotFoundError("Application capability")
    return tuple(t for group in sorted(selected) for t in groups[group])


def pinned_application_tools(context, mapping, config):
    """Intersect the actual Run versions with current deployment grants, including on resume."""
    return tuple(
        entry
        for group in eligible_capabilities(mapping.application_id, config).values()
        for entry in group
        if context.allowed_tool_versions.get(entry.name) == entry.version
    )


async def install_application_tools(tools, resolved, *, review=None):
    """Replace the workspace catalog, not just its advertised subset, with the App allowlist."""
    from nexuspilot_api.features.memory.models.product_memory import MemoryRunPermission
    from nexuspilot_api.services.agent_file_tool_service import FILE_TOOL_CATALOG

    permission = await tools.db.get(MemoryRunPermission, resolved[0].run_id, populate_existing=True)
    entries = [
        tool
        for tool in pinned_application_tools(*resolved)
        if "memory_use" not in tool.required_capabilities or (permission and permission.allowed)
    ]
    if review is not None:
        # The internal reviewer must submit its verdict, never operate on behalf of the App.
        entries = [review]
    elif any(t.execution_type == "remote_http" for t in entries):
        entries.extend(
            t for t in FILE_TOOL_CATALOG.entries if t.name in {"search_tools", "describe_tools"}
        )
    tools.catalog = ToolCatalog(tuple(entries))
    tools.capabilities = frozenset().union(*(t.required_capabilities for t in entries))
    tools.loaded_versions = {
        t.name: t.version
        for t in entries
        if t.initially_loaded or tools.loaded_versions.get(t.name) == t.version
    }


async def authorized_application_context(db, run_id):
    """Reject standard requests and damaged App bindings before constructing any workspace tools."""
    from nexuspilot_api.features.identity.models.platform_access import RunApiAccess

    access = await db.get(RunApiAccess, run_id, populate_existing=True)
    if access and access.interface not in {"ecosystem", "personal"}:
        raise ResourceNotFoundError("Application execution")
    context = await db.get(RunApplicationContext, run_id, populate_existing=True)
    if context is None:
        from nexuspilot_api.features.identity.models.user_instructions import (
            RunInstructionSelection,
        )

        selection = await db.get(RunInstructionSelection, run_id)
        run = await db.get(LlmRun, run_id, populate_existing=True)
        if (
            not run
            or run.run_type == "standard_ai"
            or (
                access
                and (
                    access.interface != "personal"
                    or access.owner_id != run.user_id
                    or access.application_id
                )
            )
            or (selection is not None and selection.entry != "native")
        ):
            raise ResourceNotFoundError("Application execution")
        return None
    mapping = await db.get(ApplicationUserMapping, context.mapping_id, populate_existing=True)
    run = await db.get(LlmRun, run_id, populate_existing=True)
    app = (
        await db.get(Application, mapping.application_id, populate_existing=True)
        if mapping
        else None
    )
    owner = (
        await db.get(User, mapping.pilot_principal_id, populate_existing=True) if mapping else None
    )
    if (
        mapping is None
        or (
            access is not None
            and (
                access.interface != "ecosystem"
                or access.owner_id != mapping.pilot_principal_id
                or access.application_id != mapping.application_id
                or access.tool_versions != context.allowed_tool_versions
            )
        )
        or not mapping.is_enabled
        or app is None
        or not app.is_enabled
        or owner is None
        or not owner.is_active
        or run is None
        or run.user_id != mapping.pilot_principal_id
    ):
        raise ResourceNotFoundError("Application execution")
    config = await connection_for(db, mapping.application_id)
    if not isinstance(config, ApplicationToolConfiguration):
        if not access or access.application_id != mapping.application_id or not access.key_id:
            raise ResourceNotFoundError("Application execution")
    return context, mapping, config
