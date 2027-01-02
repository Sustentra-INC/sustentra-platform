"""Engagement recalculation: reviewed evidence -> emissions -> reported vs recalculated.

Implements Structure Breakdown steps 3 and 4 of the GHG Required Data workbook for one
engagement:

1. Collect what the reviewer signed off on: the latest *accepted* or *edited* review
   decision for each extracted value. Unreviewed values never reach a number; they are
   listed under ``awaiting_review``.
2. Group the way the workbook asks: one total quantity per fuel type (Scope 1) and one
   total electricity quantity per facility (Scope 2), each record counted exactly as the user
   accepted it, whatever its dates (the company's values are never changed or cut; a bill that
   crosses the reporting period or lies outside it is only flagged). Refrigerant service records
   are grouped once per refrigerant (Simplified Material Balance).
3. Apply the engagement's recalculation inputs (settings["recalculation"]): GWP set, eGRID
   subregion per facility, EPA fuel for ambiguous fuel codes, renewable-energy
   certificates and the company's reported totals. Anything still missing is listed under
   ``needs_input`` with the choices that would resolve it; nothing is defaulted silently.
4. Run ``emissions_calculator`` and compare each reported data point with its
   recalculated value (difference and % against a 5% tolerance).
"""

from __future__ import annotations

import copy
import logging
import math
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import cast, Any

from backend.app.domain import fuel_units
from backend.app.domain.refrigerants import mass_unit, read_refrigerant
from backend.app.reference import egrid_zip
from backend.app.reference.emission_factor_loader import (
    DEFAULT_SOURCE_ID,
    GWP_SETS,
    EmissionFactorNotFoundError,
    EmissionFactorReference,
    Factor,
    default_emission_factor_reference,
    emission_factor_source,
    outside_scope,
)
from backend.app.services import calculation_lines as cl
from backend.app.services import line_fuel
from backend.app.services import emissions_calculator as calc
from backend.app.services import emissions_rollup as rollup
from backend.app.services import (
    category_lock, consolidation_basis, evidence_cache, line_plan, line_totals, partly_read, recalculation_lines, share_totals,
    vehicle_data,
)
from backend.app.services.document_reads import DocumentReads, gc_paused
from backend.app.services.halt_text import document_halt
from backend.app.services import document_total as dt
from backend.app.services import document_record, printed_values
from backend.app.services import reported_totals
from backend.app.services.calc_trace import company_method as method_source
from backend.app.services.calc_trace import electricity as electricity_trace
from backend.app.services.calc_trace import parts as calc_parts
from backend.app.services.calc_trace import stationary as stationary_trace
from backend.app.services.calc_trace import steam as steam_trace
from backend.app.services import ef_source, ef_sources_used, scope2_source
from backend.app.services import methodology_gate
from backend.app.services.company_column import company_side
from backend.app.services.methodology_gwp import GwpChoice, no_choice
from backend.app.services.recalculation_ledger import BASE_UNIT, Contribution, Ledger
from backend.app.services import data_quality_checks as quality
from backend.app.services import facility_choices, facility_list
from backend.app.services.data_quality_checks import EvidenceRecord, run_checks
from backend.app.services.calculation_lines import GROUP_ID, LINE_KEY, facility_anchor_id
from backend.app.services.reviewed_evidence import (  # noqa: F401 - re-exported: callers import them here
    reviews_for_latest_type,
    STATIONARY,
    MOBILE,
    ELECTRICITY,
    REFRIGERANT,
    THERMAL,
    REVIEWED,
    NOT_FOR_PLACEMENT,
    STATIONARY_AUTO,
    MOBILE_AUTO,
    ReviewedField,
    ReviewedRecord,
    group_reviewed_records,
    items_with_added,
    resolve_decisions,
    resolve_fuel_name,
    FACILITY_LINES_DISAGREE,
    NAME_FIELDS,
    EXCLUDED_SITE,
    place_on_facility,
    resolve_setup_facility,
    set_aside_reason,
    superseded_ids,
    to_date as _date,
    to_number as _number,
    with_address,
)
from backend.app.services.facility_identifiers import clean_account, validate_numbers
from backend.app.services.refrigerant_extractor import DISPOSAL, INSTALLATION, service_type_of
from backend.app.services.thermal_extractor import thermal_kind

log = logging.getLogger(__name__)

RECALCULATED_TYPES = (STATIONARY, MOBILE, ELECTRICITY, REFRIGERANT, THERMAL)
# A thermal bill's energy type -> its roll-up source (workbook rows 48, 49, 50).
PLACEMENT_SOURCES = ("stationary_combustion", "mobile_combustion", "purchased_electricity",
                     "fugitive_refrigerants", "purchased_steam", "purchased_heating")
# Why a record is on no line, and what to do about it (the Results open item for its category). In a hint,
# {it} / {them} / {its} follow the number of records.
ROW_NAMES_OTHER_FACILITY = "row_names_other_facility"
LINES_DISAGREE = "facility_lines_disagree"  # said in the words of ``facility_ambiguous``
NOT_ON_A_LINE_WHY = {
    "not_on_a_line": "the document is not on a calculation line",
    "in_general": "the document is in Unassigned, which feeds no calculation",
    "awaiting_reread": "the document was moved onto a line of another type and has not been read as that type yet",
    "no_calculation_line": "no calculation line exists for it yet",
    "no_vehicle_group": "the document is not on a calculation line",
    "fuel_shared_by_vehicle_groups": "the document is not on a calculation line",
    "facility_not_in_setup": "its facility is not in Methodology review",
    "identifier_on_several_facilities": "the account or meter number is on more than one listed facility",
    "facility_ambiguous": "more than one listed facility matches the name or address",
    LINES_DISAGREE: "more than one listed facility matches the name or address",
    "facility_suggested_not_confirmed": "Sustentra's AI suggested a facility and nobody has confirmed it",
    "row_names_other_facility": "the whole document was placed on one facility, but the row names another",
}
NOT_ON_A_LINE_HINT = {
    "not_on_a_line": "Place {them} in Supporting documents.",
    "in_general": "Move {them} from Unassigned onto a calculation line in Supporting documents.",
    "awaiting_reread": "Re-read in Supporting documents.",
    "no_calculation_line": "Open {them} from Supporting documents, correct {its} fuel, energy or refrigerant type, and accept {them}.",
    "no_vehicle_group": "Place {them} in Supporting documents.",
    "fuel_shared_by_vehicle_groups": "Place {them} in Supporting documents.",
    "facility_not_in_setup": "Add {it} in Methodology review.",
    "identifier_on_several_facilities": "Choose the facility in Supporting documents ({its} account or meter number is on "
                                        "more than one facility in Methodology review).",
    "facility_ambiguous": "Choose the facility in Supporting documents.",
    LINES_DISAGREE: "Choose the facility in Supporting documents.",
    "facility_suggested_not_confirmed": "Confirm the suggested facility in Supporting documents.",
    "row_names_other_facility": "Remove the document's facility choice, or move {them} to the facility {its} row names, "
                                "in Supporting documents.",
}


# The roll-up source of each General folder (the folder the document sits in, not its type); none for the others.
GENERAL_SOURCE = {"stationary": "stationary_combustion", "mobile": "mobile_combustion",
                  "fugitive": "fugitive_refrigerants", "purchased_energy": "purchased_electricity"}


def not_on_a_line_hint(reason: str, count: int) -> str:
    one = count == 1
    return NOT_ON_A_LINE_HINT[reason].format(it="it" if one else "them", them="it" if one else "them",
                                             its="its" if one else "their")


def _why_not_on_a_line(reason: str, names: Sequence[str] | None) -> str:
    """Why, with the names behind it: "Reno Depot is not in Methodology review"."""

    said = [n if len(n) <= 80 else f"{n[:79].rstrip()}…" for n in names or [] if n]
    if not said:
        return NOT_ON_A_LINE_WHY[reason]
    more = f" and {len(said) - 5} more" if len(said) > 5 else ""
    if reason == "facility_not_in_setup" and "" not in (names or []):  # each of the records gives a name
        listed = ", ".join(said[:5]) + more if more else " and ".join([", ".join(said[:-1]), said[-1]] if said[1:] else said)
        return f"{listed} {'is' if len(said) == 1 else 'are'} not in Methodology review"
    return f"{NOT_ON_A_LINE_WHY[reason]} ({', '.join(said[:5])}{more})"


THERMAL_SOURCE = {"steam": "purchased_steam", "hot_water": "purchased_heating", "chilled_water": "purchased_cooling"}
STEAM_BTU_PER_LB_RANGE = (500.0, 1600.0)  # saturated and superheated steam, as delivered


# Reported data points (workbook "Data from summary documents", with its row numbers after
# Claire added Scope 1 NF3 at row 29): the older per-data-point comparison.
DATA_POINTS: tuple[tuple[str, str, int, str], ...] = (
    ("scope1_total", "Scope 1 (Total)", 22, "t CO2e"),
    ("scope1_co2", "Scope 1 CO2", 23, "t"),
    ("scope1_ch4", "Scope 1 CH4", 24, "t"),
    ("scope1_n2o", "Scope 1 N2O", 25, "t"),
    ("scope1_hfcs", "Scope 1 HFCs", 26, "t"),
    ("scope1_pfcs", "Scope 1 PFCs", 27, "t"),
    ("scope1_sf6", "Scope 1 SF6", 28, "t"),
    ("scope2_location_total", "Scope 2 (Total), location-based", 30, "t CO2e"),
    ("scope2_market_total", "Scope 2 (Total), market-based", 30, "t CO2e"),
    ("scope2_co2", "Scope 2 CO2 (location-based)", 31, "t"),
    ("scope2_ch4", "Scope 2 CH4 (location-based)", 32, "t"),
    ("scope2_n2o", "Scope 2 N2O (location-based)", 33, "t"),
    ("biogenic_co2", "CO2 emissions from biogenic combustion", 38, "t CO2e"),
    ("stationary_combustion_total", "Direct emissions from stationary combustion", 43, "t CO2e"),
    ("mobile_combustion_total", "Direct emissions from mobile combustion", 44, "t CO2e"),
    ("fugitive_total", "Direct emissions from fugitive sources", 46, "t CO2e"),
    ("purchased_electricity_total", "Indirect emissions from purchased electricity (location-based)", 48,
     "t CO2e"),
    ("purchased_steam_total", "Indirect emissions from purchased steam", 49, "t CO2e"),
    ("purchased_heating_total", "Indirect emissions from purchased heating", 50, "t CO2e"),
)
DATA_POINT_KEYS = frozenset(key for key, *_ in DATA_POINTS)


_UNIT_FAILURES = ("cannot be converted", "factor is per", "factors only", "energy-basis factors")


def _unusable_message(fuel: str, entry: dict[str, Any], exc: Exception | None = None) -> str:
    """G1: the open item for a fuel line that cannot be calculated: the records and the units as printed on them. A
    unit failure says so (never the internal base unit); any other failure keeps the calculator's own reason."""

    docs = entry.get("documents", [])
    names = ", ".join(sorted({str(d.get("record")) for d in docs}))
    units = ", ".join(sorted({str(d.get("unit")) for d in docs}))
    head = f"{fuel}: the record(s) {names} ({units}) cannot be calculated"
    tail = "They are shown on the line but not in the total."
    if exc is None or any(part in str(exc) for part in _UNIT_FAILURES):
        return (f"{head}: the emission factors for {fuel} cannot be applied to that unit without a heat content or a "
                f"conversion. {tail}")
    return f"{head}. {str(exc).rstrip('.')}. {tail}"


def _set_aside(entry: dict[str, Any]) -> list[Contribution]:
    """G1: the records of a fuel line that could not be calculated: on their line, in no total (``in_total`` False)."""

    for c in entry.get("ledger", []):
        c.in_total = False
    return entry.get("ledger", [])


def _reviewed_count(n: int, noun: str) -> str:
    """'1 reviewed bill', '2 reviewed bills': the source note on a measure."""
    return f"{n} reviewed {noun}" + ("" if n == 1 else "s")


def _source_value(record: Any, field_name: str, key: str) -> Any:
    """A value the extractor kept on a field's source reference (the bill's own identifiers, the reference key
    of a revised bill), or None."""

    item = record.fields.get(field_name)
    reference = getattr(item, "source_reference", None)
    return reference.get(key) if isinstance(reference, dict) else None


def _catalogue() -> tuple[tuple[str, str, int, str, str, str, str], ...]:
    """Every reported data point, for Setup's in-scope list: (key, label, row, unit, layer,
    Required/Optional, how it is checked). Built from the roll-up's final outputs, so the two
    never drift apart."""

    out = []
    for output in rollup.FINAL_OUTPUTS:
        node = rollup.NODE_BY_KEY[output.node]
        out.append((output.key, output.label, output.workbook_row,
                    "t" if output.default_measure == "mass_t" else "t CO2e",
                    "scope1" if node.scope == "scope1" else "scope2", output.requirement,
                    "recalculated" if rollup.output_is_recalculated(output.key) else "not_recalculated"))
    return tuple(out)


DATA_POINT_CATALOGUE: tuple[tuple[str, str, int, str, str, str, str], ...] = _catalogue()
CATALOGUE_KEYS = frozenset(key for key, *_ in DATA_POINT_CATALOGUE)


def validate_out_of_scope(value: Any) -> None:
    """settings["outOfScopeDataPoints"]: the catalogue keys the engagement does not cover."""

    if not isinstance(value, list) or not all(isinstance(k, str) for k in value):
        raise ValueError("outOfScopeDataPoints must be a list of data point keys")
    unknown = sorted(set(value) - CATALOGUE_KEYS)
    if unknown:
        raise ValueError(f"unknown data points: {', '.join(unknown)}")


def out_of_scope(settings: dict[str, Any] | None) -> frozenset[str]:
    return frozenset((settings or {}).get("outOfScopeDataPoints") or [])


# =========================================================================================
# Engagement inputs (settings["recalculation"])
# =========================================================================================
# The categories each scope total and each comparison reads (Claire's Q2: one that waits for Methodology review empties it).
SCOPE_CATEGORIES: dict[str, tuple[str, ...]] = {
    "scope1": ("stationary_combustion", "mobile_combustion", "fugitive_refrigerants"),
    "scope2_location": ("purchased_electricity_location_based", "purchased_steam_location_based",
                        "purchased_heating_location_based"),
    "scope2_market": ("purchased_electricity_market_based", "purchased_steam_market_based",
                      "purchased_heating_market_based"),
}
_CHECK_TOTALS = {"scope1_total_equals_gas_sum": "scope1_total",
                 "scope2_location_total_equals_gas_sum": "scope2_location_total",
                 "scope2_market_total_equals_gas_sum": "scope2_market_total",
                 "inventory_location_equals_scope_sum": "inventory_location_total",
                 "inventory_market_equals_scope_sum": "inventory_market_total"}


def _check_total_node(key: str) -> str:
    """The roll-up node a ``rollup.checks[]`` entry tests: a named total, else ``<node>_equals_gas_sum``."""

    return _CHECK_TOTALS.get(key, key.removesuffix("_equals_gas_sum"))


COMPARISON_CATEGORIES: dict[str, tuple[str, ...]] = {
    **{k: SCOPE_CATEGORIES["scope1"] for k in ("scope1_total", "scope1_co2", "scope1_ch4", "scope1_n2o", "biogenic_co2")},
    **{k: SCOPE_CATEGORIES["scope2_location"] for k in ("scope2_location_total", "scope2_co2", "scope2_ch4",
                                                         "scope2_n2o")},
    "scope2_market_total": SCOPE_CATEGORIES["scope2_market"],
    "stationary_combustion_total": ("stationary_combustion",), "mobile_combustion_total": ("mobile_combustion",),
    "fugitive_total": ("fugitive_refrigerants",),
    "purchased_electricity_total": ("purchased_electricity_location_based",),
    "purchased_steam_total": ("purchased_steam_location_based",),
    "purchased_heating_total": ("purchased_heating_location_based",),
}


@dataclass
class RecalculationInputs:
    gwp_set: str | None = None  # None: no GWP set accepted, nothing that needs one is calculated
    # BE-11e: each scope's emission factor source(s), from the Methodology review (``ef_source.scope_choice``)
    ef_choice: dict[str, dict[str, Any]] = field(default_factory=ef_source.no_choice)
    refrigerant_gwp_set: str | None = None  # Q5 (Claire, 16 Dec): always the one set, ``gwp_set``
    # Saved by facility id (``facility_choices``); by the label its bills are added up under once a recalculation starts.
    grid_regions: dict[str, str] = field(default_factory=dict)  # facility -> eGRID subregion
    fuel_choices: dict[str, str] = field(default_factory=dict)  # "stationary:fuel_oil" -> EPA name
    certificates: list[dict[str, Any]] = field(default_factory=list)  # [{label, mwh}]
    reported: dict[str, float] = field(default_factory=dict)  # data point key -> value
    # Refrigerant -> GWP the reviewer entered (from the safety data sheet) for gases the EPA Hub lacks.
    # Each is (value, the set it was entered under); a plain number, saved without a set, has None.
    refrigerant_gwps: dict[str, tuple[float, str | None]] = field(default_factory=dict)
    # Mobile CH4/N2O (workbook Eq 4 / Eq 5): [{fuel, vehicle_type, factor_fuel_type, on_road,
    # model_year?, distance?, distance_unit?, fuel_quantity?, fuel_unit?, label?}]
    vehicle_groups: list[dict[str, Any]] = field(default_factory=list)
    # Roll-up source -> the reviewer's reason the company has no such source (a true 0).
    absent_sources: dict[str, str] = field(default_factory=dict)
    # Per-gas data point -> the unit the company reported it in ("t" of gas or "t CO2e").
    reported_units: dict[str, str] = field(default_factory=dict)
    # Facility -> heat content of the steam it buys (Btu per lb), for steam billed by weight.
    steam_heat_content: dict[str, float] = field(default_factory=dict)
    # Calculation lines: the company's total per line (t CO2e), its annual activity per line
    # ({quantity, unit}), and the share of each facility consolidated (0-100, default 100).
    reported_lines: dict[str, float] = field(default_factory=dict)
    reported_activity: dict[str, dict[str, Any]] = field(default_factory=dict)
    # E7 (R40): line key -> the unit the company counts that line in ("therm", "ccf", ...), for a bill that prints its
    # usage in two units. Wins over the unit of ``reported_activity`` (the located company workbook).
    company_units: dict[str, str] = field(default_factory=dict)
    # Deprecated: accepted and validated on input, kept on the inputs, but never read. The share comes from the
    # approach accepted on Methodology review, and is 100 until one is.
    consolidated_shares: dict[str, float] = field(default_factory=dict)
    # BE-11b / PRO-20: the Methodology review's accepted consolidation approach and each facility's entered share
    # (consolidation_basis), or None when no approach is accepted: then every share is 100.
    consolidation_basis: dict[str, Any] | None = None
    # line key -> the company's method its workbook shows (``company_column.method``, attached to the engagement)
    company_methods: dict[str, Any] = field(default_factory=dict)


def _gwp_entry(raw: Any) -> tuple[float, str | None] | None:
    """A reviewer-entered refrigerant GWP as (value, the set it was entered under). A plain number is an
    entry saved before the set was recorded: None for the set. Anything else malformed is None."""

    if isinstance(raw, dict):
        value, gwp_set = raw.get("value"), raw.get("gwp_set")
        if set(raw) <= {"value", "gwp_set"} and gwp_set in GWP_SETS and isinstance(value, (int, float)) \
                and not isinstance(value, bool) and value >= 0:
            return float(value), str(gwp_set)
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw >= 0:
        return float(raw), None
    return None


def validate_recalculation_settings(value: Any) -> None:
    """Raise ValueError when settings["recalculation"] is malformed."""

    if not isinstance(value, dict):
        raise ValueError("recalculation must be an object")
    unknown = set(value) - {"gwp_set", "grid_regions", "fuel_choices", "certificates", "reported",
                            "refrigerant_gwps", "vehicle_groups", "absent_sources", "reported_units",
                            "steam_heat_content", "reported_lines", "reported_activity",
                            "consolidated_shares", "company_units"}
    if unknown:
        raise ValueError(f"unknown recalculation settings: {', '.join(sorted(unknown))}")
    if "gwp_set" in value:
        raise ValueError("The GWP set is chosen in Methodology review, not saved here. Remove gwp_set and "
                         "choose the set on the Methodology review screen.")
    for key in ("grid_regions", "fuel_choices"):
        mapping = value.get(key, {})
        if not isinstance(mapping, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                    for k, v in mapping.items()):
            raise ValueError(f"{key} must map text to text")
    certificates = value.get("certificates", [])
    if not isinstance(certificates, list):
        raise ValueError("certificates must be a list")
    for item in certificates:
        if not isinstance(item, dict) or not isinstance(item.get("mwh"), (int, float)) or item["mwh"] < 0:
            raise ValueError("each certificate needs a non-negative mwh")
    gwps = value.get("refrigerant_gwps", {})
    if not isinstance(gwps, dict) or not all(
            isinstance(k, str) and _gwp_entry(v) is not None for k, v in gwps.items()):
        raise ValueError("refrigerant_gwps must map each refrigerant to a non-negative number, or to "
                         '{"value": number, "gwp_set": "AR4" | "AR5" | "AR6"}')
    _validate_vehicle_groups(value.get("vehicle_groups", []))
    reported = value.get("reported", {})
    if not isinstance(reported, dict):
        raise ValueError("reported must be an object")
    for key, number in reported.items():
        if key not in rollup.FINAL_OUTPUT_KEYS:
            raise ValueError(f"unknown reported data point: {key}")
        if number is not None and (not isinstance(number, (int, float)) or isinstance(number, bool) or number < 0):
            raise ValueError(f"reported {key} must be a number of 0 or more")
    absent = value.get("absent_sources", {})
    if not isinstance(absent, dict):
        raise ValueError("absent_sources must be an object")
    for key, reason in absent.items():
        if key not in rollup.SOURCE_KEYS:
            raise ValueError(f"unknown emission source: {key}")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
            raise ValueError(f"absent_sources {key} needs a reason of at most 500 characters")
    steam = value.get("steam_heat_content", {})
    low, high = STEAM_BTU_PER_LB_RANGE
    if not isinstance(steam, dict) or not all(
            isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and low <= v <= high
            for k, v in steam.items()):
        raise ValueError(f"steam_heat_content maps each facility to Btu per lb between {low:.0f} and {high:.0f}")
    _validate_line_inputs(value)
    units = value.get("reported_units", {})
    if not isinstance(units, dict):
        raise ValueError("reported_units must be an object")
    for key, unit in units.items():
        if key not in rollup.UNIT_KEYS:
            raise ValueError(f"reported_units does not apply to {key}")
        if unit not in ("t", "t CO2e"):
            raise ValueError(f"reported_units {key} must be t or t CO2e")


def _plain_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _line_key(value: Any) -> bool:
    return isinstance(value, str) and LINE_KEY.fullmatch(value) is not None


def _validate_line_inputs(value: dict[str, Any]) -> None:
    """reported_lines, reported_activity and consolidated_shares (keys are line keys or facility
    ids; a key that matches nothing is allowed and flagged in the results)."""

    lines = value.get("reported_lines", {})
    if not isinstance(lines, dict) or len(lines) > 500 or not all(
            _line_key(k) and _plain_number(v) and v >= 0 for k, v in lines.items()):
        raise ValueError("reported_lines maps each line key (as the Evidence tree shows it) to the company's "
                         "total in t CO2e (0 or more)")
    activity = value.get("reported_activity", {})
    if not isinstance(activity, dict) or len(activity) > 500:
        raise ValueError("reported_activity maps each line key to {quantity, unit}")
    for key, item in activity.items():
        if (not _line_key(key) or not isinstance(item, dict)
                or set(item) - {"quantity", "unit"} or not _plain_number(item.get("quantity"))
                or item["quantity"] < 0 or not isinstance(item.get("unit"), str) or not item["unit"].strip()
                or len(item["unit"]) > 40):
            raise ValueError(f"reported_activity {key!r} needs a quantity of 0 or more and a unit")
    units = value.get("company_units", {})
    if not isinstance(units, dict) or len(units) > 500 or not all(
            _line_key(k) and isinstance(v, str) and 0 < len(v.strip()) <= 40
            and fuel_units.canonical_unit(v) is not None for k, v in units.items()):
        raise ValueError("company_units maps each line key to a unit Sustentra reads (therm, MMBtu, ccf, Mcf, scf ...)")
    shares = value.get("consolidated_shares", {})
    if not isinstance(shares, dict) or len(shares) > 500 or not all(
            isinstance(k, str) and k.strip() and _plain_number(v) and 0 <= v <= 100 for k, v in shares.items()):
        raise ValueError("consolidated_shares maps each facility to a percentage from 0 to 100")


NO_MARKET_FACTOR = ("No residual mix factor is available for part of the market-based figure, so there is no "
                    "market-based total.")
SETUP_SHARES_NOTICE = ("Shares typed in Setup are no longer used; shares come from the consolidation approach "
                       "accepted on Methodology Review.")

