"""L7 (R-6): the AR4 GWPs come from reference-data/, with a citation, and the values did not move."""

from __future__ import annotations

import json

import pytest

from backend.app.reference import emission_factor_loader as loader
from backend.app.reference.emission_factor_loader import (
    GWP_SETS,
    EmissionFactorNotFoundError,
    default_emission_factor_reference,
)
from backend.app.services import methodology_review

# What the code held inline before R-6 (emission_factor_loader.AR4_GWPS, AR4_SOURCE).
OLD_AR4_GWPS = {"co2": 1.0, "ch4": 25.0, "n2o": 298.0}
OLD_AR4_SOURCE = "IPCC AR4 WG1 Table 2.14 (100-year)"


@pytest.mark.parametrize("gas", sorted(OLD_AR4_GWPS))
def test_each_ar4_gwp_equals_the_old_constant(gas: str) -> None:
    factor = default_emission_factor_reference().gwp(gas, "AR4")
    assert factor.value == OLD_AR4_GWPS[gas]
    assert factor.unit == "kg CO2e per kg" and factor.source == OLD_AR4_SOURCE
    assert default_emission_factor_reference().gwp(gas.upper(), "AR4").value == OLD_AR4_GWPS[gas]


def test_ar4_data_file_holds_only_those_gases_with_a_citation() -> None:
    data = json.loads(loader.AR4_PATH.read_text(encoding="utf-8"))
    assert data["gwp_set"] == "AR4" and data["horizon"] == "100-year"
    assert {v["formula"].lower(): float(v["gwp"]) for v in data["values"]} == OLD_AR4_GWPS
    assert "Fourth Assessment Report" in data["citation"] and "Table 2.14" in data["citation"]
    assert loader.AR4_PATH.parent.name == "emission-factors" and loader.AR4_PATH.parent.parent.name == "reference-data"


def test_a_gas_ar4_does_not_cover_is_still_refused() -> None:
    with pytest.raises(EmissionFactorNotFoundError):
        default_emission_factor_reference().gwp("SF6", "AR4")


def test_there_is_one_list_of_gwp_sets() -> None:
    assert GWP_SETS == ("AR4", "AR5", "AR6")
    assert methodology_review.GWP_SETS is GWP_SETS
