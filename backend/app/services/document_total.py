"""PRO-124: which records of a document count.

A document has one record (``services/document_record``). Where the read found several usage figures for one place and one
fuel (a two-meter bill, a 12-month sheet), that record is their total. The accepted total is kept apart from every read
record: its values are decisions (``document_total``) on candidates of its own, so accepting it, editing it or taking it
back never changes a decision on a value the read made. ``counted`` is the one answer to "which records count":

* the accepted total stands: it is the document's one record, and the read's (and the reviewers' added) records are
  counted in it, not on their own;
* it does not stand, or there is none: every record the read made (or a reviewer added) counts on its own once accepted.

The total stands only while the document still is what was accepted: its values as they stand are the ones the total was
built from (``built_from``), and its records are still on one place and one fuel (``shape``). A re-read that adds, changes
or removes a figure, a record a reviewer adds, or a facility added to Setup that parts the records, each end that by
themselves: nothing has to be written for the total to stop counting, and the records wait for review again.

Everything one Accept writes carries one ``accept_id``, in one transaction, and its first decision holds the sign-off
(``accept``). So the Accept is found, held and taken back from the decisions alone.

Pure: it reads the document, its read, its decisions and the engagement's Setup as given, and writes nothing.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from backend.app.reference.emission_factor_loader import EmissionFactorReference
from backend.app.services import calculation_lines as cl
from backend.app.services import document_record as rec
from backend.app.services.bill_alternate import BASIS_FIELD
from backend.app.services.reviewed_evidence import (
    AI_SUGGESTED,
    DOCUMENT_TOTAL,
    MOBILE,
    RETRACTED,
    DocumentPlaces,
    Resolution,
    ReviewedRecord,
    group_reviewed_records,
    items_with_added,
    record_identity,
    record_key_of,
    resolve_decisions,
    retracted_ids,
    reviewed_field,
    to_number,
)

# The shape of a document's record: one read record; the total of several; or several that are on different facilities or
# fuels, so on different calculation lines, where the record is the first one's own values and nothing is added up.
ONE, TOTAL, SEPARATE = "one", "total", "separate"

COUNTED_IN_TOTAL = "counted_in_total"
COUNTED_IN_TOTAL_LABEL = "Counted in the document's total"


@dataclass(frozen=True)
class Placing:
    """What decides the place of a record: Setup, the reviewers' document decisions and the reference tables."""

    reference: Callable[[], EmissionFactorReference]
    facilities: list[dict[str, Any]] = field(default_factory=list)
    decisions: dict[str, dict[str, Any]] = field(default_factory=dict)
    vehicle_groups: list[dict[str, Any]] = field(default_factory=list)
    fuel_choices: dict[str, str] = field(default_factory=dict)
    company: str | None = None

    @classmethod
    def of(cls, engagement: dict[str, Any] | None, decisions: dict[str, dict[str, Any]] | None,
           reference: Callable[[], EmissionFactorReference]) -> Placing:
        from backend.app.services.engagement_recalculation_service import parse_inputs, setup_facilities  # imports this

        settings = (engagement or {}).get("settings") or {}
        inputs = parse_inputs(settings)
        return cls(reference, setup_facilities(settings), decisions or {}, inputs.vehicle_groups, inputs.fuel_choices,
                   (engagement or {}).get("client_name"))

    def place(self, record: ReviewedRecord) -> cl.RecordPlacement:
        return cl.place_record(record, ref=self.reference(), facilities=self.facilities, decisions=self.decisions,
                               vehicle_groups=self.vehicle_groups, fuel_choices=self.fuel_choices, company=self.company)


@dataclass
class Accept:
    """One Accept of the document's record whose decisions are not taken back."""

    id: str
    total: bool
    by: str | None
    at: str | None
    record: dict[str, Any]
    level2: str | None
    values: list[dict[str, Any]]  # the decisions on the record's values that stand
    removals: list[dict[str, Any]]  # the retractions it wrote for values the record left out
    whole: bool = True  # none of its decisions was taken back on its own
    built_from: str | None = None
    basis_decided: bool = False
    legacy: bool = False  # signed off before PRO-124: its decisions are named by the document's saved decision

    @property
    def ids(self) -> set[str]:
        return {str(d["review_decision_id"]) for d in [*self.values, *self.removals]}


@dataclass
class Counted:
    records: list[ReviewedRecord]  # those that count, or wait for review, each on its own
    accept: Accept | None = None  # the Accept that holds: the document's record is accepted
    # the records counted in the accepted total (their ``record_index``); empty without one
    in_total: frozenset[Any] = frozenset()
    # the accepted total's own values, as items with the decision on each; empty without one
    total_items: list[tuple[dict[str, Any], Resolution]] = field(default_factory=list)


