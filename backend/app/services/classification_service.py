from __future__ import annotations

import fnmatch
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .document_shape import narrative_ghg_document_type, usage_rows
from ..reference.vocabulary_loader import (
    VocabularyLibrary,
    VocabularyVariant,
    load_default_vocabulary_library,
    load_vocabulary_library,
)


# --- content cues -----------------------------------------------------------------------
# The vocabulary library's filename globs and header terms miss ordinary documents: a gas
# bill is "Usage (CCF)" with no "gas bill" in its file name, a vehicle log is headed "Miles"
# and "Gallons", a refrigerant invoice lists "R-134a" in a line item. Cues read units and
# product names in the text itself and credit the canonical type that unit belongs to.
GAS_UNIT_RE = re.compile(r"\b(?:therms?|ccf|hcf|mcf|dekatherms?|dth)\b")
GAS_QUANTITY_RE = re.compile(
    r"\d[\d,.]*\s*(?:therms?|ccf|hcf|mcf|dekatherms?|dth)\b|\((?:therms?|ccf|hcf|mcf|dth)\)"
)
CHARGE_RE = re.compile(r"\$\s?\d|amount due|total due|pay by|pay this amount|\bamount\b|\bcharges?\b|\binvoice\b")
ELECTRICITY_RE = re.compile(r"\bk?wh\b|\bmwh\b|kilowatt|megawatt|electric")
DISTANCE_RE = re.compile(r"\bmiles?\b|\bodometer\b|\bmileage\b|\bkilomet(?:er|re)s?\b|\bkm\b")
FUEL_VOLUME_RE = re.compile(r"\bgallons?\b|\bgal\b|\blit(?:er|re)s?\b")
VEHICLE_RE = re.compile(r"\bvehicles?\b|\btrucks?\b|\bvans?\b|\bpickup\b|\bfleet\b|\bdriver\b|\btractor\b")
REFRIGERANT_RE = re.compile(
    r"\br-?(?:11|12|22|32|123|125|134a|143a|152a|290|401a|402a|404a|407a|407c|407f|408a|410a|417a|422b|422d|427a|"
    r"438a|448a|449a|452a|454b|507a?|508b|600a?|717|744)\b|\bhfc-?\d{3}|\bhcfc-?\d{2,3}|\brefrigerants?\b"
)
MASS_RE = re.compile(r"\d\s*(?:lbs?|pounds?|kg|kilograms?)\b|\bcylinders?\b|\blbs?\b")
# Stationary equipment (a dryer, boiler, furnace, oven, kiln, heater, burner) and supply words (deliveries to a
# site, a supplier account, a storage tank) mark fuel burned on site. Without any vehicle cue, a propane record
# with the equipment, or with two of the supply words, is stationary, not a vehicle's fuel. Propane only: diesel
# is genuinely either (a generator or a truck) and stays with the reviewer.
STATIONARY_EQUIPMENT_RE = re.compile(r"\b(?:dryers?|boilers?|furnaces?|ovens?|kilns?|heaters?|burners?)\b")
STATIONARY_SUPPLY_RE = re.compile(
    r"\bdeliver(?:y|ies|ed)\b|\bsupplier account\b|\bstorage tanks?\b|\bbulk (?:delivery|propane|fuel)\b|"
    r"\bpurchase record\b|\bannual quantity\b")
MOBILE_USE_RE = re.compile(
    r"\bfuel ?cards?\b|\bodometer\b|\bmpg\b|\blicense plate\b|\bforklifts?\b|\bdriver\b|\bpump\b|\bvin\b")
FUEL_WORD_RE = re.compile(r"\bpropane\b|\blpg\b")
# Any other fuel named: a document that lists several fuels (a register, a template, a workbook) is not a propane record.
OTHER_FUEL_RE = re.compile(
    r"\bdiesel\b|\bnatural gas\b|\bfuel oil\b|\bheating oil\b|\bgasoline\b|\bpetrol\b|\bkerosene\b|\bcoal\b|\bpetcoke\b|"
    r"\bbiogas\b|\bbiomass\b|\bcng\b|\blng\b|\bethanol\b|\bbiodiesel\b|\bresidual\b|\bwood\b|\bcoke\b")
# Ordinary fuel logs that name no bill words and no vehicle: a gas meter log (meter start / end / consumed in
# scf, ccf or mcf), a monthly "Fuel | Quantity | Unit" register of a combusted fuel, and a delivery-ticket log
# ("Ticket | Date | Gallons"). The vocabulary library files all three under CT-S1-FUELQTY (meter log, monthly
# fuel statement, delivery ticket) but their headers and file names rarely match. These cues only apply when no
# other type already meets its threshold, so a document that is typed today never changes type.
METER_LOG_RE = re.compile(
    r"\bmeter (?:start|end|opening|closing|reading)\b|\b(?:opening|closing) (?:meter )?reads?\b")
GAS_VOLUME_RE = re.compile(r"\b(?:scf|ccf|mcf|hcf|cf|cubic (?:feet|foot|meters?))\b|\b(?:scf|ccf|mcf|hcf)\)")
CONSUMED_RE = re.compile(r"\bconsum(?:ed|ption)\b|\busage\b")
FUEL_REGISTER_RE = re.compile(r"\bfuel(?: type)?[\s,|;]+quantity[\s,|;]+unit\b")
STATIONARY_FUEL_RE = re.compile(
    r"\bnatural gas\b|\bfuel oil\b|\bheating oil\b|\bpropane\b|\blpg\b|\bcoal\b|\bbiomass\b|\bbiogas\b|\bkerosene\b|"
    r"\bpet(?:roleum)?[ -]?coke\b")
