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
    from backend.tests.db.test_ask_sustentra_db import FakeModel, ask_it, tools, use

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
        model = FakeModel(tools(*looks), worked, {"answerable": False}, {"answerable": False})
        use(patch, model)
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


QUANTITY = re.compile(r"([\d,.]+) (kWh|MWh|MMBtu|therms?|gal) of ([a-z ]+?) for ([^,]+?), ([A-Z][a-z]+(?: and [A-Z][a-z]+)? \d{4})( together)?")


def untrue(seen: Seen, text: str) -> list[str]:
    """What an answer says that is not so of the made-up engagement, or that this reader does not know."""

    w, out = seen.world, []
    by_file = {x.file: x for x in w.bills}
    text = re.sub(r"\s*\[[^\[\]\s]+\]", "", text)

    def is_so(said: bool, what: str) -> None:
        if not said:
            out.append(what)

    def bill(m: re.Match[str]) -> Bill | None:
        first, last, year = _period(m[5])
        return next((x for x in w.bills if (x.kind, x.site, x.first, x.last, x.year) == (m[3], m[4], first, last, year)), None)

    # every quantity of a facility and a month is that bill's, whichever sentence it stands in
    for m in QUANTITY.finditer(text):
        found = bill(m)
        is_so(found is not None and q(found) == f"{m[1]} {m[2]}", m[0])
    # every file named with a quantity is that file's
    for m in re.finditer(r"(\S[^:;\n]*?\.pdf) shows (.+?\d{4})", text):
        found = QUANTITY.search(m[2])
        name = next((f for f in by_file if m[1].endswith(f)), "")
        is_so(bool(found and name and bill(found) is by_file[name]), m[0])
    for m in re.finditer(r"- (.+?\.pdf): (.+?\d{4})(?: together)?( \(not accepted yet\))?$", text, re.MULTILINE):
        found = QUANTITY.search(m[2])
        is_so(bool(found and bill(found) is by_file[m[1]]) and by_file[m[1]].accepted is not bool(m[3]), m[0])
    for m in re.finditer(r"shows [^\n]*?\d{4}(?: together)?\. (It is [^.]+)\.", text):
        name = next(f for f in by_file if text[:m.start()].rstrip().endswith(f))
        wanted = "It is accepted, and it counts toward the totals" if by_file[name].accepted else "It is not accepted yet, and it does not count toward the totals"
        is_so(m[1] == wanted, f"{name}: {m[1]}")
    for m in re.finditer(r"It has dates outside the reporting period: ([^.]+)\.", text):
        is_so(m[1] == "December 2024", m[0])
    # counts
    for m in re.finditer(r"There (?:is|are) (no|\d+) (?:([a-z ]+?) )?documents?(?: for ([^,.:\n]+))?(?:, ([^.:\n]+))?[.:]", text):
        kind, site = m[2] or "", m[3] or ""
        real = [x for x in w.bills if kind in ("", x.kind) and site in ("", x.site)]
        if m[4]:
            first, last, year = _period(m[4])
            real = [x for x in real if x.year == year and x.first <= last and x.last >= first]
        count = len(real) + (0 if kind or site or m[4] else 1)  # the company's own statement
        is_so((0 if m[1] == "no" else int(m[1])) == count, m[0])
    waits = [x for x in w.bills if not x.accepted]
    predicates = {"values that are not accepted yet": len(waits), "accepted": len(w.bills) + 1 - len(waits), "a quantity that counts toward the totals": len(w.bills) - len(waits), "read in full": len(w.bills) + 1,
                  "outside the reporting period": 1}
    for m in re.finditer(r"(None|All|The one|\d+)(?: of the)? (\d+ )?(?:(natural gas|electricity|diesel|steam) )?documents?(?: for ([^,.:\n]+?))? ((?:is|are|has|have) [^.:\n]+)", text):
        if m[1] == "The one" or m[2] is None:
            out.append(f"not known to this reader: {m[0]}")
            continue
        kind = m[3] or ""
        real = [x for x in w.bills if kind in ("", x.kind)]
        is_so(int(m[2]) == len(real) + (0 if kind else 1), m[0])
        said = 0 if m[1] == "None" else int(m[2]) if m[1] == "All" else int(m[1])
        if "no quantity that counts toward" in m[5]:
            count = len(waits) + 1
        else:
            count = next((c if not kind else sum(1 for x in real if not x.accepted) if key == "values that are not accepted yet" else -1
                          for key, c in predicates.items() if key in m[5]), 0)
        is_so(said == count, m[0])
    states = {"open": ("sent", "replied", "draft"), "closed": ("closed",), "waiting on the client": ("sent",), "no reply from the client": ("sent", "draft"),
              "a reply from the client": ("replied", "closed"), "a response to review": ("replied",), "a draft": ("draft",)}
    for m in re.finditer(r"(None|All|\d+) of the (\d+) requests? (?:is|are|has|have) ([^.:\n]+)", text):
        real = next((s for key, s in states.items() if key in m[3]), ())
        is_so(m[2] == "4" and (0 if m[1] == "None" else int(m[1])) == len(real), m[0])
    words = {"draft": "Draft, not sent yet", "sent": "Sent, waiting on the client", "replied": "Response received", "closed": "Closed"}
    for m in re.finditer(r"Request(?: \d+)?, “([^”]+)”: ([A-Z][^.\n]*)", text):
        real_ = next((r for r in w.requests if r.title == m[1]), None)
        is_so(real_ is not None and words[real_.state] == m[2].strip(), m[0])
    # months without a bill
    for m in re.finditer(r"No ([a-z ]+) bill covers ([^:]+?) at ([^:]+): (\d+) of the 12 months of the reporting period\.(?: Months with a bill: ([^.\n]+)\.)?", text):
        have = {i for x in w.of(m[1], m[3]) if x.year == 2025 for i in x.months}
        lack = [i for i in range(1, 13) if i not in have]
        is_so(int(m[4]) == len(lack) and _named(m[2]) == set(lack) and _named(m[5] or "") == have, m[0])
    # sums, the highest and the lowest
    for m in re.finditer(r"The (?:one )?([a-z ]+?) documents?(?: for ([^,\n]+?))?(?:, ([A-Z][^,\n]+?),)?(?: that (?:has|have) values that are (not accepted yet),?)? (?:add up to|gives?) ([^\n]+?)\.(?= |$)", text, re.MULTILINE):
        real = w.of(m[1], m[2] or "")
        if m[3]:
            months = _named(m[3])
            real = [x for x in real if x.year == 2025 and set(x.months) <= months]
        for state, accepted in (("accepted", True), ("not accepted yet", False)):
            total = sum(x.quantity for x in real if x.accepted is accepted and not (accepted and m[4]))
            said_ = next((_num(p[1]) for p in re.finditer(r"([\d,.]+) \S+ (accepted|not accepted yet)", m[5] + ".") if p[2] == state), 0.0)
            is_so(abs(total - said_) < 0.006, f"{m[0]} ({state}: {total})")
    for m in re.finditer(r"Of the (\d+) figures dated within one month, in the ([a-z ]+) documents(?: for ([^,\n]+?))?(?:, ([^,\n]+))?, the (highest|lowest) is ([\d,.]+)", text):
        real = [x for x in w.of(m[2], m[3] or "") if x.first == x.last and (not m[4] or set(x.months) & _named(m[4]))]
        best = (max if m[5] == "highest" else min)(x.quantity for x in real)
        is_so(int(m[1]) == len(real) and abs(_num(m[6]) - best) < 0.006, m[0])
    # comparisons
    for m in re.finditer(r"The first is (higher|lower) by ([\d,.]+)|The two are the same", text):
        both = re.findall(r": ([\d,.]+) [^.\n]+?\.(?= )", text[:m.start()])[-2:]  # the two figures right before it
        x, y = (_num(both[0]), _num(both[1])) if len(both) == 2 else (0.0, -1.0)
        is_so((m[1] == "higher") == (x > y) and bool(m[2]) == (x != y) and abs(abs(x - y) - _num(m[2] or "0")) < 0.6, f"{both} {m[0]}")
    for m in re.finditer(r"([\d,.]+) t CO2e for (Scope [12])", text):
        is_so(m[1] == n(w.stated["scope1" if m[2] == "Scope 1" else "scope2"]), m[0])
    for m in re.finditer(r"Scope 1[^:\n]*, as stated by the company: ([\d,.]+) t CO2e", text):
        is_so(m[1] == n(w.stated["scope1"]), m[0])
    for m in re.finditer(r"Scope 1(?: total)?, recalculated by Sustentra: ([\d,.]+) t CO2e", text, re.IGNORECASE):
        is_so(m[1] == n(float(seen.R["t:scope1"])), m[0])
    return out


def _named(text: str) -> set[int]:
    """The months of "May to August 2025", "March, October, November or December 2025"."""

    out: set[int] = set()
    for a, b in re.findall(r"([A-Z][a-z]+)(?: (?:\d{4} )?to ([A-Z][a-z]+))?", text):
        if a in list(MN):
            first = list(MN).index(a)
            out |= set(range(first, (list(MN).index(b) if b else first) + 1))
    return out
