"""Explicit, optional check receipts. No hooks, automatic test runner or gate bypass."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .git import GitError, Repo, git
from .privacy import digest, encode, public_note, read_file

MANDATORY = re.compile(r"\b(?:pr-ready|verify:(?:changed|local)|pre-commit|pre-push|merge-queue)\b")
MAX_INPUTS = 2500
MAX_TOTAL = 24 << 20
MAX_RUNTIME = 1800


def _program(root, name):
    """Match subprocess(cwd=root) without changing this process's directory."""
    if os.path.dirname(name):
        return shutil.which(str(root / name))
    search = os.pathsep.join(str(root / part) for part in os.get_exec_path())
    return shutil.which(name, path=search)


def _capture(db, command, tag, context):
    """For opt-in reuse, account for the index, working files, runtime and environment.

    Declared context must cover external dependencies. A hidden, large, unmerged, sparse,
    linked or ignored input makes the result ineligible rather than guessing.
    """
    repo = Repo(db.repo.root, db.config.get("base") or None)
    if repo.key != db.repo.key or repo.tid != db.repo.tid or repo.branch != db.repo.branch:
        return None
    if db.config != (db.cached("config") or {}):
        return None
    if git(repo.root, "ls-files", "--others", "--directory", "--ignored", "--exclude-standard", "-z"):
        return None
    idx = git(repo.root, "ls-files", "--stage", "-z")
    if any(
        line
        and (line.startswith((b"160000 ", b"120000 ")) or not line.split(b"\t", 1)[0].endswith(b" 0"))
        for line in idx.split(b"\0")
    ):
        return None
    listing = git(repo.root, "ls-files", "--cached", "--others", "--exclude-standard", "-v", "-z")
    rows = listing.rstrip(b"\0").split(b"\0") if listing else []
    if len(rows) > MAX_INPUTS:
        return None
    total = 0
    entries, stamps = [], []
    for row in rows:
        name = os.fsdecode(row[2:])
        if row[:2] not in (b"H ", b"? ") or not db.visible(name):
            return None
        path = repo.root / name
        st = path.lstat()
        total += st.st_size
        if total > MAX_TOTAL:
            return None
        data = read_file(repo.root, name, limit=2 << 20)
        if data is None:
            return None
        entries.append((name, st.st_mode, digest(data)))
        stamps.append((st.st_ino, st.st_mtime_ns, st.st_ctime_ns))
    exe = _program(repo.root, command[0])
    if not exe:
        return None
    st = Path(exe).stat()
    runtime = (
        str(Path(exe).resolve()),
        st.st_dev,
        st.st_ino,
        st.st_size,
        st.st_ctime_ns,
        st.st_mtime_ns,
        platform.system(),
        platform.machine(),
    )
    # Never persist argv, output, individual environment values or raw input hashes.
    key = digest(
        "v2",
        repo.key,
        repo.tid,
        repo.head,
        repo.branch,
        repo.base_oid,
        encode(db.config),
        idx,
        encode(entries),
        encode(runtime),
        encode(command),
        encode(dict(os.environ)),
        tag,
        context,
    )
    if db.config != (db.cached("config") or {}):
        return None
    return key, digest(encode(stamps))


def capture(db, command, tag, context):
    try:
        return _capture(db, command, tag, context)
    except (OSError, GitError, ValueError):
        return None


def execute(command, cwd, redirect=False):
    return subprocess.call(command, cwd=cwd, shell=False, stdout=sys.stderr if redirect else None)


def verify(db, actor, command, tag, context="", share=False, *, redirect=False):
    """Only an explicit CLI request can start a process. Reuse requires an opted-in caller."""
    tag = public_note(tag, 64)
    if not command or not all(isinstance(x, str) and "\0" not in x for x in command):
        raise ValueError("Specify a local command after --")
    if os.name == "nt":
        # Windows may launch .bat and .cmd via a shell even when shell=False.
        from .windows import executable, local

        program = Path(command[0])
        if program.is_absolute():
            local(program)
            if program.suffix.casefold() != ".exe" or not program.is_file():
                raise ValueError("Use a native executable, for example python.exe followed by a script")
            command = [str(program), *command[1:]]
        else:
            name = command[0] if program.suffix else command[0] + ".exe"
            command = [executable(name, os.environ.get("PATH", "")), *command[1:]]
    if share and (not context.strip() or MANDATORY.search(" ".join(command)) or MANDATORY.search(tag)):
        raise ValueError("Only share isolated optional checks with a complete environment identifier")
    start = int(time.time())
    run = digest(time.time_ns(), os.getpid(), actor)[:20]
    before = capture(db, command, tag, context) if share else None
    key = before[0] if before else run
    reuse = False
    with db.transaction():
        prior = db.db.execute("SELECT * FROM receipts WHERE key=?", (key,)).fetchone()
        if before and prior:
            if prior["status"] == "passed" and 0 <= start - prior["ended"] < 900:
                reuse = True
            if prior["status"] == "running" and 0 <= start - prior["started"] < MAX_RUNTIME:
                return {
                    "outcome": "running",
                    "actor": prior["actor"],
                    "shareable": False,
                    "returncode": 75,
                }
        if not reuse:
            db.db.execute(
                "INSERT OR REPLACE INTO receipts VALUES(?,?,?,?,?,?,?,?)",
                (key, actor, tag, db.repo.head, "running", start, None, run),
            )
    if reuse:
        # The writer could have held the lock while inputs changed. Recheck outside
        # the transaction so other sessions can continue publishing their work.
        current = (
            before == capture(db, command, tag, context) and 0 <= time.time() - prior["ended"] < 900
        )
        return {
            "outcome": "reused" if current else "obsolete",
            "actor": prior["actor"],
            "shareable": current,
            "returncode": 0 if current else 75,
        }
    status = "interrupted"
    try:
        rc = execute(command, db.repo.root, redirect)
        status = "failed" if rc else "passed"
        if before and not rc and before != capture(db, command, tag, context):
            status, rc = "obsolete", 75
    finally:
        updated = db.db.execute(
            "UPDATE receipts SET status=?,ended=? WHERE key=? AND run=?",
            (status, int(time.time()), key, run),
        )
    if not updated.rowcount:
        status, rc = "obsolete", 75
    return {
        "outcome": status,
        "actor": actor,
        "shareable": bool(before and status == "passed"),
        "returncode": rc,
    }
