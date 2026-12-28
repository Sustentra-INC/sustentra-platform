"""MVP-440: a spreadsheet, CSV file or Word table that holds two kinds of evidence (electricity and gas, side by side or one
under the other) is split into a document per kind, each typed and read on its own, the way a bundled PDF is.

Real files built here (openpyxl, CSV text), the real parser, the real rule classifier and readers (AI off, nothing paid),
in-memory stores. No network, no database."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.repositories.document_repository import InMemoryDocumentRepository
from backend.app.services import document_audit
from backend.app.services import document_split as ds
from backend.app.services import table_layout as tl
from backend.app.services.document_processing_service import DocumentProcessingService, RunParams
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.services.stationary_combustion_extractor import Cell, Row
from backend.tools.accuracy.runner import build_service
from backend.app.repositories.processing_run_repository import InMemoryProcessingRunRepository

ORG = "aaaaaaaa-0000-4000-8000-00000000000a"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
ELEC, GAS = "CT-S2-ELEC", "CT-S1-FUELQTY"
MONTHS = [f"2025-{m:02d}-01" for m in range(1, 7)]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def workbook(sheets: dict[str, list[list[Any]]], merges: tuple[str, ...] = ()) -> bytes:
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
        for merged in merges:
            sheet.merge_cells(merged)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def wide_rows(title: str = "Tamarack Brewery - utility log H1 2025") -> list[list[Any]]:
    """Months down, electricity and gas across, a merged group cell over each pair, a demand column and degree days that are
    no usage, and a total row."""

    rows: list[list[Any]] = [[title], ["Month", "Electricity", None, "Natural gas", None],
                             [None, "Usage (kWh)", "Peak demand (kW)", "Usage (therm)", "Heating degree days"]]
    for i, month in enumerate(MONTHS):
        rows.append([month, 1000 + i, 70 + i, 100 + i, 900 - i])
    rows.append(["Total", 6015, None, 615, None])
    return rows


WIDE_MERGES = ("A2:A3", "B2:C2", "D2:E2")


class Plant:
    """The real pipeline (rules only) behind the real processing service, over in-memory stores."""

    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch, repository: Any = None) -> None:
        self.pipeline, _ = build_service()
        storage = LocalStorageService(tmp / "uploads")
        self.uploads = DocumentUploadService(storage_service=storage, document_repository=repository or InMemoryDocumentRepository())
        self.runs = InMemoryProcessingRunRepository(lambda: NOW)
        self.service = DocumentProcessingService(self.runs, self.uploads, self.pipeline, storage, worker_id="reader:1")
        self.events: list[dict[str, Any]] = []
        monkeypatch.setattr(document_audit, "write_audit_event_in_own_transaction", self.events.append)

    def upload(self, data: bytes, name: str, mime: str, **extra: Any) -> dict:
        return self.uploads.upload_document(engagement_id="ENG-1", file_name=name, content=data, mime_type=mime,
                                            document_role="source_evidence", uploaded_by="reader@example.com",
                                            org_id=ORG, batch_id="B-1", **extra)

    def read(self, document: dict, **params: Any) -> Any:
        run, _ = self.service.request(document=document, org_id=ORG, requested_by="reader@example.com",
                                      params=RunParams(**params))
        started = self.runs.start(run, "reader:1", 600)
        assert started is not None
        outcome = self.service.execute(started, resume=False)
        return self.service.finish(started, outcome, retry=False), outcome

    def children(self, parent: dict) -> list[dict]:
        return self.uploads.list_children(parent["document_id"])

    def run_of(self, document_id: str) -> dict:
        run = self.pipeline.latest_run_for_document({"document_id": document_id})
        assert run is not None
        return run

    def items(self, document_id: str) -> list[dict]:
        results = self.pipeline._extraction_result_repository.list_by_document(document_id)  # noqa: SLF001
        return list(results[-1]["items"]) if results else []

    def records(self, document_id: str) -> list[dict[str, Any]]:
        """One dict per record: field name -> normalized value."""

        by_index: dict[Any, dict[str, Any]] = {}
        for item in self.items(document_id):
            by_index.setdefault(item.get("record_index"), {})[item["field_name"]] = item.get("normalized_value")
        return [by_index[k] for k in sorted(by_index, key=lambda k: -1 if k is None else k)
                if by_index[k].get("activity_quantity") is not None]


@pytest.fixture
def plant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Plant:
    return Plant(tmp_path, monkeypatch)


def mixed_sheet(plant: Plant, name: str = "brewery_log.xlsx") -> dict:
    return plant.upload(workbook({"Brewery log": wide_rows()}, WIDE_MERGES), name, XLSX)


# --- the split -------------------------------------------------------------------------------------------------------
def test_a_sheet_with_electricity_and_gas_side_by_side_becomes_two_documents_each_read_on_its_own(plant: Plant) -> None:
    parent = mixed_sheet(plant)
    finished, outcome = plant.read(parent)
    assert finished.status == "completed" and outcome.status == "completed"
    children = plant.children(parent)
    types = {plant.run_of(c["document_id"])["canonical_type_id"]: c for c in children}
    assert set(types) == {ELEC, GAS}
    assert all(c["parent_document_id"] == parent["document_id"] and c["parent_pages"] is None for c in children)
    assert all(c["parent_attachment_key"] == f"table:{t}" for t, c in types.items())
    assert all(c["batch_id"] == "B-1" and c["org_id"] == ORG and c["engagement_id"] == "ENG-1" for c in children)
    assert [c["file_name"] for c in children] == ["brewery_log_part_1.xlsx", "brewery_log_part_2.xlsx"]
    # the parent is halted with a plain sentence and counts nothing; the parts count the six months each, period and place kept
    run = plant.run_of(parent["document_id"])
    assert run["halt_reason"]["code"] == ds.HALT_SPLIT and run["status"] == "partial"
    assert run["halt_reason"]["message"] == (
        "This file holds 2 kinds of evidence, each added as a document of its own and read on its own: "
        "Stationary Fuel Consumption Record (6 readings), Purchased Electricity Consumption Record (6 readings).")
    assert plant.items(parent["document_id"]) == []
    electricity, gas = plant.records(types[ELEC]["document_id"]), plant.records(types[GAS]["document_id"])
    assert [r["activity_quantity"] for r in electricity] == pytest.approx([(1000 + i) / 1000 for i in range(6)])
    assert {r["activity_unit"] for r in electricity} == {"MWh"}
    assert [r["activity_quantity"] for r in gas] == pytest.approx([(100 + i) / 10 for i in range(6)])  # therms in MMBtu
    for records in (electricity, gas):
        assert [r["service_period_start"] for r in records] == [f"2025-{m:02d}-01" for m in range(1, 7)]
        assert [r["service_period_end"] for r in records] == ["2025-01-31", "2025-02-28", "2025-03-31", "2025-04-30",
                                                              "2025-05-31", "2025-06-30"]
        pass
    # the title's place is a weak claim (0.5). The electricity part carries it as the whole file reads it (as weak); the gas
    # records the whole file never read get none, because the whole file does not assign that place at 0.7 or more
    assert {r["facility_name"] for r in electricity} == {"Tamarack Brewery"}
    assert {r["facility_name"] for r in gas} == {None}
    assert {r["fuel_type"] for r in gas} == {"natural_gas"}


def test_nothing_is_counted_twice_between_the_parts(plant: Plant) -> None:
    """The six months of each kind are read once: the total row, the demand column and the degree days are in no part."""

    parent = mixed_sheet(plant)
    plant.read(parent)
    children = plant.children(parent)
    quantities = sorted(round(r["activity_quantity"], 6) for c in children for r in plant.records(c["document_id"]))
    expected = sorted([round((1000 + i) / 1000, 6) for i in range(6)] + [round((100 + i) / 10, 6) for i in range(6)])
    assert quantities == expected  # 12 readings, none of the 70-ish kW, the 900-ish degree days or the totals
    for child in children:
        stored = plant.uploads.storage_service.resolve_storage_uri(child["storage_uri"])
        cells = [c.value for sheet in openpyxl.load_workbook(stored) for row in sheet.iter_rows() for c in row]
        assert not {"Total", "Peak demand (kW)", "Heating degree days"} & {str(v) for v in cells}
    # a part holds one kind: the electricity part has no therm, the gas part no kWh
    texts = {}
    for child in children:
        stored = plant.uploads.storage_service.resolve_storage_uri(child["storage_uri"])
        texts[plant.run_of(child["document_id"])["canonical_type_id"]] = " ".join(
            str(c.value) for sheet in openpyxl.load_workbook(stored) for row in sheet.iter_rows() for c in row)
    assert "kWh" in texts[ELEC] and "therm" not in texts[ELEC]
    assert "therm" in texts[GAS] and "kWh" not in texts[GAS]


def test_each_part_is_audited_with_its_parent(plant: Plant) -> None:
    parent = mixed_sheet(plant)
    plant.read(parent)
    uploaded = [e for e in plant.events if e["event_type"] == "document_uploaded"]
    assert len(uploaded) == 2
    assert all(e["metadata"]["via"] == "table_split" and e["metadata"]["parent_document_id"] == parent["document_id"]
               and e["metadata"]["automatic"] is True for e in uploaded)


def test_a_csv_in_long_format_is_split_by_its_own_rows_and_keeps_the_facility_and_period_of_each(plant: Plant) -> None:
    text = "Facility;Period start;Period end;Energy;Quantity;Unit\n" + "\n".join(
        f"{site};01.{m:02d}.2025;{day}.{m:02d}.2025;{kind};{quantity};{unit}"
        for m, day in ((1, 31), (2, 28)) for site in ("Alpha Plant", "Beta Plant")
        for kind, quantity, unit in (("Electricity", f"{m}0.500,5", "kWh"), ("Natural gas", f"{m}.250,0", "therm")))
    parent = plant.upload(text.encode("utf-8-sig"), "energy_long.csv", "text/csv")
    plant.read(parent)
    children = plant.children(parent)
    by_type = {plant.run_of(c["document_id"])["canonical_type_id"]: c for c in children}
    assert set(by_type) == {ELEC, GAS}
    elec, gas = plant.records(by_type[ELEC]["document_id"]), plant.records(by_type[GAS]["document_id"])
    assert len(elec) == len(gas) == 4
    assert [(r["facility_name"], r["service_period_start"], r["service_period_end"]) for r in elec] == [
        ("Alpha Plant", "2025-01-01", "2025-01-31"), ("Beta Plant", "2025-01-01", "2025-01-31"),
        ("Alpha Plant", "2025-02-01", "2025-02-28"), ("Beta Plant", "2025-02-01", "2025-02-28")]
    assert [r["activity_quantity"] for r in elec] == pytest.approx([10.5005, 10.5005, 20.5005, 20.5005])
    assert [r["activity_quantity"] for r in gas] == pytest.approx([125.0, 125.0, 225.0, 225.0])  # 1,250 and 2,250 therm in MMBtu


def test_a_re_read_of_the_parent_finds_its_parts_and_makes_none(plant: Plant) -> None:
    parent = mixed_sheet(plant)
    plant.read(parent)
    before = [c["document_id"] for c in plant.children(parent)]
    events = len(plant.events)
    finished, _ = plant.read(parent)
    assert finished.status == "completed"
    assert [c["document_id"] for c in plant.children(parent)] == before and len(plant.events) == events
    assert plant.run_of(parent["document_id"])["halt_reason"]["code"] == ds.HALT_SPLIT
    assert plant.items(parent["document_id"]) == []


def test_a_part_that_cannot_be_made_rolls_the_others_back_and_the_file_is_read_whole(plant: Plant, monkeypatch: pytest.MonkeyPatch) -> None:
    parent = mixed_sheet(plant)
    real, calls = plant.uploads.upload_document, {"n": 0}

    def flaky(**kw: Any) -> dict:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("store down")
        return real(**kw)

    monkeypatch.setattr(plant.uploads, "upload_document", flaky)
    plant.read(parent)
    children = plant.children(parent)
    assert len(children) == 1 and children[0]["split_retired"] is True and children[0]["exact_duplicate_of"] == parent["document_id"]
    assert not ds.is_table_part(children[0])  # its key is freed
    assert plant.run_of(parent["document_id"])["halt_reason"] is None or plant.run_of(parent["document_id"])["halt_reason"]["code"] != ds.HALT_SPLIT
    # the next read makes both parts, and the retired one is counted nowhere
    plant.read(parent)
    active = [c for c in plant.children(parent) if ds.is_table_part(c)]
    assert len(active) == 2 and len({c["parent_attachment_key"] for c in active}) == 2
    assert plant.run_of(parent["document_id"])["halt_reason"]["code"] == ds.HALT_SPLIT


def test_a_part_of_a_kind_the_file_no_longer_holds_is_retired(plant: Plant, monkeypatch: pytest.MonkeyPatch) -> None:
    parent = mixed_sheet(plant)
    plant.read(parent)
    real = plant.pipeline.plan_table_split
    other = "CT-S1-MOBFUEL"

    def changed(**kw: Any) -> list[ds.TablePart] | None:
        parts = real(**kw)
        assert parts is not None
        return [parts[0] if parts[0].type_id == ELEC else parts[1], ds.TablePart(other, "x_part_3.xlsx", parts[0].content, 6)]

    monkeypatch.setattr(plant.pipeline, "plan_table_split", changed)
    plant.read(parent)
    children = plant.children(parent)
    assert sorted(c["parent_attachment_key"] for c in children if ds.is_table_part(c)) == [f"table:{other}", f"table:{ELEC}"]
    retired = [c for c in children if c.get("split_retired")]
    assert len(retired) == 1 and retired[0]["exact_duplicate_of"] == parent["document_id"]


def test_a_part_is_never_split_again(plant: Plant) -> None:
    parent = mixed_sheet(plant)
    plant.read(parent)
    child = plant.children(parent)[0]
    plant.read(child)
    assert plant.uploads.list_children(child["document_id"]) == []


def test_a_file_the_user_gave_a_type_is_not_split(plant: Plant) -> None:
    parent = mixed_sheet(plant)
    plant.read(parent, canonical_type_id_override=ELEC)
    assert plant.children(parent) == []


def test_two_sheets_whose_parts_would_name_the_tab_as_the_facility_are_not_cut(plant: Plant) -> None:
    """The part's reader names the tab ("Brewery log"), a place the whole file never assigned: nothing is cut."""

    other = [[c + 5 if isinstance(c, int) else c for c in row] for row in wide_rows("Tamarack Taproom - utility log H1 2025")]
    parent = plant.upload(workbook({"Brewery log": wide_rows(), "Taproom log": other}, WIDE_MERGES), "two_plants.xlsx", XLSX)
    plant.read(parent)
    assert plant.children(parent) == []


