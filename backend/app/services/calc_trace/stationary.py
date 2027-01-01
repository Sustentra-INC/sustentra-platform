"""Stationary combustion trace: fuel (or energy) x per-unit factor, per gas (2025 GHG Emission Factors Hub, Table 1), and the equation
picker (C1): Eq. 1, Eq. 2 or Eq. 3 for each gas.

* Eq. 1: fuel x EF1 (per unit of fuel, or per MMBtu when the fuel is measured in energy). What every line is
  calculated with until the company's method (``company_method``) or a reviewer decides otherwise.
* Eq. 2: fuel x HHV x EF2 (kg or g per MMBtu). Its HHV is, in order: the one a reviewer accepts or edits for the line;
  the heat content printed on the bills, once accepted on each (BE-15f), when the company used the bills' or the
  reviewer chooses them; else the typical one of the line's emission factor source (``stationary_hhv``).
* Eq. 3: fuel x carbon content x 44/12. CO2 only, and only for a fuel measured in mass; needs the fuel's carbon
  content (% by mass), accepted or edited the same way. CH4 and N2O have no Eq. 3: they stay on Eq. 1 or Eq. 2.

``build`` lists the three options of each gas with their availability, and the inputs a route needs (the site
HHV, the carbon content, the Hub's per-energy factors, the constants). The default working is the calculator's own:
the option an unavailable route would need is never worked until its input is decided. ``worked`` is the working
of a gas on the equation a reviewer chose (``decisions._rework`` calls it), checked against the calculator's own
Eq. 2 / Eq. 3 (``emissions_calculator.stationary_combustion``) to 1e-9 before it is used.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from typing import Any, cast

from backend.app.domain import fuel_units
from backend.app.reference.emission_factor_loader import (
    DEFAULT_SOURCE_ID, NO_SOURCE, EPA_UNIT_TO_CANONICAL, EmissionFactorNotFoundError, default_emission_factor_reference,
    emission_factor_source, fuel_key,
)
from backend.app.services import ef_source as sources
from backend.app.services import line_gwp
from backend.app.services import emissions_calculator as calc
from backend.app.services.calc_trace import company_method as company
from backend.app.services.calc_trace import ops
from backend.app.services.calc_trace import stationary_heat as heat_content
from backend.app.services.calc_trace import stationary_hhv as hhv_source
from backend.app.services.calc_trace import stationary_unit as unit_source
from backend.app.services.calc_trace._common import HUB, option_id
from backend.app.services.calc_trace._line import GAS_LABEL, _groups, normalise_unit, reference_source
from backend.app.services.calc_trace.model import (
    Blocking, Choice, ChoiceOption, Column, LineTrace, Operand, Operation, Side, SourceRef, Term, TraceInput,
)

EQ1, EQ2, EQ3 = "eq_1", "eq_2", "eq_3"  # option_id("Eq. 1"): the ids the default working has always had
EQUATION = {EQ1: ("Eq. 1", "Fuel × EF₁"), EQ2: ("Eq. 2", "Fuel × HHV × EF₂"),
            EQ3: ("Eq. 3", "Fuel × carbon content × 44/12")}
SITE_INPUTS = ("hhv", "cc")  # what a reviewer enters for a line to open Eq. 2 and Eq. 3
CC_UNIT = "% by mass"
HHV_BAND = (0.5, 2.0)  # a site HHV is taken within this factor of the Hub's typical one (a Btu / MMBtu slip is not)
CC_BAND = (0.5, 1.5)  # a carbon content, against the one the Hub's CO2 factor implies (0.75 for 75% is not)
SCALE = {"CO2": (1000.0, "kg/t"), "CH4": (1_000_000.0, "g/t"), "N2O": (1_000_000.0, "g/t")}
ENERGY_UNIT = {"CO2": "kg/MMBtu", "CH4": "g/MMBtu", "N2O": "g/MMBtu"}
CO2_PER_C = calc.CO2_PER_C
MIXED = "This line mixes fuels or units: move the other records to their own line first."


@dataclass
class Shape:
    """What a stationary line's trace needs to offer the equations: its fuel, the unit Step 2 leaves it in, and
    the Hub's row."""

    fuel: str
    to_unit: str
    physical: bool  # a quantity of fuel (gal, short_ton, scf), not energy
    mass: bool
    row: dict[str, Any] | None
    single_run: bool
    decided: frozenset[str]
    offer: hhv_source.Offer | None = None  # the heat contents Eq. 2 can use besides one a reviewer enters
    no_eq1: str | None = None  # why the source has no per-unit factor for this fuel and unit (PRO-132)


def site_decided(records: Mapping[str, Mapping[str, Any]] | None) -> list[str]:
    """The site inputs (``hhv``, ``cc``) a line's stored decisions have accepted or edited on the recomputed side.
    Only that they were decided: the value is checked when the decision is read into the line (``decisions``)."""

    out: list[str] = []
    for input_id in SITE_INPUTS:
        record = (records or {}).get(f"input|{input_id}|recomputed")
        decision = record.get("decision") if isinstance(record, Mapping) else None
        if isinstance(decision, Mapping) and decision.get("status") in ("accepted", "edited"):
            out.append(input_id)
    return out


def _row_of(fuel: str, context: dict[str, Any]) -> dict[str, Any]:
    """The line's fuel row in the emission factor source the line is calculated on (BE-11e): the default's by the EPA
    name as always, another source's by the fuel key."""

    source = str((context.get("ef_source") or {}).get("effective", DEFAULT_SOURCE_ID))
    if source == DEFAULT_SOURCE_ID:
        return default_emission_factor_reference().stationary_fuel(fuel)
    return emission_factor_source(source).stationary_fuel_by_key(fuel_key(fuel))


