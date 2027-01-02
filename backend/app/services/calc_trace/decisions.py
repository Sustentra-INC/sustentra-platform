"""A reviewer's decisions read into a line's trace: the recomputed side worked again with the values decided.

``apply(trace, records, panel)`` takes the line's default trace (built from, and checked against, the calculators)
and the line's current decision records (``calc_line_review``: ``{stream: record}``). It returns the decided trace,
what happened to each decision, and the line's decided figures (``Figures``), or no figures when nothing decided
changes a number.

What counts, per stream:

* an input's **recomputed** side, ``accepted`` or ``edited``: its value replaces the automatic one. A pending
  suggestion never does (it is not an operand); a ``rejected`` one leaves the automatic value, with a flag.
* a **choice**, ``accepted`` or ``edited`` (chosen): the option the line uses. Each choice offers only today's route
  so far, so a chosen option is the default one; an option no route exists for is never applied. A stationary line's
  default equation per gas is the company's (``stationary.company_defaults``, ``chosen_by`` "company"; Eq. 1 while its
  method is unknown), and the heat content Eq. 2 works with is the reviewer's, else the bills' or the source's
  (``stationary.line_hhv``); a reviewer's choice of equation always wins.
* a **choice** of the electricity line's grid region (a ZIP code in two subregions), ``accepted`` or ``edited``: the line
  is worked on the factors of the picked subregion, as if its three emission factors were decided (``electricity``).
* the **company** side: shown on the trace (``calc_line_review.with_decisions``), never an operand.

Only the activity (the total, or a document's row), the emission factors and a vehicle group's distance or fuel economy can be decided
for a line. The GWP, the consolidated share, the unit conversion and the grid region are set for the whole engagement
(Methodology review, the conversion table): a decision on one of them is reported, not applied. A
stationary line takes all of its fields (PRO-114): there a GWP, the share and the unit conversion entered on the line
are used on that line only, and win over what the engagement has.
A fugitive line (``calc_trace/fugitive``) takes its own decisions: a simplified material balance term or one record of
it, and the GWP of a blend component (``component_gwp.<name>``); it is worked by ``_fugitive``.
A steam line (``calc_trace/steam``) takes its bills, net enthalpy, steam conditions, the factors of its emission factor
options and the option itself (``ef_option``); it is worked by ``_thermal``.

A value is checked again here before it reaches the arithmetic (stored rows may predate a rule): a finite number above
0 and within ``MAX_NUMBER``, in the input's own unit. A decision that fails is reported (``not_applied``), never used.
A line whose working holds more than one calculator run (it mixes fuels or units) takes no decision on a number.
"""

from __future__ import annotations

import copy
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from backend.app.reference.emission_factor_loader import default_emission_factor_reference
from backend.app.services import ef_source as sources
from backend.app.services import line_gwp, methodology_gate
from backend.app.services.calc_trace import _thermal_ef, electricity, fugitive, mobile, ops, stationary, steam
from backend.app.services.calc_trace._line import _annotate, normalise_unit, reference_source, signed_sum
from backend.app.services.calc_trace._share import company_share
from backend.app.services.calc_trace.model import (
    Choice, LineTrace, Operand, Operation, Side, SourceRef, Term, TraceBlock, TraceResult,
)

MAX_NUMBER = 1e15
DECIDABLE = ("activity.total", "distance", "fuel_economy", *stationary.SITE_INPUTS, *fugitive.DECIDABLE_IDS,
             *steam.INPUTS)
# and every "ef.<gas>", and a fugitive line's "component_gwp.<component>" (a blend component the reference data lacks)
SET_ELSEWHERE = {
    "unit_conversion": "the unit conversion comes from the conversion table",
    "share": "the consolidated share follows the consolidation approach confirmed in Methodology review",
    "grid_region": "the grid region is set on the facility in Methodology review",
}
APPLIED_FLAG = "reviewer_decisions_applied"
REJECTED_FLAG = "reviewer_rejected_input"
GROUP_FUEL_FLAG = "decided_ch4_n2o_use_vehicle_group"
DECIDED = ("accepted", "edited")
NO_LONGER = "This input is no longer part of the line's working."
OPERATOR_SIDE = "operator"  # PRO-112: the stream side of a Step 1 record's + / − (stationary panel)
PLUS, MINUS = "+", "−"


@dataclass
class Figures:
    """The line's decided numbers, pre-share (as the categories add them): mass by gas (a biogenic line's CO2 is in
    ``biogenic_co2_t``, not ``mass_t``), CO2e by gas, and the activity in the factor's unit (Step 2's result)."""

    mass_t: dict[str, float]
    gas_co2e_t: dict[str, float]
    sum_co2e_t: float
    total_co2e_t: float
    biogenic_co2_t: float
    activity: float
    activity_total: float
    # per gas: activity, ef, mass_t, co2e_t (a gas worked on Eq. 2 or Eq. 3 also: activity_unit, ef_unit, ef_source,
    # unit_conversion, as its legacy Step 3 row shows them)
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    # PRO-97, a line of several facilities' bills: its share once records on it are changed, and on a line with one run
    # per grid region each run's mass, MWh and share
    row_share_pct: float | None = None
    runs: list[dict[str, Any]] = field(default_factory=list)
    # PRO-114 (stationary): Step 2's factor and the consolidated share (%), when a reviewer decided it for the line
    step2_factor: float | None = None
    share_pct: float | None = None
    # PRO-97 with PRO-132, a line of two parts: the share the other part counts at, and the line's figures after each
    # part's own share (``results.share_adjusted``); the decided part's share is ``part.row_share_pct``
    other_share_pct: float | None = None
    share_adjusted: dict[str, Any] | None = None
    # PRO-132: on a line of two parts, the decided part's own figures; ``rows`` and the activity are that part's, too
    part: Figures | None = None


@dataclass
class Outcome:
    applied: list[dict[str, Any]] = field(default_factory=list)
    not_applied: list[dict[str, Any]] = field(default_factory=list)
    routes: dict[str, tuple[str, str]] = field(default_factory=dict)  # choice id -> (calculated, chosen) equation


def _parse(stream: str) -> tuple[str, str, str | None] | None:
    parts = stream.split("|")
    if len(parts) != 3 or parts[0] not in ("choice", "input"):
        return None
    return parts[0], parts[1], parts[2] or None


def _entry(target: str, target_id: str, side: str | None, **more: Any) -> dict[str, Any]:
    return {"target": target, "id": target_id, "side": side, **more}


def _decision(record: Mapping[str, Any]) -> Mapping[str, Any] | None:
    decision = record.get("decision") if isinstance(record, Mapping) else None
    return decision if isinstance(decision, Mapping) else None


def _by(decision: Mapping[str, Any]) -> str:
    by = decision.get("by")
    return str(by.get("name") if isinstance(by, Mapping) else by or "")


def _number(value: Any) -> float | None:
    """A value as the arithmetic may take it, or None: a finite number above 0, at most MAX_NUMBER."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number <= 0 or number > MAX_NUMBER:
        return None
    return number


def _record_number(value: Any) -> float | None:
    """A Step 1 record's value: a finite number, negative allowed (a credit or a correction), never 0, at most
    MAX_NUMBER in size (BE-11k)."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number == 0 or abs(number) > MAX_NUMBER:
        return None
    return number


def of_one_part(target: str, target_id: str) -> bool:
    """On a line of several fuels or units: the decision is about one part, and its id does not say which. A record is in
    one part; the consolidated share and the source are the whole line's; the heat content has its own rules."""

    if target == "choice":
        return target_id not in (sources.CHOICE_ID, line_gwp.CHOICE_ID, stationary.hhv_source.CHOICE_ID)
    return target_id not in ("share", "hhv") and not is_record_input(target_id)


def _anothers_heat_content(record: Mapping[str, Any], heat: Mapping[str, Any] | None,
                           context: Mapping[str, Any] | None) -> bool:
    """PRO-132: the heat content was entered for another fuel (or unit) than the one the line needs it for now. One saved
    before that was stored says none: it stays as it was."""

    made_for, info = sources.part_of(record), (context or {}).get("ef_source") or {}
    now = (heat["fuel"], heat["unit"]) if heat is not None else ((context or {}).get("fuel"), info.get("unit"))
    return made_for is not None and None not in now and made_for != now


def operator_of(value: Any) -> str | None:
    """A Step 1 record's operator as the trace writes it: ``+`` or ``−`` (the ASCII ``-`` and the other minus
    signs are read as ``−``), or None when the value is neither."""

    if not isinstance(value, str):
        return None
    sign = value.strip()
    if sign == PLUS:
        return PLUS
    if sign in (MINUS, "-", "–", "﹣", "－"):
        return MINUS
    return None


def is_record_input(input_id: str) -> bool:
    """One record of Step 1 (``activity.total/<row>``): the only operand that may be negative."""

    return input_id.startswith("activity.total/")


def _source(decision: Mapping[str, Any], record: Mapping[str, Any]) -> SourceRef:
    reason = decision.get("reason")
    if not reason and decision.get("status") == "accepted":
        suggestion = record.get("suggestion") if isinstance(record.get("suggestion"), Mapping) else {}
        reason = (suggestion or {}).get("reason") or "Suggested by Sustentra's AI and accepted"
    return SourceRef("entered", by=_by(decision), at=str(decision.get("at") or ""), reason=str(reason or ""),
                     document_id=decision.get("document_id") if isinstance(decision.get("document_id"), str) else None)


# PRO-114: a stationary line also takes its Step 2 conversion factor, its consolidated share, the per-energy emission
# factors of Eq. 2 (``ef2.<gas>``) and each gas's GWP (``gwp.<gas>``: "All fields stay editable, so the user can change
# a GWP value on a line"); no other panel's working reads them
STATIONARY_ALSO = ("unit_conversion", "share")
STATIONARY_ALSO_GAS = ("ef2.", "gwp.")
GWP_ELSEWHERE = "the GWP is chosen for the whole engagement on Methodology review"
BIOGENIC_GWP = "this fuel's CO₂ is biogenic: it is reported apart and has no GWP in the working"
SHARE_FIXED = {
    "unmapped": "this facility has no consolidated share yet: enter it on Methodology review",
    "excluded": "this facility is outside the consolidation boundary: change that on Methodology review",
}


def _stationary_refusal(trace: LineTrace, input_id: str, context: dict[str, Any] | None) -> str | None:
    """Why this line has nowhere to use a GWP or a share entered on it, or None."""

    if input_id == "share":
        return SHARE_FIXED.get(str((context or {}).get("share_fixed")))
    if input_id.startswith("gwp.") and "#" not in input_id and trace.steps and all(
            b.id.split("#", 1)[0] != input_id for s in trace.steps for b in s.blocks):
        return BIOGENIC_GWP
    if input_id.startswith("gwp."):  # no GWP set accepted yet: nothing on the line is worked with a GWP, typed or not
        side = trace.inputs[input_id].recomputed if input_id in trace.inputs else None
        if side is not None and (side.value is None or side.value != side.value):
            return methodology_gate.MESSAGES[methodology_gate.GWP]
    return None


