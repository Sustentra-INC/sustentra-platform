"""The stationary combustion panel's shape (BE-11a), added to a trace that is already worked.

Everything here is additive and only restates numbers the trace already holds; no value that was there changes and
nothing is rounded:

* per gas, the mass and the mtCO2e after the consolidated share (``results.gas.<gas>.mass`` and ``.co2e`` blocks),
  always in the order CO2, CH4, N2O, and the total block that adds the three share-adjusted mtCO2e, named from the
  line ("Total mtCO₂e of <facility or vehicle> / <fuel> / <scope>");
* the output units as the panel writes them (``display_unit``: mt, mtCO₂e), the data's own ``t`` and ``t CO2e`` kept;
* which values follow a Methodology Review decision (``depends_on``), so the panel can draw them purple;
* a difference only on the result of each new block (outputs only).

How totals roll up into categories and scopes is not touched here (``share_totals``, BE-11b).

``complete`` is idempotent: it takes away what an earlier call added and works it again from the trace as it stands,
so it can run after a reviewer's decisions were worked in.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from backend.app.services.calc_trace import ops, panel_equations
from backend.app.services.calc_trace import stationary_unit as unit_source
from backend.app.services.calc_trace._line import GAS_LABEL
from backend.app.services.calc_trace.model import Column, LineTrace, Operand, Operation, Term, TraceBlock

GAS_ORDER = ("CO2", "CH4", "N2O")  # the spec's order, for every list of gases on the panel
MASS_UNIT, CO2E_UNIT = "mt", "mtCO₂e"
DISPLAY_UNITS = {"t": MASS_UNIT, "t CO2e": CO2E_UNIT}
BLOCK_PREFIX = "results.gas."
TOTAL_BLOCK = "results.gas_total"
SCOPE_NAME = {"s1": "Scope 1", "s2": "Scope 2", "s3": "Scope 3", "biogenic": "Biogenic (outside scopes)"}


def share_adjusted(mass_t: dict[str, float], gas_co2e_t: dict[str, float], share_pct: float,
                   biogenic_co2_t: float = 0.0) -> dict[str, Any]:
    """A line's mass and CO2e per gas after the consolidated share (``mass × share ÷ 100``), in panel order.
    ``line.results.share_adjusted``: the pre-share figures stay as they were. As in ``results.mass_t``, a biogenic
    line's CO2 is not in ``mass_t`` (it counts 0 toward CO2e) and is given apart, after the share."""

    factor = share_pct / 100.0
    return {"mass_t": {gas: float(mass_t.get(gas, 0.0)) * factor for gas in GAS_ORDER},
            "co2e_t": {gas: float(gas_co2e_t.get(gas, 0.0)) * factor for gas in GAS_ORDER},
            "biogenic_co2_t": float(biogenic_co2_t) * factor}


def total_name(line: dict[str, Any]) -> str:
    """"Total mtCO₂e of [facility or vehicle] / [fuel] / [scope]", from the line. A part the line lacks is left out."""

    scope = str(line.get("scope") or "")
    parts = [str(line.get("label") or "").strip(), str(line.get("level2") or "").strip(),
             SCOPE_NAME.get(scope, scope.strip())]
    named = " / ".join(p for p in parts if p)
    return f"Total {CO2E_UNIT} of {named}" if named else f"Total {CO2E_UNIT}"


def depends_on(input_id: str) -> list[str] | None:
    """The Methodology Review decisions an input's value follows: the factor follows the factor source, the GWP the
    GWP set, the share the consolidated share. The equation a gas is worked on is a per-line choice, not a
    Methodology decision, so it is not marked."""

    base = input_id.split("#", 1)[0]
    if base.startswith(("ef2.", "ef.")):
        return ["ef_source"]
    if base.startswith("gwp."):
        return ["gwp_set"]
    if base == "share":
        return ["share"]
    return None


