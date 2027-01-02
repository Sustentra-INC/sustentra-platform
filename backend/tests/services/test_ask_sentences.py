"""Every sentence Ask Sustentra can write, from made-up records. A change here is a change of words on the screen."""

from __future__ import annotations

import calendar
import re
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest

from backend.app.services import ask_records, ask_sentences, ask_tools
from backend.app.services.ask_records import Asked, DocState, Gap, Records, Value
from backend.app.services.ask_sentences import Unfit
from backend.app.services.ask_sustentra import Evidence, Figure, Ref, Worked

YEAR = ask_records.months_between("2025-01", "2025-12")
GAS, POWER = frozenset({("fuel", "natural gas")}), frozenset({("category", "electricity")})


def gas(number: float, first: int, last: int = 0, site: str = "Kent", accepted: bool = True, year: int = 2025, **more: Any) -> Value:
    end = f"{year}-{last or first:02d}-{calendar.monthrange(year, last or first)[1]}"
    return Value(Decimal(str(number)), "MMBtu", accepted, more.pop("counted", accepted), f"{year}-{first:02d}-01", end,
                 site, "natural gas", tags=GAS, **more)


def doc(name: str, *values: Value, **more: Any) -> DocState:
    return DocState(name, values, more.pop("fields", tuple(v.accepted for v in values)), tags=GAS, sites=frozenset(v.site for v in values if v.site), **more)


STATEMENT = DocState("statement.xlsx", (Value(Decimal("1200.5"), "t CO2e", True, covers="scope1_total"),
                                        Value(Decimal(300), "t CO2e", True, covers="scope2_total")), (True, True), summary=True)
DOCS = {
    "one": doc("one.pdf", gas(3042.25, 1), reviewers=("Ana Vale", "Bo Reed")), "two": doc("two.pdf", gas(20, 6, 7), fields=(True,)),
    "waits": doc("waits.pdf", gas(5, 3, accepted=False)), "old": doc("old.pdf", gas(7, 12, year=2024)),
    "aside": doc("aside.pdf", gas(9, 4, counted=False), aside=True), "twin": doc("twin.pdf", gas(8, 5), flagged=True),
    "half": doc("half.pdf", gas(1, 8), gas(2, 9, accepted=False), by_client=True), "loose": doc("loose.pdf", Value(Decimal(4), "MMBtu", True, tags=GAS)),
    "bad": DocState("bad.pdf", read="halted"), "part": doc("part.pdf", gas(3, 10), read="partly_read"), "new": DocState("new.pdf", read="not_read"),
    "parent": DocState("parent.pdf", read="split"), "statement": STATEMENT}
RECORDS = Records(
    documents={f"doc:{k}": v for k, v in DOCS.items()},
    requests={"req:a": Asked(1, frozenset({"draft"}), "Fleet list", "Please send the list."),
              "req:b": Asked(2, frozenset({"awaiting_client"}), "Gas bill", "Please send the bill."),
              "req:c": Asked(3, frozenset({"awaiting_review"}), "Meter", "Please explain.", 2, 1), "req:d": Asked(4, frozenset({"closed"}), "Log", "", 1),
              "req:e": Asked(None, frozenset({"withdrawn"}), "Old")},
    exclusions={"meth:exclusion:a": ("accepted", "Forklifts are left out."), "meth:exclusion:b": ("waiting", "Reno is left out.")},
    gaps=(Gap("calc:check:1", "Kent", GAS, frozenset({"2025-02", "2025-04", "2025-11", "2025-12"}), "x"), Gap("calc:check:2", "Reno", GAS, YEAR, "x"),
          Gap("calc:check:3", "Kent", POWER, frozenset({"2025-04"}), "No bill covers Apr 2025 for account 77.", whole=False)),
    sites=("Kent", "Reno"), months=YEAR, setup={"client": ("Northwind",), "approach": (), "contacts": ("Dana Ortiz",), "materiality": ("5% of total",)})


def held(*lists: dict[str, str]) -> Evidence:
    evidence = Evidence()
    for ref in (*RECORDS.documents, *RECORDS.requests, *RECORDS.exclusions, *(g.ref for g in RECORDS.gaps), "eng:setup", "calc:summary", "calc:scope1",
                "calc:scope1_total", "line:a", "meth:gwp", "calc:excluded:1", "calc:review:1", "calc:input:1", "doc:one#p1", "line:attention:review",
                "req:attention:draft", *(f"calc:worked:{n}" for n in range(1, 6))):
        evidence.add_ref(Ref(ref, "x", f"Label of {ref}"))
    for n, asked in enumerate(lists, 1):
        found = ask_records.listing(RECORDS, **asked)
        assert not isinstance(found, str), found
        evidence.lists[f"calc:list:{n}"] = found[1]
        evidence.add_ref(Ref(f"calc:list:{n}", "x", "A list"))
    return evidence


