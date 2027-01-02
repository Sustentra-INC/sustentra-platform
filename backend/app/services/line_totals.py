"""Category totals from the calculation lines, so a reviewer's decision on a line moves its category (F3b).

For stationary combustion, mobile combustion and location-based electricity, a family's category is the sum of its
calculation lines (each after its consolidated share: ``share_totals``, BE-11b) plus the records on no line
(``calculation_unplaced``). Both are made from the same ledger by the same calculator, so they agree; ``adds_up``
checks that they do, to 1e-9, on every recalculation that carries a decision. ``apply`` itself runs on the categories
as the calculators made them, before the shares, so it adds the lines up before their shares (``after_share=False``).

``apply`` then moves each category by its lines' decisions. A decided line is counted at its decided figures instead
of its calculated ones: the category line of its calculator run (its fuel, or its facility) takes the difference, gas
by gas, as a step of its own (so the Working sheet shows it), and the category is totalled again (``retotal``). The
category total is therefore Σ lines (decided) + unplaced. Market-based electricity follows: run again on the decided
MWh (certificate coverage moves with the total), with a facility whose factor was decided worked as its decided
location-based mass x (1 - coverage), exactly what the market-based calculator does with a facility's own factor. With a
residual mix source accepted a decided factor is location-based only.

Fugitive refrigerants (``_apply_fugitive``) are by refrigerant, not by gas: a decided line moves its refrigerant's mass,
and a refrigerant the category could not count (no GWP) is counted from the lines whose component GWPs are decided.

Purchased steam (``_apply_steam``) moves by facility, gas by gas, as electricity does; a facility the category could not
count (steam by weight, no heat content) is counted from its decided lines. Market-based steam moves with it: it has
always used the location-based factor (no supplier factor was read), and a supplier's factor decided on a line is now
the one both use.

With no decision that changes a number nothing here runs, so the categories are the calculators' own, bit for bit.
When the lines do not add up to their category (a line that could not be calculated, say), its decisions are not
applied to the totals: the line keeps its calculated figures and the decision is reported, never half applied.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from backend.app.reference.emission_factor_loader import (
    DEFAULT_SOURCE_ID, EmissionFactorNotFoundError, EmissionFactorReference,
)
from backend.app.services.calc_trace.parts import plain
from backend.app.services import ef_source, scope2_source
from backend.app.services import emissions_calculator as calc
from backend.app.services.recalculation_lines import Built, DecidedLine
from backend.app.services.share_totals import scaled

FAMILY_CATEGORY = {"stationary": "stationary_combustion", "mobile": "mobile_combustion",
                   "electricity": "purchased_electricity_location_based"}
COUNTS_TOWARD = {"stationary": "stationary", "mobile": "mobile", "electricity": "purchased_energy"}
MARKET = "purchased_electricity_market_based"
REL_TOL = 1e-9
FLAG = "reviewer_decisions_applied"
STEP = "Reviewer decisions on calculation lines"


def _close(a: float, b: float) -> bool:
    # two unknown figures (NaN: no factor or no GWP accepted) agree
    return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=REL_TOL) or (a != a and b != b)


def line_sums(lines: Iterable[Mapping[str, Any]], counts_toward: str,
              results_of: Mapping[int, Mapping[str, Any]] | None = None, *, after_share: bool = True
              ) -> dict[str, float]:
    """Σ of the lines' (and unplaced records') results that count toward one category: mass by gas and biogenic CO2,
    each line after its consolidated share (BE-11b: the category is the sum of the share-adjusted lines), or before it
    (``after_share=False``: the categories as the calculators made them, which is how ``apply`` meets them).
    ``results_of`` (by ``id`` of the line) puts other results in place of a line's own."""

    out = {gas: 0.0 for gas in calc.GASES} | {"biogenic": 0.0}
    for line in lines:
        if line.get("counts_toward") != counts_toward or line.get("results") is None:  # a line with no figure: in no total
            continue
        results = (results_of or {}).get(id(line)) or line["results"]
        for gas in calc.GASES:
            mass = float(results["mass_t"].get(gas) or 0.0)  # PRO-97: an empty gas adds nothing
            out[gas] += scaled(mass, line) if after_share else mass
        biogenic = float(results.get("biogenic_co2_t") or 0.0)
        out["biogenic"] += scaled(biogenic, line) if after_share else biogenic
    return out


def adds_up(sums: Mapping[str, float], category: calc.CategoryResult | Mapping[str, Any] | None) -> bool:
    """True when the lines' sums equal the category's totals, gas by gas, to 1e-9."""

    if category is None:
        return all(_close(v, 0.0) for v in sums.values())
    mass = category.total_mass_t if isinstance(category, calc.CategoryResult) else category["total_mass_t"]
    biogenic = category.biogenic_co2_t if isinstance(category, calc.CategoryResult) else category["biogenic_co2_t"]
    return all(_close(sums[g], float(mass.get(g) or 0.0)) for g in calc.GASES) and _close(sums["biogenic"],
                                                                                         float(biogenic or 0.0))


