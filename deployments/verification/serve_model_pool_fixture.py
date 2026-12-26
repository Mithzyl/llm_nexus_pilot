"""Run an isolated MySQL/MinIO + API + independent Worker + Web pool acceptance exercise."""

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pymysql
from cryptography.fernet import Fernet
from dotenv import dotenv_values
from pool_provider_fixture import (
    SECONDARY,
    TARGETS,
    ProviderLedger,
    start_provider,
)

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps/api"
WEB = ROOT / "apps/web"
API_URL = "http://127.0.0.1:18038"
WEB_URL = "http://127.0.0.1:3138"
MYSQL_PORT = 13358


def docker(*args, overrides=None):
    """Use only the local Docker daemon and the preinstalled image, never a remote context."""
    return subprocess.check_output(
        ["docker", "--context", "desktop-linux", *args],
        env={**os.environ, **(overrides or {})},
        text=True,
    ).strip()


def start_mysql(name, password):
    """Create a dedicated loopback MySQL; never use or change the development DB account."""
    docker(
        "run",
        "--pull=never",
        "-d",
        "--name",
        name,
        "-p",
        f"127.0.0.1:{MYSQL_PORT}:3306",
        "-e",
        "MYSQL_DATABASE=pool_check",
        "-e",
        "MYSQL_USER=pool_check",
        "-e",
        "MYSQL_PASSWORD",
        "-e",
        "MYSQL_ROOT_PASSWORD",
        "mysql:8.4",
        overrides={
            "MYSQL_PASSWORD": password,
            "MYSQL_ROOT_PASSWORD": secrets.token_urlsafe(36),
        },
    )


def connect(password):
    """Open only the synthetic schema; on collision a fresh random password fails closed."""
    return pymysql.connect(
        host="127.0.0.1",
        port=MYSQL_PORT,
        user="pool_check",
        password=password,
        database="pool_check",
        connect_timeout=2,
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
    )


def configuration(name, password):
    """Use local MinIO only, isolate all app, tool and provider credentials from development."""
    settings = dotenv_values(API / ".env")
    if settings["NEXUSPILOT_MINIO_ENDPOINT"] not in {
        "localhost:9000",
        "127.0.0.1:9000",
    }:
        raise RuntimeError("Expected local MinIO")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("NEXUSPILOT_") and not k.lower().endswith("_proxy")
    }
    env.update(
        {
            "NO_PROXY": "127.0.0.1,localhost",
            "NEXT_TELEMETRY_DISABLED": "1",
            "NEXUSPILOT_DATABASE_URL": f"mysql+aiomysql://pool_check:{password}@127.0.0.1:{MYSQL_PORT}/pool_check",
            "NEXUSPILOT_ENVIRONMENT": "development",
            "NEXUSPILOT_MINIO_ENDPOINT": "127.0.0.1:9000",
            "NEXUSPILOT_MINIO_ACCESS_KEY": settings["NEXUSPILOT_MINIO_ACCESS_KEY"],
            "NEXUSPILOT_MINIO_SECRET_KEY": settings["NEXUSPILOT_MINIO_SECRET_KEY"],
            "NEXUSPILOT_MINIO_SECURE": "false",
            "NEXUSPILOT_MINIO_BUCKET": name,
            "NEXUSPILOT_API_KEY": secrets.token_urlsafe(32),
            "NEXUSPILOT_INTERNAL_API_KEY": secrets.token_urlsafe(32),
            "NEXUSPILOT_WORKFLOW_EXECUTION_BACKEND": "worker",
            "NEXUSPILOT_AUTHENTICATION_ENABLED": "false",
            "NEXUSPILOT_REGISTRATION_ENABLED": "false",
            "NEXUSPILOT_AUTHENTICATION_ALLOWED_ORIGINS": WEB_URL,
            "NEXUSPILOT_APP_TOOLS_JSON": "{}",
            "NEXUSPILOT_MCP_CONNECTIONS_JSON": "{}",
            "NEXUSPILOT_MEMORY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "NEXUSPILOT_PROVIDER_CONTINUATION_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "NEXUSPILOT_PYTHON_EXECUTION_USER_IDS": "[]",
            "NEXUSPILOT_WEB_TOOL_ALLOWED_USER_IDS": "",
            "NEXUSPILOT_WEB_SEARCH_API_KEY": "",
            "NEXUSPILOT_TAVILY_API_KEY": "",
            "NEXUSPILOT_DEFAULT_MODEL_POOL": "local-p03",
            "NEXUSPILOT_MODEL_POOL_ALLOWED_PROVIDERS": json.dumps(list(TARGETS)),
            "NEXUSPILOT_MODEL_POOL_COOLDOWN_SECONDS": "45",
            "NEXUSPILOT_MODEL_IDLE_TIMEOUT_SECONDS": "170",
            "NEXUSPILOT_MODEL_PRICING_JSON": json.dumps(
                {
                    f"{provider}/{model}": {
                        "input_per_million": 1,
                        "output_per_million": 2,
                    }
                    for provider, (model, _) in TARGETS.items()
                }
            ),
        }
    )
    for provider in (
        "openai",
        "openai_compatible",
        "opencode",
        "deepseek",
        "strata",
        "anthropic",
        "gemini",
    ):
        env[f"NEXUSPILOT_{provider.upper()}_API_KEY"] = (
            secrets.token_hex(12) if provider in TARGETS else ""
        )
        env[f"NEXUSPILOT_{provider.upper()}_MODELS"] = TARGETS.get(provider, ("",))[0]
    return env


