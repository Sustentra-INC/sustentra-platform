"""Ask Sustentra: whose figure, whose reply, which months and which date. Each rule has a true form that goes on to the
second reading and false twins that do not, and the second reading gets what it needs to tell. No database and no AI
call; every name and figure is made up."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest

from backend.app.services import ask_claims, ask_facts, ask_general, ask_tools
from backend.app.services import ask_sustentra as ask
from backend.app.services.ask_sustentra import MARKER, Claim, Evidence, Figure, ToolArgs
from backend.tests.services.ask_stated import stated
from backend.tests.services.test_ask_sustentra import Script, go, step
from backend.tests.services.test_ask_worked_out import DOCS, ELY, FACTS, GAS, KENT, NAMES, POWER, RECORDS, SUM, TAC, bill, site, worked

LARCH = "meth:out"
WORLD = replace(
    RECORDS, names=None,
    documents={**DOCS, "doc:k1": replace(DOCS["doc:k1"], by_client=True), "doc:k2": replace(DOCS["doc:k2"], by_client=False)},
    requests={**RECORDS.requests, "req:3": (3, frozenset({"requested", "awaiting_client"}), "Meter photos"),
              "req:4": (4, frozenset({"not_yet_sent", "draft"}), "Boiler list")},
    asked={"req:1": (0, 0, "The gas bill covering March 2025."), "req:2": (1, 1, "The power bill for February 2025."),
           "req:3": (2, 0, "Photos of the meters for January and April 2025."), "req:4": (0, 0, "")},
    dates={"req:1": {"raised": "2025-05-02", "sent": "2025-05-06"},
           "req:2": {"sent": "2025-05-06", "the client's last reply": "2025-05-20", "resolved": "2025-06-03"},
           "doc:k1": {"received": "2025-05-09"}})


def reading(answer: str, *facts: dict[str, Any], records: ask_facts.Records = WORLD,
            held: list[ask_claims.Fact] | None = None) -> tuple[list[str], str]:
    """The rules the answer breaks, and the records the second reading would get."""

    got = ask_facts.Reading()
    broken = ask_facts.problems([answer], [Claim.model_validate(f) for f in facts], records, FACTS if held is None else held, MARKER,
                                reading=got)
    return [p.rule for p in broken], json.dumps([r for _, r, _ in got.sentences], ensure_ascii=False)


def one(words: str, ref: str, state: str = "", value: str = "", unit: str = "", kind: str = "state", **more: str) -> tuple[str, dict[str, Any]]:
    return f"{words} [{ref}].", stated(words, (ref, value, unit) if value else (ref,), kind=kind, **({"state": state} if state else {}), **more)


# --- what came from the client -------------------------------------------------------------------------------

@pytest.mark.parametrize(("true", "twins"), [
    (("The client has replied to ASK-2", "req:2", "replied"), [("The client has replied to ASK-1", "req:1", "replied")]),
    (("The client has not replied to ASK-1", "req:1", "requested"),
     [("The client has not replied to ASK-3", "req:3", "requested"), ("The client has not replied to ASK-4", "req:4", "open")]),
    (("ASK-1 is waiting on the client, with no reply", "req:1", "requested"),
     [("ASK-3 is waiting on the client, with no reply", "req:3", "requested"), ("ASK-4 is open, with no reply yet", "req:4", "open"),
      ("ASK-2 is resolved without a reply", "req:2", "resolved")]),
    (("The client replied to ASK-2 with the bill attached", "req:2", "replied"),
     [("The client replied to ASK-3 with the photos attached", "req:3", "replied"), ("ASK-3 has files from the client", "req:3", "requested")]),
    (("The client sent k-gas-1.pdf", "doc:k1", "received"),
     [("The client sent k-gas-2.pdf", "doc:k2", "received"), ("The client sent k-gas-3.pdf", "doc:k3", "received")]),
])
def test_only_what_the_client_wrote_or_sent_is_the_clients(true: tuple[str, str, str], twins: list[tuple[str, str, str]]) -> None:
    answer, fact = one(*true)
    broken, seen = reading(answer, fact)
    assert broken == []
    assert "replies from the client" in seen and "files from the client" in seen or '"uploaded by": "the client"' in seen
    for twin in twins:
        answer, fact = one(*twin)
        assert reading(answer, fact)[0], twin


# --- a date is of what it happened to ------------------------------------------------------------------------

@pytest.mark.parametrize(("true", "twins"), [
    (("ASK-1 was sent in May 2025", "req:1", "sent"), [("ASK-1 was sent in March 2025", "req:1", "sent"), ("ASK-3 was sent in April 2025", "req:3", "sent")]),
    (("The client replied to ASK-2 on 05/20/25", "req:2", "replied"),
     [("The client replied to ASK-2 in February 2025", "req:2", "replied"), ("The client replied to ASK-2 on 05/21/25", "req:2", "replied")]),
    (("ASK-3 asks for meter photos for January and April 2025", "req:3", "requested"), [("ASK-3 was raised in January 2025", "req:3", "requested")]),
    (("Larch Yard is left out because it closed in October 2024", LARCH, "not_counted"),
     [("Larch Yard was left out in October 2024", LARCH, "not_counted"), ("Larch Yard is left out until October 2024", LARCH, "not_counted"),
      ("Larch Yard is left out because it closed after the reporting period, in October 2024", LARCH, "not_counted")]),
    (("k-gas-1.pdf was received on 05/09/25", "doc:k1", "received"), [("k-gas-1.pdf was received in January 2025", "doc:k1", "received")]),
    (("The client sent k-gas-1.pdf in May 2025", "doc:k1", "received"), [("The client sent k-gas-1.pdf in January 2025", "doc:k1", "received")]),
])
def test_a_date_in_a_records_own_text_is_not_when_something_happened(true: tuple[str, str, str], twins: list[tuple[str, str, str]]) -> None:
    answer, fact = one(*true)
    broken, seen = reading(answer, fact)
    assert broken == [] and "dates of what happened to it" in seen
    for twin in twins:
        answer, fact = one(*twin)
        assert reading(answer, fact)[0], twin


def test_the_reporting_period_is_the_whole_of_it() -> None:
    assert reading(*one("The reporting period runs from 01/01/25 to 04/30/25", "eng:setup", kind="figure"))[0] == []
    assert reading(*one("The reporting period is January to April 2025 at three facilities", "eng:setup", kind="figure"))[0] == []
    for wrong in ("The reporting period runs from 01/01/25 to 04/29/25", "The reporting period is January to March 2025",
                  "The reporting period is January to April 2025 at two facilities"):
        assert reading(*one(wrong, "eng:setup", kind="figure"))[0], wrong


# --- a count of some is not a count of all --------------------------------------------------------------------

def test_requests_waiting_on_the_client_are_not_all_that_are_open() -> None:
    def said(words: str, ref: str, records: ask_facts.Records = WORLD) -> list[str]:
        held = [*ask_claims.facts_of({"needs_attention": [{"ref": "req:attention:awaiting", "count": 2}, {"ref": "req:attention:unsent", "count": 1}]})]
        return reading(f"{words} [{ref}].", stated(words, (ref, words.split()[0])), records=records, held=held)[0]

    assert said("2 requests are waiting on the client", "req:attention:awaiting") == []
    assert said("1 request is not sent yet", "req:attention:unsent") == []
    assert said("2 requests are open", "req:attention:awaiting") == ["state_not_in_words"]
    assert said("2 requests were sent", "req:attention:awaiting") == ["state_not_in_words"]
    assert said("1 request is open", "req:attention:unsent") == ["state_not_in_words"]
    alone = replace(WORLD, requests={k: v for k, v in WORLD.requests.items() if k != "req:4"})
    assert said("2 requests are open", "req:attention:awaiting", alone) == []  # there is no other


# --- which of two is higher -----------------------------------------------------------------------------------

def difference(a: tuple[str, str, int], b: tuple[str, str, int]) -> list[ask_claims.Fact]:
    """What ``calculate`` gives for two bills, each (facility, amount, month)."""

    evidence = Evidence()
    for n, (place, amount, month) in enumerate((a, b)):
        evidence.figures[f"doc:x{n}|q"] = Figure(Decimal(amount), "MMBtu", f"bill {n}", measure="activity", covers=frozenset({("use", "gas", f"x{n}")}),
                                                 standing="counted", about=frozenset({site(place), ("month", NAMES[month - 1]), ("year", "2025"), *GAS}))
    assert "error" not in ask_tools.calculate(ToolArgs(operation="difference", values="doc:x0|q;doc:x1|q"), evidence)
    return ask_claims.facts_of_figures(evidence.figures)


def more(words: str, held: list[ask_claims.Fact], n: str = "50", ref: str = "calc:worked:1") -> tuple[list[str], str]:
    return reading(f"{words} [{ref}].", stated(words, (ref, n, "MMBtu")), held=held)


def test_a_difference_of_two_facilities_is_of_the_same_months() -> None:
    same, apart = difference((KENT, "300", 1), (TAC, "250", 1)), difference((KENT, "300", 1), (TAC, "250", 2))
    broken, seen = more(f"In January 2025, {KENT} used 50 MMBtu more natural gas than {TAC}", same)
    assert broken == []
    assert '"amount": "300", "unit": "mmbtu", "facility": ["Kent Cannery"], "months": ["2025-01"]' in seen  # each side, for the second reading
    assert more(f"{KENT} used 50 MMBtu more natural gas than {TAC}", same)[0] == ["comparison_months_not_said"]
    assert more(f"In January 2025, {TAC} used 50 MMBtu more natural gas than {KENT}", same)[0] == ["comparison_wrong"]
    assert more(f"{KENT} used 50 MMBtu more natural gas in January 2025 than {TAC} in February 2025", apart)[0] == []
    for wrong in (f"In January 2025, {KENT} used 50 MMBtu more natural gas than {TAC}",
                  f"For January and February 2025, {KENT} used 50 MMBtu more natural gas than {TAC}",
                  f"{KENT} used 50 MMBtu more natural gas than {TAC} over January and February 2025",
                  f"{KENT} used 50 MMBtu more natural gas in February 2025 than {TAC} in January 2025",
                  f"{KENT} used 50 MMBtu more natural gas than {TAC}"):
        assert more(wrong, apart)[0], wrong


def test_a_difference_over_the_bills_held_is_over_all_of_them() -> None:
    words = f"On the bills held, {KENT} used 80 MMBtu more natural gas than {TAC}"
    docs = {k: v for k, v in WORLD.documents.items() if k != "doc:k4"}  # Kent: January to March. Tacoma: January, February, April
    facts = [stated(words, ("calc:worked:3", "80", "MMBtu"))]
    assert reading(f"{words} [calc:worked:3].", *facts, records=replace(WORLD, documents=docs, names=None))[0] == []
    assert reading(f"{words} [calc:worked:3].", *facts)[0]  # a bill of Kent's for April is left out of it
    january = difference((KENT, "300", 1), (TAC, "250", 1))
    assert more(words.replace("80", "50"), january)[0] == ["comparison_months_not_said"]


def test_totals_of_different_months_are_compared_where_the_answer_gives_both_and_says_what_is_missing() -> None:
    """Kent's 650 is of January to March and Tacoma's 570 of January, February and April 2025."""

    def said(*lacks: str, first: str = f"{KENT}'s natural gas bills come to 650 MMBtu and {TAC}'s to 570 MMBtu, so {KENT} is 80 MMBtu higher") -> list[str]:
        facts = [stated(f"{KENT}'s natural gas bills come to 650 MMBtu", ("calc:worked:1", "650", "MMBtu")), stated(f"{TAC}'s to 570 MMBtu", ("calc:worked:2", "570", "MMBtu")),
                 stated(f"so {KENT} is 80 MMBtu higher", ("calc:worked:3", "80", "MMBtu"))] if "650" in first else [stated(first, ("calc:worked:3", "80", "MMBtu"))]
        gaps = {TAC: "calc:check:tg", KENT: "calc:check:kg"}
        facts += [stated(x, (gaps[x.split(" has")[0]],), kind="missing", state="missing", period="2025-03" if "March" in x else "2025-04") for x in lacks]
        records = replace(WORLD, names=None, documents={k: v for k, v in WORLD.documents.items() if k != "doc:k4"},
                          gaps=(*WORLD.gaps, ask_facts.Gap("calc:check:kg", KENT, GAS, frozenset({"2025-04"}))))
        return reading(f"{first} [calc:worked:3].\n" + "\n".join(f"{x} [{gaps[x.split(' has')[0]]}]." for x in lacks), *facts, records=records)[0]

    kent, tacoma = f"{KENT} has no natural gas bill for April 2025", f"{TAC} has no natural gas bill for March 2025"
    assert said(kent, tacoma) == []
    sums = f"{KENT}'s natural gas bills come to 650 MMBtu and {TAC}'s to 570 MMBtu, so {KENT} is 80 MMBtu higher"
    assert said(kent, tacoma, first=sums.replace("so ", "so in January 2025 ")) != []
    assert said(kent, tacoma.replace("natural gas", "electricity")) != []
    assert said() == ["comparison_other_months"] and said(kent) == ["comparison_other_months"]
    assert said(kent, tacoma, first=f"{KENT} used 80 MMBtu more natural gas than {TAC}") == ["comparison_other_months"]


def test_two_bills_of_different_months_are_not_compared_as_facilities() -> None:
    def said(words: str) -> list[str]:
        return reading(f"{words} [doc:k1][doc:t2].", stated(words, ("doc:k1", "300", "MMBtu"), ("doc:t2", "240", "MMBtu"), kind="comparison", state="higher"))[0]

    assert said(f"{KENT} used more natural gas in January 2025, 300 MMBtu, than {TAC} in February 2025, 240 MMBtu") == []
    assert said(f"{KENT} used more natural gas, 300 MMBtu, than {TAC}, 240 MMBtu") == ["comparison_other_months"]
    assert said(f"In January and February 2025, {KENT} used more natural gas, 300 MMBtu, than {TAC}, 240 MMBtu") == ["comparison_other_months"]


@pytest.mark.parametrize(("words", "right"), [  # reported 70, recalculated 50
    ("Our Scope 1 is 20 t CO2e lower than the client's", True), ("Compared with the reported figure, ours is 20 t CO2e lower", True),
    ("The client's Scope 1 is 20 t CO2e higher than ours", True), ("Hollis Foods is 20 t CO2e higher than our recalculation", True),
    ("Scope 1 is 20 t CO2e higher in the client's book than in ours", True), ("They are 20 t CO2e higher than us on Scope 1", True),
    ("The client's Scope 1 is 20 t CO2e lower than ours", False), ("Hollis Foods is 20 t CO2e lower than our recalculation", False),
    ("Scope 1 as declared is 20 t CO2e lower than recalculated", False), ("They are 20 t CO2e lower than us on Scope 1", False),
    ("Scope 1 is 20 t CO2e lower in the client's version", False), ("Scope 1 is 20 t CO2e lower", False),
    ("The client's Scope 1 is 20 t CO2e higher than the company's", False),
])
def test_whose_total_is_higher_is_read_from_any_name_for_the_client(words: str, right: bool) -> None:
    broken, seen = reading(f"{words} [calc:scope1_total].", stated(words, ("calc:scope1_total", "20", "t CO2e")))
    assert (broken == []) is right, broken
    assert not right or '"the higher of the two": "reported (the client\'s own)"' in seen


def test_which_is_lower_is_said_of_the_total_named_last() -> None:
    def said(words: str) -> list[str]:
        """Reported 70, recalculated 50."""

        first, last = words.split(", which is ")
        facts = [stated(part.strip(), ("calc:scope1_total", "70" if "70" in part else "50", "t CO2e")) for part in first.split(" and ")]
        return reading(f"{words} [calc:scope1_total].", *facts, stated(last, ("calc:scope1_total", "20", "t CO2e")))[0]

    assert said("Scope 1 was reported as 70 t CO2e and recalculates to 50 t CO2e, which is 20 t CO2e lower") == []
    assert said("Scope 1 recalculates to 50 t CO2e and was reported as 70 t CO2e, which is 20 t CO2e higher") == []
    assert said("Scope 1 was reported as 70 t CO2e and recalculates to 50 t CO2e, which is 20 t CO2e higher")
    assert said("Scope 1 recalculates to 50 t CO2e and was reported as 70 t CO2e, which is 20 t CO2e lower")


def test_a_possible_duplicate_counted_twice_does_not_decide_a_ranking() -> None:
    def said(kent: int) -> list[str]:
        docs = {"doc:a": bill("a-power.pdf", KENT, POWER, (1, kent), unit="MWh", flagged=True), "doc:b": bill("b-power.pdf", KENT, POWER, (1, kent), unit="MWh", flagged=True),
                "doc:c": bill("c-power.pdf", TAC, POWER, (1, 50), unit="MWh"), "doc:d": bill("d-power.pdf", ELY, POWER, (1, 10), unit="MWh")}
        records = ask_facts.Records(documents=docs, sites=RECORDS.sites, months=RECORDS.months, duplicate_checks={"calc:check:x": frozenset({"a", "b"})})
        held = [worked(1, str(2 * kent), "MWh", (1,), SUM, site(KENT), *POWER), worked(2, "50", "MWh", (1,), SUM, site(TAC), *POWER),
                worked(3, "10", "MWh", (1,), SUM, site(ELY), *POWER)]
        words = f"{KENT} uses the most electricity on the bills held"
        return reading(f"{words} [calc:worked:1].", stated(words, ("calc:worked:1", str(2 * kent), "MWh"), ("calc:worked:2", "50", "MWh"),
                                                           ("calc:worked:3", "10", "MWh"), kind="comparison", state="higher"), records=records, held=held)[0]

    assert said(60) == []  # the most even with one of the two
    assert said(30) == ["ranking_not_known"]  # 60 against 50 only because one bill may be there twice


# --- bills held, the others, what a request and a pair say ----------------------------------------------------

def test_bills_are_held_for_the_facility_and_fuel_that_are_named() -> None:
    def said(words: str, months: str, *refs: str) -> list[str]:
        return reading(f"{words} [{refs[0]}].", stated(words, *((r,) for r in refs), kind="state", state="covered", period=months))[0]

    assert said(f"Bills are held for {TAC} natural gas for January and February 2025", "2025-01,2025-02", "doc:t1", "doc:t2") == []
    assert said(f"Bills are held for {TAC} natural gas for January and March 2025", "2025-01,2025-03", "doc:t1", "doc:k3") == ["none_missing_not_so"]
    assert said(f"Bills are held for {TAC} natural gas and propane for January 2025", "2025-01", "doc:t1", "doc:tp") == ["none_missing_not_so"]
    assert said(f"Gas bills are held for March 2025 at {KENT} and {TAC}", "2025-03", "doc:k3") == ["none_missing_not_so"]


def test_the_others_are_counted() -> None:
    def said(many: str, first: str = "k-gas-4.pdf is not accepted [doc:k4].") -> list[str]:
        words = f"The other {many} {KENT} natural gas bills are accepted."
        return reading(f"{first} {words}", stated(first.split(" [")[0], ("doc:k4",), kind="state", state="not_accepted"),
                       stated(words, ("doc:k1",), ("doc:k2",), ("doc:k3",), kind="all", state="accepted"))[0]

    assert said("three") == []
    assert said("four") == ["count_wrong"]

    def months(tail: str, ok: tuple[int, ...]) -> list[str]:
        doc = bill("k-power.pdf", KENT, POWER, (1, 30), (2, 31), (3, 32), (4, 33), unit="MWh")
        part = replace(doc, values=tuple(replace(v, accepted=m in ok, counted=m in ok) for m, v in enumerate(doc.values, 1)), fields=tuple(m in ok for m in (1, 2, 3, 4)))
        words = f"In k-power.pdf, January 2025 is accepted and the other {tail} are not"
        return reading(f"{words} [doc:kp].", stated(words, ("doc:kp",), kind="state", state="partly_accepted"), records=replace(WORLD, documents={**DOCS, "doc:kp": part}))[0]

    assert months("three months", (1,)) == []
    assert months("two months", (1,)) == ["count_wrong"]
    assert months("three months", (1, 2)) == ["others_not_known"]


def test_a_request_beside_a_missing_bill_asks_for_that_bill() -> None:
    def said(words: str, month: str, request: str) -> list[str]:
        return reading(f"{words} [calc:check:tg][{request}].", stated(words, ("calc:check:tg",), (request,), kind="missing", state="missing", period=month))[0]

    assert said(f"The {TAC} natural gas bill for March 2025 is missing, and ASK-1 asks the client for it", "2025-03", "req:1") == []
    assert said(f"The {TAC} natural gas bill for March 2025 is missing, and ASK-3 asks the client for it", "2025-03", "req:3") == ["request_not_of_that"]
    assert said(f"The {TAC} natural gas bill for March 2025 is missing, and ASK-4 asks the client for it", "2025-03", "req:4") == ["request_not_of_that"]


def test_a_pair_shows_only_what_both_of_it_show() -> None:
    def said(tail: str) -> list[str]:
        return reading(*one(f"t-gas-2.pdf and t-gas-2b.pdf may be duplicates: each is for {tail}", "calc:check:dup", "duplicate"))[0]

    assert said("February 2025 and shows 240 MMBtu") == []
    assert said("March 2025 and shows 240 MMBtu") and said("February 2025 and shows 250 MMBtu")


def test_a_request_with_much_said_of_it_is_checked_in_time() -> None:
    many = {f"doc:n{n}": bill(f"north-gas-{n}.pdf", KENT, GAS, (1, 300)) for n in range(3000)}
    records = replace(WORLD, documents=many, names=None)
    lines = [one(f"ASK-{n} is waiting on the client", f"req:{n}", "requested") for n in (1, 3)] * 12
    began = time.process_time()
    ask_facts.problems(["\n".join(a for a, _ in lines)], [Claim.model_validate(f) for _, f in lines], records, FACTS, MARKER)
    assert time.process_time() - began < 15


# --- a general answer is read a second time --------------------------------------------------------------------

def general(answer: str, judge: Any, trail: list[dict[str, int]] | None = None) -> ask.Outcome:
    async def alone(system: str, content: str) -> ask.GeneralReply:
        return ask.GeneralReply(answerable=True, answer=answer)

    async def nothing() -> None: ...

    async def asked(system: str, content: str) -> ask.Step:
        return step(general=True)

    return asyncio.run(ask.run("What is Scope 2?", [], ask=asked, look=Script(), judge=judge, check_limit=nothing, contacts=ask.Contacts({}),
                               category_ok=lambda key: False, ask_isolated=alone, trail=trail))


def test_every_general_answer_is_held_to_the_fixed_list_by_a_second_reading() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []

    def judge(wrong: int = 0, fails: Exception | None = None, silent: bool = False) -> Any:
        async def reply(system: str, content: str) -> ask.Judgement:
            seen.append((system, json.loads(content)))
            if fails:
                raise fails
            return ask.Judgement.model_validate({"verdicts": [] if silent else [
                {"sentence": s["sentence"], "follows": s["sentence"] != wrong} for s in json.loads(content)["sentences"]]})
        return reply

    said = "Scope 2 is purchased electricity, steam, heat and cooling. It is indirect."
    out = general(said, judge())
    assert out.status == "general" and out.answer.endswith(said) and out.model_calls == 3
    system, given = seen[0]
    assert system == ask.GENERAL_JUDGE_PROMPT and given["list"] == ask_general.KNOWN
    assert [s["text"] for s in given["sentences"]] == ["Scope 2 is purchased electricity, steam, heat and cooling.", "It is indirect."]
    assert set(given) == {"question", "sentences", "list"}  # nothing of the engagement
    for refuses, rule in ((judge(wrong=2), "general_reading_no"), (judge(silent=True), "general_reading_no"), (judge(fails=TimeoutError()), "general_reading_failed"),
                          (judge(fails=ask.BadReply("invalid")), "general_reading_failed"), (judge(fails=ask.ModelFailed("unavailable")), "general_reading_failed"),
                          (None, "general_reading_failed")):
        trail: list[dict[str, int]] = []
        out = general(said, refuses, trail)
        assert out.status == "unverified" and out.answer == ask.UNVERIFIED and trail == [{rule: 1}]
    with pytest.raises(ask.ModelFailed):
        general(said, judge(fails=ask.ModelFailed("misconfigured")))


def test_the_code_rules_still_come_first() -> None:
    async def never(system: str, content: str) -> ask.Judgement:
        raise AssertionError("an answer the code refuses is not read again")

    assert general("Scope 3 has 14 categories.", never).status == "unverified"


@pytest.mark.parametrize(("answer", "fine"), [
    ("There are two Scope 2 methods, location-based and market-based.", True), ("There are three Scope 2 methods.", False),
    ("Under financial control, a company accounts for 100% of the emissions from operations it controls.", True),
    ("Under an equity share, a company accounts for 100% of the emissions from operations it owns.", False),
    ("Location-based Scope 2 is reported with grid-average factors and market-based with contract factors.", True),
    ("A company with operations in markets that offer supplier-specific data through contractual instruments must report both Scope 2 methods.", True),
    ("Companies in any market must report both Scope 2 methods.", False), ("A company must report both Scope 2 methods to sell in this market.", False),
    ("In every market with contractual instruments or without, both Scope 2 methods are required.", False),
])
def test_the_word_market_is_not_the_condition(answer: str, fine: bool) -> None:
    assert (ask_general.answer_refusal(answer) is None) is fine


def test_the_writer_and_the_second_reader_have_the_same_list() -> None:
    for said in ask_general.DEFINITIONS:
        assert said in ask.GENERAL_INSTRUCTIONS and ask_general.answer_refusal(said) is None, said
    assert go(Script(step(general=True)), question="What is Scope 2?", isolated=None).status == "unverified"


# --- the limits of a listed figure, and what a category holds -----------------------------------------------------

@pytest.mark.parametrize(("answer", "fine"), [
    ("AR5 gives non-fossil methane a 100-year GWP of 28.", True), ("In AR5 the GWP of nitrous oxide is 265 over 100 years.", True),
    ("Burned in a boiler, fuel gives off non-fossil methane, and its AR5 value is 28.", True),
    ("Methane escaping from a gas pipeline has an AR5 GWP of 28.", False), ("In AR5 fugitive methane has a GWP of 28.", False),
    ("In AR5 the GWP of methane from coal mines is 28.", False), ("AR5 puts all methane at a GWP of 28.", False),
    ("In AR5 methane has a GWP of 28 regardless of where it comes from.", False), ("The AR5 GWP of 28 for methane includes carbon feedbacks.", False),
    ("The newest GWP of methane is AR5's 28.", False), ("A company must use AR5's GWP of 28 for methane.", False), ("In AR5 methane lasts 28 years.", False),
    ("In AR5 nitrous oxide has a short-term GWP of 265.", False), ("In AR5 nitrous oxide has a warming value of 265 that includes climate feedbacks.", False),
    ("In AR5 nitrous oxide persists for 265 years.", False),
    # Scope 3: what stands beside a category's number
    ("Transmission and distribution losses are in category 3 of Scope 3.", True), ("T&D losses fall under category 3.", True),
    ("Transmission and distribution losses are in category 4 of Scope 3.", False), ("T&D losses fall under category 9.", False),
    ("Equity share and control are the two ways to draw the boundary.", True), ("Equity share and control are the four ways to draw the boundary.", False),
    ("T&D losses of purchased electricity are in category 3.", True), ("T&D losses of purchased electricity are in category 2.", False),
    ("T&D losses are in category 3, fuel- and energy-related activities.", True), ("T&D losses are in category 3,5 of them.", False),
    ("Commuting by staff is in category 7.", True), ("Commuting by staff is in category 8.", False),
    ("Commuting is category 7 of Scope 3.", True), ("Commuting is category 6 of Scope 3.", False),
    ("Waste a company sends to landfill is reported in category 5.", True), ("Waste a company sends to landfill is reported in category 12.", False),
    ("There are two approaches to consolidation: equity share and control.", True), ("There are three approaches to consolidation: equity share and control.", False),
    ("There are two approaches to consolidation: operational and financial control.", False),
    ("A therm is 100,000 Btu.", True), ("A therm is 10,000 Btu.", False), ("A therm is 100,000 kWh.", False), ("A kilowatt-hour is 100,000 Btu.", False),
])
def test_a_listed_figure_is_held_to_its_limits(answer: str, fine: bool) -> None:
    assert (ask_general.answer_refusal(answer) is None) is fine


def test_the_second_reading_gets_the_limits_of_both_warming_values() -> None:
    told = next(x for x in ask_general.KNOWN["figures and the only senses they are right in"] if x.startswith("28 for methane"))
    for limit in ("over 100 years", "without climate-carbon feedback", "non-fossil methane only", "a different number, which must not be stated",
                  "natural gas systems", "Nitrous oxide has the one value"):
        assert limit in told
    assert told in ask.GENERAL_INSTRUCTIONS
    everything = json.dumps(ask_general.KNOWN)
    for topic in ("T&D losses", "commuting for short", "landfill", "operating lease", "eGRID", "ISO 14064-3", "a therm of 100,000"):
        assert topic in everything
    assert "SB 253" not in everything


@pytest.mark.parametrize("question", ["What is a therm?", "What is eGRID?", "How are leased vehicles treated?", "Where does employee commuting go?",
                                      "Where do transmission and distribution losses go?", "Where does waste sent to a landfill go?"])
def test_these_questions_reach_the_general_call(question: str) -> None:
    assert ask_general.question_refusal(question, [KENT]) is None
    assert ask_general.question_refusal(question.replace("?", f" at {KENT}?"), [KENT])


# --- a difference, whatever words it is in -----------------------------------------------------------------------

def test_the_bills_held_in_a_named_month_are_not_every_bill_held() -> None:
    docs = {k: v for k, v in WORLD.documents.items() if k != "doc:k4"}
    records = replace(WORLD, documents=docs, names=None)

    def said(words: str) -> list[str]:
        return reading(f"{words} [calc:worked:3].", stated(words, ("calc:worked:3", "80", "MMBtu")), records=records)[0]

    assert said(f"On the bills held, {KENT} used 80 MMBtu more natural gas than {TAC}") == []
    assert said(f"On the bills held for January 2025, {KENT} used 80 MMBtu more natural gas than {TAC}") == ["comparison_other_months"]
    assert said(f"In February 2025, on the bills held, {KENT} used 80 MMBtu more natural gas than {TAC}") == ["comparison_other_months"]


def test_a_gap_said_without_a_direction_is_of_the_same_months_too() -> None:
    same, apart = difference((KENT, "300", 1), (TAC, "250", 1)), difference((KENT, "300", 1), (TAC, "250", 2))
    gap = "the natural gas gap between"
    assert more(f"In January 2025 {gap} {KENT} and {TAC} is 50 MMBtu", same)[0] == []
    assert more(f"{gap.capitalize()} {KENT} and {TAC} is 50 MMBtu", same)[0] == ["comparison_months_not_said"]
    assert more(f"{gap.capitalize()} {KENT} in January 2025 and {TAC} in February 2025 is 50 MMBtu", apart)[0] == []
    for wrong in (f"In January 2025 {gap} {KENT} and {TAC} is 50 MMBtu", f"{gap.capitalize()} {KENT} and {TAC} is 50 MMBtu",
                  f"{gap.capitalize()} {KENT} and {TAC} over January and February 2025 is 50 MMBtu",
                  f"{gap.capitalize()} {KENT} in February 2025 and {TAC} in January 2025 is 50 MMBtu"):
        assert more(wrong, apart)[0] == ["comparison_other_months"], wrong
    between = difference((KENT, "300", 1), (KENT, "250", 2))
    assert more(f"At {KENT} the natural gas gap between January and February 2025 is 50 MMBtu", between)[0] == []
    assert more(f"At {KENT} the natural gas gap in January 2025 is 50 MMBtu", between)[0] == ["comparison_other_months"]


def test_a_difference_over_the_whole_period_is_not_of_one_month() -> None:
    def whole(words: str) -> list[str]:
        held = [
            ask_claims.Fact(Decimal(50), "mmbtu", "calc:worked:1", frozenset({
                ("difference", "yes"), ("bills", "yes"), ("year", "2025"), site(KENT), site(TAC), *GAS, *(("month", NAMES[m]) for m in range(4)),
                *((f"{which}:{k}", v) for which, place, amount in (("first", KENT, "900"), ("second", TAC, "850")) for k, v in (
                    site(place), ("year", "2025"), ("value", amount), *GAS, *(("month", NAMES[m]) for m in range(4))))}))]
        return more(words, held)[0]

    assert whole(f"{KENT} used 50 MMBtu more natural gas than {TAC}") == []
    assert whole(f"From January to April 2025, {KENT} used 50 MMBtu more natural gas than {TAC}") == []
    assert whole(f"In March 2025, {KENT} used 50 MMBtu more natural gas than {TAC}") == ["comparison_months_not_said"]


@pytest.mark.parametrize("words", ["like for like", "month for month", "apples to apples"])
def test_figures_of_different_months_are_not_called_alike(words: str) -> None:
    same, apart = difference((KENT, "300", 1), (TAC, "250", 1)), difference((KENT, "300", 1), (TAC, "250", 2))
    alike = f"In January 2025, {words}, {KENT} used 50 MMBtu more natural gas than {TAC}"
    assert more(alike, same)[0] == []
    own = f"{KENT} used 50 MMBtu more natural gas in January 2025 than {TAC} in February 2025"
    assert more(own, apart)[0] == []
    assert more(f"{words.capitalize()}, {own}", apart)[0] == ["comparison_other_months"]
    assert more(f"Over the same months, {own}", apart)[0]


def test_a_number_before_a_unit_is_an_amount_and_never_a_year() -> None:
    def kinds(text: str) -> list[tuple[str, Any]]:
        return [(t.kind, t.value) for t in ask_facts.tokens(text, WORLD)[0] if t.kind in ("number", "period")]

    assert kinds("2000 therms were used") == [("number", Decimal(2000))]
    assert kinds("In March 2000 therms were used") == [("period", ("months", frozenset({"????-03"}))), ("number", Decimal(2000))]
    assert kinds("In March 2025 therms were used less")[0] == ("period", ("months", frozenset({"????-03"})))
    assert kinds("In March 2025 the gas was used") == [("period", ("months", frozenset({"2025-03"})))]
    assert kinds("In 2025 the gas was used") == [("period", ("year", frozenset({"2025"})))]
    held = difference((KENT, "2300", 1), (TAC, "300", 1))
    assert more(f"In January 2025, {KENT} used 2000 MMBtu more natural gas than {TAC}", held, "2000")[0] == []
    assert more(f"In January 2025, {KENT} used 2001 MMBtu more natural gas than {TAC}", held, "2001")[0]