def _position(category: calc.CategoryResult, family: str, sub: tuple[str, ...],
              source: str | None = None) -> int | None:
    """The index of the category line that holds the calculator run ``sub`` (a stationary run also by the emission
    factor source it is calculated on: the same fuel on two sources is two category lines)."""

    if family == "electricity":
        found = [i for i, line in enumerate(category.lines) if line.key == sub[0]]
    else:
        inputs = category.details.get("inputs") or []
        wanted = DEFAULT_SOURCE_ID if source is None else source
        found = [i for i, item in enumerate(inputs) if (item.get("fuel"), item.get("unit")) == tuple(sub)
                 and (family != "stationary" or item.get("ef_source", DEFAULT_SOURCE_ID) == wanted)]
        if len(found) > 1:  # a mobile fuel on two sources is two category lines
            found = [i for i in found if inputs[i].get("ef_source", DEFAULT_SOURCE_ID) == wanted]
        if len(inputs) != len(category.lines):
            return None
    return found[0] if len(found) == 1 else None


def refuse(line: dict[str, Any], default_trace: Callable[[dict[str, Any]], dict[str, Any] | None] | None,
           reason: str, message: str) -> None:
    """The line keeps its calculated figures: each decision that changed a number is reported as not applied."""

    report = line.setdefault("decisions", {"applied": [], "not_applied": []})
    kept: list[dict[str, Any]] = []
    for entry in report["applied"]:
        if entry.get("status") in ("accepted", "edited") and (entry.get("target") == "input"
                                                              or entry.get("moves_totals")):
            report["not_applied"].append({**{k: v for k, v in entry.items() if k != "value"}, "reason": reason,
                                          "message": message})
        else:
            kept.append(entry)
    report["applied"] = kept
    if "trace" in line:  # the working shown is the one counted: the calculated one
        line["trace"] = _keep_entered(default_trace(line) if default_trace is not None else None, line["trace"])


def _keep_entered(trace: dict[str, Any] | None, entered: dict[str, Any] | None) -> dict[str, Any] | None:
    """A blocked line counts nothing whatever was typed, so the component GWPs typed on it stay in its working, to go
    on from."""

    if trace and entered and trace.get("state") == "blocked":
        for input_id, item in (entered.get("inputs") or {}).items():
            if input_id.startswith("component_gwp.") and input_id in trace["inputs"]:
                trace["inputs"][input_id]["recomputed"] = item.get("recomputed")
    return trace


def _refuse_gwps(item: DecidedLine, reason: str, message: str) -> DecidedLine | None:
    """Its component GWPs are not counted; the line's other decisions (a quantity) still are. Returns the line to count
    without them, or None when there is nothing to count."""

    if item.without_gwps is None:
        _refuse(item, reason, message)
        return None
    other = item.without_gwps()
    typed = [{**{k: v for k, v in e.items() if k != "value"}, "reason": reason, "message": message}
             for e in item.decided.applied if str(e.get("id", "")).startswith("component_gwp.")]
    item.line["decisions"] = {"applied": other.applied, "not_applied": [*other.not_applied, *typed]}
    if "trace" in item.line:
        item.line["trace"] = _keep_entered(other.trace, item.line["trace"])
    item.decided = other
    if other.figures is None:
        return None
    for row in other.figures.rows.values():  # the reference's components: nothing of the category's GWP record moves
        row.pop("components", None)
        row.pop("excluded_per_t", None)
    item.figures = other.figures
    return item


def _refuse(item: DecidedLine, reason: str, message: str) -> None:
    refuse(item.line, item.decided.default, reason, message)


def apply(categories: dict[str, calc.CategoryResult | None], decided: list[DecidedLine],
          lines: list[dict[str, Any]], unplaced: list[dict[str, Any]], *, ref: EmissionFactorReference,
          tolerance: float, electricity: list[calc.FacilityElectricity] | None = None,
          certificates: list[calc.Certificate] | None = None) -> list[DecidedLine]:
    """Move each category by its lines' decisions (in place) and write the decided figures on those lines. Returns
    the decided lines that were applied."""

    applied: list[DecidedLine] = []
    every = [*lines, *unplaced]
    refrigerants = [d for d in decided if d.family == "fugitive"]
    if refrigerants:
        applied.extend(_apply_fugitive(categories, refrigerants, every, tolerance, ref))
    steam = [d for d in decided if d.family == "steam"]
    if steam:
        applied.extend(_apply_steam(categories, steam, every, ref, tolerance))
    for family, name in FAMILY_CATEGORY.items():
        mine = [d for d in decided if d.family == family]
        if not mine:
            continue
        category = categories.get(name)
        if category is None or not adds_up(line_sums(every, COUNTS_TOWARD[family], after_share=False), category):
            for item in mine:
                _refuse(item, "category_does_not_add_up", "Not applied: this category's lines do not add up to its "
                        "total, so a change on one line cannot be counted. Check the lines marked as not calculated.")
            continue
        placed = [(item, [(part, _position(category, family, part.sub, part.source)) for part in _per_run(item)])
                  for item in mine]
        for item, parts in placed:
            if any(position is None for _, position in parts):
                _refuse(item, "no_category_line", "Not applied: the category has no single entry for this line's "
                        "fuel or facility.")
        whole = [item for item, parts in placed if all(position is not None for _, position in parts)]
        usable = [(part, position) for item, parts in placed if item in whole
                  for part, position in parts if position is not None]
        if not usable:
            continue
        new_lines = [copy.deepcopy(line) for line in category.lines]
        for item, position in usable:
            _shift(new_lines[position], item)
        if family == "electricity":
            ok, market = _market(categories.get(MARKET), new_lines, category, usable, electricity or [],
                                 certificates or [], ref)
            if not ok:
                for item in whole:
                    _refuse(item, "market_based_not_recalculated", "Not applied: the market-based electricity could "
                            "not be calculated again with this value.")
                continue
            if market is not None:
                categories[MARKET] = market
        entered = _line_gwps(usable, category)
        if entered:
            category = replace(category, details={**category.details, calc.LINE_GWP: entered})
        result = calc.retotal(category, new_lines, ref, [FLAG])
        result.flags = sorted(set(result.flags))
        categories[name] = result
        for item in whole:
            item.write(tolerance)
            applied.append(item)
    return applied


