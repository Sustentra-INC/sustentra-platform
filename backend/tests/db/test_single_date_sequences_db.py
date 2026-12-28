# ruff: noqa: F811
"""Single-date Accepts change which dates are shown and nothing else: over random sequences of Accepts, edits, re-reads
and Accept all, under bare record keys (``r1``, ``r2``: no period in them), every counted figure and every accepted state
is the same as with the dates read the way they were before."""

from __future__ import annotations

import os
import random
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from backend.app.services.reviewed_evidence import MOBILE, ReviewedRecord
from backend.tests.added_values_support import extraction_result, item
from backend.tests.db.test_document_record_db import (  # noqa: F401
    _engagement, _service, make_engagement, seeded, store, url,
)
from backend.tests.db.test_engagements import BASE, ORG_A, call, pytestmark  # noqa: F401
from backend.app.core.s1_scope import S1Scope, scoped

DATES = ["2024-12-15", "2025-01-03", "2025-01-15", "2025-02-02", "2025-03-10"]
SEEDS = int(os.environ.get("SINGLE_DATE_SEEDS", "3"))
STEPS = 8


def read_dates_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    def best(self: ReviewedRecord, name: str) -> Any:
        found = self.fields.get(name)
        return None if found is None else found.value if found.status in ("accepted", "edited") else found.extracted

    monkeypatch.setattr(ReviewedRecord, "best", best)
    monkeypatch.setattr(ReviewedRecord, "shown_date", best, raising=False)
    monkeypatch.setattr(ReviewedRecord, "period_dated", property(
        lambda r: r.holds_total and r.canonical_type_id == MOBILE and "transaction_date" not in r.fields))


