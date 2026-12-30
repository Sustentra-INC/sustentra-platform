"""BE-11e: the emission factor source of a calculation: per scope (Methodology review), per line (an override), the factor
row matched by category, fuel, gas, then unit, and never a silent fall back to another source.

Expected numbers are worked by hand from the sources' own tables: 1,000 MMBtu of each fuel, EPA GHG Hub Table 1 and
40 CFR 98 Tables C-1 / C-2 (kg CO2 per MMBtu, g CH4 and g N2O per MMBtu), GWP AR5 (CH4 28, N2O 265):

    fuel                          CO2 t    CH4 t   N2O t     CO2e t
    Natural Gas                   53.06    0.001   0.0001    53.1145      (53.06 + 28 x 0.001 + 265 x 0.0001)
    Bituminous                    93.28    0.011   0.0016    94.012       (93.28 + 0.308 + 0.424)
    Distillate Fuel Oil No. 2     73.96    0.003   0.0006    74.203       (73.96 + 0.084 + 0.159)
    Petroleum Coke (Solid), Hub   102.41   0.032   0.0042    104.419      (102.41 + 0.896 + 1.113)
    Petroleum Coke (Solid), C-2   102.41   0.003   0.0006    102.653      (102.41 + 0.084 + 0.159)

Only Petroleum Coke differs between the Hubs and Subpart C (the Hub's 32 g CH4 and 4.2 g N2O per MMBtu against
Table C-2's 3.0 and 0.6)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.tests.methodology_gate_support import ef_accepted
from backend.app.reference.emission_factor_loader import SOURCE_PATHS, source_supplies
from backend.app.services import calc_line_review as review
from backend.app.services import ef_source
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.services.calc_trace.test_calc_trace_decisions import block, event, line_of
from backend.tests.services.test_calculation_lines import KC, STL, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own




HUB25, HUB24, CFR = "epa_ghg_hub_2025", "epa_ghg_hub_2024", "epa_40cfr98_subpart_c"
EVERY = (HUB25, HUB24, CFR)  # all three accepted: the system picks none, each line waits for the reviewer's pick
NG = "s1:stationary:natural-gas:fac-kc01"
COAL = "s1:stationary:bituminous:fac-kc01"
DIESEL = "s1:stationary:distillate-fuel-oil-no-2:fac-kc01"
COKE = "s1:stationary:petroleum-coke-solid:fac-kc01"
FUELS = {NG: "natural_gas", COAL: "Bituminous", DIESEL: "Distillate Fuel Oil No. 2", COKE: "Petroleum Coke (Solid)"}
# key -> (CO2 t, CH4 t, N2O t, CO2e t) of 1,000 MMBtu, on the Hubs and on Subpart C
HUB = {NG: (53.06, 0.001, 0.0001, 53.1145), COAL: (93.28, 0.011, 0.0016, 94.012),
       DIESEL: (73.96, 0.003, 0.0006, 74.203), COKE: (102.41, 0.032, 0.0042, 104.419)}
SUBPART_C = {**HUB, COKE: (102.41, 0.003, 0.0006, 102.653)}
CH4 = "input|ef.CH4|recomputed"
CHOICE = ef_source.STREAM


def picks(default: str, **lines: str) -> list[dict[str, Any]]:
    """A pick on every line of ``all_four``: ``default``, or the source named for the line ("COKE" and so on)."""

    keys = {"NG": NG, "COAL": COAL, "DIESEL": DIESEL, "COKE": COKE}
    return [event(key, CHOICE, "edited", lines.get(name, default)) for name, key in keys.items()]


def run(store: FakeStore, source_id: str | tuple[str, ...] | None = None, events: list[dict[str, Any]] | None = None,
        attach: bool = True, **settings: Any) -> dict[str, Any]:
    """A recalculation with traces. ``source_id``: the accepted Scope 1 source(s), the 2025 Hub when none is said;
    ``attach=False`` leaves it to the test fixture (the 2025 Hub, accepted)."""

    recalculation = settings.pop("recalculation", {})
    engagement: dict[str, Any] = {
        "id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
        "settings": {"facilities": [KC, STL], "recalculation": recalculation, **settings}}
    if attach:
        engagement["methodology_ef_sources"] = ef_accepted(
            s1=source_id if isinstance(source_id, tuple) else (source_id or HUB25,))
    return EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, with_traces=True, line_decisions=events)


def mmbtu_store(*keys: str, quantity: float = 1000) -> FakeStore:
    store = FakeStore()
    for i, key in enumerate(keys):
        store.add_document(f"D{i}", "CT-S1-FUELQTY", [_gas(quantity, "2025-01-01", "2025-12-31", fuel=FUELS[key])])
    return store


def all_four() -> FakeStore:
    return mmbtu_store(NG, COAL, DIESEL, COKE)


def physical_store(fuel: str, quantity: float, unit: str, plant: str = "Kansas City Plant") -> FakeStore:
    store = FakeStore()
    store.add_document("P", "CT-S1-FUELQTY", [{**_gas(quantity, "2025-01-01", "2025-12-31", plant=plant, fuel=fuel),
                                               "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}])
    return store


def masses(response: dict[str, Any], key: str) -> tuple[float, ...]:
    line = line_of(response, key)
    mass, co2e = line["results"]["mass_t"], line["results"]["total_co2e_t"]
    return mass["CO2"], mass["CH4"], mass["N2O"], co2e


def assert_numbers(response: dict[str, Any], expected: dict[str, tuple[float, ...]]) -> None:
    for key, numbers in expected.items():
        assert masses(response, key) == pytest.approx(numbers, rel=1e-12), key


def stationary_lines(response: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {ln["key"]: ln for ln in response["calculation_lines"] if ":stationary:" in ln["key"]}


# --- the same lines under each source: hand-worked ---------------------------------------------------------------
@pytest.mark.parametrize("source_id, expected", [(None, HUB), (HUB25, HUB), (HUB24, HUB), (CFR, SUBPART_C)])
def test_natural_gas_coal_distillate_and_coke_lines_under_each_source_are_the_hand_worked_numbers(
        source_id: str | None, expected: dict[str, tuple[float, ...]]) -> None:
    response = run(all_four(), source_id)
    assert_numbers(response, expected)
    category = response["categories"]["stationary_combustion"]
    assert category["total_co2e"] == pytest.approx(sum(v[3] for v in expected.values()), rel=1e-12)
    assert response["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(category["total_co2e"], rel=1e-12)
    for line in stationary_lines(response).values():  # the trace says which source every gas came from
        assert line["ef_source"]["id"] == (source_id or HUB25)


def test_a_line_measured_in_a_physical_unit_under_the_hubs() -> None:
    """1,000,000 scf of natural gas, 1,000 gal of distillate, 1,000 short tons of bituminous: Table 1's per-unit factors."""

    for source_id in (None, HUB25, HUB24):
        gas = run(physical_store("natural_gas", 1_000_000, "scf"), source_id)
        assert masses(gas, NG)[:3] == pytest.approx((54.44, 0.00103, 0.0001), rel=1e-12)  # 0.05444 kg, 0.00103 g, 0.0001 g
        oil = run(physical_store("Distillate Fuel Oil No. 2", 1000, "gal"), source_id)
        assert masses(oil, DIESEL)[:3] == pytest.approx((10.21, 0.00041, 0.00008), rel=1e-12)
        coal = run(physical_store("Bituminous", 1000, "short_ton"), source_id)
        assert masses(coal, COAL)[:3] == pytest.approx((2325.0, 0.274, 0.04), rel=1e-12)


