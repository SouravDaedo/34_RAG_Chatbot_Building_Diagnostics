"""Dependency-free unit checks for the rules-first router (no DB, no Qdrant).

    uv run python scripts/route_unit_check.py        # or via docker backend

Injects a fixed equipment vocabulary so the router needs no database — this both
makes the checks hermetic and demonstrates the `Router(equipment=...)` injection
seam used for testing. Exits non-zero on any failure.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.retrieval.router import Router  # noqa: E402

# fake vocab — no DB needed
EQUIP = {"ahu_1-0": 104, "vav_1-1": 105, "vav_1-2": 106, "vav_1-3": 107}
FLOORS = {"ahu_1-0": "1", "vav_1-1": "1", "vav_1-2": "1", "vav_1-3": "1"}

# (question, expected_intent, {param: expected_value})  — params optional
CASES = [
    ("What was the outside air temperature at AHU_1-0 at 09:28 UTC on 6 July 2025?",
     "point_value", {"equipment_id": 104, "metric": "outside_air_temp"}),
    ("What was the average discharge air temperature on AHU_1-0 from 1 to 7 July 2025?",
     "stats", {"aggregation": "avg", "metric": "supply_air_temp"}),
    ("How many fault events were logged for AHU_1-0 in July 2025?",
     "fault_lookup", {"equipment_id": 104}),
    ("What was the total fault duration in minutes for VAV_1-1 across all fault types in July 2025?",
     "fault_lookup", {"equipment_id": 105}),
    ("What is the most likely root cause of the SAT Hunting faults on AHU_1-0 on 2 July 2025?",
     "fdd_fault_explain", {"fault_phrase": "sat hunting"}),
    ("What should a technician check first to address the zone temperature fault on VAV_1-1?",
     "fdd_fault_explain", {"equipment_id": 105}),
    ("How many one-minute readings had VAV_1-1's zone temperature above 75 during July 2025?",
     "setpoint_compliance", {"metric": "zone_temp"}),
    ("Plot the discharge air temperature on AHU_1-0 from 1 to 7 July 2025.",
     "point_value", {"wants_chart": True}),
    # equipment name with interchangeable separators must still match
    ("zone temperature on ahu-1-0", "point_value", {"equipment_id": 104}),
]


def main() -> int:
    router = Router(equipment=EQUIP, floors=FLOORS)
    failures = 0
    for question, exp_intent, exp_params in CASES:
        d = router.route(question)
        problems = []
        if d.intent.value != exp_intent:
            problems.append(f"intent={d.intent.value} (want {exp_intent})")
        for k, v in exp_params.items():
            got = getattr(d.params, k)
            if got != v:
                problems.append(f"{k}={got!r} (want {v!r})")
        status = "FAIL" if problems else "ok"
        if problems:
            failures += 1
        print(f"[{status}] {question[:62]:<62} → {d.intent.value} "
              f"(c={d.confidence})  {'; '.join(problems)}")
    print(f"\n{len(CASES) - failures}/{len(CASES)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
