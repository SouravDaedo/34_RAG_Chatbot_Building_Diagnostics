"""Retrieval paths — one per `Intent`. Each consumes a `RouteDecision` and
returns a `RetrievalResult` for the generation layer.

Access patterns:
  * point_value / stats / setpoint_compliance  → direct / aggregation SQL on `data`
  * fault_lookup                               → aggregation SQL on `fault_event`
  * fdd_fault_explain                          → fault_event SQL + Qdrant fault_context
  * equipment_info                             → Qdrant semantic search

`sufficiency` and `citations` are computed here, at retrieval time, from what was
found — never an LLM self-report. The decline outcome falls out naturally: empty
SQL or a weak semantic hit → `Sufficiency.DECLINE`.
"""

from __future__ import annotations

import re
from datetime import timedelta

from building_diagnostics.db import queries
from building_diagnostics.retrieval import search
from building_diagnostics.retrieval.correlator import first_deviation_order
from building_diagnostics.retrieval.result import (
    Intent,
    RetrievalResult,
    RetrievedDoc,
    Source,
    Sufficiency,
)
from building_diagnostics.retrieval.router import RouteDecision
from building_diagnostics.retrieval.topics import resolve_topic
from building_diagnostics.settings import get_settings

# Semantic-path decline threshold. It is sourced from settings (env
# DECLINE_SCORE) so it can be calibrated for each building without a code change.
def _decline_score() -> float:
    return get_settings().decline_score


def _base(d: RouteDecision, intent: Intent) -> RetrievalResult:
    return RetrievalResult(
        question=d.question,
        path=intent,
        params=_params_dict(d),
        router_confidence=d.confidence,
    )


def _params_dict(d: RouteDecision) -> dict:
    p = d.params
    return {
        "equipment_id": p.equipment_id,
        "equipment_name": p.equipment_name,
        "metric": p.metric,
        "fault_phrase": p.fault_phrase,
        "start": p.start.isoformat() if p.start else None,
        "end": p.end.isoformat() if p.end else None,
        "exact_ts": p.exact_ts.isoformat() if p.exact_ts else None,
        "aggregation": p.aggregation,
        "wants_chart": p.wants_chart,
        "floor": p.floor,
        "attachments": list(p.extra.get("attachments") or []),
        "candidate_intents": list(p.extra.get("candidate_intents") or []),
    }


# ── general BMS paths ─────────────────────────────────────────────────────────

def point_value(d: RouteDecision) -> RetrievalResult:
    p = d.params
    r = _base(d, Intent.POINT_VALUE)
    if not p.equipment_id or not p.metric:
        return _decline(r, "no equipment/metric resolved")
    rt = resolve_topic(p.equipment_id, p.metric)
    if not rt:
        return _decline(r, f"{p.equipment_name} has no '{p.metric}' point")

    r.source = Source.RDS_SQL
    r.params["topic_id"] = rt.topic_id  # chart eval looks for this
    r.params["dis"] = rt.dis

    if p.exact_ts:
        row = queries.point_value_at(rt.topic_id, p.exact_ts)
        if not row:
            return _decline(r, "no reading near timestamp")
        val = float(row["value"])
        r.rds_rows = [row]
        r.add_grounded(f"{rt.dis} @ {p.exact_ts:%H:%M}", val, rt.unit, f"topic:{rt.topic_id}")
        r.citations = [f"topic:{rt.topic_id}@{row['ts']:%Y-%m-%dT%H:%M}"]
        r.sufficiency = Sufficiency.CONCLUSIVE
        return r

    # window / chart request: characterise the series, expose the topic_id
    if p.start and p.end:
        rows = queries.window_summaries([rt.topic_id], p.start, p.end)
        if not rows:
            return _decline(r, "no data in window")
        r.rds_rows = rows
        m = rows[0]
        # Ground every window stat, not just the mean — a chart caption naturally
        # states the range (min/max) and last value, and the guard must accept them.
        src = f"topic:{rt.topic_id}"
        for stat_key, label in [
            ("min_value", "min"),
            ("max_value", "max"),
            ("mean_value", "mean"),
            ("std_value", "std"),
            ("last_value", "last"),
        ]:
            if m.get(stat_key) is not None:
                r.add_grounded(f"{rt.dis} {label}", float(m[stat_key]), rt.unit, src)
        # Ground the span (max - min) — a caption naturally states the range width;
        # matches the stats path so the guard accepts the correct derived value.
        if m.get("max_value") is not None and m.get("min_value") is not None:
            r.add_grounded(f"{rt.dis} range", float(m["max_value"]) - float(m["min_value"]),
                           rt.unit, src)
        r.citations = [f"topic:{rt.topic_id}"]
        r.sufficiency = Sufficiency.CONCLUSIVE
        return r
    return _decline(r, "no timestamp or window")


