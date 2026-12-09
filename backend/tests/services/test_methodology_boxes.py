"""PR 1 of 4, Methodology boxes and new fields (pure): the boxes in the sheet's order, which row appears when (the
sheet's column F), Scopes covered deciding the three scope boxes, and the base year. Source of truth: Claire's sheet
(notes/methodology-b/sheet-methodology.md) and the rulings (rulings.md, Q1, Q2, Q5, Q6, Q7)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from backend.app.services import methodology_review as m
from backend.app.services.request_service import Actor

ACTOR = Actor(user_id="u1", name="Ada Admin", login="ada@acme.test")
NOW = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)


def field(field_id: str) -> dict:
    found = m.catalog_field(field_id)
    assert found is not None
    return found


def pick(option: str, wording: str = "") -> dict[str, str]:
    return {"option": option, "wording": wording}


def record(field_id: str, value: object = None, status: str | None = None, suggestion: object = None) -> dict:
    out: dict = {"field_id": field_id, "suggestion": {"value": suggestion} if suggestion is not None else None,
                 "decision": None, "history": []}
    if status:
        out["decision"] = {"status": status, "value": value, "by": {}, "at": "x"}
    return out


# --- the boxes -----------------------------------------------------------------------------------------------------

def test_the_boxes_are_the_sheets_in_its_order_with_the_rulings_ids_and_labels() -> None:
    boxes = m.page_boxes({})
    assert [(b["box"], b["label"]) for b in boxes] == [
        ("boundary", "Organizational boundary"), ("gases", "Gases covered"),
        ("scope1", "Scope 1 emission categories"), ("scope2_location", "Scope 2 location-based"),
        ("scope2_market", "Scope 2 market-based"), ("biogenic", "Biogenic emissions"), ("exclusions", "Exclusions"),
        ("factors", "Emission factors source"), ("gwp", "GWP source"),
        ("calculation", "Calculation methodology"), ("base_year", "Base year and recalculation")]
    assert all(b["notes_key"] == b["box"] for b in boxes)  # the id a section note is filed under
    assert all(set(b) == {"box", "label", "field_ids", "row_groups", "shown", "notes_key", "request_key"} for b in boxes)


def test_each_box_lists_its_fields_in_the_sheets_row_order() -> None:
    by_box = {b["box"]: b for b in m.page_boxes({})}
    assert by_box["boundary"]["field_ids"] == [  # rows 3, 4, (5), 6, 7, 8, 10
        "reporting_period", "consolidation_approach", "boundary:entities", "exclusion:boundary",
        "boundary:acquisitions", "boundary:leased_space", "scopes:covered"]
    assert by_box["gases"]["field_ids"] == [f"gas:{g}" for g in ("co2", "ch4", "n2o", "hfcs", "pfcs", "sf6", "nf3")]
    assert by_box["scope1"]["field_ids"] == [f"category:scope1:{k}" for k in ("stationary", "mobile", "process", "fugitive")]
    assert by_box["scope2_location"]["field_ids"] == [f"category:location:{k}" for k in ("electricity", "heating", "steam", "cooling")]
    assert by_box["scope2_market"]["field_ids"] == [  # rows 13, 14
        *(f"category:market:{k}" for k in ("electricity", "heating", "steam", "cooling")), "scope2:instruments"]
    assert by_box["biogenic"]["field_ids"] == ["category:biogenic:direct", "category:biogenic:indirect"]
    assert by_box["exclusions"]["field_ids"] == ["exclusion:inventory", "exclusion:materiality"]  # rows 17, 24
    assert by_box["factors"]["field_ids"] == [] and by_box["gwp"]["field_ids"] == ["gwp"]
    assert by_box["calculation"]["field_ids"] == [  # rows 20 to 23
        "calculation:approach", "calculation:process", "calculation:estimation", "calculation:source_records"]
    assert by_box["base_year"]["field_ids"] == ["base_year:year", "base_year:policy", "base_year:restatement"]
    assert by_box["boundary"]["row_groups"] == ["entities"]
    assert by_box["factors"]["row_groups"] == ["factor:scope1", "factor:scope2"] and by_box["gwp"]["row_groups"] == ["gwp"]
    assert all(b["row_groups"] == [] for k, b in by_box.items() if k not in ("boundary", "factors", "gwp"))


def test_every_catalog_field_sits_in_exactly_one_box_and_says_which() -> None:
    listed = [i for b in m.page_boxes({}) for i in b["field_ids"]]
    assert sorted(listed) == sorted(f["field_id"] for f in m.CATALOG) and len(listed) == len(set(listed)) == 39
    box_of = {i: b["box"] for b in m.page_boxes({}) for i in b["field_ids"]}
    assert all(f["box"] == box_of[f["field_id"]] for f in m.CATALOG)
    assert {f["group"] for f in m.CATALOG} <= {g for g, _ in m.GROUPS}  # the groups stay (notes and requests are keyed by them)
    assert [g for g, _ in m.GROUPS][:9] == ["boundary", "gases", "scope1", "scope2", "biogenic", "exclusions", "factors", "gwp",
                                           "calculation"]  # the old nine, unchanged and in order
    # a row sits in the box of its group
    for group, (prefix, _kind, page_group, _label) in m.ROW_GROUPS.items():
        row = m.row_field(f"{prefix}:abcd1234")
        assert row is not None and row["box"] == page_group and row["box"] in m.BOX_LABELS, group
    # exclusion:boundary keeps its group (exclusions) and sits in the boundary box, as sheet row 6 puts it
    assert field("exclusion:boundary")["group"] == "exclusions" and field("exclusion:boundary")["box"] == "boundary"


# --- which row appears when (the sheet's column F) -------------------------------------------------------------------

# "boundary:entities" (the boundary sentence) is not a row of the sheet: it stays as it was, and stands in for row 5 until the facility list
MUST_APPEAR = ["reporting_period", "consolidation_approach", "boundary:entities", "exclusion:boundary", "scopes:covered",
               *(f"category:scope1:{k}" for k in ("stationary", "mobile", "process", "fugitive")),
               *(f"category:{b}:{k}" for b in ("location", "market") for k in ("electricity", "heating", "steam", "cooling")),
               "category:biogenic:direct", "category:biogenic:indirect", "exclusion:inventory", "exclusion:materiality",
               "gwp", "calculation:approach", "calculation:process", "base_year:year", "base_year:policy"]
ONLY_WITH_A_VALUE = ["boundary:acquisitions", "boundary:leased_space", *(f"gas:{g}" for g in ("co2", "ch4", "n2o", "hfcs", "pfcs", "sf6", "nf3")),
                     "scope2:instruments", "calculation:estimation", "calculation:source_records", "base_year:restatement"]


def test_a_row_the_sheet_says_must_appear_always_shows_and_the_others_only_with_a_value() -> None:
    meta = m.new_meta()
    for field_id in MUST_APPEAR:
        assert field(field_id)["required"] is True and m.is_shown(field(field_id), m.new_record(field_id), meta, {}), field_id
    for field_id in ONLY_WITH_A_VALUE:
        f = field(field_id)
        assert f["required"] is False, field_id
        blank = m.new_record(field_id)
        # "hidden when the documents are silent": no value, nothing revealed (the instrument row follows its box, the
        # gases follow each other)
        assert m.is_shown(f, blank, meta, {m.SCOPES_ID: record(m.SCOPES_ID, [pick("Scope 1")], "accepted")}) is False, field_id
        assert m.is_shown(f, {**blank, "suggestion": {"value": "x"}}, meta, {}), field_id  # a suggestion is a value
        assert m.is_shown(f, blank, {**meta, "revealed": [field_id]}, {}), field_id  # "Add an item"
    assert sorted([*MUST_APPEAR, *ONLY_WITH_A_VALUE]) == sorted(f["field_id"] for f in m.CATALOG)  # every row is in a list


def test_the_gas_lines_show_together_once_any_gas_has_a_value_or_one_is_added() -> None:
    """Sheet row 9 is one row ("one line per gas"): hidden while the documents are silent, and then every gas is a line
    of it, "Not mentioned" among the statuses (Claire, 20 Nov: never hide a gas once the row is there)."""

    ids = [f"gas:{g}" for g in ("co2", "ch4", "n2o", "hfcs", "pfcs", "sf6", "nf3")]
    blank = {i: m.new_record(i) for i in ids}
    meta = m.new_meta()
    assert not any(m.is_shown(field(i), blank[i], meta, blank) for i in ids)  # silent: the row is hidden
    one = {**blank, "gas:sf6": record("gas:sf6", "Declared absent", "accepted")}
    assert all(m.is_shown(field(i), one[i], meta, one) for i in ids)  # one value: all seven lines
    suggested = {**blank, "gas:co2": {**blank["gas:co2"], "suggestion": {"value": "Included"}}}
    assert all(m.is_shown(field(i), suggested[i], meta, suggested) for i in ids)
    added = {**meta, "revealed": ["gas:nf3"]}
    assert all(m.is_shown(field(i), blank[i], added, {}) for i in ids)  # "Add an item" on one line (no other record at all)
    rejected = {**blank, "gas:co2": record("gas:co2", None, "rejected")}
    assert all(m.is_shown(field(i), rejected[i], meta, rejected) for i in ids)  # a decision of any kind is a value
    other_field = {**blank, "scopes:covered": record("scopes:covered", [pick("Scope 1")], "accepted")}
    assert not any(m.is_shown(field(i), blank[i], meta, other_field) for i in ids)  # nothing else shows them


def test_the_instrument_row_shows_while_its_market_box_is_shown() -> None:
    f = field("scope2:instruments")
    blank = m.new_record(f["field_id"])
    assert m.is_shown(f, blank, m.new_meta(), {})  # Scopes covered holds nothing: all three scope boxes show (Q6)
    assert m.is_shown(f, blank, m.new_meta(), {m.SCOPES_ID: record(m.SCOPES_ID, [pick("Scope 2 market-based")], "edited")})
    assert not m.is_shown(f, blank, m.new_meta(), {m.SCOPES_ID: record(m.SCOPES_ID, [pick("Scope 2 location-based")], "edited")})


# --- Scopes covered decides the three scope boxes ---------------------------------------------------------------------

def shown(records: dict) -> dict[str, bool]:
    return {b["box"]: b["shown"] for b in m.page_boxes(records) if b["box"] in m.SCOPE_BOX_OPTION}


ALL = {"scope1": True, "scope2_location": True, "scope2_market": True}


def test_with_no_value_in_scopes_covered_every_scope_box_shows() -> None:
    assert shown({}) == ALL  # no record at all
    assert shown({m.SCOPES_ID: record(m.SCOPES_ID)}) == ALL  # a record with nothing in it
    assert shown({m.SCOPES_ID: record(m.SCOPES_ID, None, "rejected")}) == ALL  # rejected: nothing decided, nothing read
    assert shown({m.SCOPES_ID: {**record(m.SCOPES_ID, None, "pending"), "decision": {"status": "pending", "value": None}}}) == ALL
    assert shown({m.SCOPES_ID: record(m.SCOPES_ID, [], "accepted")}) == ALL  # an empty list is no value either
    assert all(b["shown"] for b in m.page_boxes({}))  # no other box is ever hidden


@pytest.mark.parametrize(("options", "expected"), [
    (["Scope 1"], {"scope1": True, "scope2_location": False, "scope2_market": False}),
    (["Scope 2 location-based"], {"scope1": False, "scope2_location": True, "scope2_market": False}),
    (["Scope 2 market-based"], {"scope1": False, "scope2_location": False, "scope2_market": True}),
    (["Scope 1", "Scope 2 market-based"], {"scope1": True, "scope2_location": False, "scope2_market": True}),
    (["Scope 1", "Scope 2 location-based", "Scope 2 market-based"], ALL),
    (["Scope 2"], {"scope1": False, "scope2_location": True, "scope2_market": True}),  # a stored "Scope 2" is both
    (["Scope 1", "Scope 2", "Scope 3"], ALL),
    (["Scope 3"], ALL),  # names no current scope: no value (ruling Q6)
    (["Not stated"], ALL),
])
def test_a_scope_box_is_shown_when_scopes_covered_includes_its_scope(options: list[str], expected: dict[str, bool]) -> None:
    assert shown({m.SCOPES_ID: record(m.SCOPES_ID, [pick(o) for o in options], "accepted")}) == expected
    assert shown({m.SCOPES_ID: record(m.SCOPES_ID, [pick(o) for o in options], "edited")}) == expected


def test_the_decision_beats_the_suggestion_and_an_undecided_suggestion_counts() -> None:
    suggestion = [pick("Scope 1"), pick("Scope 2 location-based")]
    undecided = {m.SCOPES_ID: record(m.SCOPES_ID, suggestion=suggestion)}
    assert shown(undecided) == {"scope1": True, "scope2_location": True, "scope2_market": False}  # the AI's reading, before a decision
    pending = {m.SCOPES_ID: {**record(m.SCOPES_ID, suggestion=suggestion), "decision": {"status": "pending", "value": None}}}
    assert shown(pending) == shown(undecided)
    decided = {m.SCOPES_ID: record(m.SCOPES_ID, [pick("Scope 2 market-based")], "accepted", suggestion)}
    assert shown(decided) == {"scope1": False, "scope2_location": False, "scope2_market": True}  # the reviewer's word wins
    rejected = {m.SCOPES_ID: record(m.SCOPES_ID, None, "rejected", suggestion)}
    assert shown(rejected) == ALL  # rejecting the suggestion leaves no value: all show again


# --- the base year (ruling Q7) --------------------------------------------------------------------------------------

def test_the_base_year_is_an_integer_from_1990_to_the_reporting_periods_end_year() -> None:
    f = field(m.BASE_YEAR_ID)
    assert f["kind"] == "year" and f["required"] is True and f["group"] == "base_year" and f["box"] == "base_year"
    for good, cleaned in ((1990, 1990), (2019, 2019), (2025, 2025), ("2019", 2019), (" 2019 ", 2019)):
        assert m.validate_value(f, good, max_year=2025) == cleaned
    for bad in (1989, 0, -2019, 2026, 99999, 19, "19", "1989", "2026", "20 19", "2019-01-01", "", "  ", None, 2019.0, 2019.5,
                True, False, [], {}, "two thousand"):
        with pytest.raises(m.MethodologyInvalid, match="^'Base year': "):
            m.validate_value(f, bad, max_year=2025)
    with pytest.raises(m.MethodologyInvalid, match="can't be before 1990"):
        m.validate_value(f, 1989, max_year=2025)
    with pytest.raises(m.MethodologyInvalid, match="can't be after 2025, the year the reporting period ends"):
        m.validate_value(f, 2026, max_year=2025)
    assert m.validate_value(f, datetime.now(UTC).year) == datetime.now(UTC).year  # no period: up to the current year
    with pytest.raises(m.MethodologyInvalid):
        m.validate_value(f, datetime.now(UTC).year + 1)


def test_the_latest_base_year_is_the_period_end_year_else_the_current_year() -> None:
    assert m.period_end_year({"reporting_period_end": date(2024, 6, 30)}) == 2024
    assert m.period_end_year({"reporting_period_end": "2023-12-31"}) == 2023
    now = datetime.now(UTC).year
    assert m.period_end_year({"reporting_period_end": None}) == now and m.period_end_year({}) == now
    assert m.period_end_year(None) == now and m.period_end_year({"reporting_period_end": "not a date"}) == now


def test_the_base_year_goes_through_accept_edit_and_revert_with_the_limit() -> None:
    f = field(m.BASE_YEAR_ID)
    suggested = {**m.new_record(m.BASE_YEAR_ID), "suggestion": {"value": 2019, "quote": "base year 2019"}}
    accepted = m.accept(suggested, f, ACTOR, NOW, 2025)
    assert accepted["decision"]["value"] == 2019 and m.status_of(accepted) == "accepted"
    with pytest.raises(m.MethodologyInvalid, match="after 2018"):
        m.accept(suggested, f, ACTOR, NOW, 2018)  # a suggestion past the period's end year can't be accepted
    edited = m.edit(accepted, f, "2020", ACTOR, NOW, 2025)
    assert edited["decision"]["value"] == 2020 and m.status_of(edited) == "edited"
    with pytest.raises(m.MethodologyInvalid):
        m.edit(accepted, f, 2030, ACTOR, NOW, 2025)
    assert m.revert(edited, f, ACTOR, NOW, 2025)["decision"]["value"] == 2019
    rejected = m.reject(suggested, f, "wrong year", ACTOR, NOW)
    assert m.revert(rejected, f, ACTOR, NOW, 2025)["decision"]["status"] == "pending"


def test_the_two_base_year_texts_are_plain_text() -> None:
    policy, restatement = field("base_year:policy"), field("base_year:restatement")
    assert (policy["kind"], policy["label"], policy["required"]) == ("text", "Recalculation policy", True)
    assert (restatement["kind"], restatement["label"], restatement["required"]) == (
        "text", "Restatement disclosed, with reason", False)
    assert m.validate_value(policy, "  Recalculate above 5%  ") == "Recalculate above 5%"
    assert m.validate_value(restatement, "") == ""
    with pytest.raises(m.MethodologyInvalid, match="too long"):
        m.validate_value(policy, "x" * 2001)


# --- the other sheet rows PR 1 touches ---------------------------------------------------------------------------------

def test_source_records_gain_other_with_the_companys_text_and_keep_free_additions() -> None:
    f = field("calculation:source_records")
    assert f["allowed"] == ["Utility invoices", "Meter readings", "Fuel cards", "Fuel receipts or logs", "Landlord reports",
                            "Lease agreements", "Other"]
    value = [pick("other", "Supplier statements"), pick("Utility invoices"), pick("Delivery notes")]
    assert m.validate_value(f, value) == [pick("Other", "Supplier statements"), pick("Utility invoices"), pick("Delivery notes")]
    with pytest.raises(m.MethodologyInvalid, match="chosen twice"):
        m.validate_value(f, [pick("Other", "a"), pick("OTHER", "b")])


def test_other_needs_the_companys_text() -> None:
    f = field("calculation:source_records")
    for blank in ("", "   "):
        with pytest.raises(m.MethodologyInvalid, match="write the company's own words for 'Other'"):
            m.validate_value(f, [pick("Utility invoices"), pick("Other", blank)])
    assert m.validate_value(f, [pick("Other", "Supplier statements")]) == [pick("Other", "Supplier statements")]


def test_legacy_scope_options_alone_are_no_value_and_beside_a_current_scope_are_ignored() -> None:
    for old in (["Not stated"], ["Scope 3"], ["Scope 3", "Not stated"]):
        assert shown({m.SCOPES_ID: record(m.SCOPES_ID, [pick(o) for o in old], "accepted")}) == ALL, old
        assert shown({m.SCOPES_ID: record(m.SCOPES_ID, suggestion=[pick(o) for o in old])}) == ALL, old
    mixed = {m.SCOPES_ID: record(m.SCOPES_ID, [pick("Scope 3"), pick("Scope 2 market-based")], "accepted")}
    assert shown(mixed) == {"scope1": False, "scope2_location": False, "scope2_market": True}
    assert shown({m.SCOPES_ID: record(m.SCOPES_ID, [pick("Scope 3"), pick("Scope 1")], "edited")}) == {
        "scope1": True, "scope2_location": False, "scope2_market": False}


def test_accepting_an_older_scopes_suggestion_drops_scope_3_and_not_stated_and_takes_the_rest() -> None:
    f = field(m.SCOPES_ID)
    older = {**m.new_record(m.SCOPES_ID), "suggestion": {"value": [pick("Scope 1", "S1"), pick("Scope 2", "S2"), pick("Scope 3")],
                                                         "quote": "q"}}
    accepted = m.accept(older, f, ACTOR, NOW)
    assert [e["option"] for e in accepted["decision"]["value"]] == ["Scope 1", "Scope 2 location-based", "Scope 2 market-based"]
    assert m.status_of(accepted) == "accepted"
    assert older["suggestion"]["value"][2] == pick("Scope 3")  # the stored suggestion is untouched
    assert accepted["suggestion"] == older["suggestion"]  # ... and so is the one on the returned record
    for only in ([pick("Scope 3")], [pick("Not stated")], [pick("Scope 3"), pick("Not stated")]):
        with pytest.raises(m.MethodologyConflict, match="nothing to accept"):  # 409, never 422
            m.accept({**older, "suggestion": {"value": only, "quote": "q"}}, f, ACTOR, NOW)
    with pytest.raises(m.MethodologyInvalid, match="Scope 3' can't be chosen"):  # a person's own save still refuses it
        m.edit(older, f, [pick("Scope 1"), pick("Scope 3")], ACTOR, NOW)


def test_the_acquisitions_leased_space_and_estimation_rows_already_exist_as_the_sheet_wants_them() -> None:
    """PRO-28 items 1, 2 and 5: confirmed, not built here."""

    acquisitions, leased = field("boundary:acquisitions"), field("boundary:leased_space")
    assert (acquisitions["kind"], acquisitions["required"], acquisitions["label"]) == ("text", False, "Acquisitions and divestitures")
    assert (leased["kind"], leased["required"], leased["label"]) == ("text", False, "Treatment of leased space")
    estimation = field("calculation:estimation")  # row 22: one entry per source type
    assert (estimation["kind"], estimation["required"]) == ("entry_list", False)
    two = [{"source_type": "Utility invoices", "method": "Average of the same month"},
           {"source_type": "Fuel cards", "method": "Spend divided by price"}]
    assert m.validate_value(estimation, two) == two
    with pytest.raises(m.MethodologyInvalid, match="appears twice"):
        m.validate_value(estimation, [two[0], {**two[1], "source_type": " utility  INVOICES "}])
    for field_id in ("boundary:acquisitions", "boundary:leased_space"):
        assert m.validate_value(field(field_id), "  Acquired Kent Cannery in March 2025  ") == "Acquired Kent Cannery in March 2025"
