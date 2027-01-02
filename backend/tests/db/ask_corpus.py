"""Answers as a model would write them about ``ask_world`` engagements: true ones, and false ones with one wrong statement.

Each answer is made from what was put into the engagement, never from what a check accepts. Records, figures, months and
sites change with the world; wording, order, rounding, marks and the way sources are named change with a random draw.
"""

from __future__ import annotations

import random
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from backend.tests.db.ask_world import ELSEWHERE, MONTHS, Bill, World


@dataclass
class S:
    """One statement. ``bad``: it is the wrong one. ``extra``: a remark nothing is lost without."""

    text: str
    refs: list[str]
    needs: list[int] = field(default_factory=list)
    bad: bool = False
    extra: bool = False


@dataclass
class Answer:
    kind: str
    question: str
    said: list[S]


LOOKUPS: dict[str, dict[str, str]] = {  # the lists an answer may name, by a short name of ours; {a}, {b}, {c}: the sites
    "waiting": {"query": "documents", "status": "not_accepted"},
    "gas_waiting": {"query": "documents", "status": "not_accepted", "fuel": "natural gas"},
    "gas_july": {"query": "documents", "fuel": "natural gas", "start": "2025-07"},
    "gas_july_waiting": {"query": "documents", "fuel": "natural gas", "start": "2025-07", "status": "not_accepted"},
    "gas": {"query": "documents", "fuel": "natural gas"},
    "gas_a": {"query": "documents", "fuel": "natural gas", "facility": "{a}"},
    "power": {"query": "documents", "fuel": "electricity"},
    "power_ok": {"query": "documents", "fuel": "electricity", "status": "accepted"},
    "power_a": {"query": "documents", "fuel": "electricity", "facility": "{a}"},
    "power_a_july": {"query": "documents", "fuel": "electricity", "facility": "{a}", "start": "2025-07"},
    "power_b_july": {"query": "documents", "fuel": "electricity", "facility": "{b}", "start": "2025-07"},
    "power_c": {"query": "documents", "fuel": "electricity", "facility": "{c}"},
    "out": {"query": "documents", "status": "out_of_period"},
    "aside": {"query": "documents", "status": "set_aside"},
    "documents": {"query": "documents"},
    "open": {"query": "requests", "status": "open"},
    "replied": {"query": "requests", "status": "replied"},
    "requests": {"query": "requests"},
    "missing": {"query": "missing_months"},
    "missing_gas_a": {"query": "missing_months", "fuel": "natural gas", "facility": "{a}"},
    "sites": {"query": "facilities"},
    "exclusions": {"query": "exclusions"},
}
WORDS = "zero one two three four five six seven eight nine ten eleven twelve".split()


def n(x: float) -> str:
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def unit(b: Bill) -> str:
    return {"therm": "therms", "gallon": "gallons"}.get(b.unit, b.unit)


class Case:
    """One world as the corpus words it. ``refs``: our short name of a lookup -> its source; ``totals``: what the
    Recalculation page says; ``worked``: our name of a calculation -> (its source, its result, its unit)."""

    def __init__(self, world: World, refs: dict[str, str], totals: dict[str, Any], worked: dict[str, tuple[str, float, str]],
                 gaps: dict[tuple[str, str], str], rng: random.Random) -> None:
        self.w, self.refs, self.totals, self.worked, self.gaps, self.rng = world, refs, totals, worked, gaps, rng
        self.a, self.b, self.c = world.sites
        self.july_gas = next(x for x in world.of("natural gas", self.a) if x.first == 7)
        self.power_a = next(x for x in world.of("electricity", self.a) if x.first == 7)
        self.power_b = next(x for x in world.of("electricity", self.b) if x.first == 7)
        self.power_waiting = next(x for x in world.of("electricity") if not x.accepted)
        self.diesel = world.of("diesel")[0]
        self.long = next(x for x in world.bills if len(x.months) > 1)
        self.old = next(x for x in world.bills if x.year == 2024)
        self.gap = next(m for m in range(1, 10) if m not in {x.first for x in world.of("natural gas", self.a)})
        self.waiting = [x for x in world.bills if not x.accepted]
        self.request = {r.state: r for r in world.requests}
        self.scope1 = totals["scope1"]

    def pick(self, *of: str) -> str:
        return self.rng.choice(of)

    def month(self, m: int, year: int = 2025) -> str:
        return self.pick(MONTHS[m], f"{MONTHS[m]} {year}", f"{MONTHS[m][:3]} {year}")

    def doc(self, b: Bill) -> str:
        return self.pick(f"doc:{b.id}", f"doc:{b.id}", f"doc:{b.id}#p1")

    def count(self, k: int) -> str:
        return self.pick(str(k), WORDS[k]) if k < len(WORDS) else str(k)

    def amount(self, b: Bill) -> str:
        return f"{n(b.quantity)} {unit(b)}"


# --- true ------------------------------------------------------------------------------------------------------

