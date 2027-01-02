"""PRO-161: the printed total (``printed_total``) of a document that was read before a read kept it.

It is looked for when the record is shown, in the document's kept text (``s1_parsed_texts``). A document whose text is
not kept under today's reader (it was read by an earlier one) has its stored file read once by the file readers alone,
and that text is kept as a read keeps it: no OCR or AI call, and nothing about the document, its values or decisions is
written. A file that needs OCR is left as it is. The answer is remembered for each read, so the text is loaded once; a
read that failed is tried again a little later.
"""

from __future__ import annotations

import logging
import re
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor, TimeoutError as ReadStillGoing
from functools import lru_cache
from pathlib import Path, PurePosixPath
from threading import Lock
from time import monotonic
from typing import Any

from backend.app.repositories.s1_stores import parsed_texts
from backend.app.services import printed_total
from backend.app.services.document_chunk_service import pdf_page_count
from backend.app.services.parser_service import OCR_MIN_PAGE_CHARACTERS, ParserService, _sha256_of, _worth_keeping
from backend.app.services.pdf_scan_pages import unread_scan_pages

log = logging.getLogger(__name__)

REMEMBERED = 1024
MAX_FILE_BYTES = 2 * 1024 * 1024  # a larger file is not read for this
MAX_PDF_PAGES = 50
WAIT_SECONDS = 5.0  # what opening a record waits; a read that takes longer goes on and is there the next time
MAX_WAITING = 4  # files being read or queued: one thread reads them, one after the other
STUCK_SECONDS = 60.0  # a read still going after this is left to itself and a new thread reads the others
MAX_STUCK = 2  # threads left like that at once: each can still hold its file's memory
RETRY_AFTER_SECONDS = 60.0
_FAILED = frozenset({"read_failed", "not_readable", "file_differs"})  # a passing fault looks the same: asked again later
# The answer, its reason, and when to ask again (None: never).
_known: OrderedDict[tuple[str, ...], tuple[dict[str, dict[str, Any]], str, float | None]] = OrderedDict()
_lock = Lock()
_store = lru_cache(maxsize=1)(lambda: parsed_texts())
_parser = lru_cache(maxsize=1)(ParserService)

def _new_reader() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=1, thread_name_prefix="printed-total")


_reader = _new_reader()
_reading: dict[tuple[str, ...], Future] = {}
_started: tuple[tuple[str, ...], float] | None = None  # the read the thread is on, and since when
_overdue: set[tuple[str, ...]] = set()  # reads someone has already waited out: not waited for again
_stuck: set[tuple[str, ...]] = set()


class _WithoutOcr(ParserService):
    """The file readers with OCR off, whatever the setting: nothing paid can be called."""

    @staticmethod
    def _textract_enabled() -> bool:
        return False


def _kind(document: Mapping[str, Any]) -> str:
    """The file kind ``ParserService.parse_document`` keeps a text under. Written again here because a change to that
    module makes every kept text unusable (its source is part of the reader's version)."""

    mime = str(document.get("mime_type") or "").split(";", 1)[0].strip().lower()
    return PurePosixPath(str(document.get("storage_uri") or "")).suffix.lower() + (f"|{mime}" if mime else "")


def forget() -> None:
    with _lock:
        _known.clear()
        _overdue.clear()
    _store.cache_clear()


def _needs_ocr(output: Mapping[str, Any]) -> bool:
    """Whether a read with OCR on would have sent some of this PDF to it."""

    return output.get("status") not in ("parsed", "partial") or bool(unread_scan_pages(dict(output))) or any(
        len(re.sub(r"\s", "", str(page.get("text") or ""))) < OCR_MIN_PAGE_CHARACTERS for page in output.get("pages") or [])


def _read_and_keep(path: Path, document_id: str, mime: str | None, org: str, digest: str, version: str,
                   kind: str) -> dict[str, Any] | str:
    """The stored file's text, kept as ``parse_document`` keeps it; why not, when it is left as it is."""

    store = _store()
    kept = store.get(org, digest, version, 0, 0, kind, cells=True)  # read while this one was queued
    if kept is not None:
        return kept
    now = _sha256_of(path)
    if now != digest:
        return "read_failed" if now is None else "file_differs"
    output = _WithoutOcr()._read_document(path, document_id, "printed-total", mime, None)
    if ParserService.parser_kind(path, mime) == "pdf" and _parser()._textract_enabled() and _needs_ocr(output):
        return "needs_ocr"
    if not _worth_keeping(output):
        return "not_readable"
    try:
        store.put(org, digest, version, 0, 0, output, kind)
    except Exception as exc:  # noqa: BLE001 - keeping it is best effort
        log.warning("parsed text not kept (%s)", type(exc).__name__)
    return output


def _run(key: tuple[str, ...], *args: Any) -> dict[str, Any] | str:
    global _started
    with _lock:
        _started = (key, monotonic())
    return _read_and_keep(*args)


def _done(key: tuple[str, ...], read: Future) -> None:
    global _started
    with _lock:
        if _reading.get(key) is read:
            del _reading[key]
            _overdue.discard(key)
            _stuck.discard(key)
        if _started and _started[0] == key:
            _started = None


def _leave_stuck_read() -> None:
    """A read that never ends would hold every read queued behind it: leave its thread to it and start another. The
    queued ones are dropped, and asked for again when their documents are next opened."""

    global _reader, _started
    with _lock:
        if not _started or monotonic() - _started[1] <= STUCK_SECONDS or len(_stuck) >= MAX_STUCK:
            return
        _stuck.add(_started[0])
        old, _reader, _started = _reader, _new_reader(), None
        for key in [k for k in _reading if k not in _stuck]:
            del _reading[key]
    old.shutdown(wait=False, cancel_futures=True)


