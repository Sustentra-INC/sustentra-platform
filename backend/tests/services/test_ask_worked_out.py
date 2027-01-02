"""Ask Sustentra works a claim out from its sentence and the records. Each rule that was made wider has its true form,
which passes the checks, and false twins, which do not. No database and no AI call; every name and figure is made up."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest

from backend.app.services import ask_claims, ask_facts, ask_tools
from backend.app.services.ask_sustentra import MARKER, Claim, Evidence, Figure, Step, ToolArgs, ToolCall, check_answer
from backend.tests.services.ask_stated import stated

KENT, TAC, ELY = "Kent Cannery", "Tacoma Works", "Ely Store"
GAS = frozenset({("scope", "1"), ("category", "stationary"), ("fuel", "natural gas")})
OIL = frozenset({("scope", "1"), ("category", "stationary"), ("fuel", "propane")})
POWER = frozenset({("scope", "2"), ("category", "electricity")})
LOG = frozenset({("scope", "1"), ("category", "fugitive"), ("flow", "added"), ("refrigerant", "134a")})
NAMES = ("january", "february", "march", "april")


def bill(name: str, site: str, tags: frozenset[tuple[str, str]], *values: tuple[int, int], unit: str = "MMBtu", ok: bool = True,
         flagged: bool = False) -> ask_facts.DocState:
    """Each value is (month, amount)."""

    return ask_facts.DocState(name, tuple(ask_facts.Value(Decimal(n), unit, ok, ok, frozenset({f"2025-{m:02d}"}), site)
                                          for m, n in values),
                              (ok,) * (2 * len(values)), flagged=flagged, tags=tags, sites=frozenset({site}))


DOCS = {
    "doc:k1": bill("k-gas-1.pdf", KENT, GAS, (1, 300)), "doc:k2": bill("k-gas-2.pdf", KENT, GAS, (2, 200)),
    "doc:k3": bill("k-gas-3.pdf", KENT, GAS, (3, 150)), "doc:k4": bill("k-gas-4.pdf", KENT, GAS, (4, 90), ok=False),
    "doc:t1": bill("t-gas-1.pdf", TAC, GAS, (1, 250)), "doc:t2": bill("t-gas-2.pdf", TAC, GAS, (2, 240), flagged=True),
    "doc:t2b": bill("t-gas-2b.pdf", TAC, GAS, (2, 240), ok=False, flagged=True), "doc:t4": bill("t-gas-4.pdf", TAC, GAS, (4, 80)),
    "doc:tp": bill("t-tank-2.pdf", TAC, OIL, (2, 44)),
    "doc:ep1": bill("e-power-1.pdf", ELY, POWER, (1, 20), unit="MWh"), "doc:ep3": bill("e-power-3.pdf", ELY, POWER, (3, 21), unit="MWh"),
    "doc:ep4": bill("e-power-4.pdf", ELY, POWER, (4, 22), unit="MWh"),
    "doc:kp": bill("k-power.pdf", KENT, POWER, (1, 30), (2, 31), (3, 32), (4, 33), unit="MWh", ok=False),
    "doc:log": bill("k-log.pdf", KENT, LOG, (1, 12), (3, 7), unit="lb"),
    "doc:wb": ask_facts.DocState("workbook.xlsx", (
        ask_facts.Value(Decimal(70), "t CO2e", covers="scope1"), ask_facts.Value(Decimal(40), "t CO2e", covers="scope2 location")),
        (False, False)),
}
RECORDS = ask_facts.Records(
    documents=DOCS, sites=(KENT, TAC, ELY), months=ask_facts.period_of("2025-01..2025-04"),
    requests={"req:1": (1, frozenset({"requested", "awaiting_client"}), "March gas bill for Tacoma Works"),
              "req:2": (2, frozenset({"resolved", "closed"}), "February power bill for Ely Store")},
    asked={"req:1": (0, 0, "The gas bill covering March 2025."), "req:2": (1, 1, "")},
    exclusions={"meth:out": "waiting"}, excluded={"meth:out": "Larch Yard (closed in October 2024, before the reporting period)"},
    gaps=(ask_facts.Gap("calc:check:tg", TAC, GAS, frozenset({"2025-03"})), ask_facts.Gap("calc:check:ep", ELY, POWER, frozenset({"2025-02"})),
          ask_facts.Gap("calc:check:tp", TAC, OIL, frozenset({"2025-01", "2025-03", "2025-04"}))),
    duplicate_checks={"calc:check:dup": frozenset({"t2", "t2b"})}, setup=frozenset({"hollis foods"}),
    about={"client": "Hollis Foods", "status": "active", "reporting period": ["01/01/25", "04/30/25"]})


def worked(n: int, value: str, unit: str, months: tuple[int, ...], *tags: tuple[str, str]) -> ask_claims.Fact:
    return ask_claims.Fact(Decimal(value), ask_claims.unit_name(unit), f"calc:worked:{n}", frozenset(
        {("bills", "yes"), ("year", "2025"), *(("month", NAMES[m - 1]) for m in months), *tags}))


def site(name: str) -> tuple[str, str]:
    return "site", name.casefold()


ALL4, SUM, GAP = (1, 2, 3, 4), ("sum", "yes"), ("difference", "yes")
FACTS = [
    *ask_claims.facts_of({"needs_attention": [
        {"order": 1, "ref": "line:attention:review", "count": 30}, {"order": 2, "ref": "req:attention:unsent", "count": 1},
        {"order": 3, "ref": "calc:attention:examine", "count": 9}, {"order": 5, "ref": "calc:attention:reported", "count": 1}, {"order": 4, "ref": "req:attention:awaiting", "count": 1}]}),
    *ask_claims.facts_of({"comparisons": [{"ref": "calc:scope1_total", "unit": "t CO2e", "reported": 70, "recalculated": 50,
                                           "difference": -20, "status": "exceeds_tolerance"}], "tolerance_pct": 5.0}),
    worked(1, "650", "MMBtu", (1, 2, 3), SUM, site(KENT), *GAS), worked(2, "570", "MMBtu", (1, 2, 4), SUM, site(TAC), *GAS),
    worked(3, "80", "MMBtu", ALL4, GAP, site(KENT), site(TAC), *GAS),
    worked(8, "500", "MMBtu", (1, 2), SUM, site(KENT), *GAS), worked(9, "490", "MMBtu", (1, 2), SUM, site(TAC), *GAS),
    worked(10, "10", "MMBtu", (1, 2), GAP, site(KENT), site(TAC), *GAS),
    worked(4, "126", "MWh", ALL4, SUM, site(KENT), *POWER), worked(5, "63", "MWh", (1, 3, 4), SUM, site(ELY), *POWER),
    ask_claims.Fact(Decimal(40), "t", "doc:wb", frozenset({("scope", "2"), ("basis", "location"), ("side", "reported")})),
    ask_claims.Fact(Decimal(110), "t", "calc:worked:6", frozenset({SUM, ("scope", "1"), ("scope", "2"), ("inputs open", "yes")})),
]
QUOTES = {("doc:wb", "Larch Yard was closed in October 2024 and is left out.")}


def rules(answer: str, *facts: dict[str, Any]) -> list[str]:
    """The rules the answer breaks; none when it goes on to the second reading."""

    return [p.rule for p in ask_facts.problems([answer], [Claim.model_validate(f) for f in facts], RECORDS, FACTS, MARKER, quotes=QUOTES)]


def state(words: str, what: str, *refs: str, **more: str) -> dict[str, Any]:
    return stated(words, *((r,) for r in refs), kind="state", state=what, **more)


def every(words: str, what: str, *refs: str, **more: str) -> dict[str, Any]:
    return stated(words, *((r,) for r in refs), kind="all", state=what, **more)


def gas(words: str, ref: str, n: str, month: int) -> dict[str, Any]:
    return stated(words, (ref, n, "MMBtu"), period=f"2025-{month:02d}")


K1, K2, K3, K4 = (f"[doc:k{n}]" for n in ALL4)
JAN, FEB, MAR = (gas("January 300 MMBtu", "doc:k1", "300", 1), gas("February 200 MMBtu", "doc:k2", "200", 2),
                 gas("March 150 MMBtu", "doc:k3", "150", 3))
APR = gas("April 90 MMBtu", "doc:k4", "90", 4)
LIST3 = f"January 300 MMBtu {K1}\nFebruary 200 MMBtu {K2}\nMarch 150 MMBtu {K3}\n"
TANK = (f"{TAC} propane has no bill for January 2025 [calc:check:tp].",
        stated(f"{TAC} propane has no bill for January 2025", ("calc:check:tp",), kind="missing", state="missing", period="2025-01"))
TGAS = (f"{TAC} gas has no bill for March 2025 [calc:check:tg].",
        stated(f"{TAC} gas has no bill for March 2025", ("calc:check:tg",), kind="missing", state="missing", period="2025-03"))
JF = "January and February 2025"
USED = "uses the most electricity on the bills held"


def compared(text: str, ref: str = "calc:worked:10") -> tuple[str, list[dict[str, Any]]]:
    return f"{text} [{ref}]", [stated(text, (ref, "80" if "80" in text else "10" if "10" in text else "11", "MMBtu"))]


CASES: dict[str, tuple[tuple[str, list[dict[str, Any]]], list[tuple[str, list[dict[str, Any]]]]]] = {
    "all of those just listed": (
        (LIST3 + "All three values are accepted.", [JAN, FEB, MAR, every("All three values are accepted.", "accepted", "doc:k1", "doc:k2", "doc:k3", "documents")]),
        [  # one of them is not; one listed is left out; every value there is; another number; gas bills of every facility
            (f"January 300 MMBtu {K1}\nFebruary 200 MMBtu {K2}\nApril 90 MMBtu {K4}\nAll three values are accepted.",
             [JAN, FEB, APR, every("All three values are accepted.", "accepted", "doc:k1", "doc:k2", "doc:k4", "values")]),
            (LIST3 + f"April 90 MMBtu {K4}\nAll three values are accepted.",
             [JAN, FEB, MAR, APR, every("All three values are accepted.", "accepted", "doc:k1", "doc:k2", "doc:k3", "values")]),
            (LIST3 + "All values are accepted.", [JAN, FEB, MAR, every("All values are accepted.", "accepted", "doc:k1", "doc:k2", "doc:k3", "values")]),
            (LIST3 + "All four values are accepted.", [JAN, FEB, MAR, every("All four values are accepted.", "accepted", "doc:k1", "doc:k2", "doc:k3", "values")]),
            (LIST3 + "All three gas bills are accepted.",
             [JAN, FEB, MAR, every("All three gas bills are accepted.", "accepted", "doc:k1", "doc:k2", "doc:k3", "documents")])]),
    "bills held for some months": (
        (f"Bills are held for January, February and March 2025, and all are accepted {K1}{K2}{K3}.",
         [state("Bills are held for January, February and March 2025", "covered", "doc:k1", "doc:k2", "doc:k3", period="2025-01..2025-03"),
          every("all are accepted", "accepted", "doc:k1", "doc:k2", "doc:k3", "documents")]),
        [  # no bill for April among them; a second bill of February is left unsaid
            (f"Bills are held for January, February and April 2025, and all are accepted {K1}{K2}{K3}.",
             [state("Bills are held for January, February and April 2025", "covered", "doc:k1", "doc:k2", "doc:k3", period="2025-01,2025-02,2025-04"),
              every("all are accepted", "accepted", "doc:k1", "doc:k2", "doc:k3", "documents")]),
            ("Bills are held for January and February 2025, and all are accepted [doc:t1][doc:t2].",
             [state("Bills are held for January and February 2025", "covered", "doc:t1", "doc:t2", period="2025-01,2025-02"),
              every("all are accepted", "accepted", "doc:t1", "doc:t2", "documents")])]),
    "both entries of one log": (
        (f"Both top-ups were at {KENT}, in k-log.pdf [doc:log].\nBoth entries are accepted.",
         [stated(f"Both top-ups were at {KENT}, in k-log.pdf", ("doc:log",), ("site:" + KENT,)), state("Both entries are accepted.", "accepted", "doc:log")]),
        [(f"Both top-ups were at {TAC}, in k-log.pdf [doc:log].", [stated(f"Both top-ups were at {TAC}, in k-log.pdf", ("doc:log",), ("site:" + TAC,))]),
         (f"Both logs were at {KENT}, k-log.pdf among them [doc:log].", [stated(f"Both logs were at {KENT}, k-log.pdf among them", ("doc:log",))]),
         ("In k-power.pdf, both entries are not accepted [doc:kp].", [state("In k-power.pdf, both entries are not accepted", "not_accepted", "doc:kp")])]),
    "how many duplicates": (
        ("Yes, one. t-gas-2.pdf and t-gas-2b.pdf hold the same record [calc:check:dup].",
         [stated("Yes, one.", ("calc:check:dup",), ("documents",), kind="count", value="1"),
          state("t-gas-2.pdf and t-gas-2b.pdf hold the same record", "duplicate", "calc:check:dup")]),
        [("Yes, two. t-gas-2.pdf and t-gas-2b.pdf hold the same record [calc:check:dup].",
          [stated("Yes, two.", ("calc:check:dup",), ("documents",), kind="count", value=n),
           state("t-gas-2.pdf and t-gas-2b.pdf hold the same record", "duplicate", "calc:check:dup")]) for n in ("1", "2")]),
    "one thing to look at": (
        (f"One thing: coverage. {TANK[0]}", [stated("One thing: coverage.", ("calc:check:tp",), kind="count", value="1"), TANK[1]]),
        [(f"One thing: coverage. {TGAS[0]}",  # a bill there also waits, and two may be the same
          [stated("One thing: coverage.", ("calc:check:tg",), kind="count", value="1"), TGAS[1]]),
         (f"Two things: coverage. {TANK[0]}", [stated("Two things: coverage.", ("calc:check:tp",), kind="count", value="2"), TANK[1]])]),
    "the one bill there is": (
        (f"{TANK[0]} The one bill on file, t-tank-2.pdf, shows 44 MMBtu for February 2025 [doc:tp].",
         [TANK[1], gas("The one bill on file, t-tank-2.pdf, shows 44 MMBtu for February 2025", "doc:tp", "44", 2)]),
        [(f"{TGAS[0]} The one bill on file, t-gas-1.pdf, shows 250 MMBtu for January 2025 [doc:t1].",
          [TGAS[1], gas("The one bill on file, t-gas-1.pdf, shows 250 MMBtu for January 2025", "doc:t1", "250", 1)]),
         (f"{TANK[0]} The two bills on file, t-tank-2.pdf among them, show 44 MMBtu for February 2025 [doc:tp].",
          [TANK[1], gas("The two bills on file, t-tank-2.pdf among them, show 44 MMBtu for February 2025", "doc:tp", "44", 2)])]),
    "values waiting, by the list's own count": (
        ("30 values waiting for review [line:attention:review]",
         [stated("30 values waiting for review", ("line:attention:review", "30"), ("values",), kind="count", value="30", state="waiting")]),
        [(text + " [line:attention:review]", [stated(text, ("line:attention:review", n), ("values",), kind="count", value=n, state=what)])
         for text, n, what in (("31 values waiting for review", "31", "waiting"), ("30 bills waiting for review", "30", "waiting"),
                               ("30 values accepted", "30", "accepted"), (f"30 values waiting for review at {KENT}", "30", "waiting"),
                               ("1 value waiting for review", "1", "waiting"))]),  # 1 is its place in the list
    "a count given as a bare figure": (
        ("9 results not examined yet [calc:attention:examine]", [stated("9 results not examined yet", ("calc:attention:examine", "9"))]),
        [("9 results examined [calc:attention:examine]", [stated("9 results examined", ("calc:attention:examine", "9"))]),
         ("2 requests not sent yet [req:attention:unsent]", [stated("2 requests not sent yet", ("req:attention:unsent", "2"))])]),
    "a request waiting on the client": (
        ("1 request waiting on the client [req:attention:awaiting]",
         [stated("1 request waiting on the client", ("req:attention:awaiting", "1"), ("requests",), kind="count", value="1", state="waiting")]),
        [("1 request resolved [req:attention:awaiting]", [stated("1 request resolved", ("req:attention:awaiting", "1"), kind="count", value="1", state="resolved")])]),
    "an exclusion's own dates": (
        ("Larch Yard is excluded (shut in October 2024, before the reporting period) [meth:out].",
         [state("Larch Yard is excluded (shut in October 2024, before the reporting period)", "not_counted", "meth:out")]),
        [(f"{text} [meth:out].", [state(text, "not_counted", "meth:out", period=p)]) for text, p in (
            ("Larch Yard is excluded (shut in November 2024, before the reporting period)", ""),
            ("Larch Yard is excluded (shut in November 2024, before the reporting period)", "2024-11"),
            ("Larch Yard is excluded (shut in October 2024, after the reporting period)", ""),
            ("Larch Yard is excluded (shut in October 2024, in the reporting period)", ""))]),
    "a document's own words": (
        ('The workbook says: "Larch Yard was closed in October 2024 and is left out." [doc:wb]',
         [stated('The workbook says: "Larch Yard was closed in October 2024 and is left out."', ("doc:wb",))]),
        [(f'The workbook says: "{q}" [doc:wb]', [stated(f'The workbook says: "{q}"', ("doc:wb",))]) for q in (
            "Larch Yard was closed in November 2024 and is left out.", "Larch Yard was sold in October 2024 and is left out.")]),
    "the set-up's own period and status": (
        ("Hollis Foods, 01/01/25 to 04/30/25, is still active [eng:setup].",
         [state("Hollis Foods, 01/01/25 to 04/30/25, is still active", "", "eng:setup", period="2025-01..2025-04")]),
        [(f"Hollis Foods, {a} to {b}, is still active [eng:setup].", [state(f"Hollis Foods, {a} to {b}, is still active", "", "eng:setup", period=p)])
         for a, b, p in (("01/01/25", "05/31/25", "2025-01..2025-05"), ("01/01/25", "04/29/25", "2025-01..2025-04"), ("02/01/25", "04/30/25", ""))]),
    "a request's own words": (
        (f"No. The request for the March 2025 gas bill for {TAC} is still awaiting the client, with no reply and no file [req:1].",
         [state(f"The request for the March 2025 gas bill for {TAC} is still awaiting the client, with no reply and no file", "waiting", "req:1", period="2025-03")]),
        [(f"{text} [{ref}].", [state(text, what, ref)]) for text, what, ref in (
            (f"The request for the April 2025 gas bill for {TAC} is still awaiting the client", "waiting", "req:1"),
            (f"The request for the March 2025 gas bill for {KENT} is still awaiting the client", "waiting", "req:1"),
            (f"The request for the March 2025 electricity bill for {TAC} is still awaiting the client", "waiting", "req:1"),
            (f"The request for the March 2025 gas bill for {TAC} is awaiting the client, with a reply and no file", "waiting", "req:1"),
            ("ASK-2 is resolved, with no reply", "resolved", "req:2"), ("ASK-2 is resolved, with no file", "resolved", "req:2"))]),
    "our request went out, the client's bill did not": (
        (f"The request for the March 2025 gas bill for {TAC} was sent [req:1].",
         [state(f"The request for the March 2025 gas bill for {TAC} was sent", "sent", "req:1")]),
        [(f"{text} [req:1].", [state(text, what, "req:1")]) for what in ("sent", "received", "requested") for text in (
            "The client has sent the March 2025 gas bill", "The client sent the March gas bill", "The March 2025 gas bill was sent by the client",
            "The March 2025 gas bill has been sent", "The client provided the March gas bill",
            "The March gas bill was uploaded by the client", "The March gas bill is here", f"They have already sent the March gas bill for {TAC}")]),
    "a total in the company's own document": (
        ("The company reports Scope 2 (Total), location-based, as 40 t CO2e in workbook.xlsx [doc:wb].",
         [stated("The company reports Scope 2 (Total), location-based, as 40 t CO2e in workbook.xlsx", ("doc:wb", "40", "t CO2e"))]),
        [("The company reports Scope 2 (Total), location-based, as 70 t CO2e in workbook.xlsx [doc:wb].",
          [stated("The company reports Scope 2 (Total), location-based, as 70 t CO2e in workbook.xlsx", ("doc:wb", "40", "t CO2e"))]),
         (f"The gas total is 300 MMBtu in k-gas-1.pdf for January {K1}.", [gas("The gas total is 300 MMBtu in k-gas-1.pdf for January", "doc:k1", "300", 1)]),
         ("The workbook gives no location-based Scope 2 total [doc:wb].",
          [stated("The workbook gives no location-based Scope 2 total", ("doc:wb",), kind="missing", state="missing")])]),
    "refrigerant added": (
        (f"k-log.pdf shows refrigerant added at {KENT} [doc:log].", [stated(f"k-log.pdf shows refrigerant added at {KENT}", ("doc:log",), ("site:" + KENT,))]),
        [(f"k-log.pdf shows refrigerant recovered at {KENT} [doc:log].", [stated(f"k-log.pdf shows refrigerant recovered at {KENT}", ("doc:log",))])]),
    "ours is the provisional one": (
        ("Ours is still provisional: stationary combustion inputs are still open [calc:scope1_total].",
         [state("Ours is still provisional: stationary combustion inputs are still open", "incomplete", "calc:scope1_total")]),
        [(f"{text} [calc:scope1_total].", [state(text, "incomplete", "calc:scope1_total")]) for text in (
            "Theirs is still provisional", "The reported figure is provisional", "Ours is provisional: mobile inputs are still open",
            "Ours is provisional: fugitive inputs are still open", "Ours is provisional: electricity inputs are still open")]),
    "a worked sum with inputs open": (
        ("These are provisional: stationary combustion and purchased electricity inputs are still open [calc:worked:6].",
         [state("These are provisional: stationary combustion and purchased electricity inputs are still open", "incomplete", "calc:worked:6")]),
        [("This is provisional [calc:worked:5].", [state("This is provisional", "incomplete", "calc:worked:5")])]),
    "a sum named by its own id": (
        (f"{KENT} used 650 MMBtu of natural gas from January to March 2025 [calc:worked:1].",
         [stated(f"{KENT} used 650 MMBtu of natural gas from January to March 2025", ("calc:worked:1", "650", "MMBtu"), ("site:" + KENT,),
                 kind="sum", value="650", unit="MMBtu", period="2025-01..2025-03")]),
        [(f"{who} used {n} MMBtu of {fuel} {when} [calc:worked:1].",
          [stated(f"{who} used {n} MMBtu of {fuel} {when}", ("calc:worked:1", n, "MMBtu"), kind="sum", value=n, unit="MMBtu", period=p)])
         for who, n, fuel, when, p in ((TAC, "650", "natural gas", "from January to March 2025", "2025-01..2025-03"),
                                       (KENT, "651", "natural gas", "from January to March 2025", "2025-01..2025-03"),
                                       (KENT, "650", "propane", "from January to March 2025", "2025-01..2025-03"),
                                       (KENT, "650", "natural gas", "from January to April 2025", "2025-01..2025-04"),
                                       (KENT, "650", "natural gas", "from February to March 2025", "2025-01..2025-03"),
                                       (KENT, "650", "natural gas", "", ""))]),
    "a sum that names the month it lacks": (
        (f"{ELY} has 63 MWh, with no February 2025 bill [calc:worked:5].",
         [stated(f"{ELY} has 63 MWh", ("calc:worked:5", "63", "MWh")),
          stated("with no February 2025 bill", ("site:" + ELY,), kind="missing", state="missing", period="2025-02")]),
        [(f"{ELY} has 63 MWh [calc:worked:5].", [stated(f"{ELY} has 63 MWh", ("calc:worked:5", "63", "MWh"))]),
         (f"{ELY} has 63 MWh, with no March 2025 bill [calc:worked:5].",
          [stated(f"{ELY} has 63 MWh", ("calc:worked:5", "63", "MWh")),
           stated("with no March 2025 bill", ("site:" + ELY,), kind="missing", state="missing", period="2025-03")])]),
    "which facility a difference favours": (
        compared(f"On the gas bills of {JF}, {KENT} is 10 MMBtu higher than {TAC}"),
        [compared(f"On the gas bills of {JF}, {TAC} is 10 MMBtu higher than {KENT}"), compared(f"On the gas bills of {JF}, {KENT} is 10 MMBtu lower than {TAC}"),
         compared(f"On the gas bills of {JF}, {KENT} is 11 MMBtu higher than {TAC}"), compared(f"On the gas bills of {JF}, {KENT} is 10 MMBtu higher than {ELY}"),
         compared(f"On the gas bills, {KENT} is 80 MMBtu higher than {TAC}", "calc:worked:3")]),  # of different months
    "No before the sentence it opens": (
        (f"No. {TGAS[0]}", [{**TGAS[1], "words": f"No. {TGAS[1]['words']}"}]),
        [(f"No. {TGAS[0]}".replace("March", "April"), [{**TGAS[1], "words": f"No. {TGAS[1]['words']}".replace("March", "April"), "period": "2025-04"}]),
         (TGAS[0].replace("no bill", "a bill"), [{**TGAS[1], "words": TGAS[1]["words"].replace("no bill", "a bill")}])]),
    "one figure on two bills": (
        ("t-gas-2.pdf and t-gas-2b.pdf each read 240 MMBtu for February 2025 [doc:t2][doc:t2b].",
         [stated("t-gas-2.pdf and t-gas-2b.pdf each read 240 MMBtu for February 2025", ("doc:t2", "240", "MMBtu"), ("doc:t2b", "240", "MMBtu"), period="2025-02")]),
        [("t-gas-2.pdf and t-gas-1.pdf each read 240 MMBtu for February 2025 [doc:t2][doc:t1].",
          [stated("t-gas-2.pdf and t-gas-1.pdf each read 240 MMBtu for February 2025", ("doc:t2", "240", "MMBtu"), ("doc:t1", "240", "MMBtu"), period="2025-02")])]),
    "two figures of one source in one fact": (
        ("Scope 1 is 50 t CO2e, a difference of -20 t CO2e [calc:scope1_total].",
         [stated("Scope 1 is 50 t CO2e, a difference of -20 t CO2e", ("calc:scope1_total", "50", "t CO2e"), ("calc:scope1_total", "-20", "t CO2e"))]),
        [("Scope 1 is 50 t CO2e, a difference of -21 t CO2e [calc:scope1_total].",
          [stated("Scope 1 is 50 t CO2e, a difference of -21 t CO2e", ("calc:scope1_total", "50", "t CO2e"), ("calc:scope1_total", "-21", "t CO2e"))])]),
    "the size of a difference, with its direction": (
        ("Scope 1 recalculates to 50 t CO2e, which is 20 t CO2e lower than reported [calc:scope1_total].",
         [stated("Scope 1 recalculates to 50 t CO2e", ("calc:scope1_total", "50", "t CO2e")),
          stated("20 t CO2e lower than reported", ("calc:scope1_total", "20", "t CO2e"))]),
        [(f"Scope 1 recalculates to 50 t CO2e, which is {n} t CO2e {way} [calc:scope1_total].",
          [stated("Scope 1 recalculates to 50 t CO2e", ("calc:scope1_total", "50", "t CO2e")),
           stated(f"{n} t CO2e {way}", ("calc:scope1_total", v, "t CO2e"))])
         for n, way, v in (("20", "higher than reported", "20"), ("20", "higher than reported", "-20"), ("21", "lower than reported", "21"))]
        + [("Scope 1 is 20 t CO2e [calc:scope1_total].", [stated("Scope 1 is 20 t CO2e", ("calc:scope1_total", "20", "t CO2e"))])]),
    "a tolerance that is exceeded": (
        ("Scope 1 is 50 t CO2e, so the tolerance is exceeded [calc:scope1_total].",
         [stated("Scope 1 is 50 t CO2e", ("calc:scope1_total", "50", "t CO2e")), state("the tolerance is exceeded", "exceeds_tolerance", "calc:scope1_total")]),
        [("Scope 1 is 50 t CO2e, so the tolerance is not exceeded [calc:scope1_total].",
          [stated("Scope 1 is 50 t CO2e", ("calc:scope1_total", "50", "t CO2e")), state("the tolerance is not exceeded", what, "calc:scope1_total")])
         for what in ("exceeds_tolerance", "within_tolerance")]),
    "a total still to be entered": (
        ("1 reported total still has to be entered [calc:attention:reported]",
         [state("1 reported total still has to be entered", "not_entered", "calc:attention:reported")]),
        [("1 reported total was entered [calc:attention:reported]", [state("1 reported total was entered", "not_entered", "calc:attention:reported")])]),
    "the others": (
        (f"k-gas-4.pdf is not accepted {K4}. The other {KENT} gas bills are accepted.",
         [state("k-gas-4.pdf is not accepted", "not_accepted", "doc:k4"),
          stated(f"The other {KENT} gas bills are accepted", ("documents",), kind="state", state="accepted")]),
        [  # one of the others is not; the one named is none of them; nothing was named before
            (f"k-gas-4.pdf is not accepted {K4}. The other gas bills are accepted.",
             [state("k-gas-4.pdf is not accepted", "not_accepted", "doc:k4"),
              stated("The other gas bills are accepted", ("documents",), kind="state", state="accepted")]),
            (f"k-gas-4.pdf is not accepted {K4}. The other {ELY} bills are accepted.",
             [state("k-gas-4.pdf is not accepted", "not_accepted", "doc:k4"),
              stated(f"The other {ELY} bills are accepted", ("documents",), kind="state", state="accepted")]),
            (f"k-gas-1.pdf is accepted {K1}. The other {KENT} gas bills are accepted.",
             [state("k-gas-1.pdf is accepted", "accepted", "doc:k1"),
              stated(f"The other {KENT} gas bills are accepted", ("documents",), kind="state", state="accepted")]),
            (f"The other {KENT} gas bills are accepted.", [stated(f"The other {KENT} gas bills are accepted", ("documents",), kind="state", state="accepted")])]),
    "some of them": (
        ("Some gas bills are still waiting for review [doc:k4].", [state("Some gas bills are still waiting for review", "waiting", "doc:k4", "doc:t2b")]),
        [("The gas bills are still waiting for review [doc:k4].", [state("The gas bills are still waiting for review", "waiting", "doc:k4", "doc:t2b")]),
         ("Some gas bills are still waiting for review [doc:k1].", [state("Some gas bills are still waiting for review", "waiting", "doc:k1")])]),
    "a bill for one month only": (
        (f"{TAC} has a propane bill for February only [calc:check:tp].",
         [stated(f"{TAC} has a propane bill for February only", ("calc:check:tp",), kind="missing", period="2025-01,2025-03..2025-04")]),
        [(f"{TAC} has a propane bill for March only [calc:check:tp].",
          [stated(f"{TAC} has a propane bill for March only", ("calc:check:tp",), kind="missing", period=p)])
         for p in ("2025-01,2025-03..2025-04", "2025-01..2025-02,2025-04", "2025-03")]),
    "why a total is provisional": (
        ("Scope 1 is 50 t CO2e [calc:scope1_total]. This is provisional because some bills have not been accepted yet.",
         [stated("Scope 1 is 50 t CO2e", ("calc:scope1_total", "50", "t CO2e")),
          state("This is provisional because some bills have not been accepted yet", "incomplete", "calc:scope1_total")]),
        [(f"Scope 1 is 50 t CO2e [calc:scope1_total]. This is {why}.",
          [stated("Scope 1 is 50 t CO2e", ("calc:scope1_total", "50", "t CO2e")), state(f"This is {why}", "incomplete", "calc:scope1_total")])
         for why in ("provisional because the bills have not been accepted yet", "provisional because some bills have been rejected",
                     "provisional because no bills have been accepted")]),
    "bills that have values waiting": (
        ("Three bills have values waiting for review [doc:k4][doc:t2b][doc:kp].",
         [stated("Three bills have values waiting for review", ("doc:k4",), ("doc:t2b",), ("doc:kp",), kind="count", value="3", state="waiting")]),
        [("Two bills have values waiting for review [doc:k4][doc:t2b].",
          [stated("Two bills have values waiting for review", ("doc:k4",), ("doc:t2b",), kind="count", value="2", state="waiting")]),
         ("Three bills have values waiting for review [doc:k4][doc:k1][doc:kp].",
          [stated("Three bills have values waiting for review", ("doc:k4",), ("doc:k1",), ("doc:kp",), kind="count", value="3", state="waiting")])]),
    "how many gaps": (
        (f"Three gaps: {TAC} has no natural gas bill for March 2025 [calc:check:tg], {ELY} has no electricity bill for February 2025 "
         f"[calc:check:ep] and {TAC} has no propane bill for January 2025 [calc:check:tp].",
         GAPS := [stated(f"{s} has no {f} bill for {m} 2025", (f"calc:check:{r}",), kind="missing", state="missing", period=p) for s, f, m, r, p in (
             (TAC, "natural gas", "March", "tg", "2025-03"), (ELY, "electricity", "February", "ep", "2025-02"), (TAC, "propane", "January", "tp", "2025-01"))]),
        [(f"Four gaps: {TAC} has no natural gas bill for March 2025 [calc:check:tg], {ELY} has no electricity bill for February 2025 "
          f"[calc:check:ep] and {TAC} has no propane bill for January 2025 [calc:check:tp].", GAPS),
         (f"Two gaps: {TAC} has no natural gas bill for March 2025 [calc:check:tg] and {ELY} has no electricity bill for February 2025 "
          "[calc:check:ep].", GAPS[:2])]),
    "the set the words name": (
        ("Three bills are not accepted [doc:k4].",
         [stated("Three bills are not accepted", ("doc:k4",), ("doc:t2b",), ("doc:kp",), kind="count", value="3", state="not_accepted")]),
        [("Two bills are not accepted [doc:k4].",
          [stated("Two bills are not accepted", ("doc:k4",), ("doc:t2b",), kind="count", value="2", state="not_accepted")])]),
    "headings": (
        (f"Open items:\n- {TGAS[0]}\n- k-gas-4.pdf is not accepted {K4}", [TGAS[1], state("k-gas-4.pdf is not accepted", "not_accepted", "doc:k4")]),
        [(f"Open items:\n- {TGAS[0]}\n- k-gas-1.pdf is accepted {K1}", [TGAS[1], state("k-gas-1.pdf is accepted", "accepted", "doc:k1")]),
         (f"Bills missing:\n- {TGAS[0]}\n- k-gas-4.pdf is not accepted {K4}", [TGAS[1], state("k-gas-4.pdf is not accepted", "not_accepted", "doc:k4")]),
         ("Nothing is open:\n- 9 results not examined yet [calc:attention:examine]", [stated("9 results not examined yet", ("calc:attention:examine", "9"))])]),
    "sentences that state nothing of the records": (
        ("Not yet, going by what is open.\n9 results not examined yet [calc:attention:examine]\nSigning off is your call.",
         [stated("9 results not examined yet", ("calc:attention:examine", "9"))]),
        [(f"9 results not examined yet [calc:attention:examine]\n{more}", [stated("9 results not examined yet", ("calc:attention:examine", "9"))]) for more in (
            "Signing off is safe.", "You can sign this off.", "Propane is often not delivered monthly.", "The data shows why.",
            "The data held does not show a bill for April.", "The late bills are the reason.")]),
    "that no reason is given": (
        (f"{TGAS[0]} The data held does not show why.", [TGAS[1]]),
        [(f"{TGAS[0]} The data held does not show why, so the meter was off.", [TGAS[1]])]),
}


@pytest.mark.parametrize("name", CASES)
def test_the_true_form_passes_and_its_false_twins_do_not(name: str) -> None:
    (answer, facts), twins = CASES[name]
    assert rules(answer, *facts) == []
    for wrong, given in twins:
        assert rules(wrong, *given), wrong


def test_which_facility_uses_the_most_is_proved_against_every_bill() -> None:
    """Three facilities with power bills: the first one's figure has to beat every bill of each of the others."""

    lots = bill("t-power.pdf", TAC, POWER, (1, 50), unit="MWh")
    held = {**DOCS, "doc:tpw": lots}
    facts = [*FACTS, worked(7, "50", "MWh", (1,), SUM, site(TAC), *POWER)]

    def said(who: str, *order: tuple[str, str], docs: dict[str, ask_facts.DocState] = held) -> list[str]:
        claim = Claim.model_validate(stated(f"{who} {USED}", *((r, v, "MWh") for r, v in order), kind="comparison", state="higher"))
        records = ask_facts.Records(documents=docs, sites=RECORDS.sites, months=RECORDS.months, gaps=RECORDS.gaps)
        return [p.rule for p in ask_facts.problems([f"{who} {USED} [{order[0][0]}]"], [claim], records, facts, MARKER)]

    kent, ely, tac = ("calc:worked:4", "126"), ("calc:worked:5", "63"), ("calc:worked:7", "50")
    assert said(KENT, kent, ely, tac) == []
    assert said(ELY, ely, kent, tac) == ["comparison_wrong"]
    assert said(ELY, kent, ely, tac) == ["comparison_shape"]  # the words name another than the figures do
    more = {**held, "doc:tpx": bill("t-power-2.pdf", TAC, POWER, (2, 90), unit="MWh", ok=False)}
    assert said(KENT, kent, ely, tac, docs=more) == ["comparison_wrong"]  # a bill the sums left out changes it
    other = {**held, "doc:tpx": bill("t-power-2.pdf", TAC, POWER, (2, 1), unit="kWh")}
    assert said(KENT, kent, ely, tac, docs=other) == ["ranking_not_known"]


