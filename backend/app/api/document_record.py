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
from backend.app.services import document_record as rec
from backend.app.services import calculation_lines as cl
from backend.app.services import engagement_service, request_service, workpaper_item_service
from backend.app.services.audit_log import write_audit_event
from backend.app.services.engagement_recalculation_service import parse_inputs, setup_facilities
from backend.app.services.review_bulk_service import candidate_of, is_acceptable_candidate
from backend.app.services.reviewed_evidence import (
    REVIEWED,
    added_candidates,
    group_reviewed_records,
    items_with_added,
    resolve_decisions,
    resolve_fuel_name,
    retracted_ids,
    reviews_for_latest_type,
    without_retracted,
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
                 all_items: list[dict[str, Any]], decisions: list[dict[str, Any]]) -> None:
        self.document, self.results, self.latest, self.items, self.decisions = document, results, results[-1], items, decisions
        self.canonical = str(self.latest.get("canonical_type_id") or "")
        self.index = rec.record_index_of(items)
        self.all_items = all_items  # the read's and the reviewers', every record
        self.record_items = [i for i in all_items if self.holds(i)]  # those of the record the document's values go on
        self.separate = False  # its records are on several facilities or lines: each keeps its own values
        self.outdated = False  # its records were folded into one total and are now on several lines: to be redone
        self.level2: str | None = None  # the name of the Level 2 the document sits in (Scope 1), and its key
        self.level2_key: tuple[str, str] | None = None

    def holds(self, item: dict[str, Any]) -> bool:
        return item.get("record_index") == self.index or (self.index is None and item.get("record_index") is None)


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
    decisions = reviews_for_latest_type(results, visible(reviews_api.current_service().list_by_document(document_id), user))
    return Loaded(document, results, items, items_with_added(items, decisions), decisions)


def _fuel_name(loaded: Loaded, value: Any, unit: Any = None) -> str | None:
    """The EPA fuel a read or typed fuel value names, None when it names none."""

    if value is None or not str(value).strip():
        return None
    kind = "stationary" if loaded.canonical == rec.STATIONARY else "mobile"
    return resolve_fuel_name(tree_api._service().reference, kind, str(value).strip(),
                             str(unit) if unit else None, {})[0]


def _level2(engagement: dict[str, Any], loaded: Loaded, payload: dict[str, Any]) -> tuple[str, str, str] | None:
    """(category, level 2 key, name) of the Level 2 folder the document sits in, as the Evidence tree files it (the
    reviewer's moves included); with no folder there, that of the fuel its records hold. None when there is none, or
    more than one."""

    service = tree_api._service()
    settings = engagement.get("settings") or {}
    records = group_reviewed_records(loaded.document, loaded.canonical, loaded.latest.get("items") or [],
                                     loaded.decisions)
    if loaded.separate:  # the record is the first one's own: so is its Level 2
        records = [r for r in records if r.record_index == loaded.index]
    inputs = parse_inputs(settings)
    placed = [cl.place_record(r, ref=service.reference, facilities=setup_facilities(settings),
                              decisions={r.document_id: payload}, vehicle_groups=inputs.vehicle_groups,
                              fuel_choices=inputs.fuel_choices, company=engagement.get("client_name")) for r in records]
    names = {(p.category, p.level2): p.level2_label for p in placed if p.category and p.level2 and p.level2_label}
    targets = service.document_targets(engagement, loaded.document, loaded.results, loaded.decisions, payload)
    filed = {(parts[1], parts[2]) for t in targets if len(parts := t.split(":")) == 4}
    if loaded.separate:
        filed = set()
    found = filed or set(names)
    if not filed and not found:  # the read's fuel, not yet accepted: the name its folder will have
        fuel = _fuel_name(loaded, rec.standing_fuel(loaded.canonical, loaded.all_items, loaded.decisions))
        if fuel is None:
            return None
        category = rec.TYPES[loaded.canonical]["category"]
        found, names = {(category, cl.slug(fuel))}, {(category, cl.slug(fuel)): cl.fuel_folder_name(fuel)}
    if len(found) != 1:
        return None
    category, key = next(iter(found))
    renamed = cl.stored_level2_names(settings).get(cl.level2_id(category, key))
    if renamed is not None:
        return category, key, str(renamed["label"])
    own = next((line.level2_label for line in cl.user_lines(settings)
                if (line.category, line.level2) == (category, key)), None)
    name = names.get((category, key)) or own
    if name is None:
        epa = _epa_name(loaded, key)
        name = cl.fuel_folder_name(epa) if epa else None
    return (category, key, name) if name else None


