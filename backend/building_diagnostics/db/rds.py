"""Read-only RDS (PostgreSQL) access via psycopg2, always over SSL.

We never write to RDS — the DB rejects writes at the permission level, but we
also guard against it in code by only exposing SELECT helpers here.

Connection reuse: opening a fresh SSL connection through the SSH-bastion tunnel
costs ~3s per connect, which is catastrophic for the retrieval engine (many small
queries per question). So `fetch_one`/`fetch_all` reuse a single process-wide,
read-only, autocommit connection and transparently reconnect if it has dropped.
SELECT-only + autocommit makes a shared connection safe; each process gets its
own. Use `get_connection()` for an isolated short-lived one.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import psycopg2
import psycopg2.extras

from building_diagnostics.settings import get_settings

# Keepalives so the pooled connection survives idle periods over the tunnel; a
# bounded connect_timeout so a stalled bastion fails fast instead of hanging.
_CONNECT_KWARGS = dict(
    connect_timeout=10,
    keepalives=1,
    keepalives_idle=30,
    keepalives_interval=10,
    keepalives_count=3,
)

_shared: psycopg2.extensions.connection | None = None


def _new_connection() -> psycopg2.extensions.connection:
    conn = psycopg2.connect(get_settings().rds_dsn, **_CONNECT_KWARGS)
    # Read-only so an accidental write fails fast; autocommit so a reused
    # connection never holds an open transaction between queries.
    conn.set_session(readonly=True, autocommit=True)
    return conn


def _shared_connection() -> psycopg2.extensions.connection:
    """Lazily open (or reopen) the process-wide read-only connection."""
    global _shared
    if _shared is None or _shared.closed:
        _shared = _new_connection()
    return _shared


def close() -> None:
    """Close the shared connection (e.g. on shutdown). Safe to call repeatedly."""
    global _shared
    if _shared is not None and not _shared.closed:
        _shared.close()
    _shared = None


@contextmanager
def get_connection() -> Iterator[psycopg2.extensions.connection]:
    """Yield a dedicated short-lived read-only connection (SSL enforced via dsn).

    Prefer `fetch_one`/`fetch_all`, which reuse the shared connection; use this
    only when you need isolation (e.g. a long-lived cursor) from the shared one.
    """
    conn = _new_connection()
    try:
        yield conn
    finally:
        conn.close()


def _execute(sql: str, params: Sequence[Any] | None, *, one: bool):
    """Run a SELECT on the shared connection, reconnecting once if it dropped."""
    for attempt in (1, 2):
        try:
            conn = _shared_connection()
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(sql, params)
                if one:
                    row = cur.fetchone()
                    return dict(row) if row else None
                return [dict(row) for row in cur.fetchall()]
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            # Stale/dropped connection — reset and retry once with a fresh one.
            close()
            if attempt == 2:
                raise


def fetch_all(sql: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
    """Run a SELECT and return rows as a list of dicts."""
    return _execute(sql, params, one=False)


def fetch_one(sql: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
    return _execute(sql, params, one=True)


def ping() -> bool:
    """Return True if RDS answers a trivial query."""
    return fetch_one("SELECT 1 AS ok") == {"ok": 1}
