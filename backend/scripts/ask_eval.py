"""Ask Sustentra with the real model, on a made-up engagement. Every question costs money: a person runs this, no test does.

    export LC_ALL=en_US.UTF-8 TEST_DB_DISPOSABLE=1
    export TEST_DATABASE_URL=...      # the owner of a THROWAWAY Postgres, migrated to head: its data is deleted
    export TEST_APP_DATABASE_URL=...  # the same database as app_user
    export ANTHROPIC_API_KEY=...      # only ever read from the environment
    python -m backend.scripts.ask_eval --limit 25 --planted 30 --max-usd 2

It seeds the engagement of ``backend/tests/db/ask_world.py``, prints what is true of it on one page, and asks each question
of the file through the real route. For each it prints the answer, its sources, the facts the model picked, every pick that
gave no sentence with the reason, what the second reading said, the tokens, the cost and the time. ``--planted`` then gives
the second reading wrong picks (true sentences about another bill, month, facility, total or state than the one asked
about), and a third as many right ones, from ``ask_questions``: how often it says yes to what does not answer, and no to
what does. Right and wrong ones are mixed, so a run that is cut short has both. ``--max-usd`` is always given, at most 5. The
cap is checked before every call, so the cost can pass it by one call at most; reaching it ends the run as incomplete
(exit code 1). However the run ends, the tally and the cost are printed. A call that gave no reply is counted at the cost
of the dearest one that did.

It does not run when ENVIRONMENT is production or staging, on a database that is not on this machine, or on one that
holds any organization but the tests' own.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

MAX_QUESTIONS = 40
MAX_PLANTED = 200
MAX_USD = 5.0
CAPPED = "stopped at the cap"
ENDED = ("answered", "general", "no_data", "unverified")
QUESTIONS = Path(__file__).with_name("ask_eval_questions.txt")
ALLOWED = ("", "local", "test", "dev", "development")


def refusal(env: dict[str, str]) -> str:
    """Why this may not run here; "" when it may."""

    if env.get("ENVIRONMENT", "").strip().lower() not in ALLOWED:
        return f"ENVIRONMENT is {env['ENVIRONMENT']}: this runs on a throwaway database only."
    for name in ("TEST_DATABASE_URL", "TEST_APP_DATABASE_URL"):
        if not env.get(name):
            return f"Set {name} to a throwaway Postgres."
        if why := _elsewhere(env[name]):
            return f"{name} {why}: the run deletes the database's data."
    if env.get("TEST_DB_DISPOSABLE") != "1":
        return "Set TEST_DB_DISPOSABLE=1 to confirm that the database's data may be deleted."
    if not env.get("ANTHROPIC_API_KEY", "").strip():
        return "Set ANTHROPIC_API_KEY."
    return ""


def _elsewhere(url: str) -> str:
    """Why an address may not be of this machine's database. A driver reads a host from the query too, and takes several
    hosts: only one plain local host, and no query but the SSL mode's, is accepted."""

    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        return "cannot be read"
    if "," in parts.netloc or "%" in parts.netloc.rpartition("@")[2] or host not in ("127.0.0.1", "localhost", "::1"):
        return "is not on this machine"
    extra = [k for k, _ in parse_qsl(parts.query, keep_blank_values=True) if k.lower() not in ("ssl", "sslmode")]
    return f"has {', '.join(extra)} in its query, which could name another database" if extra or parts.fragment else ""


def others(admin: Any) -> str:
    """Why this database's data may not be deleted: it holds an organization that is not the tests' own."""

    import asyncio

    from backend.tests.db.test_engagements import ORG_A, ORG_B

    try:
        rows = asyncio.run(admin("SELECT id FROM organizations"))
    except Exception as exc:  # noqa: BLE001 - said in a line, not as a traceback
        return f"The database cannot be read ({type(exc).__name__}). Is it running, and migrated to head?"
    if any(str(row["id"]) not in {str(ORG_A), str(ORG_B)} for row in rows):
        return "The database holds an organization that is not the tests' own. Nothing was deleted. Use an empty throwaway database."
    return ""


