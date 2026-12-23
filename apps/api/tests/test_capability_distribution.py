"""Check dynamic selection and revocation without any real application or network."""

import pytest
from sqlalchemy import select
from test_agent_workflows import register_default_agent_test_model, scripted_registry  # noqa: F401
from test_general_agent import GeneralProvider, general_model_catalog, general_payload  # noqa: F401
from test_memory_capabilities import agent_tools
from test_platform_access import (  # noqa: F401
    RUNS,
    isolated_app_policy,
    issue,
    register,
    service_headers,
)

from nexuspilot_api.core.dependencies import get_provider_registry
from nexuspilot_api.core.errors import ResourceConflictError
from nexuspilot_api.features.memory.models.product_memory import MemoryRunPermission
from nexuspilot_api.main import app
from nexuspilot_api.models import LlmModelAttempt, LlmModelToolCall


@pytest.mark.parametrize("app_id", ["finance", "research_lab"])
async def test_shared_capability_is_opt_in(resource_client, test_database_session_factory, app_id):
    """Two unrelated services can request generation without registering tools or gaining writes."""
    client = resource_client
    await register(client, name=app_id)
    headers = service_headers(await issue(client, name=app_id), name=app_id)

    async def start(**choices):
        """Select a capability group or use the managed default."""
        return await client.post(RUNS, json={"user_request": "hello", **choices}, headers=headers)

    for choices in ({}, {"capabilities": []}):
        run = await start(**choices)
        assert run.status_code == 201
        async with test_database_session_factory() as db:
            tools = agent_tools(db)
            await tools.refresh_catalog(run.json()["run_id"])
            assert not tools.catalog.entries
    for name in ("memory.hosted", "save_memory", "files.read", "mcp_call_tool"):
        assert (await start(capabilities=[name])).status_code == 403
    selected = await start(capabilities=["memory.generate"])
    assert selected.status_code == 201, selected.text
    run_id = selected.json()["run_id"]
    async with test_database_session_factory() as db:
        tools = agent_tools(db)
        await tools.refresh_catalog(run_id)
        assert {d.name for d in tools.definitions()} == {"generate_memory"}
        assert not (await db.get(MemoryRunPermission, run_id)).allowed
    await register(client, name=app_id, public_ai_enabled=False)
    async with test_database_session_factory() as db:
        tools = agent_tools(db)
        await tools.refresh_catalog(run_id)
        assert not tools.definitions()
    assert (await start(capabilities=["memory.generate"])).status_code == 403
    assert (
        await client.get(f"{RUNS}/{run_id}/memory-proposals", headers=headers)
    ).status_code == 403


def test_private_tool_not_publishable_by_renaming():
    """Never expose a workspace mutation merely because someone marked it public."""
    from dataclasses import replace

    from nexuspilot_api.features.memory.services.generation import APP_GENERATE_MEMORY
    from nexuspilot_api.features.memory.services.memory_tools import MEMORY_TOOLS

    write = next(t for t in MEMORY_TOOLS if t.name == "save_memory")
    assert write.visibility == "native_only"
    assert APP_GENERATE_MEMORY.visibility == "public_ai"
    with pytest.raises(ValueError):
        replace(write, visibility="public_ai", capability_id="memory.generate")


async def test_mapped_generation_revoked_before_history(
    resource_client, test_database_session_factory
):
    """Generate via an actual App workflow, then close that capability ahead of a recovery."""
    from nexuspilot_models.contracts import ModelResponse, ToolCall
    from test_platform_access import ADMIN, BASE

    from nexuspilot_api.features.memory.models.product_memory import UserMemoryEntry

    class Generate(GeneralProvider):
        """Use the same public tool with an application previously unknown to the platform."""

        async def generate(self, request):
            """Create one proposal, then continue the same workflow with the actual result."""
            self.requests.append(request)
            assert [tool.name for tool in request.tools] == ["generate_memory"]
            if len(self.requests) == 1:
                return ModelResponse(
                    tool_calls=[
                        ToolCall(
                            id="suggest",
                            name="generate_memory",
                            arguments={
                                "scope": "personal",
                                "source_quote": "早睡",
                                "text": "喜欢早睡",
                            },
                        )
                    ],
                    finish_reason="tool_calls",
                    input_tokens=30,
                    output_tokens=10,
                    raw_response={},
                    latency_ms=1,
                )
            return ModelResponse(
                text="提取成功",
                raw_response={},
                latency_ms=1,
                finish_reason="stop",
                input_tokens=40,
                output_tokens=20,
            )

    client = resource_client
    await register(client, token_limit=50000)
    key = await issue(client)
    headers = service_headers(key)
    provider = Generate()
    app.dependency_overrides[get_provider_registry] = lambda: scripted_registry(provider)
    created = await client.post(
        RUNS, headers=headers, json={"user_request": "早睡", "capabilities": ["memory.generate"]}
    )
    run_id = created.json()["run_id"]
    result = await client.post(
        f"{RUNS}/{run_id}/agent-workflows", headers=headers, json=general_payload()
    )
    assert result.status_code == 201 and result.json()["status"] == "completed", result.text
    path = f"{RUNS}/{run_id}/memory-proposals"
    (suggestion,) = (await client.get(path, headers=headers)).json()["items"]
    assert suggestion["applied"] is False and suggestion["text"] == "喜欢早睡"
    assert (
        await client.get(path, headers=service_headers(key, subject="different"))
    ).status_code == 404
    totals = (await client.get(f"{BASE}/finance/usage", headers=ADMIN)).json()
    assert (totals["attempts"], totals["input_tokens"], totals["output_tokens"]) == (2, 70, 30)
    assert totals["held_tokens"] == 0
    await register(client, public_ai_enabled=False, token_limit=100)
    standard = await issue(client, interfaces=["standard"])
    exhausted = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer " + standard["key"]},
        json={"model": "nexus-chat", "messages": [{"role": "user", "content": "hello"}]},
    )
    assert exhausted.status_code == 429
    async with test_database_session_factory() as db:
        record = await db.get(LlmModelToolCall, suggestion["proposal_id"])
        assert record.status == "completed"
        assert not await db.scalar(select(UserMemoryEntry))
        with pytest.raises(ResourceConflictError):
            await agent_tools(db).validate_history(run_id, [record])
        assert len(list(await db.scalars(select(LlmModelAttempt)))) == 2
    assert (await client.get(path, headers=headers)).status_code == 403
    assert len(provider.requests) == 2