def test_hub_2024_and_hub_2025_stationary_factors_are_identical() -> None:
    """Every stationary fuel, every factor, heat content and unit; only the workbook row each came from differs."""

    def table(source_id: str) -> dict[str, Any]:
        rows = json.loads(SOURCE_PATHS[source_id].read_text(encoding="utf-8"))["stationary_combustion"]
        return {r["fuel_type"]: {k: v for k, v in r.items() if k != "source"} for r in rows}

    a, b = table(HUB25), table(HUB24)
    assert len(a) == 63 and a == b
    # and so a line's numbers do not move when the scope moves from one Hub to the other (above and by physical unit)
    assert run(all_four(), HUB24)["categories"]["stationary_combustion"]["total_co2e"] == \
        run(all_four(), HUB25)["categories"]["stationary_combustion"]["total_co2e"]


def test_the_trace_cites_each_gas_to_its_own_table_in_the_source() -> None:
    cfr = line_of(run(mmbtu_store(DIESEL), CFR), DIESEL)["trace"]
    assert cfr["inputs"]["ef.CO2"]["recomputed"]["source"]["table"] == "Table C-1"
    assert cfr["inputs"]["ef.CO2"]["recomputed"]["source"]["row"] == 15
    for gas in ("CH4", "N2O"):
        source = cfr["inputs"][f"ef.{gas}"]["recomputed"]["source"]
        assert source["table"] == "Table C-2" and source["row"] == 3 and "Subpart C" in source["dataset"]
    hub24 = line_of(run(mmbtu_store(NG), HUB24), NG)["trace"]
    assert {hub24["inputs"][f"ef.{g}"]["recomputed"]["source"]["row"] for g in ("CO2", "CH4", "N2O")} == {40}
    assert "Hub 2024" in hub24["inputs"]["ef.CO2"]["recomputed"]["source"]["dataset"]
    hub25 = line_of(run(mmbtu_store(NG), HUB25), NG)["trace"]
    assert {hub25["inputs"][f"ef.{g}"]["recomputed"]["source"]["row"] for g in ("CO2", "CH4", "N2O")} == {38}
    assert all(f"ef.{g}" in hub25["inputs"] and hub25["inputs"][f"ef.{g}"]["depends_on"] == ["ef_source"]
               for g in ("CO2", "CH4", "N2O"))


# --- nothing accepted: no source, and no number that needs one --------------------------------------------------------
def test_an_engagement_with_nothing_accepted_has_no_source_and_no_factor_figure() -> None:
    response = run_unaccepted(all_four())
    assert response["ef_sources"]["scopes"]["s1"]["source_id"] is None
    assert response["ef_sources"]["scopes"]["s1"]["origin"] == "none" and "default" not in response["ef_sources"]
    assert response["categories"]["stationary_combustion"] is None and response["scope_totals"]["scope1"] is None
    for line in stationary_lines(response).values():
        assert line["ef_source"] == {"id": None, "scope_default": None, "chosen_by": "default",
                                     "flag": "ef_source_unconfirmed"}
        assert set(line["results"]["mass_t"].values()) == {None} and line["results"]["total_co2e_t"] is None
        assert line["step1"]["total"]["quantity"] == pytest.approx(1000)  # the activity needs no source
        pick = next(c for c in line["trace"]["choices"] if c["id"] == "ef_source")
        assert not pick["chosen"] and not any(o["available"] for o in pick["options"])
    assert "nan" not in json.dumps(response).lower().split('"')


