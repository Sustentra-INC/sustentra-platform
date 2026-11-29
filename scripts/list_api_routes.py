"""Print the API route table (method, path, handler).

Usage (from the repo root):
    python scripts/list_api_routes.py                       # human table
    python scripts/list_api_routes.py --paths               # one "METHOD /path" per line
    python scripts/list_api_routes.py --check docs/api-contracts
        # exit 1 if a route (as "METHOD /path") is not written in the book

Lists the routes as production mounts them (/api/v1/* and /api/*). The root /v1/*
duplicates mounted only in local development, and /health (not in the OpenAPI document), are
skipped. The table comes from the generated OpenAPI document, so a route declared with
`include_in_schema=False` would not be listed.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def collect() -> list[tuple[str, str, str]]:
    """Walk the generated OpenAPI document (works however FastAPI nests routers)."""
    from backend.app.main import app

    spec = app.openapi()
    rows: list[tuple[str, str, str]] = []
    for path, ops in spec["paths"].items():
        if not path.startswith("/api/"):
            continue
        for method, op in ops.items():
            if method.upper() in {"HEAD", "OPTIONS"}:
                continue
            rows.append((method.upper(), path, op.get("operationId", "")))
    rows.sort(key=lambda r: (r[1], r[0]))
    return rows


def normalise(text: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", text)


def main(argv: list[str]) -> int:
    rows = collect()
    if "--check" in argv:
        book = Path(argv[argv.index("--check") + 1])
        text = normalise("\n".join(p.read_text() for p in sorted(book.glob("*.md"))))
        # "METHOD /path" must appear whole: not as the start of a longer path.
        missing = [(m, p) for m, p, _ in rows
                   if not re.search(re.escape(f"{m} {normalise(p)}") + r"(?![A-Za-z0-9_{/.\-])", text)]
        for m, p in missing:
            print(f"MISSING from book: {m} {p}")
        print(f"{len(rows) - len(missing)}/{len(rows)} routes documented")
        return 1 if missing else 0
    if "--paths" in argv:
        for m, p, _ in rows:
            print(f"{m} {p}")
        return 0
    width = max(len(p) for _, p, _ in rows)
    for m, p, h in rows:
        print(f"{m:<7} {p:<{width}}  {h}")
    print(f"\n{len(rows)} routes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
