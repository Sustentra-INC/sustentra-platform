"""PRO-161: the record and the calculation panel show the number and unit the document prints; what is stored, accepted
and calculated stays in its own unit. Fictional data only."""

from __future__ import annotations

import hashlib
import io
from typing import Any

import openpyxl
import pytest

from backend.app.api import calculation_line_review as line_api
from backend.app.services import printed_total
from backend.app.services import stationary_combustion_extractor as gas
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.tests.added_values_support import EVIDENCE, extraction_result
from backend.tests.api.test_as_printed_figures import FUEL, MONTHS, POWER, read, store
from backend.tests.api.test_document_total_sequences import ORG, MemoryDriver
from backend.tests.document_total_model import DOC, KENT


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch) -> MemoryDriver:
    driver = MemoryDriver(monkeypatch)
    driver.setup([{"facilityId": "F1", "name": KENT, "egridSubregion": "NWPP"}])
    return driver


def pair(answer: dict[str, Any], field: str = "quantity") -> tuple[Any, ...] | None:
    return next(((p["number"], p["unit"], p["printed_number"], p["printed_unit"]) for p in answer["printed"] if p["field"] == field), None)


def test_a_total_of_months_in_therms_shows_therms_and_stays_stored_in_mmbtu(page: MemoryDriver) -> None:
    store(page, read(FUEL, "therm"), FUEL)
    answer = page.show()
    assert (answer["record"]["quantity"]["number"], answer["record"]["quantity"]["unit"]) == (5413.23, "MMBtu")
    assert pair(answer) == (5413.23, "MMBtu", "54,132.3", "therms")
    assert page.accept()[0] == 200
    assert pair(page.show()) == (5413.23, "MMBtu", "54,132.3", "therms")
    assert sum(page.lines().values()) == pytest.approx(5413.23)


@pytest.mark.parametrize(("type_id", "unit", "word"), [(FUEL, "kWh", "kWh"), (FUEL, "Dth", "Dth"), (POWER, "kWh", "kWh")])
def test_the_other_converted_units(page: MemoryDriver, type_id: str, unit: str, word: str) -> None:
    store(page, read(type_id, unit), type_id)
    found = pair(page.show())
    assert found is not None and found[2:] == ("54,132.3", word)


@pytest.mark.parametrize("unit", ["ccf", "MMBtu", "scf"])
def test_a_figure_stored_as_printed_has_no_other_pair(page: MemoryDriver, unit: str) -> None:
    store(page, read(FUEL, unit), FUEL)
    assert pair(page.show()) is None


def test_months_in_two_units_have_no_printed_sum(page: MemoryDriver) -> None:
    first, second = read(FUEL, "therm", MONTHS[:2]), read(FUEL, "MMBtu", MONTHS[:2])
    store(page, [i for i in first if i["record_index"] == 0] + [i for i in second if i["record_index"] == 1], FUEL)
    assert (5413.23 not in [p["number"] for p in page.show()["printed"]]) and pair(page.show()) == (128.4, "MMBtu", "1,284.0", "therms")


def test_a_number_that_does_not_give_the_stored_figure_is_not_shown(page: MemoryDriver) -> None:
    items = read(POWER, "kWh", MONTHS[:1])
    items[0]["raw_value"] = "1.284"  # "'000 kWh": the unit word alone does not say the thousand
    store(page, items, POWER)
    assert page.show()["printed"] == []


# --- the heat content -------------------------------------------------------------------------------------------------
def test_a_therm_factor_shows_as_printed_in_therms_per_ccf(page: MemoryDriver) -> None:
    store(page, read(FUEL, "therm", MONTHS[:1], "1.0370"), FUEL)
    assert pair(page.show(), "heat_content") == (0.001037, "MMBtu/scf", "1.0370", "therms/CCF")


def test_a_therm_factor_on_a_bill_with_no_ccf_has_no_unit(page: MemoryDriver) -> None:
    items = read(FUEL, "therm", MONTHS[:1], "1.0370")
    items[-1]["source_reference"]["text_snippet"] = "Therm factor 1.0370"
    store(page, items, FUEL)
    assert pair(page.show(), "heat_content") == (0.001037, "MMBtu/scf", "1.0370", None)
    assert page.accept()[0] == 200
    assert pair(page.show(), "heat_content") == (0.001037, "MMBtu/scf", "1.0370", None)
    items[-1]["source_reference"]["gas_volumes"] = ["ccf"]  # the reader saw CCF elsewhere on the bill
    store(page, items, FUEL)
    assert pair(page.show(), "heat_content") == (0.001037, "MMBtu/scf", "1.0370", "therms/CCF")


