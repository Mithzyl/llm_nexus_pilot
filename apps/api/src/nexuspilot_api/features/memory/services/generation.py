"""Normalize model-authored proposals against visible evidence, never mutate a memory store."""

from dataclasses import replace
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from nexuspilot_api.features.memory.models.product_memory import MemoryRunPermission
from nexuspilot_api.features.memory.services.product_memory import (
    MemoryFailure,
    contains_credentials,
    memory_for_run,
    sensitive_text,
)
from nexuspilot_api.models import LlmContextBuild, LlmContextSource, LlmRun
from nexuspilot_api.models.enums import ContextSourceSelectionStatus
from nexuspilot_api.services.agent_file_tool_service import ToolOperationError
from nexuspilot_api.services.tool_catalog import RegisteredTool

Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class GenerateMemoryArguments(BaseModel):
    """The current model supplies the synthesis; only previously visible quotes are accepted."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    scope: Literal["run", "session", "project", "personal"]
    purpose: Literal["extract", "summarize", "consolidate"] = "extract"
    text: str = Field(min_length=1, max_length=2000)
    source_quote: Quote
    supporting_quotes: list[Quote] = Field(default_factory=list, max_length=4)


class AppGenerateMemoryArguments(GenerateMemoryArguments):
    """External callers can suggest facts about their own input, not a workspace project."""

    scope: Literal["run", "session", "personal"]


class ProposalSource(BaseModel):
    """Report a server-derived source, not a model-supplied message identifier."""

    kind: Literal["caller_input", "user_request", "session_message"]
    source_id: str
    quote: str


class MemoryProposal(BaseModel):
    """A Run-local suggestion is neither a saved candidate nor permission to activate it."""

    proposal_id: str
    scope: str
    purpose: str
    text: str
    sources: list[ProposalSource]
    text_origin: Literal["quotation", "model_summary"]
    sensitive: bool
    applied: Literal[False] = False


GENERATE_MEMORY = RegisteredTool(
    name="generate_memory",
    version="1.0.0",
    description=(
        "Optionally extract or summarize useful facts. Supply the proposed text and verbatim "
        "source_quote from this request. For consolidation cite additional visible user quotes "
        "in supporting_quotes. Choose run/session for temporary context, project only for a "
        "bound workspace, personal for lasting preferences. Never include credentials. "
        "This generates a proposal, NOT a save or confirmation. Use the authorized destination "
        "separately when requested; do not claim the proposal is saved."
    ),
    arguments=GenerateMemoryArguments,
    output=MemoryProposal,
    required_capabilities=frozenset({"memory_generate"}),
    keywords=("记忆", "项目", "总结", "提取"),
    initially_loaded=True,
)


APP_GENERATE_MEMORY = replace(
    GENERATE_MEMORY,
    visibility="public_ai",
    capability_id="memory.generate",
    interfaces=frozenset({"standard", "ecosystem"}),
    arguments=AppGenerateMemoryArguments,
    description=(
        "Optionally propose a summary or lasting preference without saving it. Supply text and "
        "verbatim source_quote from the current caller input, plus supporting_quotes if useful. "
        "No credentials. Return proposals per the caller protocol. A proposal is not consent "
        "or evidence of a successful business operation."
    ),
)


async def source_materials(db, run, attempt, caller):
    """Use current input and only selected same-session user messages from this attempt."""
    yield ("caller_input" if caller else "user_request", run.run_id, run.user_request)
    if caller or not attempt.context_build_id or not run.session_id:
        return
    sources = await db.scalars(
        select(LlmContextSource)
        .join(LlmContextBuild)
        .where(
            LlmContextBuild.context_build_id == attempt.context_build_id,
            LlmContextBuild.user_id == run.user_id,
            LlmContextBuild.run_id == run.run_id,
            LlmContextBuild.session_id == run.session_id,
            LlmContextSource.source_type == "message",
            LlmContextSource.message_role == "user",
            LlmContextSource.selection_status == ContextSourceSelectionStatus.SELECTED,
        )
        .order_by(LlmContextSource.source_order.desc())
        .limit(100)
    )
    for source in sources:
        yield "session_message", source.source_id, source.content_text or ""


async def generate_memory(tools, attempt, record, arguments):
    """Validate the provenance and scope of a suggestion without another provider call."""
    from nexuspilot_api.services.application_tools import (
        authorized_application_context,
        pinned_application_tools,
    )

    db = tools.db
    run = await db.get(LlmRun, attempt.run_id, populate_existing=True)
    if not run or run.status.value not in {"pending", "running"}:
        raise ToolOperationError("memory_not_allowed", status="permission_denied")
    caller = await authorized_application_context(db, run.run_id)
    if caller:
        if (
            APP_GENERATE_MEMORY not in pinned_application_tools(*caller)
            or arguments.scope == "project"
        ):
            raise ToolOperationError("memory_not_allowed", status="permission_denied")
    else:
        permission = await db.get(MemoryRunPermission, attempt.run_id, populate_existing=True)
        if not permission or not permission.allowed:
            raise ToolOperationError("memory_not_allowed", status="permission_denied")
        scope = "project" if arguments.scope == "project" else "personal"
        try:
            service = await memory_for_run(db, tools.storage, run.run_id, scope)
            if not (await service.settings())["enabled"]:
                raise ToolOperationError("memory_disabled", status="permission_denied")
        except MemoryFailure as error:
            raise ToolOperationError(str(error), status="permission_denied") from None
    materials = source_materials(db, run, attempt, caller)
    return await validate_proposal(arguments, record.tool_call_id, materials)


async def validate_proposal(arguments, proposal_id, materials):
    """Build one non-applied suggestion solely from authorized materials, with no storage access."""
    quotes = list(dict.fromkeys([arguments.source_quote, *arguments.supporting_quotes]))
    if any(contains_credentials(text) for text in [arguments.text, *quotes]):
        raise ToolOperationError("memory_credentials_forbidden")
    found = {}
    async for kind, source_id, text in materials:
        for quote in quotes:
            if quote not in found and quote in text:
                found[quote] = ProposalSource(kind=kind, source_id=source_id, quote=quote)
        if len(found) == len(quotes):
            break
    if len(found) != len(quotes):
        raise ToolOperationError("memory_source_mismatch")
    return MemoryProposal(
        proposal_id=proposal_id,
        scope=arguments.scope,
        purpose=arguments.purpose,
        text=arguments.text,
        sources=[found[quote] for quote in quotes],
        text_origin="quotation" if arguments.text in quotes else "model_summary",
        sensitive=any(sensitive_text(text) for text in [arguments.text, *quotes]),
    ).model_dump(mode="json")
