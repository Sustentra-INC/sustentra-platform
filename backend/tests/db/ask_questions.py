# ruff: noqa: E501, E741
"""206 questions about the fictional engagement (``ask_world``), each with the facts a good answer picks and what must then
stand in it. They come from four sets, each written without sight of the rules it was for; ``None`` for one no record answers.
A pick is (record, show, field)."""

from __future__ import annotations

import calendar
from typing import Any

from backend.tests.db.ask_world import Bill, World

MN = calendar.month_name
Pick = tuple[Any, ...]
Question = tuple[str, list[Pick] | None, list[str]]


def _docs(**narrowed: str) -> tuple[str, dict[str, str]]:
    return "list_records", {"query": "documents", **narrowed}


LOOK: dict[str, tuple[str, dict[str, str]]] = {  # name -> (lookup, arguments)
    "docs": ("list_documents", {}), "eng": ("get_engagement", {}), "calc": ("get_recalculation", {}), "reqs": ("list_requests", {}),
    "tree": ("get_evidence_tree", {}), "att": ("get_attention", {}), "read": ("get_document_values", {"document_id": "{july}"}),
    "all": _docs(), "acc": _docs(status="accepted"), "not": _docs(status="not_accepted"), "out": _docs(status="out_of_period"),
    "dup": _docs(status="possible_duplicate"), "aside": _docs(status="set_aside"), "unread": _docs(status="not_read"),
    "client": _docs(status="from_the_client"), "elec": _docs(fuel="electricity"), "elec_not": _docs(fuel="electricity", status="not_accepted"),
    "gas": _docs(fuel="natural gas"), "gas_not": _docs(fuel="natural gas", status="not_accepted"),
    "gas_a": _docs(fuel="natural gas", facility="{a}"), "gas_c": _docs(fuel="natural gas", facility="{c}"),
    "elec_a": _docs(fuel="electricity", facility="{a}"), "elec_b": _docs(fuel="electricity", facility="{b}"),
    "elec_c": _docs(fuel="electricity", facility="{c}"), "diesel": _docs(fuel="diesel"), "b": _docs(facility="{b}"), "c": _docs(facility="{c}"),
    "elec_a7": _docs(fuel="electricity", facility="{a}", start="2025-07"), "elec_a58": _docs(fuel="electricity", facility="{a}", start="2025-05..2025-08"),
    "gas_c7": _docs(fuel="natural gas", facility="{c}", start="2025-07"), "steam": _docs(fuel="steam"),
    **{name: ("list_records", {"query": "requests", "status": state}) for name, state in (
        ("rq", ""), ("open", "open"), ("norep", "not_replied"), ("rep", "replied"), ("draft", "draft"), ("closed", "closed"), ("waits", "awaiting_client"))},
    **{name: ("list_records", {"query": "missing_months", "facility": site, "fuel": fuel}) for name, site, fuel in (
        ("gaps", "", ""), ("gaps_e", "", "electricity"), ("gap_ag", "{a}", "natural gas"), ("gap_ae", "{a}", "electricity"), ("gap_be", "{b}", "electricity"),
        ("gap_cg", "{c}", "natural gas"), ("gap_bd", "{b}", "diesel"), ("gap_ce", "{c}", "electricity"))},
    "fac": ("list_records", {"query": "facilities"}), "fac_a": ("list_records", {"query": "facilities", "facility": "{a}"}),
    "exc": ("list_records", {"query": "exclusions"}), "exw": ("list_records", {"query": "exclusions", "status": "not_accepted"}),
}


def n(x: float) -> str:
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def q(x: Bill) -> str:
    return f"{n(x.quantity)} { {'gallon': 'gal', 'therm': 'therms'}.get(x.unit, x.unit)}"


