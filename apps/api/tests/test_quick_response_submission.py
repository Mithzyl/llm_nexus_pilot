"""Check durable whole-turn submission without invoking a model or external service."""

import pytest
from sqlalchemy import select
from test_api import create_test_run

from nexuspilot_api.core.errors import ResourceConflictError, ResourceNotFoundError
from nexuspilot_api.models import LlmMessage, LlmRun
from nexuspilot_api.models.enums import MessageRole
from nexuspilot_api.schemas.responses import ResponsesRequest
from nexuspilot_api.services.quick_response_submission import accept_quick_response


async def test_quick_progress_replays_only_owned_public_deltas(
    resource_client,
    test_database_session_factory,
    monkeypatch,
):
    """Reconnection reads only committed round identities and public text."""
    from nexuspilot_models.contracts import StreamEvent, StreamEventType
    from test_authentication import login, provision_user

    from nexuspilot_api.core.config import get_settings
    from nexuspilot_api.models.quick_response import QuickResponseEvent, QuickResponseExecution

    monkeypatch.setattr(get_settings(), "authentication_enabled", True)
    client = resource_client
    owner = "progress-owner"
    for user in (owner, "progress-other"):
        await provision_user(
            test_database_session_factory, user_id=user, email=f"{user}@example.test"
        )
    assert (await login(client, email=f"{owner}@example.test")).status_code == 200
    client.headers.update(
        {"Origin": "http://test", "X-CSRF-Token": client.cookies["nexuspilot_csrf"]}
    )
    session = (
        await client.post("/api/v1/sessions", json={"user_id": owner, "title": "progress"})
    ).json()
    run = (
        await client.post(
            "/api/v1/runs",
            json={
                "user_id": owner,
                "session_id": session["session_id"],
                "user_request": "read only",
            },
        )
    ).json()
    run_id = run["run_id"]
    path = f"/api/v1/runs/{run_id}/quick-response/events"
    async with test_database_session_factory() as db:
        execution = QuickResponseExecution(
            run_id=run_id,
            owner_user_id=owner,
            request_key="already-accepted",
            request_uri="private-unreadable",
            status="running",
        )
        db.add(execution)
        await db.flush()
        for index, (kind, source, delta) in enumerate(
            [
                (StreamEventType.REASONING_RAW_DELTA, "first", "private-thought"),
                (StreamEventType.TEXT_DELTA, "first", "正在查找"),
                (StreamEventType.TOOL_CALL_DELTA, "first", "private-tool"),
                (StreamEventType.TOOL_PROGRESS, "first", "private-arguments"),
                (StreamEventType.TEXT_DELTA, "second", "回答第一段"),
            ],
            1,
        ):
            event = StreamEvent(
                type=kind,
                sequence=index,
                response_id="first",
                run_id=run_id,
                data={"delta": delta, "source_attempt_id": source, "internal": "private-field"},
            )
            body = await db.body_storage.put_bytes(
                f"events/{index}.json", event.model_dump_json().encode(), "application/json"
            )
            db.add(
                QuickResponseEvent(
                    response_execution_id=execution.response_execution_id,
                    sequence=index,
                    body_uri=body.uri,
                )
            )
        await db.commit()
    first = await client.get(path, params={"limit": 3})
    assert first.status_code == 200, first.text
    assert "private" not in first.text
    page = first.json()
    assert page["has_more"] and page["through_sequence"] == 3
    assert page["status"] == "running"
    assert page["items"][1] == {
        "sequence": 2, "attempt_id": "first", "text_delta": "正在查找", "tool_boundary": False,
    }
    second = await client.get(path, params={"after_sequence": 3})
    assert not second.json()["has_more"]
    assert second.json()["items"] == [
        {"sequence": 4, "attempt_id": "first", "text_delta": None, "tool_boundary": True},
        {"sequence": 5, "attempt_id": "second", "text_delta": "回答第一段", "tool_boundary": False},
    ]
    assert (await client.get(path, params={"after_sequence": 5})).json()["items"] == []
    assert (await client.get(path, params={"limit": 3})).json() == page
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token")
    assert (await login(client, email="progress-other@example.test")).status_code == 200
    client.headers["X-CSRF-Token"] = client.cookies["nexuspilot_csrf"]
    denied = await client.get(path)
    assert denied.status_code == 404, denied.text


async def test_stopped_queued_turn_cannot_be_claimed(client, test_database_session_factory):
    """Stopping before dispatch must close the queued identity before a Worker can run it."""
    from nexuspilot_api.models.quick_response import QuickResponseExecution
    from nexuspilot_api.services.quick_response_ownership import claim_response
    from nexuspilot_api.services.run_service import cancel_run

    run = await create_test_run(client)
    async with test_database_session_factory() as db:
        job = QuickResponseExecution(
            run_id=run["run_id"],
            owner_user_id=run["user_id"],
            request_key="cancel-before-start",
            request_uri="unused",
        )
        db.add(job)
        await db.commit()
        await cancel_run(db, job.run_id)
        await db.refresh(job)
        assert job.status == "cancelled"
        assert (
            await claim_response(test_database_session_factory, job.response_execution_id, "worker")
            is None
        )


