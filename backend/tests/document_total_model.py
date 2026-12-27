"""PRO-124: random sequences on one document's record, checked after every step against a simple model of what counts.

``Model`` is written from the rule, not from the code: each figure counts once (on its own when a person accepted it, or
inside the document's accepted total) or waits for review, and nothing is added up across facilities or fuels. It keeps
a list of what people did to each meter and works everything out from that. ``run_sequence`` makes random moves on a
``Driver`` (the real routes: ``tests/api/test_document_total_sequences.py`` in memory,
``tests/db/test_document_total_sequences_db.py`` over HTTP on Postgres) and compares what the recalculation, the Evidence
tree, the workpaper's value list and the record say with the model after each one. Fictional data only.
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from backend.tests.added_values_support import item

DOC = "DOC-HL"
KENT, BOISE = "Kent Cannery", "Boise Depot"
FUEL_LEVEL2 = {"natural_gas": "natural-gas", "kerosene": "kerosene"}
VALUES = ("quantity", "unit", "fuel", "rest")  # of a meter; "rest": its number and dates
IN_MMBTU = {"MMBtu": 1.0, "therms": 0.1}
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
    fuel: str = "natural_gas"
    account: str = "11111111"


def items_of(meters: list[Meter]) -> list[dict[str, Any]]:
    out = []
    for index, m in enumerate(meters):
        for name, value, unit in (
                ("fuel_type", m.fuel, None), ("activity_quantity", m.quantity, m.unit), ("activity_unit", m.unit, None),
                ("service_period_start", "2025-01-01", None), ("service_period_end", "2025-01-31", None),
                ("account_number", m.account, None), ("meter_number", m.key, None)):
            one = item(name, value, unit, record_index=index, document_id=DOC)
            one["record_key"] = one["source_reference"]["record_key"] = f"r{index}:{m.key}"
            out.append(one)
    return out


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
    meters: list[Meter]
    setup: str = "one"
    log: dict[tuple[str, str], list[Entry]] = field(default_factory=lambda: defaultdict(list))
    total: dict[str, Any] | None = None
    own: int | None = None  # the Accept of the first meter's own values
    draft: dict[str, Any] | None = None
    serial: int = 0

    # --- the document as it stands ---------------------------------------------------------------------------------
    @staticmethod
    def read(m: Meter, name: str) -> tuple[Any, str | None]:
        return {"quantity": (m.quantity, m.unit), "fuel": (m.fuel, None), "unit": (m.unit, None), "rest": (m.key, None)}[name]

    def now(self, m: Meter, name: str, without_own: bool = False) -> Entry | None:
        """The last thing decided on the value that still applies: an acceptance only while the read says the same."""

        for entry in reversed(self.log[(m.key, name)]):
            if (without_own and entry.by is not None) or (entry.kind == "accepted" and entry.read != self.read(m, name)):
                continue
            return entry
        return None

    def figure(self, m: Meter) -> tuple[float, str] | None:
        """The meter's figure as it stands; None when a person rejected it."""

        entry = self.now(m, "quantity")
        if entry is None:
            return m.quantity, m.unit
        return None if entry.kind == "rejected" else (entry.value, str(entry.unit))

    def site(self, m: Meter) -> str | None:
        return next((f["facilityId"] for f in SETUPS[self.setup] if m.account in f["accountNumbers"]), None)

    def is_total(self) -> bool:
        """Several meters on one place (or none of them placed) and one fuel."""

        return len(self.meters) > 1 and len({self.site(m) for m in self.meters}) == 1 and len({m.fuel for m in self.meters}) == 1

    def built(self) -> list[Any]:
        return sorted(((m.key, self.figure(m), m.fuel, m.account) for m in self.meters), key=repr)

    def total_stands(self) -> bool:
        return self.total is not None and self.is_total() and self.total["built"] == self.built()

    def own_holds(self) -> bool:
        if self.own is None or self.is_total():
            return False
        return all((e := self.now(self.meters[0], n)) is not None and e.by == self.own for n in VALUES)

    def base(self) -> tuple[float | None, str | None]:
        """The figure the document gives its record: the meters added up, or the first one's own."""

        found = [f for m in (self.meters if self.is_total() else self.meters[:1]) if (f := self.figure(m)) is not None]
        if not found or len({u for _, u in found}) > 1:
            return None, None
        return round(sum(v for v, _ in found), 6), found[0][1]

    def rests_on(self, names: tuple[str, ...]) -> list[Any]:
        """What the record's values rest on: another answer later means the document changed under a saved record."""

        total = self.is_total()
        out: list[Any] = [total]
        for m in self.meters if total else self.meters[:1]:
            for name in names:
                entry = self.now(m, name, without_own=not total)
                if name == "unit" and (entry is None or (total and self.figure(m) is None)):
                    continue  # a unit nobody decided is the quantity's own, and that of a figure turned down is no matter
                out.append((name, self.read(m, name) if entry is None else entry.serial))
        return [total, *sorted(out[1:], key=repr)]

    def draft_is_old(self) -> bool:
        return self.draft is not None and (self.draft["all"] != self.rests_on(VALUES) or not self.draft_is_of_these())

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
        return self.figure(m) is not None and all(self.now(m, n) is not None for n in ("quantity", "fuel", "rest"))

    # --- what people do --------------------------------------------------------------------------------------------
    def note(self, m: Meter, name: str, kind: str, value: Any = None, unit: str | None = None, by: int | None = None) -> None:
        self.serial += 1
        read = self.read(m, name)
        if kind == "accepted":
            value, unit = read
        self.log[(m.key, name)].append(Entry(by, kind, value, unit, read, self.serial))

    def drop_own(self) -> None:
        for entries in self.log.values():
            entries[:] = [e for e in entries if e.by is None]
        self.own = None

    def keep_draft(self, value: tuple[float | None, str | None]) -> None:
        self.draft = {"value": value, "total": self.is_total(), "all": self.rests_on(VALUES),
                      "keys": self.keys(), "alone": len(self.meters) == 1,
                      **{k: self.rests_on((k,)) for k in ("quantity", "unit")}}

    def take_back_replaced(self) -> bool:
        """What an edit or a new Accept takes back: the total, and the first meter's Accept while that is the record."""

        found = self.total is not None or (self.own is not None and not self.is_total())
        self.total = None
        if not self.is_total():
            self.drop_own()
        return found

    def accepted(self, value: float, unit: str) -> None:
        self.take_back_replaced()
        if self.is_total():
            self.total = {"value": value, "unit": unit, "built": self.built()}
            return
        self.serial += 1
        self.own, first = self.serial, self.meters[0]
        same = (value, unit) == self.read(first, "quantity")
        self.note(first, "quantity", "accepted" if same else "edited", value, unit, self.own)
        self.note(first, "unit", "accepted" if unit == first.unit else "edited", unit, by=self.own)
        self.note(first, "fuel", "accepted", by=self.own)
        self.note(first, "rest", "accepted", by=self.own)