def stats(d: RouteDecision) -> RetrievalResult:
    p = d.params
    r = _base(d, Intent.STATS)
    if not p.equipment_id or not p.metric or not (p.start and p.end):
        return _decline(r, "need equipment + metric + window")
    rt = resolve_topic(p.equipment_id, p.metric)
    if not rt:
        return _decline(r, f"{p.equipment_name} has no '{p.metric}' point")

    thr = _extract_threshold(d.question)
    if thr is not None and p.aggregation in ("percentage", "count"):
        op = ">" if re.search(r"above|over|exceed|greater", d.question.lower()) else "<"
        row = queries.count_threshold(rt.topic_id, p.start, p.end, op, thr)
        n_match = int(row["n_match"]) if row else 0
        n_total = int(row["n_total"]) if row else 0
        r.source = Source.RDS_SQL
        r.params["topic_id"] = rt.topic_id
        r.rds_rows = [row] if row else []
        src = f"topic:{rt.topic_id}"
        is_pct = p.aggregation == "percentage"
        # Headline value FIRST — the retrieval scorer and the caption both read
        # grounded_values[0]: a percentage question expects the pct, a count the
        # match count.
        if is_pct and n_total:
            r.add_grounded(f"pct {op} {thr}", round(100 * n_match / n_total, 1), "%", src)
        # Supporting numbers a percentage answer routinely shows its working with
        # ("439 of 1440 = 30.5% = 0.305") — each grounded so the guard doesn't flag
        # the count, total, echoed threshold, or fraction form as fabricated.
        r.add_grounded(f"readings {op} {thr}", n_match, "count", src)
        r.add_grounded(f"threshold {op}", float(thr), rt.unit, src)
        if n_total:
            r.add_grounded("readings_total", n_total, "count", src)
        if is_pct and n_total:
            r.add_grounded(f"frac {op} {thr}", round(n_match / n_total, 4), "", src)
        r.citations = [src]
        r.sufficiency = Sufficiency.CONCLUSIVE if n_total else Sufficiency.DECLINE
        return r

    rows = queries.window_summaries([rt.topic_id], p.start, p.end)
    if not rows or rows[0].get("n", 0) in (0, None):
        return _decline(r, "no data in window")

    m = rows[0]
    agg = p.aggregation or "avg"
    pick = {"avg": "mean_value", "min": "min_value", "max": "max_value"}.get(agg, "mean_value")
    value = float(m[pick])
    r.source = Source.RDS_SQL
    r.params["topic_id"] = rt.topic_id
    r.rds_rows = rows
    r.add_grounded(f"{agg}({rt.dis})", value, rt.unit, f"topic:{rt.topic_id}")
    # Ground every window stat, not just the requested aggregate — the answer
    # routinely reports the full min/max/mean/std/last from the retrieved row, and
    # the guard must accept them (they are retrieved, not fabricated).
    src = f"topic:{rt.topic_id}"
    for stat_key, label in [
        ("min_value", "min"), ("max_value", "max"), ("mean_value", "mean"),
        ("std_value", "std"), ("last_value", "last"),
    ]:
        if m.get(stat_key) is not None:
            r.add_grounded(f"{rt.dis} {label}", float(m[stat_key]), rt.unit, src)
    r.citations = [f"topic:{rt.topic_id}"]
    r.sufficiency = Sufficiency.CONCLUSIVE
    return r