def initialize(env, password):
    """Migrate a new database and replace the default endpoint before starting any consumers."""
    for _ in range(80):
        try:
            with connect(password) as db, db.cursor() as q:
                q.execute("SHOW TABLES")
                if q.fetchone():
                    raise RuntimeError("Expected a fresh isolated database")
            break
        except pymysql.OperationalError:
            time.sleep(0.5)
    else:
        raise RuntimeError("Isolated MySQL not ready")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=API,
        env=env,
        check=True,
    )
    with connect(password) as db, db.cursor() as q:
        q.execute("SELECT version_num FROM alembic_version")
        version = q.fetchone()["version_num"]
        q.execute("UPDATE llm_provider_endpoints SET enabled=0")
        for provider, (_, port) in TARGETS.items():
            q.execute(
                "INSERT INTO llm_provider_endpoints "
                "(provider_endpoint_id,provider,base_url,enabled) VALUES(UUID(),%s,%s,1)",
                (provider, f"http://127.0.0.1:{port}/v1"),
            )
        q.execute("SELECT provider,base_url FROM llm_provider_endpoints WHERE enabled")
        if {r["provider"]: r["base_url"] for r in q.fetchall()} != {
            p: f"http://127.0.0.1:{port}/v1" for p, (_, port) in TARGETS.items()
        }:
            raise RuntimeError("Refuse non-fixture destinations")
    print("Migrated isolated MySQL:", version)


def wait_http(url, child):
    """Fail early when a supervised local process exits or does not become ready."""
    with httpx.Client(trust_env=False, timeout=10) as client:
        for _ in range(60):
            if child.poll() is not None:
                raise RuntimeError("Child exited")
            try:
                if client.get(url).is_success:
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.4)
    raise RuntimeError("Local service did not start")


def register_pool(env):
    """Use public operator contracts for all models, capabilities, the pool and the fixture App."""
    headers = {
        "X-API-Key": env["NEXUSPILOT_API_KEY"],
        "X-Internal-API-Key": env["NEXUSPILOT_INTERNAL_API_KEY"],
    }
    with httpx.Client(
        base_url=API_URL + "/api/v1/internal/", headers=headers, trust_env=False
    ) as api:
        members = []
        for priority, (provider, (name, _)) in enumerate(TARGETS.items(), start=1):
            row = (
                api.post(
                    "models",
                    json={
                        "provider": provider,
                        "model_identifier": name,
                        "display_name": name,
                    },
                )
                .raise_for_status()
                .json()
            )
            members.append(
                {
                    "model_id": row["model_id"],
                    "priority": priority * 10,
                    "max_concurrency": 1,
                }
            )
            api.post(
                "model-catalog-versions",
                json={
                    "provider": provider,
                    "model": name,
                    "catalog_version": "pool-local",
                    "source": "fixture",
                    "context_window": 131072,
                    "supports_tools": True,
                    "supports_streaming": True,
                    "tokenizer_name": "utf8_bytes_upper_bound",
                    "tokenizer_version": "v1",
                },
            ).raise_for_status()
        api.post(
            "model-pools",
            json={
                "pool_id": "local-p03",
                "display_name": "Offline acceptance",
                "enabled": True,
                "requirements": {"requires_streaming": True, "requires_tools": True},
                "members": members,
            },
        ).raise_for_status()
        pool = api.get("model-pools/local-p03").raise_for_status().json()
        if [m["provider"] for m in pool["members"]] != list(TARGETS):
            raise RuntimeError("Pool not in configured order")
        api.put(
            "applications/pool_fixture/access",
            json={"models": ["default"], "token_limit": 100000},
        ).raise_for_status()
        issued = (
            api.post(
                "applications/pool_fixture/keys",
                json={
                    "name": "fixture",
                    "interfaces": ["standard"],
                },
            )
            .raise_for_status()
            .json()
        )
        return issued["key"]


