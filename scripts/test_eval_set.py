"""Verify dev_questions.json ground truth by running sql_query against the live DB.

Run:
    docker compose --env-file config/.env run --rm backend python scripts/test_eval_set.py

    (new 18 Jun)
    docker compose --env-file config/.env --profile dev up -d dev db-tunnel qdrant
    docker exec building_diagnostics_dev python scripts/test_eval_set.py

Tier 1 (automated):
  - sql_expected is numeric → compare val within sql_tolerance (default ±0.5).
  - sql_expected "0" → val must equal 0 (entity must not exist in DB).
  Result: PASS / FAIL / SKIP / ERROR.

Tier 2 (auto-verified):
  - Runs sql_query with fetch_all and prints actual rows as a table.
  - Parses sql_expected for key=value numeric assertions (e.g. "event_id=6, dur_min=360").
  - If assertions are parseable: compares actual vs expected → PASS / FAIL.
  - If assertions are not parseable (free-text): falls back to → REVIEW.
  FAIL on Tier 2 auto-checks does NOT affect the exit code (evidence mismatch flagged for review).

Exit code 0 if no Tier-1 FAIL or ERROR; non-zero otherwise.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.db import rds  # noqa: E402
from building_diagnostics.settings import get_settings  # noqa: E402

_DEFAULT_TOLERANCE = 0.5
_SYMBOL = {"PASS": "✓", "FAIL": "✗", "SKIP": "—", "ERROR": "!", "REVIEW": "◉"}


def _load_question_sets() -> tuple[list[dict], list[dict]]:
    """Return (questions, example_questions) from the eval JSON."""
    settings = get_settings()
    path = Path(settings.eval_question_set)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[1] / path
    with path.open() as f:
        data = json.load(f)
    return data.get("questions", []), data.get("example_questions", [])


def _to_float(val) -> float | None:
    try:
        return float(str(val))
    except (TypeError, ValueError):
        return None


def _evaluate(q: dict) -> tuple[str, str]:
    """Tier 1: return (status, detail). Status: PASS / FAIL / SKIP / ERROR."""
    sql = q.get("sql_query", "").strip()
    expected_str = str(q.get("sql_expected", "")).strip()
    tolerance = float(q.get("sql_tolerance", _DEFAULT_TOLERANCE))

    if not sql:
        return "SKIP", "no sql_query defined"

    try:
        row = rds.fetch_one(sql)
    except Exception as exc:
        return "ERROR", f"SQL error: {exc}"

    val = row.get("val") if row else None

    if not expected_str:
        return "SKIP", f"no sql_expected — raw result: {val}"

    # ── expect zero (entity must not exist) ───────────────────────────────────
    if expected_str == "0":
        fval = _to_float(val)
        if fval is None:
            return "ERROR", f"cannot parse result as number: {val}"
        if fval == 0:
            return "PASS", "confirmed absent — result is 0"
        return "FAIL", f"expected 0 (absent), got {val}"

    # ── numeric / count comparison ─────────────────────────────────────────────
    exp_f = _to_float(expected_str)
    act_f = _to_float(val)

    if exp_f is None:
        return (
            "SKIP",
            f"sql_expected {expected_str!r} is not numeric — skipping comparison",
        )

    if act_f is None:
        return "ERROR", f"result {val!r} is not numeric"

    diff = abs(act_f - exp_f)
    if diff <= tolerance:
        marker = "exact" if tolerance == 0 else f"tol=±{tolerance}"
        return "PASS", f"{act_f} ≈ {exp_f} ({marker}, diff={diff:.3f})"
    return "FAIL", f"{act_f} ≠ {exp_f} (diff={diff:.3f}, tol=±{tolerance})"


def _parse_expected_kvs(expected_str: str) -> list[dict[str, str]] | None:
    """Parse sql_expected into a list of row-dicts with numeric key=value assertions.

    Handles:
      "event_id=6, dur_min=360, avg_sat_f=62.3"  → [{event_id:6, dur_min:360, ...}]
      "event_id=1 dur_min=18; event_id=2 dur_min=23"  → [{...}, {...}]
      "0"  → [{"__zero__": "0"}]
    Returns None when no key=value pairs are found (free-text expected strings).
    """
    s = expected_str.strip()
    if s == "0":
        return [{"__zero__": "0"}]
    row_strs = [r.strip() for r in s.split(";") if r.strip()]
    parsed: list[dict[str, str]] = []
    for row_str in row_strs:
        pairs = re.findall(r"(\w+)=([-\d.]+)", row_str)
        if not pairs:
            return None
        parsed.append({k: v for k, v in pairs})
    return parsed if parsed else None


def _verify_t2(q: dict) -> tuple[str, str, list[dict]]:
    """Tier 2: run SQL, auto-compare against parseable key=value assertions in sql_expected.

    Returns (status, detail, rows).
    Status: PASS / FAIL / REVIEW (unparseable expected) / ERROR / SKIP.
    """
    sql = q.get("sql_query", "").strip()
    expected_str = str(q.get("sql_expected", "")).strip()
    tolerance = float(q.get("sql_tolerance", _DEFAULT_TOLERANCE))

    if not sql:
        return "SKIP", "no sql_query defined", []

    try:
        rows = rds.fetch_all(sql)
    except Exception as exc:
        return "ERROR", f"SQL error: {exc}", []

    if not expected_str:
        return "REVIEW", "no sql_expected", rows

    expected_rows = _parse_expected_kvs(expected_str)
    if expected_rows is None:
        detail = f"{len(rows)} row(s) — sql_expected not auto-parseable (free-text)"
        return "REVIEW", detail, rows

    mismatches: list[str] = []

    # Special case: expected "0" → single val column must be 0
    if len(expected_rows) == 1 and "__zero__" in expected_rows[0]:
        val = rows[0].get("val") if rows else None
        fval = _to_float(val)
        if fval is None:
            return "ERROR", f"result {val!r} is not numeric", rows
        if fval == 0:
            return "PASS", "confirmed absent — result is 0", rows
        return "FAIL", f"expected 0, got {val}", rows

    # General case: match expected rows in order
    if len(rows) < len(expected_rows):
        return (
            "FAIL",
            f"expected {len(expected_rows)} row(s), got {len(rows)}",
            rows,
        )

    for i, exp_row in enumerate(expected_rows):
        if i >= len(rows):
            mismatches.append(f"row{i+1} missing")
            continue
        act_row = rows[i]
        for k, exp_v in exp_row.items():
            act_v = act_row.get(k)
            if act_v is None:
                act_v = next(
                    (act_row[ak] for ak in act_row if ak.lower() == k.lower()), None
                )
            exp_f, act_f = _to_float(exp_v), _to_float(act_v)
            if exp_f is not None and act_f is not None:
                diff = abs(act_f - exp_f)
                if diff > tolerance:
                    mismatches.append(
                        f"row{i+1}.{k}: got {act_f}, exp {exp_f} (Δ{diff:.3f})"
                    )
            else:
                if str(act_v).strip() != str(exp_v).strip():
                    mismatches.append(f"row{i+1}.{k}: got {act_v!r}, exp {exp_v!r}")

    if mismatches:
        return "FAIL", "; ".join(mismatches[:4]), rows
    return "PASS", f"{len(rows)} row(s) — all assertions match", rows


def _print_actual_table(rows: list[dict]) -> None:
    if not rows:
        return
    cols = list(rows[0].keys())
    col_w = {
        c: min(max(len(c), max(len(str(r.get(c, ""))) for r in rows)), 30) for c in cols
    }
    header = "  ".join(f"{c:<{col_w[c]}}" for c in cols)
    sep = "  ".join("-" * col_w[c] for c in cols)
    print(f"       {header}")
    print(f"       {sep}")
    for row in rows:
        line = "  ".join(f"{str(row.get(c, ''))[:col_w[c]]:<{col_w[c]}}" for c in cols)
        print(f"       {line}")


def _run_section(questions: list[dict], counts: dict[str, int]) -> None:
    """Evaluate one list of questions and accumulate into counts."""
    for q in questions:
        qid = q["id"]
        tier = q.get("tier", 1)
        category = q.get("category", "")
        situation = q.get("situation", "")
        question_text = q["question"]
        sql = q.get("sql_query", "")

        if tier == 2:
            status, detail, rows = _verify_t2(q)
            # T2 status goes into dedicated T2_* counters
            t2_key = f"T2_{status}" if f"T2_{status}" in counts else "T2_REVIEW"
            counts[t2_key] = counts.get(t2_key, 0) + 1

            ground_truth = q.get("ground_truth", "")
            sql_expected = q.get("sql_expected", "")
            scoring = q.get("scoring_guidance", "")

            sym = _SYMBOL.get(status, "?")
            label = "AUTO-VERIFIED" if status in ("PASS", "FAIL") else "REVIEW"
            print(f"[{sym}] [{qid}]  T{tier}/{category}  [{situation}]  ← {label}")
            print(f"     Q: {question_text[:100]}")
            if status == "ERROR":
                print(f"     ! {detail}")
            elif rows:
                n_rows = len(rows)
                print(f"     Actual ({n_rows} row(s)):")
                _print_actual_table(rows)
                print(f"     Expected: {sql_expected[:120]}")
                print(f"     Result:   {status} — {detail}")
            else:
                print(f"     Actual: (0 rows)")
                print(f"     Expected: {sql_expected[:120]}")
                print(f"     Result:   {status} — {detail}")
            if ground_truth:
                print(
                    f"     Ground truth: {ground_truth[:120]}{'...' if len(ground_truth) > 120 else ''}"
                )
            if scoring and status in ("FAIL", "REVIEW"):
                first_line = scoring.split("\n")[0]
                print(f"     Scoring (4=best): {first_line}")
            print()

        else:
            status, detail = _evaluate(q)
            counts[status] += 1

            sym = _SYMBOL.get(status, "?")
            print(f"[{sym}] [{qid}]  T{tier}/{category}  [{situation}]")
            print(f"     {question_text[:90]}")
            print(f"     → {status}: {detail}")
            if status in ("FAIL", "ERROR") and sql:
                print(f"     SQL: {sql[:120]}")
            print()


def _print_data_range() -> None:
    """Print earliest and latest timestamps in the timeseries and fault tables."""
    try:
        row = rds.fetch_one(
            "SELECT MIN(ts) AS mn, MAX(ts) AS mx FROM data"
            " WHERE topic_id IN (SELECT topic_id FROM topics"
            "   WHERE equipment_id IN (SELECT equipment_id FROM equipment_details))"
        )
        fe = rds.fetch_one(
            "SELECT MIN(start_time) AS mn, MAX(end_time) AS mx FROM fault_event"
            " WHERE equipment_id IN (SELECT equipment_id FROM equipment_details)"
        )
        print(f"  timeseries : {row['mn']}  →  {row['mx']}")
        print(f"  fault_event: {fe['mn']}  →  {fe['mx']}")
    except Exception as exc:
        print(f"  (could not fetch data range: {exc})")


def _make_counts() -> dict[str, int]:
    return {
        "PASS": 0,
        "FAIL": 0,
        "SKIP": 0,
        "ERROR": 0,  # Tier 1
        "T2_PASS": 0,
        "T2_FAIL": 0,
        "T2_REVIEW": 0,
        "T2_ERROR": 0,  # Tier 2
    }


def _print_summary_line(label: str, c: dict[str, int]) -> None:
    t1 = c["PASS"] + c["FAIL"] + c["SKIP"] + c["ERROR"]
    t2 = c["T2_PASS"] + c["T2_FAIL"] + c["T2_REVIEW"] + c["T2_ERROR"]
    n = t1 + t2
    t2_str = f"{c['T2_PASS']}✓ {c['T2_FAIL']}✗ {c['T2_REVIEW']}◉ {c['T2_ERROR']}!"
    print(
        f"{label} ({n}):  "
        f"T1({t1}) {c['PASS']}✓ {c['FAIL']}✗ {c['ERROR']}! {c['SKIP']}—  "
        f"T2({t2}) {t2_str}"
    )


def main() -> None:
    questions, example_questions = _load_question_sets()
    counts = _make_counts()

    print("=" * 72)
    print("DATA RANGE")
    print("=" * 72)
    _print_data_range()
    print()

    print("=" * 72)
    print(f"QUESTIONS  ({len(questions)} questions)")
    print("=" * 72)
    print()
    _run_section(questions, counts)

    q_counts = dict(counts)

    ex_counts = _make_counts()
    if example_questions:
        print("=" * 72)
        print(f"EXAMPLE QUESTIONS  ({len(example_questions)} questions — brief §5.3)")
        print("=" * 72)
        print()
        _run_section(example_questions, ex_counts)

    # ── totals ────────────────────────────────────────────────────────────────
    all_counts = {k: counts[k] + ex_counts[k] for k in counts}
    print("=" * 72)
    for label, c in [("questions", q_counts), ("example_questions", ex_counts)]:
        _print_summary_line(label, c)

    all_t1_fail = all_counts["FAIL"] + all_counts["ERROR"]
    print()
    _print_summary_line("GRAND TOTAL", all_counts)
    note = (
        "NOTE: T2✗ = sql_expected mismatch (evidence needs review), "
        "T2◉ = auto-parse not possible (free-text expected)"
    )
    print(f"\n{note}")

    sys.exit(1 if all_t1_fail else 0)


if __name__ == "__main__":
    main()
