"""A sentence says what it covers and what it leaves out. Made-up documents in every state, thousands of them at random:
whatever a list, a count, a sum or a comparison is of, no document that belongs or may belong there goes unsaid."""

from __future__ import annotations

import random
import re
from dataclasses import replace
from decimal import Decimal

import pytest

from backend.app.services import ask_records, ask_sentences, ask_tools, ask_words
from backend.app.services.ask_records import DocState, Gap, Overlap, Records, Value
from backend.app.services.ask_sustentra import Evidence, Figure, Ref
from backend.tests.services.ask_states import SITES, TAGS, YEAR, doc, made, omissions, show, told, value

OUT = "not on a calculation line"


def at_random(rng: random.Random) -> Records:
    """Up to eleven documents: two meters in one month, files read in part, rejected values beside accepted ones, and bills filed
    at another facility than they name among them."""

    out: dict[str, DocState] = {}
    overlaps: list[Overlap] = []
    for n in range(rng.randint(1, 9)):
        name = f"file-{n}.pdf"
        if rng.random() < 0.12:
            out[name] = DocState(name, read=rng.choice(("halted", "not_read")))
            continue
        values = []
        for _ in range(rng.choice((1, 1, 1, 2))):
            first, site = rng.choice((0, *range(1, 13))), rng.choice((*SITES, SITES[0], ""))
            values.append(value(rng.randint(1, 900), first, site, rng.choice(("electricity", "electricity", "natural gas", "")),
                                "kWh", rng.random() < 0.7, min(12, first + 1) if first and rng.random() < 0.2 else 0,
                                named=rng.choice((*(x for x in SITES if x != site), "Nowhere")) if site and rng.random() < 0.2 else ""))
        if rng.random() < 0.1:
            values = [replace(v, counted=False, left=OUT) for v in values]
        gone = 0.15 if len(values) == 1 else 0.3
        values = [replace(v, accepted=False, counted=False, left="", rejected=True) if rng.random() < gone else v for v in values]
        out[name] = doc(name, *values, aside=rng.random() < 0.15, by_client=rng.random() < 0.3, read="partly_read" if rng.random() < 0.15 else "")
    for name, held in list(out.items()):
        if held.values and len(held.values[0].months) == 1 and rng.random() < 0.3:  # a second meter for the same month
            other = f"second-{name}"
            out[other] = doc(other, replace(held.values[0], number=Decimal(rng.randint(1, 900)), named=""), flagged=True)
            out[name] = replace(held, flagged=True)
            overlaps.append(Overlap((f"doc:{name}", f"doc:{other}"), held.values[0].site, held.values[0].months, rng.choice(("meter", "account", "")), frozenset({name, other})))
    return made(overlaps=tuple(overlaps), **out)


@pytest.mark.parametrize("seed", range(6))
def test_no_document_that_belongs_or_may_belong_goes_unsaid(seed: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ask_sentences, "MAX_NAMED", 99)  # each one named, so that it can be looked for
    rng, seen = random.Random(seed), 0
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
            seen += 1
            text, apart = told(said), {name for name, _ in said.apart}
            lines = {line.split(": ")[0]: line for line in text.split("\n") if ": " in line}
            figure = how in ("sum", "highest", "lowest") and not text.startswith(("There", "None", "The one"))
            for name, held in ((d.name, d) for d in records.documents.values()):
                fit = [v for v in ((*held.values, *held.dropped) or (Value(None),))]
                verdicts = [ask_records.fits(v, held, site, fuel, months) for v in fit]
                why = (how, text, held)
                if None in verdicts:
                    assert name in apart, why
                # a bill that names this facility and is filed at another is told of
                if site and not any(verdicts) and any(v.named == site and ask_records.fits(replace(v, site=site), held, site, fuel, months) for v in fit):
                    assert name in lines.get("The bill names “Birch ’Old’ Mill”, but a reviewer filed it elsewhere" if site == SITES[1] else
                                             f"The bill names “{site}”, but a reviewer filed it elsewhere", ""), why
                if True not in verdicts or state in ("set_aside", "rejected"):
                    continue
                member = ask_records.document_is(held, state, YEAR) if state else True
                named = f"“{name}”" in text
                used = [v for v, yes in zip(fit, verdicts, strict=True) if yes and not v.rejected and not v.left and not held.aside and (not months or v.months <= months)]
                if how == "list" and not state:
                    assert named, why
                elif how == "count" and (held.aside or held.refused):
                    assert named, why
                elif figure and not (used and member):  # in no figure, so named with the reason
                    assert named, why
                if how != "list" and held.rejected and not held.refused and (how == "count" or used and member):
                    assert named, why
                if how != "list" and held.read == "partly_read" and (how == "count" or used and member):
                    assert name in lines.get("Only partly read", "") + lines.get("Could change this answer", ""), why
                single = how in ("count", "sum") or any(len(v.months) == 1 for v in used)
                if site and any(v.named for v in (*held.values, *held.dropped)) and single and (how == "count" or figure and used and member):
                    assert name in lines.get("Filed by a reviewer, though the bill names another facility", ""), why
                if how == "sum" and not month and any(not v.months for v in used) and member:
                    assert name in lines.get("Added with no dates given", ""), why
                if how == "sum" and not site and any(not v.site for v in used) and member:
                    assert name in lines.get("Added with no facility known", ""), why
            if how == "sum" and not state:
                every = [v for d in records.documents.values() if not d.aside for v in d.values
                         if not v.left and ask_records.fits(v, d, site, fuel, months) is True and (not months or v.months <= months)]
                for word, accepted in (("accepted", True), ("not accepted yet", False)):
                    total = sum(int(v.number or 0) for v in every if v.accepted is accepted)
                    assert (f"{total:,} kWh {word}" in text or f"gives {total:,} kWh." in text) is bool(total), (text, every)
                if site and "No usable bill" in text or site and every:
                    held_ = [v for d in records.documents.values() if not d.aside for v in d.values if ask_records.fits(v, d, site, fuel, months)]
                    lack = (months or YEAR) - {m for v in held_ for m in v.months}
                    line = f"No usable bill for {ask_words.stretch(lack, 'or')}."
                    assert (line in text) if lack else "No usable bill" not in text, (text, lack)
            if how in ("highest", "lowest") and figure and not state and not text.startswith("No "):
                _the_month_is_right(how, text, records, site, fuel, months)
            if figure and not state and not month:
                both = [o for o in records.overlaps if all(any(
                    ask_records.fits(v, records.documents[r], site, fuel, months) and not v.left for v in records.documents[r].values) and not records.documents[r].aside for r in o.documents)]
                assert all(("check they are separate" if o.what else "may count the same days twice") in text for o in both), text
    assert seen > 1000


