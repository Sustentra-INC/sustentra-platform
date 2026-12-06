"""The emission factor source of a calculation (BE-11e): per scope from the Methodology review, per line as an override.

Three sources are loaded (``emission_factor_loader``): ``epa_ghg_hub_2025`` (the default), ``epa_ghg_hub_2024`` and
``epa_40cfr98_subpart_c``.

* **Per scope.** Each Scope 1 / Scope 2 factor row of the Methodology review (``factor:scope1:*``, ``factor:scope2:*``)
  holds the company's free text (``database``, ``edition``), kept as it is, and may hold a structured ``source_id``.
  A confirmed (accepted or edited) row names the scope's source: its ``source_id`` when set, else the id the free text
  maps to (``normalise``). With no confirmed row, or text that maps to none of the three, the scope keeps
  ``epa_ghg_hub_2025`` and says why (``flag``), so an engagement with no structured choice calculates exactly as
  before. When a scope's rows name more than one source, the first names the scope and the others are listed
  (``other_source_ids``) for a line to pick.
* **Per line.** A line's ``ef_source`` choice (a decision on the line, the way steam's ``ef_option`` is one) switches
  the line to another source: every gas of the line, and with it the line, its category and its scope totals.
* **Matching.** A factor row is found by emission category, then fuel, then gas, then unit (``availability``). A source
  with no row for the fuel, no value for a gas, or no factor in the unit the line is measured in gives no factor:
  the line is never calculated from another source in its place. It is reported (``NO_FACTOR``) for the reviewer to
  pick a source.

The GWP set is engagement-wide (Methodology) and is not touched here.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain import fuel_units
from backend.app.reference.emission_factor_loader import (  # noqa: F401 - DEFAULT_SOURCE_ID is re-read by decisions
    DEFAULT_SOURCE_ID, SOURCE_EDITIONS, SOURCE_PATHS, EmissionFactorNotFoundError,
    emission_factor_source, fuel_key,
)
from backend.app.services import workpaper_item_service

KIND = "methodology"
SOURCE_IDS: tuple[str, ...] = tuple(SOURCE_PATHS)
SCOPES = ("s1", "s2")
ROW_PREFIX = {"s1": "factor:scope1", "s2": "factor:scope2"}
SCOPE_LABEL = {"s1": "Scope 1", "s2": "Scope 2"}
SHORT_LABEL = {"epa_ghg_hub_2025": "EPA GHG Emission Factors Hub 2025",
               "epa_ghg_hub_2024": "EPA GHG Emission Factors Hub 2024",
               "epa_40cfr98_subpart_c": "40 CFR Part 98 Subpart C (Tables C-1 and C-2)"}
SHORT_EDITION = {"epa_ghg_hub_2025": "2025", "epa_ghg_hub_2024": "2024", "epa_40cfr98_subpart_c": "eCFR 2026-11-25"}
CHOICE_ID = "ef_source"  # the line choice
STATIONARY = "stationary_combustion"  # the emission category the factor tables below are for

NO_FACTOR = "no_factor_in_source"  # the coded reason: the chosen source has no factor for the fuel, gas or unit
GAS_KEYS = {"CO2": ("co2_kg_per_mmbtu", "co2_kg_per_unit"), "CH4": ("ch4_g_per_mmbtu", "ch4_g_per_unit"),
            "N2O": ("n2o_g_per_mmbtu", "n2o_g_per_unit")}
GASES = tuple(GAS_KEYS)

# Why a scope runs on the default: no decision, the text maps to no source, or a decision that did not drive it.
NO_DECISION, UNMAPPED, SEVERAL, AMBIGUOUS = "no_decision", "unmapped", "several_sources", "ambiguous"
# what a line and its trace say when the scope's source is not a confirmed Methodology decision
UNCONFIRMED_FLAG, AMBIGUOUS_FLAG = "ef_source_unconfirmed", "ef_source_ambiguous"
FOLLOW_SCOPE = "follow_scope"  # a line's stored choice to follow its scope's source (no pick of its own)

_CFR = re.compile(r"\b(40\s*cfr|cfr\s*(part\s*)?98|part\s*98|subpart\s*c|c-1|c-2)\b", re.I)
_HUB = re.compile(r"\b(hub|ghg\s+emission\s+factors|emission\s+factors\s+hub)\b", re.I)
_YEAR = re.compile(r"(?<!\d)(20\d\d)(?!\d)")


def names_several(database: Any, edition: Any = None) -> bool:
    """True when the free text names more than one of the sources (the Hub and 40 CFR 98): it is ambiguous."""

    text = f"{database or ''} {edition or ''}"
    return bool(_CFR.search(text)) and bool(_HUB.search(text))


def normalise(database: Any, edition: Any = None) -> str | None:
    """The source id a Methodology row's free text names, or None when it names none of the three, or more than one.

    "40 CFR Part 98 Subpart C" is Subpart C whatever the edition. The EPA Hub is read by its edition year: 2025 or
    2024; any other year anywhere in the text, or none, is None. Text that names both the Hub and 40 CFR 98 is
    ambiguous and maps to nothing (``names_several``). It never guesses: the scope keeps the default and says so."""

    text = f"{database or ''} {edition or ''}"
    if names_several(database, edition):
        return None
    if _CFR.search(text):
        return "epa_40cfr98_subpart_c"
    if not _HUB.search(text):
        return None
    found = set(_YEAR.findall(text))
    if len(found) == 1 and found <= {"2024", "2025"}:
        return "epa_ghg_hub_2025" if "2025" in found else "epa_ghg_hub_2024"
    return None


def label_of(source_id: str) -> str:
    return SHORT_LABEL.get(source_id, source_id)


def edition_of(source_id: str) -> str:
    return SOURCE_EDITIONS.get(source_id, source_id)


# --- the scope's source, from the Methodology review ---------------------------------------------------------
def _confirmed(record: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not record or record.get("removed"):
        return None
    decision = record.get("decision") or {}
    value = decision.get("value")
    if decision.get("status") in ("accepted", "edited") and isinstance(value, Mapping):
        return dict(value)
    return None


def line_flag(flag: str | None, origin: str) -> str | None:
    """The code a line and its trace carry when the scope's source is no confirmed Methodology decision."""

    if origin == "methodology":
        return None
    return AMBIGUOUS_FLAG if flag == AMBIGUOUS else UNCONFIRMED_FLAG


