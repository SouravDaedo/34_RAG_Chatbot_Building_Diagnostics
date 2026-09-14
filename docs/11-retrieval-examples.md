# Retrieval Examples (recorded output)

> Reproduce (in-container — no host uv, no env prefix):
> `docker compose --env-file config/.env run --rm backend python scripts/retrieval_examples.py`
> (or on the host: `QDRANT_HOST=localhost uv run python scripts/retrieval_examples.py`)
>
> Run against the re-ingested collection (fastembed `all-MiniLM-L6-v2`, 384-dim) after
> the decoder reconciliation ([`09`](09-tagging-naming-convention.md)) and the
> torch→fastembed migration. Collection `building_diagnostics_knowledge_dev`.
> **Daily `ts_summary` chunks are no longer ingested** — the tables below were
> recorded when the collection still held 1,596 daily summaries (4 equipment +
> 57 point + **15 fault context + 81 fault guidance**). Every hit carries its
> RDS foreign keys in the payload. Re-run the script after a purge/re-ingest
> to refresh the tables.

## Results (top 3 per query)

### "supply air temperature on AHU_1-0"
| # | score | doc_type | match | RDS keys |
|---|-------|----------|-------|----------|
| 1 | 0.788 | ts_summary | AHU_1-0_Ret_airtemp | equipment_id=104, topic_id=106541 |
| 2 | 0.787 | ts_summary | AHU_1-0_Ret_airtemp | equipment_id=104, topic_id=106541 |
| 3 | 0.786 | ts_summary | AHU_1-0_Ret_airtemp | equipment_id=104, topic_id=106541 |

### "chilled water cooling coil valve command" — _exercises the ChwValve decoder fix_
| # | score | doc_type | match | RDS keys |
|---|-------|----------|-------|----------|
| 1 | 0.735 | ts_summary | AHU_1-0_ChwValve_cmd | equipment_id=104, topic_id=106546 |
| 2 | 0.732 | ts_summary | AHU_1-0_ChwValve_cmd | equipment_id=104, topic_id=106546 |
| 3 | 0.730 | ts_summary | AHU_1-0_ChwValve_cmd | equipment_id=104, topic_id=106546 |

### "VAV box zone temperature"
| # | score | doc_type | match | RDS keys |
|---|-------|----------|-------|----------|
| 1 | 0.705 | ts_summary | VAV_1-1_Box_airtemp | equipment_id=105, topic_id=106558 |
| 2 | 0.704 | ts_summary | VAV_1-1_Box_airtemp | equipment_id=105, topic_id=106558 |
| 3 | 0.703 | ts_summary | VAV_1-1_Box_airtemp | equipment_id=105, topic_id=106558 |

### "outside air damper position" — _compound point name (damper-pos)_
| # | score | doc_type | match | RDS keys |
|---|-------|----------|-------|----------|
| 1 | 0.694 | point | outside air damper position | equipment_id=104, topic_id=106548 |
| 2 | 0.656 | point | damper position | equipment_id=106, topic_id=106579 |
| 3 | 0.650 | point | damper position | equipment_id=105, topic_id=106566 |

### "CO2 concentration in the zone" — _ppm / air-quality point_
| # | score | doc_type | match | RDS keys |
|---|-------|----------|-------|----------|
| 1 | 0.563 | point | box CO2 concentration (ppm) | equipment_id=106, topic_id=106582 |
| 2 | 0.550 | point | box CO2 concentration (ppm) | equipment_id=105, topic_id=106569 |
| 3 | 0.540 | point | box CO2 concentration (ppm) | equipment_id=107, topic_id=106595 |

### "economizer status on the air handling unit" — _binary status point_
| # | score | doc_type | match | RDS keys |
|---|-------|----------|-------|----------|
| 1 | 0.656 | point | economiser status | equipment_id=104, topic_id=106555 |
| 2 | 0.505 | point | outside air damper command | equipment_id=104, topic_id=106547 |
| 3 | 0.503 | point | supply fan status | equipment_id=104, topic_id=106556 |

