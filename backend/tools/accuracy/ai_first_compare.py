"""Side-by-side: today's rule reader against the AI-first path, on natural gas and electricity bills, on other fuels
(propane, diesel, fuel oil: delivery tickets, invoices, fuel tables) and on fleet fuel (fuel card statements, fuel logs).

    python -m backend.tools.accuracy.ai_first_compare DOCS_DIR KEY_CSV --out DIR
        # free: the rules only; prints the plan (documents, parts, estimated cost, cap) and makes no AI call
    python -m backend.tools.accuracy.ai_first_compare DOCS_DIR KEY_CSV --out DIR --max-usd 10 --allow-paid-calls
        # paid: Sustentra's AI reads each gas and electricity bill AI-first (API key from ANTHROPIC_API_KEY or a
        # hidden prompt, never on the command line); --save-replies DIR keeps the replies for a free re-run
    python -m backend.tools.accuracy.ai_first_compare DOCS_DIR KEY_CSV --out DIR --replay DIR
        # free: answers from saved replies, no key, no network

The answer key (CSV): ``file, record_index, document_type (natural_gas | electricity | other_fuels | fleet_fuel | refrigerant: a label only),
service_period_start, service_period_end (YYYY-MM-DD), activity_quantity (as printed for that period: no thousands separator, decimal
point, no unit conversion), unit, facility_or_service_address, account_number, meter_number, notes``, and optionally ``fuel_type`` (propane, diesel, fuel_oil, kerosene...: scored when
filled, so a diesel row read as propane is wrong whatever its gallons). A fleet fuel row (document_type fleet_fuel) is
one purchase: it has ``transaction_date`` (YYYY-MM-DD, no period) and ``vehicle_or_equipment_id`` (as printed) instead of
a period, and the document has many rows, often the same day. Such a row is paired with a record by its date, vehicle
and quantity, in that order of narrowing; rows that read alike (the same date, vehicle and quantity) are
interchangeable, so they pair in order. A document with more same-day rows that read alike than that cannot be told
apart row by row: the counts stay right and no record is scored twice. A refrigerant service row (document_type
refrigerant) is one service line of one piece of equipment: ``service_date``, ``equipment_id``, ``refrigerant_type`` (the
gas, scored by the name the rules give it), ``refrigerant_added`` and ``refrigerant_recovered`` (as printed, in ``unit``:
lb, kg, oz or g; compared as the rules store a mass), paired by its date, then its equipment (never another piece), then
the gas added. In ``notes``:
"ALT ACCEPTED: <value> <unit>" is another quantity that also counts as right (a bill printing CCF and therms); a row
with no quantity whose notes start "HOLD:" means the right outcome is that the document is held, not read.

Scoring, the same for both readers: a key row is paired with a record by its period (and meter, when both give one),
or as the only row and the only record. Per field: **match**, **wrong** (another value; **silent** when the value
carries no warning a person would see), **missed** (no value, or no record). correct % = match / (match + wrong);
found % = match / (match + wrong + missed). Holds are their own category: **correct hold**, **wrong read** (values
given where the key says hold), **missed hold** (neither read nor held); a hold where the key has values is
**unneeded hold** (its cells count as missed). Per field, per document, overall, and the AI cost.

Spend: before the first call the plan is printed (documents, parts, estimated input and output tokens and USD at the
configured model's price, the hard cap and the worst case of one call). Nothing paid runs without
``--allow-paid-calls``. ``--max-usd`` is a hard cap: a call that could pass it is refused before it is made (AI-T1's
budget guard). Documents, keys, replies and results stay outside the repository (refused inside it). Only counts and
short field values are written; no document text.
"""

from __future__ import annotations

import argparse
import csv
import logging
import math
import re
import sys
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from backend.app.domain import fuel_units

MICRO = 1_000_000
DEFAULT_MAX_USD = 10.0
TYPES = {"natural_gas": "CT-S1-FUELQTY", "electricity": "CT-S2-ELEC"}
FIELDS = ("service_period_start", "service_period_end", "transaction_date", "activity_quantity",
          "facility_or_service_address", "account_number", "meter_number", "fuel_type", "vehicle_or_equipment_id",
          "service_date", "equipment_id", "refrigerant_type", "refrigerant_added", "refrigerant_recovered")
QUANTITIES = ("activity_quantity", "refrigerant_added", "refrigerant_recovered")  # what makes a record a record
MATCH, WRONG, MISSED = "match", "wrong", "missed"
CORRECT_HOLD, WRONG_READ, MISSED_HOLD, UNNEEDED_HOLD = "correct_hold", "wrong_read", "missed_hold", "unneeded_hold"
INFORMATIONAL = frozenset({"field_not_found", "unit_converted", "biofuel_blend"})
EST_OUTPUT_TOKENS_PER_PART = 2_500  # an estimate only; the cap is the hard number
VALUE_CHARS = 60
_ALT = re.compile(r"ALT ACCEPTED:\s*([-\d.,]+)\s*([A-Za-z0-9/ ]+?)\s*(?:;|$)", re.IGNORECASE)


