"""2025 GHG Emission Factors Hub: emission factor and GWP lookups.

Reads reference-data/emission-factors/epa_ghg_emission_factors_hub_2025.json, which
``backend/scripts/build_emission_factor_reference.py`` generates from the EPA workbook
(reference-data/emission-factors/source/). Every lookup returns the factor together
with its source (EPA table and workbook row) so a calculation can cite it.

Lookups never guess: an unknown fuel, subregion, vehicle or gas raises
``EmissionFactorNotFoundError`` naming what was asked for.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend.app.domain.refrigerants import read_refrigerant

_EF_DIR = Path(__file__).resolve().parents[3] / "reference-data" / "emission-factors"

SOURCES_PATH = _EF_DIR / "sources.json"
# The tables a source can supply (``supplies`` in sources.json).
TABLES = ("stationary", "mobile", "steam_heat", "electricity_location", "electricity_residual")


@lru_cache(maxsize=1)
def source_catalog() -> dict[str, dict[str, Any]]:
    """Every emission factor source of ``sources.json`` by id, in file order: the offered ones, those whose values are
    not loaded yet (``available`` false) and the retired ones."""

    data = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    for entry in data["sources"]:
        bad = [t for t in entry["supplies"] if t not in TABLES]
        if bad:
            raise ValueError(f"sources.json: {entry['id']} supplies unknown table(s) {bad}.")
        if entry["available"] and not entry.get("data_file"):
            raise ValueError(f"sources.json: {entry['id']} is available but has no data_file.")
        out[entry["id"]] = entry
    return out


# The default stays Hub 2025.
DEFAULT_SOURCE_ID = next(s["id"] for s in source_catalog().values() if s.get("default"))
# Every id a stored decision may name (offered, not loaded yet, retired).
KNOWN_SOURCE_IDS: tuple[str, ...] = tuple(source_catalog())
# The sources whose values are loaded: a calculation can read them (retired ones included, for engagements that
# accepted them). An unavailable source is never in here, so it can never be read for a number.
SOURCE_PATHS: dict[str, Path] = {
    s["id"]: _EF_DIR / s["data_file"] for s in source_catalog().values() if s["available"]
}
# The sources the list offers: loaded and not retired.
OFFERED_SOURCE_IDS: tuple[str, ...] = tuple(
    s["id"] for s in source_catalog().values() if s["available"] and not s["retired"])
# Per source, the edition text a trace cites (the Year column is gone from the list; a trace still cites it).
SOURCE_EDITIONS: dict[str, str] = {s["id"]: s["citation"] for s in source_catalog().values()}
DEFAULT_PATH = SOURCE_PATHS[DEFAULT_SOURCE_ID]
FUEL_KEY_MAP_PATH = _EF_DIR / "fuel_key_map.json"

AR6_LIBRARY_PATH = (
    Path(__file__).resolve().parents[3] / "reference-data" / "config" / "libraries" / "emission_factor_library.json"
)

# EPA physical-unit labels -> canonical units in backend.app.domain.fuel_units.
EPA_UNIT_TO_CANONICAL = {"short ton": "short_ton", "scf": "scf", "gallon": "gal"}

# GWP sets the recalculation can use. AR5 is EPA Hub 2025 Table 11 (the set in the GHG
# Required Data workbook's worked examples); AR6 is the combustion set in
# reference-data/config/libraries/emission_factor_library.json; AR4 is the three combustion
# gases in reference-data/emission-factors/ipcc_ar4_gwp.json (the Hub JSON and the library hold no AR4 values).
# The engagement chooses one. This is the one list of the sets: other modules import it.
GWP_SETS = ("AR4", "AR5", "AR6")
# What the GWP values are called wherever one is cited (Claire's file name, 16 Dec 2026).
GWP_DATABASE = "GWP (Global-Warming-Potential) Values (August 2024)"


# Gases the GWP file words differently from the Hub's row name and formula.
_PDF_NAMES = {"PFC-318": "PFC-C-318 (PFC-318)", "PFC-31-10": "PFC-31-10 (n-C4F10)", "PFC-41-12": "PFC-41-12 (n-C5F12)",
              "PFC-51-14": "PFC-51-14 (n-C6F14)"}


def gwp_file_cite(name: str, formula: str | None, gwp_set: str) -> str:
    """How a single gas's GWP is cited: the file's name, the gas, the set. The file is one unnumbered table (AR4, AR5 and
    AR6 columns) with no table or row numbers, so none is given. Methane is the file's non-fossil row."""

    if formula == "CH4":  # the file words methane by origin; the fossil value is cited by ``methane_gwp``
        name = "Methane – non-fossil"
    if name in _PDF_NAMES:
        gas = _PDF_NAMES[name]
    else:
        gas = f"{name} ({formula})" if formula and formula.lower() not in name.lower() else name
    return f"{GWP_DATABASE}, {gas}, {gwp_set}"
