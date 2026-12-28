"""eGRID2023 as an accepted Scope 2 source: the loaded values, and the figures and citations worked from them."""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.app.reference.emission_factor_loader import EmissionFactorNotFoundError, emission_factor_source
from backend.app.services.calc_trace._line import reference_source
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.conftest import one_line_per_facility
from backend.tests.methodology_gate_support import HUB, ef_accepted
from backend.tests.services.calc_trace.recalc_scenarios import REGIONS, mixed_store
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.test_calculation_lines import KC, STL
from backend.tests.services.test_engagement_recalculation_service import _own
from backend.tests.services.share_basis import move_typed_shares
from backend.tests.services.test_thermal import _thermal

EGRID, GREEN_E = "egrid_2023", "green_e_residual_mix_2025"
CHOICE = "choice|ef_source|"
LOCATION = "purchased_electricity_location_based"
MARKET = "purchased_electricity_market_based"
STEAM = "purchased_steam_location_based"
LB_PER_T = 2204.62

# Sheet SRL23 of eGRID2023.xlsx: subregion -> (Excel row, CO2, CH4, N2O) in lb per MWh, total output rates.
PUBLISHED = {
    "AKGD": (3, 899.633, 0.086, 0.012), "AKMS": (4, 520.483, 0.026, 0.004), "AZNM": (5, 703.703, 0.039, 0.005),
    "CAMX": (6, 428.464, 0.025, 0.003), "ERCT": (7, 733.862, 0.043, 0.006), "FRCC": (8, 782.262, 0.041, 0.005),
    "HIMS": (9, 1123.371, 0.146, 0.022), "HIOA": (10, 1489.548, 0.134, 0.021), "MROE": (11, 1397.313, 0.116, 0.017),
    "MROW": (12, 920.13, 0.097, 0.014), "NEWE": (13, 539.275, 0.063, 0.008), "NWPP": (14, 631.735, 0.054, 0.008),
    "NYCW": (15, 864.469, 0.022, 0.002), "NYLI": (16, 1180.672, 0.14, 0.018), "NYUP": (17, 242.089, 0.011, 0.001),
    "PRMS": (18, 1543.073, 0.077, 0.012), "RFCE": (19, 596.904, 0.036, 0.005), "RFCM": (20, 970.617, 0.082, 0.012),
    "RFCW": (21, 911.424, 0.071, 0.01), "RMPA": (22, 1036.601, 0.09, 0.013), "SPNO": (23, 861.999, 0.087, 0.012),
    "SPSO": (24, 872.042, 0.054, 0.008), "SRMV": (25, 739.72, 0.032, 0.004), "SRMW": (26, 1239.839, 0.132, 0.019),
    "SRSO": (27, 842.329, 0.056, 0.008), "SRTV": (28, 898.079, 0.079, 0.011), "SRVC": (29, 593.419, 0.045, 0.006),
}


def test_all_27_subregions_read_as_published_with_their_sheet_and_row() -> None:
    ref = emission_factor_source(EGRID)
    assert [r["egrid_subregion"] for r in ref.egrid_subregions()] == list(PUBLISHED)
    for code, (row, *rates) in PUBLISHED.items():
        factors = ref.electricity(code)
        assert [factors[g].value for g in ("CO2", "CH4", "N2O")] == rates, code
        assert {f.unit for f in factors.values()} == {"lb per MWh"}
        assert {f.source for f in factors.values()} == {f"eGRID2023, sheet SRL23, row {row}"}
    cite = reference_source("eGRID2023, sheet SRL23, row 21")
    assert (cite.dataset, cite.table, cite.row, cite.edition) == ("eGRID2023", "sheet SRL23", 21, "2023")


def test_egrid_holds_no_other_table() -> None:
    ref = emission_factor_source(EGRID)
    with pytest.raises(EmissionFactorNotFoundError):
        ref.steam_heat()
    with pytest.raises(EmissionFactorNotFoundError, match=r"'US Average' in eGRID2023 \(sheet SRL23\)"):
        ref.electricity("US Average")
    assert ref.stationary_fuel_types() == [] and ref.vehicle_types() == []


def run(s2: tuple[str, ...], events: list[dict[str, Any]] | None = None, store: Any = None,
        regions: dict[str, str] | None = None, facilities: list[dict[str, Any]] | None = None,
        **recalculation: Any) -> dict[str, Any]:
    store = store or _store()
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": facilities or [KC, STL],
                               "recalculation": {"grid_regions": regions or REGIONS, **recalculation}},
                  "methodology_ef_sources": ef_accepted(s2=s2)}
    return EngagementRecalculationService(store, store, store).recalculate(
        move_typed_shares(engagement), _own, None, with_traces=True, line_decisions=events)