def accepts_of(reviews: Iterable[dict[str, Any]], state: dict[str, Any] | None = None,
               canonical_type_id: str | None = None) -> list[Accept]:
    """The Accepts with a decision that is not taken back, oldest first. ``state``: what the document's saved decision
    keeps for its record (``document_record.KEY``), which holds the sign-off of a record accepted before PRO-124."""

    decisions = list(reviews)
    signed = (state or {}).get("accepted")
    old = {str(i) for i in signed.get("decision_ids", [])} if isinstance(signed, dict) else set()
    if not old and not any(d.get("accept_id") for d in decisions):
        return []
    gone = retracted_ids(decisions)
    heads: dict[str, dict[str, Any]] = {}
    live: dict[str, list[dict[str, Any]]] = {}
    broken: set[str] = set()
    for d in decisions:
        accept_id = d.get("accept_id")
        if not accept_id:
            continue
        if isinstance(d.get("accept"), dict):
            heads[accept_id] = d["accept"]
        if str(d.get("review_decision_id")) in gone:
            broken.add(accept_id)
        else:
            live.setdefault(accept_id, []).append(d)
    out: list[Accept] = []
    draft = (state or {}).get("draft")
    if old and isinstance(signed, dict) and isinstance(draft, dict):
        removed = {str(i) for i in signed.get("removed_ids", [])}
        values = [d for d in decisions if str(d.get("review_decision_id")) in old - gone]
        if values:
            out.append(Accept(
                "", False, signed.get("by"), signed.get("at"),
                rec.upgraded(canonical_type_id, draft) if canonical_type_id in rec.TYPES else draft,
                (state or {}).get("level2"), values,
                [d for d in decisions if d.get("decision") == RETRACTED and not d.get("accept_id")
                 and str(d.get("retracts_review_decision_id")) in removed and str(d["review_decision_id"]) not in gone],
                whole=len(values) == len(old), legacy=True))
    for accept_id, mine in live.items():
        head = heads.get(accept_id) or {}
        values = [d for d in mine if d.get("decision") != RETRACTED]
        out.append(Accept(accept_id, any(d.get(DOCUMENT_TOTAL) for d in mine), head.get("by"), head.get("at"),
                          head.get("record") or {}, head.get("level2"), values,
                          [d for d in mine if d.get("decision") == RETRACTED], accept_id not in broken and bool(head),
                          head.get("built_from"), bool(head.get("basis_decided"))))
    return out


def without_accepts(reviews: Iterable[dict[str, Any]], accepts: Iterable[Accept]) -> list[dict[str, Any]]:
    """The decisions as they would be had these Accepts not been made: what taking them back leaves."""

    ids: set[str] = set()
    for one in accepts:
        ids |= one.ids
    return [d for d in reviews if str(d.get("review_decision_id")) not in ids]


def shape(document: dict[str, Any], canonical_type_id: str, items: list[dict[str, Any]], reviews: list[dict[str, Any]],
          placing: Placing) -> str:
    """``ONE``, ``TOTAL`` or ``SEPARATE``. The places are those of the values the reviewer sees, so a facility or fuel
    that Sustentra's AI read and nobody has decided yet parts the records as an accepted one does. A site Setup does not
    know is still not another site, and a fuel no table names is still not another fuel. ``items``: the read's."""

    if canonical_type_id not in rec.TYPES:
        return ONE
    groups, loose = rec.records_of(items_with_added(items, reviews))
    if len(groups) < 2:
        return ONE
    seen = [{**i, "validation_flags": [f for f in i.get("validation_flags") or [] if f != AI_SUGGESTED]}
            if AI_SUGGESTED in (i.get("validation_flags") or []) else i for i in items]
    sites: set[Any] = set()
    fuels: set[Any] = set()
    numbered = unplaced = False
    for record in group_reviewed_records(document, canonical_type_id, seen, reviews):
        if loose and record.record_index is None:  # fields of the whole document: no figure of their own
            continue
        placed = placing.place(record)
        if placed.category and placed.level2:
            fuels.add((placed.category, placed.level2))
        elif text := _words(record.for_placement(rec.TYPES[canonical_type_id]["fuel"])):
            fuels.add(text)
        found = placed.facility_placement
        if placed.facility is not None:
            sites.add(cl.facility_anchor_id(placed.facility))
            numbered = numbered or (found is not None and found.by in ("account_number", "meter_number"))
        elif any(named := tuple(_words(record.for_placement(n)) for n in ("facility_name", "service_address"))):
            sites.add(named)
        elif any(_words(record.for_placement(n)) for n in ("account_number", "meter_number")):
            unplaced = True
    if numbered and unplaced:  # Setup places one record by its number and does not list the other's: not known to be one site
        return SEPARATE
    return SEPARATE if len(sites) > 1 or len(fuels) > 1 else TOTAL