def setpoint_compliance(d: RouteDecision) -> RetrievalResult:
    p = d.params
    r = _base(d, Intent.SETPOINT_COMPLIANCE)

    if p.extra.get("child_zone_ranking"):
        if not p.equipment_id or not (p.start and p.end):
            return _decline(r, "need parent equipment + window for zone ranking")
        row = queries.child_zone_cooling_compliance_rank(
            p.equipment_id,
            p.start,
            p.end,
            worst=p.extra.get("rank_worst", True),
        )
        if not row or row.get("pct") is None:
            return _decline(r, "no occupied compliance data for child zones")
        r.source = Source.RDS_SQL
        r.rds_rows = [row]
        pct = float(row["pct"])
        r.add_grounded(
            "pct_exceeded_cooling_setpoint", pct, "%", f"equipment:{row['equipment_id']}"
        )
        r.citations = [f"equipment:{row['equipment_id']}"]
        r.sufficiency = Sufficiency.CONCLUSIVE
        return r

    if not p.equipment_id or not p.metric or not (p.start and p.end):
        return _decline(r, "need equipment + metric + window")
    rt = resolve_topic(p.equipment_id, p.metric)
    if not rt:
        return _decline(r, f"{p.equipment_name} has no '{p.metric}' point")
    r.source = Source.RDS_SQL
    r.params["topic_id"] = rt.topic_id

    thr = _extract_threshold(d.question)
    if thr is not None:
        op = ">" if re.search(r"above|over|exceed|greater", d.question.lower()) else "<"
        row = queries.count_threshold(rt.topic_id, p.start, p.end, op, thr)
        n_match = int(row["n_match"]) if row else 0
        n_total = int(row["n_total"]) if row else 0
        r.rds_rows = [row] if row else []
        r.add_grounded(f"readings {op} {thr}", n_match, "count", f"topic:{rt.topic_id}")
        if n_total:
            r.add_grounded("pct_of_window", round(100 * n_match / n_total, 1), "%")
        r.citations = [f"topic:{rt.topic_id}"]
        r.sufficiency = Sufficiency.CONCLUSIVE if n_total else Sufficiency.DECLINE
        return r

    # no explicit threshold: surface the sensor stats + its setpoint sibling value
    rows = queries.window_summaries([rt.topic_id], p.start, p.end)
    if not rows:
        return _decline(r, "no data in window")
    r.rds_rows = rows
    r.add_grounded(f"mean({rt.dis})", float(rows[0]["mean_value"]), rt.unit, f"topic:{rt.topic_id}")
    if rt.setpoint_topic_id:
        sp = queries.window_summaries([rt.setpoint_topic_id], p.start, p.end)
        if sp:
            r.add_grounded(f"mean({rt.setpoint_dis})", float(sp[0]["mean_value"]),
                           rt.unit, f"topic:{rt.setpoint_topic_id}")
    r.citations = [f"topic:{rt.topic_id}"]
    r.sufficiency = Sufficiency.SUGGESTIVE  # comparison is W6's job
    return r


def equipment_info(d: RouteDecision) -> RetrievalResult:
    p = d.params
    r = _base(d, Intent.EQUIPMENT_INFO)
    docs = search.search(
        p.metric_phrase or d.question,
        doc_types=["equipment", "point"],
        equipment_id=p.equipment_id,
        limit=5,
    )
    return _finish_semantic(r, docs)


# ── fault paths ───────────────────────────────────────────────────────────────

def fault_lookup(d: RouteDecision) -> RetrievalResult:
    p = d.params
    r = _base(d, Intent.FAULT_LOOKUP)
    if not p.equipment_id:
        return _decline(r, "equipment not in this building")
    events = _matching_events(d)
    r.source = Source.RDS_SQL
    r.rds_rows = events

    total = sum(int(e["dur_min"]) for e in events if e.get("dur_min") is not None)

    if p.aggregation == "total":
        if events:
            r.add_grounded("total_fault_minutes", total, "min")
        r.add_grounded("fault_count", len(events), "count")
        for e in events:
            r.add_grounded(
                "event index", int(e["event_id"]), "id", f"event:{e['event_id']}"
            )
            if e.get("dur_min") is not None:
                r.add_grounded(
                    f"event {e['event_id']} dur",
                    int(e["dur_min"]),
                    "min",
                    f"event:{e['event_id']}",
                )
    elif p.aggregation == "count":
        r.add_grounded("fault_count", len(events), "count")
        for e in events:
            r.add_grounded(
                "event index", int(e["event_id"]), "id", f"event:{e['event_id']}"
            )
    else:
        r.add_grounded("fault_count", len(events), "count")
        for e in events:
            r.add_grounded(
                "event index", int(e["event_id"]), "id", f"event:{e['event_id']}"
            )
            if e.get("dur_min") is not None:
                r.add_grounded(
                    f"event {e['event_id']} dur",
                    int(e["dur_min"]),
                    "min",
                    f"event:{e['event_id']}",
                )
        if events:
            r.add_grounded("total_fault_minutes", total, "min")
    r.citations = [f"event:{e['event_id']}" for e in events]
    # a count of 0 is a valid, conclusive answer ("no such faults")
    r.sufficiency = Sufficiency.CONCLUSIVE
    return r


