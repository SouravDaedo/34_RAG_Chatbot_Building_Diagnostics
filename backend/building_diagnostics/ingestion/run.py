"""Ingestion entrypoint.

    python -m building_diagnostics.ingestion.run

Ensures the Qdrant collection exists, then ingests the full knowledge base from
the real VOLTTRON schema: equipment + point chunks, daily timeseries summaries
(W3), and fault context documents + troubleshooting guidance (W4). Idempotent —
chunk ids are deterministic UUID5s, so re-runs upsert rather than duplicate.
Wipe with:
    docker compose down -v
"""

from __future__ import annotations

from building_diagnostics.ingestion.equipment import ingest_equipment
from building_diagnostics.ingestion.faults import ingest_fault_context, ingest_fault_guidance
from building_diagnostics.ingestion.timeseries_summary import ingest_timeseries_summaries
from building_diagnostics.settings import get_settings
from building_diagnostics.vectorstore import qdrant


def main() -> None:
    settings = get_settings()
    client = qdrant.get_client()
    collection = qdrant.ensure_collection(client)
    print(f"Collection ready: {collection} (dim={settings.embedding_dim})")

    counts = ingest_equipment(client)
    print(f"Equipment/point chunks upserted: {counts}")

    n_summ = ingest_timeseries_summaries(client)
    print(f"Daily timeseries summary chunks upserted: {n_summ}")

    n_fault = ingest_fault_context(client)
    print(f"Fault context docs upserted: {n_fault}")

    n_guide = ingest_fault_guidance(client)
    print(f"Fault troubleshooting guidance docs upserted: {n_guide}")

    info = client.get_collection(collection)
    print(f"Total points in '{collection}': {info.points_count}")


if __name__ == "__main__":
    main()
