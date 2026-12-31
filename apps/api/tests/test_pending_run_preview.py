"""Read-only operator preview over synthetic historical metadata, without model requests."""

from datetime import timedelta

from sqlalchemy import event, select
from test_authentication import login, provision_user

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.models import (
    AttemptStatus,
    LlmMessage,
    LlmModelAttempt,
    LlmModelResponseEvent,
    LlmModelToolCall,
    LlmRun,
    LlmSession,
    LlmTask,
    MessageRole,
    RunStatus,
    User,
)
from nexuspilot_api.models.base import utc_now
from nexuspilot_api.models.operations import StandardExecution

PREVIEW = "/api/v1/me/operations/pending-run-preview"


async def historic_run(
    db,
    key,
    statuses=(),
    *,
    chat=False,
    reply=False,
    events=(),
    tool=None,
    managed=False,
    age=48,
    label="operations_summary",
):
    """Build tied-time legacy records, including multi-round events on the first attempt."""
    then = utc_now() - timedelta(hours=age)
    session = None
    if chat:
        session = LlmSession(user_id="subject", title="private-title")
        db.add(session)
        await db.flush()
    run = LlmRun(
        run_id=key,
        user_id="subject",
        user_request="private-question",
        session_id=session.session_id if session else None,
        run_type="general" if chat else label,
        created_at=then,
        updated_at=then,
    )
    db.add(run)
    await db.flush()
    if session:
        for i, role in enumerate([MessageRole.USER, MessageRole.ASSISTANT][: 1 + int(reply)]):
            db.add(
                LlmMessage(
                    session_id=session.session_id,
                    run_id=key,
                    role=role,
                    sequence=i + 1,
                    content_text="private-answer",
                    created_at=then,
                )
            )
    if managed:
        db.add(LlmTask(run_id=key, task_type="test", title="private", objective="private"))
    for i, status in enumerate(statuses):
        attempt = LlmModelAttempt(
            run_id=key,
            provider="fixture",
            model="fixed",
            request_type="file_tool_round" if chat else "generation",
            status=AttemptStatus(status),
            started_at=then,
            completed_at=None if status == "started" else then,
            raw_response_uri="memory://private-result" if status == "completed" else None,
            error_message="private-provider",
            request_key="private-" + key + str(i),
        )
        db.add(attempt)
        await db.flush()
        if i:
            continue
        for seq, kind in enumerate(events):
            db.add(
                LlmModelResponseEvent(
                    attempt_id=attempt.attempt_id,
                    event_sequence=seq + 1,
                    event_type=kind,
                    occurred_at=then,
                    public_payload_json={"private": "private-delta"},
                )
            )
        if tool:
            db.add(
                LlmModelToolCall(
                    attempt_id=attempt.attempt_id,
                    tool_name="read",
                    input_json={"private": "input"},
                    status=tool,
                    risk_level="read",
                    started_at=then,
                    completed_at=then if tool == "completed" else None,
                )
            )


