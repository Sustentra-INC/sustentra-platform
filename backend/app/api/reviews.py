from __future__ import annotations

import re
from typing import Any

import anyio.from_thread
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.documents import current_pipeline_service, current_upload_service, refuse_archived_document
from backend.app.api.s1_access import (
    can_see,
    org_of,
    require_evidence,
    require_visible,
    s1_reader,
    s1_writer,
    visible,
)
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session

from sqlalchemy.exc import DBAPIError

from backend.app.repositories import s1_stores
from backend.app.repositories.s1_postgres import is_lock_timeout
from backend.app.services import category_lock, engagement_service, workpaper_item_service
from backend.app.services import document_total as dt
from backend.app.services.audit_log import write_audit_event_in_own_transaction
from backend.app.services.document_record import UNREADABLE_UNIT, fuel_of, partly_read_unit, unreadable_value
from backend.app.services.engagement_setup import team_initials_for
from backend.app.services.note_text import NoteInvalid, clean_note
from backend.app.services.review_decision_service import (
    HAND_ADDED_MARKERS,
    UNIT_LEFT_OUT,
    AuditContext,
    ReviewDecisionService,
    unit_left_out,
    with_hand_added_markers,
)
from backend.app.services.reviewed_evidence import (
    DOCUMENT_TOTAL,
    added_candidates,
    added_record_numbers,
    items_with_added,
    mark_review_targets,
    resolve_decisions,
    reviews_for_latest_type,
    retracted_ids,
    without_retracted,
)

router = APIRouter(prefix="/v1", tags=["reviews"])

# Module-level service backed by local JSONL persistence (ignored by git).
_service = ReviewDecisionService(
    repository=s1_stores.review_decisions(),
    audit_writer=write_audit_event_in_own_transaction,
)


def current_service():  # noqa: ANN201 - accessor for s1_access
    return _service


def configure_service(service: ReviewDecisionService) -> None:
    """Swap the module-level service (used by tests to inject a temp repo)."""

    global _service
    _service = service


MAX_NOTE = 1000


class ReviewDecisionRequest(BaseModel):
    candidate: dict
    decision: str
    # Ignored: the reviewer is the signed-in user (SEC-001). Kept for older clients.
    reviewer_id: str | None = None
    reviewed_value: str | float | int | bool | None = None
    reviewed_unit: str | None = None
    # Why a value was rejected (required then), or any note; kept with who and when.
    reviewer_note: str | None = Field(default=None, max_length=MAX_NOTE)
    # Backward-compatible aliases (output always uses the reviewed_* names).
    reviewed_by: str | None = None
    approved_value: str | float | int | bool | None = None
    approved_unit: str | None = None


# Fields whose "edit" picks between values the bill prints instead of correcting a misread one (E7: which of the two
# printed quantities counts, ``primary`` or ``alternate``): no reason is required. Values and notes are checked as ever.
REASON_EXEMPT_FIELDS = frozenset({"quantity_basis"})


def _edit_replaces_a_value(document_id: str, candidate_id: str, user: CurrentUser) -> bool:
    """Whether an edit of this candidate replaces a value the field already has: the reading's own value, or a standing
    accepted or edited decision (``added_values.edit_replaces_a_value``, the highlighter's rule)."""

    from backend.app.api.added_values import edit_replaces_a_value

    results = visible(current_pipeline_service().list_extraction_results_by_document(document_id), user)
    if not results:
        return False
    items = [i for i in (results[-1].get("items") or []) if isinstance(i, dict)]
    return edit_replaces_a_value(items, visible(_service.list_by_document(document_id), user), candidate_id)


def _latest_run_id(evidence_id: str, document_id: str) -> str | None:
    """The document's latest pipeline run, for the audit event. Best effort: a decision is never
    refused because the run could not be looked up."""

    try:
        from backend.app.api import pipeline as pipeline_api

        runs = [
            r for r in pipeline_api.current_service().list_runs_by_evidence(evidence_id)
            if r.get("document_id") == document_id and r.get("pipeline_run_id")
        ]
        return str(runs[-1]["pipeline_run_id"]) if runs else None
    except Exception:
        return None


