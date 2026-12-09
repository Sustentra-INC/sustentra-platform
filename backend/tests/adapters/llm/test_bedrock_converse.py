"""The Bedrock Converse provider (non-Anthropic models for the AI accuracy test), on botocore's Stubber: no network, no
AWS credentials, no cost."""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Iterator
from typing import Any

import boto3
import pytest
from botocore.exceptions import EndpointConnectionError
from botocore.stub import Stubber
from pydantic import BaseModel, ConfigDict, Field

from backend.app.adapters.llm import pricing
from backend.app.adapters.llm.base import (
    LlmNotConfigured,
    LlmRequestRejected,
    LlmUnavailable,
    LlmUnsupportedContent,
    TokenUsage,
)
from backend.app.adapters.llm.bedrock_converse import BedrockConverseClient, translate
from backend.app.adapters.llm.factory import get_llm
from backend.app.adapters.llm.pricing import UnknownModelError, cost_microusd
from backend.app.core.config import Settings
from backend.scripts import ai_t1_run as t1
from backend.tools.accuracy.ai_replay import request_key

GROK = "us.xai.grok-4.6"
DEEPSEEK = "deepseek.v3.2"


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(max_length=10)


def _client() -> Any:
    return boto3.client("bedrock-runtime", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test")


class Spy:
    """The stubbed client, remembering every request."""

    def __init__(self) -> None:
        self.real = _client()
        self.stub = Stubber(self.real)
        self.requests: list[dict[str, Any]] = []

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.requests.append(kwargs)
        out: dict[str, Any] = self.real.converse(**kwargs)
        return out


@pytest.fixture(autouse=True)
def _no_leaked_log_filters() -> Iterator[None]:
    """``ai_t1_run.main`` puts its wording filter on the root handlers; take it off so other tests see plain logs."""

    yield
    for handler in logging.getLogger().handlers:
        for f in [f for f in handler.filters if isinstance(f, t1.UserWording)]:
            handler.removeFilter(f)


@pytest.fixture
def spy() -> Iterator[Spy]:
    s = Spy()
    s.stub.activate()
    yield s
    s.stub.assert_no_pending_responses()
    s.stub.deactivate()


def _usage(i: int = 1000, o: int = 200, **extra: int) -> dict[str, int]:
    return {"inputTokens": i, "outputTokens": o, "totalTokens": i + o, **extra}


def _tool_reply(payload: Any, stop: str = "tool_use", usage: dict[str, int] | None = None) -> dict[str, Any]:
    block = {"toolUse": {"toolUseId": "t1", "name": "record_reading", "input": payload}}
    return {"output": {"message": {"role": "assistant", "content": [block]}}, "stopReason": stop,
            "usage": usage or _usage(), "metrics": {"latencyMs": 5}}


def _text_reply(text: str, stop: str = "end_turn", usage: dict[str, int] | None = None) -> dict[str, Any]:
    return {"output": {"message": {"role": "assistant", "content": [{"text": text}]}}, "stopReason": stop,
            "usage": usage or _usage(), "metrics": {"latencyMs": 5}}


def _ask(client: BedrockConverseClient, content: Any = "fictional bill text") -> Any:
    return client.structured(system="read it", content=content, output_type=Answer, max_tokens=500)


# --- forced tool use ---------------------------------------------------------------------------------------------

def test_the_forced_tool_reply_is_parsed(spy: Spy) -> None:
    spy.stub.add_response("converse", _tool_reply({"value": "42"}))
    reply = _ask(BedrockConverseClient(spy, model=GROK))
    assert (reply.outcome, reply.output, reply.model, reply.provider if hasattr(reply, "provider") else None) == \
        ("ok", Answer(value="42"), GROK, None)
    request = spy.requests[0]
    assert request["modelId"] == GROK and request["inferenceConfig"] == {"maxTokens": 500}
    assert request["toolConfig"]["toolChoice"] == {"tool": {"name": "record_reading"}}
    assert request["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"] == Answer.model_json_schema()
    assert request["messages"][0]["content"] == [{"text": "fictional bill text"}]


def test_a_tool_reply_that_does_not_match_is_invalid_and_a_text_answer_is_accepted(spy: Spy) -> None:
    client = BedrockConverseClient(spy, model=GROK)
    spy.stub.add_response("converse", _tool_reply({"value": "far too long for ten"}))
    spy.stub.add_response("converse", _text_reply('{"value": "7"}'))
    assert _ask(client).outcome == "invalid"
    assert _ask(client).output == Answer(value="7")


@pytest.mark.parametrize(("stop", "outcome"), [("max_tokens", "incomplete"), ("content_filtered", "refused"),
                                               ("guardrail_intervened", "refused")])
def test_stop_reasons_are_checked_before_the_content(spy: Spy, stop: str, outcome: str) -> None:
    spy.stub.add_response("converse", _tool_reply({"value": "42"}, stop=stop))
    reply = _ask(BedrockConverseClient(spy, model=GROK))
    assert (reply.outcome, reply.output, reply.stop_reason) == (outcome, None, stop)


# --- JSON in text, with one repair retry -----------------------------------------------------------------------

def _no_tools(spy: Spy) -> None:
    spy.stub.add_client_error("converse", "ValidationException", "This model doesn't support tool use.", 400)


def test_a_model_without_forced_tools_falls_back_to_json_and_remembers(spy: Spy) -> None:
    _no_tools(spy)
    spy.stub.add_response("converse", _text_reply('Here:\n```json\n{"value": "9"}\n```'))
    spy.stub.add_response("converse", _text_reply('{"value": "10"}'))
    client = BedrockConverseClient(spy, model=DEEPSEEK)
    assert _ask(client).output == Answer(value="9")
    assert "toolConfig" in spy.requests[0] and "toolConfig" not in spy.requests[1]
    assert "JSON schema" in spy.requests[1]["system"][0]["text"]
    assert _ask(client).output == Answer(value="10")
    assert len(spy.requests) == 3  # the second question did not try tools again


def test_the_json_fallback_repairs_once_and_sums_both_calls(spy: Spy) -> None:
    _no_tools(spy)
    spy.stub.add_response("converse", _text_reply('{"value": "way too long for ten"}', usage=_usage(1000, 100)))
    spy.stub.add_response("converse", _text_reply('{"value": "ok"}', usage=_usage(1200, 50)))
    reply = _ask(BedrockConverseClient(spy, model=DEEPSEEK))
    assert (reply.outcome, reply.output) == ("ok", Answer(value="ok"))
    assert reply.usage == TokenUsage(input_tokens=2200, output_tokens=150)
    repair = spy.requests[2]["messages"]
    assert [m["role"] for m in repair] == ["user", "assistant", "user"]
    assert "value: string_too_long" in repair[2]["content"][0]["text"]
    assert "way too long" not in repair[2]["content"][0]["text"]  # where it was wrong, never what it said


def test_the_json_fallback_gives_up_after_one_repair(spy: Spy) -> None:
    _no_tools(spy)
    spy.stub.add_response("converse", _text_reply("not json at all"))
    spy.stub.add_response("converse", _text_reply("still not json"))
    reply = _ask(BedrockConverseClient(spy, model=DEEPSEEK))
    assert (reply.outcome, reply.output) == ("invalid", None)
    assert len(spy.requests) == 3


def test_another_validation_error_is_not_a_reason_to_fall_back(spy: Spy) -> None:
    spy.stub.add_client_error("converse", "ValidationException", "The maximum tokens you requested exceeds the limit.", 400)
    with pytest.raises(LlmRequestRejected) as raised:
        _ask(BedrockConverseClient(spy, model=GROK))
    assert raised.value.error_type == "validation" and len(spy.requests) == 1


# --- errors ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("code", "message", "status", "kind", "error_type"), [
    ("ThrottlingException", "Too many requests", 429, LlmUnavailable, "throttling"),
    ("ModelTimeoutException", "timed out", 408, LlmUnavailable, "ModelTimeoutException"),
    ("InternalServerException", "oops", 500, LlmUnavailable, "InternalServerException"),
    ("ServiceUnavailableException", "busy", 503, LlmUnavailable, "ServiceUnavailableException"),
    ("AccessDeniedException", "User is not authorized to perform bedrock:InvokeModel", 403, LlmRequestRejected,
     "access_denied"),
    ("AccessDeniedException", "You don't have access to the model with the specified model ID.", 403,
     LlmRequestRejected, "model_not_enabled"),
    ("ResourceNotFoundException", "Could not resolve the foundation model from the provided model identifier.", 404,
     LlmRequestRejected, "model_not_enabled"),
    ("ValidationException", "Malformed input request", 400, LlmRequestRejected, "validation"),
])
def test_each_error_maps_to_the_neutral_types(spy: Spy, code: str, message: str, status: int, kind: type,
                                              error_type: str) -> None:
    spy.stub.add_client_error("converse", code, message, status)
    with pytest.raises(kind) as raised:
        _ask(BedrockConverseClient(spy, model=GROK))
    exc = raised.value
    assert type(exc) is kind and exc.error_type == error_type
    assert exc.status_code == (429 if code == "ThrottlingException" else status)


