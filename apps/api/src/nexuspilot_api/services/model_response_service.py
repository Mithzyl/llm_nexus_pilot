"""Coordinate provider calls with durable model and transport-attempt records."""

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from contextlib import aclosing, nullcontext
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from anyio import CancelScope
from fastapi import HTTPException, status
from nexuspilot_models.contracts import (
    Message,
    MessageRole,
    ModelReasoningCapabilities,
    ModelRequest,
    ModelResponse,
    ProviderContinuationState,
    ProviderName,
    ReasoningBlockStatus,
    ReasoningDisplayPolicy,
    ReasoningPresentation,
    ReasoningPresentationKind,
    StreamEvent,
    StreamEventType,
)
from nexuspilot_models.errors import ModelProviderError
from nexuspilot_models.pricing import PriceCatalog
from nexuspilot_models.providers.common import preserve_stream_usage
from nexuspilot_models.registry import ProviderRegistry
from nexuspilot_models.stream_progress import interrupted_stream_progress
from nexuspilot_models.transport import single_dispatch
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexuspilot_api.core.config import Settings, get_settings
from nexuspilot_api.core.errors import InvalidRequestError
from nexuspilot_api.features.identity.services.user_instructions import apply_run_instructions
from nexuspilot_api.infrastructure.object_storage import ObjectStorage
from nexuspilot_api.infrastructure.provider_continuation_store import (
    ProviderContinuationStateError,
    ProviderContinuationStore,
)
from nexuspilot_api.models import (
    AttemptStatus,
    LlmContextBuild,
    LlmModelAttempt,
    LlmModelTransportAttempt,
    LlmProviderContinuationState,
    LlmReasoningBlock,
    LlmRun,
    LlmRunModelRoute,
    new_id,
)
from nexuspilot_api.schemas.context_builds import (
    ContextBuildCreate,
    RuntimeContextSourceReferences,
)
from nexuspilot_api.schemas.responses import ResponsesRequest, ResponsesResult, ResponseUsage
from nexuspilot_api.services.context_builder_service import build_runtime_context
from nexuspilot_api.services.lookups import require_run, require_task
from nexuspilot_api.services.model_input_manifest import (
    RuntimeSourceInput,
    build_delegated_source_manifest,
    build_effective_request_audit,
    build_runtime_source_manifest,
    build_tool_input_manifest,
)
from nexuspilot_api.services.model_pool_routing import dispatch_timeouts
from nexuspilot_api.services.model_reasoning_policy_service import (
    resolve_registered_model_reasoning,
)
from nexuspilot_api.services.model_reasoning_service import (
    project_reasoning_presentation,
    project_reasoning_stream_event,
    record_model_response_event,
)
from nexuspilot_api.services.model_stream_progress_store import persist_stream_progress
from nexuspilot_api.services.parsed_artifact_service import validate_parsed_context_sources
from nexuspilot_api.services.run_cancellation_watch import watch_run_cancellation
from nexuspilot_api.services.tool_context import (
    estimate_messages_tokens,
    estimate_text_tokens,
    project_tool_history,
)

STREAM_PROGRESS_INTERVAL_SECONDS = 2.0


def calculate_prompt_prefix_fingerprint(request: ModelRequest) -> str | None:
    """Hash cache-relevant instructions and contracts without retaining prompt content.

    Dynamic conversation messages are deliberately excluded so callers can compare
    requests that share the same platform-controlled prefix. Provider and model are
    stored separately on the model attempt and must remain part of diagnostic grouping.
    """

    if (
        request.system_instruction is None
        and not request.tools
        and request.output_schema is None
        and not request.json_object_output
        and request.reasoning is None
        and request.resolved_reasoning is None
    ):
        return None
    prefix_contract = {
        "system_instruction": request.system_instruction,
        "tools": [tool.model_dump(mode="json") for tool in request.tools],
        "output_schema": request.output_schema,
        "json_object_output": request.json_object_output,
        "reasoning": (request.reasoning.model_dump(mode="json") if request.reasoning else None),
        "reasoning_resolution": (
            request.resolved_reasoning.model_dump(mode="json")
            if request.resolved_reasoning
            else None
        ),
    }
    serialized_prefix = json.dumps(
        prefix_contract,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized_prefix.encode()).hexdigest()


def response_from_stream_completion(event: StreamEvent) -> ModelResponse:
    """Restore a normalized response and its private continuation without exposing it publicly."""
    response_data = event.data.get("response")
    if not isinstance(response_data, dict):
        raise ModelProviderError(
            "response_parse_error",
            "Provider stream completed without a normalized response.",
        )
    response = ModelResponse.model_validate(response_data)
    private_continuation = event.private_data.get("provider_continuation_state")
    if isinstance(private_continuation, dict):
        response.provider_continuation_state = ProviderContinuationState.model_validate(
            private_continuation
        )
    return response


def advances_model_output(event: StreamEvent) -> bool:
    """Recognize generated data, not transport heartbeats, empty deltas or billing updates."""
    if event.type == StreamEventType.TOOL_CALL_DELTA:
        return bool(event.data.get("arguments_delta")) or isinstance(
            event.data.get("arguments"), dict
        )
    return event.type in {
        StreamEventType.TEXT_DELTA,
        StreamEventType.REASONING_RAW_DELTA,
        StreamEventType.REASONING_SUMMARY_DELTA,
    } and bool(event.data.get("delta"))


def _requires_single_dispatch(payload: ResponsesRequest) -> bool:
    """Own retries at the pool or standard API boundary, including explicitly named models."""
    return payload._pool_routed or payload._standard_owner is not None


async def bounded_provider_stream(
    events: AsyncIterator[StreamEvent], idle_seconds: float, *, prevent_retries: bool = False,
    first_wait: float | None = None,
) -> AsyncIterator[StreamEvent]:
    """Budget only time waiting on the adapter, excluding persistence and client backpressure.

    Repeated non-output frames spend the same allowance. Keep the caller's overall
    deadline and explicit cancellation independent of this per-progress timeout.
    Limit pool and standard API sends inside the iterator, never across a yield to a consumer.
    """
    loop = asyncio.get_running_loop()
    remaining = first_wait if first_wait is not None else idle_seconds
    async with aclosing(events):
        while True:
            if remaining <= 0:
                raise TimeoutError("No provider output")
            started = loop.time()
            with single_dispatch() if prevent_retries else nullcontext():
                async with asyncio.timeout(remaining):
                    event = await anext(events, None)
            if event is None:
                return
            if advances_model_output(event):
                remaining = idle_seconds
            else:
                remaining -= loop.time() - started
            yield event


