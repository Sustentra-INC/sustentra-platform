"""The reviewer's decisions on a line of two parts, one of which is calculated with the heat content (HHV) saved for it
(PRO-132). Saving that heat content fills the part that lacked one. The changes saved on the other part keep counting on it,
to the last figure (sheet, "Supporting Documents(B3)" row 24): they are worked on the line as it is without the heat
content (``context["working_part"]``, ``recalculation_lines``), and the part with the heat content is added as calculated.

A change is used for the calculated part only when it is known to be that part's:

* a record's value or operator (the record is in one part), the consolidated share and the emission factor source (they
  are the whole line's);
* any other when it was stored with that part (``part`` in its basis), or was found to be that part's when the heat content
  was saved (``kept`` in the heat content's, ``calc_line_review.kept_changes``).

Every other change stays not applied, as on any line of several parts, and so does a new one.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from backend.app.services import ef_source as sources
from backend.app.services.calc_trace import decisions, ops
from backend.app.services.calc_trace.decisions import Figures, Outcome
from backend.app.services.calc_trace.model import LineTrace, Term, TraceResult

GASES = ("CO2", "CH4", "N2O")


@dataclass
class WorkingPart:
    line: dict[str, Any]  # the line without the heat content
    context: dict[str, Any]
    tag: str  # what the part's boxes are named with on the whole line
    others: tuple[tuple[str, ...], ...]  # the line's other parts
    new: str | None = None  # the stream of a decision that is being made now, other than the heat content


def _is_known(stream: str, record: Mapping[str, Any], part: WorkingPart, kept: list[str]) -> bool:
    target, _, rest = stream.partition("|")
    target_id, _, side = rest.rpartition("|")
    if target == "input" and side != "company" and stream == part.new:
        return False
    if not decisions.of_one_part(target, target_id):
        return True
    made_for = sources.part_of(record)
    return made_for not in part.others if made_for is not None else stream in kept


def apply(trace: LineTrace, before: LineTrace, records: Mapping[str, Mapping[str, Any]], context: dict[str, Any]
          ) -> tuple[LineTrace, Outcome, Figures | None]:
    """``trace``: the whole line as calculated; ``before``: the line without the heat content. Both are worked in place."""

    part: WorkingPart = context["working_part"]
    kept = list(sources.basis_of_decision(records.get(sources.HHV_STREAM)).get("kept") or [])
    whole = {k: v for k, v in records.items() if k in (sources.HHV_STREAM, sources.STREAM)}
    known = {k: v for k, v in records.items() if k != sources.HHV_STREAM and _is_known(k, v, part, kept)}
    rest = {k: v for k, v in records.items() if k not in known}
    # the whole line takes the heat content and the source, and says why any change of unknown part is not used
    out, outcome, _ = decisions.apply(trace, {**rest, **whole}, "stationary", context)
    before, own, figures = decisions.apply(before, known, "stationary", part.context)
    outcome.applied.extend(e for e in own.applied if e["id"] != sources.CHOICE_ID)
    outcome.not_applied.extend(e for e in own.not_applied if e["id"] != sources.CHOICE_ID)
    _show(out, before, part.tag)
    if figures is None:
        return out, outcome, None
    return out, outcome, _add(out, figures, part.tag)


def _show(out: LineTrace, before: LineTrace, tag: str) -> None:
    """The part's inputs, equations and boxes as decided."""

    for input_id, item in before.inputs.items():
        if input_id == "hhv" or "#" in input_id or input_id not in out.inputs:  # the other part's
            continue
        shown = out.inputs[input_id]
        shown.recomputed, shown.rows, shown.assumption = item.recomputed, item.rows, item.assumption
        shown.difference, shown.differs = item.difference, item.differs
    chosen = {c.id: c for c in before.choices if c.id.startswith("equation:")}
    for choice in out.choices:
        if choice.id in chosen:
            choice.chosen, choice.chosen_by = chosen[choice.id].chosen, chosen[choice.id].chosen_by
    # the first part's conversion box keeps its plain name on a line of several parts (``_line``)
    boxes = {b.id if b.id == "conversion" else f"{b.id}{tag}": b for s in before.steps for b in s.blocks}
    for block in (b for s in out.steps for b in s.blocks):
        found = boxes.get(block.id)
        if found is None or found.recomputed is None or block.recomputed is None:
            continue
        op = found.recomputed
        if len(op.terms) == len(block.recomputed.terms):  # each term keeps the box it is taken from on this line
            op.terms = [Term(t.op, replace(t.operand, step_ref=old.operand.step_ref))
                        for t, old in zip(op.terms, block.recomputed.terms, strict=True)]
        block.columns = found.columns
        decisions._set(block, op)
    out.flags = sorted({*out.flags, *(f for f in before.flags if f in (decisions.APPLIED_FLAG, decisions.REJECTED_FLAG))})


def _add(out: LineTrace, own: Figures, tag: str) -> Figures:
    """The line's figures: the part's as decided and the other's as calculated, with the Results worked again."""

    blocks = {b.id: b for s in out.steps for b in s.blocks}
    mass, co2e, biogenic = dict.fromkeys(GASES, 0.0), dict.fromkeys(GASES, 0.0), 0.0
    for block_id, block in blocks.items():
        kind, _, rest = block_id.partition(".")
        gas = rest.split("#", 1)[0]
        if kind != "emissions" or block_id.endswith(tag) or block.recomputed is None:
            continue
        emitted, valued = decisions._f(block.recomputed.result.value), blocks.get(f"gwp.{rest}")
        if valued is None or valued.recomputed is None:  # biogenic CO2: reported apart, counted 0
            biogenic += emitted
        else:
            mass[gas] += emitted
            co2e[gas] += decisions._f(valued.recomputed.result.value)
    sum_block, total_block = blocks["results.sum"], blocks["results.total"]
    assert sum_block.recomputed is not None and total_block.recomputed is not None
    boxes = {f"gwp.{gas}{tag}": value for gas, value in own.gas_co2e_t.items()}
    summed = decisions._redo(sum_block.recomputed, [
        boxes.get(str(t.operand.step_ref), t.operand.value) for t in sum_block.recomputed.terms])
    decisions._set(sum_block, summed)
    share = total_block.recomputed.terms[1].operand.value if own.share_pct is None else own.share_pct / 100.0
    scaled = decisions._redo(total_block.recomputed, [summed.result.value, share])
    decisions._set(total_block, scaled)
    total = decisions._f(scaled.result.value)
    out.result = TraceResult(out.result.unit, out.result.company, total,
                             ops.difference(total, out.result.company, "t CO2e", "t CO2e"))
    return replace(own, mass_t={g: own.mass_t.get(g, 0.0) + mass[g] for g in GASES},
                   gas_co2e_t={g: own.gas_co2e_t.get(g, 0.0) + co2e[g] for g in GASES},
                   sum_co2e_t=decisions._f(summed.result.value), total_co2e_t=total,
                   biogenic_co2_t=own.biogenic_co2_t + biogenic, part=own)