def test_a_heat_content_typed_as_printed_gives_the_figure_the_read_gave(monkeypatch: pytest.MonkeyPatch) -> None:
    results = []
    for typed in (False, True):
        page = MemoryDriver(monkeypatch)
        page.setup([{"facilityId": "F1", "name": KENT}])
        store(page, read(FUEL, "ccf", MONTHS[:1], "1.0370"), FUEL)
        answer = page.show()
        if typed:
            record = answer["record"]
            record["other_values"] = [{**record["other_values"][0], "number": "1.0370", "unit": "therms/CCF"}]
            assert page.save(record, answer["version"])[0] == 200
        assert page.accept()[0] == 200
        results.append([line["results"] for line in page.recalculated()["calculation_lines"]])
    assert results[0] == results[1]


@pytest.mark.parametrize("unit", ["ccf", "therm"])
@pytest.mark.parametrize("heat", ["MMBtu", "therms", "none printed"])
@pytest.mark.parametrize("all_at_once", [False, True])
def test_a_heat_content_in_mmbtu_alone_or_with_no_unit_is_accepted(monkeypatch: pytest.MonkeyPatch, unit: str, heat: str, all_at_once: bool) -> None:
    """As before PRO-161: neither stops the Accept, and the tCO2e are those of the bill whose heat content is read whole."""

    results = []
    for asked in ("as read", heat):
        page = MemoryDriver(monkeypatch)
        page.setup([{"facilityId": "F1", "name": KENT}])
        items = read(FUEL, unit, MONTHS[:1], "1.0370")
        if asked == "none printed":
            items[-1]["source_reference"]["text_snippet"] = "Therm factor 1.0370"
        store(page, items, FUEL)
        answer = page.show()
        if asked in ("MMBtu", "therms"):
            record = answer["record"]
            record["other_values"] = [{**record["other_values"][0], "number": "1.0370", "unit": asked}]
            assert page.save(record, answer["version"])[0] == 200
            assert page.show()["record"]["other_values"][0]["unit"] == asked
        status, body = page.accept_all() if all_at_once else page.accept()
        assert status == 200 and (body["accepted"] if all_at_once else page.show()["accepted"])
        results.append([line["results"] for line in page.recalculated()["calculation_lines"]])
    assert results[0] == results[1] and results[0][0]["total_co2e_t"] > 0


# --- the total the table prints ---------------------------------------------------------------------------------------
def sheet(rows: list[list[Any]], tmp_path: Any, **set_up: Any) -> dict[str, Any]:
    book = openpyxl.Workbook()
    page = book.active
    page.title = "Gas 'FY25' (a)"
    for row in [["Harbor Gas"], ["Account Number: 550-1200-7710"], [], *rows]:
        page.append(row)
    for name in set_up.get("hidden", ()):
        book.create_sheet(name).append(["Total", 99])
        book[name].sheet_state = "hidden"
    for area in set_up.get("merged", ()):
        page.merge_cells(area)
    out = io.BytesIO()
    book.save(out)
    path = tmp_path / "gas.xlsx"
    path.write_bytes(out.getvalue())
    return ParserService().parse_document(path, document_id=DOC, processing_run_id="R")


def answer_of(page: MemoryDriver, parsed: dict[str, Any]) -> dict[str, Any]:
    targets = ExtractionTargetService().get_targets_for_canonical_type(gas.CANONICAL_TYPE_ID)
    result = printed_total.noted({"items": gas.StationaryCombustionExtractor().extract(parsed, targets, EVIDENCE).candidates}, parsed)
    page.store.results[DOC] = [extraction_result(result["items"], str(ORG), document_id=DOC, evidence_id=EVIDENCE, canonical_type_id=FUEL)]
    return page.show()


def one(answer: dict[str, Any]) -> dict[str, Any]:
    assert len(answer["printed_totals"]) == 1, answer["printed_totals"]
    return answer["printed_totals"][0]


HEAD = ["Period start", "Period end", "Therms", "Amount"]
ROWS = [[f"2025-{m:02d}-01", f"2025-{m:02d}-28", 1000 + m, 50.5] for m in range(1, 5)]


def test_a_printed_total_that_is_the_sum_is_pointed_at(page: MemoryDriver, tmp_path: Any) -> None:
    answer = answer_of(page, sheet([HEAD, *ROWS, ["Total", None, 4010, 202]], tmp_path, hidden=["Old"]))
    assert answer["record"]["quantity"]["number"] == 401
    total = one(answer)
    assert (total["matches"], total["number"], total["sum"], total["unit"], total["field"]) == (True, "4,010", "4,010", "therms", "quantity")
    assert (total["place"]["sheet_name"], total["place"]["cell_or_range"]) == ("Gas 'FY25' (a)", "C9")
    assert page.accept()[0] == 200 and one(page.show())["matches"]
    assert sum(page.lines().values()) == pytest.approx(401)