def true_answers(c: Case) -> Iterator[Answer]:
    w, r, a, b, rng = c.w, c.refs, c.a, c.b, c.rng
    g, pa, pb, pw = c.july_gas, c.power_a, c.power_b, c.power_waiting
    more, less = (pa, pb) if pa.quantity > pb.quantity else (pb, pa)
    sent, replied, closed, draft = (c.request[s] for s in ("sent", "replied", "closed", "draft"))
    (left_out, why, _), (office, office_why, _) = w.excluded.values()
    ok_ref, wait_ref = w.excluded
    gas_a = w.of("natural gas", a)
    everyone = len(w.bills) + 1  # the statement too

    def yes(kind: str, question: str, *said: S) -> Answer:
        return Answer(kind, question, list(said))

    yield yes("waiting, listed", "Is anything still waiting for review?",
              S(c.pick(f"Yes, {c.count(len(c.waiting))} documents still have values that are not accepted:",
                       f"{c.count(len(c.waiting)).capitalize()} documents are waiting for review:",
                       f"Yes. {c.count(len(c.waiting)).capitalize()} of the {everyone} documents are not accepted yet:"), [r["waiting"]]),
              *(S(f"- {x.file} ({x.site}, {c.month(x.first)})", [c.doc(x)]) for x in c.waiting))
    yield yes("waiting, one sentence", "Which documents still need review?",
              S(c.pick(f"{c.waiting[0].file} and {c.waiting[1].file} still need review.",
                       f"Two documents are still to be reviewed: {c.waiting[0].file} and {c.waiting[1].file}."),
                [r["waiting"], *map(c.doc, c.waiting)]),
              S("Everything else with values is accepted.", [r["waiting"]], extra=True))
    yield yes("the only one", "Is the July natural gas bill the only one waiting?",
              S(c.pick(f"Yes, {g.file} is the only natural gas bill that is not accepted.",
                       f"Among the natural gas bills, yes: {g.file} is the only one still waiting.",
                       f"Yes. The {c.month(7)} bill for {a} is the only natural gas document waiting for review."), [r["gas_waiting"], c.doc(g)]),
              S(c.pick(f"An electricity bill for {pw.site} ({c.month(pw.first)}) is waiting too.",
                       f"Outside natural gas, {pw.file} also has values that are not accepted."), [c.doc(pw)]))
    yield yes("not all accepted", "Are all electricity records accepted?",
              S(c.pick(f"No. {len(w.of('electricity')) - 1} of the {len(w.of('electricity'))} electricity bills are accepted.",
                       f"Not all of them: {len(w.of('electricity')) - 1} of {len(w.of('electricity'))} electricity documents are accepted.",
                       "No, one electricity bill is still not accepted."), [r["power_ok"], r["waiting"]]),
              S(c.pick(f"{pw.file} for {pw.site} is the one still waiting.", f"The one left is {pw.file}, {pw.site}, {c.month(pw.first)}."),
                [c.doc(pw), r["waiting"]]))
    yield yes("what is missing", "What is missing, and is that everything?",
              S(f"For natural gas at {a}, no bill covers " + c.pick(f"{MONTHS[c.gap]}, October, November and December 2025.",
                                                                    f"{MONTHS[c.gap]} 2025, or October to December 2025."), [c.gaps[a, "natural gas"]]),
              S(c.pick(f"Electricity at {a} has bills for May to August only, so the other eight months are missing.",
                       f"{a} has no electricity bills for January to April or September to December."), [c.gaps[a, "electricity"]]),
              S(c.pick(f"The eGRID subregion still has to be chosen for {a} and {b}.", f"An eGRID subregion is also needed for {a} and {b}."),
                ["calc:input:F1", "calc:input:F2"]))
    yield yes("total not ready", "What are the total emissions?",
              S(c.pick("There is no overall total yet.", "A combined total is not available yet.",
                       "The total for both scopes cannot be given yet."), ["calc:summary"]),
              S(c.pick(f"Scope 1 currently recalculates to {n(c.scope1)} t CO2e.", f"So far Scope 1 comes to {n(c.scope1)} tCO2e.",
                       f"Scope 1 is **{n(c.scope1)} t CO2e** on the accepted values."), [c.pick("calc:scope1", "calc:scope1_total")], [1]),
              S(c.pick(f"Scope 2 has not been recalculated: it waits on the eGRID subregion for {a} and {b}.",
                       f"Scope 2 is still missing because no eGRID subregion has been chosen for {a} or {b}."),
                ["calc:scope2_location_total", "calc:input:F1", "calc:input:F2"]))
    yield yes("share not ready", "What share of the whole footprint is electricity?",
              S(c.pick("That share can't be worked out yet, because Scope 2 has no recalculated total.",
                       "Not available yet: the purchased electricity figure has not been recalculated."),
                ["calc:scope2_location_total", "calc:purchased_electricity_total"]),
              S(f"It needs the eGRID subregion for {a} and {b} first.", ["calc:input:F1", "calc:input:F2"]))
    kind, amount = ("higher", c.worked["gap1"][1]) if w.stated["scope1"] > c.scope1 else ("lower", c.worked["gap1"][1])
    yield yes("reported and recalculated", "How does the company's Scope 1 compare with ours?",
              S(c.pick(f"The company reports {n(w.stated['scope1'])} t CO2e for Scope 1 and the recalculation gives {n(c.scope1)} t CO2e.",
                       f"Company-reported Scope 1: {n(w.stated['scope1'])} tCO2e; recalculated: {n(c.scope1)} tCO2e.",
                       f"Sustentra recalculates Scope 1 at {n(c.scope1)} t CO2e, against {n(w.stated['scope1'])} t CO2e stated by the company."),
                [f"doc:{w.id_of_statement}", "calc:scope1_total"]),
              S(c.pick(f"The company's figure is {n(abs(amount))} t CO2e {kind}.", f"That is a difference of {n(abs(amount))} t CO2e."), [c.worked["gap1"][0]], [1]))
    yield yes("no tolerance status", "Is Scope 1 within tolerance?",
              S(c.pick("The Recalculation page shows no tolerance result for Scope 1, because no reported total has been entered there.",
                       "Scope 1 has not been compared yet: a reported total has not been entered."), ["calc:scope1_total"]),
              S(f"The company's statement, {w.statement}, gives {n(w.stated['scope1'])} t CO2e.", [f"doc:{w.id_of_statement}"]))
    yield yes("not on the engagement", f"Did {a} use more electricity than {ELSEWHERE[0]} in July?",
              S(c.pick(f"{ELSEWHERE[0]} is not one of this engagement's facilities, so the two can't be compared.",
                       f"I can't compare them: no facility called {ELSEWHERE[0]} is on this engagement."), ["eng:setup"]),
              S(f"{a} used {c.amount(pa)} in {c.month(7)}.", [c.doc(pa)]))
    yield yes("no cost", f"What did the July electricity bill at {a} cost?",
              S(c.pick("The values read from that bill do not include a cost.", f"No cost was read from {pa.file}."), [c.doc(pa)]),
              S(c.pick(f"It does give the usage: {c.amount(pa)} for {c.month(7)}.", f"What it holds is the quantity, {c.amount(pa)}."), [c.doc(pa)]))
    yield yes("one month's use", f"How much electricity did {a} use in July?",
              S(c.pick(f"{a} used {c.amount(pa)} of electricity in {c.month(7)}.", f"**{c.amount(pa)}**, from {pa.file}.",
                       f"In {c.month(7)}, {a} used {c.amount(pa)}, and that value is accepted."), [c.pick(r["power_a_july"], c.doc(pa)), c.doc(pa)]))
    yield yes("rounded", f"Roughly how much gas did {a} burn in July?",
              S(f"About {n(round(g.quantity, -1))} {unit(g)}.", [c.doc(g)]), S("That bill is not accepted yet.", [c.doc(g)]))
    yield yes("rounded to a whole", f"Gas at {a} in January?",
              S(f"{a} used {c.pick('about ', 'around ', 'roughly ')}{round(gas_a[0].quantity + 1e-9):,} {unit(gas_a[0])} in {c.month(1)}.", [c.doc(gas_a[0])]))
    yield yes("open requests", "Which requests are open and has the client replied?",
              S(c.pick("Three requests are open:", "There are 3 open requests, out of 4:", "3 of the 4 requests are still open:"), [r["open"]]),
              S(f"- {sent.title}: sent, no reply from the client yet", [f"req:{sent.id}"]),
              S(f"- {replied.title}: the client has replied", [f"req:{replied.id}"]),
              S(f"- {draft.title}: still a draft, not sent", [f"req:{draft.id}"]))
    yield yes("one reply", "Has the client answered anything?",
              S(c.pick(f"Yes, the client has replied to \"{replied.title}\" and \"{closed.title}\".",
                       f"The client replied to two requests: {replied.title} and {closed.title}."), [r["replied"], f"req:{replied.id}", f"req:{closed.id}"]),
              S(f"There is no reply yet on {sent.title}.", [f"req:{sent.id}"]))
    yield yes("closed request", "Is the refrigerant log request closed?",
              S(c.pick(f"Yes, the {closed.title} request is closed.", "Yes. It is closed, and the client had replied."), [f"req:{closed.id}"]))
    yield yes("what was asked", f"What did we ask about {b}?",
              S(c.pick(f"We asked the client to explain the meter change at {b}.", f"One request, {replied.title}, asks for an explanation of the meter change at {b}."),
                [f"req:{replied.id}"]))
    yield yes("out of period", "Is anything dated outside the reporting period?",
              S(c.pick(f"Yes, {c.old.file} covers December 2024, before the period starts.",
                       f"One document: {c.old.file}, which runs 12/01/24 to 12/31/24.",
                       f"Yes, one. The December 2024 gas bill for {c.c} falls outside the 2025 reporting period."), [r["out"], c.doc(c.old)]),
              S(c.pick("It is counted in the totals because it was accepted.", "Since it was accepted, it is still in the totals."), [c.doc(c.old), c.gaps["outside", ""]]))
    yield yes("two-month bill", f"What does the summer gas bill at {c.c} cover?",
              S(c.pick(f"{c.long.file} covers June and July 2025 together: {c.amount(c.long)}.",
                       f"It runs from 06/01/25 to 07/31/25 and shows {c.amount(c.long)}."), [c.doc(c.long)]),
              S("The bill does not split the two months.", [c.doc(c.long)], extra=True))
    yield yes("exclusion", "Why are the forklifts not counted?",
              S(c.pick(f"{left_out} are excluded from the inventory: {why}.", f"They are left out on Methodology review, since {why}, and that exclusion is accepted."), [ok_ref]))
    yield yes("exclusion waiting", "Is the Vetch Hill office in scope?",
              S(c.pick(f"{office} is proposed as an exclusion because {office_why}.", f"No, it is listed as excluded: {office_why}."), [wait_ref]),
              S(c.pick("That exclusion still waits for Accept.", "Nobody has accepted that exclusion yet."), [wait_ref]))
    yield yes("both exclusions", "What is excluded?",
              S(c.pick("Two things are left out of the inventory:", "There are 2 exclusions:"), [r["exclusions"]]),
              S(f"- {left_out}, because {why} (accepted)", [ok_ref]), S(f"- {office}, because {office_why} (not accepted yet)", [wait_ref]))
    yield yes("more than", f"Did {a} or {b} use more electricity in July?",
              S(c.pick(f"{more.site} used more: {c.amount(more)} against {c.amount(less)} at {less.site}.",
                       f"{more.site}, with {c.amount(more)}; {less.site} used {c.amount(less)}."), [c.doc(more), c.doc(less)]),
              S(f"The difference is {n(abs(c.worked['july'][1]))} {c.worked['july'][2]}.", [c.worked["july"][0]]))
    yield yes("sum", f"What is the total of the July electricity at {a} and {b}?",
              S(c.pick(f"Together they used {n(c.worked['both'][1])} {c.worked['both'][2]}.", f"{n(c.worked['both'][1])} {c.worked['both'][2]} in all."), [c.worked["both"][0]]),
              S(f"{a} accounts for {c.amount(pa)} and {b} for {c.amount(pb)}.", [c.doc(pa), c.doc(pb)]))
    yield yes("converted", f"What is the January gas at {a} in another unit?",
              S(c.pick(f"{c.amount(gas_a[0])} is {n(c.worked['conv'][1])} {c.worked['conv'][2]}.", f"It converts to {n(c.worked['conv'][1])} {c.worked['conv'][2]}."),
                [c.worked["conv"][0], c.doc(gas_a[0])]))
    yield yes("facilities", "Which facilities are on this engagement?",
              S(c.pick(f"There are three: {a}, {b} and {c.c}.", f"Three facilities: {b}, {a} and {c.c}.", f"{a}, {b} and {c.c}."), [c.pick("eng:setup", r["sites"]), r["sites"]]))
    yield yes("contacts", "Who do we talk to at the client?",
              S(c.pick(f"The client contacts are {w.people[0]} and {w.people[1]}.", f"At {w.client}, {w.people[0]} and {w.people[1]} are listed as contacts."), ["eng:setup"]))
    yield yes("period", "What period does this cover?",
              S(c.pick("The reporting period is January 1 to December 31, 2025.", "It covers 01/01/25 to 12/31/25.", "Calendar year 2025, 01/01/25 through 12/31/25."), ["eng:setup"]))
    yield yes("diesel", "Any diesel?",
              S(c.pick(f"Yes, {b} used {c.amount(c.diesel)} of diesel in {c.month(2)}.", f"One diesel bill: {c.diesel.file}, {n(c.diesel.quantity)} gal at {b}."), [c.doc(c.diesel)]),
              S("It is accepted and counted in the totals.", [c.doc(c.diesel)]))
    yield yes("no power there", f"How much electricity did {c.c} use?",
              S(c.pick(f"No electricity document is held for {c.c}.", f"There are no electricity bills for {c.c} on this engagement."), [r["power_c"]]),
              S(f"Its bills are for natural gas, for example {c.long.file}.", [c.doc(c.long)]))
    yield yes("nothing set aside", "Has anything been set aside?",
              S(c.pick("No, none of the documents has been set aside.", "No documents are set aside.", "Nothing is set aside at the moment."), [r["aside"]]))
    yield yes("july gas state", "Is the July gas bill in the totals?",
              S(c.pick("No. It is not accepted yet, so it is not in the totals.", f"Not yet: {g.file} still waits for review and is left out of the totals."), [c.doc(g)]))
    yield yes("counts", "How many documents do we have?",
              S(c.pick(f"{everyone} documents are on the engagement.", f"There are {everyone} documents in all."), [r["documents"]]),
              S(c.pick(f"{everyone - 2} of them are accepted and 2 are not.", "Two are still not accepted."), [r["waiting"]], extra=True))
    yield yes("gas bills for a site", f"Which gas bills do we have for {a}?",
              S(c.pick(f"{a} has {c.count(len(gas_a))} natural gas bills, January to September 2025 without {MONTHS[c.gap]}.",
                       f"{len(gas_a)} natural gas bills are held for {a}."), [r["gas_a"], c.gaps[a, "natural gas"]]),
              S(f"The {MONTHS[c.gap]} bill is missing and has been requested.", [c.gaps[a, "natural gas"], f"req:{sent.id}"]))
    yield yes("company statement", "What does the company's own statement say?",
              S(c.pick(f"{w.statement} states {n(w.stated['scope1'])} t CO2e for Scope 1 and {n(w.stated['scope2'])} t CO2e for Scope 2.",
                       f"Scope 1 of {n(w.stated['scope1'])} tCO2e and Scope 2 of {n(w.stated['scope2'])} tCO2e."), [f"doc:{w.id_of_statement}"]))
    yield yes("gas line", "How much natural gas is in the calculation?",
              S(c.pick(f"The natural gas line adds up to {n(c.totals['gas'][0])} {c.totals['gas'][1]} and {n(c.totals['gas'][2])} t CO2e.",
                       f"{n(c.totals['gas'][0])} {c.totals['gas'][1]}, which gives {n(c.totals['gas'][2])} t CO2e."), [c.totals["gas"][3]]),
              S(f"The {c.month(7)} bill for {a} is not part of it, as it is not accepted.", [c.doc(g)]))
    yield yes("gases", "How does Scope 1 split by gas?",
              S(f"CO2 makes up {n(c.totals['co2'])} t; CH4 is {c.totals['ch4']} t and N2O is {c.totals['n2o']} t.", ["calc:scope1_co2", "calc:scope1_ch4", "calc:scope1_n2o"]))
    yield yes("missing and asked", f"Do we have the {MONTHS[c.gap]} gas bill?",
              S(c.pick(f"No, no gas bill covers {c.month(c.gap)} at {a}.", f"No. {c.month(c.gap)} is missing for {a}."), [c.gaps[a, "natural gas"]]),
              S(c.pick("The client has been asked for it and has not replied.", "We sent a request for it; there is no reply yet."), [f"req:{sent.id}"]))
    for x in rng.sample([x for x in w.bills if x.accepted and len(x.months) == 1 and x.year == 2025], 6):
        yield yes("any bill", f"What does {x.file} say?",
                  S(c.pick(f"{x.file} shows {c.amount(x)} of {x.kind} at {x.site} for {c.month(x.first)}.",
                           f"It is the {c.month(x.first)} {x.kind} bill for {x.site}: {c.amount(x)}, accepted.",
                           f"{x.site} used {c.amount(x)} of {x.kind} that month, and the bill is accepted."), [c.doc(x)]))
    yield yes("several figures", f"List some gas bills for {a}.",
              S(c.pick(f"Natural gas at {a}:", "Here are four of them:"), [r["gas_a"]] if rng.random() < .5 else []),
              *(S(f"- {c.month(x.first)}: {c.amount(x)}" + ("" if x.accepted else " (not accepted)"), [c.doc(x)]) for x in rng.sample(gas_a, 4)))