def _text_of(path: Path, document: Mapping[str, Any], org: str, digest: str, version: str) -> tuple[dict[str, Any] | str, bool]:
    """The text of a stored file that has none kept, or why there is none, and whether that answer is final (False: ask
    again later). One read at a time, and one for all who open the same file together."""

    mime = document.get("mime_type")
    kind = ParserService.parser_kind(path, mime)
    if kind in (None, "image"):
        return "file_kind", True
    if path.stat().st_size > MAX_FILE_BYTES:
        return "file_too_large", True
    if kind == "pdf" and (pdf_page_count(path) or 0) > MAX_PDF_PAGES:
        return "too_many_pages", True
    key = (org, digest, version, _kind(document))
    _leave_stuck_read()
    with _lock:
        running = _reading.get(key)
        if running is None and len(_reading) - len(_stuck) >= MAX_WAITING:
            return "reader_busy", False
        first = running is None
        if running is None:
            running = _reading[key] = _reader.submit(
                _run, key, path, str(document.get("document_id")), mime, org, digest, version, key[-1])
        wait = 0 if key in _overdue else WAIT_SECONDS
    if first:
        running.add_done_callback(lambda read: _done(key, read))  # outside the lock: it runs at once when already done
    try:
        return running.result(timeout=wait), True
    except ReadStillGoing:
        with _lock:
            if _reading.get(key) is running:
                _overdue.add(key)
        return "still_reading", False
    except CancelledError:
        return "reader_busy", False
    except Exception as exc:  # noqa: BLE001 - a file that cannot be read is a record as before
        log.warning("printed total: the file was not read (%s)", type(exc).__name__)
        return "read_failed", True


def _said(document: Mapping[str, Any], reason: str, **more: Any) -> None:
    """One line for each answer, so a missing total can be explained from the logs: a code, ids and counts only."""

    log.info("printed_total", extra={"reason": reason, "document_id": str(document.get("document_id")), **more})


def notes_of(document: Mapping[str, Any], result: Mapping[str, Any],
             file_of: Callable[[], Path | str | None] | None = None) -> dict[str, dict[str, Any]]:
    """The printed totals of a read that has none, by the candidate id of the figure each goes on. ``file_of``: the
    document's stored file (or why it may not be had), asked only when no text is kept."""

    items = [i for i in result.get("items") or [] if isinstance(i, dict)]
    figures = [i for i in items if i.get("field_name") in printed_total.FIELDS]
    org = str(document.get("org_id") or "")
    records = len({i.get("record_index") for i in figures})
    reason = "one_record" if records < 2 else "no_organization" if not org else \
        "already_on_the_read" if any(printed_total.KEY in (i.get("source_reference") or {}) for i in figures) else None
    if reason:
        _said(document, reason, records=records)
        return {}

    def file() -> Path | str:
        if file_of is None:
            return "file_not_asked"
        return file_of() or "file_missing"

    try:
        version = _parser().reader_version()
        digest = str(document.get("content_sha256") or "")  # none: uploaded before it was kept, or a part of a file
        key = (org, str(document.get("document_id")), digest or str(document.get("storage_uri")), version,
               str(result.get("extraction_result_id")), str(result.get("created_at")))
        with _lock:
            known = _known.get(key)
            if known is not None and known[2] is not None and monotonic() >= known[2]:
                known = None
            if known is not None:
                _known.move_to_end(key)
        if known is not None:
            _said(document, known[1], records=records, remembered=True)
            return known[0]
        path: Path | str | None = None
        if not digest:
            path = file()
            if not isinstance(path, str) and path.stat().st_size > MAX_FILE_BYTES:
                path = "file_too_large"
            if isinstance(path, str):
                _said(document, path, records=records)
                return {}
            digest = _sha256_of(path) or ""
        text: dict[str, Any] | str | None = _store().get(org, digest, version, 0, 0, _kind(document), cells=True)
        source = "found_kept_text"
        if text is None:
            source = "found_read_file"
            path = path or file()
            if isinstance(path, str):
                _said(document, path, records=records)
                return {}
            text, final = _text_of(path, document, org, digest, version)
            if not final:
                _said(document, str(text), records=records)
                return {}
        why: list[str] = []
        found = {} if isinstance(text, str) else {
            str(i["candidate_id"]): i["source_reference"][printed_total.KEY]
            for i in printed_total.noted({"items": items}, text, why)["items"]
            if i.get("candidate_id") and printed_total.KEY in (i.get("source_reference") or {})}
        reason = text if isinstance(text, str) else source if found else ",".join(sorted(set(why))) or "no_candidate_id"
    except Exception as exc:  # noqa: BLE001 - the record is shown as before
        log.warning("printed total not looked up: %s", type(exc).__name__)
        _said(document, "lookup_failed", records=records, error=type(exc).__name__)
        return {}
    with _lock:
        _known[key] = (found, reason, monotonic() + RETRY_AFTER_SECONDS if reason in _FAILED else None)
        while len(_known) > REMEMBERED:
            _known.popitem(last=False)
    _said(document, reason, records=records, remembered=False)
    return found


def with_notes(items: Sequence[dict[str, Any]], notes: Mapping[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The items with these totals on them, to show; the read's own items are not changed."""

    return [{**i, "source_reference": {**(i.get("source_reference") or {}), printed_total.KEY: notes[str(i.get("candidate_id"))]}}
            if str(i.get("candidate_id")) in notes else i for i in items]
