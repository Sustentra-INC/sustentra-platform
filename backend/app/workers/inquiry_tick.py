"""The due-date hand-over on a timer: the reader process calls ``run`` once an hour (``processing_reader``). The same
``inquiry_handover.sync`` the Inquiry page calls, for every engagement with a sent line due. It sends and emails nothing.
"""

from __future__ import annotations

import asyncio
import logging
import uuid

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import text

from backend.app.core.config import get_settings
from backend.app.core.db import build_sessionmaker, create_engine, runtime_database_url, set_provider, set_tenant
from backend.app.core.s1_scope import S1Scope, scoped

logger = logging.getLogger("sustentra.inquiry")


async def _run() -> int:
    # Imported here: the reader builds the api's document services only when there is work for them.
    from backend.app.api import evidence_tree as tree_api
    from backend.app.api.inquiry import _sites
    from backend.app.services import engagement_service, inquiry_coverage, inquiry_handover
    from backend.app.services import inquiry_service as inquiry

    engine = create_engine(runtime_database_url(get_settings()), pool_size=1, max_overflow=0)
    sessions = build_sessionmaker(engine)
    made = 0
    try:
        async with sessions() as db, db.begin():
            await set_provider(db)
            due = (await db.execute(text(
                "SELECT DISTINCT org_id, engagement_id FROM inquiry_lines WHERE state = 'sent' AND removed_at IS NULL "
                "AND due <= :day"), {"day": inquiry_handover.today()})).all()
        for org_id, engagement_id in due:
            try:
                async with sessions() as db, db.begin():  # one engagement's failure leaves the others
                    await set_tenant(db, uuid.UUID(str(org_id)))
                    if await engagement_service.is_archived(db, str(engagement_id)):
                        continue
                    engagement = await engagement_service.get_engagement(db, str(engagement_id))
                    if engagement is None:
                        continue
                    with scoped(S1Scope.tenant(org_id)):
                        decisions = await tree_api.document_decisions(db, engagement)
                        loaded = await run_in_threadpool(
                            tree_api._service().load, engagement,
                            lambda r: r is not None and str(r.get("org_id")) == str(org_id), decisions)
                        found = inquiry_coverage.arrivals(loaded, await inquiry.ties(db, engagement["id"]))
                    made += (await inquiry_handover.sync(db, engagement, found, _sites(engagement)))["made"]
            except Exception:  # noqa: BLE001
                logger.exception("inquiry hand-over failed for engagement %s", engagement_id)
    finally:
        await engine.dispose()
    return made


def run() -> int:
    """How many drafts were made."""

    return asyncio.run(_run())
