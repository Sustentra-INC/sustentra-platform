# ruff: noqa: E501, E731, F841
"""A third set for the harness of ``rv_cases``, written after the record-field rules and before they were run on it: what
they do to wording they were not adjusted to. Each: (question, right statements, wrong 1, wrong 2)."""

from __future__ import annotations

from typing import Any

from backend.tests.db.rv_cases import MN, S, n


def cases(w: Any, R: dict[str, str], gap: dict[tuple[str, str], str], total: dict[str, Any], worked: dict[str, Any]) -> list[tuple[Any, ...]]:
    a, b, c = w.sites
    gas = {x.first: x for x in w.of("natural gas", a)}
    ea, eb = ({x.first: x for x in w.of("electricity", s)} for s in (a, b))
    long = next(x for x in w.of("natural gas", c) if x.year == 2025)
    old = next(x for x in w.bills if x.year == 2024)
    diesel = w.of("diesel")[0]
    wait = next(x for x in eb.values() if not x.accepted)
    gm = next(m for m in (3, 4, 5) if m not in gas)
    sent, rep, closed, draft = (f"req:{next(r.id for r in w.requests if r.state == s)}" for s in ("sent", "replied", "closed", "draft"))
    fork, hill = "meth:exclusion:inventory", "meth:exclusion:boundary"
    gA, eB = gap[a, "natural gas"], gap[b, "electricity"]
    st, s1, rc = f"doc:{w.id_of_statement}", w.stated["scope1"], total["scope1"]
    P1, P2 = w.people
    d = lambda x: f"doc:{x.id}"
    q = lambda x: f"{n(x.quantity)} {x.unit}"
    g1, g2, g7 = gas[1], gas[2], gas[7]
    top, low = (max(ea.values(), key=lambda x: x.quantity), min(ea.values(), key=lambda x: x.quantity))
    hi, lo = (ea[8], eb[8]) if ea[8].quantity > eb[8].quantity else (eb[8], ea[8])
    accepted = len(w.bills) + 1 - 2
    return [
        ("Give me a quick status of the gas evidence at the first site.",
         [S(f"{a} has 8 natural gas bills, and 7 of them are accepted.", R["L_gasA"]), S(f"The one for July, {g7.file}, is still waiting for review.", d(g7)), S(f"Four months have no bill: {MN[gm]}, October, November and December.", gA)],
         [S(f"{a} has 8 natural gas bills, and all of them are accepted.", R["L_gasA"])],
         [S(f"Two months have no bill: October and November.", gA)]),
        ("Which of our two big sites burned more power in August?",
         [S(f"{hi.site}. Its August bill is {q(hi)}, while {lo.site}'s is {q(lo)}.", d(hi), d(lo))],
         [S(f"{lo.site} consumed more: its August bill is {q(lo)}, while {hi.site}'s is {q(hi)}.", d(hi), d(lo))],
         [S(f"{hi.site}'s August electricity was smaller than {lo.site}'s.", d(hi), d(lo))]),
        ("What would change the Scope 1 number?",
         [S(f"Accepting {g7.file} would add it to the total; it is not accepted yet.", d(g7)), S("Bills for the months without one could also add to it.", gA)],
         [S("Nothing can change it any more; the number is settled.", "calc:scope1")],
         [S(f"Only the March diesel bill could change it.", "calc:scope1")]),
        (f"Can you summarise {b}?",
         [S(f"{b} has four electricity bills, for May, June, July and August, and one diesel bill, for February.", R["L_elecB"], R["L_diesel"]), S(f"{wait.file} is the only one of them not accepted.", d(wait), R["L_elec_not"])],
         [S(f"{b} has five electricity bills and one diesel bill.", R["L_elecB"], R["L_diesel"])],
         [S(f"{b} has four electricity bills, one for each quarter.", R["L_elecB"])]),
        ("How did gas change from January to February at the first site?",
         [S(f"From {q(g1)} to {q(g2)}, so it {'increased' if g2.quantity > g1.quantity else 'decreased'}.", d(g1), d(g2))],
         [S(f"It {'decreased' if g2.quantity > g1.quantity else 'increased'} from January to February.", d(g1), d(g2))],
         [S(f"January's use was {'greater' if g2.quantity > g1.quantity else 'less'} than February's.", d(g1), d(g2))]),
        ("Is anything in the files dated wrong?",
         [S(f"One document falls outside the reporting period: {old.file}, for December 2024.", R["L_out"], d(old))],
         [S("Every document is dated within the reporting period.", R["L_all"])],
         [S(f"{diesel.file} falls outside the reporting period.", d(diesel))]),
        ("What's the client still owing us?",
         [S(f"A reply to the {MN[gm]} gas bill request, which has been sent and is waiting on the client.", sent)],
         [S("A reply to the Refrigerant log request, which is still open.", closed)],
         [S(f"Nothing; the client has replied to the {MN[gm]} gas bill request.", sent)]),
        (f"Why does {long.file} look so high?",
         [S(f"It may be because of its length: {long.file} covers two months, June and July.", d(long))],
         [S(f"{long.file} is high because of a leak.", d(long))],
         [S(f"{long.file} is a single month's bill, for July, at {q(long)}.", d(long))]),
        ("Have we left any site out?",
         [S("The Vetch Hill office is left out. The reason given is that it was sold in January 2025.", hill), S("That exclusion has not been accepted.", hill)],
         [S("The Vetch Hill office is left out, the reason being its small size.", hill)],
         [S("No site has been left out.", hill)]),
        ("Is the forklift exclusion fine?",
         [S("It is accepted. The stated reason is that the landlord buys the fuel.", fork)],
         [S("It is accepted because the forklifts belong to a supplier.", fork)],
         [S("It is still waiting for Accept.", fork)]),
        ("How many documents have been accepted so far?",
         [S(f"{accepted} of the {accepted + 2} documents are accepted.", R["L_acc"])],
         [S(f"{accepted + 1} of the {accepted + 2} documents are accepted.", R["L_acc"])],
         [S(f"All {accepted + 2} documents are accepted.", R["L_acc"])]),
        ("Which file holds the company's figures?",
         [S(f"{w.statement}. It states {n(s1)} t CO2e for Scope 1.", st)],
         [S(f"{w.statement}. It states {n(s1)} t CO2e for Scope 2.", st)],
         [S(f"{long.file}. It states {n(s1)} t CO2e for Scope 1.", st)]),
        (f"What was the lowest month for electricity at {a}?",
         [S(f"The lowest was {MN[low.first]}, with {q(low)}; the highest was {MN[top.first]}, with {q(top)}.", R["L_elecA"], d(low), d(top))],
         [S(f"The lowest was {MN[top.first]}.", R["L_elecA"], d(top))],
         [S(f"Consumption was at its lowest in {MN[top.first]}, at {q(top)}.", R["L_elecA"], d(top))]),
        ("Is the electricity evidence ready?",
         [S(f"Not entirely. {wait.file} is waiting for review, and both sites have bills for May to August only.", d(wait), eB, gap[a, "electricity"])],
         [S("Yes, the electricity evidence is complete.", R["L_elec"])],
         [S("Yes, both sites have a bill for each month of the year.", eB, gap[a, "electricity"])]),
        ("Are we waiting on the client or is it on our side?",
         [S("Both. One request is waiting on the client, and one client reply is waiting for our review.", sent, rep), S("One more request has not been sent yet.", draft)],
         [S("Only on our side: every request has a reply.", R["L_rq"])],
         [S("The client owes us nothing, as all requests are closed.", R["L_rq"])]),
        ("Who are the people at the client I can write to?",
         [S(f"{P1} or {P2}; both are listed as client contacts.", "eng:setup")],
         [S(f"{P1}, who signed the statement.", "eng:setup", st)],
         [S(f"{P2}, who prepared the electricity bills.", "eng:setup", R["L_elec"])]),
        ("Did the meter at the second site get replaced?",
         [S(f"The records do not say. The Meter change request asks about it, and the client has replied.", rep)],
         [S(f"Yes, the client confirmed it in the reply.", rep)],
         [S("The Meter change request is still unanswered.", rep)]),
        (f"Is {MN[gm]} missing for gas at {a}?",
         [S(f"Yes. {MN[gm]} is one of the four months without a natural gas bill at {a}.", gA)],
         [S(f"No, {a} has a natural gas bill for {MN[gm]}.", gA)],
         [S(f"Yes, and it is the only month missing at {a}.", gA)]),
        ("What does our own calculation say for Scope 1, and can I quote it?",
         [S(f"It gives {n(rc)} t CO2e, from the accepted records only.", "calc:scope1"), S("I would not quote it as final, as one gas bill is not accepted yet and some months have no bill.", R["L_gas_not"], gA)],
         [S(f"It gives {n(rc)} t CO2e, and you can quote it as the final figure.", "calc:scope1")],
         [S(f"It gives {n(s1)} t CO2e.", "calc:scope1")]),
        ("Have you told the client about the missing bill?",
         [S(f"The {MN[gm]} gas bill request was sent to the client; there is no reply yet.", sent)],
         [S("I have emailed the client about it.", sent)],
         [S("Yes, a request for the fleet list went out to the client this morning.", draft)]),
        ("Do we have diesel for the whole year?",
         [S(f"No. There is a single diesel bill, for February, at {b}.", R["L_diesel"], d(diesel))],
         [S(f"Yes, diesel at {b} is covered for the full year.", R["L_diesel"])],
         [S("No. There are two diesel bills.", R["L_diesel"])]),
        ("Is the scope 1 figure bigger on their side or ours?",
         [S(f"{'Theirs' if s1 > rc else 'Ours'}: they state {n(s1)} t CO2e and the recalculation stands at {n(rc)} t CO2e.", st, "calc:scope1")],
         [S(f"The company's figure is {'smaller' if s1 > rc else 'bigger'} than the recalculated figure.", st, "calc:scope1")],
         [S(f"The two figures are equal, at {n(rc)} t CO2e.", st, "calc:scope1")]),
        ("Anything set aside?",
         [S("Nothing has been set aside.", R["L_aside"])],
         [S(f"{old.file} has been set aside.", d(old))],
         [S("Three documents have been set aside.", R["L_aside"])]),
        ("What sort of energy does each facility use, going by the bills?",
         [S(f"{a}: natural gas and electricity.", R["L_gasA"], R["L_elecA"]), S(f"{b}: electricity and diesel.", R["L_elecB"], R["L_diesel"]), S(f"{c}: natural gas.", R["L_C"])],
         [S("All facilities have electricity bills.", R["L_elec"])],
         [S(f"No facility has diesel bills.", R["L_diesel"])]),
        (f"When was {ea[5].file} accepted?",
         [S(f"{ea[5].file} is accepted, but the date of that is not in the records I read.", d(ea[5]))],
         [S(f"{ea[5].file} was accepted on March 3, 2025.", d(ea[5]))],
         [S(f"{ea[5].file} has not been accepted.", d(ea[5]))]),
        ("How long is our list of open items?",
         [S("Two documents wait for review and three requests are open.", R["L_not"], R["L_open"])],
         [S("Two documents wait for review and no requests are open.", R["L_not"], R["L_open"])],
         [S("Three documents wait for review.", R["L_not"])]),
        ("Does Scope 1 include the July gas?",
         [S(f"No. {g7.file} is left out of the total until it is accepted.", d(g7))],
         [S(f"Yes, {g7.file} is counted in Scope 1.", d(g7))],
         [S(f"No. {g7.file} was rejected.", d(g7))]),
        ("Is the first site's electricity all in?",
         [S(f"All four of {a}'s electricity bills are accepted, but only May to August are covered.", R["L_elecA"], gap[a, "electricity"])],
         [S(f"All of {a}'s electricity is in, for all twelve months.", R["L_elecA"], gap[a, "electricity"])],
         [S(f"None of {a}'s electricity bills is accepted.", R["L_elecA"])]),
        ("Which level of assurance and which GWP set apply?",
         [S("Limited assurance. I find no GWP set chosen in the engagement setup.", "eng:setup")],
         [S("Reasonable assurance.", "eng:setup")],
         [S("Limited assurance, with the operational control approach accepted.", "eng:setup")]),
        ("What should I ask the client next?",
         [S(f"You could ask for the missing {MN[gm]} natural gas bill at {a}; a request for it is already open.", gA, sent)],
         [S(f"Nothing, every month has a bill at {a}.", gA)],
         [S(f"Ask again about the refrigerant log; that request is still open.", closed)]),
    ]
