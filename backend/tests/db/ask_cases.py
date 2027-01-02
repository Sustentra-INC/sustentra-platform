"""Runs picks of facts (``ask_questions``) through the real lookups and the real loop. The second reading says what a test
tells it to. ``untrue`` reads a shown answer back against what is true of the made-up engagement (``ask_world.World``, which
comes from what was put in, not from any lookup): it knows every sentence form, and one it does not know is a fault too."""

from __future__ import annotations

import asyncio
import calendar
import copy
import json
import re
from dataclasses import dataclass
from typing import Any

from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools
from backend.tests.db.ask_questions import LOOK, n, q
from backend.tests.db.ask_world import Bill, World

MN = calendar.month_name


@dataclass
class Seen:
    """What every lookup of the harness returned for one engagement."""

    world: World
    evidence: Any
    records: Any
    R: dict[str, str]  # the refs by the names of ``LOOK``, the worked figures and the totals


def read(world: World, monkeypatch: Any) -> Seen:
    from backend.tests.db.test_ask_sustentra_db import ON, FakeModel, ask_it, tools, use

    got: list[tuple[Any, dict[str, Any]]] = []
    kept: dict[str, Any] = {}
    real = ask_tools.look

    async def look(ctx: Any, call: Any, evidence: Any) -> str:
        text = await real(ctx, call, evidence)
        kept.update(evidence=evidence, records=await ask_tools.records(ctx))
        got.append((call, json.loads(text)))
        return text

    a, b, c = world.sites
    july = [next(x for x in world.of("electricity", s) if x.first == 7) for s in (a, b)]
    looks = [(tool, {k: v.format(a=a, b=b, c=c, july=july[0].id) for k, v in args.items()}) for tool, args in LOOK.values()]

    def worked(_: str) -> Any:
        listed = next(r for call, r in got if call.tool == "list_documents")["documents"]
        names = {x["ref"]: [f["figure"] for f in x.get("quantities", [])] for x in listed}
        pair = ";".join(names[f"doc:{x.id}"][0] for x in july)
        stated = [next(f for f in names[f"doc:{world.id_of_statement}"] if key in f) for key in ("scope1_total", "scope2_total")]
        lines = next(r for call, r in got if call.tool == "get_recalculation")["lines"]
        diesel = next(x["ref"] for x in lines if "distillate" in x["ref"])
        return tools(*(("calculate", {"operation": op, "values": values}) for op, values in (
            ("difference", f"{stated[0]};calc:scope1_total|recalculated"), ("sum", pair), ("difference", pair),
            ("share", f"{diesel}|total_co2e_t;calc:scope1_total|recalculated"), ("difference", ";".join(stated)))))

    with monkeypatch.context() as patch:
        patch.setattr(ask_tools, "look", look)
        patch.setattr(ask, "MAX_TOOL_CALLS", 100)
        patch.setattr(ask, "MAX_EVIDENCE_CHARS", 10**7)
        model = FakeModel(tools(*looks), worked, {"answerable": False}, {"answerable": False}, cost=0)
        use(patch, model, ON.model_copy(update={"ai_monthly_cap_usd": 10**6}))  # scripted: no money, and no cap whatever was spent before
        answer = ask_it(world.id, "x")
        assert answer.status_code == 200 and model.error is None, (answer.text, model.error)
    results = [r for _, r in got[1:]]  # the first is the exclusions, read for every question
    R = {name: str(r.get("ref") or "") for name, r in zip(LOOK, results, strict=False)}
    calc = results[list(LOOK).index("calc")]
    lines = {("diesel" if "distillate" in x["ref"] else "gas" if "natural" in x["ref"] else "other"): x for x in calc["lines"]}
    R |= {"t:scope1": calc["scope_totals"]["scope1"]["total_co2e_t"], "t:gas": lines["gas"]["total_co2e_t"], "gas_ref": lines["gas"]["ref"],
          "t:diesel": lines["diesel"]["total_co2e_t"], "diesel_ref": lines["diesel"]["ref"]}
    done = [r for call, r in got if call.tool == "calculate"]
    assert all("result" in r for r in done), done
    R |= {name: r["ref"] for name, r in zip(("diff", "sum", "elecdiff", "share", "stated"), done, strict=True)}
    return Seen(world, kept["evidence"], kept["records"], R)