### "discharge air temperature setpoint" — _setpoint vs sensor disambiguation_
| # | score | doc_type | match | RDS keys |
|---|-------|----------|-------|----------|
| 1 | 0.814 | point | discharge (supply) air temperature setpoint | equipment_id=104, topic_id=106544 |
| 2 | 0.756 | ts_summary | AHU_1-0_Disc_airtemp-sp | equipment_id=104, topic_id=106544 |
| 3 | 0.751 | ts_summary | AHU_1-0_Disc_airtemp-sp | equipment_id=104, topic_id=106544 |

### "AHU supply air temperature hunting around setpoint" — _fault-flavoured trace_
| # | score | doc_type | match | RDS keys |
|---|-------|----------|-------|----------|
| 1 | 0.718 | ts_summary | AHU_1-0_Disc_airtemp-sp | equipment_id=104, topic_id=106544 |
| 2 | 0.718 | ts_summary | AHU_1-0_Disc_airtemp-sp | equipment_id=104, topic_id=106544 |
| 3 | 0.717 | ts_summary | AHU_1-0_Disc_airtemp-sp | equipment_id=104, topic_id=106544 |

### "explain the AHU-1 supply air temperature fault" — _retrieve fault context doc_
| # | score | doc_type | match | RDS keys |
|---|-------|----------|-------|----------|
| 1 | 0.719 | fault_context | SAT Hunting Detected | equipment_id=104, fault_id=ahu_0001 |
| 2 | 0.719 | fault_context | SAT Hunting Detected | equipment_id=104, fault_id=ahu_0001 |
| 3 | 0.686 | fault_context | ahu_0024 | equipment_id=104, fault_id=ahu_0024 |

### "what could cause supply air temperature hunting" — _troubleshooting guidance_
| # | score | doc_type | match | RDS keys |
|---|-------|----------|-------|----------|
| 1 | 0.671 | fault_guidance | SAT Hunting Detected | fault_id=ahu_0001 |
| 2 | 0.612 | fault_context | SAT Hunting Detected | equipment_id=104, fault_id=ahu_0001 |
| 3 | 0.611 | fault_context | SAT Hunting Detected | equipment_id=104, fault_id=ahu_0001 |

## What this shows

**Working well.** 7 of 8 queries return the right point. The decoder reconciliation is
visibly paying off:
- "chilled water **cooling coil** valve" lands `ChwValve_cmd` — the corrected
  "cooling-coil valve" phrasing matched.
- "outside air damper position" resolves the compound `OA_damper-pos` point as the #1
  hit, above the bare `Damper_position` points on the VAVs.
- "discharge air temperature **setpoint**" puts the setpoint point at #1 (0.814) — the
  decoder's "(supply)" enrichment and the `-sp` suffix both contribute.

**Fault retrieval works.** The two queries land the right doc types directly:
*"explain the AHU-1 supply air temperature fault"* returns the pre-built `fault_context`
docs for `ahu_0001` (SAT Hunting)
("explain the AHU-1 fault from this morning" → correct fault context doc). And
*"what could cause … hunting"* puts the `fault_guidance` (troubleshooting) doc at #1,
with the matching fault context docs just behind. Each carries `fault_id` (+`equipment_id`)
back to RDS.

**The known ranking limitation (historical).** Query 1 ("supply air
temperature") returned `Ret_airtemp` (return-air) daily summaries rather than the
`Disc_airtemp` (supply) point when `ts_summary` docs were still in the
collection. Two effects compounded:
1. The 1,596 near-identical daily-summary chunks **outnumbered** the 57 point chunks
   ~28:1, so summaries dominated the top-k for generic queries. Those docs are
   no longer ingested.
2. "supply air temperature" and "return air temperature" are semantically very close,
   so raw cosine similarity still may not separate the remaining `point` docs.

This is a **retrieval-ranking** problem, not an ingestion problem. The retrieval engine uses
query classification + `doc_type` filtering (route point-lookups to `point` docs,
fault questions to `fault_context`/`fault_guidance`) and re-ranking. The data and FKs
are all in place.

## Embedding backend note

These vectors come from **fastembed** (ONNX runtime), not sentence-transformers/torch.
Same model (`all-MiniLM-L6-v2`) and 384-dim output; fastembed uses a quantised ONNX
export so vectors are near-identical but not bit-for-bit equal to the torch version.
Retrieval quality is equivalent, and the dependency dropped ~2 GB (backend image
3.92 GB → 1.64 GB). See the migration rationale in the commit history / `pyproject.toml`.
