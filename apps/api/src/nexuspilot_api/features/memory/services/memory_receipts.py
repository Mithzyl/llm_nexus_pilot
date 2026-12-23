"""Read native tool receipts without returning historical prose, private URIs or model arguments."""

from sqlalchemy import select

from nexuspilot_api.features.memory.models.product_memory import (
    UserMemoryEntry,
    UserMemoryOperation,
    UserMemoryScope,
)
from nexuspilot_api.features.memory.services.product_memory import MemoryFailure, memory_for_run
from nexuspilot_api.models import LlmModelAttempt, LlmModelToolCall, LlmRun


async def native_memory_changes(db, storage, run_id):
    """Resolve committed operations from the exact owner and project, even after cancellation."""
    run = await db.get(LlmRun, run_id)
    if (
        not run
        or run.user_id != db.info.get("authorized_user_id")
        or db.info.get("memory_api_entry") != "native"
    ):
        raise MemoryFailure("memory_not_found")
    personal = await memory_for_run(db, storage, run_id)
    if personal.entry != "native":
        raise MemoryFailure("memory_not_found")
    scopes = [personal]
    if run.project_id:
        scopes.append(await memory_for_run(db, storage, run_id, "project"))
    allowed = {}
    for service in scopes:
        scope = await service.scope(service.project_id)
        if scope:
            allowed[scope.scope_id] = service
    proposals = list(
        await db.scalars(
            select(LlmModelToolCall.tool_call_id)
            .join(LlmModelAttempt, LlmModelAttempt.attempt_id == LlmModelToolCall.attempt_id)
            .where(
                LlmModelAttempt.run_id == run_id,
                LlmModelToolCall.tool_name == "generate_memory",
                LlmModelToolCall.status == "completed",
            )
            .order_by(LlmModelToolCall.started_at, LlmModelToolCall.tool_call_id)
        )
    )
    items = []
    consumed = set()
    if allowed:
        changes = await db.execute(
            select(UserMemoryOperation, UserMemoryEntry)
            .join(UserMemoryScope, UserMemoryOperation.scope_id == UserMemoryScope.scope_id)
            .join(
                UserMemoryEntry,
                (
                    (UserMemoryEntry.scope_id == UserMemoryOperation.scope_id)
                    & (
                        UserMemoryEntry.entry_id
                        == UserMemoryOperation.result_json["entry_id"].as_string()
                    )
                ),
            )
            .where(
                UserMemoryScope.scope_id.in_(allowed),
                UserMemoryScope.owner_user_id == run.user_id,
                UserMemoryOperation.result_json["tool_run_id"].as_string() == run_id,
            )
            .order_by(UserMemoryOperation.created_at, UserMemoryOperation.operation_id)
        )
        for operation, entry in changes:
            result = operation.result_json
            service = allowed[entry.scope_id]
            current = entry.version == result["applied_version"]
            consumed.add(operation.request_key.removeprefix("proposal:"))
            item = {
                "id": operation.operation_id,
                "status": result["status"] if current else "superseded",
                "current_status": entry.status,
                "scope": "project" if service.project_id else "personal",
                "entry_id": entry.entry_id,
                "version": result["applied_version"],
                "action": result["tool_action"],
                "can_undo": current,
                "sensitive": entry.sensitive,
            }
            if current and not entry.sensitive and entry.body_uri:
                item["text"] = (await service.read(entry.body_uri))["text"]
            items.append(item)
    items.extend(
        {"id": proposal, "status": "generated", "can_undo": False}
        for proposal in proposals
        if proposal not in consumed
    )
    return {"items": items}
