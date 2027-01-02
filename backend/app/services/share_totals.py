"""Category totals after each line's consolidated share (BE-11b).

Claire's ruling (30 Nov): the consolidated share is applied at each facility and fuel calculation line; the category and
scope totals just add those lines up, with no percentage at their own level. The categories are built from the evidence
before the lines exist (and pooled across facilities: one stationary line per fuel), so this step runs *after* the
lines and after the reviewer's decisions on them (``line_totals.apply``), and lays the categories out again:

    category line (a fuel, a facility or a refrigerant) = Σ over the calculation lines it holds of line × share

Each line's pre-share figures stay on the line (``results.mass_t``, ``gas_co2e_t``, ``sum_co2e_t``); its share-adjusted
ones are ``results.share_adjusted`` (stationary) and ``results.total_co2e_t``. The scope totals, the comparisons, the
roll-up, the lock annotations and the workpaper export all read the categories, so they add up share-adjusted lines too.

Nothing is rounded. With every share at 100 this module changes nothing (it returns before touching a category), so
such an engagement's output is what it was. A category whose lines do not add up to its pre-share figures (a line that
could not be calculated, say) is left as it was and reported in ``needs_input`` (``consolidated_share``): never half
applied, never guessed.

Not covered, by design: purchased heating (hot water) has no calculation lines, so no share applies to it
(TODO(BE-11b): lines for it); a mobile line on a facility's biogenic line (a vehicle group's CH4 and N2O do not follow
fuel) is reported, not applied.

Market-based electricity and steam: the certificate coverage is worked on the facilities' full consumption (it always
was); each facility's remainder is then taken at its share, so market-based moves by the same per-gas ratio as its
location-based line (TODO(BE-11b): ask Claire whether the certificates are also consolidated at the facility's share).
"""

from __future__ import annotations

import copy
import math
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from backend.app.reference.emission_factor_loader import DEFAULT_SOURCE_ID, EmissionFactorReference
from backend.app.services import emissions_calculator as calc
from backend.app.services.calc_trace.fugitive import NO_GWP_FLAG
from backend.app.services.recalculation_lines import Built, DecidedLine

FLAG = "consolidated_share_applied"
FUGITIVE = "fugitive_refrigerants"
STATIONARY = "stationary_combustion"
LOCATION = {"electricity": "purchased_electricity_location_based", "steam": "purchased_steam_location_based"}
MARKET = {"electricity": "purchased_electricity_market_based", "steam": "purchased_steam_market_based"}
ROLLUP_SOURCE = {"stationary": "stationary_combustion", "electricity": "purchased_electricity",
                 "steam": "purchased_steam", "fugitive": "fugitive_refrigerants", "mobile": "mobile_combustion"}
FAMILY_OF = {"stationary": "stationary", "mobile": "mobile", "purchased_energy": "electricity", "steam": "steam",
             "fugitive": "fugitive"}
REL_TOL = 1e-9
Part = tuple[tuple[str, ...], dict[str, float], float]


def _close(a: float, b: float) -> bool:
    # two unknown figures (NaN: no factor or no GWP accepted) agree
    return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=REL_TOL) or (a != a and b != b)


def _nothing(mass: float) -> bool:
    """No figure for the category to hold: zero, or unknown (NaN)."""

    return _close(mass, 0.0) or mass != mass


def share_of(line: Mapping[str, Any]) -> float:
    """A line's share for the totals. A line with no share yet (``share_unmapped``) counts 0: the totals are then a
    lower bound, and an open item says so."""

    value = line.get("consolidated_share_pct", 100.0)
    return 0.0 if value is None else float(value)


def scaled(value: float, line: Mapping[str, Any]) -> float:
    """``value × share``, written as ``panel_shape.share_adjusted`` writes it, so a line and its category agree bit for
    bit; a line at 100 gives its figure back untouched."""

    share = share_of(line)
    return value if share == 100.0 else value * (share / 100.0)


