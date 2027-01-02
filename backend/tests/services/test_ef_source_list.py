"""PRO-7 A1: the emission factor source list (``reference-data/emission-factors/sources.json``), Claire's four sources.

Fictional data only. Checks the list and its names, the retired sources, ``normalise`` with the new names, a stored
edition being ignored, an unavailable source never giving a number, and that no existing engagement's figures move."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from backend.app.reference import emission_factor_loader as loader
from backend.app.services import ef_source, methodology_review as m
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.services.calc_trace.recalc_scenarios import REGIONS, mixed_store
from backend.tests.services.test_calculation_lines import KC, STL
from backend.tests.services.test_engagement_recalculation_service import _own




HUB25, HUB24, CFR = "epa_ghg_hub_2025", "epa_ghg_hub_2024", "epa_40cfr98_subpart_c"
EGRID, GREEN_E, DESNZ = "egrid_2023", "green_e_residual_mix_2025", "desnz_ghg_conversion_2026"
NAMES = {  # Claire's order
    HUB25: "2025 GHG Emission Factors Hub",
    GREEN_E: "2025 Green-e Residual Mix Emissions Rates (2023 Data)",
    EGRID: "eGRID2023",
    DESNZ: "2026 Government GHG Conversion Factors for Company Reporting",
}
EF_DIR = Path(loader.SOURCES_PATH).parent


def row(value: dict[str, Any], status: str = "accepted") -> dict[str, Any]:
    return {"decision": {"status": status, "value": value}}


# --- the list and its names -------------------------------------------------------------------------------------
def test_the_list_holds_claires_four_sources_named_by_their_file_names() -> None:
    offered = [s for s in loader.source_catalog().values() if not s["retired"]]
    assert {s["id"]: s["name"] for s in offered} == NAMES
    for source in offered:
        stems = {Path(f["name"]).stem for f in source["files"]}
        assert source["name"] in stems  # the name is exactly a file name without its extension
        assert all(len(f["sha256"]) == 64 for f in source["files"])
    assert loader.DEFAULT_SOURCE_ID == HUB25
    assert [s["name"] for s in loader.emission_factor_sources()] == list(NAMES.values())
    assert [f["name"] for f in loader.source_catalog()[HUB25]["files"]] == [
        "2025 GHG Emission Factors Hub.pdf", "2025 GHG Emission Factors Hub.xlsx"]


def test_the_hub_workbook_digest_in_the_list_is_the_committed_workbook() -> None:
    xlsx = next(f for f in loader.source_catalog()[HUB25]["files"] if f["name"].endswith(".xlsx"))
    committed = EF_DIR / "source" / "ghg-emission-factors-hub-2025.xlsx"
    assert xlsx["sha256"] == hashlib.sha256(committed.read_bytes()).hexdigest()


def test_the_hub_egrid_and_green_e_are_available_and_desnz_lists_the_tables_it_will_supply() -> None:
    catalog = loader.source_catalog()
    assert {k: v["available"] for k, v in catalog.items() if not v["retired"]} == {
        HUB25: True, EGRID: True, GREEN_E: True, DESNZ: False}
    assert catalog[HUB25]["supplies"] == ["stationary", "mobile", "steam_heat", "electricity_location"]
    assert catalog[EGRID]["supplies"] == ["electricity_location"]
    assert catalog[GREEN_E]["supplies"] == ["electricity_residual"]
    assert {"stationary", "steam_heat", "electricity_location"} <= set(catalog[DESNZ]["supplies"])
    assert all(t in loader.TABLES for s in catalog.values() for t in s["supplies"])
    assert catalog[DESNZ]["data_file"] is None  # nothing loaded yet


def test_the_list_payload_keeps_a_deprecated_year_and_marks_availability() -> None:
    listed = {s["id"]: s for s in loader.emission_factor_sources()}
    assert {k: v["edition"] for k, v in listed.items()} == {HUB25: "2025", GREEN_E: "2025", EGRID: "2023", DESNZ: "2026"}
    assert listed[DESNZ]["available"] is False and "source_sha256" not in listed[DESNZ]
    assert listed[EGRID]["available"] is True and listed[EGRID]["source_sha256"] == listed[EGRID]["files"][0]["sha256"]
    assert listed[HUB25]["available"] is True and listed[HUB25]["stationary_fuel_count"] == 63


# --- retired sources ----------------------------------------------------------------------------------------------
def test_hub_2024_and_subpart_c_are_retired_still_load_and_are_not_offered() -> None:
    catalog = loader.source_catalog()
    assert catalog[HUB24]["retired"] and catalog[CFR]["retired"]
    assert HUB24 not in loader.OFFERED_SOURCE_IDS and CFR not in loader.OFFERED_SOURCE_IDS
    assert {s["id"] for s in loader.emission_factor_sources()} == set(NAMES)
    assert loader.emission_factor_source(HUB24).dataset.endswith("Hub 2024")  # still loads
    assert loader.emission_factor_source(CFR).stationary_fuel_types()
    assert ef_source.OFFERED_IDS == (HUB25, GREEN_E, EGRID)
    assert HUB24 in ef_source.SOURCE_IDS and CFR in ef_source.SOURCE_IDS


def test_an_engagement_that_accepted_a_retired_source_still_calculates_on_it() -> None:
    records = {"factor:scope1:a": row({"database": "EPA GHG Emission Factors Hub", "edition": "2024"}),
               "factor:scope2:b": row({"database": "EPA Hub 2024"})}
    chosen = ef_source.choice_from_records(records)
    assert chosen["s1"]["source_id"] == HUB24 and chosen["s2"]["source_id"] == HUB24
    assert chosen["s1"]["origin"] == "methodology" and chosen["s1"]["flag"] is None
    explicit = ef_source.scope_choice({"factor:scope1:a": row({"database": "x", "source_id": CFR})}, "s1")
    assert explicit["source_id"] == CFR and explicit["origin"] == "methodology"


# --- normalise with the new names -----------------------------------------------------------------------------
@pytest.mark.parametrize("database, edition, expected", [
    ("eGRID2023", "", EGRID),
    ("EPA eGRID", "2023", EGRID),
    ("US EPA eGRID, 2023 data (January 2025)", "", None),  # a year that is not the loaded edition: not guessed
    ("eGRID2021", "", None),
    ("Green-e Residual Mix Emissions Rates", "", GREEN_E),
    ("2025 Green-e Residual Mix Emissions Rates (2023 Data)", "", GREEN_E),
    ("Residual mix", "", GREEN_E),
    ("Green e residual mix, eGRID subregions", "", GREEN_E),  # eGRID beside Green-e is not a second source
    ("DESNZ", "2026", DESNZ),
    ("UK Government GHG Conversion Factors for Company Reporting", "", DESNZ),
    ("2026 Government GHG Conversion Factors for Company Reporting", "", DESNZ),
    ("BEIS conversion factors", "", DESNZ),
    ("DEFRA", "2026", DESNZ),
    ("DEFRA", "2023", None),
    ("DESNZ UK conversion factors, October 2024", "", None),
    ("2025 GHG Emission Factors Hub", "", HUB25),
    ("EPA Hub 2025", "", HUB25),
    ("EPA Hub 2025 (eGRID2023 rates)", "", HUB25),  # eGRID describes the Hub, and its year is its own
    ("EPA Hub 2025 and DEFRA 2026", "", None),  # two sources: ambiguous
    ("Green-e and DESNZ", "", None),
    ("EPA GHG Emission Factors Hub", "2024", HUB24),  # as before
    ("40 CFR Part 98 Subpart C", "", CFR),
])
def test_normalise_knows_the_new_names(database: str, edition: str, expected: str | None) -> None:
    assert ef_source.normalise(database, edition) == expected


# --- an edition is ignored ------------------------------------------------------------------------------------------
def test_a_factor_row_has_no_edition_part_and_a_stored_edition_is_accepted_and_ignored() -> None:
    field = m.row_field("factor:scope1:abcd1234")
    assert field is not None
    assert [p["key"] for p in field["parts"]] == ["database", "source_id"]
    assert m.blank_value("factor:scope1:abcd1234") == {"database": ""}
    assert m.validate_value(field, {"database": "EPA Hub"}) == {"database": "EPA Hub"}
    # no part keeps the edition: it is joined to the company's words once, so the row still names the same source
    stored = m.validate_value(field, {"database": "EPA Hub", "edition": "2024"})
    assert stored == {"database": "EPA Hub 2024"} and "edition" not in stored
    assert ef_source.normalise(stored["database"]) == HUB24
    assert m.validate_value(field, {"database": "EPA Hub 2024", "edition": "2024"}) == {"database": "EPA Hub 2024"}
    assert m.validate_value(field, {"database": "EPA Hub", "edition": ""}) == {"database": "EPA Hub"}
    with_source = m.validate_value(field, {"database": "EPA Hub", "edition": "2024", "source_id": HUB25})
    assert with_source == {"database": "EPA Hub 2024", "source_id": HUB25}
    for retired_or_pending in (HUB24, CFR, EGRID, GREEN_E, DESNZ):  # a stored id stays valid
        assert m.validate_value(field, {"database": "x", "source_id": retired_or_pending})["source_id"] == retired_or_pending
    with pytest.raises(m.MethodologyInvalid):
        m.validate_value(field, {"database": "x", "source_id": "nope"})


def test_a_stored_edition_still_decides_which_source_an_accepted_row_named() -> None:
    # an existing engagement accepted "EPA Hub" + edition 2024: its numbers must not move to the default
    stored = {"factor:scope1:a": row({"database": "EPA GHG Emission Factors Hub", "edition": "2024"})}
    assert ef_source.choice_from_records(stored)["s1"]["source_id"] == HUB24
    new = {"factor:scope1:a": row({"database": "EPA GHG Emission Factors Hub 2024"})}
    assert ef_source.choice_from_records(new)["s1"]["source_id"] == HUB24


# --- an unavailable source never gives a number -----------------------------------------------------------------------
@pytest.mark.parametrize("database", ["DESNZ", "2026 Government GHG Conversion Factors"])
def test_a_scope_that_accepted_only_an_unavailable_source_has_no_source_and_says_so(database: str) -> None:
    for scope in ef_source.SCOPES:
        chosen = ef_source.scope_choice({f"{ef_source.ROW_PREFIX[scope]}:a": row({"database": database})}, scope)
        assert chosen["source_id"] is None and chosen["origin"] == "methodology"
        assert chosen["flag"] == ef_source.NOT_LOADED and len(chosen["not_loaded"]) == 1
        assert ef_source.line_flag(chosen["flag"]) == ef_source.NOT_LOADED_FLAG
        assert {t["source_id"] for t in chosen["tables"].values()} == {None}
        assert all("isn't available in Sustentra yet" in t["message"] for t in chosen["tables"].values())


def test_an_explicit_unavailable_source_id_is_never_replaced() -> None:
    chosen = ef_source.scope_choice({"factor:scope2:a": row({"database": "anything", "source_id": DESNZ})}, "s2")
    assert chosen["source_id"] is None and chosen["flag"] == ef_source.NOT_LOADED and chosen["not_loaded"] == [DESNZ]


def test_an_unavailable_source_cannot_be_loaded_or_picked_for_a_line() -> None:
    for source_id in (DESNZ,):
        with pytest.raises(loader.EmissionFactorNotFoundError, match="not loaded yet"):
            loader.emission_factor_source(source_id)
        assert source_id not in ef_source.SOURCE_IDS and not loader.is_available(source_id)
    record = {ef_source.STREAM: {"decision": {"status": "accepted", "value": DESNZ, "reason": "why"}}}
    assert ef_source.line_override(record) is None  # the line follows its scope


def test_per_table_only_one_accepted_source_is_used_and_several_wait_for_a_pick() -> None:
    records = {"factor:scope2:a": row({"database": "DESNZ"}),
               "factor:scope2:b": row({"database": "EPA Hub 2024"}),
               "factor:scope2:c": row({"database": "EPA Hub 2025"})}
    chosen = ef_source.scope_choice(records, "s2")
    assert chosen["source_id"] is None and chosen["flag"] == ef_source.SEVERAL
    assert chosen["accepted_source_ids"] == [DESNZ, HUB24, HUB25] and chosen["not_loaded"] == [DESNZ]
    assert {t["source_id"] for t in chosen["tables"].values()} == {None}
    # a source that does not supply a table is passed over for it when a later accepted one does
    mixed = ef_source.scope_choice({"factor:scope1:a": row({"database": "40 CFR Part 98 Subpart C"}),
                                    "factor:scope1:b": row({"database": "EPA Hub 2025"})}, "s1")
    assert mixed["tables"]["stationary"]["source_id"] is None and mixed["tables"]["mobile"]["source_id"] == HUB25


# --- existing engagements' numbers do not change ------------------------------------------------------------------------
MIXED = {"grid_regions": REGIONS}


def _recalculate(choice: dict[str, Any] | None) -> dict[str, Any]:
    store = mixed_store()
    engagement: dict[str, Any] = {
        "id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
        "settings": {"facilities": [KC, STL], "recalculation": MIXED}}
    if choice is not None:
        engagement["methodology_ef_sources"] = choice
    return EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None)


def _figures(response: dict[str, Any]) -> Any:
    return json.dumps({"totals": response["scope_totals"], "categories": response["categories"]},
                      sort_keys=True, default=str)


def test_accepting_only_listed_but_unloaded_sources_leaves_the_figures_empty() -> None:
    for database in ("DESNZ", "UK Government GHG Conversion Factors"):
        records = {f"{prefix}:a": row({"database": database}) for prefix in ef_source.ROW_PREFIX.values()}
        response = _recalculate(ef_source.choice_from_records(records))
        assert all(v is None for v in response["scope_totals"].values()), database
        assert response["ef_sources_used"]["scopes"]["scope2_location"] == []
        assert response["ef_sources"]["scopes"]["s2"]["tables"]["electricity_location"]["source_id"] is None


def test_an_engagement_with_hub_2025_accepted_calculates_on_it() -> None:
    records = {f"{prefix}:a": row({"database": "EPA GHG Emission Factors Hub", "edition": "2025"})
               for prefix in ef_source.ROW_PREFIX.values()}
    assert _figures(_recalculate(ef_source.choice_from_records(records))) == _figures(_recalculate(None))


def test_an_engagement_on_retired_hub_2024_keeps_its_hub_2024_numbers() -> None:
    records = {f"{prefix}:a": row({"database": "EPA GHG Emission Factors Hub", "edition": "2024"})
               for prefix in ef_source.ROW_PREFIX.values()}
    response = _recalculate(ef_source.choice_from_records(records))
    used = response["ef_sources_used"]["scopes"]["scope2_location"]
    assert [u["id"] for u in used] == [HUB24] and [u["edition"] for u in used] == ["2024"]  # deprecated, not empty
    # the retired source is still named in the line options so its label can be shown
    assert HUB24 in [o["id"] for o in response["ef_sources"]["options"]]
    assert _figures(response) != _figures(_recalculate(None))  # Hub 2024's own electricity rates, as before


def test_the_response_lists_sources_with_a_deprecated_year_that_prints_cleanly() -> None:
    response = _recalculate(None)  # the fixture's accepted Hub 2025
    options = response["ef_sources"]["options"]
    assert options[0] == {"id": HUB25, "label": NAMES[HUB25], "edition": "2025"}  # never "": the client prints (edition)
    assert [o["id"] for o in options] == [HUB25, HUB24, CFR]  # PRO-162: and what a stationary line can be moved to
    assert all(o["edition"] for o in options)


# --- review of #603 ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("database, edition, expected", [
    # a mention of a family that is not loaded yet beside a loaded one must not change the mapping
    ("EPA GHG Emission Factors Hub 2024; Green-e residual mix", "", HUB24),
    ("EPA Hub 2024, DEFRA for UK sites", "", HUB24),
    ("40 CFR 98 Subpart C; DEFRA", "", CFR),
    ("EPA GHG Emission Factors Hub", "2025 (eGRID2023 subregions, DESNZ for UK)", None),  # two years: as before
    ("EPA Hub 2025, eGRID", "", HUB25),
    ("Hub 2025 and 40 CFR 98", "", None),  # two loaded sources are still ambiguous
    ("Green-e and DESNZ", "", None),  # two unloaded, none loaded
])
def test_only_a_loaded_source_can_make_text_ambiguous(database: str, edition: str, expected: str | None) -> None:
    assert ef_source.normalise(database, edition) == expected
    assert ef_source.names_several(database, edition) is (expected is None and database in (
        "Hub 2025 and 40 CFR 98", "Green-e and DESNZ"))


def test_a_table_only_one_accepted_source_supplies_needs_no_pick() -> None:
    records = {"factor:scope2:a": row({"database": "40 CFR Part 98 Subpart C"}),
               "factor:scope2:b": row({"database": "EPA Hub 2024"})}
    chosen = ef_source.scope_choice(records, "s2")
    assert chosen["source_id"] == HUB24 and chosen["row"] == "factor:scope2:b" and chosen["other_source_ids"] == [CFR]
    both = ef_source.scope_choice({"factor:scope1:a": row({"database": "EPA Hub 2024"}),
                                   "factor:scope1:b": row({"database": "40 CFR Part 98 Subpart C"})}, "s1")
    assert both["source_id"] is None and both["flag"] == ef_source.SEVERAL
    response = _recalculate(ef_source.choice_from_records(records))
    assert response["categories"]["purchased_electricity_location_based"] is not None


def test_saving_a_row_without_an_edition_keeps_the_year_the_row_was_decided_with() -> None:
    from datetime import UTC, datetime

    from backend.app.services.request_service import Actor

    field = m.row_field("factor:scope1:abcd1234")
    assert field is not None
    actor = Actor(user_id="u1", name="Ada Admin", login="ada@acme.test")
    now = datetime(2026, 12, 10, 9, 30, tzinfo=UTC)
    # a row decided before the Year column was dropped, then saved again by a client that sends no edition
    row0 = m.new_row("factor:scope1:abcd1234", actor, now)
    decided = m.edit(row0, field, {"database": "EPA Hub", "edition": "2024"}, actor, now)  # stored: "EPA Hub 2024"
    legacy = {**decided, "decision": {**decided["decision"], "value": {"database": "EPA Hub", "edition": "2024"}}}
    saved = m.edit(legacy, field, {"database": "EPA Hub", "source_id": HUB24}, actor, now)
    assert saved["decision"]["value"] == {"database": "EPA Hub 2024", "source_id": HUB24}
    assert ef_source.normalise(saved["decision"]["value"]["database"]) == HUB24
    record = {"decision": {"status": "accepted", "value": {"database": "EPA Hub", "edition": "2024"}},
              "history": [], "value_history": []}
    carried = m._carry_edition(record, field, {"database": "EPA Hub"})
    assert carried == {"database": "EPA Hub", "edition": "2024"}
    assert m.validate_value(field, carried) == {"database": "EPA Hub 2024"}  # still Hub 2024
    reworded = m._carry_edition(record, field, {"database": "EPA GHG Emission Factors Hub", "source_id": HUB24})
    assert ef_source.normalise(m.validate_value(field, reworded)["database"]) == HUB24
    # words that name a source by themselves, or that no year would make a source of, do not take the old year
    assert m._carry_edition(record, field, {"database": "DESNZ"}) == {"database": "DESNZ"}
    assert m._carry_edition(record, field, {"database": "Our own factors"}) == {"database": "Our own factors"}
    assert m._carry_edition(record, field, {"database": "EPA Hub", "edition": ""}) == {"database": "EPA Hub", "edition": ""}
    assert m._carry_edition({"decision": None}, field, {"database": "EPA Hub"}) == {"database": "EPA Hub"}
    # a suggestion nobody has decided yet carries its year too
    suggested = {"decision": None, "suggestion": {"value": {"database": "EPA Hub", "edition": "2024"}}}
    assert m._carry_edition(suggested, field, {"database": "EPA Hub"}) == {"database": "EPA Hub", "edition": "2024"}
    edited = m.edit({**row0, **suggested}, field, {"database": "EPA Hub"}, actor, now)
    assert edited["decision"]["value"] == {"database": "EPA Hub 2024"}


def test_a_stored_row_and_a_read_that_joins_the_year_are_the_same_row() -> None:
    from backend.app.services import methodology_prefill as mp

    stored = {"database": "U.S. EPA GHG Emission Factors Hub", "edition": "2024"}
    joined = {"database": "U.S. EPA GHG Emission Factors Hub 2024"}
    assert mp.same_row_value("factor:scope1", stored, joined) and mp.same_row_value("factor:scope1", joined, stored)
    assert not mp.same_row_value("factor:scope1", stored, {"database": "U.S. EPA GHG Emission Factors Hub 2023"})
    assert mp.same_source("factor:scope1", stored, {"database": "U.S. EPA GHG Emission Factors Hub 2023"})


def test_an_accepted_source_that_is_not_loaded_is_an_open_item_and_flags_the_line() -> None:
    only = ef_source.choice_from_records({"factor:scope2:a": row({"database": "DESNZ"})})
    items = ef_source.not_loaded_items(only)
    assert [i["message"] for i in items] == [f"{NAMES[DESNZ]} isn't available in Sustentra yet."]
    assert ef_source.line_flag(only["s2"]["flag"]) == ef_source.NOT_LOADED_FLAG
    # an unloaded source beside a loaded one is still one of two accepted: the system does not pick the loaded one
    after = ef_source.choice_from_records({"factor:scope1:a": row({"database": "DESNZ", "source_id": GREEN_E}),
                                           "factor:scope1:b": row({"database": "EPA Hub 2024"})})
    assert after["s1"]["tables"]["stationary"]["source_id"] == HUB24  # a residual mix has no stationary table
    assert after["s1"]["origin"] == "methodology"
    response = _recalculate(only)
    assert response["ef_sources"]["open_items"][0]["kind"] == "ef_source_not_loaded"
    assert ef_source.not_loaded_items(ef_source.no_choice()) == []


# --- the database names (Claire, 16 Dec 2026) ----------------------------------------------------------------------

def test_the_five_database_names_are_shown_word_for_word() -> None:
    names = {s["name"] for s in ef_source.source_catalog().values()}
    assert {"2025 GHG Emission Factors Hub", "eGRID2023", "2025 Green-e Residual Mix Emissions Rates (2023 Data)",
            "2026 Government GHG Conversion Factors for Company Reporting"} <= names
    assert loader.GWP_DATABASE == "GWP (Global-Warming-Potential) Values (August 2024)"
    ref = loader.load_emission_factor_reference()
    assert ref.dataset == "2025 GHG Emission Factors Hub"


def test_a_gwp_citation_names_a_place_the_file_has() -> None:
    """The GWP file is one unnumbered table (AR4, AR5, AR6 columns): never "Table 11" or a row under its name. A blend is
    not in it, so a blend keeps the Hub's own table and row."""

    ref = loader.load_emission_factor_reference()
    gases = [r["formula"] for r in ref.data["gwp"] if r.get("formula")]
    assert {"CO2", "CH4", "N2O", "SF6"} <= set(gases)
    for gas in gases:
        source = ref.gwp(gas, source="stationary_combustion").source
        assert source.startswith(loader.GWP_DATABASE + ", ") and source.endswith(", AR5")
        assert "Table" not in source and "row" not in source
    for gas in ("CO2", "CH4", "N2O"):
        for gwp_set in ("AR4", "AR6"):
            source = ref.gwp(gas, gwp_set, "stationary_combustion").source
            assert source.startswith(loader.GWP_DATABASE + ", ") and source.endswith(f", {gwp_set}")
            assert "Table" not in source and "row" not in source
    for row in ref.data["gwp_refrigerant_blends"]:
        source = ref.gwp(row["ashrae"]).source
        assert source.startswith("2025 GHG Emission Factors Hub, Table 12, row ") and not source.startswith(loader.GWP_DATABASE)


