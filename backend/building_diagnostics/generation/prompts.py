"""Per-intent prompt builders.

Returns (system_prompt, user_prompt) tuples consumed by the generation engine.
`build()` is for the first pass; `build_strict()` swaps in a stricter system
prompt for the hallucination-guard retry.

Context blocks are assembled from `RetrievalResult` fields:
  - `rds_rows`          — SQL result dicts (readings, events, stats)
  - `retrieved_docs`    — Qdrant hit payloads (equipment, fault_context, ...)
  - `params`            — router extractions (equipment_name, correlation, ...)
  - window_stats/dis_by_id — supplementary RDS data fetched by the engine for FDD
"""

from __future__ import annotations

import re
from functools import lru_cache

from building_diagnostics.db import queries
from building_diagnostics.retrieval.result import Intent, RetrievalResult, Sufficiency

# ── system prompts ────────────────────────────────────────────────────────────
# The equipment inventory is built from live RDS at call time rather
# than hardcoded to the dev building, so the prompt tracks whatever `equipment_details`
# currently holds. Everything else is static.

_SYSTEM_TEMPLATE = """\
You are Building Diagnostics Assistant, a Building Management System (BMS) diagnostic assistant for a commercial
office building. You have access to sensor timeseries data, fault event logs, and
equipment information for:
{equipment}

Rules:
  1. Only use the specific values that appear in the RETRIEVED DATA section.
     Never invent sensor readings, durations, or percentages.
  2. If a value is not in retrieved data, say "the data does not confirm this."
  3. Units: °F for temperatures, % for valve/damper positions and percentages,
     min for fault durations.
  4. Be concise and direct — engineers are your audience.
  5. If data is insufficient, explicitly state what additional information would be needed.\
"""

_STRICT_PREFIX = (
    "[Regenerating: previous response contained numbers not found in retrieved data.]\n\n"
)
_STRICT_SUFFIX = """

  CRITICAL: Every number in your response must appear verbatim in the RETRIEVED DATA
  section. Do not round, estimate, or extrapolate values. If a specific value is not
  in RETRIEVED DATA, replace it with the phrase "the data does not specify this value."
  Do NOT state any computed difference, delta, or margin (e.g. "7°F above setpoint",
  "10% below target"). State the two raw values separately (e.g. "63.2°F vs 56°F
  setpoint") and let the reader compare — the subtraction result is not in the data.\
"""

# Name-prefix → friendly type label, checked longest-prefix-first so "CHW-PLANT"
# wins over a bare "CHW". Unknown prefixes fall back to the name's leading token.
_EQUIP_TYPE_LABELS = [
    ("CHW-PLANT", "chilled water plant"),
    ("HW-PLANT", "hot water plant"),
    ("AHU", "air handling unit"),
    ("VAV", "variable air volume unit"),
    ("ATU", "air terminal unit"),
    ("FCU", "fan coil unit"),
    ("RTU", "rooftop unit"),
]


def _equip_label(name: str) -> str:
    up = name.upper()
    for prefix, label in _EQUIP_TYPE_LABELS:
        if up.startswith(prefix):
            return label
    return re.split(r"[_-]", name, 1)[0]  # generic fallback: leading token


@lru_cache(maxsize=1)
def _equipment_block() -> str:
    """Equipment inventory lines built from `equipment_details`, grouped by type.

    Cached for the process lifetime — the inventory is static within a run (a
    re-import restarts the app). Falls back to a generic line if RDS is unreachable
    so generation never hard-fails on a transient DB issue."""
    try:
        rows = queries.all_equipment()
    except Exception:
        rows = []
    if not rows:
        return "  - the building's HVAC equipment as recorded in the BMS"

    groups: dict[str, list[str]] = {}
    floors: dict[str, set[str]] = {}
    order: list[str] = []
    for r in rows:
        name = r.get("name") or ""
        if not name:
            continue
        label = _equip_label(name)
        if label not in groups:
            groups[label], floors[label] = [], set()
            order.append(label)
        groups[label].append(name)
        if r.get("floor") is not None:
            floors[label].add(str(r["floor"]))

    lines = []
    for label in order:
        names = ", ".join(groups[label])
        fl = sorted(floors[label])
        floor_txt = ""
        if len(fl) == 1:
            floor_txt = f", floor {fl[0]}"
        elif len(fl) > 1:
            floor_txt = f", floors {', '.join(fl)}"
        lines.append(f"  - {names} ({label}{floor_txt})")
    return "\n".join(lines)


