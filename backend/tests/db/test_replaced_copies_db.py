# ruff: noqa: F811
"""Replacements where files are identical: what a file replaces stays replaced while any identical file of it is left,
and a file identical to a replaced one does not count. Totals through the real app and Postgres RLS. Invented data.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.tests.db.test_same_bytes_db import (  # noqa: F401 - the autouse fixtures come with these
    BASE,
    ONE,
    clear_mail,
    part_of,
    pytestmark,
    req,
    seeded,
    setup,
    stores,
    total,
    values,
)
from backend.tests.db.test_request_replies import pdf_file

# Each bill its own quantity, so a total says which files counted. 100 therms is ``ONE``.
OLD, CORRECTED, THIRD = 200, 100, 400


def co2e(*therms: int) -> Any:
    return pytest.approx(ONE.expected * sum(therms) / 100)


def bill(engagement: str, which: str) -> str:
    """One upload of the bill ``which``: the same name gives the same bytes."""

    response = req("POST", f"{BASE}/{engagement}/documents/upload", "a_member",
                   files=[pdf_file(f"{which}.pdf", f"%PDF-1.4 bill {which}".encode())], file_field="file")
    assert response.status_code == 200, response.text
    return response.json()["document_id"]


def decide(engagement: str, document: str, *relationships: tuple[str, str], **more: Any) -> None:
    response = req("PUT", f"{BASE}/{engagement}/workpaper-items/document/{document}", body={"payload": {
        "documentId": document, **more,
        "relationships": [{"kind": kind, "otherDocumentId": other} for kind, other in relationships]}})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("how", ["A-supersedes", "X-superseded-by", "B-supersedes", "no-copy"])
def test_a_corrected_bill_sent_again_still_replaces_the_old_one(how: str) -> None:
    engagement, _ = setup()
    old = bill(engagement, "old")
    values(engagement, old, OLD)
    assert total(engagement) == co2e(OLD)
    first = bill(engagement, "corrected")
    if how == "X-superseded-by":
        decide(engagement, old, ("superseded_by", first))
    elif how == "B-supersedes":
        first = bill(engagement, "corrected")
        decide(engagement, first, ("supersedes", old))
    else:
        decide(engagement, first, ("supersedes", old))
    assert total(engagement) is None
    counted = first if how in ("no-copy", "B-supersedes") else bill(engagement, "corrected")
    values(engagement, counted, CORRECTED)
    assert total(engagement) == co2e(CORRECTED)


@pytest.mark.parametrize("accepted", [0, 1, 2], ids=["first", "second", "third"])
def test_a_chain_of_replacements_with_copies_of_every_bill_counts_the_last_one_once(accepted: int) -> None:
    engagement, _ = setup()
    old = [bill(engagement, "old") for _ in range(2)]
    middle = [bill(engagement, "corrected") for _ in range(2)]
    values(engagement, old[1], OLD)
    decide(engagement, middle[0], ("supersedes", old[0]))
    assert total(engagement) is None  # the other copy of the replaced bill does not count
    values(engagement, middle[1], CORRECTED)
    assert total(engagement) == co2e(CORRECTED)
    last = [bill(engagement, "third") for _ in range(2)]
    decide(engagement, last[0], ("supersedes", middle[0]))
    assert total(engagement) is None
    values(engagement, last[accepted % 2], THIRD)
    old_again, middle_again = bill(engagement, "old"), bill(engagement, "corrected")
    values(engagement, old_again, OLD)
    values(engagement, middle_again, CORRECTED)
    assert total(engagement) == co2e(THIRD)


def test_two_bills_marked_as_replacing_each_other_both_count_once() -> None:
    engagement, _ = setup()
    old, new = [bill(engagement, "old") for _ in range(2)], [bill(engagement, "corrected") for _ in range(2)]
    values(engagement, old[1], OLD)
    values(engagement, new[1], CORRECTED)
    decide(engagement, old[0], ("superseded_by", new[0]))
    decide(engagement, new[0], ("superseded_by", old[0]))
    assert total(engagement) == co2e(OLD, CORRECTED)


def test_the_old_bill_sent_back_as_the_correction_of_its_correction_counts_once() -> None:
    engagement, _ = setup()
    old = bill(engagement, "old")
    new = bill(engagement, "corrected")
    decide(engagement, new, ("supersedes", old))
    back = bill(engagement, "old")
    decide(engagement, back, ("supersedes", new))
    for document, therms in ((old, OLD), (new, CORRECTED), (back, OLD), (bill(engagement, "corrected"), CORRECTED)):
        values(engagement, document, therms)
    assert total(engagement) == co2e(OLD)


@pytest.mark.parametrize("accepted", [1, 2], ids=["the-file-named", "another-copy"])
def test_a_file_marked_as_replaced_by_its_own_copy_counts_once(accepted: int) -> None:
    engagement, _ = setup()
    files = [bill(engagement, "old") for _ in range(3)]
    decide(engagement, files[0], ("superseded_by", files[1]))
    values(engagement, files[0], OLD)
    values(engagement, files[accepted], OLD)
    assert total(engagement) == co2e(OLD)


def test_a_withdrawn_replacement_is_stood_in_for_by_its_copy_and_without_one_the_old_bill_returns() -> None:
    engagement, _ = setup()
    old, new = bill(engagement, "old"), bill(engagement, "corrected")
    values(engagement, old, OLD)
    decide(engagement, new, ("supersedes", old), disposition="withdrawn")
    assert total(engagement) == co2e(OLD)  # as before: nothing replaces it
    copy = bill(engagement, "corrected")
    assert total(engagement) is None
    values(engagement, copy, CORRECTED)
    assert total(engagement) == co2e(CORRECTED)
    decide(engagement, copy, disposition="withdrawn")
    assert total(engagement) == co2e(OLD)


def test_a_replacement_a_person_marked_as_a_duplicate_is_stood_in_for_by_its_copy() -> None:
    engagement, _ = setup()
    old, new, copy = bill(engagement, "old"), bill(engagement, "corrected"), bill(engagement, "corrected")
    values(engagement, old, OLD)
    values(engagement, copy, CORRECTED)
    decide(engagement, new, ("supersedes", old), ("duplicate", copy))
    assert total(engagement) == co2e(CORRECTED)


def test_a_restored_copy_counts_beside_the_file_and_what_they_replace_stays_replaced() -> None:
    engagement, _ = setup()
    old = bill(engagement, "old")
    values(engagement, old, OLD)
    new, copy = bill(engagement, "corrected"), bill(engagement, "corrected")
    decide(engagement, new, ("supersedes", old))
    values(engagement, new, CORRECTED)
    values(engagement, copy, CORRECTED)
    decide(engagement, copy, ("not_duplicate", new))
    assert total(engagement) == co2e(CORRECTED, CORRECTED)  # as the person said
    decide(engagement, new, ("supersedes", old), disposition="withdrawn")
    assert total(engagement) == co2e(CORRECTED)  # the restored copy still stands for the correction


@pytest.mark.parametrize("named", ["file", "part"])
def test_a_split_replacement_sent_again_still_replaces_the_old_bill(named: str) -> None:
    engagement, _ = setup()
    old = bill(engagement, "old")
    values(engagement, old, OLD)
    new = bill(engagement, "corrected")
    parts = [part_of(engagement, new) for _ in range(2)]
    decide(engagement, new if named == "file" else parts[0], ("supersedes", old))
    assert total(engagement) is None
    copy = bill(engagement, "corrected")
    values(engagement, copy, CORRECTED)  # the split file has nothing accepted: its copy counts
    assert total(engagement) == co2e(CORRECTED)


def test_a_replaced_split_file_takes_its_parts_and_its_copies_with_it() -> None:
    engagement, _ = setup()
    old = bill(engagement, "old")
    parts = [part_of(engagement, old) for _ in range(2)]
    for part in parts:
        values(engagement, part, OLD)
    copy = bill(engagement, "old")
    values(engagement, copy, OLD)
    assert total(engagement) == co2e(OLD, OLD)
    new = bill(engagement, "corrected")
    decide(engagement, new, ("supersedes", old))
    assert total(engagement) is None
    values(engagement, new, CORRECTED)
    assert total(engagement) == co2e(CORRECTED)


def test_a_withdrawn_identical_file_named_as_the_replacement_takes_no_figure_away() -> None:
    engagement, _ = setup()
    first, second, third = (bill(engagement, "old") for _ in range(3))
    values(engagement, first, OLD)
    decide(engagement, third, disposition="withdrawn")
    decide(engagement, first, ("superseded_by", third))
    decide(engagement, second, ("superseded_by", third))
    assert total(engagement) == co2e(OLD)


def test_the_parts_of_a_replaced_file_stay_out_when_it_is_also_marked_as_replaced_by_its_copy() -> None:
    engagement, _ = setup()
    old, copy = bill(engagement, "old"), bill(engagement, "old")
    values(engagement, part_of(engagement, old), OLD)
    new = bill(engagement, "corrected")
    values(engagement, new, CORRECTED)
    decide(engagement, old, ("superseded_by", copy))
    decide(engagement, new, ("supersedes", old))
    assert total(engagement) == co2e(CORRECTED)


def test_a_part_of_a_withdrawn_file_named_as_the_replacement_replaces_nothing() -> None:
    engagement, _ = setup()
    old, _copy = bill(engagement, "old"), bill(engagement, "old")
    values(engagement, old, OLD)
    new = bill(engagement, "corrected")
    part = part_of(engagement, new)
    decide(engagement, part, ("supersedes", old))
    assert total(engagement) is None
    decide(engagement, new, disposition="withdrawn")
    assert total(engagement) == co2e(OLD)


def test_old_bytes_brought_back_and_then_sent_once_more_count_once() -> None:
    engagement, _ = setup()
    old = bill(engagement, "old")
    new = bill(engagement, "corrected")
    decide(engagement, new, ("supersedes", old))
    back = bill(engagement, "old")
    decide(engagement, back, ("supersedes", new))
    again = bill(engagement, "old")
    decide(engagement, back, ("supersedes", new), ("superseded_by", again))
    for document, therms in ((old, OLD), (new, CORRECTED), (back, OLD), (again, OLD)):
        values(engagement, document, therms)
    assert total(engagement) == co2e(OLD)


def test_two_replacements_that_go_round_through_a_part_are_ignored_like_any_loop() -> None:
    engagement, _ = setup()
    old = [bill(engagement, "old") for _ in range(2)]
    new = bill(engagement, "corrected")
    part = part_of(engagement, new)
    values(engagement, old[0], OLD)
    values(engagement, part, CORRECTED)
    decide(engagement, part, ("supersedes", old[0]))
    assert total(engagement) == co2e(CORRECTED)
    decide(engagement, old[0], ("supersedes", new))
    assert total(engagement) == co2e(OLD, CORRECTED)  # each bill once: neither claim is read


def test_parts_that_replace_each_other_with_no_identical_file_are_read_as_before() -> None:
    engagement, _ = setup()
    first, second = bill(engagement, "old"), bill(engagement, "corrected")
    parts = [part_of(engagement, first), part_of(engagement, second)]
    values(engagement, parts[0], OLD)
    values(engagement, parts[1], CORRECTED)
    decide(engagement, first, ("superseded_by", parts[1]))
    decide(engagement, second, ("superseded_by", parts[0]))
    assert total(engagement) == co2e(OLD, CORRECTED)


def uploads(engagement: str, order: str) -> tuple[str, str, str]:
    """The old bill and two files of its correction, the old one uploaded first or last."""

    if order == "old-first":
        old = bill(engagement, "old")
        return old, bill(engagement, "corrected"), bill(engagement, "corrected")
    first, second = bill(engagement, "corrected"), bill(engagement, "corrected")
    return bill(engagement, "old"), first, second


@pytest.mark.parametrize("order", ["old-first", "correction-first"])
@pytest.mark.parametrize("marked", [0, 1], ids=["named", "copy"])
@pytest.mark.parametrize("accepted", [False, True], ids=["copy-not-accepted", "copy-accepted"])
def test_a_correction_marked_a_duplicate_of_the_bill_it_replaced_brings_the_old_bill_back_once(
        order: str, marked: int, accepted: bool) -> None:
    engagement, _ = setup()
    old, *new = uploads(engagement, order)
    values(engagement, old, OLD)
    decide(engagement, new[0], ("supersedes", old))
    if accepted:
        values(engagement, new[1], CORRECTED)
    before = total(engagement)
    assert before == (co2e(CORRECTED) if accepted else None)
    claim = [("supersedes", old)] if marked == 0 else []
    decide(engagement, new[marked], *claim, ("duplicate", old))
    assert total(engagement) == co2e(OLD)
    decide(engagement, new[marked], *claim)  # taken back
    assert total(engagement) == before


def test_the_mark_cancels_a_replacement_written_on_the_old_bill() -> None:
    engagement, _ = setup()
    old, new, copy = uploads(engagement, "old-first")
    values(engagement, old, OLD)
    values(engagement, copy, CORRECTED)
    decide(engagement, old, ("superseded_by", new))
    decide(engagement, new, ("duplicate", old))
    assert total(engagement) == co2e(OLD)


@pytest.mark.parametrize("copies_of", ["the-correction", "none"])
def test_in_a_chain_the_mark_cancels_only_the_last_replacement(copies_of: str) -> None:
    engagement, _ = setup()
    old, middle, last = bill(engagement, "old"), bill(engagement, "corrected"), bill(engagement, "third")
    values(engagement, old, OLD)
    values(engagement, middle, CORRECTED)
    if copies_of == "the-correction":
        values(engagement, bill(engagement, "third"), THIRD)
    else:
        values(engagement, last, THIRD)
    decide(engagement, middle, ("supersedes", old))
    decide(engagement, last, ("supersedes", middle))
    assert total(engagement) == co2e(THIRD)
    decide(engagement, last, ("supersedes", middle), ("duplicate", middle))
    assert total(engagement) == co2e(CORRECTED)


def test_marks_all_the_way_down_a_chain_count_the_first_bill_once() -> None:
    engagement, _ = setup()
    old = bill(engagement, "old")
    middle = [bill(engagement, "corrected") for _ in range(2)]
    last = [bill(engagement, "third") for _ in range(2)]
    for document, therms in ((old, OLD), (middle[1], CORRECTED), (last[1], THIRD)):
        values(engagement, document, therms)
    decide(engagement, middle[0], ("supersedes", old), ("duplicate", old))
    decide(engagement, last[0], ("supersedes", middle[0]), ("duplicate", middle[0]))
    assert total(engagement) == co2e(OLD)


def test_a_mark_on_a_correction_that_was_corrected_again_brings_nothing_back_beside_it() -> None:
    engagement, _ = setup()
    old = bill(engagement, "old")
    middle = [bill(engagement, "corrected") for _ in range(2)]
    last = bill(engagement, "third")
    values(engagement, old, OLD)
    values(engagement, last, THIRD)
    decide(engagement, middle[0], ("supersedes", old), ("duplicate", old))
    decide(engagement, last, ("supersedes", middle[0]))
    assert total(engagement) == co2e(THIRD)


def test_a_mark_naming_an_old_bill_that_was_withdrawn_leaves_the_correction_to_its_copy() -> None:
    engagement, _ = setup()
    old, new, copy = uploads(engagement, "old-first")
    values(engagement, copy, CORRECTED)
    decide(engagement, old, disposition="withdrawn")
    decide(engagement, new, ("supersedes", old), ("duplicate", old))
    assert total(engagement) == co2e(CORRECTED)


def test_a_mark_on_one_part_of_a_split_correction_is_a_mark_on_that_part_alone() -> None:
    engagement, _ = setup()
    old, new = bill(engagement, "old"), bill(engagement, "corrected")
    bill(engagement, "corrected")
    values(engagement, old, OLD)
    parts = [part_of(engagement, new) for _ in range(2)]
    for part in parts:
        values(engagement, part, CORRECTED)
    decide(engagement, new, ("supersedes", old))
    assert total(engagement) == co2e(CORRECTED, CORRECTED)
    decide(engagement, parts[0], ("duplicate", old))
    assert total(engagement) == co2e(CORRECTED)


def test_a_correction_marked_as_two_old_bills_goes_by_the_one_that_is_left() -> None:
    engagement, _ = setup()
    gone, old = bill(engagement, "old"), bill(engagement, "third")
    new = [bill(engagement, "corrected") for _ in range(3)]
    values(engagement, old, THIRD)
    values(engagement, new[2], CORRECTED)
    decide(engagement, gone, disposition="withdrawn")
    decide(engagement, new[0], ("supersedes", gone), ("duplicate", gone))
    decide(engagement, new[1], ("supersedes", old), ("duplicate", old))
    assert total(engagement) == co2e(THIRD)


def test_a_mark_that_names_a_withdrawn_bill_does_not_undo_the_mark_made_on_its_correction() -> None:
    engagement, _ = setup()
    gone = bill(engagement, "old")
    middle = [bill(engagement, "corrected") for _ in range(2)]
    last = [bill(engagement, "third") for _ in range(2)]
    values(engagement, middle[1], CORRECTED)
    values(engagement, last[1], THIRD)
    decide(engagement, gone, disposition="withdrawn")
    decide(engagement, middle[0], ("supersedes", gone), ("duplicate", gone))
    decide(engagement, last[0], ("supersedes", middle[0]), ("duplicate", middle[0]))
    assert total(engagement) == co2e(CORRECTED)


def test_a_correction_of_the_correction_made_by_a_part_and_then_marked_a_duplicate_does_not_block_the_mark() -> None:
    engagement, _ = setup()
    old = bill(engagement, "old")
    middle = [bill(engagement, "corrected") for _ in range(2)]
    last = bill(engagement, "third")
    part = part_of(engagement, last)
    values(engagement, old, OLD)
    values(engagement, middle[1], CORRECTED)
    decide(engagement, part, ("supersedes", middle[0]))
    decide(engagement, last, ("duplicate", middle[0]))
    decide(engagement, middle[0], ("supersedes", old), ("duplicate", old))
    assert total(engagement) == co2e(OLD)


def test_two_bills_that_replace_each_other_through_a_part_of_a_split_file_still_count_once() -> None:
    engagement, _ = setup()
    old, new, copy = bill(engagement, "old"), bill(engagement, "corrected"), bill(engagement, "old")
    _third = bill(engagement, "old")
    mine, theirs = part_of(engagement, old), part_of(engagement, new)
    values(engagement, mine, OLD)
    values(engagement, theirs, CORRECTED)
    decide(engagement, old, ("supersedes", new))
    decide(engagement, theirs, ("supersedes", copy))
    assert total(engagement) == co2e(OLD)


def test_a_loop_through_identical_files_never_replaces_the_file_chosen_to_count() -> None:
    engagement, _ = setup()
    other = bill(engagement, "corrected")
    same = [bill(engagement, "old") for _ in range(3)]
    values(engagement, other, CORRECTED)
    for document in same:
        values(engagement, document, OLD)
    decide(engagement, same[0], ("superseded_by", other))
    decide(engagement, same[1], ("supersedes", other))
    decide(engagement, same[2], ("superseded_by", same[0]), ("supersedes", other))
    assert total(engagement) == co2e(OLD)


# --- one test for each limit of the rule ----------------------------------------------------------


def test_a_withdrawn_identical_file_named_as_the_replacement_replaces_nothing_though_another_is_left() -> None:
    engagement, _ = setup()
    first, second, _third = (bill(engagement, "old") for _ in range(3))
    values(engagement, first, OLD)
    decide(engagement, first, ("superseded_by", second))
    decide(engagement, second, disposition="withdrawn")
    assert total(engagement) == co2e(OLD)


def test_a_part_of_a_withdrawn_identical_file_named_as_the_replacement_replaces_nothing() -> None:
    engagement, _ = setup()
    first, second, _third = (bill(engagement, "old") for _ in range(3))
    values(engagement, first, OLD)
    decide(engagement, part_of(engagement, second), ("supersedes", first))
    decide(engagement, second, disposition="withdrawn")
    assert total(engagement) == co2e(OLD)


def test_the_parts_of_a_replaced_bill_stay_out_when_the_correction_was_withdrawn_and_corrected() -> None:
    engagement, _ = setup()
    old = bill(engagement, "old")
    values(engagement, part_of(engagement, old), OLD)
    middle, _copy = bill(engagement, "corrected"), bill(engagement, "corrected")
    decide(engagement, middle, ("supersedes", old), disposition="withdrawn")
    last = bill(engagement, "third")
    values(engagement, last, THIRD)
    decide(engagement, last, ("supersedes", middle))
    assert total(engagement) == co2e(THIRD)


def test_a_contradiction_among_bills_with_no_identical_file_is_read_as_before_whatever_else_is_uploaded() -> None:
    engagement, _ = setup()
    first, second = bill(engagement, "old"), bill(engagement, "corrected")
    mine, part = part_of(engagement, first), part_of(engagement, second)
    values(engagement, mine, OLD)
    values(engagement, part, CORRECTED)
    decide(engagement, first, ("superseded_by", part))
    decide(engagement, second, ("superseded_by", first))
    before = total(engagement)
    assert before == co2e(CORRECTED)
    bill(engagement, "third"), bill(engagement, "third")  # identical files that have nothing to do with it
    assert total(engagement) == before