def default_scope(scope: str, flag: str = NO_DECISION) -> dict[str, Any]:
    return {"scope": scope, "source_id": DEFAULT_SOURCE_ID, "origin": "default", "flag": flag, "row": None,
            "label": label_of(DEFAULT_SOURCE_ID), "text": None, "other_source_ids": [], "unmapped_text": []}


def default_choice() -> dict[str, dict[str, Any]]:
    """Every scope on the default: what an engagement with no structured choice calculates with."""

    return {scope: default_scope(scope) for scope in SCOPES}


def scope_choice(records: Mapping[str, Mapping[str, Any]], scope: str) -> dict[str, Any]:
    """One scope's source from the stored Methodology records (rows in stored order, oldest first)."""

    prefix = ROW_PREFIX[scope]
    rows = [(k, v) for k, r in records.items() if k.startswith(f"{prefix}:") and (v := _confirmed(r)) is not None]
    if not rows:
        return default_scope(scope)
    mapped: list[tuple[str, str, str]] = []  # (row id, source id, the row's own words)
    unmapped: list[str] = []
    ambiguous = False
    for row_id, value in rows:
        words = " ".join(str(value.get(k) or "").strip() for k in ("database", "edition")).strip()
        explicit = value.get("source_id")
        found = explicit if explicit in SOURCE_IDS else normalise(value.get("database"), value.get("edition"))
        if found is None:
            unmapped.append(words)
            ambiguous = ambiguous or (explicit not in SOURCE_IDS and names_several(value.get("database"),
                                                                                    value.get("edition")))
        else:
            mapped.append((row_id, found, words))
    if not mapped:
        out = default_scope(scope, AMBIGUOUS if ambiguous else UNMAPPED)
        out.update(row=rows[0][0], text=" ".join(unmapped[0].split()) or None, unmapped_text=unmapped)
        return out
    first_id, first, words = mapped[0]
    others = [s for s in dict.fromkeys(m[1] for m in mapped) if s != first]
    return {"scope": scope, "source_id": first, "origin": "methodology", "flag": SEVERAL if others else None,
            "row": first_id, "label": label_of(first), "text": words or None, "other_source_ids": others,
            "unmapped_text": unmapped}


