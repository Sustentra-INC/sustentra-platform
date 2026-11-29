"""BE-1: team_initials_for and the pure parts of services/engagement_setup (no database)."""

from __future__ import annotations

import pytest

from backend.app.services.engagement_setup import (
    SetupSettingsError,
    derive_initials,
    normalize_setup_settings,
    present_settings,
    team_initials_for,
)

SETTINGS = {"engagementTeam": [
    {"id": "a" * 32, "name": "Dana Reyes", "initials": "DX", "email": "dana@v.test"},
    {"name": "M. Osei", "login": "mosei"},  # old shape
    {"id": "b" * 32, "name": "Dana Reyes", "initials": "DY", "email": "other@v.test"},
]}


def test_initials_lookup_email_first_then_name_then_derived() -> None:
    assert team_initials_for(SETTINGS, email="DANA@v.test", name="Someone Else") == "DX"
    assert team_initials_for(SETTINGS, email="mosei") == "MO"  # old login matches
    assert team_initials_for(SETTINGS, name="Dana Reyes") == "DX"  # first exact name
    assert team_initials_for(SETTINGS, name="dana reyes") == "DR"  # not exact: derived
    assert team_initials_for(SETTINGS, email="jo.smith@x.test") == "JS"
    assert team_initials_for(None, name="Zoe Eclair") == "ZE"
    assert team_initials_for({}) == ""


def test_derive_initials() -> None:
    assert derive_initials("Dana") == "D"
    assert derive_initials("  mary  jane  watson ") == "MW"
    assert derive_initials("Łukasz Ørsted") == "ŁØ"
    assert derive_initials("李雷") == "李"
    assert derive_initials("123 Smith") == "S"
    assert derive_initials("1234") == ""
    assert derive_initials(None) == ""


def test_normalize_is_pure_and_drops_the_derived_field() -> None:
    out = normalize_setup_settings({"materialityThresholdPct": 5, "materialityThreshold": "5"})
    assert out == {"materialityThreshold": "5%"}
    with pytest.raises(SetupSettingsError) as err:
        normalize_setup_settings({"engagementTeam": [{"name": "A", "initials": "J3"}]})
    assert err.value.code == "team_initials_invalid"


def test_present_leaves_settings_without_these_keys_alone() -> None:
    assert present_settings({"dataScope": "x"}, "e1") == {"dataScope": "x"}
    assert present_settings(None, "e1") == {}
