"""The recalculation responses the BE-11a unchanged-output test replays (stationary lines, with and without company
figures, a consolidated share and reviewer decisions). ``golden/stationary_recalculation_before_be11a.json`` was written
from the engine as it was before BE-11a; ``python -m backend.tests.services.calc_trace.panel_shape_snapshot <path>``
writes the current engine's output."""

from __future__ import annotations

import json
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
NEW_KEYS = {"depends_on", "display_unit", "display_name", "ef_source"}  # "ef_source": a stationary line's source (BE-11e)


# BE-11k: a Step 1 row says whether it is negative, has no date or crosses the period. Left at its usual value the row
# is what it was before, so a comparison with an older output drops these keys only when they hold the usual value.
BE11K_USUAL = {"operator": "+", "date_missing": False, "crosses_period": False, "outside_period": False, "period_boundary": None,
               "outside_period_items": []}


def be11k_usual(key: str, value: Any) -> bool:
    return key in BE11K_USUAL and value == BE11K_USUAL[key] and type(value) is type(BE11K_USUAL[key])


def without_new(value: Any) -> Any:
    """``value`` as the engine gave it before BE-11a: the new fields, blocks and the share-adjusted results taken out."""

    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in NEW_KEYS or be11k_usual(k, v) or (k == "share_adjusted" and isinstance(v, dict) and "mass_t" in v):
                continue
            out[k] = without_new(v)
        return out
    if isinstance(value, list):
        return [without_new(v) for v in value if v not in ("ef_source_unconfirmed", "ef_source_ambiguous")
                and not (isinstance(v, dict) and str(v.get("id", "")).startswith(
            NEW_BLOCKS) and "columns" in v) and not (isinstance(v, dict) and v.get("id") == "ef_source"
                                                     and "options" in v)]  # the line's source choice (BE-11e)
    return value


if __name__ == "__main__":
    with open(sys.argv[1], "w", encoding="utf-8") as handle:
        json.dump(snapshot(), handle, indent=1, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
