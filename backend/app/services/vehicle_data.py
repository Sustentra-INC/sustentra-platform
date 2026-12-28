"""PRO-97: CH4 and N2O from each record's own vehicle data, on the lines made from the company's documents.

A record on a company-wide line, a named line or a facility line of the plan brings its own vehicle type, model year and
distance (accepted or edited values only). On-road: distance × factor (Eq. 4). Non-road: the record's own fuel × factor
(Eq. 5). A record that lacks what its method needs has no CH4 or N2O: it is asked about, never counted as 0 quietly.
When a fuel has such a record, the fuel's CH4 and N2O all come from records, and Setup's vehicle groups for it are not
used (they would count the same fleet twice). Setup vehicle group lines and facility lines a reviewer added are as
before.

Pure: no I/O.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from backend.app.domain import fuel_units
from backend.app.reference.emission_factor_loader import EmissionFactorReference
from backend.app.services import calculation_lines as cl
from backend.app.services import emissions_calculator as calc
from backend.app.services.reviewed_evidence import ReviewedRecord, to_number

SOME_MISSING = "ch4_n2o_need_vehicle_data"
NONE_CALCULATED = "ch4_n2o_not_calculated"  # no record on the line has the data: its CH4 and N2O are empty, not 0
GASES = ("CH4", "N2O")
ALL_OF_THE_FUEL = "all of this fuel (its only group)"
# The fuel's name in the CO2 table -> in the CH4/N2O tables.
FACTOR_FUEL = {
    "motor gasoline": "Gasoline", "diesel fuel": "Diesel", "biodiesel (100%)": "Biodiesel",
    "ethanol (100%)": "Ethanol", "compressed natural gas (cng)": "CNG", "liquefied petroleum gases (lpg)": "LPG",
    "liquefied natural gas (lng)": "LNG", "kerosene-type jet fuel": "Jet Fuel", "aviation gasoline": "Aviation Gasoline",
    "residual fuel oil": "Residual Fuel Oil",
}
_MILES = {"mi": "mi", "mile": "mi", "miles": "mi", "km": "km", "kms": "km", "kilometer": "km", "kilometers": "km",
          "kilometre": "km", "kilometres": "km"}


def per_record_line(line: cl.CalculationLine | None) -> bool:
    """Whether a line's records bring their own CH4 and N2O: every vehicle line but a Setup vehicle group's, whoever
    made it. A line from before 0062 is asked about first (``before_0062``)."""

    if line is None or line.family != "mobile":
        return False
    return line.anchor_kind != "vehicle_group" or cl.spans_facilities(line)


def before_0062(line: cl.CalculationLine | None, kept: frozenset[str]) -> bool:
    """Whether a line was there before 0062 (``LinePlan.kept``) and has no vehicle group of its own: it keeps the CH4
    and N2O it had, which is none."""

    if line is None or line.family != "mobile" or not ("*" in kept or f"line:{line.key}" in kept):
        return False
    return line.anchor_kind != "vehicle_group" or cl.spans_facilities(line)


def _words(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def of_record(record: ReviewedRecord, fuel: str, quantity: float, unit: str, ref: EmissionFactorReference
              ) -> tuple[calc.VehicleGroup | None, str | None, list[str]]:
    """(the record as a vehicle group, what it lacks, flags). ``quantity`` and ``unit``: the record's fuel."""

    printed = record.reviewed("vehicle_type")
    if not _words(printed):
        return None, "its vehicle type", []
    factor_fuel = FACTOR_FUEL.get(_words(fuel), fuel)
    # the table writes some types with the fuel first ("Gasoline Passenger Cars"): the same type either way
    lead = f"{_words(factor_fuel)} "
    found = [t for t in ref.vehicle_types()
             if _words(t["vehicle_type"]).removeprefix(lead) == _words(printed).removeprefix(lead)
             and (_words(t["fuel_type"]) == _words(factor_fuel)
                  or _words(t["fuel_type"]).startswith(f"{_words(factor_fuel)} "))]
    if len(found) != 1:
        several = "more than one" if found else "no"
        return None, f"a vehicle type with one factor ({printed!s} has {several} row for {factor_fuel})", []
    known = found[0]
    if not known["on_road"]:
        try:
            gallons = fuel_units.convert_exact(quantity, unit, "gal")
        except fuel_units.UnitError:
            return None, "its fuel in gallons or litres", []
        return calc.VehicleGroup(known["vehicle_type"], known["fuel_type"], False,
                                 fuel_quantity=calc.Measure(gallons, "gal", None)), None, []
    driven = miles(record)
    if driven is None:
        return None, "its distance in miles or km", []
    year, flags = None, []
    if known["by_model_year"]:
        number = to_number(record.reviewed("model_year"))
        if number is None or number != int(number):
            return None, "its model year", []
        year = int(number)
        first, last = known["first_model_year"], known["last_model_year"]
        if last is not None and year > last:
            year, flags = last, ["model_year_newer_than_table"]
        elif first is not None and year < first:
            year, flags = first, ["model_year_older_than_table"]
    return calc.VehicleGroup(known["vehicle_type"], known["fuel_type"], True, year,
                             distance=calc.Measure(driven, "mi", None)), None, flags


