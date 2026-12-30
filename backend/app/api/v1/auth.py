"""/api/v1/auth/* - every endpoint here MUST be rate limited and take `request`:
@auth_rate_limit (shared per-IP brute-force bucket) for everything except GET /me,
which uses @session_rate_limit (per session, much higher; AUTH-007).

AUTH-004: GET /me, POST /logout
AUTH-005: POST /login, POST /login/verify, POST /login/resend
AUTH-006: POST /password-reset/request, POST /password-reset/confirm
ORG-003:  GET /invite/validate, POST /invite/accept (public)

No `from __future__ import annotations` here: slowapi wraps the endpoints and
FastAPI must be able to resolve the annotations on the wrapper.
"""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.auth import CLIENT_ROLE, CurrentUser, allows_client, get_current_user
from ...core.db import get_db_session, get_sessionmaker_dependency
from ...core.rate_limit import auth_rate_limit, session_rate_limit
from ...services import invite_service
from ...services import login as login_service
from ...services import password_reset as reset_service
from ...services.audit_log import write_audit_event
from ...services.otp_delivery import OtpSender, ResetSender, get_otp_sender, get_reset_sender
from ...services.sessions import clear_session_cookie, delete_session, set_session_cookie

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)
    # Omitted for provider admins.
    org_slug: str | None = Field(default=None, max_length=63)


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_id: str = Field(min_length=1, max_length=64)
    code: str = Field(min_length=1, max_length=16)
    # False: the session cookie ends when the browser closes.
    keep_signed_in: bool = True


class ResendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_id: str = Field(min_length=1, max_length=64)


class PasswordResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    org_slug: str | None = Field(default=None, max_length=63)


class PasswordResetConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=1024)


def _meta(request: Request) -> login_service.RequestMeta:
    return login_service.RequestMeta(
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        request_id=getattr(request.state, "request_id", None),
    )


def _respond(outcome: login_service.LoginOutcome) -> JSONResponse:
    return JSONResponse(outcome.body, status_code=outcome.status, headers=outcome.headers or None)


# --- AUTH-005: login ----------------------------------------------------------------

@router.post("/login")
@auth_rate_limit
async def login(
    request: Request,
    payload: LoginRequest,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db_session, scope="function"),
    send_otp: OtpSender = Depends(get_otp_sender),
) -> JSONResponse:
    outcome = await login_service.start_login(db, payload.email, payload.password, payload.org_slug, _meta(request))
    if outcome.otp_email and outcome.otp_code:
        # Runs after the response is sent (and after the transaction commits).
        background.add_task(send_otp, outcome.otp_email, outcome.otp_code)
    return _respond(outcome)


@router.post("/login/verify")
@auth_rate_limit
async def login_verify(
    request: Request,
    payload: VerifyRequest,
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> JSONResponse:
    outcome = await login_service.verify_login(db, payload.challenge_id, payload.code, _meta(request))
    response = _respond(outcome)
    if outcome.session_token:
        set_session_cookie(response, outcome.session_token, keep_signed_in=payload.keep_signed_in)
    return response


@router.post("/login/resend")
@auth_rate_limit
async def login_resend(
    request: Request,
    payload: ResendRequest,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db_session, scope="function"),
    send_otp: OtpSender = Depends(get_otp_sender),
) -> JSONResponse:
    outcome = await login_service.resend_code(db, payload.challenge_id, _meta(request))
    if outcome.otp_email and outcome.otp_code:
        background.add_task(send_otp, outcome.otp_email, outcome.otp_code)
    return _respond(outcome)


# --- AUTH-006: password reset ----------------------------------------------------------