def chat(case, key):
    """Check the actual standard endpoint; never emit the service credential or raw reply."""
    if case not in {"PARALLEL", "COOLDOWN", "RECOVER", "UNKNOWN"}:
        raise ValueError("Unexpected case")
    with httpx.Client(trust_env=False, timeout=15) as api:
        result = api.post(
            API_URL + "/v1/chat/completions",
            headers={"Authorization": "Bearer " + key},
            json={
                "model": "default",
                "messages": [{"role": "user", "content": "P03-" + case}],
            },
        )
        data = result.json()
        print(
            "STANDARD",
            case,
            result.status_code,
            data.get("id"),
            data.get("usage"),
            data.get("error", {}).get("type"),
        )


def hold_spare():
    """Use the non-streaming Responses path to occupy the spare while the Worker holds primary.

    Run from another terminal during P03-BUSY. Only accept the fixture's catalog and
    a visible secondary preview. The caller must release BUSY from the first terminal.
    """
    with httpx.Client(
        base_url=WEB_URL + "/api/nexus/",
        headers={"Origin": WEB_URL},
        trust_env=False,
        timeout=165,
    ) as web:
        entries = web.get("models?requires_streaming=true").raise_for_status().json()
        expected = {(p, model, "pool-local", True) for p, (model, _) in TARGETS.items()}
        actual = {
            (
                e["provider"],
                e["model_identifier"],
                e["catalog_version"],
                e["pool_routing"],
            )
            for e in entries
        }
        if actual != expected or [
            e["provider"] for e in entries if e["is_default"]
        ] != [SECONDARY]:
            raise RuntimeError("Expected the isolated pool with the primary occupied")
        label = "P03-BUSY inline"
        session = (
            web.post(
                "sessions",
                json={"title": label, "idempotency_key": secrets.token_hex(16)},
            )
            .raise_for_status()
            .json()
        )
        turn = (
            web.post(
                f"sessions/{session['session_id']}/turns",
                json={"content_text": label, "idempotency_key": secrets.token_hex(16)},
            )
            .raise_for_status()
            .json()
        )
        run_id = turn["run"]["run_id"]
        print("INLINE", run_id, flush=True)
        result = (
            web.post(
                "responses",
                json={
                    "run_id": run_id,
                    "current_user_message_id": turn["message"]["message_id"],
                    "model": "default",
                    "input": label,
                    "stream": False,
                    "timeout_seconds": None,
                    "idempotency_key": secrets.token_hex(16),
                },
            )
            .raise_for_status()
            .json()
        )
        print("INLINE COMPLETED", run_id, result["usage"])


def audit(password):
    """Compare submitted constraints with resolved controls, never reading messages or secrets."""
    queries = {
        "route": (
            "SELECT run_id,target,entry_point,decisions_json,requirements_json "
            "FROM llm_run_model_routes ORDER BY created_at"
        ),
        "run": "SELECT run_id,status,cost_used FROM llm_runs ORDER BY created_at",
        "attempt": (
            "SELECT run_id,attempt_id,model,status,error_code,input_tokens,output_tokens,"
            "estimated_cost,context_build_id,reasoning_source,reasoning_enabled,reasoning_effort "
            "FROM llm_attempts ORDER BY started_at"
        ),
        "tools": "SELECT attempt_id,tool_name,status,provider_tool_call_id FROM llm_tool_calls",
        "quick": "SELECT run_id,status,response_execution_id,lease_version FROM quick_response_executions",
        "agent": "SELECT run_id,workflow_execution_id,status,model_call_count,execution_backend FROM llm_agent_workflow_executions",
        "messages": "SELECT run_id,session_id,role,count(*) AS total FROM llm_messages GROUP BY run_id,session_id,role",
    }
    with connect(password) as db, db.cursor() as q:
        result = {}
        for key, sql in queries.items():
            q.execute(sql)
            result[key] = list(q.fetchall())
        for row in result["route"]:
            row["decisions"] = json.loads(row.pop("decisions_json"))
            row["requested_reasoning"] = json.loads(row.pop("requirements_json"))[
                "reasoning"
            ]
    return result