def _words(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def record_name(group: list[dict[str, Any]]) -> str:
    """What a record of the read is known by: its key without its number (a re-read renumbers), else its number."""

    return next((k for i in group if (k := record_identity(record_key_of(i)))), None) or str(group[0].get("record_index"))


def built_from(canonical_type_id: str, items: list[dict[str, Any]], reviews: list[dict[str, Any]]) -> str:
    """A digest of the figures a total is built from: for each record, every value of it that the document's record can
    hold, with its unit, as it stands (the reviewer's, else the read's). Accepting a value as it was read changes nothing
    here; a re-read or a decision that changes, adds or removes one does. ``items``: the read's."""

    merged = items_with_added(items, reviews)
    resolved_of = {id(i): r for i, r in zip(merged, resolve_decisions(merged, reviews))}
    names = rec.record_fields(canonical_type_id) | {BASIS_FIELD}
    rows = []
    groups, loose = rec.records_of(merged)
    for group in [*groups, loose]:
        stand = rec.standing(group, [resolved_of[id(i)] for i in group])
        rejected = any((d := resolved_of[id(i)].decision) is not None and d.get("decision") == "rejected"
                       for i in group if i.get("field_name") == "activity_quantity")
        if rejected or _plain(stand.get("activity_quantity", (None, None))[1]):  # the figure's own unit is the one that counts
            stand.pop("activity_unit", None)
        rows.append([record_name(group) if group else "", rejected, sorted([n, _plain(v), _plain(u)] for n, (v, u) in stand.items()
                                           if n in names and _plain(v))])
    text = json.dumps(sorted(rows, key=repr), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _plain(value: Any) -> str:
    """A value as text that is the same for the same figure, date or words, however it is written."""

    text = " ".join(str("" if value is None else value).split())
    if rec.ISO_DATE.match(text):
        return text[:10]
    number = to_number(value)
    return text.casefold() if number is None else repr(number)


def counted(document: dict[str, Any], canonical_type_id: str, items: list[dict[str, Any]],
            reviews: Iterable[dict[str, Any]], placing: Placing, *, with_history: bool = False,
            state: dict[str, Any] | None = None) -> Counted:
    """THE answer to which records of a document count, for every reader: the recalculation and the line totals, the
    Evidence tree and its counts, the schedule, the data quality checks, accept-all, the workpaper, the request files and
    the review routes. ``items``: the latest read's; ``reviews``: the decisions that can apply to it
    (``reviews_for_latest_type``), oldest first; ``state``: see ``accepts_of``."""

    reviews = list(reviews)
    records = group_reviewed_records(document, canonical_type_id, items, reviews, with_history)
    accepts = accepts_of(reviews, state, canonical_type_id) if canonical_type_id in rec.TYPES else []
    if not accepts:
        return Counted(records)
    several = shape(document, canonical_type_id, items, reviews, placing)
    if several == TOTAL:
        total = next((a for a in reversed(accepts) if a.total and a.whole), None)
        if total is None or total.built_from != built_from(canonical_type_id, items, reviews):
            return Counted(records)
        return _with_total(document, canonical_type_id, records, total, with_history)
    own = next((a for a in reversed(accepts) if not a.total and a.whole), None)
    if own is None:
        return Counted(records)
    merged = items_with_added(items, reviews)
    index = rec.record_index_of(items)
    standing = {str(r.decision["review_decision_id"]) for i, r in zip(merged, resolve_decisions(merged, reviews))
                if r.decision is not None and i.get("record_index") == index}
    holds = {str(d["review_decision_id"]) for d in own.values} <= standing
    return Counted(records, own if holds else None)


def _with_total(document: dict[str, Any], canonical_type_id: str, records: list[ReviewedRecord], total: Accept,
                with_history: bool) -> Counted:
    pairs = [(dict(d["candidate_snapshot"]), Resolution(d, history=[d])) for d in total.values]
    fields = {f.name: f for f in (reviewed_field(item, resolved, with_history) for item, resolved in pairs)}
    record = ReviewedRecord(str(document.get("document_id")), document.get("file_name"), canonical_type_id, None, fields,
                            basis_decided=total.basis_decided, holds_total=True)
    named = (record.for_placement("facility_name"), record.for_placement("service_address"))
    record.document_places = DocumentPlaces((named,) if any(named) else (), mobile=canonical_type_id == MOBILE)
    return Counted([record], total, frozenset(r.record_index for r in records), pairs)
