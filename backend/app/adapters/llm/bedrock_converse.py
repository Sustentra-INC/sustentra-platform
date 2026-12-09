"""Amazon Bedrock through the Converse API, for non-Anthropic models (``AI_PROVIDER=bedrock_converse``).

Opt-in and used by the AI accuracy test (``backend/scripts/ai_t1_run.py --provider bedrock``); it is never a default and
production and staging do not use it. It signs with the standard AWS credential chain (environment, profile, role) and
needs no key of ours. ``bedrock.py`` is the other Bedrock path (Claude through Mantle); this one speaks Converse to any
model Bedrock serves that way (xAI Grok, DeepSeek...).

* ``structured()`` sends one tool whose ``inputSchema`` is the output model's JSON schema and forces it with
  ``toolChoice``. A model that refuses tool use (a ``ValidationException`` naming the tool) is switched, for this client,
  to JSON in text, checked against the output model, with one repair retry.
* Content: text, and images where the model takes them. Anything else, or an image for a text-only model, raises
  ``LlmUnsupportedContent`` (a failed call: the AI-T1 run records the document as "Read in part").
* Privacy: nothing here logs prompts, replies or the schema.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from typing import Any, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError

from backend.app.adapters.llm.base import (
    MAX_RETRIES,
    REQUEST_TIMEOUT_S,
    LlmClient,
    LlmNotConfigured,
    LlmRequestRejected,
    LlmUnavailable,
    LlmUnsupportedContent,
    ModelT,
    Outcome,
    StructuredReply,
    TokenUsage,
)
from backend.app.adapters.llm.pricing import UnknownModelError, cost_microusd, price_for
from backend.app.core.config import AiProvider, Settings

logger = logging.getLogger(__name__)

TOOL_NAME = "record_reading"
TOOL_DESCRIPTION = "Record the answer as structured data matching the schema."
# Models that take images in Converse (by exact id prefix); every other model is text only here.
IMAGE_MODEL_PREFIXES = ("us.xai.grok", "global.xai.grok", "xai.grok")
IMAGE_MEDIA_TYPES = {"image/png": "png", "image/jpeg": "jpeg", "image/gif": "gif", "image/webp": "webp"}

# Converse error codes, by what they mean for the caller.
UNAVAILABLE_CODES = frozenset({"ThrottlingException", "ServiceQuotaExceededException", "ModelTimeoutException",
                               "ServiceUnavailableException", "InternalServerException", "ModelNotReadyException",
                               "ModelErrorException", "RequestTimeout", "RequestTimeoutException"})
_NOT_ENABLED = re.compile(r"not enabled|model access|access to (this|the) model|not subscribed|not authorized to invoke"
                          r"|agreement|could not resolve the foundation model|not (found|available)", re.I)


class ConverseRuntime(Protocol):
    """The slice of the boto3 ``bedrock-runtime`` client used here (a fake in the tests)."""

    def converse(self, **kwargs: Any) -> dict[str, Any]: ...


def _message(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Message", ""))[:300]


def translate(exc: BaseException) -> LlmRequestRejected | LlmUnavailable:
    """A botocore error as the neutral one. Code, status and request id are kept; the message never holds the prompt."""

    cause = type(exc).__name__
    if not isinstance(exc, ClientError):
        return LlmUnavailable(cause, cause_name=cause)  # no connection, timeout, endpoint
    code = str(exc.response.get("Error", {}).get("Code", ""))
    meta = exc.response.get("ResponseMetadata", {})
    status = meta.get("HTTPStatusCode")
    text = _message(exc)
    fields: dict[str, Any] = {"cause_name": code or cause, "status_code": status if isinstance(status, int) else None,
                              "message": text, "request_id": meta.get("RequestId")}
    if code == "ThrottlingException":
        return LlmUnavailable("ThrottlingException: Bedrock rate limit", error_type="throttling",
                              **{**fields, "status_code": 429})
    if code in UNAVAILABLE_CODES or (isinstance(status, int) and status >= 500):
        return LlmUnavailable(f"{code or cause}: HTTP {status}", error_type=code or None, **fields)
    if code == "ResourceNotFoundException" or (code == "AccessDeniedException" and _NOT_ENABLED.search(text)):
        return LlmRequestRejected(f"{code}: the model is not enabled for this account and region (or the id is wrong)",
                                  error_type="model_not_enabled", **{**fields, "status_code": status or 403})
    if code in ("AccessDeniedException", "UnrecognizedClientException", "ExpiredTokenException"):
        return LlmRequestRejected(f"{code}: access denied", error_type="access_denied",
                                  **{**fields, "status_code": status or 403})
    if code == "ValidationException":
        return LlmRequestRejected("ValidationException: Bedrock refused the request shape", error_type="validation",
                                  **{**fields, "status_code": 400})
    return LlmRequestRejected(f"{code or cause}: HTTP {status}", error_type=code or None, **fields)


def _blocks(content: Any, *, model: str) -> list[dict[str, Any]]:
    """The user turn as Converse content blocks, or ``LlmUnsupportedContent``."""

    if isinstance(content, str):
        return [{"text": content}]
    blocks: list[dict[str, Any]] = []
    for item in content:
        kind = item.get("type") if isinstance(item, dict) else None
        if kind == "text":
            blocks.append({"text": str(item.get("text", ""))})
        elif kind == "image":
            if not model.startswith(IMAGE_MODEL_PREFIXES):
                raise _unsupported("an image", model)
            source = item.get("source") or {}
            fmt = IMAGE_MEDIA_TYPES.get(str(source.get("media_type")))
            if source.get("type") != "base64" or fmt is None:
                raise _unsupported("an image of this kind", model)
            blocks.append({"image": {"format": fmt, "source": {"bytes": base64.b64decode(str(source.get("data", "")))}}})
        else:
            raise _unsupported(f"content of type {kind!r}" if kind else "content of an unknown kind", model)
    return blocks


def _unsupported(what: str, model: str) -> LlmUnsupportedContent:
    return LlmUnsupportedContent(f"{model} cannot take {what} through Converse here", cause_name="UnsupportedContent",
                                 status_code=400, error_type="unsupported_content",
                                 message=f"{what} is not supported for {model}")


def _usage(raw: dict[str, Any]) -> TokenUsage:
    return TokenUsage(
        input_tokens=int(raw.get("inputTokens") or 0),
        output_tokens=int(raw.get("outputTokens") or 0),
        cache_read_tokens=int(raw.get("cacheReadInputTokens") or 0),
        cache_write_5m_tokens=int(raw.get("cacheWriteInputTokens") or 0),
    )


def _text(response: dict[str, Any]) -> str:
    parts = response.get("output", {}).get("message", {}).get("content", [])
    return "".join(str(b["text"]) for b in parts if isinstance(b, dict) and "text" in b)


def _tool_input(response: dict[str, Any]) -> Any:
    for block in response.get("output", {}).get("message", {}).get("content", []):
        if isinstance(block, dict) and "toolUse" in block:
            return block["toolUse"].get("input")
    return None


def _json_from_text(text: str) -> str:
    """The JSON object in a text reply: bare, or inside a code fence, or between the first { and the last }."""

    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    body = fenced.group(1) if fenced else text
    start, end = body.find("{"), body.rfind("}")
    return body[start:end + 1] if 0 <= start < end else body.strip()


def _problems(exc: ValidationError) -> str:
    """Where the reply was wrong, never what it said."""

    return "; ".join(f"{'.'.join(str(p) for p in e['loc']) or '(root)'}: {e['type']}" for e in exc.errors()[:12])


class BedrockConverseClient(LlmClient):
    def __init__(self, runtime: ConverseRuntime, *, model: str) -> None:
        self._model = model.strip()
        price_for("bedrock_converse", self._model)  # refuse a model we cannot price
        self._runtime = runtime
        self._json_mode = False  # set when the model refused forced tool use

    @property
    def provider(self) -> AiProvider:
        return "bedrock_converse"

    @property
    def model(self) -> str:
        return self._model

    def _call(self, **kwargs: Any) -> dict[str, Any]:
        try:
            return self._runtime.converse(modelId=self._model, **kwargs)
        except (ClientError, BotoCoreError) as exc:
            raise translate(exc) from exc

    def structured(self, *, system: str, content: Any, output_type: type[ModelT], max_tokens: int) -> StructuredReply[ModelT]:
        user = _blocks(content, model=self._model)
        schema = output_type.model_json_schema()
        if not self._json_mode:
            try:
                return self._tool_call(system, user, output_type, schema, max_tokens)
            except LlmRequestRejected as exc:
                if exc.error_type != "validation" or "tool" not in exc.message.lower():
                    raise
                logger.info("ai converse: %s does not take forced tool use; using JSON in text", self._model)
                self._json_mode = True
        return self._json_call(system, user, output_type, schema, max_tokens)

    # --- forced tool use ---------------------------------------------------------------------------------------

    def _tool_call(self, system: str, user: list[dict[str, Any]], output_type: type[ModelT], schema: dict[str, Any],
                   max_tokens: int) -> StructuredReply[ModelT]:
        response = self._call(
            system=[{"text": system}],
            messages=[{"role": "user", "content": user}],
            inferenceConfig={"maxTokens": max_tokens},
            toolConfig={"tools": [{"toolSpec": {"name": TOOL_NAME, "description": TOOL_DESCRIPTION,
                                                "inputSchema": {"json": schema}}}],
                        "toolChoice": {"tool": {"name": TOOL_NAME}}},
        )
        stop = response.get("stopReason")
        output: ModelT | None = None
        outcome = _stop_outcome(stop)
        if outcome is None:
            payload = _tool_input(response)
            if payload is None:  # no tool call: some models answer in text anyway
                payload_text = _json_from_text(_text(response))
                output, outcome = _validate(output_type, payload_text)
            else:
                output, outcome = _validate(output_type, json.dumps(payload))
        return self._reply(outcome, output, response, extra=None)

    # --- JSON in text, one repair retry ------------------------------------------------------------------------

    def _json_call(self, system: str, user: list[dict[str, Any]], output_type: type[ModelT], schema: dict[str, Any],
                   max_tokens: int) -> StructuredReply[ModelT]:
        instruction = (f"{system}\n\nReply with one JSON object only, no other text, that matches this JSON schema:\n"
                       f"{json.dumps(schema, separators=(',', ':'))}")
        messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
        first = self._call(system=[{"text": instruction}], messages=messages, inferenceConfig={"maxTokens": max_tokens})
        outcome = _stop_outcome(first.get("stopReason"))
        if outcome is not None:
            return self._reply(outcome, None, first, extra=None)
        reply_text = _text(first)
        output, outcome = _validate(output_type, _json_from_text(reply_text))
        if output is not None:
            return self._reply("ok", output, first, extra=None)
        try:
            output_type.model_validate_json(_json_from_text(reply_text))
            why = "(not valid JSON)"
        except ValidationError as exc:
            why = _problems(exc)
        repair = [*messages, {"role": "assistant", "content": [{"text": reply_text or "{}"}]},
                  {"role": "user", "content": [{"text": f"That reply did not match the schema ({why}). Reply again with "
                                                        "one valid JSON object only."}]}]
        second = self._call(system=[{"text": instruction}], messages=repair, inferenceConfig={"maxTokens": max_tokens})
        outcome = _stop_outcome(second.get("stopReason"))
        output = None
        if outcome is None:
            output, outcome = _validate(output_type, _json_from_text(_text(second)))
        return self._reply(outcome, output, second, extra=first)

    # --- the reply ---------------------------------------------------------------------------------------------

    def _reply(self, outcome: Outcome, output: ModelT | None, response: dict[str, Any],
               extra: dict[str, Any] | None) -> StructuredReply[ModelT]:
        """``extra`` is an earlier call of the same request (the first try before a repair): its tokens count too."""

        usage = _usage(response.get("usage", {}))
        if extra is not None:
            usage = usage + _usage(extra.get("usage", {}))
        cost: int | None
        try:
            cost = cost_microusd("bedrock_converse", self._model, usage)
        except UnknownModelError:  # cannot happen after the constructor's check; kept for the contract
            cost = None
        return StructuredReply(
            outcome=outcome, output=output if outcome == "ok" else None, model=self._model, usage=usage,
            cost_microusd=cost, request_id=response.get("ResponseMetadata", {}).get("RequestId"),
            stop_reason=response.get("stopReason"),
            refusal_category="content_filtered" if response.get("stopReason") in _REFUSED else None)


_REFUSED = frozenset({"content_filtered", "guardrail_intervened"})


def _stop_outcome(stop: Any) -> Outcome | None:
    """None when the reply may be read (``tool_use`` or ``end_turn``)."""

    if stop in _REFUSED:
        return "refused"
    if stop in ("tool_use", "end_turn", "stop_sequence", None):
        return None
    return "incomplete"  # max_tokens, model_context_window_exceeded, anything new


def _validate(output_type: type[ModelT], text: str) -> tuple[ModelT | None, Outcome]:
    try:
        return output_type.model_validate_json(text), "ok"
    except ValidationError:
        return None, "invalid"


def build_runtime(region: str, timeout_s: float = REQUEST_TIMEOUT_S, max_retries: int = MAX_RETRIES) -> ConverseRuntime:
    """A boto3 ``bedrock-runtime`` client on the standard credential chain. No key is read, asked for or printed."""

    session = boto3.session.Session()
    if session.get_credentials() is None:
        raise LlmNotConfigured("No AWS credentials found (set AWS_PROFILE, or sign in with `aws sso login`).")
    config = Config(read_timeout=timeout_s, connect_timeout=10,
                    retries={"total_max_attempts": 1 + max_retries, "mode": "standard"})
    client: ConverseRuntime = session.client("bedrock-runtime", region_name=region, config=config)
    return client


def build_client(settings: Settings, *, timeout_s: float = REQUEST_TIMEOUT_S,
                 max_retries: int = MAX_RETRIES) -> BedrockConverseClient:
    import os

    region = settings.ai_bedrock_region or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    if not region:
        raise LlmNotConfigured("No AWS region: give --region, or set AWS_REGION.")
    price_for("bedrock_converse", settings.ai_model)  # refuse before touching AWS
    return BedrockConverseClient(build_runtime(region, timeout_s, max_retries), model=settings.ai_model)
