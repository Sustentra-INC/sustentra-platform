"""The company column as the panel shows it, and the reviewer's moves on it (``docs/company-column.md`` 4 to 7).

Stored add-only in the calculation-line decision store (``calc_line_review``, kind ``calc_line``), as events with
``target: "company"``, read apart from the reviewers' decisions on the line. The recalculation takes two things from them:
a line's company figures (``company_side``) and the company's method, whose accepted heat content moves the line (``method``):

* ``company|located|``: one per line (and one under ``values.ENGAGEMENT_KEY``) per locate run that changed it: the
  workbook, when, and per value id the suggestion (``Found.suggestion``), what was not found and what was ambiguous;
* ``company|<value id>|company``: the reviewer's decisions on one value, in the review-field record shape.

``company_values`` builds the ``CompanyValue`` list of a line from those records and the line's trace (the recomputed
value each confirmed one is compared with); ``decide`` makes a reviewer's move. Pure: the caller reads and writes,
and re-reads the cell for the cell check (``cell_value``).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services import emissions_calculator as calc
from backend.app.services import review_field
from backend.app.services.calculation_lines import fuel_of_key, is_steam_key
from backend.app.services.calc_trace import ops
from backend.app.services.company_column import values as cv
from backend.app.services.company_column.grid import number_of, parse_a1
from backend.app.services.company_column.rules import norm
from backend.app.services.request_service import Actor
from backend.app.services.review_field import ReviewConflict, ReviewInvalid

TARGET = "company"
LOCATED = "located"
LOCATED_STREAM = f"{TARGET}|{LOCATED}|"
ACTIONS = ("accept", "edit", "reject", "revert")
EXTRAS = ("reason", "unit", "document_id", "sheet", "cell", "kind")  # what a revert restores beyond status and value
WORKBOOK_CELL, ENTERED = "workbook_cell", "entered"
MAX_TEXT = 200
MAX_NUMBER = 1e15
MAX_ALSO_IN = 10
READER = 8  # 8: no figure stated in thousands or millions is taken for plain units; 7: a heat content is a higher one only where its header or row says so, or nothing says lower; a line with records takes its total from their tab only; a number with no certain unit is left empty. An older read is redone
HEAT_READER = 7  # the first whose higher heating values can be relied on: no method is read from an older read
SUPERSEDED = "superseded_lower"  # on a ``hhv.<n>`` record whose cell now reads as a lower value: not used, not shown
MAX_RECORDS = 40  # records (and heat contents) kept per line; a longer list is cut and says so


def stream(value_id: str) -> str:
    return f"{TARGET}|{value_id}|{TARGET}"


# --- what a locate run stores ---------------------------------------------------------------------------------------
def located_record(found: cv.LineLocated, *, document_id: str, file_name: str | None, at: str,
                   by: Mapping[str, str], ai: str, read_in_part: bool, level: str) -> dict[str, Any]:
    kept: dict[str, Any] = {}
    cut = False
    for value_id, item in sorted(found.found.items(), key=lambda kv: cv.order_key(kv[0])):
        number = value_id.rsplit(".", 1)[-1]
        if number.isdigit() and int(number) > MAX_RECORDS:
            cut = True
            continue
        suggestion = item.suggestion(document_id, file_name, at)
        also = suggestion.get("also_in")
        if isinstance(also, list):
            suggestion["also_in"] = also[:MAX_ALSO_IN]
        kept[value_id] = suggestion
    ids = [v[0] for v in (cv.LINE_VALUES if level == cv.LINE else cv.ENGAGEMENT_VALUES)]
    out: dict[str, Any] = {
        "document_id": document_id, "file_name": file_name, "located_at": at, "by": dict(by), "ai": ai,
        "read_in_part": read_in_part, "reader": READER, "found": kept,
        "not_found": [v for v in ids if v not in kept and v not in found.ambiguous],
        "ambiguous": {k: [{"sheet": s, "cell": c} for s, c in cells[:MAX_ALSO_IN]]
                      for k, cells in sorted(found.ambiguous.items())},
    }
    if found.refused:
        out["refused"] = sorted(found.refused)
    if cut:
        out["records_cut"] = True
    return out


def with_ai_answers(record: dict[str, Any], before: Mapping[str, Any],
                    refuses: Callable[[str, str, int], bool] = lambda *_: False,
                    lower: Callable[[str, str], bool] = lambda *_: False,
                    scaled: Callable[[str, str, str], bool] = lambda *_: False) -> dict[str, Any]:
    """A workbook read again by the rules alone (they read more than when it was first read) keeps what Sustentra's AI had
    found in it and the rules do not, except in a row that is, or may be, about vehicles. A heat content it took for a
    higher one, in a cell that is a lower one (the rules read it so, or ``lower(sheet, cell)``), is kept as that. One with
    a unit that may be in thousands or millions of it (``scaled(value id, sheet, cell)``) is not kept."""

    for value_id, item in (before.get("found") or {}).items():
        source = item.get("source") or {}
        if refuses(value_id, str(source.get("sheet")), (parse_a1(str(source.get("cell") or "")) or (0, 0))[0]):
            continue
        if item.get("origin") != "ai" or (
                item.get("unit") and scaled(value_id, str(source.get("sheet")), str(source.get("cell") or ""))):
            continue
        if value_id.startswith("hhv."):
            lower_cells = {_cell_of(v.get("source")) for k, v in record["found"].items() if k.startswith("lhv.")}
            if _cell_of(source) in lower_cells:
                continue
            if lower(str(source.get("sheet")), str(source.get("cell"))):
                if not lower_cells:
                    record["found"]["lhv.1"] = dict(item)
                    record["not_found"] = [v for v in record["not_found"] if v != "lhv.1"]
                continue
        if value_id not in record["found"] and value_id not in record["ambiguous"]:
            if value_id.rsplit(".", 1)[0] in cv.MULTI and any(
                    k.rsplit(".", 1)[0] == value_id.rsplit(".", 1)[0] for k in record["found"]):
                continue  # the rules now have the line's records (or heat contents) themselves
            record["found"][value_id] = dict(item)
            record["not_found"] = [v for v in record["not_found"] if v != value_id]
    for value_id in cv.totals_off_the_records_tab(_places(record["found"])):
        del record["found"][value_id]
        record["not_found"].append(value_id)
    return record


def same_located(old: Mapping[str, Any] | None, new: Mapping[str, Any]) -> bool:
    """A re-run that finds exactly the same thing in the same workbook writes nothing."""

    if not old:
        return False

    def plain(record: Mapping[str, Any]) -> Any:
        found = {k: {f: v for f, v in s.items() if f != "suggested_at"} for k, s in (record.get("found") or {}).items()}
        return (record.get("document_id"), record.get("reader"), found, record.get("not_found"), record.get("ambiguous"),
                record.get("refused"))

    return plain(old) == plain(new)


# --- the panel's company values ---------------------------------------------------------------------------------
def _block_result(trace: Mapping[str, Any], step_id: str, block_id: str) -> tuple[Any, Any] | None:
    for step in trace.get("steps") or []:
        if step.get("id") != step_id:
            continue
        for block in step.get("blocks") or []:
            if block.get("id") == block_id and isinstance(block.get("recomputed"), Mapping):
                result = block["recomputed"].get("result") or {}
                return result.get("value"), result.get("unit")
    return None


def _input(trace: Mapping[str, Any], input_id: str) -> tuple[Any, Any] | None:
    side = ((trace.get("inputs") or {}).get(input_id) or {}).get("recomputed")
    return (side.get("value"), side.get("unit")) if isinstance(side, Mapping) else None


def recomputed_of(trace: Mapping[str, Any] | None, value_id: str) -> list[tuple[Any, Any]]:
    """The recomputed value(s) a company value is compared with, as (value, unit); the first of the same unit wins."""

    if not trace:
        return []
    head, _, tail = value_id.partition(".")
    found: list[tuple[Any, Any] | None] = []
    if value_id in ("activity.total", "unit_conversion", "share"):
        found = [_input(trace, value_id)]
    elif value_id == "activity.converted":
        found = [_block_result(trace, "conversion", "conversion")]
    elif head == "hhv":
        found = [_input(trace, "hhv")]
    elif value_id == "carbon_content":
        found = [_input(trace, "cc")]
    elif head == "ef":
        found = [_input(trace, f"ef.{tail}"), _input(trace, f"ef2.{tail}")]
    elif head == "gwp":
        found = [_input(trace, f"gwp.{tail}")]
    elif head == "mass":
        found = [_block_result(trace, "emissions", f"emissions.{tail}")]
    elif head == "co2e":
        found = [_block_result(trace, "gwp", f"gwp.{tail}")]
    elif head == "mass_share":
        found = [_block_result(trace, "results", f"results.gas.{tail}.mass")]
    elif value_id == "sum_co2e":
        found = [_block_result(trace, "results", "results.sum")]
    elif value_id == "total":
        result = trace.get("result") or {}
        found = [(result.get("recomputed"), result.get("unit"))]
    return [f for f in found if f is not None and isinstance(f[0], (int, float)) and not isinstance(f[0], bool)]


_BARE_TON = {"ton", "tons"}  # not a unit here (short or metric?): never converted, never compared
_MASS_KG = {"g": Decimal("0.001"), "kg": Decimal("1"), "t": Decimal("1000"), "kt": Decimal("1000000")}
_MASS_WORDS = {"gram": "g", "grams": "g", "kilogram": "kg", "kilograms": "kg", "tonne": "t", "tonnes": "t",
               "metric ton": "t", "metric tons": "t", "mt": "t"}
_CO2E = re.compile(r"^(?P<m>g|kg|t|kt|mt|tonnes?|metric tons?)\s*co2e$")


def _co2e_mass(unit: str) -> str | None:
    """``kg CO2e``, ``t CO2e``, ``tCO2e``, ``mtCO2e``, ``kt CO2e``, ``g CO2e`` -> the mass unit in front (metric)."""

    found = _CO2E.match(" ".join(unit.lower().replace("\u2082", "2").replace("co\u2082", "co2").split()))
    if found is None:
        return None
    word = found.group("m")
    return _MASS_WORDS.get(word, word)


def _mass_kg(unit: str) -> Decimal | None:
    """Kilograms in one ``unit`` of mass (g, kg, t, kt, lb, short ton, metric ton, tonne), else None."""

    key = " ".join(unit.lower().split())
    if key in _MASS_KG:
        return _MASS_KG[key]
    canon = fuel_units.canonical_unit(unit)
    if canon is None or fuel_units.dimension_of(canon) != fuel_units.MASS:
        return None
    return Decimal(str(fuel_units.convert_exact(1, canon, "kg")))


def _converted(company: float, company_unit: str | None, mine_unit: Any) -> float | None:
    """E3 (R70): the company's number in the recomputed unit when the two are units of one dimension, with the
    conversion table's factors (decimal arithmetic, never rounded): energy (therm, Dth, MMBtu, kWh, MWh, GJ, Btu),
    gas volume, liquid volume, mass (g, kg, t, kt, lb, short ton, metric ton) and CO2e mass (kg CO2e, t CO2e, tCO2e,
    mtCO2e, ...). A bare "ton"/"tons" is no unit (not comparable). None when either side is not a known unit, they
    measure different things, or one is a fuel equivalent."""

    if not company_unit or not isinstance(mine_unit, str):
        return None
    names = {" ".join(u.lower().split()) for u in (company_unit, mine_unit)}
    if names & _BARE_TON:
        return None
    own_co2e, mine_co2e = _co2e_mass(company_unit), _co2e_mass(mine_unit)
    if own_co2e is not None or mine_co2e is not None:
        if own_co2e is None or mine_co2e is None:  # kg of fuel is not kg CO2e
            return None
        return float(Decimal(str(company)) * _MASS_KG[own_co2e] / _MASS_KG[mine_co2e])
    own_kg, mine_kg = _mass_kg(company_unit), _mass_kg(mine_unit)
    if own_kg is not None and mine_kg is not None:  # g and kt are not in the fuel table
        return float(Decimal(str(company)) * own_kg / mine_kg)
    if "/" in company_unit and "/" in mine_unit:
        return _heat_converted(company, company_unit, mine_unit)
    mine_canon, own_canon = fuel_units.canonical_unit(mine_unit), fuel_units.canonical_unit(company_unit)
    if mine_canon is None or own_canon is None:
        return None
    try:
        return fuel_units.convert_exact(company, own_canon, mine_canon)
    except fuel_units.UnitError:
        return None


def heat_mmbtu(value: float, unit: str, to_unit: str) -> float | None:
    """A heat content in the unit the workbook prints ("Btu/gal") as MMBtu per ``to_unit``, exactly; None where that unit is
    not one that can be converted (none printed, "MBtu", a bare ton, a lower heating value)."""

    energy, _, per = unit.partition("/")
    own, base = fuel_units.canonical_unit(energy, thermal=True), fuel_units.canonical_unit(per)
    if own is None or base is None or " ".join(per.lower().split()) in _BARE_TON:
        return None
    try:
        return fuel_units.heat_content_mmbtu_per(value, own, base, to_unit)
    except fuel_units.UnitError:
        return None


def _heat_converted(company: float, company_unit: str, mine_unit: str) -> float | None:
    energy, _, per = mine_unit.partition("/")
    base = fuel_units.canonical_unit(per)
    return heat_mmbtu(company, company_unit, base) if base and fuel_units.canonical_unit(energy) == "MMBtu" else None


def compare(value: Any, unit: str | None, recomputed: list[tuple[Any, Any]], tolerance_pct: float
            ) -> dict[str, Any] | None:
    """``recomputed − company`` in the recomputed value's unit, judged against the materiality tolerance. A share held
    as a fraction is compared as a percentage; a company number in another unit of the same dimension is converted
    exactly to the recomputed unit (``converted_from``); units of different dimensions are ``not_comparable``. None
    when there is nothing to compare (no number, or no recomputed value)."""

    if not isinstance(value, (int, float)) or isinstance(value, bool) or not recomputed:
        return None
    company = float(value)
    company_unit = unit
    if unit == "fraction":
        company, company_unit = company * 100.0, "%"
    for mine, mine_unit in recomputed:
        if company_unit is not None and ops.same_unit(company_unit, mine_unit):
            judged = calc.compare("company", company, float(mine), tolerance_pct)
            return {"recomputed": float(mine), "recomputed_unit": mine_unit, "company": company,
                    "difference": judged["difference"], "difference_pct": judged["difference_pct"],
                    "status": judged["status"], "tolerance_pct": tolerance_pct}
    for mine, mine_unit in recomputed:
        converted = _converted(company, company_unit, mine_unit)
        if converted is not None:
            judged = calc.compare("company", converted, float(mine), tolerance_pct)
            return {"recomputed": float(mine), "recomputed_unit": mine_unit, "company": converted,
                    "difference": judged["difference"], "difference_pct": judged["difference_pct"],
                    "status": judged["status"], "tolerance_pct": tolerance_pct,
                    "converted_from": {"value": company, "unit": company_unit}}
    mine, mine_unit = recomputed[0]
    return {"recomputed": float(mine), "recomputed_unit": mine_unit, "company": company, "difference": None,
            "difference_pct": None, "status": "not_comparable", "tolerance_pct": tolerance_pct}


def _wire(decision: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not decision:
        return None
    by = decision.get("by")
    out: dict[str, Any] = {"status": decision["status"], "by": str(by.get("name")) if isinstance(by, Mapping) else
                           str(by or ""), "at": decision.get("at", "")}
    for key in ("value", "unit", "reason", "document_id", "sheet", "cell", "kind"):
        if decision.get(key) is not None or key == "value":
            out[key] = decision.get(key)
    return out


def engagement_totals(result: Mapping[str, Any] | None) -> dict[str, list[tuple[Any, Any]]]:
    """The recalculation's own stationary category and Scope 1 totals, keyed by the engagement value they meet."""

    out: dict[str, list[tuple[Any, Any]]] = {}
    category = ((result or {}).get("categories") or {}).get("stationary_combustion")
    if isinstance(category, Mapping):
        out["category.stationary.co2e"] = [(category.get("total_co2e"), "t CO2e")]
        for gas in cv.GASES:
            out[f"category.stationary.{gas}"] = [((category.get("total_mass_t") or {}).get(gas), "t")]
    scope1 = ((result or {}).get("scope_totals") or {}).get("scope1")
    if isinstance(scope1, Mapping):
        out["scope1.co2e"] = [(scope1.get("total_co2e"), "t CO2e")]
    return {k: [(v, u) for v, u in pairs if isinstance(v, (int, float)) and not isinstance(v, bool)]
            for k, pairs in out.items()}


