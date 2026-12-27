"""T3 says which conversations stay open. Silence only decides where T3 cannot."""

import json
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from unittest.mock import patch

from support import Project
from test_hooks import event

from workmesh.git import Repo
from workmesh.hook import handle
from workmesh.report import compact, text_status
from workmesh.service import publish, report
from workmesh.state import Store, actor_id

HOURS = 5 * 3600


class Threads(Project):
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

    def plan(self, session, client="claude"):
        handle(client, event(self.root, client, session, "SessionStart"))
        with closing(Store(Repo(self.root))) as db:
            actor = actor_id(db.repo, client, session)
            publish(db, client, session, actor=actor, title="Change the order", paths=["common.ts"])
        return actor

    def age(self, seconds):
        with closing(Store(Repo(self.root))) as db:
            db.db.execute("UPDATE sessions SET seen=seen-?", (seconds,))
            db.db.execute("UPDATE touches SET seen=seen-?", (seconds,))

    def warning(self, reader="reader"):
        """What another session hears when it goes to edit the planned file."""
        return str(handle("codex", event(self.root, "codex", reader, "PreToolUse", "common.ts")))

    def test_a_quiet_open_conversation_keeps_its_plan(self):
        self.thread("quiet")
        writer = self.plan("quiet")
        self.age(HOURS)
        self.assertIn(writer, self.warning())

    def test_a_stopped_process_does_not_end_an_open_conversation(self):
        self.thread("quiet")
        writer = self.plan("quiet")
        handle("claude", event(self.root, "claude", "quiet", "SessionEnd"))
        self.assertIn(writer, self.warning("while-stopped"))
        handle("claude", event(self.root, "claude", "quiet", "SessionStart"))
        self.assertIn(writer, self.warning("after-resuming"))

    def test_a_settled_conversation_stops_counting_at_once_until_it_continues(self):
        self.thread("done", driver="antigravity")
        writer = self.plan("done", client="antigravity")
        self.settle("done", time.time() + 1)
        self.assertNotIn(writer, self.warning("after-settling"))
        self.settle("done", time.time() - 60)
        self.assertIn(writer, self.warning("after-continuing"))

    def test_a_settled_conversation_ends_with_its_process(self):
        self.thread("done")
        writer = self.plan("done")
        self.settle("done", time.time() - 1)
        handle("claude", event(self.root, "claude", "done", "SessionEnd"))
        with closing(Store(Repo(self.root))) as db:
            self.assertEqual(db.get(writer)["status"], "ended")

    def test_an_open_conversation_counts_in_every_worktree_and_in_no_other_repository(self):
        self.thread("quiet")
        writer = self.plan("quiet")
        self.age(HOURS)
        worktree, other = self.tree(), self.tmp / "other"
        self.init(other)
        for root, counts in ((worktree, True), (other, False)):
            with self.subTest(root.name):
                reply = handle("codex", event(root, "codex", "reader", "PreToolUse", "common.ts"))
                self.assertEqual(writer in str(reply), counts)
                with closing(Store(Repo(root))) as db:
                    self.assertEqual(writer in {row["id"] for row in db.sessions()}, counts)

    def test_a_new_session_hears_every_open_conversation_of_its_repository(self):
        self.thread("me", title="My own task")
        self.thread("before", title="Bought records")
        self.thread("worktree", title="Customer page", project="elsewhere", worktreePath=str(self.tree()))
        self.thread("secret", title="Ana ana@example.com")
        self.thread("other", title="Another repository", project="elsewhere")
        self.thread("done", title="Settled task")
        self.settle("done", time.time() - 60)
        self.thread("child", title="A review", lineage={"relationshipToParent": "subagent"})
        self.thread("side", title="A side chat", lineage={"relationshipToParent": "fork", "sideChat": True})

        reply = str(handle("claude", event(self.root, "claude", "me", "SessionStart")))
        for name in ("Bought records", "Customer page", "(hidden name)"):
            self.assertIn(name, reply)
        for name in ("My own task", "ana@", "Another repository", "Settled task", "A review", "A side chat"):
            self.assertNotIn(name, reply)
        again = str(handle("claude", event(self.root, "claude", "me", "UserPromptSubmit")))
        self.assertNotIn("Bought records", again)

        with closing(Store(Repo(self.root))) as db:
            data = report(db, quick=True)
        known = {t["title"]: t["session"] for t in compact(data)["threads"]}
        self.assertEqual(known["My own task"], actor_id(Repo(self.root), "claude", "me"))
        self.assertIsNone(known["Bought records"])
        self.assertIn("Bought records · 0 min · sin sesión registrada", text_status(data))
        for file in (self.home / "state").rglob("ledger.db*"):
            self.assertNotIn(b"Bought records", file.read_bytes())

    def test_without_t3_only_the_silence_and_the_close_count(self):
        for name, prepare in (
            ("terminal", lambda: None),
            ("no-database", self.base.unlink),
        ):
            with self.subTest(name):
                prepare()
                writer = self.plan(name)
                self.assertIn(writer, self.warning(name + "-reader"))
                self.age(HOURS)
                self.assertNotIn(writer, self.warning(name + "-late"))
                handle("claude", event(self.root, "claude", name, "SessionEnd"))
                with closing(Store(Repo(self.root))) as db:
                    self.assertEqual(db.get(writer)["status"], "ended")

    def test_the_query_can_be_turned_off_and_keeps_no_title(self):
        self.thread("quiet")
        writer = self.plan("quiet")
        self.age(HOURS)
        with patch.dict(os.environ, {"WORKMESH_T3_ORIGIN": "0"}):
            self.assertNotIn(writer, self.warning())
        self.assertIn(writer, self.warning("other"))
        for file in (self.home / "state").rglob("ledger.db*"):
            self.assertNotIn(b"NEVER_RECORD_TITLE", file.read_bytes())
