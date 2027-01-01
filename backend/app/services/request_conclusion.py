"""How a request ended (Requests sheet, 29 Dec: B21, B22, A35 rules 11 to 16), as pure functions.

The person answers the card's questions; the server works out which of the seven results that is, and refuses any
combination the card does not have. Closing by a conclusion is the existing ``resolve`` move (only a sent request, with
the same refusals), plus a ``conclusion`` on the request. Nothing here is ever shown to a client.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from backend.app.services import request_service as rs

NO_ISSUE_OUTCOME = "no_issue"
MISSTATEMENT = "misstatement"
NONCONFORMITY = "nonconformity"
NO_EVIDENCE_OUTCOME = "no_evidence"
OUTCOMES = (NO_ISSUE_OUTCOME, MISSTATEMENT, NONCONFORMITY, NO_EVIDENCE_OUTCOME)  # "How did it end?"
MAX_REASON = 2000


# Characters that draw nothing but are not in Unicode's control or space classes: fillers, the blank braille cell.
_BLANKS = frozenset(map(chr, (0x115F, 0x1160, 0x2800, 0x3164, 0xFFA0)))


def has_visible_text(value: str) -> bool:
    """Whether a person would see anything: a letter, number, punctuation mark or symbol (emoji included). Spaces,
    zero-width and direction characters, and marks with nothing to sit on do not count."""

    return any(unicodedata.category(ch)[0] in "LNPS" and ch not in _BLANKS for ch in value)


@dataclass(frozen=True)
class Result:
    """One of the seven results, in the sheet's words."""

    code: str
    label: str  # "Result, two words at most"
    prints_as: str  # the export's wording
    to_findings: bool  # A35 rule 14


RESULTS = {
    r.code: r for r in (
        Result("no_issue", "No issue", "Clarification resolved", False),
        Result("corrected_misstatement", "Corrected misstatement", "Misstatement, corrected", False),
        Result("immaterial_misstatement", "Immaterial misstatement", "Misstatement, not corrected, not material", False),
        Result("material_misstatement", "Material misstatement", "Material misstatement, not corrected", True),
        Result("corrected_nonconformity", "Corrected nonconformity", "Nonconformity, corrected", False),
        Result("open_nonconformity", "Open nonconformity", "Nonconformity, not corrected", True),
        Result("no_evidence", "No evidence", "Evidence not obtained", True),
    )
}

# (How did it end?, Did the client correct it?, Is it above materiality?) -> result. Nothing else is a conclusion.
_ANSWERS: dict[tuple[str, bool | None, bool | None], str] = {
    (NO_ISSUE_OUTCOME, None, None): "no_issue",
    (MISSTATEMENT, True, None): "corrected_misstatement",
    (MISSTATEMENT, False, False): "immaterial_misstatement",
    (MISSTATEMENT, False, True): "material_misstatement",
    (NONCONFORMITY, True, None): "corrected_nonconformity",
    (NONCONFORMITY, False, None): "open_nonconformity",
    (NO_EVIDENCE_OUTCOME, None, None): "no_evidence",
}


def result_of(outcome: str, corrected: bool | None, material: bool | None) -> Result:
    """The result those answers give. ``RequestInvalid("invalid_conclusion")`` when the card has no such path: a
    question left unanswered, or answered when it is not asked."""

    code = _ANSWERS.get((outcome, corrected, material))
    if code is None:
        raise rs.RequestInvalid("invalid_conclusion")
    return RESULTS[code]


def conclude(
    ask: Mapping[str, Any], *, outcome: str, corrected: bool | None, material: bool | None, reason: str,
    drafted_by_ai: bool, actor: rs.Actor, at: datetime,
) -> dict[str, Any]:
    """The request closed with its conclusion. The state is checked first (a draft, a closed or a withdrawn request
    is ``RequestConflict``, in ``resolve``'s words). The resolution keeps no link or note: the reason lives in the
    conclusion only."""

    closed = rs.resolve(ask, None, None, actor, at)
    result = result_of(outcome, corrected, material)
    reason = reason.strip()
    if not has_visible_text(reason):
        raise rs.RequestInvalid("reason_required")
    closed["conclusion"] = {
        "outcome": outcome,
        "corrected": corrected,
        "material": material,
        "result": result.code,
        "reason": reason,
        "reasonDraftedByAi": drafted_by_ai,
        "by": actor.name,
        "byUserId": actor.user_id,
        "at": rs.stamp(at),
    }
    return closed


def public(ask: Mapping[str, Any]) -> dict[str, Any] | None:
    """The stored conclusion with its words, for the team. None for a request with none (open, or closed the old
    way): a result is never made up."""

    stored = ask.get("conclusion")
    if ask.get("state") != rs.RESOLVED or not isinstance(stored, Mapping):
        return None
    result = RESULTS.get(str(stored.get("result")))
    if result is None:
        return None
    return {**stored, "label": result.label, "printsAs": result.prints_as, "toFindings": result.to_findings}
