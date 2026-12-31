"""Exercise explicit one-shot Responses ownership with a local provider only."""

import asyncio
from datetime import timedelta

import pytest
import test_model_pool_routing
from sqlalchemy import select, update
from test_api import create_test_run
from test_general_agent import general_payload

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.models import AttemptStatus, LlmModelAttempt, LlmRun, RunStatus
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.models.operations import StandardExecution
from nexuspilot_api.services.model_attempt_recovery import reconcile_interrupted_executions

URL = "/api/v1/responses"
pool = test_model_pool_routing.pool


async def standalone_request(client):
    """Create a fresh sessionless Run using the same user-facing endpoints as a caller."""
    user = {"user_id": "summary-user", "display_name": "Test"}
    assert (await client.post("/api/v1/users", json=user)).status_code == 201
    created = await client.post(
        "/api/v1/runs",
        json={"user_id": user["user_id"], "user_request": "test", "run_type": "operations_summary"},
    )
    assert created.status_code == 201
    return {
        "run_id": created.json()["run_id"],
        "run_lifecycle": "standalone",
        "input": "synthetic",
        "model": "auto",
    }


@pytest.mark.parametrize("stream", [False, True])
async def test_single_response_claims_and_closes_once(
    client, pool, test_database_session_factory, stream
):
    """Reject a second dispatch through either the opt-in or the old HTTP contract."""
    body = await standalone_request(client)
    response = await client.post(URL, json={**body, "stream": stream})
    assert response.status_code == 200, response.text
    if stream:
        assert "event: response.completed" in response.text
    else:
        assert response.json()["output_text"] == "answer for primary"
    for option in ({"run_lifecycle": "standalone"}, {"run_lifecycle": "caller_managed"}, {}):
        replay = dict(run_id=body["run_id"], input="again", provider="openai", model="primary")
        assert (await client.post(URL, json={**replay, **option})).status_code == 409
    async with test_database_session_factory() as db:
        run = await db.get(LlmRun, body["run_id"])
        lease = await db.get(StandardExecution, body["run_id"])
        attempt = (await db.scalars(select(LlmModelAttempt))).one()
        assert run.status == RunStatus.COMPLETED and run.started_at and run.completed_at
        assert lease.entry_point == "standalone" and lease.closed_at and lease.dispatch_permitted
        assert lease.attempt_id == attempt.attempt_id and run.cost_used == attempt.estimated_cost
    assert pool.calls == ["primary"]


async def test_unanchored_legacy_requests_remain_composable(
    client, pool, test_database_session_factory
):
    """Neither a caller-supplied name nor metadata can silently claim a multi-call Run."""
    body = await standalone_request(client)
    old = dict(run_id=body["run_id"], input="test", provider="openai", model="primary")
    for option in (
        {"metadata": {"run_lifecycle": "standalone"}},
        {"run_lifecycle": "caller_managed"},
    ):
        assert (await client.post(URL, json={**old, **option})).status_code == 200
    assert (await client.post(URL, json=body)).status_code == 409
    async with test_database_session_factory() as db:
        assert await db.scalar(select(LlmRun.status)) == RunStatus.PENDING
        assert await db.get(StandardExecution, body["run_id"]) is None
    assert pool.calls == ["primary", "primary"]


async def test_single_response_rejects_conflicting_owners(client, pool):
    """Do not take over a Session, linked task, continuation or externally supplied tools."""
    body = await standalone_request(client)
    session = await create_test_run(client)
    for conflict in (
        {"task_id": "not-owned"},
        {"current_user_message_id": "not-owned"},
        {"continuation_from_attempt_id": "previous"},
        {"tools": [{"name": "foo", "description": "test", "input_schema": {}}]},
    ):
        assert (await client.post(URL, json={**body, **conflict})).status_code == 422
    assert (await client.post(URL, json={**body, "run_id": session["run_id"]})).status_code == 409
    created = await client.post(
        f"/api/v1/runs/{body['run_id']}/tasks",
        json={"task_type": "work", "title": "work", "objective": "test"},
    )
    assert created.status_code == 201
    assert (await client.post(URL, json=body)).status_code == 409
    assert not pool.calls


