"""Reading a document for a processing run: one executor for every way a run is read.

* ``S1_PROCESSING=inline`` (the default): POST /documents/{id}/processing-runs and the older
  POST /documents/{id}/pipeline/process read the document inside the request (``run_inline``),
  as before, and the read is recorded as a run.
* ``S1_PROCESSING=queued``: the request only queues the run; the reader process claims it
  and calls ``execute`` and then ``finish``.

``execute`` reads with the existing stores, so it needs the run's organization as the bound
S1 scope (the request's, or ``scoped(S1Scope.tenant(run.org_id))`` in the reader). RLS and
the evidence-owner claims then apply exactly as for a request.

The document's processing_status follows the run: in_progress while it is read, then
completed or failed (queued while a queued run waits).

How an attempt ends (``Outcome``):

| What happened                           | Run                                   | Read again |
|-----------------------------------------|---------------------------------------|------------|
| the pipeline recorded a run             | completed, with its pipeline_run_id   | -          |
| the pipeline run failed                 | failed: the halt's code and message,  | no         |
|                                         | with its pipeline_run_id              |            |
| the pipeline refused the input          | failed: invalid_request               | no         |
| the document or its file is gone        | failed: document_missing/file_missing | no         |
| anything else raised (store, database)  | queued again after 30s, then 120s     | yes        |
| a large PDF was split into page chunks  | waiting_on_chunks, until they end     | -          |
| Sustentra's AI read what the time of    | queued again after 5s, no attempt     | yes        |
| this pass allowed of a long document    | used; its AI progress is kept         |            |

A large PDF (queued mode only, see ``document_chunk_service``) is not read in one attempt: its
run is parked while the chunks are read as jobs of their own, and the run is claimed again once
they are done, to assemble and carry on. That second attempt is the one recorded above.

A run that keeps failing that way fails with ``worker_error`` after its last attempt; inline,
there is no second attempt.
"""

from __future__ import annotations

import logging
import os
import socket
from dataclasses import dataclass, field
from typing import Any, Literal

from backend.app.core.config import get_settings
from backend.app.repositories.document_repository import AttachmentAlreadyAdded
from backend.app.repositories.processing_run_repository import ProcessingRun
from backend.app.services import ai_read_progress, auto_read, document_audit
from backend.app.services import document_split as split
from backend.app.services import email_attachments
from backend.app.services.document_parts import READING

logger = logging.getLogger("sustentra.processing")

# Inline the request itself is the reader and renews nothing: the lease only matters when the
# API stops mid-read, after which the next request for the document takes the run over.
INLINE_LEASE_SECONDS = 900
RETRY_DELAYS_SECONDS = (30, 120)
# Between the passes that read a long document (RD-1): a pass that ran out of time is followed at once; one that
# found the next part held by another reader waits longer, so a claim that has not run out is not asked again in a loop.
CONTINUE_DELAY_SECONDS = 5
CONTINUE_BUSY_DELAY_SECONDS = 30

PIPELINE_FAILED_MESSAGE = "Reading failed on our side. Try again; if it happens again, tell us."
WORKER_ERROR_MESSAGE = "Reading stopped because of a problem on our side. Try again; if it happens again, tell us."
FILE_MISSING_MESSAGE = "The stored file is missing. Upload it again."
DOCUMENT_MISSING_MESSAGE = "This document no longer exists. Upload it again."
STILL_READING_MESSAGE = "This document is still being read. Choose its type again once reading finishes."


def find_stored_file(storage: Any, document: dict[str, Any], org_id: str) -> Any:
    """The document's stored file, or why there is none: ``file_not_owned``, ``file_not_resolved`` or ``file_missing``."""

    storage_uri = str(document.get("storage_uri") or "")
    if not storage.is_owned_by(storage_uri, org_id):
        return "file_not_owned"
    try:
        path = storage.resolve_storage_uri(storage_uri)
    except ValueError:
        return "file_not_resolved"
    return path if path.is_file() else "file_missing"


def stored_file(storage: Any, document: dict[str, Any], org_id: str) -> Any:
    """The document's stored file when it exists and the organization owns it, else ``None``."""

    path = find_stored_file(storage, document, org_id)
    return None if isinstance(path, str) else path


def inline_worker_id() -> str:
    return f"inline:{socket.gethostname()}:{os.getpid()}"