def _reference_cite(row: dict[str, Any], context: dict[str, Any]) -> str:
    source = str((context.get("ef_source") or {}).get("effective", DEFAULT_SOURCE_ID))
    ref = default_emission_factor_reference() if source == DEFAULT_SOURCE_ID else emission_factor_source(source)
    return ref.cite(row)


def _shape(line: dict[str, Any], context: dict[str, Any]) -> Shape | None:
    fuel = context.get("fuel")
    if not isinstance(fuel, str) or not line["step3"]["gases"]:
        return None
    to_unit = normalise_unit(str(line["step2"]["to_unit"]))
    if (context.get("ef_source") or {}).get("hhv") is not None and to_unit == "MMBtu":
        # Eq. 2 on a decided heat content (a source with no per-unit factor): the fuel is still measured in Step 1's unit
        # (or in the unit the heat content is per: a bill in ccf takes it per scf)
        to_unit = context["heat_run"]["unit"] if heat_content.is_whole_line(context) else normalise_unit(
            str(line["step2"]["from_unit"]))
    try:
        dimension = fuel_units.dimension_of(to_unit)
        row: dict[str, Any] | None = _row_of(fuel, context)
    except (fuel_units.UnitError, EmissionFactorNotFoundError):
        dimension, row = None, None
    return Shape(fuel, to_unit, dimension in (fuel_units.MASS, fuel_units.LIQUID_VOLUME, fuel_units.GAS_VOLUME),
                 dimension == fuel_units.MASS, row, len(_groups(line["step3"]["gases"])) == 1,
                 frozenset(context.get("decided") or ()), context.get("hhv_offer"),
                 context["heat_run"]["why"] if heat_content.is_whole_line(context) else None)


def _options(gas: str, shape: Shape | None) -> list[ChoiceOption]:
    out: list[ChoiceOption] = []
    for option, (label, formula) in EQUATION.items():
        available, why, needs = _available(option, gas, shape)
        out.append(ChoiceOption(option, label, available=available, equation=formula,
                                why_unavailable=None if available else why, required_inputs=needs, citation=HUB))
    return out


def _available(option: str, gas: str, shape: Shape | None) -> tuple[bool, str | None, list[str]]:
    if option == EQ1:
        return shape is None or shape.no_eq1 is None, shape.no_eq1 if shape is not None else None, []
    needs = ["hhv"] if option == EQ2 else ["cc"] if gas == "CO2" else []
    if shape is None:
        return False, "This line has no working to calculate from.", needs
    if not shape.single_run:
        return False, MIXED, needs
    per_energy = (shape.row or {}).get("per_energy")
    if option == EQ2:
        if not shape.physical:
            return False, "The fuel is already measured in energy: Eq. 1 uses it directly.", needs
        if not per_energy:
            return False, "EPA publishes no per-energy factor for this fuel.", needs
        if "hhv" not in shape.decided and not (shape.offer is not None and shape.offer.usable):
            return False, "Needs an accepted site heat content (HHV) for this line.", needs
        return True, None, needs
    if gas != "CO2":
        return False, "Eq. 3 gives CO₂ only: CH₄ and N₂O use Eq. 2, or Eq. 1 without a heat content.", needs
    if not shape.mass:
        return False, "Eq. 3 takes the carbon content as % by mass: the fuel must be measured in mass.", needs
    if "cc" not in shape.decided:
        return False, "Needs an accepted carbon content (% by mass) for this fuel.", needs
    return True, None, needs


def source_choice(context: dict[str, Any], to_unit: str | None) -> Choice | None:
    """The line's emission factor source (BE-11e), modelled on steam's ``ef_option``: one option per loaded source,
    each with whether it has a factor for every gas of the line's fuel in the line's unit (``code``
    ``no_factor_in_source`` and why when it has not). ``chosen`` is the scope's source, by default; a reviewer's pick
    is read into the line before its figures are built (``recalculation_lines``) and marked here by
    ``decisions``."""

    info = context.get("ef_source")
    fuel = context.get("fuel")
    if not info or not isinstance(fuel, str):
        return None
    unit = str(to_unit or info.get("unit") or "MMBtu")
    options = []
    # an accepted source that is no line's own (Green-e), or whose values are not loaded, is listed: it shows as the line's
    others = [s for s in info.get("accepted", ()) if s not in sources.LINE_SOURCE_IDS]
    for source_id in (*sources.LINE_SOURCE_IDS, *others):
        if not sources.source_supplies(source_id, "stationary") and source_id not in info.get("accepted", ()):
            continue  # a source of grid electricity only (eGRID2023) is no option for a fuel line
        why: str | None
        code: str | None
        if sources.is_available(source_id):
            found = sources.availability(source_id, fuel, unit, hhv=info.get("hhv"))
            why, code = found.why, None if found.available else sources.reason_of(found.missing)
        else:
            found = sources.Availability(False)
            why, code = sources.not_available(source_id), sources.NOT_LOADED_FLAG
        if not sources.pickable(source_id, "stationary", info.get("accepted", sources.LINE_SOURCE_IDS)):
            found = sources.Availability(False)
            why, code = sources.not_accepted_why(source_id), sources.NOT_ACCEPTED_FLAG
        name = sources.PANEL_NAME.get(source_id, sources.label_of(source_id))
        why = why.replace(sources.label_of(source_id), name) if why else why
        options.append(ChoiceOption(
            source_id, name, available=found.available,
            why_unavailable=None if found.available else why, code=code,
            citation=SourceRef("reference", dataset=sources.label_of(source_id),
                               edition=sources.SHORT_EDITION.get(source_id), citation=sources.edition_of(source_id))))
    # ``Choice.company`` (the database the company's workbook names) is left empty: the company column is BE-11c.
    # "": nothing to follow, the reviewer picks. The only accepted source is shown though its values are not loaded.
    accepted = info.get("accepted", ())
    only = accepted[0] if len(accepted) == 1 and not sources.is_available(accepted[0]) else ""
    return Choice(sources.CHOICE_ID, "Emission factor source", options, chosen=str(info["default"]) or only)


