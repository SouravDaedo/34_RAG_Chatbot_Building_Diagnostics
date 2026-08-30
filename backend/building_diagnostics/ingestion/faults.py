"""W4: fault context document builder + troubleshooting guidance ingestion.

For each logged fault, pre-fetch its full diagnostic context — equipment, the
related FDD points, and their timeseries aggregates over the fault window — into
one self-contained Qdrant document. The LLM then answers historical-fault
questions from a single retrieval, with no live DB query (the brief's key
architectural decision).

The fault window is `[start_time - 2h, end_time + 2h]`: a deliberate superset of
the brief's `start_time ± 2h`. Some of our faults run longer than 2h (e.g.
ahu_0022 ~4.5h), where `start + 2h` would truncate the fault tail and bias the
window statistics; padding to `end + 2h` always contains the whole event plus a
symmetric 2h baseline either side.

Resolving the faulting point: prefer `faulting_topic_id` from the
`fault_event` + `fault_topic` join in queries.fault_logs_for_known_equipment().
When that link is missing, fall back to mapping a point hint via the Haystack tag
vocabulary — hint -> concept tags -> the equipment's topic whose live tag set
overlaps most. The hint is `point_name` (topic `dis`) when present, else the
fault NAME (short/long_fault_name), which names the faulting concept; this is
what makes the fallback fire on unlinked events.
This is the tagging pipeline described in docs/09; it's validated against
docs/assets/required_tags_per_point.csv.
"""

from __future__ import annotations

import re
from datetime import timedelta

from qdrant_client import QdrantClient
from qdrant_client.models import PointStruct

from building_diagnostics.db import queries
from building_diagnostics.embeddings.encoder import embed
from building_diagnostics.ingestion.chunks import Chunk, fault_context_chunk, fault_guidance_chunk
from building_diagnostics.settings import get_settings

WINDOW_PAD = timedelta(hours=2)

# point_name token -> the Haystack concept tag(s) it implies. Splitting a
# point_name on '_' and lowercasing yields tokens like 'supply', 'air', 'temp';
# each maps to the tag(s) used on the matching topic. A token mapping to several
# tags (e.g. 'supply' -> supply OR discharge) counts as a hit on any of them.
_TOKEN_TAGS: dict[str, set[str]] = {
    "supply": {"supply", "discharge"},
    "discharge": {"discharge"},
    "disc": {"discharge"},
    "mixed": {"mixed"},
    "mix": {"mixed"},
    "return": {"return"},
    "ret": {"return"},
    "outside": {"outside"},
    "oa": {"outside"},
    "air": {"air"},
    "temperature": {"temp"},
    "temp": {"temp"},
    "airflow": {"airflow"},
    "flow": {"airflow"},
    "damper": {"damper"},
    "position": {"pos"},
    "pos": {"pos"},
    "command": {"cmd"},
    "cmd": {"cmd"},
    "economizer": {"econ"},
    "econ": {"econ"},
    "status": {"status"},
    "zone": {"box", "temp"},
    "box": {"box"},
    "reheat": {"reheat"},
    "valve": {"valve"},
    "pressure": {"pressure"},
    "co2": {"co2"},
    "ppm": {"ppm"},
    "fan": {"fan"},
    "speed": {"speed"},
    "humidity": {"humidity"},
}

# A successful resolution needs at least this much tag overlap, so a vague
# point_name doesn't latch onto an unrelated topic. Below it we return None and
# the fault doc degrades gracefully (no faulting point pinned).
_MIN_OVERLAP = 2


def _concept_tags(point_name: str) -> set[str]:
    tags: set[str] = set()
    # Split on any non-alphanumeric so this works for both underscore/hyphen point
    # names ("Disc_airtemp", "OA-damper") and space-delimited fault names
    # ("Supply Air Temperature Hunting"). Unmapped tokens (hunting, fault, low)
    # simply contribute no tags.
    for tok in re.split(r"[^a-z0-9]+", point_name.lower()):
        if tok:
            tags |= _TOKEN_TAGS.get(tok, set())
    return tags


