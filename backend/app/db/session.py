"""Async database engine and sessions with per-transaction row-level security context.

Every transaction begins with `set_config('app.user_id', ..., true)` taken from
`session.info["user_id"]`, so RLS policies see the right user even after a commit
starts a new transaction. Without a user the setting is empty and no user rows match.
"""

import uuid
from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session

from app.core.config import get_settings

_SET_USER = text("SELECT set_config('app.user_id', :uid, true)")


@lru_cache
def get_engine() -> AsyncEngine:
    return create_async_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


@event.listens_for(Session, "after_begin")
def _apply_rls_context(session: Session, _transaction: object, connection: object) -> None:
    uid = session.info.get("user_id")
    connection.execute(_SET_USER, {"uid": str(uid) if uid else ""})  # type: ignore[attr-defined]


async def set_session_user(session: AsyncSession, user_id: uuid.UUID | None) -> None:
    """Bind the session to a user for RLS, including the transaction already open."""
    session.info["user_id"] = user_id
    if session.in_transaction():
        await session.execute(_SET_USER, {"uid": str(user_id) if user_id else ""})


async def get_session() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        yield session
