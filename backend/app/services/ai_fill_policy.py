"""Where Sustentra's AI may fill a field the rules left empty (per type and shape).

Pure and small. A document type that is not in the table keeps today's behaviour (any field may be filled) and is
logged once per run so it can be added. A value Sustentra's AI suggested is always pending until a person accepts
it, so this rule never moves a calculated number; it only decides what is offered.

A field whose latest decision on a previous read is an accept (or an edit) of a value Sustentra's AI suggested is
"grandfathered": it may be asked again, so a re-read keeps offering what a person already accepted."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from backend.app.reference.ai_fill_policy_loader import AiFillPolicy, ShapeRule, default_policy
from backend.app.services.reviewed_evidence import record_identity, record_key_of, without_retracted

logger = logging.getLogger(__name__)

AI_SUGGESTED = "ai_suggested"
OPEN = ShapeRule(True)  # today's behaviour: every field


def _record_index(container: Mapping[str, Any]) -> int | None:
    index = container.get("record_index")
    return int(index) if isinstance(index, int) and not isinstance(index, bool) else None


@dataclass(frozen=True)
class Grandfather:
    """The (record, field) pairs a person accepted from Sustentra's AI. ``everything``: the decisions could not be
    read, so nothing is narrowed (today's behaviour) rather than risk voiding an accepted value."""

    keys: frozenset[tuple[str | None, int | None, str]] = frozenset()
    everything: bool = False

    def has(self, field_name: str, record_key: str | None, record_index: int | None) -> bool:
        if self.everything:
            return True
        identity = record_identity(record_key)
        for held_identity, held_index, held_field in self.keys:
            if held_field != field_name:
                continue
            if identity and held_identity:  # both name the record (hint and period): that decides, whatever the number
                if identity == held_identity:
                    return True
            elif held_index == record_index:  # a key on one side only, or none (or just r7): the record number
                return True
        return False

    def fingerprint(self) -> list[Any]:
        return [self.everything, sorted(f"{i}|{n}|{f}" for i, n, f in self.keys)]


NONE = Grandfather()
UNREADABLE = Grandfather(everything=True)


def grandfathered(decisions: Iterable[Mapping[str, Any]]) -> Grandfather:
    """The pairs whose latest decision (oldest first, retractions applied) accepted or edited an AI suggestion."""

    latest: dict[tuple[str | None, int | None, str], bool] = {}
    for decision in without_retracted([dict(d) for d in decisions]):
        snapshot = decision.get("candidate_snapshot")
        if not isinstance(snapshot, dict) or not snapshot:
            continue
        field_name = str(snapshot.get("field_name") or decision.get("field_name") or "")
        if not field_name:
            continue
        identity = record_identity(record_key_of(snapshot))
        index = _record_index(snapshot)
        key = (identity, index, field_name)  # both kept: a re-read may lack the key, or the number may move
        flags = snapshot.get("validation_flags") or []
        latest[key] = decision.get("decision") in ("accepted", "edited") and AI_SUGGESTED in flags
    return Grandfather(frozenset(k for k, kept in latest.items() if kept))


def shape_rule(type_id: str | None, multi: bool, policy: AiFillPolicy | None = None) -> ShapeRule | None:
    """The rule for this type and shape; None when the type is not in the table (fail open)."""

    policy = policy or default_policy()
    rule = policy.types.get(str(type_id))
    if rule is None:
        return None
    return rule.multi if multi else rule.single


def rule_for_run(type_id: str | None, multi: bool, policy: AiFillPolicy | None = None) -> ShapeRule:
    """The rule to apply for one document's run. An unlisted type gets today's behaviour (any field) and is logged
    once, so it can be added to the table."""

    rule = shape_rule(type_id, multi, policy)
    if rule is None:
        logger.info("ai fill policy: type %s is not in the table; Sustentra's AI may fill any field", type_id)
        return OPEN
    return rule


def allows(rule: ShapeRule, grandfather: Grandfather, field_name: str, record_key: str | None,
           record_index: int | None) -> bool:
    return rule.allows(field_name) or grandfather.has(field_name, record_key, record_index)


def fingerprint(policy: AiFillPolicy | None = None) -> str:
    """Changes whenever the table does, so a saved or cached read made under another table is never reused."""

    policy = policy or default_policy()
    text = repr((policy.version, policy.source, sorted(policy.families.items()),
                 sorted((t, r.single.everything, sorted(r.single.fields), r.multi.everything, sorted(r.multi.fields))
                        for t, r in policy.types.items())))
    return hashlib.sha256(text.encode()).hexdigest()[:12]
