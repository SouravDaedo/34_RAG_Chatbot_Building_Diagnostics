"""Load a property dump from data/local_property/ into Docker local-db.

Prereqs:
  1. uv run python scripts/export_property_local.py --property-id …
  2. docker compose --profile local up -d local-db

    uv run python scripts/import_property_local.py
    uv run python scripts/import_property_local.py --dsn postgresql://bas_local:bas_local@127.0.0.1:5433/bas_data

Default DSN matches docker-compose local-db (port 5433, SSL off).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent))

from local_property_lib import (  # noqa: E402
    TABLE_ORDER,
    dump_dir,
    load_manifest,
    quote_ident,
)

DEFAULT_DSN = "postgresql://bas_local:bas_local@127.0.0.1:5433/bas_data?sslmode=disable"


def _dsn_from_env() -> str | None:
    """Build DSN from LOCAL_DB_* or DB_* if DB_PORT looks like the local container."""
    host = os.environ.get("LOCAL_DB_HOST") or os.environ.get("DB_HOST")
    port = os.environ.get("LOCAL_DB_PORT") or os.environ.get("DB_PORT")
    name = os.environ.get("LOCAL_DB_NAME") or os.environ.get("DB_NAME")
    user = os.environ.get("LOCAL_DB_USER") or os.environ.get("DB_USER")
    password = os.environ.get("LOCAL_DB_PASSWORD") or os.environ.get("DB_PASSWORD")
    sslmode = os.environ.get("LOCAL_DB_SSLMODE") or os.environ.get("DB_SSLMODE") or "disable"
    if not all([host, port, name, user, password]):
        return None
    # Only auto-use DB_* when pointed at the local compose port.
    if not os.environ.get("LOCAL_DB_HOST") and str(port) not in {"5433"}:
        return None
    return (
        f"host={host} port={port} dbname={name} user={user} "
        f"password={password} sslmode={sslmode}"
    )


def wait_for_db(dsn: str, attempts: int = 30) -> None:
    last: Exception | None = None
    for i in range(attempts):
        try:
            conn = psycopg2.connect(dsn)
            conn.close()
            return
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1)
            print(f"  waiting for local-db ({i + 1}/{attempts})…", flush=True)
    raise SystemExit(f"local-db not reachable: {last}")


def drop_and_create(conn: Any, table: str, create_sql: str) -> None:
    with conn.cursor() as cur:
        cur.execute(f"DROP TABLE IF EXISTS {quote_ident(table)} CASCADE")
        cur.execute(create_sql)


def copy_csv(conn: Any, table: str, csv_path: Path) -> int:
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        with conn.cursor() as cur:
            cur.copy_expert(
                f"COPY {quote_ident(table)} FROM STDIN WITH (FORMAT csv, HEADER true)",
                fh,
            )
            # rowcount for COPY is the number of rows loaded
            return cur.rowcount


def import_all(dsn: str, out_dir: Path, *, recreate: bool = True) -> None:
    manifest = load_manifest(out_dir)
    tables: dict[str, Any] = manifest["tables"]
    order = manifest.get("table_order") or TABLE_ORDER

    print(f"Property {manifest['property_id']}", flush=True)
    print(f"Window  {manifest['from']} → {manifest['to']}", flush=True)
    print(f"Connecting to {_redact_dsn(dsn)} …", flush=True)
    wait_for_db(dsn)

    conn = psycopg2.connect(dsn)
    conn.autocommit = False
    try:
        # Drop in reverse order so CASCADE is less surprising.
        if recreate:
            with conn.cursor() as cur:
                for table in reversed(order):
                    if table in tables:
                        cur.execute(f"DROP TABLE IF EXISTS {quote_ident(table)} CASCADE")
            conn.commit()

        for table in order:
            meta = tables.get(table)
            if not meta:
                print(f"  skip {table} (not in manifest)", flush=True)
                continue
            create_sql = meta["create_sql"]
            csv_path = out_dir / meta["file"]
            if not csv_path.is_file():
                raise SystemExit(f"Missing dump file: {csv_path}")
            print(f"  loading {table} from {csv_path.name} …", flush=True)
            drop_and_create(conn, table, create_sql)
            n = copy_csv(conn, table, csv_path)
            conn.commit()
            print(f"    → {n} rows", flush=True)

        conn.commit()

        # Helpful indexes matching RDS usage patterns (best-effort, after load).
        conn.autocommit = True
        with conn.cursor() as cur:
            for sql in (
                "CREATE INDEX IF NOT EXISTS data_topic_ts_idx ON data (topic_id, ts)",
                "CREATE INDEX IF NOT EXISTS fault_event_equipment_start_idx "
                "ON fault_event (equipment_id, start_time)",
                "CREATE INDEX IF NOT EXISTS topics_equipment_idx ON topics (equipment_id)",
            ):
                try:
                    cur.execute(sql)
                except Exception as exc:  # noqa: BLE001
                    print(f"  index skipped: {exc}", flush=True)

        print("Import complete.", flush=True)
        print(
            "Point config/.env at localhost:5433 (see config/.env.local.example), "
            "then: uv run python scripts/test_connections.py",
            flush=True,
        )
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _redact_dsn(dsn: str) -> str:
    if "://" not in dsn:
        # key=value form — hide password=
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
        "--no-recreate",
        action="store_true",
        help="Do not DROP existing tables first (still replaces each table)",
    )
    args = parser.parse_args()
    out = dump_dir(args.out_dir)
    dsn = args.dsn or _dsn_from_env() or DEFAULT_DSN
    import_all(dsn, out, recreate=not args.no_recreate)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
