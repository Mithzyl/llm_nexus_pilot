"""Exercise App membership and credential operations through real, isolated ASGI routes."""

import importlib.util
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from test_authentication import login, provision_user
from test_platform_access import ADMIN, BASE, issue, register

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.main import app
from nexuspilot_api.models import AuthenticationAuditEvent
from nexuspilot_api.models.base import utc_now

MINE = "/api/v1/me/applications/finance"
INVENTORY = "/api/v1/me/application-keys"


@pytest.fixture(autouse=True)
def use_browser_auth(monkeypatch):
    """Keep login enabled and avoid depending on any operator's viewer list."""
    monkeypatch.setattr(get_settings(), "authentication_enabled", True)
    monkeypatch.setattr(get_settings(), "application_key_viewers", {})


@asynccontextmanager
async def sign_in(user):
    """Create a browser client with a genuine Cookie session independent of the operator."""
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    assert (await login(client, email=f"{user}@example.com")).status_code == 200
    client.headers.update(
        {"Origin": "http://test", "X-CSRF-Token": client.cookies["nexuspilot_csrf"]}
    )
    try:
        yield client
    finally:
        await client.aclose()


def key_request(**extra):
    """Use explicit least privilege and a fresh client submission ID, not a credential."""
    return {
        "name": "service",
        "environment": "production",
        "scopes": ["read"],
        "interfaces": ["standard"],
        "request_id": str(uuid4()),
        **extra,
    }


async def grant(client, user_id, role, *, version=0, internal=False):
    """Address one existing Nexus login ID without allowing any actor override."""
    return await client.put(
        (f"{BASE}/finance" if internal else MINE) + "/members",
        headers=ADMIN if internal else {},
        json={"user_id": user_id, "role": role, "expected_version": version},
    )


@pytest.fixture
async def owner(resource_client, test_database_session_factory):
    """Only the platform operator can assign a first owner to a provisioned application."""
    await register(resource_client)
    await register(resource_client, "other")
    await provision_user(test_database_session_factory, user_id="owner", email="owner@example.com")
    async with sign_in("owner") as client:
        assert (await client.get(INVENTORY)).json() == []
        assert (await grant(client, "owner", "owner")).status_code == 404
        assert (await grant(resource_client, "owner", "owner", internal=True)).status_code == 200
        yield client


async def test_application_owner_isolation_and_last_owner(
    owner, resource_client, test_database_session_factory
):
    """Reject cross-app writes, synthetic owners, stale edits and loss of the last active owner."""
    client = resource_client
    other = MINE.replace("finance", "other")
    assert (await owner.get(other + "/members")).status_code == 404
    assert (await owner.post(other + "/keys", json=key_request())).status_code == 404
    assert (await owner.put(f"{BASE}/finance/access", headers=ADMIN, json={})).status_code == 401
    assert (await grant(owner, "unknown", "owner")).status_code == 404
    from nexuspilot_api.features.identity.models.platform_access import ApplicationAccessPolicy

    async with test_database_session_factory() as db:
        service = (await db.get(ApplicationAccessPolicy, "finance")).service_user_id
    assert (await grant(owner, service, "owner")).status_code == 404
    member = (await owner.get(MINE + "/members")).json()[0]
    assert member["user_id"] == "owner" and member["role"] == "owner"
    assert (await grant(owner, "owner", "viewer", version=member["version"])).status_code == 409
    remove = {"user_id": "owner", "expected_version": member["version"]}
    assert (await owner.post(MINE + "/members/revoke", json=remove)).status_code == 409
    await provision_user(
        test_database_session_factory, user_id="successor", email="successor@example.com"
    )
    assert (await grant(owner, "successor", "owner")).status_code == 200
    assert (await grant(owner, "successor", "developer")).status_code == 409
    assert (await owner.post(MINE + "/members/revoke", json=remove)).status_code == 204
    assert (await owner.get(INVENTORY)).json() == []
    assert (await owner.post(MINE + "/keys", json=key_request())).status_code == 404
    async with sign_in("successor") as successor:
        assert (await successor.get(MINE + "/members")).json()[0]["user_id"] == "successor"
    assert (await client.get(f"{BASE}/finance/members", headers=ADMIN)).status_code == 200