def test_a_printed_total_that_is_not_the_sum_is_said_and_never_used(page: MemoryDriver, tmp_path: Any) -> None:
    answer = answer_of(page, sheet([HEAD, *ROWS, ["Total", None, 4110, 202]], tmp_path))
    assert answer["record"]["quantity"]["number"] == 401
    assert [one(answer)[k] for k in ("matches", "number", "sum")] == [False, "4,110", "4,010"]


@pytest.mark.parametrize("last", [None, ["Prior year total", None, 3900, 180], ["Average", None, 1002.5, 50], ["Total", None, None, 202]])
def test_no_total_of_this_column_is_none(page: MemoryDriver, tmp_path: Any, last: list[Any] | None) -> None:
    assert answer_of(page, sheet([HEAD, *ROWS, *([last] if last else [])], tmp_path))["printed_totals"] == []


def test_a_merged_total_label_and_a_rounded_total(page: MemoryDriver, tmp_path: Any) -> None:
    rows = [[*r[:2], r[2] + 0.1, r[3]] for r in ROWS]
    answer = answer_of(page, sheet([HEAD, *rows, ["TOTAL (4 months)", None, 4010, 202]], tmp_path, merged=["A9:B9"]))
    assert one(answer)["matches"] is True
    assert pair(answer)[2] == "4,010.4"  # type: ignore[index]


@pytest.mark.parametrize("how", [("rejected", None, None), ("edited", 901, "ccf"), ("edited", 1101, "ccf")])
@pytest.mark.parametrize("printed", [4010, 4110])
def test_a_month_rejected_or_changed(page: MemoryDriver, tmp_path: Any, how: Any, printed: int) -> None:
    """It never makes the sentence. One that was true stays while a corrected month has not made the two the same."""

    answer_of(page, sheet([[*HEAD[:2], "Fuel type", "Usage", "Unit"], *([*r[:2], "Natural gas", r[2], "CCF"] for r in ROWS), ["Total", None, None, printed]], tmp_path))
    first = next(i for i in page.store.results[DOC][0]["items"] if i["field_name"] == "activity_quantity")
    assert page.decide(first, *how)[0] == 200
    said = page.show()["printed_totals"]
    now = {None: 0, 901: 3910, 1101: 4110}[how[1]]
    assert [t["matches"] for t in said] == ([now == printed] if printed == 4110 and now else [])


# What a table prints under its lines, and what is said of it: the lines' sum is 21,727 (therms).
LINES = [[f"2025-{m:02d}-01", f"2025-{m:02d}-28", n, 100.5] for m, n in enumerate((6845, 6115, 5301, 3466), start=1)]


@pytest.mark.parametrize("under", [
    [["Total cost", None, 8034.66, None]], [["Total due", None, 8034, None]], [["Total charges (USD)", None, 8034, None]],
    [["Total", None, 8034.66, None]],  # to the cent, under figures in whole therms
    [["Total days", None, 365, None]], [["Total number of meters", None, 3, None]], [["Total CCF", None, 22900, None]],
    [["Total MMBtu", None, 2172.7, None]], [["Total", None, "22,900 ccf", None]], [["Total LY", None, 20100, None]],
    [["Year-to-date total", None, 9999, None]], [["YTD total", None, 9999, None]], [["2024 total", None, 20100, None]],
    [["Total", 2024, 20100, None]], [["Prior year total", None, 21727, None]], [["Q2 total", None, 8767, None]], [["Q4 2025 total", None, 8767, None]],
    [["Total for 3 months", None, 14882, None]], [["December total", None, 3466, None]], [["Gallons"], ["Total gallons", None, 510, None]],
    [["Diesel log"], ["Total", None, 510, None]], [["Rebill of an earlier year"], ["Total", None, 21627, None]],
    [["Total before tax", None, 20000, None]], [["Total account 550-1", None, 20000, None]],
])
def test_a_total_that_may_be_of_something_else_is_not_said(page: MemoryDriver, tmp_path: Any, under: list[list[Any]]) -> None:
    answer = answer_of(page, sheet([HEAD, *LINES, *under], tmp_path))
    assert answer["record"]["quantity"]["number"] == pytest.approx(2172.7) and answer["printed_totals"] == []


@pytest.mark.parametrize("label", ["Total", "TOTAL:", "Grand total", "Total 2025", "2025 Total", "Annual total", "Total therms", "Total therms used",
                                   "Total for the year", "Total (4 months)", "Total gas usage", "Total natural gas (therms)"])
def test_the_tables_own_total_that_is_not_the_sum_is_said(page: MemoryDriver, tmp_path: Any, label: str) -> None:
    total = one(answer_of(page, sheet([HEAD, *LINES, [label, None, 21827, 402]], tmp_path)))
    assert (total["matches"], total["number"], total["sum"], total["unit"]) == (False, "21,827", "21,727", "therms")
    total = one(answer_of(page, sheet([HEAD, *LINES, [label, None, 21727, 402]], tmp_path)))
    assert (total["matches"], total["place"]["cell_or_range"]) == (True, "C9")


