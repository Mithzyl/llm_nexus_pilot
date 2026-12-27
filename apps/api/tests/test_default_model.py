"""Offline verification of one platform target, immutable execution and bounded provider waits."""

import asyncio

import httpx
import pytest
from conftest import FakeProvider, fake_price_catalog, fake_provider_registry
from nexuspilot_models.contracts import ProviderName, StreamEvent, StreamEventType
from nexuspilot_models.providers.common import preserve_stream_usage
from nexuspilot_models.providers.openai import OpenAIResponsesProvider
from nexuspilot_models.registry import ProviderRegistry
from nexuspilot_models.transport import HttpTransport
from sqlalchemy import select
from test_agent_workflows import (
    register_default_agent_test_model,  # noqa: F401
    registered_agent_test_model,
    scripted_registry,
)
from test_api import create_test_run
from test_general_agent import GeneralProvider, general_model_catalog, general_payload  # noqa: F401
from test_platform_access import (
    ADMIN,
    BASE,
    RUNS,
    isolated_app_policy,  # noqa: F401
    issue,
    register,
    service_headers,
)
from test_standard_ai import CHAT, MODELS, TEXT, bearer

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.core.dependencies import get_provider_registry
from nexuspilot_api.main import app
from nexuspilot_api.models import LlmAgentWorkflowExecution, LlmModelAttempt, LlmRun


@pytest.fixture(autouse=True)
def isolated_default(monkeypatch):
    """Do not let a local operator's model selection affect this synthetic catalog."""
    monkeypatch.setattr(get_settings(), "default_model", None)
    monkeypatch.setattr(get_settings(), "default_model_pool", None)


async def onboard(client):
    """Register a synthetic application without choosing any supplier."""
    policy = await client.put(f"{BASE}/finance/access", json={}, headers=ADMIN)
    assert policy.status_code == 200, policy.text
    assert policy.json()["models"] == ["default"]
    return await issue(client)