def test_a_consolidated_sheet_that_repeats_the_others_is_not_read_in_the_parts(plant: Plant) -> None:
    rows = wide_rows()
    consolidated = [["Consolidated - all sites"], *rows[1:]]
    parent = plant.upload(workbook({"Brewery log": rows, "Consolidated": consolidated}, WIDE_MERGES), "with_total.xlsx", XLSX)
    plant.read(parent)
    for child in plant.children(parent):
        assert len(plant.records(child["document_id"])) == 6


@pytest.mark.parametrize(("tab", "title"), [
    ("Halvorsen Industries", None), ("Acme Holdings LLC", None), ("Fresno & Reno", None), ("Pacific Northwest", None),
    ("Data", "Western Region - utilities H1 2025"), ("Data", "Building log H1 2025"), ("Taproom H2", None)])
def test_a_weak_place_from_a_tab_or_a_title_is_never_a_facility_in_a_part(plant: Plant, tab: str, title: str | None) -> None:
    """The tab name (0.4) and a title (0.5) are weak claims. A part never reads them as a facility the whole file did not."""

    rows: list[list[Any]] = [[title]] if title else []
    rows += [["Month", "Natural gas", "Electricity"], [None, "therm", "kWh"], *[[m, 100 + i, 1000 + i] for i, m in enumerate(MONTHS)]]
    parent = plant.upload(workbook({tab: rows}), "log.xlsx", XLSX)
    plant.read(parent)
    for child in plant.children(parent):
        stored = plant.uploads.storage_service.resolve_storage_uri(child["storage_uri"])
        header = [str(c.value) for sheet in openpyxl.load_workbook(stored) for row in sheet.iter_rows() for c in row]
        facilities = {str(r.get("facility_name")).lower() for r in plant.records(child["document_id"]) if r.get("facility_name")}
        assert "Facility" not in header  # a weak tab or title name (0.4 / 0.5) is never a Facility column
        assert facilities <= parent_facilities(plant, parent)  # never a place the file as it stands does not assign
        # a part names a place only where the whole file, read as that very type, names it for the same records
        kind = plant.run_of(child["document_id"])["canonical_type_id"]
        stored_parent = plant.uploads.storage_service.resolve_storage_uri(parent["storage_uri"])
        whole = plant.pipeline._parser_service.parse_document(file_path=str(stored_parent), document_id="p",  # noqa: SLF001
                                                              processing_run_id="r", mime_type=XLSX, org_id=None)
        assert facilities <= {r[4] for r in plant.pipeline._reading_of(whole, kind) or [] if r[4]}  # noqa: SLF001