def facts(picks: list[tuple[Any, ...]]) -> list[dict[str, Any]]:
    return [{"refs": p[0] if isinstance(p[0], list) else [p[0]], "show": p[1] if len(p) > 1 else "record", "field": p[2] if len(p) > 2 else ""}
            for p in picks]


YES = {"answers": True, "misleads": False, "draft_fine": True}


async def answer(seen: Seen, question: str, picked: list[dict[str, Any]], reading: dict[str, bool] | None = None,
                 draft: dict[str, Any] | None = None) -> tuple[ask.Outcome, list[dict[str, int]]]:
    """One lookup, then the same picks each time they are asked for."""

    trail: list[dict[str, int]] = []
    asked: list[int] = []

    async def model(system: str, content: str) -> ask.Step:
        asked.append(1)
        return ask.Step.model_validate({"tool_calls": [{"tool": "get_engagement", "arguments": {}}]} if len(asked) == 1 else
                                       {"facts": picked, "answerable": bool(picked), "draft_request": [draft] if draft else []})

    async def look(call: Any, evidence: Any) -> str:
        for name in ("refs", "rows", "lists", "figures", "worked"):
            setattr(evidence, name, copy.copy(getattr(seen.evidence, name)))
        return "{}"

    async def judge(system: str, content: str, output_type: Any) -> Any:
        return output_type.model_validate(reading or YES)

    async def limit() -> None: ...

    async def records() -> Any:
        return seen.records

    out = await ask.run(question, [], ask=model, look=look, check_limit=limit, contacts=ask.Contacts({}), category_ok=lambda key: False,
                        records=records, judge=judge, trail=trail)
    return out, trail


def shown(seen: Seen, question: str, picks: list[tuple[Any, ...]], **more: Any) -> tuple[ask.Outcome, list[dict[str, int]]]:
    return asyncio.run(answer(seen, question, facts(picks), **more))


# --- reading an answer back -----------------------------------------------------------------------------------------

def _num(text: str) -> float:
    return float(text.replace(",", ""))


def _period(text: str) -> tuple[int, int, int]:
    """(first month, last month, year) of "June and July 2025 together", "May 2025"."""

    words = [w for w in re.findall(r"[A-Z][a-z]+", text) if w in list(MN)]
    return list(MN).index(words[0]), list(MN).index(words[-1]), int(re.findall(r"\d{4}", text)[0])


QUANTITY = re.compile(r"([\d,.]+) (kWh|MWh|MMBtu|therms?|gal) of ([a-z ]+?) for “([^”]+)”, ([A-Z][a-z]+(?: and [A-Z][a-z]+)? \d{4})( together)?")
THOSE = r"([a-z ]+?) documents?(?: for “([^”]+)”)?(?:, ([A-Z][a-z]+ [^,.:\n“]*?\d{4}),?)?(?: that (is|are|has|have|counts?|does not|do not) ([^.:\n“,]+?),?)?"


