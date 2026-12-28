"""PRO-117: a missing factor stays empty, and nothing is taken from another source. With a residual mix source accepted,
market-based electricity reads it only; a total that depends on a missing gas, or on a fuel the accepted source has no
factor for, is empty."""

from __future__ import annotations

from io import BytesIO
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.reference.emission_factor_loader import Factor
from backend.app.services import consolidation_basis
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.methodology_gate_support import ef_accepted, gwp_accepted
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.calc_trace.recalc_scenarios import GROUP_ROAD, REGIONS, mixed_store
from backend.tests.services.share_basis import with_equity_shares
from backend.tests.services.test_calculation_lines import ELEC_KC, ELEC_STL, GAS_KC, KC, STL
from backend.tests.services.test_calculation_lines import _gas as _gas_record
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _diesel_purchase, _own, _refrigerant
from backend.tests.services.test_thermal import _thermal

HUB, CFR, GREEN_E = "epa_ghg_hub_2025", "epa_40cfr98_subpart_c", "green_e_residual_mix_2025"
MARKET = "purchased_electricity_market_based"
LOCATION = "purchased_electricity_location_based"


def run(store: FakeStore, s1: tuple[str, ...] = (HUB,), s2: tuple[str, ...] = (HUB,), **recalculation: Any) -> dict:
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "methodology_ef_sources": ef_accepted(s1=s1, s2=s2),
                  "settings": {"facilities": [KC, STL], "recalculation": {
                      "grid_regions": REGIONS, "vehicle_groups": [GROUP_ROAD], **recalculation}}}
    return EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None)


def comparison(response: dict, key: str) -> dict:
    return next(c for c in response["comparisons"] if c["key"] == key)


CERTS = [[], [{"label": "REC", "mwh": 500}]]


@pytest.mark.parametrize("certificates", CERTS, ids=["none", "part"])
def test_with_no_residual_source_accepted_market_based_reads_the_accepted_source(certificates: list[dict]) -> None:
    response = run(mixed_store(), certificates=certificates)
    location = response["categories"][LOCATION]["total_co2e"]
    covered = 500 / 2000 if certificates else 0.0
    assert response["categories"][MARKET]["total_co2e"] == pytest.approx(location * (1 - covered), rel=1e-12)
    assert "no_residual_mix_factor" not in response["categories"][MARKET]["flags"]
    assert [s["id"] for s in response["ef_sources_used"]["categories"][MARKET]] == [HUB]


@pytest.mark.parametrize("certificates", CERTS, ids=["none", "part"])
def test_with_green_e_accepted_and_not_loaded_market_based_is_empty_and_location_based_is_not(
        certificates: list[dict]) -> None:
    response = run(mixed_store(), s2=(HUB, GREEN_E), certificates=certificates,
                   reported={"scope2_market_total": 100.0})
    assert response["categories"][LOCATION]["total_co2e"] == pytest.approx(348.14798, abs=1e-5)
    market = response["categories"][MARKET]
    assert market["total_co2e"] is None
    assert market["total_mass_t"] == {"CO2": None, "CH4": None, "N2O": None}
    assert all(set(line["mass_t"].values()) == {None} for line in market["lines"])
    assert "no_residual_mix_factor" in market["flags"]
    assert response["scope_totals"]["scope2_market"]["total_co2e"] is None
    row = comparison(response, "scope2_market_total")
    assert (row["status"], row["reason"], row["recalculated"]) == ("not_recalculated", "factor_not_available", None)
    for node in ("scope2_market_total", "inventory_market_total", "purchased_electricity_market_total"):
        found = response["rollup"]["nodes"][node]
        assert (found["co2e_t"], found["status"]) == (None, "incomplete"), node
    assert response["rollup"]["nodes"]["scope2_location_total"]["co2e_t"] is not None
    assert response["ef_sources_used"]["categories"][MARKET] == []
    assert all(check["ok"] is not False for check in response["rollup"]["checks"])
    assert any("isn't available in Sustentra yet" in i["message"] for i in response["ef_sources"]["open_items"])