async def test_missing_local_vocabulary_fails_before_provider(
    resource_client, test_database_session_factory, monkeypatch, tmp_path
):
    """A cold or cleared cache must not start a synchronous download on the event loop."""
    from nexuspilot_api.services import tool_context

    def unexpected_load(*args):
        """Fail the test instead of allowing the library to fetch an absent vocabulary."""
        pytest.fail("Missing vocabulary must not invoke the network-capable loader")

    await register(resource_client, token_limit=10000)
    headers = bearer(await issue(resource_client))
    monkeypatch.setenv("TIKTOKEN_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(tool_context.tiktoken, "get_encoding", unexpected_load)
    tool_context._encoding.cache_clear()
    response = await resource_client.post(CHAT, headers=headers, json=TEXT)
    assert response.status_code == 503 and "tokenizer_unavailable" in response.text
    async with test_database_session_factory() as db:
        assert await db.scalar(select(LlmModelAttempt)) is None
        assert (await db.scalar(select(LlmRun.status))).value == "failed"


async def test_standard_logical_model_only(resource_client, test_database_session_factory):
    """Expose auto with the default grant, echo it and never forward an alias to a provider."""
    client = resource_client
    headers = bearer(await onboard(client))
    catalog = (await client.get(MODELS, headers=headers)).json()["data"]
    assert {m["id"] for m in catalog} == {"default", "auto", "nexus-chat", "nexus-memory"}
    for request in (
        {"messages": TEXT["messages"]},
        {**TEXT, "model": "default"},
        {**TEXT, "model": "auto"},
        TEXT,
    ):
        response = await client.post(CHAT, headers=headers, json=request)
        assert response.status_code == 200, response.text
        assert response.json()["model"] == request.get("model", "default")
    denied = await client.post(CHAT, headers=headers, json={**TEXT, "model": "openai/test-model"})
    assert denied.status_code == 404
    async with test_database_session_factory() as db:
        attempts = (await db.execute(select(LlmModelAttempt.provider, LlmModelAttempt.model))).all()
        assert attempts == [("openai", "test-model")] * 4


async def test_two_legacy_orders_use_one_platform_choice(
    resource_client, test_database_session_factory, monkeypatch
):
    """Two healthy targets and opposing allowlists must not create two different defaults."""
    async with test_database_session_factory() as db:
        db.add(registered_agent_test_model("another"))
        await db.commit()
    catalog = await resource_client.post(
        "/api/v1/internal/model-catalog-versions",
        headers=ADMIN,
        json={
            "provider": "openai",
            "model": "another",
            "catalog_version": "second-test",
            "source": "fixture",
            "context_window": 131072,
            "supports_streaming": True,
            "tokenizer_name": "utf8_bytes_upper_bound",
            "tokenizer_version": "v1",
        },
    )
    assert catalog.status_code == 200, catalog.text
    registry = ProviderRegistry()
    registry.register(
        ProviderName.OPENAI, FakeProvider(), allowed_models=frozenset({"another", "test-model"})
    )
    app.dependency_overrides[get_provider_registry] = lambda: registry
    monkeypatch.setattr(get_settings(), "default_model", "openai/test-model")
    names = ["openai/another", "openai/test-model"]
    for app_id, models in (("finance", names), ("retail", names[::-1])):
        await register(resource_client, name=app_id, models=models)
        headers = bearer(await issue(resource_client, name=app_id))
        result = await resource_client.post(CHAT, headers=headers, json=TEXT)
        assert result.json()["choices"][0]["message"]["content"] == "answer for test-model"
        explicit = await resource_client.post(
            CHAT, headers=headers, json={**TEXT, "model": names[0]}
        )
        assert explicit.json()["choices"][0]["message"]["content"] == "answer for another"


async def test_unavailable_platform_target_never_promotes_another(
    resource_client, test_database_session_factory, monkeypatch
):
    """Registry outages must not select another healthy model, including via a legacy alias."""
    client = resource_client
    async with test_database_session_factory() as db:
        db.add(registered_agent_test_model("a-unavailable"))
        await db.commit()
    await register(client, models=["openai/test-model", "openai/a-unavailable"])
    headers = bearer(await issue(client))
    names = [m["id"] for m in (await client.get(MODELS, headers=headers)).json()["data"]]
    assert names == ["openai/test-model"]
    for alias in ("nexus-chat", "default", "auto", "nexus-memory"):
        failure = await client.post(CHAT, headers=headers, json={**TEXT, "model": alias})
        assert failure.status_code == 503 and "unavailable" in failure.text
    async with test_database_session_factory() as db:
        assert await db.scalar(select(LlmModelAttempt)) is None
    monkeypatch.setattr(get_settings(), "default_model", "openai/test-model")
    assert (await client.post(CHAT, headers=headers, json=TEXT)).status_code == 200


async def test_legacy_restrictions_are_not_a_routing_order(resource_client):
    """A policy update must not silently widen existing access or bypass it through default."""
    client = resource_client
    await register(client, models=["openai/other"])
    headers = bearer(await issue(client))
    kept = await client.put(f"{BASE}/finance/access", headers=ADMIN, json={"token_limit": 5000})
    assert kept.json()["models"] == ["openai/other"]
    for alias in ("default", "auto"):
        denied = await client.post(CHAT, headers=headers, json={**TEXT, "model": alias})
        assert denied.status_code == 403
    mixed = await client.put(
        f"{BASE}/finance/access", headers=ADMIN, json={"models": ["default", "openai/other"]}
    )
    assert mixed.status_code == 422
    await register(client, models=["default"])
    assert (await client.post(CHAT, headers=headers, json=TEXT)).status_code == 200


@pytest.mark.parametrize("policy", ["never", "always", "on_verification_failure"])
async def test_app_default_agent_honors_review_and_replay(
    resource_client, test_database_session_factory, monkeypatch, policy
):
    """An unbound App needs no supplier names; saved bindings survive a default change."""
    provider = GeneralProvider()
    app.dependency_overrides[get_provider_registry] = lambda: scripted_registry(provider)
    client = resource_client
    headers = service_headers(await onboard(client))
    run = await client.post(RUNS, headers=headers, json={"user_request": "hello"})
    assert run.status_code == 201, run.text
    path = f"{RUNS}/{run.json()['run_id']}/agent-workflows"
    body = general_payload(policy)
    body.pop("role_bindings")
    if policy == "always":
        body["model"] = "default"
    if policy == "on_verification_failure":
        body["role_bindings"] = {r: {"model": "default"} for r in ("controller", "reviewer")}
    response = await client.post(path, headers=headers, json=body)
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "completed", response.text
    assert len(provider.requests) == (2 if policy == "always" else 1)
    assert all(r.provider.value == "openai" and r.model == "test-model" for r in provider.requests)
    async with test_database_session_factory() as db:
        row = await db.scalar(select(LlmAgentWorkflowExecution))
        roles = row.role_bindings_json
        assert set(roles) == ({"controller"} if policy == "never" else {"controller", "reviewer"})
        assert all(binding["model"] == "test-model" for binding in roles.values())
        assert row.request_json["role_bindings"] == roles
    monkeypatch.setattr(get_settings(), "default_model", "openai/unavailable")
    replay = await client.post(path, headers=headers, json=body)
    assert (
        replay.status_code == 200
        and replay.json()["final_output"] == response.json()["final_output"]
    )
    assert len(provider.requests) == (2 if policy == "always" else 1)


@pytest.mark.parametrize("withdraw", [False, True])
async def test_worker_honors_pinned_default_and_rechecks_access(
    resource_client, test_database_session_factory, monkeypatch, withdraw
):
    """A Worker keeps its admitted target across configuration changes, not revocation."""
    from nexuspilot_api.features.agent_runtime.services.workflow_ownership import claim_workflow
    from nexuspilot_api.features.agent_runtime.services.workflow_worker import execute_claim

    monkeypatch.setattr(get_settings(), "workflow_execution_backend", "worker")
    headers = service_headers(await onboard(resource_client))
    run = await resource_client.post(RUNS, headers=headers, json={"user_request": "hello"})
    path = f"{RUNS}/{run.json()['run_id']}/agent-workflows"
    body = general_payload()
    body.pop("role_bindings")
    accepted = await resource_client.post(path, headers=headers, json=body)
    assert accepted.json()["status"] == "pending"
    workflow_id = accepted.json()["workflow_execution_id"]
    monkeypatch.setattr(get_settings(), "default_model", "openai/another")
    if withdraw:
        await register(resource_client, models=["openai/another"])
    claim = await claim_workflow(test_database_session_factory, workflow_id, "local-test-worker")
    assert claim is not None
    provider = GeneralProvider()
    await execute_claim(
        test_database_session_factory,
        test_database_session_factory.kw["info"]["body_storage"],
        scripted_registry(provider),
        fake_price_catalog(),
        claim,
    )
    async with test_database_session_factory() as db:
        workflow = await db.get(LlmAgentWorkflowExecution, workflow_id)
        assert workflow.status.value == ("failed" if withdraw else "completed")
    assert [r.model for r in provider.requests] == ([] if withdraw else ["test-model"])


@pytest.mark.parametrize("alias", ["default", "auto"])
def test_explicit_gateway_model_named_default_remains_a_physical_pair(alias):
    """Unqualified aliases are logical; a gateway can also have a literal model of either name."""
    from pydantic import ValidationError

    from nexuspilot_api.schemas.responses import ResponsesRequest

    body = {"run_id": "local", "input": "hello"}
    assert ResponsesRequest(**body, model=alias).model == "default"
    physical = ResponsesRequest(**body, provider="openai_compatible", model=alias)
    assert physical.to_model_request().provider == ProviderName.OPENAI_COMPATIBLE
    assert physical.to_model_request().model == alias
    for unpaired in ({"provider": "openai"}, {"model": "other"}):
        with pytest.raises(ValidationError):
            ResponsesRequest(**body, **unpaired)


async def test_workspace_default_and_unavailable_target(client, monkeypatch):
    """Workspace responses and the model picker should agree without a provider parameter."""
    directory = await client.get("/api/v1/models")
    assert directory.json()[0]["is_default"] is True
    run = await create_test_run(client)
    body = {"run_id": run["run_id"], "model": "default", "input": "hello"}
    result = await client.post("/api/v1/responses", json=body)
    assert result.status_code == 200 and result.json()["model"] == "test-model"
    monkeypatch.setattr(get_settings(), "default_model", "openai/missing")
    missing = await client.post(
        "/api/v1/responses", json={**body, "run_id": (await create_test_run(client))["run_id"]}
    )
    assert missing.status_code == 503
    assert not (await client.get("/api/v1/models")).json()[0]["is_default"]


async def test_missing_target_does_not_leave_pending_app_run(
    resource_client, test_database_session_factory, monkeypatch
):
    """A failed admission on a newly created App Run must not invite endless polling."""
    headers = service_headers(await onboard(resource_client))
    run = await resource_client.post(RUNS, headers=headers, json={"user_request": "hello"})
    run_id = run.json()["run_id"]
    body = general_payload()
    body.pop("role_bindings")
    monkeypatch.setattr(get_settings(), "default_model", "openai/missing")
    response = await resource_client.post(
        f"{RUNS}/{run_id}/agent-workflows", headers=headers, json=body
    )
    assert response.status_code == 503
    async with test_database_session_factory() as db:
        failed = await db.get(LlmRun, run_id)
        assert failed.status.value == "failed" and failed.completed_at
        assert await db.scalar(select(LlmAgentWorkflowExecution)) is None
        assert await db.scalar(select(LlmModelAttempt)) is None


async def test_openai_adapter_with_no_http_response_ends_app_workflow(
    resource_client, test_database_session_factory, monkeypatch
):
    """Exercise the real adapter against an in-process stalled HTTP transport, never a network."""
    requests = []
    closed = asyncio.Event()

    async def stall(request):
        """Never return headers; record when Nexus actually stops waiting on the transport."""
        requests.append(request.url.path)
        try:
            await asyncio.Event().wait()
        finally:
            closed.set()

    headers = service_headers(await onboard(resource_client))
    run = await resource_client.post(RUNS, headers=headers, json={"user_request": "hello"})
    path = f"{RUNS}/{run.json()['run_id']}/agent-workflows"
    payload = general_payload()
    payload.pop("role_bindings")
    monkeypatch.setattr(get_settings(), "model_idle_timeout_seconds", 0.1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(stall)) as http:
        registry = ProviderRegistry()
        registry.register(
            ProviderName.OPENAI,
            OpenAIResponsesProvider(
                HttpTransport(http), base_url="https://mock.invalid/v1", api_key="fixture"
            ),
            allowed_models=frozenset({"test-model"}),
        )
        app.dependency_overrides[get_provider_registry] = lambda: registry
        result = await asyncio.wait_for(
            resource_client.post(path, headers=headers, json=payload), 3
        )
        assert closed.is_set() and requests == ["/v1/responses"]
        assert result.json()["status"] in {"failed", "outcome_unknown"}, result.text
        assert result.json()["final_output"] is None
    async with test_database_session_factory() as db:
        assert (await db.scalar(select(LlmRun.status))).value == "failed"
        assert (await db.scalar(select(LlmModelAttempt.status))).value == "timed_out"


async def test_quick_submission_keeps_physical_model_on_retry(
    client, test_database_session_factory, monkeypatch
):
    """A queued turn remembers its selected model but compares the original logical input."""
    from nexuspilot_api.core.errors import ResourceConflictError
    from nexuspilot_api.schemas.responses import ResponsesRequest
    from nexuspilot_api.schemas.sessions import MessageCreate
    from nexuspilot_api.services.quick_response_submission import (
        accept_quick_response,
        read_request,
    )
    from nexuspilot_api.services.quick_response_worker import execute_quick_response
    from nexuspilot_api.services.session_service import create_message

    run = await create_test_run(client)
    async with test_database_session_factory() as db:
        stored = await db.get(LlmRun, run["run_id"])
        message = await create_message(
            db,
            stored.session_id,
            MessageCreate(run_id=stored.run_id, role="user", content_text="hello"),
        )
        payload = ResponsesRequest(
            run_id=stored.run_id,
            current_user_message_id=message.message_id,
            input="hello",
            model="default",
            stream=True,
            idempotency_key="default-quick-submission",
        )
        args = (db, db.body_storage, stored.user_id)
        first = await accept_quick_response(*args, payload, registry=fake_provider_registry())
        saved = await read_request(db.body_storage, first.request_uri)
        assert saved["provider"] == "openai" and saved["model"] == "test-model"
        monkeypatch.setattr(get_settings(), "default_model", "openai/missing")
        again = await accept_quick_response(*args, payload, registry=fake_provider_registry())
        assert first.response_execution_id == again.response_execution_id
        with pytest.raises(ResourceConflictError):
            await accept_quick_response(*args, payload.model_copy(update={"input": "changed"}))
        execution_id = first.response_execution_id
        storage = db.body_storage
    consumer = (
        test_database_session_factory,
        storage,
        fake_provider_registry(),
        fake_price_catalog(),
        execution_id,
    )
    assert await execute_quick_response(*consumer)
    assert not await execute_quick_response(*consumer)
    async with test_database_session_factory() as db:
        assert (await db.get(LlmRun, run["run_id"])).status.value == "completed"
        assert list(await db.scalars(select(LlmModelAttempt.model))) == ["test-model"]


async def test_stream_lasting_longer_than_one_idle_window_completes(resource_client, monkeypatch):
    """A progressing stream must not reintroduce a fixed total duration for standard chat."""
    original = FakeProvider.stream

    async def slow_stream(self, request):
        """Return one continuous response in chunks, each comfortably inside the idle budget."""
        async for event in original(self, request):
            if event.type != StreamEventType.TEXT_DELTA:
                yield event
                continue
            for i, text in enumerate(("str", "eam", "ed", " ans", "wer")):
                await asyncio.sleep(0.04)
                yield StreamEvent(
                    type=StreamEventType.TEXT_DELTA, sequence=2 + i, data={"delta": text}
                )

    monkeypatch.setattr(FakeProvider, "stream", slow_stream)
    monkeypatch.setattr(get_settings(), "model_idle_timeout_seconds", 0.14)
    response = await resource_client.post(
        CHAT, headers=bearer(await onboard(resource_client)), json={**TEXT, "stream": True}
    )
    assert response.status_code == 200 and response.text.endswith("data: [DONE]\n\n")


async def test_collected_adapter_renews_wait_on_private_stream_progress(
    resource_client, monkeypatch
):
    """Collected generation, like Strata, can observe real progress before returning one answer."""
    original = FakeProvider.generate

    @preserve_stream_usage
    async def progress(request):
        """Use the provider SDK's real evidence hook for private incremental output."""
        for seq in range(1, 6):
            await asyncio.sleep(0.04)
            yield StreamEvent(
                type=StreamEventType.REASONING_RAW_DELTA, sequence=seq, data={"delta": "work"}
            )

    async def collect(self, request):
        """Do not expose any partial or reasoning text to the calling application."""
        async for _ in progress(request):
            pass
        return await original(self, request)

    monkeypatch.setattr(FakeProvider, "generate", collect)
    monkeypatch.setattr(get_settings(), "model_idle_timeout_seconds", 0.14)
    response = await resource_client.post(
        CHAT, headers=bearer(await onboard(resource_client)), json=TEXT
    )
    assert response.status_code == 200 and "work" not in response.text


@pytest.mark.parametrize("kind", ["plain", "empty_stream", "heartbeat", "partial"])
async def test_idle_provider_stops_and_finalizes(
    resource_client, test_database_session_factory, monkeypatch, kind
):
    """No generated output, or heartbeats alone, must not leave a provider call running."""
    calls = []

    async def no_reply(self, request):
        """Simulate a blocked non-streaming upstream without network access."""
        calls.append(request.model)
        await asyncio.Event().wait()

    async def stalled_stream(self, request):
        """Optionally emit text or empty frames, but never an upstream completion."""
        calls.append(request.model)
        if kind == "partial":
            yield StreamEvent(type=StreamEventType.TEXT_DELTA, sequence=1, data={"delta": "part"})
        if kind == "heartbeat":
            while True:
                await asyncio.sleep(0.01)
                yield StreamEvent(type=StreamEventType.TEXT_DELTA, sequence=2, data={"delta": ""})
        await asyncio.Event().wait()

    monkeypatch.setattr(FakeProvider, "generate", no_reply)
    monkeypatch.setattr(FakeProvider, "stream", stalled_stream)
    monkeypatch.setattr(get_settings(), "model_idle_timeout_seconds", 0.08)
    await register(resource_client)
    headers = bearer(await issue(resource_client))
    response = await asyncio.wait_for(
        resource_client.post(CHAT, headers=headers, json={**TEXT, "stream": kind != "plain"}), 2
    )
    if kind == "partial":
        assert (
            response.status_code == 200
            and "part" in response.text
            and "[DONE]" not in response.text
        )
    else:
        assert response.status_code == 504, response.text
    assert "timeout" in response.text and calls == ["test-model"]
    async with test_database_session_factory() as db:
        assert (await db.scalar(select(LlmRun.status))).value == "failed"
        assert (await db.scalar(select(LlmModelAttempt.status))).value == "timed_out"
