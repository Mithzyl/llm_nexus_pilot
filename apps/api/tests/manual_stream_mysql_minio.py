"""Local stream acceptance with dedicated MySQL and MinIO; no production API or provider keys.

From the repo root, run with PYTHONPATH=apps/api/src:packages/models/src and API Python.
The two loopback-only containers use locally installed images and new, private credentials.
Use 'stats', 'next', 'done' and 'quit' on stdin. Quit stops only these test processes and
containers; the isolated data is retained. No existing database or bucket is reused.
"""

import json
import multiprocessing
import os
import secrets
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

import httpx
import pymysql
from alembic import command
from alembic.config import Config
from manual_stream_recovery import serve
from minio import Minio

API = Path(__file__).resolve().parents[1]
DATABASE = "stream_check"


def docker(*args, values=None):
    """Keep credential values off the command line; target only local Docker Desktop."""
    return subprocess.check_output(
        ["docker", "--context", "desktop-linux", *args],
        env={**os.environ, **(values or {})},
        text=True,
        timeout=35,
    ).strip()


def start_container(stack, name, image, port, values, *command_args):
    """Allocate a fresh loopback port, tracking only the container this run actually created."""
    env = [arg for key in values for arg in ("-e", key)]
    identity = docker(
        "run",
        "--pull=never",
        "--name",
        name,
        "-d",
        "-p",
        f"127.0.0.1::{port}",
        *env,
        image,
        *command_args,
        values=values,
    )
    stack.callback(docker, "stop", identity)
    host, number = docker("port", identity, f"{port}/tcp").rsplit(":", 1)
    if host != "127.0.0.1":
        raise RuntimeError("Expected a single private loopback port")
    return int(number)


def provision(stack):
    """Build an empty schema with the real migrations, never the SQLite metadata shortcut."""
    from nexuspilot_api.core import config

    suffix = secrets.token_hex(5)
    password, token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    port = start_container(
        stack,
        f"nexus-stream-mysql-{suffix}",
        "mysql:8.4",
        3306,
        {
            "MYSQL_DATABASE": DATABASE,
            "MYSQL_USER": DATABASE,
            "MYSQL_PASSWORD": password,
            "MYSQL_ROOT_PASSWORD": secrets.token_urlsafe(36),
        },
    )
    objects = start_container(
        stack,
        f"nexus-stream-minio-{suffix}",
        "minio/minio:RELEASE.2025-06-13T11-33-47Z",
        9000,
        {"MINIO_ROOT_USER": DATABASE, "MINIO_ROOT_PASSWORD": token},
        "server",
        "/data",
    )
    sql = dict(
        host="127.0.0.1",
        port=port,
        user=DATABASE,
        password=password,
        database=DATABASE,
        connect_timeout=2,
        autocommit=True,
        cursorclass=pymysql.cursors.DictCursor,
    )
    settings = dict(
        database_url=f"mysql+aiomysql://{DATABASE}:{password}@127.0.0.1:{port}/{DATABASE}",
        minio_endpoint=f"127.0.0.1:{objects}",
        minio_access_key=DATABASE,
        minio_secret_key=token,
        minio_secure=False,
        minio_bucket=f"stream-{suffix}",
    )
    for _ in range(80):
        try:
            with pymysql.connect(**sql) as db, db.cursor() as cursor:
                if cursor.execute("SHOW TABLES"):
                    raise RuntimeError("Refusing to reuse a MySQL schema")
                cursor.execute("SELECT VERSION() AS mysql_version")
                version = cursor.fetchone()["mysql_version"]
            with httpx.Client(trust_env=False, timeout=2) as client:
                client.get(f"http://127.0.0.1:{objects}/minio/health/ready").raise_for_status()
            break
        except (pymysql.OperationalError, httpx.HTTPError):
            time.sleep(0.5)
    else:
        raise RuntimeError("Local MySQL/MinIO did not become ready")
    store = Minio(settings["minio_endpoint"], access_key=DATABASE, secret_key=token, secure=False)
    store.make_bucket(settings["minio_bucket"])
    config.get_settings = lambda: config.Settings(_env_file=None, **settings)
    migration = Config(str(API / "alembic.ini"))
    migration.set_main_option("script_location", str(API / "migrations"))
    command.upgrade(migration, "head")
    with pymysql.connect(**sql) as db, db.cursor() as cursor:
        cursor.execute("SELECT version_num FROM alembic_version")
        print(
            "MySQL",
            version,
            "migration",
            cursor.fetchone()["version_num"],
            "isolated pair",
            suffix,
            flush=True,
        )
    return sql, settings, store


