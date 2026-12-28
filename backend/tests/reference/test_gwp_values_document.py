"""Every HFC, PFC, SF6 and NF3 GWP against the GWP Values document. The fixture is its pages 2 to 4 rows for those gases,
read off the PDF's tables by script, cells as printed."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.app.domain.refrigerants import read_refrigerant
from backend.app.reference.emission_factor_loader import (
    EmissionFactorNotFoundError,
    default_emission_factor_reference,
)

REF = default_emission_factor_reference()
ROWS = [line.split("\t") for line in (Path(__file__).parent / "fixtures" / "gwp_values_2024_08_pages_2_4.tsv")
        .read_text(encoding="utf-8").splitlines()[1:]]
HUB = {r["name"] for r in REF.data["gwp"]}


def _plain(cell: str) -> float | None:
    return float(cell.replace(",", "")) if re.fullmatch(r"[\d,]+(\.\d+)?", cell) else None


def test_the_document_rows_are_all_here() -> None:
    assert len(ROWS) == 41


@pytest.mark.parametrize("row", ROWS, ids=[r[1] for r in ROWS])
@pytest.mark.parametrize("gwp_set,column", [("AR4", 3), ("AR6", 5)])
def test_every_value_is_the_documents_and_a_blank_or_bound_still_asks(row: list[str], gwp_set: str,
                                                                      column: int) -> None:
    name, value = row[1], _plain(row[column])
    found = read_refrigerant(name)
    assert found is not None and found.name == name
    if value is None:
        with pytest.raises(EmissionFactorNotFoundError):
            REF.gwp(name, gwp_set)
    else:
        assert REF.gwp(name, gwp_set).value == value


@pytest.mark.parametrize("row", ROWS, ids=[r[1] for r in ROWS])
def test_ar5_is_the_hubs_and_the_documents_for_a_gas_the_hub_lacks(row: list[str]) -> None:
    name, value = row[1], _plain(row[4])
    hub = next((r for r in REF.data["gwp"] if r["name"] == name or r["formula"] == name), None)
    if hub is not None:
        assert REF.gwp(name, "AR5").value == hub["gwp_100yr"]
    elif value is None:
        with pytest.raises(EmissionFactorNotFoundError):
            REF.gwp(name, "AR5")
    else:
        assert REF.gwp(name, "AR5").value == value