def questions(w: World, R: dict[str, str]) -> dict[str, list[Question]]:
    """``R``: by name, the ref of each list of ``LOOK`` and of each worked figure, and the totals."""

    a, b, c = w.sites

    def E(s: str, m: int) -> Bill:
        return next(x for x in w.of("electricity", s) if x.first == m)

    def G(s: str, m: int) -> Bill:
        return next(x for x in w.of("natural gas", s) if x.first == m and x.year == 2025)

    def d(x: Bill, *more: str) -> Pick:
        return (f"doc:{x.id}", *more)

    def L(name: str, show: str = "list") -> Pick:
        return (R[name], show)

    def compare(x: Any, y: Any, *more: str) -> Pick:
        return ([f"doc:{i.id}" if isinstance(i, Bill) else i for i in (x, y)], "compare", *more)

    def of(key: str) -> Pick:
        return ("eng:setup", "record", key)

    gm = next(m for m in (3, 4, 5) if not any(x.first == m for x in w.of("natural gas", a)))
    pw = next(x for x in w.of("electricity", b) if not x.accepted)
    ok = next(x for x in w.of("electricity", b) if x.accepted and x.first != 7)
    gw, two, old, die = G(a, 7), G(c, 6), next(x for x in w.bills if x.year == 2024), w.of("diesel")[0]
    ea, eb, ma, mb, e6, f6, e8, f8 = E(a, 7), E(b, 7), E(a, 5), E(b, 5), E(a, 6), E(b, 6), E(a, 8), E(b, 8)
    powers, gases = w.of("electricity", a), w.of("natural gas", a)
    top, low = max(powers, key=lambda x: x.quantity), min(powers, key=lambda x: x.quantity)
    low_b, gas_top = min(w.of("electricity", b), key=lambda x: x.quantity), max(gases, key=lambda x: x.quantity)
    sent, rep, closed, draft = ((f"req:{next(r.id for r in w.requests if r.state == s)}",) for s in ("sent", "replied", "closed", "draft"))
    st, s1, s2 = (f"doc:{w.id_of_statement}",), f"{n(w.stated['scope1'])} t CO2e", f"{n(w.stated['scope2'])} t CO2e"
    fk, vh = ("meth:exclusion:inventory",), ("meth:exclusion:boundary",)
    rc, gas_t, die_t = (f"{n(float(R[k]))} t CO2e" for k in ("t:scope1", "t:gas", "t:diesel"))
    gas, diesel, scope1, scope2 = (R["gas_ref"],), (R["diesel_ref"],), ("calc:scope1",), ("calc:scope2_location_total",)
    wait, tolerance, attention = ("calc:summary", "open"), ("calc:summary", "tolerance"), ("line:attention:review",)
    P = [p for p in w.people]
    gap_a = f"No natural gas bill covers {MN[gm]}, October, November or December 2025 at {a}: 4 of the 12 months"
    short_a = f"natural gas at {a} (4 months)"  # the same gap, as "Still open" counts it
    lack = "January to April or September to December 2025"
    hi_b = "higher" if eb.quantity > ea.quantity else "lower"
    theirs = [s1, rc, "as stated by the company", "recalculated by Sustentra", "higher" if w.stated["scope1"] > float(R["t:scope1"]) else "lower"]
    both_wait = [gw.file, pw.file, "2 of the 20 documents have values still to be accepted"]

    def more(x: Bill, y: Bill) -> list[str]:
        return [q(x), q(y), f"is {'higher' if x.quantity > y.quantity else 'lower'} by"]

    second_reader = [
        ("What's still sitting in the review queue?", [L("not")], both_wait),
        (f"Has somebody signed off the July gas for {a}?", [d(gw)], [gw.file, "It is not accepted yet"]),
        (f"Who accepted the May power bill at {b}?", [d(mb, "accepted_by")], ["does not name who accepted"]),
        (f"Between {a} and {b}, whose July electricity was bigger?", [compare(eb, ea)], [q(ea), q(eb), f"is {hi_b} by"]),
        (f"Compare the May electricity of {a} and {b}.", [compare(ma, mb)], more(ma, mb)),
        ("How does the client's own Scope 1 stack up against ours?", [compare(st[0], "calc:scope1"), wait], theirs),
        ("By how much do the two Scope 1 numbers differ?", [(R["diff"],)], theirs),
        ("Any idea what is causing the gap between reported and recalculated Scope 1?", [(R["diff"], "record", "reason"), wait], ["give no reason", short_a]),
        (f"Do we have gas bills for every month at {a}?", [L("gap_ag")], [gap_a]),
        (f"Is {b}'s electricity complete for the year?", [L("gap_be")], [lack, "May to August 2025"]),
        (f"Which months lack an electricity bill at {a}?", [L("gap_ae")], [lack]),
        (f"How much gas did {c} burn in June?", [d(two)], [q(two), "June and July 2025 together"]),
        (f"{c}'s gas use for July?", [d(two)], [q(two), "June and July 2025 together"]),
        ("Did the fleet list request go out?", [draft], ["Draft, not sent yet"]),
        (f"Did the client ever come back about the {MN[gm]} gas bill?", [sent], ["There is no reply from the client"]),
        ("What did we ask about the meter?", [rep], [f"explain the meter change at {b}", "replied once"]),
        ("Is the refrigerant log request done with?", [closed], ["Closed"]),
        ("How many requests are open right now?", [L("open")], ["3 of the 4 requests are open", "Meter change", "Fleet list"]),
        ("Which requests is the client still to answer?", [L("norep")], ["1 of the 4 requests was sent and has no reply", "Apart from these, 1 not sent yet"]),
        ("Why aren't the forklifts in the numbers?", [fk], ["their fuel is bought by the landlord", "It is accepted"]),
        ("What's the story with Vetch Hill?", [vh], ["it was sold in January 2025", "waiting for Accept"]),
        ("Are both exclusions agreed?", [L("exc")], ["(accepted)", "(waiting for Accept)"]),
        ("Are we good to issue the statement?", [wait], ["2 of the 20 documents have values still to be accepted", short_a]),
        ("Is the evidence for Scope 1 strong enough?", [wait], [gw.file, short_a]),
        ("What's our Scope 1 total at the moment?", [scope1, wait], [rc, "recalculated by Sustentra", gw.file]),
        ("And Scope 2?", [scope2], ["not recalculated yet", "eGRID subregion"]),
        ("Why can't I see a Scope 2 number?", [scope2], ["eGRID subregion", a, b]),
        ("What did the company put down for Scope 2?", [st], [f"{s2} for Scope 2 (basis not stated)"]),
        (f"How much power did {a} use in July?", [d(ea)], [f"{q(ea)} of electricity for {a}, July 2025"]),
        (f"Electricity at {a}, May through August, added up?", [L("elec_a58", "sum")], [n(sum(x.quantity for x in powers)), "accepted"]),
        (f"What was the highest electricity month at {a}?", [L("elec_a", "highest")], [q(top), f"{MN[top.first]} 2025"]),
        (f"Does {c} have any electricity?", [L("elec_c")], [f"There are no electricity documents for {c}"]),
        ("How many documents are on file?", [L("all", "count")], ["There are 20 documents"]),
        ("How many gas bills have we got?", [L("gas", "count")], ["There are 10 natural gas documents"]),
        ("Is there a bill from outside the reporting year?", [L("out")], ["1 of the 20 documents has dates outside", old.file]),
        ("Is the December 2024 gas bill counted?", [d(old)], ["it counts toward the totals", "outside the reporting period: December 2024"]),
        ("Does the July gas at the first site count towards the total?", [d(gw)], ["not accepted yet, and it does not count toward the totals"]),
        ("Any duplicate bills?", [L("dup")], ["None of the 20 documents is flagged as a possible duplicate"]),
        ("Were there files we couldn't read?", [L("unread")], ["All 20 documents are read in full"]),
        ("Who are our contacts at the client?", [of("contacts")], P),
        ("What period are we verifying?", [of("period")], ["01/01/25 to 12/31/25"]),
        ("Limited or reasonable assurance on this one?", [of("assurance_level")], ["Assurance level: Limited"]),
        ("Which consolidation approach was accepted?", [of("approach")], ["Accepted consolidation approach: not set"]),
        (f"Diesel at {b}: what do we have?", [L("diesel")], [die.file, q(die), "February 2025"]),
        ("What share of Scope 1 is diesel?", [(R["share"],)], [die_t, rc, "% of "]),
        ("Which fuel drives Scope 1?", [compare(gas[0], diesel[0])], [gas_t, die_t, "is higher by"]),
        (f"Are all of {b}'s electricity bills accepted?", [L("elec_b")], [pw.file, "(not accepted yet)"]),
        (f"Anything wrong with {ok.file}?", [d(ok)], [ok.file, "It is accepted, and it counts toward the totals"]),
        ("What should I tackle first?", [attention], ["in order", "waiting for review", "not sent yet"]),
        (f"How many months of gas do we have at {a}?", [L("gas_a", "count"), L("gap_ag")], ["There are 8 natural gas documents", gap_a]),
        (f"Is {a}'s {MN[gm]} gas bill somewhere in the files?", [L("gap_ag"), sent], [gap_a, "Sent, waiting on the client"]),
        ("Did the client upload the files themselves?", [L("client", "count")], ["None of the 20 documents is marked as uploaded by the client"]),
        (f"What does {ma.file} say?", [d(ma)], [q(ma), a, "May 2025", "It is accepted"]),
        (f"How much did {a} pay for electricity in July?", [d(ea, "value", "Cost"), d(ea)], [f"No cost was read from {ea.file}", q(ea)]),
        (f"Did {a}'s electricity go up between May and June?", [compare(e6, ma)], more(e6, ma)),
        ("Is Scope 1 within tolerance?", [("calc:scope1_total",), tolerance], ["Reported by the company: not entered", "±5%"]),
        (f"Was the client late with the {MN[gm]} bill?", None, []),
        ("Is anything in the facility list not supported by bills?", [L("fac", "energy")], [f"{c}: natural gas", f"{a}: electricity", f"{b}: diesel"]),
        (f"Where is {a}?", [of("addresses")], ["Facility addresses: not set"]),
        ("Have the electricity figures been cross-checked with the supplier?", None, []),
        (f"Is {c}'s gas bill an average month or unusual?", None, []),
        (f"Can I rely on {w.statement}?", [st], ["a document the company prepared", "for comparison only"]),
        ("July electricity, both sites together?", [(R["sum"],)], [q(ea), q(eb), f"Together: {n(ea.quantity + eb.quantity)}"]),
        (f"How big is the July electricity gap between {a} and {b}?", [(R["elecdiff"],)], [q(ea), q(eb), n(abs(ea.quantity - eb.quantity))]),
        ("Which site has the worst coverage?", [L("gaps", "highest")], [b, "No diesel bill covers", "11 of the 12 months"]),
        ("Is the Scope 1 total missing anything?", [wait], [gw.file, short_a]),
    ]
    fresh = [
        (f"Was {a}'s gas use in August above or below September?", [compare(G(a, 8), G(a, 9))], more(G(a, 8), G(a, 9))),
        (f"Trend in {a}'s natural gas over January and February?", [compare(G(a, 2), G(a, 1))], more(G(a, 2), G(a, 1))),
        (f"Which {b} power bill is the smallest?", [L("elec_b", "lowest")], [low_b.file, q(low_b)]),
        (f"Peak gas month at {a}?", [L("gas_a", "highest")], [q(gas_top), MN[gas_top.first]]),
        (f"Is {a} ahead of {b} on June electricity?", [compare(e6, f6)], more(e6, f6)),
        ("Did the client overstate Scope 1 compared with us?", [compare(st[0], "calc:scope1"), L("gas_not")], [*theirs, gw.file]),
        (f"Which months of {a} gas have no invoice?", [L("gap_ag")], [gap_a]),
        ("How many months of gas are we short at the first site?", [L("gap_ag")], [gap_a]),
        (f"Is the gas record at {c} continuous?", [L("gap_cg")], ["10 of the 12 months", "Months with a bill: June and July 2025"]),
        (f"Could I use {two.file} as the June number?", [d(two)], ["June and July 2025 together"]),
        (f"Who signed off {ma.file}?", [d(ma, "accepted_by")], ["does not name who accepted"]),
        (f"Did {P[0].split()[0]} review the diesel bill?", [d(die, "accepted_by")], [die.file, "does not name who accepted"]),
        ("Why is Vetch Hill out of scope?", [vh], ["it was sold in January 2025", "waiting for Accept"]),
        ("What was the argument for dropping the forklifts?", [fk], ["their fuel is bought by the landlord"]),
        ("Is the Scope 1 number locked?", [scope1, d(gw)], [rc, "not accepted yet"]),
        ("Anything still open before we close this out?", [L("not"), L("open")], [*both_wait, "3 of the 4 requests are open"]),
        ("Why don't the company's Scope 1 and ours agree?", [compare(st[0], "calc:scope1", "reason")], [*theirs, "give no reason"]),
        ("What explains the lower electricity at the second site?", None, []),
        (f"State of {pw.file} and {ea.file}?", [([d(pw)[0], d(ea)[0]], "record")], ["It is not accepted yet", "It is accepted"]),
        (f"Is {gw.file} through review?", [d(gw)], ["It is not accepted yet"]),
        ("What does the Meter change request give for Scope 1?", [rep], ["explain the meter change"]),
        ("Scope 2 from the client's statement?", [st], [f"{s2} for Scope 2"]),
        ("Number of power bills on file?", [L("elec", "count")], ["There are 8 electricity documents"]),
        ("How many sites are we covering?", [L("fac")], ["The engagement has 3 facilities"]),
        ("Name the facilities.", [L("fac")], [f"{a}, {b} and {c}"]),
        ("How many requests has the client answered?", [L("rep")], ["2 of the 4 requests have a reply", "Meter change", "Refrigerant log"]),
        ("Any request still sitting with us unsent?", [L("draft")], ["1 of the 4 requests is a draft", "Fleet list"]),
        ("Has the refrigerant question been wrapped up?", [closed], ["Closed", "replied once"]),
        ("What exactly are we asking about vehicles?", [draft], ["the list of company vehicles", "Draft"]),
        ("Is the old December gas bill inside our period?", [d(old), of("period")], ["outside the reporting period: December 2024", "01/01/25"]),
        (f"Total power for {b}, May to August?", [L("elec_b", "sum")], [q(pw) + " not accepted yet", n(sum(x.quantity for x in w.of("electricity", b) if x.accepted))]),
        (f"Diesel volume at {b}?", [d(die)], [q(die)]),
        ("Are there bills nobody could open?", [L("unread")], ["All 20 documents are read in full"]),
        ("Is any record a repeat of another?", [L("dup")], ["None of the 20 documents"]),
        ("Which scope does natural gas fall in here, and how much is it?", [gas], ["Scope 1", gas_t]),
        ("Does gas outweigh diesel in Scope 1?", [compare(gas[0], diesel[0])], [gas_t, die_t, "is higher by"]),
        ("Is the whole-company footprint available?", [scope2, scope1], ["not recalculated yet", "eGRID", rc]),
        ("Is the assurance level reasonable?", [of("assurance_level")], ["Limited"]),
        ("How do I reach the client?", [of("contacts")], P),
        ("Which exclusions still need a decision?", [L("exw")], ["1 of the 2 exclusions is waiting for Accept", "Vetch Hill"]),
        ("Who put these files in?", [L("client", "count")], ["None of the 20 documents is marked as uploaded by the client"]),
        ("Does every facility have gas?", [L("fac", "energy")], [f"{a}: electricity (4 documents), natural gas (8 documents)", f"{b}: diesel"]),
        (f"July and August power at {a}, please.", [([d(ea)[0], d(e8)[0]], "record")], [q(ea), q(e8)]),
        ("Can we give an opinion yet?", [wait], ["2 of the 20 documents have values still to be accepted"]),
    ]
    later = [
        ("Give me a quick status of the gas evidence at the first site.", [L("gas_a"), L("gap_ag")], ["There are 8 natural gas documents", "(not accepted yet)", gap_a]),
        ("Which of our two big sites burned more power in August?", [compare(e8, f8)], more(e8, f8)),
        ("What would change the Scope 1 number?", [wait], [gw.file, short_a]),
        (f"Can you summarise {b}?", [L("b")], [f"There are 5 documents for {b}", pw.file, "(not accepted yet)", die.file]),
        ("How did gas change from January to February at the first site?", [compare(G(a, 2), G(a, 1))], more(G(a, 2), G(a, 1))),
        ("Is anything in the files dated wrong?", [L("out")], [old.file]),
        ("What's the client still owing us?", [L("waits")], [f"{MN[gm]} gas bill", "1 of the 4 requests is waiting on the client"]),
        (f"Why does {two.file} look so high?", [d(two)], ["June and July 2025 together"]),
        ("Have we left any site out?", [L("exc")], ["Vetch Hill", "it was sold in January 2025", "waiting for Accept"]),
        ("Is the forklift exclusion fine?", [fk], ["It is accepted", "landlord"]),
        ("How many documents have been accepted so far?", [L("acc", "count")], ["18 of the 20 documents are accepted"]),
        ("Which file holds the company's figures?", [st], [w.statement, s1]),
        (f"What was the lowest month for electricity at {a}?", [L("elec_a", "lowest"), L("elec_a", "highest")], [q(low), q(top)]),
        ("Is the electricity evidence ready?", [L("elec_not"), L("gaps_e")], [pw.file, lack]),
        ("Are we waiting on the client or is it on our side?", [L("open")], ["Sent, waiting on the client", "Response received", "Draft, not sent yet"]),
        ("Who are the people at the client I can write to?", [of("contacts")], P),
        ("Did the meter at the second site get replaced?", [(*rep, "reply")], ["is not among the records", "explain the meter change"]),
        (f"Is {MN[gm]} missing for gas at {a}?", [L("gap_ag")], [gap_a]),
        ("What does our own calculation say for Scope 1, and can I quote it?", [scope1, wait], [rc, gw.file, short_a]),
        ("Have you told the client about the missing bill?", [sent], ["Sent, waiting on the client", "no reply"]),
        ("Do we have diesel for the whole year?", [L("diesel"), L("gap_bd")], ["There is 1 diesel document", "11 of the 12 months"]),
        ("Is the scope 1 figure bigger on their side or ours?", [compare(st[0], "calc:scope1")], theirs),
        ("Anything set aside?", [L("aside")], ["None of the 20 documents is set aside"]),
        ("What sort of energy does each facility use, going by the bills?", [L("fac", "energy")], [f"{b}: diesel (1 document), electricity (4 documents)"]),
        (f"When was {ma.file} accepted?", None, []),
        ("How long is our list of open items?", [L("not", "count"), L("open", "count")], ["2 of the 20 documents", "3 of the 4 requests"]),
        ("Does Scope 1 include the July gas?", [d(gw)], ["it does not count toward the totals"]),
        ("Is the first site's electricity all in?", [L("elec_a"), L("gap_ae")], ["There are 4 electricity documents", lack]),
        ("Which level of assurance and which GWP set apply?", [of("assurance_level"), of("gwp")], ["Limited", "Accepted GWP set"]),
        ("What should I ask the client next?", [L("gap_ag"), sent, draft], [gap_a, "Sent, waiting on the client"]),
    ]
    g1, g2 = G(a, 1), G(a, 2)
    unseen = [
        (f"Walk me through {g1.file}.", [d(g1)], [f"{q(g1)} of natural gas for {a}, January 2025", "It is accepted, and it counts toward the totals"]),
        (f"Was winter gas heavier in January or February at {a}?", [compare(g1, g2)], more(g1, g2)),
        (f"In June, did {b} draw more power than {a}?", [compare(f6, e6)], more(f6, e6)),
        ("August power, which of the two sites is on top?", [compare(e8, f8)], more(e8, f8)),
        (f"What was the quietest electricity month for {b}?", [L("elec_b", "lowest")], [q(low_b), MN[low_b.first]]),
        ("Did the client over-report or under-report Scope 1 against our number?", [compare(st[0], "calc:scope1")], theirs),
        ("Read me the client's two headline totals.", [st], [s1, s2]),
        ("Which of the client's two scopes is the larger?", [(R["stated"],)], [s1, s2, "is higher by" if w.stated["scope1"] > w.stated["scope2"] else "is lower by"]),
        (f"How many bills am I still short of for {a}'s gas?", [L("gap_ag")], [gap_a]),
        (f"Does {a}'s gas run right through to year end?", [L("gap_ag")], [gap_a]),
        (f"Coverage for {c}'s gas, in plain terms?", [L("gap_cg")], ["Months with a bill: June and July 2025"]),
        (f"Diesel at {b}, did we get more than the one month?", [L("gap_bd")], ["Months with a bill: February 2025"]),
        (f"Is there an electricity bill for {a} in September?", [L("gap_ae")], [lack]),
        (f"Is the electricity gap list the same for {a} and {b}?", [L("gaps_e")], [f"{lack} at {a}", f"{lack} at {b}"]),
        (f"Put a June figure on {c}'s gas for me.", [d(two)], [q(two), "June and July 2025 together"]),
        (f"Monthly gas at {c}, roughly?", [d(two)], [q(two), "June and July 2025 together"]),
        ("Has the vehicle list been requested?", [draft], ["Draft, not sent yet"]),
        ("Where do we stand with the client on open asks?", [L("open")], ["Sent, waiting on the client", "Response received", "Draft"]),
        ("How many of our requests has the client answered?", [L("rep")], ["2 of the 4 requests"]),
        ("Did they attach anything when they replied on the meter?", [rep], ["without a file"]),
        ("What did the client say about the meter?", [(*rep, "reply")], ["replied once", "What the client wrote is not among the records"]),
        ("Can I close the meter question?", [rep], ["Response received"]),
        ("Is there an open ask about refrigerants?", [closed], ["Closed"]),
        ("Do we hold the refrigerant service log?", None, []),
        ("Which request number is the meter one?", [rep], ["Request 2, “Meter change”"]),
        ("Is the forklift carve-out still pending?", [fk], ["It is accepted"]),
        ("On what grounds is Vetch Hill out?", [vh], ["it was sold in January 2025"]),
        ("Who pays for the forklift fuel?", [fk], ["bought by the landlord"]),
        ("How many exclusions have we got and where do they stand?", [L("exc")], ["There are 2 exclusions", "(accepted)", "(waiting for Accept)"]),
        ("Would leaving out Vetch Hill be material?", None, []),
        ("How much of Scope 1 comes from gas?", [gas, scope1], [gas_t, rc]),
        ("Is diesel a big deal here?", [(R["share"],)], [die_t, rc]),
        (f"Did {b}'s diesel make it into the total?", [d(die)], ["it counts toward the totals"]),
        ("What does Scope 1 still wait on?", [wait], [gw.file]),
        ("What's blocking Scope 2?", [scope2], ["eGRID subregion"]),
        ("Is there a market-based Scope 2 result?", [("calc:scope2_market_total",)], ["not recalculated yet"]),
        ("Have we got a location-based number I can quote?", [scope2], ["not recalculated yet"]),
        ("What tolerance are we working to?", [tolerance], ["±5%"]),
        (f"Is {pw.file} good to use?", [d(pw)], ["not accepted yet, and it does not count toward the totals"]),
        (f"Show me {b}'s electricity, month by month.", [L("elec_b")], [q(x) for x in w.of("electricity", b)]),
        ("List what the client has sent a reply to.", [L("rep")], ["Meter change", "Refrigerant log"]),
        ("How many documents have been through review?", [L("acc", "count")], ["18 of the 20 documents are accepted"]),
        ("How many power bills do we hold, and for which sites?", [L("elec", "count"), L("elec_a", "count"), L("elec_b", "count")], ["There are 8", f"There are 4 electricity documents for {b}"]),
        (f"What documents do I have for {c}?", [L("c")], [two.file, old.file]),
        (f"Why would {old.file} be a problem?", [d(old)], ["outside the reporting period", "it counts toward the totals"]),
        ("Is anything from 2024 sitting in the 2025 numbers?", [d(old)], ["December 2024", "it counts toward the totals"]),
        (f"Which site does {mb.file} belong to?", [d(mb)], [b]),
        (f"What fuel is on {two.file}?", [d(two)], ["natural gas"]),
        (f"Units on {die.file}?", [d(die)], [" gal of diesel"]),
        (f"Combine {a} and {b} for July power.", [(R["sum"],)], [f"Together: {n(ea.quantity + eb.quantity)}"]),
        ("What's the spread between client and recalculated Scope 1?", [(R["diff"],)], theirs),
        ("Who is the client, and who do we deal with there?", [of("client"), of("contacts")], [w.client, *P]),
        ("When does our period end?", [of("period")], ["12/31/25"]),
        ("How many sites are in scope?", [L("fac")], ["3 facilities"]),
        ("What level of assurance did we sign up for?", [of("assurance_level")], ["Limited"]),
        ("Equity share or control?", [of("approach")], ["not set"]),
        (f"Did the client give us {g1.file}?", [d(g1, "uploaded_by")], ["is not marked as uploaded by the client"]),
        ("Was any file only half read?", [L("unread")], ["All 20 documents are read in full"]),
        (f"Could {ea.file} and {eb.file} be the same bill twice?", [([d(ea)[0], d(eb)[0]], "record"), L("dup")], [q(ea), q(eb), "None of the 20 documents is flagged"]),
        (f"Is {a}'s February gas in line with the invoice?", [d(g2)], [q(g2), "It is accepted"]),
        ("Is the client's statement itself accepted?", [st], ["It is accepted"]),
        ("Any process or fugitive emissions?", [("calc:fugitive_total",)], ["no reviewed evidence"]),
        ("Steam or district heating in there?", [("calc:purchased_steam_total",), ("calc:purchased_heating_total",)], ["no reviewed evidence"]),
        ("What should go to the client next?", [draft, sent], ["Draft, not sent yet", "no reply"]),
        (f"Does {c} use power at all?", [L("elec_c")], ["There are no electricity documents"]),
        (f"How sure are we of {a}'s July gas?", [d(gw)], [q(gw), "not accepted yet"]),
    ]
    return {"second reader": second_reader, "fresh": fresh, "later": later, "unseen": unseen}


