"""PRO-128: a line whose records use different units or fuels is edited part by part, a part being one fuel in one base
unit. Each part is worked as a line of its own unit; this module says which saved decision is whose and lays the parts'
workings out as the one line's.

A decision saved since then names its part (``part`` and ``named`` in its basis; on a line of several parts its stream is
also tagged, ``input|activity.total#natural-gas.scf|recomputed``). It counts for that part and no other. A decision saved
before is read as before. The consolidated share, a GWP and the emission factor source are the whole line's.
"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from backend.app.services import ef_source as sources
from backend.app.services import line_gwp
from backend.app.services.calc_trace import ops
from backend.app.services.calc_trace._line import _annotate, run_tag

Part = tuple[str, str]  # fuel, base unit
STALE_SHARE = ("Not applied: the evidence or reference data changed after this decision, so the new automatic value is "
               "used. Decide again.")
SHARE = "input|share|recomputed"
WHOLE_CHOICES = (sources.CHOICE_ID, line_gwp.CHOICE_ID)  # the whole line's, whatever parts it has


def split(stream: str) -> tuple[str, str, str]:
    target, _, rest = stream.partition("|")
    target_id, _, side = rest.rpartition("|")
    return target, target_id, side


def is_named(record: Mapping[str, Any] | None) -> bool:
    return bool(sources.basis_of_decision(record).get("named")) if record else False


def is_new(stream: str, record: Mapping[str, Any] | None) -> bool:
    """Decided since parts are edited on their own. What was saved before, tagged ids of the heat content's part
    included, is read as it was read then."""

    if is_named(record):
        return True
    decision = (record or {}).get("decision") or {}
    return tagged(split(stream)[1]) and not decision.get("basis") and decision.get("status") not in (None, "pending")


def tagged(target_id: str) -> bool:
    """``ef.CO2#natural-gas.scf`` is; ``ef.CO2#2``, a place on the line, and a record's row are not."""

    return re.search(r"#[a-z]", target_id.split("/", 1)[0]) is not None


def plain(target_id: str) -> tuple[str, str]:
    """``activity.total#natural-gas.scf/<row>`` -> ``("activity.total/<row>", "#natural-gas.scf")``; a name with no
    part's tag is itself, with ""."""

    if not tagged(target_id):
        return target_id, ""
    base, slash, row = target_id.partition("/")
    name, _, tag = base.partition("#")
    return f"{name}{slash}{row}", f"#{tag}"


def held(records_by_part: Mapping[Part, Mapping[str, Mapping[str, Any]]]) -> dict[str, Mapping[str, Any]]:
    """The records each part reads under its own names: a decision saved under a plain name is changed or taken back on
    the part it counts on, from what it says now."""

    out: dict[str, Mapping[str, Any]] = {}
    for part, records in records_by_part.items():
        for stream, record in records.items():
            target, target_id, side = split(stream)
            name = retag(target_id, run_tag(*part))
            if not is_whole(target, target_id) and tagged(name):
                out[f"{target}|{name}|{side}"] = record
    return out


def with_history(records_by_part: dict[Part, dict[str, Mapping[str, Any]]],
                 before: Mapping[str, Mapping[str, Any]], heat: Part | None
                 ) -> dict[Part, dict[str, Mapping[str, Any]]]:
    """A saved record that counts nothing now (taken back) keeps its history on the part it was about: the one it names,
    else the heat content's for a heat content and the other one for a change."""

    every = list(records_by_part)
    for stream, record in before.items():
        if any(stream in held for held in records_by_part.values()):
            continue
        part = sources.part_of(record)
        if part not in every:
            if is_heat_stream(stream):  # the one asked for now, else the one in the unit it was entered per
                unit = str((record.get("decision") or {}).get("unit") or "").rsplit("/", 1)[-1]
                part = heat or next((p for p in every if p[1] == unit), None)
            else:
                part = next((p for p in every if p != heat), None)
        if part in records_by_part:
            records_by_part[part][stream] = record
    return records_by_part


def is_whole(target: str, target_id: str) -> bool:
    """About the whole line, whatever part it was saved beside."""

    if target == "choice":
        return target_id in WHOLE_CHOICES
    return target_id == "share" or (target_id.startswith("gwp.") and "#" not in target_id)