def _store() -> Any:
    store = mixed_store()
    for key, (kind, amount) in {"STEAM": ("steam", 1250), "HOT": ("hot_water", 100)}.items():
        store.add_document(key, "CT-S2-THERMAL", [_thermal(kind, amount, "MMBtu", KC["name"], "2025-01-01", "2025-12-31")])
    return store


def electricity(response: dict[str, Any]) -> list[dict[str, Any]]:
    return [ln for ln in response["calculation_lines"] if ":electricity:" in ln["key"]]


def thermal(response: dict[str, Any]) -> list[dict[str, Any]]:
    return [ln for ln in response["calculation_lines"] if ":steam:" in ln["key"] or ":heating:" in ln["key"]]


MWH = {KC["name"]: 1200, STL["name"]: 800}  # the two electricity bills of ``mixed_store``


def total_t(rows: dict[str, str] | None = None) -> dict[str, float]:
    """Each gas in t: MWh x lb per MWh / 2,204.62, from the published values of each facility's region."""

    rows = rows or REGIONS
    return {gas: sum(MWH[name] * PUBLISHED[rows[name]][i] for name in MWH) / LB_PER_T
            for i, gas in enumerate(("CO2", "CH4", "N2O"), start=1)}


def test_egrid_alone_calculates_electricity_location_and_market_based_and_cites_itself() -> None:
    response = run((EGRID,))
    (line,) = electricity(response)
    assert line["results"]["mass_t"] == pytest.approx(total_t())
    for tag, name in (("", KC["name"]), ("#2", STL["name"])):
        cited = line["trace"]["inputs"][f"ef.CO2{tag}"]["recomputed"]["source"]
        assert (cited["dataset"], cited["table"], cited["row"]) == ("eGRID2023", "sheet SRL23", PUBLISHED[REGIONS[name]][0])
    assert "Table 6" not in json.dumps(line)
    assert line["trace"]["inputs"]["ef.CO2"]["recomputed"]["source"]["citation"].startswith("eGRID2023, sheet SRL23, row ")
    for category in (LOCATION, MARKET):
        assert response["categories"][category]["total_mass_t"] == pytest.approx(total_t())
        assert [x["id"] for x in response["ef_sources_used"]["categories"][category]] == [EGRID]


def test_a_hand_computed_egrid_line() -> None:
    """1,200 MWh on RFCW and 800 MWh on CAMX, by hand: MWh x lb/MWh / 2,204.62."""

    (line,) = electricity(run((EGRID,), regions={KC["name"]: "RFCW", STL["name"]: "CAMX"}))
    mass = line["results"]["mass_t"]
    assert mass["CO2"] == pytest.approx((1200 * 911.424 + 800 * 428.464) / 2204.62)  # 1,436,480 / 2,204.62
    assert mass["CH4"] == pytest.approx((1200 * 0.071 + 800 * 0.025) / 2204.62)
    assert mass["N2O"] == pytest.approx((1200 * 0.01 + 800 * 0.003) / 2204.62)
    assert mass["CO2"] == pytest.approx(651.5771, abs=1e-4)


def test_certificates_cover_part_and_the_rest_reads_egrid() -> None:
    response = run((EGRID,), certificates=[{"label": "REC", "mwh": 500}])
    location = response["categories"][LOCATION]["total_co2e"]
    market = response["categories"][MARKET]["total_co2e"]
    assert 0 < market < location


@pytest.mark.parametrize("s2", [(EGRID,), (EGRID, GREEN_E)])
def test_an_accepted_green_e_never_falls_back_to_egrid(s2: tuple[str, ...]) -> None:
    response = run(s2)
    assert response["categories"][LOCATION]["total_co2e"] > 0
    market = response["categories"][MARKET]
    if GREEN_E in s2:  # Green-e gives CO2 only (its own, on NYUP and RFCE), never eGRID's CH4 or N2O in their place
        assert market["total_mass_t"]["CO2"] == pytest.approx((1200 * 242.11 + 800 * 596.97) / LB_PER_T)
        assert market["total_mass_t"]["CH4"] is None and market["total_mass_t"]["N2O"] is None
    else:
        assert market["total_mass_t"] == pytest.approx(response["categories"][LOCATION]["total_mass_t"])


