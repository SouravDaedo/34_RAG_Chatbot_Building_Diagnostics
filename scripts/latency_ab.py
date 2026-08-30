"""A/B latency test: verbose vs concise FDD generation (Tier 2).

    docker exec building_diagnostics_dev python scripts/latency_ab.py [N]

For the first N tier-2 fault-explanation dev questions, generate the diagnosis
under both the default (verbose) and concise FDD modes, reporting latency,
output tokens, and key-concept coverage. Full answers for both variants are
printed so an LLM-as-judge can score accuracy against each question's rubric.

Makes 2 real LLM calls per question — costs money. Default N=4.
"""

from __future__ import annotations

import json
import statistics as st
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.generation import cost  # noqa: E402
from building_diagnostics.generation.engine import generate  # noqa: E402
from building_diagnostics.retrieval.engine import retrieve  # noqa: E402


def _coverage(answer: str, concepts: list[str]) -> int:
    a = answer.lower()
    return sum(1 for c in concepts if c.lower() in a)


def _run(result, concise: bool):
    cost.reset()
    t = time.perf_counter()
    resp = generate(result, concise=concise)
    dt = time.perf_counter() - t
    out_tok = sum(r["output_tokens"] for r in cost.summary()["rows"])
    return resp, dt, out_tok


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 4
    path = Path(__file__).resolve().parents[1] / "evaluation" / "dev_questions.json"
    # Tier-2 questions are the FDD fault-explanation set (data_sufficient/partial/
    # insufficient). concise mode only affects the FDD structured path.
    qs = [q for q in json.loads(path.read_text())["questions"] if q.get("tier") == 2][:n]

    print(f"A/B — verbose vs concise FDD generation ({len(qs)} questions)\n", flush=True)
    rows = []
    for q in qs:
        result = retrieve(q["question"])
        kc = q.get("key_concepts", [])
        v, vdt, vtok = _run(result, concise=False)
        c, cdt, ctok = _run(result, concise=True)
        vcov, ccov = _coverage(v.answer, kc), _coverage(c.answer, kc)
        rows.append((q["id"], vdt, cdt, vtok, ctok, vcov, ccov, len(kc)))

        print("=" * 72, flush=True)
        print(f"{q['id']}: {q['question']}")
        if q.get("ground_truth"):
            print(f"\nGROUND TRUTH: {q['ground_truth']}")
        if q.get("sql_expected"):
            print(f"SQL EXPECTED: {q['sql_expected']}")
        if q.get("scoring_guidance"):
            print(f"\nSCORING RUBRIC:\n{q['scoring_guidance']}")
        print(f"\n--- VERBOSE  {vdt:5.1f}s  {vtok:>4} out-tok  concepts {vcov}/{len(kc)}  grounding_ok={v.grounding_ok} retries={v.retry_count} ---")
        print(v.answer)
        print(f"\n--- CONCISE  {cdt:5.1f}s  {ctok:>4} out-tok  concepts {ccov}/{len(kc)}  grounding_ok={c.grounding_ok} retries={c.retry_count} ---")
        print(c.answer)
        print(flush=True)

    print("=" * 72)
    print(f"{'id':<12}{'verb_s':>8}{'conc_s':>8}{'v_tok':>7}{'c_tok':>7}{'v_cov':>7}{'c_cov':>7}")
    print("-" * 72)
    for qid, vdt, cdt, vtok, ctok, vcov, ccov, k in rows:
        print(f"{qid:<12}{vdt:>8.1f}{cdt:>8.1f}{vtok:>7}{ctok:>7}{f'{vcov}/{k}':>7}{f'{ccov}/{k}':>7}")

    v_lat = [r[1] for r in rows]
    c_lat = [r[2] for r in rows]
    print(
        f"\nmedian latency  verbose {st.median(v_lat):.1f}s  concise {st.median(c_lat):.1f}s"
        f"  ({(1 - st.median(c_lat)/st.median(v_lat))*100:.0f}% faster)"
    )
    print(
        f"mean out-tokens verbose {st.mean(r[3] for r in rows):.0f}  concise {st.mean(r[4] for r in rows):.0f}"
    )
    tot_k = sum(r[7] for r in rows)
    print(
        f"concept coverage verbose {sum(r[5] for r in rows)}/{tot_k}  "
        f"concise {sum(r[6] for r in rows)}/{tot_k}"
    )


if __name__ == "__main__":
    main()
