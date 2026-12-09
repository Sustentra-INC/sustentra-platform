"""Audit events for what happens to a document: it is uploaded, its original file is downloaded, a read is asked for.

These routes run in the threadpool on the S1 stores, so the event is written in its own short transaction
(``write_audit_event_in_own_transaction``), not with the document's. The event is best effort: the document is
already stored (or the file already served), and refusing the caller over a lost log line would be worse than the
gap. A failure is logged with its type only (a SQL error carries its parameters) and shows in the metrics.

The event names the engagement as its target and carries ids only, never the file name: the activity log resolves
the name when it is read, so a rename or delete is reflected and nothing personal is stored twice.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import Request

from backend.app.core.auth import CurrentUser
from backend.app.services.audit_log import write_audit_event_in_own_transaction

logger = logging.getLogger("sustentra.audit")

DOCUMENT_UPLOADED = "document_uploaded"
DOCUMENT_DOWNLOADED = "document_downloaded"
DOCUMENT_READ_REQUESTED = "document_read_requested"
DOCUMENT_TYPE_CONFIRMED = "document_type_confirmed"
DOCUMENT_EXACT_COPY_SET_ASIDE = "document_exact_copy_set_aside"  # B6: the system set an exact copy of a file aside
EVENT_TYPES = (DOCUMENT_UPLOADED, DOCUMENT_DOWNLOADED, DOCUMENT_READ_REQUESTED, DOCUMENT_TYPE_CONFIRMED,
               DOCUMENT_EXACT_COPY_SET_ASIDE)


def record_exact_copy(user: CurrentUser | None, org_id: str, document: dict[str, Any]) -> None:
    """The system set an uploaded file aside because it repeats a document already in the engagement (B6): one
    automatic event naming the copy and its original by id. Nothing when the document is not an exact copy."""

    original = document.get("exact_duplicate_of")
    if original:
        record_automatic(DOCUMENT_EXACT_COPY_SET_ASIDE, org_id, document, original_document_id=str(original))



def record(event: str, request: Request | None, user: CurrentUser, document: dict[str, Any], **extra: Any) -> None:
    """Write one document event for the document's engagement; never raises."""

    engagement_id = document.get("engagement_id")
    if not engagement_id:  # a document no engagement owns cannot be shown in an engagement's log
        return
    try:
        write_audit_event_in_own_transaction({
            "event_type": event,
            "org_id": document.get("org_id") or user.org_id,
            "actor_user_id": user.id,
            "actor_role": user.role,
            "target_type": "engagement",
            "target_id": str(engagement_id),
            "request_id": getattr(request.state, "request_id", None) if request is not None else None,
            "ip_address": (request.client.host if request.client else None) if request is not None else None,
            "user_agent": request.headers.get("user-agent") if request is not None else None,
            "metadata": {"document_id": str(document.get("document_id")), **extra},
        })
    except Exception as exc:
        logger.error("document_audit_not_written", extra={"audit_event": event, "error_type": type(exc).__name__})


def record_automatic(event: str, org_id: str, document: dict[str, Any], **extra: Any) -> None:
    """One document event the system writes with no signed-in person (a part split off an uploaded file, read by the
    background reader): no actor, ``automatic``. Never raises."""

    engagement_id = document.get("engagement_id")
    if not engagement_id:
        return
    try:
        write_audit_event_in_own_transaction({
            "event_type": event,
            "org_id": org_id,
            "actor_user_id": None,
            "actor_role": "system",
            "target_type": "engagement",
            "target_id": str(engagement_id),
            "request_id": None,
            "ip_address": None,
            "user_agent": None,
            "metadata": {"document_id": str(document.get("document_id")), "automatic": True, **extra},
        })
    except Exception as exc:
        logger.error("document_audit_not_written", extra={"audit_event": event, "error_type": type(exc).__name__})
