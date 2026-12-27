"""Service-authenticated App Runs using existing workflow routes and execution services."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from nexuspilot_api.features.agent_runtime.dependencies import (
    AgentWorkflowExecutionServiceDependency,
)
from nexuspilot_api.features.agent_runtime.routers.agent_workflows import (
    WORKFLOW_CREATE_RESPONSES,
    post_agent_workflow,
    workflow_lifecycle_router,
)
from nexuspilot_api.features.agent_runtime.schemas.agent_workflows import (
    AgentWorkflowCreate,
    AgentWorkflowResultRead,
    ApplicationAgentWorkflowCreate,
    DefaultAgentBinding,
)
from nexuspilot_api.features.identity.models.applications import (
    Application,
    ApplicationUserMapping,
    RunApplicationContext,
)
from nexuspilot_api.features.identity.resource_access import (
    OWNER_SESSION_KEY,
    validate_resource_references,
)
from nexuspilot_api.features.identity.routers.user_instructions import (
    router as user_instructions_router,
)
from nexuspilot_api.features.identity.services.application_identity import resolve_application_user
from nexuspilot_api.features.memory.routers.product_memory import app_management_router
from nexuspilot_api.features.memory.routers.product_memory import router as memory_router
from nexuspilot_api.features.memory.routers.sharing import router as memory_sharing_router
from nexuspilot_api.models import LlmAgentWorkflowExecution, LlmModelAttempt, LlmModelToolCall
from nexuspilot_api.routers.common import DatabaseSessionDependency
from nexuspilot_api.routers.user_interactions import router as interaction_router
from nexuspilot_api.schemas.runs import RunCreate, RunRead
from nexuspilot_api.services.application_tools import (
    HOSTED_MEMORY_ENTRIES,
    HOSTED_MEMORY_NAMES,
    AppCapability,
    application_grants,
    application_tool_configurations,
    authorized_application_context,
    connection_for,
    pinned_application_tools,
)
from nexuspilot_api.services.run_service import cancel_run, create_run


async def authenticate_application(request: Request, db: DatabaseSessionDependency):
    """Pin both owner and App mapping before authorizing any persisted Run references."""
    if request.cookies.get("nexuspilot_session"):
        raise HTTPException(400, "Browser and application identities cannot be combined")
    app_id = request.headers.get("x-application-id", "")
    from nexuspilot_api.features.identity.services.application_keys import authenticate_service

    await authenticate_service(
        db,
        request,
        interface="ecosystem",
        app_id=app_id,
        scope="read" if request.method in {"HEAD", "GET"} else "execute",
    )
    subject = request.headers.get("x-external-user-id", "")
    if not 1 <= len(subject) <= 128:
        raise HTTPException(422, "Application subject is required")
    # Only a configured, authenticated backend can provision its first App row.
    app = await db.get(Application, app_id)
    if app is None:
        from sqlalchemy.exc import IntegrityError

        try:
            async with db.begin_nested():
                db.add(Application(application_id=app_id))
                await db.flush()
        except IntegrityError:
            if (
                await db.scalar(
                    select(Application)
                    .where(Application.application_id == app_id)
                    .with_for_update()
                )
                is None
            ):
                raise
        await db.commit()
    mapping = await resolve_application_user(db, application_id=app_id, external_user_id=subject)
    db.info[OWNER_SESSION_KEY] = mapping.pilot_principal_id
    db.info["authorized_application_mapping_id"] = mapping.mapping_id
    db.info["memory_tools_allowed"] = True
    db.info["memory_api_entry"] = mapping.application_id
    await validate_resource_references(db, request.path_params, mapping.pilot_principal_id)
    for key, value in request.query_params.multi_items():
        await validate_resource_references(db, {key: value}, mapping.pilot_principal_id)
    if request.method == "POST" and request.url.path.endswith("/agent-workflows"):
        body = await request.json()
        if (
            not isinstance(body, dict)
            or body.get("workflow_name") != "general_agent"
            or body.get("workflow_version") != "1.0.0"
            or body.get("execution_profile") != "general_tools_v1"
        ):
            raise HTTPException(422, "Application Runs require the general Agent definition")
        await validate_resource_references(db, body, mapping.pilot_principal_id)
        context = await db.get(RunApplicationContext, request.path_params["run_id"])
        if context is None or context.mapping_id != mapping.mapping_id:
            raise HTTPException(404, "Application Run not found")
        from nexuspilot_api.features.identity.services.application_usage import (
            check_workflow_models,
        )

        await check_workflow_models(db, context.run_id, body)
    return mapping


ApplicationIdentity = Annotated[ApplicationUserMapping, Depends(authenticate_application)]
router = APIRouter(
    prefix="/api/v1/app",
    tags=["application-runs"],
    dependencies=[Depends(authenticate_application)],
)


class ApplicationRunCreate(BaseModel):
    """Allow an optional narrower subset of the server's approved tool families."""

    model_config = ConfigDict(extra="forbid")
    user_request: str = Field(min_length=1, max_length=100_000)
    scene_id: str | None = Field(default=None, min_length=1, max_length=64)
    capabilities: list[AppCapability] | None = Field(default=None, max_length=32)


