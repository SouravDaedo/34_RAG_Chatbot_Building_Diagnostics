"""GenerationResult — the W6 output contract.

Returned by `building_diagnostics.generation.engine.generate()` for every question, including
structured declines. Downstream consumers (API, eval harness) read `sufficiency`
to decide how to present the answer and `grounding_ok` to flag hallucination risk.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from building_diagnostics.retrieval.result import Intent, Sufficiency


@dataclass
class GenerationResult:
    answer: str
    intent: Intent
    sufficiency: Sufficiency
    citations: list[str] = field(default_factory=list)
    grounding_ok: bool = True       # False → guard found unverified numbers after retry
    retry_count: int = 0            # 0 = first pass passed; 1 = regenerated once
    model: str = ""                 # model that wrote the answer ("" = structured decline)
    notes: list[str] = field(default_factory=list)

    @classmethod
    def decline(
        cls,
        intent: Intent,
        reason: str,
        *,
        citations: list[str] | None = None,
        notes: list[str] | None = None,
    ) -> "GenerationResult":
        """Structured I-don't-know — never reaches the LLM."""
        return cls(
            answer=(
                "Building Diagnostics Assistant does not have sufficient data to answer this question. "
                + reason
            ),
            intent=intent,
            sufficiency=Sufficiency.DECLINE,
            citations=citations or [],
            grounding_ok=True,
            retry_count=0,
            notes=notes or [reason],
        )

    @classmethod
    def grounding_declined(
        cls,
        intent: Intent,
        *,
        citations: list[str] | None = None,
        notes: list[str] | None = None,
        model: str = "",
        retry_count: int = 1,
    ) -> "GenerationResult":
        """Guard still found unverified numbers after the retry — decline rather
        than surface an answer containing numbers we cannot ground.

        The emitted answer carries no numbers, so `grounding_ok` is True for what
        the user sees; the retry+decline is recorded in `notes` and `retry_count`
        for the eval harness."""
        reason = (
            "the retrieved data does not support the specific values needed for a "
            "reliable answer"
        )
        ns = list(notes or [])
        ns.append(f"grounding check failed after {retry_count} retry; declined")
        return cls(
            answer=(
                "Building Diagnostics Assistant does not have sufficient data to answer this question. " + reason
            ),
            intent=intent,
            sufficiency=Sufficiency.DECLINE,
            citations=citations or [],
            grounding_ok=True,
            retry_count=retry_count,
            model=model,
            notes=ns,
        )