ROAD_FUEL_RE = re.compile(r"\bgasoline\b|\bdiesel\b|\bpetrol\b|\be85\b|\bcng\b|\blng\b")
GAS_ONLY_UNIT_RE = re.compile(r"\b(?:scf|mcf|mmcf)\b")  # units only gas is measured in (ccf and cubic feet also meter water)
WATER_WORD_RE = re.compile(r"\bwater\b|\bsewer\b|\bsewage\b|\bwastewater\b")
GAS_WORD_RE = re.compile(r"\bgas\b")
# Equipment a ticket log of gallons belongs to is the reviewer's call (diesel for an excavator is not stationary fuel).
TICKET_EQUIPMENT_RE = re.compile(r"\bexcavators?\b|\bloaders?\b|\bequipment\b|\bdozers?\b|\bforklifts?\b")
DELIVERY_TICKET_LOG_RE = re.compile(r"\bticket(?: (?:no|number|#))?[\s,|;]+(?:date[\s,|;]+)?gallons?\b")
# An electricity bill or consolidated statement whose words match no variant ("kWh used" by location and meter): a
# kWh quantity beside an amount due. Anything that names another kind of energy, a certificate or a vehicle is not it.
KWH_QUANTITY_RE = re.compile(r"\d[\d,.]*\s*kwh\b|\bkwh used\b")
# the words of electricity bought and used: a quote, a reminder, a solar export or a recharge line has none of them
ELECTRICITY_USED_RE = re.compile(r"\bkwh used\b|\belectricity (?:used|this period|consumption|usage)\b")
AMOUNT_DUE_RE = re.compile(r"\b(?:amount|total) due\b")
NOT_AN_ELECTRICITY_BILL_RE = re.compile(
    r"\bsteam\b|\bchilled water\b|\bhot water\b|\bmmbtu\b|\bcertificates?\b|\brecs?\b|\bpropane\b|\bdiesel\b|\bgasoline\b")
# A run log that also names a craft, a trailer unit, a welder or a refrigerant is left for the reviewer.
NOT_A_GENERATOR_LOG_RE = re.compile(r"\b(?:welders?|boats?|vessels?|ships?|tugs?|trailers?|reefers?|bus(?:es)?|refrigerants?)\b")
# A document that calls itself natural gas usage or supply, with a gas or MMBtu quantity and no word of electricity,
# steam or a vehicle. A bare "Natural gas (therm)" column says nothing of what the document is.
NATURAL_GAS_QUANTITY_RE = re.compile(
    r"\d[\d,.]*\s*(?:therms|ccf|mcf|dekatherms|dth|mmbtu)\b|\((?:therms?|ccf|mcf|dth|mmbtu)\)")
NATURAL_GAS_DOCUMENT_RE = re.compile(r"\bnatural gas (?:usage|use|consumption|supply|invoice|bill|statement)\b")
NOT_GAS_SUPPLY_RE = re.compile(
    r"\bsteam\b|\bchilled water\b|\bhot water\b|\bco[2\u2082]\b|\bco2e\b|\bemissions?\b|"
    r"\bquot(?:es?|ed|ation)\b|\bcontract(?:s|ed|ual)?\b|\bagreements?\b|\bbudget(?:s|ed)?\b|\bforecast(?:s|ed)?\b|"
    r"\bvent(?:ed|ing)\b|\bflar(?:e|es|ed|ing)\b|\bsold\b|\bproduced\b|\bfeedstock\b|\bhydrogen\b|\blandlord\b|"
    r"\bsurveys?\b")
GAS_SUPPLY_CUE = "cue: natural gas quantity, no electricity or vehicle words"
CUE_BONUS = 0.3
# A company's own GHG inventory summary: a title that names it, Scope 1 and Scope 2 totals, a tonnes-CO2e unit
# (with or without the subscript) and a reporting year. Together they are a summary document (Block 1), whatever
# the file is called, so Methodology review can read it. A fuel or electricity bill has none of these together.
GHG_SUMMARY_TITLE_RE = re.compile(
    r"\b(?:ghg|greenhouse gas|emissions?|carbon)\s+(?:inventory|summary|report)\b|\binventory\s+summary\b")
GHG_SCOPE_1_RE = re.compile(r"\bscope\s*1\b")
GHG_SCOPE_2_RE = re.compile(r"\bscope\s*2\b")
GHG_TONNES_RE = re.compile(
    r"\b(?:m?t|tonnes?|(?:metric\s+)?tons?)\s?co[2\u2082]\s?-?\s?e(?:q)?\b|\b(?:tonnes?|(?:metric\s+)?tons?)\s+co[2\u2082]\b")
GHG_YEAR_RE = re.compile(r"\b20\d{2}\b|\breporting year\b")
# Bill labels only (not unit words): a company workbook's other tabs may name gallons, kWh or fuel types.
GHG_BILL_LABEL_RE = re.compile(
    r"\bamount due\b|\btotal due\b|\bbilling period\b|\bservice period\b|\baccount number\b|\binvoice\b|\bpay by\b")
# A workbook's column headers put the unit after the gas: "CO2e (MT)", "CO2 (tonnes)".
GHG_TONNES_COLUMN_RE = re.compile(r"\bco[2\u2082]\s?-?\s?e(?:q)?\s*\(\s*(?:m?t|tonnes?|(?:metric\s+)?tons?)\s*\)")
WORKBOOK_MIN_SHEETS = 3
EMISSION_FACTOR_RE = re.compile(r"\b(?:co2e?|ch4|n2o|emissions?)\s+factors?\b")
_MONTH_NAMES = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
DATE_CELL_RE = re.compile(
    rf"\b(?:19|20)\d\d-\d\d\b|\b\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}}\b|\bq[1-4][ -]?20\d\d\b"
    rf"|\b{_MONTH_NAMES}[ -](?:\d{{1,2}},? )?(?:19|20)?\d\d\b|^{_MONTH_NAMES}$")
