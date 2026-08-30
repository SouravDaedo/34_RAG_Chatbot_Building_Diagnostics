#!/usr/bin/env python
"""Cold-start ingestion entrypoint.

Run `python pipeline/run.py` to rebuild the Qdrant knowledge base. This thin
wrapper delegates to `building_diagnostics.ingestion.run` while keeping a stable
top-level command for automation.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.ingestion.run import main  # noqa: E402

if __name__ == "__main__":
    main()
