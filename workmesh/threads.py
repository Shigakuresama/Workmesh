"""Which conversations T3 keeps open. Only ids and dates are read, never a title or a message."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone

from .devices import _moment, _t3
from .state import lineage_id

DRIVERS = {"claudeAgent": "claude", "codex": "codex", "antigravity": "antigravity"}
QUERY = """
SELECT p.driver, json_extract(p.payload_json, '$.nativeThreadRef.nativeId'),
 coalesce(t.deleted_at, t.archived_at, json_extract(t.payload_json, '$.settledAt')) AS closed
FROM orchestration_v2_projection_threads t
JOIN orchestration_v2_projection_provider_threads p ON p.provider_thread_id = t.active_provider_thread_id
WHERE closed IS NULL OR closed > ?
"""


def conversations(repo, since):
    """When T3 closed each conversation after a moment, or None while it is open."""
    if os.getenv("WORKMESH_T3_ORIGIN") == "0":
        return {}
    try:
        rows = _t3(QUERY, datetime.fromtimestamp(since, timezone.utc).isoformat())
        return {
            lineage_id(repo, DRIVERS[driver], session): _moment(closed)
            for driver, session, closed in rows
            if driver in DRIVERS and isinstance(session, str)
        }
    except (OSError, ValueError, sqlite3.Error):
        return {}
