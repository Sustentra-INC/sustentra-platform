"""PRO-161: Step 1 and Step 2 of a stationary line in the unit its documents print.

A bill in therms is stored in MMBtu, and the line is worked in MMBtu: every operand, decision and result of the trace
stays so. This adds ``LineTrace.as_printed`` beside them, for the panel to show what Claire's sheet asks for (Step 1 the
number and unit from the document, Step 2 "therms → mmBtu · × 0.1"). By Step 1 input::

    {"activity.total": {"unit": "therms", "unit_id": "therm", "total": 43067.0, "factor": 0.1, "rows": {"<row id>": 1284.0}}}

It is there only when every record of that input is printed in one unit, the unit is not the one the line is worked in,
and the printed total converted by ``factor`` is the line's own Step 1 total, a reviewer's changes included. A record or
total a reviewer changed on the line is its own value in the printed unit, and so is a Step 2 factor a reviewer typed
(``factor`` is then theirs, from the printed unit). Where the records are printed in several units there is none and the
panel shows the line as it is worked.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services.calc_trace.decisions import DECIDED
from backend.app.services.calc_trace.model import LineTrace, TraceInput
from backend.app.services.printed_values import ROUNDED, UNIT_WORDS, same

ACTIVITY = "activity.total"


def show(trace: LineTrace, line: dict[str, Any]) -> None:
    counted = [r for r in line["step1"]["rows"] if r.get("counted_in_base") is not None]
    rows = {f"{r['document_id']}/{r['candidate_id']}": r for r in line["step1"]["rows"] if r.get("candidate_id")}
    rows.update({f"{r['document_id']}/{r.get('candidate_id') or i}": r for i, r in enumerate(counted)})  # as ``_line`` names them
    found = {name: shown for name, item in trace.inputs.items()
             if name.split("#", 1)[0] == ACTIVITY and (shown := _of(trace, name, item, rows)) is not None}
    trace.as_printed = found or None


def _of(trace: LineTrace, name: str, item: TraceInput, rows: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    side = item.recomputed
    if side is None or not item.rows or not isinstance(side.value, (int, float)) or not side.unit:
        return None
    unit = str(side.unit)
    factor = trace.inputs.get(name.replace(ACTIVITY, "unit_conversion", 1))
    typed = 1.0
    if factor is not None and factor.recomputed is not None and factor.recomputed.value != 1.0:
        if factor.recomputed.status not in DECIDED or not isinstance(factor.recomputed.value, (int, float)):
            return None
        typed = float(factor.recomputed.value)  # a reviewer's own Step 2 factor (PRO-162), kept in the line's unit
    words: dict[str, str] = {}
    for row in item.rows:
        own = rows.get(row.id)
        if own is None:
            return None
        word = str((own.get("printed") or own).get("unit") or "")
        words.setdefault(str(fuel_units.unit_named(word)), word)
    printed = next(iter(words))
    try:
        if len(words) != 1 or printed == unit or fuel_units.dimension_of(printed) != fuel_units.ENERGY:
            return None
        per = fuel_units.convert_exact(1, printed, unit)
    except fuel_units.UnitError:
        return None
    numbers: dict[str, float] = {}
    total, summed = Decimal(0), Decimal(0)
    for row in item.rows:
        own, value = rows[row.id], row.recomputed.value if row.recomputed is not None else None
        if not isinstance(value, (int, float)):
            return None
        counted = own.get("counted_in_run") if own.get("counted_in_run") is not None else own.get("counted_in_base")
        shown = own.get("printed") or own
        number = float(shown["quantity"]) if same(counted, value) else _back(value, unit, printed)
        numbers[row.id] = number
        total += _signed(number, row.operator)
        summed += _signed(value, row.operator)
    # a total a reviewer gave, not the sum of the records
    entered = (side.source is None or side.source.kind != "derived") and not same(float(summed), side.value)
    amount = _back(side.value, unit, printed) if entered else float(total)
    if abs(fuel_units.convert_exact(amount, printed, unit) - side.value) > 2 * ROUNDED * len(numbers) + 1e-9 * abs(side.value):
        return None
    word = words[printed]
    return {"unit": UNIT_WORDS.get(word, word), "unit_id": printed, "total": amount, "factor": per * typed, "rows": numbers}


def _signed(value: float, operator: str | None) -> Decimal:
    size = Decimal(str(value))
    return size if operator is None else -abs(size) if operator == "−" else abs(size)


def _back(value: float, unit: str, printed: str) -> float:
    return round(fuel_units.convert_exact(value, unit, printed), 6)