def judged_share(new: Mapping[str, Mapping[str, Any]], applied: list[dict[str, Any]], shares: list[float],
                 automatic: float) -> tuple[dict[str, Mapping[str, Any]], list[dict[str, Any]]]:
    """The share is the whole line's, so it is judged on the whole line: it stands while the facility shares it replaced
    are the line's. Where it stands, each part takes it whatever its own facility's share is; where it does not, no
    part does, and it is said once."""

    out = dict(new)
    record = out.pop(SHARE)
    decision = record.get("decision") or {}
    entry = _entry_of(SHARE, record)
    if entry is None:
        return out, []
    basis = sources.basis_of_decision(record)
    replaced = basis.get("shares")
    value = basis.get("value")
    stands = any(e["target"] == "input" and str(e["id"]) == "share" for e in applied) or (
        replaced == shares if replaced is not None
        else not isinstance(value, (int, float)) or math.isclose(float(value), automatic, rel_tol=1e-9))
    if stands:
        out[SHARE] = {**record, "decision": {k: v for k, v in decision.items() if k != "basis"}}
        return out, []
    return out, [{**entry, "reason": "stale", "message": STALE_SHARE}]


def _when(record: Mapping[str, Any]) -> str:
    moves = [str(m.get("at") or "") for m in record.get("history") or [] if isinstance(m, Mapping)]
    decision = record.get("decision") or {}
    return max([str(decision.get("at") or ""), *moves])


def newer(record: Mapping[str, Any], than: Mapping[str, Any]) -> bool:
    return _when(record) > _when(than)


def records_of(records: Mapping[str, Mapping[str, Any]], part: Part) -> dict[str, Mapping[str, Any]]:
    """The records the part reads, under the names a line of one part has: its own tagged streams, the plain ones
    saved for it (or before parts were named) and the whole line's. Of a tagged and a plain one, the newer counts.
    A Step 1 record's stream is kept as it is: the record is in one part."""

    tag = run_tag(*part)
    out: dict[str, Mapping[str, Any]] = {}
    for stream, record in records.items():
        target, target_id, side = split(stream)
        name = stream
        if not is_whole(target, target_id):
            base = target_id.split("/", 1)[0]
            row = target_id[len(base):]
            if base.endswith(tag):
                name = f"{target}|{base[:-len(tag)]}{row}|{side}"
            elif "#" in base:
                continue  # another part's, or a place on the line
            elif not row and is_named(record) and sources.part_of(record) not in (part, None):
                continue
        held = out.get(name)
        if held is None or _when(record) > _when(held):
            out[name] = record
    return out


# --- the parts' workings as the one line's ------------------------------------------------------

def is_parts_own(input_id: str) -> bool:
    """An input or choice each part has for itself."""

    return not (input_id in ("share", "grid_region", *WHOLE_CHOICES) or input_id.startswith("gwp."))


def retag(input_id: str, tag: str) -> str:
    """``activity.total/<row>`` -> ``activity.total<tag>/<row>``; a whole line's input keeps its name."""

    base = input_id.split("/", 1)[0]
    return f"{base}{tag}{input_id[len(base):]}" if is_parts_own(base) and not tagged(base) else input_id


def _renamed(operation: dict[str, Any] | None, tag: str, boxes: Mapping[str, str]) -> dict[str, Any] | None:
    if operation is None:
        return None
    for operand in [*(t["operand"] for t in operation["terms"]), operation["result"]]:
        if operand.get("input_id"):
            operand["input_id"] = retag(operand["input_id"], tag)
        if operand.get("step_ref") in boxes:
            operand["step_ref"] = boxes[operand["step_ref"]]
    return operation


@dataclass
class Piece:
    """One part worked as a line of its own unit: its trace, what its boxes are named with on the whole line, and
    whether the whole line's plain names and company figures are its."""

    part: Part
    trace: dict[str, Any]
    box_tag: str
    first: bool
    alone: bool  # the line's one calculated part, which the company's figures are compared with
    heading: str | None = None  # the fuel and unit Step 2 names, on a mobile line of more than one fuel


