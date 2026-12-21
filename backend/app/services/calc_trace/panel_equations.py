"""The equation in each box of the stationary combustion panel, as data the frontend can draw (PRO-112).

Claire's "Equations (Stationary)" tab, row by row: for each box the terms in the order the panel reads them, the
operator between them, and which term is calculated by the equation (blue) and which is a unit conversion (green).
A term's ``field`` is the field name of the Stationary Combustion tab. Nothing here is a number: a term's ``ref``
says where its value is in the trace (an input id, with ``{gas}`` for the gas the box is worked for), so the panel
shows the values the trace already holds.

``LineTrace.box_equations`` is ``{step1, step2, step3, results, total}``. Each box is ``{tokens: [...]}``: a token is a
term (``{kind: "term", field, role, ref?, row_id?}``, ``role`` input | calculated | unit_conversion) or an operator
(``{kind: "operator", symbol}`` with ``+ − × =``), in reading order. Step 1 has one term per accepted record
(``field`` "Value", ``row_id`` the record's input row) and ends in "Total"; the operator before a record is the
record's own (``+``, or ``−`` when the reviewer or its sign subtracts it); the first record has an operator token
only when it is ``−``. Step 3 holds the three templates (``eq_1``, ``eq_2``, ``eq_3``) and which one each gas uses
(``selected``); Results and Total are one block per gas and the line's total.
"""

from __future__ import annotations

from typing import Any

from backend.app.services.calc_trace.model import LineTrace

INPUT, CALCULATED, CONVERSION = "input", "calculated", "unit_conversion"
GAS_FIELD = "[Gas] (mtCO₂e)"


def _term(field: str, role: str = INPUT, ref: str | None = None, **more: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"kind": "term", "field": field, "role": role}
    if ref is not None:
        out["ref"] = ref
    return {**out, **more}


def _op(symbol: str) -> dict[str, Any]:
    return {"kind": "operator", "symbol": symbol}


def _chain(*parts: str | dict[str, Any]) -> list[dict[str, Any]]:
    return [_op(p) if isinstance(p, str) else p for p in parts]


ACTIVITY = "Activity data (unit converted)"
MASS = "Mass (mt)"
CONVERT = _term("Unit conversion", CONVERSION)

STEP2 = _chain(_term("Activity data", INPUT, "activity.total"), "×",
               _term("Unit conversion", CONVERSION, "unit_conversion"), "=",
               _term(ACTIVITY, CALCULATED, "block:conversion"))
EQ1 = _chain(_term(ACTIVITY, INPUT, "block:conversion"), "×", _term("Emission factor", INPUT, "ef.{gas}"), "×", CONVERT,
             "=", _term(MASS, CALCULATED, "block:emissions.{gas}"), "×", _term("GWP", INPUT, "gwp.{gas}"), "=",
             _term(GAS_FIELD, CALCULATED, "block:gwp.{gas}"))
EQ2 = _chain(_term(ACTIVITY, INPUT, "block:conversion"), "×", _term("Heat content (HHV)", INPUT, "hhv"), "×",
             _term("Emission factor", INPUT, "ef2.{gas}"), "×", CONVERT, "=",
             _term(MASS, CALCULATED, "block:emissions.{gas}"), "×", _term("GWP", INPUT, "gwp.{gas}"), "=",
             _term(GAS_FIELD, CALCULATED, "block:gwp.{gas}"))
EQ3 = _chain(_term(ACTIVITY, INPUT, "block:conversion"), "×", _term("Carbon content (CC)", INPUT, "cc"), "×",
             _term("44/12", INPUT, "co2_per_c"), "×", CONVERT, "=", _term(MASS, CALCULATED, "block:emissions.CO2"),
             "×", _term("GWP", INPUT, "gwp.CO2"), "=", _term("CO₂ (mtCO₂e)", CALCULATED, "block:gwp.CO2"))
# the sheet's row: Mass (mt) and mtCO₂e side by side, × the share, = both share-adjusted (no operator between the pair)
RESULTS = _chain(_term(MASS, INPUT, "block:emissions.{gas}"), _term("mtCO₂e", INPUT, "block:gwp.{gas}"), "×",
                 _term("Consolidated share (%)", INPUT, "share"), "=",
                 _term("Mass (mt) (share-adjusted)", CALCULATED, "block:results.gas.{gas}.mass"),
                 _term("mtCO₂e (share-adjusted)", CALCULATED, "block:results.gas.{gas}.co2e"))
TOTAL = _chain(_term("CO₂ (mtCO₂e) (share-adjusted)", INPUT, "block:results.gas.CO2.co2e"), "+",
               _term("CH₄ (mtCO₂e) (share-adjusted)", INPUT, "block:results.gas.CH4.co2e"), "+",
               _term("N₂O (mtCO₂e) (share-adjusted)", INPUT, "block:results.gas.N2O.co2e"), "=",
               _term("Total (mtCO₂e)", CALCULATED, "block:results.gas_total"))


def _copy(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(t) for t in tokens]


def step1(trace: LineTrace) -> list[dict[str, Any]]:
    """Step 1: the accepted records, each with its operator, then the total."""

    item = trace.inputs.get("activity.total")
    rows = [r for r in (item.rows if item is not None else None) or []]
    tokens: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        sign = row.operator or "+"
        if i > 0 or sign == "−":
            tokens.append(_op(sign))
        tokens.append(_term("Value", INPUT, f"activity.total/{row.id}", row_id=row.id))
    if not rows:
        tokens.append(_term("Value", INPUT, "activity.total"))
    return tokens + _chain("=", _term("Total", CALCULATED, "block:activity"))


def build(trace: LineTrace) -> dict[str, Any]:
    """The five boxes' equations for a stationary line's trace."""

    selected = {c.id.split(":", 1)[1]: c.chosen for c in trace.choices if c.id.startswith("equation:")}
    return {
        "step1": {"tokens": step1(trace)},
        "step2": {"tokens": _copy(STEP2)},
        "step3": {"templates": {"eq_1": {"tokens": _copy(EQ1)}, "eq_2": {"tokens": _copy(EQ2)},
                                "eq_3": {"tokens": _copy(EQ3), "gases": ["CO2"]}},
                  "selected": selected},
        "results": {"tokens": _copy(RESULTS)},
        "total": {"tokens": _copy(TOTAL)},
    }