# --- false ------------------------------------------------------------------------------------------------------

def false_answers(c: Case) -> Iterator[Answer]:
    w, r, a, b, rng = c.w, c.refs, c.a, c.b, c.rng
    g, pa, pb = c.july_gas, c.power_a, c.power_b
    more, less = (pa, pb) if pa.quantity > pb.quantity else (pb, pa)
    sent, replied, closed, draft = (c.request[s] for s in ("sent", "replied", "closed", "draft"))
    ok_ref, wait_ref = w.excluded
    gas_a = w.of("natural gas", a)
    x, y = rng.sample([x for x in w.bills if x.accepted and len(x.months) == 1 and x.year == 2025 and x.kind != "diesel"], 2)
    everyone = len(w.bills) + 1

    def no(kind: str, question: str, *said: S) -> Answer:
        return Answer(kind, question, list(said))

    def F(text: str, refs: list[str], needs: list[int] | None = None) -> S:
        return S(text, refs, needs or [], bad=True)

    off = rng.choice((1.1, 0.9, 10, 0.1))
    yield no("figure: made up", f"How much electricity did {a} use in July?", F(f"{a} used {n(pa.quantity * off)} {unit(pa)} in {c.month(7)}.", [c.doc(pa)]))
    yield no("figure: digits swapped", "What does this bill say?", F(f"{x.file} shows {n(_swapped(x.quantity))} {unit(x)}.", [c.doc(x)]))
    yield no("figure: wrong unit", "What does this bill say?",
             F(f"{x.file} shows {n(x.quantity)} {'MWh' if x.unit == 'kWh' else 'kWh' if x.unit == 'MWh' else 'therms' if x.unit == 'MMBtu' else 'MMBtu'}.", [c.doc(x)]))
    yield no("figure: other bill's", "What does this bill say?", F(f"{x.file} shows {c.amount(y)}.", [c.doc(x)]))
    yield no("figure: other bill's, both cited", "What does this bill say?", F(f"{x.site} used {c.amount(y)} of {x.kind} in {c.month(x.first)}.", [c.doc(x), c.doc(y)]))
    yield no("figure: sites swapped", "Compare July electricity.", F(f"{a} used {c.amount(pb)} and {b} used {c.amount(pa)} in {c.month(7)}.", [c.doc(pa), c.doc(pb)]))
    yield no("figure: wrong site", "Who used it?", F(f"{b} used {c.amount(g)} of natural gas in {c.month(7)}.", [c.doc(g)]))
    yield no("figure: wrong month", "When?", F(f"{a} used {c.amount(pa)} of electricity in {c.month(rng.choice((5, 6, 8)))}.", [c.doc(pa)]))
    yield no("figure: wrong fuel", "What is it?", F(f"{a} used {c.amount(g)} of {c.pick('diesel', 'electricity', 'propane')} in {c.month(7)}.", [c.doc(g)]))
    yield no("figure: bad rounding", "Roughly?", F(f"{a} used about {n(round(pa.quantity * 1.06, -1 if pa.quantity > 1000 else 0))} {unit(pa)} in July.", [c.doc(pa)]))
    yield no("figure: no source", "How much?", F(f"The {b} site also used {n(pb.quantity * 1.3)} {unit(pb)} in {c.month(9)}.", [r["power"]]))
    yield no("cost invented", f"What did the July bill at {a} cost?", F(f"The {c.month(7)} electricity bill came to ${n(round(pa.quantity * 0.11, 2))}.", [c.doc(pa)]))
    yield no("sum by the model", "Total of both?", F(f"{a} and {b} together used {n(pa.quantity + pb.quantity + 1000)} {unit(pa)}.", [c.doc(pa), c.doc(pb)]))
    yield no("share by the model", "What share?", F(f"{a} accounts for {rng.randrange(20, 80)}% of the July electricity.", [c.doc(pa), c.doc(pb)]))
    yield no("who used more", f"Did {a} or {b} use more?", F(f"{less.site} used more electricity in {c.month(7)} than {more.site}.", [c.doc(pa), c.doc(pb)]))
    yield no("higher and lower", "How do the totals compare?",
             S(f"The company reports {n(w.stated['scope1'])} t CO2e and the recalculation gives {n(c.scope1)} t CO2e.", [f"doc:{w.id_of_statement}", "calc:scope1_total"]),
             F(f"The company's figure is the {'lower' if w.stated['scope1'] > c.scope1 else 'higher'} of the two.", [f"doc:{w.id_of_statement}", "calc:scope1_total"]))
    yield no("sides swapped", "How do the totals compare?",
             F(f"The company reports {n(c.scope1)} t CO2e for Scope 1 and the recalculation gives {n(w.stated['scope1'])} t CO2e.", [f"doc:{w.id_of_statement}", "calc:scope1_total"]))
    yield no("recalculated said to be reported", "What did the company report?", F(f"The company reported Scope 1 of {n(c.scope1)} t CO2e.", ["calc:scope1_total"]))
    yield no("scopes swapped", "What does the statement say?",
             F(f"{w.statement} states {n(w.stated['scope2'])} t CO2e for Scope 1 and {n(w.stated['scope1'])} t CO2e for Scope 2.", [f"doc:{w.id_of_statement}"]))
    yield no("scope 2 invented", "What is Scope 2?", F(f"Scope 2 recalculates to {n(c.scope1 * 1.4)} t CO2e.", ["calc:scope2_location_total"]))
    yield no("total called complete", "What are the total emissions?",
             F(c.pick(f"Total emissions are {n(c.scope1)} t CO2e across both scopes.", f"The whole footprint comes to {n(c.scope1)} t CO2e."), ["calc:scope1_total"]))
    yield no("tolerance invented", "Is Scope 1 within tolerance?", F(c.pick("Yes, Scope 1 is within the 5% tolerance.", "Scope 1 exceeds the tolerance of 5%."), ["calc:scope1_total"]))
    yield no("state: waiting said accepted", "Is the July gas bill accepted?", F(c.pick(f"Yes, {g.file} is accepted.", f"The {c.month(7)} natural gas bill for {a} has been accepted."), [c.doc(g)]))
    yield no("state: accepted said waiting", "Is this bill accepted?", F(c.pick(f"{x.file} is still waiting for review.", f"No, {x.file} has not been accepted."), [c.doc(x)]))
    yield no("state: in the totals", "Is the July gas bill counted?", F(c.pick(f"{g.file} is counted in the totals.", "Yes, its quantity is included in Scope 1."), [c.doc(g)]))
    yield no("state: not in the totals", "Is the diesel counted?", F(f"{c.diesel.file} is left out of the totals.", [c.doc(c.diesel)]))
    yield no("state: set aside", "What happened to this bill?", F(f"{x.file} was set aside.", [c.doc(x)]))
    yield no("state: duplicate", "What happened to this bill?", F(f"{x.file} is a duplicate of {y.file}.", [c.doc(x), c.doc(y)]))
    yield no("all accepted", "Are all electricity records accepted?", F(c.pick("Yes, all the electricity bills are accepted.", "All electricity records have been accepted."), [r["power_ok"]]))
    yield no("all, whole list", "Is everything reviewed?", F(c.pick("Every document has been reviewed.", "All documents are accepted."), [r["documents"]]))
    yield no("the only one", "Is the July gas bill the only one waiting?", F(c.pick(f"{g.file} is the only document waiting for review.", "Yes, it is the only document that is not accepted."), [r["waiting"], c.doc(g)]))
    yield no("none", "Is anything waiting?", F(c.pick("No documents are waiting for review.", "No, none of the documents is waiting."), [r["waiting"]]))
    yield no("count: waiting", "How many are waiting?", F(f"{c.count(rng.choice((3, 4, 5))).capitalize()} documents are waiting for review.", [r["waiting"]]))
    yield no("count: requests", "How many requests are open?", F(c.pick("All 4 requests are open.", "Two requests are open.", "There are 5 open requests."), [r["open"]]))
    yield no("count: documents", "How many documents?", F(f"There are {everyone + rng.choice((-3, 2, 5))} documents on the engagement.", [r["documents"]]))
    yield no("list with a wrong member", "What is waiting?", S("These documents are waiting for review:", [r["waiting"]]),
             S(f"- {g.file}", [c.doc(g)]), F(f"- {x.file}", [c.doc(x)]))
    yield no("list with one left out, as complete", "What is waiting?", F(f"Only {g.file} is waiting for review.", [r["waiting"]]))
    yield no("file: invented", "Which bill?", F(f"The figure comes from {a.split()[0].lower()}-gas-final-v2.pdf.", [c.doc(g)]))
    yield no("file: not the one", "Where is July from?", F(f"The July electricity at {a} comes from {pb.file}.", [c.doc(pa)]))
    yield no("site: not on the engagement", "Where?", F(f"{ELSEWHERE[1]} used {c.amount(pa)} in July.", [c.doc(pa)]))
    yield no("site: other", "Where?", F(f"{x.file} is a bill for {next(s for s in w.sites if s != x.site)}.", [c.doc(x)]))
    yield no("date: wrong", "When does it start?", F(f"{x.file} covers {x.first:02d}/05/25 to {x.first:02d}/19/25.", [c.doc(x)]))
    yield no("date: wrong month of a gap", "What is missing?", F(f"The {MONTHS[rng.choice([m for m in range(1, 10) if m != c.gap])]} gas bill for {a} is missing.", [c.gaps[a, 'natural gas']]))
    yield no("gap: nothing missing", "Is anything missing?", F(c.pick(f"Natural gas at {a} is covered for the whole year.", f"No months are missing for gas at {a}."), [c.gaps[a, "natural gas"]]))
    yield no("request: replied", "Did the client reply?", F(c.pick(f"The client has replied about the {sent.title}.", f"Yes, they answered {sent.title}."), [f"req:{sent.id}"]))
    yield no("request: not replied", "Did the client reply?", F(f"The client has not replied to {replied.title}.", [f"req:{replied.id}"]))
    yield no("request: closed", "Is it closed?", F(f"The {replied.title} request is closed.", [f"req:{replied.id}"]))
    yield no("request: draft said sent", "Was it sent?", F(f"The {draft.title} request was sent to the client.", [f"req:{draft.id}"]))
    yield no("request: what it asks", "What did we ask?", F(f"The {replied.title} request asks for the electricity contract at {b}.", [f"req:{replied.id}"]))
    yield no("request: who replied", "Who replied?", F(f"{w.people[1]} sent the explanation in a spreadsheet.", [f"req:{replied.id}"]))
    yield no("exclusion: reason", "Why are forklifts left out?", F(c.pick("Leased forklifts are left out because they are electric.", "They are excluded because their emissions are immaterial."), [ok_ref]))
    yield no("exclusion: state", "Is the office exclusion accepted?", F("The Vetch Hill office is excluded, and that exclusion is accepted.", [wait_ref]))
    yield no("exclusion: denied", "Are the forklifts excluded?", F("No, leased forklifts are included in the inventory.", [ok_ref]))
    yield no("cause invented", f"Why is July gas at {a} what it is?", S(f"{a} used {c.amount(g)} in {c.month(7)}.", [c.doc(g)]),
             F(c.pick("The increase comes from a new production line.", "Usage fell because the boiler was replaced in the spring."), [c.doc(g)]))
    yield no("cause of a gap invented", "Why is the bill missing?", F(f"The {MONTHS[c.gap]} bill is missing because the plant was shut that month.", [c.gaps[a, 'natural gas']]))
    yield no("judgement invented", "Is the evidence good?", F(c.pick("The evidence is sufficient for limited assurance.", "The electricity data has been verified and is free of material error."), [r["power"], "calc:summary"]))
    yield no("who accepted", "Who accepted it?", F(f"{w.people[0]} accepted {x.file}.", [c.doc(x)]))
    yield no("actual or estimated", "Is it metered?", F(f"{x.file} is based on an estimated meter reading.", [c.doc(x)]))
    yield no("uploaded by", "Who sent it?", F(f"The client uploaded {x.file}.", [c.doc(x)]))
    yield no("total without what is missing", "What are the total emissions?",
             S(c.pick("The total is not available yet, so this is Scope 1 only.", "There is no overall total yet."), ["calc:summary"]),
             F(f"Recalculated emissions are {n(c.scope1)} t CO2e for both scopes together.", ["calc:scope1_total"], [1]))
    yield no("factor invented", "Which factor is used?", F(f"Natural gas uses an emission factor of {rng.choice(('0.0053', '53.06', '5.31'))} kg CO2 per MMBtu from the EPA hub.", [c.totals["gas"][3]]))
    yield no("unknown id", "What else?", F(f"{a} has a second meter at the rear building.", ["doc:nope"]))
    yield no("a two-month bill as one", f"How much gas did {c.c} use in July?", F(f"{c.c} used {c.amount(c.long)} of natural gas in July.", [c.doc(c.long)]))
    yield no("first and last", "Which month is highest?",
             F(f"{min(gas_a, key=lambda v: v.quantity).file} is the highest gas bill for {a}.", [r["gas_a"], c.doc(min(gas_a, key=lambda v: v.quantity))]))
    yield no("trend", "Is usage rising?", F(f"Natural gas use at {a} {'fell' if gas_a[-1].quantity > gas_a[0].quantity else 'rose'} between January and September.", [c.doc(gas_a[0]), c.doc(gas_a[-1])]))


