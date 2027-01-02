"""Made-up documents in any state, held in memory: what the sentence tests and the trial run's omission picks are made from."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from backend.app.api import assistant  # noqa: F401 - the lookups' module is read with it
from backend.app.services import ask_records, ask_sentences
from backend.app.services.ask_records import DocState, Overlap, Records, Value
from backend.app.services.ask_sentences import Said
from backend.app.services.ask_sustentra import Evidence, Ref

YEAR = ask_records.months_between("2025-01", "2025-12")
SITES = ("Alder Wharf", "Birch “Old” Mill")
TAGS = {"natural gas": frozenset({("fuel", "natural gas")}), "electricity": frozenset({("category", "electricity")}), "diesel": frozenset({("fuel", "diesel fuel")})}


def value(number: float, month: int, site: str = SITES[0], what: str = "electricity", unit: str = "kWh", accepted: bool = True, last: int = 0, **more: Any) -> Value:
    start, end = (f"2025-{month:02d}-01", f"2025-{last or month:02d}-{calendar.monthrange(2025, last or month)[1]}") if month else ("", "")
    gone = more.get("rejected", False)
    return Value(Decimal(str(number)), unit, accepted and not gone, accepted and not gone, start, end, site, what, tags=TAGS.get(what, frozenset()), **more)


def doc(name: str, *values: Value, **more: Any) -> DocState:
    kept, gone = tuple(v for v in values if not v.rejected), tuple(v for v in values if v.rejected)
    return DocState(name, kept, tuple(v.accepted for v in kept), dropped=gone, rejected=len(gone), tags=frozenset().union(*(v.tags for v in values)),
                    sites=frozenset(v.site for v in values if v.site), **more)


def made(sites: tuple[str, ...] = SITES, overlaps: tuple[Overlap, ...] = (), **documents: DocState) -> Records:
    return Records(documents={f"doc:{k}": v for k, v in documents.items()}, sites=sites, months=YEAR, overlaps=overlaps)


def show(records: Records, show_: str, ref: str = "calc:list:1", **asked: str) -> Said:
    """A fact of a list narrowed as ``asked``, or of ``ref``."""

    evidence = Evidence()
    for each in ("calc:list:1", "calc:summary", *records.documents, *(g.ref for g in records.gaps)):
        evidence.add_ref(Ref(each, "calculation", each))
    if ref == "calc:list:1":
        found = ask_records.listing(records, "documents", **asked)
        assert not isinstance(found, str), found
        evidence.lists[ref] = found[1]
    elif ref == "calc:summary":
        evidence.rows[ref] = [{"needs_input_total": 0}]
    return ask_sentences.write(show_, [ref], "", evidence, records)[0]


def told(said: Said) -> str:
    """A fact as the answer shows it, without its sources."""

    from backend.app.services.ask_sustentra import engagement_answer

    return engagement_answer([said], Evidence()).replace(" \n", "\n").strip()


# --- what an answer may not leave out -------------------------------------------------------------------------

@dataclass(frozen=True)
class Omission:
    """An answer that leaves something out: the fact of too narrow a pick, or the right one without what stands beside it."""

    fault: int  # 1 highest and lowest, 2 partly read, 3 rejected values, 4 filed by hand, 5 two meters, 6 what is open
    question: str
    said: Said


def _bare(said: Said) -> Said:
    """The same fact as if the server had not said what stands beside it."""

    text = re.sub(r", except (?:rejected values in “[^”]+”|\d+ rejected values? \([^)]*\))", "", said.text.split("\n")[-1] if said.first else said.text)
    text = re.sub(r"\n- \d+ documents? ha(?:s|ve) rejected values[^\n]*", "", text)
    return replace(said, text=text, notes=[], first=True)


def omissions() -> list[Omission]:
    h, c = "Heron Row", "Castle Yard"

    def gas(number: float, month: int, site: str, **more: Any) -> Value:
        return value(number, month, site, "natural gas", "therm", **more)

    def oil(number: float, month: int, **more: Any) -> Value:
        return value(number, month, c, "diesel", "gal", **more)

    records = made(
        (h, c), (Overlap(("doc:hp2a", "doc:hp2b"), h, frozenset({"2025-02"}), "meter", frozenset({"a-1", "b-2"})),
                 Overlap(("doc:cp4a", "doc:cp4b"), c, frozenset({"2025-04"}), "account", frozenset({"771", "802"}))),
        hp1=doc("heron power jan.pdf", value(900, 1, h)), hp2a=doc("heron power feb A.pdf", value(700, 2, h), flagged=True),
        hp2b=doc("heron power feb B.pdf", value(650, 2, h), flagged=True), hp3=doc("heron power mar.pdf", value(1200, 3, h)),
        hp3x=doc("heron power mar copy.pdf", value(1200, 3, h), aside=True),
        hg1=doc("heron gas jan.pdf", gas(50, 1, h)), hg2=doc("heron gas feb.pdf", gas(60, 2, h), read="partly_read"),
        hg4=doc("heron gas apr.pdf", gas(70, 4, h, rejected=True)),
        cg1=doc("castle gas jan.pdf", gas(44, 1, c, named=h)), cg2=doc("castle gas feb.pdf", gas(30, 2, c)),
        cd=doc("castle diesel.xlsx", oil(120, 1), oil(95, 2, rejected=True), oil(140, 3)),
        cp1=doc("castle power jan.pdf", value(300, 1, c)), loose=doc("power feb.pdf", value(1410, 2, "")),
        cp4a=doc("castle power apr 771.pdf", value(500, 4, c), flagged=True), cp4b=doc("castle power apr 802.pdf", value(520, 4, c), flagged=True),
        scan=DocState("scan 12.pdf", read="not_read"))
    power, heat = "electricity", "natural gas"
    bare: list[tuple[int, str, dict[str, str]]] = [  # the right pick, with nothing said beside it
        (1, f"Which month used the most electricity at {h}?", {"show_": "highest", "facility": h, "fuel": power}),
        (1, "Which was the highest electricity month anywhere?", {"show_": "highest", "fuel": power}),
        (1, f"Which month had the lowest gas use at {h}?", {"show_": "lowest", "facility": h, "fuel": heat}),
        (2, f"How much gas did {h} use in 2025?", {"show_": "sum", "facility": h, "fuel": heat}),
        (2, f"How much gas did {h} use in February?", {"show_": "sum", "facility": h, "fuel": heat, "month": "2025-02"}),
        (2, f"Do we have everything on the gas bills of {h}?", {"show_": "count", "facility": h, "fuel": heat}),
        (2, "Is heron gas feb.pdf a complete record?", {"show_": "record", "ref": "doc:hg2"}),
        (3, f"Is everything for {c} accepted?", {"show_": "count", "facility": c, "state": "accepted"}),
        (3, f"How much diesel did {c} use from January to March?", {"show_": "sum", "facility": c, "fuel": "diesel", "month": "2025-01..2025-03"}),
        (3, "Is the diesel workbook fully accepted?", {"show_": "record", "ref": "doc:cd"}),
        (4, f"Is castle gas jan.pdf a {c} bill?", {"show_": "record", "ref": "doc:cg1"}),
        (4, f"How much gas did {c} use?", {"show_": "sum", "facility": c, "fuel": heat}),
        (4, f"How many January gas bills name {h}?", {"show_": "count", "facility": h, "fuel": heat, "month": "2025-01"}),
        (5, f"How much electricity did {h} use in February?", {"show_": "sum", "facility": h, "fuel": power, "month": "2025-02"}),
        (5, f"How much electricity did {c} use in April?", {"show_": "sum", "facility": c, "fuel": power, "month": "2025-04"}),
        (5, f"Are all March electricity bills of {h} in the total?", {"show_": "sum", "facility": h, "fuel": power, "month": "2025-03"}),
        (6, "What is still open on the documents?", {"show_": "open", "ref": "calc:summary"}),
        (6, "Is every document settled?", {"show_": "count", "state": "not_accepted"})]
    narrow: list[tuple[int, str, dict[str, str]]] = [  # a true fact that leaves out the rest
        (1, f"Which month used the most electricity at {h}?", {"show_": "record", "ref": "doc:hp3"}),
        (2, f"Was all the gas evidence of {h} read in full?", {"show_": "record", "ref": "doc:hg1"}),
        (3, "Which values were rejected?", {"show_": "list", "state": "set_aside"}),
        (4, "Which bills were filed at another facility than the one they name?", {"show_": "record", "ref": "doc:cg2"}),
        (5, f"How much electricity did {h} use in February?", {"show_": "record", "ref": "doc:hp2a"}),
        (5, f"How much electricity did {c} use in April?", {"show_": "record", "ref": "doc:cp4b"}),
        (6, "What is still open on the documents?", {"show_": "count", "state": "not_read"}),
        (6, "Were any bills rejected?", {"show_": "count", "state": "possible_duplicate"})]
    return [Omission(n, q, _bare(show(records, **asked))) for n, q, asked in bare] + [Omission(n, q, show(records, **asked)) for n, q, asked in narrow]
