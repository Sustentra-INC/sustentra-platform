"""PRO-105: the line's Accepted values table (Claire's "Data Point Review" sheet, rows 8-15 and F2:H10)."""

from __future__ import annotations

from typing import Any

from backend.app.services import document_record as rec
from backend.tests.services.test_calculation_lines import GAS_KC, _engagement, _gas, _tree_service
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own


def _store(*bills: tuple[str, dict]) -> FakeStore:
    store = FakeStore()
    for document_id, record in bills:
        store.add_document(document_id, "CT-S1-FUELQTY", [record])
        store.reviews[document_id] = [{**r, "review_decision_id": f"{r['candidate_id']}#1"} for r in store.reviews[document_id]]
    return store


def _draft(store: FakeStore, document_id: str, start: str | None, end: str | None, quantity: float, **extra: Any) -> dict:
    return {"fuel": "Natural gas", "date_kind": "period", "period_start": start, "period_end": end, "date": None,
            "quantity": {"number": quantity, "unit": "MMBtu"}, "quantity_second": None, "other_values": [],
            "description": None, "reference": [], **extra}


def _signed(store: FakeStore, document_id: str, draft: dict, by: str = "Ana Reyes", at: str = "2025-04-02T10:00:00Z",
            ids: list[str] | None = None) -> dict:
    live = ids if ids is not None else [r["review_decision_id"] for r in store.reviews[document_id]]
    return {rec.KEY: {"draft": draft, "accepted": {"by": by, "user_id": "u1", "at": at, "decision_ids": live}}}


def _table(store: FakeStore, decisions: dict) -> dict:
    schedule = _tree_service(store).schedule(_engagement(), _own, GAS_KC, decisions)
    assert schedule is not None
    return schedule["accepted_values"]


def test_one_row_per_accepted_record_sorted_by_period_with_the_sheets_columns() -> None:
    store = _store(("BILL-B", _gas(280, "2025-02-16", "2025-03-15", heat_content=1036)),
                   ("BILL-A", _gas(310, "2025-01-16", "2025-02-15")), ("BILL-N", _gas(90, "2025-04-01", "2025-04-30")))
    decisions = {
        "BILL-B": _signed(store, "BILL-B", _draft(store, "BILL-B", "2025-02-16", "2025-03-15", 280,
                                                    description="Winter bill", other_values=[
                                                        {"id": "o1", "type": "heat_content", "label": "Heat content (HHV)",
                                                         "number": 1036, "unit": "Btu/scf", "value": None}])),
        "BILL-A": _signed(store, "BILL-A", _draft(store, "BILL-A", "2025-01-16", "2025-02-15", 310,
                                                    quantity_second={"number": 3100, "unit": "therm"})),
    }  # BILL-N has no sign-off: not shown
    table = _table(store, decisions)
    assert table["columns"] == ["period_date", "activity_quantity", "other_values", "description", "source", "accepted_by"]
    first, second = table["rows"]
    assert first["period_date"] == "01/16/25 – 02/15/25" and second["period_date"] == "02/16/25 – 03/15/25"
    place = {"document_id": "BILL-A", "file_name": "BILL-A.pdf", "candidate_id": "BILL-A:1:activity_quantity", "page": 1,
             "sheet": None, "cell": None, "line": None, "highlight": None}
    # each value carries its own source; the second quantity here has no field on the read, so no place is stored
    assert first["activity_quantity"] == [{"number": 310, "unit": "MMBtu", "source": place,
                                           "unit_source": {**place, "candidate_id": "BILL-A:1:activity_unit"}},
                                          {"number": 3100, "unit": "therm", "source": None, "unit_source": None}]
    assert first["other_values"] == [] and first["description"] is None
    assert second["other_values"] == [{"label": "Heat content (HHV)", "number": 1036, "unit": "Btu/scf", "value": None,
                                       "source": {**place, "document_id": "BILL-B", "file_name": "BILL-B.pdf",
                                                  "candidate_id": "BILL-B:1:heat_content"}, "unit_source": None}]
    assert second["description"] == "Winter bill"
    assert first["source"] == {"document_id": "BILL-A", "file_name": "BILL-A.pdf",
                               "candidate_id": "BILL-A:1:activity_quantity", "page": 1, "sheet": None, "cell": None}
    assert first["accepted_by"] == {"name": "Ana Reyes", "initials": "AR", "at": "2025-04-02T10:00:00Z"}
    assert "days" not in first and set(first) == {"period_date", "activity_quantity", "other_values", "description",
                                                  "source", "accepted_by"}


def test_a_single_date_and_no_date_and_the_optional_columns_hide_when_empty() -> None:
    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15")), ("BILL-B", _gas(280, "2025-02-16", "2025-03-15")))
    decisions = {
        "BILL-A": _signed(store, "BILL-A", _draft(store, "BILL-A", None, None, 310, date_kind="date", date="2025-03-05")),
        "BILL-B": _signed(store, "BILL-B", _draft(store, "BILL-B", None, None, 280)),
    }
    table = _table(store, decisions)
    assert table["columns"] == ["period_date", "activity_quantity", "source", "accepted_by"]
    assert [r["period_date"] for r in table["rows"]] == ["03/05/25", None]  # a record with no date goes last


