"""Build chart JSON from a `RetrievalResult` — no LLM, pure RDS timeseries.

Payload shape matches `frontend/src/mocks/charts.js` on `wk7-interface`:
  { chart_type, series[{name, unit, topic_id, data[{t,v}]}],
    fault_windows?, setpoints? }
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from building_diagnostics import obs
from building_diagnostics.db import queries
from building_diagnostics.retrieval.result import Intent, RetrievalResult, Sufficiency
from building_diagnostics.retrieval.router import _METRIC_SYNONYMS, Router
from building_diagnostics.retrieval.topics import ResolvedTopic, resolve_topic

# ~2× a ~400px chart width; LTTB preserves oscillation peaks for fault diagnosis.
_MAX_POINTS_PER_SERIES = 500

# FDD charts plot the correlator's top deviating points; cap the series count so the
# root-cause chart stays readable (one coherent y-axis, a handful of lines).
_FDD_MAX_SERIES = 4

# Display-friendly unit strings for Recharts axes.
_UNIT_LABEL: dict[str, str] = {
    "degreesfahrenheit": "°F",
    "degf": "°F",
    "percent": "%",
    "cfm": "CFM",
    "cubicfeetperminute": "CFM",
}


@obs.timed("chart.build")
def build_chart(result: RetrievalResult) -> dict[str, Any] | None:
    """Return a chart payload when the question is time-series, else None."""
    if not _should_build(result):
        return None

    # FDD root-cause answers get an inline chart of the deviating sensors over the
    # Fault window: window and points come from the fault event and
    # correlator, not from an explicit chart request.
    if result.path == Intent.FDD_FAULT_EXPLAIN:
        if result.params.get("sensor_window") and result.params.get("wants_chart"):
            return _build_sensor_window_chart(result)
        if result.rds_rows and result.params.get("wants_chart"):
            return _build_fdd_chart(result)
        return None

    params = result.params
    equipment_id = params.get("equipment_id")
    if not equipment_id:
        return None

    start, end = _parse_window(params)
    if not start or not end:
        return None

    topics = _topics_for_chart(result)
    if not topics:
        return None

    return _assemble_payload(equipment_id, topics, start, end)


def _build_fdd_chart(result: RetrievalResult) -> dict[str, Any] | None:
    """Chart the correlator's top deviating points across the fault window, so the
    plot mirrors the root-cause ordering the diagnosis narrates."""
    equipment_id = result.params.get("equipment_id")
    if not equipment_id or not result.rds_rows:
        return None

    ev = result.rds_rows[0]
    start, end = ev.get("start_time"), ev.get("end_time")
    if not start or not end:
        return None

    topics = _fdd_topics(result, equipment_id)
    if not topics:
        return None

    # Pad the window so the deviation is visible in context, with the fault interval
    # shaded in the middle (via `_fault_windows`).
    start, end = _pad_window(start, end)
    return _assemble_payload(equipment_id, topics, start, end)


def _assemble_payload(
    equipment_id: int,
    topics: list[ResolvedTopic],
    start: datetime,
    end: datetime,
) -> dict[str, Any] | None:
    """Fetch readings for `topics` over [start, end] and build the chart payload
    (series + fault-window shading + setpoint overlays). Shared by every path."""
    topic_ids = [t.topic_id for t in topics]
    rows = queries.readings_in_window(topic_ids, start, end)
    if not rows:
        return None

    by_topic: dict[int, list[dict[str, Any]]] = {tid: [] for tid in topic_ids}
    for row in rows:
        by_topic[row["topic_id"]].append(row)

    series = []
    for topic in topics:
        points = by_topic.get(topic.topic_id, [])
        if not points:
            continue
        raw_data = [
            {"t": _iso(row["ts"]), "v": round(float(row["value"]), 3)}
            for row in points
        ]
        series.append(
            {
                "name": _series_name(topic.dis),
                "unit": _unit_label(topic.unit),
                "topic_id": topic.topic_id,
                "data": _downsample_lttb(raw_data),
            }
        )

    if not series:
        return None

    payload: dict[str, Any] = {
        "chart_type": _chart_type(topics),
        "series": series,
    }

    fault_windows = _fault_windows(equipment_id, start, end)
    if fault_windows:
        payload["fault_windows"] = fault_windows

    setpoints = _setpoints(topics, start, end)
    if setpoints:
        payload["setpoints"] = setpoints

    return payload


def _should_build(result: RetrievalResult) -> bool:
    if result.sufficiency == Sufficiency.DECLINE:
        return False

    # FDD charts wait for an explicit yes (or a question that already asked
    # to plot). Window and points come from the fault event / sensor window.
    if result.path == Intent.FDD_FAULT_EXPLAIN:
        return bool(result.params.get("wants_chart")) and (
            bool(result.rds_rows) or bool(result.params.get("sensor_window"))
        )

    if result.path not in (Intent.POINT_VALUE, Intent.STATS, Intent.SETPOINT_COMPLIANCE):
        return False

    params = result.params
    # Only explicit chart/trend requests — not every windowed stats lookup.
    if not params.get("wants_chart"):
        return False
    return bool(params.get("start") and params.get("end"))


def _build_sensor_window_chart(result: RetrievalResult) -> dict[str, Any] | None:
    """Plot every point on the unit over the FDD sensor-window attachment."""
    equipment_id = result.params.get("equipment_id")
    sw = result.params.get("sensor_window") or {}
    if not equipment_id or not sw.get("topic_ids"):
        return None
    start, end = _parse_window(sw) if sw.get("start") else _parse_window(result.params)
    if not start or not end:
        return None
    try:
        topic_rows = queries.topics_for_equipment(equipment_id)
    except Exception:
        return None
    want = set(sw["topic_ids"])
    topics = [
        ResolvedTopic(topic_id=t["topic_id"], dis=str(t["dis"]), unit=t.get("unit"))
        for t in topic_rows
        if t["topic_id"] in want
    ]
    if not topics:
        return None
    return _assemble_payload(equipment_id, topics, start, end)


def _fdd_topics(result: RetrievalResult, equipment_id: int) -> list[ResolvedTopic]:
    """Resolve the sensors to plot for an FDD chart. Prefers the correlator's ranked
    deviating points (so the chart matches the narrated root-cause order); falls back
    to the fault_context doc's related points. Filtered to a single coherent unit —
    anchored on the first-deviation point — so the y-axis stays readable, and capped
    at `_FDD_MAX_SERIES`."""
    try:
        topic_rows = queries.topics_for_equipment(equipment_id)
    except Exception:
        return []
    by_dis = {t["dis"]: t for t in topic_rows}

    dis_order = [c["dis"] for c in result.params.get("correlation", [])]
    if not dis_order:
        fault_doc = next(
            (
                doc
                for doc in result.retrieved_docs
                if doc.payload.get("doc_type") == "fault_context"
            ),
            None,
        )
        related = fault_doc.payload.get("related_point_ids", []) if fault_doc else []
        id_to_dis = {t["topic_id"]: t["dis"] for t in topic_rows}
        dis_order = [id_to_dis[i] for i in related if i in id_to_dis]

    resolved: list[ResolvedTopic] = []
    seen: set[int] = set()
    for dis in dis_order:
        t = by_dis.get(dis)
        if not t or t["topic_id"] in seen:
            continue
        seen.add(t["topic_id"])
        resolved.append(
            ResolvedTopic(topic_id=t["topic_id"], dis=str(t["dis"]), unit=t.get("unit"))
        )

    # Keep only points sharing the first-deviation point's unit → one coherent axis.
    if resolved:
        primary = _unit_label(resolved[0].unit)
        resolved = [t for t in resolved if _unit_label(t.unit) == primary]
    return resolved[:_FDD_MAX_SERIES]


def _pad_window(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    """Widen a fault window so the deviation shows in context. Pads each side by the
    window length, clamped to [15 min, 60 min]. Inputs are tz-aware (RDS timestamptz),
    so the padded bounds stay tz-aware and keep driving the `data` index."""
    span = end - start
    pad = max(timedelta(minutes=15), min(span, timedelta(minutes=60)))
    return start - pad, end + pad


def _parse_window(params: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    start_s, end_s = params.get("start"), params.get("end")
    if not start_s or not end_s:
        return None, None
    start = datetime.fromisoformat(start_s)
    end = datetime.fromisoformat(end_s)
    return start, end


def _topics_for_chart(result: RetrievalResult) -> list[ResolvedTopic]:
    """Resolve every metric mentioned in the question (multi-series charts)."""
    params = result.params
    equipment_id = params.get("equipment_id")
    if not equipment_id:
        return []

    q = Router._normalize(result.question)
    concepts: list[str] = []
    seen: set[str] = set()
    hits: list[tuple[int, str]] = []
    for concept, phrases in _METRIC_SYNONYMS.items():
        for phrase in phrases:
            idx = q.find(phrase)
            if idx != -1:
                hits.append((idx, concept))
    hits.sort(key=lambda x: x[0])
    for _, concept in hits:
        if concept not in seen:
            seen.add(concept)
            concepts.append(concept)

    if not concepts and params.get("metric"):
        concepts = [params["metric"]]

    topics: list[ResolvedTopic] = []
    topic_ids: set[int] = set()
    for concept in concepts:
        rt = resolve_topic(equipment_id, concept)
        if rt and rt.topic_id not in topic_ids:
            topic_ids.add(rt.topic_id)
            topics.append(rt)

    if not topics and params.get("topic_id"):
        tid = int(params["topic_id"])
        for t in queries.topics_for_equipment(equipment_id):
            if t["topic_id"] == tid:
                topics.append(
                    ResolvedTopic(
                        topic_id=tid,
                        dis=str(t["dis"]),
                        unit=t.get("unit"),
                    )
                )
                break
    return topics


def _chart_type(topics: list[ResolvedTopic]) -> str:
    # Step charts are 0/1 axes — only when every series is a status point.
    if topics and all(_is_status_point(t.dis) for t in topics):
        return "step"
    return "multiline"


def _is_status_point(dis: str) -> bool:
    d = dis.lower()
    return d.endswith("_status") or d.endswith("-status")


def _series_name(dis: str) -> str:
    """Turn `AHU_1-0_Disc_airtemp` into a short display label."""
    tail = dis.split("_", 2)[-1] if "_" in dis else dis
    tail = tail.replace("-", " ").replace("_", " ")
    return tail.title()


def _unit_label(unit: str | None) -> str:
    if not unit:
        return ""
    key = unit.lower().replace(" ", "")
    return _UNIT_LABEL.get(key, unit)


def _iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        return ts.isoformat() + "Z"
    return ts.isoformat().replace("+00:00", "Z")


def _fault_windows(
    equipment_id: int, start: datetime, end: datetime
) -> list[dict[str, str]]:
    events = queries.fault_events_overlapping(equipment_id, start, end)
    windows = []
    for ev in events:
        ev_start = ev["start_time"]
        ev_end = ev.get("end_time")
        if ev_start is None:
            continue
        if ev_end is None:
            ev_end = end
        # Clip to the chart window.
        w_start = max(ev_start, start)
        w_end = min(ev_end, end)
        if w_start <= w_end:
            windows.append({"start": _iso(w_start), "end": _iso(w_end)})
    return windows


def _setpoints(
    topics: list[ResolvedTopic], start: datetime, end: datetime
) -> list[dict[str, Any]]:
    sp_ids = [t.setpoint_topic_id for t in topics if t.setpoint_topic_id]
    if not sp_ids:
        return []

    by_id = {t.setpoint_topic_id: t for t in topics if t.setpoint_topic_id}
    rows = queries.window_summaries(sp_ids, start, end)
    out: list[dict[str, Any]] = []
    for row in rows:
        tid = row["topic_id"]
        topic = by_id.get(tid)
        if not topic or row.get("mean_value") is None:
            continue
        out.append(
            {
                "name": _series_name(topic.setpoint_dis or "setpoint"),
                "value": round(float(row["mean_value"]), 3),
            }
        )
    return out


def _downsample_lttb(
    points: list[dict[str, Any]], max_points: int = _MAX_POINTS_PER_SERIES
) -> list[dict[str, Any]]:
    """Largest-Triangle-Three-Buckets — keeps hunting envelopes, caps payload size."""
    n = len(points)
    if n <= max_points:
        return points

    xy: list[tuple[float, float]] = []
    for p in points:
        ts = datetime.fromisoformat(p["t"].replace("Z", "+00:00"))
        xy.append((ts.timestamp() * 1000.0, float(p["v"])))

    return [points[i] for i in _lttb_indices(xy, max_points)]


def _lttb_indices(xy: list[tuple[float, float]], threshold: int) -> list[int]:
    """Return indices into `xy` selected by the LTTB algorithm."""
    n = len(xy)
    if threshold >= n or threshold < 3:
        return list(range(n))

    selected = [0]
    bucket_size = (n - 2) / (threshold - 2)
    prev = 0

    for i in range(threshold - 2):
        bucket_start = int((i + 1) * bucket_size) + 1
        bucket_end = min(int((i + 2) * bucket_size) + 1, n)

        avg_x = sum(xy[j][0] for j in range(bucket_start, bucket_end)) / max(
            bucket_end - bucket_start, 1
        )
        avg_y = sum(xy[j][1] for j in range(bucket_start, bucket_end)) / max(
            bucket_end - bucket_start, 1
        )

        range_start = int(i * bucket_size) + 1
        range_end = min(int((i + 1) * bucket_size) + 1, n - 1)

        ax, ay = xy[prev]
        best_idx = range_start
        best_area = -1.0
        for j in range(range_start, range_end):
            bx, by = xy[j]
            area = abs((ax - avg_x) * (by - ay) - (ax - bx) * (avg_y - ay))
            if area > best_area:
                best_area = area
                best_idx = j
        selected.append(best_idx)
        prev = best_idx

    selected.append(n - 1)
    return selected
