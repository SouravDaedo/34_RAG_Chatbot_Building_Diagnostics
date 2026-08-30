"""Local persistence for operator feedback and weekly KPI evaluation runs.

`evaluation_runs` lives in a local database because the source database is
read-only and does not include that table. The feedback buttons use the same
local store. See `building_diagnostics.feedback.store`.
"""

from building_diagnostics.feedback.store import (
    get_store,
    record_eval_run,
    record_feedback,
    update_eval_run,
)

__all__ = ["get_store", "record_eval_run", "record_feedback", "update_eval_run"]
