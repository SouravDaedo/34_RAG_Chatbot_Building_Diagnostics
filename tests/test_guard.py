"""Unit tests for the W6 hallucination guard.

Pure logic — no DB, no LLM, no network. Run with:

    docker exec building_diagnostics_dev python -m pytest tests/test_guard.py -q

The structural-skip tests (see `guard._STRUCT_RE`) are a regression guard against
*weakening* the hallucination check: they pin down that only list/ranking
scaffolding is ignored, while any number that could be a fabricated measurement
stays verified. Do not relax these without re-reading why they exist.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.generation import guard  # noqa: E402
from building_diagnostics.retrieval.result import GroundedValue  # noqa: E402


def _g(*vals: float) -> list[GroundedValue]:
    return [GroundedValue(f"p{i}", v, "", "test") for i, v in enumerate(vals)]


def _gu(value: float, unit: str) -> list[GroundedValue]:
    """A single grounded value that DOES carry a unit (for unit-aware tests)."""
    return [GroundedValue("p", value, unit, "test")]


# ── structural numbers are NOT factual claims → must be skipped ────────────────

def test_rank_and_checklist_markers_are_skipped():
    text = "#1 Damper fault. #2 Valve. Checks: (1) actuator, (2) wiring, (3) sensor."
    # With no grounded values the guard is disabled, so assert on extraction directly.
    assert guard.extract_numbers(text) == []


def test_line_leading_enumeration_is_skipped():
    text = "Causes:\n1. damper\n2) valve\n3. sensor"
    assert guard.extract_numbers(text) == []


# ── real measurements are ALWAYS checked → must survive extraction ─────────────

def test_decimals_in_parens_are_not_skipped():
    # "(72.5)" must NOT be treated as a checklist marker — the decimal stays checked.
    assert 72.5 in guard.extract_numbers("reading was (72.5) at the coil")


def test_unit_bearing_and_bare_numbers_survive():
    # Units as they actually appear in answers: degree symbol, "%", or a space.
    text = "SAT 72.5°F, valve 88%, coil 15.39 kW, 171 min total, z=42.7"
    nums = guard.extract_numbers(text)
    for expected in (72.5, 88.0, 15.39, 171.0, 42.7):
        assert expected in nums


def test_same_digit_as_real_value_is_still_checked():
    # "5" appears as a checklist marker AND as a real count; the real one survives.
    text = "Checks: (5) sensor. There were 5 events."
    assert 5.0 in guard.extract_numbers(text)


# ── reference / threshold numbers are NOT data → must be skipped (Option C) ────

def test_percent_trigger_threshold_is_skipped():
    # The exact T2-DS-05 offender: ">10% (fault trigger)" injects a reference 10.
    text = "Damper 39.4% (expected >10% (fault trigger)) — open throughout"
    nums = guard.extract_numbers(text)
    assert 10.0 not in nums          # the threshold is skipped
    assert 39.4 in nums              # the real reading is still checked


def test_comparison_thresholds_skipped_various_forms():
    for text in (">10%", "≥ 5 %", ">=25%", "< 2%", ">10 (fault threshold)"):
        assert guard.extract_numbers(text) == [], text


def test_instrumentation_ranges_are_skipped():
    text = "control signal is 4-20 mA; sensor output 0-10 V"
    nums = guard.extract_numbers(text)
    assert all(n not in nums for n in (4.0, 20.0, 0.0, 10.0)), nums


def test_binary_scale_definitions_are_skipped():
    assert guard.extract_numbers("status is 0/1") == []
    assert guard.extract_numbers("SF_status (0 = off, 1 = on)") == []


def test_reference_skip_does_not_hide_fabricated_data():
    # A bare fabricated reading with no reference anchor is STILL flagged.
    bad = guard.ungrounded_numbers("airflow was 848 CFM", _g(2.7))
    assert 848.0 in bad
    # And a comparison against a fabricated value elsewhere in prose is still caught.
    bad2 = guard.ungrounded_numbers("mean was 999 CFM; expected >10%", _g(2.7))
    assert 999.0 in bad2 and 10.0 not in bad2


# ── end-to-end grounding behaviour ────────────────────────────────────────────

def test_fabricated_reading_is_flagged():
    # 250.0 matches no grounded value → must be reported ungrounded.
    bad = guard.ungrounded_numbers("the SAT was 250.0 F", _g(72.5, 56.0))
    assert 250.0 in bad


def test_grounded_reading_passes_within_tolerance():
    # 56.18 is within 2% of grounded 56.2 → no violation.
    assert guard.ungrounded_numbers("setpoint 56.18 F", _g(56.2)) == []


def test_guard_disabled_when_no_grounded_values():
    # Empty grounded set → guard returns no violations (correct for non-numeric paths).
    assert guard.ungrounded_numbers("anything 999 here", []) == []


def test_structural_markers_never_cause_violations():
    # Ranking/checklist scaffolding must not be flagged even against a sparse set.
    text = "#1 cause. #2 cause. Checks: (1) a, (2) b, (3) c, (4) d, (5) e."
    assert guard.ungrounded_numbers(text, _g(99.9)) == []


# ── unit awareness ────────────────────────────────────────────────────────────

def test_unit_mismatch_is_flagged():
    # Grounded fact is a temperature; answer states the same magnitude as a percent.
    # Right number, wrong unit → must be flagged as ungrounded.
    bad = guard.ungrounded_numbers("the coil ran at 72.5%", _gu(72.5, "\xb0F"))
    assert 72.5 in bad


def test_unit_match_passes():
    # Same magnitude AND compatible unit → grounded.
    assert guard.ungrounded_numbers("SAT was 72.5 \xb0F", _gu(72.5, "\xb0F")) == []
    assert guard.ungrounded_numbers("valve at 88%", _gu(88.0, "%")) == []


def test_unitless_grounded_value_still_passes_on_magnitude():
    # Legacy grounded values with no recorded unit must not trigger a unit mismatch —
    # magnitude alone decides (backwards-compatible with pre-merge behaviour).
    assert guard.ungrounded_numbers("reading was 72.5 %", _g(72.5)) == []


# ── decline phrasing does not bypass number-checking ──────────────────────────

def test_decline_with_fabricated_number_is_flagged():
    # Hedged/declined wording that ALSO asserts an ungrounded number: the number
    # must still be caught. This is the regression the old looks_declined() early
    # return allowed through.
    text = "Building Diagnostics Assistant cannot confirm the root cause, but the SAT was 250.0 F."
    bad = guard.ungrounded_numbers(text, _g(72.5, 56.0))
    assert 250.0 in bad


def test_decline_without_numbers_passes():
    # A genuine decline that makes no numeric claim extracts nothing → no violation.
    text = "Building Diagnostics Assistant cannot determine this from the available data."
    assert guard.ungrounded_numbers(text, _g(72.5)) == []


def test_grounded_number_inside_decline_is_not_flagged():
    # A decline may legitimately cite a grounded value; that must not be flagged.
    text = "Building Diagnostics Assistant cannot confirm the cause; the fault lasted about 47 minutes."
    assert guard.ungrounded_numbers(text, _g(47.0)) == []