# --- the key -------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class KeyRow:
    file: str
    record_index: str
    document_type: str
    start: str
    end: str
    quantity: Decimal | None
    unit: str
    alternates: tuple[tuple[Decimal, str], ...]
    facility: str
    account: str
    meter: str
    hold: bool
    fuel: str = ""  # the key's fuel (other_fuels rows; empty: not scored), as propane, diesel, fuel_oil, kerosene...
    date: str = ""  # a fleet fuel purchase's transaction date (empty: the row has a period)
    vehicle: str = ""  # a fleet fuel purchase's vehicle or equipment id, as printed (empty: not scored)
    service_date: str = ""  # a refrigerant service line's date (empty: the row has a period or a transaction date)
    equipment: str = ""  # a refrigerant service line's equipment id, as printed (empty: not scored)
    gas: str = ""  # a refrigerant service line's gas, as printed or as the rules name it (empty: not scored)
    added: Decimal | None = None  # the gas added, as printed, in ``unit`` (empty: not scored)
    recovered: Decimal | None = None  # the gas recovered, as printed, in ``unit`` (empty: not scored)


def _number(text: Any) -> Decimal | None:
    raw = str(text or "").strip().replace(" ", "")
    if not raw:
        return None
    if "," in raw and "." not in raw and not re.fullmatch(r"-?\d{1,3}(?:,\d{3})+", raw):
        raw = raw.replace(",", ".")  # a decimal comma
    raw = raw.replace(",", "")
    try:
        return Decimal(raw)
    except Exception:
        return None


def read_key(path: Path) -> dict[str, list[KeyRow]]:
    """The key's rows by file name, in order."""

    rows: dict[str, list[KeyRow]] = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for raw in csv.DictReader(handle):
            row = {str(k or "").strip().lower(): str(v or "").strip() for k, v in raw.items()}
            name = row.get("file", "")
            if not name:
                continue
            notes = row.get("notes", "")
            quantity = _number(row.get("activity_quantity"))
            added, recovered = _number(row.get("refrigerant_added")), _number(row.get("refrigerant_recovered"))
            alternates = tuple((n, u.strip()) for value, u in _ALT.findall(notes) if (n := _number(value)) is not None)
            rows[name].append(KeyRow(
                name, row.get("record_index", ""), row.get("document_type", "").lower(),
                row.get("service_period_start", ""), row.get("service_period_end", ""), quantity, row.get("unit", ""),
                alternates, row.get("facility_or_service_address", ""), row.get("account_number", ""),
                row.get("meter_number", ""), quantity is None and added is None and recovered is None
                and notes.upper().startswith("HOLD:"),
                row.get("fuel_type", ""), row.get("transaction_date", ""), row.get("vehicle_or_equipment_id", ""),
                row.get("service_date", ""), row.get("equipment_id", ""), row.get("refrigerant_type", ""), added,
                recovered))
    return dict(rows)


# --- what a reader gave ----------------------------------------------------------------------------------------------

@dataclass
class Reading:
    """One reader's result for one document: held or not, and its records (field -> stored item)."""

    held: bool = False
    hold_code: str = ""
    records: list[dict[str, dict[str, Any]]] = field(default_factory=list)
    error: str = ""


def reading_of(extraction_result: Mapping[str, Any] | None, *, halted: str = "", held: bool = False) -> Reading:
    records: dict[Any, dict[str, dict[str, Any]]] = {}
    for item in (extraction_result or {}).get("items") or []:
        records.setdefault(item.get("record_index"), {}).setdefault(str(item.get("field_name")), dict(item))
    useful = [r for r in records.values() if any(_value(r.get(name)) is not None for name in QUANTITIES)]
    return Reading(held=bool(halted) or held, hold_code=halted or ("ai_first_held" if held else ""), records=useful)


def _value(item: Mapping[str, Any] | None) -> Any:
    if not item:
        return None
    value = item.get("normalized_value")
    return None if value is None or (isinstance(value, str) and not value.strip()) else value


def _flagged(item: Mapping[str, Any] | None) -> bool:
    return any(str(f) not in INFORMATIONAL for f in (item or {}).get("validation_flags") or [])


@dataclass
class DocRun:
    filename: str
    canonical_type_id: str
    rules: Reading
    ai: Reading
    ai_applied: bool = False
    note: str = ""
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_microusd: int = 0
    unpriced: int = 0
    not_read: str | None = None


