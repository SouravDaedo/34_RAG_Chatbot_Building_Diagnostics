"""Export one property's BMS subset from RDS into data/local_property/.

Requires a working RDS connection (SSH tunnel + config/.env).

    uv run python scripts/export_property_local.py --property-id f22f113d-...
    uv run python scripts/export_property_local.py --property-id <uuid> --from 2025-07-01 --to 2025-07-15
    uv run python scripts/export_property_local.py --list-properties

Writes CSV dumps + manifest.json for scripts/import_property_local.py.
Refuses to export if estimated `data` size exceeds --max-mb (default 500).
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from local_property_lib import (  # noqa: E402
    TABLE_ORDER,
    create_table_sql,
    dump_dir,
    estimate_data_mb,
    quote_ident,
    save_manifest,
)

from building_diagnostics.db import rds  # noqa: E402


def _parse_ts(value: str) -> datetime:
    """Parse YYYY-MM-DD or ISO timestamp → tz-aware UTC."""
    raw = value.strip()
    if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        dt = datetime.fromisoformat(raw).replace(tzinfo=timezone.utc)
        return dt
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _table_columns(table: str) -> list[dict[str, Any]]:
    return rds.fetch_all(
        """
        SELECT column_name, data_type, udt_name, is_nullable,
               character_maximum_length, numeric_precision, numeric_scale
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        ORDER BY ordinal_position
        """,
        (table,),
    )


def _primary_key(table: str) -> list[str]:
    rows = rds.fetch_all(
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
    return [r["column_name"] for r in rows]


def list_properties() -> list[dict[str, Any]]:
    return rds.fetch_all(
        """
        SELECT p.property_id::text AS property_id,
               p.user_defined_name AS property_name,
               p.group_name,
               count(e.equipment_id) AS equipment_count
        FROM property p
        LEFT JOIN equipment_details e ON e.property_id = p.property_id
        GROUP BY p.property_id, p.user_defined_name, p.group_name
        ORDER BY p.user_defined_name NULLS LAST, p.property_id
        """
    )


def resolve_property_id(raw: str) -> str:
    """Exact UUID or unique prefix match against property / equipment_details."""
    needle = raw.strip().lower()
    rows = rds.fetch_all(
        """
        SELECT DISTINCT property_id::text AS property_id
        FROM (
            SELECT property_id FROM property
            UNION
            SELECT property_id FROM equipment_details WHERE property_id IS NOT NULL
        ) u
        WHERE property_id::text = %s
           OR property_id::text ILIKE %s
        ORDER BY property_id
        """,
        (needle, needle + "%"),
    )
    if not rows:
        available = list_properties()
        hint = ", ".join(
            f"{r['property_id']} ({r.get('property_name') or 'unnamed'})"
            for r in available
        ) or "(none found)"
        raise SystemExit(f"No property matching {raw!r}. Available: {hint}")
    if len(rows) > 1:
        ids = ", ".join(r["property_id"] for r in rows)
        raise SystemExit(f"Ambiguous property prefix {raw!r}; matches: {ids}")
    return rows[0]["property_id"]


def equipment_ids_for(property_id: str) -> list[int]:
    rows = rds.fetch_all(
        """
        SELECT equipment_id
        FROM equipment_details
        WHERE property_id::text = %s
        ORDER BY equipment_id
        """,
        (property_id,),
    )
    return [int(r["equipment_id"]) for r in rows]


def topic_ids_for(equipment_ids: list[int]) -> list[int]:
    if not equipment_ids:
        return []
    rows = rds.fetch_all(
        """
        SELECT topic_id
        FROM topics
        WHERE equipment_id = ANY(%s)
        ORDER BY topic_id
        """,
        (equipment_ids,),
    )
    return [int(r["topic_id"]) for r in rows]


def data_time_range(topic_ids: list[int]) -> tuple[datetime | None, datetime | None]:
    if not topic_ids:
        return None, None
    row = rds.fetch_one(
        """
        SELECT min(ts) AS mn, max(ts) AS mx
        FROM data
        WHERE topic_id = ANY(%s)
          AND ts > now() - interval '5 years'
        """,
        (topic_ids,),
    )
    if not row:
        return None, None
    return row["mn"], row["mx"]


def count_data(topic_ids: list[int], start: datetime, end: datetime) -> int:
    if not topic_ids:
        return 0
    row = rds.fetch_one(
        """
        SELECT count(*)::bigint AS n
        FROM data
        WHERE topic_id = ANY(%s)
          AND ts BETWEEN %s AND %s
        """,
        (topic_ids, start, end),
    )
    return int(row["n"]) if row else 0


def _copy_query_to_csv(sql: str, params: tuple[Any, ...], dest: Path) -> int:
    """Stream COPY (SELECT …) TO STDOUT CSV into dest; return rows copied."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with rds.get_connection() as conn:
        with conn.cursor() as cur:
            bound = cur.mogrify(sql, params).decode("utf-8")
            copy_sql = f"COPY ({bound}) TO STDOUT WITH (FORMAT csv, HEADER true)"
            with dest.open("w", encoding="utf-8", newline="") as fh:
                cur.copy_expert(copy_sql, fh)
            return int(cur.rowcount)


