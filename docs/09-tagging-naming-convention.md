# Tagging & Naming Convention (authoritative reference)

> Retained as diffable markdown so it can serve as the **source of truth** for decoding
> VOLTTRON point names and for how points link to the FDD rules.
>
> Companion ground-truth assets (committed): `docs/assets/required_tags_per_point.csv`,
> `docs/assets/required_tags_per_equipment_type.csv`.

## Why this matters for Building Diagnostics Assistant

Tagging links each raw building point to a **standard name** so fault-detection rules
can resolve which columns to use. The pipeline:

1. **Tags** describe a point (`discharge`, `air`, `temp`, `ahu`, …).
2. Tag-based rules (`include_tags` / `exclude_tags` → `label`) map the point to a
   **standard name** (e.g. `Disc_airtemp`, `Mix_airtemp`).
3. The standard name is stored in **`topics.dis`**.
4. The **FDD pipeline uses `topics.dis` as the dataframe column name** when running
   fault rules (e.g. a rule references `ahu_001_Disc_airtemp`).

**Consequences for our code:**
- `topics.dis` is the join key between a fault rule's expected point and a real
  `topic_id`. This is how we resolve `fault_logs.point_name` strings (the
  `fault_logs.topic_ids` array is empty) — map the fault's point to a standard name,
  then to `topics.dis` → `topic_id`. See [`06-real-schema.md`](06-real-schema.md).
- Our point-name decoder (`backend/building_diagnostics/ingestion/chunks.py::describe_point`) is built
  directly from the code tables below.

## Naming hierarchy

```
{Equipment}_{Uniq_ID}_{Point}_{Unit}
```

Examples: `VAV_2-21_Box_airtemp`, `AHU_2A-1_Box_airtemp`, `AHU_1-0_Disc_airtemp`.

- **Uniq_ID** — numeric/alphanumeric id per equipment, dash-separated. First part can
  encode floor: `R` = roof, `B1` = basement level 1.
- Segments split on `_`; sub-tokens within a segment split on `-`.

## Equipment type codes

| Code | Meaning | | Code | Meaning |
|---|---|---|---|---|
| Build | Building | | COMP | Compressor |
| CWP | Condenser water plant | | PIU | Parallel induction unit |
| CT | Cooling tower | | CHW | Chilled water system |
| ERU | Energy recovery unit | | HW | Hot water system |
| AHU | Air handling unit | | Boil | Boiler system |
| Zone | Zone | | ATU | Air-terminal unit (VAV) |
| VAV | Air-terminal unit (VAV) | | | |

## Point / position codes

**Generic & structure:** `Gen` generic · `Box` box · `Duct` duct

**Fans:** `F` general · `SF` supply · `RF` return air · `MF` mixed air · `OAF` outside air · `ExhF` exhaust

**Dampers:** `OAD` outside air damper · `RD` return air damper · `Damper` damper

**Valves:** `Valve` · `IsoValve` isolation · `ChwValve` **cooling-coil valve** · `Hwvalve` **heating hot-water valve** · `DX` direct-expansion

**Coils:** `Coil` · `ClgCoil` cooling coil · `Coil-hotWaterHeating` · `Coil-elecHeating`

**Air stream / position:** `Ent` entering · `Lvg` leaving · `Mix` mixed · `Sup` supply · `Ret` return · `Exh` exhaust · `OA` outside air · `Disc` discharge · `Exh-Ent` · `Exh-Lvg` · `OA-Ent` · `OA-Lvg`

**Chilled / hot water:** `HW` hot water · `ChwEnt` / `ChwLvg` chilled water entering/leaving · `HwEnt` / `HwLvg` hot water entering/leaving

**Condenser / cooling tower:** `Cond` · `Cond-Ent` / `Cond-Lvg` · `CT-Ent` / `CT-Lvg` · `CT-Basin`

**Mechanical / refrigeration:** `Pump` · `Evap` evaporator · `Suc` suction

**Control & other:** `Econ` economizer · `VFD` variable frequency drive · `Clg-cmd` cooling control · `Ctrl` control point · `Heatwheel` · `Freeze`

