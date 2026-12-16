"""The AI-first comparison tool: key parsing, scoring (fields, holds, alternates), the plan before any call, and that
no AI call is made without --allow-paid-calls. Fictional documents and a fake AI only: no network, no paid call."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from backend.app.adapters.llm.base import StructuredReply, TokenUsage
from backend.tools.accuracy import ai_first_compare as cmp

HEADER = ("file,record_index,document_type,service_period_start,service_period_end,activity_quantity,unit,"
          "facility_or_service_address,account_number,meter_number,notes\n")
GAS_TEXT = ("Northwind Gas Company\nNatural Gas Statement\nAccount Number NW-4410-2291\n"
            "Service Address 12 Elm Street, Springfield\nService Period Jan 1, 2025 to Jan 31, 2025\n"
            "Total Usage 1,840 Therms\n")


def write_key(path: Path, rows: list[str]) -> Path:
    path.write_text(HEADER + "".join(r + "\n" for r in rows), encoding="utf-8")
    return path


def item(field: str, value: Any, raw: Any = None, unit: str | None = None, flags: list[str] | None = None,
         ) -> dict[str, Any]:
    return {"field_name": field, "normalized_value": value, "raw_value": value if raw is None else raw, "unit": unit,
            "validation_flags": flags or []}


def record(start: str, end: str, raw_qty: str, printed_unit: str, stored: float, stored_unit: str,
           meter: str | None = None, flags: list[str] | None = None) -> dict[str, dict[str, Any]]:
    out = {"service_period_start": item("service_period_start", start),
           "service_period_end": item("service_period_end", end),
           "activity_quantity": item("activity_quantity", stored, raw_qty, stored_unit, flags),
           "activity_unit": item("activity_unit", stored_unit, printed_unit),
           "service_address": item("service_address", "12 Elm Street, Springfield"),
           "account_number": item("account_number", "NW-4410-2291")}
    if meter:
        out["meter_number"] = item("meter_number", meter)
    return out


def test_key_reads_alternates_and_holds(tmp_path: Path) -> None:
    key = cmp.read_key(write_key(tmp_path / "k.csv", [
        "a.pdf,1,natural_gas,2025-01-01,2025-01-31,\"1,840\",therm,12 Elm Street,NW-4410-2291,,ALT ACCEPTED: 1789 ccf",
        "b.pdf,1,natural_gas,,,,,,,,HOLD: steam bill",
        "c.pdf,1,electricity,2025-03-01,2025-03-31,\"12,5\",MWh,,,,",
    ]))
    a = key["a.pdf"][0]
    assert a.quantity == Decimal("1840") and a.alternates == ((Decimal("1789"), "ccf"),) and not a.hold
    assert key["b.pdf"][0].hold and key["b.pdf"][0].quantity is None
    assert key["c.pdf"][0].quantity == Decimal("12.5")  # decimal comma


def test_scoring_fields_alternates_conversion_and_silent_wrong(tmp_path: Path) -> None:
    key = cmp.read_key(write_key(tmp_path / "k.csv", [
        "a.pdf,1,natural_gas,2025-01-01,2025-01-31,1840,therm,12 Elm Street,NW-4410-2291,,ALT ACCEPTED: 1789 ccf",
        "a.pdf,2,natural_gas,2025-02-01,2025-02-28,1620,therm,12 Elm Street,NW-4410-2291,,",
        "a.pdf,3,natural_gas,2025-03-01,2025-03-31,1410,therm,,,,",
    ]))
    reading = cmp.Reading(records=[
        record("2025-01-01", "2025-01-31", "1,789", "ccf", 1789, "ccf"),  # the accepted alternate
        record("2025-02-01", "2025-02-28", "1,620", "therm", 162, "MMBtu"),  # as printed
        record("2025-03-01", "2025-03-31", "1,401", "therm", 140.1, "MMBtu"),  # wrong, with no warning
    ])
    score, cells = cmp.score_document(key["a.pdf"], reading, "a.pdf", "ai_first")
    assert score.fields["activity_quantity"] == {cmp.MATCH: 2, cmp.WRONG: 1}
    assert score.silent_wrong["activity_quantity"] == 1
    assert score.fields["facility_or_service_address"][cmp.MATCH] == 2
    assert score.fields["service_period_end"][cmp.MATCH] == 3
    converted = cmp.Reading(records=[record("2025-03-01", "2025-03-31", "", "", 141, "MMBtu",
                                            flags=["ai_disagrees"])])
    score2, _ = cmp.score_document(key["a.pdf"][2:], converted, "a.pdf", "rules")
    assert score2.fields["activity_quantity"][cmp.MATCH] == 1  # 1,410 therm is 141 MMBtu
    assert any(c.outcome == cmp.WRONG for c in cells)


def test_holds_are_their_own_category(tmp_path: Path) -> None:
    key = cmp.read_key(write_key(tmp_path / "k.csv", [
        "h.pdf,1,natural_gas,,,,,,,,HOLD: steam",
        "v.pdf,1,electricity,2025-03-01,2025-03-31,12450,kWh,,,,",
    ]))
    one = record("2025-03-01", "2025-03-31", "12,450", "kWh", 12.45, "MWh")
    assert cmp.score_document(key["h.pdf"], cmp.Reading(held=True), "h.pdf", "r")[0].holds == {cmp.CORRECT_HOLD: 1}
    assert cmp.score_document(key["h.pdf"], cmp.Reading(records=[one]), "h.pdf", "r")[0].holds == {cmp.WRONG_READ: 1}
    assert cmp.score_document(key["h.pdf"], cmp.Reading(), "h.pdf", "r")[0].holds == {cmp.MISSED_HOLD: 1}
    unneeded, _ = cmp.score_document(key["v.pdf"], cmp.Reading(held=True, records=[one]), "v.pdf", "r")
    assert unneeded.holds == {cmp.UNNEEDED_HOLD: 1} and unneeded.fields["activity_quantity"][cmp.MISSED] == 1
    ok, _ = cmp.score_document(key["v.pdf"], cmp.Reading(records=[one]), "v.pdf", "r")
    assert ok.fields["activity_quantity"][cmp.MATCH] == 1  # 12,450 kWh as printed


class FakeAI:
    provider = "anthropic"
    model = "claude-sonnet-5-5"

    def __init__(self) -> None:
        self.calls = 0

    def structured(self, *, system: str, content: Any, output_type: Any, max_tokens: int) -> StructuredReply[Any]:
        self.calls += 1
        data = {"document_kind": "natural_gas_bill", "kind_quote": "Natural Gas Statement", "kind_line": "L2",
                "document_values": [{"field_name": "account_number", "value": "NW-4410-2291", "unit": "",
                                     "quote": "Account Number NW-4410-2291", "line": "L3"}],
                "records": [{"readings": [
                    {"field_name": "service_period_start", "value": "Jan 1, 2025",
                     "quote": "Service Period Jan 1, 2025 to Jan 31, 2025", "line": "L5", "unit": ""},
                    {"field_name": "service_period_end", "value": "Jan 31, 2025",
                     "quote": "Service Period Jan 1, 2025 to Jan 31, 2025", "line": "L5", "unit": ""},
                    {"field_name": "activity_quantity", "value": "1,840", "quote": "Total Usage 1,840 Therms",
                     "line": "L6", "unit": "therm"}]}]}
        return StructuredReply(outcome="ok", output=output_type.model_validate(data), model=self.model,
                               usage=TokenUsage(input_tokens=800, output_tokens=300), cost_microusd=7_000,
                               request_id=None, stop_reason="end_turn")


@pytest.fixture()
def corpus(tmp_path: Path) -> tuple[Path, Path, Path]:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "gas-jan.txt").write_text(GAS_TEXT, encoding="utf-8")
    key = write_key(tmp_path / "key.csv", [
        "gas-jan.txt,1,natural_gas,2025-01-01,2025-01-31,1840,therm,12 Elm Street,NW-4410-2291,,"])
    return docs, key, tmp_path / "out"


def test_without_the_flag_no_call_is_made_and_the_plan_is_printed(corpus: tuple[Path, Path, Path],
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    docs, key, out = corpus
    built: list[Any] = []
    assert cmp.main([str(docs), str(key), "--out", str(out)], client_factory=lambda s: built.append(s)) == 0
    assert built == []  # no client, no call
    err = capsys.readouterr().err
    assert "Hard cap: $10.00" in err and "Estimated:" in err and "No AI call made" in err
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "rules only" in summary and "Claude" not in summary


def test_with_the_flag_reads_ai_first_and_scores_both(corpus: tuple[Path, Path, Path],
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    docs, key, out = corpus
    fake = FakeAI()
    assert cmp.main([str(docs), str(key), "--out", str(out), "--max-usd", "5", "--allow-paid-calls"],
                    client_factory=lambda s: fake) == 0
    assert fake.calls == 1
    printed = capsys.readouterr()
    assert printed.err.index("Hard cap: $5.00") < printed.err.index("AI-first: gas-jan.txt")  # the plan comes first
    documents = (out / "documents.csv").read_text(encoding="utf-8")
    assert "gas-jan.txt,CT-S1-FUELQTY,yes" in documents and "0.007000" in documents
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "| activity_quantity | 100.0% | 100.0% | 1/0/0 | 0 | 100.0% | 100.0% | 1/0/0 | 0 |" in summary


def test_refuses_paths_inside_the_repository(corpus: tuple[Path, Path, Path]) -> None:
    docs, key, _ = corpus
    inside = Path(__file__).resolve().parent / "out-should-not-exist"
    with pytest.raises(SystemExit):
        cmp.main([str(docs), str(key), "--out", str(inside)])
    assert not inside.exists()


def test_max_usd_is_a_hard_cap(corpus: tuple[Path, Path, Path]) -> None:
    from backend.app.services import ai_first_extraction as af
    from backend.scripts import ai_t1_run as t1

    docs, key, out = corpus
    (docs / "gas-feb.txt").write_text(GAS_TEXT, encoding="utf-8")
    base, _ = t1.ai_settings(5.0, replay=True)
    worst = t1.worst_case_call_usd(base, out_tokens=af.MAX_OUTPUT_TOKENS)
    fake = FakeAI()
    expensive = fake.structured

    def dear(**kwargs: Any) -> StructuredReply[Any]:  # each reply costs a whole worst case
        reply = expensive(**kwargs)
        return StructuredReply(outcome=reply.outcome, output=reply.output, model=reply.model, usage=reply.usage,
                               cost_microusd=round(worst * 1_000_000), request_id=None, stop_reason="end_turn")

    fake.structured = dear  # type: ignore[method-assign]
    key.write_text(key.read_text(encoding="utf-8")
                   + "gas-feb.txt,1,natural_gas,2025-01-01,2025-01-31,1840,therm,12 Elm Street,NW-4410-2291,,\n",
                   encoding="utf-8")
    cap = round(worst * 1.5, 4)
    assert cmp.main([str(docs), str(key), "--out", str(out), "--max-usd", str(cap), "--allow-paid-calls"],
                    client_factory=lambda s: fake) == 0
    assert fake.calls == 1  # a second call could pass the cap: it is never made
    documents = (out / "documents.csv").read_text(encoding="utf-8").splitlines()
    assert sum(1 for row in documents if row.endswith(",0,0,0,0.000000,") or "0.000000" in row) == 1
    assert "read in part" in (out / "summary.md").read_text(encoding="utf-8")  # the document left unread says so
