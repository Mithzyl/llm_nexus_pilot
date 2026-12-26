"""Verify internal pool administration using only isolated SQL and a local model registry."""

import importlib.util
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from conftest import FakeProvider
from nexuspilot_models.contracts import ProviderName
from nexuspilot_models.registry import ProviderRegistry
from test_platform_access import ADMIN

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.core.dependencies import get_provider_registry
from nexuspilot_api.main import app
from nexuspilot_api.models import AttemptStatus, LlmModelAttempt, LlmRun, User
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.services.default_model import model_directory, require_default

POOLS = "/api/v1/internal/model-pools"
DETAIL = f"{POOLS}/work"
CATALOG = "/api/v1/internal/model-catalog-versions"
POOL = {"pool_id": "work", "display_name": "工作台"}


@pytest.fixture
async def pool_models(resource_client, monkeypatch):
    """Register two local models and forbid even synthetic generation during management."""

    def unexpected_dispatch(*args, **kwargs):
        """Management must read local metadata without dispatching a model or probing it."""
        pytest.fail("Unexpected provider call")

    monkeypatch.setattr(FakeProvider, "generate", unexpected_dispatch)
    monkeypatch.setattr(FakeProvider, "stream", unexpected_dispatch)
    monkeypatch.setattr(get_settings(), "default_model", "openai/primary")
    registry = ProviderRegistry()
    registry.register(
        ProviderName.OPENAI, FakeProvider(), allowed_models=frozenset({"primary", "other"})
    )
    app.dependency_overrides[get_provider_registry] = lambda: registry
    members = []
    for name, priority in (("primary", 20), ("other", 10)):
        model = await resource_client.post(
            "/api/v1/internal/models",
            headers=ADMIN,
            json={"provider": "openai", "model_identifier": name, "display_name": name},
        )
        assert model.status_code == 200, model.text
        catalog = await resource_client.post(
            CATALOG,
            headers=ADMIN,
            json={
                "provider": "openai",
                "model": name,
                "catalog_version": "local",
                "source": "fixture",
                "context_window": 8192,
                "supports_streaming": True,
                "supports_tools": name == "primary",
                "tokenizer_name": "fixture",
                "tokenizer_version": "v1",
            },
        )
        assert catalog.status_code == 200, catalog.text
        members.append({"model_id": model.json()["model_id"], "priority": priority})
    return members


async def test_operator_only_and_no_credentials(resource_client):
    """Refuse untrusted and mixed identities; reject and redact provider secrets in inputs."""
    client = resource_client
    assert (await client.get(POOLS)).status_code == 401
    for header in (
        {"X-Application-Id": "x"},
        {"X-External-User-Id": "1"},
        {"Authorization": "Bearer np_test"},
        {"Cookie": "nexuspilot_session=fake"},
    ):
        assert (await client.post(POOLS, headers={**ADMIN, **header}, json=POOL)).status_code == 403
    rejected = await client.post(POOLS, headers=ADMIN, json={**POOL, "api_key": "not-a-real-key"})
    assert rejected.status_code == 422 and "not-a-real-key" not in rejected.text
    response = await client.get(POOLS, headers=ADMIN)
    assert response.status_code == 200 and response.json() == []
    assert response.headers["cache-control"] == "no-store"
    assert (await client.get(DETAIL, headers=ADMIN)).status_code == 404


async def test_pool_configuration_does_not_choose_a_model(
    resource_client, pool_models, test_database_session_factory
):
    """Replace membership atomically; neither priority nor enablement changes the default."""
    client = resource_client
    primary, other = pool_models
    config = {**POOL, "enabled": True, "members": [primary, {**other, "max_concurrency": 5}]}
    created = await client.post(POOLS, headers=ADMIN, json=config)
    assert created.status_code == 201, created.text
    pool = created.json()
    assert pool["version"] == 1
    assert [m["model_identifier"] for m in pool["members"]] == ["other", "primary"]
    assert pool["members"][0]["max_concurrency"] == 5
    assert (await client.post(POOLS, headers=ADMIN, json=config)).status_code == 409
    change = {"expected_version": 1, "members": [{**other, "priority": 1}]}
    updated = await client.patch(DETAIL, headers=ADMIN, json=change)
    assert updated.status_code == 200 and updated.json()["version"] == 2
    stale = await client.patch(
        DETAIL, headers=ADMIN, json={"expected_version": 1, "enabled": False}
    )
    assert stale.status_code == 409
    read = (await client.get(DETAIL, headers=ADMIN)).json()
    assert read["enabled"] and [(m["model_id"], m["priority"]) for m in read["members"]] == [
        (other["model_id"], 1)
    ]
    async with test_database_session_factory() as db:
        directory = await model_directory(db, app.dependency_overrides[get_provider_registry]())
        assert require_default(directory).model_id == primary["model_id"]
        assert await db.scalar(sa.select(LlmModelAttempt)) is None
    disabled = await client.patch(
        DETAIL, headers=ADMIN, json={"expected_version": 2, "enabled": False}
    )
    assert disabled.status_code == 200 and disabled.json()["members"][0]["enabled"]
    summary = (await client.get(POOLS, headers=ADMIN)).json()[0]
    assert summary["version"] == 3 and not summary["enabled"] and summary["member_count"] == 1


