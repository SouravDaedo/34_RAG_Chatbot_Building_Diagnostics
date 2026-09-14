"""Ingestion entrypoint.

    python -m building_diagnostics.ingestion.run

Ensures the Qdrant collection exists, then ingests the full knowledge base from
the real VOLTTRON schema: equipment + point chunks, and fault context documents
+ troubleshooting guidance (W4). Idempotent — chunk ids are deterministic
UUID5s, so re-runs upsert rather than duplicate.
Wipe with:
    docker compose down -v
"""

from __future__ import annotations

from qdrant_client import models as qm

from building_diagnostics.ingestion.equipment import ingest_equipment
from building_diagnostics.ingestion.faults import ingest_fault_context, ingest_fault_guidance
from building_diagnostics.settings import get_settings
from building_diagnostics.vectorstore import qdrant


def _purge_legacy_summaries(client, collection: str) -> int:
    """Drop leftover `ts_summary` points from older ingestions.

    Daily summaries are no longer a doc type. Existing collections keep those
    points until this filter delete runs (or the volume is wiped).
    """
    before = client.get_collection(collection).points_count or 0
    client.delete(
        collection_name=collection,
        points_selector=qm.FilterSelector(
            filter=qm.Filter(
                must=[
                    qm.FieldCondition(
                        key="doc_type",
                        match=qm.MatchValue(value="ts_summary"),
                    )
                ]
            )
        ),
        wait=True,
    )
    after = client.get_collection(collection).points_count or 0
    return max(0, before - after)


def main() -> None:
    settings = get_settings()
    client = qdrant.get_client()
    collection = qdrant.ensure_collection(client)
    print(f"Collection ready: {collection} (dim={settings.embedding_dim})")

    n_purged = _purge_legacy_summaries(client, collection)
    if n_purged:
        print(f"Purged leftover ts_summary chunks: {n_purged}")

    counts = ingest_equipment(client)
    print(f"Equipment/point chunks upserted: {counts}")

    n_fault = ingest_fault_context(client)
    print(f"Fault context docs upserted: {n_fault}")

    n_guide = ingest_fault_guidance(client)
    print(f"Fault troubleshooting guidance docs upserted: {n_guide}")

    info = client.get_collection(collection)
    print(f"Total points in '{collection}': {info.points_count}")


if __name__ == "__main__":
    main()