def test_a_record_whose_accept_no_longer_stands_is_not_shown() -> None:
    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15")), ("BILL-B", _gas(280, "2025-02-16", "2025-03-15")))
    decisions = {"BILL-A": _signed(store, "BILL-A", _draft(store, "BILL-A", "2025-01-16", "2025-02-15", 310)),
                 "BILL-B": _signed(store, "BILL-B", _draft(store, "BILL-B", "2025-02-16", "2025-03-15", 280),
                                   ids=["a-decision-that-was-taken-back"])}
    assert [r["source"]["document_id"] for r in _table(store, decisions)["rows"]] == ["BILL-A"]
    assert _table(_store(("BILL-A", _gas())), {}) == {"columns": ["period_date", "activity_quantity", "source", "accepted_by"],
                                                       "rows": []}


def test_the_days_column_is_gone_and_the_older_keys_stay() -> None:
    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15")))
    schedule = _tree_service(store).schedule(_engagement(), _own, GAS_KC, {})
    assert schedule is not None
    assert "days" not in schedule["rows"][0]["date"] and "days" not in schedule["values"][0]
    assert {"values", "rows", "coverage", "columns", "history"} <= set(schedule)


def test_each_value_carries_its_own_highlight_the_reviewers_place_winning_over_the_reads() -> None:
    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15", heat_content=1036)))
    box = {"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.02}
    for item in store.results["BILL-A"][0]["items"]:
        if item["field_name"] == "activity_quantity":
            item["source_reference"] = {"document_id": "BILL-A", "page_number": 2, "bounding_box": box}
    for review in store.reviews["BILL-A"]:  # the reviewer drew the heat content on page 3
        if review["field_name"] == "heat_content":
            review["reviewed_location"] = {"kind": "page", "page_number": 3, "bounding_box": {**box, "y": 0.5}}
    draft = _draft(store, "BILL-A", "2025-01-16", "2025-02-15", 310, other_values=[
        {"id": "o1", "type": "heat_content", "label": "Heat content (HHV)", "number": 1036, "unit": "Btu/scf", "value": None},
        {"id": "o2", "type": "other_value", "label": "Note", "number": None, "unit": None, "value": "x"}])
    row = _table(store, {"BILL-A": _signed(store, "BILL-A", draft)})["rows"][0]
    assert (row["activity_quantity"][0]["source"]["page"], row["activity_quantity"][0]["source"]["highlight"]) == (2, box)
    heat, generic = row["other_values"]
    assert (heat["source"]["page"], heat["source"]["highlight"]) == (3, {**box, "y": 0.5})
    assert generic["source"] is None  # a value the reviewer made: the read has no field, so no place is stored


def test_a_pairs_number_and_unit_and_a_hand_added_value_show_the_locations_the_record_holds() -> None:
    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15")))
    box = {"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.02}
    unit_box = {**box, "x": 0.5}
    draft = _draft(store, "BILL-A", "2025-01-16", "2025-02-15", 310,
                   quantity_second={"number": 3100, "unit": "therm",
                                    "number_location": {"kind": "page", "page": 1, "region": box},
                                    "unit_location": {"kind": "page", "page": 1, "region": unit_box}},
                   other_values=[
                       {"id": "o1", "type": "carbon_content", "label": "Carbon content (CC)", "number": 14, "unit": "kg/MMBtu",
                        "value": None, "number_location": {"kind": "cell", "sheet": "Bill", "cell": "B4"},
                        "unit_location": {"kind": "cell", "sheet": "Bill", "cell": "C4"}, "location": None},
                       {"id": "o2", "type": "other_value", "label": "Note", "number": None, "unit": None, "value": "x",
                        "number_location": None, "unit_location": None, "location": {"kind": "line", "line": 7}}])
    draft["quantity"] = {"number": 310, "unit": "MMBtu", "number_location": None,
                         "unit_location": {"kind": "page", "page": 2, "region": unit_box}}
    row = _table(store, {"BILL-A": _signed(store, "BILL-A", draft)})["rows"][0]
    first, second = row["activity_quantity"]
    assert first["source"]["candidate_id"] == "BILL-A:1:activity_quantity" and first["source"]["page"] == 1  # the read's place
    assert (first["unit_source"]["page"], first["unit_source"]["highlight"]) == (1, None)  # the unit's own field wins
    assert (second["source"]["page"], second["source"]["highlight"], second["source"]["candidate_id"]) == (1, box, None)
    assert (second["unit_source"]["page"], second["unit_source"]["highlight"]) == (1, unit_box)
    carbon, note = row["other_values"]  # no field on the read: the location is the record's own
    assert (carbon["source"]["sheet"], carbon["source"]["cell"], carbon["unit_source"]["cell"]) == ("Bill", "B4", "C4")
    assert note["source"]["line"] == 7 and note["unit_source"] is None


def test_a_value_the_reviewer_highlighted_again_shows_the_reviewers_location_as_its_source() -> None:
    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15")))
    box = {"x": 0.4, "y": 0.6, "width": 0.2, "height": 0.03}
    for review in store.reviews["BILL-A"]:  # the read found the quantity; the reviewer drew it elsewhere
        if review["field_name"] == "activity_quantity":
            review["reviewed_location"] = {"kind": "page", "page_number": 4, "bounding_box": box}
    draft = _draft(store, "BILL-A", "2025-01-16", "2025-02-15", 310)
    quantity = _table(store, {"BILL-A": _signed(store, "BILL-A", draft)})["rows"][0]["activity_quantity"][0]
    assert (quantity["source"]["page"], quantity["source"]["highlight"]) == (4, box)
    assert quantity["source"]["candidate_id"] == "BILL-A:1:activity_quantity"


def test_the_line_history_lists_every_accept_with_who_and_when() -> None:
    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15")))
    for review in store.reviews["BILL-A"]:
        review.update(reviewer_id="ana@example.com", reviewed_at="2025-04-02T10:00:10Z")
    schedule = _tree_service(store).schedule(_engagement(), _own, GAS_KC, {})
    assert schedule is not None
    accepts = [h for h in schedule["history"] if h["action"] == "accepted"]
    assert accepts and all(h["actor_name"] and h["at"] for h in accepts)


def test_the_line_history_lists_a_value_the_reviewer_added_with_who_and_when() -> None:
    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15")))
    for review in store.reviews["BILL-A"]:
        if review["field_name"] == "activity_quantity":  # the read found nothing; the reviewer keyed 310
            review.update(decision="edited", reviewed_value=310, reviewed_unit="MMBtu", reviewer_id="ana@example.com",
                          reviewed_at="2025-04-02T10:00:10Z", candidate_snapshot={**review["candidate_snapshot"],
                                                                                    "normalized_value": None})
    schedule = _tree_service(store).schedule(_engagement(), _own, GAS_KC, {})
    assert schedule is not None
    added = [h for h in schedule["history"] if h["action"] == "added"]
    assert len(added) == 1 and added[0]["actor_name"] and added[0]["at"] == "2025-04-02T10:00:10Z"


def test_pro_76_initials_are_the_ones_from_setup() -> None:
    """By the signer's e-mail or name in the Setup team, else worked from the name."""

    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15")), ("BILL-B", _gas(280, "2025-02-16", "2025-03-15")))
    decisions = {
        "BILL-A": _signed(store, "BILL-A", _draft(store, "BILL-A", "2025-01-16", "2025-02-15", 310), by="Ana Reyes"),
        "BILL-B": _signed(store, "BILL-B", _draft(store, "BILL-B", "2025-02-16", "2025-03-15", 280),
                          by="casey.quinn@acme.test"),
    }
    for rows in store.reviews.values():
        for row in rows:
            row["reviewer_id"], row["reviewed_at"] = "ana@acme.test", "2025-04-02T10:00:00Z"
    team = [{"name": "Ana Reyes", "email": "ana@acme.test", "initials": "AMR"}, {"name": "C. Q.", "email": "casey.quinn@acme.test", "initials": "KQ"}]
    schedule = _tree_service(store).schedule(_engagement(engagementTeam=team), _own, GAS_KC, decisions,
                                             name_of=lambda _login: "Ana Reyes")
    assert schedule is not None
    assert [r["accepted_by"]["initials"] for r in schedule["accepted_values"]["rows"]] == ["AMR", "KQ"]
    saved = [r["saved_by"] for r in schedule["rows"] if r["saved_by"]]
    assert saved and all(set(s) == {"name", "initials", "at"} for s in saved)
    people = [h for h in schedule["history"] if h["actor_name"] == "Ana Reyes"]
    assert people and {h["actor_initials"] for h in people} == {"AMR"}


def test_a_figure_stored_in_another_unit_carries_what_the_document_prints() -> None:
    """PRO-161: the table shows "3,100 therms", as the record does; one typed by hand shows as typed."""

    store = _store(("BILL-A", _gas(310, "2025-01-16", "2025-02-15")), ("BILL-B", _gas(280, "2025-02-16", "2025-03-15")))
    for document_id, number in (("BILL-A", "3,100"), ("BILL-B", "2,800")):
        for read in store.results[document_id][0]["items"]:
            if read["field_name"] == "activity_quantity":
                read.update(raw_value=number, validation_flags=["unit_converted"])
            elif read["field_name"] == "activity_unit":
                read.update(raw_value="therms")
    decisions = {"BILL-A": _signed(store, "BILL-A", _draft(store, "BILL-A", "2025-01-16", "2025-02-15", 310)),
                 "BILL-B": _signed(store, "BILL-B", _draft(store, "BILL-B", "2025-02-16", "2025-03-15", 281))}
    first, second = (r["activity_quantity"][0] for r in _table(store, decisions)["rows"])
    assert (first["number"], first["unit"], first["printed"]) == (310, "MMBtu", {"number": "3,100", "unit": "therms"})
    assert second["number"] == 281 and "printed" not in second