async def test_standalone_personal_request_remains_owner_scoped(
    resource_client, pool, test_database_session_factory, monkeypatch
):
    """Reject cross-user execution and preserve the original personal access attribution."""
    from test_authentication import LOGIN_ORIGIN, login, provision_user

    from nexuspilot_api.features.identity.models.platform_access import RunApiAccess

    settings = get_settings()
    monkeypatch.setattr(settings, "authentication_enabled", True)
    client = resource_client
    await provision_user(test_database_session_factory)
    await provision_user(test_database_session_factory, user_id="second", email="second@test.com")
    assert (await login(client)).status_code == 200
    created = await client.post(
        "/api/v1/me/api-keys",
        json={"name": "fixture", "scopes": ["read", "execute"]},
        headers={"Origin": LOGIN_ORIGIN, "X-CSRF-Token": client.cookies["nexuspilot_csrf"]},
    )
    client.cookies.clear()
    key = {"Authorization": "Bearer " + created.json()["key"]}
    run = await client.post(
        "/api/v1/runs",
        headers=key,
        json={"user_id": "authenticated-user", "user_request": "test", "run_type": "other"},
    )
    body = {"run_id": run.json()["run_id"], "run_lifecycle": "standalone", "input": "test"}
    assert (await login(client, email="second@test.com")).status_code == 200
    other = {"Origin": LOGIN_ORIGIN, "X-CSRF-Token": client.cookies["nexuspilot_csrf"]}
    assert (await client.post(URL, headers=other, json=body)).status_code == 404
    assert not pool.calls
    client.cookies.clear()
    assert (await client.post(URL, headers=key, json=body)).status_code == 200
    async with test_database_session_factory() as db:
        saved = await db.get(RunApiAccess, body["run_id"])
        assert saved.interface == "personal" and saved.owner_id == "authenticated-user"
    assert pool.calls == ["primary"]


@pytest.mark.parametrize("fault", ["admission", "timeout", "partial"])
async def test_single_response_failure_ends_parent(
    client, pool, test_database_session_factory, monkeypatch, fault
):
    """Even rejection before an attempt and failure after the first delta must close the Run."""
    body = await standalone_request(client)
    if fault == "admission":
        monkeypatch.setattr(get_settings(), "model_pool_allowed_providers", [])
    else:
        pool.fault = fault
    result = await client.post(URL, json={**body, "stream": fault == "partial"})
    if fault == "partial":
        assert "response.failed" in result.text and "response.completed" not in result.text
    else:
        assert result.status_code >= 400
    async with test_database_session_factory() as db:
        run = await db.get(LlmRun, body["run_id"])
        assert run.status == RunStatus.FAILED and run.completed_at and run.started_at
        assert (await db.get(StandardExecution, run.run_id)).closed_at
        status = await db.scalar(select(LlmModelAttempt.status))
        assert (
            status
            == {
                "admission": None,
                "timeout": AttemptStatus.TIMED_OUT,
                "partial": AttemptStatus.FAILED,
            }[fault]
        )
    assert pool.calls == ([] if fault == "admission" else ["primary"])
    assert pool.sends <= 1


@pytest.mark.parametrize("stop", ["cancel", "lost"])
async def test_active_single_response_cannot_replay_or_reclaim(
    client, pool, test_database_session_factory, stop
):
    """Fence concurrent submissions and late responses; cancellation is not proof of no charge."""
    body = await standalone_request(client)
    pool.fault = "wait"
    task = asyncio.create_task(client.post(URL, json=body))
    factory = test_database_session_factory
    run_id = body["run_id"]
    try:
        await asyncio.wait_for(pool.waiting.wait(), timeout=4)
        assert (await client.post(URL, json=body)).status_code == 409
        other = {"run_id": run_id, "provider": "openai", "model": "primary", "input": "again"}
        assert (await client.post(URL, json=other)).status_code == 409
        rejected = await client.post(
            f"/api/v1/runs/{run_id}/tasks",
            json={"task_type": "work", "title": "work", "objective": "test"},
        )
        assert rejected.status_code == 409
        workflow = await client.post(
            f"/api/v1/runs/{run_id}/agent-workflows", json=general_payload()
        )
        assert workflow.status_code == 409
        assert await reconcile_interrupted_executions(factory) == 0
        if stop == "cancel":
            assert (await client.post(f"/api/v1/runs/{run_id}/cancel")).status_code == 200
        else:
            async with factory() as db:
                await db.execute(
                    update(StandardExecution)
                    .where(StandardExecution.run_id == run_id)
                    .values(expires_at=utc_now() - timedelta(seconds=1))
                )
                await db.commit()
            assert await reconcile_interrupted_executions(factory) == 1
            assert await reconcile_interrupted_executions(factory) == 0
            pool.release.set()
        (outcome,) = await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 4)
        assert isinstance(outcome, asyncio.CancelledError) or outcome.status_code >= 400
        async with factory() as db:
            attempt = (await db.scalars(select(LlmModelAttempt))).one()
            assert attempt.status == AttemptStatus.OUTCOME_UNKNOWN
            assert attempt.estimated_cost is None and attempt.input_tokens is None
            assert (await db.get(StandardExecution, run_id)).closed_at
            assert (await db.get(LlmRun, run_id)).status == (
                RunStatus.CANCELLED if stop == "cancel" else RunStatus.FAILED
            )
        assert pool.calls == ["primary"] and pool.sends == 1
    finally:
        pool.release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_cancel_before_dispatch_marks_unsubmitted_attempt(
    client, pool, test_database_session_factory, monkeypatch
):
    """Stop after the request audit, before permission to contact the fake provider."""
    from nexuspilot_api.services.model_response_service import ModelInvocationService

    body = await standalone_request(client)

    async def stop(self, payload, request):
        """Use an independent transaction to commit the cancellation before dispatch."""
        assert (await client.post(f"/api/v1/runs/{payload.run_id}/cancel")).status_code == 200
        return request

    monkeypatch.setattr(ModelInvocationService, "_load_provider_continuation", stop)
    await asyncio.gather(client.post(URL, json=body), return_exceptions=True)
    async with test_database_session_factory() as db:
        lease = await db.get(StandardExecution, body["run_id"])
        assert lease.closed_at and not lease.dispatch_permitted
        assert await db.scalar(select(LlmRun.status)) == RunStatus.CANCELLED
        assert await db.scalar(select(LlmModelAttempt.status)) == AttemptStatus.CANCELLED
    assert not pool.calls


