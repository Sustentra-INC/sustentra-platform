"""Workbooks built in the tests instead of committed: a utility export of any length, and hostile shapes.

``usage_workbook`` writes a 12-column, utility-export-shaped sheet (accounts, meters, dates, kWh, cost, notes),
the same bytes of cell data every time for the same row count: 20,000 rows is about 1.4 MiB on disk.
"""

from __future__ import annotations

import datetime as dt
import random
import zipfile
from pathlib import Path

from backend.tests.adapters.parsers._ooxml_builder import MAIN_NS, REL_NS, WORKBOOK_TYPE

USAGE_HEADER = ["Account", "Meter", "Site", "Address", "Start", "End", "Days", "kWh", "Demand kW", "Rate",
                "Cost USD", "Notes"]


def usage_workbook(path: Path, rows: int) -> Path:
    from openpyxl import Workbook

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Usage")
    sheet.append(USAGE_HEADER)
    rnd = random.Random(7)
    first = dt.date(2023, 1, 1)
    for i in range(rows):
        start = first + dt.timedelta(days=i % 365)
        sheet.append([f"AC-{100000 + i % 5000}", f"M{rnd.randint(10**6, 10**7)}", f"Site {i % 300}",
                      f"{i % 9000} Main St, Springfield", start, start + dt.timedelta(days=30), 30,
                      round(rnd.uniform(100, 90000), 2), round(rnd.uniform(5, 900), 1), "E-19",
                      round(rnd.uniform(10, 20000), 2), "estimated" if i % 7 == 0 else "actual"])
    workbook.save(path)
    return path


def raw_workbook(path: Path, sheets: list[str], *, dimension: str | None = None) -> Path:
    """An .xlsx whose worksheets are the given ``<sheetData>``-and-after XML bodies, written as is (inline strings
    and numbers only, so no shared strings or styles are needed)."""

    types = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
             '<Default Extension="xml" ContentType="application/xml"/>',
             f'<Override PartName="/xl/workbook.xml" ContentType="{WORKBOOK_TYPE}"/>']
    entries = []
    rels = []
    for index in range(1, len(sheets) + 1):
        types.append(f'<Override PartName="/xl/worksheets/sheet{index}.xml" '
                     'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
        entries.append(f'<sheet name="S{index}" sheetId="{index}" r:id="rId{index}"/>')
        rels.append(f'<Relationship Id="rId{index}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                    f'relationships/worksheet" Target="worksheets/sheet{index}.xml"/>')
    types.append("</Types>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "".join(types))
        archive.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.'
                         'openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.'
                         'openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
                         'Target="xl/workbook.xml"/></Relationships>')
        archive.writestr("xl/workbook.xml", f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{MAIN_NS}" '
                         f'xmlns:r="{REL_NS}"><sheets>{"".join(entries)}</sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships '
                         'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         f'{"".join(rels)}</Relationships>')
        head = f'<dimension ref="{dimension}"/>' if dimension else ""
        for index, body in enumerate(sheets, start=1):
            archive.writestr(f"xl/worksheets/sheet{index}.xml",
                             f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{MAIN_NS}">{head}{body}'
                             "</worksheet>")
    return path