def parent_facilities(plant: Plant, parent: dict) -> set[str]:
    stored = plant.uploads.storage_service.resolve_storage_uri(parent["storage_uri"])
    output = plant.pipeline._parser_service.parse_document(file_path=str(stored), document_id="p", processing_run_id="r",  # noqa: SLF001
                                                          mime_type=XLSX, org_id=None)
    return {r[4] for t in ("CT-S2-ELEC", "CT-S1-FUELQTY") for r in plant.pipeline._reading_of(output, t) or [] if r[4]}  # noqa: SLF001


# --- never split: the file is read as it is today ----------------------------------------------------------------------
def _read_whole(plant: Plant, data: bytes, name: str, mime: str = XLSX) -> dict:
    parent = plant.upload(data, name, mime)
    plant.read(parent)
    assert plant.children(parent) == []
    assert plant.run_of(parent["document_id"])["halt_reason"] is None or (
        plant.run_of(parent["document_id"])["halt_reason"]["code"] != ds.HALT_SPLIT)
    return parent


def sheet(header: list[str], rows: list[list[Any]], title: str = "Plant A usage") -> bytes:
    return workbook({"Sheet1": [[title], header, *rows]})


def test_a_ghg_summary_with_co2e_columns_is_never_split(plant: Plant) -> None:
    data = sheet(["Month", "Electricity (kWh)", "Natural gas (therm)", "Emissions (tCO2e)"],
                 [[m, 1000 + i, 100 + i, 5.5 + i] for i, m in enumerate(MONTHS)], "Company GHG summary - Scope 1 and 2")
    _read_whole(plant, data, "ghg_summary.xlsx")