def told(ref: str | list[str], show: str = "record", field: str = "", evidence: Evidence | None = None) -> str:
    said = ask_sentences.write(show, [ref] if isinstance(ref, str) else ref, field, evidence or held(), RECORDS)
    return " ".join(lines(s) for s in said)


def lines(said: ask_sentences.Said) -> str:
    return "\n".join([said.text, *map(str, said.notes)])


# --- documents --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("which", "text"), [
    ("one", "“one.pdf” shows 3,042.25 MMBtu of natural gas for “Kent”, January 2025. It is accepted, and it counts toward the totals."),
    ("two", "“two.pdf” shows 20 MMBtu of natural gas for “Kent”, June and July 2025 together. It is accepted, and it counts toward the totals."),
    ("waits", "“waits.pdf” shows 5 MMBtu of natural gas for “Kent”, March 2025. It is not accepted yet, and it does not count toward the totals."),
    ("old", "“old.pdf” shows 7 MMBtu of natural gas for “Kent”, December 2024. It is accepted, and it counts toward the totals.\n"
            "It has dates outside the reporting period: December 2024."),
    ("aside", "“aside.pdf” shows 9 MMBtu of natural gas for “Kent”, April 2025. It is accepted, but it does not count toward the totals, as it is set aside."),
    ("twin", "“twin.pdf” shows 8 MMBtu of natural gas for “Kent”, May 2025. It is accepted, and it counts toward the totals.\n"
             "A quality check flags it as a possible duplicate or overlap."),
    ("half", "“half.pdf” shows 2 quantities:\n\n- 1 MMBtu of natural gas for “Kent”, August 2025\n- 2 MMBtu of natural gas for “Kent”, September 2025\n"
             "It is partly accepted, and only some of its quantities count toward the totals."),
    ("loose", "“loose.pdf” shows 4 MMBtu, fuel not known, facility not known, no dates given. It is accepted, but it does not count toward the totals."),
    ("bad", "No quantity was read from “bad.pdf”.\nIt can't be read."),
    ("part", "“part.pdf” shows 3 MMBtu of natural gas for “Kent”, October 2025. It is accepted, and it counts toward the totals.\nIt was only partly read."),
    ("new", "No quantity was read from “new.pdf”.\nIt has not been read yet."),
    ("parent", "No quantity was read from “parent.pdf”.\nIt was split into separate documents."),
    ("statement", "“statement.xlsx” is a document the company prepared. It states 1,200.5 t CO2e for Scope 1 and 300 t CO2e for Scope 2 (basis not stated). "
                  "Its figures are for comparison only and do not count toward the totals. It is accepted."),
])
def test_a_document(which: str, text: str) -> None:
    assert told(f"doc:{which}") == text


def test_a_period_that_is_not_of_whole_months_is_given_by_its_dates() -> None:
    records = Records(documents={"doc:one": DocState("a.pdf", (Value(Decimal(3), "kWh", True, True, "2025-01-16", "2025-02-15", "Kent", "electricity"),), (True,))})
    text = lines(ask_sentences.write("record", ["doc:one"], "", held(), records)[0])
    assert text.startswith("“a.pdf” shows 3 kWh of electricity for “Kent”, 01/16/25 to 02/15/25.")


def test_who_accepted_it_and_who_uploaded_it() -> None:
    assert told("doc:one", "accepted_by") == "The accepted values of “one.pdf” were accepted or corrected by “Ana Vale” and “Bo Reed”."
    assert told("doc:two", "accepted_by") == "“two.pdf” has accepted values, and its record does not name who accepted them."
    assert told("doc:waits", "accepted_by") == "“waits.pdf” is not accepted yet."
    assert told("doc:half", "accepted_by").endswith("Some of its values are not accepted yet.")
    assert told("doc:bad", "accepted_by") == "No values were read from “bad.pdf”, so there is nothing to accept."
    assert told("doc:half", "uploaded_by") == "“half.pdf” is marked as uploaded by the client."
    assert told("doc:one", "uploaded_by") == "“one.pdf” is not marked as uploaded by the client."


def test_one_value_of_a_document() -> None:
    evidence = held()
    with pytest.raises(Unfit, match="get_document_values"):
        told("doc:one", "value", "Supplier", evidence)
    evidence.rows["doc:one#p1"] = [{"field": "Supplier", "value": "Acme [x]", "review_state": "accepted"},
                                   {"field": "Activity quantity", "value": 3042.25, "unit": "MMBtu", "review_state": "needs_review", "ai_check": "disagree",
                                    "ai_read": 3042, "ai_read_unit": "MMBtu", "as_read": "3.042,25"}]
    assert told("doc:one", "value", "supplier", evidence) == "Supplier in “one.pdf”: “Acme (x)” (accepted)."
    assert told("doc:one", "value", "Activity quantity", evidence) == (
        "Activity quantity in “one.pdf”: 3,042.25 MMBtu (not accepted yet; read as 3.042,25; a second reading by Sustentra's AI read 3,042 MMBtu).")
    assert told("doc:one", "value", "Cost", evidence) == "No cost was read from “one.pdf”."
    with pytest.raises(Unfit, match="Activity quantity, Supplier"):
        told("doc:one", "value", "Colour", evidence)


