"""Bounded, non-interactive Git plumbing. Never fetch, lock an index or switch refs."""

from __future__ import annotations

import os
import re
import selectors
import stat
import subprocess
import time
from pathlib import Path

from .privacy import MAX_FILE, allowed_name, digest, label, safe_path


class GitError(RuntimeError):
    pass


def _threaded(cmd, env, data, timeout, limit):
    """Bound both directions on platforms where select() cannot wait on pipe handles."""
    import threading

    until = time.monotonic() + timeout
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE if data else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    output = bytearray()
    errors = []

    def write():
        try:
            with proc.stdin as stream:
                pending = memoryview(data)
                while pending:
                    n = stream.write(pending[:32768])
                    if not n:
                        raise BrokenPipeError
                    pending = pending[n:]
        except OSError as exc:
            errors.append(exc)

    def read():
        try:
            with proc.stdout as stream:
                while True:
                    block = stream.read(min(65536, limit - len(output) + 1))
                    if not block:
                        break
                    output.extend(block)
                    if len(output) > limit:
                        raise GitError("Output budget exceeded")
        except (GitError, OSError) as exc:
            errors.append(exc)

    workers = [threading.Thread(target=read, daemon=True)]
    if data:
        workers.append(threading.Thread(target=write, daemon=True))
    try:
        for t in workers:
            t.start()
        for t in workers:
            t.join(max(0, until - time.monotonic()))
            if t.is_alive():
                raise subprocess.TimeoutExpired(cmd, timeout)
            if errors:
                raise errors[0]
        return proc.wait(timeout=max(0, until - time.monotonic())), bytes(output)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=1)
        for t in workers:
            if t.is_alive():
                t.join(0.1)


def _bounded(cmd, env, data, timeout, limit):
    """Limit both directions of a pipe, including during a stalled status in a large repo."""
    if os.name == "nt":
        return _threaded(cmd, env, data, timeout, limit)
    until = time.monotonic() + timeout
    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE if data else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
    ) as proc:
        try:
            output = bytearray()
            with selectors.DefaultSelector() as events:
                events.register(proc.stdout, selectors.EVENT_READ)
                if data:
                    pending = memoryview(data)
                    events.register(proc.stdin, selectors.EVENT_WRITE)
                    os.set_blocking(proc.stdin.fileno(), False)
                while True:
                    remaining = until - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(cmd, timeout)
                    for key, _ in events.select(remaining):
                        if key.fileobj is proc.stdin:
                            try:
                                pending = pending[os.write(key.fd, pending[:32768]) :]
                            except BlockingIOError:
                                continue
                            if not pending:
                                events.unregister(key.fd)
                                proc.stdin.close()
                        else:
                            block = os.read(key.fd, min(65536, limit - len(output) + 1))
                            if not block:
                                return proc.wait(timeout=max(0, until - time.monotonic())), bytes(output)
                            output.extend(block)
                            if len(output) > limit:
                                raise GitError("Output budget exceeded")
        finally:
            if proc.poll() is None:
                proc.kill()


def git(root, *args, data=None, accept=(0,), timeout=2, limit=4 << 20):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_LITERAL_PATHSPECS="1",
        LC_ALL="C",
    )
    if args and args[0] == "check-ignore":
        env.pop("GIT_LITERAL_PATHSPECS")  # check-ignore rejects the literal magic flag
    cmd = [
        "git",
        "--no-optional-locks",
        "--no-pager",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "submodule.recurse=false",
        "-C",
        str(root),
        *args,
    ]
    try:
        if os.name == "nt":
            from .windows import executable

            cmd[0] = executable("git.exe", os.environ.get("PATH", ""))
        rc, out = _bounded(cmd, env, data, timeout, limit)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError("Git unavailable or timed out") from exc
    if rc not in accept:
        raise GitError("Git operation failed or exceeded its output budget")
    return out


DETACHED = "@detached HEAD"  # Cannot collide with a Git branch (contains a space).


