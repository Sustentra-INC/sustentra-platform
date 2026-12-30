"""The staging questions of 30 Dec: document quantities per facility, accept states, company statements,
unit conversions. Real lookups, a scripted model."""

# ruff: noqa: F811 - the fixtures come from the other Ask tests
from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import ask_sustentra as ask
from backend.tests.db.test_ask_sustentra_db import (  # noqa: F401
    ORG_A, FakeModel, FakeStore, ask_it, engagement, fresh_throttle, seeded, store, use, wired)
from backend.tests.db.test_engagements import pytestmark  # noqa: F401
from backend.tests.services.test_calculation_lines import _elec, _gas

NONE = {name: "" for name in ask.ToolArgs.model_fields}


def calls(*of: tuple[str, dict[str, str]]) -> dict[str, Any]:
    return {"tool_calls": [{"tool": tool, "arguments": {**NONE, **given}} for tool, given in of]}


def scenario(wired: FakeStore) -> str:
    eid = engagement(wired, docs=0)

    def add(name: str, type_id: str, records: list[dict[str, tuple]], **kwargs: Any) -> None:
        wired.add_document(name, type_id, records, engagement_id=eid, org_id=str(ORG_A), **kwargs)
        wired.documents[-1]["file_name"] = f"{name}.pdf"

    def therm(quantity: float, start: str, end: str, plant: str) -> dict[str, tuple]:
        return {**_gas(quantity, start, end, plant=plant), "activity_quantity": (quantity, "therm"),
                "activity_unit": ("therm", None)}

    add("KentGas", "CT-S1-FUELQTY", [therm(20000, "2025-01-01", "2025-01-31", "Kent Cannery"),
                                     therm(23067, "2025-02-01", "2025-02-28", "Kent Cannery")])
    add("TacGas", "CT-S1-FUELQTY", [therm(376.45074111638286, "2025-01-01", "2025-01-31", "Tacoma Works")])
    add("KentElec", "CT-S2-ELEC", [_elec(40, "Kent Cannery")])
    add("TacElec", "CT-S2-ELEC", [_elec(75.5, "Tacoma Works")])
    add("TacElecFeb", "CT-S2-ELEC", [_elec(10, "Tacoma Works", "2025-02-01", "2025-02-28")], decision=None)
    add("Refrig", "CT-S1-REFRSVC", [
        {"refrigerant_type": (kind, None), "refrigerant_added": (lb, "lb"), "service_date": (day, None),
         "facility_name": ("Kent Cannery", None)}
        for kind, lb, day in [("R-404A", 64.5, "2025-01-10"), ("R-410A", 6.5, "2025-01-11"),
                              ("R-410A", 22, "2025-02-11"), ("R-410A", 4, "2025-03-11")]])
    add("Statement", "CT-GHG-WORKBOOK", [{"scope1_total": (1234.6, "tCO2e")}], decision=None)
    return eid


def seen(wired: FakeStore, monkeypatch: pytest.MonkeyPatch, *lookups: tuple[str, dict[str, str]]) -> str:
    """What the model is shown after these lookups."""

    model = FakeModel(calls(*lookups), {"answerable": False, "answer": "The data does not answer that."})
    use(monkeypatch, model)
    ask_it(scenario(wired), "What is 43,067 therms in MMBtu?")
    return model.contents[-1]


def answered(wired: FakeStore, monkeypatch: pytest.MonkeyPatch, lookups: list[tuple[str, dict[str, str]]],
             answer: str, question: str = "q") -> str:
    reply = {"answer": answer}
    use(monkeypatch, FakeModel(calls(*lookups), reply, reply, reply))
    return str(ask_it(scenario(wired), question).json()["status"])


DOCS = ("list_documents", {})
TOTALS = ("get_recalculation", {})


def figure(document: str, field: str, site: str, of: str = "", state: str = "counted") -> str:
    return f"doc:{document}|quantity|{field}|{site}|{of}|{state}"