@router.get("/runs/{run_id}/diagnostics")
async def get_application_diagnostics(
    run_id: str,
    identity: ApplicationIdentity,
    db: DatabaseSessionDependency,
    response: Response,
    limit: int = Query(50, ge=1, le=100),
    after_attempt_id: str | None = Query(None, min_length=36, max_length=36),
    after_tool_call_id: str | None = Query(None, min_length=36, max_length=36),
):
    """Return no-store structural diagnostics for the exact authenticated App Run."""
    from nexuspilot_api.features.identity.services.application_diagnostics import (
        read_application_diagnostics,
    )

    response.headers["Cache-Control"] = "no-store"
    return await read_application_diagnostics(
        db,
        identity,
        run_id,
        limit=limit,
        after_attempt_id=after_attempt_id,
        after_tool_call_id=after_tool_call_id,
    )


@router.post("/runs", response_model=RunRead, status_code=201)
async def post_application_run(
    payload: ApplicationRunCreate, identity: ApplicationIdentity, db: DatabaseSessionDependency
):
    """Create a Run and immutable tool grant together, using the existing body storage service."""
    config = await connection_for(db, identity.application_id)
    from nexuspilot_api.core.errors import ResourceNotFoundError

    try:
        allowed = application_grants(identity.application_id, config, payload.capabilities)
    except ResourceNotFoundError:
        raise HTTPException(403, "Application capability not approved") from None
    db.info["memory_tools_allowed"] = any(
        "memory_use" in tool.required_capabilities for tool in allowed
    )
    run = await create_run(
        db,
        RunCreate(
            user_request=payload.user_request,
            user_id=identity.pilot_principal_id,
            scene_id=payload.scene_id,
        ),
        commit=False,
    )
    from nexuspilot_api.features.identity.services.application_usage import bind_access

    await bind_access(
        db,
        run,
        interface="ecosystem",
        application_id=identity.application_id,
        versions={entry.name: entry.version for entry in allowed},
    )
    db.add(
        RunApplicationContext(
            run_id=run.run_id,
            mapping_id=identity.mapping_id,
            agent_id="general_agent",
            allowed_tool_versions={t.name: t.version for t in allowed},
        )
    )
    await db.commit()
    return RunRead.model_validate(run)


@router.get("/runs/{run_id}/memory-proposals")
async def get_memory_proposals(
    run_id: str,
    identity: ApplicationIdentity,
    db: DatabaseSessionDependency,
    response: Response,
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=50),
):
    """Return completed, non-applied suggestions only to their still-authorized caller."""
    from nexuspilot_api.features.memory.services.generation import (
        APP_GENERATE_MEMORY,
        MemoryProposal,
    )

    response.headers["Cache-Control"] = "no-store"
    resolved = await authorized_application_context(db, run_id)
    if not resolved or resolved[1].mapping_id != identity.mapping_id:
        raise HTTPException(404, "Application Run not found")
    if APP_GENERATE_MEMORY not in pinned_application_tools(*resolved):
        raise HTTPException(403, "Application capability not approved")
    rows = list(
        await db.scalars(
            select(LlmModelToolCall)
            .join(LlmModelAttempt, LlmModelAttempt.attempt_id == LlmModelToolCall.attempt_id)
            .where(
                LlmModelAttempt.run_id == run_id,
                LlmModelToolCall.tool_name == APP_GENERATE_MEMORY.name,
                LlmModelToolCall.tool_version == APP_GENERATE_MEMORY.version,
                LlmModelToolCall.status == "completed",
            )
            .order_by(LlmModelToolCall.started_at, LlmModelToolCall.tool_call_id)
            .offset(offset)
            .limit(limit + 1)
        )
    )
    return {
        "items": [MemoryProposal.model_validate(row.output_json["result"]) for row in rows[:limit]],
        "next_offset": offset + limit if len(rows) > limit else None,
    }


@router.post("/runs/{run_id}/cancel", response_model=RunRead)
async def cancel_application_run(
    run_id: str,
    db: DatabaseSessionDependency,
    service: AgentWorkflowExecutionServiceDependency,
):
    """Cancel the Run and its workflow so both App views persist the same terminal state.

    Cancel the Run first to prevent a concurrent start from creating new work.
    The shared workflow service finalizes nodes and emits its durable cancellation
    event; late model usage remains handled by the existing execution reconciler.
    """
    run = await cancel_run(db, run_id)
    workflow_id = await db.scalar(
        select(LlmAgentWorkflowExecution.workflow_execution_id).where(
            LlmAgentWorkflowExecution.run_id == run_id
        )
    )
    if workflow_id is not None:
        await service.cancel_workflow_execution(workflow_id)
        await db.refresh(run)
    return RunRead.model_validate(run)


