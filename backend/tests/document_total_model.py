"""PRO-124: random sequences on one document's record, checked after every step against a simple model of what counts.

``Model`` is written from the rule, not from the code: each figure counts once (on its own when a person accepted it, or
inside the document's accepted total) or waits for review, nothing is added up across facilities or fuels (one nobody
knows is not the known one's), each calculation line shows only its own accepted values, and no warning about the
document goes away because its record was accepted. It keeps a list of what people did to each meter and works everything
out from that. ``run_sequence`` makes random moves on a
``Driver`` (the real routes: ``tests/api/test_document_total_sequences.py`` in memory,
``tests/db/test_document_total_sequences_db.py`` over HTTP on Postgres) and compares what the recalculation, the Evidence
tree, the workpaper's value list and the record say with the model after each one. Fictional data only.
"""

from __future__ import annotations

import copy
import random
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from backend.app.services.document_record import turned_over
from backend.tests.added_values_support import item

DOC = "DOC-HL"
KENT, BOISE = "Kent Cannery", "Boise Depot"
FUEL_LEVEL2 = {"natural_gas": "natural-gas", "kerosene": "kerosene"}
VALUES = ("quantity", "unit", "fuel", "rest", "second")  # of a meter; "rest": its number, place and dates
BASIS = "basis"  # which of a meter's two quantities counts, when a person accepted that too: no value of the record
FIELD = {"quantity": "activity_quantity", "second": "alternate_quantity"}
SPANS = (("2025-01-01", "2025-01-31"), ("2025-01-01", "2025-01-31"), ("2025-01-15", "2025-02-14"), ("2025-03-01", "2025-03-31"),
         ("2024-11-01", "2024-11-30"))
IN_MMBTU = {"MMBtu": 1.0, "therms": 0.1, "Therms": 0.1, "therm": 0.1, "THERM": 0.1, "mmbtu": 1.0, "MMBTU": 1.0}
TYPED_UNITS = tuple(IN_MMBTU)  # as printed on a bill or typed by a person
SETUPS: dict[str, list[dict[str, Any]]] = {
    # account 1 is always Kent's; account 2 is Kent's too, Boise's, or not listed yet
    "one": [{"facilityId": "F1", "name": KENT, "accountNumbers": ["11111111", "22222222"]}],
    "two": [{"facilityId": "F1", "name": KENT, "accountNumbers": ["11111111"]},
            {"facilityId": "F2", "name": BOISE, "accountNumbers": ["22222222"]}],
    "unlisted": [{"facilityId": "F1", "name": KENT, "accountNumbers": ["11111111"]}],
}


@dataclass(frozen=True)
class Meter:
    key: str
    quantity: float
    unit: str = "MMBtu"
    fuel: str = "natural_gas"  # "": the read found none
    account: str = "11111111"
    second: float | None = None  # the same usage printed in therms too
    basis: str = "primary"  # which of the two the read says counts
    span: tuple[str, str] = SPANS[0]
    kind: str | None = "meter"  # what the read says the key is; None: a ticket or tank number, which tells no two lines apart
    name: str = ""  # the facility's name, where the bill prints it for this meter


def items_of(meters: list[Meter], numbered: bool = True) -> list[dict[str, Any]]:
    """``numbered`` False: a bill with one record, which the read gives no number."""

    out = []
    for index, m in enumerate(meters):
        for name, value, unit in (
                ("fuel_type", m.fuel or None, None), ("activity_quantity", m.quantity, m.unit), ("activity_unit", m.unit, None),
                ("service_period_start", m.span[0], None), ("service_period_end", m.span[1], None),
                ("account_number", m.account or None, None), ("meter_number", m.key, None),
                ("facility_name", m.name or None, None), ("alternate_quantity", m.second, "therms"),
                ("quantity_basis", m.basis if m.second is not None else None, None)):
            if value is None:
                continue
            one = item(name, value, unit, record_index=index if numbered else None, document_id=DOC)
            one["record_key"] = one["source_reference"]["record_key"] = f"r{index}:{m.key}"
            one["source_reference"].update(page_number=index + 1, record_id_kind=m.kind)
            out.append(one)
    return out


def typed_values(m: Meter) -> list[dict[str, Any]]:
    """The fields of a meter a person adds by hand, as the highlighter sends them."""

    values = {"activity_quantity": m.quantity, "fuel_type": m.fuel, "service_period_start": m.span[0],
              "service_period_end": m.span[1], "account_number": m.account}
    return [{"field_name": k, "value": v, **({"unit": m.unit} if k == "activity_quantity" else {})} for k, v in values.items()]


