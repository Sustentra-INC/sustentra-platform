"""The client's side of Inquiry: which sent lines are theirs, and a file uploaded for one.

A line is a client's only when it is addressed to a contact they sign in as, on an engagement they are on. What they are
shown is built field by field: title, period, due date, the message as sent, what is missing, and the files they uploaded on it. Never a
contact, a note, who sent or completed it, or another file.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import CurrentUser
from backend.app.services import client_portal_service as portal
from backend.app.services import inquiry_coverage as coverage
from backend.app.services import inquiry_service as inquiry
from backend.app.services import request_reply_service as replies
from backend.app.services import request_service as rs
from backend.app.services.client_portal_service import PortalError


async def _contacts_of(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser) -> set[str]:
    found = await db.execute(text(
        "SELECT contact_id FROM engagement_members WHERE engagement_id = :e AND user_id = :u AND access = 'client' "
        "AND removed_at IS NULL AND contact_id IS NOT NULL"), {"e": engagement["id"], "u": user.id})
    return {str(c) for c in found.scalars()}


async def lines_of(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser) -> list[dict[str, Any]]:
    mine = await _contacts_of(db, engagement, user)
    return [r for r in await inquiry.rows(db, engagement["id"])
            if r["state"] == inquiry.SENT and r["contact_id"] in mine]


async def line_of(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, line_id: str) -> dict[str, Any]:
    """404 ``line_not_found`` for a draft, a removed line, another contact's or another engagement's: all alike."""

    for row in await lines_of(db, engagement, user):
        if row["id"] == line_id:
            return row
    raise PortalError(404, "line_not_found")


async def answer(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser,
                 rows: Sequence[Mapping[str, Any]], found: Sequence[coverage.Arrival], sites: int) -> list[dict[str, Any]]:
    uploaded = (await db.execute(text(
        "SELECT line_id::text AS line_id, file_name, created_at FROM inquiry_uploads WHERE engagement_id = :e "
        "AND client_user_id = :u ORDER BY created_at, file_name"), {"e": engagement["id"], "u": user.id})).mappings().all()
    items = []
    for row in sorted(rows, key=lambda r: (str(r["due"] or "9999"), r["document"].casefold(), r["id"])):
        seen = inquiry.view(row, {}, found, sites)
        items.append({
            "id": row["id"],
            "title": ", ".join(p for p in (row["document"], row["facility"]) if p),
            "period": row["period_text"] or None,
            "due": seen["due"],
            "message": row["message"] or None,  # as sent: a sent line's message cannot change
            "missing": seen["missing"],
            "files": [{"name": f["file_name"], "uploadedAt": rs.stamp(f["created_at"])}
                      for f in uploaded if f["line_id"] == row["id"]],
        })
    return items


async def tie(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, line: Mapping[str, Any],
              files: Mapping[str, str], meta: Mapping[str, Any]) -> None:
    """Ties the uploaded documents to the line. When the line's request has been sent, the client's files are also said
    in its thread, which moves it to Review; the files stay documents and are not copied."""

    for document_id, name in files.items():  # the names as the client gave them
        await inquiry.tie(db, engagement["org_id"], engagement["id"], line["id"], document_id, name, user.id)
    if not line["request_id"]:
        return
    try:
        ask = await portal.sent_request_or_404(db, engagement, line["request_id"])
    except PortalError:
        return  # still a draft: the hand-over settles it
    if ask.get("state") == rs.WITHDRAWN:
        return
    names = ", ".join(files.values())
    await replies.add_reply(db, engagement, user, replies.author_for(user, engagement), str(ask["id"]),
                            body=f"Uploaded by client: {names}"[:replies.MAX_BODY], files=[], key=None, meta=meta)
