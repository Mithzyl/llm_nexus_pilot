"""Authenticated Run-bound personal and Nexus project memory management endpoints."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response

from nexuspilot_api.features.memory.schemas.product_memory import MemoryCommand
from nexuspilot_api.features.memory.services.product_memory import (
    MemoryFailure,
    MemoryService,
    memory_for_run,
)
from nexuspilot_api.routers.common import DatabaseSessionDependency, ObjectStorageDependency

router = APIRouter(tags=["product-memory"])
management_router = APIRouter(tags=["product-memory-management"])
app_management_router = APIRouter(tags=["application-memory-management"])


async def application_management_service(db, storage):
    """Resolve owner and entry exclusively from the authenticated application mapping."""
    owner, entry = db.info.get("authorized_user_id"), db.info.get("memory_api_entry")
    if not owner or entry not in {"personal_assistant", "retail"}:
        raise HTTPException(403, "Application memory requires an authenticated application")
    service = MemoryService(db, storage, owner, entry)
    await service.authorize()
    return service


@app_management_router.get("/me/user-memories")
async def get_application_memories(
    db: DatabaseSessionDependency,
    storage: ObjectStorageDependency,
    offset: int = Query(0, ge=0, le=10000),
    limit: int = Query(20, ge=1, le=50),
    history_entry_id: str | None = Query(None, min_length=36, max_length=36),
):
    """Read owned current memory or encrypted version history without provisioning a Run."""
    try:
        service = await application_management_service(db, storage)
        if history_entry_id:
            return await service.history(history_entry_id, offset=offset, limit=limit)
        return await service.query(offset=offset, limit=limit)
    except MemoryFailure as error:
        raise memory_http_error(error) from None


@app_management_router.get("/me/memory-settings")
async def get_application_memory_settings(
    db: DatabaseSessionDependency, storage: ObjectStorageDependency
):
    """Read only the authenticated App entry's setting, independently of Nexus settings."""
    try:
        return await (await application_management_service(db, storage)).settings()
    except MemoryFailure as error:
        raise memory_http_error(error) from None


@app_management_router.post("/me/user-memories")
async def post_application_memory(
    payload: MemoryCommand,
    db: DatabaseSessionDependency,
    storage: ObjectStorageDependency,
):
    """Apply App decisions as JSON-safe fields, rejecting project scope and global disclosure."""
    try:
        if payload.scope != "personal":
            raise MemoryFailure("memory_project_required")
        service = await application_management_service(db, storage)
        return await service.mutate(
            payload.model_dump(mode="json", exclude_none=True, exclude={"scope"})
        )
    except MemoryFailure as error:
        raise memory_http_error(error) from None


async def management_service(db, storage, project_id=None, entry="native"):
    """Resolve a browser user's own or explicitly linked entry without moving encrypted objects."""
    owner = db.info.get("authorized_user_id")
    if not owner or db.info.get("memory_api_entry") != "native":
        raise HTTPException(403, "Memory management requires the current native identity")
    service = MemoryService(db, storage, owner, "native", project_id)
    await service.authorize()
    if entry != "native":
        if project_id:
            raise MemoryFailure("memory_project_not_allowed")
        from nexuspilot_api.features.memory.services.sharing import resolve_share_target

        target, _, link_id = await resolve_share_target(service, entry, lock=True)
        service = MemoryService(db, storage, target, entry)
        from nexuspilot_api.features.identity.models.account_linking import EcosystemAccountLink

        link = await db.get(EcosystemAccountLink, link_id) if link_id else None
        service.native_management_grant = {
            "owner": owner,
            "link_id": link_id,
            "link_version": link.version if link else None,
        }
        await service.authorize()
    return service


@management_router.get("/runs/{run_id}/memory-changes")
async def get_native_memory_changes(
    run_id: str,
    db: DatabaseSessionDependency,
    storage: ObjectStorageDependency,
    response: Response,
):
    """Expose durable workspace receipts only to the signed-in owner, never through App routes."""
    from nexuspilot_api.features.memory.services.memory_receipts import native_memory_changes

    response.headers["Cache-Control"] = "no-store"
    if not db.info.get("memory_tools_allowed"):
        raise HTTPException(403, "Memory receipts require the workspace user")
    try:
        return await native_memory_changes(db, storage, run_id)
    except MemoryFailure as error:
        raise memory_http_error(error) from None


