"""Step 2 of a stationary line: the unit conversion choice (BE-11g).

Claire's list, exactly (the labels are hers; the factors are the conversion table's exact ones, so metric tons to short
tons is 1000 / 907.18474 = 1.1023113..., which her label rounds to 1.10231):

    No conversion · × 1 | therms → mmBtu · × 0.1 | dekatherms → mmBtu · × 1 | CCF → scf · × 100 | Mcf → scf · × 1,000
    pounds → short tons · × 0.0005 | metric tons → short tons · × 1.10231

A line offers only the conversions valid for its activity data unit, plus "No conversion" when the unit is already one the
emission factors come in. Each option says whether its result unit has a factor in the line's emission factor source
(``code`` ``no_factor_in_source``); one that has none is refused (409), never computed. The default is the company's
conversion when it is known and valid for the line, else the one the engine has always applied, so no number moves.

Step 2 and an Eq. 2 heat content never act on the same quantity: a line measured in energy has no Eq. 2, and where a source
has no per-unit factor the heat content *is* Step 2's conversion, so no unit conversion is offered there.
"""

from __future__ import annotations

from typing import Any

from backend.app.domain import fuel_units
from backend.app.services import ef_source as sources
from backend.app.services.calc_trace import company_method as company
from backend.app.services.calc_trace._line import normalise_unit
from backend.app.services.calc_trace.model import Choice, ChoiceOption

CHOICE_ID = "unit_conversion"
NONE = "none"
NONE_LABEL = "No conversion · × 1"
# (id, label, from unit, to unit)
CONVERSIONS = (
    ("therm_to_mmbtu", "therms → mmBtu · × 0.1", "therm", "MMBtu"),
    ("dth_to_mmbtu", "dekatherms → mmBtu · × 1", "Dth", "MMBtu"),
    ("ccf_to_scf", "CCF → scf · × 100", "ccf", "scf"),
    ("mcf_to_scf", "Mcf → scf · × 1,000", "Mcf", "scf"),
    ("lb_to_short_ton", "pounds → short tons · × 0.0005", "lb", "short_ton"),
    ("metric_ton_to_short_ton", "metric tons → short tons · × 1.10231", "metric_ton", "short_ton"),
)
IDS = frozenset({NONE, *(c[0] for c in CONVERSIONS)})
LABELS = {NONE: NONE_LABEL, **{c[0]: c[1] for c in CONVERSIONS}}
UNCHANGED = ("MMBtu", "scf", "gal", "short_ton")  # the units emission factors are published in
BLOCK_NAME = "Activity data (unit converted)"


def _valid(from_unit: str) -> list[tuple[str, str, str]]:
    """(id, label, result unit) of what applies to ``from_unit``."""

    out = [(i, label, to) for i, label, frm, to in CONVERSIONS if frm == from_unit]
    if not out and from_unit in UNCHANGED:
        out = [(NONE, NONE_LABEL, from_unit)]
    return out


def automatic(from_unit: str, to_unit: str) -> str | None:
    """The option the engine's own conversion of ``from_unit`` to ``to_unit`` is."""

    if from_unit == to_unit:
        return NONE if from_unit in UNCHANGED else None
    return next((i for i, _, frm, to in CONVERSIONS if frm == from_unit and to == to_unit), None)


def choice(line: dict[str, Any], context: dict[str, Any], theirs: company.CompanyMethod | None) -> Choice | None:
    """The line's Step 2 unit conversion, or None where it has none to offer (a mixed line, units outside Claire's list, a
    heat content doing Step 2's work)."""

    info = context.get("ef_source")
    fuel = context.get("fuel")
    if not info or not isinstance(fuel, str) or "mixed_units_or_fuels" in line.get("flags", []):
        return None
    step2 = line["step2"]
    from_unit, to_unit = normalise_unit(str(step2["from_unit"])), normalise_unit(str(step2["to_unit"]))
    if not line["step3"]["gases"]:  # a line the source cannot calculate: its records' own unit, as they are in Step 1
        units = {normalise_unit(str(r["unit"])) for r in line["step1"]["rows"] if r.get("unit")}
        from_unit = next(iter(units)) if len(units) == 1 else normalise_unit(str(info.get("unit") or from_unit))
        to_unit = from_unit
    try:
        energy_in = fuel_units.dimension_of(from_unit) == fuel_units.ENERGY
        if info.get("hhv") is not None and to_unit == "MMBtu" and not energy_in:
            return None  # the heat content is Step 2's conversion here: never also a unit conversion
    except fuel_units.UnitError:
        return None
    valid = _valid(from_unit)
    if not valid:
        return None
    options = []
    for option_id, label, result in valid:
        found = sources.availability(str(info.get("effective", sources.DEFAULT_SOURCE_ID)), fuel, result,
                                     hhv=info.get("hhv"))
        options.append(ChoiceOption(
            option_id, label, available=found.available, why_unavailable=None if found.available else found.why,
            code=None if found.available else sources.reason_of(found.missing),
            factor=1.0 if from_unit == result else fuel_units.convert_exact(1, from_unit, result),
            result_unit=result))
    ids = [o.id for o in options]
    wanted = theirs.conversion() if theirs is not None else None
    if wanted is None and theirs is not None and theirs.known and theirs.activity_unit is not None:
        wanted = automatic(from_unit, theirs.activity_unit)  # from the evidence's unit to the one the company used
    auto = automatic(from_unit, to_unit)
    # a line that could not be calculated has no automatic conversion: it claims none unless an option can be used
    usable = next((o.id for o in options if o.available), None)
    pick = wanted if wanted in ids else auto if auto in ids else usable
    return Choice(CHOICE_ID, "Unit conversion", options, chosen=pick,
                  chosen_by="company" if wanted in ids and pick == wanted else "default", company=wanted)