def _parts(line: dict[str, Any], family: str, built: Built, decided: dict[int, DecidedLine]) -> list[Part] | None:
    """What the line's runs gave, by the category line that holds each, as the line stands now (decided figures in
    place of the calculated ones). None when it cannot be told."""

    results = line["results"]
    if id(line) in decided:  # the decided figures are the line's single run
        item = decided[id(line)]
        own = item.figures.part
        if own is not None:  # PRO-132: of two parts, the decided one and the other as calculated
            held = built.parts.get(id(line))
            return None if held is None else [
                (item.sub, {g: float(v) for g, v in own.mass_t.items()}, own.biogenic_co2_t),
                *(p for p in held if p[0] != item.sub)]
        mass = results["mass_t"]
        return [(item.sub, {g: float(v) for g, v in mass.items()}, float(results.get("biogenic_co2_t") or 0.0))]
    if family == "fugitive":
        if (line.get("smb") or {}).get("mixed"):
            return None  # one balance per refrigerant: a line holding two has no total to share
        gas = str(line["smb"]["gas"])
        return [((gas,), {g: float(v) for g, v in (results.get("mass_t") or {}).items()}, 0.0)]
    if family == "steam":
        return [((str(line["steam"]["facility"]),), {g: float(v) for g, v in (results.get("mass_t") or {}).items()},
                 0.0)]
    return built.parts.get(id(line))


def _key_of(family: str, sub: tuple[str, ...], source: str) -> tuple[str, ...]:
    """The category line a run sits in: its fuel, base unit and source (stationary), else its facility or
    refrigerant."""

    return (*sub, source) if family in ("stationary", "mobile") else (sub[0],)


def _line_label(line: Mapping[str, Any]) -> str:
    return f"{line.get('label') or line.get('level2') or line.get('key')}"


def _source_text(line: Mapping[str, Any]) -> str:
    source = line.get("consolidated_share_source") or {}
    if source.get("kind") == "methodology":
        return (f"Methodology review, {source.get('approach')}: "
                + ("every facility counts in full" if source.get("basis") == "control" else "the facility's entered share"))
    if source.get("kind") == "per_bill":
        return f"Methodology review, {source.get('approach')}: each record at its own facility's share"
    if source.get("kind") == "excluded_site":
        return "Regions or specific facilities excluded from organizational boundary"
    if source.get("kind") == "entered":
        return "entered by a reviewer for this line"
    if source.get("kind") == "none":
        return "no facility on this line, counted in full"
    if source.get("kind") == "unmapped":
        return f"Methodology review, {source.get('approach')}: no share entered for this facility"
    return "No approach accepted yet, counted in full"


def apply(categories: dict[str, calc.CategoryResult | None], built: Built, *, ref: EmissionFactorReference
          ) -> list[dict[str, Any]]:
    """Lay the categories out again from the share-adjusted lines (in place). Returns the open items for what could not
    be applied (empty when every share is 100, or all were applied)."""

    lines = [*built.lines, *built.unplaced]

    def below(line: Mapping[str, Any]) -> bool:  # PRO-97: a shared line's runs each have their own share
        return share_of(line) != 100.0 or any(pct != 100.0 for *_, pct in built.run_shares.get(id(line), ()))

    if not any(below(line) for line in lines if line.get("counts_toward")):
        return []
    applied = {id(d.line): d for d in built.decided if "reviewer_decisions_applied" in d.line.get("flags", [])}
    by_family: dict[str, list[dict[str, Any]]] = {}
    for line in lines:
        family = FAMILY_OF.get(str(line.get("counts_toward")))
        if family is not None and line.get("results") is not None and id(line) not in built.unfigured:  # in no total
            by_family.setdefault(family, []).append(line)
    open_items: list[dict[str, Any]] = []
    for family, members in by_family.items():
        if not any(below(line) for line in members):
            continue
        if all(line.get("status") == "no_factor_in_source" for line in members):
            continue  # R-4: the Scope 2 source has no factor for the family: nothing to adjust, its own open item says so
        done = False
        if family in ("stationary", "electricity", "steam") or (
                family == "mobile" and any(id(line) in built.per_record for line in members)):  # PRO-97
            done = _apply_gases(categories, family, members, built, applied, ref)
        elif family == "fugitive":
            done = _apply_fugitive(categories, members, built, applied)
        if not done:
            open_items.append({
                "kind": "consolidated_share", "key": f"consolidated_share:{family}", "category": ROLLUP_SOURCE[family],
                "message": "The consolidated share of a facility below 100% could not be applied to this category's "
                           "totals: its calculation lines do not add up to the category. Check the lines marked as "
                           "not calculated. Its total is not share-adjusted until they do."})
    return open_items