def gwp_set_choice(context: dict[str, Any]) -> Choice | None:
    """The line's GWP set: the one accepted on Methodology review, by default. As ``source_choice``, a reviewer's pick is
    read into the line before its figures are built and marked here by ``decisions``."""

    info = context.get("gwp_set")
    if info is None:
        return None
    default = info.get("default")
    options = []
    for gwp_set in line_gwp.OPTIONS:
        why = line_gwp.why_not(gwp_set, default)
        options.append(ChoiceOption(gwp_set, line_gwp.label_of(gwp_set), available=why is None, why_unavailable=why))
    return Choice(line_gwp.CHOICE_ID, "GWP set", options, chosen=str(default or ""))


def hhv_choice(offer: hhv_source.Offer, theirs: company.CompanyMethod | None, blocked: bool = False) -> Choice:
    """Where Eq. 2's heat content comes from when the reviewer entered none: the bills' accepted ones, or the emission
    factor source's typical one. Offered only on a line with a bill heat content on it. ``chosen`` is the default; the
    line's own default (the company's) is worked in by ``decisions``."""

    why_bill = offer.why_no_bill()
    available = offer.bill_usable
    if blocked:  # C6: a line with no heat content to work on takes the bills' only when every one of them has one
        available = offer.complete
        if not available and why_bill is None:
            why_bill = ("Every bill on this line needs an accepted heat content to calculate it from the bills: "
                        f"{len(offer.gaps)} of {offer.records} do not have a usable one. " + " ".join(offer.refused)).strip()
    options = [
        ChoiceOption(hhv_source.BILL, "Heat content on the bills", available=available,
                     why_unavailable=why_bill, citation=HUB),
        ChoiceOption(hhv_source.DEFAULT, "Typical heat content of the emission factor source",
                     available=offer.default is not None,
                     why_unavailable=None if offer.default is not None else
                     "The emission factor source gives no typical heat content for this fuel.", citation=HUB)]
    basis = theirs.basis() if theirs is not None else None
    return Choice(hhv_source.CHOICE_ID, "Heat content source", options, chosen=hhv_source.DEFAULT,
                  company=basis)


def _choices(line: dict[str, Any], shape: Shape | None, context: dict[str, Any] | None = None) -> list[Choice]:
    method = line["method"]
    route = method["route"]
    out = [Choice("method", "Calculation method", [ChoiceOption("epa_hub_per_unit_factor", route, citation=HUB)],
                  chosen="epa_hub_per_unit_factor")]
    for gas, equation in method["equations"].items():
        chosen = option_id(equation)
        options = _options(gas, shape)
        if chosen not in {o.id for o in options}:  # an equation this module does not know: only what was used
            options = [ChoiceOption(chosen, equation, equation=equation, citation=HUB)]
        theirs = (context or {}).get("company_method")
        out.append(Choice(f"equation:{gas}", f"{gas} equation", options, chosen=chosen,
                          company=theirs.equation(gas) if theirs is not None and theirs.known else None))
    if shape is not None and shape.offer is not None and shape.offer.has_bills and shape.single_run and shape.physical \
            and (shape.row or {}).get("per_energy"):
        out.append(hhv_choice(shape.offer, (context or {}).get("company_method")))
    picker = source_choice(context or {}, shape.to_unit if shape is not None else None)
    if picker is not None:
        out.append(picker)
    gwp_set = gwp_set_choice(context or {})
    if gwp_set is not None:
        out.append(gwp_set)
    conversion = unit_source.choice(line, context or {}, (context or {}).get("company_method"))
    if conversion is not None:  # BE-11g: Step 2's unit conversion (last, so every other choice keeps its place)
        out.append(conversion)
    return out


def _inputs(line: dict[str, Any], shape: Shape | None, context: dict[str, Any] | None = None) -> dict[str, TraceInput]:
    if shape is None or not shape.single_run or not shape.physical:
        return {}
    out: dict[str, TraceInput] = {}
    row = shape.row or {}
    per_energy = row.get("per_energy")
    if per_energy:
        out["hhv"] = TraceInput(
            "hhv", "Site heat content (HHV)", "reviewer_entered", symbol="HHV", required_for=[EQ2],
            recomputed=Side(None, f"MMBtu/{shape.to_unit}", "awaiting_review"),
            source_hint="fuel supplier's certificate of analysis")
        keys = {"CO2": "co2_kg_per_mmbtu", "CH4": "ch4_g_per_mmbtu", "N2O": "n2o_g_per_mmbtu"}
        cite = _reference_cite(row, context or {})
        for gas in line["method"]["equations"]:
            if gas in keys and keys[gas] in per_energy:
                out[f"ef2.{gas}"] = TraceInput(
                    f"ef2.{gas}", f"{GAS_LABEL[gas]} emission factor per MMBtu", "reference", symbol=f"EF₂ {gas}",
                    required_for=[EQ2],
                    recomputed=Side(float(per_energy[keys[gas]]), ENERGY_UNIT[gas], "reference", reference_source(cite)))
    if shape.mass and "CO2" in line["method"]["equations"]:
        out["cc"] = TraceInput("cc", "Carbon content", "reviewer_entered", symbol="CC", required_for=[EQ3],
                               recomputed=Side(None, CC_UNIT, "awaiting_review"),
                               source_hint="fuel supplier's certificate of analysis")
        out["fuel_to_kg"] = TraceInput(
            "fuel_to_kg", "Fuel mass to kg", "constant", required_for=[EQ3],
            recomputed=Side(fuel_units.convert_exact(1, shape.to_unit, "kg"), f"kg/{shape.to_unit}", "reference",
                            reference_source("fuel_units conversion table")))
        out["co2_per_c"] = TraceInput(
            "co2_per_c", "CO₂ per carbon", "constant", symbol="44/12", required_for=[EQ3],
            recomputed=Side(CO2_PER_C, None, "reference",
                            SourceRef("reference", dataset="Molar masses", citation="CO2 / C = 44/12")))
    return out