async def test_late_single_response_after_cancel_never_reports_success(
    client, pool, test_database_session_factory, monkeypatch
):
    """A reply returned before the next cancellation poll can be billed, not published."""
    body = await standalone_request(client)
    generate = pool.generate

    async def stop_before_return(request):
        """Race a real cancellation transaction against the return of the fake provider."""
        result = await generate(request)
        assert (await client.post(f"/api/v1/runs/{body['run_id']}/cancel")).status_code == 200
        return result

    monkeypatch.setattr(pool, "generate", stop_before_return)
    result = await client.post(URL, json=body)
    assert result.status_code == 409 and "answer for" not in result.text
    async with test_database_session_factory() as db:
        run = await db.get(LlmRun, body["run_id"])
        attempt = (await db.scalars(select(LlmModelAttempt))).one()
        assert run.status == RunStatus.CANCELLED
        assert run.cost_used == attempt.estimated_cost and attempt.output_tokens == 20
    assert pool.calls == ["primary"]


async def test_single_response_preserves_proven_pool_failover(
    client, pool, test_database_session_factory
):
    """Only a confirmed first refusal allows the normal pool fallback within the same lease."""
    pool.fault = 429
    body = await standalone_request(client)
    result = await client.post(URL, json=body)
    assert result.status_code == 200 and pool.calls == ["primary", "backup"]
    async with test_database_session_factory() as db:
        run = await db.get(LlmRun, body["run_id"])
        lease = await db.get(StandardExecution, run.run_id)
        last = await db.get(LlmModelAttempt, lease.attempt_id)
        assert run.status == RunStatus.COMPLETED and lease.closed_at
        assert last.model == "backup" and run.cost_used == last.estimated_cost


@pytest.mark.parametrize("disconnect", ["http.response.start", "http.response.body"])
async def test_disconnect_during_stream_send_closes_dispatch(
    client, test_database_session_factory, disconnect
):
    """Disconnect while sending the headers or first event after provider dispatch."""
    from conftest import fake_price_catalog, fake_provider_registry

    from nexuspilot_api.routers.responses import post_response
    from nexuspilot_api.schemas.responses import ResponsesRequest
    from nexuspilot_api.services.model_response_service import ModelInvocationService

    body = await standalone_request(client)
    payload = ResponsesRequest(
        **{**body, "provider": "openai", "model": "test-model", "stream": True}
    )
    factory = test_database_session_factory
    async with factory() as db:
        service = ModelInvocationService(
            db_session=db,
            registry=fake_provider_registry(),
            prices=fake_price_catalog(),
            storage=db.body_storage,
        )
        response = await post_response(payload, service, factory)

    async def send(message):
        """Fail the ASGI write without cancelling the caller's next read."""
        if message["type"] == disconnect:
            raise OSError("closed")

    with pytest.raises(OSError, match="closed"):
        await response.stream_response(send)
    async with factory() as db:
        assert (await db.get(StandardExecution, payload.run_id)).closed_at
        assert await db.scalar(select(LlmRun.status)) == RunStatus.CANCELLED
        assert await db.scalar(select(LlmModelAttempt.status)) == AttemptStatus.OUTCOME_UNKNOWN
