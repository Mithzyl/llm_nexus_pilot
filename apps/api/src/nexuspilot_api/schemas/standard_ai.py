"""The public text-only Chat Completions subset, not an upstream model request."""

from typing import Literal

from nexuspilot_models.contracts import MAX_PROVIDER_OUTPUT_TOKENS, Message, MessageRole
from pydantic import BaseModel, ConfigDict, Field, model_validator

from nexuspilot_api.schemas.responses import ResponsesRequest


class TextMessage(BaseModel):
    """Never accept raw tool calls, attachments or owner identifiers from standard callers."""

    model_config = ConfigDict(extra="forbid")
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, max_length=100000)


class StreamOptions(BaseModel):
    """A usage-only final chunk is opt-in and must not contain private reasoning."""

    model_config = ConfigDict(extra="forbid")
    include_usage: bool = Field(False, strict=True)


class ChatInput(BaseModel):
    """Accept caller-provided text history only; never load workspace sessions by ID."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    model: str = Field(default="default", min_length=1, max_length=193)
    messages: list[TextMessage] = Field(min_length=1, max_length=500)
    stream: bool = Field(False, strict=True)
    stream_options: StreamOptions | None = None
    temperature: float | None = Field(None, ge=0, le=2, strict=True)
    max_tokens: int | None = Field(None, ge=1, le=MAX_PROVIDER_OUTPUT_TOKENS, strict=True)
    max_completion_tokens: int | None = Field(
        None, ge=1, le=MAX_PROVIDER_OUTPUT_TOKENS, strict=True
    )

    @model_validator(mode="after")
    def validate_dialogue(self):
        """Keep system instructions at the front and enforce a bounded current user input."""
        if self.messages[-1].role != "user" or any(m.role == "system" for m in self.messages[1:]):
            raise ValueError("Expected leading system and final user messages")
        if (
            any(not m.content.strip() for m in self.messages)
            or sum(len(m.content) for m in self.messages) > 100000
        ):
            raise ValueError("Invalid text size")
        if self.stream_options and not self.stream:
            raise ValueError("Stream options require streaming")
        if self.max_tokens and self.max_completion_tokens:
            raise ValueError("Specify a single output budget")
        return self

    def to_invocation(self, run_id, route):
        """Translate the validated subset to the existing audit and model invocation pipeline."""
        return ResponsesRequest(
            run_id=run_id,
            provider=route.provider,
            model=route.model_identifier,
            input=[
                Message(role=MessageRole(m.role), content=m.content)
                for m in self.messages
                if m.role != "system"
            ],
            instructions=self.messages[0].content if self.messages[0].role == "system" else None,
            stream=self.stream,
            temperature=self.temperature,
            max_output_tokens=self.max_completion_tokens or self.max_tokens,
            timeout_seconds=None,
        )