def _heat_shape(context: dict[str, Any]) -> Shape:
    heat = context["heat_run"]
    return Shape(str(heat["fuel"]), str(heat["unit"]), True,
                 fuel_units.dimension_of(str(heat["unit"])) == fuel_units.MASS,
                 _row_of(str(heat["fuel"]), context), not heat["tag"], frozenset(context.get("decided") or ()), None,
                 str(heat["why"]))


def _heat_choices(heat: dict[str, Any], shape: Shape) -> list[Choice]:
    """The equation of each gas of a part that needs a heat content: Eq. 2, the only one the source has factors for."""

    out = []
    for gas in GAS_LABEL:
        options = _options(gas, shape)
        for option in options:
            if option.id == EQ2:
                option.available, option.why_unavailable = True, None
        out.append(Choice(f"equation:{gas}{heat['tag']}", f"{gas} equation", options, chosen=EQ2))
    return out


def _heat_inputs(heat: dict[str, Any], shape: Shape, context: dict[str, Any]) -> dict[str, TraceInput]:
    """The line's ``hhv`` input for that part and, while it waits for one, the factors and GWPs it will be worked with
    (once calculated the line has them)."""

    unit = shape.to_unit
    if not heat["waiting"]:
        return {"hhv": TraceInput("hhv", "Site heat content (HHV)", "reviewer_entered", symbol="HHV", required_for=[EQ2],
                                  recomputed=Side(None, f"MMBtu/{unit}", "awaiting_review"),
                                  source_hint="fuel supplier's certificate of analysis")}
    out = {"hhv": _waiting_heat_content(heat["issue"], unit)}
    keys = {"CO2": "co2_kg_per_mmbtu", "CH4": "ch4_g_per_mmbtu", "N2O": "n2o_g_per_mmbtu"}
    row = shape.row or {}
    cited = emission_factor_source(str(context["ef_source"]["effective"]))
    for gas in GAS_LABEL:
        ef_id, gwp_id = f"ef.{gas}{heat['pos']}", f"gwp.{gas}{heat['pos']}"
        out[ef_id] = TraceInput(ef_id, f"{GAS_LABEL[gas]} emission factor", "reference", symbol=f"EF {gas}",
                                recomputed=Side(float(row["per_energy"][keys[gas]]), ENERGY_UNIT[gas], "reference",
                                                reference_source(cited.cite(row) if gas == "CO2" else cited.cite_ch4_n2o(row))))
        gwp = heat["gwp"][gas]
        value = float(gwp["value"])
        out[gwp_id] = TraceInput(gwp_id, f"{GAS_LABEL[gas]} global warming potential", "reference", symbol=f"GWP {gas}",
                                 recomputed=Side(None if value != value else value, "t CO2e/t", "reference",
                                                 reference_source(gwp.get("source"))))
    return out


def _waiting_heat_content(issue: dict[str, Any], unit: str) -> TraceInput:
    """A line blocked for want of an energy basis (or for an implausible heat content) keeps its ``hhv`` input, so the
    reviewer can enter, correct or clear it on the line (the existing decision route). The entered value is not
    shown as the automatic one: the hint says what was entered and what is expected."""

    expected, per = issue.get("expected_range"), sources.plain_unit(unit)
    hint = (f"Expected {expected[0]:g} to {expected[1]:g} MMBtu per {per}." if expected else
            f"Enter it in MMBtu per {per}.")
    if issue.get("reason") == "hhv_implausible" and issue.get("entered") is not None:
        hint = f"The heat content entered ({issue['entered']:g}) is implausible. {hint}"
    return TraceInput(
        "hhv", "Site heat content (HHV)", "reviewer_entered", symbol="HHV", required_for=[EQ2],
        recomputed=Side(None, f"MMBtu/{unit}", "awaiting_review"), source_hint=hint)


def build(line: dict[str, Any], context: dict[str, Any] | None = None) -> LineTrace | None:
    from backend.app.services.calc_trace import _line

    context = context or {}
    shape = _shape(line, context)
    choices = _choices(line, shape, context)
    issue = (context.get("ef_source") or {}).get("issue")
    offer = context.get("hhv_offer")
    if issue and issue.get("missing") in ("unit", "hhv") and offer is not None and offer.has_bills \
            and not any(c.id == hhv_source.CHOICE_ID for c in choices):
        # C6: a line blocked for want of a heat content: the reviewer can put it on the bills' accepted ones
        at = next((i for i, c in enumerate(choices) if c.id == sources.CHOICE_ID), len(choices))
        choices.insert(at, hhv_choice(offer, context.get("company_method"), blocked=True))
    inputs = {**_inputs(line, shape, context), **context.get("inputs", {})}
    if heat_content.has_own_boxes(context):  # PRO-132: a part of the line that needs the fuel's heat content
        own = _heat_shape(context)
        at = next((i for i, c in enumerate(choices) if c.id == sources.CHOICE_ID), len(choices))
        choices[at:at] = _heat_choices(context["heat_run"], own)
        inputs.update(_heat_inputs(context["heat_run"], own, context))
    trace = _line.build("stationary", line, choices=choices, context={**context, "inputs": inputs})
    if trace is not None and trace.state == "blocked":
        trace.inputs.update(inputs)
    if trace is not None and trace.state == "blocked" and issue:  # no factor in the source: say so, never fall back
        # the generic "no accepted activity data" reason is not why this line is blocked; any other stays
        trace.blocking = [b for b in trace.blocking if b.input_id != "activity.total"] + [
            Blocking(sources.CHOICE_ID, str(issue["message"]))]
    flag = (context.get("ef_source") or {}).get("flag")
    if trace is not None and flag:  # the scope's source is no confirmed Methodology decision (not shown as one)
        trace.flags = sorted({*trace.flags, str(flag)})
    return trace


