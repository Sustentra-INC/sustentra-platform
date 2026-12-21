"""The fictional other-fuels set for ``ai_first_compare``: it builds outside the repository, the key names only files
the set has, the rules read none of it wrongly, and every document is one the other-fuels spec reads. No AI call."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.tools.accuracy import ai_first_compare as cmp
from backend.tools.accuracy import other_fuels_set as ofs


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("other-fuels")
    ofs.build(out)
    return out


def test_the_key_and_the_documents_match(built: Path) -> None:
    key = cmp.read_key(built / "key.csv")
    files = {p.name for p in (built / "documents").iterdir()}
    assert set(key) == files and len(files) >= 8
    assert {row.document_type for rows in key.values() for row in rows} == {"other_fuels"}
    assert all(row.quantity is not None and row.unit in {"gal", "L"} for rows in key.values() for row in rows)
    assert {Path(f).suffix for f in files} == {".pdf", ".csv", ".xlsx"}


def test_the_free_run_plans_every_document_for_the_other_fuels_spec(built: Path, tmp_path: Path,
                                                                    capsys: pytest.CaptureFixture[str]) -> None:
    assert cmp.main([str(built / "documents"), str(built / "key.csv"), "--out", str(tmp_path / "out")]) == 0
    printed = capsys.readouterr()
    assert "would read 8 documents AI-first" in printed.err and "No AI call made" in printed.err
    assert "rules: correct 100.0%" in printed.out  # what the rules read is right; they miss some, never misread
    assert "AI cost $0.0000" in printed.out


def test_the_builder_refuses_the_repository() -> None:
    inside = Path(__file__).resolve().parent / "out-should-not-exist"
    with pytest.raises(SystemExit):
        ofs.main([str(inside)])
    assert not inside.exists()
