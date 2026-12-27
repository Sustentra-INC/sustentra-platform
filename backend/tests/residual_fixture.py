"""A stand-in residual mix source for tests: none is loaded, so market-based electricity is empty without one.
Its figures are the test's own, never a published residual mix."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from backend.app.reference.emission_factor_loader import Factor, default_emission_factor_reference
from backend.app.services import emissions_calculator as calc


def grid_factors(region: str) -> dict[str, Factor]:
    """The region's location factors standing in as residual ones, so hand-worked figures stay readable."""

    return default_emission_factor_reference().electricity(region)


def use_residual(monkeypatch: pytest.MonkeyPatch,
                 factors: Callable[[str], dict[str, Factor]] = grid_factors) -> None:
    """Every facility of the market-based calculation gets ``factors(region)`` as its residual mix."""

    real = calc.electricity_market_based

    def with_residual(facilities: list[calc.FacilityElectricity], *args: Any, **kwargs: Any) -> calc.CategoryResult:
        return real([replace(f, residual=factors(f.egrid_subregion)) for f in facilities], *args, **kwargs)

    monkeypatch.setattr(calc, "electricity_market_based", with_residual)