def test_documents_come_with_their_accept_state_and_quantities(wired: FakeStore,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    text = seen(wired, monkeypatch, DOCS)
    assert '"quantity":43067,"unit":"therm"' in text and '"site":"Kent Cannery"' in text
    assert '"quantity":32.5,"unit":"lb"' in text and '"review":"not accepted"' in text
    assert '"quantity":376.45,' in text and "376.45074" not in text
    assert "not_all_shown" not in text


def test_no_lookup_shows_a_number_the_screens_would_round(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    text = seen(wired, monkeypatch, TOTALS, ("get_document_values", {"document_id": "TacGas"}))
    assert "376.45074" not in text and "376.45" in text


def test_the_totals_carry_what_the_company_states_and_it_can_be_compared(wired: FakeStore,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    compare = ("calculate", {"operation": "difference", "values":
                             figure("Statement", "scope1_total", "", "", "summary, not accepted")
                             + ";calc:scope1_total|recalculated"})
    text = seen(wired, monkeypatch, TOTALS, compare)
    assert '"company_documents_state"' in text and '"result":983' in text and "not accepted yet" in text


def test_a_quantity_from_the_question_or_a_lookup_converts_and_no_other(wired: FakeStore,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    def convert(values: str) -> tuple[str, dict[str, str]]:
        return "calculate", {"operation": "convert", "values": values}

    text = seen(wired, monkeypatch, DOCS, convert("43067 therm;MMBtu"),
                convert(figure("TacElec", "activity_quantity", "Tacoma Works") + ";kWh"))
    assert '"result":4306.7,"unit":"MMBtu"' in text and '"result":75500,"unit":"kWh"' in text


def test_converting_a_value_not_accepted_says_so(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    given = figure("TacElecFeb", "activity_quantity", "Tacoma Works", "", "counted, not accepted")
    text = seen(wired, monkeypatch, DOCS, ("calculate", {"operation": "convert", "values": given + ";kWh"}))
    assert '"result":10000' in text and "1 value is not accepted yet" in text


def test_a_conversion_of_a_typed_number_or_across_kinds_is_refused(wired: FakeStore,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    text = seen(wired, monkeypatch, ("calculate", {"operation": "convert", "values": "999 therm;MMBtu"}),
                ("calculate", {"operation": "convert", "values": "43067 therm;gallon"}))
    assert "a quantity and unit from the question" in text and "without a heating value" in text


def test_sixty_documents_are_listed_by_name_with_none_cut(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    model = FakeModel(calls(DOCS), {"answerable": False, "answer": "The data does not answer that."})
    use(monkeypatch, model)
    ask_it(engagement(wired, docs=60), "q")
    text = model.contents[-1]
    assert text.count('"file_name":"gas-bill-') == 60 and "not_all_shown" not in text


KENT = figure("KentElec", "activity_quantity", "Kent Cannery")
RIGHT = [
    ([DOCS], "Kent Cannery used 43,067 therms of natural gas [doc:KentGas]."),
    ([DOCS], "By accepted bills Tacoma Works used 75.5 MWh of electricity [doc:TacElec] and Kent Cannery 40 MWh "
             "[doc:KentElec]."),
    ([DOCS], "These are not accepted: TacElecFeb.pdf [doc:TacElecFeb] and Statement.pdf [doc:Statement]."),
    ([DOCS], "Refrigerant added: R-404A 64.5 lb and R-410A 32.5 lb [doc:Refrig]."),
    ([DOCS, ("calculate", {"operation": "sum", "values": KENT + ";" + figure("TacElec", "activity_quantity",
                                                                          "Tacoma Works")})],
     "Accepted electricity bills add to 115.5 MWh [calc:worked:1]."),
    ([TOTALS], "The statement states Scope 1 of 1,234.6 t CO2e, not accepted yet [doc:Statement]."),
]
WRONG = [
    ([DOCS], "Tacoma Works used 43,067 therms of natural gas [doc:KentGas]."),
    ([DOCS], "Kent Cannery used 376.45 therms of natural gas [doc:TacGas]."),
    ([DOCS], "Kent Cannery used 75.5 MWh of electricity [doc:TacElec]."),
    ([DOCS], "R-404A 32.5 lb was added [doc:Refrig]."),
    ([TOTALS], "The statement states Scope 1 of 252 t CO2e [doc:Statement]."),
]


@pytest.mark.parametrize(("lookups", "answer"), RIGHT)
def test_the_right_answer_goes_out(wired: FakeStore, monkeypatch: pytest.MonkeyPatch,
                                   lookups: list[tuple[str, dict[str, str]]], answer: str) -> None:
    assert answered(wired, monkeypatch, lookups, answer) == "answered"


@pytest.mark.parametrize(("lookups", "answer"), WRONG)
def test_the_wrong_answer_does_not(wired: FakeStore, monkeypatch: pytest.MonkeyPatch,
                                   lookups: list[tuple[str, dict[str, str]]], answer: str) -> None:
    assert answered(wired, monkeypatch, lookups, answer) == "unverified"


def test_a_conversion_of_the_questions_own_quantity_goes_out(wired: FakeStore,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    lookups = [("calculate", {"operation": "convert", "values": "43067 therm;MMBtu"})]
    assert answered(wired, monkeypatch, lookups, "43,067 therms is 4,306.7 MMBtu [calc:worked:1].",
                    "What is 43,067 therms in MMBtu?") == "answered"