DEFAULT_GWP_SET = "AR5"  # the base file's own set (and the calculator's signature default): never a choice for an engagement
# No emission factor source (none accepted, or the accepted one cannot be read): ``emission_factor_source(NO_SOURCE)``
# keeps the base file's structure (fuel names, units, categories) with every factor unknown (NaN), so a figure that
# needs a factor cannot come out as a number. The recalculation serves an unknown figure as null, never 0.
NO_SOURCE = ""
NO_SOURCE_NAME = "no emission factor source"

# The fixed rule for the methane GWP (Claire, 24 Dec; "Methane GWP Instructions", GWP Values document, page 1):
# the fossil value is for fugitive emissions from fossil fuel sources (oil and gas systems, coal mining) and for
# industrial processes whose methane carbon is fossil (carbide, ethylene production); every other source, combustion of
# fossil fuels included, takes the non-fossil value. Every emission source is listed: a new one is added here with its
# origin before it can be calculated.
FOSSIL_METHANE, NON_FOSSIL_METHANE = "fossil", "non_fossil"
METHANE_ORIGIN: dict[str, str] = {
    "oil_and_gas_fugitive": FOSSIL_METHANE,
    "coal_mining_fugitive": FOSSIL_METHANE,
    "fossil_carbon_process": FOSSIL_METHANE,
    "combustion": NON_FOSSIL_METHANE,  # the calculation lines: fuel burned and purchased energy
    "stationary_combustion": NON_FOSSIL_METHANE,
    "mobile_combustion": NON_FOSSIL_METHANE,
    **{f"purchased_{energy}_{basis}_based": NON_FOSSIL_METHANE
       for energy in ("electricity", "steam", "heating", "cooling") for basis in ("location", "market")},
    "fugitive_refrigerants": NON_FOSSIL_METHANE,
    "purchased_gases": NON_FOSSIL_METHANE,
}


class UnknownMethaneSourceError(ValueError):
    """A methane GWP was asked for a source ``METHANE_ORIGIN`` does not list: neither value is assumed."""


METHANE_FOSSIL_PATH = _EF_DIR / "methane_fossil_gwp.json"

# IPCC Fourth Assessment Report, 100-year GWPs of the combustion gases (WG1, Table 2.14), with its citation.
# A single HFC or PFC that is a blend component is in BLEND_COMPONENT_PATH; other gases are entered by a reviewer.
AR4_PATH = _EF_DIR / "ipcc_ar4_gwp.json"
# AR4 and AR6 GWPs of the blend components, and the blends Hub Table 12 does not list.
BLEND_COMPONENT_PATH = _EF_DIR / "gwp_blend_components.json"
BLENDS_NOT_IN_HUB_PATH = _EF_DIR / "refrigerant_blends_not_in_hub.json"
_PART = re.compile(r"\s*([\d.]+)\s*%\s*(.+?)\s*$")

# The gas groups reported separately (GHG Protocol / SB 253): CO2, CH4, N2O, HFCs, PFCs, SF6, NF3.
GAS_GROUPS = ("CO2", "CH4", "N2O", "HFCs", "PFCs", "SF6", "NF3")


def gas_group_of(name: str) -> str | None:
    """The reported gas group of a single gas ("HFC-32" -> "HFCs"), or None when it is not one
    of them (HCFCs and CFCs are Montreal Protocol gases; hydrocarbons are not reported)."""

    low = " ".join(str(name).lower().split())
    if low.startswith("hfc-") or low in ("chf3", "ch2f2"):
        return "HFCs"
    if low.startswith("pfc-") or low in ("cf4", "c2f6", "c3f8", "c-c4f8", "c4f10", "c5f12", "c6f14", "c10f18"):
        return "PFCs"
    return {"co2": "CO2", "carbon dioxide": "CO2", "ch4": "CH4", "methane": "CH4", "n2o": "N2O",
            "nitrous oxide": "N2O", "sf6": "SF6", "sulfur hexafluoride": "SF6", "nf3": "NF3",
            "nitrogen trifluoride": "NF3"}.get(low)


