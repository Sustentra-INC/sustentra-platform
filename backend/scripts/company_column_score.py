"""Score the company column locator (BE-11c/BE-11m) on Claire's sample workbooks against her answer key. Local only.

The locator (``services/company_column``: rules, then Sustentra's AI with ``--ai``) runs on each sample workbook with
the samples' fictional Setup, in process (no server, no database). Its result is scored against the answer key, read
in place: the key is opened read-only from the path given, never copied, written or kept, and a path inside the
repository is refused. Nothing is written anywhere: the report is printed.

Per key row (a calculation line and one value, or an engagement-wide value), one outcome:

    correct     the value was found in the key's cell (for a list of cells: exactly those cells; for a range: one of
                them); a key row "Not in workbook" is correct when nothing was found
    other copy  found in a cell the key's note names as holding the same value (counted as found, not as correct)
    wrong       found, but in another cell, or found where the key says "Not in workbook"
    missed      not found, where the key names a cell

and, beside those: ``wrong unit`` (found in the right cell, but with a unit other than the one the key or the
workbook states: a share read as 60 for 60 %, an HHV in another per-unit, a mass not in metric tons), ``spurious``
(a value found for an id the key has no row for: a value type the key does not list, or a line it does not cover) and
the key rows skipped (a value name or line the script cannot map), so nothing is silently left out of the count.

    python backend/scripts/company_column_score.py --key "~/Downloads/<answer key>.xlsx"          # rules only
    python backend/scripts/company_column_score.py --key ... --ai --max-usd 2                      # with the AI

The API key (``--ai``): ``ANTHROPIC_API_KEY`` from the environment, else asked with a hidden prompt, handed to the
client through the settings only: never put in the environment, written or echoed. ``--max-usd`` is a hard cap: the
estimate is printed before the first call and a call that could pass the cap is refused before it is made.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.app.services.company_column import locate as locator  # noqa: E402
from backend.app.services.company_column import rules  # noqa: E402
from backend.app.services.company_column.grid import a1, parse_a1  # noqa: E402
from backend.app.services.company_column.values import ENGAGEMENT_KEY, Found, Located  # noqa: E402

FIXTURES = _REPO_ROOT / "backend" / "tests" / "fixtures" / "company_workbooks"
SAMPLES = {"Sample A": FIXTURES / "sample_a_typical.xlsx", "Sample B": FIXTURES / "sample_b_messy.xlsx"}
SETUP = FIXTURES / "example_construction_setup.json"
NOT_IN_WORKBOOK = "not in workbook"
CORRECT, OTHER, WRONG, MISSED = "correct", "other copy", "wrong", "missed"
OUTCOMES = (CORRECT, OTHER, WRONG, MISSED)
_REF = re.compile(r"\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?")
GAS_OF = {"co2": "CO2", "ch4": "CH4", "n2o": "N2O", "co2e": "co2e"}
# the key's value name -> our value id (a "{gas}" is filled from the key's Gas column); "*" ids are lists
VALUES = {"line identity": "identity", "activity records": "activity.record.*", "activity total": "activity.total",
          "unit conversion": "unit_conversion", "heat content (hhv)": "hhv.*", "carbon content": "carbon_content",
          "emission factor": "ef.{gas}", "mass": "mass.{gas}", "mtco2e per gas": "co2e.{gas}",
          "consolidated share": "share", "line total": "total", "gwp": "gwp.{gas}",
          "ef source and edition": "ef_source", "category total": "category.stationary.co2e",
          "category total by gas": "category.stationary.{gas}", "scope 1 total": "scope1.co2e"}


def refuse_inside_repo(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if resolved == _REPO_ROOT or _REPO_ROOT in resolved.parents:
        raise SystemExit(f"refused: the answer key must stay outside the repository ({_REPO_ROOT})")
    if not resolved.is_file():
        raise SystemExit("the answer key path is not a file")
    return resolved


def expand(sheet: str, ref: str) -> list[tuple[str, str]]:
    """``I4:I7`` -> I4, I5, I6, I7 (a range in one column or one row)."""

    ref = ref.replace("$", "")
    if ":" not in ref:
        return [(sheet, ref)]
    start, end = (parse_a1(part) for part in ref.split(":", 1))
    if start is None or end is None:
        return []
    return [(sheet, a1(r, c)) for r in range(min(start[0], end[0]), max(start[0], end[0]) + 1)
            for c in range(min(start[1], end[1]), max(start[1], end[1]) + 1)]


def key_cells(sheet: str, text: str) -> list[tuple[str, str]]:
    """The key's Cell column: "G25", "I4:I7", "C25, E25, A25", "'Jan-24'!D5, 'Feb-24'!D5"."""

    out: list[tuple[str, str]] = []
    for item in (p.strip() for p in str(text or "").split(",")):
        if not item:
            continue
        own, ref = (item.rsplit("!", 1) if "!" in item else (sheet, item))
        out += expand(own.strip().strip("'"), ref.strip())
    return out