def export_table(
    table: str,
    select_sql: str,
    params: tuple[Any, ...],
    out_dir: Path,
    columns: list[dict[str, Any]],
    pk: list[str],
) -> dict[str, Any]:
    csv_name = f"{table}.csv"
    path = out_dir / csv_name
    print(f"  exporting {table} …", flush=True)
    rows = _copy_query_to_csv(select_sql, params, path)
    print(f"    → {rows} rows → {path}", flush=True)
    return {
        "file": csv_name,
        "rows": rows,
        "columns": columns,
        "primary_key": pk,
        "create_sql": create_table_sql(table, columns, pk),
    }


def build_exports(
    property_id: str,
    equipment_ids: list[int],
    topic_ids: list[int],
    start: datetime,
    end: datetime,
    out_dir: Path,
) -> dict[str, dict[str, Any]]:
    """Export each table; return per-table manifest entries."""
    results: dict[str, dict[str, Any]] = {}

    def cols(table: str) -> list[dict[str, Any]]:
        c = _table_columns(table)
        if not c:
            raise SystemExit(f"Table {table!r} not found in public schema on RDS")
        return c

    # property
    t = "property"
    col = cols(t)
    names = ", ".join(quote_ident(c["column_name"]) for c in col)
    results[t] = export_table(
        t,
        f"SELECT {names} FROM property WHERE property_id::text = %s",
        (property_id,),
        out_dir,
        col,
        _primary_key(t) or ["property_id"],
    )

    # equipment_details
    t = "equipment_details"
    col = cols(t)
    names = ", ".join(quote_ident(c["column_name"]) for c in col)
    results[t] = export_table(
        t,
        f"SELECT {names} FROM equipment_details WHERE property_id::text = %s",
        (property_id,),
        out_dir,
        col,
        _primary_key(t) or ["equipment_id"],
    )

    # topics
    t = "topics"
    col = cols(t)
    names = ", ".join(quote_ident(c["column_name"]) for c in col)
    results[t] = export_table(
        t,
        f"SELECT {names} FROM topics WHERE equipment_id = ANY(%s)",
        (equipment_ids,),
        out_dir,
        col,
        _primary_key(t) or ["topic_id"],
    )

    # data (bounded)
    t = "data"
    col = cols(t)
    names = ", ".join(quote_ident(c["column_name"]) for c in col)
    results[t] = export_table(
        t,
        f"""
        SELECT {names} FROM data
        WHERE topic_id = ANY(%s) AND ts BETWEEN %s AND %s
        """,
        (topic_ids, start, end),
        out_dir,
        col,
        _primary_key(t) or ["ts", "topic_id"],
    )

    # fault_event
    t = "fault_event"
    col = cols(t)
    names = ", ".join(quote_ident(c["column_name"]) for c in col)
    results[t] = export_table(
        t,
        f"SELECT {names} FROM fault_event WHERE property_id::text = %s",
        (property_id,),
        out_dir,
        col,
        _primary_key(t) or ["event_id"],
    )

    fault_ids = [
        r["fault_id"]
        for r in rds.fetch_all(
            "SELECT DISTINCT fault_id FROM fault_event WHERE property_id::text = %s",
            (property_id,),
        )
        if r.get("fault_id") is not None
    ]

    # fault_information — all defs for fault ids on this property; if none, full catalog
    t = "fault_information"
    col = cols(t)
    names = ", ".join(quote_ident(c["column_name"]) for c in col)
    if fault_ids:
        sql = f"SELECT {names} FROM fault_information WHERE fault_id = ANY(%s)"
        params: tuple[Any, ...] = (fault_ids,)
    else:
        sql = f"SELECT {names} FROM fault_information"
        params = ()
    results[t] = export_table(t, sql, params, out_dir, col, _primary_key(t) or ["fault_id"])

    # fault_topic — by fault_id or topic_id in scope
    t = "fault_topic"
    col = cols(t)
    names = ", ".join(quote_ident(c["column_name"]) for c in col)
    results[t] = export_table(
        t,
        f"""
        SELECT {names} FROM fault_topic
        WHERE fault_id = ANY(%s) OR topic_id = ANY(%s)
        """,
        (fault_ids or [""], topic_ids or [-1]),
        out_dir,
        col,
        _primary_key(t),
    )

    # topic_tag
    t = "topic_tag"
    col = cols(t)
    names = ", ".join(quote_ident(c["column_name"]) for c in col)
    results[t] = export_table(
        t,
        f"SELECT {names} FROM topic_tag WHERE topic_id = ANY(%s)",
        (topic_ids or [-1],),
        out_dir,
        col,
        _primary_key(t),
    )

    # equipment_tag
    t = "equipment_tag"
    col = cols(t)
    names = ", ".join(quote_ident(c["column_name"]) for c in col)
    results[t] = export_table(
        t,
        f"SELECT {names} FROM equipment_tag WHERE equipment_id = ANY(%s)",
        (equipment_ids or [-1],),
        out_dir,
        col,
        _primary_key(t),
    )

    # tag — only tags referenced by exported topic_tag / equipment_tag
    t = "tag"
    col = cols(t)
    names = ", ".join(quote_ident(c["column_name"]) for c in col)
    results[t] = export_table(
        t,
        f"""
        SELECT {names} FROM tag
        WHERE tag_id IN (
            SELECT tag_id FROM topic_tag WHERE topic_id = ANY(%s)
            UNION
            SELECT tag_id FROM equipment_tag WHERE equipment_id = ANY(%s)
        )
        """,
        (topic_ids or [-1], equipment_ids or [-1]),
        out_dir,
        col,
        _primary_key(t) or ["tag_id"],
    )

    # Ensure TABLE_ORDER coverage
    missing = [name for name in TABLE_ORDER if name not in results]
    if missing:
        raise SystemExit(f"Internal error: missing exports for {missing}")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--property-id",
        help="Property UUID (or unique prefix, e.g. f22f113d)",
    )
    parser.add_argument("--from", dest="from_ts", help="Start time (YYYY-MM-DD or ISO)")
    parser.add_argument("--to", dest="to_ts", help="End time (YYYY-MM-DD or ISO)")
    parser.add_argument(
        "--max-mb",
        type=float,
        default=500.0,
        help="Abort if estimated data size exceeds this many MB (default 500)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help=f"Output directory (default {dump_dir()})",
    )
    parser.add_argument(
        "--list-properties",
        action="store_true",
        help="List property_ids visible on RDS and exit",
    )
    args = parser.parse_args()
    out = dump_dir(args.out_dir)

    try:
        if args.list_properties:
            for row in list_properties():
                name = row.get("property_name") or "(unnamed)"
                group = row.get("group_name") or ""
                group_bit = f"  group={group}" if group else ""
                print(
                    f"{row['property_id']}  name={name}{group_bit}  "
                    f"equipment={row['equipment_count']}"
                )
            return 0

        if not args.property_id:
            parser.error("--property-id is required (or use --list-properties)")

        print("Connecting to RDS …", flush=True)
        rds.ping()
        property_id = resolve_property_id(args.property_id)
        print(f"Property: {property_id}", flush=True)

        equipment_ids = equipment_ids_for(property_id)
        if not equipment_ids:
            raise SystemExit(f"No equipment_details rows for property {property_id}")
        print(f"Equipment: {len(equipment_ids)} → {equipment_ids}", flush=True)

        topic_ids = topic_ids_for(equipment_ids)
        if not topic_ids:
            raise SystemExit("No topics for this property's equipment")
        print(f"Topics: {len(topic_ids)}", flush=True)

        if args.from_ts and args.to_ts:
            start, end = _parse_ts(args.from_ts), _parse_ts(args.to_ts)
        elif args.from_ts or args.to_ts:
            raise SystemExit("Provide both --from and --to, or neither (auto range)")
        else:
            start, end = data_time_range(topic_ids)
            if start is None or end is None:
                raise SystemExit("No data rows found for this property's topics")
        if start > end:
            raise SystemExit(f"Invalid window: {start} > {end}")
        print(f"Time window: {start} → {end}", flush=True)

        n_data = count_data(topic_ids, start, end)
        est = estimate_data_mb(n_data)
        print(f"data rows: {n_data:,}  (~{est:.1f} MB estimated)", flush=True)
        if est > args.max_mb:
            raise SystemExit(
                f"Estimated size {est:.1f} MB exceeds --max-mb {args.max_mb}. "
                "Narrow --from/--to or raise --max-mb."
            )

        out.mkdir(parents=True, exist_ok=True)
        tables = build_exports(property_id, equipment_ids, topic_ids, start, end, out)

        manifest = {
            "property_id": property_id,
            "from": start.isoformat(),
            "to": end.isoformat(),
            "equipment_ids": equipment_ids,
            "topic_count": len(topic_ids),
            "estimated_data_mb": round(est, 2),
            "table_order": TABLE_ORDER,
            "tables": tables,
        }
        path = save_manifest(manifest, out)
        print(f"Wrote manifest {path}", flush=True)
        print("Done. Next: docker compose --profile local up -d local-db", flush=True)
        print("Then:  uv run python scripts/import_property_local.py", flush=True)
        return 0
    finally:
        rds.close()


if __name__ == "__main__":
    raise SystemExit(main())
