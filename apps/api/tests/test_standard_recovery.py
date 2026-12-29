"""Exercise the standard API's one-shot ownership boundary without a network transport."""

import asyncio

import pytest
from sqlalchemy import event, select
from test_model_pool_routing import default_key, pool  # noqa: F401
from test_platform_access import isolated_app_policy  # noqa: F401
from test_standard_ai import CHAT, TEXT, bearer

from nexuspilot_api.features.identity.services.application_usage import application_usage
from nexuspilot_api.models import AttemptStatus, LlmModelAttempt, LlmRun, RunStatus
from nexuspilot_api.services.model_attempt_recovery import reconcile_interrupted_executions
from nexuspilot_api.services.model_pool_routing import _active_counts


@pytest.mark.parametrize("stream", [False, True])
async def test_dead_standard_executor_releases_only_its_slot(
    resource_client,
    pool,  # noqa: F811
    test_database_session_factory,
    stream,
):
    """Advance the recovery clock during dispatch; do not wait for a real lease timeout."""
    factory = test_database_session_factory
    headers = bearer(await default_key(resource_client, token_limit=100000))
    pool.fault = "wait"
    request = asyncio.create_task(
        resource_client.post(CHAT, headers=headers, json={**TEXT, "stream": stream})
    )
    engine = factory.kw["bind"].sync_engine
    target = ("openai", "primary")

    def advance_clock(conn, cursor, statement, parameters, context, executemany):
        """Move only the isolated database clock; elapsed request age is not ownership."""
        future = (
            "datetime('now', '+1 day')"
            if engine.dialect.name == "sqlite"
            else "DATE_ADD(NOW(), INTERVAL 1 DAY)"
        )
        return statement.replace("CURRENT_TIMESTAMP", future), parameters

    try:
        await asyncio.wait_for(pool.waiting.wait(), 5)
        assert await reconcile_interrupted_executions(factory) == 0
        async with factory() as db:
            assert (await _active_counts(db, [target]))[target] == 1
            held = (await application_usage(db, "finance"))["held_tokens"]
            assert held > 0
        event.listen(engine, "before_cursor_execute", advance_clock, retval=True)
        try:
            assert await reconcile_interrupted_executions(factory) == 1
            assert await reconcile_interrupted_executions(factory) == 0
        finally:
            event.remove(engine, "before_cursor_execute", advance_clock)
        async with factory() as db:
            assert not await _active_counts(db, [target])
            assert (await application_usage(db, "finance"))["held_tokens"] == held
        # An expired owner may return late, but cannot fail over or change durable facts.
        pool.release.set()
        outcome = await asyncio.wait_for(request, 5)
        assert outcome.status_code >= 400
        async with factory() as db:
            assert await db.scalar(select(LlmRun.status)) == RunStatus.FAILED
            assert await db.scalar(select(LlmModelAttempt.status)) == AttemptStatus.OUTCOME_UNKNOWN
            assert (await application_usage(db, "finance"))["held_tokens"] == held
        assert pool.calls == ["primary"]
    finally:
        if not request.done():
            request.cancel()
        await asyncio.gather(request, return_exceptions=True)


@pytest.mark.parametrize("phase", ["reserved", "complete", "cancelled", "legacy"])
async def test_recovery_does_not_infer_dispatch_from_age(
    resource_client,
    pool,  # noqa: F811
    test_database_session_factory,
    phase,
):
    """Reconstruct transaction boundaries, including a Run without an ownership receipt."""
    from datetime import timedelta

    from sqlalchemy import delete, update

    from nexuspilot_api.models.base import utc_now
    from nexuspilot_api.models.operations import StandardExecution

    headers = bearer(await default_key(resource_client))
    assert (await resource_client.post(CHAT, headers=headers, json=TEXT)).status_code == 200
    factory = test_database_session_factory
    async with factory() as db:
        attempt = await db.scalar(select(LlmModelAttempt))
        run = await db.get(LlmRun, attempt.run_id)
        past = utc_now() - timedelta(days=1)
        run.status = RunStatus.CANCELLED if phase == "cancelled" else RunStatus.RUNNING
        if phase != "complete":
            attempt.status = AttemptStatus.STARTED
            attempt.started_at = past
        if phase == "legacy":
            await db.execute(delete(StandardExecution))
        else:
            await db.execute(
                update(StandardExecution).values(
                    closed_at=None,
                    expires_at=past,
                    dispatch_permitted=phase != "reserved",
                )
            )
        await db.commit()
    assert await reconcile_interrupted_executions(factory) == int(
        phase in {"reserved", "cancelled"}
    )
    async with factory() as db:
        assert await db.scalar(select(LlmRun.status)) == {
            "cancelled": RunStatus.CANCELLED,
            "legacy": RunStatus.RUNNING,
        }.get(phase, RunStatus.FAILED)
        assert (
            await db.scalar(select(LlmModelAttempt.status))
            == {
                "legacy": AttemptStatus.STARTED,
                "reserved": AttemptStatus.CANCELLED,
                "complete": AttemptStatus.COMPLETED,
                "cancelled": AttemptStatus.OUTCOME_UNKNOWN,
            }[phase]
        )
        assert await db.scalar(select(LlmModelAttempt.input_tokens)) == 100
    assert pool.calls == ["primary"]


@pytest.mark.parametrize("stream", [False, True])
async def test_expired_after_audit_never_dispatches(
    resource_client,
    pool,  # noqa: F811
    test_database_session_factory,
    monkeypatch,
    stream,
):
    """A paused API resuming after audit persistence must not call a provider without a lease."""
    from datetime import timedelta

    from sqlalchemy import update

    from nexuspilot_api.models.base import utc_now
    from nexuspilot_api.models.operations import StandardExecution
    from nexuspilot_api.services.model_response_service import ModelInvocationService

    original = ModelInvocationService._load_provider_continuation

    async def pause(self, payload, request):
        """Emulate suspension after reserving the slot but before entering the transport."""
        result = await original(self, payload, request)
        async with test_database_session_factory() as db:
            await db.execute(
                update(StandardExecution)
                .where(StandardExecution.run_id == payload.run_id)
                .values(expires_at=utc_now() - timedelta(seconds=1))
            )
            await db.commit()
        return result

    monkeypatch.setattr(ModelInvocationService, "_load_provider_continuation", pause)
    headers = bearer(await default_key(resource_client))
    response = await resource_client.post(CHAT, headers=headers, json={**TEXT, "stream": stream})
    assert pool.calls == []
    assert response.status_code >= 400
    assert await reconcile_interrupted_executions(test_database_session_factory) == 1


@pytest.mark.parametrize("stream", [False, True])
async def test_explicit_standard_read_timeout_is_not_reposted(
    resource_client,
    pool,  # noqa: F811
    stream,
):
    """One explicit standard attempt also permits just one HTTP send on an ambiguous timeout."""
    key = await default_key(resource_client, models=["openai/primary"])
    pool.fault = "timeout"
    response = await resource_client.post(
        CHAT, headers=bearer(key), json={**TEXT, "model": "openai/primary", "stream": stream}
    )
    assert response.status_code == 504
    assert pool.calls == ["primary"]
    assert pool.sends == 1
