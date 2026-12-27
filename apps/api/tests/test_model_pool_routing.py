"""Exercise routing through the actual local HTTP entry points, with no provider network."""

import asyncio
import json
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from conftest import FakeProvider
from nexuspilot_models.contracts import ProviderName, StreamEvent, StreamEventType
from nexuspilot_models.pricing import ModelPrice, PriceCatalog
from nexuspilot_models.providers.openai import OpenAIResponsesProvider
from nexuspilot_models.registry import ProviderRegistry
from nexuspilot_models.transport import HttpTransport
from sqlalchemy import select, update
from test_agent_workflows import registered_agent_test_model
from test_general_agent import GeneralProvider, general_payload
from test_model_pools import CATALOG, DETAIL, POOL, POOLS
from test_platform_access import (  # noqa: F401
    ADMIN,
    RUNS,
    isolated_app_policy,
    issue,
    register,
    service_headers,
)
from test_standard_ai import CHAT, MODELS, TEXT, bearer

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.core.dependencies import get_price_catalog, get_provider_registry
from nexuspilot_api.features.identity.services.application_usage import application_usage
from nexuspilot_api.main import app
from nexuspilot_api.models import LlmModelAttempt, LlmModelToolCall, LlmRun
from nexuspilot_api.models.base import utc_now


class RoutedProvider(FakeProvider):
    """Use the actual HTTP codecs for injected failures and scripted successes otherwise."""

    def __init__(self, http):
        """Collect actual generation boundaries, independently of HTTP attempt counts."""
        self.calls = []
        self.sends = 0
        self.fault = None
        self.waiting = asyncio.Event()
        self.release = asyncio.Event()
        self.agent = GeneralProvider(tool=True)
        self.http_provider = OpenAIResponsesProvider(
            HttpTransport(http, max_retries=2, backoff_seconds=0),
            base_url="https://fixture.invalid/v1",
            api_key="dummy",
        )

    async def respond(self, request):
        """Handle only the local failure branch; no network transport is installed."""
        self.sends += 1
        if self.fault in {"connect", "both"}:
            raise httpx.ConnectError("no connection", request=request)
        if self.fault == "timeout":
            raise httpx.ReadTimeout("response unknown", request=request)
        if self.fault == "wait":
            self.waiting.set()
            await self.release.wait()
            raise httpx.ConnectError("no connection", request=request)
        return httpx.Response(self.fault, json={"error": {"message": "private upstream text"}})

    async def generate(self, request):
        """Emit normal text unless the selected target has a simulated failure."""
        self.calls.append(request.model)
        if self.fault and (request.model == "primary" or self.fault == "both"):
            return await self.http_provider.generate(request)
        if request.metadata.get("agent_role"):
            return await self.agent.generate(request)
        return await super().generate(request)

    async def stream(self, request):
        """Simulate actual stream failures, including partial output and tool turns."""
        self.calls.append(request.model)
        after_tool = any(m.role.value == "tool" for m in request.messages)
        if self.fault == "after_tool" and after_tool:
            self.fault = "connect"
        if self.fault == "partial":
            yield StreamEvent(type=StreamEventType.TEXT_DELTA, sequence=1, data={"delta": "part"})
            self.fault = "connect"
        if self.fault and self.fault != "after_tool" and request.model == "primary":
            async for event in self.http_provider.stream(request):
                yield event
            return
        if request.metadata.get("agent_role"):
            response = await self.agent.generate(request)
        else:
            response = await super().generate(request)
        yield StreamEvent(
            type=StreamEventType.COMPLETED,
            sequence=1,
            data={"response": response.model_dump(mode="json")},
        )


