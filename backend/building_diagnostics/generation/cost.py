"""Token-usage + USD cost accounting for generation LLM calls.

Every Claude call records its real `usage` here (input/output tokens reported by the
SDK — not an estimate). Prices are per-million-tokens, read from settings (loaded
from config/.env), so the $15/month Anthropic cap can be tracked from actual spend.
Sonnet vs Haiku pricing is inferred from the model-id substring, so version suffixes
(e.g. "-20251001") don't need separate config.

Process-local: the counters live for the lifetime of one process (one eval run).
Call `reset()` to zero them, `record(...)` after each LLM call, `summary()` to read.
"""

from __future__ import annotations

from dataclasses import dataclass

from building_diagnostics.settings import get_settings


@dataclass
class _Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


_USAGE: dict[str, _Usage] = {}


def record(model: str, input_tokens: int, output_tokens: int) -> None:
    u = _USAGE.setdefault(model, _Usage())
    u.calls += 1
    u.input_tokens += input_tokens
    u.output_tokens += output_tokens


def reset() -> None:
    _USAGE.clear()


def _prices(model: str) -> tuple[float, float]:
    """(input, output) USD per million tokens for the given model id."""
    s = get_settings()
    m = model.lower()
    if "gemini" in m:
        return s.gemini_input_price, s.gemini_output_price
    if "haiku" in m:
        return s.anthropic_haiku_input_price, s.anthropic_haiku_output_price
    return s.anthropic_sonnet_input_price, s.anthropic_sonnet_output_price


def summary() -> dict:
    """Per-model token totals and USD cost, plus a grand total."""
    rows = []
    total = 0.0
    for model, u in sorted(_USAGE.items()):
        p_in, p_out = _prices(model)
        usd = u.input_tokens / 1e6 * p_in + u.output_tokens / 1e6 * p_out
        total += usd
        rows.append(
            {
                "model": model,
                "calls": u.calls,
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "usd": round(usd, 4),
            }
        )
    return {"rows": rows, "total_usd": round(total, 4)}


def format_summary() -> str:
    """Human-readable cost block for logs / stdout."""
    s = summary()
    if not s["rows"]:
        return "  No LLM calls recorded (0 spend)."
    lines = [
        f"  {'model':24} {'calls':>5} {'in_tok':>9} {'out_tok':>9} {'USD':>8}",
        f"  {'-' * 24} {'-' * 5} {'-' * 9} {'-' * 9} {'-' * 8}",
    ]
    for r in s["rows"]:
        lines.append(
            f"  {r['model']:24} {r['calls']:>5} {r['input_tokens']:>9} "
            f"{r['output_tokens']:>9} {r['usd']:>8.4f}"
        )
    lines.append(f"  {'TOTAL':24} {'':>5} {'':>9} {'':>9} {s['total_usd']:>8.4f}")
    return "\n".join(lines)