COUNTED_IN_TOTAL_CODE = dt.COUNTED_IN_TOTAL
COUNTED_IN_TOTAL_MESSAGE = "This value is counted in the document's total. Undo accept to change it."


def refuse_counted_in_total(placing: dt.Placing, document: dict, results: list[dict], decisions: list[dict],
                            candidates: list[dict]) -> None:
    """409 ``counted_in_total`` for a decision on a value of a record counted in its document's accepted total, or on the
    total's own value (PRO-124): the figure counts there, so it is changed in the record or by undoing the Accept.
    ``decisions``: the document's, as read under its lock. ``placing``: ``placing_of``, read before the lock is taken:
    nothing here may wait for the event loop, which would keep every other request of the document waiting."""

    if not results or not any(d.get(DOCUMENT_TOTAL) for d in decisions):
        return
    found = dt.counted(document, str(results[-1].get("canonical_type_id") or ""), results[-1].get("items") or [],
                       reviews_for_latest_type(results, decisions), placing)
    if not found.in_total:
        return
    items = items_with_added(results[-1].get("items") or [], reviews_for_latest_type(results, decisions))
    index_of = {i.get("candidate_id"): i.get("record_index") for i in items}
    total = {i.get("candidate_id") for i, _ in found.total_items}
    if any(c.get("candidate_id") in total or index_of.get(c.get("candidate_id"), c.get("record_index")) in found.in_total
           for c in candidates):
        raise HTTPException(status_code=409,
                            detail={"code": COUNTED_IN_TOTAL_CODE, "message": COUNTED_IN_TOTAL_MESSAGE})


def placing_of(db: AsyncSession, document: dict) -> dt.Placing:
    """The Setup and the saved document decision that place this document's records, as they stand now. For a worker's
    thread, before the document's lock is taken."""

    from backend.app.api import evidence_tree as tree_api  # imports the engagement routes: not at the top

    engagement_id = document.get("engagement_id")
    engagement = anyio.from_thread.run(engagement_service.get_engagement, db, str(engagement_id)) if engagement_id else None
    saved = anyio.from_thread.run(_saved_decision, db, engagement, document) if engagement else None
    return dt.Placing.of(engagement, {str(document.get("document_id")): saved or {}}, lambda: tree_api._service().reference)


async def _locked_engagement(db: AsyncSession, document: dict, decision: str, user: CurrentUser) -> Any:
    """The engagement, only when a lock could matter for this decision (else None). Errors are not caught."""

    engagement_id = document.get("engagement_id")
    if decision not in ("accepted", "edited") or not engagement_id:
        return None
    engagement = await engagement_service.get_engagement(db, str(engagement_id))
    if engagement is None or (not user.is_provider and str(engagement["org_id"]) != str(user.org_id)):
        return None  # the engagement guard and the lookups above answer for these
    return engagement if category_lock.locked_set(engagement.get("settings")) else None


async def _saved_decision(db: AsyncSession, engagement: dict, document: dict) -> Any:
    items = await workpaper_item_service.get_items(db, engagement["id"], "document", [str(document["document_id"])])
    return items[0]["payload"] if items else None


def _refuse_if_locked(db: AsyncSession, document: dict, decision: str, user: CurrentUser) -> None:
    """BE-14: accepting or editing a value creates a number, so it is refused (409 ``category_locked``) while the
    document is placed in a locked emission category. Rejecting and asking for more evidence stay allowed.
    Without a lock nothing is checked and nothing is caught. With one, this document's own placement is read (not the
    engagement's whole tree); a failure of that read is refused as 409 ``category_check_failed`` (never a 500, never
    let through), except a lock timeout (``busy_try_again``)."""

    engagement = anyio.from_thread.run(_locked_engagement, db, document, decision, user)  # a worker's thread
    if engagement is None:
        return
    try:
        saved = anyio.from_thread.run(_saved_decision, db, engagement, document)
        from backend.app.api import evidence_tree as tree_api  # imports the engagement routes: not at the top

        document_id = str(document["document_id"])
        targets = tree_api._service().document_targets(
            engagement, document,
            visible(current_pipeline_service().list_extraction_results_by_document(document_id), user),
            visible(_service.list_by_document(document_id), user), saved)
    except HTTPException:
        raise
    except DBAPIError as exc:
        if is_lock_timeout(exc):
            raise HTTPException(status_code=409, detail="busy_try_again") from None
        raise HTTPException(status_code=409, detail="category_check_failed") from None
    except Exception:  # noqa: BLE001 - a lock that cannot be read refuses; it is not a 500
        raise HTTPException(status_code=409, detail="category_check_failed") from None
    category_lock.require_targets_unlocked(engagement.get("settings"), targets)