def counted_lines(result: dict[str, Any]) -> dict[tuple[str, str], float]:
    """What the recalculation's calculation lines count, in MMBtu, by (facility id, fuel folder)."""

    units = {"MMBtu": 1.0, "therm": 0.1}
    return {(str(line["facility_id"]), str(line["level2_key"])): sum(
        r["counted_quantity"] * units[r["unit"]] for r in line["step1"]["rows"])
        for line in result["calculation_lines"] if (line.get("step1") or {}).get("rows")}


def close(a: float | None, b: float | None) -> bool:
    return a is b if a is None or b is None else abs(a - b) < 1e-6


def check(model: Model, driver: Driver, where: str) -> None:
    lines, expected = driver.lines(), model.expected_lines()
    assert {k for k, v in lines.items() if v} == {k for k, v in expected.items() if v} \
        and all(close(lines.get(k, 0), v) for k, v in expected.items()), f"{where}: counted {lines}, expected {expected}"
    shown = driver.show()
    assert (shown["accepted"] is not None) == (model.total_stands() or model.own_holds()), f"{where}: accepted"
    assert shown["can_undo_accept"] == (model.total is not None or model.own is not None), f"{where}: can undo"
    assert shown["counted_in_total"] == (list(range(len(model.meters))) if model.total_stands() else []), where
    value, unit = model.shown()
    pair = shown["record"]["quantity"]
    assert close(pair["number"], value) and (value is None or pair["unit"] == unit), f"{where}: shows {pair}, not {value} {unit}"
    # never silently dropped: a figure that does not count is a record of the tree, with something to review or turned down
    tree = driver.tree()
    alone = sum(model.counts_alone(m) or model.figure(m) is None for m in model.meters)
    if model.total_stands():
        assert tree["records"] == 1 and tree["to_review"] == 0, f"{where}: {tree}"
    else:
        assert tree["records"] == len(model.meters) and (tree["to_review"] > 0 or alone == len(model.meters)), f"{where}: {tree}"
    listed = [v for v in driver.register() if v["field"] == "Activity quantity"]
    inside = [v for v in listed if v["decision"] == "Counted in the document's total"]
    decided = [v for v in listed if v["decision"] in ("accepted", "edited")]
    if model.total_stands():
        assert len(inside) == len(model.meters) and len(decided) == 1 and close(float(decided[0]["reviewed_value"]), value), where
    else:
        assert not inside and len(decided) == sum(
            (e := model.now(m, "quantity")) is not None and e.kind != "rejected" for m in model.meters), where