@pytest.mark.parametrize("cancelled", [False, True])
async def test_quick_worker_saves_reply_once_and_rejects_late_cancelled_result(
    client,
    test_database_session_factory,
    monkeypatch,
    cancelled,
):
    """A fixed response saves on the server once; a cancelled Run never receives late text."""
    from nexuspilot_models.contracts import StreamEvent, StreamEventType

    from nexuspilot_api.models.enums import RunStatus
    from nexuspilot_api.models.quick_response import QuickResponseExecution
    from nexuspilot_api.services import quick_response_worker as worker

    calls = []

    class FixedLifecycle:
        """Return a deterministic terminal event without contacting a provider."""

        def __init__(self, invocation):
            """Retain the worker database to simulate a committed terminal Run."""
            self.db = invocation.db_session

        async def stream(self, payload):
            """Simulate one invocation and optionally a cancellation racing its result."""
            calls.append(payload.run_id)
            row = await self.db.get(LlmRun, payload.run_id)
            row.status = RunStatus.CANCELLED if cancelled else RunStatus.COMPLETED
            await self.db.commit()
            yield StreamEvent(
                type=StreamEventType.COMPLETED,
                sequence=1,
                data={"response": {"output_text": "fixed answer"}},
            )

    monkeypatch.setattr(worker, "ConversationResponseService", FixedLifecycle)
    run = await create_test_run(client)
    async with test_database_session_factory() as db:
        row = await db.get(LlmRun, run["run_id"])
        from nexuspilot_api.schemas.sessions import MessageCreate
        from nexuspilot_api.services.session_service import create_message

        message = await create_message(
            db, row.session_id, MessageCreate(role="user", run_id=row.run_id, content_text="hello")
        )
        payload = ResponsesRequest(
            run_id=row.run_id,
            current_user_message_id=message.message_id,
            input="hello",
            provider="openai",
            model="fixture",
            idempotency_key="worker-quick-key",
        )
        accepted = await accept_quick_response(db, db.body_storage, row.user_id, payload)
        execution_id, storage = accepted.response_execution_id, db.body_storage
    assert await worker.execute_quick_response(
        test_database_session_factory, storage, None, None, execution_id
    )
    assert not await worker.execute_quick_response(
        test_database_session_factory, storage, None, None, execution_id
    )
    async with test_database_session_factory() as db:
        record = await db.get(QuickResponseExecution, execution_id)
        assert record.status == ("cancelled" if cancelled else "completed")
        assert bool(record.assistant_message_id) is not cancelled
    assert len(calls) == 1
    from nexuspilot_api.services.quick_response_observer import observe_quick_response

    events = [
        event
        async for event in observe_quick_response(
            test_database_session_factory, storage, accepted.owner_user_id, execution_id
        )
    ]
    assert events[-1].type == (StreamEventType.FAILED if cancelled else StreamEventType.COMPLETED)
    with pytest.raises(ResourceNotFoundError):
        await anext(
            observe_quick_response(
                test_database_session_factory, storage, "other-owner", execution_id
            )
        )


async def test_quick_submission_reuses_identity_and_rejects_changed_parameters(
    client,
    test_database_session_factory,
):
    """One Run gets one immutable request; owner and parameter changes cannot reuse it."""
    run = await create_test_run(client)
    async with test_database_session_factory() as db:
        fake_object_storage = db.body_storage
        stored = await db.get(LlmRun, run["run_id"])
        owner = stored.user_id
        message = LlmMessage(
            session_id=stored.session_id,
            run_id=stored.run_id,
            role=MessageRole.USER,
            sequence=1,
            content_text="hello",
        )
        db.add(message)
        await db.commit()
        payload = ResponsesRequest(
            run_id=stored.run_id,
            current_user_message_id=message.message_id,
            input="hello",
            provider="openai",
            model="fixture",
            stream=True,
            idempotency_key="quick-stable-key",
        )
        first = await accept_quick_response(db, fake_object_storage, owner, payload)
        second = await accept_quick_response(db, fake_object_storage, owner, payload)
        assert first.response_execution_id == second.response_execution_id
        assert first.status == "queued"
        for changes in ({"model": "different"}, {"idempotency_key": "another-stable-key"}):
            with pytest.raises(ResourceConflictError):
                await accept_quick_response(
                    db, fake_object_storage, owner, payload.model_copy(update=changes)
                )
        with pytest.raises(ResourceNotFoundError):
            await accept_quick_response(db, fake_object_storage, "other-owner", payload)
        assert (
            await db.scalar(select(LlmRun.status).where(LlmRun.run_id == stored.run_id))
        ).value == "pending"
