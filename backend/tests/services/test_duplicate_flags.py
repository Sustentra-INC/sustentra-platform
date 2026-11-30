"""BE-15c: possible duplicates and overlaps are flagged on the records, undated pairs are found, and each one stays
open (its category never shown as complete) until the user resolves it. Nothing is set aside and no number changes:
a record counts only when accepted, and one that is rejected no longer counts.

Hand-worked: natural gas, 100 MMBtu inside the reporting period, is 100 x 53.06 kg CO2 / 1000 = 5.306 t CO2.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import data_quality_checks as quality
from backend.tests.services.test_calculation_lines import GAS_KC, _engagement, _gas, _tree_service
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own, _service

PER_100 = 100 * 53.06 / 1000  # t CO2 of 100 MMBtu of natural gas


def _undated(quantity: float = 100, **extra: Any) -> dict:
    return {k: v for k, v in _gas(quantity, **extra).items() if not k.startswith("service_period")}


def _run(store: FakeStore, **kwargs: Any) -> dict:
    return _service(store).recalculate(_engagement(), _own, **kwargs)


def _co2(result: dict) -> float:
    return sum(line["mass_t"]["CO2"] for line in result["categories"]["stationary_combustion"]["lines"])


def _pairs(result: dict) -> list[dict]:
    return [f for f in result["quality_checks"] if quality.is_flagged(f)]


def _open(result: dict) -> list[dict]:
    return [n for n in result["needs_input"] if n["kind"] == "possible_double_count"]


def _stationary(result: dict) -> dict:
    return result["rollup"]["categories"]["stationary_combustion"]


def _resolve(finding: dict, resolution: str = "not_duplicate") -> dict:
    return {finding["id"]: {"resolution": resolution, "reason": "two meters", "by": "Ana", "at": "t",
                            "signature": finding["signature"]}}


def _copies() -> FakeStore:
    store = FakeStore()
    store.add_document("G1", "CT-S1-FUELQTY", [_gas(100)])
    store.add_document("G2", "CT-S1-FUELQTY", [_gas(100)])
    return store


# --- detection and flags ------------------------------------------------------------------------------------
def test_an_exact_duplicate_is_flagged_on_both_records_and_both_still_count() -> None:
    result = _run(_copies())
    (finding,) = _pairs(result)
    assert finding["trigger"] == "same_document_reuploaded_with_different_file_name"
    assert finding["record_pairs"] == [["G1:0", "G2:0"]] and not finding["resolved"] and finding["open"]
    assert _co2(result) == pytest.approx(2 * PER_100, rel=1e-12)  # no silent change: both accepted, both count
    assert not result["excluded"]
    # the open item keeps the category from being complete
    (item,) = _open(result)
    assert item["category"] == "stationary_combustion" and item["finding_id"] == finding["id"]
    assert _stationary(result)["status"] == "partial" and _stationary(result)["open_items"] == 1

    schedule = _tree_service(_copies()).schedule(_engagement(), _own, GAS_KC, recalculation=result)
    assert schedule is not None
    for entry in (*schedule["rows"], *schedule["values"]):
        (flag,) = entry["quality"]
        other = "G2:0" if entry["record_key"] == "G1:0" else "G1:0"
        assert flag["flag"] == "possible_duplicate_of" and flag["other_record_key"] == other
        assert flag["other_document_id"] == other.split(":")[0] and flag["finding_id"] == finding["id"]
        assert "same" in flag["reason"] and flag["resolved"] is None and flag["open"] is True


def test_the_flags_are_on_the_calculation_line_records_and_their_trace() -> None:
    store = _copies()
    plain = _service(store).recalculate(_engagement(), _own, with_traces=True)
    (line,) = [ln for ln in plain["calculation_lines"] if ln.get("category") == "stationary"
               and ln.get("step1", {}).get("rows")]
    rows = line["step1"]["rows"]
    assert len(rows) == 2 and all(r["quality"][0]["flag"] == "possible_duplicate_of" for r in rows)
    assert {r["quality"][0]["other_document_id"] for r in rows} == {"G1", "G2"}
    traced = [r for r in line["trace"]["inputs"]["activity.total"]["rows"]]
    assert len(traced) == 2 and all(r["quality"][0]["flag"] == "possible_duplicate_of" for r in traced)


def test_overlapping_periods_are_flagged_as_overlaps_with() -> None:
    store = FakeStore()
    store.add_document("G1", "CT-S1-FUELQTY", [_gas(100, "2025-01-01", "2025-01-31")])
    store.add_document("G2", "CT-S1-FUELQTY", [_gas(50, "2025-01-16", "2025-02-15")])
    result = _run(store)
    (finding,) = _pairs(result)
    assert (finding["check"], finding["trigger"], finding["severity"]) == (
        "Q-004", "overlap_same_source_different_document_id", "warning")
    assert finding["detail"]["overlap_days"] == 16 and finding["open"]
    flags = quality.flags_by_record(result["quality_checks"])
    assert [f["flag"] for f in flags["G1:0"]] == ["overlaps_with"] and flags["G1:0"][0]["other_record_key"] == "G2:0"
    assert _co2(result) == pytest.approx(150 * 53.06 / 1000, rel=1e-12)  # both counted, in full
    assert len(_open(result)) == 1 and _stationary(result)["status"] == "partial"


def test_a_one_day_overlap_is_still_ignored() -> None:
    store = FakeStore()
    store.add_document("G1", "CT-S1-FUELQTY", [_gas(100, "2025-01-01", "2025-01-31")])
    store.add_document("G2", "CT-S1-FUELQTY", [_gas(50, "2025-01-31", "2025-02-28")])
    result = _run(store)
    assert not _pairs(result) and not _open(result)


def test_an_undated_duplicate_pair_is_found_and_flagged() -> None:
    store = FakeStore()
    store.add_document("U1", "CT-S1-FUELQTY", [_undated(100)])
    store.add_document("U2", "CT-S1-FUELQTY", [_undated(100)])
    result = _run(store)
    (finding,) = _pairs(result)
    assert (finding["check"], finding["trigger"], finding["severity"]) == ("Q-003", "duplicate_counting_risk", "review")
    assert finding["detail"]["undated"] is True and finding["open"]
    assert [f["flag"] for f in quality.flags_by_record(result["quality_checks"])["U1:0"]] == ["possible_duplicate_of"]
    assert len(_open(result)) == 1 and _stationary(result)["status"] == "partial"
    # an undated bill counts in full (existing behaviour: N-003): both count, nothing is dropped
    assert _co2(result) == pytest.approx(2 * PER_100, rel=1e-12)


def test_undated_bills_that_differ_are_not_paired() -> None:
    store = FakeStore()
    store.add_document("U1", "CT-S1-FUELQTY", [_undated(100)])
    store.add_document("U2", "CT-S1-FUELQTY", [_undated(101)])  # another quantity
    store.add_document("U3", "CT-S1-FUELQTY", [_undated(100, fuel="propane")])  # another fuel
    store.add_document("U4", "CT-S1-FUELQTY", [_undated(100, plant="St Louis Plant")])  # another facility
    assert not _pairs(_run(store))
    # the same quantity on two accounts is two bills; with the same account it is a pair
    store = FakeStore()
    store.add_document("A1", "CT-S1-FUELQTY", [_undated(100, account_number="11-111")])
    store.add_document("A2", "CT-S1-FUELQTY", [_undated(100, account_number="22-222")])
    assert not _pairs(_run(store))
    store.add_document("A3", "CT-S1-FUELQTY", [_undated(100, account_number="11-111")])
    (finding,) = _pairs(_run(store))
    assert finding["documents"] == ["A1", "A3"]


def test_an_undated_pair_with_different_meters_or_invoices_is_not_paired() -> None:
    a = quality.EvidenceRecord("stationary_combustion", "A", "A.pdf", "A.pdf", "Plant", "natural_gas", None, None, None,
                               (100.0,), "MMBtu", True, meter="M-1", record_key="A:0")
    b = quality.EvidenceRecord("stationary_combustion", "B", "B.pdf", "B.pdf", "Plant", "natural_gas", None, None, None,
                               (100.0,), "MMBtu", True, meter="M-1", record_key="B:0")
    import dataclasses

    def found(*records: quality.EvidenceRecord) -> list[dict]:
        return [f for f in quality.run_checks(list(records), (None, None)) if quality.is_flagged(f)]

    assert len(found(a, b)) == 1
    assert found(a, dataclasses.replace(b, meter="M-2")) == []
    assert found(dataclasses.replace(a, bill_ids=("INV-1",)), dataclasses.replace(b, bill_ids=("INV-2",))) == []
    assert len(found(dataclasses.replace(a, bill_ids=("INV-1",)), dataclasses.replace(b, bill_ids=("INV-1", "X")))) == 1
    # an identifier on one side only tells the bills apart
    assert found(a, dataclasses.replace(b, meter=None)) == []
    assert found(dataclasses.replace(a, account="11-111"), b) == []
    assert found(a, dataclasses.replace(b, bill_ids=("INV-1",))) == []
    # equal quantities inside one document (a log's rows), and a dated purchase, are ordinary
    assert found(a, dataclasses.replace(b, document_id="A", record_key="A:1")) == []
    assert found(dataclasses.replace(a, periodic=False), dataclasses.replace(b, periodic=False)) == []


def test_finding_ids_are_stable_across_runs() -> None:
    first, second = _run(_copies()), _run(_copies())
    assert [f["id"] for f in first["quality_checks"]] == [f["id"] for f in second["quality_checks"]]
    assert _pairs(first)[0]["signature"] == _pairs(second)[0]["signature"]
    assert all(len(f["id"]) == 20 and f["record_refs"] for f in first["quality_checks"])


# --- resolving ----------------------------------------------------------------------------------------------
def test_not_a_duplicate_clears_the_open_item_and_both_count() -> None:
    open_run = _run(_copies())
    (finding,) = _pairs(open_run)
    done = _run(_copies(), quality_resolutions=_resolve(finding))
    (same,) = _pairs(done)
    assert same["id"] == finding["id"] and same["open"] is False
    assert same["resolved"] == {"by": "Ana", "at": "t", "resolution": "not_duplicate", "reason": "two meters"}
    assert not _open(done) and _stationary(done)["open_items"] == 0 and _stationary(done)["status"] != "partial"
    assert _co2(done) == pytest.approx(_co2(open_run), rel=1e-12) == pytest.approx(2 * PER_100, rel=1e-12)
    flag = quality.flags_by_record(done["quality_checks"])["G1:0"][0]  # the flag stays, as resolved
    assert flag["resolved"]["resolution"] == "not_duplicate" and flag["open"] is False
    # separate meters closes it too; a reopen does not
    assert not _open(_run(_copies(), quality_resolutions=_resolve(finding, "separate_meters")))
    assert len(_open(_run(_copies(), quality_resolutions=_resolve(finding, "reopen")))) == 1


def test_a_resolution_goes_stale_when_a_record_of_the_pair_changes() -> None:
    def pair(second: float) -> FakeStore:
        store = FakeStore()
        store.add_document("G1", "CT-S1-FUELQTY", [_gas(100, "2025-01-01", "2025-01-31")])
        store.add_document("G2", "CT-S1-FUELQTY", [_gas(second, "2025-01-16", "2025-02-15")])
        return store

    (finding,) = _pairs(_run(pair(50)))
    assert not _open(_run(pair(50), quality_resolutions=_resolve(finding)))
    changed = _run(pair(60), quality_resolutions=_resolve(finding))  # G2 now reads 60
    (again,) = _pairs(changed)
    assert again["id"] == finding["id"] and again["resolved"] is None and again["open"] is True
    assert again["stale_resolution"]["resolution"] == "not_duplicate"
    assert len(_open(changed)) == 1


def test_a_new_record_on_the_pair_is_a_finding_of_its_own() -> None:
    (finding,) = _pairs(_run(_copies()))
    store = _copies()
    store.add_document("G3", "CT-S1-FUELQTY", [_gas(100)])
    result = _run(store, quality_resolutions=_resolve(finding))
    assert len(_open(result)) >= 1  # G3 against the others is not covered by the resolution of G1 and G2


def test_rejecting_one_record_of_the_pair_counts_the_total_once() -> None:
    store = FakeStore()
    store.add_document("G1", "CT-S1-FUELQTY", [_gas(100)])
    store.add_document("G2", "CT-S1-FUELQTY", [_gas(100)], decision="rejected")
    result = _run(store)
    assert _co2(result) == pytest.approx(PER_100, rel=1e-12)  # once
    (finding,) = _pairs(result)
    assert finding["settled"] == "record_rejected" and finding["open"] is False
    assert not _open(result) and not quality.flags_by_record(result["quality_checks"])


def test_marking_one_document_a_duplicate_takes_the_pair_away() -> None:
    decisions = {"G2": {"relationships": [{"kind": "duplicate", "otherDocumentId": "G1"}]}}
    result = _run(_copies(), decisions=decisions)
    assert not _pairs(result) and not _open(result)
    assert _co2(result) == pytest.approx(PER_100, rel=1e-12)


def test_another_engagements_records_are_never_paired() -> None:
    store = FakeStore()
    store.add_document("G1", "CT-S1-FUELQTY", [_gas(100)])
    store.add_document("G2", "CT-S1-FUELQTY", [_gas(100)], engagement_id="ENG-2")
    store.add_document("G3", "CT-S1-FUELQTY", [_gas(100)], org_id="org-b")
    store.add_document("U1", "CT-S1-FUELQTY", [_undated(77)])
    store.add_document("U2", "CT-S1-FUELQTY", [_undated(77)], engagement_id="ENG-2")
    result = _run(store)
    assert not _pairs(result) and not _open(result)
    assert _co2(result) == pytest.approx(PER_100 + 77 * 53.06 / 1000, rel=1e-12)


def test_a_pair_in_a_category_does_not_hold_another_category() -> None:
    store = _copies()
    store.add_document("E1", "CT-S2-ELEC", [{"activity_quantity": (5, "MWh"), "activity_unit": ("MWh", None),
                                              "energy_type": ("electricity", None),
                                              "facility_name": ("Kansas City Plant", None),
                                              "service_period_start": ("2025-01-01", None),
                                              "service_period_end": ("2025-01-31", None)}])
    result = _run(store)
    assert [n["category"] for n in _open(result)] == ["stationary_combustion"]
    assert result["rollup"]["categories"]["purchased_electricity"]["open_items"] == 0


def test_ccf_and_therm_copies_of_one_bill_are_an_overlap_finding() -> None:
    store = FakeStore()
    store.add_document("G1", "CT-S1-FUELQTY", [_gas(100, "2025-01-01", "2025-01-31")])
    in_therms = {**_gas(1000, "2025-01-01", "2025-01-31"), "activity_quantity": (1000, "therm"),
                 "activity_unit": ("therm", None)}
    store.add_document("G2", "CT-S1-FUELQTY", [in_therms])
    (finding,) = _pairs(_run(store))
    assert finding["check"] == "Q-004" and finding["detail"]["overlap_days"] == 31 and finding["open"]