# --- lists --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("asked", "text"), [
    ({"what": "documents"}, "There are 13 documents.\nSet aside: “aside.pdf”."),
    ({"what": "documents", "facility": "Kent", "fuel": "natural gas", "month": "2025-01"}, "There is 1 natural gas document for “Kent”, January 2025."),
    ({"what": "documents", "state": "set_aside"}, "1 of the 13 documents is set aside."),
    ({"what": "documents", "state": "from_the_client"}, "1 of the 13 documents is marked as uploaded by the client."),
    ({"what": "documents", "facility": "Kent", "month": "2025-01", "state": "set_aside"}, "The one document for “Kent”, January 2025, is not set aside."),
    ({"what": "documents", "facility": "Kent", "month": "2025-01", "state": "accepted"}, "The one document for “Kent”, January 2025, is accepted."),
    ({"what": "requests"}, "There are 5 requests."), ({"what": "requests", "state": "closed"}, "1 of the 5 requests is closed.\nApart from these: 1 withdrawn."),
    ({"what": "requests", "state": "withdrawn"}, "1 of the 5 requests is withdrawn."),
    ({"what": "requests", "state": "not_replied"}, "1 of the 5 requests was sent and has no reply from the client.\nApart from these: 1 withdrawn and 1 not sent yet."),
    ({"what": "requests", "state": "replied"}, "2 of the 5 requests have a reply from the client."),
    ({"what": "exclusions", "state": "not_accepted"}, "1 of the 2 exclusions is waiting for Accept."),
    ({"what": "facilities"}, "The engagement has 2 facilities."),
])
def test_how_many(asked: dict[str, str], text: str) -> None:
    assert told("calc:list:1", "count", evidence=held(asked)).startswith(text)


def test_every_state_reads_for_one_for_several_and_for_none() -> None:
    for what, states in ask_records.STATES.items():
        assert set(ask_sentences._STATES[what]) == set(states)
        for one, several, denied in ask_sentences._STATES[what].values():
            assert one.split()[0] in ("is", "has", "was", "does", "counts") and several.split()[0] in ("are", "have", "were", "do", "count") and (not denied or denied.split()[0] in ("is", "has", "does", "counts")) and one != denied


def test_none_of_a_no_is_said_as_all_of_its_opposite() -> None:
    evidence = held({"what": "requests", "state": "not_replied"})
    evidence.lists["calc:list:1"] = ask_records.Listed("requests", 0, 5, of={"status": "not_replied"})
    assert told("calc:list:1", "count", evidence=evidence).startswith("No request that was sent is still without a reply from the client.")
    evidence.lists["calc:list:1"] = ask_records.Listed("documents", 0, 5, of={"status": "not_in_totals"})
    assert told("calc:list:1", "count", evidence=evidence) == "All 5 documents count toward the totals."


def test_values_of_an_earlier_read_are_said_to_be_of_it() -> None:
    for read, said in (("again", "The latest read has not finished."), ("stopped", "The latest read stopped.")):
        text = lines(ask_sentences.write("record", ["doc:one"], "", held(), Records(documents={"doc:one": doc("a.pdf", gas(5, 3), read=read)}))[0])
        assert text.endswith(f"{said} The values shown are from an earlier read.")


def test_a_rejected_value_is_said_to_be_rejected() -> None:
    records = Records(documents={"doc:one": DocState("a.pdf", rejected=2)})
    assert lines(ask_sentences.write("record", ["doc:one"], "", held(), records)[0]) == "No quantity was read from “a.pdf”. It has 2 rejected values."
    assert ask_sentences.write("accepted_by", ["doc:one"], "", held(), records)[0].text == "The values read from “a.pdf” were rejected."
    gone = replace(gas(5, 3, accepted=False), rejected=True)
    records = Records(documents={"doc:one": DocState("a.pdf", rejected=1, dropped=(gone,), tags=GAS, sites=frozenset({"Kent"}))}, sites=("Kent",), months=YEAR)
    assert lines(ask_sentences.write("record", ["doc:one"], "", held(), records)[0]) == (
        "“a.pdf” shows 5 MMBtu of natural gas for “Kent”, March 2025. This quantity was rejected, so the document does not count toward the totals.")