def test_a_table_of_one_kind_is_never_split(plant: Plant) -> None:
    data = workbook({"Sheet1": [["Month", "North (kWh)", "South (kWh)"], *[[m, 1000 + i, 2000 + i] for i, m in enumerate(MONTHS)]]})
    _read_whole(plant, data, "electricity_only.xlsx")


def test_electricity_with_steam_is_not_split_because_steam_is_no_part(plant: Plant) -> None:
    _read_whole(plant, sheet(["Month", "Electricity (kWh)", "Steam (MMBtu)"], [[m, 1000 + i, 50 + i] for i, m in enumerate(MONTHS)]),
                "elec_steam.xlsx")


def test_a_column_whose_unit_and_name_disagree_creates_nothing(plant: Plant) -> None:
    """"Natural gas (kWh)" is neither: with it gone the file holds one kind, so it is read whole."""

    _read_whole(plant, sheet(["Month", "Electricity (kWh)", "Natural gas (kWh)"],
                             [[m, 1000 + i, 50 + i] for i, m in enumerate(MONTHS)]), "elec_gas_kwh.xlsx")


def test_a_fuel_whose_use_is_not_told_is_no_part(plant: Plant) -> None:
    """Diesel with no equipment or vehicle named is held, as a table of diesel alone is: no part is made for it."""

    _read_whole(plant, sheet(["Month", "Electricity (kWh)", "Diesel (gal)"], [[m, 1000 + i, 50 + i] for i, m in enumerate(MONTHS)]),
                "elec_diesel.xlsx")


