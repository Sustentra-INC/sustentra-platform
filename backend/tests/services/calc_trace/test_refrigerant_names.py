"""One rule for a written refrigerant name, and staging's figure and line key for every name it read as one gas."""

from __future__ import annotations

import pytest

from backend.app.domain.refrigerants import read_refrigerant
from backend.tests.services.calc_trace.test_blend_decisions import KC_PLANT, T, run, scope1

# (the name written, the gas it is read as, its family)
ONE_GAS = [
    ("100% HFC-134a", "HFC-134a", "hfc"), ("SF6 100%", "SF6", "sf6"), ("R-410A, 25 lb", "R-410A", "blend"),
    ("HFC-227ea (FM-200)", "HFC-227ea", "hfc"), ("Puron (R-410A)", "R-410A", "blend"),
    ("SF6 sulfur hexafluoride", "SF6", "sf6"), ("Freon 22", "HCFC-22", "hcfc"),
    ("CF4 (R-14)", "PFC-14", "pfc"), ("R-116", "R-116", "pfc"), ("R-218", "R-218", "pfc"),
    ("R-410A (50% HFC-32 / 50% HFC-125)", "R-410A", "blend"), ("R-404A 10% leak", "R-404A", "blend"),
    ("R-402A (HFC-125, HCFC-22, propane)", "R-402A", "blend"), ("Propane", "Propane", "other"),
    ("R-1234yf (HFO-1234yf)", "R-1234yf", "other"),
]
OUTSIDE = ["R-22/CFC-12", "R-290/R-600a"]
# (the name written, the parts that rule out one entered GWP)
MIXTURES = [
    ("R-22/R-410A", ("HCFC-22",)), ("HCFC-22/HFC-134a", ("HCFC-22",)), ("R-290/HFC-134a", ("R-290 (propane)",)),
    ("Halon 1301 and HFC-227ea", ("Halon 1301",)), ("50% HFC-32 / 50% HFC-125", ()), ("R-32/125 (50/50)", ()),
    ("R134a/R-404A", ()), ("R-404A+507A", ()), ("R-23/R-116", ()), ("HFC-32/HFO-1234yf", ()),
    ("R-410A (HFC-32, HFC-134a)", ()),
]
# (name, staging's AR5 t CO2e for 1,000 lb, staging's line key): every name in the repo's fixtures and the review's
# examples that staging read as one HFC, PFC, SF6, NF3 or listed blend and had a figure for.
AS_ON_STAGING = [
    ('100% HFC-134a', 589.670081, 's1:fugitive:hfc-134a:fac-kc01'),
    ('CF4 (R-14)', 3007.3174131, 's1:fugitive:pfc-14:fac-kc01'),
    ('FM-200', 1519.5344395, 's1:fugitive:hfc-227ea:fac-kc01'),
    ('FM200', 1519.5344395, 's1:fugitive:hfc-227ea:fac-kc01'),
    ('HFC-125', 1437.8878129, 's1:fugitive:hfc-125:fac-kc01'),
    ('HFC-134', 508.02345440000005, 's1:fugitive:hfc-134:fac-kc01'),
    ('HFC-134a', 589.670081, 's1:fugitive:hfc-134a:fac-kc01'),
    ('HFC-143', 148.77829736, 's1:fugitive:hfc-143:fac-kc01'),
    ('HFC-143a', 2177.243376, 's1:fugitive:hfc-143a:fac-kc01'),
    ('HFC-152', 7.25747792, 's1:fugitive:hfc-152:fac-kc01'),
    ('HFC-152a', 62.59574706, 's1:fugitive:hfc-152a:fac-kc01'),
    ('HFC-161', 1.81436948, 's1:fugitive:hfc-161:fac-kc01'),
    ('HFC-227ea', 1519.5344395, 's1:fugitive:hfc-227ea:fac-kc01'),
    ('HFC-227ea (FM-200)', 1519.5344395, 's1:fugitive:hfc-227ea:fac-kc01'),
    ('HFC-23', 5624.5453880000005, 's1:fugitive:hfc-23:fac-kc01'),
    ('HFC-236cb', 548.8467677, 's1:fugitive:hfc-236cb:fac-kc01'),
    ('HFC-236ea', 603.2778521, 's1:fugitive:hfc-236ea:fac-kc01'),
    ('HFC-236fa', 3655.9545022, 's1:fugitive:hfc-236fa:fac-kc01'),
    ('HFC-245ca', 324.77213692000004, 's1:fugitive:hfc-245ca:fac-kc01'),
    ('HFC-245fa', 389.18225346, 's1:fugitive:hfc-245fa:fac-kc01'),
    ('HFC-32', 307.08203449, 's1:fugitive:hfc-32:fac-kc01'),
    ('HFC-365mfc', 364.68826548000004, 's1:fugitive:hfc-365mfc:fac-kc01'),
    ('HFC-41', 52.61671492, 's1:fugitive:hfc-41:fac-kc01'),
    ('HFC-43-10mee', 748.4274105000001, 's1:fugitive:hfc-43-10mee:fac-kc01'),
    ('HFC134a', 589.670081, 's1:fugitive:hfc-134a:fac-kc01'),
    ('HFC23', 5624.5453880000005, 's1:fugitive:hfc-23:fac-kc01'),
    ('NF3', 7302.837157, 's1:fugitive:nf3:fac-kc01'),
    ('PFC-116', 5034.875307, 's1:fugitive:pfc-116:fac-kc01'),
    ('PFC-14', 3007.3174131, 's1:fugitive:pfc-14:fac-kc01'),
    ('Puron', 872.71171988, 's1:fugitive:r-410a:fac-kc01'),
    ('Puron (R-410A)', 872.71171988, 's1:fugitive:r-410a:fac-kc01'),
    ('R-134a', 589.670081, 's1:fugitive:hfc-134a:fac-kc01'),
    ('R-32', 307.08203449, 's1:fugitive:hfc-32:fac-kc01'),
    ('R-402A', 862.7326877400001, 's1:fugitive:r-402a:fac-kc01'),
    ('R-404A', 1788.51471491, 's1:fugitive:r-404a:fac-kc01'),
    ('R-404A 10% leak', 1788.51471491, 's1:fugitive:r-404a:fac-kc01'),
    ('R-410A', 872.71171988, 's1:fugitive:r-410a:fac-kc01'),
    ('R-410A (50% HFC-32 / 50% HFC-125)', 872.71171988, 's1:fugitive:r-410a:fac-kc01'),
    ('R-410A, 25 lb', 872.71171988, 's1:fugitive:r-410a:fac-kc01'),
    ('R-424A', 1407.95071648, 's1:fugitive:r-424a:fac-kc01'),
    ('R-508A', 5264.84663859, 's1:fugitive:r-508a:fac-kc01'),
    ('SF6', 10659.420695, 's1:fugitive:sf6:fac-kc01'),
    ('SF6 100%', 10659.420695, 's1:fugitive:sf6:fac-kc01'),
    ('SF6 sulfur hexafluoride', 10659.420695, 's1:fugitive:sf6:fac-kc01'),
]