def test_certificates_covering_everything_leave_nothing_to_look_up() -> None:
    response = run(mixed_store(), s2=(HUB, GREEN_E), certificates=[{"label": "REC", "mwh": 5000}])
    assert response["categories"][MARKET]["total_co2e"] == 0
    assert "no_residual_mix_factor" not in response["categories"][MARKET]["flags"]


def _fixture_residual(monkeypatch: pytest.MonkeyPatch, factors: dict[str, Factor]) -> None:
    """A stand-in for the residual source's values (none are loaded): the test's own figures, not published ones."""

    monkeypatch.setattr(EngagementRecalculationService, "_residual_factors", staticmethod(lambda inputs: factors))


def test_a_residual_source_with_co2_only_gives_co2_and_no_total(monkeypatch: pytest.MonkeyPatch) -> None:
    _fixture_residual(monkeypatch, {"CO2": Factor(1000.0, "lb per MWh", "fixture")})
    response = run(mixed_store(), s2=(HUB, GREEN_E))
    market = response["categories"][MARKET]
    assert market["total_mass_t"]["CO2"] == pytest.approx(2000 * 1000.0 / 2204.62)
    assert (market["total_mass_t"]["CH4"], market["total_mass_t"]["N2O"], market["total_co2e"]) == (None, None, None)
    nodes = response["rollup"]["nodes"]
    assert nodes["scope2_market_co2"]["mass_t"] == pytest.approx(2000 * 1000.0 / 2204.62)
    assert nodes["scope2_market_ch4"]["mass_t"] is None and nodes["scope2_market_total"]["co2e_t"] is None


def test_a_factor_decided_on_a_line_does_not_reach_the_residual_part(monkeypatch: pytest.MonkeyPatch) -> None:
    residual = {gas: Factor(10.0, "lb per MWh", "fixture") for gas in ("CO2", "CH4", "N2O")}
    _fixture_residual(monkeypatch, residual)
    before = run(mixed_store(), s2=(HUB, GREEN_E))
    after = run_decided(event(ELEC_STL, "input|ef.CO2|recomputed", "edited", 500.0, "lb/MWh"))
    assert after["categories"][LOCATION]["total_co2e"] != before["categories"][LOCATION]["total_co2e"]
    assert after["categories"][MARKET]["total_mass_t"] == before["categories"][MARKET]["total_mass_t"]


def run_decided(*decisions: dict) -> dict:
    store = mixed_store()
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "methodology_ef_sources": ef_accepted(s2=(HUB, GREEN_E)),
                  "settings": {"facilities": [KC, STL], "recalculation": {
                      "grid_regions": REGIONS, "vehicle_groups": [GROUP_ROAD]}}}
    return EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, line_decisions=list(decisions))


def test_steam_market_based_reads_the_accepted_source_as_before() -> None:
    store = FakeStore()
    store.add_document("ST", "CT-S2-THERMAL", [_thermal("steam", 500, "MMBtu", KC["name"])])
    response = run(store, s2=(HUB, GREEN_E))
    location = response["categories"]["purchased_steam_location_based"]["total_co2e"]
    assert location > 0
    assert response["categories"]["purchased_steam_market_based"]["total_co2e"] == location


def test_the_workpaper_export_takes_empty_market_based_figures() -> None:
    response = run(mixed_store(), s2=(HUB, GREEN_E))
    book = load_workbook(BytesIO(build_workbook(engagement={"name": "E", "settings": {}}, recalculation=response,
                                                register={}, items=[], exported_by="x")))
    summary = {row[0]: row[1] for row in book["Summary"].iter_rows(values_only=True, max_col=2) if row[0]}
    assert summary["Scope 2 market-based recalculated (t CO2e)"] in (None, "")


# --- a factor missing from the accepted source holds the whole category ----------------------------------------------
def test_a_fuel_the_accepted_source_cannot_value_leaves_no_category_or_scope_1_total() -> None:
    response = run(mixed_store(), s1=(CFR,))  # Subpart C holds no mobile factors
    assert response["categories"]["mobile_combustion"] is None
    assert response["scope_totals"]["scope1"] is None
    assert response["rollup"]["nodes"]["scope1_total"]["co2e_t"] is None
    assert response["categories"][LOCATION] is not None