async def test_standard_run_cannot_be_restored_as_workspace(
    resource_client, test_database_session_factory
):
    """Absence of an external mapping must not grant a standard request private tools."""
    from nexuspilot_api.core.errors import ResourceNotFoundError
    from nexuspilot_api.features.identity.models.platform_access import RunApiAccess

    await register(resource_client)
    key = await issue(resource_client)
    response = await resource_client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer " + key["key"]},
        json={"model": "nexus-chat", "messages": [{"role": "user", "content": "hello"}]},
    )
    assert response.status_code == 200
    async with test_database_session_factory() as db:
        access = await db.scalar(select(RunApiAccess))
        with pytest.raises(ResourceNotFoundError):
            await agent_tools(db).refresh_catalog(access.run_id)
        run_id = access.run_id
        await db.delete(access)
        await db.flush()
        with pytest.raises(ResourceNotFoundError):
            await agent_tools(db).refresh_catalog(run_id)


async def test_legacy_rotation_zero_native_tools(resource_client, monkeypatch):
    """Rotate a previously configured service and continue one Agent through a fake body peer."""
    import json

    from nexuspilot_models.contracts import ModelResponse
    from pydantic import SecretStr
    from test_application_tool_loop import app_headers
    from test_memory_capabilities import configure

    from nexuspilot_api.core.config import get_settings
    from nexuspilot_api.services.remote_tool_adapter import RemoteToolAdapter

    client = resource_client
    configure(monkeypatch, "personal_assistant")
    old = app_headers("personal_assistant", "old-user")
    legacy = await client.post(RUNS, headers=old, json={"user_request": "before"})
    await register(client, "personal_assistant", legacy_enabled=False)
    assert (await client.post(RUNS, headers=old, json={"user_request": "old"})).status_code == 401
    config = json.loads(get_settings().app_tools_json.get_secret_value())
    del config["personal_assistant"]["inbound_key"]
    monkeypatch.setattr(get_settings(), "app_tools_json", SecretStr(json.dumps(config)))
    assert (await client.post(RUNS, headers=old, json={"user_request": "old"})).status_code == 401
    current = service_headers(
        await issue(client, "personal_assistant"), "personal_assistant", "old-user"
    )
    created = await client.post(
        RUNS, headers=current, json={"user_request": "after", "capabilities": []}
    )
    assert created.json()["user_id"] == legacy.json()["user_id"]
    calls = []

    async def accept(self, *, path, envelope, timeout_seconds):
        """Simulate caller HTTP semantics in process; no socket or App is used."""
        calls.append(envelope)
        reply = {"protocol_version": "1", "execution_id": envelope["execution_id"]}
        if len(calls) == 1:
            return {
                **reply,
                "disposition": "continue",
                "execution_status": "succeeded",
                "result": {"receipt": "saved-123"},
                "error": None,
            }
        return {**reply, "disposition": "complete"}

    class Caller(GeneralProvider):
        """Use only caller-defined decisions; the platform must not inject native tools."""

        async def generate(self, request):
            """Receive the actual synthetic receipt in the second round."""
            self.requests.append(request)
            assert not request.tools
            if len(self.requests) == 2:
                assert "saved-123" in str(request.messages)
            return ModelResponse(
                text=json.dumps({"decision": "call" if not calls else "answer"}),
                raw_response={},
                finish_reason="stop",
                latency_ms=1,
            )

    provider = Caller()
    app.dependency_overrides[get_provider_registry] = lambda: scripted_registry(provider)
    monkeypatch.setattr(RemoteToolAdapter, "execute_body", accept)
    payload = general_payload(
        application_response_mode="caller_processed",
        application_native_tools_enabled=False,
        application_protocol_instructions="Only caller operations.",
    )
    path = f"{RUNS}/{created.json()['run_id']}/agent-workflows"
    for _ in range(2):
        result = await client.post(path, headers=current, json=payload)
        assert result.status_code in (200, 201) and result.json()["status"] == "completed", (
            result.text
        )
        assert result.json()["aggregate_usage"]["tool_call_count"] == 0
    assert len(provider.requests) == len(calls) == 2
    assert len({call["workflow_id"] for call in calls}) == 1
