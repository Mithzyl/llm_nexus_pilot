"""Edit a local browser identity without moving its resources, keys or App memberships."""

import asyncio
import re
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nexuspilot_api.core.config import Settings
from nexuspilot_api.core.errors import (
    AuthenticationRateLimitError,
    AuthenticationRequiredError,
    InvalidAuthenticationCredentialsError,
    InvalidRequestError,
    ResourceConflictError,
)
from nexuspilot_api.features.identity.models.authentication import (
    AuthenticationAuditEvent,
    UserAuthenticationIdentity,
    UserLoginSession,
    UserPasswordCredential,
)
from nexuspilot_api.features.identity.models.password_reset import PasswordResetChallenge
from nexuspilot_api.features.identity.schemas.authentication import AccountProfileRead
from nexuspilot_api.features.identity.services.authentication_service import (
    _as_utc,
    normalize_login_email,
)
from nexuspilot_api.features.identity.services.password_hasher import verify_password
from nexuspilot_api.models import User
from nexuspilot_api.models.base import utc_now


def _new_login_address(address: str, confirmation: str) -> str:
    """Accept one simple SMTP mailbox; do not alter legacy address matching at sign-in."""
    email = normalize_login_email(address)
    local, domain = email.split("@")
    if (
        not address.strip().isascii()
        or len(local) > 64
        or not re.fullmatch(
            r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*", local
        )
        or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in domain.split(".")
        )
    ):
        raise InvalidRequestError("请输入有效的登录邮箱。")
    if email != normalize_login_email(confirmation):
        raise InvalidRequestError("两次输入的邮箱不一致。")
    return email


async def _local_account(
    db: AsyncSession, session: UserLoginSession, *, lock: bool = False
) -> tuple[UserAuthenticationIdentity, User]:
    """Resolve exactly the login identity in this session; recheck revocation before writing."""
    query = (
        select(UserAuthenticationIdentity, User)
        .join(User, User.user_id == UserAuthenticationIdentity.user_id)
        .where(
            UserAuthenticationIdentity.auth_identity_id == session.auth_identity_id,
            UserAuthenticationIdentity.identity_provider == "local_password",
            UserAuthenticationIdentity.is_verified.is_(True),
            User.user_id == session.user_id,
            User.is_active.is_(True),
        )
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    account = (await db.execute(query)).one_or_none()
    if lock:
        await db.refresh(session, with_for_update=True)
    now = utc_now()
    if (
        account is None
        or session.revoked_at is not None
        or _as_utc(session.idle_expires_at) <= now
        or _as_utc(session.absolute_expires_at) <= now
    ):
        raise AuthenticationRequiredError("登录会话无效或已过期。")
    return account[0], account[1]


async def get_account_profile(db: AsyncSession, session: UserLoginSession) -> AccountProfileRead:
    """Show the mailbox bound to this browser login, not another identity of the same user."""
    identity, user = await _local_account(db, session)
    return AccountProfileRead(display_name=user.display_name, email=identity.normalized_email)


def _audit(session: UserLoginSession, event: str, outcome: str) -> AuthenticationAuditEvent:
    """Record account activity without the nickname, addresses, password or proof."""
    return AuthenticationAuditEvent(
        user_id=session.user_id,
        auth_identity_id=session.auth_identity_id,
        login_session_id=session.login_session_id,
        event_type=event,
        outcome=outcome,
    )


async def change_display_name(
    db: AsyncSession, session: UserLoginSession, display_name: str
) -> AccountProfileRead:
    """Update the existing owner's display name without changing any sign-in credentials."""
    name = display_name.strip()
    if not name or not name.isprintable():
        raise InvalidRequestError("请输入有效的昵称。")
    identity, user = await _local_account(db, session, lock=True)
    user.display_name = name
    profile = AccountProfileRead(display_name=name, email=identity.normalized_email)
    db.add(_audit(session, "display_name_changed", "succeeded"))
    await db.commit()
    return profile


async def change_login_email(
    db: AsyncSession,
    session: UserLoginSession,
    *,
    new_email: str,
    confirm_email: str,
    current_password: str,
    settings: Settings,
) -> AccountProfileRead:
    """Replace only this login's mailbox, retire old reset proofs and sign out other browsers."""
    address = _new_login_address(new_email, confirm_email)
    previous = (await get_account_profile(db, session)).email
    # Match password reset's lock order. A late SMTP response must not restore an old proof.
    challenge = await db.get(PasswordResetChallenge, previous, with_for_update=True)
    credential = await db.get(
        UserPasswordCredential,
        session.auth_identity_id,
        with_for_update=True,
        populate_existing=True,
    )
    identity, user = await _local_account(db, session, lock=True)
    if identity.normalized_email != previous:
        raise ResourceConflictError("登录邮箱已发生变化，请重新打开账户设置。")
    if address == previous:
        raise InvalidRequestError("新邮箱不能与当前登录邮箱相同。")

    failures = await db.scalar(
        select(func.count())
        .select_from(AuthenticationAuditEvent)
        .where(
            AuthenticationAuditEvent.auth_identity_id == identity.auth_identity_id,
            AuthenticationAuditEvent.event_type == "email_change_failed",
            AuthenticationAuditEvent.occurred_at
            >= utc_now() - timedelta(seconds=settings.authentication_login_failure_window_seconds),
        )
    )
    if (failures or 0) >= settings.authentication_login_failure_limit:
        raise AuthenticationRateLimitError("当前密码错误次数过多，请稍后重试。")
    if credential is None or not await asyncio.to_thread(
        verify_password, current_password, credential.password_hash
    ):
        db.add(_audit(session, "email_change_failed", "rejected"))
        await db.commit()
        raise InvalidAuthenticationCredentialsError("当前密码不正确。")

    identity.email = identity.normalized_email = address
    try:
        # The existing unique index arbitrates simultaneous claims; never merge accounts.
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ResourceConflictError("该邮箱不可用，请更换邮箱。") from None
    if challenge is not None:
        challenge.encrypted_code = None
        challenge.delivered = False
    await db.execute(
        update(UserLoginSession)
        .where(
            UserLoginSession.user_id == user.user_id,
            UserLoginSession.login_session_id != session.login_session_id,
            UserLoginSession.revoked_at.is_(None),
        )
        .values(revoked_at=utc_now(), revoked_reason="email_changed")
    )
    profile = AccountProfileRead(display_name=user.display_name, email=address)
    db.add(_audit(session, "login_email_changed", "succeeded"))
    await db.commit()
    return profile
