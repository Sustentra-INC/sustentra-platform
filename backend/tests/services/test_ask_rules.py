"""The rules that compare what a statement says of its records with the records' own fields, on made-up records."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from backend.app.services import ask_check, ask_claims, ask_rules, ask_sustentra as ask
from backend.app.services.ask_records import Asked, DocState, Gap, Listed, Records, Value, members, months_between
from backend.app.services.ask_sustentra import Evidence, Ref, ToolCall
from backend.tests.services.ask_support import Script, draft, go, reader, says, step

GAS = frozenset({("category", "stationary"), ("fuel", "natural gas"), ("scope", "1")})
POWER = frozenset({("category", "electricity"), ("scope", "2")})
ALDER, BIRCH = "Alder Court", "Birch Mill"


def bill(name: str, amount: int, start: str, end: str, site: str, tags: Any = GAS, *, ok: bool = True, days: int = 30, unit: str = "therms") -> DocState:
    value = Value(Decimal(amount), unit, ok, ok, months_between(start, end), site, "", days)
    return DocState(name, (value,), (ok,), tags=tags, sites=frozenset({site}), by_client=False)


DOCS = {
    "doc:a1": bill("alder-gas-jan.pdf", 900, "2025-01", "2025-01", ALDER), "doc:a2": bill("alder-gas-feb.pdf", 700, "2025-02", "2025-02", ALDER),
    "doc:a3": bill("alder-gas-mar.pdf", 400, "2025-03", "2025-03", ALDER, ok=False),
    "doc:b1": bill("birch-gas-q2.pdf", 1500, "2025-04", "2025-05", BIRCH, days=61),
    "doc:a4": bill("alder-power-jan.pdf", 51, "2025-01", "2025-01", ALDER, POWER, unit="MWh"),
    "doc:b2": bill("birch-power-jan.pdf", 62, "2025-01", "2025-01", BIRCH, POWER, unit="MWh"),
    "doc:s": DocState("statement.xlsx", (Value(Decimal(820), "t CO2e", True, False, covers="scope1"),), (True,), sites=frozenset())}
RECORDS = Records(
    documents=DOCS,
    requests={"req:1": Asked(1, frozenset({"awaiting_client"}), "Lease papers", "Please explain the 5,000 t CO2e in note 4."),
              "req:2": Asked(None, frozenset({"draft"}), "Fleet cards", "Please send the fuel cards.")},
    exclusions={"meth:x": ("accepted", "The Reno depot is left out: it was leased to a tenant.")},
    gaps=(Gap("calc:check:g", ALDER, GAS, months_between("2025-04", "2025-12")), Gap("calc:check:h", BIRCH, GAS, months_between("2025-06", "2025-12"))),
    sites=(ALDER, BIRCH), months=months_between("2025-01", "2025-12"), about={"client": "Marsh Foods", "client contacts": ["Ines Duarte"]})
ROWS: dict[str, list[dict[str, Any]]] = {
    "calc:check:g": [{"ref": "calc:check:g", "facility": ALDER, "message": "Natural gas has no document for some months."}],
    "calc:check:h": [{"ref": "calc:check:h", "facility": BIRCH, "message": "Natural gas has no document for some months."}],
    "calc:scope1": [{"ref": "calc:scope1", "total_co2e_t": 640, "inputs_incomplete": True}],
    "line:s1:stationary:natural-gas:company": [{"ref": "line:s1:stationary:natural-gas:company", "total_co2e_t": 610}],
    "line:s1:stationary:diesel:company": [{"ref": "line:s1:stationary:diesel:company", "total_co2e_t": 30}],
    "eng:setup": [{"ref": "eng:setup", "assurance": {"assuranceLevel": "Limited", "boundaryApproach": "not set"}}]}
GASES, POWERS = ("doc:a1", "doc:a2", "doc:a3", "doc:b1"), ("doc:a4", "doc:b2")
LISTS = {
    "calc:list:all": Listed("documents", 7, 7, tuple(DOCS)), "calc:list:gas": Listed("documents", 4, 4, GASES, {"fuel": "natural gas"}),
    "calc:list:not": Listed("documents", 1, 7, ("doc:a3",), {"status": "not_accepted"}),
    "calc:list:alder": Listed("documents", 3, 3, GASES[:3], {"fuel": "natural gas", "facility": ALDER}),
    "calc:list:power-not": Listed("documents", 0, 2, (), {"status": "not_accepted", "fuel": "electricity"}),
    "calc:list:gaps": Listed("missing_months", 16, 16, ("calc:check:g", "calc:check:h")),
    "calc:list:sites": Listed("facilities", 2, 2, ("eng:setup",)), "calc:list:requests": Listed("requests", 2, 2, ("req:1", "req:2"))}
SOURCES = ask_check.Sources(RECORDS, ask_claims.facts_of(list(ROWS.values())), ROWS, LISTS)
LINE_GAS, LINE_DIESEL = "line:s1:stationary:natural-gas:company", "line:s1:stationary:diesel:company"


def rules(text: str, *refs: str, question: str = "") -> list[str]:
    return [p.rule for p in ask_rules.check(text, list(refs), SOURCES, question=question)[0]]


@pytest.mark.parametrize(("text", "refs"), [
    # which is larger
    ("Alder Court used more gas in January than in February.", ["doc:a1", "doc:a2"]),
    ("Birch Mill's January electricity was above Alder Court's.", ["doc:a4", "doc:b2"]),
    ("Gas use fell from 900 therms in January to 700 therms in February.", ["doc:a1", "doc:a2"]),
    ("The company's 820 t CO2e is higher than the recalculated 640 t CO2e for Scope 1.", ["doc:s", "calc:scope1"]),
    ("January was not lower than February.", ["doc:a1", "doc:a2"]),
    ("January is the highest month, with 900 therms.", ["calc:list:alder", "doc:a1"]),
    # months
    ("Alder Court has no natural gas bill from April to December.", ["calc:check:g"]),
    ("Alder Court has gas bills for January, February and March only.", ["calc:check:g", "calc:list:alder"]),
    ("Nine months are missing for natural gas at Alder Court.", ["calc:check:g"]),
    ("There are three natural gas bills for Alder Court, and no bill for April or May.", ["calc:list:alder", "calc:check:g"]),
    # a long bill
    ("birch-gas-q2.pdf covers April and May together: 1,500 therms.", ["doc:b1"]),
    # people
    ("The records do not name the person who accepted it.", ["doc:a1"]),
    ("Ines Duarte is the client contact.", ["eng:setup"]),
    # causes
    ("The Reno depot is left out because it was leased to a tenant.", ["meth:x"]),
    ("It is not in the totals because it is not accepted yet.", ["doc:a3"]),
    # finished
    ("Scope 1 is not final.", ["calc:scope1"]),
    # states
    ("alder-gas-jan.pdf is accepted and alder-gas-mar.pdf is waiting for review.", ["doc:a1", "doc:a3"]),
    ("None of the documents is marked as uploaded by the client.", ["calc:list:all"]),
    ("The Lease papers request was sent and has no reply yet.", ["req:1"]),
    # counts and figures
    ("There are four natural gas bills.", ["calc:list:gas"]),
    ("Three of the four natural gas bills are accepted.", ["calc:list:gas"]),
    ("Both facilities have at least one natural gas bill.", ["calc:list:sites"]),
    ("All two facilities have natural gas bills.", ["calc:list:sites"]),
    ("Natural gas gives 610 t CO2e of Scope 1.", [LINE_GAS]),
    ("Natural gas is the largest part of Scope 1.", [LINE_GAS]),
    ("The Lease papers request asks about the 5,000 t CO2e in note 4.", ["req:1"]),
    ("The engagement is set to limited assurance.", ["eng:setup"]),
])
def test_what_the_fields_show_passes(text: str, refs: list[str]) -> None:
    assert rules(text, *refs) == []


@pytest.mark.parametrize(("text", "refs", "rule"), [
    ("Alder Court used less gas in January than in February.", ["doc:a1", "doc:a2"], "order_differs"),
    ("Alder Court's January electricity exceeds Birch Mill's.", ["doc:a4", "doc:b2"], "order_differs"),
    ("Gas use rose from January to February at Alder Court.", ["doc:a1", "doc:a2"], "order_differs"),
    ("Gas use was the same in January and February.", ["doc:a1", "doc:a2"], "order_differs"),
    ("The company's figure is below the recalculated one.", ["doc:s", "calc:scope1"], "order_differs"),
    ("Scope 1 doubled.", ["calc:scope1"], "order_differs"),
    ("February is the highest month, with 700 therms.", ["calc:list:alder", "doc:a2"], "order_differs"),
    ("Diesel is the largest part of Scope 1.", [LINE_DIESEL], "order_differs"),
    ("No months are missing for natural gas at Alder Court.", ["calc:check:g"], "months_differ"),
    ("Alder Court has a gas bill for every month.", ["calc:list:alder"], "months_differ"),
    ("Only April is missing for natural gas at Alder Court.", ["calc:check:g"], "months_differ"),
    ("There are no gaps.", ["calc:list:gaps"], "months_differ"),
    ("Two months are missing.", ["calc:list:gaps"], "count_not_in_source"),
    ("One month is missing for natural gas at Alder Court.", ["calc:check:g"], "count_not_in_source"),
    ("Birch Mill used 1,500 therms in April.", ["doc:b1"], "long_bill"),
    ("Birch Mill used 1,500 therms a month.", ["doc:b1"], "long_bill"),
    ("Ines Duarte accepted alder-gas-jan.pdf.", ["doc:a1", "eng:setup"], "act_not_in_source"),
    ("alder-gas-jan.pdf has been verified.", ["doc:a1"], "act_not_in_source"),
    ("The Reno depot is left out because it is too small to matter.", ["meth:x"], "cause_not_in_source"),
    ("The two differ because of an older emission factor.", ["doc:s", "calc:scope1"], "cause_not_in_source"),
    ("Scope 1 is final at 640 t CO2e.", ["calc:scope1"], "not_finished"),
    ("Nothing is outstanding.", ["calc:scope1"], "not_finished"),
    ("alder-gas-mar.pdf is accepted.", ["calc:list:gas"], "state_differs"),
    ("alder-gas-mar.pdf was accepted only after the others.", ["doc:a3"], "state_differs"),
    ("The Fleet cards request was sent before the holidays.", ["calc:list:requests"], "state_differs"),
    ("Alder Court's March gas bill is accepted.", ["calc:list:alder"], "state_differs"),
    ("There are three natural gas bills.", ["calc:list:gas"], "count_not_in_source"),
    ("One natural gas bill is on file.", ["calc:list:gas"], "count_not_in_source"),
    ("Alder Court is the only facility.", ["calc:list:sites"], "amount_not_listed"),
    ("There is one facility.", ["calc:list:sites"], "count_not_in_source"),
    ("Every facility has electricity and diesel bills.", ["calc:list:sites"], "amount_not_listed"),
    ("No documents are waiting for review.", ["calc:list:not"], "state_differs"),
    ("Scope 1 is 5,000 t CO2e.", ["req:1"], "not_of_that_scope"),
    ("The total is 5,000 t CO2e.", ["req:1", "calc:scope1"], "not_of_that_scope"),
    ("Scope 1 is 610 t CO2e.", [LINE_GAS], "not_of_that_scope"),
    ("The engagement is set to reasonable assurance.", ["eng:setup"], "setup_differs"),
    ("I have sent the request to the client.", ["req:1"], "not_sent"),
    ("The draft has been emailed to the client.", ["doc:a1"], "not_sent"),
])
def test_what_the_fields_contradict_is_refused(text: str, refs: list[str], rule: str) -> None:
    assert rule in rules(text, *refs)


def test_a_count_from_a_narrowed_list_is_not_the_whole_engagements() -> None:
    LISTS["calc:list:gas-not"] = Listed("documents", 1, 4, ("doc:a3",), {"status": "not_accepted", "fuel": "natural gas"})
    try:
        assert "amount_not_listed" in rules("Only one document is not accepted.", "calc:list:gas-not", question="What is waiting?")
        assert rules("Only one document is not accepted.", "calc:list:gas-not", question="Which gas bills are waiting?") == []
    finally:
        del LISTS["calc:list:gas-not"]


@pytest.mark.parametrize(("body", "rule"), [
    ("Please send the January 2025 natural gas bill for Alder Court.", "bill_is_here"),
    ("Please send the May 2025 natural gas bill for Quarry Bank.", "not_a_facility"),
    ("Please send the March 2022 natural gas bill for Alder Court.", "outside_the_period"),
    ("Please send your 2023 natural gas bills.", "outside_the_period"),
    ("Please tell us why alder-gas-jan.pdf was rejected.", "state_differs"),
])
def test_a_draft_may_not_ask_for_this(body: str, rule: str) -> None:
    assert rule in [p.rule for p in ask_rules.check(body, [], SOURCES, drafted=True)[0]]


@pytest.mark.parametrize("body", [
    "Gas bill for June. Please send the June 2025 natural gas bill for Alder Court.", "Please send the natural gas bills for April to December 2025 for Alder Court.",
    "Please send a clearer copy of the January 2025 natural gas bill for Alder Court (alder-gas-jan.pdf).",
    "Please confirm the meter reading at Birch Mill for January 2025.", "Please explain the February 2025 bill. Thank you, Ines Duarte."])
def test_a_draft_may_ask_for_this(body: str) -> None:
    assert ask_rules.check(body, [], SOURCES, drafted=True)[0] == []


# --- a long list, and what the second reading gets ---------------------------------------------------------------------

MANY = {f"doc:m{n}": bill(f"meter-{n:02d}.pdf", 100 + n, "2025-01", "2025-01", ALDER, ok=False) for n in range(1, 33)}


async def many() -> Records:
    return Records(documents=MANY, sites=(ALDER,), months=months_between("2025-01", "2025-12"))


async def look_many(call: ToolCall, evidence: Evidence) -> str:
    evidence.lists["calc:list:1"] = Listed("documents", 32, 32, tuple(MANY), {"status": "not_accepted"})
    evidence.rows["calc:list:1"] = [{"count": 32, "out_of": 32}]
    for ref, doc in MANY.items():
        evidence.add_ref(Ref(ref, "document", doc.name))
    evidence.add_ref(Ref("calc:list:1", "line", "Supporting documents"))
    return "{}"


LOOK = step(tool_calls=[{"tool": "list_records", "arguments": {"query": "documents"}}])
ITEMS = [says(f"- {doc.name}", ref) for ref, doc in MANY.items()]


def test_a_list_too_long_to_write_out_leaves_its_count_and_never_a_part_of_it() -> None:
    seen: list[dict[str, Any]] = []
    for items in (ITEMS, ITEMS[:19]):  # past the limit of statements; or cut short by the model itself
        out = go(Script(LOOK, step(statements=[says("32 documents are not accepted yet:", "calc:list:1"), *items])), look=look_many,
                 held=many, question="Which documents are waiting?", judge=reader(seen=seen))
        assert out.status == "answered" and out.answer == "32 documents are not accepted yet. [calc:list:1]"
    for heading in ("These documents are waiting:", "Here are the 32 documents that are not accepted:"):
        out = go(Script(LOOK, step(statements=[says(heading, "calc:list:1"), *ITEMS[:19]])), look=look_many, held=many)
        assert out.status == "unverified"
    listed = seen[0]["records"]["calc:list:1"]["engagement_holds"]
    assert listed["count"] == 32 and len(listed["members"]) == 32 and listed["narrowed_to"] == {"status": "not_accepted"}
    assert listed["members"][0] == ["meter-01.pdf", "not accepted", "2025-01", ALDER]


def test_the_second_reading_gets_what_each_member_of_a_list_is() -> None:
    assert members(RECORDS, LISTS["calc:list:sites"]) == [ALDER, BIRCH]
    assert members(RECORDS, LISTS["calc:list:gaps"])[1]["missing_months"][0] == "2025-06"
    assert members(RECORDS, LISTS["calc:list:requests"])[1] == ["Fleet cards", "draft", "0 replies from the client"]


def test_what_is_unclear_does_not_follow_in_both_second_readings() -> None:
    assert "unclear" in ask.JUDGE_PROMPT and "unclear" in ask.GENERAL_JUDGE_PROMPT


def test_a_draft_for_a_bill_that_is_here_is_dropped_and_the_answer_stays() -> None:
    async def held() -> Records:
        return RECORDS
    asked = draft(title="Gas bill", body="Please send the January 2025 natural gas bill for Alder Court.")
    out = go(Script(LOOK, step(statements=[says("32 documents are not accepted yet.", "calc:list:1")], draft_request=[asked])), look=look_many, held=held)
    assert out.status == "answered" and out.draft_request is None