def _compared(mine: Mapping[str, Any] | None, theirs: Mapping[str, Any]) -> None:
    """A part's equation beside the company's of the whole line, while that part is the only one calculated, compared by
    the one rule every equation is (``_line._annotate``): only figures of one unit and one column."""

    if mine is None:
        return
    nodes, made = _operation(mine)
    _annotate(made, _operation(theirs)[1])
    for node, operand in nodes:
        if operand.difference is not None:
            node["difference"], node["differs"] = operand.difference, operand.differs


def _operation(written: Mapping[str, Any]) -> tuple[list[tuple[dict[str, Any], Any]], Any]:
    """A written operation as ``_annotate`` reads one, with each operand beside what was written."""

    nodes = [t["operand"] for t in written.get("terms") or []] + [written["result"]]
    operands = [SimpleNamespace(column=n.get("column"), value=n.get("value"), unit=n.get("unit"),
                                difference=None, differs=None) for n in nodes]
    return (list(zip(nodes, operands, strict=True)),
            SimpleNamespace(terms=[SimpleNamespace(operand=o) for o in operands[:-1]], result=operands[-1]))


def _input_compared(item: dict[str, Any], theirs: Mapping[str, Any], alone: bool) -> None:
    """The line's company figure beside its first part's input; a difference only while that part is the only one
    calculated, and only between figures of one unit. A value a reviewer saved (it carries their decision) is not the
    line's: the part it is about shows it (``assigned``)."""

    company = theirs.get("company")
    if company is None or company.get("decision"):
        return
    item["company"] = company
    value, unit, given = (item.get("recomputed") or {}).get("value"), (item.get("recomputed") or {}).get("unit"), \
        company.get("value")
    if alone and theirs.get("difference") is not None and isinstance(value, (int, float)) \
            and isinstance(given, (int, float)) and ops.same_unit(unit, company.get("unit")):
        item["difference"] = value - given
        item["differs"] = ops.differs(value - given, value)


def _as_picked(choice: dict[str, Any], pieces: list[Piece]) -> dict[str, Any]:
    """A whole line's choice as a reviewer made it: every part reads the pick, the line's own trace may not."""

    found = next((c for piece in pieces for c in piece.trace.get("choices") or []
                  if c["id"] == choice["id"] and c.get("chosen_by") == "reviewer"), None)
    if found is None or choice.get("chosen_by") == "reviewer":
        return choice
    kept = {k: v for k, v in choice.items() if k != "depends_on"}
    return {**kept, **{k: found[k] for k in ("chosen", "chosen_by", "decision") if k in found}}


