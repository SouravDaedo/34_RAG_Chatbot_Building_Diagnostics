"""Router intent + primary/attachment selection — no DB, no LLM.

    uv run --with pytest python -m pytest tests/test_router.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.retrieval.result import Intent  # noqa: E402
from building_diagnostics.retrieval.router import Router  # noqa: E402

_EQUIP = {"ahu_1-0": 104, "vav_1-1": 105}
_FLOORS = {"ahu_1-0": "1", "vav_1-1": "1"}


def _router() -> Router:
    return Router(equipment=_EQUIP, floors=_FLOORS)


def test_plain_point_value_has_no_attachment():
    d = _router().route(
        "What was the SAT on AHU_1-0 at 09:58 on 2 July 2025?"
    )
    assert d.intent == Intent.POINT_VALUE
    assert d.params.extra.get("attachments") == []
    assert d.params.metric == "supply_air_temp"
    assert d.params.exact_ts is not None


def test_why_plus_exact_ts_is_fdd_with_sensor_window():
    d = _router().route(
        "Why was the SAT on AHU_1-0 62°F at 09:58 on 2 July 2025?"
    )
    assert d.intent == Intent.FDD_FAULT_EXPLAIN
    assert d.params.extra.get("attachments") == ["sensor_window"]
    assert "fdd_fault_explain" in d.params.extra.get("candidate_intents", [])
    assert "point_value" in d.params.extra.get("candidate_intents", [])
    assert d.params.exact_ts is not None


def test_stats_is_not_also_point_value():
    d = _router().route(
        "What was the average SAT on AHU_1-0 from 1 to 7 July 2025?"
    )
    assert d.intent == Intent.STATS
    assert d.params.extra.get("attachments") == []


def test_fault_count_plus_exact_value_attaches_point_value():
    d = _router().route(
        "How many fault events on AHU_1-0, and what was SAT at 09:58 on 2 July 2025?"
    )
    assert d.intent == Intent.FAULT_LOOKUP
    assert d.params.extra.get("attachments") == ["point_value"]


def test_chart_stays_a_flag_not_an_attachment():
    d = _router().route("Plot SAT on AHU_1-0 from 1 to 7 July 2025")
    assert d.intent == Intent.POINT_VALUE
    assert d.params.wants_chart is True
    assert d.params.extra.get("attachments") == []


def test_unknown_hello():
    d = _router().route("hello")
    assert d.intent == Intent.UNKNOWN
    assert d.needs_rewrite is True
    assert d.confidence == 0.2
