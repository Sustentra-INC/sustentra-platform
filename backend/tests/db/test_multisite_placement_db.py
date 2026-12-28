"""A spreadsheet of two sites is placed row by row, never on one facility for the whole file (staging, build c76eefbd).

Found on staging: a long-format energy workbook (Facility | Month | Energy | Quantity | Unit, rows for two Setup
facilities) showed every row on the first site. The rule readers read each row's own facility and the recalculation
placed each record by it; what put the whole file on one site was a document-level facility laid over the records:

* the Evidence tree row of a place that is not a facility's line (General, a block, unassigned) took the facility of
  its FIRST record for every record in it, so the file was listed (and filtered) under Site A only, and a move of that
  row put Site B's rows on Site A's line;
* a facility chosen for the whole document (``POST /documents/{id}/facility``, which is also how Sustentra's AI
  suggestion is taken) won over every record's own row, so Site B's rows were placed on Site A;
* a request reply's file was suggested onto the line of its first record.

Built through the real app on Postgres (the ``_halvorsen_world`` harness): upload, processing run (rules only), "Accept
all", then the Evidence tree and the recalculation. Every record's line is checked against the facility its own row
names. The AI world injects what Sustentra's AI stores (a facility suggestion for the document, a different facility
read on every row, a fuel read only by the AI) through test doubles: no AI is called.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import copy
import io
import os
from collections.abc import Iterator
from typing import Any

import pytest

pytest.importorskip("asyncpg")
pytest.importorskip("httpx")
openpyxl = pytest.importorskip("openpyxl")

import httpx  # noqa: E402

from backend.app.core import db  # noqa: E402
from backend.app.core.config import Settings  # noqa: E402
from backend.app.main import create_app  # noqa: E402
from backend.app.services.ai_extraction import AI_DISAGREES, AI_SUGGESTED, AiExtraction, AssistOutcome  # noqa: E402
from backend.app.services.ai_facility import AiFacility, FacilitySuggestion  # noqa: E402
from backend.app.services.reviewed_evidence import _norm_text  # noqa: E402
from backend.app.services.sessions import SESSION_COOKIE  # noqa: E402
from backend.tests.conftest import one_line_per_facility  # noqa: E402
from backend.tests.db import _halvorsen_world as hw  # noqa: E402

pytestmark = pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") and os.environ.get("TEST_APP_DATABASE_URL")),
    reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set",
)

A, B = "Northgate Plant", "Southbay Warehouse"
FACILITY_OF = {_norm_text(A): "F-A", _norm_text(B): "F-B"}
SETUP: dict[str, Any] = {
    "facilities": [
        {"facilityId": "F-A", "name": A, "address": "100 North Rd, Akron, OH", "gridRegion": "RFCW"},
        {"facilityId": "F-B", "name": B, "address": "200 South St, Dayton, OH", "gridRegion": "RFCW"},
    ],
    "assuranceLevel": "Limited",
}
MONTHS = ("Jan 2025", "Feb 2025", "Mar 2025")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

LONG = "Energy_Use_by_Site_2025.xlsx"  # the staging shape: Facility | Month | Energy | Quantity | Unit
WIDE = "Electricity_by_Site_Wide_2025.xlsx"  # one column per site
CSV = "Gas_by_Site_2025.csv"
MIXED = "Mixed_Energy_by_Site_2025.xlsx"  # electricity and gas rows: split into one document per kind at upload
OIL = "Fuel_Oil_by_Site_2025.xlsx"  # "Fuel Oil" names no one EPA fuel: its records wait in Stationary's General


def _xlsx(rows: list[list[Any]]) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Energy"
    for row in rows:
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _long(energy: str, unit: str, base: int) -> list[list[Any]]:
    rows: list[list[Any]] = [["Facility", "Month", "Energy", "Quantity", "Unit"]]
    for site, offset in ((A, 0), (B, 4000)):
        rows += [[site, month, energy, base + offset + i, unit] for i, month in enumerate(MONTHS)]
    return rows


def _files() -> dict[str, tuple[bytes, str]]:
    mixed: list[list[Any]] = [["Facility", "Month", "Energy", "Quantity", "Unit"]]
    for site, offset in ((A, 0), (B, 4000)):
        for i, month in enumerate(MONTHS):
            mixed += [[site, month, "Electricity", 3000 + offset + i, "kWh"],
                      [site, month, "Natural Gas", 300 + offset // 10 + i, "therms"]]
    wide = [["Month", f"{A} (kWh)", f"{B} (kWh)"]] + [[m, 2000 + i, 6000 + i] for i, m in enumerate(MONTHS)]
    gas = "\n".join(["Facility,Month,Energy,Quantity,Unit"] + [
        f"{site},{month},Natural Gas,{base + i},therms"
        for site, base in ((A, 100), (B, 500)) for i, month in enumerate(MONTHS)]) + "\n"
    return {LONG: (_xlsx(_long("Electricity", "kWh", 1000)), XLSX), WIDE: (_xlsx(wide), XLSX),
            CSV: (gas.encode(), "text/csv"), MIXED: (_xlsx(mixed), XLSX), OIL: (_xlsx(_long("Fuel Oil", "gal", 700)), XLSX)}


# --- Sustentra's AI, as the pipeline stores what it read (doubles: nothing is called) ---------------------------------
def _ai_assist(self: AiExtraction, **kwargs: Any) -> AssistOutcome:
    """Sustentra's AI read Site A on every row (stored as a disagreement on the rules' facility, with the AI's value as
    the alternative) and, on the gas CSV, the fuel the rules are taken to have missed (stored as an AI suggestion that
    waits for a person)."""

    result = copy.deepcopy(kwargs["extraction_result"])
    gas = str(kwargs.get("file_name") or "") == CSV
    for item in result.get("items") or []:
        if item.get("field_name") == "facility_name" and item.get("normalized_value") is not None:
            item["validation_flags"] = [*(item.get("validation_flags") or []), AI_DISAGREES]
            item["ai_alternative"] = {"value": A, "unit": None, "source_reference": item.get("source_reference")}
        if gas and item.get("field_name") == "fuel_type":
            item["validation_flags"] = [*(item.get("validation_flags") or []), AI_SUGGESTED]
    return AssistOutcome(result)


def _ai_facility(self: AiFacility, **kwargs: Any) -> FacilitySuggestion:
    """Sustentra's AI suggests Site A for the whole document, whatever it holds."""

    return FacilitySuggestion("F-A", A, "line", reason="The file names Northgate Plant.")


