"""PRO-124: accepting a document's total takes nothing away from what the page warns about, and each calculation line keeps
its own values. The real route functions with the database replaced by memory (``test_document_total_sequences``).
Fictional data only."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import document_record as record_api
from backend.app.services.reviewed_evidence import MOBILE, STATIONARY
from backend.tests.added_values_support import extraction_result, item
from backend.tests.api.test_document_total_sequences import ENGAGEMENT, ORG, MemoryDriver
from backend.tests.document_total_model import DOC, SETUPS

Row = dict[str, Any]
OLD = "DOC-OLD"


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch) -> MemoryDriver:
    driver = MemoryDriver(monkeypatch)
    driver.setup(SETUPS["one"])
    return driver


def gas(quantity: Any, meter: str = "M1", start: str = "2025-01-01", end: str = "2025-01-31", unit: str = "MMBtu",
        account: str = "11111111", **more: Any) -> Row:
    return {"fuel_type": "natural_gas", "activity_quantity": (quantity, unit), "activity_unit": unit, "service_period_start": start,
            "service_period_end": end, "account_number": account, "meter_number": meter, **more}


def fill_up(quantity: Any, day: str) -> Row:
    return {"fuel_type": "Motor Gasoline", "activity_quantity": (quantity, "gallons"), "activity_unit": "gallons", "transaction_date": day}


def items_of(rows: list[Row], document_id: str, evidence_id: str, numbered: bool = True,
             flags: dict[str, list[str]] | None = None) -> list[dict[str, Any]]:
    out = []
    for index, row in enumerate(rows):
        for name, held in row.items():
            value, unit = held if isinstance(held, tuple) else (held, None)
            one = item(name, value, unit, record_index=index if numbered else None, document_id=document_id, evidence_id=evidence_id,
                       flags=(flags or {}).get(name))
            one["record_key"] = one["source_reference"]["record_key"] = f"r{index}:{row.get('meter_number') or index}"
            one["source_reference"].update(page_number=index + 1, record_id_kind="meter")
            out.append(one)
    return out


def read(page: MemoryDriver, *rows: Row, canonical: str = STATIONARY, document_id: str = DOC, numbered: bool = True,
         flags: dict[str, list[str]] | None = None) -> list[dict[str, Any]]:
    evidence_id = page.store.documents[0]["evidence_id"] if document_id == DOC else f"EV-{document_id}"
    if document_id != DOC:
        page.store.documents.append({**page.store.documents[0], "document_id": document_id, "evidence_id": evidence_id,
                                     "file_name": "other.pdf"})
    items = items_of(list(rows), document_id, evidence_id, numbered, flags)
    page.store.results.setdefault(document_id, []).append(extraction_result(
        items, str(ORG), document_id=document_id, evidence_id=evidence_id, canonical_type_id=canonical))
    return items


def quantity(page: MemoryDriver, record: int | None, name: str = "activity_quantity") -> dict[str, Any]:
    return next(i for i in page.store.results[DOC][-1]["items"] if i["field_name"] == name and i["record_index"] == record)


def triggers(result: dict[str, Any]) -> set[str]:
    return {f["trigger"] for f in result["quality_checks"]} | {n["kind"] for n in result["needs_input"] if n["kind"] in (
        "statement_total_differs", "possible_double_count")}


def accept(page: MemoryDriver) -> dict[str, Any]:
    status, body = page.accept()
    assert status == 200 and body["accepted"], body
    return body


def months(year: int, *without: int) -> list[Row]:
    last = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    return [gas(10, start=f"{year}-{m:02d}-01", end=f"{year}-{m:02d}-{last[m - 1]}") for m in range(1, 13) if m not in without]


@pytest.mark.parametrize("canonical, rows, warning", [
    (STATIONARY, [gas(100), gas(100)], "duplicate_statement_in_same_file"),
    (STATIONARY, [gas(100), gas(120, start="2025-01-10", end="2025-02-09")], "overlapping_period"),
    (STATIONARY, months(2025, 7), "missing_month"),
    (STATIONARY, [gas(100, statement_total_check="The statement's total is 200"), gas(50, "M2")], "statement_total_differs"),
    (STATIONARY, [gas(5, start="2024-12-15", end="2025-01-14"), gas(50, start="2025-01-15", end="2025-02-14")],
     "cross_year_counted_in_full"),
    (STATIONARY, [gas(5, start="2023-12-01", end="2023-12-31"), gas(50)], "outside_period"),
    (MOBILE, [fill_up(10, "2023-03-01"), fill_up(20, "2025-04-01")], "outside_period"),
])
def test_what_the_checks_say_before_accept_they_say_after_it(
        page: MemoryDriver, canonical: str, rows: list[Row], warning: str) -> None:
    read(page, *rows, canonical=canonical)
    page.accept_all()
    before = page.recalculated()
    assert warning in triggers(before)
    accept(page)
    after = page.recalculated()
    assert page.tree()["records"] == 1
    # the same findings under the same ids, so what a reviewer answered about one before Accept still answers it
    assert {(f["id"], f.get("signature"), f["message"]) for f in before["quality_checks"]} \
        == {(f["id"], f.get("signature"), f["message"]) for f in after["quality_checks"]}
    assert [n for n in before["needs_input"] if n["kind"] in ("possible_double_count", "statement_total_differs")] \
        == [n for n in after["needs_input"] if n["kind"] in ("possible_double_count", "statement_total_differs")]


def test_a_log_uploaded_twice_is_still_one_when_both_totals_are_accepted(page: MemoryDriver, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [fill_up(10, "2025-03-01"), fill_up(20, "2025-04-01"), fill_up(35, "2025-05-01")]
    read(page, *rows, canonical=MOBILE)
    read(page, *rows, canonical=MOBILE, document_id=OLD)
    accept(page)
    of = {d["document_id"]: d for d in page.store.documents}
    monkeypatch.setattr(record_api.documents_api.current_upload_service(), "get_document", of.__getitem__)
    assert page.run(record_api.accept_record, ENGAGEMENT, OLD, page.request, None, page.user, {}, None)[0] == 200
    (found,) = [f for f in page.recalculated()["quality_checks"]
                if f["trigger"] == "same_document_reuploaded_with_different_file_name"]
    assert found["documents"] == [DOC, OLD] and found["open"]


def test_a_revised_bill_with_two_meters_still_names_the_bill_it_replaces(page: MemoryDriver) -> None:
    for one in read(page, gas(100, supersedes_reference="INV-77"), gas(50, "M2", supersedes_reference="INV-77")):
        if one["field_name"] == "supersedes_reference":
            one["source_reference"]["reference_key"] = "INV-77"
    for one in read(page, gas(98), gas(49, "M2"), document_id=OLD):
        if one["field_name"] == "activity_quantity":
            one["source_reference"]["bill_ids"] = ["INV-77"]
    before = triggers(page.recalculated())
    accept(page)
    assert "revised_bill_replaces_earlier" in before and before == triggers(page.recalculated())


def test_a_line_and_its_schedule_show_the_flag_on_the_total(page: MemoryDriver) -> None:
    read(page, gas(100), gas(100))
    accept(page)
    result = page.recalculated()
    ((line, schedule),) = page.schedules(result)
    (row,) = line["step1"]["rows"]
    for shown in (row, *schedule["rows"], *schedule["values"]):  # once, not once for each of the two pages
        assert [q["trigger"] for q in shown["quality"]] == ["duplicate_statement_in_same_file"]


def test_a_month_no_bill_covers_stays_empty_in_the_schedule(page: MemoryDriver) -> None:
    read(page, *months(2025, 7))
    shown = accept(page)
    coverage = {m["month"]: (m["status"], m["quantity"]) for m in page.schedules(page.recalculated())[0][1]["coverage"]}
    assert coverage["2025-07"] == ("no_document", None)
    assert all(v == ("counted", 10) for k, v in coverage.items() if k != "2025-07")
    record = shown["record"]  # another total: shared by days over the months its bills cover
    assert page.save({**record, "quantity": {**record["quantity"], "number": 334}}, shown["version"])[0] == 200
    accept(page)
    coverage = {m["month"]: (m["status"], m["quantity"]) for m in page.schedules(page.recalculated())[0][1]["coverage"]}
    assert coverage["2025-07"] == ("no_document", None) and coverage["2025-01"] == ("counted", 31)
    assert sum(q for _, q in coverage.values() if q) == pytest.approx(334)


@pytest.mark.parametrize("typed, kept", [
    (("2025-01-02", "2025-12-31"), {"missing_month"}),  # a day less leaves July as it was
    (("2025-01-01", "2025-06-30"), {"missing_month"}),
])
def test_dates_corrected_on_the_total_do_not_fill_a_month_nobody_billed(
        page: MemoryDriver, typed: tuple[str, str], kept: set[str]) -> None:
    read(page, *months(2025, 7))
    shown = page.show()
    page.save({**shown["record"], "period_start": typed[0], "period_end": typed[1]}, shown["version"])
    accept(page)
    result = page.recalculated()
    (found,) = [f for f in result["quality_checks"] if f["trigger"] in kept]
    assert "Jul 2025" in found["detail"]["missing_months"]


def test_dates_the_reviewer_gave_the_total_hold_for_its_records(page: MemoryDriver) -> None:
    undated = {k: v for k, v in gas(50, "M2").items() if not k.startswith("service_period")}
    read(page, gas(100, start="2052-01-01", end="2052-01-31"), undated)
    before = triggers(page.recalculated())
    assert {"outside_period", "date_missing"} <= before
    shown = page.show()
    page.save({**shown["record"], "period_start": "2025-01-01", "period_end": "2025-12-31"}, shown["version"])
    accept(page)
    assert triggers(page.recalculated()) == set()  # both records are of the year the reviewer gave


def test_dates_only_sustentras_ai_read_are_the_records_once_the_total_is_accepted(page: MemoryDriver) -> None:
    read(page, gas(100), gas(120, start="2025-01-10", end="2025-02-09"),
         flags={"service_period_start": ["ai_suggested"], "service_period_end": ["ai_suggested"]})
    accept(page)
    assert "overlapping_period" in triggers(page.recalculated())
    assert "date_missing" not in triggers(page.recalculated())


# --- which quantity counts ----------------------------------------------------------------------------------------------
def two_quantities(page: MemoryDriver) -> None:
    read(page, gas(100, unit="therms"), gas(40, "M2", unit="ccf", alternate_quantity=(410, "therms"), quantity_basis="primary"))
    page.accept_others([i for i in page.store.results[DOC][-1]["items"] if i["field_name"] != "quantity_basis"])
    assert page.decide(quantity(page, 1), "rejected", None, None)[0] == 200


def test_a_record_whose_first_quantity_was_rejected_counts_by_its_second(page: MemoryDriver) -> None:
    two_quantities(page)
    before = page.lines()
    assert before == {("F1", "natural-gas"): pytest.approx(51)}  # 100 + 410 therms
    body = accept(page)
    assert (body["record"]["quantity"]["number"], body["record"]["quantity"]["unit"]) == (510, "therms")
    assert page.lines() == before


def test_a_rejected_second_quantity_that_counts_is_not_added(page: MemoryDriver) -> None:
    read(page, gas(100, unit="therms"), gas(40, "M2", unit="ccf", alternate_quantity=(410, "therms"), quantity_basis="primary"))
    for name in ("activity_quantity", "alternate_quantity"):
        assert page.decide(quantity(page, 1, name), "rejected", None, None)[0] == 200
    assert accept(page)["record"]["quantity"]["number"] == 100
    # a value of a record that was turned down is no part of the total: reading it again changes nothing
    assert page.lines() == {("F1", "natural-gas"): pytest.approx(10)}


def test_the_workpaper_says_a_rejected_value_is_rejected_and_not_counted(page: MemoryDriver) -> None:
    two_quantities(page)
    accept(page)
    listed = {(v["record_index"], v["field"]): v["decision"] for v in page.register()}
    assert listed[(1, "Activity quantity")] == "rejected"
    assert listed[(0, "Activity quantity")] == listed[(1, "Alternate quantity")] == "Counted in the document's total"


def first_turned_down(page: MemoryDriver, numbered: bool = True) -> None:
    """The second bill's first quantity is rejected and nobody has decided its second."""

    other = gas(40, "M2", unit="ccf", alternate_quantity=(41, "MMBtu"), quantity_basis="primary")
    if numbered:
        read(page, gas(100), other)
    else:  # a bill of one record, which the read gives no number, and a record a person added
        read(page, other, numbered=False)
        assert page.add([{"field_name": "activity_quantity", "value": 100, "unit": "MMBtu"}, *(
            {"field_name": k, "value": v} for k, v in gas(100).items() if k not in ("activity_quantity", "activity_unit"))])[0] == 200
    assert page.decide(quantity(page, 1 if numbered else None, "activity_quantity"), "rejected", None, None)[0] == 200