class ModelInvocationService:
    """Execute a routed model request while keeping MySQL as the source of execution truth."""

    def __init__(
        self,
        *,
        registry: ProviderRegistry,
        prices: PriceCatalog,
        db_session: AsyncSession,
        storage: ObjectStorage,
        settings: Settings | None = None,
    ) -> None:
        """Bind Provider and persistence dependencies with validated settings."""

        selected_settings = settings or get_settings()
        self.registry = registry
        self.prices = prices
        self.db_session = db_session
        self.storage = storage
        self.settings = selected_settings
        self.continuation_store = ProviderContinuationStore(
            db_session=db_session,
            storage=storage,
            settings=selected_settings,
        )

    async def generate(
        self,
        payload: ResponsesRequest,
        *,
        context_source_references: RuntimeContextSourceReferences | None = None,
        tool_messages: list[Message] | None = None,
        request_type: str | None = None,
        defer_structured_validation: bool = False,
        on_text_delta=None,
        tool_history_before_input: bool = False,
        runtime_source_input: RuntimeSourceInput | None = None,
    ) -> ResponsesResult:
        """Execute a response; append server-owned tool history after persisted base Context.

        Tool history is internal. For corrections it precedes the final user instruction.
        Effective messages/options and explicitly supplied runtime source paths are
        stored in the private request audit; arbitrary HTTP input cannot set those paths.
        Workflow-only deferred JSON validation preserves generation usage before node repair.
        Text callbacks retain private continuation and reset the idle wait on provider progress.
        Only a verified rejection before any output can retry the original, unmodified input.
        """

        original_payload = payload
        started = asyncio.get_running_loop().time()
        model_attempt_id = new_id()
        from nexuspilot_api.services.prompt_scene_service import apply_scene
        payload = await apply_scene(self.db_session, payload)
        request, context_build_id = await self._apply_runtime_context(
            payload,
            payload.to_model_request(),
            model_attempt_id,
            context_source_references=(
                context_source_references or payload.context_source_references
            ),
        )
        request = await apply_run_instructions(
            self.db_session, self.storage, payload.run_id, request
        )
        request = await self._append_tool_history(
            request, context_build_id, tool_messages,
            tool_history_before_input=tool_history_before_input,
        )
        request = await resolve_registered_model_reasoning(self.db_session, request)
        request._defer_structured_validation = defer_structured_validation
        model_attempt = await self._start_model_attempt(
            payload,
            request=request,
            attempt_id=model_attempt_id,
            context_build_id=context_build_id,
            prompt_prefix_fingerprint=calculate_prompt_prefix_fingerprint(request),
            request_type=request_type,
            runtime_source_input=runtime_source_input,
        )
        provider_dispatch_may_have_started = False
        received_event = False
        try:
            provider = self.registry.resolve(request.provider, request.model)
            capabilities = self.registry.reasoning_capabilities(
                request.provider,
                request.model,
            )
            request = await self._load_provider_continuation(payload, request)
            # The platform deadline remains authoritative even when a provider
            # adapter or custom transport fails to enforce its own timeout.
            overall, first_wait = dispatch_timeouts(
                payload, self.settings.model_idle_timeout_seconds
            )
            provider_dispatch_may_have_started = True
            prevent_retries = _requires_single_dispatch(payload)
            async with watch_run_cancellation(
                self.db_session, payload.run_id, attempt_id=model_attempt_id
            ), asyncio.timeout(
                overall
            ), persist_stream_progress(
                self.db_session, self.storage, request,
                attempt_id=model_attempt.attempt_id,
                interval_seconds=STREAM_PROGRESS_INTERVAL_SECONDS,
            ) as progress:
                if on_text_delta is None:
                    # Some adapters collect an internal SSE stream even for generate().
                    idle = self.settings.model_idle_timeout_seconds
                    loop = asyncio.get_running_loop()
                    async with asyncio.timeout(first_wait) as guard:
                        progress.on_output = lambda: guard.reschedule(loop.time() + idle)
                        try:
                            with single_dispatch() if prevent_retries else nullcontext():
                                response = await provider.generate(request)
                        finally:
                            progress.on_output = None
                else:
                    response = None
                    async for event in bounded_provider_stream(
                        provider.stream(request), self.settings.model_idle_timeout_seconds,
                        prevent_retries=prevent_retries, first_wait=first_wait,
                    ):
                        received_event = True
                        if event.type == StreamEventType.TEXT_DELTA:
                            await on_text_delta(event.data.get("delta", ""))
                        elif event.type == StreamEventType.COMPLETED:
                            response = response_from_stream_completion(event)
                        elif event.type == StreamEventType.FAILED:
                            raise ModelProviderError(
                                "provider_stream_failed", "Provider stream failed."
                            )
                    if response is None:
                        raise ModelProviderError(
                            "provider_stream_incomplete", "Provider stream did not complete."
                        )
            response = self._apply_price(response, request.provider, request.model)
            response = self._project_response_reasoning(
                response,
                attempt_id=model_attempt.attempt_id,
                capabilities=capabilities,
                display_policy=payload.reasoning_display_policy,
            )
            await self._complete_model_attempt_resiliently(model_attempt, response)
            return self._to_result(
                model_attempt.attempt_id,
                request.provider,
                request.model,
                response,
            )
        except TimeoutError as exc:
            error = ModelProviderError(
                "timeout",
                "Model provider request timed out.",
                retryable=True,
            )
            error.stream_progress = interrupted_stream_progress(exc)
            await self._fail_model_attempt(model_attempt, error)
            raise error from exc
        except asyncio.CancelledError as exc:
            # ASGI streaming uses level-triggered cancellation: shield only the
            # terminal persistence, never provider execution or new tool work.
            with CancelScope(shield=True):
                if provider_dispatch_may_have_started:
                    await self._mark_model_attempt_outcome_unknown(
                        model_attempt,
                        progress=interrupted_stream_progress(exc),
                    )
                else:
                    await self._cancel_model_attempt(model_attempt)
            raise
        except ModelProviderError as error:
            if await self._record_rejection(model_attempt, payload, error, received_event):
                from nexuspilot_api.services.model_failover import replacement_request

                replacement = await replacement_request(
                    self, original_payload, model_attempt_id, started, tool_messages=tool_messages
                )
                if replacement is not None:
                    return await self.generate(
                        replacement,
                        context_source_references=context_source_references,
                        request_type=request_type,
                        defer_structured_validation=defer_structured_validation,
                        on_text_delta=on_text_delta,
                        tool_history_before_input=tool_history_before_input,
                        runtime_source_input=runtime_source_input,
                    )
                # The recorded rejection is definitive; restarting a whole Agent is not safe.
                error.retryable = False
                raise
            error.execution_rejected = False
            await self._fail_model_attempt(model_attempt, error)
            raise
        except Exception as exc:
            error = ModelProviderError("internal_error", "Model response processing failed.")
            await self._fail_model_attempt(model_attempt, error)
            raise error from exc

    async def _append_tool_history(
        self,
        request: ModelRequest,
        context_build_id: str | None,
        tool_messages: list[Message] | None,
        *,
        tool_history_before_input: bool = False,
    ) -> ModelRequest:
        """Project history without mutation; keep correction instructions after old tool results."""
        if tool_messages:
            if context_build_id:
                context = await self.db_session.get(LlmContextBuild, context_build_id)
                if context:
                    # Recount actual messages, including old builds recorded in bytes.
                    base = estimate_messages_tokens(request.messages)
                    base += estimate_text_tokens(json.dumps(
                        [tool.model_dump(mode="json") for tool in request.tools],
                        ensure_ascii=False,
                    ))
                    if request.system_instruction:
                        base += estimate_text_tokens(request.system_instruction)
                    if request.output_schema:
                        base += estimate_text_tokens(json.dumps(request.output_schema))
                    if request.provider_continuation_state:
                        base += estimate_text_tokens(
                            request.provider_continuation_state.model_dump_json()
                        )
                    if request.native_input_capabilities:
                        base += (
                            request.native_input_capabilities.input_token_reserve_per_file
                            * sum(len(message.attachments) for message in request.messages)
                        )
                    available = context.token_budget - context.reserved_output_tokens - base
                    try:
                        tool_messages = project_tool_history(tool_messages, token_budget=available)
                    except ValueError as error:
                        raise InvalidRequestError(str(error)) from error
            if tool_history_before_input:
                if not request.messages or request.messages[-1].role is not MessageRole.USER:
                    raise InvalidRequestError("Output repair requires a final user instruction")
                messages = [*request.messages[:-1], *tool_messages, request.messages[-1]]
            else:
                messages = [*request.messages, *tool_messages]
            request = request.model_copy(update={"messages": messages})
        return request

    async def stream(
        self,
        payload: ResponsesRequest,
        *,
        context_source_references: RuntimeContextSourceReferences | None = None,
        tool_messages: list[Message] | None = None,
        record_events: bool = True,
        request_type: str | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Stream one round; only a rejection before any provider event permits a replacement."""

        from nexuspilot_api.services.quick_response_recovery import completed_response

        original_payload = payload
        started = asyncio.get_running_loop().time()
        recovered = await completed_response(self, payload)
        if recovered is not None:
            yield StreamEvent(type=StreamEventType.COMPLETED, sequence=1,
                response_id=recovered.id,
                data={"attempt_id": recovered.id, "response": recovered.model_dump(mode="json")})
            return

        model_attempt_id = new_id()
        from nexuspilot_api.services.prompt_scene_service import apply_scene
        payload = await apply_scene(self.db_session, payload)
        request, context_build_id = await self._apply_runtime_context(
            payload,
            payload.to_model_request(),
            model_attempt_id,
            context_source_references=(
                context_source_references or payload.context_source_references
            ),
        )
        request = await apply_run_instructions(
            self.db_session, self.storage, payload.run_id, request
        )
        request = await self._append_tool_history(request, context_build_id, tool_messages)
        request = await resolve_registered_model_reasoning(self.db_session, request)
        model_attempt = await self._start_model_attempt(
            payload,
            request=request,
            attempt_id=model_attempt_id,
            context_build_id=context_build_id,
            prompt_prefix_fingerprint=calculate_prompt_prefix_fingerprint(request),
            request_type=request_type,
        )
        sequence = 0
        active_reasoning_blocks: dict[str, dict[str, str]] = {}
        provider_dispatch_may_have_started = False
        received_event = False
        try:
            provider = self.registry.resolve(request.provider, request.model)
            capabilities = self.registry.reasoning_capabilities(
                request.provider,
                request.model,
            )
            request = await self._load_provider_continuation(payload, request)
            overall, first_wait = dispatch_timeouts(
                payload, self.settings.model_idle_timeout_seconds
            )
            provider_dispatch_may_have_started = True
            async for event in self._stream_provider_with_deadline(
                provider,
                request,
                timeout_seconds=overall,
                first_wait=first_wait,
                run_id=payload.run_id,
                attempt_id=model_attempt.attempt_id,
                prevent_retries=_requires_single_dispatch(payload),
            ):
                received_event = True
                event = self._scope_reasoning_event(event, model_attempt.attempt_id)
                if event.type in {
                    StreamEventType.REASONING_STARTED,
                    StreamEventType.REASONING_RAW_DELTA,
                    StreamEventType.REASONING_SUMMARY_DELTA,
                    StreamEventType.REASONING_COMPLETED,
                    StreamEventType.REASONING_INTERRUPTED,
                }:
                    projected_event = project_reasoning_stream_event(
                        event,
                        capabilities=capabilities,
                        display_policy=payload.reasoning_display_policy,
                    )
                    if projected_event is None:
                        continue
                    event = projected_event
                event_data = {**event.data, "attempt_id": model_attempt.attempt_id}
                if event.type is StreamEventType.USAGE and "usage" not in event_data:
                    event_data = {
                        "attempt_id": model_attempt.attempt_id,
                        "usage": event.data,
                    }
                self._update_active_reasoning_blocks(
                    active_reasoning_blocks,
                    event.type,
                    event_data,
                )
                if event.type is StreamEventType.COMPLETED:
                    response = response_from_stream_completion(event)
                    response = self._apply_price(response, request.provider, request.model)
                    response = self._project_response_reasoning(
                        response,
                        attempt_id=model_attempt.attempt_id,
                        capabilities=capabilities,
                        display_policy=payload.reasoning_display_policy,
                    )
                    await self._complete_model_attempt_resiliently(model_attempt, response)
                    event_data["response"] = self._to_result(
                        model_attempt.attempt_id,
                        request.provider,
                        request.model,
                        response,
                    ).model_dump(mode="json")
                sequence += 1
                public_event = event.model_copy(
                    update={
                        "sequence": sequence,
                        "response_id": model_attempt.attempt_id,
                        "run_id": model_attempt.run_id,
                        "step_id": model_attempt.task_id,
                        "timestamp_ms": int(datetime.now(UTC).timestamp() * 1000),
                        "data": event_data,
                    }
                )
                await self._record_first_visible_token(model_attempt, public_event)
                if record_events:
                    await record_model_response_event(
                        self.db_session,
                        attempt_id=model_attempt.attempt_id,
                        event=public_event,
                    )
                yield public_event
        except GeneratorExit:
            # A stream consumer may close between chunks without cancelling a pending read.
            # Only an unfinished dispatch becomes unknown; persisted usage is never replaced.
            if provider_dispatch_may_have_started and model_attempt.status == AttemptStatus.STARTED:
                with CancelScope(shield=True):
                    await self._mark_model_attempt_outcome_unknown(model_attempt)
            raise
        except asyncio.CancelledError as exc:
            with CancelScope(shield=True):
                if provider_dispatch_may_have_started:
                    await self._mark_model_attempt_outcome_unknown(
                        model_attempt, progress=interrupted_stream_progress(exc),
                    )
                else:
                    await self._cancel_model_attempt(model_attempt)
            raise
        except ModelProviderError as error:
            model_attempt_id = model_attempt.attempt_id
            model_attempt_run_id = model_attempt.run_id
            model_attempt_task_id = model_attempt.task_id
            model_attempt_started_at = model_attempt.started_at
            model_attempt_first_visible_token_at = model_attempt.first_visible_token_at
            rejected = await self._record_rejection(model_attempt, payload, error, received_event)
            if rejected:
                from nexuspilot_api.services.model_failover import replacement_request

                replacement = await replacement_request(
                    self, original_payload, model_attempt_id, started, tool_messages=tool_messages
                )
                if replacement is not None:
                    async with aclosing(self.stream(
                        replacement, context_source_references=context_source_references,
                        record_events=record_events, request_type=request_type,
                    )) as events:
                        async for item in events:
                            yield item
                    return
            else:
                await self._fail_model_attempt(model_attempt, error)
            sequence, interrupted_events = await self._record_interrupted_reasoning_events(
                active_reasoning_blocks,
                sequence=sequence,
                attempt_id=model_attempt_id,
                run_id=model_attempt_run_id,
                task_id=model_attempt_task_id,
                display_policy=payload.reasoning_display_policy,
                started_at=model_attempt_started_at,
                first_visible_token_at=model_attempt_first_visible_token_at,
                record_events=record_events,
            )
            for interrupted_event in interrupted_events:
                yield interrupted_event
            failure_event = StreamEvent(
                type=StreamEventType.FAILED,
                sequence=sequence + 1,
                response_id=model_attempt_id,
                run_id=model_attempt_run_id,
                step_id=model_attempt_task_id,
                timestamp_ms=int(datetime.now(UTC).timestamp() * 1000),
                data={
                    "attempt_id": model_attempt_id,
                    "error": {"type": error.error_type, "message": error.message},
                },
            )
            if record_events:
                await record_model_response_event(
                    self.db_session,
                    attempt_id=model_attempt_id,
                    event=failure_event,
                )
            yield failure_event
        except Exception:
            model_attempt_id = model_attempt.attempt_id
            model_attempt_run_id = model_attempt.run_id
            model_attempt_task_id = model_attempt.task_id
            model_attempt_started_at = model_attempt.started_at
            model_attempt_first_visible_token_at = model_attempt.first_visible_token_at
            error = ModelProviderError("internal_error", "Model stream processing failed.")
            await self._fail_model_attempt(model_attempt, error)
            sequence, interrupted_events = await self._record_interrupted_reasoning_events(
                active_reasoning_blocks,
                sequence=sequence,
                attempt_id=model_attempt_id,
                run_id=model_attempt_run_id,
                task_id=model_attempt_task_id,
                display_policy=payload.reasoning_display_policy,
                started_at=model_attempt_started_at,
                first_visible_token_at=model_attempt_first_visible_token_at,
                record_events=record_events,
            )
            for interrupted_event in interrupted_events:
                yield interrupted_event
            failure_event = StreamEvent(
                type=StreamEventType.FAILED,
                sequence=sequence + 1,
                response_id=model_attempt_id,
                run_id=model_attempt_run_id,
                step_id=model_attempt_task_id,
                timestamp_ms=int(datetime.now(UTC).timestamp() * 1000),
                data={
                    "attempt_id": model_attempt_id,
                    "error": {"type": error.error_type, "message": error.message},
                },
            )
            if record_events:
                await record_model_response_event(
                    self.db_session,
                    attempt_id=model_attempt_id,
                    event=failure_event,
                )
            yield failure_event

    @preserve_stream_usage
    async def _stream_provider_with_deadline(
        self,
        provider: Any,
        request: ModelRequest,
        *,
        timeout_seconds: float | None,
        run_id: str,
        attempt_id: str | None = None,
        prevent_retries: bool = False,
        first_wait: float | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Enforce stream deadlines and turn a failed frame or premature EOF into one error.

        Disable internal HTTP retries when requested. Raise within usage capture so the caller
        persists partial accounting and releases the slot before publishing a failure event.
        """

        try:
            progress_context = (
                persist_stream_progress(
                    self.db_session, self.storage, request, attempt_id=attempt_id,
                    interval_seconds=STREAM_PROGRESS_INTERVAL_SECONDS,
                )
                if attempt_id else nullcontext()
            )
            async with (
                watch_run_cancellation(self.db_session, run_id, attempt_id=attempt_id),
                asyncio.timeout(timeout_seconds),
                progress_context,
                aclosing(bounded_provider_stream(
                    provider.stream(request), self.settings.model_idle_timeout_seconds,
                    prevent_retries=prevent_retries, first_wait=first_wait,
                )) as events,
            ):
                async for event in events:
                    if event.type == StreamEventType.FAILED:
                        raise ModelProviderError(
                            "provider_stream_failed", "Provider stream failed."
                        )
                    yield event
                    if event.type == StreamEventType.COMPLETED:
                        return
                raise ModelProviderError(
                    "provider_stream_incomplete", "Provider stream did not complete."
                )
        except TimeoutError as exc:
            raise ModelProviderError(
                "timeout",
                "Model provider stream timed out.",
                retryable=True,
            ) from exc

    async def _start_model_attempt(
        self,
        payload: ResponsesRequest,
        *,
        request: ModelRequest,
        attempt_id: str,
        context_build_id: str | None,
        prompt_prefix_fingerprint: str | None,
        request_type: str | None = None,
        runtime_source_input: RuntimeSourceInput | None = None,
    ) -> LlmModelAttempt:
        """Save projected messages, options and native/delegated source hashes before dispatch.

        Bind HTTP ownership, App quota and any pool slot atomically with STARTED.
        Serialize unanchored callers against an explicit standalone claim of the same Run.
        Bodies and the input manifest stay in object storage; SQL retains the URI.
        Private continuation is omitted. This record proves prepared input, not
        provider receipt or comprehension, including attempts cancelled before dispatch.
        """

        if not (payload._standard_owner or payload.current_user_message_id or payload.task_id):
            from nexuspilot_api.services.standard_ownership import require_composable_run

            await require_composable_run(self.db_session, payload.run_id, lock_run=True)
        else:
            await require_run(self.db_session, payload.run_id)
        if payload.task_id:
            task = await require_task(self.db_session, payload.task_id)
            if task.run_id != payload.run_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Task does not belong to the run",
                )
        if payload.idempotency_key:
            existing = await self.db_session.scalar(
                select(LlmModelAttempt).where(
                    LlmModelAttempt.request_key == payload.idempotency_key
                )
            )
            if existing:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Idempotency key already belongs to model attempt {existing.attempt_id}"
                    ),
                )
        agent_role = payload.metadata.get("agent_role")
        if agent_role is not None and not 1 <= len(agent_role) <= 64:
            raise InvalidRequestError("agent_role metadata must contain 1 to 64 characters")
        model_attempt = LlmModelAttempt(
            attempt_id=attempt_id,
            run_id=payload.run_id,
            task_id=payload.task_id,
            context_build_id=context_build_id,
            provider=payload.provider.value,
            model=payload.model,
            request_type=request_type or ("stream" if payload.stream else "generation"),
            request_key=payload.idempotency_key,
            prompt_prefix_fingerprint=prompt_prefix_fingerprint,
            agent_role=agent_role,
            retry_count=0,
            status=AttemptStatus.STARTED,
            reasoning_display_policy=payload.reasoning_display_policy.value,
            reasoning_enabled=(
                request.reasoning.enabled if request.reasoning is not None else None
            ),
            reasoning_effort=(
                request.reasoning.effort.value
                if request.reasoning is not None and request.reasoning.effort is not None
                else None
            ),
            reasoning_source=(
                request.resolved_reasoning.source.value
                if request.resolved_reasoning is not None
                else None
            ),
            reasoning_profile_version=(
                request.resolved_reasoning.profile_version
                if request.resolved_reasoning is not None
                else None
            ),
            reasoning_provider_options_json=(
                {"provider_value": request.resolved_reasoning.provider_value}
                if request.resolved_reasoning is not None
                else None
            ),
        )
        from nexuspilot_api.features.identity.services.application_usage import reserve_attempt

        if payload._standard_owner:
            from nexuspilot_api.services.standard_ownership import bind_standard_attempt

            await bind_standard_attempt(self.db_session, payload, attempt_id)
        reservation = await reserve_attempt(self.db_session, model_attempt, request)
        if payload._pool_routed:
            from nexuspilot_api.services.model_pool_routing import check_dispatch_slot

            await check_dispatch_slot(self.db_session, self.registry, payload, request)
        self.db_session.add(model_attempt)
        if reservation:
            await self.db_session.flush()
            self.db_session.add(reservation)
        await self.db_session.commit()
        try:
            raw_request = payload.model_dump(mode="json", exclude={"idempotency_key"})
            raw_request["effective_messages"] = [
                message.model_dump(mode="json") for message in request.messages
            ]
            raw_request["tool_input_manifest"] = build_tool_input_manifest(request.messages)
            raw_request["delegated_source_manifest"] = build_delegated_source_manifest(
                request.messages,
            )
            raw_request["effective_request"] = build_effective_request_audit(
                request, continuation_parent_attempt_id=payload.continuation_from_attempt_id,
            )
            raw_request["runtime_source_manifest"] = build_runtime_source_manifest(
                request.messages, runtime_source_input,
            )
            stored_raw_request = await self.storage.put_bytes(
                f"{payload.run_id}/{model_attempt.attempt_id}/raw-request.json",
                json.dumps(raw_request, ensure_ascii=False).encode(),
                "application/json",
            )
            model_attempt.raw_request_uri = stored_raw_request.uri
            await self.db_session.commit()
        except HTTPException:
            await self.db_session.rollback()
            raise
        except asyncio.CancelledError:
            await self._cancel_model_attempt(model_attempt)
            raise
        except Exception as exc:
            model_attempt.status = AttemptStatus.FAILED
            model_attempt.error_code = "object_storage_error"
            model_attempt.error_message = "Failed to persist the raw model request."
            model_attempt.completed_at = datetime.now(UTC)
            await self.db_session.commit()
            raise ModelProviderError(
                "internal_error",
                "Failed to persist the raw model request.",
            ) from exc
        return model_attempt

    async def _apply_runtime_context(
        self,
        payload: ResponsesRequest,
        request: ModelRequest,
        model_attempt_id: str,
        *,
        context_source_references: RuntimeContextSourceReferences | None,
    ) -> tuple[ModelRequest, str | None]:
        """Replace single-turn input with a persisted Run-anchored Session context.

        Requests without a current-message anchor retain the legacy explicit-input
        behavior. Anchored requests fail before provider dispatch when their Run,
        Session, model catalog, or message lineage is inconsistent. Parsed sources
        are revalidated before dispatch; historical native Context remains read-only.
        A replacement gets its own immutable context without changing the submitted key.
        """

        if payload.current_user_message_id is None:
            return request, None
        run = await self.db_session.get(LlmRun, payload.run_id)
        if run is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
        if run.session_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Anchored responses require a Session-owned Run",
            )
        context_key = self._context_idempotency_key(payload.idempotency_key, model_attempt_id)
        if payload._pool_routed:
            route = await self.db_session.get(LlmRunModelRoute, run.run_id)
            if route and route.rejected_attempt_id:
                context_key += f":via:{route.rejected_attempt_id}"
        context_build, _ = await build_runtime_context(
            self.db_session,
            ContextBuildCreate(
                user_id=run.user_id,
                session_id=run.session_id,
                run_id=run.run_id,
                current_user_message_id=payload.current_user_message_id,
                provider=payload.provider.value,
                model=payload.model,
                system_instruction=payload.instructions,
                additional_user_input=(
                    payload.input
                    if payload.append_input_to_context and isinstance(payload.input, str)
                    else None
                ),
                recent_message_count=100,
                source_references=(context_source_references or RuntimeContextSourceReferences()),
                idempotency_key=context_key,
            ),
            object_storage=self.storage,
        )
        from nexuspilot_api.features.memory.services.context_memory import (
            MEMORY_LEVELS,
            hydrate_memory,
        )

        memory = await hydrate_memory(self.db_session, self.storage, context_build)
        provider_messages = []
        for message in context_build.messages:
            if message.role == "system":
                continue
            content = message.content
            if message.source_type in MEMORY_LEVELS:
                content = memory.get(message.source_id)
                if content is None:
                    continue  # No longer active, enabled, authorized or the same revision.
            provider_messages.append(Message(role=MessageRole(message.role), content=content))
        system_instructions = [
            message.content for message in context_build.messages if message.role == "system"
        ]
        assembled_request = request.model_copy(
            update={
                "messages": provider_messages,
                "system_instruction": "\n\n".join(system_instructions) or None,
            }
        )
        if any(source.source_type == "native_artifact" for source in context_build.messages):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Historical native Context is read-only; create parsed_artifacts input",
            )
        await validate_parsed_context_sources(self.db_session, self.storage, context_build)
        return assembled_request, context_build.context_build_id

    @staticmethod
    def _context_idempotency_key(
        response_idempotency_key: str | None,
        model_attempt_id: str,
    ) -> str:
        """Derive a bounded stable Context key from the logical Responses request."""

        if response_idempotency_key is None:
            return f"context:{model_attempt_id}"
        key_digest = hashlib.sha256(response_idempotency_key.encode()).hexdigest()
        return f"context:{key_digest}"

    async def _complete_model_attempt(
        self,
        model_attempt: LlmModelAttempt,
        response: ModelResponse,
    ) -> None:
        """Persist raw response, physical attempts, accounting, and completed state atomically."""

        sanitized_raw_response = self._sanitize_raw_response_for_audit(response.raw_response)
        if (self.db_session.info.get("workflow_execution_claim") is not None
                or self.db_session.info.get("quick_response_claim") is not None):
            # Persist the normalized response in the same object/transaction as COMPLETED.
            # Recovery must not reconstruct native tool calls from provider-specific raw JSON.
            sanitized_raw_response = {
                **sanitized_raw_response,
                "nexus_completed_response": self._to_result(
                    model_attempt.attempt_id, ProviderName(model_attempt.provider),
                    model_attempt.model, response,
                ).model_dump(mode="json"),
            }
        try:
            stored_raw_response = await self.storage.put_bytes(
                f"{model_attempt.run_id}/{model_attempt.attempt_id}/raw-response.json",
                json.dumps(sanitized_raw_response, ensure_ascii=False).encode(),
                "application/json",
            )
        except Exception as exc:
            try:
                await self._record_response_audit_failure(model_attempt, response)
            except Exception as persistence_error:
                await self._record_response_persistence_unknown(
                    model_attempt,
                    response,
                    raw_response_uri=None,
                )
                raise ModelProviderError(
                    "response_persistence_error",
                    "Provider responded, but its accounting state could not be confirmed.",
                    provider_request_id=response.provider_request_id,
                    transport_attempts=response.transport_attempts,
                ) from persistence_error
            raise ModelProviderError(
                "response_audit_failed",
                "Provider responded, but the raw response audit record could not be stored.",
                provider_request_id=response.provider_request_id,
                transport_attempts=response.transport_attempts,
            ) from exc
        prepared_continuation_state: LlmProviderContinuationState | None = None
        if response.provider_continuation_state is not None:
            try:
                prepared_continuation_state = await self.continuation_store.prepare_persisted_state(
                    parent_attempt_id=model_attempt.attempt_id,
                    run_id=model_attempt.run_id,
                    task_id=model_attempt.task_id,
                    provider=ProviderName(model_attempt.provider),
                    model=model_attempt.model,
                    state=response.provider_continuation_state,
                )
            except Exception as exc:
                await self._record_response_audit_failure(model_attempt, response)
                raise ModelProviderError(
                    "continuation_persistence_error",
                    "Provider responded, but private continuation state could not be stored.",
                    provider_request_id=response.provider_request_id,
                    transport_attempts=response.transport_attempts,
                ) from exc
        try:
            await self._persist_provider_response_state(
                model_attempt,
                response,
                status=AttemptStatus.COMPLETED,
                raw_response_uri=stored_raw_response.uri,
                continuation_state=prepared_continuation_state,
            )
        except Exception as exc:
            durable_status = await self._record_response_persistence_unknown(
                model_attempt,
                response,
                raw_response_uri=stored_raw_response.uri,
            )
            if durable_status == AttemptStatus.COMPLETED:
                return
            raise ModelProviderError(
                "response_persistence_error",
                "Provider responded, but its accounting state could not be confirmed.",
                provider_request_id=response.provider_request_id,
                transport_attempts=response.transport_attempts,
            ) from exc

    async def _complete_model_attempt_resiliently(
        self,
        model_attempt: LlmModelAttempt,
        response: ModelResponse,
    ) -> None:
        """Finish a known provider response before propagating caller cancellation."""

        completion_task = asyncio.create_task(self._complete_model_attempt(model_attempt, response))
        try:
            await asyncio.shield(completion_task)
        except asyncio.CancelledError:
            # Do not let request cancellation interrupt the accounting transaction
            # after the provider has returned a known response. Waiting here also
            # prevents concurrent use of this request-scoped AsyncSession.
            try:
                await completion_task
            except Exception:
                # The completion task persists its own explicit audit-failure state.
                # Cancellation remains the caller-visible outcome.
                pass
            raise

    async def _record_response_audit_failure(
        self,
        model_attempt: LlmModelAttempt,
        response: ModelResponse,
    ) -> None:
        """Preserve known provider accounting when raw response storage is unavailable."""

        await self._persist_provider_response_state(
            model_attempt,
            response,
            status=AttemptStatus.FAILED,
            raw_response_uri=None,
            error_code="response_audit_failed",
            error_message=(
                "Provider responded, but the raw response audit record could not be stored."
            ),
            continuation_state=None,
        )

    async def _persist_provider_response_state(
        self,
        model_attempt: LlmModelAttempt,
        response: ModelResponse,
        *,
        status: AttemptStatus,
        raw_response_uri: str | None,
        error_code: str | None = None,
        error_message: str | None = None,
        continuation_state: LlmProviderContinuationState | None = None,
    ) -> None:
        """Commit response facts once, reconciling one ambiguous or transient failure."""

        attempt_id = model_attempt.attempt_id
        target_status = status
        for persistence_attempt in range(2):
            if persistence_attempt:
                await self.db_session.rollback()
                durable_attempt = await self.db_session.get(
                    LlmModelAttempt,
                    attempt_id,
                    populate_existing=True,
                )
                if durable_attempt is None:
                    raise RuntimeError("Model Attempt disappeared during response persistence")
                if durable_attempt.status == target_status:
                    return
                if durable_attempt.status != AttemptStatus.STARTED:
                    raise RuntimeError("Model Attempt reached a conflicting terminal state")
                model_attempt = durable_attempt

            self._apply_provider_response_facts(
                model_attempt,
                response,
                status=target_status,
                raw_response_uri=raw_response_uri,
                error_code=error_code,
                error_message=error_message,
            )
            self._add_provider_transport_attempts(
                model_attempt.attempt_id,
                response.transport_attempts,
            )
            self._add_reasoning_blocks(
                model_attempt,
                response,
            )
            if continuation_state is not None:
                self.db_session.add(continuation_state)
            if model_attempt.estimated_cost is not None:
                await self.db_session.execute(
                    update(LlmRun)
                    .where(LlmRun.run_id == model_attempt.run_id)
                    .values(cost_used=LlmRun.cost_used + model_attempt.estimated_cost)
                )
            try:
                await self.db_session.commit()
                return
            except Exception:
                if persistence_attempt:
                    await self.db_session.rollback()
                    durable_attempt = await self.db_session.get(
                        LlmModelAttempt,
                        attempt_id,
                        populate_existing=True,
                    )
                    if durable_attempt is not None and durable_attempt.status == target_status:
                        return
                    raise

        raise RuntimeError("Model response persistence retry was exhausted")

    def _apply_provider_response_facts(
        self,
        model_attempt: LlmModelAttempt,
        response: ModelResponse,
        *,
        status: AttemptStatus,
        raw_response_uri: str | None,
        error_code: str | None,
        error_message: str | None,
    ) -> None:
        """Assign normalized provider response and terminal audit fields to an Attempt."""

        model_attempt.status = status
        model_attempt.input_tokens = response.input_tokens
        model_attempt.output_tokens = response.output_tokens
        model_attempt.cached_tokens = response.cached_tokens
        model_attempt.cache_write_tokens = response.cache_write_tokens
        model_attempt.cache_miss_tokens = response.cache_miss_tokens
        model_attempt.reasoning_tokens = response.reasoning_tokens
        model_attempt.estimated_cost = (
            Decimal(response.estimated_cost) if response.estimated_cost is not None else None
        )
        model_attempt.latency_ms = response.latency_ms
        model_attempt.provider_request_id = response.provider_request_id
        model_attempt.raw_response_uri = raw_response_uri
        model_attempt.retry_count = max(0, len(response.transport_attempts) - 1)
        model_attempt.error_code = error_code
        model_attempt.error_message = error_message
        model_attempt.completed_at = datetime.now(UTC)

    async def _record_response_persistence_unknown(
        self,
        model_attempt: LlmModelAttempt,
        response: ModelResponse,
        *,
        raw_response_uri: str | None,
    ) -> AttemptStatus:
        """Preserve provider facts when the preceding completion commit stayed uncertain."""

        attempt_id = model_attempt.attempt_id
        await self.db_session.rollback()
        durable_attempt = await self.db_session.get(
            LlmModelAttempt,
            attempt_id,
            populate_existing=True,
        )
        if durable_attempt is None:
            raise RuntimeError("Model Attempt disappeared during persistence recovery")
        if durable_attempt.status != AttemptStatus.STARTED:
            return durable_attempt.status
        self._apply_provider_response_facts(
            durable_attempt,
            response,
            status=AttemptStatus.OUTCOME_UNKNOWN,
            raw_response_uri=raw_response_uri,
            error_code="response_persistence_error",
            error_message=(
                "Provider responded, but the final accounting transaction could not be confirmed."
            ),
        )
        self._add_provider_transport_attempts(
            durable_attempt.attempt_id,
            response.transport_attempts,
        )
        if durable_attempt.estimated_cost is not None:
            await self.db_session.execute(
                update(LlmRun)
                .where(LlmRun.run_id == durable_attempt.run_id)
                .values(cost_used=LlmRun.cost_used + durable_attempt.estimated_cost)
            )
        await self.db_session.commit()
        return AttemptStatus.OUTCOME_UNKNOWN

    async def _reload_started_model_attempt(
        self,
        model_attempt_id: str,
    ) -> LlmModelAttempt | None:
        """Rollback transient state and reload an Attempt only while it is still started."""

        await self.db_session.rollback()
        durable_attempt = await self.db_session.get(
            LlmModelAttempt,
            model_attempt_id,
            populate_existing=True,
        )
        if durable_attempt is None or durable_attempt.status != AttemptStatus.STARTED:
            # The terminal-state probe starts a read transaction. Streaming error
            # handling can finish after the response dependency stack has begun
            # unwinding, so close that transaction here instead of relying on a
            # later request-session finalizer to return the pooled connection.
            await self.db_session.rollback()
            return None
        return durable_attempt

    async def _record_rejection(self, attempt, payload, error, received_event: bool) -> bool:
        """Release a reservation only with transport proof and no generation or usage signals."""
        if (
            not payload._pool_routed
            or not error.execution_rejected
            or received_event
            or error.response is not None
            or error.provider_request_id
            or len(error.transport_attempts) != 1
        ):
            return False
        progress = interrupted_stream_progress(error) or {}
        if any(
            progress.get(key)
            for key in (
                "event_count",
                "first_output_at",
                "text",
                "tool_fragments",
                "usage",
                "reasoning_characters",
            )
        ):
            return False
        row = await self.db_session.get(
            LlmModelAttempt, attempt.attempt_id, with_for_update=True, populate_existing=True
        )
        if not row or row.status != AttemptStatus.STARTED or row.first_visible_token_at:
            return False
        row.status = AttemptStatus.FAILED
        row.error_code = error.error_type
        row.error_message = "Provider rejected the request before generation"
        row.input_tokens = row.output_tokens = 0
        row.estimated_cost = Decimal(0)
        row.completed_at = datetime.now(UTC)
        self._add_provider_transport_attempts(row.attempt_id, error.transport_attempts)
        await self.db_session.commit()
        return True

    async def _fail_model_attempt(
        self,
        model_attempt: LlmModelAttempt,
        error: ModelProviderError,
    ) -> None:
        """Persist known usage once; interrupted streams do not imply a final bill."""

        model_attempt = await self._reload_started_model_attempt(model_attempt.attempt_id)
        if model_attempt is None:
            return

        progress = interrupted_stream_progress(error)
        if progress is not None:
            if progress.get("first_text_at"):
                model_attempt.first_visible_token_at = datetime.fromisoformat(
                    progress["first_text_at"]
                )
            if error.response is None:
                error.response = self._interrupted_response(progress)
                error.response.provider_request_id = error.provider_request_id
                error.response.transport_attempts = error.transport_attempts
                error.response.raw_response = {
                    **error.raw_error, **error.response.raw_response,
                }
            else:
                error.response.raw_response["stream_progress"] = progress

        if error.response is not None:
            response = self._apply_price(
                error.response, ProviderName(model_attempt.provider), model_attempt.model
            )
            # Failed JSON carries billing evidence, not approved presentation or
            # reusable continuation. Stream interruption handles visible blocks.
            response = response.model_copy(
                update={"reasoning_blocks": [], "provider_continuation_state": None}
            )
            raw_uri = None
            try:
                stored = await self.storage.put_bytes(
                    f"{model_attempt.run_id}/{model_attempt.attempt_id}/raw-error.json",
                    json.dumps(
                        self._sanitize_raw_response_for_audit(response.raw_response),
                        ensure_ascii=False,
                    ).encode(),
                    "application/json",
                )
                raw_uri = stored.uri
            except Exception:
                # An unavailable raw audit must not erase known paid usage. The
                # missing URI explicitly records that no raw evidence was saved.
                pass
            try:
                await self._persist_provider_response_state(
                    model_attempt,
                    response,
                    status=(
                        AttemptStatus.TIMED_OUT
                        if error.error_type == "timeout"
                        else AttemptStatus.FAILED
                    ),
                    raw_response_uri=raw_uri,
                    error_code=error.error_type,
                    error_message=error.message[:4000],
                )
            except Exception as exc:
                await self._record_response_persistence_unknown(
                    model_attempt,
                    response,
                    raw_response_uri=raw_uri,
                )
                raise ModelProviderError(
                    "response_persistence_error",
                    "Provider responded, but its accounting state could not be confirmed.",
                    provider_request_id=response.provider_request_id,
                    transport_attempts=response.transport_attempts,
                ) from exc
            return

        model_attempt.status = (
            AttemptStatus.TIMED_OUT if error.error_type == "timeout" else AttemptStatus.FAILED
        )
        model_attempt.error_code = error.error_type
        model_attempt.error_message = error.message[:4000]
        model_attempt.provider_request_id = error.provider_request_id
        model_attempt.retry_count = max(0, len(error.transport_attempts) - 1)
        model_attempt.completed_at = datetime.now(UTC)
        self._add_provider_transport_attempts(
            model_attempt.attempt_id,
            error.transport_attempts,
        )
        if error.raw_error:
            try:
                stored_raw_error = await self.storage.put_bytes(
                    f"{model_attempt.run_id}/{model_attempt.attempt_id}/raw-error.json",
                    json.dumps(error.raw_error, ensure_ascii=False).encode(),
                    "application/json",
                )
                model_attempt.raw_response_uri = stored_raw_error.uri
            except Exception:
                pass
        await self.db_session.commit()

    async def _cancel_model_attempt(self, model_attempt: LlmModelAttempt) -> None:
        """Persist cancellation before a request or stream releases its database session."""

        attempt_id = model_attempt.attempt_id
        await self.db_session.rollback()
        await self.db_session.execute(
            update(LlmModelAttempt)
            .where(
                LlmModelAttempt.attempt_id == attempt_id,
                LlmModelAttempt.status == AttemptStatus.STARTED,
            )
            .values(
                status=AttemptStatus.CANCELLED,
                error_code="cancelled",
                error_message="Model invocation was cancelled before completion.",
                completed_at=datetime.now(UTC),
            )
            .execution_options(synchronize_session=False)
        )
        await self.db_session.commit()
        await self.db_session.get(LlmModelAttempt, attempt_id, populate_existing=True)

    async def _mark_model_attempt_outcome_unknown(
        self,
        model_attempt: LlmModelAttempt,
        *,
        progress: dict[str, Any] | None = None,
    ) -> None:
        """Keep drafts/accounting and let a one-shot lease classify a stop before dispatch."""

        attempt_id = model_attempt.attempt_id
        if progress is None and self.db_session.info.get("standard_claim"):
            # The cancellation watcher can stop us *before* the dispatch permit commits.
            # Close the still-STARTED attempt with its lease in the same transaction, whether
            # on normal teardown or after process loss. Do not guess based on Python timing.
            return
        if progress is not None:
            durable_attempt = await self._reload_started_model_attempt(attempt_id)
            if durable_attempt is None:
                return
            response = self._interrupted_response(progress)
            raw_uri = None
            try:
                stored = await self.storage.put_bytes(
                    f"{durable_attempt.run_id}/{attempt_id}/interrupted-response.json",
                    json.dumps(response.raw_response, ensure_ascii=False).encode(),
                    "application/json",
                )
                raw_uri = stored.uri
            except Exception:
                # Retain known counters even if the draft cannot be saved. A null
                # URI must never be represented as a successfully persisted draft.
                pass
            if progress.get("first_text_at"):
                durable_attempt.first_visible_token_at = datetime.fromisoformat(
                    progress["first_text_at"]
                )
            await self._persist_provider_response_state(
                durable_attempt, response, status=AttemptStatus.OUTCOME_UNKNOWN,
                raw_response_uri=raw_uri, error_code="provider_outcome_unknown",
                error_message=(
                    "Model stream was interrupted; received evidence is incomplete "
                    "and final provider outcome and billing cannot be confirmed."
                ),
            )
            return
        await self.db_session.rollback()
        await self.db_session.execute(
            update(LlmModelAttempt)
            .where(
                LlmModelAttempt.attempt_id == attempt_id,
                LlmModelAttempt.status == AttemptStatus.STARTED,
            )
            .values(
                status=AttemptStatus.OUTCOME_UNKNOWN,
                error_code="provider_outcome_unknown",
                error_message=(
                    "Model invocation was cancelled after entering the provider adapter; "
                    "dispatch and billing outcome cannot be confirmed."
                ),
                completed_at=datetime.now(UTC),
            )
            .execution_options(synchronize_session=False)
        )
        await self.db_session.commit()
        await self.db_session.get(LlmModelAttempt, attempt_id, populate_existing=True)

    @staticmethod
    def _interrupted_response(progress: dict[str, Any]) -> ModelResponse:
        """Package only known accounting; drafts stay private and cannot become tool calls."""
        return ModelResponse(
            finish_reason="interrupted",
            latency_ms=progress["elapsed_ms"],
            **progress["usage"],
            raw_response={
                "record_kind": "interrupted_stream",
                "usage_complete": False,
                "stream_progress": progress,
            },
        )

    def _add_provider_transport_attempts(
        self,
        model_attempt_id: str,
        provider_transport_attempts: list,
    ) -> None:
        """Attach provider HTTP transport attempts to the database transaction."""

        self.db_session.add_all(
            LlmModelTransportAttempt(
                attempt_id=model_attempt_id,
                attempt_index=provider_transport_attempt.attempt_index,
                status_code=provider_transport_attempt.status_code,
                latency_ms=provider_transport_attempt.latency_ms,
                error_type=provider_transport_attempt.error_type,
                error_message=provider_transport_attempt.error_message,
            )
            for provider_transport_attempt in provider_transport_attempts
        )

    def _add_reasoning_blocks(
        self,
        model_attempt: LlmModelAttempt,
        response: ModelResponse,
    ) -> None:
        """Attach final sanitized reasoning projections to the response transaction."""

        completed_at = datetime.now(UTC)
        for block_index, block in enumerate(response.reasoning_blocks):
            self.db_session.add(
                LlmReasoningBlock(
                    reasoning_block_id=block.block_id,
                    attempt_id=model_attempt.attempt_id,
                    block_index=block_index,
                    presentation_kind=block.kind.value,
                    status=block.status.value,
                    visible_text=block.text,
                    reasoning_tokens=block.reasoning_tokens,
                    display_policy=model_attempt.reasoning_display_policy,
                    final_event_sequence=None,
                    snapshot_version=1,
                    started_at=model_attempt.started_at,
                    first_visible_token_at=(
                        model_attempt.first_visible_token_at if block.text else None
                    ),
                    completed_at=completed_at,
                )
            )

    async def _load_provider_continuation(
        self,
        payload: ResponsesRequest,
        request: ModelRequest,
    ) -> ModelRequest:
        """Resolve an optional parent Attempt reference into trusted provider-only input."""

        if payload.continuation_from_attempt_id is None:
            return request
        try:
            continuation_state = await self.continuation_store.load_state(
                parent_attempt_id=payload.continuation_from_attempt_id,
                run_id=payload.run_id,
                task_id=payload.task_id,
                provider=payload.provider,
                model=payload.model,
            )
        except ProviderContinuationStateError as exc:
            raise ModelProviderError(
                "invalid_continuation_state",
                str(exc),
                retryable=False,
            ) from exc
        return request.model_copy(update={"provider_continuation_state": continuation_state})

    def _project_response_reasoning(
        self,
        response: ModelResponse,
        *,
        attempt_id: str,
        capabilities: ModelReasoningCapabilities,
        display_policy: ReasoningDisplayPolicy,
    ) -> ModelResponse:
        """Apply disclosure policy and replace provider-local block IDs with scoped IDs."""

        projected_blocks: list[ReasoningPresentation] = []
        for block in response.reasoning_blocks:
            scoped_block = block.model_copy(
                update={"block_id": self._scoped_block_id(attempt_id, block.block_id)}
            )
            projected = project_reasoning_presentation(
                scoped_block,
                capabilities=capabilities,
                display_policy=display_policy,
            )
            if projected is not None:
                projected_blocks.append(projected)
        return response.model_copy(update={"reasoning_blocks": projected_blocks})

    def _scope_reasoning_event(
        self,
        event: StreamEvent,
        attempt_id: str,
    ) -> StreamEvent:
        """Make provider-local block identifiers unique within durable platform storage."""

        event_data = dict(event.data)
        block_id = event_data.get("block_id")
        if isinstance(block_id, str):
            event_data["block_id"] = self._scoped_block_id(attempt_id, block_id)
        block = event_data.get("block")
        if isinstance(block, dict) and isinstance(block.get("block_id"), str):
            event_data["block"] = {
                **block,
                "block_id": self._scoped_block_id(attempt_id, block["block_id"]),
            }
        return event.model_copy(update={"data": event_data})

    @staticmethod
    def _scoped_block_id(attempt_id: str, provider_block_id: str) -> str:
        """Build one deterministic globally unique block ID from trusted identifiers."""

        return f"{attempt_id}:{provider_block_id}"[:128]

    async def _record_first_visible_token(
        self,
        model_attempt: LlmModelAttempt,
        event: StreamEvent,
    ) -> None:
        """Record the first public text or reasoning delta in the event transaction."""

        if model_attempt.first_visible_token_at is not None:
            return
        if event.type not in {
            StreamEventType.TEXT_DELTA,
            StreamEventType.REASONING_RAW_DELTA,
            StreamEventType.REASONING_SUMMARY_DELTA,
        }:
            return
        delta = event.data.get("delta")
        if isinstance(delta, str) and delta:
            model_attempt.first_visible_token_at = datetime.now(UTC)

    @staticmethod
    def _update_active_reasoning_blocks(
        active_reasoning_blocks: dict[str, dict[str, str]],
        event_type: StreamEventType,
        event_data: dict[str, Any],
    ) -> None:
        """Track only sanitized public block state needed to finalize an interrupted stream."""

        if event_type is StreamEventType.REASONING_STARTED:
            block_id = event_data.get("block_id")
            kind = event_data.get("kind")
            if isinstance(block_id, str) and isinstance(kind, str):
                active_reasoning_blocks[block_id] = {"kind": kind, "text": ""}
            return
        if event_type in {
            StreamEventType.REASONING_RAW_DELTA,
            StreamEventType.REASONING_SUMMARY_DELTA,
        }:
            block_id = event_data.get("block_id")
            delta = event_data.get("delta")
            if (
                isinstance(block_id, str)
                and isinstance(delta, str)
                and block_id in active_reasoning_blocks
            ):
                active_reasoning_blocks[block_id]["text"] += delta
            return
        if event_type is StreamEventType.REASONING_COMPLETED:
            block = event_data.get("block")
            if isinstance(block, dict) and isinstance(block.get("block_id"), str):
                active_reasoning_blocks.pop(block["block_id"], None)

    async def _record_interrupted_reasoning_events(
        self,
        active_reasoning_blocks: dict[str, dict[str, str]],
        *,
        sequence: int,
        attempt_id: str,
        run_id: str,
        task_id: str | None,
        display_policy: ReasoningDisplayPolicy,
        started_at: datetime,
        first_visible_token_at: datetime | None,
        record_events: bool = True,
    ) -> tuple[int, list[StreamEvent]]:
        """Persist authoritative partial blocks before emitting a failed stream terminal event."""

        interrupted_events: list[StreamEvent] = []
        for block_index, (block_id, active_block) in enumerate(active_reasoning_blocks.items()):
            sequence += 1
            visible_text = active_block["text"] or None
            presentation_kind = active_block["kind"]
            if visible_text is None:
                presentation_kind = ReasoningPresentationKind.STATUS.value
            block = {
                "kind": presentation_kind,
                "block_id": block_id,
                "status": ReasoningBlockStatus.INTERRUPTED.value,
                "reasoning_tokens": None,
            }
            if visible_text is not None:
                block["text"] = visible_text
            interrupted_event = StreamEvent(
                type=StreamEventType.REASONING_INTERRUPTED,
                sequence=sequence,
                response_id=attempt_id,
                run_id=run_id,
                step_id=task_id,
                timestamp_ms=int(datetime.now(UTC).timestamp() * 1000),
                data={"attempt_id": attempt_id, "block": block},
            )
            if record_events:
                await record_model_response_event(
                    self.db_session,
                    attempt_id=attempt_id,
                    event=interrupted_event,
                )
            self.db_session.add(
                LlmReasoningBlock(
                    reasoning_block_id=block_id,
                    attempt_id=attempt_id,
                    block_index=block_index,
                    presentation_kind=presentation_kind,
                    status=ReasoningBlockStatus.INTERRUPTED.value,
                    visible_text=visible_text,
                    reasoning_tokens=None,
                    display_policy=display_policy.value,
                    final_event_sequence=sequence,
                    snapshot_version=1,
                    started_at=started_at,
                    first_visible_token_at=(first_visible_token_at if visible_text else None),
                    completed_at=datetime.now(UTC),
                )
            )
            await self.db_session.commit()
            interrupted_events.append(interrupted_event)
        return sequence, interrupted_events

    @classmethod
    def _sanitize_raw_response_for_audit(cls, value: Any) -> Any:
        """Recursively remove Provider continuation material from ordinary audit objects."""

        if isinstance(value, list):
            return [cls._sanitize_raw_response_for_audit(item) for item in value]
        if isinstance(value, dict):
            if (
                value.get("type") in {"thinking", "redacted_thinking"}
                or value.get("thought") is True
            ):
                return {"type": "private_continuation_redacted"}
            return {
                key: cls._sanitize_raw_response_for_audit(item)
                for key, item in value.items()
                if key
                not in {"reasoning_content", "encrypted_content", "signature", "thoughtSignature"}
            }
        return value

    def _apply_price(
        self,
        response: ModelResponse,
        provider: ProviderName,
        model: str,
    ) -> ModelResponse:
        """Attach an estimate only when explicit pricing and complete usage are available."""

        if response.raw_response.get("usage_complete") is False:
            return response.model_copy(update={"estimated_cost": None})

        estimated = self.prices.estimate(
            provider,
            model,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            cached_tokens=response.cached_tokens,
            cache_write_tokens=response.cache_write_tokens,
        )
        return response.model_copy(
            update={"estimated_cost": str(estimated) if estimated is not None else None}
        )

    def _to_result(
        self,
        attempt_id: str,
        provider: ProviderName,
        model: str,
        response: ModelResponse,
    ) -> ResponsesResult:
        """Remove native payload and transport traces from the public completed response."""

        return ResponsesResult(
            id=attempt_id,
            provider=provider,
            model=model,
            output_text=response.text,
            tool_calls=response.tool_calls,
            structured_output=response.structured_output,
            finish_reason=response.finish_reason,
            usage=ResponseUsage(
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                cached_tokens=response.cached_tokens,
                cache_write_tokens=response.cache_write_tokens,
                cache_miss_tokens=response.cache_miss_tokens,
                reasoning_tokens=response.reasoning_tokens,
                estimated_cost=response.estimated_cost,
            ),
            reasoning_blocks=response.reasoning_blocks,
            latency_ms=response.latency_ms,
            provider_request_id=None,
        )
