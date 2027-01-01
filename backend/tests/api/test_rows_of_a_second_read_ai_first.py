"""PRO-137 on the AI-first path: a row Sustentra's AI read is not new, whatever the rules' second reading says of it.

Random usage tables; the AI (a fake) reads every row, some rows, one row wrongly, or cannot be used."""

from __future__ import annotations

import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from backend.app.services import ai_first_extraction as af
from backend.app.services import stationary_combustion_extractor as gas
from backend.app.services.ai_locator import document_lines
from backend.app.services.extraction_service import ExtractionService
from backend.app.services.parser_service import ParserService
from backend.tests.added_values_support import extraction_result
from backend.tests.api.test_document_total_sequences import EVIDENCE, ORG, MemoryDriver
from backend.tests.document_total_model import DOC
from backend.tests.services.test_ai_first_extraction import (
    GAS,
    ORG as AI_ORG,
    AiExtraction,
    AssistOutcome,
    FakeAI,
    FakeLedger,
    rd,
    settings,
    targets,
)

SEEDS = 60


def _table(seed: int) -> tuple[str, list[tuple[str, str, str]]]:
    """The CSV text and its usage rows (start, end, quantity or "")."""

    rng = random.Random(seed)
    lines, rows = ["Start date,End date,Usage (therms)"], []
    for month in range(1, 13)[: rng.randint(3, 9)]:
        usage = "" if month > 1 and rng.random() < 0.25 else str(1000 + 10 * month)
        year = 2024 if usage == "" and rng.random() < 0.5 else 2025  # last year's month, not yet filled in
        row = (f"{year}-{month:02d}-01", f"{year}-{month:02d}-28", usage)
        lines.append(",".join(row))
        rows.append(row)
        if month == 3 and rng.random() < 0.3:
            row = ("2025-01-01", "2025-03-28", "5000")
            lines.append(",".join(row))
            rows.append(row)
        elif month > 1 and rng.random() < 0.35:
            lines += [f"Total,,{rng.randint(2000, 9000)}", lines[0]]
    return "\n".join(lines) + "\n", rows


def _rules(folder: Path, text: str) -> tuple[dict[str, Any], dict[str, Any]]:
    path = folder / "usage.csv"
    path.write_text(text)
    parsed = ParserService().parse_document(path, document_id=DOC, processing_run_id="R")
    return parsed, ExtractionService().extract({"parser_output": parsed, "extraction_targets": targets(GAS),
                                                "evidence_id": EVIDENCE})


def _read(folder: Path, text: str, rows: list[tuple[str, str, str]], mode: str) -> list[dict[str, Any]]:
    parsed, rule_result = _rules(folder, text)
    if mode == "fails":
        return rule_result["items"]
    lines = document_lines(parsed)

    def line(value: str) -> str:
        return next((one.alias for one in lines if value in one.text), "")

    figured = [row for row in rows if row[2]]
    if mode == "some":
        figured = figured[::2] + figured[-1:] if len(figured) > 2 else figured[:1]
        figured = list(dict.fromkeys(figured))
    records = []
    for at, (start, end, usage) in enumerate(figured):
        said = str(int(usage) + 1) if mode == "wrong" and at == len(figured) - 1 else usage
        records.append({"readings": [rd("activity_quantity", said, said, line(usage), "therm"),
                                     rd("service_period_start", start, start, line(start)),
                                     rd("service_period_end", end, end, line(end))]})
    ai = FakeAI({"document_kind": "natural_gas_bill", "kind_quote": "Usage (therms)",
                 "kind_line": line("Usage (therms)"), "document_values": [], "records": records})
    extraction = AiExtraction(settings=settings(), client_factory=lambda s: ai, ledger=FakeLedger())
    outcome = af.AiFirstExtraction(extraction).run(
        parser_output=parsed, rule_result=rule_result, targets=targets(GAS), canonical_type_id=GAS,
        file_name="usage.csv", org_id=AI_ORG, engagement_id="ENG-1", started=None,
        fallback=lambda: AssistOutcome(rule_result))
    assert outcome.ran, outcome
    return outcome.outcome.result["items"]


def _store(page: MemoryDriver, items: list[dict[str, Any]]) -> None:
    page.store.results.setdefault(DOC, []).append(extraction_result(
        items, str(ORG), document_id=DOC, evidence_id=EVIDENCE, canonical_type_id=GAS))


def _page(monkeypatch: pytest.MonkeyPatch, items: list[dict[str, Any]]) -> MemoryDriver:
    page = MemoryDriver(monkeypatch)
    page.setup([{"facilityId": "F1", "name": "Alder Works"}])
    _store(page, items)
    return page


def _counted(page: MemoryDriver) -> float:
    return round(sum(page.lines().values()), 6)


