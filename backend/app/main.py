from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from . import observability
from .reference.ai_fill_policy_loader import default_policy as default_ai_fill_policy
from .services import auto_read
from .api import (
    added_values,
    assistant,
    calculation_line_review,
    company_column,
    consolidation_mapping,
    quality_findings,
    client_contacts,
    document_batches,
    document_record,
    documents,
    engagement_activity,
    engagement_comments,
    engagement_members,
    engagement_signoffs,
    engagements,
    evidence,
    evidence_actions,
    evidence_tree,
    inquiry,
    line_suggest,
    methodology,
    methodology_assistant,
    methodology_review,
    partial_acceptance,
    pipeline,
    portal,
    portal_inquiry,
    processing_runs,
    recalculation,
    request_categories,
    request_conclusion,
    request_drafts,
    request_file_placement,
    request_list,
    request_people,
    request_replies,
    requests,
    review_bulk,
    type_confirmation,
    workpaper_items,
    reviews,
)
from .api import v1 as api_v1
from .core.config import Settings, get_settings
from .core.db import dispose_engine
from .core.rate_limit import limiter
from .api.engagement_access import engagement_guard
from .core.s1_scope import bind_s1_scope
from .core.security import ExactRetryAfterMiddleware, JSONContentTypeMiddleware, OriginCheckMiddleware, UploadSizeLimitMiddleware

APP_TITLE = "Sustentra Evidence Extraction API"

# S1 workpaper routes the frontend seam calls (features/s1/api/s1Backend.ts).
# Served at /v1/* (local, NEXT_PUBLIC_BACKEND_API_URL=http://localhost:8000) and at
# /api/v1/* (prod via Caddy, NEXT_PUBLIC_BACKEND_API_URL=https://app.sustentra.com/api).
S1_ROUTERS = (
    engagements.router,
    engagement_members.router,  # BE-9
    client_contacts.router,  # BE-8: invite / resend / revoke a client contact's portal access
    portal.router,  # BE-8: the client portal (the only routes a client user may call)
    portal_inquiry.router,  # the client's own Inquiry lines
    documents.router,
    document_batches.router,
    processing_runs.router,
    pipeline.router,
    evidence.router,
    methodology.router,
    reviews.router,
    added_values.router,  # B-1: the highlighter's route (add or take back a value, with its place)
    review_bulk.router,
    type_confirmation.router,  # DB-5: confirm a document's type after the AI double-check disagreed
    partial_acceptance.router,  # C-1: mark a partly read document "reviewed as is"
    document_record.router,  # PRO-101: one record per document, one Accept
    recalculation.router,
    calculation_line_review.router,
    company_column.router,  # BE-11c/BE-11m: the company column of the stationary panel
    consolidation_mapping.router,
    quality_findings.router,  # BE-15c: resolve a possible duplicate or overlap
    engagement_comments.router,
    engagement_signoffs.router,
    engagement_activity.router,
    evidence_tree.router,
    evidence_actions.router,
    line_suggest.router,
    inquiry.router,  # the documents asked for once and tracked; never a client's
    workpaper_items.router,
    requests.files_router,  # DA-2: multipart create (matches only multipart; the JSON route follows)
    requests.router,
    request_list.router,  # the Requests page: flat list and reminder
    request_conclusion.router,  # closing a request with its result and reason
    request_drafts.router,  # text Sustentra's AI drafts for a request; saves and sends nothing
    request_replies.router,
    request_people.router,  # BE-10: assignees, tagged clients, follow-up, request notifications
    request_file_placement.router,
    request_categories.router,
    methodology_assistant.router,
    methodology_review.router,
    assistant.router,
)
# The S1 routes are also mounted at root /v1/* for local development and existing
# tests (never on staging/prod). The old bearer-token identity routes (/v1/auth,
# /v1/users, /v1/clients, /v1/audit-events) were removed in CLEANUP-001; /api/v1/auth
# (AUTH-004..006) is the only auth.
LEGACY_ROUTERS = S1_ROUTERS
# Every S1 route: a signed-in user bound as the S1 scope, and (BE-9) access to the engagement the path names.
# A route in any S1 router inherits both; a router that is not in S1_ROUTERS must declare engagement_guard.
S1_DEPENDENCIES = (bind_s1_scope, engagement_guard)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # The DB engine is created lazily on first use; close its pool on shutdown.
    yield
    auto_read.shutdown()  # the automatic read's own loop and pool
    await dispose_engine()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    default_ai_fill_policy()  # a malformed table fails here, at startup, with a clear error

    docs = settings.docs_enabled
    app = FastAPI(
        title=APP_TITLE,
        version=settings.git_sha,
        docs_url="/api/v1/docs" if docs else None,
        openapi_url="/api/v1/openapi.json" if docs else None,
        redoc_url=None,
        lifespan=lifespan,
    )

    # Rate limiting (slowapi) - 429 with Retry-After.
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]
    app.add_exception_handler(engagements.SetupEntryHTTPException, engagements.setup_entry_error_handler)

    # Middleware: the LAST added runs FIRST. Order of execution:
    #   request logging (observability) -> CORS (local only) -> origin check -> JSON content type
    #   -> upload size limit
    app.state.max_upload_bytes = settings.max_upload_bytes  # the upload route checks the exact file size
    app.add_middleware(UploadSizeLimitMiddleware, max_bytes=settings.max_upload_bytes)
    app.add_middleware(ExactRetryAfterMiddleware)  # sign-in waits: Retry-After is the real wait, not slowapi's reset
    app.add_middleware(JSONContentTypeMiddleware)
    app.add_middleware(OriginCheckMiddleware, allowed_origins=settings.allowed_origins)
    if not settings.is_production_like:
        # In prod the web app and API share one origin behind Caddy, so no CORS.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=sorted(settings.allowed_origins),
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    observability.install(app)

    def health() -> dict[str, str]:
        return {"status": "ok", "version": settings.git_sha}

    # /health for the container healthcheck, /api/health through Caddy.
    app.add_api_route("/health", health, methods=["GET"], include_in_schema=False)
    app.add_api_route("/api/health", health, methods=["GET"], include_in_schema=False)

    app.include_router(api_v1.router)

    # SEC-001: every S1 route requires a session and is scoped to the caller's org
    # (api/s1_access.py).
    for router in S1_ROUTERS:
        app.include_router(router, prefix="/api", dependencies=[Depends(d) for d in S1_DEPENDENCIES])

    # S1 routes at root /v1/*, for local development and existing tests only -
    # never mounted on staging/prod (Caddy does not route them there either).
    if not settings.is_production_like:
        for router in LEGACY_ROUTERS:
            app.include_router(router, dependencies=[Depends(d) for d in S1_DEPENDENCIES])

    return app


app = create_app()