def fdd_fault_explain(d: RouteDecision) -> RetrievalResult:
    p = d.params
    r = _base(d, Intent.FDD_FAULT_EXPLAIN)
    if not p.equipment_id:
        return _decline(r, "equipment not in this building")
    # The fault may sit on a named sibling (cross-equipment question), not the
    # primary mention — locate whichever unit actually bears the phrase-matched fault.
    fault_eid, events = _select_fault_equipment(d)
    if not events:
        # no matching fault firing → semantic fallback on guidance, mark insufficient
        docs = search.search(p.fault_phrase or d.question,
                             doc_types=["fault_guidance", "fault_context"], limit=5)
        r.retrieved_docs = docs
        r.source = Source.QDRANT if docs else Source.NONE
        r.top_score = docs[0].score if docs else None
        r.sufficiency = Sufficiency.INSUFFICIENT
        r.notes.append("no matching fault event in window")
        return r

    # Point the downstream pipeline (engine window-stat grounding, dis map,
    # correlator, sufficiency) at the unit that actually bears the fault.
    r.params["equipment_id"] = fault_eid
    r.params["equipment_name"] = _equipment_name(d, fault_eid)

    # fetch the pre-built fault_context doc(s) by EXACT fault_id, + window stats
    fault_ids = list(dict.fromkeys(e["fault_id"] for e in events))
    docs: list[RetrievedDoc] = []
    for fid in fault_ids:
        docs.extend(search.fault_context_by_id(fid))
    r.retrieved_docs = docs
    r.rds_rows = events
    r.source = Source.BOTH if docs else Source.RDS_SQL
    r.top_score = docs[0].score if docs else None

    # Root-cause signal: which point left normal range first in the fault window
    # (brief's primary signal). Run on the representative (first) event.
    ev0 = events[0]
    try:
        devs = first_deviation_order(fault_eid, ev0["start_time"], ev0["end_time"])
        top = [d for d in devs if d.deviated][:5]
        if top:
            r.params["correlation"] = [
                {"dis": d.dis, "first_ts": d.first_ts.isoformat(), "z": d.z} for d in top
            ]
            r.add_grounded(f"first_deviation:{top[0].dis}", top[0].z or 0.0, "z",
                           f"correlator@{top[0].first_ts:%H:%M}")
            r.notes.append(
                "first-deviation: " + ", ".join(f"{d.dis}@{d.first_ts:%H:%M}" for d in top[:3])
            )
    except Exception as exc:  # correlator is enrichment — never fail the path on it
        r.notes.append(f"correlator skipped: {exc}")

    for e in events:
        r.add_grounded(f"{e.get('short_fault_name') or e['fault_id']} dur",
                       int(e["dur_min"]), "min", f"event:{e['event_id']}")
    # Cross-equipment: ground the upstream unit's supply conditions over the window
    # so the LLM can assess whether it contributed (instead of declining).
    _add_cross_equipment_context(r, d, fault_eid, events)

    r.citations = [f"event:{e['event_id']}" for e in events] + [
        f"fault_context:{fid}" for fid in fault_ids
    ]
    r.sufficiency, _decline_reason = _fdd_sufficiency(
        d.question, fault_eid, events, bool(docs)
    )
    if r.sufficiency == Sufficiency.DECLINE and _decline_reason:
        r.notes.append(_decline_reason)  # becomes the decline message in generate()
    elif r.params.get("cross_equipment_question"):
        # An upstream/downstream causation question is inherently partial — the data
        # supports a hedged assessment, never a sole-cause verdict.
        r.sufficiency = Sufficiency.SUGGESTIVE
    return r