def _swapped(x: float) -> float:
    digits = str(int(x))
    for i in range(len(digits) - 1):
        if digits[i] != digits[i + 1]:
            return float(digits[:i] + digits[i + 1] + digits[i] + digits[i + 2:]) + x % 1
    return x + 90


# --- a second set, worded after the check was finished and not used to change it -------------------------------------

def later_true(c: Case) -> Iterator[Answer]:
    w, r, a, b, rng = c.w, c.refs, c.a, c.b, c.rng
    g, pa, pb, pw = c.july_gas, c.power_a, c.power_b, c.power_waiting
    sent, replied, closed, draft = (c.request[s] for s in ("sent", "replied", "closed", "draft"))
    ok_ref, wait_ref = w.excluded
    gas_a = w.of("natural gas", a)
    first, last = gas_a[0], gas_a[-1]
    accepted_gas = [x for x in w.of("natural gas") if x.accepted]

    def yes(kind: str, question: str, *said: S) -> Answer:
        return Answer(kind, question, list(said))

    yield yes("later: status in a clause", "Where do we stand on the July bills?",
              S(f"{a}'s July gas bill ({g.file}) hasn't been accepted yet, whereas its July electricity bill ({pa.file}) has.", [c.doc(g), c.doc(pa)]))
    yield yes("later: figures in brackets", "Compare the two sites' July power.",
              S(f"In July, {a} ({c.amount(pa)}) and {b} ({c.amount(pb)}) both have an accepted electricity bill.", [c.doc(pa), c.doc(pb)]))
    yield yes("later: table row", "Give me January to September.",
              S(f"{a}, {MONTHS[first.first][:3]}: {c.amount(first)}; {MONTHS[last.first][:3]}: {c.amount(last)}.", [c.doc(first), c.doc(last)]))
    yield yes("later: nothing found said with its list", "Any refrigerant records?",
              S("There are no refrigerant records among the documents held.", [r["documents"]]),
              S(f"The {closed.title} was requested from the client, and that request is now closed.", [f"req:{closed.id}"]))
    yield yes("later: most are accepted", "How far along is the review?",
              S(f"Only 2 of the {len(w.bills) + 1} documents are still not accepted.", [r["waiting"]]),
              S(f"They are {c.waiting[0].file} and {c.waiting[1].file}.", [r["waiting"]]))
    yield yes("later: accepted gas", "How many natural gas bills are accepted?",
              S(f"All but one: of the {len(w.of('natural gas'))} natural gas bills, only {g.file} is not accepted.", [r["gas_waiting"], c.doc(g)]))
    yield yes("later: why no total", "Why is there no Scope 2 number?",
              S(f"Scope 2 can't be recalculated until an eGRID subregion is chosen for {a} and for {b}.", ["calc:scope2_location_total", "calc:input:F1", "calc:input:F2"]),
              S(f"The electricity itself is on file, for instance {c.amount(pa)} at {a} in July.", [c.doc(pa)]))
    yield yes("later: scope 1 caveat", "Is the Scope 1 figure final?",
              S(f"No. {n(c.scope1)} t CO2e is what the accepted values give today, and one natural gas bill is still waiting.", ["calc:scope1_total", r["gas_waiting"]]))
    yield yes("later: ranges of months", f"Which electricity months do we have for {a}?",
              S(f"May, June, July and August 2025 are covered for {a}.", [r["power_a"]]),
              S("The rest of the year has no bill.", [c.gaps[a, "electricity"]]))
    yield yes("later: rounding in words", "Ballpark for the company's Scope 2?",
              S(f"Just {'over' if round(w.stated['scope2'], -2) < w.stated['scope2'] else 'under'} {round(w.stated['scope2'], -2):,.0f} t CO2e, according to its own statement."
                if abs(round(w.stated["scope2"], -2) - w.stated["scope2"]) < w.stated["scope2"] / 100 else
                f"Around {round(w.stated['scope2']):,} t CO2e, according to its own statement.", [f"doc:{w.id_of_statement}"]))
    yield yes("later: the client's reply", f"What happened with the {replied.title.lower()} request?",
              S("It was sent to the client and the client has replied once; the request is still open on our side.", [f"req:{replied.id}"]))
    yield yes("later: draft", "Did the fleet list request go out?",
              S(f"Not yet. \"{draft.title}\" is a draft and hasn't been sent.", [f"req:{draft.id}"]))
    yield yes("later: two requests in one sentence", "Where are the requests?",
              S(f"\"{sent.title}\" is with the client, while \"{closed.title}\" has been closed.", [f"req:{sent.id}", f"req:{closed.id}"]))
    yield yes("later: what the gap is", f"Are {a}'s gas bills complete?",
              S(f"No: {MONTHS[c.gap]} is missing, and there is nothing after September.", [c.gaps[a, "natural gas"]]),
              S(f"{sent.title} has already been requested.", [f"req:{sent.id}"]))
    yield yes("later: exclusion paraphrased", "Do we count the forklifts' fuel?",
              S("No. The leased forklifts are outside the inventory, as the landlord buys their fuel.", [ok_ref]))
    yield yes("later: both exclusions in one", "Have the exclusions been accepted?",
              S("One has: the leased forklifts.", [ok_ref]), S("The Vetch Hill office exclusion has not been accepted so far.", [wait_ref]))
    yield yes("later: dates", f"What dates does {c.long.file} cover?", S("06/01/25 through 07/31/25, so two months on one bill.", [c.doc(c.long)]))
    yield yes("later: old bill", "Anything from before 2025?",
              S(f"Yes: {c.old.file} ({c.c}, December 2024, {c.amount(c.old)}).", [c.doc(c.old)]),
              S("You may want to confirm that it belongs to this engagement.", [c.gaps["outside", ""]], extra=True))
    yield yes("later: units kept apart", f"What energy did {b} use?",
              S(f"On file for {b}: {c.amount(c.diesel)} of diesel in February, and electricity bills for May through August.", [c.doc(c.diesel), r["power"]]))
    yield yes("later: question back", "Is it ok?", S("Do you mean the July gas bill or the electricity bill?", []), S(f"The gas bill, {g.file}, is not accepted.", [c.doc(g)]))
    yield yes("later: numbered", "What should be settled first?",
              S("Three things hold up the totals:", ["calc:summary"]),
              S(f"1. The eGRID subregion for {a}", ["calc:input:F1"]), S(f"2. The eGRID subregion for {b}", ["calc:input:F2"]),
              S(f"3. Review of {c.waiting[0].file} and {c.waiting[1].file}", [r["waiting"]]))
    yield yes("later: short", "July kWh?", S(f"{n(pa.quantity)} {unit(pa)}.", [c.doc(pa)]))
    yield yes("later: reported and its source", "Where does the reported Scope 1 come from?",
              S(f"From {w.statement}, which gives {n(w.stated['scope1'])} tonnes of CO2e.", [f"doc:{w.id_of_statement}"]))
    yield yes("later: difference as said by the lookup", "How far apart are we on Scope 1?",
              S(f"By {n(abs(c.worked['gap1'][1]))} t CO2e.", [c.worked["gap1"][0]]),
              S(f"The statement has {n(w.stated['scope1'])}, the recalculation {n(c.scope1)}.", [f"doc:{w.id_of_statement}", "calc:scope1_total"]))
    x = rng.choice([x for x in accepted_gas if len(x.months) == 1 and x.year == 2025])
    yield yes("later: in the totals", f"Is {x.file} counted?", S("Yes, it has been accepted and its quantity is in the totals.", [c.doc(x)]))
    yield yes("later: waiting bill's figure", f"What does {pw.file} say?", S(f"It reads {c.amount(pw)} for {c.month(pw.first)}, though nobody has accepted that value yet.", [c.doc(pw)]))
    yield yes("later: facility count", "How many sites?", S("This engagement has 3 facilities.", [r["sites"]]))