def _system(strict: bool = False) -> str:
    """Assemble the system prompt with the live equipment inventory."""
    body = _SYSTEM_TEMPLATE.format(equipment=_equipment_block())
    return _STRICT_PREFIX + body + _STRICT_SUFFIX if strict else body

# ── 5-step FDD instruction ────────────────────────────────────────────────────

_FDD_INSTRUCTION = """\
Answer the following five steps in order:
1. Describe the timeseries during the fault window — which sensors showed abnormal \
values and what they recorded.
2. Identify which point deviated first and what that suggests about the fault origin.
3. Rank 2–3 root causes by likelihood, based on the evidence above.
4. Recommend what to physically check, in priority order.
5. Note any data gaps — sensors unavailable in the BMS, or time windows not covered.\
"""

# ── structured FDD diagnosis (schema + render) ────────────────────────────────
# Forcing the model to emit this schema instead of free prose bounds the answer by
# construction (capped arrays, fixed sections) — cutting output tokens (cost) and
# the stray derived numbers that trip the hallucination guard, while the free-text
# fields (assessment / inference / evidence) preserve the diagnostic reasoning.

DIAGNOSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "timeseries": {
            "type": "array",
            "description": "Key sensors during the fault window. Use ONLY provided values.",
            "items": {
                "type": "object",
                "properties": {
                    "point": {"type": "string"},
                    "observed": {
                        "type": "string",
                        "description": "observed value or range with unit, from the data",
                    },
                    "expected": {
                        "type": "string",
                        "description": "setpoint/expected if provided, else empty",
                    },
                    "assessment": {"type": "string", "description": "one short clause"},
                },
                "required": ["point", "observed", "assessment"],
            },
            "maxItems": 6,
        },
        "first_deviation": {
            "type": "object",
            "properties": {
                "point": {"type": "string"},
                "z": {"type": "number"},
                "inference": {
                    "type": "string",
                    "description": "what the first deviation implies about fault ORIGIN — "
                    "note the first-deviating signal marks where the anomaly began, not "
                    "necessarily the root cause",
                },
            },
            "required": ["point", "inference"],
        },
        "root_causes": {
            "type": "array",
            "description": "2-3 ranked causes, most likely first.",
            "items": {
                "type": "object",
                "properties": {
                    "rank": {"type": "integer"},
                    "cause": {"type": "string"},
                    "likelihood": {
                        "type": "string",
                        "description": "Most Likely | Likely | Lower Likelihood",
                    },
                    "evidence": {"type": "string", "description": "one clause from the data"},
                },
                "required": ["rank", "cause", "likelihood", "evidence"],
            },
            "maxItems": 3,
        },
        "checks": {
            "type": "array",
            "description": "Priority-ordered physical checks, terse imperative phrases.",
            "items": {"type": "string"},
            "maxItems": 5,
        },
        "data_gaps": {
            "type": "array",
            "description": "Sensors/records absent from the BMS that limit confidence.",
            "items": {"type": "string"},
            "maxItems": 4,
        },
    },
    "required": ["timeseries", "first_deviation", "root_causes", "checks", "data_gaps"],
}

