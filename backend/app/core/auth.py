"""Authentication + RBAC dependencies for /api/v1 (AUTH-004).

    current = Depends(get_current_user)            # 401 unless a valid session
    admin   = Depends(require_role("org_admin"))     # 403 for other roles

get_current_user also sets the RLS tenant context for the request's
transaction (AUTH-002): the org from the session, or provider scope for
provider admins. This is the ONLY place request data turns into a tenant.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from fastapi import Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..services.sessions import SESSION_COOKIE, resolve_session, touch_session, utcnow
from .db import get_db_session, set_provider, set_tenant

Role = Literal["provider_admin", "org_admin", "org_member", "client"]
ROLES: tuple[Role, ...] = ("provider_admin", "org_admin", "org_member", "client")
CLIENT_ROLE = "client"

_UNAUTHENTICATED = HTTPException(status_code=401, detail="Not authenticated")
_FORBIDDEN = HTTPException(status_code=403, detail="Forbidden")
# What a client user gets from every route that is not theirs: the answer for a route that does not exist.
CLIENT_REFUSED_DETAIL = "not_found"


def allows_client(endpoint: Callable[..., object]) -> Callable[..., object]:
    """Mark a route function as one a ``client`` user may call (the portal routes, and the session routes every
    signed-in user needs: ``/auth/me``, ``/auth/logout``). Every other route refuses the client role with 404:
    see ``client_refused``. Apply it innermost (before rate-limit or route decorators wrap the function)."""

    endpoint.allows_client = True  # type: ignore[attr-defined]
    return endpoint


def client_refused(request: Request, user: CurrentUser) -> bool:
    """True when ``user`` is a client and the route being served is not marked ``allows_client``. The one rule
    behind the central denial: ``get_current_user`` (real sessions), ``require_role`` and ``engagement_guard``
    each apply it, so a client is refused whichever of them a route is built on."""

    if user.role != CLIENT_ROLE:
        return False
    return not getattr(request.scope.get("endpoint"), "allows_client", False)


def refuse_client(request: Request, user: CurrentUser) -> None:
    if client_refused(request, user):
        raise HTTPException(status_code=404, detail=CLIENT_REFUSED_DETAIL)


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    email: str
    first_name: str | None
    last_name: str | None
    full_name: str | None
    role: str
    org_id: uuid.UUID | None
    org_slug: str | None
    session_id: uuid.UUID

    @property
    def is_provider(self) -> bool:
        return self.role == "provider_admin"


async def get_current_user(request: Request, db: AsyncSession = Depends(get_db_session, scope="function")) -> CurrentUser:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise _UNAUTHENTICATED

    resolved = await resolve_session(db, token)
    now = utcnow()
    if resolved is None or not resolved.is_valid(now):
        raise _UNAUTHENTICATED

    # Tenant context comes from the session - never from the request.
    if resolved.org_id is None:
        await set_provider(db)
    else:
        await set_tenant(db, resolved.org_id)

    row = (
        await db.execute(
            text(
                """
                SELECT u.id, u.email, u.first_name, u.last_name, u.full_name, u.role, u.org_id, o.slug
                  FROM users u
                  LEFT JOIN organizations o ON o.id = u.org_id
                 WHERE u.id = :user_id
                   AND u.status = 'active'
                   AND (u.org_id IS NULL OR o.status = 'active')
                """
            ),
            {"user_id": resolved.user_id},
        )
    ).mappings().first()
    if row is None:
        raise _UNAUTHENTICATED

    # A read a timer makes by itself (the bell, a progress poll) is not the person being there: it does not put off
    # the idle sign-out.
    if request.headers.get("x-background-poll") is None:
        await touch_session(db, resolved, now)

    user = CurrentUser(
        id=row["id"],
        email=row["email"],
        first_name=row["first_name"],
        last_name=row["last_name"],
        full_name=row["full_name"],
        role=row["role"],
        org_id=row["org_id"],
        org_slug=row["slug"],
        session_id=resolved.session_id,
    )
    request.state.user_id = str(user.id)
    request.state.org_id = str(user.org_id) if user.org_id else None
    refuse_client(request, user)  # BE-8: a client user is refused (404) by every route that is not theirs
    return user


def role_allowed(role: str, allowed: tuple[str, ...]) -> bool:
    return role in allowed


def require_role(*roles: Role) -> Callable[..., Awaitable[CurrentUser]]:
    """Dependency factory: 401 without a valid session, 403 for any other role."""
    unknown = set(roles) - set(ROLES)
    if unknown or not roles:
        raise ValueError(f"require_role needs known roles, got {roles!r}")

    async def dependency(request: Request, user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        refuse_client(request, user)  # also for a user injected by a test: 404, never the 403 below
        if not role_allowed(user.role, roles):
            raise _FORBIDDEN
        return user

    return dependency
