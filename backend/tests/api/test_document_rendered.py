"""B-9: ``GET /documents/{id}/rendered``: Word and email files in their original layout, as safe HTML, with the map
from line references to elements. Fictional files only, built here. Hostile files: scripts, remote fetches, bombs."""

from __future__ import annotations

import io
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

from backend.app.services import document_render_service as render
from backend.tests.api.conftest import ORG_B
from backend.tests.api.test_document_files import env  # noqa: F401 - the fixture

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (2, 2), (200, 30, 30)).save(out, "PNG")
    return out.getvalue()


PNG_1PX = _png()


def rendered(env: dict, document: dict, org: Any = None) -> Any:  # noqa: F811
    if org is not None:
        env["act_as"]("org_member", org)
    return env["client"].get(f"/v1/documents/{document['document_id']}/rendered")


def make_docx(extra: Any = None) -> bytes:
    import docx

    document = docx.Document()
    document.sections[0].header.paragraphs[0].text = "Acme Gas letterhead"
    document.add_heading("Gas bill", 1)
    document.add_paragraph("Total 42 therms")
    table = document.add_table(rows=2, cols=2)
    for (row, col), text in {(0, 0): "Month", (0, 1): "Therms", (1, 0): "Jan", (1, 1): "10"}.items():
        table.cell(row, col).text = text
    document.add_paragraph("Meter 77\nRead 12 Jan")
    if extra:
        extra(document)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def by_line(body: dict) -> dict[int, dict]:
    return {e["line"]: e for e in body["line_map"]}


# --- Word -----------------------------------------------------------------------------------------
def test_a_docx_keeps_its_layout_and_maps_every_line(env: dict) -> None:  # noqa: F811
    document = env["upload"]("bill.docx", make_docx(), DOCX)
    response = rendered(env, document)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["kind"] == "html" and body["format"] == "docx" and body["truncated"] is False
    html = body["html"]
    assert "<h1" in html and "<table>" in html and html.count("<tr") == 2 and "<br>" in html
    # Lines of the content view: 1 header, 2 heading, 3 total, 4 and 5 the two table rows, 6 and 7 the two lines of
    # one paragraph. Blocks in document order: 0 h1, 1 p, 2 row, 3-4 its cells, 5 row, 6-7 cells, 8 paragraph.
    got = by_line(body)
    assert body["lines"] == 7 and body["blocks"] == 9
    assert got[1] == {"line": 1, "block": None, "reason": "header_or_footer"}
    assert got[2] == {"line": 2, "block": 0, "start": 0, "end": 8}  # "Gas bill"
    assert got[3] == {"line": 3, "block": 1, "start": 0, "end": 15}  # "Total 42 therms"
    assert got[4] == {"line": 4, "block": 2, "start": 0, "end": 11}  # a row: "Month" + "Therms"
    assert got[5] == {"line": 5, "block": 5, "start": 0, "end": 5}  # "Jan" + "10"
    assert got[6] == {"line": 6, "block": 8, "start": 0, "end": 8}  # "Meter 77"
    assert got[7] == {"line": 7, "block": 8, "start": 8, "end": 19}  # "Read 12 Jan" (11 characters after "Meter 77")
    for number in range(9):
        assert f'data-b="{number}"' in html