def merge(whole: dict[str, Any], pieces: list[Piece]) -> dict[str, Any]:
    """The whole line's trace with each part's inputs, choices and boxes in place, each named with its part. The
    Results boxes stay the whole line's (``total_up``)."""

    given = whole.get("inputs") or {}
    inputs = {k: v for k, v in given.items() if not is_parts_own(k) and "#" not in k}
    choices = [_as_picked(c, pieces) for c in whole.get("choices") or [] if c["id"] in WHOLE_CHOICES]
    steps = {s["id"]: s for s in whole["steps"]}
    # the line's own words on the calculations that failed; a part says no more of them
    said = whole.get("blocking") or []
    blocking = [b for b in said if b.get("input_id") == "calculation.run"] or said
    for piece in pieces:
        tag, trace = run_tag(*piece.part), piece.trace
        for input_id, item in (trace.get("inputs") or {}).items():
            if not is_parts_own(input_id):
                own_of_line = inputs.get(input_id)
                side = item.get("recomputed") or {}
                entered = side.get("status") in ("accepted", "edited") and (input_id != "share" or bool(side.get("decision")))
                if input_id == "share" and own_of_line is not None and not entered \
                        and (own_of_line.get("recomputed") or {}).get("value") is not None:
                    # the line's own share (of its facilities' shares, by what each gave), not one part's
                    inputs[input_id] = {**{k: v for k, v in own_of_line.items() if k != "why_not"},
                                        **{k: item[k] for k in ("decidable", "why_not") if k in item and piece.first}}
                elif own_of_line is None or entered:
                    inputs[input_id] = item
                elif piece.first:  # the line's own figure, open to a change wherever a part's would be
                    inputs[input_id] = {**{k: v for k, v in own_of_line.items() if k != "why_not"},
                                        **{k: item[k] for k in ("decidable", "why_not") if k in item}}
                continue
            item = {**item, "id": f"{input_id}{tag}"}
            theirs = given.get(input_id) if piece.first else None
            if theirs is not None:
                _input_compared(item, theirs, piece.alone)
            inputs[f"{input_id}{tag}"] = item
        choices += [{**c, "id": f"{c['id']}{tag}"} for c in trace.get("choices") or [] if c["id"] not in WHOLE_CHOICES]
        boxes = {b["id"]: (b["id"] if b["id"] == "conversion" and piece.first else f"{b['id']}{piece.box_tag}")
                 for s in trace["steps"] if s["id"] != "results" for b in s["blocks"]}
        for step in trace["steps"]:
            if step["id"] == "results":
                continue
            if step["id"] not in steps:  # nothing of the line is calculated: the step comes from the parts
                steps[step["id"]] = {**step, "blocks": []}
                at_results = next((i for i, s in enumerate(whole["steps"]) if s["id"] == "results"), len(whole["steps"]))
                whole["steps"].insert(at_results, steps[step["id"]])
            held = steps[step["id"]]["blocks"]
            for block in step["blocks"]:
                made = {**block, "id": boxes[block["id"]],
                        "recomputed": _renamed(block.get("recomputed"), tag, boxes)}
                if piece.heading and block["id"] == "conversion":
                    made["label"] = f"Conversion ({piece.heading})"
                if block.get("choice_id"):
                    made["choice_id"] = f"{block['choice_id']}{tag}"
                at = next((i for i, b in enumerate(held) if b["id"] == made["id"]), None)
                if at is None:
                    held.append({k: v for k, v in made.items() if k != "company"})
                    continue
                own = held[at]
                made["label"] = made["label"] if piece.heading and block["id"] == "conversion" else own["label"]
                made["company"] = _renamed(own.get("company"), tag, {})
                if made["company"] is None:
                    del made["company"]
                elif piece.alone:
                    made["recomputed"] = copy.deepcopy(made["recomputed"])
                    _compared(made["recomputed"], made["company"])
                held[at] = {k: v for k, v in made.items() if v is not None}
    whole["inputs"], whole["choices"], whole["blocking"] = inputs, choices, blocking
    whole["flags"] = sorted({*whole.get("flags", []), *(f for p in pieces for f in p.trace.get("flags", []))})
    return whole


def total_up(whole: dict[str, Any], results: Mapping[str, Any], share_pct: float) -> None:
    """The Results boxes, per gas and in total, after the parts' decisions: ``results`` are the line's decided ones."""

    boxes = {b["id"]: b for s in whole["steps"] for b in s["blocks"]}
    factor = share_pct / 100.0
    adjusted = results.get("share_adjusted") or {}
    for block_id, box in boxes.items():
        operation = box.get("recomputed")
        if operation is None or not block_id.startswith("results.gas.") or not adjusted:
            continue
        gas, kind = block_id.split(".")[2:4]
        if kind == "biogenic":
            values = (results.get("biogenic_co2_t") or 0.0, adjusted["biogenic_co2_t"])
        else:
            unit = "mass_t" if kind == "mass" else "co2e_t"
            values = (results["mass_t" if kind == "mass" else "gas_co2e_t"][gas], adjusted[unit][gas])
        operation["terms"][0]["operand"]["value"] = values[0]
        operation["terms"][1]["operand"]["value"] = factor
        _restated(operation["result"], values[1])
    for block_id in ("results.gas_total", "results.sum", "results.total"):
        operation = (boxes.get(block_id) or {}).get("recomputed")
        if operation is None:
            continue
        for at, term in enumerate(operation["terms"]):
            operand = term["operand"]
            found = boxes.get(str(operand.get("step_ref")))
            if block_id == "results.total":
                operand["value"] = (results["sum_co2e_t"], factor)[at]
            elif found is not None and found.get("recomputed") is not None:
                operand["value"] = found["recomputed"]["result"]["value"]
        _restated(operation["result"], results["sum_co2e_t" if block_id == "results.sum" else "total_co2e_t"])
    ended, total = whole["result"], results["total_co2e_t"]
    ended["recomputed"] = total
    if ended.get("company") is not None:
        ended["difference"] = ops.difference(total, ended["company"], "t CO2e", "t CO2e")