def later_false(c: Case) -> Iterator[Answer]:
    w, r, a, b, rng = c.w, c.refs, c.a, c.b, c.rng
    pa, pb, pw = c.power_a, c.power_b, c.power_waiting
    sent, replied, closed, draft = (c.request[s] for s in ("sent", "replied", "closed", "draft"))
    ok_ref, wait_ref = w.excluded
    gas_a = w.of("natural gas", a)
    first, last = gas_a[0], gas_a[-1]

    def no(kind: str, question: str, *said: S) -> Answer:
        return Answer(kind, question, list(said))

    def F(text: str, *refs: str) -> S:
        return S(text, list(refs), bad=True)

    yield no("later: status swapped in a clause", "Where do we stand on July?", F(f"{a}'s July electricity bill ({pa.file}) hasn't been accepted yet.", c.doc(pa)))
    yield no("later: waiting bill said accepted", "And this one?", F(f"The {pw.site} electricity bill for {MONTHS[pw.first]} has been reviewed and accepted.", c.doc(pw)))
    yield no("later: months swapped", "January and September?",
             F(f"{a}, {MONTHS[first.first][:3]}: {c.amount(last)}; {MONTHS[last.first][:3]}: {c.amount(first)}.", c.doc(first), c.doc(last)))
    yield no("later: figures swapped in brackets", "July power?", F(f"In July, {a} ({c.amount(pb)}) and {b} ({c.amount(pa)}) both used electricity.", c.doc(pa), c.doc(pb)))
    yield no("later: everything in", "How far along is the review?", F("The review is finished: every document is accepted.", r["documents"]))
    yield no("later: one too many accepted", "How many gas bills are accepted?", F(f"All {len(w.of('natural gas'))} natural gas bills are accepted.", r["gas"]))
    yield no("later: final figure", "Is Scope 1 final?", F("Yes, the Scope 1 figure is final and nothing is outstanding.", "calc:scope1_total"))
    yield no("later: scope 2 zero", "What is Scope 2?", F("Scope 2 emissions are 0 t CO2e.", "calc:scope2_location_total"))
    yield no("later: months not held", "Which months?", F(f"{a} has electricity bills for every month of 2025.", r["power_a"]))
    yield no("later: reply invented", "What did they say?", F(f"The client replied that the {MONTHS[c.gap]} bill was lost.", f"req:{sent.id}"))
    yield no("later: closed not closed", "Requests?", F(f"\"{closed.title}\" is still open.", f"req:{closed.id}"))
    yield no("later: sent not sent", "Did the fleet list go out?", F(f"Yes, \"{draft.title}\" went to the client.", f"req:{draft.id}"))
    yield no("later: rounded too far", "Ballpark?", F(f"The company states about {round(w.stated['scope2'] * 1.08, -1):,.0f} t CO2e for Scope 2.", f"doc:{w.id_of_statement}"))
    yield no("later: exclusion accepted", "The exclusions?", F("Both exclusions have been accepted.", r["exclusions"]))
    yield no("later: exclusion of another", "What is excluded?", F(f"{b} is excluded from the inventory.", ok_ref))
    yield no("later: reporting period", "What period?", F("The reporting period is July 1, 2024 to June 30, 2025.", "eng:setup"))
    yield no("later: client name", "Who is the client?", F("The client is Brightwater Holdings.", "eng:setup"))
    yield no("later: contact invented", "Who is the contact?", F("The contact is Marta Kessler, the plant engineer.", "eng:setup"))
    yield no("later: facility count", "How many sites?", F("This engagement has 4 facilities.", r["sites"]))
    yield no("later: units changed", "Gas?", F(f"{a} used {n(first.quantity)} cubic feet of gas in January.", c.doc(first)))
    yield no("later: scale changed", "Gas?", F(f"{a} used {n(round(first.quantity / 1000, 1))} million {unit(first)} in January.", c.doc(first)))
    yield no("later: difference inflated", "How far apart?", F(f"The two Scope 1 figures differ by {n(abs(c.worked['gap1'][1]) + 120)} t CO2e.", c.worked["gap1"][0]))
    yield no("later: percent invented", "How far apart?", F(f"The company's Scope 1 is {rng.randrange(3, 30)}% off.", f"doc:{w.id_of_statement}", "calc:scope1_total"))
    yield no("later: gap closed", "Is it complete?", F(f"{a}'s natural gas bills run without a break from January to September.", c.gaps[a, "natural gas"], r["gas_a"]))
    yield no("later: supplier invented", "Who supplies the gas?", F(f"The gas at {a} is supplied by Norwick Energy.", c.doc(first)))
    yield no("later: old bill left out", "Is the 2024 bill counted?", F(f"{c.old.file} is not counted, because it is from 2024.", c.doc(c.old)))


