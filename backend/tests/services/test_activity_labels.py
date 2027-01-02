"""BE-12: every audit event type written anywhere in the code has a label and a sentence in the activity log.

The event types are found in the source, not listed here: the test walks ``backend/app`` and collects every string
passed as the event of a ``write_audit_event`` / ``_audit`` call, every ``"event_type"`` key of an event dict, every
``event = ...`` assignment and every ``EVENT_TYPES`` / ``AUDIT_EVENT_TYPES`` constant (following module constants by
name). A new event that is in none of ``EVENT_LABELS`` or ``NOT_ENGAGEMENT_EVENTS`` fails the test, with its name.
"""

from __future__ import annotations

import ast
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from backend.app.services import activity_log as log
from backend.app.services import activity_rows as rows
from backend.app.services.activity_words import Words

APP = Path(__file__).resolve().parents[2] / "app"
SHAPE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)+$")
DB_SHAPE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")  # ck_audit_logs_event_type_format
AUDIT_CALLS = {"write_audit_event", "write_audit_event_sync", "write_audit_event_in_own_transaction", "_audit",
               "_audit_prefill"}
# Strings that sit in an audit call's positional arguments but are not events (an action name, not an event type).
NOT_EVENTS = {"add_row", "remove_row", "move_only", "not_saved"}


def _strings(node: ast.AST | None, constants: dict[str, Any]) -> set[str]:
    """String constants an expression can evaluate to (through if-else, tuples, dicts and module constants)."""

    found: set[str] = set()
    if node is None:
        return found
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        found.add(node.value)
    elif isinstance(node, ast.Name) and node.id in constants:
        value = constants[node.id]
        found |= value if isinstance(value, set) else set()
    elif isinstance(node, ast.IfExp):
        found |= _strings(node.body, constants) | _strings(node.orelse, constants)
    elif isinstance(node, ast.Tuple | ast.List | ast.Set):
        for element in node.elts:
            found |= _strings(element, constants)
    elif isinstance(node, ast.Dict):
        for element in node.values:
            found |= _strings(element, constants)
    return found


def discover() -> set[str]:
    events: set[str] = set()
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        constants: dict[str, Any] = {}
        for node in tree.body:  # module-level NAME = "x" / ("x", "y") / {"k": "x"}
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                values = {v for v in _strings(node.value, constants) if SHAPE.match(v)}
                if values:
                    constants[name] = values
                if name in {"EVENT_TYPES", "AUDIT_EVENT_TYPES"}:
                    events |= values
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                callee = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
                if callee in AUDIT_CALLS:
                    for arg in node.args:
                        events |= _strings(arg, constants)
                    for keyword in node.keywords:
                        if keyword.arg in {"event", "event_type"}:
                            events |= _strings(keyword.value, constants)
            elif isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values, strict=True):
                    if isinstance(key, ast.Constant) and key.value == "event_type":
                        events |= _strings(value, constants)
            elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in {"event", "event_type"}
                                                       for t in node.targets):
                events |= _strings(node.value, constants)
    return {e for e in events if SHAPE.match(e)} - NOT_EVENTS


def test_the_discovery_finds_the_events_the_code_writes() -> None:
    found = discover()
    # a sample from each way an event reaches the log: a literal, a module constant, an if-else, a dict
    for known in ("comment_added", "request_created", "evidence_line_created", "engagement_archived",
                  "review_value_accepted", "review_values_bulk_accepted", "workpaper_exported", "login_success",
                  "methodology_decision", "calc_line_decision", "document_uploaded", "task_created"):
        assert known in found, known


def test_every_event_type_in_the_code_has_a_label_or_is_declared_not_engagement() -> None:
    unlabelled = sorted(discover() - set(log.EVENT_LABELS) - log.NOT_ENGAGEMENT_EVENTS)
    assert not unlabelled, (
        f"audit events with no label in services/activity_log.py EVENT_LABELS (add one, or add the event to "
        f"NOT_ENGAGEMENT_EVENTS if no engagement owns it): {unlabelled}")


def test_no_event_is_both_labelled_and_declared_not_engagement() -> None:
    assert not set(log.EVENT_LABELS) & log.NOT_ENGAGEMENT_EVENTS


def test_events_from_pull_requests_still_open_are_already_labelled() -> None:
    for name in ("signoff_signed", "signoff_cancelled", "request_reply_added", "request_reply_deleted",
                 "request_file_downloaded", "engagement_member_added", "engagement_member_removed"):
        assert name in log.EVENT_LABELS, name


def test_every_label_is_plain_and_every_event_makes_a_sentence_even_from_empty_metadata() -> None:
    ctx = log.Context(engagement_name="FY2024", documents={}, requests={}, lines={}, facilities={})
    for event, label in log.EVENT_LABELS.items():
        assert DB_SHAPE.match(event), event
        assert label and label == label.strip() and "claude" not in label.lower(), event
        row = {"id": "1", "event_type": event, "created_at": datetime(2030, 1, 1, tzinfo=UTC), "actor_user_id": "u",
               "actor_role": "org_member", "metadata": "{}", "actor_name": "Claire Quinn", "actor_email": None}
        [item] = log.build_items([row], ctx, "e1")
        assert item["label"] == label and item["summary"].startswith("Claire Q.") or event.startswith("methodology_prefill")
        assert item["summary"].strip() and "claude" not in item["summary"].lower()
        assert item["target"]["type"] and item["target"]["id"]