def miles(record: ReviewedRecord) -> float | None:
    """A record's accepted distance in miles; None when there is none that can be used."""

    distance = to_number(record.reviewed("distance"))
    item = record.fields.get("distance")
    measured = _MILES.get(_words(item.unit if item else None).rstrip("."))
    if distance is None or distance < 0 or measured is None:
        return None
    return calc._miles(calc.Measure(float(distance), measured, None))


def combined(groups: Iterable[calc.VehicleGroup | None]) -> list[calc.VehicleGroup]:
    """The records' groups with the same factor row added up (the factor is linear, so the mass is the records' sum)."""

    totals: dict[tuple[Any, ...], tuple[float, int]] = {}
    for group in groups:
        if group is None:
            continue
        key = (group.vehicle_type, group.factor_fuel_type, group.on_road, group.model_year)
        measure = group.distance if group.on_road else group.fuel_quantity
        assert measure is not None
        value, count = totals.get(key, (0.0, 0))
        totals[key] = (value + measure.value, count + 1)
    out: list[calc.VehicleGroup] = []
    for (vehicle, fuel, on_road, year), (value, count) in sorted(totals.items(), key=lambda kv: str(kv[0])):
        source = f"{count} reviewed record{'' if count == 1 else 's'}"
        out.append(calc.VehicleGroup(
            vehicle, fuel, on_road, year,
            distance=calc.Measure(value, "mi", source) if on_road else None,
            fuel_quantity=None if on_road else calc.Measure(value, "gal", source)))
    return out


def missing_item(fuel: str, missing: list[tuple[str, str]]) -> dict[str, Any]:
    """The one open item of a fuel whose records lack vehicle data: ``missing`` is (record, what it lacks)."""

    shown = "; ".join(f"{label}: {why}" for label, why in missing[:5])
    more = f"; and {len(missing) - 5} more" if len(missing) > 5 else ""
    count = "1 record has" if len(missing) == 1 else f"{len(missing)} records have"
    return {"kind": "vehicle_data", "key": f"vehicle_data:{fuel}",
            "message": f"{fuel}: {count} no CH₄ or N₂O in the total. Add to each what it lacks. {shown}{more}."}


def changed_total_item(fuel: str, records: list[str]) -> dict[str, Any]:
    """The open item of a fuel's document totals that a reviewer changed, so their records' vehicle data can't be used."""

    count = "1 record has" if len(records) == 1 else f"{len(records)} records have"
    more = f"; and {len(records) - 5} more" if len(records) > 5 else ""
    shown = "; ".join(f"{label}: its total was changed and no longer equals its records" for label in records[:5])
    return {"kind": "vehicle_data", "key": f"vehicle_data:{fuel}:changed_total",
            "message": f"{fuel}: {count} no CH₄ or N₂O in the total. {shown}{more}."}