_STRUCTURED_INSTRUCTION = """\
Produce a five-part fault diagnosis as structured fields. Be terse: short clauses, not
paragraphs. Use ONLY values that appear in RETRIEVED DATA — never invent or derive
numbers that are not shown. Leave a field empty rather than guess. The first-deviating
signal marks where the anomaly began, not necessarily the root cause — identify the
weakest link in the control chain.\
"""


# DIAGNOSIS_SCHEMA top-level keys, in render order — the unit of progressive
# streaming (`engine.generate_stream` emits each section as it completes).
DIAG_SECTIONS = ("timeseries", "first_deviation", "root_causes", "checks", "data_gaps")


def render_diag_section(key: str, d: dict) -> str:
    """Render ONE diagnosis section to its 5-step block. Single source of truth for
    both the full render (`_render_diagnosis`) and progressive streaming."""
    if key == "timeseries":
        out = ["1. Timeseries during the fault window:"]
        for t in d.get("timeseries", []):
            exp = t.get("expected")
            exp_str = f" (expected {exp})" if exp else ""
            out.append(f"   - {t.get('point','?')}: {t.get('observed','?')}{exp_str}"
                       f" — {t.get('assessment','')}".rstrip())
        return "\n".join(out)
    if key == "first_deviation":
        fd = d.get("first_deviation") or {}
        z = fd.get("z")
        z_str = f" (z={_fmt(z)})" if z is not None else ""
        return f"2. First deviation: {fd.get('point','?')}{z_str} — {fd.get('inference','')}"
    if key == "root_causes":
        out = ["3. Root causes (ranked):"]
        for c in d.get("root_causes", []):
            out.append(f"   #{c.get('rank','?')} ({c.get('likelihood','')}) {c.get('cause','')}"
                       f" — {c.get('evidence','')}".rstrip())
        return "\n".join(out)
    if key == "checks":
        out = ["4. Physical checks:"]
        for i, c in enumerate(d.get("checks", []), 1):
            out.append(f"   ({i}) {c}")
        return "\n".join(out)
    if key == "data_gaps":
        gaps = d.get("data_gaps", [])
        out = ["5. Data gaps:"]
        out += [f"   - {g}" for g in gaps] if gaps else ["   - None identified."]
        return "\n".join(out)
    return ""


def _render_diagnosis(d: dict) -> str:
    """Render a DIAGNOSIS_SCHEMA object into the engineer-readable 5-step prose the
    rest of the system (display, guard) expects."""
    return "\n".join(render_diag_section(k, d) for k in DIAG_SECTIONS)


# ── number formatter ──────────────────────────────────────────────────────────

def _fmt(v: object) -> str:
    if v is None:
        return "n/a"
    f = float(v)  # type: ignore[arg-type]
    return str(int(f)) if f == int(f) else f"{f:.3f}".rstrip("0").rstrip(".")


# ── per-block formatters ──────────────────────────────────────────────────────

def _ts(dt: object) -> str:
    if dt is None:
        return "?"
    if hasattr(dt, "strftime"):
        return dt.strftime("%Y-%m-%dT%H:%M")  # type: ignore[union-attr]
    return str(dt)


def _fault_events_block(rows: list[dict]) -> str:
    if not rows:
        return "  No fault events found."
    lines: list[str] = []
    for e in rows:
        name = e.get("short_fault_name") or e.get("fault_id", "?")
        lines += [
            f"  event_id={e['event_id']}  {e['fault_id']} ({name})",
            f"    start={_ts(e.get('start_time'))}  end={_ts(e.get('end_time'))}"
            f"  duration={_fmt(e.get('dur_min'))} min",
        ]
        if e.get("fault_description"):
            lines.append(f"    description: {e['fault_description']}")
        if e.get("root_causes"):
            lines.append(f"    known root causes: {e['root_causes']}")
    return "\n".join(lines)


