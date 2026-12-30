"""GET .../documents/{id}/locations: how requests wait their turn to read a file."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import anyio
import anyio.to_thread
import pytest

from backend.app.api import methodology_review as mr


def test_requests_wait_outside_the_threadpool_and_a_pdf_never_waits_behind_a_workbook(
        monkeypatch: pytest.MonkeyPatch) -> None:
    release, reading = threading.Event(), []

    def placed(found: Any, path: Any, media: str | None, *rest: Any) -> list[str]:
        if media != "application/pdf":
            reading.append(1)
            release.wait(5)
        return [str(media)]

    monkeypatch.setattr(mr, "_placed", placed)
    found: list[Any] = [("f", {})]
    done: list[list[Any]] = []

    async def ask(media: str) -> None:
        done.append(await mr._place_in_turn(found, Path("x"), media, "doc", None))

    async def main() -> None:
        async with anyio.create_task_group() as tasks:
            for _ in range(5):
                tasks.start_soon(ask, "application/vnd.ms-excel")
            await anyio.sleep(0.2)
            assert len(reading) == 1  # one workbook at a time: the memory bound
            assert anyio.to_thread.current_default_thread_limiter().borrowed_tokens == 0
            with anyio.fail_after(1):
                assert await mr._place_in_turn(found, Path("x"), "application/pdf", "doc", None) == ["application/pdf"]
            release.set()

    try:
        anyio.run(main)
    finally:
        release.set()
    assert len(done) == 5
