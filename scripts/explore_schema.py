"""Schema exploration — inspect the real RDS, discovering tables (do not guess).

    docker compose --env-file config/.env run --rm backend python scripts/explore_schema.py
    # or on the host:  DB_HOST=127.0.0.1 DB_PORT=15432 uv run python scripts/explore_schema.py

Discovers every user table in the connected database, then for each prints its
columns + types, row count, and a few sample rows. Because it reads the table list
from information_schema rather than assuming names, it works against the live
VOLTTRON schema (equipment_details, topics, data, …) *and* the supervisor's eval
schema without code changes. See docs/06-real-schema.md for the authoritative map.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.db import rds  # noqa: E402


def list_tables() -> list[dict]:
    """Every base table in user schemas (skip pg_catalog / information_schema)."""
    return rds.fetch_all(
        """
        SELECT table_schema, table_name
        FROM information_schema.tables
        WHERE table_type = 'BASE TABLE'
          AND table_schema NOT IN ('pg_catalog', 'information_schema')
        ORDER BY table_schema, table_name
        """
    )


def columns(schema: str, table: str) -> list[dict]:
    return rds.fetch_all(
        """
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema = %s AND table_name = %s
        ORDER BY ordinal_position
        """,
        (schema, table),
    )


def row_estimate(schema: str, table: str) -> int | None:
    """Fast planner estimate from pg_class — avoids a full COUNT(*) on huge tables
    like `data` (~1.6B rows), which would scan the whole table over the tunnel."""
    r = rds.fetch_one(
        """
        SELECT c.reltuples::bigint AS n
        FROM pg_class c
        JOIN pg_namespace ns ON ns.oid = c.relnamespace
        WHERE ns.nspname = %s AND c.relname = %s
        """,
        (schema, table),
    )
    return r["n"] if r else None


def main() -> None:
    tables = list_tables()
    if not tables:
        print("No user tables found in the connected database.")
        return

    print(f"Discovered {len(tables)} table(s):")
    for t in tables:
        print(f"  - {t['table_schema']}.{t['table_name']}")
    print()

    for t in tables:
        schema, table = t["table_schema"], t["table_name"]
        qualified = f'"{schema}"."{table}"'
        print("=" * 70)
        print(f"TABLE: {schema}.{table}")
        print("-" * 70)
        try:
            for col in columns(schema, table):
                print(f"  {col['column_name']:<28} {col['data_type']:<24} "
                      f"null={col['is_nullable']}")

            est = row_estimate(schema, table)
            print(f"  rows (est): {est if est is not None else '?'}")

            print("  sample:")
            for row in rds.fetch_all(f"SELECT * FROM {qualified} LIMIT 3"):  # noqa: S608
                print(f"    {row}")
        except Exception as exc:  # noqa: BLE001 — keep exploring other tables
            print(f"  ! could not inspect {schema}.{table}: {exc}")
        print()


if __name__ == "__main__":
    main()
