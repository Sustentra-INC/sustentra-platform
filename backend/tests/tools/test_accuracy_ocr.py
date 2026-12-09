"""AI-T1 --ocr: Textract stubbed (no network, no AWS credentials), cache, cap and Read in part."""

from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from backend.scripts import ai_t1_run as t1
from backend.tools.accuracy.ocr import CachingTextractClient, OcrMeter, OcrSetup, ocr_gap

LINES = ["Acme Power Company", "Electric Bill", "Usage 32,400 kWh", "Total due 4,120.55"]


class StubTextract:
    def __init__(self, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    def analyze_document(self, **kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("AccessDeniedException: textract:AnalyzeDocument")
        return {"Blocks": [{"Id": f"l{i}", "BlockType": "LINE", "Text": t, "Page": 1, "Confidence": 99.0,
                            "Geometry": {"BoundingBox": {"Left": 0.1, "Top": 0.05 * i, "Width": 0.5, "Height": 0.04}}}
                           for i, t in enumerate(LINES)]}


def _photo(folder: Path, name: str = "scan.png", shade: int = 200) -> Path:
    buffer = io.BytesIO()
    Image.new("RGB", (400, 300), (shade, shade, shade)).save(buffer, "PNG")
    path = folder / name
    path.write_bytes(buffer.getvalue())
    return path


def _setup(tmp_path: Path, stub: StubTextract, cap: float = 2.0) -> OcrSetup:
    return OcrSetup(tmp_path / "cache", cap, "us-east-1", real_factory=lambda: stub)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TEXTRACT_ENABLED", "TEXTRACT_FEATURE_TYPES", "TEXTRACT_REGION"):
        monkeypatch.delenv(name, raising=False)


def test_ocr_off_leaves_a_photo_halted_and_never_touches_textract(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    path = _photo(docs)
    doc = t1.rules_reader()(path)
    assert doc["extractor"].halt_code == "ocr_required" and doc["not_read"] is None
    assert os.environ.get("TEXTRACT_ENABLED") is None  # nothing was left switched on


def test_ocr_on_reads_the_photo_through_the_production_path_and_counts_the_page(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    path = _photo(docs)
    stub = StubTextract()
    ocr = _setup(tmp_path, stub)
    doc = t1.rules_reader(ocr)(path)
    assert doc["extractor"].halt_code != "ocr_required" and doc["not_read"] is None
    assert any("Usage 32,400 kWh" in line for line in doc["extractor"].line_texts)
    assert (stub.calls, ocr.meter.billed_pages, ocr.meter.spent_micro) == (1, 1, 65_000)  # FORMS+TABLES, $0.065
    assert os.environ.get("TEXTRACT_ENABLED") is None


def test_a_rerun_is_served_from_the_cache_and_pays_nothing(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    path = _photo(docs)
    first = _setup(tmp_path, StubTextract())
    t1.rules_reader(first)(path)
    second_stub = StubTextract()
    second = _setup(tmp_path, second_stub)
    doc = t1.rules_reader(second)(path)
    assert second_stub.calls == 0 and second.meter.cached_pages == 1 and second.meter.spent_micro == 0
    assert any("Total due" in line for line in doc["extractor"].line_texts)
    files = list((tmp_path / "cache").iterdir())
    assert len(files) == 1 and oct(files[0].stat().st_mode & 0o777) == "0o600"
    assert oct((tmp_path / "cache").stat().st_mode & 0o777) == "0o700"


def test_a_page_that_could_pass_the_cap_is_refused_and_the_document_is_read_in_part(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    stub = StubTextract()
    ocr = _setup(tmp_path, stub, cap=0.10)  # room for one $0.065 page
    first = t1.rules_reader(ocr)(_photo(docs, "a.png", 200))
    second = t1.rules_reader(ocr)(_photo(docs, "b.png", 100))
    assert first["not_read"] is None
    assert second["not_read"] and "scan_cap_reached" in second["not_read"]
    assert (stub.calls, ocr.meter.refused_pages, ocr.meter.billed_pages) == (1, 1, 1)
    assert ocr.meter.spent_micro <= ocr.meter.cap_micro


def test_a_failed_ocr_is_recorded_as_read_in_part_and_costs_nothing(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    ocr = _setup(tmp_path, StubTextract(fail=True))
    doc = t1.rules_reader(ocr)(_photo(docs))
    assert doc["not_read"] and "textract_call_failed" in doc["not_read"]
    assert (ocr.meter.failed_pages, ocr.meter.billed_pages, ocr.meter.spent_micro) == (1, 0, 0)
    assert not list((tmp_path / "cache").iterdir())  # a failure is never cached


def test_the_ai_reader_and_the_rules_share_one_ocr_reading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.tools.accuracy import independent

    seen: list[bool] = []
    monkeypatch.setattr(independent, "read_document", lambda *a, **k: seen.append(k["ocr"]) or {})
    monkeypatch.setattr(independent, "build_ai", lambda client, base=None: (None, None, None, None))
    settings, _ = t1.ai_settings(5.0, "fictional-key")
    t1.ai_reader(object(), settings, ocr=_setup(tmp_path, StubTextract()))(tmp_path / "x")  # type: ignore[arg-type]
    t1.ai_reader(object(), settings)(tmp_path / "x")  # type: ignore[arg-type]
    assert seen == [True, False]


def test_ocr_gap_names_only_ocr_failures() -> None:
    assert ocr_gap(None) is None and ocr_gap({"warnings": [{"code": "empty_page_text"}]}) is None
    assert "ocr_page_failed" in str(ocr_gap({"warnings": [{"code": "ocr_page_failed"}, {"code": "x"}]}))


def test_the_cache_key_separates_files_and_modes() -> None:
    k = CachingTextractClient.key
    assert k(b"a", ["FORMS"]) != k(b"b", ["FORMS"]) != k(b"b", []) and k(b"a", ["TABLES", "FORMS"]) == k(b"a", ["FORMS", "TABLES"])
    assert OcrMeter(2.0).cap_micro == 2_000_000


def test_cli_flags_and_the_cache_must_be_outside_the_repo(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = t1.parse_args(["--set", "T", "d", "k"])
    assert (args.ocr, args.max_ocr_usd, str(args.ocr_cache).endswith("sustentra-ai-t1-ocr")) == (False, 2.0, True)
    docs = tmp_path / "docs"
    docs.mkdir()
    key = tmp_path / "k.csv"
    key.write_text("x")
    repo_cache = Path(t1.__file__).resolve().parents[2] / "ocr-cache-test"
    with pytest.raises(SystemExit, match="inside the repository"):
        t1.main(["--dry-run", "--ocr", "--ocr-cache", str(repo_cache), "--set", "T", str(docs), str(key)])
    assert not repo_cache.exists()
    assert t1.main(["--dry-run", "--ocr", "--max-ocr-usd", "0", "--ocr-cache", str(tmp_path / "c"), "--set", "T",
                    str(docs), str(key)]) == 2
    assert t1.main(["--dry-run", "--region", "us-east-1", "--set", "T", str(docs), str(key)]) == 2


def test_main_with_ocr_reports_pages_and_cost_apart_from_the_ai(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    from backend.tools.accuracy import keys, ocr as ocr_module

    docs = tmp_path / "docs"
    docs.mkdir()
    key = tmp_path / "k.csv"
    key.write_text("x")
    monkeypatch.setattr(keys, "read_key", lambda *_a, **_k: [])
    stub = StubTextract()
    monkeypatch.setattr(ocr_module, "OcrSetup", lambda cache, cap, region: OcrSetup(cache, cap, region, lambda: stub))
    monkeypatch.setattr(t1, "OcrSetup", ocr_module.OcrSetup)
    out = tmp_path / "out"
    assert t1.main(["--dry-run", "--ocr", "--ocr-cache", str(tmp_path / "c"), "--out", str(out), "--set", "T", str(docs),
                    str(key)]) == 0
    assert "OCR: on: 0 pages read by Textract" in (out / "summary.md").read_text()
    assert "OCR (Textract, apart from the AI cost): on:" in capsys.readouterr().out
    off = tmp_path / "off"
    assert t1.main(["--dry-run", "--out", str(off), "--set", "T", str(docs), str(key)]) == 0
    assert "OCR: off" in (off / "summary.md").read_text()