# --- comparing a reading with the key ---------------------------------------------------------------------------

def _code(text: Any) -> str:
    return re.sub(r"[\W_]+", "", str(text or "").casefold())


def _unit(text: Any) -> str:
    return fuel_units.canonical_unit(str(text or ""), True) or _code(text)


def quantity_matches(row: KeyRow, record: Mapping[str, Mapping[str, Any]]) -> bool:
    """The record's quantity is the key's (or an accepted alternate): as printed with its printed unit, or once the
    key's is converted to the unit the record stores."""

    item = record.get("activity_quantity")
    if item is None or row.quantity is None:
        return False
    printed = _number(item.get("raw_value"))
    printed_unit = (record.get("activity_unit") or {}).get("raw_value") or item.get("unit")
    stored, stored_unit = _number(item.get("normalized_value")), item.get("unit")
    for number, unit in ((row.quantity, row.unit), *row.alternates):
        if printed is not None and printed == number and (not unit or _unit(unit) == _unit(printed_unit)):
            return True
        if stored is not None and stored_unit and unit:
            try:
                converted = fuel_units.convert_exact(float(number), _unit(unit), _unit(stored_unit))
            except Exception:
                continue
            if math.isclose(converted, float(stored), rel_tol=1e-6, abs_tol=1e-9):
                return True
    return False


def expected_text(name: str, row: KeyRow) -> str:
    """What the key says for one field of a row ("" when it says nothing)."""

    return {"service_period_start": row.start, "service_period_end": row.end, "transaction_date": row.date,
            "account_number": row.account, "meter_number": row.meter, "facility_or_service_address": row.facility,
            "fuel_type": row.fuel, "vehicle_or_equipment_id": row.vehicle, "service_date": row.service_date,
            "equipment_id": row.equipment, "refrigerant_type": row.gas,
            "refrigerant_added": "" if row.added is None else str(row.added),
            "refrigerant_recovered": "" if row.recovered is None else str(row.recovered),
            "activity_quantity": "" if row.quantity is None else str(row.quantity)}[name]


def mass_matches(number: Decimal, unit: str, item: Mapping[str, Any]) -> bool:
    """A refrigerant amount as the key prints it (a number and its printed unit) is the item's: once the key's is stored
    as the rules store a mass (ounces are lb, grams kg), the same number in the same unit."""

    from backend.app.services.ai_first_extraction import quantity_as_refrigerant

    stored = _number(str(item.get("normalized_value"))) if item.get("normalized_value") is not None else None
    if stored is None or not item.get("unit"):
        return False
    try:
        value, stored_unit, _ = quantity_as_refrigerant(float(number), unit, {})
    except ValueError:
        return False
    return _unit(stored_unit) == _unit(item.get("unit")) and math.isclose(float(value), float(stored), rel_tol=1e-6,
                                                                            abs_tol=1e-6)


def field_outcome(name: str, row: KeyRow, record: Mapping[str, Mapping[str, Any]] | None) -> tuple[str, str, bool] | None:
    """(outcome, the reader's value, flagged) for one key cell, or None when the key leaves the cell empty."""

    expected = expected_text(name, row)
    if not expected:
        return None
    if record is None:
        return MISSED, "", False
    if name == "facility_or_service_address":
        items = [record.get("facility_name"), record.get("service_address")]
        given = [i for i in items if _value(i) is not None]
        if not given:
            return MISSED, "", False
        hit = next((i for i in given if _code(expected) and (_code(expected) in _code(_value(i))
                                                            or _code(_value(i)) in _code(expected))), None)
        shown = hit or given[0]
        return (MATCH if hit else WRONG), str(_value(shown)), _flagged(shown)
    item = record.get(name)
    if _value(item) is None:
        return MISSED, "", False
    actual = str(_value(item))
    if name in ("refrigerant_added", "refrigerant_recovered"):
        number = row.added if name == "refrigerant_added" else row.recovered
        amount = f"{actual} {(item or {}).get('unit') or ''}".strip()
        return (MATCH if number is not None and mass_matches(number, row.unit, item or {}) else WRONG), amount, _flagged(item)
    if name == "refrigerant_type":
        from backend.app.services.ai_first_extraction import refrigerant_of

        return (MATCH if _code(refrigerant_of(actual) or actual) == _code(refrigerant_of(expected) or expected)
                else WRONG), actual, _flagged(item)
    if name == "activity_quantity":
        actual = f"{item.get('raw_value')} {(record.get('activity_unit') or {}).get('raw_value') or ''}".strip()  # type: ignore[union-attr]
        return (MATCH if quantity_matches(row, record) else WRONG), actual, _flagged(item)
    if name == "fuel_type":
        from backend.app.services.ai_first_extraction import fuel_family

        return (MATCH if fuel_family(actual) == fuel_family(expected) else WRONG), actual, _flagged(item)
    if name.startswith("service_period") or name in ("transaction_date", "service_date"):
        return (MATCH if actual[:10] == expected[:10] else WRONG), actual, _flagged(item)
    return (MATCH if _code(actual) == _code(expected) else WRONG), actual, _flagged(item)


