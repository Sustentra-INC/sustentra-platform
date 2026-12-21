"""Resuming Sustentra's AI reads of a long document across reader passes (RD-1).

A pass of the background reader has a time budget (80% of ``S1_READER_MAX_RUN_SECONDS``, about 720 s). Before RD-1 a
document too long for one pass was marked "Read in part" and its other parts were never read. Now, when the reader
(``S1_PROCESSING=queued``) reads a document, each AI read of it (the type, the values, the facility) keeps its progress
in ``s1_ai_reads`` (``repositories/ai_read_repository``) while it goes:

* before a part's AI call the read **claims** the part (a lease: only the next part, only when nobody else holds a live
  claim), so two workers never pay for the same part;
* after the call it **commits** the part with what its answer verified to; the commit is fenced on the claim, appends
  the part and releases it. A pass killed between two parts resumes from the last committed part;
* the next pass opens the same row (the processing run is queued again, without using up an attempt), **replays** the
  committed parts without asking the AI again, and goes on from the first unread part. The values read replay through
  the same ``merge`` as a single pass: the same order, so the same de-duplication, overlap handling and conflict flags;
* the read is **final** only when every part is read (``complete``), or the monthly limit (``limit``), a failed call
  (``failed``) or the pass limit (``passes``) stopped it (``stopped``, with that reason). Running out of time is not an
  ending: it leaves the read ``reading`` and the run asks for another pass.

``PartLog`` is the small handle a read holds. ``open_log`` never raises and returns ``None`` when there is nothing to
resume with (inline reads, no store, a database error): the read then behaves exactly as before RD-1.

The row is keyed by the processing run, so a new read of the document (a re-read, another type) starts clean, and
tied to a digest of what the AI is shown: a changed text, prompt, model or part size starts the row again rather than
mixing parts of two reads.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from backend.app.adapters.llm.base import MAX_RETRIES, REQUEST_TIMEOUT_S
from backend.app.core.config import Settings
from backend.app.repositories.ai_read_repository import COMPLETE, READING, STOPPED, ReadState

logger = logging.getLogger("sustentra.ai_read_progress")

ROUTING, FACILITY, EXTRACTION, AI_FIRST = "routing", "facility", "extraction", "ai_first"
FEATURES = (ROUTING, FACILITY, EXTRACTION, AI_FIRST)

# Stop reasons recorded on a stopped read.
LIMIT, FAILED, PASSES, ENDED = "limit", "failed", "passes", "ended"
DOCUMENT_LIMIT = "document_limit"  # the one document's own limit (AI_MAX_USD_PER_DOCUMENT / AI_MAX_PARTS_PER_DOCUMENT)
MAX_PASSES = 100  # a 5,000-page document is about 17 passes; more means something is wrong, so the read stops
# A claim on a part lasts as long as one call can (a timeout and its retries) plus room for the commit: a reader that
# dies mid-call frees the part for the next pass after this.
CLAIM_TTL_SECONDS = REQUEST_TIMEOUT_S * (MAX_RETRIES + 1) + 30


def resumable(settings: Settings) -> bool:
    """Only the background reader resumes: an inline read answers the upload request and has no later pass."""

    return settings.s1_processing == "queued"


@dataclass(frozen=True)
class ReadScope:
    """Whose read this is: the processing run of one document, and the store its progress is kept in."""

    store: Any
    org_id: str
    engagement_id: str
    run_id: str
    document_id: str


class PartLog:
    """One AI read's saved progress, as this pass sees it. ``worker`` is this pass's own id: a claim is its."""

    def __init__(self, store: Any, state: ReadState) -> None:
        self._store = store
        self.state = state
        self.worker = f"pass:{uuid.uuid4().hex}"
        self.done_at_open = state.parts_done
        self.cost_at_open = state.cost_microusd

    @property
    def parts(self) -> tuple[dict[str, Any], ...]:
        """The committed parts' entries, in part order (what a pass replays)."""

        return self.state.parts

    @property
    def closed(self) -> bool:
        """The read is over already (complete, or stopped): nothing more is read, whatever the clock says."""

        return self.state.status != READING

    @property
    def stop_reason(self) -> str | None:
        return self.state.stop_reason

    @property
    def header(self) -> str | None:
        return self.state.header

    def claim(self, index: int) -> bool:
        """Take the part for this pass. ``False``: another worker holds it, or it is not the next part."""

        try:
            return bool(self._store.claim_part(self.state, index, self.worker, CLAIM_TTL_SECONDS))
        except Exception as exc:
            logger.warning("ai read claim failed (%s)", type(exc).__name__)
            return False

    def commit(self, index: int, payload: dict[str, Any], cost_microusd: int) -> bool:
        """Keep the part. ``False``: the claim was lost (nothing was kept), so this pass must stop."""

        try:
            return bool(self._store.commit_part(self.state, index, self.worker, payload, cost_microusd))
        except Exception as exc:
            logger.warning("ai read commit failed (%s)", type(exc).__name__)
            return False

    def stop(self, reason: str, cost_microusd: int = 0) -> None:
        """End the read for good (``limit``, ``failed`` or ``passes``). ``cost_microusd``: what a paid call that gave
        no usable part cost, added to the row so later passes report the true cost. Never raises."""

        try:
            self._store.finish(self.state, self.worker, STOPPED, reason, cost_microusd)
        except Exception as exc:
            logger.warning("ai read finish failed (%s)", type(exc).__name__)

    def complete(self) -> None:
        """End a read that read every part (a type read decided early, so some parts were never needed)."""

        try:
            self._store.finish(self.state, self.worker, COMPLETE, None)
        except Exception as exc:
            logger.warning("ai read finish failed (%s)", type(exc).__name__)


