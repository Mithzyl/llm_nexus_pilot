"""One-shot text adapter for the same registered, side-effect-free memory transformation."""

import json

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from nexuspilot_api.features.memory.services.generation import (
    AppGenerateMemoryArguments,
    validate_proposal,
)
from nexuspilot_api.models.base import new_id
from nexuspilot_api.services.agent_file_tool_service import ToolOperationError


class SuggestionBatch(BaseModel):
    """Disallow provider-supplied success flags, identities or source locations."""

    model_config = ConfigDict(extra="forbid")
    items: list[AppGenerateMemoryArguments] = Field(max_length=8)


def proposal_request(payload):
    """Request one bounded batch without a second model invocation or native storage tools."""
    instructions = (
        "Extract only useful memory suggestions from the supplied user messages, not other roles. "
        "Do not save anything or include credentials. Return JSON only: "
        '{"items":[{"scope":"personal","purpose":"extract","text":"a concise fact",'
        '"source_quote":"verbatim user text","supporting_quotes":[]}]}. '
        "scope: run, session or personal. purpose: extract, summarize or consolidate. "
        'At most 8 items, 4 supporting quotes per item. Return {"items":[]} if none. '
        "Each quote must be an exact nonempty substring of one user message."
    )
    return payload.model_copy(
        update={"instructions": "\n\n".join(filter(None, [payload.instructions, instructions]))}
    )


async def standard_sources(body):
    """Expose user text by zero-based request position, never system or assistant messages."""
    for i in range(len(body.messages) - 1, -1, -1):
        if body.messages[i].role == "user":
            yield "caller_input", f"messages[{i}]", body.messages[i].content


async def standard_suggestions(body, result):
    """Reject an invalid batch atomically without reporting an empty successful result."""
    try:
        if result.finish_reason != "stop":
            raise ValueError("Incomplete batch")
        batch = SuggestionBatch.model_validate_json(result.output_text)
        items = [
            await validate_proposal(item, new_id(), standard_sources(body)) for item in batch.items
        ]
    except (ValidationError, ToolOperationError, ValueError) as exc:
        raise HTTPException(502, "Invalid memory suggestions") from exc
    return json.dumps({"items": items}, ensure_ascii=False, separators=(",", ":"))
