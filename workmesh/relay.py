"""A read-only citation between independent clones. No transport, peer import or execution."""

from __future__ import annotations

import json
import re
import time

from . import __version__
from .git import GitError, git, valid_ref
from .intent import references
from .privacy import encode, public_note, read_file
from .rules import DOC, historical, rules
from .windows import portable

LIMIT = 2048
FIELDS = {"schema", "version", "head", "path", "key", "line", "kind", "issued", "expires"}


def read_packet(stream):
    def unique(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError
        return result

    try:
        raw = stream.read(LIMIT + 1)
        if len(raw) <= LIMIT:
            return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        pass
    raise ValueError("Expected one bounded UTF-8 Workmesh reference, without duplicate fields.")


def _validate(db, packet):
    if not isinstance(packet, dict) or set(packet) != FIELDS:
        raise ValueError("Invalid reference format")
    names = {
        "head": r"(?:[a-f0-9]{40}|[a-f0-9]{64})",
        "version": r"[0-9]{1,4}(?:\.[0-9]{1,4}){2}",
        "key": r"[a-zA-Z][\w.-]*(?:[/:@][\w.-]+)*",
        "path": r"[\w ./-]{1,180}",
    }
    if (
        packet["schema"] != "workmesh/1"
        or packet["kind"] not in ("current", "proposed")
        or any(
            not isinstance(packet[k], str) or not re.fullmatch(pattern, packet[k])
            for k, pattern in names.items()
        )
        or any(type(packet[k]) is not int for k in ("line", "issued", "expires"))
        or not 1 <= packet["line"] <= 200000
        or not 0 < packet["issued"] < packet["expires"] <= 253402300799
        or packet["expires"] - packet["issued"] > 86400
    ):
        raise ValueError("Invalid or unsupported reference data")
    path = packet["path"]
    if (
        not DOC.search(path)
        or historical(path)
        or not portable(path)
        or not db.visible(path)
        or not db.config.get("enabled", True)
        or public_note(path, 180) != path
        or public_note(packet["key"], 80) != packet["key"]
    ):
        raise ValueError("Only non-sensitive, included project documents can be compared")


def _committed(repo, head, path):
    entry = git(repo.root, "ls-tree", "-z", head, "--", path, limit=4096)
    if not entry.startswith((b"100644 blob ", b"100755 blob ")):
        return None
    return repo.blob(head, path)


def _clean(repo, path):
    """Read HEAD, stage zero and live bytes. A clean status can hide skip-worktree entries."""
    raw = _committed(repo, repo.head, path)
    if raw is None or repo.blob(":", path) != raw or path not in repo.allowed([path]):
        return None
    live = read_file(repo.root, path)
    if live is None or live.replace(b"\r\n", b"\n") != raw.replace(b"\r\n", b"\n"):
        return None
    return raw


def _selection(raw, key):
    if not raw or b"\0" in raw:
        return None
    rows = [r for r in rules(raw).get(key, []) if r.status in ("current", "proposed")]
    active = [r for r in rows if r.status == "current"]
    if len(active) == 1:
        return active[0]
    return rows[0] if len(rows) == 1 else None


def _still_current(db):
    return db.config == (db.cached("config") or {}) and any(
        w["id"] == db.repo.tid and w["head"] == db.repo.head and w["branch"] == db.repo.branch
        for w in db.repo.records()
    )


def offer(db, path, key, ttl=3600):
    now = int(time.time())
    if type(ttl) is not int:
        raise ValueError("Expected a validity period in seconds")
    result = {
        "schema": "workmesh/1",
        "version": __version__,
        "head": db.repo.head,
        "path": path,
        "key": key,
        "line": 1,
        "kind": "current",
        "issued": now,
        "expires": now + ttl,
    }
    _validate(db, result)
    rule = _selection(_clean(db.repo, path), key)
    if not rule or not _still_current(db):
        raise ValueError("Use a clean committed document with one active assignment for this key")
    result.update(line=rule.line, kind=rule.status)
    if rule.expires:
        result["expires"] = min(result["expires"], rule.expires)
    if len(encode(result).encode()) > LIMIT:
        raise ValueError("Reference is too large")
    return result


def check(db, packet, branch=None):
    _validate(db, packet)
    if branch is not None and not valid_ref(branch):
        raise ValueError("Invalid peer branch")
    repo = db.repo
    head, path, key = packet["head"], packet["path"], packet["key"]
    now = int(time.time())

    compared_tip, here = None, None
    alternatives = []
    partial = None

    def result(status):
        return {
            "compared_tip": compared_tip,
            "other_rules": alternatives,
            "other_documents_partial": partial,
            "local_line": here.line if here is not None else None,
            "clock_offset_seconds": max(0, packet["issued"] - now),
            "status": status,
            "returncode": 0 if status == "match" else 3,
            "version": __version__,
            "reported_version": packet["version"],
            "reported_head": head,
            "local_head": repo.head,
            "checked_at": now,
            "issued": packet["issued"],
            "expires": packet["expires"],
            "key": key,
            "path": path,
            "line": packet["line"],
            "kind": packet["kind"],
            "source": "local-git",
            "identity_verified": False,
            "integration_verified": False,
            "other_hosts_observed": False,
        }

    def ref_tip():
        tips = {oid for name, oid, _, _ in repo.refs(extra=[branch]) if name == branch}
        return tips.pop() if len(tips) == 1 else None

    # An offer is evidence, never a credential. Tolerate a short difference
    # between clocks at issue time, but never extend a deadline or rule.
    if now < packet["issued"] - 60:
        return result("future")
    if now >= packet["expires"]:
        return result("expired")
    try:
        shared = repo.common_ancestor(repo.head, head)
        if not shared or (not branch and shared != head):
            return result("unavailable")
        if branch:
            compared_tip = ref_tip()
            if not compared_tip or repo.common_ancestor(compared_tip, head) != head:
                return result("unavailable")
        rule = _selection(_committed(repo, head, path), key)
        if not rule or (rule.line, rule.status) != (packet["line"], packet["kind"]):
            return result("recheck")
        if compared_tip and compared_tip != head:
            latest = _selection(_committed(repo, compared_tip, path), key)
            if not latest or (latest.stamp, latest.status) != (rule.stamp, rule.status):
                return result("recheck")
        raw = _clean(repo, path)
        if raw is None:
            return result(
                "uncommitted" if _committed(repo, repo.head, path) is not None else "unavailable"
            )
        here = _selection(raw, key)
        if not here or (branch and ref_tip() != compared_tip) or not _still_current(db):
            return result("recheck")
        if "proposed" in (rule.status, here.status):
            return result("proposal")
        if rule.value != here.value:
            return result("different")
        if (
            rule.stamp != here.stamp
            or time.time() >= packet["expires"]
            or (rule.expires and packet["expires"] > rule.expires)
        ):
            return result("recheck")
        # A matching section in one document can coexist with a conflicting
        # assignment in another. Reuse the bounded, location-only search.
        extra = references(db, key, set(), expectations={key: {here.value}}, check_index=True)
        partial = extra["partial"]
        alternatives = [
            {"path": d["path"], "line": d["line"]}
            for d in extra.get("discrepancies", [])
            if d["path"] != path
        ]
        if alternatives:
            return result("conflicting-documents")
        if (
            partial
            or _clean(repo, path) != raw
            or not _still_current(db)
            or (branch and ref_tip() != compared_tip)
            or time.time() >= packet["expires"]
        ):
            return result("recheck")
        return result("match")
    except (GitError, OSError):
        return result("unavailable")
