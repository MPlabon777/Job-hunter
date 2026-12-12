"""Request dependencies: database session bound to the authenticated user."""

import uuid
from typing import Annotated

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.automation.browser import BrowserFactory, chromium_page
from app.core.errors import AuthError
from app.core.security import decode_access_token
from app.db.models import User
from app.db.session import get_session, get_sessionmaker, set_session_user
from app.llm.provider import LLMProvider, get_llm
from app.services.storage import Storage, get_storage

_bearer = HTTPBearer(auto_error=False)

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_current_user(
    session: SessionDep,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if creds is None:
        raise AuthError("Not authenticated")
    try:
        user_id: uuid.UUID = decode_access_token(creds.credentials)
    except (jwt.PyJWTError, ValueError) as exc:
        raise AuthError("Invalid or expired token") from exc
    await set_session_user(session, user_id)
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise AuthError("Account not found or disabled")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
StorageDep = Annotated[Storage, Depends(get_storage)]


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def get_llm_provider() -> LLMProvider:
    return get_llm()


def get_pipeline_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return get_sessionmaker()


LLMDep = Annotated[LLMProvider, Depends(get_llm_provider)]
PipelineSessionmakerDep = Annotated[
    async_sessionmaker[AsyncSession], Depends(get_pipeline_sessionmaker)
]


def get_browser_factory() -> BrowserFactory:
    return chromium_page


BrowserDep = Annotated[BrowserFactory, Depends(get_browser_factory)]