def _per_run(item: DecidedLine) -> list[DecidedLine]:
    """A decided line as its category holds it: itself, or (PRO-97, electricity at several facilities) one part for
    each facility's run."""

    if not item.figures.runs:
        return [item]
    # (PRO-128: a part of a line, with its own biogenic CO2, GWPs entered and decisions)
    return [replace(item, sub=sub, activity=mwh, line={"key": item.line["key"],
                                                       "results": {"mass_t": mass,
                                                                   "biogenic_co2_t": run.get("biogenic_before", 0.0)}},
                    figures=replace(item.figures, mass_t=run["mass_t"], activity=run["mwh"],
                                    biogenic_co2_t=run.get("biogenic_co2_t", 0.0), runs=[run],
                                    rows=run.get("rows", item.figures.rows)),
                    decided=replace(item.decided, applied=run["applied"]) if "applied" in run else item.decided)
            for (sub, mass, mwh), run in zip(item.runs, item.figures.runs, strict=True)]


def _line_gwps(items: list[tuple[DecidedLine, int]], category: calc.CategoryResult) -> list[dict[str, Any]]:
    """PRO-114: per line and gas with a GWP a reviewer entered, what it changes in the category's CO2e (before the
    consolidated share), as the category itself multiplies every line's mass by the GWP of the engagement's set.
    ``category_line``: the category line (the fuel's row in the results) it belongs to."""

    out: list[dict[str, Any]] = []
    for item, position in items:
        for gas, row in item.figures.rows.items():
            if "gwp" in row and gas in category.gwp and item.family == "stationary":
                mass = (item.figures.part or item.figures).mass_t.get(gas, 0.0)  # PRO-132: of two parts, the decided one's
                entry = {"line_key": str(item.line["key"]), "gas": gas, "gwp": float(row["gwp"]), "category_line": position,
                         "co2e_t": mass * (float(row["gwp"]) - float(category.gwp[gas]["value"]))}
                if item.figures.part is not None:  # PRO-97: of two parts, at the decided one's share
                    entry["share_pct"] = item.figures.part.row_share_pct
                elif item.figures.runs:  # PRO-128: one part of the line, at its share
                    entry["share_pct"] = item.figures.runs[0]["share"]
                out.append(entry)
    return out


def count_line_sets(categories: dict[str, calc.CategoryResult | None], built: Built, *, ref: EmissionFactorReference
                    ) -> list[dict[str, Any]]:
    """The stationary category with each line on its own GWP set (``line_gwp``) counted on that set, in place: what the
    line's set gives over the engagement's is added to the gas's CO2e, by line, as for a GWP typed on a line. Runs after
    ``apply`` (on the decided masses) and before the consolidated shares, which each entry then takes. A gas with a GWP typed
    on the line is counted already. Returns the open item when the category's lines do not add up to it."""

    name = FAMILY_CATEGORY["stationary"]
    category = categories.get(name)
    own = [line for line in built.lines if line.get("gwp_set") and line.get("results") is not None
           and id(line) not in built.unfigured]
    if category is None or not own:
        return []
    every = [*built.lines, *built.unplaced]
    if not adds_up(line_sums(every, COUNTS_TOWARD["stationary"], after_share=False), category):
        return [line_set_item("this category's lines do not add up to its total, so a change on one line cannot be "
                              "counted. Check the lines marked as not calculated.")]
    decided = {id(item.line): item for item in built.decided if FLAG in item.line.get("flags", [])}
    entries: list[dict[str, Any]] = []
    for line in own:
        gwp_set = str(line["gwp_set"]["id"])
        for sub, mass, share, typed in _runs_of(line, decided.get(id(line)), built):
            position = _position(category, "stationary", sub, built.sources.get(id(line)))
            for gas in calc.GASES:
                value = float(ref.gwp(gas, gwp_set, source="combustion").value)
                extra = mass.get(gas, 0.0) * (value - float(category.gwp[gas]["value"]))
                if gas not in typed and extra != 0.0:
                    entries.append({"line_key": str(line["key"]), "gas": gas, "gwp": value, "gwp_set": gwp_set,
                                    "co2e_t": extra, **({"category_line": position} if position is not None else {}),
                                    **({"share_pct": share} if share is not None else {})})
    if entries:
        details = {**category.details, calc.LINE_GWP: [*category.details.get(calc.LINE_GWP, []), *entries]}
        categories[name] = calc.retotal(replace(category, details=details), category.lines, ref)
    return []


def line_set_item(why: str) -> dict[str, Any]:
    return {"kind": "line_gwp_set", "key": "line_gwp_set:stationary", "category": "stationary_combustion",
            "message": f"GWP set: {why}"}


