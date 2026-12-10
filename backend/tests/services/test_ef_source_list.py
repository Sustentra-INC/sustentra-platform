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


def test_only_the_hub_is_available_and_the_rest_list_the_tables_they_will_supply() -> None:
    catalog = loader.source_catalog()
    assert {k: v["available"] for k, v in catalog.items() if not v["retired"]} == {
        HUB25: True, EGRID: False, GREEN_E: False, DESNZ: False}
    assert catalog[HUB25]["supplies"] == ["stationary", "mobile", "steam_heat", "electricity_location"]
    assert catalog[EGRID]["supplies"] == ["electricity_location"]
    assert catalog[GREEN_E]["supplies"] == ["electricity_residual"]
    assert {"stationary", "steam_heat", "electricity_location"} <= set(catalog[DESNZ]["supplies"])
    assert all(t in loader.TABLES for s in catalog.values() for t in s["supplies"])
    for source_id in (EGRID, GREEN_E, DESNZ):
        assert catalog[source_id]["data_file"] is None  # nothing loaded yet


def test_the_list_payload_has_no_edition_and_marks_availability() -> None:
    listed = {s["id"]: s for s in loader.emission_factor_sources()}
    assert not any("edition" in s for s in listed.values())
    assert listed[EGRID]["available"] is False and "source_sha256" not in listed[EGRID]
    assert listed[HUB25]["available"] is True and listed[HUB25]["stationary_fuel_count"] == 63


# --- retired sources ----------------------------------------------------------------------------------------------
def test_hub_2024_and_subpart_c_are_retired_still_load_and_are_not_offered() -> None:
    catalog = loader.source_catalog()
    assert catalog[HUB24]["retired"] and catalog[CFR]["retired"]
    assert HUB24 not in loader.OFFERED_SOURCE_IDS and CFR not in loader.OFFERED_SOURCE_IDS
    assert {s["id"] for s in loader.emission_factor_sources()} == set(NAMES)
    assert loader.emission_factor_source(HUB24).dataset.endswith("Hub 2024")  # still loads
    assert loader.emission_factor_source(CFR).stationary_fuel_types()
    assert ef_source.OFFERED_IDS == (HUB25,)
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
    ("EPA Hub 2025 (eGRID2023 rates)", "", None),  # eGRID beside the Hub is not a second source, but two years: not guessed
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
@pytest.mark.parametrize("database", ["eGRID2023", "Green-e Residual Mix", "2026 Government GHG Conversion Factors"])
def test_a_scope_that_accepted_only_an_unavailable_source_keeps_the_default_and_says_so(database: str) -> None:
    for scope in ef_source.SCOPES:
        chosen = ef_source.scope_choice({f"{ef_source.ROW_PREFIX[scope]}:a": row({"database": database})}, scope)
        assert chosen["source_id"] == HUB25 and chosen["origin"] == "default"
        assert chosen["flag"] == ef_source.NOT_LOADED and len(chosen["not_loaded"]) == 1
        assert ef_source.line_flag(chosen["flag"], chosen["origin"]) == ef_source.NOT_LOADED_FLAG
        assert {t["source_id"] for t in chosen["tables"].values()} == {HUB25}


def test_an_explicit_unavailable_source_id_is_never_chosen_either() -> None:
    chosen = ef_source.scope_choice({"factor:scope2:a": row({"database": "anything", "source_id": EGRID})}, "s2")
    assert chosen["source_id"] == HUB25 and chosen["flag"] == ef_source.NOT_LOADED and chosen["not_loaded"] == [EGRID]


def test_an_unavailable_source_cannot_be_loaded_or_picked_for_a_line() -> None:
    for source_id in (EGRID, GREEN_E, DESNZ):
        with pytest.raises(loader.EmissionFactorNotFoundError, match="not loaded yet"):
            loader.emission_factor_source(source_id)
        assert source_id not in ef_source.SOURCE_IDS and not loader.is_available(source_id)
    record = {ef_source.STREAM: {"decision": {"status": "accepted", "value": EGRID, "reason": "why"}}}
    assert ef_source.line_override(record) is None  # the line follows its scope


def test_per_table_the_first_accepted_source_that_supplies_it_and_is_available_wins() -> None:
    records = {"factor:scope2:a": row({"database": "eGRID2023"}),  # listed, not loaded: skipped
               "factor:scope2:b": row({"database": "EPA Hub 2024"}),
               "factor:scope2:c": row({"database": "EPA Hub 2025"})}
    chosen = ef_source.scope_choice(records, "s2")
    assert chosen["source_id"] == HUB24 and chosen["row"] == "factor:scope2:b"
    assert chosen["tables"] == {"electricity_location": {"source_id": HUB24, "origin": "methodology", "flag": None},
                                "steam_heat": {"source_id": HUB24, "origin": "methodology", "flag": None}}
    assert chosen["not_loaded"] == [EGRID] and chosen["flag"] == ef_source.NOT_LOADED
    assert chosen["other_source_ids"] == [HUB25]
    # a source that does not supply a table is passed over for it when a later accepted one does
    mixed = ef_source.scope_choice({"factor:scope1:a": row({"database": "40 CFR Part 98 Subpart C"}),
                                    "factor:scope1:b": row({"database": "EPA Hub 2025"})}, "s1")
    assert mixed["tables"]["stationary"]["source_id"] == CFR and mixed["tables"]["mobile"]["source_id"] == HUB25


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


def test_accepting_only_listed_but_unloaded_sources_changes_no_number() -> None:
    baseline = _figures(_recalculate(None))
    for database in ("eGRID2023", "Green-e Residual Mix", "UK Government GHG Conversion Factors"):
        records = {f"{prefix}:a": row({"database": database}) for prefix in ef_source.ROW_PREFIX.values()}
        response = _recalculate(ef_source.choice_from_records(records))
        assert _figures(response) == baseline
        assert response["ef_sources_used"]["scopes"]["scope2_location"][0]["id"] == HUB25


def test_an_engagement_with_hub_2025_accepted_calculates_as_one_with_nothing_accepted() -> None:
    records = {f"{prefix}:a": row({"database": "EPA GHG Emission Factors Hub", "edition": "2025"})
               for prefix in ef_source.ROW_PREFIX.values()}
    assert _figures(_recalculate(ef_source.choice_from_records(records))) == _figures(_recalculate(None))


def test_an_engagement_on_retired_hub_2024_keeps_its_hub_2024_numbers() -> None:
    records = {f"{prefix}:a": row({"database": "EPA GHG Emission Factors Hub", "edition": "2024"})
               for prefix in ef_source.ROW_PREFIX.values()}
    response = _recalculate(ef_source.choice_from_records(records))
    used = response["ef_sources_used"]["scopes"]["scope2_location"]
    assert [u["id"] for u in used] == [HUB24] and not any("edition" in u for u in used)
    # the retired source is still named in the line options so its label can be shown
    assert HUB24 in [o["id"] for o in response["ef_sources"]["options"]]
    assert _figures(response) != _figures(_recalculate(None))  # Hub 2024's own electricity rates, as before


def test_the_response_lists_sources_without_an_edition() -> None:
    response = _recalculate(None)
    options = response["ef_sources"]["options"]
    assert options == [{"id": HUB25, "label": NAMES[HUB25]}]
    assert response["ef_sources_used"]["scopes"]["scope1"] in ([], [{"id": HUB25, "label": NAMES[HUB25]}])