def old_line_item(fuel: str, records: list[str]) -> dict[str, Any]:
    """The open item of a fuel's records on lines from before 0062: nothing added to them would change the line."""

    count = "1 record has" if len(records) == 1 else f"{len(records)} records have"
    more = f"; and {len(records) - 5} more" if len(records) > 5 else ""
    return {"kind": "vehicle_data", "key": f"vehicle_data:{fuel}:earlier_lines",
            "message": f"{fuel}: {count} no CH₄ or N₂O in the total. {'; '.join(records[:5])}{more}."}


def unworked(category: Any) -> set[str]:
    """The gases of CH4 and N2O that no record of a mobile category gave (``category``: a ``CategoryResult``, or None)."""

    if category is None or not category.lines:
        return set()
    return {gas for gas in GASES
            if not any(step.label.startswith(f"{gas} (") for line in category.lines for step in line.steps)}


def blank_totals(response: dict[str, Any], categories: Mapping[str, Any]) -> None:
    """A gas no record gives is empty in the mobile category and in Scope 1 (when nothing else in the scope gives it).
    Run on the response after every total is added up: the figures behind it are not touched."""

    mobile = categories.get("mobile_combustion")
    served = (response.get("categories") or {}).get("mobile_combustion")
    if mobile is None or served is None:
        return
    for line, held in zip(mobile.lines, served["lines"], strict=False):
        for gas in GASES:
            if not any(step.label.startswith(f"{gas} (") for step in line.steps):
                held["mass_t"][gas] = None
    scope = (response.get("scope_totals") or {}).get("scope1")
    fugitive = categories.get("fugitive_refrigerants")
    lacking = unworked(mobile)
    _blank_steps(served.get("steps") or [], mobile, lacking)
    for gas in lacking:
        served["total_mass_t"][gas] = served["total_co2e_t"][gas] = None
        if scope is not None and categories.get("stationary_combustion") is None \
                and not (fugitive is not None and fugitive.total_mass_t.get(gas)):
            scope["mass_t"][gas] = scope["co2e_t"][gas] = None
            _blank_data_point(response, f"scope1_{gas.lower()}")


def _blank_data_point(response: dict[str, Any], key: str) -> None:
    """The data point of a gas no record gives: empty and not concluded, as its final output is."""

    for item in response.get("comparisons") or []:
        if item.get("key") != key or item["status"] in ("not_in_scope", "not_recalculated"):
            continue
        reported = item.get("reported") is not None
        item.update(recalculated=None, difference=None, difference_pct=None, reason="partial_total",
                    status="incomplete" if reported else "not_reported",
                    inputs_incomplete=reported or item["inputs_incomplete"])


def _blank_steps(steps: list[dict[str, Any]], mobile: Any, lacking: set[str]) -> None:
    """The category's total steps (the workpaper's Working sheet): no 0 for a line, or a gas, that nothing gave."""

    for gas in GASES:
        worked = {line.key for line in mobile.lines if any(s.label.startswith(f"{gas} (") for s in line.steps)}
        without = {line.key for line in mobile.lines} - worked
        for step in steps:
            if step["label"].startswith(f"Total {gas} emissions"):
                if gas in lacking:
                    step["inputs"], step["result"] = {}, None
                else:
                    step["inputs"] = {k: v for k, v in step["inputs"].items() if k not in without}
            elif gas in lacking:  # the category's grand total: the gas is not one of its parts
                step.get("inputs", {}).pop(gas, None)


def blank_unknown(lines: Iterable[dict[str, Any]]) -> None:
    """A mobile line with no CH4 or N2O worked shows them empty. Run after every total is added up."""

    for line in lines:
        rows = (line.get("step3") or {}).get("gases") or []
        if line.get("counts_toward") != "mobile" or any(r["gas"] in GASES for r in rows):
            continue
        results, company = line.get("results") or {}, (line.get("company") or {}).get("results") or {}
        adjusted = results.get("share_adjusted") or {}
        for held in (results.get("mass_t"), results.get("gas_co2e_t"), results.get("company_gas_co2e_t"),
                     adjusted.get("mass_t"), adjusted.get("co2e_t"), company.get("mass_t"), company.get("gas_co2e_t")):
            if isinstance(held, dict):
                held.update({gas: None for gas in GASES})
