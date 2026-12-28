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
PRO-102: each value can carry a highlight location (``fuel_location``, ``period_location``, ``date_location``, a pair's
``number_location`` and ``unit_location``, an other value's ``location``, a reference pair's ``location``), in the shapes of the
highlighter (``added_values.Location``: page box, sheet cell, line), checked against the stored file on PUT (the highlighter's
codes: 422 ``location_invalid``, 404 ``page_not_found``, ...); a location that is not of those shapes is a 422 from the body
check. A location sent replaces the one held; none sent clears it. Accept passes each value's location to the decision it
writes as its ``reviewed_location``.
Audit events ``document_record_accepted`` and ``document_record_accept_undone`` (the document id only).
No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, StrictStr, TypeAdapter
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import added_values as added
from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import reviews as reviews_api
from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api.s1_access import org_of, require_visible, s1_reader, s1_writer, visible
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.repositories.s1_postgres import is_lock_timeout
from backend.app.services import calculation_lines as cl
from backend.app.services import document_record as rec
from backend.app.services import engagement_service, request_service, workpaper_item_service
from backend.app.services.audit_log import write_audit_event
from backend.app.services.review_bulk_service import candidate_of, is_acceptable_candidate
from backend.app.services.bill_alternate import BASIS_FIELD
from backend.app.services.reviewed_evidence import (
    LEFT_OUT,
    REVIEWED,
    added_candidates,
    items_with_added,
    resolve_decisions,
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
    number_location: added.Location | None = None
    unit_location: added.Location | None = None


class OtherValueIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: StrictStr | None = Field(default=None, max_length=60)
    type: Literal["heat_content", "carbon_content", "vehicle_type", "model_year", "distance", "other_value", "other_value_unit"]
    label: StrictStr | None = None
    number: Scalar | None = None
    unit: StrictStr | None = None
    value: StrictStr | None = None
    number_location: added.Location | None = None
    unit_location: added.Location | None = None
    location: added.Location | None = None


class ReferenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: StrictStr | None = Field(default=None, max_length=60)
    label: StrictStr | None = None
    value: StrictStr | None = None
    location: added.Location | None = None


class RecordIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fuel: StrictStr | None = None
    date_kind: Literal["period", "date"] = "period"
    period_start: StrictStr | None = None
    period_end: StrictStr | None = None
    date: StrictStr | None = None
    fuel_location: added.Location | None = None
    period_location: added.Location | None = None
    date_location: added.Location | None = None
    quantity: PairIn = PairIn()
    quantity_second: PairIn | None = None
    other_values: list[OtherValueIn] = []
    description: StrictStr | None = None
    reference: list[ReferenceIn] = []


def _refuse(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail=code)


class Loaded:
    def __init__(self, document: dict[str, Any], results: list[dict[str, Any]], items: list[dict[str, Any]],
                 record_items: list[dict[str, Any]], decisions: list[dict[str, Any]],
                 reference: frozenset[Any] = frozenset()) -> None:
        self.document, self.results, self.latest, self.items = document, results, results[-1], items
        self.record_items, self.decisions = record_items, decisions
        self.canonical = str(self.latest.get("canonical_type_id") or "")
        self.reference = reference  # the records (``record_index``) that sit in Block 1 of a document split between places
        self.index = _first_outside(items, reference)

    @property
    def shown_items(self) -> list[dict[str, Any]]:
        """The items the record is built from."""

        return self.record_items


def _first_outside(items: list[dict[str, Any]], reference: frozenset[Any]) -> int | None:
    """The record the document's record is about: the first that does not sit in Block 1."""

    return rec.record_index_of([i for i in items if i.get("record_index") not in reference])


def _load_as_filed(engagement: dict[str, Any], document_id: str, user: CurrentUser, payload: dict[str, Any]) -> Loaded:
    """The document without its records that sit in Block 1, when it is split between Block 1 (reference only) and other
    places: they are never shown, accepted or taken back here. One that is wholly there is answered as it is; the writes
    refuse it (``added_values._guard_writable``)."""

    loaded = _load(str(engagement["id"]), document_id, user)
    moves = payload.get("placements")
    if not any(isinstance(m, dict) and m.get("to") == cl.BLOCK_SUMMARY for m in (moves if isinstance(moves, list) else [])):
        return loaded  # only a reviewer's move puts part of a document there
    reference = frozenset(r.record_index for r in tree_api._service().summary_block_records(
        engagement, loaded.document, loaded.results, loaded.decisions, payload))
    every = {i.get("record_index") for i in items_with_added(loaded.items, loaded.decisions)}
    return loaded if not reference or every <= reference else _load(str(engagement["id"]), document_id, user, reference)


def _guard_writable(db: AsyncSession, loaded: Loaded, user: CurrentUser) -> "added.Place | None":
    """The refusals of a value added by hand, for the record shown: the document wholly in Block 1, or this record."""

    place = added._guard_writable(db, loaded.document, user, per_record=True)
    if place is not None and loaded.index in {r.record_index for r in place.reference}:
        raise _refuse(409, "reference_document")
    return place


def _load(engagement_id: str, document_id: str, user: CurrentUser, reference: frozenset[Any] = frozenset()) -> Loaded:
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
    index = _first_outside(items, reference)
    record_items = [i for i in items_with_added(items, decisions)
                    if i.get("record_index") == index or (index is None and i.get("record_index") is None)]
    return Loaded(document, results, items, record_items, decisions, reference)


RECORD_INDEX = "record_index"


def _state(payload: dict[str, Any] | None, loaded: Loaded) -> dict[str, Any]:
    """What is saved for the record shown. A draft made on another record (the one before it was moved to Block 1, or
    after) is not this record's: it is left out, so no figure of one record is ever accepted on another."""

    canonical = loaded.canonical
    stored = (payload or {}).get(rec.KEY)
    if not isinstance(stored, dict) or stored.get(RECORD_INDEX, rec.record_index_of(loaded.items)) != loaded.index:
        return {}
    if isinstance(stored.get("draft"), dict):  # a draft saved before PRO-103 holds mobile vehicle type / model year as pairs
        return {**stored, "draft": rec.upgraded(canonical, stored["draft"])}
    return stored


def _with_checked_places(record: dict[str, Any], held: dict[str, Any], document: dict[str, Any], document_id: str,
                         user: CurrentUser) -> dict[str, Any]:
    """The record with each highlight location checked against the stored file as the highlighter checks one (a place
    the record already holds is not checked again) and kept in the form the answer shows."""

    new = [p for p in rec.places_of(record) if p not in rec.places_of(held)]
    if not new:
        return record
    _doc, path = added.stored_file(document_id, user)
    checked: dict[str, dict[str, Any]] = {}
    memo: dict[Any, Any] = {}  # the file's page count and content, worked out once for the whole PUT

    def check(place: dict[str, Any]) -> dict[str, Any]:
        key = repr(sorted(place.items(), key=str))
        if place not in new:
            return place
        if key not in checked:
            parsed: Any = TypeAdapter(added.Location).validate_python(place)
            checked[key] = rec.from_place(added.validated_location(parsed, document, path, memo))
        return checked[key]

    return rec.map_places(record, check)


def _standing(loaded: Loaded, exclude: set[str] | None = None) -> dict[str, str]:
    """Field name -> the ids of the decisions that stand on the record's candidates now (``exclude``: decisions to leave
    out, as if they were not made). What a draft was made against: a different answer later means the field was decided
    one by one since."""

    kept = [d for d in loaded.decisions if str(d.get("review_decision_id")) not in (exclude or set())]
    merged = items_with_added(loaded.items, kept)
    out: dict[str, list[str]] = {}
    for item, resolved in zip(merged, resolve_decisions(merged, kept)):
        if item.get("record_index") != loaded.index and not (loaded.index is None and item.get("record_index") is None):
            continue
        if resolved.decision is not None:
            out.setdefault(str(item.get("field_name")), []).append(str(resolved.decision.get("review_decision_id")))
    return {k: ",".join(sorted(v)) for k, v in out.items()}


def _changed_since(state: dict[str, Any], loaded: Loaded, exclude: set[str]) -> set[str]:
    """The record's fields decided one by one since the draft was saved (its ``basis``)."""

    basis = state.get("basis")
    if not isinstance(basis, dict):
        return set()
    now = _standing(loaded, exclude)
    return {f for f in rec.record_fields(loaded.canonical) if basis.get(f, "") != now.get(f, "")}


def _accepted(state: dict[str, Any], loaded: Loaded) -> dict[str, Any] | None:
    """The sign-off, while it still holds: every decision Accept wrote still stands. A value decided one by one since, or
    a decision taken back, un-accepts the record."""

    signed = state.get("accepted")
    if not isinstance(signed, dict):
        return None
    live = {i for ids in _standing(loaded).values() for i in ids.split(",")}
    return signed if {str(i) for i in signed.get("decision_ids", [])} <= live else None


def _current(state: dict[str, Any], loaded: Loaded) -> dict[str, Any]:
    """The record as the page should show it: the saved draft, with any field decided one by one since taken from the
    decisions."""

    draft = state.get("draft")
    if not isinstance(draft, dict):
        return rec.derived(loaded.canonical, loaded.record_items, loaded.decisions)
    signed = state.get("accepted")
    exclude = {str(i) for i in signed.get("decision_ids", [])} if isinstance(signed, dict) else set()
    changed = _changed_since(state, loaded, exclude)
    return rec.overlay(loaded.canonical, draft, loaded.record_items, loaded.decisions, changed)[0] if changed else draft


def _other_records(loaded: Loaded) -> list[int]:
    """The document's records this record does not hold, by number. Where there are any, the record is the first one's own
    values (records of several places or fuels are never added up) and these are reviewed one by one."""

    held = {i.get("record_index") for i in loaded.shown_items}
    every = {i.get("record_index") for i in items_with_added(loaded.items, loaded.decisions)}
    return sorted(i for i in every - held - loaded.reference if isinstance(i, int))


def _quantity_gap(loaded: Loaded) -> str | None:
    """Why the record's quantity is empty, when the records it is made of say so (``rec.quantity_gap``)."""

    groups: dict[Any, list[dict[str, Any]]] = {}
    for item in loaded.shown_items:
        groups.setdefault(item.get("record_index"), []).append(item)
    return rec.quantity_gap([rec._standing(g, loaded.decisions) for g in groups.values()
                             if any(i.get("field_name") == "activity_quantity" for i in g)])


def _shown(state: dict[str, Any], loaded: Loaded) -> dict[str, Any]:
    signed = _accepted(state, loaded)
    return {
        "document_id": str(loaded.document["document_id"]),
        "record": _current(state, loaded),
        "accepted": {"by": signed["by"], "at": signed["at"]} if signed else None,
        "other_records": _other_records(loaded),
        "quantity_gap": _quantity_gap(loaded),
        "fields": rec.fields_of(loaded.canonical),
    }


async def _stored(db: AsyncSession, engagement: dict[str, Any], document_id: str, *, lock: bool) -> dict[str, Any]:
    rows = await workpaper_item_service.get_items(db, engagement["id"], "document", [document_id], for_update=lock)
    return rows[0]["payload"] if rows and isinstance(rows[0]["payload"], dict) else {}


async def _save(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser, document_id: str,
                payload: dict[str, Any], state: dict[str, Any], loaded: Loaded) -> dict[str, Any]:
    if loaded.index != rec.record_index_of(loaded.items):  # not the document's first record: which one it is about
        state = {**state, RECORD_INDEX: loaded.index}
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
    server builds (the highlighter's phase 2). Each decision carries the value's highlight location as its ``reviewed_location``. Values on a twin reading (a conflict) are saved on each."""

    document, latest, items, index = loaded.document, loaded.latest, loaded.items, loaded.index
    document_id = str(document["document_id"])
    merged = items_with_added(items, decisions)
    known = added_candidates(decisions)
    numbers = added.added_record_numbers(merged)
    entries: list[dict[str, Any]] = []
    present = {name for name, _value, _unit, _place in rec.decision_values(loaded.canonical, record)}
    entries += _removed_entries(loaded, present, merged, decisions, user)
    # what the read has for the record and the record does not hold: no value to review while this Accept stands
    left_out: dict[str, list[Any]] = {}
    for item in loaded.record_items:
        if item.get("field_name") in {*rec.record_fields(loaded.canonical), BASIS_FIELD} - present:
            left_out.setdefault(str(item["field_name"]), []).append(item.get("normalized_value"))
    for field_name, value, unit, place in rec.decision_values(loaded.canonical, record):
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
                read_unit = item.get("unit")
                if rec._blank(read_unit) and field_name == "activity_quantity":  # a unit kept only on activity_unit
                    read_unit = next((i.get("normalized_value") for i in loaded.record_items
                                      if i.get("field_name") == "activity_unit"), None)
                same = rec.same_value(stored_value, item.get("normalized_value")) and (
                    unit is None or rec.same_value(unit, read_unit))
                entry: dict[str, Any] = {"candidate": candidate, "reviewer_id": user.email, "org_id": org_of(user)}
                if place is not None:  # the highlight the reviewer gave this value
                    entry["extra"] = {"reviewed_location": place}
                if left_out and field_name == "activity_quantity":
                    entry["extra"] = {**entry.get("extra", {}), LEFT_OUT: left_out}
                if same and not rec._blank(item.get("normalized_value")):
                    entries.append({**entry, "decision": "accepted"})
                else:
                    entries.append({**entry, "decision": "edited", "reviewed_value": stored_value, "reviewed_unit": unit or None})
            continue
        built = {"reviewed_location": place, "added_by_reviewer": True, "reviewer_entered": True,
                 "added_record": target.identity, "entered_group": uuid4().hex[:12],
                 **({LEFT_OUT: left_out} if left_out and field_name == "activity_quantity" else {})}
        candidate = target.candidate or added._new_candidate(
            document, latest, items, target, field_name, stored_value, unit, place, numbers.get(target.identity or "", None))
        entries.append({"candidate": candidate, "decision": "edited", "reviewer_id": user.email, "org_id": org_of(user),
                        "reviewed_value": stored_value, "reviewed_unit": unit or None, "extra": built})
    return entries


def _removed_entries(loaded: Loaded, present: set[str], merged: list[dict[str, Any]], decisions: list[dict[str, Any]],
                     user: CurrentUser) -> list[dict[str, Any]]:
    """A value the record no longer holds (a second quantity, an other value, a reference pair, the end date of a period
    turned into a date) stops counting: every accepted or edited decision on that field is taken back."""

    gone = retracted_ids(decisions)
    out: list[dict[str, Any]] = []
    names = rec.record_fields(loaded.canonical) - present
    for item, resolved in zip(merged, resolve_decisions(merged, decisions)):
        if item.get("field_name") not in names or item.get("record_index") != loaded.index:
            continue
        for held in resolved.history:
            if held.get("decision") in REVIEWED and str(held.get("review_decision_id")) not in gone:
                out.append({"candidate": held["candidate_snapshot"], "decision": "retracted", "reviewer_id": user.email,
                            "org_id": org_of(user),
                            "extra": {"retracts_review_decision_id": str(held["review_decision_id"])}})
    return out


def _take_back_entries(ids: list[str], removed: list[str], decisions: list[dict[str, Any]],
                       user: CurrentUser) -> list[dict[str, Any]]:
    """Undo what an Accept wrote: take back its decisions (``ids``, those still standing), and take back the retractions
    it wrote for values removed from the record (``removed`` are the decisions those retractions took back), so each of
    those decisions stands again as it was made; the history shows this reviewer undid the removal. A decision made on
    that value since still wins, being the latest."""

    gone = retracted_ids(decisions)
    out = [{"candidate": d["candidate_snapshot"], "decision": "retracted", "reviewer_id": user.email, "org_id": org_of(user),
            "extra": {"retracts_review_decision_id": str(d["review_decision_id"])}}
           for d in decisions if str(d.get("review_decision_id")) in set(ids) and str(d.get("review_decision_id")) not in gone]
    for d in decisions:
        if d.get("decision") == "retracted" and str(d.get("retracts_review_decision_id")) in set(removed) \
                and str(d.get("review_decision_id")) not in gone:
            out.append({"candidate": d["candidate_snapshot"], "decision": "retracted", "reviewer_id": user.email,
                        "org_id": org_of(user), "extra": {"retracts_review_decision_id": str(d["review_decision_id"])}})
    return out


def _entries_outside_summary(place: "added.Place | None", loaded: Loaded, record: dict[str, Any], user: CurrentUser,
                             decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What Accept writes, refused when the record would then be filed in Block 1 (its fuel or facility was changed to
    that of a line the reviewer moved there): it could not be reviewed or taken back there."""

    entries = _acceptance_entries(loaded, record, user, decisions)
    added._refuse_if_filed_in_summary_block(
        place, loaded.document, loaded.results, decisions,
        [{"reviewed_value": e["candidate"].get("normalized_value"), "reviewed_unit": e["candidate"].get("unit"),
          "extra": {}, **e} for e in entries])
    return entries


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


def _ids_of(state: dict[str, Any]) -> list[str]:
    signed = state.get("accepted")
    return [str(i) for i in signed.get("decision_ids", [])] if isinstance(signed, dict) else []


def _removed_of(state: dict[str, Any]) -> list[str]:
    signed = state.get("accepted")
    return [str(i) for i in signed.get("removed_ids", [])] if isinstance(signed, dict) else []


def _take_back(loaded: Loaded, ids: list[str], removed: list[str], request: Request, user: CurrentUser) -> None:
    """Reverse an Accept: its decisions are taken back (those still standing: a retraction is never written twice) and the
    decisions it took back for removed values are given back."""

    if not ids and not removed:
        return
    evidence_id = str(loaded.document.get("evidence_id") or "")
    _write(loaded.document, request, user,
           lambda stored: _take_back_entries(ids, removed, visible(stored, user), user), evidence_id)


def _reload(loaded: Loaded, user: CurrentUser) -> Loaded:
    return _load(str(loaded.document["engagement_id"]), str(loaded.document["document_id"]), user, loaded.reference)


async def _load_with(db: AsyncSession, engagement: dict[str, Any], document_id: str, user: CurrentUser, *,
                     lock: bool) -> tuple[Loaded, dict[str, Any], dict[str, Any]]:
    """The document, its saved decisions (``payload``) and what is saved for its record."""

    payload = await _stored(db, engagement, document_id, lock=lock)
    loaded = await run_in_threadpool(_load_as_filed, engagement, document_id, user, payload)
    return loaded, payload, _state(payload, loaded)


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
    loaded, _payload, state = await _load_with(db, engagement, document_id, user, lock=False)
    return _shown(state, loaded)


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
    loaded, payload, state = await _load_with(db, engagement, document_id, user, lock=True)
    try:
        held = state.get("draft")
        kept = {str(o.get("type")) for o in (held.get("other_values") or [] if isinstance(held, dict) else [])
                if isinstance(o, dict)}
        record = rec.checked(body.model_dump(), loaded.canonical, kept)
    except rec.RecordInvalid as exc:
        raise _refuse(422, str(exc)) from None
    if record == _current(state, loaded):  # nothing changed: nothing is un-accepted, taken back or written
        return _shown(state, loaded)
    await run_in_threadpool(_guard_writable, db, loaded, user)  # a locked document: its code, before any file is read
    record = await run_in_threadpool(_with_checked_places, record, _current(state, loaded), loaded.document, document_id, user)
    if record == _current(state, loaded):
        return _shown(state, loaded)
    ids = _ids_of(state)
    if ids:  # editing an accepted record un-accepts it: its decisions are taken back first
        await run_in_threadpool(_take_back, loaded, ids, _removed_of(state), request, user)
        loaded = await run_in_threadpool(_reload, loaded, user)
    state = {"draft": record, "basis": _standing(loaded)}
    await _save(db, engagement, user, document_id, payload, state, loaded)
    if ids:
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
    loaded, payload, state = await _load_with(db, engagement, document_id, user, lock=True)
    if _accepted(state, loaded) is not None:  # a second click changes nothing and is not logged twice
        return _shown(state, loaded)
    old_ids = set(_ids_of(state))
    draft = state.get("draft")
    if isinstance(draft, dict):
        changed = _changed_since(state, loaded, old_ids)
        if changed:  # decided one by one since the draft: refuse, and keep the draft with those values taken from the decisions
            record, names = rec.overlay(loaded.canonical, draft, loaded.record_items, loaded.decisions, changed)
            await _save(db, engagement, user, document_id, payload,
                        {"draft": record, "basis": _standing(loaded, old_ids)}, loaded)
            if names:
                return JSONResponse(status_code=409, content={"detail": "record_out_of_date", "fields": names})
        else:
            record = draft
    else:
        record = rec.derived(loaded.canonical, loaded.record_items, loaded.decisions)
    missing = rec.missing_fields(record)
    if missing:
        return JSONResponse(status_code=422, content={"detail": "record_incomplete", "missing": missing})
    place = await run_in_threadpool(_guard_writable, db, loaded, user)
    evidence_id = str(next((i.get("evidence_id") for i in loaded.items if i.get("evidence_id")), None)
                      or loaded.document.get("evidence_id") or "")
    saved = await run_in_threadpool(
        _write, loaded.document, request, user,
        lambda stored: _entries_outside_summary(place, loaded, record, user, visible(stored, user)), evidence_id)
    written = [str(d["review_decision_id"]) for d in saved if d.get("decision") != "retracted"]
    removed = [str(d["retracts_review_decision_id"]) for d in saved if d.get("decision") == "retracted"]
    try:
        after = await run_in_threadpool(_reload, loaded, user)
        actor = request_service.actor_of(user)
        state = {"draft": record, "basis": _standing(after, set(written)), "accepted": {
            "by": actor.name, "user_id": actor.user_id, "at": request_service.stamp(datetime.now(UTC)),
            "decision_ids": written, "removed_ids": removed}}
        await _save(db, engagement, user, document_id, payload, state, loaded)
        await _audit(db, request, user, ACCEPTED_EVENT, engagement, document_id)
    except BaseException:
        # the decisions are written and the record could not be signed off: take them back, so no value counts that the
        # record does not show as accepted
        await run_in_threadpool(_take_back, loaded, written, removed, request, user)
        raise
    return _shown(state, after)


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
    loaded, payload, state = await _load_with(db, engagement, document_id, user, lock=True)
    ids = _ids_of(state)
    if not isinstance(state.get("accepted"), dict):
        raise _refuse(409, "not_accepted")
    await run_in_threadpool(_guard_writable, db, loaded, user)
    changed = _changed_since(state, loaded, set(ids))  # decided one by one since: the record takes those values
    await run_in_threadpool(_take_back, loaded, ids, _removed_of(state), request, user)
    loaded = await run_in_threadpool(_reload, loaded, user)
    draft = state.get("draft")
    if isinstance(draft, dict) and changed:
        draft = rec.overlay(loaded.canonical, draft, loaded.record_items, loaded.decisions, changed)[0]
    state = {"draft": draft, "basis": _standing(loaded)} if isinstance(draft, dict) else {}
    await _save(db, engagement, user, document_id, payload, state, loaded)
    await _audit(db, request, user, UNDONE_EVENT, engagement, document_id)
    return _shown(state, loaded)
