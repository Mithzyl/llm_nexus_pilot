"""Resolve a logical model before admission; the execution layer only sees physical targets."""

from nexuspilot_models.errors import ModelProviderError
from sqlalchemy import exists, update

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
from nexuspilot_api.schemas.prompt_catalog import ModelDirectoryEntryRead
from nexuspilot_api.services.prompt_catalog_service import list_model_directory

DEFAULT_MODEL = "default"
CHAT_ALIASES = (DEFAULT_MODEL, "nexus-chat")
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
    db, registry, *, run_id: str | None, message_id: str | None = None, stream: bool = False
) -> ModelDirectoryEntryRead:
    """Resolve before admission; only whole-turn callers own a pending Run's failure state."""
    try:
        target = require_default(await model_directory(db, registry))
        if stream and not target.supports_streaming:
            raise ModelProviderError("unsupported_capability", "Default model cannot stream.")
        return target
    except ModelProviderError:
        if run_id:
            await fail_unstarted_turn(db, run_id, message_id)
        raise


async def resolve_response_model(db, registry, payload):
    """Pin a workspace default; task calls cannot terminate their parent turn on rejection."""
    if payload.provider is not None:
        return payload
    whole_turn = payload.current_user_message_id and not payload.task_id and not payload.tools
    target = await resolve_run_default(
        db,
        registry,
        run_id=payload.run_id if whole_turn else None,
        message_id=payload.current_user_message_id,
        stream=payload.stream,
    )
    return payload.model_copy(
        update={"provider": target.provider, "model": target.model_identifier}
    )
