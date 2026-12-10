"""Issues on the Methodology review rows (Claire, 9 Dec): the red box on an emission factor row or a GWP row.

Two issues exist. Pure functions: nothing here reads or writes the database, and nothing here changes a number.

``mismatch``
    The company's own statement and its own workbook disagree on the database, the year or the AR.
    * An emission factor row (``factor:scope1:*``, ``factor:scope2:*``): the row's database, as the company wrote it,
      against the source the workbook cites (the engagement-wide ``ef_source`` value of the company column). Both are
      read with ``ef_source.normalise``; when either names none of the loaded sources, the database family (Hub,
      40 CFR 98, eGRID, ...) and the year in the words are compared instead.
    * A GWP row (``gwp``, ``gwp:*``): the row's set against the set the workbook's own GWP values are: CH4 25 and N2O 298
      is AR4, 28 and 265 is AR5, 27 (or 29.8, fossil) and 273 is AR6.
    There is no issue when there is no workbook, or when it cites nothing (or cites something this cannot read).

``not_100_year``
    A GWP row with a 20-year or a 500-year time horizon. "Not stated" raises nothing.

Resolve. An issue has a fingerprint (what it compares). ``resolve`` stores ``{code, fingerprint, by, at, note?}`` as an
event of the field's history; an issue is resolved while an event with its code and its current fingerprint is there.
Change the row, or the workbook value, and the fingerprint changes: the issue is open again. The calculation never
reads a resolution: Resolve clears the red box, and the verifier still clicks Accept.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from backend.app.services import ef_source, review_field
from backend.app.services.request_service import Actor, stamp

MISMATCH, NOT_100_YEAR = "mismatch", "not_100_year"
RESOLVE_ACTION = "resolve"  # the history event
MAX_NOTE = review_field.MAX_REASON
_FACTOR_PREFIXES = (f"{ef_source.ROW_PREFIX['s1']}:", f"{ef_source.ROW_PREFIX['s2']}:")
_GWP_ID = "gwp"
_BAD_HORIZONS = ("20-year", "500-year")
_MAX_WORDS = 120  # a quoted word run in a message

# What each GWP value is, per gas (IPCC AR4, AR5, AR6; AR6 methane 27 is non-fossil, 29.8 fossil).
_GWP_SET_OF: dict[str, dict[float, str]] = {
    "CH4": {25.0: "AR4", 28.0: "AR5", 27.0: "AR6", 29.8: "AR6"},
    "N2O": {298.0: "AR4", 265.0: "AR5", 273.0: "AR6"},
}

# The families of emission factor databases, for the words that ``ef_source.normalise`` does not map to a loaded source.
_FAMILIES = (
    ("EPA GHG Emission Factors Hub", re.compile(r"\b(emission\s+factors?\s+hub|ghg\s+emission\s+factors?|ghg\s+hub|epa\s+hub)\b", re.I)),
    ("40 CFR Part 98", re.compile(r"\b(40\s*cfr|cfr\s*(part\s*)?98|part\s*98|subpart\s*c)\b", re.I)),
    ("eGRID", re.compile(r"\begrid\b", re.I)),
    ("Green-e residual mix", re.compile(r"\b(green-?e|residual\s+mix)\b", re.I)),
    ("UK Government conversion factors", re.compile(r"\b(defra|desnz|beis|uk\s+government|government\s+ghg\s+conversion)\b", re.I)),
    ("The Climate Registry", re.compile(r"\bclimate\s+registry\b", re.I)),
    ("IPCC", re.compile(r"\bipcc\b", re.I)),
)
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d\d)(?!\d)")


@dataclass(frozen=True)
class Issue:
    code: str
    message: str
    fingerprint: str


# --- what a row holds and what the workbook says ------------------------------------------------------------------

def has_issues(field_id: str) -> bool:
    """Only the emission factor rows and the GWP rows can have an issue."""

    return field_id.startswith(_FACTOR_PREFIXES) or field_id == _GWP_ID or field_id.startswith(f"{_GWP_ID}:")


def current_value(record: Mapping[str, Any]) -> Any:
    """The value a row stands for now: the decision's (accepted, edited, or what an added row holds), else the
    suggestion's. A rejected or removed row stands for nothing."""

    if record.get("removed"):
        return None
    decision = record.get("decision")
    if isinstance(decision, Mapping):
        if decision.get("status") == review_field.REJECTED:
            return None
        if decision.get("value") is not None:
            return decision["value"]
    suggestion = record.get("suggestion")
    return suggestion.get("value") if isinstance(suggestion, Mapping) else None