def outside_scope(component: str) -> bool:
    """A blend component that is neither an HFC nor a PFC (an HCFC, a hydrocarbon, an HFO): never counted in Scope 1
    (Claire, Q7)."""

    return gas_group_of(component) not in ("HFCs", "PFCs")


@dataclass(frozen=True)
class BlendGwp:
    """A blend's GWP worked from its components in one set: what counts (the HFCs and PFCs) and, apart, the GWP per tonne
    of blend of the components outside Scope 1 whose value the set holds."""

    value: float
    excluded: float
    counted: tuple[tuple[str, float, float], ...]  # (component, mass share, GWP)


class EmissionFactorNotFoundError(LookupError):
    """No factor in the reference data matches the request."""


@dataclass(frozen=True)
class Factor:
    """One numeric factor with its unit and where it was read."""

    value: float
    unit: str
    source: str  # e.g. "2025 GHG Emission Factors Hub, Table 6, row 353"


def _cite(dataset: str, source: dict[str, Any]) -> str:
    return f"{dataset}, {source['table']}, row {source['row']}"


def _norm(text: str) -> str:
    return " ".join(str(text).lower().split())


def fuel_key(fuel_type: str) -> str:
    """The key of a stationary fuel: its Hub 2025 name, lower-case, runs of other characters as one
    underscore ("Distillate Fuel Oil No. 2" -> "distillate_fuel_oil_no_2"). ``fuel_key_map.json``
    lists every fuel of every source with its key."""

    return re.sub(r"[^a-z0-9]+", "_", str(fuel_type).lower()).strip("_")


