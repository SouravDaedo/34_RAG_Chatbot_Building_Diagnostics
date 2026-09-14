"""Rules-first query router.

Given a natural-language question, classify it into an `Intent` and extract the
structured params a path needs (equipment, metric, time window, aggregation,
fault phrase, chart flag). Deterministic rules handle the patterned majority
cheaply; the router reports a `confidence` and sets `needs_rewrite=True` on
low-confidence questions so the conditional `gemini-2.5-flash-lite` rewriter
(when needed) can escalate — fired in parallel so p50 latency carries no
LLM cost.

Schema-agnostic by design: the equipment vocabulary is loaded from
`equipment_details` at runtime (cached), so this works unchanged when the
the configured building changes — no hardcoded names or IDs.

This module only *decides*; it does not fetch. Retrieval paths consume a
`RouteDecision` and return a `RetrievalResult`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

from building_diagnostics.retrieval.result import Intent

# ── HVAC synonym / abbreviation normalization (Tier-A item; microseconds) ──────
# Canonical metric concept -> phrases that mean it. Used to (a) detect that a
# question is about a measurable point and (b) hand the path a canonical concept
# to resolve to a topic_id. Kept small and obvious; extend as the eval set grows.
_METRIC_SYNONYMS: dict[str, tuple[str, ...]] = {
    "supply_air_temp": ("supply air temp", "supply air temperature", "sat",
                         "discharge air temp", "discharge air temperature", "disc air"),
    "zone_temp": ("zone temp", "zone temperature", "room temp", "space temp", "box airtemp"),
    "outside_air_temp": ("outside air temp", "outside air temperature", "oat", "oa temp"),
    "mixed_air_temp": ("mixed air temp", "mixed air temperature", "mat", "mix air"),
    "chw_valve": ("chilled water valve", "chw valve", "cooling valve", "cooling coil valve"),
    "hw_valve": ("hot water valve", "hw valve", "reheat valve", "heating valve"),
    "damper": ("damper position", "damper", "oa damper"),
    "airflow": ("airflow", "air flow", "supply airflow", "cfm"),
    "pressure": ("static pressure", "air pressure", "duct pressure"),
    "co2": ("co2", "carbon dioxide", "air quality"),
    "fan": ("fan status", "fan speed", "supply fan"),
    # Water-loop temperatures: detected so the question is understood, but there
    # is NO such point on our AHU/VAV (no dis match) → resolve_topic returns None
    # → the path declines. Keeps these distinct from the chw_valve/hw_valve cmds.
    "chw_water_temp": ("chilled water return", "chilled water temp",
                       "chilled water supply temp", "chw return", "chw supply temp"),
    "hw_water_temp": ("hot water return", "hot water temp", "hw return temp"),
}

# Abbreviation expansion applied before classification (helps informal phrasing).
_ABBREV: dict[str, str] = {
    r"\bac\b": "cooling",
    r"\bair handler\b": "ahu",
    r"\bair handling unit\b": "ahu",
    r"\bvav box\b": "vav",
}

_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        ["january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december"]
    )
}

# Intent cue phrases (checked in priority order in `_classify_intent`).
# NB: keep these specific — bare words like "mean"/"above" collide with stats /
# point names ("outside air"), so multi-word phrases are preferred and the
# setpoint signal is computed by regex (`_setpoint_signal`) rather than substring.
_FAULT_EXPLAIN_CUES = ("why", "root cause", "what happened", "investigate",
                       "could ", "related", "wrong with", "explain the", "caused",
                       "responsible", "contribute", "problem", "unstable", "not cooling",
                       "off with", "seemed off", "causes", "cause of", "what should",
                       "technician", "check first", "be checked", "checked", "check the",
                       "indicate", "what does this mean", "address", "ineffective",
                       "complaints")
_FAULT_LOOKUP_CUES = ("how many fault", "fault events", "fault count", "number of fault",
                      "total duration", "how long", "duration of", "logged for",
                      "fault duration", "total fault", "across all fault")
_STATS_CUES = ("average", "avg", "mean", "minimum", "maximum", "min ", "max ",
               "lowest", "highest", "total", "how many readings", "standard deviation")
_EQUIPMENT_CUES = ("what equipment", "which vav", "which equipment", "what points",
                   "list the", "controlled by", "what serves", "under the", "child",
                   "what sensors", "what is monitored")
_CHART_CUES = ("plot", "chart", "graph", "trend", "over time", "show the", "show me")


def _name_regex(name: str) -> str:
    """Word-bounded pattern for an equipment name with `-`/`_` interchangeable.

    Splitting on the separators and re-joining with a single `[-_]` class avoids
    the footgun of escaping then string-replacing (which corrupts the inserted
    char class). `AHU_1-0` → `\\bahu[-_]1[-_]0\\b`.
    """
    parts = re.split(r"[-_\s]+", name.strip())
    return r"\b" + r"[-_]".join(re.escape(p) for p in parts) + r"\b"


def _setpoint_signal(q: str) -> bool:
    """True when the question is really about bounds/compliance — not just a
    point that happens to contain 'outside'/'above' (e.g. 'outside air')."""
    if re.search(
        r"compliance|expected bounds|expected range|within (?:the )?(?:expected|setpoint|bounds|range)"
        r"|outside (?:the )?(?:expected|setpoint|bounds|range)"
        r"|% of the time|percentage of the time"
        r"|setpoint compliance|cooling setpoint|heating setpoint",
        q,
    ):
        return True
    # comparison against an explicit threshold: "above 75", "below 55°f"
    return bool(re.search(r"(?:above|below|exceed(?:s|ed)?|over|under)\s+\d", q))


def _threshold_stats_signal(q: str, p: QueryParams) -> bool:
    """Percentage/count vs an explicit numeric threshold on a sensor — not setpoint compliance."""
    if not p.metric or not (p.start and p.end):
        return False
    if p.aggregation not in ("percentage", "count"):
        return False
    if not re.search(r"(?:above|below|over|under|exceed(?:s|ed)?|greater)\s+\d", q):
        return False
    if _child_zone_ranking_signal(q, p):
        return False
    if re.search(r"compliance|setpoint compliance|cooling setpoint|heating setpoint", q):
        return False
    return True


def _child_zone_ranking_signal(q: str, p: QueryParams) -> bool:
    """Ranking across child zones (e.g. worst cooling setpoint compliance under an AHU)."""
    if not p.equipment_id or not (p.start and p.end):
        return False
    if not re.search(r"which (?:zone|vav)", q):
        return False
    if not re.search(r"\b(worst|best|lowest|highest|most|least)\b", q):
        return False
    return _setpoint_signal(q) or bool(
        re.search(r"setpoint|exceed(?:ed|s)? the (?:cooling|heating)", q)
    )


@dataclass
class QueryParams:
    equipment_name: str | None = None
    equipment_id: int | None = None
    floor: str | None = None
    metric: str | None = None              # canonical concept from _METRIC_SYNONYMS
    metric_phrase: str | None = None       # raw phrase as asked
    fault_phrase: str | None = None        # e.g. "SAT hunting"
    start: datetime | None = None
    end: datetime | None = None
    exact_ts: datetime | None = None       # for point_value at a specific minute
    raw_time: str | None = None
    aggregation: str | None = None         # min|max|avg|count|total|percentage
    wants_chart: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class RouteDecision:
    question: str
    intent: Intent
    params: QueryParams
    confidence: float
    needs_rewrite: bool
    reasons: list[str] = field(default_factory=list)


# ── equipment vocabulary (loaded from the DB, cached) ─────────────────────────

@lru_cache(maxsize=1)
def _equipment_index() -> tuple[dict[str, int], dict[str, str]]:
    """(name_lower -> equipment_id, name_lower -> floor) from equipment_details.

    Imported lazily so the module can be unit-tested without a DB by passing an
    explicit index to `Router`.
    """
    from building_diagnostics.db import queries  # local import: avoids DB import at module load

    by_id: dict[str, int] = {}
    by_floor: dict[str, str] = {}
    for e in queries.all_equipment():
        name = str(e["name"]).lower()
        by_id[name] = e["equipment_id"]
        by_floor[name] = str(e.get("floor")) if e.get("floor") is not None else None
    return by_id, by_floor


class Router:
    """Rules-first classifier. Inject `equipment` for tests; else load from DB."""

    def __init__(
        self,
        equipment: dict[str, int] | None = None,
        floors: dict[str, str] | None = None,
        rewrite_threshold: float = 0.5,
    ) -> None:
        if equipment is None:
            equipment, floors = _equipment_index()
        self._equip = equipment
        self._floors = floors or {}
        self._rewrite_threshold = rewrite_threshold

    # -- public API -----------------------------------------------------------

    def route(self, question: str) -> RouteDecision:
        q = self._normalize(question)
        params = QueryParams()
        reasons: list[str] = []

        self._extract_equipment(q, params, reasons)
        self._extract_metric(q, params, reasons)
        self._extract_fault_phrase(q, params, reasons)
        self._extract_time(question, q, params, reasons)
        self._extract_aggregation(q, params, reasons)
        if "fault window" in q:
            self._narrow_to_fault_window(params, reasons)
        params.wants_chart = any(c in q for c in _CHART_CUES)

        intent = self._classify_intent(q, params, reasons)
        confidence = self._score_confidence(intent, params, reasons)
        needs_rewrite = (
            intent == Intent.UNKNOWN or confidence < self._rewrite_threshold
        )
        return RouteDecision(
            question=question,
            intent=intent,
            params=params,
            confidence=round(confidence, 3),
            needs_rewrite=needs_rewrite,
            reasons=reasons,
        )

    # -- normalization --------------------------------------------------------

    @staticmethod
    def _normalize(question: str) -> str:
        q = question.lower().strip()
        for pat, repl in _ABBREV.items():
            q = re.sub(pat, repl, q)
        return q

    # -- extractors -----------------------------------------------------------

    def _extract_equipment(self, q: str, p: QueryParams, reasons: list[str]) -> None:
        # Collect every equipment named in the question (a cross-equipment FDD
        # question names two — e.g. "could AHU_1-0 supply have caused the VAV_1-1
        # fault"). Primary preserves prior behaviour: the first match in vocabulary
        # order. All mentions (ordered by appearance) go to extra for the FDD path
        # to decide which unit actually bears the fault vs. which is upstream context.
        matches: list[tuple[int, str, int]] = []  # (position_in_q, name_lower, eid)
        for name_lower, eid in self._equip.items():
            m = re.search(_name_regex(name_lower), q)
            if m:
                matches.append((m.start(), name_lower, eid))
        if matches:
            _, primary_name, primary_eid = matches[0]  # vocabulary-order first
            p.equipment_name = primary_name.upper()
            p.equipment_id = primary_eid
            p.floor = self._floors.get(primary_name)
            reasons.append(f"equipment={p.equipment_name}")
            if len(matches) > 1:
                ordered = sorted(matches, key=lambda x: x[0])
                p.extra["equipment_mentions"] = [
                    {"name": n.upper(), "id": i} for _, n, i in ordered
                ]
                reasons.append(
                    "multi_equipment=" + ",".join(n.upper() for _, n, _ in ordered)
                )
            return
        m = re.search(r"floor\s+(\d+)", q)
        if m:
            p.floor = m.group(1)
            reasons.append(f"floor={p.floor}")

    def _extract_metric(self, q: str, p: QueryParams, reasons: list[str]) -> None:
        # Pick the metric mentioned EARLIEST in the question — the real subject —
        # so an incidental fault-name mention (e.g. "…the SAT deviation fault") does
        # not hijack a question about a different point ("chilled water return temp").
        best: tuple[int, str, str] | None = None
        for concept, phrases in _METRIC_SYNONYMS.items():
            for phrase in phrases:
                idx = q.find(phrase)
                if idx != -1 and (best is None or idx < best[0]):
                    best = (idx, concept, phrase)
        if best:
            p.metric = best[1]
            p.metric_phrase = best[2]
            reasons.append(f"metric={best[1]}")

    def _extract_fault_phrase(self, q: str, p: QueryParams, reasons: list[str]) -> None:
        # Common fault-name phrasings present in the eval set / fault_information.
        patterns = [
            r"sat hunting", r"supply air temperature (?:is )?unstable", r"hunting",
            r"zone temp(?:erature)? out of range", r"out of range",
            r"no fresh air", r"fresh-air", r"fresh air",
            r"reheat", r"airflow (?:deviat|fault)", r"damper",
            r"economizer", r"cycling", r"valve open",
        ]
        for pat in patterns:
            m = re.search(pat, q)
            if m:
                p.fault_phrase = m.group(0)
                reasons.append(f"fault_phrase={p.fault_phrase!r}")
                return

    def _extract_time(self, original: str, q: str, p: QueryParams, reasons: list[str]) -> None:
        # exact timestamp: "09:58 UTC on 2 July 2025" / "at 12:28 ... 4 July 2025"
        day = self._parse_single_day(q)
        tm = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", q)
        if day and tm:
            hh, mm = int(tm.group(1)), int(tm.group(2))
            p.exact_ts = day.replace(hour=hh, minute=mm)
            p.start, p.end = p.exact_ts, p.exact_ts
            p.raw_time = f"{p.exact_ts:%Y-%m-%d %H:%M}"
            reasons.append(f"exact_ts={p.raw_time}")
            return

        # range: "1 to 7 July 2025"
        rng = re.search(
            r"(\d{1,2})\s*(?:to|-|–|through)\s*(\d{1,2})\s+([a-z]+)\s+(\d{4})", q
        )
        if rng:
            d1, d2, mon, yr = rng.groups()
            mi = _MONTHS.get(mon)
            if mi:
                p.start = datetime(int(yr), mi, int(d1), tzinfo=timezone.utc)
                p.end = datetime(int(yr), mi, int(d2), 23, 59, 59, tzinfo=timezone.utc)
                p.raw_time = rng.group(0)
                reasons.append(f"range={p.raw_time}")
                return

        # single day -> whole-day window
        if day:
            p.start = day
            p.end = day.replace(hour=23, minute=59, second=59)
            p.raw_time = f"{day:%Y-%m-%d}"
            reasons.append(f"day={p.raw_time}")
            return

        # whole month: "July 2025"
        mon = re.search(r"\b([a-z]+)\s+(\d{4})\b", q)
        if mon and mon.group(1) in _MONTHS:
            mi, yr = _MONTHS[mon.group(1)], int(mon.group(2))
            p.start = datetime(yr, mi, 1, tzinfo=timezone.utc)
            nxt = datetime(yr + (mi == 12), (mi % 12) + 1, 1, tzinfo=timezone.utc)
            p.end = nxt - timedelta(seconds=1)
            p.raw_time = mon.group(0)
            reasons.append(f"month={p.raw_time}")

    @staticmethod
    def _parse_single_day(q: str) -> datetime | None:
        m = re.search(r"\b(\d{1,2})\s+([a-z]+)\s+(\d{4})\b", q)
        if not m:
            return None
        d, mon, yr = m.groups()
        mi = _MONTHS.get(mon)
        # tz-aware UTC: the `data.ts` column is timestamptz, and a NAIVE datetime
        # param is read as `timestamp without time zone`, which cannot drive the
        # index on ts → full scan of the 1.6B-row table. UTC keeps it index-driven.
        return datetime(int(yr), mi, int(d), tzinfo=timezone.utc) if mi else None

    @staticmethod
    def _narrow_to_fault_window(p: QueryParams, reasons: list[str]) -> None:
        """Shrink a day-level window to the merged span of phrase-matched fault events."""
        if not p.equipment_id or not (p.start and p.end):
            return
        from building_diagnostics.db import queries  # lazy: router importable without DB in tests

        events = queries.fault_events_overlapping(p.equipment_id, p.start, p.end)
        tokens = [
            t for t in re.findall(r"[a-z]+", (p.fault_phrase or "").lower())
            if len(t) > 2 and t not in {"fault", "faults", "event", "events"}
        ]
        if tokens:
            events = [
                e for e in events
                if all(
                    t in f"{e.get('function_name') or ''} {e.get('short_fault_name') or ''}".lower()
                    for t in tokens
                )
            ]
        if not events:
            return
        p.start = min(e["start_time"] for e in events)
        p.end = max(e["end_time"] for e in events)
        p.extra["fault_window"] = True
        reasons.append(f"fault_window={p.start:%H:%M}-{p.end:%H:%M}")

    @staticmethod
    def _extract_aggregation(q: str, p: QueryParams, reasons: list[str]) -> None:
        if re.search(r"percentage|% of the time|what percent", q):
            p.aggregation = "percentage"
        # duration-of-faults BEFORE count, so "total fault duration in minutes"
        # is a sum of minutes, not a count of events.
        elif re.search(r"total .*(?:duration|minutes)|fault duration|how long|duration in minutes", q):
            p.aggregation = "total"
        elif re.search(r"how many|number of|\bcount\b|total (?:number|events)", q):
            p.aggregation = "count"
        elif re.search(r"average|avg|mean", q):
            p.aggregation = "avg"
        elif re.search(r"minimum|lowest|min ", q):
            p.aggregation = "min"
        elif re.search(r"maximum|highest|max ", q):
            p.aggregation = "max"
        if p.aggregation:
            reasons.append(f"agg={p.aggregation}")

    # -- classification -------------------------------------------------------

    def _classify_intent(self, q: str, p: QueryParams, reasons: list[str]) -> Intent:
        """Collect every matching cue, then pick one primary intent.

        A second cue is stored on `p.extra["attachments"]` so the engine can
        run that path for extra grounded facts without a second generate call.
        `wants_chart` stays a flag, never an intent or attachment.
        """
        found = self._collect_intents(q, p, reasons)
        intent, attachments = _select_primary(found, p)
        attach_names = [i.value for i in attachments]
        # A "why … at 09:58" question needs every sensor on the unit around that
        # instant, not a single SAT sample. Replace point_value with sensor_window.
        if (
            intent == Intent.FDD_FAULT_EXPLAIN
            and p.equipment_id
            and (p.exact_ts or (p.start and p.end))
        ):
            attach_names = [n for n in attach_names if n != "point_value"]
            if "sensor_window" not in attach_names:
                attach_names.insert(0, "sensor_window")
        p.extra["candidate_intents"] = [i.value for i in found]
        p.extra["attachments"] = attach_names
        if attach_names:
            reasons.append("attachments=" + ",".join(attach_names))
        reasons.append(f"intent={intent.value}")
        return intent

    def _collect_intents(self, q: str, p: QueryParams, reasons: list[str]) -> list[Intent]:
        """Independent cue checks — not first-match-wins."""

        def has(cues: tuple[str, ...]) -> bool:
            return any(c in q for c in cues)

        found: list[Intent] = []
        if has(_FAULT_LOOKUP_CUES) and ("fault" in q or p.fault_phrase):
            found.append(Intent.FAULT_LOOKUP)
        if has(_FAULT_EXPLAIN_CUES) and (
            p.fault_phrase or "fault" in q or p.equipment_name
        ):
            found.append(Intent.FDD_FAULT_EXPLAIN)
        if _child_zone_ranking_signal(q, p):
            p.extra["child_zone_ranking"] = True
            p.extra["rank_worst"] = bool(re.search(r"\b(worst|highest|most)\b", q))
            reasons.append("child_zone_ranking")
            found.append(Intent.SETPOINT_COMPLIANCE)
        elif _setpoint_signal(q) and p.metric:
            found.append(Intent.SETPOINT_COMPLIANCE)
        stats_hit = _threshold_stats_signal(q, p) or (
            p.aggregation in ("avg", "min", "max", "count", "percentage") and p.metric
        )
        # "how many faults … and what was SAT at 09:58" sets aggregation=count
        # because of "how many"; that count is the fault ask, not a SAT stat.
        if stats_hit and not (
            Intent.FAULT_LOOKUP in found and p.aggregation in ("count", "total")
        ):
            found.append(Intent.STATS)
        if has(_EQUIPMENT_CUES):
            found.append(Intent.EQUIPMENT_INFO)
        # Exact timestamp is a distinct "what was the value" ask. A bare metric
        # is NOT collected here — that would make every stats question dual.
        if p.exact_ts and p.metric:
            found.append(Intent.POINT_VALUE)
        if found:
            return found
        # Single-path fallbacks (unchanged from the original elif tail).
        if p.metric:
            return [Intent.POINT_VALUE]
        return []

    def _score_confidence(
        self, intent: Intent, p: QueryParams, reasons: list[str]
    ) -> float:
        if intent == Intent.UNKNOWN:
            return 0.2
        score = 0.4
        if p.equipment_name or p.floor:
            score += 0.2
        # intent-specific evidence
        if intent == Intent.POINT_VALUE and p.exact_ts and p.metric:
            score += 0.35
        elif intent == Intent.STATS and p.metric and p.aggregation:
            score += 0.3
        elif intent == Intent.SETPOINT_COMPLIANCE and (
            p.metric or p.extra.get("child_zone_ranking")
        ):
            score += 0.25
            if p.extra.get("child_zone_ranking") and p.start and p.end:
                score += 0.15
        elif intent == Intent.FAULT_LOOKUP and (p.fault_phrase or p.start):
            score += 0.3
        elif intent == Intent.FDD_FAULT_EXPLAIN and (p.fault_phrase or p.start):
            score += 0.3
        elif intent == Intent.EQUIPMENT_INFO:
            score += 0.25
        elif p.metric:
            score += 0.15
        if p.extra.get("attachments"):
            score += 0.15
        return min(score, 0.97)


def _select_primary(
    found: list[Intent], p: QueryParams
) -> tuple[Intent, list[Intent]]:
    """Pick the answer's path; leftover cues become attachments."""
    unique = list(dict.fromkeys(found))
    if not unique:
        return Intent.UNKNOWN, []

    if Intent.FDD_FAULT_EXPLAIN in unique:
        primary = Intent.FDD_FAULT_EXPLAIN
    elif Intent.FAULT_LOOKUP in unique:
        primary = Intent.FAULT_LOOKUP
    elif p.extra.get("child_zone_ranking"):
        primary = Intent.SETPOINT_COMPLIANCE
    elif (
        Intent.SETPOINT_COMPLIANCE in unique and Intent.STATS in unique
    ):
        primary = Intent.SETPOINT_COMPLIANCE
    elif len(unique) == 1:
        primary = unique[0]
    else:
        primary = next(
            (
                cand
                for cand in (
                    Intent.POINT_VALUE,
                    Intent.STATS,
                    Intent.SETPOINT_COMPLIANCE,
                    Intent.EQUIPMENT_INFO,
                )
                if cand in unique
            ),
            unique[0],
        )
    attachments = [i for i in unique if i != primary]
    return primary, attachments