def _without_added(items: list[dict[str, Any]]) -> list[tuple[str, str, tuple[str, ...]]]:
    added = {i["record_index"] for i in items if "found_on_second_read" in i["validation_flags"]}
    return sorted((i["field_name"], str(i["normalized_value"]), tuple(sorted(i["validation_flags"])))
                  for i in items if i["record_index"] not in added and i["normalized_value"] is not None)


@pytest.mark.parametrize("mode", ["all", "some", "wrong", "fails"])
def test_new_documents_read_as_before_and_an_accepted_total_stays(tmp_path: Path, mode: str,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    reached = {"added": 0, "accepted": 0, "AI gone": 0}
    for seed in range(SEEDS):
        text, rows = _table(seed)
        with monkeypatch.context() as patch:
            patch.setattr(gas, "SECOND_READ_MAX_ROWS", 0)  # one reading, as before
            before = _read(tmp_path, text, rows, mode)
        items = _read(tmp_path, text, rows, mode)
        assert _without_added(items) == _without_added(before), text
        reached["added"] += any("found_on_second_read" in i["validation_flags"] for i in items)
        with monkeypatch.context() as patch:
            old, new = _page(patch, before), None
            figure = (old.show()["record"]["quantity"] or {}).get("number")
            answer = old.accept()[0]
            total = _counted(old)
            _store(old, items)  # the same file read again
            assert _counted(old) == total, text
        with monkeypatch.context() as patch:
            new = _page(patch, items)
            assert (new.show()["record"]["quantity"] or {}).get("number") == figure, text
            assert new.accept()[0] == answer and _counted(new) == total, text
            _store(new, items)
            assert _counted(new) == total, text
        if answer != 200:
            continue
        reached["accepted"] += 1
        if mode == "all":  # the next read cannot use the AI: what the total was built from is still there
            with monkeypatch.context() as patch:
                new = _page(patch, before)
                assert new.accept()[0] == 200
                rules = _read(tmp_path, text, rows, "fails")
                read_by_rules = {i["normalized_value"] for i in rules if i["field_name"] == "activity_quantity"}
                used = {i["normalized_value"] for i in before if i["field_name"] == "activity_quantity"}
                held = sum(1 for i in rules if i["field_name"] == "activity_quantity" and i["normalized_value"]
                           and "found_on_second_read" in i["validation_flags"])
                if used <= read_by_rules and held <= 8:
                    _store(new, rules)
                    assert _counted(new) == total, text
                    reached["AI gone"] += 1
    assert reached["added"] > 5 and reached["accepted"] > 5 and (mode != "all" or reached["AI gone"] > 5), reached


def test_a_row_moved_or_corrected_counts_once_it_is_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = ("Site,Start date,End date,Usage (therms)\nAlder Works,2025-01-01,2025-01-28,1010\n"
            "Alder Works,2025-02-01,2025-02-28,1020\nAlder Works,2024-03-01,2024-03-28,\n"
            "Alder Works,2024-04-01,2024-04-28,1040\n")
    _, rule_result = _rules(tmp_path, text)
    page = _page(monkeypatch, rule_result["items"])
    page.setup([{"facilityId": "F1", "name": "Alder Works"}, {"facilityId": "F2", "name": "Birch Yard"}])
    assert page.accept()[0] == 200 and _counted(page) == 203
    april = next(i for i in rule_result["items"]
                 if i["field_name"] == "activity_quantity" and i["normalized_value"] == 104)
    site = next(i for i in rule_result["items"]
                if i["field_name"] == "facility_name" and i["record_index"] == april["record_index"])
    answer = page.decide(site, "edited", "Birch Yard", None)
    assert answer[0] == 200, (answer, site)
    assert _counted(page) == 203  # moving it does not accept it
    assert page.decide(april, "edited", 99, "MMBtu")[0] == 200
    assert april["record_index"] in page.show()["other_records"]
    page.accept()  # the first click after a change answers that the record changed
    assert page.accept()[0] == 200 and page.accept_all()[0] == 200
    assert round(sum(page.lines().values()), 6) == 203  # January and February; April waits for its other values
    page.accept_others([i for i in rule_result["items"] if i["record_index"] == april["record_index"]
                        and i["normalized_value"] is not None and i["field_name"] not in (
                            "activity_quantity", "facility_name")])
    lines = page.lines()
    assert round(sum(lines.values()), 6) == 302, lines
    says = {(row["record_index"], row["candidate_id"].split("::")[3]): row["reviewed_value"] for row in page.register()}
    moved = april["record_index"]
    assert says[(moved, "facility_name")] == "Birch Yard" and says[(moved, "activity_quantity")] == 99, says


def test_the_record_says_which_waiting_rows_were_in_the_accepted_total(tmp_path: Path,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [("2025-01-01", "2025-01-28", "1010"), ("2025-02-01", "2025-02-28", "1020"), ("2024-03-01", "2024-03-28", ""),
            ("2024-04-01", "2024-04-28", "1040"), ("2024-05-01", "2024-05-28", "1050")]
    text = "Start date,End date,Usage (therms)\n" + "".join(",".join(row) + "\n" for row in rows)
    by_ai, by_rules = _read(tmp_path, text, rows, "all"), _read(tmp_path, text, rows, "fails")
    page = _page(monkeypatch, by_ai)

    def reread(items: list[dict[str, Any]]) -> None:
        _store(page, items)
        page.store.results[DOC][-1]["created_at"] = datetime.now(timezone.utc).isoformat()

    assert page.accept()[0] == 200 and _counted(page) == 412  # 101, 102, 104, 105
    reread(by_rules)  # the AI cannot be used: the total stays, and nothing waits from it
    assert _counted(page) == 412 and page.show()["waiting_from_total"] == []
    assert page.undo()[0] == 200
    shown = page.show()
    said = {i["record_index"]: i["normalized_value"] for i in by_rules if i["field_name"] == "activity_quantity"}
    assert shown["record"]["quantity"]["number"] == 203
    assert [said[n] for n in shown["waiting_from_total"]] == [104, 105]
    assert set(shown["waiting_from_total"]) < set(shown["other_records"])  # the blank row was never counted
    assert page.accept()[0] == 200 and page.show()["waiting_from_total"] == []  # the new total was made without them


def test_rows_never_counted_are_not_said_to_have_been(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = ("Start date,End date,Usage (therms)\n2025-01-01,2025-01-28,1010\n2025-02-01,2025-02-28,1020\n"
            "2024-03-01,2024-03-28,\n2024-04-01,2024-04-28,1040\n")
    page = _page(monkeypatch, _rules(tmp_path, text)[1]["items"])
    assert page.show()["waiting_from_total"] == []
    assert page.accept()[0] == 200 and page.show()["waiting_from_total"] == []
    assert page.undo()[0] == 200 and page.show()["waiting_from_total"] == []


@pytest.mark.parametrize("label", ["Sum", "Annual", ""])
@pytest.mark.parametrize("ai_reads_the_total", [False, True])
def test_a_table_s_own_total_is_counted_by_neither_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                          label: str, ai_reads_the_total: bool) -> None:
    rows = [("2025-01-01", "2025-01-28", "1010"), ("2025-02-01", "2025-02-28", "1020"),
            ("2025-03-01", "2025-03-28", "1030"), ("2025-04-01", "2025-04-28", "1040")]
    text = "Start date,End date,Usage (therms)\n" + "".join(",".join(r) + "\n" for r in rows) + f"{label},,4100\n"
    page = _page(monkeypatch, _read(tmp_path, text, [*rows, ("", "", "4100")] if ai_reads_the_total else rows, "all"))
    assert page.show()["record"]["quantity"]["number"] == 410
    assert page.accept()[0] == 200 and page.undo()[0] == 200
    assert page.show()["waiting_from_total"] == []  # a total left out is no row that was dropped


def test_a_total_after_a_blank_month_is_not_said_to_be_waiting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = ("Start date,End date,Usage (therms)\n2025-01-01,2025-01-28,1010\n2025-02-01,2025-02-28,1020\n"
            "2025-03-01,2025-03-28,\n2025-04-01,2025-04-28,1040\nSum,,3070\n")
    items = _rules(tmp_path, text)[1]["items"]
    assert sorted(i["normalized_value"] for i in items
                  if i["field_name"] == "activity_quantity" and i["normalized_value"] is not None) == [101, 102, 104]
    page = _page(monkeypatch, items)
    assert page.show()["waiting_from_total"] == []


@pytest.mark.parametrize("before_accept", [True, False])
def test_a_rejected_row_is_not_said_to_be_waiting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  before_accept: bool) -> None:
    rows = [("2025-01-01", "2025-01-28", "1010"), ("2025-02-01", "2025-02-28", "1020"), ("2024-03-01", "2024-03-28", ""),
            ("2024-04-01", "2024-04-28", "1040"), ("2024-05-01", "2024-05-28", "1050")]
    text = "Start date,End date,Usage (therms)\n" + "".join(",".join(row) + "\n" for row in rows)
    by_ai, by_rules = _read(tmp_path, text, rows, "all"), _read(tmp_path, text, rows, "fails")
    page = _page(monkeypatch, by_ai)

    def reject(value: int) -> None:
        item = next(i for i in page.store.results[DOC][-1]["items"]
                    if i["field_name"] == "activity_quantity" and i["normalized_value"] == value)
        assert page.decide(item, "rejected", None, None)[0] == 200

    if before_accept:
        reject(104)
    assert page.accept()[0] == 200
    _store(page, by_rules)
    page.store.results[DOC][-1]["created_at"] = datetime.now(timezone.utc).isoformat()
    assert page.undo()[0] == 200
    if not before_accept:
        reject(104)
    said = {i["record_index"]: i["normalized_value"] for i in by_rules if i["field_name"] == "activity_quantity"}
    assert [said[n] for n in page.show()["waiting_from_total"]] == [105]