async def test_preview_distinguishes_evidence_without_writing(
    resource_client, test_database_session_factory, monkeypatch
):
    """Only authorized browser operators can inspect candidates; even a refresh is passive."""
    client, factory = resource_client, test_database_session_factory
    settings = get_settings()
    monkeypatch.setattr(settings, "authentication_enabled", True)
    monkeypatch.setattr(settings, "operations_user_ids", [])
    await provision_user(factory)
    assert (await login(client)).status_code == 200
    assert (await client.get(PREVIEW)).status_code == 403
    monkeypatch.setattr(settings, "operations_user_ids", ["authenticated-user"])
    assert (await client.get(PREVIEW, headers={"X-External-User-Id": "x"})).status_code == 403
    assert (await client.post(PREVIEW)).status_code == 405
    async with factory() as db:
        db.add(User(user_id="subject", display_name="private-name"))
        await db.flush()
        for status in ("completed", "failed", "timed_out", "outcome_unknown", "started"):
            await historic_run(db, status, [status])
        await historic_run(db, "missing")
        await historic_run(db, "fresh", ["completed"], age=0)
        await historic_run(db, "multiple", ["completed", "completed"])
        await historic_run(db, "owned", ["completed"], managed=True)
        await historic_run(db, "lease", ["completed"])
        db.add(StandardExecution(run_id="lease", owner="private-lease", expires_at=utc_now()))
        await historic_run(db, "active-tool", ["completed"], tool="running")
        await historic_run(
            db, "chat", ["completed"], chat=True, reply=True, events=["response.completed"]
        )
        await historic_run(
            db,
            "whole-failed",
            ["completed"] * 2,
            chat=True,
            events=["response.failed"],
            tool="completed",
        )
        await historic_run(
            db,
            "conflict",
            ["completed"],
            chat=True,
            reply=True,
            events=["response.completed", "response.failed"],
        )
        await historic_run(db, "no-reply", ["completed"], chat=True, events=["response.completed"])
        await historic_run(db, "untrusted", ["completed"], label="private-business-label")
        await db.commit()
        stored = dict(db.body_storage.objects)

    def no_bodies(*args, **kwargs):
        """A preview cannot read prompts or tool outputs from object storage."""
        raise AssertionError("unexpected object access")

    def capture_writes(conn, cursor, statement, parameters, context, many):
        """Detect attempted writes to the run ledger, including rolled-back mutations."""
        if not statement.lstrip().upper().startswith(("SELECT", "WITH")):
            writes.append(statement.partition(" ")[0])

    monkeypatch.setattr(factory.kw["info"]["body_storage"], "open_object", no_bodies)
    writes = []
    engine = factory.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", capture_writes)
    try:
        response = await client.get(PREVIEW)
        assert response.status_code == 200, response.text
        assert "private" not in response.text and response.headers["cache-control"] == "no-store"
        data = response.json()
        rows = {item["run_id"]: item for item in data["items"]}
        assert "fresh" not in rows and len(rows) == 15
        assert data["counts"] == {
            "completed": 3,
            "failed": 3,
            "unknown": 1,
            "manual": 4,
            "excluded": 4,
        }
        assert rows["completed"]["proposed_status"] == "completed"
        assert rows["untrusted"]["category"] == "other"
        assert rows["failed"]["proposed_status"] == "failed"
        assert rows["timed_out"]["reason"] == "generation_timeout"
        assert rows["outcome_unknown"]["decision"] == "unknown"
        assert rows["outcome_unknown"]["cost_unknown"] is True
        assert rows["chat"]["reason"] == "chat_completed"
        assert rows["whole-failed"]["reason"] == "chat_failed"
        for key in ("started", "owned", "lease", "active-tool"):
            assert rows[key]["decision"] == "excluded"
        for key in ("missing", "multiple", "conflict", "no-reply"):
            assert rows[key]["decision"] == "manual"
        assert all(
            rows[key]["proposed_status"] is None
            for key in ("started", "outcome_unknown", "missing", "owned", "lease", "multiple")
        )
        first = (await client.get(PREVIEW + "?category=general&decision=manual&limit=1")).json()
        second = (
            await client.get(PREVIEW + "?category=general&decision=manual&limit=1&offset=1")
        ).json()
        assert first["has_more"] and not second["has_more"]
        assert {row["run_id"] for row in first["items"] + second["items"]} == {
            "conflict",
            "no-reply",
        }
        assert (await client.get(PREVIEW + "?run_id=chat")).json()["items"] == [rows["chat"]]
        assert (await client.get(PREVIEW + "?limit=500")).status_code == 422
    finally:
        event.remove(engine, "before_cursor_execute", capture_writes)
    assert not writes
    assert factory.kw["info"]["body_storage"].objects == stored
    async with factory() as db:
        assert set(await db.scalars(select(LlmRun.status))) == {RunStatus.PENDING}


async def test_preview_rejects_stale_terminal_events(test_database_session_factory):
    """An earlier completion cannot vouch for later model activity, even in the same second."""
    from nexuspilot_api.services.pending_run_preview import pending_run_preview

    async with test_database_session_factory() as db:
        db.add(User(user_id="subject", display_name="test"))
        await db.flush()
        await historic_run(
            db,
            "later-event",
            ["completed"],
            chat=True,
            reply=True,
            events=["response.completed", "response.text.delta"],
        )
        await historic_run(
            db,
            "later-call",
            ["completed", "completed"],
            chat=True,
            reply=True,
            events=["response.completed"],
        )
        later = await db.scalar(
            select(LlmModelAttempt).where(
                LlmModelAttempt.run_id == "later-call", LlmModelAttempt.request_key.endswith("1")
            )
        )
        later.completed_at += timedelta(seconds=5)
        await db.commit()
        report = await pending_run_preview(
            db, category=None, decision=None, run_id=None, min_age_hours=24, offset=0, limit=10
        )
        assert report["counts"]["manual"] == 2
        assert all(item["proposed_status"] is None for item in report["items"])