class EmissionFactorReference:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.dataset: str = data["dataset"]
        self.gwp_set: str = data["gwp_set"]
        # Subpart C holds stationary fuels only, eGRID2023 grid electricity only and Green-e residual mix rates only; the
        # other sections are empty lists (or absent).
        self._stationary = {_norm(r["fuel_type"]): r for r in data["stationary_combustion"]}
        self._stationary_by_key = {fuel_key(r["fuel_type"]): r for r in data["stationary_combustion"]}
        self._mobile_co2 = {_norm(r["fuel_type"]): r for r in data["mobile_co2"]}
        self._egrid = {_norm(r["egrid_subregion"]): r for r in data["electricity"]}
        self._residual = {_norm(r["egrid_subregion"]): r for r in data.get("electricity_residual") or []}
        self._gwp: dict[str, dict[str, Any]] = {}
        for row in data["gwp"]:
            self._gwp[_norm(row["formula"])] = row
            self._gwp[_norm(row["name"])] = row
        for row in data["gwp_refrigerant_blends"]:
            self._gwp[_norm(row["ashrae"])] = row

    # --- GWP --------------------------------------------------------------------------
    def methane_gwp(self, gwp_set: str | None, source: str | None) -> Factor:
        """The methane GWP of a set for an emission source (``METHANE_ORIGIN``)."""

        origin = METHANE_ORIGIN.get(source or "")
        if origin is None:
            raise UnknownMethaneSourceError(
                f"Methane GWP asked for emission source {source!r}; add it to METHANE_ORIGIN as fossil or non-fossil.")
        if origin == NON_FOSSIL_METHANE or gwp_set not in GWP_SETS:  # no set, or an unknown one: handled below
            return self._set_gwp("CH4", gwp_set)
        value = _ar6_fossil_methane() if gwp_set == "AR6" else _fossil_methane_values().get(gwp_set)
        if value is None:
            raise EmissionFactorNotFoundError(f"The {gwp_set} set has no GWP for fossil methane.")
        return Factor(value, "kg CO2e per kg", f"{GWP_DATABASE}, Methane – fossil (CH4), {gwp_set}")

    def blend_parts(self, gas: str) -> list[tuple[str, float]] | None:
        """A blend's components and mass shares (Hub Table 12, else ``refrigerant_blends_not_in_hub.json``), or None for
        a single gas or a blend whose make-up is not known."""

        row = self._gwp.get(_norm(gas))
        if row is None:
            row = next((r for r in _blends_not_in_hub() if _norm(r["ashrae"]) == _norm(gas)), None)
        if row is None or "composition" not in row:
            return None
        found = [_PART.match(part) for part in str(row["composition"]).split(",")]
        parts = [(m.group(2), float(m.group(1)) / 100) for m in found if m]
        if len(parts) != len(found) or not math.isclose(sum(share for _, share in parts), 1.0, abs_tol=1e-8):
            raise ValueError(f"The composition of {gas} cannot be read, or does not add up to 100%: {row['composition']!r}.")
        return parts

    def hcfc_or_hydrocarbon_parts(self, gas: str) -> list[str]:
        """The components that rule out one GWP for a whole blend: it would count them with the rest. (An HFO's GWP is
        about 1, so a whole-blend value stands for R-448A.)"""

        return [name for name, _ in self.blend_parts(gas) or []
                if outside_scope(name) and not name.startswith("HFO-")]

    def blend_gwp(self, gas: str, gwp_set: str) -> BlendGwp:
        """Σ mass share × GWP of each HFC and PFC, all from ``gwp_set``. One without a value in the set: the blend has no
        GWP (never 0, never another set's), and the error names the gas."""

        counted: list[tuple[str, float, float]] = []
        missing: list[str] = []
        excluded = 0.0
        for name, share in self.blend_parts(gas) or []:
            try:
                value = self._set_gwp(name, gwp_set).value
            except EmissionFactorNotFoundError:
                if not outside_scope(name):
                    missing.append(name)
                continue
            if outside_scope(name):
                excluded += share * value
            else:
                counted.append((name, share, value))
        if missing:
            raise EmissionFactorNotFoundError(f"No {gwp_set} GWP for {' and '.join(missing)}, in {gas}.")
        return BlendGwp(sum(share * value for _, share, value in counted), excluded, tuple(counted))

    def gwp(self, gas: str, gwp_set: str | None = DEFAULT_GWP_SET, source: str | None = None) -> Factor:
        """A gas's or blend's GWP in a set. Methane also needs the emission ``source``: see ``methane_gwp``."""

        if gas_group_of(gas) == "CH4":
            return self.methane_gwp(gwp_set, source)
        return self._set_gwp(gas, gwp_set)

    def _known_as(self, gas: str) -> str:
        """The name the reference holds a gas under: "R-116" is PFC-116."""

        # The Hub's own names, which the AR4 and AR6 values are not keyed by.
        if formula := {"sulfur hexafluoride": "SF6", "nitrous oxide": "N2O"}.get(_norm(gas)):
            return formula
        if _norm(gas) in self._gwp or _norm(gas) in _blend_component_values():
            return gas
        found = read_refrigerant(gas)
        return found.gas if found is not None else gas

    def _set_gwp(self, gas: str, gwp_set: str | None) -> Factor:
        if gwp_set is None:  # no GWP set accepted: unknown, so no CO2e can come out of it
            return Factor(float("nan"), "kg CO2e per kg", "")
        gas = self._known_as(gas)
        row = self._gwp.get(_norm(gas))
        # Hub Table 12 prints a blend's AR5 GWP; in every other case it is worked from the components.
        if gwp_set in GWP_SETS and not (gwp_set == "AR5" and row is not None) and self.blend_parts(gas):
            blend = self.blend_gwp(gas, gwp_set)
            worked = " + ".join(f"{share * 100:g}% {name} × {value:,g}" for name, share, value in blend.counted)
            return Factor(blend.value, "kg CO2e per kg",
                          f"{GWP_DATABASE}, {gas} = {worked or 'no HFC or PFC'}, {gwp_set}")
        if gwp_set == "AR6":
            return _ar6_gwp(gas)
        if gwp_set == "AR4":
            return _ar4_gwp(gas)
        if gwp_set != "AR5":
            raise EmissionFactorNotFoundError(f"Unknown GWP set {gwp_set!r}; use one of {GWP_SETS}.")
        if row is None and (listed := _component_factor(gas, "AR5")) is not None:
            return listed  # a gas the Hub lacks that the GWP Values document gives
        if row is None:
            raise EmissionFactorNotFoundError(f"No GWP for {gas!r} in {self.dataset} (Tables 11-12).")
        if "ashrae" in row:  # a Table 12 blend: the GWP file has no blends, so the Hub's own table and row stay
            return Factor(float(row["gwp_100yr"]), "kg CO2e per kg", _cite(self.dataset, row["source"]) + " (IPCC AR5)")
        return Factor(float(row["gwp_100yr"]), "kg CO2e per kg", gwp_file_cite(row["name"], row.get("formula"), "AR5"))

    def gas_groups(self, gas: str, gwp_set: str = "AR5",
                   values: Mapping[str, float] | None = None) -> dict[str, dict[str, Any]] | None:
        """Which reported gas groups a gas or refrigerant blend is made of.

        Returns {group: {"mass_fraction": f, "co2e_fraction": g}}: a pure gas is one group at
        1.0; a blend splits by its composition, mass by weight percent and CO2e by
        each component's share of the blend's CO2e (weight percent x the component's GWP in
        ``gwp_set``, or the one in ``values``, decided for the line), so the groups add up to the blend's own CO2e. Components outside the groups
        (HCFCs, hydrocarbons, HFOs) carry mass but no CO2e here. ``co2e_fraction`` is
        None in every group when the split needs component GWPs and the set lacks one: no other
        set's value is used. None when the gas's make-up is not known (its split is unknown).
        """

        gas = self._known_as(gas)
        parts = self.blend_parts(gas)
        if parts is None:  # a single gas
            found = read_refrigerant(gas)
            if found is not None and found.family == "mixture":
                return None
            row = self._gwp.get(_norm(gas))
            group = gas_group_of(gas) if row is None else gas_group_of(row["name"]) or gas_group_of(row["formula"])
            return {group: {"mass_fraction": 1.0, "co2e_fraction": 1.0}} if group else None
        weights: dict[str, float] = {}
        masses: dict[str, float] = {}
        lacking = False
        for component, fraction in parts:
            group = gas_group_of(component)
            if group is None:
                continue
            masses[group] = masses.get(group, 0.0) + fraction
            try:
                gwp = values[component] if values and component in values else \
                    self.gwp(component, gwp_set, source="fugitive_refrigerants").value
            except EmissionFactorNotFoundError:
                gwp, lacking = 0.0, True
            weights[group] = weights.get(group, 0.0) + fraction * gwp
        total = sum(weights.values())
        # One group holding the whole blend takes all of its CO2e: no component GWP is needed for that.
        if lacking and len(masses) == 1 and sum(masses.values()) >= 1 - 1e-9:
            return {group: {"mass_fraction": masses[group], "co2e_fraction": 1.0} for group in masses}
        return {group: {"mass_fraction": masses[group],
                        "co2e_fraction": None if lacking else (weights[group] / total) if total else 0.0}
                for group in masses}

    # --- Scope 2 electricity ----------------------------------------------------------
    def egrid_subregions(self) -> list[dict[str, Any]]:
        return [{"egrid_subregion": r["egrid_subregion"], "name": r["name"]} for r in self.data["electricity"]]

    def steam_heat(self) -> dict[str, Factor]:
        """Purchased steam and heat (Hub Table 7): kg CO2, g CH4 and g N2O per MMBtu delivered."""

        rows = self.data.get("steam_heat") or []
        if not rows:
            raise EmissionFactorNotFoundError(f"No steam and heat factor in {self.dataset} (Table 7).")
        row = rows[0]
        cite = _cite(self.dataset, row["source"])
        return {
            "CO2": Factor(float(row["co2_kg_per_mmbtu"]), "kg per MMBtu", cite),
            "CH4": Factor(float(row["ch4_g_per_mmbtu"]), "g per MMBtu", cite),
            "N2O": Factor(float(row["n2o_g_per_mmbtu"]), "g per MMBtu", cite),
        }

    def electricity(self, subregion: str) -> dict[str, Factor]:
        row = self._egrid.get(_norm(subregion))
        if row is None:
            raise EmissionFactorNotFoundError(f"No eGRID subregion {subregion!r} in {self.dataset} "
                                            f"({self.data.get('electricity_table', 'Table 6')}).")
        cite = _cite(self.dataset, row["source"])
        rates = row["total_output"]
        return {
            "CO2": Factor(float(rates["co2_lb_per_mwh"]), "lb per MWh", cite),
            "CH4": Factor(float(rates["ch4_lb_per_mwh"]), "lb per MWh", cite),
            "N2O": Factor(float(rates["n2o_lb_per_mwh"]), "lb per MWh", cite),
        }

    def electricity_residual(self, subregion: str) -> dict[str, Factor]:
        """The residual mix rates of a subregion (market-based only): the gases the source gives, so CO2 alone for
        Green-e. A gas that is not in the result has no factor."""

        row = self._residual.get(_norm(subregion))
        if row is None:
            raise EmissionFactorNotFoundError(f"No residual mix rate for {subregion!r} in {self.dataset}.")
        return {"CO2": Factor(float(row["co2_lb_per_mwh"]), "lb per MWh", _cite(self.dataset, row["source"]))}

    # --- Scope 1 stationary combustion ------------------------------------------------
    def stationary_fuel(self, fuel_type: str) -> dict[str, Any]:
        row = self._stationary.get(_norm(fuel_type))
        if row is None:
            raise EmissionFactorNotFoundError(
                f"No stationary-combustion fuel {fuel_type!r} in {self.dataset} (Table 1). "
                "Use the EPA fuel name, e.g. 'Natural Gas', 'Distillate Fuel Oil No. 2'."
            )
        return row

    def stationary_fuel_by_key(self, key: str) -> dict[str, Any]:
        """The stationary row for a fuel key (see ``fuel_key``); the same key finds the same fuel
        in every source."""

        row = self._stationary_by_key.get(key)
        if row is None:
            raise EmissionFactorNotFoundError(f"No stationary-combustion fuel with key {key!r} in {self.dataset}.")
        return row

    def has_stationary_fuel_key(self, key: str) -> bool:
        return key in self._stationary_by_key

    def stationary_fuel_keys(self) -> list[str]:
        return list(self._stationary_by_key)

    def cite_ch4_n2o(self, row: dict[str, Any]) -> str:
        """Where a row's CH4 and N2O factors were read: the row's own source, unless the dataset
        takes them from a separate table (Subpart C: Table C-2)."""

        return _cite(self.dataset, row.get("source_ch4_n2o") or row["source"])

    def stationary_fuel_types(self) -> list[str]:
        return [r["fuel_type"] for r in self.data["stationary_combustion"]]

    def cite(self, row: dict[str, Any]) -> str:
        return _cite(self.dataset, row["source"])

    # --- Scope 1 mobile combustion ----------------------------------------------------
    def mobile_co2(self, fuel_type: str) -> dict[str, Any]:
        row = self._mobile_co2.get(_norm(fuel_type))
        if row is None:
            raise EmissionFactorNotFoundError(
                f"No mobile CO2 factor for {fuel_type!r} in {self.dataset} (Table 2)."
            )
        return row

    def on_road(self, vehicle_type: str, fuel_type: str, model_year: int | None) -> dict[str, Any]:
        """Table 3 (gasoline) or Table 4 (other fuels) row for a vehicle, fuel and model year."""

        rows = self.data["mobile_on_road_gasoline"] + self.data["mobile_on_road_other"]
        matches = [
            r for r in rows
            if _norm(r["vehicle_type"]) == _norm(vehicle_type) and _norm(r["fuel_type"]) == _norm(fuel_type)
        ]
        if not matches:
            raise EmissionFactorNotFoundError(
                f"No on-road CH4/N2O factor for {vehicle_type!r} / {fuel_type!r} in {self.dataset} (Tables 3-4)."
            )
        dated = [r for r in matches if r["model_year_from"] is not None or r["model_year_to"] is not None]
        if not dated:
            return matches[0]
        if model_year is None:
            raise EmissionFactorNotFoundError(
                f"{vehicle_type!r} / {fuel_type!r} factors depend on model year; none was given."
            )
        for row in dated:  # an open end ("≤1980") has no bound on that side
            low, high = row["model_year_from"], row["model_year_to"]
            if (low is None or low <= model_year) and (high is None or model_year <= high):
                return row
        raise EmissionFactorNotFoundError(
            f"No {vehicle_type!r} / {fuel_type!r} factor covers model year {model_year} in {self.dataset}."
        )

    def vehicle_types(self) -> list[dict[str, Any]]:
        """Vehicle types with CH4/N2O factors: on-road (Tables 3-4, per mile, some by model
        year) and non-road (Table 5, per gallon), with the fuels each has factors for."""

        grouped: dict[tuple[str, str, bool], list[dict[str, Any]]] = {}
        for row in self.data["mobile_on_road_gasoline"] + self.data["mobile_on_road_other"]:
            grouped.setdefault((row["vehicle_type"], row["fuel_type"], True), []).append(row)
        for row in self.data["mobile_non_road"]:
            grouped.setdefault((row["vehicle_type"], row["fuel_type"], False), []).append(row)
        out = []
        for (vehicle_type, fuel_type, on_road), rows in grouped.items():
            dated = [r for r in rows if r.get("model_year_from") is not None or r.get("model_year_to") is not None]
            starts = [r["model_year_from"] for r in dated if r.get("model_year_from") is not None]
            ends = [r["model_year_to"] for r in dated if r.get("model_year_to") is not None]
            out.append({
                "vehicle_type": vehicle_type, "fuel_type": fuel_type, "on_road": on_road,
                "by_model_year": bool(dated),
                # None when the oldest band is open-ended ("1980 and earlier"), like last_model_year.
                "first_model_year": min(starts) if dated and len(starts) == len(dated) else None,
                # None when the newest band is open-ended ("2021 and later") or nothing is dated.
                "last_model_year": max(ends) if dated and len(ends) == len(dated) else None,
            })
        return out

    def non_road(self, vehicle_type: str, fuel_type: str) -> dict[str, Any]:
        for row in self.data["mobile_non_road"]:
            if _norm(row["vehicle_type"]) == _norm(vehicle_type) and _norm(row["fuel_type"]) == _norm(fuel_type):
                return row
        raise EmissionFactorNotFoundError(
            f"No non-road CH4/N2O factor for {vehicle_type!r} / {fuel_type!r} in {self.dataset} (Table 5)."
        )


