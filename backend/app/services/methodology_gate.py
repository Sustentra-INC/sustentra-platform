"""Recomputed numbers wait for Accept on Methodology review (Claire's Q2, 16 Dec).

A recomputed value that depends on a Methodology review choice is shown only once a reviewer accepted that choice:

* the GWP set (``methodology_gwp.accepted``): every CO2e figure depends on it;
* the emission factor source of the scope (``ef_source`` origin ``"methodology"``): Scope 1 stationary and mobile
  combustion read the Scope 1 source, purchased electricity, steam, heating and cooling the Scope 2 source. Fugitive
  refrigerants and purchased gases read no emission factor source, only GWPs.

Nothing is defaulted: with no accepted source the factors are unknown and with no accepted set the GWPs are
(``emission_factor_loader.NO_SOURCE``), so no such figure is calculated. What is served is empty: the
trace's dependent inputs read ``awaiting_review`` with no value, the dependent blocks and the Results carry no
recomputed operation, the line's recomputed figures are null, and so are the categories, scope totals, comparisons and
rollup figures they feed. ``reason`` says why in plain words. A company value never fills in for a missing one.

Pure functions over the serialised shapes: nothing here reads the database or changes a number that is shown once
both choices are accepted.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from backend.app.services import methodology_gwp
from backend.app.services.methodology_gwp import GwpChoice

GWP = "gwp_set"
EF_S1, EF_S2 = "ef_source_s1", "ef_source_s2"
REASON = "methodology_not_accepted"  # the status reason a gated figure carries
AWAITING_STATUS = "awaiting_methodology"  # a rollup category whose evidence was worked and whose CO2e waits for Accept

MESSAGES = {
    GWP: "Awaiting Accept on Methodology review: accept the GWP set there to calculate CO₂e.",
    EF_S1: "Awaiting Accept on Methodology review: accept the Scope 1 emission factor source there to calculate this.",
    EF_S2: "Awaiting Accept on Methodology review: accept the Scope 2 emission factor source there to calculate this.",
}
# The GWP set is accepted with no time horizon (flag 253): there is nothing left to accept, only the horizon to choose.
NO_HORIZON = "Choose the GWP time horizon on Methodology review."

# The emission factor scope each trace panel (line family) reads; None: no emission factor source.
FAMILY_EF: dict[str, str | None] = {
    "stationary": EF_S1, "mobile": EF_S1, "fugitive": None, "purchased_gases": None,
    "electricity": EF_S2, "steam": EF_S2, "heat": EF_S2, "cooling": EF_S2,
}


def category_needs(name: str) -> tuple[str, ...]:
    """The Methodology choices a recalculated category's CO2e depends on."""

    if name in ("stationary_combustion", "mobile_combustion"):
        return (GWP, EF_S1)
    if name.startswith("purchased_"):
        return (GWP, EF_S2)
    return (GWP,)  # fugitive refrigerants, and anything else that reports CO2e


@dataclass
class Gate:
    """Which Methodology choices are not accepted yet (an empty ``missing``: every recomputed number may show)."""

    missing: set[str] = field(default_factory=set)
    # a missing choice whose row is accepted and could not be read: why, said instead of asking for an accept
    unread: dict[str, str] = field(default_factory=dict)

    def why(self, code: str) -> str:
        return self.unread.get(code) or MESSAGES[code]

    def needs(self, choices: Iterable[str]) -> list[str]:
        return [c for c in (GWP, EF_S1, EF_S2) if c in self.missing and c in set(choices)]

    def for_family(self, family: str) -> list[str]:
        ef = FAMILY_EF.get(family)
        return self.needs([GWP, *([ef] if ef else [])])

    def for_category(self, name: str) -> list[str]:
        return self.needs(category_needs(name))

    def to_dict(self) -> dict[str, Any]:
        return {"gwp_set_accepted": GWP not in self.missing,
                "ef_source_accepted": {"s1": EF_S1 not in self.missing, "s2": EF_S2 not in self.missing},
                "awaiting": [c for c in (GWP, EF_S1, EF_S2) if c in self.missing],
                "messages": list(dict.fromkeys(self.why(c) for c in (GWP, EF_S1, EF_S2) if c in self.missing)),
                **({"unread": self.unread} if self.unread else {})}