def test_a_scope_2_source_with_no_table_leaves_no_scope_2_total_anywhere() -> None:
    response = run(mixed_store(), s2=(CFR,))
    assert response["scope_totals"]["scope2_location"] is None and response["scope_totals"]["scope2_market"] is None
    for node in ("scope2_location_total", "scope2_market_total", "inventory_location_total"):
        assert response["rollup"]["nodes"][node]["co2e_t"] is None, node
    assert response["scope_totals"]["scope1"] is not None


def test_a_stationary_fuel_the_source_cannot_value_leaves_no_partial_category_or_scope_total() -> None:
    store = mixed_store()  # natural gas in therms (Subpart C values it) beside fuel oil in gallons (it does not)
    oil = _gas_record(1000, "2025-01-01", "2025-01-31", fuel="Distillate Fuel Oil No. 2")
    store.add_document("OIL", "CT-S1-FUELQTY", [
        {**oil, "activity_quantity": (1000, "gal"), "activity_unit": ("gal", None)}])
    response = run(store, s1=(CFR,))
    assert response["categories"]["stationary_combustion"] is None
    assert response["scope_totals"]["scope1"] is None
    assert response["rollup"]["nodes"]["stationary_combustion_total"]["co2e_t"] is None
    gas = next(ln for ln in response["calculation_lines"] if ln["key"] == GAS_KC)
    assert gas["results"]["total_co2e_t"] > 0  # the lines the source can value still show their own figure


def test_two_scope_2_sources_with_electricity_unpicked_leave_no_partial_scope_2_total() -> None:
    store = mixed_store()
    store.add_document("ST", "CT-S2-THERMAL", [_thermal("steam", 500, "MMBtu", KC["name"])])
    response = run(store, s2=(HUB, "egrid_2023"))
    assert response["categories"]["purchased_steam_location_based"]["total_co2e"] > 0  # only the Hub has steam
    assert response["categories"][LOCATION] is None
    assert response["scope_totals"]["scope2_location"] is None
    for node in ("scope2_location_total", "inventory_location_total"):
        assert response["rollup"]["nodes"][node]["co2e_t"] is None, node


def test_a_mixed_line_with_one_run_lacking_a_factor_has_no_line_total_but_keeps_the_worked_rows() -> None:
    store = FakeStore()
    oil = _gas_record(1000, "2025-01-01", "2025-01-31", fuel="Distillate Fuel Oil No. 2")
    store.add_document("GAS", "CT-S1-FUELQTY", [_gas_record(500, "2025-01-01", "2025-01-31")])
    store.add_document("OIL", "CT-S1-FUELQTY", [
        {**oil, "activity_quantity": (1000, "gal"), "activity_unit": ("gal", None)}])
    response = run(store, s1=(CFR,))
    lines = [ln for ln in response["calculation_lines"] if ln.get("failed_runs")]
    assert lines
    for line in lines:
        assert line["results"]["total_co2e_t"] is None and line["results"]["sum_co2e_t"] is None


def test_a_heat_content_out_of_range_is_not_a_missing_factor() -> None:
    store = FakeStore()
    oil = _gas_record(1000, "2025-01-01", "2025-01-31", fuel="Distillate Fuel Oil No. 2")
    store.add_document("OIL", "CT-S1-FUELQTY", [
        {**oil, "activity_quantity": (1000, "gal"), "activity_unit": ("gal", None)}])
    store.add_document("GAS", "CT-S1-FUELQTY", [_gas_record(500, "2025-01-01", "2025-01-31", plant="St Louis Plant")])
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "methodology_ef_sources": ef_accepted(s1=(CFR,)), "settings": {"facilities": [KC, STL]}}
    key = "s1:stationary:distillate-fuel-oil-no-2:fac-kc01"
    decided = [event(key, "input|hhv|recomputed", "edited", 138.0, "MMBtu/gal")]
    response = EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, line_decisions=decided)
    assert any(n.get("reason") == "hhv_implausible" for n in response["needs_input"])
    assert response["categories"]["stationary_combustion"] is not None  # as before: the natural gas still counts
    line = next(ln for ln in response["calculation_lines"] if ln["key"] == key)
    assert line["results"]["total_co2e_t"] is None and "hhv_implausible" in line["flags"]


