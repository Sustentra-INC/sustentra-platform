"""Invite and password-reset tokens must not reach the access log (security sweep L2).

Both ride in the query string, and the browser repeats the page's URL in the Referer of the calls it makes. Caddy
logs ``request>uri`` and the request headers, so the Caddyfile's log block must filter ``token`` out of both.
There is no ``caddy`` binary in CI, so this reads the Caddyfile; ``caddy adapt`` and a request are in the PR's
verification notes.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from backend.app.services import invite_service, password_reset
from backend.app.core.config import get_settings

CADDYFILE = Path(__file__).resolve().parents[2] / "deploy" / "Caddyfile"


def _block(text: str, opener: str) -> str:
    """The body of the first ``opener {`` block (braces matched)."""

    start = text.index(opener)
    open_at = text.index("{", start)
    depth = 0
    for index in range(open_at, len(text)):
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        if depth == 0:
            return text[open_at + 1:index]
    raise AssertionError(f"unbalanced braces after {opener!r}")


def _log_block() -> str:
    return _block(CADDYFILE.read_text(), "\tlog {")


def test_the_access_log_is_a_filter_around_json() -> None:
    log = _log_block()
    assert re.search(r"format\s+filter\s*\{", log)
    assert re.search(r"wrap\s+json\b", log)
    assert not re.search(r"^\s*format\s+json\s*$", log, re.M)  # the unfiltered encoder is gone


def test_the_token_is_deleted_from_the_uri_and_the_referer() -> None:
    fields = _block(_log_block(), "fields")
    for field in ("request>uri", "request>headers>Referer"):
        section = _block(fields, field)
        assert re.search(r"^\s*delete\s+token\s*$", section, re.M), field
        assert re.search(rf"^\s*{re.escape(field)}\s+query\s*\{{", fields, re.M), field


def test_authorization_and_cookie_are_still_redacted_by_caddy_default() -> None:
    # Caddy replaces these two request headers in its access log by itself; nothing here may turn that off.
    assert "log_credentials" not in CADDYFILE.read_text()


def test_the_links_we_email_carry_the_token_in_the_query_parameter_the_filter_removes(
        monkeypatch) -> None:
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://app.example.test")
    get_settings.cache_clear()
    try:
        links = [invite_service.invite_link("t0k3n"), password_reset.reset_link("t0k3n", "acme"),
                 password_reset.reset_link("t0k3n", None)]
    finally:
        get_settings.cache_clear()
    for link in links:
        assert list(parse_qs(urlsplit(link).query)) == ["token"], link