def _runs_of(line: Mapping[str, Any], item: DecidedLine | None, built: Built
             ) -> list[tuple[tuple[str, ...], Mapping[str, float], float | None, set[str]]]:
    """A line as its category counts it: (fuel and unit, mass by gas, its share when it is not the line's, the gases with a
    GWP typed on the line) for each calculation of it."""

    def typed(rows: Mapping[str, Mapping[str, Any]]) -> set[str]:
        return {gas for gas, row in rows.items() if "gwp" in row}

    if item is not None and item.figures.runs:
        return [(sub, run["mass_t"], run["share"], typed(run.get("rows", item.figures.rows)))
                for (sub, *_), run in zip(item.runs, item.figures.runs, strict=True)]
    mass = {gas: float(line["results"]["mass_t"].get(gas) or 0.0) for gas in calc.GASES}
    if item is not None and item.figures.part is not None:
        part = item.figures.part
        return [(item.sub, part.mass_t, part.row_share_pct, typed(item.figures.rows)),
                *((sub, held, item.figures.other_share_pct, set()) for sub, held, _ in built.parts[id(line)] if sub != item.sub)]
    if item is not None:
        return [(item.sub, mass, None, typed(item.figures.rows))]
    if runs := built.run_shares.get(id(line)):
        return [(sub, held, share, set()) for sub, held, _, share in runs]
    return [(sub, held, None, set()) for sub, held, _ in built.parts[id(line)]]


def _shift(line: calc.LineResult, item: DecidedLine) -> None:
    """The category line moved by one calculation line's decided figures, gas by gas, with the step that says so."""

    before, figures = item.line["results"], item.figures
    for gas in calc.GASES:
        delta = figures.mass_t.get(gas, before["mass_t"].get(gas, 0.0)) - float(before["mass_t"].get(gas, 0.0))
        if delta == 0.0:
            continue
        old = line.mass_t.get(gas, 0.0)
        line.mass_t[gas] = old + delta
        line.steps.append(calc.Step(f"{gas} after {STEP.lower()}", "calculated + (decided - calculated) per line",
                                    {"calculated": {"value": old, "unit": "t", "source": None},
                                     str(item.line["key"]): {"value": delta, "unit": "t", "source": STEP}},
                                    line.mass_t[gas], "t"))
    biogenic = figures.biogenic_co2_t - float(before.get("biogenic_co2_t") or 0.0)
    if biogenic != 0.0:
        line.biogenic_co2_t += biogenic
    line.steps.extend(_decided_inputs(item))
    line.flags = sorted({*line.flags, FLAG})


_LABELS = {"activity.total": "Activity", "distance": "Distance", "fuel_economy": "Fuel economy",
           "hhv": "Site heat content (HHV)", "unit_conversion": "Unit conversion", "cc": "Carbon content", "mass": "Steam by weight",
           "energy": "Steam as energy", "share": "Consolidated share", "net_enthalpy": "Net steam enthalpy", "pressure_psig": "Steam pressure",
           "condensate_f": "Condensate return temperature", "efficiency": "Boiler thermal efficiency"}


def _label(input_id: str) -> str:
    input_id = plain(input_id)[0]  # PRO-128: an input of one part of a line names its part
    if input_id.startswith("ef."):
        return f"{input_id[3:]} emission factor"
    if input_id.startswith("ef2."):
        return f"{input_id[4:]} emission factor per MMBtu"
    if input_id.startswith("gwp."):
        return f"{input_id[4:]} GWP"
    if input_id.startswith("activity.total/"):
        return "Activity (one record)"
    if input_id.startswith("component_gwp."):
        return f"{input_id.split('.', 1)[1]} GWP"
    term, _, row = input_id.partition("/")
    if term in _TERM_LABELS:
        return f"{_TERM_LABELS[term]} {term}" + (" (one record)" if row else "")
    return _LABELS.get(input_id, input_id)


_TERM_LABELS = {"P_N": "New equipment charge", "C_N": "New equipment capacity", "P_S": "Added during service",
                "C_D": "Retired equipment capacity", "R_D": "Recovered from retired equipment"}


def _decided_inputs(item: DecidedLine) -> list[calc.Step]:
    """The inputs a reviewer decided for the line, as steps of its category line (so the Working sheet shows them):
    the value used, its unit, who decided it and why. A decided fuel economy also shows the distance it gave."""

    steps: list[calc.Step] = []
    key = str(item.line["key"])
    for entry in item.decided.applied:
        if entry.get("target") == "choice" and entry.get("moves_totals") and entry.get("id") == "grid_region":
            who = f"decided by {entry.get('decided_by') or 'a reviewer'}" + (
                f" on {entry['decided_at']}" if entry.get("decided_at") else "")
            why = f": {entry['reason_given']}" if entry.get("reason_given") else ""
            steps.append(calc.Step(f"Decided choice: Grid region ({key})",
                                   "line worked on the emission factors of the chosen eGRID subregion",
                                   {"grid region": {"value": str(entry.get("value")), "unit": "",
                                                    "source": f"{who}{why}"}}, item.figures.sum_co2e_t, "t CO2e"))
            continue
        if entry.get("target") != "input" or isinstance(entry.get("value"), bool) or not isinstance(
                entry.get("value"), (int, float)):
            continue  # a chosen equation is a choice, not an input
        if item.figures.part is not None and entry.get("id") == "hhv":  # PRO-132: the other part's, on its own category line
            continue
        who = f"decided by {entry.get('decided_by') or 'a reviewer'}" + (
            f" on {entry['decided_at']}" if entry.get("decided_at") else "")
        why = f": {entry['reason_given']}" if entry.get("reason_given") else ""
        held = f" ({entry['uses']})" if entry.get("uses") else ""
        value, unit = float(entry["value"]), str(entry.get("unit") or "")
        name = _label(str(entry["id"]))
        steps.append(calc.Step(f"Decided input: {name} ({key})", "used in place of the calculated value",
                               {name: {"value": value, "unit": unit, "source": f"{who}{why}{held}"}}, value, unit))
        if entry["id"] == "fuel_economy":
            ch4 = item.figures.rows.get("CH4")
            if ch4 is not None:
                miles = float(ch4["activity"])
                steps.append(calc.Step(f"Distance from the decided fuel economy ({key})", "Fuel x fuel economy",
                                       {"fuel": {"value": item.figures.activity, "unit": "gal", "source": None},
                                        "fuel economy": {"value": value, "unit": unit, "source": f"{who}{why}"}},
                                       miles, "mi"))
    return steps


