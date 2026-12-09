"""Turn the Halvorsen answer key workbook into ``answer_key.json`` (the file the test reads).

    python backend/tests/fixtures/halvorsen_fy2025/build_answer_key.py /path/to/ANSWER_KEY.xlsx

The workbook is NOT checked in (it is the answer to the test: keep it out of anything uploaded to the app). This
script copies its two sheets, "Answer Key" (one row per file) and "Detail" (one row per bill / month / truck / gas),
verbatim: same columns, dates as ISO text, no interpretation. How the rows become expectations is in
``test_halvorsen_e2e.py``. Needs openpyxl (already in the dev requirements).
"""

from __future__ import annotations

import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import openpyxl

OUT = Path(__file__).with_name("answer_key.json")
FOOTER = "SAMPLE – FICTIONAL"


def cell(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    return value


def rows(sheet: Any) -> list[dict[str, Any]]:
    table = list(sheet.iter_rows(values_only=True))
    header = [str(h).strip().lower().replace(" / ", "_").replace(" ", "_") for h in table[0]]
    out = []
    for raw in table[1:]:
        if not any(v is not None for v in raw) or raw[0] == FOOTER:
            continue
        out.append({h: cell(v) for h, v in zip(header, raw, strict=True)})
    return out


def main(path: str) -> None:
    book = openpyxl.load_workbook(path, data_only=True)
    key = {"answer_key": rows(book["Answer Key"]), "detail": rows(book["Detail"])}
    OUT.write_text(json.dumps(key, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{OUT}: {len(key['answer_key'])} files, {len(key['detail'])} detail rows")


if __name__ == "__main__":
    main(sys.argv[1])
