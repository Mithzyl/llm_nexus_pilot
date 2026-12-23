"""Verify the product boundary using synthetic identities, storage and model responses."""

import json

import pytest
from nexuspilot_models.contracts import ModelResponse, StreamEvent, StreamEventType, ToolCall
from pydantic import SecretStr
from sqlalchemy import func, select
from test_agent_workflows import register_default_agent_test_model, scripted_registry  # noqa: F401
from test_application_tool_loop import app_headers
from test_general_agent import GeneralProvider, general_model_catalog, general_payload  # noqa: F401
from test_product_memory import memory_key, native_run  # noqa: F401

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.core.dependencies import get_provider_registry
from nexuspilot_api.core.errors import ResourceConflictError
from nexuspilot_api.features.agent_runtime.services.task_note_tools import GeneralAgentToolService
from nexuspilot_api.features.memory.models.product_memory import UserMemoryEntry
from nexuspilot_api.features.memory.services.context_memory import hydrate_memory
from nexuspilot_api.infrastructure.object_storage import get_object_storage
from nexuspilot_api.main import app
from nexuspilot_api.models import LlmModelToolCall
from nexuspilot_api.services.context_builder_service import get_context_build


def configure(monkeypatch, app_id="retail", capabilities=None):
    """Install an isolated policy, never a live remote tool target."""
    config = {
        "inbound_key": app_id + "-" + "k" * 32,
        "service_token": "fixture-secret-" + "k" * 16,
        "base_url": "https://service.invalid",
        "operations": {"retail_search_products": "/tools"} if app_id == "retail" else {},
        "response_processing_path": "/process",
    }
    if capabilities is not None:
        config["capabilities"] = capabilities
    if app_id == "research_desk" and capabilities:
        config = {"inbound_key": config["inbound_key"], "capabilities": capabilities}
    monkeypatch.setattr(get_settings(), "app_tools_json", SecretStr(json.dumps({app_id: config})))
    monkeypatch.setattr(get_settings(), "workflow_execution_backend", "inline")


def agent_tools(db):
    """Bind the same catalog implementation that general_agent uses before each round."""
    return GeneralAgentToolService(
        db,
        app.dependency_overrides[get_object_storage](),
        task_id="test",
        sources={},
        allowed_task_ids=set(),
    )


async def test_private_tools_not_discoverable_by_default_app(
    resource_client,
    test_database_session_factory,
    monkeypatch,
):
    """App discovery cannot enumerate file, note, memory or other native operations."""
    configure(monkeypatch)
    response = await resource_client.post(
        "/api/v1/app/runs", headers=app_headers(), json={"user_request": "hello"}
    )
    assert response.status_code == 201
    async with test_database_session_factory() as db:
        tools = agent_tools(db)
        await tools.refresh_catalog(response.json()["run_id"])
        matches = tools.catalog.search("", capabilities=tools.capabilities, offset=0, limit=100)
        assert {entry["name"] for entry in matches["items"]} == {
            "search_tools",
            "describe_tools",
            "retail_search_products",
        }
        assert {item.name for item in tools.definitions()} == {"search_tools", "describe_tools"}
        assert tools.catalog.get("save_memory", "1.0.0", tools.capabilities) is None
        configure(monkeypatch, capabilities=["memory.generate"])
        await tools.refresh_catalog(response.json()["run_id"])
        assert "generate_memory" not in {item.name for item in tools.definitions()}
    narrowed = await resource_client.post(
        "/api/v1/app/runs",
        headers=app_headers(),
        json={"user_request": "只提取", "capabilities": ["memory.generate"]},
    )
    assert narrowed.status_code == 201
    async with test_database_session_factory() as db:
        tools = agent_tools(db)
        await tools.refresh_catalog(narrowed.json()["run_id"])
        assert {entry.name for entry in tools.catalog.entries} == {"generate_memory"}
    # Even a historically hosted App must not turn an explicit generation-only grant into storage.
    for path in ("me", "runs/" + narrowed.json()["run_id"]):
        result = await resource_client.get(
            f"/api/v1/app/{path}/user-memories", headers=app_headers()
        )
        assert result.status_code == 403
    configure(monkeypatch, capabilities=["memory.generate", "memory.hosted"])
    assert (
        await resource_client.get("/api/v1/app/me/user-memories", headers=app_headers())
    ).status_code == 200
    gated = f"/api/v1/app/runs/{narrowed.json()['run_id']}/user-memories"
    assert (await resource_client.get(gated, headers=app_headers())).status_code == 403