def _epa_name(loaded: Loaded, key: str) -> str | None:
    ref = tree_api._service().reference
    fuels = ref.stationary_fuel_types() if loaded.canonical == rec.STATIONARY \
        else [row["fuel_type"] for row in ref.data["mobile_co2"]]
    return next((f for f in fuels if cl.slug(f) == key), None)


def _several_places(engagement: dict[str, Any], loaded: Loaded) -> bool:
    """Whether the document's records are on two or more facilities or fuels, so on several calculation lines. Then
    each line shows only its own values (sheet, Supporting Documents I15): nothing is added up across them."""

    records = group_reviewed_records(loaded.document, loaded.canonical, loaded.items,
                                     [d for d in loaded.decisions if not d.get(rec.FOLDED)])  # as the read has them
    if len(records) < 2:
        return False
    settings = engagement.get("settings") or {}
    inputs = parse_inputs(settings)
    sites: set[Any] = set()
    fuels: set[tuple[str, str]] = set()
    for record in records:
        placed = cl.place_record(record, ref=tree_api._service().reference, facilities=setup_facilities(settings),
                                 decisions={}, vehicle_groups=inputs.vehicle_groups, fuel_choices=inputs.fuel_choices,
                                 company=engagement.get("client_name"))
        if placed.category and placed.level2:
            fuels.add((placed.category, placed.level2))
        if placed.facility is not None:
            sites.add(str(placed.facility.get("facilityId")))
            continue
        named = tuple(" ".join(str(record.for_placement(n) or "").casefold().split())
                      for n in ("facility_name", "service_address"))
        if any(named):  # a site Setup does not know is still not another site
            sites.add(named)
    return len(sites) > 1 or len(fuels) > 1


def _place_in_tree(engagement: dict[str, Any], loaded: Loaded, payload: dict[str, Any]) -> Loaded:
    if _several_places(engagement, loaded):
        if rec.is_folded(loaded.all_items, loaded.decisions):
            loaded.outdated = True
        else:
            loaded.separate, loaded.all_items = True, loaded.record_items
    if rec.TYPES[loaded.canonical]["level2"]:
        found = _level2(engagement, loaded, payload)
        if found is not None:
            loaded.level2_key, loaded.level2 = (found[0], found[1]), found[2]
    return loaded


def _fuel_value(loaded: Loaded, record: dict[str, Any]) -> Any:
    """What Accept saves on the read's fuel field. Electricity: the energy type as it stands (the calculation reads it).
    A Level 2 the reviewer left as filled in: the read's own value where it names that folder's fuel, else the folder's
    fuel. A value the reviewer typed: as typed."""

    standing = rec.standing_fuel(loaded.canonical, loaded.all_items, loaded.decisions)
    if not rec.TYPES[loaded.canonical]["level2"]:
        return standing
    typed = record["fuel"]
    if typed is None or loaded.level2_key is None or typed.casefold() != str(loaded.level2).casefold():
        return typed
    fuel = _fuel_name(loaded, standing, record["quantity"]["unit"])
    if fuel is not None and cl.slug(fuel) == loaded.level2_key[1]:
        return standing
    return _epa_name(loaded, loaded.level2_key[1]) or (typed if standing is None else standing)


