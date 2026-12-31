"""Resolve a logical model before admission; the execution layer only sees physical targets."""

from fastapi import HTTPException
from nexuspilot_models.errors import ModelProviderError
from sqlalchemy import exists, update

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.models import (
    LlmAgentWorkflowExecution,
    LlmMessage,
    LlmModelAttempt,
    LlmRun,
    LlmTask,
)
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.models.enums import MessageRole, RunStatus
from nexuspilot_api.models.quick_response import QuickResponseExecution
from nexuspilot_api.schemas.model_selection import DEFAULT_MODEL as DEFAULT_MODEL
from nexuspilot_api.schemas.model_selection import PLATFORM_MODEL_NAMES
from nexuspilot_api.schemas.prompt_catalog import ModelDirectoryEntryRead
from nexuspilot_api.services.prompt_catalog_service import list_model_directory

# Standard Chat echoes the client's name; only the resolved physical target reaches the adapter.
CHAT_ALIASES = (*PLATFORM_MODEL_NAMES, "nexus-chat")
MEMORY_ALIAS = "nexus-memory"


def model_name(entry: ModelDirectoryEntryRead) -> str:
    """Build the existing provider-qualified identifier without consulting App policy."""
    return f"{entry.provider.value}/{entry.model_identifier}"


def require_default(entries: list[ModelDirectoryEntryRead]) -> ModelDirectoryEntryRead:
    """Reject a missing or offline target before a request could be offered to another vendor."""
    target = next((item for item in entries if item.is_default), None)
    if not target or not target.selectable:
        raise ModelProviderError(
            "provider_not_configured", "Platform default model unavailable.", retryable=True
        )
    return target


async def model_directory(db, registry) -> list[ModelDirectoryEntryRead]:
    """Read the same unfiltered catalog for standard calls, quick replies and role binding."""
    return await list_model_directory(
        db,
        registry,
        requires_streaming=False,
        requires_structured_output=False,
        requires_tools=False,
        requires_vision=False,
    )


async def fail_unstarted_turn(db, run_id: str, message_id: str | None) -> None:
    """Close only an authenticated, unclaimed turn after failed model admission.

    No worker will publish a terminal event for an unaccepted request. Respect an
    existing execution, competing cancellation, and the exact saved user message.
    """
    statement = update(LlmRun).where(
        LlmRun.run_id == run_id,
        LlmRun.status == RunStatus.PENDING,
        ~exists().where(QuickResponseExecution.run_id == LlmRun.run_id),
        ~exists().where(LlmAgentWorkflowExecution.run_id == LlmRun.run_id),
        ~exists().where(LlmTask.run_id == LlmRun.run_id),
        ~exists().where(LlmModelAttempt.run_id == LlmRun.run_id),
    )
    if message_id:
        statement = statement.where(
            exists().where(
                LlmMessage.message_id == message_id,
                LlmMessage.session_id == LlmRun.session_id,
                LlmMessage.run_id == LlmRun.run_id,
                LlmMessage.role == MessageRole.USER,
            )
        )
    result = await db.execute(statement.values(status=RunStatus.FAILED, completed_at=utc_now()))
    if result.rowcount == 1:
        await db.commit()


async def resolve_run_default(
    db,
    registry,
    *,
    run_id: str,
    message_id: str | None = None,
    stream: bool = False,
    needs=None,
    entry_point: str = "quick",
    close_on_failure: bool = True,
) -> ModelDirectoryEntryRead:
    """Resolve the alias once; only whole-turn callers may close a pending Run on failure."""
    try:
        if needs is not None and get_settings().default_model_pool:
            from nexuspilot_api.services.model_pool_routing import admit_run_default

            return await admit_run_default(db, registry, run_id, needs, entry_point)
        target = require_default(await model_directory(db, registry))
        if stream and not target.supports_streaming:
            raise ModelProviderError("unsupported_capability", "Default model cannot stream.")
        return target
    except (ModelProviderError, HTTPException):
        if close_on_failure:
            await fail_unstarted_turn(db, run_id, message_id)
        raise


async def resolve_response_model(db, registry, payload):
    """Pin a workspace or standalone target; the latter owns its own failure handling."""
    if payload.provider is not None:
        return payload
    whole_turn = payload.current_user_message_id and not payload.task_id and not payload.tools
    needs = None
    if get_settings().default_model_pool:
        from nexuspilot_api.services.model_pool_routing import RouteNeeds, reasoning_requirement
        from nexuspilot_api.services.response_file_tool_service import requires_automatic_tools
        from nexuspilot_api.services.tool_context import (
            estimate_messages_tokens,
            estimate_text_tokens,
        )

        if payload.continuation_from_attempt_id:
            raise ModelProviderError("invalid_request", "Continuation requires its explicit model")
        input_tokens = (
            estimate_text_tokens(payload.input)
            if isinstance(payload.input, str)
            else estimate_messages_tokens(payload.input)
        )
        needs = RouteNeeds(
            stream=payload.stream,
            tools=bool(payload.tools) or await requires_automatic_tools(db, payload),
            structured=payload.output_schema is not None,
            reasoning=reasoning_requirement(payload.reasoning),
            context_tokens=input_tokens
            + estimate_text_tokens(payload.instructions or "")
            + (payload.max_output_tokens or 1),
        )
    target = await resolve_run_default(
        db,
        registry,
        run_id=payload.run_id,
        needs=needs,
        close_on_failure=bool(whole_turn),
        message_id=payload.current_user_message_id,
        stream=payload.stream,
        entry_point="standalone" if payload.run_lifecycle == "standalone" else "quick",
    )
    resolved = payload.model_copy(
        update={"provider": target.provider, "model": target.model_identifier}
    )
    resolved._pool_routed = needs is not None
    return resolved
