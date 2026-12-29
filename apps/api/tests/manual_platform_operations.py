"""Opt-in loopback operations drill. Only fresh containers and mock model transports.

Run with the API's test dependencies and PYTHONPATH=apps/api/src:packages/models/src.
Use 'arm', 'crash', optional 'race', 'status', 'verify', 'reject', 'done' (release Worker
stream), 'quit'. Wait for at least one 10s renewal before crashing the victim.
The ordinary and operator browser accounts are synthetic and work only in this fixture.
"""

import asyncio
import json
import multiprocessing
import os
import secrets
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

import httpx
import pymysql
from manual_stream_mysql_minio import API, provision
from manual_stream_recovery import ReplyStream

WEB = "http://127.0.0.1:3129"
LIVE = "http://127.0.0.1:18142"
VICTIM = "http://127.0.0.1:18141"
MODELS = ("test-model", "ops-standby")


async def seed(control, registry):
    """Set up synthetic accounts, an isolated App grant and a two-slot default pool."""
    from test_agent_workflows import registered_agent_test_model

    from nexuspilot_api.features.identity.services.application_keys import (
        AccessPolicyInput,
        AppKeyInput,
        configure_access,
        issue_application_key,
    )
    from nexuspilot_api.features.identity.services.authentication_service import (
        provision_local_password_user,
    )
    from nexuspilot_api.infrastructure.database import database_session_factory, engine
    from nexuspilot_api.models import LlmModelCatalogVersion
    from nexuspilot_api.models.base import utc_now
    from nexuspilot_api.schemas.model_pools import ModelPoolCreate
    from nexuspilot_api.services.model_pool_service import create_model_pool

    async with database_session_factory() as db:
        for name in ("ops", "reader"):
            await provision_local_password_user(
                db,
                user_id=name,
                display_name=name.title(),
                email=f"{name}@fixture.test",
                password="Only synthetic fixture 2026",
            )
        members = []
        for index, name in enumerate(MODELS):
            model = registered_agent_test_model(name)
            db.add(model)
            db.add(
                LlmModelCatalogVersion(
                    provider="openai",
                    model=name,
                    catalog_version="ops-check",
                    source="fixture",
                    confirmed_at=utc_now(),
                    context_window=131072,
                    supports_streaming=True,
                    supports_tools=True,
                    tokenizer_name="utf8_bytes_upper_bound",
                    tokenizer_version="v1",
                    capabilities_json={},
                )
            )
            await db.commit()
            members.append(
                dict(model_id=model.model_id, priority=10 + index * 10, max_concurrency=1)
            )
        await create_model_pool(
            db,
            registry,
            ModelPoolCreate(
                pool_id="operations", display_name="本地验证池", enabled=True, members=members
            ),
        )
        await configure_access(db, "fixture", AccessPolicyInput(token_limit=500000))
        key = await issue_application_key(db, "fixture", AppKeyInput(name="ops-fixture"))
        control["credential"] = key["key"]
    await engine.dispose()


