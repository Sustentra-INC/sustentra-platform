"""Caddy's 26 MiB upload rule must cover exactly the API's upload routes.

Caddy answers 413 for any body over 1 MB on a path outside its upload matcher, before the API sees it, so a reply
attachment or a client-portal upload over 1 MB failed if the Caddyfile lagged behind ``UPLOAD_PATHS``.
There is no ``caddy`` binary in CI: this reads the Caddyfile's regex (RE2 syntax here is a subset of Python's).
"""

from __future__ import annotations

import re
from pathlib import Path

from backend.app.core.security import UPLOAD_PATHS

CADDYFILE = (Path(__file__).resolve().parents[2] / "deploy" / "Caddyfile").read_text()

UPLOADS = [
    "/api/v1/engagements/ENG-1/documents/upload",
    "/api/v1/engagements/ENG-1/requests",  # DA-2: a new request with files
    "/api/v1/engagements/ENG-1/requests/ASK-1/replies",
    "/api/v1/portal/engagements/ENG-1/requests/ASK-1/replies",
    "/api/v1/portal/engagements/ENG-1/uploads",
]
NOT_UPLOADS = [
    "/api/v1/engagements/ENG-1/documents",
    "/api/v1/engagements/ENG-1/documents/upload/x",
    "/api/v1/engagements/ENG-1/requests/ASK-1",
    "/api/v1/engagements/ENG-1/requests/ASK-1/replies/R-1",
    "/api/v1/engagements/ENG-1/uploads",
    "/api/v1/portal/engagements/ENG-1/documents/upload",
    "/api/v1/portal/engagements/ENG-1/requests/ASK-1",
    "/api/v1/auth/login",
    "/v1/engagements/ENG-1/documents/upload",  # the legacy mount is not served on staging or production
    "/api/v1/engagements//documents/upload",
    "/",
]


def _upload_regex() -> re.Pattern[str]:
    found = re.findall(r"^\s*@document_upload\s+path_regexp\s+(\S+)\s*$", CADDYFILE, re.M)
    assert len(found) == 1
    return re.compile(found[0])


def test_the_four_upload_routes_get_the_big_body_limit() -> None:
    rx = _upload_regex()
    for path in UPLOADS:
        assert rx.match(path), path
        assert UPLOAD_PATHS.match(path), path  # and they are the API's own upload paths


def test_everything_else_stays_at_one_megabyte() -> None:
    rx = _upload_regex()
    for path in NOT_UPLOADS:
        assert not rx.match(path), path


def _expand(pattern: str) -> list[str]:
    """Concrete paths the API regex accepts: top-level alternatives, ``(?:a|b)`` groups and ``(?:/api)?``
    (taken as present), with ``[^/]+`` filled in. Enough for UPLOAD_PATHS; a new construct fails loudly."""

    paths = []
    for alternative in re.split(r"\|(?=\^)", pattern):
        pending = [alternative.removeprefix("^").removesuffix("$").replace("(?:/api)?", "/api")]
        done: list[str] = []
        while pending:
            text = pending.pop()
            group = re.search(r"\(\?:([^()]*)\)", text)
            if group is None:
                done.append(text.replace("[^/]+", "X1"))
                continue
            pending += [text[:group.start()] + option + text[group.end():] for option in group.group(1).split("|")]
        paths += done
    for path in paths:
        assert not re.search(r"[\[\]()?*+^$|\\]", path), f"expander does not understand {path!r}"
    return paths


def test_caddy_and_the_api_agree_on_generated_paths() -> None:
    """Sample paths come from the API's own regex, so a route added to UPLOAD_PATHS but not to Caddy fails here."""

    rx = _upload_regex()
    samples = _expand(UPLOAD_PATHS.pattern)
    assert len(samples) >= 4
    for sample in samples:
        assert UPLOAD_PATHS.match(sample), sample
        if sample.startswith("/api/"):  # the legacy /v1 mount is not served behind Caddy
            assert rx.match(sample), f"Caddy would cap {sample} at 1 MB"


def test_the_one_megabyte_matcher_is_the_exact_opposite() -> None:
    rx = _upload_regex()
    negated = re.findall(r"^\s*@not_document_upload\s+not\s+path_regexp\s+(\S+)\s*$", CADDYFILE, re.M)
    assert negated == [rx.pattern]
    early = re.findall(r"^\s*path_regexp\s+(\S+)\s*$", CADDYFILE, re.M)
    assert early == [rx.pattern]
