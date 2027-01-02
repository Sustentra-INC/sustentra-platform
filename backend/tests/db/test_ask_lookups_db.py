"""The staging questions of 30 Dec: document quantities per facility, accept states, company statements,
unit conversions. Real lookups, a scripted model."""

# ruff: noqa: F811 - the fixtures come from the other Ask tests
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools
from backend.tests.db.test_ask_sustentra_db import (  # noqa: F401
    ORG_A, FakeModel, FakeStore, ask_it, engagement, fresh_throttle, fact, seeded, store, use, wired)
from backend.tests.db.test_engagements import BASE, _admin, call, pytestmark  # noqa: F401
from backend.tests.db.test_request_replies import client_reply, raise_and_send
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

    model = FakeModel(calls(*lookups), {"answerable": False})
    use(monkeypatch, model)
    ask_it(scenario(wired), "What is 43,067 therms in MMBtu?")
    return model.contents[-1]


DOCS = ("list_documents", {})
TOTALS = ("get_recalculation", {})


def figure(document: str, field: str, site: str, of: str = "", state: str = "counted") -> str:
    return f"doc:{document}|quantity|{field}|{site}|{of}|{state}"


def test_documents_come_with_their_accept_state_and_quantities(wired: FakeStore,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    text = seen(wired, monkeypatch, DOCS)
    # February's bill waits on its fuel type, so the page counts January's alone
    assert '"quantity":20000,"unit":"therm"' in text and '"quantity":23067,"unit":"therm"' in text
    assert '"quantity":43067' not in text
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
    given = figure("TacElecFeb", "activity_quantity", "Tacoma Works", "", "not_counted, not accepted")
    text = seen(wired, monkeypatch, DOCS, ("calculate", {"operation": "convert", "values": given + ";kWh"}))
    assert '"result":10000' in text and "1 value is not accepted yet" in text


def test_a_conversion_of_a_typed_number_or_across_kinds_is_refused(wired: FakeStore,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    text = seen(wired, monkeypatch, ("calculate", {"operation": "convert", "values": "999 therm;MMBtu"}),
                ("calculate", {"operation": "convert", "values": "43067 therm;gallon"}))
    assert "exactly as the question writes them" in text and "without a heating value" in text


def test_sixty_documents_are_listed_by_name_with_none_cut(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    model = FakeModel(calls(DOCS), {"answerable": False})
    use(monkeypatch, model)
    ask_it(engagement(wired, docs=60), "q")
    text = model.contents[-1]
    assert text.count('"file_name":"gas-bill-') == 60 and "not_all_shown" not in text


def said(wired: FakeStore, monkeypatch: pytest.MonkeyPatch, lookups: list[tuple[str, dict[str, str]]], *facts: dict[str, Any],
         question: str = "q", eid: str = "") -> dict[str, Any]:
    use(monkeypatch, FakeModel(calls(*lookups), {"facts": list(facts)}))
    body: dict[str, Any] = ask_it(eid or scenario(wired), question).json()
    return body


KENT = figure("KentElec", "activity_quantity", "Kent Cannery")


def test_each_document_is_told_from_its_own_record(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    body = said(wired, monkeypatch, [DOCS], *(fact(f"doc:{d}") for d in ("KentGas", "TacElec", "TacElecFeb", "Refrig", "Statement")))
    text = body["answer"]
    assert body["status"] == "answered"
    assert "- 20,000 therms of natural gas for “Kent Cannery”, January 2025\n- 23,067 therms of natural gas for “Kent Cannery”, February 2025" in text
    assert "“TacElec.pdf” shows 75.5 MWh of electricity for “Tacoma Works”, January 2025. It is accepted" in text
    assert "“TacElecFeb.pdf” shows 10 MWh of electricity for “Tacoma Works”, February 2025. It is not accepted yet, and it does not count toward the totals." in text
    assert "64.5 lb of R-404A added for “Kent Cannery”, 01/10/25" in text
    assert "It states 1,234.6 t CO2e for Scope 1. Its figures are for comparison only and do not count toward the totals. It is not accepted yet." in text


def test_a_sum_of_two_bills_and_a_conversion_are_told_with_their_parts(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    both = ("calculate", {"operation": "sum", "values": KENT + ";" + figure("TacElec", "activity_quantity", "Tacoma Works")})
    assert "Together: 115.5 MWh. [calc:worked:1]" in said(wired, monkeypatch, [DOCS, both], fact("calc:worked:1"))["answer"]
    typed = ("calculate", {"operation": "convert", "values": "43067 therm;MMBtu"})
    body = said(wired, monkeypatch, [typed], fact("calc:worked:1"), question="What is 43,067 therms in MMBtu?")
    assert body["answer"] == "43,067 therms is 4,306.7 MMBtu. [calc:worked:1]"


# --- an answer names its file; what the documents do not hold is "not found" (invented data) ------------------------

def invented(wired: FakeStore) -> str:
    eid = engagement(wired, docs=0)
    wired.add_document("HM", "CT-S1-FUELQTY", [_gas(742, "2025-03-01", "2025-03-31", plant="Tacoma Works")],
                       engagement_id=eid, org_id=str(ORG_A))
    wired.documents[-1]["file_name"] = "harbor-mill-gas-march.pdf"
    return eid


VALUES = ("get_document_values", {"document_id": "HM"})


def test_an_answer_names_the_file_it_came_from(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    body = said(wired, monkeypatch, [VALUES], fact("doc:HM#p1"), eid=invented(wired))
    assert body["answer"].startswith("“harbor-mill-gas-march.pdf” shows 742 MMBtu of natural gas for “Tacoma Works”, March 2025.")
    assert "[doc:HM#p1]" in body["answer"] and "harbor-mill-gas-march.pdf" in body["citations"][0]["label"]


def test_a_converted_document_figure_is_labelled_as_a_conversion(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    given = figure("HM", "activity_quantity", "Tacoma Works", "natural_gas")
    body = said(wired, monkeypatch, [DOCS, ("calculate", {"operation": "convert", "values": given + ";therm"})], fact("calc:worked:1"), eid=invented(wired))
    assert body["status"] == "answered" and "742 MMBtu is 7,420 therms." in body["answer"], body
    assert body["citations"][0]["label"] == "Conversion: MMBtu to therm"


def test_what_the_documents_do_not_answer_is_plainly_not_found(wired: FakeStore,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    made_up = {"answerable": False}
    use(monkeypatch, FakeModel(calls(DOCS), made_up))
    body = ask_it(invented(wired), "Who replaced the boiler?").json()
    assert body["status"] == "no_data" and body["answer"] == ask.NO_DATA_NOTE and body["citations"] == []


# --- review of 45ec8342: one page's count, a typed quantity keeps its unit, side and basis are not mixed ------------

def test_records_flagged_against_each_other_are_never_added(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=0)
    wired.add_document("OV", "CT-S1-FUELQTY", [_gas(100, "2025-01-01", "2025-01-31"),
                                               _gas(120, "2025-02-01", "2025-02-28"),
                                               _gas(220, "2025-01-01", "2025-02-28")],
                       engagement_id=eid, org_id=str(ORG_A))
    model = FakeModel(calls(("list_documents", {})), {"answerable": False})
    use(monkeypatch, model)
    ask_it(eid, "How much gas?")
    assert '"quantity":440' not in model.contents[-1] and "flagged as a possible duplicate" in model.contents[-1]


@pytest.mark.parametrize(("question", "values", "allowed"), [
    ("What is 43,067 therms in MMBtu?", "43067 therm;MMBtu", True),
    ("What is 43,067 kWh in MMBtu?", "43067 MWh;MMBtu", False),
    ("What is 500 metric tons in kg?", "500 ton;kg", False),
    ("What is 100 ccf in therms?", "100 therm;MMBtu", False),
])
def test_a_typed_quantity_keeps_its_own_unit(wired: FakeStore, monkeypatch: pytest.MonkeyPatch,
                                             question: str, values: str, allowed: bool) -> None:
    calc = ("calculate", {"operation": "convert", "values": values})
    model = FakeModel(calls(calc), {"answerable": False})
    use(monkeypatch, model)
    assert ask_it(engagement(wired, docs=0), question).status_code == 200
    assert ('"result"' in model.contents[-1]) is allowed


GAS_LINE = "s1:stationary:natural-gas:company"
STATES = {  # one bill each, of its own quantity: the state it is put in, and what the calculation makes of it
    "accepted": (101, True), "edited": (102, True), "waiting": (103, False), "rejected": (104, False),
    "withdrawn": (105, False), "copy": (106, False), "held": (107, False), "unfiled": (108, False),
    "twin_a": (109, True), "twin_b": (109, True)}


def standing_world(wired: FakeStore) -> str:
    """A bill in every state a value can be in, each at its own month and fuel so that only the twins look alike."""

    eid = engagement(wired, docs=0)
    for n, (name, (quantity, _)) in enumerate(STATES.items()):
        day = 1 if name.startswith("twin") else n + 2
        bill = _gas(quantity, f"2025-03-{day:02d}", f"2025-03-{day:02d}", plant="Kent Cannery")
        wired.add_document(name, "CT-S1-FUELQTY", [bill], engagement_id=eid, org_id=str(ORG_A),
                           decision=None if name == "waiting" else "rejected" if name == "rejected" else "accepted")
        for review in list(wired.reviews[name]):
            if name == "edited" and review["field_name"] == "activity_quantity":
                review |= {"decision": "edited", "reviewed_value": quantity, "reviewed_unit": "MMBtu"}
            if name == "held" and review["field_name"] == "fuel_type":  # its fuel type is not accepted yet
                wired.reviews[name].remove(review)
    for name, decision in (("withdrawn", {"disposition": "withdrawn"}),
                           ("copy", {"relationships": [{"kind": "duplicate", "otherDocumentId": "accepted"}]})):
        made = call("PUT", f"{BASE}/{eid}/workpaper-items/document/{name}", "a_member", {"payload": {"documentId": name, **decision}})
        assert made.status_code == 200, made.text
    moved = call("POST", f"{BASE}/{eid}/documents/unfiled/placements", "a_member", {"from": GAS_LINE, "to": "supporting:unassigned"})
    assert moved.status_code == 200, moved.text
    return eid


def test_every_lookup_says_what_the_calculation_does_with_a_value(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = standing_world(wired)
    got: dict[str, Any] = {}
    real = dict(ask_tools.TOOLS)

    def kept(name: str) -> Any:
        async def lookup(ctx: Any, db: Any, args: Any, refs: Any) -> dict[str, Any]:
            got["ctx"] = ctx
            out = await real[name](ctx, db, args, refs)
            got.setdefault(name, {})[args.document_id or args.line_key] = out
            return out
        return lookup

    for name in ("list_documents", "get_document_values", "get_line_schedule", "get_recalculation"):
        monkeypatch.setitem(ask_tools.TOOLS, name, kept(name))
    real_records = ask_tools.records

    async def records(ctx: Any) -> Any:
        got["records"] = await real_records(ctx)
        return got["records"]

    monkeypatch.setattr(ask_tools, "records", records)
    looks = [("list_documents", {}), ("get_recalculation", {}), ("get_line_schedule", {"line_key": GAS_LINE})]
    values = [("get_document_values", {"document_id": name}) for name in STATES]
    replies = [calls(*looks), *(calls(*values[at:at + 4]) for at in range(0, len(values), 4))]
    answer = {"facts": [fact("doc:accepted")]}
    use(monkeypatch, FakeModel(*replies, answer, answer, answer))
    assert ask_it(eid, "Which bills count?").status_code == 200

    # what the calculation really added up
    lines = got["ctx"].read["recalculation"]["calculation_lines"]
    counts = {row["document_id"] for ln in lines for row in (ln.get("step1") or {}).get("rows") or []}
    assert counts == {name for name, (_, counted) in STATES.items() if counted}

    listed = {d["ref"].removeprefix("doc:"): d for d in got["list_documents"][""]["documents"]}
    for name, (quantity, _) in STATES.items():
        counted = name in counts
        rows = listed[name].get("quantities") or []
        assert len(rows) == (0 if name == "rejected" else 1), name
        for row in rows:
            assert row["quantity"] == quantity and ("in_totals" not in row) is counted, (name, row)
            assert row["figure"].rsplit("|", 1)[-1].split(", ")[0] == ("counted" if counted else "not_counted"), row
            assert row["accepted"] is (name not in ("waiting", "held")), row
        shown = next(v for v in got["get_document_values"][name]["values"] if "MMBtu" in str(v["unit"]) and v["value"] == quantity)
        assert ("in_totals" not in shown) is counted, (name, shown)
        assert counted or shown["in_totals"].startswith("no: ")
        held = got["records"].documents[f"doc:{name}"]
        assert all((v.counted and not held.aside) is counted for v in held.values), (name, held)
        assert all(v.accepted is (name not in ("waiting", "held")) for v in held.values), (name, held)
    for name in ("twin_a", "twin_b"):  # a possible duplicate nobody has decided is still in the totals, and is flagged
        assert got["records"].documents[f"doc:{name}"].flagged
        assert all(v.get("possible_duplicate_or_overlap") for v in got["get_document_values"][name]["values"])
    on_line = {row["ref"].removeprefix("doc:").split("#")[0]: row for row in got["get_line_schedule"][GAS_LINE]["values"]}
    assert counts <= set(on_line) and {"waiting", "held"} <= set(on_line)
    for name, row in on_line.items():
        assert ("in_totals" not in row) is (name in counts), (name, row)


def test_a_value_not_accepted_is_never_called_counted(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    text = seen(wired, monkeypatch, DOCS, TOTALS, ("get_document_values", {"document_id": "TacElecFeb"}))
    assert "|counted, not accepted" not in text and "|not_counted, not accepted" in text
    assert "no: not accepted yet" in text


def test_our_own_messages_and_uploads_are_never_the_clients(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = scenario(wired)
    wired.documents[0]["uploaded_by_client"] = True
    for ask_id in ("A1", "A2", "A3"):
        raise_and_send(eid, ask_id)
    team = ("INSERT INTO request_replies (org_id, engagement_id, ask_id, author_user_id, author_name, author_kind, body) "
            "SELECT org_id, id, $2, NULL, 'Robin Vale', 'team', 'A reminder.' FROM engagements WHERE id = $1::uuid RETURNING id")
    for ask_id in ("A1", "A2"):  # a reminder of ours with a file, on both
        reply = asyncio.run(_admin(team, eid, ask_id))[0]["id"]
        asyncio.run(_admin("INSERT INTO request_reply_files (org_id, engagement_id, reply_id, position, file_name, content_type, size_bytes, "
                           "sha256, storage_key) SELECT org_id, engagement_id, id, 1, 'form.pdf', 'application/pdf', 10, repeat('a', 64), "
                           "'local-data/uploads/x/y' FROM request_replies WHERE id = $1", reply))
    client_reply(eid, "A2", with_file=True)
    client_reply(eid, "A3", with_file=False)
    got: list[Any] = []
    real = ask_tools.records

    async def records(ctx: Any) -> Any:
        got.append(await real(ctx))
        return got[-1]

    monkeypatch.setattr(ask_tools, "records", records)
    model = FakeModel(calls(("list_requests", {}), ("list_documents", {})), {"facts": [fact("req:A1"), fact("req:A2"), fact("doc:KentGas", "uploaded_by")]})
    use(monkeypatch, model)
    answer = ask_it(eid, "Did the client answer?").json()["answer"]
    assert "There is no reply from the client." in answer.split("[req:A1]")[0]
    assert "The client has replied once, with 1 file." in answer.split("[req:A1]")[1] and "“KentGas.pdf” is marked as uploaded by the client." in answer
    held = got[0]
    assert {ref: (r.replies, r.files) for ref, r in held.requests.items()} == {"req:A1": (0, 0), "req:A2": (1, 1), "req:A3": (1, 0)}
    assert [d.by_client for d in held.documents.values()].count(True) == 1 and held.documents["doc:KentGas"].by_client is True
    shown = model.contents[1].replace("\\", "")
    assert shown.count('"replies_from_the_client":1') == 2 and '"replies_from_the_client":0' in shown and "replyCount" not in shown
    assert shown.count('"uploaded_by_the_client":true') == 1
