"""Shared helpers for single-property local Postgres export/import."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# Default dump directory (gitignored).
DUMP_DIR = Path("data/local_property")
MANIFEST_NAME = "manifest.json"

# Load order respects FK-ish dependencies used by the app.
TABLE_ORDER = [
    "property",
    "equipment_details",
    "topics",
    "tag",
    "topic_tag",
    "equipment_tag",
    "fault_information",
    "fault_topic",
    "fault_event",
    "data",
]

# Rough on-disk bytes per historian row (tuple + PK index) for the size guard.
BYTES_PER_DATA_ROW = 150


def dump_dir(path: Path | None = None) -> Path:
    return path if path is not None else DUMP_DIR


def manifest_path(out_dir: Path | None = None) -> Path:
    return dump_dir(out_dir) / MANIFEST_NAME


def load_manifest(out_dir: Path | None = None) -> dict[str, Any]:
    path = manifest_path(out_dir)
    if not path.is_file():
        raise FileNotFoundError(f"Missing manifest: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def save_manifest(manifest: dict[str, Any], out_dir: Path | None = None) -> Path:
    out = dump_dir(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = manifest_path(out)
    path.write_text(json.dumps(manifest, indent=2, default=str) + "\n", encoding="utf-8")
    return path


def quote_ident(name: str) -> str:
    """Double-quote a PostgreSQL identifier (handles camelCase Haystack cols)."""
    return '"' + name.replace('"', '""') + '"'


def pg_type(col: dict[str, Any]) -> str:
    """Map information_schema column row → PostgreSQL type for CREATE TABLE."""
    data_type = col["data_type"]
    udt = col.get("udt_name") or ""
    if data_type == "USER-DEFINED":
        return udt
    if data_type == "ARRAY":
        # udt_name is like _text → text[]
        return udt[1:] + "[]" if udt.startswith("_") else udt + "[]"
    if data_type == "character varying":
        maxlen = col.get("character_maximum_length")
        return f"varchar({maxlen})" if maxlen else "text"
    if data_type == "character":
        maxlen = col.get("character_maximum_length") or 1
        return f"char({maxlen})"
    if data_type == "numeric":
        p, s = col.get("numeric_precision"), col.get("numeric_scale")
        if p is not None and s is not None:
            return f"numeric({p},{s})"
        if p is not None:
            return f"numeric({p})"
        return "numeric"
    mapping = {
        "uuid": "uuid",
        "text": "text",
        "integer": "integer",
        "bigint": "bigint",
        "smallint": "smallint",
        "boolean": "boolean",
        "real": "real",
        "double precision": "double precision",
        "json": "json",
        "jsonb": "jsonb",
        "date": "date",
        "timestamp without time zone": "timestamp",
        "timestamp with time zone": "timestamptz",
        "time without time zone": "time",
        "time with time zone": "timetz",
        "bytea": "bytea",
    }
    return mapping.get(data_type, data_type)


def create_table_sql(table: str, columns: list[dict[str, Any]], pk: list[str]) -> str:
    """Build CREATE TABLE IF NOT EXISTS from introspected columns + PK."""
    lines: list[str] = []
    for col in columns:
        null_sql = "" if col["is_nullable"] == "YES" else " NOT NULL"
        lines.append(f"  {quote_ident(col['column_name'])} {pg_type(col)}{null_sql}")
    if pk:
        pk_cols = ", ".join(quote_ident(c) for c in pk)
        lines.append(f"  PRIMARY KEY ({pk_cols})")
    body = ",\n".join(lines)
    return f"CREATE TABLE IF NOT EXISTS {quote_ident(table)} (\n{body}\n);"


def estimate_data_mb(row_count: int, bytes_per_row: int = BYTES_PER_DATA_ROW) -> float:
    return (row_count * bytes_per_row) / (1024 * 1024)
