"""OpenAI Responses API codec implemented on the provider-neutral transport."""

import json
import time
from collections.abc import AsyncIterator
from typing import Any

from nexuspilot_models.contracts import (
    MessageRole,
    ModelRequest,
    ModelResponse,
    ProviderContinuationKind,
    ProviderContinuationState,
    ProviderName,
    ReasoningBlockStatus,
    ReasoningPresentation,
    ReasoningPresentationKind,
    StreamEvent,
    StreamEventType,
    ToolCall,
)
from nexuspilot_models.errors import ModelProviderError
from nexuspilot_models.diagnostics import provider_error_diagnostic
from nexuspilot_models.providers.common import (
    native_content_blocks,
    parse_json_arguments,
    validate_structured_response,
    preserve_stream_usage,
)
from nexuspilot_models.transport import HttpTransport


class OpenAIResponsesProvider:
    """Translate the platform contract to and from the OpenAI Responses API."""

    name = ProviderName.OPENAI

    def __init__(
        self, transport: HttpTransport, *, base_url: str, api_key: str
    ) -> None:
        """Configure the OpenAI endpoint and credential without owning the shared transport."""

        self.transport = transport
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    async def generate(self, request: ModelRequest) -> ModelResponse:
        """Call OpenAI Responses and normalize output items and token accounting."""

        self._validate_request(request)
        started = time.perf_counter()
        result = await self.transport.post_json(
            f"{self.base_url}/responses",
            headers=self._headers(),
            payload=self._build_payload(request, stream=False),
            timeout_seconds=request.timeout_seconds,
        )
        return self._parse_response(
            result.payload,
            request,
            latency_ms=self._elapsed_ms(started),
            attempts=result.attempts,
        )

    @preserve_stream_usage
    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamEvent]:
        """Normalize Responses events, privately record terminal facts and reject missing completion."""

        self._validate_request(request)
        started = time.perf_counter()
        sequence = 1
        text_parts: list[str] = []
        reasoning_summary_parts: list[str] = []
        reasoning_started = False
        tool_parts: dict[str, dict[str, str]] = {}
        final_payload: dict[str, Any] | None = None
        protocol_evidence = request._stream_protocol_evidence
        protocol_evidence.clear()
        protocol_evidence.update({"protocol": "responses_sse", "terminal_event": None})
        async with self.transport.open_sse(
            f"{self.base_url}/responses",
            headers=self._headers(),
            payload=self._build_payload(request, stream=True),
            timeout_seconds=request.timeout_seconds,
        ) as (messages, _headers, attempts):
            yield StreamEvent(type=StreamEventType.STARTED, sequence=sequence)
            sequence += 1
            async for message in messages:
                try:
                    event = json.loads(message.data)
                except json.JSONDecodeError as exc:
                    raise ModelProviderError(
                        "response_parse_error",
                        "OpenAI returned invalid stream JSON.",
                        transport_attempts=attempts,
                    ) from exc
                event_type = event.get("type")
                if event_type == "response.reasoning_summary_text.delta":
                    delta = event.get("delta", "")
                    if not isinstance(delta, str) or not delta:
                        continue
                    if not reasoning_started:
                        reasoning_started = True
                        yield StreamEvent(
                            type=StreamEventType.REASONING_STARTED,
                            sequence=sequence,
                            data={
                                "block_id": "reasoning-0",
                                "kind": ReasoningPresentationKind.SUMMARY.value,
                            },
                        )
                        sequence += 1
                    reasoning_summary_parts.append(delta)
                    yield StreamEvent(
                        type=StreamEventType.REASONING_SUMMARY_DELTA,
                        sequence=sequence,
                        data={"block_id": "reasoning-0", "delta": delta},
                    )
                    sequence += 1
                elif event_type == "response.output_text.delta":
                    delta = event.get("delta", "")
                    text_parts.append(delta)
                    yield StreamEvent(
                        type=StreamEventType.TEXT_DELTA,
                        sequence=sequence,
                        data={"delta": delta},
                    )
                    sequence += 1
                elif event_type == "response.function_call_arguments.delta":
                    item_id = event.get("item_id") or str(event.get("output_index", 0))
                    current = tool_parts.setdefault(
                        item_id,
                        {"id": item_id, "name": event.get("name", ""), "arguments": ""},
                    )
                    delta = event.get("delta", "")
                    current["arguments"] += delta
                    yield StreamEvent(
                        type=StreamEventType.TOOL_CALL_DELTA,
                        sequence=sequence,
                        data={
                            "id": current["id"],
                            "name": current["name"],
                            "arguments_delta": delta,
                        },
                    )
                    sequence += 1
                elif event_type == "response.output_item.added":
                    item = event.get("item") or {}
                    if item.get("type") == "function_call":
                        item_id = item.get("id") or str(event.get("output_index", 0))
                        tool_parts[item_id] = {
                            "id": item.get("call_id") or item_id,
                            "name": item.get("name", ""),
                            "arguments": item.get("arguments", ""),
                        }
                elif event_type in {"response.completed", "response.incomplete"}:
                    protocol_evidence["terminal_event"] = event_type
                    final_payload = event.get("response") or {}
                    usage = final_payload.get("usage") or {}
                    yield StreamEvent(
                        type=StreamEventType.USAGE,
                        sequence=sequence,
                        data=self._normalize_usage(usage),
                    )
                    sequence += 1
                elif event_type in {"response.failed", "error"}:
                    protocol_evidence["terminal_event"] = event_type
                    failed_usage = (event.get("response") or {}).get("usage")
                    if isinstance(failed_usage, dict):
                        yield StreamEvent(
                            type=StreamEventType.USAGE,
                            sequence=sequence,
                            data=self._normalize_usage(failed_usage),
                        )
                        sequence += 1
                    error = (
                        event.get("error")
                        or (event.get("response") or {}).get("error")
                        or {}
                    )
                    raise ModelProviderError(
                        "provider_unavailable",
                        "OpenAI stream failed.",
                        retryable=True,
                        raw_error=provider_error_diagnostic(
                            {"error": error}, http_status=200
                        ),
                        transport_attempts=attempts,
                    )

        if not final_payload:
            raise ModelProviderError(
                "response_parse_error",
                "OpenAI stream ended without a terminal response event.",
                transport_attempts=attempts,
            )
        response = self._parse_response(
            final_payload,
            request,
            latency_ms=self._elapsed_ms(started),
            attempts=attempts,
        )
        if reasoning_summary_parts and not response.reasoning_blocks:
            response = response.model_copy(
                update={
                    "reasoning_blocks": [
                        ReasoningPresentation(
                            kind=ReasoningPresentationKind.SUMMARY,
                            block_id="reasoning-0",
                            status=ReasoningBlockStatus.COMPLETED,
                            text="".join(reasoning_summary_parts),
                            reasoning_tokens=response.reasoning_tokens,
                        )
                    ]
                }
            )
        if response.reasoning_blocks:
            if not reasoning_started:
                reasoning_started = True
                yield StreamEvent(
                    type=StreamEventType.REASONING_STARTED,
                    sequence=sequence,
                    data={
                        "block_id": response.reasoning_blocks[0].block_id,
                        "kind": response.reasoning_blocks[0].kind.value,
                    },
                )
                sequence += 1
            yield StreamEvent(
                type=StreamEventType.REASONING_COMPLETED,
                sequence=sequence,
                data={"block": response.reasoning_blocks[0].model_dump(mode="json")},
            )
            sequence += 1
        yield StreamEvent(
            type=StreamEventType.COMPLETED,
            sequence=sequence,
            data={"response": response.model_dump(mode="json")},
            private_data={
                "provider_continuation_state": response.provider_continuation_state.model_dump(
                    mode="json"
                )
            }
            if response.provider_continuation_state
            else {},
        )

    def _build_payload(self, request: ModelRequest, *, stream: bool) -> dict[str, Any]:
        """Preserve ordered assistant calls and per-round encrypted reasoning in Responses input."""

        input_items: list[dict[str, Any]] = []
        continuation_state = request.provider_continuation_state
        if (
            continuation_state
            and continuation_state.kind
            is ProviderContinuationKind.OPENAI_ENCRYPTED_ITEMS
        ):
            input_items.extend(
                self._reasoning_items_for_replay(continuation_state)
            )
        for message in request.messages:
            if message.role is MessageRole.TOOL:
                input_items.append(
                    {
                        "type": "function_call_output",
                        "call_id": message.tool_call_id,
                        "output": message.content,
                    }
                )
            else:
                state = message._provider_continuation_state
                if (
                    state
                    and state.kind is ProviderContinuationKind.OPENAI_ENCRYPTED_ITEMS
                ):
                    input_items.extend(self._reasoning_items_for_replay(state))
                if message.content:
                    input_items.append(
                        {
                            "role": message.role.value,
                            "content": native_content_blocks(message, self.name)
                            if message.attachments
                            else message.content,
                        }
                    )
                input_items.extend(
                    {
                        "type": "function_call",
                        "call_id": call.id,
                        "name": call.name,
                        "arguments": json.dumps(call.arguments),
                    }
                    for call in message.tool_calls
                )
        payload: dict[str, Any] = {
            "model": request.model,
            "input": input_items,
            "stream": stream,
            "store": False,
        }
        if request.system_instruction:
            payload["instructions"] = request.system_instruction
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            payload["max_output_tokens"] = request.max_output_tokens
        if request.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.input_schema,
                    "strict": tool.strict,
                }
                for tool in request.tools
            ]
        if request.output_schema:
            payload["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": "nexuspilot_output",
                    "strict": True,
                    "schema": request.output_schema,
                }
            }
        if request.reasoning:
            provider_effort = self._provider_reasoning_effort(request)
            payload["reasoning"] = {
                "effort": provider_effort,
                **({"summary": "auto"} if request.reasoning.enabled else {}),
            }
            if request.reasoning.enabled:
                payload["include"] = ["reasoning.encrypted_content"]
        return payload

    def _parse_response(
        self,
        payload: dict[str, Any],
        request: ModelRequest,
        *,
        latency_ms: int,
        attempts: list,
    ) -> ModelResponse:
        """Normalize terminal Responses output; reject failed or unknown lifecycle states."""

        if payload.get("status") not in {"completed", "incomplete"} or payload.get(
            "error"
        ):
            diagnostic = provider_error_diagnostic(payload, http_status=200)
            usage = payload.get("usage")
            failed_response = None
            if isinstance(usage, dict) and usage:
                failed_response = ModelResponse(
                    **self._normalize_usage(usage),
                    finish_reason="error",
                    latency_ms=latency_ms,
                    raw_response={**diagnostic, "usage_complete": False},
                    transport_attempts=attempts,
                )
            raise ModelProviderError(
                "provider_unavailable"
                if payload.get("status") == "failed"
                else "response_parse_error",
                "OpenAI response did not complete successfully.",
                raw_error=diagnostic,
                response=failed_response,
                transport_attempts=attempts,
            )

        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        reasoning_summary_parts: list[str] = []
        encrypted_reasoning_items: list[dict[str, Any]] = []
        for item in payload.get("output") or []:
            if item.get("type") == "message":
                for content in item.get("content") or []:
                    if content.get("type") == "output_text":
                        text_parts.append(content.get("text", ""))
            elif item.get("type") == "function_call":
                tool_calls.append(
                    ToolCall(
                        id=item.get("call_id") or item.get("id", ""),
                        name=item.get("name", ""),
                        arguments=parse_json_arguments(
                            item.get("arguments", "{}"), context="tool call"
                        ),
                    )
                )
            elif item.get("type") == "reasoning":
                for summary_item in item.get("summary") or []:
                    if summary_item.get("type") == "summary_text":
                        summary_text = summary_item.get("text")
                        if isinstance(summary_text, str) and summary_text:
                            reasoning_summary_parts.append(summary_text)
                encrypted_content = item.get("encrypted_content")
                if isinstance(encrypted_content, str) and encrypted_content:
                    encrypted_reasoning_items.append(
                        {
                            "id": item.get("id"),
                            "type": "reasoning",
                            "encrypted_content": encrypted_content,
                            "summary": item.get("summary") or [],
                        }
                    )
        text = "".join(text_parts) or None
        usage = payload.get("usage") or {}
        input_details = usage.get("input_tokens_details") or {}
        output_details = usage.get("output_tokens_details") or {}
        reasoning_tokens = output_details.get("reasoning_tokens")
        if not isinstance(reasoning_tokens, int):
            reasoning_tokens = None
        incomplete = payload.get("incomplete_details") or {}
        finish_reason = (
            incomplete.get("reason")
            if payload.get("status") == "incomplete"
            else "tool_calls"
            if tool_calls and not text
            else "stop"
        )
        reasoning_text = "".join(reasoning_summary_parts) or None
        if reasoning_text:
            reasoning_blocks = [
                ReasoningPresentation(
                    kind=ReasoningPresentationKind.SUMMARY,
                    block_id="reasoning-0",
                    status=ReasoningBlockStatus.COMPLETED,
                    text=reasoning_text,
                    reasoning_tokens=reasoning_tokens,
                )
            ]
        elif reasoning_tokens is not None or encrypted_reasoning_items:
            reasoning_blocks = [
                ReasoningPresentation(
                    kind=ReasoningPresentationKind.STATUS,
                    block_id="reasoning-0",
                    status=ReasoningBlockStatus.COMPLETED,
                    reasoning_tokens=reasoning_tokens,
                )
            ]
        else:
            reasoning_blocks = []
        provider_continuation_state = (
            ProviderContinuationState(
                kind=ProviderContinuationKind.OPENAI_ENCRYPTED_ITEMS,
                provider_response_id=payload.get("id"),
                encrypted_reasoning_items=encrypted_reasoning_items,
            )
            if encrypted_reasoning_items
            else None
        )
        response = ModelResponse(
            text=text,
            tool_calls=tool_calls,
            finish_reason=finish_reason or payload.get("status", "stop"),
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            cached_tokens=input_details.get("cached_tokens"),
            cache_miss_tokens=self._cache_miss_tokens(usage),
            reasoning_tokens=reasoning_tokens,
            reasoning_blocks=reasoning_blocks,
            provider_continuation_state=provider_continuation_state,
            latency_ms=latency_ms,
            provider_request_id=payload.get("id"),
            raw_response=self._sanitize_raw_response(payload),
            transport_attempts=attempts,
        )

        return validate_structured_response(response, request)

    def _normalize_usage(self, usage: dict[str, Any]) -> dict[str, Any]:
        """Map Responses usage to the stable stream usage event."""

        return {
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "cached_tokens": (usage.get("input_tokens_details") or {}).get(
                "cached_tokens"
            ),
            "cache_miss_tokens": self._cache_miss_tokens(usage),
            "reasoning_tokens": (usage.get("output_tokens_details") or {}).get(
                "reasoning_tokens"
            ),
        }

    def _cache_miss_tokens(self, usage: dict[str, Any]) -> int | None:
        """Derive non-cached input from the provider's inclusive input-token total."""

        input_tokens = usage.get("input_tokens")
        cached_tokens = (usage.get("input_tokens_details") or {}).get("cached_tokens")
        if isinstance(input_tokens, int) and isinstance(cached_tokens, int):
            return max(0, input_tokens - cached_tokens)
        return None

    def _headers(self) -> dict[str, str]:
        """Return OpenAI authentication and JSON headers."""

        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _reasoning_items_for_replay(state: ProviderContinuationState) -> list[dict[str, Any]]:
        """Supply the required summary list when replaying older saved items."""
        return [{"summary": [], **item} for item in state.encrypted_reasoning_items]

    def _sanitize_raw_response(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Remove encrypted continuation material from the ordinary audit payload."""

        sanitized = json.loads(json.dumps(payload))
        for item in sanitized.get("output") or []:
            if isinstance(item, dict):
                item.pop("encrypted_content", None)
        return sanitized

    def _validate_request(self, request: ModelRequest) -> None:
        """Reject wrong routing and portable capabilities not implemented by this codec."""

        if request.provider is not self.name:
            raise ModelProviderError(
                "invalid_request", "Request was routed to the wrong provider."
            )
        if request.json_object_output:
            raise ModelProviderError(
                "unsupported_capability",
                "OpenAI JSON object output is not implemented by this codec.",
            )
        if request.reasoning:
            provider_effort = self._provider_reasoning_effort(request)
            if provider_effort not in {
                "none",
                "minimal",
                "low",
                "medium",
                "high",
                "xhigh",
            }:
                raise ModelProviderError(
                    "unsupported_capability",
                    f"OpenAI does not support native reasoning effort '{provider_effort}'.",
                )

    @staticmethod
    def _provider_reasoning_effort(request: ModelRequest) -> str:
        """Return the resolved OpenAI effort, including `none` for explicit disablement."""

        if request.reasoning is None:
            raise ModelProviderError(
                "invalid_request",
                "OpenAI reasoning effort requires a reasoning configuration.",
            )
        if not request.reasoning.enabled:
            return "none"
        provider_value = (
            request.resolved_reasoning.provider_value
            if request.resolved_reasoning is not None
            else request.reasoning.effort.value
            if request.reasoning.effort is not None
            else "medium"
        )
        if not isinstance(provider_value, str):
            raise ModelProviderError(
                "unsupported_capability",
                "OpenAI reasoning effort mapping must resolve to a string.",
            )
        return provider_value

    def _elapsed_ms(self, started: float) -> int:
        """Return total call latency using a monotonic clock."""

        return max(0, int((time.perf_counter() - started) * 1000))
