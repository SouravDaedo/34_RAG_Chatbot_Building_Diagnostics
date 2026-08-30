"""Faulting-point tag resolver (ingestion/faults.py) — clean-build P1d.

Pure logic — no DB. Confirms the tag-overlap resolver fires on a fault name and
still degrades to None when overlap is too weak to trust.

    uv run --with pytest python -m pytest tests/test_faulting_resolver.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.ingestion import faults  # noqa: E402


# A small stand-in for one equipment's {topic_id: [haystack_tag, ...]}.
_TOPIC_TAGS = {
    101: ["supply", "air", "temp", "sensor"],      # SAT sensor
    102: ["outside", "air", "temp", "sensor"],      # OAT sensor
    103: ["supply", "fan", "speed", "cmd"],         # supply fan speed
    104: ["damper", "pos", "cmd"],                   # OA damper position
}


def test_resolves_sat_from_fault_name():
    # "Supply Air Temperature Hunting" → {supply,discharge,air,temp} → SAT topic.
    assert faults.resolve_faulting_topic("Supply Air Temperature Hunting", _TOPIC_TAGS) == 101


def test_resolves_fan_from_fault_name():
    # "Supply Fan Speed Fault" overlaps the fan topic on supply+fan+speed.
    assert faults.resolve_faulting_topic("Supply Fan Speed Fault", _TOPIC_TAGS) == 103


def test_weak_overlap_declines_to_none():
    # A name yielding <2 tag overlap must not latch onto a topic.
    assert faults.resolve_faulting_topic("Generic Alarm", _TOPIC_TAGS) is None


def test_none_hint_returns_none():
    assert faults.resolve_faulting_topic(None, _TOPIC_TAGS) is None
