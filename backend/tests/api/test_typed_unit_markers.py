"""A unit a person types with "'000", "million" or other words is refused, never counted as the bare unit (1,260 "'000
kWh" was counted as 1,260 kWh): on each route a typed unit comes in by. Fictional data only.

Hand-worked: 1 kWh = 0.003412141633 MMBtu, so 1,260,000 kWh = 4,299.298458 MMBtu and 1,260 kWh = 4.299298 MMBtu.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.concurrency import run_in_threadpool

from backend.app.api import added_values as added_values_api
from backend.app.api import reviews as reviews_api
from backend.app.domain import fuel_units
from backend.app.main import app
from backend.app.services import electricity_extractor as electricity
from backend.app.services import reported_totals as totals
from backend.app.services import document_record as rec
from backend.app.services.company_column import column
from backend.app.services.document_record import UNREADABLE_UNIT
from backend.app.services.review_field import Actor
from backend.app.services.review_bulk_service import candidate_of
from backend.tests.conftest import one_line_per_facility
from backend.tests.added_values_support import EVIDENCE, gas_bill_items, item
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_added_values import URL, Env, _co2, client, env  # noqa: F401
from backend.tests.api.test_as_printed_figures import FUEL, POWER, read, store
from backend.tests.api.test_calculation_line_review import Rows, rows  # noqa: F401
from backend.tests.api.test_company_column_api import BASE, GAS_KC, company  # noqa: F401
from backend.tests.api.test_document_total_sequences import MemoryDriver
from backend.tests.api.test_recalculation import wired  # noqa: F401
from backend.tests.document_total_model import DOC, KENT
from backend.tests.services.test_electricity_reader_gaps import HEAD, TARGETS, text_bill

MARKED = ["'000 kWh", "\u2019000 kWh", "000s kWh", "(000) kWh", "thousand kWh", "thousands of kWh", "x1000 kWh", "k kWh",
          "kWh '000", "kWh \u2019000", "kWh 000s", "kWh (000)", "kWh thousand", "kWh thousands", "kWh x1000", "kWh x 1,000",
          "million kWh", "MM kWh", "M kWh", "hundred kWh", "kWh net",
          "'000 kWh used", "thousand kWh of natural gas", "MM kWh consumed"]
KWH = 0.003412141633  # MMBtu
ROUTES = ["review", "added-values"]


def edit(client: TestClient, route: str, one: dict, value: Any, unit: str | None) -> Any:  # noqa: F811
    if route == "added-values":
        return client.post(URL, json={"field_name": one["field_name"], "record_index": None, "value": value,
                                      "location": None, "note": "Bill page 1", **({"unit": unit} if unit else {})})
    return client.put(f"/v1/evidence/{EVIDENCE}/fields/{one['field_name']}/review", json={
        "candidate": candidate_of(one), "decision": "edited", "reviewed_value": value, "reviewed_unit": unit,
        "reviewer_note": "Bill page 1"})


def bill(env: Env, column: str) -> list[dict]:  # noqa: F811
    """A bill read with its quantity in MMBtu; ``thousands``: printed in a "'000 kWh" column, so the read multiplied it."""

    items = gas_bill_items(4299.298458 if column == "thousands column" else 103.7, plant="Kansas City Plant")
    if column == "thousands column":
        items[1].update(raw_value="1,260,000", validation_flags=["unit_converted"])
        items[2].update(raw_value="'000 kWh")
    env.read(items)
    return items


@pytest.mark.parametrize("column", ["plain", "thousands column"])
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("unit", MARKED)
def test_a_marked_unit_typed_on_a_value_is_refused(env: Env, client: TestClient, unit: str, route: str,  # noqa: F811
                                                   column: str) -> None:
    items = bill(env, column)
    saved = len(env.saved())
    for one, value, typed in ((items[1], "1260", unit), (items[2], unit, None)):  # beside the number, and as the unit field
        refused = edit(client, route, one, value, typed)
        assert refused.status_code == 422 and refused.json()["detail"] == UNREADABLE_UNIT, (one["field_name"], refused.text)
    assert len(env.saved()) == saved


@pytest.mark.parametrize("route", ROUTES)
def test_the_unit_as_it_is_still_counts(env: Env, client: TestClient, route: str) -> None:  # noqa: F811
    items = bill(env, "plain")
    assert edit(client, route, items[1], "1260000", "kWh").status_code in (200, 201)
    assert _co2(env) == pytest.approx(1_260_000 * KWH * 53.06 / 1000)


def test_a_new_added_value_with_a_marked_unit_is_refused(env: Env, client: TestClient) -> None:  # noqa: F811
    saved = len(env.saved())
    body = {"field_name": "activity_quantity", "record_index": "new", "value": "1260", "unit": "'000 kWh",
            "location": None, "note": "Bill page 2"}
    refused = client.post(URL, json=body)
    assert refused.status_code == 422 and refused.json()["detail"] == UNREADABLE_UNIT and len(env.saved()) == saved


# --- the document record panel: typing, Accept, Step 1 --------------------------------------------------------------
@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch) -> MemoryDriver:
    driver = MemoryDriver(monkeypatch)
    driver.setup([{"facilityId": "F1", "name": KENT, "egridSubregion": "NWPP"}])
    return driver


def panel(page: MemoryDriver, header: str) -> dict[str, Any]:
    """The panel of a bill the real reader read, its column headed ``header``."""

    parsed = {**text_bill(f"Facility: {KENT}\n{HEAD}Meter\tPeriod\t{header}\nM-1\tJan\t1,260\n"), "document_id": DOC}
    items = electricity.ElectricityExtractor().extract(parsed, TARGETS, EVIDENCE).candidates
    store(page, items, POWER)
    answer = page.show()
    read_as = answer["record"]["quantity"]  # 1,260 kWh, or 1,260 thousand kWh
    assert read_as["number"] == (1260 if "000" in header else 1.26) and read_as["unit"], answer["record"]
    return answer


def step1(page: MemoryDriver) -> list[tuple[float, str]]:
    return [(line["step1"]["total"]["quantity"], line["step1"]["total"]["unit"])
            for line in page.recalculated()["calculation_lines"] if line["step1"]["rows"]]


@pytest.mark.parametrize("header", ["Usage (kWh)", "Usage ('000 kWh)"])
@pytest.mark.parametrize("unit", MARKED)
def test_the_record_keeps_what_was_typed_and_does_not_count_it(page: MemoryDriver, header: str, unit: str) -> None:
    answer = panel(page, header)
    record = {**answer["record"], "quantity": {**answer["record"]["quantity"], "number": "1260", "unit": unit}}
    status, saved = page.save(record, answer["version"])
    assert status == 200, saved
    assert (saved["record"]["quantity"]["number"], saved["record"]["quantity"]["unit"]) == (1260, unit)  # as typed
    status, refused = page.accept()
    assert status == 422 and "quantity.unit" in refused["missing"], refused
    assert page.decisions() == [] and step1(page) == []


@pytest.mark.parametrize("header", ["Usage (kWh)", "Usage ('000 kWh)"])
def test_from_typing_to_step_1_in_the_unit_as_it_is(page: MemoryDriver, header: str) -> None:
    answer = panel(page, header)
    record = {**answer["record"], "date_kind": "period", "period_start": "2025-01-01", "period_end": "2025-01-28",
              "quantity": {**answer["record"]["quantity"], "number": "1260000", "unit": "kWh"}}
    assert page.save(record, answer["version"])[0] == 200
    status, accepted = page.accept()
    assert status == 200, accepted
    ((quantity, unit),) = step1(page)
    assert fuel_units.convert(quantity, unit, "kWh") == pytest.approx(1_260_000)


def test_the_second_quantity_and_the_heat_content_of_the_record(page: MemoryDriver) -> None:
    store(page, read(FUEL, "ccf", (1284.0,), "1.0370"), FUEL)
    answer = page.show()
    heat = answer["record"]["other_values"][0]
    record = {**answer["record"], "other_values": [{**heat, "unit": "MMBtu/'000 scf"}],
              "quantity_second": {"number": "5", "unit": "thousand therms", "number_location": None, "unit_location": None}}
    assert page.save(record, answer["version"])[0] == 200
    status, refused = page.accept()
    assert status == 422 and set(refused["missing"]) == {f"other_values.{heat['id']}.unit", "quantity_second.unit"}


# --- the calculation panel ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("unit", ["'000 therm", "thousand therms", "therm (000)", "MM therms", "hundred therms"])
def test_a_figure_typed_on_a_calculation_line_is_not_converted_without_the_marker(
        act_as: Any, company: Rows, wired: Any, unit: str, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    one_line_per_facility(monkeypatch)
    wired.documents.clear()
    wired.results.clear()
    wired.reviews.clear()
    bills = read(FUEL, "therm")
    for one in bills:
        if one["field_name"] == "facility_name":
            one["normalized_value"] = "Kansas City Plant"
    wired.documents.append({"document_id": DOC, "engagement_id": "ENG-1", "org_id": str(ORG_A), "file_name": "bill.pdf"})
    wired.results[DOC] = [{"items": bills, "canonical_type_id": FUEL, "org_id": str(ORG_A), "document_id": DOC}]
    wired.reviews[DOC] = [{"candidate_id": i["candidate_id"], "field_name": i["field_name"], "decision": "accepted",
                           "reviewed_value": i["normalized_value"], "reviewed_unit": i["unit"], "document_id": DOC,
                           "org_id": str(ORG_A), "candidate_snapshot": i} for i in bills]
    act_as("org_member", ORG_A)
    with TestClient(app) as http:
        line = next(ln for ln in http.get("/v1/engagements/ENG-1/recalculation").json()["calculation_lines"]
                    if ln["key"] == GAS_KC)
        path = f"/v1/engagements/ENG-1/calculation-lines/{line['key']}/inputs/activity.total/recomputed"
        written = len(company.events)
        refused = http.post(path, json={"action": "edit", "value": 43, "unit": unit, "reason": "read again"})
        assert refused.status_code == 422, refused.text
        assert len(company.events) == written
        kept = http.post(path, json={"action": "edit", "value": 43000, "unit": "therm", "reason": "read again"})
        assert kept.status_code == 200, kept.text
        assert company.events[-1]["record"]["decision"]["value"] == pytest.approx(4300)  # MMBtu


# --- the company column ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value_id", ["activity.total", "hhv.1"])
@pytest.mark.parametrize("unit", ["'000 kWh used", "thousand therms", "thousand gallons of diesel", "MMBtu/'000 scf"])
def test_a_company_value_typed_with_a_marked_unit_is_refused(act_as: Any, company: Rows, value_id: str,  # noqa: F811
                                                             unit: str, monkeypatch: pytest.MonkeyPatch) -> None:
    one_line_per_facility(monkeypatch)
    if value_id.startswith("hhv") != ("/" in unit):
        pytest.skip("a heat content's unit has a per; an activity's has none")
    act_as("org_member", ORG_A)
    with TestClient(app) as http:
        assert http.post(f"{BASE}/locate", json={"document_id": "WB-1"}).status_code == 200
        written = len(company.events)
        refused = http.post(f"{BASE}/values/{value_id}", json={"line_key": GAS_KC, "action": "edit", "value": 1260,
                                                               "unit": unit, "reason": "their workbook"})
        assert refused.status_code == 422 and "unit is not valid" in refused.json()["detail"], refused.text
        assert len(company.events) == written


@pytest.mark.parametrize("unit", ["'000 t CO2e", "t CO2e x 1000", "MM t CO2e"])
def test_a_company_total_with_a_marker_is_not_counted(act_as: Any, company: Rows, unit: str,  # noqa: F811
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    one_line_per_facility(monkeypatch)
    act_as("org_member", ORG_A)
    with TestClient(app) as http:
        http.post(f"{BASE}/locate", json={"document_id": "WB-1"})
        assert http.post(f"{BASE}/values/total", json={"line_key": GAS_KC, "action": "edit", "value": 5, "unit": unit,
                                                       "reason": "their workbook"}).status_code == 200
        line = next(ln for ln in http.get("/v1/engagements/ENG-1/recalculation").json()["calculation_lines"]
                    if ln["key"] == GAS_KC)
        assert line.get("reported_total_co2e_t") is None


# --- a figure of the company's inventory document: read whole before this change too, so this only keeps it so ------
@pytest.mark.parametrize(("unit", "tonnes"), [
    ("tCO2e", 1260), ("thousand tCO2e", None), ("'000 tCO2e", None), ("tCO2e (000s)", None), ("MM tCO2e", None), ("tCO2e x1000", None)])
def test_a_reported_figure_with_a_marker_is_not_counted(unit: str, tonnes: float | None) -> None:
    one = item("scope1_total", 1260, "tCO2e")
    review = {"decision": "edited", "reviewed_value": 1260, "reviewed_unit": unit}
    found = totals.figure_of(one, review, {"document_id": "D", "file_name": "f"})
    assert (found.value_t if found else None) == tonnes


# --- harmless wording counts; a value added by hand and the document's own words are not excused ----------------------
@pytest.mark.parametrize("unit", ["kWh used", "kWh usage", "kWh use", "kWh consumed", "kWh consumption", "kWh (billed)",
                                  "kWh metered", "kWh delivered", "kWh purchased", "kWh received", "total kWh",
                                  "actual kWh", "estimated kWh", "US kWh", "kWh of natural gas", "kWh of gas",
                                  "kWh on-peak", "kWh off peak", "kWh on/off peak", "kWh's"])
@pytest.mark.parametrize("route", ROUTES)
def test_harmless_wording_counts_at_the_unit_s_size(env: Env, client: TestClient, route: str, unit: str) -> None:  # noqa: F811
    items = bill(env, "plain")
    done = edit(client, route, items[1], "1260000", unit)
    assert done.status_code in (200, 201), done.text
    assert _co2(env) == pytest.approx(1_260_000 * KWH * 53.06 / 1000)


def before_the_fix(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let a marked unit be saved, as it was before it was refused."""

    for module in (added_values_api, reviews_api):
        for name in ("partly_read_unit", "typed_unit_refused"):
            monkeypatch.setattr(module, name, lambda *a, **k: False, raising=False)