@management_router.get("/me/memory-settings")
@management_router.get("/projects/{project_id}/memory-settings")
async def get_management_settings(
    request: Request,
    db: DatabaseSessionDependency,
    storage: ObjectStorageDependency,
    project_id: str | None = None,
    entry: Literal["native", "personal_assistant", "retail"] = "native",
):
    """Return owner or owned-project settings independently of a conversation."""
    try:
        validate_management_target(request, project_id)
        return await (await management_service(db, storage, project_id, entry)).settings()
    except MemoryFailure as error:
        raise memory_http_error(error) from None


@management_router.get("/me/user-memories")
@management_router.get("/projects/{project_id}/user-memories")
async def get_management_memories(
    request: Request,
    db: DatabaseSessionDependency,
    storage: ObjectStorageDependency,
    project_id: str | None = None,
    offset: int = Query(0, ge=0, le=10000),
    limit: int = Query(20, ge=1, le=50),
    entry: Literal["native", "personal_assistant", "retail"] = "native",
    history_entry_id: str | None = Query(None, min_length=36, max_length=36),
):
    """Page through explicit user management results even when automatic memory is disabled."""
    try:
        validate_management_target(request, project_id)
        service = await management_service(db, storage, project_id, entry)
        if history_entry_id:
            return await service.history(history_entry_id, offset=offset, limit=limit)
        return await service.query(offset=offset, limit=limit)
    except MemoryFailure as error:
        raise memory_http_error(error) from None


@management_router.post("/me/user-memories")
@management_router.post("/projects/{project_id}/user-memories")
async def post_management_memory(
    request: Request,
    payload: MemoryCommand,
    db: DatabaseSessionDependency,
    storage: ObjectStorageDependency,
    project_id: str | None = None,
    entry: Literal["native", "personal_assistant", "retail"] = "native",
):
    """Persist JSON-safe date/time fields; disclosure still requires an explicitly selected Run."""
    try:
        validate_management_target(request, project_id)
        if payload.scope != ("project" if project_id else "personal"):
            raise MemoryFailure("memory_project_required")
        service = await management_service(db, storage, project_id, entry)
        return await service.mutate(
            payload.model_dump(mode="json", exclude_none=True, exclude={"scope"})
        )
    except MemoryFailure as error:
        raise memory_http_error(error) from None


def validate_management_target(request, project_id):
    """Only a project path may select a project; the personal path cannot change scope via query."""
    if project_id != request.path_params.get("project_id"):
        raise HTTPException(422, "Project memory must use the project management path")


async def request_memory_service(db, storage, run_id, scope):
    """Reject use of a different entry's Run even when an owner could otherwise match."""
    service = await memory_for_run(db, storage, run_id, scope)
    if service.entry != db.info.get("memory_api_entry", "native"):
        raise MemoryFailure("memory_not_allowed")
    return service


def memory_http_error(error):
    """Map safe service codes without exposing content or private storage configuration."""
    code = str(error)
    status = 409
    if code in {"memory_not_allowed", "memory_project_not_allowed", "memory_not_found"}:
        status = 404
    elif code in {
        "memory_key_unavailable",
        "memory_storage_unavailable",
        "memory_content_unavailable",
    }:
        status = 503
    return HTTPException(status, {"code": code})


@router.get("/runs/{run_id}/memory-settings")
async def get_settings(
    run_id: str,
    db: DatabaseSessionDependency,
    storage: ObjectStorageDependency,
    scope: Literal["personal", "project"] = "personal",
):
    """Return this entry's effective setting without creating database records."""
    try:
        return await (await request_memory_service(db, storage, run_id, scope)).settings()
    except MemoryFailure as error:
        raise memory_http_error(error) from None


@router.get("/runs/{run_id}/user-memories")
async def get_memories(
    run_id: str,
    db: DatabaseSessionDependency,
    storage: ObjectStorageDependency,
    scope: Literal["personal", "project"] = "personal",
    offset: int = Query(0, ge=0, le=10000),
    limit: int = Query(20, ge=1, le=50),
):
    """Allow explicit user management even while automatic memory use is disabled."""
    try:
        return await (await request_memory_service(db, storage, run_id, scope)).query(
            offset=offset,
            limit=limit,
        )
    except MemoryFailure as error:
        raise memory_http_error(error) from None


@router.post("/runs/{run_id}/user-memories")
async def post_memory(
    run_id: str,
    payload: MemoryCommand,
    db: DatabaseSessionDependency,
    storage: ObjectStorageDependency,
):
    """Execute an explicit user action with JSON-safe fields; models cannot call this controller."""
    try:
        service = await request_memory_service(db, storage, run_id, payload.scope)
        return await service.mutate(
            payload.model_dump(mode="json", exclude_none=True, exclude={"scope"})
        )
    except MemoryFailure as error:
        raise memory_http_error(error) from None
