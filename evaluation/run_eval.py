#!/usr/bin/env python
"""Cold-start evaluation entrypoint (brief §5.2 / §5.5).

The submission test runs `python evaluation/run_eval.py`. It delegates to the
full structured evaluation harness (retrieve -> generate -> all Section 5.2
metrics + per-question log). For routing/retrieval-only scoring (no LLM cost),
use `scripts/eval_retrieval.py` directly.
"""

from __future__ import annotations

import sys
from pathlib import Path

_root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_root / "backend"))
sys.path.insert(0, str(_root / "scripts"))

from structured_eval import main  # noqa: E402

if __name__ == "__main__":
    main()
