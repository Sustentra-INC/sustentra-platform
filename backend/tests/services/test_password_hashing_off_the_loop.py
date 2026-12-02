"""bcrypt must not run on the event loop (security sweep L1).

One bcrypt check at cost 12 takes about 0.25 s. In an ``async def`` handler it blocks every other request for that
long, so a handful of logins stalls the whole API. ``hash_password`` / ``verify_password`` therefore have to go
through ``run_in_threadpool`` wherever an ``async def`` calls them.
"""

from __future__ import annotations

import ast
import asyncio
import threading
import time
from pathlib import Path

import pytest

from backend.app.core import security_primitives
from backend.app.services import login as login_service

APP = Path(__file__).resolve().parents[2] / "app"
BCRYPT_CALLS = {"hash_password", "verify_password"}
# Not a server: the one-off command that creates the first provider admin. Nothing else shares its loop.
EXEMPT = {"cli.py"}


def _async_functions(tree: ast.AST) -> list[ast.AsyncFunctionDef]:
    return [node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)]


def _direct_bcrypt_calls(function: ast.AsyncFunctionDef) -> list[int]:
    """Lines where the function calls hash_password/verify_password itself (not as an argument handed on)."""

    lines = []
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            target = node.func
            name = target.id if isinstance(target, ast.Name) else target.attr if isinstance(target, ast.Attribute) else ""
            if name in BCRYPT_CALLS:
                lines.append(node.lineno)
    return lines


def test_no_async_function_calls_bcrypt_directly() -> None:
    offenders = []
    for path in sorted(APP.rglob("*.py")):
        if path.name in EXEMPT and path.parent == APP:
            continue
        for function in _async_functions(ast.parse(path.read_text(), filename=str(path))):
            offenders += [f"{path.relative_to(APP)}:{line} in {function.name}" for line in _direct_bcrypt_calls(function)]
    assert offenders == [], "bcrypt called on the event loop: " + ", ".join(offenders)


def test_bcrypt_has_its_own_limiter_and_every_call_goes_through_it() -> None:
    assert security_primitives.BCRYPT_LIMITER.total_tokens == 8
    for name in ("services/login.py", "services/invite_service.py", "services/password_reset.py"):
        source = (APP / name).read_text()
        assert "run_in_threadpool" not in source, name
        assert "limiter=BCRYPT_LIMITER" in source, name


def test_the_check_would_catch_a_direct_call() -> None:
    tree = ast.parse("async def handler(p):\n    return verify_password(p, None)\n")
    assert _direct_bcrypt_calls(_async_functions(tree)[0]) == [2]
    handed = ast.parse("async def handler(p):\n    return await run_in_threadpool(verify_password, p, None)\n")
    assert _direct_bcrypt_calls(_async_functions(handed)[0]) == []


class _Rows:
    def __init__(self, row: dict | None) -> None:
        self._row = row

    def mappings(self) -> "_Rows":
        return self

    def first(self) -> dict | None:
        return self._row


class _UserDb:
    """Like _FakeDb, but the user exists with a real password hash (the known-user branch)."""

    def __init__(self, password_hash: str) -> None:
        self._row = {"id": "u1", "org_id": None, "email": "known@example.test", "password_hash": password_hash,
                     "status": "active", "role": "provider_admin", "failed_login_count": 0}

    async def execute(self, statement, params=None):  # noqa: ANN001
        return _Rows(self._row)


class _FakeDb:
    """Just enough session for the password step of an unknown user (no org slug: provider scope)."""

    async def execute(self, statement, params=None):  # noqa: ANN001
        return _Rows(None)