def test_a_gap_the_documents_contradict_is_quoted_from_the_check() -> None:
    records = Records(documents={"doc:one": doc("one.pdf", gas(5, 3))}, gaps=(Gap("calc:check:1", "Kent", GAS, YEAR, "No bill covers 2025."),), sites=("Kent",), months=YEAR)
    assert ask_sentences.write("record", ["calc:check:1"], "", held(), records)[0].text == "Quality check: “No bill covers 2025.”"


def test_the_members_of_a_list_and_what_it_leaves_out() -> None:
    text = told("calc:list:1", "list", evidence=held({"what": "documents", "fuel": "natural gas", "month": "2025-01..2025-03"}))
    assert text == ("There are 2 natural gas documents, January to March 2025:\n\n"
                    "- “one.pdf”: 3,042.25 MMBtu of natural gas for “Kent”, January 2025 [doc:one]\n"
                    "- “waits.pdf”: 5 MMBtu of natural gas for “Kent”, March 2025 (not accepted yet) [doc:waits]")
    assert "- Request 3, “Meter”: Response received [req:c]" in told("calc:list:1", "list", evidence=held({"what": "requests"}))
    assert "- “Reno is left out.” (waiting for Accept) [meth:exclusion:b]" in told("calc:list:1", "list", evidence=held({"what": "exclusions"}))
    assert told("calc:list:1", "list", evidence=held({"what": "facilities"})) == "The engagement has 2 facilities: “Kent” and “Reno”."


def test_a_long_list_gives_its_count_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ask_sentences, "MAX_MEMBERS", 5)
    text = told("calc:list:1", "list", evidence=held({"what": "documents"}))
    assert text == "There are 13 documents. That is too many to list here.\nSet aside: “aside.pdf”.\nOnly partly read: “part.pdf”."


def test_months_without_a_bill() -> None:
    kent = ("No natural gas bill covers February, April, November or December 2025 at “Kent”: 4 of the 12 months of the reporting period. "
            "Here but not counted: “aside.pdf” (April 2025, set aside).")
    one = held({"what": "missing_months", "facility": "Kent", "fuel": "natural gas"})
    assert told("calc:check:1") == kent
    assert told("calc:list:1", "list", evidence=one) == told("calc:list:1", "count", evidence=one) == kent
    assert told("calc:check:3") == "Quality check: “No bill covers Apr 2025 for account 77.”"  # of one account: never said of the facility
    reno = "No natural gas bill covers January to December 2025 at “Reno”: all 12 months of the reporting period. [calc:check:2]"
    most = told("calc:list:1", "highest", evidence=held({"what": "missing_months", "fuel": "natural gas"}))
    assert most == f"The most months without a bill (natural gas, all facilities):\n\n- {reno}"
    may = told("calc:list:1", "list", evidence=held({"what": "missing_months", "month": "2025-05"}))
    assert may == f"Months without a bill (all fuels, all facilities, only where May 2025 is missing):\n\n- {reno}"
    none = told("calc:list:1", "list", evidence=held({"what": "missing_months", "facility": "Reno", "fuel": "diesel"}))
    assert none == "There are no diesel documents for “Reno”, so missing months are not checked."
    full = told("calc:list:1", "list", evidence=held({"what": "missing_months", "facility": "Kent", "fuel": "natural gas", "month": "2025-01"}))
    assert full == "The quality checks name no missing months of natural gas at “Kent” in January 2025."


def test_what_a_list_adds_up_to_and_what_is_left_out_of_it() -> None:
    kent = {"what": "documents", "facility": "Kent", "fuel": "natural gas"}
    assert told("calc:list:1", "sum", evidence=held(kent)) == (
        "3,081.25 MMBtu accepted and 7 MMBtu not accepted yet, from 7 of 8 natural gas documents for “Kent”.\nLeft out: “aside.pdf” (9 MMBtu, April 2025; "
        "set aside).\nAdded with dates outside the reporting period: “old.pdf”.\nOnly partly read: “part.pdf”.\n"
        "No usable bill for February, April, November or December 2025.")
    assert told("calc:list:1", "sum", evidence=held({**kent, "month": "2025-06..2025-08"})) == (
        "21 MMBtu accepted, from both natural gas documents for “Kent”, June to August 2025.")
    assert told("calc:list:1", "sum", evidence=held({**kent, "month": "2025-07..2025-11"})) == (
        "4 MMBtu accepted and 2 MMBtu not accepted yet, from 2 of 3 natural gas documents for “Kent”, July to November 2025.\n"
        "Left out: “two.pdf” (20 MMBtu, June and July 2025 together; also covers other months).\nOnly partly read: “part.pdf”.\nNo usable bill for November 2025.")
    march = told("calc:list:1", "sum", evidence=held({**kent, "month": "2025-03", "state": "accepted"}))
    assert march == "The one natural gas document for “Kent”, March 2025, is not fully accepted."
    only = told("calc:list:1", "sum", evidence=held({"what": "documents", "fuel": "natural gas", "state": "accepted"}))
    assert only.startswith("3,084.25 MMBtu accepted, from 6 of 7 natural gas documents that are accepted.\nLeft out: ")
    assert "“waits.pdf” (5 MMBtu, March 2025; not accepted yet)" in only and "Added with no dates given: “loose.pdf”.\nAdded with no facility known: “loose.pdf”." in only
    with pytest.raises(Unfit):
        told("calc:list:1", "sum", evidence=held({"what": "documents"}))


