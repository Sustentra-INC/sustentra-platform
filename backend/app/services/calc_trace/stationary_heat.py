"""Step 3 of a stationary line, or of one part of it, whose emission factor source has per-MMBtu factors only (PRO-132).

Such fuel in gallons, scf or short tons is calculated on Eq. 2: activity data × heat content (HHV) × emission factor.
Claire's sheet, Stationary combustion rows 15 to 17. The part is ``context["heat_run"]`` (``recalculation_lines``).

* ``show_waiting``: no heat content yet. Step 3 has its boxes, with every value the line holds and an empty HHV; the masses
  and CO2e are empty.
* ``show_worked``: calculated. The calculator turns the fuel into MMBtu first and applies the factor to that; the boxes are
  written as Eq. 2 reads, each checked against the mass already calculated.

Only what the panel shows: no figure of the line, its category or its scope is made here.
"""

from __future__ import annotations

import math
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services.calc_trace import ops
from backend.app.services.calc_trace._line import GAS_LABEL, _columns
from backend.app.services.calc_trace.model import Column, LineTrace, Operand, Operation, Side, Term, TraceBlock, TraceStep


def is_whole_line(context: dict[str, Any]) -> bool:
    """The part is the one the line's own equation choices and inputs are about."""

    heat = context.get("heat_run")
    return heat is not None and not heat["waiting"] and not heat["tag"]


def has_own_boxes(context: dict[str, Any]) -> bool:
    return context.get("heat_run") is not None and not is_whole_line(context)


def _emission_columns(unit: str, ef_unit: str) -> list[Column]:
    activity, ef, conversion, mass = _columns()["emissions"]
    activity.unit, ef.unit, mass.display_unit = unit, ef_unit, "mt"
    return [activity, Column("hhv", "Heat content (HHV)", f"MMBtu/{unit}"), ef, conversion, mass]


def _eq2(activity: float, unit: str, hhv: float | None, ef: Operand, conversion: Operand, tag: str) -> list[Term]:
    return [Term(None, Operand("activity", activity, unit, step_ref=f"conversion{tag}")),
            Term("×", Operand("hhv", hhv, f"MMBtu/{unit}", input_id="hhv")), Term("×", ef), Term("×", conversion)]


def show_waiting(trace: LineTrace, context: dict[str, Any]) -> None:
    heat = context.get("heat_run")
    if heat is None or not heat["waiting"]:
        return
    unit, tag, pos = heat["unit"], heat["tag"], heat["pos"]
    emissions, gwps = [], []
    for gas, label in GAS_LABEL.items():
        ef, gwp = trace.inputs[f"ef.{gas}{pos}"].recomputed, trace.inputs[f"gwp.{gas}{pos}"].recomputed
        assert ef is not None and gwp is not None
        mass_unit = str(ef.unit).split("/", 1)[0]
        terms = _eq2(heat["activity"], unit, None, Operand("ef", ef.value, ef.unit, input_id=f"ef.{gas}{pos}"),
                     Operand("conversion", 0.001 if mass_unit == "kg" else 0.000001, f"t/{mass_unit}"), tag)
        emissions.append(TraceBlock(f"emissions.{gas}{tag}", label, _emission_columns(unit, str(ef.unit)),
                                    recomputed=Operation(terms, Operand("mass", None, "t")),
                                    choice_id=f"equation:{gas}{tag}"))
        if gas == "CO2" and heat["biogenic"]:  # reported apart: it has no GWP
            continue
        columns = _columns()["gwp"]
        columns[0].display_unit, columns[-1].display_unit = "mt", "mtCO₂e"
        gwps.append(TraceBlock(f"gwp.{gas}{tag}", label, columns, recomputed=Operation(
            [Term(None, Operand("mass", None, "t", step_ref="emissions")),
             Term("×", Operand("gwp", gwp.value, "t CO2e/t", input_id=f"gwp.{gas}{pos}"))],
            Operand("co2e", None, "t CO2e"))))
    if not trace.steps:
        trace.steps = [TraceStep("emissions", 3, "Step 3 · Emissions per gas", []),
                       TraceStep("gwp", 4, "Step 4 · CO₂e", [])]
    for step in trace.steps:
        step.blocks.extend({"emissions": emissions, "gwp": gwps}.get(step.id, []))


def show_worked(trace: LineTrace, context: dict[str, Any], decided: bool) -> None:
    heat = context.get("heat_run")
    if heat is None or heat["waiting"]:
        return
    unit, tag = heat["unit"], heat["tag"]
    blocks = {b.id: b for s in trace.steps for b in s.blocks}
    emissions = [b for i, b in blocks.items() if i in {f"emissions.{g}{tag}" for g in GAS_LABEL}]
    if tag:
        for block in emissions:
            block.choice_id = f"equation:{block.id.removeprefix('emissions.')}"
    item = trace.inputs["hhv"]
    assert item.recomputed is not None
    # the bills' heat content, none being entered; never on the automatic working, which decisions are compared with
    if decided and item.recomputed.value is None and heat["hhv"] is not None:
        offer = heat["offer"]
        item.recomputed = Side(heat["hhv"], item.recomputed.unit, "derived",
                               offer.source_of("bill") if offer is not None else None)
    # the first calculation's conversion box keeps its plain name on a line of several (``_line``)
    hhv, conversion = item.recomputed.value, blocks[f"conversion{tag}" if heat["pos"] else "conversion"]
    if isinstance(hhv, str) or hhv is None or conversion.recomputed is None:
        return
    first, factor = (t.operand for t in conversion.recomputed.terms)
    from_unit = str(first.unit)
    if factor.unit != f"MMBtu/{from_unit}" or fuel_units.dimension_of(from_unit) == fuel_units.ENERGY:
        return
    ratio = fuel_units.convert_exact(1, from_unit, unit)
    step2 = ops.make_operation([Term(None, first), Term("×", Operand("factor", ratio, f"{unit}/{from_unit}"))],
                               "converted", unit)
    converted, energy = step2.result.value, conversion.recomputed.result.value
    assert isinstance(converted, float) and isinstance(energy, float)
    if not math.isclose(converted * hhv, energy, rel_tol=ops.REL_TOL, abs_tol=1e-12):
        return  # a reviewer changed Step 2's factor itself: the working stays as it was calculated
    made: list[tuple[TraceBlock, Operation]] = []
    for block in emissions:
        if block.recomputed is None or len(block.recomputed.terms) != 3:
            continue  # worked on an equation a reviewer chose: it is written that way already
        _, ef, scale = (t.operand for t in block.recomputed.terms)
        op = ops.make_operation(_eq2(converted, unit, hhv, ef, scale, tag), "mass", "t")
        old = block.recomputed.result
        assert isinstance(old.value, float)
        ops.verify(op, old.value)
        op.result = old  # the calculated mass, with its difference to the company's
        made.append((block, op))
    conversion.recomputed = step2
    conversion.columns = [Column("activity", "Activity", from_unit), Column("factor", "Factor", f"{unit}/{from_unit}"),
                          Column("converted", "Converted", unit, True, {"dp": 2})]
    for block, op in made:
        block.recomputed, block.columns = op, _emission_columns(unit, str(op.terms[2].operand.unit))
