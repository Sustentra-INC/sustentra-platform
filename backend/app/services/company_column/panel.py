"""The company side of a stationary line's panel, from the company's workbook (Claire's panel spec, columns G and H).

``fill`` puts the values the company column holds (``column.company_values``) on the ``company`` side of the trace's
blocks: Step 2, Step 3 per gas, Results per gas and the Total, each with the cell it was read from. It restates what
the workbook says and works nothing out:

* a mass and a CO2e are shown in the panel's own unit (mt, mtCO2e: the spec's fixed units), whatever the workbook prints
  them in; the cell they link to keeps its own;
* on a line whose consolidated share is 100% the CO2e before the share is the total after it, so a workbook that states
  one without saying which gives the Total. On any other share it is not said, and the Total is empty;
* a value the workbook does not state is empty (``value`` null). Sustentra's own factor, GWP, share or conversion is never
  put there, and a missing company result is never calculated from the ones beside it;
* a value a reviewer accepted or edited is shown as decided, one only located as read, a rejected one not at all;
* the activity typed in Setup (or confirmed from the workbook) that the trace already shows in Step 1 stays there;
* a difference is on a result only: ``recomputed − company`` in the recomputed unit, and only where the two units measure
  the same thing. A line that mixes units or fuels keeps Steps 2 and 3 empty: the workbook's figures are the whole line's.

Display only: the recomputed side, the line's figures and every total are read, never changed. Works on the JSON-ready
trace and returns a copy.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services.calc_trace import ops
from backend.app.services.calc_trace._line import normalise_unit
from backend.app.services.company_column import column
from backend.app.services.company_column import values as cv

_DECIDED = ("accepted", "edited")
_OWN_UNIT = "t"


def stated(value: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """What one company value says: ``{value, unit, source}``, or None when the workbook has none (or it was rejected)."""

    if not value:
        return None
    if value.get("status") in _DECIDED:
        number, unit, source = value.get("value"), value.get("unit"), value.get("source")
        if source is None:
            decision = value.get("decision") or {}
            source = {"kind": "entered", "by": str(decision.get("by") or ""), "at": str(decision.get("at") or ""),
                      "reason": str(decision.get("reason") or "")}
    elif value.get("status") == "suggested":
        suggestion = value.get("suggestion") or {}
        number, unit, source = suggestion.get("value"), suggestion.get("unit"), suggestion.get("source")
    else:
        return None
    if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number):
        return None
    out = {"value": float(number), "unit": unit, "source": source}
    if value.get("status") == "edited":
        was = value.get("suggestion") or {}
        if (was.get("value"), was.get("unit")) != (number, unit):
            out["own"] = True  # the reviewer's figure, not the workbook's: the workbook's results were not worked from it
    return out


def _shown_unit(unit: Any, column_unit: str | None) -> str | None:
    """A unit that is the column's under another name ("mt", "tonnes", "tCO2e") as the column writes it; any other as
    the workbook has it (an activity in therms stays in therms)."""

    if not isinstance(unit, str) or not unit.strip():
        return None
    if column_unit is not None and column._converted(1.0, unit, column_unit) == 1.0:  # noqa: SLF001 - the one conversion
        return column_unit
    return normalise_unit(unit)


def _operand(name: str, found: Mapping[str, Any] | None, column_unit: str | None = None, **more: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"column": name, "value": None, **more}
    if found is None:
        return out
    value, unit = found["value"], found["unit"]
    if column_unit in (_OWN_UNIT, "t CO2e"):  # a fixed unit
        fixed = column._converted(value, unit, column_unit)  # noqa: SLF001 - the one conversion
        value, unit = (value, unit) if fixed is None else (fixed, column_unit)
    if name == "share":  # the panel's share operand is a fraction, whatever the workbook writes
        value, unit = (value if unit == "fraction" else value / 100.0), None
    out["value"] = value
    shown = _shown_unit(unit, column_unit)
    if shown is not None:
        out["unit"] = shown
    if found["source"] is not None:
        out["source"] = dict(found["source"])
    if found.get("own"):
        out["_own"] = True  # taken off again by ``_put``
    return out


def _put(block: dict[str, Any] | None, terms: list[dict[str, Any]], result: dict[str, Any], op: str = "×") -> None:
    """The company's working on ``block``, when the workbook states any of it, and the result's difference."""

    changed = [bool(o.pop("_own", False)) for o in (*terms, result)]
    if block is None or all(o["value"] is None for o in (*terms, result)):
        return
    if any(changed) and not _multiplies_out(terms, result):
        # never an equation that is false: the workbook's result goes, or beside a typed result the workbook's terms
        for o in ([result] if not changed[-1] else [t for t, mine in zip(terms, changed, strict=False) if not mine]):
            for key in ("unit", "source"):
                o.pop(key, None)
            o["value"] = None
    block["company"] = {"terms": [{"op": op if i else None, "operand": o} for i, o in enumerate(terms)],
                        "result": result}
    _difference((block.get("recomputed") or {}).get("result"), result)


# what a rate's numerator is in the unit of the result (t for a mass, MMBtu for energy)
_SCALE = {"t": 1.0, "t CO2e": 1.0, "kg": 0.001, "g": 1e-6, "lb": 0.00045359237, "MMBtu": 1.0, "Btu": 1e-6}


def _multiplies_out(terms: list[dict[str, Any]], result: Mapping[str, Any]) -> bool:
    """Whether the company's row is true as written. A row with a factor or result missing states no equation."""

    given = [t for t in terms if t["column"] != "conversion"]  # no cell of a workbook: always empty
    if result["value"] is None or not given or any(t["value"] is None for t in given):
        return True
    product, counted_in = 1.0, None
    for term in given:
        unit = normalise_unit(term["unit"]) if isinstance(term.get("unit"), str) else ""
        if "/" in unit:
            numerator, per = unit.split("/", 1)
            if numerator not in _SCALE or (counted_in is not None and numerator != "t CO2e"
                                           and fuel_units.canonical_unit(per) != counted_in):
                return False
            product *= term["value"] * _SCALE[numerator]
            counted_in = fuel_units.canonical_unit(numerator)
        else:
            product *= term["value"]
            counted_in = fuel_units.canonical_unit(unit) or counted_in
    return math.isclose(product, result["value"], rel_tol=1e-6)


