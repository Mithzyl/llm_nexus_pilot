"""Persist shared Agent workflow nodes, budgets, and committed public events."""

import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from nexuspilot_api.core.errors import (
    InvalidRequestError,
    ResourceConflictError,
    ResourceNotFoundError,
)
from nexuspilot_api.features.agent_runtime.schemas.agent_workflows import (
    AgentWorkflowCreate,
    AgentWorkflowEventRead,
    FinalSynthesisModelOutput,
    NodeBudgetRead,
    NodeEvidenceRead,
    NodePublicViewRead,
    NodeTransitionRead,
    NodeUsageRead,
    WorkflowErrorRead,
    node_output_schema_version,
    validate_node_output,
)
from nexuspilot_api.features.agent_runtime.services.workflow_activity_summary import (
    build_completed_node_activity,
    build_running_node_activity,
    build_terminal_node_activity,
)
from nexuspilot_api.features.agent_runtime.services.workflow_definition_registry import (
    AgentWorkflowDefinition,
    WorkflowDefinitionRegistry,
)
from nexuspilot_api.features.agent_runtime.services.workflow_policy import (
    hash_node_input,
    hash_workflow_request,
    remaining_call_budget,
)
from nexuspilot_api.models import (
    AgentRunStatus,
    AgentTurnStatus,
    AgentTurnType,
    AgentWorkflowNodeStatus,
    AgentWorkflowStatus,
    AttemptStatus,
    LlmAgentRun,
    LlmAgentTurn,
    LlmAgentWorkflowEvent,
    LlmAgentWorkflowExecution,
    LlmAgentWorkflowNodeExecution,
    LlmModelAttempt,
    LlmModelToolCall,
    LlmRun,
    LlmTask,
    LlmTaskDependency,
    MessageRole,
    RunStatus,
    TaskStatus,
    new_id,
)
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.schemas.sessions import GeneratedAssistantMessageCreate
from nexuspilot_api.services.session_service import create_message
from nexuspilot_api.services.standard_ownership import require_composable_run

EventSink = Callable[[AgentWorkflowEventRead], Awaitable[None]]
logger = logging.getLogger(__name__)
MAX_NODE_RESULT_BYTES = 65_536
# General candidates also contain exact paragraph spans and source/read inventories.
# Their immutable MinIO envelope remains bounded below the storage client's 16 MiB cap.
MAX_GENERAL_NODE_RESULT_BYTES = 1024 * 1024
_TERMINAL_WORKFLOW_STATUSES = frozenset(
    {
        AgentWorkflowStatus.COMPLETED,
        AgentWorkflowStatus.FAILED,
        AgentWorkflowStatus.CANCELLED,
        AgentWorkflowStatus.OUTCOME_UNKNOWN,
    }
)
_TERMINAL_AGENT_RUN_STATUSES = frozenset(
    {
        AgentRunStatus.COMPLETED,
        AgentRunStatus.FAILED,
        AgentRunStatus.CANCELLED,
    }
)
_TERMINAL_TASK_STATUSES = frozenset(
    {
        TaskStatus.COMPLETED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    }
)


class WorkflowExecutionStopped(Exception):
    """Stop expected workflow processing after a durable terminal transition."""


