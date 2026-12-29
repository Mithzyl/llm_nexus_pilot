"""Platform operations are browser-only, passive and independent of App ownership."""

from datetime import datetime

from sqlalchemy import select, update
from test_authentication import LOGIN_ORIGIN, login, provision_user
from test_model_pool_routing import default_key, pool  # noqa: F401
from test_platform_access import isolated_app_policy  # noqa: F401
from test_standard_ai import CHAT, TEXT, bearer

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.models import AuthenticationAuditEvent, LlmModelAttempt

BASE = "/api/v1/me/operations"


async def test_operations_permissions_and_pool_revision(
    resource_client,
    pool,  # noqa: F811
    test_database_session_factory,
    monkeypatch,
):
    """Deny non-operators and mixed credentials; validate CSRF and reject losing edits."""
    client = resource_client
    settings = get_settings()
    monkeypatch.setattr(settings, "authentication_enabled", True)
    await provision_user(test_database_session_factory)
    assert (await login(client)).status_code == 200
    assert (await client.get(BASE + "/overview")).status_code == 403
    monkeypatch.setattr(settings, "operations_user_ids", ["authenticated-user"])
    assert (await client.get(BASE + "/access")).json() == {"allowed": True}
    assert (
        await client.get(BASE + "/overview", headers={"X-External-User-Id": "x"})
    ).status_code == 403
    detail = BASE + "/pools/work"
    config = (await client.get(detail)).json()
    item = config["members"][0]
    payload = {
        "expected_version": config["version"],
        "model_id": item["model_id"],
        "priority": 5,
        "max_concurrency": 3,
        "enabled": True,
    }
    headers = {"Origin": LOGIN_ORIGIN, "X-CSRF-Token": client.cookies["nexuspilot_csrf"]}
    assert (await client.patch(detail, json=payload)).status_code == 403
    assert (
        await client.patch(detail, headers=headers, json={**payload, "owner": "other"})
    ).status_code == 422
    saved = await client.patch(detail, headers=headers, json=payload)
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == config["version"] + 1
    assert (await client.patch(detail, headers=headers, json=payload)).status_code == 409
    async with test_database_session_factory() as db:
        query = select(AuthenticationAuditEvent).where(
            AuthenticationAuditEvent.event_type == "pool_member_updated"
        )
        audit = (await db.scalars(query)).one()
        assert audit.user_id == "authenticated-user"
        assert audit.metadata_json["pool_id"] == "work"
    monkeypatch.setattr(settings, "operations_user_ids", [])
    assert (await client.get(detail)).status_code == 403
    assert not pool.calls


async def test_operations_can_explain_standard_route_without_private_content(
    resource_client,
    pool,  # noqa: F811
    test_database_session_factory,
    monkeypatch,
):
    """Show failover in causal order even with reversed UUIDs and MySQL second precision."""
    client = resource_client
    key = await default_key(client)
    ids = iter(("f" * 36, "a" * 36))
    monkeypatch.setattr("nexuspilot_api.services.model_response_service.new_id", lambda: next(ids))
    pool.fault = 429
    private = "Private query marker"
    response = await client.post(
        CHAT,
        headers=bearer(key),
        json={
            **TEXT,
            "messages": [{"role": "user", "content": private}],
        },
    )
    assert response.status_code == 200
    monkeypatch.setattr(get_settings(), "authentication_enabled", True)
    monkeypatch.setattr(get_settings(), "operations_user_ids", ["authenticated-user"])
    assert (await client.get(BASE + "/runs", headers=bearer(key))).status_code == 401
    await provision_user(test_database_session_factory)
    assert (await login(client)).status_code == 200
    data = (await client.get(BASE + "/runs?source=standard&status=completed")).json()
    (row,) = data["items"]
    assert row["attempt_count"] == 2 and row["application_id"] == "finance"
    async with test_database_session_factory() as db:
        await db.execute(
            update(LlmModelAttempt)
            .where(LlmModelAttempt.run_id == row["run_id"])
            .values(started_at=datetime(2026, 12, 29), completed_at=datetime(2026, 12, 29))
        )
        await db.commit()
    details = await client.get(BASE + "/runs/" + row["run_id"])
    assert [a["model"] for a in details.json()["attempts"]] == ["primary", "backup"]
    assert [d["selected"] for d in details.json()["decisions"]] == [
        "openai/primary",
        "openai/backup",
    ]
    assert details.headers["cache-control"] == "no-store"
    assert not any(
        s in details.text for s in (private, key["key"], "raw_request", "private upstream")
    )
    assert not (await client.get(BASE + "/runs?source=app")).json()["items"]
    assert pool.calls == ["primary", "backup"]


async def test_app_owner_has_no_platform_rights_and_app_origin_is_preserved(
    resource_client, test_database_session_factory, monkeypatch
):
    """Separate mapped App activity and App ownership from platform-wide diagnostic access."""
    from test_application_members import grant
    from test_platform_access import RUNS, issue, register, service_headers

    client = resource_client
    settings = get_settings()
    monkeypatch.setattr(settings, "authentication_enabled", True)
    monkeypatch.setattr(settings, "operations_user_ids", [])
    await register(client)
    await provision_user(test_database_session_factory)
    assert (await grant(client, "authenticated-user", "owner", internal=True)).status_code == 200
    headers = service_headers(await issue(client), subject="private-subject")
    created = await client.post(RUNS, headers=headers, json={"user_request": "private-question"})
    assert created.status_code == 201
    run_id = created.json()["run_id"]
    assert (await login(client)).status_code == 200
    assert (await client.get(BASE + "/access")).json() == {"allowed": False}
    assert (await client.get(BASE + "/applications")).status_code == 403
    assert (await client.get(BASE + "/runs/" + run_id)).status_code == 403

    monkeypatch.setattr(settings, "operations_user_ids", ["authenticated-user"])
    # The browser identity dependency rejects X-Application-Id before the operator guard.
    assert (await client.get(BASE + "/runs", headers=headers)).status_code == 400
    apps = (await client.get(BASE + "/applications")).json()
    assert apps["items"][0]["owners"] == ["authenticated-user"]
    result = await client.get(BASE + "/runs?source=app")
    (row,) = result.json()["items"]
    assert row["run_id"] == run_id and row["application_id"] == "finance"
    assert "private-" not in result.text and "external_user_id" not in result.text
    assert not (await client.get(BASE + "/runs?source=standard")).json()["items"]


async def test_worker_overview_does_not_count_stopped_or_stale_processes(
    test_database_session_factory,
):
    """An idle Worker is visible; a stale pulse or a clean exit cannot claim availability."""
    from datetime import timedelta

    from sqlalchemy import func

    from nexuspilot_api.models.operations import WorkerHeartbeat
    from nexuspilot_api.services.platform_operations import overview
    from nexuspilot_api.services.worker_heartbeat import FRESH_SECONDS, worker_heartbeat

    factory = test_database_session_factory
    async with factory() as db:
        now = await db.scalar(select(func.current_timestamp()))
        db.add(
            WorkerHeartbeat(owner="old", last_seen_at=now - timedelta(seconds=FRESH_SECONDS + 1))
        )
        await db.commit()
    async with worker_heartbeat(factory, "idle"):
        async with factory() as db:
            snapshot = await overview(db)
            assert snapshot["worker_count"] == 1 and snapshot["running"] == 0
    async with factory() as db:
        assert (await overview(db))["worker_count"] == 0
