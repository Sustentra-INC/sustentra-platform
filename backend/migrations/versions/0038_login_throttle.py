"""login_throttle: per-identity-and-IP backoff state for sign-in (security sweep M2 + M4).

Why a table keyed by what the caller TYPED, not by the user row:

* The old lockout lived on ``users`` (5 wrong passwords lock the account for 15 minutes). It answered 429 for a real
  account and 401 for an unknown one, so it told anyone which emails exist, and a stranger could keep any named user
  locked out by sending five requests every 15 minutes.
* A throttle keyed by the submitted (organization slug, email) and the client IP behaves the same for real and unknown
  accounts, and a stranger's IP only ever slows that stranger down.

Scopes (``subject`` is always a SHA-256 hex digest, never an email or an id):

* ``pw``       one identity from one IP: wrong passwords. 5 attempts, then a growing wait (1, 5, then 15 minutes).
* ``pw_acct``  one identity from all IPs: counts wrong passwords so that, under a spread-out guessing run, each IP's
               allowance shrinks. It never blocks anyone by itself.
* ``otp``      one user, all IPs and all challenges: wrong second-factor codes (the old limit counted per challenge,
               and a new challenge or a resend reset it). 10 misses per 30 minutes, then a growing wait.

A wait is never extended by attempts made during it. Rows are not tenant data (no org id; digests and IPs only), so
there is no RLS, like ``organizations``. Old rows are deleted by the sign-in code after a day.

The per-IP scopes assume the API sees the real client IP: Caddy is the edge and uvicorn runs with --proxy-headers.
Put another proxy (ALB, CloudFront) in front of Caddy and every client looks like one IP, so pin
--forwarded-allow-ips to the proxy network first.

Deploy order is migrate, then swap containers: the previous app version never touches the table.

Revision ID: 0038_login_throttle
Revises: 0037_client_portal
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038_login_throttle"
down_revision: str | None = "0037_client_portal"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "login_throttle"
SCOPES = ("pw", "pw_acct", "otp")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("ip", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("fail_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("level", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("scope", "subject", "ip", name=f"pk_{TABLE}"),
        sa.CheckConstraint("scope IN (" + ", ".join(f"'{s}'" for s in SCOPES) + ")", name=f"ck_{TABLE}_scope"),
        sa.CheckConstraint("fail_count >= 0 AND level >= 0", name=f"ck_{TABLE}_non_negative"),
    )
    op.execute(f"CREATE INDEX ix_{TABLE}_updated_at ON {TABLE} (updated_at)")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {TABLE} TO app_user")


def downgrade() -> None:
    op.execute(f"DROP TABLE {TABLE}")
