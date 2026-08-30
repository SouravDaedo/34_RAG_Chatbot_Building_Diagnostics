"""W2: daily timeseries summary ingestion (real schema).

For every point of every known equipment, aggregate the `data` historian into
per-day min/max/mean/std and store as summary chunks carrying the raw topic_id.
The historian is ~1.6B rows, so we resolve the actual time range for our topics
first and run a single ts-bounded aggregation (uses the (ts, topic_id) PK).
"""

from __future__ import annotations

from qdrant_client import QdrantClient
from qdrant_client.models import PointStruct

from building_diagnostics.db import queries
from building_diagnostics.embeddings.encoder import embed
from building_diagnostics.ingestion.chunks import Chunk, describe_point, timeseries_summary_chunk
from building_diagnostics.settings import get_settings


def _point_index() -> dict[int, dict]:
    """topic_id -> point metadata (incl. a human description) for chunk text."""
    idx: dict[int, dict] = {}
    for t in queries.topics_for_known_equipment():
        idx[t["topic_id"]] = {
            "topic_id": t["topic_id"],
            "dis": t["dis"],
            "unit": t["unit"],
            "equipment_id": t["equipment_id"],
            "equipment_name": t["equipment_name"],
            "description": describe_point(t["dis"], t["equipment_name"]),
        }
    return idx


def build_summary_chunks() -> list[Chunk]:
    points = _point_index()
    topic_ids = list(points)
    if not topic_ids:
        return []

    start, end = queries.data_time_range(topic_ids)
    if start is None or end is None:
        return []

    chunks: list[Chunk] = []
    for row in queries.daily_summaries(topic_ids, start, end):
        point = points.get(row["topic_id"])
        if point:
            chunks.append(timeseries_summary_chunk(row, point))
    return chunks


def ingest_timeseries_summaries(client: QdrantClient, batch_size: int = 256) -> int:
    settings = get_settings()
    chunks = build_summary_chunks()
    total = 0
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start : start + batch_size]
        vectors = embed([c.text for c in batch])
        points = [
            PointStruct(id=c.id, vector=v, payload=c.payload)
            for c, v in zip(batch, vectors, strict=True)
        ]
        client.upsert(collection_name=settings.qdrant_collection, points=points)
        total += len(points)
    return total