@lru_cache(maxsize=1)
def _ar6_values() -> dict[str, tuple[float, str]]:
    """Combustion-default AR6 GWPs from the curated library (CH4 uses its combustion default)."""

    library = json.loads(AR6_LIBRARY_PATH.read_text(encoding="utf-8-sig"))
    out: dict[str, tuple[float, str]] = {}
    for gwp_set in library["gwp_sets"]:
        for value in gwp_set["values"]:
            if not value.get("combustion_default"):
                continue
            formula = value["chemical_formula"]
            out[_norm(formula)] = (float(value["gwp"]), gwp_file_cite(_GAS_NAMES.get(formula, formula), formula, "AR6"))
    return out


@lru_cache(maxsize=1)
def _ar6_fossil_methane() -> float:
    library = json.loads(AR6_LIBRARY_PATH.read_text(encoding="utf-8-sig"))
    return next(float(v["gwp"]) for s in library["gwp_sets"] for v in s["values"] if v["gwp_key"] == "CH4_FOSSIL")


@lru_cache(maxsize=1)
def _fossil_methane_values() -> dict[str, float]:
    data = json.loads(METHANE_FOSSIL_PATH.read_text(encoding="utf-8"))
    return {k: float(v) for k, v in data["values"].items()}


@lru_cache(maxsize=1)
def _ar4_values() -> tuple[dict[str, float], str]:
    """The AR4 combustion GWPs by lower-case formula, and the source line every AR4 factor cites."""

    data = json.loads(AR4_PATH.read_text(encoding="utf-8-sig"))
    return {_norm(v["formula"]): float(v["gwp"]) for v in data["values"]}, str(data["source"])