# --- steam or heat with no factor is never left out of a Scope 2 total ------------------------------------------------
def _steam(energy: str = "steam", amount: float = 1250, unit: str = "MMBtu") -> tuple[str, str, list]:
    return ("ST", "CT-S2-THERMAL", [_thermal(energy, amount, unit, KC["name"])])


@pytest.mark.parametrize("energy,source", [("steam", "purchased_steam"), ("hot_water", "purchased_heating")])
@pytest.mark.parametrize("with_electricity", [True, False], ids=["electricity", "thermal_only"])
def test_thermal_on_a_source_with_no_table_leaves_no_scope_2_total(energy: str, source: str,
                                                                   with_electricity: bool) -> None:
    """Each facility's bills are all on the source with no table, so nothing of the category is calculated."""

    store = mixed_store() if with_electricity else FakeStore()
    store.add_document(*_steam(energy))
    s2, decisions = (CFR,), []
    if with_electricity:  # both sources accepted: electricity picked on the Hub, the thermal line on Subpart C
        line = f"s2:purchased_energy:{'steam' if energy == 'steam' else 'heating'}:fac-kc01"
        s2, decisions = (HUB, CFR), [event(key, "choice|ef_source|", "edited", chosen)
                                     for key, chosen in ((ELEC_STL, HUB), (ELEC_KC, HUB), (line, CFR))]
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "methodology_ef_sources": ef_accepted(s2=s2), "settings": {"facilities": [KC, STL], "recalculation": {
                      "grid_regions": REGIONS, "reported": {"scope2_location_total": 350.0}}}}
    response = EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, line_decisions=[{**d, "reason": "x", "comment": "x"} for d in decisions])
    for basis in ("location", "market"):
        assert response["categories"][f"{source}_{basis}_based"] is None
        assert response["scope_totals"][f"scope2_{basis}"] is None
        node = response["rollup"]["nodes"][f"scope2_{basis}_total"]
        assert (node["co2e_t"], node["status"]) == (None, "incomplete")
    row = comparison(response, "scope2_location_total")
    assert (row["status"], row["reason"], row["recalculated"]) == ("not_recalculated", "factor_not_available", None)
    held = response["methodology_gate"]["categories"][f"{source}_location_based"]
    assert (held["reason"], held["awaiting"]) == ("factor_not_available", [])
    assert "no steam and heat factors" in held["message"]


def test_steam_waiting_for_its_heat_content_on_a_source_with_no_table_also_holds_scope_2() -> None:
    store = mixed_store()
    store.add_document(*_steam("steam", 5000, "lb"))
    response = run(store, s2=(CFR,))
    assert response["scope_totals"]["scope2_location"] is None
    assert response["rollup"]["nodes"]["scope2_location_total"]["co2e_t"] is None


def test_the_workpaper_says_why_in_words() -> None:
    store = mixed_store()
    store.add_document(*_steam())
    for response, words in ((run(store, s2=(CFR,)), "Not available"),
                            (run(mixed_store(), s2=(HUB, GREEN_E)), "Not available"),
                            (run(mixed_store(), s2=()), "Awaiting Accept on Methodology review")):
        book = load_workbook(BytesIO(build_workbook(engagement={"name": "E", "settings": {}}, recalculation=response,
                                                    register={}, items=[], exported_by="x")))
        cells = [str(cell) for sheet in book for row in sheet.iter_rows(values_only=True) for cell in row if cell]
        assert not [c for c in cells if "factor_not_available" in c or "methodology_not_accepted" in c]
        outcomes = {row[1]: row[7] for row in book["Data points"].iter_rows(min_row=2, values_only=True)}
        assert outcomes["Scope 2 (Total), market-based"].startswith(words)


