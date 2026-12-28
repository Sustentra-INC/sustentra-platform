"""BE-11f: the three stationary-combustion emission factor sources (EPA Hub 2025, EPA Hub 2024,
40 CFR Part 98 Subpart C) are faithful to the official files and loadable by id.

The expected values below are hard-coded from the official files, with the workbook row or Table
C-1 / C-2 row they were read from. Each is also re-read straight from the source file in the test
(openpyxl cells for the Hub, the raw XML text for Subpart C) without the converter scripts.
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import re
from pathlib import Path

import pytest

from backend.app.reference.emission_factor_loader import (
    DEFAULT_PATH,
    DEFAULT_SOURCE_ID,
    EmissionFactorNotFoundError,
    default_emission_factor_reference,
    emission_factor_source,
    emission_factor_source_ids,
    emission_factor_sources,
    fuel_key,
    fuel_key_map,
)

openpyxl = pytest.importorskip("openpyxl")

from backend.scripts import build_hub_diff_report, build_subpart_c_reference  # noqa: E402
from backend.scripts.build_emission_factor_reference import build  # noqa: E402

EF_DIR = Path(DEFAULT_PATH).parent
HUB_2025_XLSX = EF_DIR / "source" / "ghg-emission-factors-hub-2025.xlsx"
HUB_2024_XLSX = EF_DIR / "source" / "ghg-emission-factors-hub-2024.xlsx"
SUBPART_C_XML = EF_DIR / "source" / "ecfr-40cfr98-subpartC-2026-11-25.xml"

HUB_2025_JSON_SHA256 = "00c686a611c5366a6c370647d7dd7e608bb6039887251ec3165855c5f69dfc57"

# (fuel, workbook row, HHV, kg CO2/mmBtu, g CH4/mmBtu, g N2O/mmBtu). Hub 2024 and 2025 Table 1 differ
# only in row numbers (2025 has two fewer header rows above Table 1).
HUB_VALUES = [
    ("Anthracite", 19, 25.09, 103.69, 11, 1.6),
    ("Bituminous", 20, 24.93, 93.28, 11, 1.6),
    ("Sub-bituminous", 21, 17.25, 97.17, 11, 1.6),
    ("Lignite", 22, 14.21, 97.72, 11, 1.6),
    ("Coal Coke", 27, 24.8, 113.67, 11, 1.6),
    ("Municipal Solid Waste", 29, 9.95, 90.7, 32, 4.2),
    ("Petroleum Coke (Solid)", 30, 30, 102.41, 32, 4.2),
    ("Wood and Wood Residuals", 37, 17.48, 93.8, 7.2, 3.6),
    ("Natural Gas", 40, 0.001026, 53.06, 1, 0.1),
    ("Blast Furnace Gas", 42, 9.2e-05, 274.32, 0.022, 0.1),
    ("Coke Oven Gas", 43, 0.000599, 46.85, 0.48, 0.1),
    ("Propane Gas", 45, 0.002516, 61.46, 3, 0.6),
    ("Landfill Gas", 47, 0.000485, 52.07, 3.2, 0.63),
    ("Motor Gasoline", 68, 0.125, 70.22, 3, 0.6),
    ("Distillate Fuel Oil No. 2", 57, 0.138, 73.96, 3, 0.6),
    ("Propane", 74, 0.091, 62.87, 3, 0.6),
    ("Vegetable Oil", 85, 0.12, 81.55, 1.1, 0.11),
    ("Biodiesel (100%)", 82, 0.128, 73.84, 1.1, 0.11),
    ("Ethanol (100%)", 83, 0.084, 68.44, 1.1, 0.11),
]
HUB_2024_ROWS = {name: row for name, row, *_ in HUB_VALUES}
HUB_2025_ROWS = {**{name: row - 2 for name, row in HUB_2024_ROWS.items()}}
# Kraft pulping liquor: kg CO2, g CH4, g N2O per mmBtu (no HHV, no per-unit factors).
HUB_KRAFT = [("North American Softwood", 94.4, 1.9, 0.42), ("Bagasse", 95.5, 1.9, 0.42), ("Straw", 95.1, 1.9, 0.42)]
HUB_KRAFT_ROW_2024 = {"North American Softwood": 87, "Bagasse": 89, "Straw": 91}

# Subpart C: (fuel, Table C-1 row, HHV, kg CO2/mmBtu, Table C-2 row, kg CH4/mmBtu, kg N2O/mmBtu).
# Table C-1 / C-2 as in 40 CFR Part 98 Subpart C, eCFR as of 2026-11-25.
C_VALUES = [
    ("Anthracite", 2, 25.09, 103.69, 1, 1.1e-2, 1.6e-3),
    ("Bituminous", 3, 24.93, 93.28, 1, 1.1e-2, 1.6e-3),
    ("Sub-bituminous", 4, 17.25, 97.17, 1, 1.1e-2, 1.6e-3),
    ("Lignite", 5, 14.21, 97.72, 1, 1.1e-2, 1.6e-3),
    ("Coal Coke", 6, 24.80, 113.67, 1, 1.1e-2, 1.6e-3),
    ("Natural Gas", 12, 1.026e-3, 53.06, 2, 1.0e-3, 1.0e-4),
    ("Distillate Fuel Oil No. 1", 14, 0.139, 73.25, 3, 3.0e-3, 6.0e-4),
    ("Distillate Fuel Oil No. 2", 15, 0.138, 73.96, 3, 3.0e-3, 6.0e-4),
    ("Propane", 22, 0.091, 62.87, 3, 3.0e-3, 6.0e-4),
    ("Motor Gasoline", 40, 0.125, 70.22, 3, 3.0e-3, 6.0e-4),
    ("Petroleum Coke (Solid)", 46, 30.00, 102.41, 3, 3.0e-3, 6.0e-4),
    ("Propane Gas", 48, 2.516e-3, 61.46, 3, 3.0e-3, 6.0e-4),
    ("Municipal Solid Waste", 50, 9.95, 90.7, 5, 3.2e-2, 4.2e-3),
    ("Blast Furnace Gas", 54, 0.092e-3, 274.32, 6, 2.2e-5, 1.0e-4),
    ("Coke Oven Gas", 55, 0.599e-3, 46.85, 7, 4.8e-4, 1.0e-4),
    ("Agricultural Byproducts", 59, 8.25, 118.17, 8, 3.2e-2, 4.2e-3),
    ("Wood and Wood Residuals", 58, 17.48, 93.80, 9, 7.2e-3, 3.6e-3),
    ("Landfill Gas", 63, 0.485e-3, 52.07, 10, 3.2e-3, 6.3e-4),
    ("Biodiesel (100%)", 67, 0.128, 73.84, 11, 1.1e-3, 1.1e-4),
    ("Vegetable Oil", 69, 0.12, 81.55, 11, 1.1e-3, 1.1e-4),
]
# The name Subpart C prints for the fuels whose spelling differs from the Hub's.
C_PRINTED_NAME = {"Sub-bituminous": "Subbituminous", "Petroleum Coke (Solid)": "Petroleum Coke",
                  "Natural Gas": "(Weighted U.S. Average)", "Biodiesel (100%)": "Biodiesel (100%)"}


@pytest.fixture(scope="module")
def hub_2025():
    return emission_factor_source("epa_ghg_hub_2025")


@pytest.fixture(scope="module")
def hub_2024():
    return emission_factor_source("epa_ghg_hub_2024")


@pytest.fixture(scope="module")
def subpart_c():
    return emission_factor_source("epa_40cfr98_subpart_c")


def _hub_sheet(path: Path):
    return openpyxl.load_workbook(path, data_only=True, read_only=True)["Emission Factors Hub"]


def _cells_by_row(path: Path, wanted: set[int]) -> dict[int, list]:
    out = {}
    for number, raw in enumerate(_hub_sheet(path).iter_rows(values_only=True), start=1):
        if number in wanted:
            out[number] = [c for c in raw if c is not None]
    return out


# --- sources by id ------------------------------------------------------------------------
def test_five_sources_are_loadable_by_id() -> None:
    assert emission_factor_source_ids() == ["epa_ghg_hub_2025", "green_e_residual_mix_2025", "egrid_2023", "epa_ghg_hub_2024", "epa_40cfr98_subpart_c"]
    assert DEFAULT_SOURCE_ID == "epa_ghg_hub_2025"
    # PRO-7 A1: Hub 2024 and Subpart C are retired: they load by id but the list does not offer them.
    listed = {s["id"]: s for s in emission_factor_sources()}
    assert not any("default" in s for s in emission_factor_sources())  # no source is a default
    assert "epa_ghg_hub_2024" not in listed and "epa_40cfr98_subpart_c" not in listed
    assert listed["epa_ghg_hub_2025"]["dataset"] == "2025 GHG Emission Factors Hub"
    assert listed["epa_ghg_hub_2025"]["stationary_fuel_count"] == 63
    assert emission_factor_source("epa_ghg_hub_2024").dataset == "EPA GHG Emission Factors Hub 2024"
    assert emission_factor_source("epa_40cfr98_subpart_c").dataset.startswith("EPA 40 CFR Part 98 Subpart C")
    assert len(emission_factor_source("epa_ghg_hub_2024").stationary_fuel_types()) == 63
    assert len(emission_factor_source("epa_40cfr98_subpart_c").stationary_fuel_types()) == 58
    for source_id, path in (("epa_ghg_hub_2025", HUB_2025_XLSX), ("epa_ghg_hub_2024", HUB_2024_XLSX),
                            ("epa_40cfr98_subpart_c", SUBPART_C_XML)):
        assert emission_factor_source(source_id).data["source_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_unknown_source_id_is_a_named_error() -> None:
    with pytest.raises(EmissionFactorNotFoundError, match="nope"):
        emission_factor_source("nope")


def test_default_stays_hub_2025_and_its_data_is_unchanged() -> None:
    default = default_emission_factor_reference()
    assert default.dataset == "2025 GHG Emission Factors Hub"
    assert default.data == emission_factor_source("epa_ghg_hub_2025").data
    # The committed 2025 JSON is byte-for-byte what it was before BE-11f, and a fresh build from the
    # unchanged workbook reproduces it exactly.
    assert hashlib.sha256(Path(DEFAULT_PATH).read_bytes()).hexdigest() == HUB_2025_JSON_SHA256
    fresh = json.dumps(build(HUB_2025_XLSX), indent=2) + "\n"
    assert fresh.encode("utf-8") == Path(DEFAULT_PATH).read_bytes()
    # Existing lookups give the same figures and citations.
    ng = default.stationary_fuel("Natural Gas")
    assert ng["per_energy"] == {"co2_kg_per_mmbtu": 53.06, "ch4_g_per_mmbtu": 1, "n2o_g_per_mmbtu": 0.1}
    assert default.cite(ng) == "2025 GHG Emission Factors Hub, Table 1, row 38"


def test_committed_jsons_match_a_fresh_build() -> None:
    assert json.loads((EF_DIR / "epa_ghg_emission_factors_hub_2024.json").read_text(encoding="utf-8")) == \
        build(HUB_2024_XLSX, "2024")
    assert json.loads((EF_DIR / "epa_40cfr98_subpart_c.json").read_text(encoding="utf-8")) == \
        build_subpart_c_reference.build(SUBPART_C_XML)
    subpart_c = build_subpart_c_reference.build(SUBPART_C_XML)
    assert json.loads((EF_DIR / "fuel_key_map.json").read_text(encoding="utf-8")) == \
        build_subpart_c_reference.build_key_map(subpart_c)
    assert (EF_DIR / "hub_2024_vs_2025_diff.md").read_text(encoding="utf-8") == build_hub_diff_report.render()


# --- Hub 2024 and 2025: official values, read straight from the workbooks ------------------------
@pytest.mark.parametrize(("source_id", "path", "rows"), [
    ("epa_ghg_hub_2024", HUB_2024_XLSX, HUB_2024_ROWS),
    ("epa_ghg_hub_2025", HUB_2025_XLSX, HUB_2025_ROWS),
])
def test_hub_stationary_factors_match_the_workbook(source_id, path, rows) -> None:
    ref = emission_factor_source(source_id)
    cells = _cells_by_row(path, set(rows.values()))
    for name, hhv, co2, ch4, n2o in [(n, h, c, m, o) for n, _, h, c, m, o in HUB_VALUES]:
        row_no = rows[name]
        raw = cells[row_no]
        # the workbook cell itself ...
        assert raw[0] == name
        assert raw[1] == pytest.approx(hhv, rel=1e-12) and raw[2] == pytest.approx(co2, rel=1e-12)
        assert raw[3] == pytest.approx(ch4, rel=1e-9) and raw[4] == pytest.approx(n2o, rel=1e-12)
        # ... and what the loader serves, with its citation
        row = ref.stationary_fuel(name)
        assert row["heat_content_hhv"]["value"] == pytest.approx(hhv, rel=1e-12)
        assert row["per_energy"]["co2_kg_per_mmbtu"] == co2
        assert row["per_energy"]["ch4_g_per_mmbtu"] == pytest.approx(ch4, rel=1e-9)
        assert row["per_energy"]["n2o_g_per_mmbtu"] == n2o
        assert ref.cite(row) == f"{ref.dataset}, Table 1, row {row_no}"


@pytest.mark.parametrize(("source_id", "path", "offset"), [
    ("epa_ghg_hub_2024", HUB_2024_XLSX, 0), ("epa_ghg_hub_2025", HUB_2025_XLSX, -2)])
def test_hub_kraft_pulping_liquor_has_energy_factors_only(source_id, path, offset) -> None:
    ref = emission_factor_source(source_id)
    cells = _cells_by_row(path, {r + offset for r in HUB_KRAFT_ROW_2024.values()})
    for name, co2, ch4, n2o in HUB_KRAFT:
        row_no = HUB_KRAFT_ROW_2024[name] + offset
        assert cells[row_no] == [name, co2, ch4, n2o]
        row = ref.stationary_fuel(name)
        assert (row["per_energy"]["co2_kg_per_mmbtu"], row["per_energy"]["ch4_g_per_mmbtu"],
                row["per_energy"]["n2o_g_per_mmbtu"]) == (co2, ch4, n2o)
        assert row["heat_content_hhv"] is None and row["per_unit"] is None
        assert row["source"]["row"] == row_no


def test_hub_per_unit_factors_match_the_workbook() -> None:
    # Per physical unit (Table 1, right-hand columns): Bituminous coal and Distillate Fuel Oil No. 2.
    for source_id, bit_row, dfo_row, path in (("epa_ghg_hub_2024", 20, 57, HUB_2024_XLSX),
                                              ("epa_ghg_hub_2025", 18, 55, HUB_2025_XLSX)):
        ref = emission_factor_source(source_id)
        cells = _cells_by_row(path, {bit_row, dfo_row})
        assert cells[bit_row][5:] == [2325, 274, 40] and cells[dfo_row][5:] == [10.21, 0.41, 0.08]
        bit, dfo = ref.stationary_fuel("Bituminous"), ref.stationary_fuel("Distillate Fuel Oil No. 2")
        assert bit["per_unit"] == {"unit": "short ton", "co2_kg_per_unit": 2325, "ch4_g_per_unit": 274,
                                   "n2o_g_per_unit": 40}
        assert dfo["per_unit"] == {"unit": "gallon", "co2_kg_per_unit": 10.21, "ch4_g_per_unit": 0.41,
                                   "n2o_g_per_unit": 0.08}


def test_hub_2024_has_the_other_tables_with_their_own_vintage(hub_2024, hub_2025) -> None:
    assert hub_2024.data["units"]["electricity"].endswith("(eGRID2022 subregion output rates)")
    assert hub_2025.data["units"]["electricity"].endswith("(eGRID2023 subregion output rates)")
    assert len(hub_2024.egrid_subregions()) == 28
    assert hub_2024.gwp("CH4", source="stationary_combustion").value == 28 and hub_2024.gwp("N2O").value == 265
    assert hub_2024.gwp_set == "IPCC AR5 100-year"


# --- Subpart C: official values, read straight from the XML text ---------------------------------
def _raw_table_rows(table_label: str) -> list[str]:
    """The text of each <TR> of a table in the raw XML: footnote marks and tags dropped, entities decoded."""

    xml = SUBPART_C_XML.read_text(encoding="utf-8")
    start = xml.index(f'N="{table_label} to Subpart C')
    body = xml[xml.index("<TBODY>", start): xml.index("</TBODY>", start)]
    rows = []
    for tr in re.findall(r"<TR>(.*?)</TR>", body, re.S):
        tr = re.sub(r"\s*<sup>\d</sup>", "", tr)  # footnote marks (exponents are two digits or carry a minus)
        rows.append(" ".join(html.unescape(re.sub(r"<[^>]+>", "", tr)).split()))
    return rows


_NUMBER = re.compile(r"(\d+\.?\d*)(?: \u00d7 10\u2212(\d+))?")


def _raw_numbers(text: str) -> list[float]:
    """Every number at the end of a row text, '1.1 \u00d7 10\u221202' read as 0.011."""

    return [float(m.group(1)) * (10 ** -int(m.group(2)) if m.group(2) else 1) for m in _NUMBER.finditer(text)]


def test_subpart_c_factors_match_the_xml(subpart_c) -> None:
    c1, c2 = _raw_table_rows("Table C-1"), _raw_table_rows("Table C-2")
    for name, c1_row, hhv, co2, c2_row, ch4_kg, n2o_kg in C_VALUES:
        printed = C_PRINTED_NAME.get(name, name)
        # the raw XML row: Table C-1 "<name> <HHV> <CO2>", Table C-2 "<category> <CH4> <N2O>"
        row_text = c1[c1_row - 1]
        assert printed in row_text.replace(" (dry basis)", ""), (name, row_text)
        raw_hhv, raw_co2 = _raw_numbers(row_text)[-2:]
        assert raw_hhv == pytest.approx(hhv, rel=1e-9) and raw_co2 == co2, (name, row_text)
        raw_ch4, raw_n2o = _raw_numbers(c2[c2_row - 1])[-2:]
        assert raw_ch4 == pytest.approx(ch4_kg, rel=1e-9) and raw_n2o == pytest.approx(n2o_kg, rel=1e-9), name
        # what the loader serves: CO2 and HHV as published, CH4 and N2O converted from kg to g per mmBtu
        row = subpart_c.stationary_fuel(name)
        assert row["heat_content_hhv"]["value"] == pytest.approx(hhv, rel=1e-12)
        assert row["per_energy"]["co2_kg_per_mmbtu"] == co2
        assert row["per_energy"]["ch4_g_per_mmbtu"] == pytest.approx(ch4_kg * 1000, rel=1e-12)
        assert row["per_energy"]["n2o_g_per_mmbtu"] == pytest.approx(n2o_kg * 1000, rel=1e-12)
        assert row["published"]["ch4_kg_per_mmbtu"] == pytest.approx(ch4_kg, rel=1e-12)
        assert subpart_c.cite(row) == f"{subpart_c.dataset}, Table C-1, row {c1_row}"
        assert subpart_c.cite_ch4_n2o(row) == f"{subpart_c.dataset}, Table C-2, row {c2_row}"


def test_subpart_c_natural_gas_and_the_other_named_checks(subpart_c) -> None:
    ng = subpart_c.stationary_fuel("Natural Gas")
    assert ng["per_energy"] == {"co2_kg_per_mmbtu": 53.06, "ch4_g_per_mmbtu": 1.0, "n2o_g_per_mmbtu": 0.1}
    assert ng["heat_content_hhv"] == {"value": 0.001026, "unit": "mmBtu per scf"}
    coal = subpart_c.stationary_fuel("Bituminous")  # Table C-2 "Coal and Coke": 1.1e-02 and 1.6e-03 kg
    assert (coal["per_energy"]["ch4_g_per_mmbtu"], coal["per_energy"]["n2o_g_per_mmbtu"]) == (11.0, 1.6)
    dfo2 = subpart_c.stationary_fuel("Distillate Fuel Oil No. 2")
    assert dfo2["per_energy"]["co2_kg_per_mmbtu"] == 73.96 and dfo2["heat_content_hhv"]["unit"] == "mmBtu per gallon"
    wood = subpart_c.stationary_fuel("Wood and Wood Residuals")  # biomass, its own Table C-2 row
    assert (wood["per_energy"]["ch4_g_per_mmbtu"], wood["per_energy"]["n2o_g_per_mmbtu"]) == (7.2, 3.6)
    assert subpart_c.stationary_fuel("Propane")["per_energy"]["co2_kg_per_mmbtu"] == 62.87
    # 2.2e-05 kg is exactly 0.022 g (no floating point residue from the unit conversion)
    assert subpart_c.stationary_fuel("Blast Furnace Gas")["per_energy"]["ch4_g_per_mmbtu"] == 0.022


def test_subpart_c_never_invents_a_factor(subpart_c, hub_2025) -> None:
    subpart_names = set(subpart_c.stationary_fuel_types())
    # No Subpart C factor for the Kraft pulping liquors (the Hub cites Table AA-1 for them) ...
    for name in ("North American Softwood", "North American Hardwood", "Bagasse", "Bamboo", "Straw"):
        with pytest.raises(EmissionFactorNotFoundError):
            subpart_c.stationary_fuel(name)
    assert subpart_names <= set(hub_2025.stationary_fuel_types())
    assert subpart_c.data["subpart_c_only_fuels"] == []
    # ... and no per-unit factor is made up: Subpart C publishes none.
    assert all(r["per_unit"] is None for r in subpart_c.data["stationary_combustion"])


def test_subpart_c_ethanol_is_listed_twice_and_keeps_both_listings(subpart_c) -> None:
    ethanol = subpart_c.stationary_fuel("Ethanol (100%)")
    assert ethanol["source"] == {"table": "Table C-1", "row": 66}  # biomass fuels - liquid
    assert ethanol["per_energy"] == {"co2_kg_per_mmbtu": 68.44, "ch4_g_per_mmbtu": 1.1, "n2o_g_per_mmbtu": 0.11}
    (other,) = ethanol["also_listed"]
    assert other["source"] == {"table": "Table C-1", "row": 25}  # petroleum products - liquid
    assert "CH4 3.0 g" in other["note"]
    assert _raw_table_rows("Table C-1")[24].startswith("Ethanol 0.084 68.44")


def test_subpart_c_petroleum_coke_follows_its_c1_section_and_says_so(subpart_c, hub_2025) -> None:
    coke = subpart_c.stationary_fuel("Petroleum Coke (Solid)")
    assert (coke["per_energy"]["ch4_g_per_mmbtu"], coke["per_energy"]["n2o_g_per_mmbtu"]) == (3.0, 0.6)
    assert "Other Fuels - Solid" in coke["c2_note"]
    hub = hub_2025.stationary_fuel("Petroleum Coke (Solid)")["per_energy"]
    assert (hub["ch4_g_per_mmbtu"], hub["n2o_g_per_mmbtu"]) == (32, 4.2)


# --- every source ---------------------------------------------------------------------------------
@pytest.mark.parametrize("source_id", ["epa_ghg_hub_2025", "epa_ghg_hub_2024", "epa_40cfr98_subpart_c"])
def test_every_stationary_factor_is_positive_finite_and_in_consistent_units(source_id) -> None:
    ref = emission_factor_source(source_id)
    for row in ref.data["stationary_combustion"]:
        label = f"{source_id} {row['fuel_type']}"
        energy = row["per_energy"]
        assert set(energy) == {"co2_kg_per_mmbtu", "ch4_g_per_mmbtu", "n2o_g_per_mmbtu"}, label
        values = list(energy.values())
        hhv = row["heat_content_hhv"]
        if hhv is not None:
            assert re.fullmatch(r"mmBtu per (short ton|scf|gallon)", hhv["unit"]), label
            values.append(hhv["value"])
        if row["per_unit"] is not None:
            assert row["per_unit"]["unit"] == hhv["unit"].removeprefix("mmBtu per "), label
            values += [v for k, v in row["per_unit"].items() if k != "unit"]
        for value in values:
            assert isinstance(value, (int, float)) and math.isfinite(value) and value > 0, (label, value)
        assert row["source"]["table"] in ("Table 1", "Table C-1") and isinstance(row["source"]["row"], int), label
        assert 40 < energy["co2_kg_per_mmbtu"] < 300, label  # kg CO2 per mmBtu, plausible range
        assert energy["ch4_g_per_mmbtu"] < 100 and energy["n2o_g_per_mmbtu"] < 10, label  # grams, not kilograms


def test_the_same_fuel_has_the_same_hhv_unit_and_co2_in_every_source(hub_2025, hub_2024, subpart_c) -> None:
    for row in subpart_c.data["stationary_combustion"]:
        name = row["fuel_type"]
        for hub in (hub_2025, hub_2024):
            hub_row = hub.stationary_fuel(name)
            assert hub_row["heat_content_hhv"]["unit"] == row["heat_content_hhv"]["unit"], name
            assert hub_row["heat_content_hhv"]["value"] == pytest.approx(row["heat_content_hhv"]["value"]), name
            assert hub_row["per_energy"]["co2_kg_per_mmbtu"] == row["per_energy"]["co2_kg_per_mmbtu"], name
            if name != "Petroleum Coke (Solid)":  # the one documented CH4/N2O difference
                for gas in ("ch4_g_per_mmbtu", "n2o_g_per_mmbtu"):
                    assert hub_row["per_energy"][gas] == pytest.approx(row["per_energy"][gas]), (name, gas)


def test_natural_gas_co2_is_53_06_in_all_three_sources(hub_2025, hub_2024, subpart_c) -> None:
    for ref in (hub_2025, hub_2024, subpart_c):
        assert ref.stationary_fuel_by_key("natural_gas")["per_energy"]["co2_kg_per_mmbtu"] == 53.06


def test_hub_2024_and_2025_stationary_factors_are_identical(hub_2025, hub_2024) -> None:
    changed = [name for name in hub_2025.stationary_fuel_types()
               if hub_2025.stationary_fuel(name)["per_energy"] != hub_2024.stationary_fuel(name)["per_energy"]
               or hub_2025.stationary_fuel(name)["per_unit"] != hub_2024.stationary_fuel(name)["per_unit"]
               or hub_2025.stationary_fuel(name)["heat_content_hhv"] != hub_2024.stationary_fuel(name)["heat_content_hhv"]]
    assert changed == []
    assert "Table 1 | stationary_combustion | 63 | 63 | 0 | 0 | 0" in build_hub_diff_report.render()


# --- fuel key map ---------------------------------------------------------------------------------
def test_fuel_key_map_lists_every_fuel_of_every_source(hub_2025, hub_2024, subpart_c) -> None:
    key_map = fuel_key_map()
    assert key_map["source_ids"] == ["epa_ghg_hub_2025", "epa_ghg_hub_2024", "epa_40cfr98_subpart_c"]
    assert key_map["fuel_counts"] == {"epa_ghg_hub_2025": 63, "epa_ghg_hub_2024": 63, "epa_40cfr98_subpart_c": 58}
    assert key_map["unmapped"] == []
    keys = [f["fuel_key"] for f in key_map["fuels"]]
    assert len(keys) == len(set(keys)) == 63
    for source_id, ref in (("epa_ghg_hub_2025", hub_2025), ("epa_ghg_hub_2024", hub_2024),
                           ("epa_40cfr98_subpart_c", subpart_c)):
        listed = {e["fuel_key"] for e in key_map["by_source"][source_id]}
        assert listed == set(ref.stationary_fuel_keys())
        for key in listed:
            assert key in keys
            assert key_map["fuels"][keys.index(key)]["sources"][source_id]["table"] in ("Table 1", "Table C-1")
        # a key means one fuel: the key finds the row whose name slugs to it
        for row in ref.data["stationary_combustion"]:
            assert ref.stationary_fuel_by_key(fuel_key(row["fuel_type"])) is row


def test_fuels_in_only_some_sources_are_recorded_not_invented(hub_2025, hub_2024, subpart_c) -> None:
    only = fuel_key_map()["only_in_some_sources"]
    assert set(only) == {"north_american_softwood", "north_american_hardwood", "bagasse", "bamboo", "straw"}
    assert all(v == ["epa_ghg_hub_2024", "epa_ghg_hub_2025"] for v in only.values())
    for key in only:
        assert not subpart_c.has_stationary_fuel_key(key)
        with pytest.raises(EmissionFactorNotFoundError):
            subpart_c.stationary_fuel_by_key(key)
    assert fuel_key("Distillate Fuel Oil No. 2") == "distillate_fuel_oil_no_2"
    assert fuel_key("Naphtha (<401 deg F)") == "naphtha_401_deg_f"
    # the names Subpart C spells differently map to the Hub's key
    entries = {e["name"]: e["fuel_key"] for e in fuel_key_map()["by_source"]["epa_40cfr98_subpart_c"]}
    assert entries["Subbituminous"] == "sub_bituminous" and entries["Petroleum Coke"] == "petroleum_coke_solid"
    assert entries["Natural gas (Weighted U.S. Average)"] == "natural_gas"
    assert entries["Wood and Wood Residuals (dry basis)"] == "wood_and_wood_residuals"


# --- review fixes ---------------------------------------------------------------------------------
def test_subpart_c_categories_are_the_hubs_exact_category_strings(subpart_c, hub_2025) -> None:
    hub_categories = {r["category"] for r in hub_2025.data["stationary_combustion"]}
    for row in subpart_c.data["stationary_combustion"]:
        assert row["category"] in hub_categories, row["fuel_type"]
        # and it is the category the Hub gives the same fuel, so a category filter picks the same fuels
        assert row["category"] == hub_2025.stationary_fuel(row["fuel_type"])["category"]
        assert row["c1_section"]  # Subpart C's own heading is kept
    coal = [r["fuel_type"] for r in subpart_c.data["stationary_combustion"] if r["category"] == "Coal and Coke"]
    assert len(coal) == 9
    assert subpart_c.stationary_fuel("Wood and Wood Residuals")["category"].startswith("Biomass Fuels - Solid")


def _ef_citations(result) -> dict[str, str]:
    """gas -> the citation on the EF input of that gas's step."""

    out = {}
    for step in result.lines[0].steps:
        ef = step.inputs.get("EF") or step.inputs.get("EF1")
        if ef is not None:
            out[step.label.split(" ")[0]] = ef["source"]
    return out


