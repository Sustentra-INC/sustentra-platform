"""The agreement check: Sustentra's AI reads a document a second time, independently, and every value the rules read is
labelled by whether the two readings agree.

The rules stay the source of every value. After the rules and the usual AI read, one more AI read runs per document
(``AiExtraction.assist(..., check=...)``: the independent path the accuracy test measured, asking the rules' fields
only). Each value the rules read, matched by candidate id, gets a state on the extraction result's item (JSON, no
migration):

* ``agree``: the AI read the same value (production's own number, unit, date and name normalisation, below);
* ``disagree``: the AI read another value. It carries the AI's value and raises the existing ``ai_disagrees`` flag (with
  ``ai_alternative``), so Accept all leaves it for a person (``review_bulk_service``). Nothing else is flagged;
* ``ai_silent``: the AI gave nothing for it (or a value that does not read as the field's type, or a masked number);
* ``not_checked``: the AI did not read it (the spend stopped at 80% of the monthly limit, the document's call limit, a
  failed call, no text). Never a flag, never a warning.

The state lives in its own key (``ai_check``), never in ``validation_flags``: ``agree``, ``ai_silent`` and
``not_checked`` change nothing anywhere. A check that stops adds no "read in part" warning, so a document is never held
(partly read) because of it, and Accept all, export and sign-off do not wait on it. The check never writes a rule
value, a unit, a record, a record key or a candidate id, and nothing a calculation reads looks at ``ai_check``: with
the check on or off the numbers are the same, except through the ``ai_disagrees`` hold a person decides.

A re-read is a new pipeline run: its result has no states, and the check labels it afresh (``apply`` replaces what an
older check wrote, never merges it). Off (``AI_AGREEMENT_CHECK_ENABLED``, the default) nothing here runs, is stored or
is shown.

Counts and codes only are logged; no value, quote or file name.
"""

from __future__ import annotations

import copy
import logging
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from backend.app.core.config import Settings, get_settings
from backend.app.domain import fuel_units
from backend.app.domain.refrigerants import parse_mass
from backend.app.services.ai_extraction import (
    AI_DISAGREES,
    AI_SUGGESTED,
    NUMERIC_TYPES,
    AiExtraction,
    AssistOutcome,
    CheckPlan,
    same_value,
)
from backend.app.services.ai_locator import norm
from backend.app.services.ai_record_fill import PLACEMENT_FIELDS, CheckCoverage
from backend.app.services.extraction_candidate_service import _DATE_VALUE_TYPES

logger = logging.getLogger(__name__)

KEY = "ai_check"
SUMMARY_KEY = "ai_check_summary"
VERSION = 1
AGREE, DISAGREE, AI_SILENT, NOT_CHECKED = "agree", "disagree", "ai_silent", "not_checked"
STATES = (AGREE, DISAGREE, AI_SILENT, NOT_CHECKED)

# not_checked / ai_silent reasons
CAP_REACHED, CHECK_LIMIT, READ_STOPPED, NO_TEXT, AI_OFF, UNPARSEABLE, NOT_ASKED = (
    "cap_reached", "check_limit", "read_stopped", "no_text", "ai_off", "unparseable", "not_asked")
# disagree kinds
KIND_VALUE, KIND_OTHER_QUANTITY, KIND_UNIT = "value", "other_quantity", "unit"

_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}")
_MASKED = re.compile(r"[*•●]{2,}|(?<![A-Za-z])[xX]{3,}")
_AI_SUFFIX = re.compile(r"::ai\d+$")


def enabled(settings: Settings | None = None) -> bool:
    """Whether the agreement check is on (``AI_AGREEMENT_CHECK_ENABLED``, default off). Every read surface and the
    pipeline ask this, so with it off nothing new is run, stored or shown."""

    return bool((settings or get_settings()).ai_agreement_check_enabled)


def state_of(item: Mapping[str, Any] | None) -> str:
    """The state of a stored item; an item with no ``ai_check`` (a run from before the check, or with it off) reads as
    ``not_checked``."""

    found = (item or {}).get(KEY)
    state = found.get("state") if isinstance(found, Mapping) else None
    return str(state) if state in STATES else NOT_CHECKED


# --- comparing one value -----------------------------------------------------------------------------------------

def _has_value(item: Mapping[str, Any]) -> bool:
    return item.get("normalized_value") is not None or item.get("raw_value") is not None


