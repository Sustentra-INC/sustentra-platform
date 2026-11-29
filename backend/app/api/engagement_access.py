"""BE-9 - engagement access: people see only the engagements they are assigned to.

* org_admin: every engagement of their org (unchanged, no lookup);
* provider_admin: unchanged (support, read-only across orgs);
* org_member: only engagements with a live row in ``engagement_members``. Anything else is a 404
  (never a 403), so the existence of an engagement is not revealed.

This module is the one place that rule lives:

* ``engagement_guard`` is a router-level dependency (see ``main.py``): every S1 route whose path
  names an engagement (``{engagement_id}``) or a record that belongs to one (``{document_id}``,
  ``{evidence_id}``, ``{candidate_id}``, ``{run_id}``, ``{pipeline_run_id}``,
  ``{approved_evidence_id}``) is checked before the endpoint runs. A route added to one of those
  routers, or to any router that declares the guard, inherits it. A test walks the route table and
  fails for a route that names such a parameter without it.
* ``require_engagement_access`` is the same rule for an engagement id that is not in the path (a
  request body, a task), and ``engagements._visible`` calls it, so every lookup of an engagement
  row follows the rule too.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import CurrentUser, get_current_user
from backend.app.core.db import get_db_session
from backend.app.core.s1_scope import bind_s1_scope
from backend.app.services import engagement_member_service

ENGAGEMENT_PARAM = "engagement_id"
# Path parameters that name a record belonging to an engagement, and how each is resolved to one.
RECORD_PARAMS = ("document_id", "evidence_id", "candidate_id", "run_id", "pipeline_run_id", "approved_evidence_id")
GUARDED_PARAMS = (ENGAGEMENT_PARAM, *RECORD_PARAMS)

_CONFIRMED = "engagement_access_confirmed"
ENGAGEMENT_NOT_FOUND = "Engagement not found."
NOT_FOUND = "Not found."


def restricted(user: CurrentUser) -> bool:
    """Only org members are limited to their engagements."""

    return user.role == "org_member"


async def accessible_ids(db: AsyncSession, user: CurrentUser, engagement_ids: set[str]) -> bool:
    """True when the user may see every one of these engagements."""

    if not restricted(user):
        return True
    wanted = {str(e) for e in engagement_ids}
    if not wanted:
        return True
    # The request's session is one request and one user: what the guard already confirmed is not read again
    # (the guard and ``engagements._visible`` both ask), so a request costs one membership lookup.
    info = getattr(db, "info", None)  # a test may stand in for the session
    confirmed: set[str] = info.setdefault(_CONFIRMED, set()) if info is not None else set()
    missing = wanted - confirmed
    if not missing:
        return True
    own = await engagement_member_service.member_engagement_ids(db, user.id, sorted(missing))
    confirmed |= own
    return missing <= own


async def require_engagement_access(db: AsyncSession, user: CurrentUser, engagement_id: object) -> None:
    """404 unless the user may see the engagement (the rule above)."""

    if restricted(user) and not await accessible_ids(db, user, {str(engagement_id)}):
        raise HTTPException(status_code=404, detail=ENGAGEMENT_NOT_FOUND)


def _document_engagement(document_id: str) -> set[str]:
    from backend.app.api import documents as documents_api

    record = documents_api.current_upload_service().get_document(document_id)
    return {str(record["engagement_id"])} if record and record.get("engagement_id") else set()


def _engagements_of_records(records: list[dict[str, Any]]) -> set[str]:
    return {str(r["engagement_id"]) for r in records if r.get("engagement_id")}


def _evidence_engagements(evidence_id: str) -> set[str]:
    from backend.app.api import documents as documents_api
    from backend.app.api import evidence as evidence_api
    from backend.app.api import pipeline as pipeline_api

    return _engagements_of_records([
        *documents_api.current_upload_service().list_documents_by_evidence(evidence_id),
        *pipeline_api.current_service().list_runs_by_evidence(evidence_id),
        *evidence_api.current_service().list_by_evidence(evidence_id),
    ])


def _candidate_engagements(candidate_id: str) -> set[str]:
    from backend.app.api import reviews as reviews_api

    found: set[str] = set()
    for decision in reviews_api.current_service().list_by_candidate(candidate_id):
        if decision.get("document_id"):
            found |= _document_engagement(str(decision["document_id"]))
    return found


def _run_engagements(run_id: str) -> set[str]:
    from backend.app.api import documents as documents_api

    run = documents_api.current_run_repository().get(run_id)
    return {str(run.engagement_id)} if run is not None and run.engagement_id else set()


def _pipeline_run_engagements(pipeline_run_id: str) -> set[str]:
    from backend.app.api import pipeline as pipeline_api

    return _engagements_of_records([r for r in [pipeline_api.current_service().get_pipeline_run(pipeline_run_id)] if r])


def _approved_engagements(approved_evidence_id: str) -> set[str]:
    from backend.app.api import evidence as evidence_api

    return _engagements_of_records([r for r in [evidence_api.current_service().get_by_id(approved_evidence_id)] if r])


_RESOLVERS: dict[str, Callable[[str], set[str]]] = {
    "document_id": _document_engagement,
    "evidence_id": _evidence_engagements,
    "candidate_id": _candidate_engagements,
    "run_id": _run_engagements,
    "pipeline_run_id": _pipeline_run_engagements,
    "approved_evidence_id": _approved_engagements,
}


async def enforce(db: AsyncSession, user: CurrentUser, param: str, value: str) -> None:
    """The check for one path parameter: 404 when it leads to an engagement the user may not see.
    A record that does not exist (or is not found in the caller's org) is left to the route, which
    answers its own 404: the guard only refuses what it can place on a foreign engagement."""

    if not restricted(user):
        return
    if param == ENGAGEMENT_PARAM:
        await require_engagement_access(db, user, value)
        return
    try:
        # The stores are synchronous (and may use their own connections): off the event loop. The
        # context copy carries the S1 scope that bind_s1_scope set.
        engagements = await run_in_threadpool(_RESOLVERS[param], value)
    except ValueError:  # an empty id: the route answers it
        return
    if not await accessible_ids(db, user, engagements):
        raise HTTPException(status_code=404, detail=NOT_FOUND)


async def engagement_guard(
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    _scope: None = Depends(bind_s1_scope),
) -> None:
    """Router dependency: the engagement (or the record's engagement) named in the path must be one the
    caller may see. Runs before the endpoint, so a refused request reads and writes nothing."""

    for param in GUARDED_PARAMS:
        value = request.path_params.get(param)
        if value is not None:
            await enforce(db, user, param, str(value))



# Every dependency body_guard made (tests replace them all, as they do engagement_guard).
BODY_GUARDS: list[Callable[..., Any]] = []


def body_guard(param: str, extract: Callable[[dict[str, Any]], object]) -> Callable[..., Any]:
    """A route dependency for a route that names the engagement (or a record) in its JSON body rather than
    its path: ``extract`` reads the id from the body, and the same check as ``engagement_guard`` follows.
    The body is read from the request (cached, so the endpoint still gets it); an unreadable or absent id
    is left to the endpoint's own validation."""

    async def dependency(
        request: Request,
        user: CurrentUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db_session, scope="function"),
        _scope: None = Depends(bind_s1_scope),
    ) -> None:
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001 - not JSON: the endpoint answers 422
            return
        value = extract(body) if isinstance(body, dict) else None
        if isinstance(value, str) and value:
            await enforce(db, user, param, value)

    BODY_GUARDS.append(dependency)
    return dependency


# Routes that name an engagement or record in the body, with the guard each one declares (the coverage
# test requires every entry here to refuse a non-member, and every other id-in-body route to be listed).
BODY_GUARDED_ROUTES = (
    ("POST", "/v1/evidence/{evidence_id}/approved-evidence/project"),
    ("POST", "/v1/methodology/s2/run"),
    ("POST", "/v1/assistant/chat"),
    ("POST", "/v1/pipeline/local/process-document"),
)
