"""AI-T1 scoring buckets, tallies, the budget guard and the key prompt, on fictional outcomes (no documents)."""

from typing import Any

import pytest
from pydantic import BaseModel

from backend.app.adapters.llm.base import StructuredReply, TokenUsage
from backend.scripts import ai_t1_run as t1
from backend.tools.accuracy.model import MATCH, MISSED, NOT_TARGETED, UNSCORED, WRONG, Outcome


def o(status: str, actual: str = "", *, family: str = "supplier", label: str = "supplier", expected: str = "Acme Power",
      name: str = "fictional.pdf", reason: str = "") -> Outcome:
    return Outcome("T", name, family, status, reason=reason, label=label, expected=expected, actual=actual)


@pytest.mark.parametrize(("rules", "ai", "expected"), [
    (o(MATCH, "Acme Power"), o(MATCH, "ACME POWER"), t1.AGREE),
    (o(WRONG, "Acme Gas"), o(WRONG, "Acme Gas"), t1.AGREE),  # the same wrong value
    (o(WRONG, "Acme Gas"), o(MATCH, "Acme Power"), t1.DISAGREE),
    (o(MISSED), o(MATCH, "Acme Power"), t1.AI_ONLY),
    (o(MISSED), o(WRONG, "Acme Gas"), t1.AI_ONLY),
    (o(MATCH, "Acme Power"), o(MISSED), t1.RULE_ONLY),
    (o(MISSED), o(MISSED), t1.BOTH_MISSED),
    (o(NOT_TARGETED), o(NOT_TARGETED), t1.NOT_TARGETED_CELL),
    (o(UNSCORED, reason="no_mapping"), o(UNSCORED, reason="no_mapping"), t1.UNMAPPED),
    (o(UNSCORED, reason="non_evidence_document"), o(UNSCORED), t1.UNSCORED_CELL),
    (o(MATCH, "Acme Power"), None, ""),  # a dry run: no AI side
])
def test_bucket(rules: Outcome, ai: Outcome | None, expected: str) -> None:
    assert t1.bucket(rules, ai) == expected


def test_numbers_agree_as_numbers() -> None:
    rules = o(WRONG, "1,200.0 kWh", family="activity_quantity", expected="1250")
    ai = o(WRONG, "1200", family="activity_quantity", expected="1250")
    assert t1.bucket(rules, ai) == t1.AGREE


def test_pair_matches_repeated_cells_in_order_and_skips_type_families() -> None:
    rules = [o(MATCH, "1", label="fuel added", expected="1"), o(MISSED, label="fuel added", expected="1"),
             o(MATCH, "CT-X", family="document_recognition", label="(type)", expected="CT-X")]
    ai = [o(MISSED, label="fuel added", expected="1"), o(MATCH, "1", label="fuel added", expected="1"),
          o(MATCH, "CT-X", family="document_recognition", label="(type)", expected="CT-X")]
    pairs = t1.pair(rules, ai)
    assert [(r.status, a.status if a else None) for r, a in pairs] == [(MATCH, MISSED), (MISSED, MATCH), (MATCH, None)]
    assert t1.pair(rules, None)[0][1] is None


def test_tally_counts_and_rates() -> None:
    rows = t1.pair(
        [o(MATCH, "a", label="1"), o(WRONG, "b", label="2"), o(MISSED, label="3"), o(MATCH, "d", label="4"),
         o(NOT_TARGETED, label="5"), o(UNSCORED, label="6", reason="no_mapping")],
        [o(MATCH, "a", label="1"), o(MATCH, "Acme Power", label="2"), o(MATCH, "Acme Power", label="3"),
         o(MISSED, label="4"), o(NOT_TARGETED, label="5"), o(UNSCORED, label="6", reason="no_mapping")])
    t = t1.tally_by(rows, lambda _: "all")["all"]
    assert t.cells == 4
    assert t.rules == {MATCH: 2, WRONG: 1, MISSED: 1}
    assert t.ai == {MATCH: 3, MISSED: 1}
    assert t.buckets == {t1.AGREE: 1, t1.DISAGREE: 1, t1.AI_ONLY: 1, t1.RULE_ONLY: 1}
    assert t.correct == {t1.AGREE: 1, t1.AI_ONLY: 1, t1.RULE_ONLY: 1}
    assert t.not_scored == {t1.NOT_TARGETED_CELL: 1, t1.UNMAPPED: 1}
    assert t.agreement == 0.5
    assert t1.precision(t.rules) == 2 / 3 and t1.recall(t.rules) == 0.5
    assert t1.precision(t.ai) == 1.0 and t1.recall(t.ai) == 0.75


def test_short_values_only() -> None:
    assert t1.short("  a \n b ") == "a b"
    assert len(t1.short("x" * 500)) == t1.VALUE_CHARS


class Fake:
    provider = "anthropic"
    model = "claude-sonnet-5-5"

    def __init__(self, cost: int) -> None:
        self.cost, self.calls = cost, 0

    def structured(self, **_: Any) -> StructuredReply:
        self.calls += 1
        return StructuredReply(outcome="ok", output=None, model=self.model, usage=TokenUsage(10, 10),
                               cost_microusd=self.cost, request_id=None, stop_reason="end_turn", refusal_category=None)


def test_budget_guard_refuses_a_call_that_could_cross_the_budget() -> None:
    inner = Fake(cost=400_000)  # $0.40 a call
    guard = t1.BudgetGuard(inner, max_usd=1.0, worst_case_usd=0.5)  # type: ignore[arg-type]

    def call() -> None:
        guard.structured(system="s", content="c", output_type=BaseModel, max_tokens=1)

    call()  # 0 + 0.5 <= 1
    with pytest.raises(t1.BudgetExceeded):
        call()  # 0.4 + 0.5 <= 1: allowed
        call()  # 0.8 + 0.5 > 1: refused before the call
    assert inner.calls == 2 and guard.refused == 1 and guard.spent_micro == 800_000


