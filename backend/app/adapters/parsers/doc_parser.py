"""Word 97-2003 (.doc) parser adapter.

The document is read by ``doc_reader`` and rendered as lines: a paragraph is one line and a table row
is one tab-separated line, exactly as ``docx_parser`` renders a .docx, so the layout-aware extractors read
both alike. The text parser turns each non-empty line into one traceable block (``doc_parser-p1-b<N>``).
The source pane draws the same lines (``doc_text``), so a value's block number is its line there.

A file called ``.doc`` that is really a .docx (a zip) is routed by its bytes to the .docx reader, which is
what Word itself does when it opens one. Encrypted files, Word 95 and older, and anything that is not a Word
document fail with the reader's code (``password_protected``, ``old_word_document`` ...) and a plain sentence,
never an exception.
"""

from __future__ import annotations

from pathlib import Path

from backend.app.adapters.parsers.base import build_failed_parser_output, build_warning
from backend.app.adapters.parsers.doc_reader import DocError, WordDocument, read_doc
from backend.app.adapters.parsers.docx_parser import DocxError, docx_text
from backend.app.adapters.parsers.text_parser import TextParser

PARSER_NAME = "doc_parser"
MAX_DOC_BYTES = 32 * 1024 * 1024  # above the 25 MB upload limit; a larger file is not opened
_ZIP = b"PK\x03\x04"


def read_doc_file(path: Path) -> WordDocument:
    """Read a .doc file. Raises ``DocError`` when it is too large, not a Word document, encrypted or damaged."""

    if path.stat().st_size > MAX_DOC_BYTES:
        raise DocError("file_too_large", f"The Word document is larger than {MAX_DOC_BYTES // (1024 * 1024)} MB.")
    data = path.read_bytes()
    if data.startswith(_ZIP):  # a .docx saved under the old name
        try:
            return WordDocument(docx_text(path), [])
        except DocxError as exc:
            raise DocError("unreadable_docx", str(exc)) from exc
    return read_doc(data)


def doc_text(path: Path) -> str:
    """The document as the lines the parser and the source pane share."""

    return read_doc_file(path).text


class DocParser(TextParser):
    """Adapter that normalizes .doc files into ``parser_output`` dicts."""

    parser_name = PARSER_NAME

    def parse(self, file_path: str | Path, document_id: str, processing_run_id: str) -> dict:
        try:
            document = read_doc_file(Path(file_path))
        except DocError as exc:
            return build_failed_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=self.parser_name,
                warnings=[build_warning(exc.code, exc.message, severity="error")],
            )
        notes = [build_warning(code, message, severity="info") for code, message in document.notes]
        return self.parse_text(document.text, document_id, processing_run_id, notes)
