import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from workmesh.git import Repo
from workmesh.state import Store

ROOT = Path(__file__).resolve().parents[1]


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    ).stdout.rstrip()


def put(root, path, text):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    return file


class Project(unittest.TestCase):
    asking = False  # The other tests measure the plain notices.
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="workmesh test ")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.root = self.tmp / "project"
        self.env = patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "USERPROFILE": str(self.home),
                "WORKMESH_HOME": str(self.home / "state"),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_NAME": "Fixture",
                "GIT_COMMITTER_NAME": "Fixture",
                "GIT_AUTHOR_EMAIL": "test@example.invalid",
                "GIT_COMMITTER_EMAIL": "test@example.invalid",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        if not self.asking:
            quiet = patch("workmesh.hook.ASKING", ())
            quiet.start()
            self.addCleanup(quiet.stop)
        self.init(self.root)

    def init(self, root):
        root.mkdir()
        git(root, "init", "-q", "-b", "main")
        put(root, ".gitignore", "ignored/\nlocal.txt\n")
        put(root, "common.ts", "export type Order = { id: string }\n")
        self.commit(root, "initial")

    def commit(self, root, title="fixture"):
        git(root, "add", "--", ".")
        git(root, "commit", "-qm", title)
        return git(root, "rev-parse", "HEAD")

    def tree(self, branch="feature"):
        path = self.tmp / (branch.replace("/", "-") + " tree")
        git(self.root, "worktree", "add", "-qb", branch, str(path))
        return path


class Conversations(Project):
    """A project whose conversations T3 also knows."""

    def setUp(self):
        super().setUp()
        self.base = self.home / ".t3/userdata/statev2.sqlite"
        self.base.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.base)) as t3, t3:
            t3.execute(
                "CREATE TABLE orchestration_v2_projection_threads(thread_id TEXT PRIMARY KEY, title TEXT,"
                "active_provider_thread_id TEXT, archived_at TEXT, deleted_at TEXT, payload_json TEXT,"
                "project_id TEXT, updated_at TEXT)"
            )
            t3.execute("CREATE TABLE projection_projects(project_id TEXT PRIMARY KEY, workspace_root TEXT)")
            t3.execute("INSERT INTO projection_projects VALUES('here',?)", (str(self.root),))
            t3.execute("INSERT INTO projection_projects VALUES('elsewhere',?)", (str(self.tmp / "other"),))
            t3.execute(
                "CREATE TABLE orchestration_v2_projection_provider_threads("
                "provider_thread_id TEXT PRIMARY KEY, driver TEXT, payload_json TEXT)"
            )
        for ctx in (
            patch("workmesh.hook.schedule"),
            patch("workmesh.devices.Path.home", return_value=self.home),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def thread(self, session, driver="claudeAgent", title="NEVER_RECORD_TITLE", project="here", **payload):
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with closing(sqlite3.connect(self.base)) as t3, t3:
            t3.execute(
                "INSERT INTO orchestration_v2_projection_threads VALUES(?,?,?,NULL,NULL,?,?,?)",
                ("t-" + session, title, "p-" + session, json.dumps(payload), project, now),
            )
            t3.execute(
                "INSERT INTO orchestration_v2_projection_provider_threads VALUES(?,?,?)",
                ("p-" + session, driver, json.dumps({"nativeThreadRef": {"nativeId": session}})),
            )

    def settle(self, session, at):
        moment = datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")
        with closing(sqlite3.connect(self.base)) as t3, t3:
            t3.execute(
                "UPDATE orchestration_v2_projection_threads SET payload_json=? WHERE thread_id=?",
                (json.dumps({"settledAt": moment}), "t-" + session),
            )

    def age(self, seconds):
        with closing(Store(Repo(self.root))) as db:
            db.db.execute("UPDATE sessions SET seen=seen-?", (seconds,))
            db.db.execute("UPDATE touches SET seen=seen-?", (seconds,))
