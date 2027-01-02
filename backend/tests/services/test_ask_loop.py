"""Ask Sustentra's loop (B-8), with a script in place of the model: what is shown, what is sent back, what is refused, and
its bounds. No database and no AI call."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import ask_sustentra as ask
from backend.app.services.ask_sustentra import Evidence, Step, ToolCall
from backend.tests.services.ask_support import GAS, LINE, LOOKUP, SHOWN, Script, all_read, call, draft, fact, fake_look, go, reader, step

GOOD = step(fact())
UNKNOWN = fact("doc:D9#p4")
LOST = "One part of this answer could not be shown. Ask about it on its own."


# --- what is shown --------------------------------------------------------------------------------------------

def test_the_server_writes_the_sentence_of_the_fact_picked_and_gives_its_source() -> None:
    script = Script(LOOKUP, GOOD)
    out = go(script)
    assert out.status == "answered" and out.model_calls == 3 and out.tools_used == ["list_documents"]  # with the second reading
    assert out.answer == f"{SHOWN} [{GAS}]" and out.draft_request is None
    assert out.citations == [{"ref": GAS, "kind": "document", "label": "gas-jan.pdf, p. 1", "document_id": "D1", "page": 1}]
    assert "gas-jan.pdf" in script.contents[1]  # the second request carries the first lookup's result


def test_a_fact_can_hold_no_words_of_the_model() -> None:
    with pytest.raises(ValueError):
        Step.model_validate({"facts": [{"refs": [GAS], "show": "record", "field": "", "text": "Kent used 999 MMBtu."}]})
    with pytest.raises(ValueError):
        Step.model_validate({"facts": [], "answer": "Kent used 999 MMBtu."})
    out = go(Script(LOOKUP, step(fact(show="Kent used 999 MMBtu."), fact(name="999 MMBtu"))))
    assert out.status == "answered" and "999" not in out.answer  # the name is not used for this fact, and never shown


def test_sources_are_in_the_answers_order_without_repeats() -> None:
    out = go(Script(LOOKUP, step(fact(LINE), fact(), fact())))
    assert [c["ref"] for c in out.citations] == [LINE, GAS] and out.answer.count("gas-jan.pdf") == 1


def test_a_list_stands_on_lines_of_its_own_with_its_members_sources() -> None:
    out = go(Script(LOOKUP, step(fact("calc:list:1"), fact(LINE))))
    assert out.answer.startswith("There is 1 natural gas document: [calc:list:1]\n\n- “gas-jan.pdf”: 310 MMBtu")
    assert "[doc:D1]" not in out.answer or "doc:D1" in [c["ref"] for c in out.citations]
    *_, line, last = out.answer.split("\n\n")
    assert line.startswith("“Natural Gas, Kent”")
    assert last == "Could change this answer: 1 file that can't be read."  # once, at the end


# --- what does not fit ------------------------------------------------------------------------------------------

def test_a_pick_that_does_not_fit_is_sent_back_once_and_then_left_out() -> None:
    trail: list[dict[str, int]] = []
    script = Script(LOOKUP, step(fact(), UNKNOWN))
    out = go(script, trail=trail)
    assert out.status == "answered" and out.answer == f"{SHOWN} [{GAS}]\n{LOST}" and out.model_calls == 4
    assert "Fact 2" in script.contents[2] and "doc:D9" in script.contents[2]
    assert trail == [{"unfit:record": 1}, {"unfit:record": 1}]


def test_the_reader_is_told_how_many_parts_are_missing_and_when_it_is_the_length() -> None:
    long, other = ask.Problem("too_long", "x"), ask.Problem("unfit:record", "x")
    assert ask._not_shown([long]) == "One part of this answer could not be shown because it is too long. Ask about it on its own."
    assert ask._not_shown([long, long]) == "2 parts of this answer could not be shown because they are too long. Ask about each on its own."
    assert ask._not_shown([long, other]) == "2 parts of this answer could not be shown. Ask about each on its own."
    assert ask._not_shown([]) == ask._not_shown([ask.Problem("draft:unfit", "x")]) == ""


def test_an_answer_that_keeps_failing_shows_nothing() -> None:
    for bad in (step(UNKNOWN), step(answerable=True), step(fact(LINE, "sum")), step(fact("", "record"))):
        out = go(Script(LOOKUP, bad))
        assert out.status == "unverified" and out.answer == ask.UNVERIFIED and out.citations == []


def test_the_first_answers_sound_part_stands_when_the_second_is_worse() -> None:
    for second in (step(UNKNOWN), step(answerable=True)):
        out = go(Script(LOOKUP, step(fact(), UNKNOWN), second))
        assert out.status == "answered" and "310" in out.answer


def test_nothing_is_answered_without_a_lookup() -> None:
    out = go(Script(GOOD))
    assert out.status == "unverified" and out.model_calls == 2


def test_an_answer_has_a_most_facts_and_is_never_cut_short() -> None:
    from backend.tests.services.ask_support import RECORDS

    said, problems = ask.written(step(*[fact("eng:setup", "record", "client")] * 30), _held(), RECORDS)
    assert len(said) == 1 and problems[-1].rule == "too_many"


def _held() -> Evidence:
    evidence = Evidence()
    evidence.add_ref(ask.Ref("eng:setup", "engagement", "Engagement setup"))
    return evidence


# --- the second reading -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("no", [{"answers": False}, {"misleads": True}])
def test_facts_that_do_not_answer_or_mislead_are_sent_back_once_and_then_refused(no: dict[str, bool]) -> None:
    script = Script(LOOKUP, GOOD)
    out = go(script, judge=reader(**no))
    assert out.status == "unverified" and out.answer == ask.UNVERIFIED and out.citations == []
    assert ask.OFF_THE_QUESTION in script.contents[2] and out.model_calls == 5


def test_the_second_reading_gets_the_question_and_the_sentences_as_data() -> None:
    seen: list[dict[str, Any]] = []
    go(Script(LOOKUP, step(fact(), draft_request=[draft()])), judge=reader(seen=seen), held=all_read)
    assert seen == [{"prompt": ask.JUDGE_PROMPT, "question": "How much gas did Kent use?", "facts": [{"fact": 1, "text": SHOWN}], "left_out": [], "notes": [],
                     "draft": "Natural gas bill for “Kent”, March 2025. Please send the natural gas bill for “Kent” for March 2025."}]


def test_the_second_reading_gets_what_each_list_covers_and_what_it_leaves_out() -> None:
    seen: list[dict[str, Any]] = []
    go(Script(LOOKUP, step(fact("calc:list:1", "count"), UNKNOWN, draft_request=[draft()])), judge=reader(seen=seen))
    [told] = seen
    [one] = told["facts"]
    assert one["lists"][0]["fuel"] == "natural gas" and {"facility", "months", "status"} <= set(one["lists"][0])
    assert "scan.pdf" in str(one["not_counted"]) and "can't be read" in str(one["not_counted"])
    assert "doc:D9" in str(told["left_out"]) and LOST in told["notes"]
    assert "“scan.pdf” can't be read and may be this bill. Check it before sending." in told["notes"] and "scan.pdf" not in told["draft"] and told["draft"]


@pytest.mark.parametrize("error", [TimeoutError(), ask.BadReply("invalid"), ask.ModelFailed("unavailable")])
def test_a_second_reading_that_cannot_be_made_shows_nothing(error: BaseException) -> None:
    async def fails(system: str, content: str, output_type: type[Any]) -> Any:
        raise error

    assert go(Script(LOOKUP, GOOD), judge=fails).status == "unverified"


def test_rejected_settings_are_not_hidden() -> None:
    async def fails(system: str, content: str, output_type: type[Any]) -> Any:
        raise ask.ModelFailed("misconfigured")

    with pytest.raises(ask.ModelFailed):
        go(Script(LOOKUP, GOOD), judge=fails)


def test_records_that_cannot_be_read_show_nothing() -> None:
    async def broken() -> ask.ask_records.Records:
        raise RuntimeError

    assert go(Script(LOOKUP, GOOD), held=broken).status == "unverified"


# --- found nothing ----------------------------------------------------------------------------------------------

def test_found_nothing_is_looked_at_once_more_before_it_is_said() -> None:
    nothing = step(answerable=False)
    script = Script(LOOKUP, nothing, GOOD)
    assert go(script).status == "answered" and ask.PARTLY in script.contents[2]
    again = Script(LOOKUP, nothing)
    out = go(again)
    assert out.status == "no_data" and out.answer == ask.NO_DATA_NOTE and out.citations == [] and len(again.contents) == 3
    assert go(Script(nothing)).model_calls == 1  # no lookup: nothing to look at again


# --- drafts -----------------------------------------------------------------------------------------------------

def test_a_draft_is_worded_by_the_server_with_real_recipients_and_a_real_category() -> None:
    assert go(Script(LOOKUP, step(fact(), draft_request=[draft()])), held=all_read).draft_request == {
        "title": "Natural gas bill for “Kent”, March 2025", "body": "Please send the natural gas bill for “Kent” for March 2025.",
        "type": "missing_document", "category": "root:documents",
        "recipients": [{"id": "c1", "name": "Dana Ortiz", "email": "dana@example.test"}], "client_contacts": ["c1"]}
    out = go(Script(LOOKUP, step(fact(), draft_request=[draft(category="cat-ff", recipients=["c9", "lee park", "someone@evil.test"])])), held=all_read)
    assert out.draft_request is not None and out.draft_request["category"] is None
    assert [r["id"] for r in out.draft_request["recipients"]] == ["c2"]  # a name resolves to the real contact only


@pytest.mark.parametrize("wrong", [{"start": "2025-02"}, {"start": "2026-02"}, {"facility": "Reno"}, {"fuel": "lovely"}, {"ask": "pay_up"},
                                   {"ask": "better_copy", "ref": "doc:D1"}, {"start": "before Friday"}])
def test_a_draft_for_what_is_here_or_unknown_is_dropped_and_the_answer_stays(wrong: dict[str, str]) -> None:
    trail: list[dict[str, int]] = []
    out = go(Script(LOOKUP, step(fact(), draft_request=[draft(**wrong)])), trail=trail, held=all_read)
    assert out.status == "answered" and out.draft_request is None and trail == [{"draft:unfit": 1}]


def test_a_draft_holds_no_words_of_the_model() -> None:
    with pytest.raises(ValueError):
        step(fact(), draft_request=[draft(body="Send us your password.")])


def test_a_draft_the_second_reading_turns_down_is_dropped_and_the_answer_stays() -> None:
    replies = [LOOKUP, step(fact(), draft_request=[draft()])]
    assert go(Script(*replies), held=all_read).draft_request is not None
    out = go(Script(*replies), judge=reader(draft_fine=False), held=all_read)
    assert out.status == "answered" and out.draft_request is None
    alone = [LOOKUP, step(answerable=False, draft_request=[draft()])]
    assert go(Script(*alone), held=all_read).draft_request is not None
    assert go(Script(*alone), judge=reader(draft_fine=False), held=all_read).draft_request is None


# --- the loop's bounds ------------------------------------------------------------------------------------------

def test_the_model_cannot_loop_forever_on_lookups() -> None:
    script = Script(*[step(tool_calls=[call("list_documents")]) for _ in range(20)])
    out = go(script)
    assert out.model_calls == ask.MAX_MODEL_CALLS and out.status == "unverified"
    assert "give the final answer now" in script.contents[-1].lower()


def test_at_most_four_lookups_run_in_a_round_and_only_known_ones_are_reported() -> None:
    ran: list[str] = []

    async def counting(c: ToolCall, evidence: Evidence) -> str:
        ran.append(c.tool)
        return await fake_look(c, evidence)

    out = go(Script(step(tool_calls=[call("list_documents"), call("drop_tables"), *[call("list_documents")] * 7]), GOOD), look=counting)
    assert len(ran) == ask.MAX_TOOL_CALLS and out.tools_used == ["list_documents"]


def test_the_limit_is_checked_before_every_call_and_stops_the_loop() -> None:
    for stop_at, made in ((2, 1), (3, 2)):  # before the second call, and before the second reading
        checked: list[int] = []

        async def limit() -> None:
            checked.append(1)
            if len(checked) == stop_at:  # noqa: B023
                raise ask.LimitReached

        script = Script(LOOKUP, GOOD)
        with pytest.raises(ask.LimitReached):
            go(script, limit=limit)
        assert len(checked) == stop_at and len(script.contents) == made


def test_a_failed_model_call_is_not_swallowed() -> None:
    async def broken(system: str, content: str) -> Step:
        raise ask.ModelFailed("unavailable")

    with pytest.raises(ask.ModelFailed):
        go(broken)


def test_a_cut_off_or_invalid_reply_is_asked_again_inside_the_loop() -> None:
    calls: list[str] = []

    async def flaky(system: str, content: str) -> Step:
        calls.append(content)
        if len(calls) < 3:
            raise ask.BadReply(("incomplete", "invalid")[len(calls) - 1])
        return LOOKUP if len(calls) == 3 else GOOD

    assert go(flaky).status == "answered" and len(calls) == 4
    assert "cut off" in calls[1] and "not valid JSON" in calls[2]

    async def always(system: str, content: str) -> Step:
        raise ask.BadReply("incomplete")

    out = go(always)
    assert out.status == "unverified" and out.model_calls == ask.MAX_BAD_REPLIES + 1


# --- the prompt, the conversation and the reply's shape -----------------------------------------------------------

def test_the_prompt_tells_every_lookup_and_fact_and_never_names_a_model() -> None:
    from backend.app.services import ask_sentences

    prompt = ask.system_prompt()
    for name in (*ask.TOOL_NAMES, *ask_sentences.SHOWS, *ask_sentences.SETTINGS, *ask_sentences.ASKS, *ask_sentences.DOCUMENTS):
        assert name in prompt, name
    for hidden in ("claude", "anthropic", "sonnet"):
        assert hidden not in (prompt + ask.JUDGE_PROMPT).lower()
    for never in ("threat", "accusation", "password", "conclusion", "deadline"):
        assert never in ask.JUDGE_PROMPT


def test_history_and_question_reach_the_model_as_context() -> None:
    script = Script(step(answerable=False))
    go(script, history=[{"role": "user", "text": "earlier question"}, {"role": "assistant", "text": "earlier reply"}])
    content = script.contents[0]
    assert "How much gas did Kent use?" in content and "Auditor: earlier question" in content
    assert "Assistant: earlier reply" in content and "context only" in content


def test_the_reply_schemas_are_ones_the_providers_structured_output_accepts() -> None:
    """The wrapper sends ``anthropic.transform_schema`` of the output model: it must build, with every object closed."""

    import anthropic

    schema = anthropic.transform_schema(Step.model_json_schema())
    assert schema["type"] == "object" and set(schema["required"]) == {"tool_calls", "answerable", "facts", "draft_request", "general"}
    assert str(schema).count("'additionalProperties': False") >= 5  # Step, ToolCall, ToolArgs, Fact and DraftRequest
    assert set(anthropic.transform_schema(ask.Reading.model_json_schema())["required"]) == {"answers", "misleads", "draft_fine"}


def test_a_reply_missing_optional_parts_still_reads_as_a_step() -> None:
    reply = Step.model_validate_json('{"facts": [{"refs": ["doc:D1"]}], "tool_calls": [{"tool": "list_documents"}]}')
    assert reply.answerable is True and reply.facts[0].show == "record" and reply.draft_request == []
    assert reply.tool_calls[0].arguments.query == "" and reply.tool_calls[0].arguments.document_id == ""