def not_decidable(input_id: str, panel: str | None = None) -> str | None:
    """None when the input can be decided for a line, else why not. ``panel``: the line's panel, for the inputs only
    one panel's working reads (None: as before)."""

    base = input_id.split("/", 1)[0]
    if panel == "stationary" and (base in STATIONARY_ALSO or base.startswith(STATIONARY_ALSO_GAS)):
        return None
    if base in SET_ELSEWHERE:
        return SET_ELSEWHERE[base]
    if base.startswith("gwp."):
        return GWP_ELSEWHERE
    if base.startswith("share."):
        return "a blend's composition comes from the reference data"
    if base in DECIDABLE or base.startswith(("ef.", fugitive.COMPONENT_GWP, *fugitive.DECIDABLE_PREFIXES)):
        return None
    return "this input cannot be decided for a line"


MIXED_RUNS = "this line mixes fuels or units: move the other records to their own line first"
MIXED_REFRIGERANTS = "this line mixes refrigerants: move the other refrigerant's records to their own line first"


def _is_zero(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and value == 0


def mark_decidable(trace: LineTrace, context: dict[str, Any] | None = None) -> None:
    """``decidable`` and ``why_not`` on each input, by the same rules ``apply`` and the decision POST use."""

    mixed = _multi_run(trace)
    for input_id, item in trace.inputs.items():
        why = not_decidable(input_id, trace.panel)
        if why is None and trace.panel == "stationary":
            why = _stationary_refusal(trace, input_id, context)
        if trace.panel == "stationary" and "#" in input_id:  # another calculation's own total or conversion
            why = MIXED_RUNS
        # A fugitive line blocked on a GWP still has its working: its terms and missing component GWPs can be decided.
        if why is None and trace.panel == "fugitive" and fugitive.MIXED_FLAG in trace.flags:
            why = MIXED_REFRIGERANTS
        # BE-11e, PRO-132: the heat content of the part of the line that has no per-unit factor
        heat = input_id == "hhv" and (context or {}).get("heat_run") is not None
        if why is None and not heat and (mixed or (trace.state == "blocked" and (
                trace.panel not in ("fugitive", "steam") or not trace.steps))):
            why = MIXED_RUNS if mixed else "this line has no working to calculate from"
        item.decidable, item.why_not = why is None, why


def _multi_run(trace: LineTrace) -> bool:
    return any("#" in b.id for s in trace.steps for b in s.blocks)


def apply(trace: LineTrace, records: Mapping[str, Mapping[str, Any]], panel: str,
          context: dict[str, Any] | None = None) -> tuple[LineTrace, Outcome, Figures | None]:
    """The decided trace (``trace`` itself, worked in place: a copy of a trace costs more than building it again),
    the outcome of every decision, and the figures."""

    out = trace
    outcome = Outcome()
    values: dict[str, tuple[float, Mapping[str, Any], Mapping[str, Any]]] = {}  # input id -> (value, decision, record)
    rejected: list[str] = []
    chosen: list[tuple[str, Mapping[str, Any]]] = []  # read after the inputs: a route needs its site values
    region_pick: tuple[str, Mapping[str, Any], Mapping[str, Any]] | None = None
    operators: dict[str, tuple[str, Mapping[str, Any], Mapping[str, Any]]] = {}  # PRO-112: row id -> (+ | −, ...)
    multi_run = _multi_run(out)

    for stream, record in sorted(records.items()):
        parsed = _parse(stream)
        decision = _decision(record)
        if parsed is None or decision is None:
            continue
        target, target_id, side = parsed
        status = str(decision.get("status"))
        if status == "pending":  # a suggestion, or a revert back to the automatic value: no operand
            continue
        if panel == "stationary" and side != "company" and of_one_part(target, target_id) and not multi_run \
                and status in DECIDED and sources.part_of(record) in ((context or {}).get("other_parts") or ()):
            # PRO-132: made for another part of the line, which is not calculated
            outcome.not_applied.append(_entry(target, target_id, side, status=status, reason="line_mixes_runs",
                                              message=f"Not applied: {MIXED_RUNS}."))
            continue
        if target == "choice":
            chosen.append((target_id, decision))
            continue
        if side == OPERATOR_SIDE:
            _operator_decision(out, target_id, decision, record, panel, multi_run, operators, outcome)
            continue
        if side != "recomputed":
            continue  # the company's side is shown, never an operand
        why = not_decidable(target_id, panel)
        found = _find(out, target_id)
        if found is None:
            outcome.not_applied.append(_entry(target, target_id, side, status=status, reason="not_on_this_line",
                                              message=(mobile.NOT_OFFERED if panel == "mobile" else mobile.NOT_VEHICLE_LINE)
                                              if target_id == mobile.FUEL_ECONOMY
                                              else NO_LONGER))
            continue
        if why is None and panel == "stationary":
            why = _stationary_refusal(out, target_id, context)
        if why is not None:
            outcome.not_applied.append(_entry(target, target_id, side, status=status, reason="set_elsewhere",
                                              message=f"Not applied: {why.rstrip('.')}."))
            continue
        if status == "rejected":
            rejected.append(target_id)
            outcome.applied.append(_entry(target, target_id, side, status=status, uses="automatic value"))
            continue
        if status not in DECIDED:
            continue
        if (context or {}).get("beside_left_out") and _adds_up_bills(target_id, panel):
            # of which bills it is the total cannot be told, so the line adds up the ones it counts
            outcome.not_applied.append(_entry(target, target_id, side, status=status, reason="line_mixes_shares",
                                              message="Not applied: this line holds facilities with different shares. "
                                                      "Correct the record in Supporting documents."))
            continue
        info = (context or {}).get("row_info") or {}
        left = (context or {}).get("left_rows") or ()  # bills of sites left out: their 0% is no second share
        mixed_shares = len({pct for row, (_, pct) in info.items() if row not in left}) > 1
        if mixed_shares and (panel == "mobile" or (panel in ("fugitive", "steam") and "/" in target_id)):
            way = "Correct the record in Supporting documents." if panel == "mobile" else "Change the line's total instead."
            outcome.not_applied.append(_entry(target, target_id, side, status=status, reason="line_mixes_shares",
                                              message="Not applied: this line holds facilities with different shares. "
                                                      f"{way}"))
            continue
        # PRO-97: electricity at several facilities is one run each; a record changes its own facility's run
        by_record = panel == "electricity" and is_record_input(target_id) and bool(info)
        heat = (context or {}).get("heat_run") if panel == "stationary" and target_id == "hhv" else None
        if (multi_run and not by_record and heat is None) or (panel == "stationary" and "#" in target_id):
            grids = panel == "electricity" and len({run for run, _ in info.values()}) > 1
            outcome.not_applied.append(_entry(
                target, target_id, side, status=status, reason="line_mixes_runs",
                message="Not applied: this line holds several facilities, each on its own grid's factors. Change one "
                        "record's quantity, or correct the record in Supporting documents." if grids else
                        "Not applied: this line mixes fuels or units. Move the other records to their own line first."))
            continue
        if panel == "stationary" and target_id == "hhv" and _anothers_heat_content(record, heat, context):
            outcome.not_applied.append(_entry(target, target_id, side, status=status, reason="stale", message=NO_LONGER))
            continue
        if _set_not_known(found, decision):
            outcome.not_applied.append(_entry(
                target, target_id, side, status=status, reason="gwp_set_changed",
                message="Not applied: this component GWP was entered under another GWP set, or before the set was "
                        "recorded with it. Enter it again to use it."))
            continue
        stale = _stale(out, found, decision)
        if stale is not None and target_id == "share" and _left_rows(context):
            kept_pct = _kept_pct(_signed_rows(out), context)
            if kept_pct is not None and all(_same(stale[0].get(k), kept_pct if k == "value" else v)
                                            for k, v in stale[1].items()):
                stale = None
        if stale is not None:
            moved_source = (panel == "stationary" and target_id.startswith(("ef.", "ef2.")) and stale[0].get("source")
                            != stale[1].get("source"))
            outcome.not_applied.append(_entry(
                target, target_id, side, status=status, reason="stale",
                automatic_then=stale[0], automatic_now=stale[1],
                **({"entered": {"value": decision.get("value"), "unit": decision.get("unit")}}
                   if panel == "stationary" and target_id.startswith(("ef.", "ef2.", "gwp.")) and status == "edited" else {}),
                message=("Not applied: the emission factor source changed after this factor was entered, so the "
                         "source's own factor is used. The entry is kept: enter it again to use it, or switch the "
                         "source back." if moved_source else
                         _gwp_moved(stale[0], stale[1]) if panel == "stationary" and target_id.startswith("gwp.") else
                         "Not applied: the evidence or reference data changed after this decision, so the new "
                         "automatic value is used. Decide again.")))
            continue
        number = _record_number(decision.get("value")) if is_record_input(target_id) else _number(decision.get("value"))
        if number is None and panel == "fugitive" and fugitive.zero_allowed(target_id) and _is_zero(decision.get("value")):
            number = 0.0  # a balance term may be 0 (no new equipment, nothing recovered); never below
        if number is None and panel == "steam" and steam.zero_allowed(target_id) and _is_zero(decision.get("value")):
            number = 0.0  # steam at 0 psig (atmospheric pressure, 212 °F); never below
        if number is None and panel == "stationary" and target_id == "share" and _is_zero(decision.get("value")):
            number = 0.0  # a 0% share is a decision: the line counts 0, it is not empty
        if number is None:
            outcome.not_applied.append(_entry(target, target_id, side, status=status, reason="invalid_value",
                                              message="Not applied: the value is not a number above 0."
                                              if not is_record_input(target_id) else
                                              "Not applied: the value is not a number (it may be negative, not 0)."))
            continue
        side_now = found.recomputed
        unit = decision.get("unit")
        if isinstance(unit, str) and unit.strip() and side_now is not None and side_now.unit and \
                normalise_unit(unit) != normalise_unit(str(side_now.unit)):
            outcome.not_applied.append(_entry(target, target_id, side, status=status, reason="unit_mismatch",
                                              message=f"Not applied: the value is in {unit}, the input in "
                                                      f"{side_now.unit}."))
            continue
        implausible: str | None = None
        if panel == "stationary" and target_id in stationary.SITE_INPUTS:
            implausible = stationary.check_site(
                target_id, number, out, {**(context or {}), "fuel": heat["fuel"]} if heat is not None else context,
                bool(decision.get("reason")))
        elif panel == "stationary" and target_id == "share" and number > 100:
            implausible = "Not applied: a consolidated share is at most 100%."
        elif panel == "mobile" and target_id == mobile.FUEL_ECONOMY:
            implausible = mobile.check_economy(number, out)
        elif panel == "fugitive":
            implausible = fugitive.check_value(target_id, number)
        if implausible is not None:
            outcome.not_applied.append(_entry(target, target_id, side, status=status, reason="invalid_value",
                                              message=implausible))
            continue
        if heat is not None and heat["tag"] and not heat["waiting"]:
            # PRO-132: one part of a mixed line: calculated with it already, and no other part of the line uses it
            found.recomputed = _decided_side(side_now, number, decision, record)
            outcome.applied.append(_entry(target, target_id, side, status=status, value=number, unit=side_now.unit,
                                          decided_by=_by(decision), decided_at=str(decision.get("at") or ""),
                                          reason_given=str(decision.get("reason") or ""),
                                          uses="the heat content drives this line's Eq. 2 factors"))
            continue
        values[target_id] = (number, decision, record)
        outcome.applied.append(_entry(target, target_id, side, status=status, value=number, unit=side_now.unit,
                                      decided_by=_by(decision), decided_at=str(decision.get("at") or ""),
                                      reason_given=str(decision.get("reason") or "")))

    if panel == "steam":  # its own working: the enthalpy and the four emission factor options (``calc_trace/steam``)
        return _thermal(out, values, chosen, rejected, outcome, context)
    site = {k: values[k][0] for k in stationary.SITE_INPUTS if k in values}
    theirs = stationary.company.UNKNOWN
    used_hhv: tuple[float, str] | None = None
    bill_lost = False  # a reviewer chose the bills' heat content and it is no longer there (a re-read voided it)
    if panel == "stationary":
        theirs = stationary.begin(out, context)
        heat_said = "hhv" in values or any(i == stationary.hhv_source.CHOICE_ID and str(d.get("status")) in DECIDED
                                           for i, d in chosen)  # a reviewer's own: the company's would change nothing
        for target_id, decision in [c for c in chosen if c[0] == stationary.hhv_source.CHOICE_ID]:
            # first: the equations below are worked with the heat content it picks
            bill_lost = _hhv_source(out, decision, outcome) or bill_lost
        chosen = [c for c in chosen if c[0] != stationary.hhv_source.CHOICE_ID]
        if "hhv" not in site and "hhv" not in ((context or {}).get("decided") or ()):  # one entered but refused: none
            used_hhv = stationary.line_hhv(out, context, theirs)
            if used_hhv is not None:
                site = {**site, "hhv": used_hhv[0]}
        # a pick that is not worked (reported once, here) leaves the gas to its default, as if none had been made
        chosen = [(i, d) for i, d in chosen if not _eq2_not_standing(out, i, d, outcome, site, context, bill_lost)]
        explicit = {i for i, d in chosen if str(d.get("status")) in DECIDED and not _pick_refused(out, i, d, site)}
        on_eq2 = set() if heat_said else {i for i, d in chosen if i in explicit and d.get("value") == stationary.EQ2}
        stationary.company_defaults(out, theirs, site, explicit, outcome.routes, on_eq2)
    for target_id, decision in chosen:
        picked = _choice(out, target_id, decision, outcome, panel, site, context)
        if picked is not None:  # a grid-region pick: never a route (``outcome.routes``), worked as factors below
            region_pick = (picked, decision, records.get(f"choice|{target_id}|") or {})
    if panel == "fugitive":  # the simplified material balance: its own working (``calc_trace/fugitive``)
        return _fugitive(out, values, rejected, outcome, context)
    if panel == "stationary":
        # CO2 on Eq. 3 takes CH4 and N2O to Eq. 2 with a heat content a reviewer decided, or the company's own (its method
        # names one); never with the typical one alone, so a line whose company method is unknown stays as it was
        follows = site if "hhv" in values or theirs.basis() is not None else {k: v for k, v in site.items() if k != "hhv"}
        stationary.follow_co2(out, outcome.routes, {i for i, _ in chosen}, follows)
    _equation_overrides(out, values, outcome)
    used = {option for _, option in outcome.routes.values()}
    info_hhv = (context or {}).get("ef_source") or {}
    on_source_eq2 = (info_hhv.get("hhv") is not None and info_hhv.get("effective") != sources.DEFAULT_SOURCE_ID
                     and any(c.chosen == stationary.EQ2 for c in out.choices if c.id.startswith("equation:")))
    if used_hhv is not None and (stationary.EQ2 in used or on_source_eq2) and "hhv" in out.inputs \
            and "hhv" not in values:  # (on_source_eq2: C6, a source with no per-unit factor on the bills' heat content)
        stationary.show_hhv(out, context, used_hhv, theirs)
    for input_id, option in (("hhv", stationary.EQ2), ("cc", stationary.EQ3)):
        # a site value is shown as decided; it is an operand only through the equation that needs it
        if input_id in values and input_id in out.inputs:
            number, decision, record = values.pop(input_id)
            out.inputs[input_id].recomputed = _decided_side(out.inputs[input_id].recomputed, number, decision, record)
            info = (context or {}).get("ef_source") or {}
            by_default = (option == stationary.EQ2 and option not in used and info.get("hhv") is not None
                          and info.get("effective") != sources.DEFAULT_SOURCE_ID and any(
                              c.chosen == stationary.EQ2 for c in out.choices if c.id.startswith("equation:")))
            if by_default:  # the line is calculated on Eq. 2 (a source with no per-unit factor): this HHV drives it
                for item in outcome.applied:
                    if item["id"] == input_id:
                        item["uses"] = "the heat content drives this line's Eq. 2 factors"
            elif option not in used:
                for item in outcome.applied:
                    if item["id"] == input_id:
                        item["uses"] = "held: no equation chosen for this line uses it"

    if rejected:
        out.flags = sorted({*out.flags, REJECTED_FLAG})
    for input_id in rejected:
        found = _find(out, input_id)
        if found is not None and found.recomputed is not None:
            found.recomputed.status = "rejected"  # the automatic value stands: the suggestion was rejected
    if "activity.total" in values:  # the total decided outright wins over its rows
        for input_id in [i for i in values if i.startswith("activity.total/")]:
            values.pop(input_id)
            for item in outcome.applied:
                if item["id"] == input_id and item.get("side") != OPERATOR_SIDE:
                    outcome.applied.remove(item)
                    outcome.not_applied.append({**item, "reason": "total_decided",
                                                "message": "Not applied: the line's activity total is decided."})
                    break
        for input_id in [i for i in operators]:
            operators.pop(input_id)
            _move_to_not_applied(outcome, f"activity.total/{input_id}", "total_decided",
                                 "Not applied: the line's activity total is decided.", side=OPERATOR_SIDE)
    if "fuel_economy" in values and "distance" in values:  # the fuel economy gives the distance (calc_trace/mobile.py)
        values.pop("distance")
        _move_to_not_applied(outcome, "distance", "fuel_economy_decided",
                             "Not applied: the fuel economy is decided, and the distance follows from it.")
    regional = _region_values(out, region_pick, values, outcome, (context or {}).get("ref")) if region_pick else {}
    step1_block = next((b for st in out.steps for b in st.blocks if b.id == "activity"), None)
    if operators and (step1_block is None or step1_block.recomputed is None):  # no Step 1 working to switch a sign in
        for input_id in list(operators):
            _move_to_not_applied(outcome, f"activity.total/{input_id}", "line_has_no_working",
                                 "Not applied: this line has no working to calculate from.", side=OPERATOR_SIDE)
        operators.clear()
    moved_elsewhere = panel == "mobile" and (context or {}).get("other_fuel")  # PRO-97: the fuel's other lines
    if (not values and not operators and not outcome.routes and not moved_elsewhere) or out.state == "blocked" \
            or not out.steps:
        for input_id in values:
            _move_to_not_applied(outcome, input_id, "line_has_no_working",
                                 "Not applied: this line has no working to calculate from.")
        for input_id in operators:
            _move_to_not_applied(outcome, f"activity.total/{input_id}", "line_has_no_working",
                                 "Not applied: this line has no working to calculate from.", side=OPERATOR_SIDE)
        return out, outcome, None
    figures = _rework(out, values, panel, outcome.routes, site, context, operators)
    if region_pick is not None and regional:
        _region_worked(out, region_pick, regional, values)
    if outcome.applied:  # the company's own default is not a reviewer's decision
        out.flags = sorted({*out.flags, APPLIED_FLAG})
    return out, outcome, figures


def _fugitive(trace: LineTrace, values: dict[str, tuple[float, Mapping[str, Any], Mapping[str, Any]]],
              rejected: list[str], outcome: Outcome, context: dict[str, Any] | None
              ) -> tuple[LineTrace, Outcome, Figures | None]:
    """A fugitive line worked again with its decided terms, records and component GWPs (``fugitive.rework``). A term
    decided outright wins over its records. While a GWP is still awaited the decided values are shown, held, and the
    line counts nothing."""

    for term in fugitive.TERMS:
        if term in values:
            for input_id in [i for i in values if i.startswith(f"{term}/")]:
                values.pop(input_id)
                _move_to_not_applied(outcome, input_id, "total_decided", "Not applied: this term's total is decided.")
    line = (context or {}).get("line")
    if fugitive.MIXED_FLAG in trace.flags and values:  # one balance per refrigerant: nothing is worked on this line
        message = fugitive.mixed_message(line["smb"]) if line is not None else MIXED_REFRIGERANTS
        for input_id in list(values):
            _move_to_not_applied(outcome, input_id, "line_mixes_runs", f"Not applied: {message}")
        values.clear()
    worked: dict[str, Any] | None = None
    picks = {k: chosen for k, (_, chosen) in outcome.routes.items()}
    method = picks.get("method") or fugitive.METHOD
    other = method != fugitive.METHOD  # the screening (C5) or the material balance (C6)
    name = fugitive.METHOD_NAME.get(method, "the chosen method")
    unused = [i for i in values if fugitive.used_by(i, method) is False]
    if method != fugitive.SCREENING and fugitive.EQUIPMENT_CHOICE in picks:
        for item in outcome.applied:
            if item["target"] == "choice" and item["id"] == fugitive.EQUIPMENT_CHOICE:
                item["uses"] = f"held: the line is worked by {name}, which has no equipment type"
    if (other or any(i not in unused for i in values)) and line is not None:
        decided: dict[str, tuple[float, Side]] = {}
        for input_id, (number, decision, record) in values.items():
            found = _find(trace, input_id)
            decided[input_id] = (number, _decided_side(found.recomputed if found is not None else None, number,
                                                       decision, record))
        found_line, line = line, _fugitive_share(trace, line, context, decided, picks)
        worked = fugitive.rework(trace, (line, context or {}), decided, picks)
        mark_decidable(trace)
        if other and worked is None:
            # Another method chosen but blocked: the line counts its simplified material balance, with the reviewer's
            # decisions on the balance in, until that method can be worked. The trace shows the chosen method.
            balance = {k: v for k, v in decided.items() if fugitive.used_by(k, fugitive.METHOD) is not False}
            line = _fugitive_share(trace, found_line, context, balance, {}) if balance else found_line
            worked = fugitive.balance_figures((line, context or {}), decided)
            reason = trace.blocking[0].message.split(".")[0] if trace.blocking else "an input"
            total = worked["total"] if worked is not None else float(line["results"]["total_co2e_t"])
            for item in outcome.applied:
                if item.get("status") not in DECIDED:
                    continue
                if item["target"] == "choice" and item["id"] == "method":
                    item["uses"] = (f"{fugitive.METHOD_LABEL.get(method, method)} is chosen but blocked (awaiting "
                                    f"{reason}). Counting the simplified material balance ({total:,.2f} t) until then.")
                elif item["target"] == "choice" or fugitive.used_by(item["id"], fugitive.METHOD) is False:
                    item["uses"] = f"held: {name} awaits {reason}"
        else:
            for item in outcome.applied:
                if item["id"] in unused and item.get("status") in DECIDED:
                    item["uses"] = (f"held: {name} does not use it" if other else
                                    f"held: only {fugitive.users(item['id'])} uses it")
    elif values and len(unused) == len(values):  # only the other method reads them: shown as decided, held
        for input_id, (number, decision, record) in values.items():
            found = _find(trace, input_id)
            if found is not None:
                found.recomputed = _decided_side(found.recomputed, number, decision, record)
        for item in outcome.applied:
            if item["id"] in unused and item.get("status") in DECIDED:
                item["uses"] = f"held: only {fugitive.users(item['id'])} uses it"
    elif values:
        for input_id in list(values):
            _move_to_not_applied(outcome, input_id, "could_not_apply",
                                 "Not applied: the decision could not be worked in.")
    for input_id in rejected:
        found = _find(trace, input_id)
        if found is not None and found.recomputed is not None:
            found.recomputed.status = "rejected"  # the automatic value stands: the suggestion was rejected
    if rejected:
        trace.flags = sorted({*trace.flags, REJECTED_FLAG})
    if worked is None or line is None:
        waiting = trace.blocking[0].message.split(".")[0] if trace.blocking else "a GWP"
        for item in outcome.applied:
            if (item["id"] in values or (item["target"] == "choice" and other)) and \
                    item.get("status") in DECIDED and "uses" not in item:
                item["uses"] = (f"held: the line awaits {waiting}, so it is not counted yet" if not other else
                                f"held: {name} awaits {waiting}; the line counts its simplified "
                                "material balance until then")
        return trace, outcome, None
    trace.flags = sorted({*trace.flags, APPLIED_FLAG})
    gas = str(line["smb"]["gas"])
    return trace, outcome, Figures(
        row_share_pct=line["consolidated_share_pct"] if _left_rows(context) else None,
        mass_t={gas: worked["emitted_t"]}, gas_co2e_t={gas: worked["co2e"]}, sum_co2e_t=worked["co2e"],
        total_co2e_t=worked["total"], biogenic_co2_t=0.0, activity=worked["emitted_t"],
        activity_total=worked["emitted"],
        rows={gas: {"gwp": worked["gwp"], "emitted": worked["emitted"], "route": worked["route"],
                    **({"components": worked["components"], "excluded_per_t": worked["excluded_per_t"]}
                       if any(i.startswith(fugitive.COMPONENT_GWP) for i in values) else {})}})


def _fugitive_share(trace: LineTrace, line: dict[str, Any], context: Mapping[str, Any] | None,
                    decided: dict[str, tuple[float, Side]], picks: Mapping[str, str]) -> dict[str, Any]:
    """The line with the share its working takes by the method ``picks`` names, when it holds bills of sites left out:
    the counted bills' share, times their part of what the method makes of every bill. A material balance reads no
    bill, so it takes the counted bills' share whole."""

    left = _left_rows(context)
    if not left:
        return line
    signed = {"P_N": 1.0, "C_N": -1.0, "P_S": 1.0, "C_D": 1.0, "R_D": -1.0}
    found: dict[str, float] = {}
    rows: list[dict[str, Any]] = []  # a left-out bill's row keeps its place, which names the rows after it
    for i, row in enumerate(line["step1"]["rows"]):
        row_id = f"{row['document_id']}/{row.get('candidate_id') or i}"
        found[row_id] = sum(signed[term] * float(value) for term, value in (row.get("terms") or {}).items())
        rows.append({**row, "terms": {}, fugitive.NOT_COUNTED: True} if row_id in left else row)
    share = _kept_pct(found, context)
    if share is None:
        return line
    if picks.get("method") != fugitive.MATERIAL_BALANCE:
        counted = {**line, "step1": {**line["step1"], "rows": rows}}
        every, mine = (fugitive.rework(copy.copy(trace), (one, dict(context or {})), decided, picks)
                       for one in (line, counted))
        if every is None or mine is None or not every["emitted"]:
            return line
        share *= mine["emitted"] / every["emitted"]
    return {**line, "company_share_pct": company_share(line), "consolidated_share_pct": share}


def _thermal(trace: LineTrace, values: dict[str, tuple[float, Mapping[str, Any], Mapping[str, Any]]],
             chosen: list[tuple[str, Mapping[str, Any]]], rejected: list[str], outcome: Outcome,
             context: dict[str, Any] | None) -> tuple[LineTrace, Outcome, Figures | None]:
    """A steam line worked again with its decided values and the emission factor option a reviewer chose
    (``steam.rework``). A total decided outright wins over its bills; a value the steam tables or the option cannot
    take is reported, never used. While an input is still awaited the decided values are shown, held, and the line
    counts as calculated."""

    line = (context or {}).get("line")
    pick: tuple[str, Mapping[str, Any]] | None = None
    basis: tuple[str, Mapping[str, Any]] | None = None
    for choice_id, decision in chosen:
        choice = next((c for c in trace.choices if c.id == choice_id), None)
        status = str(decision.get("status"))
        if choice is None:
            outcome.not_applied.append(_entry("choice", choice_id, None, status=status, reason="not_on_this_line",
                                              message="This choice is no longer part of the line's working."))
        elif status == "rejected":
            trace.flags = sorted({*trace.flags, REJECTED_FLAG})
            outcome.applied.append(_entry("choice", choice_id, None, status=status, uses="automatic value"))
        elif status not in DECIDED:
            continue
        elif choice_id == sources.CHOICE_ID:  # the line was calculated on it already (``_ef_source``)
            _ef_source(choice, decision, outcome, context)
        elif decision.get("value") not in {o.id for o in choice.options}:
            outcome.not_applied.append(_entry("choice", choice_id, None, status=status, reason="option_not_available",
                                              message="Not applied: that option is not available for this line."))
        elif choice_id == _thermal_ef.CHOICE_ID:
            pick = (str(decision["value"]), decision)
        elif choice_id == _thermal_ef.BASIS_CHOICE:
            basis = (str(decision["value"]), decision)
        else:  # the method: one option, the line's own
            choice.chosen_by = "reviewer"
            outcome.applied.append(_entry("choice", choice_id, None, status=status, value=decision.get("value")))
    for kind in (steam.MASS, steam.ENERGY):  # a total decided outright wins over its bills
        if kind in values:
            for input_id in [i for i in values if i.startswith(f"{kind}/")]:
                values.pop(input_id)
                _move_to_not_applied(outcome, input_id, "total_decided", "Not applied: this total is decided.")
    for input_id in sorted(values, key=lambda i: i != steam.PRESSURE):  # the pressure first: the condensate needs it
        pressure = values[steam.PRESSURE][0] if steam.PRESSURE in values else None
        why = steam.check(input_id, values[input_id][0], pressure)
        if why is not None:
            values.pop(input_id)
            _move_to_not_applied(outcome, input_id, "invalid_value", why)
    for input_id, why in steam.held({k: v[0] for k, v in values.items()}).items():
        for item in outcome.applied:
            if item["id"] == input_id:
                item["uses"] = why
    worked: dict[str, Any] | None = None
    runs: list[dict[str, Any]] = []
    if (values or pick is not None or basis is not None) and line is not None and trace.steps:
        decided: dict[str, tuple[float, Side]] = {}
        for input_id, (number, decision, record) in values.items():
            found = _find(trace, input_id)
            decided[input_id] = (number, _decided_side(found.recomputed if found is not None else None, number,
                                                       decision, record))
        option_of = (pick[0] if pick is not None else None, basis[0] if basis is not None else None)
        found_runs = _steam_runs(trace, line, context, decided, *option_of)
        if found_runs is not None:
            runs = found_runs
            whole = steam.rework(copy.copy(trace), (line, context or {}), decided, *option_of) if runs else None
            if whole is not None and whole["sum"]:  # each facility at its own share, a site left out at 0%
                line = {**line, "company_share_pct": company_share(line),
                        "consolidated_share_pct": sum(run["sum"] * run["share"] for run in runs) / whole["sum"]}
            worked = steam.rework(trace, (line, context or {}), decided, *option_of)
        mark_decidable(trace)
    elif values or pick is not None or basis is not None:
        for input_id in list(values):
            _move_to_not_applied(outcome, input_id, "could_not_apply", "Not applied: the decision could not be worked in.")
        if pick is not None:
            outcome.not_applied.append(_entry("choice", _thermal_ef.CHOICE_ID, None, status=str(pick[1].get("status")),
                                              reason="could_not_apply",
                                              message="Not applied: the decision could not be worked in."))
            pick = None
        basis = None
    for choice_id, picked in ((_thermal_ef.CHOICE_ID, pick), (_thermal_ef.BASIS_CHOICE, basis)):
        if picked is None:
            continue
        option, decision = picked
        outcome.applied.append(_entry("choice", choice_id, None, status=str(decision.get("status")),
                                      value=option, moves_totals=True, decided_by=_by(decision),
                                      decided_at=str(decision.get("at") or ""),
                                      reason_given=str(decision.get("reason") or "")))
    for input_id in rejected:
        found = _find(trace, input_id)
        if found is not None and found.recomputed is not None:
            found.recomputed.status = "rejected"  # the automatic value stands: the suggestion was rejected
    if rejected:
        trace.flags = sorted({*trace.flags, REJECTED_FLAG})
    if worked is None:
        waiting = "; ".join(b.message.split(".")[0] for b in trace.blocking) or "an input"
        for item in outcome.applied:
            if (item["id"] in values or item["id"] in (_thermal_ef.CHOICE_ID, _thermal_ef.BASIS_CHOICE)) \
                    and item.get("status") in DECIDED \
                    and "uses" not in item:
                item["uses"] = f"held: the line awaits {waiting}, so it counts as calculated"
        return trace, outcome, None
    trace.flags = sorted({*trace.flags, APPLIED_FLAG})
    assert line is not None
    rows: dict[str, dict[str, Any]] = {**worked["rows"], "steam": {**worked["summary"],
                                                                     "market": worked["market"]}}
    return trace, outcome, Figures(
        mass_t=dict(worked["mass_t"]), gas_co2e_t=dict(worked["gas_co2e_t"]), sum_co2e_t=float(worked["sum"]),
        total_co2e_t=float(worked["total"]), biogenic_co2_t=0.0, activity=float(worked["mmbtu"]),
        activity_total=float(worked["activity_total"]), rows=rows,
        row_share_pct=line["consolidated_share_pct"] if runs else None, runs=runs)


def _steam_runs(trace: LineTrace, line: dict[str, Any], context: Mapping[str, Any] | None,
                decided: dict[str, tuple[float, Side]], option: str | None, basis: str | None
                ) -> list[dict[str, Any]] | None:
    """A line of several facilities that holds bills of sites left out, worked facility by facility with the decided
    values: each one's share, masses and CO2e. Empty for any other line; None when a facility that counts cannot be
    worked yet (its heat content is awaited)."""

    found: list[tuple[dict[str, Any] | None, float]] = (context or {}).get("steam_runs") or []
    info: Mapping[str, tuple[int, float]] = (context or {}).get("row_info") or {}
    runs: list[dict[str, Any]] = []
    for run, (enthalpy, pct) in enumerate(found):
        # the other facilities' rows keep their place, which names the rows after them, and are of no kind added up
        rows = [row if info.get(f"{row['document_id']}/{row.get('candidate_id') or i}", (None,))[0] == run
                else {**row, "kind": None} for i, row in enumerate(line["step1"]["rows"])]
        one = {**line, "step1": {**line["step1"], "rows": rows}, "steam": {**line["steam"], "enthalpy": enthalpy}}
        worked = steam.rework(copy.copy(trace), (one, dict(context or {})), decided, option, basis)
        if worked is None:
            if pct:
                return None
            nothing = dict.fromkeys(steam.GASES, 0.0)
            runs.append({"share": pct, "mass_t": nothing, "sum": 0.0, "market_mass_t": nothing, "option": None})
            continue
        market = worked["market"]
        runs.append({"share": pct, "mass_t": dict(worked["mass_t"]), "sum": float(worked["sum"]),
                     "market_mass_t": dict(market["mass_t"] if market else worked["mass_t"]),
                     "option": worked["summary"]["option"]})
    return runs


def _operator_decision(trace: LineTrace, input_id: str, decision: Mapping[str, Any], record: Mapping[str, Any],
                       panel: str, multi_run: bool, operators: dict[str, tuple[str, Mapping[str, Any], Mapping[str, Any]]],
                       outcome: Outcome) -> None:
    """PRO-112: a reviewer's + or − on one Step 1 record (``activity.total/<row>``, stationary panel). Read in like a
    value: the record then counts as ``+size`` or ``−size``, the total and everything after it follow."""

    status = str(decision.get("status"))
    if status not in DECIDED:
        return  # pending (a revert back to the default) or a rejection: the record keeps its own sign
    entry = {"target": "input", "id": input_id, "side": OPERATOR_SIDE, "status": status}
    base, _, row_id = input_id.partition("/")
    if panel != "stationary" or base != "activity.total" or not row_id:
        outcome.not_applied.append({**entry, "reason": "set_elsewhere", "message": (
            "Not applied: the operator of a Step 1 record can be switched on the stationary combustion panel only.")})
        return
    row = _find(trace, input_id)
    if row is None:
        outcome.not_applied.append({**entry, "reason": "not_on_this_line",
                                    "message": "This input is no longer part of the line's working."})
        return
    if multi_run:
        outcome.not_applied.append({**entry, "reason": "line_mixes_runs", "message": (
            "Not applied: this line mixes fuels or units. Move the other records to their own line first.")})
        return
    sign = operator_of(decision.get("value"))
    if sign is None:
        outcome.not_applied.append({**entry, "reason": "invalid_value",
                                    "message": "Not applied: the operator is + or −."})
        return
    operators[row_id] = (sign, decision, record)
    outcome.applied.append({**entry, "value": sign, "decided_by": _by(decision),
                            "decided_at": str(decision.get("at") or ""),
                            "reason_given": str(decision.get("reason") or "")})


def _move_to_not_applied(outcome: Outcome, input_id: str, reason: str, message: str, side: str | None = None) -> None:
    for item in list(outcome.applied):
        if item["id"] == input_id and (item.get("side") == OPERATOR_SIDE) == (side == OPERATOR_SIDE):
            outcome.applied.remove(item)
            outcome.not_applied.append({**{k: v for k, v in item.items() if k != "value"}, "reason": reason,
                                        "message": message})


def _basis(decision: Mapping[str, Any]) -> dict[str, Any] | None:
    """The stored context of a decision (``calc_line_review.basis_of``), or None for one made before it was kept."""

    raw = decision.get("basis")
    if not isinstance(raw, str):
        return None
    try:
        found = json.loads(raw)
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def _same(a: Any, b: Any) -> bool:
    a, b = (None if isinstance(v, float) and v != v else v for v in (a, b))  # unknown (NaN: nothing accepted) is unknown
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) \
            and not isinstance(b, bool):
        return math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=1e-12)
    return bool(a == b)