async def test_pool_rejects_invalid_edits_without_losing_members(resource_client, pool_models):
    """Validate the complete proposed configuration before changing any stored row."""
    client = resource_client
    primary, other = pool_models
    draft = await client.post(POOLS, headers=ADMIN, json={**POOL, "members": [primary]})
    assert draft.status_code == 201 and not draft.json()["enabled"]
    for invalid in (
        {},
        {"members": None},
        {"members": [primary, primary]},
        {"members": [other, {**primary, "model_id": "unregistered"}]},
        {"members": [{**primary, "priority": -1}]},
        {"members": [{**primary, "max_concurrency": 0}]},
        {"members": [{**primary, "enabled": "true"}]},
        {"requirements": {"supports_invented": True}},
        {"enabled": True, "members": [{**primary, "enabled": False}]},
    ):
        response = await client.patch(
            DETAIL, headers=ADMIN, json={"expected_version": 1, **invalid}
        )
        assert response.status_code == 422, response.text
    assert (await client.get(DETAIL, headers=ADMIN)).json() == draft.json()


async def test_unconfigured_provider_allows_suspension_but_not_reactivation(
    resource_client, pool_models
):
    """Losing a local provider must not lock operators out or imply observed model failures."""
    client = resource_client
    primary, other = pool_models
    created = await client.post(
        POOLS, headers=ADMIN, json={**POOL, "enabled": True, "members": pool_models}
    )
    assert created.status_code == 201
    app.dependency_overrides[get_provider_registry] = ProviderRegistry
    current = (await client.get(DETAIL, headers=ADMIN)).json()
    assert current["version"] == 1
    assert all(m["blocked_reasons"] == ["provider_unavailable"] for m in current["members"])
    assert all(m["health"]["status"] == "unknown" for m in current["members"])
    change = {"expected_version": 1, "members": [primary, {**other, "enabled": False}]}
    stopped = await client.patch(DETAIL, headers=ADMIN, json=change)
    assert stopped.status_code == 200 and stopped.json()["enabled_member_count"] == 1
    rejected = await client.patch(
        DETAIL, headers=ADMIN, json={"expected_version": 2, "members": pool_models}
    )
    assert rejected.status_code == 422 and "provider_unavailable" in rejected.text
    disabled = await client.patch(
        DETAIL, headers=ADMIN, json={"expected_version": 2, "enabled": False}
    )
    assert disabled.status_code == 200 and not disabled.json()["enabled"]


async def test_pool_constraints_recheck_catalog_without_changing_configuration(
    resource_client, pool_models
):
    """A member cannot weaken pool requirements; a changed catalog must not impede suspension."""
    client = resource_client
    primary, other = pool_models
    strict = {**other, "requirements": {"min_context_window": 16384, "requires_vision": True}}
    payload = {
        **POOL,
        "requirements": {"requires_streaming": True, "requires_tools": True},
        "members": [primary, strict],
    }
    draft = await client.post(POOLS, headers=ADMIN, json=payload)
    assert draft.status_code == 201, draft.text
    assert set(draft.json()["members"][0]["blocked_reasons"]) == {
        "tools_unsupported",
        "vision_unsupported",
        "context_window_too_small",
    }
    enable = {"expected_version": 1, "enabled": True}
    blocked = await client.patch(DETAIL, headers=ADMIN, json=enable)
    assert blocked.status_code == 422 and "tools_unsupported" in blocked.text
    members = [primary, {**strict, "enabled": False}]
    enabled = await client.patch(DETAIL, headers=ADMIN, json={**enable, "members": members})
    assert enabled.status_code == 200 and enabled.json()["version"] == 2
    catalog_id = enabled.json()["members"][1]["catalog_version_id"]
    changed = await client.patch(
        f"{CATALOG}/{catalog_id}/status", headers=ADMIN, json={"status": "disabled"}
    )
    assert changed.status_code == 200
    detail = (await client.get(DETAIL, headers=ADMIN)).json()
    assert detail["version"] == 2 and detail["enabled"]
    assert "capability_unknown" in detail["members"][1]["blocked_reasons"]
    stopped = await client.patch(
        DETAIL, headers=ADMIN, json={"expected_version": 2, "enabled": False}
    )
    assert stopped.status_code == 200
    assert (
        await client.patch(DETAIL, headers=ADMIN, json={**enable, "expected_version": 3})
    ).status_code == 422


