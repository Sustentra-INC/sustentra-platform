"""The sentence a client sees for a halt, from one map.

The pipeline words a halt for the people who debug it: the closest classifier match and its
score, an internal type id, what the parser said. That raw text stays in the pipeline run record
(and the processing run's stored error) and never goes to a client. The API answers with the
halt's code and this plain sentence instead.

The wording matches the frontend's ``HALT_REASONS`` (``features/s1/constants/copy.ts``), so the
screen and the API agree.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from backend.app.services.document_shape import (
    INDEX_MESSAGE,
    NOT_EVIDENCE_MESSAGE,
    WATER_BILL_MESSAGE,
)
from backend.app.services.pdf_scan_pages import SCAN_LIMIT_SENTENCE, SCAN_UNCHECKED_SENTENCE

# A halt code to the sentence for it. ``document_too_long`` is not here: its own sentence is
# already plain and carries the page counts (see ``plain_halt``).
PLAIN_HALT: dict[str, str] = {
    "unreadable_document": "File could not be read.",
    "ocr_required": "Photo or scan: its text is read once OCR is switched on. Ask for a text PDF meanwhile.",
    "password_protected": "Password-protected: ask the client for a copy without a password.",
    "scan_limit_reached": SCAN_LIMIT_SENTENCE,
    "scan_limit_unchecked": SCAN_UNCHECKED_SENTENCE,
    "unsupported_document": "We couldn't tell what kind of document this is. Choose its type in Supporting documents.",
    # Not a pipeline halt code: ``document_halt`` says it for a typed document whose type has no field list.
    "no_extraction_targets": "No values could be read from this document type yet.",
}
NO_TARGETS = "no_extraction_targets"
# The pipeline's own messages for a document it recognised as not evidence (a note, an index or cover sheet,
# a water bill): the code stays ``unsupported_document`` and so does its sentence (the screen words it by code);
# ``document_halt`` adds ``not_evidence: true`` so the Evidence page can set the document aside.
NOT_EVIDENCE_MESSAGES = frozenset({NOT_EVIDENCE_MESSAGE, INDEX_MESSAGE, WATER_BILL_MESSAGE})  # a contract may be a PPA or tariff: it waits for a type

# Halts whose server sentence is already plain (no ids, scores or parser output).
_OWN_SENTENCE = frozenset({"document_too_long", "split_into_documents"})


def is_halt_code(code: str | None) -> bool:
    return bool(code) and (code in PLAIN_HALT or code in _OWN_SENTENCE)


def plain_halt(code: str | None, message: str | None = None) -> str | None:
    """The sentence for a halt code, or ``None`` when the code is not a halt code (then the
    caller's own plain sentence applies). A halt code never falls back to the raw ``message``,
    except for the codes whose sentence is already plain."""

    if code in PLAIN_HALT:
        return PLAIN_HALT[str(code)]
    if code in _OWN_SENTENCE and message and message.strip():
        return message.strip()
    return None


# --- a pipeline run, as a client may see it ---------------------------------------------------
#
# The stored run keeps the pipeline's own sentences (the closest classifier match with its id and
# score, what a parser said, an exception's text). They are for the people who debug it. Every API
# answer that carries a run goes through ``plain_pipeline_run``: the halt says its code and the plain
# sentence, and each warning and error keeps its code and loses internal ids, scores and parser output.

GENERIC_HALT = "Reading stopped. Try uploading the file again."
PIPELINE_FAILED = "pipeline_failed: Processing failed. Try again."
GENERIC_NOTE = "note: This step has a note for the support team."

# Internal wording that must not reach a client: a type id, a classifier score, a parser's own words.
_INTERNAL = re.compile(
    r"CT-[A-Z0-9]+-[A-Z0-9]+|canonical_type_id|\b[Cc]lassifier\b|Parser said|Textract|\bconfidence \d|\b0\.\d{2}\b"
    r"|Traceback|Exception|Error\b"
)
_COST = re.compile(r",? cost \$[0-9.]+")

# (pattern, replacement) in order; the first match wins. Codes are kept as the sentence's prefix.
_WARNING_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^ai_type_disagrees:"),
     "ai_type_disagrees: Sustentra's AI read the document as a different type than the rules chose. "
     "The type was not changed."),
    (re.compile(r"^ai_routing_ignored:"), "ai_routing_ignored: Sustentra AI's type suggestion was not used."),
    (re.compile(r"^The classifier chose "),
     "type_corrected: The document's content pointed to a different type than the first guess, "
     "so the type was corrected."),
    (re.compile(r"^Classifier confidence "),
     "type_accepted: The type was not certain; it was accepted because of what the document says."),
    (re.compile(r"^(?:Claude|Sustentra's AI) suggested "),
     "ai_type_suggested: Sustentra's AI suggested a type from the document; the rules could not place this "
     "document. Confirm the type."),
    (re.compile(r"^No confident canonical_type_id"),
     "no_type: No document type was found with enough confidence, so no values were read."),
    (re.compile(r"^No extraction targets"), "no_targets: No values are read for this document type yet."),
    (re.compile(r"^Pipeline orchestration failed"), PIPELINE_FAILED),
)
# Codes whose text is already counts and ranges only; kept as written.
_KEPT_CODES = ("pages_unread:", "scan_cap_reached:", "scan_limit_unchecked:", "ai_unavailable:", "ai_cap_reached:", "ai_double_check_skipped:", "ai_pages_skipped:", "ai_time_budget:", "ai_read_in_part:", "ai_several_types:")

logger = logging.getLogger("sustentra.halt_text")


def plain_halt_reason(halt: dict[str, Any] | None) -> dict[str, str] | None:
    """A run's halt as {code, message}: the plain sentence for its code, never the raw one."""

    if not halt:
        return None
    code = str(halt.get("code") or "")
    return {"code": code, "message": plain_halt(code, str(halt.get("message") or "")) or GENERIC_HALT}


_VENDOR_NAME = re.compile(r"\bClaude(?:'s)?")


def _ai_name(text: str) -> str:
    """Notes saved before the rename still say "Claude": show the product's name for the AI at display time."""

    return _VENDOR_NAME.sub(lambda m: "Sustentra AI's" if m.group(0).endswith("'s") else "Sustentra's AI", text)


def plain_note(text: str, halt: dict[str, Any] | None = None) -> str:
    """One warning or error of a run, with its code and without internal ids, scores or parser output."""

    return _ai_name(_plain_note(str(text), halt))


def _plain_note(text: str, halt: dict[str, Any] | None) -> str:
    if halt and text == str(halt.get("message") or ""):
        plain = plain_halt_reason(halt)
        return f"{plain['code']}: {plain['message']}" if plain else GENERIC_HALT
    if text.startswith(_KEPT_CODES):
        return text
    for pattern, replacement in _WARNING_RULES:
        if pattern.search(text):
            return replacement
    if text.startswith("ai_extraction:"):
        return _COST.sub("", text)  # the counts stay; what Claude cost does not
    if _INTERNAL.search(text):
        logger.warning("run note not mapped to a plain sentence (%s)", text.split(":", 1)[0][:40])
        return GENERIC_NOTE
    return text


def plain_pipeline_run(run: dict[str, Any] | None) -> dict[str, Any] | None:
    """A copy of a pipeline run record that is safe to send to a client."""

    if run is None:
        return None
    halt = run.get("halt_reason") or None
    cleaned = dict(run)
    if "halt_reason" in run:
        cleaned["halt_reason"] = plain_halt_reason(halt)
    for key in ("warnings", "errors"):
        if key in run:
            cleaned[key] = [plain_note(item, halt) for item in run.get(key) or []]
    return cleaned


def plain_pipeline_result(result: dict[str, Any]) -> dict[str, Any]:
    """A pipeline result (``{pipeline_run, ...}``) with its run made safe to send."""

    if not isinstance(result, dict) or "pipeline_run" not in result:
        return result
    cleaned = {**result, "pipeline_run": plain_pipeline_run(result["pipeline_run"])}
    extraction = result.get("extraction_result")
    if isinstance(extraction, dict) and extraction.get("halt_reason"):
        cleaned["extraction_result"] = {**extraction, "halt_reason": plain_halt_reason(extraction["halt_reason"])}
    return cleaned


# --- a document's read state: did the read stop with nothing to review? ------------------------
#
# A pipeline run that halts (a scan with OCR off, an unrecognised type, a password) or reads a type that has
# no field list ends ``partial`` with no values, and its processing run still ends ``completed``: the reader
# finished its pass. ``document_halt`` says so for the documents list, the processing runs and the Evidence
# tree, in the words ``document_batches`` already uses (``halt_code`` and the plain sentence ``halt_reason``).

NOT_HALTED: dict[str, Any] = {"halted": False, "halt_code": None, "halt_reason": None, "not_evidence": False}


def document_halt(pipeline_run: dict[str, Any] | None, processing_status: str | None = None) -> dict[str, Any]:
    """``{halted, halt_code, halt_reason}`` for a document from its latest pipeline run (None: not halted).
    ``halt_reason`` is the plain sentence for the code, never the pipeline's own text. A document being read
    right now (``queued``, ``in_progress``) is not halted: its last run is the one before. A stored run that
    does not look as expected leaves the document unmarked; it never raises."""

    if not isinstance(pipeline_run, dict) or processing_status in ("queued", "in_progress"):
        return dict(NOT_HALTED)
    halt = pipeline_run.get("halt_reason")
    if halt and isinstance(halt, dict):
        plain = plain_halt_reason(halt)
        if plain and plain["code"]:
            if plain["code"] == "unsupported_document" and str(halt.get("message") or "") in NOT_EVIDENCE_MESSAGES:
                return {"halted": True, "halt_code": plain["code"], "halt_reason": plain["message"],
                        "not_evidence": True}
            return {"halted": True, "halt_code": plain["code"], "halt_reason": plain["message"], "not_evidence": False}
    warnings = pipeline_run.get("warnings")
    if (pipeline_run.get("status") == "partial" and pipeline_run.get("canonical_type_id")
            and isinstance(warnings, list) and any(str(w).startswith("No extraction targets") for w in warnings)):
        return {"halted": True, "halt_code": NO_TARGETS, "halt_reason": PLAIN_HALT[NO_TARGETS], "not_evidence": False}
    return dict(NOT_HALTED)


# One word for where a read ended, whatever the file kind. ``processing_status`` is not it: a scanned PDF that needs OCR
# ends ``completed`` while a photo with the same halt ends ``failed`` (the pipeline stops them at different stages, and
# the dashboard counts by status), so the status alone cannot be used to tell "needs attention" from "broke".
READ_OUTCOMES = {"completed": "read", "failed": "failed", "queued": "queued", "waiting_on_chunks": "reading",
                 "in_progress": "reading", "not_started": "not_started"}


def read_outcome(status: str | None, halted: bool, error_code: str | None = None,
                 ai_read: dict[str, Any] | None = None) -> str | None:
    """``halted`` when the read stopped with nothing to review (a scan or photo needing OCR, an unrecognised type, a
    password...), for every file kind alike (an unreadable or password-protected file included); else ``read``
    (completed), ``failed`` (a real failure: the reader broke, the file is gone), ``reading`` (``in_progress``,
    ``waiting_on_chunks``), ``queued`` or ``not_started``. A failed status whose latest run's ``error_code`` is not a
    halt code (``file_missing`` after an older halted read) is ``failed``, not halted. ``None`` for a status this map
    does not know. A ``queued`` status that is not halted is ``reading`` when ``ai_read`` (the run's saved AI read
    progress, ``ai_read_progress.summary``) says ``reading``: a long document's run is queued again between reader
    passes, partway through being read. A fresh queued run (no progress, or progress that is complete or stopped) stays
    ``queued``."""

    if halted and status == "failed" and error_code and not is_halt_code(error_code):
        return "failed"
    if halted:
        return "halted"
    if status == "queued" and isinstance(ai_read, dict) and ai_read.get("state") == "reading":
        return "reading"
    return READ_OUTCOMES.get(str(status)) if status is not None else None


def with_read_outcome(halt: dict[str, Any], status: str | None, error_code: str | None = None,
                      ai_read: dict[str, Any] | None = None) -> dict[str, Any]:
    """``halt`` (from ``document_halt`` or ``NOT_HALTED``) plus ``read_outcome`` for the document's or run's status
    (``ai_read``: its saved AI read progress, when it has any)."""

    return {**halt, "read_outcome": read_outcome(status, bool(halt.get("halted")), error_code, ai_read)}


def earlier_values(halt: dict[str, Any]) -> dict[str, Any]:
    """``halt`` for a document whose halted read is newer than the values it still shows: the values are from an
    earlier read, and the sentence says so."""

    sentence = str(halt["halt_reason"]).rstrip(".")
    return {**halt, "values_from_earlier_read": True,
            "halt_reason": f"The latest read stopped: {sentence}. The values shown are from an earlier read."}
