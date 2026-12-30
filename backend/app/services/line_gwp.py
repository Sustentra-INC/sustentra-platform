"""The GWP set of one stationary combustion line (Claire's calculation panel spec, rows 14 and 42; 28 Dec 2026).

The set accepted on Methodology review is every line's default. A reviewer may pick another for a line: every gas of the
line is then worked on it, and with it the line, its category and its scope totals (``line_totals.count_line_sets``). The
pick is a decision on the line (``STREAM``), so it is in the line's history, can be taken back, and holds when the accepted
set changes later; a line with no pick follows the new one. With no set accepted nothing is worked out, picked or not
(``methodology_gate``). The rule for methane (fossil or not) is the reference data's own, whatever the set.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from backend.app.reference.emission_factor_loader import GWP_SETS
from backend.app.services import methodology_gate

CHOICE_ID = "gwp_set"  # the line choice
STREAM = f"choice|{CHOICE_ID}|"
FOLLOW_SCOPE = "follow_scope"  # = ef_source.FOLLOW_SCOPE: a line's stored choice to follow Methodology review
PICKED = "line_pick"  # ``kind`` of a pick made in one click (28 Dec 2026): it needs no reason
OPTIONS = ("AR6", "AR5", "AR4")  # in the order of Claire's sheet


def label_of(gwp_set: str) -> str:
    return f"IPCC {gwp_set}"


def is_loaded(gwp_set: str) -> bool:
    return gwp_set in GWP_SETS


def why_not(gwp_set: str, default: str | None) -> str | None:
    """Why the set can't be picked on a line (None: it can)."""

    if default is None:
        return methodology_gate.MESSAGES[methodology_gate.GWP]
    return None if is_loaded(gwp_set) else f"{label_of(gwp_set)} isn't available in Sustentra yet."


def is_pick(decision: Mapping[str, Any]) -> bool:
    """Whether a stored source or set is the line's own. One stored before ``PICKED`` with no reason was a pick of the
    accepted one, which follows it: it stays so when the accepted one changes."""

    return decision.get("value") != FOLLOW_SCOPE and (
        decision.get("kind") == PICKED or bool(str(decision.get("reason") or "").strip()))


def line_override(records: Mapping[str, Mapping[str, Any]] | None) -> str | None:
    """The set a reviewer picked for the line, as ``ef_source.line_override`` reads a source: an accepted or edited
    decision that names one of the sets and is the line's own (``is_pick``). Checked at every recalculation, not only when it is posted."""

    record = (records or {}).get(STREAM)
    decision = record.get("decision") if isinstance(record, Mapping) else None
    if not isinstance(decision, Mapping) or decision.get("status") not in ("accepted", "edited"):
        return None
    value = decision.get("value")
    if value not in OPTIONS or not is_loaded(str(value)) or not is_pick(decision):
        return None
    return str(value)