def test_a_dropped_connection_is_unavailable() -> None:
    mapped = translate(EndpointConnectionError(endpoint_url="https://bedrock-runtime.us-east-1.amazonaws.com"))
    assert isinstance(mapped, LlmUnavailable) and mapped.cause_name == "EndpointConnectionError"


def test_a_rejected_request_counts_zero_in_the_budget_guard(spy: Spy) -> None:
    spy.stub.add_client_error("converse", "AccessDeniedException", "not authorized", 403)
    assert t1.refused_before_work(_raises(lambda: _ask(BedrockConverseClient(spy, model=GROK))))


def _raises(call: Any) -> BaseException:
    try:
        call()
    except Exception as exc:
        return exc
    raise AssertionError("did not raise")


# --- content -----------------------------------------------------------------------------------------------------

def test_images_go_to_a_model_that_takes_them_and_are_refused_by_one_that_does_not(spy: Spy) -> None:
    data = base64.b64encode(b"fictional-png").decode()
    blocks = [{"type": "text", "text": "page 1"},
              {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}]
    spy.stub.add_response("converse", _tool_reply({"value": "1"}))
    _ask(BedrockConverseClient(spy, model=GROK), blocks)
    assert spy.requests[0]["messages"][0]["content"][1] == {"image": {"format": "png", "source": {"bytes": b"fictional-png"}}}
    with pytest.raises(LlmUnsupportedContent) as raised:
        _ask(BedrockConverseClient(spy, model=DEEPSEEK), blocks)
    assert raised.value.status_code == 400 and t1.refused_before_work(raised.value)
    assert len(spy.requests) == 1  # nothing was sent for the refused one


