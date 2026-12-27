"""Only a signed-in local account may edit its own login identity in place."""

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select
from test_authentication import (
    LOGIN_ORIGIN,
    TEST_PASSWORD,
    enable_browser_authentication,  # noqa: F401
    login,
    provision_user,
)

from nexuspilot_api.core.config import get_settings
from nexuspilot_api.features.identity.models.authentication import UserAuthenticationIdentity
from nexuspilot_api.features.identity.services import password_reset
from nexuspilot_api.models.identity import LlmSession

pytestmark = pytest.mark.usefixtures("enable_browser_authentication")
PROFILE = "/api/v1/auth/profile"
CHANGE = "/api/v1/auth/email/change"


def email_change(email: str) -> dict[str, str]:
    """Build an email change for the fixture user, never a client-selected owner."""
    return {"new_email": email, "confirm_email": email, "current_password": TEST_PASSWORD}


async def test_profile_edits_preserve_owner_identity_and_access(
    resource_client, test_database_session_factory
):
    """Edit both fields in place; keep the same signed-in user, scopes and conversation."""
    client = resource_client
    await provision_user(test_database_session_factory)
    async with test_database_session_factory() as db:
        identity_id = await db.scalar(select(UserAuthenticationIdentity.auth_identity_id))
        db.add(LlmSession(session_id="existing", user_id="authenticated-user", title="原有对话"))
        await db.commit()
    assert (await client.get(PROFILE)).status_code == 401
    principal = (await login(client)).json()
    headers = {"Origin": LOGIN_ORIGIN, "X-CSRF-Token": client.cookies["nexuspilot_csrf"]}
    before = await client.get(PROFILE)
    assert before.status_code == 200
    assert before.headers["cache-control"] == "no-store"
    assert before.json()["email"].lower() == "user@example.com"
    changed = await client.patch(PROFILE, headers=headers, json={"display_name": "  我的昵称  "})
    assert changed.json()["display_name"] == "我的昵称"
    email = await client.post(CHANGE, headers=headers, json=email_change("Personal@Example.test"))
    assert email.status_code == 200
    assert email.json() == {"email": "personal@example.test", "display_name": "我的昵称"}
    assert (await client.get("/api/v1/auth/me")).json() == {**principal, "display_name": "我的昵称"}
    assert (await login(client)).status_code == 401
    signed_in = await login(client, email="personal@example.test")
    assert signed_in.status_code == 200
    assert signed_in.json()["user_id"] == principal["user_id"]
    async with test_database_session_factory() as db:
        identity = (await db.scalars(select(UserAuthenticationIdentity))).one()
        assert identity.auth_identity_id == identity_id
        assert identity.email == identity.normalized_email == "personal@example.test"
        assert (await db.get(LlmSession, "existing")).user_id == principal["user_id"]


async def test_profile_refuses_spoofed_owner_invalid_proof_or_occupied_email(
    resource_client, test_database_session_factory
):
    """Reject cross-user assignment, CSRF failures and unusable addresses with no partial writes."""
    client = resource_client
    await provision_user(test_database_session_factory)
    await provision_user(test_database_session_factory, user_id="other", email="other@example.test")
    assert (await login(client)).status_code == 200
    before = await client.get(PROFILE)
    assert before.status_code == 200
    headers = {"Origin": LOGIN_ORIGIN, "X-CSRF-Token": client.cookies["nexuspilot_csrf"]}
    assert (await client.get(PROFILE, headers={"X-Application-Id": "other"})).status_code == 400
    assert (
        await client.patch(PROFILE, headers={"Origin": LOGIN_ORIGIN}, json={"display_name": "x"})
    ).status_code == 403
    for data in [{"display_name": "  "}, {"display_name": "x", "user_id": "other"}]:
        assert (await client.patch(PROFILE, headers=headers, json=data)).status_code == 422
    valid = email_change("new@example.test")
    denied = await client.post(
        CHANGE, headers={**headers, "Origin": "https://other.test"}, json=valid
    )
    assert denied.status_code == 403
    for payload, status in [
        ({**valid, "current_password": "wrong-password"}, 401),
        ({**valid, "user_id": "other"}, 422),
        ({**valid, "confirm_email": "different@example.test"}, 422),
        (email_change("Other@Example.test"), 409),
        (email_change("user@example.com"), 422),
        (email_change("bad,email@example.test"), 422),
    ]:
        result = await client.post(CHANGE, headers=headers, json=payload)
        assert result.status_code == status
        assert payload["current_password"] not in result.text
    assert (await client.get(PROFILE)).json() == before.json()
    assert (await login(client, email="other@example.test")).json()["user_id"] == "other"


async def test_email_change_password_failures_are_limited_per_login_identity(
    resource_client, test_database_session_factory, monkeypatch
):
    """Changing the proposed address cannot bypass the current password attempt limit."""
    client = resource_client
    monkeypatch.setattr(get_settings(), "authentication_login_failure_limit", 1)
    await provision_user(test_database_session_factory)
    assert (await login(client)).status_code == 200
    headers = {"Origin": LOGIN_ORIGIN, "X-CSRF-Token": client.cookies["nexuspilot_csrf"]}
    first = {**email_change("first@example.test"), "current_password": "incorrect"}
    assert (await client.post(CHANGE, headers=headers, json=first)).status_code == 401
    limited = await client.post(CHANGE, headers=headers, json=email_change("second@example.test"))
    assert limited.status_code == 429
    assert (await client.get(PROFILE)).json()["email"] == "user@example.com"


async def test_changing_email_invalidates_old_proof_even_if_the_address_is_restored(
    resource_client, test_database_session_factory, monkeypatch
):
    """A reversal of the mailbox change must not revive a proof issued before the first edit."""
    client = resource_client
    settings = get_settings()
    monkeypatch.setattr(settings, "password_reset_enabled", True)
    monkeypatch.setattr(settings, "registration_enabled", False)
    monkeypatch.setattr(
        settings, "registration_verification_key", SecretStr(Fernet.generate_key().decode())
    )
    mails = []

    async def deliver(email, code, settings, **kwargs):
        """Keep the synthetic code in memory and reject any unexpected second send below."""
        mails.append((email, code))

    monkeypatch.setattr(password_reset, "send_verification_email", deliver)
    await provision_user(test_database_session_factory)
    assert (await login(client)).status_code == 200
    headers = {"Origin": LOGIN_ORIGIN, "X-CSRF-Token": client.cookies["nexuspilot_csrf"]}
    old_email = "user@example.com"
    response = await client.post(
        "/api/v1/auth/password-reset/request", headers=headers, json={"email": old_email}
    )
    assert response.status_code == 200
    for address in ("other@example.test", old_email):
        result = await client.post(CHANGE, headers=headers, json=email_change(address))
        assert result.status_code == 200
    assert len(mails) == 1
    response = await client.post(
        "/api/v1/auth/password-reset/verify",
        headers=headers,
        json={"email": old_email, "code": mails[0][1], "new_password": "New-fixture-password!"},
    )
    assert response.status_code == 422
    assert (await login(client)).status_code == 200