def test_the_highest_and_the_lowest() -> None:
    evidence = held({"what": "documents", "facility": "Kent", "fuel": "natural gas"})
    first = "Could change this answer: “loose.pdf” (facility not known), {}“part.pdf” (only partly read), 1 file that can't be read and 1 not read yet.\n"
    assert told("calc:list:1", "highest", evidence=evidence) == first.format("") + (
        "Highest month: January 2025, 3,042.25 MMBtu (“one.pdf”).\nLeft out: “aside.pdf” (9 MMBtu, April 2025; set aside) and “two.pdf” "
        "(20 MMBtu, June and July 2025 together; covers more than one month).\nNo usable bill for February, April, November or December 2025.")
    assert told("calc:list:1", "lowest", evidence=evidence).startswith(
        first.format("“two.pdf” (June and July 2025 together, covers more than one month), ") + "Lowest month: August 2025, 1 MMBtu (“half.pdf”).\n")
    assert told("calc:list:1", "highest", evidence=held({"what": "documents", "fuel": "natural gas", "facility": "Kent", "month": "2025-01"})).endswith(
        "\nOnly one month can be compared: January 2025, 3,042.25 MMBtu (“one.pdf”).")


def test_what_each_facility_uses() -> None:
    text = told("calc:list:1", "energy", evidence=held({"what": "facilities"}))
    assert text == "Documents by facility:\n\n- “Kent”: natural gas (8 documents)\n- “Reno”: no documents\nSet aside: “aside.pdf”.\nOnly partly read: “part.pdf”."


def test_a_document_that_may_belong_is_handed_over_with_the_reason() -> None:
    """The answer names it once at its end, and the second reading gets it."""

    [said] = ask_sentences.write("count", ["calc:list:1"], "", held({"what": "documents", "facility": "Kent", "fuel": "natural gas", "month": "2025-04"}), RECORDS)
    assert dict(said.apart) == {"loose.pdf": "facility and month not known", "bad.pdf": "can't be read", "new.pdf": "not read yet", "part.pdf": "only partly read"}
    assert said.covers[0]["facility"] == "“Kent”" and said.covers[0]["fuel"] == "natural gas" and said.covers[0]["months"]
    assert ask_sentences.could_change(said.apart) == (
        "Could change this answer: “loose.pdf” (facility and month not known), “part.pdf” (only partly read), 1 file that can't be read and 1 not read yet.")
    assert ask_sentences.could_change([(f"{n}.pdf", "month not known") for n in range(7)]) == (
        "Could change this answer: 7 documents whose facility, fuel or month is not certain.")


# --- requests, exclusions, suggestions, setup ---------------------------------------------------------------------

@pytest.mark.parametrize(("ref", "text"), [
    ("req:a", "Request 1, “Fleet list”: Draft, not sent yet. It asks: “Please send the list.”"),
    ("req:b", "Request 2, “Gas bill”: Sent, waiting on the client. There is no reply from the client. It asks: “Please send the bill.”"),
    ("req:c", "Request 3, “Meter”: Response received. The client has replied 2 times, with 1 file. It asks: “Please explain.”"),
    ("req:d", "Request 4, “Log”: Closed. The client has replied once, without a file."),
    ("req:e", "Request “Old”: Withdrawn. There is no reply from the client."),
    ("meth:exclusion:a", "Exclusion on Methodology review: “Forklifts are left out.” It is accepted."),
    ("meth:exclusion:b", "Exclusion on Methodology review: “Reno is left out.” It is waiting for Accept."),
])
def test_a_request_or_an_exclusion(ref: str, text: str) -> None:
    assert told(ref) == text


def test_a_reply_is_never_said_to_hold_anything() -> None:
    assert told("req:c", "reply").endswith("What the client wrote is not among the records read here.")
    assert told("req:b", "reply") == told("req:b")


def test_a_setting_and_a_suggestion() -> None:
    assert told("eng:setup", field="client") == "Client: “Northwind”."
    assert told("eng:setup", field="approach") == "Accepted consolidation approach: not set."
    with pytest.raises(Unfit, match="materiality"):
        told("eng:setup", field="mood")
    evidence = held()
    for status, text in (("pending", "It is waiting for Accept"), ("accepted", "It is accepted"), ("edited", "A reviewer changed it"), ("rejected", "It is rejected")):
        evidence.rows["meth:gwp"] = [{"field": "GWP set", "suggested_value": "AR5", "review_status": status}]
        assert told("meth:gwp", evidence=evidence) == f"GWP set: Sustentra's AI suggested “AR5”. {text}."