@pytest.fixture
async def pool(client, test_database_session_factory, monkeypatch):
    """Create a higher priority target different from the static default on isolated SQLite."""

    async def http_response(request):
        """Forward injected faults into the in-process transport only."""
        return await provider.respond(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(http_response)) as http:
        provider = RoutedProvider(http)
        registry = ProviderRegistry()
        registry.register(
            ProviderName.OPENAI, provider, allowed_models=frozenset({"primary", "backup"})
        )
        app.dependency_overrides[get_provider_registry] = lambda: registry
        app.dependency_overrides[get_price_catalog] = lambda: PriceCatalog(
            {
                (ProviderName.OPENAI, name): ModelPrice(Decimal("1"), Decimal("2"))
                for name in ("primary", "backup")
            }
        )
        settings = get_settings()
        monkeypatch.setattr(settings, "default_model", "openai/backup")
        monkeypatch.setattr(settings, "default_model_pool", "work")
        monkeypatch.setattr(settings, "model_pool_allowed_providers", ["openai"])
        members = []
        for name, priority in (("backup", 20), ("primary", 10)):
            async with test_database_session_factory() as db:
                row = registered_agent_test_model(name)
                db.add(row)
                await db.commit()
                members.append(
                    {"model_id": row.model_id, "priority": priority, "max_concurrency": 1}
                )
            response = await client.post(
                CATALOG,
                headers=ADMIN,
                json={
                    "provider": "openai",
                    "model": name,
                    "catalog_version": name,
                    "source": "fixture",
                    "context_window": 131072,
                    "supports_tools": True,
                    "supports_streaming": True,
                    "supports_structured_output": name == "backup",
                    "tokenizer_name": "utf8_bytes_upper_bound",
                    "tokenizer_version": "v1",
                },
            )
            assert response.status_code == 200, response.text
        response = await client.post(
            POOLS, headers=ADMIN, json={**POOL, "enabled": True, "members": members}
        )
        assert response.status_code == 201, response.text
        yield provider


async def default_key(client, **overrides):
    """Onboard an App with a logical grant unless an explicit restriction is under test."""
    await register(client, **{"models": ["default"], **overrides})
    return await issue(client)


async def test_priority_permissions_and_explicit_model(resource_client, pool, monkeypatch):
    """Pool order applies only to aliases and cannot expand either egress or an App allowlist."""
    client = resource_client
    headers = bearer(await default_key(client))
    response = await client.post(CHAT, headers=headers, json=TEXT)
    assert response.status_code == 200 and pool.calls == ["primary"], response.text
    explicit = {**TEXT, "model": "openai/backup"}
    assert (await client.post(CHAT, headers=headers, json=explicit)).status_code == 404
    await register(client, models=["openai/backup"])
    assert (await client.post(CHAT, headers=headers, json=TEXT)).status_code == 200
    assert pool.calls == ["primary", "backup"]
    monkeypatch.setattr(get_settings(), "model_pool_allowed_providers", ["deepseek"])
    assert (await client.post(CHAT, headers=headers, json=TEXT)).status_code == 503
    assert (await client.post(CHAT, headers=headers, json=explicit)).status_code == 200
    assert pool.calls == ["primary", "backup", "backup"]


@pytest.mark.parametrize(("fault", "stream"), [("connect", False), (429, True)])
async def test_rejected_request_switches_once_and_cools_down(
    resource_client, pool, test_database_session_factory, fault, stream
):
    """Keep one charged generation and echo auto through a safe switch in JSON and SSE."""
    client = resource_client
    headers = bearer(await default_key(client, token_limit=5000))
    pool.fault = fault
    result = await client.post(
        CHAT, headers=headers, json={**TEXT, "model": "auto", "stream": stream}
    )
    assert result.status_code == 200 and "answer for backup" in result.text, result.text
    if stream:
        frames = [
            json.loads(line[6:])
            for line in result.text.splitlines()
            if line.startswith("data: ") and line != "data: [DONE]"
        ]
        assert frames and all(chunk["model"] == "auto" for chunk in frames)
    else:
        assert result.json()["model"] == "auto"
    assert pool.calls == ["primary", "backup"] and pool.sends == 1
    assert "private upstream text" not in result.text
    async with test_database_session_factory() as db:
        attempts = list(
            await db.scalars(select(LlmModelAttempt).order_by(LlmModelAttempt.started_at))
        )
        assert [a.status.value for a in attempts] == ["failed", "completed"]
        assert attempts[0].run_id == attempts[1].run_id
        assert attempts[0].input_tokens == attempts[0].output_tokens == 0
        usage = await application_usage(db, "finance")
        assert usage["held_tokens"] == usage["unconfirmed_attempts"] == 0
        assert (usage["input_tokens"], usage["output_tokens"]) == (100, 20)
    pool.fault = None
    assert (await client.post(CHAT, headers=headers, json=TEXT)).status_code == 200
    assert pool.calls[-1] == "backup"
    async with test_database_session_factory() as db:
        await db.execute(
            update(LlmModelAttempt)
            .where(LlmModelAttempt.model == "primary")
            .values(completed_at=utc_now() - timedelta(seconds=61))
        )
        await db.commit()
    assert (await client.post(CHAT, headers=headers, json=TEXT)).status_code == 200
    assert pool.calls == ["primary", "backup", "backup", "primary"]