SUMMARY_TITLE_ROWS = 3  # where a later sheet names itself as the inventory summary
# A fuel bill, delivery ticket or fuel log that happens to carry emissions columns is still activity data: bill
# rows, or a quantity of fuel with its unit, keep the summary cue from outranking the fuel type.
GHG_ACTIVITY_RE = re.compile(
    r"\bamount due\b|\btotal due\b|\bbilling period\b|\bservice period\b|\baccount number\b|\binvoice\b|\bpay by\b"
    r"|\d[\d,.]*\s*(?:gal(?:lons?)?|therms?|ccf|mcf|mmbtu|dth|litres?|liters?)\b"
    # an activity column even when the value and its unit are split (a header row "Fuel type | Gallons | Scope 1"):
    r"|\b(?:gallons?|litres?|liters?|therms?|ccf|mcf|kwh|mwh|mmbtu|dth|fuel type|odometer|run hours|meter reading)\b")
# Fluorinated-gas inventory types match the word "inventory" alone; they are not bills, tickets or logs.
FGAS_INVENTORY_TYPES = frozenset({"CT-S1-FGASINV", "CT-S1-EQUIPLEAK", "CT-S1-ELECSF6", "CT-S1-FGASPROC"})
MAY_ALSO_BE_FLEET_LOG = "may also be a fleet fuel log \u2014 confirm the type"
MAY_BE_REPORT = "may be a company GHG report \u2014 move it to Block 1 if so"
WORKBOOK_TYPE = "CT-GHG-WORKBOOK"
FACILITY_LIST_TYPE = "CT-GHG-FACSRCLIST"
SUMMARY_PREFIX = "CT-GHG-"
STATIONARY_TYPE = "CT-S1-FUELQTY"
MOBILE_TYPE = "CT-S1-MOBFUEL"
REFRIGERANT_TYPE = "CT-S1-REFRSVC"
ELECTRICITY_TYPE = "CT-S2-ELEC"
DISTANCE_TYPE = "CT-S1-TRANSACT"


def _holds_scope_totals(rows: list[list[Any]], sheet_name: str) -> bool:
    """A table of totals the reported-totals reader reads for Scope 1 and for Scope 2, not a note that names them."""

    from .reported_totals import read_summary_total_rows, read_tables

    keys = {key for read in (*read_tables(rows, sheet_name), *read_summary_total_rows(rows, sheet_name))
            for key, _column, _raw in read.cells}
    return "s1" in keys and any(k.startswith("s2") for k in keys)


def _holds_activity(rows: list[list[Any]]) -> bool:
    """Dated bill or service rows with no emissions beside them: evidence. Dated rows that carry CO2 columns are the
    company's calculation."""

    if any("co2" in str(c).lower() for row in rows for c in row if c is not None):
        return False
    return any(len(filled := [str(c) for c in row if c not in (None, "")]) >= 3
               and any(DATE_CELL_RE.search(c.strip().lower()) for c in filled) for row in rows)


# What a sheet of activity records, the first that its name or headings speak of.
_SOURCES = tuple((name, re.compile(pattern)) for name, pattern in (
    ("refrigerant", r"refrigerant|\br-\d{3}"), ("fleet", r"\bfleet\b|\bvehicles?\b|odometer|\btrucks?\b"),
    ("steam", r"\bsteam\b"), ("electricity", r"\b[km]wh\b|electric"),
    ("gas", r"natural gas|\btherms?\b|\b[cm]cf\b|\bmmbtu\b"),
    ("fuel", r"\bdiesel\b|gasoline|propane|generator|fuel oil|\bgal(?:lon)?s?\b")))


def _activity_sources(sheets: dict[str, list[list[Any]]], summary: str) -> set[str]:
    """The different sources the sheets beside the summary hold rows for. Factor sheets and totals are not activity."""

    found: set[str] = set()
    for name, rows in sheets.items():
        heading = " ".join([name, *(str(c) for row in rows[:4] for c in row if c is not None)]).lower()
        if name == summary or "factor" in heading or "scope 1" in heading:
            continue
        if not any("co2" in str(c).lower() for row in rows for c in row if c is not None):
            continue  # a meter, boiler, unit or price list beside one activity sheet is no second source
        if any(re.fullmatch(r"\$?\d[\d,]*(?:\.\d+)?", str(c).strip()) for row in rows for c in row if c is not None):
            found.update([source for source, pattern in _SOURCES if pattern.search(heading)][:1])
    return found - {"fuel"} if "fleet" in found else found  # a fleet log's totals by fuel are the fleet again