SENSOR_WINDOW_PAD = timedelta(hours=12)


def equipment_sensor_window(d: RouteDecision) -> RetrievalResult:
    """All points on the named unit over a padded window, plus the exact reading.

    Used as an FDD attachment when the user asks *why* a value occurred at a
    time. The window is ±12h around the named instant. Raw historian rows are
    not stuffed into the prompt (too many tokens); the LLM gets per-point
    min/max/mean/std/last. The UI plots every series (LTTB-downsampled) only
    after the user accepts the chart offer.
    """
    p = d.params
    r = _base(d, Intent.FDD_FAULT_EXPLAIN)
    r.path = Intent.FDD_FAULT_EXPLAIN
    if not p.equipment_id:
        return _decline(r, "equipment not in this building")

    if p.exact_ts:
        start, end = p.exact_ts - SENSOR_WINDOW_PAD, p.exact_ts + SENSOR_WINDOW_PAD
    elif p.start and p.end:
        start, end = p.start, p.end
    else:
        return _decline(r, "no timestamp or window for sensor context")

    topics = queries.topics_for_equipment(p.equipment_id)
    if not topics:
        return _decline(r, "no topics on equipment")

    topic_ids = [t["topic_id"] for t in topics]
    by_id = {t["topic_id"]: t for t in topics}
    rows = queries.window_summaries(topic_ids, start, end)
    if not rows:
        return _decline(r, "no data in sensor window")

    r.source = Source.RDS_SQL
    r.params["start"] = start.isoformat()
    r.params["end"] = end.isoformat()
    stats: list[dict] = []
    src = f"sensor_window:{p.equipment_id}"
    for m in rows:
        t = by_id.get(m["topic_id"], {})
        dis, unit = t.get("dis") or str(m["topic_id"]), t.get("unit")
        entry = {
            "topic_id": m["topic_id"],
            "dis": dis,
            "unit": unit,
            "n": m.get("n"),
            "min_value": m.get("min_value"),
            "max_value": m.get("max_value"),
            "mean_value": m.get("mean_value"),
            "std_value": m.get("std_value"),
            "last_value": m.get("last_value"),
        }
        stats.append(entry)
        for stat_key, label in (
            ("min_value", "min"),
            ("max_value", "max"),
            ("mean_value", "mean"),
            ("std_value", "std"),
            ("last_value", "last"),
        ):
            if m.get(stat_key) is not None:
                r.add_grounded(f"{dis}.{label}", float(m[stat_key]), unit, src)
        if m.get("max_value") is not None and m.get("min_value") is not None:
            r.add_grounded(
                f"{dis}.range",
                float(m["max_value"]) - float(m["min_value"]),
                unit,
                src,
            )

    r.params["sensor_window"] = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "topic_ids": topic_ids,
        "stats": stats,
    }
    r.citations = [f"topic:{tid}" for tid in topic_ids]

    if p.exact_ts and p.metric:
        rt = resolve_topic(p.equipment_id, p.metric)
        if rt:
            r.params["topic_id"] = rt.topic_id
            r.params["dis"] = rt.dis
            hit = queries.point_value_at(rt.topic_id, p.exact_ts)
            if hit:
                val = float(hit["value"])
                r.add_grounded(
                    f"{rt.dis} @ {p.exact_ts:%H:%M}",
                    val,
                    rt.unit,
                    f"topic:{rt.topic_id}",
                )

    r.sufficiency = Sufficiency.CONCLUSIVE
    r.notes.append(
        f"sensor window {start:%H:%M}–{end:%H:%M} UTC, {len(stats)} points"
    )
    return r


# ── helpers ──────────────────────────────────────────────────────────────────

