"""OCR for the AI-T1 run (``--ocr``): scans and photos go through Textract exactly as on staging.

The production path is reused, not copied: ``ParserService`` with ``TEXTRACT_ENABLED`` on renders each scan page,
sends it through ``AwsTextractParser.parse_bytes`` (one synchronous AnalyzeDocument call, the same feature types) and
merges the text. Only three things are added around that call, all for this test tool:

* a cache of the Textract response per file hash (a rerun pays for no page it has already read),
* a spend cap (``--max-ocr-usd``): a page that could pass it is refused before the call and the document is Read in part,
* counters, so the run reports Textract pages and cost apart from the AI cost.

Both readers (the rules and the AI) take the one OCR text: the pipeline is parsed once per document. The cache holds
Textract responses, which quote document text: keep it private and outside the repository (the files are 0600).
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from botocore.exceptions import ClientError

from backend.app.adapters.parsers.aws_textract_parser import AwsTextractParser
from backend.app.adapters.parsers.base import build_failed_parser_output, build_warning
from backend.app.services.parser_service import ParserService
from backend.app.services.pdf_scan_pages import OCR_PAGE_LIMIT, SCAN_CAP_REACHED, SCAN_UNCHECKED, unread_scan_pages
from backend.app.services.textract_usage import estimate_microusd, price_mode

MICRO = 1_000_000
DEFAULT_MAX_OCR_USD = 2.0
DEFAULT_CACHE = Path.home() / ".cache" / "sustentra-ai-t1-ocr"
# Parser warnings that mean some page was not read by OCR: the document is "Read in part".
OCR_GAP_CODES = frozenset({SCAN_CAP_REACHED, SCAN_UNCHECKED, OCR_PAGE_LIMIT, "ocr_page_failed", "textract_call_failed"})


class OcrMeter:
    """What the run asked of Textract. ``spent_micro`` is the price of the pages actually billed (no cached page)."""

    def __init__(self, cap_usd: float) -> None:
        self.cap_micro = round(cap_usd * MICRO)
        self.billed_pages = 0
        self.cached_pages = 0
        self.failed_pages = 0
        self.refused_pages = 0
        self.spent_micro = 0

    def would_exceed(self, price_micro: int) -> bool:
        return self.spent_micro + price_micro > self.cap_micro


class CachingTextractClient:
    """The Textract client the parser calls: cache first, then the real service (built only on the first miss, so a
    fully cached rerun needs no AWS credentials)."""

    def __init__(self, directory: Path, meter: OcrMeter, real_factory: Callable[[], Any]) -> None:
        self._dir = directory
        self._meter = meter
        self._real_factory = real_factory
        self._real: Any = None
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)

    @staticmethod
    def key(document_bytes: bytes, features: list[str]) -> str:
        api = "analyze" if features else "detect"
        return hashlib.sha256(document_bytes + b"|" + api.encode() + b"|" + ",".join(sorted(features)).encode()).hexdigest()

    def has(self, key: str) -> bool:
        """A usable cached response. A file that is not valid JSON is deleted and counts as a miss, so the page goes
        through the spend cap check like any other."""

        path = self._dir / f"{key}.json"
        if not path.is_file():
            return False
        try:
            json.loads(path.read_text(encoding="utf-8"))
            return True
        except (OSError, ValueError):
            path.unlink(missing_ok=True)
            return False

    def analyze_document(self, **kwargs: Any) -> dict[str, Any]:
        document = kwargs["Document"]["Bytes"]
        features = list(kwargs.get("FeatureTypes") or [])
        key = self.key(document, features)
        path = self._dir / f"{key}.json"
        if path.is_file():
            try:
                cached: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
                self._meter.cached_pages += 1
                return cached
            except (OSError, ValueError):
                pass  # an unreadable cache file is a miss
        price = estimate_microusd(1, price_mode(features))
        try:
            if self._real is None:
                self._real = self._real_factory()
            response: dict[str, Any] = (self._real.analyze_document(**kwargs) if features
                                        else self._real.detect_document_text(Document=kwargs["Document"]))
        except Exception as exc:
            self._meter.failed_pages += 1
            if not isinstance(exc, ClientError) and self._real is not None:
                # AWS does not bill an error it answered. A timeout or a dropped connection may follow work it did: one
                # page counts against the cap (there are no retries, see ``boto_client``).
                self._meter.spent_micro += price
            raise
        self._meter.billed_pages += 1
        self._meter.spent_micro += price
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(response, default=str), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(path)
        return response


class OcrTextractParser(AwsTextractParser):
    """The production Textract adapter, with the spend cap checked before a page that is not cached."""

    def __init__(self, client: CachingTextractClient, meter: OcrMeter, region_name: str | None) -> None:
        super().__init__(client_factory=lambda _service, **_kw: client, region_name=region_name)
        self._cache = client
        self._meter = meter

    def parse_bytes(self, document_bytes: bytes, document_id: str, processing_run_id: str) -> dict[str, Any]:
        features = self._resolved_feature_types()
        if not self._cache.has(self._cache.key(document_bytes, features)):
            if self._meter.would_exceed(estimate_microusd(1, price_mode(features))):
                return build_failed_parser_output(
                    document_id=document_id, processing_run_id=processing_run_id, parser_name=self.parser_name,
                    warnings=[build_warning(SCAN_CAP_REACHED, "Not read: the --max-ocr-usd budget could be exceeded "
                                            "by this page.", severity="error")])
        return super().parse_bytes(document_bytes, document_id, processing_run_id)


class OcrParserService(ParserService):
    """``ParserService`` that counts, per document, the pages the cap left unread (the production loop stops asking
    after the first refusal, so the parser alone sees only one)."""

    meter: OcrMeter

    def parse_document(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        output: dict[str, Any] = super().parse_document(*args, **kwargs)
        self.meter.refused_pages += refused_pages(output)
        return output


def refused_pages(parser_output: dict[str, Any]) -> int:
    """Pages the spend cap left unread in one document: those the warning names, or 1 for a whole-file refusal."""

    total = 0
    for warning in parser_output.get("warnings") or []:
        if isinstance(warning, dict) and warning.get("code") == SCAN_CAP_REACHED:
            ranges = unread_scan_pages({"warnings": [warning]})
            total += sum(high - low + 1 for low, high in ranges) or 1
    return total


class OcrSetup:
    def __init__(self, cache_dir: Path, cap_usd: float, region: str | None,
                 real_factory: Callable[[], Any] | None = None) -> None:
        self.meter = OcrMeter(cap_usd)
        self.region = region
        self.cache_dir = cache_dir

        def boto_client() -> Any:
            import boto3
            from botocore.config import Config

            # One attempt per page: a retry after a timeout could bill the page twice without the cap seeing it.
            config = Config(retries={"total_max_attempts": 1}, read_timeout=120, connect_timeout=10)
            return boto3.client("textract", config=config, **({"region_name": region} if region else {}))

        client = CachingTextractClient(cache_dir, self.meter, real_factory or boto_client)
        self.parser_service = OcrParserService(live_textract_parser=OcrTextractParser(client, self.meter, region))
        self.parser_service.meter = self.meter

    def summary(self) -> str:
        m = self.meter
        return (f"on: {m.billed_pages} pages read by Textract (${m.spent_micro / MICRO:.4f} of ${m.cap_micro / MICRO:.2f}), "
                f"{m.cached_pages} pages from the cache (free), {m.failed_pages} failed, {m.refused_pages} refused by the "
                "cap")


def ocr_gap(parser_output: dict[str, Any] | None) -> str | None:
    """Why some page of this document was not read by OCR, or None. Only meaningful on a run with OCR on."""

    codes = sorted({str(w.get("code")) for w in (parser_output or {}).get("warnings") or []
                    if isinstance(w, dict) and w.get("code") in OCR_GAP_CODES})
    return f"some scanned pages (OCR: {', '.join(codes)})" if codes else None