_GAS_NAMES = {"CO2": "Carbon dioxide", "CH4": "Methane", "N2O": "Nitrous oxide"}


@lru_cache(maxsize=1)
def _blends_not_in_hub() -> list[dict[str, Any]]:
    data = json.loads(BLENDS_NOT_IN_HUB_PATH.read_text(encoding="utf-8"))
    return list(data["blends"])


@lru_cache(maxsize=1)
def _blend_component_values() -> dict[str, dict[str, Any]]:
    data = json.loads(BLEND_COMPONENT_PATH.read_text(encoding="utf-8"))
    return {**{_norm(v["formula"]): v for v in data["values"]}, **{_norm(v["name"]): v for v in data["values"]}}


def _component_factor(gas: str, gwp_set: str) -> Factor | None:
    row = _blend_component_values().get(_norm(gas))
    if row is None or gwp_set not in row:
        return None
    return Factor(float(row[gwp_set]), "kg CO2e per kg",
                  f"{gwp_file_cite(row['name'], row['formula'], gwp_set)}, page {row['page']}")


def _ar4_gwp(gas: str) -> Factor:
    values, _ = _ar4_values()
    value = values.get(_norm(gas))
    if value is None and (component := _component_factor(gas, "AR4")) is not None:
        return component
    if value is None:
        raise EmissionFactorNotFoundError(f"The AR4 set has no GWP for {gas!r} (it covers CO2, CH4, N2O and the blend components).")
    return Factor(value, "kg CO2e per kg", gwp_file_cite(_GAS_NAMES.get(gas.upper(), gas), gas.upper(), "AR4"))