def _record_days(record: Mapping[str, Mapping[str, Any]]) -> tuple[str, str]:
    """A record's start and end day: its period, or its transaction date for both (a fuel purchase has one date)."""

    start = str(_value(record.get("service_period_start")) or _value(record.get("transaction_date"))
                or _value(record.get("service_date")) or "")[:10]
    end = str(_value(record.get("service_period_end")) or "")[:10] or (
        start if not _value(record.get("service_period_start")) else "")
    return start, end


def _vehicle(text: Any) -> str:
    from backend.app.services.ai_first_extraction import vehicle_code

    return vehicle_code(text)


def pair_rows(rows: Sequence[KeyRow], records: Sequence[Mapping[str, Mapping[str, Any]]]
              ) -> tuple[list[tuple[KeyRow, Mapping[str, Mapping[str, Any]] | None]], int]:
    """Each key row with its record (None: no record), and how many records no key row took.

    A row is paired by its day or period. A day taken by several records (a fleet fuel statement: two fill-ups on one
    day) is narrowed by the meter, then the vehicle (never a record that names another vehicle), then the quantity; of the records that still fit, the first free one is
    taken, so rows that read alike (same day, vehicle and quantity) pair in order and no record is taken twice."""

    free = list(range(len(records)))
    days = [_record_days(r) for r in records]
    out: list[tuple[KeyRow, Mapping[str, Mapping[str, Any]] | None]] = []
    for row in rows:
        day = row.date or row.service_date
        want = (row.start or day, row.end or day)
        same = [i for i in free if days[i] == want]
        if row.meter and len(same) > 1:
            same = [i for i in same if _code(_value(records[i].get("meter_number"))) == _code(row.meter)]
        if row.vehicle and row.date:  # never across a different vehicle: an error is then one error, not two
            same = [i for i in same if not _value(records[i].get("vehicle_or_equipment_id"))
                    or _vehicle(_value(records[i].get("vehicle_or_equipment_id"))) == _vehicle(row.vehicle)]
        if row.equipment and row.service_date:  # a service line: never across another piece of equipment
            same = [i for i in same if not _value(records[i].get("equipment_id"))
                    or _code(_value(records[i].get("equipment_id"))) == _code(row.equipment)]
        pick = same[0] if len(same) == 1 else None
        if len(same) > 1 and row.service_date:  # several service lines on one day: the equipment, then the gas added
            named = [i for i in same if _value(records[i].get("equipment_id"))]
            same = named or same
            if row.added is not None:
                same = [i for i in same if records[i].get("refrigerant_added") is not None
                        and mass_matches(row.added, row.unit, records[i]["refrigerant_added"])] or same
            pick = same[0]
        if len(same) > 1 and row.date:  # many purchases on one day
            named = [i for i in same if _value(records[i].get("vehicle_or_equipment_id"))]
            same = named or same  # a record naming the vehicle first, then one that names none
            by_quantity = [i for i in same if quantity_matches(row, records[i])]
            same = by_quantity or same
            pick = same[0]
        out.append((row, records[pick] if pick is not None else None))
        if pick is not None:
            free.remove(pick)
    if len(rows) == 1 and len(records) == 1 and out[0][1] is None and not (rows[0].date or rows[0].service_date):
        out, free = [(rows[0], records[0])], []  # a period read differently: still the one record (not a purchase)
    return out, len(free)


@dataclass
class Cell:
    filename: str
    reader: str
    name: str
    outcome: str
    expected: str
    actual: str
    flagged: bool


@dataclass
class Score:
    """One reader's counts: per field outcome, holds, silent wrongs, extra records."""

    fields: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    holds: Counter[str] = field(default_factory=Counter)
    silent_wrong: Counter[str] = field(default_factory=Counter)
    extra_records: int = 0

    def add(self, other: Score) -> None:
        for name, counts in other.fields.items():
            self.fields[name].update(counts)
        self.holds.update(other.holds)
        self.silent_wrong.update(other.silent_wrong)
        self.extra_records += other.extra_records

    def total(self) -> Counter[str]:
        out: Counter[str] = Counter()
        for counts in self.fields.values():
            out.update(counts)
        return out


