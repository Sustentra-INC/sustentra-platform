"""The agreement check on the read surfaces (Evidence tree, line schedule) and the numbers.

Built on the recalculation tests' FakeStore: no database, no AI call. The check's states are written on the stored
items here (what ``ai_value_check`` writes in the pipeline); what is proved is what the surfaces and the calculation do
with them."""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from typing import Any

import pytest

from backend.app.core import config
from backend.app.services import ai_value_check as avc
from backend.app.services.reviewed_evidence import group_reviewed_records
from backend.tests.services.test_calculation_lines import GAS_KC, _engagement, _gas, _tree_service
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own, _service


@pytest.fixture
def check_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """AI_AGREEMENT_CHECK_ENABLED=true for the test (the settings are cached: cleared before and after)."""

    monkeypatch.setenv("AI_AGREEMENT_CHECK_ENABLED", "true")
    config.get_settings.cache_clear()
    yield
    monkeypatch.delenv("AI_AGREEMENT_CHECK_ENABLED")
    config.get_settings.cache_clear()


def _label(state: str, **extra: Any) -> dict[str, Any]:
    return {"v": 1, "state": state, **extra}


def _store(states: dict[str, dict[str, Any]], decision: str | None = None) -> FakeStore:
    """Three unreviewed gas bills (decision=None); ``states``: document id -> the ``ai_check`` of its quantity."""

    store = FakeStore()
    for index, (doc, label) in enumerate(states.items()):
        store.add_document(doc, "CT-S1-FUELQTY", [_gas(100 + index, "2025-01-01", "2025-01-31")], decision=decision)
        for item in store.results[doc][0]["items"]:
            if item["field_name"] == "activity_quantity" and label is not None:
                item["ai_check"] = label
                if label["state"] == "disagree":
                    item["validation_flags"] = ["ai_disagrees"]
                    item["ai_alternative"] = {"value": 6939.6, "unit": "therm",
                                              "source_reference": {"page_number": 2, "text_snippet": "Billed 6,939.6"}}
    return store


def _rows(tree: Any) -> list[dict[str, Any]]:
    """Every document row of the tree (the dicts that carry ``valuesToAccept``)."""

    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "valuesToAccept" in node:
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(tree)
    return found


def _tree(store: FakeStore) -> dict[str, Any]:
    return _tree_service(store).tree(_engagement(), _own, {})


STATES = {"A": _label("agree"), "B": _label("disagree", kind="other_quantity", ai_value=6939.6, ai_unit="therm"),
          "C": _label("ai_silent"), "D": _label("not_checked", reason="cap_reached"), "E": None}


# --- ReviewedField ---------------------------------------------------------------------------------------------------

def test_a_reviewed_field_carries_the_state_and_the_ais_other_value() -> None:
    store = _store(STATES)
    for doc, label in STATES.items():
        (record,) = group_reviewed_records({"document_id": doc, "file_name": None}, "CT-S1-FUELQTY",
                                           store.results[doc][0]["items"], [])
        field = record.fields["activity_quantity"]
        assert field.ai_check == (label or {}).get("state")
        assert (field.ai_alternative or {}).get("value") == (6939.6 if doc == "B" else None)
        assert record.fields["fuel_type"].ai_check is None  # a value with no state


# --- the Evidence tree -------------------------------------------------------------------------------------------------

def test_tree_rows_count_the_states_of_the_values_still_waiting_and_the_open_disagreements(check_on: None) -> None:
    rows = {r["document_id"]: r for r in _rows(_tree(_store(STATES)))}
    assert set(rows) == set(STATES)
    for doc, label in STATES.items():
        shown = rows[doc]["ai_check"]
        state = (label or {}).get("state") or "not_checked"
        # the bill's quantity has the state; its other five values (fuel, unit, dates, facility) have none: not_checked
        assert shown[state] >= 1 and sum(shown.values()) == 6
        assert shown["not_checked"] == (6 if state == "not_checked" else 5)
        assert rows[doc]["ai_disagrees_open"] == (1 if doc == "B" else 0)
        assert rows[doc]["valuesToAccept"] == 6


def test_an_accepted_value_leaves_the_counts(check_on: None) -> None:
    store = _store({"A": _label("disagree", kind="value", ai_value=1, ai_unit="MMBtu")}, decision="accepted")
    (row,) = _rows(_tree(store))
    assert row["ai_disagrees_open"] == 0 and sum(row["ai_check"].values()) == 0 and row["valuesToAccept"] == 0


