import concurrent.futures
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from support import Project, git, put

from workmesh.git import Repo
from workmesh.state import Store, actor_id, phase


class StateTest(Project):
    def setUp(self):
        super().setUp()
        self.repo = Repo(self.root)
        self.store = Store(self.repo)
        self.addCleanup(self.store.close)
        self.a = actor_id(self.repo, "codex", "one")
        self.b = actor_id(self.repo, "claude", "one")

    def test_concurrent_last_close_rechecks_disappearing_sqlite_sidecars(self):
        original = Path.lstat
        for suffix in ("-shm", "-wal", "-journal"):
            file = Path(str(self.store.path) + suffix)
            for links in (None, 1, 2, 0):
                with self.subTest(suffix=suffix, links=links):
                    reads = []

                    def during_close(path, file=file, reads=reads, links=links):
                        if path != file:
                            return original(path)
                        reads.append(path)
                        if len(reads) > 1 and links is None:
                            raise FileNotFoundError
                        return SimpleNamespace(
                            st_mode=0o100600,
                            st_uid=os.getuid(),
                            st_nlink=0 if len(reads) == 1 else links,
                        )

                    with patch.object(Path, "lstat", during_close):
                        if links in (None, 1):
                            with closing(Store(self.repo)) as db:
                                self.assertEqual(db.db.execute("PRAGMA quick_check").fetchone()[0], "ok")
                        else:
                            with self.assertRaises(PermissionError):
                                Store(self.repo)
                    self.assertEqual(len(reads), 2)

    def test_an_existing_ledger_is_never_opened_and_closed_outside_sqlite(self):
        monitor = patch("workmesh.state.os.open", wraps=os.open)
        with monitor as opened, closing(Store(self.repo)) as other:
            self.assertEqual(self.store.path, other.path)
        self.assertNotIn(self.store.path, [call.args[0] for call in opened.call_args_list])

    def test_lifecycle_and_compare_exchange(self):
        db = self.store
        row = db.update(self.a, "codex", title="invoice", status="pending")
        self.assertEqual(phase(row, row["seen"], 60), "pending")
        db.update(
            self.a, "codex", expected=row["revision"], status="active", files={"common.ts": ("plan", {})}
        )
        with self.assertRaises(ValueError):
            db.update(self.a, "codex", expected=row["revision"], title="lost update")
        current = db.get(self.a)
        self.assertEqual(phase(current, current["seen"] + 1, 60), "active")
        self.assertEqual(phase(current, current["seen"] + 61, 60), "idle")
        self.assertEqual(db.update(self.a, "codex", status="done")["status"], "done")
        self.assertEqual(db.update(self.a, "codex", event="SessionEnd")["status"], "done")
        current = db.update(self.a, "codex", event="UserPromptSubmit")
        self.assertEqual(current["title"], "")
        self.assertFalse(db.touches(self.a))
        with self.assertRaises(ValueError):
            db.update(self.a, "codex", title="PASSWORD=test")
        self.assertFalse(db.db.in_transaction)

    def test_detached_commit_keeps_plan_and_inbox_but_switch_ends_reachability(self):
        git(self.root, "switch", "--detach", "-q")
        with closing(Store(Repo(self.root))) as db:
            first = actor_id(db.repo, "codex", "one")
            second = actor_id(db.repo, "claude", "two")
            db.update(first, "codex", title="Detached task")
            db.update(second, "claude")
            message = db.send(second, first, "Check the order")
        put(self.root, "new.ts", "export const count = 1")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            self.assertEqual(first, actor_id(db.repo, "codex", "one"))
            self.assertEqual(db.own(first)["title"], "Detached task")
            self.assertEqual(db.inbox(first)[0]["id"], message)
        git(self.root, "switch", "-qc", "named")
        with closing(Store(Repo(self.root))) as db:
            sender = actor_id(db.repo, "claude", "two")
            db.update(sender, "claude")
            self.assertNotEqual(first, actor_id(db.repo, "codex", "one"))
            with self.assertRaisesRegex(ValueError, "branch"):
                db.send(sender, first, "Now unreachable")

    def test_unrelated_detached_checkouts_do_not_share_plans_declarations_or_mail(self):
        from workmesh.service import publish

        git(self.root, "switch", "-qc", "other")
        put(self.root, "other.ts", "export const pr=2")
        target = self.commit(self.root)
        git(self.root, "switch", "--detach", "-q", "main")
        put(self.root, "first.ts", "export const pr=1")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            old = publish(
                db,
                "codex",
                "same",
                title="First",
                paths=["first.ts"],
                provide={"ship": "v2"},
                source="common.ts",
            )["id"]
            other = publish(db, "claude", "peer", title="Peer")["id"]
            db.send(other, old, "Earlier message")
        git(self.root, "switch", "-q", "main")
        git(self.root, "switch", "--detach", "-q", target)
        with closing(Store(Repo(self.root))) as db:
            who = actor_id(db.repo, "codex", "same")
            self.assertNotEqual(who, old)
            self.assertIsNone(db.own(old))
            self.assertFalse(db.inbox(who))
            self.assertEqual(next(s for s in db.sessions() if s["id"] == old)["phase"], "switched")
            self.assertEqual(db.declarations()[0]["validity"], "other-context")
            db.update(who, "codex")
            with self.assertRaisesRegex(ValueError, "branch"):
                db.send(who, old, "Wrong context")

    def test_detached_linked_worktree_keeps_its_identity_on_a_linear_commit(self):
        root = self.tmp / "detached"
        git(self.root, "worktree", "add", "--detach", "-q", str(root))
        first = actor_id(Repo(root), "codex", "one")
        put(root, "test.ts", "export const edited = true")
        self.commit(root)
        self.assertEqual(first, actor_id(Repo(root), "codex", "one"))

    def test_two_detached_rebases_do_not_reopen_a_contested_contract(self):
        from workmesh.service import discuss, feedback, publish

        roots = [self.tmp / name for name in ("server", "app")]
        actors = []
        for idx, root in enumerate(roots):
            git(self.root, "worktree", "add", "--detach", "-q", str(root))
            put(root, root.name + ".ts", "export const x = 1")
            self.commit(root)
            with closing(Store(Repo(root))) as db:
                plan = {"provide": {"orders": "v2"}} if idx == 0 else {"use": {"orders": "v1"}}
                actors.append(publish(db, "codex", "worker", **plan)["id"])
        with closing(Store(Repo(roots[0]))) as db:
            case = feedback(db, actors[0])[0]["case"]
            self.assertEqual(discuss(db, actors[0], case)["next"], "ask")
            discuss(db, actors[0], case, "Retire v1")
        with closing(Store(Repo(roots[1]))) as db:
            discuss(db, actors[1], case, concern="Still used by mobile")
        put(self.root, "other.ts", "export const other = true")
        self.commit(self.root)
        for root, who in zip(roots, actors):
            git(root, "rebase", "-q", "main")
            self.assertEqual(actor_id(Repo(root), "codex", "worker"), who)
        with closing(Store(Repo(roots[1]))) as db:
            item = feedback(db, actors[1])[0]
            self.assertEqual(item["next"], "contested")
            self.assertEqual(discuss(db, actors[1], item["case"])["next"], "contested")

    def test_unregistered_detached_worktree_still_reports_its_local_edits(self):
        from workmesh.snapshot import snapshot

        other = self.tmp / "unregistered"
        git(self.root, "worktree", "add", "--detach", "-q", str(other))
        put(other, "common.ts", "export const pending = true")
        with closing(Store(Repo(self.root))) as db:
            state = snapshot(db, quick=True)
        self.assertFalse(state["partial"])
        local = next(n for n in state["nodes"] if n["kind"] == "local")
        self.assertEqual(local["tree"], Repo(other).tid)
        self.assertIn("common.ts", local["files"])
        self.assertEqual(local["attribution"], "unknown")

    def test_slow_detached_lookup_marks_status_incomplete(self):
        from workmesh.git import GitError
        from workmesh.git import git as run
        from workmesh.service import report

        git(self.root, "switch", "--detach", "-q")
        with closing(Store(Repo(self.root))) as db:
            before = actor_id(db.repo, "codex", "one")
            db.update(before, "codex", title="Retain customer draft")
        put(self.root, "next.ts", "export const changed=true")
        self.commit(self.root)

        def slow(root, *args, **kwargs):
            if args[:2] == ("log", "-g"):
                raise GitError("timeout")
            return run(root, *args, **kwargs)

        with patch("workmesh.git.git", side_effect=slow), closing(Store(Repo(self.root))) as db:
            self.assertTrue(report(db, quick=True)["partial"])
        with closing(Store(Repo(self.root))) as db:
            self.assertEqual(db.own(before)["title"], "Retain customer draft")

    def test_send_to_a_different_worktree_checks_its_current_branch(self):
        other = self.tree()
        with closing(Store(Repo(other))) as db:
            peer = actor_id(db.repo, "claude", "peer")
            db.update(peer, "claude")
        with closing(Store(Repo(self.root))) as db:
            db.update(self.a, "codex")
            self.assertTrue(db.send(self.a, peer, "Please check the order"))
        git(other, "switch", "-qc", "different")
        with closing(Store(Repo(self.root))) as db, self.assertRaisesRegex(ValueError, "branch"):
            db.send(self.a, peer, "Now unreachable")

    def test_concurrent_process_state_and_mail(self):
        db = self.store
        db.update(self.a, "codex")
        db.update(self.b, "claude")
        self.assertNotEqual(self.a, self.b)

        def send(i):
            with closing(Store(self.repo)) as other:
                other.update(self.a, "codex", files={f"src/x{i}.ts": ("edit", {})})
                return other.send(self.a, self.b, f"contract revision {i}")

        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            ids = list(pool.map(send, range(18)))
        self.assertEqual(len(set(ids)), 18)
        self.assertEqual(len(db.touches(self.a)), 18)
        self.assertEqual(len(db.inbox(self.b)), 18)
        self.assertFalse(db.inbox(self.a))
        self.assertFalse(db.ack(self.a, ids[0]))
        self.assertTrue(db.ack(self.b, ids[0]))
        self.assertEqual(len(db.inbox(self.b)), 17)
        self.assertEqual(db.send(self.a, self.b, "contract revision 3"), ids[3])
        with self.assertRaises(ValueError):
            db.send(self.a, self.b, "Bearer abc123")
        self.assertEqual(db.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(db.path.parent.stat().st_mode & 0o777, 0o700)

    def test_stale_decision_branch_and_isolation(self):
        db = self.store
        db.update(self.a, "codex", declarations=[("decide", "shop.api", "v1", "common.ts")])
        self.assertEqual(db.declarations()[0]["validity"], "current")
        put(self.root, "common.ts", "changed")
        self.assertEqual(db.declarations()[0]["validity"], "source-changed")
        git(self.root, "switch", "-qc", "another")
        with closing(Store(Repo(self.root))) as other:
            self.assertNotEqual(self.a, actor_id(other.repo, "codex", "one"))
            self.assertEqual(other.sessions()[0]["phase"], "switched")
            self.assertIsNone(other.own(self.a))
        self.init(self.tmp / "other")
        with closing(Store(Repo(self.tmp / "other"))) as other:
            self.assertFalse(other.sessions())

    def test_replaced_tree_on_same_branch_cannot_keep_a_claim(self):
        other = self.tree()
        repo = Repo(other)
        actor = actor_id(repo, "claude", "two")
        with closing(Store(repo)) as peer:
            peer.update(actor, "claude", declarations=[("provide", "order", "v1", "common.ts")])
        with closing(Store(Repo(self.root))) as db:
            self.assertEqual(db.declarations()[0]["validity"], "current")
            put(other, "common.ts", "changed")
            self.assertEqual(db.declarations()[0]["validity"], "source-changed")
            git(other, "switch", "-qc", "new-name")
            git(self.root, "worktree", "add", "-q", str(self.tmp / "replacement"), "feature")
        with closing(Store(Repo(self.root))) as db:
            self.assertEqual(db.sessions()[0]["phase"], "switched")
            self.assertEqual(db.declarations()[0]["validity"], "other-context")

    def test_discarded_decisions_cannot_be_revived_by_pruning_or_a_new_task(self):
        db = self.store
        for actor, status in ((self.a, "abandoned"), (self.b, "superseded")):
            db.update(actor, "codex", declarations=[("decide", "shop.api", "v1", "common.ts")])
            db.update(actor, "codex", status=status)
        db.update(self.a, "codex", event="UserPromptSubmit")
        self.assertFalse(any(d["validity"] == "current" for d in db.declarations()))
        with patch("workmesh.state.time.time", return_value=db.get(self.a)["seen"] + 15 * 86400):
            db.prune()
            self.assertFalse(db.declarations())

    def test_documented_decision_survives_normal_retirement_until_it_expires(self):
        db = self.store
        db.update(self.a, "codex", declarations=[("decide", "shop.api", "v1", "common.ts")])
        then = db.update(self.a, "codex", status="done")["seen"]
        with patch("workmesh.state.time.time", return_value=then + 15 * 86400):
            db.prune()
            self.assertFalse(db.sessions())
            self.assertEqual(db.declarations()[0]["validity"], "current")
        with patch("workmesh.state.time.time", return_value=then + 31 * 86400):
            db.prune()
            self.assertFalse(db.declarations())

    def test_discarding_the_next_task_preserves_only_prior_confirmed_decisions(self):
        db = self.store
        db.update(self.a, "codex", declarations=[("decide", "stable", "v1", "common.ts")])
        then = db.update(self.a, "codex", status="done")["seen"]
        # The handoff and retirement can occur during the same second.
        with patch("workmesh.state.time.time", return_value=then):
            for name in ("next", "last"):
                db.update(
                    self.a, "codex", replace=True, declarations=[("decide", name, "v2", "common.ts")]
                )
                db.update(self.a, "codex", status="abandoned")
                current = [r["name"] for r in db.declarations() if r["validity"] == "current"]
                self.assertEqual(current, ["stable"])
        with patch("workmesh.state.time.time", return_value=then + 15 * 86400):
            db.prune()
            self.assertEqual(
                [(r["name"], r["validity"]) for r in db.declarations()], [("stable", "current")]
            )
            put(self.root, "common.ts", "source no longer matches")
            self.assertNotEqual(db.declarations()[0]["validity"], "current")

    def test_expiry_and_corruption(self):
        db = self.store
        db.update(self.a, "codex")
        db.update(self.b, "claude")
        db.send(self.a, self.b, "pending")
        with patch("workmesh.state.time.time", return_value=db.get(self.a)["seen"] + 15 * 86400):
            self.assertFalse(db.inbox(self.b))
            db.prune()
            self.assertFalse(db.sessions())
        db.close()
        db.path.write_bytes(b"corrupt")
        with self.assertRaises(sqlite3.DatabaseError):
            Store(self.repo)
        self.assertEqual(db.path.read_bytes(), b"corrupt")

    def test_deduplication_and_private_flags(self):
        db = self.store
        self.assertTrue(db.notify_once(self.a, "event"))
        self.assertFalse(db.notify_once(self.a, "event"))
        self.assertTrue(db.notify_once(self.b, "event"))
        db.configure({"exclude": ["tmp/*"], "ttl": 90})
        self.assertFalse(db.visible("tmp/example.py"))
        self.assertEqual(db.ttl, 90)
        with self.assertRaises(ValueError):
            db.configure({"command": "echo dont-run"})
        with self.assertRaises(ValueError):
            db.configure({"ttl": 0})
