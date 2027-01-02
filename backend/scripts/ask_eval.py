"""Ask Sustentra with the real model, on a made-up engagement. Every question costs money: a person runs this, no test does.

    export LC_ALL=en_US.UTF-8 TEST_DB_DISPOSABLE=1
    export TEST_DATABASE_URL=...      # the owner of a THROWAWAY Postgres, migrated to head: its data is deleted
    export TEST_APP_DATABASE_URL=...  # the same database as app_user
    export ANTHROPIC_API_KEY=...      # only ever read from the environment
    python -m backend.scripts.ask_eval --limit 25

It seeds the engagement of ``backend/tests/db/ask_world.py``, asks each question of the file through the real route, and
prints the question, the answer, its outcome, why anything was not shown (rule names), the tokens, the cost and the time.
It does not run when ENVIRONMENT is production or staging, or on a database that is not on this machine.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

MAX_QUESTIONS = 40
QUESTIONS = Path(__file__).with_name("ask_eval_questions.txt")
ALLOWED = ("", "local", "test", "dev", "development")


def refusal(env: dict[str, str]) -> str:
    """Why this may not run here; "" when it may."""

    if env.get("ENVIRONMENT", "").strip().lower() not in ALLOWED:
        return f"ENVIRONMENT is {env['ENVIRONMENT']}: this runs on a throwaway database only."
    for name in ("TEST_DATABASE_URL", "TEST_APP_DATABASE_URL"):
        if not env.get(name):
            return f"Set {name} to a throwaway Postgres."
        if urlsplit(env[name]).hostname not in ("127.0.0.1", "localhost", "::1"):
            return f"{name} is not on this machine: the run deletes the database's data."
    if env.get("TEST_DB_DISPOSABLE") != "1":
        return "Set TEST_DB_DISPOSABLE=1 to confirm that the database's data may be deleted."
    if not env.get("ANTHROPIC_API_KEY", "").strip():
        return "Set ANTHROPIC_API_KEY."
    return ""


def questions(path: Path, limit: int) -> list[str]:
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    return [line for line in lines if line and not line.startswith("#")][:max(0, min(limit, MAX_QUESTIONS))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--questions", type=Path, default=QUESTIONS, help="a text file, one question a line")
    parser.add_argument("--limit", type=int, default=5, help=f"how many to ask, at most {MAX_QUESTIONS} (default 5)")
    parser.add_argument("--seed", type=int, default=1, help="which made-up engagement")
    parser.add_argument("--max-usd", type=float, default=5.0, help="stop when the run has cost this much (default 5)")
    parser.add_argument("--model", default="", help="another AI_MODEL than the configured one")
    args = parser.parse_args(argv)
    if why := refusal(dict(os.environ)):
        print(why, file=sys.stderr)
        return 2
    asked = questions(args.questions, args.limit)
    if not asked:
        print("No questions.", file=sys.stderr)
        return 2
    run(asked, args.seed, args.max_usd, args.model)
    return 0


def run(asked: list[str], seed: int, max_usd: float, model: str = "") -> Counter[str]:
    # imported here: the test helpers read the database addresses when they load
    import asyncio

    from backend.app.api import assistant, documents, evidence_tree, recalculation
    from backend.app.core.config import Settings
    from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
    from backend.app.services.evidence_tree_service import EvidenceTreeService
    from backend.tests.db import ask_world
    from backend.tests.db.test_engagements import BASE, ORIGIN, _admin, _seed, call
    from backend.tests.services.test_engagement_recalculation_service import FakeStore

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
    swaps: list[tuple[Any, str, Any]] = [
        (evidence_tree, "_service", lambda: service), (recalculation, "_service", lambda: totals),
        (documents, "_upload_service", uploads), (documents, "current_upload_service", lambda: uploads),
        (assistant, "get_settings", lambda: settings), (assistant, "MAX_PER_MINUTE", MAX_QUESTIONS + 1)]
    before = [getattr(module, name) for module, name, _ in swaps]
    for module, name, value in swaps:
        setattr(module, name, value)
    outcomes: Counter[str] = Counter()
    spent = 0
    try:
        asyncio.run(_seed())
        world = ask_world.build(store, seed)
        a, b, c = world.sites
        print(f"Engagement: {world.client}; {a}, {b}, {c}. {len(asked)} questions, at most ${max_usd:.2f}.\n")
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
            for part in str(body.get("answer") or body.get("detail") or "").splitlines():
                print(f"   | {part}")
            if body.get("draft_request"):
                print(f"   draft: {body['draft_request']['title']} / {body['draft_request']['body']}")
            print(f"   not shown because: {json.dumps(meta.get('refused_for') or 'nothing was held back')}")
            print(f"   lookups: {', '.join(meta.get('tools_used') or []) or 'none'}; model calls: {meta.get('model_calls')}; "
                  f"tokens: {meta.get('input_tokens')} in, {meta.get('output_tokens')} out; ${cost / 1e6:.4f}; {took:.1f} s\n", flush=True)
            if body.get("code") == "ai_limit_reached":
                break
    finally:
        for (module, name, _), value in zip(swaps, before, strict=True):
            setattr(module, name, value)
    print(f"Outcomes: {dict(outcomes)}. Cost: ${spent / 1e6:.2f}.")
    return outcomes


if __name__ == "__main__":
    sys.exit(main())