def _in_unit(value: Any, unit: str, target: str) -> float | None:
    """``value`` of ``unit`` in ``target`` (units of the same kind: fuel volumes and masses, energy; refrigerant
    masses in lb, kg, oz and g), by production's own factors (``fuel_units``, ``refrigerants.parse_mass``), or None when
    the two have no fixed-factor conversion (ccf and therm, klb and MMBtu)."""

    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    wanted = fuel_units.canonical_unit(target, True) or target
    have = fuel_units.canonical_unit(unit, True) or unit
    try:
        return fuel_units.convert_exact(number, have, wanted)
    except fuel_units.UnitError:
        pass
    mass = parse_mass(f"{value} {unit}")  # ounces and grams, as the refrigerant reader reads them
    if mass is None:
        return None
    try:
        return fuel_units.convert_exact(mass.value, mass.unit, wanted)
    except fuel_units.UnitError:
        return None


def _quantity_kind(rule: Mapping[str, Any], ai: Mapping[str, Any]) -> str | None:
    """None when the two quantities agree, else what differs (``value`` or ``other_quantity``)."""

    r_unit, a_unit = rule.get("unit"), ai.get("unit")
    if same_value(rule.get("normalized_value"), ai.get("normalized_value"), r_unit, a_unit):
        return None
    if r_unit and a_unit and norm(str(r_unit)) != norm(str(a_unit)):
        moved = _in_unit(ai.get("normalized_value"), str(a_unit), str(r_unit))
        if moved is not None:
            return None if same_value(rule.get("normalized_value"), moved) else KIND_VALUE
        # No fixed-factor conversion (ccf and therm, klb and MMBtu): the same printed number in another unit is a unit
        # disagreement, a different printed number is another quantity.
        if same_value(rule.get("raw_value"), ai.get("raw_value")):
            return KIND_UNIT
        return KIND_OTHER_QUANTITY
    return KIND_VALUE


# Fields that hold a name or free text: one side a whole-token prefix of the other agrees. Every other string (account,
# meter, invoice, equipment and vehicle ids, fuel type) must match exactly after spaces, dashes and case are ignored.
NAME_FIELDS = frozenset({"supplier_name", "merchant_or_supplier", "facility_name", "service_address", "technician_name",
                         "customer_name"})


def _id_key(text: str) -> str:
    return re.sub(r"[\s\-]+", "", norm(text))


def _tokens(text: str) -> list[str]:
    return re.sub(r"[^\w\s-]", " ", norm(text)).split()


def _name_agrees(a: str, b: str) -> bool:
    """Case and spacing ignored; one side a whole-token prefix of the other counts ("POLAR RIDGE" and "POLAR RIDGE
    Refrigeration"). A different name does not."""

    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return long_[: len(short)] == short


def compare(rule: Mapping[str, Any], ai_values: Sequence[Mapping[str, Any]], value_type: str | None) -> dict[str, Any]:
    """The ``ai_check`` of one value the rules read, given the AI's values for the same candidate id (none: silent)."""

    if not ai_values:
        return _label(AI_SILENT)
    numeric = value_type in NUMERIC_TYPES
    dated = value_type in _DATE_VALUE_TYPES
    usable: list[Mapping[str, Any]] = []
    for value in ai_values:
        text = str(value.get("normalized_value"))
        if dated and not _ISO_DAY.match(text):
            continue  # "October 1": no year, not a date
        if not numeric and not dated and _MASKED.search(text) and not _MASKED.search(str(rule.get("normalized_value"))):
            continue  # a masked number (****4410) against a printed one is never a disagreement
        usable.append(value)
    if not usable:
        return _label(AI_SILENT, reason=UNPARSEABLE)
    kind: str | None = KIND_VALUE
    for value in usable:
        if numeric:
            kind = _quantity_kind(rule, value)
        elif dated:
            kind = None if str(rule.get("normalized_value"))[:10] == str(value.get("normalized_value"))[:10] else KIND_VALUE
        else:
            r, a = rule.get("normalized_value"), value.get("normalized_value")
            same = same_value(r, a) or (
                isinstance(r, str) and isinstance(a, str)
                and (_name_agrees(r, a) if rule.get("field_name") in NAME_FIELDS else _id_key(r) == _id_key(a)))
            kind = None if same else (KIND_UNIT if rule.get("field_name") == "activity_unit" else KIND_VALUE)
        if kind is None:
            return _label(AGREE)
    first = usable[0]
    return {"v": VERSION, "state": DISAGREE, "kind": kind or KIND_VALUE, "ai_value": first.get("normalized_value"),
            "ai_unit": first.get("unit")}