def test_a_long_row_whose_stream_and_unit_disagree_makes_no_part_of_the_stream(plant: Plant) -> None:
    text = "Facility,Period,Energy,Quantity,Unit\n" + "\n".join(
        f"Alpha Plant,2025-{m:02d},Natural gas,{m}00,kWh" for m in range(1, 4))
    text += "\nAlpha Plant,2025-01,Electricity,5000,kWh"
    parent = plant.upload(text.encode(), "mixed_units.csv", "text/csv")
    plant.read(parent)
    assert plant.children(parent) == []


def test_a_document_whose_rules_say_it_is_something_else_is_not_split(plant: Plant) -> None:
    rows = [["Boiler", "Make", "Fuel", "Rating"], ["B-1", "Cleaver", "Natural gas", "10 MMBtu/h"], ["B-2", "Cleaver", "Propane", "5"]]
    parent = plant.upload(workbook({"Equipment list": rows}), "equipment_list.xlsx", XLSX)
    plant.read(parent)
    assert plant.children(parent) == []


def test_a_pdf_and_a_text_file_are_not_looked_at_as_tables(plant: Plant) -> None:
    assert plant.pipeline.plan_table_split(local_file_path=__file__, document_id="d", engagement_id="e", org_id=ORG,
                                           mime_type="text/x-python", file_name="x.py") is None
    pdf = Path(__file__).parent / "does_not_exist.pdf"
    assert plant.pipeline.plan_table_split(local_file_path=str(pdf), document_id="d", engagement_id="e", org_id=ORG,
                                           mime_type="application/pdf", file_name="x.pdf") is None