def _the_month_is_right(how: str, text: str, records: Records, site: str, fuel: str, months: frozenset[str]) -> None:
    """Worked out again from the documents: the sum of a facility's month is compared, and what could make another month the
    answer stands before it."""

    totals: dict[tuple[str, str], int] = {}
    for d in records.documents.values():
        for v in () if d.aside else d.values:
            if len(v.months) == 1 and not v.left and ask_records.fits(v, d, site, fuel, months):
                totals[v.site, *v.months] = totals.get((v.site, *v.months), 0) + int(v.number or 0)  # type: ignore[index]
    best = (max if how == "highest" else min)(totals.values())
    line = next(x for x in text.split("\n") if re.match(r"(Highest|Lowest) month|Only one month", x))
    assert re.findall(r" ([\d,]+) kWh", line) == [f"{best:,}"] * list(totals.values()).count(best), (text, totals)
    first = text.split(line)[0]
    for d in records.documents.values():
        for v in () if d.aside else d.dropped:
            if ask_records.fits(v, d, site, fuel, months):
                assert f"“{d.name}”" in first, (text, d)
        for v in () if d.aside else d.values:
            if not v.left and len(v.months) != 1 and ask_records.fits(v, d, site, fuel, months) and how == "highest" and int(v.number or 0) >= best:
                assert f"“{d.name}”" in first, (text, d)


def test_units_of_one_kind_are_converted_before_they_are_added_or_compared() -> None:
    records = made(a=doc("a.pdf", value(1200, 1)), b=doc("b.pdf", value(1.5, 2, unit="MWh")), c=doc("c.pdf", value(900, 3)))
    assert told(show(records, "sum", fuel="electricity", facility=SITES[0])).startswith(
        "3,600 kWh accepted, from all 3 electricity documents for “Alder Wharf”.\nConverted: “b.pdf”.\n")
    assert "Highest month: February 2025 at “Alder Wharf”, 1,500 kWh (“b.pdf”)." in told(show(records, "highest", fuel="electricity"))  # not the largest number


TWO = made(overlaps=(Overlap(("doc:a", "doc:b"), SITES[0], frozenset({"2025-06"}), "meter", frozenset({"m1", "m2"})),),
           a=doc("meter-1.pdf", value(5000, 6), flagged=True), b=doc("meter-2.pdf", value(6200, 6), flagged=True), c=doc("july.pdf", value(6400, 7)))


def test_two_meters_of_one_month_are_added_and_the_flag_is_said_beside_it() -> None:
    assert told(show(TWO, "sum", fuel="electricity", facility=SITES[0], month="2025-06")) == (
        "11,200 kWh accepted, from both electricity documents for “Alder Wharf”, June 2025.\nTwo meters cover June 2025; check they are separate.")
    highest = told(show(TWO, "highest", fuel="electricity", facility=SITES[0], month="2025-06..2025-07"))
    assert highest == ("Two meters cover June 2025; check they are separate.\nHighest month: June 2025, 11,200 kWh (“meter-1.pdf” and “meter-2.pdf”).")
    same = replace(TWO, overlaps=(replace(TWO.overlaps[0], what=""),))
    assert "“meter-1.pdf” and “meter-2.pdf” may count the same days twice; check them." in told(show(same, "sum", fuel="electricity", facility=SITES[0]))


