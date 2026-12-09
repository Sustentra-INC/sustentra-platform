"""``--ai-independent``: the AI's own reading scored against the extractor. Fake client and recorded replies only."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from backend.app.adapters.llm.base import StructuredReply, TokenUsage
from backend.app.services import ai_extraction, ai_record_fill
from backend.tools.accuracy import cli, independent
from backend.tools.accuracy.ai_replay import RecordingClaude, ReplayClaude
from backend.tools.accuracy.model import MATCH, MISSED, WRONG, ExtractedDoc, Item, Outcome
from backend.tools.accuracy.runner import build_service
from backend.tools.accuracy.scorer import records_of

LOG = (
    "Date,Hours Run,Fuel Added (gal),Fuel Type,Operator\n"
    "03/05/2031,1.5,10.0,Diesel,A. Operator\n"
    "03/12/2031,2.0,3.5,Diesel,A. Operator\n"
)
KEY = (
    "filename,facility,document_type,field,expected_value,unit,page\n"
    "synthetic_log.csv,Plant Z,Generator run log (CSV),[row 2 03/05/2031] fuel added,10.0,gal,line 2\n"
    "synthetic_log.csv,Plant Z,Generator run log (CSV),[row 3 03/12/2031] fuel added,3.5,gal,line 3\n"
)


class Scripted:
    """A client that answers every call with the readings it is given and keeps what it was shown."""

    provider = "anthropic"
    model = "claude-sonnet-5-5"

    def __init__(self, readings: list[dict[str, str]], usage: TokenUsage = TokenUsage(1_000, 200), cost: int = 5_000) -> None:
        self.readings, self.usage, self.cost = readings, usage, cost
        self.prompts: list[str] = []

    def structured(self, *, system: str, content: Any, output_type: type[BaseModel], max_tokens: int) -> StructuredReply:  # type: ignore[type-arg]
        self.prompts.append(str(content))
        return StructuredReply("ok", output_type.model_validate({"readings": self.readings}), self.model, self.usage,
                               self.cost, None, "end_turn")


def reading(record: str, field: str, value: str, quote: str, line: str) -> dict[str, str]:
    return {"record_id": record, "field_name": field, "value": value, "unit": "gal" if field == "activity_quantity" else "",
            "quote": quote, "line": line}


READINGS = [
    reading("R1", "activity_quantity", "10.0", "10.0 | Diesel", "L2"),  # right
    reading("R2", "activity_quantity", "2.0", "2.0 | 3.5", "L3"),  # a different number, printed on the row: wrong
    reading("R1", "transaction_id", "A. Operator", "Diesel | A. Operator", "L2"),  # a field no key family maps
]


def folder(tmp_path: Path, text: str = LOG) -> tuple[Path, Path]:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "synthetic_log.csv").write_text(text, encoding="utf-8")
    key = tmp_path / "key.csv"
    key.write_text(KEY, encoding="utf-8")
    return docs, key


def run(tmp_path: Path, client: Any, docs: Path, key: Path) -> dict[str, Any]:
    rules, _ = build_service(None)
    ai, ledger, timer, clock = independent.build_ai(client)
    return independent.run_set("S", docs, key, rules, ai, ledger, timer, clock)


def test_independent_read_scores_the_ai_against_the_extractor(tmp_path: Path) -> None:
    docs, key = folder(tmp_path)
    summary = run(tmp_path, Scripted(READINGS), docs, key)
    quantity = summary["families"]["activity_quantity"]
    # the extractor read both rows right; the AI got row 1 right and row 2 wrong
    assert quantity["extractor"]["match"] == 2 and quantity["extractor"]["precision"] == 1.0
    assert quantity["ai"]["match"] == 1 and quantity["ai"]["wrong"] == 1 and quantity["ai"]["precision"] == 0.5
    assert quantity["agree"] == 1 and quantity["disagreements"] == 1
    assert quantity["extractor_only_correct"] == 1 and quantity["ai_only_correct"] == 0 and quantity["both_wrong"] == 0
    assert summary["disagreement_ids"] == [{"document": "synthetic_log.csv", "family": "activity_quantity",
                                            "label": "[row 3 03/12/2031] fuel added", "record": None}]
    assert summary["unmapped_ai_fields"] == {"transaction_id": 1}


def test_cost_tokens_and_parts_are_summed(tmp_path: Path) -> None:
    docs, key = folder(tmp_path)
    summary = run(tmp_path, Scripted(READINGS, TokenUsage(1_000, 200), 5_000), docs, key)
    cost = summary["cost"]
    assert cost["input_tokens"] == 1_000 and cost["output_tokens"] == 200 and cost["usd"] == 0.005 and cost["parts"] == 1
    assert cost["per_document"][0]["usd"] == 0.005 and cost["per_document"][0]["calls"] == 1
    assert summary["read_in_part"] == {"count": 0, "documents": []}


def test_summaries_add_up_over_documents() -> None:
    def doc(name: str, usd: int, tokens: int) -> dict[str, Any]:
        return {"filename": name, "parts": 2, "calls": 2, "input_tokens": tokens, "output_tokens": 10, "cost_microusd": usd,
                "wall_s": 1.5, "not_read": "pages 3–4" if name == "b" else None, "dropped": {"quote_not_on_document": 1},
                "conflicts": 1, "parts_planned": 2, "table_overlap_parts": 1, "ai_values": {"x": 2}}

    out = independent.summarize("S", [doc("a", 100_000, 50), doc("b", 250_000, 70)], [], [], 0)
    assert out["cost"]["usd"] == 0.35 and out["cost"]["input_tokens"] == 120 and out["cost"]["wall_s"] == 3.0
    assert out["cost"]["parts"] == 4
    assert out["read_in_part"] == {"count": 1, "documents": ["b"]}
    assert out["edge_problems"]["dropped_by_reason"] == {"quote_not_on_document": 2}
    assert out["edge_problems"]["ai_conflict_values"] == 2 and out["edge_problems"]["parts_with_table_overlap"] == 2
    assert out["unmapped_ai_fields"] == {"x": 4}
    assert "records_split_across_a_part_boundary" in out["edge_problems"]["not_measurable"]


def outcome(family: str, status: str, actual: str = "", label: str = "l") -> Outcome:
    return Outcome("S", "f.pdf", family, status, label=label, expected="5", actual=actual)




def test_agreement_maths() -> None:
    ext = [outcome("a", MATCH, "5", "1"), outcome("a", MISSED, "", "2"), outcome("a", MATCH, "5", "3"),
           outcome("a", WRONG, "7", "4"), outcome("a", WRONG, "7", "5"), outcome("a", MISSED, "", "6"),
           outcome("document_recognition", MATCH, label="(document)")]
    ai = [outcome("a", MATCH, "5", "1"), outcome("a", MATCH, "5", "2"), outcome("a", WRONG, "9", "3"),
          outcome("a", WRONG, "7", "4"), outcome("a", WRONG, "8", "5"), outcome("a", MISSED, "", "6"),
          outcome("document_recognition", MATCH, label="(document)")]
    pairs, detail = independent.compare(ext, ai)
    assert set(pairs) == {"a"}  # the type is the extractor's in both readings: not compared
    assert pairs["a"] == {"paired": 6, "agree": 2, "ai_only_correct": 1, "extractor_only_correct": 1, "both_wrong": 3,
                          "both_missed": 1, "disagreements": 2}
    assert [d["label"] for d in detail] == ["3", "5"]


def test_a_cell_one_reading_could_not_score_is_not_paired() -> None:
    ext = [outcome("a", MATCH, "5", "1"), outcome("a", "not_targeted", label="2")]
    ai = [outcome("a", MATCH, "5", "1"), outcome("a", "not_targeted", label="2")]
    assert independent.compare(ext, ai)[0]["a"]["paired"] == 1


def test_independent_prompt_asks_every_field_and_shows_no_extractor_value(tmp_path: Path) -> None:
    docs, key = folder(tmp_path)
    client = Scripted([])
    run(tmp_path, client, docs, key)
    prompt = client.prompts[0]
    assert "Fields to read: activity_quantity, activity_unit, fuel_type" in prompt  # the extractor filled them: asked anyway
    assert "Already read by the rules" not in prompt


def test_default_path_is_unchanged(tmp_path: Path) -> None:
    # the header still says what the rules read, and only the fields the rules left empty are asked
    assert "Already read by the rules: account_number = 7" in ai_extraction.document_header(
        "T", "f", [{"field_name": "account_number", "normalized_value": 7}])
    assert "Already read by the rules" not in ai_extraction.document_header("T", "f", [], hints=False)
    docs, _ = folder(tmp_path)
    client = Scripted([])
    rules, _o = build_service(None)
    out = rules.process_local_document(str(docs / "synthetic_log.csv"), engagement_id="e", persist_run=False, org_id=None)
    ai, *_ = independent.build_ai(client)
    default = ai.assist(parser_output=out["parser_output"], extraction_result=out["extraction_result"],
                        extraction_targets=out["extraction_targets"], canonical_type_id="CT-S1-UNLISTED-LOG",
                        file_name="synthetic_log.csv", org_id=independent.HARNESS_ORG_ID, engagement_id="e")
    # (an unlisted type: the default read is as before the per-type fill rule, which narrows CT-S1-MOBFUEL, see below)
    asked = client.prompts[0].split("Fields to read:")[1]
    assert asked.startswith(" fueling_location") and "activity_quantity" not in asked
    # the extractor's values are untouched by a default read
    assert [i["normalized_value"] for i in default.result["items"] if i["field_name"] == "activity_quantity"] == [10, 3.5]


def test_the_per_type_fill_rule_narrows_a_default_read_but_never_the_independent_read(tmp_path: Path) -> None:
    """Production's gap-fill of a log asks header fields only (ai_fill_policy); the AI-T1 independent read is a
    measurement of the AI's whole reading, so it still asks every field."""

    docs, _ = folder(tmp_path)
    rules, _o = build_service(None)
    out = rules.process_local_document(str(docs / "synthetic_log.csv"), engagement_id="e", persist_run=False, org_id=None)

    def first_ask(**over: Any) -> str:
        client = Scripted([])
        ai, *_ = independent.build_ai(client)
        ai.assist(parser_output=out["parser_output"], extraction_result=out["extraction_result"],
                  extraction_targets=out["extraction_targets"], canonical_type_id="CT-S1-MOBFUEL",
                  file_name="synthetic_log.csv", org_id=independent.HARNESS_ORG_ID, engagement_id="e", **over)
        return client.prompts[0].split("Fields to read:")[1].split("\n")[0] if client.prompts else ""

    default = first_ask()
    assert "activity_quantity" not in default and "fueling_location" not in default  # header fields (or none) only
    assert "activity_quantity" in first_ask(independent=True)