# --- the planner -------------------------------------------------------------------------------------------------------
def planned(plant: Plant, data: bytes, name: str) -> list[ds.TablePart] | None:
    path = plant.uploads.storage_service.save_upload(
        file_name=name, content=data, engagement_id="E", evidence_id="V", document_id="D", owner=ORG)
    stored = plant.uploads.storage_service.resolve_storage_uri(path["storage_uri"])
    return plant.pipeline.plan_table_split(local_file_path=str(stored), document_id="D", engagement_id="E", org_id=ORG,
                                           mime_type=None, file_name=name)


def test_the_planner_gives_parts_in_a_fixed_order_with_neutral_names(plant: Plant) -> None:
    parts = planned(plant, workbook({"Brewery log": wide_rows()}, WIDE_MERGES), "My Log.xlsx")
    assert parts is not None
    assert [p.type_id for p in parts] == [GAS, ELEC] and [p.records for p in parts] == [6, 6]
    assert [p.file_name for p in parts] == ["My_Log_part_1.xlsx", "My_Log_part_2.xlsx"]  # no kind in a name
    assert [p.key for p in parts] == [f"table:{GAS}", f"table:{ELEC}"]


def test_the_planner_gives_nothing_for_a_table_that_cannot_be_cut_back_to_what_it_says(plant: Plant) -> None:
    # the part of gas alone has one quantity column, no facility and no title naming a place: its reader would not read it
    # as the layout does, so the file is read whole
    rows = [["Month", "Electricity (kWh)", "Natural gas (therm)"], *[[m, 1000 + i, 100 + i] for i, m in enumerate(MONTHS)]]
    assert planned(plant, workbook({"Sheet1": rows}), "no_place.xlsx") is None


# --- the cut, as a pure function ---------------------------------------------------------------------------------------
def _rows(grid: list[list[Any]], sheet_name: str | None = "S") -> list[Row]:
    rows = []
    for n, values in enumerate(grid, start=1):
        cells = [Cell(text=str(v), page=None, box=None, block_id="x", source_reference_id=None, confidence=None, order=n * 100 + c,
                      column=c) for c, v in enumerate(values, start=1) if v not in (None, "")]
        rows.append(Row(cells=cells, page=None, index=n - 1, sheet=sheet_name, sheet_row=n))
    return rows


