"""HTTP schemas for the provider-neutral Responses facade."""

from typing import Any, Literal

from nexuspilot_models.contracts import (
    MAX_PROVIDER_OUTPUT_TOKENS,
    Message,
    MessageRole,
    ModelRequest,
    ProviderName,
    ReasoningConfiguration,
    ReasoningDisplayPolicy,
    ReasoningPresentation,
    ToolCall,
    ToolDefinition,
)
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

from nexuspilot_api.schemas.context_builds import RuntimeContextSourceReferences
from nexuspilot_api.schemas.model_selection import DEFAULT_MODEL, canonical_platform_model


class QuickResponseFragment(BaseModel):
    """Advance over every committed event but expose only user-facing text and its model round."""

    sequence: int
    attempt_id: str | None
    text_delta: str | None
    tool_boundary: bool


class QuickResponseProgress(BaseModel):
    """One finite, read-only page of a conversation response, independent of its HTTP submitter."""

    run_id: str
    response_execution_id: str
    status: str
    tool_call_count: int
    items: list[QuickResponseFragment]
    through_sequence: int
    has_more: bool


class ResponsesRequest(BaseModel):
    """Accept the platform default or an explicit provider/model pair for a workspace response."""

    model_config = ConfigDict(extra="forbid")

    # Never accept a route or retry privilege from request metadata or a browser body.
    _pool_routed: bool = PrivateAttr(default=False)
    _standard_owner: str | None = PrivateAttr(default=None)
    _retry_deadlines: tuple[float, float | None] | None = PrivateAttr(default=None)

    run_id: str
    run_lifecycle: Literal["standalone", "caller_managed"] | None = Field(
        default=None,
        description=(
            "Use standalone for one sessionless generation on a fresh Run, or caller_managed "
            "for an unanchored step. Omit to preserve existing chat and multi-step behavior."
        ),
    )
    current_user_message_id: str | None = Field(default=None, min_length=1, max_length=36)
    append_input_to_context: bool = False
    task_id: str | None = None
    provider: ProviderName | None = None
    model: str = Field(
        default=DEFAULT_MODEL,
        min_length=1,
        max_length=128,
        description="Omit provider for default or auto. A provider fixes an explicit model.",
    )
    input: str | list[Message]
    instructions: str | None = Field(default=None, max_length=100_000)
    context_source_references: RuntimeContextSourceReferences = Field(
        default_factory=RuntimeContextSourceReferences
    )
    tools: list[ToolDefinition] = Field(default_factory=list, max_length=128)
    output_schema: dict[str, Any] | None = None
    json_object_output: bool = False
    reasoning: ReasoningConfiguration | None = None
    reasoning_display_policy: ReasoningDisplayPolicy = ReasoningDisplayPolicy.HIDDEN
    continuation_from_attempt_id: str | None = Field(default=None, min_length=1, max_length=36)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_output_tokens: int | None = Field(
        default=None,
        ge=1,
        le=MAX_PROVIDER_OUTPUT_TOKENS,
    )
    timeout_seconds: float | None = Field(
        default=60, ge=1, le=600,
        description="Null disables the overall deadline, not idle protection or cancellation.",
    )
    metadata: dict[str, str] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)
    stream: bool = False

    @field_validator("input", mode="before")
    @classmethod
    def reject_inline_native_input(cls, value: Any) -> Any:
        """Reject HTTP binary parts before constructing or decoding native content objects."""

        if isinstance(value, list) and any(
            (isinstance(message, dict) and message.get("attachments"))
            or (isinstance(message, Message) and message.attachments)
            for message in value
        ):
            raise ValueError("HTTP native input requires verified Context Artifact references")
        return value

    @model_validator(mode="after")
    def validate_input(self) -> "ResponsesRequest":
        """Normalize aliases and reject lifecycle overrides of chat or tool-owned execution."""

        if self.provider is None:
            self.model = canonical_platform_model(self.model)
        elif "model" not in self.model_fields_set:
            raise ValueError("Specify a model when selecting a provider")
        if isinstance(self.input, str) and not self.input.strip():
            raise ValueError("input cannot be empty")
        if isinstance(self.input, list) and not self.input:
            raise ValueError("input cannot be empty")
        if self.run_lifecycle and self.current_user_message_id:
            raise ValueError("Conversation turns already own their Run lifecycle")
        if self.run_lifecycle == "standalone" and (
            self.task_id is not None
            or self.tools
            or self.continuation_from_attempt_id is not None
            or self.append_input_to_context
            or (
                isinstance(self.input, list)
                and any(m.role == MessageRole.TOOL or m.tool_calls for m in self.input)
            )
        ):
            raise ValueError("Standalone generation cannot own a task or continue a tool loop")
        if self.json_object_output and self.output_schema is not None:
            raise ValueError("json_object_output cannot be combined with output_schema")
        if (
            self.context_source_references != RuntimeContextSourceReferences()
            and self.current_user_message_id is None
        ):
            raise ValueError(
                "context_source_references require a current_user_message_id"
            )
        return self

    def to_model_request(self) -> ModelRequest:
        """Convert only an already resolved request into the provider-neutral domain contract."""

        if self.provider is None:
            raise ValueError("Resolve the platform default before invoking a model")
        messages = (
            [Message(role=MessageRole.USER, content=self.input)]
            if isinstance(self.input, str)
            else self.input
        )
        return ModelRequest(
            provider=self.provider,
            model=self.model,
            messages=messages,
            system_instruction=self.instructions,
            tools=self.tools,
            output_schema=self.output_schema,
            json_object_output=self.json_object_output,
            reasoning=self.reasoning,
            temperature=self.temperature,
            max_output_tokens=self.max_output_tokens,
            timeout_seconds=self.timeout_seconds,
            metadata=self.metadata,
        )


class ResponseUsage(BaseModel):
    """Expose normalized token counts and an optional explicit-price estimate."""

    input_tokens: int | None
    output_tokens: int | None
    cached_tokens: int | None
    cache_write_tokens: int | None
    cache_miss_tokens: int | None
    reasoning_tokens: int | None
    estimated_cost: str | None


class ResponsesResult(BaseModel):
    """Return one completed response without exposing the full native provider payload."""

    id: str
    object: Literal["response"] = "response"
    status: Literal["completed"] = "completed"
    provider: ProviderName
    model: str
    output_text: str | None
    tool_calls: list[ToolCall]
    structured_output: dict[str, Any] | list[Any] | None
    finish_reason: str
    reasoning_blocks: list[ReasoningPresentation]
    usage: ResponseUsage
    latency_ms: int
    provider_request_id: str | None
