"""Tier-1 auto-grader (scripts/structured_eval.py) — verification-phase tests.

Pure logic — no DB, no LLM. Verifies the automated Section 5.2 scoring rules:
unanswerable questions are correct only when declined; numeric ground truths
must appear in the answer within tolerance; non-numeric ground truths only
require that Building Diagnostics Assistant did not wrongly decline.

    uv run --with pytest python -m pytest tests/test_eval_scorer.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

_root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_root / "backend"))
sys.path.insert(0, str(_root / "scripts"))

from structured_eval import _matches, _numbers, _tier1_correct  # noqa: E402


def test_unanswerable_correct_only_when_declined():
    q = {"situation": "insufficient", "ground_truth": "decline"}
    assert _tier1_correct(q, "I cannot answer this from the data.", declined=True)
    assert not _tier1_correct(q, "The value was 72.5°F.", declined=False)


def test_numeric_ground_truth_must_appear():
    q = {"situation": "conclusive", "ground_truth": "63.2 °F"}
    assert _tier1_correct(q, "The SAT was 63.2°F at 09:58.", declined=False)
    assert not _tier1_correct(q, "The SAT was 70.1°F at 09:58.", declined=False)


def test_tolerance_two_percent_or_half_unit():
    # 63.2 within 2% (±1.264) — 63.9 passes, 65.0 fails.
    assert _matches(63.2, [63.9])
    assert not _matches(63.2, [65.0])
    # Absolute floor of 0.5 for small values: 1.4 matches 1.0? No — 0.4 <= 0.5.
    assert _matches(1.0, [1.4])
    assert not _matches(1.0, [1.6])


def test_all_ground_truth_numbers_required():
    q = {"situation": "conclusive", "ground_truth": "min 61.0, max 79.5"}
    assert _tier1_correct(q, "It ranged from 61.0 to 79.5 °F.", declined=False)
    assert not _tier1_correct(q, "The minimum was 61.0 °F.", declined=False)


def test_non_numeric_ground_truth_requires_no_wrong_decline():
    q = {"situation": "conclusive", "ground_truth": "the supply fan"}
    assert _tier1_correct(q, "The supply fan was running.", declined=False)
    assert not _tier1_correct(q, "I don't know.", declined=True)


def test_number_extraction():
    assert _numbers("min 61.0, max 79.5 (n=1440)") == [61.0, 79.5, 1440.0]
    assert _numbers("") == []
