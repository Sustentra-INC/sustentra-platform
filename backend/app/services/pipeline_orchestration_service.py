from __future__ import annotations

import copy
import logging
import re
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, cast
from uuid import uuid4

from backend.app.domain import fuel_units
from backend.app.domain.pipeline import (
    CanonicalTypeSource,
    HaltReason,
    PipelineRun,
    PipelineStageStatus,
    PipelineStageStatuses,
    PipelineStatus,
    AiRoutingRecord,
)
from backend.app.repositories import s1_stores
from backend.app.repositories.extraction_result_repository import InMemoryExtractionResultRepository
from backend.app.repositories.type_confirmation_repository import InMemoryTypeConfirmationRepository
from backend.app.services.type_confirmation import hold_values, lift_confirmed
from backend.app.services.read_trail import with_read_trail
from backend.app.services import combined_statement, document_split as ds
from backend.app.services.ai_extraction import AiExtraction, AssistOutcome
from backend.app.services.ai_facility import AiFacility
from backend.app.core.config import get_settings
from backend.app.services import ai_fill_policy, ai_first_extraction, ai_read_progress, ai_value_check
from backend.app.services import document_parts as dp
from backend.app.services import printed_total
from backend.app.services.ai_routing import AiRouting, RoutingResult
from backend.app.services.document_parts import READ_IN_PART
from backend.app.services.calculation_lines import SUMMARY_TYPES
from backend.app.services.document_shape import (
    CONTRACT_MESSAGE,
    INDEX_MESSAGE,
    NOT_EVIDENCE_MESSAGE,
    WATER_BILL_MESSAGE,
    looks_like_a_contract,
    looks_like_an_index,
    looks_like_a_note,
    looks_like_a_water_bill,
)
from backend.app.services.approved_evidence_service import ApprovedEvidenceService
from backend.app.services.classification_service import ClassificationService
from backend.app.services.electricity_extractor import (
    CANONICAL_TYPE_ID as ELEC_TYPE_ID,
)
from backend.app.services.electricity_extractor import (
    ElectricityExtractor,
)
from backend.app.services.extraction_service import AI_MAY_READ, ExtractionService
from backend.app.services.thermal_extractor import CANONICAL_TYPE_ID as THERMAL_TYPE_ID
from backend.app.services.thermal_extractor import ThermalExtractor
from backend.app.services.extraction_target_service import (
    DISPLAY_ONLY_FIELDS,
    LAYOUT_READ_TYPE_IDS,
    ExtractionTargetService,
)
from backend.app.adapters.parsers.email_parser import PARSER_NAME as EMAIL_PARSER_NAME
from backend.app.adapters.parsers.email_reader import ENCRYPTED_EMAIL
from backend.app.adapters.parsers.xls_parser import PASSWORD_PROTECTED
from backend.app.services.document_chunk_service import pages_unread_message
from backend.app.services.pdf_scan_pages import (
    SCAN_CAP_REACHED,
    SCAN_LIMIT_SENTENCE,
    SCAN_UNCHECKED,
    SCAN_UNCHECKED_SENTENCE,
    unread_scan_pages,
)
from backend.app.services.parser_service import ParserService
from backend.app.services.mobile_combustion_extractor import (
    CANONICAL_TYPE_ID as MOBFUEL_TYPE_ID,
)
from backend.app.services.mobile_combustion_extractor import (
    MobileCombustionExtractor,
    fuel_use_cues,
    has_mobile_structure,
    has_stationary_signal,
    stationary_signal_words,
    may_switch_to_mobile,
    names_combusted_fuel,
)
from backend.app.services.refrigerant_extractor import (
    CANONICAL_TYPE_ID as REFRIGERANT_TYPE_ID,
)
from backend.app.services.refrigerant_extractor import (
    RefrigerantServiceExtractor,
)
from backend.app.services.review_decision_service import ReviewDecisionService
from backend.app.services.stationary_combustion_extractor import (
    CANONICAL_TYPE_ID as FUELQTY_TYPE_ID,
)
from backend.app.services.stationary_combustion_extractor import (
    ELECTRIC_UNITS,
    StationaryCombustionExtractor,
    detect_fuel,
)

CLASSIFIER_TARGET_STATUSES = {"classified", "multi_type_candidate"}
HALT_UNREADABLE = "unreadable_document"
# A photo or a scan without a text layer while OCR (Textract) is off: readable once it is on.
HALT_OCR_REQUIRED = "ocr_required"
# An encrypted file (a reader said ``password_protected``): readable once a copy without one arrives.
HALT_PASSWORD_PROTECTED = "password_protected"
# The month's AI and scan limit stopped the scan: readable later (next month, or when the limit is raised).
HALT_SCAN_LIMIT = "scan_limit_reached"
# The limit could not be checked, so nothing was scanned: the next read tries again.
HALT_SCAN_UNCHECKED = "scan_limit_unchecked"
PDF_PARSER_NAMES = {"pymupdf", "pdfplumber", "pdf_parser"}
HALT_UNSUPPORTED = "unsupported_document"
LOW_CONFIDENCE_THRESHOLD = 0.5
# Claude routing reads a document only when the classifier found nothing or too little.
AI_ROUTING_STATUSES = {"unclassified", "low_confidence"}
# EXT-001/002: a low-confidence Scope 1 fuel match (FUELQTY or MOBFUEL) is accepted when it is the classifier's
# best match overall, scores at least this much (two content signal groups, e.g. header
# terms + layout features), and the stationary-combustion content check passes (a
# combusted fuel is named and a quantity is stated in a non-electric fuel unit).
FUEL_CONTENT_CHECK_FLOOR = 0.4
FUEL_TYPE_IDS = {FUELQTY_TYPE_ID, MOBFUEL_TYPE_ID}
# A company's own GHG summary says tonnes of CO2e or scopes; a workbook that does is not read for its layout.
_VEHICLE_WORDS = re.compile(
    r"\b(?:vehicles?|trucks?|trks?-?\d*|vans?|forklifts?|fork lifts?|fleet|tractors?|trailers?|buses|bus|cars?|odometer|"
    r"drivers?|vin|license plate|fuel ?cards?|unit\s*#?\s*\d+|veh-?\d+)\b", re.IGNORECASE)
_EQUIPMENT_WORDS = re.compile(
    r"\b(?:boilers?|furnaces?|generators?|heaters?|kilns?|ovens?|dryers?|burners?|rtus?|space heat\w*|process heat\w*)\b",
    re.IGNORECASE)
# A company's own GHG summary says CO2e (with a subscript 2 too: the text is folded first), scopes, an inventory, emissions.
_GHG_STRONG_WORDS = re.compile(r"\bscope\s*[123]\b|\bt?co2\s?-?e\b|\bmtco2|\btonnes?\b.{0,12}\bco2", re.IGNORECASE)


# What a quantity column or a stream cell names, to tell electricity from a fuel and both from what neither type reads.
_ELECTRIC_NAME = re.compile(r"\b(?:electric\w*|power|kwh|mwh|gwh)\b", re.IGNORECASE)
_FUEL_NAME = re.compile(
    r"\b(?:natural gas|gas|propane|lpg|diesel|gasoline|petrol|fuel oil|heating oil|kerosene|coal|biomass|fuel|therms?|ccf|mcf)\b",
    re.IGNORECASE)
_OTHER_NAME = re.compile(
    r"\b(?:steam|chilled|cooling|district\s+(?:heat\w*|cool\w*)|water|sewer|waste|refrigerant\w*|solar|generat\w*|export\w*|"
    r"feed[- ]?in|net[- ]metering|renewable|green)\b", re.IGNORECASE)
_TABLE_PARSER_KINDS = frozenset({"excel", "xls", "csv", "docx", "doc", "text"})
KIND_ELECTRICITY, KIND_FUEL = "electricity", "fuel"
STRONG_PLACE = 0.7  # a facility the file's own reader names at least this surely may be carried into a part


def _digit_cell(text: str) -> bool:
    return bool(re.fullmatch(r"[\d.,\s'-]+", text.strip()))


_NOTE_START = re.compile(r"^\W*(?:see|note|notes|used|source|sources|this|these|for|figures|values|prepared|exported)\b", re.I)


def _is_heading(text: str) -> bool:
    """A header row or a title: short, not a sentence, not the start of a note."""

    cleaned = " ".join(text.split())
    return len(cleaned.split()) <= 12 and not cleaned.endswith(".") and _NOTE_START.match(cleaned) is None


_GHG_SUMMARY_WORDS = re.compile(
    r"\bscope\s*[123]\b|\bt?co2\s?-?e?\b|\bghg\b|\bgreenhouse\b|\bemissions?\b|\binventory\b|\bmtco2|\btonnes?\b.{0,12}\bco2",
    re.IGNORECASE)
# Types read by a layout-aware extractor. Those extractors take one type's targets, so a
# multi-type candidate gets its primary type's targets only: mixing in a runner-up type's
# targets (e.g. a gas bill that also mentions electricity) would send it to the generic
# fallback, which reads labels without layout.
LAYOUT_EXTRACTOR_TYPE_IDS = FUEL_TYPE_IDS | {ELEC_TYPE_ID, REFRIGERANT_TYPE_ID, THERMAL_TYPE_ID}
# Fluorinated-gas types without an extractor of their own. A document classified as one of
# them that reads as a service record (a refrigerant named, an amount added or recovered)
# is read as CT-S1-REFRSVC: an equipment inventory or leak log with charges is still the
# refrigerant evidence the material balance needs.
FGAS_RELATED_TYPE_IDS = {"CT-S1-FGASINV", "CT-S1-EQUIPLEAK", "CT-S1-ELECSF6", "CT-S1-FGASPROC"}


logger = logging.getLogger("sustentra.pipeline")

DOUBLE_CHECK_SKIPPED = "ai_double_check_skipped: The type was not double-checked by Sustentra's AI this time."