def _set_not_known(found: Any, decision: Mapping[str, Any]) -> bool:
    """A component GWP typed while the set held none for it: nothing but the recorded set says which set it is a value
    of, so it is used only under that one."""

    then = _basis(decision)
    if then is None or then.get("value") is not None or not str(found.id).startswith(fugitive.COMPONENT_GWP):
        return False
    now = re.search(r"\((AR\d), ", str(found.label))
    return now is not None and then.get("gwp_set") != now.group(1)


def _gwp_set(figure: Mapping[str, Any]) -> str | None:
    """The GWP set an automatic GWP was read from ("IPCC AR6"), as its citation names it."""

    found = re.search(r"\bAR\d\b", str(figure.get("source") or ""))
    return f"IPCC {found.group()}" if found else None


def _gwp_moved(then: Mapping[str, Any], now: Mapping[str, Any]) -> str:
    """Why a GWP typed on a line is not used any more: which set changed, never "the value changed" (CO₂ is 1 in
    every set)."""

    before, after = _gwp_set(then), _gwp_set(now)
    if before and after and before != after:
        what = f"the GWP set changed from {before} to {after} after this GWP was entered"
    elif after and not before:
        what = f"the GWP set {after} was accepted after this GWP was entered"
    else:
        what = "the GWP set changed after this GWP was entered"
    return f"Not applied: {what}, so the set's own GWP is used. Enter it again to use it."