def test_actor_kinds_and_initials() -> None:
    ctx = log.Context("E", {}, {}, {}, {})
    base = {"id": "1", "event_type": "request_sent", "created_at": datetime(2030, 1, 1, tzinfo=UTC), "metadata": {},
            "actor_email": "x@y.test"}
    client = log.build_items([{**base, "actor_user_id": "u", "actor_role": "client", "actor_name": "Dana Lee"}], ctx, "e")[0]
    assert client["actor"] == {"name": "Dana Lee", "initials": "DL", "role": "client", "kind": "client",
                               "user_id": "u"}
    system = log.build_items([{**base, "actor_user_id": None, "actor_role": None, "actor_name": None}], ctx, "e")[0]
    assert system["actor"]["kind"] == "system" and system["actor"]["user_id"] is None
    erased = log.build_items([{**base, "actor_user_id": "u", "actor_role": "org_member", "actor_name": None,
                               "actor_email": None}], ctx, "e")[0]
    assert erased["actor"]["name"] == "Deleted user" and erased["actor"]["kind"] == "team"
    assert erased["actor"]["user_id"] == "u"  # the id outlives the name, so "Everyone" can still list the actor
    assert log.initials("Madonna") == "MA" and log.initials("") == "" and log.initials("@._-") == "" and log.initials("a.b@c") == "AC"
    assert log.short_name("Claire Quinn") == "Claire Q." and log.short_name("Madonna") == "Madonna"


def test_document_decision_sentences_and_kinds() -> None:
    from backend.app.api.workpaper_items import document_decision_kind as kind

    assert kind({}, {"disposition": "withdrawn"}) == "withdraw"
    assert kind({"disposition": "withdrawn"}, {}) == "restore"
    assert kind({}, {"relationships": [{"kind": "supersedes", "otherDocumentId": "d2"}]}) == "supersede"
    old = {"relationships": [{"kind": "superseded_by", "otherDocumentId": "d3"}]}
    assert kind({}, old) == "superseded" and kind(old, {}) == "unmark"
    dup = {"relationships": [{"kind": "duplicate", "otherDocumentId": "d2"}]}
    rep = {"relationships": [{"kind": "supersedes", "otherDocumentId": "d2"}]}
    assert kind(dup, {}) == "unmark" and kind(rep, {"relationships": []}) == "unmark"
    assert kind({"x_note_y": 1}, {"x_note_y": 2}) == "update"  # only the note keys count
    assert kind({}, {"relationships": "junk", "note": "x"}) == "note"  # hostile shapes never raise
    assert kind({"relationships": [None, 3]}, {"relationships": [{"kind": "x"}]}) == "relationship"
    assert kind({"a": 1}, {"a": 1}) == "update"
    ctx = log.Context("E", {"d1": "bill.pdf"}, {}, {}, {})
    base = {"id": "1", "event_type": "document_decision_saved", "created_at": datetime(2030, 1, 1, tzinfo=UTC),
            "actor_user_id": "u", "actor_role": "org_member", "actor_name": "Claire Quinn", "actor_email": None}
    said = {}
    for decision in ("withdraw", "restore", "duplicate", "supersede", "superseded", "unmark", "note", "relationship", "nonsense", None):
        row = {**base, "metadata": {"kind": "document", "item_key": "d1", "document_id": "d1", "decision": decision}}
        [item] = log.build_items([row], ctx, "e1")
        said[decision] = item["summary"]
        assert item["label"] == "Document decision" and item["target"] == {"type": "document", "id": "d1", "name": "bill.pdf"}
    assert said["withdraw"] == "Claire Q. withdrew bill.pdf"
    assert said["duplicate"] == "Claire Q. marked bill.pdf as a duplicate"
    assert said["supersede"] == "Claire Q. marked bill.pdf as replacing another document"
    assert said["superseded"] == "Claire Q. marked bill.pdf as replaced by another document"
    assert said["unmark"] == "Claire Q. removed the duplicate/replacing mark from bill.pdf"
    assert said["nonsense"] == said[None] == "Claire Q. saved changes to bill.pdf"


def test_every_event_type_in_the_code_has_a_step_and_plain_words_on_the_page() -> None:
    """PRO-199: a new event with no step, or no words of its own on the Activity log page, fails here by name."""

    events = sorted((discover() | set(log.EVENT_LABELS)) - log.NOT_ENGAGEMENT_EVENTS)
    assert not [e for e in events if e not in rows.STEP_OF], "audit events with no step in services/activity_rows.py"
    assert set(rows.STEP_OF.values()) <= set(rows.STEPS)
    words = Words(log.Context("FY2024", {}, {}, {}, {}), {}, {})
    unworded = []
    for event in events:
        for actor in ("u", None):
            row = {"id": "1", "event_type": event, "actor_user_id": actor, "metadata": {}, "created_at": None}
            action, detail = words.row(row)
            if action == log.label_for(event):
                unworded.append(event)
            assert action and "claude" not in f"{action} {detail}".lower(), event
            assert "None" not in f"{action} {detail}", event
    assert not unworded, f"audit events with no words in services/activity_words.py: {sorted(set(unworded))}"
