"""PRO-161: the printed total (``printed_total``) of a document that was read before a read kept it.

It is looked for when the record is shown, in the document's kept text (``s1_parsed_texts``). A document whose text is
not kept under today's reader (it was read by an earlier one) has its stored file read once by the file readers alone,
and that text is kept as a read keeps it: no OCR or AI call, and nothing about the document, its values or decisions is
written. A file that needs OCR is left as it is. The answer is remembered for each read, so the text is loaded once.
"""

from __future__ import annotations

import logging
import re
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as ReadStillGoing
from functools import lru_cache
from pathlib import Path, PurePosixPath
from threading import Lock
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
_known: OrderedDict[tuple[str, ...], dict[str, dict[str, Any]]] = OrderedDict()
_lock = Lock()
_store = lru_cache(maxsize=1)(lambda: parsed_texts())
_parser = lru_cache(maxsize=1)(ParserService)
_reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="printed-total")
_reading: dict[tuple[str, ...], Future] = {}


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
    _store.cache_clear()


def _needs_ocr(output: Mapping[str, Any]) -> bool:
    """Whether a read with OCR on would have sent some of this PDF to it."""

    return output.get("status") not in ("parsed", "partial") or bool(unread_scan_pages(dict(output))) or any(
        len(re.sub(r"\s", "", str(page.get("text") or ""))) < OCR_MIN_PAGE_CHARACTERS for page in output.get("pages") or [])


def _read_and_keep(path: Path, document_id: str, mime: str | None, org: str, digest: str, version: str,
                   kind: str) -> dict[str, Any] | None:
    """The stored file's text, kept as ``parse_document`` keeps it; None when it is left as it is."""

    store = _store()
    kept = store.get(org, digest, version, 0, 0, kind, cells=True)  # read while this one was queued
    if kept is not None:
        return kept
    if _sha256_of(path) != digest:
        return None
    output = _WithoutOcr()._read_document(path, document_id, "printed-total", mime, None)
    if ParserService.parser_kind(path, mime) == "pdf" and _parser()._textract_enabled() and _needs_ocr(output):
        return None
    if not _worth_keeping(output):
        return None
    try:
        store.put(org, digest, version, 0, 0, output, kind)
    except Exception as exc:  # noqa: BLE001 - keeping it is best effort
        log.warning("parsed text not kept (%s)", type(exc).__name__)
    return output


def _done(key: tuple[str, ...]) -> None:
    with _lock:
        _reading.pop(key, None)


def _text_of(path: Path, document: Mapping[str, Any], org: str, digest: str, version: str) -> tuple[dict[str, Any] | None, bool]:
    """The text of a stored file that has none kept, and whether that answer is final (False: ask again later). One
    read at a time, and one for all who open the same file together."""

    mime = document.get("mime_type")
    kind = ParserService.parser_kind(path, mime)
    if kind in (None, "image") or path.stat().st_size > MAX_FILE_BYTES \
            or (kind == "pdf" and (pdf_page_count(path) or 0) > MAX_PDF_PAGES):
        return None, True
    key = (org, digest, version, _kind(document))
    with _lock:
        running = _reading.get(key)
        if running is None and len(_reading) >= MAX_WAITING:
            return None, False
        first = running is None
        if running is None:
            running = _reading[key] = _reader.submit(
                _read_and_keep, path, str(document.get("document_id")), mime, org, digest, version, key[-1])
    if first:
        running.add_done_callback(lambda _: _done(key))  # outside the lock: it runs at once when the read is done
    try:
        return running.result(timeout=WAIT_SECONDS), True
    except ReadStillGoing:
        return None, False
    except Exception as exc:  # noqa: BLE001 - a file that cannot be read is a record as before
        log.warning("printed total: the file was not read (%s)", type(exc).__name__)
        return None, True


def notes_of(document: Mapping[str, Any], result: Mapping[str, Any],
             file_of: Callable[[], Path | None] | None = None) -> dict[str, dict[str, Any]]:
    """The printed totals of a read that has none, by the candidate id of the figure each goes on. ``file_of``: the
    document's stored file (None when it is not this organization's), asked only when no text is kept."""

    items = [i for i in result.get("items") or [] if isinstance(i, dict)]
    figures = [i for i in items if i.get("field_name") in printed_total.FIELDS]
    org = str(document.get("org_id") or "")
    if len({i.get("record_index") for i in figures}) < 2 or not org \
            or any(printed_total.KEY in (i.get("source_reference") or {}) for i in figures):
        return {}
    try:
        version = _parser().reader_version()
        digest = str(document.get("content_sha256") or "")  # none: uploaded before it was kept, or a part of a file
        key = (org, str(document.get("document_id")), digest or str(document.get("storage_uri")), version,
               str(result.get("extraction_result_id")), str(result.get("created_at")))
        with _lock:
            if key in _known:
                _known.move_to_end(key)
                return _known[key]
        path = None
        if not digest:
            path = file_of() if file_of is not None else None
            if path is None or path.stat().st_size > MAX_FILE_BYTES:
                return {}
            digest = _sha256_of(path) or ""
        text = _store().get(org, digest, version, 0, 0, _kind(document), cells=True)
        if text is None:
            path = path or (file_of() if file_of is not None else None)
            if path is None:
                return {}
            text, final = _text_of(path, document, org, digest, version)
            if not final:
                return {}
        found = {} if text is None else {
            str(i["candidate_id"]): i["source_reference"][printed_total.KEY]
            for i in printed_total.noted({"items": items}, text)["items"]
            if i.get("candidate_id") and printed_total.KEY in (i.get("source_reference") or {})}
    except Exception as exc:  # noqa: BLE001 - the record is shown as before
        log.warning("printed total not looked up: %s", type(exc).__name__)
        return {}
    with _lock:
        _known[key] = found
        while len(_known) > REMEMBERED:
            _known.popitem(last=False)
    return found


def with_notes(items: Sequence[dict[str, Any]], notes: Mapping[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The items with these totals on them, to show; the read's own items are not changed."""

    return [{**i, "source_reference": {**(i.get("source_reference") or {}), printed_total.KEY: notes[str(i.get("candidate_id"))]}}
            if str(i.get("candidate_id")) in notes else i for i in items]