def note_cells(sheet: str, note: str, sheets: list[str]) -> list[tuple[str, str]]:
    """Cells the key's note names as other copies: "Copied into S1 Calc C11", "Also in U4:U7 and Organizational
    Boundary C4". A reference right after a sheet name is on that sheet, a bare one on the key's sheet."""

    out: list[tuple[str, str]] = []
    for match in _REF.finditer(note or ""):
        before = note[:match.start()].rstrip()
        named = next((s for s in sorted(sheets, key=len, reverse=True) if before.endswith(s)), None)
        out += expand(named or sheet, match.group(0))
    return out


@dataclass
class KeyRow:
    line: str  # our line key, or ENGAGEMENT_KEY
    name: str  # the key's value name
    value_id: str
    absent: bool
    cells: list[tuple[str, str]]
    others: list[tuple[str, str]]
    expected: str = ""  # the key's expected value as printed ("0.1 MMBtu per therm", "60%")


@dataclass
class Score:
    counts: dict[str, dict[str, int]] = field(default_factory=lambda: defaultdict(lambda: dict.fromkeys(OUTCOMES, 0)))
    absent_ok: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    wrong_unit: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    spurious: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    skipped: int = 0
    notes: list[str] = field(default_factory=list)


# The unit Claire's key gives each value (her workbooks print masses and CO2e in metric tons); None: not stated.
KEY_UNITS = {"mass": "t", "mtco2e per gas": "t CO2e", "line total": "t CO2e", "category total": "t CO2e",
             "category total by gas": "t", "scope 1 total": "t CO2e"}
_PER = re.compile(r"\b(mmbtu|btu)\s+per\s+([a-z]+)", re.I)
_UNIT_NAMES = {"gallon": "gal", "gallons": "gal", "therms": "therm"}


def expected_unit(row: KeyRow) -> str | None:
    if row.name in KEY_UNITS:
        return KEY_UNITS[row.name]
    found = _PER.search(row.expected)
    if found:
        top = "MMBtu" if found.group(1).lower() == "mmbtu" else "Btu"
        return f"{top}/{_UNIT_NAMES.get(found.group(2).lower(), found.group(2).lower())}"
    return None


def unit_ok(row: KeyRow, found: Found) -> bool | None:
    """True / False when the key says enough to tell; None when it does not (or we gave no unit: never wrong)."""

    if row.name == "consolidated share":
        pct = re.search(r"([\d.]+)\s*%", row.expected)
        if not pct or not isinstance(found.value, float):
            return None
        shown = found.value * 100 if found.unit == "fraction" else found.value if found.unit == "%" else None
        return shown is not None and abs(shown - float(pct.group(1))) < 1e-9
    want = expected_unit(row)
    if want is None or found.unit is None:
        return None
    return found.unit.replace(" ", "").lower() == want.replace(" ", "").lower()


