"""What the recalculation counted, record by record: the ledger the calculation lines re-add.

A leaf module (it imports no service): the recalculation fills a ``Ledger`` as it builds the
stationary, mobile and electricity categories, and ``recalculation_lines`` reads it. Keeping it
here means the lines are made from exactly what the categories used.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services import emissions_calculator as calc
from backend.app.services.reviewed_evidence import ReviewedRecord

# Base unit per dimension used to sum quantities of one fuel across bills.
BASE_UNIT = {
    fuel_units.ENERGY: "MMBtu",
    fuel_units.GAS_VOLUME: "scf",
    fuel_units.LIQUID_VOLUME: "gal",
    fuel_units.MASS: "short_ton",
}


@dataclass
class Contribution:
    """One reviewed record's part in a recalculated number, as the category counted it."""

    family: str  # "stationary" | "mobile" | "electricity" | "fugitive" | "steam"
    record: ReviewedRecord
    sub: tuple[str, ...]  # (fuel, base unit) for fuels; (facility,) for electricity and steam; (refrigerant,) for fugitive
    quantity: float  # the accepted quantity, signed (a credit or correction is negative)
    counted: float  # what the category counted of it, in ``unit``: the accepted quantity (never pro-rated or cut)
    unit: str
    share: float  # always 1.0: every record counts in full; kept so the row shape does not change
    start: Any
    end: Any
    flags: list[str]
    # fugitive: the record's simplified material balance terms (P_N, C_N, P_S, C_D, R_D), in ``unit``; steam: the
    # MMBtu the category counted of it ({"mmbtu": ...}), {} for steam by weight it could not count (no heat content)
    terms: dict[str, float] | None = None
    # BE-11k: facts about the record's dates for its Step 1 row (``period_facts``). A bill with no date still counts
    # when the user accepted it, and says so; a bill that crosses the reporting period, or lies outside it, is counted in full and says so.
    date_missing: bool = False
    # G1: False for a record shown on its line whose fuel and unit could not be calculated: in no total, so it nets
    # nothing, is not "counted in full", has no outside-period item and adds to no fuel total
    in_total: bool = True
    # a bill of a site left out that is in no figure at all: a credit, or one on a Setup vehicle group's line
    aside: bool = False
    crosses_period: bool = False
    outside_period: bool = False
    period_boundary: dict[str, Any] | None = None
    # PRO-97: the fuel's CH4 and N2O come from each record (``vehicle_data``): ``vehicles`` is what this one gives them
    # from (several for a document's accepted total, one per record in it), ``lacks_data`` that something is missing
    per_record: bool = False
    vehicles: tuple[calc.VehicleGroup, ...] = ()
    lacks_data: bool = False


@dataclass
class Ledger:
    contributions: list[Contribution] = field(default_factory=list)
    # (fuel, base unit) -> [(index into settings vehicle_groups, the group the category used)]
    mobile_groups: dict[tuple[str, str], list[tuple[int, calc.VehicleGroup]]] = field(default_factory=dict)
    regions: dict[str, str] = field(default_factory=dict)  # electricity facility -> eGRID subregion
    no_region_row: set[str] = field(default_factory=set)  # electricity facility whose region its source has no row for
    # BE-11k: calculation lines whose accepted records net to 0 or below (credits beyond the bills). Their records are
    # here (the Step 1 rows stay visible) but counted in no category, and the line shows no figure. ``steam_no_figure``
    # holds the facilities of steam lines in that state.
    no_figure: set[str] = field(default_factory=set)
    steam_no_figure: set[str] = field(default_factory=set)
    # PRO-97: electricity lines of several facilities where one of them has no grid region: no figure, never a part of one
    held_lines: set[str] = field(default_factory=set)
    boundary_only: set[str] = field(default_factory=set)  # PRO-97: 0% facilities with no grid region
    boundary_mwh: float = 0.0  # their consumption: in no figure, but certificates are spread over it too
    # refrigerant -> the GWP the fugitive category counted it with ({value, source}). A refrigerant with records but no
    # GWP (the category asked for one) is not here, and its lines count nothing.
    refrigerant_gwp: dict[str, dict[str, Any]] = field(default_factory=dict)
    # a GWP entered for a whole blend that cannot be used: (the value, the parts that rule it out)
    refrigerant_unused: dict[str, tuple[float, list[str]]] = field(default_factory=dict)
