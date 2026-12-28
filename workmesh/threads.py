"""Which conversations T3 keeps open. A message is never read, and a name is never kept."""

from __future__ import annotations

import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from .devices import _moment, _t3
from .privacy import public_note
from .state import lineage_id

DRIVERS = {"claudeAgent": "claude", "codex": "codex", "antigravity": "antigravity"}
QUERY = """
SELECT p.driver, json_extract(p.payload_json, '$.nativeThreadRef.nativeId'),
 coalesce(t.deleted_at, t.archived_at, json_extract(t.payload_json, '$.settledAt')) AS closed
FROM orchestration_v2_projection_threads t
JOIN orchestration_v2_projection_provider_threads p ON p.provider_thread_id = t.active_provider_thread_id
WHERE closed IS NULL OR closed > ?
"""
DELEGATED = """
SELECT p.driver, json_extract(p.payload_json, '$.nativeThreadRef.nativeId')
FROM orchestration_v2_projection_threads t
JOIN orchestration_v2_projection_provider_threads p ON p.provider_thread_id = t.active_provider_thread_id
WHERE t.updated_at > ? AND (json_extract(t.payload_json, '$.lineage.relationshipToParent') = 'subagent'
 OR json_extract(t.payload_json, '$.lineage.sideChat') = 1)
"""
# A side chat or a subagent belongs to another conversation of the list.
OPEN = """
SELECT t.thread_id, t.title, t.updated_at, p.driver,
 json_extract(p.payload_json, '$.nativeThreadRef.nativeId'),
 json_extract(t.payload_json, '$.worktreePath'), j.workspace_root
FROM orchestration_v2_projection_threads t
JOIN orchestration_v2_projection_provider_threads p ON p.provider_thread_id = t.active_provider_thread_id
LEFT JOIN projection_projects j ON j.project_id = t.project_id
WHERE coalesce(t.deleted_at, t.archived_at, json_extract(t.payload_json, '$.settledAt')) IS NULL
 AND coalesce(json_extract(t.payload_json, '$.lineage.relationshipToParent'), '') != 'subagent'
 AND coalesce(json_extract(t.payload_json, '$.lineage.sideChat'), 0) = 0
ORDER BY t.updated_at DESC
"""


def _read(query, *values):
    if os.getenv("WORKMESH_T3_ORIGIN") == "0":
        return []
    try:
        return _t3(query, *values)
    except (OSError, ValueError, sqlite3.Error):
        return []


def conversations(repo, since):
    """When T3 closed each conversation after a moment, or None while it is open."""
    rows = _read(QUERY, datetime.fromtimestamp(since, timezone.utc).isoformat())
    return {
        lineage_id(repo, DRIVERS[driver], session): _moment(closed)
        for driver, session, closed in rows
        if driver in DRIVERS and isinstance(session, str)
    }


def titles(repo):
    """What a person reads in T3 for each open conversation."""
    return {t["lineage"]: t["title"] for t in open_threads(repo) if t["lineage"]}


def delegates(repo, since):
    """Subagents and side chats that T3 runs as conversations of their own."""
    return {
        lineage_id(repo, DRIVERS[driver], session)
        for driver, session in _read(DELEGATED, datetime.fromtimestamp(since, timezone.utc).isoformat())
        if driver in DRIVERS and isinstance(session, str)
    }


def open_threads(repo):
    """The open conversations of this repository and its worktrees, also those without a session here."""
    roots, found = {w["root"] for w in repo.worktrees}, []
    for thread, title, seen, driver, session, *places in _read(OPEN):
        if roots.isdisjoint(Path(place) for place in places if place):
            continue
        try:
            title = public_note(str(title)[:60])
        except ValueError:
            title = "(hidden name)"
        known = driver in DRIVERS and isinstance(session, str)
        found.append(
            {
                "thread": thread,
                "title": title,
                "age": max(0, round(time.time() - _moment(seen))),
                "lineage": lineage_id(repo, DRIVERS[driver], session) if known else None,
            }
        )
    return found