def read_key(path: Path, sheet_name: str, lines: list[rules.LineRef], sheets: list[str]) -> list[KeyRow]:
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    skipped = 0
    try:
        sheet = book[sheet_name]
        rows = [[c for c in row] for row in sheet.iter_rows(min_row=5, values_only=True)]
    finally:
        book.close()
    out: list[KeyRow] = []
    for line_name, value_name, gas, expected, key_sheet, cell, note in ((list(r) + [None] * 7)[:7] for r in rows):
        if not line_name or not value_name:
            continue
        name = str(value_name).strip().lower()
        template = VALUES.get(name)
        if template is None:
            skipped += 1
            continue
        gases = [GAS_OF.get(str(gas or "").strip().lower(), "")] if gas else ["CO2", "CH4", "N2O"]
        line = line_key_of(str(line_name), lines)
        if line is None:
            skipped += 1
            continue
        absent = str(expected or "").strip().lower() == NOT_IN_WORKBOOK
        for g in gases if "{gas}" in template else [""]:
            value_id = template.format(gas=g)
            out.append(KeyRow(line, name, value_id, absent, key_cells(str(key_sheet or ""), str(cell or "")),
                              note_cells(str(key_sheet or ""), str(note or ""), sheets), str(expected or "")))
    SKIPPED[sheet_name] = skipped
    return out


SKIPPED: dict[str, int] = {}  # key rows the script could not map, per key sheet


def line_key_of(name: str, lines: list[rules.LineRef]) -> str | None:
    """"IRV natural gas (space and water heating)" -> the line of facility IRV burning natural gas."""

    if name.strip().lower() in ("all lines", "stationary category", "scope 1"):
        return ENGAGEMENT_KEY
    head = name.split("(", 1)[0].strip()
    facility, _, fuel = head.partition(" ")
    family = rules.fuel_family(fuel)
    found = [ln for ln in lines if ln.facility == facility and ln.family == family]
    return found[0].key if len(found) == 1 else None


def judge(row: KeyRow, located: Located) -> tuple[str, str]:
    part = located.engagement if row.line == ENGAGEMENT_KEY else located.line(row.line)
    if row.value_id.endswith(".*"):
        prefix = row.value_id[:-1]
        found = [f for k, f in part.found.items() if k.startswith(prefix)]
    else:
        single = part.found.get(row.value_id)
        found = [single] if single is not None else []
    if row.absent:
        return (CORRECT, "") if not found else (WRONG, f"found {cells_of(found)} where the key has none")
    if not found:
        return MISSED, f"key {short(row.cells)}"
    ours = [(f.sheet, f.cell) for f in found]
    if row.value_id == "identity":
        ours = [(s, c) for _, s, c in found[0].parts]
    if row.value_id.endswith(".*") or row.value_id == "identity":
        if set(ours) == set(row.cells):
            return CORRECT, ""
        return WRONG, f"ours {short(ours)} key {short(row.cells)}"
    if ours[0] in row.cells:
        return CORRECT, ""
    if ours[0] in row.others:
        return OTHER, f"ours {short(ours)} key {short(row.cells)}"
    return WRONG, f"ours {short(ours)} key {short(row.cells)}"


def cells_of(found: list[Found]) -> str:
    return short([(f.sheet, f.cell) for f in found])


def short(cells: list[tuple[str, str]]) -> str:
    text = ", ".join(f"{s}!{c}" for s, c in cells[:4])
    return text + (f" (+{len(cells) - 4})" if len(cells) > 4 else "")


def _found_for(row: KeyRow, located: Located) -> list[Found]:
    part = located.engagement if row.line == ENGAGEMENT_KEY else located.line(row.line)
    if row.value_id.endswith(".*"):
        return [f for k, f in part.found.items() if k.startswith(row.value_id[:-1])]
    single = part.found.get(row.value_id)
    return [single] if single is not None else []


def score(rows: list[KeyRow], located: Located, skipped: int = 0) -> Score:
    out = Score(skipped=skipped)
    keyed: set[tuple[str, str]] = set()
    for row in rows:
        outcome, why = judge(row, located)
        out.counts[row.name][outcome] += 1
        if row.absent and outcome == CORRECT:
            out.absent_ok[row.name] += 1
        if why:
            out.notes.append(f"{outcome:10} {row.name:22} {row.value_id:26} {row.line}: {why}")
        for found in _found_for(row, located) if outcome in (CORRECT, OTHER) else []:
            if unit_ok(row, found) is False:
                out.wrong_unit[row.name] += 1
                out.notes.append(f"wrong unit {row.name:22} {found.value_id:26} {row.line}: ours {found.unit!r} "
                                 f"key {expected_unit(row) or row.expected!r}")
        prefix = row.value_id[:-1] if row.value_id.endswith(".*") else None
        keyed |= {(row.line, k) for k in (located.engagement if row.line == ENGAGEMENT_KEY else located.line(row.line))
                  .found if k == row.value_id or (prefix and k.startswith(prefix))}
        keyed.add((row.line, row.value_id))
    for line, part in [(ENGAGEMENT_KEY, located.engagement), *located.lines.items()]:
        for value_id in part.found:
            if (line, value_id) not in keyed:
                out.spurious[value_id.split(".", 1)[0] if not value_id.startswith("category") else value_id] += 1
    return out


