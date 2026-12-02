"""Security sweep M2 + M4: sign-in throttling through the real app and database.

* M2: wrong second-factor codes count per user across challenges and resends.
* M4: a wait answers alike for a real and an unknown email, and a stranger's IP cannot hold a user out.

Needs TEST_DATABASE_URL (owner, seeding) and TEST_APP_DATABASE_URL (app_user). Time is moved by monkeypatching
``login_service.utcnow``; client IPs by giving each httpx client its own ASGI ``client`` address.
"""

from __future__ import annotations

import asyncio
import os
import statistics
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core import db
from backend.app.core.config import Settings
from backend.app.core.rate_limit import limiter
from backend.app.core.security_primitives import hash_password
from backend.app.main import create_app
from backend.app.services import login as login_service
from backend.app.services import login_throttle as throttle
from backend.app.services.otp_delivery import get_otp_sender

asyncpg = pytest.importorskip("asyncpg")
httpx = pytest.importorskip("httpx")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")
pytestmark = pytest.mark.skipif(not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set")

ORIGIN = "https://app.sustentra.test"
HEADERS = {"Origin": ORIGIN}
ORG = uuid.UUID("aaaaaaaa-0000-0000-0000-0000000000e7")
ALICE = uuid.UUID("aaaaaaaa-1111-0000-0000-0000000000e7")
PASSWORD = "violet tractor sings at dawn"
_HASH = hash_password(PASSWORD)
HOME = "198.51.100.7"  # where the real user signs in from
ATTACKER = "203.0.113.66"


async def _admin(sql: str, *args: Any) -> list[Any]:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


async def _seed() -> None:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        await conn.execute("TRUNCATE sessions, auth_tokens, users, organizations CASCADE")
        await conn.execute("TRUNCATE audit_logs, login_throttle")
        await conn.execute("INSERT INTO organizations (id, name, slug) VALUES ($1, 'Acme', 'acme')", ORG)
        await conn.execute(
            "INSERT INTO users (id, org_id, email, role, password_hash, status) "
            "VALUES ($1, $2, 'alice@acme.test', 'org_admin', $3, 'active')", ALICE, ORG, _HASH)
    finally:
        await conn.close()


@pytest.fixture(autouse=True)
def seeded() -> None:
    limiter.reset()
    asyncio.run(_seed())


class Clock:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.offset = timedelta()
        monkeypatch.setattr(login_service, "utcnow", lambda: datetime.now(UTC) + self.offset)

    def advance(self, delta: timedelta) -> None:
        self.offset += delta


class World:
    """One app; a client per IP; the emailed codes."""

    def __init__(self, app: Any, sent: list[tuple[str, str]]) -> None:
        self.app, self.sent = app, sent
        self._clients: dict[str, Any] = {}

    def at(self, ip: str) -> Any:
        if ip not in self._clients:
            transport = httpx.ASGITransport(app=self.app, client=(ip, 51000))
            self._clients[ip] = httpx.AsyncClient(transport=transport, base_url="https://testserver")
        return self._clients[ip]

    async def login(self, ip: str = HOME, email: str = "alice@acme.test", password: str = PASSWORD,
                    org_slug: str | None = "acme") -> Any:
        body: dict[str, Any] = {"email": email, "password": password}
        if org_slug is not None:
            body["org_slug"] = org_slug
        return await self.at(ip).post("/api/v1/auth/login", json=body, headers=HEADERS)

    async def verify(self, challenge_id: str, code: str, ip: str = HOME) -> Any:
        return await self.at(ip).post("/api/v1/auth/login/verify", json={"challenge_id": challenge_id, "code": code},
                                      headers=HEADERS)

    async def resend(self, challenge_id: str, ip: str = HOME) -> Any:
        return await self.at(ip).post("/api/v1/auth/login/resend", json={"challenge_id": challenge_id}, headers=HEADERS)

    async def close(self) -> None:
        for client in self._clients.values():
            await client.aclose()


def run(scenario: Callable[[World], Awaitable[None]]) -> None:
    async def main() -> None:
        engine = db.create_engine(APP_URL or "", pool_size=4, max_overflow=0)
        app = create_app(Settings(environment="test", git_sha="t", ALLOWED_ORIGINS=ORIGIN))  # type: ignore[call-arg]
        sessionmaker = db.build_sessionmaker(engine)
        sent: list[tuple[str, str]] = []

        async def session_dep() -> AsyncIterator[AsyncSession]:
            async with sessionmaker() as session, session.begin():
                yield session

        app.dependency_overrides[db.get_db_session] = session_dep
        app.dependency_overrides[get_otp_sender] = lambda: (lambda to, code: sent.append((to, code)))
        world = World(app, sent)
        try:
            await scenario(world)
        finally:
            await world.close()
            await engine.dispose()

    asyncio.run(main())


async def wait_left(scope: str, offset: timedelta = timedelta()) -> int:
    """Seconds left on the longest wait of a scope, from the row itself. (The Retry-After header is the larger of
    this and the rate limiter's window reset, so it is not an exact reading of the wait.)"""

    rows = await _admin("SELECT blocked_until FROM login_throttle WHERE scope = $1 AND blocked_until IS NOT NULL", scope)
    now = datetime.now(UTC) + offset
    return max((int((r["blocked_until"] - now).total_seconds()) + 1 for r in rows), default=0)


def _wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


async def _new_challenge(world: World, ip: str = HOME) -> tuple[str, str]:
    response = await world.login(ip)
    assert response.status_code == 200, response.text
    return response.json()["challenge_id"], world.sent[-1][1]


# --- M4: a wait answers alike for real and unknown accounts ------------------------------------------------

def test_waiting_and_unknown_accounts_answer_alike() -> None:
    async def scenario(world: World) -> None:
        for email in ("alice@acme.test", "nobody@acme.test"):
            answers = [await world.login(ATTACKER, email=email, password="wrong wrong wrong") for _ in range(7)]
            assert [r.status_code for r in answers] == [401] * 5 + [429] * 2, email
        real = await world.login(ATTACKER, email="alice@acme.test", password="wrong wrong wrong")
        unknown = await world.login(ATTACKER, email="nobody@acme.test", password="wrong wrong wrong")
        assert real.status_code == unknown.status_code == 429
        assert real.json() == unknown.json() == {"detail": "Too many failed attempts. Try again later."}
        # The two waits started a few seconds apart (alice was locked first), so on a slow runner they can differ by
        # the time between the two lockouts; what must not differ is their shape. 5 s covers a slow CI runner.
        assert abs(int(real.headers["Retry-After"]) - int(unknown.headers["Retry-After"])) <= 5

    run(scenario)


def test_retry_after_is_the_real_wait_not_the_rate_limiters_reset() -> None:
    async def scenario(world: World) -> None:
        for _ in range(5):
            await world.login(ATTACKER, password="wrong wrong wrong")
        refused = await world.login(ATTACKER)
        assert refused.status_code == 429
        assert "x-exact-retry-after" not in refused.headers
        header = int(refused.headers["Retry-After"])
        assert header == await wait_left("pw") or header == await wait_left("pw") + 1
        assert 0 < header <= 60  # slowapi's window reset would have said about 300

    run(scenario)


def test_waiting_answers_take_alike_for_real_and_unknown_accounts() -> None:
    async def scenario(world: World) -> None:
        for email in ("alice@acme.test", "nobody@acme.test"):
            for _ in range(5):
                await world.login(ATTACKER, email=email, password="wrong wrong wrong")

        async def timed(email: str) -> float:
            started = time.perf_counter()
            response = await world.login(ATTACKER, email=email, password="wrong wrong wrong")
            assert response.status_code == 429
            return time.perf_counter() - started

        real = [await timed("alice@acme.test") for _ in range(5)]
        unknown = [await timed("nobody@acme.test") for _ in range(5)]
        # neither runs bcrypt (about 0.25 s): both are a throttle lookup
        assert max(real + unknown) < 0.2
        assert abs(statistics.median(real) - statistics.median(unknown)) < 0.05

    run(scenario)


def test_attacker_ip_cannot_lock_out_a_user_signing_in_from_elsewhere() -> None:
    async def scenario(world: World) -> None:
        for _ in range(30):  # far past any budget
            await world.login(ATTACKER, password="wrong wrong wrong")
        assert (await world.login(ATTACKER)).status_code == 429  # the attacker waits, even with the right password
        challenge, code = await _new_challenge(world, HOME)  # the owner is not affected
        assert (await world.verify(challenge, code, HOME)).status_code == 200

    run(scenario)
    [row] = asyncio.run(_admin("SELECT locked_until FROM users WHERE id = $1", ALICE))
    assert row["locked_until"] is None


def test_attempts_during_a_wait_do_not_extend_it_and_the_wait_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock(monkeypatch)

    async def scenario(world: World) -> None:
        for _ in range(5):
            await world.login(ATTACKER, password="wrong wrong wrong")
        assert (await world.login(ATTACKER)).status_code == 429
        first = await wait_left("pw")
        assert 0 < first <= 60
        for _ in range(50):  # hammering the wait does not renew it
            assert (await world.login(ATTACKER, password="wrong wrong wrong")).status_code == 429
        assert await wait_left("pw") <= first
        clock.advance(timedelta(seconds=first + 1))
        assert (await world.login(ATTACKER)).status_code == 200  # right password: in, and the count is cleared

    run(scenario)


def test_repeated_waits_grow_up_to_a_cap_and_start_over_after_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock(monkeypatch)

    async def scenario(world: World) -> None:
        waits = []
        for _ in range(5):
            for _ in range(5):
                await world.login(ATTACKER, password="wrong wrong wrong")
            assert (await world.login(ATTACKER, password="wrong wrong wrong")).status_code == 429
            retry = await wait_left("pw", clock.offset)
            waits.append(retry)
            clock.advance(timedelta(seconds=retry + 1))
        assert waits[0] <= 60 and 60 < waits[1] <= 300 and 300 < waits[2] <= 900 and waits[3] <= 900 and waits[4] <= 900
        clock.advance(timedelta(hours=2))  # quiet: the next wait is the short one again
        for _ in range(5):
            await world.login(ATTACKER, password="wrong wrong wrong")
        assert (await world.login(ATTACKER, password="wrong wrong wrong")).status_code == 429
        assert await wait_left("pw", clock.offset) <= 60

    run(scenario)


def test_guessing_from_many_ips_tightens_each_ip_but_the_owner_still_signs_in() -> None:
    async def scenario(world: World) -> None:
        for index in range(11):  # 22 misses from 11 other addresses: over the pressure line
            ip = f"192.0.2.{index + 10}"
            for _ in range(2):
                await world.login(ip, password="wrong wrong wrong")
        new_ip = "192.0.2.200"
        statuses = [(await world.login(new_ip, password="wrong wrong wrong")).status_code for _ in range(4)]
        assert statuses == [401, 401, 429, 429]  # 2 tries, not 5
        challenge, code = await _new_challenge(world, HOME)  # the owner, right password, no wait
        assert (await world.verify(challenge, code, HOME)).status_code == 200

    run(scenario)


@pytest.mark.parametrize("email", ["ALICE@ACME.TEST", " alice@acme.test ", "Alice@Acme.Test"])
def test_the_same_identity_in_any_case_shares_one_budget(email: str) -> None:
    async def scenario(world: World) -> None:
        for _ in range(5):
            await world.login(ATTACKER, email=email, password="wrong wrong wrong")
        assert (await world.login(ATTACKER, email="alice@acme.test", password="wrong wrong wrong")).status_code == 429

    run(scenario)


def test_hostile_identities_are_answered_not_crashed() -> None:
    async def scenario(world: World) -> None:
        for email in ("é" * 300 + "@x.test", "a@b.c", "‮alice@acme.test", "x'; DROP TABLE users;--@a.b", "a" * 310 + "@b.cc"):
            for slug in ("acme", "ÉCOLE" * 5, None, "a" * 63):
                response = await world.login(ATTACKER, email=email, password="p" * 5, org_slug=slug)
                assert response.status_code in (401, 422, 429), (email, slug, response.status_code)
        assert (await world.login(HOME)).status_code == 200

    run(scenario)


def test_password_reset_ends_a_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario(world: World) -> None:
        for _ in range(5):
            await world.login(HOME, password="wrong wrong wrong")
        assert (await world.login(HOME)).status_code == 429
        engine = db.create_engine(APP_URL or "", pool_size=1, max_overflow=0)
        sessionmaker = db.build_sessionmaker(engine)
        try:
            from backend.app.services import password_reset as reset_service

            async with sessionmaker() as session, session.begin():
                await db.set_tenant(session, ORG)
                token = "reset-token-for-the-throttle-test"
                from backend.app.core.security_primitives import hash_token

                await session.execute(text(
                    "INSERT INTO auth_tokens (user_id, org_id, type, token_hash, expires_at) "
                    "VALUES (:u, :o, 'password_reset', :h, now() + interval '10 minutes')"),
                    {"u": ALICE, "o": ORG, "h": hash_token(token)})
            async with sessionmaker() as session, session.begin():
                outcome = await reset_service.confirm_reset(
                    session, token, "a much longer new passphrase 42!", login_service.RequestMeta("1.1.1.1", "t", None))
                assert outcome.status == 200, outcome.body
        finally:
            await engine.dispose()
        challenge = await world.login(HOME, password="a much longer new passphrase 42!")
        assert challenge.status_code == 200

    run(scenario)


# --- M2: second-factor misses are counted per user, not per challenge --------------------------------------

def test_abandoned_challenges_still_count_towards_the_wait() -> None:
    async def scenario(world: World) -> None:
        for _ in range(5):  # 5 cycles: password, then 2 wrong codes, then walk away (the old rule never fired)
            challenge, code = await _new_challenge(world)
            for _ in range(2):
                assert (await world.verify(challenge, _wrong(code))).status_code == 401
        refused = await world.login()  # the right password
        assert refused.status_code == 429
        assert refused.json() == {"detail": "Too many failed attempts. Try again later."}
        assert 0 < await wait_left("otp") <= 300
        assert len(world.sent) == 5  # no sixth code was emailed

    run(scenario)


def test_the_wait_applies_from_every_ip_but_not_to_a_wrong_password() -> None:
    async def scenario(world: World) -> None:
        for _ in range(5):
            challenge, code = await _new_challenge(world, ATTACKER)
            for _ in range(2):
                await world.verify(challenge, _wrong(code), ATTACKER)
        assert (await world.login(HOME)).status_code == 429  # whoever knows the password
        # and nobody who does not can tell: a wrong password is the usual 401, as for an unknown email
        wrong = await world.login(HOME, password="wrong wrong wrong")
        unknown = await world.login(HOME, email="nobody@acme.test", password="wrong wrong wrong")
        assert (wrong.status_code, wrong.json()) == (unknown.status_code, unknown.json()) == (401, {"detail": "Invalid credentials"})

    run(scenario)


def test_resend_keeps_the_attempt_count(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock(monkeypatch)

    async def scenario(world: World) -> None:
        challenge, code = await _new_challenge(world)
        for _ in range(2):
            assert (await world.verify(challenge, _wrong(code))).status_code == 401
        clock.advance(timedelta(seconds=61))
        assert (await world.resend(challenge)).status_code == 202
        new_code = world.sent[-1][1]
        assert (await world.verify(challenge, _wrong(new_code))).status_code == 401  # the third wrong code in all
        assert (await world.verify(challenge, new_code)).status_code == 401  # the real one is too late

    run(scenario)


def test_wrong_codes_across_resends_and_challenges_reach_the_wait_and_the_right_code_then_waits(
        monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock(monkeypatch)

    async def scenario(world: World) -> None:
        challenge, code = await _new_challenge(world)
        for _ in range(3):
            await world.verify(challenge, _wrong(code))
        for _ in range(2):  # two more dead challenges: 9 misses
            challenge, code = await _new_challenge(world)
            for _ in range(3):
                await world.verify(challenge, _wrong(code))
        challenge, code = await _new_challenge(world)
        assert (await world.verify(challenge, _wrong(code))).status_code == 401  # the 10th miss starts the wait
        refused = await world.verify(challenge, code)  # even the right code is refused during the wait
        assert refused.status_code == 429 and 0 < await wait_left("otp", clock.offset) <= 300
        clock.advance(timedelta(minutes=5, seconds=2))
        assert (await world.verify(challenge, code)).status_code == 200

    run(scenario)
    events = [r["event_type"] for r in asyncio.run(_admin("SELECT event_type FROM audit_logs"))]
    assert events.count("login_throttled") == 1


def test_a_right_code_clears_the_count() -> None:
    async def scenario(world: World) -> None:
        for _ in range(4):
            challenge, code = await _new_challenge(world)
            for _ in range(2):
                await world.verify(challenge, _wrong(code))
        challenge, code = await _new_challenge(world)
        assert (await world.verify(challenge, code)).status_code == 200
        assert (await world.login()).status_code == 200  # nothing left over

    run(scenario)
    assert asyncio.run(_admin("SELECT count(*) AS n FROM login_throttle WHERE scope = 'otp'"))[0]["n"] == 0


def test_parallel_wrong_codes_cannot_slip_past_one_count() -> None:
    async def scenario(world: World) -> None:
        challenge, code = await _new_challenge(world)
        answers = await asyncio.gather(*(world.verify(challenge, _wrong(code)) for _ in range(20)))
        assert sorted({r.status_code for r in answers}) in ([401], [401, 429])
        # three wrong codes kill the challenge whatever the order, and the user's budget is spent only on counted ones
        assert (await world.verify(challenge, code)).status_code in (401, 429)

    run(scenario)


# --- the throttle module on its own --------------------------------------------------------------------------

def test_throttle_rows_hold_digests_never_emails_or_ids() -> None:
    async def scenario(world: World) -> None:
        for _ in range(3):
            await world.login(ATTACKER, password="wrong wrong wrong")
        challenge, code = await _new_challenge(world)
        await world.verify(challenge, _wrong(code))

    run(scenario)
    rows = asyncio.run(_admin("SELECT scope, subject, ip FROM login_throttle"))
    assert {r["scope"] for r in rows} >= {"pw", "otp"}
    for row in rows:
        assert "alice" not in row["subject"] and str(ALICE) not in row["subject"] and len(row["subject"]) == 64


def test_identity_is_the_same_for_case_and_spaces_and_differs_by_org() -> None:
    assert throttle.identity("acme", "Alice@x.test") == throttle.identity(" ACME ", " alice@x.test ")
    assert throttle.identity("acme", "alice@x.test") != throttle.identity(None, "alice@x.test")
    assert throttle.identity("acme", "alice@x.test") != throttle.identity("other", "alice@x.test")
    assert len(throttle.identity("a" * 63, "é" * 320)) == 64