def _kind(record: Any) -> str | None:
    unit = str(record.unit_raw or "")
    return {"kWh": "e", "therm": "g"}.get(unit)


def test_split_by_kind_gives_each_kind_its_cells_only() -> None:
    grid = [["Site A utilities"], ["Month", "Electricity (kWh)", "Gas (therm)", "Cost ($)"],
            ["2025-01", "1,000", "100", "55"], ["2025-02", "1,100", "110", "56"], ["Total", "2,100", "210", "111"]]
    parts = tl.split_by_kind(_rows(grid), _kind)
    assert set(parts) == {"e", "g"}
    assert [len(p.expected) for p in parts.values()] == [2, 2]
    flat = {k: [v for sheet in p.sheets for row in sheet.rows for v in row] for k, p in parts.items()}
    assert 1000 in flat["e"] and 100 not in flat["e"] and 55 not in flat["e"] and "Total" not in flat["e"]
    assert 100 in flat["g"] and 1000 not in flat["g"]
    # every part keeps the period (as a start and an end) and the place, and is a table of its own
    for p in parts.values():
        rows = p.sheets[0].rows
        assert any("Period start" in r and "Period end" in r for r in rows)
        assert not any("Facility" in r for r in rows)  # a weak place is never written as a Facility column
        assert ["Site A utilities"] in [[v for v in r if v] for r in rows]  # the title line goes with the part


def test_split_by_kind_with_one_kind_gives_nothing() -> None:
    grid = [["Month", "North (kWh)", "South (kWh)"], ["2025-01", "1", "2"], ["2025-02", "3", "4"]]
    assert tl.split_by_kind(_rows(grid), _kind) == {}


def test_a_reading_no_kind_takes_goes_into_no_part() -> None:
    grid = [["Plant utilities"], ["Month", "Electricity (kWh)", "Gas (therm)", "Water (gal)"],
            ["2025-01", "1000", "100", "9999"], ["2025-02", "1100", "110", "9998"]]

    def kind(record: Any) -> str | None:
        return None if record.unit_raw == "gal" else _kind(record)

    parts = tl.split_by_kind(_rows(grid), kind)
    assert all(9999 not in row and 9998 not in row for p in parts.values() for sheet in p.sheets for row in sheet.rows)