def _gather(family: str, members: list[dict[str, Any]], built: Built, applied: dict[int, DecidedLine]
            ) -> dict[tuple[str, ...], list[tuple[dict[str, Any], dict[str, float], float]]] | None:
    """Per category line: (the calculation line, its mass by gas, its biogenic CO2) for every line that holds a run of
    it. None when a line's runs cannot be told."""

    grouped: dict[tuple[str, ...], list[tuple[dict[str, Any], dict[str, float], float]]] = {}
    for line in members:
        source = built.sources.get(id(line), DEFAULT_SOURCE_ID)
        runs = built.run_shares.get(id(line))
        if runs and id(line) not in applied:  # PRO-97: each run at its own share
            for sub, mass, biogenic, pct in runs:
                view = {**line, "consolidated_share_pct": pct, "line_share_pct": share_of(line)}
                grouped.setdefault(_key_of(family, sub, source), []).append((view, mass, biogenic))
            continue
        if id(line) in applied and applied[id(line)].figures.runs:  # decided, run by run
            for (sub, *_), run in zip(applied[id(line)].runs, applied[id(line)].figures.runs, strict=True):
                view = {**line, "consolidated_share_pct": run["share"], "line_share_pct": share_of(line)}
                grouped.setdefault(_key_of(family, sub, source), []).append(
                    (view, run["mass_t"], run.get("biogenic_co2_t", 0.0)))
            continue
        parts = _parts(line, family, built, applied)
        if parts is None:
            return None
        figures = applied[id(line)].figures if id(line) in applied else None
        if figures is not None and figures.part is not None:  # PRO-97: of two parts, each at its own share
            for index, (sub, mass, biogenic) in enumerate(parts):
                held = figures.part.row_share_pct if index == 0 else figures.other_share_pct  # both set by two_parts
                view = {**line, "consolidated_share_pct": held, "line_share_pct": share_of(line)}
                grouped.setdefault(_key_of(family, sub, source), []).append((view, mass, biogenic))
            continue
        for sub, mass, biogenic in parts:
            grouped.setdefault(_key_of(family, sub, source), []).append((line, mass, biogenic))
    return grouped


def _category_line(category: calc.CategoryResult, family: str, key: tuple[str, ...]) -> int | None:
    if family in ("stationary", "mobile"):
        inputs = category.details.get("inputs") or []
        if len(inputs) != len(category.lines):
            return None
        found = [i for i, item in enumerate(inputs)
                 if (item.get("fuel"), item.get("unit"), item.get("ef_source", DEFAULT_SOURCE_ID)) == key]
    else:
        found = [i for i, line in enumerate(category.lines) if line.key == key[0]]
    return found[0] if len(found) == 1 else None