def test_a_value_added_before_keeps_no_excuse_for_its_unit(env: Env, client: TestClient,  # noqa: F811
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    bill(env, "plain")
    with monkeypatch.context() as patch:
        before_the_fix(patch)
        added = client.post(URL, json={"field_name": "activity_quantity", "record_index": "new", "value": "1260",
                                       "unit": "'000 kWh", "location": None, "note": "Bill page 2"})
    assert added.status_code == 201, added.text
    one = next(d for d in env.saved() if "::added-" in d["candidate_id"])
    saved = len(env.saved())
    for unit in ("'000 kWh", None):  # sent again, or left as it stands
        refused = client.put(f"/v1/evidence/{EVIDENCE}/fields/activity_quantity/review", json={
            "candidate": one["candidate_snapshot"], "decision": "edited", "reviewed_value": 1300, "reviewed_unit": unit,
            "reviewer_note": "Bill page 2"})
        assert refused.status_code == 422 and refused.json()["detail"] == UNREADABLE_UNIT, (unit, refused.text)
        again = client.post(URL, json={"field_name": "activity_quantity", "record_index": added.json()["record_index"],
                                       "value": "1300", "location": None, "note": "Bill page 2",
                                       **({"unit": unit} if unit else {})})
        assert again.status_code == 422 and again.json()["detail"] == UNREADABLE_UNIT, (unit, again.text)
    assert len(env.saved()) == saved


@pytest.mark.parametrize("unit", ["'000 kWh", "thousand therms"])
def test_the_document_s_own_words_never_excuse_a_multiplier(env: Env, client: TestClient, unit: str) -> None:  # noqa: F811
    items = bill(env, "plain")
    items[1]["unit"] = unit
    env.read(items)
    refused = edit(client, "review", items[1], "1300", unit)
    assert refused.status_code == 422 and refused.json()["detail"] == UNREADABLE_UNIT, refused.text


def test_the_record_does_not_excuse_the_unit_of_a_value_added_before(page: MemoryDriver,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    parsed = {**text_bill(f"Facility: {KENT}\n{HEAD}Meter\tPeriod\tUsage (kWh)\nM-1\tJan\t1,260\n"), "document_id": DOC}
    items = electricity.ElectricityExtractor().extract(parsed, TARGETS, EVIDENCE).candidates
    dates = [{**i, "normalized_value": day} for i in items for name, day in
             (("service_period_start", "2025-01-01"), ("service_period_end", "2025-01-31")) if i["field_name"] == name]
    store(page, [i for i in items if i["field_name"] not in ("activity_quantity", "activity_unit", "service_period_start",
                                                            "service_period_end")] + dates, POWER)

    with monkeypatch.context() as patch:  # added with the highlighter before the fix
        before_the_fix(patch)
        body = added_values_api.AddedValueRequest(field_name="activity_quantity", value="1260", unit="'000 kWh",
                                                  note="Bill page 1")

        async def route() -> Any:
            return await run_in_threadpool(added_values_api.add_value, DOC, body, page.request, page.user, None)

        status, added = page.run(route)
    assert status == 200, added  # called as a function: no status of its own
    answer = page.show()
    assert answer["record"]["quantity"]["unit"] == "'000 kWh", answer["record"]
    status, refused = page.accept()  # Accept as it stands: the words on it are the reviewer's, not the document's
    assert status == 422 and "quantity.unit" in refused["missing"], refused


@pytest.mark.parametrize("unit", ["MMBtu/'000 scf", "thousand therms"])
def test_the_workbook_s_own_words_never_excuse_a_multiplier(unit: str) -> None:
    value_id = "hhv.1" if "/" in unit else "activity.total"
    record = {"field_id": column.stream(value_id), "decision": None, "history": [], "suggestion": {"value": 1.0, "unit": unit}}
    spec = column.cv.Spec(value_id, "line", "1", "Value")
    with pytest.raises(column.ReviewInvalid):
        column.decide(record, spec, "edit", value=1260, unit=unit, reason="their workbook", read_cell=lambda *a: None,
                      actor=Actor(user_id="u", name="Mia Ember", login="m@acme.test"), now=datetime.now(UTC))