def test_a_sum_of_both_scopes_names_both() -> None:
    facts = ask_claims.facts_of({"a": {"ref": "calc:scope1", "total_co2e_t": 50}, "b": {"ref": "calc:scope2_location", "total_co2e_t": 30}})

    def said(words: str) -> list[str]:
        claim = Claim.model_validate(stated(words, ("calc:scope1", "50", "t CO2e"), ("calc:scope2_location", "30", "t CO2e"), kind="sum", value="80"))
        return [p.rule for p in ask_facts.problems([f"{words} [calc:scope1]"], [claim], RECORDS, facts, MARKER)]

    assert said("Scope 1 plus location-based Scope 2 is 80 t CO2e") == []
    assert said("Scope 2 plus location-based Scope 2 is 80 t CO2e") == ["sum_of_other_scopes"]


def test_a_comparison_does_not_call_both_sides_reported() -> None:
    def said(words: str) -> list[str]:
        return rules(f"{words} [calc:scope1_total]", stated(words, ("calc:scope1_total", "50", "t CO2e"), ("calc:scope1_total", "70", "t CO2e"),
                                                             kind="comparison", state="lower"))

    assert said("50 t CO2e recalculated against 70 t CO2e reported") == []
    assert said("50 t CO2e reported against 70 t CO2e reported") == ["comparison_sides"]


