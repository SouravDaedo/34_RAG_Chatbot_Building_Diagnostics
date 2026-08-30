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
    """
    settings = get_settings()
    client = client or get_client()
    name = settings.qdrant_collection
    if not client.collection_exists(name):
        client.create_collection(
            collection_name=name,
            vectors_config=VectorParams(
                size=settings.embedding_dim,  # all-MiniLM-L6-v2 -> 384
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
