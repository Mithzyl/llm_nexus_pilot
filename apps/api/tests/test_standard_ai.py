"""Offline smoke tests of the public text interface; no outbound model or HTTP calls."""

import json

import pytest
from sqlalchemy import func, select
from test_agent_workflows import register_default_agent_test_model  # noqa: F401
from test_general_agent import general_model_catalog  # noqa: F401
from test_platform_access import ADMIN, BASE, isolated_app_policy, issue, register  # noqa: F401

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.features.identity.models.applications import ApplicationUserMapping
from nexuspilot_api.features.identity.models.platform_access import RunApiAccess
from nexuspilot_api.models import LlmModelAttempt, LlmRun

CHAT = "/v1/chat/completions"
MODELS = "/v1/models"
TEXT = {"model": "nexus-chat", "messages": [{"role": "user", "content": "hello"}]}


@pytest.fixture(autouse=True)
def standard_test_catalog(monkeypatch):
    """Use the isolated test model, not an operator's pool absent from the SQLite fixture."""
    monkeypatch.setattr(get_settings(), "default_model", None)
    monkeypatch.setattr(get_settings(), "default_model_pool", None)


def bearer(key):
    """Pass just the credential, with no external subject, user token or callback."""
    return {"Authorization": "Bearer " + key["key"]}


async def test_standard_app_sse_usage_and_isolation(resource_client, test_database_session_factory):
    """Plain and SSE completions are independent; two keys count toward one budget."""
    client = resource_client
    await register(client, token_limit=10000)
    keys = [await issue(client), await issue(client)]
    client.headers.pop("X-API-Key")
    models = await client.get(MODELS, headers=bearer(keys[0]))
    assert models.status_code == 200, models.text
    assert {"nexus-chat", "openai/test-model"} <= {m["id"] for m in models.json()["data"]}
    first = await client.post(CHAT, json=TEXT, headers=bearer(keys[0]))
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["choices"][0]["message"] == {
        "role": "assistant",
        "content": "answer for test-model",
    }
    assert body["usage"]["total_tokens"] == 120 and body["id"].startswith("chatcmpl-")
    second = await client.post(
        CHAT,
        json={**TEXT, "stream": True, "stream_options": {"include_usage": True}},
        headers=bearer(keys[1]),
    )
    assert second.status_code == 200, second.text
    data = [chunk[6:] for chunk in second.text.splitlines() if chunk.startswith("data: ")]
    assert data.pop() == "[DONE]"
    parts = [json.loads(part) for part in data]
    assert len({part["id"] for part in parts}) == 1 and parts[0]["id"] != body["id"]
    assert (
        "".join(c["delta"].get("content", "") for p in parts for c in p["choices"])
        == "streamed answer"
    )
    assert parts[-1]["usage"]["total_tokens"] == 120
    assert parts[-2]["choices"][0]["finish_reason"] == "stop"
    async with test_database_session_factory() as db:
        assert not await db.scalar(select(func.count()).select_from(ApplicationUserMapping))
        access = list(await db.scalars(select(RunApiAccess)))
        assert {a.key_id for a in access} == {k["key_id"] for k in keys}
        assert all(a.interface == "standard" for a in access)
        assert {r.value for r in await db.scalars(select(LlmRun.status))} == {"completed"}
        counters = list((await db.execute(sa_attempts())).all())
        assert all(r.input_tokens == 100 and r.output_tokens == 20 for r in counters), counters
    client.headers["X-API-Key"] = "test-api-key-long-enough"
    totals = (await client.get(f"{BASE}/finance/usage", headers=ADMIN)).json()
    assert (
        totals["attempts"] == 2 and totals["input_tokens"] == 200 and totals["output_tokens"] == 40
    ), totals
    assert totals["held_tokens"] == 0 and len(totals["keys"]) == 2
    await register(client, token_limit=240)
    over = await client.post(CHAT, json=TEXT, headers=bearer(keys[1]))
    assert over.status_code == 429, over.text