def test_with_the_setting_off_the_tree_is_byte_identical_whatever_is_stored(check_on: None,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    with_states = _store(STATES)
    bare = copy.deepcopy(with_states)
    for results in bare.results.values():
        for item in results[0]["items"]:
            for key in ("ai_check", "ai_alternative"):
                item.pop(key, None)
            item["validation_flags"] = [f for f in item.get("validation_flags", []) if f != "ai_disagrees"]
    monkeypatch.setenv("AI_AGREEMENT_CHECK_ENABLED", "false")
    config.get_settings.cache_clear()
    off = json.dumps(_tree(with_states), sort_keys=True, default=str)
    assert "ai_check" not in off and "ai_disagrees_open" not in off
    assert off == json.dumps(_tree(bare), sort_keys=True, default=str)


def test_the_tree_off_by_default_has_no_new_key() -> None:
    config.get_settings.cache_clear()
    assert avc.enabled() is False
    assert not any("ai_check" in r for r in _rows(_tree(_store(STATES))))


# --- the line schedule -------------------------------------------------------------------------------------------------

def _schedule(store: FakeStore) -> dict[str, Any]:
    schedule = _tree_service(store).schedule(_engagement(), _own, GAS_KC, {})
    assert schedule is not None
    return schedule


def test_schedule_rows_carry_the_state_and_on_a_disagreement_what_the_ai_read_and_where(check_on: None) -> None:
    schedule = _schedule(_store(STATES))
    rows = {r["document_id"]: r["activity_quantity"] for r in schedule["rows"]}
    assert rows["A"]["ai_check"] == "agree" and "ai_read" not in rows["A"]
    assert rows["C"]["ai_check"] == "ai_silent" and rows["D"]["ai_check"] == "not_checked"
    assert rows["E"]["ai_check"] == "not_checked"
    assert rows["B"]["ai_check"] == "disagree"
    assert rows["B"]["ai_read"] == {"value": 6939.6, "unit": "therm", "page": 2, "sheet": None, "cell": None}
    values = {v["document_id"]: v for v in schedule["values"]}
    assert values["B"]["ai_check"] == "disagree" and values["B"]["ai_read"]["unit"] == "therm"
    assert values["A"]["ai_check"] == "agree"


def test_schedule_cells_carry_the_state_of_their_value(check_on: None) -> None:
    store = FakeStore()
    store.add_document("A", "CT-S1-FUELQTY", [{**_gas(100), "distance": (12, "mi")}], decision=None)
    for item in store.results["A"][0]["items"]:
        if item["field_name"] == "distance":
            item["ai_check"] = _label("agree")
    (row,) = _schedule(store)["rows"]
    assert row["cells"]["distance"]["ai_check"] == "agree"


def test_with_the_setting_off_the_schedule_is_byte_identical(monkeypatch: pytest.MonkeyPatch) -> None:
    with_states = _store(STATES)
    bare = copy.deepcopy(with_states)
    for results in bare.results.values():
        for item in results[0]["items"]:
            item.pop("ai_check", None)
    monkeypatch.setenv("AI_AGREEMENT_CHECK_ENABLED", "false")
    config.get_settings.cache_clear()
    on_disk = json.dumps(_schedule(with_states), sort_keys=True, default=str)
    assert "ai_check" not in on_disk and "ai_read" not in on_disk
    # (the flag and the alternative are what a re-read's usual AI read writes too: they are not part of this check)
    for results in bare.results.values():
        for item in results[0]["items"]:
            item["validation_flags"] = [f for f in item.get("validation_flags", []) if f != "ai_disagrees"]
            item.pop("ai_alternative", None)
    assert on_disk == json.dumps(_schedule(bare), sort_keys=True, default=str)


# --- the numbers -------------------------------------------------------------------------------------------------------

def _disagree_everywhere(store: FakeStore) -> FakeStore:
    out = copy.deepcopy(store)
    for results in out.results.values():
        for item in results[0]["items"]:
            item["ai_check"] = _label("disagree", kind="value", ai_value=1, ai_unit="MMBtu")
            item["validation_flags"] = [*item.get("validation_flags", []), "ai_disagrees"]
            item["ai_alternative"] = {"value": 1, "unit": "MMBtu", "source_reference": {}}
    return out


def _golden_store(decision: str | None) -> FakeStore:
    store = FakeStore()
    store.add_document("GAS", "CT-S1-FUELQTY", [_gas(5000, "2025-01-01", "2025-01-31")], decision=decision)
    store.add_document("GAS2", "CT-S1-FUELQTY", [_gas(1200, "2025-02-01", "2025-02-28")], decision=decision)
    store.add_document("ELEC", "CT-S2-ELEC", [{"activity_quantity": (400.0, "MWh"), "activity_unit": ("MWh", None),
                                               "energy_type": ("electricity", None),
                                               "facility_name": ("Kansas City Plant", None),
                                               "service_period_start": ("2025-01-01", None),
                                               "service_period_end": ("2025-01-31", None)}], decision=decision)
    return store


@pytest.mark.parametrize("decision", ["accepted", None])
def test_a_check_that_disagrees_on_every_value_moves_no_number(decision: str | None) -> None:
    """Totals, lines, facility roll-ups and quality findings are byte-equal with and without the states and flags."""

    plain = _golden_store(decision)
    flagged = _disagree_everywhere(plain)
    before = _service(plain).recalculate(_engagement(), _own)
    after = _service(flagged).recalculate(_engagement(), _own)
    assert json.dumps(before, sort_keys=True, default=str) == json.dumps(after, sort_keys=True, default=str)
    if decision == "accepted":
        assert before["categories"]["stationary_combustion"] is not None  # real numbers were compared, not nothing


def test_the_tree_counts_of_accepted_values_are_the_same_with_and_without_states(check_on: None) -> None:
    plain = _golden_store("accepted")
    rows_plain = {r["document_id"]: (r["values"], r["accepted"]) for r in _rows(_tree(plain))}
    rows_flagged = {r["document_id"]: (r["values"], r["accepted"]) for r in _rows(_tree(_disagree_everywhere(plain)))}
    assert rows_plain == rows_flagged and rows_plain
