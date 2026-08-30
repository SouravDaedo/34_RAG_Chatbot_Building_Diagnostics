"""Per-stage + per-resource latency breakdown for the /chat pipeline (KPI #7).

    docker exec building_diagnostics_dev python scripts/latency_probe.py
    docker exec building_diagnostics_dev python scripts/latency_probe.py "Plot the SAT on AHU_1-0 from 1 to 7 July 2025"

Wraps the three top-level stages (retrieve / build_chart / generate) and the
cross-cutting resources they call (RDS, embedding, Qdrant, LLM) so you can see
where wall-clock time actually goes. Each question makes real LLM calls — this
costs money (see scripts/eval_retrieval.py for a $0 routing-only harness).
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

# ── instrumentation ────────────────────────────────────────────────────────────
_BUCKETS: dict[str, list] = {}  # name -> [calls, total_ms]


def _wrap(mod, attr, bucket):
    orig = getattr(mod, attr)

    def timed(*a, **k):
        t = time.perf_counter()
        try:
            return orig(*a, **k)
        finally:
            b = _BUCKETS.setdefault(bucket, [0, 0.0])
            b[0] += 1
            b[1] += (time.perf_counter() - t) * 1000

    setattr(mod, attr, timed)


from building_diagnostics.db import rds  # noqa: E402
from building_diagnostics.embeddings import encoder as _enc  # noqa: E402
from building_diagnostics.generation import engine as _gen  # noqa: E402
from building_diagnostics.retrieval import rewriter as _rw  # noqa: E402
from building_diagnostics.retrieval import search as _search  # noqa: E402
from building_diagnostics.retrieval.router import Router  # noqa: E402

_wrap(rds, "fetch_all", "RDS")
_wrap(rds, "fetch_one", "RDS")
_wrap(_search, "search", "Qdrant search")
_wrap(_enc, "embed_one", "embedding")
_wrap(_gen, "_call_claude", "LLM (claude prose)")
_wrap(_gen, "_call_claude_structured", "LLM (claude structured)")
_wrap(_gen, "_call_gemini", "LLM (gemini)")
_wrap(_gen, "_call_gemini_structured", "LLM (gemini structured)")
_wrap(Router, "route", "router.route")
_wrap(_rw, "rewrite", "rewriter (gemini)")

# engine captures provider fn refs in module-level dicts at import — re-point them
# at the now-wrapped module attrs so LLM calls are attributed to a bucket.
_gen._PROVIDERS = {"anthropic": _gen._call_claude, "gemini": _gen._call_gemini}
_gen._STRUCTURED_PROVIDERS = {
    "anthropic": _gen._call_claude_structured,
    "gemini": _gen._call_gemini_structured,
}

from building_diagnostics.charts import build_chart  # noqa: E402
from building_diagnostics.generation.engine import generate  # noqa: E402
from building_diagnostics.retrieval.engine import retrieve  # noqa: E402

_DEFAULT_QUESTIONS = [
    "What caused the SAT hunting fault on AHU_1-0 on 2 July 2025?",
    "Plot the discharge air temperature on AHU_1-0 from 1 to 7 July 2025",
]


def run(question: str) -> None:
    _BUCKETS.clear()
    stages: dict[str, float] = {}
    t = time.perf_counter(); result = retrieve(question);   stages["1. retrieve"] = (time.perf_counter() - t) * 1000
    t = time.perf_counter(); chart = build_chart(result);   stages["2. build_chart"] = (time.perf_counter() - t) * 1000
    t = time.perf_counter(); resp = generate(result);       stages["3. generate"] = (time.perf_counter() - t) * 1000
    total = sum(stages.values()) or 1.0

    print(f"\n{'=' * 66}\nQ: {question}", flush=True)
    print(
        f"   intent={result.path.value}  chart={'yes' if chart else 'no'}  "
        f"grounding_ok={resp.grounding_ok}  retries={resp.retry_count}"
    )
    print(f"\n   {'STAGE':<24}{'ms':>9}{'% total':>10}")
    print(f"   {'-' * 43}")
    for name, ms in stages.items():
        print(f"   {name:<24}{ms:>9.0f}{ms / total * 100:>9.0f}%")
    print(f"   {'TOTAL':<24}{total:>9.0f}{'100%':>10}")

    print(f"\n   {'RESOURCE (cross-cutting)':<28}{'calls':>6}{'ms':>9}{'% total':>10}")
    print(f"   {'-' * 53}")
    for name, (calls, ms) in sorted(_BUCKETS.items(), key=lambda x: -x[1][1]):
        print(f"   {name:<28}{calls:>6}{ms:>9.0f}{ms / total * 100:>9.0f}%")


def main() -> None:
    for q in sys.argv[1:] or _DEFAULT_QUESTIONS:
        run(q)


if __name__ == "__main__":
    main()
