# ruff: noqa: F811
"""A facility, address, account or meter line the reviewer deletes from the record places the bill no longer once
accepted: it is placed by what remains, by the reviewer's own choice, or by nothing, with the question asked. Real app,
Postgres and RLS; fictional data only."""

from __future__ import annotations

import copy
from itertools import combinations
from typing import Any

import pytest

from backend.tests.added_values_support import item
from backend.tests.db.test_document_record_db import record_of, put, seeded, store, url  # noqa: F401
from backend.tests.db.test_engagements import BASE, call, pytestmark  # noqa: F401
from backend.tests.db.test_record_reference_facility_db import (
    FACILITIES as OTHERS, NAME, accept, add_line, bill, calculated, read_again,
)
from backend.tests.db import test_record_reference_facility_db as shared

TOLEDO_ADDRESS = "12 Ferry St, Toledo, OH 43605"
SIGNALS = {"facility_name": "Toledo Plant", "service_address": TOLEDO_ADDRESS, "account_number": "AC-99120",
           "meter_number": "MT-44871"}
FACILITIES = [OTHERS[0], {**OTHERS[1], "accountNumbers": ["AC-99120"], "meterNumbers": ["MT-44871"]}]
EVERY_SET = [c for n in (1, 2, 3, 4) for c in combinations(SIGNALS, n)]


@pytest.fixture(autouse=True)
def facilities(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shared, "FACILITIES", FACILITIES)


def read(**signals: str) -> list[dict[str, Any]]:
    kept = [one for one in bill() if one["field_name"] not in SIGNALS]
    return kept + [item(name, value, None) for name, value in signals.items()]


def two_months(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The bill twice, April and May: two records of one document, one Accept for its total."""

    out = []
    for index, month in ((1, "04"), (2, "05")):
        for one in items:
            name = one["field_name"]
            value = f"2025-{month}-01" if name == "service_period_start" else \
                f"2025-{month}-28" if name == "service_period_end" else one["normalized_value"]
            out.append(item(name, value, one["unit"], record_index=index))
    return out


def delete(engagement_id: str, *names: str) -> None:
    record = record_of(engagement_id)["record"]
    gone = {f"ref-{name}" for name in names}
    assert gone <= {p["id"] for p in record["reference"]}
    record["reference"] = [p for p in record["reference"] if p["id"] not in gone]
    assert put(engagement_id, record).status_code == 200


def undo(engagement_id: str) -> None:
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200


@pytest.mark.parametrize("total", [False, True], ids=["one-record", "total"])
@pytest.mark.parametrize("gone", EVERY_SET, ids="+".join)
def test_deleted_lines_place_no_longer_and_the_rest_still_do(store: Any, gone: tuple[str, ...], total: bool) -> None:
    items = two_months(read(**SIGNALS)) if total else read(**SIGNALS)
    engagement_id = shared.set_up(store, items)
    accept(engagement_id)
    untouched = calculated(store, engagement_id)[0]
    assert untouched > 0

    delete(engagement_id, *gone)
    accept(engagement_id)
    value, asked = calculated(store, engagement_id)
    if len(gone) < len(SIGNALS):  # another line still names the same facility
        assert value == pytest.approx(untouched) and asked == []
        return
    assert value == 0 and len(asked) == 1 and "Unnamed facility" in asked[0]
    assert calculated(store, engagement_id, chosen="F-T")[0] == pytest.approx(untouched)
    read_again(store, copy.deepcopy(items))
    assert calculated(store, engagement_id)[0] == 0  # the same read brings nothing back

    undo(engagement_id)
    accept(engagement_id)
    assert calculated(store, engagement_id)[0] == 0


@pytest.mark.parametrize("total", [False, True], ids=["one-record", "total"])
@pytest.mark.parametrize("name", SIGNALS)
def test_the_only_line_deleted_places_nothing(store: Any, name: str, total: bool) -> None:
    items = read(**{name: SIGNALS[name]})
    engagement_id = shared.set_up(store, two_months(items) if total else items)
    accept(engagement_id)
    assert calculated(store, engagement_id)[0] > 0
    delete(engagement_id, name)
    accept(engagement_id)
    value, asked = calculated(store, engagement_id)
    assert value == 0 and len(asked) == 1
    assert "Toledo" not in asked[0]


@pytest.mark.parametrize("total", [False, True], ids=["one-record", "total"])
def test_the_bill_moves_to_the_facility_its_remaining_line_names(store: Any, total: bool) -> None:
    items = read(facility_name="Toledo Plant", meter_number="BL-730266")  # the meter is Missoula's
    engagement_id = shared.set_up(store, two_months(items) if total else items)
    accept(engagement_id)
    at_toledo = calculated(store, engagement_id)[0]
    delete(engagement_id, "facility_name")
    accept(engagement_id)
    value, asked = calculated(store, engagement_id)
    assert asked == [] and 0 < value != pytest.approx(at_toledo)
    assert value == pytest.approx(calculated(store, engagement_id, chosen="F-M")[0])

    undo(engagement_id)
    add_line(engagement_id, "Toledo Plant", label=NAME)  # typed back: it names Toledo again
    accept(engagement_id)
    assert calculated(store, engagement_id)[0] == pytest.approx(at_toledo)
