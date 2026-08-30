"""Multi-point correlator — which point left its normal range FIRST.

The brief calls the temporal ordering of deviations "the primary root cause
signal": in a fault window, the point that deviates earliest is the most likely
driver, and the ones that follow are downstream effects.

Method:
  * baseline = the pre-fault pad (default 2h before the fault start): per-point
    mean/std from steady-state.
  * deviation = the first timestamp inside the fault window where
    |value − mean| > z·std (default z = 2.5).
  * order ascending by first-deviation timestamp; tie-break by magnitude (z) desc.
    Points that never deviate sort last (they were stable through the fault).

Pure stdlib statistics; one bucketed timeseries query. Setpoint-aware refinement
(use a `-sp` sibling as the baseline where present) is a future enhancement; the
z-score-vs-baseline form is the decided default.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from building_diagnostics import obs
from building_diagnostics.db import queries

_MIN_BASELINE_POINTS = 5


@dataclass
class Deviation:
    topic_id: int
    dis: str
    first_ts: datetime | None        # None → never deviated in the window
    z: float | None                  # magnitude (in std devs) at first deviation
    baseline_mean: float
    baseline_std: float

    @property
    def deviated(self) -> bool:
        return self.first_ts is not None


@obs.timed("correlator")
def first_deviation_order(
    equipment_id: int,
    fault_start: datetime,
    fault_end: datetime,
    *,
    topic_ids: list[int] | None = None,
    dis_by_id: dict[int, str] | None = None,
    baseline_hours: float = 2.0,
    z_thresh: float = 2.5,
) -> list[Deviation]:
    """Return per-point deviations ordered by who left normal range first.

    If `topic_ids` is omitted, all of the equipment's points are analysed.
    """
    if topic_ids is None:
        topics = queries.topics_for_equipment(equipment_id)
        topic_ids = [t["topic_id"] for t in topics]
        dis_by_id = {t["topic_id"]: t["dis"] for t in topics}
    dis_by_id = dis_by_id or {}

    baseline_start = fault_start - timedelta(hours=baseline_hours)
    rows = queries.readings_in_window(topic_ids, baseline_start, fault_end)

    series: dict[int, list[tuple[datetime, float]]] = defaultdict(list)
    for r in rows:
        series[r["topic_id"]].append((r["ts"], float(r["value"])))

    devs: list[Deviation] = []
    for tid, points in series.items():
        baseline = [v for ts, v in points if ts < fault_start]
        if len(baseline) < _MIN_BASELINE_POINTS:
            continue  # not enough steady-state to judge a deviation
        mean = statistics.fmean(baseline)
        std = statistics.pstdev(baseline)

        first_ts: datetime | None = None
        first_z: float | None = None
        if std > 0:
            for ts, v in points:
                if ts < fault_start:
                    continue
                z = abs(v - mean) / std
                if z > z_thresh:
                    first_ts, first_z = ts, round(z, 1)
                    break

        devs.append(
            Deviation(tid, dis_by_id.get(tid, str(tid)), first_ts, first_z,
                      round(mean, 2), round(std, 2))
        )

    # deviating points first (earliest ts, then biggest magnitude); stable ones last
    devs.sort(key=lambda d: (d.first_ts is None, d.first_ts or fault_end, -(d.z or 0.0)))
    return devs
