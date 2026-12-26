"""Create Agent workflows and manage the database session used for each execution."""

from nexuspilot_models.pricing import PriceCatalog
from nexuspilot_models.registry import ProviderRegistry
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexuspilot_api.core.errors import ResourceConflictError, ResourceNotFoundError
from nexuspilot_api.features.agent_runtime.schemas.agent_workflows import (
    AgentModelBinding,
    AgentWorkflowCreate,
    AgentWorkflowResultRead,
    AgentWorkflowSummaryRead,
    DefaultAgentBinding,
    WorkflowErrorRead,
)
from nexuspilot_api.features.agent_runtime.services.general_agent_orchestrator import (
    GeneralAgentOrchestrator,
)
from nexuspilot_api.features.agent_runtime.services.model_only_workflow_orchestrator import (
    ModelOnlyWorkflowOrchestrator,
)
from nexuspilot_api.features.agent_runtime.services.workflow_definition_registry import (
    DEFAULT_WORKFLOW_DEFINITION_REGISTRY,
    WorkflowDefinitionRegistry,
)
from nexuspilot_api.features.agent_runtime.services.workflow_execution_state_service import (
    EventSink,
    WorkflowExecutionStateService,
)
from nexuspilot_api.features.agent_runtime.services.workflow_ownership import inline_ownership
from nexuspilot_api.features.agent_runtime.services.workflow_policy import hash_workflow_request
from nexuspilot_api.features.agent_runtime.services.workflow_query_service import (
    get_workflow_result,
    get_workflow_summary,
)
from nexuspilot_api.infrastructure.object_storage import ObjectStorage
from nexuspilot_api.models import AgentWorkflowStatus, LlmAgentWorkflowExecution, LlmRun
from nexuspilot_api.services.conversation_file_service import conversation_file_ids
from nexuspilot_api.services.default_model import model_name, resolve_run_default
from nexuspilot_api.services.model_reasoning_policy_service import (
    resolve_registered_model_reasoning_configuration,
)


async def load_execution_workflow(db, workflow_id: str) -> LlmAgentWorkflowExecution:
    """Restore ownership from persisted metadata before loading private request bodies.

    A fresh stream or Worker session has no HTTP identity. Bind only the exact Run
    and matching principal, never a caller's App header. This does not grant active
    access: the tool loader and attempt admission still recheck revocation.
    """
    from nexuspilot_api.features.identity.models.applications import (
        ApplicationUserMapping,
        RunApplicationContext,
    )

    row = (await db.execute(
        select(
            LlmRun.user_id, RunApplicationContext.mapping_id,
            ApplicationUserMapping.pilot_principal_id,
        )
        .select_from(LlmAgentWorkflowExecution)
        .join(LlmRun, LlmRun.run_id == LlmAgentWorkflowExecution.run_id)
        .outerjoin(RunApplicationContext, RunApplicationContext.run_id == LlmRun.run_id)
        .outerjoin(
            ApplicationUserMapping,
            ApplicationUserMapping.mapping_id == RunApplicationContext.mapping_id,
        )
        .where(LlmAgentWorkflowExecution.workflow_execution_id == workflow_id)
    )).one_or_none()
    if row is None or (row.mapping_id is not None and row.pilot_principal_id != row.user_id):
        raise ResourceNotFoundError("Agent Workflow")
    db.info["authorized_user_id"] = row.user_id
    if row.mapping_id is not None:
        db.info["authorized_application_mapping_id"] = row.mapping_id
    workflow = await db.get(LlmAgentWorkflowExecution, workflow_id)
    if workflow is None:
        raise ResourceNotFoundError("Agent Workflow")
    return workflow