def wrong(picks: list[Pick], w: World, R: dict[str, str]) -> list[Pick] | None:
    """A wrong pick for the same question: the same kind of fact of another record (another facility's or month's bill, one
    side of a comparison exchanged, another list, request, total or setting). None where there is no such thing."""

    bills = {f"doc:{b.id}": b for b in w.bills}
    lists = {R[x]: R[y] for x, y in (("gas_a", "gas_c"), ("elec_a", "elec_b"), ("elec_b", "elec_a"), ("gap_ag", "gap_cg"), ("gap_ae", "gap_bd"),
                                     ("gap_be", "gap_ag"), ("gap_cg", "gap_ag"), ("gap_bd", "gap_be"), ("gas", "elec"), ("elec", "gas"), ("all", "gas"),
                                     ("not", "acc"), ("acc", "not"), ("elec_not", "gas_not"), ("gas_not", "elec_not"), ("open", "closed"), ("rep", "norep"),
                                     ("norep", "rep"), ("out", "dup"), ("dup", "out"), ("aside", "unread"), ("unread", "aside"), ("elec_c", "elec_a"),
                                     ("diesel", "gas"), ("b", "c"), ("c", "b"), ("exc", "fac"), ("fac", "exc"), ("elec_a58", "elec_b"))}
    settings = {"contacts": "client", "client": "gwp", "period": "assurance_level", "assurance_level": "period", "approach": "gwp", "gwp": "approach"}
    totals = {"calc:scope1": "calc:scope2_location_total", "calc:scope2_location_total": "calc:scope1_total", "calc:scope1_total": R["diesel_ref"],
              R["gas_ref"]: R["diesel_ref"], R["diesel_ref"]: R["gas_ref"], R["sum"]: R["elecdiff"], R["elecdiff"]: R["diff"], R["diff"]: R["elecdiff"],
              R["share"]: R["sum"], R["stated"]: R["diff"]}

    def other(ref: str) -> str | None:
        if b := bills.get(ref):
            near = [x for x in w.of(b.kind) if x is not b and (x.first == b.first) != (x.site == b.site)]
            return f"doc:{near[0].id}" if near else f"doc:{next(x for x in w.bills if x.kind != b.kind).id}"
        requests = [f"req:{r.id}" for r in w.requests]
        if ref in requests:
            return requests[(requests.index(ref) + 1) % len(requests)]
        return {"meth:exclusion:inventory": "meth:exclusion:boundary", "meth:exclusion:boundary": "meth:exclusion:inventory",
                f"doc:{w.id_of_statement}": f"doc:{w.bills[0].id}"}.get(ref) or totals.get(ref) or lists.get(ref)

    first = picks[0]
    if first[0] == "eng:setup":
        return [("eng:setup", "record", settings.get(first[2], "client"))]
    if isinstance(first[0], list):
        keep, swap = first[0]
        moved = other(swap)
        return None if moved in (None, keep) else [([keep, moved], *first[1:])]
    moved = other(first[0])
    return [(moved, *first[1:])] if moved else None


