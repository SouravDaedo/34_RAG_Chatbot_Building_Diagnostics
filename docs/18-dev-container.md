# 18 — Dev container: the fast iterative loop

A long-lived `dev` container (service `dev`, container `building_diagnostics_dev`) for running
scripts/queries repeatedly **without** paying container-startup, model-load, and
DB-connection costs every time. Defined in `docker-compose.yml` under the `dev`
profile.

## Why it exists
Running work as `docker compose run --rm backend python scripts/<x>.py` spins up a
**fresh throwaway container per command**, which:
- re-imports fastembed/ONNX and **reloads (or re-downloads) the embedding model**
  every time (~10–60s), and
- pays a **~3s SSL connection setup** to RDS through the bastion tunnel on the
  first query.

The `dev` container loads the model **once** (cached on a named volume) and reuses
one RDS connection (see `building_diagnostics/db/rds.py`), so repeated runs are fast. Live code is
bind-mounted, so host edits take effect immediately — **no rebuild to test a change.**

## Start it
```bash
# brings up Qdrant, the SSH tunnel, and the dev container
docker compose --env-file config/.env --profile dev up -d dev db-tunnel qdrant
```
First start builds the backend image (installs deps incl. `google-genai`) and, on
the first embed, downloads the MiniLM model into the `building_diagnostics_model_cache` volume —
once. Subsequent starts reuse both.

## Use it
```bash
docker exec building_diagnostics_dev python scripts/engine_smoke.py                       # core set, end-to-end
docker exec building_diagnostics_dev python scripts/eval_retrieval.py                      # router-scored, core set
docker exec building_diagnostics_dev python scripts/eval_retrieval.py evaluation/expanded_tier1.json   # expanded set
docker exec building_diagnostics_dev python scripts/correlator_smoke.py                    # first-deviation orderings
docker exec building_diagnostics_dev python -u -c "import sys; sys.path.insert(0,'/app/backend'); from building_diagnostics.retrieval.engine import retrieve; print(retrieve('your question').path)"
```
Tips:
- Use `python -u` (or `flush=True`) — plain `print()` buffers when piped and looks
  hung.
- Output that streams line-by-line means it's working; a long silent gap usually
  means a slow query, not a crash.

## Consequences of leaving it up
- **Local only.** It lives on your machine; it is not shared and ships nothing.
  It is defined in `docker-compose.yml` under `--profile dev`.
- **Idle resource use:** ~a few hundred MB RAM (the loaded model) **and one RDS
  connection slot** held open through the tunnel (a side effect of connection reuse).
  One per developer is negligible; if everyone leaves one up, that's N connections
  against the shared RDS cap — worth knowing, not worth worrying about for a small team.
- **Runs your current working tree** (whatever branch is checked out), because code
  is bind-mounted — great for iterating, but it is not a clean-image run.
- **Does not auto-clean.** It persists until you stop it or Docker restarts/sleeps.

## Stop / rebuild
```bash
docker compose --profile dev down            # stops dev + tunnel + qdrant (keeps volumes)
docker rm -f building_diagnostics_dev                         # or just the dev container
docker compose --profile dev build dev        # rebuild after changing dependencies (pyproject/uv.lock)
```
The model cache survives `down` (named volume `building_diagnostics_model_cache`); `docker compose
down -v` would wipe it (and Qdrant) — re-download on next start.

## Notes
- The dev container is **dev-only** (`profiles: ["dev"]`); `docker compose up` for the
  real app (`backend`/`frontend`) never starts it.
- After editing `pyproject.toml`/`uv.lock`, rebuild so the image picks up new deps
  (the running container's venv is from the last build).
- Don't restart `db-tunnel` while a process in `building_diagnostics_dev` is mid-query — it kills the
  shared connection (`SSL SYSCALL error: EOF detected`).
