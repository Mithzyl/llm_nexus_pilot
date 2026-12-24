"""Run the real Nexus credential routes on 127.0.0.1:18147 with disposable synthetic logins.

Only for manual browser acceptance. The matching Next.js server uses 127.0.0.1:3147,
the fixture's non-secret development deployment marker and this loopback API URL.
All tables and keys disappear when this process exits. No model registry is initialized.
"""

import os
from contextlib import asynccontextmanager
from getpass import getpass


def serve() -> None:
    """Isolate the process before importing the database and accept a test-only login password."""
    import uvicorn

    for name in tuple(os.environ):
        if name.startswith("NEXUSPILOT_"):
            del os.environ[name]
    os.environ.update(
        NEXUSPILOT_DATABASE_URL="sqlite+aiosqlite:///:memory:",
        NEXUSPILOT_API_KEY="offline-browser-fixture-only",
        NEXUSPILOT_ENVIRONMENT="test",
        NEXUSPILOT_AUTHENTICATION_ENABLED="true",
        NEXUSPILOT_AUTHENTICATION_ALLOWED_ORIGINS="http://127.0.0.1:3147",
    )
    from nexuspilot_api.core.config import Settings, get_settings

    Settings.model_config["env_file"] = None
    get_settings.cache_clear()
    # As in production, initialize the API composition root before individual identity services.
    from nexuspilot_api.main import app

    if get_settings().database_url != "sqlite+aiosqlite:///:memory:":
        raise RuntimeError("Only in-memory SQLite is allowed")
    from fastapi.responses import JSONResponse

    from nexuspilot_api.features.identity.services.application_keys import (
        AccessPolicyInput,
        AppKeyInput,
        configure_access,
        issue_application_key,
    )
    from nexuspilot_api.features.identity.services.application_members import (
        MemberGrant,
        set_membership,
    )
    from nexuspilot_api.features.identity.services.authentication_service import (
        provision_local_password_user,
    )
    from nexuspilot_api.infrastructure.database import database_session_factory, engine
    from nexuspilot_api.models import Base

    if str(engine.url) != "sqlite+aiosqlite:///:memory:":
        raise RuntimeError("Only in-memory SQLite is allowed")
    password = getpass("Temporary fixture password: ")

    @asynccontextmanager
    async def setup(_app):
        """Seed an owner, a potential member and three separately authorized applications."""
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with database_session_factory() as db:
            for uid, label in (("owner", "林舟"), ("teammate", "周宁")):
                await provision_local_password_user(
                    db,
                    user_id=uid,
                    display_name=label,
                    email=f"{uid}@example.test",
                    password=password,
                )
            for app_id, role in (
                ("personal_assistant", "owner"),
                ("retail", "viewer"),
                ("travel", "developer"),
            ):
                await configure_access(
                    db,
                    app_id,
                    AccessPolicyInput(
                        models=["opencode/deepseek-v4.1-flash"],
                        delegated_interfaces=["standard", "ecosystem"],
                        token_limit=100000,
                        requests_per_minute=60,
                    ),
                )
                await set_membership(
                    db, app_id, None, MemberGrant(user_id="owner", role=role, expected_version=0)
                )
                await issue_application_key(db, app_id, AppKeyInput(name="已有服务"))
        yield
        await engine.dispose()

    @app.middleware("http")
    async def restrict(request, call_next):
        """Do not expose a model, operator endpoint, tool, business service or mail sender."""
        if request.url.path not in {
            "/health",
            "/api/v1/auth/login",
            "/api/v1/auth/logout",
            "/api/v1/auth/me",
            "/api/v1/auth/registration",
            "/api/v1/auth/password-reset",
            "/api/v1/me/application-keys",
            "/api/v1/me/account-links",
        } and not request.url.path.startswith("/api/v1/me/applications/"):
            return JSONResponse({"detail": "Not part of this fixture"}, status_code=404)
        return await call_next(request)

    app.router.lifespan_context = setup
    uvicorn.run(app, host="127.0.0.1", port=18147, access_log=False)


if __name__ == "__main__":
    serve()
