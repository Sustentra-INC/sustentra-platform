"""B-9: Word and email files in their original layout, as safe HTML.

``render_document`` turns a ``.docx`` (mammoth) or an ``.eml`` (its HTML body, else its text) into HTML that is
sanitized with nh3 (no scripts, no styles, no remote fetches: an image shows only when the file itself carries it,
as a ``data:`` image of a few types and sizes; a link is http, https or mailto and nothing else), together with a
map from the line references the values carry (the same numbered lines ``GET /documents/{id}/content`` gives) to
the element and the text range that holds them, so the page can outline a value.

No system dependency: no LibreOffice, no browser. The file is first read through the same bounded readers as the
content view (zip budgets, DOCTYPE refusal, size caps), then every XML part of a Word file is checked for a DOCTYPE
before mammoth opens it. Nothing here runs an AI call or changes a value.

The map: every element that holds a line of text (a paragraph, a heading, a list item, a table row, a cell...) gets
``data-b="<n>"`` (0-based, document order). ``line_map`` entries are ``{"line": n, "block": k, "start": s, "end": e}``:
line ``n`` (1-based, the position among the non-empty lines of the content view) sits in block ``k``, at the
characters ``start`` to ``end`` of that element's ``textContent`` (UTF-16 units, as JavaScript counts them). A
table row is one line (its cells joined), so it is one block covering the whole row. A line the layout cannot be
matched to (a Word header or footer, text a converter reshaped) has ``"block": null`` and a ``reason``.
"""

from __future__ import annotations

import base64
import html as html_lib
import re
import threading
import zipfile
from collections import OrderedDict
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import mammoth
import nh3

from backend.app.adapters.parsers.docx_parser import DocxError, docx_parts
from backend.app.adapters.parsers.email_parser import read_email_file
from backend.app.adapters.parsers.zip_budget import ArchiveMalformed, ArchiveTooLarge, ArchiveUnsafe, scan_part
from backend.app.adapters.parsers.email_reader import EmailError, EmailPackage
from backend.app.services.parser_service import ParserService
from backend.app.services.document_content_service import (
    UnreadableContent,
    UnsupportedContent,
    document_content,
)

MAX_HTML_CHARS = 4_000_000  # the sanitized HTML of one file; more is refused, never cut (a cut tree is not safe)
MAX_BLOCKS = 100_000
MAX_NODES = 400_000
MAX_DEPTH = 200
MAX_IMAGE_BYTES = 1_000_000  # one inline image
MAX_IMAGES_TOTAL = 8_000_000  # all inline images of one file
MAX_XML_PARTS = 2_000  # entries of a Word package
MAX_XML_BYTES = 4 * 1024 * 1024  # all XML of one Word package, unpacked (mammoth holds the tree: ~2 s, 35 MB per MB)
MAX_XML_ELEMENTS = 150_000  # all XML of one Word package
MAX_START_TAGS = 50_000  # tags of one body, counted before the sanitizer sees it
MATCH_WINDOW = 200  # blocks looked at for a line, from where the last line was found
CACHE_ENTRIES = 16

_IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif")
_DATA_IMAGE = re.compile(r"^data:image/(?:png|jpeg|gif);base64,[A-Za-z0-9+/]+={0,2}$")
_BLOCK_TAGS = frozenset({"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "td", "th", "div", "blockquote", "dt",
                         "dd", "caption"})
_VOID = frozenset({"br", "hr", "img", "col", "wbr", "area", "input", "meta", "link", "base", "source", "track",
                   "embed", "param"})

