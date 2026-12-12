from typing import Annotated

from fastapi import APIRouter, Cookie, Request, Response, status

from app.api.deps import CurrentUser, SessionDep, client_ip
from app.core.config import get_settings
from app.core.errors import AuthError
from app.core.ratelimit import TooManyAttempts, get_login_limiter
from app.db.session import set_session_user
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserOut
from app.services import audit
from app.services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"])
REFRESH_COOKIE = "jh_refresh"
COOKIE_PATH = "/api/v1/auth"


def _set_refresh_cookie(response: Response, raw: str) -> None:
    settings = get_settings()
    response.set_cookie(
        REFRESH_COOKIE,
        raw,
        max_age=settings.refresh_token_ttl_days * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path=COOKIE_PATH,
    )


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, request: Request, session: SessionDep) -> UserOut:
    user = await auth_service.register(session, body.email, body.password, client_ip(request))
    await session.commit()
    return UserOut.model_validate(user)


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest, request: Request, response: Response, session: SessionDep
) -> TokenResponse:
    ip = client_ip(request)
    limiter = get_login_limiter()
    try:
        await limiter.check(body.email, ip)
    except TooManyAttempts:
        await audit.record(session, action="auth.login_throttled", user_id=None, ip=ip)
        await session.commit()
        raise
    try:
        user = await auth_service.authenticate(session, body.email, body.password, ip)
    except AuthError:
        await session.commit()  # keep the failed-login audit record
        await limiter.failed(body.email, ip)
        raise
    await limiter.succeeded(body.email, ip)
    access, ttl, raw, _ = await auth_service.issue_tokens(session, user.id)
    await session.commit()
    _set_refresh_cookie(response, raw)
    return TokenResponse(access_token=access, expires_in=ttl)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    response: Response,
    session: SessionDep,
    jh_refresh: Annotated[str | None, Cookie()] = None,
) -> TokenResponse:
    if not jh_refresh:
        raise AuthError("Missing refresh token")
    _, access, ttl, new_raw = await auth_service.rotate_refresh(session, jh_refresh)
    await session.commit()
    _set_refresh_cookie(response, new_raw)
    return TokenResponse(access_token=access, expires_in=ttl)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    session: SessionDep,
    jh_refresh: Annotated[str | None, Cookie()] = None,
) -> None:
    if jh_refresh:
        user_id = await auth_service.revoke_refresh(session, jh_refresh)
        if user_id:
            await set_session_user(session, user_id)
            await audit.record(session, action="auth.logout", user_id=user_id,
                               ip=client_ip(request))
        await session.commit()
    response.delete_cookie(REFRESH_COOKIE, path=COOKIE_PATH)


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