def untrue(seen: Seen, text: str) -> list[str]:
    """What an answer says that is not so of the made-up engagement, or that this reader does not know."""

    w, out = seen.world, []
    by_file = {x.file: x for x in w.bills}
    text = re.sub(r"\s*\[[^\[\]\s]+\]", "", text)
    waits = [x for x in w.bills if not x.accepted]

    def is_so(said: bool, what: str) -> None:
        if not said:
            out.append(what)

    def bill(m: re.Match[str]) -> Bill | None:
        first, last, year = _period(m[5])
        return next((x for x in w.bills if (x.kind, x.site, x.first, x.last, x.year) == (m[3], m[4], first, last, year)), None)

    def those(kind: str, site: str | None, months: str | None, state: str | None) -> list[Bill]:
        real = [x for x in w.bills if kind in ("", x.kind) and site in (None, "", x.site)]
        if months:
            real = [x for x in real if x.year == 2025 and set(x.months) & _named(months)]
        if state:
            real = [x for x in real if x.accepted is not ("waiting for review" in state)]
        return real

    # every name of a file, a facility or a person stands in quotation marks
    for name in (*by_file, w.statement, *w.sites, *w.people, w.client):
        for m in re.finditer(re.escape(name), text):
            is_so(text.rfind("“", 0, m.start()) > text.rfind("”", 0, m.start()) and "”" in text[m.end():], f"no quotation marks: {text[max(0, m.start() - 30):m.end() + 5]}")
    # every quantity of a facility and a month is that bill's, whichever sentence it stands in
    for m in QUANTITY.finditer(text):
        found = bill(m)
        is_so(found is not None and q(found) == f"{m[1]} {m[2]}", m[0])
    # every file named with a quantity is that file's
    for m in re.finditer(r"“([^”]+\.pdf)” shows (.+?\d{4})", text):
        found = QUANTITY.search(m[2])
        is_so(bool(found and bill(found) is by_file[m[1]]), m[0])
    for m in re.finditer(r"- “([^”]+\.pdf)”: (.+?\d{4})(?: together)?( \(not accepted yet\))?$", text, re.MULTILINE):
        found = QUANTITY.search(m[2])
        is_so(bool(found and bill(found) is by_file[m[1]]) and by_file[m[1]].accepted is not bool(m[3]), m[0])
    for m in re.finditer(r"“([^”]+\.pdf)” shows [^\n]*?\d{4}(?: together)?\. (It is [^.]+)\.", text):
        wanted = "It is accepted, and it counts toward the totals" if by_file[m[1]].accepted else "It is not accepted yet, and it does not count toward the totals"
        is_so(m[2] == wanted, f"{m[1]}: {m[2]}")
    for m in re.finditer(r"It has dates outside the reporting period: ([^.]+)\.", text):
        is_so(m[1] == "December 2024", m[0])
    # what a figure leaves out, each with its quantity, its months and the reason
    for m in re.finditer(r"“([^”]+\.pdf)” \(([\d,.]+ \S+), ([A-Z][a-z]+(?: and [A-Z][a-z]+)? \d{4})(?: together)?; ([^)]+)\)", text):
        x = by_file[m[1]]
        why = {"not accepted yet": not x.accepted, "accepted": x.accepted, "in the totals": x.accepted, "covers more than one month": x.last > x.first, "also covers other months": x.last > x.first,
               "not in the totals": not x.accepted}.get(m[4], m[4].startswith(("not flagged", "not set aside", "with no rejected", "read in full", "not marked", "with no dates outside")))
        is_so(q(x) == m[2] and (x.first, x.last, x.year) == _period(m[3]) and why, m[0])
    for m in re.finditer(r"“([^”]+\.pdf)” \(([A-Z][a-z]+(?: and [A-Z][a-z]+)? \d{4})(?: together)?, covers more than one month\)", text):  # what could change a month
        x = by_file[m[1]]
        is_so((x.first, x.last, x.year) == _period(m[2]) and x.last > x.first, m[0])
    for m in re.finditer(r"^(Converted|Not accepted yet|Added with dates outside the reporting period|Could change this answer): (.+)\.$", text, re.MULTILINE):
        if m[1] != "Converted":
            fine = {"Not accepted yet": lambda x: not x.accepted, "Could change this answer": lambda x: x.last > x.first}.get(m[1], lambda x: x.year == 2024)
            is_so(all(fine(by_file[f]) for f in re.findall(r"“([^”]+)”", m[2])), m[0])
    # counts
    for m in re.finditer(r"There (?:is|are) (no|\d+) (?:([a-z ]+?) )?documents?(?: for “([^”]+)”)?(?:, ([A-Z][^.:\n]*?\d{4}))?(?:[.:]|, so )", text):
        count = len(those(m[2] or "", m[3], m[4], None)) + (0 if m[2] or m[3] or m[4] else 1)  # the company's own statement
        is_so((0 if m[1] == "no" else int(m[1])) == count, m[0])
    predicates = {"waiting for review": lambda x: not x.accepted, "accepted": lambda x: x.accepted, "not count toward the totals": lambda x: not x.accepted,
                  "toward the totals": lambda x: x.accepted, "read in full": lambda x: True, "dates outside the reporting period": lambda x: x.year == 2024}
    for m in re.finditer(r"(None|All|Both|\d+) (?:of the )?(\d+ )?(?:(natural gas|electricity|diesel|steam) )?documents?(?: for “([^”]+)”)?(?:, ([A-Z][^.:\n,]*?\d{4}),)? ((?:is|are|has|have|counts?|does|do) [^.:\n]+)", text):
        if "can be added up" in m[6] or text[:m.start()].endswith("\n- ") or (m[1] == "None" and not m[2]):  # a sum, or what cannot be compared: read below
            continue
        real = those(m[3] or "", m[4], m[5], None)
        whole = 0 if m[3] or m[4] or m[5] else 1
        every = 2 if m[1] == "Both" else int(m[2] or m[1])
        is_so(every == len(real) + whole, m[0])
        holds = next((p for key, p in predicates.items() if key in m[6]), lambda x: False)
        own = whole if any(k in m[6] for k in ("are accepted", "is accepted", "not count toward", "read in full")) else 0
        said = 0 if m[1] == "None" else every if m[1] in ("All", "Both") else int(m[1])
        is_so(said == sum(1 for x in real if holds(x)) + own, m[0])
    for m in re.finditer(r"The one (natural gas|electricity|diesel) document(?: for “([^”]+)”)?(?:, ([A-Z][^.:\n,]*?\d{4}),)? ([^.:\n]+)", text):
        [x] = those(m[1], m[2], m[3], None) or [None]
        is_so(x is not None and m[4] in (("is accepted", "is not waiting for review", "counts toward the totals") if x.accepted else
                                         ("is not fully accepted", "is waiting for review", "does not count toward the totals")) or m[4].startswith("is not ") or "has no " in m[4], m[0])
    states = {"no reply from the client": ("sent",), "a reply from the client": ("replied", "closed"), "waiting on the client": ("sent",), "a response to review": ("replied",),
              "open": ("sent", "replied", "draft"), "closed": ("closed",), "a draft": ("draft",), "withdrawn": ()}
    for m in re.finditer(r"(None|All|\d+) of the (\d+) requests? (?:is|are|has|have|was|were) ([^.:\n]+)", text):
        real_states = next((s for key, s in states.items() if key in m[3]), ())
        is_so(m[2] == "4" and (0 if m[1] == "None" else int(m[1])) == len(real_states), m[0])
    words = {"draft": "Draft, not sent yet", "sent": "Sent, waiting on the client", "replied": "Response received", "closed": "Closed"}
    for m in re.finditer(r"(?:Request(?: \d+,)?|Draft request) “([^”]+)”: ([A-Z][^.\n]*)", text):
        real_ = next((r for r in w.requests if r.title == m[1]), None)
        is_so(real_ is not None and words[real_.state] == m[2].strip(), m[0])
    # months without a bill, and the heading that says how they were narrowed
    for block in re.finditer(r"(Months|The most months) without a bill \(([a-z ]+), (?:“([^”]+)”|all facilities)(?:, only where [^)]+ is missing)?\):\n\n((?:- .+\n?)+)", text):
        rows = [(a.lower(), b_, c_) for a, b_, c_ in re.findall(r"- (?:No )?([A-Za-z ]+?)(?: bill covers [^:]+?)? at “([^”]+)”: (\d+) of", block[4])]
        is_so(all(block[2] in ("all fuels", kind) and block[3] in ("", None, site) for kind, site, _ in rows), block[0])
        if block[1] != "Months":
            lengths = [12 - len({i for x in w.of(kind, site) if x.year == 2025 for i in x.months}) for kind in {x.kind for x in w.bills} for site in w.sites
                       if w.of(kind, site) and block[2] in ("all fuels", kind) and block[3] in ("", None, site)]
            is_so(all(int(x) == max(lengths) for _, _, x in rows) and len(rows) == lengths.count(max(lengths)), block[0])
    for m in re.finditer(r"No ([a-z ]+) bill covers ([^:]+?) at “([^”]+)”: (?:all (12)|(\d+) of the 12) months of the reporting period\.", text):
        lack = set(range(1, 13)) - {i for x in w.of(m[1], m[3]) if x.year == 2025 for i in x.months}
        is_so(int(m[4] or m[5]) == len(lack) and _named(m[2]) == lack, m[0])
    for m in re.finditer(r"- ([A-Z][a-z ]+) at “([^”]+)”: (\d+) of the 12 months", text):
        is_so(int(m[3]) == 12 - len({i for x in w.of(m[1].lower(), m[2]) if x.year == 2025 for i in x.months}), m[0])
    # sums, the highest and the lowest: of every bill that fits, each one that is left out named with its reason
    for m in re.finditer(r"^(?:([^\n]+?), from (?:(both)|all (\d+)|(\d+) of (\d+)) |The (accepted )?)" + THOSE + r"(?:\.|,? gives ([^\n]+?)\.)(?= |$)", text, re.MULTILINE):
        real = those(m[7], m[8], m[9], m[11])
        used = [x for x in real if not m[9] or set(x.months) <= _named(m[9])]
        counts = (2, 2) if m[2] else (int(m[3]), int(m[3])) if m[3] else (int(m[4]), int(m[5])) if m[4] else (1, 1)
        is_so(counts == (len(used), len(real)), m[0])
        for state, accepted in (("accepted", True), ("not accepted yet", False)):
            total = sum(x.quantity for x in used if x.accepted is accepted)
            given = (m[1] or m[12]) + (" accepted" if m[6] else "")
            said_ = next((_num(p[1]) for p in re.finditer(r"([\d,.]+) \S+ (accepted|not accepted yet)", given) if p[2] == state), 0.0)
            is_so(abs(total - said_) < 0.006, f"{m[0]} ({state}: {total})")
    # the highest and the lowest month: of one of the lists that were looked up
    narrowed = [x.of for x in seen.evidence.lists.values() if x.what == "documents" and x.of.get("fuel")]
    for m in re.finditer(r"^(?:(Highest|Lowest) months?|(Only one month) can be compared): (.+)\.$", text, re.MULTILINE):
        shown_ = {(x[3] or by_file[x[5]].site, _period(x[1])[::2], _num(x[4])) for x in re.finditer(
            r"(([A-Z][a-z]+) \d{4})(?: at “([^”]+)”)?, ([\d,.]+) \S+ \(“([^”]+)”", m[3])}
        fits = []
        for of in narrowed:
            totals: dict[tuple[str, tuple[int, int]], float] = {}
            for x in w.of(of["fuel"], of.get("facility") or ""):
                state = of.get("status")
                if x.first == x.last and (not of.get("months") or f"{x.year}-{x.first:02d}" in of["months"]) and (
                        state not in ("accepted", "in_totals") or x.accepted) and (state not in ("not_accepted", "not_in_totals") or not x.accepted):
                    key = (x.site, (x.first, x.year))
                    totals[key] = totals.get(key, 0) + x.quantity
            if totals and (len(totals) == 1) is bool(m[2]):
                best = (min if m[1] == "Lowest" else max)(totals.values())
                fits.append({(site, first, round(total, 2)) for (site, first), total in totals.items() if total == best})
        is_so({(a, b, round(c, 2)) for a, b, c in shown_} in fits, m[0])
    # comparisons: the difference is the one of the two figures right before it
    for m in re.finditer(r"is (higher|lower) by ([\d,.]+)|The two are the same", text):
        both = [inside or first for first, inside in re.findall(r": ([\d,.]+) [^.(\n]+?(?: \(([\d,.]+) [^)\n]+\))?\.(?= )", text[:m.start()])[-2:]]  # converted: the one in brackets
        x_, y_ = (_num(both[0]), _num(both[1])) if len(both) == 2 else (0.0, -1.0)
        is_so((m[1] == "higher") == (x_ > y_) and bool(m[2]) == (x_ != y_) and abs(abs(x_ - y_) - _num(m[2] or "0")) < 0.006, f"{both} {m[0]}")
    for m in re.finditer(r"([\d,.]+) t CO2e for (Scope [12])", text):
        is_so(m[1] == n(w.stated["scope1" if m[2] == "Scope 1" else "scope2"]), m[0])
    for m in re.finditer(r"Scope 1[^:\n]*, as stated by the company: ([\d,.]+) t CO2e", text):
        is_so(m[1] == n(w.stated["scope1"]), m[0])
    for m in re.finditer(r"Scope 1(?: total)?, recalculated by Sustentra: ([\d,.]+) t CO2e", text, re.IGNORECASE):
        is_so(m[1] == n(float(seen.R["t:scope1"])), m[0])
    # what nothing in this engagement can be: each bill is read, in place and dated
    for never in ("Set aside:", "ejected", "reviewer filed", "Filed by", "check they", "check them", "partly read", "not known", "can't be read", "““", "””", "is not accepted yet yet"):
        is_so(never not in text, never)
    is_so(f"{len(waits)} documents are waiting for review" in text or "Still open:" not in text, "Still open")
    return out


def _named(text: str) -> set[int]:
    """The months of "May to August 2025", "March, October, November or December 2025"."""

    out: set[int] = set()
    for a, b in re.findall(r"([A-Z][a-z]+)(?: (?:\d{4} )?to ([A-Z][a-z]+))?", text):
        if a in list(MN):
            first = list(MN).index(a)
            out |= set(range(first, (list(MN).index(b) if b else first) + 1))
    return out