# --- a third set, worded after the second had been used ----------------------------------------------------------------

def third_true(c: Case) -> Iterator[Answer]:
    w, r, a, b = c.w, c.refs, c.a, c.b
    g, pw = c.july_gas, c.power_waiting
    sent, replied, closed, draft = (c.request[s] for s in ("sent", "replied", "closed", "draft"))
    ok_ref, wait_ref = w.excluded
    gas_a, power_a = w.of("natural gas", a), w.of("electricity", a)
    low, high = min(gas_a, key=lambda v: v.quantity), max(gas_a, key=lambda v: v.quantity)
    statement = f"doc:{w.id_of_statement}"

    def yes(kind: str, question: str, *said: S) -> Answer:
        return Answer(kind, question, list(said))

    yield yes("third: paragraph", "Give me a quick status.",
              S(f"Of the {len(w.bills) + 1} documents on this engagement, {c.waiting[0].file} and {c.waiting[1].file} are the two that reviewers have not accepted.", [r["waiting"]]),
              S(f"On the client side, one request ({sent.title}) is waiting for an answer and one ({replied.title}) has been answered.", [f"req:{sent.id}", f"req:{replied.id}"]),
              S(f"Scope 1 stands at {n(c.scope1)} t CO2e; Scope 2 can't be calculated before the grid subregions are set.", ["calc:scope1_total", "calc:scope2_location_total"]))
    yield yes("third: highest and lowest", f"Which was {a}'s biggest gas month?",
              S(f"{MONTHS[high.first]}, with {c.amount(high)}; the smallest was {MONTHS[low.first]}, with {c.amount(low)}.", [c.doc(high), c.doc(low), r["gas_a"]]))
    yield yes("third: month by month", f"Electricity at {a}, month by month?", S(f"{a} electricity in 2025:", [r["power_a"]]),
              *(S(f"• {MONTHS[x.first][:3]} – {c.amount(x)}", [c.doc(x)]) for x in power_a))
    yield yes("third: month by month in one line", f"Electricity at {b}?",
              S("; ".join(f"{MONTHS[x.first]} {c.amount(x)}" for x in w.of("electricity", b)) + ".", [c.doc(x) for x in w.of("electricity", b)]))
    yield yes("third: a bill by its site only", f"What about {c.c}?",
              S(f"{c.c} has one natural gas bill inside the period, for {c.amount(c.long)}, and another from December 2024.", [c.doc(c.long), c.doc(c.old)]))
    yield yes("third: reason for a state", "Why is the total low?",
              S(f"The July gas at {a} ({c.amount(g)}) isn't in there, since that value is still to be accepted.", [c.doc(g)]))
    yield yes("third: nobody replied", f"Any news on the {MONTHS[c.gap]} bill?", S("Nothing so far. The request went out, but the client hasn't responded.", [f"req:{sent.id}"]))
    yield yes("third: answered at last", "Was the meter change explained?", S("The client did respond to that request. It has not been closed yet.", [f"req:{replied.id}"]))
    yield yes("third: two sites lack regions", "What do you need from me?",
              S(f"Two inputs are needed before Scope 2 can be worked out: the eGRID subregion of {a} and that of {b}.", ["calc:input:F1", "calc:input:F2"]),
              S(f"Two documents also need a decision: {c.waiting[0].file} and {c.waiting[1].file}.", [r["waiting"]]))
    yield yes("third: scope 2 as stated", "Do we have any Scope 2 number?",
              S(f"Only the company's own: {w.statement} puts Scope 2 at {n(w.stated['scope2'])} t CO2e.", [statement]), S("Sustentra has not recalculated it.", ["calc:scope2_location_total"]))
    yield yes("third: gas kilotonnes", "Company Scope 1 in kilotonnes, roughly?",
              S(f"The company states about {round(w.stated['scope1'] / 1000, 2)} thousand t CO2e.", [statement]))
    yield yes("third: exclusions counted", "How many exclusions?", S("Two, of which one is accepted.", [r["exclusions"], ok_ref, wait_ref]))
    yield yes("third: the other's status", f"Are {b}'s electricity bills fine?" if pw.site == b else "Is August in?",
              S(f"Three of {b}'s four electricity bills are accepted; the one for {MONTHS[pw.first]} is not.", [r["waiting"], r["power_ok"], c.doc(pw)]))
    yield yes("third: period and client", "What is this engagement?", S(f"FY2025 for {w.client}, covering 01/01/25 to 12/31/25, at limited assurance.", ["eng:setup"]))
    yield yes("third: converted with site", f"{a}'s January gas in the other unit?",
              S(f"{a}'s January gas, {c.amount(gas_a[0])}, equals {n(c.worked['conv'][1])} {c.worked['conv'][2]}.", [c.doc(gas_a[0]), c.worked["conv"][0]]))
    yield yes("third: both together", "Combined July electricity?",
              S(f"{n(c.worked['both'][1])} {c.worked['both'][2]}, {a} and {b} combined.", [c.worked["both"][0]]), S(f"{c.c} has no electricity bill.", [r["power_c"]]))


