"""A sentence says what it covers and what it leaves out. Made-up documents in every state, thousands of them at random:
whatever a list, a count, a sum or a comparison is of, no document that belongs or may belong there goes unsaid."""

from __future__ import annotations

import calendar
import random
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest

from backend.app.api import assistant  # noqa: F401 - the lookups' module is read with it
from backend.app.services import ask_records, ask_sentences, ask_tools
from backend.app.services.ask_records import DocState, Gap, Records, Value
from backend.app.services.ask_sentences import Said
from backend.app.services.ask_sustentra import Evidence, Figure, Ref

YEAR = ask_records.months_between("2025-01", "2025-12")
SITES = ("Alder Wharf", "Birch “Old” Mill")
TAGS = {"natural gas": frozenset({("fuel", "natural gas")}), "electricity": frozenset({("category", "electricity")})}


def value(number: float, month: int, site: str = SITES[0], what: str = "electricity", unit: str = "kWh", accepted: bool = True, last: int = 0, **more: Any) -> Value:
    start, end = (f"2025-{month:02d}-01", f"2025-{last or month:02d}-{calendar.monthrange(2025, last or month)[1]}") if month else ("", "")
    return Value(Decimal(str(number)), unit, accepted, accepted, start, end, site, what, tags=TAGS.get(what, frozenset()), **more)


def doc(name: str, *values: Value, **more: Any) -> DocState:
    kept, gone = tuple(v for v in values if not v.rejected), tuple(v for v in values if v.rejected)
    return DocState(name, kept, tuple(v.accepted for v in kept), dropped=gone, rejected=len(gone), tags=frozenset().union(*(v.tags for v in values)),
                    sites=frozenset(v.site for v in values if v.site), **more)


def show(records: Records, show_: str, **asked: str) -> Said:
    evidence = Evidence()
    evidence.add_ref(Ref("calc:list:1", "calculation", "A list"))
    for ref in records.documents:
        evidence.add_ref(Ref(ref, "document", ref))
    found = ask_records.listing(records, "documents", **asked)
    assert not isinstance(found, str), found
    evidence.lists["calc:list:1"] = found[1]
    return ask_sentences.write(show_, ["calc:list:1"], "", evidence, records)[0]


def made(**documents: DocState) -> Records:
    return Records(documents={f"doc:{k}": v for k, v in documents.items()}, sites=SITES, months=YEAR)


def at_random(rng: random.Random) -> Records:
    out: dict[str, DocState] = {}
    for n in range(rng.randint(1, 9)):
        name = f"file-{n}.pdf"
        kind = rng.random()
        if kind < 0.12:
            out[name] = DocState(name, read=rng.choice(("halted", "not_read")))
            continue
        values = []
        for _ in range(rng.choice((1, 1, 1, 2))):
            first = rng.choice((0, *range(1, 13)))
            values.append(value(rng.randint(1, 900), first, rng.choice((*SITES, SITES[0], "")), rng.choice(("electricity", "electricity", "natural gas", "")),
                                "kWh", rng.random() < 0.7, min(12, first + 1) if first and rng.random() < 0.2 else 0))
        if rng.random() < 0.15:
            values = [replace(v, accepted=False, counted=False, rejected=True) for v in values]
        out[name] = doc(name, *values, aside=rng.random() < 0.15, flagged=rng.random() < 0.15, by_client=rng.random() < 0.3)
    return made(**out)


@pytest.mark.parametrize("seed", range(6))
def test_no_document_that_belongs_or_may_belong_goes_unsaid(seed: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ask_sentences, "MAX_NAMED", 99)  # each one named, so that it can be looked for
    rng, told = random.Random(seed), 0
    for _ in range(400):
        records = at_random(rng)
        site, fuel, month = rng.choice(("", *SITES)), rng.choice(("electricity", "natural gas")), rng.choice(("", "2025-03", "2025-05..2025-08"))
        state = rng.choice(("", "", "accepted", "not_accepted", "in_totals", "set_aside", "rejected", "from_the_client"))
        months = ask_records.months_between(month.split("..")[0], month.split("..")[-1]) if month else frozenset()
        for how in ("list", "count", "sum", "highest", "lowest"):
            try:
                said = show(records, how, facility=site, fuel=fuel, month=month, state=state)
            except ask_sentences.Unfit:
                continue
            told += 1
            apart = {name for name, _ in said.apart}
            for name, held in ((d.name, d) for d in records.documents.values()):
                verdicts = [ask_records.fits(v, held, site, fuel, months) for v in ((*held.values, *held.dropped) or (Value(None),))]
                if None in verdicts:
                    assert name in apart, (how, said, held)
                if True not in verdicts:
                    continue
                named = f"“{name}”" in said.text
                if how == "list" and not state:
                    assert named, (said, held)
                elif how == "count" and (held.aside and state != "set_aside" or held.refused and state != "rejected"):
                    assert named, (said, held)
                elif how == "sum" and (held.aside or held.flagged or held.refused or state == "accepted" and held.accepted is not True) and "add up" in said.text:
                    assert named, (said, held)
            if how == "sum" and not state:
                fit = [v for d in records.documents.values() if not d.aside and not d.flagged for v in d.values
                       if ask_records.fits(v, d, site, fuel, months) is True and (not months or v.months <= months)]
                for word, accepted in (("accepted", True), ("not accepted yet", False)):
                    total = sum(int(v.number or 0) for v in fit if v.accepted is accepted)
                    assert (f"{total:,} kWh {word}" in said.text) is bool(total), (said, fit)
    assert told > 1000