def resolve_faulting_topic(
    point_name: str | None,
    topic_tags: dict[int, list[str]],
) -> int | None:
    """Map a fault's point_name to the best-matching topic_id by tag overlap.

    `topic_tags` is {topic_id: [tag, ...]} for the faulting equipment's topics
    (from queries.tags_for_topics). Returns the topic_id whose tag set overlaps
    the point_name's concept tags most, or None if nothing clears _MIN_OVERLAP.
    """
    if not point_name:
        return None
    wanted = _concept_tags(point_name)
    if not wanted:
        return None
    best_id: int | None = None
    best_score = 0
    for topic_id, tags in topic_tags.items():
        score = len(wanted & set(tags))
        if score > best_score:
            best_score, best_id = score, topic_id
    return best_id if best_score >= _MIN_OVERLAP else None


def build_fault_context_chunks() -> list[Chunk]:
    chunks: list[Chunk] = []
    # Cache each equipment's topics + their live tags (small equipment set).
    topics_cache: dict[int, list[dict]] = {}
    tags_cache: dict[int, dict[int, list[str]]] = {}

    for fault in queries.fault_logs_for_known_equipment():
        eid = fault["equipment_id"]
        if eid not in topics_cache:
            topics = queries.topics_for_equipment(eid)
            topics_cache[eid] = topics
            tags_cache[eid] = queries.tags_for_topics([t["topic_id"] for t in topics])
        topics = topics_cache[eid]
        if not topics:
            continue

        start, end = fault["start_time"], fault["end_time"]
        if start is None or end is None:
            continue
        win_start, win_end = start - WINDOW_PAD, end + WINDOW_PAD

        topic_ids = [t["topic_id"] for t in topics]
        stats_by_id = {
            s["topic_id"]: s
            for s in queries.window_summaries(topic_ids, win_start, win_end)
        }
        # One stats row per related point; topics with no readings in-window get
        # a zero-count row so the point still appears in the doc.
        point_stats = []
        for t in topics:
            s = stats_by_id.get(t["topic_id"], {"topic_id": t["topic_id"], "n": 0})
            s = {**s, "dis": t["dis"], "unit": t.get("unit")}
            point_stats.append(s)

        # Faulting point: prefer the fault_topic-linked topic_id. When that link
        # is missing, resolve by tag overlap. `point_name` (topics.dis) is NULL for
        # exactly the unlinked events, so the clean build falls back to the fault
        # NAME (short/long_fault_name, e.g. "Supply Air Temperature Hunting"), which
        # names the faulting concept and tokenises through the same _TOKEN_TAGS
        # vocabulary. _MIN_OVERLAP still guards against weak matches, so a fault
        # whose name yields no strong topic overlap degrades to no pinned point
        # rather than latching onto the wrong one. (The earlier fallback
        # only ever passed the NULL point_name.)
        point_hint = (
            fault.get("point_name")
            or fault.get("short_fault_name")
            or fault.get("long_fault_name")
        )
        faulting_id = fault.get("faulting_topic_id") or resolve_faulting_topic(
            point_hint, tags_cache[eid]
        )
        chunks.append(
            fault_context_chunk(fault, (win_start, win_end), point_stats, faulting_id)
        )
    return chunks


def build_fault_guidance_chunks() -> list[Chunk]:
    return [fault_guidance_chunk(info) for info in queries.all_fault_information()]


def _upsert(client: QdrantClient, chunks: list[Chunk], batch_size: int = 256) -> int:
    if not chunks:
        return 0
    settings = get_settings()
    total = 0
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start : start + batch_size]
        vectors = embed([c.text for c in batch])
        points = [
            PointStruct(id=c.id, vector=v, payload=c.payload)
            for c, v in zip(batch, vectors, strict=True)
        ]
        client.upsert(collection_name=settings.qdrant_collection, points=points)
        total += len(points)
    return total


def ingest_fault_context(client: QdrantClient) -> int:
    """Build + embed + upsert one fault context doc per logged fault."""
    return _upsert(client, build_fault_context_chunks())


def ingest_fault_guidance(client: QdrantClient) -> int:
    """Build + embed + upsert one troubleshooting doc per fault definition."""
    return _upsert(client, build_fault_guidance_chunks())