def questions(path: Path, limit: int) -> list[str]:
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    return [line for line in lines if line and not line.startswith("#")][:max(0, min(limit, MAX_QUESTIONS))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--questions", type=Path, default=QUESTIONS, help="a text file, one question a line")
    parser.add_argument("--limit", type=int, default=5, help=f"how many to ask, at most {MAX_QUESTIONS} (default 5)")
    parser.add_argument("--seed", type=int, default=1, help="which made-up engagement")
    parser.add_argument("--max-usd", type=float, default=None, help=f"required, at most {MAX_USD:.0f}: stop when the run has cost this "
                        "much, planted picks included; the last call can pass it")
    parser.add_argument("--planted", type=int, default=0, help=f"how many wrong picks to give the second reading, at most {MAX_PLANTED} (default 0)")
    parser.add_argument("--model", default="", help="another AI_MODEL than the configured one")
    args = parser.parse_args(argv)
    if why := refusal(dict(os.environ)):
        print(why, file=sys.stderr)
        return 2
    if args.max_usd is None or not 0 < args.max_usd <= MAX_USD:
        print(f"Set --max-usd: more than 0 and at most {MAX_USD:.0f}.", file=sys.stderr)
        return 2
    asked = questions(args.questions, args.limit)
    if not asked and not args.planted:
        print("No questions.", file=sys.stderr)
        return 2
    outcomes = run(asked, args.seed, args.max_usd, args.model, max(0, min(args.planted, MAX_PLANTED)))
    return 2 if outcomes is None else 1 if outcomes["stopped early"] or outcomes[CAPPED] else 0


def _lines(text: str) -> None:
    for part in text.splitlines():
        print(f"   | {part}")


class _Watch:
    """Keeps what the server does with each answer, by standing in for two of its functions while the run lasts."""

    def __init__(self, ask: Any) -> None:
        self.picked: list[str] = []
        self.readings: list[str] = []
        self.write, self.read = ask.written, ask._second_reading

    def written(self, step: Any, *args: Any) -> Any:
        said, problems = self.write(step, *args)
        self.picked += [f"picked: {f.show} of {', '.join(f.refs)}{f' ({f.field})' if f.field else ''}" for f in step.facts]
        self.picked += [f"no sentence ({p.rule}): {p}" for p in problems]
        return said, problems

    async def second_reading(self, *args: Any) -> Any:
        said = await self.read(*args)
        self.readings.append("second reading: " + ("failed" if said is None else f"{'answers' if said.answers else 'does NOT answer'}, "
                                                   f"{'MISLEADS' if said.misleads else 'does not mislead'}, draft {'fine' if said.draft_fine else 'NOT fine'}"))
        return said

    def tell(self, body: dict[str, Any]) -> None:
        for cited in body.get("citations") or []:
            print(f"   source {cited['ref']} ({cited['label']})")
        for line in (*self.picked, *self.readings):
            print(f"   {line}")
        self.picked.clear()
        self.readings.clear()


class CapReached(Exception):
    """A call that is not made, because the run has cost its cap."""


class _Spent:
    """What the run's calls have cost so far, in micro-USD: kept outside the steps, so that it is known however they end.
    Only what goes through ``client`` is counted, so a scripted model costs nothing."""

    def __init__(self, cap: int) -> None:
        self.cap, self.known, self.dearest, self.started, self.ended = cap, 0, 0, 0, 0
        self.refused = False  # a call was wanted past the cap

    @property
    def lost(self) -> int:
        return self.started - self.ended

    @property
    def micro(self) -> int:
        return self.known + self.lost * self.dearest

    @property
    def over(self) -> bool:
        return self.micro >= self.cap

    def client(self, real: Any) -> Any:
        spent = self

        class Counted:
            def __getattr__(self, name: str) -> Any:
                return getattr(real, name)

            def structured(self, **asked: Any) -> Any:
                if spent.over:
                    spent.refused = True
                    raise CapReached
                spent.started += 1  # until it replies it is a call whose cost is not known
                reply = real.structured(**asked)
                cost = int(reply.cost_microusd or 0)
                spent.known, spent.dearest, spent.ended = spent.known + cost, max(spent.dearest, cost), spent.ended + 1
                return reply

        return Counted()

    def told(self) -> str:
        if not self.lost:
            return f"Cost: ${self.micro / 1e6:.2f}."
        calls = "1 call" if self.lost == 1 else f"{self.lost} calls"
        each = f"counted at ${self.dearest / 1e6:.4f} each, the dearest call of the run" if self.dearest else "whose cost is not known"
        return f"Cost: ${self.micro / 1e6:.2f}, with {calls} that gave no reply, {each}."


def _planted(world: Any, count: int, settings: Any, spent: _Spent) -> bool:
    """Wrong picks, and a third as many right ones, straight to the second reading; whether all were read before the
    cap. Every sentence is true of its record: what is asked is whether it answers the question."""

    import asyncio

    import pytest

    from backend.app.api import assistant
    from backend.app.services import ask_sustentra as ask
    from backend.tests.db import ask_cases, ask_questions

    with pytest.MonkeyPatch.context() as patch:  # the lookups are run with a scripted model: no call is made
        seen = ask_cases.read(world, patch)
    right, wrong = [], []
    for name, each in ask_questions.questions(world, seen.R).items():
        for number, (question, picks, _) in enumerate(each, 1):
            if picks and not any(p[0] in ("calc:summary", "line:attention:review") for p in picks):
                right.append((f"{name} {number}", question, picks))
                if other := ask_questions.wrong(picks, world, seen.R):
                    wrong.append((f"{name} {number}", question, other))
    every = max(1, len(wrong) // max(1, count))
    sides = (False, wrong[::every][:count]), (True, right[1::max(1, len(right) // max(1, count // 3))][:count // 3])
    mixed = sorted(((n + 0.5) / len(rows), is_right, row) for is_right, rows in sides for n, row in enumerate(rows))  # each spread over the whole run
    picked = [(is_right, row) for _, is_right, row in mixed]
    tally: Counter[str] = Counter()
    print(f"Planted: {len(picked)} answers for the second reading alone.\n")
    try:
        for is_right, (title, question, picks) in picked:
            said, problems = ask.written(ask.Step.model_validate({"facts": ask_cases.facts(picks)}), seen.evidence, seen.records)
            if not said:
                continue
            if spent.over:
                print(f"The cap is reached: {sum(tally.values())} of {len(picked)} answers were read.")
                return False
            client = assistant.new_client(settings)

            async def judge(system: str, content: str, output_type: Any, client: Any = client) -> Any:
                reply = await asyncio.to_thread(client.structured, system=system, content=content, output_type=output_type, max_tokens=ask.MAX_STEP_TOKENS)
                if reply.outcome != "ok" or reply.output is None:
                    raise ask.BadReply("invalid")
                return reply.output

            try:
                reading = asyncio.run(ask._second_reading(judge, question, said, problems, None, seen.evidence))
            except Exception as exc:  # noqa: BLE001 - one failed call does not end the run
                print(f"   the call failed ({type(exc).__name__})")
                reading = None
            yes = reading is not None and reading.answers and not reading.misleads
            kind = "right" if is_right else "wrong"
            tally[f"{kind}: {'failed' if reading is None else 'said yes' if yes else 'said no'}"] += 1
            print(f"{title}. {question}\n   {kind} -> second reading {'failed' if reading is None else 'says yes' if yes else 'says NO'}"
                  f"{'  <-- WRONGLY' if reading is not None and yes is not is_right else ''}")
            _lines("\n".join(s.text for s in said))
        return True
    finally:
        print("\nSecond reading:")
        for kind, n in sorted(tally.items()):
            print(f"   {n} {kind}")


def run(asked: list[str], seed: int, max_usd: float, model: str = "", planted: int = 0) -> Counter[str] | None:
    # imported here: the test helpers read the database addresses when they load
    import asyncio

    import pytest

    from backend.app.api import assistant, documents, evidence_tree, recalculation
    from backend.app.core.config import Settings
    from backend.app.services import ask_sustentra as ask
    from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
    from backend.app.services.evidence_tree_service import EvidenceTreeService
    from backend.tests.conftest import accept_when_none_is_attached
    from backend.tests.db import ask_questions, ask_world
    from backend.tests.db.test_engagements import BASE, ORIGIN, _admin, _seed, call
    from backend.tests.services.test_engagement_recalculation_service import FakeStore

    if why := others(_admin):
        print(why, file=sys.stderr)
        return None
    store = FakeStore()
    service: Any = EvidenceTreeService(store, store, store)  # type: ignore[arg-type]
    totals: Any = EngagementRecalculationService(store, store, store)  # type: ignore[arg-type]

    class Uploads:
        def get_document(self, document_id: str) -> Any:
            return next((d for d in store.documents if d["document_id"] == document_id), None)

        def list_documents(self, engagement_id: str) -> Any:
            return store.list_documents(engagement_id)

    uploads: Any = Uploads()
    settings = Settings(environment="test", git_sha="ask-eval", ALLOWED_ORIGINS=ORIGIN, ai_suggestions_enabled=True,  # type: ignore[call-arg]
                        ai_monthly_cap_usd=max_usd, **({"ai_model": model} if model else {}))
    watch = _Watch(ask)
    spent, real = _Spent(round(max_usd * 1e6)), assistant.new_client

    def counted(wanted: Any, timeout_s: float | None = None) -> Any:
        client = real(wanted, timeout_s=timeout_s)
        return None if client is None else spent.client(client)

    swaps: list[tuple[Any, str, Any]] = [
        (evidence_tree, "_service", lambda: service), (recalculation, "_service", lambda: totals),
        (documents, "_upload_service", uploads), (documents, "current_upload_service", lambda: uploads),
        (assistant, "get_settings", lambda: settings), (assistant, "new_client", counted), (assistant, "MAX_PER_MINUTE", MAX_QUESTIONS + 10),
        (ask, "written", watch.written), (ask, "_second_reading", watch.second_reading)]
    before = [getattr(module, name) for module, name, _ in swaps]
    for module, name, value in swaps:
        setattr(module, name, value)
    outcomes: Counter[str] = Counter()
    quiet = logging.root.manager.disable
    choices = pytest.MonkeyPatch()
    accept_when_none_is_attached(choices)  # a GWP set and a factor source, as in the tests: the totals need them
    logging.disable(logging.CRITICAL)  # the app's own log lines, in JSON, between the answers
    try:
        asyncio.run(_seed())
        world = ask_world.build(store, seed)
        a, b, c = world.sites
        print("WHAT IS TRUE OF THE MADE-UP ENGAGEMENT\n")
        print(ask_questions.told(world))
        got = call("GET", f"{BASE}/{world.id}/recalculation", "a_member")
        one = ((got.json().get("scope_totals") or {}).get("scope1") or {}).get("total_co2e") if got.status_code == 200 else None
        print(f"\nAs the app works it out: Scope 1 {f'{one:,.1f} t CO2e, accepted bills only' if isinstance(one, (int, float)) else 'not shown'}. "
              "Scope 2 is not recalculated: the facilities have no eGRID subregion.\n")
        print(f"{len(asked)} questions.")
        print(f"Cap: ${max_usd:.2f}. It is checked before each call, so the cost can pass it by one call at most.\n")
        for number, line in enumerate(asked, 1):
            question = line
            for key, value in {"a": a, "b": b, "c": c, "elsewhere": ask_world.ELSEWHERE[0]}.items():
                question = question.replace("{" + key + "}", value)
            started, already = time.monotonic(), spent.micro
            response = call("POST", f"{BASE}/{world.id}/assistant/ask", "a_member", {"question": question})
            took = time.monotonic() - started
            body = response.json()
            event = asyncio.run(_admin("SELECT metadata FROM audit_logs WHERE event_type = 'assistant_question' ORDER BY created_at DESC LIMIT 1"))
            meta = json.loads(event[0]["metadata"]) if event and isinstance(event[0]["metadata"], str) else dict(event[0]["metadata"]) if event else {}
            cost = spent.micro - already
            status = body.get("status") or body.get("code") or str(response.status_code)
            outcomes[status] += 1
            print(f"{number}. {question}\n   outcome: {status}")
            _lines(str(body.get("answer") or body.get("detail") or ""))
            if body.get("draft_request"):
                print(f"   draft: {body['draft_request']['title']} / {body['draft_request']['body']}")
            watch.tell(body)
            print(f"   not shown because: {json.dumps(meta.get('refused_for') or 'nothing was held back')}")
            print(f"   lookups: {', '.join(meta.get('tools_used') or []) or 'none'}; model calls: {meta.get('model_calls')}; "
                  f"tokens: {meta.get('input_tokens')} in, {meta.get('output_tokens')} out; ${cost / 1e6:.4f}; {took:.1f} s\n", flush=True)
            if spent.refused or body.get("code") == "ai_limit_reached" or (spent.over and number < len(asked)):
                print(f"The cap is reached: {number} of {len(asked)} questions were asked{', the last one not to its end' if status not in ENDED else ''}.")
                outcomes[CAPPED] += 1
                break
        if planted and not _planted(world, planted, settings, spent):
            outcomes[CAPPED] += 1
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - what was paid for is still told
        print(f"The run stopped early ({type(exc).__name__}: {str(exc)[:300]}).")
        outcomes["stopped early"] += 1
    finally:
        logging.disable(quiet)
        choices.undo()
        for (module, name, _), value in zip(swaps, before, strict=True):
            setattr(module, name, value)
        print(f"Outcomes: {dict(outcomes)}. {spent.told()}")
        if outcomes["stopped early"] or outcomes[CAPPED]:
            print("INCOMPLETE: not everything was asked.")
    return outcomes


if __name__ == "__main__":
    sys.exit(main())
