"""Short transactions over a private SQLite ledger scoped by Git common directory."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import sqlite3
import stat
import time
from contextlib import contextmanager
from functools import cached_property
from pathlib import Path
from types import SimpleNamespace

from . import __version__
from .git import DETACHED
from .origins import source as input_source
from .privacy import allowed_name, digest, encode, public_note, read_file
from .rules import record_stamp, rules, verify_source

# Keep the ledger marker compatible with 1.0 processes still serving the same user.
# Changing it makes older clients erase activity stamps. Only the parser inputs changed.
INDEX_VERSION = "7"
PARSER_VERSION = INDEX_VERSION + ".3"
DAY = 86400
CLIENTS = ("codex", "claude", "antigravity", "cli", "mcp")
FINAL = ("done", "abandoned", "superseded", "integrated")
STATUSES = ("pending", "active", "blocked", "ended") + FINAL
KINDS = ("provide", "use", "decide", "propose")
SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
 id TEXT PRIMARY KEY, client TEXT, tree TEXT, branch TEXT, head TEXT, base_oid TEXT,
 started INTEGER, seen INTEGER, status TEXT, title TEXT, revision INTEGER, details TEXT);
CREATE TABLE IF NOT EXISTS touches(
 actor TEXT REFERENCES sessions ON DELETE CASCADE, path TEXT, mode TEXT, meta TEXT,
 seen INTEGER, PRIMARY KEY(actor,path));
CREATE INDEX IF NOT EXISTS touched ON touches(path);
CREATE TABLE IF NOT EXISTS declarations(
 actor TEXT, kind TEXT, name TEXT, value TEXT, source TEXT, stamp TEXT, seen INTEGER,
 PRIMARY KEY(actor,kind,name));
CREATE TABLE IF NOT EXISTS mail(
 id TEXT PRIMARY KEY, sender TEXT, recipient TEXT, body TEXT, created INTEGER, ack INTEGER);
CREATE INDEX IF NOT EXISTS unread ON mail(recipient,ack);
CREATE TABLE IF NOT EXISTS notices(actor TEXT, key TEXT, seen INTEGER, PRIMARY KEY(actor,key));
CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, data TEXT, seen INTEGER);
CREATE TABLE IF NOT EXISTS receipts(key TEXT PRIMARY KEY, actor TEXT, tag TEXT, head TEXT,
 status TEXT, started INTEGER, ended INTEGER, run TEXT);
INSERT OR IGNORE INTO cache VALUES('index-version','"INDEX_REVISION"',0);
INSERT OR IGNORE INTO cache VALUES('sanitized-lexer','"PARSER_REVISION"',0);
PRAGMA user_version=1;
""".replace("INDEX_REVISION", INDEX_VERSION).replace("PARSER_REVISION", PARSER_VERSION)


def _session_parts(session):
    # Keep the original identity by default. A launcher can isolate two resumptions
    # of exactly the same conversation. No terminal names or process ids are saved.
    terminal = os.environ.get("WORKMESH_TERMINAL")
    return (session, "terminal", terminal) if terminal else (session,)


def actor_id(repo, client, session):
    return digest(repo.key, repo.tid, repo.branch, client, *_session_parts(session))[:16]


def lineage_id(repo, client, session):
    return digest(repo.key, client, *_session_parts(session))[:20]


def phase(row, now, ttl):
    if row["status"] not in ("active", "pending", "blocked"):
        return row["status"]
    return row["status"] if 0 <= now - row["seen"] <= ttl else "idle"


def private_dir(path):
    if not path.is_absolute():
        raise ValueError("Use an absolute state directory")
    if os.name == "nt":
        from .windows import local, private

        local(path, missing=True)
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        local(path)
        private(path)
        return path
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("State directory must be private, owned and not a symlink")
    return path


def home():
    if os.environ.get("WORKMESH_HOME"):
        return Path(os.environ["WORKMESH_HOME"])
    if os.name == "nt":
        return (
            Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "Workmesh" / "state"
        )
    return Path.home() / ".local/state/workmesh"


