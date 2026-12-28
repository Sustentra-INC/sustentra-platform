"""Accept all on one document (BE-4).

* POST /v1/engagements/{id}/documents/{document_id}/accept-all           accept every value of the document with no decision yet
* GET  /v1/engagements/{id}/documents/{document_id}/accept-all/preview   what that POST would do now, writing nothing

The POST is writers only (``s1_writer``), the preview any reader. The preparer first handles the bad values (edits
them, leaves a comment or an inquiry), then accepts the rest of the document in one go. It is exactly the Accept
click on each value: the same candidate, the same record and the same audit event per value as
``PUT /v1/evidence/{id}/fields/{field}/review`` (``ReviewDecisionService``), plus one summary event,
``review_values_bulk_accepted``.

Which values: the ones the document-review screen shows (``services/review_bulk_service.py``). A document placed in
a locked emission category (BE-14) is not refused: every value with no decision is left, reason ``category_locked``.
A partly read document (C-1: its latest read stopped in it, nobody resolved that) is not refused either: every value with
no decision is left, reason ``partly_read``, whatever ``include_flagged`` says.
Refused: a document set aside (409 ``document_set_aside``), a document wholly in Block 1 (409 ``reference_document``;
of a split document the records in Block 1 are left out and the others are accepted), a document still
being read (409 ``document_processing``), an archived engagement (409 ``engagement_archived``), another org's
engagement or document (404).

Under the engagement's row lock, and, in the one transaction that adds the decisions, under the document's advisory
lock that the single Accept takes too: the decisions are read after that lock is held, so a single Accept or edit
that committed first is seen and one that comes after waits and is the later decision. A second submit accepts 0.
No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import document_record as record_api
from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import reviews as reviews_api
from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api.s1_access import org_of, require_evidence, s1_reader, s1_writer, visible
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.repositories.s1_postgres import EvidenceOwnedElsewhere, is_lock_timeout
from backend.app.services import calculation_lines as cl
from backend.app.services import ai_value_check, category_lock, engagement_service, line_fuel, partly_read
from backend.app.services.document_total import Placing
from backend.app.services.engagement_recalculation_service import parse_inputs
from backend.app.services.reviewed_evidence import MOBILE, STATIONARY
from backend.app.services.review_bulk_service import AI_DISAGREES_REASON, Plan, plan_accept_all
from backend.app.services.review_decision_service import AuditContext, CountChanged

register_coded_errors(__name__)  # BE-9: the engagement guard answers with this router's codes
router = APIRouter(prefix="/v1", tags=["reviews"])

BULK_ACCEPTED = "review_values_bulk_accepted"
# A document in one of these states is being read: its values are about to be replaced.
READING_STATES = frozenset({"queued", "in_progress"})
MAX_FIELD_KEYS = 20000
MAX_KEY_LENGTH = 600
FieldKey = Annotated[str, Field(max_length=MAX_KEY_LENGTH)]


class AcceptAllRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Also accept the values a warning flagged (unit unclear, estimated read, ...): the preparer chose to.
    # Sustentra's AI readings, values its AI read differently (ai_disagrees) and values flagged possible_double_count are
    # never accepted in bulk, whatever this says.
    include_flagged: bool = False
    # Only these values (candidate ids, as listed by GET /documents/{id}/extraction-result/latest; the review
    # screen's ``candidate:<id>`` key works too). Null: every value of the document.
    field_keys: list[FieldKey] | None = Field(default=None, max_length=MAX_FIELD_KEYS)
    # The number of values the preparer saw being accepted (the preview's ``would_accept``). When the document has
    # changed and it is another number, nothing is accepted (409 ``count_changed``).
    expected_count: int | None = Field(default=None, ge=0, le=10_000_000)


def _refuse(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail=code)


async def _visible_engagement(db: AsyncSession, engagement_id: str, user: CurrentUser, *,
                              writing: bool) -> dict[str, Any]:
    """The engagement through the shared guards (``require_open_engagement`` for the POST, ``_visible`` for the
    preview: every engagement route goes through them), their errors as codes: 404 ``engagement_not_found``
    (another org's too), 409 ``engagement_archived``."""

    try:
        if writing:
            return await require_open_engagement(engagement_id, user, db)
        row = await _visible(db, engagement_id, user)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise _refuse(404, "engagement_not_found") from None
        if exc.status_code == 409:
            raise _refuse(409, "engagement_archived") from None
        raise
    if row["status"] != "active":
        raise _refuse(409, "engagement_archived")
    return row


async def _lock_engagement(db: AsyncSession, engagement_id: str) -> dict[str, Any]:
    """The engagement under its row lock, as it stands now (the lock every Evidence write takes)."""

    try:
        row = await engagement_service.lock_engagement(db, engagement_id)
    except DBAPIError as exc:
        if is_lock_timeout(exc):
            raise _refuse(409, "busy_try_again") from None
        raise
    if row is None:
        raise _refuse(404, "engagement_not_found")
    if row["status"] != "active":
        raise _refuse(409, "engagement_archived")
    return row


async def _checked_document(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser,
                            document_id: str) -> tuple[Any, list[dict[str, Any]], bool, Any, Placing, Any]:
    """The document where it stands on the Evidence page (the one definition of set aside and of Block 1), refused
    when accept-all may not touch it, and its extraction results; last, the document's saved decision."""

    service = tree_api._service()
    stamp = await service.cache_stamp(db, engagement)
    loaded, decisions = await tree_api.loaded_for(db, engagement, user, service, stamp)
    state = next((d for d in loaded.docs if d.document_id == document_id), None)
    aside = next((d for d in loaded.aside if d.document_id == document_id), None)
    if state is None and aside is None:  # not this engagement's, or not visible to the caller's org
        raise HTTPException(status_code=404, detail="Document not found.")
    if aside is not None:
        raise _refuse(409, "document_set_aside")
    assert state is not None
    if cl.wholly_in_summary_block(state.slots):
        raise _refuse(409, "reference_document")
    if str(state.document.get("processing_status") or "").lower() in READING_STATES:
        raise _refuse(409, "document_processing")
    evidence_id = str(state.document.get("evidence_id") or "")
    if evidence_id:
        require_evidence(evidence_id, user)
    results = visible(documents_api.current_pipeline_service().list_extraction_results_by_document(document_id), user)
    return (state, results, _partly_read(state.document, decisions.get(document_id)),
            _fuel_differs(loaded, state, engagement, service.reference),
            Placing.of(engagement, decisions, lambda: service.reference), decisions.get(document_id))


def _fuel_differs(loaded: Any, state: Any, engagement: dict[str, Any], ref: Any) -> Any:
    """B-11: a test for a fuel type value of this document that names another fuel than the single-fuel line its
    record a person placed on it (None when no record of it is). The same rule as the recalculation's (``line_fuel``)."""

    kind = {STATIONARY: "stationary", MOBILE: "mobile"}.get(str(state.canonical_type_id))
    if kind is None:
        return None
    fuel_choices = parse_inputs(engagement.get("settings")).fuel_choices
    lines = {ln.key: ln for ln in loaded.lines}
    on_line: dict[Any, tuple[str, Any]] = {}  # record_index -> (the line's fuel, the record's quantity unit)
    system = {s.target for s in state.default_slots}  # where the system put it: only a person's move counts
    for slot in state.slots:
        line = lines.get(slot.target)
        fuel = None
        if slot.target not in system and line is not None and line.family == kind:
            fuel = line_fuel.single_fuel(line, ref, kind)
        if fuel is None:
            continue
        for position in slot.records:
            record = state.records[position]
            on_line[record.record_index] = (fuel, record.unit_of("activity_quantity") or record.best("activity_unit"))
    if not on_line:
        return None

    def differs(item: dict[str, Any]) -> bool:
        found = on_line.get(item.get("record_index"))
        return (item.get("field_name") == line_fuel.FIELD and found is not None
                and line_fuel.differs_from_line(item, kind, found[1], found[0], ref, fuel_choices))

    return differs


def _plan(state: Any, results: list[dict[str, Any]], decisions: list[dict[str, Any]], user: CurrentUser,
          include_flagged: bool, field_keys: list[str] | None, engagement: dict[str, Any],
          partly_read_now: bool = False, fuel_differs: Any = None, placing: Placing | None = None,
          edit_pending: bool = False) -> Plan:
    # BE-14: a document placed in a locked emission category has nothing accepted in bulk (each value is skipped)
    locked = category_lock.locked_in_slots(engagement.get("settings"), [s.target for s in state.slots]) is not None
    return plan_accept_all(
        results, visible(decisions, user), include_flagged=include_flagged, field_keys=field_keys,
        document_id=state.document_id, evidence_id=str(state.document.get("evidence_id") or "") or None,
        locked=locked, partly_read=partly_read_now, fuel_differs=fuel_differs, placing=placing, edit_pending=edit_pending,
        reference=frozenset(r.record_index for r in cl.reference_records(state.slots, state.records)))


def _partly_read(document: dict[str, Any], decision: dict[str, Any] | None) -> bool:
    """C-1: the document's latest read stopped in it and nobody has resolved that. The run is read again here, never
    taken from the cached Evidence tree, and a run that cannot be read refuses the request (503 ``runs_unavailable``):
    accept all never accepts on a guess."""

    try:
        run = documents_api.current_pipeline_service().latest_run_for_document(document)
    except Exception:  # noqa: BLE001 - any store failure: refuse, never accept
        raise _refuse(503, "runs_unavailable") from None
    return partly_read.blocks(run, decision, document)


def _agreed(results: list[dict[str, Any]], accepted: list[str]) -> dict[str, int]:
    """``agreed``: how many of the accepted values the rules and Sustentra's AI read the same (the agreement check,
    ``ai_value_check``); a count only, and it changes nothing about what is accepted. Absent while the check is off."""

    if not ai_value_check.enabled() or not results:
        return {}
    return {"agreed": ai_value_check.agreed_count(results[-1].get("items") or [], accepted)}


def _held(skipped: list[dict[str, Any]]) -> dict[str, int]:
    """The values left, counted by reason (BE-15d): what the "N held back" line says."""

    out: dict[str, int] = {}
    for entry in skipped:
        out[entry["reason"]] = out.get(entry["reason"], 0) + 1
    return out


@router.get("/engagements/{engagement_id}/documents/{document_id}/accept-all/preview")
async def accept_all_preview(
    engagement_id: str,
    document_id: str,
    include_flagged: bool = False,
    field_keys: Annotated[list[FieldKey] | None, Query(max_length=MAX_FIELD_KEYS)] = None,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Exactly what the POST would do now, writing nothing: its ``would_accept`` is the "Accept all N" label and
    the POST's ``expected_count``. Same refusals as the POST. ``field_keys`` is repeated (``?field_keys=a&field_keys=b``)."""

    engagement = await _visible_engagement(db, engagement_id, user, writing=False)
    state, results, partly, fuel_differs, placing, saved = await _checked_document(db, engagement, user, document_id)
    edited = await record_api.unaccepted_edit(db, engagement, document_id, user, saved, lock=False)
    plan = _plan(state, results, reviews_api.current_service().list_by_document(document_id), user,
                 include_flagged, field_keys, engagement, partly, fuel_differs, placing, edited)
    # a value whose record cannot be built is left by the POST as ``invalid``: the preview says so too
    service = reviews_api.current_service()
    records, unbuildable = service.prepare_accepts(plan.accept, user.email or "preview", None)
    skipped = [*plan.skipped, *({"field": str(c.get("candidate_id") or ""), "reason": "invalid"} for c, _ in unbuildable)]
    return {"would_accept": len(records), "fields": [r["candidate_id"] for r in records], "skipped": skipped,
            "held": _held(skipped), "values": plan.values, "document_id": document_id,
            **_agreed(results, [r["candidate_id"] for r in records])}


@router.post("/engagements/{engagement_id}/documents/{document_id}/accept-all")
async def accept_all(
    engagement_id: str,
    document_id: str,
    body: AcceptAllRequest,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    await _visible_engagement(db, engagement_id, user, writing=True)
    engagement = await _lock_engagement(db, engagement_id)
    state, results, partly, fuel_differs, placing, saved = await _checked_document(db, engagement, user, document_id)
    # under the engagement's lock, which a save of the record takes too: a save that came first is seen
    edited = await record_api.unaccepted_edit(db, engagement, document_id, user, saved, lock=True)

    context = AuditContext(
        org_id=org_of(user),
        actor_user_id=user.id,
        actor_role=user.role,
        engagement_id=str(engagement["id"]),
        pipeline_run_id=str(results[-1]["pipeline_run_id"]) if results and results[-1].get("pipeline_run_id") else None,
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )

    held_ai_disagrees = 0  # set by plan() below, under the lock: how many values were left for Sustentra's AI disagreeing
    document_values = 0  # set by plan() below: the values of the document, as the Evidence tree counts them

    def summary_for(count: int) -> dict[str, Any]:
        return {
            "event_type": BULK_ACCEPTED,
            "org_id": context.org_id,
            "actor_user_id": user.id,
            "actor_role": user.role,
            "target_type": "engagement",
            "target_id": str(engagement["id"]),
            "request_id": context.request_id,
            "ip_address": context.ip_address,
            "user_agent": context.user_agent,
            # ids and counts only: never a value, a unit or a file name
            "metadata": {"document_id": document_id, "engagement_id": str(engagement["id"]), "count": count,
                         "include_flagged": body.include_flagged,
                         "held_ai_disagrees": held_ai_disagrees},
        }

    def plan(decisions: list[dict[str, Any]]) -> Plan:
        # called with the decisions as read under the document's lock
        nonlocal held_ai_disagrees, document_values
        planned = _plan(state, results, decisions, user, body.include_flagged, body.field_keys, engagement, partly,
                        fuel_differs, placing, edited)
        held_ai_disagrees = _held(planned.skipped).get(AI_DISAGREES_REASON, 0)
        document_values = planned.values
        return planned

    try:
        # off the event loop: it waits for the document's lock, and the request that holds it may need the loop to finish
        records, skipped = await run_in_threadpool(
            reviews_api.current_service().accept_document, document_id, reviewer_id=user.email, org_id=org_of(user),
            audit=context, plan=plan, summary_for=summary_for, expected_count=body.expected_count)
    except CountChanged as changed:
        return JSONResponse(status_code=409, content={"detail": "count_changed", "current_count": changed.current})
    except EvidenceOwnedElsewhere:
        raise HTTPException(status_code=404, detail="Document not found.") from None
    except DBAPIError as exc:
        if is_lock_timeout(exc):  # the document's lock was held for 20 s: nothing was saved
            raise _refuse(409, "busy_try_again") from None
        raise

    return {
        "accepted": len(records),
        "accepted_fields": [r["candidate_id"] for r in records],
        "skipped": skipped,
        "held": _held(skipped),
        "values": document_values,
        "document_id": document_id,
        **_agreed(results, [r["candidate_id"] for r in records]),
    }