@router.post("/password-reset/request")
@auth_rate_limit
async def password_reset_request(
    request: Request,
    payload: PasswordResetRequest,
    background: BackgroundTasks,
    sessionmaker=Depends(get_sessionmaker_dependency),  # noqa: B008
    send_link: ResetSender = Depends(get_reset_sender),
) -> JSONResponse:
    # All work (lookup, token, email) happens in the background: the response is
    # identical - and equally fast - whether or not the account exists.
    background.add_task(
        reset_service.request_reset, sessionmaker, payload.email, payload.org_slug, _meta(request), send_link
    )
    return JSONResponse({"message": reset_service.REQUEST_ACCEPTED_MESSAGE})


@router.post("/password-reset/confirm")
@auth_rate_limit
async def password_reset_confirm(
    request: Request,
    payload: PasswordResetConfirm,
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> JSONResponse:
    outcome = await reset_service.confirm_reset(db, payload.token, payload.password, _meta(request))
    return JSONResponse(outcome.body, status_code=outcome.status)


# --- AUTH-004: session ----------------------------------------------------------------

@router.get("/me")
@session_rate_limit
@allows_client
async def me(request: Request, user: CurrentUser = Depends(get_current_user),
             db: AsyncSession = Depends(get_db_session, scope="function")) -> JSONResponse:
    # R-6: the organisation's display name, so the app can show which organisation this person is signed in to.
    # null for a provider admin (no organisation) and when the name cannot be read.
    org_name = None
    if user.org_id is not None:
        try:
            async with db.begin_nested():  # a failed lookup must not poison the request's transaction
                org_name = (await db.execute(text("SELECT name FROM organizations WHERE id = :id"),
                                             {"id": user.org_id})).scalar_one_or_none()
        except Exception:  # noqa: BLE001 - a label must never take the session check down
            org_name = None
    return JSONResponse(
        {
            "id": str(user.id),
            "email": user.email,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "full_name": user.full_name,
            "role": user.role,
            "org_id": str(user.org_id) if user.org_id else None,
            "org_slug": user.org_slug,
            "org_name": org_name,
            # Where this person's app starts: only a client user has a hint (BE-8); the others' answer is unchanged.
            **({"home": "/portal"} if user.role == CLIENT_ROLE else {}),
        }
    )


@router.post("/logout")
@auth_rate_limit
@allows_client
async def logout(
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> JSONResponse:
    # Only THIS session ends; the user's other sessions stay valid.
    await delete_session(db, user.session_id)
    await write_audit_event(
        db,
        "logout",
        org_id=user.org_id,
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="session",
        target_id=str(user.session_id),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    response = JSONResponse({"status": "logged_out"})
    clear_session_cookie(response)
    return response


# --- ORG-003: public invite validate / accept --------------------------------------
# One generic 400 for any unusable token (unknown, expired, used, user/org no longer
# invitable). Accept does NOT create a session. Rules: services/invite_service.py.


class InviteValidateResponse(BaseModel):
    email: str
    first_name: str
    last_name: str
    org_name: str
    org_slug: str


class AcceptInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=256)
    # The policy itself (AUTH-003) is checked by the service -> 422 with violations.
    password: str = Field(min_length=1, max_length=1024)


class AcceptInviteResponse(BaseModel):
    user_id: UUID
    org_id: UUID
    email: str
    org_slug: str
    accepted_at: datetime


@router.get("/invite/validate", response_model=InviteValidateResponse)
@auth_rate_limit
async def validate_invite(
    request: Request,
    token: str = Query(min_length=1, max_length=256),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> JSONResponse:
    outcome = await invite_service.validate_invite(db, token)
    return JSONResponse(outcome.body, status_code=outcome.status)


@router.post("/invite/accept", response_model=AcceptInviteResponse)
@auth_rate_limit
async def accept_invite(
    request: Request,
    payload: AcceptInviteRequest,
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> JSONResponse:
    meta = _meta(request)
    outcome = await invite_service.accept_invite(db, payload.token, payload.password, request_id=meta.request_id,
                                                 ip_address=meta.ip, user_agent=meta.user_agent)
    return JSONResponse(outcome.body, status_code=outcome.status)