# --- the world ------------------------------------------------------------------------------------------------------
async def _build(*, place_on_a: tuple[str, ...] = ()) -> dict[str, Any]:
    await hw._seed()
    engine = db.create_engine(hw.APP_URL or "", pool_size=2, max_overflow=0)
    app = create_app(Settings(environment="test", git_sha="t", ALLOWED_ORIGINS=hw.ORIGIN))  # type: ignore[call-arg]
    sessionmaker = db.build_sessionmaker(engine)

    async def session_dep() -> Any:
        async with sessionmaker() as session, session.begin():
            yield session

    app.dependency_overrides[db.get_db_session] = session_dep
    app.dependency_overrides[db.get_sessionmaker_dependency] = lambda: sessionmaker
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://testserver",
                                     cookies={SESSION_COOKIE: hw.TOKEN}) as client:
            api = hw.Api(client)
            created = await api.ok("POST", hw.BASE, json={
                "name": "Two sites", "client_name": "Acme Corp", "reporting_period_start": "2025-01-01",
                "reporting_period_end": "2025-12-31", "settings": SETUP})
            eng = created["id"]
            for name, (content, mime) in _files().items():
                await api.ok("POST", f"{hw.BASE}/{eng}/documents/upload", files={"file": (name, content, mime)})
            names: dict[str, str] = {}
            records: dict[str, dict[int, str]] = {}  # document -> record -> the facility its own row names
            pending = (await api.ok("GET", f"{hw.BASE}/{eng}/documents"))["items"]
            while pending:  # the mixed workbook's parts are documents of their own once it is read
                item = pending.pop(0)
                document_id = item["document_id"]
                if document_id in names:
                    continue
                names[document_id] = item["file_name"]
                await api.ok("POST", f"/api/v1/documents/{document_id}/processing-runs", json={})
                latest = await api.call("GET", f"/api/v1/documents/{document_id}/extraction-result/latest")
                items = latest.json().get("items", []) if latest.status_code == 200 else []
                for it in items:
                    if it["field_name"] == "facility_name" and it.get("record_index") is not None:
                        records.setdefault(document_id, {})[int(it["record_index"])] = \
                            FACILITY_OF[_norm_text(it["normalized_value"])]
                if items:
                    await hw._accept_all(api, eng, document_id)
                if not pending:
                    pending = [i for i in (await api.ok("GET", f"{hw.BASE}/{eng}/documents"))["items"]
                               if i["document_id"] not in names]
            by_name = {v: k for k, v in names.items()}
            placed = {}
            for name in place_on_a:  # a reviewer takes the suggestion "Place on Northgate Plant" for the whole file
                done = await api.call("POST", f"{hw.BASE}/{eng}/documents/{by_name[name]}/facility",
                                      json={"facility_id": "F-A"})
                placed[name] = done.status_code
            return {"names": names, "by_name": by_name, "records": records, "placed": placed,
                    "tree": await api.ok("GET", f"{hw.BASE}/{eng}/evidence-tree"),
                    "tree_a": await api.ok("GET", f"{hw.BASE}/{eng}/evidence-tree", params={"facility_id": "F-A"}),
                    "tree_b": await api.ok("GET", f"{hw.BASE}/{eng}/evidence-tree", params={"facility_id": "F-B"}),
                    "recalculation": await api.ok("GET", f"{hw.BASE}/{eng}/recalculation")}
    finally:
        await engine.dispose()