def test_subpart_c_ch4_and_n2o_cite_table_c2_and_hub_citations_are_unchanged(subpart_c, hub_2025) -> None:
    from backend.app.services.emissions_calculator import Measure, StationaryFuel, stationary_combustion

    fuel = StationaryFuel("Natural Gas", Measure(450_000, "therm"))
    # Subpart C holds no GWP table; borrow Hub 2025's only so the calculator can total CO2e.
    from backend.app.reference.emission_factor_loader import EmissionFactorReference
    subpart_c = EmissionFactorReference({**subpart_c.data, "gwp_set": hub_2025.gwp_set, "gwp": hub_2025.data["gwp"],
                                         "gwp_refrigerant_blends": hub_2025.data["gwp_refrigerant_blends"]})
    # Subpart C: CO2 from Table C-1 (row 12), CH4 and N2O from Table C-2 (row 2)
    assert _ef_citations(stationary_combustion([fuel], ref=subpart_c)) == {
        "CO2": f"{subpart_c.dataset}, Table C-1, row 12",
        "CH4": f"{subpart_c.dataset}, Table C-2, row 2",
        "N2O": f"{subpart_c.dataset}, Table C-2, row 2",
    }
    # Hub 2025: every gas still cites Table 1, as before
    assert _ef_citations(stationary_combustion([fuel], ref=hub_2025)) == {
        gas: "2025 GHG Emission Factors Hub, Table 1, row 38" for gas in ("CO2", "CH4", "N2O")}
    # same numbers from both sources for natural gas
    a = stationary_combustion([fuel], ref=subpart_c).lines[0].mass_t
    b = stationary_combustion([fuel], ref=hub_2025).lines[0].mass_t
    assert a == pytest.approx(b)


