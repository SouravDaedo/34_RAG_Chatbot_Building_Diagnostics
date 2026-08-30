"""W2: structured knowledge ingestion — equipment & points (real schema).

Reads equipment_details + their topics, builds one rich equipment chunk per
equipment (with child relationships and a point inventory) plus one chunk per
point, and upserts to Qdrant with real RDS foreign keys in every payload.
"""

from __future__ import annotations

from qdrant_client import QdrantClient
from qdrant_client.models import PointStruct

from building_diagnostics.db import queries
from building_diagnostics.embeddings.encoder import embed
from building_diagnostics.ingestion.chunks import Chunk, equipment_chunk, point_chunk
from building_diagnostics.settings import get_settings


def build_chunks() -> list[Chunk]:
    chunks: list[Chunk] = []
    for equipment in queries.all_equipment():
        eid = equipment["equipment_id"]
        children = queries.children_of(eid)
        points = queries.topics_for_equipment(eid)
        chunks.append(equipment_chunk(equipment, children, points))
        for p in points:
            chunks.append(point_chunk(p, equipment))
    return chunks


def _upsert(client: QdrantClient, chunks: list[Chunk]) -> int:
    if not chunks:
        return 0
    settings = get_settings()
    vectors = embed([c.text for c in chunks])
    points = [
        PointStruct(id=c.id, vector=v, payload=c.payload)
        for c, v in zip(chunks, vectors, strict=True)
    ]
    client.upsert(collection_name=settings.qdrant_collection, points=points)
    return len(points)


def ingest_equipment(client: QdrantClient) -> dict[str, int]:
    """Embed + upsert equipment and point chunks. Returns counts by doc_type."""
    chunks = build_chunks()
    _upsert(client, chunks)
    counts: dict[str, int] = {}
    for c in chunks:
        counts[c.payload["doc_type"]] = counts.get(c.payload["doc_type"], 0) + 1
    return counts
