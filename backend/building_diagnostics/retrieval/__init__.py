"""Building Diagnostics Assistant retrieval engine.

The spine: a rules-first `Router` classifies a question into an `Intent` and
extracts params; paths (Phase 2) consume the `RouteDecision` and return a
`RetrievalResult` — the single contract handed to generation and the evaluation
harness.
"""

from building_diagnostics.retrieval.result import (
    GroundedValue,
    Intent,
    RetrievalResult,
    RetrievedDoc,
    Source,
    Sufficiency,
    merge_attachment,
)
from building_diagnostics.retrieval.router import QueryParams, RouteDecision, Router


def __getattr__(name: str):  # lazy: avoid importing DB/Qdrant-backed modules eagerly
    if name in ("Engine", "retrieve"):
        from building_diagnostics.retrieval import engine

        return getattr(engine, name)
    raise AttributeError(name)


__all__ = [
    "Intent",
    "Source",
    "Sufficiency",
    "RetrievedDoc",
    "GroundedValue",
    "RetrievalResult",
    "Router",
    "RouteDecision",
    "QueryParams",
    "Engine",
    "retrieve",
    "merge_attachment",
]