def told(w: World) -> str:
    """What is true of the engagement, on one page, for a person who judges the answers."""

    out = [f"Client: {w.client}. Reporting period: 01/01/25 to 12/31/25. Assurance level: Limited. Client contacts: {', '.join(w.people)}.",
           f"Facilities: {', '.join(w.sites)}. No addresses, consolidation approach or materiality threshold are entered.", "", "Bills (one document each):"]
    for kind in ("natural gas", "electricity", "diesel"):
        for site in w.sites:
            held = sorted((x for x in w.of(kind, site)), key=lambda x: (x.year, x.first))
            if held:
                out.append(f"  {site}, {kind}: " + "; ".join(
                    f"{MN[x.first][:3]}{f'-{MN[x.last][:3]} together' if x.last > x.first else ''}{f' {x.year}' if x.year != 2025 else ''} {q(x)}"
                    f"{'' if x.accepted else ' (NOT ACCEPTED, so not in the totals)'}" for x in held))
    out += ["  Every other month of 2025 has no bill. Nothing is set aside, duplicate or unreadable. No file is marked as uploaded by the client.",
            "", f"The company's own statement ({w.statement}): Scope 1 {n(w.stated['scope1'])} t CO2e, Scope 2 {n(w.stated['scope2'])} t CO2e (basis not stated).",
            "", "Requests to the client:"]
    words = {"draft": "draft, not sent", "sent": "sent, no reply", "replied": "the client replied once, no file", "closed": "the client replied once, closed"}
    out += [f"  {i}. {r.title}: {words[r.state]}. \"{r.text}\"" for i, r in enumerate(w.requests, 1)]
    out += ["", "Exclusions:"] + [f"  {what}: {why}. {'Accepted' if ok else 'Waiting for Accept'}." for what, why, ok in w.excluded.values()]
    return "\n".join(out)
