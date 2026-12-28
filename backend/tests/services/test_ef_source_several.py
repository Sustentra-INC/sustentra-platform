"""Flags 70 and 80: one accepted Methodology row that names several emission factor sources. Fictional data only.

The table lists each wording, what it read as before this change ("before"), the sources now accepted and the names
mentioned but not taken."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import ef_source

H25, H24, EG, GE = "epa_ghg_hub_2025", "epa_ghg_hub_2024", "egrid_2023", "green_e_residual_mix_2025"
UK, CFR = "desnz_ghg_conversion_2026", "epa_40cfr98_subpart_c"

WORDINGS: list[tuple[str, str | None, tuple[str, ...], tuple[str | None, ...]]] = [
    # one source
    ("2025 GHG Emission Factors Hub", H25, (H25,), ()),
    ("EPA Hub 2025", H25, (H25,), ()),
    ("EPA Hub 2024", H24, (H24,), ()),
    ("EPA Hub", None, (), ()),
    ("eGRID2023", EG, (EG,), ()),
    ("eGRID", EG, (EG,), ()),
    ("EPA eGRID 2023", EG, (EG,), ()),
    ("eGRID2021", None, (), ()),
    ("eGRID2023 (June 2025)", None, (EG,), ()),
    ("eGRID2023 (released January 2025)", None, (EG,), ()),
    ("eGRID2023, January 2025", None, (EG,), ()),
    ("eGRID2023 rev 1 (June 2025)", None, (EG,), ()),
    ("Green-e residual mix", GE, (GE,), ()),
    ("2025 Green-e Residual Mix Emissions Rates (2023 Data)", GE, (GE,), ()),
    ("Residual mix", GE, (GE,), ()),
    ("DEFRA 2026", UK, (UK,), ()),
    ("40 CFR Part 98 Subpart C", CFR, (CFR,), ()),
    # the Hub describing itself: only the Hub
    ("EPA GHG Emission Factors Hub 2025 (Table 6, eGRID)", H25, (H25,), ()),
    ("EPA GHG Emission Factors Hub 2025 (Table 6, eGRID2023)", None, (H25,), ()),
    ("EPA Hub 2025 (eGRID2023 rates)", None, (H25,), ()),
    ("EPA Hub 2025 using eGRID2023", None, (H25,), ()),
    ("EPA Hub 2025, eGRID subregions", H25, (H25,), ()),
    ("EPA Hub (eGRID2023)", None, (), ()),
    # not clear whether eGRID is a source: the Hub as before, and eGRID reported
    ("EPA Hub 2025, eGRID", H25, (H25,), (EG,)),
    ("EPA Hub 2025 and eGRID", H25, (H25,), (EG,)),  # taking it would empty location-based electricity
    ("EPA Hub 2025 Table 6 eGRID2023", None, (H25,), (EG,)),
    ("EPA Hub 2025, Table 6, eGRID2023", None, (H25,), (EG,)),
    ("eGRID factors as published in the EPA Hub 2025", H25, (H25,), (None,)),
    ("EPA Hub 2025, not eGRID2023", None, (H25,), (EG,)),
    ("EPA Hub 2025 (and eGRID2023 for electricity)", None, (H25,), (EG,)),
    ("EPA Hub, eGRID 2025", H25, (H25,), (None,)),
    ("EPA Hub 2025 and eGRID2021", None, (H25,), (None,)),
    ("EPA Hub and eGRID2023", None, (), (None, EG)),
    # the Hub and eGRID, each listed
    ("EPA GHG Emission Factors Hub 2025 and eGRID2023", None, (H25, EG), ()),
    ("2025 GHG Emission Factors Hub; eGRID2023", None, (H25, EG), ()),
    ("EPA Hub 2025 / eGRID2023", None, (H25, EG), ()),
    ("eGRID2023 + EPA Hub 2025", None, (H25, EG), ()),
    ("EPA Hub 2025 for fuels and eGRID2023 for electricity", None, (H25, EG), ()),
    ("Electricity: eGRID2023; Fuels: EPA Hub 2025", None, (H25, EG), ()),
    ("EPA Hub 2024 and eGRID2023", None, (H24, EG), ()),
    # Green-e beside others
    ("EPA Hub 2025 and Green-e residual mix", H25, (H25, GE), ()),
    ("EPA GHG Emission Factors Hub 2024; Green-e residual mix", H24, (H24, GE), ()),
    ("2025 GHG Emission Factors Hub and 2025 Green-e Residual Mix Emissions Rates (2023 Data)", None, (H25, GE), ()),
    ("EPA Hub 2025 with Green-e residual mix for market-based", H25, (H25, GE), ()),
    ("EPA Hub 2025 and residual mix", H25, (H25, GE), ()),
    ("EPA Hub and Green-e residual mix", None, (), (None, GE)),
    ("eGRID2023 and Green-e residual mix", GE, (EG, GE), ()),
    ("eGRID2023 (June 2025) and Green-e residual mix", GE, (EG, GE), ()),
    ("Green-e residual mix, eGRID subregions", GE, (GE,), ()),
    ("Green e residual mix (eGRID subregions)", GE, (GE,), ()),
    ("EPA Hub 2025, eGRID2023 and Green-e residual mix", None, (H25, EG, GE), ()),
    ("EPA Hub 2025 and no Green-e residual mix", H25, (H25,), (GE,)),
    ("EPA Hub 2025 Green-e", H25, (H25,), (GE,)),
    ("40 CFR 98 and Green-e residual mix", CFR, (CFR, GE), ()),
    ("Green-e and DESNZ", None, (GE, UK), ()),
    # 40 CFR 98
    ("40 CFR 98 and eGRID2023", CFR, (CFR, EG), ()),
    ("40 CFR Part 98 (stationary), eGRID (electricity)", CFR, (CFR, EG), ()),
    ("Hub 2025 and 40 CFR 98", None, (CFR, H25), ()),
    ("EPA Hub 2025 (from 40 CFR 98 Table C-1)", None, (), (CFR, H25)),
    # a source that would compete with the one already read is not added
    ("EPA Hub 2024, DEFRA for UK sites", H24, (H24,), (UK,)),
    ("40 CFR 98 Subpart C; DEFRA", CFR, (CFR,), (UK,)),
    ("EPA Hub 2025 and DEFRA 2026", None, (H25, UK), ()),
    ("eGRID2023 and DEFRA 2026", None, (EG, UK), ()),
]


@pytest.mark.parametrize("words, before, taken, left", WORDINGS)
def test_each_wording(words: str, before: str | None, taken: tuple[str, ...], left: tuple[str | None, ...]) -> None:
    named = ef_source.sources_named(words)
    assert named.taken == taken
    assert tuple(source_id for source_id, _ in named.not_taken) == left


def _row(value: dict[str, Any]) -> dict[str, Any]:
    return {"decision": {"status": "accepted", "value": value}}


def _choice(scope: str, *values: dict[str, Any]) -> dict[str, Any]:
    return ef_source.scope_choice(
        {f"{ef_source.ROW_PREFIX[scope]}:{i}": _row(v) for i, v in enumerate(values)}, scope)


@pytest.mark.parametrize("words, before, taken, left", [w for w in WORDINGS if w[1] not in (None, GE)])
@pytest.mark.parametrize("scope", ef_source.SCOPES)
def test_no_table_that_had_a_source_loses_or_moves_it(
        scope: str, words: str, before: str, taken: tuple[str, ...], left: tuple[str | None, ...]) -> None:
    then = _choice(scope, {"database": "x", "source_id": before})["tables"]
    now = _choice(scope, {"database": words})["tables"]
    for table, held in then.items():
        if held["source_id"] and ef_source.source_supplies(before, table):
            assert now[table]["source_id"] == before, table


def test_the_hub_and_egrid_in_one_row_wait_for_a_pick_on_the_line() -> None:
    chosen = _choice("s2", {"database": "EPA GHG Emission Factors Hub 2025 and eGRID2023"})
    assert chosen["accepted_source_ids"] == [H25, EG]
    assert chosen["tables"]["electricity_location"]["flag"] == ef_source.SEVERAL
    assert chosen["tables"]["steam_heat"]["source_id"] == H25
    assert ef_source.table_source(chosen, "electricity_location", EG) == (EG, None, None)


def test_egrid_and_green_e_in_one_row_give_both_scope_2_figures() -> None:
    chosen = _choice("s2", {"database": "eGRID2023 and Green-e residual mix"})
    assert chosen["accepted_source_ids"] == [EG, GE]
    assert chosen["tables"]["electricity_location"]["source_id"] == EG


def test_what_was_not_taken_is_an_open_item_unless_another_row_accepted_it() -> None:
    only = {"s2": _choice("s2", {"database": "EPA Hub 2025, eGRID"})}
    assert [(i["kind"], i["key"], i["ef_source"]) for i in ef_source.not_taken_items(only)] == [
        ("ef_source_not_taken", f"ef_source_not_taken:s2:{EG}", EG)]
    assert only["s2"]["accepted_source_ids"] == [H25]
    both = {"s2": _choice("s2", {"database": "EPA Hub 2025, eGRID"}, {"database": "eGRID2023"})}
    assert ef_source.not_taken_items(both) == []
    unread = {"s2": _choice("s2", {"database": "EPA Hub and eGRID2023"})}
    assert unread["s2"]["accepted_source_ids"] == [] and len(ef_source.not_taken_items(unread)) == 2


def test_a_picked_source_id_is_kept_and_the_words_may_add_to_it() -> None:
    assert _choice("s2", {"database": "x", "source_id": H25})["accepted_source_ids"] == [H25]
    assert _choice("s2", {"database": "Green-e residual mix", "source_id": H25})["accepted_source_ids"] == [H25]
    assert _choice("s2", {"database": "EPA Hub 2025 and Green-e residual mix", "source_id": H25})[
        "accepted_source_ids"] == [H25, GE]


def test_two_rows_accepting_the_hub_and_egrid_and_green_e_wait_for_a_pick() -> None:
    # before, "eGRID2023 and Green-e" read as Green-e alone, so the Hub row's electricity rates were used
    chosen = _choice("s2", {"database": "EPA Hub 2025"}, {"database": "eGRID2023 and Green-e residual mix"})
    assert chosen["accepted_source_ids"] == [H25, EG, GE]
    assert chosen["tables"]["electricity_location"]["flag"] == ef_source.SEVERAL