async def test_role_changes_apply_without_new_login(
    owner, resource_client, test_database_session_factory, monkeypatch
):
    """A developer can manage only their own standard development keys; explicit removal wins."""
    await provision_user(test_database_session_factory, user_id="dev", email="dev@example.com")
    monkeypatch.setattr(get_settings(), "application_key_viewers", {"finance": ["dev"]})
    server = await issue(resource_client)
    owned = (await owner.post(MINE + "/keys", json=key_request(environment="development"))).json()
    async with sign_in("dev") as dev:
        assert (await dev.get(INVENTORY)).json()[0]["role"] == "viewer"
        assert (await dev.post(MINE + "/keys", json=key_request())).status_code == 403
        access = (await grant(owner, "dev", "developer")).json()
        assert (await dev.get(MINE + "/members")).status_code == 403
        assert (await grant(dev, "dev", "owner", version=access["version"])).status_code == 403
        assert (await dev.post(MINE + "/keys", json=key_request())).status_code == 403
        assert (
            await dev.post(
                MINE + "/keys",
                json=key_request(environment="development", interfaces=["ecosystem"]),
            )
        ).status_code == 403
        for key in [server, owned]:
            target = MINE + "/keys/" + key["key_id"]
            assert (await dev.delete(target)).status_code == 403
            assert (
                await dev.post(target + "/rotate", json={"request_id": str(uuid4())})
            ).status_code == 403
        created = await dev.post(MINE + "/keys", json=key_request(environment="development"))
        assert created.status_code == 201
        target = MINE + "/keys/" + created.json()["key_id"]
        rotated = await dev.post(target + "/rotate", json={"request_id": str(uuid4())})
        assert rotated.status_code == 201
        assert (await dev.delete(target)).status_code == 204
        current = (await grant(owner, "dev", "viewer", version=access["version"])).json()
        assert (await dev.delete(MINE + "/keys/" + rotated.json()["key_id"])).status_code == 403
        assert (
            await dev.post(MINE + "/keys", json=key_request(environment="development"))
        ).status_code == 403
        assert (
            await owner.post(
                MINE + "/members/revoke",
                json={"user_id": "dev", "expected_version": current["version"]},
            )
        ).status_code == 204
        assert (await dev.get(INVENTORY)).json() == []
        assert (await dev.post(MINE + "/keys", json=key_request())).status_code == 404
        assert (await owner.delete(MINE + "/keys/" + rotated.json()["key_id"])).status_code == 204


async def test_rotation_preserves_access_without_reissuing(
    owner, resource_client, test_database_session_factory
):
    """Use the non-generating catalog to check overlap, explicit retirement, masking and audit."""
    client = resource_client
    payload = key_request(expires_at=(utc_now() + timedelta(days=1)).isoformat())
    first = await owner.post(MINE + "/keys", json=payload)
    assert first.status_code == 201 and first.headers["cache-control"] == "no-store"
    old = first.json()
    assert (await owner.post(MINE + "/keys", json=payload)).status_code == 409
    target = MINE + "/keys/" + old["key_id"]
    other_key = await issue(client, "other")
    other_target = MINE + "/keys/" + other_key["key_id"]
    rotate = {"request_id": str(uuid4())}
    assert (await owner.delete(other_target)).status_code == 404
    assert (await owner.post(other_target + "/rotate", json=rotate)).status_code == 404
    assert (
        await owner.post(target + "/rotate", json={**rotate, "scopes": ["execute"]})
    ).status_code == 422
    response = await owner.post(target + "/rotate", json=rotate)
    assert response.status_code == 201 and response.headers["cache-control"] == "no-store"
    new = response.json()
    assert old["key"] != new["key"]
    assert new["rotated_from_key_id"] == old["key_id"]
    for field in ("scopes", "interfaces", "environment", "expires_at"):
        assert new[field] == old[field]
    for request in [rotate, {"request_id": str(uuid4())}]:
        assert (await owner.post(target + "/rotate", json=request)).status_code == 409
    visible = await owner.get(INVENTORY)
    assert len(visible.json()[0]["keys"]) == 2
    assert all(
        v not in visible.text for v in (old["key"], new["key"], "verifier", other_key["key_id"])
    )

    async def catalog(key):
        """Exercise real Bearer validation only; this route makes no model requests."""
        return (
            await client.get("/v1/models", headers={"Authorization": "Bearer " + key["key"]})
        ).status_code

    assert await catalog(old) == 200 and await catalog(new) == 200
    assert (await owner.delete(target)).status_code == 204
    assert (await owner.delete(target)).status_code == 204
    assert await catalog(old) == 401 and await catalog(new) == 200
    assert (await owner.post(target + "/rotate", json=rotate)).status_code == 409
    async with test_database_session_factory() as db:
        audit = list(
            await db.scalars(
                sa.select(AuthenticationAuditEvent).where(
                    AuthenticationAuditEvent.event_type.like("app_key_%")
                )
            )
        )
        assert {row.event_type for row in audit} >= {
            "app_key_issued",
            "app_key_rotated",
            "app_key_revoked",
        }
        assert not any(key["key"] in str(row.metadata_json) for row in audit for key in (new, old))