def run_sequence(driver: Driver, seed: int, steps: int, faults: bool = True) -> list[str]:
    """One random sequence; answers the moves made (for the message of a failure and to count what was covered)."""

    rng = random.Random(seed)
    numbers = iter(range(1, 10_000))

    def new_meter() -> Meter:
        return Meter(f"GM-{next(numbers)}", rng.choice([100.1, 50.2, 7, 60, 33.3, 0]), account=rng.choice(["11111111"] * 2 + ["22222222"]))

    model = Model([new_meter() for _ in range(rng.choice([1, 2, 2, 3]))], rng.choice(["one", "one", "two", "unlisted"]))
    gone: list[Meter] = []
    driver.setup(SETUPS[model.setup])
    driver.read_again(items_of(model.meters))
    moves = ["accept"] * 6 + ["save", "type", "type", "undo", "undo", "undo", "accept_all", "accept_meter", "edit_meter", "reject_meter",
                              "read_adds", "read_changes", "read_removes", "read_fuel", "read_unit", "setup", "setup"]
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
        record, (value, unit) = shown["record"], model.shown()
        record["description"] = f"note {len(done)}"
        if move == "type":
            value, unit = rng.choice([155, 12.5, 100.1, 150.3]), unit or "MMBtu"
            record["quantity"] = {**record["quantity"], "number": value, "unit": unit}
        takes_back = model.total is not None or (model.own is not None and not model.is_total())
        status, body = driver.save(record, shown["version"])
        if takes_back and lost:
            assert status == 503, (where, body)
            if fault == "after":
                model.take_back_replaced()
            return
        model.take_back_replaced()
        if fault == "draft":
            assert status == 503, (where, body)
            return
        assert status == 200, (where, body)
        model.keep_draft((value, unit))
    elif move == "accept":
        held = model.total_stands() or model.own_holds()
        value, unit = model.shown()
        stale_accept = not held and (model.total is not None or (model.own is not None and not model.is_total()))
        old = not held and (model.draft_is_old() if model.draft is not None else stale_accept)
        moved = old and model.draft is not None and not close(model.draft["value"][0], value)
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
            model.keep_draft((value, unit))
            return
        # with every meter turned down there is no period to fill in either, unless the saved record has one
        no_period = model.is_total() and not any(model.figure(m) for m in model.meters) and status == 422
        if value is None or no_period:
            assert status == 422 and ("quantity.number" if value is None else "period_start") in body["missing"], (where, body)
            done[-1] += ":422"
            return
        if lost:
            assert status == 503, (where, body)
            if fault == "after":
                model.accepted(value, str(unit))
            return
        assert status == 200 and body["accepted"], (where, body)
        model.accepted(value, str(unit))
        done[-1] += ":total" if model.total else ":own"
    elif move == "undo":
        status, body = driver.undo()
        if model.total is None and model.own is None:
            assert status == 409 and body["detail"] == "not_accepted", (where, body)
            return
        if fault == "before":
            assert status == 503, (where, body)
            return
        if not model.take_back_replaced():
            model.drop_own()
        if fault == "after":
            assert status == 503, (where, body)
            return
        if model.draft_is_old():
            if fault == "draft" and status == 503:
                return
            model.keep_draft(model.shown())
        assert status == 200, (where, body)
    elif move == "accept_all":
        status, body = driver.accept_all()
        waiting = [] if model.total_stands() else [
            (m, n) for m in model.meters for n in VALUES if model.now(m, n) is None]
        if lost:
            assert status == 503, (where, body)
        else:
            assert status == 200, (where, body)
        if fault != "before":
            for m, name in waiting:
                model.note(m, name, "accepted")
    elif move in ("accept_meter", "edit_meter", "reject_meter"):
        index = rng.randrange(len(model.meters))
        m = model.meters[index]
        items = [i for i in items_of(model.meters) if i["record_index"] == index]
        quantity = next(i for i in items if i["field_name"] == "activity_quantity")
        kind = {"accept_meter": "accepted", "edit_meter": "edited", "reject_meter": "rejected"}[move]
        typed = rng.choice([155, 61.5]) if kind == "edited" else None
        inside = model.total_stands()
        status, body = driver.decide(quantity, kind, typed, m.unit if typed else None)
        if inside and not (fault == "before" and status == 503):  # a value inside an accepted total is not decided on its own
            assert status == 409 and body["detail"]["code"] == "counted_in_total", (where, body)
            return
        if lost:
            assert status == 503, (where, body)
        else:
            assert status == 200, (where, body)
        if fault != "before":
            model.note(m, "quantity", kind, typed, m.unit if typed else None)
        if not lost and kind != "rejected":
            driver.accept_others([i for i in items if i is not quantity])
            for name in ("unit", "fuel", "rest"):
                model.note(m, name, "accepted")
    elif move == "setup":
        model.setup = rng.choice([s for s in SETUPS if s != model.setup])
        driver.setup(SETUPS[model.setup])
    else:
        at = rng.randrange(len(model.meters))
        m = model.meters[at]
        if move == "read_adds" and len(model.meters) < 4:
            back = gone.pop() if gone and rng.random() < 0.4 else new_meter()
            model.meters.insert(rng.randrange(len(model.meters) + 1), back)
        elif move == "read_removes" and len(model.meters) > 1:
            gone.append(model.meters.pop(at))
        elif move == "read_changes":
            model.meters[at] = replace(m, quantity=rng.choice([60, 41.7, 100.1]))
        elif move == "read_fuel":
            model.meters[at] = replace(m, fuel=rng.choice(["natural_gas", "natural_gas", "kerosene"]))
        elif move == "read_unit":
            model.meters[at] = replace(m, unit=rng.choice(["MMBtu", "MMBtu", "therms"]))
        driver.read_again(items_of(model.meters))
