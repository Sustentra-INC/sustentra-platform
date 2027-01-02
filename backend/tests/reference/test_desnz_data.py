"""The UK Government (DESNZ) 2026 factors are on file as published, and no calculation uses them yet: they are CO2e on
AR5, not the mass of each gas, and what happens under an accepted AR4 or AR6 set is not decided."""

from __future__ import annotations

import json

import pytest

from backend.app.reference.emission_factor_loader import SOURCES_PATH, source_catalog
from backend.scripts.build_desnz_reference import OUT, SHEETS, SOURCE_SHA256, read_sheet

DATA = json.loads(OUT.read_text(encoding="utf-8"))
GASES = ("kg_co2e_of_co2", "kg_co2e_of_ch4", "kg_co2e_of_n2o")


def one(table: str, row: int, group: str | None = None) -> dict:
    found = [r for r in DATA["tables"][table] if r["source"]["row"] == row and r.get("column_group") == group]
    assert len(found) == 1
    assert found[0]["source"]["table"] == f"sheet {table}"
    return found[0]


def test_the_source_is_still_not_loaded() -> None:
    entry = source_catalog()["desnz_ghg_conversion_2026"]
    assert entry["available"] is False
    assert entry["data_file"] is None
    assert OUT.name not in SOURCES_PATH.read_text(encoding="utf-8")
    assert entry["files"][0]["sha256"] == SOURCE_SHA256 == DATA["source_sha256"]


@pytest.mark.parametrize(("table", "row", "group", "labels", "values"), [
    ("Fuels", 40, None, {"fuel": "Natural gas", "unit": "cubic metres"}, [2.02633, 2.02231, 0.00307, 0.00095]),
    ("Fuels", 42, None, {"fuel": "Natural gas", "unit": "kWh (Gross CV)"}, [0.18231, 0.18194, 0.00028, 9e-05]),
    ("Fuels", 72, None, {"fuel": "Diesel (average biofuel blend)", "unit": "litres"},
     [2.58354, 2.55035, 0.00029, 0.0329]),
    ("Passenger vehicles", 26, "Petrol", {"type": "Mini", "unit": "km"}, [0.13014, 0.12946, 0.00036, 0.00032]),
    ("UK electricity", 25, None, {"country": "Electricity: UK", "unit": "kWh", "year": "2026"},
     [0.13096, 0.12943, 0.00067, 0.00086]),
    ("Heat and steam", 22, None, {"type": "District heat and steam", "unit": "kWh"},
     [0.17529, 0.17355, 0.00122, 0.00052]),
    ("Transmission and distribution", 22, None, {"unit": "kWh"}, [0.01299, 0.01284, 7e-05, 9e-05]),
])
def test_values_and_rows_as_published(table: str, row: int, group: str | None, labels: dict, values: list) -> None:
    entry = one(table, row, group)
    assert {key: entry[key] for key in labels} == labels
    assert list(entry["factors"].values()) == values


def test_the_gases_add_up_to_the_total_so_nothing_was_converted() -> None:
    checked = 0
    for rows in DATA["tables"].values():
        for entry in rows:
            factors = entry["factors"]
            if "kg_co2e" in factors and all(factors.get(g) is not None for g in GASES):
                assert sum(factors[g] for g in GASES) == pytest.approx(factors["kg_co2e"], abs=2e-5)
                checked += 1
    assert checked > 400
    assert tuple(DATA["tables"]) == SHEETS
    assert DATA["gwp_set"] == "AR5"


def test_what_the_workbook_leaves_empty_has_no_entry_and_a_total_only_table_has_no_gases() -> None:
    # Refinery miscellaneous per litre (row 112) is empty in the workbook.
    assert not [r for r in DATA["tables"]["Fuels"] if r["source"]["row"] == 112]
    assert all(set(r["factors"]) == {"kg_co2e"} for r in DATA["tables"]["Bioenergy"])
    assert all(set(r["factors"]) == {"kg_co2e_of_co2"} for r in DATA["tables"]["Outside of scopes"])


def test_reader_finds_columns_by_header_and_never_writes_zero_for_an_empty_cell() -> None:
    header = ["Activity", "Fuel", "Unit", "kg CO2e", "kg CO2e of CH4 per unit"]
    rows = [header, ["Gas", "A", "litres", 2.0, None], [None, None, "kWh", None, None], [None, "B", "litres", 3.0, 0.5]]
    assert [(r["fuel"], r["factors"]) for r in read_sheet("X", rows)] == [
        ("A", {"kg_co2e": 2.0, "kg_co2e_of_ch4": None}), ("B", {"kg_co2e": 3.0, "kg_co2e_of_ch4": 0.5})]
    with pytest.raises(ValueError, match="not a number"):
        read_sheet("X", [*rows, [None, "C", "litres", "n/a", None]])