def test_the_new_names_map_to_their_sources_and_old_labels_still_do() -> None:
    for text, expected in (
        ("2025 GHG Emission Factors Hub", "epa_ghg_hub_2025"),
        ("EPA GHG Emission Factors Hub 2025", "epa_ghg_hub_2025"),
        ("eGRID2023", "egrid_2023"),
        ("2025 Green-e Residual Mix Emissions Rates (2023 Data)", "green_e_residual_mix_2025"),
        ("Green-e residual mix", "green_e_residual_mix_2025"),
        ("2026 Government GHG Conversion Factors for Company Reporting", "desnz_ghg_conversion_2026"),
    ):
        assert ef_source.normalise(text) == expected, text


def test_a_stored_old_label_reads_as_the_new_name() -> None:
    assert (ef_source.current_name("EPA GHG Emission Factors Hub 2025, Table 6, row 353")
            == "2025 GHG Emission Factors Hub, Table 6, row 353")
    assert ef_source.current_name("EPA GHG Emission Factors Hub 2024") == "EPA GHG Emission Factors Hub 2024"
    assert ef_source.current_name("ZIP 12207 (eGRID2023)") == "ZIP 12207 (eGRID2023)"
    assert ef_source.current_name("2025 GHG Emission Factors Hub") == "2025 GHG Emission Factors Hub"


