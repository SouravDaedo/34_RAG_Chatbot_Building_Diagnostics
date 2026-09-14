"""The `RetrievalResult` contract between retrieval and generation.

Every retrieval path (point_value / stats / setpoint / fault_lookup /
fdd_fault_explain / equipment_info) returns ONE of these. It is the single object
handed to:

  * generation — to write a grounded answer (and run the hallucination guard
    against `grounded_values`), and
  * the eval harness — to score *routing* (`path`) and *retrieval accuracy*
    (`retrieved_docs` / `rds_rows`).

Design decisions:
  * `sufficiency` and `citations` are computed at RETRIEVAL time from what was /
    wasn't found — never from an LLM self-report. This maps onto the
    conclusive / suggestive / insufficient axis and keeps hallucination control
    and eval scoring deterministic.
  * `grounded_values` collects every numeric fact the retrieval surfaced, so generation
    can verify each number in a generated answer against retrieved data.

Pure stdlib (dataclasses + enums); no new deps.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Intent(str, Enum):
    """What the question is asking for — maps 1:1 onto eval-set categories so the
    harness can score routing. `chart` is a flag on params, not an intent;
    `decline` is an *outcome* (Sufficiency), not an intent."""

    POINT_VALUE = "point_value"            # specific reading at a timestamp
    STATS = "stats"                        # min/max/avg over a range
    SETPOINT_COMPLIANCE = "setpoint_compliance"  # within/outside bounds, % of time
    FAULT_LOOKUP = "fault_lookup"          # fault counts / durations (fault_event)
    FDD_FAULT_EXPLAIN = "fdd_fault_explain"  # root-cause / troubleshooting (Tier 2)
    EQUIPMENT_INFO = "equipment_info"      # equipment / relationship, semantic
    UNKNOWN = "unknown"                    # router not confident → rewriter / decline


class Source(str, Enum):
    QDRANT = "qdrant"
    RDS_SQL = "rds_sql"
    BOTH = "both"
    NONE = "none"


class Sufficiency(str, Enum):
    """The brief's conclusive / suggestive / insufficient axis, plus `decline`.

    Computed from what retrieval found:
      * CONCLUSIVE  — data fully supports an answer (exact rows / strong hit).
      * SUGGESTIVE  — partial / indirect evidence; answer should hedge.
      * INSUFFICIENT— relevant data exists but not enough to conclude.
      * DECLINE     — entity/data absent (empty SQL) or score below threshold;
                      Building Diagnostics Assistant must say "I don't know" rather than guess.
    """

    CONCLUSIVE = "conclusive"
    SUGGESTIVE = "suggestive"
    INSUFFICIENT = "insufficient"
    DECLINE = "decline"


@dataclass
class RetrievedDoc:
    """One Qdrant hit, flattened to what generation + eval need."""

    doc_type: str
    point_id: str | int | None        # equipment_id / topic_id / fault_id of the doc
    score: float
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class GroundedValue:
    """A single numeric fact surfaced by retrieval, with its provenance.

    The hallucination guard verifies every number in a generated answer against
    this list; anything not present triggers regeneration.
    """

    label: str                         # e.g. "SAT @ 09:58" / "fault count"
    value: float | int
    unit: str | None = None
    source: str = ""                   # citation key (rds row id / qdrant chunk id)


@dataclass
class RetrievalResult:
    """The single struct returned by every path. See module docstring."""

    question: str
    path: Intent
    params: dict[str, Any] = field(default_factory=dict)

    source: Source = Source.NONE
    retrieved_docs: list[RetrievedDoc] = field(default_factory=list)
    rds_rows: list[dict[str, Any]] = field(default_factory=list)

    top_score: float | None = None     # best Qdrant score (semantic paths)
    score_margin: float | None = None  # hit#1 − hit#2 (confidence; decline signal)

    sufficiency: Sufficiency = Sufficiency.DECLINE
    citations: list[str] = field(default_factory=list)        # rds row ids + qdrant chunk ids
    grounded_values: list[GroundedValue] = field(default_factory=list)

    # Routing provenance (filled by the router; useful for the eval harness).
    router_confidence: float | None = None
    used_rewriter: bool = False
    notes: list[str] = field(default_factory=list)

    @classmethod
    def decline(
        cls,
        question: str,
        path: Intent,
        *,
        reason: str,
        **params: Any,
    ) -> "RetrievalResult":
        """Build a structured DECLINE — the I-don't-know outcome."""
        return cls(
            question=question,
            path=path,
            params=params,
            source=Source.NONE,
            sufficiency=Sufficiency.DECLINE,
            notes=[reason],
        )

    def add_grounded(
        self, label: str, value: float | int, unit: str | None = None, source: str = ""
    ) -> None:
        self.grounded_values.append(GroundedValue(label, value, unit, source))


def merge_attachment(
    primary: RetrievalResult, extra: RetrievalResult, intent: Intent | str
) -> None:
    """Fold attachment facts into the primary result. Does not overwrite path.

    Attachment `rds_rows` are NOT appended onto the primary list — FDD treats
    `rds_rows` as fault events (`event_id` required). Grounded values, citations,
    and Qdrant docs are merged. A failed attachment is noted; a successful
    attachment can lift a primary DECLINE to SUGGESTIVE so the extra fact is
    not discarded by the generation decline gate.
    """
    name = intent.value if isinstance(intent, Intent) else intent
    block = {
        "intent": name,
        "sufficiency": extra.sufficiency.value,
        "grounded": [
            {"label": g.label, "value": g.value, "unit": g.unit}
            for g in extra.grounded_values
        ],
        "notes": list(extra.notes),
    }
    primary.params.setdefault("attachment_data", []).append(block)
    attached = list(primary.params.get("attachments") or [])
    if name not in attached:
        attached.append(name)
    primary.params["attachments"] = attached

    if extra.sufficiency == Sufficiency.DECLINE:
        reason = extra.notes[-1] if extra.notes else "no data"
        primary.notes.append(f"attachment {name} declined: {reason}")
        return

    primary.grounded_values.extend(extra.grounded_values)
    primary.retrieved_docs.extend(extra.retrieved_docs)
    for cite in extra.citations:
        if cite not in primary.citations:
            primary.citations.append(cite)
    for note in extra.notes:
        primary.notes.append(f"attachment {name}: {note}")
    if extra.source != Source.NONE:
        if primary.source in (Source.NONE, extra.source):
            primary.source = extra.source
        else:
            primary.source = Source.BOTH
    if extra.params.get("topic_id") and not primary.params.get("topic_id"):
        primary.params["topic_id"] = extra.params["topic_id"]
        if extra.params.get("dis"):
            primary.params["dis"] = extra.params["dis"]
    if extra.params.get("sensor_window"):
        primary.params["sensor_window"] = extra.params["sensor_window"]
        if extra.params.get("start"):
            primary.params["start"] = extra.params["start"]
            primary.params["end"] = extra.params["end"]
    if (
        primary.sufficiency == Sufficiency.DECLINE
        and extra.sufficiency in (Sufficiency.CONCLUSIVE, Sufficiency.SUGGESTIVE)
        and extra.grounded_values
    ):
        primary.sufficiency = Sufficiency.SUGGESTIVE
        primary.notes.append(
            f"primary declined; answering from attachment {name}"
        )
