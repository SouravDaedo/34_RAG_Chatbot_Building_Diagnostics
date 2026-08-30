"""Smoke-test chart payloads for the 3 chart_correctness dev questions.

    docker exec building_diagnostics_dev python scripts/chart_smoke.py

Checks that `build_chart` returns the expected topic_id(s) and a non-empty
series for T1-CC-01 / 02 / 03.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.charts import build_chart  # noqa: E402
from building_diagnostics.retrieval.engine import retrieve  # noqa: E402

# Expected topic_ids from evaluation/dev_questions.json notes.
_EXPECTED: dict[str, set[int]] = {
    "T1-CC-01": {106543},
    "T1-CC-02": {106546},
    "T1-CC-03": {106558, 106566},
}

_CHART_IDS = tuple(_EXPECTED)


def _load_questions() -> dict[str, str]:
    path = Path(__file__).resolve().parents[1] / "evaluation" / "dev_questions.json"
    data = json.loads(path.read_text())
    return {
        q["id"]: q["question"]
        for q in data["questions"]
        if q["id"] in _CHART_IDS
    }


def main() -> None:
    questions = _load_questions()
    ok = 0
    print("Chart payload smoke test:\n", flush=True)
    for qid in _CHART_IDS:
        question = questions[qid]
        result = retrieve(question)
        chart = build_chart(result)
        if not chart:
            print(f"[FAIL] {qid} — no chart payload", flush=True)
            continue

        got_ids = {s["topic_id"] for s in chart.get("series", [])}
        expected = _EXPECTED[qid]
        n_points = sum(len(s.get("data", [])) for s in chart.get("series", []))
        max_per_series = max(len(s.get("data", [])) for s in chart.get("series", []))
        match = expected <= got_ids
        status = "OK" if match and n_points > 0 and max_per_series <= 500 else "FAIL"
        if status == "OK":
            ok += 1
        print(
            f"[{status}] {qid}  topics={sorted(got_ids)}  "
            f"points={n_points}  type={chart.get('chart_type')}",
            flush=True,
        )
        if chart.get("fault_windows"):
            print(f"       fault_windows={len(chart['fault_windows'])}", flush=True)
        if chart.get("setpoints"):
            print(f"       setpoints={chart['setpoints']}", flush=True)

    print(f"\n{ok}/{len(_CHART_IDS)} chart questions passed.", flush=True)
    if ok != len(_CHART_IDS):
        sys.exit(1)


if __name__ == "__main__":
    main()
