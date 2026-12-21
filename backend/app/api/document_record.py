"""PRO-101: one record per document, with one Accept (the Record and Reference information boxes of document review).

* GET  /v1/engagements/{id}/documents/{document_id}/record               the record, and who accepted it and when
* PUT  /v1/engagements/{id}/documents/{document_id}/record               save the record as the reviewer has it in the boxes
* POST /v1/engagements/{id}/documents/{document_id}/record/accept        one Accept for the record and its Reference information
* POST /v1/engagements/{id}/documents/{document_id}/record/undo-accept    take the Accept back

The record is built on the document's read and review decisions (``services/document_record.py``). The PUT keeps the
whole record as sent (the page's Undo and Redo send the earlier or later state); a PUT of an accepted record un-accepts
it. Accept refuses (422 ``record_incomplete`` with ``missing``) while a required field is empty; otherwise it writes the
review decisions a field-by-field accept writes and signs the record off (who and when are the server's). Undo accept
takes those decisions back. Nothing here changes how a decision is counted.

Writers only for the writes (``s1_writer``); readers: org members and provider admins. Refused as the highlighter's route
refuses: 409 ``engagement_archived``, ``document_processing``, ``document_set_aside``, ``reference_document``,
``category_locked``, ``busy_try_again``. Also 404 (another org's engagement or document, or a document not in this
engagement), 409 ``document_not_read``, 409 ``no_record_for_type`` (a document type the sheet gives no record),
422 ``value_invalid``, ``duplicate_value``, ``too_many_values``, ``id_repeated``, 409 ``too_many_saved_changes``.
Audit events ``document_record_accepted`` and ``document_record_accept_undone`` (the document id only).
No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, StrictStr
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import added_values as added
from backend.app.api import documents as documents_api
from backend.app.api import reviews as reviews_api
from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api.s1_access import org_of, require_visible, s1_reader, s1_writer, visible
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.repositories.s1_postgres import is_lock_timeout
from backend.app.services import document_record as rec
from backend.app.services import engagement_service, request_service, workpaper_item_service
from backend.app.services.audit_log import write_audit_event
from backend.app.services.review_bulk_service import candidate_of, is_acceptable_candidate
from backend.app.services.reviewed_evidence import (
    added_candidates,
    items_with_added,
    retracted_ids,
)

register_coded_errors(__name__)
router = APIRouter(prefix="/v1", tags=["documents"])

ACCEPTED_EVENT = "document_record_accepted"
UNDONE_EVENT = "document_record_accept_undone"

Scalar = StrictStr | StrictInt | StrictFloat


class PairIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: Scalar | None = None
    unit: StrictStr | None = None


class OtherValueIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: StrictStr | None = Field(default=None, max_length=60)
    type: Literal["heat_content", "carbon_content", "other_value", "other_value_unit"]
    label: StrictStr | None = None
    number: Scalar | None = None
    unit: StrictStr | None = None
    value: StrictStr | None = None


class ReferenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: StrictStr | None = Field(default=None, max_length=60)
    label: StrictStr | None = None
    value: StrictStr | None = None


class RecordIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fuel: StrictStr | None = None
    date_kind: Literal["period", "date"] = "period"
    period_start: StrictStr | None = None
    period_end: StrictStr | None = None
    date: StrictStr | None = None
    quantity: PairIn = PairIn()
    quantity_second: PairIn | None = None
    other_values: list[OtherValueIn] = []
    description: StrictStr | None = None
    reference: list[ReferenceIn] = []


def _refuse(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail=code)


class Loaded:
    def __init__(self, document: dict[str, Any], latest: dict[str, Any], items: list[dict[str, Any]],
                 record_items: list[dict[str, Any]], decisions: list[dict[str, Any]]) -> None:
        self.document, self.latest, self.items, self.record_items, self.decisions = document, latest, items, record_items, decisions
        self.canonical = str(latest.get("canonical_type_id") or "")
        self.index = rec.record_index_of(items)


def _load(engagement_id: str, document_id: str, user: CurrentUser) -> Loaded:
    document = require_visible(documents_api.current_upload_service().get_document(document_id), user, "Document not found.")
    if str(document.get("engagement_id")) != str(engagement_id):
        raise HTTPException(status_code=404, detail="Document not found.")
    results = visible(documents_api.current_pipeline_service().list_extraction_results_by_document(document_id), user)
    if not results:
        raise _refuse(409, "document_not_read")
    latest = results[-1]
    if not rec.supported(latest.get("canonical_type_id")):
        raise _refuse(409, "no_record_for_type")
    items = [i for i in (latest.get("items") or []) if isinstance(i, dict)]
    decisions = visible(reviews_api.current_service().list_by_document(document_id), user)
    index = rec.record_index_of(items)
    record_items = [i for i in items_with_added(items, decisions)
                    if i.get("record_index") == index or (index is None and i.get("record_index") is None)]
    return Loaded(document, latest, items, record_items, decisions)


def _state(payload: dict[str, Any] | None) -> dict[str, Any]:
    stored = (payload or {}).get(rec.KEY)
    return stored if isinstance(stored, dict) else {}


def _shown(state: dict[str, Any], loaded: Loaded) -> dict[str, Any]:
    draft = state.get("draft")
    record = draft if isinstance(draft, dict) else rec.derived(loaded.canonical, loaded.record_items, loaded.decisions)
    signed = state.get("accepted")
    return {
        "document_id": str(loaded.document["document_id"]),
        "record": record,
        "accepted": {"by": signed["by"], "at": signed["at"]} if isinstance(signed, dict) else None,
    }


async def _stored(db: AsyncSession, engagement: dict[str, Any], document_id: str, *, lock: bool) -> dict[str, Any]:
    rows = await workpaper_item_service.get_items(db, engagement["id"], "document", [document_id], for_update=lock)
    return rows[0]["payload"] if rows and isinstance(rows[0]["payload"], dict) else {}


async def _save(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser, document_id: str,
                payload: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    payload = {**payload, "documentId": document_id, rec.KEY: state}
    if workpaper_item_service.payload_size(payload) > workpaper_item_service.MAX_PAYLOAD_BYTES:
        raise _refuse(409, "too_many_saved_changes")
    await workpaper_item_service.save_item(
        db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind="document", item_key=document_id,
        payload=payload, user_id=user.id)
    return payload


async def _audit(db: AsyncSession, request: Request, user: CurrentUser, event: str, engagement: dict[str, Any],
                 document_id: str) -> None:
    await write_audit_event(
        db, event, org_id=engagement["org_id"], actor_user_id=user.id, actor_role=user.role,
        target_type="engagement", target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"),
        metadata={"document_id": document_id})


def _acceptance_entries(loaded: Loaded, record: dict[str, Any], user: CurrentUser,
                        decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The decisions Accept writes: for each value of the record the read has a field for, ``accepted`` when it is what
    the read found, else ``edited`` with the reviewer's value; a field the read has no candidate for gets one the
    server builds (the highlighter's phase 2), with no place. Values on a twin reading (a conflict) are saved on each."""

    document, latest, items, index = loaded.document, loaded.latest, loaded.items, loaded.index
    document_id = str(document["document_id"])
    merged = items_with_added(items, decisions)
    known = added_candidates(decisions)
    numbers = added.added_record_numbers(merged)
    entries: list[dict[str, Any]] = []
    for field_name, value, unit in rec.decision_values(loaded.canonical, record):
        if not added._field_on_type(items, loaded.canonical, field_name):
            continue
        request = added.AddedValueRequest(field_name=field_name, record_index=index, value=value if value is not None else "",
                                          unit=unit)
        target = added._target(field_name, request, items, decisions, known, numbers, None)
        value_type = added._value_type(loaded.canonical, field_name)
        stored_value = added._checked_value(value, value_type)
        if target.item is not None:
            for item in [target.item, *target.twins]:
                evidence_id = str(item.get("evidence_id") or document.get("evidence_id") or "")
                if not evidence_id or not is_acceptable_candidate(item, document_id, evidence_id):
                    raise _refuse(409, "candidate_unusable")
                candidate = candidate_of(item)
                for key in ("record_index", "record_key"):
                    if item.get(key) is not None:
                        candidate[key] = item[key]
                same = rec.same_value(stored_value, item.get("normalized_value")) and (
                    unit is None or rec.same_value(unit, item.get("unit")))
                entry: dict[str, Any] = {"candidate": candidate, "reviewer_id": user.email, "org_id": org_of(user)}
                if same and not rec._blank(item.get("normalized_value")):
                    entries.append({**entry, "decision": "accepted"})
                else:
                    entries.append({**entry, "decision": "edited", "reviewed_value": stored_value, "reviewed_unit": unit or None})
            continue
        place_less = {"reviewed_location": None, "added_by_reviewer": True, "reviewer_entered": True,
                      "added_record": target.identity, "entered_group": uuid4().hex[:12]}
        candidate = target.candidate or added._new_candidate(
            document, latest, items, target, field_name, stored_value, unit, None, numbers.get(target.identity or "", None))
        entries.append({"candidate": candidate, "decision": "edited", "reviewer_id": user.email, "org_id": org_of(user),
                        "reviewed_value": stored_value, "reviewed_unit": unit or None, "extra": place_less})
    return entries