def complete(trace: LineTrace, line: dict[str, Any]) -> None:
    """Add the panel shape to ``trace`` in place. A failure here leaves the trace as it was built (it never takes
    a trace away)."""

    trace.result.display_unit = CO2E_UNIT
    for step in trace.steps:  # BE-11g: Step 2's result is the activity data in the unit the factors are in
        for block in step.blocks:
            if block.id.split("#", 1)[0] == "conversion":  # one per calculation on a line that mixes units or fuels
                block.display_name = unit_source.BLOCK_NAME
                if block.id == "conversion" and any(c.id == unit_source.CHOICE_ID for c in trace.choices):
                    block.choice_id = unit_source.CHOICE_ID
    # E9: a factor and the factor-source choice always follow the Methodology decision, also while the scope's
    # source is the default (nothing confirmed or mapped yet): the contract says so, and the panel draws them purple.
    # The line's `ef_source_unconfirmed` / `ef_source_ambiguous` flag still says the decision is not made.
    for choice in trace.choices:
        choice.depends_on = (["method"] if choice.id == "method" else
                             [choice.id] if choice.id in ("ef_source", "gwp_set") and choice.chosen_by == "default"
                             else None)
    for item_id, item in trace.inputs.items():
        item.depends_on = depends_on(item_id)
        entered = item.recomputed is not None and item.recomputed.source is not None \
            and item.recomputed.source.kind == "entered"
        if entered:  # a reviewer's own value no longer follows the Methodology decision
            item.depends_on = None
        if item_id == "share" and not (item.recomputed is not None and item.recomputed.source is not None
                                       and item.recomputed.source.kind == "methodology"):
            item.depends_on = None  # BE-11b: a share from Setup (no approach confirmed) follows no Methodology decision
    for step in trace.steps:
        for block in step.blocks:
            for column in block.columns:
                column.display_unit = DISPLAY_UNITS.get(column.unit or "")
    _step1_records(trace, line)
    trace.box_equations = panel_equations.build(trace)
    results = next((s for s in trace.steps if s.id == "results"), None)
    if results is None:
        return
    results.blocks = [b for b in results.blocks if not (b.id.startswith(BLOCK_PREFIX) or b.id == TOTAL_BLOCK)]
    try:
        added = _blocks(trace, line)
    except (ops.TraceError, KeyError, TypeError, ValueError, AttributeError):
        return
    for block in added:
        for column in block.columns:
            column.display_unit = DISPLAY_UNITS.get(column.unit or "")
    results.blocks.extend(added)


def _day(value: Any) -> str | None:
    """An ISO date as the panel writes it: MM/DD/YY."""

    try:
        return date.fromisoformat(str(value)[:10]).strftime("%m/%d/%y")
    except ValueError:
        return None


def _sort_key(text: str) -> tuple[str, str, str]:
    month, day, year = text.split("/")
    return year, month, day


def period_text(start: Any, end: Any) -> str | None:
    """A record's Period / Date: "MM/DD/YY", or "MM/DD/YY – MM/DD/YY" for a range; None when it has no date."""

    first, last = _day(start), _day(end)
    first, last = first or last, last or first
    if first is None or last is None:
        return None
    if _sort_key(first) > _sort_key(last):  # a range written backwards: the earlier date first
        first, last = last, first
    return first if first == last else f"{first} – {last}"


def _step1_records(trace: LineTrace, line: dict[str, Any]) -> None:
    """Step 1's records, each with its Period / Date and its operator (PRO-112): ``+`` unless the record is
    subtracted (a negative accepted value, or the reviewer's switch)."""

    # a line that mixes fuels or units has the records of its other calculations in inputs of their own
    rows = [r for i, item in trace.inputs.items() if i.split("#", 1)[0] == "activity.total" for r in item.rows or []]
    if not rows:
        return
    counted = [r for r in line["step1"]["rows"] if r.get("counted_in_base") is not None]
    ids = {f"{r['document_id']}/{r['candidate_id']}": r for r in line["step1"]["rows"] if r.get("candidate_id")}
    ids.update({f"{r['document_id']}/{r['candidate_id'] or i}": r for i, r in enumerate(counted)})
    for row in rows:
        row.operator = "−" if row.operator == "−" else "+"
        source = ids.get(row.id)
        row.period = None if source is None or row.date_missing else period_text(
            source.get("period_start"), source.get("period_end"))