def test_a_methodology_choice_that_is_not_confirmed_or_not_mapped_names_no_source() -> None:
    assert ef_source.choice_from_records({})["s1"]["flag"] == ef_source.NO_DECISION
    pending = {"factor:scope1:aaa111": {"decision": {"status": "pending", "value": {"database": "40 CFR 98", "edition": ""}}}}
    rejected = {"factor:scope1:aaa111": {"decision": {"status": "rejected", "value": None}}}
    removed = {"factor:scope1:aaa111": {"removed": True, "decision": {
        "status": "accepted", "value": {"database": "40 CFR 98 Subpart C", "edition": ""}}}}
    for records in (pending, rejected, removed):
        assert ef_source.choice_from_records(records)["s1"] == ef_source.no_scope("s1")
    odd = {"factor:scope1:aaa111": {"decision": {"status": "accepted", "value": {
        "database": "DEFRA conversion factors", "edition": "2023"}}}}
    found = ef_source.choice_from_records(odd)["s1"]
    assert found["source_id"] is None and found["flag"] == ef_source.UNMAPPED and found["origin"] == "none"
    # accepted and unreadable: the gate stays closed, and the tables say why (flag 65)
    assert all(t["message"] for t in found["tables"].values())
    assert found["text"] == "DEFRA conversion factors 2023"  # the company's words stay readable


def run_unaccepted(store: FakeStore, records: dict[str, Any] | None = None) -> dict[str, Any]:
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL], "recalculation": {}},
                  "methodology_ef_sources": ef_source.choice_from_records(records or {})}
    return EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None, with_traces=True)


@pytest.mark.parametrize("database, edition, expected", [
    ("U.S. EPA GHG Emission Factors Hub", "2025", HUB25),
    ("EPA GHG Emission Factors Hub", "2024", HUB24),
    ("EPA Hub 2024", "", HUB24),
    ("GHG Emission Factors Hub (last modified June 5, 2024)", "", HUB24),
    ("40 CFR Part 98, Subpart C", "", CFR),
    ("40 CFR 98 Subpart C Table C-1", "2023", CFR),
    ("EPA GHG Emission Factors Hub", "", None),  # no edition: never guessed
    ("EPA GHG Emission Factors Hub", "2023", None),
    ("EPA GHG Emission Factors Hub", "1990-2022 (September 2024)", None),
    ("IPCC 2006 Guidelines", "2006", None),
    ("", "", None),
])
def test_free_text_maps_to_a_source_id_or_to_none(database: str, edition: str, expected: str | None) -> None:
    assert ef_source.normalise(database, edition) == expected


def row(value: dict[str, Any], status: str = "accepted") -> dict[str, Any]:
    return {"decision": {"status": status, "value": value}}


def test_a_structured_source_id_wins_over_the_free_text_and_which_scope_a_row_is_in_decides_where() -> None:
    records = {
        "factor:scope1:aaa111": row({"database": "EPA GHG Emission Factors Hub", "edition": "2025", "source_id": CFR}),
        "factor:scope2:bbb222": row({"database": "DESNZ", "edition": "2026"}),
        "factor:scope1:ccc333": row({"database": "EPA GHG Emission Factors Hub", "edition": "2024"}, "accepted"),
    }
    chosen = ef_source.choice_from_records(records)
    # two accepted sources supply stationary combustion: the system picks neither
    assert chosen["s1"]["source_id"] is None and chosen["s1"]["flag"] == ef_source.SEVERAL
    assert chosen["s1"]["accepted_source_ids"] == [CFR, HUB24]
    assert chosen["s1"]["tables"]["mobile"]["source_id"] == HUB24  # only one of them supplies mobile combustion
    assert chosen["s2"]["source_id"] is None and chosen["s2"]["flag"] == ef_source.NOT_LOADED
    assert chosen["s2"]["not_loaded"] == ["desnz_ghg_conversion_2026"] and chosen["s2"]["text"] == "DESNZ 2026"
    assert chosen["s2"]["tables"]["electricity_location"]["message"] == "2026 Government GHG Conversion Factors for Company Reporting isn't available in Sustentra yet."


def test_unmapped_ambiguous_or_missing_methodology_text_is_flagged_on_the_line_and_trace() -> None:
    def with_text(database: str, edition: str) -> dict[str, Any]:
        records = {"factor:scope1:aaa111": row({"database": database, "edition": edition})}
        store = mmbtu_store(NG)
        engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                      "settings": {"facilities": [KC, STL], "recalculation": {}},
                      "methodology_ef_sources": ef_source.choice_from_records(records)}
        return EngagementRecalculationService(store, store, store).recalculate(
            engagement, _own, None, with_traces=True)

    for text, flag in ((("DEFRA", "2023"), "ef_source_unconfirmed"),
                       (("2025 GHG Emission Factors Hub (factors from 40 CFR Part 98 Subpart C)", ""),
                        "ef_source_ambiguous"),
                       (("EPA Hub", "2025 Table C-1"), "ef_source_ambiguous")):
        line = line_of(with_text(*text), NG)
        assert line["ef_source"]["id"] is None and line["ef_source"]["flag"] == flag, text
        assert flag in line["trace"]["flags"] and line["results"]["total_co2e_t"] is None
    confirmed = line_of(run(mmbtu_store(NG), HUB24), NG)  # a confirmed, mapped decision: purple, no flag
    assert "flag" not in confirmed["ef_source"] and confirmed["trace"]["inputs"]["ef.CO2"]["depends_on"] == ["ef_source"]
    assert ef_source.normalise("EPA Hub 2023 (updated 2024)", "") is None  # any other year: not guessed
    both = ef_source.choice_from_records({"factor:scope1:a": row({"database": "Hub 2025 and 40 CFR 98", "edition": ""})}
                                         )["s1"]  # both accepted (flag 80): the table they share waits for a pick
    assert both["flag"] == ef_source.SEVERAL and both["accepted_source_ids"] == [HUB25, CFR]
    assert both["tables"]["mobile"]["source_id"] == HUB25