def connect(path, fast):
    if path.parent.is_symlink():
        raise PermissionError("Refusing a linked state folder")
    for suffix in ("", "-wal", "-shm", "-journal"):
        p = Path(str(path) + suffix)
        try:
            if os.name == "nt":
                from .windows import local, private

                local(p, missing=True)
            st = p.lstat()
            if suffix and st.st_nlink == 0:
                # macOS can return an already unlinked WAL/SHM inode while
                # SQLite closes its last reader. Check the path again once.
                st = p.lstat()
        except FileNotFoundError:
            if suffix:
                continue
            # Closing an unrelated descriptor on a live SQLite file can drop
            # the process's POSIX locks. Only open it if we create it.
            try:
                fd = os.open(
                    p, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600
                )
            except FileExistsError:
                st = p.lstat()
            else:
                os.close(fd)
                if os.name != "nt":
                    continue
                st = p.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise PermissionError("Unsafe database file")
        if os.name == "nt":
            try:
                local(p)
                private(p)
            except FileNotFoundError:
                if not suffix:
                    raise
        elif st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise PermissionError("Unsafe database permissions")
    # A short concurrent editor or checkpoint should not discard a completed edit.
    db = sqlite3.connect(path, timeout=0.35 if fast else 2.5, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA foreign_keys=ON")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            # SQLite may briefly return BUSY without invoking its handler during first WAL setup.
            for retry in range(3):
                try:
                    db.execute("PRAGMA journal_mode=WAL").fetchone()
                    db.executescript("BEGIN IMMEDIATE;" + SCHEMA + "COMMIT;")
                    break
                except sqlite3.OperationalError as exc:
                    db.rollback()
                    if "locked" not in str(exc) or retry == 2:
                        raise
                    time.sleep(0.008 * (retry + 1))
        elif version != 1:
            raise ValueError("Update Workmesh to read this ledger")
        db.execute("PRAGMA synchronous=NORMAL")
        return db
    except Exception:
        db.close()
        raise


def permitted(repo):
    """The launcher of a limited installation names the shared Git directories it may read."""
    scope = os.environ.get("WORKMESH_PROJECTS")
    return scope is None or os.path.normcase(repo.common) in map(os.path.normcase, json.loads(scope))


def in_scope(cwd):
    """A quick look at the folders, before Git confirms the project. When in doubt, no."""
    if os.environ.get("WORKMESH_PROJECTS") is None:
        return True
    try:
        for folder in (Path(cwd), *Path(cwd).parents):
            dot = folder / ".git"
            if dot.is_file():
                gitdir = (folder / dot.read_text(encoding="utf-8").removeprefix("gitdir: ").strip()).resolve()
                dot = gitdir.parents[1] if gitdir.parent.name == "worktrees" else gitdir
            if dot.is_dir():
                return permitted(SimpleNamespace(common=dot.resolve()))
    except (OSError, ValueError, IndexError):
        pass
    return False


class Store:
    def __init__(self, repo, fast=False):
        if not permitted(repo):
            raise ValueError("Workmesh is not enabled for this project")
        self.repo = repo
        # Incidental editor drafts may be reused within a live inquiry, never as durable facts.
        self.drafts = {}
        self.path = private_dir(private_dir(home()) / repo.key) / "ledger.db"
        self.db = connect(self.path, fast)
        try:
            if any(row["branch"] == DETACHED for row in repo.worktrees):
                repo.identify_peers(
                    r[0]
                    for r in self.db.execute(
                        "SELECT DISTINCT tree FROM sessions WHERE branch GLOB ?", (DETACHED + " *",)
                    )
                )
            self.config = self.cached("config") or {}
            if self.config.get("base") and self.config["base"] != repo.base:
                repo.set_base(self.config["base"], tolerate_missing=True)
            if self.cached("sanitized-lexer") != PARSER_VERSION or (
                not fast and self.cached("index-version") != INDEX_VERSION
            ):
                self._retire_legacy_signals()
            if not fast and not self.cached("pruned", 12 * 3600):
                self.prune()
        except Exception:
            self.close()
            raise

    def _retire_legacy_signals(self):
        """Discard earlier derived identifiers, preserving intent, ownership and source stamps."""
        with self.transaction():
            if (
                self.cached("sanitized-lexer") == PARSER_VERSION
                and self.cached("index-version") == INDEX_VERSION
            ):
                return
            self.db.execute(
                "DELETE FROM cache WHERE key GLOB 'sig:*' OR key GLOB 'catalog:*' "
                "OR key GLOB 'quick:*' OR key GLOB 'ref:*'"
            )
            rows = self.db.execute("SELECT rowid,meta FROM touches WHERE meta!='{}'").fetchall()
            for row in rows:
                old = json.loads(row["meta"])
                stamps = {
                    k: old[k]
                    for k in ("stamp", "read_stamp")
                    if isinstance(old.get(k), str) and re.fullmatch(r"[0-9a-f]{64}|missing", old[k])
                }
                self.db.execute(
                    "UPDATE touches SET meta=? WHERE rowid=?",
                    (encode(dict(stamps, partial=True)), row["rowid"]),
                )
            self.cache("index-version", INDEX_VERSION)
            self.cache("sanitized-lexer", PARSER_VERSION)
        self.db.execute("PRAGMA wal_checkpoint(PASSIVE)")

    @property
    def scope(self):
        # An opaque diagnostic for comparing two windows. Never expose the hostname or path.
        st = self.path.stat()
        return {
            "version": __version__,
            "ttl_seconds": self.ttl,
            "ledger": digest(self.repo.key, self.path.resolve(), st.st_dev, st.st_ino)[:12],
            "other_hosts_observed": False,
            "other_clones_observed": False,
        }

    def close(self):
        self.drafts.clear()
        self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    @property
    def ttl(self):
        return self.config.get("ttl", 1800)

    @cached_property
    def conversations(self):
        from .threads import conversations

        return conversations(self.repo, time.time() - self.ttl)

    @cached_property
    def delegated(self):
        """Conversations that another one started to help it. Whoever started them talks to the person."""
        from .threads import delegates

        return delegates(self.repo, time.time() - DAY)

    def phase(self, row, now):
        """T3 knows when a conversation closes. Elsewhere only a long silence tells."""
        info = row["details"]
        lineage = (json.loads(info) if isinstance(info, str) else info).get("lineage")
        if row["status"] not in ("active", "pending", "blocked") or lineage not in self.conversations:
            return phase(row, now, self.ttl)
        closed = self.conversations[lineage]
        return row["status"] if closed is None or row["seen"] > closed else "ended"

    def is_open(self, lineage):
        return self.conversations.get(lineage, 0) is None

    def configure(self, changes):
        if not isinstance(changes, dict) or changes.keys() - {
            "ttl",
            "exclude",
            "enabled",
            "base",
            "guard",
            "questions",
        }:
            raise ValueError("Use only ttl, exclude, enabled, base, guard and questions")
        for name in ("enabled", "guard", "questions"):
            if name in changes and not isinstance(changes[name], bool):
                raise ValueError("Expected true or false")
        if "ttl" in changes and (type(changes["ttl"]) is not int or not 60 <= changes["ttl"] <= DAY):
            raise ValueError("ttl must be 60–86400 seconds")
        globs = changes.get("exclude", [])
        if (
            not isinstance(globs, list)
            or len(globs) > 48
            or any(not isinstance(p, str) or len(p) > 180 or not p for p in globs)
        ):
            raise ValueError("Use a short list of relative exclusion patterns")
        if "base" in changes:
            self.repo.set_base(changes["base"])
        with self.transaction():
            self.drafts.clear()
            self.config = {**(self.cached("config") or {}), **changes}
            self.cache("config", self.config)
            # Discussions and message metadata are session state. Neither
            # contains source code, and changing a setting cannot settle a dispute.
            self.db.execute(
                "DELETE FROM cache WHERE key NOT IN ('config','pruned','pulls','index-version','sanitized-lexer') "
                "AND key NOT GLOB 'discussion:*' AND key NOT GLOB 'delivery:*' AND key NOT GLOB 'box:*'"
            )
            if "exclude" in changes:
                asked = self.db.execute("SELECT key,data FROM cache WHERE key GLOB 'box:*'").fetchall()
                # A disagreement is about a name such as session.expiry, which is not a path.
                files = {
                    key: [part["item"] for part in json.loads(data)["about"] if part["kind"] != "choice"]
                    for key, data in asked
                }
                self.db.executemany(
                    "DELETE FROM cache WHERE key=?",
                    [(key,) for key, paths in files.items() if not all(map(self.visible, paths))],
                )
                paths = self.db.execute(
                    "SELECT path FROM touches UNION SELECT source FROM declarations WHERE source != ''"
                )
                excluded = [(row[0],) for row in paths if not self.visible(row[0])]
                self.db.executemany("DELETE FROM touches WHERE path=?", excluded)
                self.db.executemany("DELETE FROM declarations WHERE source=?", excluded)
        if "exclude" in changes:
            # Best effort with live readers. The logical purge already committed.
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def visible(self, name):
        return allowed_name(name) and not any(
            fnmatch.fnmatchcase(name, g) for g in self.config.get("exclude", [])
        )

    def cache(self, key, data):
        row = (key, encode(data), int(time.time()))
        if key.startswith(("sig:", "quick:", "ref:", "catalog:")):
            # The policy comparison and the write are one atomic SQLite statement.
            self.db.execute(
                "INSERT OR REPLACE INTO cache SELECT ?,?,? "
                "WHERE COALESCE((SELECT data FROM cache WHERE key='config'),'{}')=?",
                (*row, encode(self.config)),
            )
        else:
            self.db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", row)

    def cached(self, key, age=None):
        row = self.db.execute("SELECT data,seen FROM cache WHERE key=?", (key,)).fetchone()
        if row and (age is None or 0 <= time.time() - row["seen"] <= age):
            return json.loads(row["data"])
        return None

    def signatures(self, keys):
        """Fetch only content-addressed metadata, with bounded SQL parameters."""
        for start in range(0, len(keys), 300):
            block = keys[start : start + 300]
            slots = ",".join("?" for _ in block)
            for row in self.db.execute(f"SELECT key,data FROM cache WHERE key IN ({slots})", block):
                try:
                    value = json.loads(row["data"])
                    if isinstance(value, dict):
                        yield row["key"], value
                except (ValueError, RecursionError):
                    # A damaged derived row is a miss. Only the document can restore it.
                    continue

    def save_signatures(self, pairs):
        """Pre-encode outside short writes. A newer privacy policy wins over a stale scan."""
        now = int(time.time())
        rows = [(key, encode(value), now) for key, value in pairs]
        for start in range(0, len(rows), 64):
            with self.transaction():
                if (self.cached("config") or {}) != self.config:
                    return False
                self.db.executemany(
                    "INSERT OR REPLACE INTO cache VALUES(?,?,?)", rows[start : start + 64]
                )
        return True

    def prune(self):
        now = int(time.time())
        with self.transaction():
            # Once the session is gone, a sourced decision can outlive its author.
            # Never remove the only evidence that a decision was withdrawn first.
            self.db.execute(
                "DELETE FROM declarations WHERE stamp NOT GLOB 'prior:*' AND actor IN "
                "(SELECT id FROM sessions WHERE seen < ? AND status IN ('abandoned','superseded'))",
                (now - 14 * DAY,),
            )
            self.db.execute("DELETE FROM sessions WHERE seen < ?", (now - 14 * DAY,))
            self.db.execute("DELETE FROM mail WHERE created < ?", (now - 3 * DAY,))
            self.db.execute(
                "DELETE FROM cache WHERE key GLOB 'delivery:*' AND seen < ?", (now - 3 * DAY,)
            )
            self.db.execute("DELETE FROM declarations WHERE seen < ?", (now - 30 * DAY,))
            self.db.execute("DELETE FROM notices WHERE seen < ?", (now - DAY,))
            self.db.execute(
                "DELETE FROM cache WHERE key NOT IN ('config','index-version','sanitized-lexer') AND seen < ?",
                (now - 7 * DAY,),
            )
            self.db.execute("DELETE FROM cache WHERE key GLOB 'quick:*' AND seen < ?", (now - 300,))
            self.db.execute("DELETE FROM receipts WHERE started < ?", (now - DAY,))
            self.db.execute(
                "DELETE FROM cache WHERE key LIKE 'sig:%' AND rowid NOT IN "
                "(SELECT rowid FROM cache WHERE key LIKE 'sig:%' ORDER BY seen DESC LIMIT 5000)"
            )
            self.db.execute(
                "DELETE FROM cache WHERE key GLOB 'catalog:*' AND rowid NOT IN "
                "(SELECT rowid FROM cache WHERE key GLOB 'catalog:*' ORDER BY seen DESC LIMIT 30000)"
            )
            self.cache("pruned", now)

    def get(self, actor):
        row = self.db.execute("SELECT * FROM sessions WHERE id=?", (actor,)).fetchone()
        return dict(row) if row else None

    def own(self, actor):
        row = self.get(actor)
        if row and row["tree"] == self.repo.tid and row["branch"] == self.repo.branch:
            return row
        return None

    def _renew_edits(self, actor, touches, now):
        """Keep the old edit as evidence while a new plan or pre-edit is in flight."""
        wanted = {path: mode for _, path, mode, _, _ in touches if mode in ("plan", "intent")}
        if not wanted:
            return
        marks = ",".join("?" for _ in wanted)
        rows = self.db.execute(
            f"SELECT path,meta FROM touches WHERE actor=? AND mode='edit' AND path IN ({marks})",
            (actor, *wanted),
        )
        updates = []
        for path, raw in rows:
            meta = json.loads(raw)
            if meta.get("observed_head", self.repo.head) == self.repo.head:
                continue
            mode = wanted[path]
            prior = meta.get("renewal", {})
            if (
                mode == "intent"
                and prior.get("mode") == "plan"
                and prior.get("actor") == actor
                and 0 <= now - prior["at"] <= self.ttl
            ):
                continue
            meta["renewal"] = {"mode": mode, "at": now, "actor": actor}
            updates.append((encode(meta), actor, path))
        self.db.executemany("UPDATE touches SET meta=? WHERE actor=? AND path=?", updates)

    def update(
        self,
        actor,
        client,
        *,
        event="",
        title=None,
        status=None,
        files=None,
        declarations=(),
        expected=None,
        details=None,
        replace=False,
    ):
        repo, now = self.repo, int(time.time())
        if client not in CLIENTS or not re.fullmatch(r"[0-9a-f]{16}", actor):
            raise ValueError("Unknown client or session")
        if status is not None and status not in STATUSES:
            raise ValueError("Invalid task status")
        if title is not None:
            title = public_note(title)
        notes = []
        declarations = list(declarations)
        paths = {d[3] for d in declarations if d[3] and self.visible(d[3])}
        sources = {p: read_file(repo.root, p) for p in repo.allowed(sorted(paths))} if paths else {}
        for kind, key, value, source in declarations:
            if kind not in KINDS or not re.fullmatch(r"[\w./:@-]{1,90}", key):
                raise ValueError("Invalid contract or decision key")
            data = sources.get(source)
            if source and data is None:
                raise ValueError("Source must be a local, readable, non-private file")
            notes.append(
                (
                    actor,
                    kind,
                    public_note(key),
                    public_note(value, 100),
                    source,
                    record_stamp(source, data, key, kind, value) if source else repo.head,
                    now,
                )
            )
        touches = [
            (actor, p, mode, encode(dict(meta, observed_head=repo.head)), now)
            for p, (mode, meta) in (files or {}).items()
            if self.visible(p)
        ]
        with self.transaction():
            if (self.cached("config") or {}) != self.config:
                raise ValueError("Local privacy settings changed. Refresh before recording work.")
            old = self.get(actor)
            if old and (old["client"], old["tree"], old["branch"]) != (client, repo.tid, repo.branch):
                raise ValueError("Session belongs to another context")
            revision = old["revision"] if old else 0
            if expected is not None and expected != revision:
                raise ValueError("Session changed. Refresh before updating.")
            # Antigravity emits another PreInvocation to compose the final answer.
            # A passive event after finish must not revive the session or erase its handoff.
            if (
                old
                and old["status"] in FINAL
                and event in ("PreInvocation", "SessionEnd", "PostToolUse")
            ):
                return old
            reset = replace or bool(
                old
                and old["status"] in FINAL
                and (event in ("SessionStart", "UserPromptSubmit", "PreToolUse") or title is not None)
            )
            if (
                old
                and old["status"] in ("abandoned", "superseded")
                and (reset or (status and status not in ("abandoned", "superseded")))
            ):
                self.db.execute(
                    "DELETE FROM declarations WHERE actor=? AND stamp NOT GLOB 'prior:*'", (actor,)
                )
            if reset:
                self.db.execute("DELETE FROM touches WHERE actor=?", (actor,))
                self.db.execute("DELETE FROM declarations WHERE actor=? AND kind!='decide'", (actor,))
                # Distinguish inherited decisions even when two tasks start in
                # the same second. A new decision for that key replaces this tag.
                self.db.execute(
                    "UPDATE declarations SET stamp='prior:' || stamp "
                    "WHERE actor=? AND stamp NOT GLOB 'prior:*'",
                    (actor,),
                )
                self.db.execute("DELETE FROM notices WHERE actor=?", (actor,))
                # A new task in the same conversation. Its open questions and replies still belong to it.
                before = json.loads(old["details"]) if old else {}
                details = {**{k: before[k] for k in ("lineage", "family") if k in before}, **(details or {})}
                old = None
            prior = old or {}
            state = status or prior.get("status", "active")
            if event == "SessionEnd" and state not in FINAL:
                state = "ended"
            elif state == "ended" and (event or (title is not None and status is None)):
                state = "active"
            text = title if title is not None else prior.get("title", "")
            extra = {**json.loads(prior.get("details", "{}")), **(details or {})}
            extra.pop("via_child", None)
            if event == "SessionStart":
                extra.pop("input", None)
                extra.pop("input_turn", None)
            if "input" in (details or {}):
                history = extra.get("inputs", [])
                if details["input"]:
                    extra["input"] = dict(details["input"])
                    extra["input_turn"] = extra["input"].pop("_turn", None)
                if details["input"] or (history and history[-1].get("channel") != "unknown"):
                    tag = extra["input"] or {"channel": "unknown", "at": now}
                    extra["inputs"] = [*history[-7:], tag]
            if ("input" in (details or {}) or event == "SessionStart") and extra.get("lineage"):
                self._clear_other_inputs(actor, client, extra["lineage"], now)
            if reset or (old and phase(old, now, self.ttl) in ("ended", "idle")):
                # A pause invalidates the evidence, not the task. Records from
                # before this distinction used the activity epoch for both.
                extra["task_epoch"] = (
                    revision + 1 if reset else extra.get("task_epoch", extra.get("epoch", 0))
                )
                extra["epoch"] = revision + 1
            self.db.execute(
                "INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET head=excluded.head,started=excluded.started,"
                "base_oid=excluded.base_oid,seen=excluded.seen,status=excluded.status,"
                "title=excluded.title,revision=excluded.revision,details=excluded.details",
                (
                    actor,
                    client,
                    repo.tid,
                    repo.branch,
                    repo.head,
                    prior.get("base_oid", repo.base_oid),
                    prior.get("started", now),
                    now,
                    state,
                    text,
                    revision + 1,
                    encode(extra),
                ),
            )
            if not old and not reset and extra.get("lineage") and event != "SessionEnd":
                # A branch cut at the same commit may preserve work in this checkout.
                # Never carry plans, decisions or mail over to another actor.
                for peer in self.db.execute(
                    "SELECT id,details FROM sessions WHERE tree=? AND head=? AND client=? "
                    "AND id!=? AND status IN ('active','blocked','pending') AND seen>=? ORDER BY seen DESC LIMIT 32",
                    (repo.tid, repo.head, client, actor, now - self.ttl),
                ):
                    if json.loads(peer["details"]).get("lineage") == extra["lineage"]:
                        self.db.execute(
                            "INSERT OR IGNORE INTO touches SELECT ?,path,mode,meta,seen "
                            "FROM touches WHERE actor=? AND mode='edit'",
                            (actor, peer["id"]),
                        )
                        break
            changed = self.db.executemany(
                "INSERT INTO touches VALUES(?,?,?,?,?) ON CONFLICT(actor,path) "
                "DO UPDATE SET mode=excluded.mode,meta=excluded.meta,seen=excluded.seen "
                "WHERE excluded.mode NOT IN ('plan','intent') OR touches.mode='intent' "
                "OR (touches.mode='plan' AND excluded.mode='plan')",
                touches,
            )
            if changed.rowcount < len(touches):
                self._renew_edits(actor, touches, now)
            self.db.executemany(
                "DELETE FROM declarations WHERE actor=? AND kind='propose' AND name=?",
                [(actor, n[2]) for n in notes if n[1] == "decide"],
            )
            self.db.executemany("INSERT OR REPLACE INTO declarations VALUES(?,?,?,?,?,?,?)", notes)
            if extra.get("family") and state not in FINAL:
                self._refresh_parent(client, extra["family"], now)
            return self.get(actor)

    def _clear_other_inputs(self, actor, client, lineage, now):
        """Only the latest checkout used by this conversation may carry its current label."""
        rows = self.db.execute(
            "SELECT id,details FROM sessions WHERE client=? AND id<>? AND seen>=? AND details LIKE ?",
            (client, actor, now - 600, '%"input":{%'),
        ).fetchall()
        for row in rows:
            info = json.loads(row["details"])
            if info.get("lineage") == lineage and (info.get("input") or info.get("input_turn")):
                info.pop("input", None)
                info.pop("input_turn", None)
                self.db.execute(
                    "UPDATE sessions SET details=?,revision=revision+1 WHERE id=?",
                    (encode(info), row["id"]),
                )

    def _refresh_parent(self, client, family, now):
        # Keep a single waiting contact address while its child is working.
        # Never revive an ended conversation, switch context or infer a person.
        branches = {w["id"]: w["branch"] for w in self.repo.worktrees}
        parents = []
        for row in self.db.execute(
            "SELECT id,tree,branch,seen,details FROM sessions WHERE client=? "
            "AND status IN ('active','blocked','pending') ORDER BY seen DESC LIMIT 128",
            (client,),
        ):
            if branches.get(row["tree"]) != row["branch"]:
                continue
            info = json.loads(row["details"])
            if info.get("lineage") == family:
                parents.append((row, info))
        if len(parents) != 1:
            return
        row, info = parents[0]
        if now - row["seen"] < self.ttl // 2:
            return
        info["via_child"] = True
        info.pop("input", None)
        self.db.execute(
            "UPDATE sessions SET seen=?,details=?,revision=revision+1 WHERE id=?",
            (now, encode(info), row["id"]),
        )

    def end_lineage(self, client, lineage):
        """A single client conversation may have routed edits to multiple linked trees."""
        with self.transaction():
            actors = [
                (row["id"],)
                for row in self.db.execute(
                    "SELECT id,details FROM sessions WHERE client=? AND status IN ('active','blocked','pending')",
                    (client,),
                )
                if lineage
                in ((details := json.loads(row["details"])).get("lineage"), details.get("family"))
            ]
            self.db.executemany(
                "UPDATE sessions SET status='ended', revision=revision+1 WHERE id=?", actors
            )

    def sessions(self, limit=128):
        now = int(time.time())
        alive = {w["id"]: w["branch"] for w in self.repo.worktrees}
        result = []
        for r in self.db.execute(
            "SELECT * FROM sessions ORDER BY seen DESC,revision DESC LIMIT ?", (limit,)
        ):
            row = dict(r)
            row["details"] = json.loads(row["details"])
            row["phase"] = self.phase(row, now)
            if (
                row["phase"] not in FINAL
                and row["tree"] in alive
                and alive[row["tree"]] != row["branch"]
            ):
                row["phase"] = "switched"
            if row["phase"] not in FINAL and row["tree"] not in alive:
                row["phase"] = "unavailable"
            row["age"] = max(0, now - row["seen"])
            result.append(row)
        return result

    def touches(self, actor):
        rows = self.db.execute(
            "SELECT path,mode,meta,seen FROM touches WHERE actor=? ORDER BY seen DESC,path LIMIT 160",
            (actor,),
        )
        return {
            r["path"]: {"mode": r["mode"], "meta": json.loads(r["meta"]), "seen": r["seen"]}
            for r in rows
            if self.visible(r["path"])
        }

    def declarations(self):
        result = []
        contexts = {w["id"]: w for w in self.repo.worktrees}
        sources = {}

        def confirmed(row, root):
            path = row["source"]
            key = (root, path)
            if key not in sources:
                raw = read_file(root, path)
                sources[key] = (raw, None)
            raw, parsed = sources[key]
            if raw and parsed is None and row["stamp"].startswith("rule:"):
                parsed = rules(raw)
                sources[key] = (raw, parsed)
            return verify_source(row, raw, parsed or {})

        from .git import GitError

        rows = self.db.execute(
            "SELECT d.*,s.tree,s.branch,s.status FROM declarations d "
            "LEFT JOIN sessions s ON s.id=d.actor ORDER BY d.seen DESC LIMIT 256"
        ).fetchall()

        # Batch exclusions once per relevant checkout. A file that became
        # ignored must be filtered before reading it or redisplaying its value.
        def selected_root(r):
            tree = contexts.get(r["tree"])
            return tree["root"] if tree and r["branch"] == tree["branch"] else self.repo.root

        wanted = {}
        for row in rows:
            if row["source"] and self.visible(row["source"]):
                wanted.setdefault(selected_root(row), set()).add(row["source"])
        allowed = {}
        for root, names in wanted.items():
            try:
                allowed[root] = set(self.repo.allowed(sorted(names), root=root))
            except (GitError, OSError):
                allowed[root] = set()
        for r in rows:
            row = dict(r)
            if row["source"] and row["source"] not in allowed.get(selected_root(row), ()):
                continue
            tree = contexts.get(row["tree"])
            inherited = row["stamp"].startswith("prior:")
            row["stamp"] = row["stamp"].removeprefix("prior:")
            if row["status"] in ("abandoned", "superseded") and not inherited:
                validity = "superseded"
            elif not tree or row["branch"] != tree["branch"]:
                validity = "other-context"
                # Only a documented decision can outlast its original checkout.
                # Require the exact same source in the checkout asking the question.
                if row["kind"] == "decide" and row["source"] and confirmed(row, self.repo.root):
                    validity = "current"
                    row["verified_in"] = self.repo.tid
            elif row["source"]:
                validity = "current" if confirmed(row, tree["root"]) else "source-changed"
            else:
                validity = "current" if tree["head"] == row["stamp"] else "head-changed"
            row["validity"] = "expired" if row.get("expired") else validity
            result.append(row)
        return result

    def send(self, actor, to, body, channel=None, speaker=None):
        body = public_note(body)
        now = int(time.time())
        with self.transaction():
            sender = self.own(actor)
            if not sender:
                raise ValueError("Choose an existing sender")
            recipient = self.get(to)
            if recipient and not any(
                tree["id"] == recipient["tree"] and tree["branch"] == recipient["branch"]
                for tree in self.repo.worktrees
            ):
                raise ValueError("Recipient changed branch or worktree. Refresh the status.")
            origin = input_source(json.loads(sender["details"]), channel, speaker, now=now)
            return self.enqueue(actor, to, body, now, origin)

    def enqueue(self, actor, to, body, now, origin=None):
        """Queue a validated message inside the caller's transaction."""
        if not self.own(actor) or actor == to or not self.get(to):
            raise ValueError("Choose another registered session in this project")
        last = self.db.execute(
            "SELECT m.id FROM mail m LEFT JOIN cache c ON c.key='delivery:'||m.id "
            "WHERE m.sender=? AND m.recipient=? AND m.body=? AND m.ack IS NULL AND m.created>=? "
            "AND coalesce(c.data, 'null')=?",
            (actor, to, body, now - 600, encode(origin)),
        ).fetchone()
        if last:
            return last[0]
        mid = digest(actor, to, body, time.time_ns())[:16]
        self.db.execute("INSERT INTO mail VALUES(?,?,?,?,?,NULL)", (mid, actor, to, body, now))
        if origin:
            self.cache("delivery:" + mid, origin)
        return mid

    def inbox(self, actor):
        if not self.own(actor):
            return []
        rows = self.db.execute(
            "SELECT m.*, c.data AS origin FROM mail m LEFT JOIN cache c ON c.key='delivery:'||m.id "
            "WHERE m.recipient=? AND m.ack IS NULL AND m.created>=? ORDER BY m.created,m.rowid LIMIT 50",
            (actor, int(time.time()) - 3 * DAY),
        )
        result = []
        for row in rows:
            message = dict(row)
            origin = message.pop("origin")
            if origin:
                message["origin"] = json.loads(origin)
            result.append(message)
        return result

    def ack(self, actor, mid):
        return bool(
            self.own(actor)
            and self.db.execute(
                "UPDATE mail SET ack=? WHERE recipient=? AND id=? AND ack IS NULL",
                (int(time.time()), actor, mid),
            ).rowcount
        )

    def notice_due(self, actor, key, seconds=900):
        row = self.db.execute(
            "SELECT seen FROM notices WHERE actor=? AND key=?", (actor, digest(key))
        ).fetchone()
        return not row or not 0 <= int(time.time()) - row["seen"] < seconds

    def notify_once(self, actor, key, seconds=900):
        now = int(time.time())
        return bool(
            self.db.execute(
                "INSERT INTO notices VALUES(?,?,?) ON CONFLICT(actor,key) DO UPDATE SET seen=excluded.seen "
                "WHERE notices.seen<=? OR notices.seen>?",
                (actor, digest(key), now, now - seconds, now),
            ).rowcount
        )