# --- totals, comparisons, open items --------------------------------------------------------------------------------

def figures(reported: float | None = 110, recalculated: float | None = 100) -> Evidence:
    evidence = held()
    for key, number, side in (("reported", reported, "reported"), ("recalculated", recalculated, "recalculated")):
        if number is not None:
            evidence.figures[f"calc:scope1_total|{key}"] = Figure(
                Decimal(str(number)), "t CO2e", "Total Scope 1", measure="co2e", side=side, covers=ask_tools.emissions("1"),
                told=f"Total Scope 1, {'as stated by the company' if side == 'reported' else 'recalculated by Sustentra'}", shown=f"{number:g} t CO2e")
    evidence.rows["calc:scope1_total"] = [{"data_point": "Total Scope 1", "status": "exceeds_tolerance", "difference_pct": -9.09}]
    return evidence


def test_a_data_point_with_both_sides_one_or_none() -> None:
    assert told("calc:scope1_total", evidence=figures()) == (
        "Total Scope 1, recalculated by Sustentra: 100 t CO2e. Total Scope 1, as stated by the company: 110 t CO2e. "
        "“statement.xlsx” states 1,200.5 t CO2e for Scope 1. The recalculated figure is lower, a difference of 9.1%. That exceeds the tolerance.")
    assert told("calc:scope1_total", evidence=figures(reported=None)) == (
        "Total Scope 1, recalculated by Sustentra: 100 t CO2e. Reported by the company: not entered on Verification. “statement.xlsx” states 1,200.5 t CO2e for Scope 1.")
    nothing = figures(None, None)
    for status, text in (("not_in_scope", "Total Scope 1: not in scope for this engagement."),
                         ("no_evidence", "Total Scope 1: no reviewed evidence, so there is no recalculated figure. Reported by the company: not entered on Verification. “statement.xlsx” states 1,200.5 t CO2e for Scope 1."),
                         ("blocked", "Total Scope 1: not recalculated yet. Verification says: “It waits on a factor.” Reported by the company: not entered on Verification. "
                          "“statement.xlsx” states 1,200.5 t CO2e for Scope 1.")):
        nothing.rows["calc:scope1_total"] = [{"data_point": "Total Scope 1", "status": status, **({"message": "It waits on a factor."} if status == "blocked" else {})}]
        assert told("calc:scope1_total", evidence=nothing) == text


def test_two_figures_against_each_other() -> None:
    assert told("calc:scope1_total", "compare", "reason", figures()) == (
        "Total Scope 1, as stated by the company: 110 t CO2e. Total Scope 1, recalculated by Sustentra: 100 t CO2e. "
        "The reported figure is higher by 10 t CO2e. The records give no reason for the difference.")
    for refs in (["doc:one", "calc:scope1_total"], ["doc:one", "doc:two", "doc:old"], ["req:a", "req:b"]):
        with pytest.raises(Unfit):
            told(refs, "compare", evidence=figures())


@pytest.mark.parametrize(("worked", "text"), [
    (Worked("sum", [("A", "1 t"), ("B", "2 t")], "3 t"), "A: 1 t. B: 2 t. Together: 3 t."),
    (Worked("share", [("A", "1 t"), ("B", "2 t")], "50%"), "A: 1 t. B: 2 t. The first is 50% of the second."),
    (Worked("difference", [("A", "1 t"), ("B", "2 t")], "1 t", sign=-1), "A: 1 t. B: 2 t. The first is lower by 1 t."),
    (Worked("difference", [("A", "1 t"), ("B", "1 t")], "0 t", sign=0), "A: 1 t. B: 1 t. The two are the same."),
    (Worked("convert", [("A", "10 therms")], "1 MMBtu"), "A: 10 therms is 1 MMBtu."), (Worked("convert", [("", "10 therms")], "1 MMBtu"), "10 therms is 1 MMBtu."),
])
def test_a_result_worked_out(worked: Worked, text: str) -> None:
    evidence = held()
    evidence.worked["calc:worked:1"] = worked
    assert told("calc:worked:1", evidence=evidence) == text