def _sound(state: ReadState, check: Callable[[Mapping[str, Any]], Any] | None) -> bool:
    """The saved parts can be replayed: one dict per part done, each one readable by ``check`` (the read's own
    replay, run on a throwaway). Anything else is corrupt and is never merged."""

    if state.parts_done != len(state.parts) or state.parts_done > state.parts_total:
        return False
    for entry in state.parts:
        if not isinstance(entry, dict):
            return False
        if check is not None:
            try:
                check(entry)
            except Exception:
                return False
    return True


def open_log(scope: ReadScope | None, feature: str, digest: str, parts_total: int,
             header: str | None = None, check: Callable[[Mapping[str, Any]], Any] | None = None) -> PartLog | None:
    """The saved progress of this read, opened (or started) for this pass; ``None`` when nothing is saved.

    ``check`` parses one saved part the way the read replays it. When any saved part is corrupt (or the row does not
    add up) the row is started again: the read goes from part 1 and nothing of the old parts is merged."""

    if scope is None or scope.store is None or parts_total < 1:
        return None
    try:
        state = scope.store.open(org_id=scope.org_id, engagement_id=scope.engagement_id, run_id=scope.run_id,
                                 document_id=scope.document_id, feature=feature, digest=digest,
                                 parts_total=parts_total, header=header)
        if state.parts_done and not _sound(state, check):
            logger.warning("ai read progress for run %s was unusable and is started again", scope.run_id)
            state = scope.store.open(org_id=scope.org_id, engagement_id=scope.engagement_id, run_id=scope.run_id,
                                     document_id=scope.document_id, feature=feature, digest=digest,
                                     parts_total=parts_total, header=header, reset=True)
    except Exception as exc:  # the read goes on as a single pass, as before
        logger.warning("ai read progress unavailable (%s)", type(exc).__name__)
        return None
    log = PartLog(scope.store, state)
    if state.status == READING and state.passes > MAX_PASSES:
        log.stop(PASSES)
        log.state = _stopped(state, PASSES)
    return log


def end_reading(store: Any, org_id: str, run_id: str) -> int:
    """Close every read of the run that is still ``reading`` as stopped (``ended``): the run is over, so nothing reads
    on. Returns how many were closed."""

    return int(store.end_reading(org_id, run_id, ENDED))


def _stopped(state: ReadState, reason: str) -> ReadState:
    from dataclasses import replace

    return replace(state, status=STOPPED, stop_reason=reason)


# --- what the API says -----------------------------------------------------------------------------------------

REASON_TEXT = {
    LIMIT: "this month's limit on Sustentra's AI and scans is reached",
    DOCUMENT_LIMIT: "the limit on Sustentra's AI for one document is reached",
    FAILED: "Sustentra's AI could not be reached or gave no usable answer",
    PASSES: "the read needed too many passes",
    ENDED: "the read ended before every part was read",
}
STATE_ORDER = {STOPPED: 0, READING: 1, COMPLETE: 2}


def feature_view(state: ReadState) -> dict[str, Any]:
    return {"feature": state.feature, "state": state.status, "parts_done": state.parts_done,
            "parts_total": state.parts_total, "stop_reason": state.stop_reason,
            "stop_reason_text": REASON_TEXT.get(str(state.stop_reason)) if state.stop_reason else None}


def summary(states: list[ReadState]) -> dict[str, Any] | None:
    """One document read's progress for a document or processing-run response (``ai_read``), or ``None`` when no AI
    read of it kept progress (older reads, inline reads, AI off).

    ``state``: ``reading`` while any read goes on, else ``stopped`` when any ended early, else ``complete``.
    ``parts_done`` / ``parts_total``: the values read's (the whole-document read), or when there is none the longest
    read's. ``stop_reason`` / ``stop_reason_text``: why it ended early, when it did."""

    if not states:
        return None
    ordered = sorted(states, key=lambda s: FEATURES.index(s.feature) if s.feature in FEATURES else 9)
    if any(s.status == READING for s in ordered):
        state = READING
    elif any(s.status == STOPPED for s in ordered):
        state = STOPPED
    else:
        state = COMPLETE
    main = next((s for s in ordered if s.feature in (AI_FIRST, EXTRACTION)), None) or max(ordered, key=lambda s: s.parts_total)
    stopped = next((s for s in ordered if s.status == STOPPED), None)
    reason = stopped.stop_reason if stopped else None
    return {"state": state, "parts_done": main.parts_done, "parts_total": main.parts_total,
            "stop_reason": reason, "stop_reason_text": REASON_TEXT.get(str(reason)) if reason else None,
            "features": [feature_view(s) for s in ordered]}


_store: Any = None


def default_store() -> Any:
    """The Postgres store (``S1_STORE`` is not ``jsonl``), else ``None``: with the files as the S1 store there is no
    database to keep progress in and a read is one pass, as before."""

    from backend.app.core.config import get_settings

    global _store
    if get_settings().s1_store == "jsonl":
        return None
    if _store is None:
        from backend.app.repositories.ai_read_repository import AiReadRepository

        _store = AiReadRepository()
    return _store


def set_store(store: Any) -> None:
    """Swap the process's store (tests)."""

    global _store
    _store = store