def test_blank_values_keeps_the_record_structure_only() -> None:
    result = {"items": [{"field_name": "x", "record_index": 3, "record_key": "k", "raw_value": "1", "normalized_value": 1,
                         "unit": "gal", "confidence": 0.9, "validation_flags": ["w"], "source_reference": {"a": 1}}]}
    blank = ai_record_fill.blank_values(result)["items"][0]
    assert blank["record_index"] == 3 and blank["record_key"] == "k"
    assert blank["raw_value"] is blank["normalized_value"] is blank["unit"] is blank["confidence"] is None
    assert blank["validation_flags"] == [] and result["items"][0]["normalized_value"] == 1  # the input is not changed


def test_the_extractors_ids_find_the_record_but_never_the_value() -> None:
    located = Item("transaction_date", "2031-03-05", "2031-03-05", None, 1.0, record=1)
    ai_value = Item("activity_quantity", "10", 10, "gal", 0.6, record=1)
    doc = ExtractedDoc(filename="f", items=[ai_value], locators=[located])
    (record,) = records_of(doc)
    assert record.items == {"activity_quantity": ai_value} and record.dates
    assert not records_of(ExtractedDoc(filename="f", items=[ai_value]))[0].dates


def test_reason_per_value_is_reported_as_not_returned() -> None:
    assert independent.reason_per_value() == "not returned"


