"""Lightweight per-stage latency telemetry (spans).

A context-local collector records a timed span for every instrumented call —
routing, rewrite, embedding, each Qdrant/RDS query, correlator, each LLM call,
guard, chart build — so we can report latency at maximum granularity (per call,
per part of the system) rather than just a single end-to-end total. Total latency
is treated as an observed metric, so we log the full breakdown for the report.

Usage:

    from building_diagnostics import obs

    with obs.collect() as spans:          # spans: list[dict] filled during the block
        result = retrieve(q)
        resp = generate(result)
    # spans == [{"label": "route", "s": 0.001}, {"label": "rds.readings_in_window",
    #            "s": 1.83}, {"label": "llm.generate", "s": 18.4, "model": "...",
    #            "mode": "structured"}, ...]

Instrument code with either the context manager or the decorator:

    with obs.span("qdrant.search", limit=5):
        ...

    @obs.timed("rds.window_summaries")
    def window_summaries(...): ...

When no collector is active (normal production requests that don't opt in), the
span/timed helpers are ~zero-cost no-ops — they only append to a live collector.
Nesting is fine: labels are independent measurements, not a partition, so a
correlator span and the RDS spans inside it are both recorded; sum per-label,
don't sum across labels. The true wall-clock total is measured separately by the
caller.
"""

from __future__ import annotations

import contextvars
import time
from contextlib import contextmanager
from functools import wraps
from typing import Any, Iterator

# The active span collector for the current context (None → telemetry off).
_spans: contextvars.ContextVar[list[dict[str, Any]] | None] = contextvars.ContextVar(
    "building_diagnostics_spans", default=None
)


@contextmanager
def collect() -> Iterator[list[dict[str, Any]]]:
    """Activate a fresh span collector for the duration of the block.

    Yields the list the spans are appended to. Restores the previous collector on
    exit (so nested `collect()` blocks don't leak into each other)."""
    buf: list[dict[str, Any]] = []
    token = _spans.set(buf)
    try:
        yield buf
    finally:
        try:
            _spans.reset(token)
        except ValueError:
            # A sync SSE generator (api._real_stream) is resumed by Starlette in a
            # fresh context copy per step, so the token can belong to a different
            # Context than the one exiting here. Clearing instead of resetting
            # keeps the stream alive; spans entered in later resumes are simply
            # not recorded (the copies never saw the collector).
            _spans.set(None)


def record(label: str, seconds: float, **meta: Any) -> None:
    """Append a completed span to the active collector (no-op if none active)."""
    buf = _spans.get()
    if buf is not None:
        buf.append({"label": label, "s": round(seconds, 4), **meta})


@contextmanager
def span(label: str, **meta: Any) -> Iterator[None]:
    """Time a block and record it as `label` (no-op if no collector is active)."""
    buf = _spans.get()
    if buf is None:
        yield
        return
    t = time.perf_counter()
    try:
        yield
    finally:
        buf.append({"label": label, "s": round(time.perf_counter() - t, 4), **meta})


def timed(label: str):
    """Decorator form of `span` — times each call of the wrapped function."""

    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            with span(label):
                return fn(*args, **kwargs)

        return wrapper

    return deco


def aggregate(spans: list[list[dict[str, Any]]]) -> dict[str, dict[str, float]]:
    """Aggregate per-question span lists into per-label stats for the report.

    `spans` is a list (one entry per question/request) of span lists. Returns
    `{label: {"median": ms, "p90": ms, "mean": ms, "total": ms, "count": n}}` with
    times in SECONDS, rounded. Used to build `evaluation_runs.latency_breakdown`."""
    from statistics import median

    by_label: dict[str, list[float]] = {}
    for one in spans:
        for s in one:
            by_label.setdefault(s["label"], []).append(float(s["s"]))

    def p90(xs: list[float]) -> float:
        return sorted(xs)[min(len(xs) - 1, int(0.9 * len(xs)))]

    out: dict[str, dict[str, float]] = {}
    for label, xs in sorted(by_label.items(), key=lambda kv: -sum(kv[1])):
        out[label] = {
            "median": round(median(xs), 3),
            "p90": round(p90(xs), 3),
            "mean": round(sum(xs) / len(xs), 3),
            "total": round(sum(xs), 3),
            "count": len(xs),
        }
    return out
