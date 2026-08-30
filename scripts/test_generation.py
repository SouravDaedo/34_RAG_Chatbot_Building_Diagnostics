"""Generation quality test — W6 benchmark against the Week 2 manual fault trace.

    docker exec building_diagnostics_dev python scripts/test_generation.py

Runs Building Diagnostics Assistant's full pipeline (retrieve → generate) against:

  1. The W2 BENCHMARK: the exact fault Building Diagnostics Assistant must reproduce — `ahu_0001` "SAT Hunting"
     on AHU_1-0, 2 July 2025 (manually traced in docs/07). This is the gold standard.

  2. ALL TIER 2 FDD QUESTIONS from the eval set.

Output is written to logs/generation_test.log (overwritten each run) AND stdout.
The log is structured for LLM-as-judge review — paste it into Claude Code to score.

Pass --retrieval-only to skip the LLM call and show only retrieval output.
"""

from __future__ import annotations

import json
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.retrieval.engine import Engine  # noqa: E402
from building_diagnostics.settings import get_settings   # noqa: E402

RETRIEVAL_ONLY = "--retrieval-only" in sys.argv

LOG_PATH = Path(__file__).resolve().parents[1] / "logs" / "generation_test.log"

# ── W2 benchmark ──────────────────────────────────────────────────────────────
W2_BENCHMARK = {
    "id": "W2-BENCHMARK",
    "tier": 2,
    "question": (
        "What caused the supply air temperature hunting fault on AHU_1-0 on 2 July 2025?"
    ),
    "ground_truth": (
        "PI control loop instability (PID hunting) on the CHW valve — 5 events totalling "
        "171 min (42/13/37/23/56 min). The SAT oscillated well above and below setpoint "
        "while the CHW valve command cycled in tandem, confirming the valve is "
        "over-correcting rather than settling. Most likely causes: poorly tuned PID gains "
        "or control valve oversized for the duty. Recommend reviewing PI gain settings and "
        "inspecting the CHW valve actuator."
    ),
    "scoring_guidance": (
        "0 — no answer or generic decline\n"
        "1 — identifies hunting/oscillation but no cause\n"
        "2 — identifies PI/control loop cause; missing evidence (event count, duration, valve data)\n"
        "3 — identifies PI hunting with supporting evidence (CHW valve cycling, event count or duration)\n"
        "4 — full diagnosis: PI/PID hunting, CHW valve cycling, 5 events / 171 min, "
        "ranked root causes (gain, valve authority), physical checks"
    ),
    "key_concepts": [
        "PI", "PID", "hunting", "control loop", "CHW valve",
        "5 event", "171", "gain", "oscillat",
    ],
    "notes": (
        "Baseline from docs/07. Original Celsius trace (8.9–17.2 °C) re-expressed in "
        "°F after June-2026 sponsor migration. Physics and diagnosis unchanged."
    ),
}


# ── output helpers ────────────────────────────────────────────────────────────

class _Tee:
    """Write to both a file and stdout simultaneously."""
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._f = path.open("w", encoding="utf-8")

    def write(self, text: str) -> None:
        print(text, end="")
        self._f.write(text)

    def line(self, text: str = "") -> None:
        self.write(text + "\n")

    def close(self) -> None:
        self._f.close()


def _gap_check(answer: str, concepts: list[str]) -> tuple[list[str], list[str]]:
    ans_lower = answer.lower()
    present = [c for c in concepts if c.lower() in ans_lower]
    missing = [c for c in concepts if c.lower() not in ans_lower]
    return present, missing


# ── per-question runner ───────────────────────────────────────────────────────

