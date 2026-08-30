"""W2 retrieval smoke test — proves ingestion produced searchable docs with FKs.

    python scripts/retrieval_smoke.py

Embeds each test query, searches Qdrant, and prints the top hits with their
payload foreign keys. The brief's acceptance test: 'AHU-1 supply air temperature
fault' should return the correct equipment chunk with its point_ids in payload.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.embeddings.encoder import embed_one  # noqa: E402
from building_diagnostics.settings import get_settings  # noqa: E402
from building_diagnostics.vectorstore import qdrant  # noqa: E402

TEST_QUERIES = [
    "supply air temperature on AHU_1-0",
    "chilled water valve command on the air handling unit",
    "VAV box zone temperature",
]


def main() -> None:
    settings = get_settings()
    client = qdrant.get_client()

    for query in TEST_QUERIES:
        print("=" * 70)
        print(f"QUERY: {query}")
        hits = client.query_points(
            collection_name=settings.qdrant_collection,
            query=embed_one(query),
            limit=3,
            with_payload=True,
        ).points
        for h in hits:
            p = h.payload or {}
            fk = {k: p.get(k) for k in ("equipment_id", "topic_id", "point_topic_ids") if k in p}
            label = p.get("name") or p.get("dis") or p.get("description")
            print(f"  score={h.score:.3f}  type={p.get('doc_type')}  fk={fk}")
            print(f"    {label}")
        print()


if __name__ == "__main__":
    main()