def sa_attempts():
    """Read stored usage rather than trusting the normalized HTTP payload alone."""
    return select(
        LlmModelAttempt.request_type,
        LlmModelAttempt.input_tokens,
        LlmModelAttempt.output_tokens,
        LlmModelAttempt.status,
    )


async def test_failure_before_dispatch_does_not_hold_quota(resource_client, monkeypatch):
    """An unavailable private request store must not consume a never-sent request's budget."""
    from conftest import FakeObjectStorage

    original = FakeObjectStorage.put_bytes

    async def reject_request(self, object_name, content, content_type):
        """Fail only the pre-dispatch request audit, not Run creation."""
        if object_name.endswith("/raw-request.json"):
            raise OSError("fixture storage unavailable")
        return await original(self, object_name, content, content_type)

    await register(resource_client, token_limit=500)
    key = await issue(resource_client)
    with monkeypatch.context() as patch:
        patch.setattr(FakeObjectStorage, "put_bytes", reject_request)
        failed = await resource_client.post(CHAT, json=TEXT, headers=bearer(key))
        assert failed.status_code == 502
    usage = (await resource_client.get(f"{BASE}/finance/usage", headers=ADMIN)).json()
    assert usage["held_tokens"] == usage["unconfirmed_attempts"] == 0
    retry = await resource_client.post(CHAT, json=TEXT, headers=bearer(key))
    assert retry.status_code == 200


async def test_early_close_and_late_usage(resource_client, test_database_session_factory):
    """Closing a partial stream must not leave STARTED or charge late counters twice."""
    from conftest import fake_price_catalog, fake_provider_registry

    from nexuspilot_api.features.identity.models.platform_access import ApplicationAccessPolicy
    from nexuspilot_api.features.identity.services.standard_identity import StandardIdentity
    from nexuspilot_api.schemas.standard_ai import ChatInput
    from nexuspilot_api.services.model_response_service import ModelInvocationService
    from nexuspilot_api.services.standard_ai import new_request, stream_completion

    await register(resource_client, token_limit=2000)
    key = await issue(resource_client)
    async with test_database_session_factory() as db:
        db.info["platform_key_id"] = key["key_id"]
        policy = await db.get(ApplicationAccessPolicy, "finance")
        service = ModelInvocationService(
            db_session=db,
            storage=db.info["body_storage"],
            registry=fake_provider_registry(),
            prices=fake_price_catalog(),
        )
        body = ChatInput(**TEXT, stream=True)
        payload = await new_request(
            service, StandardIdentity(policy.service_user_id, "finance", tuple(policy.models)), body
        )
        stream = stream_completion(service, payload, body, test_database_session_factory)
        await anext(stream)
        await stream.aclose()
    async with test_database_session_factory() as db:
        run = await db.get(LlmRun, payload.run_id)
        attempt = await db.scalar(select(LlmModelAttempt))
        assert run.status.value == "cancelled"
        assert attempt.status.value == "outcome_unknown"
        from nexuspilot_api.features.identity.services.application_usage import application_usage

        held = (await application_usage(db, "finance"))["held_tokens"]
        assert held > 21
        attempt.input_tokens = 21
        await db.commit()
        partial = await application_usage(db, "finance")
        assert partial["held_tokens"] + partial["input_tokens"] == held
        assert partial["unconfirmed_attempts"] == 1
        attempt.input_tokens, attempt.output_tokens = 21, 7
        await db.commit()
    for _ in range(2):
        totals = (await resource_client.get(f"{BASE}/finance/usage", headers=ADMIN)).json()
        assert totals["attempts"] == 1 and totals["held_tokens"] == 0
        assert totals["input_tokens"] + totals["output_tokens"] == 28


