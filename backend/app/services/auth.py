"""Registration, login and refresh-token rotation."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AuthError, ConflictError
from app.core.ids import uuid7
from app.core.security import (
    create_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    verify_password,
)
from app.db.models import RefreshToken, User, UserPreferences, UserProfile
from app.db.session import set_session_user
from app.services import audit

# Verifying against a dummy hash keeps login timing the same for unknown emails.
_DUMMY_HASH = hash_password("timing-equalizer-not-a-real-password")


async def register(session: AsyncSession, email: str, password: str, ip: str | None) -> User:
    user = User(id=uuid7(), email=email.lower(), password_hash=hash_password(password))
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("An account with this email already exists") from exc
    await set_session_user(session, user.id)
    session.add(UserProfile(user_id=user.id))
    session.add(UserPreferences(user_id=user.id))
    await audit.record(session, action="auth.register", user_id=user.id, ip=ip)
    return user


async def authenticate(
    session: AsyncSession, email: str, password: str, ip: str | None
) -> User:
    user = await session.scalar(select(User).where(User.email == email.lower()))
    if user is None:
        verify_password(_DUMMY_HASH, password)
        await audit.record(session, action="auth.login_failed", user_id=None, ip=ip,
                           details={"reason": "unknown_email"})
        raise AuthError("Invalid email or password")
    if not verify_password(user.password_hash, password) or not user.is_active:
        await audit.record(session, action="auth.login_failed", user_id=user.id, ip=ip)
        raise AuthError("Invalid email or password")
    user.last_login_at = datetime.now(UTC)
    await audit.record(session, action="auth.login", user_id=user.id, ip=ip)
    return user


async def issue_tokens(
    session: AsyncSession, user_id: uuid.UUID, family_id: uuid.UUID | None = None
) -> tuple[str, int, str, RefreshToken]:
    access, ttl = create_access_token(user_id)
    raw, digest = new_refresh_token()
    token = RefreshToken(
        id=uuid7(),
        user_id=user_id,
        family_id=family_id or uuid7(),
        token_hash=digest,
        expires_at=datetime.now(UTC) + timedelta(days=get_settings().refresh_token_ttl_days),
    )
    session.add(token)
    return access, ttl, raw, token


async def rotate_refresh(
    session: AsyncSession, raw: str
) -> tuple[uuid.UUID, str, int, str]:
    token = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw))
    )
    now = datetime.now(UTC)
    if token is None:
        raise AuthError("Invalid refresh token")
    if token.revoked_at is not None:
        # A rotated token was presented again: assume theft and revoke the whole family.
        await session.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == token.family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        await audit.record(session, action="auth.refresh_reuse_detected", user_id=token.user_id,
                           target_type="refresh_family", target_id=token.family_id)
        await session.commit()
        raise AuthError("Refresh token reuse detected; please sign in again")
    if token.expires_at <= now:
        raise AuthError("Refresh token expired")
    user = await session.get(User, token.user_id)
    if user is None or not user.is_active:
        raise AuthError("Account is disabled")
    access, ttl, new_raw, new_token = await issue_tokens(session, token.user_id, token.family_id)
    token.revoked_at = now
    token.replaced_by = new_token.id
    return token.user_id, access, ttl, new_raw


async def revoke_refresh(session: AsyncSession, raw: str) -> uuid.UUID | None:
    token = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw))
    )
    if token is None:
        return None
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == token.family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    return token.user_id
