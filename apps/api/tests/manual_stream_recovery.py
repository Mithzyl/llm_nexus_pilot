"""Loopback browser fixture: run with API Python, enter 'next', 'done', 'stats' or 'quit'.

Uses the real API, independent Worker and Web, a disposable SQLite database and the
existing in-memory test object store. Only HTTPX MockTransport can receive model traffic.
Submit a text attachment in either mode; choose no review for the controlled Agent case.
"""

import asyncio
import json
import multiprocessing
import os
import secrets
import sqlite3
import subprocess
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx


class ReplyStream(httpx.AsyncByteStream):
    """Hold a provider between distinct visible pieces until the browser operator advances it."""

    def __init__(self, control, tool):
        """Share only synthetic stage and call counters with the parent process."""
        self.control = control
        self.tool = tool

    async def __aiter__(self):
        """Send a native tool request or three fragments, with no connection to an external host."""

        def chunk(delta, finish=None):
            """Frame Chat Completions choices for the production SSE parser."""
            data = {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            if finish:
                data["usage"] = {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17}
            return ("data: " + json.dumps(data) + "\n\n").encode()

        if self.tool:
            yield chunk(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "local-list",
                            "type": "function",
                            "function": {"name": "list_run_files", "arguments": "{}"},
                        }
                    ]
                }
            )
            yield chunk({}, "tool_calls")
        else:
            self.control["gate"] = 0
            try:
                for index, text in enumerate(["起始段甲。", "中间段乙。", "收尾段丙。"]):
                    while self.control["gate"] < index:
                        await asyncio.sleep(0.1)
                    yield chunk({"content": text})
                yield chunk({}, "stop")
            except (asyncio.CancelledError, GeneratorExit):
                self.control["interrupted"] += 1
                raise
        yield b"data: [DONE]\n\n"


def serve(role, db_path, api_key, shared_objects, control, *, infrastructure=None):
    """Use SQLite or private loopback MySQL/MinIO, never a live model."""
    for key in list(os.environ):
        if key.startswith("NEXUSPILOT_"):
            del os.environ[key]
    from nexuspilot_api.core import config

    settings = config.Settings(
        _env_file=None,
        environment="test",
        **(infrastructure or {"database_url": f"sqlite+aiosqlite:///{db_path}"}),
        api_key=api_key,
        workflow_execution_backend="worker",
        default_model="openai/test-model",
        model_idle_timeout_seconds=480,
    )
    config.get_settings = lambda: settings

    import uvicorn
    from conftest import FakeObjectStorage, fake_price_catalog
    from nexuspilot_models.contracts import ProviderName
    from nexuspilot_models.providers.openai_compatible import OpenAICompatibleChatProvider
    from nexuspilot_models.registry import ProviderRegistry
    from nexuspilot_models.transport import HttpTransport
    from test_agent_workflows import registered_agent_test_model

    from nexuspilot_api.commands import workflow_worker
    from nexuspilot_api.infrastructure.database import database_session_factory, engine
    from nexuspilot_api.infrastructure.object_storage import get_object_storage
    from nexuspilot_api.main import app
    from nexuspilot_api.models import Base, LlmModelCatalogVersion
    from nexuspilot_api.models.base import utc_now

    if infrastructure is None:
        store = FakeObjectStorage()
        store.objects = shared_objects
        database_session_factory.configure(info={"body_storage": store})
        app.dependency_overrides[get_object_storage] = lambda: store
        workflow_worker.ObjectStorage = lambda: store
    else:
        from nexuspilot_api.services.agent_file_tool_service import AgentFileToolService

        execute = AgentFileToolService.execute

        async def record_tool(self, **kwargs):
            """Count actual dispatches independently from the deduplicated SQL records."""
            control["tool_dispatches"] += 1
            return await execute(self, **kwargs)

        AgentFileToolService.execute = record_tool

    async def respond(request):
        """Count simulated HTTP requests and distinguish returned tool results from proposals."""
        data = json.loads(request.content)
        assert (
            request.url.host == "mock.invalid" and data["stream"] and data["model"] == "test-model"
        )
        seen = any(m.get("tool_call_id") == "local-list" for m in data["messages"])
        tool = not seen and any(
            t["function"]["name"] == "list_run_files" for t in data.get("tools", [])
        )
        control["requests"] += 1
        control["with_tool_result"] += int(seen)
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, stream=ReplyStream(control, tool)
        )

    @asynccontextmanager
    async def lifespan(application):
        """Seed the scratch database and bind one fixed transport before taking requests."""
        if role == "api":
            if infrastructure is None:
                async with engine.begin() as conn:
                    await conn.exec_driver_sql("PRAGMA journal_mode=WAL")
                    await conn.run_sync(Base.metadata.create_all)
            async with database_session_factory() as db:
                db.add(registered_agent_test_model())
                db.add(
                    LlmModelCatalogVersion(
                        provider="openai",
                        model="test-model",
                        catalog_version="stream-test",
                        source="fixture",
                        confirmed_at=utc_now(),
                        context_window=131072,
                        supports_streaming=True,
                        tokenizer_name="utf8_bytes_upper_bound",
                        tokenizer_version="v1",
                        capabilities_json={},
                    )
                )
                await db.commit()
            control["ready"] = True
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond), trust_env=False
        ) as client:
            registry = ProviderRegistry()
            registry.register(
                ProviderName.OPENAI,
                OpenAICompatibleChatProvider(
                    name=ProviderName.OPENAI,
                    transport=HttpTransport(client),
                    base_url="https://mock.invalid",
                    api_key="fixture-only",
                    supports_reasoning_configuration=True,
                ),
                allowed_models=frozenset({"test-model"}),
            )
            application.state.provider_registry = registry
            application.state.price_catalog = fake_price_catalog()
            yield
        await engine.dispose()

    if role == "api":
        app.router.lifespan_context = lifespan
        uvicorn.run(app, host="127.0.0.1", port=18131, access_log=False)
    else:
        workflow_worker.lifespan = lifespan
        asyncio.run(workflow_worker.main())