# --- figures that are not there are empty, and a true 0 is 0 --------------------------------------------------------
def test_an_unknown_final_output_is_incomplete_and_never_compared(monkeypatch: pytest.MonkeyPatch) -> None:
    _fixture_residual(monkeypatch, {"CO2": Factor(1000.0, "lb per MWh", "fixture")})
    response = run(mixed_store(), s2=(HUB, GREEN_E), reported={"scope2_market_total": 100.0})
    out = next(o for o in response["rollup"]["final_outputs"] if o["key"] == "scope2_market_total")
    assert (out["status"], out["reason"]) == ("incomplete", "factor_not_available")
    assert (out["recalculated"], out["difference"], out["difference_pct"], out["within_threshold"]) == (None,) * 4


def test_a_share_of_zero_is_zero_where_the_factor_is_unknown() -> None:
    engagement = with_equity_shares({
        "id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
        "methodology_ef_sources": ef_accepted(s2=(HUB, GREEN_E)),
        "settings": {"facilities": [KC, STL], "recalculation": {"grid_regions": REGIONS}}},
        {"fac-kc01": 0.0, "fac-stl2": 0.0})
    store = mixed_store()
    response = EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None)
    market = response["categories"][MARKET]
    assert market["total_co2e"] == 0 and set(market["total_mass_t"].values()) == {0}
    assert response["scope_totals"]["scope2_market"]["total_co2e"] == 0
    # nothing is missing from a share of nothing, so no line and no category says the residual mix is
    assert "no_residual_mix_factor" not in market["flags"]
    assert not [ln for ln in market["lines"] if "no_residual_mix_factor" in ln["flags"]]


def test_a_line_no_run_of_which_could_be_calculated_shows_no_figure_and_moves_no_total() -> None:
    store = mixed_store()
    before = run(store)
    propane = _gas_record(500, "2025-01-01", "2025-01-31", fuel="Propane")
    store.add_document("LPG", "CT-S1-FUELQTY", [
        {**propane, "activity_quantity": (500, "kg"), "activity_unit": ("kg", None)}])
    response = run(store)
    line = next(ln for ln in response["calculation_lines"] if "propane" in ln["key"])
    assert "calculation_failed" in line["flags"]
    assert (line["results"]["total_co2e_t"], line["results"]["sum_co2e_t"]) == (None, None)
    assert set(line["results"]["mass_t"].values()) == {None}
    assert response["scope_totals"]["scope1"]["total_co2e"] == before["scope_totals"]["scope1"]["total_co2e"]
    assert response["rollup"]["nodes"]["scope1_total"]["status"] == "partial"


# --- a category worked beside a held one, and a facility with no share ----------------------------------------------
def _picked(line: str, source: str) -> dict:
    return event(line, "choice|ef_source|", "edited", source)


def _thermal_on_subpart_c(energy: str, shares: dict[str, float] | None = None, amount: float = 1250,
                          unit: str = "MMBtu") -> dict:
    """Electricity picked on the Hub at both facilities; the thermal bill, at Kansas City, on Subpart C."""

    store = mixed_store()
    store.add_document(*_steam(energy, amount, unit))
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "methodology_ef_sources": ef_accepted(s2=(HUB, CFR)),
                  "settings": {"facilities": [KC, STL], "recalculation": {"grid_regions": REGIONS}}}
    if shares is not None:
        engagement = with_equity_shares(engagement, shares)
    line = f"s2:purchased_energy:{'steam' if energy == 'steam' else 'heating'}:fac-kc01"
    decisions = [_picked(ELEC_KC, HUB), _picked(ELEC_STL, HUB), _picked(line, CFR)]
    return EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, line_decisions=decisions)