def serve(role, settings, control, calls):
    """Use actual ASGI and Worker lifecycle hooks. The only model registry is in-memory HTTPX."""
    from nexuspilot_api.core import config

    current = config.Settings(_env_file=None, **settings)
    config.get_settings = lambda: current
    import uvicorn
    from conftest import fake_price_catalog
    from nexuspilot_models.contracts import ProviderName
    from nexuspilot_models.providers.openai_compatible import OpenAICompatibleChatProvider
    from nexuspilot_models.registry import ProviderRegistry
    from nexuspilot_models.transport import HttpTransport

    from nexuspilot_api import main
    from nexuspilot_api.commands import workflow_worker
    from nexuspilot_api.services.agent_file_tool_service import AgentFileToolService

    dispatch = AgentFileToolService.execute

    async def count_tool(self, **kwargs):
        """Count real tool dispatches separately from committed SQL Tool Call rows."""
        control["tool_dispatches"] += 1
        return await dispatch(self, **kwargs)

    AgentFileToolService.execute = count_tool

    async def respond(request):
        """Hold standard requests in the transport, or serve a deterministic tool round."""
        data = json.loads(request.content)
        assert request.url.host == "mock.invalid" and data["model"] in MODELS
        tool_result = any(m.get("tool_call_id") == "local-list" for m in data["messages"])
        tool = not tool_result and any(
            t["function"]["name"] == "list_run_files" for t in data.get("tools", [])
        )
        calls.append((role, data["model"], bool(data.get("stream")), tool, tool_result))
        if role == "victim" and not data.get("stream"):
            await asyncio.Event().wait()
        if control["reject"] and data["model"] == MODELS[0]:
            control["reject"] = False
            return httpx.Response(429, json={"error": {"message": "synthetic upstream rejection"}})
        if data.get("stream"):
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=ReplyStream(control, tool),
            )
        return httpx.Response(
            200,
            json={
                "id": "mock",
                "choices": [
                    {"message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
            },
        )

    mock = httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False)
    registry = ProviderRegistry()
    registry.register(
        ProviderName.OPENAI,
        OpenAICompatibleChatProvider(
            name=ProviderName.OPENAI,
            transport=HttpTransport(mock),
            base_url="https://mock.invalid",
            api_key="fixture-only",
            supports_reasoning_configuration=True,
        ),
        allowed_models=frozenset(MODELS),
    )
    main.create_provider_registry = lambda *_: registry
    main.create_price_catalog = lambda *_: fake_price_catalog()
    if role == "worker":
        asyncio.run(workflow_worker.main())
    else:
        if role == "live":
            asyncio.run(seed(control, registry))
        uvicorn.run(
            main.app,
            host="127.0.0.1",
            port=18141 if role == "victim" else 18142,
            log_level="warning",
            access_log=False,
        )


def wait_ready(url, process):
    """Avoid contacting anything except this drill's checked loopback listener."""
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if hasattr(process, "is_alive") and not process.is_alive():
            raise RuntimeError("Fixture process exited before listening")
        try:
            if httpx.get(url, trust_env=False, timeout=4).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    raise RuntimeError("Loopback readiness timeout")


def standard(control, base, stream=False):
    """Check the public contract with a temporary isolated App credential, never echo it."""
    try:
        result = httpx.post(
            base + "/v1/chat/completions",
            trust_env=False,
            timeout=160,
            headers={"Authorization": "Bearer " + control["credential"]},
            json={
                "model": "auto",
                "stream": stream,
                "messages": [{"role": "user", "content": "fixture only"}],
            },
        )
        return result.status_code
    except httpx.TransportError:
        return "interrupted"


def facts(sql, store, bucket):
    """Verify real object references without returning payloads or identifiers from credentials."""
    with pymysql.connect(**sql) as db, db.cursor() as cur:
        cur.execute("""
            SELECT r.run_id,r.status run_status,a.status attempt_status,a.model,a.request_type,
                   a.input_tokens,a.output_tokens,a.raw_request_uri,a.raw_response_uri,
                   s.interruption,TIMESTAMPDIFF(SECOND,NOW(),s.expires_at) AS ttl,
                   TIMESTAMPDIFF(SECOND,r.created_at,s.expires_at) AS renewed,
                   (SELECT COUNT(*) FROM llm_tool_calls t WHERE t.attempt_id=a.attempt_id) tools
            FROM llm_runs r JOIN llm_attempts a ON a.run_id=r.run_id
            LEFT JOIN standard_executions s ON s.run_id=r.run_id
            ORDER BY r.created_at, a.started_at
        """)
        rows = cur.fetchall()
    for row in rows:
        for field in ("raw_request_uri", "raw_response_uri"):
            uri = row.pop(field)
            if uri:
                assert uri.startswith(f"minio://{bucket}/")
                saved = store.stat_object(bucket, uri.removeprefix(f"minio://{bucket}/"))
                row[field.removesuffix("_uri") + "_bytes"] = saved.size
    return rows


async def compete(database_url, run_id):
    """Race two independent transactions on a naturally expired lease; never edit its clock."""
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from nexuspilot_api.models.operations import StandardExecution
    from nexuspilot_api.services.standard_ownership import close_standard_execution

    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    gate = asyncio.Barrier(2)

    async def contender():
        """Obtain a distinct MySQL connection before both attempt the same guarded update."""
        async with factory() as db:
            await db.connection()
            await gate.wait()
            return await close_standard_execution(db, run_id)

    try:
        async with asyncio.timeout(75):
            while True:
                async with factory() as db:
                    expired = await db.scalar(
                        select(StandardExecution.expires_at <= func.current_timestamp()).where(
                            StandardExecution.run_id == run_id
                        )
                    )
                if expired:
                    break
                await asyncio.sleep(0.15)
            results = await asyncio.gather(contender(), contender())
            print("Concurrent close counts (normal monitor also running):", results, flush=True)
            assert sum(results) <= 1
    finally:
        await engine.dispose()


def run():
    """Leave the isolated storage intact and stop only child processes started here."""
    for key in tuple(os.environ):
        if key.startswith("NEXUSPILOT_"):
            del os.environ[key]
    for port in (3129, 18141, 18142):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    ctx = multiprocessing.get_context("spawn")
    with ExitStack() as stack:
        sql, infrastructure, store = provision(stack)
        settings = dict(
            **infrastructure,
            environment="test",
            api_key=secrets.token_urlsafe(36),
            internal_api_key=secrets.token_urlsafe(36),
            workflow_execution_backend="worker",
            authentication_enabled=True,
            authentication_allowed_origins=WEB,
            registration_enabled=False,
            operations_user_ids=["ops"],
            default_model_pool="operations",
            model_pool_allowed_providers=["openai"],
            model_pool_cooldown_seconds=5,
            model_idle_timeout_seconds=300,
        )
        manager = stack.enter_context(ctx.Manager())
        control = manager.dict(tool_dispatches=0, reject=False, gate=0, interrupted=0)
        calls = manager.list()
        processes = {}
        for role in ("live", "victim", "worker"):
            process = ctx.Process(target=serve, args=(role, settings, control, calls))
            process.start()
            processes[role] = process
            stack.callback(process.join, 6)
            stack.callback(process.terminate)
            if role != "worker":
                wait_ready((LIVE if role == "live" else VICTIM) + "/health", process)
        frontend = subprocess.Popen(
            [
                "node",
                "node_modules/next/dist/bin/next",
                "dev",
                "--hostname",
                "127.0.0.1",
                "--port",
                "3129",
            ],
            cwd=API.parent / "web",
            stdout=subprocess.DEVNULL,
            env={
                **os.environ,
                "NEXUSPILOT_API_URL": LIVE,
                "NEXUSPILOT_API_KEY": settings["api_key"],
                "NEXT_TELEMETRY_DISABLED": "1",
            },
        )
        stack.callback(frontend.wait, timeout=12)
        stack.callback(frontend.terminate)
        wait_ready(WEB + "/settings/models", frontend)
        assert not httpx.get(WEB + "/api/nexus/auth/registration", trust_env=False).json()[
            "enabled"
        ]
        print("Ready", WEB, "API/Worker PIDs", {k: v.pid for k, v in processes.items()}, flush=True)
        executor = ThreadPoolExecutor(2)
        stack.callback(executor.shutdown, wait=False)
        pending = []

        def records():
            """Read the disposable SQL schema and object bucket only."""
            return facts(sql, store, infrastructure["minio_bucket"])

        while (action := input().strip()) != "quit":
            if action == "arm" and not pending:
                for stream in (False, True):
                    pending.append(executor.submit(standard, control, VICTIM, stream))
                    deadline = time.monotonic() + 10
                    while len([c for c in calls if c[0] == "victim"]) < len(pending):
                        if time.monotonic() > deadline:
                            raise RuntimeError("No observed mock dispatch")
                        time.sleep(0.1)
                code = standard(control, LIVE)
                print("Busy response", code, flush=True)
                assert code == 503
            if action == "crash" and pending and processes["victim"].is_alive():
                assert len([c for c in calls if c[0] == "victim"]) == 2
                processes["victim"].kill()
                processes["victim"].join(6)
                print("Disconnected", [item.result(5) for item in pending], flush=True)
            if action == "race" and pending and not processes["victim"].is_alive():
                target = next(r for r in records() if r["request_type"] == "standard_stream")
                asyncio.run(compete(infrastructure["database_url"], target["run_id"]))
            if action == "done":
                control["gate"] = 2
            if action == "verify":
                interrupted = [r for r in records() if r["interruption"]]
                assert len(interrupted) == 2 and all(
                    r["attempt_status"] == "OUTCOME_UNKNOWN"
                    and r["run_status"] == "FAILED"
                    and r["raw_request_bytes"] > 0
                    and r["renewed"] > 60
                    for r in interrupted
                )
                assert len([c for c in calls if c[0] in ("live", "victim")]) == 2
                assert standard(control, LIVE) == 200
                assert calls[-1][:2] == ("live", MODELS[0])
                print("Recovered after two lost calls; one new admission", flush=True)
            if action == "reject":
                control["reject"] = True
                assert standard(control, LIVE) == 200
                assert [c[1] for c in calls[-2:]] == list(MODELS)
            print(
                "STATUS",
                json.dumps(
                    {
                        "calls": list(calls),
                        "tools": control["tool_dispatches"],
                        "worker_alive": processes["worker"].is_alive(),
                        "rows": records(),
                    }
                ),
                flush=True,
            )


if __name__ == "__main__":
    run()