def _difference(mine: dict[str, Any] | None, theirs: Mapping[str, Any]) -> None:
    if mine is None or isinstance(mine.get("value"), bool) or not isinstance(mine.get("value"), (int, float)):
        return
    judged = column.compare(theirs.get("value"), theirs.get("unit"), [(mine["value"], mine.get("unit"))], 0.0)
    difference = judged["difference"] if judged is not None else None
    if difference is None or not math.isfinite(difference):
        return
    mine["difference"], mine["differs"] = difference, ops.differs(difference, float(mine["value"]))


def pair_records(trace: Mapping[str, Any], values: Iterable[dict[str, Any]]) -> None:
    """Which of Step 1's records each activity record of the workbook stands beside (``row_id``): the one for the **same
    period**, when one record on each side is for it. Never by position. A record with no period, or of a period no
    single bill is for, has no ``row_id`` and is shown on a row of its own."""

    bills: dict[tuple[str, str], list[str]] = {}
    for key, item in (trace.get("inputs") or {}).items():
        if key.split("#", 1)[0] != "activity.total":
            continue
        for row in item.get("rows") or []:
            span = _span_of_row(row.get("period"))
            if span is not None and row["id"] not in bills.setdefault(span, []):
                bills[span].append(str(row["id"]))
    mine: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for value in values:
        period = value.get("period") or {}
        if str(value.get("id")).startswith("activity.record.") and period.get("start") and period.get("end"):
            mine.setdefault((period["start"], period["end"]), []).append(value)
    for span, records in mine.items():
        if len(records) == 1 and len(bills.get(span, [])) == 1:
            records[0]["row_id"] = bills[span][0]