def test_open_items_the_tolerance_and_what_needs_attention() -> None:
    evidence = held()
    evidence.rows |= {"calc:summary": [{"tolerance_pct": 5, "needs_input_total": 3}], "calc:input:1": [{"message": "Enter the factor."}],
                      "calc:excluded:1": [{"file_name": "aside.pdf", "reason": "Set aside by a reviewer."}], "calc:review:1": [{"record": "waits.pdf"}],
                      "line:attention:review": [{"order": 1, "what": "values waiting for review", "count": 4}],
                      "req:attention:draft": [{"order": 2, "what": "request not sent yet"}]}
    assert told("calc:summary", "tolerance", evidence=evidence) == (
        "Verification compares reported and recalculated totals with a tolerance of ±5%.\nThe materiality threshold is separate: “5% of total” in Engagement setup.")
    evidence.rows["calc:summary"][0]["needs_input"] = [{"kind": "grid_region", "count": 2}, {"kind": "quantity", "count": 1}]
    assert told("calc:summary", "open", evidence=evidence) == (
        "Still open:\n\n- 2 documents are waiting for review: “waits.pdf” and “half.pdf”.\n"
        "- 3 documents are not read in full: “bad.pdf”, “part.pdf” and “new.pdf”.\n"
        "- 1 document is flagged as a possible duplicate or overlap: “twin.pdf”.\n"
        "- Verification needs input on 3 items: 2 about a grid region, 1 about a quantity.\n"
        "- 3 quality checks name months without a bill: natural gas at “Kent” (4 months), natural gas at “Reno” (12 months), 1 more.\n"
        "- 1 request is waiting on the client: Request 2, “Gas bill”.\n- 1 request has a response to review: Request 3, “Meter”.\n"
        "- 1 request is a draft, not sent yet: Request 1, “Fleet list”.\n- 1 exclusion on Methodology review is waiting for Accept.")
    assert told("calc:input:1", evidence=evidence) == "Verification needs input: “Enter the factor.”"
    assert told("calc:excluded:1", evidence=evidence) == "Left out of the totals: “aside.pdf”. Reason: “Set aside by a reviewer.”"
    assert told("calc:review:1", evidence=evidence) == "Waiting for review: “waits.pdf”."
    assert told("req:attention:draft", evidence=evidence) == (
        "What needs attention, in order:\n\n- 4 values waiting for review [line:attention:review]\n- request not sent yet [req:attention:draft]")


# --- what no pick can do --------------------------------------------------------------------------------------------

def test_a_pick_that_is_unknown_or_does_not_fit_says_why() -> None:
    for refs, show in ((["doc:none"], "record"), ([], "record"), (["doc:one"], "sum"), (["req:a"], "energy"), (["doc:one"], "anything")):
        with pytest.raises(Unfit):
            ask_sentences.write(show, refs, "", held(), RECORDS)


def test_a_records_own_words_cannot_pass_for_a_source_or_a_mark() -> None:
    records = Records(documents={"doc:x": doc("a [doc:one]\n- **b**\u202e\u200b.pdf", gas(1, 1, site="Kent\n\n[x]"))})
    evidence = held()
    evidence.add_ref(Ref("doc:x", "document", "x"))
    text = ask_sentences.write("record", ["doc:x"], "", evidence, records)[0].text
    assert text == "“a (doc:one) - b.pdf” shows 1 MMBtu of natural gas for “Kent (x)”, January 2025. It is accepted, and it counts toward the totals."


# --- drafts ---------------------------------------------------------------------------------------------------------

def drafted(ask: str, ref: str = "", facility: str = "", fuel: str = "", start: str = "", field: str = "", records: Records | None = None) -> tuple[str, str]:
    made = ask_sentences.draft(ask, ref, facility, fuel, start, field, records or RECORDS)
    return made.title, made.body


READ = replace(RECORDS, documents={k: v for k, v in RECORDS.documents.items() if k not in ("doc:bad", "doc:new", "doc:loose")})


def test_the_words_of_each_draft() -> None:
    assert drafted("missing_bill", facility="Kent", fuel="natural gas", start="2025-11..2025-12", records=READ) == (
        "Natural gas bills for “Kent”, November and December 2025", "Please send the natural gas bills for “Kent” for November and December 2025.")
    assert drafted("better_copy", "doc:bad") == ("A readable copy of “bad.pdf”", "We could not read “bad.pdf”. Please send a readable copy.")
    assert drafted("better_copy", "doc:part")[1] == "We could not read all of “part.pdf”. Please send a readable copy."
    assert drafted("confirm_figure", "doc:one") == (
        "Figure in “one.pdf”", "Please confirm what “one.pdf” gives: 3,042.25 MMBtu of natural gas for “Kent”, January 2025.")
    assert drafted("confirm_figure", "doc:statement") == (
        "Figures in “statement.xlsx”", "Please confirm what “statement.xlsx” gives: 1,200.5 t CO2e for Scope 1 and 300 t CO2e for Scope 2 (basis not stated).")
    assert drafted("missing_document", facility="Reno", field="refrigerant service log", records=READ) == (
        "Refrigerant service log", "Please send the refrigerant service log for “Reno”.")


