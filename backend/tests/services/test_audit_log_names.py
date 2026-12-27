"""PRO-125: the organization audit log (frontend ``features/admin/AuditLog.tsx``) names every event the backend can
write. The events are those the source walk of ``test_activity_labels`` finds, plus every event the activity log lists
(labelled there, or declared not an engagement's)."""

from __future__ import annotations

import re
from pathlib import Path

from backend.app.services import activity_log as log
from backend.tests.services.test_activity_labels import discover

SCREEN = Path(__file__).resolve().parents[3] / "frontend" / "features" / "admin" / "AuditLog.tsx"


def screen_names() -> dict[str, str]:
    source = SCREEN.read_text(encoding="utf-8")
    block = source.split("const EVENT_LABELS", 1)[1].split("\n};", 1)[0]
    return dict(re.findall(r'^  ([a-z][a-z0-9_]*): "([^"]+)",$', block, re.M))


def test_every_event_the_backend_writes_has_a_name_in_the_organization_audit_log() -> None:
    names = screen_names()
    events = discover() | set(log.EVENT_LABELS) | log.NOT_ENGAGEMENT_EVENTS
    unnamed = sorted(events - set(names))
    assert not unnamed, f"audit events with no name in features/admin/AuditLog.tsx EVENT_LABELS: {unnamed}"


def test_the_names_are_plain_words_and_tell_events_apart() -> None:
    names = screen_names()
    assert all("_" not in name and "claude" not in name.lower() for name in names.values())
    assert len(set(names.values())) == len(names), "two events share one name in the filter list"
