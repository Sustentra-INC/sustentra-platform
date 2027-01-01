"""PRO-124: which records of a document count.

A document has one record (``services/document_record``). Where the read found several usage figures for one place and one
fuel (a two-meter bill, a 12-month sheet), that record is their total. The accepted total is kept apart from every read
record: its values are decisions (``document_total``) on candidates of its own, so accepting it, editing it or taking it
back never changes a decision on a value the read made. ``counted`` is the one answer to "which records count":

* the accepted total stands: it is the document's one record, and the read's (and the reviewers' added) records are
  counted in it, not on their own. A record whose quantity was rejected is not in it: while it has another figure (a
  second quantity, a distance) that was not rejected too, it stays a record of its own beside the total;
* it does not stand, or there is none: every record the read made (or a reviewer added) counts on its own once accepted.

The total stands only while the document still is what was accepted: its values as they stand are the ones the total was
built from (``built_from``), and its records are still on one place, one fuel and one calculation line (``shape``). A re-read that
adds, changes or removes a figure, a record a reviewer adds, or a facility added to Setup or a split of the lines that
parts the records, each end that by themselves: nothing has to be written for the total to stop counting, and the records wait for review again.

Everything one Accept writes carries one ``accept_id``, in one transaction, and its first decision holds the sign-off
(``accept``). So the Accept is found, held and taken back from the decisions alone.

Pure: it reads the document, its read, its decisions and the engagement's Setup as given, and writes nothing.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from itertools import combinations
from typing import Any

from backend.app.reference.emission_factor_loader import EmissionFactorReference
from backend.app.services import calculation_lines as cl
from backend.app.services import document_record as rec
from backend.app.services import line_plan
from backend.app.services.bill_alternate import ALTERNATE_FIELD, BASIS_FIELD
from backend.app.services.printed_values import Figure
from backend.app.services.printed_values import total as printed_total
from backend.app.services.read_trail import without_read_trail
from backend.app.services.reviewed_evidence import (
    ADDED_ROW,
    READ_TRAIL,
    AI_SUGGESTED,
    DOCUMENT_TOTAL,
    MOBILE,
    PLACEMENT_FIELDS,
    RETRACTED,
    REVIEWED,
    DocumentPlaces,
    Resolution,
    ReviewedRecord,
    _norm_text,
    _row_site,
    group_reviewed_records,
    items_with_added,
    record_identity,
    record_key_of,
    record_types,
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
    plan: line_plan.LinePlan | None = None  # the calculation lines the documents show (PRO-97)

    @classmethod
    def of(cls, engagement: dict[str, Any] | None, decisions: dict[str, dict[str, Any]] | None,
           reference: Callable[[], EmissionFactorReference]) -> Placing:
        from backend.app.services.engagement_recalculation_service import parse_inputs, setup_facilities  # imports this

        settings = (engagement or {}).get("settings") or {}
        inputs = parse_inputs(settings)
        return cls(reference, setup_facilities(settings), decisions or {}, inputs.vehicle_groups, inputs.fuel_choices,
                   (engagement or {}).get("client_name"), line_plan.read_plan(settings))

    def place(self, record: ReviewedRecord) -> cl.RecordPlacement:
        return cl.place_record(record, ref=self.reference(), facilities=self.facilities, decisions=self.decisions,
                               vehicle_groups=self.vehicle_groups, fuel_choices=self.fuel_choices, company=self.company,
                               plan=self.plan)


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
    record_index: Any = None  # of an Accept of a record's own values: the record it stands on, as numbered now
    initials: str | None = None  # the signer's initials as Setup had them at Accept (none on an earlier Accept)

    @property
    def ids(self) -> set[str]:
        return {str(d["review_decision_id"]) for d in [*self.values, *self.removals]}


@dataclass
class Counted:
    records: list[ReviewedRecord]  # those that count, or wait for review, each on its own
    accept: Accept | None = None  # the Accept that holds: the document's record is accepted
    # the records counted in the accepted total (their ``record_index``); empty without one
    in_total: frozenset[Any] = frozenset()
    # the records whose quantity was rejected, so an accepted total holds none of their figures; empty without one
    turned_down: frozenset[Any] = frozenset()
    # the accepted total's own values, as items with the decision on each; empty without one
    total_items: list[tuple[dict[str, Any], Resolution]] = field(default_factory=list)
    # every Accept that holds, each on its record (``Accept.record_index``): the total alone, or with records on several
    # calculation lines the Accept of each that was the document's first record when it was made
    accepts: list[Accept] = field(default_factory=list)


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
                whole=len(values) == len(old), legacy=True, initials=signed.get("initials")))
    for accept_id, mine in live.items():
        head = heads.get(accept_id) or {}
        values = [d for d in mine if d.get("decision") != RETRACTED]
        out.append(Accept(accept_id, any(d.get(DOCUMENT_TOTAL) for d in mine), head.get("by"), head.get("at"),
                          head.get("record") or {}, head.get("level2"), values,
                          [d for d in mine if d.get("decision") == RETRACTED], accept_id not in broken and bool(head),
                          head.get("built_from"), bool(head.get("basis_decided")), initials=head.get("initials")))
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
    that Sustentra's AI read and nobody has decided yet parts the records as an accepted one does. A record that is on no
    facility is never added to one that is (its figure would be counted there), nor one with no fuel to one that has a
    fuel. Records the line plan puts on different lines are apart too (PRO-97): a total is on one line. ``items``: the
    read's."""

    if canonical_type_id not in rec.TYPES:
        return ONE
    items = rec.without_held(items, reviews)
    groups, loose = rec.records_of(items_with_added(items, reviews))
    if len(groups) < 2:
        return ONE
    sites: set[Any] = set()
    fuels: set[Any] = set()
    lines: set[Any] = set()
    on_a_site = on_none = no_fuel = False
    grouped = group_reviewed_records(document, canonical_type_id, _as_seen(items), reviews)
    # PRO-185: gas and electricity are never one total. The records of the document's own type are added up (or not) as
    # they would be alone; the other service's stand beside them
    combined = len({r.canonical_type_id for r in grouped}) > 1
    if combined:
        grouped = [r for r in grouped if r.canonical_type_id == canonical_type_id]
        if len(grouped) < 2:
            return SEPARATE
    for record in grouped:
        if loose and record.record_index is None:  # fields of the whole document: no figure of their own
            continue
        placed = placing.place(record)
        if placed.category and placed.level2:
            fuels.add((placed.category, placed.level2))
            lines.add((placed.anchor_kind, placed.anchor_id))
        elif text := _words(record.for_placement(rec.TYPES[canonical_type_id]["fuel"])):
            fuels.add(text)
        else:
            no_fuel = True
        if placed.facility is not None:
            sites.add(cl.facility_anchor_id(placed.facility))
            on_a_site = True
            continue
        on_none = True
        if any(named := tuple(_words(record.for_placement(n)) for n in ("facility_name", "service_address"))):
            sites.add(named)
    apart = len(sites) > 1 or len(fuels) > 1 or len(lines) > 1 or (on_a_site and on_none) or (bool(fuels) and no_fuel)
    return SEPARATE if apart else TOTAL