@pytest.mark.parametrize("last", [8767, 8700])
@pytest.mark.parametrize("name", ["Total", "Quarter total"])
def test_the_last_quarters_total_is_not_the_years(page: MemoryDriver, tmp_path: Any, name: str, last: int) -> None:
    answer = answer_of(page, sheet([HEAD, *LINES[:2], [name, None, 12960, 201], *LINES[2:], [name, None, last, 201]], tmp_path))
    assert answer["printed_totals"] == []
    grand = [["Grand total", None, 21827, 402]]
    answer = answer_of(page, sheet([HEAD, *LINES[:2], [name, None, 12960, 201], *LINES[2:], [name, None, last, 201], *grand], tmp_path))
    assert one(answer)["number"] == "21,827" and one(answer)["matches"] is False


@pytest.mark.parametrize(("printed", "matches"), [(21729, True), (21725, True), (21730, False)])
def test_each_rounded_line_may_be_half_off(page: MemoryDriver, tmp_path: Any, printed: int, matches: bool) -> None:
    """Four whole therms and a whole total: 2.5 at most."""

    total = one(answer_of(page, sheet([HEAD, *LINES, ["Total", None, printed, 402]], tmp_path)))
    assert total["matches"] is matches


def test_the_total_row_is_marked_and_not_the_year_to_date_row_above_it(page: MemoryDriver, tmp_path: Any) -> None:
    for above in ("Year-to-date total", "YTD total", "Prior year total", "Total before adjustment"):
        answer = answer_of(page, sheet([HEAD, *LINES, [above, None, 21727, None], ["Total", None, 21727, None]], tmp_path))
        assert one(answer)["place"]["cell_or_range"] == "C10", above


def test_each_quantity_has_its_own_total(page: MemoryDriver, tmp_path: Any) -> None:
    head = ["Period start", "Period end", "CCF used", "Therms billed", "Amount"]
    rows = [[*r[:2], n, r[2], r[3]] for r, n in zip(LINES, (7236, 6468, 5604, 3660))]
    answer = answer_of(page, sheet([head, *rows, ["Total 2025", None, 22968, 21727, 402]], tmp_path))
    fields = {t["field"]: (t["matches"], t["number"], t["unit"], t["place"]["cell_or_range"]) for t in answer["printed_totals"]}
    numbers = {"quantity": answer["record"]["quantity"]["unit"], "quantity_second": answer["record"]["quantity_second"]["unit"]}
    therms, ccf = (True, "21,727", "therms", "D9"), (True, "22,968", "CCF", "C9")
    assert fields == {name: therms if unit == "MMBtu" else ccf for name, unit in numbers.items()} and len(fields) == 2


def test_a_document_read_before_has_its_total_from_the_kept_text(page: MemoryDriver, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.repositories.parsed_text_repository import InMemoryParsedTextRepository
    from backend.app.services import kept_totals
    from backend.app.services.parser_service import ParserService as Parser

    kept, asked = InMemoryParsedTextRepository(), []
    monkeypatch.setattr(kept_totals, "parsed_texts", lambda: kept)
    get = kept.get
    monkeypatch.setattr(kept, "get", lambda *a, **k: asked.append(a) or get(*a, **k))
    kept_totals.forget()
    rows = [HEAD, *ROWS, ["Total", None, 4010, 202]]
    answer_of(page, sheet(rows, tmp_path))
    items = page.store.results[DOC][0]["items"]
    for item in items:
        item["source_reference"].pop(printed_total.KEY, None)
    before = repr(page.store.results[DOC])
    assert page.show()["printed_totals"] == []  # nothing is kept
    document = page.store.documents[0]
    path = tmp_path / "gas.xlsx"
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    document.update(content_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), storage_uri="local://x/gas.xlsx", mime_type=mime)
    Parser(parsed_texts=kept).parse_document(path, DOC, "R", mime_type=mime, org_id=str(document["org_id"]))  # as the read kept it
    asked.clear()
    kept_totals.forget()
    for _ in range(3):
        assert one(page.show())["place"]["cell_or_range"] == "C9"
    assert len(asked) == 1 and repr(page.store.results[DOC]) == before  # looked up once, and nothing stored
    assert page.accept()[0] == 200 and one(page.show())["matches"]
    kept_totals.forget()
    monkeypatch.setattr(kept, "get", lambda *a, **k: 1 / 0)
    assert page.show()["printed_totals"] == []  # a store that fails is a record as before