@dataclass(frozen=True)
class RunParams:
    """What a run reads the document as (stored in the run's ``params``)."""

    canonical_type_id_override: str | None = None
    include_optional: bool = True
    include_deprecated: bool = False
    persist_run: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "canonical_type_id_override": self.canonical_type_id_override,
            "include_optional": self.include_optional,
            "include_deprecated": self.include_deprecated,
            "persist_run": self.persist_run,
        }

    @classmethod
    def of(cls, run: ProcessingRun) -> RunParams:
        params = run.params
        return cls(
            canonical_type_id_override=params.get("canonical_type_id_override"),
            include_optional=bool(params.get("include_optional", True)),
            include_deprecated=bool(params.get("include_deprecated", False)),
            persist_run=bool(params.get("persist_run", True)),
        )


@dataclass(frozen=True)
class Outcome:
    """How one attempt at a run ended."""

    status: Literal["completed", "failed", "retry", "waiting", "continue"]
    pipeline_run_id: str | None = None
    error_code: str | None = None
    error: str | None = None  # the message the user sees
    # The pipeline's whole result when this attempt read the document (the older endpoint
    # returns it), or ``{"pipeline_run": ...}`` when an earlier attempt already had.
    result: dict[str, Any] = field(default_factory=dict)
    detail: str | None = None  # what was raised, for logs and the older endpoint

    @property
    def pipeline_run(self) -> dict[str, Any]:
        return dict(self.result.get("pipeline_run") or {})


class RunConflict(Exception):
    """The document already has an active run that reads it differently."""

    def __init__(self, run: ProcessingRun) -> None:
        super().__init__(STILL_READING_MESSAGE)
        self.run = run


