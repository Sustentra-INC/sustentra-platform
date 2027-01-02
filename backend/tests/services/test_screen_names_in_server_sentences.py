"""B-4: the sentences the server writes name the screens the app has today ("Supporting documents"), not the
old "Evidence screen" or "Extraction Review". The sentences here are pinned word for word."""

from __future__ import annotations

import re
from pathlib import Path

from backend.app.services import activity_log, engagement_recalculation_service as recalculation
from backend.app.services import halt_text

APP = Path(__file__).resolve().parents[2] / "app"


def _source(relative: str) -> str:
    return (APP / relative).read_text()


def _flat(relative: str) -> str:
    """The file's text with the string-literal quotes taken out and the white space collapsed, so a sentence the
    source wraps over two literals reads as one."""
    return " ".join(_source(relative).replace('"', " ").split()).replace(" ,", ",")


def test_not_counted_hints_send_the_reviewer_to_supporting_documents() -> None:
    assert recalculation.NOT_ON_A_LINE_HINT == {
        "not_on_a_line": "Place {them} in Supporting documents.",
        "in_general": "Move {them} from Unassigned onto a calculation line in Supporting documents.",
        "awaiting_reread": "Re-read in Supporting documents.",
        "no_calculation_line": "Open {them} from Supporting documents, correct {its} fuel, energy or refrigerant type, and accept {them}.",
        "no_vehicle_group": "Place {them} in Supporting documents.",
        "fuel_shared_by_vehicle_groups": "Place {them} in Supporting documents.",
        "facility_not_in_setup": "Add {it} in Methodology review.",
        "identifier_on_several_facilities": "Choose the facility in Supporting documents ({its} account or meter number "
                                            "is on more than one facility in Methodology review).",
        "facility_ambiguous": "Choose the facility in Supporting documents.",
        "facility_lines_disagree": "Choose the facility in Supporting documents.",
        "facility_suggested_not_confirmed": "Confirm the suggested facility in Supporting documents.",
        "row_names_other_facility": "Remove the document's facility choice, or move {them} to the facility {its} row "
                                    "names, in Supporting documents.",
    }


def test_the_unsupported_document_halt_names_supporting_documents() -> None:
    text = "We couldn't tell what kind of document this is. Choose its type in Supporting documents."
    assert halt_text.PLAIN_HALT["unsupported_document"] == text


def test_activity_labels_use_the_screens_words() -> None:
    labels = activity_log.EVENT_LABELS
    assert labels["request_file_saved"] == "File saved to Supporting documents"
    assert labels["evidence_line_created"] == "Calculation line added"
    assert labels["evidence_line_renamed"] == "Calculation line renamed"
    assert labels["evidence_line_deleted"] == "Calculation line deleted"
    source = _source("services/activity_log.py")
    assert "to Supporting documents as {doc()}" in source
    assert "dismissed the new-arrival notices in Supporting documents" in source


def test_data_quality_sentences_name_supporting_documents() -> None:
    source = _flat("services/data_quality_checks.py")
    for expected in (
        "seems to be uploaded twice. Mark one as a duplicate in Supporting documents.",
        "it may be counted twice. Mark one as a duplicate in Supporting documents if so.",
        "mark it as superseded in Supporting documents, so that only the revised bill is counted.",
        "Mark which one it replaces as superseded in Supporting documents, so that only the revised bill is counted.",
    ):
        assert expected in source


def test_review_sentences_open_the_document_from_supporting_documents() -> None:
    source = _flat("services/engagement_recalculation_service.py")
    assert "Open the bill from Supporting documents and correct it to include this bill." in source
    assert "Open the record from Supporting documents and check both amounts." in source


def test_evidence_action_refusals_name_supporting_documents() -> None:
    source = _flat("api/evidence_actions.py")
    assert "This document was already moved from there. Reload Supporting documents to see where it is now." in source
    assert "This fuel was already deleted. Reload Supporting documents to see the current fuels." in source
    assert source.count("That document isn't in Supporting documents for this engagement.") == 7
    assert "That line no longer exists. Reload Supporting documents and pick another place." in source
    assert "This folder was already deleted. Reload Supporting documents to see the current folders." in source
    assert "That facility is not in Methodology review. Reload Supporting documents and pick another." in source
    assert "Another reviewer already chose a facility for this document. Reload Supporting documents to see it." in source
    assert "or place it from Supporting documents." in source


def test_no_user_facing_sentence_names_the_old_screens() -> None:
    pattern = re.compile(r"Evidence screen|in Evidence[ .(]|Extraction Review|Reload Evidence|Evidence page for|"
                         r"Evidence tree\.|to Evidence")
    hits = []
    for path in sorted(APP.rglob("*.py")):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if pattern.search(line) and not line.lstrip().startswith("#") and '"""' not in line:
                hits.append(f"{path.relative_to(APP)}:{number}: {line.strip()}")
    # Docstring lines are prose for developers, not sentences the server returns.
    assert not [h for h in hits if '"' in h.split(": ", 1)[1] and "``" not in h], hits