def test_a_subtotal_a_hidden_total_and_a_column_with_the_same_figures(page: MemoryDriver, tmp_path: Any) -> None:
    """The total of this column and no other: not a subtotal half way, not the amount that has the same numbers."""

    rows = [[*r[:3], r[2]] for r in ROWS]
    answer = answer_of(page, sheet([HEAD, *rows[:2], ["Subtotal", None, 2003, 2003], *rows[2:], ["Total", None, 4010, 4010]], tmp_path))
    assert (one(answer)["matches"], one(answer)["place"]["cell_or_range"]) == (True, "C10")


def test_a_hidden_total_row_is_not_pointed_at(page: MemoryDriver, tmp_path: Any) -> None:
    parsed = sheet([HEAD, *ROWS, ["Total", None, 4010, 202]], tmp_path)
    book = openpyxl.load_workbook(tmp_path / "gas.xlsx")
    book.active.row_dimensions[9].hidden = True
    book.save(tmp_path / "gas.xlsx")
    assert parsed
    again = ParserService().parse_document(tmp_path / "gas.xlsx", document_id=DOC, processing_run_id="R")
    assert answer_of(page, again)["printed_totals"] == []


def test_the_total_of_a_csv(page: MemoryDriver, tmp_path: Any) -> None:
    path = tmp_path / "gas.csv"
    path.write_text("Harbor Gas,,,\n" + "\n".join(",".join("" if c is None else f'"{c:,}"' if isinstance(c, int) else str(c) for c in r)
                                                for r in [HEAD, *ROWS, ["Total", None, 4010, 202]]) + "\n")
    answer = answer_of(page, ParserService().parse_document(path, document_id=DOC, processing_run_id="R"))
    assert answer["record"]["quantity"]["number"] == 401
    assert (one(answer)["matches"], one(answer)["number"]) == (True, "4,010")


def test_looking_for_the_total_never_fails_a_read() -> None:
    result = {"items": [{"field_name": "activity_quantity", "normalized_value": 1.0, "source_reference": 3, "record_index": n} for n in (0, 1)]}
    assert printed_total.noted(result, {"pages": "not a list"}) == result


# --- the units a page offers --------------------------------------------------------------------------------------------
def test_the_units_offered_are_read_as_that_unit_and_none_is_written_two_ways() -> None:
    from backend.app.domain import fuel_units
    from backend.app.services import document_record as rec
    from backend.app.services.printed_values import UNIT_WORDS

    assert set(UNIT_WORDS) == set(fuel_units.names())
    assert all(fuel_units.canonical_unit(word) == unit for unit, word in UNIT_WORDS.items())
    seen: dict[str, str] = {}
    for unit, names in fuel_units.names().items():
        for name in names:
            assert seen.setdefault("".join(name.lower().replace(".", "").split()), unit) == unit, name
    fuel = rec.fields_of(FUEL)["units"]
    offered = {n for w in [*fuel["quantity"], *fuel["heat_content"]["per"]] for n in w["names"]}
    assert not offered & {"lt", "ton", "tons", "t", "mt", "st"} and {"short tons", "tonnes", "liters"} <= offered
    assert not any(rec.unreadable_unit(FUEL, w["unit"]) for w in fuel["quantity"])
    assert [w["unit"] for w in rec.fields_of(POWER)["units"]["quantity"]] == ["kWh", "MWh"]


# --- the calculation panel ---------------------------------------------------------------------------------------------
def traced(page: MemoryDriver, line_decisions: Any = ()) -> dict[str, Any]:
    service = EngagementRecalculationService(page.store, page.store, page.store)
    result = service.recalculate(page.engagement, lambda record: True, {DOC: page.payload}, with_traces=True, line_decisions=line_decisions)
    return result["calculation_lines"][0]


def test_step_1_and_2_say_therms_and_the_working_stays_in_mmbtu(page: MemoryDriver) -> None:
    store(page, read(FUEL, "therm"), FUEL)
    page.accept_others(page.store.results[DOC][0]["items"])
    trace = traced(page)["trace"]
    shown = trace["as_printed"]["activity.total"]
    assert (shown["unit"], shown["total"], shown["factor"]) == ("therms", 54132.3, 0.1)
    assert sorted(shown["rows"].values()) == sorted(MONTHS)
    assert set(shown["rows"]) == {r["id"] for r in trace["inputs"]["activity.total"]["rows"]}
    assert trace["inputs"]["activity.total"]["recomputed"]["unit"] == "MMBtu"


@pytest.mark.parametrize("unit", ["MMBtu", "ccf"])
def test_a_line_worked_in_the_printed_unit_says_nothing_more(page: MemoryDriver, unit: str) -> None:
    store(page, read(FUEL, unit), FUEL)
    page.accept_others(page.store.results[DOC][0]["items"])
    assert "as_printed" not in traced(page)["trace"]