class ClassificationService:
    """Deterministic S1 document classifier driven by the vocabulary library."""

    SIGNAL_WEIGHTS = {
        "filename_patterns": 0.35,
        "header_terms": 0.25,
        "key_phrases": 0.25,
        "layout_features": 0.15,
    }

    # Extra credit for matching MANY header/key-phrase terms (per term beyond the
    # first), capped. A real fuel bill matches several headers even when its
    # filename and the library's exact key-phrases do not, so content strength
    # must be able to raise confidence past a single-term match.
    STRENGTH_BONUS_PER_TERM = 0.08
    STRENGTH_BONUS_CAP = 0.25

    # The library ships provisional 0.80 thresholds (uncalibrated). Cap the
    # effective threshold so strong CONTENT matches can classify without a
    # matching filename (uploads are rarely named "*gas*bill*.pdf"). Thresholds
    # already below the cap (e.g. test fixtures at 0.35/0.50) are left untouched.
    CALIBRATED_THRESHOLD_CAP = 0.55

    def __init__(
        self,
        vocabulary_library: VocabularyLibrary | None = None,
        workbook_path: Path | None = None,
        repo_root: Path | None = None,
        threshold_cap: float | None = None,
    ) -> None:
        self._vocabulary_library = vocabulary_library
        self._workbook_path = Path(workbook_path) if workbook_path is not None else None
        self._repo_root = Path(repo_root) if repo_root is not None else None
        self._threshold_cap = threshold_cap if threshold_cap is not None else self.CALIBRATED_THRESHOLD_CAP
        self._classifier_version = "classification-v1"

    def classify(self, payload: dict) -> dict:
        document_id = str(payload.get("document_id") or "")
        engagement_id = str(payload.get("engagement_id") or "")
        processing_run_id = payload.get("processing_run_id")
        created_at = self._utc_now_iso()

        base_result: dict[str, Any] = {
            "classification_result_id": self._new_classification_result_id(),
            "document_id": document_id,
            "engagement_id": engagement_id,
            "processing_run_id": processing_run_id,
            "status": "unclassified",
            "primary_canonical_type_id": None,
            "primary_variant_id": None,
            "confidence": None,
            "threshold": None,
            "candidate_matches": [],
            "matched_signals": self._empty_matched_signals(),
            "review_required": True,
            "classifier_version": self._classifier_version,
            "notes": None,
            "review_decision": "pending",
            "reviewed_by": None,
            "reviewed_at": None,
            "created_at": created_at,
        }

        try:
            vocabulary_library = self._get_vocabulary_library()
            search_text = self._build_search_text(payload)
            raw_file_name = payload.get("file_name")
            file_name = raw_file_name if isinstance(raw_file_name, str) else ""
            parsed_output = payload.get("parser_output") if isinstance(payload.get("parser_output"), dict) else None
            extracted = str(payload["extracted_text"]) if isinstance(payload.get("extracted_text"), str) else ""
            narrative_type = narrative_ghg_document_type(parsed_output, extracted)
            rows = usage_rows(parsed_output, extracted) if narrative_type else 0
            scored_candidates = self._score_candidates(
                vocabulary_library, search_text, file_name, narrative_type, rows,
                inventory_workbook=self._reads_as_inventory_workbook(parsed_output),
                facility_list=self._reads_as_facility_list(parsed_output, file_name),
                parser_output=parsed_output)

            if not scored_candidates:
                base_result["status"] = "unclassified"
                base_result["notes"] = "No vocabulary signals matched the provided document context."
                return base_result

            passing_candidates = [
                candidate
                for candidate in scored_candidates
                if candidate["threshold"] is not None and candidate["confidence"] >= candidate["threshold"]
            ]

            selected_candidates = scored_candidates
            status = "low_confidence"
            review_required = True
            notes: str | None = None

            if not passing_candidates:
                status = "low_confidence"
                notes = "Best candidate confidence did not meet variant threshold."
            else:
                selected_candidates = passing_candidates
                passing_canonical_ids = {
                    candidate["canonical_type_id"]
                    for candidate in passing_candidates
                }
                has_multi_type_variant = any(
                    self._variant_is_multi_type(vocabulary_library, candidate.get("variant_id"))
                    for candidate in passing_candidates
                )

                if len(passing_canonical_ids) > 1 and has_multi_type_variant:
                    status = "multi_type_candidate"
                    review_required = True
                    notes = "Multiple canonical types met threshold with multi_type-enabled variant(s)."
                elif len(passing_canonical_ids) > 1:
                    status = "low_confidence"
                    review_required = True
                    notes = "Multiple canonical types met threshold without multi_type support."
                else:
                    status = "classified"
                    review_required = False

            primary = selected_candidates[0]
            if primary.get("rule_only") and status == "classified":
                status, review_required = "low_confidence", True
                notes = "Best candidate confidence did not meet variant threshold."
            # the same matches as if the natural gas rule were not there: all the pipeline may accept this file on
            as_without: list[dict[str, Any]] = []
            if primary.get("rule_only"):
                as_without = sorted(({**c, "confidence": c.get("without_rule", c["confidence"])} for c in selected_candidates),
                                    key=lambda c: c["confidence"], reverse=True)
                as_without = [{k: v for k, v in c.items() if k not in ("rule_only", "without_rule")} for c in as_without]
            for candidate in scored_candidates:
                candidate.pop("rule_only", None)
                candidate.pop("without_rule", None)
            if MAY_BE_REPORT in str(primary.get("reason") or ""):
                review_required = True
                notes = f"The document {MAY_BE_REPORT}."

            if primary["canonical_type_id"] == WORKBOOK_TYPE:
                # A company workbook whose sheets also read as a fleet fuel log: the workbook wins (nothing in its
                # tabs is offered as a value) but the fuel record stays a candidate and the type is to be confirmed.
                fleet = [c for c in scored_candidates
                         if MAY_ALSO_BE_FLEET_LOG in str(c.get("reason") or "") and c not in selected_candidates]
                if fleet:
                    selected_candidates = [*selected_candidates, *fleet]
                    review_required = True
                    notes = f"The document {MAY_ALSO_BE_FLEET_LOG}."

            base_result.update(
                {
                    "status": status,
                    "primary_canonical_type_id": primary["canonical_type_id"],
                    "primary_variant_id": primary.get("variant_id"),
                    "confidence": primary["confidence"],
                    "threshold": primary["threshold"],
                    "candidate_matches": selected_candidates,
                    "matched_signals": primary["matched_signals"],
                    "review_required": review_required,
                    "notes": notes,
                }
            )
            if as_without:
                base_result["without_rule"] = {**base_result, "candidate_matches": as_without,
                                               "primary_canonical_type_id": as_without[0]["canonical_type_id"],
                                               "confidence": as_without[0]["confidence"]}
            return base_result
        except Exception as exc:
            base_result.update(
                {
                    "status": "failed",
                    "review_required": True,
                    "notes": f"Classification failed: {exc}",
                }
            )
            return base_result

    def _get_vocabulary_library(self) -> VocabularyLibrary:
        if self._vocabulary_library is not None:
            return self._vocabulary_library

        if self._workbook_path is not None:
            self._vocabulary_library = load_vocabulary_library(self._workbook_path)
        else:
            self._vocabulary_library = load_default_vocabulary_library(repo_root=self._repo_root)

        return self._vocabulary_library

    def _score_candidates(
        self,
        vocabulary_library: VocabularyLibrary,
        search_text: str,
        file_name: str = "",
        narrative_type: str | None = None,
        narrative_usage_rows: int = 0,
        inventory_workbook: bool = False,
        facility_list: bool = False,
        parser_output: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        candidates: list[dict[str, Any]] = []

        for variant in vocabulary_library.variants:
            matched_signals = {
                "filename_patterns": self._matched_filename_patterns(variant.filename_patterns, file_name, search_text),
                "layout_features": self._matched_terms(variant.layout_features, search_text),
                "header_terms": self._matched_terms(variant.header_terms, search_text),
                "key_phrases": self._matched_terms(variant.key_phrases, search_text),
            }

            confidence = self._compute_confidence(matched_signals)
            if confidence <= 0:
                continue

            effective_threshold = min(variant.confidence_threshold_default, self._threshold_cap)
            if variant.canonical_type_id.startswith(SUMMARY_PREFIX):
                # A company-prepared summary is a claim about the whole document. A file name glob plus
                # one generic header ("Fuel type") is not enough to make it one: a log of fuel
                # deliveries is activity data. Without two content terms, stay below threshold.
                content_terms = len(matched_signals["header_terms"]) + len(matched_signals["key_phrases"])
                if content_terms < 2:
                    confidence = min(confidence, effective_threshold - 0.01)
            candidate = {
                "canonical_type_id": variant.canonical_type_id,
                "variant_id": variant.variant_id,
                "confidence": round(confidence, 4),
                "threshold": effective_threshold,
                "matched_signals": matched_signals,
                "reason": self._build_reason(matched_signals),
                "review_required": confidence < effective_threshold,
            }
            candidates.append(candidate)

        candidates = self._apply_content_cues(vocabulary_library, search_text, candidates, parser_output)
        if inventory_workbook:
            candidates = self._credit_only(vocabulary_library, candidates, WORKBOOK_TYPE,
                                           "cue: company GHG workbook (inventory summary sheet and calculation tabs)")
        elif facility_list:
            candidates = self._credit_only(vocabulary_library, candidates, FACILITY_LIST_TYPE,
                                           "cue: facility list (facility names with addresses, numbers or a status)")
        if narrative_type:
            candidates = self._credit_narrative(vocabulary_library, narrative_type, candidates, narrative_usage_rows)
        candidates.sort(
            key=lambda item: (
                -item["confidence"],
                item["canonical_type_id"],
                item.get("variant_id") or "",
            )
        )
        return candidates

    def _apply_content_cues(
        self,
        vocabulary_library: VocabularyLibrary,
        search_text: str,
        candidates: list[dict[str, Any]],
        parser_output: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Credit the type a unit or product name belongs to; drop types the text contradicts."""

        credits: dict[str, str] = {}
        fuel_log_label = (
            None if any(c["confidence"] >= (c["threshold"] or 0) > 0 for c in candidates)
            else self._reads_as_fuel_log(search_text) or self._reads_as_run_log(parser_output, search_text))
        has_gas_quantity = bool(GAS_QUANTITY_RE.search(search_text)) or (
            bool(GAS_UNIT_RE.search(search_text)) and "natural gas" in search_text
        )
        if has_gas_quantity and CHARGE_RE.search(search_text):
            credits[STATIONARY_TYPE] = "cue: gas quantity (therms/CCF) with charges"
        if DISTANCE_RE.search(search_text) and FUEL_VOLUME_RE.search(search_text) and VEHICLE_RE.search(search_text):
            credits[MOBILE_TYPE] = "cue: vehicle distance and fuel volume"
        stationary_site_use = self._reads_as_site_fuel(search_text)
        if stationary_site_use:
            credits[STATIONARY_TYPE] = "cue: fuel burned on site (equipment or deliveries to a site, no vehicle)"
        if fuel_log_label and STATIONARY_TYPE not in credits:
            credits[STATIONARY_TYPE] = fuel_log_label
        if REFRIGERANT_RE.search(search_text) and MASS_RE.search(search_text):
            credits[REFRIGERANT_TYPE] = "cue: refrigerant name with a mass or cylinders"
        if (GHG_SUMMARY_TITLE_RE.search(search_text) and GHG_SCOPE_1_RE.search(search_text)
                and GHG_SCOPE_2_RE.search(search_text) and GHG_TONNES_RE.search(search_text)
                and GHG_YEAR_RE.search(search_text) and not GHG_ACTIVITY_RE.search(search_text)):
            credits[WORKBOOK_TYPE] = "cue: GHG inventory summary (title, Scope 1 and 2, tonnes CO2e, year)"

        for type_id, label in credits.items():
            of_type = [c for c in candidates if c["canonical_type_id"] == type_id]
            if of_type:
                target = max(of_type, key=lambda c: c["confidence"])
            else:
                variants = [v for v in vocabulary_library.variants if v.canonical_type_id == type_id]
                if not variants:
                    continue
                target = {
                    "canonical_type_id": type_id,
                    "variant_id": variants[0].variant_id,
                    "confidence": 0.0,
                    "threshold": min(variants[0].confidence_threshold_default, self._threshold_cap),
                    "matched_signals": self._empty_matched_signals(),
                    "reason": "",
                    "review_required": True,
                }
                candidates.append(target)
            # the natural gas cue alone carries it over its threshold: the type still asks a person to check it
            if type_id == STATIONARY_TYPE and fuel_log_label == GAS_SUPPLY_CUE:
                other = (has_gas_quantity and bool(CHARGE_RE.search(search_text))) or bool(stationary_site_use)
                without = target["confidence"] + CUE_BONUS * (int(other) + int(bool(stationary_site_use)))
                if without < target["threshold"]:
                    target["rule_only"], target["without_rule"] = True, round(min(without, 1.0), 4)
            target["matched_signals"]["key_phrases"].append(label)
            target["confidence"] = round(min(target["confidence"] + CUE_BONUS, 1.0), 4)
            if type_id == STATIONARY_TYPE and (stationary_site_use or fuel_log_label):
                target["confidence"] = round(min(target["confidence"] + CUE_BONUS, 1.0), 4)  # a second bonus
            target["reason"] = self._build_reason(target["matched_signals"])
            target["review_required"] = target["confidence"] < target["threshold"]

        if not credits and self._reads_as_electricity_bill(search_text):
            candidates = self._credit_electricity_bill(vocabulary_library, candidates)

        kept: list[dict[str, Any]] = []
        electricity_named = bool(ELECTRICITY_RE.search(search_text))
        # A gas bill with no word of a vehicle or a road fuel: "receipt", "volume" or "fuel" in its small print
        plain_gas_bill = (has_gas_quantity and bool(CHARGE_RE.search(search_text)) and "natural gas" in search_text
                          and not any(cue.search(search_text)
                                      for cue in (VEHICLE_RE, DISTANCE_RE, MOBILE_USE_RE, ROAD_FUEL_RE)))
        for candidate in candidates:
            type_id = candidate["canonical_type_id"]
            if type_id == ELECTRICITY_TYPE and not electricity_named and STATIONARY_TYPE in credits:
                continue  # gas units and no kWh: not an electricity bill
            if type_id == MOBILE_TYPE and (stationary_site_use or plain_gas_bill):
                # Fuel burned on site (a dryer, a boiler, deliveries to a tank) is not a vehicle's fuel.
                candidate["confidence"] = round(min(candidate["confidence"], candidate["threshold"] - 0.01), 4)
                candidate["review_required"] = True
            if type_id == DISTANCE_TYPE and MOBILE_TYPE in credits:
                # A log with fuel volume next to the distance is fuel activity (mobile combustion):
                # the distance-only type no longer outranks it.
                candidate["confidence"] = round(min(candidate["confidence"], candidate["threshold"] - 0.01), 4)
                candidate["review_required"] = True
            kept.append(candidate)
        return kept

    @staticmethod
    def _reads_as_electricity_bill(search_text: str) -> bool:
        return bool(KWH_QUANTITY_RE.search(search_text) and ELECTRICITY_USED_RE.search(search_text)
                    and AMOUNT_DUE_RE.search(search_text)
                    and "electric" in search_text and not NOT_AN_ELECTRICITY_BILL_RE.search(search_text)
                    and not GAS_UNIT_RE.search(search_text) and not FUEL_VOLUME_RE.search(search_text)
                    and not REFRIGERANT_RE.search(search_text) and not VEHICLE_RE.search(search_text)
                    and not GHG_SUMMARY_TITLE_RE.search(search_text))

    def _credit_electricity_bill(
        self, vocabulary_library: VocabularyLibrary, candidates: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Only when nothing else is more than ordinary column words ("Fuel", "Total", "Date"): a candidate that meets
        its threshold with a file name or a key phrase of its own keeps the document."""

        passing = [c for c in candidates if c["confidence"] >= c["threshold"]]
        if any(c["canonical_type_id"] == ELECTRICITY_TYPE or c["matched_signals"]["filename_patterns"]
               or c["matched_signals"]["key_phrases"] for c in passing):
            return candidates
        for candidate in passing:
            candidate["confidence"] = round(candidate["threshold"] - 0.01, 4)
            candidate["review_required"] = True
        return self._raise_to(vocabulary_library, candidates, ELECTRICITY_TYPE,
                              "cue: electricity in kWh with an amount due")

    @staticmethod
    def _reads_as_inventory_workbook(parser_output: dict[str, Any] | None) -> bool:
        """A company's own GHG calculation workbook: three or more visible sheets, one of which is the inventory
        summary (title naming it, Scope 1 and 2, tonnes CO2e, a year) with no bill labels. A summary that is not
        the first sheet (after a facility list and a sheet per source) has its title in its top rows, and counts only
        in a workbook that also states emission factors: a fuel log with a summary tab is not one. The other
        tabs hold fuel, vehicle and refrigerant rows that are the company's calculation, not evidence."""

        if not isinstance(parser_output, dict):
            return False
        hidden = {str(name) for name in parser_output.get("hidden_sheets") or []}
        sheets: dict[str, list[str]] = {}
        cells: dict[str, list[list[Any]]] = {}
        for table in parser_output.get("tables") or []:
            if not isinstance(table, dict) or not table.get("sheet_name") or str(table["sheet_name"]) in hidden:
                continue
            parts = sheets.setdefault(str(table["sheet_name"]), [])
            for row in table.get("rows") or []:
                if isinstance(row, list):
                    parts.append(" ".join(str(cell) for cell in row if cell is not None))
                    cells.setdefault(str(table["sheet_name"]), []).append(row)
        if len(sheets) < WORKBOOK_MIN_SHEETS:
            return False
        states_factors = bool(EMISSION_FACTOR_RE.search(" ".join(" ".join(r) for r in sheets.values()).lower()))
        for position, (name, rows) in enumerate(sheets.items()):
            if position and not (states_factors and _holds_scope_totals(cells.get(name, []), name)
                                 and len(_activity_sources(cells, name)) >= 2
                                 and not any(_holds_activity(cells.get(n, [])) for n in sheets if n != name)):
                continue
            text = " ".join(" ".join(rows).lower().split())
            title_at = text if position == 0 else " ".join(" ".join(rows[:SUMMARY_TITLE_ROWS]).lower().split())
            if (GHG_SUMMARY_TITLE_RE.search(title_at) and GHG_SCOPE_1_RE.search(text) and GHG_SCOPE_2_RE.search(text)
                    and (GHG_TONNES_RE.search(text) or GHG_TONNES_COLUMN_RE.search(text))
                    and GHG_YEAR_RE.search(text) and not GHG_BILL_LABEL_RE.search(text)):
                return True
        return False

    @staticmethod
    def _reads_as_facility_list(parser_output: dict[str, Any] | None, file_name: str = "") -> bool:
        """The company's facility list and nothing else, by what is in it (PRO-121)."""

        from .facility_tables import reads_as_list

        return reads_as_list(parser_output, file_name)

    def _credit_only(
        self, vocabulary_library: VocabularyLibrary, candidates: list[dict[str, Any]], type_id: str, label: str,
    ) -> list[dict[str, Any]]:
        """The document reads as this summary type: it wins, and no other type meets its threshold. A workbook's fuel,
        vehicle and refrigerant rows are the company's calculation, never records to accept."""

        for candidate in candidates:
            if candidate["canonical_type_id"] != type_id:
                if type_id == WORKBOOK_TYPE and candidate["canonical_type_id"] == MOBILE_TYPE and candidate["confidence"] >= candidate["threshold"]:
                    candidate["reason"] = f"{candidate['reason']}; {MAY_ALSO_BE_FLEET_LOG}".strip("; ")
                candidate["confidence"] = round(min(candidate["confidence"], candidate["threshold"] - 0.01), 4)
                candidate["review_required"] = True
        return self._raise_to(vocabulary_library, candidates, type_id, label)

    def _raise_to(
        self, vocabulary_library: VocabularyLibrary, candidates: list[dict[str, Any]], type_id: str, label: str,
    ) -> list[dict[str, Any]]:
        """Put the type above its threshold, adding a candidate for it when the vocabulary gave none."""

        of_type = [c for c in candidates if c["canonical_type_id"] == type_id]
        if of_type:
            target = max(of_type, key=lambda c: c["confidence"])
        else:
            variants = [v for v in vocabulary_library.variants if v.canonical_type_id == type_id]
            if not variants:
                return candidates
            target = {"canonical_type_id": type_id, "variant_id": variants[0].variant_id, "confidence": 0.0,
                      "threshold": min(variants[0].confidence_threshold_default, self._threshold_cap),
                      "matched_signals": self._empty_matched_signals(), "reason": "", "review_required": True}
            candidates.append(target)
        target["matched_signals"]["key_phrases"].append(label)
        target["confidence"] = round(min(max(target["confidence"] + CUE_BONUS, target["threshold"] + 0.15), 1.0), 4)
        target["reason"] = self._build_reason(target["matched_signals"])
        target["review_required"] = target["confidence"] < target["threshold"]
        return candidates

    @staticmethod
    def _reads_as_fuel_log(search_text: str) -> str | None:
        """A fuel log with no vehicle, distance or fuel-card cue: its cue label, or None."""

        if (MOBILE_USE_RE.search(search_text) or VEHICLE_RE.search(search_text) or DISTANCE_RE.search(search_text)
                or ELECTRICITY_RE.search(search_text) or REFRIGERANT_RE.search(search_text)
                or GHG_SUMMARY_TITLE_RE.search(search_text)):
            return None
        if (METER_LOG_RE.search(search_text) and GAS_VOLUME_RE.search(search_text) and CONSUMED_RE.search(search_text)
                and not WATER_WORD_RE.search(search_text)
                and (GAS_ONLY_UNIT_RE.search(search_text) or GAS_WORD_RE.search(search_text)
                     or STATIONARY_FUEL_RE.search(search_text))):
            return "cue: gas meter log (meter start and end, consumed volume)"
        if (FUEL_REGISTER_RE.search(search_text) and STATIONARY_FUEL_RE.search(search_text)
                and not ROAD_FUEL_RE.search(search_text)):
            return "cue: fuel register (fuel, quantity, unit) of a combusted fuel"
        if (NATURAL_GAS_DOCUMENT_RE.search(search_text) and NATURAL_GAS_QUANTITY_RE.search(search_text)
                and not ROAD_FUEL_RE.search(search_text) and not WATER_WORD_RE.search(search_text)
                and not NOT_GAS_SUPPLY_RE.search(search_text)):
            return GAS_SUPPLY_CUE
        if DELIVERY_TICKET_LOG_RE.search(search_text) and not TICKET_EQUIPMENT_RE.search(search_text):
            return "cue: fuel delivery ticket log (tickets with gallons, no vehicle)"
        return None

    @staticmethod
    def _reads_as_run_log(parser_output: dict[str, Any] | None, search_text: str) -> str | None:
        """A generator run log with its hours and the fuel of each run: the reader's own test of one."""

        if parser_output is None or "run" not in search_text or NOT_A_GENERATOR_LOG_RE.search(search_text):
            return None
        from .stationary_combustion_extractor import StationaryCombustionExtractor

        if not StationaryCombustionExtractor().reads_as_generator_log(parser_output):
            return None
        return "cue: generator run log (run hours and fuel for each run)"

    @staticmethod
    def _reads_as_site_fuel(search_text: str) -> bool:
        """Propane in gallons or litres, burned in named equipment or delivered to
        a site, with no vehicle, fuel-card, odometer or distance in the text."""

        if not (FUEL_WORD_RE.search(search_text) and FUEL_VOLUME_RE.search(search_text)):
            return False
        if OTHER_FUEL_RE.search(search_text):
            return False
        if MOBILE_USE_RE.search(search_text) or VEHICLE_RE.search(search_text) or DISTANCE_RE.search(search_text):
            return False
        supply = {m.group(0) for m in STATIONARY_SUPPLY_RE.finditer(search_text)}
        return bool(STATIONARY_EQUIPMENT_RE.search(search_text)) or len(supply) >= 2

    def _credit_narrative(
        self,
        vocabulary_library: VocabularyLibrary,
        type_id: str,
        candidates: list[dict[str, Any]],
        usage_row_count: int = 0,
    ) -> list[dict[str, Any]]:
        """A company's narrative GHG document (see ``narrative_ghg_document_type``) is that summary type, but only
        when no evidence type meets its threshold. When one does, the evidence type wins and is flagged for review:
        a missed summary is one move into Block 1; a bill typed as a summary loses its emissions."""

        from .calculation_lines import SUMMARY_TYPES

        evidence = [c for c in candidates
                    if c["canonical_type_id"] not in SUMMARY_TYPES and c["canonical_type_id"] not in FGAS_INVENTORY_TYPES
                    and c["threshold"] is not None
                    # a document that states a usage quantity and has any evidence signal is not outranked
                    and (c["confidence"] >= c["threshold"] or (usage_row_count > 0 and c["confidence"] > 0))]
        if evidence:
            for candidate in evidence:
                candidate["review_required"] = True
                if MAY_BE_REPORT not in candidate["reason"]:
                    candidate["reason"] = f"{candidate['reason']}; {MAY_BE_REPORT}".strip("; ")
            return candidates
        for candidate in candidates:
            if candidate["canonical_type_id"] in FGAS_INVENTORY_TYPES:
                candidate["confidence"] = round(min(candidate["confidence"], candidate["threshold"] - 0.01), 4)
                candidate["review_required"] = True
        label = "cue: company GHG document (title, mostly prose, no bill or log rows)"
        of_type = [c for c in candidates if c["canonical_type_id"] == type_id]
        if of_type:
            target = max(of_type, key=lambda c: c["confidence"])
        else:
            variants = [v for v in vocabulary_library.variants if v.canonical_type_id == type_id]
            if not variants:
                return candidates
            target = {"canonical_type_id": type_id, "variant_id": variants[0].variant_id, "confidence": 0.0,
                      "threshold": min(variants[0].confidence_threshold_default, self._threshold_cap),
                      "matched_signals": self._empty_matched_signals(), "reason": "", "review_required": True}
            candidates.append(target)
        target["matched_signals"]["key_phrases"].append(label)
        target["confidence"] = round(min(max(target["confidence"] + CUE_BONUS, target["threshold"] + 0.15), 1.0), 4)
        target["reason"] = self._build_reason(target["matched_signals"])
        target["review_required"] = target["confidence"] < target["threshold"]
        return candidates

    def _build_search_text(self, payload: dict[str, Any]) -> str:
        text_parts: list[str] = []

        file_name = payload.get("file_name")
        if isinstance(file_name, str):
            text_parts.append(file_name)

        extracted_text = payload.get("extracted_text")
        if isinstance(extracted_text, str):
            text_parts.append(extracted_text)

        parser_output = payload.get("parser_output")
        if isinstance(parser_output, dict):
            text_parts.extend(self._extract_text_from_parser_output(parser_output))

        normalized = "\n".join(text_parts).lower()
        return " ".join(normalized.split())

    def _extract_text_from_parser_output(self, parser_output: dict[str, Any]) -> list[str]:
        extracted: list[str] = []

        pages = parser_output.get("pages", [])
        if isinstance(pages, list):
            for page in pages:
                if isinstance(page, dict):
                    page_text = page.get("text")
                    if isinstance(page_text, str):
                        extracted.append(page_text)

        text_blocks = parser_output.get("text_blocks", [])
        if isinstance(text_blocks, list):
            for block in text_blocks:
                if isinstance(block, dict):
                    block_text = block.get("text")
                    if isinstance(block_text, str):
                        extracted.append(block_text)

        tables = parser_output.get("tables", [])
        if isinstance(tables, list):
            for table in tables:
                if not isinstance(table, dict):
                    continue
                rows = table.get("rows", [])
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, list):
                        continue
                    row_text = " ".join(str(cell) for cell in row if cell is not None)
                    if row_text:
                        extracted.append(row_text)

        key_value_pairs = parser_output.get("key_value_pairs", [])
        if isinstance(key_value_pairs, list):
            for pair in key_value_pairs:
                if not isinstance(pair, dict):
                    continue
                key = pair.get("key")
                value = pair.get("value")
                if key is not None:
                    extracted.append(str(key))
                if value is not None:
                    extracted.append(str(value))

        return extracted

    def _matched_terms(self, terms: tuple[str, ...], search_text: str) -> list[str]:
        matched: list[str] = []
        for term in terms:
            normalized_term = term.strip().lower()
            if not normalized_term:
                continue
            if normalized_term in search_text:
                matched.append(term)
        return matched

    def _matched_filename_patterns(self, patterns: tuple[str, ...], file_name: str, search_text: str) -> list[str]:
        """Vocabulary filename patterns are globs (``*gas*bill*``); plain terms are substrings.

        Globs are matched against the file name only, with spaces/dashes treated as
        underscores so "Gas Bill - Jan.pdf" matches ``*gas*bill*``.
        """

        normalized_name = re.sub(r"[\s\-.]+", "_", file_name.strip().lower())
        matched: list[str] = []
        for pattern in patterns:
            term = pattern.strip().lower()
            if not term:
                continue
            if any(ch in term for ch in "*?["):
                if normalized_name and fnmatch.fnmatchcase(normalized_name, re.sub(r"[\s\-]+", "_", term)):
                    matched.append(pattern)
            elif term in search_text:
                matched.append(pattern)
        return matched

    def _compute_confidence(self, matched_signals: dict[str, list[str]]) -> float:
        confidence = 0.0
        for signal_name, weight in self.SIGNAL_WEIGHTS.items():
            if matched_signals.get(signal_name):
                confidence += weight
        # Strength bonus: additional header/key-phrase matches beyond the first
        # raise confidence, so a document that matches several content terms
        # outranks one that matches a single term (and can clear threshold even
        # when its filename does not match any variant glob).
        extra_terms = 0
        for signal_name in ("header_terms", "key_phrases"):
            extra_terms += max(len(matched_signals.get(signal_name) or []) - 1, 0)
        confidence += min(extra_terms * self.STRENGTH_BONUS_PER_TERM, self.STRENGTH_BONUS_CAP)
        return min(confidence, 1.0)

    def _build_reason(self, matched_signals: dict[str, list[str]]) -> str:
        groups = [
            name
            for name in ["filename_patterns", "layout_features", "header_terms", "key_phrases"]
            if matched_signals.get(name)
        ]
        if not groups:
            return "No signal groups matched."
        return "Matched signal groups: " + ", ".join(groups)

    def _variant_is_multi_type(
        self,
        vocabulary_library: VocabularyLibrary,
        variant_id: str | None,
    ) -> bool:
        if variant_id is None:
            return False
        variant: VocabularyVariant | None = vocabulary_library.variant_by_id.get(variant_id)
        return bool(variant and variant.multi_type)

    def _empty_matched_signals(self) -> dict[str, list[str]]:
        return {
            "filename_patterns": [],
            "layout_features": [],
            "header_terms": [],
            "key_phrases": [],
        }

    def _new_classification_result_id(self) -> str:
        return f"CLS-{uuid4().hex[:12].upper()}"

    def _utc_now_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat()