@pytest.mark.parametrize(("fault", "stream"), [("timeout", False), (503, True), ("partial", True)])
async def test_no_replay_if_dispatch_or_billing_is_uncertain(
    resource_client, pool, test_database_session_factory, fault, stream
):
    """A read timeout, proxy error or output delta may follow paid work, even before headers."""
    headers = bearer(await default_key(resource_client, token_limit=10000))
    pool.fault = fault
    response = await resource_client.post(CHAT, headers=headers, json={**TEXT, "stream": stream})
    if fault == "partial":
        assert "part" in response.text and "[DONE]" not in response.text
    else:
        assert response.status_code >= 500
    assert pool.calls == ["primary"] and pool.sends == 1
    async with test_database_session_factory() as db:
        usage = await application_usage(db, "finance")
        assert usage["unconfirmed_attempts"] == 1 and usage["held_tokens"] > 0
        assert (await db.scalar(select(LlmRun.status))).value == "failed"


async def test_disabled_pool_never_uses_static_target(resource_client, pool):
    """A disabled pool hides logical models and cannot redirect content to another provider."""
    headers = bearer(await default_key(resource_client))
    disabled = await resource_client.patch(
        DETAIL, headers=ADMIN, json={"expected_version": 1, "enabled": False}
    )
    assert disabled.status_code == 200
    assert (await resource_client.get(MODELS, headers=headers)).json()["data"] == []
    assert (await resource_client.post(CHAT, headers=headers, json=TEXT)).status_code == 503
    assert not pool.calls


@pytest.mark.parametrize("fault", ["connect", "after_tool"])
async def test_agent_never_replays_a_tool_or_a_replayed_run(
    client, pool, test_database_session_factory, fault
):
    """Fail before the first generation or after the first tool and verify exactly one tool fact."""
    from test_api import create_test_run

    pool.fault = fault
    run = await create_test_run(client)
    path = f"/api/v1/runs/{run['run_id']}/agent-workflows"
    body = general_payload(
        role_bindings={"controller": {"model": "default", "max_output_tokens": 4096}}
    )
    first = await client.post(path, json=body)
    assert first.status_code == 201, first.text
    expected = ["primary", "backup", "backup"] if fault == "connect" else ["primary", "primary"]
    assert pool.calls == expected, first.json().get("error")
    assert first.json()["status"] == ("completed" if fault == "connect" else "failed")
    assert first.json()["aggregate_usage"]["tool_call_count"] == 1
    replayed = await client.post(path, json=body)
    assert replayed.status_code == 200 and pool.calls == expected
    async with test_database_session_factory() as db:
        assert len(list(await db.scalars(select(LlmModelToolCall)))) == 1


