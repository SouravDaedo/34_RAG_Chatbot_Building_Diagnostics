"""Row -> natural-language chunk builders + Qdrant payload assembly (real schema).

Every chunk's payload carries the real RDS foreign keys (equipment_id and/or
topic_id) so each Qdrant document links back to PostgreSQL. Qdrant is a derived
cache; these IDs are how precise lookups are rebuilt at query time.

Point ids are deterministic UUID5s so re-running ingestion upserts (never
duplicates) and the three doc types can never collide in one collection.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

# Fixed namespace so chunk ids are stable across runs.
_NS = uuid.UUID("a71a0000-0000-4000-8000-000000000001")


@dataclass
class Chunk:
    id: str                       # deterministic UUID5
    text: str                     # natural-language text to embed
    payload: dict[str, Any] = field(default_factory=dict)


def _uid(key: str) -> str:
    return str(uuid.uuid5(_NS, key))


# ── name / point decoding ────────────────────────────────────────────────────

# Source of truth: docs/09-tagging-naming-convention.md. Standard names follow
# {Equipment}_{UniqID}_{Point}_{Unit}.
_EQUIP_TYPES = {
    "AHU": "air handling unit",
    "VAV": "variable air volume terminal unit",
    "ATU": "air terminal unit",
    "FCU": "fan coil unit",
    "CHW": "chilled water system",
    "HW": "hot water system",
    "CT": "cooling tower",
    "CWP": "condenser water plant",
    "ERU": "energy recovery unit",
    "COMP": "compressor",
    "PIU": "parallel induction unit",
    "BOIL": "boiler system",
    "ZONE": "zone",
    "BUILD": "building",
}

# Standard-name code -> readable phrase, from the tagging convention's code
# tables (position/air-stream, fans, dampers, valves, coils, water circuits,
# control, and measurement/unit types). A name segment (split on '_') is looked
# up whole first; CamelCase codes with no '-' (e.g. ChwValve) MUST live here
# because the '-' sub-token fallback can't split them. Anything not found whole
# is split on '-' and decoded token-by-token, so compounds like 'damper-cmd' or
# 'air-pressure-sp' compose from their parts without needing explicit entries.
_PHRASES = {
    # position / air stream
    "OA": "outside air", "RA": "return air", "Ret": "return air",
    "Mix": "mixed air", "Disc": "discharge (supply) air", "Sup": "supply air",
    "SA": "supply air", "Exh": "exhaust air", "Ent": "entering", "Lvg": "leaving",
    # generic / structure
    "Gen": "general", "Box": "box", "Duct": "duct", "Zone": "zone",
    # fans
    "F": "fan", "SF": "supply fan", "RF": "return air fan", "MF": "mixed air fan",
    "OAF": "outside air fan", "ExhF": "exhaust fan", "fan": "fan",
    # dampers
    "OAD": "outside air damper", "RD": "return air damper",
    "Damper": "damper", "damper": "damper",
    # valves (ChwValve is the cooling-coil valve; Hwvalve the heating-coil valve)
    "Valve": "valve", "valve": "valve", "IsoValve": "isolation valve",
    "ChwValve": "chilled water cooling-coil valve",
    "HwValve": "hot water heating-coil valve", "DX": "direct-expansion valve",
    # coils
    "Coil": "coil", "ClgCoil": "cooling coil",
    "Coil-hotWaterHeating": "hot water heating coil",
    "Coil-elecHeating": "electric heating coil",
    # chilled / hot / condenser water circuits
    "Chw": "chilled water", "Hw": "hot water", "HW": "hot water",
    "ChwEnt": "chilled water entering", "ChwLvg": "chilled water leaving",
    "HwEnt": "hot water entering", "HwLvg": "hot water leaving",
    "Cond": "condenser", "CT": "cooling tower",
    # mechanical / control
    "Pump": "pump", "Evap": "evaporator", "Suc": "suction",
    "Econ": "economiser", "VFD": "variable frequency drive", "Ctrl": "control",
    "Clg": "cooling", "Heatwheel": "heat wheel", "Freeze": "freeze",
    "Reheat": "reheat",
    # measurement / unit types
    "airtemp": "air temperature", "airflow": "air flow",
    "coiltemp": "coil temperature", "watertemp": "water temperature",
    "humidity": "humidity", "pressure": "pressure", "air": "air",
    "temp": "temperature", "flow": "flow", "wb": "(wet bulb)",
    "ppm": "CO2 concentration (ppm)", "co2": "CO2", "frac": "fraction",
    "status": "status", "stat": "status", "alarm": "alarm", "sensor": "sensor",
    "speed": "speed", "pos": "position", "position": "position",
    "cmd": "command", "sig": "signal", "number": "value", "run": "run",
    # setpoints / occupancy state
    "sp": "setpoint", "occ": "occupied", "unocc": "unoccupied",
    "coolsp": "cooling setpoint", "heatsp": "heating setpoint",
    "eff": "effective", "occup": "occupancy", "occupancy": "occupancy",
    "min": "minimum", "max": "maximum", "enable": "enable", "heat": "heating",
}


def equipment_type(name: str) -> str:
    prefix = name.split("_", 1)[0].split("-", 1)[0].upper()
    return _EQUIP_TYPES.get(prefix, "equipment")


def _phrase(token: str) -> str | None:
    return _PHRASES.get(token) or _PHRASES.get(token.lower())


def describe_point(dis: str, equipment_name: str) -> str:
    """Decode a standard name to natural language per the tagging convention.

    'AHU_1-0_Disc_airtemp' -> 'discharge (supply) air temperature'. Segments are
    split on '_'; an unknown segment is split on '-' and its sub-tokens decoded.
    """
    tail = dis
    if dis.startswith(equipment_name):
        tail = dis[len(equipment_name):].lstrip("_-")
    words: list[str] = []
    for seg in tail.split("_"):
        if not seg:
            continue
        phrase = _phrase(seg)
        if phrase is None:
            phrase = " ".join(_phrase(t) or t for t in seg.split("-"))
        words.extend(phrase.split())
    # Collapse adjacent duplicate words, e.g. "outside air" + "air temperature".
    out: list[str] = []
    for w in words:
        if not out or out[-1] != w:
            out.append(w)
    return " ".join(out).strip() or dis


# ── chunk builders ───────────────────────────────────────────────────────────

def equipment_chunk(
    equipment: dict[str, Any],
    children: list[dict[str, Any]],
    points: list[dict[str, Any]],
) -> Chunk:
    name = equipment["name"]
    etype = equipment_type(name)
    floor = equipment.get("floor")
    zone = equipment.get("zone")

    where = f"on floor {floor}" if floor is not None else ""
    if zone is not None:
        where = (where + f" (zone {zone})").strip()
    serves = ""
    if children:
        serves = " It serves " + ", ".join(c["name"] for c in children) + "."

    point_phrases = ", ".join(
        f"{describe_point(p['dis'], name)} (topic_id={p['topic_id']}, {p.get('unit') or 'noUnits'})"
        for p in points
    )
    points_sentence = f" Monitored points: {point_phrases}." if point_phrases else ""

    text = f"{name} is an {etype} {where}.".replace("  ", " ").strip()
    text += serves + points_sentence

    return Chunk(
        id=_uid(f"equipment:{equipment['equipment_id']}"),
        text=text,
        payload={
            "doc_type": "equipment",
            "equipment_id": equipment["equipment_id"],
            "name": name,
            "type": etype,
            "floor": floor,
            "zone": zone,
            "space": equipment.get("space"),
            "parent_equipment": equipment.get("parent_equipment"),
            "property_id": (
                str(equipment["property_id"]) if equipment.get("property_id") else None
            ),
            "point_topic_ids": [p["topic_id"] for p in points],
            "child_equipment_ids": [c["equipment_id"] for c in children],
        },
    )


def point_chunk(point: dict[str, Any], equipment: dict[str, Any]) -> Chunk:
    name = equipment["name"]
    etype = equipment_type(name)
    desc = describe_point(point["dis"], name)
    unit = point.get("unit") or "noUnits"
    text = (
        f"{desc} on {name} (an {etype}). "
        f"Point '{point['dis']}' (topic_id={point['topic_id']}), measured in {unit}."
    )
    return Chunk(
        id=_uid(f"topic:{point['topic_id']}"),
        text=text,
        payload={
            "doc_type": "point",
            "topic_id": point["topic_id"],
            "equipment_id": equipment["equipment_id"],
            "equipment_name": name,
            "dis": point["dis"],
            "description": desc,
            "unit": point.get("unit"),
            "kind": point.get("kind"),
        },
    )


def _fmt(v: Any) -> str:
    """Compact number formatting for chunk text (drops trailing .0)."""
    if v is None:
        return "n/a"
    f = float(v)
    return str(int(f)) if f == int(f) else f"{f:.2f}".rstrip("0").rstrip(".")


def fault_context_chunk(
    fault: dict[str, Any],
    window: tuple[Any, Any],
    point_stats: list[dict[str, Any]],
    faulting_topic_id: int | None,
) -> Chunk:
    """Self-contained fault diagnostic doc (W4 deliverable).

    `fault` carries the fault_logs row joined to equipment + fault_information.
    `point_stats` is one row per related point: topic_id, dis, unit, n,
    min/max/mean/std/last (window aggregates, pre-fetched from `data`). The point
    flagged by `faulting_topic_id` is the one fault_logs.point_name resolved to.

    Everything the LLM needs to explain a historical fault is embedded here, so
    no live DB query is required at answer time.
    """
    name = fault["equipment_name"]
    etype = equipment_type(name)
    fault_id = fault["fault_id"]
    title = fault.get("long_fault_name") or fault.get("short_fault_name") or fault_id
    start, end = fault["start_time"], fault["end_time"]
    duration_min = None
    if start and end:
        duration_min = round((end - start).total_seconds() / 60)

    # Header sentence.
    when = f" Start: {start:%Y-%m-%d %H:%M} UTC." if start else ""
    dur = f" Duration: {duration_min} min." if duration_min is not None else ""
    head = f"{name} ({etype}) — {title} [{fault_id}].{when}{dur}"

    # Rule / root causes (degrades when no fault_information definition exists).
    if fault.get("fault_description"):
        head += f" Fault: {fault['fault_description']}"
    if fault.get("root_causes"):
        head += f" Likely root causes: {fault['root_causes']}"
    else:
        head += (
            f" No stored fault definition for {fault_id}; diagnose from the "
            "timeseries evidence below."
        )

    # Per-point timeseries evidence in the window.
    lines: list[str] = []
    related_ids: list[int] = []
    for s in point_stats:
        related_ids.append(s["topic_id"])
        flag = " (faulting point)" if s["topic_id"] == faulting_topic_id else ""
        unit = s.get("unit") or ""
        lines.append(
            f"{s['dis']} (topic_id={s['topic_id']}){flag}: "
            f"min {_fmt(s.get('min_value'))}, max {_fmt(s.get('max_value'))}, "
            f"mean {_fmt(s.get('mean_value'))}, std {_fmt(s.get('std_value'))}, "
            f"last {_fmt(s.get('last_value'))} {unit}".rstrip()
            + f" (n={s.get('n', 0)})."
        )
    evidence = ""
    if lines:
        evidence = " Timeseries in window — " + " ".join(lines)

    text = (head + evidence).replace("  ", " ").strip()

    return Chunk(
        id=_uid(f"fault:{fault['log_id']}"),
        text=text,
        payload={
            "doc_type": "fault_context",
            "fault_id": fault_id,
            "log_id": fault["log_id"],
            "equipment_id": fault["equipment_id"],
            "equipment_name": name,
            "fault_type": fault.get("short_fault_name") or fault_id,
            "start_time": f"{start:%Y-%m-%dT%H:%M:%S%z}" if start else None,
            "end_time": f"{end:%Y-%m-%dT%H:%M:%S%z}" if end else None,
            "duration_min": duration_min,
            "faulting_point_name": fault.get("point_name"),
            "faulting_topic_id": faulting_topic_id,
            "related_point_ids": related_ids,
            "has_definition": bool(fault.get("fault_description")),
            "property_id": (
                str(fault["property_id"]) if fault.get("property_id") else None
            ),
        },
    )


def fault_guidance_chunk(info: dict[str, Any]) -> Chunk:
    """One fault definition (fault_information row) as a troubleshooting doc.

    This is the in-DB equivalent of the brief's "troubleshooting guidance
    documents" — fault definition + stored root causes, embedded as text.
    """
    fault_id = info["fault_id"]
    long_name = info.get("long_fault_name") or info.get("short_fault_name") or fault_id
    short_name = info.get("short_fault_name") or long_name
    parts = [f"{long_name} [{fault_id}]."]
    if info.get("fault_description"):
        parts.append(info["fault_description"])
    if info.get("root_causes"):
        parts.append(f"Likely root causes and things to check: {info['root_causes']}")
    text = " ".join(parts).replace("  ", " ").strip()
    return Chunk(
        id=_uid(f"guidance:{fault_id}"),
        text=text,
        payload={
            "doc_type": "fault_guidance",
            "fault_id": fault_id,
            "short_fault_name": short_name,
            "long_fault_name": long_name,
        },
    )


def timeseries_summary_chunk(summary: dict[str, Any], point: dict[str, Any]) -> Chunk:
    """One daily min/max/mean/std summary for a point."""
    dis = point["dis"]
    unit = point.get("unit") or ""
    day = summary["day"]
    desc = point.get("description") or dis
    text = (
        f"{point.get('equipment_name', '')} {desc} ({dis}, topic_id={point['topic_id']}) "
        f"on {day:%Y-%m-%d}: min {summary['min_value']}, max {summary['max_value']}, "
        f"mean {summary['mean_value']}, std {summary['std_value']} {unit} "
        f"(over {summary['n']} readings)."
    ).replace("  ", " ")
    return Chunk(
        id=_uid(f"ts:{point['topic_id']}:{day:%Y%m%d}"),
        text=text,
        payload={
            "doc_type": "ts_summary",
            "topic_id": point["topic_id"],
            "equipment_id": point.get("equipment_id"),
            "dis": dis,
            "unit": point.get("unit"),
            "day": f"{day:%Y-%m-%d}",
            "min": float(summary["min_value"]) if summary["min_value"] is not None else None,
            "max": float(summary["max_value"]) if summary["max_value"] is not None else None,
            "mean": float(summary["mean_value"]) if summary["mean_value"] is not None else None,
            "std": float(summary["std_value"]) if summary["std_value"] is not None else None,
            "n": summary["n"],
        },
    )