def _market(market: calc.CategoryResult | None, location_lines: list[calc.LineResult],
            location: calc.CategoryResult, usable: list[tuple[DecidedLine, int]],
            facilities: list[calc.FacilityElectricity], certificates: list[calc.Certificate],
            ref: EmissionFactorReference) -> tuple[bool, calc.CategoryResult | None]:
    """Market-based electricity on the decided MWh and factors: (True, the new result), (True, None) when there is
    none to move, or (False, None) when it cannot be calculated again (then nothing is applied)."""

    if market is None:
        return True, None
    if any(f.consumption.unit not in ("MWh", "kWh") for f in facilities):
        return False, None
    mwh = {f.facility: float(f.consumption.value) / (1000 if f.consumption.unit == "kWh" else 1) for f in facilities}
    if set(mwh) != {line.key for line in location.lines}:
        return False, None
    changed: set[str] = set()
    picked: dict[str, str] = {}  # facility -> the subregion a reviewer chose on its line
    for item, position in usable:
        facility = location.lines[position].key
        mwh[facility] += item.figures.activity - item.activity
        changed.add(facility)
        picked.update({facility: str(e.get("value")) for e in item.decided.applied if e.get("target") == "choice"
                       and e.get("moves_totals") and e.get("id") == "grid_region"})
    # a residual mix goes by the subregion the electricity is consumed in, so it follows the one chosen
    facilities = [replace(f, residual=scope2_source.residual_factors(ef_source.SOURCE_IDS, picked[f.facility]))
                  if f.residual is not None and f.facility in picked and not market.details.get("residual_unread") else f
                  for f in facilities]
    try:
        rerun = calc.electricity_market_based(
            [replace(f, consumption=calc.Measure(mwh[f.facility], "MWh", f.consumption.source)) for f in facilities],
            certificates, ref, gwp_set=market.gwp_set,
            uncounted_mwh=float(market.details.get("uncounted_mwh", 0.0)))
    except (calc.CalculationError, EmissionFactorNotFoundError):
        return False, None
    coverage = float(rerun.details["coverage"])
    residual = {f.facility for f in facilities if f.residual is not None}
    by_key = {line.key: line for line in location_lines}
    flags_of = {line.key: line.flags for line in market.lines}
    for line in rerun.lines:
        line.flags = sorted({*line.flags, *flags_of.get(line.key, [])})
        if line.key not in changed:
            continue
        if line.key in residual:  # the decided factor is location-based: market-based keeps the residual mix
            line.flags = sorted({*line.flags, FLAG})
            continue
        decided = by_key[line.key]
        for gas in calc.GASES:  # a decided factor: the market-based remainder uses it as the location-based does
            worked = decided.mass_t.get(gas, 0.0) * (1 - coverage)
            if not math.isclose(worked, line.mass_t.get(gas, 0.0), rel_tol=1e-12, abs_tol=0.0):
                line.steps.append(calc.Step(f"{gas} after {STEP.lower()}", "decided location-based mass x "
                                            "(1 - coverage)", {"location-based": {"value": decided.mass_t.get(gas, 0.0),
                                                                                  "unit": "t", "source": STEP},
                                                               "coverage": {"value": coverage, "unit": "fraction",
                                                                            "source": None}}, worked, "t"))
                line.mass_t[gas] = worked
        line.flags = sorted({*line.flags, FLAG})
    rerun.details = {**market.details, **{k: v for k, v in rerun.details.items() if k != "inputs"}}
    result = calc.retotal(rerun, rerun.lines, ref, [*market.flags, FLAG])
    result.flags = sorted(set(result.flags))
    return True, result


# --- fugitive refrigerants (C4) ---------------------------------------------------------------------------------------
FUGITIVE = "fugitive_refrigerants"
DECIDED_GWP_SOURCE = "Component GWPs decided on the calculation lines"
NEGATIVE = "negative_refrigerant_emissions"


def _first_decided(item: DecidedLine) -> datetime:
    """When the line's earliest applied decision was made, in UTC (a time without a zone is taken as UTC); the latest
    possible time when none says or none can be read, so such a line comes last."""

    times: list[datetime] = []
    for entry in item.decided.applied:
        text = str(entry.get("decided_at") or "").strip()
        try:
            at = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            continue
        times.append(at.astimezone(UTC) if at.tzinfo else at.replace(tzinfo=UTC))
    return min(times) if times else datetime.max.replace(tzinfo=UTC)