# --- the working of a chosen equation --------------------------------------------------------------------------
class Refused(ValueError):
    """The equation or site value cannot be worked; the message says why, for the reviewer."""


@dataclass
class Worked:
    operation: Operation
    columns: list[Column]
    row: dict[str, Any]  # the legacy Step 3 row's figures: activity, ef (and their units), mass_t


def _site(trace: LineTrace, input_id: str) -> tuple[float, str]:
    item = trace.inputs.get(input_id)
    side = item.recomputed if item is not None else None
    if side is None or isinstance(side.value, bool) or not isinstance(side.value, (int, float)):
        raise Refused(f"the {input_id} is not decided for this line")
    return float(side.value), str(side.unit)


def _input(trace: LineTrace, input_id: str) -> Any:
    item = trace.inputs.get(input_id)
    if item is None or item.recomputed is None or not isinstance(item.recomputed.value, (int, float)):
        raise Refused(f"{input_id} is not on this line")
    return item.recomputed


def route_refusal(trace: LineTrace, gas: str, option: str, site: Mapping[str, float]) -> str | None:
    """None when ``gas`` can be worked on ``option`` with the site values decided, else why not."""

    need = "hhv" if option == EQ2 else "cc" if option == EQ3 else None
    if need is None:
        return "Not applied: Sustentra cannot calculate this option yet."
    if need not in site:
        label = "site heat content (HHV)" if need == "hhv" else "carbon content"
        return f"Not applied: {EQUATION[option][0]} needs the line's {label} to be accepted first."
    if option == EQ3 and gas != "CO2":
        return "Not applied: Eq. 3 gives CO₂ only."
    needed = ["ef2." + gas] if option == EQ2 else ["fuel_to_kg", "co2_per_c"]
    if any(i not in trace.inputs for i in [need, *needed]):
        return f"Not applied: {EQUATION[option][0]} cannot be worked for this line."
    return None


def check_site(input_id: str, number: float, trace: LineTrace, context: dict[str, Any] | None,
               has_reason: bool = False) -> str | None:
    """None when a decided site value may be used for the line's fuel, else why not. It is checked against EPA's own
    figures: an HHV within 0.5x to 2x of the Hub's typical one, a carbon content (at most 100%) within 0.5x to 1.5x of
    what the Hub's CO2 factor implies. A slip of units (Btu for MMBtu, 0.75 for 75%) is the usual mistake and must not
    move a total. A value there is nothing to check against (no Hub figure, or in a unit the Hub's is not) is taken
    only with a reason, the source note; on a source other than the default a heat content is not taken at all, since no
    figure can be worked with it."""

    fuel = (context or {}).get("fuel")
    item = trace.inputs.get(input_id)
    unit = normalise_unit(str(item.recomputed.unit)) if item is not None and item.recomputed else ""
    try:
        row = _row_of(str(fuel), context or {})  # the line's own source's row (BE-11e)
    except EmissionFactorNotFoundError:
        row = {}
    unchecked = ("Not applied: No reference heat content for this fuel to check against; enter it with a source note."
                 if input_id == "hhv" else
                 "Not applied: No reference carbon content for this fuel to check against; enter it with a source "
                 "note.")
    if input_id == "cc":
        if number > 100:
            return "Not applied: a carbon content is at most 100% by mass."
        implied = _implied_cc(row, unit)
        if implied is None:
            return None if has_reason else unchecked
        low, high = CC_BAND[0] * implied, min(100.0, CC_BAND[1] * implied)
        if not low <= number <= high:
            return (f"Not applied: {number:g}% by mass is outside {low:.0f}% to {high:.0f}%, what EPA's factor "
                    f"implies for {fuel}. Enter it as a percent (75 for 75%).")
        return None
    typical = row.get("heat_content_hhv") or {}
    per = str(typical.get("unit", "")).split(" per ", 1)[-1]
    canonical = EPA_UNIT_TO_CANONICAL.get(per) or fuel_units.canonical_unit(per)
    if not (typical.get("value") and unit == f"MMBtu/{canonical}"):
        source = str(((context or {}).get("ef_source") or {}).get("effective") or DEFAULT_SOURCE_ID)
        if source != DEFAULT_SOURCE_ID:  # a source's Eq. 2 takes none it can't check (``ef_source.hhv_problem``)
            return (f"Not applied: no reference heat content for {fuel} per {sources.plain_unit(unit.split('/', 1)[-1])} "
                    f"to check {number:g} against.")
        return None if has_reason else unchecked
    low, high = (f * float(typical["value"]) for f in HHV_BAND)
    if not low <= number <= high:
        return (f"Not applied: an HHV of {number:g} MMBtu per {sources.plain_unit(str(canonical))} is outside {low:g} to "
                f"{high:g}, around the {typical['value']:g} EPA gives for {fuel}. Check the unit (MMBtu, not Btu).")
    return None


def _implied_cc(row: dict[str, Any], unit: str) -> float | None:
    """The % carbon by mass EPA's per-unit CO2 factor implies for a fuel sold by mass, or None."""

    per_unit = row.get("per_unit")
    try:
        if not per_unit or not unit.startswith("%"):
            return None
        canonical = EPA_UNIT_TO_CANONICAL[per_unit["unit"]]
        if fuel_units.dimension_of(canonical) != fuel_units.MASS:
            return None
        kg = fuel_units.convert_exact(1, canonical, "kg")
        return float(per_unit["co2_kg_per_unit"]) / CO2_PER_C / kg * 100
    except (KeyError, fuel_units.UnitError):
        return None