@pytest.mark.parametrize("per_role", [False, True])
async def test_app_agent_grant_moves_only_on_verified_rejection(
    resource_client, pool, test_database_session_factory, per_role
):
    """Resolve both auto forms and replay as default without re-executing a model or reviewer."""
    from nexuspilot_api.features.identity.models.platform_access import RunApiAccess
    from nexuspilot_api.models import LlmAgentWorkflowExecution

    pool.fault = 401
    pool.agent.tool = False
    headers = service_headers(await default_key(resource_client))
    run = await resource_client.post(RUNS, headers=headers, json={"user_request": "hello"})
    run_id = run.json()["run_id"]
    body = general_payload("always")
    body.pop("role_bindings")
    if per_role:
        body["role_bindings"] = {r: {"model": "auto"} for r in ("controller", "reviewer")}
    else:
        body["model"] = "auto"
    result = await resource_client.post(
        f"{RUNS}/{run_id}/agent-workflows", headers=headers, json=body
    )
    assert result.status_code == 201 and result.json()["status"] == "completed", result.text[:600]
    if per_role:
        body["role_bindings"] = {r: {"model": "default"} for r in ("controller", "reviewer")}
    else:
        body["model"] = "default"
    replay = await resource_client.post(
        f"{RUNS}/{run_id}/agent-workflows", headers=headers, json=body
    )
    assert replay.status_code == 200
    assert replay.json()["workflow_execution_id"] == result.json()["workflow_execution_id"]
    assert pool.calls == ["primary", "backup", "backup"]
    async with test_database_session_factory() as db:
        row = await db.scalar(select(LlmAgentWorkflowExecution))
        assert all(b["model"] == "backup" for b in row.role_bindings_json.values())
        assert (await db.get(RunApiAccess, run_id)).models == ["default", "openai/backup"]


@pytest.mark.parametrize("review", ["never", "always"])
async def test_legacy_app_omits_model_keeps_limits_and_replays(
    resource_client, pool, test_database_session_factory, monkeypatch, review
):
    """Controller limits must preserve required reviewers and survive a changed App config."""
    from pydantic import SecretStr

    from nexuspilot_api.models import LlmAgentWorkflowExecution, LlmRunModelRoute

    client = resource_client
    pool.agent.tool = False
    key = "fixture-inbound-" + "a" * 32
    headers = service_headers({"key": key}, name="personal_assistant")
    controller = {"model": "auto", "timeout_seconds": 300, "max_output_tokens": 8000}
    config = {
        "personal_assistant": {
            "inbound_key": key,
            "capabilities": ["memory.generate"],
            "workflow_role_bindings": {"controller": controller},
        }
    }
    monkeypatch.setattr(get_settings(), "app_tools_json", SecretStr(json.dumps(config)))
    run = await client.post(RUNS, headers=headers, json={"user_request": "hello"})
    assert run.status_code == 201, run.text
    run_id = run.json()["run_id"]
    path = f"{RUNS}/{run_id}/agent-workflows"
    body = general_payload(review)
    body.pop("role_bindings")
    first = await client.post(path, headers=headers, json=body)
    assert first.status_code == 201, first.text[:300]
    async with test_database_session_factory() as db:
        row = await db.get(LlmAgentWorkflowExecution, first.json()["workflow_execution_id"])
        assert ("reviewer" in row.role_bindings_json) == (review == "always")
        binding = row.role_bindings_json["controller"]
        assert (binding["model"], binding["timeout_seconds"], binding["max_output_tokens"]) == (
            "primary",
            300,
            8000,
        )
        assert (await db.get(LlmRunModelRoute, run_id)).target == "openai/primary"
    controller["timeout_seconds"] = 70
    monkeypatch.setattr(get_settings(), "app_tools_json", SecretStr(json.dumps(config)))
    replay = await client.post(path, headers=headers, json=body)
    assert replay.status_code == 200, replay.text[:300]
    assert replay.json()["workflow_execution_id"] == first.json()["workflow_execution_id"]
    mismatch = await client.post(path, headers=headers, json={**body, "max_model_calls": 17})
    assert mismatch.status_code == 409
    assert pool.calls == ["primary"] * (2 if review == "always" else 1)