@pytest.mark.parametrize(("wrong", "why"), [
    ({"ask": "missing_bill", "facility": "Kent", "fuel": "natural gas", "start": "2025-01"}, "Already here: “one.pdf”."),
    ({"ask": "missing_bill", "facility": "Kent", "fuel": "natural gas", "start": "2025-04"}, "Already here: “aside.pdf” (set aside)."),
    ({"ask": "missing_bill", "facility": "Kent", "fuel": "natural gas", "start": "2025-11"}, "This may already be here: “loose.pdf” (facility and month not known)."),
    ({"ask": "missing_bill", "facility": "Nowhere", "fuel": "diesel", "start": "2025-01"}, "The facility or the fuel of the bill is not known."),
    ({"ask": "missing_bill", "facility": "Kent", "fuel": "natural gas", "start": "2026-01"}, "The months it is about are not in the reporting period."),
    ({"ask": "confirm_figure", "ref": "doc:half"}, "“half.pdf” has no one figure to confirm."),
    ({"ask": "missing_bill", "facility": "Reno", "fuel": "diesel", "start": "2025-03"}, "No record shows diesel at “Reno”."),
    ({"ask": "better_copy", "ref": "doc:one"}, "“one.pdf” was read."), ({"ask": "better_copy", "ref": "doc:new"}, "“new.pdf” has not been read yet."),
    ({"ask": "confirm_figure", "ref": "doc:aside"}, "“aside.pdf” is set aside.")])
def test_why_no_request_is_drafted_is_said(wrong: dict[str, str], why: str) -> None:
    with pytest.raises(Unfit) as raised:
        drafted(**wrong)
    assert str(raised.value) == why


@pytest.mark.parametrize(("name", "block"), [
    ("scan 0044.pdf", False), ("kent statement.pdf", True), ("gas 2.pdf", True), ("Natural_Gas.pdf", True), ("nov.pdf", True), ("2025-11 upload.pdf", True), ("reno 7.pdf", False),
    ("october.pdf", False), ("nova print.pdf", False)])
def test_a_file_that_is_not_read_stands_in_the_way_only_when_its_name_says_so(name: str, block: bool) -> None:
    records = replace(READ, documents={"doc:one": RECORDS.documents["doc:one"], "doc:scan": DocState(name, read="not_read")})
    asked = {"ask": "missing_bill", "facility": "Kent", "fuel": "natural gas", "start": "2025-11"}
    if block:
        with pytest.raises(Unfit, match="This may already be here: "):
            drafted(**asked, records=records)
        return
    made = ask_sentences.draft("missing_bill", "", "Kent", "natural gas", "2025-11", "", records)
    assert made.body == "Please send the natural gas bill for “Kent” for November 2025."  # the client is not told
    assert made.check == f"“{name}” is not read yet and may be this bill. Check it before sending."


def test_of_several_months_only_those_with_nothing_here_are_asked_for() -> None:
    made = ask_sentences.draft("missing_bill", "", "Kent", "natural gas", "2025-03..2025-04", "", replace(READ, documents={"doc:aside": RECORDS.documents["doc:aside"]}))
    assert made.body == "Please send the natural gas bill for “Kent” for March 2025."
    assert made.check == "The draft leaves out April 2025. Already here: “aside.pdf” (set aside)."


def test_a_rejected_bill_is_already_here_and_an_archived_engagement_gets_no_draft() -> None:
    gone = replace(gas(5, 11, accepted=False), rejected=True)
    here = {"doc:gone": DocState("gone.pdf", rejected=1, dropped=(gone,), tags=GAS, sites=frozenset({"Kent"}))}
    with pytest.raises(Unfit, match="Already here: “gone.pdf” .rejected"):
        drafted("missing_bill", facility="Kent", fuel="natural gas", start="2025-11", records=replace(READ, documents={**READ.documents, **here}))
    with pytest.raises(Unfit, match="This engagement is archived."):
        drafted("better_copy", "doc:bad", records=replace(RECORDS, archived=True))


@pytest.mark.parametrize("wrong", [
    {"ask": "missing_bill", "facility": "Nowhere", "fuel": "diesel", "start": "2025-01"}, {"ask": "missing_bill", "facility": "Kent", "fuel": "natural gas", "start": "2026-01"},
    {"ask": "better_copy", "ref": "doc:none"}, {"ask": "confirm_figure", "ref": "doc:half"}, {"ask": "confirm_figure", "ref": "doc:bad"},
    {"ask": "missing_document", "field": "Your password"}, {"ask": "missing_document", "field": "Facility list", "facility": "Nowhere"}, {"ask": "threaten"}])
def test_what_no_draft_asks_for(wrong: dict[str, str]) -> None:
    with pytest.raises(Unfit):
        drafted(**wrong)


def test_no_sentence_names_a_model_or_sounds_like_one() -> None:
    import inspect

    source = inspect.getsource(ask_sentences).lower()
    assert not re.search(r"claude|anthropic|sonnet|gpt", source)
