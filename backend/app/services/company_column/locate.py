"""One locate run: the engagement's stationary lines, the workbook's cells, the rules, then Sustentra's AI for what
the rules left empty (``docs/company-column.md`` section 2). Synchronous and free of the database: the caller passes
the recalculation's lines and Setup's facilities, and stores the result (``column.located_record``)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services.company_column import grid as grids
from backend.app.services.company_column import rules, scaled
from backend.app.services.company_column import values as cv
from backend.app.services.company_column.ai import AiLocator
from backend.app.services.company_column.periods import Span
from backend.app.services.company_column.values import Located

STATIONARY = "stationary"  # the recalculation line's ``counts_toward``


class UnreadableWorkbook(Exception):
    """The file cannot be read as a workbook (damaged, protected, or not one)."""


def line_refs(calculation_lines: Iterable[Mapping[str, Any]], facilities: Sequence[Mapping[str, Any]]
              ) -> list[rules.LineRef]:
    """The recalculation's stationary lines as the locator sees them: key, facility names, fuel and unit."""

    out: list[rules.LineRef] = []
    for line in calculation_lines:
        key = line.get("key")
        if not key or line.get("counts_toward") != STATIONARY:
            continue
        anchor = str(line.get("facility_id") or "")
        facility = next((f for f in facilities if str(f.get("facilityId") or "") == anchor
                         or f"name-{_slug(f.get('name'))}" == anchor), None)
        names = [str(line.get("label") or "")]
        if facility is not None:
            names += [str(facility.get("facilityId") or ""), str(facility.get("name") or "")]
            names += [str(code) for code in facility.get("codes") or [] if isinstance(code, str)]
        elif anchor and not anchor.startswith("name-"):
            names.append(anchor)
        unit_text = str((((line.get("step1") or {}).get("total") or {}).get("unit")) or "")
        unit = fuel_units.canonical_unit(unit_text) or fuel_units.find_unit(unit_text) if unit_text else None
        out.append(rules.LineRef(str(key), anchor or str(line.get("label") or key),
                                 tuple(dict.fromkeys(n for n in names if n.strip())),
                                 str(line.get("level2") or line.get("level2_key") or ""), unit))
    return out


def _slug(text: Any) -> str:
    from backend.app.services.calculation_lines import slug

    return slug(text)


def parse_workbook(path: Path, document_id: str, mime_type: str | None) -> grids.Grid:
    """The workbook's cells, read by the same parser the pipeline uses (nothing is kept). ``UnreadableWorkbook`` when it
    cannot be opened: the parser answers that as a failed read with no cells, which is not a workbook without values."""

    from backend.app.services.parser_service import ParserService

    output = ParserService().parse_document(path, document_id, "company-column", mime_type=mime_type)
    if output.get("status") == "failed":
        raise UnreadableWorkbook("The workbook could not be opened.")
    return grids.from_parser_output(output)


def locate(grid: grids.Grid, lines: Sequence[rules.LineRef], *, ai: AiLocator | None = None,
           org_id: str | None = None, engagement_id: str | None = None, document_id: str | None = None,
           year: int | None = None, reporting: Span | None = None, client: str = "",
           facilities: Sequence[str] | None = None) -> Located:
    """The rules, then (when ``ai`` is given and allowed) Sustentra's AI for what they left empty. ``year``: the
    reporting year (sheets of other years are not read for lines). ``reporting``: the reporting period.
    ``client``: the company's name."""

    located = rules.locate(grid, lines, year, reporting, client, facilities)
    if ai is None:
        located.ai = "off"
    else:
        ai.fill(grid, lines, located, org_id=org_id, engagement_id=engagement_id, document_id=document_id)
        for line in located.lines.values():  # the AI's records hold the rules' total to their tab, and the reverse
            for value_id in cv.totals_off_the_records_tab({k: (v.sheet, v.value) for k, v in line.found.items()}):
                del line.found[value_id]
    marked = scaled.Marked(grid)
    located.scaled_at = marked.scaled_at
    for line in located.lines.values():  # last, so a dropped value is not asked of the AI again
        scaled.without_scaled_units(grid, line.found, marked)
        cv.drop_uncertain_units(line.found)
    whole = dict(located.engagement.found)
    scaled.without_scaled_units(grid, whole, marked)
    for value_id, item in whole.items():
        if item.unit is None and located.engagement.found[value_id].unit:
            del located.engagement.found[value_id]
    return located
