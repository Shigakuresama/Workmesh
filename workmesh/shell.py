"""Changes made with terminal commands. No edit tool reports them, so the files on disk have to."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

SHELLS = ("Bash", "PowerShell")
# From the end of a command until this check, with a slow start of the hook.
SLACK = 3
# Deliberately broad. A false match costs one status check, and a miss hides somebody's work.
WRITES = re.compile(
    r"(?<![0-9&=-])>{1,2}(?!\s*(?:/dev/null|&|\())"
    r"|\b(?:sed|perl)\b[^|;\n]*\s-\w*i"
    r"|\b(?:tee|patch|cp|mv|python[\d.]*|node|npx|npm|bash|sh|Set-Content|Out-File|Add-Content)\b"
    r"|\bgit\s+(?:-C\s+\S+\s+)?(?:apply|mv|restore|checkout|stash)\b"
)


def writes(command):
    return bool(WRITES.search(command))


def ran(client, payload):
    """A finished command that can write, and its seconds. It is searched for paths and never stored."""
    if client != "claude" or payload.get("hook_event_name") not in ("PostToolUse", "PostToolUseFailure"):
        return None
    if payload.get("tool_name") not in SHELLS or not isinstance(payload.get("tool_input"), dict):
        return None
    command, lasted = payload["tool_input"].get("command"), payload.get("duration_ms")
    if not isinstance(command, str) or not writes(command):
        return None
    return command, lasted / 1000 if isinstance(lasted, (int, float)) and lasted > 0 else 0


def _roots(repo, command):
    """The worktrees a command names, longest path first, and then the current one."""
    text = re.sub(r"(?<![\w.:])/([a-zA-Z])/", r"\1:/", re.sub(r"\\+", "/", command))
    text = re.sub(r"~(?=/)|\$HOME\b|\$\{HOME\}", lambda _: Path.home().as_posix(), text)
    text = os.path.normcase(text).replace("\\", "/")
    roots = sorted((w["root"] for w in repo.worktrees), key=lambda root: -len(str(root)))
    named = [
        root
        for root in roots
        if re.search(re.escape(os.path.normcase(str(root)).replace("\\", "/")) + r"(?![\w.-])", text)
    ]
    return list(dict.fromkeys([*named[:2], repo.root]))


def changed(repo, command, lasted, load):
    """Uncommitted files written while the command ran, newest first. Older changes keep no author."""
    found, now = [], time.time()
    for root in _roots(repo, command):
        for name, state in (repo if root == repo.root else load(root)).dirty(timeout=0.5).items():
            if "D" in state:
                continue
            try:
                age = now - (root / name).stat().st_mtime
            except OSError:
                continue
            if -SLACK <= age <= lasted + SLACK:
                found.append((age, str(root / name)))
    return [path for _, path in sorted(found)[:24]]