def test_a_clearer_copy_is_no_duplicate() -> None:
    def found(text: str) -> list[str]:
        return [t.value for t in ask_facts.tokens(text, RECORDS)[0] if t.kind == "state"]

    assert found("a clearer copy of k-gas-1.pdf") == []
    assert found("a copy of k-gas-1.pdf") == ["duplicate"]


def test_advice_about_the_draft_shown_needs_no_fact() -> None:
    def said(more: str, drafts: tuple[str, ...] = ("Please send a clearer copy.",)) -> list[str]:
        answer, fact = f"I have drafted a request about k-gas-1.pdf, a gas bill {K1}. {more}", stated("k-gas-1.pdf, a gas bill", ("doc:k1",))
        return [p.rule for p in ask_facts.problems([answer], [Claim.model_validate(fact)], RECORDS, FACTS, MARKER, drafts=drafts)]

    assert said("Choose the recipient and check the wording before you send it.") == []
    assert said("The meter was replaced in spring.")
    assert said("Choose the recipient before you send it, as the client is late.")
    assert said("Choose the recipient and check the wording before you send it.", drafts=())


def test_a_setting_and_a_quote_are_kept_as_the_lookup_gives_them(monkeypatch: pytest.MonkeyPatch) -> None:
    async def lookup(*_: Any) -> dict[str, Any]:
        return {"total_co2e_t": ask_tools.tonnes(5.236), "tolerance_pct": 5.0, "items": [{"ref": "doc:wb", "quote": "Left out."}]}

    class Db:
        async def __aenter__(self) -> None: ...
        async def __aexit__(self, *_: Any) -> None: ...

    monkeypatch.setitem(ask_tools.TOOLS, "get_engagement", lookup)
    held, ctx = Evidence(), cast(Any, SimpleNamespace(db=Db))
    asyncio.run(ask_tools.look(ctx, ToolCall(tool="get_engagement", arguments=ToolArgs()), held))
    assert held.settings == {"5.0"} and held.quotes == {("doc:wb", "Left out.")}

    def said(answer: str) -> bool:
        problems = check_answer(Step.model_validate({"answer": answer}), held, RECORDS, looked_up=True)[1]
        return "number_in_no_lookup" not in [p.rule for p in problems]

    assert said("The tolerance is 5.0%.") and said("The tolerance is 5%.") and said("It is 5 t CO2e.")
    assert not said("It is 5.0 t CO2e.")  # 5.236 shown as 5 is never written 5.0
    assert not said("The tolerance is 15.0%.")


def test_what_a_worked_figure_lacks_is_kept_with_it() -> None:
    figures = {"calc:worked:1|result": Figure(Decimal(5), "t CO2e", "Sum", ("inputs open",)), "calc:worked:2|result": Figure(Decimal(5), "t CO2e", "Sum")}
    assert [("inputs open", "yes") in f.tags for f in ask_claims.facts_of_figures(figures)] == [True, False]