def test_the_ranges_point_at_the_text_of_the_line(env: dict) -> None:  # noqa: F811
    from html.parser import HTMLParser

    document = env["upload"]("bill.docx", make_docx(), DOCX)
    body = rendered(env, document).json()
    texts: dict[int, list[str]] = {}

    class Collect(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.open: list[int | None] = []

        def handle_starttag(self, tag: str, attrs: list) -> None:
            self.open.append(int(dict(attrs)["data-b"]) if "data-b" in dict(attrs) else None)

        def handle_endtag(self, tag: str) -> None:
            if self.open:
                self.open.pop()

        def handle_data(self, data: str) -> None:
            for block in {b for b in self.open if b is not None}:
                texts.setdefault(block, []).append(data)

    Collect().feed(body["html"])
    lines = env["client"].get(f"/v1/documents/{document['document_id']}/content").json()["lines"]
    for entry in body["line_map"]:
        if entry["block"] is None:
            continue
        text = "".join(texts[entry["block"]])[entry["start"]:entry["end"]]
        assert "".join(text.split()) == "".join(lines[entry["line"] - 1].split()), entry


def test_a_docx_image_is_inline_and_a_hostile_link_is_dropped(env: dict) -> None:  # noqa: F811
    def extra(document: Any) -> None:
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls

        document.add_picture(io.BytesIO(PNG_1PX))
        paragraph = document.add_paragraph()
        link = document.part.relate_to("javascript:alert(1)", RT.HYPERLINK, is_external=True)
        paragraph._p.append(parse_xml(
            f'<w:hyperlink {nsdecls("w", "r")} r:id="{link}"><w:r><w:t>click me</w:t></w:r></w:hyperlink>'))
        ok = document.part.relate_to("https://example.test/page", RT.HYPERLINK, is_external=True)
        paragraph._p.append(parse_xml(
            f'<w:hyperlink {nsdecls("w", "r")} r:id="{ok}"><w:r><w:t>docs</w:t></w:r></w:hyperlink>'))

    document = env["upload"]("bill.docx", make_docx(extra), DOCX)
    html = rendered(env, document).json()["html"]
    assert 'src="data:image/png;base64,' in html
    assert "javascript:" not in html and "click me" in html
    assert 'href="https://example.test/page"' in html and 'rel="noopener noreferrer"' in html


def test_a_linked_image_is_never_opened(env: dict, tmp_path: Path) -> None:  # noqa: F811
    """A Word picture can point at a path or a URL instead of carrying its bytes: neither is read or fetched."""

    secret = tmp_path / "other-tenant.png"
    secret.write_bytes(PNG_1PX)

    def extra(document: Any) -> None:
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        from docx.opc.constants import RELATIONSHIP_TYPE as RT

        for target in (str(secret), "https://tracker.example/pixel.png", "../../other-tenant.png"):
            rid = document.part.relate_to(target, RT.IMAGE, is_external=True)
            document.add_paragraph()._p.append(parse_xml(
                f'<w:r {nsdecls("w", "r", "a", "pic", "wp")}><w:drawing><wp:inline><a:graphic><a:graphicData uri="x">'
                f'<pic:pic><pic:blipFill><a:blip r:link="{rid}"/></pic:blipFill></pic:pic></a:graphicData></a:graphic>'
                f'</wp:inline></w:drawing></w:r>'))

    document = env["upload"]("linked.docx", make_docx(extra), DOCX)
    response = rendered(env, document)
    assert response.status_code == 200, response.text
    html = response.json()["html"]
    assert "data:image" not in html and "tracker.example" not in html and "other-tenant" not in html


def test_a_bomb_a_huge_part_and_a_doctype_are_refused_not_crashed(env: dict, tmp_path: Path) -> None:  # noqa: F811
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    mib = 1024 * 1024

    def package(extra: dict[str, bytes], headers: int = 0, header_size: int = 0) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", "<Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'/>")
            archive.writestr("word/document.xml", f"<w:document {ns}><w:body><w:p><w:r><w:t>Bill</w:t></w:r></w:p></w:body></w:document>")
            for n in range(headers):
                pad = "x" * header_size
                archive.writestr(f"word/header{n}.xml", f"<w:hdr {ns}><w:p><w:r><w:t>{pad}</w:t></w:r></w:p></w:hdr>")
            for name, data in extra.items():
                archive.writestr(name, data)
        return out.getvalue()

    cases = {
        "bomb.docx": package({}, headers=48, header_size=6 * mib),  # 288 MB of header text from a tiny file
        "huge-media.docx": package({"word/media/a.bin": b"\0" * (260 * mib)}),  # one part past the unpacked budget
        "doctype.docx": package({"word/styles.xml": b'<?xml version="1.0"?><!DOCTYPE s [<!ENTITY a "aaaa">]><w:styles '
                                                    + ns.encode() + b'>&a;</w:styles>'}),
        "not-a-zip.docx": b"PK\x03\x04 this is not a zip",
    }
    for name, data in cases.items():
        document = env["stored"](name, data, DOCX)
        response = rendered(env, document)
        assert response.status_code == 422, (name, response.status_code, response.text)
        assert isinstance(response.json()["detail"], str) and "Traceback" not in response.text


def test_too_many_blocks_is_422_never_a_cut_document(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(render, "MAX_BLOCKS", 20)
    document = env["upload"]("long.docx", make_docx(lambda d: [d.add_paragraph(f"Line {n}") for n in range(40)]), DOCX)
    response = rendered(env, document)
    assert response.status_code == 422 and "too large" in response.json()["detail"]


def test_the_result_is_cached_by_the_stored_file(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    calls = []
    real = render._docx_html
    monkeypatch.setattr(render, "_docx_html", lambda path: calls.append(path) or real(path))
    render._cache.clear()
    document = env["upload"]("bill.docx", make_docx(), DOCX)
    first, second = rendered(env, document).json(), rendered(env, document).json()
    assert first == second and len(calls) == 1


# --- email ----------------------------------------------------------------------------------------
EML_HEAD = (b"From: Acme Gas <billing@acme.example>\r\nTo: ap@client.example\r\nSubject: February bill\r\n"
            b"Date: Mon, 10 Feb 2025 09:15:00 -0500\r\nMIME-Version: 1.0\r\n")


def eml_plain() -> bytes:
    return EML_HEAD + b"Content-Type: text/plain; charset=utf-8\r\n\r\nUsage: 42 therms\r\nPeriod: January 2025\r\n"


def eml_html(html: bytes, extra_parts: bytes = b"", related: bool = False) -> bytes:
    boundary = b"BOUND"
    top = b"multipart/related" if related else b"multipart/alternative"
    return (EML_HEAD + b"Content-Type: " + top + b'; boundary="BOUND"\r\n\r\n'
            b"--BOUND\r\nContent-Type: text/html; charset=utf-8\r\n\r\n" + html + b"\r\n" + extra_parts
            + b"--" + boundary + b"--\r\n")


def test_a_plain_text_email_renders_line_by_line_and_maps_its_lines(env: dict) -> None:  # noqa: F811
    document = env["upload"]("mail.eml", eml_plain(), "message/rfc822")
    body = rendered(env, document).json()
    assert body["format"] == "eml"
    lines = env["client"].get(f"/v1/documents/{document['document_id']}/content").json()["lines"]
    assert lines[-2:] == ["Usage: 42 therms", "Period: January 2025"]
    assert all(e["block"] is not None for e in body["line_map"])
    last = by_line(body)[len(lines)]
    assert last["start"] == 0 and last["end"] == len("Period: January 2025")
    assert "<strong>From:</strong>" in body["html"]


def test_an_html_email_shows_its_html_body_sanitized(env: dict) -> None:  # noqa: F811
    html = (b"<html><head><style>p{color:red}</style><title>t</title></head><body onload='steal()'>"
            b"<h2>Your bill</h2><table><tr><td>Usage</td><td>42 therms</td></tr></table>"
            b"<p style='x'>Pay <a href='https://pay.example/now' onclick='x()'>online</a></p></body></html>")
    document = env["upload"]("mail.eml", eml_html(html), "message/rfc822")
    body = rendered(env, document).json()
    assert "<h2" in body["html"] and "<table>" in body["html"] and "onclick" not in body["html"]
    assert "style" not in body["html"] and "color:red" not in body["html"] and "<title" not in body["html"]
    lines = env["client"].get(f"/v1/documents/{document['document_id']}/content").json()["lines"]
    got = by_line(body)
    # blocks: 0-3 the From, To, Sent and Subject lines, 4 the heading, 5 the table row (its cells 6 and 7), 8 "Pay online"
    assert [got[n]["block"] for n in range(1, 8)] == [0, 1, 2, 3, 4, 5, 8]
    assert got[5]["end"] == len("Your bill") and got[6]["end"] == len("Usage42 therms")  # whitespace in cells is ignored on matching
    assert got[7]["end"] == len("Pay online") and lines[5] == "Usage\t42 therms"


def test_a_hostile_email_html_carries_nothing_live(env: dict) -> None:  # noqa: F811
    html = (b"<script>alert(1)</script><img src='http://tracker.example/p.gif'>"
            b"<img src=x onerror='alert(2)'><iframe src='https://evil.example'></iframe>"
            b"<a href='javascript:alert(3)'>j</a><a href=' JaVaScRiPt:alert(4)'>k</a>"
            b"<a href='data:text/html;base64,PHNjcmlwdD4='>d</a><a href='/relative'>r</a>"
            b"<svg onload='alert(5)'><script>1</script></svg><object data='x'></object><embed src='x'>"
            b"<form action='https://evil.example'><input name=p></form><meta http-equiv='refresh' content='0;url=x'>"
            b"<link rel='stylesheet' href='https://evil.example/x.css'><base href='https://evil.example/'>"
            b"<div style='background:url(https://evil.example/b.png)' background='https://evil.example/c'>"
            b"<img src='data:image/svg+xml;base64,PHN2Zy8+'><img srcset='https://evil.example/s.png 2x'>"
            b"<img src='data:image/png;base64,iVBORw0KGgo='>visible text</div>")
    document = env["upload"]("evil.eml", eml_html(html), "message/rfc822")
    response = rendered(env, document)
    assert response.status_code == 200
    out = response.json()["html"]
    assert "visible text" in out
    lowered = out.lower()
    for needle in ("<script", "alert(", "javascript:", "onerror", "onload", "<iframe", "<svg", "<object", "<embed",
                   "<form", "<input", "<meta", "<link", "<base", "tracker.example", "evil.example", "srcset",
                   "style=", "background", "text/html", "image/svg", "href=\"/relative\"", "http-equiv"):
        assert needle not in lowered, needle
    assert not re.search(r'src="(?!data:image/(png|jpeg|gif);base64,)', out)


def test_an_inline_cid_image_is_embedded_and_a_remote_one_is_not(env: dict) -> None:  # noqa: F811
    import base64

    part = (b"--BOUND\r\nContent-Type: image/png\r\nContent-ID: <logo1>\r\nContent-Disposition: inline; filename=logo.png\r\n"
            b"Content-Transfer-Encoding: base64\r\n\r\n" + base64.b64encode(PNG_1PX) + b"\r\n")
    html = b"<p>Hi</p><img src='cid:logo1'><img src='cid:other'><img src='https://remote.example/x.png'>"
    document = env["upload"]("mail.eml", eml_html(html, part, related=True), "message/rfc822")
    out = rendered(env, document).json()["html"]
    assert out.count("data:image/png;base64,") == 1 and "remote.example" not in out and "cid:" not in out


def test_non_word_non_email_files_are_415(env: dict) -> None:  # noqa: F811
    for name, body, mime in (("a.csv", b"a,b\n1,2\n", "text/csv"), ("a.txt", b"hello\n", "text/plain")):
        document = env["upload"](name, body, mime)
        assert rendered(env, document).status_code == 415, name


def test_another_orgs_document_is_404(env: dict) -> None:  # noqa: F811
    document = env["upload"]("bill.docx", make_docx(), DOCX)
    assert rendered(env, document, org=ORG_B).status_code == 404
    env["act_as"](None)
    assert rendered(env, document).status_code in (401, 403)


def test_the_sanitizer_alone_on_tricky_markup() -> None:
    out = render.sanitize("<p>a<b>b</p><script>x</script><A HREF=\"HTTP://ok.example\">l</A>"
                          "<img src=\"data:image/png;base64,iVBORw0KGgo=\"><img src=\"data:text/html;base64,AAAA\">")
    assert "<script" not in out and 'href="HTTP://ok.example"' in out and "data:text/html" not in out
    assert out.count("data:image/png") == 1


# --- hostile Word packages: unpacked size, DOCTYPE in any form, nesting --------------------------------
W_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def hostile_docx(*, styles: Any = None, footnotes: Any = None, styles_name: str = "word/styles.xml",
                 notes_target: str = "footnotes.xml", notes_name: str = "word/footnotes.xml",
                 extra: dict[str, bytes] | None = None) -> bytes:
    """A small, valid-looking package whose styles or footnotes part is built by the test (bytes, or an iterator of
    byte chunks that are deflated as they come, so the test itself stays small)."""

    def put(archive: zipfile.ZipFile, name: str, data: Any) -> None:
        if isinstance(data, bytes):
            archive.writestr(name, data)
            return
        with archive.open(name, "w", force_zip64=True) as stream:
            for chunk in data:
                stream.write(chunk)

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr("[Content_Types].xml", "<Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'/>")
        archive.writestr("_rels/.rels", f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="r1" Type="{_REL}/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr("word/_rels/document.xml.rels", f'<Relationships xmlns="{_RELS_NS}">'
                         f'<Relationship Id="s" Type="{_REL}/styles" Target="{styles_name.removeprefix("word/")}"/>'
                         f'<Relationship Id="f" Type="{_REL}/footnotes" Target="{notes_target}"/></Relationships>')
        archive.writestr("word/document.xml", f"<w:document {W_NS}><w:body><w:p><w:r><w:t>Bill</w:t></w:r></w:p></w:body></w:document>")
        put(archive, styles_name, styles if styles is not None else f"<w:styles {W_NS}/>".encode())
        put(archive, notes_name, footnotes if footnotes is not None else f"<w:footnotes {W_NS}/>".encode())
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return out.getvalue()


def _repeat(head: bytes, unit: bytes, tail: bytes, total: int) -> Any:
    yield head
    block = unit * 4096
    for _ in range(total // len(block) + 1):
        yield block
    yield tail


def _bounded(env: dict, name: str, data: bytes) -> None:  # noqa: F811
    import resource
    import time

    document = env["stored"](name, data, DOCX)
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    started = time.monotonic()
    response = rendered(env, document)
    seconds = time.monotonic() - started
    unit = 1024 * 1024 if sys.platform == "darwin" else 1024  # ru_maxrss: bytes on macOS, KB on Linux
    grown = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) / unit
    assert response.status_code == 422, (name, response.status_code, response.text[:200])
    assert seconds < 5, (name, seconds)
    assert grown < 150, (name, grown)  # MB of peak growth


def test_a_styles_or_footnotes_bomb_is_refused_fast_and_flat(env: dict) -> None:  # noqa: F811
    head = f"<w:styles {W_NS}>".encode()
    styles = _repeat(head, b'<w:style w:styleId="a"/>' * 4, b"</w:styles>", 120 * 1024 * 1024)
    data = hostile_docx(styles=styles)
    assert len(data) < 1_500_000  # a small file
    _bounded(env, "styles-bomb.docx", data)
    notes = _repeat(f"<w:footnotes {W_NS}><w:footnote w:id='1'><w:p><w:r><w:t>".encode(), b"x" * 64,
                    b"</w:t></w:r></w:p></w:footnote></w:footnotes>", 120 * 1024 * 1024)
    _bounded(env, "footnotes-bomb.docx", hostile_docx(footnotes=notes))
    # a part named without .xml but named by a relationship is checked just the same
    _bounded(env, "renamed-bomb.docx", hostile_docx(styles=_repeat(head, b'<w:style w:styleId="a"/>' * 4, b"</w:styles>",
                                                                  120 * 1024 * 1024), styles_name="word/s.dat"))


def test_a_doctype_is_refused_however_it_is_hidden(env: dict) -> None:  # noqa: F811
    entity = b'<!DOCTYPE w:styles [<!ENTITY a "aaaa">]>'
    root = f"<w:styles {W_NS}>&a;</w:styles>".encode()
    cases = {
        "padded.docx": hostile_docx(styles=b"<?xml version='1.0'?><!--" + b"x" * 9000 + b"-->" + entity + root),
        "utf16.docx": hostile_docx(styles=(b"<?xml version='1.0' encoding='UTF-16'?>" + entity + root).decode().encode("utf-16")),
        "plain-doctype.docx": hostile_docx(styles=entity + root),
        "renamed.docx": hostile_docx(styles=entity + root, styles_name="word/s.dat"),
        "footnotes.docx": hostile_docx(footnotes=b"<!--" + b"y" * 20000 + b"-->" + entity.replace(b"styles", b"footnotes") + root),
    }
    for name, data in cases.items():
        document = env["stored"](name, data, DOCX)
        response = rendered(env, document)
        assert response.status_code == 422, (name, response.status_code)
        assert isinstance(response.json()["detail"], str), name  # refused: unsafe, or too much to hold unread


def test_a_normal_package_still_renders_after_the_stream_check(env: dict) -> None:  # noqa: F811
    document = env["stored"]("small.docx", hostile_docx(), DOCX)
    response = rendered(env, document)
    assert response.status_code == 200 and "Bill" in response.json()["html"]


def test_deeply_nested_html_is_refused_in_milliseconds(env: dict) -> None:  # noqa: F811
    import time

    html = b"<div>" * 100_000 + b"deep" + b"</div>" * 100_000
    document = env["upload"]("deep.eml", eml_html(html), "message/rfc822")
    # The route also reads the whole body for the content view (linear, ~1 s of CPU on CI hardware), so only the
    # status is checked here; the guard itself is timed on its own below.
    response = rendered(env, document)
    assert response.status_code == 422 and "too large" in response.json()["detail"]
    from backend.app.services.document_render_service import _check_depth

    started = time.process_time()
    with pytest.raises(render.RenderTooLarge):
        _check_depth("<div>" * 100_000)
    assert time.process_time() - started < 0.5


# --- review round 2: entry names, scanning every non-media entry, the 4 MB / 150k budget, depth by HTMLParser --------
ENTITY = b'<!DOCTYPE w:footnotes [<!ENTITY a "aaaa">]>'
ENTITY_NOTES = ENTITY + f"<w:footnotes {W_NS}>&a;</w:footnotes>".encode()


def _refused(env: dict, name: str, data: bytes, *, says: str = "safely") -> None:  # noqa: F811
    import time

    document = env["stored"](name, data, DOCX)
    # CPU time, not wall clock, so a busy runner cannot fail this; a real regression burns CPU for tens of seconds
    started = time.process_time()
    response = rendered(env, document)
    assert response.status_code == 422, (name, response.status_code, response.text[:200])
    assert says in response.json()["detail"], (name, response.json()["detail"])
    assert time.process_time() - started < 2, name


def test_entry_names_with_dot_segments_backslashes_or_a_leading_slash_are_refused(env: dict) -> None:  # noqa: F811
    # mammoth joins "word" + "/" + "../n.bin" as text, so the entry really is called "word/../n.bin"
    _refused(env, "dotdot.docx", hostile_docx(footnotes=ENTITY_NOTES, notes_target="../n.bin", notes_name="word/../n.bin"))
    _refused(env, "dotslash.docx", hostile_docx(footnotes=ENTITY_NOTES, notes_target="./n.bin", notes_name="word/./n.bin"))
    _refused(env, "backslash.docx", hostile_docx(extra={"word\\notes.xml": b"<a/>"}))
    _refused(env, "leading.docx", hostile_docx(extra={"/word/extra.xml": b"<a/>"}))
    _refused(env, "double.docx", hostile_docx(extra={"word//extra.xml": b"<a/>"}))
    bomb = _repeat(f"<w:footnotes {W_NS}>".encode(), b'<w:footnote w:id="1"/>' * 4, b"</w:footnotes>", 99 * 1024 * 1024)
    _refused(env, "dotdot-bomb.docx", hostile_docx(footnotes=bomb, notes_target="../s.bin", notes_name="word/../s.bin"))


def test_every_non_media_entry_is_scanned_even_when_nothing_names_it(env: dict) -> None:  # noqa: F811
    _refused(env, "custom.docx", hostile_docx(extra={"customXml/item1.dat": ENTITY_NOTES}))
    _refused(env, "utf16-unnamed.docx", hostile_docx(extra={"word/other.bin": ENTITY_NOTES.decode().encode("utf-16")}))
    # media is not XML and is not scanned: a picture still passes
    ok = env["stored"]("pic.docx", hostile_docx(extra={"word/media/image1.png": PNG_1PX}), DOCX)
    assert rendered(env, ok).status_code == 200


def test_the_xml_budget_for_this_route_is_4_mb_and_150k_elements(env: dict) -> None:  # noqa: F811
    head = f"<w:styles {W_NS}>".encode()
    big = _repeat(head, b"<w:style/>" * 8, b"</w:styles>", 5 * 1024 * 1024)  # over 4 MB, under the old 20 MB
    _refused(env, "five-mb.docx", hostile_docx(styles=big), says="too large")
    many = _repeat(head, b"<w:s/>", b"</w:styles>", 200_000 * 6)  # 200k elements, about 1.2 MB
    _refused(env, "elements.docx", hostile_docx(styles=many), says="too large")
    half = 2_500_000  # two parts, each under the cap alone, together over it
    both = hostile_docx(styles=_repeat(head, b"<w:style/>", b"</w:styles>", half),
                        footnotes=_repeat(f"<w:footnotes {W_NS}>".encode(), b"<w:n/>", b"</w:footnotes>", half))
    _refused(env, "together.docx", both, says="too large")


def test_a_doctype_says_unsafe_not_too_large(env: dict) -> None:  # noqa: F811
    _refused(env, "doctype.docx", hostile_docx(footnotes=ENTITY_NOTES), says="safely")


def test_markup_the_browser_would_nest_is_refused_fast_whatever_the_tags_look_like(env: dict) -> None:  # noqa: F811
    import time

    from backend.app.services.document_render_service import _check_depth

    n = 60_000
    cases = {
        "stray-close": b"<div></b>" * n,
        "void-close": b"<div></br>" * n,
        "upper-slash": b"<DIV/>" * n,
        "lt-in-attr": b'<div title="<">' * n,
        "comment-closer": b"<div><!-- </div> -->" * n,
    }
    for name, html in cases.items():
        document = env["upload"](f"{name}.eml", eml_html(html + b"x"), "message/rfc822")
        response = rendered(env, document)
        assert response.status_code == 422 and "too large" in response.json()["detail"], name
        # only the guard is timed: the route's own linear body read is not what this test is about
        started = time.process_time()
        with pytest.raises(render.RenderTooLarge):
            _check_depth(html.decode() + "x")
        assert time.process_time() - started < 0.5, (name, time.process_time() - started)


def test_a_normal_html_email_is_not_caught_by_the_tag_cap(env: dict) -> None:  # noqa: F811
    html = b"<table>" + b"<tr><td>cell</td><td>1</td></tr>" * 2000 + b"</table>"
    document = env["upload"]("big-table.eml", eml_html(html), "message/rfc822")
    assert rendered(env, document).status_code == 200


# --- html_to_text runs once per render --------------------------------------------------------------
def _spy_html_to_text(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    from backend.app.adapters.parsers import email_reader

    calls: list[int] = []
    real = email_reader.html_to_text
    monkeypatch.setattr(email_reader, "html_to_text", lambda html: calls.append(len(html)) or real(html))
    return calls


def test_a_render_converts_the_email_html_once(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    calls = _spy_html_to_text(monkeypatch)
    render._cache.clear()
    html = b"<h2>Your bill</h2><table><tr><td>Usage</td><td>42 therms</td></tr></table>"
    document = env["upload"]("once.eml", eml_html(html), "message/rfc822")
    assert rendered(env, document).status_code == 200
    assert len(calls) == 1  # one HTML body, one conversion (it was two: content view, then the reader again)


def test_the_content_is_the_same_whether_the_email_was_read_before_or_not(env: dict, tmp_path: Path) -> None:  # noqa: F811
    from backend.app.adapters.parsers.email_parser import read_email_file
    from backend.app.services.document_content_service import document_content

    nested = (b"Content-Type: message/rfc822\r\n\r\nFrom: a@x.example\r\nSubject: inner\r\n"
              b"Content-Type: text/html\r\n\r\n<p>inner <b>text</b></p>\r\n")
    cases = {
        "plain": eml_plain(),
        "html": eml_html(b"<h2>Bill</h2><p>Pay <a href='https://p.example'>now</a></p>"),
        "nested": eml_html(b"<p>outer</p>", extra_parts=b"--BOUND\r\n" + nested),
        "malformed": eml_html(b"<div><p>unclosed <b>bold<table><td>x</tr></div></i>&bogus; &#xZZ;"),
        "hostile": eml_html(b"<script>alert(1)</script><img src='http://t.example/p.gif'><a href='javascript:x()'>j</a>"),
    }
    for name, data in cases.items():
        path = tmp_path / f"{name}.eml"
        path.write_bytes(data)
        alone = document_content(path, "message/rfc822")
        assert document_content(path, "message/rfc822", email=read_email_file(path)) == alone, name
        body = rendered(env, env["upload"](f"{name}.eml", data, "message/rfc822")).json()
        assert body["lines"] == len(alone["lines"]) and body["truncated"] == alone["truncated"], name
