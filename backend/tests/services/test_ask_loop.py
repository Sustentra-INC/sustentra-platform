"""Ask Sustentra: what happens to an answer with a statement that fails. No database and no AI call."""

from __future__ import annotations

import pytest

from backend.app.services import ask_sustentra as ask
from backend.tests.services.ask_support import GAS, LINE, LOOKUP, RECORDS, Script, call, draft, go, reader, says, step

GOOD = says("Kent used 310 MMBtu in the bill ending 2025-02-15.", GAS)
ALSO = says("The line for Kent comes to 16 t CO2e.", LINE)
BAD = says("Kent used 320 MMBtu.", GAS)


def no_to(*words: str) -> ask.Judge:
    return reader(lambda row: any(w in row["text"] for w in words))


def test_a_statement_that_fails_twice_is_left_out_and_the_rest_is_shown() -> None:
    trail: list[dict[str, int]] = []
    script = Script(LOOKUP, step(statements=[GOOD, BAD]))
    out = go(script, trail=trail)
    assert out.status == "answered" and "310" in out.answer and "320" not in out.answer
    assert '2. "Kent used 320 MMBtu."' in script.contents[2] and "310 MMBtu in the bill" not in script.contents[2].rsplit("failed the check", 1)[1]
    assert trail == [{"figure_not_in_source": 1}, {"figure_not_in_source": 1}]


def test_the_second_reading_drops_one_statement_without_another_try() -> None:
    out = go(Script(LOOKUP, step(statements=[GOOD, says("The boiler there is an old one.", GAS)])), judge=no_to("boiler"))
    assert out.status == "answered" and "boiler" not in out.answer and out.model_calls == 3


def test_a_statement_goes_with_the_one_it_needs() -> None:
    said = [says("The line for Kent comes to 16 t CO2e.", LINE, needs=(2,)), says("It is only an estimate by our team.", LINE), GOOD]
    out = go(Script(LOOKUP, step(statements=said)), judge=no_to("estimate"))
    assert out.status == "answered" and "16" not in out.answer and "310" in out.answer


def test_a_list_is_shown_whole_or_not_at_all() -> None:
    said = [GOOD, says("Here is what Kent has:", GAS), says("- a bill of 310 MMBtu", GAS), says("- a lovely meter", GAS)]
    whole = go(Script(LOOKUP, step(statements=said)))
    assert "\n- a bill of 310 MMBtu" in whole.answer and "lovely" in whole.answer
    cut = go(Script(LOOKUP, step(statements=said)), judge=no_to("lovely"))
    assert cut.status == "answered" and "Here is" not in cut.answer and "- a bill" not in cut.answer


def test_when_the_rest_would_mislead_nothing_is_shown() -> None:
    script = Script(LOOKUP, step(statements=[GOOD, ALSO]))
    out = go(script, judge=reader(lambda row: "line" in row["text"], misleads=True))
    assert out.status == "unverified" and out.answer == ask.UNVERIFIED and out.citations == []
    assert "would mislead" in script.contents[2] or "do not show this" in script.contents[2]
    assert go(Script(LOOKUP, step(statements=[GOOD, ALSO])), judge=reader(misleads=True)).status == "unverified"  # though each statement follows


def test_a_closing_remark_without_a_source_is_left_out_without_another_try() -> None:
    out = go(Script(LOOKUP, step(statements=[GOOD, says("The evidence looks solid overall.")])))
    assert out.answer == "Kent used 310 MMBtu in the bill ending 2025-02-15. [doc:D1#p1]" and out.model_calls == 3


def test_the_first_answers_sound_part_stands_when_the_second_is_worse() -> None:
    for second in (step(statements=[BAD]), step(answerable=True)):
        out = go(Script(LOOKUP, step(statements=[GOOD, BAD]), second))
        assert out.status == "answered" and "310" in out.answer and "320" not in out.answer


@pytest.mark.parametrize("error", [TimeoutError(), ask.BadReply("invalid"), ask.ModelFailed("unavailable")])
def test_a_second_reading_that_cannot_be_made_shows_nothing(error: BaseException) -> None:
    async def fails(system: str, content: str) -> ask.Judgement:
        raise error

    assert go(Script(LOOKUP, step(statements=[GOOD])), judge=fails).status == "unverified"


