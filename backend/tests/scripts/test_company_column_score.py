"""The company column scoring script's pure parts, on invented key rows (the real answer key is never in the repo)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.scripts import company_column_score as score_run
from backend.app.services.company_column.values import ENGAGEMENT_KEY, Found, Located

LINE = "s1:stationary:natural-gas:p1"


def found(value_id: str, sheet: str, cell: str, parts: tuple[tuple[str, str, str], ...] = ()) -> Found:
    return Found(value_id, 1.0, None, sheet, cell, "1", "rules", "test", (), parts)


def located(*items: Found, engagement: tuple[Found, ...] = ()) -> Located:
    out = Located()
    for item in items:
        out.line(LINE).found[item.value_id] = item
    for item in engagement:
        out.engagement.found[item.value_id] = item
    return out


def row(value_id: str, cells: str, *, sheet: str = "Calc", absent: bool = False, note: str = "",
        line: str = LINE) -> score_run.KeyRow:
    return score_run.KeyRow(line, value_id, value_id, absent, score_run.key_cells(sheet, cells),
                            score_run.note_cells(sheet, note, ["Calc", "EF table", "Organizational Boundary"]))


def test_key_cells_read_lists_ranges_and_sheet_qualified_cells() -> None:
    assert score_run.key_cells("Calc", "I4:I6") == [("Calc", "I4"), ("Calc", "I5"), ("Calc", "I6")]
    assert score_run.key_cells("monthly tabs", "'Jan-24'!D5, 'Feb-24'!D5") == [("Jan-24", "D5"), ("Feb-24", "D5")]
    assert score_run.key_cells("Calc", "C25, E25, A25") == [("Calc", "C25"), ("Calc", "E25"), ("Calc", "A25")]
    assert score_run.note_cells("Calc", "Also in U4:U5 and Organizational Boundary C4",
                                ["Calc", "Organizational Boundary"]) == [
        ("Calc", "U4"), ("Calc", "U5"), ("Organizational Boundary", "C4")]


def test_each_outcome() -> None:
    assert score_run.judge(row("activity.total", "G25"), located(found("activity.total", "Calc", "G25")))[0] == "correct"
    assert score_run.judge(row("activity.total", "G25"), located(found("activity.total", "Calc", "G26")))[0] == "wrong"
    assert score_run.judge(row("activity.total", "G25"), located())[0] == "missed"
    assert score_run.judge(row("ef.CO2", "D5", sheet="EF table", note="Copied into Calc M4"),
                           located(found("ef.CO2", "Calc", "M4")))[0] == "other copy"
    assert score_run.judge(row("unit_conversion", "I4:I7"), located(found("unit_conversion", "Calc", "I6")))[0] == \
        "correct"
    absent = row("carbon_content", "", absent=True)
    assert score_run.judge(absent, located())[0] == "correct"
    assert score_run.judge(absent, located(found("carbon_content", "Calc", "Z1")))[0] == "wrong"


def test_lists_must_be_exactly_the_keys_cells() -> None:
    records = row("activity.record.*", "G4, G5")
    both = located(found("activity.record.1", "Calc", "G4"), found("activity.record.2", "Calc", "G5"))
    assert score_run.judge(records, both)[0] == "correct"
    assert score_run.judge(records, located(found("activity.record.1", "Calc", "G4")))[0] == "wrong"
    identity = row("identity", "C25, E25, A25")
    parts = (("facility", "Calc", "C25"), ("fuel", "Calc", "E25"), ("scope", "Calc", "A25"))
    assert score_run.judge(identity, located(found("identity", "Calc", "C25", parts)))[0] == "correct"
    assert score_run.judge(identity, located(found("identity", "Calc", "C25", parts[:2])))[0] == "wrong"


def test_engagement_rows_and_the_tally() -> None:
    rows = [row("gwp.CH4", "B47", line=ENGAGEMENT_KEY), row("mass.CO2", "I25"), row("co2e.CO2", "", absent=True)]
    result = score_run.score(rows, located(engagement=(found("gwp.CH4", "Calc", "B47"),)))
    assert result.counts["gwp.CH4"]["correct"] == 1 and result.counts["mass.CO2"]["missed"] == 1
    assert result.absent_ok["co2e.CO2"] == 1 and len(result.notes) == 1


def test_an_answer_key_inside_the_repository_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="outside the repository"):
        score_run.refuse_inside_repo(Path(__file__))
    outside = tmp_path / "key.xlsx"
    outside.write_bytes(b"x")
    assert score_run.refuse_inside_repo(outside) == outside.resolve()


def test_wrong_units_and_spurious_values_are_counted() -> None:
    share = score_run.KeyRow(LINE, "consolidated share", "share", False, [("Calc", "M29")], [], "60%")
    mass = score_run.KeyRow(LINE, "mass", "mass.CO2", False, [("Calc", "I25")], [], "178.278")
    hhv = score_run.KeyRow(LINE, "heat content (hhv)", "hhv.*", False, [("Calc", "I8")], [], "0.1374 MMBtu per gal")
    found = located(
        Found("share", 0.6, "%", "Calc", "M29", "0.6", "rules", "t"),  # 0.6 % is not 60 %
        Found("mass.CO2", 178.278, "kg", "Calc", "I25", "178.278", "rules", "t"),
        Found("hhv.1", 0.1374, "MMBtu/gal", "Calc", "I8", "0.1374", "rules", "t"),
        Found("sum_co2e", 1.0, "t CO2e", "Calc", "L25", "1", "rules", "t"))
    result = score_run.score([share, mass, hhv], found, skipped=2)
    assert result.counts["consolidated share"]["correct"] == 1  # the right cell
    assert dict(result.wrong_unit) == {"consolidated share": 1, "mass": 1}
    assert dict(result.spurious) == {"sum_co2e": 1} and result.skipped == 2
    fraction = located(Found("share", 0.6, "fraction", "Calc", "M29", "0.6", "rules", "t"))
    assert score_run.score([share], fraction).wrong_unit == {}


class FictionalClient:
    provider = "anthropic"
    model = "claude-sonnet-5-5"

    def __init__(self) -> None:
        self.calls = 0

    def structured(self, **_: object) -> object:
        self.calls += 1
        raise AssertionError("no call may be made in these tests")


def test_ai_locator_keeps_the_key_out_of_the_environment_and_prints_the_plan(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import os

    from backend.app.adapters.llm import factory
    from backend.scripts import ai_t1_run as t1

    client = FictionalClient()
    monkeypatch.setattr(factory, "get_llm", lambda settings: client)
    monkeypatch.setattr(t1.getpass, "getpass", lambda prompt: "fictional-key")
    monkeypatch.setattr(t1.sys, "stdin", type("T", (), {"isatty": lambda self: True})())
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    ai, ledger = score_run.ai_locator(2.0, 2)
    err = capsys.readouterr().err
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert "Sustentra's AI" in err and "$2.00" in err and "one call per workbook" in err and "fictional-key" not in err
    assert "claude" not in err.lower()
    assert ai is not None and ledger.spent == 0 and client.calls == 0


def test_a_cap_below_one_worst_case_call_is_refused_up_front(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.adapters.llm import factory

    client = FictionalClient()
    monkeypatch.setattr(factory, "get_llm", lambda settings: client)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fictional-key")
    with pytest.raises(SystemExit, match=r"smallest cap that can make a call is \$\d+\.\d\d"):
        score_run.ai_locator(0.0001, 1)  # far below one worst-case call
    assert client.calls == 0


def test_a_cap_of_exactly_the_stated_minimum_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.adapters.llm import factory
    from backend.app.services.company_column.ai import MAX_OUTPUT_TOKENS
    from backend.scripts import ai_t1_run as t1

    monkeypatch.setattr(factory, "get_llm", lambda settings: FictionalClient())
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fictional-key")
    settings = t1.ai_settings(5.0, "fictional-key")[0]
    minimum = t1.minimum_cap_usd(t1.worst_case_call_usd(settings, MAX_OUTPUT_TOKENS))
    ai, _ = score_run.ai_locator(minimum, 1)
    assert ai is not None


def test_no_terminal_gives_a_clear_message(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.scripts import ai_t1_run as t1

    def no_terminal(prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr(t1.getpass, "getpass", no_terminal)
    monkeypatch.setattr(t1.sys, "stdin", type("T", (), {"isatty": lambda self: True})())
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="no key given"):
        score_run.ai_locator(2.0, 1)


def test_a_rejected_key_stops_the_scoring_with_a_clear_message(monkeypatch: pytest.MonkeyPatch,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    from backend.scripts import ai_t1_run as t1

    def rejected(*_: object, ai: object = None, **__: object) -> object:
        if ai is None:  # the rules-only pass for the same workbook still runs
            return located()
        raise t1.KeyRejected(t1.KEY_REJECTED)

    monkeypatch.setattr(score_run, "ai_locator", lambda *a, **k: (object(), None))
    monkeypatch.setattr(score_run.locator, "locate", rejected)
    key = Path(__file__)  # outside nothing: patch the repo guard instead
    monkeypatch.setattr(score_run, "refuse_inside_repo", lambda p: p)
    import types

    monkeypatch.setattr(score_run.locator, "parse_workbook", lambda *a, **k: types.SimpleNamespace(sheets=[]))
    monkeypatch.setattr(score_run, "read_key", lambda *a, **k: [])
    assert score_run.main(["--ai", "--key", str(key)]) == 2
    captured = capsys.readouterr()
    assert "key was rejected" in captured.err
    # the workbook where the 401 happened keeps its rules-only score; the other one is listed as not read
    assert "rules only: the AI was stopped" in captured.out and "Not read (the run stopped): Sample B" in captured.out


def test_main_at_the_shown_minimum_cap_makes_a_call(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import types

    from backend.app.adapters.llm import factory
    from backend.app.services import ai_usage
    from backend.app.services.company_column.ai import MAX_OUTPUT_TOKENS
    from backend.scripts import ai_t1_run as t1

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fictional-key")
    inner = FictionalClient()
    inner.structured = lambda **_: types.SimpleNamespace(cost_microusd=1)  # type: ignore[method-assign]
    monkeypatch.setattr(factory, "get_llm", lambda settings: inner)
    worst = t1.worst_case_call_usd(t1.ai_settings(5.0, "fictional-key")[0], MAX_OUTPUT_TOKENS)
    minimum = t1.minimum_cap_usd(worst)
    seen: list[object] = []

    def locate(grid: object, lines: object, *, ai: object = None, **_: object) -> object:
        settings = ai.settings  # type: ignore[attr-defined]
        assert not ai_usage.cap_reached(0, settings.ai_monthly_cap_usd)  # room for a call under production's limit
        ai._client_factory(None).structured(system="s", content="c", output_type=dict, max_tokens=1)  # type: ignore[attr-defined]
        seen.append(1)
        return located()

    monkeypatch.setattr(score_run.locator, "locate", locate)
    monkeypatch.setattr(score_run, "refuse_inside_repo", lambda p: p)
    monkeypatch.setattr(score_run.locator, "parse_workbook", lambda *a, **k: types.SimpleNamespace(sheets=[]))
    monkeypatch.setattr(score_run, "read_key", lambda *a, **k: [])
    assert score_run.main(["--ai", "--max-usd", f"{minimum:.2f}", "--key", str(Path(__file__))]) == 0
    assert len(seen) == 2