def _state(payload: dict[str, Any] | None, canonical: str) -> dict[str, Any]:
    stored = (payload or {}).get(rec.KEY)
    if not isinstance(stored, dict):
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
    """Field name -> the ids of the decisions that stand on the document's candidates now (``exclude``: decisions to leave
    out, as if they were not made). What a draft was made against: a different answer later means the field was decided
    one by one since."""

    kept = [d for d in loaded.decisions if str(d.get("review_decision_id")) not in (exclude or set())]
    merged = items_with_added(loaded.items, kept)
    # not this record's: another line's own values, or those of the records folded into its total
    only_held = loaded.separate or rec.is_folded(merged, kept)
    out: dict[str, list[str]] = {}
    for item, resolved in zip(merged, resolve_decisions(merged, kept)):
        if only_held and not loaded.holds(item):
            continue
        if resolved.decision is not None and not resolved.decision.get(rec.FOLDED):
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
    """The sign-off, while it still holds: every decision Accept wrote still stands. A value decided one by one since, a
    decision taken back, or a total that now spans several facilities, un-accepts the record."""

    signed = state.get("accepted")
    if not isinstance(signed, dict) or signed.get("void") or loaded.outdated:
        return None
    live = {i for ids in _standing(loaded).values() for i in ids.split(",")}
    return signed if {str(i) for i in signed.get("decision_ids", [])} <= live else None


def _draft(state: dict[str, Any], loaded: Loaded) -> dict[str, Any] | None:
    """The saved draft. A Level 2 the reviewer left as filled in follows the document to the folder it sits in now. A
    draft saved before PRO-124 (no ``level2``) may hold the first record's figures where the record now holds the
    document's total: what it still holds as that record read it takes the total."""

    draft = state.get("draft")
    if not isinstance(draft, dict):
        return None
    if "level2" not in state and "accepted" not in state:
        first = rec.derived(loaded.canonical, loaded.record_items, loaded.decisions)
        whole = rec.derived(loaded.canonical, loaded.all_items, loaded.decisions)
        draft = {**draft, **{k: whole[k] for k in ("quantity", "quantity_second", "date_kind", "period_start",
                                                   "period_end", "date")
                             if first[k] != whole[k] and draft.get(k) == first[k]}}
    if not rec.TYPES[loaded.canonical]["level2"] or loaded.level2 is None:
        return draft
    filled = state["level2"] if "level2" in state \
        else rec.standing_fuel(loaded.canonical, loaded.all_items, loaded.decisions)  # saved before PRO-124
    if filled is not None and draft.get("fuel") == str(filled):
        return {**draft, "fuel": loaded.level2}
    return draft


def _current(state: dict[str, Any], loaded: Loaded) -> dict[str, Any]:
    """The record as the page should show it: the saved draft, with any field decided one by one since taken from the
    decisions."""

    draft = _draft(state, loaded)
    if draft is None:
        return rec.derived(loaded.canonical, loaded.all_items, loaded.decisions, loaded.level2)
    changed = _changed_since(state, loaded, set(_ids_of(state)))
    if not changed:
        return draft
    return rec.overlay(loaded.canonical, draft, loaded.all_items, loaded.decisions, changed, loaded.level2)[0]


