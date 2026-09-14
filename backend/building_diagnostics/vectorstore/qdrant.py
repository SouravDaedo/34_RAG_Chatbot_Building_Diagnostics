"""Qdrant client + collection management.

The collection name always comes from settings (QDRANT_COLLECTION env var) so
environments can change without touching code.
"""

from __future__ import annotations

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams

from building_diagnostics.settings import get_settings


def get_client() -> QdrantClient:
    settings = get_settings()
    return QdrantClient(host=settings.qdrant_host, port=settings.qdrant_port)


def ensure_collection(client: QdrantClient | None = None) -> str:
    """Create the configured collection at the embedding dimension if missing.

    Returns the collection name.

    Settings overlap (do not hardcode host / collection / dim here):
      1. Defaults live on Settings in building_diagnostics/settings.py
         (qdrant_host, qdrant_port, qdrant_collection, embedding_dim).
      2. Those fields are overlaid from config/.env then .env (see
         Settings.model_config env_file), then from real OS env vars.
      3. docker-compose.yml then overlays QDRANT_HOST / QDRANT_PORT so
         containers talk to the `qdrant` service, not localhost.
      4. The same Settings object is what ingestion (upsert) and
         retrieval (search) read — collection name must match.
      5. embedding_dim must match embeddings/encoder.py output
         (EMBEDDING_MODEL=all-MiniLM-L6-v2 → 384). Changing one without
         the other makes upserts / queries fail on vector size.
    """
    # Cached Settings singleton: env + .env already resolved once.
    settings = get_settings()
    # Reuse a caller-supplied client (ingestion does this) or open one
    # via get_client() → settings.qdrant_host / qdrant_port.
    client = client or get_client()
    # Collection identity comes from QDRANT_COLLECTION, not a literal.
    name = settings.qdrant_collection
    # Idempotent: skip create if this environment already has the collection.
    if not client.collection_exists(name):
        client.create_collection(
            collection_name=name,
            vectors_config=VectorParams(
                # Vector width must equal the encoder's output dimension.
                size=settings.embedding_dim,  # all-MiniLM-L6-v2 -> 384
                # Cosine matches L2-normalised MiniLM vectors from encoder.py.
                distance=Distance.COSINE,
            ),
        )
    return name


def ping() -> bool:
    """Return True if Qdrant answers."""
    try:
        get_client().get_collections()
        return True
    except Exception:
        return False