def test_the_methodology_choice_drives_the_scope() -> None:
    response = run(all_four(), CFR)
    assert response["ef_sources"]["scopes"]["s1"]["source_id"] == CFR
    assert response["ef_sources"]["scopes"]["s2"]["source_id"] == HUB25
    assert response["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(323.9825, rel=1e-12)


# --- a gallon line on Subpart C, and every other source with no factor: never a fall back ------------------------------
def test_a_gallon_line_on_subpart_c_says_so_and_is_not_calculated_on_another_source() -> None:
    response = run(physical_store("Distillate Fuel Oil No. 2", 1000, "gal"), CFR)
    line = line_of(response, DIESEL)
    assert line["results"]["total_co2e_t"] is None and "calculation_failed" in line["flags"]
    assert ef_source.NO_FACTOR in line["flags"]
    issue = line["ef_source"]["issue"]
    assert issue["reason"] == "no_factor_in_source" and issue["missing"] == "unit" and issue["unit"] == "gal"
    assert "no per-gallon factor" in issue["message"] and "Subpart C" in issue["message"]
    assert issue["options"] == [HUB25, HUB24]  # the sources that can value the line, to pick from
    assert response["categories"]["stationary_combustion"] is None  # nothing was counted from Hub 2025 instead
    asked = [n for n in response["needs_input"] if n["kind"] == "ef_source_choice"]
    assert len(asked) == 1 and asked[0]["reason"] == "no_factor_in_source" and asked[0]["missing"] == "unit"
    assert asked[0]["ef_source"] == CFR and asked[0]["line_keys"] == [DIESEL]
    assert asked[0]["category"] == "stationary_combustion" and asked[0]["options"] == [HUB25, HUB24]
    assert line["inputs_incomplete"] is True
    trace = line["trace"]
    assert trace["state"] == "blocked" and trace["blocking"] == [{"input_id": "ef_source", "message": issue["message"]}]
    options = {o["id"]: o for c in trace["choices"] if c["id"] == "ef_source" for o in c["options"]}
    assert {k: o["available"] for k, o in options.items()} == {HUB25: True, HUB24: True, CFR: False}  # PRO-162
    assert options[CFR]["code"] == "no_factor_in_source" and "no per-gallon factor" in options[CFR]["why_unavailable"]


def test_a_fuel_the_source_does_not_list_needs_a_choice_with_the_missing_part_named() -> None:
    wood = physical_store("North American Hardwood", 1000, "MMBtu")
    response = run(wood, CFR)
    asked = next(n for n in response["needs_input"] if n["kind"] == "ef_source_choice")
    assert asked["reason"] == "no_factor_in_source" and asked["missing"] == "fuel"
    assert asked["options"] == [HUB25, HUB24] and "no factor for North American Hardwood" in asked["message"]
    assert response["categories"]["stationary_combustion"] is None
    assert asked["unit"] == "MMBtu" and asked["line_keys"] == ["biogenic:biogenic:north-american-hardwood:fac-kc01"]


def test_availability_is_category_then_fuel_then_gas_then_unit() -> None:
    assert ef_source.availability(HUB25, "Natural Gas", "scf").available
    assert ef_source.availability(HUB25, "Natural Gas", "MMBtu").basis == "per_energy"
    assert ef_source.availability(HUB25, "Natural Gas", "scf").basis == "per_unit"
    a = ef_source.availability(CFR, "Natural Gas", "MMBtu")
    assert a.available and a.basis == "per_energy"
    assert ef_source.availability(CFR, "Natural Gas", "therm").available  # an energy unit: Step 2 converts it to MMBtu
    assert ef_source.availability(HUB25, "Natural Gas", "scf", "mobile_combustion").missing == "category"
    assert ef_source.availability(CFR, "Bamboo", "MMBtu").missing == "fuel"
    assert ef_source.availability(CFR, "Natural Gas", "scf").missing == "unit"
    assert ef_source.availability(HUB25, "Natural Gas", "gal").missing == "unit"  # a gas fuel in gallons: no factor
    assert ef_source.availability(HUB25, "Distillate Fuel Oil No. 2", "gal").available
    for source_id in (s for s in SOURCE_PATHS if source_supplies(s, "stationary")):
        # every gas of an available row is there: a row with no CH4 is unavailable
        assert all(ef_source.availability(source_id, "Natural Gas", "MMBtu").available for _ in range(1))


# --- the line override ---------------------------------------------------------------------------------------------
def test_the_pick_decides_every_gas_of_the_line_and_its_category_and_scope_totals() -> None:
    store = all_four()
    before = run(store, EVERY, events=picks(HUB25))
    after = run(store, EVERY, events=picks(HUB25, COKE=CFR))
    line = line_of(after, COKE)
    assert masses(after, COKE) == pytest.approx(SUBPART_C[COKE], rel=1e-12)
    assert line["ef_source"] == {"id": CFR, "scope_default": None, "chosen_by": "reviewer"}
    for gas in ("CO2", "CH4", "N2O"):  # every gas reads the picked source
        assert line["trace"]["inputs"][f"ef.{gas}"]["recomputed"]["source"]["dataset"].startswith("EPA 40 CFR Part 98")
    assert block(line["trace"], "emissions.CH4")["recomputed"]["result"]["value"] == pytest.approx(0.003, rel=1e-12)
    pick = next(c for c in line["trace"]["choices"] if c["id"] == "ef_source")
    assert pick["chosen"] == CFR and pick["chosen_by"] == "reviewer" and "depends_on" not in pick
    assert line["decisions"]["applied"][0]["id"] == "ef_source" and line["decisions"]["not_applied"] == []
    # the other lines are untouched, and the category and scope totals follow the line by exactly its difference
    for key in (NG, COAL, DIESEL):
        assert masses(after, key) == masses(before, key)
    drop = HUB[COKE][3] - SUBPART_C[COKE][3]
    assert after["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(
        before["categories"]["stationary_combustion"]["total_co2e"] - drop, rel=1e-12)
    assert after["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(
        before["scope_totals"]["scope1"]["total_co2e"] - drop, rel=1e-12)
    assert after["categories"]["stationary_combustion"]["total_mass_t"]["CH4"] == pytest.approx(
        0.001 + 0.011 + 0.003 + 0.003, rel=1e-12)


def test_with_several_accepted_sources_a_line_is_empty_until_picked_and_the_totals_wait_for_every_line() -> None:
    response = run(all_four(), (HUB25, CFR), events=[event(COKE, CHOICE, "edited", HUB25)])
    assert masses(response, COKE) == pytest.approx(HUB[COKE], rel=1e-12)
    waiting = line_of(response, COAL)
    assert waiting["results"]["total_co2e_t"] is None and set(waiting["results"]["mass_t"].values()) == {None}
    assert waiting["ef_source"]["flag"] == "ef_source_not_picked"
    assert waiting["ef_source"]["message"] == "More than one emission factor source is accepted for Scope 1. Choose one on the line."
    assert waiting["recomputed_awaiting"]["message"] == waiting["ef_source"]["message"]
    # never a part of a total
    assert response["categories"]["stationary_combustion"] is None and response["scope_totals"]["scope1"] is None
    gated = response["methodology_gate"]["categories"]["stationary_combustion"]
    assert gated["awaiting"] == ["ef_source_s1"] and "Choose one on the line" in gated["message"]
    asked = [n for n in response["needs_input"] if n["kind"] == "ef_source_not_picked"]
    assert sorted(k for n in asked for k in n["line_keys"]) == sorted([NG, COAL, DIESEL])
    picked = run(all_four(), (HUB25, CFR), events=picks(CFR, COKE=HUB25))
    expected = SUBPART_C[NG][3] + SUBPART_C[COAL][3] + SUBPART_C[DIESEL][3] + HUB[COKE][3]
    assert picked["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(expected, rel=1e-12)


def test_a_line_takes_one_of_the_panels_sources_that_methodology_did_not_accept() -> None:
    """PRO-162 (Claire's calculation panel spec, rows 13 and 41): it was empty before."""

    line = line_of(run(mmbtu_store(COKE), events=[event(COKE, CHOICE, "edited", CFR)]), COKE)
    assert line["ef_source"] == {"id": CFR, "scope_default": HUB25, "chosen_by": "reviewer"}
    assert line["results"]["total_co2e_t"] == pytest.approx(SUBPART_C[COKE][3], rel=1e-12)


def test_a_pick_of_any_other_source_that_is_not_accepted_leaves_the_line_empty() -> None:
    response = run(mmbtu_store(COKE), events=[event(COKE, CHOICE, "edited", "egrid_2023")])
    line = line_of(response, COKE)
    assert line["ef_source"]["id"] is None and line["ef_source"]["flag"] == "ef_source_not_accepted"
    assert "isn't an accepted source for Scope 1" in line["ef_source"]["message"]
    assert line["results"]["total_co2e_t"] is None and response["categories"]["stationary_combustion"] is None
    assert [n["reason"] for n in line["decisions"]["not_applied"]] == ["option_not_available"]


@pytest.mark.parametrize("source_id, why", [("desnz_ghg_conversion_2026", "isn't available in Sustentra yet"),
                                            ("green_e_residual_mix_2025", "has no factor for")])
def test_the_only_accepted_source_shows_as_the_lines_though_it_gives_no_factor(source_id: str, why: str) -> None:
    line = line_of(run(mmbtu_store(COKE), source_id), COKE)
    choice = next(c for c in line["trace"]["choices"] if c["id"] == "ef_source")
    assert choice["chosen"] == source_id and line["results"]["total_co2e_t"] is None
    shown = next(o for o in choice["options"] if o["id"] == source_id)
    assert not shown["available"] and why in shown["why_unavailable"]


def test_two_accepted_sources_one_not_loaded_still_leave_the_pick_to_the_reviewer() -> None:
    line = line_of(run(mmbtu_store(COKE), ("desnz_ghg_conversion_2026", HUB25, CFR)), COKE)
    assert next(c for c in line["trace"]["choices"] if c["id"] == "ef_source")["chosen"] == ""


def test_records_in_several_units_of_a_line_with_no_factor_are_never_added_up() -> None:
    """The 28 Dec recording: one natural gas line of MMBtu and therm records while Green-e is the Scope 1 source."""

    store = FakeStore()
    for i, (quantity, unit) in enumerate([(4306.70, "MMBtu"), (1156.00, "therm"), (819.00, "MMBtu")]):
        store.add_document(f"G{i}", "CT-S1-FUELQTY", [{**_gas(quantity, f"2025-0{i + 1}-01", f"2025-0{i + 1}-28"),
                                                       "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}])
    held = line_of(run(store, "green_e_residual_mix_2025"), NG)
    for total in [held["step1"]["total"], *(r["total"] for r in held["step1"]["runs"])]:
        assert total["quantity"] != pytest.approx(4306.70 + 1156.00 + 819.00), total
    assert held["results"]["total_co2e_t"] is None
    worked = line_of(run(store), NG)["step1"]
    assert (worked["total"]["quantity"], worked["total"]["unit"]) == (pytest.approx(4306.70 + 115.60 + 819.00), "MMBtu")


def test_two_lines_of_one_fuel_on_two_sources_each_count_on_their_own_source() -> None:
    store = FakeStore()
    store.add_document("K", "CT-S1-FUELQTY", [_gas(1000, "2025-01-01", "2025-12-31", fuel=FUELS[COKE])])
    store.add_document("S", "CT-S1-FUELQTY", [_gas(1000, "2025-01-01", "2025-12-31", plant="St Louis Plant",
                                                  fuel=FUELS[COKE])])
    stl = "s1:stationary:petroleum-coke-solid:fac-stl2"
    response = run(store, EVERY, events=[event(COKE, CHOICE, "edited", HUB25), event(stl, CHOICE, "edited", CFR)])
    category = response["categories"]["stationary_combustion"]
    assert category["total_mass_t"]["CH4"] == pytest.approx(0.032 + 0.003, rel=1e-12)
    assert category["total_co2e"] == pytest.approx(HUB[COKE][3] + SUBPART_C[COKE][3], rel=1e-12)
    assert len(category["lines"]) == 2 and {i.get("ef_source") for i in category["details"]["inputs"]} == {None, CFR}
    assert masses(response, COKE) == pytest.approx(HUB[COKE], rel=1e-12)
    assert masses(response, stl) == pytest.approx(SUBPART_C[COKE], rel=1e-12)


def test_a_picked_source_with_no_factor_for_the_line_gives_no_figure() -> None:
    store = physical_store("Distillate Fuel Oil No. 2", 1000, "gal")
    response = run(store, (HUB25, CFR), events=[event(DIESEL, CHOICE, "edited", CFR)])  # a stored pick that cannot be used
    line = line_of(response, DIESEL)
    assert line["results"]["total_co2e_t"] is None and line["ef_source"]["issue"]["reason"] == "no_factor_in_source"
    assert response["categories"]["stationary_combustion"] is None  # never another source in its place
    refused = line["decisions"]["not_applied"]
    assert refused and refused[0]["reason"] == "option_not_available" and "no per-gallon factor" in refused[0]["message"]
    assert line["ef_source"]["id"] == CFR  # what it was asked to use, and could not


def test_a_hand_entered_factor_is_kept_and_marked_stale_when_the_source_changes_and_comes_back_on_a_switch_back() -> None:
    store = mmbtu_store(COKE)
    on = (HUB25, CFR)
    automatic = line_of(run(store, on, events=[event(COKE, CHOICE, "edited", HUB25)]), COKE)["trace"]  # what the decision replaces, as the POST stores it
    typed = event(COKE, CH4, "edited", 20.0, "g/MMBtu")
    typed["record"]["decision"]["basis"] = review.basis_of(automatic, automatic["inputs"]["ef.CH4"])
    on_hub = run(store, on, events=[typed, event(COKE, CHOICE, "edited", HUB25)])
    assert masses(on_hub, COKE)[1] == pytest.approx(1000 * 20.0 / 1e6, rel=1e-12)  # applied on the scope's source
    moved = run(store, on, events=[typed, event(COKE, CHOICE, "edited", CFR)])
    line = line_of(moved, COKE)
    stale = [n for n in line["decisions"]["not_applied"] if n["id"] == "ef.CH4"]
    assert stale and stale[0]["reason"] == "stale" and "emission factor source changed" in stale[0]["message"]
    assert stale[0]["automatic_then"]["value"] == 32.0 and stale[0]["automatic_now"]["value"] == 3.0
    assert masses(moved, COKE)[1] == pytest.approx(0.003, rel=1e-12)  # the source's own factor shows
    assert line["trace"]["inputs"]["ef.CH4"]["recomputed"]["status"] == "reference"  # the source's factor shows
    # chosen back to the scope's source: the line, and the entry, are as they were before the switch
    back = run(store, on, events=[typed, event(COKE, CHOICE, "edited", HUB25)])
    assert masses(back, COKE) == masses(on_hub, COKE)
    assert not [n for n in line_of(back, COKE)["decisions"]["not_applied"] if n["id"] == "ef.CH4"]


def test_eq2_factors_follow_the_line_source_too() -> None:
    """Bituminous in short tons on the Hubs: Eq. 2's per-MMBtu factors are the line's source's (identical on both Hubs)."""

    store = physical_store("Bituminous", 1000, "short_ton")
    trace = line_of(run(store, HUB24), COAL)["trace"]
    assert trace["inputs"]["ef2.CH4"]["recomputed"]["source"]["dataset"].endswith("Hub 2024")
    assert trace["inputs"]["ef2.CH4"]["recomputed"]["value"] == 11 and trace["inputs"]["ef2.CH4"]["recomputed"]["source"]["row"] == 20
    options = {o["id"]: o["available"] for c in trace["choices"] if c["id"] == "ef_source" for o in c["options"]}
    assert options == {HUB25: True, HUB24: True, CFR: False}  # short tons: Subpart C has no per-short-ton factor


def test_a_decision_post_is_checked_and_worked_in_the_run_that_checks_it() -> None:
    """The engine's ``proposal`` path: the pick of one request is calculated, and refused when the source has no factor."""

    store = all_four()
    stream = ef_source.STREAM

    def propose(key: str, option: str) -> tuple[review.Proposal, dict[str, Any]]:
        def make(trace: dict[str, Any]) -> dict[str, Any]:
            choice = review.find_choice(trace, "ef_source")
            assert choice is not None
            return review.decide_choice(review.new_record(stream), choice, "choose", option_id=option,
                                        reason="Company reports on Subpart C", actor=ACTOR, now=NOW)

        proposal = review.Proposal(key, stream, make)
        engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                      "settings": {"facilities": [KC, STL], "recalculation": {}},
                      "methodology_ef_sources": ef_accepted(s1=EVERY)}
        response = EngagementRecalculationService(store, store, store).recalculate(
            engagement, _own, None, with_traces=True, line_decisions=[], proposal=proposal)
        return proposal, response

    proposal, response = propose(COKE, CFR)
    assert proposal.error is None and proposal.record is not None
    assert masses(response, COKE) == pytest.approx(SUBPART_C[COKE], rel=1e-12)
    assert line_of(response, COKE)["decisions"]["applied"][0]["value"] == CFR
    proposal, response = propose(COKE, HUB24)  # to another source with the same numbers
    assert proposal.error is None and masses(response, COKE) == pytest.approx(HUB[COKE], rel=1e-12)


ACTOR = review.Actor(user_id="u1", name="Ann Reviewer", login="ann@acme.test")
NOW = __import__("datetime").datetime(2026, 11, 30, 9, 0, tzinfo=__import__("datetime").UTC)


# --- BE-14 ---------------------------------------------------------------------------------------------------------
def test_a_locked_category_is_untouched_by_the_scope_source_and_by_a_line_pick() -> None:
    store = all_four()
    locked = run(store, EVERY, events=[event(COKE, CHOICE, "edited", HUB25)], enabledCategories=["mobile"])
    assert locked["categories"]["stationary_combustion"] is None
    assert locked["calculation_line_decisions"]["held_by_lock"] == 1  # kept, never applied
    for line in locked["calculation_lines"]:
        if ":stationary:" in line["key"]:
            assert line["locked"] is True and "ef_source" not in line and not line.get("trace")
    assert not [n for n in locked["needs_input"] if n["kind"] == "ef_source_choice"]
    # the same engagement, unlocked, uses the pick
    assert masses(run(store, EVERY, events=[event(COKE, CHOICE, "edited", HUB25)]), COKE) == pytest.approx(
        HUB[COKE], rel=1e-12)


# --- review round (C-1, I-3, minors) --------------------------------------------------------------------------------
def test_a_pick_with_no_reason_and_a_follow_scope_choice_follow_the_scope() -> None:
    """A source other than the scope's needs a reason, so a stored pick without one was the scope's own source when it
    was made: it must follow the scope, not pin it. The same for ``follow_scope``."""

    store = mmbtu_store(COKE)
    no_reason = event(COKE, CHOICE, "accepted", HUB25)  # accepted: no reason recorded
    follow = event(COKE, CHOICE, "edited", ef_source.FOLLOW_SCOPE)
    for stored in (no_reason, follow):
        on_cfr = run(store, CFR, events=[stored])  # the scope has moved to Subpart C since
        line = line_of(on_cfr, COKE)
        assert line["ef_source"]["id"] == CFR and line["ef_source"]["chosen_by"] == "default"
        assert masses(on_cfr, COKE) == pytest.approx(SUBPART_C[COKE], rel=1e-12)
        assert line["decisions"]["applied"][0]["uses"] == "the line follows its scope's emission factor source"
        assert line["trace"]["choices"][-1]["chosen_by"] == "default"  # the trace and the line agree
    pinned = event(COKE, CHOICE, "edited", HUB25)  # with a reason: a real pin
    assert masses(run(store, (CFR, HUB25), events=[pinned]), COKE) == pytest.approx(HUB[COKE], rel=1e-12)


def test_the_choice_state_of_the_trace_and_the_line_agree_when_the_pick_cannot_be_used() -> None:
    response = run(physical_store("Distillate Fuel Oil No. 2", 1000, "gal"), (HUB25, CFR),
                   events=[event(DIESEL, CHOICE, "edited", CFR)])
    line = line_of(response, DIESEL)
    pick = next(c for c in line["trace"]["choices"] if c["id"] == "ef_source")
    assert (line["ef_source"]["id"], line["ef_source"]["chosen_by"]) == (CFR, "reviewer")
    assert (pick["chosen"], pick["chosen_by"]) == (CFR, "reviewer") and "depends_on" not in pick
    assert [b["input_id"] for b in line["trace"]["blocking"]] == ["ef_source"]


def test_a_gallon_line_on_subpart_c_is_calculated_on_eq2_when_a_heat_content_is_decided() -> None:
    """Subpart C has per-MMBtu factors only: with the line's HHV decided (0.138 MMBtu per gallon), Eq. 2 applies.
    1,000 gal x 0.138 = 138 MMBtu: CO2 138 x 73.96 / 1000 = 10.20648 t, CH4 138 x 3 / 1e6, N2O 138 x 0.6 / 1e6."""

    store = physical_store("Distillate Fuel Oil No. 2", 1000, "gal")
    hhv = event(DIESEL, "input|hhv|recomputed", "edited", 0.138, "MMBtu/gal")
    response = run(store, CFR, events=[hhv])
    assert response["needs_input"] == []
    assert masses(response, DIESEL)[:3] == pytest.approx((10.20648, 0.000414, 0.0000828), rel=1e-12)
    category = response["categories"]["stationary_combustion"]
    assert category["total_co2e"] == pytest.approx(10.20648 + 28 * 0.000414 + 265 * 0.0000828, rel=1e-12)
    assert ef_source.availability(CFR, "Distillate Fuel Oil No. 2", "gal", hhv=0.138).basis == "per_energy_eq2"
    assert not ef_source.availability(CFR, "Distillate Fuel Oil No. 2", "gal").available  # no energy basis: refused
    assert ef_source.hhv_available({"input|hhv|recomputed": hhv["record"]}, "gal") == 0.138
    assert ef_source.hhv_available({"input|hhv|recomputed": hhv["record"]}, "scf") is None  # another unit
    # chosen on a Hub-built line that holds the HHV: the option is available once the HHV is decided
    on_hub = run(store, (HUB25, CFR), events=[hhv, event(DIESEL, CHOICE, "edited", HUB25)])
    options = {o["id"]: o["available"] for c in line_of(on_hub, DIESEL)["trace"]["choices"] if c["id"] == "ef_source"
               for o in c["options"]}
    assert options[CFR] is True


def test_an_eq2_factor_follows_a_stored_line_pick() -> None:
    store = physical_store("Bituminous", 1000, "short_ton")
    pick = event(COAL, CHOICE, "edited", HUB24)
    trace = line_of(run(store, (HUB25, HUB24), events=[pick]), COAL)["trace"]
    assert trace["inputs"]["ef2.CH4"]["recomputed"]["source"]["row"] == 20  # Hub 2024's row, not Hub 2025's 18
    assert trace["inputs"]["ef2.CH4"]["recomputed"]["source"]["dataset"].endswith("Hub 2024")


def test_a_pick_that_cannot_be_counted_in_the_totals_is_reported_not_applied(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ``not_counted`` path: the line carries a decided figure as well as a pick, and the totals cannot take it."""

    from backend.app.services import line_totals

    def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("cannot count")

    monkeypatch.setattr(line_totals, "apply", boom)
    store = mmbtu_store(COKE)
    plain = run(store)
    on = (HUB25, CFR)
    edited = event(COKE, "input|activity.total|recomputed", "edited", 2000.0, "MMBtu")
    response = run(store, on, events=[event(COKE, CHOICE, "edited", CFR), edited])
    line = line_of(response, COKE)
    assert [n["reason"] for n in line["decisions"]["not_applied"] if n["id"] == "activity.total"] == ["could_not_count"]
    assert response["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(
        SUBPART_C[COKE][3], rel=1e-12)  # the category still counts the line on its source, at its calculated figure
    assert plain["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(HUB[COKE][3], rel=1e-12)


def test_an_implausible_heat_content_blocks_the_subpart_c_line_instead_of_driving_a_number() -> None:
    """138 for 0.138 MMBtu per gallon would make the line 1,000 times too high: it is blocked, not counted."""

    store = physical_store("Distillate Fuel Oil No. 2", 1000, "gal")
    response = run(store, CFR, events=[event(DIESEL, "input|hhv|recomputed", "edited", 138.0, "MMBtu/gal")])
    line = line_of(response, DIESEL)
    assert line["results"]["total_co2e_t"] is None and response["categories"]["stationary_combustion"] is None
    asked = [n for n in response["needs_input"] if n["kind"] == "ef_source_choice"]
    assert len(asked) == 1 and asked[0]["reason"] == "hhv_implausible" and asked[0]["missing"] == "hhv"
    assert "outside" in asked[0]["message"] and asked[0]["line_keys"] == [DIESEL]
    assert line["ef_source"]["issue"]["reason"] == "hhv_implausible" and "hhv_implausible" in line["flags"]
    assert line["trace"]["state"] == "blocked" and line["inputs_incomplete"] is True
    option = next(o for c in line["trace"]["choices"] if c["id"] == "ef_source" for o in c["options"] if o["id"] == CFR)
    assert option["available"] is False and option["code"] == "hhv_implausible"
    # the same value is refused on the Hub-built line too (the existing check), and Btu per gallon likewise
    on_hub = line_of(run(store, events=[event(DIESEL, "input|hhv|recomputed", "edited", 138.0, "MMBtu/gal")]), DIESEL)
    assert [n["reason"] for n in on_hub["decisions"]["not_applied"]] == ["invalid_value"]
    assert ef_source.availability(CFR, "Distillate Fuel Oil No. 2", "gal", hhv=138000.0).missing == "hhv"
    assert ef_source.availability(CFR, "Distillate Fuel Oil No. 2", "gal", hhv=0.138).available


def test_a_plausible_heat_content_is_applied_and_cited_on_the_line_it_drives() -> None:
    store = physical_store("Distillate Fuel Oil No. 2", 1000, "gal")
    response = run(store, CFR, events=[event(DIESEL, "input|hhv|recomputed", "edited", 0.14, "MMBtu/gal")])
    line = line_of(response, DIESEL)
    assert masses(response, DIESEL)[0] == pytest.approx(1000 * 0.14 * 73.96 / 1000, rel=1e-12)  # 10.3544 t
    applied = [a for a in line["decisions"]["applied"] if a["id"] == "hhv"]
    assert applied and applied[0]["value"] == 0.14 and "drives" in applied[0]["uses"]
    assert not [n for n in line["decisions"]["not_applied"] if n["id"] == "hhv"]
    trace = line["trace"]
    hhv = trace["inputs"]["hhv"]["recomputed"]
    assert hhv["value"] == 0.14 and hhv["status"] == "edited" and hhv["source"]["kind"] == "entered"
    assert line["step2"]["source"] == "Heat content (HHV) decided for this line" and line["step2"]["factor"] == 0.14