def _runs(trace: LineTrace) -> dict[str, tuple[list[TraceBlock], list[TraceBlock]]]:
    """Per gas: its Step 3 blocks (one per fuel or unit run) and its Step 4 blocks."""

    out: dict[str, tuple[list[TraceBlock], list[TraceBlock]]] = {}
    for step in trace.steps:
        for block in step.blocks:
            kind, _, rest = block.id.partition(".")
            if kind not in ("emissions", "gwp") or not rest:
                continue
            gas = rest.split("#", 1)[0]
            out.setdefault(gas, ([], []))[0 if kind == "emissions" else 1].append(block)
    return out


def _value(op: Operation | None) -> float | None:
    value = op.result.value if op is not None else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _sum(values: list[float | None]) -> float | None:
    return None if not values or any(v is None for v in values) else sum(v for v in values if v is not None)


def _output(column: str, value: float, unit: str, **kw: Any) -> Operand:
    return Operand(column=column, value=value, unit=unit, **kw)


def _company_share(trace: LineTrace) -> float | None:
    """The share the company's own total is worked with (the company side of ``results.total``), or None when the
    line has no company total. A share a reviewer types on the line is Sustentra's side only: the company's stays."""

    for step in trace.steps:
        for block in step.blocks:
            if block.id == "results.total" and block.company is not None:
                return next((_f(t.operand.value) for t in block.company.terms if t.operand.column == "share"), None)
    return None


def _scaled(label: str, quantity: float | None, unit: str, share: float | None, step_ref: str | None,
            *, share_input: str | None = "share") -> Operation | None:
    """``quantity × share``, or None when the quantity or the share is not there. ``share_input``: the input the
    share is read from (None for a company share that is not the line's own one any more)."""

    if quantity is None or share is None:
        return None
    return ops.make_operation([
        Term(None, _output(label, quantity, unit, step_ref=step_ref)),
        Term("×", Operand(column="share", value=share, unit=None, input_id=share_input))], f"{label}_share", unit)