@pytest.mark.asyncio
async def test_login_runs_bcrypt_in_a_worker_thread_and_the_loop_keeps_turning(monkeypatch) -> None:
    seen: list[int] = []
    real = security_primitives.verify_password

    def spy(plain, password_hash):  # noqa: ANN001
        seen.append(threading.get_ident())
        return real(plain, password_hash)

    monkeypatch.setattr(login_service, "verify_password", spy)

    async def noop(*_args, **_kwargs) -> None:
        return None

    monkeypatch.setattr(login_service, "set_provider", noop)
    monkeypatch.setattr(login_service, "_audit", noop)
    # The throttle (staging) talks to login_throttle rows; this test is about bcrypt only, so it counts nothing.
    async def not_under_pressure(*_args, **_kwargs) -> bool:
        return False

    async def charge(*_args, **_kwargs) -> login_service.throttle.Charge:
        return login_service.throttle.Charge()

    monkeypatch.setattr(login_service.throttle, "under_pressure", not_under_pressure)
    monkeypatch.setattr(login_service.throttle, "charge", charge)
    monkeypatch.setattr(login_service.throttle, "count_miss", noop)
    monkeypatch.setattr(login_service, "_audit_wait", noop)
    meta = login_service.RequestMeta(ip=None, user_agent=None, request_id=None)

    gaps: list[float] = []
    done = asyncio.Event()

    async def ticker() -> None:
        last = time.perf_counter()
        while not done.is_set():
            await asyncio.sleep(0.005)
            now = time.perf_counter()
            gaps.append(now - last)
            last = now

    watch = asyncio.create_task(ticker())
    try:
        results = await asyncio.gather(*(
            login_service.start_login(_FakeDb(), "nobody@example.test", "x" * 12, None, meta)  # type: ignore[arg-type]
            for _ in range(6)
        ))
    finally:
        done.set()
        await watch

    assert all(result.status == 401 for result in results)
    assert len(seen) == 6 and threading.get_ident() not in seen  # every check ran off the loop thread
    assert max(gaps) < 0.1  # on the loop a single bcrypt check (about 0.25 s) would leave a gap that long


@pytest.mark.asyncio
async def test_a_known_users_wrong_password_is_checked_in_a_worker_thread_through_the_limiter(monkeypatch) -> None:
    seen: list[int] = []
    real = security_primitives.verify_password

    def spy(plain, password_hash):  # noqa: ANN001
        seen.append(threading.get_ident())
        return real(plain, password_hash)

    monkeypatch.setattr(login_service, "verify_password", spy)

    async def noop(*_args, **_kwargs) -> None:
        return None

    async def not_under_pressure(*_args, **_kwargs) -> bool:
        return False

    async def charge(*_args, **_kwargs) -> login_service.throttle.Charge:
        return login_service.throttle.Charge()

    monkeypatch.setattr(login_service, "set_provider", noop)
    monkeypatch.setattr(login_service, "_audit", noop)
    monkeypatch.setattr(login_service, "_audit_wait", noop)
    monkeypatch.setattr(login_service.throttle, "under_pressure", not_under_pressure)
    monkeypatch.setattr(login_service.throttle, "charge", charge)
    monkeypatch.setattr(login_service.throttle, "count_miss", noop)
    monkeypatch.setattr(login_service, "_record_failure", noop, raising=False)
    meta = login_service.RequestMeta(ip=None, user_agent=None, request_id=None)
    stored = security_primitives.hash_password("the-right-password-1")

    borrowed: list[int] = []
    limiter = security_primitives.BCRYPT_LIMITER
    gaps: list[float] = []
    done = asyncio.Event()

    async def ticker() -> None:
        last = time.perf_counter()
        while not done.is_set():
            await asyncio.sleep(0.005)
            now = time.perf_counter()
            gaps.append(now - last)
            last = now
            borrowed.append(limiter.borrowed_tokens)

    watch = asyncio.create_task(ticker())
    try:
        results = await asyncio.gather(*(
            login_service.start_login(_UserDb(stored), "known@example.test", "wrong-password-xx", None, meta)  # type: ignore[arg-type]
            for _ in range(4)
        ))
    finally:
        done.set()
        await watch

    assert all(result.status == 401 for result in results)
    assert len(seen) == 4 and threading.get_ident() not in seen
    assert max(borrowed) >= 1  # the checks held limiter tokens while they ran
    assert max(gaps) < 0.1
