"""The recalculation responses the BE-11a unchanged-output test replays (stationary lines, with and without company
figures, a consolidated share and reviewer decisions). ``golden/stationary_recalculation_before_be11a.json`` was written
from the engine as it was before BE-11a; ``python -m backend.tests.services.calc_trace.panel_shape_snapshot <path>``
writes the current engine's output."""

from __future__ import annotations

import json
import re
import sys
from typing import Any

from backend.tests.services.calc_trace.recalc_scenarios import run, scenarios
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.calc_trace.test_stationary_equations import (
    COAL, COAL_KW, PROPANE, cc, coal_store, hhv, pick, propane_store,
)


KEPT = ("categories", "scope_totals", "comparisons")  # the roll-up BE-11a must leave alone


def _kept(response: dict[str, Any]) -> dict[str, Any]:
    out = {k: response[k] for k in KEPT}
    out["calculation_lines"] = [ln for ln in response["calculation_lines"] if ":stationary:" in ln["key"]]
    return out


def snapshot() -> dict[str, Any]:
    return {name: _kept(response) for name, response in _scenarios().items()}


def _scenarios() -> dict[str, Any]:
    out: dict[str, Any] = dict(scenarios())
    coal = coal_store()
    for name, events, extra in (
        ("coal_eq1", [], {}),
        ("coal_eq2_share_50", [hhv(), pick("CO2", "eq_2"), pick("CH4", "eq_2"), pick("N2O", "eq_2")],
         {"consolidated_shares": {"fac-kc01": 50.0}}),
        ("coal_eq3_share_0", [cc(), pick("CO2", "eq_3")], {"consolidated_shares": {"fac-kc01": 0.0}}),
        ("coal_edited_ef", [event(COAL, "input|ef.CO2|recomputed", "edited", 100.0, "kg/short_ton")], {}),
    ):
        out[name] = run(coal, line_decisions=events, **{**COAL_KW, **extra})
    out["propane"] = run(propane_store(), consolidated_shares={"fac-kc01": 100.0})
    out["propane_company"] = run(propane_store(), reported_activity={PROPANE: {"quantity": 2000, "unit": "gal"}},
                                 reported_lines={PROPANE: 13.0})
    return out


NEW_BLOCKS = ("results.gas.", "results.gas_total")
NEW_KEYS = {"depends_on", "display_unit", "display_name", "ef_source",  # "ef_source": a stationary line's source (BE-11e)
            # BE-11b: where each line's share comes from, and whether it is outside the boundary
            "box_equations", "period",  # PRO-112: the equation of each box, and a Step 1 record's Period / Date
            "consolidated_share_source", "excluded_from_boundary", "share_unmapped", "share_basis",
            "consolidation_approach", "company_source"}  # company_source: where the company figures came from
# What the share input said before BE-11b named its real source (Methodology review's approach, or Setup).
OLD_SHARE_SOURCE = {"kind": "methodology", "field": "consolidated_share", "label": "Consolidated share"}



# BE-11k: a Step 1 row says whether it is negative, has no date or crosses the period. Left at its usual value the row
# is what it was before, so a comparison with an older output drops these keys only when they hold the usual value.
BE11K_USUAL = {"operator": "+", "date_missing": False, "crosses_period": False, "outside_period": False, "period_boundary": None,
               "outside_period_items": []}


def without_g2_step1(value: Any) -> Any:
    """G2, added since: the Step 1 total per calculation (``runs``) and each Step 1 row's ``run`` and ``counted_in_run``,
    taken out of calculation lines only (a dict holding both ``step1`` and ``step3``), nowhere else."""

    if isinstance(value, dict):
        out = {k: without_g2_step1(v) for k, v in value.items()}
        step1 = out.get("step1")
        if "step3" in out and isinstance(step1, dict):
            out["step1"] = {**{k: v for k, v in step1.items() if k != "runs"},
                            **({"rows": [{k: v for k, v in r.items() if k not in ("run", "counted_in_run")}
                                         for r in step1["rows"]]} if isinstance(step1.get("rows"), list) else {})}
        return out
    if isinstance(value, list):
        return [without_g2_step1(v) for v in value]
    return value


def be11k_usual(key: str, value: Any) -> bool:
    return key in BE11K_USUAL and value == BE11K_USUAL[key] and type(value) is type(BE11K_USUAL[key])


def restore_share_source(value: Any) -> Any:
    """``value`` with every trace share input's source worded as it was before BE-11b (the figure is untouched)."""

    if isinstance(value, dict):
        if value.get("id") == "share" and isinstance(value.get("recomputed"), dict):
            value = {**value, "kind": "methodology", "recomputed": {**value["recomputed"], "source": OLD_SHARE_SOURCE}}
            if "why_not" in value:
                value["why_not"] = "the consolidated share is set under Recalculation inputs"
        return {k: restore_share_source(v) for k, v in value.items()}
    if isinstance(value, list):
        return [restore_share_source(v) for v in value]
    return value