def _shown(state: dict[str, Any], loaded: Loaded) -> dict[str, Any]:
    signed = _accepted(state, loaded)
    return {
        "document_id": str(loaded.document["document_id"]),
        "record": _current(state, loaded),
        "accepted": {"by": signed["by"], "at": signed["at"]} if signed else None,
        # Undo accept still has something to take back: an Accept that holds, or one that no longer holds (``accepted``
        # is null) whose decisions are still kept
        "can_undo_accept": isinstance(state.get("accepted"), dict),
        "fields": rec.fields_of(loaded.canonical),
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


def _redone(before: dict[str, Any], loaded: Loaded) -> tuple[dict[str, Any], list[str]]:
    """A record whose total no longer may stand, brought back to the first record's own figures (what the reviewer typed
    beside them is kept), and the names of the values that changed."""

    now = rec.derived(loaded.canonical, loaded.all_items, loaded.decisions, loaded.level2)
    record = {**before, **{k: now[k] for k in ("quantity", "quantity_second", "date_kind", "period_start", "period_end",
                                               "date", "period_location", "date_location")}}
    record["other_values"] = [o for o in before.get("other_values", []) if o["type"] != rec.DISTANCE] \
        + [o for o in now["other_values"] if o["type"] == rec.DISTANCE]
    record["reference"] = now["reference"] + [p for p in before.get("reference", [])
                                              if not str(p["id"]).startswith("ref-")]
    changed = [f"{k}.number" if k == "quantity" else k
               for k in ("quantity", "quantity_second", "period_start", "period_end", "date") if before.get(k) != record[k]]
    return record, changed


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
    fuel = _fuel_value(loaded, record)
    values = rec.decision_values(loaded.canonical, record, fuel)
    present = {name for name, _value, _unit, _place in values}
    entries += _removed_entries(loaded, present, merged, decisions, user)
    if not loaded.separate:
        entries += _folding_entries(loaded, merged, user)
    for field_name, value, unit, place in values:
        if not added._field_on_type(items, loaded.canonical, field_name):
            continue
        request = added.AddedValueRequest(field_name=field_name, record_index=index, value=value if value is not None else "",
                                          unit=unit)
        target = added._target(field_name, request, items, decisions, known, numbers, None)
        value_type = added._value_type(loaded.canonical, field_name)
        stored_value = added._checked_value(value, value_type, field_name)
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
                if same and not rec._blank(item.get("normalized_value")):
                    entries.append({**entry, "decision": "accepted"})
                else:
                    entries.append({**entry, "decision": "edited", "reviewed_value": stored_value, "reviewed_unit": unit or None})
            continue
        built = {"reviewed_location": place, "added_by_reviewer": True, "reviewer_entered": True,
                 "added_record": target.identity, "entered_group": uuid4().hex[:12]}
        candidate = target.candidate or added._new_candidate(
            document, latest, items, target, field_name, stored_value, unit, place, numbers.get(target.identity or "", None))
        entries.append({"candidate": candidate, "decision": "edited", "reviewer_id": user.email, "org_id": org_of(user),
                        "reviewed_value": stored_value, "reviewed_unit": unit or None, "extra": built})
    return entries


def _folding_entries(loaded: Loaded, merged: list[dict[str, Any]], user: CurrentUser) -> list[dict[str, Any]]:
    """Every other record of the document is folded into the one record: its quantity is set down as not to be used on
    its own (``rejected``, marked ``folded_into_total``), so its figures count once, in the record's total."""

    others: dict[Any, list[dict[str, Any]]] = {}
    for item in merged:
        if not loaded.holds(item):
            others.setdefault(item.get("record_index"), []).append(item)
    out: list[dict[str, Any]] = []
    document_id = str(loaded.document["document_id"])
    for index, items in others.items():
        quantities = [i for i in items if i.get("field_name") == "activity_quantity"]
        if index is None and not quantities:  # document-level fields, no record of their own
            continue
        for item in quantities or items[:1]:
            evidence_id = str(item.get("evidence_id") or loaded.document.get("evidence_id") or "")
            if not evidence_id or not is_acceptable_candidate(item, document_id, evidence_id):
                raise _refuse(409, "candidate_unusable")
            candidate = candidate_of(item)
            for key in ("record_index", "record_key"):
                if item.get(key) is not None:
                    candidate[key] = item[key]
            out.append({"candidate": candidate, "decision": "rejected", "reviewer_id": user.email, "org_id": org_of(user),
                        "extra": {rec.FOLDED: True}})
    return out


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
           for d in without_retracted(decisions)
           if str(d.get("review_decision_id")) in set(ids) or d.get(rec.FOLDED)]
    out = [e for e in out if e["extra"]["retracts_review_decision_id"] not in gone]
    for d in decisions:
        if d.get("decision") == "retracted" and str(d.get("retracts_review_decision_id")) in set(removed) \
                and str(d.get("review_decision_id")) not in gone:
            out.append({"candidate": d["candidate_snapshot"], "decision": "retracted", "reviewer_id": user.email,
                        "org_id": org_of(user), "extra": {"retracts_review_decision_id": str(d["review_decision_id"])}})
    return out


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

    if not ids and not removed and not rec.is_folded(loaded.all_items, loaded.decisions):
        return
    evidence_id = str(loaded.document.get("evidence_id") or "")
    _write(loaded.document, request, user,
           lambda stored: _take_back_entries(ids, removed, visible(stored, user), user), evidence_id)