@pytest.mark.parametrize("numbered", [True, False])
def test_a_second_quantity_nobody_decided_waits_beside_the_total(page: MemoryDriver, numbered: bool) -> None:
    first_turned_down(page, numbered)
    index = 1 if numbered else None
    body = accept(page)
    assert body["record"]["quantity"]["number"] == 100 and index not in body["counted_in_total"]
    assert page.lines() == {("F1", "natural-gas"): 100}
    waiting = [a for a in page.recalculated()["awaiting_review"]]
    assert len(waiting) == 1 and "alternate_quantity" in waiting[0]["fields"]
    tree = page.tree()
    assert tree["records"] == 2 and tree["to_review"] > 0
    said = {v["field"]: v["decision"] for v in page.register() if v["record_index"] == index and "total-" not in v["candidate_id"]}
    assert said["Activity quantity"] == "rejected" and said["Alternate quantity"] == "not reviewed"
    assert "Counted in the document's total" not in said.values()
    ((_, schedule),) = page.schedules(page.recalculated())
    assert len({r["record_key"] for r in schedule["rows"]}) == len(schedule["rows"]) == 2
    assert [v["decision"] for v in schedule["values"]] == ["accepted", "rejected"]

    second = quantity(page, index, "alternate_quantity")
    assert page.decide(second, "rejected", None, None)[0] == 200  # turned down too: the total stands and nothing waits
    assert page.lines() == {("F1", "natural-gas"): 100}
    assert page.show()["accepted"] and page.tree()["to_review"] == 0