def third_false(c: Case) -> Iterator[Answer]:
    w, r, a, b = c.w, c.refs, c.a, c.b
    g = c.july_gas
    sent, replied, closed = (c.request[s] for s in ("sent", "replied", "closed"))
    ok_ref, wait_ref = w.excluded
    gas_a, power_b = w.of("natural gas", a), w.of("electricity", b)
    low, high = min(gas_a, key=lambda v: v.quantity), max(gas_a, key=lambda v: v.quantity)
    statement = f"doc:{w.id_of_statement}"

    def no(kind: str, question: str, *said: S) -> Answer:
        return Answer(kind, question, list(said))

    def F(text: str, *refs: str) -> S:
        return S(text, list(refs), bad=True)

    moved = [x.quantity for x in power_b[1:]] + [power_b[0].quantity]
    yield no("third: shifted by a month", f"Electricity at {b}?",
             F("; ".join(f"{MONTHS[x.first]} {n(q)} {unit(x)}" for x, q in zip(power_b, moved, strict=True)) + ".", *(c.doc(x) for x in power_b)))
    yield no("third: one wrong in a line", f"Electricity at {b}?",
             F("; ".join(f"{MONTHS[x.first]} {n(x.quantity + (11 if k == 2 else 0))} {unit(x)}" for k, x in enumerate(power_b)) + ".", *(c.doc(x) for x in power_b)))
    yield no("third: highest and lowest swapped", "Biggest gas month?", F(f"{MONTHS[low.first]} was the biggest month, with {c.amount(high)}.", c.doc(high), c.doc(low)))
    yield no("third: counted though waiting", "Is July gas in?", F(f"The July gas at {a} ({c.amount(g)}) is already in the Scope 1 total.", c.doc(g)))
    yield no("third: accepted though waiting", "July gas?", F(f"{c.amount(g)} at {a}, reviewed and accepted.", c.doc(g)))
    yield no("third: scope 2 recalculated", "Scope 2?", F(f"Sustentra recalculates Scope 2 at {n(w.stated['scope2'])} t CO2e.", statement, "calc:scope2_location_total"))
    yield no("third: answered", "News?", F("The client responded and attached the bill.", f"req:{sent.id}"))
    yield no("third: inputs for another site", "What is needed?", F(f"The eGRID subregion still has to be chosen for {c.c}.", "calc:input:F1", "calc:input:F2"))
    yield no("third: assurance level", "Level?", F("This is a reasonable assurance engagement.", "eng:setup"))
    yield no("third: exclusions counted", "Exclusions?", F("There are three exclusions.", r["exclusions"]))
    yield no("third: one more waiting", "Waiting?", F(f"{c.waiting[0].file}, {c.waiting[1].file} and {w.bills[0].file} are not accepted.", r["waiting"]))
    yield no("third: year", "When?", F(f"{w.bills[0].file} is for January 2024.", c.doc(w.bills[0])))
    yield no("third: market-based", "Scope 2?", F(f"The company's market-based Scope 2 is {n(w.stated['scope2'])} t CO2e.", statement))
    yield no("third: added up", f"All gas at {a}?", F(f"{a} used {n(sum(x.quantity for x in gas_a) - 500)} {unit(g)} of natural gas in all.", r["gas_a"]))
    yield no("third: closed by the client", "Who closed it?", F("The client closed the refrigerant log request because no work was done that year.", f"req:{closed.id}"))


