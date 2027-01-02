"""Ask Sustentra with the real model, on a made-up engagement. Every question costs money: a person runs this, no test does.

    export LC_ALL=en_US.UTF-8 TEST_DB_DISPOSABLE=1
    export TEST_DATABASE_URL=...      # the owner of a THROWAWAY Postgres, migrated to head: its data is deleted
    export TEST_APP_DATABASE_URL=...  # the same database as app_user
    export ANTHROPIC_API_KEY=...      # only ever read from the environment
    python -m backend.scripts.ask_eval --limit 25 --planted 30 --max-usd 5

It seeds the engagement of ``backend/tests/db/ask_world.py`` and asks each question of the file through the real route.
For each it prints the answer, every source with the record as the second reading got it, every statement held back with
its reason, the second reading's verdicts, the tokens, the cost and the time. ``--planted`` then gives the second reading
wrong statements, and a third as many right ones, from ``rv_cases`` and ``fresh_cases``: how often it says yes to what is
wrong, and no to what is right. The cap is checked before every call, so the cost can pass it by one call at most.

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
    parser.add_argument("--max-usd", type=float, default=5.0, help="stop when the run has cost this much, planted statements "
                        "included; the last call can pass it (default 5)")
    parser.add_argument("--planted", type=int, default=0, help=f"how many wrong statements to give the second reading, at most {MAX_PLANTED} (default 0)")
    parser.add_argument("--model", default="", help="another AI_MODEL than the configured one")
    args = parser.parse_args(argv)
    if why := refusal(dict(os.environ)):
        print(why, file=sys.stderr)
        return 2
    asked = questions(args.questions, args.limit)
    if not asked and not args.planted:
        print("No questions.", file=sys.stderr)
        return 2
    return 0 if run(asked, args.seed, args.max_usd, args.model, max(0, min(args.planted, MAX_PLANTED))) is not None else 2


def _lines(text: str) -> None:
    for part in text.splitlines():
        print(f"   | {part}")


class _Watch:
    """Keeps what the server does with each answer, by standing in for two of its functions while the run lasts."""

    def __init__(self, ask: Any) -> None:
        self.answers: list[list[Any]] = []  # each answer the model gave, as checked statements
        self.readings: list[tuple[dict[str, Any], Any]] = []  # what the second reading got, and what it said
        self.check, self.verdicts = ask.check_statements, ask._verdicts

    def check_statements(self, *args: Any) -> Any:
        checked = self.check(*args)
        self.answers.append(checked)
        return checked

    async def _verdicts(self, judge: Any, prompt: str, content: Any) -> Any:
        said = await self.verdicts(judge, prompt, content)
        self.readings.append((dict(content), said))
        return said

    def tell(self, body: dict[str, Any]) -> None:
        records: dict[str, Any] = {}
        for content, _ in self.readings:
            records |= content.get("records") or {}
        for cited in body.get("citations") or []:
            print(f"   source {cited['ref']} ({cited['label']}): {json.dumps(records.get(cited['ref'], 'not given to the second reading'), ensure_ascii=False, default=str)[:1500]}")
        for number, checked in enumerate(self.answers, 1):
            for c in checked:
                for problem in c.problems:
                    print(f"   held back (answer {number}, statement {c.number}, {problem.rule}): \"{c.text}\" {c.refs} -> {problem}")
        for content, said in self.readings:
            if said is None:
                print("   second reading: failed")
                continue
            follows, misleads = said
            print(f"   second reading: {'the rest misleads; ' if misleads else ''}" + "; ".join(
                f"{s['statement']} {'yes' if s['statement'] in follows else 'NO'}" for s in content["statements"]))
        self.answers.clear()
        self.readings.clear()


def _planted(world: Any, count: int, settings: Any, left: int) -> int:
    """Wrong statements, and a third as many right ones, straight to the second reading: what code alone would let
    through first. Returns the cost in micro-USD; stops before a call once ``left`` is spent."""

    import asyncio

    import pytest

    from backend.app.api import assistant
    from backend.app.services import ask_sustentra as ask
    from backend.tests.db import ask_cases, fresh_cases, rv_cases

    with pytest.MonkeyPatch.context() as patch:  # the lookups are run with a scripted model: no call is made
        seen = ask_cases.read(world, patch, {"rv": rv_cases.cases, "fresh": fresh_cases.cases})
    wrong: list[tuple[bool, str, list[Any], Any]] = []
    right: list[tuple[bool, str, list[Any], Any]] = []
    for name, each in seen.items():
        sources = asyncio.run(ask._sources(_give(each.records), each.evidence))
        for number, (question, *answers) in enumerate(each.cases, 1):
            each.evidence.question = question
            for said, into in zip(answers, (right, wrong, wrong), strict=True):
                checked = ask.check_statements(ask.Step.model_validate({"statements": said}), each.evidence, sources)
                into.append((any(c.problems for c in checked), f"{name} {number}. {question}", checked, (each.evidence, sources)))
    wrong.sort(key=lambda x: x[0])  # those that code lets through first: only they reach a second reading
    spent = 0
    tally: Counter[str] = Counter()
    picked = [(False, x) for x in wrong[:count]] + [(True, x) for x in [x for x in right if not x[0]][:count // 3]]
    print(f"Planted: {len(picked)} answers for the second reading alone.\n")
    for is_right, (stopped, title, checked, (evidence, sources)) in picked:
        if spent >= left:
            print("The cap is reached.")
            break
        client = assistant.new_client(settings)

        async def judge(system: str, content: str, client: Any = client) -> ask.Judgement:
            nonlocal spent
            reply = await asyncio.to_thread(client.structured, system=system, content=content, output_type=ask.Judgement, max_tokens=ask.MAX_STEP_TOKENS)
            spent += reply.cost_microusd or 0
            if reply.outcome != "ok" or reply.output is None:
                raise ask.BadReply("invalid")
            out: ask.Judgement = reply.output
            return out

        try:
            said = asyncio.run(ask._second_reading(judge, title.partition(". ")[2], checked, [], "", evidence, sources))
        except Exception as exc:  # noqa: BLE001 - one failed call does not end the run
            print(f"   the call failed ({type(exc).__name__})")
            said = None
        # the wrong sentence is the last of a wrong answer
        yes = said is not None and not said[1] and (all(c.number in said[0] for c in checked) if is_right else checked[-1].number in said[0])
        kind = "right" if is_right else "wrong, stopped by code already" if stopped else "wrong, let through by code"
        tally[f"{kind}: {'failed' if said is None else 'said yes' if yes else 'said no'}"] += 1
        print(f"{title}\n   {kind} -> second reading {'failed' if said is None else 'says yes' if yes else 'says NO'}{'  <-- WRONGLY' if said is not None and yes is not is_right else ''}")
        _lines("\n".join(c.text for c in checked))
    print("\nSecond reading:")
    for kind, n in sorted(tally.items()):
        print(f"   {n} {kind}")
    return spent


def _give(value: Any) -> Any:
    async def give() -> Any:
        return value
    return give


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
    from backend.tests.db import ask_world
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
    swaps: list[tuple[Any, str, Any]] = [
        (evidence_tree, "_service", lambda: service), (recalculation, "_service", lambda: totals),
        (documents, "_upload_service", uploads), (documents, "current_upload_service", lambda: uploads),
        (assistant, "get_settings", lambda: settings), (assistant, "MAX_PER_MINUTE", MAX_QUESTIONS + 10),
        (ask, "check_statements", watch.check_statements), (ask, "_verdicts", watch._verdicts)]
    before = [getattr(module, name) for module, name, _ in swaps]
    for module, name, value in swaps:
        setattr(module, name, value)
    outcomes: Counter[str] = Counter()
    spent = 0
    quiet = logging.root.manager.disable
    choices = pytest.MonkeyPatch()
    accept_when_none_is_attached(choices)  # a GWP set and a factor source, as in the tests: the totals need them
    logging.disable(logging.CRITICAL)  # the app's own log lines, in JSON, between the answers
    try:
        asyncio.run(_seed())
        world = ask_world.build(store, seed)
        a, b, c = world.sites
        print(f"Engagement: {world.client}; {a}, {b}, {c}. {len(asked)} questions.")
        print(f"Cap: ${max_usd:.2f}. It is checked before each call, so the cost can pass it by one call at most.\n")
        for number, line in enumerate(asked, 1):
            question = line
            for key, value in {"a": a, "b": b, "c": c, "elsewhere": ask_world.ELSEWHERE[0]}.items():
                question = question.replace("{" + key + "}", value)
            started = time.monotonic()
            response = call("POST", f"{BASE}/{world.id}/assistant/ask", "a_member", {"question": question})
            took = time.monotonic() - started
            body = response.json()
            event = asyncio.run(_admin("SELECT metadata FROM audit_logs WHERE event_type = 'assistant_question' ORDER BY created_at DESC LIMIT 1"))
            meta = json.loads(event[0]["metadata"]) if event and isinstance(event[0]["metadata"], str) else dict(event[0]["metadata"]) if event else {}
            total = asyncio.run(_admin("SELECT coalesce(sum(cost_microusd), 0) AS cost FROM ai_usage"))[0]["cost"]
            cost, spent = int(total) - spent, int(total)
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
            if body.get("code") == "ai_limit_reached":
                break
        if planted:
            spent += _planted(world, planted, settings, round(max_usd * 1e6) - spent)
    finally:
        logging.disable(quiet)
        choices.undo()
        for (module, name, _), value in zip(swaps, before, strict=True):
            setattr(module, name, value)
    print(f"Outcomes: {dict(outcomes)}. Cost: ${spent / 1e6:.2f}.")
    return outcomes


if __name__ == "__main__":
    sys.exit(main())