def test_a_category_worked_beside_a_held_one_keeps_its_own_figure() -> None:
    response = _thermal_on_subpart_c("hot_water")
    nodes = response["rollup"]["nodes"]
    assert nodes["purchased_electricity_total"]["co2e_t"] == pytest.approx(348.14798, abs=1e-5)
    assert nodes["purchased_electricity_market_total"]["co2e_t"] == pytest.approx(348.14798, abs=1e-5)
    for unbuilt in ("process_total", "agricultural_total", "purchased_cooling_total", "purchased_cooling_market_total"):
        assert nodes[unbuilt]["status"] == "not_available", unbuilt
        assert nodes[unbuilt].get("reason") is None, unbuilt
    for held in ("purchased_heating_total", "scope2_location_total", "scope2_co2", "inventory_location_total"):
        assert nodes[held]["co2e_t"] is None, held
    out = next(o for o in response["rollup"]["final_outputs"] if o["key"] == "purchased_electricity_total")
    assert out["recalculated"] == pytest.approx(348.14798, abs=1e-5)


@pytest.mark.parametrize("amount,unit", [(1250, "MMBtu"), (5000, "lb")], ids=["energy", "weight_no_heat_content"])
def test_a_missing_factor_at_a_facility_with_no_share_holds_nothing(amount: float, unit: str) -> None:
    response = _thermal_on_subpart_c("steam", {"fac-kc01": 0.0}, amount, unit)
    for basis in ("location", "market"):
        assert response["scope_totals"][f"scope2_{basis}"]["total_co2e"] == pytest.approx(216.66246, abs=1e-5)
        assert response["rollup"]["nodes"][f"scope2_{basis}_total"]["co2e_t"] == pytest.approx(216.66246, abs=1e-5)
    assert not response["methodology_gate"]["categories"]


def test_the_working_sheet_and_the_blend_note_never_print_a_figure_that_is_not_there(
        monkeypatch: pytest.MonkeyPatch) -> None:
    _fixture_residual(monkeypatch, {"CO2": Factor(1000.0, "lb per MWh", "fixture")})
    response = run(mixed_store(), s2=(HUB, GREEN_E))
    book = load_workbook(BytesIO(build_workbook(engagement={"name": "E", "settings": {}}, recalculation=response,
                                                register={}, items=[], exported_by="x")))
    inputs = [str(row[4]) for row in book["Working"].iter_rows(min_row=2, values_only=True)]
    assert any("not available" in text for text in inputs)
    assert not [text for text in inputs if "None" in text or "nan t" in text]
    outcomes = {row[1]: row[7] for row in book["Data points"].iter_rows(min_row=2, values_only=True)}
    assert outcomes["Scope 1 HFCs"].startswith("Not compared: per-gas HFC, PFC and SF6 totals are not compared yet.")


@pytest.mark.parametrize("s1,counts", [((HUB,), True), ((), False)], ids=["total_shown", "total_empty"])
def test_an_unsplit_blend_says_it_counts_only_where_the_total_has_a_figure(s1: tuple[str, ...],
                                                                           counts: bool) -> None:
    store = mixed_store()
    store.add_document("REF", "CT-S1-REFRSVC", [
        {**_refrigerant("R-454B", "2025-01-22", added=45), "facility_name": (KC["name"], None)}])
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "methodology_gwp": gwp_accepted("AR4"), "methodology_ef_sources": ef_accepted(s1=s1),
                  "settings": {"facilities": [KC, STL], "recalculation": {
                      "grid_regions": REGIONS, "vehicle_groups": [GROUP_ROAD],
                      "refrigerant_gwps": {"R-454B": {"value": 500, "gwp_set": "AR4"}}}}}
    response = EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None)
    book = load_workbook(BytesIO(build_workbook(engagement={"name": "E", "settings": {}}, recalculation=response,
                                                register={}, items=[], exported_by="x")))
    text = " ".join(str(cell) for name in ("Roll-up", "Categories")
                    for row in book[name].iter_rows(values_only=True) for cell in row if cell)
    assert "so its split into the seven gases is open." in text
    assert ("It still counts in the totals." in text) is counts