async def test_quick_worker_resumes_actual_target_and_replays_no_dispatch(
    client, pool, test_database_session_factory
):
    """An auto submission replayed as default keeps its original execution after failover."""
    from test_api import create_test_run

    from nexuspilot_api.models import LlmRunModelRoute
    from nexuspilot_api.schemas.responses import ResponsesRequest
    from nexuspilot_api.schemas.sessions import MessageCreate
    from nexuspilot_api.services.quick_response_submission import accept_quick_response
    from nexuspilot_api.services.quick_response_worker import execute_quick_response
    from nexuspilot_api.services.session_service import create_message

    pool.fault = "connect"
    run = await create_test_run(client)
    registry = app.dependency_overrides[get_provider_registry]()
    async with test_database_session_factory() as db:
        storage = db.body_storage
        message = await create_message(
            db,
            run["session_id"],
            MessageCreate(run_id=run["run_id"], role="user", content_text="hello"),
        )
        payload = ResponsesRequest(
            run_id=run["run_id"],
            current_user_message_id=message.message_id,
            input="hello",
            model="auto",
            stream=True,
            idempotency_key="routed-quick-user-key",
        )
        row = await accept_quick_response(db, storage, run["user_id"], payload, registry=registry)
        execution = row.response_execution_id
    args = (
        test_database_session_factory,
        storage,
        registry,
        app.dependency_overrides[get_price_catalog](),
        execution,
    )
    assert await execute_quick_response(*args)
    async with test_database_session_factory() as db:
        route = await db.get(LlmRunModelRoute, run["run_id"])
        assert route.target == "openai/backup" and route.rejected_attempt_id
        assert [d["selected"] for d in route.decisions_json] == ["openai/primary", "openai/backup"]
        assert (await db.get(LlmRun, run["run_id"])).status.value == "completed"
        replay = await accept_quick_response(
            db,
            storage,
            run["user_id"],
            payload.model_copy(update={"model": "default"}),
            registry=registry,
        )
        assert replay.response_execution_id == execution
    assert not await execute_quick_response(*args)
    assert pool.calls == ["primary", "backup"]


async def test_live_slot_and_cancellation_do_not_reissue_work(
    resource_client, pool, test_database_session_factory
):
    """Reserve the last slot while a provider is waiting, then cancel it with no second send."""
    headers = bearer(await default_key(resource_client))
    pool.fault = "wait"
    task = asyncio.create_task(resource_client.post(CHAT, headers=headers, json=TEXT))
    try:
        await asyncio.wait_for(pool.waiting.wait(), 3)
        second = await resource_client.post(CHAT, headers=headers, json=TEXT)
        assert second.status_code == 200 and "answer for backup" in second.text
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert pool.calls == ["primary", "backup"] and pool.sends == 1
    async with test_database_session_factory() as db:
        attempt = await db.scalar(select(LlmModelAttempt).where(LlmModelAttempt.model == "primary"))
        assert attempt.status.value == "outcome_unknown"
        assert (await db.get(LlmRun, attempt.run_id)).status.value == "cancelled"


async def test_replacement_failure_stops_and_both_targets_cool_down(resource_client, pool):
    """Neither the original invocation nor subsequent requests may bounce between failed targets."""
    headers = bearer(await default_key(resource_client))
    pool.fault = "both"
    assert (await resource_client.post(CHAT, headers=headers, json=TEXT)).status_code == 503
    assert pool.calls == ["primary", "backup"] and pool.sends == 2
    assert (await resource_client.post(CHAT, headers=headers, json=TEXT)).status_code == 503
    assert pool.calls == ["primary", "backup"] and pool.sends == 2


async def test_workspace_preview_and_request_capability_filter(
    client, pool, test_database_session_factory
):
    """The read-only catalog creates no binding; a real request may require a different member."""
    from test_api import create_test_run

    from nexuspilot_api.models import LlmRunModelRoute

    directory = (await client.get("/api/v1/models")).json()
    assert [item["model_identifier"] for item in directory if item["is_default"]] == ["primary"]
    assert all(item["pool_routing"] for item in directory) and not pool.calls
    constrained = (await client.get("/api/v1/models?requires_structured_output=true")).json()
    assert [item["model_identifier"] for item in constrained if item["is_default"]] == ["backup"]
    run = await create_test_run(client)
    request = {
        "run_id": run["run_id"],
        "input": "hello",
        "model": "default",
        "output_schema": {"type": "string"},
    }
    result = await client.post("/api/v1/responses", json=request)
    assert result.status_code == 200 and pool.calls == ["backup"], result.text[:350]
    async with test_database_session_factory() as db:
        route = await db.get(LlmRunModelRoute, run["run_id"])
        assert route.decisions_json[0]["excluded"] == {
            "openai/primary": ["structured_output_unsupported"]
        }


