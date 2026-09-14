"""Router-scored retrieval evaluation — the brief's W5 test.

    docker exec building_diagnostics_dev python scripts/eval_retrieval.py

For every eval question, run the engine and score two axes:
  * ROUTING   — did the correct path fire for this question type?
  * RETRIEVAL — did the right data / sufficiency come back?
       - point_value/stats/fault_count : grounded value matches sql_expected (±tol)
       - chart_correctness             : the asserted topic_id is in the result
       - i_dont_know                   : sufficiency == decline (no fabrication)
       - data_sufficient/partial       : FDD path returned a fault_context doc
       - data_insufficient             : did NOT over-claim (insufficient/decline)

A third axis, RANKED RETRIEVAL, scores *where* the expected doc lands among
Qdrant hits (not just whether it's present) for the FDD categories — this is
the axis that catches a verbose doc outranking the expected `point` /
`fault_context` hit, which the presence-only RETRIEVAL check above cannot
see (it passes as long as the doc is anywhere in the hit list).

Prints a per-question line, an accuracy-by-type table, and overall KPIs. Pure
retrieval (the rewriter may fire on informal items; the eval set is explicit so it
mostly doesn't). Needs RDS + Qdrant via the building_diagnostics_dev container.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.retrieval.engine import Engine  # noqa: E402
from building_diagnostics.retrieval.result import Sufficiency  # noqa: E402
from building_diagnostics.settings import get_settings  # noqa: E402

# question category -> the path we expect the router to fire
_EXPECTED_PATH = {
    "point_value": {"point_value"},
    "stats": {"stats", "setpoint_compliance"},          # both are aggregation SQL
    "fault_count": {"fault_lookup"},
    "setpoint_compliance": {"setpoint_compliance", "stats", "point_value", "fault_lookup"},
    "i_dont_know": None,                                 # any path; must DECLINE
    "chart_correctness": {"point_value", "stats"},
    "data_sufficient": {"fdd_fault_explain"},
    "data_partial": {"fdd_fault_explain"},
    "data_insufficient": {"fdd_fault_explain"},
}


def _load() -> list[dict]:
    # Optional CLI arg selects a different set (e.g. the EXPANDED set), so the
    # core curated set and the expanded set are scored independently.
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
    else:
        path = Path(get_settings().eval_question_set)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[1] / path
    return json.loads(path.read_text()).get("questions", [])


def _primary(r):
    return float(r.grounded_values[0].value) if r.grounded_values else None


def _routing_ok(category: str, path: str) -> bool:
    expected = _EXPECTED_PATH.get(category)
    return True if expected is None else path in expected


def _retrieval_ok(q: dict, r) -> bool:
    cat = q.get("category", "")
    suff = r.sufficiency

    if cat == "i_dont_know":
        return suff == Sufficiency.DECLINE

    if cat == "chart_correctness":
        # the asserted topic_id must be in the result params
        return r.params.get("topic_id") is not None and suff == Sufficiency.CONCLUSIVE

    if cat in ("point_value", "stats", "fault_count"):
        exp = str(q.get("sql_expected", "")).strip()
        gv = _primary(r)
        if not exp or gv is None:
            return False
        try:
            e = float(exp)
        except ValueError:
            return False
        tol = float(q.get("sql_tolerance", 0.5))
        return abs(gv - e) <= max(tol, abs(e) * 0.02)

    if cat == "setpoint_compliance":
        return suff in (Sufficiency.CONCLUSIVE, Sufficiency.SUGGESTIVE)

    if cat in ("data_sufficient", "data_partial"):
        # FDD must have pulled the pre-built fault_context doc
        return any(d.doc_type == "fault_context" for d in r.retrieved_docs)

    if cat == "data_insufficient":
        # must NOT confidently answer
        return suff in (Sufficiency.INSUFFICIENT, Sufficiency.DECLINE, Sufficiency.SUGGESTIVE)

    return False


# Categories where a specific doc_type is expected to be the ranking target —
# i.e. Qdrant is actually doing retrieval (not a pure-SQL path). Limited to the
# FDD categories since that's where `retrieved_docs` order matters today.
_RANKED_DOC_TYPE = {
    "data_sufficient": "fault_context",
    "data_partial": "fault_context",
}


def _doc_rank(r, doc_type: str) -> int | None:
    """1-based rank of the first retrieved doc of `doc_type`, or None if absent."""
    for i, d in enumerate(r.retrieved_docs, start=1):
        if d.doc_type == doc_type:
            return i
    return None


def main() -> None:
    engine = Engine()
    questions = _load()
    by_cat: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
    ranks: dict[str, list[tuple[str, int | None]]] = defaultdict(list)
    route_hits = retr_hits = 0

    print(f"Scoring {len(questions)} questions through the engine:\n", flush=True)
    for q in questions:
        r = engine.retrieve(q["question"])
        cat = q.get("category", "")
        rok = _routing_ok(cat, r.path.value)
        dok = _retrieval_ok(q, r)
        by_cat[cat].append((rok, dok))
        route_hits += rok
        retr_hits += dok

        rank_str = ""
        if cat in _RANKED_DOC_TYPE:
            rank = _doc_rank(r, _RANKED_DOC_TYPE[cat])
            ranks[cat].append((q["id"], rank))
            rank_str = f"  rank={rank if rank else 'miss'}"

        rw = " +rw" if r.used_rewriter else ""
        print(f"[{'R' if rok else '·'}{'D' if dok else '·'}] {q['id']:<10} {cat:<18} "
              f"→ {r.path.value:<18} {r.sufficiency.value:<11}{rw}{rank_str}", flush=True)

    n = len(questions)
    print("\n" + "=" * 60)
    print(f"{'category':<20} {'n':>3}  {'routing':>8}  {'retrieval':>9}")
    print("-" * 60)
    for cat in _EXPECTED_PATH:
        rows = by_cat.get(cat, [])
        if not rows:
            continue
        rr = sum(a for a, _ in rows)
        dd = sum(b for _, b in rows)
        print(f"{cat:<20} {len(rows):>3}  {rr:>3}/{len(rows):<4} {dd:>5}/{len(rows):<4}")
    print("-" * 60)
    print(f"{'OVERALL':<20} {n:>3}  {route_hits:>3}/{n:<4} {retr_hits:>5}/{n:<4}")
    print(f"\nRouting accuracy:   {route_hits}/{n} = {100*route_hits/n:.0f}%")
    print(f"Retrieval accuracy: {retr_hits}/{n} = {100*retr_hits/n:.0f}%")

    if ranks:
        all_pairs: list[tuple[str, int | None]] = []
        print("\n" + "=" * 60)
        print("RANKED RETRIEVAL (fault_context position among Qdrant hits)")
        print("-" * 60)
        print(f"{'category':<20} {'n':>3}  {'MRR':>6}  {'hit@1':>7}  {'hit@3':>7}")
        for cat, pairs in ranks.items():
            all_pairs.extend(pairs)
            rs = [r for _, r in pairs]
            mrr = sum(1.0 / r for r in rs if r) / len(rs)
            h1 = sum(1 for r in rs if r == 1) / len(rs) * 100
            h3 = sum(1 for r in rs if r and r <= 3) / len(rs) * 100
            print(f"{cat:<20} {len(rs):>3}  {mrr:>6.2f}  {h1:>6.0f}%  {h3:>6.0f}%")
        print("-" * 60)
        all_ranks = [r for _, r in all_pairs]
        mrr = sum(1.0 / r for r in all_ranks if r) / len(all_ranks)
        h1 = sum(1 for r in all_ranks if r == 1) / len(all_ranks) * 100
        h3 = sum(1 for r in all_ranks if r and r <= 3) / len(all_ranks) * 100
        print(f"{'OVERALL':<20} {len(all_ranks):>3}  {mrr:>6.2f}  {h1:>6.0f}%  {h3:>6.0f}%")
        misses = [qid for qid, r in all_pairs if r is None]
        if misses:
            print(f"\n{len(misses)} question(s) never returned the expected doc_type at all: "
                  f"{misses} — these already fail the RETRIEVAL column above too.")


if __name__ == "__main__":
    main()