def test_egrid_alone_leaves_steam_and_heat_empty_with_the_no_factor_wording() -> None:
    response = run((EGRID,))
    assert thermal(response)
    assert all(ln["results"] is None or ln["results"]["total_co2e_t"] is None for ln in thermal(response))
    assert response["categories"][STEAM] is None
    message = response["methodology_gate"]["categories"][STEAM]["message"]
    assert "eGRID2023 has no steam and heat factors" in message and "2025 GHG Emission Factors Hub" in message


def test_both_accepted_electricity_asks_and_picks_work_and_revert_while_steam_uses_the_hub() -> None:
    both = (HUB, EGRID)
    waiting = run(both)
    keys = [ln["key"] for ln in electricity(waiting)]
    assert keys and waiting["categories"][LOCATION] is None
    for line in electricity(waiting):
        assert line["results"] is None or line["results"]["total_co2e_t"] is None
        assert line["ef_source"]["id"] is None and "Choose one on the line" in line["ef_source"]["message"]
        pick = next(c for c in line["trace"]["choices"] if c["id"] == "ef_source")
        assert [o["id"] for o in pick["options"] if o["available"]] == [HUB, EGRID] and not pick["chosen"]
    hub_only = run((HUB,))
    assert waiting["categories"][STEAM]["total_co2e"] == pytest.approx(hub_only["categories"][STEAM]["total_co2e"])
    for source in both:
        picked = run(both, [event(key, CHOICE, "edited", source) for key in keys])
        assert picked["categories"][LOCATION]["total_co2e"] == pytest.approx(
            run((source,))["categories"][LOCATION]["total_co2e"])
        assert picked["categories"][STEAM]["total_co2e"] == pytest.approx(hub_only["categories"][STEAM]["total_co2e"])
        for line in electricity(picked):
            assert line["ef_source"]["id"] == source and line["results"]["total_co2e_t"] > 0
            dataset = line["trace"]["inputs"]["ef.CO2"]["recomputed"]["source"]["dataset"]
            assert dataset == ("eGRID2023" if source == EGRID else "2025 GHG Emission Factors Hub")
    reverted = run(both, [event(key, CHOICE, "edited", EGRID) for key in keys]
                   + [event(key, CHOICE, "edited", "follow_scope") for key in keys])
    assert reverted["categories"][LOCATION] is None


def test_hub_only_is_unmoved_and_offers_no_egrid_on_any_line() -> None:
    response = run((HUB,))
    (line,) = electricity(response)
    hub = emission_factor_source(HUB)
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(
        sum(MWH[name] * hub.electricity(REGIONS[name])["CO2"].value for name in MWH) / LB_PER_T)
    assert line["trace"]["inputs"]["ef.CO2"]["recomputed"]["source"]["table"] == "Table 6"
    for row in response["calculation_lines"]:
        assert EGRID not in json.dumps((row.get("trace") or {}).get("choices"))


def test_a_facility_on_us_average_has_no_egrid_figure_and_nothing_crashes() -> None:
    facilities = [{**KC, "gridRegion": "US Average"}, STL]
    response = run((EGRID,), facilities=facilities)
    (line,) = electricity(response)
    assert line["results"] is None or line["results"]["total_co2e_t"] is None
    assert response["categories"][LOCATION] is None and response["categories"][MARKET] is None
    assert any("'US Average' in eGRID2023" in n["message"] for n in response["needs_input"])
    json.dumps(response, allow_nan=False)
    assert run((HUB,), facilities=facilities)["categories"][LOCATION]["total_co2e"] > 0


def test_a_region_picked_on_the_line_takes_that_subregions_egrid_factors(monkeypatch: pytest.MonkeyPatch) -> None:
    """ZIP 10501 is served by NYCW or NYUP: the pick is worked on eGRID2023's rows, never the Hub's."""

    one_line_per_facility(monkeypatch)
    facilities = [{**KC, "address": "1 Main Street, Amawalk, NY 10501"}, STL]
    regions = {KC["name"]: "NYUP", STL["name"]: "RFCE"}
    before = next(ln for ln in electricity(run((EGRID,), facilities=facilities, regions=regions)) if "kc01" in ln["key"])
    picked = run((EGRID,), [event(before["key"], "choice|grid_region|", "edited", "NYCW")],
                 facilities=facilities, regions=regions)
    line = next(ln for ln in electricity(picked) if ln["key"] == before["key"])
    assert before["results"]["mass_t"]["CO2"] == pytest.approx(1200 * 242.089 / LB_PER_T)
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(1200 * 864.469 / LB_PER_T)
    assert line["trace"]["inputs"]["ef.CO2"]["recomputed"]["source"]["dataset"] == "eGRID2023"