async def test_pool_passive_health_is_recent_sanitized_and_separate_from_enablement(
    resource_client, pool_models, test_database_session_factory
):
    """Use only recent matching provider evidence, ignoring business errors and cancellations."""
    client = resource_client
    created = await client.post(POOLS, headers=ADMIN, json={**POOL, "members": pool_models})
    assert created.status_code == 201
    assert all(m["health"]["status"] == "unknown" for m in created.json()["members"])
    now = utc_now()
    async with test_database_session_factory() as db:
        db.add(User(user_id="tester", display_name="Fixture"))
        await db.flush()
        db.add(LlmRun(run_id="private-run", user_id="tester", user_request="private request"))
        await db.flush()
        for provider, name, seconds, status, error in (
            ("openai", "primary", 901, AttemptStatus.COMPLETED, None),
            ("openai", "primary", 8, AttemptStatus.COMPLETED, None),
            ("openai", "primary", 7, AttemptStatus.FAILED, "rate_limited"),
            ("openai", "primary", 6, AttemptStatus.CANCELLED, "cancelled"),
            ("openai", "primary", 5, AttemptStatus.FAILED, "invalid_request"),
            ("openai", "primary", 4, AttemptStatus.OUTCOME_UNKNOWN, "provider_outcome_unknown"),
            ("other-provider", "primary", 3, AttemptStatus.COMPLETED, None),
            ("openai", "other", 901, AttemptStatus.TIMED_OUT, "timeout"),
        ):
            db.add(
                LlmModelAttempt(
                    run_id="private-run",
                    provider=provider,
                    model=name,
                    status=status,
                    completed_at=now - timedelta(seconds=seconds),
                    error_code=error,
                    error_message="secret error",
                )
            )
        await db.commit()
        result = await client.get(DETAIL, headers=ADMIN)
        assert "private-run" not in result.text and "secret error" not in result.text
        other, primary = result.json()["members"]
        assert other["health"]["status"] == "unknown"
        assert primary["health"]["status"] == "degraded"
        assert primary["health"]["reason"] == "rate_limited"
        assert primary["health"]["observed_at"] and primary["blocked_reasons"] == []
        db.add(
            LlmModelAttempt(
                run_id="private-run",
                provider="openai",
                model="primary",
                status=AttemptStatus.COMPLETED,
                completed_at=now,
            )
        )
        await db.commit()
    current = (await client.get(DETAIL, headers=ADMIN)).json()
    assert current["version"] == 1 and not current["enabled"]
    health = current["members"][1]["health"]
    assert health["status"] == "healthy" and health["reason"] is None


def test_pool_migration_preserves_existing_directory_and_guards_downgrade():
    """Apply the deployment migration only to an isolated SQLite directory with existing data."""
    path = Path(__file__).parents[1] / "migrations" / "versions" / "20261226_0055_model_pools.py"
    spec = importlib.util.spec_from_file_location("pool_schema", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "20261223_0054"
    with sa.create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        conn.exec_driver_sql("CREATE TABLE llm_models (model_id VARCHAR(36) PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO llm_models VALUES ('existing')")
        conn.exec_driver_sql(
            "CREATE TABLE llm_attempts "
            "(provider VARCHAR(64), model VARCHAR(128), completed_at DATETIME)"
        )
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            assert conn.exec_driver_sql("SELECT * FROM llm_model_pools").first() is None
            migration.downgrade()
            migration.upgrade()
            conn.exec_driver_sql(
                "INSERT INTO llm_model_pools "
                "(pool_id,display_name,enabled,version,requirements_json)"
                " VALUES ('work','Work',0,1,'{}')"
            )
            with pytest.raises(sa.exc.IntegrityError):
                conn.exec_driver_sql(
                    "INSERT INTO llm_model_pool_members "
                    "(pool_id,model_id,priority,enabled,requirements_json) "
                    "VALUES ('work','bad',1,1,'{}')"
                )
            with pytest.raises(RuntimeError, match="pool"):
                migration.downgrade()
        assert conn.exec_driver_sql("SELECT model_id FROM llm_models").scalar_one() == "existing"
