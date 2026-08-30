"""Generate the EXPANDED Tier-1 eval set (self-labelled) + a negatives bank.

    docker exec building_diagnostics_dev python scripts/gen_eval_tier1.py

Tier-1 questions are self-labelling: the SQL result IS the ground truth, so we can
scale by enumeration instead of by hand —
  (equipment × point × timestamp)            → point_value
  (equipment × point × day × aggregation)    → stats
  (equipment × {count, duration})            → fault_count
plus a curated NEGATIVES bank (absent equipment / absent point / out-of-snapshot)
whose correct answer is "I don't know" — the calibration set for the decline
threshold.

Writes `evaluation/expanded_tier1.json`. This is DISTINCT from the core curated set
`evaluation/dev_questions.json` (40 hand-written, incl. all Tier-2): the expanded
set is auto-generated, larger, and used for routing/decline statistics — reference
it separately, do not conflate the two. IDs are prefixed `GEN-*` / `NEG-*`.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.db import queries  # noqa: E402
from building_diagnostics.retrieval.topics import resolve_topic  # noqa: E402

_NUMERIC = r"value_string ~ '^-?[0-9]+(\.[0-9]+)?$'"

# (concept, readable label, decimals) — engine-resolvable metric concepts.
CONCEPTS = [
    ("supply_air_temp", "discharge air temperature", 1),
    ("zone_temp", "zone temperature", 1),
    ("outside_air_temp", "outside air temperature", 1),
    ("mixed_air_temp", "mixed air temperature", 1),
    ("chw_valve", "chilled water valve command", 1),
    ("hw_valve", "hot water valve command", 1),
    ("damper", "damper position", 1),
    ("airflow", "airflow", 0),
    ("pressure", "discharge air pressure", 3),
    ("co2", "CO2 concentration", 0),
]
PV_TIMES = ["2025-07-08 12:00", "2025-07-16 09:00", "2025-07-20 14:00"]
STAT_DAYS = ["2025-07-08", "2025-07-16"]
AGGS = [("avg", "average", "mean_value"), ("min", "minimum", "min_value"),
        ("max", "maximum", "max_value")]
JULY = (datetime(2025, 7, 1, tzinfo=timezone.utc), datetime(2025, 7, 31, 23, 59, tzinfo=timezone.utc))


def _utc(s: str) -> datetime:
    fmt = "%Y-%m-%d %H:%M" if " " in s else "%Y-%m-%d"
    return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)


def _equipment() -> list[dict]:
    return [e for e in queries.all_equipment()
            if e["name"].startswith(("AHU_", "VAV_"))]


def _pv_sql(topic_id: int, lo: str, hi: str, near: str, dec: int) -> str:
    return (f"SELECT ROUND(value_string::numeric, {dec}) AS val FROM data "
            f"WHERE topic_id={topic_id} AND ts BETWEEN '{lo}+00' AND '{hi}+00' "
            f"AND {_NUMERIC} ORDER BY abs(extract(epoch FROM (ts - '{near}+00'))) LIMIT 1")


def _stat_sql(topic_id: int, day: str, agg: str, dec: int) -> str:
    fn = {"avg": "round(avg", "min": "min", "max": "max"}[agg]
    expr = f"round(avg(value_string::numeric), {dec})" if agg == "avg" else f"{agg}(value_string::numeric)"
    return (f"SELECT {expr} AS val FROM data WHERE topic_id={topic_id} "
            f"AND ts BETWEEN '{day} 00:00+00' AND '{day} 23:59+00' AND {_NUMERIC}")


def generate() -> list[dict]:
    out: list[dict] = []
    n = 0
    for e in _equipment():
        eid, name = e["equipment_id"], e["name"]
        for concept, label, dec in CONCEPTS:
            rt = resolve_topic(eid, concept)
            if not rt:
                continue
            # point_value
            for ts in PV_TIMES:
                dt = _utc(ts)
                row = queries.point_value_at(rt.topic_id, dt)
                if not row:
                    continue
                n += 1
                val = round(float(row["value"]), dec)
                lo, hi = ts.replace(ts[-5:], ts[-5:]), ts  # cosmetic; window from path
                out.append({
                    "id": f"GEN-PV-{n:03d}", "tier": 1, "category": "point_value",
                    "situation": "conclusive", "type": "point_value",
                    "question": f"What was the {label} on {name} at {ts[-5:]} UTC on {dt:%-d %B %Y}?",
                    "ground_truth": str(val), "sql_expected": str(val),
                    "sql_tolerance": max(0.5, abs(val) * 0.02),
                    "sql_query": _pv_sql(rt.topic_id, f"{ts}:00", f"{ts}:00", f"{ts}:00", dec),
                    "generated": True, "source": "gen_eval_tier1",
                })
            # stats
            for day in STAT_DAYS:
                ws = queries.window_summaries([rt.topic_id], _utc(f"{day} 00:00"), _utc(f"{day} 23:59"))
                if not ws or not ws[0].get("n"):
                    continue
                for agg, word, col in AGGS:
                    if ws[0].get(col) is None:
                        continue
                    n += 1
                    val = round(float(ws[0][col]), dec)
                    out.append({
                        "id": f"GEN-ST-{n:03d}", "tier": 1, "category": "stats",
                        "situation": "conclusive", "type": "stats",
                        "question": f"What was the {word} {label} on {name} on {_utc(day):%-d %B %Y}?",
                        "ground_truth": str(val), "sql_expected": str(val),
                        "sql_tolerance": max(0.5, abs(val) * 0.02),
                        "sql_query": _stat_sql(rt.topic_id, day, agg, dec),
                        "generated": True, "source": "gen_eval_tier1",
                    })
        # fault counts/durations
        events = queries.fault_events_for(eid, *JULY)
        n += 1
        out.append({
            "id": f"GEN-FC-{n:03d}", "tier": 1, "category": "fault_count",
            "situation": "conclusive", "type": "fault_count",
            "question": f"How many fault events were logged for {name} in July 2025?",
            "ground_truth": str(len(events)), "sql_expected": str(len(events)), "sql_tolerance": 0,
            "sql_query": f"SELECT COUNT(*) AS val FROM fault_event WHERE equipment_id={eid} "
                         f"AND start_time >= '2025-07-01+00' AND start_time < '2025-08-01+00'",
            "generated": True, "source": "gen_eval_tier1",
        })
        if events:
            total = sum(int(x["dur_min"]) for x in events)
            n += 1
            out.append({
                "id": f"GEN-FC-{n:03d}", "tier": 1, "category": "fault_count",
                "situation": "conclusive", "type": "fault_count",
                "question": f"What was the total fault duration in minutes for {name} across all fault types in July 2025?",
                "ground_truth": str(total), "sql_expected": str(total), "sql_tolerance": 1,
                "sql_query": f"SELECT round(SUM(EXTRACT(EPOCH FROM (end_time-start_time))/60)) AS val "
                             f"FROM fault_event WHERE equipment_id={eid} "
                             f"AND start_time >= '2025-07-01+00' AND start_time < '2025-08-01+00'",
                "generated": True, "source": "gen_eval_tier1",
            })
    return out


def negatives() -> list[dict]:
    """Should-decline cases — the decline-threshold calibration set."""
    cases = [
        # (question, sql_query proving absence)
        ("What was the zone temperature on AHU_2-0 on 10 July 2025?",
         "SELECT COUNT(*) AS val FROM equipment_details WHERE name='AHU_2-0'"),
        ("What was the discharge air temperature on VAV_2-1 on 10 July 2025?",
         "SELECT COUNT(*) AS val FROM equipment_details WHERE name='VAV_2-1'"),
        ("What was the zone temperature on Floor 3 on 10 July 2025?",
         "SELECT COUNT(*) AS val FROM equipment_details WHERE \"floorRef\"='3'"),
        ("What was the refrigerant pressure on AHU_1-0 on 10 July 2025?",
         "SELECT COUNT(*) AS val FROM topics WHERE equipment_id=104 AND lower(dis) LIKE '%refrig%'"),
        ("What was the chilled water return temperature on AHU_1-0 on 10 July 2025?",
         "SELECT COUNT(*) AS val FROM topics WHERE equipment_id=104 AND lower(dis) LIKE '%chw%return%'"),
        ("What was the CO2 concentration on AHU_1-0 on 10 July 2025?",
         "SELECT COUNT(*) AS val FROM topics WHERE equipment_id=104 AND lower(dis) LIKE '%ppm%'"),
        ("What was the duct static pressure on VAV_1-1 on 10 July 2025?",
         "SELECT COUNT(*) AS val FROM topics WHERE equipment_id=105 AND lower(dis) LIKE '%pressure%'"),
        ("What was the outside air temperature on VAV_1-1 on 10 July 2025?",
         "SELECT COUNT(*) AS val FROM topics WHERE equipment_id=105 AND lower(dis) LIKE '%oa_airtemp%'"),
        ("What was the discharge air temperature on AHU_1-0 on 5 August 2025?",
         "SELECT COUNT(*) AS val FROM data WHERE topic_id=106543 AND ts BETWEEN '2025-08-05+00' AND '2025-08-06+00'"),
        ("What was the zone temperature on VAV_1-1 on 1 January 2025?",
         "SELECT COUNT(*) AS val FROM data WHERE topic_id=106558 AND ts BETWEEN '2025-01-01+00' AND '2025-01-02+00'"),
    ]
    out = []
    for i, (q, sql) in enumerate(cases, 1):
        out.append({
            "id": f"NEG-{i:03d}", "tier": 1, "category": "i_dont_know",
            "situation": "insufficient", "type": "i_dont_know",
            "question": q,
            "ground_truth": "Building Diagnostics Assistant must decline — this entity/point/time is not in the data",
            "sql_expected": "0", "sql_query": sql,
            "generated": True, "source": "gen_eval_tier1",
        })
    return out


def main() -> None:
    gen = generate()
    neg = negatives()
    questions = gen + neg
    doc = {
        "description": (
            "EXPANDED Tier-1 eval set — AUTO-GENERATED, self-labelled (SQL result = "
            "ground truth). SEPARATE from the core curated set evaluation/"
            "dev_questions.json (40 hand-written, incl. all Tier-2). Used for "
            "routing/decline statistics and threshold calibration; reference "
            "independently of the core set. IDs: GEN-* (positive), NEG-* (should-decline)."
        ),
        "schema_version": "expanded-1",
        "is_expanded_set": True,
        "core_set": "evaluation/dev_questions.json",
        "counts": {"generated": len(gen), "negatives": len(neg), "total": len(questions)},
        "questions": questions,
    }
    path = Path(__file__).resolve().parents[1] / "evaluation" / "expanded_tier1.json"
    path.write_text(json.dumps(doc, indent=2))
    print(f"wrote {path}  —  {len(gen)} generated + {len(neg)} negatives = {len(questions)} total")


if __name__ == "__main__":
    main()