def _workbook_value(state: Mapping[str, Any] | None, value_id: str) -> Any:
    """One engagement-wide company value: the reviewer's accepted or edited value, else what the locator found. A
    rejected value, or none found, is None."""

    if not state:
        return None
    record = (state.get("decisions") or {}).get(value_id)
    decision = record.get("decision") if isinstance(record, Mapping) else None
    if isinstance(decision, Mapping):
        if decision.get("status") in (review_field.ACCEPTED, review_field.EDITED):
            return decision.get("value")
        if decision.get("status") == review_field.REJECTED:
            return None
    found = ((state.get("located") or {}).get("found") or {}).get(value_id)
    return found.get("value") if isinstance(found, Mapping) else None


def workbook_facts(state: Mapping[str, Any] | None) -> dict[str, Any]:
    """What the company's workbook says about its database and its GWP values, from the company column's engagement-wide
    state (``company_column.column.by_line(...)[ENGAGEMENT_KEY]``, or None when there is no workbook):
    ``{"ef_source": text or None, "gwp": {"CH4": number, "N2O": number}}``."""

    cited = _workbook_value(state, "ef_source")
    gwp: dict[str, float] = {}
    for gas in _GWP_SET_OF:
        value = _workbook_value(state, f"gwp.{gas}")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            gwp[gas] = float(value)
    return {"ef_source": " ".join(cited.split()) if isinstance(cited, str) and cited.strip() else None, "gwp": gwp}


# --- the two comparisons ------------------------------------------------------------------------------------------------

def _clip(words: str) -> str:
    return words if len(words) <= _MAX_WORDS else words[:_MAX_WORDS - 1].rstrip() + "…"


def _identity(words: str) -> tuple[str | None, str | None, tuple[str, ...]]:
    """(loaded source id, database family, years) of some words. The family is None when the words name none, or more
    than one."""

    families = [name for name, pattern in _FAMILIES if pattern.search(words)]
    if "IPCC" in families and len(families) > 1:
        families.remove("IPCC")  # "EPA Hub 2025, IPCC AR5": the AR is not the database
    family = families[0] if len(families) == 1 else None
    return ef_source.normalise(words), family, tuple(sorted(set(_YEAR.findall(words))))


def _same_database(row: tuple[Any, ...], cited: tuple[Any, ...]) -> bool | None:
    """True or False when the two can be told apart or alike, None when they cannot be compared."""

    if row[0] is not None and cited[0] is not None:
        return bool(row[0] == cited[0])
    if row[1] is None or cited[1] is None:
        return None
    if row[1] != cited[1]:
        return False
    if len(row[2]) == 1 and len(cited[2]) == 1:
        return bool(row[2] == cited[2])
    return None


