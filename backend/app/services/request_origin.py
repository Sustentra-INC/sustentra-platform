"""Where a document came from when it was saved or replaced from a request reply's file (BE-7).

The provenance is kept on the document's own decision (its ``workpaper_items`` item, kind ``document``) under ``origin``:

    {"kind": "request_reply", "action": "saved" | "replaced", "ask_id", "reply_id", "file_id",
     "saved_by" (user id), "saved_by_name", "saved_at" (ISO 8601 UTC), "replaced_document_id" (replaced only),
     "folder_path" (labels) and "replaced_name" (as the thread's line said them; absent on earlier saves),
     "listed_until_opened" (true: listed and marked until each user opens it; absent on earlier saves, which are
     only while their values wait)}

It is written only by the save and replace actions and kept by the generic document save (``PUT /workpaper-items``),
so a stale tab cannot drop it. Pure functions: the Evidence tree reads them from the decisions it already holds.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any

UPLOAD_NAMESPACE = uuid.UUID("5d0f2c1e-7a3b-4c52-9e0d-0b7e3a1f6c44")
ORIGIN_KEY = "origin"
ORIGIN_KIND = "request_reply"
SAVED = "saved"
REPLACED = "replaced"
LISTED_UNTIL_OPENED = "listed_until_opened"
# A relationship the replace action adds to the NEW document's decision (``supersedes`` the old one). The marker lets
# the generic save keep it: the other relationships stay the reviewers' to edit.
RELATIONSHIP_ORIGIN = ORIGIN_KIND


def upload_id_of(file_id: Any) -> str:
    """The upload id the document made from a reply file carries (derived from the file's id, so a retry of the save
    finds the same document, and the file's cached AI answers find the document's first read)."""

    return str(uuid.uuid5(UPLOAD_NAMESPACE, str(file_id)))


def origin_of(decision: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The decision's request origin when it is well formed, else None (stored data is trusted less than a request)."""

    value = (decision or {}).get(ORIGIN_KEY)
    if not isinstance(value, dict) or value.get("kind") != ORIGIN_KIND or value.get("action") not in (SAVED, REPLACED):
        return None
    if not all(isinstance(value.get(k), str) and value[k] for k in ("ask_id", "reply_id", "file_id", "saved_at")):
        return None
    return value


def listed_until_opened(origin: Mapping[str, Any]) -> bool:
    return origin.get(LISTED_UNTIL_OPENED) is True


def origins(decisions: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """document id -> origin, for every document that came from a request."""

    found = {document_id: o for document_id, d in decisions.items() if (o := origin_of(d)) is not None}
    return found


def document_of_file(decisions: Mapping[str, Mapping[str, Any]], file_id: str) -> tuple[str, dict[str, Any]] | None:
    """The document a reply file was already saved or replaced as (id, origin), or None."""

    for document_id, origin in origins(decisions).items():
        if origin["file_id"] == file_id:
            return document_id, origin
    return None


def placed_files(decisions: Mapping[str, Mapping[str, Any]],
                 path_of_key: Callable[[Any], Sequence[str]]) -> dict[str, dict[str, Any]]:
    """reply file id -> what became of it, as the thread answers it on the file (``placed``). By id, never by name. ``path_of_key``
    names the block of a folder key, for files placed before ``folder_path`` was kept."""

    found: dict[str, dict[str, Any]] = {}
    for document_id, o in origins(decisions).items():
        path = o.get("folder_path")
        found[o["file_id"]] = {
            "action": o["action"], "documentId": document_id, "at": o["saved_at"], "by": o.get("saved_by_name"),
            "folderPath": [str(p) for p in (path if isinstance(path, list) and path else path_of_key(o.get("folder_key")))],
            "replacedName": o.get("replaced_name"), "replacedDocumentId": o.get("replaced_document_id"),
            "setAside": int(o.get("old_accepted_values_set_aside") or 0),
        }
    return found


def is_request_relationship(relationship: Any) -> bool:
    return isinstance(relationship, dict) and relationship.get("origin") == RELATIONSHIP_ORIGIN