def test_a_statement_without_a_verdict_or_with_two_is_not_shown() -> None:
    async def silent(system: str, content: str) -> ask.Judgement:
        return ask.Judgement.model_validate({"verdicts": [], "rest_misleads": False})

    async def both(system: str, content: str) -> ask.Judgement:
        return ask.Judgement.model_validate({"verdicts": [{"statement": 1, "follows": f} for f in (True, False)], "rest_misleads": False})

    assert go(Script(LOOKUP, step(statements=[GOOD])), judge=silent).status == "unverified"
    assert go(Script(LOOKUP, step(statements=[GOOD])), judge=both).status == "unverified"


def test_rejected_settings_are_not_hidden() -> None:
    async def fails(system: str, content: str) -> ask.Judgement:
        raise ask.ModelFailed("misconfigured")

    with pytest.raises(ask.ModelFailed):
        go(Script(LOOKUP, step(statements=[GOOD])), judge=fails)


def test_the_second_reading_gets_the_statements_and_their_records_as_data() -> None:
    seen: list[dict] = []  # type: ignore[type-arg]
    go(Script(LOOKUP, step(statements=[GOOD])), judge=reader(seen=seen))
    assert seen[0]["prompt"] == ask.JUDGE_PROMPT and seen[0]["question"] == "How much gas did Kent use?"
    assert seen[0]["statements"] == [{"statement": 1, "text": GOOD["text"], "records": [GAS]}]
    assert seen[0]["records"][GAS]["lookups_say"][0]["quantity"] == 310
    assert seen[0]["records"][GAS]["engagement_holds"]["file_name"] == RECORDS.documents["doc:D1"].name


def test_records_that_cannot_be_read_show_nothing() -> None:
    async def broken() -> ask.ask_records.Records:
        raise RuntimeError

    assert go(Script(LOOKUP, step(statements=[GOOD])), held=broken).status == "unverified"


def test_found_nothing_is_looked_at_once_more_before_it_is_said() -> None:
    nothing = step(answerable=False)
    script = Script(LOOKUP, nothing, step(statements=[GOOD]))
    assert go(script).status == "answered" and ask.PARTLY in script.contents[2]
    again = Script(LOOKUP, nothing)
    out = go(again)
    assert out.status == "no_data" and out.answer == ask.NO_DATA_NOTE and len(again.contents) == 3
    assert go(Script(nothing)).model_calls == 1  # no lookup: nothing to look at again


def test_a_draft_the_second_reading_turns_down_is_dropped_and_the_answer_stays() -> None:
    replies = [step(tool_calls=[call("list_documents")]), step(statements=[GOOD], draft_request=[draft()])]
    assert go(Script(*replies)).draft_request is not None
    out = go(Script(*replies), judge=reader(lambda row: row["statement"] == ask.DRAFT))
    assert out.status == "answered" and out.draft_request is None
    alone = [LOOKUP, step(answerable=False, draft_request=[draft()])]
    assert go(Script(*alone)).draft_request is not None
    assert go(Script(*alone), judge=reader(lambda row: True)).draft_request is None


@pytest.mark.parametrize("said", ["As Claude, I read the bill of 310 MMBtu.", "This GPT model read 310 MMBtu."])
def test_a_model_is_never_named(said: str) -> None:
    assert go(Script(LOOKUP, step(said, [GAS]))).status == "unverified"


@pytest.mark.parametrize("said", ["A draft request for the bill is attached.", "I have drafted a request you can edit.", "Here is a request to the client."])
def test_a_draft_that_is_not_shown_is_not_announced(said: str) -> None:
    replies = [LOOKUP, step(statements=[GOOD, says(said, GAS)], draft_request=[draft()])]
    assert said in go(Script(*replies)).answer
    out = go(Script(*replies), judge=reader(lambda row: row["statement"] == ask.DRAFT))
    assert out.status == "answered" and out.draft_request is None and said not in out.answer
