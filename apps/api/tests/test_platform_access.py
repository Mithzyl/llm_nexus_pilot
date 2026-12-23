"""Exercise the real ASGI authentication boundaries against isolated SQLite only."""

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from pydantic import SecretStr

from nexuspilot_api.core.config import get_settings

ADMIN = {"X-Internal-API-Key": "test-internal-key-long-enough"}
BASE = "/api/v1/internal/applications"
RUNS = "/api/v1/app/runs"


@pytest.fixture(autouse=True)
def isolated_app_policy(monkeypatch):
    """Do not depend on the operator's private App configuration or a worker process."""
    monkeypatch.setattr(get_settings(), "app_tools_json", SecretStr("{}"))
    monkeypatch.setattr(get_settings(), "workflow_execution_backend", "inline")


async def register(client, name="finance", **changes):
    """Use the restricted management API to onboard a service without a callback."""
    response = await client.put(
        f"{BASE}/{name}/access",
        headers=ADMIN,
        json={
            "models": ["openai/test-model"],
            **changes,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["application_id"] == name
    return response.json()


async def issue(client, name="finance", **changes):
    """Issue an App Key once and return it only to the synthetic service client."""
    response = await client.post(
        f"{BASE}/{name}/keys",
        headers=ADMIN,
        json={
            "name": "server",
            **changes,
        },
    )
    assert response.status_code == 201, response.status_code
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def service_headers(issued, name="finance", subject="account-001"):
    """Simulate a server already having authenticated its own external user."""
    return {
        "Authorization": "Bearer " + issued["key"],
        "X-Application-Id": name,
        "X-External-User-Id": subject,
    }


async def test_managed_key_ownership_and_rotation(resource_client):
    """Only internal operators provision keys; rotation preserves owner, revocation bans reuse."""
    client = resource_client
    assert (await client.post(f"{BASE}/finance/keys", json={"name": "server"})).status_code == 401
    await register(client)
    key = await issue(client)
    other = await issue(client)
    malformed = await client.post(
        f"{BASE}/finance/keys", headers=ADMIN, json={"name": "forbidden", "inbound_key": key["key"]}
    )
    assert malformed.status_code == 422 and key["key"] not in malformed.text
    headers = service_headers(key)
    listed = await client.get(f"{BASE}/finance/keys", headers=ADMIN)
    assert (
        listed.status_code == 200
        and key["key"] not in listed.text
        and "verifier" not in listed.text
    )
    assert (
        await client.post(
            f"{BASE}/finance/keys", headers={**headers, **ADMIN}, json={"name": "forbidden"}
        )
    ).status_code == 403

    async def start(h):
        """Submit as an external application without using a browser session."""
        return await client.post(RUNS, headers=h, json={"user_request": "hello"})

    first = await start(headers)
    assert first.status_code == 201, first.text
    assert (await start(service_headers(key, "other"))).status_code == 401
    assert (
        await start(service_headers(await issue(client, interfaces=["standard"])))
    ).status_code == 403
    assert (await start(service_headers(await issue(client, scopes=["read"])))).status_code == 403
    assert (
        await client.delete(f"{BASE}/finance/keys/{key['key_id']}", headers=ADMIN)
    ).status_code == 204
    assert (await start(headers)).status_code == 401
    assert (await start(service_headers(other))).json()["user_id"] == first.json()["user_id"]
    await register(client, is_enabled=False)
    assert (await start(service_headers(other))).status_code == 403


async def test_expiration_and_secondary_credentials(resource_client, monkeypatch):
    """Only Nexus-issued unexpired App credentials can assert an application user."""
    from datetime import timedelta

    from nexuspilot_api.features.identity.services import application_keys

    await register(resource_client)
    expires = application_keys.utc_now() + timedelta(minutes=1)
    issued = await issue(resource_client, expires_at=expires.isoformat())
    headers = service_headers(issued)
    monkeypatch.setattr(application_keys, "utc_now", lambda: expires + timedelta(seconds=1))
    for invalid in [headers, {**headers, "Authorization": "Bearer secondary-client-fixture"}]:
        response = await resource_client.post(RUNS, headers=invalid, json={"user_request": "hello"})
        assert response.status_code == 401 and invalid["Authorization"] not in response.text


async def test_application_key_metadata_is_explicitly_delegated(
    resource_client, test_database_session_factory, monkeypatch
):
    """Limit the browser view to explicitly named users; delegated access never grants writes."""
    from test_authentication import login, provision_user

    client = resource_client
    settings = get_settings()
    monkeypatch.setattr(settings, "authentication_enabled", True)
    await register(client, token_limit=8000)
    await register(client, "another")
    key = await issue(client)
    other = await issue(client, "another")
    await provision_user(test_database_session_factory)
    assert (await login(client)).status_code == 200
    path = "/api/v1/me/application-keys"
    ungranted = await client.get(path)
    assert ungranted.status_code == 200 and ungranted.json() == []
    monkeypatch.setattr(
        settings,
        "application_key_viewers",
        {
            "finance": ["authenticated-user"],
            "another": ["other-user"],
        },
    )
    view = await client.get(path + "?application_id=another&user_id=other-user")
    assert view.status_code == 200 and view.headers["cache-control"] == "no-store"
    (visible,) = view.json()
    assert visible["application_id"] == "finance" and visible["token_limit"] == 8000
    assert visible["usage"]["attempts"] == 0
    assert visible["keys"][0]["masked_key"] == key["masked_key"]
    for private in (key["key"], other["key_id"], "verifier", "service_user_id", "other-user"):
        assert private not in view.text
    assert (await client.post(path, json={})).status_code == 405
    assert (await client.get(f"{BASE}/finance/keys", headers=ADMIN)).status_code == 403
    monkeypatch.setattr(settings, "application_key_viewers", {})
    assert (await client.get(path)).json() == []
    client.cookies.clear()
    assert (await client.get(path, headers=service_headers(key))).status_code == 400


async def test_app_rate_and_model_scope(resource_client):
    """Keys share the same rate limit; reject disallowed role models before starting work."""
    from test_general_agent import general_payload

    client = resource_client
    await register(client, requests_per_minute=1, models=["openai/allowed"])
    headers = service_headers(await issue(client))
    run = await client.post(RUNS, headers=headers, json={"user_request": "hello"})
    assert run.status_code == 201
    second = await client.post(
        RUNS, headers=service_headers(await issue(client)), json={"user_request": "new"}
    )
    assert second.status_code == 429
    # A later grant may help a new Run, not the one submitted before the policy changed.
    await register(client, models=["openai/allowed", "openai/test-model"])
    blocked = await client.post(
        f"{RUNS}/{run.json()['run_id']}/agent-workflows", headers=headers, json=general_payload()
    )
    assert blocked.status_code == 403
    eligible = await client.post(RUNS, headers=headers, json={"user_request": "eligible"})
    assert eligible.status_code == 201
    await register(client, models=["openai/allowed"])
    revoked = await client.post(
        f"{RUNS}/{eligible.json()['run_id']}/agent-workflows",
        headers=headers,
        json=general_payload(),
    )
    assert revoked.status_code == 403


def test_platform_access_migration():
    """Keep legacy owners, test actual references and refuse rollback with live attribution."""
    path = Path(__file__).parents[1] / "migrations/versions/20261223_0053_platform_access.py"
    spec = importlib.util.spec_from_file_location("platform_access", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with sa.create_engine("sqlite:///:memory:").begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        conn.exec_driver_sql("CREATE TABLE users(user_id VARCHAR(128) PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE llm_runs(run_id VARCHAR(36) PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE llm_attempts(attempt_id VARCHAR(36) PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE applications(application_id VARCHAR(64) PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO applications VALUES ('existing')")
        conn.exec_driver_sql("INSERT INTO users VALUES ('service-owner')")
        conn.exec_driver_sql("INSERT INTO llm_runs VALUES ('existing-run')")
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            tables = {
                "application_access_policies",
                "application_api_keys",
                "run_api_access",
                "application_token_reservations",
            }
            assert tables <= set(sa.inspect(conn).get_table_names())
            with conn.begin_nested() as trial:
                conn.exec_driver_sql(
                    "INSERT INTO run_api_access(run_id,owner_id,application_id,interface,"
                    "tool_versions,created_at) VALUES ('existing-run','service-owner',"
                    "'existing','standard','{}',CURRENT_TIMESTAMP)"
                )
                with pytest.raises(RuntimeError, match="before downgrade"):
                    migration.downgrade()
                assert tables <= set(sa.inspect(conn).get_table_names())
                trial.rollback()
            migration.downgrade()
            assert not tables.intersection(sa.inspect(conn).get_table_names())
        assert conn.exec_driver_sql("SELECT * FROM applications").scalar() == "existing"
