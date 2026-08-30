"""W6 generation module.

Public API:
    generate(result: RetrievalResult) -> GenerationResult
"""

from .engine import generate
from .types import GenerationResult

__all__ = ["generate", "GenerationResult"]
