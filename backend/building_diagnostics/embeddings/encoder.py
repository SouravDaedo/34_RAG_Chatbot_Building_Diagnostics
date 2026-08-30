"""Local embedding encoder — all-MiniLM-L6-v2, 384-dim, CPU.

Backed by fastembed (Qdrant's ONNX-runtime embedding lib) rather than
sentence-transformers/torch: same model and 384-dim output, but no PyTorch
dependency (~50 MB onnxruntime vs ~2 GB torch). Embeddings are L2-normalised, so
they pair directly with Qdrant's cosine distance.

The model is loaded once as a process-wide singleton — slow to construct, fast
to reuse.
"""

from __future__ import annotations

from functools import lru_cache

from fastembed import TextEmbedding

from building_diagnostics import obs
from building_diagnostics.settings import get_settings


@lru_cache
def get_encoder() -> TextEmbedding:
    settings = get_settings()
    name = settings.embedding_model
    # fastembed identifies the model by its full Hugging Face id.
    if "/" not in name:
        name = f"sentence-transformers/{name}"
    return TextEmbedding(model_name=name)


def embed(texts: list[str]) -> list[list[float]]:
    """Encode a batch of texts into 384-dim vectors."""
    model = get_encoder()
    with obs.span("embed", n=len(texts)):
        return [vec.tolist() for vec in model.embed(texts)]


def embed_one(text: str) -> list[float]:
    return embed([text])[0]