async def test_workspace_pool_efforts_follow_eligible_members_not_preview(
    client, pool, test_database_session_factory
):
    """Offer only eligible portable choices; resolve the selected member's own mapping."""
    from test_api import create_test_run

    from nexuspilot_api.models import LlmRegisteredModel

    async with test_database_session_factory() as db:
        for name, efforts, disable in (
            ("primary", {"low": "low", "medium": "high"}, False),
            ("backup", {"medium": "medium", "xhigh": "xhigh"}, True),
        ):
            await db.execute(
                update(LlmRegisteredModel)
                .where(LlmRegisteredModel.model_identifier == name)
                .values(
                    reasoning_supported_efforts_json=list(efforts),
                    reasoning_supports_disable=disable,
                    reasoning_effort_mapping_json=efforts,
                )
            )
        await db.commit()
    directory = (await client.get("/api/v1/models")).json()
    preview = next(row for row in directory if row["is_default"])
    assert preview["reasoning_supported_efforts"] == ["low", "medium"]
    assert preview["pool_reasoning"] == {
        "supported_efforts": ["low", "medium", "xhigh"],
        "supports_disable": True,
    }
    assert all(not row.get("pool_reasoning") for row in directory if not row["is_default"])
    constrained = (await client.get("/api/v1/models?requires_structured_output=true")).json()
    filtered = next(row for row in constrained if row["is_default"])
    assert filtered["pool_reasoning"]["supported_efforts"] == ["medium", "xhigh"]
    assert not pool.calls
    for choice, target, source, value in (
        (None, "primary", "model_default", "high"),
        ({"enabled": True, "effort": "xhigh"}, "backup", "request", "xhigh"),
        ({"enabled": False}, "backup", "request", None),
    ):
        run = await create_test_run(client)
        request = {"run_id": run["run_id"], "input": "hello", "model": "default"}
        if choice is not None:
            request["reasoning"] = choice
        response = await client.post("/api/v1/responses", json=request)
        assert response.status_code == 200, response.text[:350]
        async with test_database_session_factory() as db:
            attempt = await db.scalar(
                select(LlmModelAttempt).where(LlmModelAttempt.run_id == run["run_id"])
            )
            assert attempt.model == target and attempt.reasoning_source == source
            assert attempt.reasoning_provider_options_json == {"provider_value": value}


async def test_agent_call_limit_does_not_reset_during_failover(resource_client, pool):
    """The same workflow cannot gain another physical attempt by switching provider."""
    headers = service_headers(await default_key(resource_client))
    pool.fault = "connect"
    run = await resource_client.post(RUNS, headers=headers, json={"user_request": "hello"})
    body = general_payload(max_model_calls=1)
    body.pop("role_bindings")
    response = await resource_client.post(
        f"{RUNS}/{run.json()['run_id']}/agent-workflows", headers=headers, json=body
    )
    assert response.json()["status"] == "failed"
    assert pool.calls == ["primary"] and pool.sends == 1


async def test_replacement_cannot_start_after_original_idle_deadline(
    resource_client, pool, monkeypatch
):
    """Expire the original wait during replacement preparation without a slow wall-clock test."""
    from nexuspilot_api.services import model_pool_routing

    headers = bearer(await default_key(resource_client))
    pool.fault = "connect"
    original = model_pool_routing.check_dispatch_slot

    async def late_check(db, registry, payload, request):
        """Simulate a worker reaching its second admission after the saved deadline."""
        if request.model == "backup":
            monkeypatch.setattr(
                model_pool_routing, "utc_now", lambda: utc_now() + timedelta(minutes=2)
            )
        return await original(db, registry, payload, request)

    monkeypatch.setattr(model_pool_routing, "check_dispatch_slot", late_check)
    response = await resource_client.post(CHAT, headers=headers, json=TEXT)
    assert response.status_code == 504 and pool.calls == ["primary"]