def _fingerprint(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _factor_issues(value: Any, facts: Mapping[str, Any]) -> list[Issue]:
    cited = facts.get("ef_source")
    if not isinstance(value, Mapping) or not isinstance(cited, str) or not cited.strip():
        return []
    words = " ".join(str(value.get(k) or "").strip() for k in ("database", "edition")).strip()
    words = " ".join(words.split())
    if not words:
        return []
    row, theirs = _identity(words), _identity(cited)
    if _same_database(row, theirs) is not False:
        return []
    message = (f"The company's statement names '{_clip(words)}', but its own workbook cites '{_clip(cited)}'. "
               "Check which database the company used.")
    return [Issue(MISMATCH, message, _fingerprint(MISMATCH, row, theirs))]


def implied_set(gwp: Mapping[str, float]) -> str | None:
    """The AR the workbook's GWP values are, when every value it gives is one set's and they all agree."""

    sets = set()
    for gas, value in gwp.items():
        found = _GWP_SET_OF.get(gas, {}).get(round(float(value), 4))
        if found is None:
            return None  # a value no set has: nothing can be said
        sets.add(found)
    return next(iter(sets)) if len(sets) == 1 else None


def _gwp_issues(value: Any, facts: Mapping[str, Any]) -> list[Issue]:
    if not isinstance(value, Mapping):
        return []
    issues: list[Issue] = []
    horizon, gwp_set = value.get("horizon"), value.get("set")
    if horizon in _BAD_HORIZONS:
        issues.append(Issue(NOT_100_YEAR, f"The time horizon is {horizon}. Sustentra calculates with 100-year GWP "
                                          "values only.", _fingerprint(NOT_100_YEAR, horizon)))
    gwp = facts.get("gwp") or {}
    implied = implied_set(gwp) if gwp else None
    if implied is not None and isinstance(gwp_set, str) and gwp_set in ("AR4", "AR5", "AR6") and gwp_set != implied:
        values = ", ".join(f"{gas} {gwp[gas]:g}" for gas in _GWP_SET_OF if gas in gwp)
        issues.append(Issue(MISMATCH, f"The company's statement names {gwp_set}, but the GWP values in its workbook "
                                      f"({values}) are {implied}. Check which AR the company used.",
                            _fingerprint(MISMATCH, gwp_set, implied, sorted(gwp.items()))))
    return issues


def issues_of(field_id: str, record: Mapping[str, Any], facts: Mapping[str, Any] | None) -> list[Issue]:
    """Every issue the row has now (resolved or not), the one that stops the calculation first."""

    if not has_issues(field_id) or record.get("removed"):
        return []
    value = current_value(record)
    if field_id.startswith(_FACTOR_PREFIXES):
        return _factor_issues(value, facts or {})
    return _gwp_issues(value, facts or {})


# --- Resolve ------------------------------------------------------------------------------------------------------------

def resolution_of(record: Mapping[str, Any], issue: Issue) -> Mapping[str, Any] | None:
    """The newest Resolve event for this issue as it is now (same code, same fingerprint), or None."""

    for event in reversed(record.get("history") or []):
        if (isinstance(event, Mapping) and event.get("action") == RESOLVE_ACTION and event.get("code") == issue.code
                and event.get("fingerprint") == issue.fingerprint):
            return event
    return None


def open_issues(field_id: str, record: Mapping[str, Any], facts: Mapping[str, Any] | None) -> list[Issue]:
    return [i for i in issues_of(field_id, record, facts) if resolution_of(record, i) is None]


def view(field_id: str, record: Mapping[str, Any], facts: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The row's ``issue`` on the page: the first open one, else the first resolved one, else None."""

    found = issues_of(field_id, record, facts)
    if not found:
        return None
    issue = next((i for i in found if resolution_of(record, i) is None), found[0])
    event = resolution_of(record, issue)
    by = event.get("by") if event else None
    return {"code": issue.code, "message": issue.message, "resolved": event is not None,
            "resolved_by": by if isinstance(by, Mapping) else None, "resolved_at": event.get("at") if event else None}


def clean_note(note: Any) -> str | None:
    if note is not None and not isinstance(note, str):
        raise review_field.ReviewInvalid("The note must be text.")
    return review_field.clean_reason(note)


def resolve(field_id: str, record: Mapping[str, Any], label: str, facts: Mapping[str, Any] | None, actor: Actor,
            now: datetime, note: Any = None) -> dict[str, Any]:
    """Resolve the row's first open issue: one history event, nothing else changes (the decision, the value and the
    calculation stay as they are). 409 when the row has no open issue."""

    text = clean_note(note)
    pending = open_issues(field_id, record, facts)
    if not pending:
        raise review_field.ReviewConflict(f"'{label}' has no open issue to resolve.")
    issue = pending[0]
    event: dict[str, Any] = {"at": stamp(now), "by": review_field.by(actor), "action": RESOLVE_ACTION,
                             "code": issue.code, "fingerprint": issue.fingerprint}
    if text:
        event["note"] = text
    out = copy.deepcopy(dict(record))
    out["history"] = review_field.fit([*record.get("history", []), event], out)
    if not out["history"] or out["history"][-1] != event:
        raise review_field.ReviewInvalid("This field's history is too long to record another change.")
    return out


def open_lines(field_ids: Iterable[str], stored: Mapping[str, Mapping[str, Any]], facts: Mapping[str, Any] | None,
               label_of: Mapping[str, str]) -> list[dict[str, str]]:
    """The lines (of a box) that have an open issue: ``{field_id, label, code, message}``, in the order given."""

    out = []
    for field_id in field_ids:
        record = stored.get(field_id)
        if record is None:
            continue
        for issue in open_issues(field_id, record, facts):
            out.append({"field_id": field_id, "label": label_of.get(field_id, field_id), "code": issue.code,
                        "message": issue.message})
    return out
