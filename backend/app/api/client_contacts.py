"""BE-8 - give a Setup client contact access to the client portal.

* POST   /v1/engagements/{engagement_id}/client-contacts/{contact_id}/invite         invite (201 new access, 200 already had it)
* POST   /v1/engagements/{engagement_id}/client-contacts/{contact_id}/invite/resend  a new invite link (200)
* DELETE /v1/engagements/{engagement_id}/client-contacts/{contact_id}/access         remove access (204)

org_admin, or an org member who is on the engagement (s1_writer + the engagement guard: another org's engagement and
one the member is not on answer 404 ``engagement_not_found``; a provider_admin gets 403; a client user is refused
everywhere here, 404). Invite and resend need an open engagement (409 ``engagement_archived``); revoke does not (a
revoked client must be revocable whatever state the engagement is in). The contact is the Setup entry with that
stable id (``settings.clientContacts[].id``); the email sent goes to that entry's email. Rules and the derived
``portal`` status: ``services/client_portal_service``. The status is also on every contact in GET engagement.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.request_replies import _engagement, _meta
from backend.app.api.s1_access import s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import client_portal_service as portal
from backend.app.services.client_portal_service import PortalError
from backend.app.services.otp_delivery import InviteSender, get_client_invite_sender

register_coded_errors(__name__)
router = APIRouter(prefix="/v1", tags=["client-contacts"])


@router.post("/engagements/{engagement_id}/client-contacts/{contact_id}/invite", response_model=dict[str, Any],
             status_code=201)
async def invite_contact(
    engagement_id: str,
    contact_id: str,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    send: InviteSender = Depends(get_client_invite_sender),
) -> dict[str, Any]:
    try:
        engagement = await _engagement(db, engagement_id, user, write=True)
        status, pending = await portal.invite(db, engagement, contact_id, user, _meta(request))
    except PortalError as exc:
        raise portal.http_error(exc) from exc
    if pending is None:
        response.status_code = 200  # the contact already had access: nothing changed, nothing was sent
    else:
        background.add_task(send, pending.to, pending.link)  # after the response, i.e. after the commit
    return {"contactId": contact_id, "portal": status}


@router.post("/engagements/{engagement_id}/client-contacts/{contact_id}/invite/resend", response_model=dict[str, Any])
async def resend_invite(
    engagement_id: str,
    contact_id: str,
    request: Request,
    background: BackgroundTasks,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    send: InviteSender = Depends(get_client_invite_sender),
) -> dict[str, Any]:
    try:
        engagement = await _engagement(db, engagement_id, user, write=True)
        status, pending = await portal.resend(db, engagement, contact_id, user, _meta(request))
    except PortalError as exc:
        raise portal.http_error(exc) from exc
    background.add_task(send, pending.to, pending.link)
    return {"contactId": contact_id, "portal": status}


@router.delete("/engagements/{engagement_id}/client-contacts/{contact_id}/access", status_code=204)
async def revoke_access(
    engagement_id: str,
    contact_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Response:
    try:
        engagement = await _engagement(db, engagement_id, user, write=False)  # an archived engagement is revocable
        await portal.revoke(db, engagement, contact_id, user, _meta(request))
    except PortalError as exc:
        raise portal.http_error(exc) from exc
    return Response(status_code=204)