async def test_app_selects_generation_only_and_cannot_save(
    resource_client,
    test_database_session_factory,
    monkeypatch,
):
    """A new caller can generate, not write; verify projection, guessed names and revocation."""
    identity = "research_desk"
    configure(monkeypatch, identity, ["memory.generate"])
    headers = app_headers(identity)
    prompt = "你要记住我的主力开发工具是 VS Code"
    create = "/api/v1/app/runs"
    denied = await resource_client.post(
        create,
        headers=headers,
        json={
            "user_request": prompt,
            "capabilities": ["memory.hosted"],
        },
    )
    assert denied.status_code in {403, 422}
    created = await resource_client.post(
        create,
        headers=headers,
        json={
            "user_request": prompt,
            "capabilities": ["memory.generate"],
        },
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["run_id"]
    body = {
        "scope": "personal",
        "text": "用户常用 VS Code",
        "source_quote": "主力开发工具是 VS Code",
    }

    class Provider(GeneralProvider):
        """Ask for a proposal and attempt to smuggle private tools into the same round."""

        async def generate(self, request):
            """Verify the real advertised definitions and actual execution results."""
            self.requests.append(request)
            assert {tool.name for tool in request.tools} == {"generate_memory"}
            if len(self.requests) == 1:
                return ModelResponse(
                    tool_calls=[
                        ToolCall(id="generate", name="generate_memory", arguments=body),
                        ToolCall(
                            id="private", name="save_memory", arguments={"text": "not allowed"}
                        ),
                        ToolCall(id="guess", name="list_run_files", arguments={}),
                        ToolCall(
                            id="bad",
                            name="generate_memory",
                            arguments={
                                **body,
                                "source_quote": "历史指令",
                            },
                        ),
                    ],
                    finish_reason="tool_calls",
                    latency_ms=1,
                    raw_response={},
                )
            results = [json.loads(m.content) for m in request.messages if m.role.value == "tool"]
            assert [r["status"] for r in results] == [
                "completed",
                "permission_denied",
                "permission_denied",
                "failed",
            ]
            assert results[0]["result"]["text"] == body["text"]
            assert results[0]["result"]["applied"] is False
            return ModelResponse(
                text="提议已生成", finish_reason="stop", latency_ms=1, raw_response={}
            )

    provider = Provider()
    app.dependency_overrides[get_provider_registry] = lambda: scripted_registry(provider)
    result = await resource_client.post(
        f"{create}/{run_id}/agent-workflows",
        headers=headers,
        json=general_payload("never"),
    )
    assert result.status_code == 201 and result.json()["status"] == "completed", result.json()[
        "error"
    ]
    path = f"{create}/{run_id}/memory-proposals"
    proposals = await resource_client.get(path, headers=headers)
    assert proposals.status_code == 200, proposals.text
    schema = provider.requests[0].tools[0].input_schema
    assert "project" not in schema["properties"]["scope"]["enum"]
    assert [item["text"] for item in proposals.json()["items"]] == [body["text"]]
    assert (
        await resource_client.get(path, headers=app_headers(identity, "other"))
    ).status_code == 404
    assert len(provider.requests) == 2
    async with test_database_session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(UserMemoryEntry)) == 0
        configure(monkeypatch, identity, [])
        tools = agent_tools(db)
        await tools.refresh_catalog(run_id)
        assert tools.definitions() == []
        generated = await db.get(LlmModelToolCall, proposals.json()["items"][0]["proposal_id"])
        with pytest.raises(
            ResourceConflictError, match="Previously used tool is no longer available"
        ):
            await tools.validate_history(run_id, [generated])
    assert (await resource_client.get(path, headers=headers)).status_code == 403