class Driver(Protocol):
    """The document through the application. Each write answers (HTTP status, body)."""

    def show(self) -> dict[str, Any]: ...
    def save(self, record: dict[str, Any], version: str) -> tuple[int, Any]: ...
    def accept(self) -> tuple[int, Any]: ...
    def undo(self) -> tuple[int, Any]: ...
    def accept_all(self) -> tuple[int, Any]: ...
    def decide(self, one: dict[str, Any], decision: str, value: Any, unit: str | None) -> tuple[int, Any]: ...
    def accept_others(self, items: list[dict[str, Any]]) -> None: ...
    def read_again(self, items: list[dict[str, Any]]) -> None: ...
    def setup(self, facilities: list[dict[str, Any]]) -> None: ...
    def break_write(self, where: str | None) -> None:
        """The next writes fail: ``before`` the decisions are saved, ``after`` they are, or on the ``draft``; None: repaired."""

    def lines(self) -> dict[tuple[str, str], float]:
        """What the recalculation counts, in MMBtu, by (facility id, fuel folder)."""

    def tree(self) -> dict[str, int]:
        """``cl.tally`` of the document's records in the Evidence tree, and ``records``, how many there are."""

    def register(self) -> list[dict[str, Any]]:
        """The workpaper's list of values."""

    def warnings(self) -> Warnings:
        """What the page warns about."""

    def accepted_rows(self) -> dict[tuple[str, str], list[float]]:
        """The numbers in each line's Accepted values table, by (facility id, fuel folder)."""

    def add(self, values: list[dict[str, Any]]) -> tuple[int, Any]:
        """A record added by hand."""

    def remove(self, decision_id: str) -> tuple[int, Any]:
        """A value added by hand taken back."""

    def decisions(self) -> list[dict[str, Any]]:
        """Every review decision of the document, oldest first."""


@dataclass(frozen=True)
class Warnings:
    # a data quality check and a record it is about; of a possible double count, the two records: which of the checks
    # names a pair can change with the quantity that counts ("both cover 31 days", then "the same statement twice")
    findings: frozenset[tuple[Any, ...]]
    open_items: frozenset[tuple[Any, ...]]  # what keeps a category from being complete
    empty_months: frozenset[tuple[Any, ...]]  # the months of a line that no document covers
    asks_fuel: bool  # a value waits for the fuel

    @staticmethod
    def of(result: dict[str, Any], coverage: dict[str, list[dict[str, Any]]]) -> Warnings:
        """``result``: the recalculation; ``coverage``: the months of each line's schedule."""

        found = {(f["trigger"], ref["record_key"], *(f["detail"].get(k) and str(f["detail"][k]) for k in (
            "missing_months", "gaps"))) for f in result["quality_checks"] if "record_pairs" not in f for ref in f["record_refs"]}
        pairs = {f["id"]: {("same usage", *sorted(p)) for p in f["record_pairs"]}
                 for f in result["quality_checks"] if "record_pairs" in f}
        found |= {one for of in pairs.values() for one in of}
        items = {(n["kind"], str(n.get("key"))) for n in result["needs_input"] if n["kind"] in (
            "statement_total_differs", "not_on_a_line")}
        items |= {("open", *one) for n in result["needs_input"] if n["kind"] == "possible_double_count" for one in pairs[n["key"]]}
        months = {(line, m["month"]) for line, rows in coverage.items() for m in rows if m["status"] == "no_document"}
        return Warnings(frozenset(found), frozenset(items), frozenset(months),
                        any("fuel_type" in a["fields"] for a in result["awaiting_review"]))

    def gone_in(self, later: Warnings) -> list[Any]:
        return [*(self.findings - later.findings), *(self.open_items - later.open_items),
                *(self.empty_months - later.empty_months)]


@dataclass
class Entry:
    """One thing a person did to one value of a meter. ``by``: the Accept that wrote it, None for a decision made on it."""

    by: int | None
    kind: str
    value: Any
    unit: str | None
    read: tuple[Any, str | None]
    serial: int