def test_subpart_c_keeps_the_table_c1_footnotes_as_notes(subpart_c) -> None:
    wood = subpart_c.stationary_fuel("Wood and Wood Residuals")
    assert any(n["table"] == "Table C-1" and n["footnote"] == 5 and "wet basis HHV" in n["text"] for n in wood["notes"])
    assert wood["source_fuel_name"] == "Wood and Wood Residuals (dry basis)"
    msw = subpart_c.stationary_fuel("Municipal Solid Waste")
    assert any(n["footnote"] == 3 and "allowed only for" in n["text"] for n in msw["notes"])
    assert any(n["footnote"] == 4 for n in subpart_c.stationary_fuel("Fuel Gas")["notes"])
    assert any(n["footnote"] == 1 and "subpart W" in n["text"] for n in subpart_c.stationary_fuel("Natural Gas")["notes"])
    assert subpart_c.stationary_fuel("Anthracite")["notes"][0]["text"].startswith("Note: Those employing this table")
    assert subpart_c.stationary_fuel("Kerosene")["notes"] == []


def test_hub_blast_furnace_gas_ch4_carries_a_float_artefact_so_match_with_a_tolerance(hub_2025, subpart_c) -> None:
    # Hub 2025 and 2024 store 0.022000000000000002 g CH4/mmBtu (2.2e-05 kg x 1000 in the workbook).
    # Value-matching (BE-11l) must compare with a tolerance, not equality.
    hub = hub_2025.stationary_fuel("Blast Furnace Gas")["per_energy"]["ch4_g_per_mmbtu"]
    assert hub != 0.022 and hub == pytest.approx(0.022, rel=1e-12)
    assert subpart_c.stationary_fuel("Blast Furnace Gas")["per_energy"]["ch4_g_per_mmbtu"] == 0.022
