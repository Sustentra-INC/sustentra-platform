"""Build the 40 CFR Part 98 Subpart C emission factor JSON and the fuel key map.

Reads the eCFR versioner XML of Subpart C (Table C-1: default CO2 factor and HHV by fuel; Table
C-2: default CH4 and N2O factors in kg per mmBtu) and writes
``reference-data/emission-factors/epa_40cfr98_subpart_c.json`` in the same shape as the Hub JSON's
``stationary_combustion`` rows, plus ``reference-data/emission-factors/fuel_key_map.json``, which
lists every fuel of the three sources (Hub 2025, Hub 2024, Subpart C) with the key it maps to.

Nothing is invented: a Subpart C fuel gets a factor only from the Table C-1 row it is listed in
and the Table C-2 row that covers it. Table C-2 states CH4 and N2O per category ("Petroleum
Products (All fuel types in Table C-1)"); the category a fuel falls under is read off the Table C-1
section it sits in (``C2_BY_C1_SECTION``) and is written on the row. CH4 and N2O are converted from
kg to g per mmBtu with exact decimal arithmetic so they sit in the Hub's units.

Usage:
    python backend/scripts/build_subpart_c_reference.py
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
EF_DIR = REPO_ROOT / "reference-data" / "emission-factors"
SOURCE = EF_DIR / "source" / "ecfr-40cfr98-subpartC-2026-11-25.xml"
OUT = EF_DIR / "epa_40cfr98_subpart_c.json"
KEY_MAP_OUT = EF_DIR / "fuel_key_map.json"
HUB_2025_JSON = EF_DIR / "epa_ghg_emission_factors_hub_2025.json"
HUB_2024_JSON = EF_DIR / "epa_ghg_emission_factors_hub_2024.json"

DATASET = "EPA 40 CFR Part 98 Subpart C (eCFR as of 2026-11-25)"
SOURCE_IDS = ("epa_ghg_hub_2025", "epa_ghg_hub_2024", "epa_40cfr98_subpart_c")

# Table C-1 fuel name (footnote marks and "(dry basis)" removed) -> the Hub 2025 fuel name.
# Spelling and capitalisation differ between the two; every other C-1 name is identical.
C1_TO_HUB: dict[str, str] = {
    "Subbituminous": "Sub-bituminous",
    "Mixed (Commercial sector)": "Mixed (Commercial Sector)",
    "Mixed (Industrial coking)": "Mixed (Industrial Coking)",
    "Mixed (Industrial sector)": "Mixed (Industrial Sector)",
    "Mixed (Electric Power sector)": "Mixed (Electric Power Sector)",
    "Natural gas (Weighted U.S. Average)": "Natural Gas",
    "Natural gas": "Natural Gas",
    "Petroleum Coke": "Petroleum Coke (Solid)",
    "Wood and Wood Residuals (dry basis)": "Wood and Wood Residuals",
    "Wood and Wood Residuals": "Wood and Wood Residuals",
    "Liquefied petroleum gases (LPG)": "Liquefied Petroleum Gases (LPG)",
    "Ethanol": "Ethanol (100%)",
}

# Table C-1 section header -> the Table C-2 row whose category covers the fuels listed under it.
# (Wood and Wood Residuals has its own C-2 row; "Natural Gas", "Fuel Gas", "Blast Furnace Gas" and
# "Coke Oven Gas" are named rows; see C2_BY_FUEL.)
C2_BY_C1_SECTION: dict[str, str] = {
    "Coal and coke": "Coal and Coke (All fuel types in Table C-1)",
    "Natural gas": "Natural Gas",
    "Petroleum products—liquid": "Petroleum Products (All fuel types in Table C-1)",
    "Petroleum products—solid": "Petroleum Products (All fuel types in Table C-1)",
    "Petroleum products—gaseous": "Petroleum Products (All fuel types in Table C-1)",
    "Other fuels—solid": "Other Fuels—Solid",
    "Other fuels—gaseous": "",  # each fuel is a named C-2 row
    "Biomass fuels—solid": "Biomass Fuels—Solid (All fuel types in Table C-1, except wood and wood residuals)",
    "Biomass fuels—gaseous": "Biomass Fuels—Gaseous (All fuel types in Table C-1)",
    "Biomass Fuels—Liquid": "Biomass Fuels—Liquid (All fuel types in Table C-1)",
}
C2_BY_FUEL: dict[str, str] = {
    "Blast Furnace Gas": "Blast Furnace Gas",
    "Coke Oven Gas": "Coke Oven Gas",
    "Fuel Gas": "Fuel Gas",
    "Wood and Wood Residuals": "Wood and wood residuals",
}

# Where reading Table C-2 by its C-1 section gives a different answer than the Hub's table.
C2_NOTES: dict[str, str] = {
    "Petroleum Coke (Solid)": "Table C-1 lists Petroleum Coke under 'Petroleum products - solid', so Table C-2's "
                              "'Petroleum Products (All fuel types in Table C-1)' row applies: CH4 3 g and N2O 0.6 g per "
                              "mmBtu. The Hub's Table 1 puts it under 'Other Fuels - Solid' (CH4 32 g, N2O 4.2 g).",
}

UNIT_AFTER_SLASH = {"mmBtu/short ton": "short ton", "mmBtu/scf": "scf", "mmBtu/gallon": "gallon"}


def slug(name: str) -> str:
    """The fuel key: lower-case ASCII, runs of other characters become one underscore."""

    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


# --- reading the XML --------------------------------------------------------------------
def _text(node: ET.Element) -> str:
    """Cell text with <sup> exponents as ^{..}; <sub> and other tags flattened."""

    parts: list[str] = [node.text or ""]
    for child in node:
        inner = "".join(child.itertext())
        parts.append(f"^{{{inner}}}" if child.tag == "sup" else inner)
        parts.append(child.tail or "")
    return " ".join("".join(parts).split())


def _name(text: str) -> str:
    """Fuel name without footnote marks ("Propane ^{1}")."""

    return re.sub(r"\s*\^\{\d+\}$", "", text).strip()


def _number(text: str) -> Decimal:
    """'73.96', '102.41.', '9.95 ^{3}' or '1.1 × 10^{−02}' (also '10−^{03}') -> Decimal."""

    value = text.replace("−", "-").replace("×", "x").rstrip(".").strip()
    sci = re.fullmatch(r"([\d.]+)\s*x\s*10\s*(-?)\s*\^?\{?(-?)(\d+)\}?", value)
    if sci:
        sign = "-" if "-" in (sci.group(2), sci.group(3)) else ""
        return Decimal(sci.group(1)) * Decimal(10) ** int(sign + sci.group(4))
    value = re.sub(r"\s*\^\{\d+\}$", "", value)  # footnote mark on a plain number
    if not re.fullmatch(r"\d+(\.\d+)?", value):
        raise ValueError(f"not a number: {text!r}")
    return Decimal(value)


def _table(root: ET.Element, label: str) -> list[list[str]]:
    for div in root.iter("DIV9"):
        if div.get("N", "").startswith(label + " "):
            body = div.find(".//TBODY")
            if body is None:
                raise ValueError(f"{label}: no table body")
            return [[_text(td) for td in tr.findall("TD")] for tr in body.findall("TR")]
    raise ValueError(f"{label} not found")


def _footnotes(root: ET.Element, label: str) -> dict[int, str]:
    """The table's footnotes ("<sup>3</sup> Use of this default HHV ...") by number, and the unnumbered
    note under it as number 0."""

    for div in root.iter("DIV9"):
        if div.get("N", "").startswith(label + " "):
            out: dict[int, str] = {}
            for td in div.findall(".//TFOOT//TD"):
                sup = td.find("sup")
                text = _text(td)
                match = re.match(r"\^\{(\d+)\}\s*(.*)", text)
                if match and sup is not None:
                    out[int(match.group(1))] = match.group(2)
                else:
                    out[0] = text
            return out
    raise ValueError(f"{label} not found")


def _marks(text: str) -> list[int]:
    return [int(n) for n in re.findall(r"\^\{(\d+)\}", text)]


def _float(value: Decimal) -> float:
    return float(value)


def read_table_c1(root: ET.Element) -> list[dict[str, Any]]:
    rows = _table(root, "Table C-1")
    out: list[dict[str, Any]] = []
    section: str | None = None
    unit: str | None = None
    for index, cells in enumerate(rows, start=1):
        if len(cells) != 3:
            raise ValueError(f"Table C-1 row {index}: unexpected layout {cells}")
        if cells[1] in UNIT_AFTER_SLASH:  # a section header carries the HHV unit
            section, unit = cells[0], UNIT_AFTER_SLASH[cells[1]]
            continue
        assert section is not None and unit is not None
        marks = _marks(cells[0]) + _marks(cells[1])  # footnote marks on the name and on the HHV
        name = _name(cells[0])
        if name.startswith("("):  # "(Weighted U.S. Average)" qualifies the section's only fuel
            name = f"{section} {name}"
        out.append({
            "c1_name": name, "section": section, "unit": unit, "row": index,
            "hhv": _number(cells[1]), "co2": _number(cells[2]),
            "hhv_text": cells[1], "co2_text": cells[2], "marks": marks,
        })
    return out


def read_table_c2(root: ET.Element) -> dict[str, dict[str, Any]]:
    rows = _table(root, "Table C-2")
    out: dict[str, dict[str, Any]] = {}
    for index, cells in enumerate(rows, start=1):
        if len(cells) != 3:
            raise ValueError(f"Table C-2 row {index}: unexpected layout {cells}")
        label = re.sub(r"\^\{\d+\}$", "", cells[0]).strip()
        out[label] = {"row": index, "ch4": _number(cells[1]), "n2o": _number(cells[2]),
                      "ch4_text": cells[1], "n2o_text": cells[2]}
    return out


def _c2_for(hub_name: str, section: str, c2: dict[str, dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    label = C2_BY_FUEL.get(hub_name) or C2_BY_C1_SECTION[section]
    for key, row in c2.items():
        if key.lower() == label.lower():
            return key, row
    raise ValueError(f"no Table C-2 row {label!r} for {hub_name!r}")


# --- building -------------------------------------------------------------------------
def build(source: Path) -> dict[str, Any]:
    root = ET.fromstring(source.read_text(encoding="utf-8"))
    c1 = read_table_c1(root)
    c2 = read_table_c2(root)
    c2_raw_labels = [" ".join(_text(td) for td in tr.findall("TD")[:1]) for tr in
                     next(d for d in root.iter("DIV9") if d.get("N", "").startswith("Table C-2 ")).find(".//TBODY")]
    c1_notes, c2_notes = _footnotes(root, "Table C-1"), _footnotes(root, "Table C-2")
    hub_2025 = json.loads(HUB_2025_JSON.read_text(encoding="utf-8"))
    hub_names = {r["fuel_type"] for r in hub_2025["stationary_combustion"]}
    hub_category = {r["fuel_type"]: r["category"] for r in hub_2025["stationary_combustion"]}

    by_name: dict[str, dict[str, Any]] = {}
    for entry in c1:
        hub_name = C1_TO_HUB.get(entry["c1_name"], entry["c1_name"])
        by_name.setdefault(hub_name, {"primary": None, "listings": []})["listings"].append((hub_name, entry))

    rows: list[dict[str, Any]] = []
    for hub_name, grouped in by_name.items():
        listings = [entry for _, entry in grouped["listings"]]
        # Ethanol is listed twice (petroleum products - liquid, and biomass fuels - liquid) with the
        # same HHV and CO2 factor. The biomass listing is the primary one, as in the Hub; the
        # petroleum listing keeps its own C-2 category on the row so no information is lost.
        primary = next((e for e in listings if e["section"].lower().startswith("biomass")), listings[0]) \
            if len(listings) > 1 else listings[0]
        for other in listings:
            if other is not primary and (other["hhv"], other["co2"]) != (primary["hhv"], primary["co2"]):
                raise ValueError(f"{hub_name}: duplicate Table C-1 listings disagree")
        c2_label, c2_row = _c2_for(hub_name, primary["section"], c2)
        ch4_g = c2_row["ch4"] * 1000
        n2o_g = c2_row["n2o"] * 1000
        row: dict[str, Any] = {
            "fuel_type": hub_name,
            "source_fuel_name": primary["c1_name"],
            # The Hub's own category string for the fuel, so pickers that filter on it work for every
            # source; Subpart C's own section heading is kept in "c1_section".
            "category": hub_category.get(hub_name, primary["section"]),
            "c1_section": primary["section"],
            "heat_content_hhv": {"value": _float(primary["hhv"]), "unit": f"mmBtu per {primary['unit']}"},
            "per_energy": {"co2_kg_per_mmbtu": _float(primary["co2"]), "ch4_g_per_mmbtu": _float(ch4_g),
                           "n2o_g_per_mmbtu": _float(n2o_g)},
            "per_unit": None,  # Subpart C publishes no per-physical-unit factor; none is derived here
            "published": {  # the Table C-2 values as published, kg per mmBtu, and their text
                "ch4_kg_per_mmbtu": _float(c2_row["ch4"]), "n2o_kg_per_mmbtu": _float(c2_row["n2o"]),
                "table_c1_text": {"hhv": primary["hhv_text"], "co2": primary["co2_text"]},
                "table_c2_text": {"ch4": c2_row["ch4_text"], "n2o": c2_row["n2o_text"]},
            },
            "c2_category": c2_label,
            "source": {"table": "Table C-1", "row": primary["row"]},
            "source_ch4_n2o": {"table": "Table C-2", "row": c2_row["row"]},
        }
        notes = [{"table": "Table C-1", "footnote": n, "text": c1_notes[n]} for n in primary["marks"]]
        c2_marks = _marks(next(k for k in c2_raw_labels if k.lower().startswith(c2_label.lower())))
        notes += [{"table": "Table C-2", "footnote": n, "text": c2_notes[n]} for n in c2_marks]
        if c2_label.startswith("Coal"):
            notes.append({"table": "Table C-2", "footnote": None, "text": c2_notes[0]})
        row["notes"] = notes
        if hub_name in C2_NOTES:
            row["c2_note"] = C2_NOTES[hub_name]
        extra = [e for e in listings if e is not primary]
        if extra:
            alt_label, alt_row = _c2_for(hub_name, extra[0]["section"], c2)
            row["also_listed"] = [{
                "source": {"table": "Table C-1", "row": e["row"]}, "section": e["section"],
                "note": "Same HHV and CO2 factor. Under this heading Table C-2 would apply "
                        f"{alt_label!r}: CH4 {_float(alt_row['ch4'] * 1000)} g and N2O "
                        f"{_float(alt_row['n2o'] * 1000)} g per mmBtu. Not used: the Hub classes Ethanol (100%) as biomass.",
            } for e in extra]
        rows.append(row)

    unknown = [r["fuel_type"] for r in rows if r["fuel_type"] not in hub_names]
    return {
        "dataset": DATASET,
        "source_file": source.name,
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "sheet": "Table C-1 and Table C-2 of Subpart C",
        "gwp_set": None,
        "units": {
            "stationary_combustion": "per_energy: kg CO2 / g CH4 / g N2O per mmBtu (Table C-2 kg values x 1000); "
                                     "heat_content_hhv: mmBtu per physical unit; per_unit: not published",
        },
        "subpart_c_only_fuels": unknown,
        "stationary_combustion": rows,
        "mobile_co2": [], "mobile_on_road_gasoline": [], "mobile_on_road_other": [], "mobile_non_road": [],
        "electricity": [], "steam_heat": [], "gwp": [], "gwp_refrigerant_blends": [],
    }


def build_key_map(subpart_c: dict[str, Any]) -> dict[str, Any]:
    """Every fuel of each source and the key it maps to. The key is the slug of the Hub 2025 name."""

    hub_2025 = json.loads(HUB_2025_JSON.read_text(encoding="utf-8"))
    hub_2024 = json.loads(HUB_2024_JSON.read_text(encoding="utf-8"))
    sources = {"epa_ghg_hub_2025": hub_2025, "epa_ghg_hub_2024": hub_2024, "epa_40cfr98_subpart_c": subpart_c}
    fuels: dict[str, dict[str, Any]] = {}
    by_source: dict[str, list[dict[str, Any]]] = {}
    for source_id, data in sources.items():
        listing: list[dict[str, Any]] = []
        for row in data["stationary_combustion"]:
            key = slug(row["fuel_type"])
            entry = fuels.setdefault(key, {"fuel_key": key, "canonical_name": row["fuel_type"], "sources": {}})
            entry["sources"][source_id] = {
                "name": row.get("source_fuel_name", row["fuel_type"]),
                "table": row["source"]["table"], "row": row["source"]["row"],
            }
            listing.append({"name": row.get("source_fuel_name", row["fuel_type"]), "fuel_key": key})
        by_source[source_id] = listing
    only_in = {
        key: sorted(entry["sources"]) for key, entry in fuels.items() if len(entry["sources"]) < len(SOURCE_IDS)
    }
    return {
        "description": "Maps each stationary fuel of the three emission factor sources to one fuel key. "
                       "A fuel a source does not list has no entry for it: no factor is invented.",
        "key_rule": "fuel_key = the Hub 2025 fuel name, lower-case, runs of non-alphanumeric characters as one underscore",
        "source_ids": list(SOURCE_IDS),
        "fuel_counts": {source_id: len(listing) for source_id, listing in by_source.items()},
        "fuels": sorted(fuels.values(), key=lambda f: f["fuel_key"]),
        "by_source": by_source,
        "only_in_some_sources": only_in,
        "unmapped": [],  # a fuel with no key; none: every fuel of every source has one
    }


def main(argv: list[str]) -> int:
    source = Path(argv[1]) if len(argv) > 1 else SOURCE
    data = build(source)
    OUT.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    KEY_MAP_OUT.write_text(json.dumps(build_key_map(data), indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT.name}: {len(data['stationary_combustion'])} fuels; {KEY_MAP_OUT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
