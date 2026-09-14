"""Chart builder (charts/builder.py) — verification-phase tests.

Pure logic — no DB. `builder.queries` and `builder.resolve_topic` are
monkeypatched so the chart JSON contract the frontend renders is verified
hermetically: series content and units, fault-window clipping, setpoint
overlays, step-vs-multiline typing, gating, and the LTTB downsampling cap.

    uv run --with pytest python -m pytest tests/test_chart_builder.py -q
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.charts import builder  # noqa: E402
from building_diagnostics.retrieval.result import Intent, RetrievalResult, Sufficiency  # noqa: E402
from building_diagnostics.retrieval.topics import ResolvedTopic  # noqa: E402

UTC = timezone.utc
START = datetime(2025, 7, 1, tzinfo=UTC)
END = datetime(2025, 7, 2, tzinfo=UTC)


def _result(question="Plot the supply air temp on AHU_1-0 from 1 to 2 July 2025.",
            path=Intent.POINT_VALUE, wants_chart=True):
    return RetrievalResult(
        question=question,
        path=path,
        params={
            "equipment_id": 104,
            "wants_chart": wants_chart,
            "start": START.isoformat(),
            "end": END.isoformat(),
            "metric": "supply_air_temp",
        },
        sufficiency=Sufficiency.CONCLUSIVE,
    )


def _readings(topic_id, n=10, base=70.0):
    return [
        {"topic_id": topic_id, "ts": START + timedelta(minutes=5 * i),
         "value": base + 0.1 * i}
        for i in range(n)
    ]


def _wire(monkeypatch, *, readings, events=None, sp_summaries=None,
          topics=None):
    monkeypatch.setattr(builder.queries, "readings_in_window",
                        lambda ids, s, e: [r for r in readings if r["topic_id"] in ids])
    monkeypatch.setattr(builder.queries, "fault_events_overlapping",
                        lambda eid, s, e: events or [])
    monkeypatch.setattr(builder.queries, "window_summaries",
                        lambda ids, s, e: [r for r in (sp_summaries or []) if r["topic_id"] in ids])
    monkeypatch.setattr(builder.queries, "topics_for_equipment",
                        lambda eid: topics or [])


SAT = ResolvedTopic(topic_id=1, dis="AHU_1-0_Disc_airtemp", unit="degreesFahrenheit",
                    setpoint_topic_id=2, setpoint_dis="AHU_1-0_Disc_airtemp-sp")


def test_basic_payload_series_units_and_setpoint(monkeypatch):
    _wire(monkeypatch, readings=_readings(1),
          sp_summaries=[{"topic_id": 2, "mean_value": 72.0}])
    monkeypatch.setattr(builder, "resolve_topic", lambda eid, concept: SAT)

    payload = builder.build_chart(_result())
    assert payload["chart_type"] == "multiline"
    assert len(payload["series"]) == 1
    s = payload["series"][0]
    assert s["topic_id"] == 1
    assert s["unit"] == "°F"                    # unit label mapping
    assert len(s["data"]) == 10
    assert set(s["data"][0]) == {"t", "v"}
    assert payload["setpoints"] == [
        {"name": builder._series_name("AHU_1-0_Disc_airtemp-sp"), "value": 72.0}
    ]


def test_fault_windows_clipped_to_chart_window(monkeypatch):
    # Event started before the chart window and is still open (end None):
    # it must be clipped to [chart start, chart end].
    events = [{"start_time": START - timedelta(hours=2), "end_time": None}]
    _wire(monkeypatch, readings=_readings(1), events=events)
    monkeypatch.setattr(builder, "resolve_topic", lambda eid, concept: SAT)

    payload = builder.build_chart(_result())
    assert payload["fault_windows"] == [
        {"start": builder._iso(START), "end": builder._iso(END)}
    ]


def test_no_chart_without_explicit_request(monkeypatch):
    _wire(monkeypatch, readings=_readings(1))
    monkeypatch.setattr(builder, "resolve_topic", lambda eid, concept: SAT)
    assert builder.build_chart(_result(wants_chart=False)) is None


def test_no_chart_on_decline(monkeypatch):
    r = _result()
    r.sufficiency = Sufficiency.DECLINE
    assert builder.build_chart(r) is None


def test_multi_metric_question_yields_multiple_series(monkeypatch):
    damper = ResolvedTopic(topic_id=3, dis="AHU_1-0_OA_damper-pos", unit="percent")
    _wire(monkeypatch, readings=_readings(1) + _readings(3, base=40.0))
    monkeypatch.setattr(
        builder, "resolve_topic",
        lambda eid, concept: {"supply_air_temp": SAT, "damper": damper}.get(concept),
    )
    r = _result(question="Plot the supply air temp and damper position on "
                         "AHU_1-0 from 1 to 2 July 2025.")
    payload = builder.build_chart(r)
    assert [s["topic_id"] for s in payload["series"]] == [1, 3]
    assert {s["unit"] for s in payload["series"]} == {"°F", "%"}   # dual-axis input


def test_step_chart_when_all_series_are_status_points(monkeypatch):
    fan = ResolvedTopic(topic_id=4, dis="AHU_1-0_SF_status", unit=None)
    _wire(monkeypatch, readings=_readings(4, base=1.0))
    monkeypatch.setattr(builder, "resolve_topic", lambda eid, concept: fan)
    r = _result(question="Plot the fan status on AHU_1-0 from 1 to 2 July 2025.")
    r.params["metric"] = "fan"
    payload = builder.build_chart(r)
    assert payload["chart_type"] == "step"


def test_lttb_caps_series_and_keeps_endpoints(monkeypatch):
    _wire(monkeypatch, readings=_readings(1, n=2000))
    monkeypatch.setattr(builder, "resolve_topic", lambda eid, concept: SAT)
    payload = builder.build_chart(_result())
    data = payload["series"][0]["data"]
    assert len(data) == builder._MAX_POINTS_PER_SERIES
    assert data[0]["v"] == 70.0                       # first point kept
    assert data[-1]["v"] == round(70.0 + 0.1 * 1999, 3)  # last point kept


def test_fdd_chart_uses_correlator_order_and_single_unit(monkeypatch):
    topics = [
        {"topic_id": 1, "dis": "AHU_1-0_Disc_airtemp", "unit": "degreesFahrenheit"},
        {"topic_id": 3, "dis": "AHU_1-0_OA_damper-pos", "unit": "percent"},
        {"topic_id": 5, "dis": "AHU_1-0_Mix_airtemp", "unit": "degreesFahrenheit"},
    ]
    ev_start = START + timedelta(hours=6)
    ev_end = ev_start + timedelta(minutes=30)
    _wire(monkeypatch,
          readings=_readings(1) + _readings(5, base=65.0),
          topics=topics)
    # Widen the readings query stub to ignore the padded window bounds.
    r = RetrievalResult(
        question="What is the root cause of the SAT fault on AHU_1-0?",
        path=Intent.FDD_FAULT_EXPLAIN,
        params={
            "equipment_id": 104,
            "wants_chart": True,
            # correlator ranked SAT first, then damper (other unit), then MAT
            "correlation": [
                {"dis": "AHU_1-0_Disc_airtemp"},
                {"dis": "AHU_1-0_OA_damper-pos"},
                {"dis": "AHU_1-0_Mix_airtemp"},
            ],
        },
        rds_rows=[{"start_time": ev_start, "end_time": ev_end}],
        sufficiency=Sufficiency.CONCLUSIVE,
    )
    payload = builder.build_chart(r)
    # Damper (percent) is filtered out: the FDD chart keeps one coherent unit,
    # anchored on the first-deviation point's unit.
    assert [s["topic_id"] for s in payload["series"]] == [1, 5]
    assert {s["unit"] for s in payload["series"]} == {"°F"}


def test_fdd_sensor_window_charts_all_points_without_fault_rows(monkeypatch):
    topics = [
        {"topic_id": 1, "dis": "AHU_1-0_Disc_airtemp", "unit": "degreesFahrenheit"},
        {"topic_id": 3, "dis": "AHU_1-0_OA_damper-pos", "unit": "percent"},
    ]
    _wire(
        monkeypatch,
        readings=_readings(1) + _readings(3, base=40.0),
        topics=topics,
    )
    r = RetrievalResult(
        question="Why was the SAT on AHU_1-0 62°F at 09:58 on 2 July 2025?",
        path=Intent.FDD_FAULT_EXPLAIN,
        params={
            "equipment_id": 104,
            "wants_chart": True,
            "sensor_window": {
                "start": START.isoformat(),
                "end": END.isoformat(),
                "topic_ids": [1, 3],
                "stats": [],
            },
        },
        rds_rows=[],
        sufficiency=Sufficiency.INSUFFICIENT,
    )
    payload = builder.build_chart(r)
    assert [s["topic_id"] for s in payload["series"]] == [1, 3]


def test_fdd_sensor_window_waits_for_chart_request():
    r = RetrievalResult(
        question="Why was the SAT on AHU_1-0 62°F at 09:58 on 2 July 2025?",
        path=Intent.FDD_FAULT_EXPLAIN,
        params={
            "equipment_id": 104,
            "sensor_window": {
                "start": START.isoformat(),
                "end": END.isoformat(),
                "topic_ids": [1, 3],
                "stats": [],
            },
        },
        rds_rows=[],
        sufficiency=Sufficiency.INSUFFICIENT,
    )
    assert builder.build_chart(r) is None