def _ar6_gwp(gas: str) -> Factor:
    hit = _ar6_values().get(_norm(gas))
    if hit is None and (component := _component_factor(gas, "AR6")) is not None:
        return component
    if hit is None:
        raise EmissionFactorNotFoundError(
            f"The AR6 set in emission_factor_library.json has no GWP for {gas!r} (it covers CO2, CH4, N2O and the blend components)."
        )
    return Factor(hit[0], "kg CO2e per kg", hit[1])


def load_emission_factor_reference(path: Path | None = None) -> EmissionFactorReference:
    target = Path(path) if path is not None else DEFAULT_PATH
    return EmissionFactorReference(json.loads(target.read_text(encoding="utf-8")))


@lru_cache(maxsize=1)
def default_emission_factor_reference() -> EmissionFactorReference:
    return load_emission_factor_reference()


def emission_factor_source_ids() -> list[str]:
    """The sources a calculation can read: loaded ones, retired included."""

    return list(SOURCE_PATHS)


def _without_factors(node: Any, key: str = "") -> Any:
    """``node`` with every factor (a number under a ``*_per_*`` key) unknown."""

    if isinstance(node, dict):
        return {k: _without_factors(v, str(k)) for k, v in node.items()}
    if isinstance(node, list):
        return [_without_factors(v, key) for v in node]
    return float("nan") if "_per_" in key and isinstance(node, (int, float)) else node