def company_value(spec: cv.Spec, located: Mapping[str, Any] | None, record: Mapping[str, Any] | None,
                  recomputed: list[tuple[Any, Any]], tolerance_pct: float) -> dict[str, Any]:
    out: dict[str, Any] = {"id": spec.id, "level": spec.level, "step": spec.step, "label": spec.label}
    if spec.gas:
        out["gas"] = spec.gas
    suggestion = ((located or {}).get("found") or {}).get(spec.id)
    decision = (record or {}).get("decision") if record else None
    status = str(decision.get("status")) if isinstance(decision, Mapping) else review_field.PENDING
    value: Any = None
    unit: Any = None
    if status in (review_field.ACCEPTED, review_field.EDITED) and isinstance(decision, Mapping):
        value = decision.get("value")
        unit = decision.get("unit") or (suggestion or {}).get("unit")  # as read or entered: never assumed
        if decision.get("kind") == WORKBOOK_CELL and decision.get("sheet") and decision.get("cell"):
            source: dict[str, Any] = {"kind": WORKBOOK_CELL, "document_id": decision.get("document_id"),
                                      "sheet": decision.get("sheet"), "cell": decision.get("cell"),
                                      "quote": str(value)}
            read_as = (record or {}).get("suggestion")
            for one in (suggestion, read_as):  # now, else when it was decided
                offered = (one.get("source") or {}) if isinstance(one, Mapping) else {}
                if all(offered.get(k) == decision.get(k) for k in ("document_id", "sheet", "cell")):
                    source = dict(offered)
                    break
            if not source.get("file_name") and located and located.get("document_id") == decision.get("document_id") \
                    and located.get("file_name"):
                source["file_name"] = located["file_name"]
            if decision.get("set_aside"):
                source["set_aside"] = decision["set_aside"]
            out["source"] = source
        else:
            out["entered_by_reviewer"] = True
    elif status == review_field.REJECTED:
        status = "rejected"
    elif suggestion:
        status = "suggested"
    elif located is None or located.get("set_aside"):
        status = "not_searched"
    else:
        status = "not_found"
        ambiguous = ((located or {}).get("ambiguous") or {}).get(spec.id)
        if ambiguous:
            out["ambiguous"] = ambiguous
    out.update(status=status, value=value, unit=unit)
    if status in (review_field.ACCEPTED, review_field.EDITED) and isinstance(record, Mapping):
        period = _decided_period(record, located)
    else:
        period = (suggestion or {}).get("period")
    if period:
        out["period"] = dict(period)
    if suggestion:
        out["suggestion"] = suggestion
    if isinstance(decision, Mapping):
        out["decision"] = _wire(decision)
    if status in (review_field.ACCEPTED, review_field.EDITED):
        judged = compare(value, unit, recomputed, tolerance_pct)
        if judged is not None:
            out["comparison"] = judged
    return out