def main():
    """Accept commands until quit; print only counters and synthetic execution identities."""
    ctx = multiprocessing.get_context("spawn")
    web = Path(__file__).resolve().parents[2] / "web"
    db = Path(tempfile.mkdtemp(prefix="nexus-stream-")) / "fixture.db"
    key = secrets.token_urlsafe(32)
    with ctx.Manager() as shared:
        control = shared.dict(ready=False, requests=0, with_tool_result=0, interrupted=0, gate=0)
        objects = shared.dict()
        children = []
        frontend = None
        try:
            for role in ("api", "worker"):
                child = ctx.Process(target=serve, args=(role, db, key, objects, control))
                children.append(child)
                child.start()
                while not control["ready"]:
                    if not child.is_alive():
                        raise RuntimeError("Fixture startup failed")
                    time.sleep(0.1)
            frontend = subprocess.Popen(
                [
                    "node",
                    "node_modules/next/dist/bin/next",
                    "dev",
                    "--hostname",
                    "127.0.0.1",
                    "--port",
                    "3119",
                ],
                cwd=web,
                stdout=subprocess.DEVNULL,
                env={
                    **os.environ,
                    "NEXUSPILOT_API_KEY": key,
                    "NEXT_TELEMETRY_DISABLED": "1",
                    "NEXUSPILOT_API_URL": "http://127.0.0.1:18131",
                },
            )
            print("Fixture at http://127.0.0.1:3119", db, flush=True)
            while (command := input()) != "quit":
                if command in ("next", "done"):
                    control["gate"] = 1 if command == "next" else 2
                print(dict(control), flush=True)
                with sqlite3.connect(db) as conn:
                    for table, fields in (
                        ("llm_runs", "run_id, status"),
                        ("quick_response_executions", "response_execution_id, status"),
                        ("llm_agent_workflow_executions", "workflow_execution_id, status"),
                        ("llm_attempts", "run_id, status"),
                        ("llm_tool_calls", "tool_name, status"),
                        ("llm_messages", "run_id, role"),
                    ):
                        print(
                            table,
                            conn.execute(f"SELECT {fields} FROM {table}").fetchall(),
                            flush=True,
                        )
        finally:
            if frontend:
                frontend.terminate()
                frontend.wait(timeout=10)
            for child in children:
                child.terminate()
                child.join(timeout=5)


if __name__ == "__main__":
    main()
