"""Live AWS Textract parser adapter.

This adapter calls AWS Textract for local PDF/image bytes, then reuses the
saved-JSON Textract normalizer so downstream parser_output shape stays the
same for live and offline Textract payloads.
"""

from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any, Callable

from backend.app.adapters.parsers.base import (
    PARSER_RUNTIME_VERSION,
    build_failed_parser_output,
    build_warning,
)
from backend.app.adapters.parsers.textract_parser import TextractParser
from backend.app.services import textract_usage
from backend.app.services.pdf_scan_pages import (
    SCAN_CAP_REACHED,
    SCAN_LIMIT_SENTENCE,
    SCAN_UNCHECKED,
    SCAN_UNCHECKED_SENTENCE,
)
from backend.app.services.textract_calls import SCAN_LIMIT_UNCHECKED, authorize_textract_call, record_textract_call

PARSER_NAME = "aws_textract"

TextractClientFactory = Callable[..., Any]

# The formats Textract's synchronous API reads (the same list uploads are held to). Pillow is asked to open
# only these, so a GIF, WebP or any other format never reaches its decoders.
_TEXTRACT_IMAGE_FORMATS = ["PNG", "JPEG", "TIFF"]

# EXIF orientations that store the picture a quarter turn from upright (5-8).
_QUARTER_TURN_ORIENTATIONS = {5, 6, 7, 8}


def image_aspect(document_bytes: bytes) -> float | None:
    """Width / height in pixels of the image sent to Textract, which its boxes are fractions
    of. None for bytes that are not an image (a PDF), and for a photo stored a quarter turn
    from upright: whether Textract applies the EXIF rotation is not documented, so its page
    could be either way round. The reader then measures in character widths instead."""

    try:
        from PIL import Image

        with Image.open(io.BytesIO(document_bytes), formats=_TEXTRACT_IMAGE_FORMATS) as image:  # header only
            width, height = image.size
            # A PNG's EXIF found only after its pixels would need the whole image decoded: skipped.
            header_exif = image.format != "PNG" or "exif" in image.info
            orientation = image.getexif().get(0x0112) if header_exif else None  # EXIF Orientation
    except Exception:  # noqa: BLE001 - not an image Pillow can read
        return None
    if orientation in _QUARTER_TURN_ORIENTATIONS or width <= 0 or height <= 0:
        return None
    return width / height


class AwsTextractParser:
    """Adapter that makes a synchronous AWS Textract AnalyzeDocument call."""

    parser_name = PARSER_NAME
    parser_version = PARSER_RUNTIME_VERSION

    def __init__(
        self,
        *,
        client_factory: TextractClientFactory | None = None,
        region_name: str | None = None,
        feature_types: list[str] | None = None,
        normalizer: TextractParser | None = None,
    ) -> None:
        self._client_factory = client_factory or self._default_client_factory
        self._region_name = region_name
        self._feature_types = feature_types
        self._normalizer = normalizer or TextractParser()
        textract_usage.ensure_installed()  # every call is checked against the monthly limit and recorded

    def parse(self, file_path: str | Path, document_id: str, processing_run_id: str) -> dict:
        try:
            document_bytes = Path(file_path).read_bytes()
        except OSError as exc:
            return build_failed_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=self.parser_name,
                warnings=[build_warning("file_unreadable", f"Could not read the file: {type(exc).__name__}.",
                                        severity="error")],
            )
        return self.parse_bytes(document_bytes, document_id, processing_run_id)

    def parse_bytes(self, document_bytes: bytes, document_id: str, processing_run_id: str) -> dict:
        """One synchronous AnalyzeDocument call: an image, or a single-page PDF."""

        features = self._resolved_feature_types()
        refused = authorize_textract_call(pages=1, feature_types=features)
        if refused:  # the monthly limit: no call is made, and the page is "not read" rather than failed
            code, message = ((SCAN_UNCHECKED, SCAN_UNCHECKED_SENTENCE) if refused == SCAN_LIMIT_UNCHECKED
                             else (SCAN_CAP_REACHED, SCAN_LIMIT_SENTENCE))
            return build_failed_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=self.parser_name,
                warnings=[build_warning(code, message, severity="error")],
            )
        try:
            response = self._client().analyze_document(
                Document={"Bytes": document_bytes},
                FeatureTypes=features,
            )
        except Exception as exc:  # AWS client errors differ by botocore version.
            record_textract_call(pages=1, ok=False, feature_types=features)
            return build_failed_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=self.parser_name,
                warnings=[
                    build_warning(
                        "textract_call_failed",
                        f"AWS Textract AnalyzeDocument failed: {type(exc).__name__}.",
                        severity="error",
                    )
                ],
            )

        record_textract_call(pages=1, ok=True, feature_types=features)
        output = self._normalizer.parse(response, document_id, processing_run_id,
                                        page_aspect=image_aspect(document_bytes))
        output["parser_name"] = self.parser_name
        output["parser_output_id"] = (
            f"PO-{self.parser_name}-{document_id}-{processing_run_id}"
        )
        return output

    def _client(self) -> Any:
        region_name = (
            self._region_name
            or os.environ.get("TEXTRACT_REGION")
            or os.environ.get("AWS_REGION")
        )
        kwargs = {"region_name": region_name} if region_name else {}
        return self._client_factory("textract", **kwargs)

    def _resolved_feature_types(self) -> list[str]:
        if self._feature_types is not None:
            return self._feature_types
        raw = os.environ.get("TEXTRACT_FEATURE_TYPES", "FORMS,TABLES")
        return [part.strip().upper() for part in raw.split(",") if part.strip()]

    @staticmethod
    def _default_client_factory(service_name: str, **kwargs: Any) -> Any:
        import boto3

        return boto3.client(service_name, **kwargs)
