"""Application settings, loaded from environment variables only.

Local: export variables or use docker-compose.yml.
Prod:  deploy.sh writes /opt/sustentra/app.env from SSM Parameter Store (/<env>/*)
       and docker compose injects it into the api container at start.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "test", "staging", "prod"]
# Who serves Claude: the Anthropic API (ANTHROPIC_API_KEY) or Amazon Bedrock (the
# instance role, no key). "bedrock_converse" is the Bedrock Converse API for non-Anthropic models: an opt-in
# for the AI accuracy test tool (backend/scripts/ai_t1_run.py), never a default. See backend/app/adapters/llm/.
AiProvider = Literal["anthropic", "bedrock", "bedrock_converse"]
AiEffort = Literal["low", "medium", "high"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", case_sensitive=False, populate_by_name=True)

    environment: Environment = "local"
    # Baked into the image at build time (Dockerfile ARG GIT_SHA).
    git_sha: str = "dev"

    # Comma-separated list of origins allowed to make state-changing requests,
    # e.g. "https://app.sustentra.com". Local defaults cover the Next.js dev server.
    allowed_origins_csv: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000",
        alias="ALLOWED_ORIGINS",
    )

    # Runtime DB connection = app_user (db_app_url). Never the migration/master URL.
    database_url: SecretStr | None = None
    otp_hmac_secret: SecretStr | None = None
    ses_from_address: str | None = None

    # Public URL of the web app, used in emailed links (password reset, invites).
    public_base_url: str = "http://localhost:3000"

    # Local email goes to Mailpit; prod uses SES (EMAIL-001).
    smtp_host: str = "localhost"
    smtp_port: int = 1025

    # Where the S1 document stores live: "jsonl" (files on the server's disk, today),
    # "postgres+jsonl" (Postgres, also written to the files so a switch back loses nothing)
    # or "postgres". Set in /opt/sustentra/.env; deploy.sh passes it to the api container.
    s1_store: Literal["jsonl", "postgres+jsonl", "postgres"] = "jsonl"

    # How a document is read once someone asks for it (S1_PROCESSING): "inline" reads it in
    # that request, as before, and records it as a processing run; "queued" only queues the
    # run, for the reader process to pick up. Queued needs Postgres-backed stores (refused
    # with jsonl below). Set in /opt/sustentra/.env like S1_STORE.
    s1_processing: Literal["inline", "queued"] = "inline"

    # The reader process (backend/app/workers/processing_reader.py) that reads the queued
    # processing runs. It claims a run with a lease of S1_READER_LEASE_SECONDS and renews it
    # every S1_READER_HEARTBEAT_SECONDS (at most a third of the lease); a run whose lease runs
    # out is queued again by any reader. A read longer than S1_READER_MAX_RUN_SECONDS ends the
    # process (the container restarts). On SIGTERM a read gets S1_READER_SHUTDOWN_GRACE_SECONDS
    # to finish before the run is put back; keep the container's stop_grace_period above it.
    s1_reader_poll_seconds: float = Field(default=2.0, ge=0.5, le=60)
    s1_reader_lease_seconds: int = Field(default=120, ge=30, le=3600)
    s1_reader_heartbeat_seconds: int = Field(default=30, ge=5, le=600)
    s1_reader_max_run_seconds: int = Field(default=900, ge=60, le=7200)
    s1_reader_shutdown_grace_seconds: int = Field(default=45, ge=0, le=300)

    # Page chunks (queued mode only). A PDF with more than S1_CHUNK_THRESHOLD_PAGES pages is read
    # in chunks of S1_CHUNK_PAGES pages, each its own job on the queue; a chunk that fails is
    # retried up to S1_CHUNK_MAX_ATTEMPTS times. A document longer than S1_MAX_DOCUMENT_PAGES
    # is not read (the run is partial, halt document_too_long). The 50-page OCR cap applies per chunk.
    s1_chunk_threshold_pages: int = Field(default=20, ge=1, le=1000)
    s1_chunk_pages: int = Field(default=10, ge=1, le=100)
    s1_chunk_max_attempts: int = Field(default=3, ge=1, le=10)
    s1_max_document_pages: int = Field(default=500, ge=1, le=5000)

    # Largest S1 document upload, in MB (INFRA-007). deploy/Caddyfile allows the same
    # size on the upload route only (+1 MB for the multipart envelope); the frontend
    # mirrors it in features/s1/constants/uploads.ts.
    max_upload_mb: int = Field(default=25, ge=1, le=200)
    # The most one kept copy of an engagement's Excel workpaper may hold (workpaper_copies). A workpaper
    # over it is not downloaded, because every download keeps the exact file; a 1,000-document one is a few MB.
    workpaper_copy_max_mb: int = Field(default=50, ge=1, le=200)

    # Per-session limit for GET /api/v1/auth/me (AUTH-007): called on every page
    # render, so it is kept out of the brute-force bucket below.
    session_rate_limit: str = "600/minute"

    # Per-session limit for the calculation line "try it out" preview (BE-11n): every change in a call costs one hit,
    # because each runs the engine over the whole engagement (nothing is saved).
    preview_rate_limit: str = "20/minute"

    # Task limits, counted from the database in the last hour (so every process shares them):
    # tasks one person may create; task emails one person may send to one assignee; task completions
    # and cancellations one person may make.
    task_create_per_hour: int = Field(default=60, ge=1)
    task_per_assignee_per_hour: int = Field(default=20, ge=1)
    task_action_per_hour: int = Field(default=120, ge=1)
    # R-5: emails carrying text a person typed (request send), counted from the audit log in the last hour.
    request_message_user_per_hour: int = Field(default=50, ge=1)
    request_message_org_per_hour: int = Field(default=200, ge=1)
    # Email as the fallback for a client contact without portal access (docs/api-contracts/requests.md): Reply-To on
    # their emails, replies and follow-ups emailed to them, and recording an answer that came by email. Off until the
    # email wording is approved.
    request_email_fallback_enabled: bool = False

    # Per-IP limit shared by all /api/v1/auth/* endpoints except /me.
    auth_rate_limit: str = "100/5 minutes"

    # AI suggestions for documents the system cannot read on its own (docs/backend_services.md).
    # Off by default. deploy.sh writes ANTHROPIC_API_KEY into app.env only when the
    # SecureString /<env>/anthropic_api_key exists, so prod (no parameter) has no key.
    ai_suggestions_enabled: bool = False
    ai_provider: AiProvider = "anthropic"
    # Only for AI_PROVIDER=anthropic. Bedrock signs with the instance role instead.
    anthropic_api_key: SecretStr | None = None
    # Claude API model id. On Bedrock the adapter adds the "anthropic." prefix. A model the
    # adapter has no price for is refused (adapters/llm/pricing.py), so a switch forces a price check.
    ai_model: str = "claude-sonnet-5-5"
    # Only for AI_PROVIDER=bedrock: the full Bedrock model id, sent as given. Unset, the
    # adapter sends "anthropic." + AI_MODEL. Prices still come from AI_MODEL.
    ai_bedrock_model_id: str | None = None
    # Only for AI_PROVIDER=bedrock_converse (the AI accuracy test): the AWS region of the Converse client. Unset, the
    # AWS_REGION / AWS_DEFAULT_REGION of the environment is used.
    ai_bedrock_region: str | None = None
    ai_effort: AiEffort = "low"
    # Automatic methodology read (services/auto_read.py): seconds with no new summary document of an
    # engagement before Sustentra's AI reads them (one read for a batch of uploads).
    ai_auto_read_debounce_seconds: float = Field(default=30.0, ge=0, le=600)
    # Per-organization monthly spend cap in USD, checked against the usage ledger (ai_usage) before each call.
    # The Anthropic Console spend limit is the hard ceiling across all organizations.
    ai_monthly_cap_usd: float = Field(default=25.0, ge=0)
    # Claude routing (services/ai_routing.py): a document the rule classifier places confidently
    # is also shown to Claude, which may only add the warning ai_type_disagrees, never change the
    # type. Off by default; it costs a call per part read (one for most documents). Needs AI_SUGGESTIONS_ENABLED.
    s1_ai_routing_shadow: bool = False
    # One PDF that holds several document types is split into child documents (services/document_split.py, DB-10): each
    # part is added on its own and the file itself counts nothing. Off by default. Page by page the rules decide; where
    # they are unsure and AI_SUGGESTIONS_ENABLED is on, Sustentra's AI reads the document in parts (extra calls).
    s1_split_mixed_pdfs: bool = False
    # Whole-document reads (services/document_parts.py, MVP-237): every AI read (type, values, facility,
    # methodology) cuts the whole document into parts of at most AI_PART_TOKENS input tokens (the prompt and the
    # reply included) and reads every part; the monthly limit is checked before each one. The values read also
    # keeps a part to at most AI_WINDOW_PAGES pages, so each call looks at a few pages closely. A queued read
    # stops at 80% of S1_READER_MAX_RUN_SECONDS and says which pages it did not read. Needs AI_SUGGESTIONS_ENABLED.
    ai_part_tokens: int = Field(default=40_000, ge=4_000, le=150_000)
    ai_window_pages: int = Field(default=5, ge=1, le=20)
    # Per document, all AI features together (AI-first, gap-fill, routing, facility, value check, split), checked before
    # each call against that document's ai_usage rows, so one huge file cannot use the organization's whole month.
    # 10 USD is 40% of the 25 USD monthly default. In pages (Sonnet 5.5, $2/M input, $10/M output, a 5-page part of
    # about 10k tokens in and 2k out): 10k x $2/M + 2k x $10/M = $0.02 + $0.02 = $0.04 a part, so 10 USD is 250 parts,
    # about 1,250 pages read once by one feature. Every feature shares the document's budget, so a read by two features
    # covers about half that, and a document of 2,000 pages (400 parts, about 16 USD) stops before its end. A stop
    # reads like the monthly one (what was read is kept, "read in part" names the pages left, with the document's own
    # wording). Raising it later does not reopen a document already stopped; a re-upload is a new document, a new budget.
    # Deployed from /<env>/ai_max_usd_per_document and /<env>/ai_max_parts_per_document when they exist.
    ai_max_usd_per_document: float = Field(default=10.0, gt=0)
    ai_max_parts_per_document: int = Field(default=300, ge=1, le=5000)
    # Inline mode (S1_PROCESSING=inline) reads inside the upload request: no part starts after this many seconds.
    ai_inline_budget_seconds: int = Field(default=60, ge=10, le=600)

    # Agreement check (services/ai_value_check.py): after the rules and Sustentra's AI have read a document, Sustentra's AI
    # reads it a second time, independently (one read per document), and every value the rules read is labelled agree,
    # disagree, ai_silent or not_checked. A disagreement raises the existing ai_disagrees flag; nothing else changes a
    # value. Off by default (and not in deploy.sh): off, no call is made and nothing is stored or shown. Needs
    # AI_SUGGESTIONS_ENABLED. The check makes at most AI_AGREEMENT_CHECK_MAX_CALLS calls per document and stops at
    # AI_AGREEMENT_CHECK_CAP_FRACTION of AI_MONTHLY_CAP_USD, so the rest of the month's budget stays for the reads.
    ai_agreement_check_enabled: bool = False
    ai_agreement_check_max_calls: int = Field(default=10, ge=1, le=50)
    ai_agreement_check_cap_fraction: float = Field(default=0.8, gt=0, le=1)

    # AI-first extraction (services/ai_first_extraction.py): the document types whose values Sustentra's AI reads first,
    # from the whole document, with the rule-based reader as the checker. Comma-separated: CT-S1-FUELQTY (natural gas
    # bills only; propane, diesel and other fuel documents of that type keep today's reader) and CT-S2-ELEC
    # (electricity bills); "natural_gas" and "electricity" are accepted too. Empty (the default): every type is read as
    # today. Needs AI_SUGGESTIONS_ENABLED. Deployed from the Parameter Store value /<env>/ai_first_types when it exists.
    ai_first_types: str = ""

    @field_validator("allowed_origins_csv", "ai_model", "ai_first_types")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("s1_ai_routing_shadow", "s1_split_mixed_pdfs", "ai_agreement_check_enabled", mode="before")
    @classmethod
    def _unreadable_shadow_switch_is_off(cls, value: object) -> object:
        """A blank or unreadable S1_AI_ROUTING_SHADOW or S1_SPLIT_MIXED_PDFS leaves it off; it must not stop the app."""

        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in {"1", "true", "yes", "on", "t", "y"}:
            return True
        return False

    @field_validator("ai_bedrock_model_id", "ai_bedrock_region", mode="before")
    @classmethod
    def _blank_bedrock_id_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("anthropic_api_key", mode="before")
    @classmethod
    def _blank_key_is_no_key(cls, value: object) -> object:
        # docker-compose.yml passes ANTHROPIC_API_KEY through as "" when it is unset.
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _converse_is_for_the_test_tool_only(self) -> Settings:
        # AI_PROVIDER=bedrock_converse sends documents to non-Anthropic models: for the AI accuracy test on fictional
        # sets only. A customer-facing environment never runs it, whatever its parameters say.
        if self.ai_provider == "bedrock_converse" and self.environment in ("staging", "prod"):
            raise ValueError("AI_PROVIDER=bedrock_converse is for the AI accuracy test only: not allowed in staging or prod.")
        return self

    @model_validator(mode="after")
    def _queued_reads_need_postgres_stores(self) -> Settings:
        # With jsonl the files on one server's disk are the only copy of the S1 records, and a
        # second process (the reader) would append to them as well.
        if self.s1_processing == "queued" and self.s1_store == "jsonl":
            raise ValueError("S1_PROCESSING=queued needs S1_STORE=postgres or postgres+jsonl, not jsonl.")
        return self

    @model_validator(mode="after")
    def _reader_heartbeat_fits_the_lease(self) -> Settings:
        # Two missed heartbeats must still leave the lease alive.
        if self.s1_reader_heartbeat_seconds * 3 > self.s1_reader_lease_seconds:
            raise ValueError("S1_READER_HEARTBEAT_SECONDS must be at most a third of S1_READER_LEASE_SECONDS.")
        return self

    @property
    def workpaper_copy_max_bytes(self) -> int:
        return self.workpaper_copy_max_mb * 1024 * 1024

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def allowed_origins(self) -> frozenset[str]:
        return frozenset(normalize_origin(o) for o in self.allowed_origins_csv.split(",") if o.strip())

    @property
    def docs_enabled(self) -> bool:
        # OpenAPI docs only for local development.
        return self.environment == "local"

    @property
    def is_production_like(self) -> bool:
        return self.environment in ("staging", "prod")


def normalize_origin(value: str) -> str:
    """'https://App.Example.com:443/' -> 'https://app.example.com'."""
    parts = urlsplit(value.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    if port is None or (scheme, port) in (("https", 443), ("http", 80)):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
