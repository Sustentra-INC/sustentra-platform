"""Per-calculation-line recalculation: the response's ``calculation_lines``.

The category results (stationary, mobile, electricity) are built per fuel or per facility. This
module re-adds the very same reviewed records per *calculation line* (``calculation_lines``:
fuel x facility, fuel x vehicle group), runs the same calculator on each line's quantity, and
lays each line out as Step 1 (activity data) -> Step 2 (unit conversion) -> Step 3 (per gas) ->
Results, with the company's side run through the same steps when it gave its annual activity.

Nothing here changes a calculator number or a category result. The records and quantities come
from the recalculation's ledger (what the categories counted), the line of a record from
``calculation_lines.place_record`` and the reviewer's moves (``file_documents``), the numbers from
``emissions_calculator`` and unit conversions from ``fuel_units``. A record with no line is reported
under ``unplaced`` with its quantity and its own result, so lines plus unplaced add up to the
category (on ``sum_co2e_t``, the figure before each line's consolidated share: a line's ``total_co2e_t`` and the
category are after it, BE-11b: ``share_totals`` lays the categories out from the share-adjusted lines).

Fugitive refrigerants: one line per refrigerant and facility, from each service record's simplified material balance
terms (``calc_trace/fugitive.line_parts``); its results are by refrigerant, not by gas.

Purchased steam: one line per facility, from its steam bills (``calc_trace/steam.line_parts``): by weight × the
facility's heat content, or as energy, × EPA Table 7, as the purchased steam category counts them.

Biomass: a biomass fuel's record sits on a ``biogenic`` line. Its CO2 row is marked ``biogenic``
and carries ``co2e_t`` 0 (the CO2 is reported apart, in ``results.biogenic_co2_t``); its CH4 and N2O
count as usual. ``counts_toward`` names the category those CH4 and N2O roll into.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Protocol, cast
from collections.abc import Callable, Mapping

from backend.app.domain import fuel_units
from backend.app.domain.refrigerants import find_refrigerant
from backend.app.reference.emission_factor_loader import (
    DEFAULT_SOURCE_ID, EmissionFactorNotFoundError, EmissionFactorReference, emission_factor_source, fuel_key,
    source_supplies,
)
from backend.app.services import calculation_lines as cl
from backend.app.services import consolidation_basis as basis
from backend.app.services import category_lock
from backend.app.services import ef_source, line_gwp, line_plan, line_shares, scope2_source, vehicle_data
from backend.app.services import emissions_calculator as calc
from backend.app.services import printed_values
from backend.app.services.calc_line_review import with_decisions
from backend.app.services.calc_trace import (
    Decided, build_trace, decided_trace, electricity, fugitive, stationary, steam,
)
from backend.app.services.calc_trace.model import Choice, ChoiceOption
from backend.app.services.calc_trace._line import normalise_unit, run_tag
from backend.app.services.calc_trace import company_method as method_source
from backend.app.services.calc_trace.decisions import Figures, of_one_part
from backend.app.services.calc_trace.panel_shape import share_adjusted
from backend.app.services.calc_trace import parts
from backend.app.services.calc_trace.two_parts import WorkingPart
from backend.app.services.recalculation_ledger import BASE_UNIT, Contribution, Ledger
from backend.app.services.reviewed_evidence import EXCLUDED_SITE, ReviewedRecord, place_on_facility, to_date

if TYPE_CHECKING:
    from backend.app.services.engagement_recalculation_service import RecalculationInputs

COUNTS_TOWARD = {"stationary": "stationary", "mobile": "mobile", "electricity": "purchased_energy",
                 "fugitive": "fugitive", "steam": "steam"}
ROLLUP_SOURCE = {"stationary": "stationary_combustion", "mobile": "mobile_combustion",
                 "electricity": "purchased_electricity", "fugitive": "fugitive_refrigerants", "steam": "purchased_steam"}
FAMILY_CATEGORIES = {"stationary": {"stationary", "biogenic"}, "mobile": {"mobile", "biogenic"},
                     "electricity": {"purchased_energy"}, "fugitive": {"fugitive"}, "steam": {"purchased_energy"}}
ELECTRICITY_LEVEL2 = "Electricity"
STEAM_LEVEL2 = "Steam"
UNIT_SOURCE = "fuel_units conversion table"
LINE_HEAT = "Heat content (HHV) decided for this line"
DISTANCE_SOURCE = "Vehicle group distance entered for this engagement"
BIOGENIC_FLAG = "biogenic_co2_reported_separately"
PERIOD_FLAGS_OF_COUNTED_RECORDS = frozenset({"counted_outside_reporting_period", "crosses_reporting_period"})
log = logging.getLogger(__name__)
NO_FIGURE_FLAG = "negative_activity_total"  # BE-11k
ENTERED_ON_LINE = "Entered by a reviewer for this line"  # PRO-114


def netted(total: float, gross: float) -> float:
    """A sum of accepted quantities, with the float residue of records that cancel (0.3 − 0.1 − 0.2) read as 0.
    ``gross``: the sum of their sizes."""

    return 0.0 if abs(total) <= 1e-12 * max(1.0, gross) else total


class Proposal(Protocol):
    """``calc_line_review.Proposal``: a decision POST's move, offered the target line's automatic trace."""

    stream: str
    line_key: str
    stored: dict[str, Any] | None  # the stream's current record

    def offer(self, line_key: str, trace: dict[str, Any] | None) -> dict[str, Any] | None: ...


@dataclass
class DecidedLine:
    """A line whose reviewer decisions change its numbers. ``line`` is the line as calculated (its results are what
    the category counted for it) until ``write`` puts the decided figures on it; ``sub`` is the calculator run the
    category holds it under, (fuel, base unit) or (facility,); ``activity`` is its Step 2 result as calculated."""

    line: dict[str, Any]
    family: str
    sub: tuple[str, ...]
    activity: float
    decided: Decided
    figures: Figures
    before: dict[str, Any] = field(default_factory=dict)
    source: str | None = None  # the emission factor source its run is on (stationary and mobile)
    # PRO-97, electricity at several facilities: each run's (sub, mass by gas, MWh) as calculated
    runs: list[tuple[tuple[str, ...], dict[str, float], float]] = field(default_factory=list)
    # a fugitive line's decisions worked again without its component GWPs, for when those are not counted
    without_gwps: Callable[[], Decided] | None = None
    finish: Callable[[dict[str, Any]], None] | None = None  # PRO-128: the line's parts, each as it was decided

    def write(self, tolerance: float) -> None:
        """The decided figures on the line: its results, the difference to the company and to the reported total,
        and Steps 1 to 3. The evidence rows of Step 1 stay as they were read."""

        out, figures = self.line, self.figures
        results = out["results"]
        self.before = {k: (dict(v) if isinstance(v, dict) else v) for k, v in results.items()}
        if self.family == "fugitive":
            self._write_fugitive(tolerance)
            return
        share_pct = out.get("company_share_pct", out["consolidated_share_pct"])  # the one the company's side was worked with
        results["mass_t"] = {g: figures.mass_t.get(g, results["mass_t"].get(g, 0.0)) for g in calc.GASES}
        results["gas_co2e_t"] = {g: figures.gas_co2e_t.get(g, results["gas_co2e_t"].get(g, 0.0)) for g in calc.GASES}
        results["sum_co2e_t"], results["total_co2e_t"] = figures.sum_co2e_t, figures.total_co2e_t
        results["biogenic_co2_t"] = figures.biogenic_co2_t
        if figures.row_share_pct is not None:  # PRO-97: a shared line's records were changed
            out["consolidated_share_pct"] = figures.row_share_pct
        if figures.share_pct is not None:  # PRO-114: the consolidated share a reviewer entered for the line
            out["consolidated_share_pct"] = figures.share_pct
            out["consolidated_share_source"] = {"kind": "entered", "field": "share"}
        if figures.share_adjusted is not None:  # PRO-97: a line of two parts, each after its own share
            results["share_adjusted"] = figures.share_adjusted
        elif self.family == "stationary":
            results["share_adjusted"] = share_adjusted(
                results["mass_t"], results["gas_co2e_t"], float(out["consolidated_share_pct"]),
                results["biogenic_co2_t"])
        self._company_on_the_equation(share_pct)
        if results.get("company_total_co2e_t") is not None:
            results["difference_to_company_t"] = figures.total_co2e_t - results["company_total_co2e_t"]
        reported = out.get("reported_total_co2e_t")
        if reported is not None:
            out["difference_t"] = figures.total_co2e_t - reported
            verdict = calc.compare(out["key"], reported, figures.total_co2e_t, tolerance)
            out["difference_pct_of_base"] = verdict["difference_pct"]
            out["status"] = "within" if verdict["status"] == "within_tolerance" else "above"
        out["step1"]["total"]["quantity"] = figures.activity_total
        out["step2"]["result"]["quantity"] = figures.activity
        if figures.step2_factor is not None:  # PRO-114: Step 2's factor, decided for the line
            out["step2"]["factor"] = figures.step2_factor
        rows = out["step3"]["gases"]
        if figures.part is not None:  # PRO-132: a line of two parts: the decided part is the first one
            rows = rows[:len(figures.rows)]
            for step, key, value in (("step1", "total", figures.activity_total), ("step2", "result", figures.activity)):
                own = out[step]["runs"][0]
                own[key] = {**own[key], "quantity": value}
            own["activity"] = {**own["activity"], "quantity": figures.activity_total}
            if figures.step2_factor is not None:
                own["factor"] = figures.step2_factor
        seen: dict[str, int] = {}
        for row in rows:
            seen[row["gas"]] = seen.get(row["gas"], 0) + 1  # one row per gas and run
            nth = seen[row["gas"]]
            worked = figures.rows.get(row["gas"] if nth == 1 else f"{row['gas']}#{nth}")
            if worked is None:
                continue
            row["activity"]["value"], row["ef"]["value"] = worked["activity"], worked["ef"]
            if "ef_unit" in worked:  # a gas on Eq. 2 or Eq. 3: its activity, factor and units are its own
                row["activity"]["unit"], row["ef"]["unit"] = worked["activity_unit"], worked["ef_unit"]
                row["ef"]["source"], row["unit_conversion"] = worked["ef_source"], worked["unit_conversion"]
                out["method"]["equations"][row["gas"]] = worked["equation"]  # the label names the equation used
            row["mass_t"], row["co2e_t"] = worked["mass_t"], worked["co2e_t"]
            if "gwp" in worked:  # PRO-114: the GWP a reviewer entered for this gas on the line
                row["gwp"] = {"value": worked["gwp"], "source": ENTERED_ON_LINE}
            if row.get("company_co2e_t") is not None:
                row["difference_to_company_t"] = row["co2e_t"] - row["company_co2e_t"]
        self._summary_distance()
        if self.family == "steam":  # the enthalpy and the option it was worked with (``calc_trace/steam``)
            steam.write_summary(out, figures.rows.get("steam") or {})
        if self.family != "stationary" or self.decided.applied:  # the company's own default is not a reviewer's decision
            out["flags"] = sorted({*out["flags"], "reviewer_decisions_applied"})
        if self.finish is not None:
            self.finish(out)

    def _company_on_the_equation(self, share_pct: float | None) -> None:
        """A stationary line's company side (its activity on the line's factors) on the equation and heat or carbon
        content each gas of the line is worked on, whoever chose it: the company's own method or a reviewer. Otherwise the
        two sides would differ by the equation and not by the activity. A gas left on Eq. 1 stays as it was."""

        out, company = self.line, self.line.get("company")
        if self.family != "stationary" or company is None or share_pct is None \
                or not any("per_unit" in worked for worked in self.figures.rows.values()):
            return
        entered = str(company["activity"]["unit"])
        unit = fuel_units.canonical_unit(entered) or fuel_units.find_unit(entered) or entered
        quantity = float(company["activity"]["quantity"])
        rows, results = [], company["results"]
        for row, mine in zip(company["step3"]["gases"], out["step3"]["gases"], strict=True):
            worked = self.figures.rows.get(row["gas"]) or {}
            if "per_unit" in worked:
                each, per = worked["per_unit"]
                energy = worked["activity_unit"] == "MMBtu" and fuel_units.dimension_of(unit) == fuel_units.ENERGY
                activity = fuel_units.convert_exact(quantity, unit, "MMBtu") if energy \
                    else fuel_units.convert_exact(quantity, unit, per) * each
                mass = activity * worked["ef"] * worked["unit_conversion"]
                row = {**row, "activity": {"value": activity, "unit": worked["activity_unit"]},
                       "ef": {"value": worked["ef"], "unit": worked["ef_unit"], "source": worked["ef_source"]},
                       "unit_conversion": worked["unit_conversion"], "mass_t": mass,
                       "co2e_t": 0.0 if row["biogenic"] else mass * row["gwp"]["value"]}
            rows.append(row)
            mine["company_co2e_t"] = row["co2e_t"]  # its difference is taken once the line's own row is written
        mass_t = {g: sum(r["mass_t"] for r in rows if r["gas"] == g and not r["biogenic"]) for g in calc.GASES}
        gas_co2e = {g: sum(r["co2e_t"] for r in rows if r["gas"] == g) for g in calc.GASES}
        total = sum(gas_co2e.values())
        out["company"] = {**company, "step3": {**company["step3"], "gases": rows}, "results": {
            **results, "mass_t": mass_t, "gas_co2e_t": gas_co2e, "sum_co2e_t": total,
            "total_co2e_t": total * share_pct / 100, "biogenic_co2_t": sum(r["mass_t"] for r in rows if r["biogenic"])}}
        out["results"]["company_total_co2e_t"] = total * share_pct / 100
        out["results"]["company_gas_co2e_t"] = gas_co2e

    def _write_fugitive(self, tolerance: float) -> None:
        """A fugitive line's decided figures: its refrigerant's mass and CO2e, Step 1's emitted total, Step 2's tonnes,
        and the GWP it was worked with (a blend's from its decided components)."""

        out, figures, results = self.line, self.figures, self.line["results"]
        gas = str(out["smb"]["gas"])
        worked = figures.rows.get(gas) or {}
        results["mass_t"], results["gas_co2e_t"] = dict(figures.mass_t), dict(figures.gas_co2e_t)
        results["sum_co2e_t"], results["total_co2e_t"] = figures.sum_co2e_t, figures.total_co2e_t
        if figures.row_share_pct is not None:  # the counted bills' share of the decided balance
            out["company_share_pct"] = float(out.get("company_share_pct", out["consolidated_share_pct"]))
            out["consolidated_share_pct"] = figures.row_share_pct
        out["step1"]["total"]["quantity"] = figures.activity_total
        out["step2"]["result"]["quantity"] = figures.activity
        out["smb"] = {**out["smb"], "emitted": figures.activity_total, "emitted_t": figures.activity}
        if worked.get("route") and worked["route"] != out["method"]["route"]:  # the screening method (C5)
            out["method"] = {**out["method"], "route": worked["route"]}
        if out["smb"].get("gwp") is None and "gwp" in worked:
            out["smb"]["decided_gwp"] = {"value": worked["gwp"], "source": "component GWPs decided for this line"}
        company = out.get("company")
        if company is not None and "gwp" in worked:
            # the company's emitted mass on the line's GWP, the one just worked: one GWP on a line, as on every panel
            tonnes = float(company["step2"]["result"]["quantity"])
            co2e = tonnes * float(worked["gwp"])
            share = float(out.get("company_share_pct", out["consolidated_share_pct"]))
            company["results"] = {**company["results"], "gas_co2e_t": {gas: co2e}, "sum_co2e_t": co2e,
                                  "total_co2e_t": co2e * share / 100}
            company["counted"] = True
            results["company_total_co2e_t"] = co2e * share / 100
        if results.get("company_total_co2e_t") is not None:
            results["difference_to_company_t"] = figures.total_co2e_t - results["company_total_co2e_t"]
        reported = out.get("reported_total_co2e_t")
        if reported is not None:
            out["difference_t"] = figures.total_co2e_t - reported
            verdict = calc.compare(out["key"], reported, figures.total_co2e_t, tolerance)
            out["difference_pct_of_base"] = verdict["difference_pct"]
            out["status"] = "within" if verdict["status"] == "within_tolerance" else "above"
        flags = set(out["flags"]) - {fugitive.NO_GWP_FLAG, fugitive.NEGATIVE_FLAG}
        if figures.activity_total < 0:
            flags.add(fugitive.NEGATIVE_FLAG)
        out["flags"] = sorted(flags | {"reviewer_decisions_applied"})

    def _summary_distance(self) -> None:
        """An on-road line's summary fields (``step2.distance`` and the fuel economy it implies) follow the distance
        the decided figures worked, so the summary panel never contradicts the trace and the total."""

        step2 = self.line["step2"]
        distance = step2.get("distance")
        row = next((r for r in self.line["step3"]["gases"] if r["gas"] == "CH4"), None)
        if not distance or row is None or row["activity"]["unit"] != "mi":
            return
        miles, fuel = float(row["activity"]["value"]), float(step2["result"]["quantity"])
        decided = {a.get("id") for a in self.decided.applied if a.get("status") in ("accepted", "edited")}
        if "fuel_economy" in decided:
            source = "Fuel decided for this line x the fuel economy decided for it"
        elif "distance" in decided:
            source = "Distance decided for this line"
        else:
            return
        step2["distance"] = {**distance, "quantity": miles, "source": source}
        if step2.get("implied_fuel_economy") is not None and fuel > 0:
            step2["implied_fuel_economy"] = {**step2["implied_fuel_economy"], "value": miles / fuel}


@dataclass
class Built:
    lines: list[dict[str, Any]] = field(default_factory=list)
    unplaced: list[dict[str, Any]] = field(default_factory=list)
    inputs: dict[str, Any] = field(default_factory=dict)
    needs_input: list[dict[str, Any]] = field(default_factory=list)
    decided: list[DecidedLine] = field(default_factory=list)  # lines whose decisions change a number (not yet written)
    # BE-11b: what each line's calculator runs gave, by the category line (fuel and base unit, or facility) that holds
    # them: ``id(line)`` -> [(sub, mass by gas in t, biogenic CO2 in t)]. ``share_totals`` adds the lines up after
    # their consolidated shares. Stationary, mobile and electricity lines only (fugitive and steam lines have one run).
    parts: dict[int, list[tuple[tuple[str, ...], dict[str, float], float]]] = field(default_factory=dict)
    # BE-11b: open items about the shares (a facility with no entity yet, a record moved off an excluded facility),
    # for the recalculation to count among its needs_input before it totals.
    share_items: list[dict[str, Any]] = field(default_factory=list)
    sources: dict[int, str] = field(default_factory=dict)  # ``id(line)`` -> the source a stationary line is on
    # PRO-97: lines holding several facilities' bills (``line_shares``). ``run_shares``: ``id(line)`` -> [(sub, mass,
    # biogenic CO2, share)] for one with more than one calculator run; ``unfigured``: those that show no figure.
    run_shares: dict[int, list[tuple[tuple[str, ...], dict[str, float], float, float]]] = field(default_factory=dict)
    unfigured: set[int] = field(default_factory=set)
    below_for_left_out: set[int] = field(default_factory=set)  # lines under 100% only for sites left out
    with_left: set[int] = field(default_factory=set)  # lines holding a bill of a site left out
    counting: set[int] = field(default_factory=set)  # lines counting anything else
    per_record: set[int] = field(default_factory=set)  # lines whose CH4 and N2O come from each record


_DIMENSION_RANK = {"MMBtu": 0, "gal": 1, "scf": 1, "short_ton": 2}  # energy first, then volume, then mass


def run_order(sub: tuple[str, ...]) -> tuple[int, str, str]:
    """G2: the fixed order of a line's calculator runs, not upload order: energy unit first, then volume, then mass,
    ties by unit name (then fuel). The first run is the one Step 2 and the method route show."""

    unit = sub[1] if len(sub) > 1 else ""
    return (_DIMENSION_RANK.get(unit, 3), unit, sub[0])


@dataclass
class _Sub:
    """One calculator run inside a line: one fuel and base unit, or one facility."""

    sub: tuple[str, ...]
    rows: list[dict[str, Any]]  # step 3 rows; "driven" rows follow the line's activity quantity
    result: calc.LineResult
    to_unit: str  # the unit the factors are applied in (Step 2's target)
    activity: float  # that activity, in ``to_unit``


@dataclass
class _Bucket:
    family: str
    line: cl.CalculationLine | None
    level2: str
    anchor: str | None
    target: str | None = None
    reason: str | None = None
    no_evidence: bool = False
    contribs: list[Contribution] = field(default_factory=list)
    groups: dict[tuple[str, ...], calc.VehicleGroup] = field(default_factory=dict)
    # Facility lines only: where a zero-evidence electricity line finds its eGRID subregion.
    facility: dict[str, Any] | None = None
    # BE-11b: the line's consolidated share (percent), where it came from, and whether the line is outside the boundary.
    share: float = 100.0
    share_source: dict[str, Any] = field(default_factory=lambda: {"kind": "none"})
    excluded: bool = False
    unmapped: bool = False  # an approach is confirmed and no entity is known for this facility: no share, counted 0


# --- unit and step helpers -----------------------------------------------------------------------
def _display_unit(text: str) -> str:
    for old, new in (("mmBtu", "MMBtu"), ("miles", "mi"), ("gallon", "gal"), ("short ton", "short_ton")):
        text = re.sub(rf"(?<![A-Za-z]){old}(?![A-Za-z])", new, text)
    return text


def _to_tons(ef_unit: str) -> float:
    """Multiplier from the factor's mass (kg, g, lb) to metric tons."""

    first = ef_unit.split()[0]
    return {"kg": 1 / calc.KG_PER_METRIC_TON, "g": 1 / calc.G_PER_METRIC_TON,
            "lb": 1 / calc.LB_PER_METRIC_TON}[first]


def _eq(text: str) -> str:
    return re.sub(r"\bEq (\d)", r"Eq. \1", text)


def _iso(value: Any) -> str | None:
    found = to_date(value)
    return found.isoformat() if found else None


def _fuel_rows(result: calc.LineResult, gwp: dict[str, Any], mobile: bool) -> list[dict[str, Any]]:
    biogenic = BIOGENIC_FLAG in result.flags
    rows: list[dict[str, Any]] = []
    for gas in calc.GASES:
        for step in result.steps:
            if not step.label.startswith(f"{gas} (") or "metric tons" in step.label:
                continue
            activity, ef = list(step.inputs.values())[:2]
            kept_apart = biogenic and gas == "CO2"  # biomass CO2 is shown, and not counted in CO2e
            rows.append({
                "gas": gas, "activity": {"value": activity["value"], "unit": _display_unit(str(activity["unit"]))},
                "ef": {"value": ef["value"], "unit": _display_unit(str(ef["unit"])), "source": ef["source"]},
                "unit_conversion": _to_tons(str(ef["unit"])), "mass_t": step.result,
                "gwp": gwp[gas], "co2e_t": 0.0 if kept_apart else step.result * gwp[gas]["value"],
                "biogenic": kept_apart,
                # CO2 follows the fuel; a vehicle group's CH4 and N2O follow its distance or fuel.
                "driven": not mobile or gas == "CO2"})
    return rows


def _group_miles(sub: _Sub) -> float | None:
    row = next((r for r in sub.rows if r["gas"] == "CH4"), None)
    return float(row["activity"]["value"]) if row is not None and row["activity"]["unit"] == "mi" else None


HHV_SOURCE_STREAM = f"choice|{stationary.hhv_source.CHOICE_ID}|"  # the bills' or the source's heat content (C6)


class _Builder:
    def __init__(self, ref: EmissionFactorReference, ledger: Ledger, inputs: RecalculationInputs,
                 tolerance: float, open_sources: dict[str, bool], with_traces: bool = False,
                 line_decisions: dict[str, dict[str, dict[str, Any]]] | None = None,
                 proposal: Proposal | None = None) -> None:
        self.with_traces = with_traces
        self.proposal = proposal
        self.line_decisions = {key: cast("dict[str, dict[str, Any]]", parts.as_saved(records))
                               for key, records in (line_decisions or {}).items()}
        self.decided: list[DecidedLine] = []
        self._by_share: dict[tuple[str, ...], list[tuple[tuple[str, ...], dict[str, float], float, float]]] = {}
        self._forced_records: dict[str, dict[str, Any]] = {}  # a decision POST's heat content, as if stored
        self._saved_changes: dict[str, str] | None = None  # PRO-132: beside the heat content a decision POST saves
        self._as_stored = False  # PRO-128: the line is being worked as staging would (``_as_before``)
        self._plain: list[tuple[dict[str, Any], dict[str, Any]]] | None = None  # ``_without_heat_content`` is at work
        self._forced_source: dict[str, str | None] = {}  # a decision POST's pick, worked in the run that checks it
        self._forced_gwp: dict[str, str | None] = {}  # the same for its GWP set
        self.setup_facilities: dict[str, dict[str, Any]] = {}  # Setup facility by anchor id (electricity's ZIP code)
        self.ref = self._base_ref = ref  # ``ref`` is the line's source view while a line other than stationary is made
        self.ledger = ledger
        self.inputs = inputs
        self.tolerance = tolerance
        self.open_sources = open_sources
        self.gwp = {gas: self._gwp(gas) for gas in calc.GASES}
        self.default_gwp_set = inputs.gwp_set  # Methodology's; ``inputs.gwp_set`` is the line's while a line is made
        self.needs_input: list[dict[str, Any]] = []
        self.parts: dict[int, list[tuple[tuple[str, ...], dict[str, float], float]]] = {}
        self.sources: dict[int, str] = {}
        self.accepted: Mapping[str, Any] | None = inputs.consolidation_basis
        self.bill_shares: dict[int, float] = {}  # ``id(record)`` -> its share, for bills on a shared line
        self.run_shares: dict[int, list[tuple[tuple[str, ...], dict[str, float], float, float]]] = {}
        # ``id(line)`` -> Step 1 row id -> (its calculator run, its bill's share)
        self.row_info: dict[int, dict[str, tuple[int, float]]] = {}
        self.per_record: set[int] = set()
        self.left_bills: set[int] = set()  # ``id(record)`` of a shared line's bills at sites left out
        # a shared steam line with such a bill -> each facility's (heat content, share)
        self.steam_runs: dict[int, list[tuple[dict[str, Any] | None, float]]] = {}
        self.beside_left_out: set[str] = set()  # the keys of shared lines that hold such a bill and a counted one
        self.unsplit: set[str] = set()  # line keys whose bills' shares could not be worked into one figure
        # (fuel, base) -> everything the category counted of it, to tell a line that holds all of a fuel
        self.fuel_totals: dict[tuple[str, ...], float] = {}
        for c in ledger.contributions:
            if c.family == "mobile" and c.in_total:
                self.fuel_totals[c.sub] = self.fuel_totals.get(c.sub, 0.0) + fuel_units.convert_exact(
                    c.counted, c.unit, c.sub[1])

    def _gwp(self, gas: str) -> dict[str, Any]:
        factor = self.ref.gwp(gas, self.inputs.gwp_set, source="combustion")
        return {"value": factor.value, "source": factor.source}

    # --- one calculator run ---------------------------------------------------------------------
    def heat_records(self, bucket: _Bucket) -> dict[str, dict[str, Any]] | None:
        """The line's decisions, with the heat content a decision POST proposes in the run that checks it."""

        key = bucket.line.key if bucket.line is not None else None
        records = self.line_decisions.get(key) if key is not None else None
        forced = self._forced_records.get(key) if key is not None else None
        return {**(records or {}), **forced} if forced else records

    def heat_choice(self, bucket: _Bucket) -> dict[str, dict[str, Any]] | None:
        """``heat_records``, with the heat content a decision POST is about to change as it is stored: which part of the
        line it is for (``ef_source.heat_run``), while the line is worked without it (PRO-132)."""

        key, moving = bucket.line.key if bucket.line is not None else None, self.proposal
        records = self.heat_records(bucket)
        if moving is None or moving.stored is None or moving.line_key != key or moving.stream != ef_source.HHV_STREAM \
                or "hhv" in stationary.site_decided(records):  # the new one is in place (taken back, it says no part)
            return records
        return {**(records or {}), moving.stream: moving.stored}

    def line_hhv(self, bucket: _Bucket, sub: tuple[str, ...], source: str) -> float | None:
        """The heat content the line's factor matching uses for its run ``sub``: a reviewer's, else the bills' (C6)."""

        key = bucket.line.key if bucket.line is not None else None
        theirs = method_source.company_method_of_line(key, self.inputs.company_methods)
        records = parts.view(self.heat_records(bucket), sub)
        if ef_source.hhv_is_anothers(sub, records):
            return None
        return stationary.matching_hhv(records, source, sub[0], sub[1],
                                       [c for c in bucket.contribs if c.sub == sub], theirs)

    def line_pin(self, bucket: _Bucket) -> str | None:
        """The source a reviewer picked on the line (``ef_source`` decision, or the pick a decision POST is checking)."""

        key = bucket.line.key if bucket.line is not None else None
        if key is None:
            return None
        if key in self._forced_source:
            return self._forced_source[key]
        return ef_source.line_override(self.line_decisions.get(key))

    def line_source(self, bucket: _Bucket) -> tuple[str, str | None, str | None]:
        """(source, flag, why) the line is calculated on: ``NO_SOURCE`` with why when it has none."""

        return ef_source.line_source(self.inputs.ef_choice, bucket.family, self.line_pin(bucket))

    def gwp_pin(self, bucket: _Bucket) -> str | None:
        """The GWP set a reviewer picked on a stationary line (``line_gwp``); none while Methodology has none accepted."""

        key = bucket.line.key if bucket.line is not None else None
        if key is None or bucket.family != "stationary" or self.default_gwp_set is None:
            return None
        if key in self._forced_gwp:
            return self._forced_gwp[key]
        return line_gwp.line_override(self.line_decisions.get(key))

    def _source_shown(self, bucket: _Bucket) -> dict[str, Any]:
        """The line's ``ef_source``: what it is calculated on, what it would follow with no pick, and why it has none."""

        source, flag, why = self.line_source(bucket)
        pin = self.line_pin(bucket)
        default = ef_source.line_source(self.inputs.ef_choice, bucket.family, None)[0]
        code = flag if flag == ef_source.NOT_ACCEPTED_FLAG else ef_source.line_flag(flag)
        return {"id": source or None, "scope_default": default or None,
                "chosen_by": "reviewer" if pin is not None and pin != default else "default",
                **({"flag": code} if code else {}), **({"message": why} if why else {})}

    def _source_pick(self, bucket: _Bucket, shown: Mapping[str, Any]) -> Choice | None:
        """The source choice of a line other than stationary (which has its own): only where there is something to
        pick (several accepted sources supply the table) or a pick to show."""

        table = ef_source.FAMILY_TABLE[bucket.family]
        scope = "s1" if bucket.family == "mobile" else "s2"
        choice = self.inputs.ef_choice[scope]
        accepted = choice["accepted_source_ids"]
        supplying = [s for s in accepted if source_supplies(s, table)]
        if len(supplying) < 2 and self.line_pin(bucket) is None:
            return None
        options = []
        for source_id in ef_source.LINE_SOURCE_IDS:
            if scope == "s1" and source_id not in accepted \
                    and not any(source_supplies(source_id, t) for t in ef_source.SCOPE_TABLES[scope]):
                continue  # a source of grid electricity only (eGRID2023) is no option for a fuel line
            why = (ef_source.not_accepted_why(source_id) if source_id not in accepted
                   else None if source_supplies(source_id, table)
                   else f"{ef_source.label_of(source_id)} has no factors for this line.")
            code = None if why is None else (ef_source.NOT_ACCEPTED_FLAG if source_id not in accepted
                                              else ef_source.NO_FACTOR)
            options.append(ChoiceOption(source_id, ef_source.label_of(source_id), available=why is None,
                                        why_unavailable=why, code=code))
        return Choice(ef_source.CHOICE_ID, "Emission factor source", options,
                      chosen=shown["scope_default"] or "")

    def run_sub(self, bucket: _Bucket, sub: tuple[str, ...], contribs: list[Contribution],
                group: calc.VehicleGroup | None, source: str = DEFAULT_SOURCE_ID) -> _Sub:
        gwp_set = self.inputs.gwp_set
        family = bucket.family
        if family == "electricity":
            amounts = [c.counted / 1000 if c.unit == "kWh" else c.counted for c in contribs]
            mwh = netted(sum(amounts), sum(map(abs, amounts)))
            region = self.ledger.regions.get(sub[0]) or self._region_of(bucket, sub[0])
            if region is None:
                raise calc.CalculationError(f"No eGRID subregion is known for {sub[0]}.")
            result = calc.electricity_location_based(
                [calc.FacilityElectricity(sub[0], calc.Measure(mwh, "MWh"), region)], self.ref,
                gwp_set=gwp_set).lines[0]
            factors = self.ref.electricity(region)
            rows = [{
                "gas": gas, "activity": {"value": mwh, "unit": "MWh"},
                "ef": {"value": factors[gas].value, "unit": factors[gas].unit, "source": factors[gas].source},
                "unit_conversion": 1 / calc.LB_PER_METRIC_TON, "mass_t": result.mass_t[gas],
                "gwp": self.gwp[gas], "co2e_t": result.mass_t[gas] * self.gwp[gas]["value"],
                "biogenic": False, "driven": True,
            } for gas in calc.GASES]
            return _Sub(sub, rows, result, "MWh", mwh)
        fuel, base = sub
        amounts = [fuel_units.convert_exact(c.counted, c.unit, base) for c in contribs]
        quantity = netted(sum(amounts), sum(map(abs, amounts)))
        if family == "stationary":
            item = calc.StationaryFuel(fuel, calc.Measure(quantity, base))
            if source != DEFAULT_SOURCE_ID:  # the GWP stays the engagement's (``self.ref``); the factors are the source's
                item.source, item.source_id = emission_factor_source(source), source
                hhv = self.line_hhv(bucket, sub, source)
                if ef_source.availability(source, fuel, base, hhv=hhv).basis == "per_energy_eq2":
                    # no per-unit factor in the source: Eq. 2 on the line's heat content, with the per-MMBtu factors
                    item.heat_content = calc.Measure(float(hhv or 0), f"MMBtu per {base}")
            result = calc.stationary_combustion([item], self.ref, gwp_set=gwp_set).lines[0]
        else:
            groups = vehicle_data.combined(g for c in contribs if c.per_record for g in c.vehicles) or ([group] if group else [])
            result = calc.mobile_combustion(
                [calc.MobileFuel(fuel, calc.Measure(quantity, base), vehicle_groups=groups)],
                self.ref, gwp_set=gwp_set).lines[0]
        rows = _fuel_rows(result, self.gwp, family == "mobile")
        first = next((r for r in rows if r["gas"] == "CO2"), None)
        to_unit = str(first["activity"]["unit"]) if first else base
        return _Sub(sub, rows, result, to_unit, float(first["activity"]["value"]) if first else 0.0)

    def _region_of(self, bucket: _Bucket, name: str) -> str | None:
        found = electricity.facility_region((bucket.facility or {}).get("gridRegion"), self.inputs.grid_regions.get(name),
                                            self.ref)
        return found[0] if found else None

    # --- a whole line --------------------------------------------------------------------------
    def _scope2_lacks(self, family: str) -> bool:
        """R-4: True when the source chosen for Scope 2 has no factor table for this family (nothing is worked)."""

        table = {"electricity": scope2_source.ELECTRICITY, "steam": scope2_source.THERMAL}.get(family)
        return table is not None and isinstance(self.ref, scope2_source.SourceView) \
            and bool(self.ref.source_id) and scope2_source.lacks(self.ref.source_id, table)

    def _no_region_row(self, bucket: _Bucket) -> bool:
        """True when a facility of the line sits on a region the line's source has no row for (eGRID2023 has no "US
        Average")."""

        if not isinstance(self.ref, scope2_source.SourceView) or not self.ref.source_id:
            return False
        return any((c.sub[0] in self.ledger.no_region_row) for c in bucket.contribs)

    def _no_figure_line(self, bucket: _Bucket, share_pct: float, reason: str = "") -> dict[str, Any]:
        """A line whose accepted records net to 0 or below (BE-11k): its Step 1 rows stay, so the credit can be found,
        and it shows no figure. Counted in no category (``Ledger.no_figure``)."""

        line = bucket.line
        together = {c.sub for c in bucket.contribs} if bucket.family == "electricity" and self.shared(bucket) else None
        first = bucket.contribs[0].sub if bucket.contribs else ("",)
        base = "MWh" if bucket.family == "electricity" else (first[1] if len(first) > 1 else "MMBtu")
        try:
            step1 = self._step1(bucket, _Sub(first, [], None, base, 0.0),  # type: ignore[arg-type]
                                together=together)
        except (fuel_units.UnitError, KeyError, IndexError, ValueError):  # units that do not add (steam by weight)
            step1 = {"rows": [{"period_start": _iso(c.start), "period_end": _iso(c.end or c.start),
                               "document_id": c.record.document_id, "file_name": c.record.file_name,
                               "quantity": c.quantity, "unit": c.unit, "share_in_period": c.share,
                               "counted_quantity": c.counted, "counted_in_base": None,
                               "operator": "−" if c.counted < 0 else "+", "date_missing": c.date_missing,
                               "crosses_period": c.crosses_period, "outside_period": c.outside_period,
                               "period_boundary": c.period_boundary} for c in bucket.contribs],
                     "total": {"quantity": None, "unit": None}}
        why = reason or NO_FIGURE_FLAG  # R-4: or the chosen source has no factor for the line (no_factor_in_source)
        return {
            "key": line.key if line else None, "scope": line.scope if line else "s1",
            "category": line.category if line else COUNTS_TOWARD[bucket.family],
            "counts_toward": COUNTS_TOWARD[bucket.family],
            "level2": line.level2_label if line else bucket.level2,
            "level2_key": line.level2 if line else cl.slug(bucket.level2),
            "label": bucket.anchor or (line.label if line else bucket.level2),
            "facility_id": line.facility_id if line else None,
            "consolidated_share_pct": None if bucket.unmapped else share_pct,  # no share known: never 0
            "step1": step1, "results": None,
            # the company's own figure is theirs whatever our records add up to; with no figure of ours, no difference
            "reported_total_co2e_t": self.inputs.reported_lines.get(line.key) if line else None,
            "difference_t": None, "difference_pct_of_base": None, "status": why, "reason": why,
            "flags": [why], "inputs_incomplete": True}

    # --- a line holding several facilities' bills (PRO-97) ----------------------------------------------
    @staticmethod
    def shared(bucket: _Bucket) -> bool:
        return bucket.line is not None and cl.spans_facilities(bucket.line)

    def _amount(self, family: str, c: Contribution, sub: tuple[str, ...]) -> float:
        """A bill's quantity in its run's own unit, to weigh its share by."""

        if family == "electricity":
            return c.counted / 1000 if c.unit == "kWh" else c.counted
        if family == "fugitive":
            terms = c.terms or {}
            signed = sum(sign * float(terms.get(k, 0.0)) for k, sign in
                         (("P_N", 1), ("C_N", -1), ("P_S", 1), ("C_D", 1), ("R_D", -1)))
            return fuel_units.convert_exact(signed, c.unit, "metric_ton")
        if family == "steam":
            return fuel_units.convert_exact(c.counted, c.unit, "klb" if steam._is_mass(c.unit) else "MMBtu")
        return fuel_units.convert_exact(c.counted, c.unit, sub[1])

    def run_share(self, bucket: _Bucket, sub: tuple[str, ...], contribs: list[Contribution]) -> float:
        """The share of one calculator run, from its bills' own shares."""

        try:
            found = line_shares.weighted(
                (self._amount(bucket.family, c, sub), self.bill_shares.get(id(c.record), 100.0)) for c in contribs)
            kept = [c for c in contribs if id(c.record) not in self.left_bills]
            if found is None and len(kept) < len(contribs):  # with bills of sites left out: ask only if kept cancel too
                found = line_shares.weighted(
                    (self._amount(bucket.family, c, sub), self.bill_shares.get(id(c.record), 100.0)) for c in kept
                ) if kept else 0.0
        except (fuel_units.UnitError, KeyError, ValueError):
            found = None  # a run that cannot be added up has no figure either
        if found is None and bucket.line is not None:
            self.unsplit.add(bucket.line.key)
        return 100.0 if found is None else found

    @staticmethod
    def line_share(shares: list[float], co2e: list[float]) -> float:
        """The line's share: its runs' shares weighted by their CO2e."""

        if len(set(shares)) <= 1:
            return shares[0] if shares else 100.0
        total = sum(co2e)
        if not math.isfinite(total) or total == 0.0:
            return shares[0]
        return sum(c * s for c, s in zip(co2e, shares, strict=True)) / total

    def _co2e(self, mass: Mapping[str, float]) -> float:
        return sum(mass.get(g, 0.0) * self.gwp[g]["value"] for g in calc.GASES)

    def assemble(self, bucket: _Bucket, share_pct: float) -> dict[str, Any]:
        """One line. A line other than stationary reads its factors from its own source (a stationary line's source
        goes on the calculator's items: ``run_sub``), and is worked on its own GWP set."""

        if bucket.family == "stationary":
            held, gwp = self.inputs, self.gwp
            own = self.gwp_pin(bucket) or self.default_gwp_set
            if own == held.gwp_set:
                return self._assemble(bucket, share_pct)
            self.inputs = replace(held, gwp_set=own)
            self.gwp = {gas: self._gwp(gas) for gas in calc.GASES}
            try:
                return self._assemble(bucket, share_pct)
            finally:
                self.inputs, self.gwp = held, gwp
        if bucket.family not in ef_source.FAMILY_TABLE:
            return self._assemble(bucket, share_pct)
        base = self.ref
        self.ref = scope2_source.view(self._base_ref, self.line_source(bucket)[0])
        try:
            return self._assemble(bucket, share_pct)
        finally:
            self.ref = base

    def _no_figure_worked(self, bucket: _Bucket, share_pct: float) -> dict[str, Any]:
        """A stationary line whose records net to 0 or below, with its working: the trace (every record with its
        operator, and the total as it is, 0 or negative) and what happened to its decisions, so a reviewer can mark a
        credit on it and undo it. The line itself still has no ``results``, so no category or scope counts it."""

        out = self._no_figure_line(bucket, share_pct)
        decided = bucket.line is not None and bool(self.line_decisions.get(bucket.line.key))
        if not (self.with_traces or self.proposal is not None or decided):
            return out
        counted, asked = len(self.decided), len(self.needs_input)
        try:
            worked = self._worked(bucket, share_pct)
            for item in self.decided[counted:]:  # Step 1's total as the reviewer's + and − leave it (0 or below)
                out["step1"]["total"]["quantity"] = item.figures.activity_total
        except Exception as exc:  # noqa: BLE001 - the line stays as it was, without its working
            log.warning("the working of a line with no figure could not be built: %s", type(exc).__name__)
            return out
        finally:
            del self.decided[counted:], self.needs_input[asked:]  # nothing of it is counted or asked twice
        for held in (self.parts, self.sources):
            held.pop(id(worked), None)
        for key in ("decisions",) if bucket.unmapped else ("trace", "decisions"):  # no share, no working (null_unmapped)
            if key in worked:
                out[key] = worked[key]
        return out

    def _assemble(self, bucket: _Bucket, share_pct: float) -> dict[str, Any]:
        family = bucket.family
        if bucket.line is not None and bucket.line.key in self.ledger.held_lines:  # PRO-97
            held = self._held(bucket, share_pct, "calculation_failed")
            held["consolidated_share_pct"] = None  # its records' shares were never worked into one
            return held
        if (bucket.line is not None and bucket.line.key in self.ledger.no_figure) or (
                family == "steam" and bucket.contribs and bucket.contribs[0].sub[0] in self.ledger.steam_no_figure):
            return (self._no_figure_worked if family == "stationary" else self._held)(bucket, share_pct)
        return self._worked(bucket, share_pct)

    def _held(self, bucket: _Bucket, share_pct: float, reason: str = "") -> dict[str, Any]:
        """A line with no figure (``_no_figure_line``) that still asks for its emission factor source where several are
        accepted, so the source can be chosen whatever else the line waits for."""

        out = self._no_figure_line(bucket, share_pct, reason)
        if bucket.line is None or bucket.family == "stationary" or bucket.family not in ef_source.FAMILY_TABLE \
                or self._plain is not None or self._source_pick(bucket, self._source_shown(bucket)) is None:
            return out
        out["ef_source"] = self._source_shown(bucket)
        kept, out["consolidated_share_pct"] = out["consolidated_share_pct"], share_pct
        made = self._finish(out, bucket.family, bucket, None, None)
        made["consolidated_share_pct"] = kept
        return made

    def _worked(self, bucket: _Bucket, share_pct: float) -> dict[str, Any]:
        """The line with its figures (``_assemble``, for a line that has them)."""

        family = bucket.family
        if self._scope2_lacks(family) or (family == "electricity" and self._no_region_row(bucket)):
            # R-4: the Scope 2 source has no factor for it: shown, not worked, not counted
            return self._held(bucket, share_pct, ef_source.NO_FACTOR)
        if family == "fugitive":  # the simplified material balance of one refrigerant (``calc_trace/fugitive``)
            if self.shared(bucket) and bucket.contribs:
                share_pct = bucket.share = self.run_share(bucket, bucket.contribs[0].sub, bucket.contribs)
            made = self._fugitive_line(bucket, share_pct)
            if self.shared(bucket):
                self._note_rows(made, bucket, [bucket.contribs[0].sub] if bucket.contribs else [])
            return self._finish(made, family, bucket, None, (str(made["smb"]["gas"]),))
        if family == "steam":  # one facility's purchased steam (``calc_trace/steam``)
            made = self._shared_steam(bucket) if self.shared(bucket) else self._steam_line(bucket, share_pct)
            if self.line_source(bucket)[2] or self.line_pin(bucket) is not None:
                made["ef_source"] = self._source_shown(bucket)
            return self._finish(made, family, bucket, None, (str(made["steam"]["facility"]),))
        subs_order: list[tuple[str, ...]] = []
        counting = [c for c in bucket.contribs if not c.aside]  # a site left out's credits are in no sum
        for sub in [c.sub for c in counting] + list(bucket.groups):
            if sub not in subs_order:
                subs_order.append(sub)
        if family == "electricity" and self.shared(bucket):  # PRO-97: a 0% facility with no region runs nothing
            subs_order = [sub for sub in subs_order if sub[0] not in self.ledger.boundary_only]
        if len(subs_order) > 1 and all(len(sub) == 2 for sub in subs_order):
            subs_order.sort(key=run_order)
        shared = self.shared(bucket)
        regional = shared and family == "electricity"  # one run per facility, each on its own grid region
        if regional:
            # a grid whose bills the company's list keeps comes first: it is the one the company's activity is run on
            kept = {c.sub for c in counting if id(c.record) not in self.left_bills}
            subs_order.sort(key=lambda sub: (sub not in kept, sub))
        # G1: a record in no total sets none of the "counted" period flags; its other flags (fuel match...) stay
        flags = {f for c in bucket.contribs for f in c.flags if c.in_total or f not in PERIOD_FLAGS_OF_COUNTED_RECORDS}
        if bucket.no_evidence:
            flags.add("no_evidence")
            subs_order = subs_order or [self._empty_sub(bucket)]
        subs: list[_Sub] = []
        source = self.line_source(bucket)[0] if family == "stationary" else DEFAULT_SOURCE_ID
        issue: dict[str, Any] | None = None
        heat = ef_source.heat_run(source, subs_order, self.heat_choice(bucket)) if family == "stationary" else None
        failed: list[dict[str, Any]] = []  # G2: the runs that could not be calculated, for the trace's blocking list
        for sub in subs_order:
            mine = [c for c in counting if c.sub == sub]
            try:
                subs.append(self.run_sub(bucket, sub, mine, bucket.groups.get(sub), source))
            except (calc.CalculationError, EmissionFactorNotFoundError, fuel_units.UnitError, KeyError) as exc:
                flags.add("calculation_failed")  # the line stays, with what could be calculated
                printed = ", ".join(sorted({c.unit for c in mine}))
                where = f"{sub[0]} in {ef_source.plain_unit(printed or sub[-1])}" if len(sub) > 1 else "This line"
                why = f"{where} could not be calculated and is not in the line's total."
                missing: str | None = None
                if family == "stationary" and source != DEFAULT_SOURCE_ID:
                    hhv = self.line_hhv(bucket, sub, source)
                    found = ef_source.availability(source, sub[0], sub[1], hhv=hhv)
                    if not found.available:  # never another source's factor in its place: the reviewer picks
                        why, missing = str(found.why), str(found.missing)
                        if len(subs_order) > 1 and sub != heat:  # the line's HHV input is another part's, or none's
                            why = ef_source.mixed_line_why(why, source, sub[0], printed)
                        if issue is None or (issue["fuel"], issue["unit"]) != heat:  # the part the line's HHV is for is shown
                            issue = ef_source.issue(source, sub[0], sub[1], why, str(found.missing), hhv)
                        flags.add(ef_source.reason_of(found.missing))
                no_factor = (missing != "hhv" if missing is not None
                             else isinstance(exc, EmissionFactorNotFoundError))
                failed.append({"sub": list(sub), "why": why, **({"no_factor": True} if no_factor else {}),
                               "message": why if why.startswith(where) else f"{where}: {why}"})
        line = bucket.line
        for s in subs:
            flags |= set(s.result.flags)
        if len(subs_order) > 1 and not regional:  # G2: still mixed when one of the runs failed
            flags.add("mixed_units_or_fuels")
        primary = subs[0] if subs else None
        run_pcts: list[float] = []
        by_share: list[tuple[tuple[str, ...], dict[str, float], float, float]] = []
        if shared and subs and family == "mobile":
            # each record at its own share: CO2 follows its fuel and CH4 and N2O its distance, so the records of each
            # share are worked apart and added
            for s in subs:
                mine = [c for c in counting if c.sub == s.sub]
                for pct in sorted({self.bill_shares.get(id(c.record), 100.0) for c in mine}):
                    part = self.run_sub(bucket, s.sub, [c for c in mine
                                                        if self.bill_shares.get(id(c.record), 100.0) == pct], None)
                    by_share.append((s.sub, dict(part.result.mass_t), float(part.result.biogenic_co2_t), pct))
            run_pcts = [self.run_share(bucket, s.sub, [c for c in counting if c.sub == s.sub]) for s in subs]
            share_pct = bucket.share = self.line_share([p for *_, p in by_share],
                                                       [self._co2e(m) for _, m, _, _ in by_share])
        elif shared and subs:
            run_pcts = [self.run_share(bucket, s.sub, [c for c in counting if c.sub == s.sub]) for s in subs]
            share_pct = bucket.share = self.line_share(run_pcts, [self._co2e(s.result.mass_t) for s in subs])
        whole = replace(primary, activity=sum(s.activity for s in subs)) \
            if regional and primary is not None and len(subs) > 1 else primary
        step1 = self._step1(bucket, primary, subs_order, {s.sub for s in subs},
                            {s.sub for s in subs} if regional else None)
        step2 = self._step2(step1["total"], whole)
        step2["distance"], step2["implied_fuel_economy"] = self._distance(bucket, primary, subs)
        if family == "stationary" and len(subs) > 1:  # one conversion per calculation of a line that mixes units or fuels
            totals: dict[tuple[str, ...], dict[str, Any]] = {
                (r["fuel"], r["base_unit"]): r["total"] for r in step1["runs"]}
            if all(s.sub in totals for s in subs):
                step2["runs"] = [{"fuel": s.sub[0], "base_unit": s.sub[1], "activity": dict(totals[s.sub]),
                                  **self._step2(totals[s.sub], s)} for s in subs]
        rows = [{k: v for k, v in r.items() if k != "driven"} for s in subs for r in s.rows]
        out: dict[str, Any] = {
            "key": line.key if line else None,
            "scope": line.scope if line else ("s2" if family == "electricity" else "s1"),
            "category": line.category if line else COUNTS_TOWARD[family],
            "counts_toward": COUNTS_TOWARD[family],
            "level2": line.level2_label if line else bucket.level2,
            "level2_key": line.level2 if line else cl.slug(bucket.level2),
            "label": bucket.anchor or (line.label if line else bucket.level2),
            "facility_id": line.facility_id if line else None,
            "consolidated_share_pct": share_pct,
            "consolidated_share_source": bucket.share_source, "excluded_from_boundary": bucket.excluded,
            "share_unmapped": bucket.unmapped,
            "method": {"route": self._route(family, primary, bucket),
                       "equations": {gas: _eq(eq) for gas, eq in (primary.result.equations.items() if primary
                                                                  else []) if eq}},
            "step1": step1, "step2": step2, "step3": {"gases": rows},
            "results": self._results([s.result for s in subs], share_pct),
            "company": None, "reported_total_co2e_t": None, "difference_t": None,
            "difference_pct_of_base": None, "status": "not_reported",
            "inputs_incomplete": self.open_sources.get(ROLLUP_SOURCE[family], False), "flags": [],
        }
        if line is None:
            out["reason"] = bucket.reason or "no_calculation_line"
            out["target"] = bucket.target
        else:
            self._company_and_reported(out, bucket, subs, share_pct)
        out["flags"] = sorted(flags | set(out["flags"]))
        if family == "stationary":  # BE-11e: the source the line is calculated on, and why it could not be
            out["ef_source"] = {**self._source_shown(bucket), **({"issue": issue} if issue is not None else {})}
            if (own_set := self.gwp_pin(bucket)) is not None:  # only on a line with a set of its own
                out["gwp_set"] = {"id": own_set, "scope_default": self.default_gwp_set, "chosen_by": "reviewer"}
        elif family in ef_source.FAMILY_TABLE and (
                self.line_source(bucket)[2] or self.line_pin(bucket) is not None):
            out["ef_source"] = self._source_shown(bucket)
        if family == "stationary":  # BE-11a: the figures after the consolidated share, beside the pre-share ones
            out["results"]["share_adjusted"] = share_adjusted(
                out["results"]["mass_t"], out["results"]["gas_co2e_t"], share_pct,
                out["results"]["biogenic_co2_t"])
        if failed:
            out["failed_runs"] = failed  # G2: additive; the trace lists them as blocking
        if shared:
            self._note_rows(out, bucket, [s.sub for s in subs])
            if len(by_share) > 1:
                self.run_shares[id(out)] = by_share
                after = [share_adjusted(mass, {g: mass.get(g, 0.0) * self.gwp[g]["value"] for g in calc.GASES}, pct,
                                        biogenic) for _, mass, biogenic, pct in by_share]
                out["results"]["share_adjusted"] = {
                    "mass_t": {g: sum(a["mass_t"][g] for a in after) for g in after[0]["mass_t"]},
                    "co2e_t": {g: sum(a["co2e_t"][g] for a in after) for g in after[0]["co2e_t"]},
                    "biogenic_co2_t": sum(a["biogenic_co2_t"] for a in after)}
            if len(subs) > 1 and family != "mobile":
                self.run_shares[id(out)] = [(s.sub, dict(s.result.mass_t), float(s.result.biogenic_co2_t), pct)
                                            for s, pct in zip(subs, run_pcts, strict=True)]
                if family == "stationary":  # each calculation after its own share, then added
                    after = [share_adjusted(dict(s.result.mass_t),
                                            {g: s.result.mass_t.get(g, 0.0) * self.gwp[g]["value"] for g in calc.GASES},
                                            pct, float(s.result.biogenic_co2_t))
                             for s, pct in zip(subs, run_pcts, strict=True)]
                    out["results"]["share_adjusted"] = {
                        "mass_t": {g: sum(a["mass_t"][g] for a in after) for g in after[0]["mass_t"]},
                        "co2e_t": {g: sum(a["co2e_t"][g] for a in after) for g in after[0]["co2e_t"]},
                        "biogenic_co2_t": sum(a["biogenic_co2_t"] for a in after)}
        if family == "mobile" and any(c.per_record for c in bucket.contribs):
            self.per_record.add(id(out))
            out["flags"] = sorted({*out["flags"], "per_record_vehicle_data"} - {"ch4_n2o_need_vehicle_groups"})
            worked = [c for c in bucket.contribs if c.per_record and c.in_total]
            if any(c.lacks_data for c in worked):
                out["flags"] = sorted({*out["flags"], vehicle_data.SOME_MISSING,
                                       *([] if any(c.vehicles for c in worked) else [vehicle_data.NONE_CALCULATED])})
                out["inputs_incomplete"] = True
        self.parts[id(out)] = [(s.sub, dict(s.result.mass_t), float(s.result.biogenic_co2_t)) for s in subs]
        if family == "stationary":
            self.sources[id(out)] = source
        return self._finish(out, family, bucket, primary, primary.sub if primary is not None else None)

    def _finish(self, out: dict[str, Any], family: str, bucket: _Bucket, primary: _Sub | None,
                sub: tuple[str, ...] | None) -> dict[str, Any]:
        """The reviewer's decisions on the line read into its working (or its plain trace): ``sub`` is the calculator
        run the category holds it under."""

        line = bucket.line
        if self._plain is not None:
            self._plain.append((out, self._context(family, bucket, primary, out)))
            return out
        records: Mapping[str, Any] | None = self.line_decisions.get(line.key) if line is not None else None
        if self.proposal is not None and line is not None and line.key == self.proposal.line_key:
            made = self.proposal.offer(line.key, self._offered(family, out, bucket, primary, records))
            if made is not None:  # the decision POST's move, worked in as if it were stored
                records = {**(records or {}), self.proposal.stream: made}
                if family == "stationary" and parts.is_heat_stream(self.proposal.stream) \
                        and line.key not in self._forced_records \
                        and (self.proposal.stream.startswith("input|") or (out.get("ef_source") or {}).get("issue")):
                    # a heat content moves a source's Eq. 2: the line is calculated again with it
                    self._forced_records[line.key] = {self.proposal.stream: made}
                    return self.assemble(bucket, float(out["consolidated_share_pct"]))
                if family in ef_source.FAMILY_TABLE and self.proposal.stream == ef_source.STREAM \
                        and line.key not in self._forced_source:
                    # a source pick moves the line's factors, so the line is calculated again on it (its category
                    # follows from the lines as it does for a stored pick)
                    before = self.line_source(bucket)[0]
                    self._forced_source[line.key] = ef_source.line_override({self.proposal.stream: made})
                    if self.line_source(bucket)[0] != before:
                        return self.assemble(bucket, float(out["consolidated_share_pct"]))
                if family == "stationary" and self.proposal.stream == line_gwp.STREAM and line.key not in self._forced_gwp:
                    worked = self.gwp_pin(bucket)  # a set pick moves every gas of the line: worked again on it
                    self._forced_gwp[line.key] = line_gwp.line_override({self.proposal.stream: made})
                    if self.gwp_pin(bucket) != worked:
                        return self.assemble(bucket, float(out["consolidated_share_pct"]))
        subs = self._part_subs(family, bucket) if line is not None else []
        if records:
            records = parts.as_saved(records) or None
        new = {} if self._as_stored else {s: r for s, r in (records or {}).items() if parts.is_new(s, r)}
        if subs:  # PRO-128: what was saved before is read as before; each part then takes its own
            unnamed = {stream: r for stream, r in (records or {}).items() if stream not in new}
            # the consolidated share is judged on the whole line, whose automatic share it replaced
            shared = {parts.SHARE: new[parts.SHARE]} if parts.SHARE in new else {}
            self._decide(family, out, bucket, primary, sub, {**unnamed, **shared})
            if new:  # what was saved before counts, or does not, as it did before these
                out["decisions"] = self._as_before(bucket, float(out["consolidated_share_pct"]), unnamed, new)
            if not self._as_stored:  # with or without traces: the totals are the parts' wherever the panel shows parts
                self._by_part(family, out, bucket, subs, unnamed, new)
            elif said := out.get("decisions"):
                out["decisions"] = {**said, "not_applied": parts.enter_again(said["not_applied"])}
            return out
        others: dict[str, Any] = {}
        if new and bucket.contribs:  # one part: its own records only, under the line's plain names
            mine = parts.records_of(records or {}, (bucket.contribs[0].sub[0], bucket.contribs[0].sub[1]))
            others = {stream: r for stream, r in new.items() if not any(r is kept for kept in mine.values())}
            records = mine
        self._decide(family, out, bucket, primary, sub, records)
        if others:
            said = out.setdefault("decisions", {"applied": [], "not_applied": []})
            said["not_applied"] = [*said["not_applied"], *parts.left(others)]
        return out

    def _decide(self, family: str, out: dict[str, Any], bucket: _Bucket, primary: _Sub | None,
                sub: tuple[str, ...] | None, records: Mapping[str, Mapping[str, Any]] | None) -> None:
        line = bucket.line
        # BE-11i: a company method that is not Eq. 1 on every gas moves the line's default, with or without a decision
        regrouped = self._other_fuel(bucket) not in (None, 0.0)  # PRO-97: other lines moved this group's fuel
        company_default = family == "stationary" and line is not None and any(
            method_source.company_method_of_line(out.get("key"), self.inputs.company_methods).equation(g) != "eq_1" for g in ("CO2", "CH4", "N2O"))
        if records or company_default or regrouped:  # the reviewer's decisions on the line, read into its working
            records = records or {}
            context = self._context(family, bucket, primary, out)
            part = self._working_part(bucket, out, context, records) if family == "stationary" else None
            if part is not None:
                context["working_part"] = part
            decided = decided_trace(family, out, context, records,
                                    serialise=self.with_traces)
            if records or regrouped or decided.figures is not None:  # not where the company's method is only offered
                out["decisions"] = {"applied": decided.applied, "not_applied": decided.not_applied}
            if line is not None and any(n.get("reason") == "needs_reconfirm" for n in decided.not_applied):
                self.needs_input.append({"kind": "eq2_reconfirm", "key": line.key, "message": (
                    f"{out['level2']}, {out['label']}: Eq. 2 was chosen before it could use a heat content the line "
                    "has not decided. Choose it again to confirm; until then the line stays on Eq. 1.")})
            if self.with_traces:
                out["trace"] = decided.trace
            if regrouped and sub is None:  # PRO-97: the group's line holds no record of its own
                sub = self._whole_group(bucket)
            if decided.figures is not None and sub is not None:
                runs = []
                if family == "electricity" and id(out) in self.run_shares:
                    worked_mwh = [r["activity"]["value"] for r in out["step3"]["gases"] if r["gas"] == "CO2"]
                    runs = [(s, dict(m), float(mwh)) for (s, m, _, _), mwh in
                            zip(self.run_shares[id(out)], worked_mwh, strict=True)]
                elif family == "steam" and decided.figures.runs:
                    runs = [(s, dict(m), 0.0) for s, m, _, _ in self.run_shares[id(out)]]
                self.decided.append(DecidedLine(
                    out, family, sub, float(out["step2"]["result"]["quantity"]), decided, decided.figures,
                    source=self.line_source(bucket)[0] if family in ("stationary", "mobile") else None, runs=runs,
                    without_gwps=self._without_gwps(family, bucket, primary, out, records)))
        elif self.with_traces:  # opt-in: the default response carries no trace key at all
            out["trace"] = self._trace(family, out, bucket, primary) if line is not None else None


    @staticmethod
    def _part_subs(family: str, bucket: _Bucket) -> list[tuple[str, ...]]:
        """PRO-128: the fuels and units of a line that holds more than one, in the order of its calculations."""

        if family not in ("stationary", "mobile"):
            return []
        subs: list[tuple[str, ...]] = sorted({c.sub for c in bucket.contribs if len(c.sub) == 2}, key=run_order)
        return subs if len(subs) > 1 else []

    def _as_before(self, bucket: _Bucket, share_pct: float, unnamed: Mapping[str, Mapping[str, Any]],
                   new: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
        """PRO-128: what the line says of the decisions saved before parts were named, with none saved since under a
        part's own name (one saved since under a plain name is stored as it always was, and is read with them; nothing is
        said of it here). Nothing of it is counted or asked."""

        assert bucket.line is not None
        plainly = {stream: r for stream, r in new.items() if not parts.tagged(parts.split(stream)[1])}
        records = {**unnamed, **plainly}
        held = (self.line_decisions, self.proposal, self._forced_records, self._plain, self.with_traces, bucket.share)
        counted, asked = len(self.decided), len(self.needs_input)
        self.line_decisions = {**held[0], bucket.line.key: cast("dict[str, dict[str, Any]]", records)}
        self.proposal, self._forced_records, self._plain, self.with_traces = None, {}, None, False
        nested, self._as_stored = self._as_stored, True
        try:
            line = self._worked(bucket, share_pct)
        finally:
            self.line_decisions, self.proposal, self._forced_records, self._plain, self.with_traces, bucket.share = held
            self._as_stored = nested
            del self.decided[counted:], self.needs_input[asked:]
        for made in (self.parts, self.sources, self.run_shares, self.row_info):
            made.pop(id(line), None)
        said = line.get("decisions") or {"applied": [], "not_applied": []}
        since = {(t, i, side) for t, i, side in map(parts.split, plainly)}
        return {key: [e for e in said[key] if (e["target"], str(e["id"]), e.get("side") or "") not in since]
                for key in ("applied", "not_applied")}

    def _part(self, family: str, bucket: _Bucket, sub: tuple[str, ...], share_pct: float,
              records: Mapping[str, Mapping[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """One part as a line of its own unit, calculated with its own records, and its context. Nothing of it is
        counted or asked."""

        assert bucket.line is not None
        held = (self.line_decisions, self.proposal, self._forced_records, self._plain)
        counted, asked = len(self.decided), len(self.needs_input)
        inputs, key = self.inputs, bucket.line.key
        # the company's activity and total are the whole line's: no part is compared with them
        self.inputs = replace(inputs,
                              reported_lines={k: v for k, v in inputs.reported_lines.items() if k != key},
                              reported_activity={k: v for k, v in inputs.reported_activity.items() if k != key})
        alone = replace(bucket, contribs=[c for c in bucket.contribs if c.sub == sub],
                        groups={k: v for k, v in bucket.groups.items() if k == sub})
        self.line_decisions = {**held[0], bucket.line.key: cast("dict[str, dict[str, Any]]", dict(records))}
        self.proposal, self._forced_records, self._plain = None, {}, []
        try:
            self._worked(alone, share_pct)
            made = self._plain[0] if self._plain else None
        finally:
            self.line_decisions, self.proposal, self._forced_records, self._plain = held
            self.inputs = inputs
            del self.decided[counted:], self.needs_input[asked:]
        if made is not None:  # a mobile part's records at each share, for its gas masses (CH4 and N2O follow distance)
            self._by_share[sub] = list(self.run_shares.get(id(made[0]), ()))
            for kept in (self.parts, self.sources, self.run_shares, self.row_info):
                kept.pop(id(made[0]), None)
        return made

    def _pieces(self, out: dict[str, Any], made: list[tuple[tuple[str, ...], dict[str, Any], dict[str, Any] | None]]
                ) -> list[parts.Piece]:
        calculated = [(r["fuel"], r["base_unit"]) for r in out["step1"].get("runs") or [] if r.get("calculated")]
        found: list[parts.Piece] = []
        for sub, _, trace in made:
            if trace is None:
                continue
            tag = run_tag(sub[0], sub[1]) if len(calculated) > 1 or sub not in calculated else ""
            first = calculated[0] == sub if calculated else not found
            found.append(parts.Piece((sub[0], sub[1]), trace, tag, first))
        return found

    def _part_traces(self, family: str, out: dict[str, Any], bucket: _Bucket, subs: list[tuple[str, ...]]
                     ) -> list[parts.Piece]:
        """Each part's automatic working, as a decision on one of its inputs is made on it."""

        assert bucket.line is not None
        share = float(out["consolidated_share_pct"])
        records = self.line_decisions.get(bucket.line.key) or {}  # as stored: not a move in the run that checks it
        made = []
        for sub in subs:
            own = parts.records_of(records, (sub[0], sub[1]))
            found = self._part(family, bucket, sub, share, own)
            if found is not None:
                made.append((sub, found[0], build_trace(family, found[0], found[1])))
        return self._pieces(out, made)

    def _old_by_part(self, family: str, out: dict[str, Any], bucket: _Bucket, subs: list[tuple[str, ...]],
                     before: Mapping[str, Mapping[str, Any]], applied: list[dict[str, Any]]
                     ) -> dict[tuple[str, str], dict[str, Mapping[str, Any]]]:
        heat = self._heat_context(bucket, out) if family == "stationary" else None
        return parts.assigned(before, applied, subs, (heat["fuel"], heat["unit"]) if heat else None)

    @staticmethod
    def _read_by(sub: tuple[str, ...], new: Mapping[str, Mapping[str, Any]],
                 old: Mapping[tuple[str, str], Mapping[str, Mapping[str, Any]]], *, settle: bool = True
                 ) -> dict[str, Mapping[str, Any]]:
        own = parts.records_of(new, (sub[0], sub[1]))
        for stream, record in old.get((sub[0], sub[1]), {}).items():
            target, target_id, side = parts.split(stream)
            own.setdefault(f"{target}|{parts.plain(target_id)[0]}|{side}",
                           parts.settled(record, stream) if settle else record)
        return own

    def _at_each_share(self, sub: tuple[str, ...], pct: float) -> list[tuple[float, Callable[[str], float]]]:
        """PRO-128: (share, that share's part of each gas) for one part of a line: one entry at the part's share,
        except for a mobile part whose records count at different shares, where each gas follows its own records."""

        runs = self._by_share.get(sub) or []
        if len({run[3] for run in runs}) < 2:
            return [(pct, lambda gas: 1.0)]
        totals = {g: sum(run[1].get(g, 0.0) for run in runs) for g in calc.GASES}

        def fraction(mass: Mapping[str, float], first: bool) -> Callable[[str], float]:
            return lambda gas: mass.get(gas, 0.0) / totals[gas] if totals.get(gas) else float(first)

        return [(run[3], fraction(run[1], index == 0)) for index, run in enumerate(runs)]

    def _record_shares(self, bucket: _Bucket) -> list[float]:
        return sorted({float(self.bill_shares.get(id(c.record), 100.0)) for c in bucket.contribs})

    def _by_part(self, family: str, out: dict[str, Any], bucket: _Bucket, subs: list[tuple[str, ...]],
                 before: Mapping[str, Mapping[str, Any]], new: Mapping[str, Mapping[str, Any]]) -> None:
        """PRO-128: the line's parts each worked as a line of its own unit with its own decisions, and added up.
        ``before``: decisions saved before parts were named, which stay on the part they count on now (``_decide``
        has just said which). The line's figures are the parts' added wherever they differ from the line worked whole
        (a decision that names its part, or a company method on a part)."""

        assert bucket.line is not None
        said = out.get("decisions") or {"applied": [], "not_applied": []}
        earlier = parts.enter_again(said["not_applied"])
        if said["not_applied"]:
            said = out["decisions"] = {"applied": said["applied"], "not_applied": earlier}
        share = float(out["consolidated_share_pct"])
        old = self._old_by_part(family, out, bucket, subs, before, said["applied"])
        if not new:  # display only: a heat content that counts on nothing keeps its box on its part
            heat = self._heat_context(bucket, out) if family == "stationary" else None
            old = parts.with_history(old, {k: r for k, r in before.items() if parts.is_heat_stream(k)},
                                     (heat["fuel"], heat["unit"]) if heat else None)
        if parts.SHARE in new:
            new, stale = parts.judged_share(new, said["applied"], self._record_shares(bucket),
                                            float(out["consolidated_share_pct"]))
            if stale:
                earlier = [e for e in earlier if e["id"] != "share"] + stale
                said = out["decisions"] = {"applied": said["applied"], "not_applied": earlier}
        # A heat content saved before parts were named stays used for whatever joins the line: nothing saved moves.
        kept_heat = {k: r for k, r in before.items()
                     if parts.is_heat_stream(k) and (r.get("decision") or {}).get("status") in ("accepted", "edited")}
        needing = [s for s in subs if ef_source.no_unit_factor_why(self.line_source(bucket)[0], s[0], s[1])
                   ] if new and kept_heat else []  # only a part with no factor per unit can't do without it
        standing = self._still_standing(kept_heat, {**before, **new}, needing)
        for part, records in standing.items():
            old[part] = {**old.get(part, {}), **records}
        worked: list[tuple[tuple[str, ...], dict[str, Any], Decided]] = []
        read: set[int] = set()
        shown: list[tuple[tuple[str, ...], dict[str, Any], dict[str, Any] | None]] = []
        for sub in subs:
            read.update(id(r) for r in parts.records_of(new, (sub[0], sub[1])).values())
            own = self._read_by(sub, new, old)
            own.update({k: parts.settled(r, k) for k, r in standing.get((sub[0], sub[1]), {}).items()})
            found = self._part(family, bucket, sub, share, own)
            if found is None:
                return
            if (found[0].get("results") or {}).get("total_co2e_t") is None:  # nothing to work the line's GWP into
                own = {stream: r for stream, r in own.items() if not parts.is_gwp(stream)}
            decided = decided_trace(family, found[0], found[1], own, serialise=self.with_traces)
            worked.append((sub, found[0], decided))
            if decided.trace is not None:  # who decided what, on the part's own inputs
                shown.append((sub, found[0], with_decisions(decided.trace, own)))
        if self.with_traces and out.get("trace"):
            out["trace"] = parts.merge(out["trace"], self._pieces(out, shown))
        if not new:
            # nothing decided since: what is said of the line's decisions stays; only its figures follow the parts
            # Not one undone since, nor where the company's accepted heat content moves the line: Step 3 shows the parts.
            theirs = method_source.company_method_of_line(out.get("key"), self.inputs.company_methods).heat
            if (kept_heat and not (theirs is not None and theirs.accepted)) or not self._differs(out, worked):
                return
            self._add_parts(family, out, bucket, subs, worked, [dict(e) for e in said["applied"]])
            return
        applied, not_applied = parts.outcomes([((s[0], s[1]), d.applied, d.not_applied) for s, _, d in worked])
        missed = parts.left({k: r for k, r in new.items() if id(r) not in read and k != parts.SHARE})
        # said by the part that read it: every other earlier "not applied" stays said
        redone = {(t, i) for held in old.values() for t, i, _ in map(parts.split, held)}
        if parts.SHARE in new:  # it stands
            redone.add(("input", "share"))
        out["decisions"] = {"applied": applied, "not_applied": [
            *not_applied, *missed, *(e for e in earlier if (e["target"], str(e["id"])) not in redone)]}
        self._add_parts(family, out, bucket, subs, worked, applied)

    @staticmethod
    def _still_standing(saved: Mapping[str, Mapping[str, Any]], records: Mapping[str, Mapping[str, Any]],
                        subs: list[tuple[str, ...]]) -> dict[tuple[str, str], dict[str, Mapping[str, Any]]]:
        """The heat content saved before parts were named, on each part it is still used for once something has been
        decided since: it names no fuel, so it counts on every part in its unit that has nothing else said for it (open
        flag 332)."""

        out: dict[tuple[str, str], dict[str, Mapping[str, Any]]] = {}
        for sub in subs:
            if ef_source.hhv_available(saved, sub[1]) is None:
                continue
            mine = parts.records_of(records, (sub[0], sub[1]))
            held = {k: r for k, r in saved.items() if ef_source.part_of(r) is None and mine.get(k, r) is r}
            if held:
                out[(sub[0], sub[1])] = held
        return out

    def _differs(self, out: dict[str, Any], worked: list[tuple[tuple[str, ...], dict[str, Any], Decided]]) -> bool:
        """Whether the parts, each as the panel shows it, add up to something else than the line worked whole."""

        whole = next((d.figures for d in self.decided if d.line is out), None)
        results = out.get("results")
        if results is None or results.get("total_co2e_t") is None:
            return False
        shown: list[tuple[Mapping[str, float], float]] = []
        counted = {tuple(s) for s, mass, _ in self.parts.get(id(out), []) if any(mass.values())}
        for sub, line, decided in worked:
            found = line.get("results") or {}
            mine = decided.figures.mass_t if decided.figures is not None else found.get("mass_t") or {}
            if tuple(sub) in counted and not any(mine.values()):
                return False  # the line counts this part and it has no figure of its own: following the parts would drop it
            if decided.figures is not None:
                shown.append((decided.figures.mass_t, decided.figures.total_co2e_t))
            elif found.get("total_co2e_t") is not None:
                shown.append((found["mass_t"], found["total_co2e_t"]))
            else:
                return False
        mass = whole.mass_t if whole is not None else results["mass_t"]
        total = whole.total_co2e_t if whole is not None else results["total_co2e_t"]
        return not (math.isclose(sum(t for _, t in shown), float(total), rel_tol=1e-9) and all(
            math.isclose(sum(float(m.get(g, 0.0)) for m, _ in shown), float(mass.get(g, 0.0)), rel_tol=1e-9,
                         abs_tol=1e-12) for g in calc.GASES))

    def _total_up(self, out: dict[str, Any]) -> None:
        if self.with_traces and out.get("trace") and (out.get("results") or {}).get("total_co2e_t") is not None:
            parts.total_up(out["trace"], out["results"], float(out["consolidated_share_pct"]))

    def _add_parts(self, family: str, out: dict[str, Any], bucket: _Bucket, subs: list[tuple[str, ...]],
                   worked: list[tuple[tuple[str, ...], dict[str, Any], Decided]], applied: list[dict[str, Any]]) -> None:
        """The line's figures as its parts' added, for the totals to count (``line_totals``). Nothing where a part
        has no figure: the line stays as calculated."""

        left: list[dict[str, Any]] = (out.get("decisions") or {}).get("not_applied", [])
        held = {s: (mass, bio) for s, mass, bio in self.parts.get(id(out), [])}
        runs = out["step1"].get("runs") or []
        calculated = [(r["fuel"], r["base_unit"]) for r in runs if r.get("calculated")]
        if out.get("results") is not None and len(calculated) == 1 and calculated[0] in subs:
            # one part calculates: the line's own figures are that part's, decided
            _, line, decided = worked[subs.index(calculated[0])]
            if decided.figures is not None:
                self.decided[:] = [d for d in self.decided if d.line is not out]
                self.decided.append(DecidedLine(
                    out, family, calculated[0], float(line["step2"]["result"]["quantity"]),
                    Decided(out.get("trace"), applied, left, decided.figures,
                            decided.default), decided.figures, source=self.line_source(bucket)[0]))
            return
        if out.get("results") is None or [tuple(s) for s in subs] != calculated or any(s not in held for s in subs):
            return
        given: list[dict[str, Any]] = []
        lines: list[dict[str, Any]] = []
        before: list[tuple[tuple[str, ...], dict[str, float], float]] = []
        for index, (sub, line, decided) in enumerate(worked):
            figures = decided.figures
            automatic = float(line["step2"]["result"]["quantity"])  # before the part's decisions are written
            if figures is not None:
                DecidedLine(line, family, sub, float(line["step2"]["result"]["quantity"]), decided, figures,
                            source=self.line_source(bucket)[0]).write(self.tolerance)
            results = line.get("results")
            if results is None or results.get("total_co2e_t") is None:
                return
            mine = [dict(e) for e in applied if e.get("side") != "company" and parts.belongs(e, (sub[0], sub[1]))]
            rows = {}
            for row in line["step3"]["gases"]:
                entered = (figures.rows.get(row["gas"]) or {}) if figures is not None else {}
                if "gwp" in entered:
                    rows[row["gas"]] = {"gwp": entered["gwp"]}
            for pct, fraction in self._at_each_share(sub, float(line["consolidated_share_pct"])):
                given.append({
                    "mass_t": {g: float(v) * fraction(g) for g, v in results["mass_t"].items()},
                    "gas_co2e_t": {g: float(v) * fraction(g) for g, v in results["gas_co2e_t"].items()},
                    "mwh": float(line["step2"]["result"]["quantity"]) * fraction("CO2"), "share": pct,
                    "biogenic_co2_t": float(results.get("biogenic_co2_t") or 0.0) * fraction("CO2"),
                    "biogenic_before": held[sub][1] * fraction("CO2"), "rows": rows, "applied": mine})
                before.append((sub, {g: float(v) * fraction(g) for g, v in held[sub][0].items()},
                               automatic * fraction("CO2")))
            lines.append(line)
        results = [ln["results"] for ln in lines]

        def added(key: str) -> dict[str, float]:
            return {g: sum(float(r[key].get(g, 0.0)) for r in results) for g in calc.GASES}

        sum_co2e = sum(float(r["sum_co2e_t"]) for r in results)
        total = sum(float(r["total_co2e_t"]) for r in results)
        shares = [g["share"] for g in given]
        pct = shares[0] if len(set(shares)) == 1 else (
            sum(sum(g["gas_co2e_t"].values()) * g["share"] for g in given) / sum_co2e
            if sum_co2e else float(out["consolidated_share_pct"]))
        adjusted = [share_adjusted(g["mass_t"], g["gas_co2e_t"], g["share"], g["biogenic_co2_t"]) for g in given]
        figures = Figures(
            mass_t=added("mass_t"), gas_co2e_t=added("gas_co2e_t"), sum_co2e_t=sum_co2e, total_co2e_t=total,
            biogenic_co2_t=sum(float(r.get("biogenic_co2_t") or 0.0) for r in results),
            activity=float(lines[0]["step2"]["result"]["quantity"]),
            activity_total=float(lines[0]["step1"]["total"]["quantity"]), runs=given,
            row_share_pct=pct if pct != float(out["consolidated_share_pct"]) else None,
            share_adjusted={"mass_t": {g: sum(a["mass_t"].get(g, 0.0) for a in adjusted) for g in calc.GASES},
                            "co2e_t": {g: sum(a["co2e_t"].get(g, 0.0) for a in adjusted) for g in calc.GASES},
                            "biogenic_co2_t": sum(a["biogenic_co2_t"] for a in adjusted)})

        def finish(whole: dict[str, Any]) -> None:
            gases: list[dict[str, Any]] = []
            for index, line in enumerate(lines):
                own = whole["step1"]["runs"][index]
                own["total"] = {**own["total"], "quantity": line["step1"]["total"]["quantity"]}
                if "runs" in whole["step2"]:  # a mobile line of two fuels in one unit has one conversion
                    own = whole["step2"]["runs"][index]
                    own["result"] = {**own["result"], "quantity": line["step2"]["result"]["quantity"]}
                    own["activity"] = {**own["activity"],
                                       "quantity": whole["step1"]["runs"][index]["total"]["quantity"]}
                    own["factor"] = line["step2"]["factor"]
                gases.extend(line["step3"]["gases"])
                if any(str(e.get("id", "")).startswith("equation:") for e in given[index]["applied"]):  # a chosen one
                    whole["method"]["equations"].update(line["method"]["equations"])
            whole["step2"]["factor"] = lines[0]["step2"]["factor"]
            whole["step3"]["gases"] = gases
            self._total_up(whole)

        self.decided[:] = [d for d in self.decided if d.line is not out]
        outcome = Decided(out.get("trace"), applied, left, figures, worked[0][2].default)
        self.decided.append(DecidedLine(out, family, subs[0], before[0][2], outcome, figures,
                                        source=self.line_source(bucket)[0], runs=before, finish=finish))

    @staticmethod
    def _row_ids(out: dict[str, Any], bucket: _Bucket) -> list[tuple[str, Contribution]]:
        """The counted Step 1 rows as the trace names them (``calc_trace/_line``), each with its record."""

        ordered = sorted(bucket.contribs, key=lambda c: (_iso(c.start) or "9999", c.record.file_name or ""))
        rows = out["step1"]["rows"]
        if len(ordered) != len(rows):
            return []
        found: list[tuple[str, Contribution]] = []
        for row, c in zip(rows, ordered, strict=True):
            if row.get("counted_in_base") is not None:
                found.append((f"{row['document_id']}/{row.get('candidate_id') or len(found)}", c))
        return found

    def _fuel_driven(self, out: dict[str, Any], bucket: _Bucket) -> set[str]:
        """PRO-97: the Step 1 rows worked from their own non-road vehicle data: their fuel is the fuel of the line's
        CH4 and N2O (Eq. 5)."""

        return {row for row, c in self._row_ids(out, bucket)
                if c.per_record and c.vehicles and not any(g.on_road for g in c.vehicles)}

    @staticmethod
    def _whole_group(bucket: _Bucket) -> tuple[str, ...] | None:
        """The fuel and unit whose whole quantity a lone non-road Setup group on this line used, or None."""

        return next((sub for sub, group in bucket.groups.items()
                     if not group.on_road and group.fuel_quantity is not None
                     and group.fuel_quantity.source == vehicle_data.ALL_OF_THE_FUEL), None)

    def _other_fuel(self, bucket: _Bucket) -> float | None:
        """PRO-97: for a line whose group used all of a fuel, the gallons reviewers' decisions on the fuel's other lines
        added (those lines are built first); None for any other line."""

        sub = self._whole_group(bucket)
        if sub is None:
            return None
        added = 0.0
        for item in self.decided:
            if item.family == "mobile" and item.sub[:2] == sub[:2] and bucket.line is not None \
                    and item.line["key"] != bucket.line.key:
                change = item.figures.activity - item.activity
                unit = item.line["step2"]["result"]["unit"]
                added += change if unit == "gal" else fuel_units.convert_exact(change, unit, "gal")
        return added

    def _note_rows(self, out: dict[str, Any], bucket: _Bucket, subs: list[tuple[str, ...]]) -> None:
        """Each Step 1 row of a shared line with its calculator run and its bill's share, so a record a reviewer
        changes moves the line's share with it. Rows are named as the trace names them (``calc_trace/_line``)."""

        found = {row: (subs.index(c.sub) if c.sub in subs else 0, self.bill_shares.get(id(c.record), 100.0))
                 for row, c in self._row_ids(out, bucket)}
        if found:
            self.row_info[id(out)] = found

    def _shared_steam(self, bucket: _Bucket) -> dict[str, Any]:
        """Steam on a line of several facilities: each facility's bills at its own heat content and share."""

        by_facility: dict[str, list[Contribution]] = {}
        for c in bucket.contribs:
            by_facility.setdefault(c.sub[0], []).append(c)
        pcts = [self.run_share(bucket, (name,), mine) for name, mine in by_facility.items()]
        if len(by_facility) < 2:
            bucket.share = pcts[0] if pcts else bucket.share
            out = self._steam_line(bucket, bucket.share)
            self._note_rows(out, bucket, list((n,) for n in by_facility))
            return out
        worked = [steam.line_parts(mine, facility=name, heat_content=self.inputs.steam_heat_content.get(name),
                                   ref=self.ref, gwp=self.gwp, gwp_set=self.inputs.gwp_set, share_pct=pct, iso=_iso)
                  for (name, mine), pct in zip(by_facility.items(), pcts, strict=True)]
        bucket.share = self.line_share(pcts, [w["results"]["sum_co2e_t"] for w in worked])
        out = self._steam_line(bucket, bucket.share)
        mass = {g: sum(w["results"]["mass_t"][g] for w in worked) for g in calc.GASES}
        co2e = {g: sum(w["results"]["gas_co2e_t"][g] for w in worked) for g in calc.GASES}
        out["results"].update(mass_t=mass, gas_co2e_t=co2e, sum_co2e_t=sum(co2e.values()),
                              total_co2e_t=sum(co2e.values()) * bucket.share / 100)
        if any(id(c.record) in self.left_bills for c in bucket.contribs):  # which rows a decision must not count
            self._note_rows(out, bucket, [(name,) for name in by_facility])
            self.steam_runs[id(out)] = [(w["steam"]["enthalpy"], pct) for w, pct in zip(worked, pcts, strict=True)]
        self.run_shares[id(out)] = [((name,), dict(w["results"]["mass_t"]), 0.0, pct)
                                    for name, w, pct in zip(by_facility, worked, pcts, strict=True)]
        return out

    def _offered(self, family: str, out: dict[str, Any], bucket: _Bucket, primary: _Sub | None,
                 records: Mapping[str, Mapping[str, Any]] | None) -> dict[str, Any] | None:
        """The automatic trace a decision POST is made on. On a stationary line it also says what is stored with the
        decision (PRO-132): the ``part`` its inputs are about, the ``heat_part`` its heat content is for, and, when the
        heat content is the decision, the changes counting now that do not say their part (``kept_changes``)."""

        context = self._context(family, bucket, primary, out)
        trace = build_trace(family, out, context)
        subs = self._part_subs(family, bucket)
        heat = context.get("heat_run") if family == "stationary" else None
        if self.proposal is not None and parts.is_heat_stream(self.proposal.stream) and heat is not None and heat["tag"] \
                and self._saved_changes is None:  # once: this is the line before the heat content is worked in
            said = decided_trace(family, out, context, records or {}, serialise=False).applied
            self._saved_changes = {}
            for entry in said:
                stream = f"{entry['target']}|{entry['id']}|{entry.get('side') or ''}"
                record = (records or {}).get(stream) or {}
                if of_one_part(entry["target"], entry["id"]) and ef_source.part_of(record) is None \
                        and not parts.is_named(record):
                    self._saved_changes[stream] = str((record.get("decision") or {}).get("at") or "")
        if trace is not None and subs:  # PRO-128: each part's own inputs, under its own names
            pieces = self._part_traces(family, out, bucket, subs)
            records = parts.as_saved(records or {})
            new = {stream: r for stream, r in records.items() if parts.is_new(stream, r)}
            before = {stream: r for stream, r in records.items() if stream not in new}
            applied = self._as_before(bucket, float(out["consolidated_share_pct"]), before, new)["applied"] \
                if before else []
            old = self._old_by_part(family, out, bucket, subs, before, applied)
            return {**parts.merge(trace, pieces), "named": True, "shares": self._record_shares(bucket),
                    "saved_changes": self._saved_changes or {},
                    "parts": {run_tag(*p.part): list(p.part) for p in pieces},
                    "held": parts.held(parts.with_history(
                        {(s[0], s[1]): self._read_by(s, new, old, settle=False) for s in subs}, before,
                        (heat["fuel"], heat["unit"]) if heat else None))}
        if trace is None:
            return trace
        if family == "stationary" and context.get("fuel") is not None:
            part = [context["fuel"], context["ef_source"]["unit"]]
        elif family == "mobile" and bucket.contribs and len(bucket.contribs[0].sub) == 2:
            part = list(bucket.contribs[0].sub)  # it stays that fuel's when another arrives
        else:
            return trace
        return {**trace, "part": part, "named": True,
                "shares": self._record_shares(bucket),
                **({"heat_part": [heat["fuel"], heat["unit"]]} if heat is not None else {}),
                "saved_changes": self._saved_changes or {},
                # a change saved while the line held another part too is under its part's name
                "held": (parts.records_of(records or {}, bucket.contribs[0].sub)
                         if bucket.contribs and len(bucket.contribs[0].sub) == 2 else {})}

    def _working_part(self, bucket: _Bucket, out: dict[str, Any], context: dict[str, Any],
                      records: Mapping[str, Mapping[str, Any]]) -> WorkingPart | None:
        """PRO-132: the one part of the line that is calculated without the heat content saved for the other. None for a
        heat content saved before a part was stored with it: its line stays as it was."""

        heat = context.get("heat_run")
        if heat is None or heat["waiting"] or not heat["tag"] or ef_source.part_of(records.get(ef_source.HHV_STREAM)) is None \
                or "hhv" not in stationary.site_decided(records):
            return None
        calculated = [r for r in out["step1"]["runs"] if r["calculated"]]
        if len(calculated) != 2 or (calculated[0]["fuel"], calculated[0]["base_unit"]) == (heat["fuel"], heat["unit"]):
            return None
        found = self._without_heat_content(bucket, float(out["consolidated_share_pct"]), records)
        if found is None:
            return None
        line, plain = found
        shares = {sub: pct for sub, _, _, pct in self.run_shares.get(id(out), ())}  # PRO-97: each part's own
        new = self.proposal.stream if self.proposal is not None and bucket.line is not None \
            and bucket.line.key == self.proposal.line_key else None
        mine = (calculated[0]["fuel"], calculated[0]["base_unit"])
        other = shares.get((calculated[1]["fuel"], calculated[1]["base_unit"]), float(out["consolidated_share_pct"]))
        return WorkingPart(line, plain, run_tag(*mine), plain.get("other_parts") or (), new,
                           share=float(line["consolidated_share_pct"]), other_share=other)

    def _without_heat_content(self, bucket: _Bucket, share_pct: float, records: Mapping[str, Mapping[str, Any]]
                              ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """The line as calculated without its heat content, and its context. Nothing of it is counted or asked."""

        assert bucket.line is not None
        held = (self.line_decisions, self.proposal, self._forced_records)
        counted, asked = len(self.decided), len(self.needs_input)
        rest = {k: dict(v) for k, v in records.items() if k != ef_source.HHV_STREAM}
        self.line_decisions, self.proposal, self._forced_records = {**held[0], bucket.line.key: rest}, None, {}
        self._plain = []
        try:
            self._worked(bucket, share_pct)
            line, context = self._plain[0]
        finally:
            self.line_decisions, self.proposal, self._forced_records = held
            self._plain = None
            del self.decided[counted:], self.needs_input[asked:]
        for made in (self.parts, self.sources, self.run_shares, self.row_info):
            made.pop(id(line), None)
        return (line, context) if sum(r["calculated"] for r in line["step1"]["runs"]) == 1 else None

    def _without_gwps(self, family: str, bucket: _Bucket, primary: _Sub | None, out: dict[str, Any],
                      records: Mapping[str, Mapping[str, Any]]) -> Callable[[], Decided] | None:
        others = {k: v for k, v in records.items() if not k.startswith(f"input|{fugitive.COMPONENT_GWP}")}
        if family != "fugitive" or len(others) == len(records):
            return None
        return lambda: decided_trace(family, out, self._context(family, bucket, primary, out), others,
                                     serialise=self.with_traces)

    def _fugitive_line(self, bucket: _Bucket, share_pct: float) -> dict[str, Any]:
        """One refrigerant's line: its records' terms, the balance, and the GWP the category counted it with."""

        line = bucket.line
        by_gas: dict[str, list[Contribution]] = {}
        for c in bucket.contribs:
            by_gas.setdefault(c.sub[0], []).append(c)
        own = line.level2_label if line else bucket.level2
        gwp_set = self.inputs.refrigerant_gwp_set
        if len(by_gas) > 1:  # one balance per refrigerant: a line holding two is blocked, never summed under one GWP
            parts = fugitive.mixed_parts(by_gas, own=own, gwps={g: self.ledger.refrigerant_gwp.get(g) for g in by_gas},
                                         gwp_set=gwp_set, share_pct=share_pct, iso=_iso)
        else:
            gas = next(iter(by_gas), own)
            gwp = self.ledger.refrigerant_gwp.get(gas)
            if gwp is None and not by_gas:  # the company's figures, no evidence: the reference GWP, when it has one
                try:
                    found = self.ref.gwp(gas, gwp_set, source="fugitive_refrigerants")
                    gwp = {"value": found.value, "source": found.source}
                except EmissionFactorNotFoundError:
                    gwp = None
            awaiting = "component GWPs" if fugitive.blend_of(gas, self.ref) is not None else "a GWP"
            parts = fugitive.line_parts(bucket.contribs, gas=gas, gwp=gwp, gwp_set=gwp_set, share_pct=share_pct,
                                        iso=_iso, awaiting=awaiting)
        out: dict[str, Any] = {
            "key": line.key if line else None, "scope": line.scope if line else "s1",
            "category": line.category if line else "fugitive", "counts_toward": "fugitive",
            "level2": line.level2_label if line else bucket.level2,
            "level2_key": line.level2 if line else cl.slug(bucket.level2),
            "label": bucket.anchor or (line.label if line else bucket.level2),
            "facility_id": line.facility_id if line else None, "consolidated_share_pct": share_pct,
            "consolidated_share_source": bucket.share_source, "excluded_from_boundary": bucket.excluded,
            "share_unmapped": bucket.unmapped,
            "method": parts["method"], "step1": parts["step1"], "step2": parts["step2"], "step3": parts["step3"],
            "results": parts["results"], "smb": parts["smb"],
            "company": None, "reported_total_co2e_t": None, "difference_t": None,
            "difference_pct_of_base": None, "status": "not_reported",
            "inputs_incomplete": self.open_sources.get(ROLLUP_SOURCE["fugitive"], False),
            "flags": sorted({*parts["flags"], *(["no_evidence"] if bucket.no_evidence else [])}),
        }
        if line is None:
            out["reason"] = bucket.reason or "no_calculation_line"
            out["target"] = bucket.target
            return out
        key = line.key
        reported = self.inputs.reported_lines.get(key)
        if parts["smb"].get("mixed"):  # no total of its own: nothing to compare until the records are moved apart
            out["reported_total_co2e_t"] = reported
            return out
        if reported is not None:
            recomputed = out["results"]["total_co2e_t"]
            out["reported_total_co2e_t"], out["difference_t"] = reported, recomputed - reported
            verdict = calc.compare(key, reported, recomputed, self.tolerance)
            out["difference_pct_of_base"] = verdict["difference_pct"]
            out["status"] = "within" if verdict["status"] == "within_tolerance" else "above"
        given = self.inputs.reported_activity.get(key)
        if given is not None:
            company_pct = out["consolidated_share_pct"]
            kept = [c for c in bucket.contribs if not c.aside and id(c.record) not in self.left_bills]
            if self.shared(bucket) and kept and len(kept) < len(bucket.contribs):
                company_pct = self.run_share(bucket, kept[0].sub, kept)
                if company_pct != out["consolidated_share_pct"]:
                    out["company_share_pct"] = company_pct
            company = fugitive.company_parts(given, {**out, "consolidated_share_pct": company_pct})
            if isinstance(company, str):
                self.needs_input.append({"kind": "company_activity", "key": key,
                                         "message": f"{out['level2']}, {out['label']}: {company}"})
            else:
                out["company"] = company
                if company["counted"]:
                    total = company["results"]["total_co2e_t"]
                    out["results"]["company_total_co2e_t"] = total
                    out["results"]["difference_to_company_t"] = out["results"]["total_co2e_t"] - total
                    out["results"]["company_gas_co2e_t"] = company["results"]["gas_co2e_t"]
        return out

    def _steam_line(self, bucket: _Bucket, share_pct: float) -> dict[str, Any]:
        """One facility's steam: its bills, as the category counted them, and the company's side."""

        line = bucket.line
        setup = bucket.facility or self.setup_facilities.get((line.facility_id if line else None) or "") or {}
        # the heat content the line shows is a counted bill's facility's, where it also holds bills of a site left out
        counted = [c for c in bucket.contribs if id(c.record) not in self.left_bills] or bucket.contribs
        facility = next((c.sub[0] for c in counted), None) or str(setup.get("name") or bucket.anchor or "")
        parts = steam.line_parts(bucket.contribs, facility=facility,
                                 heat_content=self.inputs.steam_heat_content.get(facility), ref=self.ref,
                                 gwp=self.gwp, gwp_set=self.inputs.gwp_set, share_pct=share_pct, iso=_iso)
        out: dict[str, Any] = {
            "key": line.key if line else None, "scope": "s2", "category": "purchased_energy", "counts_toward": "steam",
            "level2": line.level2_label if line else STEAM_LEVEL2, "level2_key": line.level2 if line else "steam",
            "label": bucket.anchor or (line.label if line else facility),
            "facility_id": line.facility_id if line else None, "consolidated_share_pct": share_pct,
            "consolidated_share_source": bucket.share_source, "excluded_from_boundary": bucket.excluded,
            "share_unmapped": bucket.unmapped,
            "method": parts["method"], "step1": parts["step1"], "step2": parts["step2"], "step3": parts["step3"],
            "results": parts["results"], "steam": parts["steam"],
            "company": None, "reported_total_co2e_t": None, "difference_t": None,
            "difference_pct_of_base": None, "status": "not_reported",
            "inputs_incomplete": self.open_sources.get(ROLLUP_SOURCE["steam"], False),
            "flags": sorted({*parts["flags"], *(["no_evidence"] if bucket.no_evidence else [])}),
        }
        if line is None:
            out["reason"] = bucket.reason or "no_calculation_line"
            out["target"] = bucket.target
            return out
        key = line.key
        reported = self.inputs.reported_lines.get(key)
        if reported is not None:
            recomputed = out["results"]["total_co2e_t"]
            out["reported_total_co2e_t"], out["difference_t"] = reported, recomputed - reported
            verdict = calc.compare(key, reported, recomputed, self.tolerance)
            out["difference_pct_of_base"] = verdict["difference_pct"]
            out["status"] = "within" if verdict["status"] == "within_tolerance" else "above"
        given = self.inputs.reported_activity.get(key)
        if given is not None:
            company = steam.company_parts(given, out, steam.company_values(self.line_decisions.get(key)), self.ref)
            if isinstance(company, str):
                self.needs_input.append({"kind": "company_activity", "key": key,
                                         "message": f"{out['level2']}, {out['label']}: {company}"})
            else:
                out["company"] = company
                if company["counted"]:
                    total = company["results"]["total_co2e_t"]
                    out["results"]["company_total_co2e_t"] = total
                    out["results"]["difference_to_company_t"] = out["results"]["total_co2e_t"] - total
                    out["results"]["company_gas_co2e_t"] = company["results"]["gas_co2e_t"]
                    for row in out["step3"]["gases"]:
                        row["company_co2e_t"] = company["results"]["gas_co2e_t"][row["gas"]]
                        row["difference_to_company_t"] = row["co2e_t"] - row["company_co2e_t"]
        return out

    def _heat_context(self, bucket: _Bucket, out: dict[str, Any] | None) -> dict[str, Any] | None:
        """The part of the line the source gives per-MMBtu factors only for (PRO-132), which Step 3 shows on Eq. 2 with the
        line's heat content: ``waiting`` while it is not calculated. ``tag`` is what its boxes are named with on a line of
        several parts, ``pos`` the position its inputs carry (``_line``)."""

        source = self.line_source(bucket)[0]
        runs = (out or {}).get("step1", {}).get("runs") or []
        heat = ef_source.heat_run(source, [(r["fuel"], r["base_unit"]) for r in runs], self.heat_choice(bucket))
        if out is None or heat is None or bucket.no_evidence:
            return None
        own = next(r for r in runs if (r["fuel"], r["base_unit"]) == heat)
        done = [(r["fuel"], r["base_unit"]) for r in runs if r["calculated"]]
        at = done.index(heat) if heat in done else len(done)
        mine = [c for c in bucket.contribs if c.sub == heat]
        total = own["total"]
        return {"fuel": heat[0], "unit": heat[1], "waiting": heat not in done, "pos": f"#{at + 1}" if at else "",
                "tag": run_tag(heat[0], heat[1]) if (len(done) > 1 if heat in done else len(runs) > 1) else "",
                "activity": fuel_units.convert_exact(float(total["quantity"]), str(total["unit"]), heat[1]),
                "why": ef_source.no_unit_factor_why(source, heat[0], heat[1]), "gwp": self.gwp,
                "biogenic": str(emission_factor_source(source).stationary_fuel_by_key(fuel_key(heat[0])).get("category")
                                or "").startswith("Biomass"),
                "issue": (out.get("ef_source") or {}).get("issue"),
                "offer": stationary.hhv_offer(mine, heat[1], {"fuel": heat[0], "ef_source": {"effective": source}}),
                "hhv": (None if "hhv" in stationary.site_decided(self.heat_records(bucket))
                        else self.line_hhv(bucket, heat, source))}  # the bills', when none is entered

    def _context(self, family: str, bucket: _Bucket, primary: _Sub | None,
                 out: dict[str, Any] | None = None) -> dict[str, Any]:
        context: dict[str, Any] = {}
        picked: dict[str, Any] = {}
        if bucket.line is not None and bucket.line.key in self.beside_left_out:
            context["beside_left_out"] = True  # a total typed for the line is not applied (``calc_trace/decisions``)
        rows_of = self.row_info.get(id(out)) if out is not None else None
        if rows_of and out is not None:  # PRO-97: a shared line's records, each with its run and share
            context["row_info"] = rows_of
        if out is not None and self.left_bills:
            context["left_rows"] = {row for row, c in self._row_ids(out, bucket) if id(c.record) in self.left_bills}
        if family in ef_source.FAMILY_TABLE and family != "stationary":
            shown = self._source_shown(bucket)
            pick = self._source_pick(bucket, shown)
            if pick is not None:
                effective, _, why = self.line_source(bucket)
                picked = {"source_pick": pick,
                          "ef_source": {"effective": effective, **({"message": why} if why else {})}}
        if family == "steam":  # the reference (the factors), the company's own values, and the line to rework
            records = self.line_decisions.get(bucket.line.key) if bucket.line is not None else None
            if out is not None and id(out) in self.steam_runs:
                context["steam_runs"] = self.steam_runs[id(out)]
            return {"ref": self.ref, "company": steam.company_values(records), "line": out, **picked, **context}
        if family == "fugitive":  # the reference (a blend's components), the company's terms, and the line to rework
            records = self.line_decisions.get(bucket.line.key) if bucket.line is not None else None
            return {"ref": self.ref, "company_terms": fugitive.company_terms_of(records), "line": out, **context}
        if family == "electricity":
            if len({r for r, _ in (rows_of or {}).values()}) > 1:  # several regions: none stands for the line
                return context | picked
            name = primary.sub[0] if primary is not None else (bucket.anchor or bucket.level2)
            setup = bucket.facility or self.setup_facilities.get((bucket.line.facility_id if bucket.line else None) or "") or {}
            records = self.line_decisions.get(bucket.line.key) if bucket.line is not None else None
            addresses = [setup.get("address"), *(c.record.best("service_address") for c in bucket.contribs)]
            context = context | electricity.context(
                self.ref, region=self.ledger.regions.get(name) or self._region_of(bucket, name),
                chosen=self.inputs.grid_regions.get(name), setup_region=setup.get("gridRegion"),
                addresses=addresses, records=records) | {"ref": self.ref} | picked
        run = primary.sub if primary is not None else (bucket.contribs[0].sub if bucket.contribs else None)
        heat = self._heat_context(bucket, out) if family == "stationary" else None
        if heat is not None and primary is None:  # nothing calculated: the part that waits for its heat content
            run = (heat["fuel"], heat["unit"])
        if family == "stationary" and run is not None:  # the equations a line can be worked on (C1)
            records = self.line_decisions.get(bucket.line.key) if bucket.line is not None else None
            context["fuel"], context["decided"] = run[0], stationary.site_decided(records)
            if bucket.unmapped or bucket.excluded:  # PRO-114: no share of its own here to change on the line
                context["share_fixed"] = "unmapped" if bucket.unmapped else "excluded"
            context["company_method"] = method_source.company_method_of_line(
                bucket.line.key if bucket.line is not None else None, self.inputs.company_methods)  # BE-11i: the line's default equation follows it
            # BE-11e: the line's emission factor source: the scope's, the one it is calculated on, and why it cannot be
            shown = (out or {}).get("ef_source") or {}
            effective, _, why = self.line_source(bucket)
            default = ef_source.line_source(self.inputs.ef_choice, family, None)[0]
            context["ef_source"] = {"default": default, "effective": effective,
                                    "accepted": self.inputs.ef_choice["s1"]["accepted_source_ids"],
                                    "unit": run[1], "flag": shown.get("flag"),
                                    "hhv": self.line_hhv(bucket, run, effective),
                                    **({"message": why} if why else {}),
                                    **({"issue": shown["issue"]} if shown.get("issue") else {})}
            context["gwp_set"] = {"default": self.default_gwp_set, "effective": self.inputs.gwp_set}
            if heat is not None:
                context["heat_run"] = heat
            context["other_parts"] = tuple(sub for sub in dict.fromkeys(c.sub for c in bucket.contribs) if sub != run)
            if primary is None and shown.get("issue", {}).get("missing") in ("unit", "hhv") and bucket.contribs:
                # C6: a line blocked for want of a heat content: the bills' accepted ones are offered as the way out
                context["hhv_offer"] = stationary.hhv_offer([c for c in bucket.contribs if c.sub == run], run[1],
                                                            context)
            if primary is not None and not shown.get("issue"):  # BE-15f: the heat contents Eq. 2 can use for the line
                unit = normalise_unit(primary.to_unit)
                if context["ef_source"]["hhv"] is not None and ef_source.hhv_available(
                        self.heat_records(bucket), run[1]) is None:
                    unit = run[1]  # C6: a source with no per-unit factor, on the bills' heat content: Eq. 2 per the run's unit
                context["hhv_offer"] = stationary.hhv_offer([c for c in bucket.contribs if c.sub == primary.sub],
                                                            unit, context)
        if family == "mobile":
            context.update(picked)
            if out is not None:
                context["fuel_driven"] = self._fuel_driven(out, bucket)
                context["other_fuel"] = self._other_fuel(bucket)
        group = bucket.groups.get(primary.sub) if family == "mobile" and primary is not None else None
        if group is not None and group.on_road:  # what a decided fuel economy is decided for (its stale basis)
            context["vehicle_group"] = (f"Vehicle group: {group.vehicle_type}, {group.factor_fuel_type}, "
                                        f"model year {group.model_year}")
        return context

    def _trace(self, family: str, out: dict[str, Any], bucket: _Bucket, primary: _Sub | None) -> dict[str, Any] | None:
        """The step-level working of the line (``calc_trace``). Read-only: it restates ``out``, never changes it."""

        return build_trace(family, out, self._context(family, bucket, primary, out))

    def _empty_sub(self, bucket: _Bucket) -> tuple[str, ...]:
        """The run a line with no evidence stands on: its fuel in the unit the company gave (or the
        fuel's usual one), or its facility."""

        if bucket.family == "electricity":
            return (bucket.anchor or bucket.level2,)
        fuel = bucket.level2
        given = self.inputs.reported_activity.get(bucket.line.key if bucket.line else "", {})
        unit = fuel_units.canonical_unit(str(given.get("unit", ""))) or fuel_units.find_unit(str(given.get("unit", "")))
        if unit is not None:
            return (fuel, BASE_UNIT.get(fuel_units.dimension_of(unit), "MMBtu"))
        if bucket.family == "mobile":
            try:
                epa = self.ref.mobile_co2(fuel)["unit"]
                return (fuel, {"gallon": "gal", "scf": "scf", "short ton": "short_ton"}.get(epa, "gal"))
            except EmissionFactorNotFoundError:
                return (fuel, "gal")
        return (fuel, "MMBtu")

    @staticmethod
    def _run_total(mine: list[Contribution], base: str) -> tuple[float, str]:
        """One calculator run's Step 1 total and its unit: the one unit its records share, else the base unit."""

        units = {c.unit for c in mine}
        total_unit = next(iter(units)) if len(units) == 1 else base
        amounts = [c.counted if c.unit == total_unit else fuel_units.convert_exact(c.counted, c.unit, total_unit)
                   for c in mine]
        return netted(sum(amounts), sum(map(abs, amounts))), total_unit

    def _step1(self, bucket: _Bucket, primary: _Sub | None, order: list[tuple[str, ...]] | None = None,
               calculated: set[tuple[str, ...]] | None = None,
               together: set[tuple[str, ...]] | None = None) -> dict[str, Any]:
        # ``together``: runs that add up to one Step 1 total (electricity at several facilities, PRO-97)
        mine = [c for c in bucket.contribs
                if not c.aside and primary is not None and (c.sub == primary.sub or (together is not None and c.sub in together))]
        base = "MWh" if bucket.family == "electricity" else (
            primary.sub[1] if primary and len(primary.sub) > 1 else "MMBtu")  # a steam sub is (facility,)
        total, total_unit = self._run_total(mine, base)
        # G2: a total per calculation, so Step 1 adds up to the emissions on a line of mixed units or fuels; each
        # row says which run it is in and what it counts as in that run's unit (``counted_in_base`` stays the first
        # run's, null for the others)
        runs: list[dict[str, Any]] = []
        run_unit: dict[tuple[str, ...], str] = {}
        for index, sub in enumerate(order or ([primary.sub] if primary is not None else []), start=1):
            members = [c for c in bucket.contribs if c.sub == sub and not c.aside]
            if bucket.family in ("electricity", "steam") or len(sub) < 2:
                break
            try:
                run_total, unit = self._run_total(members, sub[1])
            except fuel_units.UnitError:
                continue
            run_unit[sub] = unit
            runs.append({"run": index, "fuel": sub[0], "base_unit": sub[1],
                         "total": {"quantity": run_total, "unit": unit},
                         "calculated": calculated is None or sub in calculated})
        rows = []
        for c in sorted(bucket.contribs, key=lambda c: (_iso(c.start) or "9999", c.record.file_name or "")):
            field_ = c.record.fields["activity_quantity"]
            try:
                if not c.in_total:  # G1: it could not be calculated, so it is in no total
                    raise fuel_units.UnitError("not in a total")
                in_total = c.counted if c.unit == total_unit else fuel_units.convert_exact(c.counted, c.unit,
                                                                                           total_unit)
            except fuel_units.UnitError:  # another run of the line, in a unit of another kind
                in_total = None
            rows.append({
                "period_start": _iso(c.start), "period_end": _iso(c.end or c.start),
                "document_id": c.record.document_id, "evidence_code": None, "file_name": c.record.file_name,
                "candidate_id": field_.candidate_id, "review": field_.status, "quantity": c.quantity,
                "unit": c.unit, "share_in_period": c.share, "counted_quantity": c.counted,
                "counted_in_base": in_total,
                "run": next((r["run"] for r in runs if (r["fuel"], r["base_unit"]) == c.sub), None),
                "counted_in_run": self._in_run_unit(c, run_unit.get(c.sub)),
                # The record is exactly what the user accepted. Its sign is its Step 1 operator; a bill with no date
                # still counts and says so (the red dot); a bill across the period is counted in full and carries its
                # dates for the Evidence flag.
                "operator": "−" if c.counted < 0 else "+", "date_missing": c.date_missing,
                "crosses_period": c.crosses_period, "outside_period": c.outside_period, "period_boundary": c.period_boundary})
            as_read = field_.printed
            if as_read is not None and as_read.unit == c.unit and printed_values.same(as_read.value, c.quantity) \
                    and c.counted == c.quantity:  # PRO-161: shown beside the figures, read by no calculation
                rows[-1]["printed"] = {"quantity": float(as_read.amount), "unit": as_read.printed_unit}
        return {"rows": rows, "total": {"quantity": total, "unit": total_unit}, "runs": runs}

    @staticmethod
    def _in_run_unit(c: Contribution, unit: str | None) -> float | None:
        if unit is None:
            return None
        return c.counted if c.unit == unit else fuel_units.convert_exact(c.counted, c.unit, unit)

    @staticmethod
    def _step2(total: dict[str, Any], primary: _Sub | None) -> dict[str, Any]:
        from_unit = str(total["unit"])
        to_unit = primary.to_unit if primary else from_unit
        source: str | None = None if from_unit == to_unit else UNIT_SOURCE
        try:
            factor = 1.0 if from_unit == to_unit else fuel_units.convert_exact(1, from_unit, to_unit)
        except fuel_units.UnitError:  # Eq. 2: the fuel to energy by the line's heat content (MMBtu per ``from_unit``)
            factor = primary.activity / float(total["quantity"]) if primary and float(total["quantity"]) else 1.0
            source = LINE_HEAT
        return {"from_unit": from_unit, "to_unit": to_unit, "factor": factor,
                "source": source,
                "result": {"quantity": primary.activity if primary else 0.0, "unit": to_unit}}

    def _distance(self, bucket: _Bucket, primary: _Sub | None, subs: list[_Sub]
                  ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """On-road mobile: the distance the vehicle group states (an input, not a conversion), and
        the fuel economy it implies against the fuel on the line, as a reasonableness check only."""

        group = bucket.groups.get(primary.sub) if primary else None
        if bucket.family != "mobile" or primary is None or group is None or not group.on_road:
            return None, None
        miles = _group_miles(primary)
        if miles is None:
            return None, None
        distance = {"quantity": miles, "unit": "mi", "source": DISTANCE_SOURCE}
        holds_all_fuel = (len(subs) == 1 and primary.to_unit == "gal" and primary.activity > 0
                          and not bucket.no_evidence
                          and math.isclose(self.fuel_totals.get(primary.sub, 0.0), primary.activity, rel_tol=1e-9)
                          and len(self.ledger.mobile_groups.get((primary.sub[0], primary.sub[1]), [])) == 1)
        implied = ({"value": miles / primary.activity, "unit": "mi/gal", "role": "reasonableness_check"}
                   if holds_all_fuel else None)
        return distance, implied

    @staticmethod
    def _route(family: str, primary: _Sub | None, bucket: _Bucket) -> str:
        if family == "electricity":
            return "Electricity (MWh) × eGRID factor (lb per MWh) ÷ 2,204.62, location-based"
        if family == "stationary":
            if primary is not None and primary.to_unit == "MMBtu":
                return "Energy content × per-MMBtu factor (Eq. 1)"
            return "Fuel quantity × per-unit factor (Eq. 1)"
        text = "Fuel × CO₂ factor (Eq. 1)"
        group = bucket.groups.get(primary.sub) if primary else None
        if group is None:
            made = primary.result.equations.get("CH4") if primary else None  # PRO-97: from the records
            if made == "Eq 4":
                return text + "; distance × CH₄ and N₂O factors (Eq. 4, on-road)"
            if made == "Eq 5":
                return text + "; fuel × CH₄ and N₂O factors (Eq. 5, non-road)"
            return text
        if group.on_road:
            return text + "; distance × CH₄ and N₂O factors (Eq. 4, on-road)"
        return text + "; fuel × CH₄ and N₂O factors (Eq. 5, non-road)"

    def _results(self, lines: list[calc.LineResult], share_pct: float) -> dict[str, Any]:
        mass = {gas: sum(r.mass_t.get(gas, 0.0) for r in lines) for gas in calc.GASES}
        gas_co2e = {g: mass[g] * self.gwp[g]["value"] for g in calc.GASES}
        total = sum(gas_co2e.values())
        return {"mass_t": mass, "gas_co2e_t": gas_co2e, "sum_co2e_t": total, "total_co2e_t": total * share_pct / 100,
                "biogenic_co2_t": sum(r.biogenic_co2_t for r in lines)}

    # --- the company's side -----------------------------------------------------------------------
    def _heat_to_energy(self, bucket: _Bucket, sub: _Sub, unit: str) -> float | None:
        """The line's heat content as MMBtu per ``unit``, where the line itself is calculated in energy with one (a source
        with per-MMBtu factors only) and ``unit`` measures the fuel; None where a unit conversion is all it takes."""

        if bucket.family != "stationary" or sub.to_unit != "MMBtu" or \
                fuel_units.dimension_of(unit) == fuel_units.ENERGY or \
                fuel_units.dimension_of(sub.sub[1]) == fuel_units.ENERGY:
            return None
        hhv = self.line_hhv(bucket, sub.sub, self.line_source(bucket)[0])
        return None if hhv is None else fuel_units.convert_exact(1, unit, sub.sub[1]) * hhv

    def _company_and_reported(self, out: dict[str, Any], bucket: _Bucket, subs: list[_Sub], share_pct: float) -> None:
        key = out["key"]
        reported = self.inputs.reported_lines.get(key)
        if reported is not None:
            recomputed = out["results"]["total_co2e_t"]
            out["reported_total_co2e_t"] = reported
            out["difference_t"] = recomputed - reported
            # The line's own reported value is the base, judged as the comparisons judge (R8).
            verdict = calc.compare(key, reported, recomputed, self.tolerance)
            out["difference_pct_of_base"] = verdict["difference_pct"]
            out["status"] = "within" if verdict["status"] == "within_tolerance" else "above"
        given = self.inputs.reported_activity.get(key)
        if given is None:
            return

        def ask(message: str) -> None:
            self.needs_input.append({"kind": "company_activity", "key": key,
                                     "message": f"{out['level2']}, {out['label']}: {message}"})

        # Left-out bills never lower the company's side: it is run at the share of the bills the list keeps.
        offset, company_pct = 0, share_pct
        if self.shared(bucket) and any(id(c.record) in self.left_bills for c in bucket.contribs):
            kept = [c for c in bucket.contribs if not c.aside and id(c.record) not in self.left_bills]
            ran = [i for i, s in enumerate(subs) if any(c.sub == s.sub for c in kept)]
            if ran:
                offset = sum(len(s.rows) for s in subs[:ran[0]])
                subs = [subs[i] for i in ran]
                if len(subs) == 1:
                    company_pct = self.run_share(bucket, subs[0].sub, [c for c in kept if c.sub == subs[0].sub])
        if len(subs) != 1 and self.shared(bucket) and bucket.family == "electricity":
            ask("the company's activity cannot be run on this line: it covers more than one facility's grid.")
            return
        if len(subs) != 1:
            ask("the company's activity cannot be run on this line: it mixes units or fuels, or it cannot be "
                "calculated. Move the other records to their own line first.")
            return
        sub = subs[0]
        entered = str(given["unit"]).strip()
        unit = fuel_units.canonical_unit(entered) or fuel_units.find_unit(entered)
        try:
            if unit is None:
                raise fuel_units.UnitError(entered)
            quantity = float(given["quantity"])
            heat = self._heat_to_energy(bucket, sub, unit)  # MMBtu per unit, on a line whose source has only Eq. 2
            factor = 1.0 if unit == sub.to_unit else heat if heat is not None else \
                fuel_units.convert_exact(1, unit, sub.to_unit)
            converted = quantity if unit == sub.to_unit else quantity * heat if heat is not None else \
                fuel_units.convert_exact(quantity, unit, sub.to_unit)
        except fuel_units.UnitError:
            ask(f"'{entered}' cannot be converted to {sub.to_unit}. Enter the company's activity in a unit of "
                f"the same kind as {sub.to_unit}.")
            return
        rows = []
        company_ef = electricity.company_factors(self.ref, self.line_decisions.get(key)) if bucket.family == "electricity" \
            else None  # the company's own region: its factors, not ours
        for row in sub.rows:
            row = dict(row)
            if company_ef is not None:
                row["ef"] = company_ef[row["gas"]]
            if row.pop("driven"):
                mass = converted * row["ef"]["value"] * row["unit_conversion"]
                row.update(activity={"value": converted, "unit": sub.to_unit}, mass_t=mass,
                           co2e_t=0.0 if row["biogenic"] else mass * row["gwp"]["value"])
            rows.append(row)
        company_mass = {gas: sum(r["mass_t"] for r in rows if r["gas"] == gas) for gas in calc.GASES}
        biogenic = 0.0
        if BIOGENIC_FLAG in sub.result.flags:  # as the category: the CO2 is kept apart
            biogenic, company_mass["CO2"] = company_mass["CO2"], 0.0
        gas_co2e = {g: company_mass[g] * self.gwp[g]["value"] for g in calc.GASES}
        total = sum(gas_co2e.values())
        if company_pct != share_pct:
            out["company_share_pct"] = company_pct
        share_pct = company_pct
        for mine, theirs in zip(out["step3"]["gases"][offset:offset + len(rows)], rows, strict=True):
            mine["company_co2e_t"] = theirs["co2e_t"]
            mine["difference_to_company_t"] = mine["co2e_t"] - theirs["co2e_t"]
        out["results"]["company_total_co2e_t"] = total * share_pct / 100
        out["results"]["difference_to_company_t"] = out["results"]["total_co2e_t"] - total * share_pct / 100
        out["results"]["company_gas_co2e_t"] = gas_co2e
        out["company"] = {
            "activity": {"quantity": quantity, "unit": entered},
            "step2": {"from_unit": entered, "to_unit": sub.to_unit, "factor": factor,
                      "source": None if unit == sub.to_unit else LINE_HEAT if heat is not None else UNIT_SOURCE, "distance": None,
                      "implied_fuel_economy": None,
                      "result": {"quantity": converted, "unit": sub.to_unit}},
            "step3": {"gases": rows},
            "results": {"mass_t": company_mass, "gas_co2e_t": gas_co2e, "sum_co2e_t": total,
                        "total_co2e_t": total * share_pct / 100, "biogenic_co2_t": biogenic}}
        if bucket.family == "mobile" and bucket.groups.get(sub.sub) is not None:
            out["flags"] = sorted({*out["flags"], "company_ch4_n2o_use_vehicle_group"})


# --- lines the company has figures for but that have no evidence ---------------------------------------
def _planned_key(key: str, plan: line_plan.LinePlan, facilities: list[dict[str, Any]],
                 ref: EmissionFactorReference) -> cl.CalculationLine | None:
    """A line of the plan with this key, for a Level 2 with no record yet; None when the plan has none or the
    calculator does not know its fuel or gas."""

    parts = key.split(":")
    if len(parts) != 4 or not cl.split_by_documents(parts[1], parts[2]):
        return None
    _, category, level2, _ = parts
    if category == "purchased_energy":
        label: str | None = ELECTRICITY_LEVEL2
    elif category == "fugitive":
        gas = find_refrigerant(level2.replace("-", " "))
        label = gas.name if gas is not None and not gas.montreal and cl.slug(gas.name) == level2 else None
    else:
        fuels = ref.stationary_fuel_types() if category == "stationary" else \
            [r["fuel_type"] for r in ref.data["mobile_co2"]] if category == "mobile" else []
        label = next((n for n in fuels if cl.slug(n) == level2), None)
    if label is None:
        return None
    lines = (cl.planned_line(category, level2, label, p, facilities) for p in plan.lines_for(category, level2))
    return next((line for line in lines if line.key == key), None)


def _resolve_key(key: str, known: dict[str, cl.CalculationLine], facilities: list[dict[str, Any]],
                 anchors: list[tuple[str, dict[str, Any]]], ref: EmissionFactorReference, plan: line_plan.LinePlan
                 ) -> tuple[cl.CalculationLine, str, dict[str, Any] | None] | None:
    """A line key as a (line, family, facility) when it is a known line, a line of the plan, or names a Setup facility
    or vehicle group with a fuel the calculator knows; None when it matches nothing."""

    line = known.get(key) or _planned_key(key, plan, facilities, ref)
    parts = key.split(":")
    if line is None:
        if len(parts) != 4 or cl.CATEGORY_SCOPE.get(parts[1]) != parts[0]:
            return None
        _, category, level2, anchor = parts
        facility = next((f for f in facilities if cl.slug(cl.facility_anchor_id(f)) == anchor), None)
        group = next(((a, g) for a, g in anchors if cl.slug(a) == anchor), None)
        if category == "purchased_energy" and level2 != "steam":
            if level2 != "electricity" or facility is None:
                return None
            line = cl.facility_line(category, "electricity", ELECTRICITY_LEVEL2, facility)
        elif category == "purchased_energy":  # the company's steam figures at a facility, no bill yet
            if facility is None:
                return None
            line = cl.facility_line(category, "steam", STEAM_LEVEL2, facility)
        elif category == "fugitive":  # a refrigerant the company gave figures for at a facility, with no record yet
            gas = find_refrigerant(level2.replace("-", " ")) if facility is not None else None
            if gas is None or gas.montreal or facility is None or cl.slug(gas.name) != level2:  # the exact refrigerant
                return None
            line = cl.facility_line(category, level2, gas.name, facility)
        elif category in ("stationary", "mobile", "biogenic"):
            stationary = [n for n in ref.stationary_fuel_types() if cl.slug(n) == level2]
            mobile = [r["fuel_type"] for r in ref.data["mobile_co2"] if cl.slug(r["fuel_type"]) == level2]
            if facility is not None and stationary and category != "mobile":
                line = cl.facility_line(category, level2, stationary[0], facility)
            elif group is not None and mobile and category != "stationary" and str(
                    group[1].get("fuel", "")).strip().lower() == mobile[0].lower():
                line = cl.vehicle_group_line(category, level2, mobile[0], group[0], group[1])
            else:
                return None
        else:
            return None
        if line.key != key:
            return None
    family = line.family
    if family is None:
        return None
    facility = next((f for f in facilities if cl.facility_anchor_id(f) == line.facility_id), None)
    return line, family, facility


@dataclass
class Filing:
    """Where each record is filed: its placement, the known lines, and the slot of every record."""

    placements: dict[int, cl.RecordPlacement]
    known: dict[str, cl.CalculationLine]
    slot_of: dict[int, cl.Slot]
    # Documents moved onto a line of another type whose re-read has not finished (or failed): their records, still
    # of the old type, count on no line until the new read arrives.
    awaiting_reread: frozenset[str] = frozenset()
    plan: line_plan.LinePlan = field(default_factory=line_plan.LinePlan)  # read once per recalculation (PRO-97)

    def in_summary_block(self, record: ReviewedRecord) -> bool:
        """True when the record's document sits in Block 1 (reference only), by placement and not by type."""

        slot = self.slot_of.get(id(record))
        return slot is not None and cl.in_summary_block([slot])

    def on_a_line(self, record: ReviewedRecord) -> bool:
        """True when the record's document is placed on a calculation line (not unassigned, not a block)."""

        if record.document_id in self.awaiting_reread:
            return False
        slot = self.slot_of.get(id(record))
        return slot is not None and slot.target in self.known


def _mark_left_out(line: dict[str, Any], bucket: _Bucket, left: set[int]) -> None:
    """``outside_boundary`` on each Step 1 row of a bill at a site left out (rows are in the order ``_step1`` takes)."""

    ordered = sorted(bucket.contribs, key=lambda c: (_iso(c.start) or "9999", c.record.file_name or ""))
    rows = line["step1"]["rows"]
    if len(rows) == len(ordered):
        for row, c in zip(rows, ordered, strict=True):
            if id(c.record) in left:
                row["outside_boundary"] = True


def line_for(known: dict[str, cl.CalculationLine], slot_of: dict[int, cl.Slot], c: Contribution
             ) -> cl.CalculationLine | None:
    """The calculation line a contribution is counted on, or None (no line, or moved out of its family)."""

    slot = slot_of.get(id(c.record), cl.Slot(cl.SUPPORTING_UNASSIGNED))
    line = known.get(slot.target)
    # steam only on a steam line, and no electricity on one (an energy line holds one calculation)
    if line is not None and line.category in FAMILY_CATEGORIES[c.family] and (
            c.family not in ("steam", "electricity") or (line.level2 == "steam") == (c.family == "steam")):
        return line
    return None


def file_records(ref: EmissionFactorReference, records: list[ReviewedRecord], inputs: RecalculationInputs,
                 settings: dict[str, Any], decisions: dict[str, dict[str, Any]], facilities: list[dict[str, Any]],
                 company: str | None = None, plan: line_plan.LinePlan | None = None) -> Filing:
    """The line each record is filed on (default placement, then the reviewer's moves). ``plan``: the settings' own,
    where the caller has read it."""

    plan = line_plan.read_plan(settings) if plan is None else plan
    placements = {
        id(r): cl.place_record(r, ref=ref, facilities=facilities, decisions=decisions,
                               vehicle_groups=inputs.vehicle_groups, fuel_choices=inputs.fuel_choices,
                               company=company, plan=plan)
        for r in records}
    system = cl.default_lines(placements.values(), facilities, inputs.vehicle_groups, plan)
    known = {line.key: line for line in cl.merge_lines(system, cl.user_lines(settings), cl.stored_level2_names(settings))}
    by_document: dict[str, list[ReviewedRecord]] = {}
    for record in records:
        by_document.setdefault(record.document_id, []).append(record)
    filed = cl.file_documents(
        ((doc, recs[0].canonical_type_id, [placements[id(r)] for r in recs]) for doc, recs in by_document.items()),
        decisions, set(known), category_lock.locked_set(settings))
    slot_of: dict[int, cl.Slot] = {}
    for doc, slots in filed.items():
        for slot in slots:
            for index in slot.records:
                slot_of[id(by_document[doc][index])] = slot
    awaiting = frozenset(doc for doc, recs in by_document.items()
                         if cl.reread_pending(decisions.get(doc), recs[0].canonical_type_id) is not None)
    return Filing(placements, known, slot_of, awaiting, plan)


def _no_facility_item(line: cl.CalculationLine, family: str, records: list[str], approach: str) -> dict[str, Any]:
    named = ", ".join(records[:5]) + (f" and {len(records) - 5} more" if len(records) > 5 else "")
    one = len(records) == 1
    return {"kind": "consolidated_share", "category": ROLLUP_SOURCE[family],
            "key": f"consolidated_share_no_facility:{line.key}",
            "message": f"{line.level2_label}, {line.label}: {named} "
                       f"{'names' if one else 'name'} no facility in the facility list. Under {approach} "
                       f"{'it counts' if one else 'they count'} in full. Check the facility."}


def _unmapped_item(own_id: str, name: str, family: str, resolved: basis.Share) -> dict[str, Any]:
    return {"kind": "consolidated_share_unmapped", "category": ROLLUP_SOURCE[family],
            "key": f"consolidated_share_unmapped:{own_id}:{family}", "facility_id": own_id, "facility": name,
            "candidates": resolved.source["candidates"], "reason": resolved.source["unresolved"],
            "message": _unmapped_message(name, resolved.source)}


def _unmapped_message(name: str, source: dict[str, Any]) -> str:
    """Why a facility's share is unknown, in plain words."""

    return (f"{name}: no share is entered for this facility under {source['approach']} on Methodology review, so it is "
            "not counted until a reviewer enters its share.")


def build(ref: EmissionFactorReference, ledger: Ledger, records: list[ReviewedRecord],
          inputs: RecalculationInputs, settings: dict[str, Any], decisions: dict[str, dict[str, Any]],
          tolerance: float, open_sources: dict[str, bool], facilities: list[dict[str, Any]],
          company: str | None, filing: Filing, with_traces: bool = False,
          line_decisions: dict[str, dict[str, dict[str, Any]]] | None = None,
          proposal: Proposal | None = None) -> Built:
    """The calculation lines of one recalculation, from what its categories counted (``ledger``).
    ``records`` are all the records the lines are made from (a line exists because a document files
    there, counted or not); ``filing`` is ``file_records`` of them, made once by the caller.
    ``line_decisions`` are the reviewer's current decisions on the lines (``{line key: {stream: record}}``,
    ``calc_line_review``): a line with any is traced with them read in, and carries ``decisions``."""

    placements, known, slot_of = filing.placements, filing.known, filing.slot_of
    builder = _Builder(ref, ledger, inputs, tolerance, open_sources, with_traces, line_decisions, proposal)
    builder.setup_facilities = {cl.facility_anchor_id(f): f for f in facilities}
    facility_names = {cl.facility_anchor_id(f): str(f.get("name")) for f in facilities}
    anchors = cl.vehicle_group_anchors(inputs.vehicle_groups)
    biogenic_fuels = calc.biogenic_fuel_names(ref)
    groups_using: dict[str, int] = {}
    for _, group in anchors:
        name = str(group.get("fuel", "")).strip().lower()
        groups_using[name] = groups_using.get(name, 0) + 1

    def anchor_label(line: cl.CalculationLine) -> str | None:
        if line.anchor_kind == "facility":
            return facility_names.get(line.facility_id or line.anchor_id, line.label)
        if line.anchor_kind == "vehicle_group":
            return next((cl.vehicle_group_label(g) for a, g in anchors if a == line.anchor_id), line.label)
        return line.label

    def reason_for(c: Contribution, slot: cl.Slot, line: cl.CalculationLine | None) -> str:
        if "unknown_line" in slot.flags:
            return "unknown_line"
        by_system = cl.PLACED_BY_CATEGORY in slot.flags  # BE-15h: in General because no line fits: say why, not "moved"
        if line is not None or slot.target in cl.FIXED_TARGETS and slot.target != cl.SUPPORTING_UNASSIGNED and not by_system:
            return "moved_to_another_place"
        place = placements[id(c.record)]
        if c.family == "mobile" and place.anchor_kind == "vehicle_group" and place.level2_label:
            count = groups_using.get(place.level2_label.lower(), 0)
            return "fuel_shared_by_vehicle_groups" if count > 1 else "no_vehicle_group"
        if place.anchor_kind == "facility" and place.anchor_id is None and place.facility is None:
            found = place_on_facility(facilities, decisions, c.record.document_id, c.record, company)
            if found.row_names is not None:  # the whole document was placed on another facility than its row names
                return "row_names_other_facility"
            if found.ambiguous:
                return "identifier_on_two_facilities"
            return "no_facility_match"
        return "no_calculation_line"

    buckets: dict[Any, _Bucket] = {}
    filed: list[tuple[Contribution, _Bucket]] = []
    for c in ledger.contributions:
        slot = slot_of.get(id(c.record), cl.Slot(cl.SUPPORTING_UNASSIGNED))
        line = known.get(slot.target)
        if line_for(known, slot_of, c) is not None and line is not None:
            bucket = buckets.setdefault(line.key, _Bucket(c.family, line, line.level2_label, anchor_label(line)))
        else:  # no line, or moved out of its family: reported on its own, never dropped
            name = c.sub[0]
            reason = reason_for(c, slot, line)
            level2 = {"electricity": ELECTRICITY_LEVEL2, "steam": STEAM_LEVEL2}.get(c.family)
            bucket = buckets.setdefault(("unplaced", c.family, name, reason), _Bucket(
                c.family, None, level2 or name, name if level2 else None, slot.target, reason))
        bucket.contribs.append(c)
        filed.append((c, bucket))
    # Each vehicle group carries its own CH4 and N2O, with or without a fuel record placed on it.
    for (fuel, base), indexed in ledger.mobile_groups.items():
        category = "biogenic" if fuel.lower() in biogenic_fuels else "mobile"
        for settings_index, vg in indexed:
            made = cl.vehicle_group_line(category, cl.slug(fuel), fuel, anchors[settings_index][0],
                                         inputs.vehicle_groups[settings_index])
            line = known.get(made.key, made)
            bucket = buckets.setdefault(line.key, _Bucket("mobile", line, line.level2_label, anchor_label(line)))
            bucket.groups[(fuel, base)] = vg

    # The company's figures for a line with no evidence: a line of zero, so the gap shows.
    wanted = sorted(set(inputs.reported_lines) | set(inputs.reported_activity))
    plan = filing.plan
    unknown: list[dict[str, str]] = []
    for key in wanted:
        if key in buckets:
            continue
        found = _resolve_key(key, known, facilities, anchors, ref, plan)
        if found is None:
            unknown.extend({"setting": name, "key": key} for name, mapping in
                           (("reported_lines", inputs.reported_lines), ("reported_activity", inputs.reported_activity))
                           if key in mapping)
            continue
        line, family, facility = found
        buckets[key] = _Bucket(family, line, ELECTRICITY_LEVEL2 if family == "electricity" else line.level2_label,
                               anchor_label(line), no_evidence=True, facility=facility)

    built = Built()
    def share_of_facility(anchor_id: str) -> basis.Share:
        if builder.setup_facilities.get(anchor_id, {}).get(EXCLUDED_SITE):
            return basis.left_out()
        return basis.resolve(inputs.consolidation_basis, facility_names.get(anchor_id), anchor_id)

    unmapped_seen: set[tuple[str, str]] = set()
    # a group that used all of a fuel is built after the fuel's other lines: its CH4 and N2O follow their decisions
    for bucket in sorted(buckets.values(), key=lambda b: builder._whole_group(b) is not None):
        pending_unmapped: tuple[tuple[str, str], dict[str, Any]] | None = None
        nameless = 0  # PRO-97: bills on a shared line with no known facility and, under Equity Share, no share
        unshared = False  # PRO-97: a shared line with a bill that has no share
        # the bills of sites left out, but one a reviewer put on the line of a facility in the list
        line = bucket.line
        if line is None or line.anchor_kind != "facility" or (
                builder.setup_facilities.get(line.facility_id or line.anchor_id) or {}).get(EXCLUDED_SITE):
            builder.left_bills.update(
                id(c.record) for c in bucket.contribs
                if (getattr(placements.get(id(c.record)), "facility", None) or {}).get(EXCLUDED_SITE))
        if builder.shared(bucket):  # each bill keeps its own facility's share; the line's comes from its runs
            # (a left-out site's steam with no heat content is set aside as its credit is, and is a bill all the same)
            summed = {id(c.record) in builder.left_bills for c in bucket.contribs
                      if not c.aside or c.family == "steam" and c.counted > 0}
            if line is not None and len(summed) == 2:
                builder.beside_left_out.add(line.key)
            found_shares = [(c, line_shares.bill_share(inputs.consolidation_basis, placements.get(id(c.record))))
                            for c in bucket.contribs]
            for c, resolved in found_shares:
                builder.bill_shares[id(c.record)] = resolved.pct
            bucket.share_source = line_shares.line_source(inputs.consolidation_basis)
            bucket.excluded = bool(found_shares) and all(r.excluded for _, r in found_shares)
            left = [r for c, r in found_shares
                    if (getattr(placements.get(id(c.record)), "facility", None) or {}).get(EXCLUDED_SITE)]
            # the source says why the line is below 100% when only the sites left out make it so
            if left and (len(left) == len(found_shares) or not inputs.consolidation_basis):
                bucket.share_source = left[0].source
            # a line has no share when no bill it counts has one: a bill of a site left out gives it none
            counted = [r for c, r in found_shares if id(c.record) not in builder.left_bills]
            bucket.unmapped = bool(counted) and all(r.unmapped for r in counted)
            control = (inputs.consolidation_basis or {}).get("approach") in basis.CONTROL
            loose = [c.record.label for c, _ in found_shares
                     if control and getattr(placements.get(id(c.record)), "facility", None) is None]
            if loose and bucket.line is not None:  # PRO-97: they count in full; say which they are
                built.share_items.append(_no_facility_item(bucket.line, bucket.family, loose,
                                                           str(bucket.share_source.get("approach"))))
            unshared = any(r.unmapped for _, r in found_shares)
            for c, resolved in found_shares:
                if not resolved.unmapped:
                    continue
                facility = placements[id(c.record)].facility
                if facility is None:
                    nameless += 1
                    continue
                own_id = cl.facility_anchor_id(facility)
                if (own_id, bucket.family) not in unmapped_seen:
                    unmapped_seen.add((own_id, bucket.family))
                    built.share_items.append(_unmapped_item(own_id, str(facility.get("name")), bucket.family, resolved))
        if bucket.line is not None and bucket.line.anchor_kind == "facility":
            own_id = bucket.line.facility_id or bucket.line.anchor_id  # a planned line may have lost its facility
            # BE-11b / PRO-20: the accepted approach decides it (control 100, equity the facility's entered share)
            resolved = share_of_facility(own_id)
            bucket.share, bucket.share_source, bucket.excluded = resolved.pct, resolved.source, resolved.excluded
            bucket.unmapped = resolved.unmapped
            if resolved.unmapped and (own_id, bucket.family) not in unmapped_seen:
                name = facility_names.get(own_id) or bucket.line.label
                pending_unmapped = ((own_id, bucket.family), _unmapped_item(own_id, name, bucket.family, resolved))
        try:
            item = builder.assemble(bucket, bucket.share)
        except Exception as exc:  # noqa: BLE001 - one line that cannot be built must never empty the response
            log.warning("calculation line could not be built: %s", type(exc).__name__)
            builder.needs_input.append({
                "kind": "calculation_line", "key": bucket.line.key if bucket.line else f"{bucket.family}:{bucket.level2}",
                "category": ROLLUP_SOURCE[bucket.family],  # its category reads incomplete, never calculated
                "message": f"{', '.join(x for x in (bucket.level2, bucket.anchor) if x)}: this line could not be built. "
                           "Try again, and report it if it persists."})
            continue
        _mark_left_out(item, bucket, builder.left_bills)
        if any(id(c.record) in builder.left_bills for c in bucket.contribs):
            built.with_left.add(id(item))
        if bucket.groups or bucket.no_evidence or any(
                c.in_total and id(c.record) not in builder.left_bills and (c.family != "steam" or c.terms)
                for c in bucket.contribs):
            built.counting.add(id(item))
        kept = [c for c in bucket.contribs if id(c.record) not in builder.left_bills]
        # a line with no figure has no share either, with or without those bills: it is still said
        if len(kept) < len(bucket.contribs) and (not kept or item.get("results") is not None and all(
                builder.bill_shares.get(id(c.record), 100.0) == 100.0 for c in kept)):
            built.below_for_left_out.add(id(item))
        if pending_unmapped is not None:  # only a line that was built says "counts 0 here"
            unmapped_seen.add(pending_unmapped[0])
            built.share_items.append(pending_unmapped[1])
        if builder.shared(bucket):
            if item.get("results") is None:
                built.unfigured.add(id(item))
            if unshared:
                item["flags"] = sorted({*item["flags"], "consolidated_share_unmapped"})
                item["inputs_incomplete"] = True
            if nameless:
                item["flags"] = sorted({*item["flags"], "consolidated_share_unmapped"})
                item["inputs_incomplete"] = True
                built.share_items.append({
                    "kind": "consolidated_share_unmapped", "category": ROLLUP_SOURCE[bucket.family],
                    "key": f"consolidated_share_unmapped:{item['key']}", "facility_id": None, "facility": None,
                    "candidates": [], "reason": basis.NO_FACILITY_SHARE,
                    "message": f"{item['level2']}, {item['label']}: {nameless} "
                               f"{'record names' if nameless == 1 else 'records name'} no facility in the facility "
                               f"list, so under {bucket.share_source.get('approach')} "
                               f"{'it has' if nameless == 1 else 'they have'} no share and "
                               f"{'is' if nameless == 1 else 'are'} not counted."})
            if item.get("key") in builder.unsplit:
                builder.needs_input.append({
                    "kind": "consolidated_share", "key": f"consolidated_share:{item['key']}",
                    "category": ROLLUP_SOURCE[bucket.family],
                    "message": f"{item['level2']}, {item['label']}: the facilities' shares could not be applied to "
                               "this line, because its records add up to 0. Check the line."})
        if bucket.unmapped:  # no share, so no share-adjusted figure: ``share_totals.null_unmapped`` takes them out
            item["flags"] = sorted({*item["flags"], "consolidated_share_unmapped"})
            item["inputs_incomplete"] = True
        if bucket.excluded:  # outside the consolidation boundary: kept and marked, counted nowhere
            item["flags"] = sorted({*item["flags"], "outside_consolidation_boundary"})
        if bucket.no_evidence and "calculation_failed" in item["flags"]:
            builder.needs_input.append({
                "kind": "company_activity", "key": item["key"],
                "message": f"{item['level2']}, {item['label']}: there is no evidence for this line and it could not "
                           "be calculated from the company's figures alone. Check its fuel, unit and grid region."})
        (built.lines if bucket.line is not None else built.unplaced).append(item)
    order = {name: i for i, (name, _, _) in enumerate(cl.CATEGORIES)}
    built.lines.sort(key=lambda ln: (order.get(ln["category"], 99), ln["level2"].lower(), str(ln["label"]).lower(),
                                     ln["key"]))
    built.unplaced.sort(key=lambda ln: (ln["counts_toward"], ln["level2"].lower(), str(ln["label"]), ln["reason"]))
    # A record a reviewer moved onto another facility's line (or off every line) takes the destination's share, not
    # its own facility's. When the two shares differ (or its own has none yet) a reviewer confirms it: a different
    # share is never applied silently.
    noted: set[int] = set()
    for c, bucket in filed:
        place = placements.get(id(c.record))
        own = place.anchor_id if place is not None and place.anchor_kind == "facility" else None
        if own is None or id(c.record) in noted:
            continue
        if bucket.line is not None and cl.spans_facilities(bucket.line):
            continue  # PRO-97: it keeps its own facility's share there
        goes_to = bucket.line.facility_id if bucket.line is not None else None
        if goes_to == own:
            continue
        own_share = share_of_facility(own)
        if own_share.unmapped or own_share.pct != bucket.share:
            noted.add(id(c.record))
            where = bucket.line.label if bucket.line is not None else "no calculation line of its own kind"
            was = "no share yet" if own_share.unmapped else f"{own_share.pct:g}%"
            built.share_items.append({
                "kind": "moved_across_share", "category": ROLLUP_SOURCE[c.family],
                "key": f"moved_across_share:{c.record.document_id}:{c.record.label}",
                "document_id": c.record.document_id, "record": c.record.label, "facility": facility_names.get(own),
                "from_share_pct": None if own_share.unmapped else own_share.pct, "to_share_pct": bucket.share,
                "message": f"{c.record.label}: this record belongs to {facility_names.get(own) or own} ({was}), but it "
                           f"was moved to {where} ({bucket.share:g}%), so it counts at {bucket.share:g}%. "
                           "Confirm it."})
    built.inputs = {
        "consolidated_shares": {},  # deprecated: the share typed in Setup is no longer read (kept so the shape holds)
        "consolidation_approach": (inputs.consolidation_basis or {}).get("approach"),
        "unknown_line_keys": sorted(unknown, key=lambda e: (e["setting"], e["key"])),
        "unknown_facility_ids": [],
    }
    built.needs_input = builder.needs_input
    built.decided = builder.decided
    built.parts = builder.parts
    built.sources = builder.sources
    built.run_shares = builder.run_shares
    built.per_record = builder.per_record
    return built