def drops_a_typed_unit(value: Any, stored: Any) -> bool:
    """Whether a company activity typed or changed in this save has a unit that would be read with part of it dropped
    ("'000 kWh" as kWh). ``value`` and ``stored``: the ``recalculation`` settings sent and saved; an entry sent back
    unchanged passes, so a save of something else is never refused over it."""

    activity = (value or {}).get("reported_activity") or {}
    before = (stored or {}).get("reported_activity") or {}
    return any(item != before.get(key)  # read as the line of that key reads it
               and fuel_units.leaves_words_out(item["unit"], thermal=cl.is_steam_key(key), fuel=cl.fuel_of_key(key))
               for key, item in activity.items())


VEHICLE_GROUP_KEYS = {"fuel", "vehicle_type", "factor_fuel_type", "on_road", "model_year", "distance",
                      "distance_unit", "fuel_quantity", "fuel_unit", "label", "group_id"}


def _validate_vehicle_groups(groups: Any) -> None:
    if not isinstance(groups, list) or len(groups) > 200:
        raise ValueError("vehicle_groups must be a list of at most 200 groups")

    def number(value: Any) -> bool:
        return value is None or (isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0)

    for group in groups:
        if not isinstance(group, dict) or set(group) - VEHICLE_GROUP_KEYS:
            raise ValueError(f"each vehicle group takes only: {', '.join(sorted(VEHICLE_GROUP_KEYS))}")
        for key in ("fuel", "vehicle_type", "factor_fuel_type"):
            if not isinstance(group.get(key), str) or not group[key].strip():
                raise ValueError(f"each vehicle group needs {key}")
        if not isinstance(group.get("on_road"), bool):
            raise ValueError("each vehicle group needs on_road (true or false)")
        year = group.get("model_year")
        if year is not None and (not isinstance(year, int) or isinstance(year, bool) or not 1900 <= year <= 2100):
            raise ValueError("model_year must be a year")
        if not number(group.get("distance")) or not number(group.get("fuel_quantity")):
            raise ValueError("distance and fuel_quantity must be numbers of 0 or more")
        if group.get("distance_unit") not in (None, "mi", "km") or group.get("fuel_unit") not in (None, "gal", "L"):
            raise ValueError("distance_unit is mi or km; fuel_unit is gal or L")
        if group.get("label") is not None and (not isinstance(group["label"], str) or len(group["label"]) > 200):
            raise ValueError("label must be text of at most 200 characters")
        if "group_id" in group and not (isinstance(group["group_id"], str) and GROUP_ID.match(group["group_id"])):
            raise ValueError("group_id is set by the server: send back the one you were given, or leave it out")
    ids = [g["group_id"] for g in groups if "group_id" in g]
    if len(ids) != len(set(ids)):
        raise ValueError("two vehicle groups have the same group_id")


def materiality_tolerance(settings: dict[str, Any] | None) -> float:
    """The engagement's materiality threshold in percent (Setup stores "5%" / "10%"); 5% by default."""

    raw = (settings or {}).get("materialityThreshold")
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%?\s*", str(raw)) if raw is not None else None
    return float(match.group(1)) if match else calc.COMPARISON_TOLERANCE_PCT


def parse_inputs(settings: dict[str, Any] | None) -> RecalculationInputs:
    raw = (settings or {}).get("recalculation") or {}
    return RecalculationInputs(
        grid_regions=dict(raw.get("grid_regions") or {}),
        fuel_choices=dict(raw.get("fuel_choices") or {}),
        certificates=list(raw.get("certificates") or []),
        reported={k: float(v) for k, v in (raw.get("reported") or {}).items() if v is not None},
        refrigerant_gwps={k: e for k, v in (raw.get("refrigerant_gwps") or {}).items()
                          if (e := _gwp_entry(v)) is not None},
        vehicle_groups=[dict(g) for g in raw.get("vehicle_groups") or []],
        absent_sources={k: str(v) for k, v in (raw.get("absent_sources") or {}).items()},
        reported_units={k: str(v) for k, v in (raw.get("reported_units") or {}).items()},
        steam_heat_content={k: float(v) for k, v in (raw.get("steam_heat_content") or {}).items()},
        reported_lines={k: float(v) for k, v in (raw.get("reported_lines") or {}).items()},
        reported_activity={k: dict(v) for k, v in (raw.get("reported_activity") or {}).items()},
        company_units={k: str(v) for k, v in (raw.get("company_units") or {}).items()},
        consolidated_shares={k: float(v) for k, v in (raw.get("consolidated_shares") or {}).items()},
    )


# =========================================================================================
# Setup facilities and the reviewer's document decisions
# =========================================================================================
def validate_facilities(value: Any) -> None:
    """Raise ValueError when Setup facilities are malformed, name an unknown eGRID subregion, or list
    account or meter numbers that break the format or the limits."""

    if not isinstance(value, list):
        raise ValueError("facilities must be a list")
    ref = default_emission_factor_reference()
    for facility in value:
        if not isinstance(facility, dict):
            raise ValueError("each facility must be an object")
        validate_numbers(facility)
        share = facility.get("sharePct")  # PRO-20: the facility's equity share (%), read under Equity Share only
        if share is not None and (isinstance(share, bool) or not isinstance(share, (int, float))
                                  or not math.isfinite(share) or not 0 <= share <= 100):
            raise ValueError(f"facility {facility.get('name')!r}: the share must be a number from 0 to 100")
        chosen = facility.get("controlShare")  # PRO-121: chosen under a control approach, counts once accepted under it
        if chosen is not None:
            pct = chosen.get("pct") if isinstance(chosen, dict) else None
            if not isinstance(chosen, dict) or set(chosen) != {"approach", "pct"} or (
                    chosen["approach"] not in consolidation_basis.CONTROL or consolidation_basis.share_pct(pct) is None):
                raise ValueError(f"facility {facility.get('name')!r}: the share under a control approach is not valid")
        jv = facility.get("jointVenturePct")  # PRO-121: read under Financial Control only
        if jv is not None and (isinstance(jv, bool) or not isinstance(jv, (int, float))
                               or not math.isfinite(jv) or not 0 <= jv <= 100):
            raise ValueError(f"facility {facility.get('name')!r}: the joint venture share must be a number from 0 to 100")
        region = facility.get("gridRegion")
        if region:
            try:
                ref.electricity(str(region))
            except EmissionFactorNotFoundError as exc:
                raise ValueError(f"facility {facility.get('name')!r}: unknown eGRID subregion {region!r}") from exc


def facility_labels(facilities: list[dict[str, Any]]) -> dict[str, str]:
    """One label for each facility, by its id: the name, and for facilities that share one the name with the address, or a
    number when that does not tell them apart. Figures are added up by it, so two facilities are never one."""

    def key(text: Any) -> str:
        return " ".join(str(text or "").split()).casefold()

    shared = Counter(key(f["name"]) for f in facilities)
    taken = set(shared)
    out: dict[str, str] = {}
    for facility in facilities:
        name, address = str(facility["name"]), str(facility.get("address") or "").strip()
        label, n = name, 1
        if shared[key(name)] > 1:
            label = with_address(name, address) if address else name
            while key(label) in taken:
                label, n = f"{name} ({n})", n + 1
            taken.add(key(label))
        out[facility_anchor_id(facility)] = label
    return out


def setup_facilities(settings: dict[str, Any] | None) -> list[dict[str, Any]]:
    raw = (settings or {}).get("facilities") or []
    # the mark of a site left out is the recalculation's own: never taken from what is stored
    return [{k: v for k, v in f.items() if k != EXCLUDED_SITE} if EXCLUDED_SITE in f else f
            for f in raw if isinstance(f, dict) and f.get("name")]


# =========================================================================================
# Reviewed evidence
# =========================================================================================
def rollup_category(canonical_type_id: str, energy_type: Any = None) -> str | None:
    """The roll-up source a recalculated document type belongs to (a thermal bill: by what it bought)."""

    if canonical_type_id == THERMAL:
        return THERMAL_SOURCE.get(thermal_kind(energy_type) or "", "purchased_steam")
    return {STATIONARY: "stationary_combustion", MOBILE: "mobile_combustion", REFRIGERANT: "fugitive_refrigerants",
            ELECTRICITY: "purchased_electricity"}.get(canonical_type_id)


PERIOD_MISSING_MESSAGE = ("Not calculated: this engagement has no reporting period. Set the reporting period start "
                          "and end in Setup; until then no total is shown as complete.")


def _period_flag(start: Any, end: Any, period: tuple[date | None, date | None]) -> str | None:
    """Where a service period sits against the reporting period, as a flag (None: wholly inside). Information only:
    every record counts its full accepted quantity. A single date is a one-day service period."""

    if period[0] is None or period[1] is None:
        return "no_reporting_period"
    first, last = _date(start), _date(end)
    if first is None and last is None:
        return "no_service_period"
    first, last = first or last, last or first
    assert first is not None and last is not None
    if last < first:
        return "service_period_reversed"
    if last < period[0] or first > period[1]:
        return "counted_outside_reporting_period"
    return None if period[0] <= first and last <= period[1] else "crosses_reporting_period"


def _outside_flags(flag: str | None) -> list[str]:
    """What a dated record (one day) flags about the period: only that it lies outside it."""

    return [flag] if flag == "counted_outside_reporting_period" else []


def period_facts(start: Any, end: Any, period: tuple[date | None, date | None], date_missing: bool) -> dict[str, Any]:
    """What a record carries about its dates, for its Step 1 row: ``date_missing`` (no accepted date; always
    ``ReviewedRecord.date_missing``, the one definition: the value still counts if the user accepted it),
    ``crosses_period`` or ``outside_period`` (counted in full all the same) and, for either, the dates the
    Evidence flag needs in ``period_boundary`` (the bill's service period, the reporting period, the days inside and
    in all). A record with no accepted date carries none of the last three."""

    first, last = _date(start), _date(end)
    facts: dict[str, Any] = {"date_missing": date_missing, "crosses_period": False,
                             "outside_period": False, "period_boundary": None}
    if date_missing or period[0] is None or period[1] is None or (first is None and last is None):
        return facts
    first, last = first or last, last or first
    assert first is not None and last is not None
    days = (last - first).days + 1
    inside = max(0, (min(last, period[1]) - max(first, period[0])).days + 1)
    if days <= 0 or inside >= days:
        return facts
    facts["outside_period" if inside == 0 else "crosses_period"] = True
    facts["period_boundary"] = {"service_start": first.isoformat(), "service_end": last.isoformat(),
                                "reporting_start": period[0].isoformat(), "reporting_end": period[1].isoformat(),
                                "days_inside": inside, "days_total": days}
    return facts