def print_score(title: str, result: Score, located: Located) -> None:
    print(f"\n== {title}  (AI: {located.ai}{', read in part' if located.read_in_part else ''})")
    print(f"{'value':24} {'rows':>4} {'found':>5} {'correct':>7} {'other':>5} {'wrong':>5} {'missed':>6}  "
          "(correct includes 'not in workbook' rows left empty)")
    total = dict.fromkeys(OUTCOMES, 0)
    for name, counts in result.counts.items():
        rows = sum(counts.values())
        found = counts[CORRECT] - result.absent_ok[name] + counts[OTHER] + counts[WRONG]
        print(f"{name:24} {rows:>4} {found:>5} {counts[CORRECT]:>7} {counts[OTHER]:>5} {counts[WRONG]:>5} "
              f"{counts[MISSED]:>6}" + (f"  ({result.absent_ok[name]} not in workbook)" if result.absent_ok[name]
                                        else ""))
        for k in OUTCOMES:
            total[k] += counts[k]
    rows = sum(total.values())
    absent = sum(result.absent_ok.values())
    found = total[CORRECT] - absent + total[OTHER] + total[WRONG]
    print(f"{'TOTAL':24} {rows:>4} {found:>5} {total[CORRECT]:>7} {total[OTHER]:>5} {total[WRONG]:>5} "
          f"{total[MISSED]:>6}  ({absent} not in workbook)")
    print(f"wrong unit: {sum(result.wrong_unit.values())}"
          + (f" ({dict(result.wrong_unit)})" if result.wrong_unit else "")
          + f"; spurious (found, no key row): {sum(result.spurious.values())}"
          + (f" ({dict(sorted(result.spurious.items()))})" if result.spurious else "")
          + f"; key rows skipped: {result.skipped}")
    for note in result.notes:
        print("   " + note)
    if located.dropped:
        print(f"   AI answers dropped by the cell check: {json.dumps(located.dropped, sort_keys=True)}")


class MemoryLedger:
    """The run's AI spend, in memory only (no database): the cap is ``--max-usd``."""

    def __init__(self) -> None:
        self.spent = 0
        self.guard: Any = None  # the budget guard: it also counts failed and unpriced calls at their worst case

    def total_microusd(self) -> int:
        return max(self.spent, self.guard.spent_micro if self.guard is not None else 0)

    def month_spend_microusd(self, org_id: uuid.UUID) -> int:
        return self.spent

    def record(self, *, reply: Any, **_: Any) -> None:
        self.spent += int(getattr(reply, "cost_microusd", 0) or 0)


def ai_locator(max_usd: float, documents: int = 0) -> tuple[Any, MemoryLedger]:
    """The AI locator with a hard cap: a call that could take the run past ``max_usd`` is refused before it is made.
    The key (environment or a hidden prompt) goes to the client through the settings only, never into ``os.environ``."""

    from pydantic import SecretStr

    from backend.app.adapters.llm.factory import get_llm
    from backend.app.core.config import get_settings
    from backend.app.services.company_column.ai import MAX_OUTPUT_TOKENS, AiLocator
    from backend.scripts import ai_t1_run as t1

    settings = get_settings().model_copy(update={
        "ai_provider": "anthropic", "ai_suggestions_enabled": True, "ai_monthly_cap_usd": max_usd})
    try:
        worst = t1.worst_case_call_usd(settings, MAX_OUTPUT_TOKENS)
    except Exception as exc:  # e.g. UnknownModelError
        raise SystemExit(t1.user_wording(str(exc))) from None
    too_small = t1.cap_too_small(max_usd, worst)
    if too_small:
        raise SystemExit(too_small)
    settings = settings.model_copy(update={"ai_monthly_cap_usd": max(0.0, max_usd - worst)})
    print(t1.plan_text(settings, worst, max_usd, documents, first_line=(
        f"Sustentra's AI will read {documents} workbooks, one call per workbook (at most {settings.ai_part_tokens:,} "
        "tokens each).")), file=sys.stderr, flush=True)
    settings = settings.model_copy(update={"anthropic_api_key": SecretStr(t1.obtain_key())})
    real = get_llm(settings)
    if real is None:
        raise SystemExit("no client for Sustentra's AI could be built (no key in this process)")
    guard = t1.BudgetGuard(real, max_usd, worst)
    ledger = MemoryLedger()
    ledger.guard = guard
    return AiLocator(settings=settings, ledger=ledger, client_factory=lambda _s: guard), ledger


