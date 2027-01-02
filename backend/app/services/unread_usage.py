"""Usage a document prints beside the usage that was read: the other part of an on-peak and off-peak row, the other site of
a table with a column per site, a second table with the same columns. Nothing is added up or read here: the caller only
says that figures were left out, so a total that is too low is never shown as if it were complete."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

MAX_ROWS = 20_000
_FIGURE = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
_DATE = re.compile(r"\d{1,2}[/.\-]\d{1,2}[/.\-](?P<a>\d{2,4})|(?P<b>\d{4})-\d{1,2}(?:-\d{1,2})?")
_MONTH = re.compile(r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?[ ,\-]+(?:\d{1,2},? )?'?(?P<y>\d{4}|\d{2})", re.I)
_PART = re.compile(r"\b(?:(?:on|off|mid|part|super[- ]?off)[- ]?peak|shoulder|peak)\b", re.I)
# a column or a table of the same unit that is not more use
_NO_FURTHER_USE = re.compile(
    r"\b(?:average|avg|daily|metered|measured|adjusted|corrected|contract(?:ed)?|baseline|normal(?:ized)?|target|plan(?:ned)?|budget|forecast|"
    r"ytd|to date|per|prior|previous|last|history|historical|trend|comparison|summary|total|sub-?total|all|both|sum|gross|net|tier|block|step|"
    r"reading|read|opening|closing|begin(?:ning)?|end(?:ing)?|start|demand|capacity|stock|inventory|balance|remaining|level|limit|"
    r"price|rate|cost|charges?|amount|generated|exported|solar|returned|credit|loss(?:es)?|variance|change|difference|min(?:imum)?|max(?:imum)?|"
    r"estimated|actual|expected|year|supplied|supply|delivery|transport(?:ation)?|distribution)\b|[$\u20ac\u00a3%/]", re.I)
_USE = re.compile(r"\b(?:usage|used|use|consumption|consumed|quantity|qty|billed|delivered|energy|gas|electric(?:ity)?|steam|fuel|purchased|metered)\b", re.I)


@dataclass
class _Table:
    header: Any
    heads: list[str]
    above: str
    lines: list[tuple[Any, dict[int, Any]]] = field(default_factory=list)


def _norm(text: str) -> str:
    return " ".join(text.split()).strip(" :*.").lower()


def _year(row: Any) -> int | None:
    """The year of the first date of a row, or 0 for a date without one; None for a row with no date."""

    for cell in row.cells:
        if (found := _DATE.search(cell.text) or _MONTH.match(cell.text.strip())) is not None:
            text = next(g for g in found.groups() if g)
            return int(text) + (2000 if len(text) == 2 else 0)
    return None


def _figure(text: str) -> float | None:
    found = _FIGURE.fullmatch(text.strip())
    return float(found.group(0).replace(",", "")) if found else None


def _tables(rows: Sequence[Any], assign: Callable[[Any, Sequence[Any]], dict[int, Any]], unit: Callable[[str], str | None]) -> list[_Table]:
    out: list[_Table] = []
    last = None
    for at, row in enumerate(rows):
        filled = [c for c in row.cells if c.text.strip()]
        if last is not None and (row.sheet != last.sheet or row.page != last.page):
            last = None
        if row.hidden or len(filled) < 2:
            last = last if row.hidden else None
            continue
        if not any(re.search(r"\d", c.text) for c in filled):
            bare = all(unit(c.text) and not _name_of(c.text, unit) for c in filled)
            if bare and last is not None and not out[-1].lines:  # the units of the headings right above
                for n, cell in assign(row, last.cells).items():
                    out[-1].heads[n] += f" {cell.text}"
                continue
            above = rows[at - 1] if at else None
            title = above.text if above is not None and len(above.cells) == 1 and above.sheet == row.sheet else ""
            out.append(_Table(row, [c.text for c in row.cells], title))
            last = row
        elif last is not None and _year(row) is not None:
            out[-1].lines.append((row, assign(row, last.cells)))
    return [t for t in out if t.lines]


def _name_of(head: str, unit: Callable[[str], str | None]) -> str:
    """What a heading says beside its unit and the words of use: "north depot" of "North Depot (therms)"."""

    words = [w for w in re.findall(r"[a-z0-9&'\-]+", head.lower()) if not unit(w)]
    return " ".join(_USE.sub(" ", " ".join(words)).split())


def unread(rows: Sequence[Any], read: Sequence[float], unit: Callable[[str], str | None], not_usage: Callable[[str], bool],
           assign: Callable[[Any, Sequence[Any]], dict[int, Any]]) -> list[str]:
    """Each figure of use ("South Depot (therms) (900)") that stands beside those in ``read``, and is none of them."""

    if not read or len(rows) > MAX_ROWS:
        return []
    near = lambda a, b: abs(a - b) <= 0.005 * max(abs(b), 1e-9)  # noqa: E731
    known = lambda figure: any(near(figure, r) for r in read)  # noqa: E731
    found: list[str] = []
    tables = _tables(rows, assign, unit)
    usage: list[tuple[_Table, int, str, list[float]]] = []
    for table in tables:
        columns = {n: str(unit(h)) for n, h in enumerate(table.heads) if unit(h) and not not_usage(_norm(h)) and not _NO_FURTHER_USE.search(h)}
        names = {n: _name_of(table.heads[n], unit) for n in columns}
        for _row, cells in table.lines:
            figures = {n: f for n in columns if n in cells and (f := _figure(cells[n].text)) is not None}
            every = [f for c in cells.values() if (f := _figure(c.text)) is not None]
            mine = [n for n, f in figures.items() if known(f)]
            total = sum(figures.values())
            if not mine or len(figures) < 2 or any(near(total, f) for f in (*every, *read)):
                continue  # one column, or a total of them is printed or was read
            counted = Counter(round(f, 6) for f in read)
            for n, figure in figures.items():
                beside = [m for m in mine if m != n and columns[m] == columns[n]
                          and names[m] and names[n] and names[m] != names[n] and bool(_PART.search(names[m])) == bool(_PART.search(names[n]))]
                if beside and not known(figure) and counted[round(figure, 6)] == 0:
                    found.append(f"{' '.join(table.heads[n].split())} ({cells[n].text.strip()})")
        if len(columns) == 1:
            (column, of), = columns.items()
            usage.append((table, column, of, [f for _, cells in table.lines
                                              if column in cells and (f := _figure(cells[column].text)) is not None]))
    for table, column, of, figures in usage:
        if not figures or any(known(f) for f in figures) or known(sum(figures)) or near(sum(figures), sum(read)) \
                or _NO_FURTHER_USE.search(table.above) or _PART.search(table.above):
            continue
        rest = [_norm(h) for n, h in enumerate(table.heads) if n != column]
        alike = [t for t, c, u, theirs in usage if t is not table and u == of and any(known(f) for f in theirs)
                 and rest == [_norm(h) for n, h in enumerate(t.heads) if n != c]]
        years = {y for t in alike for row, _ in t.lines if (y := _year(row))}
        if alike and any(not years or (_year(row) or 0) >= min(years) for row, _ in table.lines):
            found += [f"{row.cells[0].text.strip()} ({cells[column].text.strip()})" for row, cells in table.lines if column in cells]
    return found + _in_lines(rows, known, unit, not_usage)


_LINE = re.compile(rf"(?P<label>[a-z][a-z '\-]*?)\s*(?:\([^)\d]*\))?\s*[:=]?\s*(?P<n>{_FIGURE.pattern})\s*(?P<unit>[a-z]+)?\.?", re.I)


def _in_lines(rows: Sequence[Any], known: Callable[[float], bool], unit: Callable[[str], str | None],
              not_usage: Callable[[str], bool]) -> list[str]:
    """"Usage: 1,250 therms | Usage: 900 therms" on one row: two sites side by side, one of them read."""

    found: list[str] = []
    for row in rows:
        if row.hidden or len(row.cells) < 2:
            continue
        said: dict[tuple[str, str], list[tuple[float, str]]] = {}
        for cell in row.cells:
            line = _LINE.fullmatch(cell.text.strip())
            of = unit(cell.text) if line is not None else None
            if line is None or not of or not _USE.search(line.group("label")) or not_usage(_norm(line.group("label"))):
                continue
            said.setdefault((_norm(line.group("label")), of), []).append((float(line.group("n").replace(",", "")), cell.text.strip()))
        for figures in said.values():
            left = [text for figure, text in figures if not known(figure)]
            if left and len(left) < len(figures):
                found += left
    return found
