"""PRO-185: one utility statement that bills both natural gas and electricity. Every document here is invented."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from backend.app.adapters.llm.base import StructuredReply, TokenUsage
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.api import evidence_tree as tree_api
from backend.app.services.ai_extraction import AiExtraction
from backend.app.services.extraction_service import ExtractionService
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.services.test_ai_first_extraction import ORG, FakeAI, pdf, rd, settings
from backend.tests.api.test_document_total_sequences import ENGAGEMENT, EVIDENCE, MemoryDriver
from backend.tests.document_total_model import DOC
from backend.tests.services.test_ai_routing import FakeLedger
from backend.tests.services.test_calculation_lines import _lines_with_docs

GAS, ELEC = "CT-S1-FUELQTY", "CT-S2-ELEC"

HEADER = ("City Utilities Department\nUtility Statement\nAccount Number: 55-1200\n"
          "Service Address: 12 Mill Road, Dayton, OH 45402\nStatement Date: 03/05/2025\n\n")
GAS_PART = ("Natural Gas Service\nMeter Number: G-7781\nBilling Period: 02/01/2025 - 02/28/2025\n"
            "Gas used: 412 therms\nGas charges: $388.20\n\n")
ELECTRIC_PART = ("Electric Service\nMeter Number: E-1044\nBilling Period: 02/03/2025 - 03/02/2025\n"
                 "Total kWh used: 8,450 kWh\nBilling demand: 31 kW\nElectric charges: $1,020.44\n\n")
FOOTER = "Total amount due: $1,408.64\n"

FEB, MARCH = ("2025-02-01", "2025-02-28"), ("2025-02-03", "2025-03-02")

LAYOUTS: dict[str, tuple[str, list[tuple[str, float, str, tuple[str, str], str | None]]]] = {
    "two_sections": (HEADER + GAS_PART + ELECTRIC_PART + FOOTER,
                     [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (ELEC, 8.45, "MWh", MARCH, "E-1044")]),
    "electricity_first": (HEADER + ELECTRIC_PART + GAS_PART + FOOTER,
                          [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (ELEC, 8.45, "MWh", MARCH, "E-1044")]),
    "one_table": (
        HEADER + "Billing Period: 02/01/2025 - 02/28/2025\n"
        "Service\tMeter Number\tUsage\tUnit\n"
        "Natural Gas\tG-7781\t412\ttherms\n"
        "Electric\tE-1044\t8,450\tkWh\n" + FOOTER,
        [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (ELEC, 8.45, "MWh", FEB, "E-1044")]),
    "two_meters_each": (
        HEADER + "Natural Gas Service\nBilling Period: 02/01/2025 - 02/28/2025\n"
        "Meter #\tPrevious Read\tCurrent Read\tMetered Usage (Therms)\nG-7781\t10\t422\t412\nG-7782\t50\t150\t100\n\n"
        "Electric Service\nBilling Period: 02/01/2025 - 02/28/2025\n"
        "Meter\tPrevious read\tCurrent read\tMultiplier\tkWh used\nE-1044\t100\t8550\t1\t8,450\nE-1045\t300\t1850\t1\t1,550\n" + FOOTER,
        [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (GAS, 10, "MMBtu", FEB, "G-7782"),
         (ELEC, 8.45, "MWh", FEB, "E-1044"), (ELEC, 1.55, "MWh", FEB, "E-1045")]),
    "billed_working_and_factor": (
        HEADER + "Natural Gas Service\nMeter Number: G-7781\nBilling Period: 02/01/2025 - 02/28/2025\n"
        "Therm factor: 1.03\nGas used: 412 therms\nLast month: 530 therms\n\n"
        "Electric Service\nMeter Number: E-1044\nBilling Period: 02/03/2025 - 03/02/2025\n"
        "Total kWh used: 8,450 kWh\nSame month last year: 9,900 kWh\nBudget amount: $900.00\n" + FOOTER,
        [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (ELEC, 8.45, "MWh", MARCH, "E-1044")]),
}


def _read(tmp_path: Path, text: str, name: str = "utility_statement.txt") -> dict[str, Any]:
    path = tmp_path / name
    path.write_text(text)
    return PipelineOrchestrationService().process_local_document(str(path), "ENG-1", persist_run=False)


def _records(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[Any, dict[str, Any]] = {}
    for item in items:
        grouped.setdefault(item.get("record_index"), {})[item["field_name"]] = item
    return [grouped[k] for k in sorted(grouped, key=lambda k: k or 0)]


def _seen(record: dict[str, Any], default: str) -> tuple[Any, ...]:
    def value(name: str) -> Any:
        return (record.get(name) or {}).get("normalized_value")

    quantity = record["activity_quantity"]
    return (quantity.get("record_type", default), quantity["normalized_value"], quantity["unit"],
            (value("service_period_start"), value("service_period_end")), value("meter_number"))


@pytest.mark.parametrize("name", sorted(LAYOUTS))
def test_a_combined_statement_is_one_record_per_service(tmp_path: Path, name: str) -> None:
    text, expected = LAYOUTS[name]
    read = _read(tmp_path, text)
    result = read["extraction_result"]
    default = read["pipeline_run"]["canonical_type_id"]

    records = _records(result["items"])
    assert sorted(_seen(r, default) for r in records) == sorted(expected)
    # each record has its own number, candidate ids and highlight
    assert [r["activity_quantity"]["record_index"] for r in records] == list(range(1, len(records) + 1))
    ids = [i["candidate_id"] for i in result["items"]]
    assert len(ids) == len(set(ids))
    for record in records:
        quantity = record["activity_quantity"]
        assert quantity["source_reference"]["text_snippet"]
        assert record["activity_quantity"]["record_type"] in (GAS, ELEC)
        assert ("fuel_type" in record) == (quantity["record_type"] == GAS)
        assert ("energy_type" in record) == (quantity["record_type"] == ELEC)


def _boxed(rows: list[tuple[int, str]], tmp_path: Path) -> dict[str, Any]:
    path = tmp_path / "utility_statement.pdf"
    path.write_bytes(b"%PDF-1.4 invented")
    return PipelineOrchestrationService().process_local_document(
        str(path), "ENG-1", persist_run=False, prebuilt_parser_output=pdf(rows))


def test_one_service_on_each_page(tmp_path: Path) -> None:
    page1 = (HEADER + GAS_PART).split("\n")
    page2 = ("City Utilities Department\nAccount Number: 55-1200\n" + ELECTRIC_PART + FOOTER).split("\n")
    rows = [(1, line) for line in page1 if line] + [(2, line) for line in page2 if line]
    read = _boxed(rows, tmp_path)
    records = _records(read["extraction_result"]["items"])
    assert sorted(_seen(r, GAS) for r in records) == sorted(
        [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (ELEC, 8.45, "MWh", MARCH, "E-1044")])
    pages = {r["activity_quantity"]["record_type"]: r["activity_quantity"]["source_reference"]["page_number"]
             for r in records}
    assert pages == {GAS: 1, ELEC: 2}
    assert all(r["activity_quantity"]["source_reference"]["bounding_box"] for r in records)


ONE_RECORD = {
    "the_electric_part_has_no_usage": HEADER + GAS_PART + "Electric Service\nNo reading this period.\n" + FOOTER,
    "the_gas_part_has_no_usage": HEADER + "Natural Gas Service\nService disconnected.\n\n" + ELECTRIC_PART + FOOTER,
    "gas_bill_with_an_electric_advert": (
        HEADER + GAS_PART + "Electric Service\nSwitch to our electric plan: the typical home uses 900 kWh a month.\n"
        + FOOTER),
    "gas_bill_with_a_glossary": (
        HEADER + GAS_PART + "Glossary\nA kWh is 1,000 watts of electricity used for one hour.\n"
        "One therm equals 29.3 kWh of electricity.\nElectric heat pumps could save 2,000 kWh a year.\n" + FOOTER),
    "gas_bill_that_compares_with_electric_use": (
        HEADER + GAS_PART + "Your electric use last year: 9,900 kWh\n" + FOOTER),
    "electric_bill_with_a_gas_advert": (
        HEADER + ELECTRIC_PART + "Natural Gas\nHeat with gas and save: an average furnace uses 600 therms a year.\n"
        + FOOTER),
    "electric_bill_with_a_glossary": (
        HEADER + ELECTRIC_PART + "Glossary\nTherm: a unit of heat. 100,000 Btu is about 29.3 kWh.\n"
        "Gas usage is measured in therms.\n" + FOOTER),
}


@pytest.mark.parametrize("name", sorted(ONE_RECORD))
def test_a_bill_of_one_service_stays_one_record(tmp_path: Path, name: str) -> None:
    result = _read(tmp_path, ONE_RECORD[name])["extraction_result"]
    assert not any("record_type" in i for i in result["items"])
    assert len(_records(result["items"])) == 1


AI_ROWS = [(1, line) for line in (HEADER + GAS_PART + ELECTRIC_PART + FOOTER).split("\n") if line]


class TwoServiceAI(FakeAI):
    """A stand-in that answers about the service whose lines it was shown, and records what it was shown."""

    def __init__(self, *, electric_as_gas: str | None = None) -> None:
        super().__init__()
        self.electric_as_gas = electric_as_gas

    def structured(self, *, system: str, content: Any, output_type: Any, max_tokens: int) -> StructuredReply[Any]:
        shown = str(content)
        self.calls.append({"system": system, "content": shown})

        def at(quote: str) -> str:
            found = re.search(r"(L\d+):[^\\\n]*" + re.escape(quote), shown)
            return found.group(1) if found else "L1"

        gas = "G-7781" in shown
        meter, quantity, unit, start, end = (("G-7781", "412", "therm", "02/01/2025", "02/28/2025") if gas else
                                             ("E-1044", "8,450", "kWh", "02/03/2025", "03/02/2025"))
        period = f"Billing Period: {start} - {end}"
        readings = [rd("meter_number", meter, meter, at(meter)), rd("service_period_start", start, period, at(period)),
                    rd("service_period_end", end, period, at(period)),
                    rd("activity_quantity", quantity, quantity, at(quantity), unit)]
        if gas and self.electric_as_gas:  # a wrong answer: the other service's figure on the gas read
            readings[-1] = rd("activity_quantity", self.electric_as_gas, quantity, at(quantity), "kWh")
        data = {"document_kind": "gas_and_electricity_bill", "kind_quote": "Utility Statement", "kind_line": "L2",
                "document_values": [], "records": [{"readings": readings}]}
        if "document_kind" not in output_type.model_fields:  # the type not read AI-first: its gap fill, nothing found
            data = {"readings": []}
        return StructuredReply(outcome="ok", output=output_type.model_validate(data), model=self.model,
                               usage=TokenUsage(input_tokens=10, output_tokens=10), cost_microusd=1,
                               request_id=f"req-{len(self.calls)}", stop_reason="end_turn")


def _ai_read(tmp_path: Path, ai: TwoServiceAI, types: str) -> dict[str, Any]:
    service = PipelineOrchestrationService(
        pipeline_repository=InMemoryPipelineRunRepository(),
        ai_extraction=AiExtraction(settings=settings(ai_first_types=types), client_factory=lambda s: ai,
                                   ledger=FakeLedger()))
    path = tmp_path / "utility_statement.pdf"
    path.write_bytes(b"%PDF-1.4 invented")
    return service.process_local_document(str(path), "ENG-1", org_id=ORG, persist_run=False,
                                          prebuilt_parser_output=pdf(AI_ROWS))


@pytest.mark.parametrize("types", [f"{GAS},{ELEC}", GAS, ELEC])
def test_with_ai_on_each_service_is_read_from_its_own_lines(tmp_path: Path, types: str) -> None:
    ai = TwoServiceAI()
    read = _ai_read(tmp_path, ai, types)
    records = _records(read["extraction_result"]["items"])
    assert sorted(_seen(r, GAS) for r in records) == sorted(
        [(GAS, 41.2, "MMBtu", FEB, "G-7781"), (ELEC, 8.45, "MWh", MARCH, "E-1044")])
    assert ai.calls and not any("G-7781" in c["content"] and "E-1044" in c["content"] for c in ai.calls)
    assert read["pipeline_run"]["status"] == "completed", read["pipeline_run"].get("warnings")


@pytest.mark.parametrize("answered", ["8,450", "412"])  # the other service's figure; the gas's own, called kWh
def test_a_kwh_answered_for_the_gas_never_reaches_the_gas_record(tmp_path: Path, answered: str) -> None:
    read = _ai_read(tmp_path, TwoServiceAI(electric_as_gas=answered), f"{GAS},{ELEC}")
    gas = next(i for i in read["extraction_result"]["items"]
               if i["field_name"] == "activity_quantity" and i["record_type"] == GAS)
    assert (gas["normalized_value"], gas["unit"]) == (41.2, "MMBtu")
    assert "ai_disagrees" in gas["validation_flags"]  # still held for a person


# --- through the routes a reviewer uses ------------------------------------------------------------------------------

def _reads(tmp_path: Path, text: str | None = None) -> tuple[list[dict], list[dict]]:
    """(what is read today, the gas alone; what is read now) of one statement, as stored items of one document."""

    text = text or LAYOUTS["two_sections"][0]
    path = tmp_path / "utility_statement.txt"
    path.write_text(text)
    parsed = ParserService().parse_document(path, document_id=DOC, processing_run_id="R")
    targets = ExtractionTargetService().get_targets_for_canonical_type(GAS)
    today = ExtractionService().extract({"parser_output": parsed, "extraction_targets": targets,
                                         "evidence_id": EVIDENCE})["items"]
    run = PipelineOrchestrationService().process_local_document(
        str(path), ENGAGEMENT, persist_run=False, prebuilt_parser_output=parsed)
    def stored(item: dict) -> dict:
        tail = item["candidate_id"].split(f"::{item['field_name']}", 1)[1]
        return {**item, "document_id": DOC, "evidence_id": EVIDENCE,
                "candidate_id": f"candidate::{EVIDENCE}::{DOC}::{item['field_name']}{tail}"}

    return [stored(i) for i in today], [stored(i) for i in run["extraction_result"]["items"]]


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch) -> MemoryDriver:
    driver = MemoryDriver(monkeypatch)
    driver.setup([{"facilityId": "F1", "name": "Mill Road Works", "accountNumbers": ["55-1200"]}])
    return driver


def _counted(page: MemoryDriver) -> list[tuple[str, str, float]]:
    """(line folder, unit, quantity) of what each calculation line counts."""

    return sorted((str(line["level2_key"]), r["unit"], r["counted_quantity"])
                  for line in page.recalculated()["calculation_lines"]
                  for r in (line.get("step1") or {}).get("rows") or [])


def _amounts(page: MemoryDriver) -> list[float]:
    return sorted(q for _, _, q in _counted(page))


def test_accepting_the_gas_never_accepts_the_electricity(page: MemoryDriver, tmp_path: Path) -> None:
    _, now = _reads(tmp_path)
    page.read_again(now)
    assert _counted(page) == []
    status, body = page.accept()
    assert status == 200, body
    assert {d["candidate_id"].rsplit("::", 1)[-1] for d in page.decisions()} == {"r1"}
    assert _amounts(page) == [pytest.approx(41.2)]
    electric = [i for i in now if i["record_index"] == 2]
    status, _ = page.decide(next(i for i in electric if i["field_name"] == "activity_quantity"), "accepted", 8.45, "MWh")
    assert status == 200
    page.accept_others([i for i in electric if i["field_name"] != "activity_quantity"])
    assert _amounts(page) == [pytest.approx(8.45), pytest.approx(41.2)]
    assert len({line for line, _, _ in _counted(page)}) == 2
    status, _ = page.undo()
    assert status == 200
    assert _amounts(page) == [pytest.approx(8.45)]


def test_the_document_is_listed_under_both_lines(page: MemoryDriver, tmp_path: Path) -> None:
    _, now = _reads(tmp_path)
    page.read_again(now)
    tree = tree_api._service().tree(page.engagement, lambda record: True, {DOC: page.payload})
    under = _lines_with_docs(tree)
    assert len(under) == 2 and all(documents == [DOC] for documents in under.values()), under


def test_accept_all_takes_each_record_by_its_own_type(page: MemoryDriver, tmp_path: Path) -> None:
    _, now = _reads(tmp_path)
    page.read_again(now)
    assert page.accept_all()[0] == 200
    assert _amounts(page) == [pytest.approx(8.45), pytest.approx(41.2)]


def test_a_gas_only_read_keeps_its_accepted_values_and_the_electricity_waits(
        page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MemoryDriver, "dated", True)  # each read has its own time, as on the server
    today, now = _reads(tmp_path)
    assert not any("record_type" in i for i in today) and today[0]["record_index"] is None
    page.read_again(today)
    assert page.accept()[0] == 200
    before = _counted(page)
    assert [q for _, _, q in before] == [pytest.approx(41.2)]
    page.read_again(now)
    assert _counted(page) == before
    assert page.accept_all()[0] == 200
    assert _amounts(page) == [pytest.approx(8.45), pytest.approx(41.2)]


def test_a_value_typed_or_undone_on_one_service_leaves_the_other(page: MemoryDriver, tmp_path: Path) -> None:
    _, now = _reads(tmp_path)
    page.read_again(now)
    assert page.accept_all()[0] == 200
    electric = next(i for i in now if i["field_name"] == "activity_quantity" and i["record_index"] == 2)
    status, body = page.decide(electric, "edited", 9, "MWh")
    assert status == 200, body
    assert _amounts(page) == [pytest.approx(9), pytest.approx(41.2)]
    status, body = page.decide(electric, "rejected", None, None)
    assert status == 200, body
    assert _amounts(page) == [pytest.approx(41.2)]


def test_the_two_services_are_no_duplicate_or_overlap_of_each_other(page: MemoryDriver, tmp_path: Path) -> None:
    _, now = _reads(tmp_path)
    page.read_again(now)
    assert page.accept_all()[0] == 200
    result = page.recalculated()
    said = str(result.get("warnings")) + str([line.get("warnings") for line in result["calculation_lines"]])
    assert "overlap" not in said.lower() and "duplicate" not in said.lower(), said


TWO_GAS_METERS = (
    HEADER + "Natural Gas Service\nBilling Period: 02/01/2025 - 02/28/2025\n"
    "Meter #\tPrevious Read\tCurrent Read\tMetered Usage (Therms)\nG-7781\t10\t422\t412\nG-7782\t50\t150\t100\n\n"
    + ELECTRIC_PART + FOOTER)


@pytest.mark.parametrize("edited, counted", [(None, 51.2), (60, 60.0)])
def test_an_accepted_total_keeps_counting_for_its_own_service(
        page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edited: int | None, counted: float) -> None:
    monkeypatch.setattr(MemoryDriver, "dated", True)
    today, now = _reads(tmp_path, TWO_GAS_METERS)
    page.read_again(today)
    if edited:
        shown = page.show()
        shown["record"]["quantity"]["number"] = edited
        assert page.save(shown["record"], shown["version"])[0] == 200
    assert page.accept()[0] == 200
    assert _amounts(page) == [pytest.approx(counted)]
    page.read_again(now)
    assert _amounts(page) == [pytest.approx(counted)]
    shown = page.show()
    assert shown["accepted"] and shown["counted_in_total"] == [1, 2] and shown["other_records"] == [3]
    assert page.accept_all()[0] == 200  # the electricity waits for its own accept
    assert _amounts(page) == [pytest.approx(8.45), pytest.approx(counted)]
    assert page.undo()[0] == 200
    assert _amounts(page) == [pytest.approx(8.45)]