## Unit / measurement type codes

| Code | Meaning | | Code | Meaning |
|---|---|---|---|---|
| status | Status sensor point | | airtemp | Air temperature (dry bulb) |
| airflow | Airflow | | airtemp-sp | Air temperature setpoint |
| stat-alarm | Binary status alarm | | airtemp-wb | Air temperature (wet bulb) |
| waterflow | Water flow | | humidity | Humidity |
| refrigflow | Refrigerant flow | | suc-pressure | Suction pressure |
| refrigpressure | Refrigerant pressure | | dis-pressure | Discharge pressure |
| air-pressure | Air pressure | | diff-pressure | Differential pressure |
| air-pressure-sp | Air pressure setpoint | | occ-heat-sp | Occupied heating setpoint |
| water-delta-pressure | Water differential pressure | | occ-cool-sp | Occupied cooling setpoint |
| valve-pos | Valve position | | unocc-heat-sp | Unoccupied heating setpoint |
| damper-pos | Damper position | | unocc-cool-sp | Unoccupied cooling setpoint |
| pos | Position | | pressure-sp | Pressure setpoint |
| damper-cmd | Damper command | | min-airtemp-sp | Min air temp setpoint |
| ppm | PPM (e.g. CO₂) | | max-airtemp-sp | Max air temp setpoint |
| min-ppm-sp | Min CO₂ PPM setpoint | | number | Numeric value |
| coiltemp | Coil temperature | | speed | Speed sensor |
| watertemp | Water temperature | | speed-cmd | Speed command |
| watertemp-sp | Water temperature setpoint | | speed-cmd-enable | Speed command enable |

Additional unit codes: `enable-cmd` enable command · `run-sensor` run sensor ·
`cmd` command (controller action) · `enable` on/off enable · `heat-run` heat run (on/off) ·
`heat-cmd` heat command (on/off) · `sig` signal (measured value) · `frac` fraction ·
`eff-occup` binary occupied vs unoccupied state.

> Note on our dev building: the standard names use the compact forms `occ-coolsp` /
> `occ-heatsp` (rather than `occ-cool-sp`), and `min-frac-sp` / `min-airflow-sp` /
> `max-airflow-sp`. Our decoder composes these from sub-tokens, so both spellings work.

## How our decoder maps to this (reconciliation notes)

`describe_point()` in `chunks.py` was rebuilt from these tables. Corrections applied
vs the earlier reverse-engineered version:

- `ChwValve` → "chilled water **cooling-coil** valve" (was "chilled water valve") — it
  is specifically the cooling-coil valve. `HwValve` → "hot water heating-coil valve".
- Compound segments now decode correctly (`damper-cmd`, `air-pressure-sp`,
  `min-frac-sp`, `occ-coolsp`, `eff-occup`, …) by splitting on `-` and composing.
- Added the full code families (coils, condenser, cooling tower, refrigeration,
  `Sup`/`Ent`/`Lvg`/`Exh`, all fans/dampers/valves) so other equipment types decode
  for other equipment types.

**Validated** against all 57 standard names in `required_tags_per_point.csv` — every
point decodes to clean natural language.

## Database tables involved

- `tag` — master list of tag names (`ahu`, `discharge`, `air`, `temp`, …).
- `topic_tag` — links each topic to one or more tags (`topic_id`, `tag_id`).
- `topics` — holds `topic_name`, `dis` (the standard name used by fault modules).

## Required-tags ground truth (committed CSVs)

- **`required_tags_per_equipment_type.csv`** — the tag vocabulary that defines each
  equipment type (AHU: 26 tags, VAV: 23 tags).
- **`required_tags_per_point.csv`** — every canonical point mapped to its required tag
  set, e.g. `AHU_1-0_Disc_airtemp → ahu,air,discharge,sensor,temp`. This file is
  **exactly our dev building**: 18 AHU points + 3×13 VAV points = **57 points across 4
  equipment**, matching the sample ingestion output one-for-one.
