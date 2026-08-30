"""Cosine-similarity decline gate (brief §6.2) — clean-build P1c.

Pure logic — no DB, no LLM, no network. The semantic path must decline ("I don't
know") when the top Qdrant hit scores below the configured threshold, which
defaults to the brief's 0.65. Run with:

    uv run --with pytest python -m pytest tests/test_decline_gate.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.retrieval import paths  # noqa: E402
from building_diagnostics.retrieval.result import (  # noqa: E402
    Intent,
    RetrievalResult,
    RetrievedDoc,
    Sufficiency,
)
from building_diagnostics.settings import get_settings  # noqa: E402


def _result() -> RetrievalResult:
    return RetrievalResult(question="what is AHU_1-0?", path=Intent.EQUIPMENT_INFO)


def _doc(score: float) -> RetrievedDoc:
    return RetrievedDoc(doc_type="equipment", point_id=1, score=score, payload={})


def test_default_threshold_is_brief_065():
    assert abs(get_settings().decline_score - 0.65) < 1e-9


def test_below_threshold_declines():
    r = paths._finish_semantic(_result(), [_doc(0.50)])
    assert r.sufficiency is Sufficiency.DECLINE


def test_just_below_threshold_declines():
    r = paths._finish_semantic(_result(), [_doc(0.649)])
    assert r.sufficiency is Sufficiency.DECLINE


def test_at_threshold_is_conclusive():
    # boundary is inclusive (>=)
    r = paths._finish_semantic(_result(), [_doc(0.65)])
    assert r.sufficiency is Sufficiency.CONCLUSIVE


def test_above_threshold_is_conclusive():
    r = paths._finish_semantic(_result(), [_doc(0.82)])
    assert r.sufficiency is Sufficiency.CONCLUSIVE


def test_no_docs_declines():
    r = paths._finish_semantic(_result(), [])
    assert r.sufficiency is Sufficiency.DECLINE