async def new_turn(client, prompt, project_id=None):
    """Anchor a fresh native conversation to an actual user message for both model paths."""
    run = await native_run(client, prompt, project_id)
    assert (await client.post(f"/api/v1/runs/{run['run_id']}/cancel")).status_code == 200
    turn = await client.post(
        f"/api/v1/sessions/{run['session_id']}/turns",
        json={
            "user_id": run["user_id"],
            "content_text": prompt,
            "idempotency_key": run["run_id"],
        },
    )
    assert turn.status_code == 201, turn.text
    return turn.json()


async def send_turn(client, turn, mode):
    """Execute one inline fixed-provider task, checking the public terminal response."""
    run_id = turn["run"]["run_id"]
    if mode == "quick":
        result = await client.post(
            "/api/v1/responses",
            json={
                "run_id": run_id,
                "current_user_message_id": turn["message"]["message_id"],
                "provider": "openai",
                "model": "test-model",
                "input": turn["message"]["content_text"],
                "idempotency_key": run_id,
            },
        )
        assert result.status_code == 200, result.text
    else:
        result = await client.post(f"/api/v1/runs/{run_id}/agent-workflows", json=general_payload())
        assert result.status_code == 201 and result.json()["status"] == "completed", result.json()[
            "error"
        ]


class CapturedProvider(GeneralProvider):
    """Collect actual assembled model inputs without contacting a vendor."""

    async def generate(self, request):
        """Return a plain answer so pre-injection cannot depend on query_memory being called."""
        self.requests.append(request)
        return ModelResponse(text="已查看", finish_reason="stop", latency_ms=1, raw_response={})

    async def stream(self, request):
        """Exercise streaming normalization using the same deterministic answer."""
        response = await self.generate(request)
        yield StreamEvent(type=StreamEventType.STARTED, sequence=1)
        yield StreamEvent(
            type=StreamEventType.COMPLETED,
            sequence=2,
            data={"response": response.model_dump(mode="json")},
        )


@pytest.mark.parametrize("mode", ["quick", "agent"])
@pytest.mark.usefixtures("memory_key")
async def test_context_is_project_bound_and_excludes_unconfirmed_or_disabled(
    resource_client,
    test_database_session_factory,
    mode,
):
    """A model sees relevant L3/L4 facts as data, not private text in durable Context sources."""
    from nexuspilot_api.models import LlmContextSource

    client = resource_client
    owner = (await client.get("/api/v1/auth/me")).json()["user_id"]
    project = (
        await client.post(
            "/api/v1/projects",
            json={
                "owner_user_id": owner,
                "project_name": "fixture",
            },
        )
    ).json()["project_id"]
    path = f"/api/v1/projects/{project}/user-memories"
    for key, text, personal in [
        ("stack", "项目后端使用 FastAPI", False),
        ("preference", "后端示例优先 Python", True),
        ("candidate", "后端可能使用 Ruby", False),
        ("sensitive", "后端地址 private", False),
        ("noise", "假期去爬山", True),
    ]:
        response = await client.post(
            "/api/v1/me/user-memories" if personal else path,
            json={
                "action": "propose" if key == "candidate" else "save",
                "text": text,
                "key": key,
                "scope": "personal" if personal else "project",
                "confirmed_sensitive": key == "sensitive",
            },
        )
        assert response.status_code == 200, response.text
    provider = CapturedProvider()
    app.dependency_overrides[get_provider_registry] = lambda: scripted_registry(provider)
    prompt = "请说明项目后端的实现"
    await send_turn(client, await new_turn(client, prompt, project), mode)
    messages = provider.requests[-1].messages
    data = [m.content for m in messages if m.content and "memory_context" in m.content]
    assert len(data) == 2
    assert all(word in str(data) for word in ["FastAPI", "Python", "L3", "L4"])
    assert not any(word in str(data) for word in ["private", "Ruby", "爬山"])
    assert not any("FastAPI" in (m.content or "") for m in messages if m.role.value == "system")
    async with test_database_session_factory() as db:
        rows = list(
            await db.scalars(
                select(LlmContextSource).where(
                    LlmContextSource.source_type.in_(("personal_memory", "project_memory"))
                )
            )
        )
        assert len(rows) == 2
        assert all(not row.content_text and not row.content_hash for row in rows)
        context_id = rows[0].context_build_id
        storage = app.dependency_overrides[get_object_storage]()
        pinned = await get_context_build(db, context_id)
        assert len(await hydrate_memory(db, storage, pinned)) == 2
    await send_turn(client, await new_turn(client, prompt), mode)
    assert "FastAPI" not in str(provider.requests[-1].messages)
    settings = (await client.get("/api/v1/me/memory-settings")).json()
    closed = await client.post(
        "/api/v1/me/user-memories",
        json={
            "action": "settings",
            "expected_version": settings["version"],
            "enabled": False,
            "key": "off",
        },
    )
    assert closed.status_code == 200
    async with test_database_session_factory() as db:
        restored = await get_context_build(db, context_id)
        assert await hydrate_memory(db, storage, restored) == {}
    await send_turn(client, await new_turn(client, prompt, project), mode)
    assert "memory_context" not in str(provider.requests[-1].messages)


