"""End-to-end smoke for the retrieval engine over the eval set.

    docker compose --env-file config/.env run --rm \
      -v "$PWD/backend:/app/backend" -v "$PWD/scripts:/app/scripts" \
      -v "$PWD/evaluation:/app/evaluation" \
      backend python scripts/engine_smoke.py

For each eval question: route → dispatch → RetrievalResult, then print the path,
source, sufficiency and the primary grounded value. For Tier-1 questions with a
numeric `sql_expected`, compare the engine's primary grounded value to it (within
the question's tolerance) — an early end-to-end retrieval-accuracy signal and the
precursor to the Phase-3 router-scored harness.

Pure retrieval — no LLM generation. Needs RDS (tunnel) + Qdrant.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.retrieval.engine import Engine  # noqa: E402
from building_diagnostics.retrieval.result import Sufficiency  # noqa: E402
from building_diagnostics.settings import get_settings  # noqa: E402


def _load() -> list[dict]:
    path = Path(get_settings().eval_question_set)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[1] / path
    return json.loads(path.read_text()).get("questions", [])


def _primary(result) -> float | None:
    return float(result.grounded_values[0].value) if result.grounded_values else None


def main() -> None:
    print("loading engine…", flush=True)
    engine = Engine()
    questions = _load()
    print(f"routing {len(questions)} questions:\n", flush=True)
    t1_checked = t1_match = 0

    for q in questions:
        try:
            r = engine.retrieve(q["question"])
        except Exception as exc:  # never die silently on one bad question
            print(f"{q['id']:<10} ERROR: {type(exc).__name__}: {exc}", flush=True)
            continue
        gv = _primary(r)
        gv_str = f"{gv:g}" if gv is not None else "—"
        ndoc, nrow = len(r.retrieved_docs), len(r.rds_rows)

        # Tier-1 value check against known sql_expected (numeric, non-zero entity).
        verdict = ""
        if q.get("tier", 1) == 1:
            exp = str(q.get("sql_expected", "")).strip()
            is_idk = q.get("category") == "i_dont_know"
            if is_idk:
                ok = r.sufficiency == Sufficiency.DECLINE
                verdict = "DECLINE✓" if ok else "DECLINE✗"
                t1_checked += 1
                t1_match += ok
            elif exp and exp != "0":
                try:
                    e = float(exp)
                    tol = float(q.get("sql_tolerance", 0.5))
                    if gv is not None:
                        ok = abs(gv - e) <= max(tol, abs(e) * 0.02)
                        verdict = f"{'MATCH' if ok else 'MISS'}({gv:g}/{e:g})"
                        t1_checked += 1
                        t1_match += ok
                    else:
                        verdict = f"MISS(—/{e:g})"
                        t1_checked += 1
                except ValueError:
                    pass

        print(
            f"{q['id']:<10} {q.get('category',''):<18} {r.path.value:<18} "
            f"{r.source.value:<7} {r.sufficiency.value:<12} "
            f"docs={ndoc} rows={nrow} val={gv_str:<8} {verdict}",
            flush=True,
        )

    print(f"\nTier-1 value/decline check: {t1_match}/{t1_checked} matched", flush=True)


if __name__ == "__main__":
    main()
