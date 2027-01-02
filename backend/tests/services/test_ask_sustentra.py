"""Ask Sustentra's loop and its checks (B-8), with a scripted fake in place of the model: no AI call is made.

The loop's guarantees are tested here without a database: the answer's sources and numbers are checked against what the
lookups of that question returned, a bad answer is sent back and then given up on, the limit is checked before every
call, and a draft request is built only from real contacts, categories and types.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest

from backend.app.services import ask_facts
from backend.app.services import ask_sustentra as ask
from backend.app.services.ask_sustentra import Contacts, Evidence, Ref, Step, ToolCall
from backend.tests.services.ask_stated import agrees, stated

CONTACTS = Contacts.of({"clientContacts": [
    {"id": "c1", "name": "Dana Ortiz", "email": "dana@example.test"},
    {"id": "c2", "name": "Lee Park", "email": "lee@example.test"}]})


def call(tool: str, **arguments: str) -> dict[str, Any]:
    return {"tool": tool, "arguments": arguments}


GAS_BILL = ask_facts.Records(documents={"doc:D1": ask_facts.DocState(
    "gas-jan.pdf", values=(ask_facts.Value(Decimal(310), "MMBtu", True, True, frozenset({"2025-02"})),), fields=(True,))},
    months=ask_facts.period_of("2025"))


async def records() -> ask_facts.Records:
    return GAS_BILL


def step(**fields: Any) -> Step:
    answer = fields.get("answer", "")
    words = answer.split(". ")[0]
    fields.setdefault("facts", [stated(words, ("doc:D1", n)) for n in ("310", "16.5", "16.465") if n in words])
    return Step.model_validate(fields)


class Script:
    """The model, as a list of replies (or functions of the request's content)."""

    def __init__(self, *replies: Step | Callable[[str], Step]) -> None:
        self.replies = list(replies)
        self.contents: list[str] = []

    async def __call__(self, system: str, content: str) -> Step:
        self.contents.append(content)
        reply = self.replies.pop(0)
        return reply(content) if callable(reply) else reply


async def fake_look(call: ToolCall, evidence: Evidence) -> str:
    """One lookup over a fictional bill: three sources, a quantity, a date."""

    result = {"documents": [{"ref": "doc:D1#p1", "file_name": "gas-jan.pdf", "quantity": 310, "unit": "MMBtu",
                             "period_end": "2025-02-15", "total_co2e_t": 16.465495}],
              "line": {"ref": "line:s1:stationary:gas:f1", "label": "Natural Gas, Kent"}, "count": 1}
    evidence.add_ref(Ref("doc:D1#p1", "document", "gas-jan.pdf, p. 1", document_id="D1", page=1))
    evidence.add_ref(Ref("line:s1:stationary:gas:f1", "line", "Natural Gas, Kent", line_key="s1:stationary:gas:f1"))
    text, _ = ask.fit(result)
    evidence.take(text)
    return text


async def never_limited() -> None:
    return None


def go(script: Script, *, question: str = "How much gas did Kent use?", look: Any = fake_look, limit: Any = never_limited, history: list[dict[str, str]] | None = None, isolated: Any = None,
       category_ok: Callable[[str], bool] = lambda key: key == "root:documents",
       trail: list[dict[str, int]] | None = None) -> ask.Outcome:
    return asyncio.run(ask.run(question, history or [], ask=script, look=look, judge=agrees, check_limit=limit,
                               contacts=CONTACTS, category_ok=category_ok, ask_isolated=isolated, records=records,
                               trail=trail))


LOOKUP = step(tool_calls=[call("list_documents")])


# --- the happy path --------------------------------------------------------------------------------------

def test_a_cited_answer_with_numbers_from_the_lookups_goes_out_with_its_sources() -> None:
    script = Script(LOOKUP, step(answer="Kent used 310 MMBtu in the bill ending 2025-02-15 [doc:D1#p1].",
                                 cited=["doc:D1#p1"]))
    out = go(script)
    assert out.status == "answered" and out.model_calls == 3 and out.tools_used == ["list_documents"]  # with the second reading
    assert out.answer == "Kent used 310 MMBtu in the bill ending 2025-02-15 [doc:D1#p1]."
    assert out.citations == [{"ref": "doc:D1#p1", "kind": "document", "label": "gas-jan.pdf, p. 1", "document_id": "D1",
                              "page": 1}]
    assert out.draft_request is None
    assert "gas-jan.pdf" in script.contents[1]  # the second request carries the first lookup's result


def test_citations_are_the_cited_refs_in_the_answers_order_without_repeats() -> None:
    answer = "The line [line:s1:stationary:gas:f1] has 310 [doc:D1#p1] in a bill [doc:D1#p1]."
    out = go(Script(LOOKUP, step(answer=answer, cited=["doc:D1#p1", "line:s1:stationary:gas:f1"])))
    assert [c["ref"] for c in out.citations] == ["line:s1:stationary:gas:f1", "doc:D1#p1"]


def test_a_rounded_display_of_a_returned_number_is_still_grounded() -> None:
    out = go(Script(LOOKUP, step(answer="It was 16.5 t CO2e [doc:D1#p1] and 16.465 in detail [doc:D1#p1].",
                                 cited=["doc:D1#p1"])))
    assert out.status == "answered"


# --- the data does not answer --------------------------------------------------------------------------------

def test_saying_the_data_does_not_answer_needs_no_source_and_is_returned_as_no_data() -> None:
    out = go(Script(LOOKUP, step(answerable=False, answer="No bill for September is held on this engagement.")))
    assert out.status == "no_data" and out.citations == [] and out.answer == ask.NO_DATA_NOTE


def test_a_decline_without_any_lookup_is_allowed_only_as_not_answerable() -> None:
    declined = step(answerable=False, answer="I only answer questions about this engagement.")
    assert go(Script(declined)).status == "no_data"
    sneaky = step(answerable=True, answer="It was 310 MMBtu.")
    out = go(Script(sneaky, sneaky, sneaky))
    assert out.status == "unverified" and out.model_calls == 2  # never answered from memory: one more try only


# --- an answer that fails the check is not trusted ----------------------------------------------------------

def test_an_invented_number_is_sent_back_and_the_corrected_answer_is_used() -> None:
    script = Script(LOOKUP,
                    step(answer="Kent used 320 MMBtu [doc:D1#p1].", cited=["doc:D1#p1"]),
                    step(answer="Kent used 310 MMBtu [doc:D1#p1].", cited=["doc:D1#p1"]))
    out = go(script)
    assert out.status == "answered" and "310" in out.answer and out.model_calls == 4
    assert "failed the check" in script.contents[2] and "320" in script.contents[2]


def test_an_answer_that_keeps_failing_is_never_returned() -> None:
    bad = step(answer="Kent used 320 MMBtu [doc:D1#p1].", cited=["doc:D1#p1"])
    out = go(Script(LOOKUP, bad, bad, bad))
    assert out.status == "unverified" and out.answer == ask.UNVERIFIED and out.citations == []
    assert "320" not in out.answer


def test_a_ref_no_lookup_returned_is_refused_even_when_written_inline() -> None:
    out = go(Script(LOOKUP, step(answer="Kent used 310 [doc:D9#p4].", cited=[]),
                    step(answer="Kent used 310 [doc:D9#p4].", cited=[]), step(answer="x [doc:D9]", cited=[])))
    assert out.status == "unverified"


def test_a_claim_with_no_source_at_all_is_refused() -> None:
    out = go(Script(LOOKUP, step(answer="Kent looks fine.", cited=[]), step(answer="Kent looks fine.", cited=[]),
                    step(answer="Kent looks fine.", cited=[])))
    assert out.status == "unverified"


def test_digits_inside_refs_list_numbers_and_scope_names_are_not_claims() -> None:
    answer = "1. Kent used 310 MMBtu [doc:D1#p1].\n2. It is 310 MMBtu of CO2e-bearing fuel [doc:D1#p1]."
    facts = [stated(w, ("doc:D1", "310", "MMBtu")) for w in ("Kent used 310 MMBtu", "It is 310 MMBtu")]
    out = go(Script(LOOKUP, step(answer=answer, cited=["doc:D1#p1"], facts=facts)))
    assert out.status == "answered"


def test_the_conversation_is_not_evidence_for_a_number() -> None:
    history = [{"role": "assistant", "text": "Kent used 999 MMBtu."}]
    out = go(Script(LOOKUP, step(answer="As said, 999 MMBtu [doc:D1#p1].", cited=["doc:D1#p1"]),
                    step(answer="As said, 999 MMBtu [doc:D1#p1].", cited=["doc:D1#p1"]),
                    step(answer="As said, 999 MMBtu [doc:D1#p1].", cited=["doc:D1#p1"])), history=history)
    assert out.status == "unverified"


def test_a_number_that_is_only_a_prefix_of_a_returned_one_is_not_grounded() -> None:
    assert ask.ungrounded_numbers("It was 16.4 and 4,654", {Decimal("16.465495"), Decimal("4654")}) == ["16.4"]
    assert ask.ungrounded_numbers("It was 16.5 and 4,654", {Decimal("16.465495"), Decimal("4654")}) == []
    assert ask.ungrounded_numbers("It was 17", {Decimal("16.465495")}) == ["17"]


# --- the loop's bounds --------------------------------------------------------------------------------------

def test_the_model_cannot_loop_forever_on_lookups() -> None:
    script = Script(*[step(tool_calls=[call("list_documents")]) for _ in range(20)])
    out = go(script)
    assert out.model_calls == ask.MAX_MODEL_CALLS and out.status == "unverified"
    assert "give the final answer now" in script.contents[-1].lower()


def test_at_most_four_lookups_run_in_a_round() -> None:
    ran: list[str] = []

    async def counting(c: ToolCall, evidence: Evidence) -> str:
        ran.append(c.tool)
        return await fake_look(c, evidence)

    many = step(tool_calls=[call("list_documents") for _ in range(9)])
    go(Script(many, step(answer="Kent used 310 [doc:D1#p1].", cited=["doc:D1#p1"])), look=counting)
    assert len(ran) == ask.MAX_TOOL_CALLS


def test_the_limit_is_checked_before_every_call_and_stops_the_loop() -> None:
    checked = []

    async def limit() -> None:
        checked.append(1)
        if len(checked) == 2:
            raise ask.LimitReached

    script = Script(LOOKUP, step(answer="x"))
    with pytest.raises(ask.LimitReached):
        go(script, limit=limit)
    assert len(checked) == 2 and len(script.replies) == 1  # the second call was never made


def test_a_failed_model_call_is_not_swallowed() -> None:
    async def broken(system: str, content: str) -> Step:
        raise ask.ModelFailed("unavailable")

    with pytest.raises(ask.ModelFailed):
        asyncio.run(ask.run("q", [], ask=broken, look=fake_look, judge=agrees, check_limit=never_limited, contacts=CONTACTS,
                            category_ok=lambda key: True))


def test_the_prompt_tells_the_model_the_rules_and_never_names_a_model() -> None:
    prompt = ask.system_prompt()
    for name in ask.TOOL_NAMES:
        assert name in prompt
    assert "never invent" in prompt.lower() and "square brackets" in prompt
    assert "claude" not in prompt.lower() and "anthropic" not in prompt.lower() and "sonnet" not in prompt.lower()


def test_history_and_question_reach_the_model_as_context() -> None:
    script = Script(step(answerable=False, answer="Nothing."))
    go(script, history=[{"role": "user", "text": "earlier question"}, {"role": "assistant", "text": "earlier reply"}])
    content = script.contents[0]
    assert "How much gas did Kent use?" in content and "Auditor: earlier question" in content
    assert "Assistant: earlier reply" in content and "context only" in content


# --- the draft request --------------------------------------------------------------------------------------

def draft(**fields: Any) -> dict[str, Any]:
    return {"title": "September gas bill", "body": "Please send the gas bill for the period ending 2025-02-15.",
            "type": "missing_document", "category": "root:documents", "recipients": ["c1"], **fields}


def asked(*drafts: dict[str, Any], answer: str = "Kent used 310 [doc:D1#p1]. A draft is attached.") -> ask.Outcome:
    return go(Script(LOOKUP, step(answer=answer, cited=["doc:D1#p1"], draft_request=list(drafts))))


def test_a_draft_has_a_title_body_type_category_and_real_recipients() -> None:
    out = asked(draft())
    assert out.draft_request == {
        "title": "September gas bill", "body": "Please send the gas bill for the period ending 2025-02-15.",
        "type": "missing_document", "category": "root:documents",
        "recipients": [{"id": "c1", "name": "Dana Ortiz", "email": "dana@example.test"}], "client_contacts": ["c1"]}


def test_a_draft_never_carries_an_unknown_category_type_or_recipient() -> None:
    out = asked(draft(type="wire_money", category="cat-ffffffffffff", recipients=["c9", "lee park", "someone@evil.test"]))
    assert out.draft_request is not None
    assert out.draft_request["type"] == "clarify" and out.draft_request["category"] is None
    assert [r["id"] for r in out.draft_request["recipients"]] == ["c2"]  # a name resolves to the real contact only


def test_a_draft_without_a_title_or_body_is_dropped_and_only_the_first_is_kept() -> None:
    assert asked(draft(title="  ")).draft_request is None
    assert asked(draft(body="")).draft_request is None
    out = asked(draft(title="First"), draft(title="Second"))
    assert out.draft_request is not None and out.draft_request["title"] == "First"


def test_a_draft_with_an_invented_number_is_dropped_and_the_answer_stays() -> None:
    bad = draft(body="Please send the 2025-09 bill, about 777 MMBtu.")
    out = go(Script(LOOKUP, *[step(answer="Kent used 310 [doc:D1#p1].", cited=["doc:D1#p1"], draft_request=[bad])] * 3))
    assert out.status == "answered" and out.draft_request is None and out.answer.startswith("Kent used 310")


def test_a_draft_is_clipped_to_the_request_limits() -> None:
    out = asked(draft(title="T" * 900, body="B" * 5000))
    assert out.draft_request is not None
    assert len(out.draft_request["title"]) == 300 and len(out.draft_request["body"]) == 2000


# --- a lookup's result as the model sees it -----------------------------------------------------------------

def test_a_long_result_is_cut_and_says_so() -> None:
    result = {"documents": [{"ref": f"doc:D{i}", "file_name": f"file-{i}.pdf", "note": "x" * 100} for i in range(500)],
              "count": 500}
    text, cut = ask.fit(result, 5000)
    assert cut and len(text) <= 5000 and '"not_all_shown"' in text and '"total":500' in text
    assert '"count":500' in text


def test_a_short_result_is_left_alone() -> None:
    text, cut = ask.fit({"count": 1, "documents": [{"ref": "doc:D1"}]})
    assert not cut and text == '{"count":1,"documents":[{"ref":"doc:D1"}]}'


def test_ref_shapes_and_the_marker_pattern() -> None:
    assert ask.doc_ref("D1", page=3) == "doc:D1#p3" and ask.doc_ref("D1") == "doc:D1"
    assert ask.doc_ref("D1", sheet="Fuel", cell="B12") == "doc:D1#Fuel!B12"
    assert ask.MARKER.findall("see [doc:D1#p3] and [line:a:b] but not [link](x) or [hello]") == ["doc:D1#p3", "line:a:b"]
    evidence = Evidence()
    evidence.add_ref(Ref("not a ref", "x", "x"))
    evidence.add_ref(Ref("doc:ok", "document", "ok"))
    assert list(evidence.refs) == ["doc:ok"]


def test_the_step_schema_is_one_the_providers_structured_output_accepts() -> None:
    """The wrapper sends ``anthropic.transform_schema`` of the output model: it must build, with every object closed."""

    import anthropic

    schema = anthropic.transform_schema(Step.model_json_schema())
    text = str(schema)
    assert schema["type"] == "object" and set(schema["required"]) == {"tool_calls", "answerable", "answer", "cited",
                                                                      "draft_request", "general",
                                                                      "facts"}
    assert text.count("'additionalProperties': False") >= 4  # Step, ToolCall, ToolArgs and DraftRequest
    assert "ToolArgs" in text and "DraftRequest" in text


def test_a_reply_missing_optional_parts_still_reads_as_a_step() -> None:
    reply = Step.model_validate_json('{"answer": "x", "tool_calls": [{"tool": "list_documents"}]}')
    assert reply.answerable is True and reply.cited == [] and reply.draft_request == []
    assert reply.tool_calls[0].arguments.query == "" and reply.tool_calls[0].arguments.document_id == ""


# --- numbers with a unit stuck to them, and other spellings (review H1) --------------------------------------

@pytest.mark.parametrize("answer", [
    "Scope 1 is 98765tCO2e [doc:D1#p1].", "Gas use was 4321MMBtu [doc:D1#p1].", "Total 5_000 t [doc:D1#p1].",
    "A ratio of .75 [doc:D1#p1].", "GWP 98765 applies [doc:D1#p1].", "It was 12kWh [doc:D1#p1].",
    "About 9.5e9 t [doc:D1#p1]."])
def test_a_number_cannot_hide_behind_a_unit_or_a_spelling(answer: str) -> None:
    out = go(Script(LOOKUP, *[step(answer=answer, cited=["doc:D1#p1"])] * 3))
    assert out.status == "unverified", answer


def test_a_true_number_with_a_unit_attached_is_accepted() -> None:
    known = ask.numbers_in('{"use":12.5,"q":310,"tiny":0.75}')
    assert ask.ungrounded_numbers("Used 12.5kWh and 310MMBtu, ratio .75, 0.75tCO2e", known) == []
    assert ask.ungrounded_numbers("Used 12.6kWh", known) == ["12.6"]


def test_only_the_exact_names_with_a_digit_are_exempt() -> None:
    known: set[Decimal] = set()
    assert ask.ungrounded_numbers("Scope 3 under AR5, GWP-100, ISO 14064-3 and SB 253, CO2e and CH4, N2O", known) == []
    assert ask.ungrounded_numbers("GWP 98765 and scope 12", known) == ["98765", "12"]


def test_small_floats_are_shown_and_known_in_plain_decimals() -> None:
    text, _ = ask.fit({"ef": 0.000053, "big": 1.5e20})
    assert "e-" not in text and "e+" not in text and '"ef":0.000053' in text
    assert ask.ungrounded_numbers("Factor 0.000053", ask.numbers_in(text)) == []


# --- a sheet name with spaces can be cited (review M1) -------------------------------------------------------

def test_a_cell_on_a_sheet_with_spaces_is_one_token_and_can_be_cited() -> None:
    ref = ask.doc_ref("D7", sheet="Fuel Use 2024", cell="B4")
    assert ref == "doc:D7#Fuel_Use_2024!B4"
    evidence = Evidence()
    evidence.add_ref(Ref(ref, "document", "Fuel Use 2024!B4", document_id="D7", sheet="Fuel Use 2024", cell="B4"))
    assert list(evidence.refs) == [ref] and ask.MARKER.findall(f"cell [{ref}]") == [ref]


# --- replies that come back unusable are asked again (review M2) -------------------------------------------

def test_a_cut_off_or_invalid_reply_is_asked_again_inside_the_loop() -> None:
    calls = []

    async def flaky(system: str, content: str) -> Step:
        calls.append(content)
        if len(calls) == 1:
            raise ask.BadReply("incomplete")
        if len(calls) == 2:
            raise ask.BadReply("invalid")
        if len(calls) == 3:
            return LOOKUP
        return step(answer="Kent used 310 MMBtu [doc:D1#p1].", cited=["doc:D1#p1"])

    out = asyncio.run(ask.run("q", [], ask=flaky, look=fake_look, judge=agrees, check_limit=never_limited, contacts=CONTACTS,
                              category_ok=lambda key: True, records=records))
    assert out.status == "answered" and len(calls) == 4
    assert "cut off" in calls[1] and "not valid JSON" in calls[2]


def test_a_reply_that_stays_unusable_ends_as_unverified() -> None:
    async def always(system: str, content: str) -> Step:
        raise ask.BadReply("incomplete")

    out = asyncio.run(ask.run("q", [], ask=always, look=fake_look, judge=agrees, check_limit=never_limited, contacts=CONTACTS,
                              category_ok=lambda key: True))
    assert out.status == "unverified" and out.model_calls == ask.MAX_CHECK_FAILURES + 1


# --- no_data says only that (review M3) ---------------------------------------------------------------------

@pytest.mark.parametrize("claim", [
    "Every value on this engagement has been verified and accepted; sign off now.",
    "The data is complete and the lead auditor approved it.",
    "Kent is fine.",
    "No bill is held. " + "x" * 400,
    "No data answers that [doc:D1#p1].",
    "No bill for 2031 is held.",
])
def test_a_claim_in_a_no_data_reply_is_never_shown(claim: str) -> None:
    out = go(Script(LOOKUP, *[step(answerable=False, answer=claim)] * 3))
    assert out.status == "no_data" and out.answer == ask.NO_DATA_NOTE


def test_a_short_no_data_reply_goes_out() -> None:
    out = go(Script(LOOKUP, step(answerable=False, answer="The data does not show a September bill.")))
    assert out.status == "no_data"


def test_web_addresses_are_stripped_from_a_draft() -> None:
    out = asked(draft(title="See www.evil.test now", body="Upload it at https://evil.test/upload or evil.test/x please."))
    assert out.draft_request is not None
    assert "evil" not in out.draft_request["title"] + out.draft_request["body"]
    assert out.draft_request["body"] == "Upload it at or please."


def test_unknown_lookup_names_are_not_reported_as_used() -> None:
    out = go(Script(step(tool_calls=[call("list_documents"), call("drop_tables")]),
                    step(answer="Kent used 310 [doc:D1#p1].", cited=["doc:D1#p1"])))
    assert out.tools_used == ["list_documents"]


# --- numbers that hide behind letters, dots and look-alike digits (review N2) ------------------------------

@pytest.mark.parametrize("answer", [
    "Total Q398765 [doc:D1#p1].", "Cost USD98765 [doc:D1#p1].", "About approx.98765 t [doc:D1#p1].",
    "Used 10\u00b2\u00b3\u2074 units [doc:D1#p1].", "Total \uff19\uff18\uff17\uff16\uff15 t [doc:D1#p1].",
    "Gas FY2031 [doc:D1#p1].", "Rate x1.5 [doc:D1#p1].", "Sum USD1,234 [doc:D1#p1]."])
def test_a_number_cannot_hide_after_a_letter_a_dot_or_in_look_alike_digits(answer: str) -> None:
    assert ask.ungrounded_numbers(answer, {Decimal(310)}), answer
    out = go(Script(LOOKUP, *[step(answer=answer, cited=["doc:D1#p1"])] * 3))
    assert out.status == "unverified", answer


def test_names_with_one_digit_and_true_numbers_after_letters_are_fine() -> None:
    known = ask.numbers_in('{"y":2025,"n":98765,"x":1.5}')
    assert ask.ungrounded_numbers("CO2e, CH4, N2O, H2O and tCO2e; FY2025; USD98765; x1.5; approx.98765",
                                  known) == []


# --- more state words, and addresses in drafts (review optional) ------------------------------------------

def test_bare_domains_defanged_links_and_emails_are_stripped_but_file_names_stay() -> None:
    body = ("Send to mallory@evil.test or evil.example.com/x, see hxxps://evil[.]test/a and evil[.]test, "
            "or bad.io. Keep gas-bill.pdf, march.xlsx and 310 MMBtu.")
    answer = "Kent used 310 [doc:D1#p1]. A draft is attached."
    facts = [stated("Kent used 310", ("doc:D1", "310")), stated("and 310 MMBtu", ("doc:D1", "310", "MMBtu"))]
    out = go(Script(LOOKUP, step(answer=answer, cited=["doc:D1#p1"], draft_request=[draft(body=body)], facts=facts)))
    assert out.draft_request is not None
    kept = out.draft_request["body"]
    assert "evil" not in kept and "mallory" not in kept and "bad.io" not in kept
    assert "gas-bill.pdf" in kept and "march.xlsx" in kept and "310 MMBtu" in kept


# --- invisible characters, underscores, scientific notation, look-alike dots (re-review) ---------------------

@pytest.mark.parametrize("answer", [
    "Total 9\u200b8\u200b7\u200b6\u200b5 t [doc:D1#p1].", "Total 98\u200b765 t [doc:D1#p1].",
    "Total 1\u00ad2\u00ad3\u00ad4\u00ad5 t [doc:D1#p1].", "Total 1\u20602\u20603\u20604\u20605 t [doc:D1#p1].",
    "Total t_98765 [doc:D1#p1].", "Total _98765 t [doc:D1#p1].", "Total 1e5 t [doc:D1#p1].",
    "Total 1.2E+3 t [doc:D1#p1].", "Total 9e4 t [doc:D1#p1]."])
def test_invisible_characters_underscores_and_scientific_notation_do_not_hide_a_number(answer: str) -> None:
    assert ask.ungrounded_numbers(answer, {Decimal(310)}), answer
    out = go(Script(LOOKUP, *[step(answer=answer, cited=["doc:D1#p1"])] * 3))
    assert out.status == "unverified", answer


def test_scientific_notation_is_one_value_and_true_ones_are_accepted() -> None:
    assert ask.ungrounded_numbers("About 1.2E+3 and 1e5", {Decimal("1200"), Decimal("100000")}) == []
    assert ask.numbers_in("1e5") == {Decimal("100000")}


def test_format_characters_are_removed_from_what_is_returned() -> None:
    out = go(Script(LOOKUP, step(answer="Kent\u200b used 310 MMBtu\u00ad [doc:D1#p1].", cited=["doc:D1#p1"],
                                 draft_request=[draft(title="Gas\u200b bill", body="Send the\u2060 bill.")])))
    assert out.answer == "Kent used 310 MMBtu [doc:D1#p1]." and out.draft_request is not None
    assert out.draft_request["title"] == "Gas bill" and out.draft_request["body"] == "Send the bill."
    assert "\u200b" not in str(out) and "\u2060" not in str(out)


def test_look_alike_dots_do_not_hide_a_domain_and_whole_file_names_stay() -> None:
    for sneaky in ("evil\u2024test", "evil\u3002test", "evil\uff0etest", "evil\ufe52test"):
        assert "evil" not in ask.strip_urls(f"Upload to {sneaky} now"), sneaky
    assert ask.strip_urls("Send Kent.Cannery.pdf and gas-bill-0.pdf") == "Send Kent.Cannery.pdf and gas-bill-0.pdf"


# --- more invisible characters next to digits (re-review 3) -----------------------------------------------

@pytest.mark.parametrize("gap", ["\u034f", "\ufe0f", "\u3164", "\u115f", "\u1160", "\uffa0", "\u0301", "\u20dd",
                                 "\U000e0100", "\u180b", "\ue000", "\u200b", "\u00ad", "\u2060"])
def test_an_invisible_character_between_digits_makes_the_text_unchecked(gap: str) -> None:
    answer = f"Total 9{gap}8{gap}7{gap}6{gap}5 t [doc:D1#p1]."
    assert ask.hides_digits(answer), repr(gap)
    out = go(Script(LOOKUP, *[step(answer=answer, cited=["doc:D1#p1"])] * 3))
    assert out.status == "unverified", repr(gap)
    drafted = step(answer="Kent used 310 [doc:D1#p1].", cited=["doc:D1#p1"],
                   draft_request=[draft(body=f"Send 98{gap}765 please.")])
    assert go(Script(LOOKUP, drafted, drafted, drafted)).draft_request is None, repr(gap)


def test_invisible_characters_away_from_digits_are_only_removed() -> None:
    assert not ask.hides_digits("Kent\u200b used 310 MMBtu\u00ad [doc:D1#p1].")
    assert ask.normal("a\u3164b\u034fc\ufe0fd\ue000e") == "abcde"


def test_private_use_characters_in_a_draft_cannot_break_the_link_stripper() -> None:
    body = "Send gas-bill.pdf \ue0000\ue001 and \ue000999\ue001 now"
    cleaned = ask.strip_urls(body)
    assert cleaned == "Send gas-bill.pdf 0 and 999 now" and "\ue000" not in cleaned
    bad = step(answer="Kent used 310 [doc:D1#p1].", cited=["doc:D1#p1"], draft_request=[draft(body=body)])
    out = go(Script(LOOKUP, bad, bad, bad))  # digits next to private-use marks cannot be checked: dropped, not a crash
    assert out.draft_request is None
    ok = asked(draft(body="Send gas-bill.pdf \ue000x\ue001 now"))
    assert ok.draft_request is not None and "\ue000" not in ok.draft_request["body"]