async def require_hosted_management(
    request: Request,
    identity: ApplicationIdentity,
    db: DatabaseSessionDependency,
):
    """Keep pre-capability management compatible but never grant it through generation alone."""
    config = application_tool_configurations().get(identity.application_id)
    if identity.application_id not in HOSTED_MEMORY_ENTRIES:
        raise HTTPException(403, "No hosted memory entry")
    if not config:
        raise HTTPException(403, "Hosted memory not approved")
    if "capabilities" not in config.model_fields_set and not db.info.get("platform_key_id"):
        return  # Existing authenticated management clients, not a model tool grant.
    if "memory.hosted" not in config.capabilities:
        raise HTTPException(403, "Hosted memory not approved")
    run_id = request.path_params.get("run_id")
    if run_id:
        resolved = await authorized_application_context(db, run_id)
        if not resolved or resolved[1].mapping_id != identity.mapping_id:
            raise HTTPException(404, "Application Run not found")
        if not any(t.name in HOSTED_MEMORY_NAMES for t in pinned_application_tools(*resolved)):
            raise HTTPException(403, "Run does not allow hosted memory")


@router.post(
    "/runs/{run_id}/agent-workflows",
    response_model=AgentWorkflowResultRead,
    status_code=201,
    responses=WORKFLOW_CREATE_RESPONSES,
)
async def post_application_workflow(
    run_id: str,
    payload: ApplicationAgentWorkflowCreate,
    identity: ApplicationIdentity,
    db: DatabaseSessionDependency,
    response: Response,
    service: AgentWorkflowExecutionServiceDependency,
):
    """Apply legacy App limits only to omitted choices; replays keep their original selection."""
    from nexuspilot_api.features.agent_runtime.services.workflow_policy import (
        hash_workflow_request,
    )
    from nexuspilot_api.features.identity.services.application_usage import check_workflow_models

    options = payload.model_dump(exclude={"role_bindings"})
    if payload.role_bindings is not None:
        options["role_bindings"] = payload.role_bindings
    try:
        resolved = AgentWorkflowCreate.model_validate(options)
    except ValidationError as exc:
        raise HTTPException(422, "Invalid workflow options or role bindings") from exc

    if (
        payload.role_bindings is None
        and payload.model is None
        and not db.info.get("platform_key_id")
    ):
        saved = await db.scalar(
            select(LlmAgentWorkflowExecution).where(
                LlmAgentWorkflowExecution.run_id == run_id,
                LlmAgentWorkflowExecution.idempotency_key == payload.idempotency_key,
            )
        )
        if saved is None:
            defaults = await connection_for(db, identity.application_id)
            bindings = defaults.workflow_role_bindings
            reasoning = defaults.workflow_reasoning
            if bindings and all(isinstance(b, DefaultAgentBinding) for b in bindings.values()):
                # A controller-only budget must not remove a reviewer required by this request.
                bindings = {**resolved.role_bindings, **bindings}
        else:
            # New platform defaults use the logical request for idempotency; legacy
            # deployments pinned the physical pair before handing it to the workflow.
            if saved.request_hash == hash_workflow_request(resolved):
                return await post_agent_workflow(run_id, resolved, response, service)
            bindings = saved.role_bindings_json
            reasoning = saved.request_json.get("reasoning")
        if bindings is not None:
            options["role_bindings"] = bindings
            if payload.reasoning is None:
                options["reasoning"] = reasoning
            try:
                resolved = AgentWorkflowCreate.model_validate(options)
            except ValidationError as exc:
                raise HTTPException(422, "Invalid application workflow defaults") from exc
            if saved is not None and saved.request_hash != hash_workflow_request(resolved):
                # Storage contains physical targets, but platform-bound App submissions used
                # logical roles with the original limits. Restore only that alternative and
                # require the whole submitted request to match, without consulting today's pool.
                original_roles = {
                    role: DefaultAgentBinding(
                        model="default", **binding.model_dump(exclude={"provider", "model"})
                    )
                    for role, binding in resolved.role_bindings.items()
                }
                logical = resolved.model_copy(update={"role_bindings": original_roles})
                if saved.request_hash == hash_workflow_request(logical):
                    resolved = logical
            await check_workflow_models(db, run_id, resolved.model_dump(mode="json"))
    return await post_agent_workflow(run_id, resolved, response, service)


router.include_router(workflow_lifecycle_router)

router.include_router(memory_router, dependencies=[Depends(require_hosted_management)])
router.include_router(app_management_router, dependencies=[Depends(require_hosted_management)])
router.include_router(user_instructions_router)
router.include_router(memory_sharing_router, dependencies=[Depends(require_hosted_management)])

router.include_router(interaction_router)