def fugitive_sums(lines: Iterable[Mapping[str, Any]], *, after_share: bool = True) -> dict[str, float]:
    """Σ of the fugitive lines' (and unplaced records') mass by refrigerant, each after its consolidated share (or
    before it: ``after_share=False``). A line whose refrigerant has no GWP holds no mass: the category does not count
    it either."""

    out: dict[str, float] = {}
    for line in lines:
        if line.get("counts_toward") != "fugitive":
            continue
        for gas, mass in (line["results"].get("mass_t") or {}).items():
            out[gas] = out.get(gas, 0.0) + (scaled(float(mass), line) if after_share else float(mass))
    return out


def _blend_figures(row: Mapping[str, Any]) -> tuple[float | None, float, dict[str, float]]:
    """What a decided line says its refrigerant counts on: the GWP, what a tonne of it excludes, and the component
    GWPs behind both."""

    gwp = row.get("gwp")
    return (float(gwp) if isinstance(gwp, (int, float)) else None, float(row.get("excluded_per_t") or 0.0),
            {c: float(v) for c, v in (row.get("components") or {}).items()})


def _same_figures(a: tuple[float | None, float, dict[str, float]],
                  b: tuple[float | None, float, dict[str, float]]) -> bool:
    def close(x: float | None, y: float | None) -> bool:
        return x is not None and y is not None and math.isclose(x, y, rel_tol=1e-12, abs_tol=0.0)

    return close(a[0], b[0]) and close(a[1], b[1]) and a[2].keys() == b[2].keys() and all(
        close(v, b[2][c]) for c, v in a[2].items())


def _reference_figures(gas: str, gwp_set: str, record: Mapping[str, Any], row: Mapping[str, Any],
                       ref: EmissionFactorReference) -> tuple[float | None, float, dict[str, float]]:
    """The same three for a line nothing was decided on: the category's GWP and excluded part, the reference's
    component GWPs."""

    components: dict[str, float] = {}
    for component in row.get("components") or {}:
        try:
            components[component] = float(ref.gwp(component, gwp_set, source="fugitive_refrigerants").value)
        except LookupError:
            continue  # none in the set: a line giving one differs
    return (float(record["value"]), float(record.get("excluded_per_t") or 0.0), components)


def _every_line_gives(gas: str, figures: tuple[float | None, float, dict[str, float]], decided: list[DecidedLine],
                      every: list[dict[str, Any]]) -> bool:
    """True when each line of ``gas`` with service records is decided, and each gives these figures."""

    given = {id(d.line): d.figures.rows.get(gas) or {} for d in decided if d.sub[0] == gas}
    lines = [ln for ln in every if ln.get("counts_toward") == "fugitive" and (ln.get("smb") or {}).get("gas") == gas
             and (ln.get("step1") or {}).get("rows")]
    return all(id(ln) in given and _same_figures(_blend_figures(given[id(ln)]), figures) for ln in lines)