def test_a_pdf_block_is_a_typed_error_never_silent(spy: Spy) -> None:
    with pytest.raises(LlmUnsupportedContent):
        _ask(BedrockConverseClient(spy, model=GROK), [{"type": "document", "source": {}}])


# --- usage, cost and the cap -------------------------------------------------------------------------------------

def test_usage_reaches_the_cost(spy: Spy) -> None:
    spy.stub.add_response("converse", _tool_reply(
        {"value": "1"}, usage=_usage(1_000_000, 1_000_000, cacheReadInputTokens=1_000_000)))
    reply = _ask(BedrockConverseClient(spy, model=GROK))
    assert reply.usage == TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000, cache_read_tokens=1_000_000)
    assert reply.cost_microusd == 2_200_000 + 6_600_000 + 550_000
    assert cost_microusd("bedrock_converse", DEEPSEEK, TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)) == 2_470_000
    assert cost_microusd("bedrock_converse", "global.xai.grok-4.6", TokenUsage(1_000_000, 1_000_000)) == 8_000_000


def test_the_max_usd_cap_refuses_a_call(spy: Spy) -> None:
    settings, worst = t1.ai_settings(5.0, provider="bedrock", model=GROK, region="us-east-1")
    assert settings.ai_provider == "bedrock_converse" and 0 < worst < 5.0
    spy.stub.add_response("converse", _tool_reply({"value": "1"}, usage=_usage(1_000_000, 100_000)))
    guard = t1.BudgetGuard(BedrockConverseClient(spy, model=GROK), max_usd=worst * 1.5, worst_case_usd=worst)
    reply = _ask(guard)  # type: ignore[arg-type]
    assert reply.cost_microusd == 2_200_000 + 660_000 and guard.spent_micro == 2_860_000
    with pytest.raises(t1.BudgetExceeded):
        _ask(guard)  # type: ignore[arg-type]
    assert guard.refused == 1 and len(spy.requests) == 1  # the second call never reached Bedrock


# --- prices ------------------------------------------------------------------------------------------------------

def test_an_unknown_model_without_a_price_is_refused(spy: Spy) -> None:
    with pytest.raises(UnknownModelError, match="--price-input"):
        BedrockConverseClient(spy, model="us.xai.grok-9")
    with pytest.raises(UnknownModelError):
        get_llm(Settings(ai_provider="bedrock_converse", ai_model="xai.not-priced", ai_bedrock_region="us-east-1"))
    with pytest.raises(UnknownModelError):
        t1.ai_settings(5.0, provider="bedrock", model="us.xai.grok-4.7", region="us-east-1")


def test_an_explicit_price_lets_an_unlisted_model_start(spy: Spy, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pricing, "_EXPLICIT_PRICES", {})
    settings, worst = t1.ai_settings(5.0, provider="bedrock", model="us.xai.grok-4.7", region="us-east-1",
                                     price_input="3", price_output="9")
    assert settings.ai_model == "us.xai.grok-4.7" and worst > 0
    spy.stub.add_response("converse", _tool_reply({"value": "1"}, usage=_usage(1_000_000, 1_000_000)))
    assert _ask(BedrockConverseClient(spy, model="us.xai.grok-4.7")).cost_microusd == 12_000_000
    with pytest.raises(ValueError, match="both"):
        t1.ai_settings(5.0, provider="bedrock", model="x", region="us-east-1", price_input="3")