class FakeStdin:
    def __init__(self, tty: bool) -> None:
        self.tty = tty

    def isatty(self) -> bool:
        return self.tty


def test_key_comes_from_the_environment_or_a_hidden_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def hidden_prompt(prompt: str) -> str:
        asked.append(prompt)
        return "fictional-key"

    monkeypatch.setattr(t1.getpass, "getpass", hidden_prompt)
    monkeypatch.setattr(t1.sys, "stdin", FakeStdin(True))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "already-set")
    assert t1.obtain_key() == "already-set"
    assert asked == []
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert t1.obtain_key() == "fictional-key"
    assert len(asked) == 1 and "ANTHROPIC_API_KEY" not in t1.os.environ  # never put in the environment
    assert "Sustentra's AI" in asked[0]


def test_plan_names_the_cap_and_never_the_model() -> None:
    settings, worst = t1.ai_settings(5.0, "fictional-key")
    text = t1.plan_text(settings, worst, 5.0, 72)
    assert "Sustentra's AI" in text and "$5.00" in text and "72 keyed documents" in text
    assert settings.ai_model not in text and "claude" not in text.lower()
    assert settings.anthropic_api_key is not None and "fictional-key" not in text
    assert settings.ai_monthly_cap_usd == pytest.approx(5.0 - worst, rel=1e-12)


def test_a_missing_prompt_stops_cleanly_and_log_lines_say_sustentras_ai(monkeypatch: pytest.MonkeyPatch,
                                                                       capsys: pytest.CaptureFixture[str]) -> None:
    import logging

    def no_terminal(prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr(t1.getpass, "getpass", no_terminal)
    monkeypatch.setattr(t1.sys, "stdin", FakeStdin(True))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="no key given"):
        t1.obtain_key()
    record = logging.LogRecord("x", logging.WARNING, "f", 1, "ai extraction: Claude call failed (%s)", ("LookupError",), None)
    assert t1.UserWording().filter(record) and record.getMessage() == "ai extraction: Sustentra's AI call failed (LookupError)"


def test_no_tty_refuses_before_getpass_can_echo_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    def must_not_be_asked(prompt: str) -> str:
        raise AssertionError("getpass must not be reached")

    monkeypatch.setattr(t1.getpass, "getpass", must_not_be_asked)
    monkeypatch.setattr(t1.sys, "stdin", FakeStdin(False))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="no key given"):
        t1.obtain_key()


def test_worst_case_is_a_declined_attempt_plus_a_reply_at_the_dearest_rate_times_retries() -> None:
    from backend.app.adapters.llm.base import MAX_RETRIES
    from backend.app.adapters.llm.pricing import PRICES

    settings, _ = t1.ai_settings(5.0, "fictional-key")
    own = PRICES[settings.ai_provider][settings.ai_model]
    top_in = max(p.input for p in PRICES[settings.ai_provider].values())
    top_out = max(p.output for p in PRICES[settings.ai_provider].values())
    tin, tout = settings.ai_part_tokens, 1000
    expected = (tin * own.input + tout * own.output + tin * top_in + tout * top_out) / 1_000_000
    expected = float(expected) * (1 + MAX_RETRIES) * t1.WORST_CASE_SAFETY
    assert t1.worst_case_call_usd(settings, tout) == pytest.approx(expected, rel=1e-12)
    assert t1.worst_case_call_usd(settings, tout) > 2 * float((tin * own.input + tout * own.output) / 1_000_000)


class _Boom(RuntimeError):
    def __init__(self, status: int | None) -> None:
        super().__init__("boom")
        self.status_code = status


class _Inner:
    provider = "anthropic"
    model = "fictional"

    def __init__(self, behave: str) -> None:
        self.behave = behave

    def structured(self, **_: Any) -> Any:
        if self.behave == "error":
            raise _Boom(500)
        if self.behave == "401":
            raise _Boom(401)
        return StructuredReply(outcome="ok", output=None, model="m", usage=TokenUsage(), cost_microusd=None,
                               request_id=None, stop_reason=None, refusal_category=None)


def _guard(behave: str) -> t1.BudgetGuard:
    return t1.BudgetGuard(_Inner(behave), 10.0, 1.0)  # type: ignore[arg-type]


def _ask(guard: t1.BudgetGuard) -> Any:
    return guard.structured(system="s", content="c", output_type=BaseModel, max_tokens=1)


def test_a_failed_call_is_counted_at_the_worst_case() -> None:
    guard = _guard("error")
    with pytest.raises(_Boom):
        _ask(guard)
    assert guard.spent_micro == 1_000_000 and guard.failed == 1


def test_an_unpriced_reply_is_counted_at_the_worst_case() -> None:
    guard = _guard("ok")
    _ask(guard)
    assert guard.spent_micro == 1_000_000 and guard.unpriced == 1


def test_a_rejected_key_stops_the_run_and_is_not_counted_or_swallowed() -> None:
    guard = _guard("401")
    with pytest.raises(t1.KeyRejected, match="key was rejected"):
        _ask(guard)
    assert not issubclass(t1.KeyRejected, Exception)  # the AI code's `except Exception` cannot swallow it


def test_user_wording_hides_model_ids_and_the_vendor() -> None:
    text = "ai: no price for served model claude-opus-5-5; Anthropic said No price for model 'claude-sonnet-5-5' on anthropic"
    out = t1.user_wording(text)
    assert "claude" not in out.lower() and "anthropic" not in out.lower()
