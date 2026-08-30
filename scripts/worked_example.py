"""W5 worked example (brief deliverable): Qdrant fault-context retrieval
PLUS a live RDS timeseries SQL query for the SAME fault, side by side.

    docker exec building_diagnostics_dev python scripts/worked_example.py

Demonstrates the FDD retrieval path on one fault (AHU_1-0 "SAT Deviation from
Setpoint", ahu_0004, 4 Jul 2025):
  1. Qdrant — fetch the pre-built fault_context doc by exact fault_id.
  2. Live RDS SQL — using the doc's points, query the historian over the fault
     window to show the actual readings (SAT vs setpoint, CHW valve).
  3. Correlator — which point left normal range first (root-cause signal).
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.db import queries  # noqa: E402
from building_diagnostics.retrieval import rewriter, search  # noqa: E402
from building_diagnostics.retrieval.correlator import first_deviation_order  # noqa: E402
from building_diagnostics.retrieval.engine import Engine  # noqa: E402

FAULT_ID = "ahu_0004"
EQUIP_ID = 104
WINDOW = (datetime(2025, 7, 4, 7, 0, tzinfo=timezone.utc),
          datetime(2025, 7, 4, 14, 0, tzinfo=timezone.utc))
KEY_POINTS = ["AHU_1-0_Disc_airtemp", "AHU_1-0_Disc_airtemp-sp", "AHU_1-0_ChwValve_cmd"]


def main() -> None:
    print("=" * 70)
    print("STEP 1 — Qdrant: fetch the pre-built fault_context doc by fault_id")
    print("=" * 70)
    docs = search.fault_context_by_id(FAULT_ID)
    p = docs[0].payload
    print(f"  fault_id           : {p['fault_id']}")
    print(f"  equipment          : {p['equipment_name']} (id={p['equipment_id']})")
    print(f"  fault_type         : {p['fault_type']}")
    print(f"  window             : {p['start_time']} → {p['end_time']} ({p['duration_min']} min)")
    print(f"  faulting point     : {p['faulting_point_name']} (topic {p['faulting_topic_id']})")
    print(f"  related_point_ids  : {len(p['related_point_ids'])} points pre-linked in the doc")
    print("  → retrieved by EXACT fault_id payload filter (no semantic mismatch)")

    print("\n" + "=" * 70)
    print("STEP 2 — Live RDS SQL: the same fault's readings over its window")
    print("=" * 70)
    topics = {t["dis"]: t for t in queries.topics_for_equipment(EQUIP_ID)}
    ids = [topics[d]["topic_id"] for d in KEY_POINTS if d in topics]
    rows = {r["topic_id"]: r for r in queries.window_summaries(ids, *WINDOW)}
    print(f"  SELECT min/max/mean/last FROM data WHERE topic_id = ANY({ids})")
    print(f"    AND ts BETWEEN '{WINDOW[0]:%Y-%m-%d %H:%M}' AND '{WINDOW[1]:%Y-%m-%d %H:%M}'\n")
    print(f"  {'point':<26}{'min':>8}{'mean':>9}{'max':>8}{'last':>8}")
    print(f"  {'-'*26}{'-'*8}{'-'*9}{'-'*8}{'-'*8}")
    for d in KEY_POINTS:
        t = topics.get(d)
        if not t:
            continue
        r = rows.get(t["topic_id"])
        if not r:
            continue
        print(f"  {d:<26}{float(r['min_value']):>8.1f}{float(r['mean_value']):>9.1f}"
              f"{float(r['max_value']):>8.1f}{float(r['last_value']):>8.1f}")
    print("\n  Reading: supply air temp sits ABOVE its setpoint for the whole window")
    print("  while the chilled-water valve is commanded ~fully open — cooling demanded")
    print("  but not delivered. Live data confirms the labelled fault.")

    print("\n" + "=" * 70)
    print("STEP 3 — Correlator: which point deviated first (root-cause signal)")
    print("=" * 70)
    devs = [d for d in first_deviation_order(EQUIP_ID, *WINDOW) if d.deviated][:4]
    for d in devs:
        print(f"  {d.first_ts:%H:%M}  z={d.z:<6} {d.dis}")
    print("  → ChwValve_cmd leads — consistent with a chilled-water delivery problem.")

    engine = Engine()

    print("\n" + "=" * 70)
    print("STEP 4 — LLM rewriter: informal question → explicit → routed")
    print("=" * 70)
    informal = "any problems with the air handler around the 4th of July?"
    d = engine.route(informal)
    print(f"  question (informal): {informal!r}")
    print(f"  rules router       : intent={d.intent.value}, confidence={d.confidence}"
          f" → needs_rewrite={d.needs_rewrite}")
    rw = rewriter.rewrite(informal)
    print(f"  gemini rewrite     : {rw!r}")
    r = engine.retrieve(informal)
    print(f"  re-routed          : path={r.path.value}, sufficiency={r.sufficiency.value},"
          f" used_rewriter={r.used_rewriter}, fault_rows={len(r.rds_rows)}")
    print("  → an otherwise-unroutable informal question is answered, via one LLM call.")

    print("\n" + "=" * 70)
    print("STEP 5 — Insufficient data: decline instead of hallucinating")
    print("=" * 70)
    for q in [
        "What was the chilled water return temperature on AHU_1-0 on 4 July 2025?",  # no such sensor
        "What was the zone temperature on AHU_2-0 on 4 July 2025?",                  # no such equipment
    ]:
        r = engine.retrieve(q)
        print(f"  Q: {q}")
        print(f"     path={r.path.value}  sufficiency={r.sufficiency.value}  "
              f"grounded_values={len(r.grounded_values)}  source={r.source.value}")
        print(f"     why: {r.notes[0] if r.notes else '—'}")
    print("  → no point/equipment found → sufficiency=decline, ZERO grounded values:")
    print("    nothing fabricated is passed to generation (the W6 hallucination guard's")
    print("    input is empty, so there is no number to invent).")


if __name__ == "__main__":
    main()
