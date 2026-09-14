"""Chart-offer follow-up after a why / FDD answer.

The first FDD turn asks whether the user wants graphs. A short yes/no on the
next turn delivers (or skips) the all-sensor plot — no second diagnosis.
"""

from __future__ import annotations

import re
from typing import Sequence

CHART_OFFER = (
    "Would you like graphs of every sensor on this equipment? "
    "Reply yes and I will plot the traces."
)

_YES = re.compile(
    r"^(yes|yeah|yep|yup|sure|ok|okay|please|please do|"
    r"yes please|yes,? show( them| me| graphs?| charts?| plots?)?|"
    r"show (them|me|it|the )?(graphs?|charts?|plots?)|"
    r"plot (them|it|those))$",
    re.I,
)
_NO = re.compile(
    r"^(no|nope|nah|no thanks|no thank you|don't|do not)$",
    re.I,
)


def is_chart_offer(text: str | None) -> bool:
    if not text:
        return False
    return "would you like graphs of every sensor" in text.lower()


def classify_chart_reply(question: str) -> str | None:
    """Return 'yes', 'no', or None if this is not a short chart reply."""
    q = question.strip().rstrip(".!?").strip()
    if not q or len(q) > 80:
        return None
    if _NO.match(q):
        return "no"
    if _YES.match(q):
        return "yes"
    return None


def prior_why_question(history: Sequence[object] | None) -> str | None:
    """If the last assistant turn offered a chart, return the user question before it."""
    if not history:
        return None
    msgs = list(history)
    last_assistant: str | None = None
    last_user: str | None = None
    for m in reversed(msgs):
        role = getattr(m, "role", None) or (m.get("role") if isinstance(m, dict) else None)
        content = getattr(m, "content", None) or (
            m.get("content") if isinstance(m, dict) else None
        )
        if role == "assistant" and last_assistant is None:
            last_assistant = content or ""
        elif role == "user" and last_assistant is not None:
            last_user = content
            break
    if last_user and is_chart_offer(last_assistant):
        return last_user
    return None


def followup_kind(question: str, history: Sequence[object] | None) -> str | None:
    """'chart_yes' / 'chart_no' when this turn answers a chart offer."""
    if not prior_why_question(history):
        return None
    reply = classify_chart_reply(question)
    if reply == "yes":
        return "chart_yes"
    if reply == "no":
        return "chart_no"
    return None