def _take_back_entries(ids: list[str], decisions: list[dict[str, Any]], user: CurrentUser) -> list[dict[str, Any]]:
    gone = retracted_ids(decisions)
    return [{"candidate": d["candidate_snapshot"], "decision": "retracted", "reviewer_id": user.email, "org_id": org_of(user),
             "extra": {"retracts_review_decision_id": str(d["review_decision_id"])}}
            for d in decisions if str(d.get("review_decision_id")) in set(ids) and str(d.get("review_decision_id")) not in gone]


def _write(document: dict[str, Any], request: Request, user: CurrentUser, plan: Any, evidence_id: str) -> list[dict[str, Any]]:
    run_id = reviews_api._latest_run_id(evidence_id, str(document["document_id"])) if evidence_id else None
    audit = added._audit(request, user, document, evidence_id, run_id)
    try:
        return reviews_api.current_service().submit_locked(str(document["document_id"]), plan, audit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DBAPIError as exc:
        if is_lock_timeout(exc):
            raise _refuse(409, "busy_try_again") from None
        raise


def _take_back(loaded: Loaded, state: dict[str, Any], request: Request, user: CurrentUser) -> None:
    signed = state.get("accepted")
    ids = [str(i) for i in (signed or {}).get("decision_ids", [])] if isinstance(signed, dict) else []
    if not ids:
        return
    evidence_id = str(loaded.document.get("evidence_id") or "")
    _write(loaded.document, request, user, lambda stored: _take_back_entries(ids, visible(stored, user), user), evidence_id)


async def _locked(db: AsyncSession, engagement_id: str, document_id: str) -> dict[str, Any]:
    if not workpaper_item_service.ITEM_KEY.match(document_id):
        raise HTTPException(status_code=404, detail="Document not found.")
    engagement = await engagement_service.lock_engagement(db, engagement_id)  # the lock every Evidence write takes
    if engagement is None:
        raise _refuse(404, "engagement_not_found")
    return engagement


@router.get("/engagements/{engagement_id}/documents/{document_id}/record")
async def get_record(
    engagement_id: str,
    document_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    engagement = await _visible(db, engagement_id, user)
    loaded = await run_in_threadpool(_load, engagement_id, document_id, user)
    return _shown(_state(await _stored(db, engagement, document_id, lock=False)), loaded)


@router.put("/engagements/{engagement_id}/documents/{document_id}/record")
async def save_record(
    engagement_id: str,
    document_id: str,
    body: RecordIn,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    _open: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    engagement = await _locked(db, engagement_id, document_id)
    loaded = await run_in_threadpool(_load, engagement_id, document_id, user)
    try:
        record = rec.checked(body.model_dump())
    except rec.RecordInvalid as exc:
        raise _refuse(422, str(exc)) from None
    await run_in_threadpool(added._guard_writable, db, loaded.document, user)
    payload = await _stored(db, engagement, document_id, lock=True)
    state = _state(payload)
    was_accepted = isinstance(state.get("accepted"), dict)
    if was_accepted:  # editing an accepted record un-accepts it: its decisions are taken back first
        await run_in_threadpool(_take_back, loaded, state, request, user)
    state = {"draft": record}
    await _save(db, engagement, user, document_id, payload, state)
    if was_accepted:
        await _audit(db, request, user, UNDONE_EVENT, engagement, document_id)
    return _shown(state, loaded)


@router.post("/engagements/{engagement_id}/documents/{document_id}/record/accept")
async def accept_record(
    engagement_id: str,
    document_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    _open: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    engagement = await _locked(db, engagement_id, document_id)
    loaded = await run_in_threadpool(_load, engagement_id, document_id, user)
    payload = await _stored(db, engagement, document_id, lock=True)
    state = _state(payload)
    if isinstance(state.get("accepted"), dict):  # a second click changes nothing and is not logged twice
        return _shown(state, loaded)
    shown = _shown(state, loaded)
    record = shown["record"]
    missing = rec.missing_fields(record)
    if missing:
        return JSONResponse(status_code=422, content={"detail": "record_incomplete", "missing": missing})
    await run_in_threadpool(added._guard_writable, db, loaded.document, user)
    evidence_id = str(next((i.get("evidence_id") for i in loaded.items if i.get("evidence_id")), None)
                      or loaded.document.get("evidence_id") or "")
    saved = await run_in_threadpool(
        _write, loaded.document, request, user,
        lambda stored: _acceptance_entries(loaded, record, user, visible(stored, user)), evidence_id)
    actor = request_service.actor_of(user)
    state = {"draft": record, "accepted": {
        "by": actor.name, "user_id": actor.user_id, "at": request_service.stamp(datetime.now(UTC)),
        "decision_ids": [str(d["review_decision_id"]) for d in saved]}}
    await _save(db, engagement, user, document_id, payload, state)
    await _audit(db, request, user, ACCEPTED_EVENT, engagement, document_id)
    return _shown(state, loaded)


@router.post("/engagements/{engagement_id}/documents/{document_id}/record/undo-accept")
async def undo_accept(
    engagement_id: str,
    document_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    _open: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    engagement = await _locked(db, engagement_id, document_id)
    loaded = await run_in_threadpool(_load, engagement_id, document_id, user)
    payload = await _stored(db, engagement, document_id, lock=True)
    state = _state(payload)
    if not isinstance(state.get("accepted"), dict):
        raise _refuse(409, "not_accepted")
    await run_in_threadpool(added._guard_writable, db, loaded.document, user)
    await run_in_threadpool(_take_back, loaded, state, request, user)
    state = {"draft": state["draft"]} if "draft" in state else {}
    await _save(db, engagement, user, document_id, payload, state)
    await _audit(db, request, user, UNDONE_EVENT, engagement, document_id)
    return _shown(state, loaded)