def worked(trace: LineTrace, gas: str, option: str, converted: float, site: Mapping[str, float],
           context: dict[str, Any] | None) -> Worked:
    """``gas`` worked on Eq. 2 or Eq. 3 from the line's converted fuel quantity (Step 2's result, in the unit Step 2
    leaves it in) and the site values decided. The operation is evaluated by the trace's own evaluator and checked
    against the calculator's Eq. 2 / Eq. 3 for the same fuel before it is returned (``Refused`` or the evaluator's
    own error when it does not agree)."""

    why = route_refusal(trace, gas, option, site)
    if why is not None:
        raise Refused(why)
    scale, scale_unit = SCALE[gas]
    reviewer_ef2 = False
    if option == EQ2:
        unit = str(trace.inputs["hhv"].recomputed.unit).split("/", 1)[1]  # type: ignore[union-attr]
        ef = _input(trace, f"ef2.{gas}")
        reviewer_ef2 = ef.status in ("accepted", "edited")  # PRO-114: a factor a reviewer decided for this line
        terms = [Term(None, Operand("activity", converted, unit, step_ref="conversion")),
                 Term("×", Operand("hhv", site["hhv"], f"MMBtu/{unit}", input_id="hhv")),
                 Term("×", Operand("ef", float(ef.value), str(ef.unit), input_id=f"ef2.{gas}")),
                 Term("÷", Operand("conversion", scale, scale_unit))]
        columns = [Column("activity", "Activity", unit), Column("hhv", "Heat content (HHV)", f"MMBtu/{unit}"),
                   Column("ef", "Emission factor", ENERGY_UNIT[gas]), Column("conversion", "To metric tons", scale_unit),
                   Column("mass", "Mass", "t", True, {"sig": 6})]
        energy = converted * site["hhv"]
        row = {"activity": energy, "activity_unit": "MMBtu", "ef": float(ef.value), "ef_unit": ENERGY_UNIT[gas],
               "ef_source": ("Entered by a reviewer for this line" if reviewer_ef2 else
                             ef.source.citation if ef.source else None), "unit_conversion": 1 / scale}
    else:
        unit = _mass_unit(trace)
        to_kg, c = _input(trace, "fuel_to_kg"), _input(trace, "co2_per_c")
        terms = [Term(None, Operand("activity", converted, unit, step_ref="conversion")),
                 Term("×", Operand("fuel_to_kg", float(to_kg.value), f"kg/{unit}", input_id="fuel_to_kg")),
                 Term("×", Operand("cc", site["cc"], "%", input_id="cc")),
                 Term("÷", Operand("percent", 100.0, "%")),
                 Term("×", Operand("co2_per_c", float(c.value), None, input_id="co2_per_c")),
                 Term("÷", Operand("conversion", scale, scale_unit))]
        columns = [Column("activity", "Activity", unit), Column("fuel_to_kg", "To kg", f"kg/{unit}"),
                   Column("cc", "Carbon content", "%"), Column("percent", "Percent", "%"),
                   Column("co2_per_c", "CO₂ per C"), Column("conversion", "To metric tons", scale_unit),
                   Column("mass", "Mass", "t", True, {"sig": 6})]
        row = {"activity": converted * float(to_kg.value), "activity_unit": "kg",
               "ef": site["cc"] / 100 * float(c.value), "ef_unit": "kg CO2/kg",
               "ef_source": "Eq. 3: carbon content × 44/12",
               "unit_conversion": 1 / scale}
    operation = ops.make_operation(terms, "mass", "t")
    if option == EQ2 and reviewer_ef2:  # the calculator knows only the Hub's factor: the decided one is checked by hand
        ops.verify(operation, converted * site["hhv"] * float(ef.value) / scale)
    else:
        ops.verify(operation, _calculator_mass(context, gas, option, converted, unit, site))
    row["per_unit"] = (site["hhv"] if option == EQ2 else float(to_kg.value), unit)  # what the activity was multiplied by
    row["equation"] = EQUATION[option][0]
    row["mass_t"] = float(operation.result.value)  # type: ignore[arg-type]
    return Worked(operation, columns, row)


def _mass_unit(trace: LineTrace) -> str:
    unit = str(_input(trace, "fuel_to_kg").unit)
    return unit.split("/", 1)[1]


def _calculator_mass(context: dict[str, Any] | None, gas: str, option: str, converted: float, unit: str,
                     site: Mapping[str, float]) -> float:
    """The same gas by the calculator's own Eq. 2 / Eq. 3 (``emissions_calculator.stationary_combustion``): a
    biogenic fuel's CO2 is read from where the calculator keeps it."""

    fuel = (context or {}).get("fuel")
    if not isinstance(fuel, str):
        raise Refused("the line's fuel is not known")
    measure = calc.Measure(converted, unit)
    if option == EQ2:
        item = calc.StationaryFuel(fuel, measure, heat_content=calc.Measure(site["hhv"], f"MMBtu per {unit}"))
    else:
        item = calc.StationaryFuel(fuel, measure, carbon_content=calc.Measure(site["cc"], calc.PERCENT_BY_MASS))
    effective = str(((context or {}).get("ef_source") or {}).get("effective", DEFAULT_SOURCE_ID))
    if effective != DEFAULT_SOURCE_ID:  # the cross-check reads the same source the line was worked on
        item.source, item.source_id = emission_factor_source(effective), effective
    result = calc.stationary_combustion([item]).lines[0]
    value = result.biogenic_co2_t if gas == "CO2" and result.biogenic_co2_t else result.mass_t[gas]
    # NaN with no source on the line is the expected "unknown", served as null; anything else not finite is a fault
    if math.isinf(value) or (value != value and effective != NO_SOURCE):
        raise Refused("the calculator returned no number")
    return float(value)