@pytest.mark.parametrize("named", ["printed_on_the_record", "set_on_the_document"])
def test_a_vehicle_group_line_counts_in_full_whatever_facility_its_record_names(named: str) -> None:
    """Diesel on a vehicle group's line at a 0% facility is counted at 100%: without its factor Scope 1 is unknown."""

    store = FakeStore()
    diesel = _diesel_purchase(600)
    if named == "printed_on_the_record":
        diesel = {**diesel, "facility_name": (KC["name"], None)}
    store.add_document("FLEET", "CT-S1-MOBFUEL", [diesel])
    store.add_document("GAS", "CT-S1-FUELQTY", [_gas_record(1000, plant=STL["name"])])
    documents = ({"FLEET": {"documentId": "FLEET", "facilityId": "fac-kc01", "note": "x"}}
                 if named == "set_on_the_document" else None)
    engagement = with_equity_shares({
        "id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
        "methodology_ef_sources": ef_accepted(s1=(CFR,)),
        "settings": {"facilities": [KC, STL], "recalculation": {
            "grid_regions": REGIONS, "vehicle_groups": [GROUP_ROAD]}}}, {"fac-kc01": 0.0})
    response = EngagementRecalculationService(store, store, store).recalculate(engagement, _own, documents)
    assert response["rollup"]["nodes"]["scope1_total"]["co2e_t"] is None
    assert response["scope_totals"]["scope1"] is None or response["scope_totals"]["scope1"]["total_co2e"] is None


def _held_scope_1(unmapped: bool = False) -> dict:
    """Fuel oil on Subpart C (no factor for it) beside natural gas worked on the Hub."""

    store = mixed_store()
    store.add_document("OIL", "CT-S1-FUELQTY", [
        {**_gas_record(1000, fuel="Distillate Fuel Oil No. 2"), "activity_quantity": (1000, "gal"),
         "activity_unit": ("gal", None)}])
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "methodology_ef_sources": ef_accepted(s1=(CFR, HUB)),
                  "settings": {"facilities": [KC, STL], "recalculation": {
                      "grid_regions": REGIONS, "vehicle_groups": [GROUP_ROAD]}}}
    if unmapped:  # Equity Share, and no share entered for the facility the fuel oil is at
        engagement = with_equity_shares(engagement, {})
        engagement[consolidation_basis.ATTACHED]["facility_shares"].pop("fac-kc01")
    decisions = [_picked("s1:stationary:distillate-fuel-oil-no-2:fac-kc01", CFR), _picked(GAS_KC, HUB),
                 _picked("s1:stationary:natural-gas:fac-stl2", HUB), _picked("s1:mobile:diesel-fuel:vg-heavy-trucks", HUB)]
    return EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, line_decisions=decisions)


@pytest.mark.parametrize("unmapped", [False, True], ids=["no_approach", "share_unmapped"])
def test_a_held_category_keeps_no_figure_of_its_own(unmapped: bool) -> None:
    """Its natural gas is worked, its fuel oil is not. An unmapped share is not a 0% share."""

    response = _held_scope_1(unmapped)
    for held in ("stationary_combustion_total", "scope1_total"):
        node = response["rollup"]["nodes"][held]
        assert (node["co2e_t"], node["status"], node["reason"]) == (None, "incomplete", "factor_not_available"), held
    assert response["methodology_gate"]["categories"]["stationary_combustion"]["reason"] == "factor_not_available"


def test_a_scope_that_also_waits_for_methodology_review_keeps_no_worked_category() -> None:
    store = mixed_store()
    store.add_document(*_steam())
    store.add_document("HOT", *_steam("hot_water", 100)[1:])
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "methodology_ef_sources": ef_accepted(s2=(HUB, "egrid_2023", CFR)),
                  "settings": {"facilities": [KC, STL], "recalculation": {"grid_regions": REGIONS}}}
    decisions = [_picked("s2:purchased_energy:steam:fac-kc01", HUB),
                 _picked("s2:purchased_energy:heating:fac-kc01", CFR)]  # electricity: two tables, none picked
    response = EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, line_decisions=decisions)
    worked = [ln for ln in response["calculation_lines"] if ":steam:" in ln["key"]]
    assert worked and worked[0]["results"]["total_co2e_t"] > 0  # steam itself is worked
    gate = response["methodology_gate"]["categories"]
    assert {c["reason"] for c in gate.values()} == {"methodology_not_accepted", "factor_not_available"}
    assert response["rollup"]["nodes"]["purchased_steam_total"]["co2e_t"] is None