def has_unknown(value: Any) -> bool:
    """True when a figure that could not be calculated (NaN: no factor or no GWP) sits anywhere in ``value``."""

    if isinstance(value, float):
        return value != value
    if isinstance(value, Mapping):
        return any(has_unknown(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(has_unknown(v) for v in value)
    return False


def emptied(value: Any) -> Any:
    """``value`` with every figure that could not be calculated served as null, never as a number (in place)."""

    if isinstance(value, dict):
        for key, item in value.items():
            value[key] = emptied(item)
    elif isinstance(value, list):
        value[:] = [emptied(item) for item in value]
    elif isinstance(value, float) and value != value:
        return None
    return value


def gate_of(gwp_choice: GwpChoice, ef_choice: Mapping[str, Mapping[str, Any]]) -> Gate:
    missing: set[str] = set()
    unread: dict[str, str] = {}
    if not methodology_gwp.accepted(gwp_choice):
        missing.add(GWP)
        # a set the data can calculate, accepted with no horizon: ``source`` "none" with the horizon "Not stated"
        if gwp_choice["supported"] and gwp_choice["horizon"] == methodology_gwp.NOT_STATED:
            unread[GWP] = NO_HORIZON
    for scope, code in (("s1", EF_S1), ("s2", EF_S2)):
        choice = ef_choice.get(scope) or {}
        # accepted is a source that was read, never only an accepted row
        if str(choice.get("origin")) != "methodology" or not choice.get("accepted_source_ids"):
            missing.add(code)
            tables = choice.get("tables") or {}
            if said := next((t["message"] for t in tables.values() if t.get("message")), None):
                unread[code] = said
    return Gate(missing, unread)


def message(missing: Iterable[str], unread: Mapping[str, str] | None = None) -> str:
    return " ".join(dict.fromkeys((unread or {}).get(c) or MESSAGES[c] for c in missing))


# --- a serialised trace -------------------------------------------------------------------------------------------
_EF_INPUTS = ("ef.", "ef2.")
_GWP_INPUTS = ("gwp.",)
_EF_STEPS = {"emissions", "factor", "gwp", "results"}  # every step from the factor on reads the factor
_GWP_STEPS = {"gwp", "results"}
_GWP_BLOCKS = ("gwp.", "co2e", "component.", "components.")
# a gas's share-adjusted mass is mass × share: it reads no GWP, so it shows while only the GWP set waits
_MASS_RESULTS = (".mass", ".biogenic")


def _mass_result(block_id: str) -> bool:
    return block_id.startswith("results.gas.") and block_id.endswith(_MASS_RESULTS)


def _own_value(item: Mapping[str, Any]) -> bool:
    """An input whose value a reviewer typed or decided on the line: it does not come from the Methodology choice."""

    side = item.get("recomputed") or {}
    return item.get("kind") == "reviewer_entered" or side.get("status") in ("edited", "accepted")


def _await(item: dict[str, Any]) -> None:
    side = item.get("recomputed") or {}
    item["recomputed"] = {"value": None, "unit": side.get("unit"), "status": "awaiting_review"}
    for key in ("difference", "differs"):
        item.pop(key, None)


def _reworded(value: Any, old: str, new: str) -> Any:
    """``value`` with every string that is ``old`` replaced by ``new`` (in place)."""

    if isinstance(value, dict):
        for key, item in value.items():
            value[key] = _reworded(item, old, new)
    elif isinstance(value, list):
        value[:] = [_reworded(item, old, new) for item in value]
    elif value == old:
        return new
    return value


def mask_trace(trace: dict[str, Any] | None, missing: list[str], own: str = "") -> dict[str, Any] | None:
    """The trace with every recomputed value that depends on an unaccepted choice emptied (in place, and returned).
    ``own``: why this line has no source of its own (``mask_line``), said instead of asking for an accept."""

    if not trace or not missing:
        return trace
    ef_gated = any(c in (EF_S1, EF_S2) for c in missing)
    gwp_gated = GWP in missing
    for input_id, item in (trace.get("inputs") or {}).items():
        if not isinstance(item, dict) or _own_value(item):
            continue
        if (ef_gated and input_id.startswith(_EF_INPUTS)) or (gwp_gated and input_id.startswith(_GWP_INPUTS)):
            _await(item)
    for step in trace.get("steps") or []:
        step_id = str(step.get("id"))
        for block in step.get("blocks") or []:
            block_id = str(block.get("id")).removeprefix("market.")
            gated = ((ef_gated and step_id in _EF_STEPS)
                     or (gwp_gated and step_id in _GWP_STEPS and not _mass_result(block_id))
                     or (ef_gated and block_id.startswith(("emissions.", "ef.")))
                     or (gwp_gated and block_id.startswith(_GWP_BLOCKS)))
            if gated:
                block.pop("recomputed", None)
    result = trace.get("result")
    if isinstance(result, dict):
        result["recomputed"] = None
        result["difference"] = None
    blocking = trace.setdefault("blocking", [])
    for code in missing:
        if not any(b.get("input_id") == f"methodology.{code}" for b in blocking):
            blocking.append({"input_id": f"methodology.{code}", "message": own if own and code in (EF_S1, EF_S2) else MESSAGES[code]})
    return trace


def empty_results(trace: dict[str, Any] | None) -> dict[str, Any] | None:
    """Finding 2: a line with no accepted activity (or none at all, only the company's figure) has no recomputed sum
    or total: the Results blocks carry no recomputed operation and the result is null, never 0."""

    if not trace:
        return trace
    for step in trace.get("steps") or []:
        if step.get("id") == "results":
            for block in step.get("blocks") or []:
                block.pop("recomputed", None)
    result = trace.get("result")
    if isinstance(result, dict):
        result["recomputed"] = None
        result["difference"] = None
    return trace


# --- a calculation line -------------------------------------------------------------------------------------------
_COUNTS_TOWARD_PANEL = {"stationary": "stationary", "mobile": "mobile", "purchased_energy": "electricity",
                        "fugitive": "fugitive", "steam": "steam"}
_EMPTY_KEYS = ("sum_co2e_t", "total_co2e_t", "difference_to_company_t")


_COMPANY_COMPUTED_KEYS = ("company_total_co2e_t", "company_gas_co2e_t")  # the company's activity × our factors
_GAS_ROW_KEYS = ("co2e_t", "difference_to_company_t")


def _empty_gas_rows(rows: Any, keys: tuple[str, ...]) -> None:
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict):
            for key in keys:
                if key in row:
                    row[key] = None


def _empty_company_computed(line: dict[str, Any], *, mass_too: bool) -> None:
    """The CO2e Sustentra works out from the company's activity with the line's factors waits too; the company's
    own stated total (``reported_total_co2e_t``) is its figure and stays."""

    results = line.get("results")
    if isinstance(results, dict):
        for key in _COMPANY_COMPUTED_KEYS:
            if key in results:
                results[key] = None
    _empty_gas_rows((line.get("step3") or {}).get("gases") if isinstance(line.get("step3"), dict) else None,
                    ("company_co2e_t",))
    company = line.get("company")
    if isinstance(company, dict):
        inner = company.get("results")
        if isinstance(inner, dict):
            for key in ("sum_co2e_t", "total_co2e_t"):
                if key in inner:
                    inner[key] = None
            for key in ("gas_co2e_t", *(("mass_t",) if mass_too else ())):
                if isinstance(inner.get(key), dict):
                    inner[key] = {g: None for g in inner[key]}
        step3 = company.get("step3")
        _empty_gas_rows(step3.get("gases") if isinstance(step3, dict) else None,
                        ("co2e_t", *(("mass_t",) if mass_too else ())))


def _empty_line_results(line: dict[str, Any], *, mass_too: bool, rows_too: bool = True) -> None:
    step3 = line.get("step3") if rows_too else None
    _empty_gas_rows(step3.get("gases") if isinstance(step3, dict) else None,
                    _GAS_ROW_KEYS + (("mass_t",) if mass_too else ()))
    results = line.get("results")
    if isinstance(results, dict):
        for key in _EMPTY_KEYS:
            if key in results:
                results[key] = None
        for key in ("gas_co2e_t", *(("mass_t",) if mass_too else ())):
            if isinstance(results.get(key), dict):
                results[key] = {g: None for g in results[key]}
        adjusted = results.get("share_adjusted")
        if isinstance(adjusted, dict):  # the share-adjusted mass needs no GWP: it stays while only the GWP set waits
            results["share_adjusted"] = None if mass_too else {
                **adjusted, "co2e_t": {g: None for g in adjusted.get("co2e_t") or {}}}
    if line.get("difference_t") is not None:
        line["difference_t"] = None
    line.pop("difference_pct_of_base", None)


def mask_line(line: dict[str, Any], gate: Gate) -> None:
    """One calculation line as served: its recomputed figures emptied where they wait for Methodology review, and
    (finding 2) a line with no evidence has no recomputed total, never 0."""

    family = _COUNTS_TOWARD_PANEL.get(str(line.get("counts_toward") or ""), "")
    missing = gate.for_family(family) if family in FAMILY_EF else gate.needs((GWP, EF_S1, EF_S2))
    own = str((line.get("ef_source") or {}).get("message") or "")  # why this line has no source of its own
    if own:
        code = EF_S1 if family in FAMILY_EF and FAMILY_EF[family] == EF_S1 else EF_S2
        missing = [c for c in (GWP, EF_S1, EF_S2) if c in missing or c == code]
    no_evidence = "no_evidence" in (line.get("flags") or [])
    # a stationary or mobile line with a run the accepted source has no factor for has no total: not a 0, and not
    # the other runs' sum. The runs that were worked keep their own gas rows.
    uncalculated = family in ("stationary", "mobile") and any(
        run.get("no_factor") for run in line.get("failed_runs") or [])
    worked_rows = bool((line.get("step3") or {}).get("gases"))
    # every run of the line failed (a unit the factor does not take, a heat content out of range): no sum, never a 0
    uncalculated = uncalculated or (bool(line.get("failed_runs")) and not worked_rows
                                    and not (line.get("results") or {}).get("total_co2e_t"))
    if missing:
        _empty_line_results(line, mass_too=uncalculated or any(c in (EF_S1, EF_S2) for c in missing))
        _empty_company_computed(line, mass_too=any(c in (EF_S1, EF_S2) for c in missing))
        text = " ".join(dict.fromkeys(own if own and c in (EF_S1, EF_S2) else gate.why(c) for c in missing))
        line["recomputed_awaiting"] = {"reason": REASON, "awaiting": missing, "message": text}
        if line.get("status") in ("within", "above"):
            line["status"] = "awaiting_review"
        line["trace"] = mask_trace(line.get("trace"), missing, own or gate.unread.get(FAMILY_EF.get(family) or "", "")) if "trace" in line else line.get("trace")
        if GWP in missing and GWP in gate.unread:  # a GWP choice or input on the line asks for an accept too
            _reworded(line, MESSAGES[GWP], gate.unread[GWP])
    elif no_evidence or uncalculated:
        _empty_line_results(line, mass_too=True, rows_too=no_evidence or not worked_rows)
        if line.get("status") in ("within", "above"):  # nothing recomputed to judge against the company's figure
            line["status"] = "awaiting_review"
        if "trace" in line:
            line["trace"] = empty_results(line.get("trace"))