def _detached_context(row):
    """Retain a detached task across commits, never identify it by worktree alone."""
    try:
        # Git filters the reflog locally. Only request a commit ID, never
        # reflog messages, people or the name of the previous branch.
        # Replaying a detached task on a new base does not start another task.
        anchor = git(
            row["root"],
            "log",
            "-g",
            "-1",
            "--format=%H",
            "--no-show-signature",
            "--no-notes",
            "--extended-regexp",
            r"--grep-reflog=^(checkout:|reset:|worktree:|$)",
            "HEAD",
            timeout=0.3,
            limit=128,
        ).strip()
    except GitError:
        anchor = b""
    # Without a trustworthy boundary, isolate each revision as in 1.3.0.
    if re.fullmatch(rb"[0-9a-f]{40,64}", anchor):
        row["branch"] = DETACHED + " " + anchor.decode("ascii")[:16]
    else:
        row["context_unknown"] = True
        row["branch"] = DETACHED + " ?" + row["head"][:16]


def parse_records(data: bytes) -> list:
    rows = []
    for chunk in data.rstrip(b"\0").split(b"\0\0"):
        values = {}
        for line in os.fsdecode(chunk).split("\0"):
            k, _, v = line.partition(" ")
            values[k] = v
        if "worktree" in values and "bare" not in values and "prunable" not in values:
            head = values.get("HEAD", "").strip()
            head = head if head.strip("0") else ""
            branch = values.get("branch", "").removeprefix("refs/heads/")
            rows.append(
                {
                    "root": Path(values["worktree"]),
                    "head": head,
                    "branch": label(branch) if branch else DETACHED,
                }
            )
    return rows


def valid_ref(ref):
    return (
        isinstance(ref, str)
        and len(ref) <= 180
        and re.fullmatch(r"[A-Za-z0-9_][\w/._-]*", ref)
        and ".." not in ref
    )


