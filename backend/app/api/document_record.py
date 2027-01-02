"""PRO-101: one record per document, with one Accept (the Record and Reference information boxes of document review).

* GET  /v1/engagements/{id}/documents/{document_id}/record               the record, and who accepted it and when
* PUT  /v1/engagements/{id}/documents/{document_id}/record               save the record as the reviewer has it in the boxes
* POST /v1/engagements/{id}/documents/{document_id}/record/accept        one Accept for the record and its Reference information
* POST /v1/engagements/{id}/documents/{document_id}/record/undo-accept    take the Accept back
* POST /v1/engagements/{id}/documents/{document_id}/record/undo-value-accepts
                                                                          the same for ``accepted_by_values``

The record is built on the document's read and review decisions (``services/document_record.py``). The PUT keeps the
whole record as sent (the page's Undo and Redo send the earlier or later state); a PUT of an accepted record un-accepts
it. Accept refuses (422 ``record_incomplete`` with ``missing``) while a required field is empty, and (409
``record_out_of_date``) while the saved record or the earlier Accept rests on values the document no longer has.

PRO-124: Accept is one write. For a document with one read record (or records on several facilities or fuels, where the
record is the first one's) it writes the review decisions a field-by-field accept writes; for several records it writes the
document's total as decisions on candidates of its own, and touches no read record (``services/document_total.py`` decides
which records count). Either way every decision carries the Accept's id, the first one its sign-off, and the audit events
are in the same transaction: the record is accepted exactly while those decisions stand, and nothing else has to be saved.
Undo accept, a PUT and a later Accept find the decisions by that id. The saved draft only ever holds what the reviewer
typed.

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

import hashlib
import json
from collections import Counter
from collections.abc import Callable
from copy import copy
from dataclasses import replace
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
from backend.app.domain import fuel_units
from backend.app.repositories.s1_postgres import is_lock_timeout
from backend.app.services import calculation_lines as cl
from backend.app.services import document_record as rec
from backend.app.services import document_total as dt
from backend.app.services import engagement_service, kept_totals, printed_total, request_service, workpaper_item_service
from backend.app.services.document_processing_service import find_stored_file
from backend.app.services.bill_alternate import ALTERNATE_FIELD, BASIS_FIELD
from backend.app.services.engagement_setup import initials_of_signer, team_initials_for
from backend.app.services.review_bulk_service import candidate_of, is_acceptable_candidate
from backend.app.services.reviewed_evidence import (
    ADDED_ROW,
    LEFT_OUT,
    REVIEWED,
    added_candidates,
    group_reviewed_records,
    items_with_added,
    resolve_decisions,
    resolve_fuel_name,
    retracted_ids,
    reviews_for_latest_type,
    READ_AT,
    when,
)

register_coded_errors(__name__)
router = APIRouter(prefix="/v1", tags=["documents"])

ACCEPTED_EVENT = "document_record_accepted"
UNDONE_EVENT = "document_record_accept_undone"
COUNTED_EVENT = "review_values_counted_in_total"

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
    # The ``version`` of the answer the record was edited from. Sent, the save is refused (409 ``record_out_of_date``) when
    # the document's values changed since, so a figure the reviewer never saw is not saved over.
    version: StrictStr | None = Field(default=None, max_length=64)
    # The answer's ``second_in_main``: which quantity each box holds. A save that no longer matches is refused (409
    # ``record_out_of_date``), so a number never lands on the other quantity. Absent: the order the read has them in.
    second_in_main: bool = False


class AcceptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: StrictStr | None = Field(default=None, max_length=64)  # as in ``RecordIn``: the answer the reviewer saw


def _refuse(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail=code)


class Loaded:
    def __init__(self, document: dict[str, Any], results: list[dict[str, Any]], items: list[dict[str, Any]],
                 decisions: list[dict[str, Any]], reference: frozenset[Any] = frozenset()) -> None:
        # ``items``: the read's, without the records only its second reading found that nobody has accepted (PRO-137)
        self.every_record = {i.get("record_index") for i in items}
        canonical = str(results[-1].get("canonical_type_id") or "")
        items = rec.without_held(dt.with_released(canonical, items, decisions), decisions)
        self.document, self.results, self.latest, self.items, self.decisions = document, results, results[-1], items, decisions
        self.canonical = str(self.latest.get("canonical_type_id") or "")
        self.reference = reference  # the records (``record_index``) that sit in Block 1 of a document split between places
        self.index = _first_outside(items, reference)
        self.all_items = items_with_added(items, decisions)  # the read's and the reviewers', every record
        self.record_items = [i for i in self.all_items if self.holds(i)]  # those of the document's first record
        self.shape = dt.ONE
        self.counted = dt.Counted([])
        self.accepts: list[dt.Accept] = []  # the Accepts with decisions not taken back, whether they hold or not
        self.level2: str | None = None  # the name of the Level 2 the document sits in (Scope 1), and its key
        self.level2_key: tuple[str, str] | None = None
        # E7, a bill with two quantities: the answer's main box holds the read's second one (``second_in_main``), and
        # for that the record as it is kept is shown ``rec.turned_over`` (``turned``; a total is kept counting first)
        self.turned = self.second_in_main = False
        self.other_turned_down = False  # a person rejected the quantity that changed places: it has no box
        self.totals: dict[str, dict[str, Any]] = {}  # PRO-161: the printed totals of a document read before they were kept
        # what the boxes are worked out from (``_orient``), set with the filing
        self.engagement: dict[str, Any] = {}
        self.payload: dict[str, Any] = {}
        self.user: CurrentUser

    def as_shown(self, record: dict[str, Any]) -> dict[str, Any]:
        """A record as it is kept, as the answer shows it; and back (the turn is its own inverse)."""

        if not self.turned:
            return record
        shown = rec.turned_over(record)
        other = shown["quantity_second"]
        if self.other_turned_down and other is not None and other["number"] is None:
            return {**shown, "quantity_second": None}
        return shown

    def holds(self, item: dict[str, Any]) -> bool:
        return item.get("record_index") == self.index or (self.index is None and item.get("record_index") is None)

    @property
    def shown_items(self) -> list[dict[str, Any]]:
        """The items the record is built from: with records on several calculation lines, the first record's alone (sheet,
        Supporting Documents I15: each line shows only its own values)."""

        return self.record_items if self.shape == dt.SEPARATE else self.all_items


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
    """The refusals of a value added by hand, for the record shown: the document wholly in Block 1, or this record (of a
    total, any record it adds up)."""

    place = added._guard_writable(db, loaded.document, user, per_record=True)
    held = {loaded.index} if loaded.shape != dt.TOTAL else {
        r.record_index for r in loaded.counted.records if r.holds_total or not rec.is_turned_down(r)}
    if place is not None and held & {r.record_index for r in place.reference}:
        raise _refuse(409, "reference_document")
    return place


def _load(engagement_id: str, document_id: str, user: CurrentUser, reference: frozenset[Any] = frozenset(), *,
          may_read_file: bool = True) -> Loaded:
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
    loaded = Loaded(document, results, items, decisions, reference)
    loaded.totals = kept_totals.notes_of(document, latest, (lambda: find_stored_file(
        documents_api.current_upload_service().storage_service, document, str(document.get("org_id"))))
        if may_read_file else None)
    return loaded


def _fuel_name(loaded: Loaded, value: Any, unit: Any = None) -> str | None:
    """The EPA fuel a read or typed fuel value names, None when it names none."""

    if value is None or not str(value).strip():
        return None
    kind = "stationary" if loaded.canonical == rec.STATIONARY else "mobile"
    return resolve_fuel_name(tree_api._service().reference, kind, str(value).strip(),
                             fuel_units.unit_named(str(unit)) if unit else None, {})[0]


def _level2(engagement: dict[str, Any], loaded: Loaded, payload: dict[str, Any]) -> tuple[str, str, str] | None:
    """(category, level 2 key, name) of the Level 2 folder the document sits in, as the Evidence tree files it (the
    reviewer's moves included); with no folder there, that of the fuel its records hold. None when there is none, or
    more than one."""

    service = tree_api._service()
    settings = engagement.get("settings") or {}
    records = loaded.counted.records
    if loaded.shape == dt.SEPARATE:  # the record is the first one's own: so is its Level 2
        records = [r for r in records if r.record_index == loaded.index]
    placing = _placing(engagement, loaded, payload)
    placed = [placing.place(r) for r in records]
    names = {(p.category, p.level2): p.level2_label for p in placed if p.category and p.level2 and p.level2_label}
    targets = service.document_targets(engagement, loaded.document, loaded.results, loaded.decisions, payload)
    filed = {(parts[1], parts[2]) for t in targets if len(parts := t.split(":")) == 4}
    if loaded.shape == dt.SEPARATE:
        filed = set()
    found = filed or set(names)
    if not filed and not found:  # the read's fuel, not yet accepted: the name its folder will have
        fuel = _fuel_name(loaded, rec.standing_fuel(loaded.canonical, loaded.shown_items, loaded.decisions))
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


def _placing(engagement: dict[str, Any], loaded: Loaded, payload: dict[str, Any]) -> dt.Placing:
    return dt.Placing.of(engagement, {str(loaded.document["document_id"]): payload}, lambda: tree_api._service().reference)


def _place_in_tree(engagement: dict[str, Any], loaded: Loaded, payload: dict[str, Any]) -> Loaded:
    placing, state = _placing(engagement, loaded, payload), payload.get(rec.KEY)
    state = state if isinstance(state, dict) else None
    loaded.shape = dt.shape(loaded.document, loaded.canonical, loaded.items, loaded.decisions, placing)
    loaded.counted = dt.counted(loaded.document, loaded.canonical, loaded.items, loaded.decisions, placing, state=state)
    if loaded.reference and loaded.shape != dt.TOTAL:  # the record shown can be another than the document's first
        loaded.counted.accept = next((a for a in loaded.counted.accepts if a.record_index == loaded.index), None)
    loaded.accepts = dt.accepts_of(loaded.decisions, state, loaded.canonical)
    loaded.engagement, loaded.payload = engagement, payload
    if rec.TYPES[loaded.canonical]["level2"]:
        found = _level2(engagement, loaded, payload)
        if found is not None:
            loaded.level2_key, loaded.level2 = (found[0], found[1]), found[2]
    return loaded


def _orient(state: dict[str, Any], loaded: Loaded, *, keep: bool = True) -> None:
    """Which quantity of a bill with two is in the main box (``Loaded.turned``, ``Loaded.second_in_main``): the one the
    recalculation will count once this record is accepted, so what the main box shows is what counts after Accept. The
    decisions Accept would write are laid over the document's and counted as any are: a person's choice, else the
    reader's default and the line's company unit (``ReviewedRecord``).

    ``keep``: while the saved record has a quantity the reviewer is half way through typing (nothing to compare), the
    two stay in the boxes they were typed in (``ORDER``)."""

    loaded.turned = loaded.second_in_main = loaded.other_turned_down = False
    decisions, kept = loaded.decisions, None
    if loaded.counted.accept is None:
        record = _current(state, loaded)[0]
        if keep and ORDER in state and isinstance(state.get("draft"), dict) and _half_typed(loaded, record):
            kept = bool(state[ORDER])
        if record["quantity_second"] is None and not _reads_two(loaded):
            return
        try:
            decisions = _as_if_accepted(loaded, record)
        except (HTTPException, ValueError):  # it cannot be accepted as it is: the boxes are as the document stands
            pass
    elif not _reads_two(loaded):
        return
    counted = tree_api._service().counted_on_their_lines(loaded.engagement, loaded.document, loaded.results, decisions,
                                                         loaded.payload)
    total = next((r for r in counted if r.holds_total), None) if loaded.shape == dt.TOTAL else None
    if len(rec.records_of(loaded.shown_items)[0]) <= 1:  # one record's own values, kept as the read has them
        mine = total or next((r for r in counted if r.record_index == loaded.index), None)
        if mine is None or not (mine.swapped if kept is None else kept):
            return
        loaded.turned = loaded.second_in_main = True
        first = mine.fields["alternate_quantity" if mine.swapped else "activity_quantity"]  # the read's first one
        loaded.other_turned_down = all(f.status == "rejected" for f in (first, *first.siblings))
        return
    # several: already added up with the counting quantity first (``rec.derived``); a company unit can turn the total
    by_choice = rec.counting_quantities(loaded.canonical, loaded.shown_items, loaded.decisions)[0]
    if kept is not None:
        loaded.turned, loaded.second_in_main = kept != bool(by_choice), kept
        return
    if total is not None:
        loaded.turned = total.swapped
    else:
        parts = [r for r in counted if r.has_alternate and not rec.is_turned_down(r)]
        loaded.turned = bool(parts) and all(r.swapped != (r.record_index in by_choice) for r in parts)
    loaded.second_in_main = loaded.turned != bool(by_choice)


def _half_typed(loaded: Loaded, record: dict[str, Any]) -> bool:
    """Whether a quantity of the saved record has no number or no unit that is known, where the document's own has both
    (or the reviewer added it)."""

    def comparable(pair: dict[str, Any]) -> bool:
        return pair["number"] is not None and fuel_units.unit_named(pair["unit"]) is not None

    read = rec.derived(loaded.canonical, loaded.shown_items, loaded.decisions, loaded.level2)
    return any(record[name] is not None and not comparable(record[name])
               and (read[name] is None or comparable(read[name])) for name in ("quantity", "quantity_second"))


def _reads_two(loaded: Loaded) -> bool:
    return any(i.get("field_name") == rec.ALTERNATE_FIELD for i in loaded.shown_items)


def _as_if_accepted(loaded: Loaded, record: dict[str, Any]) -> list[dict[str, Any]]:
    """The document's decisions as Accept of ``record`` would leave them. Nothing is saved."""

    kept = dt.without_accepts(loaded.decisions, _replaced(loaded, loaded.accepts))
    entries = _accept_entries(loaded, record, loaded.user, "planned", kept)
    planned = reviews_api.current_service().preview_decisions(entries)
    return [*kept, *planned]


def _accept_entries(loaded: Loaded, record: dict[str, Any], user: CurrentUser, accept_id: str,
                    decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The decisions Accept of ``record`` writes on ``decisions`` (those left once the Accept it replaces is taken back),
    each with the Accept's id, the first with its sign-off."""

    total = loaded.shape == dt.TOTAL
    actor = request_service.actor_of(user)
    signed: dict[str, Any] = {"by": actor.name, "user_id": actor.user_id, "at": request_service.stamp(datetime.now(UTC)),
                              "initials": team_initials_for(loaded.engagement.get("settings"), actor.login, actor.name),
                              "record": record, "level2": loaded.level2}
    if total:
        signed["built_from"] = dt.built_from(loaded.canonical, loaded.items, loaded.decisions)
        signed["basis_decided"] = any(r.basis_decided for r in loaded.counted.records)
    entries = _total_entries(loaded, record, user, accept_id) if total else _own_entries(loaded, record, user, decisions)
    for entry in entries:
        entry["extra"] = {**entry.get("extra", {}), "accept_id": accept_id}
    first = next((e for e in entries if e["decision"] != "retracted"), None)
    if first is not None:
        first["extra"]["accept"] = signed
        if left_out := {} if total else _left_out(loaded, record):
            first["extra"][LEFT_OUT] = left_out
    return entries


def _fuel_value(loaded: Loaded, record: dict[str, Any]) -> Any:
    """What Accept saves on the read's fuel field. Electricity: the energy type as it stands (the calculation reads it).
    A Level 2 the reviewer left as filled in: the read's own value where it names that folder's fuel, else the folder's
    fuel. A value the reviewer typed: as typed."""

    standing = rec.standing_fuel(loaded.canonical, loaded.shown_items, loaded.decisions)
    if not rec.TYPES[loaded.canonical]["level2"]:
        return standing
    typed = record["fuel"]
    if typed is None or loaded.level2_key is None or typed.casefold() != str(loaded.level2).casefold():
        return typed
    fuel = _fuel_name(loaded, standing, record["quantity"]["unit"])
    if fuel is not None and cl.slug(fuel) == loaded.level2_key[1]:
        return standing
    return _epa_name(loaded, loaded.level2_key[1]) or (typed if standing is None else standing)


RECORD_INDEX = "record_index"
ORDER = "second_in_main"  # in the saved record: which quantity the page had in its main box
ONE_DATE = "one_date"  # in the saved record: the read it was made on printed one date for the period (PRO-176)


def _state(payload: dict[str, Any] | None, loaded: Loaded) -> dict[str, Any]:
    """What is saved for the record shown. A draft made on another record (the one before it was moved to Block 1, or
    after) is not this record's: it is left out, so no figure of one record is ever accepted on another."""

    canonical = loaded.canonical
    stored = (payload or {}).get(rec.KEY)
    if not isinstance(stored, dict):
        return {}
    # a total is of several: ``_same_records`` compares those
    if loaded.shape != dt.TOTAL and stored.get(RECORD_INDEX, rec.record_index_of(loaded.items)) != loaded.index:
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


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()[:16]


def _tokens(loaded: Loaded, *, values: bool = True) -> dict[str, str]:
    """Field name -> what the record's field rests on now: the value of each item it is built from and the decision that
    stands on it. A draft keeps the ones it was made against (``basis``): another answer later means the read or a
    decision changed the field since. The decisions of the Accept of a record's own values are left out (they are the
    draft itself, written). ``values`` False: the decisions alone, as a draft saved before PRO-124 keeps them."""

    kept = loaded.decisions
    if loaded.shape != dt.TOTAL:
        own = [a for a in loaded.accepts if not a.total]
        kept = dt.without_accepts(kept, own)
        if any(a.legacy for a in own) and not values:  # its basis was saved with the values it removed already gone
            gone = {i for a in own for i in (str(d["review_decision_id"]) for d in a.values)}
            kept = [d for d in loaded.decisions if str(d.get("review_decision_id")) not in gone]
    merged = items_with_added(loaded.items, kept)
    pairs = [(i, r) for i, r in zip(merged, resolve_decisions(merged, kept))
             if loaded.shape != dt.SEPARATE or loaded.holds(i)]
    # a quantity read with its own unit is changed by a re-read through that unit, not the unit field's
    own_unit = any(i.get("field_name") == "activity_quantity" and not rec._blank(i.get("unit")) for i, _ in pairs)
    turned_down: set[Any] = set()  # the records whose quantity was rejected: they give a total no other figure or date
    if loaded.shape == dt.TOTAL:
        turned_down = rec.counting_quantities(loaded.canonical, merged, kept)[1]
    out: dict[str, list[str]] = {}
    for item, resolved in pairs:
        decision = resolved.decision
        if item.get("record_index") in turned_down and item.get("field_name") in rec.usage_fields(loaded.canonical):
            continue
        if decision is None and own_unit and item.get("field_name") == "activity_unit":
            continue
        token = "" if decision is None else str(decision.get("review_decision_id"))
        if values:
            value, unit = (item.get("normalized_value"), item.get("unit")) if decision is None \
                else (decision.get("reviewed_value"), decision.get("reviewed_unit"))
            token = "|".join((token, *("" if v is None else str(v) for v in (value, unit))))
        if token:
            out.setdefault(str(item.get("field_name")), []).append(token)
    return {k: _digest(sorted(v)) if values else ",".join(sorted(v)) for k, v in out.items()}


def _version(state: dict[str, Any], loaded: Loaded, *, with_accept: bool = True) -> str:
    """Changes whenever the values the record is built from, the saved record or the Accept that stands do.
    ``with_accept`` False: what it was before that Accept."""

    turned = [True] if loaded.turned else []  # the boxes changed places: an answer from before is out of date
    # by its keys in order: the database hands a saved record back with them in its own
    draft = [["draft", json.dumps(state["draft"], sort_keys=True)]] if isinstance(state.get("draft"), dict) else []
    signed = loaded.counted.accept if with_accept else None
    accept = [["accepted", *sorted(signed.ids)]] if signed is not None else []
    return _digest([loaded.shape, _records(loaded), sorted(_tokens(loaded).items()), *turned, *draft, *accept])


def _new_draft(loaded: Loaded, record: dict[str, Any]) -> dict[str, Any]:
    """What the document's saved decision keeps for its record: the record as the reviewer has it, and what it rests on."""

    return {"draft": record, "basis": _tokens(loaded), "shape": loaded.shape, "records": _records(loaded),
            "level2": loaded.level2, ORDER: loaded.second_in_main, **({ONE_DATE: True} if _one_date(loaded) else {}),
            # not the document's first record: which one it is about
            **({} if loaded.shape == dt.TOTAL or loaded.index == rec.record_index_of(loaded.items) else {RECORD_INDEX: loaded.index})}


def _records(loaded: Loaded) -> str:
    """Which of the read's records the document's record is built from (a digest: a fuel log has thousands)."""

    groups = rec.records_of(loaded.shown_items)[0]
    return _digest(sorted(dt.record_name(g) for g in (groups if loaded.shape == dt.TOTAL else groups[:1])))


def _same_records(state: dict[str, Any], loaded: Loaded) -> bool:
    """Whether a saved draft is of the records the document's record is built from now: the same total, or the same first
    record. A document's only record is the same whatever its key (a re-read that corrects its dates changes the key)."""

    before = str(state.get("shape") or dt.ONE)  # a draft saved before PRO-124 is of the first record
    if (before == dt.TOTAL) != (loaded.shape == dt.TOTAL):
        return False
    return before == loaded.shape == dt.ONE or "records" not in state or state["records"] == _records(loaded)


def _following(loaded: Loaded, record: dict[str, Any], filled: Any) -> dict[str, Any]:
    """The record with a Level 2 the reviewer left as filled in (``filled``) following the document to the folder it sits
    in now."""

    if loaded.level2 is not None and filled is not None and record.get("fuel") == str(filled):
        return {**record, "fuel": loaded.level2}
    return record


def _current(state: dict[str, Any], loaded: Loaded) -> tuple[dict[str, Any], list[str]]:
    """(the record with the document's values as they are now, the names of the values that are not what the saved draft,
    or with none the Accept that no longer holds, has). With names the record is out of date: Accept refuses once and
    keeps this one for the reviewer to check."""

    now = rec.derived(loaded.canonical, loaded.shown_items, loaded.decisions, loaded.level2)
    draft = state.get("draft")
    if not isinstance(draft, dict):
        stale = next((a for a in reversed(_replaced(loaded, loaded.accepts)) if a.record), None)
        if stale is None or loaded.counted.accept is not None:
            return now, []
        return now, rec.differences(_following(loaded, stale.record, stale.level2), now)
    before_124 = "shape" not in state
    filled = state["level2"] if "level2" in state else rec.standing_fuel(loaded.canonical, loaded.shown_items, loaded.decisions)
    draft = _following(loaded, draft, filled)
    if not _same_records(state, loaded):  # one record's own values, now the total of several, or of other records
        record = rec.refreshed(draft, now)
        return record, rec.differences(draft, record)
    basis = state.get("basis")
    if not isinstance(basis, dict):
        return draft, []
    tokens = _tokens(loaded, values=not before_124)
    changed = {f for f in rec.record_fields(loaded.canonical) if basis.get(f, "") != tokens.get(f, "")}
    # of a bill's two quantities either can be the one a total adds up: a change to one, or to which counts, is to both
    if loaded.shape == dt.TOTAL and (basis.get(BASIS_FIELD, "") != tokens.get(BASIS_FIELD, "") or ALTERNATE_FIELD in changed):
        changed |= {"activity_quantity", ALTERNATE_FIELD}
    if not changed:
        return draft, []
    return rec.overlay(loaded.canonical, draft, loaded.shown_items, loaded.decisions, changed, loaded.level2,
                       bool(state.get(ONE_DATE)))


def _other_records(loaded: Loaded) -> list[int]:
    """The document's records this record does not hold, by number: those on other places or fuels, which are never added
    up, and one an accepted total leaves out because its quantity was rejected. They are reviewed one by one."""

    held = {i.get("record_index") for i in loaded.shown_items}
    if loaded.shape == dt.TOTAL and loaded.counted.accept is not None:
        held = set(loaded.counted.in_total)
    every = {i.get("record_index") for i in loaded.all_items} | loaded.every_record
    return sorted(i for i in every - held - loaded.reference if isinstance(i, int))


def _waiting_from_total(loaded: Loaded) -> list[int]:
    """Of the records the reader's second reading found that still wait, those the latest Accept of a total counted: the
    read it was made on had them as ordinary rows, and nobody had rejected them. A row rejected since is not waiting.
    The screen says so, as the record's figure is lower without them."""

    waiting = loaded.every_record - {i.get("record_index") for i in loaded.items}
    accepted = [at for d in loaded.decisions if d.get(dt.DOCUMENT_TOTAL) and d.get("decision") != "retracted"
                if (at := when(d.get("reviewed_at"))) is not None]
    if not waiting or not accepted:
        return []
    made = max(accepted)
    read = next((r for r in reversed(loaded.results) if (at := when(r.get("created_at"))) is None or at <= made), None)

    def rows(items: list[dict[str, Any]]) -> dict[Any, tuple[str, ...]]:
        said: dict[Any, dict[str, str]] = {}
        for item in items:
            if isinstance(item.get("record_index"), int):
                said.setdefault(item["record_index"], {})[str(item.get("field_name"))] = str(item.get("normalized_value"))
        return {index: tuple(v.get(n, "") for n in ("activity_quantity", "service_period_start", "service_period_end",
                                                     "facility_name")) for index, v in said.items()}

    before = [i for i in (read or {}).get("items") or [] if isinstance(i, dict)]
    added = {i.get("record_index") for i in before if ADDED_ROW in (i.get("validation_flags") or [])}
    then = [d for d in loaded.decisions if (at := when(d.get("reviewed_at"))) is None or at <= made]
    added |= rec.counting_quantities(loaded.canonical, before, then)[1]  # rejected before it: in no total
    waiting -= rec.counting_quantities(loaded.canonical, loaded.latest.get("items") or [], loaded.decisions)[1]
    had = Counter(row for index, row in rows(before).items() if index not in added)
    now = rows(loaded.latest.get("items") or [])
    out = []
    for index in sorted(i for i in now if i in waiting):
        if had[now[index]]:
            had[now[index]] -= 1
            out.append(index)
    return out


def _quantity_gap(loaded: Loaded) -> str | None:
    """Why the record's quantity is empty, when the records it is made of say so (``rec.quantity_gap``)."""

    turned_down = rec.counting_quantities(loaded.canonical, loaded.shown_items, loaded.decisions)[1]
    groups: dict[Any, list[dict[str, Any]]] = {}
    for item in loaded.shown_items:
        if item.get("record_index") not in turned_down:
            groups.setdefault(item.get("record_index"), []).append(item)
    return rec.quantity_gap([rec.standing(g, resolve_decisions(g, loaded.decisions)) for g in groups.values()
                             if any(i.get("field_name") == "activity_quantity" for i in g)])


def _shown(state: dict[str, Any], loaded: Loaded) -> dict[str, Any]:
    _orient(state, loaded)
    signed = loaded.counted.accept
    return {
        "document_id": str(loaded.document["document_id"]),
        "record": loaded.as_shown(_shown_record(state, loaded)),
        "second_in_main": loaded.second_in_main,
        "accepted": {"by": signed.by, "at": signed.at, "initials": initials_of_signer(
            loaded.engagement.get("settings"), signed.by, signed.initials)} if signed else None,
        # every value an Accept would write was already accepted as shown, one at a time: the panel reads as accepted
        "accepted_by_values": _by_values_shown(state, loaded),
        # Undo accept has something to take back: an Accept that holds, or one that no longer holds (``accepted`` is
        # null) whose decisions are still kept
        "can_undo_accept": bool(_undoable(loaded, loaded.accepts)),
        # the read's records counted in the accepted total: their values cannot be decided on their own
        "counted_in_total": sorted(i for i in loaded.counted.in_total if i is not None),
        "version": _version(state, loaded),
        "other_records": _other_records(loaded),
        "waiting_from_total": _waiting_from_total(loaded),
        "quantity_gap": _quantity_gap(loaded),
        **_as_printed(loaded),
        "fields": rec.fields_of(loaded.canonical),
    }


def _by_values_shown(state: dict[str, Any], loaded: Loaded) -> dict[str, Any] | None:
    found = _accepted_by_values(state, loaded)
    if found is None:
        return None
    decided = sorted(found[0], key=lambda d: str(d.get("reviewed_at") or ""))
    people = dict.fromkeys(d.get("reviewer_id") for d in decided)  # everyone whose decision counts, first one first
    return {"by": decided[-1].get("reviewer_id"), "at": decided[-1].get("reviewed_at"),
            "initials": ", ".join(initials_of_signer(loaded.engagement.get("settings"), who, None) for who in people)}


def _accepted_by_values(state: dict[str, Any], loaded: Loaded) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    """Whether a record with no Accept of its own has nothing left for one to do: each decision Accept would write is
    already there, accepted or corrected to the same value and unit (values decided one at a time, or with Accept all),
    and no value of the record is open or rejected. Then (the decisions that count, those and the ones under them, which
    would otherwise stand again once these are taken back), else None. Not a total: its figure is nobody's decision."""

    if loaded.counted.accept is not None or loaded.shape == dt.TOTAL or not loaded.decisions:
        return None
    mine = group_reviewed_records(loaded.document, loaded.canonical, loaded.record_items, loaded.decisions)
    if any(v.status not in REVIEWED for r in mine for f in r.fields.values() for v in f.each() if v.counts_as_value):
        return None
    record, names = _current(state, loaded)
    now = rec.derived(loaded.canonical, loaded.shown_items, loaded.decisions, loaded.level2)
    held = record
    if rec.same_day_both_ways(record, now):  # PRO-176: saved as a one-day period, read as a date: the same value
        held = {**record, **{k: now[k] for k in ("date_kind", "period_start", "period_end", "date",
                                                  "period_location", "date_location")}}
    if (names or _by_id(held) != _by_id(now)  # the boxes hold something the values do not
            or rec.missing_fields(loaded.as_shown(record), loaded.canonical)):
        return None
    planner = loaded.user
    if planner.is_provider:  # support reads what a member reads: the entries are only compared here, never written
        planner = replace(planner, org_id=loaded.engagement["org_id"])
    try:
        entries = _accept_entries(loaded, record, planner, "planned", loaded.decisions)
        planned = reviews_api.current_service().preview_decisions(entries)
    except (HTTPException, ValueError):
        return None
    merged = items_with_added(loaded.record_items, loaded.decisions)
    before = resolve_decisions(merged, loaded.decisions)
    after = resolve_decisions(merged, [*loaded.decisions, *planned])
    new = {str(d["review_decision_id"]) for d in planned}
    standing: list[dict[str, Any]] = []
    under: dict[str, dict[str, Any]] = {}
    for item, was, would in zip(merged, before, after):
        if would.decision is None or str(would.decision["review_decision_id"]) not in new:
            continue
        had, plan = was.decision, would.decision
        if (had is None or had.get("decision") not in REVIEWED or plan.get("decision") not in REVIEWED
                or not rec.same_value(had.get("reviewed_value"), plan.get("reviewed_value"))
                or (had.get("reviewed_unit") or item.get("unit")) != (plan.get("reviewed_unit") or item.get("unit"))):
            return None
        standing.append(had)
        under.update({str(d["review_decision_id"]): d for d in [*was.history, had]})
    if not standing or len(standing) != len(planned):  # an entry on no value of the read is something still to write
        return None
    return standing, list(under.values())


def _by_id(record: dict[str, Any]) -> dict[str, Any]:
    """The record with its Reference lines in one order: a saved draft keeps the order the page sent them in."""

    return {**record, "reference": sorted(record["reference"], key=lambda pair: str(pair["id"]))}

def _said_not_shown(document: dict[str, Any], why: list[str]) -> None:
    """A total the read has that the record does not show: the same line as ``kept_totals`` writes."""

    kept_totals.log.info("printed_total", extra={"reason": ",".join(why), "document_id": str(document.get("document_id"))})


def _as_printed(loaded: Loaded) -> dict[str, Any]:
    """PRO-161: ``printed``, what the document prints for the record's stored figures, and ``printed_totals``, the
    totals its table prints. For the page to show: the record is saved, accepted and calculated in the stored units."""

    items = kept_totals.with_notes(loaded.shown_items, loaded.totals)
    why: list[str] = []
    pairs, totals = rec.as_printed(items, loaded.decisions, loaded.canonical, why)
    if why and any(printed_total.KEY in (i.get("source_reference") or {}) for i in items):
        _said_not_shown(loaded.document, why)
    rows: list[dict[str, Any]] = []
    for name, pair in pairs:
        row = {"field": name, "number": pair.value, "unit": pair.unit, "printed_number": pair.number,
               "printed_unit": pair.printed_unit or None}
        if row not in rows:
            rows.append(row)
    if loaded.turned:
        totals = [{**t, "field": "quantity" if t["field"] == "quantity_second" else "quantity_second"} for t in totals]
    return {"printed": rows, "printed_totals": totals}


def _shown_record(state: dict[str, Any], loaded: Loaded) -> dict[str, Any]:
    signed = loaded.counted.accept
    return _current(state, loaded)[0] if signed is None else _following(loaded, signed.record, signed.level2)


def _credits(loaded: Loaded, shown: dict[str, Any]) -> set[str]:
    """The values of the record that may be saved as a negative number: those that are one now, or as the document reads
    (so the page's Undo can send the earlier state)."""

    now = rec.derived(loaded.canonical, loaded.shown_items, loaded.decisions, loaded.level2)
    return rec.credits_of(shown, loaded.as_shown(now))


async def _stored(db: AsyncSession, engagement: dict[str, Any], document_id: str, *, lock: bool) -> dict[str, Any]:
    rows = await workpaper_item_service.get_items(db, engagement["id"], "document", [document_id], for_update=lock)
    return rows[0]["payload"] if rows and isinstance(rows[0]["payload"], dict) else {}


def _with_state(document_id: str, payload: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    payload = {**payload, "documentId": document_id, rec.KEY: state}
    if workpaper_item_service.payload_size(payload) > workpaper_item_service.MAX_PAYLOAD_BYTES:
        raise _refuse(409, "too_many_saved_changes")
    return payload


async def _save(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser, document_id: str,
                payload: dict[str, Any], state: dict[str, Any]) -> None:
    await workpaper_item_service.save_item(
        db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind="document", item_key=document_id,
        payload=_with_state(document_id, payload, state), user_id=user.id)


async def unaccepted_edit(db: AsyncSession, engagement: dict[str, Any], document_id: str, user: CurrentUser,
                          saved: dict[str, Any] | None, *, lock: bool) -> bool:
    """Whether the document's record holds a saved edit, not accepted, that gives another value than the document.
    ``saved``: the document's saved decision as the caller read it, so a document nobody typed on reads nothing more."""

    state = (saved or {}).get(rec.KEY)
    if not isinstance(state, dict) or not isinstance(state.get("draft"), dict):
        return False
    try:
        loaded, payload = await _load_with(db, engagement, document_id, user, lock=lock)
    except HTTPException as exc:
        if exc.detail in ("document_not_read", "no_record_for_type"):  # no record to hold an edit
            return False
        raise
    state = _state(payload, loaded)
    if loaded.counted.accept is not None or not isinstance(state.get("draft"), dict):
        return False
    if _accepted_by_values(state, loaded) is not None:  # accepted through its values: no edit waits
        return False
    now = rec.derived(loaded.canonical, loaded.shown_items, loaded.decisions, loaded.level2)
    return bool(rec.differences(now, _current(state, loaded)[0]))


def _one_date(loaded: Loaded) -> bool:
    return rec.one_printed_date(loaded.canonical, loaded.shown_items, loaded.decisions) is not None


def _own_entries(loaded: Loaded, record: dict[str, Any], user: CurrentUser,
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
    one_date = _one_date(loaded)
    values = rec.decision_values(loaded.canonical, record, fuel, one_date)
    present = {name for name, _value, _unit, _place in values}
    entries += _removed_entries(loaded, present, merged, decisions, user)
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
        candidate = {**candidate, READ_AT: latest.get("created_at")}
        entries.append({"candidate": candidate, "decision": "edited", "reviewer_id": user.email, "org_id": org_of(user),
                        "reviewed_value": stored_value, "reviewed_unit": unit or None, "extra": built})
    return entries


def _total_entries(loaded: Loaded, record: dict[str, Any], user: CurrentUser, accept_id: str) -> list[dict[str, Any]]:
    """The decisions Accept writes for a document's total: each value of the record on a candidate of the total's own
    (``...::total-<accept id>``), ``accepted`` when it is what the read's records add up to, else ``edited``. No
    decision is made on a value the read has."""

    document_id = str(loaded.document["document_id"])
    evidence_id = str(next((i.get("evidence_id") for i in loaded.items if i.get("evidence_id")), None)
                      or loaded.document.get("evidence_id") or "")
    if not evidence_id:
        raise _refuse(409, "candidate_unusable")
    now = rec.derived(loaded.canonical, loaded.shown_items, loaded.decisions, loaded.level2)
    fuel = rec.standing_fuel(loaded.canonical, loaded.shown_items, loaded.decisions)
    one_date = _one_date(loaded)
    found = {name: (value, unit)
             for name, value, unit, _place in rec.decision_values(loaded.canonical, now, fuel, one_date)}
    entries: list[dict[str, Any]] = []
    for name, value, unit, place in rec.decision_values(loaded.canonical, record, _fuel_value(loaded, record), one_date):
        if not added._field_on_type(loaded.items, loaded.canonical, name):
            continue
        stored = added._checked_value(value, added._value_type(loaded.canonical, name), name)
        read, read_unit = found.get(name, (None, None))
        same = rec.same_value(stored, read) and rec.same_value(unit, read_unit)
        candidate: dict[str, Any] = {
            "candidate_id": f"candidate::{evidence_id}::{document_id}::{name}::total-{accept_id}",
            "evidence_id": evidence_id, "document_id": document_id, "field_name": name,
            "display_label": added._label_of(loaded.items, loaded.canonical, name), "raw_value": None,
            "normalized_value": stored if same else read, "unit": unit if same else read_unit, "confidence": None,
            "source_reference": _source_of_total(loaded, name, stored, place), "validation_flags": [],
            READ_AT: loaded.latest.get("created_at"),
        }
        entry: dict[str, Any] = {"candidate": candidate, "reviewer_id": user.email, "org_id": org_of(user),
                                 "extra": {"reviewed_location": place, dt.DOCUMENT_TOTAL: True}}
        entries.append({**entry, "decision": "accepted"} if same else
                       {**entry, "decision": "edited", "reviewed_value": stored, "reviewed_unit": unit or None})
    return entries


def _source_of_total(loaded: Loaded, name: str, value: Any, place: dict[str, Any] | None) -> dict[str, Any]:
    """Where a value of the total was read: the place of the read's value that is the same, when one is (a name, an
    account number); a figure added up from several has the page or sheet they are all on, else no place."""

    document_id = str(loaded.document["document_id"])
    refs = [(i.get("normalized_value"), ref) for i in loaded.all_items
            if i.get("field_name") == name and isinstance(ref := i.get("source_reference"), dict)]
    same = next((ref for read, ref in refs if rec.same_value(read, value)), None)
    if place is not None or not refs:
        return added._source_of(document_id, place)
    if same is not None:
        return dict(same)
    shared = {k: refs[0][1].get(k) for k in ("page_number", "sheet_name")
              if all(ref.get(k) == refs[0][1].get(k) for _, ref in refs)}
    return {**added._source_of(document_id, None), **shared}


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


def _take_back_entries(accepts: list[dt.Accept], user: CurrentUser) -> list[dict[str, Any]]:
    """Undo what these Accepts wrote, all of it: each value's decision is taken back, and so is each retraction they wrote
    for a value the record left out, so the decision that stood on it stands again as it was made; the history shows this
    reviewer undid the removal. A decision made on that value since still wins, being the latest."""

    return [{"candidate": d["candidate_snapshot"], "decision": "retracted", "reviewer_id": user.email, "org_id": org_of(user),
             "extra": {"retracts_review_decision_id": str(d["review_decision_id"])}}
            for one in accepts for d in [*one.values, *one.removals]]


def _replaced(loaded: Loaded, accepts: list[dt.Accept]) -> list[dt.Accept]:
    """The Accepts a new Accept or an edit of the record takes back: every total, and the Accept of the first record's own
    values while that is what the record is. With records on several calculation lines, one made while another record came
    first stays: its values count on their own line. Under a total an Accept of a record's own values is left as it is,
    like any decision on a read record: it counts nothing while the total stands and stands again without it."""

    own = [] if loaded.shape == dt.TOTAL else [a for a in accepts if not a.total]
    if loaded.shape == dt.SEPARATE and own:
        own = dt.accepts_on(own, loaded.items, loaded.decisions, loaded.index)
    mine = {id(a) for a in own}
    return [a for a in accepts if a.total or id(a) in mine]


def _undoable(loaded: Loaded, accepts: list[dt.Accept]) -> list[dt.Accept]:
    """What Undo accept takes back: what a new Accept would replace; under a total's records with no total, the Accept of
    a record's own values."""

    return _replaced(loaded, accepts) or (accepts if loaded.shape == dt.TOTAL else [])


def _write(loaded: Loaded, request: Request, user: CurrentUser, event: str,
           plan: Callable[[list[dict[str, Any]], list[dt.Accept]], list[dict[str, Any]]], state: dict[str, Any],
           *further: dict[str, Any]) -> None:
    """Save what ``plan(decisions, accepts)`` answers for the document's decisions as they are under its lock, with
    ``event`` (and ``further`` events) in the same transaction: all of it or nothing."""

    document_id = str(loaded.document["document_id"])
    evidence_id = str(next((i.get("evidence_id") for i in loaded.items if i.get("evidence_id")), None)
                      or loaded.document.get("evidence_id") or "")
    run_id = reviews_api._latest_run_id(evidence_id, document_id) if evidence_id else None
    audit = added._audit(request, user, loaded.document, evidence_id, run_id)

    def entries(stored: list[dict[str, Any]]) -> list[dict[str, Any]]:
        decisions = reviews_for_latest_type(loaded.results, visible(stored, user))
        return plan(decisions, dt.accepts_of(decisions, state, loaded.canonical))

    base = {"org_id": audit.org_id, "actor_user_id": audit.actor_user_id, "actor_role": audit.actor_role,
            "target_type": "engagement", "target_id": audit.engagement_id, "request_id": audit.request_id,
            "ip_address": audit.ip_address, "user_agent": audit.user_agent}
    try:
        reviews_api.current_service().submit_locked(document_id, entries, audit, also=[
            {**base, "event_type": event, "metadata": {"document_id": document_id}}, *({**base, **f} for f in further)])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DBAPIError as exc:
        if is_lock_timeout(exc):
            raise _refuse(409, "busy_try_again") from None
        raise


def _left_out(loaded: Loaded, record: dict[str, Any]) -> dict[str, list[Any]]:
    """What the read has for the record and the record does not hold: no value to review while its Accept stands. Kept on
    the Accept's first decision, as a record can have no quantity (a distance alone)."""

    present = {name for name, *_ in rec.decision_values(loaded.canonical, record, _fuel_value(loaded, record),
                                                        _one_date(loaded))}
    out: dict[str, list[Any]] = {}
    for item in loaded.record_items:
        if item.get("field_name") in {*rec.record_fields(loaded.canonical), BASIS_FIELD} - present:
            out.setdefault(str(item["field_name"]), []).append(item.get("normalized_value"))
    return out


def _accept(loaded: Loaded, record: dict[str, Any], state: dict[str, Any], request: Request, user: CurrentUser,
            place: "added.Place | None") -> None:
    """The one write of an Accept: the earlier Accept it replaces is taken back and the record's decisions are saved, each
    with the new Accept's id, the first with its sign-off."""

    accept_id, total = uuid4().hex[:12], loaded.shape == dt.TOTAL

    def plan(decisions: list[dict[str, Any]], accepts: list[dt.Accept]) -> list[dict[str, Any]]:
        if [d["review_decision_id"] for d in decisions] != [d["review_decision_id"] for d in loaded.decisions]:
            raise _refuse(409, "busy_try_again")  # a value was decided after the record was worked out and before the lock
        replaced = _replaced(loaded, accepts)
        entries = _accept_entries(loaded, record, user, accept_id, dt.without_accepts(decisions, replaced))
        written = [*_take_back_entries(replaced, user), *entries]
        # its fuel or facility was changed to that of a line the reviewer moved to Block 1: it could not be reviewed or
        # taken back there
        added._refuse_if_filed_in_summary_block(
            place, loaded.document, loaded.results, decisions,
            [{"reviewed_value": e["candidate"].get("normalized_value"), "reviewed_unit": e["candidate"].get("unit"), **e}
             for e in written])
        return written

    # in the activity log the read's figures are counted in the total, never rejected
    also = [{"event_type": COUNTED_EVENT, "metadata": {
        "document_id": str(loaded.document["document_id"]),
        "count": rec.added_up(loaded.canonical, loaded.all_items, loaded.decisions)}}] if total else []
    _write(loaded, request, user, ACCEPTED_EVENT, plan, state, *also)


def _take_back(loaded: Loaded, which: Callable[[list[dt.Accept]], list[dt.Accept]], state: dict[str, Any],
               request: Request, user: CurrentUser) -> None:
    _write(loaded, request, user, UNDONE_EVENT, lambda _decisions, accepts: _take_back_entries(which(accepts), user), state)


def _contradicted(loaded: Loaded, record: dict[str, Any],
                  decisions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The accepts and corrections of a figure (a quantity or its unit) standing on the document's record whose figure
    ``record`` no longer says, by id: values accepted one at a time, also when the record was never accepted whole, and
    the meters under a total. Another value the reviewer changed or removed is taken back by Accept, as before."""

    merged = items_with_added(loaded.items, decisions)
    shown = [i for i in merged if loaded.shape != dt.SEPARATE or loaded.holds(i)]
    one_date = _one_date(loaded)
    figures = {"activity_quantity", "activity_unit", ALTERNATE_FIELD}
    gone: set[str] = set()
    for name in figures & rec.record_fields(loaded.canonical):
        taken = rec.overlay(loaded.canonical, record, shown, decisions, {name}, loaded.level2, one_date)[0]
        if rec.differences(record, taken):
            gone.add(name)
    # a bill's two quantities are one figure: either can be the one that counts
    if gone & {"activity_quantity", ALTERNATE_FIELD}:
        gone |= {"activity_quantity", ALTERNATE_FIELD}
    if not gone:
        return {}
    # a record whose quantity was rejected is not in a total: its values are its own
    apart = rec.counting_quantities(loaded.canonical, merged, decisions)[1] if loaded.shape == dt.TOTAL else set()
    # never a record a person added by hand: these are its only values, and it is removed on its own card
    read = {i.get("record_index") for i in loaded.items}
    held = {id(i) for i in shown if i.get("record_index") in read - apart}
    return {str(r.decision["review_decision_id"]): r.decision
            for item, r in zip(merged, resolve_decisions(merged, decisions))
            if id(item) in held and item.get("field_name") in gone
            and r.decision is not None and r.decision.get("decision") in REVIEWED}


def _take_back_edited(loaded: Loaded, by_values: bool, record: dict[str, Any], state: dict[str, Any], request: Request,
                      user: CurrentUser) -> list[dict[str, Any]] | None:
    """For an edit of the record, in one write: take back its Accept (``_replaced``), and every accept or correction that
    would stand after that on the values of the same records (made one at a time or with Accept all, under the Accept or,
    ``by_values``, with none). A total's Accept decides on values of its own, so a figure decided on one of its meters is
    taken back only where the edited ``record`` no longer says it (``_contradicted``, as for a figure accepted on its own
    before any Accept): no figure the boxes no longer say keeps counting. The decisions as they are after it, when
    there were any such ones to take back, else None."""

    after_all: list[dict[str, Any]] | None = None

    def plan(decisions: list[dict[str, Any]], accepts: list[dt.Accept]) -> list[dict[str, Any]]:
        nonlocal after_all
        replaced = _replaced(loaded, accepts)
        entries = _take_back_entries(replaced, user)
        names = rec.record_fields(loaded.canonical)
        merged = items_with_added(loaded.items, decisions)
        own = [one for one in replaced if not one.total]
        ids = {one.id for one in own if one.id}
        written = [d for d in decisions if d.get("accept_id") in ids] + [d for one in own for d in one.values]
        # a record by its own key (a re-read renumbers)
        records = {dt.record_name([d["candidate_snapshot"]]) for d in written}
        if by_values:
            records |= {dt.record_name([i]) for i in loaded.record_items}
        taken: set[str] = set()
        under = False
        while True:  # one taken back can leave the one before it standing
            after = [*decisions, *reviews_api.current_service().preview_decisions(entries)] if entries else decisions
            left = {str(r.decision["review_decision_id"]): r.decision
                    for item, r in zip(merged, resolve_decisions(merged, after))
                    if dt.record_name([item]) in records and item.get("field_name") in names
                    and r.decision is not None and r.decision.get("decision") in REVIEWED}
            left |= _contradicted(loaded, record, after)
            if not left.keys() - taken:
                after_all = after if under else None
                return entries
            under = True
            taken |= left.keys()
            entries += _take_back_entries([dt.Accept("", False, None, None, {}, None, list(left.values()), [])], user)

    _write(loaded, request, user, UNDONE_EVENT, plan, state)
    return after_all


def _reload(loaded: Loaded, engagement: dict[str, Any], payload: dict[str, Any], user: CurrentUser) -> Loaded:
    again = _load(str(loaded.document["engagement_id"]), str(loaded.document["document_id"]), user, loaded.reference,
                  may_read_file=False)  # on the event loop: never a file read
    again.user = user
    return _place_in_tree(engagement, again, payload)


async def _load_with(db: AsyncSession, engagement: dict[str, Any], document_id: str, user: CurrentUser, *,
                     lock: bool) -> tuple[Loaded, dict[str, Any]]:
    """The document as it is filed, and its saved decisions (``payload``)."""

    payload = await _stored(db, engagement, document_id, lock=lock)
    loaded = await run_in_threadpool(_load_as_filed, engagement, document_id, user, payload)
    loaded.user = user
    return await run_in_threadpool(_place_in_tree, engagement, loaded, payload), payload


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
    loaded, payload = await _load_with(db, engagement, document_id, user, lock=False)
    return _shown(_state(payload, loaded), loaded)


@router.put("/engagements/{engagement_id}/documents/{document_id}/record")
async def save_record(
    engagement_id: str,
    document_id: str,
    body: RecordIn,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    _open: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    engagement = await _locked(db, engagement_id, document_id)
    try:
        loaded, payload = await _load_with(db, engagement, document_id, user, lock=True)
        state = _state(payload, loaded)
        held = state.get("draft")
        kept = {str(o.get("type")) for o in (held.get("other_values") or [] if isinstance(held, dict) else [])
                if isinstance(o, dict)}
        _orient(state, loaded)
        # The boxes as the page was given them: a record sent with each quantity in the other box would be saved crossed
        if body.second_in_main != loaded.second_in_main:
            return JSONResponse(status_code=409, content={"detail": "record_out_of_date", "fields": []})
        shown = loaded.as_shown(_shown_record(state, loaded))
        record = rec.checked(body.model_dump(), loaded.canonical, kept, _credits(loaded, shown))
    except rec.RecordInvalid as exc:
        raise _refuse(422, str(exc)) from None
    if record == shown:  # nothing changed: nothing is un-accepted, taken back or written
        return _shown(state, loaded)
    if body.version is not None and body.version != _version(state, loaded):
        return JSONResponse(status_code=409, content={"detail": "record_out_of_date", "fields": []})
    await run_in_threadpool(_guard_writable, db, loaded, user)  # a locked document: its code, before any file is read
    record = await run_in_threadpool(_with_checked_places, record, shown, loaded.document, document_id, user)
    if record == shown:
        return _shown(state, loaded)
    by_values = _accepted_by_values(state, loaded)  # shown as accepted before this edit
    record = loaded.as_shown(record)  # kept, and written on Accept, with each quantity where the read has it
    # it rests on the values it was checked against, never on ones read or decided while its decisions are taken back
    state_now = _new_draft(loaded, record)
    _with_state(document_id, payload, state_now)  # too large to save: refused before anything is taken back
    # editing an accepted record, by its own Accept or by its values, un-accepts it: its decisions are taken back first
    if (by_values is not None or _replaced(loaded, loaded.accepts)
            or _contradicted(loaded, record, loaded.decisions)):
        after = await run_in_threadpool(_take_back_edited, loaded, by_values is not None, record, state, request, user)
        if after is not None:  # the draft rests on the same read, with those decisions gone
            left = copy(loaded)
            left.decisions, left.accepts = after, []
            state_now = {**state_now, "basis": _tokens(left)}
        loaded = await run_in_threadpool(_reload, loaded, engagement, payload, user)
    state = {**state_now, "level2": loaded.level2}  # the folder without the Accept: a fuel the reviewer typed is not "as filled in"
    await _save(db, engagement, user, document_id, payload, state)
    return _shown(state, loaded)


@router.post("/engagements/{engagement_id}/documents/{document_id}/record/accept")
async def accept_record(
    engagement_id: str,
    document_id: str,
    request: Request,
    body: AcceptIn | None = None,
    user: CurrentUser = Depends(s1_writer),
    _open: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    engagement = await _locked(db, engagement_id, document_id)
    loaded, payload = await _load_with(db, engagement, document_id, user, lock=True)
    state = _state(payload, loaded)
    _orient(state, loaded)
    if loaded.counted.accept is not None:  # a second click changes nothing and is not logged twice
        # but not of figures its page never showed: a colleague saved them and accepted
        seen = {_version(state, loaded), _version(state, loaded, with_accept=False)}
        if body is not None and body.version is not None and body.version not in seen:
            return JSONResponse(status_code=409, content={"detail": "record_out_of_date", "fields": []})
        return _shown(state, loaded)
    record, names = _current(state, loaded)
    if not names and body is not None and body.version is not None and body.version != _version(state, loaded):
        return JSONResponse(status_code=409, content={"detail": "record_out_of_date", "fields": []})
    if names:  # what the record rests on changed: refuse, and keep the record with the document's values as they are now
        await _save(db, engagement, user, document_id, payload, _new_draft(loaded, record))
        return JSONResponse(status_code=409, content={"detail": "record_out_of_date",
                                                      "fields": rec.turned_names(names) if loaded.turned else names})
    shown_record = loaded.as_shown(record)
    missing = rec.missing_fields(shown_record, loaded.canonical)
    missing += [m for m in rec.refused_units(shown_record, loaded.canonical)
                if m not in missing]
    if missing:
        return JSONResponse(status_code=422, content={"detail": "record_incomplete", "missing": missing})
    shown_order = loaded.second_in_main
    _orient(state, loaded, keep=False)
    if loaded.second_in_main != shown_order:  # Accept would swap the boxes: they are shown that way first
        await _save(db, engagement, user, document_id, payload, _new_draft(loaded, record))
        return JSONResponse(status_code=409, content={"detail": "record_out_of_date",
                                                      "fields": ["quantity.number", "quantity.unit", "quantity_second"]})
    place = await run_in_threadpool(_guard_writable, db, loaded, user)
    await run_in_threadpool(_accept, loaded, record, state, request, user, place)
    return _shown(state, await run_in_threadpool(_reload, loaded, engagement, payload, user))


@router.post("/engagements/{engagement_id}/documents/{document_id}/record/undo-accept")
async def undo_accept(
    engagement_id: str,
    document_id: str,
    request: Request,
    body: AcceptIn | None = None,
    user: CurrentUser = Depends(s1_writer),
    _open: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    engagement = await _locked(db, engagement_id, document_id)
    loaded, payload = await _load_with(db, engagement, document_id, user, lock=True)
    state = _state(payload, loaded)
    if not _undoable(loaded, loaded.accepts):
        raise _refuse(409, "not_accepted")
    _orient(state, loaded)  # the version the page was given was worked out on the boxes it shows
    if body is not None and body.version is not None and body.version != _version(state, loaded):
        return JSONResponse(status_code=409, content={"detail": "record_out_of_date", "fields": []})
    await run_in_threadpool(_guard_writable, db, loaded, user)
    await run_in_threadpool(_take_back, loaded, lambda accepts: _undoable(loaded, accepts), state, request, user)
    loaded = await run_in_threadpool(_reload, loaded, engagement, payload, user)
    record, names = _current(state, loaded)
    if names and isinstance(state.get("draft"), dict):  # the document changed since: the record takes those values
        state = _new_draft(loaded, record)
        await _save(db, engagement, user, document_id, payload, state)
    return _shown(state, loaded)


@router.post("/engagements/{engagement_id}/documents/{document_id}/record/undo-value-accepts")
async def undo_value_accepts(
    engagement_id: str,
    document_id: str,
    request: Request,
    body: AcceptIn | None = None,
    user: CurrentUser = Depends(s1_writer),
    _open: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    """Undo for a record that reads as accepted through its values alone (``accepted_by_values``): each of those
    decisions is taken back, as Undo accept takes back an Accept's."""

    engagement = await _locked(db, engagement_id, document_id)
    loaded, payload = await _load_with(db, engagement, document_id, user, lock=True)
    state = _state(payload, loaded)
    _orient(state, loaded)
    if body is not None and body.version is not None and body.version != _version(state, loaded):
        return JSONResponse(status_code=409, content={"detail": "record_out_of_date", "fields": []})
    found = _accepted_by_values(state, loaded)
    if found is None:
        raise _refuse(409, "not_accepted")
    await run_in_threadpool(_guard_writable, db, loaded, user)
    taken = dt.Accept("", False, None, None, {}, None, found[1], [])

    def plan(decisions: list[dict[str, Any]], _accepts: list[dt.Accept]) -> list[dict[str, Any]]:
        if [d["review_decision_id"] for d in decisions] != [d["review_decision_id"] for d in loaded.decisions]:
            raise _refuse(409, "busy_try_again")
        return _take_back_entries([taken], user)

    await run_in_threadpool(_write, loaded, request, user, UNDONE_EVENT, plan, state)
    loaded = await run_in_threadpool(_reload, loaded, engagement, payload, user)
    record, names = _current(state, loaded)
    if names and isinstance(state.get("draft"), dict):  # as Undo accept does: the record takes the values as they now are
        state = _new_draft(loaded, record)
        await _save(db, engagement, user, document_id, payload, state)
    return _shown(state, loaded)