def without_typed_share_echo(value: Any, drop_boundary_flag: bool = False) -> Any:
    """``value`` without what changed when the share typed in Setup stopped being read (MVP-437): the typed shares the
    calculation inputs echoed (``consolidated_shares``, now always empty: set to empty) and the source named on each line of a
    category's ``consolidated_share`` note. No figure is touched."""

    if isinstance(value, dict):
        return {k: (without_typed_share_echo([{a: b for a, b in n.items() if a != "source"} if isinstance(n, dict) else n
                                              for n in v], drop_boundary_flag) if k == "consolidated_share" and isinstance(v, list)
                    else without_typed_share_echo(v, drop_boundary_flag))
                for k, v in (({**value, "consolidated_shares": {}} if "unknown_line_keys" in value else value).items())}
    if isinstance(value, list):  # only for a fixture whose 0 share is now an approach's (``drop_boundary_flag``): the flag says so
        return [without_typed_share_echo(v, drop_boundary_flag) for v in value
                if not (drop_boundary_flag and v == "outside_consolidation_boundary")]
    if isinstance(value, str) and re.fullmatch(r"[0-9.]+% \(.+\)", value):  # "50% (where the share came from)"
        return value.split(" (")[0] + " (share source)"
    return value


def _strip(value: Any) -> Any:
    """``value`` as the engine gave it before BE-11a (and BE-11b's source fields): the new fields, blocks and the
    share-adjusted results taken out."""

    if isinstance(value, dict):
        out = {}
        scope_total = "total_co2e" in value and "includes_counted_as_zero" in value  # R-6: which totals count a category as 0
        for k, v in value.items():
            if k in ("includes_counted_as_zero", "totals_counted_as_zero") or (k == "counted_as_zero" and scope_total):
                continue
            if k in NEW_KEYS or (k == "choice_id" and v == "unit_conversion") or be11k_usual(k, v) or (k == "share_adjusted" and isinstance(v, dict) and "mass_t" in v):
                continue
            out[k] = _strip(v)
        return out
    if isinstance(value, list):
        return [_strip(v) for v in value if v not in ("ef_source_unconfirmed", "ef_source_ambiguous")
                and not (isinstance(v, dict) and str(v.get("id", "")).startswith(
            NEW_BLOCKS) and "columns" in v) and not (isinstance(v, dict) and v.get("id") in ("ef_source", "unit_conversion")
                                                     and "options" in v)]  # the line's source (BE-11e) and unit (BE-11g) choices
    return value


def without_new(value: Any) -> Any:
    """``value`` as the engine gave it before BE-11a (and BE-11b's source fields): the new fields, blocks and the
    share-adjusted results taken out, the share's source worded as it was."""

    return _strip(restore_share_source(without_pro114(without_g2_step1(value))))


def without_company_working(value: Any) -> Any:
    """A stationary trace without the company side Sustentra used to work out (the company's activity on our own factors and
    GWPs) and the differences to it. The company's activity in Step 1 stays: it is the company's."""

    if isinstance(value, list):
        return [without_company_working(v) for v in value]
    if not isinstance(value, dict):
        return value
    out = {k: without_company_working(v) for k, v in value.items()}
    if out.get("panel") != "stationary" or not isinstance(out.get("result"), dict):
        return out
    out["result"] = {**out["result"], "company": None, "difference": None}
    for block in (b for s in out.get("steps") or [] for b in s["blocks"]):
        if block["id"] == "activity":
            continue
        block.pop("company", None)
        mine = block.get("recomputed") or {"terms": []}
        for operand in [t["operand"] for t in mine["terms"]] + ([mine["result"]] if "result" in mine else []):
            operand.pop("difference", None)
            operand.pop("differs", None)
    return out


PRO114_WHY_NOT = {
    "unit_conversion": "the unit conversion comes from the conversion table",
    "share": "the consolidated share follows the consolidation approach confirmed in Methodology review (or the share "
             "typed in Setup when none is)",
}
PRO114_GWP = "the GWP is chosen for the whole engagement on the Methodology page"


def without_pro114(value: Any) -> Any:
    """PRO-114: a stationary line's Step 2 factor, per-energy factors, GWPs and share are now decidable; as they
    were, they were not (the figures are untouched)."""

    if isinstance(value, dict):
        out = {k: without_pro114(v) for k, v in value.items()}
        input_id = str(out.get("id", ""))
        if out.get("decidable") is True and (input_id in PRO114_WHY_NOT or input_id.startswith(("ef2.", "gwp."))):
            out = {**out, "decidable": False,
                   "why_not": PRO114_GWP if input_id.startswith("gwp.")
                   else PRO114_WHY_NOT.get(input_id, "this input cannot be decided for a line")}
        return out
    if isinstance(value, list):
        return [without_pro114(v) for v in value]
    return value


if __name__ == "__main__":
    with open(sys.argv[1], "w", encoding="utf-8") as handle:
        json.dump(snapshot(), handle, indent=1, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