@dataclass
class Model:
    read_meters: list[Meter]
    setup: str = "one"
    log: dict[tuple[str, str], list[Entry]] = field(default_factory=lambda: defaultdict(list))
    total: dict[str, Any] | None = None
    owns: dict[str, int] = field(default_factory=dict)  # meter -> the Accept of its own values
    added: list[tuple[Meter, list[str]]] = field(default_factory=list)  # those a person added, with their decisions' ids
    numbered: bool = True
    draft: dict[str, Any] | None = None
    serial: int = 0
    page: bool | None = None  # which quantity was in the main box of a page left open

    # --- the document as it stands ---------------------------------------------------------------------------------
    @staticmethod
    def read(m: Meter, name: str) -> tuple[Any, str | None]:
        return {"quantity": (m.quantity, m.unit), "fuel": (m.fuel, None), "unit": (m.unit, None), "rest": (m.key, None),
                "second": (m.second, "therms"), BASIS: (m.basis, None)}[name]

    @property
    def meters(self) -> list[Meter]:
        return [*self.read_meters, *(m for m, _ in self.added)]

    def has(self, m: Meter, name: str) -> bool:
        """Whether the document has this value of the meter (one a person added has no unit field beside its figure)."""

        if name in ("second", BASIS):
            return m.second is not None
        return bool(m.fuel) if name == "fuel" else name != "unit" or m in self.read_meters

    def first_is_none(self) -> bool:
        """Nothing was read under a number: the document's record has none."""

        return not self.numbered and len(self.read_meters) == 1

    def now(self, m: Meter, name: str, without_own: bool = False) -> Entry | None:
        """The last thing decided on the value that still applies: an acceptance only while the read says the same, and
        none that an Accept of the record without the value took back (``removed``)."""

        taken_back = False
        for entry in reversed(self.log[(m.key, name)]):
            if (without_own and entry.by is not None) or (entry.kind == "accepted" and entry.read != self.read(m, name)):
                continue
            if entry.kind == "removed":
                taken_back = True
            elif not taken_back or entry.kind == "rejected":
                return entry
        return None

    def value_of(self, m: Meter, name: str) -> tuple[float, str] | None:
        """One of the meter's quantities as it stands; None when a person rejected it."""

        entry = self.now(m, name)
        if entry is None:
            value, unit = self.read(m, name)
            return value, str(unit)
        return None if entry.kind == "rejected" else (entry.value, str(entry.unit))

    def counting(self, m: Meter) -> str:
        """Which of the meter's two quantities counts: the one the read says, unless a person turned that one down and
        accepted the other (or, of a bill read by its second quantity, accepted only the first). A person's choice
        stands whatever became of the two, but never picks one turned down over the other."""

        if m.second is None:
            return "quantity"
        if self.now(m, BASIS) is not None:
            return "second" if m.basis == "alternate" and self.value_of(m, "second") is not None else "quantity"
        first, second = self.now(m, "quantity"), self.now(m, "second")
        first_ok, second_ok = (e is not None and e.kind != "rejected" for e in (first, second))
        if m.basis == "alternate" and not (second is not None and second.kind == "rejected") and (second_ok or not first_ok):
            return "second"
        return "second" if first is not None and first.kind == "rejected" and second_ok else "quantity"

    def figure(self, m: Meter) -> tuple[float, str] | None:
        """The meter's figure as it stands; None when a person rejected it."""

        return self.value_of(m, self.counting(m))

    def site(self, m: Meter) -> str | None:
        return next((f["facilityId"] for f in SETUPS[self.setup] if m.name == f["name"]), None) if m.name else next(
            (f["facilityId"] for f in SETUPS[self.setup] if m.account in f["accountNumbers"]), None)

    def is_total(self) -> bool:
        """Several meters on one place (or none of them placed) and one fuel."""

        return len(self.meters) > 1 and len({self.site(m) for m in self.meters}) == 1 and len({m.fuel for m in self.meters}) == 1

    def built(self) -> list[Any]:
        return sorted(((m.key, self.figure(m), *(self.value_of(m, n) if self.figure(m) is not None else None
                                                 for n in ("quantity", "second")), m.fuel, m.account)
                       for m in self.meters), key=repr)

    def waits_beside(self, m: Meter) -> bool:
        """A meter whose figure was turned down and whose other quantity was not: no total holds that one."""

        return m.second is not None and self.figure(m) is None and self.value_of(m, "second") is not None

    def total_stands(self) -> bool:
        return self.total is not None and self.is_total() and self.total["built"] == self.built()

    def own_holds(self, m: Meter | None = None) -> bool:
        """The Accept of a meter's own values (the first one's) still stands on every value it took."""

        m = m or self.meters[0]
        by = self.owns.get(m.key)
        if by is None or self.is_total():
            return False
        took = [n for n in VALUES if any(e.by == by and e.kind != "removed" for e in self.log[(m.key, n)])]
        return all((e := self.now(m, n)) is not None and e.by == by for n in took)

    def replaceable(self) -> list[str]:
        """The meters whose own Accept a new Accept (or an edit) takes back: the first, and those no longer in the read."""

        others = {m.key for m in self.meters[1:]}
        return [] if self.is_total() else [k for k in self.owns if k not in others]

    def undoable(self) -> bool:
        return self.total is not None or bool(self.owns if self.is_total() else self.replaceable())

    def accepted_rows(self) -> dict[tuple[str, str], list[float]]:
        """What each line's Accepted values table shows: the values of the Accepts that stand, each on its own line."""

        out: dict[tuple[str, str], list[float]] = defaultdict(list)
        held = [(self.meters[0], self.total["value"])] if self.total_stands() and self.total is not None else [
            # (the first quantity turned down and the second counting: the row has the second alone)
            (m, (self.value_of(m, "quantity") or self.value_of(m, "second"))[0]) for m in self.meters  # type: ignore[index]
            if self.own_holds(m) and self.figure(m) is not None]  # nothing counting, no row
        for m, value in held:
            if site := self.site(m):
                out[(site, FUEL_LEVEL2[m.fuel])].append(value)
        return dict(out)

    def base(self) -> tuple[float | None, str | None]:
        """The figure the document gives its record: the meters added up, or the first one's own."""

        found = [f for m in self.meters if (f := self.figure(m)) is not None] if self.is_total() else [
            f for f in [self.value_of(self.meters[0], "quantity")] if f is not None]
        if not found or len({IN_MMBTU[u] for _, u in found}) > 1:  # one unit, however it is spelled
            return None, None
        return round(sum(v for v, _ in found), 6), found[0][1]

    def rests_on(self, names: tuple[str, ...]) -> list[Any]:
        """What the record's values rest on: another answer later means the document changed under a saved record."""

        total = self.is_total()
        out: list[Any] = [total]
        if total and "quantity" in names and "second" not in names:  # either of the two can be the one that is added up
            names = (*names, "second", BASIS)
        for m in self.meters if total else self.meters[:1]:
            for name in names:
                if not self.has(m, name) or (name == "second" and total and self.figure(m) is None) or (name == BASIS and not total):
                    continue
                entry = self.now(m, name, without_own=not total)
                if name == "unit" and (entry is None or (total and self.figure(m) is None)):
                    continue  # a unit nobody decided is the quantity's own, and that of a figure turned down is no matter
                out.append((name, self.read(m, name) if entry is None else entry.serial))
        return [total, *sorted(out[1:], key=repr)]

    def draft_is_old(self) -> bool:
        return self.draft is not None and (self.draft["all"] != self.rests_on((*VALUES, BASIS)) or not self.draft_is_of_these())

    def keys(self) -> list[str]:
        return sorted(m.key for m in (self.meters if self.is_total() else self.meters[:1]))

    def draft_is_of_these(self) -> bool:
        """The saved record is of the same meters (a document's only record is the same one whatever it is called)."""

        assert self.draft is not None
        return self.draft["total"] == self.is_total() and (
            self.draft["keys"] == self.keys() or (self.draft["alone"] and len(self.meters) == 1))

    def shown(self) -> tuple[float | None, str | None]:
        if self.total_stands():
            assert self.total is not None
            return self.total["value"], self.total["unit"]
        if self.own_holds():
            entry = self.now(self.meters[0], "quantity")
            assert entry is not None
            return entry.value, entry.unit
        if self.draft is None or not self.draft_is_of_these():
            return self.base()
        value, unit = self.draft["value"]
        figure, own_unit = (self.draft[k] != self.rests_on((k,)) for k in ("quantity", "unit"))
        if self.is_total():
            return self.base() if figure or own_unit else (value, unit)
        first = self.meters[0]
        if figure:
            value, unit = self.base()[0], self.base()[1] or unit
        if own_unit:  # a person decided the unit on its own since: the record takes it
            entry = self.now(first, "unit", without_own=True)
            unit = first.unit if entry is None else str(entry.value)
        return value, unit

    def turned(self) -> bool:
        """One meter's own record with its second quantity counting has that one in the main box (PRO-131): the one that
        counts once the record is accepted, which is the one counting now while an Accept stands. A total is added up
        with the counting quantity first."""

        if self.is_total() or not self.meters:
            return False
        first = self.meters[0]
        if self.own_holds() or self.now(first, BASIS) is not None:
            return self.counting(first) == "second"
        if not self.shown_second():  # Accept writes no second quantity: none other can count
            return False
        # Accept accepts both: the read's choice then stands; a first quantity with no figure stays turned down
        return first.basis == "alternate" or self.shown()[0] is None

    def shown_second(self) -> bool:
        """Whether the first meter's own record holds its second quantity. One saved or accepted without it (it was turned
        down then) stays without it until something is decided on that value."""

        first = self.meters[0]
        if first.second is None:
            return False
        if self.own_holds():
            return any(e.by == self.owns[first.key] and e.kind != "removed" for e in self.log[(first.key, "second")])
        if self.draft is None or not self.draft_is_of_these() or self.draft["second"] != self.rests_on(("second",)):
            return self.value_of(first, "second") is not None
        return bool(self.draft["has_second"])

    def expected_lines(self) -> dict[tuple[str, str], float]:
        out: dict[tuple[str, str], float] = defaultdict(float)
        if self.total_stands():
            assert self.total is not None
            site = self.site(self.meters[0])
            if site:
                out[(site, FUEL_LEVEL2[self.meters[0].fuel])] += self.total["value"] * IN_MMBTU[self.total["unit"]]
            return dict(out)
        for m in self.meters:
            if self.counts_alone(m) and (site := self.site(m)):
                value, unit = self.figure(m) or (0.0, "MMBtu")
                out[(site, FUEL_LEVEL2[m.fuel])] += value * IN_MMBTU[unit]
        return dict(out)

    def counts_alone(self, m: Meter) -> bool:
        return self.figure(m) is not None and all(self.now(m, n) is not None for n in (self.counting(m), "fuel", "rest"))

    # --- what people do --------------------------------------------------------------------------------------------
    def note(self, m: Meter, name: str, kind: str, value: Any = None, unit: str | None = None, by: int | None = None) -> None:
        self.serial += 1
        read = self.read(m, name)
        if kind == "accepted":
            value, unit = read
        self.log[(m.key, name)].append(Entry(by, kind, value, unit, read, self.serial))

    def drop_own(self, keys: list[str]) -> None:
        for (key, _), entries in self.log.items():
            if key in keys:
                entries[:] = [e for e in entries if e.by is None]
        for key in keys:
            self.owns.pop(key, None)

    def keep_draft(self, value: tuple[float | None, str | None], has_second: bool) -> None:
        self.draft = {"value": value, "has_second": has_second, "total": self.is_total(), "all": self.rests_on((*VALUES, BASIS)),
                      "keys": self.keys(), "alone": len(self.meters) == 1,
                      **{k: self.rests_on((k,)) for k in ("quantity", "unit", "second")}}

    def take_back_replaced(self) -> bool:
        """What an edit or a new Accept takes back: the total, and the first meter's Accept while that is the record.
        Another meter's own Accept stays: it counts on its own line."""

        found = self.total is not None or bool(self.replaceable())
        self.total = None
        self.drop_own(self.replaceable())
        return found

    def take_back_edited(self, by_values: bool, value: float | None, unit: str | None) -> None:
        """What an edit of an accepted record takes back: its Accept, and every accept or correction on the same values,
        under that Accept or (the record read as accepted by its values) with none; and then any accept or correction of
        a quantity the edited box no longer says (``value``, ``unit``), on the meters the record is of, under a total or
        accepted one at a time before any Accept. A rejection stays, and so does a meter a person added."""

        edited = {*self.replaceable(), *([self.meters[0].key] if by_values else [])}
        self.take_back_replaced()
        for (key, name), entries in self.log.items():
            if key in edited and name != BASIS:  # which quantity counts is a choice, not one of the record's values
                entries[:] = [e for e in entries if e.kind == "rejected"]
        self.take_back_unsaid(value, unit)

    def take_back_unsaid(self, value: float | None, unit: str | None) -> None:
        total = self.is_total()
        while True:
            meters = [m for m in (self.meters if total else self.meters[:1])
                      if m in self.read_meters and not (total and self.waits_beside(m))]
            figure, said = self.base()
            if not total and said is None:
                said = self.meters[0].unit
            number_differs = figure != value and not (figure is not None and value is not None and close(figure, value))
            unit_differs = said != unit and not (total and figure is None and value is None)
            if not number_differs and not unit_differs:
                return
            names = ["quantity", "second"] if number_differs or total else ["quantity"]
            if unit_differs or total:
                names += ["unit", *(["quantity", "second"] if "second" not in names else [])]
            found = False
            for m in meters:
                for name in dict.fromkeys(names):
                    entry = self.now(m, name)
                    if entry is not None and entry.kind != "rejected":
                        self.log[(m.key, name)].remove(entry)
                        found = True
            self.owns = {k: by for k, by in self.owns.items()
                         if any(e.by == by for n in VALUES for e in self.log[(k, n)])}
            if not found:
                return

    def accepted(self, value: float, unit: str) -> None:
        has_second = self.shown_second()
        self.take_back_replaced()
        if self.is_total():
            self.total = {"value": value, "unit": unit, "built": self.built()}
            return
        self.serial += 1
        by, first = self.serial, self.meters[0]
        self.owns[first.key] = by
        if value is None and unit == "None":  # no figure in the first quantity's box: its unit is still the read's
            unit = first.unit
        read = self.read(first, "quantity")
        same = value == read[0] and str(unit).casefold() == str(read[1]).casefold()  # the same words, whatever their case
        if value is not None:  # turned down, with the second quantity counting: the rejection stands
            self.note(first, "quantity", "accepted" if same else "edited", value, unit, by)
            said = self.log[(first.key, "quantity")]
            said[-1] = replace(said[-1], unit=unit)  # the record keeps the unit as typed
        self.note(first, "unit", "accepted" if str(unit).casefold() == first.unit.casefold() else "edited", unit, by=by)
        self.note(first, "fuel", "accepted", by=by)
        self.note(first, "rest", "accepted", by=by)
        if first.second is not None:
            self.note(first, "second", "accepted" if has_second else "removed", by=by)


