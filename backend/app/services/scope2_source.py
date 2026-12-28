"""R-4: the factor lookups of one emission factor source (``SourceView``) and what a source has no table for.

A source that has no such table (40 CFR 98 Subpart C holds Tables C-1 and C-2 only) is never replaced by another one:
the lookup raises, and the recalculation reports it for the reviewer (``lacks``, ``missing_message``)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from backend.app.reference.emission_factor_loader import (
    DEFAULT_SOURCE_ID, EmissionFactorNotFoundError, EmissionFactorReference, Factor, emission_factor_source,
    is_available, source_supplies,
)
from backend.app.services import ef_source

ELECTRICITY, THERMAL = "electricity", "steam_heat"  # the two tables of a source Scope 2 reads
WHAT = {ELECTRICITY: "electricity (eGRID subregion) factors", THERMAL: "steam and heat factors"}


def residual_sources(source_ids: Iterable[str]) -> list[str]:
    """Those of ``source_ids`` that are a residual mix (market-based electricity reads them and nothing else)."""

    return [s for s in source_ids if source_supplies(s, "electricity_residual")]


def residual_factors(source_ids: Iterable[str], region: str) -> dict[str, Factor]:
    """The residual mix factors of ``region`` among ``source_ids``: the gases given, empty when there are none."""

    for source_id in residual_sources(source_ids):
        if not is_available(source_id):
            continue
        try:
            return emission_factor_source(source_id).electricity_residual(region)
        except EmissionFactorNotFoundError:
            continue
    return {}


def lacks(source_id: str, table: str) -> bool:
    """True when ``source_id`` holds no ``table`` ("electricity" or "steam_heat") at all."""

    return not emission_factor_source(source_id).data.get(table)


def sources_with(table: str) -> list[str]:
    return [s for s in ef_source.OFFERED_IDS if not lacks(s, table)]  # offered sources only (not retired)


def no_region_message(source_id: str, region: str) -> str | None:
    """Why ``source_id`` has no factor for ``region``, or None when it has one (or no source is chosen)."""

    if not source_id:
        return None
    try:
        emission_factor_source(source_id).electricity(region)
    except EmissionFactorNotFoundError as exc:
        return str(exc)
    return None


def regions_of(source_id: str) -> list[str]:
    return [r["egrid_subregion"] for r in emission_factor_source(source_id).egrid_subregions()]


def missing_message(source_id: str, table: str) -> str:
    name = ef_source.label_of(source_id)
    options = " or ".join(ef_source.label_of(s) for s in sources_with(table))
    return (f"{name} has no {WHAT[table]}, so purchased {'electricity' if table == ELECTRICITY else 'steam and heat'} "
            f"is not calculated on it and not on another source in its place. Choose {options} for Scope 2 under "
            f"Factors on the Methodology review.")


class SourceView(EmissionFactorReference):
    """The base reference (fuel names, units, GWPs) with every factor lookup read from ``source_id``:
    mobile combustion, eGRID electricity, steam and heat. ``NO_SOURCE`` reads factors that are all unknown."""

    def __init__(self, base: EmissionFactorReference, source_id: str) -> None:
        super().__init__(base.data)
        self.source_id = source_id
        self._factors = emission_factor_source(source_id)

    def cite(self, row: dict[str, Any]) -> str:
        return self._factors.cite(row)

    def stationary_fuel(self, fuel_type: str) -> dict[str, Any]:
        return self._factors.stationary_fuel(fuel_type)

    def mobile_co2(self, fuel_type: str) -> dict[str, Any]:
        return self._factors.mobile_co2(fuel_type)

    def on_road(self, vehicle_type: str, fuel_type: str, model_year: int | None) -> dict[str, Any]:
        return self._factors.on_road(vehicle_type, fuel_type, model_year)

    def non_road(self, vehicle_type: str, fuel_type: str) -> dict[str, Any]:
        return self._factors.non_road(vehicle_type, fuel_type)

    def electricity(self, subregion: str) -> dict[str, Factor]:
        if lacks(self.source_id, ELECTRICITY):
            raise EmissionFactorNotFoundError(missing_message(self.source_id, ELECTRICITY))
        return self._factors.electricity(subregion)

    def steam_heat(self) -> dict[str, Factor]:
        if lacks(self.source_id, THERMAL):
            raise EmissionFactorNotFoundError(missing_message(self.source_id, THERMAL))
        return self._factors.steam_heat()


def view(base: EmissionFactorReference, source_id: str) -> EmissionFactorReference:
    """``base`` itself for the base file's own source, else the view of ``source_id``."""

    return base if source_id == DEFAULT_SOURCE_ID else SourceView(base, source_id)