def test_every_listed_price_is_positive_and_the_source_is_recorded() -> None:
    assert pricing.CONVERSE_PRICES and all(p.input > 0 and p.output > 0 for p in pricing.CONVERSE_PRICES.values())
    assert "2026-12-08" in pricing.CONVERSE_PRICES_SOURCE


# --- factory and credentials -------------------------------------------------------------------------------------

def test_no_region_or_no_credentials_is_a_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
                 "AWS_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(LlmNotConfigured, match="region"):
        get_llm(Settings(ai_provider="bedrock_converse", ai_model=GROK))
    monkeypatch.setattr("backend.app.adapters.llm.bedrock_converse.boto3.session.Session.get_credentials",
                        lambda self: None)
    with pytest.raises(LlmNotConfigured, match="credentials"):
        get_llm(Settings(ai_provider="bedrock_converse", ai_model=GROK, ai_bedrock_region="us-east-1"))


def test_the_default_provider_is_still_anthropic_and_the_new_one_is_never_a_default() -> None:
    settings = Settings()
    assert settings.ai_provider == "anthropic" and settings.ai_bedrock_region is None
    assert t1.ai_settings(5.0, "fictional-key")[0].ai_provider == "anthropic"


# --- the AI-T1 command line --------------------------------------------------------------------------------------

def test_cli_flags_parse_and_defaults_are_unchanged() -> None:
    base = ["--set", "T", "docs", "key.csv"]
    default = t1.parse_args(base)
    assert (default.provider, default.model, default.region, default.price_input) == ("anthropic", None, None, None)
    args = t1.parse_args([*base, "--provider", "bedrock", "--model", GROK, "--region", "us-west-2",
                          "--price-input", "2.2", "--price-output", "6.6"])
    assert (args.provider, args.model, args.region, args.price_input, args.price_output) == \
        ("bedrock", GROK, "us-west-2", "2.2", "6.6")
    with pytest.raises(SystemExit):
        t1.parse_args([*base, "--provider", "openai"])


def test_bedrock_needs_a_model_a_region_and_anthropic_takes_neither_region_nor_price(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValueError, match="--model"):
        t1.ai_settings(5.0, provider="bedrock", region="us-east-1")
    with pytest.raises(ValueError, match="region"):
        t1.ai_settings(5.0, provider="bedrock", model=GROK)
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    assert t1.ai_settings(5.0, provider="bedrock", model=GROK)[0].ai_bedrock_region == "us-west-2"
    with pytest.raises(ValueError, match="bedrock only"):
        t1.ai_settings(5.0, "fictional-key", region="us-east-1")


def test_main_labels_the_run_with_provider_and_model_and_never_asks_for_a_key(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    from backend.app.adapters.llm import factory
    from backend.tools.accuracy import keys

    docs = tmp_path / "docs"
    docs.mkdir()
    key = tmp_path / "key.csv"
    key.write_text("x")
    monkeypatch.setattr(keys, "read_key", lambda *_a, **_k: [])
    monkeypatch.setattr(t1, "obtain_key", lambda: (_ for _ in ()).throw(AssertionError("no key for Bedrock")))
    monkeypatch.setattr(factory, "get_llm", lambda s: BedrockConverseClient(Spy(), model=s.ai_model))
    monkeypatch.setattr(t1, "ai_reader", lambda client, settings: (lambda path: {}))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    out = tmp_path / "out"
    code = t1.main(["--provider", "bedrock", "--model", DEEPSEEK, "--region", "us-east-1", "--max-usd", "5",
                    "--out", str(out), "--set", "T", str(docs), str(key)])
    assert code == 0
    summary = (out / "summary.md").read_text()
    assert "provider: Amazon Bedrock (Converse API)" in summary and f"model: {DEEPSEEK}" in summary
    assert "region: us-east-1" in summary
    assert DEEPSEEK in capsys.readouterr().err  # the plan names the price basis for this model


def test_main_refuses_an_unpriced_bedrock_model_before_any_call(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    key = tmp_path / "key.csv"
    key.write_text("x")
    out = tmp_path / "out"
    assert t1.main(["--provider", "bedrock", "--model", "xai.unlisted", "--region", "us-east-1", "--out", str(out),
                    "--set", "T", str(docs), str(key)]) == 2
    assert "No price for model" in capsys.readouterr().err and not out.exists()


# --- saved replies stay apart per model --------------------------------------------------------------------------

def test_the_replay_key_differs_by_model() -> None:
    a = request_key(GROK, "system", "content", Answer)
    assert a != request_key(DEEPSEEK, "system", "content", Answer)
    assert a != request_key("claude-sonnet-5-5", "system", "content", Answer)
    assert a == request_key(GROK, "system", "content", Answer)
    assert json.dumps(a)  # a plain hex digest