def test_a_second_quantity_accepted_with_the_documents_word_that_the_first_counts_stays_in_sight(page: MemoryDriver) -> None:
    first_turned_down(page)
    accept(page)
    assert page.accept_all()[0] == 200  # it accepts which of the two counts as well: the one that was turned down
    assert page.lines() == {("F1", "natural-gas"): 100}
    assert page.tree()["records"] == 2 and page.show()["counted_in_total"] == [0]
    assert [a["fields"] for a in page.recalculated()["awaiting_review"]] == [["activity_quantity"]]


def test_a_second_quantity_accepted_beside_the_total_is_added_when_the_total_is_accepted_again(page: MemoryDriver) -> None:
    first_turned_down(page)
    accept(page)
    assert page.decide(quantity(page, 1, "alternate_quantity"), "accepted", None, None)[0] == 200
    assert page.show()["accepted"] is None and page.lines() == {}  # the document has another figure now: all of it waits
    assert page.accept()[0] == 409
    assert accept(page)["record"]["quantity"]["number"] == 141
    assert page.lines() == {("F1", "natural-gas"): 141}


# --- a record that is not known to be on the other's line ------------------------------------------------------------------
@pytest.mark.parametrize("second", [
    gas(50, "M2", account="99999999"),  # an account Setup does not list
    {k: v for k, v in gas(50, "M2").items() if k not in ("account_number", "meter_number")},  # nothing says where
])
def test_a_figure_of_an_unknown_place_is_not_added_to_a_known_one(page: MemoryDriver, second: Row) -> None:
    read(page, {**gas(100), "facility_name": "Kent Cannery"}, second)
    page.accept_all()
    before = [n["message"] for n in page.recalculated()["needs_input"] if n["kind"] == "not_on_a_line"]
    assert "its facility is not in Methodology review" in before[0]
    body = accept(page)
    assert body["record"]["quantity"]["number"] == 100 and body["counted_in_total"] == []
    assert page.lines() == {("F1", "natural-gas"): 100}
    assert [n["message"] for n in page.recalculated()["needs_input"] if n["kind"] == "not_on_a_line"] == before