def score_document(rows: Sequence[KeyRow], reading: Reading, filename: str, reader: str) -> tuple[Score, list[Cell]]:
    score, cells = Score(), list[Cell]()
    if any(r.hold for r in rows):
        if reading.held:
            score.holds[CORRECT_HOLD] += 1
        elif reading.records:
            score.holds[WRONG_READ] += 1
        else:
            score.holds[MISSED_HOLD] += 1
        return score, cells
    if reading.held:
        score.holds[UNNEEDED_HOLD] += 1
    records = [] if reading.held else reading.records
    pairs, extra = pair_rows(rows, records)
    score.extra_records = extra
    for row, record in pairs:
        for name in FIELDS:
            result = field_outcome(name, row, record)
            if result is None:
                continue
            outcome, actual, flagged = result
            score.fields[name][outcome] += 1
            if outcome == WRONG and not flagged:
                score.silent_wrong[name] += 1
            expected = f"{row.quantity} {row.unit}".strip() if name == "activity_quantity" else expected_text(name, row)
            cells.append(Cell(filename, reader, name, outcome, expected, actual, flagged))
    return score, cells


def pct(numerator: int, denominator: int) -> str:
    return "-" if not denominator else f"{numerator / denominator:.1%}"


def correct_pct(c: Counter[str]) -> str:
    return pct(c[MATCH], c[MATCH] + c[WRONG])


def found_pct(c: Counter[str]) -> str:
    return pct(c[MATCH], c[MATCH] + c[WRONG] + c[MISSED])


# --- the report ----------------------------------------------------------------------------------------------------

@dataclass
class Report:
    rules: Score
    ai: Score
    per_document: list[tuple[DocRun, Score, Score]]
    cells: list[Cell]
    keyed_not_found: list[str]


def compare(runs: Sequence[DocRun], key: Mapping[str, Sequence[KeyRow]]) -> Report:
    rules, ai = Score(), Score()
    per_document: list[tuple[DocRun, Score, Score]] = []
    cells: list[Cell] = []
    for run in runs:
        rows = key.get(run.filename) or []
        r_score, r_cells = score_document(rows, run.rules, run.filename, "rules")
        a_score, a_cells = score_document(rows, run.ai, run.filename, "ai_first")
        rules.add(r_score)
        ai.add(a_score)
        per_document.append((run, r_score, a_score))
        cells += r_cells + a_cells
    read = {r.filename for r in runs}
    return Report(rules, ai, per_document, cells, sorted(set(key) - read))


def render(report: Report, meta: Mapping[str, str]) -> str:
    lines = ["# Rule reader vs AI-first (natural gas, electricity and other fuels)", "",
             " ".join(f"{k}: {v}." for k, v in meta.items()), "",
             "correct % = match / (match + wrong); found % = match / (match + wrong + missed). silent wrong = a wrong "
             "value with no warning a person would see. Holds are scored on their own.", "",
             "## Overall, per field", "",
             "| field | rules correct | rules found | rules m/w/x | rules silent wrong | AI-first correct | AI-first found "
             "| AI-first m/w/x | AI-first silent wrong |", "|---|" + "---|" * 8]
    for name in (*FIELDS, "**all**"):
        rc = report.rules.total() if name == "**all**" else report.rules.fields.get(name, Counter())
        ac = report.ai.total() if name == "**all**" else report.ai.fields.get(name, Counter())
        rs = sum(report.rules.silent_wrong.values()) if name == "**all**" else report.rules.silent_wrong[name]
        as_ = sum(report.ai.silent_wrong.values()) if name == "**all**" else report.ai.silent_wrong[name]
        lines.append(f"| {name} | {correct_pct(rc)} | {found_pct(rc)} | {rc[MATCH]}/{rc[WRONG]}/{rc[MISSED]} | {rs} "
                     f"| {correct_pct(ac)} | {found_pct(ac)} | {ac[MATCH]}/{ac[WRONG]}/{ac[MISSED]} | {as_} |")
    lines += ["", "## Holds", "", "| reader | correct hold | wrong read | missed hold | unneeded hold | extra records |",
              "|---|---|---|---|---|---|"]
    for label, score in (("rules", report.rules), ("AI-first", report.ai)):
        h = score.holds
        lines.append(f"| {label} | {h[CORRECT_HOLD]} | {h[WRONG_READ]} | {h[MISSED_HOLD]} | {h[UNNEEDED_HOLD]} "
                     f"| {score.extra_records} |")
    calls = sum(d.calls for d, _, _ in report.per_document)
    cost = sum(d.cost_microusd for d, _, _ in report.per_document)
    unpriced = sum(d.unpriced for d, _, _ in report.per_document)
    lines += ["", f"AI cost: ${cost / MICRO:.4f}" + (f" (lower bound: {unpriced} calls unpriced)" if unpriced else "")
              + f", {calls} calls, {sum(d.input_tokens for d, _, _ in report.per_document):,} input and "
              f"{sum(d.output_tokens for d, _, _ in report.per_document):,} output tokens.", "",
              "## Per document", "",
              "| document | type | AI-first | rules correct | rules found | AI-first correct | AI-first found | holds "
              "(rules / AI-first) | calls | USD | note |", "|---|" + "---|" * 10]
    for run, r, a in report.per_document:
        rt, at = r.total(), a.total()
        lines.append(f"| {run.filename} | {run.canonical_type_id or '-'} | {'yes' if run.ai_applied else 'no'} "
                     f"| {correct_pct(rt)} | {found_pct(rt)} | {correct_pct(at)} | {found_pct(at)} "
                     f"| {','.join(r.holds) or '-'} / {','.join(a.holds) or '-'} | {run.calls} "
                     f"| {run.cost_microusd / MICRO:.4f} | {run.note or ('read in part' if run.not_read else '')} |")
    if report.keyed_not_found:
        lines += ["", f"Keyed files not in the folder: {len(report.keyed_not_found)}."]
    return "\n".join(lines) + "\n"