def _apply_fugitive(categories: dict[str, calc.CategoryResult | None], mine: list[DecidedLine],
                    every: list[dict[str, Any]], tolerance: float, ref: EmissionFactorReference) -> list[DecidedLine]:
    """The fugitive category moved by its lines' decisions. A refrigerant the category counted takes each decided
    line's change of mass, and what decided component GWPs make of it (its GWP, the excluded part, the split) once
    every line of it gives the same component GWPs. A refrigerant it could not count (no GWP) is counted from the lines
    whose component GWPs are decided, at the blend GWP they give; every such line of one refrigerant must give the same
    component GWPs. Then the category is totalled again as ``calc.refrigerants`` totals it."""

    category = categories.get(FUGITIVE)
    counted = {line.key: float(line.mass_t.get(line.key, 0.0)) for line in category.lines} if category else {}
    sums = fugitive_sums(every, after_share=False)
    # a refrigerant missing on one side counts 0 there (a line with the company's figures and no record holds 0 t)
    if (category is not None and len(counted) != len(category.lines)) or any(
            not _close(sums.get(gas, 0.0), counted.get(gas, 0.0)) for gas in {*sums, *counted}):
        for item in mine:
            _refuse(item, "category_does_not_add_up", "Not applied: this category's lines do not add up to its "
                    "total, so a change on one line cannot be counted. Check the lines marked as not calculated.")
        return []
    gwp: dict[str, dict[str, Any]] = {k: dict(v) for k, v in (category.gwp if category else {}).items()}
    added: dict[str, tuple[tuple[float | None, float, dict[str, float]], DecidedLine]] = {}
    usable: list[DecidedLine] = []
    # A refrigerant counted for the first time takes the GWP of the line decided first (then by line key): every later
    # line of it with another GWP is refused, naming that line, whatever order the lines are built in.
    for item in sorted(mine, key=lambda d: (_first_decided(d), str(d.line.get("key")))):
        gas = item.sub[0]
        decided_gwp = (item.figures.rows.get(gas) or {}).get("gwp")
        if not isinstance(decided_gwp, (int, float)) or gas not in item.figures.mass_t:
            _refuse(item, "could_not_count", "Not applied: the decision could not be counted in the totals.")
        elif gas in counted:
            row = item.figures.rows[gas]
            same_gwp = math.isclose(float(decided_gwp), float(gwp[gas]["value"]), rel_tol=1e-12, abs_tol=0.0)
            if "components" not in row:
                if same_gwp:
                    usable.append(item)
                else:
                    _refuse(item, "could_not_count", "Not applied: the line's GWP is not the one its category uses.")
                continue
            figures = _blend_figures(row)
            as_calculated = _reference_figures(
                gas, str((category.gwp_set if category else None) or "AR5"), gwp[gas], row, ref)
            if _same_figures(figures, as_calculated) or _every_line_gives(gas, figures, mine, every):
                usable.append(item)
            else:
                what = "the same component GWPs" if same_gwp else f"{float(decided_gwp):,.6g}"
                # Kept when saved (the decision route): the other lines can only be decided one at a time.
                if (rest := _refuse_gwps(item, "gwp_waits_for_other_lines",
                        f"Not applied: one refrigerant counts on one GWP, and another {gas} line does not give "
                        f"{what}. Decide the same component GWPs on every {gas} line.")) is not None:
                    usable.append(rest)
        elif gas in added and not _same_figures(added[gas][0], _blend_figures(item.figures.rows[gas])):
            first = added[gas][1].line
            _refuse_gwps(item, "gwp_differs_between_lines",
                    f"Not applied: the {gas} line at {first.get('label') or first.get('key')} was decided first, with "
                    f"component GWPs that give {gas} a GWP of {added[gas][0][0]:,.6g}. Decide the same component GWPs "
                    f"here, or change that line's.")
        else:
            added.setdefault(gas, (_blend_figures(item.figures.rows[gas]), item))
            usable.append(item)
    if not usable:
        return []
    for item in usable:
        gas = item.sub[0]
        row = item.figures.rows[gas]
        if "components" not in row:
            continue
        record = gwp.setdefault(gas, {})
        if gas in counted and not math.isclose(float(row["gwp"]), float(record["value"]), rel_tol=1e-12, abs_tol=0.0):
            record.update(value=float(row["gwp"]), source=DECIDED_GWP_SOURCE)
        record["components"] = row["components"]
        record.pop("excluded_per_t", None)
        if row["excluded_per_t"]:
            record["excluded_per_t"] = row["excluded_per_t"]
    new_lines = {line.key: copy.deepcopy(line) for line in category.lines} if category else {}
    details = copy.deepcopy(category.details) if category else {}
    for item in usable:
        gas = item.sub[0]
        line = new_lines.get(gas)
        if line is None:  # a refrigerant counted for the first time, from its decided lines
            line = new_lines[gas] = calc.LineResult(gas, {gas: calc.REFRIGERANT_EQUATION}, {gas: 0.0})
            own = (added[gas][1].line.get("smb") or {}).get("gwp")  # a GWP the line had (no record yet), else decided
            gwp.setdefault(gas, {}).update(
                value=added[gas][0][0], source=own.get("source") if own else DECIDED_GWP_SOURCE)
        if gas in added:  # the Working sheet lists the records it counted, as for every other refrigerant
            entry = next((e for e in details.setdefault("inputs", []) if e.get("fuel") == gas), None)
            if entry is None:
                entry = {"fuel": gas, "unit": item.line["smb"]["unit"], "quantity": 0.0, "documents": []}
                details["inputs"].append(entry)
            entry["quantity"] += item.figures.activity_total
            entry["documents"].extend({"document_id": r["document_id"], "record": r.get("record"),
                                       "service_type": r.get("service_type"), "quantity": r["counted_quantity"],
                                       "unit": r["unit"]} for r in item.line["step1"]["rows"])
        before = float(item.line["results"]["mass_t"].get(gas, 0.0))
        delta = item.figures.mass_t[gas] - before
        old = line.mass_t.get(gas, 0.0)
        line.mass_t[gas] = old + delta
        line.steps.extend(_decided_inputs(item))
        line.steps.append(calc.Step(f"{gas} after {STEP.lower()}", "calculated + (decided - calculated) per line",
                                    {"calculated": {"value": old, "unit": "t", "source": None},
                                     str(item.line["key"]): {"value": delta, "unit": "t", "source": STEP}},
                                    line.mass_t[gas], "t"))
        value = float(gwp[gas]["value"])
        line.steps.append(calc.Step(f"{gas} in CO2e", "mass x GWP", {  # the last step: the refrigerant's CO2e
            "mass": {"value": line.mass_t[gas], "unit": "t", "source": None},
            "GWP": {"value": value, "unit": "", "source": gwp[gas]["source"]}}, line.mass_t[gas] * value, "t CO2e"))
        line.flags = sorted(({*line.flags, FLAG} - {NEGATIVE}) | ({NEGATIVE} if line.mass_t[gas] < 0 else set()))
    ordered = list(new_lines.values())
    totals = {line.key: line.mass_t[line.key] for line in ordered}
    co2e = {line.key: line.steps[-1].result for line in ordered}
    total = sum(co2e.values())
    summary = calc.Step("Total refrigerant emissions in CO2e", "sum of each refrigerant's emissions in CO2e",
                        {k: {"value": v, "unit": "t CO2e", "source": None} for k, v in co2e.items()}, total, "t CO2e")
    flags = {*(category.flags if category else []), FLAG} - {NEGATIVE}
    flags |= {f for line in ordered for f in line.flags}
    gwp_set = category.gwp_set if category else str(usable[0].line["smb"]["gwp_set"])
    categories[FUGITIVE] = calc.CategoryResult(FUGITIVE, ordered, totals, co2e, total, gwp, 0.0, [summary],
                                               sorted(flags), details, gwp_set)
    for item in usable:
        item.write(tolerance)
    return usable