def _index_stamp(directory):
    """Bound a cached staged observation to this worktree's current index."""
    try:
        info = (directory / "index").lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return digest(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class Repo:
    def __init__(self, cwd, base=None):
        if os.name == "nt":
            from .windows import local

            local(Path(cwd).absolute())
        self.cwd = Path(cwd).resolve(strict=True)
        values = os.fsdecode(
            git(
                self.cwd,
                "rev-parse",
                "--path-format=absolute",
                "--show-toplevel",
                "--git-common-dir",
                "--absolute-git-dir",
            )
        ).splitlines()
        if len(values) != 3:
            raise GitError("Open a Git working directory")
        if os.name == "nt":
            for v in values:
                local(Path(v))
        self.root, self.common, self.gitdir = (Path(v).resolve(strict=True) for v in values)
        s = self.common.stat()
        self.key = digest("workmesh1", self.common, s.st_dev, s.st_ino)[:32]
        self._session_trees = set()
        self.worktrees = self.records()
        current = next((w for w in self.worktrees if w["root"] == self.root), None)
        if current is None:
            raise GitError("Cannot confirm worktree membership")
        self.tid = current["id"]
        self.head, self.branch = current["head"], current["branch"]
        self.set_base(base)

    def matches_worktree(self, project_key, row):
        """Check a discovered worktree before reading its files or its graph.

        A detached peer without registered sessions has no task anchor yet.
        Its project, physical tree, detached state and commit must still match.
        """
        return (
            self.key == project_key
            and self.tid == row["id"]
            and self.head == row["head"]
            and (
                self.branch == row["branch"]
                or (row["branch"] == DETACHED and self.branch.startswith(DETACHED + " "))
            )
        )

    def identify_peers(self, trees):
        """Resolve only detached peers with ledger entries, including on recheck."""
        self._session_trees.update(trees)
        for row in self.worktrees:
            if row["branch"] == DETACHED and row["id"] in self._session_trees:
                _detached_context(row)

    def records(self):
        records = []
        for row in parse_records(git(self.root, "worktree", "list", "--porcelain", "-z")):
            root = row["root"]
            dot = root / ".git"
            try:
                if os.name == "nt":
                    from .windows import local

                    local(dot)
                if root.resolve(strict=True) != root or dot.is_symlink():
                    continue
                pointer = dot
                if dot.is_file():
                    if dot.stat().st_size > 4096:
                        continue
                    target = dot.read_text(encoding="utf-8").strip()
                    if not target.startswith("gitdir: "):
                        continue
                    if os.name == "nt":
                        local(Path(os.path.abspath(root / target[8:])))
                    pointer = (root / target[8:]).resolve()
                    if pointer.parent != self.common / "worktrees" and pointer != self.common:
                        continue
                elif dot != self.common:
                    continue
                st = dot.stat()
                row["id"] = digest(self.key, root, st.st_ino, getattr(st, "st_birthtime", 0))[:16]
                if row["branch"] == DETACHED and (root == self.root or row["id"] in self._session_trees):
                    _detached_context(row)
                row["index_stamp"] = _index_stamp(pointer)
                records.append(row)
            except (OSError, UnicodeError, RuntimeError):
                continue
        return records

    def set_base(self, base, *, tolerate_missing=False):
        if base is not None and not valid_ref(base):
            raise ValueError("Invalid base branch")
        names = [base] if base else ["origin/HEAD", "origin/main", "origin/master", "main", "master"]
        refs = [prefix + name for name in names for prefix in ("refs/heads/", "refs/remotes/")]
        out = git(self.root, "for-each-ref", "--format=%(refname)%09%(objectname)%09%(symref)", *refs)
        found = {}
        for line in os.fsdecode(out).splitlines():
            name, oid, target = line.split("\t")
            short = name.removeprefix("refs/heads/").removeprefix("refs/remotes/")
            if short in names:
                found[short] = (target.removeprefix("refs/remotes/") or short, oid)
        if base and base not in found:
            if not tolerate_missing:
                raise GitError("Base reference unavailable locally")
            # Preserve the user's choice and all local observations, never silently
            # switch comparisons to the wrong mainline after a ref rename.
            self.base, self.base_oid, self.base_unavailable = label(base), "", True
            return
        self.base_unavailable = False
        self.base, self.base_oid = next(
            (found[n] for n in names if n in found), (self.branch, self.head)
        )
        self.base = label(self.base)

    def filters(self):
        # Even a read-only status can invoke user- or repository-defined clean filters.
        names = git(
            self.root,
            "config",
            "-z",
            "--name-only",
            "--get-regexp",
            r"^filter\..*\.(clean|process)$",
            accept=(0, 1),
        )
        flags = []
        for key in set(os.fsdecode(names).strip("\0").split("\0")) - {""}:
            if not re.fullmatch(r"filter\.[\w.-]+\.(clean|process)", key):
                raise GitError("Unsupported Git filter configuration")
            flags.extend(["-c", key + "=", "-c", key.rsplit(".", 1)[0] + ".required=false"])
        return flags

    def dirty(self, all_files=True, timeout=2, include_private=False, *, paths=None):
        if paths is not None and not paths:
            return {}
        mode = "all" if all_files else "normal"
        raw = git(
            self.root,
            *self.filters(),
            "status",
            "--porcelain=v1",
            "-z",
            "--no-renames",
            "--ignore-submodules=all",
            "--untracked-files=" + mode,
            *(["--", *paths] if paths else []),
            timeout=timeout,
        )
        changes = {}
        for row in raw.split(b"\0"):
            name = os.fsdecode(row[3:])
            if not row or not (include_private or allowed_name(name)):
                continue
            xy = row[:2].decode("ascii")
            # Git reports two records for a staged removal with a recreated working file.
            changes[name] = "D?" if {changes.get(name), xy} == {"D ", "??"} else xy
        return changes

    def allowed(self, paths, *, root=None):
        root = self.root if root is None else root
        paths = list(dict.fromkeys(p for p in paths if allowed_name(p) and not p.startswith(":")))
        if not paths:
            return []
        raw = git(
            root,
            "check-ignore",
            "--stdin",
            "-z",
            accept=(0, 1),
            data=b"".join(os.fsencode(p) + b"\0" for p in paths),
        )
        ignored = set(os.fsdecode(raw).split("\0"))
        return [p for p in paths if p not in ignored and safe_path(root, p)]

    def blob(self, ref, name):
        if not allowed_name(name) or not ref:
            return None
        spec = ("" if ref == ":" else ref) + ":" + name
        try:
            size = int(git(self.root, "cat-file", "-s", spec))
            if size <= MAX_FILE:
                return git(self.root, "cat-file", "blob", spec, limit=MAX_FILE)
        except (GitError, ValueError):
            return None
        return None

    def changes(self, old, new):
        if not old or not new or old == new:
            return []
        out = git(
            self.root,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--name-only",
            "-z",
            old,
            new,
            "--",
        )
        return [f for f in os.fsdecode(out).split("\0") if allowed_name(f)]

    def committed(self, since, head, paths):
        """Digests that commits in since..head left at each path, newest first.

        An empty `since` reads from the first commit. A removal is "missing", as in the
        ledger. A version that cannot be read is an empty string.
        """
        if not all(re.fullmatch(r"[a-f0-9]{40,64}", v) for v in (since or head, head)):
            raise GitError("Expected two commit IDs")
        raw = git(
            self.root,
            "log",
            "--first-parent",
            "--raw",
            "-z",
            "--no-abbrev",
            "--no-renames",
            "--no-show-signature",
            "--format=",
            "--max-count=64",
            # A rewritten branch may have touched the path on a sibling
            # history. Such commits cannot settle this task's earlier edit.
            *(["--ancestry-path"] if since else []),
            since + ".." + head if since else head,
            "--",
            *paths,
            timeout=0.3,
        )
        rows = re.findall(rb":\d+ \d+ [0-9a-f]+ ([0-9a-f]+) [A-Z]\d*\0([^\0]+)\0", raw)
        # A commit can change every selected path. Limit total versions too,
        # so a 64-commit range never expands into 4,096 in-memory blobs.
        changes = [(os.fsdecode(name), oid.decode()) for oid, name in rows[:64]]
        contents = self.objects({oid: oid for _, oid in changes if oid.strip("0")})
        stamps = {oid: digest(data) for oid, data in contents.items()}
        versions = {}
        for name, oid in changes:
            versions.setdefault(name, []).append(stamps.get(oid, "") if oid.strip("0") else "missing")
        return versions

    def fork(self, head=None):
        tip = self.head if head is None else head
        if not tip or not self.base_oid:
            return ""
        if tip == self.base_oid:
            return tip
        return self.common_ancestor(self.base_oid, tip)

    def common_ancestor(self, a, b):
        if not all(re.fullmatch(r"[a-f0-9]{40,64}", v) for v in (a, b)):
            raise GitError("Expected two commit IDs")
        return git(self.root, "merge-base", a, b, accept=(0, 1)).decode().strip()

    def tracked(self):
        names = git(self.root, "ls-files", "-z", "--cached", limit=12 << 20)
        return [p for p in os.fsdecode(names).split("\0") if allowed_name(p)]

    def matching_names(self, paths, terms, *, deadline, words=False, ignore_case=False):
        """Return matched filenames and completeness. Preserve completed batches on timeout."""
        if not terms or not paths:
            return set(), True
        needles = b"".join(os.fsencode(t) + b"\n" for t in terms if t and "\n" not in t)
        if not needles:
            return set(), True
        matches = set()
        offset = 0
        while offset < len(paths):
            batch, length = [], 0
            while offset < len(paths) and length < (16000 if os.name == "nt" else 60000):
                p = paths[offset]
                length += len(os.fsencode(p)) + 1
                batch.append(p)
                offset += 1
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return matches, False
            options = ["-w"] if words else []
            if ignore_case:
                options.append("-i")
            try:
                output = git(
                    self.root,
                    "grep",
                    "-l",
                    "-z",
                    "-F",
                    "-I",
                    "--threads=2",
                    "--cached",
                    "--no-textconv",
                    *options,
                    "-f",
                    "-",
                    "--",
                    *batch,
                    data=needles,
                    accept=(0, 1),
                    timeout=remaining,
                )
            except GitError:
                return matches, False
            matches.update(set(batch).intersection(os.fsdecode(output).split("\0")))
        return matches, True

    def index_listing(self):
        return git(self.root, "ls-files", "--stage", "-v", "-z", limit=24 << 20)

    def entries(self, records, visible=allowed_name):
        """Stage-0 normal files, plus explicit unknowns for masked/unmerged entries."""
        entries = {}
        for row in records.split(b"\0"):
            if not row:
                continue
            prefix, _, raw = row.partition(b"\t")
            flag, mode, oid, stage = prefix.split()
            name = os.fsdecode(raw)
            if not visible(name):
                continue
            regular = mode in (b"100644", b"100755") and stage == b"0"
            entries[name] = oid.decode() if regular and flag == b"H" else None
        return entries

    def objects(self, entries, *, limit=MAX_FILE):
        """Read immutable local blobs by object ID. Do not run filters or lazy fetches."""
        names = list(entries)
        ids = [entries[p] for p in names]
        if not all(re.fullmatch(r"[0-9a-f]{40,64}", oid) for oid in ids):
            raise ValueError("Expected object IDs")
        if not names:
            return {}
        rows = git(
            self.root, "cat-file", "--batch-check", data="".join(oid + "\n" for oid in ids).encode()
        )
        pending, total, result = [], 0, {}
        for name, row in zip(names, rows.splitlines()):
            info = row.split()
            if len(info) != 3 or info[0].decode() != entries[name] or info[1] != b"blob":
                continue
            size = int(info[2])
            if size > limit:
                continue
            if total + size > 6 << 20:
                self._load_batch(pending, result)
                pending, total = [], 0
            pending.append((name, info[0], size))
            total += size
        self._load_batch(pending, result)
        return result

    def blobs(self, ref, paths, *, limit=MAX_FILE):
        """Return bytes for readable blobs, None for absences, omit unavailable inputs.

        A missing key means we cannot infer a deletion. Size checks run before reading.
        """
        names = [p for p in paths if allowed_name(p)]
        if not names or not ref:
            return dict.fromkeys(names)
        if ref != ":" and not re.fullmatch("[a-f0-9]{40,64}", ref):
            raise ValueError("Expected a commit object id")
        prefix = ("" if ref == ":" else ref) + ":"
        requested = b"".join(os.fsencode(prefix + path) + b"\n" for path in names)
        rows = git(self.root, "cat-file", "--batch-check", data=requested).split(b"\n")
        todo, total, result = [], 0, {}
        for name, line in zip(names, rows):
            if line == os.fsencode(prefix + name) + b" missing":
                result[name] = None
                continue
            fields = line.split(b" ")
            if len(fields) != 3 or fields[1] != b"blob" or not fields[2].isdigit():
                continue
            size = int(fields[2])
            if size > limit:
                continue
            if total + size > 6 << 20:
                self._load_batch(todo, result)
                todo, total = [], 0
            todo.append((name, fields[0], size))
            total += size
        self._load_batch(todo, result)
        return result

    def _load_batch(self, todo, result):
        if not todo:
            return
        raw = git(
            self.root,
            "cat-file",
            "--batch",
            limit=7 << 20,
            data=b"".join(oid + b"\n" for _, oid, _ in todo),
        )
        pos = 0
        for name, oid, size in todo:
            eol = raw.index(b"\n", pos)
            if raw[pos:eol].split() != [oid, b"blob", str(size).encode()]:
                raise GitError("Git contents changed during read")
            result[name] = raw[eol + 1 : eol + 1 + size]
            pos = eol + 2 + size

    def refs(self, limit=16, extra=()):
        fmt = "%(refname)%09%(objectname)%09%(committerdate:unix)%09%(symref)"
        args = ["for-each-ref", "--sort=-committerdate", "--format=" + fmt]
        if extra:
            patterns = [
                prefix + name
                for name in extra
                if valid_ref(name)
                for prefix in ("refs/heads/", "refs/remotes/origin/", "refs/remotes/")
            ]
            if not patterns:
                return []
            args += patterns
        else:
            args.extend(["--count=" + str(limit), "refs/heads", "refs/remotes/origin"])
        rows = []
        for row in os.fsdecode(git(self.root, *args)).splitlines():
            full, sha, timestamp, sym = row.split("\t")
            if sym or not timestamp.isdigit() or (extra and full not in patterns):
                continue
            tracking = full.startswith("refs/remotes/")
            name = full[len("refs/remotes/") :] if tracking else full[len("refs/heads/") :]
            if tracking and name.startswith("origin/") and name not in extra:
                name = name[len("origin/") :]
            if valid_ref(name):
                rows.append(
                    (label(name), sha, int(timestamp), "remote-tracking" if tracking else "local-branch")
                )
        return rows