def _correlation_block(correlation: list[dict]) -> str:
    if not correlation:
        return "  (correlator data not available)"
    lines: list[str] = []
    for i, c in enumerate(correlation[:5], 1):
        raw_ts = c.get("first_ts", "?")
        if hasattr(raw_ts, "strftime"):
            ts_str = raw_ts.strftime("%H:%M")
        elif isinstance(raw_ts, str) and "T" in raw_ts:
            ts_str = raw_ts.split("T")[1][:5]
        else:
            ts_str = str(raw_ts)
        lines.append(f"  {i}. {c['dis']} @ {ts_str} UTC  (z={_fmt(c.get('z'))})")
    return "\n".join(lines)


def _sensor_window_block(sw: dict | None) -> str:
    """All-point window stats attached to an FDD 'why at this time' question."""
    if not sw or not sw.get("stats"):
        return ""
    start, end = sw.get("start") or "", sw.get("end") or ""
    lines = [
        "\n--- All sensors on this unit (window stats) ---",
        f"  period: {start} → {end}",
    ]
    for s in sw["stats"]:
        unit = f" {s['unit']}" if s.get("unit") else ""
        lines.append(
            f"  {s.get('dis', s.get('topic_id'))}: "
            f"min={_fmt(s.get('min_value'))} "
            f"max={_fmt(s.get('max_value'))} "
            f"mean={_fmt(s.get('mean_value'))} "
            f"std={_fmt(s.get('std_value'))} "
            f"last={_fmt(s.get('last_value'))}{unit} (n={s.get('n', 0)})"
        )
    return "\n".join(lines)


def _window_stats_block(
    window_stats: list[dict],
    dis_by_id: dict[int, tuple[str, str]],
) -> str:
    if not window_stats:
        return "  (timeseries window stats not available)"
    lines: list[str] = []
    for s in window_stats:
        tid = s["topic_id"]
        dis, unit = dis_by_id.get(tid, (str(tid), ""))
        unit_str = f" {unit}" if unit else ""
        lines.append(
            f"  {dis}: "
            f"min={_fmt(s.get('min_value'))} "
            f"max={_fmt(s.get('max_value'))} "
            f"mean={_fmt(s.get('mean_value'))} "
            f"std={_fmt(s.get('std_value'))}"
            f"{unit_str} (n={s.get('n', 0)})"
        )
    return "\n".join(lines)


# ── intent-level context + instruction builders ───────────────────────────────

def _cross_equipment_block(ctx: list[dict]) -> str:
    """Upstream unit's SUSTAINED supply-side condition per fault-event window.

    Shows the window MEAN only (paired with its setpoint sibling elsewhere in the
    list) — the sustained condition is what decides whether the upstream unit
    contributed. Transient min/max extremes of a contextual unit invite
    over-attribution, so they are grounded (accepted if echoed) but not spotlighted.
    """
    if not ctx:
        return ""
    lines = [
        "\n--- Cross-Equipment Context (upstream unit — SUSTAINED mean over the fault) ---"
    ]
    for c in ctx:
        if c.get("mean_value") is None:
            continue
        unit = f" {c['unit']}" if c.get("unit") else ""
        lines.append(
            f"  [{c['equipment']} event {c['event_id']}] {c['dis']}: "
            f"mean={_fmt(c['mean_value'])}{unit}"
        )
    return "\n".join(lines)