def _label(state: str, reason: str | None = None) -> dict[str, Any]:
    return {"v": VERSION, "state": state, **({"reason": reason} if reason else {})}


# --- labelling a document ----------------------------------------------------------------------------------------

def _base_id(candidate_id: str) -> str:
    return _AI_SUFFIX.sub("", candidate_id)


def labels_for(rule_result: Mapping[str, Any], ai_result: Mapping[str, Any], coverage: CheckCoverage,
               targets: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """candidate id -> ``ai_check``, for every value the rules read. ``ai_result``: the independent read's result (its
    candidates are the rules' own, emptied and filled by the AI: same ids, record indexes and keys)."""

    types = {str(t.get("field_id")): str(t.get("value_type") or "") for t in targets}
    found: dict[str, list[Mapping[str, Any]]] = {}
    for item in ai_result.get("items") or []:
        if AI_SUGGESTED in (item.get("validation_flags") or ()) and _has_value(item) and item.get("candidate_id"):
            found.setdefault(_base_id(str(item["candidate_id"])), []).append(item)
    out: dict[str, dict[str, Any]] = {}
    for item in rule_result.get("items") or []:
        cid = item.get("candidate_id")
        if not cid or not _has_value(item):
            continue
        cid = str(cid)
        values = found.get(cid, [])
        if values:
            out[cid] = compare(item, values, types.get(str(item.get("field_name"))))
            continue
        reason = _unread_reason(item, coverage, types)
        out[cid] = _label(NOT_CHECKED, reason) if reason else _label(AI_SILENT)
    return out


def _unread_reason(item: Mapping[str, Any], coverage: CheckCoverage, types: Mapping[str, str]) -> str | None:
    """Why the AI did not read this value (a ``not_checked`` reason), or None when it was read and gave nothing."""

    name = str(item.get("field_name"))
    if name not in types:
        return NOT_ASKED  # not a field the AI is asked about
    if coverage.records is None:  # one record, or a read that never started: the whole read is the unit
        return coverage.stop
    if name in PLACEMENT_FIELDS:
        return NOT_ASKED  # a record's facility, address and dates are never asked of the AI
    record = item.get("record_index")
    status = coverage.records.get(int(record)) if isinstance(record, int) and not isinstance(record, bool) else None
    if status == "read":
        return None
    return status or NOT_ASKED


def summary_of(labels: Mapping[str, Mapping[str, Any]], coverage: CheckCoverage, rule_result: Mapping[str, Any]
               ) -> dict[str, Any]:
    """Counts and codes only (the Activity log and the app log never hold a value)."""

    counts = Counter(str(label["state"]) for label in labels.values())
    by_id = {str(i.get("candidate_id")): i for i in rule_result.get("items") or []}
    records = {i.get("record_index") for i in by_id.values() if _has_value(i)}
    read = {by_id[cid].get("record_index") for cid, label in labels.items()
            if cid in by_id and label["state"] != NOT_CHECKED}
    return {"v": VERSION, **{state: counts[state] for state in STATES},
            "records_total": len(records), "records_checked": len(read), "stopped": coverage.stop}


def apply(result: Mapping[str, Any], labels: Mapping[str, Mapping[str, Any]], summary: Mapping[str, Any],
          ai_items: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """The extraction result with the states written in (the input is not changed). What an older check wrote is
    replaced, never merged: its ``ai_check`` goes, and so does a flag and alternative it raised. A disagreement raises
    ``ai_disagrees`` and ``ai_alternative`` exactly as the usual AI read does and never changes a value."""

    out = copy.deepcopy(dict(result))
    for item in out.get("items") or []:
        old = item.pop(KEY, None)
        if isinstance(old, Mapping) and old.get("flag_by_check"):
            item["validation_flags"] = [f for f in item.get("validation_flags") or [] if f != AI_DISAGREES]
            item.pop("ai_alternative", None)
    for item in out.get("items") or []:
        label = labels.get(str(item.get("candidate_id")))
        if label is None:
            continue
        label = dict(label)
        flags = list(item.get("validation_flags") or [])
        if label["state"] != DISAGREE and AI_DISAGREES in flags and isinstance(item.get("ai_alternative"), Mapping):
            # the usual read already saw another value here: the two readings agree on that
            alternative = item["ai_alternative"]
            label = {"v": VERSION, "state": DISAGREE, "kind": KIND_VALUE, "ai_value": alternative.get("value"),
                     "ai_unit": alternative.get("unit")}
        elif label["state"] == DISAGREE and AI_DISAGREES not in flags:
            flags.append(AI_DISAGREES)
            item["validation_flags"] = flags
            item["ai_alternative"] = {"value": label.get("ai_value"), "unit": label.get("ai_unit"),
                                      "source_reference": (ai_items or {}).get(str(item.get("candidate_id")), {}).get(
                                          "source_reference") or {}}
            label["flag_by_check"] = True
        item[KEY] = label
    out[SUMMARY_KEY] = dict(summary)
    return out


def run(ai: AiExtraction, *, settings: Settings, parser_output: dict[str, Any], rule_result: dict[str, Any],
        result: dict[str, Any], targets: Sequence[Mapping[str, Any]], canonical_type_id: str, file_name: str,
        org_id: str, engagement_id: str, started: float | None) -> dict[str, Any]:
    """``result`` (the extraction result as the usual read left it) with the agreement check written in. ``rule_result``:
    what the rules alone read (the check labels those values, and the AI is shown none of them). Never raises: a
    check that cannot run labels nothing and the document is as it was."""

    plan = CheckPlan(cap_usd=settings.ai_monthly_cap_usd * settings.ai_agreement_check_cap_fraction,
                     max_calls=settings.ai_agreement_check_max_calls)
    try:
        outcome: AssistOutcome = ai.assist(
            parser_output=parser_output, extraction_result=rule_result, extraction_targets=targets,
            canonical_type_id=canonical_type_id, file_name=file_name, org_id=org_id, engagement_id=engagement_id,
            started=started, check=plan)
        coverage = outcome.check or CheckCoverage(stop=NOT_ASKED)
        labels = labels_for(rule_result, outcome.result, coverage, targets)
        ai_items = {_base_id(str(i["candidate_id"])): i for i in outcome.result.get("items") or []
                    if i.get("candidate_id") and AI_SUGGESTED in (i.get("validation_flags") or ())}
        summary = summary_of(labels, coverage, rule_result)
        logger.info("ai value check: agree=%d disagree=%d ai_silent=%d not_checked=%d stopped=%s calls=%d "
                    "cost_microusd=%d", summary[AGREE], summary[DISAGREE], summary[AI_SILENT], summary[NOT_CHECKED],
                    coverage.stop, coverage.calls, outcome.cost_microusd)
        return apply(result, labels, summary, ai_items)
    except Exception as exc:  # the pipeline goes on as without the check; the type only is logged
        logger.warning("ai value check: failed (%s)", type(exc).__name__)
        return result


# --- what the read surfaces show ---------------------------------------------------------------------------------

def counts_of(fields: Iterable[Any]) -> dict[str, int]:
    """The states of the rule values still waiting for a decision (``ReviewedField``: ``counts_as_value``, unreviewed,
    read by the rules, not pending from Sustentra's AI), and how many of them are ``disagree``."""

    counts = dict.fromkeys(STATES, 0)
    for field_ in fields:
        if not field_.counts_as_value or field_.status != "unreviewed" or field_.ai_pending \
                or field_.extracted in (None, ""):
            continue
        state = field_.ai_check if field_.ai_check in STATES else NOT_CHECKED
        counts[state] += 1
    return counts


def row_counts(records: Iterable[Any]) -> dict[str, Any]:
    """A tree row's ``ai_check`` counts and ``ai_disagrees_open`` over its records."""

    counts = counts_of(f for record in records for f in record.fields.values())
    return {"ai_check": counts, "ai_disagrees_open": counts[DISAGREE]}


def agreed_count(items: Iterable[Mapping[str, Any]], accepted_ids: Iterable[str]) -> int:
    """How many of the accepted values the two readings agreed on (Accept all's ``agreed``)."""

    wanted = {str(i) for i in accepted_ids}
    return sum(1 for item in items if str(item.get("candidate_id")) in wanted and state_of(item) == AGREE)
