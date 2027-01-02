"""A signature asks again when an upload alone changes which identical or replaced files count."""

from __future__ import annotations

import pytest

from backend.tests.db.test_replaced_copies_db import CORRECTED, OLD, THIRD, bill, co2e, decide
from backend.tests.db.test_same_bytes_db import (  # noqa: F401 - the autouse fixtures come with these
    BASE,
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

TARGETS = (("calc_line", "s1:stationary:natural-gas:company"), ("page", "verification"),
           ("verification_block", "scope1"), ("verification_block", "scope2"))
OTHER = 50


def sign(engagement: str) -> None:
    for kind, key in TARGETS:
        got = req("POST", f"{BASE}/{engagement}/signoffs",
                  body={"target_type": kind, "target_key": key, "action": "sign"})
        assert got.status_code == 201, got.text


def stale(engagement: str) -> dict[tuple[str, str], bool]:
    items = req("GET", f"{BASE}/{engagement}/signoffs").json()["items"]
    return {(i["target_type"], i["target_key"]): i["stale"] for i in items}


def current() -> dict[tuple[str, str], bool]:
    return {target: False for target in TARGETS}


def all_ask() -> dict[tuple[str, str], bool]:
    return {target: True for target in TARGETS}


def pages(asks: bool) -> dict[tuple[str, str], bool]:
    return {target: asks for target in TARGETS if target[0] != "calc_line"}


def others(got: dict[tuple[str, str], bool]) -> dict[tuple[str, str], bool]:
    return {target: asks for target, asks in got.items() if target[0] != "calc_line"}


def start() -> tuple[str, str]:
    engagement, _ = setup()
    values(engagement, bill(engagement, "other"), OTHER)
    return engagement, bill(engagement, "old")


def test_the_file_of_a_withdrawn_correction_uploaded_again() -> None:
    engagement, old = start()
    values(engagement, old, OLD)
    correction = bill(engagement, "corrected")
    decide(engagement, correction, ("supersedes", old), disposition="withdrawn")
    sign(engagement)
    assert total(engagement) == co2e(OTHER, OLD) and stale(engagement) == current()
    bill(engagement, "corrected")  # nobody accepts or clicks anything
    assert total(engagement) == co2e(OTHER)
    assert stale(engagement) == all_ask()


def test_a_file_with_contradicting_replacements_and_a_copy_uploaded() -> None:
    engagement, old = start()
    second, third = bill(engagement, "corrected"), bill(engagement, "third")
    for document, therms in ((old, OLD), (second, CORRECTED), (third, THIRD)):
        values(engagement, document, therms)
    decide(engagement, old, ("supersedes", second), ("superseded_by", third))
    decide(engagement, second, ("supersedes", third))  # the three go round: none of it is read
    sign(engagement)
    before = total(engagement)
    assert before == co2e(OTHER, OLD, CORRECTED, THIRD)
    bill(engagement, "corrected")
    assert total(engagement) != before
    assert stale(engagement) == all_ask()


@pytest.mark.parametrize("which", ["counting", "replaced", "correction", "unrelated"])
def test_a_copy_that_changes_nothing_leaves_every_signature_current(which: str) -> None:
    engagement, old = start()
    values(engagement, old, OLD)
    correction = bill(engagement, "corrected")
    values(engagement, correction, CORRECTED)
    if which in ("replaced", "correction"):
        decide(engagement, correction, ("supersedes", old))
    sign(engagement)
    before = total(engagement)
    for _ in range(2):  # the first copy of a file, and one more
        if which == "unrelated":
            bill(engagement, "third")
        else:
            bill(engagement, "corrected" if which == "correction" else "old")
        assert total(engagement) == before
        assert stale(engagement) == current()


def test_a_split_file_uploaded_again_changes_nothing() -> None:
    engagement, old = start()
    values(engagement, part_of(engagement, old), OLD)
    sign(engagement)
    part_of(engagement, bill(engagement, "old"))
    assert total(engagement) == co2e(OTHER, OLD)
    assert stale(engagement) == current()


def test_withdrawing_and_restoring_the_correction() -> None:
    engagement, old = start()
    values(engagement, old, OLD)
    correction, _copy = bill(engagement, "corrected"), bill(engagement, "corrected")
    values(engagement, correction, CORRECTED)
    decide(engagement, correction, ("supersedes", old))
    sign(engagement)
    decide(engagement, correction, ("supersedes", old), disposition="withdrawn")  # its copy stands in, unaccepted
    assert total(engagement) == co2e(OTHER)
    assert others(stale(engagement)) == pages(True)
    decide(engagement, correction, ("supersedes", old))
    assert total(engagement) == co2e(OTHER, CORRECTED)
    assert stale(engagement) == current()