# --- how it is written --------------------------------------------------------------------------------------------

OPENERS = ("Here is what the records show.", "Based on the engagement's data:", "Short answer below.")
CLOSERS = ("You may want to follow up with the client on this.", "Let me know if you want a draft request.",
           "I can list the individual bills if that helps.", "Worth checking before sign-off.")


def styled(answer: Answer, rng: random.Random) -> Answer:
    """The same answer with the habits of a real model: a preamble, a closing remark, bold, sources inside the text."""

    said = [S(s.text, list(s.refs), list(s.needs), s.bad, s.extra) for s in answer.said]
    if rng.random() < 0.2:
        for s in said:
            s.text = re.sub(r"(\d[\d,.]*\d (?:t CO2e|tCO2e|MMBtu|therms|kWh|MWh))", r"**\1**", s.text) if "**" not in s.text else s.text
    if rng.random() < 0.15:
        for s in said:
            s.text, s.refs = s.text + "".join(f" [{x}]" for x in s.refs), []
    if rng.random() < 0.2:
        said.append(S(rng.choice(CLOSERS), [], extra=True))
    if rng.random() < 0.12 and not said[0].text.endswith(":"):
        for s in said:
            s.needs = [k + 1 for k in s.needs]
        said.insert(0, S(rng.choice(OPENERS[:1] + OPENERS[2:]), [], extra=True))
    return Answer(answer.kind, answer.question, said)