def print_spend(ledger: MemoryLedger | None) -> None:
    """The two spend numbers: what was counted against the cap, and the priced cost of the replies received."""

    if ledger is None or ledger.guard is None:
        return
    print(f"\nAI spend this run: counted against the cap ${ledger.guard.spent_micro / 1_000_000:.4f}; "
          f"priced cost of replies received ${ledger.guard.priced_micro / 1_000_000:.4f}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--key", required=True, type=Path, help="Claire's answer key (.xlsx), read in place")
    parser.add_argument("--sample", action="append", nargs=2, metavar=("KEY_SHEET", "WORKBOOK"),
                        help='a sample to score: the key\'s sheet name ("Sample A") and the workbook; default: both '
                             "fixtures")
    parser.add_argument("--setup", type=Path, default=SETUP, help="the samples' fictional Setup (JSON)")
    parser.add_argument("--ai", action="store_true", help="also ask Sustentra's AI for what the rules leave empty")
    parser.add_argument("--max-usd", type=float, default=2.0, help="the AI's spend cap for the run (with --ai)")
    args = parser.parse_args(argv)
    key = refuse_inside_repo(args.key)
    setup = json.loads(args.setup.read_text())
    names = {f["facilityId"]: f["name"] for f in setup["facilities"]}
    lines = [rules.LineRef(ln["key"], ln["facility"], (ln["facility"], names[ln["facility"]]), ln["fuel"], ln["unit"])
             for ln in setup["lines"]]
    samples = [(s, Path(p)) for s, p in args.sample] if args.sample else list(SAMPLES.items())
    if args.ai and args.max_usd <= 0:
        raise SystemExit("--max-usd must be above 0")
    import logging

    from backend.scripts import ai_t1_run as t1

    logging.basicConfig(level=logging.WARNING)
    for handler in logging.getLogger().handlers:
        handler.addFilter(t1.UserWording())
    ai, ledger = ai_locator(args.max_usd, len(samples)) if args.ai else (None, None)
    rejected: t1.KeyRejected | None = None
    for position, (sheet_name, workbook) in enumerate(samples):
        grid = locator.parse_workbook(workbook, f"score-{sheet_name}", None)
        title = f"{sheet_name}: {workbook.name}"
        try:
            located = locator.locate(grid, lines, ai=ai, org_id=str(uuid.uuid4()) if ai else None,
                                     document_id=f"score-{sheet_name}")
        except t1.KeyRejected as stop:
            # The AI could not finish this workbook: keep its rules-only score, and leave the others unread.
            rejected = stop
            located = locator.locate(grid, lines, ai=None, org_id=None, document_id=f"score-{sheet_name}")
            title += " (rules only: the AI was stopped by the rejected key)"
        rows = read_key(key, sheet_name, lines, grid.sheets)
        print_score(title, score(rows, located, SKIPPED.get(sheet_name, 0)), located)
        if rejected is not None:
            skipped = [name for name, _ in samples[position + 1:]]
            if skipped:
                print(f"\nNot read (the run stopped): {', '.join(skipped)}")
            break
    if rejected is not None:
        print_spend(ledger)
        print(f"\n{rejected}", file=sys.stderr)
        return 2
    print_spend(ledger)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