class WorkflowExecutionStateService:
    """Own workflow guards, budget projections, versions, and committed event delivery."""

    def __init__(
        self,
        *,
        db_session: AsyncSession,
        workflow_definitions: WorkflowDefinitionRegistry,
        event_sink: EventSink | None = None,
    ) -> None:
        """Bind one execution-scoped database session and optional live event observer."""

        self.db_session = db_session
        self.workflow_definitions = workflow_definitions
        self.event_sink = event_sink

    def set_event_sink(self, event_sink: EventSink | None) -> None:
        """Bind an observer to this execution without sharing it across requests."""

        self.event_sink = event_sink

    async def create_workflow(
        self,
        run_id: str,
        payload: AgentWorkflowCreate,
        *,
        validate_new_workflow: Callable[[], Awaitable[AgentWorkflowCreate]] | None = None,
    ) -> tuple[LlmAgentWorkflowExecution, bool]:
        """Create or replay a workflow without taking over a single HTTP execution.

        The optional validator runs only for a genuinely new workflow, after Run
        and idempotency checks but before any workflow, event, or billable fact is
        written. It returns the physical execution request, while idempotency continues
        to compare the logical request. Replays never require an available default.
        """

        self.workflow_definitions.require_definition(
            payload.workflow_name,
            payload.workflow_version,
            payload.execution_profile,
        )
        run = await self.db_session.scalar(
            select(LlmRun).where(LlmRun.run_id == run_id).with_for_update()
        )
        if run is None:
            raise ResourceNotFoundError("Run")
        request_hash = hash_workflow_request(payload)
        existing = await self.db_session.scalar(
            select(LlmAgentWorkflowExecution).where(
                LlmAgentWorkflowExecution.run_id == run_id,
                LlmAgentWorkflowExecution.idempotency_key == payload.idempotency_key,
            )
        )
        if existing is not None:
            if existing.request_hash != request_hash:
                raise ResourceConflictError(
                    "Agent workflow idempotency key was reused with another request"
                )
            # Release the parent Run lock while keeping the identity usable with
            # request sessions configured with expire_on_commit=False.
            await self.db_session.commit()
            return existing, True

        existing_run_workflow_id = await self.db_session.scalar(
            select(LlmAgentWorkflowExecution.workflow_execution_id).where(
                LlmAgentWorkflowExecution.run_id == run_id
            )
        )
        if existing_run_workflow_id is not None:
            raise ResourceConflictError("Run already belongs to another Agent workflow execution")
        if run.status not in {RunStatus.PENDING, RunStatus.RUNNING}:
            raise ResourceConflictError(
                f"Cannot start an Agent workflow for run in {run.status.value} status"
            )
        await require_composable_run(self.db_session, run_id)
        if validate_new_workflow is not None:
            payload = await validate_new_workflow()
        if payload.application_response_mode == "caller_processed":
            from nexuspilot_api.models import ApplicationResponseBinding
            from nexuspilot_api.services.application_body_processing import (
                connection_snapshot,
                require_body_connection,
            )

            _, mapping, config = await require_body_connection(self.db_session, run_id)
            if self.db_session.info.get("authorized_application_mapping_id") != mapping.mapping_id:
                raise InvalidRequestError("Caller processing requires authenticated App creation")
            self.db_session.add(
                ApplicationResponseBinding(
                    run_id=run_id,
                    mapping_id=mapping.mapping_id,
                    connection_json=connection_snapshot(config),
                )
            )

        from nexuspilot_api.core.config import get_settings
        from nexuspilot_api.models import LlmOutboxEvent

        backend = get_settings().workflow_execution_backend
        now = utc_now()
        workflow = LlmAgentWorkflowExecution(
            workflow_execution_id=new_id(),
            run_id=run_id,
            workflow_name=payload.workflow_name,
            workflow_version=payload.workflow_version,
            execution_profile=payload.execution_profile,
            status=(
                AgentWorkflowStatus.PENDING if backend == "worker" else AgentWorkflowStatus.RUNNING
            ),
            execution_backend=backend,
            version=1,
            snapshot_version=1,
            current_stage="workflow_start",
            active_node_execution_ids_json=[],
            role_bindings_json={
                role: binding.model_dump(mode="json")
                for role, binding in payload.role_bindings.items()
            },
            request_json=payload.model_dump(mode="json", exclude={"stream", "model"}),
            review_policy=payload.review_policy,
            idempotency_key=payload.idempotency_key,
            request_hash=request_hash,
            max_nodes=payload.max_nodes,
            max_model_calls=payload.max_model_calls,
            max_parallel_agents=payload.max_parallel_agents,
            wall_time_limit_ms=payload.wall_time_limit_ms,
            started_at=now,
        )
        self.db_session.add(workflow)
        if backend == "worker":
            self.db_session.add(
                LlmOutboxEvent(
                    aggregate_type="agent_workflow",
                    aggregate_id=workflow.workflow_execution_id,
                    event_type="agent_workflow.ready",
                    payload_json={
                        "schema_version": 1,
                        "workflow_execution_id": workflow.workflow_execution_id,
                        "run_id": run_id,
                    },
                )
            )
        run.status = RunStatus.RUNNING
        run.started_at = run.started_at or now
        try:
            await self.db_session.flush()
            await self.append_event(
                workflow,
                event_type="agent.workflow.started",
                public_summary="Agent workflow started",
                public_payload={"execution_profile": payload.execution_profile},
            )
        except IntegrityError as exc:
            await self.db_session.rollback()
            existing = await self.db_session.scalar(
                select(LlmAgentWorkflowExecution).where(
                    LlmAgentWorkflowExecution.run_id == run_id,
                    LlmAgentWorkflowExecution.idempotency_key == payload.idempotency_key,
                )
            )
            if existing is not None and existing.request_hash == request_hash:
                return existing, True
            raise ResourceConflictError("Agent workflow creation conflicted") from exc
        return workflow, False

    async def start_node(
        self,
        workflow: LlmAgentWorkflowExecution,
        *,
        node_key: str,
        node_type: str,
        output_type: str,
        input_values: dict,
        status_label: str,
        summary: str,
        source_node_ids: list[str] | None = None,
        handoff_ids: list[str] | None = None,
        task_id: str | None = None,
        agent_run_id: str | None = None,
        agent_turn_id: str | None = None,
        agent_role: str | None = None,
        activity_context: dict | None = None,
        workflow_round: int = 1,
    ) -> LlmAgentWorkflowNodeExecution:
        """Persist a new round-specific node; never overwrite an earlier completed result."""

        await self.ensure_workflow_running(workflow)
        definition = self._require_workflow_definition(workflow)
        definition.validate_node(
            node_key=node_key,
            node_type=node_type,
            output_type=output_type,
        )
        node_count = int(
            await self.db_session.scalar(
                select(func.count(LlmAgentWorkflowNodeExecution.node_execution_id)).where(
                    LlmAgentWorkflowNodeExecution.workflow_execution_id
                    == workflow.workflow_execution_id
                )
            )
            or 0
        )
        if node_count >= workflow.max_nodes:
            raise InvalidRequestError("Agent workflow reached its node limit")
        node_sequence = node_count + 1
        source_ids = source_node_ids or []
        input_payload = {
            "schema_version": f"{output_type}_input.v1",
            "workflow_round": workflow_round,
            "candidate_task_ids": input_values.get("candidate_task_ids", []),
            "source_node_execution_ids": source_ids,
            "message_ids": [],
            "artifact_ids": [],
            "handoff_ids": handoff_ids or [],
            "context_build_id": None,
            "prompt_release_id": None,
            "values": input_values,
        }
        activity = build_running_node_activity(
            output_type=output_type,
            input_values=activity_context or input_values,
            agent_role=agent_role,
        )
        node = LlmAgentWorkflowNodeExecution(
            node_execution_id=new_id(),
            workflow_execution_id=workflow.workflow_execution_id,
            run_id=workflow.run_id,
            node_key=node_key,
            node_type=node_type,
            node_version="1.0.0",
            node_sequence=node_sequence,
            node_attempt=1
            + int(
                await self.db_session.scalar(
                    select(func.count())
                    .select_from(LlmAgentWorkflowNodeExecution)
                    .where(
                        LlmAgentWorkflowNodeExecution.workflow_execution_id
                        == workflow.workflow_execution_id,
                        LlmAgentWorkflowNodeExecution.node_key == node_key,
                    )
                )
                or 0
            ),
            parent_node_execution_id=source_ids[-1] if source_ids else None,
            task_id=task_id,
            agent_run_id=agent_run_id,
            agent_turn_id=agent_turn_id,
            agent_role=agent_role,
            status=AgentWorkflowNodeStatus.RUNNING,
            input_schema_version=input_payload["schema_version"],
            input_hash=hash_node_input(input_payload),
            input_json={key: value for key, value in input_payload.items() if key != "values"},
            output_type=output_type,
            output_schema_version=node_output_schema_version(output_type),
            output_json=None,
            transition_json={},
            evidence_json=NodeEvidenceRead().model_dump(mode="json"),
            usage_json=NodeUsageRead().model_dump(mode="json"),
            budget_json=(
                await self.build_node_budget(workflow, node_count=node_count + 1)
            ).model_dump(mode="json"),
            public_view_json=NodePublicViewRead(
                status_label=status_label,
                summary=activity.text,
                progress_current=node_sequence,
                progress_total=_progress_total(workflow, node_sequence),
                activity=activity,
            ).model_dump(mode="json"),
            warnings_json=[],
            started_at=utc_now(),
        )
        self.db_session.add(node)
        # Event has a database foreign key but no ORM relationship, so the node
        # must flush before its start event is inserted.
        await self.db_session.flush()
        active_ids = list(workflow.active_node_execution_ids_json or [])
        active_ids.append(node.node_execution_id)
        workflow.active_node_execution_ids_json = active_ids
        workflow.primary_node_execution_id = active_ids[0]
        workflow.current_stage = node_key
        self.bump_snapshot(workflow)
        await self.append_event(
            workflow,
            event_type="agent.node.started",
            public_summary=activity.text,
            public_payload={
                "node_execution_id": node.node_execution_id,
                "node_key": node_key,
                "node_type": node_type,
                "agent_role": agent_role,
                "activity": activity.model_dump(mode="json"),
            },
            node=node,
        )
        return node

    async def complete_node(
        self,
        workflow: LlmAgentWorkflowExecution,
        node: LlmAgentWorkflowNodeExecution,
        *,
        output: BaseModel,
        transition: NodeTransitionRead,
        evidence: NodeEvidenceRead,
        usage: NodeUsageRead,
        status_label: str,
        summary: str,
        activity_context: dict | None = None,
        commit_event: bool = True,
    ) -> LlmAgentWorkflowEvent:
        """Bound source-rich and general final objects at 1MiB; retain legacy node limits."""

        await self.ensure_workflow_running(workflow)
        definition = self._require_workflow_definition(workflow)
        definition.validate_transition(
            node_key=node.node_key,
            next_node_keys=transition.next_node_keys,
            skipped_node_keys=transition.skipped_node_keys,
        )
        output_json = validate_node_output(node.output_type, output.model_dump(mode="json"))
        serialized = json.dumps(output_json, ensure_ascii=False, separators=(",", ":"))
        result_limit = (
            MAX_GENERAL_NODE_RESULT_BYTES
            if node.output_type
            in {
                "general_candidate",
                "general_delegated_candidate",
                "general_review",
            }
            or (workflow.workflow_name == "general_agent" and node.output_type == "final_synthesis")
            else MAX_NODE_RESULT_BYTES
        )
        if len(serialized.encode()) > result_limit:
            raise InvalidRequestError(
                f"Agent node output exceeds the {result_limit // 1024} KiB envelope limit"
            )
        now = utc_now()
        activity = build_completed_node_activity(
            output_type=node.output_type,
            output=output_json,
            activity_context=activity_context or {},
            agent_role=node.agent_role,
        )
        node.status = AgentWorkflowNodeStatus.COMPLETED
        node.output_json = output_json
        node.transition_json = transition.model_dump(mode="json")
        node.evidence_json = evidence.model_dump(mode="json")
        node.usage_json = usage.model_dump(mode="json")
        node.completed_at = now
        node.duration_ms = max(
            0, int((_as_utc(now) - _as_utc(node.started_at)).total_seconds() * 1_000)
        )
        node.public_view_json = NodePublicViewRead(
            status_label=status_label,
            summary=activity.text,
            progress_current=node.node_sequence,
            progress_total=_progress_total(workflow, node.node_sequence),
            activity=activity,
        ).model_dump(mode="json")
        active_ids = [
            item
            for item in list(workflow.active_node_execution_ids_json or [])
            if item != node.node_execution_id
        ]
        workflow.active_node_execution_ids_json = active_ids
        workflow.primary_node_execution_id = active_ids[0] if active_ids else None
        workflow.current_stage = active_ids[0] if active_ids else node.node_key
        workflow.total_estimated_cost += usage.estimated_cost
        starting_budget = NodeBudgetRead.model_validate(node.budget_json or {})
        node.budget_json = (
            await self.build_node_budget(
                workflow,
                node_count=node.node_sequence,
                cost_used_before=starting_budget.cost_used_after,
            )
        ).model_dump(mode="json")
        self.bump_snapshot(workflow)
        return await self.append_event(
            workflow,
            event_type="agent.node.completed",
            public_summary=activity.text,
            public_payload={
                "node_execution_id": node.node_execution_id,
                "node_key": node.node_key,
                "output_type": node.output_type,
                "output_schema_version": node.output_schema_version,
                "node_result_path": (
                    f"/api/v1/agent-workflows/{workflow.workflow_execution_id}"
                    f"/nodes/{node.node_execution_id}"
                ),
                "activity": activity.model_dump(mode="json"),
            },
            node=node,
            commit_event=commit_event,
        )

    async def fail_node(
        self,
        workflow: LlmAgentWorkflowExecution,
        node: LlmAgentWorkflowNodeExecution,
        error: WorkflowErrorRead,
        *,
        cancelled: bool = False,
    ) -> None:
        """Persist a failed, cancelled, or unknown node, including delayed recovery."""

        if node.status in {
            AgentWorkflowNodeStatus.COMPLETED,
            AgentWorkflowNodeStatus.FAILED,
            AgentWorkflowNodeStatus.CANCELLED,
            AgentWorkflowNodeStatus.OUTCOME_UNKNOWN,
        }:
            return
        evidence, usage = await self.node_attempt_evidence_and_usage(workflow, node)
        now = utc_now()
        if cancelled:
            node.status = AgentWorkflowNodeStatus.CANCELLED
        elif not error.outcome_is_known:
            node.status = AgentWorkflowNodeStatus.OUTCOME_UNKNOWN
        else:
            node.status = AgentWorkflowNodeStatus.FAILED
        node.error_code = error.error_code
        node.error_json = error.model_dump(mode="json")
        node.evidence_json = evidence.model_dump(mode="json")
        node.usage_json = usage.model_dump(mode="json")
        node.completed_at = now
        elapsed_ms = max(
            0, int((_as_utc(now) - _as_utc(node.started_at)).total_seconds() * 1_000)
        )
        # Recovery can occur months later. Keep both timestamps; the result reader
        # can derive wall time when it exceeds the nullable signed INT column.
        node.duration_ms = elapsed_ms if elapsed_ms <= 2_147_483_647 else None
        status_label = (
            "Node cancelled"
            if cancelled
            else ("Node failed" if error.outcome_is_known else "Node outcome unknown")
        )
        activity = build_terminal_node_activity(
            node_status=node.status,
            public_error_message=error.public_message,
        )
        node.public_view_json = NodePublicViewRead(
            status_label=status_label,
            summary=activity.text,
            progress_current=node.node_sequence,
            progress_total=_progress_total(workflow, node.node_sequence),
            activity=activity,
        ).model_dump(mode="json")
        active_ids = [
            item
            for item in list(workflow.active_node_execution_ids_json or [])
            if item != node.node_execution_id
        ]
        workflow.active_node_execution_ids_json = active_ids
        workflow.primary_node_execution_id = active_ids[0] if active_ids else None
        workflow.total_estimated_cost += usage.estimated_cost
        starting_budget = NodeBudgetRead.model_validate(node.budget_json or {})
        node.budget_json = (
            await self.build_node_budget(
                workflow,
                node_count=node.node_sequence,
                cost_used_before=starting_budget.cost_used_after,
            )
        ).model_dump(mode="json")
        self.bump_snapshot(workflow)
        event_suffix = (
            "cancelled"
            if node.status == AgentWorkflowNodeStatus.CANCELLED
            else "outcome_unknown"
            if node.status == AgentWorkflowNodeStatus.OUTCOME_UNKNOWN
            else "failed"
        )
        await self.append_event(
            workflow,
            event_type=f"agent.node.{event_suffix}",
            public_summary=activity.text,
            public_payload={
                "node_execution_id": node.node_execution_id,
                "node_key": node.node_key,
                "error": error.model_dump(mode="json"),
                "node_result_path": (
                    f"/api/v1/agent-workflows/{workflow.workflow_execution_id}"
                    f"/nodes/{node.node_execution_id}"
                ),
                "activity": activity.model_dump(mode="json"),
            },
            node=node,
        )

    async def complete_workflow(
        self,
        workflow: LlmAgentWorkflowExecution,
        run: LlmRun,
        *,
        completion_node: LlmAgentWorkflowNodeExecution,
        completion_output: BaseModel,
        transition: NodeTransitionRead,
        evidence: NodeEvidenceRead,
        usage: NodeUsageRead,
        status_label: str,
        summary: str,
    ) -> None:
        """Commit the completion node, Workflow, Run, and both events as one transaction."""

        if run.run_id != workflow.run_id:
            raise InvalidRequestError("Agent workflow completion Run does not own the workflow")
        node_event = await self.complete_node(
            workflow,
            completion_node,
            output=completion_output,
            transition=transition,
            evidence=evidence,
            usage=usage,
            status_label=status_label,
            summary=summary,
            commit_event=False,
        )
        now = utc_now()
        workflow.status = AgentWorkflowStatus.COMPLETED
        workflow.current_stage = "workflow_completion"
        workflow.primary_node_execution_id = None
        workflow.active_node_execution_ids_json = []
        workflow.completed_at = now
        run.status = RunStatus.COMPLETED
        run.completed_at = now
        workflow.reserved_estimated_cost = Decimal("0")
        self.bump_snapshot(workflow)
        workflow_event = await self.append_event(
            workflow,
            event_type="agent.workflow.completed",
            public_summary="Agent workflow completed",
            public_payload={
                "completion_node_execution_id": completion_node.node_execution_id,
                "result_path": (f"/api/v1/agent-workflows/{workflow.workflow_execution_id}/result"),
            },
            commit_event=False,
        )
        await self.db_session.commit()
        await self._notify_committed_events([node_event, workflow_event])

    async def fail_workflow(
        self,
        workflow: LlmAgentWorkflowExecution,
        *,
        error: WorkflowErrorRead,
    ) -> None:
        """Finalize unfinished child facts and persist a failed or unknown workflow result."""

        await self.db_session.refresh(workflow)
        if workflow.status in _TERMINAL_WORKFLOW_STATUSES:
            return
        await self._finalize_active_nodes(workflow, error=error, cancelled=False)
        await self._finalize_child_execution_facts(workflow, cancelled=False)
        await self.db_session.refresh(workflow)
        now = utc_now()
        workflow.status = (
            AgentWorkflowStatus.FAILED
            if error.outcome_is_known
            else AgentWorkflowStatus.OUTCOME_UNKNOWN
        )
        workflow.error_code = error.error_code
        workflow.error_json = error.model_dump(mode="json")
        workflow.primary_node_execution_id = None
        workflow.active_node_execution_ids_json = []
        workflow.completed_at = now
        workflow.reserved_estimated_cost = Decimal("0")
        run = await self.require_run(workflow.run_id)
        run.status = RunStatus.FAILED
        run.completed_at = now
        self.bump_snapshot(workflow)
        event_suffix = "failed" if error.outcome_is_known else "outcome_unknown"
        await self.append_event(
            workflow,
            event_type=f"agent.workflow.{event_suffix}",
            public_summary=error.public_message,
            public_payload={"error": error.model_dump(mode="json")},
        )

    async def cancel_workflow(
        self,
        workflow: LlmAgentWorkflowExecution,
        *,
        error: WorkflowErrorRead,
    ) -> None:
        """Finalize unfinished child facts and persist request cancellation once."""

        await self.db_session.refresh(workflow)
        if workflow.status in _TERMINAL_WORKFLOW_STATUSES:
            return
        await self._finalize_active_nodes(workflow, error=error, cancelled=True)
        await self._finalize_child_execution_facts(workflow, cancelled=True)
        await self.db_session.refresh(workflow)
        now = utc_now()
        workflow.status = AgentWorkflowStatus.CANCELLED
        workflow.primary_node_execution_id = None
        workflow.active_node_execution_ids_json = []
        workflow.completed_at = now
        workflow.reserved_estimated_cost = Decimal("0")
        run = await self.require_run(workflow.run_id)
        run.status = RunStatus.CANCELLED
        run.completed_at = now
        from nexuspilot_api.services.user_interactions import cancel_interactions

        await cancel_interactions(self.db_session, workflow.run_id)
        self.bump_snapshot(workflow)
        await self.append_event(
            workflow,
            event_type="agent.workflow.cancelled",
            public_summary="Agent workflow was cancelled",
            public_payload={},
        )

    async def _finalize_active_nodes(
        self,
        workflow: LlmAgentWorkflowExecution,
        *,
        error: WorkflowErrorRead,
        cancelled: bool,
    ) -> None:
        """Finalize every running node before recording a terminal workflow state."""

        active_nodes = list(
            (
                await self.db_session.scalars(
                    select(LlmAgentWorkflowNodeExecution).where(
                        LlmAgentWorkflowNodeExecution.workflow_execution_id
                        == workflow.workflow_execution_id,
                        LlmAgentWorkflowNodeExecution.status == AgentWorkflowNodeStatus.RUNNING,
                    )
                )
            ).all()
        )
        for active_node in active_nodes:
            await self.fail_node(
                workflow,
                active_node,
                error,
                cancelled=cancelled,
            )

    async def _finalize_child_execution_facts(
        self,
        workflow: LlmAgentWorkflowExecution,
        *,
        cancelled: bool,
    ) -> None:
        """Close both node-owned tasks and tasks with a separate Agent Run on failure/stop."""

        agent_runs = list(
            (
                await self.db_session.scalars(
                    select(LlmAgentRun).where(
                        LlmAgentRun.workflow_execution_id == workflow.workflow_execution_id
                    )
                )
            ).all()
        )
        now = utc_now()
        task_terminal_status = TaskStatus.CANCELLED if cancelled else TaskStatus.FAILED
        agent_terminal_status = AgentRunStatus.CANCELLED if cancelled else AgentRunStatus.FAILED
        # The general controller and reviewer have a node/task but no LlmAgentRun.
        node_tasks = select(LlmAgentWorkflowNodeExecution.task_id).where(
            LlmAgentWorkflowNodeExecution.workflow_execution_id == workflow.workflow_execution_id,
            LlmAgentWorkflowNodeExecution.run_id == workflow.run_id,
        )
        await self.db_session.execute(
            update(LlmTask)
            .where(
                LlmTask.run_id == workflow.run_id,
                LlmTask.task_id.in_(node_tasks),
                LlmTask.status.not_in(_TERMINAL_TASK_STATUSES),
            )
            .values(status=task_terminal_status, completed_at=now)
        )
        for agent_run in agent_runs:
            if agent_run.status not in _TERMINAL_AGENT_RUN_STATUSES:
                agent_run.status = agent_terminal_status
                agent_run.completed_at = now
            task = await self.db_session.get(LlmTask, agent_run.task_id)
            if task is not None and task.status not in _TERMINAL_TASK_STATUSES:
                task.status = task_terminal_status
                task.completed_at = now
            turns = list(
                (
                    await self.db_session.scalars(
                        select(LlmAgentTurn).where(
                            LlmAgentTurn.agent_run_id == agent_run.agent_run_id,
                            LlmAgentTurn.status == AgentTurnStatus.STARTED,
                        )
                    )
                ).all()
            )
            for turn in turns:
                if turn.node_execution_id is not None:
                    node = await self.db_session.get(
                        LlmAgentWorkflowNodeExecution,
                        turn.node_execution_id,
                    )
                    if node is not None:
                        evidence, _ = await self.node_attempt_evidence_and_usage(
                            workflow,
                            node,
                        )
                        if evidence.model_attempt_ids:
                            turn.model_attempt_id = evidence.model_attempt_ids[0]
                turn.status = AgentTurnStatus.FAILED
                turn.completed_at = now
        await self.db_session.commit()

    async def node_attempt_evidence_and_usage(
        self,
        workflow: LlmAgentWorkflowExecution,
        node: LlmAgentWorkflowNodeExecution,
    ) -> tuple[NodeEvidenceRead, NodeUsageRead]:
        """Recover every model round and tool record, including failed intermediate calls."""

        request_key = f"agent:{workflow.workflow_execution_id}:{node.node_sequence}"
        attempts = list(
            await self.db_session.scalars(
                select(LlmModelAttempt)
                .where(
                    or_(
                        LlmModelAttempt.request_key == request_key,
                        LlmModelAttempt.request_key.like(f"{request_key}:round:%"),
                    )
                )
                .order_by(LlmModelAttempt.started_at)
            )
        )
        ids = [attempt.attempt_id for attempt in attempts]
        tool_records = list(
            await self.db_session.scalars(
                select(LlmModelToolCall)
                .where(LlmModelToolCall.attempt_id.in_(ids))
                .order_by(LlmModelToolCall.started_at, LlmModelToolCall.tool_call_id)
            )
        )
        tool_ids = [call.tool_call_id for call in tool_records]
        return (
            NodeEvidenceRead(
                model_attempt_ids=ids,
                tool_call_ids=tool_ids,
                tool_results=[
                    {
                        "tool_call_id": call.tool_call_id,
                        "tool_name": call.tool_name,
                        "version": call.tool_version,
                        "status": call.status,
                        "error_code": call.error_code,
                        "file_id": call.input_json.get("file_id"),
                    }
                    for call in tool_records
                ],
            ),
            NodeUsageRead(
                input_tokens=sum(a.input_tokens or 0 for a in attempts),
                output_tokens=sum(a.output_tokens or 0 for a in attempts),
                cached_tokens=sum(a.cached_tokens or 0 for a in attempts),
                estimated_cost=sum(
                    (a.estimated_cost or Decimal("0") for a in attempts), Decimal("0")
                ),
                model_call_count=len(attempts),
                tool_call_count=len(tool_ids),
            ),
        )

    async def reconcile_terminal_usage(self, workflow_id: str) -> None:
        """Replace terminal-node accounting from committed attempts, never revive output or status.

        An explicit cancellation may commit before an in-flight provider returns.
        Discard uncommitted business changes first; serialize accounting with the
        workflow row and replace totals rather than adding them a second time.
        """
        await self.db_session.rollback()
        workflow = await self.db_session.scalar(
            select(LlmAgentWorkflowExecution)
            .where(LlmAgentWorkflowExecution.workflow_execution_id == workflow_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if workflow is None or workflow.status not in {
            AgentWorkflowStatus.CANCELLED,
            AgentWorkflowStatus.FAILED,
            AgentWorkflowStatus.OUTCOME_UNKNOWN,
        }:
            return
        nodes = list(
            await self.db_session.scalars(
                select(LlmAgentWorkflowNodeExecution).where(
                    LlmAgentWorkflowNodeExecution.workflow_execution_id == workflow_id,
                    LlmAgentWorkflowNodeExecution.status.in_(
                        [
                            AgentWorkflowNodeStatus.CANCELLED,
                            AgentWorkflowNodeStatus.FAILED,
                            AgentWorkflowNodeStatus.OUTCOME_UNKNOWN,
                        ]
                    ),
                )
            )
        )
        changed = False
        for node in nodes:
            evidence, usage = await self.node_attempt_evidence_and_usage(workflow, node)
            updated = {
                **(node.evidence_json or {}),
                "model_attempt_ids": evidence.model_attempt_ids,
                "tool_call_ids": evidence.tool_call_ids,
                "tool_results": evidence.tool_results,
            }
            if node.usage_json != usage.model_dump(mode="json") or node.evidence_json != updated:
                node.usage_json = usage.model_dump(mode="json")
                node.evidence_json = updated
                changed = True
        if changed:
            self.bump_snapshot(workflow)
        await self.db_session.commit()

    async def record_tool_progress(self, workflow, node) -> None:
        """Commit read-tool evidence and a replayable progress event while the Worker continues."""
        # The same workflow row serializes event numbers from concurrent Workers in MySQL.
        await self.db_session.execute(
            select(LlmAgentWorkflowExecution)
            .where(
                LlmAgentWorkflowExecution.workflow_execution_id == workflow.workflow_execution_id
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        await self.ensure_workflow_running(workflow)
        evidence, usage = await self.node_attempt_evidence_and_usage(workflow, node)
        node.evidence_json = evidence.model_dump(mode="json")
        node.usage_json = usage.model_dump(mode="json")
        count = len(evidence.tool_call_ids)
        summary = f"已记录 {count} 次工具调用，Agent 继续处理"
        activity = {
            "schema_version": "node_activity_summary.v1",
            "phase": "running",
            "text": summary,
            "source": "typed_output",
        }
        node.public_view_json = {
            **(node.public_view_json or {}),
            "summary": summary,
            "activity": activity,
        }
        self.bump_snapshot(workflow)
        await self.append_event(
            workflow,
            event_type="agent.node.progress",
            node=node,
            public_summary=summary,
            public_payload={"node_key": node.node_key, "activity": activity},
        )

    async def assert_workflow_usage_matches_model_attempts(
        self,
        workflow: LlmAgentWorkflowExecution,
        nodes: list[LlmAgentWorkflowNodeExecution],
    ) -> None:
        """Reject final aggregation when node usage diverges from persisted models or tools."""

        attempts = list(
            (
                await self.db_session.scalars(
                    select(LlmModelAttempt).where(
                        LlmModelAttempt.request_key.like(
                            f"agent:{workflow.workflow_execution_id}:%"
                        )
                    )
                )
            ).all()
        )
        node_usages = [NodeUsageRead.model_validate(node.usage_json or {}) for node in nodes]
        node_totals = NodeUsageRead(
            input_tokens=sum(item.input_tokens for item in node_usages),
            output_tokens=sum(item.output_tokens for item in node_usages),
            cached_tokens=sum(item.cached_tokens for item in node_usages),
            estimated_cost=sum(
                (item.estimated_cost for item in node_usages),
                Decimal("0"),
            ),
            model_call_count=sum(item.model_call_count for item in node_usages),
            tool_call_count=sum(item.tool_call_count for item in node_usages),
        )
        attempt_totals = NodeUsageRead(
            input_tokens=sum(item.input_tokens or 0 for item in attempts),
            output_tokens=sum(item.output_tokens or 0 for item in attempts),
            cached_tokens=sum(item.cached_tokens or 0 for item in attempts),
            estimated_cost=sum(
                (item.estimated_cost or Decimal("0") for item in attempts),
                Decimal("0"),
            ),
            model_call_count=len(attempts),
            tool_call_count=await self.db_session.scalar(
                select(func.count())
                .select_from(LlmModelToolCall)
                .where(LlmModelToolCall.attempt_id.in_([a.attempt_id for a in attempts]))
            )
            or 0,
        )
        if node_totals != attempt_totals:
            raise InvalidRequestError(
                "Agent workflow node usage does not match committed model Attempts"
            )

    async def node_has_outcome_unknown_attempt(
        self,
        workflow: LlmAgentWorkflowExecution,
        node: LlmAgentWorkflowNodeExecution,
    ) -> bool:
        """Return whether cancellation left any Provider round in this node indeterminate."""

        request_key = f"agent:{workflow.workflow_execution_id}:{node.node_sequence}"
        attempt_status = await self.db_session.scalar(
            select(LlmModelAttempt.status)
            .where(
                or_(
                    LlmModelAttempt.request_key == request_key,
                    LlmModelAttempt.request_key.like(f"{request_key}:round:%"),
                ),
                LlmModelAttempt.status == AttemptStatus.OUTCOME_UNKNOWN,
            )
            .limit(1)
        )
        return attempt_status == AttemptStatus.OUTCOME_UNKNOWN

    async def workflow_has_outcome_unknown_attempt(
        self,
        workflow: LlmAgentWorkflowExecution,
    ) -> bool:
        """Return whether any Provider call in this workflow has an unknown outcome."""

        attempt_id = await self.db_session.scalar(
            select(LlmModelAttempt.attempt_id).where(
                LlmModelAttempt.run_id == workflow.run_id,
                LlmModelAttempt.request_key.like(f"agent:{workflow.workflow_execution_id}:%"),
                LlmModelAttempt.status == AttemptStatus.OUTCOME_UNKNOWN,
            )
        )
        return attempt_id is not None

    async def start_task_and_agent(self, task: LlmTask, agent_run: LlmAgentRun) -> None:
        """Start one worker only after every persisted dependency Task completes."""

        dependency_task_ids = list(
            (
                await self.db_session.scalars(
                    select(LlmTaskDependency.depends_on_task_id).where(
                        LlmTaskDependency.task_id == task.task_id
                    )
                )
            ).all()
        )
        for dependency_task_id in dependency_task_ids:
            dependency_task = await self.db_session.get(LlmTask, dependency_task_id)
            if dependency_task is None or dependency_task.status != TaskStatus.COMPLETED:
                raise ResourceConflictError(
                    "Agent Task cannot start before all dependency Tasks complete"
                )
        now = utc_now()
        task.status = TaskStatus.RUNNING
        task.current_attempt = 1
        task.started_at = now
        agent_run.status = AgentRunStatus.RUNNING
        agent_run.started_at = now
        await self.db_session.commit()

    async def complete_task_and_agent(self, task: LlmTask, agent_run: LlmAgentRun) -> None:
        """Mark one Task and Agent Run complete only after its Handoff is durable."""

        now = utc_now()
        task.status = TaskStatus.COMPLETED
        task.completed_at = now
        agent_run.status = AgentRunStatus.COMPLETED
        agent_run.completed_at = now
        await self.db_session.commit()

    async def start_agent_turn(
        self,
        agent_run: LlmAgentRun,
        node: LlmAgentWorkflowNodeExecution,
    ) -> LlmAgentTurn:
        """Create one ordered model Turn and advance the Agent Run sequence."""

        agent_run.current_turn_sequence += 1
        turn = LlmAgentTurn(
            agent_turn_id=new_id(),
            node_execution_id=node.node_execution_id,
            agent_run_id=agent_run.agent_run_id,
            turn_sequence=agent_run.current_turn_sequence,
            turn_type=AgentTurnType.MODEL,
            status=AgentTurnStatus.STARTED,
            started_at=utc_now(),
        )
        self.db_session.add(turn)
        await self.db_session.commit()
        return turn

    async def complete_agent_turn(
        self,
        turn: LlmAgentTurn,
        agent_run: LlmAgentRun,
        model_attempt_id: str,
    ) -> None:
        """Link one completed Model Attempt to its Agent Turn and persist completion."""

        attempt = await self.db_session.get(LlmModelAttempt, model_attempt_id)
        if (
            attempt is None
            or attempt.run_id != agent_run.run_id
            or attempt.task_id != agent_run.task_id
            or attempt.status != AttemptStatus.COMPLETED
            or attempt.provider != agent_run.provider
            or attempt.model != agent_run.model
        ):
            raise InvalidRequestError(
                "Completed Model Attempt does not match the Agent Run Task and binding"
            )
        turn.model_attempt_id = model_attempt_id
        turn.status = AgentTurnStatus.COMPLETED
        turn.completed_at = utc_now()
        await self.db_session.commit()

    async def save_final_message(
        self,
        run: LlmRun,
        output: FinalSynthesisModelOutput,
    ) -> str | None:
        """Stage generated prose without HTTP input caps; final-node bounds still apply."""

        if run.session_id is None:
            return None
        message = await create_message(
            self.db_session,
            run.session_id,
            GeneratedAssistantMessageCreate(
                role=MessageRole.ASSISTANT,
                content_text=output.final_text,
                run_id=run.run_id,
                metadata_json={
                    "source": "agent_workflow",
                    "schema_version": "final_synthesis_output.v1",
                },
            ),
            commit=False,
        )
        return message.message_id

    async def node_id_by_key(self, workflow_execution_id: str, node_key: str) -> str:
        """Return the latest occurrence without discarding the earlier round's node."""

        node_id = await self.db_session.scalar(
            select(LlmAgentWorkflowNodeExecution.node_execution_id)
            .where(
                LlmAgentWorkflowNodeExecution.workflow_execution_id == workflow_execution_id,
                LlmAgentWorkflowNodeExecution.node_key == node_key,
            )
            .order_by(LlmAgentWorkflowNodeExecution.node_sequence.desc())
            .limit(1)
        )
        if node_id is None:
            raise RuntimeError(f"Required workflow node {node_key} is missing")
        return node_id

    async def transport_attempt_count(self, model_attempt_id: str) -> int:
        """Return physical Provider call count from the durable logical Attempt."""

        attempt = await self.db_session.get(LlmModelAttempt, model_attempt_id)
        return (attempt.retry_count + 1) if attempt is not None else 0

    async def append_event(
        self,
        workflow: LlmAgentWorkflowExecution,
        *,
        event_type: str,
        public_summary: str,
        public_payload: dict,
        node: LlmAgentWorkflowNodeExecution | None = None,
        commit_event: bool = True,
    ) -> LlmAgentWorkflowEvent:
        """Allocate event sequence in SQL, then commit before notifying live observers.

        Worker progress may commit through another session, so an in-memory counter
        can be stale even when the coordinator is about to record a terminal error.
        App-owned Runs persist App-authenticated result links for both live and replayed events.
        """
        if "result_path" in public_payload or "node_result_path" in public_payload:
            from nexuspilot_api.features.identity.models.applications import RunApplicationContext

            if await self.db_session.get(RunApplicationContext, workflow.run_id) is not None:
                public_payload = dict(public_payload)
                for key in ("result_path", "node_result_path"):
                    path = public_payload.get(key)
                    if isinstance(path, str) and path.startswith("/api/v1/agent-workflows/"):
                        public_payload[key] = path.replace("/api/v1/", "/api/v1/app/", 1)
        await self.db_session.execute(
            update(LlmAgentWorkflowExecution)
            .where(
                LlmAgentWorkflowExecution.workflow_execution_id == workflow.workflow_execution_id
            )
            .values(event_count=LlmAgentWorkflowExecution.event_count + 1)
            .execution_options(synchronize_session=False)
        )
        event_sequence = await self.db_session.scalar(
            select(LlmAgentWorkflowExecution.event_count).where(
                LlmAgentWorkflowExecution.workflow_execution_id == workflow.workflow_execution_id
            )
        )
        set_committed_value(workflow, "event_count", event_sequence)
        event = LlmAgentWorkflowEvent(
            event_id=new_id(),
            workflow_execution_id=workflow.workflow_execution_id,
            run_id=workflow.run_id,
            node_execution_id=node.node_execution_id if node else None,
            event_sequence=event_sequence,
            event_type=event_type,
            workflow_status=workflow.status.value,
            node_status=node.status.value if node else None,
            public_payload_json=public_payload,
            occurred_at=utc_now(),
            public_summary=public_summary,
            trace_id=workflow.trace_id,
        )
        self.db_session.add(event)
        if commit_event:
            await self.db_session.commit()
            await self._notify_committed_events([event])
        return event

    async def _notify_committed_events(
        self,
        events: list[LlmAgentWorkflowEvent],
    ) -> None:
        """Notify a best-effort live observer without changing committed workflow state."""

        if self.event_sink is None:
            return
        for event in events:
            durable_event = AgentWorkflowEventRead(
                event_id=event.event_id,
                event_sequence=event.event_sequence,
                workflow_execution_id=event.workflow_execution_id,
                run_id=event.run_id,
                node_execution_id=event.node_execution_id,
                event_type=event.event_type,
                workflow_status=event.workflow_status,
                node_status=event.node_status,
                occurred_at=event.occurred_at,
                public_summary=event.public_summary,
                public_payload=event.public_payload_json,
                trace_id=event.trace_id,
            )
            try:
                await self.event_sink(durable_event)
            except Exception:
                logger.warning(
                    "Agent workflow live event observer failed after durable commit",
                    extra={
                        "workflow_execution_id": event.workflow_execution_id,
                        "workflow_event_id": event.event_id,
                        "workflow_event_sequence": event.event_sequence,
                    },
                    exc_info=True,
                )
                self.event_sink = None
                break

    async def reserve_model_call(
        self,
        workflow: LlmAgentWorkflowExecution,
        *,
        reserved_estimated_cost: Decimal | None,
        has_explicit_output_token_bound: bool = True,
        reserved_downstream_calls: int = 0,
    ) -> None:
        """Atomically count a running call, enforcing only explicit call and cost budgets."""

        reservation_cost = reserved_estimated_cost or Decimal("0")
        priced_budget_condition = select(LlmRun.run_id).where(
            LlmRun.run_id == LlmAgentWorkflowExecution.run_id,
            or_(
                LlmRun.budget_limit.is_(None),
                (
                    reserved_estimated_cost is not None
                    and LlmRun.cost_used
                    + LlmAgentWorkflowExecution.reserved_estimated_cost
                    + reservation_cost
                    <= LlmRun.budget_limit
                ),
            ),
        )
        reservation_update = await self.db_session.execute(
            update(LlmAgentWorkflowExecution)
            .where(
                LlmAgentWorkflowExecution.workflow_execution_id == workflow.workflow_execution_id,
                LlmAgentWorkflowExecution.status == AgentWorkflowStatus.RUNNING,
                or_(
                    LlmAgentWorkflowExecution.max_model_calls == 0,
                    LlmAgentWorkflowExecution.model_call_count
                    < LlmAgentWorkflowExecution.max_model_calls - reserved_downstream_calls,
                ),
                priced_budget_condition.exists(),
            )
            .values(
                model_call_count=LlmAgentWorkflowExecution.model_call_count + 1,
                reserved_estimated_cost=(
                    LlmAgentWorkflowExecution.reserved_estimated_cost + reservation_cost
                ),
                version=LlmAgentWorkflowExecution.version + 1,
                snapshot_version=LlmAgentWorkflowExecution.snapshot_version + 1,
            )
        )
        if reservation_update.rowcount == 1:
            await self.db_session.commit()
            await self.db_session.refresh(workflow)
            return

        await self.db_session.rollback()
        await self.db_session.refresh(workflow)
        if workflow.status != AgentWorkflowStatus.RUNNING:
            raise WorkflowExecutionStopped
        if workflow.max_model_calls and (
            workflow.model_call_count >= workflow.max_model_calls - reserved_downstream_calls
        ):
            raise InvalidRequestError(
                "Agent workflow reached its model-call limit; downstream calls are reserved"
            )
        run = await self.require_run(workflow.run_id)
        if run.budget_limit is not None and reserved_estimated_cost is None:
            if not has_explicit_output_token_bound:
                raise InvalidRequestError(
                    "Run budget requires explicit max_output_tokens before provider call"
                )
            raise InvalidRequestError(
                "Run budget requires a configured model price before provider call"
            )
        raise InvalidRequestError("Run budget cannot cover the reserved model call cost")

    async def release_model_cost_reservation(
        self,
        workflow: LlmAgentWorkflowExecution,
        *,
        reserved_estimated_cost: Decimal | None,
    ) -> None:
        """Atomically remove one in-flight call reservation without changing actual cost."""

        if reserved_estimated_cost is None or reserved_estimated_cost == 0:
            return
        await self.db_session.execute(
            update(LlmAgentWorkflowExecution)
            .where(
                LlmAgentWorkflowExecution.workflow_execution_id == workflow.workflow_execution_id
            )
            .values(
                reserved_estimated_cost=case(
                    (
                        LlmAgentWorkflowExecution.reserved_estimated_cost
                        >= reserved_estimated_cost,
                        LlmAgentWorkflowExecution.reserved_estimated_cost - reserved_estimated_cost,
                    ),
                    else_=Decimal("0"),
                ),
                version=LlmAgentWorkflowExecution.version + 1,
                snapshot_version=LlmAgentWorkflowExecution.snapshot_version + 1,
            )
        )
        await self.db_session.commit()
        await self.db_session.refresh(workflow)

    async def ensure_workflow_running(
        self,
        workflow: LlmAgentWorkflowExecution,
    ) -> None:
        """Reject stale Worker ownership, terminal execution or exhausted wall time."""

        from nexuspilot_api.features.agent_runtime.services.workflow_ownership import (
            verify_execution_claim,
        )

        await verify_execution_claim(self.db_session)

        await self.db_session.refresh(workflow)
        if workflow.status != AgentWorkflowStatus.RUNNING:
            raise WorkflowExecutionStopped
        if self.remaining_wall_time_ms(workflow) <= 0:
            raise InvalidRequestError("Agent workflow wall-time limit is exhausted")

    def remaining_wall_time_ms(self, workflow: LlmAgentWorkflowExecution) -> int:
        """Return the non-negative wall-clock allowance remaining for this workflow."""

        elapsed_ms = max(
            0,
            int(
                (_as_utc(utc_now()) - _as_utc(workflow.started_at or utc_now())).total_seconds()
                * 1_000
            ),
        )
        return max(0, workflow.wall_time_limit_ms - elapsed_ms)

    async def build_node_budget(
        self,
        workflow: LlmAgentWorkflowExecution,
        *,
        node_count: int,
        cost_used_before: Decimal | None = None,
    ) -> NodeBudgetRead:
        """Calculate a node budget projection from current durable Run and workflow facts."""

        run = await self.require_run(workflow.run_id)
        remaining_cost = None
        if run.budget_limit is not None:
            remaining_cost = max(
                Decimal("0"),
                run.budget_limit - run.cost_used - workflow.reserved_estimated_cost,
            )
        return NodeBudgetRead(
            cost_limit=run.budget_limit,
            cost_used_before=(run.cost_used if cost_used_before is None else cost_used_before),
            cost_used_after=run.cost_used,
            remaining_cost=remaining_cost,
            reserved_estimated_cost=workflow.reserved_estimated_cost,
            remaining_model_calls=remaining_call_budget(workflow),
            remaining_nodes=max(0, workflow.max_nodes - node_count),
            remaining_wall_time_ms=self.remaining_wall_time_ms(workflow),
        )

    async def require_run(self, run_id: str) -> LlmRun:
        """Return the owning Run or raise the stable resource-not-found error."""

        run = await self.db_session.get(LlmRun, run_id)
        if run is None:
            raise ResourceNotFoundError("Run")
        return run

    def bump_snapshot(self, workflow: LlmAgentWorkflowExecution) -> None:
        """Advance optimistic workflow and result-snapshot versions together."""

        workflow.version += 1
        workflow.snapshot_version += 1

    def _require_workflow_definition(
        self,
        workflow: LlmAgentWorkflowExecution,
    ) -> AgentWorkflowDefinition:
        """Return the immutable definition selected when this workflow was created."""

        return self.workflow_definitions.require_definition(
            workflow.workflow_name,
            workflow.workflow_version,
            workflow.execution_profile,
        )


def _as_utc(value: datetime) -> datetime:
    """Treat SQLite-naive persisted UTC values as UTC for elapsed calculations."""

    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _progress_total(
    workflow: LlmAgentWorkflowExecution,
    node_sequence: int,
) -> int:
    """Return a display bound that never falls below the durable node sequence."""

    return min(workflow.max_nodes, max(11, node_sequence))