def follow_co2(trace: LineTrace, routes: dict[str, tuple[str, str]], decided: set[str],
               site: Mapping[str, float]) -> None:
    """CO2 on Eq. 3 takes CH4 and N2O to Eq. 2 when an accepted HHV exists (else they stay on Eq. 1), as the
    calculator does, unless the reviewer decided that gas's equation themselves. Shown on the gas as its default."""

    if routes.get("equation:CO2", ("", ""))[1] != EQ3:
        return
    for gas in ("CH4", "N2O"):
        choice_id = f"equation:{gas}"
        choice = next((c for c in trace.choices if c.id == choice_id), None)
        if choice is None or choice_id in decided or choice.chosen != EQ1:
            continue
        if route_refusal(trace, gas, EQ2, site) is not None:
            continue
        for option in choice.options:
            if option.id == EQ2:
                option.label = "Eq. 2 (follows CO₂ Eq. 3)"
        routes[choice_id] = (choice.chosen, EQ2)
        choice.chosen = EQ2


# --- where the line's defaults come from: the company's method and the heat content (BE-11i, BE-15f) ------------------
def company_of(context: dict[str, Any] | None) -> company.CompanyMethod:
    found = (context or {}).get("company_method")
    return found if isinstance(found, company.CompanyMethod) else company.UNKNOWN


def begin(trace: LineTrace, context: dict[str, Any] | None) -> company.CompanyMethod:
    """The company's method read into the line's heat content source: a company that used the bills' heat content has
    the line on it, when every counted bill has an accepted one. With no company method, the bills' heat contents are the
    default when the accepted ones are in band (E4): a bill without one takes the source's typical one for its own
    quantity, and with none accepted the typical one is the line's. Returns the company's method, as it can be worked on
    this line.

    A company on Eq. 2 with a heat content of its own (``theirs.heat``) has the line on that value once a reviewer has
    accepted it (panel spec, stationary row 16: "same as company value"), whatever the bills print; until then its Eq. 2
    is only offered (``awaiting``). One that cannot be used takes its Eq. 2 with it: never its equation on somebody
    else's heat content."""

    theirs = company_of(context)
    offer = (context or {}).get("hhv_offer")
    choice = next((c for c in trace.choices if c.id == hhv_source.CHOICE_ID), None)
    if theirs.heat is not None:
        value = offer.company_in_unit(theirs.heat, str((context or {}).get("fuel"))) if offer is not None else None
        if offer is not None and value is not None and theirs.heat.accepted:
            offer.company, offer.company_value = theirs.heat, value
            if choice is not None:  # neither of its options: a reviewer's own pick, made on the line, still wins
                choice.chosen, choice.chosen_by = None, "company"
            return theirs
        awaiting = None
        if value is not None and theirs.offers:
            awaiting = (value, frozenset(g for g, e in theirs.equations.items() if e == EQ2))
        theirs = replace(theirs, equations={g: e for g, e in theirs.equations.items() if e != EQ2}, awaiting=awaiting)
    if choice is not None and offer is not None and theirs.basis() == hhv_source.BILL and offer.bill_usable:
        choice.chosen, choice.chosen_by = hhv_source.BILL, "company"
    elif choice is not None and offer is not None and theirs.basis() is None and offer.bill_usable \
            and offer.in_auto_band().bills:
        # E4 (R39): with no heat content entered and no company method, the accepted, in-band heat contents on the bills
        # are the default, each for its own bill; the reviewer can still choose the typical one.
        choice.chosen = hhv_source.BILL
    return theirs


def _offer_used(trace: LineTrace, context: dict[str, Any] | None) -> hhv_source.Offer | None:
    """The line's offer as its heat content is worked: the bills' DEFAULT leaves out a bill outside E4's band; a reviewer's
    or the company's choice of the bills' takes every accepted one."""

    offer: hhv_source.Offer | None = (context or {}).get("hhv_offer")
    by_default = any(c.id == hhv_source.CHOICE_ID and c.chosen == hhv_source.BILL and c.chosen_by == "default"
                     for c in trace.choices)
    return offer.in_auto_band() if offer is not None and by_default else offer


def line_hhv(trace: LineTrace, context: dict[str, Any] | None, theirs: company.CompanyMethod) -> tuple[float, str] | None:
    """The heat content Eq. 2 works with when a reviewer entered none for the line: ``(value, basis)``. The bills' when
    the line is on them (the company's or the reviewer's choice) and every counted bill has an accepted one, else the
    emission factor source's typical one; None when there is neither."""

    offer = _offer_used(trace, context)
    if offer is None:
        return None
    choice = next((c for c in trace.choices if c.id == hhv_source.CHOICE_ID), None)
    basis = choice.chosen if choice is not None and choice.chosen is not None else (
        hhv_source.COMPANY if offer.company_value is not None else hhv_source.DEFAULT)
    value = offer.value_of(basis)
    if value is None:
        basis, value = hhv_source.DEFAULT, offer.default
    return (value, basis) if value is not None else None