_TAGS = {"a", "abbr", "b", "blockquote", "br", "caption", "col", "colgroup", "dd", "div", "dl", "dt", "em",
         "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "img", "li", "ol", "p", "s", "small", "span", "strong",
         "sub", "sup", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul"}
# Tags whose content goes with them (nh3 would otherwise keep the text of a stripped tag).
_DROP_WITH_CONTENT = {"script", "style", "iframe", "frame", "frameset", "object", "embed", "applet", "noscript",
                      "template", "svg", "math", "head", "title", "textarea", "select", "option", "xmp", "noembed",
                      "noframes", "audio", "video", "canvas", "form", "button", "meta", "link", "base"}
_ATTRS = {"a": {"href", "title"}, "img": {"src", "alt", "title"}, "td": {"colspan", "rowspan"},
          "th": {"colspan", "rowspan"}, "col": {"span"}, "colgroup": {"span"}, "ol": {"start"}}
_ANNOTATED_ATTRS = {**{tag: {*attrs, "data-b"} for tag, attrs in _ATTRS.items()},
                    **{tag: {"data-b"} for tag in _BLOCK_TAGS if tag not in _ATTRS}}


class RenderTooLarge(UnreadableContent):
    """The file is fine but its layout would be too large to show (422)."""


# --- the sanitizer ---------------------------------------------------------------------------------
def _attribute_filter(images: dict[str, str]) -> Any:
    def keep(tag: str, name: str, value: str) -> str | None:
        if name == "href":
            clean = value.strip()
            return clean if clean.lower().startswith(("http://", "https://", "mailto:")) else None
        if name == "src":  # only an image the file itself carries
            clean = value.strip()
            if clean.lower().startswith("cid:"):
                clean = images.get(clean[4:].strip("<> ").lower(), "")
            return clean if len(clean) <= MAX_IMAGE_BYTES * 4 // 3 + 64 and _DATA_IMAGE.match(clean) else None
        if name in ("colspan", "rowspan", "span", "start"):
            return value if value.isdigit() and len(value) <= 4 else None
        return value[:500]
    return keep


def _cleaner(images: dict[str, str], *, annotated: bool) -> nh3.Cleaner:
    return nh3.Cleaner(
        tags=_TAGS, clean_content_tags=_DROP_WITH_CONTENT, attributes=_ANNOTATED_ATTRS if annotated else _ATTRS,
        attribute_filter=_attribute_filter(images), url_schemes={"http", "https", "mailto", "data", "cid"},  # the filter keeps only what is safe
        url_relative="deny", strip_comments=True, link_rel="noopener noreferrer")


def sanitize(html: str, images: dict[str, str] | None = None) -> str:
    """HTML with only the tags and attributes above; see the module notes."""

    return _cleaner(images or {}, annotated=False).clean(html)


# --- the tree: blocks and their text ---------------------------------------------------------------
class _Node:
    __slots__ = ("tag", "attrs", "children", "block")

    def __init__(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tag = tag
        self.attrs = attrs
        self.children: list[_Node | str] = []
        self.block: int | None = None


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#root", [])
        self.stack = [self.root]
        self.nodes = 0

    def _open(self, tag: str, attrs: list[tuple[str, str | None]]) -> _Node:
        self.nodes += 1
        if self.nodes > MAX_NODES or len(self.stack) > MAX_DEPTH:
            raise RenderTooLarge("This document is too large to show in its original layout. Use the lines view.")
        node = _Node(tag, attrs)
        self.stack[-1].children.append(node)
        return node

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = self._open(tag, attrs)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._open(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        for depth in range(len(self.stack) - 1, 0, -1):
            if self.stack[depth].tag == tag:
                del self.stack[depth:]
                return

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)


def _text(node: _Node) -> str:
    parts: list[str] = []
    stack: list[_Node | str] = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            parts.append(item)
        else:
            stack.extend(reversed(item.children))
    return "".join(parts)


def _has_block_inside(node: _Node) -> bool:
    stack = list(node.children)
    while stack:
        item = stack.pop()
        if isinstance(item, _Node):
            if item.tag in _BLOCK_TAGS:
                return True
            stack.extend(item.children)
    return False


def _number_blocks(root: _Node) -> list[_Node]:
    """The elements that hold a line, in document order: every table row, and every block element with no block
    element inside it (a paragraph, a heading, a list item, a cell with text directly in it)."""

    blocks: list[_Node] = []
    stack: list[_Node] = [root]
    while stack:
        node = stack.pop()
        if node.tag in _BLOCK_TAGS and (node.tag == "tr" or not _has_block_inside(node)):
            if len(blocks) >= MAX_BLOCKS:
                raise RenderTooLarge("This document is too large to show in its original layout. Use the lines view.")
            node.block = len(blocks)
            blocks.append(node)
        stack.extend(reversed([c for c in node.children if isinstance(c, _Node)]))
    return blocks


def _serialize(root: _Node) -> str:
    out: list[str] = []
    stack: list[Any] = [("node", root)]
    while stack:
        kind, item = stack.pop()
        if kind == "close":
            out.append(f"</{item}>")
        elif isinstance(item, str):
            out.append(html_lib.escape(item, quote=False))
        elif item.tag == "#root":
            stack.extend(("node", child) for child in reversed(item.children))
        else:
            attrs = "".join(f' {name}="{html_lib.escape(value or "", quote=True)}"' for name, value in item.attrs)
            if item.block is not None:
                attrs += f' data-b="{item.block}"'
            out.append(f"<{item.tag}{attrs}>")
            if item.tag not in _VOID:
                stack.append(("close", item.tag))
                stack.extend(("node", child) if isinstance(child, _Node) else ("text", child)
                             for child in reversed(item.children))
    return "".join(out)


# --- from lines to elements ------------------------------------------------------------------------
def _squeezed(text: str) -> str:
    return "".join(ch for ch in text if not ch.isspace())


def _utf16(text: str, index: int) -> int:
    prefix = text[:index]
    return len(prefix) if prefix.isascii() else len(prefix.encode("utf-16-le")) // 2


def map_lines(lines: list[str], block_texts: list[str], skip: dict[int, str] | None = None) -> list[dict[str, Any]]:
    """Where each line (1-based) sits among the blocks, reading both in order. Whitespace is ignored on both sides.
    A line starts where the last one ended, in the same block (a block holds several lines when it has line breaks)
    or in one of the next ``MATCH_WINDOW`` blocks: first a block that starts with the line, else one that contains it
    (lines of 4 characters or more). A line that is found nowhere is left unmapped and does not move the position."""

    skip = skip or {}
    squeezed = [_squeezed(t) for t in block_texts]
    entries: list[dict[str, Any]] = []
    block, offset = 0, 0
    for number, line in enumerate(lines, start=1):
        if number in skip:
            entries.append({"line": number, "block": None, "reason": skip[number]})
            continue
        wanted = _squeezed(line)
        found: tuple[int, int] | None = None
        if wanted:
            window = range(block, min(len(squeezed), block + MATCH_WINDOW))
            for j in window:
                if squeezed[j].startswith(wanted, offset if j == block else 0):
                    found = (j, offset if j == block else 0)
                    break
            if found is None and len(wanted) >= 4:
                for j in window:
                    at = squeezed[j].find(wanted, offset if j == block else 0)
                    if at >= 0:
                        found = (j, at)
                        break
        if found is None:
            entries.append({"line": number, "block": None, "reason": "not_found"})
            continue
        j, at = found
        kept = [i for i, ch in enumerate(block_texts[j]) if not ch.isspace()]
        first, last = kept[at], kept[at + len(wanted) - 1] + 1
        entries.append({"line": number, "block": j, "start": _utf16(block_texts[j], first),
                        "end": _utf16(block_texts[j], last)})
        block, offset = j, at + len(wanted)
    return entries


def _annotate(clean_html: str) -> tuple[str, list[str]]:
    """The sanitized HTML with ``data-b`` on every block, and the text of each block."""

    if len(clean_html) > MAX_HTML_CHARS:
        raise RenderTooLarge("This document is too large to show in its original layout. Use the lines view.")
    tree = _Tree()
    tree.feed(clean_html)
    tree.close()
    blocks = _number_blocks(tree.root)
    marked = _cleaner({}, annotated=True).clean(_serialize(tree.root))
    return marked, [_text(node) for node in blocks]


# --- Word ------------------------------------------------------------------------------------------
class _Counted:
    """A part's bytes as they are inflated, counted against the package's XML budget, so a header that
    understates a part's size cannot get past it."""

    def __init__(self, stream: Any, used: list[int]) -> None:
        self.stream, self.used = stream, used

    def read(self, size: int = -1) -> bytes:
        data: bytes = self.stream.read(size)
        self.used[0] += len(data)
        if self.used[0] > MAX_XML_BYTES:
            raise ArchiveTooLarge("The Word document's XML is too large to show in its original layout.")
        return data


_XML_PART_TYPES = ("/officedocument", "/styles", "/numbering", "/footnotes", "/endnotes", "/comments")
_XML_HEAD_SKIP = b"\xef\xbb\xbf\xff\xfe\xfe\xff \t\r\n\x00"


def _clean_name(name: str) -> bool:
    """A zip entry name as a real Word file writes it: no backslash, no leading slash, no ``.`` or ``..`` or empty
    segment (mammoth joins paths as text, so ``word/../s.bin`` is an entry of its own that no normalizing check finds)."""

    if not name or "\\" in name or name.startswith("/") or any(ord(ch) < 32 for ch in name):
        return False
    segments = name.split("/")
    if segments[-1] == "":  # a directory entry
        segments = segments[:-1]
    return all(segment not in ("", ".", "..") for segment in segments)


def _referenced_parts(archive: zipfile.ZipFile, used: list[int], elements: list[int]) -> set[str]:
    """Parts that a relationship names as one mammoth reads as XML (the document, styles, numbering, notes), whatever
    their file name, in the two spellings a reader may look them up by (joined as text, and normalized)."""

    import posixpath
    from xml.etree import ElementTree

    found: set[str] = set()
    for info in archive.infolist():
        if not info.filename.lower().endswith(".rels"):
            continue
        with archive.open(info) as stream:
            elements[0] += scan_part(_Counted(stream, used), max_elements=MAX_XML_ELEMENTS - elements[0], strict=True)
        with archive.open(info) as stream:
            root = ElementTree.fromstring(stream.read(MAX_XML_BYTES))
        base = posixpath.dirname(posixpath.dirname(info.filename))
        for rel in root:
            kind = str(rel.get("Type", "")).lower()
            target = str(rel.get("Target", ""))
            if rel.get("TargetMode") != "External" and kind.endswith(_XML_PART_TYPES) and target:
                joined = target.lstrip("/") if target.startswith("/") else (f"{base}/{target}" if base else target)
                found.update({joined, posixpath.normpath(joined)})
    return found


def _looks_like_xml(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bool:
    with archive.open(info) as stream:
        head = stream.read(64)
    return head.lstrip(_XML_HEAD_SKIP).startswith(b"<")


def _check_xml_parts(path: Path) -> None:
    """mammoth opens XML parts the text reader does not (styles, numbering, notes, custom XML...), by names the
    package chooses. Before it runs: an entry name that is not a plain relative path is refused; then every entry that
    is not media (by name ``.xml`` / ``.rels``, named by a relationship, or whose bytes start like XML) is streamed
    through the readers' expat check (``scan_part`` strict: well-formed, no DOCTYPE in any encoding or position, no
    token expat would buffer whole). All of it together is capped at ``MAX_XML_BYTES`` unpacked (counted as it
    inflates) and ``MAX_XML_ELEMENTS`` elements: this route holds the whole tree in memory."""

    used, elements = [0], [0]
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_XML_PARTS:
                raise UnreadableContent("The Word document has too many parts to show in its original layout.")
            if not all(_clean_name(info.filename) for info in infos):
                raise UnreadableContent("The Word document contains content that can't be shown safely.")
            named = _referenced_parts(archive, used, elements)
            for info in infos:
                lowered = info.filename.lower()
                if info.is_dir() or lowered.endswith(".rels"):
                    continue  # (relationship parts were scanned above)
                if (lowered.endswith(".xml") or info.filename in named
                        or (not lowered.startswith("word/media/") and _looks_like_xml(archive, info))):
                    with archive.open(info) as stream:
                        elements[0] += scan_part(_Counted(stream, used), max_elements=MAX_XML_ELEMENTS - elements[0],
                                                 strict=True)
    except zipfile.BadZipFile as exc:
        raise UnreadableContent("The file is not a valid .docx (it could not be opened).") from exc
    except (ArchiveUnsafe, ArchiveMalformed) as exc:  # before ArchiveTooLarge, whose subclasses they are
        raise UnreadableContent("The Word document contains content that can't be shown safely.") from exc
    except ArchiveTooLarge as exc:
        raise UnreadableContent("This Word document is too large to show in its original layout.") from exc
    except UnreadableContent:
        raise
    except Exception as exc:  # noqa: BLE001 - a damaged relationship file or part
        raise UnreadableContent("The Word document could not be shown in its original layout.") from exc


class _DepthCount(HTMLParser):
    """Nesting and size of markup counted the way ``_Tree`` reads it (and so the way a browser does): a closing tag
    closes only a tag that is open, ``<div/>`` still opens, comments and quoted ``<`` are not tags. Stops at the first
    limit, so a hostile body costs a few milliseconds, not the sanitizer's quadratic pass."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.open: dict[str, int] = {}
        self.starts = 0

    def _start(self, tag: str, *, void: bool) -> None:
        self.starts += 1
        if self.starts > MAX_START_TAGS:
            raise RenderTooLarge("This document is too large to show in its original layout. Use the lines view.")
        if not void:
            self.stack.append(tag)
            self.open[tag] = self.open.get(tag, 0) + 1
            if len(self.stack) > MAX_DEPTH:
                raise RenderTooLarge("This document is too large to show in its original layout. Use the lines view.")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, void=tag in _VOID)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, void=tag in _VOID)

    def handle_endtag(self, tag: str) -> None:
        if self.open.get(tag):
            while self.stack:
                top = self.stack.pop()
                self.open[top] -= 1
                if top == tag:
                    break


def _check_depth(html: str) -> None:
    """Refuse markup nested deeper than ``MAX_DEPTH`` or with more than ``MAX_START_TAGS`` tags, before sanitizing."""

    if len(html) > MAX_HTML_CHARS * 4:
        raise RenderTooLarge("This document is too large to show in its original layout. Use the lines view.")
    counter = _DepthCount()
    counter.feed(html)
    counter.close()


def _convert_image(image: Any) -> dict[str, str]:
    """An image of the Word file as a ``data:`` image of a known type and size, else no source (nothing is fetched)."""

    kind = str(getattr(image, "content_type", "") or "").lower()
    if kind not in _IMAGE_TYPES:
        return {}
    with image.open() as stream:
        data = stream.read(MAX_IMAGE_BYTES + 1)
    if not data or len(data) > MAX_IMAGE_BYTES:
        return {}
    return {"src": f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}"}


def _docx_html(path: Path) -> str:
    _check_xml_parts(path)
    try:
        with path.open("rb") as stream:
            # Never open a file or URL the package points at (a linked image): only what the package itself carries.
            result = mammoth.convert_to_html(stream, convert_image=mammoth.images.img_element(_convert_image),
                                             external_file_access=False)
    except UnreadableContent:
        raise
    except Exception as exc:  # noqa: BLE001 - a damaged or hostile package mammoth trips over
        raise UnreadableContent("The Word document could not be shown in its original layout.") from exc
    return str(result.value)


def _docx_skips(path: Path) -> dict[int, str]:
    """Line numbers of the Word header and footer lines: they are in the content view's lines, not in the layout."""

    header, body, footer = docx_parts(path)

    def count(lines: list[str]) -> int:
        return sum(1 for line in "\n".join(lines).splitlines() if line.strip())

    first, last = count(header), count(header) + count(body)
    skip = {n: "header_or_footer" for n in range(1, first + 1)}
    skip.update({n: "header_or_footer" for n in range(last + 1, last + count(footer) + 1)})
    return skip


# --- email -----------------------------------------------------------------------------------------
def _esc(value: str) -> str:
    return html_lib.escape(value, quote=False)


def _email_images(package: EmailPackage, out: dict[str, str], used: list[int]) -> None:
    for part in package.attachments:
        key = (part.content_id or "").strip("<> ").lower()
        kind = (part.content_type or "").lower()
        if (part.inline and key and kind in _IMAGE_TYPES and 0 < len(part.data) <= MAX_IMAGE_BYTES
                and used[0] + len(part.data) <= MAX_IMAGES_TOTAL):
            used[0] += len(part.data)
            out[key] = f"data:{kind};base64,{base64.b64encode(part.data).decode('ascii')}"
    for nested in package.nested:
        _email_images(nested, out, used)


def _email_html(package: EmailPackage, heading: str | None = None) -> str:
    """The message the way the lines of the content view list it: its headers, its text, its attachments' names, then
    each forwarded message the same way. The message text is the sender's HTML when it had one (sanitized with the
    rest), else its text line by line."""

    out: list[str] = []
    if heading:
        out.append(f"<p><strong>{_esc(heading)}</strong></p>")
    for label, value in (("From", package.sender), ("To", package.to), ("Cc", package.cc), ("Sent", package.sent_at),
                         ("Subject", package.subject)):
        if value:
            out.append(f"<p><strong>{label}:</strong> {_esc(value)}</p>")
    if package.body_source == "html" and package.body_html.strip():
        out.append(f"<div>{package.body_html}</div>")
    else:
        out.extend(f"<p>{_esc(line)}</p>" for line in package.body_text.splitlines() if line.strip())
    listed = [part.name for part in package.attachments if not part.inline]
    if listed:
        out.append(f"<p>Attachments: {_esc(', '.join(listed))}</p>")
    for nested in package.nested:
        out.append(_email_html(nested, "Forwarded message"))
    return "".join(out)


# --- the entry point and its cache -----------------------------------------------------------------
_cache: OrderedDict[tuple[str, int, int], dict[str, Any]] = OrderedDict()
_cache_lock = threading.Lock()


def render_document(path: Path, mime_type: str | None = None) -> dict[str, Any]:
    """``{"kind": "html", "format": "docx"|"eml", "html", "blocks", "lines", "truncated", "line_map"}`` for a Word or
    email file. Raises ``UnsupportedContent`` (not a Word or email file: 415) and ``UnreadableContent`` (422, also
    ``RenderTooLarge``). Results are kept in a small cache keyed by the stored file's path, size and time."""

    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    result = _render(path, mime_type)
    with _cache_lock:
        _cache[key] = result
        while len(_cache) > CACHE_ENTRIES:
            _cache.popitem(last=False)
    return result


def _render(path: Path, mime_type: str | None) -> dict[str, Any]:
    kind = ParserService.parser_kind(path, mime_type)
    if kind not in ("docx", "email"):
        raise UnsupportedContent("Only Word and email files are shown in their original layout; use the content view.")
    package: EmailPackage | None = None
    if kind == "email":  # read once: the content view and the render share it (html_to_text runs once)
        try:
            package = read_email_file(path)
        except EmailError as exc:
            raise UnreadableContent(exc.message) from exc
    content = document_content(path, mime_type, email=package)  # the bounded readers first: zip budgets, DOCTYPE, size caps
    lines: list[str] = list(content["lines"])
    images: dict[str, str] = {}
    skip: dict[int, str] = {}
    if kind == "docx":
        try:
            skip = _docx_skips(path)
        except DocxError as exc:
            raise UnreadableContent(str(exc)) from exc
        raw = _docx_html(path)
    else:
        assert package is not None
        _email_images(package, images, [0])
        raw = _email_html(package)
    _check_depth(raw)
    marked, texts = _annotate(sanitize(raw, images))
    return {"kind": "html", "format": "docx" if kind == "docx" else "eml", "html": marked, "blocks": len(texts),
            "lines": len(lines), "truncated": bool(content.get("truncated")),
            "line_map": map_lines(lines, texts, skip)}
