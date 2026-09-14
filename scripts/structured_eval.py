"""Structured end-to-end evaluation — brief §5.2 / W8.

    docker exec building_diagnostics_dev python scripts/structured_eval.py [N]

Runs the dev question set through retrieve -> generate, logging per question:
Qdrant retrieval, RDS rows, generated answer, ground truth, correctness label,
and latency. Computes the automated Section 5.2 metrics (answer accuracy,
hallucination rate, I-don't-know precision, chart correctness, latency) and
emits a JSONL log + a readable log for LLM-judge scoring of the manual metrics
(Tier-2 root-cause accuracy, retrieval precision).

Makes one real LLM call per answerable question — costs money (~$0.50 for 46).
"""

from __future__ import annotations

import json
import os
import statistics as st
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics import obs  # noqa: E402
from building_diagnostics.charts import build_chart  # noqa: E402
from building_diagnostics.feedback import record_eval_run  # noqa: E402
from building_diagnostics.generation import guard  # noqa: E402
from building_diagnostics.generation.engine import generate  # noqa: E402
from building_diagnostics.retrieval.engine import retrieve  # noqa: E402
from building_diagnostics.retrieval.result import Sufficiency  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
_NUM = guard._NUM_RE  # reuse the guard's number tokenizer for grading


def _numbers(text: str) -> list[float]:
    return [float(m.group()) for m in _NUM.finditer(text or "")]


def _matches(expected: float, answer_nums: list[float]) -> bool:
    tol = max(0.5, abs(expected) * 0.02)
    return any(abs(expected - a) <= tol for a in answer_nums)