class AgentWorkflowExecutionService:
    """Handle workflow creation, result retrieval, and execution-scoped sessions."""

    def __init__(
        self,
        *,
        registry: ProviderRegistry,
        prices: PriceCatalog,
        db_session: AsyncSession,
        db_session_factory: async_sessionmaker[AsyncSession],
        storage: ObjectStorage,
        workflow_definitions: WorkflowDefinitionRegistry | None = None,
    ) -> None:
        """Bind shared dependencies; the persisted definition selects the runner."""

        self.registry = registry
        self.prices = prices
        self.db_session = db_session
        self.db_session_factory = db_session_factory
        self.storage = storage
        self.workflow_definitions = workflow_definitions or DEFAULT_WORKFLOW_DEFINITION_REGISTRY
        self.workflow_orchestrator = self._create_workflow_orchestrator(db_session)
        self.workflow_state: WorkflowExecutionStateService = (
            self.workflow_orchestrator.workflow_state
        )

    async def create_and_execute(
        self,
        run_id: str,
        payload: AgentWorkflowCreate,
        *,
        event_sink: EventSink | None = None,
    ) -> tuple[AgentWorkflowResultRead, bool]:
        """Create one idempotent workflow, execute it once, and return its snapshot."""

        workflow, replayed = await self.prepare_workflow(
            run_id,
            payload,
            event_sink=event_sink,
        )
        if replayed:
            result = await get_workflow_result(
                self.db_session,
                workflow.workflow_execution_id,
            )
            return result, True
        if workflow.execution_backend == "worker":
            return await get_workflow_result(self.db_session, workflow.workflow_execution_id), False
        result = await self.execute_prepared_workflow(workflow, payload)
        return result, False

    async def prepare_workflow(
        self,
        run_id: str,
        payload: AgentWorkflowCreate,
        *,
        event_sink: EventSink | None = None,
    ) -> tuple[LlmAgentWorkflowExecution, bool]:
        """Derive attachment permissions and defer model resolution until after replay checks."""

        existing = await self.db_session.scalar(
            select(LlmAgentWorkflowExecution).where(
                LlmAgentWorkflowExecution.run_id == run_id,
                LlmAgentWorkflowExecution.idempotency_key == payload.idempotency_key,
            )
        )
        # Historical requests replay their original policy; newly created turns
        # derive file permissions from their saved, owner-scoped attachments.
        exact_replay = existing is not None and existing.request_hash == hash_workflow_request(
            payload
        )
        if (
            payload.workflow_name == "model_only"
            and not exact_replay
            and await conversation_file_ids(self.db_session, run_id)
        ):
            payload = payload.model_copy(update={"execution_profile": "tool_enabled_v1"})
        self.workflow_state.set_event_sink(event_sink)
        return await self.workflow_state.create_workflow(
            run_id,
            payload,
            validate_new_workflow=lambda: self._prepare_bindings(run_id, payload),
        )

    async def _prepare_bindings(
        self, run_id: str, payload: AgentWorkflowCreate
    ) -> AgentWorkflowCreate:
        """Admit one target satisfying every logical role, leaving explicit bindings untouched."""
        from nexuspilot_api.core.config import get_settings
        from nexuspilot_api.features.identity.services.application_usage import pin_workflow_default
        from nexuspilot_api.services.model_pool_routing import RouteNeeds, reasoning_requirement
        from nexuspilot_api.services.tool_context import estimate_text_tokens

        roles = dict(payload.role_bindings)
        defaults = {k: v for k, v in roles.items() if isinstance(v, DefaultAgentBinding)}
        if defaults:
            needs = None
            if get_settings().default_model_pool:
                run = await self.db_session.get(LlmRun, run_id)
                needs = RouteNeeds(
                    stream="controller" in defaults,
                    tools=(
                        payload.execution_profile != "model_only_v1"
                        and payload.application_native_tools_enabled
                    ),
                    structured=payload.workflow_name == "model_only"
                    and any(b.structured_output_mode == "native_schema" for b in defaults.values()),
                    reasoning=reasoning_requirement(payload.reasoning),
                    context_tokens=estimate_text_tokens(run.user_request)
                    + estimate_text_tokens(payload.application_protocol_instructions or "")
                    + max(b.max_output_tokens or 1 for b in defaults.values()),
                    roles=tuple(sorted(defaults)),
                )
            target = await resolve_run_default(
                self.db_session, self.registry, run_id=run_id, needs=needs, entry_point="agent"
            )
            await pin_workflow_default(self.db_session, run_id, model_name(target))
            for role, binding in defaults.items():
                roles[role] = AgentModelBinding(
                    provider=target.provider,
                    model=target.model_identifier,
                    **binding.model_dump(exclude={"model"}),
                )
            payload = payload.model_copy(update={"role_bindings": roles, "model": None})
        await self._validate_reasoning_bindings(payload)
        return payload

    async def _validate_reasoning_bindings(self, payload: AgentWorkflowCreate) -> None:
        """Require every supplied Agent role model to resolve the shared reasoning choice."""

        validated_model_keys: set[tuple[str, str]] = set()
        for binding in payload.role_bindings.values():
            model_key = (binding.provider.value, binding.model)
            if model_key in validated_model_keys:
                continue
            await resolve_registered_model_reasoning_configuration(
                self.db_session,
                provider=binding.provider,
                model=binding.model,
                requested_reasoning=payload.reasoning,
                require_registration=True,
            )
            validated_model_keys.add(model_key)

    async def execute_prepared_workflow(
        self,
        workflow: LlmAgentWorkflowExecution,
        payload: AgentWorkflowCreate,
    ) -> AgentWorkflowResultRead:
        """Use the durable definition and bind any synchronous inline runner to its lease."""

        orchestrator = self._create_workflow_orchestrator(
            self.db_session,
            workflow_name=workflow.workflow_name,
        )
        orchestrator.workflow_state.set_event_sink(self.workflow_state.event_sink)
        async with inline_ownership(self.db_session, self.db_session_factory, workflow):
            await orchestrator.execute(workflow, payload)
        return await get_workflow_result(
            self.db_session,
            workflow.workflow_execution_id,
        )

    async def execute_prepared_workflow_in_new_session(
        self,
        workflow_execution_id: str,
        payload: AgentWorkflowCreate,
        *,
        event_sink: EventSink,
    ) -> AgentWorkflowResultRead:
        """Bind the saved principal and execution lease independently of the HTTP observer."""

        async with self.db_session_factory() as db_session:
            workflow = await load_execution_workflow(db_session, workflow_execution_id)
            workflow_orchestrator = self._create_workflow_orchestrator(
                db_session,
                workflow_name=workflow.workflow_name,
            )
            workflow_orchestrator.workflow_state.set_event_sink(event_sink)
            async with inline_ownership(db_session, self.db_session_factory, workflow):
                await workflow_orchestrator.execute(workflow, payload)
            return await get_workflow_result(db_session, workflow_execution_id)

    async def cancel_workflow_execution(
        self,
        workflow_execution_id: str,
    ) -> AgentWorkflowSummaryRead:
        """Cancel future workflow nodes and finalize currently active execution facts."""

        workflow = await self.db_session.scalar(
            select(LlmAgentWorkflowExecution)
            .where(LlmAgentWorkflowExecution.workflow_execution_id == workflow_execution_id)
            .with_for_update()
        )
        if workflow is None:
            raise ResourceNotFoundError("Agent Workflow")
        if workflow.status == AgentWorkflowStatus.CANCELLED:
            await self.db_session.commit()
            return await get_workflow_summary(self.db_session, workflow_execution_id)
        if workflow.status in {
            AgentWorkflowStatus.COMPLETED,
            AgentWorkflowStatus.FAILED,
            AgentWorkflowStatus.OUTCOME_UNKNOWN,
        }:
            raise ResourceConflictError(
                f"Cannot cancel Agent Workflow in {workflow.status.value} status"
            )
        await self.workflow_state.cancel_workflow(
            workflow,
            error=WorkflowErrorRead(
                error_code="agent_workflow_cancelled",
                error_type="workflow_error",
                public_message="Workflow was cancelled by an explicit client request.",
                is_retryable=False,
                outcome_is_known=True,
            ),
        )
        return await get_workflow_summary(self.db_session, workflow_execution_id)

    def _create_workflow_orchestrator(
        self,
        db_session: AsyncSession,
        *,
        workflow_name: str = "model_only",
    ) -> ModelOnlyWorkflowOrchestrator:
        """Reuse execution dependencies while preserving the default legacy runner."""

        runner = (
            GeneralAgentOrchestrator
            if workflow_name == "general_agent"
            else ModelOnlyWorkflowOrchestrator
        )
        return runner(
            registry=self.registry,
            prices=self.prices,
            db_session=db_session,
            db_session_factory=self.db_session_factory,
            storage=self.storage,
            workflow_definitions=self.workflow_definitions,
        )
