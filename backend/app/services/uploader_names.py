"""L9 (R-6): the display name of the person who uploaded a document, beside ``uploaded_by``.

``uploaded_by`` on a document is the uploader's sign-in email. ``with_uploader_names`` adds ``uploaded_by_name``: the
person's name, or null when it is not known (no such user in the document's organization, or no name on file). The
caller shows the name and falls back to ``uploaded_by``. Additive; ``uploaded_by`` never changes.

RLS-safe: the lookup runs on the request's own session, so it sees only the users the signed-in person may see, and it
is matched on the document's own organization, so a name never crosses organizations.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_NAME = "NULLIF(trim(COALESCE(full_name, concat_ws(' ', first_name, last_name))), '')"


async def with_uploader_names(db: AsyncSession, documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each document with ``uploaded_by_name`` (string or null). A lookup that fails leaves the names null."""

    wanted: dict[tuple[str, str], None] = {}
    for document in documents:
        email, org = str(document.get("uploaded_by") or "").strip().lower(), str(document.get("org_id") or "")
        if email and org:
            try:
                wanted[(email, str(uuid.UUID(org)))] = None
            except ValueError:
                continue
    names: dict[tuple[str, str], str] = {}
    if wanted:
        try:
            async with db.begin_nested():  # a failed lookup must not poison the request's transaction
                rows = await db.execute(
                    text(f"SELECT lower(email) AS email, org_id::text AS org_id, {_NAME} AS name FROM users "
                         "WHERE lower(email) = ANY(:emails) AND org_id = ANY(CAST(:orgs AS uuid[]))"),
                    {"emails": sorted({e for e, _ in wanted}), "orgs": sorted({o for _, o in wanted})},
                )
                names = {(r.email, r.org_id): r.name for r in rows if r.name}
        except Exception:  # noqa: BLE001 - a name is a nicety: never take the document list down
            names = {}
    out = []
    for document in documents:
        email, org = str(document.get("uploaded_by") or "").strip().lower(), str(document.get("org_id") or "")
        out.append({**document, "uploaded_by_name": names.get((email, org.lower()))})
    return out