async def test_delegated_key_policy_and_origin(owner, resource_client):
    """Reject unapproved deep issuance, CSRF, mixed identities, secret echoes and disabled apps."""
    client = resource_client
    key_path = MINE + "/keys"
    sample = key_request()
    for override in [{"Origin": "http://wrong"}, {"X-CSRF-Token": ""}, {"X-CSRF-Token": "wrong"}]:
        assert (await owner.post(key_path, json=sample, headers=override)).status_code == 403
    for extra in [
        {"X-Application-Id": "finance"},
        {"X-External-User-Id": "spoof"},
        {"Authorization": "Bearer fake"},
    ]:
        assert (await owner.post(key_path, json=sample, headers=extra)).status_code == 400
    bad = await owner.post(key_path, json={**sample, "key": "never-echo-me"})
    assert bad.status_code == 422 and "never-echo-me" not in bad.text
    deep = key_request(interfaces=["ecosystem"])
    assert (await owner.post(key_path, json=deep)).status_code == 403
    await register(client, delegated_interfaces=["standard", "ecosystem"])
    issued = await owner.post(key_path, json=deep)
    assert issued.status_code == 201
    target = key_path + "/" + issued.json()["key_id"]
    await register(client, delegated_interfaces=["standard"])
    assert (
        await owner.post(target + "/rotate", json={"request_id": str(uuid4())})
    ).status_code == 403
    await register(client, is_enabled=False)
    assert (await owner.post(key_path, json=sample)).status_code == 403
    assert (await owner.delete(target)).status_code == 204


def test_member_migration_preserves_existing_keys():
    """Upgrade a populated 0053 schema without granting roles or modifying issued keys."""
    versions = Path(__file__).parents[1] / "migrations/versions"

    def load_revision(filename):
        """Load each offline migration against the same SQLite connection."""
        spec = importlib.util.spec_from_file_location("revision", versions / filename)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        return migration

    previous = load_revision("20261223_0053_platform_access.py")
    revision = load_revision("20261223_0054_application_members.py")
    assert revision.down_revision == previous.revision
    with sa.create_engine("sqlite:///:memory:").begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        for table, pk in (
            ("users", "user_id"),
            ("llm_runs", "run_id"),
            ("llm_attempts", "attempt_id"),
            ("applications", "application_id"),
        ):
            conn.exec_driver_sql(f"CREATE TABLE {table}({pk} VARCHAR(128) PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO users VALUES ('owner')")
        conn.exec_driver_sql("INSERT INTO applications VALUES ('finance')")
        with Operations.context(MigrationContext.configure(conn)):
            previous.upgrade()
            conn.exec_driver_sql(
                "INSERT INTO application_access_policies(application_id,service_user_id,"
                "models,legacy_enabled,public_ai_enabled,version) "
                "VALUES ('finance','owner','[]',1,1,1)"
            )
            conn.exec_driver_sql(
                "INSERT INTO application_api_keys(key_id,application_id,name,verifier,"
                "masked_key,interfaces,scopes,created_at) VALUES "
                " ('old','finance','legacy','example','masked','[]','[]',CURRENT_TIMESTAMP)"
            )
            revision.upgrade()
            assert conn.exec_driver_sql("SELECT count(*) FROM application_members").scalar() == 0
            assert conn.exec_driver_sql("SELECT key_id FROM application_api_keys").scalar() == "old"
            revision.downgrade()
            assert conn.exec_driver_sql("SELECT key_id FROM application_api_keys").scalar() == "old"
            revision.upgrade()
            conn.exec_driver_sql(
                "INSERT INTO application_members(application_id,user_id,role,version) "
                "VALUES ('finance','owner','owner',1)"
            )
            with pytest.raises(RuntimeError, match="before downgrade"):
                revision.downgrade()