def _stale(trace: LineTrace, found: Any, decision: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """(what the decision replaced, what is automatic now) when they differ, else None."""

    then = _basis(decision)
    if then is None:
        return None
    side = found.recomputed
    # A component GWP typed while the set held none for it: the set's value arriving later does not discard it.
    if str(getattr(found, "id", "")).startswith(fugitive.COMPONENT_GWP) and then.get("value") is None:
        return None
    grid = trace.inputs.get("grid_region")
    now = {"value": side.value if side else None, "unit": side.unit if side else None,
           "source": (side.source.citation[:200] if side and side.source and side.source.citation else None),
           "grid_region": grid.recomputed.value if grid is not None and grid.recomputed is not None else None}
    # A fuel economy is a rate: its automatic value is the line's distance over its fuel, so a new fuel record moves
    # the distance (fuel x the decided rate) instead of making the decision stale. What it was decided for is the
    # vehicle group's type, fuel type and model year (the source citation): a change of any of them makes it stale.
    keys = ("unit", "source") if getattr(found, "id", None) == mobile.FUEL_ECONOMY else tuple(now)
    if all(_same(then.get(k), now[k]) for k in keys):
        return None
    return {k: then.get(k) for k in keys}, {k: now[k] for k in keys}


def _equation_overrides(trace: LineTrace, values: dict[str, Any], outcome: Outcome) -> None:
    """A factor decided for a gas that a chosen equation works another way is not used: that equation has no such
    factor (Eq. 2 and Eq. 3 do not take the per-unit one). Reported, never half applied."""

    for gas in ("CO2", "CH4", "N2O"):  # the per-energy factor is Eq. 2's: any other equation does not take it
        route = outcome.routes.get(f"equation:{gas}")
        input_id = f"ef2.{gas}"
        if input_id in values and (route is None or route[1] != stationary.EQ2):
            values.pop(input_id)
            used = stationary.EQUATION[route[1]][0] if route is not None else "Eq. 1"
            for item in list(outcome.applied):
                if item["id"] == input_id:
                    outcome.applied.remove(item)
                    outcome.not_applied.append({**{k: v for k, v in item.items() if k != "value"},
                                                "reason": "equation_not_used",
                                                "message": f"Not applied: this gas is worked by {used}, which does "
                                                           "not use this emission factor. Choose Eq. 2 for the gas "
                                                           "first."})
    for choice_id, (_, option) in outcome.routes.items():
        input_id = f"ef.{choice_id.split(':', 1)[1]}"
        if input_id in values:
            values.pop(input_id)
            for item in list(outcome.applied):
                if item["id"] == input_id:
                    outcome.applied.remove(item)
                    outcome.not_applied.append({**{k: v for k, v in item.items() if k != "value"},
                                                "reason": "equation_not_used",
                                                "message": f"Not applied: this gas is worked by "
                                                           f"{stationary.EQUATION[option][0]}, which does not use "
                                                           "this emission factor."})


def _ef_source(choice: Choice, decision: Mapping[str, Any], outcome: Outcome, context: dict[str, Any] | None) -> None:
    """A line's emission factor source choice (BE-11e). The line was already calculated on the source (its figures,
    its category and its totals: ``recalculation_lines``), so nothing is worked again here: the pick is shown as the
    line's choice, with what it moved. A choice to follow the scope (or an old pick with no reason, which is the same)
    leaves the line on its scope's source. A source with no factor for the line is never used: it is reported, and
    the line stays without a number for the reviewer to pick again."""

    status = str(decision.get("status"))
    picked = decision.get("value")
    info = (context or {}).get("ef_source") or {}
    if not line_gwp.is_pick(decision):
        outcome.applied.append(_entry("choice", choice.id, None, status=status, value=sources.FOLLOW_SCOPE,
                                      decided_by=_by(decision), decided_at=str(decision.get("at") or ""),
                                      uses="the line follows its scope's emission factor source"))
        return
    option = next((o for o in choice.options if o.id == picked), None)
    if option is not None and info.get("effective") == picked:  # the line is held on it, usable or not
        choice.chosen, choice.chosen_by = str(picked), "reviewer"
    if option is None or not option.available:
        outcome.not_applied.append(_entry("choice", choice.id, None, status=status, reason="option_not_available",
                                          message=("Not applied: " + (option.why_unavailable or "that source has no factor "
                                                                      "for this line.").rstrip(".") + ".")
                                          if option is not None else
                                          "Not applied: that option is not available for this line."))
        return
    if info.get("message") and info.get("effective") != picked:
        outcome.not_applied.append(_entry("choice", choice.id, None, status=status, reason="option_not_available",
                                          message=f"Not applied: {info['message']}"))
        return
    if info.get("effective") != picked:  # the line was not calculated on it: never claim a number it did not use
        outcome.not_applied.append(_entry("choice", choice.id, None, status=status, reason="no_route_for_option",
                                          message="Not applied: this source could not be used for the line."))
        return
    outcome.applied.append(_entry("choice", choice.id, None, status=status, value=picked,
                                  decided_by=_by(decision), decided_at=str(decision.get("at") or ""),
                                  reason_given=str(decision.get("reason") or ""),
                                  uses=f"every gas of this line is calculated on {sources.label_of(str(picked))}"))


def _gwp_set_pick(choice: Choice, decision: Mapping[str, Any], outcome: Outcome, context: dict[str, Any] | None) -> None:
    """A line's own GWP set (``line_gwp``): its figures were worked on it already (``recalculation_lines``), so the pick
    is shown as the line's choice, or said to be unused where the line was not."""

    status, picked = str(decision.get("status")), decision.get("value")
    if not line_gwp.is_pick(decision):
        outcome.applied.append(_entry("choice", choice.id, None, status=status, value=line_gwp.FOLLOW_SCOPE,
                                      decided_by=_by(decision), decided_at=str(decision.get("at") or ""),
                                      uses="the line follows the GWP set accepted on Methodology review"))
        return
    option = next((o for o in choice.options if o.id == picked), None)
    if option is None or not option.available or ((context or {}).get("gwp_set") or {}).get("effective") != picked:
        why = (option.why_unavailable if option is not None else None) or "that option is not available for this line."
        outcome.not_applied.append(_entry("choice", choice.id, None, status=status, reason="option_not_available",
                                          message=f"Not applied: {why}"))
        return
    choice.chosen, choice.chosen_by = str(picked), "reviewer"
    outcome.applied.append(_entry("choice", choice.id, None, status=status, value=picked,
                                  decided_by=_by(decision), decided_at=str(decision.get("at") or ""),
                                  reason_given=str(decision.get("reason") or ""),
                                  uses=f"every gas of this line is calculated on {line_gwp.label_of(str(picked))}"))


def _choice(trace: LineTrace, choice_id: str, decision: Mapping[str, Any], outcome: Outcome, panel: str = "",
            site: Mapping[str, float] | None = None, context: dict[str, Any] | None = None) -> str | None:
    """Records a choice's decision; returns the option a grid-region choice picked other than the line's own (the
    caller works the line on it), else None."""

    choice: Choice | None = next((c for c in trace.choices if c.id == choice_id), None)
    status = str(decision.get("status"))
    if choice is None:
        outcome.not_applied.append(_entry("choice", choice_id, None, status=status, reason="not_on_this_line",
                                          message="This choice is no longer part of the line's working."))
        return None
    if status == "rejected":
        trace.flags = sorted({*trace.flags, REJECTED_FLAG})
        outcome.applied.append(_entry("choice", choice_id, None, status=status, uses="automatic value"))
        return None
    if status not in DECIDED:
        return None
    if choice_id == sources.CHOICE_ID:  # its own rules: the pick is not stale by default
        _ef_source(choice, decision, outcome, context)
        return None
    if choice_id == line_gwp.CHOICE_ID:  # as the source: the line was worked on it already
        _gwp_set_pick(choice, decision, outcome, context)
        return None
    then = _basis(decision)
    # an equation a reviewer chose stands whatever the line's default (the company's) becomes: it is not stale
    explicit_equation = panel == "stationary" and choice_id.startswith("equation:")
    if not explicit_equation and then is not None and "chosen" in then and then["chosen"] != (
            choice.chosen if choice.chosen_by in ("default", "company") else None):
        outcome.not_applied.append(_entry("choice", choice_id, None, status=status, reason="stale",
                                          automatic_then=then["chosen"], automatic_now=choice.chosen,
                                          message="Not applied: the line's automatic method changed after this "
                                                  "decision. Decide again."))
        return None
    picked = decision.get("value")
    option = next((o for o in choice.options if o.id == picked), None)
    if option is None or not option.available:
        outcome.not_applied.append(_entry("choice", choice_id, None, status=status, reason="option_not_available",
                                          message="Not applied: that option is not available for this line."))
        return None
    if panel == "fugitive" and choice_id in ("method", fugitive.EQUIPMENT_CHOICE) and option.id != choice.chosen:
        outcome.routes[choice_id] = (choice.chosen or "", option.id)  # worked by ``fugitive.rework`` (``_fugitive``)
        choice.chosen = option.id
    elif option.id != choice.chosen and choice_id == electricity.REGION_CHOICE and panel == "electricity":
        return option.id  # another subregion of the facility's ZIP code: worked as its factors (``_region_values``)
        return None
    if option.id != choice.chosen:  # a route is worked only where one is built: never a number from one that is not
        gas = choice_id.split(":", 1)[1] if choice_id.startswith("equation:") else ""
        refusal: str | None = "Not applied: Sustentra cannot calculate this option yet."
        if panel == "stationary" and gas:  # the calculator's own equation is Eq. 1; the company's default may differ
            refusal = None if option.id == stationary.EQ1 else stationary.route_refusal(trace, gas, option.id, site or {})
        elif panel == "stationary" and choice.chosen == stationary.EQ1:
            refusal = stationary.route_refusal(trace, gas, option.id, site or {})
        if refusal is not None:
            outcome.not_applied.append(_entry("choice", choice_id, None, status=status, reason="no_route_for_option",
                                              message=refusal))
            return None
        if panel == "stationary" and gas and option.id == stationary.EQ1:
            outcome.routes.pop(choice_id, None)  # back on the calculator's own equation, over the company's default
        else:
            outcome.routes[choice_id] = (stationary.EQ1 if panel == "stationary" and gas else choice.chosen or "", option.id)
        choice.chosen = option.id
    choice.chosen_by = "reviewer"
    outcome.applied.append(_entry("choice", choice_id, None, status=status, value=option.id))
    return None


RECONFIRM = "needs_reconfirm"
EQ2_TYPICAL_HHV = "eq2_typical_hhv"  # in the basis of a pick made once Eq. 2 could use the typical heat content


def _pick_refused(trace: LineTrace, choice_id: str, decision: Mapping[str, Any], site: Mapping[str, float]) -> bool:
    """An equation pick the line cannot be worked on (``_choice`` says why): the gas keeps its default."""

    if not choice_id.startswith("equation:") or str(decision.get("status")) == "rejected":
        return False
    picked = decision.get("value")
    option = next((o for c in trace.choices if c.id == choice_id for o in c.options if o.id == picked), None)
    gas = choice_id.split(":", 1)[1]
    return option is None or not option.available or (
        option.id != stationary.EQ1 and stationary.route_refusal(trace, gas, option.id, site) is not None)


def _eq2_not_standing(trace: LineTrace, choice_id: str, decision: Mapping[str, Any], outcome: Outcome,
                      site: Mapping[str, float], context: dict[str, Any] | None, bill_lost: bool) -> bool:
    """True (and reported) when a reviewer's Eq. 2 pick must not be worked with a heat content it was not made for.

    * ``needs_reconfirm``: the pick was saved before Eq. 2 could use the source's typical heat content (it was refused
      then, so the line stayed on Eq. 1), and no heat content is decided for the line. It stays unapplied until the
      reviewer chooses it again (a new pick carries ``EQ2_TYPICAL_HHV`` in its basis).
    * ``stale``: the pick relied on the bills' heat content (``hhv_source`` = bill) and that is no longer accepted."""

    if not choice_id.startswith("equation:") or decision.get("value") != stationary.EQ2 \
            or str(decision.get("status")) not in DECIDED or "hhv" in ((context or {}).get("decided") or ()):
        return False
    then = _basis(decision) or {}
    if bill_lost:
        outcome.not_applied.append(_entry(
            "choice", choice_id, None, status=str(decision.get("status")), reason="stale",
            message="Not applied: the bills' heat content this choice relied on is no longer accepted. Decide again."))
        return True
    if not then.get(EQ2_TYPICAL_HHV):
        outcome.not_applied.append(_entry(
            "choice", choice_id, None, status=str(decision.get("status")), reason=RECONFIRM,
            message="Not applied: Eq. 2 was chosen before it could use a heat content the line has not decided (the "
                    "emission factor source's typical one, or the bills'). Choose it again to confirm."))
        return True
    return False


def _hhv_source(trace: LineTrace, decision: Mapping[str, Any], outcome: Outcome) -> bool:
    """A stationary line's heat content source choice (BE-15f): the bills' accepted heat contents, or the emission factor
    source's typical one. It moves a number only for a gas worked on Eq. 2, and never switches a line to Eq. 2."""

    choice = next((c for c in trace.choices if c.id == stationary.hhv_source.CHOICE_ID), None)
    status = str(decision.get("status"))
    if choice is None:
        outcome.not_applied.append(_entry("choice", stationary.hhv_source.CHOICE_ID, None, status=status,
                                          reason="not_on_this_line",
                                          message="This choice is no longer part of the line's working."))
        return status in DECIDED and decision.get("value") == stationary.hhv_source.BILL
    if status == "rejected":
        trace.flags = sorted({*trace.flags, REJECTED_FLAG})
        outcome.applied.append(_entry("choice", choice.id, None, status=status, uses="automatic value"))
        return False
    if status not in DECIDED:
        return False
    option = next((o for o in choice.options if o.id == decision.get("value")), None)
    if option is None or not option.available:
        outcome.not_applied.append(_entry(
            "choice", choice.id, None, status=status, reason="option_not_available",
            message="Not applied: " + (option.why_unavailable.rstrip(".") + "." if option is not None
                                       and option.why_unavailable else "that option is not available for this line.")))
        return decision.get("value") == stationary.hhv_source.BILL
    choice.chosen, choice.chosen_by = option.id, "reviewer"
    outcome.applied.append(_entry("choice", choice.id, None, status=status, value=option.id, decided_by=_by(decision),
                                  decided_at=str(decision.get("at") or ""),
                                  reason_given=str(decision.get("reason") or "")))
    return False


def _region_values(trace: LineTrace, pick: tuple[str, Mapping[str, Any], Mapping[str, Any]],
                   values: dict[str, tuple[float, Mapping[str, Any], Mapping[str, Any]]], outcome: Outcome,
                   ref: Any = None) -> dict[str, Any]:
    """The picked subregion's three factors, decided as the line's emission factors (one the reviewer decided
    separately wins), from the reference the engine ran on (``ref``; the default one when none is given). Returns the factors by gas, or {} when the line cannot be worked on them (reported)."""

    code, decision, _ = pick
    status = str(decision.get("status"))

    def refused(reason: str, message: str) -> dict[str, Any]:
        outcome.not_applied.append(_entry("choice", electricity.REGION_CHOICE, None, status=status, reason=reason,
                                          message=message))
        return {}

    if trace.state == "blocked" or not trace.steps:
        return refused("line_has_no_working", "Not applied: this line has no working to calculate from.")
    try:
        factors = (ref or default_emission_factor_reference()).electricity(code)
    except LookupError:
        return refused("option_not_available", "Not applied: that option is not available for this line.")
    found: dict[str, Any] = {}
    for gas in electricity.GASES:
        item = trace.inputs.get(f"ef.{gas}")
        number = _number(factors[gas].value)
        if item is None or item.recomputed is None or number is None:
            return refused("no_route_for_option", "Not applied: Sustentra cannot calculate this option yet.")
        if normalise_unit(factors[gas].unit) != normalise_unit(str(item.recomputed.unit)):
            return refused("unit_mismatch", "Not applied: the subregion's factors are in another unit than the line's.")
        found[gas] = factors[gas]
    for gas in electricity.GASES:
        values.setdefault(f"ef.{gas}", (_number(found[gas].value) or 0.0, decision, pick[2]))
    outcome.applied.append(_entry("choice", electricity.REGION_CHOICE, None, status=status, value=code,
                                  moves_totals=True, decided_by=_by(decision),
                                  decided_at=str(decision.get("at") or ""),
                                  reason_given=str(decision.get("reason") or "")))
    return found


def _region_worked(trace: LineTrace, pick: tuple[str, Mapping[str, Any], Mapping[str, Any]],
                   factors: Mapping[str, Any], values: Mapping[str, tuple[float, Mapping[str, Any], Mapping[str, Any]]]
                   ) -> None:
    """After the rework: the factors the subregion gave say where they come from (the table, not "entered"), and the
    region input, its block and the choice say which subregion the line used."""

    code, decision, record = pick
    for gas, factor in factors.items():
        item = trace.inputs[f"ef.{gas}"]
        if values[f"ef.{gas}"][1] is decision and item.recomputed is not None:  # not decided on its own
            item.recomputed = Side(factor.value, item.recomputed.unit, "reference", reference_source(factor.source))
    choice = next((c for c in trace.choices if c.id == electricity.REGION_CHOICE), None)
    if choice is not None:
        choice.chosen, choice.chosen_by = code, "reviewer"
    electricity.decided_region(trace, code, Side(code, None, "edited" if decision.get("status") == "edited"
                                                 else "accepted", _source(decision, record)))


def _find(trace: LineTrace, input_id: str) -> Any:
    """The input (or its row) the id names, or None."""

    if input_id in trace.inputs:
        return trace.inputs[input_id]
    base, _, row_id = input_id.partition("/")
    item = trace.inputs.get(base)
    if item is None or not row_id:
        return None
    return next((r for r in item.rows or [] if r.id == row_id), None)


def _f(value: Any) -> float:
    """An operand's value as a float: every value the rework reads is a number (the builder checked it)."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ops.TraceError(f"not a number: {value!r}")
    return float(value)


def _fresh(operand: Operand, value: float | str | None) -> Operand:
    return Operand(column=operand.column, value=value, unit=operand.unit, input_id=operand.input_id,
                   step_ref=operand.step_ref)


def _redo(op: Operation, values: list[float | str | None]) -> Operation:
    """The operation evaluated again with each term's value replaced (in order)."""

    terms = [Term(t.op, _fresh(t.operand, v)) for t, v in zip(op.terms, values, strict=True)]
    return ops.make_operation(terms, op.result.column, op.result.unit, input_id=op.result.input_id)


def _set(block: TraceBlock, op: Operation) -> None:
    block.recomputed = op
    if block.company is not None:
        _annotate(op, block.company)


# --- a shared line that holds bills of sites left out ----------------------------------------------------------------
# Their rows stay in the line's totals at 0%, so a share a reviewer types for the line is of the bills the line counts:
# the share the line takes is that, times the part of the total those bills are. A total typed for the line is not
# applied: it may be of every bill or of the counted ones.
def _adds_up_bills(target_id: str, panel: str) -> bool:
    """An input that is the total of the line's bills, whole or of one part (never one bill's own value)."""

    totals = {"fugitive": fugitive.TERMS, "steam": (steam.MASS, steam.ENERGY)}.get(panel, ("activity.total",))
    return "/" not in target_id and target_id.split("#", 1)[0] in totals


def _left_rows(context: Mapping[str, Any] | None) -> set[str]:
    info = (context or {}).get("row_info") or {}
    return set((context or {}).get("left_rows") or ()) & set(info)


def _kept_pct(amounts: Mapping[str, float], context: Mapping[str, Any] | None) -> float | None:
    """The share of the bills the line counts, from their rows as found."""

    info, left = (context or {}).get("row_info") or {}, _left_rows(context)
    kept = [(amount, info[row][1]) for row, amount in amounts.items() if row in info and row not in left]
    if len({pct for _, pct in kept}) == 1:
        return kept[0][1]
    total = sum(amount for amount, _ in kept)
    return sum(amount * pct for amount, pct in kept) / total if total else None


def _signed_rows(trace: LineTrace) -> dict[str, float]:
    """Step 1's rows as the line's working holds them, each with its sign."""

    rows = trace.inputs["activity.total"].rows or []
    block = next((b for s in trace.steps for b in s.blocks if b.id == "activity"), None)
    if block is None or block.recomputed is None or len(block.recomputed.terms) != len(rows):
        return {}
    return {row.id: -_f(t.operand.value) if t.op == "−" else _f(t.operand.value)
            for row, t in zip(rows, block.recomputed.terms, strict=True)}


def _decided_side(side: Side | None, value: float, decision: Mapping[str, Any], record: Mapping[str, Any]) -> Side:
    unit = side.unit if side is not None else None
    return Side(value, unit, "edited" if decision.get("status") == "edited" else "accepted",
                _source(decision, record))


def _rework(trace: LineTrace, values: Mapping[str, tuple[float, Mapping[str, Any], Mapping[str, Any]]],
            panel: str, routes: Mapping[str, tuple[str, str]] | None = None, site: Mapping[str, float] | None = None,
            context: dict[str, Any] | None = None,
            operators: Mapping[str, tuple[str, Mapping[str, Any], Mapping[str, Any]]] | None = None) -> Figures:
    """Steps 1 to 4 and the results worked again, in order, with the decided values. Units never change: every
    operand keeps its unit and ``make_operation`` re-checks them."""

    blocks = {b.id: b for s in trace.steps for b in s.blocks}
    activity_input = trace.inputs["activity.total"]
    row_info: Mapping[str, tuple[int, float]] = (context or {}).get("row_info") or {}
    several_grids = panel == "electricity" and len({run for run, _ in row_info.values()}) > 1
    run_total: dict[int, float] = {}  # PRO-97: each run's Step 1 total, its share-weighted total and what changed
    run_weighted: dict[int, float] = {}
    run_change: dict[int, float] = {}
    fuel_driven: set[str] = set((context or {}).get("fuel_driven") or ()) if panel == "mobile" else set()
    # PRO-97: a lone Setup non-road group used all of the fuel; what other lines' decisions added to it (gallons)
    other_fuel: float | None = (context or {}).get("other_fuel") if panel == "mobile" else None
    driven_change = 0.0  # PRO-97: what the reviewer's records added to the non-road fuel

    left = _left_rows(context)
    found_rows = _signed_rows(trace) if left else {}
    rows_now = dict(found_rows)

    # Step 1: the activity total, decided outright or as the sum of its rows (each decided or as found)
    activity_block = blocks["activity"]
    conversion_block = blocks["conversion"]
    assert conversion_block.recomputed is not None
    old_activity = _f(conversion_block.recomputed.terms[0].operand.value)
    old_converted = _f(conversion_block.recomputed.result.value)
    old_factor = _f(conversion_block.recomputed.terms[1].operand.value)
    if "activity.total" in values:
        total, decision, record = values["activity.total"]
        unit = activity_input.recomputed.unit if activity_input.recomputed else None
        op = Operation([Term(None, Operand("activity", total, unit, input_id="activity.total"))],
                       Operand("activity", total, unit, input_id="activity.total"))
        if activity_block.recomputed is not None or activity_block.company is not None:
            _set(activity_block, op)
        activity_input.recomputed = _decided_side(activity_input.recomputed, total, decision, record)
    else:
        rows = activity_input.rows or []
        total = old_activity
        switched = operators or {}
        if activity_block.recomputed is not None and any(
                f"activity.total/{r.id}" in values or r.id in switched for r in rows):
            parts_signed: list[float] = []
            for row, term in zip(rows, activity_block.recomputed.terms, strict=True):
                found = values.get(f"activity.total/{row.id}")
                if found is not None:
                    row.recomputed = _decided_side(row.recomputed, found[0], found[1], found[2])
                    row.operator = "−" if found[0] < 0 else None
                    signed = found[0]
                else:  # as found: a "−" term holds the size of a negative record
                    size = _f(term.operand.value)
                    signed = -size if term.op == "−" else size
                chosen_sign = switched.get(row.id)
                if chosen_sign is not None:  # PRO-112: the reviewer's + or −: the record counts at its size, so signed
                    signed = -abs(signed) if chosen_sign[0] == MINUS else abs(signed)
                    row.operator = chosen_sign[0]
                parts_signed.append(signed)
                if row.id in rows_now:
                    rows_now[row.id] = signed
                if row.id in fuel_driven:
                    driven_change += signed - (-_f(term.operand.value) if term.op == "−" else _f(term.operand.value))
                if row.id in row_info:
                    run, pct = row_info[row.id]
                    before = -_f(term.operand.value) if term.op == "−" else _f(term.operand.value)
                    run_total[run] = run_total.get(run, 0.0) + signed
                    run_weighted[run] = run_weighted.get(run, 0.0) + signed * pct
                    run_change[run] = run_change.get(run, 0.0) + signed - before
            op = signed_sum(parts_signed, activity_block.recomputed.result.unit or "")
            _set(activity_block, op)
            total = _f(op.result.value)
            if activity_input.recomputed is not None:
                activity_input.recomputed = replace(activity_input.recomputed, value=total)
    if activity_input.company is not None and activity_input.recomputed is not None and ops.same_unit(
            activity_input.recomputed.unit, activity_input.company.unit):
        d = ops.difference(total, _f(activity_input.company.value), activity_input.recomputed.unit,
                           activity_input.company.unit)
        activity_input.difference, activity_input.differs = d, ops.differs(d, total)

    # Step 2: the conversion
    factor = values.get("unit_conversion")
    if factor is not None and "unit_conversion" in trace.inputs:  # PRO-114: Step 2's factor, decided for the line
        trace.inputs["unit_conversion"].recomputed = _decided_side(trace.inputs["unit_conversion"].recomputed, *factor)
    conversion = _redo(conversion_block.recomputed, [
        total, factor[0] if factor is not None else conversion_block.recomputed.terms[1].operand.value])
    _set(conversion_block, conversion)
    converted = _f(conversion.result.value)

    distance = values.get("distance")
    if panel == "mobile":  # a decided fuel economy gives the distance, and Step 2's distance block follows
        distance = mobile.work_distance(trace, values, converted, _decided_side)
    elif distance is not None and "distance" in trace.inputs:
        trace.inputs["distance"].recomputed = _decided_side(trace.inputs["distance"].recomputed, *distance)

    # Steps 3 and 4: per gas
    mass: dict[str, float] = {}
    co2e: dict[str, float] = {}
    biogenic = 0.0
    rows_out: dict[str, dict[str, Any]] = {}
    follows_vehicle_group = False
    emission_ids = [b.id for b in blocks.values() if b.id.startswith("emissions.")]
    for block_id in emission_ids:
        gas = block_id.split(".", 1)[1]
        run = 0
        if several_grids:  # "emissions.CO2#2": the second facility's CO2
            run = int(gas.partition("#")[2] or 1) - 1
        block = blocks[block_id]
        assert block.recomputed is not None
        first, ef_term, conv_term = (t.operand for t in block.recomputed.terms)
        activity_value: float | str | None = first.value
        route = (routes or {}).get(f"equation:{gas}")
        if several_grids:
            activity_value = _f(first.value) + run_change.get(run, 0.0) * _f(conversion_block.recomputed.terms[1].operand.value)
        elif first.input_id == "distance":  # on-road CH4 and N2O: Eq. 4
            activity_value = distance[0] if distance is not None else first.value
        elif gas != "CO2" and other_fuel is not None and first.unit == "gal":
            # PRO-97: the group's total gallons, moved by what changed on this line and on the fuel's other lines
            activity_value = _f(first.value) + (converted - old_converted) + other_fuel
        elif gas != "CO2" and fuel_driven and first.unit == "gal":
            # PRO-97: non-road CH4 and N2O (Eq. 5) follow their records' fuel; a total typed for the line scales them
            was, now = old_factor, factor[0] if factor is not None else old_factor
            if "activity.total" in values:
                activity_value = _f(first.value) * (converted / old_converted if old_converted else 1.0)
            else:
                activity_value = (_f(first.value) + driven_change * was) * (now / was if was else 1.0)
        elif first.step_ref == "conversion":
            follows = (panel != "mobile" or gas == "CO2") and math.isclose(
                _f(first.value), old_converted, rel_tol=1e-9, abs_tol=1e-12)
            if follows:
                activity_value = converted
            elif not math.isclose(converted, old_converted, rel_tol=1e-12, abs_tol=0.0):
                follows_vehicle_group = True  # a non-road group's CH4 and N2O follow the group's own fuel
        ef = values.get(f"ef.{gas}")
        if ef is not None:
            item = trace.inputs[f"ef.{gas}"]
            item.recomputed = _decided_side(item.recomputed, *ef)
        extra: dict[str, Any] = {}
        ef2 = values.get(f"ef2.{gas}")
        if ef2 is not None and route is not None and f"ef2.{gas}" in trace.inputs:  # PRO-114: Eq. 2's own factor
            item2 = trace.inputs[f"ef2.{gas}"]
            item2.recomputed = _decided_side(item2.recomputed, *ef2)
        if route is not None:  # a chosen Eq. 2 or Eq. 3 (stationary): the gas worked on that equation
            made = stationary.worked(trace, gas, route[1], converted, site or {}, context)
            emitted, block.columns, extra = made.operation, made.columns, made.row
        else:
            emitted = _redo(block.recomputed, [activity_value, ef[0] if ef else ef_term.value, conv_term.value])
        _set(block, emitted)
        mass_t = _f(emitted.result.value)
        gwp_block = blocks.get(f"gwp.{gas}")
        gwp = values.get(f"gwp.{gas}")
        if gwp_block is not None and gwp_block.recomputed is not None:
            if gwp is not None:  # PRO-114: a GWP entered on the line is used whatever the engagement's set gives
                gwp_input = trace.inputs[f"gwp.{gas}"]
                gwp_input.recomputed = _decided_side(gwp_input.recomputed, *gwp)
            worked = _redo(gwp_block.recomputed, [
                mass_t, gwp[0] if gwp is not None else gwp_block.recomputed.terms[1].operand.value])
            _set(gwp_block, worked)
            co2e[gas] = _f(worked.result.value)
            mass[gas] = mass_t
        else:  # biogenic CO2: shown, reported apart, counted 0
            biogenic += mass_t
            mass[gas], co2e[gas] = 0.0, 0.0
        rows_out[gas] = {"activity": _f(activity_value), "ef": _f(ef[0] if ef else ef_term.value), "mass_t": mass_t,
                         "co2e_t": co2e[gas]}
        if gwp is not None:
            rows_out[gas]["gwp"] = gwp[0]
        if extra:  # the legacy Step 3 row of a routed gas: its own activity, factor and units
            rows_out[gas] = {**rows_out[gas], **extra, "mass_t": mass_t}
    if follows_vehicle_group:
        trace.flags = sorted({*trace.flags, GROUP_FUEL_FLAG})

    # Results
    sum_block, total_block = blocks["results.sum"], blocks["results.total"]
    # PRO-97: a Setup group's line with no record of its own shows no sum or total; its figures follow the group's fuel
    no_rows = sum_block.recomputed is None and other_fuel is not None
    if not no_rows:
        assert sum_block.recomputed is not None and total_block.recomputed is not None
        summed = _redo(sum_block.recomputed, [
            co2e[t.operand.step_ref.split(".", 1)[1]] if t.operand.step_ref and t.operand.step_ref.startswith("gwp.")
            else t.operand.value for t in sum_block.recomputed.terms])
        _set(sum_block, summed)
    share_value: Any
    if no_rows:
        own_share = trace.inputs.get("share")
        share_value = _f(own_share.recomputed.value) / 100.0 if own_share is not None and own_share.recomputed else 1.0
    else:
        assert total_block.recomputed is not None
        share_value = total_block.recomputed.terms[1].operand.value
    run_pct = {run: run_weighted[run] / total_of if total_of else 100.0 for run, total_of in run_total.items()}
    row_share: float | None = None
    if run_change and len({pct for _, pct in row_info.values()}) > 1:  # the changed records move the line's share
        by_run = {run: sum(v for k, v in co2e.items() if (int(k.partition("#")[2] or 1) - 1 if several_grids else 0)
                           == run) for run in run_pct}
        whole = sum(by_run.values())
        row_share = sum(by_run[r] * run_pct[r] for r in run_pct) / whole if len(run_pct) > 1 and whole else \
            next(iter(run_pct.values()))
        share_value = row_share / 100.0
        share_input = trace.inputs.get("share")
        if share_input is not None and share_input.recomputed is not None:
            share_input.recomputed = replace(share_input.recomputed, value=row_share)
    share = values.get("share")
    share_pct = None
    if share is not None:  # PRO-114: the consolidated share entered on the line, in percent as its input is
        trace.inputs["share"].recomputed = _decided_side(trace.inputs["share"].recomputed, *share)
        share_value, row_share, share_pct = share[0] / 100.0, None, share[0]
        run_pct = dict.fromkeys(run_pct, share[0])
    whole = sum(rows_now.values())
    if share is not None and left and whole and _kept_pct(found_rows, context) is not None:
        share_pct = share[0] * (1.0 - sum(rows_now[r] for r in left if r in rows_now) / whole)
        share_value = share_pct / 100.0
    runs_out: list[dict[str, Any]] = []
    if several_grids:
        for run in sorted(run_pct):
            mine = {k.partition("#")[0]: v for k, v in mass.items() if int(k.partition("#")[2] or 1) - 1 == run}
            first_row = next(v for k, v in rows_out.items() if int(k.partition("#")[2] or 1) - 1 == run)
            runs_out.append({"mass_t": mine, "mwh": first_row["activity"], "share": run_pct[run]})
        mass = {g: sum(v for k, v in mass.items() if k.partition("#")[0] == g) for g in {k.partition("#")[0]
                                                                                       for k in mass}}
        co2e = {g: sum(v for k, v in co2e.items() if k.partition("#")[0] == g) for g in {k.partition("#")[0]
                                                                                       for k in co2e}}
    if no_rows:
        sum_co2e = sum(co2e.values())
        line_total = sum_co2e * _f(share_value)
    else:
        assert total_block.recomputed is not None
        scaled = _redo(total_block.recomputed, [summed.result.value, share_value])
        _set(total_block, scaled)
        sum_co2e, line_total = _f(summed.result.value), _f(scaled.result.value)
    company = trace.result.company
    trace.result = TraceResult(trace.result.unit, company, line_total,
                               ops.difference(line_total, company, "t CO2e", "t CO2e"))
    return Figures(mass_t=mass, gas_co2e_t=co2e, sum_co2e_t=sum_co2e, total_co2e_t=line_total, biogenic_co2_t=biogenic, activity=converted, activity_total=total,
                   row_share_pct=row_share, runs=runs_out, rows=rows_out, step2_factor=factor[0] if factor is not None else None,
                   share_pct=share_pct)