@pytest.mark.parametrize(("month", "extra", "before"), [
    ("lowest", value(10, 0), "“x.pdf” (no dates given)"),
    ("highest", value(12000, 2, last=3), "“x.pdf” (February and March 2025 together, covers more than one month)"),
    ("highest", value(1, 8, rejected=True), "“x.pdf” (August 2025, rejected)"),
    ("highest", value(7000, 0), "“x.pdf” (no dates given)")])
def test_what_could_make_another_month_the_answer_is_said_first(month: str, extra: Value, before: str) -> None:
    text = told(show(replace(TWO, overlaps=(), documents={**TWO.documents, "doc:x": doc("x.pdf", extra)}), month, fuel="electricity", facility=SITES[0]))
    assert text.startswith(f"Could change this answer: {before}.\n{month.capitalize()} month: "), text


def test_what_cannot_change_the_highest_month_is_only_left_out() -> None:
    text = told(show(replace(TWO, overlaps=(), documents={**TWO.documents, "doc:x": doc("x.pdf", value(40, 2, last=3))}), "highest", fuel="electricity", facility=SITES[0]))
    assert text.startswith("Highest month: June 2025, 11,200 kWh") and "\nLeft out: “x.pdf” (40 kWh, February and March 2025 together; covers more than one month)." in text, text


def test_a_bill_verification_does_not_count_is_left_out_with_its_reason() -> None:
    records = made(a=doc("a.pdf", value(100, 1)), b=doc("b.pdf", replace(value(70, 2), counted=False, left=OUT)))
    assert told(show(records, "sum", fuel="electricity", facility=SITES[0], month="2025-01..2025-02")) == (
        "100 kWh accepted, from 1 of 2 electricity documents for “Alder Wharf”, January and February 2025.\n"
        "Left out: “b.pdf” (70 kWh, February 2025; not on a calculation line).")


def test_rejected_values_in_an_accepted_file_are_said() -> None:
    records = made(a=doc("a.pdf", value(100, 1)), b=doc("b.pdf", value(70, 2), value(80, 3, rejected=True)))
    assert told(show(records, "count", state="accepted")) == "Both documents are accepted, except rejected values in “b.pdf”."
    assert "It is accepted, except 1 rejected value (80 kWh of electricity for “Alder Wharf”, March 2025), and it counts toward the totals." in told(show(records, "record", "doc:b"))
    assert "With rejected values: “b.pdf” (80 kWh, March 2025)." in told(show(records, "sum", fuel="electricity", facility=SITES[0]))


def test_a_bill_filed_by_hand_says_where_it_is_and_what_it_names() -> None:
    records = made(a=doc("a.pdf", value(100, 1, named=SITES[1])), b=doc("b.pdf", value(70, 2)))
    assert told(show(records, "record", "doc:a")).endswith("\nA reviewer filed it at “Alder Wharf”. The bill names “Birch ’Old’ Mill”.")
    assert "Filed by a reviewer, though the bill names another facility: “a.pdf” (“Birch ’Old’ Mill”)." in told(show(records, "count", facility=SITES[0]))
    assert "The bill names “Birch ’Old’ Mill”, but a reviewer filed it elsewhere: “a.pdf” (“Alder Wharf”)." in told(show(records, "count", facility=SITES[1]))


def test_what_is_open_has_the_rejected_bills_and_not_the_ones_set_aside() -> None:
    gone = doc("gone.pdf", value(100, 1, rejected=True))
    assert told(show(made(a=gone), "open", "calc:summary")).endswith("- 1 document has rejected values: “gone.pdf”.")
    assert told(show(made(a=replace(gone, aside=True), b=doc("b.pdf", value(70, 2))), "open", "calc:summary")) == (
        "Nothing is open. Checked: documents, Verification, missing months, requests and exclusions.")


def test_answers_that_leave_something_out_are_there_for_the_second_reading() -> None:
    found = omissions()
    assert len(found) >= 20 and {o.fault for o in found} == {1, 2, 3, 4, 5, 6}
    beside = [o.said for o in found[:18] if o.said.known or o.said.apart]
    assert len(beside) == 18  # the reader is handed what the text does not say
    assert not any(word in told(o.said) for o in found[:18] for word in ("check they are", "Only partly read", "ejected value", "reviewer", "Could change"))


def test_a_month_whose_bill_waits_for_review_is_not_said_to_be_without_one() -> None:
    records = made(a=doc("may.pdf", value(1200, 5)), b=doc("june.pdf", value(800, 6, accepted=False)))
    text = told(show(records, "sum", fuel="electricity", facility=SITES[0], month="2025-05..2025-06", state="accepted"))
    assert "“june.pdf” (800 kWh, June 2025; not accepted yet)" in text and "No usable bill" not in text


def test_a_sum_without_months_names_the_undated_bills_and_the_missing_months() -> None:
    records = made(a=doc("may.pdf", value(1200, 5)), b=doc("loose.pdf", value(800, 0)))
    text = told(show(records, "sum", fuel="electricity", facility=SITES[0]))
    assert text == ("2,000 kWh accepted, from both electricity documents for “Alder Wharf”.\nAdded with no dates given: “loose.pdf”.\n"
                    "No usable bill for January to April or June to December 2025.")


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
