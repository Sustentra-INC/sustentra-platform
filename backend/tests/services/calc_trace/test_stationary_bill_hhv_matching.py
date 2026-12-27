"""C6: an accepted bill heat content (HHV) counts as the line's heat content for Subpart C matching.

A source with no per-unit factor for a fuel in a physical unit (40 CFR 98 Subpart C: per-MMBtu factors only) asks for a
heat content before it can value the line. A reviewer's own still wins; with none, a line on the bills' heat content
(the reviewer chose ``hhv_source`` = bill, or the company's method says so) uses the quantity-weighted bill value, when
every counted bill has an accepted, in-band one. Lines that compute today do not move.

Natural gas, Subpart C (Table C-1, row 38): CO2 53.06 kg, CH4 1 g, N2O 0.1 g per MMBtu; AR5 GWP 28 and 265.
10,000 ccf at 1.03 therm/ccf (0.103 MMBtu/ccf) and 30,000 ccf at 1.05 therm/ccf (0.105 MMBtu/ccf):

  HHV = (10,000 x 0.103 + 30,000 x 0.105) / 40,000 = 4,180 / 40,000 = 0.1045 MMBtu/ccf  (0.001045 MMBtu/scf)
  energy = 40,000 ccf x 100 scf x 0.001045 = 4,180 MMBtu
  CO2 = 4,180 x 53.06 / 1000 = 221.7908 t;  CH4 = 4,180 g = 0.00418 t;  N2O = 418 g = 0.000418 t
  CO2e = 221.7908 + 0.00418 x 28 + 0.000418 x 265 = 221.7908 + 0.11704 + 0.11077 = 222.01861 t
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.calc_trace import company_method as method_source
from backend.app.services.calc_trace.company_method import CompanyMethod
from backend.tests.services.calc_trace.test_calc_trace_decisions import event, line_of
from backend.tests.services.calc_trace.test_ef_source import CFR, HUB25, run
from backend.tests.services.test_calculation_lines import _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore

NG = "s1:stationary:natural-gas:fac-kc01"
CCF_103, CCF_105 = (1.03, "therm/ccf"), (1.05, "therm/ccf")
CO2E_4180 = 221.7908 + 0.00418 * 28 + 0.000418 * 265


def bills(*rows: tuple[str, float, tuple[float, str] | None], accepted: bool = True) -> FakeStore:
    store = FakeStore()
    for month, (document_id, ccf, heat) in enumerate(rows, start=1):
        record = {**_gas(ccf, f"2025-{month:02d}-01", f"2025-{month:02d}-28", fuel="natural_gas"),
                  "activity_quantity": (ccf, "ccf"), "activity_unit": ("ccf", None)}
        if heat is not None:
            record["heat_content"] = heat
        store.add_document(document_id, "CT-S1-FUELQTY", [record])
        if not accepted:
            store.reviews[document_id] = [r for r in store.reviews[document_id] if r["field_name"] != "heat_content"]
    return store


def on_bills() -> list[dict[str, Any]]:
    return [event(NG, "choice|hhv_source|", "edited", "bill")]


def reasons(response: dict[str, Any]) -> list[str]:
    return [n["reason"] for n in response["needs_input"] if n["kind"] == "ef_source_choice"]


TWO = (("B1", 10_000, CCF_103), ("B2", 30_000, CCF_105))


def test_two_gas_bills_with_accepted_hhv_open_eq2_at_the_weighted_hhv_and_equal_the_trace() -> None:
    blocked = run(bills(*TWO), CFR)
    assert reasons(blocked) == ["no_factor_in_source"] and blocked["categories"]["stationary_combustion"] is None
    after = run(bills(*TWO), CFR, on_bills())
    assert reasons(after) == []
    line = line_of(after, NG)
    mass = line["results"]["mass_t"]
    assert (mass["CO2"], mass["CH4"], mass["N2O"]) == pytest.approx((221.7908, 0.00418, 0.000418), rel=1e-12)
    assert line["results"]["total_co2e_t"] == pytest.approx(CO2E_4180, rel=1e-12)
    category = after["categories"]["stationary_combustion"]
    assert category["total_co2e"] == pytest.approx(CO2E_4180, rel=1e-12)
    assert line["trace"]["result"]["recomputed"] == pytest.approx(CO2E_4180, rel=1e-12)  # the trace's own figure
    assert line["trace"]["state"] == "complete"
    assert [d["id"] for d in line["decisions"]["applied"]] == ["hhv_source"]  # the pick is applied, not "not on this line"
    hhv = line["trace"]["inputs"]["hhv"]["recomputed"]  # shown with its source: the bills, in the run's unit
    assert hhv["value"] == pytest.approx(0.001045, rel=1e-12) and hhv["unit"] == "MMBtu/scf"
    assert hhv["source"]["kind"] == "derived" and hhv["source"]["from"] == ["B1", "B2"]
    choice = next(c for c in line["trace"]["choices"] if c["id"] == "hhv_source")
    assert (choice["chosen"], choice["chosen_by"]) == ("bill", "reviewer")
    assert [d["reason"] for d in (line.get("decisions") or {}).get("not_applied", [])
            if "heat content" not in d["message"]] == []


def test_one_bill_without_an_accepted_hhv_keeps_the_line_an_open_item() -> None:
    response = run(bills(("B1", 10_000, CCF_103), ("B2", 30_000, None)), CFR, on_bills())
    assert reasons(response) == ["no_factor_in_source"]
    assert response["categories"]["stationary_combustion"] is None
    assert line_of(response, NG)["results"]["total_co2e_t"] is None


def test_a_bill_hhv_nobody_accepted_or_outside_the_band_never_counts() -> None:
    assert reasons(run(bills(*TWO, accepted=False), CFR, on_bills())) == ["no_factor_in_source"]
    far = bills(("B1", 10_000, (103.0, "therm/ccf")), ("B2", 30_000, CCF_105))  # 10.3 MMBtu per ccf: a unit slip
    assert reasons(run(far, CFR, on_bills())) == ["no_factor_in_source"]
    wrong_unit = bills(("B1", 10_000, (1.03, "kg")), ("B2", 30_000, CCF_105))
    assert reasons(run(wrong_unit, CFR, on_bills())) == ["no_factor_in_source"]


def test_the_bills_are_used_only_when_the_line_is_on_them() -> None:
    assert reasons(run(bills(*TWO), CFR)) == ["no_factor_in_source"]  # no choice, company method unknown
    on_default = [event(NG, "choice|hhv_source|", "edited", "default")]
    assert reasons(run(bills(*TWO), CFR, on_default)) == ["no_factor_in_source"]


def test_the_companys_method_on_the_bills_is_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(method_source, "company_method", lambda line: CompanyMethod(known=True, equations={}, hhv_basis="bill"))
    response = run(bills(*TWO), CFR)
    assert reasons(response) == []
    assert response["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(CO2E_4180, rel=1e-12)
    # but a reviewer who chose the source's typical heat content overrides the company
    on_default = [event(NG, "choice|hhv_source|", "edited", "default")]
    assert reasons(run(bills(*TWO), CFR, on_default)) == ["no_factor_in_source"]


def test_a_reviewers_own_hhv_still_wins_over_the_bills() -> None:
    mine = event(NG, "input|hhv|recomputed", "edited", 0.001026, "MMBtu/scf")
    response = run(bills(*TWO), CFR, [mine, *on_bills()])
    line = line_of(response, NG)
    energy = 4_000_000 * 0.001026  # 4,104 MMBtu at the reviewer's heat content, not the bills' 4,180
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(energy * 53.06 / 1e3, rel=1e-12)
    assert reasons(response) == []


def test_a_line_that_computes_without_a_heat_content_does_not_move() -> None:
    plain = run(bills(*TWO), HUB25)  # the Hub has a per-unit factor: Eq. 1, as always
    with_choice = run(bills(*TWO), HUB25, on_bills())
    assert plain["categories"] == with_choice["categories"]
    assert line_of(plain, NG)["results"] == line_of(with_choice, NG)["results"]
    assert plain["scope_totals"] == with_choice["scope_totals"]


def test_a_line_pinned_to_subpart_c_on_a_hub_scope_uses_the_bills_too() -> None:
    pin = event(NG, "choice|ef_source|", "edited", CFR)
    response = run(bills(*TWO), (HUB25, CFR), [pin, *on_bills()])
    assert response["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(CO2E_4180, rel=1e-12)