def audit(sql, bucket, store):
    """Read actual event bodies and final messages by MySQL reference; print no raw payloads."""

    def read(uri):
        """Reject unexpected endpoints even for a synthetic record."""
        prefix = f"minio://{bucket}/"
        if not uri.startswith(prefix):
            raise ValueError("Unexpected storage scope")
        response = store.get_object(bucket, uri[len(prefix) :])
        try:
            return json.loads(response.read())
        finally:
            response.close()
            response.release_conn()

    with pymysql.connect(**sql) as db, db.cursor() as cur:
        cur.execute("""
            SELECT r.run_id,r.status AS run_status,
              COALESCE(q.response_execution_id,w.workflow_execution_id) AS execution_id,
              IF(q.response_execution_id IS NULL,'agent','quick') AS mode,
              COALESCE(q.status,w.status) AS status,
              (SELECT COUNT(*) FROM llm_attempts a WHERE a.run_id=r.run_id) AS model_calls,
              (SELECT COUNT(*) FROM llm_attempts a WHERE a.run_id=r.run_id
                AND a.status='OUTCOME_UNKNOWN') AS unknown_attempts,
              (SELECT COUNT(*) FROM llm_tool_calls t JOIN llm_attempts a
                ON t.attempt_id=a.attempt_id WHERE a.run_id=r.run_id) AS tool_calls
            FROM llm_runs r LEFT JOIN quick_response_executions q ON r.run_id=q.run_id
              LEFT JOIN llm_agent_workflow_executions w ON r.run_id=w.run_id
            ORDER BY r.created_at,r.run_id
        """)
        rows = list(cur.fetchall())
        for row in rows:
            identity = row["execution_id"]
            if row["mode"] == "quick":
                cur.execute(
                    "SELECT body_uri FROM quick_response_events "
                    "WHERE response_execution_id=%s ORDER BY sequence",
                    (identity,),
                )
                events = [read(item["body_uri"]) for item in cur.fetchall()]
                parts = [e["data"]["delta"] for e in events if e["type"] == "response.text.delta"]
            else:
                cur.execute(
                    "SELECT body_ref_json FROM llm_agent_workflow_events "
                    "WHERE workflow_execution_id=%s AND event_type='agent.answer.delta' "
                    "ORDER BY event_sequence",
                    (identity,),
                )
                parts = [
                    read(json.loads(item["body_ref_json"])["uri"])["fields"]["public_payload_json"][
                        "text_delta"
                    ]
                    for item in cur.fetchall()
                ]
            row["minio_deltas"] = len(parts)
            row["ordered_prefix"] = (
                parts == ["起始段甲。", "中间段乙。", "收尾段丙。"][: len(parts)]
            )
            cur.execute(
                "SELECT message_id,content_text,body_ref_json FROM llm_messages "
                "WHERE run_id=%s AND role='ASSISTANT'",
                (row["run_id"],),
            )
            messages = cur.fetchall()
            row["final_messages"] = len(messages)
            for item in messages:
                body = read(json.loads(item["body_ref_json"])["uri"])
                row["final_matches_minio"] = (
                    not item["content_text"]
                    and body["record_id"] == item["message_id"]
                    and body["fields"]["content_text"] == "".join(parts)
                )
        return rows


def main():
    """Run independent processes on loopback; only fixture-owned resources are stopped on exit."""
    for name in list(os.environ):
        if name.startswith("NEXUSPILOT_"):
            del os.environ[name]
    ctx = multiprocessing.get_context("spawn")
    key = secrets.token_urlsafe(32)
    with ExitStack() as stack:
        sql, settings, store = provision(stack)
        shared = stack.enter_context(ctx.Manager())
        control = shared.dict(
            ready=False, requests=0, with_tool_result=0, tool_dispatches=0, interrupted=0, gate=0
        )
        for role in ("api", "worker"):
            process = ctx.Process(
                target=serve,
                args=(role, None, key, None, control),
                kwargs={"infrastructure": settings},
            )
            process.start()
            stack.callback(process.join, 6)
            stack.callback(process.terminate)
            print(role, "pid", process.pid, flush=True)
            deadline = time.monotonic() + 25
            while not control["ready"]:
                if not process.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("API startup failed")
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
            cwd=API.parent / "web",
            stdout=subprocess.DEVNULL,
            env={
                **os.environ,
                "NEXUSPILOT_API_KEY": key,
                "NEXT_TELEMETRY_DISABLED": "1",
                "NEXUSPILOT_API_URL": "http://127.0.0.1:18131",
            },
        )
        stack.callback(frontend.wait, timeout=10)
        stack.callback(frontend.terminate)
        print("Fixture at http://127.0.0.1:3119", flush=True)
        while (action := input()) != "quit":
            if action in ("next", "done"):
                control["gate"] = 1 if action == "next" else 2
            print("COUNTERS", json.dumps(dict(control)), flush=True)
            if action == "stats":
                print("RUNS", json.dumps(audit(sql, settings["minio_bucket"], store)), flush=True)


if __name__ == "__main__":
    main()
