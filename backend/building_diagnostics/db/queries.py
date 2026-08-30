"""Parameterised, SELECT-only SQL against the REAL VOLTTRON BAS schema.

Source of truth for the sample schema: docs/06-real-schema.md. Key mappings:
    equipment   -> equipment_details   (systemRef gives VAV->AHU; floorRef = floor)
    points      -> topics              (topic_id, dis, unit, equipment_id)
    timeseries  -> data                (ts, topic_id, value_string TEXT; ~1.6B rows)

Everything is driven off equipment_details, with no hardcoded property IDs.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from building_diagnostics import obs
from building_diagnostics.db import rds

# Only aggregate clean decimal values from the historian — the TEXT value_string
# column can hold sentinels like 'NaN' in some properties.
_NUMERIC = r"value_string ~ '^-?[0-9]+(\.[0-9]+)?$'"


def all_equipment() -> list[dict[str, Any]]:
    """All equipment records (AHU/VAV/ATU/FCU…).

    NB: several columns are camelCase Haystack refs and must be double-quoted,
    aliased back to stable keys so chunk payloads don't change: "spaceRef" AS
    space, "floorRef" AS floor, "systemRef" AS parent_equipment. There is no
    `parent_type` column (VAV→AHU is encoded purely by systemRef/parent_equipment).
    """
    return rds.fetch_all(
        """
        SELECT equipment_id, name, "floorRef" AS floor, zone, "spaceRef" AS space,
               "systemRef" AS parent_equipment, property_id
        FROM equipment_details
        ORDER BY equipment_id
        """
    )


def children_of(equipment_id: int) -> list[dict[str, Any]]:
    """Equipment whose systemRef is this one (e.g. VAVs under an AHU)."""
    return rds.fetch_all(
        """
        SELECT equipment_id, name
        FROM equipment_details
        WHERE "systemRef" = %s
        ORDER BY equipment_id
        """,
        (equipment_id,),
    )


@obs.timed("rds.topics_for_equipment")
def topics_for_equipment(equipment_id: int) -> list[dict[str, Any]]:
    """All BMS points (topics) attached to an equipment."""
    return rds.fetch_all(
        """
        SELECT topic_id, dis, unit, kind, topic_name, equipment_id
        FROM topics
        WHERE equipment_id = %s AND dis IS NOT NULL
        ORDER BY dis
        """,
        (equipment_id,),
    )


def topics_for_known_equipment() -> list[dict[str, Any]]:
    """Every topic that belongs to an equipment in equipment_details.

    Scopes the (huge, multi-property) topics table down to the points we have
    equipment context for — naturally the dev building, or whatever the test
    schema contains.
    """
    return rds.fetch_all(
        """
        SELECT t.topic_id, t.dis, t.unit, t.equipment_id, e.name AS equipment_name
        FROM topics t
        JOIN equipment_details e ON e.equipment_id = t.equipment_id
        WHERE t.dis IS NOT NULL
        ORDER BY t.equipment_id, t.dis
        """
    )


def data_time_range(topic_ids: list[int]) -> tuple[datetime | None, datetime | None]:
    """Min/max historian timestamp for a set of topics (bounded to use the PK)."""
    row = rds.fetch_one(
        """
        SELECT min(ts) AS mn, max(ts) AS mx
        FROM data
        WHERE topic_id = ANY(%s)
          AND ts > now() - interval '5 years'
        """,
        (topic_ids,),
    )
    return (row["mn"], row["mx"]) if row else (None, None)


def daily_summaries(
    topic_ids: list[int],
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    """Per-topic, per-day min/max/mean/std from the historian within [start, end].

    ts is bounded so the (ts, topic_id) primary key drives the scan.
    """
    return rds.fetch_all(
        f"""
        SELECT topic_id,
               date_trunc('day', ts)        AS day,
               count(*)                      AS n,
               min(value_string::numeric)    AS min_value,
               max(value_string::numeric)    AS max_value,
               round(avg(value_string::numeric), 3)    AS mean_value,
               round(stddev(value_string::numeric), 3) AS std_value
        FROM data
        WHERE topic_id = ANY(%s)
          AND ts BETWEEN %s AND %s
          AND {_NUMERIC}
        GROUP BY topic_id, date_trunc('day', ts)
        ORDER BY topic_id, day
        """,
        (topic_ids, start, end),
    )


# ── W4: fault context + troubleshooting guidance ─────────────────────────────

def fault_logs_for_known_equipment() -> list[dict[str, Any]]:
    """Every logged fault for equipment we have context for, with its definition.

    Scopes `fault_event` to equipment in `equipment_details` (our building / the
    test schema) by the join — the other property's faults drop out naturally.
    LEFT JOIN `fault_information` so faults with no definition still come through;
    their rule fields are just NULL and the builder degrades. The faulting topic
    comes from `fault_topic` when linked; `point_name` is the topic's `dis` for
    display and tag-resolver fallback.
    """
    return rds.fetch_all(
        """
        SELECT fe.event_id AS log_id, fe.equipment_id, fe.fault_id,
               ft.dis AS point_name, fe.start_time, fe.end_time,
               NULL::text AS last_value, fe.property_id,
               ft.topic_id AS faulting_topic_id,
               e.name  AS equipment_name,
               fi.short_fault_name, fi.long_fault_name,
               fi.fault_description, fi.root_causes
        FROM fault_event fe
        JOIN equipment_details e   ON e.equipment_id = fe.equipment_id
        LEFT JOIN fault_information fi ON fi.fault_id = fe.fault_id
        LEFT JOIN LATERAL (
            SELECT ft.topic_id, t.dis
            FROM fault_topic ft
            JOIN topics t ON t.topic_id = ft.topic_id
            WHERE ft.fault_id = fe.fault_id
              AND t.equipment_id = fe.equipment_id
            ORDER BY ft.topic_id
            LIMIT 1
        ) ft ON TRUE
        ORDER BY fe.equipment_id, fe.start_time, fe.event_id
        """
    )


@obs.timed("rds.window_summaries")
def window_summaries(
    topic_ids: list[int],
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    """Per-topic min/max/mean/std over a single fault window [start, end].

    Like daily_summaries but aggregated across the whole window (no per-day
    bucket), and also returns the last value in the window — the reading that
    characterises the fault at its tail. ts-bounded so the PK drives the scan.
    """
    return rds.fetch_all(
        f"""
        SELECT topic_id,
               count(*)                                AS n,
               min(value_string::numeric)              AS min_value,
               max(value_string::numeric)              AS max_value,
               round(avg(value_string::numeric), 3)    AS mean_value,
               round(stddev(value_string::numeric), 3) AS std_value,
               (array_agg(value_string::numeric ORDER BY ts DESC))[1] AS last_value
        FROM data
        WHERE topic_id = ANY(%s)
          AND ts BETWEEN %s AND %s
          AND {_NUMERIC}
        GROUP BY topic_id
        ORDER BY topic_id
        """,
        (topic_ids, start, end),
    )


def tags_for_topics(topic_ids: list[int]) -> dict[int, list[str]]:
    """topic_id -> sorted list of Haystack tag names (live topic_tag -> tag).

    This is the tagging vocabulary stored in the database; it matches
    docs/assets/required_tags_per_point.csv one-for-one. Drives the faulting-
    point resolver (point_name -> concept tags -> best-matching topic).
    """
    rows = rds.fetch_all(
        """
        SELECT tt.topic_id, t.tag_name
        FROM topic_tag tt
        JOIN tag t ON t.tag_id = tt.tag_id
        WHERE tt.topic_id = ANY(%s)
        ORDER BY tt.topic_id, t.tag_name
        """,
        (topic_ids,),
    )
    out: dict[int, list[str]] = {}
    for r in rows:
        out.setdefault(r["topic_id"], []).append(r["tag_name"])
    return out


def all_fault_information() -> list[dict[str, Any]]:
    """Every fault definition — the in-DB troubleshooting guidance (root causes)."""
    return rds.fetch_all(
        """
        SELECT fault_id, short_fault_name, long_fault_name,
               fault_description, root_causes
        FROM fault_information
        ORDER BY fault_id
        """
    )


# ── W5: retrieval-engine path queries ────────────────────────────────────────

@obs.timed("rds.point_value_at")
def point_value_at(
    topic_id: int, ts: datetime, window_min: int = 3
) -> dict[str, Any] | None:
    """The numeric reading nearest `ts` for a topic, within ±window_min minutes.

    Bounded by ts so the (ts, topic_id) PK drives the scan. Returns {ts, value}
    or None if no clean reading falls in the window.
    """
    lo, hi = ts - timedelta(minutes=window_min), ts + timedelta(minutes=window_min)
    return rds.fetch_one(
        f"""
        SELECT ts, value_string::numeric AS value
        FROM data
        WHERE topic_id = %s
          AND ts BETWEEN %s AND %s
          AND {_NUMERIC}
        ORDER BY abs(extract(epoch FROM (ts - %s)))
        LIMIT 1
        """,
        (topic_id, lo, hi, ts),
    )


@obs.timed("rds.count_threshold")
def count_threshold(
    topic_id: int, start: datetime, end: datetime, op: str, threshold: float
) -> dict[str, Any] | None:
    """Count readings matching `value <op> threshold` over [start, end].

    Returns {n_match, n_total} so a path can report a count or a percentage.
    `op` is validated against a fixed set (it is interpolated, not bound).
    """
    if op not in (">", ">=", "<", "<=", "="):
        raise ValueError(f"bad op: {op!r}")
    return rds.fetch_one(
        f"""
        SELECT count(*) FILTER (WHERE value_string::numeric {op} %s) AS n_match,
               count(*)                                            AS n_total
        FROM data
        WHERE topic_id = %s
          AND ts BETWEEN %s AND %s
          AND {_NUMERIC}
        """,
        (threshold, topic_id, start, end),
    )


@obs.timed("rds.readings_in_window")
def readings_in_window(
    topic_ids: list[int], start: datetime, end: datetime
) -> list[dict[str, Any]]:
    """Raw 1-min readings for a set of topics over [start, end], time-ordered.

    Feeds the correlator's first-deviation analysis. ts-bounded so the (ts,
    topic_id) PK drives the scan; pass tz-aware UTC datetimes (a naive param is
    read as `timestamp without time zone` and cannot use the index on `ts`).
    """
    return rds.fetch_all(
        f"""
        SELECT topic_id, ts, value_string::numeric AS value
        FROM data
        WHERE topic_id = ANY(%s)
          AND ts BETWEEN %s AND %s
          AND {_NUMERIC}
        ORDER BY topic_id, ts
        """,
        (topic_ids, start, end),
    )


@obs.timed("rds.fault_events_for")
def fault_events_for(
    equipment_id: int,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[dict[str, Any]]:
    """Fault events for an equipment (optionally within a start-time window).

    Joins `fault_information` for the human-readable name/description — this is the
    base-table read path used while `fault_event_summary` (the materialized view)
    is empty. One row per firing; durations in minutes.
    """
    sql = """
        SELECT fe.event_id, fe.fault_id, fe.start_time, fe.end_time,
               round(extract(epoch FROM (fe.end_time - fe.start_time)) / 60) AS dur_min,
               fi.function_name, fi.short_fault_name, fi.fault_description,
               fi.root_causes
        FROM fault_event fe
        LEFT JOIN fault_information fi ON fi.fault_id = fe.fault_id
        WHERE fe.equipment_id = %s
    """
    params: list[Any] = [equipment_id]
    if start is not None:
        sql += " AND fe.start_time >= %s"
        params.append(start)
    if end is not None:
        sql += " AND fe.start_time <= %s"
        params.append(end)
    sql += " ORDER BY fe.start_time, fe.event_id"
    return rds.fetch_all(sql, tuple(params))


@obs.timed("rds.child_zone_cooling_compliance_rank")
def child_zone_cooling_compliance_rank(
    parent_equipment_id: int,
    start: datetime,
    end: datetime,
    *,
    worst: bool = True,
) -> dict[str, Any] | None:
    """Occupied cooling setpoint exceedance % per child zone; return best or worst.

    Joins child VAVs via equipment_details.systemRef, pivots zone temp / occ
    cooling setpoint / occupied flag by dis pattern (schema-agnostic).
    """
    order = "DESC" if worst else "ASC"
    return rds.fetch_one(
        f"""
        WITH zone_ts AS (
          SELECT t.equipment_id, d.ts,
            MAX(CASE WHEN lower(t.dis) LIKE '%%box_airtemp%%'
                THEN d.value_string::numeric END) AS zone_temp,
            MAX(CASE WHEN lower(t.dis) LIKE '%%gen_occ-coolsp%%'
                THEN d.value_string::numeric END) AS cool_setpt,
            MAX(CASE WHEN lower(t.dis) LIKE '%%gen_eff-occup%%'
                THEN d.value_string::numeric END) AS occupied
          FROM data d
          JOIN topics t ON d.topic_id = t.topic_id
          JOIN equipment_details e ON e.equipment_id = t.equipment_id
          WHERE e."systemRef" = %s
            AND d.ts BETWEEN %s AND %s
            AND (lower(t.dis) LIKE '%%box_airtemp%%'
                 OR lower(t.dis) LIKE '%%gen_occ-coolsp%%'
                 OR lower(t.dis) LIKE '%%gen_eff-occup%%')
          GROUP BY t.equipment_id, d.ts
        ), ranked AS (
          SELECT equipment_id,
            ROUND(100.0 * COUNT(*) FILTER (WHERE zone_temp > cool_setpt AND occupied = 1)
              / NULLIF(COUNT(*) FILTER (WHERE zone_temp IS NOT NULL
                  AND cool_setpt IS NOT NULL AND occupied = 1), 0), 1) AS pct
          FROM zone_ts
          GROUP BY equipment_id
        )
        SELECT e.equipment_id, e.name, r.pct
        FROM ranked r
        JOIN equipment_details e ON e.equipment_id = r.equipment_id
        ORDER BY r.pct {order} NULLS LAST
        LIMIT 1
        """,
        (parent_equipment_id, start, end),
    )


@obs.timed("rds.fault_events_overlapping")
def fault_events_overlapping(
    equipment_id: int,
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    """Fault events whose interval intersects [start, end].

    Unlike `fault_events_for` (start_time in range), this includes events that
    began before the window but were still active during it — needed for chart
    fault-window shading without changing fault-count retrieval semantics.
    """
    return rds.fetch_all(
        """
        SELECT fe.event_id, fe.fault_id, fe.start_time, fe.end_time,
               round(extract(epoch FROM (fe.end_time - fe.start_time)) / 60) AS dur_min,
               fi.function_name, fi.short_fault_name, fi.fault_description,
               fi.root_causes
        FROM fault_event fe
        LEFT JOIN fault_information fi ON fi.fault_id = fe.fault_id
        WHERE fe.equipment_id = %s
          AND fe.start_time <= %s
          AND (fe.end_time IS NULL OR fe.end_time >= %s)
        ORDER BY fe.start_time, fe.event_id
        """,
        (equipment_id, end, start),
    )