class PipelineOrchestrationService:
    def __init__(
        self,
        parser_service: Any | None = None,
        classification_service: Any | None = None,
        target_service: Any | None = None,
        extraction_service: Any | None = None,
        review_service: Any | None = None,
        approved_evidence_service: Any | None = None,
        pipeline_repository: Any | None = None,
        extraction_result_repository: Any | None = None,
        clock: Callable[[], str] | None = None,
        id_factory: Callable[[str, str], str] | None = None,
        ai_routing: Any | None = None,
        ai_extraction: Any | None = None,
        ai_facility: Any | None = None,
        ai_progress_store: Any | None = None,
        type_confirmation_store: Any | None = None,
        ai_first: Any | None = None,
    ) -> None:
        # Claude routing (system 1): a no-op unless AI_SUGGESTIONS_ENABLED and the gate allow it.
        self._ai_routing = ai_routing or AiRouting()
        # Claude reading (system 2): fills what the rule extractors missed; a no-op unless the gate allows it.
        self._ai_extraction = ai_extraction or AiExtraction()
        # AI-first extraction (AI_FIRST_TYPES, default none): for the types switched on, Sustentra's AI reads the values
        # first and the rules check them. Built on first use from the reading above (same client, ledger and clock).
        self._ai_first = ai_first
        # Claude's facility suggestion for a bill that names none (EXT-026): a suggestion only, never a placement.
        self._ai_facility = ai_facility or AiFacility()
        # Where a queued read keeps the progress of its AI reads, so a long document is read across reader passes (RD-1).
        # None: the default store (Postgres, when S1_STORE is not jsonl).
        self._ai_progress_store = ai_progress_store
        self._parser_service = parser_service or ParserService()
        self._classification_service = classification_service or ClassificationService()

        self._target_service = target_service or ExtractionTargetService()
        self._extraction_service = extraction_service or ExtractionService(
            target_service=self._target_service
        )

        self._review_service = review_service or ReviewDecisionService()
        self._approved_evidence_service = (
            approved_evidence_service or ApprovedEvidenceService()
        )
        self._pipeline_repository = pipeline_repository or s1_stores.pipeline_runs()
        # Persisted candidates for GET /documents/{id}/extraction-result/latest (S1-BE-001).
        # Follows the run store: S1_STORE's by default, in memory when a run repository is injected.
        if extraction_result_repository is None:
            extraction_result_repository = (
                s1_stores.extraction_results()
                if pipeline_repository is None
                else InMemoryExtractionResultRepository()
            )
        self._extraction_result_repository = extraction_result_repository
        # A person's confirmations of a document's type (DB-5). Follows the run store as the results do.
        if type_confirmation_store is None:
            type_confirmation_store = (
                s1_stores.type_confirmations() if pipeline_repository is None else InMemoryTypeConfirmationRepository()
            )
        self._type_confirmation_store = type_confirmation_store

        self._clock = clock or (lambda: datetime.now(timezone.utc).isoformat())
        self._id_factory = id_factory or self._default_id_factory

    def _ai_first_reader(self) -> Any:
        if self._ai_first is None:
            self._ai_first = ai_first_extraction.AiFirstExtraction(self._ai_extraction)
        return self._ai_first

    @staticmethod
    def _default_id_factory(prefix: str, seed: str) -> str:
        return f"{prefix}::{seed}::{uuid4().hex[:12]}"

    def _type_confirmed(self, org_id: str | None, document_id: str | None, canonical_type_id: str) -> bool:
        """Whether a person already confirmed this document as this type (a re-read as the same type stays confirmed).
        A lookup that fails says no: the values are held."""

        if not org_id or not document_id:
            return False
        try:
            return (str(document_id), canonical_type_id) in self._type_confirmation_store.confirmed_pairs(
                str(org_id), [str(document_id)])
        except Exception:
            return False

    def _grandfathered(self, document_id: str | None) -> ai_fill_policy.Grandfather:
        """The fields a person already accepted from Sustentra's AI on this document, so a re-read may offer them again
        under the per-type fill rule. A lookup that fails narrows nothing (today's behaviour): an accepted value is
        never voided by the rule."""

        if not document_id:
            return ai_fill_policy.NONE
        try:
            return ai_fill_policy.grandfathered(self._review_service.list_by_document(str(document_id)))
        except Exception:
            logger.warning("ai fill policy: the document's decisions could not be read; no field is narrowed")
            return ai_fill_policy.UNREADABLE

    def _decisions_on(self, document_id: str | None) -> list[dict] | None:
        """The reviewers' decisions on a document; None when they cannot be read (nothing they may rest on is dropped)."""

        if not document_id:
            return []
        try:
            return self._review_service.list_by_document(str(document_id))
        except Exception:
            logger.warning("ai first: the document's decisions could not be read; every record is kept")
            return None

    @property
    def type_confirmation_store(self) -> Any:
        """Where a person's confirmations of a document's type are kept (DB-5)."""

        return self._type_confirmation_store

    @property
    def progress_store(self) -> Any:
        """The store the AI reads keep their progress in (None: nothing is kept and every read is one pass)."""

        return self._ai_progress_store if self._ai_progress_store is not None else ai_read_progress.default_store()

    def _read_scope(self, org_id: str | None, engagement_id: str, processing_run_id: str, document_id: str,
                    persist_run: bool) -> ai_read_progress.ReadScope | None:
        """Where this read keeps the progress of its AI reads: only the background reader (queued) resumes, and only
        a read that is recorded (``persist_run``) with an organization and a store to keep it in."""

        settings = getattr(self._ai_routing, "settings", None) or get_settings()
        if not org_id or not persist_run or not ai_read_progress.resumable(settings):
            return None
        store = self.progress_store
        if store is None:
            return None
        return ai_read_progress.ReadScope(store, str(org_id), str(engagement_id), processing_run_id, document_id)

    def process_local_document(
        self,
        local_file_path: str,
        engagement_id: str,
        evidence_id: str | None = None,
        document_id: str | None = None,
        processing_run_id: str | None = None,
        file_name: str | None = None,
        mime_type: str | None = None,
        canonical_type_id_override: str | None = None,
        include_optional: bool = True,
        include_deprecated: bool = False,
        persist_run: bool = True,
        org_id: str | None = None,
        prebuilt_parser_output: dict | None = None,
        unread_pages: list[tuple[int, int]] | None = None,
        halt_override: dict[str, str] | None = None,
        resume: bool = False,
    ) -> dict:
        """Read a stored file: parse, classify, plan targets, extract, record the run.

        The last three are for documents read in page chunks (queued mode), and are ``None``
        otherwise, which reads exactly as before. ``prebuilt_parser_output``: the merged output of the
        chunks, used instead of parsing the file. ``unread_pages``: page ranges no chunk could
        read; the run is then ``partial`` with a ``pages_unread`` warning, never ``completed``.
        ``halt_override``: stop before parsing, with this halt (the document is too long): a
        ``partial`` run with no candidates.

        ``resume``: only the background reader sets it (RD-1). Sustentra's AI then keeps the progress of a long read
        and the reader's next pass goes on. Without it (a read in the request, tools, tests) nothing is saved and a read
        that runs out of time says "Read in part", as before.
        """

        path = Path(local_file_path)
        if not path.exists() or not path.is_file():
            raise ValueError(f"local_file_path does not exist or is not a file: {local_file_path}")
        if not engagement_id or not str(engagement_id).strip():
            raise ValueError("engagement_id is required.")

        resolved_document_id = str(document_id or self._id_factory("document", engagement_id))
        resolved_evidence_id = str(evidence_id or self._id_factory("evidence", resolved_document_id))
        resolved_processing_run_id = str(
            processing_run_id or self._id_factory("processing", resolved_document_id)
        )
        resolved_pipeline_run_id = self._id_factory("pipeline", resolved_evidence_id)
        resolved_file_name = file_name or path.name

        started = time.monotonic()
        # One time budget for the run's AI reads (type, values, facility), counted from its start.
        ai_deadline = dp.deadline_for(getattr(self._ai_routing, "settings", None) or get_settings(), started,
                                      time.monotonic)
        read_scope = self._read_scope(org_id, engagement_id, resolved_processing_run_id, resolved_document_id,
                                      persist_run and resume)
        type_pending = False  # Sustentra's AI is still reading the document to name its type (RD-1)
        created_at = self._clock()
        stage_statuses = PipelineStageStatuses()
        warnings: list[str] = []
        errors: list[str] = []

        parser_output: dict = {}
        classification_result: dict = {}
        extraction_targets: list[dict] = []
        extraction_result: dict = {
            "evidence_id": resolved_evidence_id,
            "document_id": resolved_document_id,
            "candidate_count": 0,
            "items": [],
        }

        parser_status: str | None = None
        classification_status: str | None = None
        canonical_type_id: str | None = None
        canonical_type_source = "none"
        halt_reason: dict[str, str] | None = None
        ai_routing: dict[str, Any] | None = None
        type_disputed = False  # the AI double-check read another type than the rules did (DB-5)
        halted_reading = False  # the AI-first read of a rules-halted document stopped for time and goes on
        ai_first_held = False  # AI-first: the readers contradict on facility, fuel or kind; the document stays partial

        try:
            if halt_override is not None:
                stage_statuses.parse = "skipped"
                stage_statuses.classify = "skipped"
                stage_statuses.target_plan = "skipped"
                stage_statuses.candidate_generation = "skipped"
                warnings.append(halt_override["message"])
                run = self._build_pipeline_run(
                    pipeline_run_id=resolved_pipeline_run_id,
                    engagement_id=engagement_id,
                    evidence_id=resolved_evidence_id,
                    document_id=resolved_document_id,
                    processing_run_id=resolved_processing_run_id,
                    status="partial",
                    stage_statuses=stage_statuses,
                    input_file_name=resolved_file_name,
                    canonical_type_id=None,
                    canonical_type_source="none",
                    classification_status=None,
                    parser_status=None,
                    extraction_targets=[],
                    extraction_result=extraction_result,
                    warnings=warnings,
                    errors=errors,
                    created_at=created_at,
                    completed_at=self._clock(),
                    halt_reason=halt_override,
                )
                saved_run = self._persist_if_needed({**run, "org_id": org_id}, persist_run, extraction_result)
                return {
                    "pipeline_run": saved_run,
                    "parser_output": parser_output,
                    "classification_result": classification_result,
                    "extraction_targets": extraction_targets,
                    "extraction_result": extraction_result,
                }

            if prebuilt_parser_output is not None:
                parser_output = prebuilt_parser_output
            else:
                parser_output = self._parser_service.parse_document(
                    file_path=str(path),
                    document_id=resolved_document_id,
                    processing_run_id=resolved_processing_run_id,
                    mime_type=mime_type,
                    org_id=org_id,
                )
            parser_status = str(parser_output.get("status") or "") or None
            stage_statuses.parse = self._parser_stage_status(parser_status)
            unread_pages = [*(unread_pages or []), *unread_scan_pages(parser_output)]  # scans OCR did not read
            if unread_pages:
                warnings.append(
                    "pages_unread: " + pages_unread_message(unread_pages)
                )
            parser_codes = {w.get("code") for w in parser_output.get("warnings") or [] if isinstance(w, dict)}
            workbook_cut = dp.workbook_read_in_part(parser_output)
            if workbook_cut:  # a workbook past the parser's size limit: never shown as read whole
                warnings.append(workbook_cut)
            if SCAN_CAP_REACHED in parser_codes:
                warnings.append(f"{SCAN_CAP_REACHED}: {SCAN_LIMIT_SENTENCE}")
            if SCAN_UNCHECKED in parser_codes:
                warnings.append(f"{SCAN_UNCHECKED}: {SCAN_UNCHECKED_SENTENCE}")

            if parser_status == "failed" or (parser_status == "empty" and not canonical_type_id_override):
                halt_reason = self._unreadable_halt(parser_output)
                if parser_status == "failed":
                    errors.append("Parser stage returned failed status.")
                else:
                    stage_statuses.classify = "skipped"
                    stage_statuses.target_plan = "skipped"
                    stage_statuses.candidate_generation = "skipped"
                warnings.append(halt_reason["message"])
                run = self._build_pipeline_run(
                    pipeline_run_id=resolved_pipeline_run_id,
                    engagement_id=engagement_id,
                    evidence_id=resolved_evidence_id,
                    document_id=resolved_document_id,
                    processing_run_id=resolved_processing_run_id,
                    status="failed" if parser_status == "failed" else "partial",
                    stage_statuses=stage_statuses,
                    input_file_name=resolved_file_name,
                    canonical_type_id=None,
                    canonical_type_source="none",
                    classification_status=None,
                    parser_status=parser_status,
                    extraction_targets=[],
                    extraction_result=extraction_result,
                    warnings=warnings,
                    errors=errors,
                    created_at=created_at,
                    completed_at=self._clock(),
                    halt_reason=halt_reason,
                )
                saved_run = self._persist_if_needed({**run, "org_id": org_id}, persist_run, extraction_result)
                return {
                    "pipeline_run": saved_run,
                    "parser_output": parser_output,
                    "classification_result": classification_result,
                    "extraction_targets": extraction_targets,
                    "extraction_result": extraction_result,
                }

            planned_types: set[str] = set()
            narrowed_to: str | None = None
            classification_result = self._classification_service.classify(
                {
                    "document_id": resolved_document_id,
                    "engagement_id": engagement_id,
                    "processing_run_id": resolved_processing_run_id,
                    "file_name": resolved_file_name,
                    "parser_output": parser_output,
                }
            )
            classification_status = str(classification_result.get("status") or "") or None
            stage_statuses.classify = self._classification_stage_status(classification_status)

            if canonical_type_id_override:
                canonical_type_id = canonical_type_id_override
                canonical_type_source = "override"
                extraction_targets = self._get_target_service().get_targets_for_canonical_type(
                    canonical_type_id,
                    include_optional=include_optional,
                    include_deprecated=include_deprecated,
                )
            else:
                primary = classification_result.get("primary_canonical_type_id")
                if (
                    classification_status in CLASSIFIER_TARGET_STATUSES
                    and isinstance(primary, str)
                    and primary.strip()
                ):
                    canonical_type_id = primary.strip()
                    canonical_type_source = "classifier"
                    mobile_cues, stationary_cues = fuel_use_cues(parser_output)
                    if self._fuel_cues_conflict(canonical_type_id, mobile_cues, stationary_cues):
                        other = "mobile (vehicles/fleet)" if canonical_type_id == FUELQTY_TYPE_ID else "stationary"
                        cues = ", ".join(mobile_cues if canonical_type_id == FUELQTY_TYPE_ID else stationary_cues)
                        other_type = MOBFUEL_TYPE_ID if canonical_type_id == FUELQTY_TYPE_ID else FUELQTY_TYPE_ID
                        other_extractor = (MobileCombustionExtractor() if other_type == MOBFUEL_TYPE_ID
                                           else StationaryCombustionExtractor())
                        # A switch either way needs the other side's evidence alone: per-line vehicles next to a
                        # boiler are held, not read as stationary.
                        switch_ok = (may_switch_to_mobile(parser_output) if other_type == MOBFUEL_TYPE_ID
                                     else not has_mobile_structure(parser_output))
                        if switch_ok and other_extractor.confirms(parser_output):
                            # The cues are one-sided and the other fuel type's content check
                            # passes: read it as that type (e.g. a diesel log for a standby
                            # generator that the classifier took for fleet fuel).
                            warnings.append(
                                f"The classifier chose {canonical_type_id}, but the document reads as {other} "
                                f"fuel use ({cues}); using {other_type}."
                            )
                            canonical_type_id = other_type
                            canonical_type_source = "content_check"
                            extraction_targets = self._get_target_service().get_targets_for_canonical_type(
                                canonical_type_id,
                                include_optional=include_optional,
                                include_deprecated=include_deprecated,
                            )
                        else:
                            halt_reason = {
                                "code": HALT_UNSUPPORTED,
                                "message": f"The classifier chose {canonical_type_id}, but the document reads as "
                                f"{other} fuel use ({cues}). Set the document type manually.",
                            }
                            warnings.append(halt_reason["message"])
                            canonical_type_id = None
                            canonical_type_source = "none"
                if (canonical_type_id == MOBFUEL_TYPE_ID and canonical_type_source == "classifier"
                        and has_stationary_signal(parser_output)):
                    # Mobile and stationary signals together: never guessed, held for a reviewer.
                    halt_reason = {
                        "code": HALT_UNSUPPORTED,
                        "message": f"The classifier chose {canonical_type_id}, but the document also names a "
                        f"site where fuel is burned ({', '.join(stationary_signal_words(parser_output))}). "
                        "Set the document type manually.",
                    }
                    warnings.append(halt_reason["message"])
                    canonical_type_id = None
                    canonical_type_source = "none"
                if canonical_type_id is not None and canonical_type_source == "classifier":
                    if self._electricity_reroute(canonical_type_id, parser_output):
                        warnings.append(
                            f"The classifier chose {canonical_type_id}, but the document's quantities are "
                            f"electricity (kWh/MWh) and it names no combusted fuel; using {ELEC_TYPE_ID} "
                            "(purchased electricity, Scope 2)."
                        )
                        canonical_type_id = ELEC_TYPE_ID
                        canonical_type_source = "content_check"
                        extraction_targets = self._get_target_service().get_targets_for_canonical_type(
                            canonical_type_id,
                            include_optional=include_optional,
                            include_deprecated=include_deprecated,
                        )
                    elif self._thermal_reroute(canonical_type_id, parser_output):
                        warnings.append(
                            f"The classifier chose {canonical_type_id}, but the document is a steam, hot water or "
                            f"chilled water bill and names no combusted fuel; using {THERMAL_TYPE_ID} (purchased "
                            "steam, heat or cooling, Scope 2)."
                        )
                        canonical_type_id = THERMAL_TYPE_ID
                        canonical_type_source = "content_check"
                        extraction_targets = self._get_target_service().get_targets_for_canonical_type(
                            canonical_type_id,
                            include_optional=include_optional,
                            include_deprecated=include_deprecated,
                        )
                    elif (canonical_type_id in FGAS_RELATED_TYPE_IDS
                          and RefrigerantServiceExtractor().confirms(parser_output)):
                        warnings.append(
                            f"The classifier chose {canonical_type_id}; the document names a refrigerant and an "
                            f"amount added or recovered, so it is read as {REFRIGERANT_TYPE_ID} (refrigerant "
                            "service record)."
                        )
                        canonical_type_id = REFRIGERANT_TYPE_ID
                        canonical_type_source = "content_check"
                        extraction_targets = self._get_target_service().get_targets_for_canonical_type(
                            canonical_type_id,
                            include_optional=include_optional,
                            include_deprecated=include_deprecated,
                        )
                    elif canonical_type_id == "CT-S1-MOBASSET" and self._fuel_log_reroute(parser_output):
                        warnings.append(
                            f"The classifier chose {canonical_type_id} (an asset list), but the document is a log "
                            f"of fuel quantities for vehicles or equipment; using {MOBFUEL_TYPE_ID}."
                        )
                        canonical_type_id = MOBFUEL_TYPE_ID
                        canonical_type_source = "content_check"
                        extraction_targets = self._get_target_service().get_targets_for_canonical_type(
                            canonical_type_id,
                            include_optional=include_optional,
                            include_deprecated=include_deprecated,
                        )
                    elif canonical_type_id in LAYOUT_EXTRACTOR_TYPE_IDS:
                        extraction_targets = self._get_target_service().get_targets_for_canonical_type(
                            canonical_type_id,
                            include_optional=include_optional,
                            include_deprecated=include_deprecated,
                        )
                    elif canonical_type_id in SUMMARY_TYPES:
                        # A company's own summary (its workbook, boundary statement, inventory report) is read
                        # as itself: the runner-up types of a multi-type match must not add their fuel fields.
                        extraction_targets = self._get_target_service().get_targets_for_canonical_type(
                            canonical_type_id,
                            include_optional=include_optional,
                            include_deprecated=include_deprecated,
                        )
                    else:
                        extraction_targets = (
                            self._get_target_service().get_targets_for_classification_result(
                                classification_result,
                                include_optional=include_optional,
                                include_deprecated=include_deprecated,
                            )
                        )
                        # A multi-type match narrowed to the types with their own layout reader. The run is re-typed
                        # only if that read does not halt (below); until then the classifier's first match stands.
                        planned_types = {t["canonical_type_id"] for t in extraction_targets}
                        if len(planned_types) == 1 and canonical_type_id not in planned_types:
                            narrowed_to = next(iter(planned_types))
                elif canonical_type_id is not None and canonical_type_source == "content_check":
                    pass  # read as the other fuel type above; its targets are already planned
                elif (
                    confirmed := self._fuel_content_confirmed(classification_result, parser_output)
                    or self._electricity_content_confirmed(classification_result, parser_output)
                    or self._refrigerant_content_confirmed(classification_result, parser_output)
                    or self._thermal_content_confirmed(classification_result, parser_output)
                    or self._layout_content_confirmed(classification_result, parser_output)
                ):
                    canonical_type_id = confirmed
                    canonical_type_source = "content_check"
                    extraction_targets = self._get_target_service().get_targets_for_canonical_type(
                        canonical_type_id,
                        include_optional=include_optional,
                        include_deprecated=include_deprecated,
                    )
                    if confirmed == ELEC_TYPE_ID:
                        reason = "names electricity and a quantity in kWh or MWh."
                    elif confirmed == REFRIGERANT_TYPE_ID:
                        reason = "names a refrigerant and an amount added or recovered."
                    elif confirmed == THERMAL_TYPE_ID:
                        reason = "names steam, hot water or chilled water and a thermal quantity."
                    elif confirmed == MOBFUEL_TYPE_ID:
                        reason = "names a combusted fuel and a quantity in a fuel unit with vehicle/fleet details."
                    elif confirmed == FUELQTY_TYPE_ID and StationaryCombustionExtractor().reads_as_fuelless_run_log(
                        parser_output
                    ):
                        reason = ("is a run log (run hours and fuel added) with a quantity in a fuel unit; "
                                  "the fuel is left for the reviewer.")
                    else:
                        reason = "names a combusted fuel and a quantity in a fuel unit."
                    warnings.append(
                        f"Classifier confidence {float(classification_result.get('confidence') or 0):.2f} was below "
                        f"its threshold; accepted {confirmed} because the document {reason}"
                    )
                else:
                    routed = (
                        self._route(parser_output, org_id, engagement_id, include_optional, include_deprecated,
                                    deadline=ai_deadline, progress=read_scope)
                        if classification_status in AI_ROUTING_STATUSES
                        else None
                    )
                    if routed is not None:
                        warnings.extend(self._routing_warnings(routed))
                    if routed is not None and routed.status == "suggested":
                        canonical_type_id = str(routed.canonical_type_id)
                        canonical_type_source = "ai"
                        extraction_targets = self._get_target_service().get_targets_for_canonical_type(
                            canonical_type_id,
                            include_optional=include_optional,
                            include_deprecated=include_deprecated,
                        )
                        ai_routing = routed.as_record(used=True, disagrees=False)
                        warnings.append(
                            f"Sustentra's AI suggested {canonical_type_id} from the document; the rules could not place "
                            "this document. Confirm the type."
                        )
                    elif routed is not None and routed.reading:
                        # Sustentra's AI is still reading the document to name its type (a long one, read across
                        # reader passes): nothing is decided or halted yet; the run says so and the next pass goes on.
                        canonical_type_id = None
                        canonical_type_source = "none"
                        type_pending = True
                    else:
                        canonical_type_id = None
                        canonical_type_source = "none"
                        warnings.append(
                            "No confident canonical_type_id available; target planning and candidate generation were skipped."
                        )
                        if halt_reason is None:
                            halt_reason = self._unsupported_halt(classification_result, parser_output)
                            warnings.append(halt_reason["message"])

                # A note from a person (prose, however many quantities it quotes) is not a bill or a record,
                # whoever suggested the type: the rules, the content check or Claude. It stops here, with a
                # plain reason, and waits in Unassigned documents.
                # (Not while the type read is unfinished: the type is empty only because the read goes on, and a halt
                # now would end it. These checks run once the read has named a type or given up.)
                if (not type_pending and (canonical_type_id is None or canonical_type_id in LAYOUT_EXTRACTOR_TYPE_IDS)
                        and looks_like_a_note(parser_output)):
                    canonical_type_id = None
                    canonical_type_source = "none"
                    extraction_targets = []
                    ai_routing = None
                    if halt_reason is not None:  # an earlier "closest match" reason would contradict this one
                        warnings[:] = [w for w in warnings if w != halt_reason["message"]]
                    halt_reason = {"code": HALT_UNSUPPORTED, "message": NOT_EVIDENCE_MESSAGE}
                    warnings.append(NOT_EVIDENCE_MESSAGE)

                # A contract or agreement (an electric service agreement, a supply contract) is not a bill either:
                # it states terms, not quantities used. It is never typed as a fuel or electricity record.
                if (not type_pending and (canonical_type_id is None or canonical_type_id in LAYOUT_EXTRACTOR_TYPE_IDS)
                        and looks_like_a_contract(parser_output)):
                    canonical_type_id = None
                    canonical_type_source = "none"
                    extraction_targets = []
                    ai_routing = None
                    if halt_reason is not None:
                        warnings[:] = [w for w in warnings if w != halt_reason["message"]]
                    halt_reason = {"code": HALT_UNSUPPORTED, "message": CONTRACT_MESSAGE}
                    warnings.append(CONTRACT_MESSAGE)

                # An evidence-pack index, table of contents or cover sheet lists other documents: it names their types
                # and periods but states none of their values, so it is never a bill. It waits unassigned.
                if (not type_pending and (canonical_type_id is None or canonical_type_id in LAYOUT_EXTRACTOR_TYPE_IDS)
                        and looks_like_an_index(parser_output)):
                    canonical_type_id = None
                    canonical_type_source = "none"
                    extraction_targets = []
                    ai_routing = None
                    if halt_reason is not None:
                        warnings[:] = [w for w in warnings if w != halt_reason["message"]]
                    halt_reason = {"code": HALT_UNSUPPORTED, "message": INDEX_MESSAGE}
                    warnings.append(INDEX_MESSAGE)

                # A water or sewer bill shares a gas bill's labels (account, meter, usage, billing period) and the classifier
                # takes it for fuel, but it names no fuel and states no energy: it is never a fuel record.
                if (not type_pending and (canonical_type_id is None or canonical_type_id in LAYOUT_EXTRACTOR_TYPE_IDS)
                        and looks_like_a_water_bill(parser_output)):
                    canonical_type_id = None
                    canonical_type_source = "none"
                    extraction_targets = []
                    ai_routing = None
                    if halt_reason is not None:
                        warnings[:] = [w for w in warnings if w != halt_reason["message"]]
                    halt_reason = {"code": HALT_UNSUPPORTED, "message": WATER_BILL_MESSAGE}
                    warnings.append(WATER_BILL_MESSAGE)

                if canonical_type_source in ("classifier", "content_check") and self._ai_routing.shadow:
                    # Shadow mode: Claude reads the document too, and may only disagree in a warning.
                    shadow = self._route(parser_output, org_id, engagement_id, include_optional, include_deprecated,
                                         quick=True, deadline=ai_deadline)
                    if shadow.status == "unavailable" or (shadow.status == "off" and shadow.warning):
                        # The rules placed this type; a failed check is a plain note, never an alarm.
                        warnings.append(DOUBLE_CHECK_SKIPPED)
                    # What the read ends as: a multi-type match narrowed to the type with its own reader is re-typed
                    # below, so the double-check is compared with that type, not the classifier's first match.
                    final_type = narrowed_to or canonical_type_id
                    if shadow.status == "suggested" and shadow.canonical_type_id != final_type:
                        if shadow.not_read or shadow.reading:
                            # DB-5: a check that stopped in the document is not a disagreement and holds nothing.
                            ai_routing = {**shadow.as_record(used=False, disagrees=False), "incomplete": True}
                        else:
                            type_disputed = True  # a whole check that disagrees holds the values until a person confirms
                            warnings.append(
                                f"ai_type_disagrees: the rules chose {final_type}, Sustentra's AI read the document "
                                f"as {shadow.canonical_type_id}. The type was not changed."
                            )
                            ai_routing = shadow.as_record(used=False, disagrees=True)
                    warnings.extend(shadow.notes())

            if canonical_type_id is None:
                stage_statuses.target_plan = "skipped"
                stage_statuses.candidate_generation = "skipped"
                run = self._build_pipeline_run(
                    pipeline_run_id=resolved_pipeline_run_id,
                    engagement_id=engagement_id,
                    evidence_id=resolved_evidence_id,
                    document_id=resolved_document_id,
                    processing_run_id=resolved_processing_run_id,
                    status="partial",
                    stage_statuses=stage_statuses,
                    input_file_name=resolved_file_name,
                    canonical_type_id=None,
                    canonical_type_source="none",
                    classification_status=classification_status,
                    parser_status=parser_status,
                    extraction_targets=[],
                    extraction_result=extraction_result,
                    warnings=warnings,
                    errors=errors,
                    created_at=created_at,
                    completed_at=self._clock(),
                    halt_reason=halt_reason,
                    ai_routing=ai_routing,
                )
                saved_run = self._persist_if_needed({**run, "org_id": org_id}, persist_run, extraction_result)
                return {
                    "pipeline_run": saved_run,
                    "parser_output": parser_output,
                    "classification_result": classification_result,
                    "extraction_targets": extraction_targets,
                    "extraction_result": extraction_result,
                    **self._reading_marker(warnings, halt_reason, halted_reading),
                }

            if extraction_targets:
                stage_statuses.target_plan = "completed"
            else:
                stage_statuses.target_plan = "partial"
                warnings.append(
                    "No extraction targets were generated for the resolved canonical type."
                )

            # PRO-185: a statement of both gas and electricity is read once for each, from that service's lines
            combined = combined_statement.find(
                parser_output, narrowed_to or canonical_type_id,
                lambda seen, type_id: self._extraction_service.extract({
                    "parser_output": seen, "evidence_id": resolved_evidence_id,
                    "extraction_targets": self._get_target_service().get_targets_for_canonical_type(
                        type_id, include_optional=include_optional, include_deprecated=include_deprecated)}),
            ) if extraction_targets else None
            reading_output = parser_output
            if combined is not None:
                canonical_type_id, narrowed_to = combined.primary, None
                extraction_targets = self._get_target_service().get_targets_for_canonical_type(
                    canonical_type_id, include_optional=include_optional, include_deprecated=include_deprecated)
                reading_output = combined.views[canonical_type_id]
                if type_disputed and (ai_routing or {}).get("canonical_type_id") == combined.other:
                    type_disputed = False  # it is both: the double-check read the other service
                    warnings[:] = [w for w in warnings if not str(w).startswith("ai_type_disagrees")]
                    ai_routing = {**(ai_routing or {}), "disagrees": False}

            if extraction_targets:
                extraction_result = self._extraction_service.extract(
                    {
                        "parser_output": reading_output,
                        "extraction_targets": extraction_targets,
                        "evidence_id": resolved_evidence_id,
                    }
                )
                stage_statuses.candidate_generation = "completed"
                overall_status = "partial" if unread_pages else "completed"
                halted_first: Any = None
                first_settings = getattr(self._ai_extraction, "settings", None) or get_settings()
                if (extraction_result.get("halt_reason") and narrowed_to is None
                        and ai_first_extraction.wanted(first_settings, canonical_type_id, extraction_result,
                                                       reading_output)):
                    # A rules halt on a type switched on for AI-first: the AI reads the document too. The halt stands
                    # unless the AI confirms the kind and finds records (then every value is an AI-only suggestion).
                    halted_rules = {k: v for k, v in extraction_result.items() if k != AI_MAY_READ}
                    halted_first = self._ai_first_reader().run(
                        parser_output=reading_output, rule_result=halted_rules, targets=extraction_targets,
                        canonical_type_id=canonical_type_id, file_name=resolved_file_name, org_id=org_id,
                        engagement_id=engagement_id, started=started, fallback=lambda: AssistOutcome(halted_rules),
                        progress=read_scope, decisions=lambda: self._decisions_on(resolved_document_id))
                    if halted_first.outcome.result.get("halt_reason"):
                        warnings.extend(halted_first.outcome.warnings)
                        halted_reading = bool(halted_first.outcome.reading)  # the next pass finishes the read
                        halted_first = None
                    else:
                        extraction_result = halted_first.outcome.result
                        overall_status = "partial"  # only the AI read it: nobody has checked its values
                extraction_result = {k: v for k, v in extraction_result.items() if k != AI_MAY_READ}
                if extraction_result.get("halt_reason"):
                    halt_reason = dict(extraction_result["halt_reason"])
                    stage_statuses.candidate_generation = "skipped"
                    overall_status = "partial"
                    warnings.append(halt_reason["message"])
                else:
                    if narrowed_to is not None:
                        warnings.append(
                            f"The classifier's first match was {canonical_type_id}; the document is read as "
                            f"{narrowed_to}, the match with its own reader."
                        )
                        canonical_type_id = narrowed_to
                    rule_result = extraction_result  # what the rules alone read: the agreement check labels these values

                    def todays_read() -> Any:
                        return self._ai_extraction.assist(
                            parser_output=reading_output,
                            extraction_result=extraction_result,
                            extraction_targets=extraction_targets,
                            canonical_type_id=canonical_type_id,
                            file_name=resolved_file_name,
                            org_id=org_id,
                            engagement_id=engagement_id,
                            started=started,
                            gap_targets=lambda: (
                                self._get_target_service().get_targets_for_canonical_type(
                                    canonical_type_id, include_deprecated=include_deprecated, include_ai_only=True)
                                if not planned_types or canonical_type_id in planned_types else []
                            ),  # a primary that is not among the planned types has no extra fields on this document
                            progress=read_scope,
                            grandfather=lambda: self._grandfathered(resolved_document_id),
                        )

                    ai_first_ran = False
                    if halted_first is not None:
                        # The rules halted and the AI read the document (above): its result is the reading.
                        assist, ai_first_ran = halted_first.outcome, halted_first.ran
                    elif ai_first_extraction.wanted(first_settings, canonical_type_id, extraction_result,
                                                    reading_output):
                        # AI-first (AI_FIRST_TYPES): Sustentra's AI reads the values, the rules check them.
                        first = self._ai_first_reader().run(
                            parser_output=reading_output, rule_result=extraction_result, targets=extraction_targets,
                            canonical_type_id=canonical_type_id, file_name=resolved_file_name, org_id=org_id,
                            engagement_id=engagement_id, started=started, fallback=todays_read,
                            progress=read_scope, decisions=lambda: self._decisions_on(resolved_document_id))
                        assist, ai_first_ran = first.outcome, first.ran
                        if first.held:
                            ai_first_held = True
                    else:
                        assist = todays_read()
                    extraction_result = assist.result
                    warnings.extend(assist.warnings)
                    warnings.extend(str(note) for note in extraction_result.get("notes") or [])
                    # The facility read waits while the values are still being read (what it looks at is the values'
                    # result): the next pass makes it.
                    suggestion = None if getattr(assist, "reading", False) else self._ai_facility.suggest(
                        parser_output=reading_output, extraction_result=extraction_result,
                        canonical_type_id=canonical_type_id, file_name=resolved_file_name, org_id=org_id,
                        engagement_id=engagement_id, document_id=resolved_document_id, warnings=warnings,
                        deadline=ai_deadline, **({"progress": read_scope} if read_scope is not None else {}))
                    if suggestion is not None:
                        extraction_result = {**extraction_result, "facility_suggestion": suggestion.as_record()}
                    ai_settings = getattr(self._ai_extraction, "settings", None) or get_settings()
                    if (ai_value_check.enabled(ai_settings) and ai_settings.ai_suggestions_enabled and org_id
                            and not getattr(assist, "reading", False) and not ai_first_ran):
                        # A second, independent read that only labels the rules' values (ai_value_check). It adds no
                        # warning: a check that stops never makes the document partly read.
                        extraction_result = ai_value_check.run(
                            self._ai_extraction, settings=ai_settings, parser_output=reading_output,
                            rule_result=rule_result, result=extraction_result, targets=extraction_targets,
                            canonical_type_id=canonical_type_id, file_name=resolved_file_name, org_id=org_id,
                            engagement_id=engagement_id, started=started)
            else:
                stage_statuses.candidate_generation = "skipped"
                overall_status = "partial"
            extraction_result = printed_total.noted(extraction_result, reading_output)
            if combined is not None and not extraction_result.get("halt_reason") \
                    and not any(str(w).startswith(dp.READING) for w in warnings):
                other_result, other_warnings, other_held = self._read_other_service(
                    combined, evidence_id=resolved_evidence_id, document_id=resolved_document_id,
                    file_name=resolved_file_name, org_id=org_id, engagement_id=engagement_id, started=started,
                    include_optional=include_optional, include_deprecated=include_deprecated)
                extraction_result = combined_statement.merge(combined, extraction_result, other_result)
                other_warnings = [*combined.notes, *other_warnings]
                warnings.extend(w for w in other_warnings if w not in warnings)
                if other_held and overall_status == "completed":
                    overall_status = "partial"
            if type_disputed and canonical_type_id and not self._type_confirmed(
                    org_id, resolved_document_id, canonical_type_id):
                extraction_result = hold_values(extraction_result)
            if (overall_status == "completed" and extraction_targets and canonical_type_id not in LAYOUT_READ_TYPE_IDS
                    and not any(str(w).startswith(dp.READING) for w in warnings)
                    and not any(i.get("raw_value") is not None or i.get("normalized_value") is not None
                                for i in extraction_result.get("items") or [])):
                # A type read by its field list (no layout reader of its own) where nothing at all was found, a
                # register or a scan the label reader cannot use: it stays partial, with a plain reason.
                overall_status = "partial"
                warnings.append(f"No values were read from this document as {canonical_type_id}. Check the document type, "
                                "or enter the values yourself.")
            if overall_status == "completed" and any(str(w).startswith((READ_IN_PART, dp.READING)) for w in warnings):
                overall_status = "partial"  # an AI read (type, values, facility) stopped in the document, or goes on
            if overall_status == "completed" and ai_first_held:
                overall_status = "partial"  # AI-first: the two readers contradict on facility, fuel or kind

            run = self._build_pipeline_run(
                pipeline_run_id=resolved_pipeline_run_id,
                engagement_id=engagement_id,
                evidence_id=resolved_evidence_id,
                document_id=resolved_document_id,
                processing_run_id=resolved_processing_run_id,
                status=overall_status,
                stage_statuses=stage_statuses,
                input_file_name=resolved_file_name,
                canonical_type_id=canonical_type_id,
                canonical_type_source=canonical_type_source,
                classification_status=classification_status,
                parser_status=parser_status,
                extraction_targets=extraction_targets,
                extraction_result=extraction_result,
                warnings=warnings,
                errors=errors,
                created_at=created_at,
                completed_at=self._clock(),
                halt_reason=halt_reason,
                ai_routing=ai_routing,
            )
            saved_run = self._persist_if_needed({**run, "org_id": org_id}, persist_run, extraction_result)
            return {
                "pipeline_run": saved_run,
                "parser_output": parser_output,
                "classification_result": classification_result,
                "extraction_targets": extraction_targets,
                "extraction_result": extraction_result,
                **self._reading_marker(warnings, halt_reason, halted_reading),
            }
        except Exception as exc:
            errors.append(f"Pipeline orchestration failed: {exc}")
            if stage_statuses.parse == "not_started":
                stage_statuses.parse = "failed"
            elif stage_statuses.classify == "not_started":
                stage_statuses.classify = "failed"
            elif stage_statuses.target_plan == "not_started":
                stage_statuses.target_plan = "failed"
            elif stage_statuses.candidate_generation == "not_started":
                stage_statuses.candidate_generation = "failed"

            run = self._build_pipeline_run(
                pipeline_run_id=resolved_pipeline_run_id,
                engagement_id=engagement_id,
                evidence_id=resolved_evidence_id,
                document_id=resolved_document_id,
                processing_run_id=resolved_processing_run_id,
                status="failed",
                stage_statuses=stage_statuses,
                input_file_name=resolved_file_name,
                canonical_type_id=canonical_type_id,
                canonical_type_source=canonical_type_source,
                classification_status=classification_status,
                parser_status=parser_status,
                extraction_targets=extraction_targets,
                extraction_result=extraction_result,
                warnings=warnings,
                errors=errors,
                created_at=created_at,
                completed_at=self._clock(),
                ai_routing=ai_routing,
            )
            saved_run = self._persist_if_needed({**run, "org_id": org_id}, persist_run, extraction_result)
            return {
                "pipeline_run": saved_run,
                "parser_output": parser_output,
                "classification_result": classification_result,
                "extraction_targets": extraction_targets,
                "extraction_result": extraction_result,
            }

    def _read_other_service(self, combined: combined_statement.Combined, *, evidence_id: str, document_id: str,
                            file_name: str, org_id: str | None, engagement_id: str, started: float,
                            include_optional: bool, include_deprecated: bool) -> tuple[dict, list[str], bool]:
        """PRO-185: (the read of the statement's other service, its warnings, whether Sustentra's AI and the rules
        contradict each other). Read as the file's own type is: the rules, then AI-first or the AI's fill. No saved
        progress: a processing run keeps one read's, and that is the first service's."""

        type_id, seen = combined.other, combined.views[combined.other]
        targets = self._get_target_service().get_targets_for_canonical_type(
            type_id, include_optional=include_optional, include_deprecated=include_deprecated)
        result = self._extraction_service.extract(
            {"parser_output": seen, "extraction_targets": targets, "evidence_id": evidence_id})
        result = {k: v for k, v in result.items() if k != AI_MAY_READ}

        def todays_read() -> Any:
            return self._ai_extraction.assist(
                parser_output=seen, extraction_result=result, extraction_targets=targets, canonical_type_id=type_id,
                file_name=file_name, org_id=org_id, engagement_id=engagement_id, started=started,
                gap_targets=lambda: self._get_target_service().get_targets_for_canonical_type(
                    type_id, include_deprecated=include_deprecated, include_ai_only=True),
                progress=None, grandfather=lambda: self._grandfathered(document_id))

        held = False
        settings = getattr(self._ai_extraction, "settings", None) or get_settings()
        if ai_first_extraction.wanted(settings, type_id, result, seen):
            first = self._ai_first_reader().run(
                parser_output=seen, rule_result=result, targets=targets, canonical_type_id=type_id,
                file_name=file_name, org_id=org_id, engagement_id=engagement_id, started=started,
                fallback=todays_read, progress=None, decisions=lambda: self._decisions_on(document_id))
            assist, held = first.outcome, bool(first.held)
        else:
            assist = todays_read()
        warnings = [*assist.warnings, *(str(note) for note in assist.result.get("notes") or [])]
        return printed_total.noted(assist.result, seen), warnings, held

    def get_pipeline_run(self, pipeline_run_id: str) -> dict | None:
        return self._pipeline_repository.get_by_id(pipeline_run_id)

    def latest_runs_by_document(self, engagement_id: str) -> dict[str, dict]:
        """Each document's latest pipeline run of an engagement, by document id (one read)."""

        latest: dict[str, dict] = {}
        for record in self._pipeline_repository.list_by_engagement(engagement_id):
            if record.get("document_id"):
                latest[str(record["document_id"])] = record  # oldest first: the last one wins
        return latest

    def latest_runs_by_evidence(self, engagement_id: str) -> dict[str, dict]:
        """Each evidence id's latest pipeline run of an engagement, by evidence id (one read): the run
        ``get_latest_run_by_evidence`` finds for it. Runs are always stamped with the engagement of their document
        (``PipelineRun.engagement_id`` is required), and evidence ids are made by the server per upload, so a run of
        another engagement is never counted here."""

        latest: dict[str, dict] = {}
        for record in self._pipeline_repository.list_by_engagement(engagement_id):
            if record.get("evidence_id"):
                latest[str(record["evidence_id"])] = record  # oldest first: the last one wins
        return latest

    def get_pipeline_runs(self, pipeline_run_ids: list[str]) -> dict[str, dict]:
        """The pipeline runs with these ids, by id (one read)."""

        return self._pipeline_repository.get_by_ids(pipeline_run_ids)

    def latest_run_for_document(self, document: dict) -> dict | None:
        """One document's latest pipeline run (by its document id, so a document with no evidence id is found too)."""

        document_id = document.get("document_id")
        return self._pipeline_repository.get_latest_by_document(str(document_id)) if document_id else None

    def list_runs_by_evidence(self, evidence_id: str) -> list[dict]:
        return self._pipeline_repository.list_by_evidence(evidence_id)

    def get_latest_run_by_evidence(self, evidence_id: str) -> dict | None:
        return self._pipeline_repository.get_latest_by_evidence(evidence_id)

    def get_evidence_status(self, evidence_id: str) -> dict:
        """Status of an evidence id. ``review_decision_count`` counts the stored decisions (the history,
        including any a re-read made void); the approved fields come from the guarded projection."""

        latest_pipeline_run = self._pipeline_repository.get_latest_by_evidence(evidence_id)
        review_decisions = self._review_service.list_by_evidence(evidence_id)
        latest_approved_evidence = self._approved_evidence_service.get_latest_by_evidence(
            evidence_id
        )

        approved_field_count = 0
        review_status = "in_review"
        if latest_approved_evidence:
            approved_field_count = int(latest_approved_evidence.get("approved_field_count") or 0)
            review_status = str(latest_approved_evidence.get("review_status") or "in_review")

        return {
            "evidence_id": evidence_id,
            "latest_pipeline_run": latest_pipeline_run,
            "review_decision_count": len(review_decisions),
            "latest_approved_evidence": latest_approved_evidence,
            "approved_field_count": approved_field_count,
            "review_status": review_status,
        }

    @staticmethod
    def _fuel_content_confirmed(classification_result: dict, parser_output: dict) -> str | None:
        """Scope 1 fuel type to accept for a low-confidence classification, or None.

        A fuel type must be the best match overall (ties with non-fuel types are settled
        by its content check, which rejects electricity) and score at least the floor.
        When stationary and mobile tie, explicit context decides (vehicle/fleet/fuel-card
        cues vs boiler/generator/building cues); without one-sided cues nothing is
        accepted. The chosen type must not contradict the cues and must pass its
        extractor's content check.
        """

        if classification_result.get("status") != "low_confidence":
            return None
        matches = [m for m in classification_result.get("candidate_matches") or [] if isinstance(m, dict)]
        if not matches:
            return None
        best = max(float(m.get("confidence") or 0) for m in matches)
        leaders = {m.get("canonical_type_id") for m in matches if float(m.get("confidence") or 0) == best}
        fuel_leaders = leaders & FUEL_TYPE_IDS
        if not fuel_leaders or best < FUEL_CONTENT_CHECK_FLOOR:
            return None
        mobile, stationary = fuel_use_cues(parser_output)
        fuel_type: str
        if len(fuel_leaders) > 1:
            if mobile and not stationary:
                fuel_type = MOBFUEL_TYPE_ID
            elif stationary and not mobile:
                fuel_type = FUELQTY_TYPE_ID
            else:
                return None
        else:
            fuel_type = str(next(iter(fuel_leaders)))
        if (fuel_type == FUELQTY_TYPE_ID and PipelineOrchestrationService._fuel_cues_conflict(fuel_type, mobile, stationary)
                and may_switch_to_mobile(parser_output) and MobileCombustionExtractor().confirms(parser_output)):
            return MOBFUEL_TYPE_ID  # a delivery to a vehicle fuel tank: the context is the fleet's and the content reads
        if PipelineOrchestrationService._fuel_cues_conflict(fuel_type, mobile, stationary):
            # A run log (run hours plus fuel added) is a generator's, whatever the classifier guessed: read it
            # as stationary fuel use, as a confident classification already does. Any other mixed-cue document
            # (for example a bulk diesel statement for a standby generator) stays untyped for the reviewer.
            if fuel_type != MOBFUEL_TYPE_ID or not StationaryCombustionExtractor().reads_as_fuelless_run_log(
                parser_output
            ):
                return None
            fuel_type = FUELQTY_TYPE_ID
        if fuel_type == MOBFUEL_TYPE_ID and has_stationary_signal(parser_output):
            return None  # vehicle and site signals together are never guessed
        extractor = StationaryCombustionExtractor() if fuel_type == FUELQTY_TYPE_ID else MobileCombustionExtractor()
        return fuel_type if extractor.confirms(parser_output) else None

    @staticmethod
    def _layout_content_confirmed(classification_result: dict, parser_output: dict) -> str | None:
        """The type of a spreadsheet, CSV or Word document whose data table was read by its layout, for a low-confidence
        classification (its headers are ordinary: "Month", "Usage (kWh)", "Facility", "Quantity", "Unit", so no type
        scores well). The table's own units decide: kWh/MWh readings are purchased electricity, a fuel unit a combusted
        fuel (vehicle or equipment cues decide between mobile and stationary), and the chosen type's own content check
        must pass. A company's GHG summary (a summary type among the matches, or tonnes of CO2e and scopes in the text)
        is never read this way."""

        if classification_result.get("status") != "low_confidence":
            return None
        matches = [m for m in classification_result.get("candidate_matches") or [] if isinstance(m, dict)]
        if any(m.get("canonical_type_id") in SUMMARY_TYPES and float(m.get("confidence") or 0) >= FUEL_CONTENT_CHECK_FLOOR
               for m in matches):
            return None
        texts = [str(b.get("text") or "") for b in parser_output.get("text_blocks") or [] if isinstance(b, dict)]
        folded = unicodedata.normalize("NFKC", "\n".join(texts))  # "CO₂e" with a subscript 2 reads as "CO2e"
        reader = StationaryCombustionExtractor()
        rows = reader._rows(parser_output)
        # only a heading says what a document is: a header row or a title line (no figures in it), never a note or a footer
        headings = unicodedata.normalize("NFKC", "\n".join(
            row.text for row in rows if not any(_digit_cell(c.text) for c in row.cells) and _is_heading(row.text)))
        if _GHG_SUMMARY_WORDS.search(headings) or _GHG_STRONG_WORDS.search(folded):
            return None
        if RefrigerantServiceExtractor().confirms(parser_output):
            return None  # a refrigerant log is not a fuel or electricity table
        records = reader._layout_records(rows)
        if not records:
            return None
        electric = sum(1 for r in records if fuel_units.canonical_unit(r.unit_raw) in ELECTRIC_UNITS)
        chosen: str
        if electric >= len(records) - electric:
            chosen = ELEC_TYPE_ID
            extractor: Any = ElectricityExtractor()
        else:
            # The kind of use decides, never a default: vehicles (a truck, a van, a forklift, a fleet, TRK- or unit numbers)
            # make it mobile fuel; equipment (a boiler, a generator, a furnace) or a gas-only unit makes it stationary;
            # both together, or neither with a liquid or solid fuel, is left to a person (no type).
            fuel_type = PipelineOrchestrationService._layout_fuel_type(
                folded, [r.unit_raw or "" for r in records if fuel_units.canonical_unit(r.unit_raw) not in ELECTRIC_UNITS])
            if fuel_type is None:
                return None
            chosen = fuel_type
            extractor = MobileCombustionExtractor() if chosen == MOBFUEL_TYPE_ID else StationaryCombustionExtractor()
        return chosen if extractor.confirms(parser_output) else None

    @staticmethod
    def _layout_fuel_type(folded: str, units: list[str]) -> str | None:
        """Mobile or stationary fuel for the fuel units a table's data lines state: the kind of use decides, never a default.
        Vehicles (a truck, a van, a forklift, a fleet, TRK- or unit numbers) make it mobile fuel; equipment (a boiler, a
        generator, a furnace) or a gas-only unit makes it stationary; both together, or neither with a liquid or solid fuel,
        is left to a person (``None``)."""

        vehicle = bool(_VEHICLE_WORDS.search(folded))
        equipment = bool(_EQUIPMENT_WORDS.search(folded))
        gas_only = all(fuel_units.dimension_of(u) in (fuel_units.GAS_VOLUME, fuel_units.ENERGY) for u in units)
        if vehicle and not equipment:
            return MOBFUEL_TYPE_ID
        if (equipment or gas_only) and not vehicle:
            return FUELQTY_TYPE_ID
        return None

    @staticmethod
    def _electricity_reroute(canonical_type_id: str | None, parser_output: dict) -> bool:
        """True when a document classified as a stationary fuel bill is really an electricity bill.

        Gas and electric bills share most header vocabulary (account number, service
        address, billing period, usage), so the classifier can pick CT-S1-FUELQTY for an
        electricity bill. The unit decides: kWh/MWh quantities with no combusted fuel
        named mean purchased electricity (Scope 2). Mobile fuel is left alone. A district
        heating or cooling bill in MWh is purchased heat, not electricity: the thermal check
        takes it (and declines any bill that names electricity in words).
        """

        if canonical_type_id != FUELQTY_TYPE_ID:
            return False
        if StationaryCombustionExtractor().confirms(parser_output) or ThermalExtractor().confirms(parser_output):
            return False
        return ElectricityExtractor().confirms(parser_output)

    @staticmethod
    def _thermal_reroute(canonical_type_id: str | None, parser_output: dict) -> bool:
        """True when a document classified as a utility bill (fuel or electricity) is really a
        steam, hot water or chilled water bill: it names one, states a thermal quantity, and
        names neither a combusted fuel nor electricity in words. Heat billed in MWh counts:
        the unit alone does not make it electricity."""

        if canonical_type_id not in (FUELQTY_TYPE_ID, ELEC_TYPE_ID):
            return False
        thermal = ThermalExtractor()
        if canonical_type_id == FUELQTY_TYPE_ID:
            # A fuel bill is re-typed only when nothing on it is gas: no gas word, no heat-unit line that is not the
            # product's own (another building, a transport line). Mixed evidence stays held.
            return (thermal.confirms(parser_output) and thermal.only_thermal(parser_output)) \
                or thermal.confirms_held_steam(parser_output)
        return thermal.confirms(parser_output)

    @staticmethod
    def _utility_guess(classification_result: dict, parser_output: dict, types: set[str]) -> bool:
        """True when a low-confidence classification leads with one of ``types``, or with
        vehicle fuel on a document that does not read as a fleet log. A sparse bill (a phone
        photo with a kWh total and a period) matches vehicle-fuel vocabulary ("period")
        as well as anything, so the weak guess must not keep a utility bill from its check."""

        if classification_result.get("status") != "low_confidence":
            return False
        matches = [m for m in classification_result.get("candidate_matches") or [] if isinstance(m, dict)]
        if not matches:
            return False
        best = max(float(m.get("confidence") or 0) for m in matches)
        if best < FUEL_CONTENT_CHECK_FLOOR:
            return False
        leaders = {m.get("canonical_type_id") for m in matches if float(m.get("confidence") or 0) == best}
        if leaders & types:
            return True
        return MOBFUEL_TYPE_ID in leaders and not MobileCombustionExtractor().confirms(parser_output)

    @staticmethod
    def _thermal_content_confirmed(classification_result: dict, parser_output: dict) -> str | None:
        """CT-S2-THERMAL for a low-confidence classification whose best match is a utility-bill
        type, when the document is a steam, hot water or chilled water bill."""

        if not PipelineOrchestrationService._utility_guess(
            classification_result, parser_output, {FUELQTY_TYPE_ID, ELEC_TYPE_ID, THERMAL_TYPE_ID}
        ):
            return None
        return THERMAL_TYPE_ID if ThermalExtractor().confirms(parser_output) else None

    @staticmethod
    def _electricity_content_confirmed(classification_result: dict, parser_output: dict) -> str | None:
        """CT-S2-ELEC for a low-confidence classification whose best match is a utility-bill
        type (stationary fuel or electricity), when the document's quantities are
        electricity and no combusted fuel is named."""

        if not PipelineOrchestrationService._utility_guess(classification_result, parser_output, {FUELQTY_TYPE_ID, ELEC_TYPE_ID}):
            return None
        if StationaryCombustionExtractor().confirms(parser_output) or ThermalExtractor().confirms(parser_output):
            return None
        return ELEC_TYPE_ID if ElectricityExtractor().confirms(parser_output) else None

    @staticmethod
    def _refrigerant_content_confirmed(classification_result: dict, parser_output: dict) -> str | None:
        """CT-S1-REFRSVC for a low-confidence classification whose best match is a
        fluorinated-gas type, when the document names a refrigerant and an amount."""

        if classification_result.get("status") != "low_confidence":
            return None
        matches = [m for m in classification_result.get("candidate_matches") or [] if isinstance(m, dict)]
        if not matches:
            return None
        best = max(float(m.get("confidence") or 0) for m in matches)
        leaders = {m.get("canonical_type_id") for m in matches if float(m.get("confidence") or 0) == best}
        if not leaders & (FGAS_RELATED_TYPE_IDS | {REFRIGERANT_TYPE_ID}) or best < FUEL_CONTENT_CHECK_FLOOR:
            return None
        return REFRIGERANT_TYPE_ID if RefrigerantServiceExtractor().confirms(parser_output) else None

    @staticmethod
    def _fuel_log_reroute(parser_output: dict) -> bool:
        """A document taken for a vehicle or equipment list (from its file name or a word like "forklift") whose
        content is dated fuel quantities, and which carries no VIN or serial column: a fuel log."""

        texts = [str(p.get("text") or "") for p in parser_output.get("pages") or [] if isinstance(p, dict)]
        texts += [str(b.get("text") or "") for b in parser_output.get("text_blocks") or [] if isinstance(b, dict)]
        if re.search(r"\bvin\b|serial|model year|registration|license plate", "\n".join(texts), re.IGNORECASE):
            return False
        if has_stationary_signal(parser_output) or not may_switch_to_mobile(parser_output):
            return False  # a generator, a heater or a building tank in the file: not for a rule to split
        return MobileCombustionExtractor().confirms(parser_output)

    @staticmethod
    def _fuel_cues_conflict(fuel_type: str, mobile: list[str], stationary: list[str]) -> bool:
        """True when the document's context clearly says the other kind of fuel use."""

        if fuel_type == FUELQTY_TYPE_ID:
            return bool(mobile) and not stationary
        if fuel_type == MOBFUEL_TYPE_ID:
            return bool(stationary) and not mobile
        return False

    @staticmethod
    def _unreadable_halt(parser_output: dict) -> dict[str, str]:
        details = "; ".join(
            str(w.get("message")) for w in (parser_output.get("warnings") or []) if isinstance(w, dict) and w.get("message")
        )
        message = (
            "Unreadable document: no text could be extracted (for example a scan without a text layer "
            "while OCR is off, a password-protected or corrupt file)."
        )
        codes = {str(w.get("code")) for w in (parser_output.get("warnings") or []) if isinstance(w, dict)}
        if SCAN_CAP_REACHED in codes:
            return {"code": HALT_SCAN_LIMIT, "message": SCAN_LIMIT_SENTENCE}
        if SCAN_UNCHECKED in codes:
            return {"code": HALT_SCAN_UNCHECKED, "message": SCAN_UNCHECKED_SENTENCE}
        if "password_protected" in codes:
            if parser_output.get("parser_name") == EMAIL_PARSER_NAME:
                return {"code": HALT_PASSWORD_PROTECTED, "message": ENCRYPTED_EMAIL}
            return {"code": HALT_PASSWORD_PROTECTED, "message": PASSWORD_PROTECTED}
        scanned_pdf = "empty_page_text" in codes and parser_output.get("parser_name") in PDF_PARSER_NAMES
        if ("ocr_not_implemented" in codes or scanned_pdf) and not ParserService._textract_enabled():
            return {"code": HALT_OCR_REQUIRED,
                    "message": "This is a photo or a scan without a text layer. Its text can be read once OCR "
                               "(Textract) is switched on; until then, ask for a text PDF or the original file."}
        return {"code": HALT_UNREADABLE, "message": f"{message} Parser said: {details}" if details else message}

    @staticmethod
    def _unsupported_halt(classification_result: dict, parser_output: dict | None = None) -> dict[str, str]:
        primary = classification_result.get("primary_canonical_type_id")
        confidence = classification_result.get("confidence")
        threshold = classification_result.get("threshold")
        if primary and confidence is not None and threshold is not None:
            message = (
                f"Unsupported document type: the closest match was {primary} with confidence "
                f"{float(confidence):.2f}, below the {float(threshold):.2f} needed to extract automatically. "
                "Set the document type manually if it is a supported type."
            )
        else:
            message = "Unsupported document type: it does not match any known evidence type."
        fuel_matches = {
            m.get("canonical_type_id") for m in classification_result.get("candidate_matches") or []
            if isinstance(m, dict) and m.get("canonical_type_id") in FUEL_TYPE_IDS
        }
        if fuel_matches and parser_output is not None and names_combusted_fuel(parser_output):
            mobile, stationary = fuel_use_cues(parser_output)
            if mobile and stationary:
                message += f" It mentions both mobile ({', '.join(mobile)}) and stationary ({', '.join(stationary)}) fuel use."
            elif mobile:
                message += f" It reads as mobile fuel use ({', '.join(mobile)}): CT-S1-MOBFUEL is likely."
            elif stationary:
                message += f" It reads as stationary fuel use ({', '.join(stationary)}): CT-S1-FUELQTY is likely."
            else:
                message += " It names a fuel but nothing says whether it was burned in vehicles or on site."
        return {"code": HALT_UNSUPPORTED, "message": message}

    @staticmethod
    def _parser_stage_status(parser_status: str | None) -> PipelineStageStatus:
        if parser_status == "parsed":
            return "completed"
        if parser_status in {"partial", "empty"}:
            return "partial"
        if parser_status == "failed":
            return "failed"
        return "partial"

    @staticmethod
    def _classification_stage_status(classification_status: str | None) -> PipelineStageStatus:
        if classification_status in {"classified", "multi_type_candidate", "low_confidence"}:
            return "completed"
        if classification_status in {"unclassified", None, ""}:
            return "partial"
        if classification_status == "failed":
            return "partial"
        return "partial"

    def _get_target_service(self):
        return self._target_service

    def _persist_if_needed(self, run: dict, persist_run: bool, extraction_result: dict | None = None) -> dict:
        if not persist_run:
            return copy.deepcopy(run)
        saved = self._pipeline_repository.save(run)
        if extraction_result is not None:
            self._extraction_result_repository.save(
                {
                    "pipeline_run_id": run.get("pipeline_run_id"),
                    "engagement_id": run.get("engagement_id"),
                    "evidence_id": run.get("evidence_id"),
                    "document_id": run.get("document_id"),
                    "canonical_type_id": run.get("canonical_type_id"),
                    "status": run.get("status"),
                    "candidate_count": int(extraction_result.get("candidate_count") or 0),
                    "items": copy.deepcopy(extraction_result.get("items") or []),
                    **({"facility_suggestion": copy.deepcopy(extraction_result["facility_suggestion"])}
                       if extraction_result.get("facility_suggestion") else {}),
                    # the agreement check's counts (ai_value_check); present only when the check ran
                    **({ai_value_check.SUMMARY_KEY: copy.deepcopy(extraction_result[ai_value_check.SUMMARY_KEY])}
                       if isinstance(extraction_result.get(ai_value_check.SUMMARY_KEY), dict) else {}),
                    "org_id": run.get("org_id"),
                    "created_at": run.get("completed_at") or run.get("created_at"),
                }
            )
        return saved

    def list_extraction_results_by_document(self, document_id: str) -> list[dict]:
        """Every persisted extraction result for a document, oldest first."""
        return with_read_trail(lift_confirmed(self._extraction_result_repository.list_by_document(document_id),
                                              self._type_confirmation_store))

    def list_extraction_results_by_documents(self, document_ids: list[str]) -> dict[str, list[dict]]:
        """The same, for many documents in one read: oldest first, by document id (every id is a key)."""
        grouped = self._extraction_result_repository.list_by_documents(document_ids)
        return {document_id: with_read_trail(lift_confirmed(records, self._type_confirmation_store))
                for document_id, records in grouped.items()}

    def extraction_stamp(self, engagement_id: str) -> str:
        """Changes whenever an extraction result of the engagement's documents is added."""
        return self._extraction_result_repository.engagement_stamp(engagement_id)

    def list_extraction_results_by_evidence(self, evidence_id: str) -> list[dict]:
        """Every persisted extraction result for an evidence id, oldest first."""
        results = lift_confirmed(self._extraction_result_repository.list_by_evidence(evidence_id),
                                 self._type_confirmation_store)
        by_document: dict[Any, list[dict]] = {}
        for result in results:
            by_document.setdefault(result.get("document_id"), []).append(result)
        marked = {d: iter(with_read_trail(found)) for d, found in by_document.items()}
        return [next(marked[r.get("document_id")]) for r in results]  # the same order, each document's own trail

    def _build_pipeline_run(
        self,
        *,
        pipeline_run_id: str,
        engagement_id: str,
        evidence_id: str,
        document_id: str,
        processing_run_id: str,
        status: str,
        stage_statuses: PipelineStageStatuses,
        input_file_name: str | None,
        canonical_type_id: str | None,
        canonical_type_source: str,
        classification_status: str | None,
        parser_status: str | None,
        extraction_targets: list[dict],
        extraction_result: dict,
        warnings: list[str],
        errors: list[str],
        created_at: str,
        completed_at: str,
        halt_reason: dict[str, str] | None = None,
        ai_routing: dict[str, Any] | None = None,
    ) -> dict:
        items = extraction_result.get("items") or []
        if not isinstance(items, list):
            items = []

        candidate_count = int(extraction_result.get("candidate_count") or len(items))
        found_candidate_count = sum(1 for item in items if self._candidate_has_value(item))
        missing_candidate_count = max(candidate_count - found_candidate_count, 0)
        low_confidence_candidate_count = sum(
            1 for item in items if self._candidate_is_low_confidence(item)
        )

        model = PipelineRun(
            pipeline_run_id=pipeline_run_id,
            engagement_id=engagement_id,
            evidence_id=evidence_id,
            document_id=document_id,
            processing_run_id=processing_run_id,
            status=cast(PipelineStatus, status),
            stage_statuses=PipelineStageStatuses(**stage_statuses.model_dump()),
            input_file_name=input_file_name,
            canonical_type_id=canonical_type_id,
            canonical_type_source=cast(CanonicalTypeSource, canonical_type_source),
            classification_status=classification_status,
            parser_status=parser_status,
            target_count=len(self._expected_targets(extraction_targets, items)),
            candidate_count=candidate_count,
            found_candidate_count=found_candidate_count,
            missing_candidate_count=missing_candidate_count,
            low_confidence_candidate_count=low_confidence_candidate_count,
            warnings=[str(item) for item in warnings],
            errors=[str(item) for item in errors],
            halt_reason=HaltReason(**halt_reason) if halt_reason else None,
            ai_routing=AiRoutingRecord(**ai_routing) if ai_routing else None,
            created_at=created_at,
            completed_at=completed_at,
            artifacts={
                "parser_output_path": None,
                "candidate_output_path": None,
                "approved_evidence_id": None,
            },
        )
        dumped = model.model_dump()
        if dumped["ai_routing"] is None:
            del dumped["ai_routing"]  # a run Claude did not read is stored exactly as before
        return dumped

    @staticmethod
    def _reading_marker(warnings: list[str], halt_reason: dict[str, str] | None,
                        halted_reading: bool = False) -> dict[str, bool]:
        """``{"ai_reading": True}`` when an AI read of the document stopped for time and its progress is kept, so
        the reader's next pass goes on (the run is queued again, no attempt used). Never with a halt, except when the
        halt is the rules' and the AI-first read of that document stopped for time (``halted_reading``): the next pass
        finishes that read, then lifts the halt or keeps it. The facility read and the agreement check do not run
        while the halt stands."""

        if (halt_reason is None or halted_reading) and any(str(w).startswith(dp.READING) for w in warnings):
            return {"ai_reading": True,
                    **({"ai_busy": True} if any(dp.BUSY_NOTE in str(w) for w in warnings) else {})}
        return {}

    def _route(self, parser_output: dict, org_id: str | None, engagement_id: str, include_optional: bool,
               include_deprecated: bool, quick: bool = False, deadline: Any = None,
               progress: Any = None) -> RoutingResult:
        """Claude's suggestion for the document's type (a no-op, ``off``, when AI is not enabled)."""

        def has_targets(type_id: str) -> bool:
            return bool(self._get_target_service().get_targets_for_canonical_type(
                type_id, include_optional=include_optional, include_deprecated=include_deprecated))

        extra: dict[str, Any] = {"quick": True} if quick else {}  # only the optional double-check asks for the quick client
        if deadline is not None:
            extra["deadline"] = deadline
        if progress is not None and not quick:
            extra["progress"] = progress
        result: RoutingResult = self._ai_routing.suggest(
            parser_output, org_id=org_id, engagement_id=engagement_id, has_targets=has_targets, **extra)
        return result

    def plan_split(self, *, local_file_path: str, document_id: str, engagement_id: str, org_id: str | None,
                   mime_type: str | None = None, file_name: str | None = None) -> ds.SplitPlan | None:
        """How a PDF that holds several document types is split (DB-10), or ``None`` to read it as one document: not a
        PDF, under two pages or over ``MAX_SPLIT_PAGES``, no text (a scan with OCR off), encrypted or damaged, fewer
        than two different types, or the AI read the unsure pages needed could not be made (the monthly limit, a failure).
        Never raises. Reads nothing twice: the parse is the kept one, and the AI answer is cached by the text."""

        try:
            path = Path(local_file_path)
            if not org_id or ParserService.parser_kind(path, mime_type) != "pdf":
                return None
            from backend.app.services.document_chunk_service import pdf_page_count

            count = pdf_page_count(path)
            if count is None or count < ds.MIN_PAGES or count > ds.MAX_SPLIT_PAGES:
                return None
            parser_output = self._parser_service.parse_document(
                file_path=str(path), document_id=document_id, processing_run_id=self._id_factory("split", document_id),
                mime_type=mime_type, org_id=org_id)
            if parser_output.get("status") not in ("parsed", "partial"):
                return None
            pages = ds.page_numbers(parser_output)
            if len(pages) < ds.MIN_PAGES:
                return None

            def has_targets(type_id: str) -> bool:
                return bool(self._get_target_service().get_targets_for_canonical_type(type_id, include_optional=True))

            def classify(piece: dict) -> dict:
                return cast(dict, self._classification_service.classify(
                    {"document_id": document_id, "engagement_id": engagement_id, "file_name": file_name,
                     "parser_output": piece}))

            found = ds.page_types(parser_output, classify, has_targets, pages)
            confirmed: list[tuple[int, str]] = []
            settings = getattr(self._ai_routing, "settings", None) or get_settings()
            if len(found) < len(pages) and settings.ai_suggestions_enabled:  # the rules are unsure of some pages
                deadline = dp.deadline_for(settings, time.monotonic(), time.monotonic)
                routed = self._ai_routing.suggest(parser_output, org_id=org_id, engagement_id=engagement_id,
                                                  has_targets=has_targets, document_id=document_id,
                                                  deadline=deadline, all_parts=True)
                if routed.warning or routed.not_read or routed.reading or routed.status == "unavailable":
                    return None  # the unsure pages could not be named: read as one document, as today
                found = ds.fill_from_ai(found, pages, routed.segments)
                confirmed = [(int(v[4]), str(v[0])) for v in routed.segments if v[3] == "high" and isinstance(v[4], int)]
            return ds.plan(ds.segments_of(found, pages, count, confirmed), count)
        except Exception as exc:  # a split that cannot be worked out is a normal read, never a failed one
            logger.warning("split_plan_failed", extra={"error_type": type(exc).__name__})
            return None

    @staticmethod
    def _layout_reading_kind(record: Any) -> str | None:
        """What a reading of a table is evidence of: ``electricity`` (a kWh or MWh quantity whose header or stream names no
        fuel), ``fuel`` (a fuel unit whose header or stream does not name electricity), or ``None``: a quantity whose unit and
        words disagree ("Natural gas (kWh)"), that is not a fuel unit, or that names something neither type reads (steam,
        water, solar generation). Only the reading's own unit, header and stream decide, never the rest of the table."""

        unit = fuel_units.canonical_unit(record.unit_raw)
        if not unit:
            return None
        text = " ".join(t for t in (record.quantity_header, record.fuel.raw if record.fuel is not None else None) if t)
        if _OTHER_NAME.search(text):
            return None
        if unit in ELECTRIC_UNITS:
            return None if (_FUEL_NAME.search(text) or detect_fuel(text)) else KIND_ELECTRICITY
        if fuel_units.dimension_of(unit) not in (fuel_units.ENERGY, fuel_units.GAS_VOLUME, fuel_units.LIQUID_VOLUME,
                                                 fuel_units.MASS, fuel_units.FUEL_EQUIVALENT) or _ELECTRIC_NAME.search(text):
            return None
        return KIND_FUEL

    def plan_table_split(self, *, local_file_path: str, document_id: str, engagement_id: str, org_id: str | None,
                         mime_type: str | None = None, file_name: str | None = None) -> list[ds.TablePart] | None:
        """How a spreadsheet, CSV file or Word table that holds two kinds of evidence (electricity and gas, say, side by side
        or one under the other) is split into one file per kind, each read on its own; ``None`` to read it as one document.

        A part is made only when everything below holds, so a doubtful file is read as it is today, never guessed at:
        the table's own layout reads it (a laid-out page, running text and a GHG summary never come here); each reading's own
        unit and words say which kind it is (a column that cannot be assigned goes into no part); the fuel kind is mobile or
        stationary by the same rule a single table gets; there are at least two kinds, each a part of its own; each part,
        written out and read as an upload is, is typed as its kind by the rules (never untyped, never by a guess) and its
        type's reader gives exactly the readings it was cut for (period, quantity, facility), no more and no fewer. A
        quantity is in one part only, so nothing is counted twice. Never raises; reads nothing paid."""

        try:
            path = Path(local_file_path)
            if not org_id or ParserService.parser_kind(path, mime_type) not in _TABLE_PARSER_KINDS:
                return None
            parser_output = self._parser_service.parse_document(
                file_path=str(path), document_id=document_id, processing_run_id=self._id_factory("split", document_id),
                mime_type=mime_type, org_id=org_id)
            if parser_output.get("status") not in ("parsed", "partial"):
                return None
            reader = StationaryCombustionExtractor()
            rows = reader._rows(parser_output)
            if not rows or self._reads_as_ghg_summary(rows, parser_output):
                return None

            def classify(piece: dict, name: str | None) -> dict:
                return cast(dict, self._classification_service.classify(
                    {"document_id": document_id, "engagement_id": engagement_id, "file_name": name, "parser_output": piece}))

            whole = classify(parser_output, file_name)
            primary = whole.get("primary_canonical_type_id")
            if whole.get("status") in CLASSIFIER_TARGET_STATUSES and primary not in (ELEC_TYPE_ID, FUELQTY_TYPE_ID, MOBFUEL_TYPE_ID):
                return None  # the rules took it for something else: a summary, an asset list, a water bill
            if any(m.get("canonical_type_id") in SUMMARY_TYPES and float(m.get("confidence") or 0) >= FUEL_CONTENT_CHECK_FLOOR
                   for m in whole.get("candidate_matches") or [] if isinstance(m, dict)):
                return None
            from backend.app.services import table_layout

            fuel_units_seen: list[str] = []

            def kind_of(record: Any) -> str | None:
                kind = self._layout_reading_kind(record)
                if kind == KIND_FUEL:
                    fuel_units_seen.append(record.unit_raw or "")
                return kind

            parent_type = primary if whole.get("status") in CLASSIFIER_TARGET_STATUSES else None
            if parent_type is None:  # as an upload of the whole file is typed: electricity when it holds at least as many readings
                kinds = [self._layout_reading_kind(r) for r in reader._layout_records(rows)]
                parent_type = ELEC_TYPE_ID if kinds.count(KIND_ELECTRICITY) >= kinds.count(KIND_FUEL) else FUELQTY_TYPE_ID
            parent_read = self._reading_of(parser_output, str(parent_type)) or []
            parent_sites = {r[4] for r in parent_read if r[4] and r[5] >= STRONG_PLACE}  # places assigned surely (0.7 or more)
            # Each part is cut two ways: the periods written as a start and an end (every reader reads them the same), or the
            # table as it was (its own layout read, which is how a weak place, a title's or a tab's, is carried at the very
            # confidence the whole file gives it). The first that reads back exactly as the whole file reads is used.
            found = table_layout.split_by_kind(rows, kind_of, normalize=True)
            as_was = table_layout.split_by_kind(rows, kind_of, normalize=False)
            if len(found) < 2:
                return None
            folded = unicodedata.normalize("NFKC", "\n".join(
                str(b.get("text") or "") for b in parser_output.get("text_blocks") or [] if isinstance(b, dict)))
            types: dict[str, str | None] = {KIND_ELECTRICITY: ELEC_TYPE_ID,
                                            KIND_FUEL: self._layout_fuel_type(folded, sorted(set(fuel_units_seen)))}
            parts: list[ds.TablePart] = []
            # A part's file name says no kind ("fuel" in a name reads as a fuel card to the classifier): the kind of each part is
            # in the parent's message, and the part is typed by its content.
            for number, (kind, part) in enumerate(sorted(found.items(), key=lambda kv: str(types.get(kv[0]))), start=1):
                type_id = types.get(kind)
                if type_id is None:
                    continue  # the fuel's use is not told: no part, as a single table of it is not typed either
                name = ds.table_part_file_name(file_name or "", f"part {number}")
                chosen = None
                for candidate in (part, as_was.get(kind)):
                    if candidate is None:
                        continue
                    content = ds.table_part_bytes(candidate.sheets)
                    if self._table_part_reads_as(content, name, type_id, candidate.expected, document_id, classify, parent_sites,
                                                 parent_read if type_id == parent_type else None):
                        chosen = ds.TablePart(type_id, name, content, len(candidate.expected))
                        break
                if chosen is None:
                    return None  # one part that does not read back as cut: the file is read whole, not half split
                parts.append(chosen)
            if len(parts) < 2 or len(parts) > ds.MAX_TABLE_PARTS:
                return None
            return sorted(parts, key=lambda p: p.type_id)
        except Exception as exc:  # a split that cannot be worked out is a normal read, never a failed one
            logger.warning("table_split_plan_failed", extra={"error_type": type(exc).__name__})
            return None

    @staticmethod
    def _reads_as_ghg_summary(rows: list, parser_output: dict) -> bool:
        """A company's GHG summary (tonnes of CO2e, scopes, an inventory) is never read as evidence, split or not."""

        texts = [str(b.get("text") or "") for b in parser_output.get("text_blocks") or [] if isinstance(b, dict)]
        folded = unicodedata.normalize("NFKC", "\n".join(texts))
        headings = unicodedata.normalize("NFKC", "\n".join(
            row.text for row in rows if not any(_digit_cell(c.text) for c in row.cells) and _is_heading(row.text)))
        return bool(_GHG_SUMMARY_WORDS.search(headings) or _GHG_STRONG_WORDS.search(folded))

    def _reading_of(self, output: dict, type_id: str) -> list[tuple] | None:
        """What the reader of ``type_id`` (rules only, nothing paid) reads from a document, one tuple per record: period start
        and end, quantity, unit, facility (lower-case, "" for none), the facility's confidence and the repeated-rows flag.
        ``None`` when the read halts."""

        targets = self._get_target_service().get_targets_for_canonical_type(type_id, include_optional=True)
        # The first reading alone, on the file and on each part: a part is cut from the table layout's records, so rows
        # a second reading adds could only make a part fail to read back as cut (and it would double the time).
        result = self._extraction_service.extract({"parser_output": output, "extraction_targets": targets,
                                                   "evidence_id": "table-split-check", "first_reading_only": True})
        if result.get("halt_reason"):
            return None
        groups: dict[Any, dict[str, Any]] = {}
        for item in result.get("items") or []:
            groups.setdefault(item.get("record_index"), {})[str(item.get("field_name"))] = item

        def value(fields: dict[str, Any], name: str) -> Any:
            item = fields.get(name)
            return item.get("normalized_value") if item else None

        def flagged(fields: dict[str, Any]) -> bool:
            return any("possible_double_count" in (i.get("validation_flags") or []) for i in fields.values())

        def confidence(fields: dict[str, Any]) -> float:
            item = fields.get("facility_name")
            return float(item.get("confidence") or 0) if item and item.get("normalized_value") else 0.0

        return [(str(value(f, "service_period_start") or ""), str(value(f, "service_period_end") or ""),
                 value(f, "activity_quantity"), value(f, "activity_unit"),
                 " ".join(str(value(f, "facility_name") or "").split()).lower(), confidence(f), flagged(f))
                for f in groups.values()]

    def _table_part_reads_as(self, content: bytes, name: str, type_id: str, expected: list, document_id: str,
                             classify: Callable[[dict, str | None], dict], parent_sites: set[str],
                             parent_read: list[tuple] | None) -> bool:
        """Whether a part, written out and read again as an upload is, is typed as ``type_id`` by the rules (the type the
        classifier is confident of, or the one a content check confirms: never a guess, never untyped) and its type's reader
        reads exactly ``expected`` from it."""

        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / name
            path.write_bytes(content)
            output = self._parser_service.parse_document(
                file_path=str(path), document_id=document_id, processing_run_id=self._id_factory("split", document_id),
                mime_type=ds.XLSX_MIME, org_id=None)
        if output.get("status") not in ("parsed", "partial"):
            return False
        result = classify(output, name)
        if result.get("status") in CLASSIFIER_TARGET_STATUSES:
            typed = result.get("primary_canonical_type_id")
        else:  # the confirmations a low-confidence upload gets, in the order it gets them
            typed = (self._fuel_content_confirmed(result, output) or self._electricity_content_confirmed(result, output)
                     or self._refrigerant_content_confirmed(result, output) or self._thermal_content_confirmed(result, output)
                     or self._layout_content_confirmed(result, output))
        return typed == type_id and self._extracts_as_cut(type_id, output, expected, parent_sites, parent_read)

    def _extracts_as_cut(self, type_id: str, output: dict, expected: list, parent_sites: set[str],
                         parent_read: list[tuple] | None) -> bool:
        """Whether the type's own reader (rules only, nothing paid) reads exactly ``expected`` from a part: one record for each,
        with its period, its quantity (in the unit the reader gives) and its repeated-rows flag, no more and no fewer, and a
        facility that is never higher or different than the whole file's own read gives that record.

        ``parent_read`` is the whole file read as its own type (given only for the part of that type): a record it reads must
        come back with the very same facility AND confidence (a weak 0.4 or 0.5 stays weak, none stays none). A record the whole
        file never read (the other kind) gets a facility only when a column named it, or when the whole file assigns that place
        at 0.7 or more (``parent_sites``); else none."""

        got = self._reading_of(output, type_id)
        if got is None or len(got) != len(expected):
            return False
        unused = list(got)
        parent_unused = list(parent_read or [])
        for start, end, quantity, unit, strong, weak, repeated in expected:
            matched = False
            for candidate in unused:
                if (candidate[0] != start or candidate[1] != end or candidate[6] != repeated
                        or not isinstance(candidate[2], (int, float))):
                    continue
                try:
                    wanted = fuel_units.convert(quantity, unit, str(candidate[3]))
                except (ValueError, KeyError, TypeError):
                    return False
                if abs(wanted - candidate[2]) > 1e-6 * max(1.0, abs(wanted)):
                    continue
                theirs = next((p for p in parent_unused if p[0] == start and p[1] == end and isinstance(p[2], (int, float))
                               and abs(fuel_units.convert(quantity, unit, str(p[3])) - p[2]) <= 1e-6 * max(1.0, abs(p[2]))), None)
                if theirs is not None:
                    if candidate[4] != theirs[4] or abs(candidate[5] - theirs[5]) > 1e-9:
                        continue
                    parent_unused.remove(theirs)
                elif candidate[4] not in ({strong} if strong else ({"", weak} if weak and weak in parent_sites else {""})):
                    continue
                unused.remove(candidate)
                matched = True
                break
            if not matched:
                return False
        return not unused

    @staticmethod
    def type_name(type_id: str) -> str:
        """A document type's plain name (never its id) for the sentences a person reads."""

        from backend.app.services.ai_routing import _vocabulary

        return dict(_vocabulary()).get(type_id) or "document"

    @staticmethod
    def _routing_warnings(result: RoutingResult) -> list[str]:
        if result.status in ("unavailable", "off") and result.warning:
            return [result.warning]
        notes = result.notes()
        if result.status == "ignored":
            return [f"ai_routing_ignored: {result.ignored_reason}", *notes]
        return [*([result.warning] if result.warning else []), *notes]

    @staticmethod
    def _expected_targets(extraction_targets: list[dict], items: list[Any]) -> list[dict]:
        """The targets that count in "n of m fields": every one, except a display-only optional field (meter number,
        statement date) the bill did not print."""

        read = {str(i.get("field_name")) for i in items
                if isinstance(i, dict) and i.get("normalized_value") is not None}
        return [t for t in extraction_targets
                if str(t.get("field_id")) not in DISPLAY_ONLY_FIELDS or str(t.get("field_id")) in read]

    @staticmethod
    def _candidate_has_value(candidate: Any) -> bool:
        if not isinstance(candidate, dict):
            return False
        value = candidate.get("normalized_value")
        if value is None:
            value = candidate.get("raw_value")
        if value is None:
            return False
        if isinstance(value, str):
            return bool(value.strip())
        return True

    @staticmethod
    def _candidate_is_low_confidence(candidate: Any) -> bool:
        if not isinstance(candidate, dict):
            return False
        confidence = candidate.get("confidence")
        try:
            value = float(confidence)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return True
        return value < LOW_CONFIDENCE_THRESHOLD
