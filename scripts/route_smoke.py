"""Smoke-test the rules-first router over the eval question set.

    docker compose --env-file config/.env run --rm \
      -v "$PWD/backend:/app/backend" -v "$PWD/scripts:/app/scripts" \
      -v "$PWD/evaluation:/app/evaluation" \
      backend python scripts/route_smoke.py

Loads the eval questions, routes each, and prints the predicted intent +
confidence + key params. Where a question carries a `category`/`type`, we show it
next to the prediction so routing can be eyeballed against the expected category.
No fetching, no LLM — pure classification. Equipment vocab loads from the DB.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.retrieval.router import Router  # noqa: E402
from building_diagnostics.settings import get_settings  # noqa: E402

# eval category -> the intent we'd expect the router to choose (for eyeballing)
_EXPECTED = {
    "point_value": "point_value",
    "stats": "stats",
    "fault_count": "fault_lookup",
    "setpoint_compliance": "setpoint_compliance",
    "i_dont_know": "(any — decline decided at fetch)",
    "chart_correctness": "point_value",
    "data_sufficient": "fdd_fault_explain",
    "data_partial": "fdd_fault_explain",
    "data_insufficient": "fdd_fault_explain",
}


def _load_questions() -> list[dict]:
    path = Path(get_settings().eval_question_set)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[1] / path
    with path.open() as f:
        return json.load(f).get("questions", [])


def main() -> None:
    router = Router()
    questions = _load_questions()
    print(f"Routing {len(questions)} eval questions\n")
    agree = flagged = 0
    for q in questions:
        d = router.route(q["question"])
        cat = q.get("category", "")
        expected = _EXPECTED.get(cat, "?")
        hit = d.intent.value == expected
        agree += hit
        if d.needs_rewrite:
            flagged += 1
        mark = "✓" if hit else ("·" if "any" in expected else "✗")
        p = d.params
        bits = []
        if p.equipment_name:
            bits.append(p.equipment_name)
        if p.metric:
            bits.append(p.metric)
        if p.fault_phrase:
            bits.append(f"fault:{p.fault_phrase}")
        if p.raw_time:
            bits.append(p.raw_time)
        if p.aggregation:
            bits.append(f"agg:{p.aggregation}")
        rw = " [→rewrite]" if d.needs_rewrite else ""
        print(
            f"[{mark}] {q['id']:<10} {cat:<18} → {d.intent.value:<20} "
            f"c={d.confidence:<5}{rw}  {' | '.join(bits)}"
        )
    print(
        f"\nintent==expected: {agree}/{len(questions)} "
        f"(excludes i_dont_know, decided at fetch)  |  flagged for rewriter: {flagged}"
    )


if __name__ == "__main__":
    main()
