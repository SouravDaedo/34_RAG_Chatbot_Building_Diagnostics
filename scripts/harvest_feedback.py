"""Feedback -> eval flywheel — pull negative operator feedback into a triage queue.

    python scripts/harvest_feedback.py

`feedback/store.py` records every thumbs "wrong" / "partial" rating from the
chat UI, but nothing turns that into a regression test — the eval set only
grows when someone remembers to hand-write a new `dev_questions.json` item.
This script closes that loop halfway: it is deliberately NOT fully automatic,
because a negative rating has no `category` / `sql_expected` / `ground_truth`
attached — those require a human who knows what the *correct* answer was.

What it does:
  1. Read `evaluation/feedback_candidates.json` (created on first run).
  2. Query the local `feedback` table (SQLite at settings.feedback_db_path,
     the same file `structured_eval.py` logs `evaluation_runs` to) for rows
     rated "wrong" or "partial" that have not been harvested before.
  3. Append them as `status: "needs_triage"` candidates and write the file
     back, leaving any existing entries' `status` (e.g. "promoted",
     "rejected") untouched.

Triage workflow (manual, by design):
  - Read the `needs_triage` entries in `evaluation/feedback_candidates.json`.
  - For each real miss, hand-write the matching item into
    `evaluation/dev_questions.json` (category, sql_expected or ground_truth +
    scoring_guidance) the way every other item there was written — the
    `question` / `answer` here are only a starting point, not a fixture.
  - Set the candidate's `status` to `"promoted"` (kept as a fixture) or
    `"rejected"` (not a real miss / not reproducible) so it isn't re-surfaced.

No RDS / Qdrant / LLM calls — reads local SQLite only.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.settings import get_settings  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
_OUT = _ROOT / "evaluation" / "feedback_candidates.json"
_NEGATIVE_RATINGS = ("wrong", "partial")


def _load_existing() -> dict:
    if _OUT.exists():
        return json.loads(_OUT.read_text())
    return {"generated_at": None, "candidates": []}


def _fetch_negative_feedback() -> list[dict]:
    db_path = Path(get_settings().feedback_db_path)
    if not db_path.is_absolute():
        db_path = _ROOT / db_path
    if not db_path.exists():
        print(f"No local feedback DB at {db_path} yet — nothing to harvest.")
        return []
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    placeholders = ",".join("?" * len(_NEGATIVE_RATINGS))
    rows = conn.execute(
        f"SELECT id, session_id, message_id, rating, question, answer, created_at "
        f"FROM feedback WHERE rating IN ({placeholders}) ORDER BY id",
        _NEGATIVE_RATINGS,
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def main() -> None:
    doc = _load_existing()
    known_ids = {c["feedback_id"] for c in doc["candidates"]}

    new_count = 0
    for row in _fetch_negative_feedback():
        if row["id"] in known_ids:
            continue
        doc["candidates"].append(
            {
                "id": f"FB-{row['id']}",
                "feedback_id": row["id"],
                "session_id": row["session_id"],
                "rating": row["rating"],
                "question": row["question"],
                "answer": row["answer"],
                "created_at": row["created_at"],
                "status": "needs_triage",
            }
        )
        new_count += 1

    doc["generated_at"] = datetime.now(timezone.utc).isoformat()
    doc["candidates"].sort(key=lambda c: c["feedback_id"])
    _OUT.parent.mkdir(parents=True, exist_ok=True)
    _OUT.write_text(json.dumps(doc, indent=2) + "\n")

    pending = sum(1 for c in doc["candidates"] if c["status"] == "needs_triage")
    print(f"Harvested {new_count} new negative-feedback item(s).")
    print(f"{pending} candidate(s) awaiting triage in {_OUT.relative_to(_ROOT)}.")
    if pending:
        print("Triage each into evaluation/dev_questions.json (with a real "
              "category/sql_expected/ground_truth), then mark it "
              "'promoted' or 'rejected' in feedback_candidates.json.")


if __name__ == "__main__":
    main()
