"""Word 97-2003 (.doc) uploads: read into lines like a .docx, then extracted like any other bill."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from backend.app.adapters.parsers import doc_parser, doc_reader
from backend.app.adapters.parsers.doc_parser import DocParser, doc_text
from backend.app.adapters.parsers.xls_parser import PASSWORD_PROTECTED
from backend.app.services.document_content_service import UnreadableContent, document_content
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.tests.adapters.parsers._doc_builder import Table, doc_bytes
from backend.tests.adapters.parsers._parser_output_asserts import assert_parser_output_shape
from backend.tests.adapters.parsers._xls_builder import xls_bytes

BILL: list[str | Table] = [
    "Riverside Gas Utilities Inc.",
    "Facility Name\tEastside Bakery",
    "Service Address\t9 Oven Lane, Dayton, OH 45402",
    "Service Period\t03/01/2024 to 03/31/2024",
    Table([["Meter ID", "Previous Read", "Current Read", "Usage", "Unit"], ["M-1", "100", "412", "312", "Therms"]]),
]
LINES = [
    "Riverside Gas Utilities Inc.",
    "Facility Name\tEastside Bakery",
    "Service Address\t9 Oven Lane, Dayton, OH 45402",
    "Service Period\t03/01/2024 to 03/31/2024",
    "Meter ID\tPrevious Read\tCurrent Read\tUsage\tUnit",
    "M-1\t100\t412\t312\tTherms",
]


def _docx(tmp_path: Path, lines: list[str]) -> Path:
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def para(text: str) -> str:
        runs = "<w:tab/>".join(f'<w:r><w:t xml:space="preserve">{part}</w:t></w:r>' for part in text.split("\t"))
        return f"<w:p>{runs}</w:p>"

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        body = "".join(para(line) for line in lines)
        archive.writestr("word/document.xml", f"<w:document {ns}><w:body>{body}</w:body></w:document>")
    path = tmp_path / "bill.docx"
    path.write_bytes(buffer.getvalue())
    return path


def _write(tmp_path: Path, data: bytes, name: str = "bill.doc") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _candidates(output: dict) -> dict:
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")
    result = StationaryCombustionExtractor().extract(output, targets, "EV-1")
    return {c["field_name"]: c for c in result.candidates}


def test_a_doc_is_its_lines_one_traceable_block_each(tmp_path: Path) -> None:
    path = _write(tmp_path, doc_bytes(BILL))
    output = DocParser().parse(path, document_id="DOC-1", processing_run_id="RUN-1")

    assert_parser_output_shape(output)
    assert (output["status"], output["parser_name"]) == ("parsed", "doc_parser")
    assert [(b["block_id"], b["text"]) for b in output["text_blocks"]] == [
        (f"doc_parser-p1-b{n}", line) for n, line in enumerate(LINES, start=1)]
    assert doc_text(path).split("\n") == LINES
    assert output["warnings"] == []


def test_a_word_gas_bill_is_extracted_like_the_same_bill_as_docx(tmp_path: Path) -> None:
    service = ParserService()
    doc = service.parse_document(_write(tmp_path, doc_bytes(BILL)), "DOC-1", "RUN-1", mime_type="application/msword")
    docx = service.parse_document(_docx(tmp_path, LINES), "DOC-2", "RUN-2")
    assert (doc["parser_name"], docx["parser_name"]) == ("doc_parser", "docx_parser")

    fields = _candidates(doc)
    assert fields["activity_quantity"]["normalized_value"] == 31.2  # 312 therms, hand-worked as in the .docx test
    assert fields["facility_name"]["normalized_value"] == "Eastside Bakery"
    assert fields["service_period_start"]["normalized_value"] == "2024-03-01"
    for name in ("activity_quantity", "facility_name", "service_period_start", "service_period_end"):
        assert fields[name]["normalized_value"] == _candidates(docx)[name]["normalized_value"]


def test_the_doc_routes_by_extension_or_media_type(tmp_path: Path) -> None:
    assert ParserService.parser_kind(Path("bill.doc")) == "doc"
    assert ParserService.parser_kind(Path("BILL.DOC")) == "doc"
    assert ParserService.parser_kind(Path("bill"), "application/msword") == "doc"
    assert ParserService.parser_kind(Path("bill.docx")) == "docx"
    path = _write(tmp_path, doc_bytes(BILL), name="bill")
    output = ParserService().parse_document(path, "DOC-1", "RUN-1", mime_type="application/msword")
    assert output["parser_name"] == "doc_parser" and output["status"] == "parsed"


def test_a_docx_saved_under_the_name_doc_is_read_by_its_bytes(tmp_path: Path) -> None:
    renamed = _write(tmp_path, _docx(tmp_path, LINES).read_bytes())
    output = DocParser().parse(renamed, "DOC-1", "RUN-1")
    assert output["status"] == "parsed"
    assert [b["text"] for b in output["text_blocks"]] == LINES


def _halt(output: dict) -> tuple[str, str]:
    assert output["status"] == "failed" and output["text_blocks"] == []
    (warning,) = output["warnings"]
    assert warning["severity"] == "error"
    return warning["code"], warning["message"]


def test_an_encrypted_doc_halts_as_password_protected(tmp_path: Path) -> None:
    output = DocParser().parse(_write(tmp_path, doc_bytes(BILL, encrypted=True)), "DOC-1", "RUN-1")
    assert _halt(output) == ("password_protected", PASSWORD_PROTECTED)


@pytest.mark.parametrize(("data", "code"), [
    (doc_bytes(BILL, nfib=0x0068), "old_word_document"),
    (b"just text, not Word", "not_a_word_document"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), "doc_load_failed"),
    (b"PK\x03\x04" + bytes(600), "unreadable_docx"),  # a zip that is not a docx
])
def test_a_file_that_is_not_a_readable_word_document_halts_with_a_plain_sentence(
        tmp_path: Path, data: bytes, code: str) -> None:
    got_code, message = _halt(DocParser().parse(_write(tmp_path, data), "DOC-1", "RUN-1"))
    assert got_code == code and message.strip()


def test_an_empty_file_halts_and_does_not_crash(tmp_path: Path) -> None:
    code, _ = _halt(DocParser().parse(_write(tmp_path, b""), "DOC-1", "RUN-1"))
    assert code == "not_a_word_document"


def test_a_file_over_the_size_guard_is_refused_before_it_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _write(tmp_path, doc_bytes(BILL))
    monkeypatch.setattr(doc_parser, "MAX_DOC_BYTES", 100)
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(AssertionError("read")))
    code, message = _halt(DocParser().parse(path, "DOC-1", "RUN-1"))
    assert code == "file_too_large" and "MB" in message


def test_macros_are_noted_not_run(tmp_path: Path) -> None:
    output = DocParser().parse(_write(tmp_path, doc_bytes(BILL, macros=True)), "DOC-1", "RUN-1")
    assert output["status"] == "parsed"
    assert [(w["code"], w["severity"]) for w in output["warnings"]] == [("contains_macros", "info")]
    assert output["warnings"][0]["message"] == doc_reader.CONTAINS_MACROS


def test_the_source_pane_shows_the_same_lines_and_refusals(tmp_path: Path) -> None:
    path = _write(tmp_path, doc_bytes(BILL))
    assert document_content(path, "application/msword") == {"kind": "lines", "lines": LINES, "truncated": False}
    locked = _write(tmp_path, doc_bytes(BILL, encrypted=True), name="locked.doc")
    with pytest.raises(UnreadableContent) as caught:
        document_content(locked, None)
    assert str(caught.value) == PASSWORD_PROTECTED


def test_an_xls_saved_as_doc_is_called_an_excel_file(tmp_path: Path) -> None:
    code, message = _halt(DocParser().parse(_write(tmp_path, xls_bytes({"S": [["a"]]})), "DOC-1", "RUN-1"))
    assert (code, message) == ("not_a_word_document", doc_parser.LOOKS_LIKE_EXCEL)
    assert "Word" not in message
