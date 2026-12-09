"""A recording client answers a request it already saved from disk: no second call, no second cost."""

from pathlib import Path

from pydantic import BaseModel

from backend.app.adapters.llm.base import StructuredReply, TokenUsage
from backend.tools.accuracy.ai_replay import RecordingClaude


class Out(BaseModel):
    value: str


class Counting:
    provider = "anthropic"
    model = "claude-sonnet-5-5"

    def __init__(self) -> None:
        self.calls = 0

    def structured(self, *, system: str, content: object, output_type: type[Out], max_tokens: int) -> StructuredReply[Out]:
        self.calls += 1
        return StructuredReply(outcome="ok", output=Out(value="read"), model=self.model, usage=TokenUsage(100, 10),  # type: ignore[arg-type]
                               cost_microusd=1_000, request_id=None, stop_reason="end_turn")


def test_a_saved_reply_is_reused_and_a_new_request_is_called(tmp_path: Path) -> None:
    inner = Counting()
    first = RecordingClaude(inner, tmp_path)  # type: ignore[arg-type]
    a = first.structured(system="s", content="doc A", output_type=Out, max_tokens=100)
    assert inner.calls == 1 and first.recorded == 1 and a.output.value == "read"
    again = RecordingClaude(inner, tmp_path)  # type: ignore[arg-type]
    b = again.structured(system="s", content="doc A", output_type=Out, max_tokens=100)
    assert inner.calls == 1 and again.reused == 1 and again.recorded == 0 and b.output.value == "read"
    again.structured(system="s", content="doc B", output_type=Out, max_tokens=100)
    assert inner.calls == 2 and again.recorded == 1