def _fdd_sufficiency(
    question: str,
    equipment_id: int,
    events: list[dict],
    has_docs: bool,
) -> tuple[Sufficiency, str | None]:
    """Decide sufficiency for an FDD answer, returning (sufficiency, decline_reason).

    A fault exists in the BMS, but when the question asks about a quantity the BMS
    does not measure at all (refrigerant on a hydronic unit, occupant complaints) or
    for a synthesis the data can't support (a single root cause across distinct
    faults), the honest outcome is a hard DECLINE — not a hedged answer about the
    fault we *can* see. `reason` becomes the decline message.
    """
    q = question.lower()

    if re.search(r"complaint|occupant comfort|facilities management|\bfm\b", q):
        return Sufficiency.DECLINE, (
            "occupant comfort complaints are recorded in the facilities-management "
            "system, not the BMS — Building Diagnostics Assistant has no access to complaint data"
        )

    if re.search(r"refrigerant|dx circuit|direct expansion|freon", q):
        if not _equipment_has_topic_keywords(
            equipment_id, ("refrigerant", "dx", "freon")
        ):
            return Sufficiency.DECLINE, (
                "this equipment uses a chilled-water (hydronic) system; the BMS has "
                "no refrigerant pressure or circuit sensors to evaluate that cause"
            )

    if re.search(
        r"single (?:common )?root cause|common root cause (?:explaining|for all)"
        r"|one root cause (?:explaining|for)",
        q,
    ):
        if len({e["fault_id"] for e in events}) >= 2:
            return Sufficiency.DECLINE, (
                "the BMS data cannot isolate a single common root cause across "
                "these distinct fault types"
            )

    # Schedule/config causation (e.g. "why did the fan run outside hours") is
    # answerable from the BMS with a hedge — the status points confirm it.
    if re.search(r"\bwhy\b", q) and re.search(
        r"outside scheduled hours|outside (?:its )?schedule|scheduled hours"
        r"|cycling when unoccupied|when unoccupied",
        q,
    ):
        return Sufficiency.SUGGESTIVE, None

    return (Sufficiency.CONCLUSIVE if has_docs else Sufficiency.SUGGESTIVE), None


def _equipment_has_topic_keywords(
    equipment_id: int, keywords: tuple[str, ...]
) -> bool:
    for t in queries.topics_for_equipment(equipment_id):
        dis = str(t.get("dis", "")).lower()
        if any(kw in dis for kw in keywords):
            return True
    return False


# Generic words that appear in fault phrases but never in a function_name, so they
# must not be required tokens when matching ("airflow fault" → match on "airflow").
_PHRASE_STOP = {"fault", "faults", "event", "events"}


def _phrase_tokens(fault_phrase: str | None) -> list[str]:
    if not fault_phrase:
        return []
    return [
        t for t in re.findall(r"[a-z]+", fault_phrase.lower())
        if len(t) > 2 and t not in _PHRASE_STOP
    ]


def _matching_events(
    d: RouteDecision,
    equipment_id: int | None = None,
    *,
    strict: bool = False,
) -> list[dict]:
    """Fault events for an equipment/window, filtered by the fault phrase when one
    was extracted (token overlap against function_name/short_fault_name).

    `equipment_id` overrides the primary (used to probe a mentioned sibling for a
    cross-equipment question). `strict=True` returns [] when a phrase is given but
    nothing matches — used to pick which named unit actually bears the fault; the
    default relaxes to all events so a loose phrase never drops to empty.
    """
    p = d.params
    eid = equipment_id if equipment_id is not None else p.equipment_id
    # Interval-overlap when a window is given: a fault that began before the window
    # but was active during it still matches (fault_events_for filters start_time IN
    # the window and misses those — one cause of the T2-XE false declines).
    if p.start and p.end:
        events = queries.fault_events_overlapping(eid, p.start, p.end)
    else:
        events = queries.fault_events_for(eid, p.start, p.end)
    tokens = _phrase_tokens(p.fault_phrase)
    if not tokens:
        return events
    filtered = [
        e for e in events
        if all(
            t in f"{e.get('function_name') or ''} {e.get('short_fault_name') or ''}".lower()
            for t in tokens
        )
    ]
    if strict:
        return filtered
    return filtered or events  # don't drop to empty on a loose phrase