class DocumentProcessingService:
    def __init__(
        self,
        runs: Any,
        upload_service: Any,
        pipeline_service: Any,
        storage_service: Any,
        *,
        worker_id: str | None = None,
        chunking: Any | None = None,
    ) -> None:
        self._chunking = chunking  # a DocumentChunkService, in the reader only
        self._runs = runs
        self._uploads = upload_service
        self._pipeline = pipeline_service
        self._storage = storage_service
        self._worker_id = worker_id or inline_worker_id()

    @property
    def worker_id(self) -> str:
        return self._worker_id

    # --- asking for a read ------------------------------------------------------------------

    def request(
        self, *, document: dict[str, Any], org_id: str, requested_by: str, params: RunParams
    ) -> tuple[ProcessingRun, bool]:
        """A queued run for the document, or the active run it already has (``created`` False).

        Raises ``RunConflict`` when the active run reads the document with other params (another
        type), since a second read cannot start before it finishes.
        """

        run, created = self._runs.enqueue(
            org_id=org_id,
            engagement_id=str(document["engagement_id"]),
            document_id=str(document["document_id"]),
            evidence_id=document.get("evidence_id"),
            params=params.as_dict(),
            requested_by=requested_by,
        )
        if not created and RunParams.of(run) != params:
            raise RunConflict(run)
        return run, created

    def mark_queued(self, run: ProcessingRun) -> None:
        """Queued mode: the document waits for the reader."""

        self._set_status(run.document_id, "queued")

    def run_inline(self, run: ProcessingRun) -> tuple[ProcessingRun, Outcome | None]:
        """Read a queued run now, in this request. ``None`` when something else already took it."""

        started = self._runs.start(run, self._worker_id, INLINE_LEASE_SECONDS)
        if started is None:
            return self._runs.get(run.run_id) or run, None
        outcome = self.execute(started, resume=False)  # nothing reads on after a request: no saved progress
        finished = self.finish(started, outcome, retry=False)
        if outcome.status == "completed":
            self._read_attachments_inline(started)
        return finished, outcome

    # --- reading ------------------------------------------------------------------------------

    def execute(self, run: ProcessingRun, resume: bool = True) -> Outcome:
        """Read the run's document (one attempt). Never raises: every ending is an ``Outcome``. ``resume``: the
        background reader's pass (AI read progress is kept and a later pass goes on); ``run_inline`` passes ``False``."""

        document = self._uploads.get_document(run.document_id)
        if document is None:
            return Outcome("failed", error_code="document_missing", error=DOCUMENT_MISSING_MESSAGE)
        path = self._stored_file(document, run.org_id)
        if path is None:
            return Outcome("failed", error_code="file_missing", error=FILE_MISSING_MESSAGE)
        if not self._set_status(run.document_id, "in_progress"):
            return Outcome("failed", error_code="document_missing", error=DOCUMENT_MISSING_MESSAGE)

        if run.attempts > 1:  # an earlier attempt may have recorded its result before it stopped
            earlier = self._earlier_result(run, document)
            if earlier is not None:
                return earlier

        params = RunParams.of(run)
        try:
            chunked: dict[str, Any] = {}
            halt = (self._attachments_halt(run, document, path) or self._table_split_halt(run, document, path, params)
                    or self._split_halt(run, document, path, params))
            if halt is not None:  # one file, several documents: the parts are read on their own, this one counts nothing
                chunked = {"halt_override": halt}
            elif self._chunking is not None:
                step = self._chunking.step(run, self._worker_id, document, path)
                if step.kind == "waiting":
                    return Outcome("waiting")
                if step.kind == "too_long":
                    chunked = {"halt_override": step.halt}
                elif step.kind == "assembled":
                    chunked = {"prebuilt_parser_output": step.parser_output, "unread_pages": step.unread_pages}
            result = self._pipeline.process_local_document(
                local_file_path=str(path),
                engagement_id=str(document["engagement_id"]),
                evidence_id=document.get("evidence_id"),
                document_id=str(document["document_id"]),
                processing_run_id=run.run_id,
                file_name=document.get("file_name"),
                mime_type=document.get("mime_type"),
                canonical_type_id_override=params.canonical_type_id_override,
                include_optional=params.include_optional,
                include_deprecated=params.include_deprecated,
                persist_run=params.persist_run,
                org_id=run.org_id,
                resume=resume,
                **chunked,
            )
        except ValueError as exc:
            return Outcome("failed", error_code="invalid_request", error=str(exc), detail=str(exc))
        except Exception as exc:
            # The type only: a traceback or message can carry SQL parameters (emails) and file names.
            logger.error("Reading a document failed", extra={
                "document_id": run.document_id, "run_id": run.run_id, "error_type": type(exc).__name__})
            return Outcome("retry", error_code="worker_error", error=WORKER_ERROR_MESSAGE, detail=str(exc))
        return _from_pipeline_result(result)

    # --- one file, several documents (DB-10) --------------------------------------------------

    @staticmethod
    def _split_enabled() -> bool:
        return bool(get_settings().s1_split_mixed_pdfs)

    def _chunked(self, path: Any, document: dict[str, Any]) -> bool:
        """Whether the reader reads this PDF in page chunks (a long file): those are not split."""

        chunking = self._chunking
        if chunking is None or not getattr(chunking.settings, "enabled", False):
            return False
        from backend.app.services.document_chunk_service import pdf_page_count

        count = pdf_page_count(path)
        return count is not None and count > chunking.settings.threshold_pages

    def _split_halt(self, run: ProcessingRun, document: dict[str, Any], path: Any,
                    params: RunParams) -> dict[str, str] | None:
        """The halt for a file that holds several document types, after making the children it needs; ``None`` to
        read the file as one document. A file that already has children is never read as one document again (the
        children count, never the parent and the children both), whatever the switch says now."""

        if document.get("parent_document_id"):
            return None  # a part is never split again
        enabled = self._split_enabled()
        if not enabled and not document.get("split_parts"):
            return None  # switch off, and never split: no lookup at all
        lister = getattr(self._uploads, "list_children", None)  # a seam without parts has none
        existing = [c for c in (lister(str(document["document_id"])) if lister is not None else [])
                    if isinstance(c.get("parent_pages"), dict)]
        planner = getattr(self._pipeline, "plan_split", None)
        plan = None
        if planner is not None and enabled and not params.canonical_type_id_override \
                and not self._chunked(path, document):
            plan = planner(local_file_path=str(path), document_id=str(document["document_id"]),
                           engagement_id=str(document["engagement_id"]), org_id=run.org_id,
                           mime_type=document.get("mime_type"), file_name=document.get("file_name"))
        if plan is None and not existing:
            return None
        have = {(int(c["parent_pages"]["from"]), int(c["parent_pages"]["to"])) for c in existing}
        if plan is not None and have <= {(s.first, s.last) for s in plan.children}:
            self._make_children(run, document, path, plan, existing)
            self._mark_split(document, len(plan.children))
            if plan.left_out:  # C-1: pages past the part limit are not read at all: each part says it is partly read
                self._mark_parts_partly_read(document, ", ".join(split.pages_text(s.first, s.last) for s in plan.left_out))
            return {"code": split.HALT_SPLIT, "message": split.message(plan, self._pipeline.type_name)}
        # children exist from an earlier read and this one would cut the file differently (or is not asked to split):
        # make nothing new, keep the parent out of the totals
        self._ensure_reads(run, existing)
        return {"code": split.HALT_SPLIT, "message": split.children_message(existing)}

    def _table_split_halt(self, run: ProcessingRun, document: dict[str, Any], path: Any,
                          params: RunParams) -> dict[str, str] | None:
        """A spreadsheet, CSV file or Word table that holds two kinds of evidence (electricity and gas, say): each kind
        becomes a document of its own, once, and is typed and read on its own (``plan_table_split`` says what is cut and
        has checked that each part reads back as cut). The file itself counts nothing: the parts count, never the file and
        its parts both. The part carries its type's key and the store refuses a second part with that key, so a re-read, or
        two reads at once, make none twice; a file whose parts exist is never read whole again. ``None`` for any other file,
        a part of a table, a part cut from a PDF (never split again), or a file the user gave a type: it is read as before."""

        if document.get("parent_document_id") and (split.is_table_part(document) or not document.get("parent_attachment_key")):
            return None  # only an e-mail's attachment may itself be split
        planner = getattr(self._pipeline, "plan_table_split", None)
        parts = None
        if planner is not None and not params.canonical_type_id_override:
            parts = planner(local_file_path=str(path), document_id=str(document["document_id"]),
                            engagement_id=str(document["engagement_id"]), org_id=run.org_id,
                            mime_type=document.get("mime_type"), file_name=document.get("file_name"))
        if not parts and not (document.get("split_parts") and split.is_table_file(document.get("file_name"))):
            return None  # not a table that holds two kinds, and never split: no look-up at all
        lister = getattr(self._uploads, "list_children", None)
        existing = [c for c in (lister(str(document["document_id"])) if lister is not None else []) if split.is_table_part(c)]
        if not parts and not existing:
            return None
        if parts:
            wanted = {p.key for p in parts}
            for stale in [c for c in existing if c.get("parent_attachment_key") not in wanted]:
                self._retire_part(document, stale)  # a part of a kind the file no longer holds: never counted beside the new ones
            existing = [c for c in existing if c.get("parent_attachment_key") in wanted]
            try:
                made = self._make_table_parts(run, document, parts, existing)
            except Exception as exc:  # a part could not be made: no kind counts alone, the file is read whole
                logger.error("table_split_rolled_back", extra={"document_id": document["document_id"],
                                                                "error_type": type(exc).__name__})
                lister = getattr(self._uploads, "list_children", None)
                for child in [c for c in (lister(str(document["document_id"])) if lister is not None else [])
                              if split.is_table_part(c)]:
                    self._retire_part(document, child)
                return None
            for child in made:
                self._ask_read(child, run)
            self._ensure_reads(run, existing)
            self._mark_split(document, len(parts))
            return {"code": split.HALT_SPLIT, "message": split.table_message(parts, self._pipeline.type_name)}
        self._ensure_reads(run, existing)  # parts from an earlier read that this one would not cut: keep them, count the file nowhere
        return {"code": split.HALT_SPLIT, "message": split.table_children_message(existing)}

    def _make_table_parts(self, run: ProcessingRun, document: dict[str, Any], parts: list[split.TablePart],
                          existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Make a document of its own for each kind not made yet (found by its key); returns the ones made now. A failure
        raises, and the caller retires every part, so one kind is never counted while the other is lost."""

        parent_id = str(document["document_id"])
        made = {c.get("parent_attachment_key") for c in existing}
        created: list[dict[str, Any]] = []
        for part in parts:
            if part.key in made:
                continue
            try:
                child = self._uploads.upload_document(
                    engagement_id=str(document["engagement_id"]), file_name=part.file_name, content=part.content,
                    mime_type=split.XLSX_MIME, document_role=str(document.get("document_role") or "source_evidence"),
                    uploaded_by=str(document.get("uploaded_by") or run.requested_by), org_id=run.org_id,
                    batch_id=document.get("batch_id"), uploaded_by_client=bool(document.get("uploaded_by_client")),
                    parent_document_id=parent_id, parent_attachment_key=part.key)
            except AttachmentAlreadyAdded:  # a read running at the same time made it first
                continue
            document_audit.record_automatic(document_audit.DOCUMENT_UPLOADED, run.org_id, child, via="table_split",
                                            parent_document_id=parent_id)
            created.append(child)
        return created

    def _retire_part(self, document: dict[str, Any], part: dict[str, Any]) -> None:
        """Set a part aside (stored and visible, counted in nothing, its key freed): a part of a kind the file no longer holds,
        or every part when one could not be made. Documents are never deleted."""

        retire = getattr(self._uploads, "retire_part", None)
        if retire is not None:
            retire(str(part["document_id"]), str(document["document_id"]))

    def _attachments_halt(self, run: ProcessingRun, document: dict[str, Any], path: Any) -> dict[str, str] | None:
        """B7: an email whose attachments are readable documents. Each becomes a document of its own, once: the child
        carries the attachment's key (its place in the email and the hash of its bytes) and the store refuses a second
        child with the same key, so a re-read, or two reads at once, make none twice. The email counts nothing.
        Queued mode asks for each child's read here (the reader takes them as runs of their own); inline mode reads
        them after this run has ended (``run_inline``), so the email's lease never covers the children's reads.
        ``None`` for any other file, an attachment, or an email with nothing to read: it is read as before."""

        if document.get("parent_document_id") or not email_attachments.is_email(
                document.get("file_name"), document.get("mime_type")):
            return None
        found = email_attachments.find(path)
        if not found.attachments:
            return None
        parent_id = str(document["document_id"])
        lister = getattr(self._uploads, "list_children", None)
        existing = list(lister(parent_id)) if lister is not None else []
        made = {c.get("parent_attachment_key") for c in existing}
        for attachment in found.attachments:
            if attachment.key in made:
                continue
            try:
                child = self._uploads.upload_document(
                    engagement_id=str(document["engagement_id"]), file_name=attachment.file_name,
                    content=attachment.content, mime_type=attachment.mime_type,
                    document_role=str(document.get("document_role") or "source_evidence"),
                    uploaded_by=str(document.get("uploaded_by") or run.requested_by),
                    org_id=run.org_id, batch_id=document.get("batch_id"),
                    uploaded_by_client=bool(document.get("uploaded_by_client")), parent_document_id=parent_id,
                    parent_attachment_key=attachment.key)
            except AttachmentAlreadyAdded:  # a read running at the same time made it first
                continue
            made.add(attachment.key)
            document_audit.record_automatic(document_audit.DOCUMENT_UPLOADED, run.org_id, child, via="email_attachment",
                                            parent_document_id=parent_id)
            if get_settings().s1_processing == "queued":
                self._ask_read(child, run)
        if get_settings().s1_processing == "queued":
            self._ensure_reads(run, list(lister(parent_id)) if lister is not None else [])
        self._mark_split(document, len(found.attachments))
        return {"code": split.HALT_SPLIT, "message": email_attachments.message(found)}

    def _read_attachments_inline(self, run: ProcessingRun) -> None:
        """Inline mode, after the email's own run has ended: read each attachment that has no read yet, one run each.
        A failure of one never stops the others (it has its own run and status)."""

        document = self._uploads.get_document(run.document_id) or {}
        lister = getattr(self._uploads, "list_children", None)
        if (lister is None or document.get("parent_document_id") or not document.get("split_parts")
                or not email_attachments.is_email(document.get("file_name"), document.get("mime_type"))):
            return
        for child in lister(run.document_id):
            if child.get("parent_attachment_key"):
                try:
                    self._ensure_reads(run, [child])
                except Exception as exc:  # the email's run is over; the child is asked for again by a re-read
                    logger.error("attachment_read_not_made", extra={"error_type": type(exc).__name__})

    def _mark_split(self, document: dict[str, Any], parts: int) -> None:
        """Say on the file's own record that it was split (``split_parts``), so a read with the switch off knows to look
        for its parts and keeps the file out of the totals."""

        marker = getattr(self._uploads, "mark_split", None)
        if marker is not None:
            marker(str(document["document_id"]), parts)

    def _mark_parts_partly_read(self, document: dict[str, Any], pages: str) -> None:
        """Say on each part of the file which pages of the file were not added as documents (``split_pages_not_added``)."""

        lister = getattr(self._uploads, "list_children", None)
        marker = getattr(self._uploads, "mark_pages_not_added", None)
        if lister is None or marker is None:
            return
        for child in lister(str(document["document_id"])):
            marker(str(child["document_id"]), pages)

    def _ensure_reads(self, run: ProcessingRun, children: list[dict[str, Any]]) -> None:
        """A part that was made but whose read was never asked for (the request failed) is asked for now. A part that
        has a run (any state) is left alone."""

        if not children:
            return
        with_run = {r.document_id for r in self._runs.latest_per_document(run.engagement_id)}
        for child in children:
            if str(child["document_id"]) not in with_run:
                self._ask_read(child, run)

    def _make_children(self, run: ProcessingRun, document: dict[str, Any], path: Any, plan: split.SplitPlan,
                       existing: list[dict[str, Any]]) -> None:
        """Make a document of its own for each part not made yet (found by its pages), and ask for its read. A part made
        earlier whose read was never asked for is asked for too. A failure raises: the read is tried again."""

        parent_id = str(document["document_id"])
        have = {(int(c["parent_pages"]["from"]), int(c["parent_pages"]["to"])) for c in existing}
        self._ensure_reads(run, existing)
        for segment in plan.children:
            if (segment.first, segment.last) in have:
                continue
            child = self._uploads.upload_document(
                engagement_id=str(document["engagement_id"]),
                file_name=split.child_file_name(str(document.get("file_name") or ""), segment.first, segment.last),
                content=split.pdf_part_bytes(path, segment.first, segment.last), mime_type="application/pdf",
                document_role=str(document.get("document_role") or "source_evidence"),
                uploaded_by=str(document.get("uploaded_by") or run.requested_by),
                org_id=run.org_id, batch_id=document.get("batch_id"),
                uploaded_by_client=bool(document.get("uploaded_by_client")),
                parent_document_id=parent_id, parent_pages=segment.pages,
                pages_not_added=", ".join(split.pages_text(s.first, s.last) for s in plan.left_out) or None)
            document_audit.record_automatic(document_audit.DOCUMENT_UPLOADED, run.org_id, child, via="split",
                                            parent_document_id=parent_id, parent_pages=segment.pages)
            self._ask_read(child, run)

    def _ask_read(self, child: dict[str, Any], parent_run: ProcessingRun) -> None:
        """A queued read for the part, as an upload asks for one: queued, for the reader; inline, read now."""

        child_run, created = self.request(document=child, org_id=parent_run.org_id,
                                          requested_by=parent_run.requested_by, params=RunParams())
        if not created:
            return
        if get_settings().s1_processing == "queued":
            self.mark_queued(child_run)
        else:
            self.run_inline(child_run)

    def _stored_file(self, document: dict[str, Any], org_id: str) -> Any:
        return stored_file(self._storage, document, org_id)

    def _earlier_result(self, run: ProcessingRun, document: dict[str, Any]) -> Outcome | None:
        evidence_id = document.get("evidence_id")
        if not evidence_id:
            return None
        recorded = [r for r in self._pipeline.list_runs_by_evidence(evidence_id)
                    if r.get("processing_run_id") == run.run_id]
        if not recorded or reading_on(recorded[-1]):  # a pass that left the AI reading is not an ending
            return None
        return _from_pipeline_result({"pipeline_run": recorded[-1]})

    # --- recording how it ended -------------------------------------------------------------

    def finish(self, run: ProcessingRun, outcome: Outcome, *, retry: bool) -> ProcessingRun:
        """Record the outcome on the run and its document. ``retry``: whether a problem on our
        side may be read again later (the reader) or fails the run now (inline).

        Every update is fenced to this reader: if the run was taken over meanwhile (its lease
        ran out), nothing is recorded and the run is returned as it now stands.
        """

        worker = self._worker_id
        finished: ProcessingRun | None
        if outcome.status == "waiting":  # parked on its chunks: already recorded, the document keeps reading
            return self._runs.get(run.run_id) or run
        if outcome.status == "completed":
            finished = self._runs.finalize_completed(run, worker, str(outcome.pipeline_run_id))
            status = "completed"
        elif outcome.status == "failed":
            finished = self._runs.finalize_failed(run, worker, str(outcome.error_code), str(outcome.error),
                                                  outcome.pipeline_run_id)
            status = "failed"
        elif outcome.status == "continue" and retry:
            # A long document read in passes: this pass kept its AI progress, the next one goes on (no attempt used).
            finished = self._runs.continue_reading(run, worker, self._continue_delay(run, outcome),
                                                   outcome.pipeline_run_id)
            status = "in_progress"
        elif outcome.status == "continue":  # inline: there is no later pass, so this is the ending
            finished = self._runs.finalize_completed(run, worker, str(outcome.pipeline_run_id))
            status = "completed"
        elif retry and run.attempts < run.max_attempts:
            delay = RETRY_DELAYS_SECONDS[min(run.attempts, len(RETRY_DELAYS_SECONDS)) - 1]
            finished = self._runs.retry_later(run, worker, delay, outcome.error_code)
            status = "queued"
        else:
            finished = self._runs.finalize_failed(run, worker, "worker_error", WORKER_ERROR_MESSAGE)
            status = "failed"
        if finished is None:
            return self._runs.get(run.run_id) or run
        self._set_status(run.document_id, status)
        if status in ("completed", "failed", "queued"):
            self._end_reads(run, outcome, status)
        if status == "completed":
            self._after_completed(finished, outcome)
        return finished

    @staticmethod
    def _continue_delay(run: ProcessingRun, outcome: Outcome) -> float:
        return CONTINUE_BUSY_DELAY_SECONDS if outcome.result.get("ai_busy") else CONTINUE_DELAY_SECONDS

    def _end_reads(self, run: ProcessingRun, outcome: Outcome, status: str) -> None:
        """The run ended for good (completed or failed): an AI read of it that was still ``reading`` is over, so it
        is closed as stopped and the API does not say "reading" for a document nothing reads any more. A run queued
        for a retry keeps its reads (the retry resumes them)."""

        if status == "queued":
            return
        try:
            store = getattr(self._pipeline, "progress_store", None)
            if store is not None:
                ai_read_progress.end_reading(store, run.org_id, run.run_id)
        except Exception as exc:  # the run's own ending is already recorded
            logger.error("ai_reads_not_closed", extra={"error_type": type(exc).__name__})

    def _after_completed(self, run: ProcessingRun, outcome: Outcome) -> None:
        """A summary document finished reading: Sustentra's AI reads it in the background (auto_read)."""

        try:
            document = self._uploads.get_document(run.document_id) or {}
            auto_read.notify_completed(run.org_id, run.engagement_id, str(document.get("file_name") or ""),
                                       outcome.pipeline_run)
        except Exception as exc:  # never fails the read that already completed
            logger.error("auto_read_not_requested", extra={"error_type": type(exc).__name__})

    def _set_status(self, document_id: str, status: str) -> bool:
        try:
            self._uploads.update_processing_status(document_id, status)
        except KeyError:
            return False
        return True


HALT_REOPENED = "unsupported_document"  # the halt AI-first may reopen (a layout the rules do not know)


def reading_on(pipeline_run: dict[str, Any]) -> bool:
    """Whether a recorded pipeline run left an AI read going (its warnings say ``ai_reading``). A halted run counts
    only when the halt is the rules' "unsupported document" one: AI-first reads that kind of document too, and when
    that read stops for time the halt stands while the next pass finishes the read (``halted_reading``)."""

    halt = pipeline_run.get("halt_reason")
    reopened = not halt or (isinstance(halt, dict) and halt.get("code") == HALT_REOPENED)
    return reopened and pipeline_run.get("status") != "failed" and any(
        str(w).startswith(READING) for w in pipeline_run.get("warnings") or [])


def _from_pipeline_result(result: dict[str, Any]) -> Outcome:
    pipeline_run = result.get("pipeline_run") or {}
    pipeline_run_id = pipeline_run.get("pipeline_run_id")
    if pipeline_run.get("status") == "failed":
        # A halt is about the document (unreadable, corrupt, unsupported); without one the
        # pipeline itself broke. Either way the same file fails the same way again.
        halt = pipeline_run.get("halt_reason") or {}
        return Outcome("failed", pipeline_run_id=pipeline_run_id, error_code=halt.get("code") or "pipeline_failed",
                       error=halt.get("message") or PIPELINE_FAILED_MESSAGE, result=result)
    if result.get("ai_reading"):  # a long document, still being read by Sustentra's AI: another pass reads on
        return Outcome("continue", pipeline_run_id=str(pipeline_run_id), result=result)
    return Outcome("completed", pipeline_run_id=str(pipeline_run_id), result=result)