def choice_from_records(records: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    return {scope: scope_choice(records, scope) for scope in SCOPES}


async def load_choice(db: AsyncSession, engagement_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    rows = await workpaper_item_service.list_items(db, engagement_id, KIND)
    return choice_from_records({str(r["item_key"]): r["payload"] for r in rows
                                if str(r["item_key"]).startswith(tuple(f"{p}:" for p in ROW_PREFIX.values()))})


def of_engagement(engagement: Mapping[str, Any] | None, scope: str = "s1") -> dict[str, Any]:
    """The scope's choice as a caller attached it (``methodology_ef_sources``), the default when none was."""

    attached = (engagement or {}).get("methodology_ef_sources")
    found = attached.get(scope) if isinstance(attached, Mapping) else None
    if not isinstance(found, Mapping) or found.get("source_id") not in SOURCE_IDS:
        return default_scope(scope)
    return dict(found)


# --- a line's override, from its decisions ----------------------------------------------------------------
STREAM = f"choice|{CHOICE_ID}|"


def line_override(records: Mapping[str, Mapping[str, Any]] | None) -> str | None:
    """The source a reviewer pinned a line to: the value of an accepted or edited ``ef_source`` decision that names
    one of the loaded sources and was made with a reason. Anything else follows the scope: ``follow_scope`` (the
    reviewer switched the line back), and a pick with no reason, which is what a pick of the scope's own source was
    (a source other than the scope's needs a reason). Checked here, at every recompute, not only when it is posted."""

    record = (records or {}).get(STREAM)
    decision = record.get("decision") if isinstance(record, Mapping) else None
    if not isinstance(decision, Mapping) or decision.get("status") not in ("accepted", "edited"):
        return None
    value = decision.get("value")
    if not isinstance(value, str) or value not in SOURCE_IDS or not str(decision.get("reason") or "").strip():
        return None
    return value


def has_decision(records: Mapping[str, Mapping[str, Any]] | None) -> bool:
    """True when a decided ``ef_source`` choice of any kind is stored for the line."""

    record = (records or {}).get(STREAM)
    decision = record.get("decision") if isinstance(record, Mapping) else None
    return isinstance(decision, Mapping) and decision.get("status") in ("accepted", "edited")


def hhv_available(records: Mapping[str, Mapping[str, Any]] | None, unit: str) -> float | None:
    """The heat content (MMBtu per ``unit``) a reviewer decided for the line, or None. A line's heat content for factor
    matching is ``calc_trace.stationary.matching_hhv``, which takes this first and then the line's accepted bill heat
    content (C6)."""

    record = (records or {}).get("input|hhv|recomputed")
    decision = record.get("decision") if isinstance(record, Mapping) else None
    if not isinstance(decision, Mapping) or decision.get("status") not in ("accepted", "edited"):
        return None
    value, given = decision.get("value"), str(decision.get("unit") or "")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    if given and given.replace(" ", "") not in (f"MMBtu/{unit}", f"MMBtuper{unit}"):
        return None
    return float(value)


# --- matching a factor row: category -> fuel -> gas -> unit ---------------------------------------------------
HHV_IMPLAUSIBLE = "hhv_implausible"  # the coded reason: the line's heat content is outside what EPA's own figure allows


def reason_of(missing: str | None) -> str:
    return HHV_IMPLAUSIBLE if missing == "hhv" else NO_FACTOR


def hhv_range(fuel: str, unit: str) -> tuple[float, float, float] | None:
    """(low, high, typical): the heat content (MMBtu per ``unit``) a line's Eq. 2 may take for ``fuel``, from EPA's
    typical figure and the band a site HHV is held to (``stationary.HHV_BAND``), or None with no figure to check."""

    from backend.app.services.calc_trace.stationary import HHV_BAND

    try:
        typical = emission_factor_source(DEFAULT_SOURCE_ID).stationary_fuel_by_key(fuel_key(fuel)).get(
            "heat_content_hhv") or {}
    except EmissionFactorNotFoundError:
        typical = {}
    per = str(typical.get("unit", "")).split(" per ", 1)[-1]
    canonical = {"short ton": "short_ton", "scf": "scf", "gallon": "gal"}.get(per, per)
    if not typical.get("value") or canonical != unit:
        return None
    value = float(typical["value"])
    return HHV_BAND[0] * value, HHV_BAND[1] * value, value


def hhv_problem(fuel: str, unit: str, value: float) -> str | None:
    """None when a heat content (MMBtu per ``unit``) may drive a line's Eq. 2, else why not. The same check as a site HHV
    on the Hub path (``stationary.check_site``): within 0.5x to 2x of EPA's typical heat content for the fuel (a
    Btu / MMBtu slip is not); with no typical figure to check against it cannot be taken."""

    found = hhv_range(fuel, unit)
    if found is None:
        return f"No reference heat content for {fuel} per {unit} to check {value:g} against."
    low, high, typical = found
    if not low <= value <= high:
        return (f"A heat content of {value:g} MMBtu per {unit} is outside {low:g} to {high:g}, around the "
                f"{typical:g} EPA gives for {fuel}. Check the unit (MMBtu, not Btu), then correct it on this line.")
    return None


HHV_HINT = "enter the fuel's heat content (HHV) on this line to use Eq. 2, or choose another factor source for this line."


def mixed_line_why(why: str, source_id: str, fuel: str, printed: str) -> str:
    """G2: on a line that mixes units the heat content cannot be entered (the line offers no HHV input), so the open item
    for a per-MMBtu-only source says to move the bills in that unit to their own line first."""

    if HHV_HINT not in why:
        return why
    units = printed or "that unit"
    return why.replace(HHV_HINT, (f"move the {units} bills of {fuel} to their own calculation line and enter the fuel's "
                                  "heat content (HHV) there to use Eq. 2, or choose another factor source for this "
                                  "line."))


@dataclass(frozen=True)
class Availability:
    available: bool
    missing: str | None = None  # "category" | "fuel" | "gas" | "unit" | "hhv"
    why: str | None = None
    basis: str | None = None  # "per_energy" | "per_unit" when available


def _unit_name(unit: str) -> str:
    return {"gal": "gallon", "scf": "scf", "short_ton": "short ton", "MMBtu": "MMBtu"}.get(unit, unit)


def availability(source_id: str, fuel: str, unit: str, category: str = STATIONARY,
                 hhv: float | None = None) -> Availability:
    """Whether ``source_id`` has a factor for every gas of ``fuel`` in ``unit`` (the unit the line is measured in,
    one of ``fuel_units``): the category, then the fuel, then each gas, then the unit. Never a nearest match.
    The equation decides the basis: a quantity in a physical unit takes the per-unit factor (Eq. 1); where the source
    has none, a heat content for the line (``hhv``, per ``unit``) opens Eq. 2, which takes the per-MMBtu factors."""

    name = label_of(source_id)
    if category != STATIONARY:
        return Availability(False, "category", f"{name} is used for stationary combustion factors only.")
    try:
        row = emission_factor_source(source_id).stationary_fuel_by_key(fuel_key(fuel))
    except EmissionFactorNotFoundError:
        return Availability(False, "fuel", f"{name} has no factor for {fuel}.")
    try:
        dimension = fuel_units.dimension_of(unit)
    except fuel_units.UnitError:
        return Availability(False, "unit", f"{name} has no factor for a quantity in {unit}.")
    if dimension == fuel_units.ENERGY:
        table, basis, index = row.get("per_energy") or {}, "per_energy", 0
    else:
        per_unit = row.get("per_unit")
        if not per_unit and hhv is not None and all(row.get("per_energy", {}).get(k[0]) is not None
                                                      for k in GAS_KEYS.values()):
            wrong = hhv_problem(fuel, unit, hhv)  # every heat content that drives a number is checked, here
            if wrong is not None:
                return Availability(False, "hhv", wrong)
            return Availability(True, basis="per_energy_eq2")
        if not per_unit:
            return Availability(False, "unit", (
                f"{name} has no per-{_unit_name(unit)} factor for {fuel}: it publishes per-MMBtu factors only. "
                f"Enter the quantity as energy (MMBtu), {HHV_HINT}"))
        epa_unit = {"short ton": "short_ton", "scf": "scf", "gallon": "gal"}.get(str(per_unit.get("unit")))
        if epa_unit is None or fuel_units.dimension_of(epa_unit) != dimension:
            return Availability(False, "unit", (
                f"{name} gives {fuel} per {per_unit.get('unit')}, which a quantity in {_unit_name(unit)} "
                "cannot be converted to without a heat content."))
        table, basis, index = per_unit, "per_unit", 1
    for gas, keys in GAS_KEYS.items():
        if table.get(keys[index]) is None:
            return Availability(False, "gas", f"{name} has no {gas} factor for {fuel} in {_unit_name(unit)}.")
    return Availability(True, basis=basis)


def issue(source_id: str, fuel: str, unit: str, why: str, missing: str, hhv: float | None = None) -> dict[str, Any]:
    """The open item of a line a source cannot calculate: the coded reason, what is missing, and the sources that can."""

    found = hhv_range(fuel, unit) if missing in ("hhv", "unit") else None
    extra: dict[str, Any] = {}
    if missing == "hhv" and hhv is not None:
        extra["entered"] = hhv
    if found is not None:
        extra["expected_range"] = [found[0], found[1]]
    return {**extra, "reason": reason_of(missing), "missing": missing, "ef_source": source_id, "fuel": fuel, "unit": unit, "message": why,
            "options": [s for s in SOURCE_IDS if s != source_id and availability(s, fuel, unit, hhv=hhv).available]}
