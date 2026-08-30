"""W1 acceptance check.

    python scripts/test_connections.py

Expected output:
    PostgreSQL: connected
    Qdrant: connected
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running from repo root without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from building_diagnostics.db import rds  # noqa: E402
from building_diagnostics.vectorstore import qdrant  # noqa: E402


def main() -> int:
    ok = True

    try:
        rds.ping()
        print("PostgreSQL: connected")
    except Exception as exc:  # noqa: BLE001
        print(f"PostgreSQL: FAILED — {exc}")
        ok = False

    try:
        if qdrant.ping():
            print("Qdrant: connected")
        else:
            print("Qdrant: FAILED — no response")
            ok = False
    except Exception as exc:  # noqa: BLE001
        print(f"Qdrant: FAILED — {exc}")
        ok = False

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