def counted_lines(result: dict[str, Any]) -> dict[tuple[str, str], float]:
    """What the recalculation's calculation lines count, in MMBtu, by (facility id, fuel folder)."""

    units = {"MMBtu": 1.0, "therm": 0.1}
    return {(str(line["facility_id"]), str(line["level2_key"])): sum(
        r["counted_quantity"] * units[r["unit"]] for r in line["step1"]["rows"])
        for line in result["calculation_lines"] if (line.get("step1") or {}).get("rows")}


def schedules(tree: Any, engagement: dict[str, Any], decisions: dict[str, Any],
              result: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """(line, its schedule) for each of the recalculation's calculation lines. ``tree``: the Evidence tree service."""

    loaded = tree.load(engagement, lambda record: True, decisions)
    return [(line, tree.schedule(engagement, lambda record: True, line["key"], decisions, loaded=loaded, recalculation=result))
            for line in result["calculation_lines"]]


def overrides(model: Any, m: Meter) -> bool:
    """Whether the read's choice is the quantity turned down while the other one was accepted: Accept all leaves it."""

    picked, other = ("second", "quantity") if m.basis == "alternate" else ("quantity", "second")
    taken = model.now(m, other)
    return model.value_of(m, picked) is None and taken is not None and taken.kind != "rejected"


def accepted_numbers(found: list[tuple[dict[str, Any], dict[str, Any]]]) -> dict[tuple[str, str], list[float]]:
    return {(str(line["facility_id"]), str(line["level2_key"])): [
        float(r["activity_quantity"][0]["number"]) for r in s["accepted_values"]["rows"]] for line, s in found}


def close(a: float | None, b: float | None) -> bool:
    return a is b if a is None or b is None else abs(a - b) < 1e-6


def check(model: Model, driver: Driver, where: str) -> None:
    lines, expected = driver.lines(), model.expected_lines()
    assert {k for k, v in lines.items() if v} == {k for k, v in expected.items() if v} \
        and all(close(lines.get(k, 0), v) for k, v in expected.items()), f"{where}: counted {lines}, expected {expected}"
    shown = driver.show()
    assert (shown["accepted"] is not None) == (model.total_stands() or model.own_holds()), f"{where}: accepted"
    assert shown["can_undo_accept"] == model.undoable(), f"{where}: can undo"
    numbered = len(model.meters) - model.first_is_none()
    beside = [m for m in model.meters if model.waits_beside(m)] if model.total_stands() else []
    unnumbered = model.first_is_none() and model.meters[0] in beside
    assert len(shown["counted_in_total"]) == (numbered - len(beside) + unnumbered if model.total_stands() else 0), where
    rows, wanted = driver.accepted_rows(), model.accepted_rows()
    assert {k: sorted(v) for k, v in rows.items() if v} == {k: sorted(v) for k, v in wanted.items()}, \
        f"{where}: the Accepted values show {rows}, not {wanted}"
    value, unit = model.shown()
    if not model.is_total():
        assert shown["second_in_main"] == model.turned(), f"{where}: which quantity is in the main box"
    shown["record"] = turned_over(shown["record"]) if model.turned() else shown["record"]
    pair = shown["record"]["quantity"]
    assert close(pair["number"], value) and (value is None or pair["unit"] == unit), f"{where}: shows {pair}, not {value} {unit}"
    if not model.is_total():
        assert (shown["record"]["quantity_second"] is not None) == model.shown_second(), f"{where}: the second quantity"
    # never silently dropped: a figure that does not count is a record of the tree, with something to review or turned down
    tree = driver.tree()
    # (a meter with no fuel waits for one: the open question says so)
    alone = sum(model.counts_alone(m) or model.figure(m) is None or not m.fuel for m in model.meters)
    if model.total_stands():
        assert tree["records"] == 1 + len(beside), f"{where}: {tree}"
        to_decide = any(model.has(m, n) and model.now(m, n) is None for m in beside for n in (*VALUES, BASIS))
        assert (tree["to_review"] > 0) == to_decide, f"{where}: {tree}"
    else:
        assert tree["records"] == len(model.meters) and (tree["to_review"] > 0 or alone == len(model.meters)), f"{where}: {tree}"
    register = driver.register()
    listed = [v for v in register if v["field"] == "Activity quantity"]
    inside = [v for v in listed if v["decision"] == "Counted in the document's total"]
    decided = [v for v in listed if v["decision"] in ("accepted", "edited")]
    if model.total_stands():
        turned_down = [v for v in listed if v["decision"] == "rejected"]
        assert len(decided) == 1 and close(float(decided[0]["reviewed_value"]), value), where
        assert len(turned_down) == sum(model.value_of(m, "quantity") is None for m in model.meters), where
        assert len(inside) == len(model.meters) - len(turned_down), where
        # no value of a meter that was turned down is said to be in the total
        said = [v for v in register if v["field"] == "Alternate quantity" and v["decision"] == "Counted in the document's total"]
        assert len(said) == sum(m.second is not None and model.figure(m) is not None and model.value_of(m, "second") is not None
                                for m in model.meters), where
    else:
        assert not inside and len(decided) == sum(
            (e := model.now(m, "quantity")) is not None and e.kind != "rejected" for m in model.meters), where


def run_sequence(driver: Driver, seed: int, steps: int, faults: bool = True) -> list[str]:
    """One random sequence; answers the moves made (for the message of a failure and to count what was covered)."""

    rng = random.Random(seed)
    numbers = iter(range(1, 10_000))

    made: list[Meter] = []
    twice = rng.random() < 0.3  # bills that print the usage in two units, and a reviewer who turns the first one down

    def new_meter(plain: bool = False) -> Meter:
        printed_again = [m for m in made if "-" in m.key and m.key.replace("-", "") not in {x.key for x in made}]
        if not plain and printed_again and rng.random() < 0.15:  # the same statement, the number written another way
            again = rng.choice(printed_again)
            made.append(replace(again, key=again.key.replace("-", "")))
            return made[-1]
        meter = one_meter(plain)
        made.append(meter)
        return meter

    def one_meter(plain: bool) -> Meter:
        meter = Meter(f"GM-{next(numbers)}", rng.choice([100.1, 50.2, 7, 60, 33.3, 0]),
                      account=rng.choice(["11111111"] * 2 + ["22222222"]), span=rng.choice(SPANS))
        if plain:
            return replace(meter, quantity=rng.choice([11.5, 22.25]))
        return replace(
            meter, fuel="" if rng.random() < 0.06 else "natural_gas", kind=None if rng.random() < 0.4 else "meter",
            quantity=100.1 if rng.random() < 0.3 else meter.quantity,
            **({"unit": "MMBtu", "second": rng.choice([410, 1001.5]), "basis": rng.choice(["primary", "alternate"])}
               if rng.random() < (0.8 if twice else 0.25) else {}),
            **({"name": KENT, "account": ""} if rng.random() < 0.1 else {}))

    model = Model([new_meter() for _ in range(rng.choice([1, 2, 2, 3]))], "one" if twice else rng.choice(["one", "one", "two", "unlisted"]),
                  numbered=rng.random() < 0.7)
    gone: list[Meter] = []
    driver.setup(SETUPS[model.setup])
    driver.read_again(items_of(model.read_meters, not model.first_is_none()))
    moves = ["accept"] * 6 + ["save", "type", "type", "undo", "undo", "undo", "accept_all", "accept_meter", "edit_meter", "reject_meter",
                              "accept_second", "reject_second", "add_by_hand", "remove_added", "old_page", "old_page",
                              "read_adds", "read_changes", "read_removes", "read_fuel", "read_unit", "read_order", "setup", "setup"]
    if twice:
        moves += [*["reject_meter"] * 3, *["accept"] * 6, "accept_second", "reject_second", "accept_all"]
    done: list[str] = []
    check(model, driver, f"seed {seed} at the start")
    for step in range(steps):
        move = rng.choice(moves)
        fault = rng.choice(["before", "after", "draft"]) if faults and rng.random() < 0.15 else None
        done.append(move if fault is None else f"{move}/{fault}")
        where = f"seed {seed} step {step} after {' '.join(done)}"
        driver.break_write(fault)
        try:
            _make(move, fault, model, driver, rng, new_meter, gone, where, done)
        finally:
            driver.break_write(None)
        check(model, driver, where)
    return done


def _make(move: str, fault: str | None, model: Model, driver: Driver, rng: random.Random, new_meter: Any,
          gone: list[Meter], where: str, done: list[str]) -> None:
    lost = fault in ("before", "after")  # the write of decisions fails; ``after``: once it is saved
    if move in ("save", "type"):
        shown = driver.show()
        record, (value, unit), has_second = shown["record"], model.shown(), model.shown_second()
        turned = model.turned()
        record = turned_over(record) if turned else record  # the model keeps each quantity where the read has it
        record["description"] = f"note {len(done)}"
        if move == "type":
            value, unit = rng.choice([155, 12.5, 100.1, 150.3]), rng.choice([unit or "MMBtu", *TYPED_UNITS])
            record["quantity"] = {**record["quantity"], "number": value, "unit": unit}
        by_values = shown.get("accepted_by_values") is not None
        trial = copy.deepcopy(model)
        trial.take_back_edited(by_values, value, unit)
        takes_back = by_values or model.total is not None or bool(model.replaceable()) or any(
            len(entries) != len(model.log.get(key, ())) for key, entries in trial.log.items())
        sent = {**(turned_over(record) if turned else record), "second_in_main": shown["second_in_main"]}
        status, body = driver.save(sent, shown["version"])
        if takes_back and lost:
            assert status == 503, (where, body)
            if fault == "after":
                model.take_back_edited(by_values, value, unit)
            return
        model.take_back_edited(by_values, value, unit)
        if fault == "draft":
            assert status == 503, (where, body)
            return
        assert status == 200, (where, body)
        model.keep_draft((value, unit), has_second)
    elif move == "old_page":  # a page opened some steps ago and not read again since
        shown = driver.show()
        if model.page is None or model.page == shown["second_in_main"]:
            model.page = shown["second_in_main"]
            return
        # its boxes are the other way round: what is typed in one would be saved as the other quantity
        record = turned_over(shown["record"])
        record["quantity"] = {**record["quantity"], "number": 77.7, "unit": record["quantity"]["unit"] or "MMBtu"}
        status, body = driver.save({**record, "second_in_main": model.page}, shown["version"])
        assert status == 409 and body["detail"] == "record_out_of_date", (where, body)
        model.page = None
    elif move == "accept":
        held = model.total_stands() or model.own_holds()
        (value, unit), has_second = model.shown(), model.shown_second()
        stale_accept = not held and (model.total is not None or bool(model.replaceable()))
        old = not held and (model.draft_is_old() if model.draft is not None else stale_accept)
        moved = old and model.draft is not None and not close(model.draft["value"][0], value)
        before, main = driver.warnings(), driver.show()["record"]["quantity"]
        status, body = driver.accept()
        if held:
            assert status == 200, (where, body)
            return
        if old and (moved or status == 409 or (fault == "draft" and status == 503)):
            if fault == "draft":
                assert status == 503, (where, body)
                return
            assert status == 409 and body["detail"] == "record_out_of_date" and body["fields"], (where, body)
            done[-1] += ":409"
            model.keep_draft((value, unit), has_second)
            return
        # with every meter turned down there is no period to fill in either, unless the saved record has one
        no_period = model.is_total() and not any(model.figure(m) for m in model.meters) and status == 422
        no_fuel = not model.meters[0].fuel
        # the main box is the counting quantity's (PRO-131): with the second one counting, the first is not required
        empty = value is None and not model.turned()
        if empty or no_period or no_fuel:
            missing = "fuel" if no_fuel else "quantity.number" if empty else "period_start"
            assert status == 422 and missing in body["missing"], (where, body)
            done[-1] += ":422"
            return
        if lost:
            assert status == 503, (where, body)
            if fault == "after":
                model.accepted(value, str(unit))
            return
        assert status == 200 and body["accepted"], (where, body)
        # what the main box showed before Accept is what it holds, and counts, after it
        after = driver.show()["record"]["quantity"]
        same = main["number"] is None or (after["number"] is not None and close(float(after["number"]), float(main["number"])))
        assert same and after["unit"] == main["unit"], \
            f"{where}: the main box was {main}, after Accept {after}"
        # a figure the reviewer changed is another figure; of a total, what its records say is still what is checked
        as_read = model.is_total() or close(value, model.base()[0])
        turned_down = any(model.figure(m) is None for m in model.meters)
        model.accepted(value, str(unit))
        gone_now = before.gone_in(driver.warnings()) if as_read else []
        if turned_down:  # a rejected figure covers no month; once Accept counts one, its month is covered again
            gone_now = [g for g in gone_now if g[0] != "missing_month"]
        assert not gone_now, f"{where}: accepting took away {gone_now}"
        done[-1] += ":total" if model.total else ":own"
    elif move == "undo":
        status, body = driver.undo()
        if not model.undoable():
            assert status == 409 and body["detail"] == "not_accepted", (where, body)
            return
        if fault == "before":
            assert status == 503, (where, body)
            return
        if not model.take_back_replaced():
            model.drop_own(list(model.owns))
        if fault == "after":
            assert status == 503, (where, body)
            return
        if model.draft_is_old():
            if fault == "draft" and status == 503:
                return
            model.keep_draft(model.shown(), model.shown_second())
        assert status == 200, (where, body)
    elif move == "accept_all":
        status, body = driver.accept_all()
        waiting = [
            (m, n) for m in model.meters if not model.total_stands() or model.waits_beside(m) for n in (*VALUES, BASIS) if model.has(m, n) and model.now(m, n) is None
            and not (n == BASIS and overrides(model, m))]
        if lost:
            assert status == 503, (where, body)
        else:
            assert status == 200, (where, body)
        if fault != "before":
            for m, name in waiting:
                model.note(m, name, "accepted")
    elif move in ("accept_meter", "edit_meter", "reject_meter", "accept_second", "reject_second"):
        name = "second" if move.endswith("second") else "quantity"
        having = [i for i, one in enumerate(model.read_meters) if model.has(one, name)]
        if not having:
            return
        index = rng.choice(having)
        m = model.read_meters[index]
        numbered = not model.first_is_none()
        items = [i for i in items_of(model.read_meters, numbered) if i["record_index"] == (index if numbered else None)]
        quantity = next(i for i in items if i["field_name"] == FIELD[name])
        kind = {"accept": "accepted", "edit": "edited", "reject": "rejected"}[move.split("_")[0]]
        typed = rng.choice([155, 61.5]) if kind == "edited" else None
        inside = model.total_stands() and not model.waits_beside(m)
        status, body = driver.decide(quantity, kind, typed, m.unit if typed else None)
        if inside and not (fault == "before" and status == 503):  # a value inside an accepted total is not decided on its own
            assert status == 409 and body["detail"]["code"] == "counted_in_total", (where, body)
            return
        if lost:
            assert status == 503, (where, body)
        else:
            assert status == 200, (where, body)
        if fault != "before":
            model.note(m, name, kind, typed, m.unit if typed else None)
        if not lost and kind != "rejected" and name == "quantity":
            driver.accept_others([i for i in items if i["field_name"] not in (*FIELD.values(), "quantity_basis")])
            for other in ("unit", "fuel", "rest"):
                if model.has(m, other):
                    model.note(m, other, "accepted")
    elif move == "add_by_hand":
        if len(model.added) == 2:
            return
        meter = new_meter(plain=True)
        status, body = driver.add(typed_values(meter))
        if lost:
            assert status == 503, (where, body)
            if fault == "before":
                return
        else:
            assert status == 200, (where, body)
        ids = [str(d["review_decision_id"]) for d in driver.decisions() if d.get("added_by_reviewer")]
        model.added.append((meter, ids[-len(typed_values(meter)):]))
        for name in ("quantity", "fuel", "rest"):
            model.note(meter, name, "edited", *model.read(meter, name))
    elif move == "remove_added":
        if not model.added:
            return
        at = rng.randrange(len(model.added))
        inside = model.total_stands()
        driver.break_write(None)  # one request for each of its values: all of them here
        for decision_id in model.added[at][1]:  # (one a person added has one quantity: never beside a total)
            status, body = driver.remove(decision_id)
            if inside:
                assert status == 409 and body["detail"]["code"] == "counted_in_total", (where, body)
                return
            assert status == 200, (where, body)
        model.added.pop(at)
    elif move == "setup":
        model.setup = rng.choice([s for s in SETUPS if s != model.setup])
        driver.setup(SETUPS[model.setup])
    else:
        meters = model.read_meters
        at = rng.randrange(len(meters))
        m = meters[at]
        if move == "read_adds" and len(meters) < 4:
            back = gone.pop() if gone and rng.random() < 0.4 else new_meter()
            meters.insert(rng.randrange(len(meters) + 1), back)
        elif move == "read_removes" and len(meters) > 1:
            gone.append(meters.pop(at))
        elif move == "read_changes":
            meters[at] = replace(m, quantity=rng.choice([60, 41.7, 100.1]))
        elif move == "read_fuel":
            meters[at] = replace(m, fuel=rng.choice(["natural_gas", "natural_gas", "kerosene", ""]))
        elif move == "read_unit":
            meters[at] = replace(m, unit=rng.choice(["MMBtu", "MMBtu", "therms"]))
        elif move == "read_order":
            rng.shuffle(meters)
        driver.read_again(items_of(meters, not model.first_is_none()))
