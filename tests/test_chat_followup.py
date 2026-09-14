"""Chart-offer follow-up after a why / FDD answer — no DB, no LLM."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.chat_followup import (  # noqa: E402
    CHART_OFFER,
    classify_chart_reply,
    followup_kind,
    is_chart_offer,
    prior_why_question,
)


WHY = "Why was the SAT on AHU_1-0 62°F at 09:58 on 2 July 2025?"
OFFER_HISTORY = [
    {"role": "user", "content": WHY},
    {"role": "assistant", "content": f"The SAT was low.\n\n{CHART_OFFER}"},
]


def test_is_chart_offer():
    assert is_chart_offer(CHART_OFFER)
    assert is_chart_offer(f"Diagnosis.\n\n{CHART_OFFER}")
    assert not is_chart_offer("The SAT was 62°F.")
    assert not is_chart_offer(None)


def test_classify_chart_reply():
    assert classify_chart_reply("yes") == "yes"
    assert classify_chart_reply("Yes, show graphs") == "yes"
    assert classify_chart_reply("plot them") == "yes"
    assert classify_chart_reply("no") == "no"
    assert classify_chart_reply("no thanks") == "no"
    assert classify_chart_reply("Why was SAT low?") is None
    assert classify_chart_reply("ok now check VAV") is None
    assert classify_chart_reply("yes " + "x" * 80) is None


def test_prior_why_and_followup_kind():
    assert prior_why_question(OFFER_HISTORY) == WHY
    assert followup_kind("yes", OFFER_HISTORY) == "chart_yes"
    assert followup_kind("no", OFFER_HISTORY) == "chart_no"
    assert followup_kind("yes", []) is None
    assert followup_kind("Why again?", OFFER_HISTORY) is None
    assert prior_why_question(
        [
            {"role": "user", "content": WHY},
            {"role": "assistant", "content": "The SAT was low."},
        ]
    ) is None