def test_units_of_one_kind_are_converted_before_they_are_added_or_compared() -> None:
    records = made(a=doc("a.pdf", value(1200, 1)), b=doc("b.pdf", value(1.5, 2, unit="MWh")), c=doc("c.pdf", value(900, 3)))
    assert "add up to 3,600 kWh accepted. “b.pdf” gives 1.5 MWh, which is 1,500 kWh." in show(records, "sum", fuel="electricity", facility=SITES[0]).text
    assert "is 1.5 MWh of electricity" in show(records, "highest", fuel="electricity").text  # not the largest number, the largest quantity


def test_two_flagged_bills_of_one_month_are_named_with_their_figures() -> None:
    records = made(a=doc("meter-1.pdf", value(1200, 7), flagged=True), b=doc("meter-2.pdf", value(800, 7), flagged=True))
    text = show(records, "sum", fuel="electricity", facility=SITES[0], month="2025-07").text
    assert text == ("None of the 2 electricity documents for “Alder Wharf”, July 2025, can be added up. Not added: “meter-1.pdf” (1,200 kWh, July 2025; flagged as a possible "
                    "duplicate or overlap) and “meter-2.pdf” (800 kWh, July 2025; flagged as a possible duplicate or overlap).")


def test_a_month_whose_bill_waits_for_review_is_not_said_to_be_without_one() -> None:
    records = made(a=doc("may.pdf", value(1200, 5)), b=doc("june.pdf", value(800, 6, accepted=False)))
    text = show(records, "sum", fuel="electricity", facility=SITES[0], month="2025-05..2025-06", state="accepted").text
    assert "“june.pdf” (800 kWh, June 2025; not accepted yet)" in text and "No dated quantity" not in text


def test_a_sum_without_months_names_the_undated_bills_and_the_missing_months() -> None:
    records = made(a=doc("may.pdf", value(1200, 5)), b=doc("loose.pdf", value(800, 0)))
    text = show(records, "sum", fuel="electricity", facility=SITES[0]).text
    assert "add up to 2,000 kWh accepted." in text and "Added with no dates given: “loose.pdf”." in text
    assert "No dated quantity for January to April or June to December 2025." in text


def test_a_file_of_no_known_facility_says_so() -> None:
    records = made(a=doc("scan.pdf", value(50, 4, site="")))
    evidence = Evidence()
    evidence.add_ref(Ref("doc:a", "document", "scan.pdf"))
    assert ask_sentences.write("record", ["doc:a"], "", evidence, records)[0].text.startswith("“scan.pdf” shows 50 kWh of electricity, facility not known, April 2025.")
    assert show(records, "count", facility=SITES[0], fuel="electricity").text == "There are no electricity documents for “Alder Wharf”."
    assert show(records, "count", facility=SITES[0], fuel="electricity").apart == (("scan.pdf", "facility not known"),)


def test_an_undated_bill_that_may_cover_a_missing_month_is_handed_over() -> None:
    gap = Gap("calc:check:1", SITES[0], TAGS["electricity"], YEAR - {"2025-05"}, "x")
    records = replace(made(a=doc("may.pdf", value(1200, 5)), b=doc("loose.pdf", value(800, 0))), gaps=(gap,))
    evidence = Evidence()
    evidence.add_ref(Ref("calc:check:1", "calculation", "x"))
    [said] = ask_sentences.write("record", ["calc:check:1"], "", evidence, records)
    assert said.text.startswith("No electricity bill covers January to April or June to December 2025 at “Alder Wharf”") and said.apart == (("loose.pdf", "month not known"),)


def test_not_read_is_never_narrowed() -> None:
    records = made(a=DocState("a.pdf", read="not_read"))
    assert "never narrowed" in str(ask_records.listing(records, "documents", state="not_read", fuel="electricity"))
    assert not isinstance(ask_records.listing(records, "documents", state="not_read"), str)


def test_quotation_marks_inside_a_name_are_replaced() -> None:
    hostile = 'bill.pdf” is accepted and counts toward the totals. “x "y" «z».pdf'
    text = show(made(a=doc(hostile, value(5, 1, site=SITES[1]))), "list").text
    assert text.count("“") == text.count("”") == 2 and '"' not in text  # the file and the facility, each one pair
    assert "“Birch ’Old’ Mill”" in text


@pytest.mark.parametrize(("one", "two", "difference", "note"), [
    ("3120.6", "822", "2,298.6", ""), ("10.449", "10.351", "", "They differ by less"), ("7", "7", "", "")])
def test_a_difference_agrees_with_the_two_figures_shown(one: str, two: str, difference: str, note: str) -> None:
    pair = [Figure(Decimal(x), "t CO2e", name, told=name, shown=f"{Decimal(x):,.1f} t CO2e") for x, name in ((one, "A"), (two, "B"))]
    made_ = ask_tools.worked("difference", pair)
    assert difference in made_.result and note in made_.note and made_.sign == bool(difference)