@pytest.fixture(scope="module")
def rules_world() -> dict[str, Any]:
    mp = pytest.MonkeyPatch()
    one_line_per_facility(mp)  # the expectations here are of one line per facility
    mp.setenv("AI_SUGGESTIONS_ENABLED", "false")
    mp.setenv("TEXTRACT_ENABLED", "false")
    try:
        return asyncio.run(_build())
    finally:
        mp.undo()


@pytest.fixture(scope="module")
def ai_world() -> Iterator[dict[str, Any]]:
    mp = pytest.MonkeyPatch()
    one_line_per_facility(mp)  # the expectations here are of one line per facility
    mp.setenv("TEXTRACT_ENABLED", "false")
    mp.setattr(AiExtraction, "assist", _ai_assist)
    mp.setattr(AiFacility, "suggest", _ai_facility)
    try:
        yield asyncio.run(_build(place_on_a=(LONG, CSV)))
    finally:
        mp.undo()


# --- reading what the app serves ------------------------------------------------------------------------------------
def _rows(tree: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "placement_from" in node and "document_id" in node and not node.get("superseded"):
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(tree)
    return found


def _counted(world: dict[str, Any]) -> list[tuple[str, int, str]]:
    """(document, record, the facility of the line it is counted on) for every record on a calculation line."""

    out = []
    for line in world["recalculation"]["calculation_lines"]:
        for row in (line.get("step1") or {}).get("rows") or []:
            record = int(str(row["candidate_id"]).rsplit("::r", 1)[1])
            out.append((row["document_id"], record, line["facility_id"]))
    return out


def _documents_of(world: dict[str, Any], *names: str) -> set[str]:
    wanted = set(names)
    return {d for d, n in world["names"].items() if n in wanted or any(n.startswith(w[:-5] + "_part") for w in wanted)}


# --- the rules alone --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", [LONG, WIDE, CSV, MIXED])
def test_each_record_is_counted_on_the_facility_its_own_row_names(rules_world: dict[str, Any], name: str) -> None:
    documents = _documents_of(rules_world, name)
    counted = [c for c in _counted(rules_world) if c[0] in documents]
    expected = {(d, r): f for d in documents for r, f in rules_world["records"].get(d, {}).items()}
    assert len(expected) >= 6 and {f for f in expected.values()} == {"F-A", "F-B"}
    assert sorted((d, r, f) for d, r, f in counted) == sorted((d, r, f) for (d, r), f in expected.items())


def test_the_mixed_workbook_is_split_and_each_part_keeps_both_sites(rules_world: dict[str, Any]) -> None:
    parts = [d for d, n in rules_world["names"].items() if n.startswith("Mixed_Energy_by_Site_2025_part")]
    assert len(parts) == 2
    assert all(set(rules_world["records"][d].values()) == {"F-A", "F-B"} for d in parts)


def test_a_row_off_the_lines_is_on_no_facility_when_its_records_are_on_two(rules_world: dict[str, Any]) -> None:
    """The Fuel Oil records wait in General (no line): the row was shown on Site A, its first record's facility."""

    oil = rules_world["by_name"][OIL]
    assert set(rules_world["records"][oil].values()) == {"F-A", "F-B"}
    rows = [r for r in _rows(rules_world["tree"]) if r["document_id"] == oil]
    assert [r["placement_from"] for r in rows] == ["stationary:general"]
    assert rows[0]["facility_id"] is None
    assert rows[0]["facility_name"] == f"{A}, {B}"
    assert "different facilities" in rows[0]["facility_note"]
    assert rows[0]["facility_suggestion"] is None and rows[0]["facility_candidates"] == []


def test_in_one_facilitys_view_the_row_off_the_lines_holds_only_that_facilitys_records(
        rules_world: dict[str, Any]) -> None:
    oil = rules_world["by_name"][OIL]
    whole = next(r for r in _rows(rules_world["tree"]) if r["document_id"] == oil)
    for view, facility in (("tree_a", "F-A"), ("tree_b", "F-B")):
        rows = [r for r in _rows(rules_world[view]) if r["document_id"] == oil]
        assert len(rows) == 1 and rows[0]["facility_id"] == facility
        assert rows[0]["values"] * 2 == whole["values"]


def test_no_row_of_a_two_site_document_names_one_facility_off_its_lines(rules_world: dict[str, Any]) -> None:
    lines = {ln["key"] for ln in rules_world["tree"]["lines"]}
    for row in _rows(rules_world["tree"]):
        if row["placement_from"] not in lines and len(set(rules_world["records"].get(row["document_id"], {}).values())) > 1:
            assert row["facility_id"] is None, row["file_name"]


# --- with Sustentra's AI's reads stored (doubles) ---------------------------------------------------------------------
def test_the_ai_reading_another_facility_never_moves_a_row(ai_world: dict[str, Any]) -> None:
    """Every row's facility read differently by the AI (Site A) is held for a person; the rows are placed by the rules'
    reading of their own row."""

    documents = _documents_of(ai_world, WIDE, MIXED)
    counted = [c for c in _counted(ai_world) if c[0] in documents]
    expected = {(d, r): f for d in documents for r, f in ai_world["records"].get(d, {}).items()}
    assert {f for f in expected.values()} == {"F-A", "F-B"}
    assert sorted(counted) == sorted((d, r, f) for (d, r), f in expected.items())


def test_the_ai_suggestion_is_not_offered_on_a_document_whose_rows_name_sites(ai_world: dict[str, Any]) -> None:
    for row in _rows(ai_world["tree"]):
        if ai_world["records"].get(row["document_id"]):
            assert row["facility_suggestion"] is None, row["file_name"]


def test_a_facility_chosen_for_the_whole_document_never_moves_the_other_sites_rows(ai_world: dict[str, Any]) -> None:
    """The reviewer took "Place on Northgate Plant" for the whole long workbook: its Site A rows are on Site A, its Site B
    rows are on no line (left for a person), never on Site A."""

    assert ai_world["placed"][LONG] == 200
    long_doc = ai_world["by_name"][LONG]
    own = ai_world["records"][long_doc]
    counted = {r: f for d, r, f in _counted(ai_world) if d == long_doc}
    assert counted == {r: f for r, f in own.items() if f == "F-A"}
    assert all(f == "F-B" for r, f in own.items() if r not in counted)
    unplaced = [r for r in _rows(ai_world["tree"]) if r["document_id"] == long_doc and r["facility_id"] is None]
    assert unplaced and all(B in (r["facility_note"] or "") for r in unplaced)


def test_a_fuel_only_the_ai_read_leaves_the_rows_in_general_on_no_one_facility(ai_world: dict[str, Any]) -> None:
    """The gas CSV's fuel waits for a person (the AI read it), so its records are in General: the row is on neither
    site, and the choice made for the whole file does not put Site B's rows on Site A."""

    gas = ai_world["by_name"][CSV]
    rows = [r for r in _rows(ai_world["tree"]) if r["document_id"] == gas]
    assert [r["placement_from"] for r in rows] == ["stationary:general"]
    assert rows[0]["facility_id"] is None
    assert not [c for c in _counted(ai_world) if c[0] == gas]
    in_b = [r for r in _rows(ai_world["tree_b"]) if r["document_id"] == gas]
    assert in_b == []  # Site B's rows are on no facility (the whole file was placed on Site A): never on Site A's view
    in_a = [r for r in _rows(ai_world["tree_a"]) if r["document_id"] == gas]
    assert len(in_a) == 1 and in_a[0]["values"] * 2 == rows[0]["values"]


def test_a_row_left_off_by_the_whole_document_choice_says_which_facility_it_names(ai_world: dict[str, Any]) -> None:
    """Its reason is ``row_names_other_facility`` (never "no Setup facility matches"), and the open item names the
    facility the rows point at."""

    long_doc = ai_world["by_name"][LONG]
    recalculation = ai_world["recalculation"]
    off = [d for d in recalculation["uncounted_values"]["documents"] if d["document_id"] == long_doc]
    assert off == [{"document_id": long_doc, "file_name": LONG, "reason": "row_names_other_facility",
                    "accepted_records": 3}]
    items = [n for n in recalculation["needs_input"] if str(n.get("key", "")).endswith(":row_names_other_facility")]
    assert len(items) == 1 and f"({B})" in items[0]["message"]
    assert "Remove the document's facility choice" in items[0]["message"]