def supervise():
    """Own the temporary local stack and leave its evidence intact on normal shutdown."""
    name = "nexus-p03-" + secrets.token_hex(5)
    password = secrets.token_urlsafe(30)
    env = configuration(name, password)
    ledger = ProviderLedger()
    processes = []
    servers = []
    started = False

    def spawn(args, cwd, child_env):
        """Start a child with a different process ID, without handing it the input terminal."""
        process = subprocess.Popen(
            args, cwd=cwd, env=child_env, stdin=subprocess.DEVNULL
        )
        processes.append(process)
        return process

    try:
        if not docker(
            "context",
            "inspect",
            "desktop-linux",
            "--format",
            "{{.Endpoints.docker.Host}}",
        ).startswith("unix://"):
            raise RuntimeError("Only local Docker Desktop is supported")
        for port in (MYSQL_PORT, 18038, 3138):
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", port))
        for provider in TARGETS:
            servers.append(start_provider(ledger, provider))
        print("Isolated container and bucket", name, flush=True)
        start_mysql(name, password)
        started = True
        initialize(env, password)
        api = spawn(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "nexuspilot_api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "18038",
                "--no-access-log",
            ],
            API,
            env,
        )
        wait_http(API_URL + "/health", api)
        key = register_pool(env)
        worker = spawn(
            [sys.executable, "-m", "nexuspilot_api.commands.workflow_worker"], API, env
        )
        web = spawn(
            [
                str(WEB / "node_modules/.bin/next"),
                "dev",
                "--hostname",
                "127.0.0.1",
                "-p",
                "3138",
            ],
            WEB,
            {
                **os.environ,
                "NEXT_TELEMETRY_DISABLED": "1",
                "NEXUSPILOT_API_KEY": env["NEXUSPILOT_API_KEY"],
                "NEXUSPILOT_API_URL": API_URL,
            },
        )
        wait_http(WEB_URL, web)
        print(
            "READY",
            name,
            "API",
            api.pid,
            "WORKER",
            worker.pid,
            "WEB",
            web.pid,
            flush=True,
        )
        for command in sys.stdin:
            cmd = command.strip()
            if cmd == "stop":
                break
            try:
                if cmd == "calls":
                    print("CALLS", json.dumps(ledger.snapshot()))
                elif cmd.startswith("release "):
                    ledger.gates[cmd.split()[1]].set()
                    print("RELEASED", cmd.split()[1])
                elif cmd == "audit":
                    print(
                        "AUDIT",
                        json.dumps(
                            {
                                "mysql": audit(password),
                                "http": ledger.snapshot(),
                                "alive": [p.poll() is None for p in processes],
                            },
                            default=str,
                            separators=(",", ":"),
                        ),
                    )
                elif cmd == "usage":
                    with httpx.Client(
                        trust_env=False,
                        headers={
                            "X-API-Key": env["NEXUSPILOT_API_KEY"],
                            "X-Internal-API-Key": env["NEXUSPILOT_INTERNAL_API_KEY"],
                        },
                    ) as client:
                        usage = (
                            client.get(
                                API_URL
                                + "/api/v1/internal/applications/pool_fixture/usage"
                            )
                            .raise_for_status()
                            .json()
                        )
                        print(
                            "USAGE",
                            json.dumps({k: v for k, v in usage.items() if k != "keys"}),
                        )
                elif cmd:
                    chat(cmd, key)
            except (ValueError, httpx.HTTPError, pymysql.Error, KeyError) as error:
                print("Command failed:", type(error).__name__)
            sys.stdout.flush()
    finally:
        for gate in ledger.gates.values():
            gate.set()
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=20)
        for server in servers:
            server.shutdown()
            server.server_close()
        if started:
            print("Stopped", docker("stop", name))


if __name__ == "__main__":
    if sys.argv[1:] == ["--hold-spare"]:
        hold_spare()
    elif len(sys.argv) == 1:
        supervise()
    else:
        raise SystemExit("usage: serve_model_pool_fixture.py [--hold-spare]")
