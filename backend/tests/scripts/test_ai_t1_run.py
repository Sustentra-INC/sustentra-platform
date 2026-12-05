"""AI-T1 scoring buckets, tallies, the budget guard and the key prompt, on fictional outcomes (no documents)."""

import csv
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


# --- follow-ups: refusals cost nothing, a cap below one call, a 401 partway ---------------------------------------------


class _Priced(_Inner):
    """Replies priced at $0.25; raises ``status`` (if given) on the calls whose index is in ``fail_on``."""

    def __init__(self, status: int | None = None, fail_on: tuple[int, ...] = ()) -> None:
        super().__init__("ok")
        self.status, self.fail_on, self.n = status, fail_on, 0

    def structured(self, **_: Any) -> Any:
        self.n += 1
        if self.n in self.fail_on:
            raise _Boom(self.status)
        return StructuredReply(outcome="ok", output=None, model="m", usage=TokenUsage(), cost_microusd=250_000,
                               request_id=None, stop_reason=None, refusal_category=None)


class _Req:
    def __init__(self, retry: str | None) -> None:
        self.headers = {} if retry is None else {"x-stainless-retry-count": retry}


class _BoomWithRequest(_Boom):
    """What the adapter raises: its own error, caused by the SDK's, whose request carries the retry count."""

    def __init__(self, status: int, retry: str | None) -> None:
        super().__init__(status)
        self.__cause__ = type("SdkError", (Exception,), {"request": _Req(retry)})()


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422])
def test_a_status_the_sdk_never_retries_counts_zero(status: int) -> None:
    guard = t1.BudgetGuard(_Priced(status, (1,)), 15.0, 1.0)  # type: ignore[arg-type]
    with pytest.raises(_Boom if status != 401 else t1.KeyRejected):
        _ask(guard)
    assert guard.spent_micro == 0 and guard.priced_micro == 0 and guard.failed == 1


@pytest.mark.parametrize("status", [429, 409])
def test_a_first_attempt_refusal_counts_zero_but_after_a_retry_or_unknown_it_keeps_the_worst_case(status: int) -> None:
    class Inner(_Priced):
        def structured(self, **_: Any) -> Any:
            raise _BoomWithRequest(status, self.behave)  # type: ignore[arg-type]

    for retry, expected in (("0", 0), ("1", 1_000_000), (None, 1_000_000)):
        inner = Inner(status, (1,))
        inner.behave = retry  # type: ignore[assignment]
        guard = t1.BudgetGuard(inner, 15.0, 1.0)  # type: ignore[arg-type]
        with pytest.raises(_Boom):
            _ask(guard)
        assert guard.spent_micro == expected, (status, retry)


@pytest.mark.parametrize("status", [408, 500, 502, 529, None])
def test_a_timeout_a_server_error_or_a_dropped_connection_keeps_the_worst_case(status: int | None) -> None:
    guard = t1.BudgetGuard(_Priced(status, (1,)), 15.0, 1.0)  # type: ignore[arg-type]
    with pytest.raises(_Boom):
        _ask(guard)
    assert guard.spent_micro == 1_000_000 and guard.priced_micro == 0


class _Out(BaseModel):
    x: str = ""


def _ask_sdk(guard: t1.BudgetGuard) -> Any:
    return guard.structured(system="s", content="c", output_type=_Out, max_tokens=1)


