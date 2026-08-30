"""Conditional query rewriter — informal question → explicit BMS question.

The deterministic router handles the patterned majority; when it is unsure
(`RouteDecision.needs_rewrite`), this module asks `gemini-2.5-flash-lite` to
rewrite the question into an explicit form the rules router can parse (e.g.
"is the AC broken on Floor 3?" → "Were there any cooling faults on Floor 3
equipment in July 2025?"). The engine then re-routes the rewritten question.

Design:
  * Fired ONLY on low confidence, so p50 latency carries no LLM cost.
  * Fully error-isolated: no key, quota exhaustion, or any exception → returns
    None and the caller keeps the rules-based result. Never raises.
  * Cheap: one short call (~hundreds in / ~tens out tokens). Paid tier, $5 cap.

We rewrite to an explicit *question* (not raw params) so all the router's
entity/time/aggregation extraction is reused — the LLM only does the
informal→explicit translation it is good at.
"""

from __future__ import annotations

from functools import lru_cache

from building_diagnostics.settings import get_settings

# Building context so the rewrite names real equipment/points and the snapshot.
_SYSTEM = """You rewrite informal building-management questions into ONE explicit question.

Building context:
- Equipment: air handler AHU_1-0, and VAV boxes VAV_1-1, VAV_1-2, VAV_1-3 — all on floor 1.
- Points: supply/discharge air temperature, zone temperature, outside/mixed air temperature
  (all in degrees Fahrenheit), chilled-water and hot-water valve commands, damper position,
  airflow, static pressure, CO2, fan status. Plus labelled fault events.
- Data is a FIXED snapshot of July 2025 (no live/current data).

Rewrite the user's question into a single explicit question that names the equipment, the
metric/fault, and a time if one is implied. Preserve the user's intent. If the question
refers to something this building does not have (e.g. Floor 3, or a current reading), keep
the subject explicit so the system can correctly say it cannot answer.

Output ONLY the rewritten question, nothing else."""


@lru_cache(maxsize=1)
def _client():
    """Lazily build the Gemini client, or None if no key / SDK unavailable."""
    settings = get_settings()
    if not settings.gemini_api_key:
        return None
    try:
        from google import genai

        return genai.Client(api_key=settings.gemini_api_key)
    except Exception:
        return None


def rewrite(question: str) -> str | None:
    """Return an explicit rewrite of `question`, or None if unavailable/failed."""
    client = _client()
    if client is None:
        return None
    settings = get_settings()
    try:
        resp = client.models.generate_content(
            model=settings.gemini_model,
            contents=f"{_SYSTEM}\n\nUser question: {question}",
        )
        text = (resp.text or "").strip()
    except Exception:
        return None  # quota / network / API error → fall back to rules result
    if not text:
        return None
    # Strip accidental quoting/labels; keep the first line.
    text = text.splitlines()[0].strip().strip('"').strip()
    return text or None