def _apply_gases(categories: dict[str, calc.CategoryResult | None], family: str, members: list[dict[str, Any]],
                 built: Built, applied: dict[int, DecidedLine], ref: EmissionFactorReference) -> bool:
    name = {"stationary": STATIONARY, "mobile": "mobile_combustion"}.get(family) or LOCATION[family]
    category = categories.get(name)
    grouped = _gather(family, members, built, applied)
    if grouped is None:
        return False
    if category is None:  # nothing counted: the lines must hold nothing either
        return all(_nothing(m.get(g, 0.0)) for parts in grouped.values() for _, m, _ in parts for g in calc.GASES)
    new_lines = [copy.deepcopy(line) for line in category.lines]
    ratios: dict[str, dict[str, float]] = {}  # facility -> per-gas ratio (new / old), for the market-based category
    seen: set[int] = set()
    touched: list[dict[str, Any]] = []
    from_zero = False  # a share turned a zero total into a figure
    for key, parts in grouped.items():
        position = _category_line(category, family, key)
        if position is None:
            if any(not _close(m.get(g, 0.0), 0.0) for _, m, _ in parts for g in calc.GASES):
                return False  # lines hold mass the category has no line for
            continue
        seen.add(position)
        old = category.lines[position]
        pre = {g: sum(m.get(g, 0.0) for _, m, _ in parts) for g in calc.GASES}
        if not all(_close(pre[g], old.mass_t.get(g, 0.0)) for g in calc.GASES) or not _close(
                sum(b for _, _, b in parts), old.biogenic_co2_t):
            return False
        if all(share_of(line) == 100.0 for line, _, _ in parts):
            continue  # this category line is exactly as the calculator made it
        if all(share_of(line) > 0.0 and biogenic == 0.0 and all(mass.get(g, 0.0) == 0.0 for g in calc.GASES)
               for line, mass, biogenic in parts):
            continue  # a part of a real 0 is 0: not marked as taken to nothing by its share
        line_out = new_lines[position]
        for gas in calc.GASES:
            new = sum(scaled(m.get(gas, 0.0), line) for line, m, _ in parts)
            if new != old.mass_t.get(gas, 0.0):
                line_out.steps.append(calc.Step(
                    f"{gas} after the consolidated share", "Σ (calculation line × its consolidated share)",
                    {_line_label(line): {"value": scaled(m.get(gas, 0.0), line), "unit": "t",
                                         "source": f"{share_of(line):g}% ({_source_text(line)})"}
                     for line, m, _ in parts}, new, "t"))
            # an unknown figure (NaN) gives an unknown ratio: the market-based figure it moves stays unknown
            ratios.setdefault(old.key, {})[gas] = new / old.mass_t[gas] if old.mass_t.get(gas, 0.0) != 0.0 else 1.0
            from_zero = from_zero or (old.mass_t.get(gas, 0.0) == 0.0 and new != 0.0)
            line_out.mass_t[gas] = new
        line_out.biogenic_co2_t = sum(scaled(b, line) for line, _, b in parts)
        line_out.flags = sorted({*line_out.flags, FLAG})
        touched.extend(line for line, _, _ in parts if share_of(line) != 100.0)
    for position, line in enumerate(category.lines):  # a line of the category no calculation line holds (one that
        if position not in seen and (  # failed to build, say) would keep its full figure beside share-adjusted ones
                any(not _close(line.mass_t.get(g, 0.0), 0.0) for g in calc.GASES)
                or not _close(line.biogenic_co2_t, 0.0)):
            return False
    if from_zero:
        return False  # it cannot be carried to market-based by a ratio
    if category.details.get(calc.LINE_GWP):  # PRO-114: what a GWP entered on a line changes follows the line's share
        by_key = {str(line.get("key")): line for line in members}
        category = replace(category, details={**category.details, calc.LINE_GWP: [
            {**e, "co2e_t": scaled(float(e["co2e_t"]), {"consolidated_share_pct": e["share_pct"]} if "share_pct" in e
                                   else by_key[e["line_key"]])}
            for e in category.details[calc.LINE_GWP]]})
    result = calc.retotal(category, new_lines, ref, [FLAG])
    result.details = {**result.details, "consolidated_share": _lines_note(touched)}
    categories[name] = result
    market = categories.get(MARKET[family]) if family in MARKET else None
    if market is not None and ratios:
        moved = [copy.deepcopy(line) for line in market.lines]
        for line in moved:
            for gas, ratio in (ratios.get(line.key) or {}).items():
                if ratio != 1.0:
                    # a share of nothing is 0 even where the factor is unknown
                    line.mass_t[gas] = 0.0 if ratio == 0.0 else line.mass_t.get(gas, 0.0) * ratio
                    if math.isnan(line.mass_t[gas]):
                        continue
                    line.steps.append(calc.Step(
                        f"{gas} after the consolidated share", "market-based remainder x (share-adjusted / "
                        "calculated location-based mass)", {"ratio": {"value": ratio, "unit": "", "source": None}},
                        line.mass_t[gas], "t"))
            if line.key in ratios:
                line.flags = sorted({*line.flags, FLAG})
                if not any(math.isnan(mass) for mass in line.mass_t.values()):  # a 0% share: nothing is missing
                    line.flags = [f for f in line.flags if f != calc.NO_RESIDUAL_FLAG]
        moved_result = calc.retotal(market, moved, ref, [FLAG])
        if not any(calc.NO_RESIDUAL_FLAG in line.flags for line in moved_result.lines):
            moved_result.flags = [f for f in moved_result.flags if f != calc.NO_RESIDUAL_FLAG]
        moved_result.details = {**moved_result.details, "consolidated_share": _lines_note(touched)}
        categories[MARKET[family]] = moved_result
    return True