def _sdk_client(handler: Any, max_retries: int) -> Any:
    """The real adapter and SDK, with the network replaced by a mocked transport (no key, no network)."""
    import anthropic
    import httpx2 as httpx

    from backend.app.adapters.llm.anthropic_api import AnthropicApiClient

    sdk = anthropic.Anthropic(api_key="fictional-key", max_retries=max_retries, open_telemetry=False,
                              http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return AnthropicApiClient(sdk, model="claude-sonnet-5-5", effort="low")


def _rate_limited(request: Any) -> Any:
    import httpx2 as httpx

    return httpx.Response(429, headers={"retry-after": "0"}, json={"error": {"type": "rate_limit_error", "message": "x"}})


def test_real_sdk_timeout_then_429_counts_the_worst_case_and_a_first_try_429_counts_zero(
        monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx2 as httpx

    monkeypatch.setattr("time.sleep", lambda _s: None)  # the SDK's retry back-off
    seen: list[str | None] = []

    def timeout_then_429(request: Any) -> Any:
        seen.append(request.headers.get("x-stainless-retry-count"))
        if len(seen) == 1:
            raise httpx.ReadTimeout("slow", request=request)  # the first attempt may have been billed
        return _rate_limited(request)

    guard = t1.BudgetGuard(_sdk_client(timeout_then_429, 1), 15.0, 1.0)
    with pytest.raises(Exception) as caught:
        _ask_sdk(guard)
    assert seen == ["0", "1"] and getattr(caught.value, "status_code", None) == 429
    assert guard.spent_micro == 1_000_000 and guard.priced_micro == 0

    first_try: list[str | None] = []

    def always_429(request: Any) -> Any:
        first_try.append(request.headers.get("x-stainless-retry-count"))
        return _rate_limited(request)

    guard = t1.BudgetGuard(_sdk_client(always_429, 0), 15.0, 1.0)
    with pytest.raises(Exception) as caught:
        _ask_sdk(guard)
    assert first_try == ["0"] and getattr(caught.value, "status_code", None) == 429
    assert guard.spent_micro == 0


def test_ten_first_try_rate_limits_do_not_use_the_budget_and_later_calls_still_run() -> None:
    class Inner(_Priced):
        def structured(self, **kw: Any) -> Any:
            self.n += 1
            if self.n <= 10:
                raise _BoomWithRequest(429, "0")
            return super().structured(**kw)

    inner = Inner()
    guard = t1.BudgetGuard(inner, 15.0, 1.5)  # type: ignore[arg-type]
    inner.n = 0
    for _ in range(10):
        with pytest.raises(_Boom):
            _ask(guard)
    assert guard.spent_micro == 0 and guard.refused == 0
    _ask(guard)
    assert guard.refused == 0 and guard.spent_micro == 250_000 and guard.priced_micro == 250_000


def test_counted_and_priced_are_kept_apart() -> None:
    guard = t1.BudgetGuard(_Priced(500, (2,)), 15.0, 1.0)  # type: ignore[arg-type]
    _ask(guard)
    with pytest.raises(_Boom):
        _ask(guard)
    _ask(guard)
    assert guard.priced_micro == 500_000  # two priced replies
    assert guard.spent_micro == 1_500_000  # two priced replies plus one worst case


def test_a_cap_not_above_one_worst_case_call_is_refused_with_the_minimum() -> None:
    assert t1.cap_too_small(5.0, 5.0) is not None  # equal: the spend limit would be 0 and no call made
    assert t1.cap_too_small(5.0, 4.9999) is None
    msg = t1.cap_too_small(5.0, 5.2345)
    assert msg is not None
    assert t1.minimum_cap_usd(5.2345) == pytest.approx(5.25, rel=1e-12)  # the worst case rounded up, plus a cent
    assert "$5.25" in msg and "--max-usd 5.25" in msg and "$5.2345" in msg
    assert t1.cap_too_small(t1.minimum_cap_usd(5.2345), 5.2345) is None
    assert "claude" not in msg.lower() and "anthropic" not in msg.lower()


def test_main_at_the_shown_minimum_cap_makes_a_call(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    from backend.app.adapters.llm import factory
    from backend.app.services import ai_usage
    from backend.tools.accuracy import keys

    docs = tmp_path / "docs"
    docs.mkdir()
    key = tmp_path / "key.csv"
    key.write_text("x")
    monkeypatch.setattr(keys, "read_key", lambda *_a, **_k: [])
    monkeypatch.setattr(t1, "obtain_key", lambda: "fictional-key")
    monkeypatch.setattr(factory, "get_llm", lambda _s: _Priced())
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    minimum = t1.minimum_cap_usd(t1.ai_settings(5.0, "fictional-key")[1])
    calls: list[int] = []

    def ai_reader(client: Any, settings: Any) -> Any:
        # production's spend limit must leave room: not already reached at 0 spent
        assert not ai_usage.cap_reached(0, settings.ai_monthly_cap_usd)
        _ask(client)  # the guard lets the first call through
        calls.append(1)
        return lambda path: _doc(path.name)

    monkeypatch.setattr(t1, "ai_reader", ai_reader)
    assert t1.main(["--max-usd", f"{minimum:.2f}", "--out", str(tmp_path / "out"), "--set", "T", str(docs), str(key)]) == 0
    assert calls == [1]
    just_below = t1.cap_too_small(minimum - 0.02, t1.ai_settings(5.0, "fictional-key")[1])
    assert just_below is not None


def test_main_refuses_a_cap_below_one_call_before_the_key_prompt(monkeypatch: pytest.MonkeyPatch, tmp_path: Any,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    key = tmp_path / "key.csv"
    key.write_text("x")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(t1, "obtain_key", lambda: (_ for _ in ()).throw(AssertionError("key must not be asked")))
    out = tmp_path / "out"
    assert t1.main(["--max-usd", "0.01", "--out", str(out), "--set", "T", str(docs), str(key)]) == 2
    err = capsys.readouterr().err
    assert "not above the cost of one worst-case call" in err and "smallest cap" in err and not out.exists()


def _doc(name: str, **extra: Any) -> dict[str, Any]:
    from backend.tools.accuracy.model import ExtractedDoc

    d = ExtractedDoc(filename=name)
    return {"filename": name, "extractor": d, "ai": d, "calls": 1, "parts": 1, "input_tokens": 10, "output_tokens": 5,
            "cost_microusd": 250_000, "unpriced": 0, "not_read": None, "dropped": {}, "multi": False, **extra}


def test_a_401_partway_writes_what_was_read_marks_the_rest_and_exits_2(monkeypatch: pytest.MonkeyPatch, tmp_path: Any,
                                                                      capsys: pytest.CaptureFixture[str]) -> None:
    from backend.app.adapters.llm import factory
    from backend.tools.accuracy import keys
    from backend.tools.accuracy.keys import KeyCell

    names = ["a.pdf", "b.pdf", "c.pdf"]
    docs = tmp_path / "docs"
    docs.mkdir()
    for n in names:
        (docs / n).write_text("fictional")
    key = tmp_path / "key.csv"
    key.write_text("x")
    cells = [KeyCell("T", n, "F", "invoice", "x", "supplier", "Acme Power", "", "") for n in names]
    monkeypatch.setattr(keys, "read_key", lambda *_a, **_k: cells)
    monkeypatch.setattr(t1, "obtain_key", lambda: "fictional-key")
    monkeypatch.setattr(factory, "get_llm", lambda _s: _Priced())

    def ai_reader(client: Any, settings: Any) -> Any:
        def read(path: Any) -> dict[str, Any]:
            if path.name == "b.pdf":  # the second document meets the 401
                raise t1.KeyRejected(t1.KEY_REJECTED)
            return _doc(path.name)

        return read

    monkeypatch.setattr(t1, "ai_reader", ai_reader)
    monkeypatch.setattr(t1, "rules_reader", lambda: (lambda path: _doc(path.name, calls=0, cost_microusd=0)))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    out = tmp_path / "out"
    assert t1.main(["--max-usd", "50", "--out", str(out), "--set", "T", str(docs), str(key)]) == 2
    captured = capsys.readouterr()
    assert "key was rejected" in captured.err
    assert "counted against the cap" in captured.out and "priced cost of replies received" in captured.out
    summary = (out / "summary.md").read_text()
    assert "2 documents were not read" in summary and "Read in part: 2 (b.pdf, c.pdf)" in summary
    assert summary.splitlines()[2].startswith("**The run stopped early") and "2 of 3 keyed documents" in summary
    # the not-read documents are out of the comparison: only a.pdf's key cell is scored (3 keyed cells in all)
    assert "| b.pdf |" not in summary and "| c.pdf |" not in summary and "| a.pdf |" in summary
    rows = {r["document"]: r for r in csv.DictReader((out / "documents.csv").open())}
    assert set(rows) == set(names)
    assert rows["a.pdf"]["read_in_part"] == "" and rows["b.pdf"]["read_in_part"] == "yes"
    assert rows["c.pdf"]["read_in_part"] == "yes"
    assert (out / "fields.csv").exists()