def _context_block(
    result: RetrievalResult,
    window_stats: list[dict],
    dis_by_id: dict[int, tuple[str, str]],
) -> str:
    intent = result.path
    rows = result.rds_rows
    docs = result.retrieved_docs

    if intent in (Intent.POINT_VALUE, Intent.STATS):
        # Internal identifiers/counts the model would otherwise echo verbatim
        # (and the guard would then flag as ungrounded numbers).
        _internal = {"topic_id", "n", "log_id", "property_id", "equipment_id"}
        metric = result.params.get("dis")
        lines = [f"--- Sensor Data{f' ({metric})' if metric else ''} ---"]
        # Window summaries carry no timestamps, and a chart request replaces the
        # question text with a generic header — so state the period explicitly here,
        # or the caption complains it lacks the time window. Dates only (the guard
        # skips date tokens); a single-instant query (start==end) needs no period.
        start, end = result.params.get("start"), result.params.get("end")
        if start and end and start[:10] != end[:10]:
            lines.append(f"  period: {start[:10]} to {end[:10]}")
        for row in rows:
            for k, v in row.items():
                if k in _internal:
                    continue
                display = _ts(v) if hasattr(v, "strftime") else v
                lines.append(f"  {k}: {display}")
        return "\n".join(lines)

    if intent == Intent.SETPOINT_COMPLIANCE:
        lines = ["--- Setpoint Compliance ---"]
        for row in rows:
            for k, v in row.items():
                lines.append(f"  {k}: {v}")
        return "\n".join(lines)

    if intent == Intent.FAULT_LOOKUP:
        lines = ["--- Fault Events ---"]
        for e in rows:
            name = e.get("short_fault_name") or e.get("fault_id", "?")
            lines.append(
                f"  event_id={e['event_id']}  {e['fault_id']} ({name})"
                f"  start={_ts(e.get('start_time'))}  dur={_fmt(e.get('dur_min'))} min"
            )
        if not rows:
            lines.append("  No fault events found.")
        lines.append(f"\n  Total events: {len(rows)}")
        return "\n".join(lines)

    if intent == Intent.EQUIPMENT_INFO:
        lines = ["--- Equipment / Point Information ---"]
        for doc in docs:
            p = doc.payload
            name = p.get("name") or p.get("equipment_name") or p.get("dis") or "?"
            lines.append(f"  {name}")
            for field in ("type", "floor", "zone", "description"):
                if p.get(field) is not None:
                    lines.append(f"    {field}: {p[field]}")
            if p.get("child_equipment_ids"):
                lines.append(f"    child equipment IDs: {p['child_equipment_ids']}")
            if p.get("unit"):
                lines.append(f"    unit: {p['unit']}")
        return "\n".join(lines)

    if intent == Intent.FDD_FAULT_EXPLAIN:
        parts = [
            "--- Fault Event(s) ---",
            _fault_events_block(rows),
            "\n--- First-Deviation Order (correlator) ---",
            _correlation_block(result.params.get("correlation", [])),
            "\n--- Timeseries Window Stats ---",
            _window_stats_block(window_stats, dis_by_id),
        ]
        cross = _cross_equipment_block(result.params.get("cross_equipment", []))
        if cross:
            parts.append(cross)
        sw = _sensor_window_block(result.params.get("sensor_window"))
        if sw:
            parts.append(sw)
        return "\n".join(parts)

    return "--- No structured data available ---"


def _attachment_block(result: RetrievalResult) -> str:
    """Facts from leftover cues (primary + attachment routing)."""
    blocks = result.params.get("attachment_data") or []
    if not blocks:
        return ""
    lines = ["\n--- Additional facts the user also asked for ---"]
    for block in blocks:
        lines.append(f"  [{block.get('intent', '?')}]")
        grounded = block.get("grounded") or []
        if not grounded:
            if block.get("sufficiency") == "decline":
                lines.append("    (not found)")
            continue
        for g in grounded:
            unit = f" {g['unit']}" if g.get("unit") else ""
            lines.append(f"    {g['label']}: {g['value']}{unit}")
    return "\n".join(lines)


