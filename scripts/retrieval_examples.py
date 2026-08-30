"""Run a curated set of example queries against Qdrant and print Markdown.

    QDRANT_HOST=localhost QDRANT_PORT=6333 uv run python scripts/retrieval_examples.py

Each query is embedded with the same fastembed encoder used at ingestion, searched
against the populated collection, and the top hits are printed with their RDS
foreign keys — demonstrating that every retrieved document links back to PostgreSQL.
Output is pasted into docs/11-retrieval-examples.md.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.embeddings.encoder import embed_one  # noqa: E402
from building_diagnostics.settings import get_settings  # noqa: E402
from building_diagnostics.vectorstore import qdrant  # noqa: E402

# (query, why it's interesting)
QUERIES = [
    ("supply air temperature on AHU_1-0", "brief's W3 acceptance example"),
    ("chilled water cooling coil valve command", "exercises the ChwValve decoder fix"),
    ("VAV box zone temperature", "VAV terminal-unit point"),
    ("outside air damper position", "compound point name (damper-pos)"),
    ("CO2 concentration in the zone", "ppm / air-quality point"),
    ("economizer status on the air handling unit", "binary status point"),
    ("discharge air temperature setpoint", "setpoint vs sensor disambiguation"),
    ("AHU supply air temperature hunting around setpoint", "fault-flavoured (W1 trace)"),
    # W4 fault-context acceptance: must surface a pre-built fault_context doc.
    ("explain the AHU-1 supply air temperature fault", "W4: retrieve fault context doc"),
    ("what could cause supply air temperature hunting", "W4: troubleshooting guidance"),
]
TOP_K = 3


def _label(p: dict) -> str:
    return (
        p.get("name")
        or p.get("short_fault_name")
        or p.get("fault_type")
        or p.get("description")
        or p.get("dis")
        or "?"
    )


def _fk(p: dict) -> str:
    keys = ("equipment_id", "topic_id", "fault_id", "day")
    return ", ".join(f"{k}={p[k]}" for k in keys if k in p and p[k] is not None)


def main() -> None:
    settings = get_settings()
    client = qdrant.get_client()
    print(f"Collection: `{settings.qdrant_collection}` (dim={settings.embedding_dim})\n")
    for query, why in QUERIES:
        hits = client.query_points(
            collection_name=settings.qdrant_collection,
            query=embed_one(query),
            limit=TOP_K,
            with_payload=True,
        ).points
        print(f"### {query}")
        print(f"_{why}_\n")
        print("| # | score | doc_type | match | RDS keys |")
        print("|---|-------|----------|-------|----------|")
        for i, h in enumerate(hits, 1):
            p = h.payload or {}
            print(f"| {i} | {h.score:.3f} | {p.get('doc_type','?')} | {_label(p)} | {_fk(p)} |")
        print()


if __name__ == "__main__":
    main()