def test_gas_names_are_worded_as_the_gwp_file_words_them() -> None:
    ref = loader.load_emission_factor_reference()
    for gwp_set in ("AR4", "AR5", "AR6"):
        assert ref.gwp("CH4", gwp_set, "stationary_combustion").source.endswith(f", Methane – non-fossil (CH4), {gwp_set}")
    for gas, name in (("PFC-318", "PFC-C-318 (PFC-318)"), ("PFC-31-10", "PFC-31-10 (n-C4F10)"),
                      ("PFC-41-12", "PFC-41-12 (n-C5F12)"), ("PFC-51-14", "PFC-51-14 (n-C6F14)")):
        assert ref.gwp(gas, source="stationary_combustion").source == f"{loader.GWP_DATABASE}, {name}, AR5"


@pytest.mark.parametrize("database", [
    "40 CFR 98 and eGRID2023", "40 CFR Part 98 Subpart C; eGRID2023", "EPA eGRID2023 / 40 CFR 98",
    "40 CFR Part 98 (stationary), eGRID (electricity)", "EPA 40 CFR Part 98 Table C-1 and C-2, EPA eGRID 2023"])
def test_naming_egrid_beside_40_cfr_98_still_reads_as_40_cfr_98(database: str) -> None:
    """eGRID has no fuel factors: loading it must not empty a Scope 1 figure worked on 40 CFR 98."""

    assert ef_source.normalise(database) == "epa_40cfr98_subpart_c"
    assert not ef_source.names_several(database)


def test_egrid_alone_reads_as_egrid() -> None:
    assert ef_source.normalise("eGRID2023") == ef_source.EGRID


def test_a_scope_1_row_offers_the_spec_sources_only_and_keeps_what_is_saved() -> None:
    def offered(group: str) -> list[str]:
        field = m.row_field(f"{group}:abcd1234")
        assert field is not None
        return next(p for p in field["parts"] if p["key"] == "source_id")["allowed"]

    assert offered("factor:scope1") == ["epa_ghg_hub_2025", "epa_ghg_hub_2024", "epa_40cfr98_subpart_c"]
    assert offered("factor:scope2") == list(ef_source.OFFERED_IDS)
    # a Scope 1 row that already names another source still validates, so saving it changes nothing
    field = m.row_field("factor:scope1:abcd1234")
    assert field is not None
    saved = {"database": "eGRID2023", "source_id": EGRID}
    assert m.validate_value(field, saved) == saved