# --- purchased steam (C9) ---------------------------------------------------------------------------------------------
STEAM_LOCATION, STEAM_MARKET = "purchased_steam_location_based", "purchased_steam_market_based"
STEAM_MARKET_FLAG = "no_supplier_factor_market_equals_location"
STEAM_SUPPLIER_FLAG = "supplier_factor_decided_on_lines"
STEAM_FACILITY_FLAG = "supplier_factor_decided_for_facility"
SUPPLIER_OPTIONS = ("supplier_specific", "chp_allocated")


def _facility_line(lines: list[calc.LineResult], facility: str) -> calc.LineResult | None:
    """The category line of ``facility`` (added at 0 when the category did not count it); None when it has two."""

    found = [line for line in lines if line.key == facility]
    if len(found) > 1:
        return None
    if not found:  # steam by weight the category could not count: from the line's decided enthalpy
        found = [calc.LineResult(facility, {gas: "Emissions = MMBtu x EF" for gas in calc.GASES},
                                 dict.fromkeys(calc.GASES, 0.0), steps=[])]
        lines.append(found[0])
    return found[0]


def _apply_steam(categories: dict[str, calc.CategoryResult | None], mine: list[DecidedLine],
                 every: list[dict[str, Any]], ref: EmissionFactorReference, tolerance: float) -> list[DecidedLine]:
    """Location- and market-based purchased steam moved by their lines' decisions, facility by facility and gas by gas;
    a facility the category did not count is added from its lines. A physical supplier or CHP factor moves both; a
    supplier factor resting on a contractual instrument moves market-based only (location-based takes the line's
    location working). Market-based stops saying it has no supplier factor only once every facility counts one; until
    then each facility that does is noted."""

    location = categories.get(STEAM_LOCATION)
    if not adds_up(line_sums(every, "steam", after_share=False), location):
        for item in mine:
            _refuse(item, "category_does_not_add_up", "Not applied: this category's lines do not add up to its "
                    "total, so a change on one line cannot be counted. Check the lines marked as not calculated.")
        return []
    gwp_set = location.gwp_set if location is not None else str(mine[0].line["steam"]["gwp_set"])
    base = location if location is not None else calc.purchased_thermal(STEAM_LOCATION, [], ref, gwp_set=gwp_set)
    market = categories.get(STEAM_MARKET)
    market_base = market if market is not None else calc.purchased_thermal(
        STEAM_MARKET, [], ref, gwp_set=gwp_set, flags=[STEAM_MARKET_FLAG])
    new_lines = [copy.deepcopy(line) for line in base.lines]
    market_lines = [copy.deepcopy(line) for line in market_base.lines]
    usable: list[DecidedLine] = []
    supplier: set[str] = set()  # the facilities whose decided line counts a supplier or CHP factor
    for item in mine:
        if item.figures.runs:  # a line that holds bills of a site left out: each facility's part on its own entry
            pairs = [(_facility_line(new_lines, sub[0]), _facility_line(market_lines, sub[0])) for sub, *_ in item.runs]
            if any(line is None for pair in pairs for line in pair):
                _refuse(item, "no_category_line", "Not applied: the category has no single entry for this line's facility.")
                continue
            for (here, there), (_, before, _), run in zip(pairs, item.runs, item.figures.runs, strict=True):
                assert here is not None and there is not None
                one = replace(item, line={**item.line, "results": {**item.line["results"], "mass_t": before}})
                _shift(here, replace(one, figures=replace(item.figures, mass_t=run["mass_t"])))
                _shift(there, replace(one, figures=replace(item.figures, mass_t=run["market_mass_t"])))
                if run["option"] in SUPPLIER_OPTIONS:
                    supplier.add(here.key)
                    there.flags = sorted({*there.flags, STEAM_FACILITY_FLAG})
            usable.append(item)
            continue
        here, there = _facility_line(new_lines, item.sub[0]), _facility_line(market_lines, item.sub[0])
        if here is None or there is None:
            _refuse(item, "no_category_line", "Not applied: the category has no single entry for this line's facility.")
            continue
        summary = item.figures.rows.get("steam") or {}
        _shift(here, item)
        contractual = summary.get("market")
        if contractual:  # market-based only: the supplier's contractual factor
            _shift(there, replace(item, figures=replace(item.figures, mass_t=dict(contractual["mass_t"]))))
        else:
            _shift(there, item)
        if summary.get("option") in SUPPLIER_OPTIONS:
            supplier.add(item.sub[0])
            there.flags = sorted({*there.flags, STEAM_FACILITY_FLAG})  # the per-line note
        usable.append(item)
    if not usable:
        return []
    categories[STEAM_LOCATION] = _retotal_steam(base, new_lines, ref, location is None)
    moved = _retotal_steam(market_base, market_lines, ref, market is None)
    # A flag never contradicts the figure: "no supplier factor" goes only once every facility counts one; until then it
    # stays, and each facility that does carries its own note.
    if supplier and all(line.key in supplier for line in market_lines):
        moved.flags = sorted((set(moved.flags) - {STEAM_MARKET_FLAG}) | {STEAM_SUPPLIER_FLAG})
    categories[STEAM_MARKET] = moved
    for item in usable:
        item.write(tolerance)
    return usable


def _retotal_steam(base: calc.CategoryResult, lines: list[calc.LineResult], ref: EmissionFactorReference,
                   new: bool) -> calc.CategoryResult:
    result = calc.retotal(base, lines, ref, [FLAG])
    if new:  # the Working sheet lists what the lines counted
        result.details = {**result.details, "inputs": []}
    result.flags = sorted(set(result.flags))
    return result
