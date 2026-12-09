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


def record_exact_copy(org_id: str, document: dict[str, Any], copies: dict[str, str]) -> None:
    """The system set an uploaded file aside because it repeats a document already in the engagement (B6): one
    automatic event naming the copy and the document that counts, by id. Nothing when the file counts (it is not a
    copy, or the original it repeats was set aside by a reviewer, so this file is the one that counts). ``copies``:
    the engagement's ``exact_copies`` including this file. Best effort, never raises."""

    document_id = str(document.get("document_id"))
    if not document.get("exact_duplicate_of"):
        return
    try:
        from backend.app.services.reviewed_evidence import add_exact_copies, set_aside_reason, superseded_ids

        decisions = add_exact_copies(_stored_document_decisions(str(document.get("engagement_id"))), copies)
        if set_aside_reason(decisions, document_id, superseded_ids(decisions)) != "duplicate":
            return
        rels = (decisions.get(document_id) or {}).get("relationships") or []
        counting = next((r["otherDocumentId"] for r in rels if r.get("exact")), None)
        if counting:
            record_automatic(DOCUMENT_EXACT_COPY_SET_ASIDE, org_id, document, original_document_id=str(counting))
    except Exception as exc:
        logger.error("document_audit_not_written", extra={"audit_event": DOCUMENT_EXACT_COPY_SET_ASIDE,
                                                          "error_type": type(exc).__name__})


def _stored_document_decisions(engagement_id: str) -> dict[str, dict[str, Any]]:
    """The reviewers' saved per-document decisions of an engagement, read in the request's tenant scope."""

    import uuid

    from sqlalchemy import text

    from backend.app.core.db import get_sync_engine, tenant_transaction
    from backend.app.core.s1_scope import current_scope

    try:
        engagement = uuid.UUID(engagement_id)
    except ValueError:
        return {}  # not an engagement id: no decisions can exist for it
    with tenant_transaction(current_scope(), get_sync_engine()) as connection:
        rows = connection.execute(
            text("SELECT item_key, payload FROM workpaper_items WHERE engagement_id = :e AND kind = 'document'"),
            {"e": engagement}).all()
    return {str(r.payload.get("documentId") or r.item_key): r.payload for r in rows}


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
