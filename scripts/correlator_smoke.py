"""Run the multi-point correlator over each fault event and print the
first-deviation ordering — the brief's primary root-cause signal.

    docker exec building_diagnostics_dev python scripts/correlator_smoke.py

For every fault event on our equipment, show which points left their normal
range first inside the fault window (baseline = the prior 2h, z>2.5).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.db import queries  # noqa: E402
from building_diagnostics.retrieval.correlator import first_deviation_order  # noqa: E402

EQUIP = {"AHU_1-0": 104, "VAV_1-1": 105}


def main() -> None:
    for name, eid in EQUIP.items():
        events = queries.fault_events_for(eid)
        print(f"\n===== {name} ({len(events)} events) =====", flush=True)
        seen = set()
        for ev in events:
            key = (ev["fault_id"], ev["start_time"].date())
            if key in seen:
                continue  # one representative per fault-type per day
            seen.add(key)
            devs = first_deviation_order(eid, ev["start_time"], ev["end_time"])
            top = [d for d in devs if d.deviated][:4]
            order = ", ".join(f"{d.dis.split('_',2)[-1]}@{d.first_ts:%H:%M}(z{d.z})" for d in top)
            print(f"  {ev['start_time']:%m-%d %H:%M} {ev['short_fault_name'][:26]:<26} "
                  f"→ {order or '(no point exceeded z=2.5)'}", flush=True)


if __name__ == "__main__":
    main()
