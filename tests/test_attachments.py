"""Primary + attachment merge — no DB, no LLM.

    uv run --with pytest python -m pytest tests/test_attachments.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.retrieval.result import (  # noqa: E402
    GroundedValue,
    Intent,
    RetrievalResult,
    Source,
    Sufficiency,
    merge_attachment,
)


def _primary(**kwargs) -> RetrievalResult:
    defaults = dict(
        question="why was SAT 62 at 09:58?",
        path=Intent.FDD_FAULT_EXPLAIN,
        params={},
        source=Source.RDS_SQL,
        sufficiency=Sufficiency.CONCLUSIVE,
        rds_rows=[{"event_id": 1, "fault_id": "ahu_0001"}],
    )
    defaults.update(kwargs)
    return RetrievalResult(**defaults)


def test_merge_keeps_primary_path_and_fault_rows():
    primary = _primary()
    extra = RetrievalResult(
        question=primary.question,
        path=Intent.POINT_VALUE,
        source=Source.RDS_SQL,
        sufficiency=Sufficiency.CONCLUSIVE,
        rds_rows=[{"value": 62.6, "ts": "2025-07-02T09:58:00"}],
        citations=["topic:106543@2025-07-02T09:58"],
        grounded_values=[GroundedValue("SAT @ 09:58", 62.6, "°F", "topic:106543")],
        params={"topic_id": 106543, "dis": "AHU_1-0_Disc_airtemp"},
    )
    merge_attachment(primary, extra, Intent.POINT_VALUE)
    assert primary.path == Intent.FDD_FAULT_EXPLAIN
    assert primary.rds_rows == [{"event_id": 1, "fault_id": "ahu_0001"}]
    assert primary.grounded_values[0].value == 62.6
    assert primary.params["attachments"] == ["point_value"]
    assert primary.params["topic_id"] == 106543
    assert primary.sufficiency == Sufficiency.CONCLUSIVE


def test_failed_attachment_does_not_downgrade_primary():
    primary = _primary()
    extra = RetrievalResult(
        question=primary.question,
        path=Intent.POINT_VALUE,
        sufficiency=Sufficiency.DECLINE,
        notes=["no reading near timestamp"],
    )
    merge_attachment(primary, extra, Intent.POINT_VALUE)
    assert primary.sufficiency == Sufficiency.CONCLUSIVE
    assert primary.grounded_values == []
    assert any("declined" in n for n in primary.notes)


def test_successful_attachment_lifts_primary_decline():
    primary = _primary(sufficiency=Sufficiency.DECLINE, source=Source.NONE, rds_rows=[])
    extra = RetrievalResult(
        question=primary.question,
        path=Intent.POINT_VALUE,
        source=Source.RDS_SQL,
        sufficiency=Sufficiency.CONCLUSIVE,
        grounded_values=[GroundedValue("SAT @ 09:58", 62.6, "°F")],
    )
    merge_attachment(primary, extra, Intent.POINT_VALUE)
    assert primary.sufficiency == Sufficiency.SUGGESTIVE
    assert primary.path == Intent.FDD_FAULT_EXPLAIN
    assert primary.grounded_values[0].value == 62.6


def test_sensor_window_copies_onto_primary():
    primary = _primary(sufficiency=Sufficiency.INSUFFICIENT, rds_rows=[])
    extra = RetrievalResult(
        question=primary.question,
        path=Intent.FDD_FAULT_EXPLAIN,
        source=Source.RDS_SQL,
        sufficiency=Sufficiency.CONCLUSIVE,
        grounded_values=[GroundedValue("AHU_1-0_Disc_airtemp.mean", 62.1, "°F")],
        params={
            "sensor_window": {
                "start": "2025-07-02T07:58:00+00:00",
                "end": "2025-07-02T11:58:00+00:00",
                "topic_ids": [106543],
                "stats": [],
            },
            "start": "2025-07-02T07:58:00+00:00",
            "end": "2025-07-02T11:58:00+00:00",
            "wants_chart": True,
        },
    )
    merge_attachment(primary, extra, "sensor_window")
    assert primary.path == Intent.FDD_FAULT_EXPLAIN
    assert primary.params["sensor_window"]["topic_ids"] == [106543]
    assert primary.params["attachments"] == ["sensor_window"]
    assert not primary.params.get("wants_chart")


def test_attachment_data_is_prompt_ready():
    primary = _primary()
    extra = RetrievalResult(
        question=primary.question,
        path=Intent.POINT_VALUE,
        sufficiency=Sufficiency.CONCLUSIVE,
        grounded_values=[GroundedValue("SAT @ 09:58", 62.6, "°F")],
    )
    merge_attachment(primary, extra, Intent.POINT_VALUE)
    block = primary.params["attachment_data"][0]
    assert block["intent"] == "point_value"
    assert block["grounded"][0]["value"] == 62.6