def _tier1_correct(q: dict, answer: str, declined: bool) -> bool:
    """Tier-1 auto-grade: unanswerable -> correct iff declined; else every
    ground-truth number must appear in the answer within tolerance."""
    if q.get("situation") == "insufficient":
        return declined
    gt_nums = _numbers(q.get("ground_truth", ""))
    if not gt_nums:
        return not declined  # no numeric ground truth: at least don't wrongly decline
    ans_nums = _numbers(answer)
    return all(_matches(g, ans_nums) for g in gt_nums)


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 999
    qs = json.loads((_ROOT / "evaluation" / "dev_questions.json").read_text())["questions"][:n]

    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = _ROOT / "evaluation" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl = (out_dir / f"eval_{run_ts}.jsonl").open("w", encoding="utf-8")
    log = (out_dir / f"eval_{run_ts}.log").open("w", encoding="utf-8")

    def emit(s: str = "") -> None:
        print(s, flush=True)
        log.write(s + "\n")

    rows = []
    span_lists: list[list[dict]] = []  # per-question stage spans, for aggregation
    emit(f"Building Diagnostics Assistant structured evaluation — {run_ts}  ({len(qs)} questions)\n")
    for q in qs:
        t = time.perf_counter()
        # Collect per-stage spans at maximum granularity (route, path, each RDS
        # query, Qdrant, correlator, each LLM call, guard, chart build) — total
        # Latency is observed-only; the stage breakdown is what matters.
        with obs.collect() as spans:
            with obs.span("retrieve"):
                result = retrieve(q["question"])
            with obs.span("generate"):
                resp = generate(result)
            chart = None
            try:
                chart = build_chart(result)  # records its own "chart.build" span
            except Exception:
                pass
        latency = time.perf_counter() - t
        span_lists.append(spans)

        declined = result.sufficiency == Sufficiency.DECLINE
        sufficiency = getattr(resp.sufficiency, "value", resp.sufficiency)
        ungrounded = guard.ungrounded_numbers(resp.answer, result.grounded_values)

        rec = {
            "id": q["id"], "tier": q["tier"], "type": q.get("type"),
            "situation": q.get("situation"), "question": q["question"],
            "ground_truth": q.get("ground_truth"), "sql_expected": q.get("sql_expected"),
            "intent": result.path.value, "sufficiency": sufficiency,
            "declined": declined, "answer": resp.answer,
            "qdrant_docs": [f"{d.doc_type}:{d.point_id}" for d in result.retrieved_docs],
            "rds_row_count": len(result.rds_rows),
            "grounding_ok": resp.grounding_ok, "ungrounded_numbers": ungrounded,
            "latency_s": round(latency, 2),
            "timings": spans,  # per-stage / per-call latency at max granularity
            "requires_chart": q.get("requires_chart", False),
            "chart_built": bool(chart),
            "tier1_correct": _tier1_correct(q, resp.answer, declined) if q["tier"] == 1 else None,
        }
        rows.append(rec)
        jsonl.write(json.dumps(rec) + "\n")

        emit("=" * 78)
        emit(f"{q['id']} [T{q['tier']} {q.get('type')} / {q.get('situation')}]  {q['question']}")
        emit(f"  intent={rec['intent']}  sufficiency={rec['sufficiency']}  latency={rec['latency_s']}s"
             f"  chart={'y' if rec['chart_built'] else '-'}")
        emit(f"  ground_truth: {rec['ground_truth']}")
        emit(f"  qdrant={rec['qdrant_docs']}  rds_rows={rec['rds_row_count']}")
        emit(f"  grounding_ok={rec['grounding_ok']}  ungrounded={ungrounded}"
             + (f"  tier1_correct={rec['tier1_correct']}" if q["tier"] == 1 else ""))
        emit(f"  ANSWER: {resp.answer}")
        emit("")

    # ── metrics ──────────────────────────────────────────────────────────────
    t1 = [r for r in rows if r["tier"] == 1]
    t1_ans = [r for r in t1 if r["situation"] != "insufficient"]
    unanswerable = [r for r in rows if r["situation"] == "insufficient"]
    charts = [r for r in rows if r["requires_chart"]]

    ans_acc = sum(r["tier1_correct"] for r in t1_ans) / len(t1_ans) * 100 if t1_ans else 0
    halluc = sum(1 for r in rows if r["ungrounded_numbers"]) / len(rows) * 100
    idk_prec = sum(r["declined"] for r in unanswerable) / len(unanswerable) * 100 if unanswerable else 0
    chart_ok = sum(r["chart_built"] for r in charts) / len(charts) * 100 if charts else 0
    lat_med = st.median(r["latency_s"] for r in rows)

    # Over-refusal: false declines on questions that WERE answerable. idk_prec
    # above only measures recall of correct declines on the insufficient set —
    # it cannot see a decline gate that has gone too conservative and starts
    # declining answerable questions. This is that missing half of the
    # confusion matrix (decline precision, not decline recall).
    over_refused = [r for r in t1_ans if r["declined"]]
    over_refusal = len(over_refused) / len(t1_ans) * 100 if t1_ans else 0

    emit("=" * 78)
    emit("SECTION 5.2 METRICS (automated)")
    emit("-" * 78)
    emit(f"  Answer accuracy (Tier 1)   {ans_acc:5.0f}%   target >=80%   ({sum(r['tier1_correct'] for r in t1_ans)}/{len(t1_ans)} answerable Tier-1)")
    emit(f"  Hallucination rate         {halluc:5.0f}%   target <= 5%   ({sum(1 for r in rows if r['ungrounded_numbers'])}/{len(rows)} with ungrounded numbers)")
    emit(f"  I-don't-know precision     {idk_prec:5.0f}%   target >=90%   ({sum(r['declined'] for r in unanswerable)}/{len(unanswerable)} unanswerable declined)")
    emit(f"  Over-refusal rate (T1)     {over_refusal:5.0f}%   target <= 5%   ({len(over_refused)}/{len(t1_ans)} answerable declined) [new]")
    emit(f"  Chart correctness          {chart_ok:5.0f}%   target >=80%   ({sum(r['chart_built'] for r in charts)}/{len(charts)} charts built)")
    emit(f"  Response latency (median)  {lat_med:5.1f}s   (observed, not a target)")
    emit("")
    emit("MANUAL / LLM-JUDGE METRICS (score from the per-question log above):")
    emit(f"  Root-cause accuracy (Tier 2): {sum(1 for r in rows if r['tier']==2)} questions — rubric 0-4, target >=75%")
    emit("  Retrieval precision: spot-check 5 questions' qdrant_docs for relevance, target >=85%")
    emit("")

    # ── granular latency breakdown (per stage / per call) ──────────────────────
    breakdown = obs.aggregate(span_lists)
    emit("LATENCY BREAKDOWN (per stage, seconds — median / p90 / mean / calls)")
    emit("-" * 78)
    emit(f"  {'stage':<34} {'median':>8} {'p90':>8} {'mean':>8} {'calls':>7}")
    for label, s in breakdown.items():
        emit(f"  {label:<34} {s['median']:>8.3f} {s['p90']:>8.3f} {s['mean']:>8.3f} {s['count']:>7}")
    emit("")

    # ── persist this run to the local evaluation_runs table (Section 5.4) ──────
    week = os.environ.get("WEEK_NUMBER")
    run_id = record_eval_run(
        run_date=datetime.now(timezone.utc).isoformat(),
        week_number=int(week) if week and week.isdigit() else None,
        answer_accuracy=round(ans_acc, 1),
        # root_cause_acc + retrieval_prec are manual (Tier-2 rubric / spot-check) —
        # inserted/updated later; left NULL here.
        hallucination=round(halluc, 1),
        idontknow_prec=round(idk_prec, 1),
        chart_correct=round(chart_ok, 1),
        avg_latency_s=round(lat_med, 2),
        latency_breakdown=breakdown,
        n_questions=len(rows),
        notes=f"auto run {run_ts}; {len(qs)} questions; over_refusal={over_refusal:.0f}%",
    )
    emit(f"Logged to local evaluation_runs (id={run_id}, week={week or 'unset'}).")
    emit(f"Logs: {jsonl.name}  /  {log.name}")
    jsonl.close()
    log.close()


if __name__ == "__main__":
    main()