def _select_fault_equipment(d: RouteDecision) -> tuple[int, list[dict]]:
    """Pick which named equipment actually bears the fault, returning (id, events).

    A question can name an upstream unit (AHU) whose role is only context while the
    fault sits on a downstream unit (VAV). Prefer the mentioned unit whose fault
    phrase-matches (strict); fall back to the primary's overlapping events (the
    single-equipment behaviour) when no named unit has a phrase-matched fault.
    """
    p = d.params
    candidates = [p.equipment_id] + [
        m["id"] for m in p.extra.get("equipment_mentions", [])
        if m["id"] != p.equipment_id
    ]
    for eid in candidates:
        ev = _matching_events(d, eid, strict=True)
        if ev:
            return eid, ev
    return p.equipment_id, _matching_events(d, p.equipment_id)


def _equipment_name(d: RouteDecision, eid: int) -> str | None:
    if eid == d.params.equipment_id:
        return d.params.equipment_name
    for m in d.params.extra.get("equipment_mentions", []):
        if m["id"] == eid:
            return m["name"]
    return d.params.equipment_name


# Supply-side concepts pulled for an upstream unit named in a cross-equipment
# question — the conditions it feeds downstream (temp, duct pressure, cooling).
_UPSTREAM_CONCEPTS = ("supply_air_temp", "pressure", "chw_valve")


def _add_cross_equipment_context(
    r: RetrievalResult, d: RouteDecision, fault_eid: int, events: list[dict]
) -> None:
    """Ground the OTHER named unit's supply-side conditions over each fault-event
    window, so an upstream-vs-downstream question ("could AHU_1-0 supply have caused
    the VAV_1-1 fault?") can be reasoned about instead of declined. Populates
    `params['cross_equipment']` (rendered in the prompt) and grounds each value."""
    mentions = d.params.extra.get("equipment_mentions") or []
    upstream = [m for m in mentions if m["id"] != fault_eid]
    if not upstream:
        return
    ctx: list[dict] = []
    for m in upstream:
        targets: dict[int, tuple[str, str]] = {}  # topic_id -> (dis, unit)
        for concept in _UPSTREAM_CONCEPTS:
            rt = resolve_topic(m["id"], concept)
            if not rt:
                continue
            targets[rt.topic_id] = (rt.dis, rt.unit or "")
            if rt.setpoint_topic_id:
                targets[rt.setpoint_topic_id] = (rt.setpoint_dis, rt.unit or "")
        if not targets:
            continue
        for e in events:
            rows = queries.window_summaries(list(targets), e["start_time"], e["end_time"])
            for row in rows:
                if row.get("mean_value") is None:
                    continue
                dis, unit = targets[row["topic_id"]]
                src = f"topic:{row['topic_id']}@event{e['event_id']}"
                entry = {"equipment": m["name"], "event_id": e["event_id"],
                         "dis": dis, "unit": unit}
                for key, label in (("min_value", "min"), ("max_value", "max"),
                                   ("mean_value", "mean"), ("std_value", "std")):
                    if row.get(key) is not None:
                        entry[key] = float(row[key])
                        r.add_grounded(f"{dis}.{label}@e{e['event_id']}",
                                       float(row[key]), unit, src)
                ctx.append(entry)
    if ctx:
        r.params["cross_equipment"] = ctx
        r.params["cross_equipment_question"] = True
        names = ", ".join(sorted({c["equipment"] for c in ctx}))
        r.notes.append(f"cross-equipment context added for {names}")


def _extract_threshold(question: str) -> float | None:
    m = re.search(r"(?:above|below|over|under|exceed[s]?)\s+(\d+(?:\.\d+)?)", question.lower())
    return float(m.group(1)) if m else None


def _finish_semantic(r: RetrievalResult, docs: list[RetrievedDoc]) -> RetrievalResult:
    r.retrieved_docs = docs
    r.source = Source.QDRANT if docs else Source.NONE
    if not docs:
        r.sufficiency = Sufficiency.DECLINE
        return r
    r.top_score = docs[0].score
    if len(docs) > 1:
        r.score_margin = round(docs[0].score - docs[1].score, 4)
    r.citations = [f"{d.doc_type}:{d.point_id}" for d in docs]
    r.sufficiency = (
        Sufficiency.CONCLUSIVE if docs[0].score >= _decline_score() else Sufficiency.DECLINE
    )
    return r


def _decline(r: RetrievalResult, reason: str) -> RetrievalResult:
    r.sufficiency = Sufficiency.DECLINE
    r.source = Source.NONE
    r.notes.append(reason)
    return r