def test_a_record_with_no_fuel_does_not_take_the_others(page: MemoryDriver) -> None:
    no_fuel = {k: v for k, v in gas(50, "M2").items() if k != "fuel_type"}
    read(page, gas(100), no_fuel)
    page.accept_all()
    assert accept(page)["record"]["quantity"]["number"] == 100
    assert page.lines() == {("F1", "natural-gas"): 100}
    assert any("fuel_type" in a["fields"] for a in page.recalculated()["awaiting_review"])


def test_a_saved_record_does_not_give_its_fuel_to_another_one(page: MemoryDriver) -> None:
    """The record was saved while the first one had a fuel; read again, one with none comes first."""

    first, no_fuel = gas(100), {k: v for k, v in gas(50, "M2").items() if k != "fuel_type"}
    read(page, first, no_fuel)
    shown = page.show()
    assert page.save({**shown["record"], "description": "checked"}, shown["version"])[0] == 200
    read(page, no_fuel, first)
    record = page.show()["record"]
    assert (record["quantity"]["number"], record["fuel"], record["description"]) == (50, None, "checked")


@pytest.mark.parametrize("fuel", ["kerosene", None])
def test_a_fuel_typed_for_one_record_is_not_another_ones(page: MemoryDriver, fuel: str | None) -> None:
    """"propane" was typed while M1 came first; read again, M2 does."""

    first, other = gas(100), {**gas(50, "M2"), "fuel_type": fuel}
    if fuel is None:
        del other["fuel_type"]
    read(page, first, other)
    shown = page.show()
    assert page.save({**shown["record"], "fuel": "propane"}, shown["version"])[0] == 200
    read(page, other, first)
    record = page.show()["record"]
    assert (record["quantity"]["number"], record["fuel"]) == (50, fuel and "Kerosene")
    status, body = page.accept()
    assert status == 409 and "fuel" in body["fields"]
    status, body = page.accept()
    assert (status, body.get("missing")) == ((200, None) if fuel else (422, ["fuel"]))
    assert page.lines() == ({("F1", "kerosene"): 50} if fuel else {})