@lru_cache(maxsize=None)
def emission_factor_source(source_id: str) -> EmissionFactorReference:
    """One loaded emission factor source by id (retired ones still load).
    An unknown id, or a source whose values are not loaded yet, raises ``EmissionFactorNotFoundError``: a source
    that is not available is never read for a number."""

    if source_id == NO_SOURCE:
        return EmissionFactorReference(_without_factors(default_emission_factor_reference().data)
                                       | {"dataset": NO_SOURCE_NAME})
    path = SOURCE_PATHS.get(source_id)
    if path is None:
        entry = source_catalog().get(source_id)
        if entry is not None:
            raise EmissionFactorNotFoundError(
                f"The emission factor source {entry['name']!r} is listed but its values are not loaded yet.")
        raise EmissionFactorNotFoundError(
            f"Unknown emission factor source {source_id!r}; use one of {emission_factor_source_ids()}."
        )
    return load_emission_factor_reference(path)


def source_supplies(source_id: str, table: str) -> bool:
    """Whether the source list says ``source_id`` supplies ``table`` (see ``TABLES``)."""

    entry = source_catalog().get(source_id)
    return entry is not None and table in entry["supplies"]


def is_available(source_id: str) -> bool:
    """True when the source's values are loaded, so a calculation may read it."""

    return source_id in SOURCE_PATHS


def emission_factor_sources() -> list[dict[str, Any]]:
    """The sources the list offers (``GET /reference/recalculation``): ``id``, ``name``, ``available`` (false until
    the values are loaded: such a source is listed but never used for a number), ``supplies``, ``files`` with their
    sha256. No source is a default. Retired sources are not offered. There is no edition (the Year column is dropped)."""

    out = []
    for entry in source_catalog().values():
        if entry["retired"]:
            continue
        row: dict[str, Any] = {
            "id": entry["id"],
            "name": entry["name"],
            "available": entry["available"],
            "supplies": list(entry["supplies"]),
            "files": [dict(f) for f in entry["files"]],
            "edition": entry["short_citation"],  # deprecated: the Year column is dropped; removed once the frontend has
        }
        if entry["available"]:  # what the loaded values say about themselves (as before, minus the edition)
            ref = emission_factor_source(entry["id"])
            row.update(dataset=ref.dataset, source_file=ref.data["source_file"],
                       source_sha256=ref.data["source_sha256"], stationary_fuel_count=len(ref.stationary_fuel_types()))
        out.append(row)
    return out


@lru_cache(maxsize=1)
def fuel_key_map() -> dict[str, Any]:
    """The fuel key map: every stationary fuel of each source and the key it maps to."""

    return json.loads(FUEL_KEY_MAP_PATH.read_text(encoding="utf-8"))