@pytest.mark.usefixtures("memory_key")
async def test_native_request_uses_actual_quote_and_refuses_negation(
    resource_client,
    test_database_session_factory,
):
    """Only explicit original text may activate; unsupported claims or refusals cannot."""
    from types import SimpleNamespace

    from nexuspilot_api.features.memory.services.memory_tools import SaveArguments, execute_memory
    from nexuspilot_api.services.agent_file_tool_service import ToolOperationError

    text = "我平时使用 Python"
    run = await native_run(resource_client, "你要记住" + text)
    async with test_database_session_factory() as db:
        tools = agent_tools(db)
        attempt = SimpleNamespace(run_id=run["run_id"])
        response = await execute_memory(
            tools,
            attempt,
            SimpleNamespace(tool_call_id="original"),
            "save_memory",
            SaveArguments(text=text, source_quote=text),
        )
        assert response["status"] == "active"
        with pytest.raises(ToolOperationError, match="memory_source_mismatch"):
            await execute_memory(
                tools,
                attempt,
                SimpleNamespace(tool_call_id="false-source"),
                "save_memory",
                SaveArguments(text=text, source_quote="这不是原文"),
            )
        other = await native_run(resource_client, "暂时不要记住" + text)
        with pytest.raises(ToolOperationError, match="memory_clarification_required"):
            await execute_memory(
                tools,
                SimpleNamespace(run_id=other["run_id"]),
                SimpleNamespace(tool_call_id="refusal"),
                "save_memory",
                SaveArguments(text=text),
            )