def _reload(loaded: Loaded, engagement: dict[str, Any], payload: dict[str, Any], user: CurrentUser) -> Loaded:
    again = _load(str(loaded.document["engagement_id"]), str(loaded.document["document_id"]), user)
    return _place_in_tree(engagement, again, payload)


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
    payload = await _stored(db, engagement, document_id, lock=False)
    loaded = await run_in_threadpool(_place_in_tree, engagement, loaded, payload)
    return _shown(_state(payload, loaded.canonical), loaded)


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
        payload = await _stored(db, engagement, document_id, lock=True)
        loaded = await run_in_threadpool(_place_in_tree, engagement, loaded, payload)
        state = _state(payload, loaded.canonical)
        held = state.get("draft")
        kept = {str(o.get("type")) for o in (held.get("other_values") or [] if isinstance(held, dict) else [])
                if isinstance(o, dict)}
        record = rec.checked(body.model_dump(), loaded.canonical, kept)
    except rec.RecordInvalid as exc:
        raise _refuse(422, str(exc)) from None
    if record == _current(state, loaded):  # nothing changed: nothing is un-accepted, taken back or written
        return _shown(state, loaded)
    await run_in_threadpool(added._guard_writable, db, loaded.document, user)  # a locked document: its code, before any file is read
    record = await run_in_threadpool(_with_checked_places, record, _current(state, loaded), loaded.document, document_id, user)
    if record == _current(state, loaded):
        return _shown(state, loaded)
    ids = _ids_of(state)
    if ids:  # editing an accepted record un-accepts it: its decisions are taken back first
        await run_in_threadpool(_take_back, loaded, ids, _removed_of(state), request, user)
        loaded = await run_in_threadpool(_reload, loaded, engagement, payload, user)
    state = {"draft": record, "basis": _standing(loaded), "level2": loaded.level2}
    await _save(db, engagement, user, document_id, payload, state)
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
    loaded = await run_in_threadpool(_load, engagement_id, document_id, user)
    payload = await _stored(db, engagement, document_id, lock=True)
    loaded = await run_in_threadpool(_place_in_tree, engagement, loaded, payload)
    state = _state(payload, loaded.canonical)
    if _accepted(state, loaded) is not None:  # a second click changes nothing and is not logged twice
        return _shown(state, loaded)
    old_ids = set(_ids_of(state))
    draft = _draft(state, loaded)
    if loaded.outdated:  # the fold is taken back and the record redone: the reviewer checks it and accepts again
        await run_in_threadpool(added._guard_writable, db, loaded.document, user)
        await run_in_threadpool(_take_back, loaded, list(old_ids), _removed_of(state), request, user)
        loaded = await run_in_threadpool(_reload, loaded, engagement, payload, user)
        record, names = _redone(draft or rec.derived(loaded.canonical, loaded.all_items, loaded.decisions,
                                                     loaded.level2), loaded)
        await _save(db, engagement, user, document_id, payload,
                    {"draft": record, "basis": _standing(loaded), "level2": loaded.level2})
        await _audit(db, request, user, UNDONE_EVENT, engagement, document_id)
        return JSONResponse(status_code=409, content={"detail": "record_out_of_date",
                                                      "fields": names or ["quantity.number"]})
    if draft is not None:
        changed = _changed_since(state, loaded, old_ids)
        if changed:  # decided one by one since the draft: refuse, and keep the draft with those values taken from the decisions
            record, names = rec.overlay(loaded.canonical, draft, loaded.all_items, loaded.decisions, changed, loaded.level2)
            await _save(db, engagement, user, document_id, payload, {
                "draft": record, "basis": _standing(loaded, old_ids), "level2": loaded.level2,
                # the earlier Accept no longer holds, but its decisions are kept so that Undo accept takes them back
                **({"accepted": {**state["accepted"], "void": True}} if old_ids else {})})
            if names:
                return JSONResponse(status_code=409, content={"detail": "record_out_of_date", "fields": names})
        else:
            record = draft
    else:
        record = rec.derived(loaded.canonical, loaded.all_items, loaded.decisions, loaded.level2)
    missing = rec.missing_fields(record, loaded.canonical)
    if missing:
        return JSONResponse(status_code=422, content={"detail": "record_incomplete", "missing": missing})
    await run_in_threadpool(added._guard_writable, db, loaded.document, user)
    if isinstance(state.get("accepted"), dict):
        # an earlier Accept that no longer holds: what it wrote is taken back first (its decisions retracted, the values
        # it removed given back, its folds undone), so this Accept's decisions are the only ones standing and Undo accept,
        # which takes back this Accept's ids, leaves every value counted once
        await run_in_threadpool(_take_back, loaded, list(old_ids), _removed_of(state), request, user)
        loaded = await run_in_threadpool(_reload, loaded, engagement, payload, user)
    evidence_id = str(next((i.get("evidence_id") for i in loaded.items if i.get("evidence_id")), None)
                      or loaded.document.get("evidence_id") or "")
    saved = await run_in_threadpool(
        _write, loaded.document, request, user,
        lambda stored: _acceptance_entries(loaded, record, user, visible(stored, user)), evidence_id)
    written = [str(d["review_decision_id"]) for d in saved if d.get("decision") != "retracted" and not d.get(rec.FOLDED)]
    removed = [str(d["retracts_review_decision_id"]) for d in saved if d.get("decision") == "retracted"]
    try:
        after = await run_in_threadpool(_reload, loaded, engagement, payload, user)
        actor = request_service.actor_of(user)
        state = {"draft": record, "basis": _standing(after, set(written)), "level2": after.level2, "accepted": {
            "by": actor.name, "user_id": actor.user_id, "at": request_service.stamp(datetime.now(UTC)),
            "decision_ids": written, "removed_ids": removed}}
        await _save(db, engagement, user, document_id, payload, state)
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
    loaded = await run_in_threadpool(_load, engagement_id, document_id, user)
    payload = await _stored(db, engagement, document_id, lock=True)
    loaded = await run_in_threadpool(_place_in_tree, engagement, loaded, payload)
    state = _state(payload, loaded.canonical)
    ids = _ids_of(state)
    if not isinstance(state.get("accepted"), dict):
        raise _refuse(409, "not_accepted")
    await run_in_threadpool(added._guard_writable, db, loaded.document, user)
    changed = _changed_since(state, loaded, set(ids))  # decided one by one since: the record takes those values
    draft = _draft({k: v for k, v in state.items() if k != "accepted"}, loaded)
    if draft is not None and changed:  # read before the take-back, while the one record still holds the total
        draft = rec.overlay(loaded.canonical, draft, loaded.all_items, loaded.decisions, changed, loaded.level2)[0]
    await run_in_threadpool(_take_back, loaded, ids, _removed_of(state), request, user)
    loaded = await run_in_threadpool(_reload, loaded, engagement, payload, user)
    state = {"draft": draft, "basis": _standing(loaded), "level2": loaded.level2} if draft is not None else {}
    await _save(db, engagement, user, document_id, payload, state)
    await _audit(db, request, user, UNDONE_EVENT, engagement, document_id)
    return _shown(state, loaded)