# =========================================================================================
# Service
# =========================================================================================
def _text_of(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _suggested(item: dict[str, Any]) -> bool:
    """A value Claude read (flag ai_suggested): the workpaper says so and keeps it out of "values extracted"."""

    return "ai_suggested" in (item.get("validation_flags") or [])


def _meter_and_page(record: ReviewedRecord) -> tuple[str | None, int | None, str | None]:
    """The meter id a record was read under (from its ``record_key``: "r3:WEC-1:2025-01-01..2025-01-31", or "r3:WEC-1" when it has no period)
    and the page its quantity was read from, for the duplicate check."""

    field = record.fields.get("activity_quantity") or next(iter(record.fields.values()), None)
    reference = (field.source_reference if field is not None else None) or {}
    parts = str(reference.get("record_key") or "").split(":")[1:]  # "r3" [":" meter] [":" "start..end"]
    if parts and ".." in parts[-1]:
        parts = parts[:-1]
    meter = ":".join(parts).replace("_", " ").strip() or None
    page = reference.get("page_number")
    kind = reference.get("record_id_kind")  # "meter" when the id came from a meter column (else an invoice, ticket, tank)
    return (meter or None), (int(page) if isinstance(page, int) else None), (str(kind) if kind and meter else None)


def record_key_of(record: ReviewedRecord) -> str:
    """The record's key as the Evidence schedule gives it (``rows[].record_key``): document id and record index; of a
    document's accepted total, which can be beside a record of the document that still waits, ``total`` for the index."""

    if record.holds_total:
        return f"{record.document_id}:total"
    return f"{record.document_id}:{0 if record.record_index is None else record.record_index}"


def _as_taken(part: ReviewedRecord) -> ReviewedRecord:
    """A record inside a document's accepted total with its values as that Accept took them: what stood on it, rejected
    values aside."""

    return replace(part, fields={
        name: f if f.status in REVIEWED or f.status in NOT_FOR_PLACEMENT else replace(f, status="accepted", value=f.extracted)
        for name, f in part.fields.items()})


def company_dimension(inputs: RecalculationInputs, line_key: str | None) -> str | None:
    """The dimension of the unit a line's company counts in (``company_units``, else its reported activity's unit),
    None when neither names one Sustentra reads."""

    unit = inputs.company_units.get(str(line_key)) or (inputs.reported_activity.get(str(line_key)) or {}).get("unit")
    canonical = fuel_units.canonical_unit(str(unit)) if unit else None
    if canonical is None:
        return None
    try:
        return fuel_units.dimension_of(canonical)
    except fuel_units.UnitError:
        return None


class EngagementRecalculationService:
    def __init__(self, upload_service: Any, pipeline_service: Any, review_service: Any,
                 reference: EmissionFactorReference | None = None) -> None:
        self._upload = upload_service
        self._pipeline = pipeline_service
        self._reviews = review_service
        self._reference = reference
        # Set per recalculation: the engagement's Setup facilities and document decisions.
        self._facilities: list[dict[str, Any]] = []
        self._labels: dict[str, str] = {}
        self._company: str | None = None
        self._decisions: dict[str, dict[str, Any]] = {}
        # Set per recalculation, for the calculation lines.
        self._ledger = Ledger()
        # Claude's facility suggestions by document, read with the records (a suggestion is not a placement).
        self._suggested_facilities: dict[str, dict[str, Any]] = {}
        self._left_out_ids: set[str] = set()  # the facility ids of the sites the accepted list left out

    @property
    def reference(self) -> EmissionFactorReference:
        """Fuel names, units and GWPs. Factors come from the source each item is calculated on (``_factors``)."""

        return self._base_reference()

    @staticmethod
    def _ef_source_options(ef_choice: Mapping[str, Mapping[str, Any]]) -> list[str]:
        """The sources a line can be moved to: those a scope accepted whose values are loaded, and the panel's own for a
        stationary line once Scope 1 has an accepted one."""

        accepted = {str(s) for c in ef_choice.values() for s in c.get("accepted_source_ids") or []}
        if ef_choice["s1"].get("accepted_source_ids"):
            accepted |= set(ef_source.STATIONARY_SOURCE_IDS)
        return [s for s in ef_source.LINE_SOURCE_IDS if s in accepted]

    def _base_reference(self) -> EmissionFactorReference:
        if self._reference is None:
            self._reference = default_emission_factor_reference()
        return self._reference

    async def cache_stamp(self, db: Any, engagement: dict[str, Any], *, fresh: bool = False) -> str | None:
        """The digest the Evidence cache keeps this engagement's results under (None: do not cache)."""

        return await evidence_cache.stamp(db, engagement, self._upload, self._pipeline, self._reviews, fresh=fresh)

    # ---------------------------------------------------------------------------------
    def evidence_register(self, engagement_id: str, can_see: Callable[[dict], bool],
                          placing: dt.Placing | None = None) -> dict[str, list[dict[str, Any]]]:
        """Every document of the engagement and every extracted value with its latest review,
        for the workpaper export (what was read, what the reviewer decided, who and when). A value counted in its
        document's accepted total says so, and the total's own values are listed after the document's (PRO-124).
        ``placing``: the engagement's Setup and document decisions (``document_total.Placing``)."""

        placing = placing or dt.Placing(lambda: self.reference)

        documents: list[dict[str, Any]] = []
        values: list[dict[str, Any]] = []
        runs = self._latest_runs(engagement_id)
        for read in self._reads(engagement_id, can_see):
            document, results = read.document, read.results
            document_id = str(document.get("document_id"))
            latest = results[-1] if results else {}
            documents.append({
                "document_id": document_id, "file_name": document.get("file_name"),
                # the latest read stopped with nothing to review (same rule as the documents list and Evidence)
                "halted": bool(document_halt(runs.get(document_id), document.get("processing_status"))["halted"]),
                "uploaded_at": document.get("uploaded_at"), "uploaded_by": document.get("uploaded_by"),
                "canonical_type_id": latest.get("canonical_type_id"),
                "candidate_count": sum(1 for i in latest.get("items") or [] if not _suggested(i)),
                "suggested_count": sum(1 for i in latest.get("items") or [] if _suggested(i)),
                **({"parent_document_id": document["parent_document_id"]} if document.get("parent_document_id") else {}),
                # B6: byte-identical to an earlier document; the Summary's set-aside count works it out as the tree does
                **({"exact_duplicate_of": document["exact_duplicate_of"]} if document.get("exact_duplicate_of") else {}),
                # C-1: the latest read stopped in the document (only said when it did): the Summary names it
                **({"partly_read": True, "pipeline_run_id": runs[document_id].get("pipeline_run_id"),
                    "partly_read_reason": partly_read.reasons_of(runs.get(document_id), document)}
                   if partly_read.is_partly_read(runs.get(document_id), document) else {}),
            })
            reviews = reviews_for_latest_type(results, read.reviews)
            read_items = items_with_added(latest.get("items") or [], reviews)  # B-1 phase 2: records added by hand
            found = dt.counted(document, str(latest.get("canonical_type_id") or ""), latest.get("items") or [], reviews,
                               placing)
            pairs = [*zip(read_items, resolve_decisions(read_items, reviews)), *found.total_items]
            # what the document prints for its stored figures and their sums (PRO-161), for the export to show
            printed = [p for _, p in document_record.as_printed(read_items, reviews,
                                                                str(latest.get("canonical_type_id") or ""))[0]]
            for number, (item, resolved) in enumerate(pairs):
                review = resolved.decision or {}
                if number < len(read_items) and item.get("record_index") in found.in_total - found.turned_down \
                        and found.accept is not None and review.get("decision") not in NOT_FOR_PLACEMENT:  # turned down: counts nowhere
                    review = {"decision": dt.COUNTED_IN_TOTAL_LABEL, "reviewer_id": found.accept.values[0]["reviewer_id"],
                              "reviewed_at": found.accept.values[0]["reviewed_at"]}
                values.append({
                    "file_name": document.get("file_name"), "record_index": item.get("record_index"),
                    "document_id": document_id, "candidate_id": item.get("candidate_id"),
                    "field": item.get("display_label") or item.get("field_name"),
                    "extracted": item.get("normalized_value"), "unit": item.get("unit"),
                    "decision": review.get("decision")
                    or ("Suggested by Sustentra's AI (not reviewed)" if _suggested(item)
                        else "not reviewed (re-read, value changed)" if resolved.reread_changed else "not reviewed"),
                    "suggested_by_claude": _suggested(item),
                    "reviewed_value": review.get("reviewed_value"),
                    "reviewed_unit": review.get("reviewed_unit"),
                    "reviewer": review.get("reviewer_id"), "reviewed_at": review.get("reviewed_at"),
                    "page": (item.get("source_reference") or {}).get("page_number"),
                    "snippet": (item.get("source_reference") or {}).get("text_snippet"),
                    **{key: {"number": float(said.amount), "unit": said.printed_unit or None}
                       for key, said in (("printed", printed_values.shown_as(printed, item.get("normalized_value"), item.get("unit"))),
                                         ("printed_reviewed", printed_values.shown_as(
                                             printed, review.get("reviewed_value"), review.get("reviewed_unit") or item.get("unit"))))
                       if said is not None},
                })
        return {"documents": documents, "values": values}

    def _latest_runs(self, engagement_id: str) -> dict[str, dict[str, Any]]:
        """Each document's latest pipeline run; a seam without it, or one that fails, leaves documents unmarked."""

        reader = getattr(self._pipeline, "latest_runs_by_document", None)
        if reader is None:
            return {}
        try:
            return reader(engagement_id)
        except Exception:  # noqa: BLE001 - the workpaper is never refused for a halt flag
            return {}

    def _partly_read(self, engagement_id: str, reads: DocumentReads, decisions: dict[str, dict[str, Any]],
                     records: list[ReviewedRecord], filing: recalculation_lines.Filing | None,
                     contributed: set[str], reported_sources: dict[str, dict[str, Any]]
                     ) -> tuple[list[dict[str, Any]], dict[str, list[str]], dict[str, list[str]], dict[str, list[str]]]:
        """C-1: (the unresolved partly read documents, the file names of those whose accepted values are in a total, by
        emission category and by calculation line, and by comparison key those whose reported figure a comparison uses).
        ``contributed``: the records that are in a total (G1's ``in_total``), never one awaiting a quantity or kept out
        of every total. Only reads; a run that cannot be read leaves nothing marked."""

        try:
            runs = self._latest_runs(engagement_id)
            superseded = superseded_ids(decisions)
            documents = partly_read.unresolved(
                reads.documents(), runs, decisions,
                {str(d.get("document_id")): why for d in reads.documents()
                 if (why := set_aside_reason(decisions, str(d.get("document_id")), superseded)) is not None})
            blocking = {d["document_id"] for d in documents}
            by_category: dict[str, list[str]] = {}
            by_line: dict[str, list[str]] = {}
            placed_in: dict[str, set[str]] = {}
            if blocking and filing is not None:
                for record in records:
                    if record.document_id not in blocking or record_key_of(record) not in contributed:
                        continue
                    target = str(getattr(filing.slot_of.get(id(record)), "target", ""))
                    category = category_lock.category_of_target(target)
                    name = record.file_name or record.document_id
                    if category is not None:
                        by_category.setdefault(category, []).append(name)
                        placed_in.setdefault(record.document_id, set()).add(category)
                    by_line.setdefault(target, []).append(name)
            for entry in documents:  # the categories a document's accepted values are counted in
                entry["categories"] = sorted(placed_in.get(entry["document_id"], ()))
            by_reported: dict[str, list[str]] = {}
            for key, source in reported_sources.items():  # a figure the company's summary document reported
                found = source.get("document") if isinstance(source, dict) and source.get("used") != "manual" else None
                if isinstance(found, dict) and str(found.get("document_id")) in blocking:
                    by_reported.setdefault(key, []).append(str(found.get("file_name") or found.get("document_id")))
            return documents, by_category, by_line, by_reported
        except Exception as exc:  # noqa: BLE001 - a read flag must never take the totals down
            log.warning("partly read documents not read: %s", type(exc).__name__)
            return [], {}, {}, {}

    def _reads(self, engagement_id: str, can_see: Callable[[dict], bool]) -> DocumentReads:
        """The engagement's documents with their results and decisions, read in bulk (a fixed number of
        queries, however many documents)."""

        return DocumentReads(self._upload, self._pipeline, self._reviews, engagement_id, can_see)

    def reviewed_records(self, engagement_id: str, can_see: Callable[[dict], bool],
                         reads: DocumentReads | None = None, placing: dt.Placing | None = None) -> list[ReviewedRecord]:
        """The records that count or wait for review (``document_total.counted``)."""

        placing = placing or dt.Placing(lambda: self.reference)
        records: list[ReviewedRecord] = []
        for read in reads or self._reads(engagement_id, can_see):
            document, results = read.document, read.results
            document_id = str(document.get("document_id"))
            if not results:
                continue
            latest = results[-1]
            canonical_type_id = str(latest.get("canonical_type_id") or "")
            if canonical_type_id not in RECALCULATED_TYPES:
                continue
            if isinstance(latest.get("facility_suggestion"), dict):
                self._suggested_facilities[document_id] = latest["facility_suggestion"]
            reviews = reviews_for_latest_type(results, read.reviews)
            records.extend(dt.counted(document, canonical_type_id, latest.get("items") or [], reviews, placing).records)
        return records

    # ---------------------------------------------------------------------------------
    def recalculate(self, engagement: dict[str, Any], can_see: Callable[[dict], bool],
                    decisions: dict[str, dict[str, Any]] | None = None, *,
                    with_traces: bool = False,
                    line_decisions: Iterable[Mapping[str, Any]] | None = None,
                    proposal: recalculation_lines.Proposal | None = None,
                    quality_resolutions: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
        with gc_paused():  # tens of thousands of records are built: see ``document_reads.gc_paused``
            return self._recalculate(engagement, can_see, decisions, with_traces=with_traces,
                                     line_decisions=line_decisions, proposal=proposal,
                                     quality_resolutions=quality_resolutions)

    def _recalculate(self, engagement: dict[str, Any], can_see: Callable[[dict], bool],
                     decisions: dict[str, dict[str, Any]] | None = None, *,
                     with_traces: bool = False,
                     line_decisions: Iterable[Mapping[str, Any]] | None = None,
                     proposal: recalculation_lines.Proposal | None = None,
                     quality_resolutions: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
        """``decisions``: the reviewer's per-document decisions (facility, withdrawn,
        duplicate / supersedes), keyed by document id. ``with_traces`` adds each calculation line's ``trace``
        (``calc_trace``); off by default, so the response is exactly what it was before traces existed.
        ``line_decisions``: the current decision events on calculation lines (``calc_line_review.current``). A line
        with any is worked with them (its trace, and its ``decisions``); one on a line that does not exist is listed
        under ``calculation_line_decisions.orphaned``, never applied. None or empty leaves the response as it was.
        ``proposal``: a decision POST's move (``calc_line_review.Proposal``), made and checked in this one run.
        ``quality_resolutions``: the user's resolutions of possible duplicates and overlaps, by finding id (BE-15c)."""

        engagement_id = str(engagement.get("id") or engagement.get("engagement_id"))
        inputs = parse_inputs(engagement.get("settings"))
        inputs.company_methods = dict(engagement.get("company_methods") or {})
        gwp_choice = self._gwp_choice(engagement)
        inputs.gwp_set = gwp_choice["set"]
        inputs.refrigerant_gwp_set = gwp_choice["set"]  # Q5: one GWP set per engagement, refrigerants included
        inputs.consolidation_basis = engagement.get(consolidation_basis.ATTACHED)
        ef_choice = {scope: ef_source.of_engagement(engagement, scope) for scope in ef_source.SCOPES}
        inputs.ef_choice = ef_choice
        self._ef_problems: dict[tuple[str, str], str] = {}  # (rollup source, line or facility) -> why it has no source
        # (rollup source, fuel or facility) -> the accepted source has no factor for it: the category has no total
        self._no_factor: dict[tuple[str, str], str] = {}
        self._ef_used: dict[str, set[str]] = {}  # category -> the sources its figures were calculated on
        period = (_date(engagement.get("reporting_period_start")), _date(engagement.get("reporting_period_end")))
        decisions = decisions or {}
        self._suggested_facilities = {}
        reads = self._reads(engagement_id, can_see)  # one bulk read serves the figures and the records
        # The company's own reported figures, read from its summary documents and accepted by a reviewer, join the
        # Reported side; reported_totals.overlay says which wins over a saved figure. They are claims: nothing below the
        # comparison (the recalculated side, the evidence that counts) reads them.
        try:
            figures = self._document_figures(engagement_id, can_see, decisions, reads)
        except Exception as exc:  # noqa: BLE001 - a summary document that cannot be read must not take the page down
            log.warning("reported figures from documents failed: %s", type(exc).__name__)
            figures = []
        reported, reported_units, reported_sources, reported_only = reported_totals.overlay(
            inputs.reported, inputs.reported_units, figures,
            reported_totals.period_years(period[0], period[1]))
        inputs.reported, inputs.reported_units = reported, reported_units
        placing = dt.Placing.of(engagement, decisions, lambda: self.reference)
        plan = placing.plan or line_plan.LinePlan()  # read once: every step of one calculation uses the same plan
        placed, set_aside = self._apply_decisions(
            self.reviewed_records(engagement_id, can_see, reads, placing), decisions)
        if not gwp_choice["supported"]:
            placed = []  # blocked: no number is calculated on a set or horizon the data does not hold
        listed = setup_facilities(engagement.get("settings"))
        self._labels = facility_labels(listed)
        inputs.grid_regions = facility_choices.by_label(inputs.grid_regions, listed, self._labels)
        inputs.steam_heat_content = facility_choices.by_label(inputs.steam_heat_content, listed, self._labels)
        # The sites the accepted facility list left out stand beside it for placement only: their bills count at 0%.
        left_out_sites = facility_list.excluded_sites(engagement.get("settings"))
        self._facilities = [*listed, *left_out_sites]
        self._left_out_ids = {facility_anchor_id(f) for f in left_out_sites}
        for site in left_out_sites:  # a label of its own, never one a listed facility's figures are added up under
            label = site["name"]
            if label in self._labels.values():
                label = with_address(label, site["address"]) if site["address"] else f"{label} (2)"
            self._labels[facility_anchor_id(site)] = label
        self._company = engagement.get("client_name")
        self._decisions = decisions
        self._ledger = Ledger()
        # Only values whose document is placed on a calculation line count (Claire, Evidence Screen tab I8):
        # the rest (Unassigned supporting evidence, or moved off its line) feed nothing until placed.
        settings = engagement.get("settings") or {}
        locked = category_lock.locked_set(settings)  # BE-14: a locked category's records feed no total
        filing: recalculation_lines.Filing | None = None
        locked_documents: Counter[str] = Counter()  # BE-14: records filed on each locked line (for its stub line)
        placement_unread = False
        held: list[ReviewedRecord] = []
        try:
            filing = recalculation_lines.file_records(self.reference, placed, inputs, settings, decisions,
                                                      self._facilities, self._company, plan)
            if locked:
                in_locked = [r for r in placed if category_lock.category_of_target(
                    getattr(filing.slot_of.get(id(r)), "target", None)) in locked]
                locked_documents = Counter(
                    str(getattr(filing.slot_of.get(id(r)), "target", "")) for r in in_locked)
                gone = {id(r) for r in in_locked}
                placed = [r for r in placed if id(r) not in gone]
            # Block 1 is reference only: a document there (a bill a reviewer moved in, too) adds nothing, awaits no
            # review, is not "left out" and is no part of any check. Placement decides, never the type.
            placed = [r for r in placed if not filing.in_summary_block(r)]
            held = [r for r in placed if self._held_summary(r)]  # counts 0 until a reviewer decides
            records = [r for r in placed if filing.on_a_line(r) and r not in held]
            off_line = [r for r in placed if not filing.on_a_line(r) and r not in held]
        except Exception as exc:  # noqa: BLE001 - a placement that cannot be read must not take the page down
            # Fail closed: with no placement nothing is known to be on a line, so nothing from evidence counts.
            log.warning("record placement failed: %s", type(exc).__name__)
            filing, records, off_line, placement_unread = None, [], [], True

        events = [e for e in line_decisions or [] if isinstance(e, Mapping) and e.get("line_key") is not None]
        # Decisions on a locked category's lines are kept, never applied (and not "orphaned": the line is still there).
        is_held = [category_lock.category_of_target(str(e["line_key"])) in locked for e in events]
        locked_events = [e for e, h in zip(events, is_held) if h]
        events = [e for e, h in zip(events, is_held) if not h]
        by_line: dict[str, dict[str, dict[str, Any]]] = {}
        for event in events:
            by_line.setdefault(str(event["line_key"]), {})[str(event.get("stream"))] = event.get("record") or {}
        by_line = {key: cast("dict[str, dict[str, Any]]", calc_parts.as_saved(found)) for key, found in by_line.items()}
        # BE-11e: a line a reviewer moved to another emission factor source is calculated on it, in its category too
        overrides = {key: found for key, records_of in by_line.items()
                     if (found := ef_source.line_override(records_of)) is not None}
        self._filing = filing
        self._kept_lines = plan.kept
        self._fuel_views: dict[int, tuple[ReviewedRecord, line_fuel.FuelType]] = {}  # B-11: each record's fuel type, worked out once (``_fuel_type``)
        self._fuel_choices = inputs.fuel_choices
        self._line_decisions = by_line
        self._apply_company_units(records + off_line, inputs)
        # Sky (15 Dec), Claire (16 Dec): a line's company figures come from the company's workbook (confirmed values),
        # else from Setup. Applied after the units above, so a company figure never changes what is counted.
        line_units: dict[str, set[str]] = {}
        for record in records:
            quantity = record.fields.get("activity_quantity")
            key = self._line_of(record)
            if key and quantity is not None and getattr(quantity, "unit", None):
                line_units.setdefault(str(key), set()).add(str(quantity.unit))
        company_sides = company_side.resolve(inputs.reported_lines, inputs.reported_activity,
                                             engagement.get(company_side.ATTACHED), line_units)
        workbook_keys = {k for k, s in company_sides.items() if s.source == company_side.WORKBOOK}
        inputs.reported_lines = {k: s.total_co2e_t for k, s in company_sides.items() if s.total_co2e_t is not None}
        inputs.reported_activity = {k: s.activity for k, s in company_sides.items() if s.activity is not None}
        self._pin_of: Callable[[ReviewedRecord], str | None] = self._pin_of_record(filing, overrides)
        self._pins = overrides

        needs_input: list[dict[str, Any]] = []
        awaiting: list[dict[str, Any]] = []
        period_blocked = None if period[0] is not None and period[1] is not None else PERIOD_MISSING_MESSAGE
        if period_blocked:  # BE-15a: no totals without a reporting period; the lines still show their records
            needs_input.append({"kind": "reporting_period", "key": "reporting_period", "message": period_blocked})
        if placement_unread:  # every category is partial, so every comparison reads "inputs incomplete"
            for number, source in enumerate(PLACEMENT_SOURCES):
                needs_input.append({
                    "kind": "record_placement", "key": f"record_placement:{source}", "category": source,
                    "message": ("Where each document sits could not be read, so no value from the evidence is "
                                "counted and every total is incomplete. Try again, and report it if it persists."
                                if number == 0 else "Not calculated: where each document sits could not be read.")})

        def tag(source: str, asked: int, waiting: int) -> None:
            """The roll-up source each open item belongs to (it marks only that source partial)."""
            for item in needs_input[asked:] + awaiting[waiting:]:
                item.setdefault("category", source)

        # BE-11k: a calculation line whose accepted records net to 0 or below shows no figure and counts in no category,
        # whatever the other lines of its fuel or facility hold (a credit never offsets another facility's bills).
        no_figure: set[str] = set()
        held_back: list[Contribution] = []
        if filing is not None and records:
            no_figure, held_back = self._lines_without_figure(
                records, placed, inputs, period, filing, settings, decisions, line_decisions, locked)
            if no_figure:
                records = [r for r in records
                           if getattr(filing.slot_of.get(id(r)), "target", None) not in no_figure]
        mark = (len(needs_input), len(awaiting))
        self._stationary_source_ids: set[str] = set()
        stationary = self._stationary(records, inputs, period, needs_input, awaiting)
        # R-3: the sources the counted fuel runs were calculated on, kept now: the off-line pass below runs
        # ``_stationary`` again on unassigned records and must not overwrite it
        stationary_source_ids = set(self._stationary_source_ids)
        tag("stationary_combustion", *mark)
        mark = (len(needs_input), len(awaiting))
        mobile = self._mobile(records, inputs, period, needs_input, awaiting)
        tag("mobile_combustion", *mark)
        bills: dict[str, list[dict[str, Any]]] = {}
        region_sources: dict[str, str] = {}
        mark = (len(needs_input), len(awaiting))
        electricity = self._electricity(records, inputs, period, needs_input, awaiting, bills, region_sources)
        tag("purchased_electricity", *mark)
        not_counted: list[dict[str, Any]] = []
        mark = (len(needs_input), len(awaiting))
        fugitive = self._refrigerants(records, inputs, period, needs_input, awaiting, not_counted)
        tag("fugitive_refrigerants", *mark)
        thermal_bills: dict[str, list[dict[str, Any]]] = {}
        mark = (len(needs_input), len(awaiting))
        thermal = self._thermal(records, inputs, period, needs_input, awaiting, not_counted, thermal_bills)
        tag("purchased_steam", *mark)  # only what the thermal builder did not already file under its own source
        ef_problems = dict(self._ef_problems)  # the counted records' own (the off-line pass below asks again)
        ef_used = {k: set(v) for k, v in self._ef_used.items()}
        no_factor = dict(self._no_factor)
        needs_input.extend({"kind": "ef_source_not_picked", "key": f"ef_source:{category}:{line}", "category": category,
                            "message": why, "line_keys": [] if line == "None" else [line]}
                           for (category, line), why in ef_problems.items())

        if no_figure and filing is not None:  # the lines are built from the ledger: theirs stay, but no category counted them
            self._ledger.contributions.extend(held_back)
            self._ledger.no_figure |= no_figure
            needs_input.extend(self._no_figure_items(filing, no_figure, held_back))
        # A record not on a line still raises its own questions (a fuel to choose, a value awaiting review):
        # a fuel it cannot resolve is what keeps it off a line, so it must stay answerable.
        asking = [r for r in off_line if not self._nowhere(r)]
        extra_inputs, extra_awaiting = self._off_line_questions(asking, inputs, period)
        needs_input.extend(n for n in extra_inputs
                           if n["kind"] != "fuel_choice" or not any(m.get("key") == n["key"] for m in needs_input))
        awaiting.extend(extra_awaiting)
        # Accepted values on no line leave their category incomplete: never a clean difference beside them.
        left_out = self._uncounted_values(asking, filing, decisions, inputs, period)
        in_general = left_out.pop("general_documents")
        for (category, reason), count in left_out.pop("by_category").items():
            names = in_general.get((category, reason))
            needs_input.append({
                "kind": "not_on_a_line", "key": f"not_on_a_line:{category}:{reason}",
                **({"category": category} if category != "None" else {}),
                "message": f"{count} accepted {'record' if count == 1 else 'records'} not counted in this category: "
                           f"{_why_not_on_a_line(reason, names)}. {not_on_a_line_hint(reason, count)}"})

        # A bill of a site left out counts nowhere, so nothing is asked about it: not its unit, its values or its records.
        unasked = {(r.document_id, r.label) for r in placed if self._nowhere(r)}
        if unasked:
            awaiting[:] = [a for a in awaiting if (a.get("document_id"), a.get("record")) not in unasked]
            needs_input[:] = [n for n in needs_input if not any(
                n.get("document_id") in (None, document_id) and str(n.get("key")).split(":")[0] == label
                for document_id, label in unasked)]

        # Possible duplicates and overlaps (formula library Q-003, Q-004), over every document that exists, placed or
        # not (a bill not on a line yet is not a missing month). Each one still open is an open item, so its category
        # is never shown as complete; nothing is set aside here, and totals still follow acceptance (BE-15c).
        evidence_records: list[EvidenceRecord] = []
        # "Counted in full" is said only of a record that contributed to a total: not of one nobody accepted, nor an
        # accepted one that sits on no line, is held, or is on a line with no figure.
        contributed = ({record_key_of(c.record) for c in self._ledger.contributions if c.in_total}
                       - {record_key_of(c.record) for c in held_back})
        off_line_ids, held_ids = {id(r) for r in off_line}, {id(r) for r in held}
        reasons: dict[str, str] = {}
        for r in placed:
            if id(r) in held_ids:
                reasons[record_key_of(r)] = "held"
            elif id(r) in off_line_ids:
                reasons[record_key_of(r)] = "off_line"
            elif filing is not None and getattr(filing.slot_of.get(id(r)), "target", None) in no_figure:
                reasons[record_key_of(r)] = "no_figure"
            if r.canonical_type_id == REFRIGERANT and (gas := read_refrigerant(str(r.reviewed("refrigerant_type") or ""))) \
                    is not None and gas.outside:
                # reported outside Scope 1, never counted
                reasons[record_key_of(r)] = "montreal_gas" if gas.montreal else "outside_seven_gas"
        for r in placed:
            if self._left_out(r):  # a site left out has no missing month, and its bills repeat nothing that counts
                continue
            e = self._evidence_record(r)
            if e is None:
                continue
            if e.count_state == "not_accepted" and e.record_key in contributed:
                e = replace(e, count_state="in_full")
            elif e.count_state == "in_full" and e.record_key not in contributed:
                e = replace(e, count_state="not_counted", not_counted_reason=reasons.get(e.record_key, "other"))
            evidence_records += self._counted_through(r, e) if r.parts else [e]
        findings = run_checks(evidence_records, period, {k: dict(v) for k, v in (quality_resolutions or {}).items()})
        needs_input.extend(quality.open_items(findings))

        # A statement of account kept beside invoices it does not add up with may count the same usage twice:
        # an open item, so the category is never shown as complete.
        flagged: set[str] = set()
        for evidence in evidence_records:
            if evidence.total_check and evidence.document_id not in flagged:
                flagged.add(evidence.document_id)
                needs_input.append({
                    "kind": "statement_total_differs", "key": f"statement_total_differs:{evidence.document_id}",
                    "category": evidence.category, "document_id": evidence.document_id,
                    "message": f"{evidence.file_name}: {evidence.total_check}"})

        categories: dict[str, calc.CategoryResult | None] = {
            "stationary_combustion": stationary,
            "mobile_combustion": mobile,
            "fugitive_refrigerants": fugitive,
            "purchased_electricity_location_based": None,
            "purchased_electricity_market_based": None,
        }
        for source, facilities in thermal.items():
            location = calc.purchased_thermal(f"{source}_location_based", facilities, self.reference,
                                              gwp_set=inputs.gwp_set)
            # No supplier-specific factor or contract is read yet: market-based uses the same factor.
            market = calc.purchased_thermal(f"{source}_market_based", facilities, self.reference,
                                            gwp_set=inputs.gwp_set, flags=["no_supplier_factor_market_equals_location"])
            for result in (location, market):
                result.details["inputs"] = [{"fuel": f.facility, "unit": "MMBtu", "quantity": f.energy.value,
                                           "documents": thermal_bills.get(f"{source}:{f.facility}", [])}
                                          for f in facilities]
            categories[f"{source}_location_based"] = location
            categories[f"{source}_market_based"] = market
        certificates: list[calc.Certificate] = []
        counted = [f.consumption.value for f in electricity if not f.uncertified]  # a site left out adds nothing
        if counted and sum(counted) + self._ledger.boundary_mwh <= 0:
            # every facility counted nets to 0 or below (a decision brought a line back with a negative net): no
            # figure, never an error
            needs_input.append({"kind": "negative_activity_total", "key": "electricity", "category": "purchased_electricity",
                                "message": "Electricity: the counted records add up to 0 or less, so there is no "
                                           "figure to show. Check the credits and corrections among them."})
            electricity = []
        if electricity:
            categories["purchased_electricity_location_based"] = calc.electricity_location_based(
                electricity, self.reference, gwp_set=inputs.gwp_set)
            certificates = [calc.Certificate(str(c.get("label") or f"Certificate {i}"), float(c["mwh"]),
                                             c.get("source"))
                            for i, c in enumerate(inputs.certificates, start=1)]
            if "contractual" in locked:  # BE-14: contractual instruments are locked, so no certificate applies
                certificates = []
            try:
                categories["purchased_electricity_market_based"] = calc.electricity_market_based(
                    electricity, certificates, self.reference, gwp_set=inputs.gwp_set,
                    uncounted_mwh=self._ledger.boundary_mwh)
                market_part = categories["purchased_electricity_market_based"]
                if market_part and (unread_mix := (ef_choice.get("s2") or {}).get("residual_unread")):
                    market_part.details["residual_unread"] = unread_mix
            except calc.CalculationError as exc:  # no market-based figure and an open item, never the whole page
                log.warning("market-based electricity failed: %s", type(exc).__name__)
                needs_input.append({
                    "kind": "calculation_line", "key": "electricity:market", "category": "purchased_electricity",
                    "message": "Electricity: the market-based figure could not be calculated. Check the records."})
            # Which reviewed bills each facility's MWh came from, as for the fuel categories.
            facility_inputs = [{"fuel": f.facility, "unit": "MWh", "quantity": f.consumption.value,
                                "documents": bills.get(f.facility, []), "grid_region": f.egrid_subregion,
                                "grid_region_source": region_sources.get(f.facility)} for f in electricity]
            for name in ("purchased_electricity_location_based", "purchased_electricity_market_based"):
                part = categories[name]
                if part is not None:
                    part.details["inputs"] = facility_inputs
                    for line in part.lines:
                        if (region_sources.get(line.key) or "").startswith("ZIP"):
                            line.flags.append("grid_region_from_zip")
                    part.flags = sorted({*part.flags, *(f for line in part.lines for f in line.flags)})

        tolerance = materiality_tolerance(engagement.get("settings"))

        def count_open() -> Counter[str]:
            counted = Counter(str(item.get("category")) for item in needs_input + awaiting)
            if period_blocked:  # every category and scope is incomplete until a reporting period is set (BE-15a)
                for source_key in rollup.SOURCE_BY_KEY:
                    counted[source_key] += 1
            return counted

        open_items = count_open()
        # The calculation lines, then the reviewer's decisions on them into the categories (F3b): each category
        # is its lines plus the records on no line, so a decided line moves its category and every total after it.
        built = recalculation_lines.Built()
        if filing is not None:
            try:
                built = recalculation_lines.build(
                    self.reference, self._ledger, placed, inputs, settings, decisions,
                    tolerance, {k: v > 0 for k, v in open_items.items()}, self._facilities, self._company, filing,
                    with_traces, by_line, proposal)
            except Exception as exc:  # noqa: BLE001 - the lines must never take the recalculation down
                log.warning("calculation lines failed: %s", type(exc).__name__)
                built = recalculation_lines.Built(needs_input=[{
                    "kind": "calculation_lines", "key": "calculation_lines",
                    "message": "The calculation lines could not be built. Try again, and report it if it persists."}])
                if inputs.consolidation_basis:
                    # the consolidated shares are applied on the lines: without them the totals are not share-adjusted
                    needs_input.extend({
                        "kind": "consolidated_share", "key": f"consolidated_share:lines:{source}", "category": source,
                        "message": "The consolidated shares could not be applied because the calculation lines could "
                                   "not be built, so the totals are not share-adjusted. Try again."}
                        for source in sorted(set(share_totals.ROLLUP_SOURCE.values())))
        if workbook_keys and isinstance(built.inputs.get("unknown_line_keys"), list):
            # a key whose company figures came from the workbook is named as such, never as a Setup setting
            renamed = {(("workbook" if e["key"] in workbook_keys else e["setting"]), e["key"])
                       for e in built.inputs["unknown_line_keys"]}
            built.inputs["unknown_line_keys"] = [{"setting": a, "key": k} for a, k in sorted(renamed)]
        self._flag_line_records([*built.lines, *built.unplaced], placed, findings)
        if built.decided:
            self._count_line_decisions(categories, built, tolerance, electricity, certificates)
            # A refrigerant now counted from its lines' decided component GWPs no longer asks for a GWP, once no line
            # of it is still waiting for one (calc_trace/fugitive).
            refrigerants = categories.get("fugitive_refrigerants")
            counted_now = ({line.key for line in refrigerants.lines} if refrigerants else set()) - set(
                self._ledger.refrigerant_gwp)
            waiting = {str(ln["smb"]["gas"]) for ln in [*built.lines, *built.unplaced]
                       if "smb" in ln and "refrigerant_gwp_needed" in ln["flags"]}
            answered = counted_now - waiting
            if answered:
                needs_input[:] = [n for n in needs_input
                                  if not (n.get("kind") == "refrigerant_gwp" and n.get("key") in answered)]
                open_items = count_open()
                for ln in built.lines:
                    if ln.get("counts_toward") == "fugitive":
                        ln["inputs_incomplete"] = open_items.get("fugitive_refrigerants", 0) > 0
            # A facility whose steam by weight is now counted from its line's decided enthalpy no longer asks for a heat
            # content, once no line or record of it still waits for one (calc_trace/steam).
            waiting_steam = {str(ln["steam"]["facility"]) for ln in [*built.lines, *built.unplaced]
                             if "steam" in ln and steam_trace.ENTHALPY_FLAG in ln["flags"]}
            answered_steam = {item.sub[0] for item in built.decided if item.family == "steam"
                              and "reviewer_decisions_applied" in item.line["flags"]} - waiting_steam
            if any(n.get("kind") == "steam_heat_content" and n.get("facility") in answered_steam for n in needs_input):
                needs_input[:] = [n for n in needs_input
                                  if not (n.get("kind") == "steam_heat_content" and n.get("facility") in answered_steam)]
                open_items = count_open()
                for ln in built.lines:
                    if ln.get("counts_toward") == "steam":
                        ln["inputs_incomplete"] = open_items.get("purchased_steam", 0) > 0
        try:
            unset = line_totals.count_line_sets(categories, built, ref=self.reference)
        except Exception as exc:  # noqa: BLE001 - as the decisions and the shares: said, never half counted
            log.warning("the lines' GWP sets could not be counted: %s", type(exc).__name__)
            unset = [line_totals.line_set_item("the decision could not be counted in the totals. Try again, "
                                                "and report it if it persists.")]
        if unset:
            needs_input.extend(unset)
            open_items = count_open()
            for ln in built.lines:
                if ln.get("counts_toward") == "stationary":
                    ln["inputs_incomplete"] = True
        # A GWP entered for a whole blend and not counted is said once the lines' decisions are in: what the blend
        # counts is what they left it with.
        if unused := self._unused_gwp_items(categories.get("fugitive_refrigerants")):
            needs_input.extend(unused)
            open_items = count_open()
            for ln in built.lines:
                if ln.get("counts_toward") == "fugitive":
                    ln["inputs_incomplete"] = True
        # A line that could not be built leaves its category incomplete: counted with the open items before the totals,
        # the comparisons and the roll-up are made.
        failed = [n for n in built.needs_input if n.get("kind") == "calculation_line"]
        if failed:
            needs_input.extend(failed)
            built.needs_input = [n for n in built.needs_input if n.get("kind") != "calculation_line"]
            open_items = count_open()  # keeps the period-blocked counts (BE-15a)
        # BE-11b: each line's consolidated share, then the categories as the sum of those lines (``share_totals``). With
        # every share at 100 this changes nothing.
        locked_contract = "contractual" in locked
        before_shares = dict(categories)
        try:
            unapplied = share_totals.apply(categories, built, ref=self.reference)
        except Exception as exc:  # noqa: BLE001 - the shares must never take the recalculation down
            log.warning("consolidated shares failed: %s", type(exc).__name__)
            categories.clear()
            categories.update(before_shares)  # the pre-share totals, all of them, marked incomplete
            unapplied = [{
                "kind": "consolidated_share", "key": f"consolidated_share:apply:{source}", "category": source,
                "message": "The consolidated shares could not be applied to the totals, so they are not share-adjusted. "
                           "Try again, and report it if it persists."}
                for source in sorted(set(share_totals.ROLLUP_SOURCE.values()))]
        share_totals.drop_left_only(categories, built)
        unapplied += built.share_items
        unapplied += share_totals.certificate_items([] if locked_contract else inputs.certificates, built)
        if unapplied:
            needs_input.extend(unapplied)
            open_items = count_open()  # keeps the period-blocked counts (BE-15a)
        if period_blocked:  # BE-15a: nothing from the evidence is totalled; the lines above keep their records
            categories = {k: None for k in categories}
            for ln in [*built.lines, *built.unplaced]:
                ln["inputs_incomplete"] = True
                if isinstance(ln.get("flags"), list):  # the reason is the open item, not a per-bill period flag
                    ln["flags"] = [f for f in ln["flags"] if f != "no_reporting_period"]
        # Claire's Q2 (16 Dec): a recomputed figure that depends on an unaccepted Methodology choice (the GWP set, the
        # scope's emission factor source) is not shown. The lines were worked as before; what is served is empty.
        gate = methodology_gate.gate_of(gwp_choice, ef_choice)
        # Steam and heat have a category only once something was worked. One whose records were all held for want of
        # a source or a factor still has to wait, so that no scope total is served without it.
        for source_key in {c for c, _ in [*ef_problems, *no_factor]}:
            if source_key in ("purchased_steam", "purchased_heating") or (
                    source_key == "purchased_electricity" and self._ledger.held_lines):
                for side in ("location_based", "market_based"):
                    categories.setdefault(f"{source_key}_{side}", None)
        # a category holding a figure with no source (or no GWP) was not calculated: empty, never a part of a total
        unknown = {k for k, v in categories.items() if v is not None and methodology_gate.has_unknown(v.to_dict())}
        # Market-based with no residual mix factor is not a missing source: the category stays, with the
        # gases it could not work empty. It waits as a whole only when its location-based side does too.
        unknown -= {k for k in unknown if k.endswith("_market_based")
                    and k.replace("_market_based", "_location_based") not in unknown}
        gated = {k: gate.for_category(k) for k in categories if gate.for_category(k)}
        why_waits: dict[str, str] = {}
        # waiting for nothing on Methodology review: the source is accepted and has no factor
        lacking: set[str] = set()
        short = {c for c, _ in no_factor} - {c for c, _ in ef_problems}
        for name in categories:
            source_key = name.removesuffix("_location_based").removesuffix("_market_based")  # the problems' key
            whys = list(dict.fromkeys(w for problems in (ef_problems, no_factor)
                                      for (c, _), w in problems.items() if c == source_key))
            if not whys and not (name in unknown and name not in gated):
                continue
            code = methodology_gate.category_needs(name)[-1]
            if code != methodology_gate.GWP and code not in gate.missing:
                if name not in gated and source_key in short:
                    lacking.add(name)
                gated[name] = [c for c in (*gated.get(name, []), code)]
                if whys:
                    why_waits[name] = " ".join(whys)
        market_side = "purchased_electricity_market_based"
        unread_mix = (ef_choice.get("s2") or {}).get("residual_unread")
        if unread_mix and market_side in gated:  # nothing else on Scope 2 was read either: both are said
            asked = why_waits.get(market_side) or methodology_gate.message(gated[market_side], gate.unread)
            why_waits[market_side] = f"{asked} {unread_mix}"
        worked = {k for k in gated if categories[k] is not None}  # had evidence worked before the gate emptied it
        for name in gated:
            categories[name] = None
        totals = self._scope_totals(categories)
        for scope_name, names in SCOPE_CATEGORIES.items():
            if any(n in gated for n in names):  # a scope total never leaves out a category that waits
                totals[scope_name] = None
        incomplete = bool(needs_input or awaiting)
        not_in_scope = out_of_scope(engagement.get("settings"))
        response = {
            "engagement_id": engagement_id,
            "gwp_set": inputs.gwp_set if gwp_choice["supported"] else None,  # blocked: no set was used
            "gwp_row": gwp_choice["row"],
            # deprecated (Q5: one GWP set per engagement): always equal to gwp_set / gwp_row
            "gwp_refrigerant_set": inputs.gwp_set if gwp_choice["supported"] else None,
            "gwp_refrigerant_row": gwp_choice["row"],
            "gwp_info": gwp_choice.get("info", []),
            "gwp_horizon": gwp_choice["horizon"],
            "gwp_label": gwp_choice["label"],
            "gwp_source": gwp_choice["source"],
            "gwp_blocked": gwp_choice["message"],
            # BE-11e: the emission factor source of each scope (Methodology review; the default says why), and the
            # sources a line can be moved to
            "ef_sources": {"scopes": ef_choice, "options": [
                {"id": s, "label": ef_source.label_of(s), "edition": ef_source.SHORT_EDITION.get(s, "")}  # edition: deprecated
                for s in self._ef_source_options(ef_choice)],
                # an accepted source that is listed but not loaded yet, in plain words (never used for a number)
                "open_items": ef_source.not_loaded_items(ef_choice)
                + ef_source.not_taken_items(ef_choice)},
            # R-3: the sources the numbers were actually calculated on, per scope and per category
            "ef_sources_used": ef_sources_used.build(categories, {
                **ef_used, "stationary_combustion": stationary_source_ids}),
            "period_blocked": period_blocked,
            "reporting_period": {"start": period[0].isoformat() if period[0] else None,
                                 "end": period[1].isoformat() if period[1] else None},
            "categories": {k: (v.to_dict() if v is not None else None) for k, v in categories.items()},
            "scope_totals": totals,
            # BE-11b: the category and scope totals add up the lines after their consolidated share; the approach the
            # shares follow (null: none confirmed in Methodology review, so Setup's shares)
            "share_basis": "share_adjusted",
            "consolidation_approach": (inputs.consolidation_basis or {}).get("approach"),
            "tolerance_pct": tolerance,
            "comparisons": self._comparisons(inputs, totals, categories, incomplete, tolerance, not_in_scope),
            "needs_input": needs_input,
            "facility_labels": self._labels,  # facility id -> what its figures are shown under
            "awaiting_review": awaiting,
            **({"fuel_type_notes": notes} if (notes := self._fuel_type_notes()) else {}),  # B-11: only when there are any
            # MVP-437: only when shares are still typed in Setup (deprecated, never read): a plain notice, no figure moves
            **({"notices": [{"kind": "setup_shares_not_used", "level": "info", "message": SETUP_SHARES_NOTICE}]}
               if inputs.consolidated_shares else {}),
            # BE-11k: bills wholly outside the reporting period that count because the user accepted them. An open
            # item to look at, never a reason for a category to read incomplete: the user decides.
            "outside_period_items": self._outside_period_items(period),
            "excluded": set_aside + not_counted + left_out.pop("excluded"),
            "not_recalculated": ["Scope 1 fugitive sources other than refrigerants and fire suppression",
                                 "Scope 1 process sources", "Scope 2 cooling"],
            # Documents counted in the totals: every document whose records fed the recalculation, reviewed or not.
            "documents_considered": len({r.document_id for r in [*records, *(c.record for c in held_back)]
                                         if not self._nowhere(r)}),
            # Accepted values whose documents are not on a calculation line: counted nowhere (see above).
            "uncounted_values": left_out,
            # Of those, the fully reviewed documents: nothing open on any record (see _documents_reviewed).
            # A partly reviewed document is not counted here, although its reviewed records feed the totals.
            "documents_reviewed": self._documents_reviewed([r for r in records if not self._nowhere(r)], needs_input,
                                                           awaiting + self._from_line_open()),
            # Missing months, duplicates, overlapping and cross-year bills (formula library Q-001..Q-005).
            # Over every document that exists, placed or not: a bill not on a line yet is not a missing month.
            "quality_checks": findings,
            "rollup": rollup.build_rollup(categories, open_items=open_items, absent=inputs.absent_sources,
                                          reported=inputs.reported, reported_units=inputs.reported_units,
                                          out_of_scope=not_in_scope, tolerance=tolerance, gwp_set=inputs.gwp_set,
                                          ref=self.reference),
        }
        if locked and filing is not None:  # BE-14: a locked category's lines stay, as stubs with no figures
            built.lines.extend(category_lock.locked_line_stubs(filing.known.values(), locked, locked_documents))
            order = {name: i for i, (name, _, _) in enumerate(cl.CATEGORIES)}
            # stable: the builder's order of the other lines is kept; stubs fall into their category's place
            built.lines.sort(key=lambda ln: order.get(ln["category"], 99))
        share_totals.null_unmapped(built)  # BE-11b: a facility with no entity yet shows no share-adjusted figure
        vehicle_data.blank_unknown([*built.lines, *built.unplaced])  # PRO-97: no vehicle data, no CH4 or N2O
        vehicle_data.blank_totals(response, categories)
        response["methodology_gate"] = {**gate.to_dict(), "categories": {
            k: {"reason": rollup.NO_FACTOR if k in lacking else methodology_gate.REASON,
                "awaiting": [] if k in lacking else v, "message": why_waits.get(k) or methodology_gate.message(v, gate.unread)}
            for k, v in gated.items()}}
        if gated:
            self._gate_response(response, gated, why_waits, lacking)
            self._mark_awaiting_methodology(response, gated, worked, [*built.lines, *built.unplaced], why_waits,
                                            lacking)
        for plain in [*built.lines, *built.unplaced]:  # Q2 and finding 2: no recomputed figure that waits, no 0 for none
            methodology_gate.mask_line(plain, gate)
            company_side.mark_line(plain, company_sides.get(str(plain.get("key"))) if plain.get("key") else None)
        if period_blocked:  # no comparison is judged; no final output reads "within tolerance"; no figure is a 0
            response["status"] = "reporting_period_missing"
            for item in response["comparisons"]:
                if item["status"] != "not_in_scope":
                    item["status"], item["inputs_incomplete"] = "not_recalculated", True
            for output in response["rollup"]["final_outputs"]:
                if output["status"] != "not_in_scope":
                    output["status"], output["reason"] = "incomplete", "reporting_period_missing"
                    output["recalculated"] = output["difference"] = output["difference_pct"] = None
                    output["within_threshold"] = None
                    if "candidates" in output:
                        output["candidates"] = {k: None for k in output["candidates"]}
            for node in response["rollup"]["nodes"].values():
                node["co2e_t"], node["status"], node["lower_bound"] = None, "incomplete", False
                if "mass_t" in node:
                    node["mass_t"] = None
                if isinstance(node.get("gases"), dict):
                    node["gases"] = {g: {k: None for k in v} if isinstance(v, dict) else None
                                     for g, v in node["gases"].items()}
        # R-6 (M11): every scope total and the inventory totals say whether they include categories counted as 0.
        # Additive; no figure or status changes.
        zero_flags = rollup.counted_as_zero_by_total(response["rollup"]["nodes"], response["rollup"]["categories"])
        response["totals_counted_as_zero"] = zero_flags
        for name, part in response["scope_totals"].items():
            if part is not None and name in zero_flags:
                part.update(zero_flags[name])
        response.update(calculation_lines=built.lines, calculation_unplaced=built.unplaced,
                        calculation_line_inputs=built.inputs)
        if events:
            response["calculation_line_decisions"] = self._line_decision_report(events, built)
        if locked_events:
            response.setdefault("calculation_line_decisions", {"lines_with_decisions": 0, "not_applied": [],
                                                               "orphaned": []})["held_by_lock"] = len(locked_events)
        partly = self._partly_read(engagement_id, reads, decisions, records, filing, contributed, reported_sources)
        partly_read.annotate(response, *partly)  # C-1: marks only, no number
        if locked:
            category_lock.annotate(response, locked)
        else:  # every line says whether its category is locked
            for plain in [*built.lines, *built.unplaced]:
                plain["locked"] = False
        # Problems with the company's own figures never change a recalculated number or its status.
        open_inputs = [*needs_input, *built.needs_input]
        response["needs_input"] = open_inputs
        response["reported_sources"] = reported_sources
        response["reported_only"] = reported_only
        for item in response["comparisons"] + (response["rollup"].get("final_outputs") or []):
            if item.get("key") in reported_sources:
                item["reported_source"] = reported_sources[item["key"]]
        return methodology_gate.emptied(response)  # a figure with no source or GWP is null wherever it sits

    def _count_line_decisions(self, categories: dict[str, calc.CategoryResult | None],
                              built: recalculation_lines.Built, tolerance: float,
                              electricity: list[calc.FacilityElectricity], certificates: list[calc.Certificate]
                              ) -> None:
        """``line_totals.apply``, all or nothing: if it fails, the categories and lines are as calculated and every
        decision that would change a number is reported as not applied."""

        # Only the decided lines are written (and the categories replaced, never changed): those are all to keep.
        kept_categories = dict(categories)
        kept_lines = {id(item.line): copy.deepcopy(item.line) for item in built.decided}
        try:
            line_totals.apply(categories, built.decided, built.lines, built.unplaced, ref=self.reference,
                              tolerance=tolerance, electricity=electricity, certificates=certificates)
        except Exception as exc:  # noqa: BLE001 - a decision must never take the totals down
            log.warning("line decisions could not be counted: %s", type(exc).__name__)
            categories.clear()
            categories.update(kept_categories)
            built.lines[:] = [kept_lines.get(id(line), line) for line in built.lines]
            for item in built.decided:
                line_totals.refuse(kept_lines[id(item.line)], item.decided.default, "could_not_count",
                                   "Not applied: the decision could not be counted in the totals. Try again, "
                                   "and report it if it persists.")

    @staticmethod
    def _line_decision_report(events: list[Mapping[str, Any]], built: recalculation_lines.Built) -> dict[str, Any]:
        """What happened to the reviewer's decisions on calculation lines: how many lines they changed, those not
        applied (with why), and those on a line that no longer exists (deleted or renamed: kept, never applied)."""

        keys = {str(line["key"]) for line in built.lines if line.get("key") is not None}
        orphaned = [{"line_key": e["line_key"], "target": e.get("target"), "id": e.get("target_id"),
                     "side": e.get("side"), "status": ((e.get("record") or {}).get("decision") or {}).get("status")}
                    for e in events if str(e["line_key"]) not in keys]
        not_applied = [{"line_key": line["key"], **item} for line in built.lines
                       for item in (line.get("decisions") or {}).get("not_applied", [])]
        applied = sum(1 for line in built.lines if (line.get("decisions") or {}).get("applied"))
        return {"lines_with_decisions": applied, "not_applied": not_applied,
                "orphaned": sorted(orphaned, key=lambda o: (str(o["line_key"]), str(o["target"]), str(o["id"])))}

    def _document_figures(self, engagement_id: str, can_see: Callable[[dict], bool],
                          decisions: dict[str, dict[str, Any]],
                          reads: DocumentReads | None = None) -> list[reported_totals.DocumentFigure]:
        """The accepted or corrected reported figures of the engagement's company summary documents (a document
        the reviewer set aside is left out). Only a reviewer's decision makes a figure count."""

        superseded = superseded_ids(decisions)
        found: list[reported_totals.DocumentFigure] = []
        for read in reads or self._reads(engagement_id, can_see):
            document, results = read.document, read.results
            document_id = str(document.get("document_id"))
            if set_aside_reason(decisions, document_id, superseded) is not None:
                continue
            if not results or str(results[-1].get("canonical_type_id") or "") not in reported_totals.REPORTED_TYPES:
                continue
            items = results[-1].get("items") or []
            reviews = reviews_for_latest_type(results, read.reviews)
            resolved_all = resolve_decisions(items, reviews)
            doc_year = reported_totals.document_year(items, [r.decision for r in resolved_all])
            for item, resolved in zip(items, resolved_all):
                figure = reported_totals.figure_of(item, resolved.decision, document, doc_year)
                if figure is not None:
                    found.append(figure)
        return found

    def _off_line_questions(self, records: list[ReviewedRecord], inputs: RecalculationInputs,
                            period: tuple[date | None, date | None]
                            ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """What the records that are on no line would ask or await if they counted: the questions that
        name their document, and the fuel choices. Their numbers are discarded."""

        if not records:
            return [], []
        kept = self._ledger
        self._ledger = Ledger()
        needs: list[dict[str, Any]] = []
        wait: list[dict[str, Any]] = []
        try:
            for source, build in (
                ("stationary_combustion", lambda: self._stationary(records, inputs, period, needs, wait)),
                ("mobile_combustion", lambda: self._mobile(records, inputs, period, needs, wait)),
                ("purchased_electricity", lambda: self._electricity(records, inputs, period, needs, wait, {}, {})),
                ("fugitive_refrigerants", lambda: self._refrigerants(records, inputs, period, needs, wait, [])),
            ):
                asked, waiting = len(needs), len(wait)
                build()
                for item in needs[asked:] + wait[waiting:]:
                    item.setdefault("category", source)
            asked, waiting = len(needs), len(wait)
            self._thermal(records, inputs, period, needs, wait, [], {})
            for item in needs[asked:] + wait[waiting:]:
                item.setdefault("category", "purchased_steam")
        finally:
            self._ledger = kept
        return [n for n in needs if n["kind"] == "fuel_choice" or n.get("document_id")], wait

    def _uncounted_values(self, records: list[ReviewedRecord], filing: recalculation_lines.Filing | None,
                          decisions: dict[str, dict[str, Any]], inputs: RecalculationInputs,
                          period: tuple[date | None, date | None]) -> dict[str, Any]:
        """Accepted records whose document is not on a calculation line, with why, per document.

        A record counts here when it has an accepted value, whatever its dates (BE-11k). ``by_category`` / ``excluded`` feed the open items and the left-out list."""

        group_count: dict[str, int] = {}
        for _, group in cl.vehicle_group_anchors(inputs.vehicle_groups):
            fuel = str(group.get("fuel", "")).strip().lower()
            group_count[fuel] = group_count.get(fuel, 0) + 1
        entries: dict[tuple[str, str], dict[str, Any]] = {}
        by_category: Counter[tuple[str, str]] = Counter()
        types: dict[str, str] = {}
        general_documents: dict[tuple[str, str], set[str]] = {}
        for record in records:
            if cl.tally([record])["accepted"] == 0:
                continue
            reason = self._off_line_reason(record, filing, decisions, group_count)
            slot = filing.slot_of.get(id(record)) if filing is not None else None
            folder = slot.target if slot is not None and slot.target in cl.GENERAL_TARGETS else None
            entry = entries.setdefault((record.document_id, reason), {
                "document_id": record.document_id, "file_name": record.file_name or record.document_id,
                "reason": reason, "accepted_records": 0})
            entry["accepted_records"] += 1
            types.setdefault(record.document_id, record.canonical_type_id)
            if folder is not None and reason == "not_on_a_line":  # the folder it sits in, not the document's type
                source = str(GENERAL_SOURCE.get(folder.removesuffix(cl.GENERAL_SUFFIX)))
                by_category[(source, "in_general")] += 1
                general_documents.setdefault((source, "in_general"), set()).add(
                    str(record.file_name or record.document_id))
                continue
            category = str(rollup_category(record.canonical_type_id, record.best("energy_type")))
            by_category[(category, reason)] += 1
            if reason == "facility_not_in_setup":  # the message names it as the bill does ("": it gives no name)
                name = " ".join(_text_of(record.for_placement("facility_name")).split())
                known = general_documents.setdefault((category, reason), set())
                if name.casefold() not in {n.casefold() for n in known}:
                    known.add(name)
            if reason == ROW_NAMES_OTHER_FACILITY:  # the message names the facility the rows point at
                named = place_on_facility(self._facilities, decisions, record.document_id, record, self._company).row_names
                if named is not None:
                    general_documents.setdefault((category, reason), set()).add(str(named.get("name")))
        documents = sorted(entries.values(), key=lambda d: (str(d["file_name"]).casefold(), d["document_id"], d["reason"]))
        listed = {d["document_id"]: d for d in documents}
        return {
            "accepted_records": sum(d["accepted_records"] for d in documents), "documents": documents,
            "by_category": dict(by_category),
            "general_documents": {k: sorted(v, key=str.casefold) for k, v in general_documents.items()},
            "excluded": [{"document_id": doc, "record": d["file_name"], "canonical_type_id": types[doc], "period": "",
                          "reason": "not_on_a_calculation_line"} for doc, d in listed.items()],
        }

    def _off_line_reason(self, record: ReviewedRecord, filing: recalculation_lines.Filing | None,
                         decisions: dict[str, dict[str, Any]], group_count: dict[str, int]) -> str:
        """Why a record is on no line: filed there by a reviewer, no vehicle group, a fuel several vehicle groups
        share, no Setup facility, or no line for it yet (its fuel or gas is not settled)."""

        place = filing.placements.get(id(record)) if filing is not None else None
        if filing is not None and record.document_id in filing.awaiting_reread:
            return "awaiting_reread"
        if place is None or (decisions.get(record.document_id) or {}).get("placements"):
            return "not_on_a_line"
        if place.anchor_kind == "vehicle_group" and place.level2 and place.anchor_id is None:
            return ("fuel_shared_by_vehicle_groups" if group_count.get(str(place.level2_label).lower(), 0) > 1
                    else "no_vehicle_group")
        if place.anchor_kind == "facility" and place.level2 and place.anchor_id is None:
            return self._why_no_facility(record, decisions)
        if not place.level2 or not place.anchor_kind:
            return "no_calculation_line"
        return "not_on_a_line"

    def _why_no_facility(self, record: ReviewedRecord, decisions: dict[str, dict[str, Any]]) -> str:
        """No facility was chosen for the record: its number is on several facilities, the name or address
        matches several, Claude only suggested one, or nothing in the document matches a Setup facility."""

        found = place_on_facility(self._facilities, decisions, record.document_id, record, self._company)
        if found.row_names is not None:
            return ROW_NAMES_OTHER_FACILITY
        if record.facility_lines_disagree:
            return LINES_DISAGREE
        if found.ambiguous:
            return "identifier_on_several_facilities" if found.note else "facility_ambiguous"
        suggestion = self._suggested_facilities.get(record.document_id)
        names_a_place = any(
            _text_of(record.for_placement(name)) for name in ("facility_name", "service_address"))
        if (suggestion and not names_a_place and str(suggestion.get("facility_id") or "") in
                {str(f.get("facilityId")) for f in self._facilities} and str(suggestion.get("quote") or "").strip()):
            return "facility_suggested_not_confirmed"
        if not names_a_place and any(f.taken_out for n, f in record.fields.items() if n in NAME_FIELDS):
            return "not_on_a_line"  # its facility line was deleted: there is no facility to add
        return "facility_not_in_setup"

    @staticmethod
    def _gwp_choice(engagement: dict[str, Any]) -> GwpChoice:
        """The GWP set of the Methodology review (every caller attaches it as ``methodology_gwp``: see
        methodology_gwp.attach_choice). Never read from settings: the old input is gone. A caller that
        attaches none has no set."""

        attached = engagement.get("methodology_gwp")
        return attached if attached is not None else no_choice()

    def _from_line_open(self) -> list[dict[str, Any]]:
        """B-11: a document with a record whose fuel type came from its line is not "fully reviewed": a person has not
        accepted that fuel type, so it counts with the documents that still have something to look at."""

        return [{"document_id": r.document_id} for r, v in self.__dict__.get("_fuel_views", {}).values()
                if v.line_key is not None]

    @staticmethod
    def _documents_reviewed(records: list[ReviewedRecord], needs_input: list[dict[str, Any]],
                            awaiting: list[dict[str, Any]]) -> int:
        """Fully reviewed documents: those in the recalculation with nothing open on any record.

        A document counts only when every one of its records is clear: no value awaiting
        review, and no question about one of its records (a reviewed amount that is not a
        usable number, an energy type that is not steam, hot water or chilled water, a
        refrigerant record that does not add up). Those items name their document_id.

        The rule is per document, not per record. A partly reviewed document (one record
        awaiting review among reviewed ones) is not counted, although its reviewed records
        already feed the totals; the interface counts it with the documents whose values
        await review, so the two counts never overlap. That is why the interface and the
        export call this number "fully reviewed".

        Engagement-level questions (eGRID subregion, EPA fuel, refrigerant GWP, steam heat
        content, vehicle groups) ask for the engagement's inputs, not about a document's
        values, and name no document, so they do not un-review one.
        """

        open_documents = {str(item["document_id"]) for item in awaiting + needs_input if item.get("document_id")}
        return len({r.document_id for r in records} - open_documents)

    @staticmethod
    def _apply_decisions(records: list[ReviewedRecord], decisions: dict[str, dict[str, Any]]
                         ) -> tuple[list[ReviewedRecord], list[dict[str, Any]]]:
        """Leave out documents the reviewer withdrew, marked as a duplicate, or replaced
        with a superseding one; list them (once per document) with the reason."""

        superseded = superseded_ids(decisions)
        keep: list[ReviewedRecord] = []
        set_aside: dict[str, dict[str, Any]] = {}
        for record in records:
            reason = set_aside_reason(decisions, record.document_id, superseded)
            if reason is None:
                keep.append(record)
                continue
            set_aside.setdefault(record.document_id, {
                "document_id": record.document_id, "record": record.file_name or record.document_id,
                "canonical_type_id": record.canonical_type_id, "period": "", "reason": reason})
        return keep, list(set_aside.values())

    # =================================================================================
    # Scope 1 stationary
    # =================================================================================
    def _fuel_choice(self, kind: str, code: str, quantity_unit: str | None, inputs: RecalculationInputs,
                     needs_input: list[dict[str, Any]]) -> tuple[str | None, list[str]]:
        """EPA fuel name for an extracted fuel code, or None with a needs_input entry."""

        name, flags = resolve_fuel_name(self.reference, kind, code, quantity_unit, inputs.fuel_choices)
        if name is not None:
            return name, flags
        key = f"{kind}:{code}"
        if not any(item.get("key") == key for item in needs_input):
            needs_input.append({
                "kind": "fuel_choice", "key": key,
                "message": f"Choose the EPA fuel for '{code.replace('_', ' ')}' ({kind} combustion).",
                "options": self._fuel_options(kind, code),
            })
        return None, []

    def _fuel_options(self, kind: str, code: str) -> list[str]:
        ref = self.reference
        if kind == "mobile":
            return [r["fuel_type"] for r in ref.data["mobile_co2"]]
        rows = ref.data["stationary_combustion"]
        family = {
            "fuel_oil": lambda r: "Fuel Oil" in r["fuel_type"],
            "coal": lambda r: r["category"] == "Coal and Coke",
            "biomass": lambda r: str(r["category"]).startswith("Biomass Fuels - Solid"),
            "biogas": lambda r: str(r["category"]).startswith("Biomass Fuels - Gaseous"),
            "biodiesel": lambda r: r["fuel_type"].startswith("Biodiesel"),
            "propane": lambda r: r["fuel_type"].startswith("Propane"),
        }.get(code)
        options = [r["fuel_type"] for r in rows if family(r)] if family else []
        return options or [r["fuel_type"] for r in rows]

    def _quantity(self, record: ReviewedRecord, thermal: bool = False
                  ) -> tuple[float, str] | None:
        """The accepted quantity exactly as accepted (it may be negative: a credit or a correction), with its
        canonical unit; None when it is not a number or has no unit. ``thermal`` also reads the district energy
        units (kBtu, ton-hours, Mlb of steam). Only an accepted value counts: the unit is the accepted
        quantity's own or an accepted ``activity_unit``, never one nobody accepted."""

        number = _number(record.reviewed("activity_quantity"))
        unit_text = record.unit_of("activity_quantity") or record.reviewed("activity_unit")
        if number is None or not unit_text:
            return None
        unit = fuel_units.canonical_unit(str(unit_text), thermal) or fuel_units.find_unit(str(unit_text), thermal)
        if unit is None:
            return None
        return number, unit

    def _outside_period_items(self, period: tuple[date | None, date | None]) -> list[dict[str, Any]]:
        """One item per counted record whose service period lies wholly outside the reporting period."""

        out: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for c in self._ledger.contributions:
            if not c.in_total or not c.outside_period or (c.record.document_id, c.record.label) in seen \
                    or self._nowhere(c.record):
                continue
            seen.add((c.record.document_id, c.record.label))
            bound = c.period_boundary or {}
            out.append({
                "kind": "outside_reporting_period", "key": f"outside_reporting_period:{c.record.label}",
                "document_id": c.record.document_id, "record": c.record.label,
                "canonical_type_id": c.record.canonical_type_id, "counted": True,
                "period": f"{bound.get('service_start')} to {bound.get('service_end')}",
                "reporting_period": {"start": bound.get("reporting_start"), "end": bound.get("reporting_end")},
                "message": f"{c.record.label}: its service period ({bound.get('service_start')} to "
                           f"{bound.get('service_end')}) is outside the reporting period. It is counted because "
                           "you accepted it. Check that it belongs to this engagement."})
        return out

    def _lines_without_figure(self, records: list[ReviewedRecord], placed: list[ReviewedRecord],
                              inputs: RecalculationInputs, period: tuple[date | None, date | None],
                              filing: recalculation_lines.Filing, settings: dict[str, Any],
                              decisions: dict[str, dict[str, Any]],
                              line_decisions: Iterable[Mapping[str, Any]] | None, locked: frozenset[str]
                              ) -> tuple[set[str], list[Contribution]]:
        """The calculation lines (fuel x facility, vehicle group, electricity x facility) whose accepted records give
        no figure, and their contributions: a part of the line (a site's electricity, a fuel and unit) nets below 0, or
        no part is above 0. A part at exactly 0 beside others counts 0 and takes nothing from them. Judged per line: a
        credit never offsets another line. Also the lines
        a reviewer's stored decisions bring to 0 or below. The categories are worked on a scratch ledger here and the
        numbers thrown away, as ``_off_line_questions`` does."""

        kept = self._ledger
        self._ledger = Ledger()
        try:
            scratch_needs: list[dict[str, Any]] = []
            scratch_wait: list[dict[str, Any]] = []
            self._stationary(records, inputs, period, scratch_needs, scratch_wait)
            self._mobile(records, inputs, period, scratch_needs, scratch_wait)
            self._electricity(records, inputs, period, scratch_needs, scratch_wait, {}, {})
            contributions = list(self._ledger.contributions)
            holds: dict[str, set[bool]] = {}
            nets: dict[tuple[str, tuple[str, ...]], float] = {}
            gross: dict[tuple[str, tuple[str, ...]], float] = {}
            keys: dict[int, str] = {}
            for c in contributions:
                line = recalculation_lines.line_for(filing.known, filing.slot_of, c)
                if line is not None and not c.aside and cl.spans_facilities(line):
                    holds.setdefault(line.key, set()).add(self._nowhere(c.record))
                # G1: a record that could not be calculated nets nothing. A left-out credit stays on its line, listed.
                if line is None or not (c.in_total or c.aside):
                    continue
                keys[id(c)] = line.key
                if c.family == "electricity":
                    amount = c.counted / 1000 if c.unit == "kWh" else c.counted
                else:
                    amount = fuel_units.convert_exact(c.counted, c.unit, c.sub[1])
                if self._nowhere(c.record):  # of a site left out: in no sum, so it neither hides nor makes a figure
                    continue
                nets[(line.key, c.sub)] = nets.get((line.key, c.sub), 0.0) + amount
                gross[(line.key, c.sub)] = gross.get((line.key, c.sub), 0.0) + abs(amount)
            parts_of: dict[str, list[float]] = {}
            for (key, part), net in nets.items():
                parts_of.setdefault(key, []).append(recalculation_lines.netted(net, gross[(key, part)]))
            bad = {key for key, parts in parts_of.items() if min(parts) < 0 or max(parts) <= 0}
            events = [e for e in line_decisions or [] if isinstance(e, Mapping) and e.get("line_key") is not None
                      and category_lock.category_of_target(str(e["line_key"])) not in locked]
            if events:  # decisions stored earlier may bring a line to 0 or below, too
                by_line: dict[str, dict[str, dict[str, Any]]] = {}
                for event in events:
                    by_line.setdefault(str(event["line_key"]), {})[str(event.get("stream"))] = event.get("record") or {}
                for key, streams in by_line.items():
                    if len(holds.get(key, ())) == 2:
                        # the probe's lines hold no bills of sites left out, and beside one a typed total is not applied
                        by_line[key] = {s: r for s, r in streams.items()
                                        if calc_parts.plain(calc_parts.split(s)[1])[0] != "activity.total"}
                try:
                    self._ledger.contributions = [c for c in contributions if not self._nowhere(c.record)]
                    probe = recalculation_lines.build(
                        self.reference, self._ledger, [r for r in placed if not self._nowhere(r)], inputs, settings,
                        decisions, materiality_tolerance(settings),
                        {}, self._facilities, self._company, filing, False, by_line, None)
                    figures = {str(item.line["key"]): item.figures.activity_total for item in probe.decided
                               if item.family in ("stationary", "mobile", "electricity") and item.line.get("key")
                               # PRO-97: a Setup group's line can be worked with no record or decision of its own
                               and not (item.family == "mobile" and str(item.line["key"]) not in by_line)}
                    # decisions decide: a line they bring above 0 has its figure back, one they bring to 0 or below
                    # loses it
                    bad = {key for key in bad if figures.get(key, 0.0) <= 0} | {
                        key for key, total in figures.items() if total <= 0}
                except Exception as exc:  # noqa: BLE001 - the probe must never take the recalculation down
                    log.warning("line decisions could not be probed: %s", type(exc).__name__)
            held = [c for c in contributions if keys.get(id(c)) in bad]
            return bad, held
        finally:
            self._ledger = kept

    @staticmethod
    def _no_figure_items(filing: recalculation_lines.Filing, keys: set[str], held: list[Contribution]
                         ) -> list[dict[str, Any]]:
        """One open item per line with no figure (its category reads incomplete)."""

        category = {"stationary": "stationary_combustion", "mobile": "mobile_combustion",
                    "electricity": "purchased_electricity"}
        family_of: dict[str, str] = {}
        for c in held:
            found = recalculation_lines.line_for(filing.known, filing.slot_of, c)
            if found is not None:
                family_of[found.key] = c.family
        out = []
        for key in sorted(keys):
            line = filing.known.get(key)
            family = family_of.get(key)
            if line is None or family not in category:
                continue
            out.append({"kind": "negative_activity_total", "key": key, "category": category[family],
                        "message": f"{line.level2_label}, {line.label}: the accepted records add up to 0 or less, so "
                                   "this line shows no figure and counts in no total. Check the credits and "
                                   "corrections among them."})
        return out

    @staticmethod
    def _no_net_activity(total: float, what: str, key: str, category: str,
                         needs_input: list[dict[str, Any]]) -> bool:
        """True (with an open item and no figure) when the credits and corrections on ``what`` leave its net
        activity at 0 or below (BE-11k). A negative record counts with its sign; a total that is not above 0 has
        no emission to show, and the rest of the recalculation goes on."""

        if total > 0:
            return False
        needs_input.append({"kind": "negative_activity_total", "key": key, "category": category,
                            "message": f"{what}: the accepted records add up to {total:g} or less, so there is "
                                       "no figure to show. Check the credits and corrections among them."})
        return True

    def _fuel_type(self, record: ReviewedRecord) -> line_fuel.FuelType:
        """B-11: the record's fuel type for the calculation (``line_fuel.fuel_type_of``), worked out once per record.
        The one place that decides whether a record waits on its fuel type."""

        views: dict[int, tuple[ReviewedRecord, line_fuel.FuelType]] = self.__dict__.setdefault("_fuel_views", {})
        found = views.get(id(record))
        if found is None:
            filing = getattr(self, "_filing", None)
            slot = filing.slot_of.get(id(record)) if filing is not None else None
            line = filing.known.get(slot.target) if filing is not None and slot is not None else None
            found = (record, line_fuel.fuel_type_of(record, line, self.reference,
                                                    getattr(self, "_fuel_choices", None) or {},
                                                    self._placed_by_person(record, filing, slot)))
            views[id(record)] = found
        return found[1]

    def _placed_by_person(self, record: ReviewedRecord, filing: Any, slot: Any) -> dict[str, Any] | None:
        """B-11: the stored note of the move by which a person put this record on its line, or None when the system
        placed it (the line the record's own reading chooses). A person's move is the document decision's
        ``placements`` chain putting the record on another line than the one the system chose."""

        if filing is None or slot is None:
            return None
        default = filing.placements.get(id(record))
        decision = (getattr(self, "_decisions", None) or {}).get(record.document_id) or {}
        if default is None or not decision.get("placements"):
            return None
        notes = decision.get("placedOn")
        note = notes.get(slot.target) if isinstance(notes, dict) else None
        note = note if isinstance(note, dict) else None
        if "origin" in decision:  # a file saved from a request reply: a person only when the save recorded it
            return note
        if default.line_key == slot.target and not (note and note.get("picked")):
            return None
        return note if note is not None else {}

    def _fuel_flags(self, record: ReviewedRecord, flags: list[str]) -> list[str]:
        """B-11: the record's flags with ``fuel_type_from_line`` (its fuel came from the line a person placed it on, not
        from an accepted value) and ``fuel_type_differs_from_line``, where they apply."""

        view = self._fuel_type(record)
        return [*flags, *([line_fuel.FROM_LINE_FLAG] if view.line_key is not None else []),
                *([line_fuel.DIFFERS_FLAG] if view.differs else [])]

    def _fuel_type_notes(self) -> list[dict[str, Any]]:
        """B-11: the records whose fuel type came from their line, or that name another fuel than their line's."""

        out: list[dict[str, Any]] = []
        for record, view in self.__dict__.get("_fuel_views", {}).values():
            if view.line_key is None and not view.differs:
                continue
            out.append({"document_id": record.document_id, "record": record.label,
                        "source": "line" if view.line_key is not None else "document",
                        "line_key": view.line_key or self._line_of(record), "line_fuel": view.line_fuel,
                        "differs": view.differs, "decided": view.decided, "own_value": view.own,
                        "placed_by": view.placed_by, "placed_at": view.placed_at})
        return sorted(out, key=lambda n: (n["document_id"], n["record"]))

    def _require_reviewed(self, record: ReviewedRecord, names: tuple[str, ...], awaiting: list[dict[str, Any]]
                          ) -> bool:
        fuel = self._fuel_type(record) if line_fuel.FIELD in names else None
        decided = fuel is not None and fuel.decided
        missing = [n for n in names if n in record.fields and record.fields[n].status not in REVIEWED
                   and not (n == line_fuel.FIELD and decided)]
        absent = [n for n in names if n not in record.fields and not (n == line_fuel.FIELD and decided)]
        missing += record.unaccepted_period_fields()  # E6: a service period nobody has accepted holds the record back
        if record.has_alternate and "activity_quantity" in missing:
            # E7: a bill with two quantities that waits for the one that counts names the choice that is open
            other, basis = record.fields["alternate_quantity"], record.fields.get("quantity_basis")
            if other.status not in (*REVIEWED, "rejected"):
                missing.append("alternate_quantity")
            if basis is not None and basis.status not in REVIEWED:
                missing.append("quantity_basis")
        if missing or absent:
            item = {"document_id": record.document_id, "record": record.label,
                    "canonical_type_id": record.canonical_type_id,
                    "fields": missing + absent}
            if fuel is not None and fuel.differs and not decided:
                item["flags"] = [line_fuel.DIFFERS_FLAG]
            awaiting.append(item)
            return False
        return True

    @staticmethod
    def _pin_of_record(filing: recalculation_lines.Filing | None,
                       overrides: Mapping[str, str]) -> Callable[[ReviewedRecord], str | None]:
        """The source a reviewer picked on the line a record is filed on, or None."""

        def of(record: ReviewedRecord) -> str | None:
            slot = filing.slot_of.get(id(record)) if filing is not None else None
            return overrides.get(str(getattr(slot, "target", "")))

        return of

    def _one_source(self, sources: set[str], source_key: str, facility: str) -> str:
        """The one source a facility's bills are calculated on. Lines of one facility picked differently: none, and why
        (a source that is missing for another reason already said so)."""

        if len(sources) == 1:
            return next(iter(sources))
        if ef_source.NO_SOURCE not in sources:
            self._ef_problems[(source_key, facility)] = (
                f"{facility}: its bills are on lines that use different emission factor sources. "
                "Pick the same source on each.")
        return ef_source.NO_SOURCE

    def _share_of_nothing(self, contributions: list[Contribution], inputs: RecalculationInputs) -> bool:
        """Every record sits at a facility with a 0% share: a factor missing for them takes nothing from any total, so
        it holds none back."""

        filing = getattr(self, "_filing", None)
        names = {facility_anchor_id(f): f.get("name") for f in self._facilities}
        for part in contributions:
            line = recalculation_lines.line_for(filing.known, filing.slot_of, part) if filing is not None else None
            if self._nowhere(part.record):
                continue
            if line is not None and line.anchor_kind != "facility":
                return False  # counted on a vehicle group's line, in full, whatever facility the record names
            anchor = line.anchor_id if line is not None else None
            if anchor is None:
                setup = self._setup_facility(part.record)
                anchor = facility_anchor_id(setup) if setup else None
            if anchor is None:
                return False
            share = consolidation_basis.resolve(inputs.consolidation_basis, names.get(anchor), anchor)
            if share.unmapped or share.pct != 0.0:
                return False
        return bool(contributions)

    def _note_no_factor(self, source_key: str, fuel: str, entry: dict[str, Any], exc: Exception,
                        inputs: RecalculationInputs) -> None:
        """A fuel the source has no factor for: its category has no total. Any other failure keeps today's behaviour."""

        if isinstance(exc, EmissionFactorNotFoundError) and not self._share_of_nothing(entry.get("ledger", []), inputs):
            self._no_factor[(source_key, fuel)] = (_unusable_message(fuel, entry, exc) if entry["documents"]
                                                   else f"{fuel}. {str(exc).rstrip('.')}.")

    def _source_for(self, record: ReviewedRecord, family: str, category: str,
                    inputs: RecalculationInputs) -> str:
        """The source a record is calculated on (``NO_SOURCE``: none, and why is noted for its line)."""

        pin_of = getattr(self, "_pin_of", None)
        source, _, why = ef_source.line_source(inputs.ef_choice, family, pin_of(record) if pin_of else None)
        if why:
            self._ef_problems[(category, str(self._line_of(record)))] = why
        return source

    def _stationary(self, records: list[ReviewedRecord], inputs: RecalculationInputs,
                    period: tuple[date | None, date | None], needs_input: list[dict[str, Any]],
                    awaiting: list[dict[str, Any]]) -> calc.CategoryResult | None:
        totals: dict[tuple[str, str, str, float | None], dict[str, Any]] = {}
        # each reviewed record's part first, then the heat content of each line (C6: a line's accepted bill heat contents
        # need all the line's records), then the groups, in the order the records came
        pending: list[tuple[ReviewedRecord, str, str, str, float, str, str | None, list[str], Contribution]] = []
        for record in (r for r in records if r.canonical_type_id == STATIONARY):
            if not self._require_reviewed(record, ("fuel_type", "activity_quantity"), awaiting):
                continue
            flag = _period_flag(record.dated("service_period_start"), record.dated("service_period_end"), period)
            amount = self._quantity(record)
            if amount is None:
                needs_input.append({"kind": "quantity", "key": record.label, "document_id": record.document_id,
                                    "message": f"{record.label}: the fuel quantity or its unit is not a usable number."})
                continue
            quantity, unit = amount
            code = str(self._fuel_type(record).value)
            fuel, flags = self._fuel_choice("stationary", code, unit, inputs,
                                            [] if self._nowhere(record) else needs_input)
            if fuel is None:
                continue
            flags = self._fuel_flags(record, flags)
            dimension = fuel_units.dimension_of(unit)
            base = BASE_UNIT.get(dimension)
            if base is None:
                needs_input.append({"kind": "quantity", "key": record.label, "document_id": record.document_id,
                                    "message": f"{record.label}: {unit} cannot be used without a heat content."})
                continue
            contribution = Contribution(
                "stationary", record, (fuel, base), _number(record.reviewed("activity_quantity")) or 0.0, quantity,
                unit, 1.0, record.dated("service_period_start"), record.dated("service_period_end"),
                sorted(flags + ([flag] if flag else [])),
                **period_facts(record.dated("service_period_start"), record.dated("service_period_end"), period,
                               record.date_missing))
            if self._aside(record, quantity):
                contribution.in_total, contribution.aside = False, True
                self._ledger.contributions.append(contribution)
                continue
            source = self._source_for(record, "stationary", "stationary_combustion", inputs)
            pending.append((record, fuel, base, source, quantity, unit, flag, flags, contribution))
        on_line: dict[tuple[str, str, str, str], list[Contribution]] = {}
        for record, fuel, base, source, _q, _u, _p, _f, contribution in pending:
            on_line.setdefault((str(self._line_of(record)), fuel, base, source), []).append(contribution)
        runs_on_line: dict[str, set[tuple[str, str]]] = {}  # G2: the (fuel, unit) runs each line holds
        for (line_key, fuel, base, _src) in on_line:
            if line_key != "None":  # records on no line are not a mixed line
                runs_on_line.setdefault(line_key, set()).add((fuel, base))
        decisions = getattr(self, "_line_decisions", {}) or {}
        line_hhv: dict[tuple[str, str, str, str], float | None] = {}
        for record, fuel, base, source, quantity, unit, flag, flags, contribution in pending:
            hhv = None  # a heat content decided for the line opens Eq. 2 where the source has no per-unit factor
            if source != DEFAULT_SOURCE_ID:
                group = (str(self._line_of(record)), fuel, base, source)
                if group not in line_hhv:
                    mine = calc_parts.view(decisions.get(group[0]), (fuel, base))  # PRO-128: the part's own
                    line_hhv[group] = None if ef_source.hhv_is_anothers(
                        (fuel, base), mine) else stationary_trace.matching_hhv(
                        mine, source, fuel, base, on_line[group],
                        method_source.company_method_of_line(group[0], inputs.company_methods))
                hhv = line_hhv[group]
            entry = totals.setdefault((fuel, base, source, hhv), {"quantity": 0.0, "documents": [], "flags": set()})
            entry["quantity"] += fuel_units.convert_exact(quantity, unit, base)
            entry["documents"].append({"document_id": record.document_id, "record": record.label,
                                       "quantity": quantity, "unit": unit, "share_in_period": 1.0})
            entry["flags"].update(flags + ([flag] if flag else []))
            entry.setdefault("ledger", []).append(contribution)
        if not totals:
            return None
        usable: dict[tuple[str, str, str, float | None], dict[str, Any]] = {}
        for (fuel, base, source, hhv), entry in totals.items():
            entry["quantity"] = recalculation_lines.netted(entry["quantity"], sum(
                abs(fuel_units.convert_exact(d["quantity"], d["unit"], base)) for d in entry["documents"]))
            if source != DEFAULT_SOURCE_ID:
                # BE-11e: a source other than the default (the scope's, or a line's own) with no factor for the fuel,
                # gas or unit is never replaced by another one: the reviewer is asked to pick (a coded reason).
                found = ef_source.availability(source, fuel, base, hhv=hhv)
                if not found.available:
                    mixed = any(len(runs := runs_on_line.get(key, set())) > 1
                                and ef_source.heat_run(source, runs, decisions.get(key)) != (fuel, base)
                                for key in {str(self._line_of(c.record)) for c in entry.get("ledger", [])})
                    question = self._source_question(source, fuel, base, found, entry, hhv, mixed)
                    needs_input.append(question)
                    # a heat content out of range is not a missing factor
                    if found.missing != "hhv" and not self._share_of_nothing(entry.get("ledger", []), inputs):
                        self._no_factor[("stationary_combustion", fuel)] = question["message"]
                    # the line stays, with no number, for the reviewer to pick a source on (it counts in no total)
                    self._ledger.contributions.extend(_set_aside(entry))
                    continue
            try:  # one unusable fuel line must not stop the others
                calc.stationary_combustion([self._fuel_of(fuel, base, entry["quantity"], source, hhv=hhv)],
                                           self.reference, gwp_set=inputs.gwp_set)
            except (calc.CalculationError, EmissionFactorNotFoundError) as exc:
                needs_input.append({"kind": "fuel_line", "key": f"stationary:{fuel}:{base}",
                                    "message": _unusable_message(fuel, entry, exc)})
                self._note_no_factor("stationary_combustion", fuel, entry, exc, inputs)
                # G1: the records stay on their line (shown, counted in no total) with the open item above
                self._ledger.contributions.extend(_set_aside(entry))
                continue
            usable[(fuel, base, source, hhv)] = entry
        if not usable:
            return None
        totals = usable
        self._stationary_source_ids = {source for (_fuel, _base, source, _hhv) in totals}  # R-3
        for entry in totals.values():
            self._ledger.contributions.extend(entry.get("ledger", []))
        fuels = [self._fuel_of(fuel, base, entry["quantity"], source,
                               _reviewed_count(len(entry["documents"]), "record"), hhv)
                 for (fuel, base, source, hhv), entry in totals.items()]
        result = calc.stationary_combustion(fuels, self.reference, gwp_set=inputs.gwp_set)
        for line, entry in zip(result.lines, totals.values()):
            line.flags.extend(sorted(entry["flags"]))
        result.details["inputs"] = [{"fuel": fuel, "unit": base,
                                     **({"ef_source": source} if source != DEFAULT_SOURCE_ID else {}),
                                     **{k: v for k, v in e.items() if k not in ("flags", "ledger")}}
                                    for (fuel, base, source, hhv), e in totals.items()]
        result.flags = sorted({*result.flags, *(f for line in result.lines for f in line.flags)})
        return result

    def _fuel_of(self, fuel: str, base: str, quantity: float, source: str, note: str | None = None,
                 hhv: float | None = None) -> calc.StationaryFuel:
        """One fuel's quantity for the calculator, with the source it is calculated on (none for the default)."""

        item = calc.StationaryFuel(fuel, calc.Measure(quantity, base, note))
        if source != DEFAULT_SOURCE_ID:
            item.source, item.source_id = emission_factor_source(source), source
            if ef_source.availability(source, fuel, base, hhv=hhv).basis == "per_energy_eq2":
                item.heat_content = calc.Measure(float(hhv or 0), f"MMBtu per {base}")  # Eq. 2 on the line's HHV
        return item

    def _source_question(self, source: str, fuel: str, base: str, found: ef_source.Availability,
                         entry: dict[str, Any], hhv: float | None = None, mixed: bool = False) -> dict[str, Any]:
        """The open item for a fuel line its source has no factor for: coded, with the sources that can value it and
        the lines to pick one on."""

        lines = sorted({str(self._line_of(c.record)) for c in entry.get("ledger", [])} - {"None"})
        why = str(found.why)
        if mixed:  # G2: a line that has no HHV input for this part of it: the bills move to their own line first
            printed = ", ".join(sorted({str(d.get("unit")) for d in entry.get("documents", [])}))
            why = ef_source.mixed_line_why(why, source, fuel, printed)
        return {"kind": "ef_source_choice", "key": f"stationary:{fuel}:{base}:ef_source:{source}",
                **ef_source.issue(source, fuel, base, why, str(found.missing), hhv),
                "line_keys": lines, "category": "stationary_combustion"}

    def _apply_company_units(self, records: list[ReviewedRecord], inputs: RecalculationInputs) -> None:
        """E7 (R40): a bill that printed one usage in two units counts in the unit its line's company counts in (the
        ``company_units`` setting, else the unit of the located company workbook's activity), unless a person chose
        which quantity counts. Only one of the two ever counts."""

        for record in records:
            if not record.has_alternate:
                continue
            dimension = company_dimension(inputs, self._line_of(record))
            if dimension is not None:
                record.count_dimension(dimension)

    def _line_of(self, record: ReviewedRecord) -> str | None:
        filing = getattr(self, "_filing", None)
        slot = filing.slot_of.get(id(record)) if filing is not None else None
        return getattr(slot, "target", None)

    # =================================================================================
    # Scope 1 mobile
    # =================================================================================
    def _mobile(self, records: list[ReviewedRecord], inputs: RecalculationInputs,
                period: tuple[date | None, date | None], needs_input: list[dict[str, Any]],
                awaiting: list[dict[str, Any]]) -> calc.CategoryResult | None:
        totals: dict[tuple[str, str, str], dict[str, Any]] = {}
        for record in (r for r in records if r.canonical_type_id == MOBILE):
            if not self._require_reviewed(record, ("fuel_type", "activity_quantity"), awaiting):
                continue
            start = end = record.dated("transaction_date")
            if record.period_dated:
                start, end = record.dated("service_period_start"), record.dated("service_period_end")
            flag = _period_flag(start, end, period)
            amount = self._quantity(record)
            if amount is None:
                needs_input.append({"kind": "quantity", "key": record.label, "document_id": record.document_id,
                                    "message": f"{record.label}: the fuel quantity or its unit is not a usable number."})
                continue
            quantity, unit = amount
            fuel, flags = self._fuel_choice("mobile", str(self._fuel_type(record).value), unit, inputs,
                                            [] if self._nowhere(record) else needs_input)
            flags = self._fuel_flags(record, flags)
            if fuel is None:
                continue
            base = BASE_UNIT.get(fuel_units.dimension_of(unit))
            if base is None:
                # G1: never dropped silently (GGE / DGE: no conversion is invented here)
                needs_input.append({"kind": "quantity", "key": record.label, "document_id": record.document_id,
                                    "message": f"{record.label}: {unit} needs a conversion ruling before it can be "
                                               f"used for {fuel}; this record is not in the total."})
                continue
            if self._aside(record, quantity):
                self._ledger.contributions.append(Contribution(
                    "mobile", record, (fuel, base), _number(record.reviewed("activity_quantity")) or 0.0, quantity,
                    unit, 1.0, start, end, [], in_total=False, aside=True,
                    **period_facts(start, end, period, record.date_missing)))
                continue
            source = self._source_for(record, "mobile", "mobile_combustion", inputs)
            entry = totals.setdefault((fuel, base, source), {"quantity": 0.0, "documents": [], "flags": set()})
            entry["quantity"] += fuel_units.convert_exact(quantity, unit, base)
            entry["documents"].append({"document_id": record.document_id, "record": record.label,
                                       "quantity": quantity, "unit": unit})
            # a total dated by its period can cross the reporting period, as a bill can
            period_flags = ([flag] if flag else []) if record.period_dated else _outside_flags(flag)
            entry["flags"].update(flags + period_flags)
            entry.setdefault("ledger", []).append(Contribution(
                "mobile", record, (fuel, base), _number(record.reviewed("activity_quantity")) or 0.0, quantity, unit,
                1.0, start, end, sorted(flags + ([flag] if flag else [])),
                **period_facts(start, end, period, record.date_missing)))
        lines = {fuel.lower() for fuel, _, _ in totals}
        for group in inputs.vehicle_groups:  # a group for a fuel with no reviewed records adds nothing
            fuel_name = str(group.get("fuel", "")).strip()
            if fuel_name.lower() not in lines:
                needs_input.append({
                    "kind": "vehicle_group", "key": f"{fuel_name}|unused",
                    "message": f"{fuel_name}, {group.get('label') or group.get('vehicle_type')}: there are no reviewed "
                               f"{fuel_name} records in the reporting period, so this vehicle group is not used.",
                })
        for (_fuel, base, _source), entry in totals.items():
            entry["quantity"] = recalculation_lines.netted(entry["quantity"], sum(
                abs(fuel_units.convert_exact(d["quantity"], d["unit"], base)) for d in entry["documents"]))
        if not totals:
            return None
        per_record = self._per_record_vehicles(totals, inputs, needs_input)
        fuels = []
        indexed_groups: dict[tuple[str, str], list[tuple[int, calc.VehicleGroup]]] = {}
        usable: dict[tuple[str, str, str], dict[str, Any]] = {}
        by_fuel: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        for (fuel, base, source), entry in totals.items():
            by_fuel.setdefault((fuel, base), {})[source] = entry
        for (fuel, base), on_source in by_fuel.items():
            documents = sum(len(e["documents"]) for e in on_source.values())
            whole = calc.Measure(sum(e["quantity"] for e in on_source.values()), base,
                                 _reviewed_count(documents, "record"))
            unusable = False
            for source, entry in list(on_source.items()):
                # G1: one unusable fuel and unit removes only its own records, with an open item. The fuel and unit are
                # checked before the vehicle groups are looked at, so a unit that cannot count raises no group item.
                try:
                    calc.mobile_combustion([self._mobile_fuel(fuel, base, source, entry)], self.reference,
                                           gwp_set=inputs.gwp_set)
                except (calc.CalculationError, EmissionFactorNotFoundError) as exc:
                    needs_input.append({"kind": "mobile", "key": f"mobile_combustion:{fuel}:{base}",
                                        "message": _unusable_message(fuel, entry, exc)})
                    self._note_no_factor("mobile_combustion", fuel, entry, exc, inputs)
                    self._ledger.contributions.extend(_set_aside(entry))  # shown on its line, counted in no total
                    del on_source[source]
                    unusable = True
            if not on_source and unusable:
                continue
            indexed, group_flags = ([], []) if fuel.lower() in per_record else \
                self._indexed_vehicle_groups(fuel, whole, inputs, needs_input)
            # each group's CH4 and N2O are on its own line's source (records of the fuel on another source or not)
            grouped: dict[str, list[tuple[int, calc.VehicleGroup]]] = {}
            for settings_index, vg in indexed:
                grouped.setdefault(self._group_source(fuel, settings_index, inputs), []).append((settings_index, vg))
            for source in grouped:
                on_source.setdefault(source, {"quantity": 0.0, "documents": [], "flags": set()})
            kept: list[tuple[int, calc.VehicleGroup]] = []
            for source, entry in on_source.items():
                mine = grouped.get(source, [])
                entry["flags"].update(group_flags)
                own = vehicle_data.combined(g for c in entry.get("ledger", []) if c.per_record
                                            for g in c.vehicles)
                item = self._mobile_fuel(fuel, base, source, entry, own or [vg for _, vg in mine])
                try:
                    calc.mobile_combustion([item], self.reference, gwp_set=inputs.gwp_set)
                except (calc.CalculationError, EmissionFactorNotFoundError) as exc:
                    self._note_no_factor("mobile_combustion", fuel, entry, exc, inputs)
                    if entry["documents"]:  # a source that only vehicle groups are on has no records to name
                        needs_input.append({"kind": "mobile", "key": f"mobile_combustion:{fuel}:{base}",
                                            "message": _unusable_message(fuel, entry, exc)})
                        self._ledger.contributions.extend(_set_aside(entry))
                    continue
                kept.extend(mine)
                usable[(fuel, base, source)] = entry
                fuels.append(item)
            indexed_groups[(fuel, base)] = sorted(kept, key=lambda g: g[0])
        if not usable:
            return None
        totals = usable
        result = calc.mobile_combustion(fuels, self.reference, gwp_set=inputs.gwp_set)
        self._ledger.mobile_groups = indexed_groups
        for entry in totals.values():
            self._ledger.contributions.extend(entry.get("ledger", []))
        self._ef_used["mobile_combustion"] = {source for _fuel, _base, source in totals}
        for line, ((fuel, base, _source), entry) in zip(result.lines, totals.items()):
            line.flags.extend(sorted(entry["flags"]))
            if indexed_groups.get((fuel, base)):  # the fuel's groups may all sit on its other source's run
                line.flags = [f for f in line.flags if f != "ch4_n2o_need_vehicle_groups"]
            if fuel.lower() in per_record or any(c.per_record for c in entry.get("ledger", [])):
                line.flags = [f for f in line.flags if f != "ch4_n2o_need_vehicle_groups"]
                if any(c.per_record and c.lacks_data for c in entry.get("ledger", [])):
                    line.flags.append(vehicle_data.SOME_MISSING)
        result.details["inputs"] = [{"fuel": fuel, "unit": base,
                                     **({"ef_source": source} if source != DEFAULT_SOURCE_ID else {}),
                                     **{k: v for k, v in e.items() if k not in ("flags", "ledger")}}
                                    for (fuel, base, source), e in totals.items()]
        # (the calculator's vehicle-group flag was taken off the lines above that do not need it: the category follows)
        result.flags = sorted({*(f for f in result.flags if f != "ch4_n2o_need_vehicle_groups"),
                               *(f for line in result.lines for f in line.flags)})
        return result

    def _per_record_vehicles(self, totals: dict[tuple[str, str, str], dict[str, Any]], inputs: RecalculationInputs,
                             needs_input: list[dict[str, Any]]) -> set[str]:
        """PRO-97: the fuels (lower case) whose CH4 and N2O come from each record: those with a record on a line of the
        company's documents. Their records' vehicle data is read onto their contributions, what is missing is asked for,
        and a Setup vehicle group of such a fuel is named as not used."""

        filing: recalculation_lines.Filing | None = getattr(self, "_filing", None)
        if filing is None:
            return set()

        def line_of(c: Contribution) -> cl.CalculationLine | None:
            slot = filing.slot_of.get(id(c.record))
            return filing.known.get(slot.target) if slot is not None else None

        contributions = [c for entry in totals.values() for c in entry.get("ledger", [])]
        old = {id(c) for c in contributions if vehicle_data.before_0062(line_of(c), self._kept_lines)}
        fuels = {c.sub[0].lower() for c in contributions
                 if id(c) not in old and vehicle_data.per_record_line(line_of(c))}
        grouped = {str(g.get("fuel", "")).strip().lower() for g in inputs.vehicle_groups}
        earlier: dict[str, list[str]] = {}
        for c in contributions:
            # no CH4 or N2O, as before: never from its record. A fuel Setup's groups still give keeps their figure.
            if id(c) in old and (c.sub[0].lower() in fuels or c.sub[0].lower() not in grouped):
                c.per_record, c.lacks_data = True, True
                if not self._nowhere(c.record):
                    earlier.setdefault(c.sub[0], []).append(c.record.label)
        needs_input.extend(vehicle_data.old_line_item(fuel, labels) for fuel, labels in earlier.items())
        missing: dict[str, list[tuple[str, str]]] = {}
        changed: dict[str, list[str]] = {}
        for c in contributions:
            if c.sub[0].lower() not in fuels or id(c) in old:
                continue
            c.per_record = True
            if c.aside:
                continue
            given = self._vehicles_of(c)
            if given is None:  # a total the reviewer changed: what its records say of it no longer adds up to it
                c.lacks_data = True
                if not self._nowhere(c.record):
                    changed.setdefault(c.sub[0], []).append(c.record.label)
                continue
            for label, its_group, lacks, flags in given:
                c.flags = sorted({*c.flags, *flags})
                if its_group is not None:
                    c.vehicles = (*c.vehicles, its_group)
                if lacks is not None:
                    c.lacks_data = True
                    if not self._nowhere(c.record):
                        missing.setdefault(c.sub[0], []).append((label, lacks))
        for (_fuel, _base, _source), entry in totals.items():
            entry["flags"].update(f for c in entry.get("ledger", []) if c.per_record
                                  for f in c.flags if f.startswith("model_year_"))
        needs_input.extend(vehicle_data.missing_item(fuel, listed) for fuel, listed in missing.items())
        needs_input.extend(vehicle_data.changed_total_item(fuel, labels) for fuel, labels in changed.items())
        for group in inputs.vehicle_groups:
            fuel_name = str(group.get("fuel", "")).strip()
            if fuel_name.lower() in fuels:
                needs_input.append({
                    "kind": "vehicle_group", "key": f"{fuel_name}|not_used|{group.get('group_id') or group.get('label')}",
                    "message": f"{fuel_name}, {group.get('label') or group.get('vehicle_type')}: not used. This fuel's "
                               "CH₄ and N₂O are worked from each record's own vehicle data."})
        return fuels

    def _vehicles_of(self, c: Contribution
                     ) -> list[tuple[str, calc.VehicleGroup | None, str | None, list[str]]] | None:
        """(record, its vehicle group, what it lacks, flags) for each record ``c`` stands for. A document's accepted total
        takes them from the records in it (Claire, 24 Dec), with a vehicle type or year the reviewer typed on the total in
        place of theirs; None when the total no longer equals its records, so theirs can't be used."""

        record = c.record
        typed: dict[str, ReviewedField] = {name: record.fields[name] for name in ("vehicle_type", "model_year")
                 if name in record.fields and record.fields[name].status == "edited"}
        if record.holds_total and record.parts:
            taken = [_as_taken(part) for part in record.parts]
            counted = [(part, held) for part in taken if (held := self._quantity(part)) is not None]
            if self._is_sum(record, c, counted):
                out = []
                for part, (quantity, unit) in counted:
                    one = replace(part, fields={**part.fields, **typed}) if typed else part
                    out.append((part.label, *vehicle_data.of_record(one, c.sub[0], quantity, unit, self.reference)))
                return out
            if not typed:
                return None
        return [(record.label, *vehicle_data.of_record(record, c.sub[0], c.counted, c.unit, self.reference))]

    @staticmethod
    def _is_sum(total: ReviewedRecord, c: Contribution, parts: list[tuple[ReviewedRecord, tuple[float, str]]]) -> bool:
        """Whether the total's fuel, and a distance the reviewer changed, are still the sum of its records'."""

        def same(a: float, b: float) -> bool:
            return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)

        try:
            fuel = sum(fuel_units.convert_exact(quantity, unit, c.unit) for _, (quantity, unit) in parts)
        except fuel_units.UnitError:
            return False
        if not same(fuel, c.counted):
            return False
        distance = total.fields.get("distance")
        if distance is None or distance.status == "accepted":
            return True
        mine = vehicle_data.miles(total)
        return mine is not None and same(mine, sum(vehicle_data.miles(part) or 0.0 for part, _ in parts))

    @staticmethod
    def _mobile_fuel(fuel: str, base: str, source: str, entry: dict[str, Any],
                     groups: list[calc.VehicleGroup] | None = None) -> calc.MobileFuel:
        """One fuel's quantity on one source for the calculator."""

        return calc.MobileFuel(
            fuel, calc.Measure(entry["quantity"], base, _reviewed_count(len(entry["documents"]), "record")),
            vehicle_groups=groups or [], source=None if source == DEFAULT_SOURCE_ID else emission_factor_source(source))

    def _group_source(self, fuel: str, settings_index: int, inputs: RecalculationInputs) -> str:
        """The source of a vehicle group's own calculation line (its pick, else the scope's)."""

        category = "biogenic" if fuel.lower() in calc.biogenic_fuel_names(self.reference) else "mobile"
        anchor = cl.vehicle_group_anchors(inputs.vehicle_groups)[settings_index][0]
        key = cl.vehicle_group_line(category, cl.slug(fuel), fuel, anchor, inputs.vehicle_groups[settings_index]).key
        source, _, why = ef_source.line_source(inputs.ef_choice, "mobile", self._pins.get(key))
        if why:
            self._ef_problems[("mobile_combustion", key)] = why
        return source

    def _vehicle_groups(self, fuel: str, fuel_total: calc.Measure, inputs: RecalculationInputs,
                        needs_input: list[dict[str, Any]]) -> tuple[list[calc.VehicleGroup], list[str]]:
        indexed, flags = self._indexed_vehicle_groups(fuel, fuel_total, inputs, needs_input)
        return [group for _, group in indexed], flags

    def _indexed_vehicle_groups(self, fuel: str, fuel_total: calc.Measure, inputs: RecalculationInputs,
                                needs_input: list[dict[str, Any]]
                                ) -> tuple[list[tuple[int, calc.VehicleGroup]], list[str]]:
        """The reviewer's vehicle groups for one fuel, checked against the EPA tables.

        On-road groups need distance (Eq 4) and, where the factor depends on it, a model
        year; a model year newer than the table uses its newest year. A non-road group
        needs the fuel it used (Eq 5), except when it is the fuel's only group: then it
        used all of it. A group that cannot be used is asked about and left out.
        """

        mine = [(i, g) for i, g in enumerate(inputs.vehicle_groups)
                if str(g.get("fuel", "")).strip().lower() == fuel.lower()]
        types = {(t["vehicle_type"].lower(), t["fuel_type"].lower(), t["on_road"]): t
                 for t in self.reference.vehicle_types()}
        groups: list[tuple[int, calc.VehicleGroup]] = []
        flags: list[str] = []
        for index, (settings_index, group) in enumerate(mine, start=1):
            label = str(group.get("label") or f"{group['vehicle_type']} ({group['factor_fuel_type']})")
            key = f"{fuel}|{index}"

            def ask(message: str, group_label: str = label, ask_key: str = key) -> None:
                needs_input.append({"kind": "vehicle_group", "key": ask_key,
                                    "message": f"{fuel}, {group_label}: {message}"})

            on_road = bool(group["on_road"])
            known = types.get((str(group["vehicle_type"]).lower(), str(group["factor_fuel_type"]).lower(), on_road))
            if known is None:
                ask(f"no {'on-road' if on_road else 'non-road'} CH4/N2O factor for this vehicle type and fuel "
                    f"in the 2025 GHG Emission Factors Hub ({'Tables 3-4' if on_road else 'Table 5'}).")
                continue
            source = f"vehicle group: {label}"
            if on_road:
                if group.get("distance") is None:
                    ask("enter the distance driven in the reporting period (Eq 4).")
                    continue
                year = group.get("model_year")
                if known["by_model_year"]:
                    if year is None:
                        ask("enter the model year: this factor depends on it.")
                        continue
                    first, last = known["first_model_year"], known["last_model_year"]
                    if last is not None and year > last:
                        year = last
                        flags.append("model_year_newer_than_table")
                    elif first is not None and year < first:
                        year = first
                        flags.append("model_year_older_than_table")
                unit = "km" if group.get("distance_unit") == "km" else "mi"
                groups.append((settings_index, calc.VehicleGroup(
                    known["vehicle_type"], known["fuel_type"], True, year,
                    distance=calc.Measure(float(group["distance"]), unit, source))))
            else:
                quantity = group.get("fuel_quantity")
                if quantity is None:
                    if len(mine) > 1:
                        ask("enter the fuel this group used (Eq 5): the fuel has more than one vehicle group.")
                        continue
                    if fuel_units.dimension_of(fuel_total.unit) != fuel_units.LIQUID_VOLUME:
                        ask("enter the fuel this group used in gallons or litres (Eq 5).")
                        continue
                    measure = calc.Measure(fuel_total.value, fuel_total.unit, vehicle_data.ALL_OF_THE_FUEL)
                else:
                    measure = calc.Measure(float(quantity), "L" if group.get("fuel_unit") == "L" else "gal", source)
                groups.append((settings_index, calc.VehicleGroup(
                    known["vehicle_type"], known["fuel_type"], False, fuel_quantity=measure)))
        return groups, flags

    # =================================================================================
    # Scope 2 electricity
    # =================================================================================
    def _electricity(self, records: list[ReviewedRecord], inputs: RecalculationInputs,
                     period: tuple[date | None, date | None], needs_input: list[dict[str, Any]],
                     awaiting: list[dict[str, Any]], bills: dict[str, list[dict[str, Any]]] | None = None,
                     region_sources: dict[str, str] | None = None) -> list[calc.FacilityElectricity]:
        facilities: dict[str, dict[str, Any]] = {}
        counted = {self._added_under(r) for r in records
                   if r.canonical_type_id == ELECTRICITY and not self._nowhere(r)}
        for record in (r for r in records if r.canonical_type_id == ELECTRICITY):
            if not self._require_reviewed(record, ("activity_quantity",), awaiting):
                continue
            flag = _period_flag(record.dated("service_period_start"), record.dated("service_period_end"), period)
            amount = self._quantity(record)
            if amount is None or amount[1] not in ("kWh", "MWh"):
                needs_input.append({"kind": "quantity", "key": record.label, "document_id": record.document_id,
                                    "message": f"{record.label}: electricity must be a number in kWh or MWh."})
                continue
            quantity, unit = amount
            mwh = quantity / 1000 if unit == "kWh" else quantity
            setup = self._setup_facility(record)
            name = self._added_under(record)
            key = self._apart(name, record, counted)
            if self._aside(record, quantity):
                self._ledger.contributions.append(Contribution(
                    "electricity", record, (key,), _number(record.reviewed("activity_quantity")) or 0.0, quantity,
                    unit, 1.0, record.dated("service_period_start"), record.dated("service_period_end"), [],
                    in_total=False, aside=True, **period_facts(
                        record.dated("service_period_start"), record.dated("service_period_end"), period,
                        record.date_missing)))
                continue
            picked = self._source_for(record, "electricity", "purchased_electricity", inputs)
            entry = facilities.setdefault(key, {"name": name, "mwh": 0.0, "documents": [],
                                                "address": record.best("service_address"),
                                                "sources": set(),
                                                "setup_region": (setup or {}).get("gridRegion"),
                                                "setup_address": (setup or {}).get("address")})
            entry["mwh"] += mwh
            entry["lines_disagree"] = entry.get("lines_disagree", True) and record.facility_lines_disagree and not setup
            entry["sources"].add(picked)
            entry["documents"].append({"document_id": record.document_id, "record": record.label,
                                       "quantity": quantity, "unit": unit, "share_in_period": 1.0})
            entry.setdefault("ledger", []).append(Contribution(
                "electricity", record, (key,), _number(record.reviewed("activity_quantity")) or 0.0, quantity, unit,
                1.0, record.dated("service_period_start"), record.dated("service_period_end"),
                [flag] if flag else [],
                **period_facts(record.dated("service_period_start"), record.dated("service_period_end"), period,
                                     record.date_missing)))
        for entry in facilities.values():
            entry["mwh"] = recalculation_lines.netted(entry["mwh"], sum(
                abs(d["quantity"] / 1000 if d["unit"] == "kWh" else d["quantity"]) for d in entry["documents"]))
        out: list[calc.FacilityElectricity] = []
        for key, entry in facilities.items():
            # one source per facility: its bills' lines follow one, else nothing is calculated for it
            factor_source = self._one_source(entry["sources"], "purchased_electricity", key)
            if factor_source and scope2_source.lacks(factor_source, scope2_source.ELECTRICITY):
                # R-4: the source has no eGRID factors: nothing is calculated, never on another source
                self._ledger.contributions.extend(_set_aside(entry))
                if not self._share_of_nothing(entry.get("ledger", []), inputs):
                    self._no_factor[("purchased_electricity", key)] = scope2_source.missing_message(
                        factor_source, scope2_source.ELECTRICITY)
                if not any(n.get("key") == "scope2_ef_source:purchased_electricity" for n in needs_input):
                    needs_input.append(self._scope2_item("purchased_electricity", scope2_source.ELECTRICITY, factor_source))
                continue
            # PRO-121: the facility's own region wins, then a choice saved earlier under Recalculation inputs, then its
            # ZIP code when EPA maps that ZIP code to a single subregion.
            region, source = electricity_trace.facility_region(
                entry.get("setup_region"), inputs.grid_regions.get(key) or inputs.grid_regions.get(entry["name"]),
                self.reference) or (None, "")
            zip_code = egrid_zip.zip_from_address(entry.get("setup_address")) or egrid_zip.zip_from_address(
                entry.get("address"))
            candidates = egrid_zip.subregions_for_zip(zip_code)
            if not region and len(candidates) == 1:
                region, source = candidates[0], f"ZIP {zip_code} ({egrid_zip.DATASET})"
            no_row = scope2_source.no_region_message(factor_source, region) if region else None
            if (not region or no_row) and entry["mwh"] == 0 and self._beside_others(
                    entry.get("ledger", []), [e.get("ledger", []) for e in facilities.values() if e["mwh"] > 0]) \
                    and self._zero_as_decided(
                        entry.get("ledger", []), [c for e in facilities.values() for c in e.get("ledger", [])]):
                # 0 MWh emits 0 in any region: it asks nothing and holds nothing back from the sites beside it
                self._ledger.contributions.extend(_set_aside(entry))
                self._ledger.boundary_only.add(key)
                continue
            if not region:
                where = f" ({entry['address']})" if entry.get("address") else ""
                if entry["lines_disagree"]:
                    message = FACILITY_LINES_DISAGREE
                elif len(candidates) > 1:
                    message = (f"Choose the eGRID subregion for {key}{where}: ZIP {zip_code} is served by "
                               f"{' or '.join(candidates)}. Choose by the facility's electric utility.")
                else:
                    message = f"Choose the eGRID subregion for {key}{where}."
                if self._counts_nothing(entry.get("ledger", []), inputs):
                    # its share is 0 whatever its region: its bills stay on their line, in no figure, and nothing waits
                    self._ledger.contributions.extend(_set_aside(entry))
                    self._ledger.boundary_only.add(key)
                    if not all(self._nowhere(c.record) for c in entry.get("ledger", [])):
                        self._ledger.boundary_mwh += entry["mwh"]
                    continue
                self._hold_shared_lines(entry.get("ledger", []), key, message)
                needs_input.append({
                    "kind": "grid_region", "key": self._saved_as(key), "facility": key, "message": message,
                    "options": candidates if len(candidates) > 1 else [
                        r["egrid_subregion"] for r in self.reference.egrid_subregions()],
                })
                continue
            if no_row:  # the source has no row for this region (eGRID2023 has no "US Average"): never another's
                self._ledger.contributions.extend(_set_aside(entry))
                self._ledger.no_region_row.add(key)
                if not self._share_of_nothing(entry.get("ledger", []), inputs):
                    self._no_factor[("purchased_electricity", key)] = no_row
                    needs_input.append({"kind": "grid_region", "key": self._saved_as(key), "facility": key,
                                        "message": no_row, "options": scope2_source.regions_of(factor_source)})
                continue
            self._ledger.regions[key] = region
            self._ledger.contributions.extend(entry.get("ledger", []))
            if region_sources is not None:
                region_sources[key] = source
            if bills is not None:
                bills[key] = entry["documents"]
            factors = None
            if factor_source != DEFAULT_SOURCE_ID:
                factors = scope2_source.view(self.reference, factor_source).electricity(region)
            self._ef_used.setdefault("purchased_electricity_location_based", set()).add(factor_source)
            residual = self._residual_factors(inputs, region)
            if residual is None:
                self._ef_used.setdefault("purchased_electricity_market_based", set()).add(factor_source)
            elif residual:
                self._ef_used.setdefault("purchased_electricity_market_based", set()).update(
                    scope2_source.residual_sources(inputs.ef_choice["s2"]["accepted_source_ids"]))
            out.append(calc.FacilityElectricity(key, calc.Measure(entry["mwh"], "MWh",
                                                                  _reviewed_count(len(entry["documents"]), "bill")),
                                                region, factors, residual,
                                                all(self._nowhere(c.record) for c in entry.get("ledger", []))))
        return out

    def _counts_nothing(self, contribs: list[Contribution], inputs: RecalculationInputs) -> bool:
        """PRO-97: every one of these bills sits on a line of several facilities and its facility is at 0%."""

        filing = getattr(self, "_filing", None)
        if filing is None or not contribs:
            return False
        for c in contribs:
            line = recalculation_lines.line_for(filing.known, filing.slot_of, c)
            setup = self._setup_facility(c.record)
            if self._nowhere(c.record):
                continue
            if line is None or not cl.spans_facilities(line) or setup is None:
                return False
            share = consolidation_basis.resolve(inputs.consolidation_basis, setup["name"], cl.facility_anchor_id(setup))
            if share.unmapped or share.pct != 0.0:
                return False
        return True

    def _beside_others(self, mine: list[Contribution], others: list[list[Contribution]]) -> bool:
        """Every one of these bills sits on a line of several facilities that also holds one of ``others``' bills."""

        filing = getattr(self, "_filing", None)
        if filing is None or not mine:
            return False

        def lines_of(contribs: list[Contribution]) -> list[cl.CalculationLine | None]:
            return [recalculation_lines.line_for(filing.known, filing.slot_of, c) for c in contribs]

        held = {line.key for contribs in others for line in lines_of(contribs) if line is not None}
        return all(line is not None and cl.spans_facilities(line) and line.key in held for line in lines_of(mine))

    def _zero_as_decided(self, bills: list[Contribution], every: list[Contribution]) -> bool:
        """These electricity bills, which net to 0 MWh, still do with the reviewer's decisions on their lines: every
        saved figure of one of them, or of their line's total, is the figure there already, whatever unit it is written
        in. Anything else never leaves the site taken to be 0, since which edits still apply is worked out only with a
        grid region. ``every`` is every site's bills, which a line's total adds up."""

        filing = self._filing
        if filing is None:
            return False

        def line_key(c: Contribution) -> str | None:
            line = recalculation_lines.line_for(filing.known, filing.slot_of, c)
            return line.key if line is not None else None

        def decided(key: str, input_id: str) -> Mapping[str, Any] | None:
            record = self._line_decisions.get(key, {}).get(f"input|{input_id}|recomputed") or {}
            decision = record.get("decision") or {}
            return decision if decision.get("status") in ("accepted", "edited") else None

        def of_bill(key: str, c: Contribution) -> Mapping[str, Any] | None:
            return decided(key, f"activity.total/{c.record.document_id}/{c.record.fields['activity_quantity'].candidate_id}")

        def said(decision: Mapping[str, Any], unit: str) -> float | None:
            value = _number(decision.get("value"))
            written = fuel_units.canonical_unit(str(decision.get("unit") or unit))
            if value is None or written is None:
                return None
            try:
                return fuel_units.convert_exact(value, written, unit)
            except fuel_units.UnitError:
                return None

        def same(value: float | None, there: float) -> bool:
            return value is not None and math.isclose(value, there, rel_tol=1e-9, abs_tol=1e-9)

        for c in bills:
            key = line_key(c)
            if key is None:
                continue
            own = of_bill(key, c)
            if own is not None and not same(said(own, c.unit), c.counted):
                return False
            total = decided(key, "activity.total")
            if total is None:
                continue
            there = 0.0
            for other in every:
                if line_key(other) != key:
                    continue
                changed = of_bill(key, other)
                value = other.counted if changed is None else said(changed, other.unit)
                there += other.counted if value is None else value
            if not same(said(total, c.unit), there):
                return False
        return True

    def _hold_shared_lines(self, contribs: list[Contribution], facility: str, why: str) -> None:
        """PRO-97: a line holding this facility's bills with other facilities' (``calculation_lines.spans_facilities``)
        has no figure, and neither has the category: never the other facilities' part of it."""

        filing = self._filing
        if filing is None:
            return
        for c in contribs:
            line = recalculation_lines.line_for(filing.known, filing.slot_of, c)
            if line is not None and cl.spans_facilities(line):
                c.in_total = False  # its Step 1 row stays on the line, in no total
                self._ledger.contributions.append(c)
                self._ledger.held_lines.add(line.key)
                self._no_factor[("purchased_electricity", facility)] = why

    @staticmethod
    def _residual_factors(inputs: RecalculationInputs, region: str) -> dict[str, Factor] | None:
        """None when no residual mix source is accepted for Scope 2 (market-based then reads the accepted source, as
        location-based does). Accepted: its factors for ``region``, and nothing else. A gas it does not give (Green-e
        gives CO2 only), or a region it has no rate for, stays unknown."""

        if (inputs.ef_choice.get("s2") or {}).get("residual_unread"):
            return {}  # a residual mix that can't be read: market-based stays empty, never on another row's source
        accepted = (inputs.ef_choice.get("s2") or {}).get("accepted_source_ids") or []
        if not scope2_source.residual_sources(accepted):
            return None
        return scope2_source.residual_factors(accepted, region)

    def _scope2_item(self, category: str, table: str, found: str) -> dict[str, Any]:
        """R-4: the open item for Scope 2 on a source that has no factor table for it (no other source is used)."""

        return {"kind": "scope2_ef_source", "key": f"scope2_ef_source:{category}", "category": category,
                "scope": "s2", "ef_source": found, "reason": ef_source.NO_FACTOR, "missing": "table",
                "options": scope2_source.sources_with(table), "message": scope2_source.missing_message(found, table)}

    # =================================================================================
    # Scope 2 purchased steam, heat and cooling
    # =================================================================================
    def _thermal(self, records: list[ReviewedRecord], inputs: RecalculationInputs,
                 period: tuple[date | None, date | None], needs_input: list[dict[str, Any]],
                 awaiting: list[dict[str, Any]], not_counted: list[dict[str, Any]],
                 bills: dict[str, list[dict[str, Any]]]) -> dict[str, list[calc.FacilityThermal]]:
        """MMBtu of purchased steam and of purchased heat (hot water) per facility, each bill in
        full. Steam billed by weight needs its heat content (Btu per lb) from
        the reviewer. Cooling (chilled water) is listed under excluded, not calculated: the EPA
        Hub has no default factor for it, and nothing the reviewer enters can change that yet."""

        totals: dict[tuple[str, str], dict[str, Any]] = {}
        lacking: dict[str, str] = {}  # thermal category -> its source that has no steam and heat table (R-4)
        lacking_parts: dict[str, list[Contribution]] = {}  # and the bills on it
        counted = {self._added_under(r) for r in records if r.canonical_type_id == THERMAL and not self._nowhere(r)}
        self._heat_beside(records, inputs, counted)
        for record in (r for r in records if r.canonical_type_id == THERMAL):
            source = rollup_category(THERMAL, record.best("energy_type")) or "purchased_steam"
            before = len(awaiting)
            if not self._require_reviewed(record, ("activity_quantity", "energy_type"), awaiting):
                for item in awaiting[before:]:
                    item["category"] = source
                continue
            kind = thermal_kind(record.reviewed("energy_type"))
            if kind is None:
                needs_input.append({
                    "kind": "thermal_type", "key": record.label, "document_id": record.document_id, "category": source,
                    "message": f"{record.label}: the energy type '{record.reviewed('energy_type') or ''}' is not "
                    "steam, hot water or chilled water. Open the bill from Supporting documents and correct it to include this bill.",
                })
                continue
            source = THERMAL_SOURCE[kind]
            start, end = record.dated("service_period_start"), record.dated("service_period_end")
            flag = _period_flag(start, end, period)
            if source == "purchased_cooling":
                not_counted.append({"document_id": record.document_id, "record": record.label,
                                    "canonical_type_id": THERMAL,
                                    "period": str(start or "") if start == end else f"{start} to {end}",
                                    "reason": "purchased_cooling_not_calculated"})
                continue
            if source == "purchased_heating" and self._nowhere(record):
                continue  # heat has no calculation line to take the 0% of a left-out site: it is not added up at all
            factor_source = self._source_for(record, "steam", source, inputs)
            if factor_source and scope2_source.lacks(factor_source, scope2_source.THERMAL):
                lacking[source] = factor_source
            name = self._added_under(record)
            facility = self._apart(name, record, counted)
            amount = self._quantity(record, thermal=True)
            if amount is None:
                needs_input.append({"kind": "quantity", "key": record.label, "document_id": record.document_id,
                                    "category": source,
                                    "message": f"{record.label}: the thermal quantity must be a number with its unit."})
                continue
            quantity, unit = amount
            # a steam bill's part on its calculation line (``calc_trace/steam``), with the MMBtu counted of it
            part = Contribution("steam", record, (facility,), _number(record.reviewed("activity_quantity")) or 0.0,
                                quantity, unit, 1.0, start, end, [flag] if flag else [], terms={},
                                **period_facts(start, end, period, record.date_missing))
            if factor_source and scope2_source.lacks(factor_source, scope2_source.THERMAL):
                lacking_parts.setdefault(source, []).append(part)
            if fuel_units.dimension_of(unit) == fuel_units.MASS:
                btu_per_lb = inputs.steam_heat_content.get(facility) or inputs.steam_heat_content.get(name)
                if btu_per_lb is None:
                    if not self._nowhere(record) and not any(i.get("kind") == "steam_heat_content" and i.get("facility") == facility for i in needs_input):
                        needs_input.append({
                            "kind": "steam_heat_content", "key": self._saved_as(facility), "facility": facility, "category": source,
                            "message": f"{facility}: steam is billed by weight ({unit}). Enter its heat content "
                            "in Btu per lb from the supplier (often 1,000 to 1,200).",
                        })
                    if kind == "steam":  # on its line, counted nowhere until the steam's enthalpy is known
                        if self._nowhere(record):  # nor ever, for a left-out site's: its line does not wait for it
                            part.terms, part.in_total, part.aside = {"mmbtu": 0.0}, False, True
                        self._ledger.contributions.append(part)
                    continue
                pounds = fuel_units.convert_exact(quantity, unit, "lb")
                mmbtu = pounds * btu_per_lb / 1_000_000
            elif fuel_units.dimension_of(unit) == fuel_units.ENERGY:
                mmbtu = fuel_units.convert_exact(quantity, unit, "MMBtu")
            else:
                needs_input.append({"kind": "quantity", "key": record.label, "document_id": record.document_id,
                                    "category": source,
                                    "message": f"{record.label}: {unit} is not a thermal energy unit."})
                continue
            if self._aside(record, quantity):  # a left-out site's credit: in no sum
                if kind == "steam":
                    part.terms, part.in_total, part.aside = {"mmbtu": mmbtu}, False, True
                    self._ledger.contributions.append(part)
                continue
            entry = totals.setdefault((source, facility), {"mmbtu": 0.0, "gross": 0.0, "documents": [], "sources": set()})
            entry["sources"].add(factor_source)
            entry["mmbtu"] += mmbtu
            entry["gross"] += abs(mmbtu)
            entry.setdefault("records", []).append(part)
            entry["documents"].append({"document_id": record.document_id, "record": record.label,
                                       "quantity": quantity, "unit": unit, "share_in_period": 1.0})
            if kind == "steam":
                part.terms = {"mmbtu": mmbtu}
                self._ledger.contributions.append(part)
                entry.setdefault("parts", []).append(part)
        out: dict[str, list[calc.FacilityThermal]] = {}
        # R-4: a source with no steam and heat factor: nothing is calculated, never on another source
        needs_input.extend(self._scope2_item(category, scope2_source.THERMAL, found)
                           for category, found in sorted(lacking.items()))
        for category, found in lacking.items():
            if (not any(source == category for source, _ in totals)
                    and not self._share_of_nothing(lacking_parts.get(category, []), inputs)):
                self._no_factor[(category, "")] = scope2_source.missing_message(found, scope2_source.THERMAL)
        for entry in totals.values():
            entry["mmbtu"] = recalculation_lines.netted(entry["mmbtu"], entry["gross"])
        def left_only(entry: dict[str, Any]) -> bool:
            return all(self._nowhere(part.record) for part in entry.get("records", []))

        short: set[str] = set()  # sources where a counted site's bills give no figure
        for (source, facility), entry in sorted(totals.items(), key=lambda item: left_only(item[1])):
            if source in short and left_only(entry):  # a site left out never makes a 0 figure where there is none
                for part in entry.get("parts", []):
                    part.aside, part.in_total = True, False
                continue
            factor_source = self._one_source(entry["sources"], source, facility)
            if factor_source and scope2_source.lacks(factor_source, scope2_source.THERMAL):
                if not self._share_of_nothing(entry.get("records", []), inputs):
                    self._no_factor[(source, facility)] = scope2_source.missing_message(factor_source,
                                                                                       scope2_source.THERMAL)
                for part in entry.get("parts", []):
                    part.in_total = False
                continue
            if self._no_net_activity(entry["mmbtu"], f"{facility} ({source.replace('_', ' ')}, MMBtu)",
                                     f"{source}:{facility}", source, needs_input):
                short.add(source)
                if source == "purchased_steam":  # its line stays, with its Step 1 rows, and shows no figure
                    self._ledger.steam_no_figure.add(facility)
                continue
            bills[f"{source}:{facility}"] = entry["documents"]
            factors = None
            if factor_source != DEFAULT_SOURCE_ID:
                factors = scope2_source.view(self.reference, factor_source).steam_heat()
            for side in ("location_based", "market_based"):
                self._ef_used.setdefault(f"{source}_{side}", set()).add(factor_source)
            out.setdefault(source, []).append(calc.FacilityThermal(
                facility, calc.Measure(entry["mmbtu"], "MMBtu", _reviewed_count(len(entry["documents"]), "bill")),
                factors))
        return out

    # =================================================================================
    # Scope 1 fugitive: refrigerants and fire suppression
    # =================================================================================
    def _unused_gwp_items(self, category: calc.CategoryResult | None) -> list[dict[str, Any]]:
        """One open item per refrigerant that counts, on a GWP other than the one entered for it."""

        items: list[dict[str, Any]] = []
        for gas, (entered, outside) in self._ledger.refrigerant_unused.items():
            record = category.gwp.get(gas) if category is not None else None
            counted = record.get("value") if record else None
            if counted is None or not math.isfinite(float(counted)):
                continue  # not counted at all: it has its own item, or waits for Methodology review
            listed = outside[0] if len(outside) == 1 else f"{', '.join(outside[:-1])} and {outside[-1]}"
            message = (f"The {gas} GWP you entered ({entered:,g}) is not counted: it is one value for the whole blend, "
                       f"and its {listed} {'is' if len(outside) == 1 else 'are'} outside Scope 1. ")
            if any(not outside_scope(name) for name, _ in self.reference.blend_parts(gas) or []):
                message += (f"{gas} counts {float(counted):,.6g}, from its HFCs and PFCs. To change it, enter a "
                            f"component's GWP on the {gas} calculation line, or clear your value.")
            else:
                message += f"{gas} has no HFC or PFC, so it counts nothing. Clear your value."
            items.append({"kind": "refrigerant_gwp_not_used", "key": gas, "category": "fugitive_refrigerants",
                          "message": message})
        return items

    def _refrigerants(self, records: list[ReviewedRecord], inputs: RecalculationInputs,
                      period: tuple[date | None, date | None], needs_input: list[dict[str, Any]],
                      awaiting: list[dict[str, Any]], not_counted: list[dict[str, Any]]
                      ) -> calc.CategoryResult | None:
        """Simplified Material Balance per refrigerant from reviewed service records.

        service: P_S += added; installation: P_N += added, C_N += full charge;
        disposal: C_D += full charge, R_D += recovered. CFCs and HCFCs (Montreal Protocol
        gases) are listed as not counted; a gas without a Hub GWP asks for one.
        """

        needed = {INSTALLATION: ("refrigerant_added", "equipment_capacity"),
                  DISPOSAL: ("equipment_capacity", "refrigerant_recovered")}
        totals: dict[str, dict[str, Any]] = {}
        for record in (r for r in records if r.canonical_type_id == REFRIGERANT):
            kind = service_type_of(record.best("service_type"))
            names = ("refrigerant_type",) + needed.get(kind, ("refrigerant_added",))
            if record.best("service_type") is not None:
                names += ("service_type",)
            if not self._require_reviewed(record, names, awaiting):
                continue
            day = record.dated("service_date")
            flag = _period_flag(day, day, period)
            text = str(record.reviewed("refrigerant_type") or "").strip()
            if not text:
                needs_input.append({"kind": "refrigerant_record", "key": f"{record.label}:refrigerant_type",
                                    "document_id": record.document_id,
                                    "message": f"{record.label}: the refrigerant is blank. Enter it in Extraction "
                                               "Review to include this record."})
                continue
            found = read_refrigerant(text)
            gas = found.name if found is not None else text
            if found is not None and found.outside:
                not_counted.append({"document_id": record.document_id, "record": record.label,
                                    "canonical_type_id": REFRIGERANT, "period": str(day or ""),
                                    "reason": "montreal_protocol_gas" if found.montreal else "outside_seven_gases",
                                    "gas": gas})
                continue
            amounts: dict[str, float] = {}
            unit = None
            for name in names[1:]:
                if name == "service_type":
                    continue
                mass = self._mass(record, name)
                if mass is None:
                    needs_input.append({"kind": "quantity", "key": f"{record.label}:{name}",
                                        "document_id": record.document_id,
                                        "message": f"{record.label}: the {name.replace('_', ' ')} or its unit "
                                                   "(lb or kg) is not a usable number."})
                    break
                amounts[name] = mass[0] if unit is None or mass[1] == unit else fuel_units.convert_exact(
                    mass[0], mass[1], unit)
                unit = unit or mass[1]
            else:
                # A term that would come out negative is a data question, not an emission:
                # equipment charged below its full charge usually came pre-charged (EPA: leave
                # both out), and more recovered than the equipment held is a misread amount.
                if kind == INSTALLATION and amounts["refrigerant_added"] < amounts["equipment_capacity"]:
                    needs_input.append({
                        "kind": "refrigerant_record", "key": f"{record.label}:installation",
                        "document_id": record.document_id,
                        "message": f"{record.label}: {amounts['refrigerant_added']:g} {unit} charged into new "
                                   f"equipment with a full charge of {amounts['equipment_capacity']:g} {unit}. If it "
                                   "came pre-charged, set the service type to service and the amount to what was "
                                   "added on site; otherwise correct the amounts."})
                    continue
                if kind == DISPOSAL and amounts["refrigerant_recovered"] > amounts["equipment_capacity"]:
                    needs_input.append({
                        "kind": "refrigerant_record", "key": f"{record.label}:disposal",
                        "document_id": record.document_id,
                        "message": f"{record.label}: {amounts['refrigerant_recovered']:g} {unit} recovered from "
                                   f"equipment with a full charge of {amounts['equipment_capacity']:g} {unit}. "
                                   "Open the record from Supporting documents and check both amounts."})
                    continue
                accepted = amounts
                entry = totals.setdefault(gas, {"unit": unit, "terms": dict.fromkeys(
                    ("P_N", "C_N", "P_S", "C_D", "R_D"), 0.0), "documents": [], "asks": False})
                entry["asks"] = entry["asks"] or not self._nowhere(record)
                if entry["unit"] != unit:
                    amounts = {k: fuel_units.convert_exact(v, str(unit), entry["unit"]) for k, v in amounts.items()}
                    accepted = {k: fuel_units.convert_exact(v, str(unit), entry["unit"]) for k, v in accepted.items()}
                terms = entry["terms"]
                if kind == INSTALLATION:
                    terms["P_N"] += amounts["refrigerant_added"]
                    terms["C_N"] += amounts["equipment_capacity"]
                elif kind == DISPOSAL:
                    terms["C_D"] += amounts["equipment_capacity"]
                    terms["R_D"] += amounts["refrigerant_recovered"]
                else:
                    terms["P_S"] += amounts["refrigerant_added"]
                entry["documents"].append({
                    "document_id": record.document_id, "record": record.label, "service_type": kind,
                    "quantity": amounts.get("refrigerant_added", amounts.get("refrigerant_recovered", 0.0)),
                    "unit": entry["unit"]})
                # The record's own terms, for its calculation line (``calc_trace/fugitive``).
                own = ({"P_N": amounts["refrigerant_added"], "C_N": amounts["equipment_capacity"]} if kind == INSTALLATION
                       else {"C_D": amounts["equipment_capacity"], "R_D": amounts["refrigerant_recovered"]}
                       if kind == DISPOSAL else {"P_S": amounts["refrigerant_added"]})
                main = entry["documents"][-1]["quantity"]
                self._ledger.contributions.append(Contribution(
                    "fugitive", record, (gas,), accepted.get("refrigerant_added", accepted.get("refrigerant_recovered", 0.0)),
                    main, entry["unit"], 1.0, day, day, _outside_flags(flag), terms=own,
                    **period_facts(day, day, period, record.date_missing)))
        fridge_set = inputs.refrigerant_gwp_set
        uses: list[calc.RefrigerantUse] = []
        for gas, entry in totals.items():
            ask = needs_input if entry["asks"] else []  # only a site left out has it: nothing to ask
            entered = next((e for k, e in inputs.refrigerant_gwps.items() if k.strip().lower() == gas.lower()), None)
            override: float | None = None
            # A written mixture holding a gas outside Scope 1 beside an HFC or PFC: one GWP for the whole would count it.
            found = read_refrigerant(gas)
            if found is not None and found.barred:
                named = f"{gas} names {' and '.join(found.barred)}, outside Scope 1, beside gases that count"
                ask.append(
                    {"kind": "refrigerant_record", "key": gas,
                     "message": f"{named}, so one GWP for the whole cannot be counted. In Supporting documents, give the "
                                "refrigerant each record is for."} if entered is None else
                    {"kind": "refrigerant_gwp_not_used", "key": gas,
                     "message": f"The {gas} GWP you entered ({entered[0]:,g}) is not counted: {named}. In Supporting "
                                "documents, give the refrigerant each record is for, and clear your value."})
                continue
            # One value for a whole blend cannot be split: where the blend holds an HCFC or a hydrocarbon it would count
            # them, so the components' own values count and the reviewer is told theirs is not used.
            outside = self.reference.hcfc_or_hydrocarbon_parts(gas)
            if entered is not None and outside and entry["asks"]:
                self._ledger.refrigerant_unused[gas] = (entered[0], outside)
            if entered is not None and not outside and (fridge_set is not None or entered[1] is None):
                # An entered GWP belongs to the set it was entered under and applies only under it. A plain number
                # (saved before sets were recorded) says no set, and none is assumed.
                if entered[1] is None:  # saved without a set: which one it is cannot be assumed
                    ask.append({
                        "kind": "refrigerant_gwp", "key": gas,
                        "message": f"Confirm which GWP set this refrigerant value uses: the {gas} GWP saved for this "
                                   f"engagement has no set, and the refrigerants use {fridge_set}. Enter the "
                                   f"{fridge_set} 100-year GWP for {gas}."})
                    continue
                if entered[1] == fridge_set:
                    override = entered[0]
                elif (ours := self._reference_gwp(gas, str(fridge_set))) is not None:
                    ask.append({
                        "kind": "refrigerant_gwp_not_used", "key": gas,
                        "message": f"The {gas} GWP you entered ({entered[0]:,g}, {entered[1]}) no longer applies: "
                                   f"Methodology review chose {fridge_set}. {gas} counts {ours:,.6g}."})
                else:
                    ask.append({
                        "kind": "refrigerant_gwp", "key": gas,
                        "message": f"The {gas} GWP you entered is an {entered[1]} value, and Methodology review "
                                   f"chose {fridge_set} for refrigerants. Enter the {fridge_set} 100-year GWP for {gas}."})
                    continue
            if fridge_set is None and not entry["asks"]:  # a site left out's gas alone: nothing to work or wait for
                continue
            if override is None:
                try:
                    self.reference.gwp(gas, fridge_set, source="fugitive_refrigerants")
                except EmissionFactorNotFoundError as exc:
                    ask.append({
                        "kind": "refrigerant_gwp", "key": gas, "not_in_reference": True,
                        "message": (str(exc) + f" Enter it on the {gas} calculation line." if outside else
                                    f"No {fridge_set} GWP for {gas} in Sustentra's reference data. Enter the "
                                    f"{fridge_set} 100-year GWP from the refrigerant's safety data sheet."),
                    })
                    continue
            terms = entry["terms"]
            uses.append(calc.RefrigerantUse(
                gas, entry["unit"], new_charged=terms["P_N"], new_capacity=terms["C_N"], serviced=terms["P_S"],
                retired_capacity=terms["C_D"], recovered=terms["R_D"],
                source=_reviewed_count(len(entry["documents"]), "record"), gwp_override=override,
                gwp_override_source="entered by the reviewer (safety data sheet)" if override is not None else None))
        if not uses:
            return None
        result = calc.refrigerants(uses, self.reference, gwp_set=fridge_set)
        result.details["inputs"] = [
            {"fuel": use.gas, "unit": use.unit, "quantity": result.lines[i].steps[0].result,
             "documents": totals[use.gas]["documents"]}
            for i, use in enumerate(uses)
        ]
        self._ledger.refrigerant_gwp.update({gas: dict(gwp) for gas, gwp in result.gwp.items()})
        return result

    def _reference_gwp(self, gas: str, gwp_set: str) -> float | None:
        try:
            return float(self.reference.gwp(gas, gwp_set, source="fugitive_refrigerants").value)
        except EmissionFactorNotFoundError:
            return None

    @staticmethod
    def _mass(record: ReviewedRecord, name: str) -> tuple[float, str] | None:
        """A reviewed refrigerant amount in lb or kg (ounces and grams converted)."""

        number = _number(record.reviewed(name))
        if number is None:
            return None
        unit = mass_unit(record.unit_of(name))
        if unit == "oz":
            return number / 16, "lb"
        if unit == "g":
            return number / 1000, "kg"
        return (number, unit) if unit in ("lb", "kg") else None

    @staticmethod
    def _held_summary(record: ReviewedRecord) -> bool:
        """A statement of account flagged for double counting that has no period of its own: with no period it
        would be taken for a whole year, so it counts nothing until a reviewer decides (the open item stays). "No
        period" is ``ReviewedRecord.date_missing`` (a period the reviewer rejected is none)."""

        return bool(record.best("statement_total_check") and record.date_missing)

    @staticmethod
    def _flag_line_records(lines: list[dict[str, Any]], placed: list[ReviewedRecord],
                           findings: list[dict[str, Any]]) -> None:
        """``quality`` on each record of a calculation line (its ``step1.rows[]``, and the trace's activity rows):
        the same flags as the schedule's rows (``possible_duplicate_of`` / ``overlaps_with``). A line whose records
        carry none is left exactly as it was."""

        flags = quality.flags_by_record(findings)
        if not flags:
            return
        by_candidate: dict[tuple[str, Any], list[dict[str, Any]]] = {}
        by_label: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for record in placed:
            key = quality.flags_of(flags, [record_key_of(p) for p in record.parts or [record]])
            if record.holds_total or (record.document_id, record.label) not in by_label:
                by_label[(record.document_id, record.label)] = key  # a record with no number is labelled as the total is
            for name in ("activity_quantity", "refrigerant_added"):
                field_ = record.fields.get(name)
                if field_ is not None and field_.candidate_id is not None:
                    by_candidate[(record.document_id, field_.candidate_id)] = key
        for line in lines:
            for row in (line.get("step1") or {}).get("rows") or []:
                found = by_label.get((row.get("document_id"), row.get("record"))) or by_candidate.get(
                    (row.get("document_id"), row.get("candidate_id")))
                if found:
                    row["quality"] = found
            trace = line.get("trace")
            inputs = trace.get("inputs") if isinstance(trace, dict) else None
            for item in inputs.values() if isinstance(inputs, dict) else []:
                for row in (item.get("rows") or []) if isinstance(item, dict) else []:
                    document_id, _, candidate = str(row.get("id", "")).partition("/")
                    found = by_candidate.get((document_id, candidate))
                    if found:
                        row["quality"] = found

    def _evidence_record(self, record: ReviewedRecord) -> EvidenceRecord | None:
        """A record as the data quality checks see it (extracted values count before review:
        the checks are about the documents, not the numbers)."""

        category = rollup_category(record.canonical_type_id, record.best("energy_type"))
        if category is None:
            return None
        setup = self._setup_facility(record)
        if setup:
            facility = self._label_of(setup)
        elif record.best("facility_name"):
            facility = " ".join(str(record.best("facility_name")).split())
        elif record.best("service_address"):  # no site name: the address says where, and Setup does not list it
            facility = " ".join(str(record.best("service_address")).split()) + " (not in Methodology review)"
        else:
            facility = "Facility not known"
        amounts: tuple[float | None, ...]
        if record.canonical_type_id == REFRIGERANT:
            start = end = _date(record.best("service_date"))
            item = " ".join(str(x) for x in (record.best("refrigerant_type"), record.best("equipment_id")) if x) or None
            amounts = tuple(_number(record.best(n)) for n in
                            ("refrigerant_added", "refrigerant_recovered", "equipment_capacity"))
            unit = record.unit_of("refrigerant_added")
            # The field the service type counts: a disposal has no refrigerant added (capacity and recovered count).
            kind = service_type_of(record.best("service_type"))
            wanted = {INSTALLATION: ("refrigerant_added", "equipment_capacity"),
                      DISPOSAL: ("equipment_capacity", "refrigerant_recovered")}.get(kind, ("refrigerant_added",))
            counted_field = next((n for n in wanted if n in record.fields), wanted[0])
        else:
            if record.canonical_type_id == MOBILE and not record.period_dated:
                start = end = _date(record.best("transaction_date"))
            else:
                start, end = (_date(record.shown_date("service_period_start")),
                              _date(record.shown_date("service_period_end")))
            item = None if record.canonical_type_id == ELECTRICITY else (str(record.best("fuel_type") or "") or None)
            amounts = (_number(record.best("activity_quantity")),)
            unit = record.unit_of("activity_quantity")
            counted_field = "activity_quantity"
        # A bill covers a service period; a delivery or purchase on one day is an event.
        periodic = record.canonical_type_id in (STATIONARY, ELECTRICITY, THERMAL) and not (start and end and start == end)
        account = record.best("account_number")
        meter, page, meter_kind = _meter_and_page(record)
        if not meter and start is None and end is None:  # an undated vehicle fuel row or a refrigerant register row tells itself apart by its vehicle or unit
            own = (("vehicle_or_equipment_id", "transaction_id") if record.canonical_type_id == MOBILE
                   else ("equipment_id",) if record.canonical_type_id == REFRIGERANT else ())
            found = next((str(v).strip() for n in own if (v := record.best(n)) not in (None, "")), "")
            if found:
                meter, meter_kind = found, "other"
        return EvidenceRecord(category=category, document_id=record.document_id,
                              file_name=record.file_name or record.document_id, label=record.label,
                              facility=facility, site=facility_anchor_id(setup) if setup else "", item=item, account=clean_account(account) or None if account else None,
                              start=start, end=end, amounts=amounts, unit=unit, periodic=periodic, date_missing=record.date_missing,
                              revises=str(record.best("supersedes_reference") or "") or None,
                              revises_key=_source_value(record, "supersedes_reference", "reference_key"),
                              bill_ids=tuple(_source_value(record, "activity_quantity", "bill_ids") or ()),
                              meter=meter, page=page, meter_kind=meter_kind,
                              total_check=str(record.best("statement_total_check") or "") or None,
                              supplier=str(record.best("supplier_name") or "") or None,
                              record_key=record_key_of(record),
                              count_state=("rejected" if counted_field in record.fields
                                           and record.fields[counted_field].status == "rejected"
                                           else "needs_evidence" if counted_field in record.fields
                                           and record.fields[counted_field].status == "needs_more_evidence"
                                           else "in_full" if counted_field in record.fields
                                           and record.fields[counted_field].status in REVIEWED else "not_accepted"),
                              rejected=(counted_field in record.fields
                                        and record.fields[counted_field].status in NOT_FOR_PLACEMENT))

    def _label_of(self, setup: dict[str, Any]) -> str:
        """What a facility's bills are added up under: its name, or for one that shares its name its own label."""

        return self._labels.get(facility_anchor_id(setup)) or str(setup["name"])

    def _saved_as(self, label: str) -> str:
        """The key an input for this facility is saved under: its id, or the name on the bills of one not in the list."""

        return next((anchor for anchor, its in self._labels.items() if its == label), label)

    def _counted_through(self, total: ReviewedRecord, whole: EvidenceRecord) -> list[EvidenceRecord]:
        """The records a document's accepted total counts, as the data quality checks see them: what each one says, counted
        as the total is, so a warning about them (a statement printed twice, a missing month) is there before and after
        Accept. What the reviewer corrected on the total (its fuel, place or dates) holds for its records. One whose
        quantity was rejected, or needs more evidence, says so."""

        def edited(*names: str) -> bool:
            return any(n in total.fields and total.fields[n].status == "edited" for n in names)

        corrected = cl.corrected_dates(total)
        changed: dict[str, Any] = {}
        if edited("facility_name", "service_address", "account_number", "meter_number"):
            changed["facility"] = whole.facility
            changed["site"] = whole.site
        if edited("fuel_type"):
            changed["item"] = whole.item
        out = []
        for part in total.parts:
            one = self._evidence_record(part)
            if one is None:
                continue
            if one.count_state not in ("rejected", "needs_evidence"):
                one = replace(one, count_state=whole.count_state, not_counted_reason=whole.not_counted_reason)
            if corrected is not None:
                one = replace(one, corrected=cl.dates_within((one.start, one.end), corrected))
            out.append(replace(one, **changed))
        return out

    def _added_under(self, record: ReviewedRecord) -> str:
        """The facility an electricity or steam bill is added up under: its facility's label, else what the bill says."""

        setup = self._setup_facility(record)
        return self._label_of(setup) if setup else " ".join(
            str(record.best("facility_name") or record.best("service_address") or "Unnamed facility").split())

    def _apart(self, label: str, record: ReviewedRecord, counted: set[str]) -> str:
        """A left-out bill under a label a counted bill also has (the same name at another address) gets its own, as two
        facilities of one name do: else the two add up as one, and take certificates as one."""

        if label not in counted or not self._nowhere(record):
            return label
        address = (self._setup_facility(record) or {}).get("address")
        return with_address(label, address) if address else f"{label} (2)"

    def _left_out(self, record: ReviewedRecord) -> bool:
        """Whether the bill is at a site the accepted facility list left out."""

        return bool(self._left_out_ids) and bool((self._setup_facility(record) or {}).get(EXCLUDED_SITE))

    def _heat_beside(self, records: list[ReviewedRecord], inputs: RecalculationInputs, counted: set[str]) -> None:
        """A left-out site's steam billed by weight on a line of several facilities takes the heat content of a counted
        one there: it counts at 0% either way, and the line's working then has one heat content and waits for none."""

        beside: dict[str, float] = {}  # line key -> a counted facility's heat content
        theirs: list[tuple[str, str]] = []
        for record in (r for r in records if r.canonical_type_id == THERMAL):
            line = self._filed_on(record)
            if line is None or not cl.spans_facilities(line):
                continue
            facility = self._apart(self._added_under(record), record, counted)
            heat = inputs.steam_heat_content.get(facility)
            if self._nowhere(record):
                theirs.append((line.key, facility))
            elif heat is not None:
                beside.setdefault(line.key, heat)
        found = {facility: beside[key] for key, facility in theirs if key in beside}
        if found:
            inputs.steam_heat_content = {**inputs.steam_heat_content, **found}

    def _filed_on(self, record: ReviewedRecord) -> cl.CalculationLine | None:
        filing = getattr(self, "_filing", None)
        return filing.known.get(self._line_of(record) or "") if filing is not None else None

    def _nowhere(self, record: ReviewedRecord) -> bool:
        """A bill of a site left out that counts nowhere: every one but a bill a reviewer put on the line of a facility
        in the list. It asks nothing and takes no certificates."""

        if not self._left_out(record):
            return False
        line = self._filed_on(record)
        return line is None or line.anchor_kind != "facility" or line.facility_id in self._left_out_ids

    def _aside(self, record: ReviewedRecord, quantity: float) -> bool:
        """A bill that counts nowhere and is kept out of every sum: a credit, which would net the other sites' bills down,
        or one on a Setup vehicle group's line, which counts at no share."""

        if not self._nowhere(record):
            return False
        line = self._filed_on(record)
        return quantity < 0 or (line is not None and line.anchor_kind == "vehicle_group"
                                and not cl.spans_facilities(line))

    def _setup_facility(self, record: ReviewedRecord) -> dict[str, Any] | None:
        """The reviewer's facility for the bill's document, else a clear name/address match."""

        return place_on_facility(self._facilities, self._decisions, record.document_id, record,
                                 self._company).facility

    # =================================================================================
    # Totals and comparison
    # =================================================================================
    @staticmethod
    def _gate_response(response: dict[str, Any], gated: Mapping[str, list[str]],
                       reasons: Mapping[str, str], lacking: set[str]) -> None:
        """Claire's Q2: the comparisons and the rollup figures that read a category waiting for Methodology review are
        not recalculated, with the reason, never a 0. The rollup is emptied per scope: every node of a scope with a
        waiting category, and the inventory totals that add that scope; a scope with nothing waiting keeps its figures."""

        unread = (response.get("methodology_gate") or {}).get("unread")
        text = " ".join(dict.fromkeys(reasons.get(k) or methodology_gate.message(v, unread) for k, v in gated.items()))

        def code_of(names: tuple[str, ...]) -> str:
            held = [n for n in names if n in gated]
            return rollup.NO_FACTOR if held and all(n in lacking for n in held) else methodology_gate.REASON

        reads_of = {**SCOPE_CATEGORIES,
                    "inventory_location": SCOPE_CATEGORIES["scope1"] + SCOPE_CATEGORIES["scope2_location"],
                    "inventory_market": SCOPE_CATEGORIES["scope1"] + SCOPE_CATEGORIES["scope2_market"]}
        for item in response["comparisons"]:
            key = str(item.get("key"))
            reads = COMPARISON_CATEGORIES.get(key, ())
            if item["status"] in ("not_in_scope", "not_recalculated") or not any(n in gated for n in reads):
                continue
            code = code_of(reads)
            item["status"], item["reason"] = "not_recalculated", code
            item["message"] = (text if code == methodology_gate.REASON
                               else " ".join(dict.fromkeys(reasons[n] for n in reads if n in gated)))
            item["recalculated"] = item["difference"] = item["difference_pct"] = None
        scopes = {name for name, names in SCOPE_CATEGORIES.items() if any(n in gated for n in names)}
        if scopes & {"scope1", "scope2_location"}:
            scopes.add("inventory_location")
        if scopes & {"scope1", "scope2_market"}:
            scopes.add("inventory_market")
        emptied: set[str] = set()
        def worked_beside(key: str) -> bool:
            """A category's own node, worked, in a scope held only for a factor another category lacks."""

            node = rollup.NODE_BY_KEY[key]
            if node.kind != "category" or any(n in gated and n not in lacking for n in reads_of[node.scope]):
                return False
            reads = [backend.get(node.basis) or backend.get("location")
                     for backend in (rollup.SOURCE_BY_KEY[t.split(":", 1)[1]].backend for t in node.terms)]
            return not any(name in gated for name in reads)

        for key, node in response["rollup"]["nodes"].items():
            if node.get("scope") not in scopes or worked_beside(key):
                continue
            emptied.add(key)
            node["co2e_t"], node["status"], node["lower_bound"] = None, "incomplete", False
            # no total, so nothing in it is "counted as 0": it waits for Methodology review (R-6 notes read this)
            node["counted_as_zero"], node["includes_counted_as_zero"] = [], False
            node["reason"] = code_of(reads_of[node["scope"]])
            if "mass_t" in node:
                node["mass_t"] = None
            if isinstance(node.get("gases"), dict):
                node["gases"] = {g: {k: None for k in v} if isinstance(v, dict) else None
                                 for g, v in node["gases"].items()}
        for output in response["rollup"]["final_outputs"]:
            if output["status"] != "not_in_scope" and output.get("node") in emptied:
                output["status"] = "incomplete"
                output["reason"] = response["rollup"]["nodes"][output["node"]]["reason"]
                output["recalculated"] = output["difference"] = output["difference_pct"] = None
                output["within_threshold"] = None
                if "candidates" in output:
                    output["candidates"] = {k: None for k in output["candidates"]}
        # A check of a total that waits compares nothing: no total, no sum, with the reason (never a sum counting 0)
        for check in response["rollup"].get("checks") or []:
            if _check_total_node(str(check.get("key"))) in emptied:
                check["total"] = check["sum"] = check["ok"] = None
                check["reason"] = response["rollup"]["nodes"][_check_total_node(str(check.get("key")))]["reason"]
        # rollup.categories[] carries no figure of its own (status and open items only): a waiting category was already
        # passed in as None, so it reads not built / incomplete there; nothing to empty.

    # the rollup source each calculation line feeds: (counts_toward, level2_key or None for any)
    _SOURCE_OF_LINE = {"stationary_combustion": ("stationary", None), "mobile_combustion": ("mobile", None),
                       "fugitive_refrigerants": ("fugitive", None), "purchased_steam": ("steam", None),
                       "purchased_electricity": ("purchased_energy", "electricity"),
                       "purchased_heating": ("purchased_energy", "heating"),
                       "purchased_cooling": ("purchased_energy", "cooling")}

    @classmethod
    def _mark_awaiting_methodology(cls, response: dict[str, Any], gated: Mapping[str, list[str]], worked: set[str],
                                   lines: list[dict[str, Any]], reasons: Mapping[str, str] = {},
                                   lacking: frozenset[str] | set[str] = frozenset()) -> None:
        """A rollup category whose figure waits for Methodology review reads ``awaiting_methodology`` (with the gate's
        message), not ``no_evidence``: it has evidence (a category worked before the gate emptied it, or a calculation
        line holding records even if no figure came out of it, or a period-blocked run), only the CO2e is held back.
        A category with no evidence at all keeps its status."""

        def has_records(source_key: str) -> bool:
            towards, level2 = cls._SOURCE_OF_LINE.get(source_key, (None, None))
            if towards is None:
                return False
            seen: set[str] = set()
            for line in lines:
                # the lines the verification panel lists: its adapter skips the rest, so the status must too
                key = line.get("key")
                if not key or key in seen:  # never a missing or repeated key
                    continue
                if (line.get("counts_toward") != towards or line.get("locked") or line.get("category") == "biogenic"
                        or line.get("excluded_from_boundary") or line.get("share_unmapped")):
                    continue
                if level2 is not None and str(line.get("level2_key") or "").lower() != level2:
                    continue
                seen.add(str(key))
                if (line.get("step1") or {}).get("rows"):
                    return True
            return False

        for key, source in response["rollup"]["categories"].items():
            names = [name for name in (source.get("backend_categories") or {}).values() if name in gated]
            if not names or source.get("status") not in ("no_evidence", "awaiting_inputs"):
                continue
            if not (any(name in worked for name in names) or has_records(key)):
                continue
            waiting = sorted({c for name in names for c in gated[name]})
            source["status"] = methodology_gate.AWAITING_STATUS
            source["reason"] = rollup.NO_FACTOR if all(n in lacking for n in names) else methodology_gate.REASON
            source["message"] = " ".join(dict.fromkeys(reasons[n] for n in names if n in reasons)) \
                or methodology_gate.message(waiting, (response.get("methodology_gate") or {}).get("unread"))

    @staticmethod
    def _scope_totals(categories: dict[str, calc.CategoryResult | None]) -> dict[str, Any]:
        def combine(names: tuple[str, ...]) -> dict[str, Any] | None:
            parts = [(name, part) for name in names if (part := categories.get(name)) is not None]
            if not parts:
                return None
            return {
                "total_co2e": sum(part.total_co2e for _, part in parts),
                "mass_t": {g: sum(part.total_mass_t.get(g, 0.0) for _, part in parts) for g in calc.GASES},
                "co2e_t": {g: sum(part.total_co2e_t.get(g, 0.0) for _, part in parts) for g in calc.GASES},
                "biogenic_co2_t": sum(part.biogenic_co2_t for _, part in parts),
                "categories": [name for name, _ in parts],
            }

        return {
            "scope1": combine(("stationary_combustion", "mobile_combustion", "fugitive_refrigerants")),
            "scope2_location": combine(("purchased_electricity_location_based", "purchased_steam_location_based",
                                        "purchased_heating_location_based")),
            "scope2_market": combine(("purchased_electricity_market_based", "purchased_steam_market_based",
                                      "purchased_heating_market_based")),
        }

    @staticmethod
    def _comparisons(inputs: RecalculationInputs, totals: dict[str, Any],
                     categories: dict[str, calc.CategoryResult | None], incomplete: bool,
                     tolerance: float = calc.COMPARISON_TOLERANCE_PCT,
                     not_in_scope: frozenset[str] = frozenset()) -> list[dict[str, Any]]:
        scope1, s2_location, s2_market = totals["scope1"], totals["scope2_location"], totals["scope2_market"]

        def total_of(part: dict[str, Any] | None) -> float | None:
            return part["total_co2e"] if part else None

        def gas(part: dict[str, Any] | None, name: str) -> float | None:
            return part["mass_t"][name] if part else None

        def category(name: str) -> float | None:
            result = categories.get(name)
            return result.total_co2e if result is not None else None

        recalculated: dict[str, float | None] = {
            "scope1_total": total_of(scope1),
            "scope1_co2": gas(scope1, "CO2"), "scope1_ch4": gas(scope1, "CH4"), "scope1_n2o": gas(scope1, "N2O"),
            "scope2_location_total": total_of(s2_location),
            "scope2_market_total": total_of(s2_market),
            "scope2_co2": gas(s2_location, "CO2"), "scope2_ch4": gas(s2_location, "CH4"),
            "scope2_n2o": gas(s2_location, "N2O"),
            "biogenic_co2": scope1["biogenic_co2_t"] if scope1 else None,
            "stationary_combustion_total": category("stationary_combustion"),
            "mobile_combustion_total": category("mobile_combustion"),
            "fugitive_total": category("fugitive_refrigerants"),
            "purchased_electricity_total": category("purchased_electricity_location_based"),
            "purchased_steam_total": category("purchased_steam_location_based"),
            "purchased_heating_total": category("purchased_heating_location_based"),
        }
        out = []
        for key, label, row, unit in DATA_POINTS:
            reported = inputs.reported.get(key)
            value = recalculated.get(key)
            if key in ("scope1_hfcs", "scope1_pfcs", "scope1_sf6"):
                item = {"data_point": label, "reported": reported, "recalculated": None, "difference": None,
                        "difference_pct": None, "status": "not_recalculated"}
            elif value is None:
                item = {"data_point": label, "reported": reported, "recalculated": None, "difference": None,
                        "difference_pct": None, "status": "no_evidence"}
            elif math.isnan(value):  # a factor is missing (market-based): no total, never a part of one
                item = {"data_point": label, "reported": reported, "recalculated": None, "difference": None,
                        "difference_pct": None, "status": "not_recalculated", "reason": rollup.NO_FACTOR,
                        "message": getattr(categories.get("purchased_electricity_market_based"), "details", {}).get(
                            "residual_unread", NO_MARKET_FACTOR)}
            else:
                item = calc.compare(label, reported, value, tolerance)
            if key in not_in_scope:  # Setup says the engagement does not cover it: shown, never judged
                item["status"] = "not_in_scope"
                item.pop("reason", None)
                item.pop("message", None)
            item.update({"key": key, "workbook_row": row, "unit": unit,
                         "inputs_incomplete": incomplete and item["status"] not in ("not_recalculated", "not_in_scope")})
            out.append(item)
        return out
