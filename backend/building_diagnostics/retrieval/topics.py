"""Resolve a canonical metric concept (from the router) to a real `topic_id`.

Topic `dis` names follow `{EQUIP}_{Section}_{point}` with `-sp` setpoint siblings,
e.g. `AHU_1-0_Disc_airtemp` (+ `_Disc_airtemp-sp`), `VAV_1-1_Box_airtemp`,
`AHU_1-0_ChwValve_cmd`, `AHU_1-0_OA_damper-pos`. We match the router's concept to
the right `dis` substring and return the sensor topic plus its setpoint sibling
(for setpoint-aware paths).

Driven off `equipment_details`/`topics` so it works on the test schema unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from building_diagnostics.db import queries

# concept -> ordered candidate dis substrings (lowercased). First match wins.
# `-sp` siblings are handled separately, so sensor matches exclude them.
_CONCEPT_DIS: dict[str, tuple[str, ...]] = {
    "supply_air_temp": ("disc_airtemp",),
    "zone_temp": ("box_airtemp",),
    "outside_air_temp": ("oa_airtemp",),
    "mixed_air_temp": ("mix_airtemp",),
    "chw_valve": ("chwvalve_cmd", "chwvalve"),
    "hw_valve": ("hwvalve_cmd", "hwvalve"),
    "damper": ("oa_damper-pos", "damper_position", "damper-pos", "damper"),
    "airflow": ("disc_airflow", "box_airflow"),
    "pressure": ("disc_air-pressure",),
    "co2": ("box_ppm", "ppm"),
    "fan": ("sf_status", "sf_speed"),
}


@dataclass
class ResolvedTopic:
    topic_id: int
    dis: str
    unit: str | None
    setpoint_topic_id: int | None = None
    setpoint_dis: str | None = None


def resolve_topic(equipment_id: int, concept: str) -> ResolvedTopic | None:
    """Best topic for (equipment, concept), or None if the equipment has no such
    point. The sensor is the non-`-sp` match; the `-sp` sibling (same prefix) is
    attached when present."""
    candidates = _CONCEPT_DIS.get(concept)
    if not candidates:
        return None
    topics = queries.topics_for_equipment(equipment_id)
    indexed = [(t, str(t["dis"]).lower()) for t in topics]

    for sub in candidates:
        # sensor = contains substring but is NOT itself a setpoint (`-sp`)
        sensor = next(
            (t for t, dis in indexed if sub in dis and not dis.endswith("-sp")), None
        )
        if not sensor:
            continue
        sensor_dis = str(sensor["dis"]).lower()
        sp = next(
            (t for t, dis in indexed if dis == sensor_dis + "-sp"), None
        )
        return ResolvedTopic(
            topic_id=sensor["topic_id"],
            dis=sensor["dis"],
            unit=sensor.get("unit"),
            setpoint_topic_id=sp["topic_id"] if sp else None,
            setpoint_dis=sp["dis"] if sp else None,
        )
    return None
