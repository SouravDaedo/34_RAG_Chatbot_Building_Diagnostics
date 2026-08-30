"""Local persistence for operator feedback AND weekly KPI evaluation runs.

`evaluation_runs` is not stored in the read-only source database, so it lives in
a local database and the feedback buttons point at that same store. One local
SQLite DB (`feedback_db_path`) therefore holds both:
  * `feedback`         — per-message operator ratings (Correct / Partial / Wrong)
  * `evaluation_runs`  — one row per weekly eval run: the 7 Section-5.2 KPIs plus a
                         per-stage latency breakdown (see `building_diagnostics.obs`)

This replaces the earlier "swappable sink, flip to RDS once provisioned" design,
which is now retired — RDS was never the intended home for this table.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from building_diagnostics.settings import get_settings

_VALID_RATINGS = {"correct", "partial", "wrong"}


class LocalStore:
    """Append-only SQLite store for feedback + evaluation_runs (one local DB)."""

    def __init__(self, db_path: str) -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path)

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS feedback (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id  TEXT,
                    message_id  TEXT,
                    rating      TEXT NOT NULL,
                    question    TEXT,
                    answer      TEXT,
                    created_at  TEXT NOT NULL
                )
                """
            )
            # Section 5.4 schema (the 7 KPIs) + local extensions: latency_breakdown
            # (JSON per-stage latency, since total latency is an observed metric)
            # and n_questions.
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS evaluation_runs (
                    id                INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_date          TEXT NOT NULL,
                    week_number       INTEGER,
                    answer_accuracy   REAL,   -- Tier 1 automated
                    root_cause_acc    REAL,   -- Tier 2 manual rubric (NULL until scored)
                    hallucination     REAL,   -- % answers with ungrounded numbers
                    idontknow_prec    REAL,   -- % correct declines
                    retrieval_prec    REAL,   -- manual spot-check (NULL until scored)
                    chart_correct     REAL,   -- % chart questions passing
                    avg_latency_s     REAL,   -- median end-to-end (observed)
                    latency_breakdown TEXT,   -- JSON: per-stage {median,p90,mean,total,count}
                    n_questions       INTEGER,
                    notes             TEXT
                )
                """
            )

    # ── feedback ─────────────────────────────────────────────────────────────
    def record_feedback(self, entry: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO feedback "
                "(session_id, message_id, rating, question, answer, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    entry.get("session_id"),
                    entry.get("message_id"),
                    entry["rating"],
                    entry.get("question"),
                    entry.get("answer"),
                    entry["created_at"],
                ),
            )

    # ── manual metrics update (Tier-2 rubric + retrieval spot-check) ──────────
    def update_eval_run(
        self, fields: dict[str, Any], *, run_id: int | None = None, week: int | None = None
    ) -> int:
        """Set the manual KPI columns on an existing run. Targets `run_id` if given,
        else the most recent run for `week`. Returns the affected row id (or -1)."""
        cols = [k for k in ("root_cause_acc", "retrieval_prec") if fields.get(k) is not None]
        if not cols:
            return -1
        with self._connect() as conn:
            if run_id is None:
                row = conn.execute(
                    "SELECT id FROM evaluation_runs WHERE week_number = ? "
                    "ORDER BY id DESC LIMIT 1",
                    (week,),
                ).fetchone()
                if row is None:
                    return -1
                run_id = row[0]
            conn.execute(
                f"UPDATE evaluation_runs SET {', '.join(f'{c} = ?' for c in cols)} "
                "WHERE id = ?",
                [fields[c] for c in cols] + [run_id],
            )
        return run_id

    # ── weekly KPI run ─────────────────────────────────────────────────────────
    def record_eval_run(self, run: dict[str, Any]) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO evaluation_runs
                    (run_date, week_number, answer_accuracy, root_cause_acc,
                     hallucination, idontknow_prec, retrieval_prec, chart_correct,
                     avg_latency_s, latency_breakdown, n_questions, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run["run_date"],
                    run.get("week_number"),
                    run.get("answer_accuracy"),
                    run.get("root_cause_acc"),
                    run.get("hallucination"),
                    run.get("idontknow_prec"),
                    run.get("retrieval_prec"),
                    run.get("chart_correct"),
                    run.get("avg_latency_s"),
                    json.dumps(run["latency_breakdown"])
                    if run.get("latency_breakdown") is not None
                    else None,
                    run.get("n_questions"),
                    run.get("notes"),
                ),
            )
            return cur.lastrowid


_store: LocalStore | None = None


def get_store() -> LocalStore:
    """Process-wide local store, opened against `feedback_db_path`."""
    global _store
    if _store is None:
        _store = LocalStore(get_settings().feedback_db_path)
    return _store


def record_feedback(
    *,
    session_id: str | None,
    message_id: str | None,
    rating: str,
    question: str | None = None,
    answer: str | None = None,
) -> None:
    """Validate and persist one feedback entry to the local store."""
    rating = (rating or "").strip().lower()
    if rating not in _VALID_RATINGS:
        raise ValueError(
            f"rating must be one of {sorted(_VALID_RATINGS)}, got {rating!r}"
        )
    get_store().record_feedback(
        {
            "session_id": session_id,
            "message_id": message_id,
            "rating": rating,
            "question": question,
            "answer": answer,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )


def update_eval_run(
    *,
    run_id: int | None = None,
    week: int | None = None,
    root_cause_acc: float | None = None,
    retrieval_prec: float | None = None,
) -> int:
    """Write the manually-scored KPIs (Tier-2 root-cause, retrieval precision) onto an
    existing `evaluation_runs` row. Returns the affected row id, or -1 if none matched."""
    return get_store().update_eval_run(
        {"root_cause_acc": root_cause_acc, "retrieval_prec": retrieval_prec},
        run_id=run_id,
        week=week,
    )


def record_eval_run(
    *,
    run_date: str,
    week_number: int | None = None,
    answer_accuracy: float | None = None,
    root_cause_acc: float | None = None,
    hallucination: float | None = None,
    idontknow_prec: float | None = None,
    retrieval_prec: float | None = None,
    chart_correct: float | None = None,
    avg_latency_s: float | None = None,
    latency_breakdown: dict[str, Any] | None = None,
    n_questions: int | None = None,
    notes: str | None = None,
) -> int:
    """Persist one weekly KPI run to the local `evaluation_runs` table.

    All KPI fields are nullable — `root_cause_acc` and `retrieval_prec` are scored
    manually and inserted/updated later. Returns the new row id."""
    return get_store().record_eval_run(
        {
            "run_date": run_date,
            "week_number": week_number,
            "answer_accuracy": answer_accuracy,
            "root_cause_acc": root_cause_acc,
            "hallucination": hallucination,
            "idontknow_prec": idontknow_prec,
            "retrieval_prec": retrieval_prec,
            "chart_correct": chart_correct,
            "avg_latency_s": avg_latency_s,
            "latency_breakdown": latency_breakdown,
            "n_questions": n_questions,
            "notes": notes,
        }
    )