async def test_cross_provider_opt_in_has_one_billed_run(
    resource_client, pool, monkeypatch, test_database_session_factory
):
    """Use distinct offline adapters, not just different model names on the same gateway."""
    from nexuspilot_api.features.identity.models.platform_access import RunApiAccess
    from nexuspilot_api.models import LlmRunModelRoute

    client = resource_client
    headers = bearer(await default_key(client))
    registry = app.dependency_overrides[get_provider_registry]()
    registry.register(
        ProviderName.DEEPSEEK, FakeProvider(), allowed_models=frozenset({"deepseek-v4-flash"})
    )
    second = await client.post(
        "/api/v1/internal/models",
        headers=ADMIN,
        json={
            "provider": "deepseek",
            "model_identifier": "deepseek-v4-flash",
            "display_name": "Simulated",
        },
    )
    assert second.status_code == 200, second.text
    second_version = await client.post(
        CATALOG,
        headers=ADMIN,
        json={
            "provider": "deepseek",
            "model": "deepseek-v4-flash",
            "catalog_version": "synthetic",
            "source": "fixture",
            "context_window": 131072,
            "supports_streaming": True,
            "tokenizer_name": "fixture",
            "tokenizer_version": "v1",
        },
    )
    assert second_version.status_code == 200
    original = (await client.get(DETAIL, headers=ADMIN)).json()
    changed = await client.patch(
        DETAIL,
        headers=ADMIN,
        json={
            "expected_version": 1,
            "members": [
                {"model_id": original["members"][0]["model_id"], "priority": 10},
                {"model_id": second.json()["model_id"], "priority": 20},
            ],
        },
    )
    assert changed.status_code == 200, changed.text
    monkeypatch.setattr(get_settings(), "model_pool_allowed_providers", ["openai", "deepseek"])
    pool.fault = "connect"
    result = await client.post(CHAT, headers=headers, json=TEXT)
    assert result.status_code == 200 and "answer for deepseek-v4-flash" in result.text
    assert result.json()["model"] == "nexus-chat" and result.json()["usage"]["total_tokens"] == 120
    async with test_database_session_factory() as db:
        (route,) = (await db.scalars(select(LlmRunModelRoute))).all()
        assert route.pool_version == 2 and route.target == "deepseek/deepseek-v4-flash"
        assert (await db.get(RunApiAccess, route.run_id)).models == ["default", route.target]
        attempts = (
            await db.scalars(select(LlmModelAttempt).order_by(LlmModelAttempt.started_at))
        ).all()
        assert [(a.provider, a.run_id, a.input_tokens) for a in attempts] == [
            ("openai", route.run_id, 0),
            ("deepseek", route.run_id, 100),
        ]


async def test_deny_switch_if_pool_changed_during_send(resource_client, pool):
    """A new pool revision must never expand an in-flight request's destinations."""
    headers = bearer(await default_key(resource_client))
    pool.fault = "wait"
    task = asyncio.create_task(resource_client.post(CHAT, headers=headers, json=TEXT))
    try:
        await asyncio.wait_for(pool.waiting.wait(), 3)
        change = await resource_client.patch(
            DETAIL, headers=ADMIN, json={"expected_version": 1, "enabled": False}
        )
        assert change.status_code == 200
    finally:
        pool.release.set()
    response = await task
    assert response.status_code == 503 and pool.calls == ["primary"]


def test_route_migration_is_empty_and_preserves_run_binding():
    """Apply only the new migration to SQLite, protecting both old Runs and new route history."""
    import importlib.util
    from pathlib import Path

    import sqlalchemy as sa
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    path = (
        Path(__file__).parents[1] / "migrations" / "versions" / "20261226_0056_run_model_routes.py"
    )
    spec = importlib.util.spec_from_file_location("route_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "20261226_0055"
    with sa.create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        conn.exec_driver_sql("CREATE TABLE llm_runs (run_id VARCHAR(36) PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE llm_model_pools (pool_id VARCHAR(64) PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO llm_runs VALUES ('r')")
        conn.exec_driver_sql("INSERT INTO llm_model_pools VALUES ('p')")
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            assert conn.exec_driver_sql("SELECT * FROM llm_run_model_routes").first() is None
            migration.downgrade()
            migration.upgrade()
            conn.exec_driver_sql(
                "INSERT INTO llm_run_model_routes "
                "(run_id,pool_id,pool_version,entry_point,target,requirements_json,decisions_json)"
                " VALUES ('r','p',1,'quick','fixture/model','{}','[]')"
            )
            with pytest.raises(RuntimeError, match="routes"):
                migration.downgrade()
