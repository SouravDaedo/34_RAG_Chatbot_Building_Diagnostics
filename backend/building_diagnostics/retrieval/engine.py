"""Retrieval engine orchestrator — route a question, dispatch to its path,
return a `RetrievalResult`.

This is the single entry point for W6 generation and the eval harness:

    from building_diagnostics.retrieval.engine import retrieve
    result = retrieve("What was the SAT on AHU_1-0 at 09:58 on 2 July 2025?")

The conditional `gemini-2.5-flash-lite` rewriter (Phase 2.4) IS wired: on a
low-confidence route (`RouteDecision.needs_rewrite`) the question is rewritten and
re-routed, keeping the rewrite only if it routes at least as confidently. It is
fully fallback-safe (a None/no-op rewrite keeps the rules decision), so
high-confidence questions never pay the LLM cost. See `Engine.retrieve`.
"""

from __future__ import annotations

from building_diagnostics import obs
from building_diagnostics.retrieval import paths, rewriter
from building_diagnostics.retrieval.result import Intent, RetrievalResult, merge_attachment
from building_diagnostics.retrieval.router import RouteDecision, Router

_DISPATCH = {
    Intent.POINT_VALUE: paths.point_value,
    Intent.STATS: paths.stats,
    Intent.SETPOINT_COMPLIANCE: paths.setpoint_compliance,
    Intent.EQUIPMENT_INFO: paths.equipment_info,
    Intent.FAULT_LOOKUP: paths.fault_lookup,
    Intent.FDD_FAULT_EXPLAIN: paths.fdd_fault_explain,
}


class Engine:
    """Holds a `Router` (whose equipment vocab is cached) and dispatches."""

    def __init__(self, router: Router | None = None, use_rewriter: bool = True) -> None:
        self._router = router or Router()
        self._use_rewriter = use_rewriter

    def route(self, question: str) -> RouteDecision:
        return self._router.route(question)

    def retrieve(self, question: str) -> RetrievalResult:
        with obs.span("route"):
            decision = self._router.route(question)

        # Conditional rewriter (Phase 2.4): only on low confidence. Gemini rewrites
        # the informal question to an explicit one; we re-route and keep the rewrite
        # only if it routes at least as confidently. Fully fallback-safe (None → keep
        # the rules decision), so p50 questions never pay the LLM cost.
        used_rewriter = False
        if self._use_rewriter and decision.needs_rewrite:
            with obs.span("rewrite"):  # Gemini LLM call
                rewritten = rewriter.rewrite(question)
            if rewritten and rewritten.strip().lower() != question.strip().lower():
                with obs.span("route.rewritten"):
                    redecision = self._router.route(rewritten)
                if redecision.confidence >= decision.confidence:
                    decision = redecision
                    used_rewriter = True

        handler = _DISPATCH.get(decision.intent)
        if handler is None:
            # Still UNKNOWN after the rewrite attempt → structured decline.
            result = RetrievalResult.decline(
                question, decision.intent, reason="unclassified (router unsure)"
            )
        else:
            with obs.span(f"path.{decision.intent.value}"):
                result = handler(decision)
            _run_attachments(result, decision)
        result.router_confidence = decision.confidence
        result.used_rewriter = used_rewriter
        return result


def _attachment_handler(name: str):
    if name == "sensor_window":
        return paths.equipment_sensor_window
    try:
        return _DISPATCH.get(Intent(name))
    except ValueError:
        return None


def _run_attachments(result: RetrievalResult, decision: RouteDecision) -> None:
    """Run leftover cues as extra retrieve-only paths; one generate() still follows."""
    attachments = list(decision.params.extra.get("attachments") or [])
    if not attachments:
        return
    result.params["attachments"] = list(attachments)
    for name in attachments:
        att_handler = _attachment_handler(name)
        if att_handler is None:
            continue
        with obs.span(f"path.attachment.{name}"):
            extra = att_handler(decision)
        merge_attachment(result, extra, name)


_DEFAULT: Engine | None = None


def retrieve(question: str) -> RetrievalResult:
    """Module-level convenience using a process-wide Engine (vocab cached once)."""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = Engine()
    return _DEFAULT.retrieve(question)