def _intent_instruction(result: RetrievalResult) -> str:
    intent = result.path
    sufficiency = result.sufficiency

    # Chart questions ("plot X", "chart X") render a time-series chart in the UI
    # alongside the answer. Without this note the model reads "plot" literally and
    # refuses ("I cannot plot..."); tell it the chart is shown and to summarise.
    chart_note = ""
    if result.params.get("wants_chart") and intent in (
        Intent.POINT_VALUE,
        Intent.STATS,
        Intent.SETPOINT_COMPLIANCE,
    ):
        chart_note = (
            "IMPORTANT: The application has ALREADY rendered a time-series chart of "
            "this exact data next to your reply — the plot exists and the user can see "
            "it. Your job is only to caption it. Do NOT say you cannot plot, chart, or "
            "visualise; do NOT say you lack the timeseries or need raw data points. In "
            "1-2 sentences, state the metric with its unit, its mean and range, and the "
            "period (shown as `period:` in RETRIEVED DATA), using only values from "
            "RETRIEVED DATA. Never ask for the time window — it is the `period` line. "
            "Refer to the metric by name — do not mention the topic_id, the number of "
            "data points, or the number of days.\n\n"
        )

    if intent == Intent.FDD_FAULT_EXPLAIN:
        if result.params.get("cross_equipment_question"):
            prefix = (
                "Note: this question asks whether an UPSTREAM unit contributed to a fault "
                "on a DOWNSTREAM unit. The fault event(s) belong to the downstream unit; "
                "the CROSS-EQUIPMENT CONTEXT section reports the upstream unit's supply "
                "conditions during each fault window. Compare them: state whether the "
                "upstream conditions could explain the downstream fault, note any "
                "per-event differences (e.g. upstream recovered but the fault persisted), "
                "and do NOT attribute the fault solely to one unit unless the data clearly "
                "supports it — hedge and recommend inspecting both sides.\n"
                "Judge the upstream unit on its SUSTAINED performance: compare its MEAN "
                "over the window to its setpoint. A mean at or near setpoint means the "
                "upstream was adequate — rule it out as the primary cause even if brief "
                "min/max excursions occurred. Only a mean held away from setpoint is "
                "evidence the upstream genuinely contributed.\n\n"
            )
            return prefix + _FDD_INSTRUCTION
        prefix = ""
        if sufficiency == Sufficiency.SUGGESTIVE:
            prefix = (
                "Note: fault context documents were not retrieved — base your answer on "
                "the fault event data and correlator only. Hedge uncertainty explicitly.\n\n"
            )
        if result.params.get("sensor_window") and result.params.get("wants_chart"):
            prefix += (
                "A time-series chart of every sensor on this unit is shown next to "
                "your reply. Use the All sensors window-stats table (and the named "
                "instant reading if present) as evidence. Do not invent traces.\n\n"
            )
        elif result.params.get("sensor_window"):
            prefix += (
                "Window stats for every sensor on this unit are in RETRIEVED DATA. "
                "Do not say you plotted a chart — the user will be asked if they "
                "want graphs after this answer.\n\n"
            )
        return prefix + _FDD_INSTRUCTION

    if intent == Intent.FAULT_LOOKUP:
        agg = result.params.get("aggregation")
        if agg == "count":
            return (
                "State the total fault event count from the 'Total events' line in "
                "RETRIEVED DATA. Use that exact number — do not summarise by fault "
                "type or cite duration subtotals."
            )
        if agg == "total":
            return (
                "State the total fault duration in minutes using only the retrieved "
                "data. Include each event's duration if listed."
            )
        return (
            "State the fault event count, each event's duration, and the total duration "
            "using only the retrieved data."
        )

    if intent in (Intent.POINT_VALUE, Intent.STATS):
        return (
            "Answer the question directly using only the values from RETRIEVED DATA. "
            "State the value, unit, and timestamp or period clearly."
        )

    if intent == Intent.SETPOINT_COMPLIANCE:
        return (
            "State whether readings were within or outside the setpoint bounds. "
            "Report count, total, and percentage using only retrieved data."
        )

    if intent == Intent.EQUIPMENT_INFO:
        return "Describe the equipment and its relationships using only the retrieved data."

    return "Answer the question using only the retrieved data."