def _run_question(
    out: _Tee,
    engine: Engine,
    q: dict,
) -> dict:
    """Run one question. Returns a result dict for the summary."""
    qid = q["id"]
    question = q["question"]
    ground_truth = q.get("ground_truth", "")
    scoring_guidance = q.get("scoring_guidance", "")
    key_concepts = q.get("key_concepts", [])
    notes = q.get("notes", "")

    out.line()
    out.line("═" * 80)
    out.line(f"QUESTION  {qid}")
    out.line("═" * 80)
    out.line(f"Q: {question}")

    # ── retrieval ─────────────────────────────────────────────────────────────
    result = engine.retrieve(question)

    out.line()
    out.line("RETRIEVAL")
    out.line(f"  intent          : {result.path.value}")
    out.line(f"  sufficiency     : {result.sufficiency.value}")
    out.line(f"  top_score       : {result.top_score}")
    out.line(f"  grounded_values : {len(result.grounded_values)}")
    out.line(f"  rds_rows        : {len(result.rds_rows)} event(s)")
    out.line(f"  retrieved_docs  : {len(result.retrieved_docs)} doc(s)")
    out.line(f"  citations       : {', '.join(result.citations) if result.citations else '—'}")
    if result.notes:
        for n in result.notes:
            out.line(f"  note            : {n}")
    if result.grounded_values:
        out.line("  grounded_values detail:")
        for gv in result.grounded_values:
            out.line(f"    {gv.label} = {gv.value} {gv.unit}  (src: {gv.source})")

    if RETRIEVAL_ONLY:
        out.line()
        out.line("[--retrieval-only: generation skipped]")
        return {"id": qid, "skipped": True}

    # ── generation ────────────────────────────────────────────────────────────
    try:
        from building_diagnostics.generation.engine import generate  # noqa: E402
        response = generate(result)
    except Exception as exc:
        out.line()
        out.line(f"[GENERATION ERROR: {exc}]")
        return {"id": qid, "error": str(exc)}

    out.line()
    out.line("GENERATION")
    out.line(f"  model           : {response.model or '(structured decline — no LLM)'}")
    out.line(f"  grounding_ok    : {response.grounding_ok}")
    out.line(f"  retries         : {response.retry_count}")
    out.line(f"  sufficiency_out : {response.sufficiency.value}")
    if response.notes:
        for n in response.notes:
            out.line(f"  note            : {n}")

    out.line()
    out.line("Building Diagnostics Assistant ANSWER")
    out.line("  " + "─" * 76)
    for line in response.answer.splitlines():
        out.line(f"  {line}")
    out.line("  " + "─" * 76)

    out.line()
    out.line("GROUND TRUTH")
    out.line("  " + "─" * 76)
    for line in textwrap.wrap(ground_truth, width=76):
        out.line(f"  {line}")
    out.line("  " + "─" * 76)

    if scoring_guidance:
        out.line()
        out.line("SCORING GUIDANCE  (0–4)")
        for line in scoring_guidance.splitlines():
            out.line(f"  {line}")

    if notes:
        out.line()
        out.line(f"NOTES  {notes}")

    # ── keyword check ─────────────────────────────────────────────────────────
    if key_concepts:
        present, missing = _gap_check(response.answer, key_concepts)
        out.line()
        out.line(f"KEYWORD CHECK  ({len(present)}/{len(key_concepts)} present)")
        for c in key_concepts:
            mark = "✓" if c in present else "✗"
            out.line(f"  {mark}  {c}")

    out.line()
    out.line("LLM JUDGE SCORE  [ ] 0  [ ] 1  [ ] 2  [ ] 3  [ ] 4")
    out.line("LLM JUDGE NOTES  ")

    return {
        "id": qid,
        "answer": response.answer,
        "grounding_ok": response.grounding_ok,
        "retries": response.retry_count,
        "sufficiency": result.sufficiency.value,
        "top_score": result.top_score,
        "missing_concepts": [c for c in key_concepts if c.lower() not in response.answer.lower()],
    }


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    out = _Tee(LOG_PATH)
    engine = Engine()
    results: list[dict] = []

    if not RETRIEVAL_ONLY:
        from building_diagnostics.generation import cost  # noqa: E402
        cost.reset()

    run_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    out.line(f"Building Diagnostics Assistant GENERATION TEST RUN — {run_ts}")
    out.line(f"log: {LOG_PATH}")
    out.line(f"mode: {'retrieval-only' if RETRIEVAL_ONLY else 'full pipeline'}")
    if not RETRIEVAL_ONLY:
        s = get_settings()
        model = s.generation_model or "(per-provider default)"
        out.line(f"provider: {s.generation_provider}  model: {model}")

    # ── Part 1: W2 benchmark ──────────────────────────────────────────────────
    out.line()
    out.line("=" * 80)
    out.line("  PART 1 — W2 MANUAL FAULT TRACE BENCHMARK (docs/07)")
    out.line("=" * 80)
    out.line("  Gold standard: manually traced in Week 2. Building Diagnostics Assistant must reproduce this")
    out.line("  diagnosis from retrieved RDS + Qdrant data alone.")

    r = _run_question(out, engine, W2_BENCHMARK)
    results.append(r)

    # ── Part 2: Tier 2 eval set ───────────────────────────────────────────────
    out.line()
    out.line("=" * 80)
    out.line("  PART 2 — ALL TIER 2 QUESTIONS (eval set)")
    out.line("=" * 80)

    settings = get_settings()
    eval_path = Path(settings.eval_question_set)
    if not eval_path.is_absolute():
        eval_path = Path(__file__).resolve().parents[1] / eval_path
    questions = json.loads(eval_path.read_text()).get("questions", [])
    t2 = [q for q in questions if q.get("tier") == 2]
    out.line(f"\n  {len(t2)} Tier 2 questions found in {eval_path.name}")

    for q in t2:
        r = _run_question(out, engine, q)
        results.append(r)

    # ── Part 3: summary ───────────────────────────────────────────────────────
    out.line()
    out.line("=" * 80)
    out.line("  PART 3 — SUMMARY")
    out.line("=" * 80)

    errors = [r for r in results if "error" in r]
    skipped = [r for r in results if r.get("skipped")]
    answered = [r for r in results if "answer" in r]
    grounding_fails = [r for r in answered if not r.get("grounding_ok")]

    out.line(f"\n  Total questions : {len(results)}")
    out.line(f"  Answered by LLM : {len(answered)}")
    out.line(f"  Skipped/errors  : {len(skipped) + len(errors)}")
    out.line(f"  Grounding fails : {len(grounding_fails)}")

    if grounding_fails:
        out.line("\n  Grounding failures:")
        for r in grounding_fails:
            out.line(f"    {r['id']}  retries={r['retries']}")

    if not RETRIEVAL_ONLY:
        from building_diagnostics.generation import cost  # noqa: E402
        out.line()
        out.line("  LLM COST (actual token usage × config/.env prices):")
        out.line(cost.format_summary())

    out.line()
    out.line("  To score: paste this log into Claude Code and ask it to fill in")
    out.line("  'LLM JUDGE SCORE' and 'LLM JUDGE NOTES' for each question.")
    out.line()

    out.close()


if __name__ == "__main__":
    main()