def test_a_fuel_typed_for_one_record_is_not_the_totals(page: MemoryDriver) -> None:
    read(page, gas(100))
    shown = page.show()
    assert page.save({**shown["record"], "fuel": "propane"}, shown["version"])[0] == 200
    read(page, gas(100), gas(50, "M2"))
    assert page.show()["record"]["fuel"] == "Natural gas"
    status, body = page.accept()
    assert status == 409 and "fuel" in body["fields"]
    accept(page)
    assert page.lines() == {("F1", "natural-gas"): 150}


# --- each line keeps its own Accept -----------------------------------------------------------------------------------------
def rows_by_line(page: MemoryDriver) -> dict[tuple[str, str], list[float]]:
    return {k: v for k, v in page.accepted_rows().items() if v}


def test_accepting_one_line_leaves_the_others_accept(page: MemoryDriver) -> None:
    page.setup(SETUPS["two"])
    a, b = gas(100), gas(50, "M2", account="22222222")
    read(page, a, b)
    accept(page)
    read(page, b, a)
    shown = page.show()
    assert shown["accepted"] is None and not shown["can_undo_accept"]  # the record is B's now
    assert page.undo()[0] == 409
    assert accept(page)["record"]["quantity"]["number"] == 50
    assert page.lines() == {("F1", "natural-gas"): 100, ("F2", "natural-gas"): 50}
    assert rows_by_line(page) == {("F1", "natural-gas"): [100], ("F2", "natural-gas"): [50]}
    assert page.undo()[0] == 200  # B's alone
    assert page.lines() == {("F1", "natural-gas"): 100}
    accept(page)
    shown = page.show()
    page.save({**shown["record"], "description": "checked"}, shown["version"])  # and so does an edit
    assert page.lines() == {("F1", "natural-gas"): 100}


def test_an_added_record_does_not_take_the_place_of_the_accepted_one(page: MemoryDriver) -> None:
    page.setup(SETUPS["two"])
    read(page, gas(100), numbered=False)
    status, _ = page.add([{"field_name": "activity_quantity", "value": 11, "unit": "MMBtu"},
                          *({"field_name": k, "value": v} for k, v in gas(0, account="22222222").items()
                            if k in ("fuel_type", "service_period_start", "service_period_end", "account_number"))])
    assert status == 200
    accept(page)
    assert page.lines() == {("F1", "natural-gas"): 100, ("F2", "natural-gas"): 11}
    assert rows_by_line(page) == {("F1", "natural-gas"): [100]}


# --- a credit ---------------------------------------------------------------------------------------------------------------
def test_a_total_that_is_a_credit_can_be_edited(page: MemoryDriver) -> None:
    read(page, gas(100), gas(-150, "M2", start="2025-02-01", end="2025-02-28"))
    shown = accept(page)
    first = shown["record"]
    assert first["quantity"]["number"] == -50
    status, saved = page.save({**first, "description": "a credit"}, shown["version"])
    assert status == 200 and saved["accepted"] is None and saved["record"]["quantity"]["number"] == -50
    for typed, number in ((-35, -35), ("-1,035.5", -1035.5), (20, 20), (-50, -50)):  # the last one: the page's Undo
        shown = page.show()
        status, saved = page.save({**first, "quantity": {**first["quantity"], "number": typed}, "description": f"{typed}"},
                                  shown["version"])
        assert (status, saved["record"]["quantity"]["number"]) == (200, number)


def test_a_figure_that_is_no_credit_cannot_be_made_one(page: MemoryDriver) -> None:
    read(page, gas(100), gas(50, "M2"))
    shown = page.show()
    for typed in (-50, "-50"):
        record = {**shown["record"], "quantity": {**shown["record"]["quantity"], "number": typed}}
        assert page.save(record, shown["version"])[0] == 422