def _attachment_instruction(result: RetrievalResult) -> str:
    names = result.params.get("attachments") or []
    if not names:
        return ""
    if names == ["sensor_window"] or set(names) <= {"sensor_window", "point_value"}:
        if result.params.get("wants_chart"):
            return (
                "\n\nUse the All sensors table and the instant reading (if present) "
                "as evidence for why the named value occurred. A chart of those "
                "traces is already shown. Do not invent series."
            )
        return (
            "\n\nUse the All sensors table and the instant reading (if present) "
            "as evidence for why the named value occurred. Do not say you "
            "plotted a chart. Do not invent series."
        )
    listed = ", ".join(names)
    return (
        f"\n\nThe user also asked for: {listed}. State those values from the "
        "Additional facts section using only the numbers shown there. "
        "Do not start a second diagnosis."
    )


# ── public API ────────────────────────────────────────────────────────────────

def build(
    result: RetrievalResult,
    *,
    window_stats: list[dict] | None = None,
    dis_by_id: dict[int, tuple[str, str]] | None = None,
) -> tuple[str, str]:
    """Return (system_prompt, user_prompt) for a first-pass generation."""
    context = _context_block(result, window_stats or [], dis_by_id or {})
    attached = _attachment_block(result)
    if attached:
        context = f"{context}\n{attached}"
    instruction = _intent_instruction(result) + _attachment_instruction(result)
    # For chart requests the app renders the plot; handing the model the literal
    # "Plot X" question makes weaker models refuse ("I cannot plot"). Reframe it as a
    # caption task so the question's verb never triggers a refusal.
    wants_chart = result.params.get("wants_chart") and result.path in (
        Intent.POINT_VALUE,
        Intent.STATS,
        Intent.SETPOINT_COMPLIANCE,
    )
    header = "Chart caption request" if wants_chart else f"Question: {result.question}"
    user = f"{header}\n\nRETRIEVED DATA:\n{context}\n\n{instruction}"
    return _system(), user


def build_strict(
    result: RetrievalResult,
    *,
    window_stats: list[dict] | None = None,
    dis_by_id: dict[int, tuple[str, str]] | None = None,
) -> tuple[str, str]:
    """Return (strict_system_prompt, user_prompt) for a hallucination-guard retry."""
    _, user = build(result, window_stats=window_stats, dis_by_id=dis_by_id)
    return _system(strict=True), user


# Concise mode: caps the free-text fields so the diagnosis keeps its accuracy-
# defining content (root-cause ranking, grounded numbers, checks) but drops the
# verbose prose that dominates output tokens (and thus wall-clock).
_CONCISE_ADDENDUM = """\

CONCISE MODE: Keep every field to a single short clause (no sentences longer than
~12 words). 2-3 ranked root causes and up to 4 priority checks — cover the distinct
failure modes a technician would actually check, not just the top one. Always state
the fault event count and total duration when the data provides them. Omit data_gaps
unless a sensor genuinely needed for the diagnosis is missing. Do not repeat values
across fields.\
"""


def build_structured(
    result: RetrievalResult,
    *,
    window_stats: list[dict] | None = None,
    dis_by_id: dict[int, tuple[str, str]] | None = None,
    strict: bool = False,
    concise: bool = False,
) -> tuple[str, str]:
    """Return (system_prompt, user_prompt) for schema-constrained FDD generation.
    The model fills DIAGNOSIS_SCHEMA; `strict=True` adds the verbatim-number rule for
    the hallucination-guard retry; `concise=True` caps field length (latency A/B)."""
    context = _context_block(result, window_stats or [], dis_by_id or {})
    system = _system(strict=strict)
    instruction = _STRUCTURED_INSTRUCTION + (_CONCISE_ADDENDUM if concise else "")
    user = (
        f"Question: {result.question}\n\nRETRIEVED DATA:\n{context}\n\n"
        f"{instruction}"
    )
    return system, user


def render_diagnosis(d: dict) -> str:
    """Public wrapper for rendering a DIAGNOSIS_SCHEMA object to 5-step prose."""
    return _render_diagnosis(d)