def company_defaults(trace: LineTrace, theirs: company.CompanyMethod, site: Mapping[str, float], explicit: set[str],
                     routes: dict[str, tuple[str, str]], on_eq2: Collection[str] = ()) -> None:
    """Each gas defaults to the company's equation (Eq. 1 when the method is unknown or the company used no HHV), unless
    a reviewer decided that gas's equation. A gas the line cannot be worked on the company's equation stays on Eq. 1.
    ``on_eq2``: the choices a reviewer put on Eq. 2 with no heat content of their own; until the company's is accepted that
    runs on the source's typical one, so the company's stays on offer."""

    if not theirs.known:
        return
    for choice in trace.choices:
        if not choice.id.startswith("equation:"):
            continue
        gas = choice.id.split(":", 1)[1]
        wanted = theirs.equation(gas)
        undecided = choice.id not in explicit and choice.chosen == EQ1
        if (undecided or choice.id in on_eq2) and theirs.awaiting is not None and gas in theirs.awaiting[1] \
                and theirs.heat is not None and route_refusal(trace, gas, EQ2, {**site, "hhv": theirs.awaiting[0]}) is None:
            choice.company_awaits = theirs.heat.value_id
        if not undecided:
            continue
        if wanted == EQ1 or route_refusal(trace, gas, wanted, site) is not None:
            continue
        routes[choice.id] = (EQ1, wanted)
        choice.chosen, choice.chosen_by = wanted, "company"


def show_hhv(trace: LineTrace, context: dict[str, Any] | None, used: tuple[float, str],
             theirs: company.CompanyMethod) -> None:
    """The heat content Eq. 2 worked with, on the line's HHV input, with its source: the bills and their documents, or
    the emission factor source's typical one."""

    offer = cast(hhv_source.Offer, _offer_used(trace, context))
    item = trace.inputs.get("hhv")
    if item is None or item.recomputed is None:
        return
    value, basis = used
    unit = str(item.recomputed.unit)
    if (context or {}).get("ef_source", {}).get("hhv") is not None:
        unit = offer.unit  # C6: Eq. 2 on a source's heat content is per the run's unit, which Step 1's total may not be in
    source = offer.source_of(basis)
    if basis == hhv_source.BILL:
        item.recomputed = Side(value, unit, "derived", source)
        item.assumption = offer.gap_note()
        return
    item.recomputed = Side(value, unit, "reference", source)
    if basis == hhv_source.COMPANY and offer.company is not None:
        item.assumption = None  # no sentence of its own for it: the value's source says where it was read
        return
    why = ""
    if theirs.basis() == hhv_source.BILL and not offer.bill_usable:
        why = f" The company used the bills' heat content; {offer.why_no_bill()}"
    named = f" {' '.join(offer.refused)}" if offer.refused else ""
    choice = next((c for c in trace.choices if c.id == hhv_source.CHOICE_ID), None)
    unused = offer.why_not_auto() if choice is not None and choice.chosen_by != "reviewer" else None
    item.assumption = f"Default: {value:g} {unit} ({source.citation}) · not confirmed.{why}{named}" + (
        f" {unused}" if unused else "")


def hhv_offer(contribs: list[Any], to_unit: str, context: dict[str, Any]) -> hhv_source.Offer | None:
    """The heat contents Eq. 2 can use for a line's counted records (``Contribution``s of its one run): their accepted
    bill values, and the typical one of the line's emission factor source (None where the source has none). None when
    the fuel has no row in the source or is not measured in a unit that has a heat content."""

    try:
        row = _row_of(str(context.get("fuel")), context)
        if fuel_units.dimension_of(to_unit) not in (fuel_units.MASS, fuel_units.LIQUID_VOLUME, fuel_units.GAS_VOLUME):
            return None
    except (fuel_units.UnitError, EmissionFactorNotFoundError):
        return None
    typical = row.get("heat_content_hhv") or {}
    default: float | None = None
    cite: str | None = None
    try:
        if typical.get("value") and typical.get("unit"):
            default = hhv_source.to_mmbtu_per(float(typical["value"]), str(typical["unit"]), to_unit)
            cite = f"{_reference_cite(row, context)}, typical heat content"
    except (ValueError, TypeError):
        default = None
    if default is not None and not (math.isfinite(default) and default > 0):
        default = None
    return hhv_source.build(contribs, to_unit, default, cite, str(context.get("fuel")))


def bill_basis_chosen(records: Mapping[str, Mapping[str, Any]] | None, theirs: company.CompanyMethod) -> bool:
    """True when the line is on the bills' heat content: a reviewer's accepted or edited ``hhv_source`` choice says
    ``bill``; with none (or a rejected one), the company's method does."""

    record = (records or {}).get(f"choice|{hhv_source.CHOICE_ID}|")
    decision = record.get("decision") if isinstance(record, Mapping) else None
    if isinstance(decision, Mapping) and decision.get("status") in ("accepted", "edited"):
        return decision.get("value") == hhv_source.BILL
    return theirs.basis() == hhv_source.BILL


def matching_hhv(records: Mapping[str, Mapping[str, Any]] | None, source: str, fuel: str, unit: str,
                 contribs: list[Any], theirs: company.CompanyMethod) -> float | None:
    """THE one lookup of a stationary line's heat content (MMBtu per ``unit``) for factor matching (C6). A heat content
    a reviewer entered for the line wins (``ef_source.hhv_available``). Where there is none, a line on the bills' heat
    content (``bill_basis_chosen``) uses the quantity-weighted bill value of its Offer, but only when

    * the line is on a source other than the default, which has no factor in ``unit`` without a heat content (a line
      that has a factor without one is never touched: no number that computes today moves);
    * every counted record of the line has an accepted, in-band heat content (``Offer.complete``); and
    * the source then has a factor for the line (the shared plausibility check of every heat content that drives a
      number).

    Otherwise None: the line stays an open item, as before."""

    found = sources.hhv_available(records, unit)
    if found is not None or "hhv" in site_decided(records) or source == DEFAULT_SOURCE_ID:
        return found
    if sources.availability(source, fuel, unit).available or not bill_basis_chosen(records, theirs):
        return None
    offer = hhv_offer(contribs, unit, {"fuel": fuel, "ef_source": {"effective": source}})
    if offer is None or not offer.complete:
        return None
    value = offer.bill_value()
    return value if sources.availability(source, fuel, unit, hhv=value).available else None