def test_a_figure_entered_in_therms_on_the_panel_is_kept_in_mmbtu(page: MemoryDriver) -> None:
    from datetime import UTC, datetime

    from backend.app.services import calc_line_review as rules
    from backend.app.services.review_field import Actor

    store(page, read(FUEL, "therm"), FUEL)
    page.accept_others(page.store.results[DOC][0]["items"])
    line = traced(page)
    row = line["trace"]["inputs"]["activity.total"]["rows"][0]["id"]
    for target, typed, kept in (("activity.total", 43070, 4307.0), (f"activity.total/{row}", "1,300", 130.0)):
        stream = rules.stream_of("input", target, "recomputed")
        make = line_api._mover(target="input", target_id=target, side="recomputed", action="edit", switched=False,
                               inputs={"value": typed, "unit": "therm", "reason": "read again"}, record=rules.new_record(stream),
                               actor=Actor(user_id="u", name="Mia Ember", login="m@acme.test"), now=datetime.now(UTC))
        record = make(line["trace"])
        assert (record["decision"]["value"], record["decision"]["unit"]) == (kept, "MMBtu")
        after = traced(page, [{"line_key": line["key"], "stream": stream, "record": record}])
        shown = after["trace"]["as_printed"]["activity.total"]
        assert after["step1"]["total"]["quantity"] == pytest.approx(kept if target == "activity.total" else 5413.23 - 128.4 + 130)
        assert shown["total"] == pytest.approx(after["step1"]["total"]["quantity"] * 10)
        with pytest.raises(rules.ReviewInvalid):
            make({k: v for k, v in line["trace"].items() if k != "as_printed"})  # a line not shown in therms refuses them