def test_independent_refuses_to_run_without_record_or_replay(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    docs, key = folder(tmp_path)
    assert cli.main(["--ai-independent", "--set", "S", str(docs), str(key), "--out", str(tmp_path / "out")]) == 2
    assert "--ai-record" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_replay_reproduces_a_recording_and_writes_the_reports(tmp_path: Path) -> None:
    docs, key = folder(tmp_path)
    replies = tmp_path / "replies"
    recorded = run(tmp_path, RecordingClaude(Scripted(READINGS), replies), docs, key)  # type: ignore[arg-type]
    out = tmp_path / "out"
    code = cli.main(["--ai-independent", "--ai-replay", str(replies), "--set", "S", str(docs), str(key), "--out", str(out)])
    assert code == 0
    scores = json.loads((out / "independent_scores.json").read_text(encoding="utf-8"))
    assert scores["mode"] == "ai-replay+independent" and scores["reason_per_value"] == "not returned"
    replayed = scores["sets"]["S"]
    assert replayed["families"] == json.loads(json.dumps(recorded["families"]))
    assert replayed["cost"]["usd"] == recorded["cost"]["usd"] == 0.005
    assert replayed["disagreement_ids"]  # ids are in the JSON ...
    report = (out / "independent_report.md").read_text(encoding="utf-8")
    assert "activity_quantity" in report and "synthetic_log" not in report and "row 3" not in report  # ... not the markdown


def test_replay_with_a_missing_reply_fails_the_run(tmp_path: Path) -> None:
    docs, key = folder(tmp_path)
    (tmp_path / "empty").mkdir()
    code = cli.main(["--ai-independent", "--ai-replay", str(tmp_path / "empty"), "--set", "S", str(docs), str(key),
                     "--out", str(tmp_path / "out")])
    assert code == 2


def test_replayed_wall_time_is_what_was_recorded(tmp_path: Path) -> None:
    docs, key = folder(tmp_path)
    replies = tmp_path / "replies"
    run(tmp_path, RecordingClaude(Scripted(READINGS), replies), docs, key)  # type: ignore[arg-type]
    for path in replies.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["duration_s"] = 12.5
        path.write_text(json.dumps(data), encoding="utf-8")
    summary = run(tmp_path, ReplayClaude(replies, model="claude-sonnet-5-5"), docs, key)
    assert summary["cost"]["wall_s"] == 12.5


@pytest.mark.parametrize("text", ["", "\n\n", "Datum,Menge\néè,‮\n" * 3, "x," * 50_000])
def test_hostile_documents_do_not_break_the_run(tmp_path: Path, text: str) -> None:
    docs, key = folder(tmp_path, text)
    summary = run(tmp_path, Scripted(READINGS), docs, key)
    assert summary["documents"] == 1


def test_a_failing_client_is_a_read_in_part_not_a_crash(tmp_path: Path) -> None:
    class Broken(Scripted):
        def structured(self, **kwargs: Any) -> Any:
            raise TimeoutError("no network")

    docs, key = folder(tmp_path)
    summary = run(tmp_path, Broken([]), docs, key)
    assert summary["read_in_part"]["count"] == 1 and summary["cost"]["usd"] == 0
    assert summary["families"]["activity_quantity"]["ai"]["missed"] == 2


def test_agreement_uses_the_scorers_comparison() -> None:
    assert independent.same_reading("10", "10.0") and independent.same_reading("1,000", "1000.00")
    assert independent.same_reading("2031-03-05", "03/05/2031")
    assert not independent.same_reading("10", "10.5") and not independent.same_reading("", "")
    assert independent.same_reading("1000", "1000.5", total=True) and not independent.same_reading("1000", "1000.5")
    assert independent.same_reading("Acme Power Co.", "acme power co")


def test_reports_are_labelled_with_what_the_extractor_still_provides(tmp_path: Path) -> None:
    docs, key = folder(tmp_path)
    replies = tmp_path / "replies"
    run(tmp_path, RecordingClaude(Scripted(READINGS), replies), docs, key)  # type: ignore[arg-type]
    out = tmp_path / "out"
    cli.main(["--ai-independent", "--ai-replay", str(replies), "--set", "S", str(docs), str(key), "--out", str(out)])
    scores = json.loads((out / "independent_scores.json").read_text(encoding="utf-8"))
    assert scores["ai_mode"] == scores["sets"]["S"]["ai_mode"] == "independent_values_extractor_structure"
    split = scores["sets"]["S"]["families_by_document_structure"]
    assert split["multi_record"]["documents"] == 1 and split["single_record"]["documents"] == 0
    assert split["multi_record"]["families"]["activity_quantity"]["ai"]["match"] == 1
    report = (out / "independent_report.md").read_text(encoding="utf-8")
    assert "AI values given the extractor's document type and records (record splitting and row selection come from the extractor)" in report
    assert "multi-record documents (1)" in report


def test_unpriced_calls_make_the_cost_a_lower_bound(tmp_path: Path) -> None:
    docs, key = folder(tmp_path)
    summary = run(tmp_path, Scripted(READINGS, cost=None), docs, key)  # type: ignore[arg-type]
    assert summary["cost"]["unpriced_calls"] == 1 and summary["cost"]["usd_is_lower_bound"] is True
    text = independent.render_markdown({"S": summary}, "ai-replay")
    assert "cost incomplete: 1 calls unpriced" in text and "at least" in text
    priced = run(tmp_path, Scripted(READINGS), docs, key)
    assert priced["cost"]["unpriced_calls"] == 0 and "incomplete" not in independent.render_markdown({"S": priced}, "x")


def test_a_document_stopped_by_the_cap_before_its_first_call_is_read_in_part(tmp_path: Path) -> None:
    from backend.app.core.config import get_settings

    docs, key = folder(tmp_path)
    client = Scripted(READINGS)
    rules, _ = build_service(None)
    ai, ledger, timer, clock = independent.build_ai(client, get_settings().model_copy(update={"ai_monthly_cap_usd": 0.0}))
    summary = independent.run_set("S", docs, key, rules, ai, ledger, timer, clock)
    assert client.prompts == [] and summary["read_in_part"]["count"] == 1
    assert summary["read_in_part"]["documents"] == ["synthetic_log.csv"]


def test_record_fails_fast_without_a_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    from backend.app.core import config

    current = config.get_settings()
    monkeypatch.setattr(config, "get_settings",
                        lambda: current.model_copy(update={"ai_provider": "anthropic", "anthropic_api_key": None}))
    docs, key = folder(tmp_path)
    code = cli.main(["--ai-independent", "--ai-record", str(tmp_path / "r"), "--set", "S", str(docs), str(key),
                     "--out", str(tmp_path / "out")])
    err = capsys.readouterr().err
    assert code == 2 and "read -rs ANTHROPIC_API_KEY" in err and not (tmp_path / "out").exists()
