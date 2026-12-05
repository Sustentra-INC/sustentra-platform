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
* BE-8, the client role: ``engagement_guard`` first refuses a ``client`` user on every route that is not marked
  ``allows_client`` (``core.auth``): 404, whatever the route. The routes that are marked (the portal's) get the
  client's own rule: a live ``access = 'client'`` membership of the engagement in the path (``accessible_ids``),
  checked on every request, so revoking takes effect on the next call. A client never resolves a document or
  evidence id: those params are refused for the role.
* ``require_engagement_access`` is the same rule for an engagement id that is not in the path (a
  request body, a task), and ``engagements._visible`` calls it, so every lookup of an engagement
  row follows the rule too.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from collections.abc import Callable
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import CLIENT_ROLE, CurrentUser, get_current_user, refuse_client
from backend.app.core.db import get_db_session
from backend.app.core.s1_scope import bind_s1_scope
from backend.app.services import engagement_member_service

logger = logging.getLogger("sustentra.access")
ENGAGEMENT_PARAM = "engagement_id"
# Path parameters that name a record belonging to an engagement, and how each is resolved to one.
RECORD_PARAMS = ("document_id", "evidence_id", "candidate_id", "run_id", "pipeline_run_id", "approved_evidence_id")
GUARDED_PARAMS = (ENGAGEMENT_PARAM, *RECORD_PARAMS)

_CONFIRMED = "engagement_access_confirmed"
ENGAGEMENT_NOT_FOUND = "Engagement not found."


def restricted(user: CurrentUser) -> bool:
    """An allow-list: only an org admin and provider staff see every engagement. Everyone else is limited to the
    engagements they hold a membership on (an org member a team one, a client a client one); any other or new
    role holds no lookup below and so sees nothing."""

    return not (user.role == "org_admin" or user.is_provider)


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
    if user.role == CLIENT_ROLE:
        own = await engagement_member_service.client_engagement_ids(db, user.id, sorted(missing))
    elif user.role == "org_member":
        own = await engagement_member_service.member_engagement_ids(db, user.id, sorted(missing))
    else:
        return False  # an unknown or new role: nothing, until it is given a rule here
    confirmed |= own
    return missing <= own


async def require_engagement_access(db: AsyncSession, user: CurrentUser, engagement_id: object) -> None:
    """404 unless the user may see the engagement (the rule above)."""

    if restricted(user) and not await accessible_ids(db, user, {str(engagement_id)}):
        raise HTTPException(status_code=404, detail=ENGAGEMENT_NOT_FOUND)


class Unresolved(Exception):
    """The record's engagement could not be found (no such record, or one with no engagement id)."""


def _engagements_of_records(records: list[dict[str, Any]]) -> set[str]:
    """The engagements of these records. No record, or one without an engagement id, cannot be placed:
    the caller (an org member) is refused, as for a record that does not exist."""

    if not records or any(not r.get("engagement_id") for r in records):
        raise Unresolved
    return {str(r["engagement_id"]) for r in records}


def _document_engagement(document_id: str) -> set[str]:
    from backend.app.api import documents as documents_api

    record = documents_api.current_upload_service().get_document(document_id)
    return _engagements_of_records([record] if record else [])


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

    decisions = reviews_api.current_service().list_by_candidate(candidate_id)
    if not decisions or any(not d.get("document_id") for d in decisions):
        raise Unresolved
    found: set[str] = set()
    for document_id in {str(d["document_id"]) for d in decisions}:
        found |= _document_engagement(document_id)
    return found


def _run_engagements(run_id: str) -> set[str]:
    from backend.app.api import documents as documents_api

    run = documents_api.current_run_repository().get(run_id)
    return _engagements_of_records([{"engagement_id": run.engagement_id}] if run is not None else [])


def _pipeline_run_engagements(pipeline_run_id: str) -> set[str]:
    from backend.app.api import pipeline as pipeline_api

    run = pipeline_api.current_service().get_pipeline_run(pipeline_run_id)
    return _engagements_of_records([run] if run else [])


def _approved_engagements(approved_evidence_id: str) -> set[str]:
    from backend.app.api import evidence as evidence_api

    record = evidence_api.current_service().get_by_id(approved_evidence_id)
    return _engagements_of_records([record] if record else [])


_RESOLVERS: dict[str, Callable[[str], set[str]]] = {
    "document_id": _document_engagement,
    "evidence_id": _evidence_engagements,
    "candidate_id": _candidate_engagements,
    "run_id": _run_engagements,
    "pipeline_run_id": _pipeline_run_engagements,
    "approved_evidence_id": _approved_engagements,
}
# What each kind's own route says for an id that does not exist: a refusal says exactly that, so the answer
# for someone else's record and for a random id is the same.
NOT_FOUND_DETAIL = {
    ENGAGEMENT_PARAM: ENGAGEMENT_NOT_FOUND,
    "document_id": "Document not found.",
    "evidence_id": "Evidence not found.",
    "candidate_id": "No review decision found for candidate.",
    "run_id": "Processing run not found.",
    "pipeline_run_id": "Pipeline run not found.",
    "approved_evidence_id": "Approved evidence not found.",
}


# Routers whose errors are codes, not sentences (comments, accept-all, ...): the guard answers with the code the
# route itself uses (``engagement_not_found``), not the sentence the older routes use. Registered by module name.
CODED_ROUTER_MODULES: set[str] = set()
CODED_NOT_FOUND = {ENGAGEMENT_PARAM: "engagement_not_found"}  # only the engagement: the routes keep their sentence for records
_coded: ContextVar[bool] = ContextVar("engagement_guard_coded", default=False)


def register_coded_errors(module_name: str) -> None:
    """Call from a router module that answers with codes: ``register_coded_errors(__name__)``. Its routes get
    the coded not-found detail from the guard; every other router keeps the sentence."""

    CODED_ROUTER_MODULES.add(module_name)


async def enforce(db: AsyncSession, user: CurrentUser, param: str, value: str) -> None:
    """The check for one id: 404 unless the user may see the engagement it leads to. For an org member this
    fails closed: an id that cannot be placed on an engagement (unknown, orphaned, a store error) is refused
    like one on an engagement they are not on, with the wording the route uses for a missing record."""

    if not restricted(user):
        return
    details = {**NOT_FOUND_DETAIL, **CODED_NOT_FOUND} if _coded.get() else NOT_FOUND_DETAIL
    refusal = HTTPException(status_code=404, detail=details[param])
    if param == ENGAGEMENT_PARAM:
        if not await accessible_ids(db, user, {value}):
            raise refusal
        return
    if user.role != "org_member":  # a client reaches records only through the portal's own routes, and any other role has no rule: fail closed
        raise refusal
    try:
        # The stores are synchronous (and may use their own connections): off the event loop. The
        # context copy carries the S1 scope that bind_s1_scope set.
        engagements = await run_in_threadpool(_RESOLVERS[param], value)
    except Unresolved:
        raise refusal from None
    except ValueError:  # an empty id
        raise refusal from None
    except Exception:
        logger.exception("engagement guard could not place %s on an engagement; refusing", param)
        raise refusal from None
    if not await accessible_ids(db, user, engagements):
        raise refusal


async def engagement_guard(
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    _scope: None = Depends(bind_s1_scope),
) -> None:
    """Router dependency: the engagement (or the record's engagement) named in the path must be one the
    caller may see. Runs before the endpoint, so a refused request reads and writes nothing."""

    refuse_client(request, user)  # BE-8: before anything else, and before the endpoint's own checks
    endpoint = request.scope.get("endpoint")
    _coded.set(getattr(endpoint, "__module__", None) in CODED_ROUTER_MODULES)
    # In the path, and in the query string (``?document_id=``): a route that takes an id either way is guarded.
    for source in (request.path_params, request.query_params):
        for param in GUARDED_PARAMS:
            value = source.get(param)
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
        refuse_client(request, user)
        endpoint = request.scope.get("endpoint")
        _coded.set(getattr(endpoint, "__module__", None) in CODED_ROUTER_MODULES)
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
    ("POST", "/v1/engagements/{engagement_id}/calculation-lines/{line_key}/inputs/{input_id}/{side}"),
    ("POST", "/v1/engagements/{engagement_id}/company-workbook/locate"),  # BE-11m
    ("POST", "/v1/engagements/{engagement_id}/company-workbook/values/{value_id}"),  # BE-11c
)