def _lines_note(touched: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for line in touched:
        key = str(line.get("key"))
        if key in seen:
            continue
        seen.add(key)
        out.append({"line_key": line.get("key"), "label": line.get("label"),
                    "share_pct": line.get("line_share_pct", share_of(line)),
                    "source": line.get("consolidated_share_source"),
                    "excluded_from_boundary": bool(line.get("excluded_from_boundary"))})
    return out


def _apply_fugitive(categories: dict[str, calc.CategoryResult | None], members: list[dict[str, Any]], built: Built,
                    applied: dict[int, DecidedLine]) -> bool:
    category = categories.get(FUGITIVE)
    grouped = _gather("fugitive", members, built, applied)
    if grouped is None:
        return False
    if category is None:
        return all(_nothing(m.get(g, 0.0)) for parts in grouped.values() for _, m, _ in parts for g in m)
    new_lines = {line.key: copy.deepcopy(line) for line in category.lines}
    touched: list[dict[str, Any]] = []
    held = {gas for (gas,) in grouped}
    if any(line.key not in held and not _close(line.mass_t.get(line.key, 0.0), 0.0) for line in category.lines):
        return False  # a refrigerant no calculation line holds (one that failed to build) keeps its full figure
    for (gas,), parts in grouped.items():
        old = next((x for x in category.lines if x.key == gas), None)
        pre = sum(m.get(gas, 0.0) for _, m, _ in parts)
        if old is None:
            if not _close(pre, 0.0):
                return False
            continue
        if not _close(pre, old.mass_t.get(gas, 0.0)):
            return False
        if all(share_of(line) == 100.0 for line, _, _ in parts):
            continue
        new = sum(scaled(m.get(gas, 0.0), line) for line, m, _ in parts)
        line_out = new_lines[gas]
        line_out.mass_t[gas] = new
        line_out.steps.append(calc.Step(
            f"{gas} after the consolidated share", "Σ (calculation line × its consolidated share)",
            {_line_label(line): {"value": scaled(m.get(gas, 0.0), line), "unit": "t",
                                 "source": f"{share_of(line):g}% ({_source_text(line)})"} for line, m, _ in parts},
            new, "t"))
        value = float(category.gwp[gas]["value"])
        line_out.steps.append(calc.Step(f"{gas} in CO2e", "mass x GWP", {
            "mass": {"value": new, "unit": "t", "source": None},
            "GWP": {"value": value, "unit": "", "source": category.gwp[gas]["source"]}}, new * value, "t CO2e"))
        negative = "negative_refrigerant_emissions"
        line_out.flags = sorted(({*line_out.flags, FLAG} - {negative}) | ({negative} if new < 0 else set()))
        touched.extend(line for line, _, _ in parts if share_of(line) != 100.0)
    ordered = list(new_lines.values())
    totals = {line.key: line.mass_t[line.key] for line in ordered}
    co2e = {line.key: line.steps[-1].result for line in ordered}
    total = sum(co2e.values())
    summary = calc.Step("Total refrigerant emissions in CO2e", "sum of each refrigerant's emissions in CO2e",
                        {k: {"value": v, "unit": "t CO2e", "source": None} for k, v in co2e.items()}, total, "t CO2e")
    flags = {*category.flags, FLAG} - {"negative_refrigerant_emissions"}
    flags |= {f for line in ordered for f in line.flags}
    categories[FUGITIVE] = calc.CategoryResult(
        FUGITIVE, ordered, totals, co2e, total, category.gwp, 0.0, [summary], sorted(flags),
        {**category.details, "consolidated_share": _lines_note(touched)}, category.gwp_set)
    return True


def drop_left_only(categories: dict[str, calc.CategoryResult | None], built: Built) -> None:
    """A category of 0 whose lines count nothing but hold bills of sites left out has no figure, as it would have
    without those bills: never a 0. A line with no figure of its own (its bills add up to 0 or less, or it waits for a
    GWP) counts nothing."""

    left: set[str] = set()
    counting: set[str] = set()
    for line in [*built.lines, *built.unplaced]:
        family = FAMILY_OF.get(str(line.get("counts_toward")))
        if family is not None:
            left.update([ROLLUP_SOURCE[family]] if id(line) in built.with_left else [])
            figured = line.get("results") is not None and NO_GWP_FLAG not in line["flags"]
            counting.update([ROLLUP_SOURCE[family]] if id(line) in built.counting and figured else [])
    for name, category in categories.items():
        source = name.removesuffix("_location_based").removesuffix("_market_based")
        source = "purchased_steam" if source == "purchased_heating" else source
        if category is not None and source in left - counting and not category.total_co2e \
                and not category.biogenic_co2_t:
            categories[name] = None


def certificate_items(certificates: list[Any], built: Built) -> list[dict[str, Any]]:
    """Certificates are allocated across the facilities' full consumption (coverage = certificates / total MWh), but a
    facility below 100% (or outside the boundary) is counted at its share. Whether certificates are consolidated at
    that share too is Claire's open question (TODO(BE-11b)), so today's maths stays and the result is never shown as
    complete without a review."""

    if not certificates:
        return []
    below = [line for line in [*built.lines, *built.unplaced]
             if share_of(line) != 100.0 and line.get("counts_toward") == "purchased_energy"  # electricity facilities
             and id(line) not in built.below_for_left_out]  # sites left out take no certificates
    if not below:
        return []
    names = sorted({str(line.get("label")) for line in below if line.get("label")})
    return [{"kind": "certificates_vs_boundary", "key": "certificates_vs_boundary", "category": "purchased_electricity",
             "facilities": names,
             "message": "Certificates are spread over every facility's full consumption, but "
                        f"{', '.join(names) or 'a facility'} counts at less than 100%. Whether the certificates are "
                        "consolidated at the same share is not decided yet: review the market-based Scope 2 figure "
                        "before relying on it."}]


def null_unmapped(built: Built) -> None:
    """A line whose facility has no entity yet shows no share-adjusted figure: its share, its total and its
    share-adjusted results are null (never 0), its comparison with the reported total is not judged, and its working
    is withheld. It counted 0 in every total (``share_of``), and an open item says so."""

    for line in [*built.lines, *built.unplaced]:
        if not line.get("share_unmapped"):
            continue
        line["consolidated_share_pct"] = None
        results = line.get("results")
        if isinstance(results, dict):
            results["total_co2e_t"] = None
            if "share_adjusted" in results:
                results["share_adjusted"] = None
            for key in ("company_total_co2e_t", "difference_to_company_t"):
                if key in results:
                    results[key] = None
        company = (line.get("company") or {}).get("results")  # the company's own total takes the same share
        if isinstance(company, dict) and "total_co2e_t" in company:
            company["total_co2e_t"] = None
        line["difference_t"] = line["difference_pct_of_base"] = None
        line["status"] = "not_reported" if line.get("status") != "not_reported" else line["status"]
        if "trace" in line:
            line["trace"] = None
