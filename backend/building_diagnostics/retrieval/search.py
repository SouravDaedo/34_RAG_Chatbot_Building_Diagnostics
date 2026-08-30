"""Semantic search helpers over the single Qdrant collection.

This is where the **known ranking bug is fixed**: an unfiltered nearest-neighbour
search lets a verbose `ts_summary` / `fault_context` chunk outrank the exact
`point` doc for a point lookup. Callers that want a specific kind of doc pass
`doc_types=[...]` and the search filters on the `doc_type` payload field *before*
the ANN step — so a point lookup can only return `point` docs.

Uses one collection with payload filters rather than multiple collections.
decision #5. Embeds the (already rewritten) query in the same fastembed MiniLM-384
space as the corpus.
"""

from __future__ import annotations

from typing import Sequence

from qdrant_client import models as qm

from building_diagnostics import obs
from building_diagnostics.embeddings.encoder import embed_one
from building_diagnostics.retrieval.result import RetrievedDoc
from building_diagnostics.settings import get_settings
from building_diagnostics.vectorstore import qdrant

# payload key that carries the document's primary RDS foreign key, by doc_type
_ID_KEY = {
    "equipment": "equipment_id",
    "point": "topic_id",
    "ts_summary": "topic_id",
    "fault_context": "fault_id",
    "fault_guidance": "fault_id",
}


def _id_for(payload: dict) -> str | int | None:
    key = _ID_KEY.get(payload.get("doc_type", ""))
    return payload.get(key) if key else None


def search(
    query: str,
    *,
    doc_types: Sequence[str] | None = None,
    equipment_id: int | None = None,
    fault_id: str | None = None,
    limit: int = 5,
    client=None,
) -> list[RetrievedDoc]:
    """Semantic search, optionally pre-filtered by doc_type / equipment / fault.

    `doc_types` is the ranking-bug fix: restrict candidates to the right kind of
    doc before scoring. `equipment_id` / `fault_id` narrow further (deterministic
    metadata pre-filter, Tier-A item 2).
    """
    settings = get_settings()
    client = client or qdrant.get_client()

    must: list[qm.FieldCondition] = []
    if doc_types:
        must.append(
            qm.FieldCondition(key="doc_type", match=qm.MatchAny(any=list(doc_types)))
        )
    if equipment_id is not None:
        must.append(
            qm.FieldCondition(key="equipment_id", match=qm.MatchValue(value=equipment_id))
        )
    if fault_id is not None:
        must.append(
            qm.FieldCondition(key="fault_id", match=qm.MatchValue(value=fault_id))
        )
    flt = qm.Filter(must=must) if must else None

    vec = embed_one(query)  # records its own "embed" span
    with obs.span("qdrant.search", doc_types=list(doc_types) if doc_types else None,
                  limit=limit):
        hits = client.query_points(
            collection_name=settings.qdrant_collection,
            query=vec,
            query_filter=flt,
            limit=limit,
            with_payload=True,
        ).points

    out: list[RetrievedDoc] = []
    for h in hits:
        payload = h.payload or {}
        out.append(
            RetrievedDoc(
                doc_type=payload.get("doc_type", "?"),
                point_id=_id_for(payload),
                score=h.score,
                payload=payload,
            )
        )
    return out


def fault_context_by_id(fault_id: str, client=None) -> list[RetrievedDoc]:
    """Fetch fault_context doc(s) by EXACT fault_id payload filter (no semantic
    match) — used by the FDD path once the fault_id is resolved from SQL."""
    return search(
        fault_id, doc_types=["fault_context"], fault_id=fault_id, limit=8, client=client
    )
