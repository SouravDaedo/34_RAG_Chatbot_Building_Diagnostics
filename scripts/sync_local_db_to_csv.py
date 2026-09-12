"""Sync local-db Postgres → data/local_property/ (CSVs + manifest.json).

Use after editing data or creating tables in pgAdmin / psql. Overwrites the
CSV dump and refreshes the manifest so a later import recreates the same shape.

    docker compose --profile local up -d local-db
    python scripts/sync_local_db_to_csv.py

Includes every base table in the public schema (known app tables first, then
any extra tables you created). Does not talk to RDS.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import psycopg2
import psycopg2.extras

sys.path.insert(0, str(Path(__file__).resolve().parent))

from local_property_lib import (  # noqa: E402
    TABLE_ORDER,
    create_table_sql,
    dump_dir,
    load_manifest,
    quote_ident,
    save_manifest,
)

DEFAULT_DSN = "postgresql://bas_local:bas_local@127.0.0.1:5433/bas_data?sslmode=disable"

# Skip Postgres / extension junk if somehow in public.
_SKIP_TABLES = {
    "spatial_ref_sys",
}


def _dsn_from_env() -> str | None:
    host = os.environ.get("LOCAL_DB_HOST") or os.environ.get("DB_HOST")
    port = os.environ.get("LOCAL_DB_PORT") or os.environ.get("DB_PORT")
    name = os.environ.get("LOCAL_DB_NAME") or os.environ.get("DB_NAME")
    user = os.environ.get("LOCAL_DB_USER") or os.environ.get("DB_USER")
    password = os.environ.get("LOCAL_DB_PASSWORD") or os.environ.get("DB_PASSWORD")
    sslmode = os.environ.get("LOCAL_DB_SSLMODE") or os.environ.get("DB_SSLMODE") or "disable"
    if not all([host, port, name, user, password]):
        return None
    if not os.environ.get("LOCAL_DB_HOST") and str(port) not in {"5433"}:
        return None
    return (
        f"host={host} port={port} dbname={name} user={user} "
        f"password={password} sslmode={sslmode}"
    )


def _redact_dsn(dsn: str) -> str:
    if "://" not in dsn:
        parts = []
        for part in dsn.split():
            if part.lower().startswith("password="):
                parts.append("password=***")
            else:
                parts.append(part)
        return " ".join(parts)
    parsed = urlparse(dsn)
    if parsed.password:
        netloc = parsed.netloc.replace(f":{parsed.password}@", ":***@")
        return urlunparse(parsed._replace(netloc=netloc))
    return dsn


def list_public_tables(conn: Any) -> list[str]:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_type = 'BASE TABLE'
            ORDER BY table_name
            """
        )
        names = [r["table_name"] for r in cur.fetchall()]
    return [n for n in names if n not in _SKIP_TABLES]


def ordered_tables(found: list[str]) -> list[str]:
    """Known TABLE_ORDER first (intersection), then any extra tables A–Z."""
    known = [t for t in TABLE_ORDER if t in found]
    extras = sorted(t for t in found if t not in TABLE_ORDER)
    return known + extras


def table_columns(conn: Any, table: str) -> list[dict[str, Any]]:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT column_name, data_type, udt_name, is_nullable,
                   character_maximum_length, numeric_precision, numeric_scale
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            ORDER BY ordinal_position
            """,
            (table,),
        )
        return [dict(r) for r in cur.fetchall()]


def primary_key(conn: Any, table: str) -> list[str]:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema = kcu.table_schema
            WHERE tc.table_schema = 'public'
              AND tc.table_name = %s
              AND tc.constraint_type = 'PRIMARY KEY'
            ORDER BY kcu.ordinal_position
            """,
            (table,),
        )
        return [r["column_name"] for r in cur.fetchall()]


def copy_table_to_csv(conn: Any, table: str, dest: Path) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    sql = f"COPY {quote_ident(table)} TO STDOUT WITH (FORMAT csv, HEADER true)"
    with dest.open("w", encoding="utf-8", newline="") as fh:
        with conn.cursor() as cur:
            cur.copy_expert(sql, fh)
            return int(cur.rowcount)


def guess_property_id(conn: Any) -> str | None:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        try:
            cur.execute(
                "SELECT property_id::text AS property_id FROM property ORDER BY property_id LIMIT 1"
            )
        except Exception:  # noqa: BLE001
            return None
        row = cur.fetchone()
        return row["property_id"] if row else None


def sync(dsn: str, out_dir: Path, *, prune_old_csvs: bool = True) -> Path:
    print(f"Connecting to {_redact_dsn(dsn)} …", flush=True)
    conn = psycopg2.connect(dsn)
    conn.set_session(readonly=True, autocommit=True)
    try:
        found = list_public_tables(conn)
        if not found:
            raise SystemExit("No public tables found in local-db")
        order = ordered_tables(found)
        extras = [t for t in order if t not in TABLE_ORDER]
        if extras:
            print(f"Extra tables (will include): {', '.join(extras)}", flush=True)
        print(f"Exporting {len(order)} table(s) → {out_dir}/", flush=True)

        out_dir.mkdir(parents=True, exist_ok=True)
        tables_meta: dict[str, Any] = {}
        for table in order:
            cols = table_columns(conn, table)
            if not cols:
                print(f"  skip {table} (no columns?)", flush=True)
                continue
            pk = primary_key(conn, table)
            csv_name = f"{table}.csv"
            path = out_dir / csv_name
            print(f"  {table} …", flush=True)
            rows = copy_table_to_csv(conn, table, path)
            print(f"    → {rows} rows → {path.name}", flush=True)
            tables_meta[table] = {
                "file": csv_name,
                "rows": rows,
                "columns": cols,
                "primary_key": pk,
                "create_sql": create_table_sql(table, cols, pk),
            }

        # Preserve prior window / property when possible; refresh from DB if missing.
        prev: dict[str, Any] = {}
        try:
            prev = load_manifest(out_dir)
        except FileNotFoundError:
            pass

        property_id = prev.get("property_id") or guess_property_id(conn)
        manifest = {
            "property_id": property_id,
            "from": prev.get("from"),
            "to": prev.get("to"),
            "equipment_ids": prev.get("equipment_ids"),
            "topic_count": prev.get("topic_count"),
            "estimated_data_mb": prev.get("estimated_data_mb"),
            "synced_from_local_db_at": datetime.now(timezone.utc).isoformat(),
            "table_order": order,
            "tables": tables_meta,
        }
        path = save_manifest(manifest, out_dir)

        if prune_old_csvs:
            keep = {meta["file"] for meta in tables_meta.values()} | {"manifest.json"}
            for stale in out_dir.glob("*.csv"):
                if stale.name not in keep:
                    print(f"  removing stale {stale.name}", flush=True)
                    stale.unlink()

        print(f"Wrote manifest {path}", flush=True)
        print(
            "Done. Re-load anytime with: python scripts/import_property_local.py",
            flush=True,
        )
        return path
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dsn",
        default=None,
        help=f"Postgres DSN (default: LOCAL_DB_* / {DEFAULT_DSN})",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help=f"Dump directory (default {dump_dir()})",
    )
    parser.add_argument(
        "--keep-stale-csvs",
        action="store_true",
        help="Do not delete CSV files for tables that no longer exist in local-db",
    )
    args = parser.parse_args()
    dsn = args.dsn or _dsn_from_env() or DEFAULT_DSN
    sync(dsn, dump_dir(args.out_dir), prune_old_csvs=not args.keep_stale_csvs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