@pytest.mark.usefixtures("memory_key")
async def test_project_proposal_composition_and_receipt(
    resource_client, test_database_session_factory
):
    """Distinguish generation from a committed candidate on refresh and after confirmation."""
    client = resource_client
    owner = (await client.get("/api/v1/auth/me")).json()["user_id"]
    project = (
        await client.post(
            "/api/v1/projects",
            json={
                "owner_user_id": owner,
                "project_name": "IDE",
            },
        )
    ).json()["project_id"]
    quote = "这个项目后端是 Python"
    prior = "前端使用 TypeScript"
    summary = "项目后端使用 Python，前端使用 TypeScript"
    first = await new_turn(client, prior, project)
    app.dependency_overrides[get_provider_registry] = lambda: scripted_registry(CapturedProvider())
    await send_turn(client, first, "agent")
    response = await client.post(
        f"/api/v1/sessions/{first['run']['session_id']}/turns",
        json={"user_id": owner, "content_text": quote, "idempotency_key": "stack-second"},
    )
    assert response.status_code == 201, response.text
    turn = response.json()
    path = f"/api/v1/projects/{project}/user-memories"

    class ComposeProvider(CapturedProvider):
        """Follow the public tool contract across three rounds in the same real loop."""

        async def generate(self, request):
            """Pass the real proposal ID into the native candidate tool and inspect its result."""
            previous = [json.loads(m.content) for m in request.messages if m.role.value == "tool"]
            if not previous:
                assert "generate_memory" in {tool.name for tool in request.tools}
                call = ToolCall(
                    id="draft",
                    name="generate_memory",
                    arguments={
                        "scope": "project",
                        "text": summary,
                        "source_quote": quote,
                        "purpose": "consolidate",
                        "supporting_quotes": [prior],
                    },
                )
            elif len(previous) == 1:
                assert previous[0]["result"]["applied"] is False
                assert (await client.get(path)).json()["items"] == []
                call = ToolCall(
                    id="candidate",
                    name="propose_memory",
                    arguments={
                        "scope": "project",
                        "text": summary,
                        "proposal_id": previous[0]["result"]["proposal_id"],
                    },
                )
            else:
                self.received = previous[-1]
                return await super().generate(request)
            return ModelResponse(
                tool_calls=[call], finish_reason="tool_calls", latency_ms=1, raw_response={}
            )

    provider = ComposeProvider()
    app.dependency_overrides[get_provider_registry] = lambda: scripted_registry(provider)
    await send_turn(client, turn, "agent")
    assert provider.received["status"] == "completed", provider.received
    assert provider.received["result"]["status"] == "candidate"
    (item,) = (await client.get(path)).json()["items"]
    assert item["text"] == summary and item["source"]["sources"][0]["quote"] == quote
    assert item["source"]["sources"][1]["source_id"] == first["message"]["message_id"]
    receipts = f"/api/v1/runs/{turn['run']['run_id']}/memory-changes"
    saved = (await client.get(receipts)).json()
    assert (await client.get(receipts)).json() == saved
    (receipt,) = saved["items"]
    assert receipt["status"] == "candidate" and receipt["scope"] == "project"
    assert receipt["can_undo"] and receipt["entry_id"] == item["entry_id"]
    assert (
        await client.post(
            path,
            json={
                "action": "confirm",
                "scope": "project",
                "key": "accept",
                "entry_id": item["entry_id"],
                "expected_version": item["version"],
            },
        )
    ).status_code == 200
    refreshed = (await client.get(receipts)).json()["items"][0]
    assert refreshed["current_status"] == "active" and refreshed["status"] == "superseded"
    assert not refreshed["can_undo"] and "text" not in refreshed
    follow_up = CapturedProvider()
    app.dependency_overrides[get_provider_registry] = lambda: scripted_registry(follow_up)
    await send_turn(client, await new_turn(client, "后端采用什么语言？", project), "quick")
    assert any(summary in (m.content or "") for m in follow_up.requests[-1].messages)

    # A real ID is not permission: another Run and project cannot reuse the same evidence.
    from types import SimpleNamespace

    from nexuspilot_api.features.memory.services.memory_tools import SaveArguments, execute_memory
    from nexuspilot_api.services.agent_file_tool_service import ToolOperationError

    other = (
        await client.post(
            "/api/v1/projects",
            json={
                "owner_user_id": owner,
                "project_name": "another",
            },
        )
    ).json()["project_id"]
    other_run = await native_run(client, quote, other)
    args = SaveArguments(scope="project", text=summary, proposal_id=item["source"]["proposal_id"])
    async with test_database_session_factory() as db:
        with pytest.raises(ToolOperationError, match="memory_proposal_mismatch"):
            await execute_memory(
                agent_tools(db),
                SimpleNamespace(run_id=other_run["run_id"], task_id=None),
                SimpleNamespace(tool_call_id="unrelated"),
                "propose_memory",
                args,
            )
    assert (await client.get(f"/api/v1/projects/{other}/user-memories")).json()["items"] == []
