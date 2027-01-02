"""PRO-137: a row only the reader's second reading finds is in no total until a person accepts that row."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.app.services import partly_read
from backend.app.services import stationary_combustion_extractor as gas
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.review_bulk_service import plan_accept_all
from backend.tests.added_values_support import extraction_result
from backend.tests.api.test_document_total_sequences import EVIDENCE, ORG, MemoryDriver
from backend.tests.document_total_model import DOC

HEAD = "Start date,End date,Usage (therms)\n"
NAMES = ["January", "February", "March"]
THIS_YEAR = [f"2025-{m:02d}-01,2025-{m:02d}-28,{1000 + 10 * m}\n" for m in (1, 2, 3)]
# last year's months past a blank one: only the second reading finds them
LAST_YEAR = (HEAD + "".join(THIS_YEAR) + "2024-04-01,2024-04-28,\n2024-05-01,2024-05-28,1050\n"
             + "2024-06-01,2024-06-28,1060\n")
# a quarter row that is not the sum of its months, between them: its row moves the numbers of those after it
DATED = [f"{name},2025-{at:02d}-01,2025-{at:02d}-28,{1000 + 10 * at}\n" for at, name in enumerate(NAMES[:3], 1)]
IN_THE_MIDDLE = ("Period,Start date,End date,Usage (therms)\n" + "".join(DATED[:2])
                 + "Q1 2025,2025-01-01,2025-03-31,5000\n" + DATED[2])
FIRST = {"last year": 306.0, "middle": 306.0}  # MMBtu
ADDED = {"last year": [None, 105.0, 106.0], "middle": [500.0]}
FILES = {"last year": LAST_YEAR, "middle": IN_THE_MIDDLE}


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch) -> MemoryDriver:
    driver = MemoryDriver(monkeypatch)
    driver.setup([{"facilityId": "F1", "name": "Alder Works"}])
    return driver


def _read(folder: Path, text: str) -> list[dict[str, Any]]:
    path = folder / "usage.csv"
    path.write_text(text)
    parsed = ParserService().parse_document(path, document_id=DOC, processing_run_id="R")
    targets = ExtractionTargetService().get_targets_for_canonical_type(gas.CANONICAL_TYPE_ID)
    return gas.StationaryCombustionExtractor().extract(parsed, targets, EVIDENCE).candidates


def _first_only(folder: Path, text: str, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    with monkeypatch.context() as patch:
        patch.setattr(gas, "SECOND_READ_MAX_ROWS", 0)
        return _read(folder, text)


def _store(page: MemoryDriver, items: list[dict[str, Any]]) -> None:
    page.store.results[DOC] = [extraction_result(items, str(ORG), document_id=DOC, evidence_id=EVIDENCE,
                                                 canonical_type_id=gas.CANONICAL_TYPE_ID)]


def _again(page: MemoryDriver, items: list[dict[str, Any]]) -> None:
    page.store.results[DOC].append(extraction_result(items, str(ORG), document_id=DOC, evidence_id=EVIDENCE,
                                                     canonical_type_id=gas.CANONICAL_TYPE_ID))


def _added(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [i for i in items if i["field_name"] == "activity_quantity"
            and "found_on_second_read" in i["validation_flags"]]


def _counted(page: MemoryDriver) -> float:
    return round(sum(page.lines().values()), 6)


@pytest.mark.parametrize("name", list(FILES))
def test_every_added_row_is_flagged_and_no_row_of_the_first_reading_is(tmp_path: Path, name: str,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    first, items = _first_only(tmp_path, FILES[name], monkeypatch), _read(tmp_path, FILES[name])
    added = _added(items)
    assert [i["normalized_value"] for i in added] == ADDED[name]
    numbers = {i["record_index"] for i in added}
    for item in items:
        assert ("possible_double_count" in item["validation_flags"]) == (item["record_index"] in numbers)
    held = [sorted(i["validation_flags"]) for i in items if i["record_index"] not in numbers]
    assert held == [sorted(i["validation_flags"]) for i in first]


@pytest.mark.parametrize("include_flagged", [False, True])
@pytest.mark.parametrize("name", list(FILES))
def test_accept_all_never_takes_an_added_row(page: MemoryDriver, tmp_path: Path, name: str,
                                             include_flagged: bool) -> None:
    items = _read(tmp_path, FILES[name])
    _store(page, items)
    plan = plan_accept_all(page.store.results[DOC], [], document_id=DOC, evidence_id=EVIDENCE,
                           include_flagged=include_flagged, placing=page.placing())
    taken = {c["candidate_id"] for c in plan.accept}
    assert taken and not taken & {i["candidate_id"] for i in items if "found_on_second_read" in i["validation_flags"]}


@pytest.mark.parametrize("name", list(FILES))
def test_the_record_adds_an_added_row_only_once_it_is_accepted_itself(page: MemoryDriver, tmp_path: Path,
                                                                      name: str) -> None:
    items = _read(tmp_path, FILES[name])
    _store(page, items)
    shown = page.show()
    assert shown["record"]["quantity"]["number"] == FIRST[name] and shown["quantity_gap"] is None
    assert shown["other_records"] == sorted({i["record_index"] for i in _added(items)})
    assert page.accept()[0] == 200 and _counted(page) == FIRST[name]
    one = next(i for i in _added(items) if i["normalized_value"] is not None)
    assert page.decide(one, "accepted", None, None)[0] == 200
    # as for any record that joins the document, the total waits for a new Accept, which holds it too. The first
    # click answers that the record changed, as the page shows it
    assert page.accept()[0] == 409 and page.accept()[0] == 200
    assert _counted(page) == FIRST[name] + one["normalized_value"]


@pytest.mark.parametrize("name", list(FILES))
def test_a_total_accepted_before_the_reread_keeps_its_figure(page: MemoryDriver, tmp_path: Path, name: str,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    _store(page, _first_only(tmp_path, FILES[name], monkeypatch))
    assert page.accept()[0] == 200 and _counted(page) == FIRST[name]
    items = _read(tmp_path, FILES[name])
    _again(page, items)
    assert _counted(page) == FIRST[name]
    shown = page.show()
    assert shown["record"]["quantity"]["number"] == FIRST[name]
    assert shown["other_records"] == sorted({i["record_index"] for i in _added(items)})


def test_a_file_too_long_for_a_second_reading_keeps_the_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "usage.csv"
    path.write_text(LAST_YEAR)
    parsed = ParserService().parse_document(path, document_id=DOC, processing_run_id="R")
    monkeypatch.setattr(gas, "SECOND_READ_MAX_ROWS", 0)
    outcome = gas.StationaryCombustionExtractor().extract(
        parsed, ExtractionTargetService().get_targets_for_canonical_type(gas.CANONICAL_TYPE_ID), EVIDENCE)
    assert not _added(outcome.candidates)
    assert any(partly_read.reasons_of({"warnings": [note]}) for note in outcome.notes)
