"""PRO-161: the printed total (``printed_total``) of a document that was read before a read kept it.

It is looked for when the record is shown, in the document's kept text (``s1_parsed_texts``): no file is opened, nothing
is read by AI and nothing is stored. A document whose text is not kept under today's reader has none until it is read
again. The answer is remembered for each read, so the text is loaded once.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import PurePosixPath
from threading import Lock
from typing import Any

from backend.app.repositories.s1_stores import parsed_texts
from backend.app.services import printed_total
from backend.app.services.parser_service import ParserService

log = logging.getLogger(__name__)

REMEMBERED = 1024
_known: OrderedDict[tuple[str, ...], dict[str, dict[str, Any]]] = OrderedDict()
_lock = Lock()
_store = lru_cache(maxsize=1)(lambda: parsed_texts())
_parser = lru_cache(maxsize=1)(ParserService)


def _kind(document: Mapping[str, Any]) -> str:
    """The file kind ``ParserService.parse_document`` keeps a text under. Written again here because a change to that
    module makes every kept text unusable (its source is part of the reader's version)."""

    mime = str(document.get("mime_type") or "").split(";", 1)[0].strip().lower()
    return PurePosixPath(str(document.get("storage_uri") or "")).suffix.lower() + (f"|{mime}" if mime else "")


def forget() -> None:
    with _lock:
        _known.clear()
    _store.cache_clear()


def notes_of(document: Mapping[str, Any], result: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The printed totals of a read that has none, by the candidate id of the figure each goes on."""

    items = [i for i in result.get("items") or [] if isinstance(i, dict)]
    figures = [i for i in items if i.get("field_name") in printed_total.FIELDS]
    org, digest = document.get("org_id"), document.get("content_sha256")
    if len({i.get("record_index") for i in figures}) < 2 or not org or not digest \
            or any(printed_total.KEY in (i.get("source_reference") or {}) for i in figures):
        return {}
    try:
        version = _parser().reader_version()
        key = (str(org), str(document.get("document_id")), str(digest), version, str(result.get("extraction_result_id")), str(result.get("created_at")))
        with _lock:
            if key in _known:
                _known.move_to_end(key)
                return _known[key]
        text = _store().get(str(org), str(digest), version, 0, 0, _kind(document), cells=True)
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