@pytest.mark.parametrize("written,gas,family", ONE_GAS)
def test_one_gas_or_a_listed_blend_is_that_gas(written: str, gas: str, family: str) -> None:
    found = read_refrigerant(written)
    assert found is not None and (found.name, found.family) == (gas, family)


@pytest.mark.parametrize("written", OUTSIDE)
def test_only_gases_outside_the_seven_are_excluded(written: str) -> None:
    found = read_refrigerant(written)
    assert found is not None and found.outside and found.name == written


@pytest.mark.parametrize("written,barred", MIXTURES)
def test_any_other_list_of_gases_is_a_mixture(written: str, barred: tuple[str, ...]) -> None:
    found = read_refrigerant(written)
    assert found is not None and (found.family, found.barred) == ("mixture", barred)


@pytest.mark.parametrize("written,total,key", AS_ON_STAGING)
def test_the_ar5_figure_and_line_key_are_stagings(written: str, total: float, key: str) -> None:
    response = run((written, KC_PLANT), gwp_set="AR5")
    assert scope1(response) == pytest.approx(total, rel=1e-12)
    assert [ln["key"] for ln in response["calculation_lines"] if ln["counts_toward"] == "fugitive"] == [key]


@pytest.mark.parametrize("written", ["R-22/R-410A", "HCFC-22/HFC-134a"])
def test_an_entered_gwp_is_not_counted_where_a_part_is_outside_scope(written: str) -> None:
    asked = run((written, KC_PLANT))
    [item] = [n for n in asked["needs_input"] if n["key"] == written.upper()]
    assert item["kind"] == "refrigerant_record" and "HCFC-22" in item["message"]
    entered = run((written, KC_PLANT), gwps={written: {"value": 2000, "gwp_set": "AR6"}})
    assert entered["categories"]["fugitive_refrigerants"] is None
    [item] = [n for n in entered["needs_input"] if n["key"] == written.upper()]
    assert item["kind"] == "refrigerant_gwp_not_used" and "(2,000) is not counted" in item["message"]


def test_a_mixture_without_such_a_part_counts_the_entered_gwp() -> None:
    entered = run(("HFC-32/HFO-1234yf", KC_PLANT), gwps={"HFC-32/HFO-1234yf": {"value": 500, "gwp_set": "AR6"}})
    assert scope1(entered) == pytest.approx(T * 500)
