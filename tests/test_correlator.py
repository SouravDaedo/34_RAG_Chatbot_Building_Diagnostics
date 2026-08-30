"""Multi-point correlator (retrieval/correlator.py) — verification-phase tests.

Pure logic — no DB. `queries.readings_in_window` is monkeypatched with synthetic
series so the first-deviation ordering (the brief's primary root-cause signal)
is verified hermetically:

  * the point that leaves its baseline band first ranks first;
  * later deviators follow in temporal order;
  * points that never deviate sort last with `deviated == False`;
  * points with too little pre-fault baseline are excluded entirely.

    uv run --with pytest python -m pytest tests/test_correlator.py -q
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.db import queries  # noqa: E402
from building_diagnostics.retrieval.correlator import first_deviation_order  # noqa: E402

T0 = datetime(2025, 7, 2, 8, 0)          # fault start
T1 = T0 + timedelta(minutes=30)          # fault end


def _series(topic_id, baseline_vals, window_vals):
    """Rows for one topic: baseline at 1-min steps before T0, window after."""
    rows = []
    for i, v in enumerate(baseline_vals):
        rows.append({"topic_id": topic_id,
                     "ts": T0 - timedelta(minutes=len(baseline_vals) - i),
                     "value": v})
    for i, v in enumerate(window_vals):
        rows.append({"topic_id": topic_id,
                     "ts": T0 + timedelta(minutes=i),
                     "value": v})
    return rows


def _fake_readings(monkeypatch, rows):
    monkeypatch.setattr(queries, "readings_in_window", lambda ids, s, e: rows)
    # topic inventory derived from the synthetic rows (no DB)
    tids = sorted({r["topic_id"] for r in rows})
    monkeypatch.setattr(
        queries, "topics_for_equipment",
        lambda eid: [{"topic_id": t, "dis": f"topic-{t}"} for t in tids],
    )


# Baselines need nonzero spread — pstdev of identical values is 0 and the
# correlator (correctly) cannot judge a z-score against zero variance.
_STABLE_70 = [70.0, 70.2] * 5    # mean 70.1, small std
_STABLE_50 = [50.0, 50.4] * 5


def test_first_deviator_ranks_first(monkeypatch):
    rows = (
        # SAT: jumps at T0+2min
        _series(1, _STABLE_70, [70.1, 70.0, 95.0, 96.0, 95.5])
        # valve: jumps later, at T0+4min
        + _series(2, _STABLE_50, [50.1, 50.2, 50.3, 50.0, 99.0])
        # OAT: never deviates
        + _series(3, _STABLE_70, [70.0, 70.1, 70.2, 70.1, 70.0])
    )
    _fake_readings(monkeypatch, rows)
    devs = first_deviation_order(104, T0, T1)

    assert [d.topic_id for d in devs] == [1, 2, 3]
    assert devs[0].deviated and devs[1].deviated
    assert devs[0].first_ts == T0 + timedelta(minutes=2)
    assert devs[1].first_ts == T0 + timedelta(minutes=4)
    assert not devs[2].deviated
    assert devs[2].first_ts is None and devs[2].z is None


def test_insufficient_baseline_is_excluded(monkeypatch):
    rows = (
        _series(1, _STABLE_70, [70.0, 95.0])
        + _series(9, [70.0, 70.2, 70.1], [95.0])   # only 3 baseline points (< 5)
    )
    _fake_readings(monkeypatch, rows)
    devs = first_deviation_order(104, T0, T1)
    assert [d.topic_id for d in devs] == [1]


def test_tie_broken_by_magnitude(monkeypatch):
    # Both deviate at the same first timestamp; the bigger z must rank first.
    rows = (
        _series(1, _STABLE_70, [72.0])    # modest deviation at T0
        + _series(2, _STABLE_70, [99.0])  # huge deviation at T0
    )
    _fake_readings(monkeypatch, rows)
    devs = first_deviation_order(104, T0, T1)
    assert [d.topic_id for d in devs] == [2, 1]
    assert devs[0].z > devs[1].z


def test_baseline_stats_reported(monkeypatch):
    _fake_readings(monkeypatch, _series(1, _STABLE_70, [95.0]))
    devs = first_deviation_order(104, T0, T1)
    assert devs[0].baseline_mean == 70.1
    assert devs[0].baseline_std > 0


def test_explicit_topic_ids_skip_equipment_lookup(monkeypatch):
    # With topic_ids given, queries.topics_for_equipment must NOT be called.
    def _boom(_eid):
        raise AssertionError("topics_for_equipment should not be called")

    monkeypatch.setattr(queries, "topics_for_equipment", _boom)
    _fake_readings(monkeypatch, _series(7, _STABLE_50, [99.0]))
    devs = first_deviation_order(
        104, T0, T1, topic_ids=[7], dis_by_id={7: "AHU_1-0_ChwValve_cmd"}
    )
    assert devs[0].dis == "AHU_1-0_ChwValve_cmd"