def _span_of_row(text: Any) -> tuple[str, str] | None:
    """A Step 1 record's "MM/DD/YY – MM/DD/YY" (or one date) as ISO dates."""

    days = str(text or "").split(" – ")
    try:
        iso = [datetime.strptime(d, "%m/%d/%y").date().isoformat() for d in days]
    except ValueError:
        return None
    return iso[0], iso[-1]


def heat_contents(found: Mapping[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [v for k, v in found.items() if k.startswith("hhv.")]


def _heat_content(given: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The line's heat content: the one the workbook gives. Records with different ones have no single value to show."""

    if not given or any((v["value"], v["unit"]) != (given[0]["value"], given[0]["unit"]) for v in given):
        return None
    return given[0]


def _per(unit: Any) -> str | None:
    """What a rate is per: "kg/MMBtu" -> "MMBtu"."""

    return normalise_unit(unit).split("/", 1)[1] if isinstance(unit, str) and "/" in normalise_unit(unit) else None


def used_activity(found: Mapping[str, dict[str, Any]]) -> dict[str, Any] | None:
    """The activity data the company's factor (or heat content) multiplies, as a cell of its workbook: the converted one, or
    the total itself where the rate is per the unit the total is in. A quantity of energy beside a heat content is
    fuel x heat content, not a unit conversion, so it is not that activity."""

    total, heats = found.get("activity.total"), heat_contents(found)
    if not heats and "activity.converted" in found:
        return found["activity.converted"]
    if total is None or not isinstance(total["unit"], str):
        return None
    rates = heats or [v for k, v in found.items() if k.startswith("ef.")]
    unit = normalise_unit(total["unit"])
    return total if rates and all(_per(r["unit"]) == unit for r in rates) else None


def fill(trace: Mapping[str, Any], values: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """The trace with the company side of its boxes as the workbook states it."""

    out: dict[str, Any] = copy.deepcopy(dict(trace))
    values = list(values)
    found = {str(v.get("id")): s for v in values if (s := stated(v)) is not None}
    if not found:
        return out
    blocks: dict[str, dict[str, Any]] = {str(b["id"]): b for s in out.get("steps") or [] for b in s.get("blocks") or []}
    if not any("#" in block_id for block_id in blocks):
        _activity(blocks, found)
        _emissions(blocks, found)
    _results(out, blocks, found, any(v.get("id") == "total" and v.get("status") == "rejected" for v in values),
             any(v.get("id") == "share" and v.get("ambiguous") for v in values))
    return out


def _activity(blocks: Mapping[str, dict[str, Any]], found: Mapping[str, dict[str, Any]]) -> None:
    step1 = blocks.get("activity")
    if step1 is not None and step1.get("company") is None and "activity.total" in found:
        total = _operand("activity", found["activity.total"], _unit_of(step1, "activity"))
        _put(step1, [dict(total)], total)
    given = found.get("activity.total")
    own = (((step1 or {}).get("company") or {}).get("result"))  # typed in Setup, where the workbook has none
    activity = _operand("activity", given) if given is not None else (
        {k: own[k] for k in ("column", "value", "unit") if k in own} if own else _operand("activity", None))
    conversion = blocks.get("conversion")
    _put(conversion, [activity, _operand("factor", found.get("unit_conversion"))],
         _operand("converted", used_activity(found), _unit_of(conversion, "converted")))


def _unit_of(block: Mapping[str, Any] | None, name: str) -> str | None:
    return next((c.get("unit") for c in (block or {}).get("columns") or [] if c.get("key") == name), None)


def _emissions(blocks: Mapping[str, dict[str, Any]], found: Mapping[str, dict[str, Any]]) -> None:
    heats = heat_contents(found)
    for gas in cv.GASES:
        carbon = found.get("carbon_content") if gas == "CO2" and "ef.CO2" not in found else None
        mass = found.get(f"mass.{gas}")
        terms = [_operand("activity", used_activity(found))]
        if carbon is not None:  # Eq. 3: the carbon content stands where the others have a factor
            terms += [_operand("cc", carbon), _operand("co2_per_c", None)]
        else:
            terms += [_operand("hhv", _heat_content(heats))] if heats else []
            terms += [_operand("ef", found.get(f"ef.{gas}"))]
        _put(blocks.get(f"emissions.{gas}"), [*terms, _operand("conversion", None)], _operand("mass", mass, _OWN_UNIT))
        _put(blocks.get(f"gwp.{gas}"), [_operand("mass", mass, _OWN_UNIT), _operand("gwp", found.get(f"gwp.{gas}"))],
             _operand("co2e", found.get(f"co2e.{gas}"), "t CO2e"))


def _share_of(blocks: Mapping[str, dict[str, Any]], stated_share: Mapping[str, Any] | None) -> float | None:
    """The line's consolidated share as a fraction, where the workbook's and the line's own do not say different things."""

    terms = ((blocks.get("results.total") or {}).get("recomputed") or {}).get("terms") or []
    own = next((t["operand"].get("value") for t in terms if t["operand"].get("column") == "share"), None)
    theirs = None if stated_share is None else _operand("share", stated_share)["value"]
    shares = {float(s) for s in (own, theirs) if isinstance(s, (int, float)) and not isinstance(s, bool)}
    return next(iter(shares)) if len(shares) == 1 else None


def _results(out: dict[str, Any], blocks: Mapping[str, dict[str, Any]], found: Mapping[str, dict[str, Any]],
             refused: bool = False, share_unsaid: bool = False) -> None:
    """``refused``: a reviewer rejected the workbook's total, so nothing else stands in for it. ``share_unsaid``: the
    workbook has a share that cannot be read, so what is before it is not known to be the total."""

    share = found.get("share")
    for gas in cv.GASES:
        biogenic = blocks.get(f"results.gas.{gas}.biogenic")
        kind = "biogenic" if biogenic is not None else "mass"  # a biogenic fuel's CO2 mass is reported apart
        _put(biogenic or blocks.get(f"results.gas.{gas}.mass"),
             [_operand(kind, found.get(f"mass.{gas}"), _OWN_UNIT), _operand("share", share)],
             _operand(f"{kind}_share", found.get(f"mass_share.{gas}"), _OWN_UNIT))
        # the workbook's mtCO2e per gas after the share is not a value the company column reads: empty, never worked out
        _put(blocks.get(f"results.gas.{gas}.co2e"),
             [_operand("co2e", found.get(f"co2e.{gas}"), "t CO2e"), _operand("share", share)],
             _operand("co2e_share", None))
    total = found.get("total")
    if total is None and not refused and not (share is None and share_unsaid) and _share_of(blocks, share) == 1.0:
        total = found.get("sum_co2e")
    _put(blocks.get("results.sum"), [_operand("co2e", None)], _operand("sum", found.get("sum_co2e"), "t CO2e"))
    _put(blocks.get("results.total"), [_operand("sum", found.get("sum_co2e"), "t CO2e"), _operand("share", share)],
         _operand("total", total, "t CO2e"))
    gases = blocks.get("results.gas_total")
    if gases is not None and total is not None:
        refs = [t["operand"].get("step_ref") for t in (gases.get("recomputed") or {}).get("terms") or []]
        _put(gases, [_operand("co2e_share", None, **({"step_ref": ref} if ref else {})) for ref in refs or [None]],
             _operand("total", total, "t CO2e"), "+")
    result = out.get("result")
    if not isinstance(result, dict) or total is None:
        return
    in_t = column._converted(total["value"], total["unit"], "t CO2e")  # noqa: SLF001 - as the comparisons convert
    if in_t is None:
        return
    result["company"] = in_t
    mine_total = result.get("recomputed")
    result["difference"] = mine_total - in_t if isinstance(mine_total, (int, float)) else None