def _decided_period(record: Mapping[str, Any], located: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """The period of an activity record a reviewer decided on: that of the cell it was read from, as it was kept with the
    decision, else as that same cell reads now (a decision made before periods were read has none)."""

    decision, kept = record.get("decision") or {}, record.get("suggestion") or {}
    cell = _cell_of(decision if decision.get("kind") == WORKBOOK_CELL else kept.get("source"))
    if cell is None:
        return None
    for read in (kept, *((located or {}).get("found") or {}).values()):
        if read.get("period") and _cell_of(read.get("source")) == cell:
            return read["period"]
    return None


def _cell_of(source: Any) -> tuple[str, str, str] | None:
    place = tuple(str((source or {}).get(k) or "") for k in ("document_id", "sheet", "cell"))
    return (place[0], place[1], place[2]) if all(place) else None


def _ids(level: str, located: Mapping[str, Any] | None, records: Mapping[str, Any]) -> list[str]:
    base = [v[0] for v in (cv.LINE_VALUES if level == cv.LINE else cv.ENGAGEMENT_VALUES)]
    extra = {k for k in ((located or {}).get("found") or {})} | set(records)
    multi = [k for k in extra if k not in base and cv.spec(k, level) is not None]
    return sorted([*base, *multi], key=cv.order_key)


def company_values(line: Mapping[str, Any] | None, engagement: Mapping[str, Any] | None,
                   trace: Mapping[str, Any] | None, tolerance_pct: float, *, levels: Iterable[str] = (cv.LINE,
                                                                                                    cv.ENGAGEMENT),
                   totals: Mapping[str, list[tuple[Any, Any]]] | None = None) -> list[dict[str, Any]]:
    """A line's company values, then the engagement-wide ones. ``line`` and ``engagement`` are ``{"located": record,
    "decisions": {value id: record}}`` (``by_line``). A line value is compared with ``trace``'s recomputed value, a
    GWP with the line's GWP, a category or Scope 1 total with ``totals`` (``engagement_totals``)."""

    out: list[dict[str, Any]] = []
    wanted = set(levels)
    for level, state in ((cv.LINE, line or {}), (cv.ENGAGEMENT, engagement or {})):
        if level not in wanted:
            continue
        located = state.get("located")
        records = state.get("decisions") or {}
        for value_id in _ids(level, located, records):
            spec = cv.spec(value_id, level)
            if spec is None:
                continue
            recomputed = (totals or {}).get(value_id) or recomputed_of(trace, value_id)
            out.append(company_value(spec, located, records.get(value_id), recomputed, tolerance_pct))
    return out


def counted(events: Iterable[Mapping[str, Any]], set_aside: Mapping[str, str],
            history: Iterable[Mapping[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The company events with what a workbook that is set aside (withdrawn, a duplicate, replaced: the rule every document
    follows) no longer gives. ``set_aside``: document id -> why.

    * what was only read in it is gone: suggestions and ambiguous cells, as if it had not been read;
    * what a reviewer accepted or edited stays, its decision marked ``set_aside`` with why, so its source says so. It is
      the reviewer's, but no longer a workbook's word: no method is read from it (``method.identify``).

    Restoring the document brings everything back: nothing stored is changed.

    A heat content offered, accepted or typed over while its cell was read as a higher value is not one once the line's
    latest read of its workbook says that cell is a lower value: the earlier suggestion is gone and the record is marked ``SUPERSEDED``.

    ``history``: every company event ever stored, when ``events`` are only the current ones: the current read of a line
    is one workbook's, and a cell an earlier read of another workbook calls a lower value stays one.

    So is a total taken as it was suggested from a workbook whose latest read of it no longer supports it
    (``_no_longer_read``)."""

    events = list(events)
    reads = _document_reads(events)
    lower = _lower_cells(events if history is None else history)
    out: list[dict[str, Any]] = []
    for event in events:
        record = event.get("record")
        cells = lower.get(str(event.get("line_key")))
        if event.get("target") == TARGET and event.get("target_id") != LOCATED and isinstance(record, Mapping) \
                and _no_longer_read(str(event.get("target_id")), record, reads, str(event.get("line_key"))):
            record = {**record, SUPERSEDED: True}
        if cells and event.get("target") == TARGET and isinstance(record, Mapping):
            if event.get("target_id") == LOCATED:
                record = {**record, "found": {k: v for k, v in (record.get("found") or {}).items()
                                              if not (k.startswith("hhv.") and _cell_of(v.get("source")) in cells)}}
            elif str(event.get("target_id")).startswith("hhv.") and decided_cell(record) in cells:
                record = {**record, SUPERSEDED: True}
        if set_aside and event.get("target") == TARGET and isinstance(record, Mapping):
            if event.get("target_id") == LOCATED:
                why = set_aside.get(str(record.get("document_id")))
                if why:
                    record = {**record, "found": {}, "ambiguous": {}, "not_found": [], "set_aside": why}
            else:
                decision = record.get("decision")
                why = set_aside.get(str(decision.get("document_id"))) if isinstance(decision, Mapping) else None
                if why and isinstance(decision, Mapping):
                    record = {**record, "decision": {**decision, "set_aside": why}}
        out.append({**event, "record": record})
    return out


def _places(found: Mapping[str, Any]) -> dict[str, tuple[Any, Any]]:
    """``{value id: (sheet, value)}`` of a stored read's figures."""

    return {k: ((v.get("source") or {}).get("sheet"), v.get("value")) for k, v in found.items()}


def _document_reads(events: Iterable[Mapping[str, Any]]) -> dict[tuple[str, str], Mapping[str, Any]]:
    """``{(line key, document id): the latest read of that workbook for the line}``, among ``events``."""

    latest: dict[tuple[str, str], Mapping[str, Any]] = {}
    for event in sorted(events, key=lambda e: int(e.get("seq") or 0)):
        if event.get("target") == TARGET and event.get("target_id") == LOCATED:
            record = event.get("record") or {}
            latest[str(event.get("line_key")), str(record.get("document_id"))] = record
    return latest


def _no_longer_read(value_id: str, record: Mapping[str, Any],
                    reads: Mapping[tuple[str, str], Mapping[str, Any]], line_key: str) -> bool:
    """A line total a reviewer took as suggested (not one they typed, or a cell they picked) that this reader, on the
    same workbook, now refuses the row of (vehicles) without giving the same figure. Another figure elsewhere, or a
    read that is only unsure or gives no unit, takes nothing away."""

    decision, suggestion = record.get("decision") or {}, record.get("suggestion") or {}
    cell = _cell_of(suggestion.get("source"))
    if not cv.is_line_total(value_id) or cell is None or decision.get("kind") == ENTERED \
            or decision.get("value") != suggestion.get("value") \
            or (decision.get("kind") == WORKBOOK_CELL and _cell_of(decision) != cell):
        return False
    read = reads.get((line_key, cell[0]))
    if read is None or read.get("reader") != READER:
        return False
    now = (read.get("found") or {}).get(value_id)
    if now is not None and not _another_figure(now, suggestion):
        return False
    place = parse_a1(cell[2])
    return place is not None and f"{cell[1]}!{place[0]}" in (read.get("refused") or ())


def _another_figure(now: Mapping[str, Any], was: Mapping[str, Any]) -> bool:
    """Whether two readings are different quantities: not the same one written in another unit."""

    value, before = now.get("value"), was.get("value")
    if value == before:
        return False
    unit, old = now.get("unit"), was.get("unit")
    if isinstance(value, (int, float)) and isinstance(before, (int, float)) and unit and old and unit != old:
        same = _converted(value, unit, old)
        return same is None or not math.isclose(same, before, rel_tol=1e-6)
    return True


def _cells_of(record: Mapping[str, Any], prefix: str) -> set[tuple[str, str, str]]:
    return {cell for k, v in (record.get("found") or {}).items()
            if k.startswith(prefix) and (cell := _cell_of(v.get("source")))}


def _lower_cells(events: Iterable[Mapping[str, Any]]) -> dict[str, set[tuple[str, str, str]]]:
    """``{line key: the cells the latest read of their workbook calls a lower heating value}``."""

    out: dict[str, set[tuple[str, str, str]]] = {}
    for (line_key, _), record in _document_reads(events).items():
        out.setdefault(line_key, set()).update(_cells_of(record, "lhv."))
    return out


def higher_cells(events: Iterable[Mapping[str, Any]]) -> set[tuple[str, str, str]]:
    """The cells a workbook is confirmed to hold a higher heating value in: by the latest read of that workbook, and one
    this reader can be relied on for."""

    return {cell for record in _document_reads(events).values() if int(record.get("reader") or 0) >= HEAT_READER
            for cell in _cells_of(record, "hhv.")}


def decided_cell(record: Mapping[str, Any]) -> tuple[str, str, str] | None:
    """The workbook cell a heat content's record is of: the one linked, else the one its suggestion was read in."""

    decision = record.get("decision") or {}
    if decision.get("kind") == WORKBOOK_CELL:
        return _cell_of(decision)
    return _cell_of((record.get("suggestion") or {}).get("source"))


def by_line(events: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """``{line key: {"located": record or None, "decisions": {value id: record}}}`` from the current company events."""

    out: dict[str, dict[str, Any]] = {}
    for event in events:
        if event.get("target") != TARGET:
            continue
        state = out.setdefault(str(event["line_key"]), {"located": None, "decisions": {}})
        if event.get("target_id") == LOCATED:
            state["located"] = event.get("record")
        elif not (event.get("record") or {}).get(SUPERSEDED):
            state["decisions"][str(event.get("target_id"))] = event.get("record")
    return out


# --- the reviewer's moves ---------------------------------------------------------------------------------------
def clean_value(label: str, given: Any, text: bool) -> Any:
    if given is None or isinstance(given, bool) or not isinstance(given, (int, float, str)):
        raise ReviewInvalid(f"'{label}': enter a {'text' if text else 'number'}.")
    if text:
        value = " ".join(str(given).split())
        if not value or len(value) > MAX_TEXT or any(ord(ch) < 32 for ch in value):
            raise ReviewInvalid(f"'{label}': enter a text of at most {MAX_TEXT} characters.")
        return value
    number = number_of(given)
    if number is None or abs(number) > MAX_NUMBER:
        raise ReviewInvalid(f"'{label}': enter a number.")
    return number


def check_cell(label: str, value: Any, read: str | None, text: bool) -> None:
    """The cell check at confirm time: the cell read again must hold the value (422 otherwise)."""

    if read is None or not str(read).strip():
        raise ReviewInvalid(f"'{label}': that cell is empty in the workbook, so it can't be linked.")
    if text:
        if norm(str(value)) not in norm(str(read)):
            raise ReviewInvalid(f"'{label}': that cell does not hold this text.")
        return
    held = number_of(read)
    if held is None or not math.isclose(float(value), held, rel_tol=1e-12, abs_tol=0.0):
        raise ReviewInvalid(f"'{label}': that cell holds {str(read)[:40]!r}, not {value!r}. Pick the cell that holds "
                            "the value, or enter the value without a cell.")


def _drops_words(value_id: str, unit: str, line_key: str) -> bool:
    """Whether a unit given for an activity or heat content would be read with its "'000" or "million" dropped, by the
    reading of the line it is for."""

    fuel = fuel_of_key(line_key) if line_key else None
    if value_id.startswith("activity."):
        return fuel_units.leaves_words_out(unit, thermal=is_steam_key(line_key), fuel=fuel)
    if value_id.startswith("lhv."):  # the basis the input itself is on
        unit = unit.removesuffix(" (LHV)")
    return value_id.startswith(("hhv.", "lhv.")) and fuel_units.heat_leaves_words_out(unit, thermal_energy=True, fuel=fuel)


CellReader = Callable[[str, str, str], str | None]  # (document id, sheet, cell) -> the cell's text as saved


def decide(record: Mapping[str, Any], spec: cv.Spec, action: str, *, value: Any = None, unit: Any = None,
           document_id: Any = None, sheet: Any = None, cell: Any = None, reason: Any = None,
           read_cell: CellReader, actor: Actor, now: datetime, line_key: str = "") -> dict[str, Any]:
    """accept (the located suggestion, its cell read again) | edit (a value, linked to a cell when a sheet and cell are
    given, the cell read again; else entered by the reviewer) | reject | revert. The stream's new record."""

    label = spec.label
    text = spec.id in cv.TEXT_VALUES

    def validate(given: Any) -> Any:
        return clean_value(label, given, text)

    if action == "accept":
        suggestion = record.get("suggestion")
        if not isinstance(suggestion, Mapping):
            raise ReviewConflict(f"There is nothing to accept for '{label}': nothing was found in the workbook. Link a "
                                 "cell or enter the value instead.")
        source = suggestion.get("source") or {}
        check_cell(label, validate(suggestion.get("value")),
                   read_cell(str(source.get("document_id")), str(source.get("sheet")), str(source.get("cell"))), text)
        accepted = review_field.accept(record, label, validate, actor, now, carry=("unit",))
        accepted["decision"].update(kind=WORKBOOK_CELL, document_id=str(source.get("document_id")),
                                    sheet=str(source.get("sheet")), cell=str(source.get("cell")))
        return accepted
    if action == "edit":
        extra: dict[str, Any] = {}
        why = review_field.clean_reason(reason)
        if why:
            extra["reason"] = why
        if unit is not None:
            if not isinstance(unit, str) or len(unit.strip()) > 40 or any(ord(ch) < 32 for ch in unit):
                raise ReviewInvalid(f"'{label}': the unit is not valid.")
            if unit.strip():
                if _drops_words(spec.id, unit.strip(), line_key):
                    raise ReviewInvalid(f"'{label}': the unit is not valid.")
                extra["unit"] = unit.strip()
        linked = sheet is not None or cell is not None
        if linked:
            if not (isinstance(document_id, str) and document_id and isinstance(sheet, str) and sheet.strip()
                    and len(sheet) <= 255 and isinstance(cell, str) and parse_a1(cell) is not None):
                raise ReviewInvalid(f"'{label}': to link a cell, give the workbook, the sheet and the cell (A1).")
            read = read_cell(document_id, sheet, cell.strip().upper().replace("$", ""))
            entered = validate(value if value is not None else read)
            check_cell(label, entered, read, text)
            extra.update(kind=WORKBOOK_CELL, document_id=document_id, sheet=sheet,
                         cell=cell.strip().upper().replace("$", ""))
        else:
            entered = validate(value)
            extra["kind"] = ENTERED
        return review_field.edit(record, validate, entered, actor, now, extra=extra)
    if action == "reject":
        return review_field.reject(record, label, reason, actor, now)
    if action == "revert":
        return review_field.revert(record, label, validate, lambda: None, actor, now, extras=EXTRAS)
    raise ReviewInvalid(f"'{action}' is not an action on a company value.")


def seeded(record: Mapping[str, Any] | None, value_id: str, located: Mapping[str, Any] | None) -> dict[str, Any]:
    """The value's stream record holding the located suggestion (the latest run's), so Accept can take it."""

    out: dict[str, Any] = dict(record) if record else {"field_id": stream(value_id), "suggestion": None,
                                                        "decision": None, "history": []}
    suggestion = ((located or {}).get("found") or {}).get(value_id)
    out["suggestion"] = dict(suggestion) if isinstance(suggestion, Mapping) else None
    return out