def _as_seen(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The read's items as the reviewer sees them: a value Sustentra's AI suggested is one of the document's."""

    return [{**i, "validation_flags": [f for f in i.get("validation_flags") or [] if f != AI_SUGGESTED]}
            if AI_SUGGESTED in (i.get("validation_flags") or []) else i for i in items]


def _words(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def record_name(group: list[dict[str, Any]]) -> str:
    """What a record of the read is known by: its key without its number (a re-read renumbers), else its number."""

    return next((k for i in group if (k := record_identity(record_key_of(i)))), None) or str(group[0].get("record_index"))


def built_from(canonical_type_id: str, items: list[dict[str, Any]], reviews: list[dict[str, Any]]) -> str:
    """A digest of the figures a total is built from: for each record, every value of it that the document's record can
    hold, with its unit, as it stands (the reviewer's, else the read's), and which of its two quantities counts. Of a
    record whose quantity was rejected, only what the total still takes from it (its fuel and Reference information).
    Accepting a value as it was read changes nothing here, unless another quantity then counts; a re-read or a decision
    that changes, adds or removes a value does. ``items``: the read's."""

    return _digest(sorted(map(_written, _entries(canonical_type_id, items, reviews).values())))


def _written(row: list[Any]) -> tuple[str, str]:
    """A record's entry of the digest: what it is ordered by, and its text."""

    return repr(row), json.dumps(row, ensure_ascii=False)


def _digest(written: list[tuple[str, str]]) -> str:
    text = "[" + ", ".join(t for _, t in written) + "]"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def of_type(canonical_type_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items of the records of the document's own type: every item, unless the document bills two services."""

    types = record_types(items)
    if not types:
        return items
    return [i for i in items if types.get(i.get("record_index"), canonical_type_id) == canonical_type_id]


def _entries(canonical_type_id: str, items: list[dict[str, Any]], reviews: list[dict[str, Any]]) -> dict[Any, list[Any]]:
    """What each record puts into ``built_from``, by its number (a record added by hand: its identity, as its number
    depends on how many records the read has)."""

    merged = of_type(canonical_type_id, items_with_added(rec.without_held(items, reviews), reviews))
    resolved_of = {id(i): r for i, r in zip(merged, resolve_decisions(merged, reviews))}
    names = rec.record_fields(canonical_type_id) | {BASIS_FIELD}
    of_the_figure = rec.usage_fields(canonical_type_id) | {"activity_quantity", BASIS_FIELD}
    rows: dict[Any, list[Any]] = {}
    groups, loose = rec.records_of(merged)
    swapped, turned_down = rec.counting_quantities(canonical_type_id, merged, reviews)
    for group in [*groups, loose]:
        stand = rec.standing(group, [resolved_of[id(i)] for i in group])
        index = {group[0].get("record_index")} if group and group is not loose else set()
        rejected = bool(index & turned_down)
        second = bool(index & swapped) and not rejected  # the same two quantities, and the other one counts
        figure, unit = stand.get("activity_quantity", (None, None))
        if not _plain(figure) or _plain(unit):
            stand.pop("activity_unit", None)  # the unit beside a figure that has its own: no matter
        if rejected:
            stand = {n: held for n, held in stand.items() if n not in of_the_figure}
        key = "loose" if group is loose else group[0].get("added_record") or group[0].get("record_index")
        rows[key] = [record_name(group) if group else "", rejected, second,
                     sorted([n, _plain(v), _plain(u)] for n, (v, u) in stand.items() if n in names and _plain(v))]
    return rows


def _plain(value: Any) -> str:
    """A value as text that is the same for the same figure, date or words, however it is written."""

    text = " ".join(str("" if value is None else value).split())
    if rec.ISO_DATE.match(text):
        return text[:10]
    number = to_number(value)
    return text.casefold() if number is None else repr(number)


def with_released(canonical_type_id: str, items: list[dict[str, Any]], reviews: list[dict[str, Any]],
                  state: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """``items`` with the mark of a second reading taken off the rows an accepted total was built from, when the read
    still has all of its values unchanged (PRO-137: a read without Sustentra's AI finds by its second reading what the
    AI had read). Which rows those were is told by the total's digest alone."""

    kept = rec.without_held(items, reviews)
    if len(kept) == len(items) or canonical_type_id not in rec.TYPES:
        return items
    total = next((a for a in reversed(accepts_of(reviews, state, canonical_type_id)) if a.total and a.whole), None)
    if total is None or total.built_from is None:
        return items
    trail = next((i[READ_TRAIL] for i in items if i.get(READ_TRAIL)), None)  # on every item: written down once
    asked = hashlib.sha256(json.dumps([canonical_type_id, total.built_from, without_read_trail(items), trail, reviews],
                                      default=str).encode("utf-8")).hexdigest()
    release = _RELEASED.get(asked)
    if release is None:
        release = _released_by(canonical_type_id, items, kept, reviews, total.built_from)
        if len(_RELEASED) >= 256:
            _RELEASED.clear()
        _RELEASED[asked] = release
    return _unmarked(items, release) if release else items


# ``with_released`` is asked several times for one document in one request, and the answer depends on its inputs alone.
_RELEASED: dict[str, frozenset[Any]] = {}


def _unmarked(items: list[dict[str, Any]], release: frozenset[Any]) -> list[dict[str, Any]]:
    return [{**i, "validation_flags": [f for f in i.get("validation_flags") or [] if f != ADDED_ROW]}
            if i.get("record_index") in release else i for i in items]


def _released_by(canonical_type_id: str, items: list[dict[str, Any]], kept: list[dict[str, Any]],
                 reviews: list[dict[str, Any]], wanted: str) -> frozenset[Any]:
    """The held records that, taken in, give the digest ``wanted``; empty when the kept ones give it or no choice does."""

    without = _entries(canonical_type_id, kept, reviews)
    if _digest(sorted(map(_written, without.values()))) == wanted:
        return frozenset()
    held = {i.get("record_index") for i in items} - {i.get("record_index") for i in kept}
    figures = [i.get("record_index") for i in items if i.get("record_index") in held
               and i.get("field_name") == "activity_quantity" and i.get("normalized_value") is not None]
    tries = [frozenset(held), frozenset(figures)]
    if len(figures) <= 8:  # or only some of them: every choice, the most rows first
        tries += [frozenset(c) for n in range(len(figures) - 1, 0, -1) for c in combinations(figures, n)]
    every = _entries(canonical_type_id, _unmarked(items, frozenset(held)), reviews)
    # A record's entry is the same whichever others are taken in, unless records share what a decision is matched by.
    # Then each choice is worked out whole.
    if (any(every.get(k) != row for k, row in without.items() if k not in held)
            or _shared_by_held(items, held, reviews)):
        return next((r for r in tries if built_from(canonical_type_id, _unmarked(items, r), reviews) == wanted),
                    frozenset())
    ordered = sorted([(*_written(row), k, False) for k, row in without.items()]
                     + [(*_written(row), k, True) for k, row in every.items() if k in held])
    for release in tries:
        if _digest([(by, text) for by, text, k, taken in ordered if taken == (k in release)]) == wanted:
            return release
    return frozenset()


def _shared_by_held(items: list[dict[str, Any]], held: set[Any], reviews: list[dict[str, Any]]) -> bool:
    """Whether a decision could be matched by an identity that only held records have, two of them or more: it applies
    to one taken in alone and not beside the other."""

    having: dict[str, set[Any]] = {}
    for item in items:
        if identity := record_identity(record_key_of(item)):
            having.setdefault(identity, set()).add(item.get("record_index"))
    twins = {k for k, records in having.items() if len(records) > 1 and records <= held}
    return bool(twins) and any(record_identity(record_key_of(d.get("candidate_snapshot") or d)) in twins
                               for d in reviews)


def counted(document: dict[str, Any], canonical_type_id: str, items: list[dict[str, Any]],
            reviews: Iterable[dict[str, Any]], placing: Placing, *, with_history: bool = False,
            state: dict[str, Any] | None = None) -> Counted:
    """THE answer to which records of a document count, for every reader: the recalculation and the line totals, the
    Evidence tree and its counts, the schedule, the data quality checks, accept-all, the workpaper, the request files and
    the review routes. ``items``: the latest read's; ``reviews``: the decisions that can apply to it
    (``reviews_for_latest_type``), oldest first; ``state``: see ``accepts_of``."""

    reviews = list(reviews)
    every = with_released(canonical_type_id, items, reviews, state)
    items = rec.without_held(every, reviews)
    records = group_reviewed_records(document, canonical_type_id, every, reviews, with_history)
    held = {i.get("record_index") for i in every} - {i.get("record_index") for i in items}
    accepts = accepts_of(reviews, state, canonical_type_id) if canonical_type_id in rec.TYPES else []
    if not accepts:
        return Counted(records)
    several = shape(document, canonical_type_id, items, reviews, placing)
    if several == TOTAL:
        total = next((a for a in reversed(accepts) if a.total and a.whole), None)
        stands = total is not None and total.built_from == built_from(canonical_type_id, items, reviews)
        # the other service's records count one by one, each as it was accepted, beside the total or without it
        beside = [r for r in records if record_types(items).get(r.record_index, canonical_type_id) != canonical_type_id]
        if not stands and not beside:
            return Counted(records)
        if stands and total is not None:
            own = [r for r in records if r not in beside]
            parts = [p for p in group_reviewed_records(document, canonical_type_id, _as_seen(items), reviews)
                     if p.record_index in {r.record_index for r in own}]
            out = _with_total(document, canonical_type_id, own, parts, total, with_history, held)
            _apply_typed_lines(canonical_type_id, out.records[0], total.record, placing)
            out.records.extend(beside)
            return out
    merged = items_with_added(items, reviews)
    standing: dict[Any, set[str]] = {}
    for item, resolved in zip(merged, resolve_decisions(merged, reviews)):
        if resolved.decision is not None:
            standing.setdefault(item.get("record_index"), set()).add(str(resolved.decision["review_decision_id"]))
    holding: dict[Any, Accept] = {}  # the latest on each record: every value it took still stands there
    for one in accepts:
        if one.total or not one.whole:
            continue
        taken = {str(d["review_decision_id"]) for d in one.values}
        for index, ids in standing.items():
            if taken <= ids:
                one.record_index = index
                holding[index] = one
    _place_by_typed_lines(canonical_type_id, records, accepts, merged, reviews, placing)
    return Counted(records, holding.get(rec.record_index_of(items)), accepts=list(holding.values()))


def _place_by_typed_lines(canonical_type_id: str, records: list[ReviewedRecord], accepts: list[Accept],
                          merged: list[dict[str, Any]], reviews: list[dict[str, Any]], placing: Placing) -> None:
    """What the typed facility lines of each record's Accept say, on the record its decisions stand on now (a re-read
    can renumber the records). The latest such Accept counts, also when another of its values was decided again since;
    a facility decided on the record after it is the later word, and the lines say nothing."""

    standing: dict[Any, set[str]] = {}
    facility: dict[Any, set[str]] = {}
    for item, resolved in zip(merged, resolve_decisions(merged, reviews)):
        if resolved.decision is None:
            continue
        decided = str(resolved.decision["review_decision_id"])
        standing.setdefault(item.get("record_index"), set()).add(decided)
        if item.get("field_name") == "facility_name":
            facility.setdefault(item.get("record_index"), set()).add(decided)
    latest: dict[Any, Accept] = {}
    for one in accepts:  # oldest first
        if one.total:
            continue
        taken = {str(d["review_decision_id"]) for d in one.values}
        for index, ids in standing.items():
            if taken & ids:
                latest[index] = one
    for record in records:
        found = latest.get(record.record_index)
        if found is None:
            continue
        taken = {str(d["review_decision_id"]) for d in found.values}
        if facility.get(record.record_index, set()) <= taken:
            _apply_typed_lines(record.canonical_type_id, record, found.record, placing)


def _apply_typed_lines(canonical_type_id: str, record: ReviewedRecord, accepted: dict[str, Any],
                       placing: Placing) -> None:
    """Two names are one facility when the app's own matching finds the same listed one, or they read the same."""

    if not isinstance(accepted.get("reference"), list):
        return
    names = rec.typed_facility_names(canonical_type_id, accepted)
    if not names:
        return
    mobile = canonical_type_id == MOBILE
    found = set()
    for name in names:
        site = _row_site(placing.facilities, name, None, mobile, placing.company)
        found.add(("listed", str(site.get("facilityId"))) if site is not None else ("name", _norm_text(name)))
    # every name it was accepted with keeps the other rows safe from a choice made for the whole document
    places = record.document_places
    if places is not None:
        record.document_places = DocumentPlaces((*places.pairs, *((name, None) for name in names)), mobile=mobile)
    if len(found) > 1:
        record.facility_lines_disagree = True
    elif record.best("facility_name") is None:
        record.typed_facility = names[0]


def accepts_on(accepts: Iterable[Accept], items: list[dict[str, Any]], reviews: list[dict[str, Any]],
               index: Any) -> list[Accept]:
    """Of the Accepts of a record's own values, those made on the record that is ``index`` now, or on one the read no
    longer has (nothing it accepted counts any more). One made on another record of the document is that record's: its
    values count on their own line and are not this record's to take back. ``items``: the read's.

    A value the latest read no longer has on its record is asked about again on another one (``superseded_by_reread``):
    that says where the Accept was made only when none of its values is still on a record."""

    merged = items_with_added(items, reviews)
    record_of: dict[str, set[Any]] = {}
    asked_on: dict[str, set[Any]] = {}
    for item, resolved in zip(merged, resolve_decisions(merged, reviews)):
        for decision in [*resolved.history, *([resolved.decision] if resolved.decision is not None else [])]:
            where = asked_on if decision.get("superseded_by_reread") else record_of
            where.setdefault(str(decision.get("review_decision_id")), set()).add(item.get("record_index"))
    out = []
    for one in accepts:
        ids = [str(d["review_decision_id"]) for d in one.values]
        found = {i for d in ids for i in record_of.get(d, ())} or {i for d in ids for i in asked_on.get(d, ())}
        if not one.total and (not found or index in found):
            out.append(one)
    return out


def _printed_sums(fields: dict[str, Any], parts: list[ReviewedRecord]) -> None:
    """What the document prints for the total's quantities (PRO-161): the sum of its records' as printed, where that is
    the figure that was accepted."""

    for name in ("activity_quantity", ALTERNATE_FIELD):
        total = fields.get(name)
        if total is None:
            continue
        for of in ("activity_quantity", ALTERNATE_FIELD):  # which of a bill's two counts can have changed since
            read = [p.fields.get(of) for p in parts]
            figures = [Figure(to_number(f.value if f.status in REVIEWED else f.extracted), f.unit, f.printed)
                       for f in read if f is not None]
            if len(figures) == len(parts) and total.printed is None:
                total.printed = printed_total(figures, to_number(total.value), total.unit)


def _with_total(document: dict[str, Any], canonical_type_id: str, records: list[ReviewedRecord],
                parts: list[ReviewedRecord], total: Accept, with_history: bool, held: set[Any]) -> Counted:
    waiting = [r for r in records if r.record_index in held
               or (rec.is_turned_down(r) and rec.has_another_figure(r))]
    apart = {r.record_index for r in waiting}
    parts = [p for p in parts if p.record_index not in apart]
    pairs = [(dict(d["candidate_snapshot"]), Resolution(d, history=[d])) for d in total.values]
    fields = {f.name: f for f in (reviewed_field(item, resolved, with_history) for item, resolved in pairs)}
    _printed_sums(fields, [p for p in parts if not rec.is_turned_down(p)])
    for part in parts:  # what the accepted total does not hold places none of the records it counts
        for name in PLACEMENT_FIELDS:
            if name in rec.record_fields(canonical_type_id) and name not in fields and name in part.fields:
                part.fields[name] = replace(part.fields[name], taken_out=True)
    record = ReviewedRecord(str(document.get("document_id")), document.get("file_name"), canonical_type_id, None, fields,
                            basis_decided=total.basis_decided, holds_total=True, parts=parts)
    named = (record.for_placement("facility_name"), record.for_placement("service_address"))
    record.document_places = DocumentPlaces((named,) if any(named) else (), mobile=canonical_type_id == MOBILE)
    return Counted([record, *waiting], total, frozenset(r.record_index for r in records) - apart,
                   frozenset(r.record_index for r in records if rec.is_turned_down(r)), pairs, [total])