@router.put("/evidence/{evidence_id}/fields/{field_name}/review")
def review_field(
    evidence_id: str,
    field_name: str,
    payload: ReviewDecisionRequest,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict:
    candidate = payload.candidate
    if not isinstance(candidate, dict):
        raise HTTPException(status_code=400, detail="candidate must be an object.")
    if candidate.get("evidence_id") != evidence_id:
        raise HTTPException(
            status_code=400, detail="candidate.evidence_id does not match path evidence_id."
        )
    if candidate.get("field_name") != field_name:
        raise HTTPException(
            status_code=400, detail="candidate.field_name does not match path field_name."
        )

    # Shape checks above reveal nothing; ownership is checked before anything is read.
    require_evidence(evidence_id, user)
    document_id = str(candidate.get("document_id") or "")
    expected_prefix = f"candidate::{evidence_id}::{document_id}::{field_name}"
    candidate_id = str(candidate.get("candidate_id") or "")
    if candidate_id != expected_prefix and not candidate_id.startswith(expected_prefix + "::"):
        raise HTTPException(status_code=400, detail="candidate_id does not match the evidence, document and field.")
    document = next(
        (
            doc
            for doc in current_upload_service().list_documents_by_evidence(evidence_id)
            if doc.get("document_id") == document_id and can_see(doc, user)
        ),
        None,
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    refuse_archived_document(db, document)
    if "::total-" in candidate_id:  # PRO-124: a value of the document's total is changed in the record, never on its own
        raise HTTPException(status_code=409,
                            detail={"code": COUNTED_IN_TOTAL_CODE, "message": COUNTED_IN_TOTAL_MESSAGE})
    if "::added-" in candidate_id:
        # B-1 phase 2: a value a reviewer added has no read candidate; the one the server built is used, never the client's
        stored = added_candidates(visible(_service.list_by_document(document_id), user)).get(candidate_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="Added value not found.")
        candidate = {**stored}
    reviewer_id = user.email
    _refuse_if_locked(db, document, payload.decision, user)

    reviewed_value = (
        payload.reviewed_value if payload.reviewed_value is not None else payload.approved_value
    )
    reviewed_unit = (
        payload.reviewed_unit if payload.reviewed_unit is not None else payload.approved_unit
    )

    try:
        note = clean_note(payload.reviewer_note)  # trimmed; None when it shows nothing; a NUL would be a 500 in the JSONB
    except NoteInvalid:
        raise HTTPException(status_code=422, detail="note_invalid") from None
    if payload.decision == "rejected" and not note:
        raise HTTPException(status_code=400, detail="Say why the value is rejected: a reason is required.")
    if (payload.decision == "edited" and not note and field_name not in REASON_EXEMPT_FIELDS
            and _edit_replaces_a_value(document_id, candidate_id, user)):
        # E8 (R34): a correction of a value the field already has says why (the same rule as the highlighter); the
        # extracted value stays on record. Filling a field the read left empty keeps the note optional.
        raise HTTPException(status_code=422, detail="reason_required")

    results = visible(current_pipeline_service().list_extraction_results_by_document(document_id), user)

    if payload.decision in ("accepted", "edited") and results:
        latest = results[-1]
        item = next((i for i in latest.get("items") or [] if i.get("candidate_id") == candidate_id), candidate)
        value = reviewed_value if reviewed_value is not None else item.get("normalized_value")
        if unreadable_value(str(latest.get("canonical_type_id") or ""), field_name, value,
                            reviewed_unit or item.get("unit")):
            raise HTTPException(status_code=422, detail=UNREADABLE_UNIT)
    if payload.decision in ("accepted", "edited"):  # the unit the value is saved in: never read with a "'000" dropped
        latest = results[-1] if results else {}
        items = latest.get("items") or []
        item = next((i for i in items if i.get("candidate_id") == candidate_id), candidate)
        if field_name == "activity_unit":
            saved = reviewed_value if reviewed_value is not None else item.get("normalized_value")
        else:
            saved = reviewed_unit or item.get("unit")
        # accepting the read's own candidate unchanged gives no unit of a person's
        given = payload.decision == "edited" or reviewed_unit or reviewed_value is not None or "::added-" in candidate_id
        if given and partly_read_unit(str(latest.get("canonical_type_id") or ""), field_name, saved,
                                      fuel_of(items, item.get("record_index"))):
            raise HTTPException(status_code=422, detail=UNREADABLE_UNIT)

    placing = placing_of(db, document)

    def plan(stored: list[dict]) -> list[dict]:
        refuse_counted_in_total(placing, document, results, visible(stored, user), [candidate])
        entries = [{"candidate": candidate, "decision": payload.decision, "reviewer_id": reviewer_id,
                    "reviewed_value": reviewed_value, "reviewed_unit": reviewed_unit, "reviewer_note": note or None,
                    "org_id": org_of(user)}]
        if unit_left_out(results, visible(stored, user), entries):
            raise HTTPException(status_code=422, detail=UNIT_LEFT_OUT)
        if "::added-" in candidate_id:
            # a value added by hand stays one: the markers come from the decision this one replaces, never the client
            standing = without_retracted([d for d in with_hand_added_markers(visible(stored, user))
                                          if str(d.get("candidate_id")) == candidate_id])
            if not standing:  # removed since it was looked up above
                raise HTTPException(status_code=404, detail="Added value not found.")
            if standing[-1].get("reviewer_entered"):
                entries[0] |= {"extra": {k: standing[-1].get(k) for k in HAND_ADDED_MARKERS}, "carried": True}
        return entries

    try:
        return _service.submit_locked(
            document_id, plan,
            AuditContext(
                org_id=org_of(user),
                actor_user_id=user.id,
                actor_role=user.role,
                engagement_id=str(document["engagement_id"]) if document.get("engagement_id") else None,
                pipeline_run_id=_latest_run_id(evidence_id, document_id),
                request_id=getattr(request.state, "request_id", None),
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
            ),
        )[0]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DBAPIError as exc:
        if is_lock_timeout(exc):  # another save of this document held its lock for 20 s: nothing was saved
            raise HTTPException(status_code=409, detail="busy_try_again") from None
        raise


def latest_per_candidate(decisions: list[dict]) -> set[str]:
    """Ids of the latest decision on each candidate that is neither taken back nor a taking back: what is live when
    there is no read to judge the decisions by (an evidence's list)."""

    latest: dict[str, str] = {}
    for d in without_retracted(decisions):
        if d.get("review_decision_id"):
            latest[str(d.get("candidate_id"))] = str(d["review_decision_id"])
    return set(latest.values())


def with_location_keys(decisions: list[dict], live: set[str] | None = None) -> list[dict]:
    """Every decision carries ``live`` (true only for the latest decision that applies to its candidate: the one a card
    is built from; ``live`` is worked out as ``latest_per_candidate`` when not given) and the B-1 keys: ``reviewed_location`` (None when none was given, and for every decision made
    before B-1), ``added_by_reviewer``, ``reviewer_entered`` and ``retracts_review_decision_id``; a decision a reviewer
    removed also carries ``removed_by_decision_id``. Copies; the stored decisions are not changed."""

    undone = retracted_ids(decisions)  # a retraction taken back (an undone Accept's removal) no longer removes anything
    taken_back = {str(d["retracts_review_decision_id"]): d.get("review_decision_id") for d in decisions
                  if d.get("decision") == "retracted" and d.get("retracts_review_decision_id")
                  and str(d.get("review_decision_id")) not in undone}
    live = latest_per_candidate(decisions) if live is None else live
    out = []
    for d in decisions:
        shown = {"reviewed_location": None, "added_by_reviewer": False, "reviewer_entered": False,
                 "retracts_review_decision_id": None, "added_record": None, "entered_group": None,
                 "accept_id": None, "document_total": False, **{k: v for k, v in d.items() if k != "accept"},
                 "live": str(d.get("review_decision_id")) in live}
        if str(d.get("review_decision_id")) in taken_back:
            shown["removed_by_decision_id"] = taken_back[str(d.get("review_decision_id"))]
        out.append(shown)
    return out


@router.get("/evidence/{evidence_id}/reviews")
def list_evidence_reviews(evidence_id: str, user: CurrentUser = Depends(s1_reader)) -> list[dict]:
    return with_location_keys(with_hand_added_markers(visible(_service.list_by_evidence(evidence_id), user)))


# the same ids the page shows as "a reviewer" (``reviewerName``)
ID_NOT_A_NAME = re.compile(r"^(?:[0-9a-f]{8}-[0-9a-f]{4}-.*|(?:usr|user|u)[-_][\w-]+)$", re.IGNORECASE)


def with_reviewer_initials(decisions: list[dict], settings: dict[str, Any] | None) -> list[dict]:
    """Every decision also says who decided it as initials (``reviewer_initials``): Engagement setup's for that member,
    else worked from the e-mail; None when there is no reviewer, or an old decision is stored under an id, which names
    nobody. ``reviewer_id`` is unchanged."""

    known = {who: team_initials_for(settings, email=who) or None
             for who in {d.get("reviewer_id") for d in decisions} if who and not ID_NOT_A_NAME.match(who)}
    return [{**d, "reviewer_initials": known.get(d.get("reviewer_id"))} for d in decisions]


def document_reviews_view(results: list[dict], reviews: list[dict], settings: dict[str, Any] | None = None) -> list[dict]:
    """The body of ``GET /documents/{id}/reviews`` from the document's visible extraction results (oldest first) and
    visible decisions. Shared with the engagement's review-state batch, so the two never differ."""

    reviews = with_reviewer_initials(with_hand_added_markers(reviews), settings)
    if not results:
        return with_location_keys(reviews, set())  # nothing was read: no decision applies to anything
    # A decision made before a read as another document type was stored applies to none of its values: still listed.
    applying = reviews_for_latest_type(results, reviews)
    # the values a reviewer added with no read candidate (B-1 phase 2) are items too: they apply to their own candidate
    items = items_with_added(results[-1].get("items") or [], applying)
    marked = iter(mark_review_targets(items, applying))
    kept = {id(d) for d in applying}
    live = {str(r.decision["review_decision_id"]) for r in resolve_decisions(items, applying)
            if r.decision and r.decision.get("review_decision_id")}
    numbers = added_record_numbers(items)
    shown = with_location_keys(
        [next(marked) if id(d) in kept else {**d, "applies_to_candidate_id": None} for d in reviews], live)
    for d in shown:  # a record built by hand: its identity is the key to group by, its index is only where it sits now
        if d.get("added_record") and str(d["added_record"]) in numbers:
            d["record_index_now"] = numbers[str(d["added_record"])]
    return shown


@router.get("/documents/{document_id}/reviews")
def list_document_reviews(document_id: str, user: CurrentUser = Depends(s1_reader),
                          db: AsyncSession = Depends(get_db_session, scope="function")) -> list[dict]:
    """Every decision on the document, none removed. After a re-read, a decision that applies to a value
    under another candidate id says which (``applies_to_candidate_id``), and one that no longer applies to
    any value says None: the review screen leaves those values unreviewed."""

    reviews = visible(_service.list_by_document(document_id), user)
    from backend.app.api.documents import current_pipeline_service as pipeline_service

    document = current_upload_service().get_document(document_id) or {}
    engagement_id = document.get("engagement_id")
    engagement = anyio.from_thread.run(engagement_service.get_engagement, db, str(engagement_id)) if engagement_id else None
    return document_reviews_view(visible(pipeline_service().list_extraction_results_by_document(document_id), user),
                                 reviews, (engagement or {}).get("settings"))


@router.get("/candidates/{candidate_id}/reviews/latest")
def latest_candidate_review(candidate_id: str, user: CurrentUser = Depends(s1_reader)) -> dict:
    own = with_hand_added_markers(visible(_service.list_by_candidate(candidate_id), user))
    live = without_retracted(own)  # B-1: an added value the reviewer took back is no longer a decision on it
    return require_visible(with_location_keys(live[-1:])[0] if live else None, user,
                           "No review decision found for candidate.")