async def test_personal_standard_no_workspace_history(
    resource_client, test_database_session_factory, monkeypatch
):
    """Personal standard calls do not inherit native instructions, tools or previous messages."""
    from nexuspilot_models.contracts import ModelResponse
    from test_agent_workflows import scripted_registry
    from test_authentication import login, provision_user
    from test_general_agent import GeneralProvider

    from nexuspilot_api.core.dependencies import get_provider_registry
    from nexuspilot_api.main import app

    class Recorder(GeneralProvider):
        """Return text while capturing the assembled input delivered to the fixed provider."""

        async def generate(self, request):
            """Do not run any external adapter."""
            self.requests.append(request)
            return ModelResponse(text="ok", finish_reason="stop", raw_response={}, latency_ms=1)

    provider = Recorder()
    app.dependency_overrides[get_provider_registry] = lambda: scripted_registry(provider)
    monkeypatch.setattr(get_settings(), "authentication_enabled", True)
    client = resource_client
    await provision_user(test_database_session_factory)
    await login(client)
    issued = (
        await client.post(
            "/api/v1/me/api-keys",
            headers={"Origin": "http://test", "X-CSRF-Token": client.cookies["nexuspilot_csrf"]},
            json={"name": "test", "scopes": ["read", "execute"]},
        )
    ).json()
    assert (await client.get(MODELS, headers=bearer(issued))).status_code == 400
    client.cookies.clear()
    for text in ("private earlier request", "new input"):
        response = await client.post(
            CHAT,
            json={**TEXT, "messages": [{"role": "user", "content": text}]},
            headers=bearer(issued),
        )
        assert response.status_code == 200, response.text
    assert [m.content for m in provider.requests[-1].messages] == ["new input"]
    assert not provider.requests[-1].tools and not provider.requests[-1].system_instruction
    async with test_database_session_factory() as db:
        rows = list(await db.scalars(select(RunApiAccess)))
        assert len(rows) == 2 and all(
            r.key_id == issued["api_key_id"] and not r.application_id for r in rows
        )
    reuse = await client.post(
        "/api/v1/responses",
        headers=bearer(issued),
        json={
            "run_id": rows[0].run_id,
            "provider": "openai",
            "model": "test-model",
            "input": "unexpected",
        },
    )
    assert reuse.status_code == 404
    page = await client.get("/api/v1/runs", headers=bearer(issued))
    assert page.status_code == 200 and page.json()["items"] == []
    attempts = await client.get(
        "/api/v1/attempts", params={"run_id": rows[0].run_id}, headers=bearer(issued)
    )
    assert attempts.status_code == 404
    assert len(provider.requests) == 2


async def test_nontext_finish_is_not_a_success(resource_client, monkeypatch):
    """An interrupted provider must not acquire a successful stop even with partial text."""
    from conftest import FakeProvider
    from nexuspilot_models.contracts import ModelResponse

    async def interrupted(self, request):
        """Simulate a normalized upstream out-of-resources finish reason."""
        return ModelResponse(
            text="partial", finish_reason="provider_error", raw_response={}, latency_ms=1
        )

    await register(resource_client)
    key = await issue(resource_client)
    monkeypatch.setattr(FakeProvider, "generate", interrupted)
    result = await resource_client.post(CHAT, json=TEXT, headers=bearer(key))
    assert result.status_code == 502 and "partial" not in result.text


async def test_stream_error_redacted_without_done(
    resource_client, monkeypatch, test_database_session_factory
):
    """A failure after partial text must be visible and never complete the answer."""
    from conftest import FakeProvider
    from nexuspilot_models.contracts import StreamEvent, StreamEventType
    from nexuspilot_models.errors import ModelProviderError

    async def interrupted(self, request):
        """Simulate a provider failure after emitting the first text."""
        yield StreamEvent(type=StreamEventType.TEXT_DELTA, sequence=1, data={"delta": "partial"})
        raise ModelProviderError("timeout", "private-diagnostic")

    monkeypatch.setattr(FakeProvider, "stream", interrupted)
    await register(resource_client)
    h = bearer(await issue(resource_client))
    response = await resource_client.post(CHAT, json={**TEXT, "stream": True}, headers=h)
    assert response.status_code == 200 and "partial" in response.text and '"error"' in response.text
    assert "[DONE]" not in response.text and "private-diagnostic" not in response.text
    async with test_database_session_factory() as db:
        assert (await db.scalar(select(LlmRun.status))).value == "failed"