def decided(line: dict[str, Any], target: str, action: str = "edit", record: Any = None, **inputs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the record a decision POST makes, the event that puts it on the line)."""

    from datetime import UTC, datetime

    from backend.app.services import calc_line_review as rules
    from backend.app.services.review_field import Actor

    stream = rules.stream_of("input", target, "recomputed")
    made = line_api._mover(target="input", target_id=target, side="recomputed", action=action, switched=False,
                           inputs={"reason": "as the utility says", **inputs}, record=record or rules.new_record(stream),
                           actor=Actor(user_id="u", name="Mia Ember", login="m@acme.test"), now=datetime.now(UTC))(line["trace"])
    return made, {"line_key": line["key"], "stream": stream, "record": made}


@pytest.mark.parametrize(("typed", "unit", "kept", "shown"), [
    (0.1, "MMBtu/therm", 1.0, 0.1),  # the factor as the panel shows it
    ("0.12", "MMBtu/therm", 1.2, 0.12),
    (0.3, "MMBtu/therm", 3.0, 0.3),
    (1, "MMBtu/MMBtu", 1.0, 0.1),  # an older page, which opens with the stored factor
    (1.2, "MMBtu/MMBtu", 1.2, 0.12),
])
def test_the_factor_is_edited_in_the_unit_it_is_shown_in(page: MemoryDriver, typed: Any, unit: str, kept: float, shown: float) -> None:
    """Review of 00a58794: "therms → mmBtu · × 0.1" typed back as 0.1 made the line ten times too small."""

    store(page, read(FUEL, "therm"), FUEL)
    page.accept_others(page.store.results[DOC][0]["items"])
    line = traced(page)
    before = line["results"]["total_co2e_t"]
    record, event = decided(line, "unit_conversion", value=typed, unit=unit)
    assert (record["decision"]["value"], record["decision"]["unit"]) == (pytest.approx(kept, rel=1e-12), "MMBtu/MMBtu")
    after = traced(page, [event])
    assert after["results"]["total_co2e_t"] == pytest.approx(before * kept)
    as_printed = after["trace"]["as_printed"]["activity.total"]
    assert (as_printed["factor"], as_printed["total"]) == (pytest.approx(shown, rel=1e-12), 54132.3)
    back, event = decided(line, "unit_conversion", "revert", record=record)
    assert traced(page, [event])["results"]["total_co2e_t"] == before
    # a second edit, then Revert: the first edit's factor again, not the typed number read in the other unit
    second, _ = decided(line, "unit_conversion", record=record, value=0.5, unit="MMBtu/therm")
    assert second["decision"]["value"] == 5.0
    back, event = decided(line, "unit_conversion", "revert", record=second)
    assert back["decision"]["value"] == pytest.approx(kept, rel=1e-12)


@pytest.mark.parametrize("unit", [None, "", "MMBtu/ccf", "therm", "therm/MMBtu"])
def test_a_factor_in_no_unit_or_another_is_refused(page: MemoryDriver, unit: Any) -> None:
    from backend.app.services.review_field import ReviewInvalid

    store(page, read(FUEL, "therm"), FUEL)
    page.accept_others(page.store.results[DOC][0]["items"])
    with pytest.raises(ReviewInvalid):
        decided(traced(page), "unit_conversion", value=0.1, unit=unit)


# --- PRO-162: a value is opened by clicking it, in the unit it is shown in -------------------------------------------------
KEY = "s1:stationary:natural-gas:company"
Decided = tuple[dict[str, Any], ...]


def everything(page: MemoryDriver, decided: Decided = (), proposal: Any = None) -> dict[str, Any]:
    service = EngagementRecalculationService(page.store, page.store, page.store)
    return service.recalculate(page.engagement, lambda record: True, {DOC: page.payload}, with_traces=True, proposal=proposal,
                               line_decisions=[{"line_key": KEY, **d} for d in decided])


def posted(page: MemoryDriver, target: str, name: str, inputs: dict[str, Any], decided: Decided = ()) -> tuple[dict[str, Any], dict[str, Any]]:
    """What a POST on the panel stores (as the route makes it), and the recalculation with it."""

    from datetime import UTC, datetime

    from backend.app.services import calc_line_review as rules
    from backend.app.services.review_field import Actor

    side = "recomputed" if target == "input" else None
    stream = rules.stream_of(target, name, side)
    before = next((d["record"] for d in decided if d["stream"] == stream), rules.new_record(stream))
    make = line_api._mover(target=target, target_id=name, side=side, action="edit" if side else "choose", switched=False,
                           inputs={"reason": "checked", **inputs}, record=before,
                           actor=Actor(user_id="u", name="Mia Ember", login="m@acme.test"), now=datetime.now(UTC))
    proposal = rules.Proposal(KEY, stream, make)
    everything(page, decided, proposal)
    assert proposal.error is None and proposal.record is not None, proposal.error
    event = {"stream": stream, "record": proposal.record}
    return event, everything(page, (*(d for d in decided if d["stream"] != stream), event))


def saved(page: MemoryDriver, target: str, value: Any, unit: str | None, decided: Decided = ()) -> tuple[dict[str, Any], dict[str, Any]]:
    event, after = posted(page, "input", target, {"value": value, "unit": unit}, decided)
    return event["record"]["decision"], after


def numbers(result: dict[str, Any]) -> Any:
    line = result["calculation_lines"][0]
    return (line["step1"]["total"], line["step2"]["result"], line["results"], result["scope_totals"],
            {k: v and v["total_co2e"] for k, v in result["categories"].items()})


def same_numbers(got: dict[str, Any], want: dict[str, Any]) -> None:
    from backend.tests.services.calc_trace.test_stationary_panel_shape import _assert_same

    _assert_same(list(numbers(got)), list(numbers(want)), "")  # to 1e-12: the order records are added in, nothing more


@pytest.mark.parametrize("unit", ["therm", "Dth", "kWh", "GJ", "Btu"])
@pytest.mark.parametrize("months", [MONTHS, (43067.0,), (1284.4, -9781.1, 43067.3)])
def test_what_is_shown_saved_unchanged_moves_nothing(page: MemoryDriver, unit: str, months: tuple[float, ...]) -> None:
    store(page, read(FUEL, unit, months), FUEL)
    page.accept_others(page.store.results[DOC][0]["items"])
    before = everything(page)
    line = before["calculation_lines"][0]
    inputs = line["trace"]["inputs"]
    shown = line["trace"]["as_printed"]["activity.total"]
    opened: list[tuple[str, float, str, float]] = [
        ("activity.total", shown["total"], shown["unit_id"], inputs["activity.total"]["recomputed"]["value"]),
        ("unit_conversion", shown["factor"], f"MMBtu/{shown['unit_id']}", 1.0)]
    for row in inputs["activity.total"]["rows"]:  # a record opens as its size, and its operator gives the sign it is sent with
        size = abs(shown["rows"][row["id"]])
        opened.append((f"activity.total/{row['id']}", -size if row["operator"] == "−" else size, shown["unit_id"], row["recomputed"]["value"]))
    for target, value, sent, stored in opened:
        decision, after = saved(page, target, value, sent)
        assert (decision["value"], decision["unit"]) == (stored, "MMBtu/MMBtu" if target == "unit_conversion" else "MMBtu"), target
        same_numbers(after, before)
        assert after["calculation_lines"][0]["decisions"]["not_applied"] == []
        assert after["calculation_lines"][0]["trace"]["as_printed"]["activity.total"] == shown, target


def test_43067_therms_typed_on_a_record_is_4306_7_mmbtu(page: MemoryDriver) -> None:
    store(page, read(FUEL, "therm", (1284.0,)), FUEL)
    page.accept_others(page.store.results[DOC][0]["items"])
    line = everything(page)["calculation_lines"][0]
    row = line["trace"]["inputs"]["activity.total"]["rows"][0]["id"]
    decision, after = saved(page, f"activity.total/{row}", 43067, "therm")
    assert (decision["value"], decision["unit"]) == (4306.7, "MMBtu")
    now = after["calculation_lines"][0]
    assert now["step1"]["total"] == {"quantity": 4306.7, "unit": "MMBtu"}
    assert now["trace"]["as_printed"]["activity.total"]["rows"] == {row: 43067.0}
    assert now["results"]["mass_t"]["CO2"] == pytest.approx(4306.7 * line["results"]["mass_t"]["CO2"] / 128.4, rel=1e-12)


def test_a_step_2_factor_typed_from_therms_is_the_line_s_and_shows_as_typed(page: MemoryDriver) -> None:
    store(page, read(FUEL, "therm", (43067.0,)), FUEL)
    page.accept_others(page.store.results[DOC][0]["items"])
    decision, after = saved(page, "unit_conversion", 0.105, "MMBtu/therm")
    assert decision["value"] == pytest.approx(1.05) and decision["unit"] == "MMBtu/MMBtu"
    now = after["calculation_lines"][0]
    shown = now["trace"]["as_printed"]["activity.total"]
    assert (shown["total"], shown["factor"]) == (43067.0, pytest.approx(0.105))
    assert now["step2"]["result"]["quantity"] == pytest.approx(43067 * 0.105)
    event, _ = posted(page, "input", "unit_conversion", {"value": 0.105, "unit": "MMBtu/therm"})
    again, same = saved(page, "unit_conversion", shown["factor"], "MMBtu/therm", (event,))  # opened again, saved unchanged
    assert again["value"] == pytest.approx(decision["value"], rel=1e-12)
    same_numbers(same, after)


def test_typing_the_shown_0_1_back_in_step_2_moves_no_total(page: MemoryDriver) -> None:
    """The stored factor is 1 (MMBtu to MMBtu) while the panel says "therms → mmBtu · × 0.1": 286.8 became 28.7 tCO2e."""

    store(page, read(FUEL, "therm"), FUEL)
    page.accept_others(page.store.results[DOC][0]["items"])
    before = everything(page)
    total = before["calculation_lines"][0]["results"]["total_co2e_t"]
    assert total == pytest.approx(5413.23 * 53.06 / 1000, rel=2e-3)
    for typed in (before["calculation_lines"][0]["trace"]["as_printed"]["activity.total"]["factor"], 0.1, "0.1"):
        decision, after = saved(page, "unit_conversion", typed, "MMBtu/therm")
        assert (decision["value"], decision["unit"]) == (1.0, "MMBtu/MMBtu")
        same_numbers(after, before)
        assert after["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(total, rel=1e-12)
    event, _ = posted(page, "choice", "unit_conversion", {"option_id": "none"})  # the dropdown sends its option, never a number
    same_numbers(everything(page, (event,)), before)


@pytest.mark.parametrize("unit", ["ccf", "scf"])
def test_a_heat_content_opens_and_saves_in_the_line_s_own_unit(page: MemoryDriver, unit: str) -> None:
    """The bill prints 1.0370 (therms per CCF); the panel shows, opens and sends MMBtu per the line's unit."""

    store(page, read(FUEL, unit, (43067.0,), "1.0370"), FUEL)
    page.accept_others(page.store.results[DOC][0]["items"])
    on_eq2: tuple[dict[str, Any], ...] = ()
    for name, option in (("hhv_source", "bill"), ("equation:CO2", "eq_2")):
        on_eq2 += (posted(page, "choice", name, {"option_id": option}, on_eq2)[0],)
    line = everything(page, on_eq2)["calculation_lines"][0]
    heat = line["trace"]["inputs"]["hhv"]["recomputed"]
    per = 0.001037  # per scf: a line in CCF is converted in Step 2
    assert "as_printed" not in line["trace"]
    assert (heat["value"], heat["unit"]) == (pytest.approx(per), "MMBtu/scf")
    decision, after = saved(page, "hhv", heat["value"], heat["unit"], on_eq2)
    assert (decision["value"], decision["unit"]) == (heat["value"], heat["unit"])
    same_numbers(after, everything(page, on_eq2))


def test_a_read_again_that_finds_the_printed_total_keeps_the_accept(page: MemoryDriver, tmp_path: Any) -> None:
    """A document accepted before this was built, and read again after: the same figures, now with the total's place."""

    parsed = sheet([HEAD, *ROWS, ["Total", None, 4010, 202]], tmp_path)
    answer_of(page, parsed)
    stored = page.store.results[DOC][0]
    new = [dict(i) for i in stored["items"]]
    stored["items"] = [{**i, "source_reference": {k: v for k, v in i["source_reference"].items() if k not in ("printed_total", "gas_volumes")}} for i in new]
    assert page.show()["printed_totals"] == [] and page.accept()[0] == 200
    lines = page.lines()
    stored["items"] = new
    answer = page.show()
    assert answer["accepted"] is not None and one(answer)["matches"] is True
    assert page.lines() == lines