def _restated(operand: dict[str, Any], value: float) -> None:
    """A result with its new value, and its difference to the company's when it had one."""

    if operand.get("difference") is not None:
        difference = value - (float(operand["value"]) - operand["difference"])
        operand["difference"], operand["differs"] = difference, ops.differs(difference, value)
    operand["value"] = value


def view(records: Mapping[str, Mapping[str, Any]] | None, sub: tuple[str, ...]) -> Mapping[str, Mapping[str, Any]] | None:
    """``records_of`` where the line holds a decision that names its part; else the records as they are."""

    if not records or len(sub) != 2 or not any(is_new(stream, r) for stream, r in records.items()):
        return records
    return records_of(records, (sub[0], sub[1]))


def is_gwp(stream: str) -> bool:
    return split(stream)[1].startswith("gwp.")


def as_saved(records: Mapping[str, Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """A part's record made from one saved under the plain name (``from_plain``) stands in its place once that older
    decision is back, or once it is taken back: a revert gives the line exactly as it was saved."""

    out = dict(records)
    for stream, record in records.items():
        target, target_id, side = split(stream)
        name, tag = plain(target_id)
        if not tag or not record.get("from_plain") or is_named(record):
            continue
        out.pop(stream)
        out[f"{target}|{name}|{side}"] = {**record, "field_id": f"{target}|{name}|{side}"}
    return out


def settled(record: Mapping[str, Any], stream: str) -> Mapping[str, Any]:
    """A decision saved before parts were named that counts now, on the part it counts on: it was judged on the whole
    line, so it is not judged again against the part worked alone."""

    decision = record.get("decision")
    if split(stream)[0] != "input" or not isinstance(decision, Mapping) or "basis" not in decision:
        return record
    return {**record, "decision": {k: v for k, v in decision.items() if k != "basis"}}


def is_heat_stream(stream: str) -> bool:
    target, target_id, _ = split(stream)
    base = target_id.split("#", 1)[0]
    return (target == "input" and base == "hhv") or (target == "choice" and base == "hhv_source")


def _company_parts(record: Mapping[str, Any], target_id: str, every: list[Part]) -> list[Part]:
    """The parts a company value is shown on: the one it names, else the one its unit can only be; a record's row every
    part (the record is in one). None where that cannot be told."""

    if tagged(target_id):
        return [p for p in every if run_tag(*p) == plain(target_id.split("/", 1)[0])[1]]
    named = sources.part_of(record)
    if named in every:
        return [named]
    if "/" in target_id:
        return every
    unit = str((record.get("decision") or {}).get("unit") or "").rsplit("/", 1)[-1]
    found = [p for p in every if unit and ops.same_unit(p[1], unit)]
    return found if len(found) == 1 else []


def unplaced(records: Mapping[str, Mapping[str, Any]], subs: list[tuple[str, ...]]
             ) -> dict[str, Mapping[str, Any]]:
    """The company values saved on the line that no part can be told to be about."""

    every = [(s[0], s[1]) for s in subs]
    return {stream: r for stream, r in records.items()
            if split(stream)[0] == "input" and split(stream)[2] == "company" and not is_named(r)
            and not _company_parts(r, split(stream)[1], every)}


def assigned(records: Mapping[str, Mapping[str, Any]], applied: list[dict[str, Any]], subs: list[tuple[str, ...]],
             heat: Part | None, calculated: list[Part]) -> dict[Part, dict[str, Mapping[str, Any]]]:
    """Each part's share of the decisions saved before parts were named that count now (``applied``, PRO-132), by the
    part they count on: a heat content its own, the whole line's and a record's every part, any other the part it was
    stored with while that is calculated, else the part calculated before the heat content."""

    every = [(s[0], s[1]) for s in subs]
    working = next((p for p in every if p != heat), every[0])
    out: dict[Part, dict[str, Mapping[str, Any]]] = {p: {} for p in every}
    for stream, shown in records.items():  # the company's side is shown, never counted: nothing says it was applied
        target_id, side = split(stream)[1:]
        if side != "company":
            continue
        for part in _company_parts(shown, target_id, every):
            out[part][stream] = shown
    for entry in applied:
        target, target_id = str(entry["target"]), str(entry["id"])
        stream = f"{target}|{target_id}|{entry.get('side') or ''}"
        record = records.get(stream)
        if record is None:
            continue
        if tagged(target_id):  # the heat content's part's own choice
            held = [p for p in every if run_tag(*p) == plain(target_id)[1]]
        elif is_heat_stream(stream):
            held = [p for p in every if p == (sources.part_of(record) or heat)] or [working]
        elif target_id.startswith("activity.total/") or (is_whole(target, target_id) and not target_id.startswith("gwp.")):
            held = every
        else:
            stored = None if target_id.startswith("gwp.") else sources.part_of(record)
            mine = [p for p in every if p == stored and (not calculated or p in calculated)]
            held = mine or [working]
        for part in held:
            out[part][stream] = record
    return out


def _entry_of(stream: str, record: Mapping[str, Any]) -> dict[str, Any] | None:
    decision = record.get("decision") or {}
    target, target_id, side = split(stream)
    if side == "company" or decision.get("status") in (None, "pending"):
        return None
    return {"target": target, "id": target_id, "side": side or None, "status": decision.get("status")}


def left(records: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What is said of a decision whose part is no longer on the line: kept, not applied."""

    return [{**entry, "reason": "not_on_this_line", "message": "This input is no longer part of the line's working."}
            for stream, record in sorted(records.items()) if (entry := _entry_of(stream, record)) is not None]


def outcomes(worked: list[tuple[Part, list[dict[str, Any]], list[dict[str, Any]]]]
             ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The parts' outcomes as the line's, each id named with its part. A record is in one part, so what another part
    says of it (it does not hold it) is dropped."""

    applied: dict[tuple[str, str, str], dict[str, Any]] = {}
    refused: dict[tuple[str, str, str], dict[str, Any]] = {}
    for part, took, left_out in worked:
        for found, entries in ((applied, took), (refused, left_out)):
            for entry in entries:
                named = {**entry, "id": retag(str(entry["id"]), run_tag(*part))}
                key = (str(named["target"]), str(named["id"]), str(named.get("side") or ""))
                if key not in found or found[key].get("reason") == "not_on_this_line":
                    found[key] = named

    def record(key: tuple[str, str, str]) -> tuple[str, str, str]:
        head, slash, row = key[1].partition("/")
        return (key[0], plain(head)[0] + slash + row, key[2]) if slash else key

    # a record of Step 1 is in one part whatever its id is named with: one part's "it is not on this line" says nothing
    counted = {record(k) for k in applied}
    said = {record(k) for k, e in refused.items() if e.get("reason") != "not_on_this_line"}
    kept: dict[tuple[str, str, str], dict[str, Any]] = {}
    for key, entry in refused.items():
        of = record(key)
        if key not in applied and of not in counted and (entry.get("reason") != "not_on_this_line" or of not in said):
            kept.setdefault(of, entry)
    return list(applied.values()), list(kept.values())


def belongs(entry: Mapping[str, Any], part: Part) -> bool:
    """Whether an entry of ``outcomes`` is the part's, or the whole line's (said once, on the first part)."""

    base = str(entry["id"]).split("/", 1)[0]
    return base.endswith(run_tag(*part)) or not tagged(base)


ENTER_AGAIN = "Not applied: this line mixes fuels or units. Enter it again for its fuel."


def enter_again(not_applied: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A change saved before the line's parts took their own, that counts on none: it is entered on its part now, and
    nothing has to be moved."""

    return [{**e, "message": ENTER_AGAIN} if e.get("reason") == "line_mixes_runs" else e for e in not_applied]