def short(value: str) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= VALUE_CHARS else text[: VALUE_CHARS - 1] + "…"


def write_outputs(out: Path, report: Report, meta: Mapping[str, str]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.md").write_text(render(report, meta), encoding="utf-8")
    with (out / "fields.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("document", "reader", "field", "outcome", "expected", "value", "flagged"))
        for c in report.cells:
            writer.writerow((c.filename, c.reader, c.name, c.outcome, short(c.expected), short(c.actual),
                             "yes" if c.flagged else ""))
    with (out / "documents.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("document", "type", "ai_first", "rules_match", "rules_wrong", "rules_missed", "ai_match",
                         "ai_wrong", "ai_missed", "rules_hold", "ai_hold", "calls", "input_tokens", "output_tokens",
                         "usd", "note"))
        for run, r, a in report.per_document:
            rt, at = r.total(), a.total()
            writer.writerow((run.filename, run.canonical_type_id, "yes" if run.ai_applied else "", rt[MATCH], rt[WRONG],
                             rt[MISSED], at[MATCH], at[WRONG], at[MISSED], ",".join(r.holds), ",".join(a.holds),
                             run.calls, run.input_tokens, run.output_tokens, f"{run.cost_microusd / MICRO:.6f}",
                             run.note))


# --- the plan (before any call) -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Plan:
    documents: int
    parts: int
    input_tokens: int
    output_tokens: int
    usd: float


def estimate(parser_outputs: Iterable[Mapping[str, Any]], settings: Any) -> Plan:
    """Parts and tokens the AI-first read of these documents would take, and the USD at the configured model's price.
    An estimate: the reply length is a guess (``EST_OUTPUT_TOKENS_PER_PART``); the cap is the hard number."""

    from backend.app.adapters.llm.pricing import price_for
    from backend.app.services import ai_first_extraction as af
    from backend.app.services import document_parts as dp
    from backend.app.services.ai_locator import row_lines

    documents = parts = tokens_in = tokens_out = 0
    max_chars = dp.part_chars(settings.ai_part_tokens, af.RESERVED_TOKENS)
    for output in parser_outputs:
        documents += 1
        for part in dp.iter_parts(row_lines(output), max_chars=max_chars, max_pages=settings.ai_window_pages):
            parts += 1
            tokens_in += sum(dp.line_cost(line) for line in part.lines) // dp.CHARS_PER_TOKEN + 1_500
            tokens_out += EST_OUTPUT_TOKENS_PER_PART
    price = price_for(settings.ai_provider, settings.ai_model, prompt_tokens=settings.ai_part_tokens)
    usd = float((Decimal(tokens_in) * price.input + Decimal(tokens_out) * price.output) / MICRO)
    return Plan(documents, parts, tokens_in, tokens_out, usd)


def plan_text(plan: Plan, max_usd: float, worst_call_usd: float) -> str:
    return (f"Sustentra's AI would read {plan.documents} documents AI-first, in {plan.parts} "
            f"parts.\n"
            f"  Estimated: {plan.input_tokens:,} input and {plan.output_tokens:,} output tokens, about "
            f"${plan.usd:.4f} at the configured model's price.\n"
            f"  Hard cap: ${max_usd:.2f}. One call can cost at most ${worst_call_usd:.4f}; a call that could pass the "
            "cap is refused before it is made.")


# --- reading documents ------------------------------------------------------------------------------------------------

def read_rules(service: Any, path: Path) -> tuple[dict[str, Any] | None, Reading, str]:
    """The pipeline with every AI hook off (the accuracy harness's): its output, the rules' reading, and the type."""

    from backend.tools.accuracy.runner import _env

    try:
        with _env(TEXTRACT_ENABLED="false"):
            out = service.process_local_document(
                str(path), engagement_id=str(uuid.uuid5(uuid.NAMESPACE_URL, "accuracy-harness")), persist_run=False,
                org_id=None)
    except Exception as exc:  # a document that crashes the reader is a miss for both readers
        return None, Reading(error=type(exc).__name__), ""
    run = out["pipeline_run"]
    halt = str((run.get("halt_reason") or {}).get("code") or "")
    return out, reading_of(out.get("extraction_result"), halted=halt), str(run.get("canonical_type_id") or "")


def read_ai_first(first: Any, ledger: Any, out: Mapping[str, Any], canonical: str, name: str) -> tuple[Reading, dict[str, Any]]:
    from backend.app.services.ai_extraction import AssistOutcome
    from backend.tools.accuracy.ai_replay import HARNESS_ORG_ID

    ledger.begin()
    rule_result = out["extraction_result"]
    outcome = first.run(parser_output=out["parser_output"], rule_result=rule_result,
                        targets=out["extraction_targets"], canonical_type_id=canonical, file_name=name,
                        org_id=HARNESS_ORG_ID, engagement_id=str(uuid.uuid5(uuid.NAMESPACE_URL, "accuracy-harness")),
                        started=None, fallback=lambda: AssistOutcome(rule_result))
    reading = reading_of(outcome.outcome.result, held=bool(outcome.held))
    cost = {"calls": ledger.calls, "input_tokens": ledger.input_tokens, "output_tokens": ledger.output_tokens,
            "cost_microusd": ledger.cost_microusd, "unpriced": ledger.unpriced, "not_read": outcome.outcome.not_read}
    return reading, cost


def switched_on() -> str:
    """The ``AI_FIRST_TYPES`` value of the run: every type, and each opt-in spec (other fuels) by its own id, which a type
    id never switches on."""

    from backend.app.services import ai_first_extraction as af

    return ",".join(dict.fromkeys([*af.SUPPORTED_TYPES, *(s.spec_id for s in af.SPECS.values() if s.opt_in)]))


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m backend.tools.accuracy.ai_first_compare", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("docs", type=Path, help="the documents folder (read in place, never copied)")
    parser.add_argument("key", type=Path, help="the answer key CSV")
    parser.add_argument("--out", type=Path, default=None,
                        help="results folder (default ~/.cache/sustentra-ai-first/<timestamp>; never inside the repo)")
    parser.add_argument("--max-usd", type=float, default=DEFAULT_MAX_USD,
                        help=f"hard cap on the AI cost of the run (default {DEFAULT_MAX_USD:g})")
    parser.add_argument("--allow-paid-calls", action="store_true",
                        help="make real, paid calls to Sustentra's AI (without it the run is free: rules only)")
    replies = parser.add_mutually_exclusive_group()
    replies.add_argument("--save-replies", type=Path, metavar="DIR",
                         help="also save the AI's replies (they quote document text: keep DIR private)")
    replies.add_argument("--replay", type=Path, metavar="DIR",
                         help="answer from replies saved with --save-replies: no key, no network, no cost")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, *, client_factory: Callable[[Any], Any] | None = None) -> int:
    """``client_factory`` (tests): builds the AI client from the run's settings instead of the real adapter."""

    args = parse_args(argv)
    from backend.app.services import ai_first_extraction as af
    from backend.app.services.ai_extraction import AiExtraction
    from backend.scripts import ai_t1_run as t1
    from backend.tools.accuracy.ai_replay import RecordingClaude, ReplayClaude
    from backend.tools.accuracy.cli import refuse_inside_repo
    from backend.tools.accuracy.independent import CountingLedger, HarnessClock
    from backend.tools.accuracy.runner import build_service

    docs, key_path = args.docs.expanduser(), args.key.expanduser()
    if not docs.is_dir() or not key_path.is_file():
        print(f"{docs} is not a folder or {key_path} is not a file", file=sys.stderr)
        return 2
    refuse_inside_repo(docs, "the documents folder")
    refuse_inside_repo(key_path, "the answer key")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir: Path = (args.out or Path.home() / ".cache" / "sustentra-ai-first" / stamp).expanduser()
    refuse_inside_repo(out_dir, "the output folder")
    for directory in (args.save_replies, args.replay):
        if directory is not None:
            refuse_inside_repo(directory.expanduser(), "the AI reply folder")
    if not (math.isfinite(args.max_usd) and args.max_usd > 0):
        print("--max-usd must be a number above 0", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.WARNING)
    for handler in logging.getLogger().handlers:
        handler.addFilter(t1.UserWording())

    key = read_key(key_path)
    present = {p.name: p for p in docs.iterdir() if p.is_file()}
    rules_service, _ = build_service(None)
    print(f"Reading {len(set(key) & set(present))} keyed documents with the rule reader (free)...", file=sys.stderr)
    rule_reads: list[tuple[str, dict[str, Any] | None, Reading, str]] = []
    for name in sorted(set(key) & set(present)):
        out, reading, canonical = read_rules(rules_service, present[name])
        rule_reads.append((name, out, reading, canonical))

    base, _ = t1.ai_settings(args.max_usd, replay=True)
    settings = base.model_copy(update={"ai_first_types": switched_on()})
    selected = [(n, o, c) for n, o, r, c in rule_reads
                if o is not None and af.wanted(settings, c, o["extraction_result"], o["parser_output"])]
    worst = t1.worst_case_call_usd(settings, out_tokens=af.MAX_OUTPUT_TOKENS)
    plan = estimate((o["parser_output"] for _, o, _ in selected), settings)
    print(plan_text(plan, args.max_usd, worst), file=sys.stderr, flush=True)

    meta = {"run": stamp, "budget": f"${args.max_usd:.2f}", "estimated": f"${plan.usd:.4f}",
            "documents read AI-first": str(len(selected))}
    guard = replay = None
    client: Any = None
    if args.replay is not None:
        replay = ReplayClaude(args.replay.expanduser(), model=settings.ai_model, provider=settings.ai_provider)
        client, meta["mode"] = replay, "replay (no calls)"
    elif args.allow_paid_calls:
        if t1.cap_too_small(args.max_usd, worst):
            print(t1.cap_too_small(args.max_usd, worst), file=sys.stderr)
            return 2
        if client_factory is not None:
            real = client_factory(settings)
        else:
            from backend.app.adapters.llm.factory import get_llm

            keyed, _ = t1.ai_settings(args.max_usd, t1.obtain_key())
            settings = keyed.model_copy(update={"ai_first_types": settings.ai_first_types})
            real = get_llm(settings)
        if real is None:
            print("no client for Sustentra's AI could be built (no key in this process)", file=sys.stderr)
            return 2
        guard = t1.BudgetGuard(real, args.max_usd, worst)
        client = RecordingClaude(guard, args.save_replies.expanduser()) if args.save_replies is not None else guard
        meta["mode"] = "paid AI calls"
    else:
        meta["mode"] = "rules only (no --allow-paid-calls: no AI call was made)"
        print("No AI call made: add --allow-paid-calls to read the bills with Sustentra's AI (paid), or --replay DIR.",
              file=sys.stderr)
    # The spend guard of production, at the budget less one worst-case call (the harness ledger keeps the run's total).
    settings = settings.model_copy(update={"ai_monthly_cap_usd": max(0.0, args.max_usd - worst),
                                           "ai_suggestions_enabled": True})
    ledger, clock = CountingLedger(), HarnessClock()
    first = af.AiFirstExtraction(AiExtraction(settings=settings, client_factory=lambda _s: client, ledger=ledger,
                                              clock=clock)) if client is not None else None
    chosen = {n for n, _, _ in selected}
    runs: list[DocRun] = []
    for name, out, reading, canonical in rule_reads:
        run = DocRun(name, canonical, reading, reading)
        if out is None:
            run.note = f"reader error {reading.error}"
        elif name not in chosen:
            run.note = "not a document of a type read AI-first (natural gas, electricity, other fuels, fleet fuel): read as today"
        elif first is not None:
            print(f"  AI-first: {name}", file=sys.stderr, flush=True)
            run.ai, cost = read_ai_first(first, ledger, out, canonical, name)
            run.ai_applied = True
            run.calls, run.input_tokens, run.output_tokens = cost["calls"], cost["input_tokens"], cost["output_tokens"]
            run.cost_microusd, run.unpriced, run.not_read = cost["cost_microusd"], cost["unpriced"], cost["not_read"]
        else:
            run.note = "AI-first not run (no --allow-paid-calls)"
        runs.append(run)
    report = compare(runs, key)
    if guard is not None:
        meta["counted against the cap"] = f"${guard.spent_micro / MICRO:.4f}"
        meta["calls refused by the budget"] = str(guard.refused)
    write_outputs(out_dir, report, meta)
    rt, at = report.rules.total(), report.ai.total()
    print(f"\nrules: correct {correct_pct(rt)}, found {found_pct(rt)}; AI-first: correct {correct_pct(at)}, "
          f"found {found_pct(at)}; holds rules {dict(report.rules.holds)}, AI-first {dict(report.ai.holds)}")
    print(f"AI cost ${sum(r.cost_microusd for r in runs) / MICRO:.4f}. Results: {out_dir}")
    if replay is not None and replay.misses:
        print(f"{len(replay.misses)} AI request(s) had no saved reply: those reads are incomplete", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
