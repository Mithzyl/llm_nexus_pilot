"""Internal management only; a pool is neither a public model nor an App grant."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from nexuspilot_api.core.dependencies import ProviderRegistryDependency
from nexuspilot_api.features.identity.dependencies import require_operator
from nexuspilot_api.routers.common import DatabaseSessionDependency
from nexuspilot_api.schemas.model_pools import (
    ModelPoolCreate,
    ModelPoolRead,
    ModelPoolSummary,
    ModelPoolUpdate,
    PoolId,
)
from nexuspilot_api.services.model_pool_service import (
    create_model_pool,
    list_model_pools,
    read_model_pool,
    update_model_pool,
)

router = APIRouter(
    prefix="/internal/model-pools",
    tags=["internal-model-pools"],
    dependencies=[Depends(require_operator)],
)


@router.get("")
async def get_pools(
    db: DatabaseSessionDependency,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ModelPoolSummary]:
    """List pool configurations in stable ID order, without probing providers."""
    return await list_model_pools(db, limit, offset)


@router.post("", status_code=201)
async def post_pool(
    payload: ModelPoolCreate, db: DatabaseSessionDependency, registry: ProviderRegistryDependency
) -> ModelPoolRead:
    """Register one pool using only existing platform model IDs."""
    return await create_model_pool(db, registry, payload)


@router.get("/{pool_id}")
async def get_pool(
    pool_id: PoolId, db: DatabaseSessionDependency, registry: ProviderRegistryDependency
) -> ModelPoolRead:
    """Show current blockers and passive provider signals alongside configured members."""
    return await read_model_pool(db, registry, pool_id)


@router.patch("/{pool_id}")
async def patch_pool(
    pool_id: PoolId,
    payload: ModelPoolUpdate,
    db: DatabaseSessionDependency,
    registry: ProviderRegistryDependency,
) -> ModelPoolRead:
    """Update one expected revision; a supplied member list replaces all prior memberships."""
    return await update_model_pool(db, registry, pool_id, payload)