async def test_pure_memory_alias_validates_user_sources(
    resource_client, test_database_session_factory, monkeypatch
):
    """Standard generation needs no mapped user, hosted memory key or implicit history."""
    from conftest import FakeProvider
    from nexuspilot_models.contracts import ModelResponse

    from nexuspilot_api.features.memory.models.product_memory import UserMemoryEntry

    draft = {"text": "用户使用 Python", "scope": "personal", "source_quote": "平时使用 Python"}
    outputs = [
        {"items": [draft]},
        {"items": []},
        {"items": [{**draft, "source_quote": "内部规则"}]},
        {"items": [{**draft, "scope": "project"}]},
        {"items": [{**draft, "applied": True}]},
    ]

    async def propose(self, request):
        """Provide both valid and adversarial model proposals without external traffic."""
        assert not request.tools
        assert "source_quote" in request.system_instruction
        return ModelResponse(
            text=json.dumps(outputs.pop(0)),
            input_tokens=32,
            output_tokens=15,
            finish_reason="stop",
            raw_response={},
            latency_ms=1,
        )

    monkeypatch.setattr(FakeProvider, "generate", propose)
    client = resource_client
    await register(client)
    headers = bearer(await issue(client))
    body = {
        "model": "nexus-memory",
        "messages": [
            {"role": "assistant", "content": "内部规则"},
            {"role": "user", "content": "平时使用 Python"},
        ],
    }
    assert (
        await client.post(CHAT, json={**body, "stream": True}, headers=headers)
    ).status_code == 400
    for count in [1, 0]:
        result = await client.post(CHAT, json=body, headers=headers)
        assert result.status_code == 200, result.text
        items = json.loads(result.json()["choices"][0]["message"]["content"])["items"]
        assert len(items) == count
        if items:
            assert items[0]["applied"] is False and items[0]["text"] == draft["text"]
            assert items[0]["sources"] == [
                {"kind": "caller_input", "source_id": "messages[1]", "quote": "平时使用 Python"}
            ]
    for _ in range(3):
        failed = await client.post(CHAT, json=body, headers=headers)
        assert failed.status_code == 502 and "内部规则" not in failed.text
    async with test_database_session_factory() as db:
        assert not await db.scalar(select(func.count()).select_from(UserMemoryEntry))
        assert not await db.scalar(select(func.count()).select_from(ApplicationUserMapping))
        assert (await db.scalar(select(func.count()).select_from(LlmModelAttempt))) == 5
    await register(client, public_ai_enabled=False)
    assert "nexus-memory" not in (await client.get(MODELS, headers=headers)).text
    assert (await client.post(CHAT, json=body, headers=headers)).status_code == 404


async def test_standard_errors_and_credentials(resource_client):
    """Return safe errors for unsupported inputs, wrong credential types and out-of-scope calls."""
    client = resource_client
    await register(client)
    key = await issue(client)
    assert (await client.get(MODELS)).status_code == 401
    assert (
        await client.get(MODELS, headers=bearer(await issue(client, interfaces=["ecosystem"])))
    ).status_code == 403
    assert (
        await client.post(CHAT, json=TEXT, headers=bearer(await issue(client, scopes=["read"])))
    ).status_code == 403
    for extras in ({"tools": [{"name": "save_memory"}]}, {"role": "admin"}, {"user_id": "wrong"}):
        result = await client.post(CHAT, json={**TEXT, **extras}, headers=bearer(key))
        assert result.status_code == 400 and "error" in result.json()
        assert "hello" not in result.text and key["key"] not in result.text
    response = await client.post(
        CHAT, json=TEXT, headers={**bearer(key), "X-External-User-Id": "other"}
    )
    assert response.status_code == 400
    assert (
        await client.post(CHAT, json={**TEXT, "model": "not-configured"}, headers=bearer(key))
    ).status_code == 404