# --- the sentence and the names ---------------------------------------------------------------------------------------
def test_a_file_that_is_not_cut_is_not_even_looked_up(plant: Plant, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    real = plant.uploads.list_children
    monkeypatch.setattr(plant.uploads, "list_children", lambda i: (seen.append(i), real(i))[1])
    data = workbook({"Sheet1": [["Month", "North (kWh)", "South (kWh)"], *[[m, 1000 + i, 2000 + i] for i, m in enumerate(MONTHS)]]})
    parent = plant.upload(data, "electricity_only.xlsx", XLSX)
    plant.read(parent)
    assert seen == []


def test_a_file_whose_parts_exist_is_never_read_whole_again_even_if_it_would_not_be_cut_now(
        plant: Plant, monkeypatch: pytest.MonkeyPatch) -> None:
    parent = mixed_sheet(plant)
    plant.read(parent)
    before = [c["document_id"] for c in plant.children(parent)]
    monkeypatch.setattr(plant.pipeline, "plan_table_split", lambda **kw: None)
    finished, _ = plant.read(parent)
    assert finished.status == "completed"
    assert [c["document_id"] for c in plant.children(parent)] == before
    run = plant.run_of(parent["document_id"])
    assert run["halt_reason"]["code"] == ds.HALT_SPLIT
    assert run["halt_reason"]["message"] == "This file holds 2 kinds of evidence, each added as a document of its own and read on its own."
    assert plant.items(parent["document_id"]) == []


@pytest.mark.parametrize("hostile", ["=HYPERLINK(\"http://x\")", "+1+1", "-2+3", "@SUM(A1)", "\tcmd", "\rcmd"])
def test_a_part_never_holds_a_live_formula(hostile: str) -> None:
    """A client's cell that starts with = + - @ tab or CR is written as text. Numbers stay numbers."""

    data = ds.table_part_bytes([tl.PartSheet("S", [[hostile, "plain", 12, 2.5, None]])])
    sheet = openpyxl.load_workbook(io.BytesIO(data)).active
    first, second, third, fourth = sheet[1][:4]
    assert (first.value, first.data_type) == (hostile, "s") and second.data_type == "s"
    assert (third.value, third.data_type) == (12, "n") and (fourth.value, fourth.data_type) == (2.5, "n")


def test_a_hostile_facility_in_a_long_csv_is_text_in_the_saved_parts(plant: Plant) -> None:
    text = "Facility;Period start;Period end;Energy;Quantity;Unit\n" + "\n".join(
        f"=1+1;01.{m:02d}.2025;{day}.{m:02d}.2025;{kind};{q};{unit}" for m, day in ((1, 31), (2, 28))
        for kind, q, unit in (("Electricity", "1.000,5", "kWh"), ("Natural gas", "250,0", "therm")))
    parent = plant.upload(text.encode("utf-8-sig"), "hostile.csv", "text/csv")
    plant.read(parent)
    for child in plant.children(parent):
        stored = plant.uploads.storage_service.resolve_storage_uri(child["storage_uri"])
        cells = [c for sheet in openpyxl.load_workbook(stored) for row in sheet.iter_rows() for c in row if c.value is not None]
        assert not any(c.data_type == "f" for c in cells)
        assert any(c.value == "=1+1" and c.data_type == "s" for c in cells) or not plant.children(parent)


def test_part_file_names_are_plain_and_never_say_a_kind() -> None:
    assert ds.table_part_file_name("Brewery log 2025.xlsx", "part 1") == "Brewery_log_2025_part_1.xlsx"
    assert ds.table_part_file_name("energy;long.csv", "part 2") == "energy_long_part_2.xlsx"
    assert ds.table_part_file_name("", "part 1") == "document_part_1.xlsx"
    assert ds.table_part_file_name("Расход 2025.xlsx", "part 1") == "Расход_2025_part_1.xlsx"


def test_the_message_names_types_in_words_and_counts_readings() -> None:
    parts = [ds.TablePart(ELEC, "a.xlsx", b"x", 1), ds.TablePart(GAS, "b.xlsx", b"y", 12)]
    text = ds.table_message(parts, {ELEC: "Electricity", GAS: "Gas"}.__getitem__)
    assert text == ("This file holds 2 kinds of evidence, each added as a document of its own and read on its own: "
                    "Electricity (1 reading), Gas (12 readings).")
    assert ds.is_table_part({"parent_attachment_key": f"table:{ELEC}"}) and not ds.is_table_part({"parent_attachment_key": "1:abc"})
    assert not ds.is_table_part({})


def test_a_retired_part_cannot_be_restored_as_not_a_duplicate_and_never_counts() -> None:
    from backend.app.services.reviewed_evidence import add_exact_copies, exact_copies, set_aside_reason, superseded_ids

    docs = [{"document_id": "P"}, {"document_id": "R", "exact_duplicate_of": "P", "split_retired": True},
            {"document_id": "C", "exact_duplicate_of": "P"}]
    copies = exact_copies(docs)
    assert copies == {"R": "retired:P", "C": "P"}
    restore = {"kind": "not_duplicate", "otherDocumentId": "P"}
    for decisions in ({}, {"R": {"relationships": [restore]}, "C": {"relationships": [restore]}},
                      {"P": {"disposition": "withdrawn"}}):  # a restore, or the original withdrawn: a retired part still counts nowhere
        out = add_exact_copies(decisions, copies)
        assert set_aside_reason(out, "R", superseded_ids(out)) == "duplicate"
        assert [r for r in out["R"]["relationships"] if r["kind"] == "not_duplicate"] == []
    # an ordinary exact copy is still restorable
    out = add_exact_copies({"C": {"relationships": [restore]}}, copies)
    assert set_aside_reason(out, "C", superseded_ids(out)) is None