class Document:
    """One or two records under bare keys, and what the read has for them now."""

    def __init__(self, fake: Any, kind: str) -> None:
        self.store, self.kind = fake, kind
        self.id, self.evidence = f"DOC-{uuid4().hex[:8]}", f"EV-{uuid4().hex[:8]}"
        self.engagement = make_engagement()
        records = 2 if kind == "two" else 1
        dates = ({"transaction_date": "2025-01-05"} if kind == "mobile"
                 else {"service_period_start": "2025-01-01", "service_period_end": "2025-01-31"})
        fuel, unit = ("diesel", "gal") if kind == "mobile" else ("natural_gas", "MMBtu")
        self.rows = [{"fuel_type": fuel, "activity_quantity": quantity, "activity_unit": unit,
                      "facility_name": "Kent Cannery", **dates} for quantity in (100, 250)[:records]]
        fake.documents.append({"document_id": self.id, "engagement_id": self.engagement, "org_id": str(ORG_A),
                               "evidence_id": self.evidence, "file_name": "bill.pdf", "mime_type": "application/pdf",
                               "processing_status": "completed"})
        fake.results[self.id], fake.reviews[self.id] = [], []
        self.read()

    def read(self) -> None:
        items = []
        for index, row in enumerate(self.rows, 1):
            for name, value in row.items():
                unit = row["activity_unit"] if name == "activity_quantity" else None
                made = item(name, value, unit, record_index=index, document_id=self.id, evidence_id=self.evidence)
                items.append({**made, "record_key": f"r{index}"})
        canonical = "CT-S1-MOBFUEL" if self.kind == "mobile" else "CT-S1-FUELQTY"
        result = extraction_result(items, str(ORG_A), canonical_type_id=canonical, document_id=self.id,
                                   evidence_id=self.evidence)
        self.store.results[self.id].append({**result, "created_at": datetime.now(UTC).isoformat()})

    def path(self, tail: str = "") -> str:
        return url(self.engagement, tail, self.id)

    def record_accept(self, change: dict[str, Any]) -> list[int]:
        page = call("GET", self.path(), "a_member")
        if page.status_code != 200:
            return [page.status_code]
        body = {**page.json()["record"], **change, "version": page.json()["version"]}
        saved = call("PUT", self.path(), "a_member", body)
        if saved.status_code != 200:
            return [saved.status_code]
        answer = call("POST", self.path("/accept"), "a_member", {"version": saved.json()["version"]})
        return [200, answer.status_code]

    def step(self, rnd: random.Random) -> tuple[Any, ...]:
        kind = rnd.choice(["date", "date", "period", "reread", "reread", "reread", "edit", "all", "undo"])
        dated = ("transaction_date",) if self.kind == "mobile" else ("service_period_start", "service_period_end")
        if kind == "date":
            date = rnd.choice(DATES)
            return kind, date, self.record_accept({"date_kind": "date", "date": date, "period_start": None,
                                                   "period_end": None})
        if kind == "period":
            start, end = sorted(rnd.sample(DATES, 2))
            return kind, start, end, self.record_accept({"date_kind": "period", "date": None, "period_start": start,
                                                         "period_end": end})
        if kind == "reread":
            index, name = rnd.randrange(len(self.rows)), rnd.choice([*dated, *dated, "activity_quantity", "swap"])
            if name == "swap":
                self.rows.reverse()
                value: Any = None
            else:
                value = rnd.choice([41, 100, 140]) if name == "activity_quantity" else rnd.choice([None, *DATES])
                self.rows[index][name] = value
            self.read()
            return kind, index, name, value
        if kind == "edit":
            index, name = rnd.randrange(len(self.rows)) + 1, rnd.choice([*dated, "activity_quantity"])
            value = 41 if name == "activity_quantity" else rnd.choice(DATES)
            found = next(i for i in self.store.results[self.id][-1]["items"]
                         if i["field_name"] == name and i["record_index"] == index)
            answer = call("PUT", f"/api/v1/evidence/{self.evidence}/fields/{name}/review", "a_member",
                          {"candidate": found, "decision": "edited", "reviewed_value": value, "reviewer_note": "x"})
            return kind, index, name, value, answer.status_code
        if kind == "all":
            answer = call("POST", f"{BASE}/{self.engagement}/documents/{self.id}/accept-all", "a_member", {})
            return kind, answer.status_code
        return kind, call("POST", self.path("/undo-accept"), "a_member", {}).status_code

    def state(self) -> tuple[Any, ...]:
        """Every counted figure and every accepted state."""

        settings = call("GET", f"{BASE}/{self.engagement}", "a_member").json()["settings"]
        with scoped(S1Scope.tenant(ORG_A)):
            found = _service(self.store).recalculate(
                {**_engagement(), "id": self.engagement, "settings": settings}, lambda record: True)
        figures = sorted((name, round(float(line["mass_t"]["CO2"]), 9))
                         for name, category in found["categories"].items() for line in (category or {}).get("lines", []))
        tree = call("GET", f"{BASE}/{self.engagement}/evidence-tree", "a_member").json()
        page = call("GET", self.path(), "a_member")
        signed = bool(page.json().get("accepted")) if page.status_code == 200 else page.status_code
        waiting = sorted(a.get("reason", "") for a in found["awaiting_review"])
        return figures, tree["value_totals"], signed, waiting


def run(fake: Any, kind: str, seed: int) -> list[Any]:
    document, rnd, trace = Document(fake, kind), random.Random(f"{kind}-{seed}"), []
    for _ in range(STEPS):
        trace.append((document.step(rnd), document.state()))
    return trace


@pytest.mark.parametrize("kind", ["one", "two", "mobile"])
def test_no_counted_figure_and_no_accepted_state_differs(
        store: Any, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    counted, traces = 0, []
    for seed in range(SEEDS):
        now = run(store, kind, seed)
        with monkeypatch.context() as patch:
            read_dates_as_before(patch)
            before = run(store, kind, seed)
        for step, (new, old) in enumerate(zip(now, before)):
            assert new == old, (kind, seed, step, [t[0] for t in now[: step + 1]])
        counted += sum(1 for _, state in now if state[0])
        traces.append(repr(now))
    assert counted  # the sequences do reach counted records
    if out := os.environ.get("SINGLE_DATE_TRACE"):  # for a run of the same file on another revision
        with open(f"{out}.{kind}", "w") as file:
            file.write("\n".join(traces))
