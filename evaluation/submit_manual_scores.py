#!/usr/bin/env python
"""Write manually-scored KPIs onto a weekly evaluation_runs row (brief §5.5).

`run_eval.py` logs the 5 automated KPIs and leaves the two human-scored ones NULL:
  * root_cause_acc — Tier-2 FDD diagnosis quality (read each answer, score 0-4 on the
    brief's rubric; this averages them and converts to %).
  * retrieval_prec — retrieval-precision spot-check (you supply the % directly).

Run AFTER `run_eval.py` (which created the row for the week):

    docker exec building_diagnostics_dev python evaluation/submit_manual_scores.py \
        --week 8 --root-cause 4,3,4,2,3,4,3,4,2,3,4,3,3,4,2,3,4 [--retrieval-prec 100]

Targets the latest run for --week, or a specific --id. Prints the updated row.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.feedback import update_eval_run  # noqa: E402
from building_diagnostics.settings import get_settings  # noqa: E402


def _root_cause_pct(scores_csv: str) -> float:
    """Average of 0-4 rubric scores → percentage (brief: score / 4 × 100)."""
    scores = [float(s) for s in scores_csv.split(",") if s.strip() != ""]
    if not scores:
        raise SystemExit("no scores parsed from --root-cause")
    if any(s < 0 or s > 4 for s in scores):
        raise SystemExit("each --root-cause score must be 0-4 (the rubric range)")
    return round(sum(scores) / len(scores) / 4 * 100, 1)


def main() -> None:
    ap = argparse.ArgumentParser(description="Submit manual Tier-2 / retrieval KPI scores.")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--week", type=int, help="target the latest run for this week number")
    g.add_argument("--id", type=int, help="target a specific evaluation_runs id")
    ap.add_argument("--root-cause", help="comma-separated 0-4 Tier-2 rubric scores")
    ap.add_argument("--retrieval-prec", type=float, help="retrieval precision %% (spot-check)")
    args = ap.parse_args()

    if args.root_cause is None and args.retrieval_prec is None:
        raise SystemExit("provide --root-cause and/or --retrieval-prec")

    rc = _root_cause_pct(args.root_cause) if args.root_cause else None
    rid = update_eval_run(
        run_id=args.id, week=args.week, root_cause_acc=rc, retrieval_prec=args.retrieval_prec
    )
    if rid < 0:
        raise SystemExit(
            f"no evaluation_runs row for {'id=' + str(args.id) if args.id else 'week=' + str(args.week)}"
            " — run evaluation/run_eval.py first."
        )

    con = sqlite3.connect(get_settings().feedback_db_path)
    con.row_factory = sqlite3.Row
    row = con.execute(
        "SELECT id, week_number, answer_accuracy, root_cause_acc, hallucination, "
        "idontknow_prec, retrieval_prec, chart_correct, avg_latency_s FROM evaluation_runs "
        "WHERE id = ?",
        (rid,),
    ).fetchone()
    print(f"updated evaluation_runs id={rid}:")
    for k in row.keys():
        print(f"  {k:18} {row[k]}")


if __name__ == "__main__":
    main()
