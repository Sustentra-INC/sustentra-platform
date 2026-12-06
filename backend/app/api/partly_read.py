"""The routes' side of C-1 (``services/partly_read.py``): which documents of an engagement are partly read and still
unresolved, and the 409 ``partly_read_documents`` that export and sign-off answer with while any is.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from typing import Any

from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api.s1_access import can_see
from backend.app.core.auth import CurrentUser
from backend.app.services import partly_read


async def unresolved_documents(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser) -> list[dict[str, Any]]:
    """Every visible, not set-aside document whose latest read stopped in it and that nobody resolved
    (``{document_id, file_name, reason}``)."""

    decisions = await tree_api.document_decisions(db, engagement)  # parts of a set-aside file are set aside too

    def read() -> list[dict[str, Any]]:
        engagement_id = str(engagement["id"])
        documents = [d for d in documents_api.current_upload_service().list_documents(engagement_id) if can_see(d, user)]
        # not ``documents_api.latest_pipeline_runs`` (it answers {} when the runs cannot be read): a gate fails closed
        runs = documents_api.current_pipeline_service().latest_runs_by_document(engagement_id)
        return partly_read.unresolved(documents, runs, decisions, documents_api.set_aside_states(decisions))

    return await run_in_threadpool(read)


def refusal(documents: list[dict[str, Any]]) -> JSONResponse:
    """409 ``{"detail": "partly_read_documents", "documents": [{document_id, file_name, reason}]}``."""

    return JSONResponse(status_code=409, content={"detail": partly_read.CODE, "documents": documents})


async def refused(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser) -> JSONResponse | None:
    """The 409 when any document is partly read and unresolved, else None."""

    documents = await unresolved_documents(db, engagement, user)
    return refusal(documents) if documents else None