def _blocks(trace: LineTrace, line: dict[str, Any]) -> list[TraceBlock]:
    share_side = trace.inputs["share"].recomputed
    if share_side is None or isinstance(share_side.value, bool) or not isinstance(share_side.value, (int, float)):
        return []
    share = float(share_side.value) / 100.0  # the operand the Results step's own total uses
    company_share = _company_share(trace)
    company_input = "share" if company_share == share else None
    runs = _runs(trace)
    gases = [g for g in GAS_ORDER if g in runs and runs[g][0]]
    if not gases:
        return []
    out: list[TraceBlock] = []
    # a gas with no fossil run counts 0 for the company too, but only where the company gave figures: never a made-up 0
    has_company = any(b.company is not None for pair in runs.values() for part in pair for b in part)
    none_theirs = 0.0 if has_company else None
    totals_mine: list[Term] = []
    totals_company: list[Term] = []
    for gas in gases:
        emissions, gwps = runs[gas]
        single = len(emissions) == 1
        # a biogenic CO2 run has no Step 4 block: its mass is reported apart (never as ordinary CO2 mass)
        counted = {b.id.partition(".")[2] for b in gwps}
        fossil = [b for b in emissions if b.id.partition(".")[2] in counted]
        biogenic = [b for b in emissions if b.id.partition(".")[2] not in counted]
        mass = _sum([_value(b.recomputed) for b in fossil]) if fossil else 0.0
        mass_company = _sum([_value(b.company) for b in fossil]) if fossil else none_theirs
        # a biogenic CO2 run has no Step 4 block: its CO2e is 0 and is reported apart
        co2e = _sum([_value(b.recomputed) for b in gwps]) if gwps else 0.0
        co2e_company = _sum([_value(b.company) for b in gwps]) if gwps else none_theirs
        label = GAS_LABEL[gas]
        gas_blocks = (
            ("mass", "t", "Mass (mt) (share-adjusted)", mass, mass_company,
             f"emissions.{gas}" if single and fossil else None),
            ("co2e", "t CO2e", "mtCO₂e (share-adjusted)", co2e, co2e_company,
             f"gwp.{gas}" if single and gwps else None))
        for kind, unit, name, mine, theirs, ref in gas_blocks:
            display = {"sig": 6} if kind == "mass" else {"dp": 2}  # a mass, and an mtCO2e, reads the same in every box
            op = _scaled(kind, mine, unit, share, ref)
            their_op = _scaled(kind, theirs, unit, company_share, ref, share_input=company_input)
            if op is None:
                raise ops.TraceError(f"no {kind} for {gas}")
            if their_op is not None:
                _annotate_result(op, their_op)
            out.append(TraceBlock(
                f"{BLOCK_PREFIX}{gas}.{kind}", label,
                [Column(kind, "Mass" if kind == "mass" else "CO₂e", unit, False, dict(display)), Column("share", "Share"),
                 Column(f"{kind}_share", name, unit, True, dict(display))],
                recomputed=op, company=their_op, display_name=name))
            if kind == "co2e":
                totals_mine.append(Term("+" if totals_mine else None,
                                        _output("co2e_share", _f(op.result.value), "t CO2e",
                                                step_ref=f"{BLOCK_PREFIX}{gas}.co2e")))
                if their_op is not None:
                    totals_company.append(Term("+" if totals_company else None,
                                               _output("co2e_share", _f(their_op.result.value), "t CO2e",
                                                       step_ref=f"{BLOCK_PREFIX}{gas}.co2e")))
        if biogenic:
            name = f"Biogenic {label} (mt) (share-adjusted)"
            b_mass = _sum([_value(b.recomputed) for b in biogenic])
            b_op = _scaled("biogenic", b_mass, "t", share, f"emissions.{gas}" if single else None)
            b_theirs = _scaled("biogenic", _sum([_value(b.company) for b in biogenic]), "t", company_share,
                               f"emissions.{gas}" if single else None, share_input=company_input)
            if b_op is None:
                raise ops.TraceError(f"no biogenic mass for {gas}")
            if b_theirs is not None:
                _annotate_result(b_op, b_theirs)
            out.append(TraceBlock(
                f"{BLOCK_PREFIX}{gas}.biogenic", f"{label} (biogenic)",
                [Column("biogenic", "Biogenic mass", "t", False, {"sig": 6}), Column("share", "Share"),
                 Column("biogenic_share", name, "t", True, {"sig": 6})],
                recomputed=b_op, company=b_theirs, display_name=name))
    total = ops.make_operation(totals_mine, "total", "t CO2e")
    if isinstance(trace.result.recomputed, (int, float)):
        ops.verify(total, float(trace.result.recomputed))  # the share-adjusted gases add to the line's total
    their_total = None
    if len(totals_company) == len(totals_mine) and isinstance(trace.result.company, (int, float)):
        their_total = ops.make_operation(totals_company, "total", "t CO2e")
        ops.verify(their_total, float(trace.result.company))
        _annotate_result(total, their_total)
    name = total_name(line)
    out.append(TraceBlock(
        TOTAL_BLOCK, name,
        [Column("co2e_share", "mtCO₂e (share-adjusted)", "t CO2e", False, {"dp": 2}), Column("total", "Total (mtCO₂e)", "t CO2e", True,
                                                                           {"dp": 2})],
        recomputed=total, company=their_total, display_name=name))
    return out


def _f(value: float | str | None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ops.TraceError(f"not a number: {value!r}")
    return float(value)


def _annotate_result(mine: Operation, theirs: Operation) -> None:
    """``recomputed − company`` and ``differs`` on the result only: a difference belongs to an output."""

    if _value(mine) is None or _value(theirs) is None:
        return
    d = ops.difference(_f(mine.result.value), _f(theirs.result.value), mine.result.unit, theirs.result.unit)
    mine.result.difference, mine.result.differs = d, ops.differs(d, _f(mine.result.value))
