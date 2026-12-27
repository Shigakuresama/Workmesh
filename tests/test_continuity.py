"""Concurrent timelines across saves, commits, child agents and linked worktrees."""

from contextlib import closing
from unittest.mock import patch

from support import Project, git, put
from test_hooks import event

from workmesh.git import Repo
from workmesh.hook import handle
from workmesh.service import discuss, feedback, publish, report
from workmesh.state import Store, actor_id


class Continuity(Project):
    def setUp(self):
        super().setUp()
        quiet = patch("workmesh.hook.schedule")
        quiet.start()
        self.addCleanup(quiet.stop)

    def db(self, root=None):
        db = Store(Repo(root or self.root))
        self.addCleanup(db.close)
        return db

    def hook(self, name, kind="UserPromptSubmit", path="", root=None, **kwargs):
        payload = event(root or self.root, "codex", name, kind, path)
        payload.update(kwargs)
        return handle("codex", payload)

    def pair(self, db):
        return [publish(db, "codex", name, paths=["common.ts"])["id"] for name in ("a", "b")]

    def test_three_worktrees_or_two_separate_checkouts_share_a_single_question(self):
        roots = [self.root, self.tree("two"), self.tree("three")]
        clients = [self.db(path) for path in roots]
        users = [
            (db, publish(db, "codex", str(i), paths=["common.ts"])["id"]) for i, db in enumerate(clients)
        ]
        for db, actor in users:
            self.assertEqual(len({x["case"] for x in feedback(db, actor)}), 1)
        case = feedback(*users[0])[0]["case"]
        self.assertEqual(discuss(*users[0], case)["next"], "ask")
        for db, actor in users[1:]:
            self.assertEqual(discuss(db, actor, case)["next"], "pending")
        db = clients[0]
        extra = publish(db, "claude", "four", paths=["common.ts"])["id"]
        cases = {h["case"] for h in feedback(db, extra)}
        self.assertEqual(len(cases), 1)
        new = cases.pop()
        self.assertNotEqual(case, new)
        self.assertEqual(discuss(db, extra, new)["next"], "pending")
        for client, actor in users:
            self.assertEqual(feedback(client, actor)[0]["case"], new)
        discuss(*users[0], new, "Divide by module")
        self.assertTrue(all(len(c.inbox(who)) == 1 for c, who in users[1:]))
        self.assertEqual(len(db.inbox(extra)), 1)

    def test_saving_or_joining_after_reply_prompts_recheck_without_republishing(self):
        db = self.db()
        a, b = self.pair(db)
        case = feedback(db, a)[0]["case"]
        discuss(db, a, case)
        discuss(db, a, case, "Private summary")
        put(self.root, "common.ts", "export const x = 42")
        self.hook("b", "PostToolUse", "common.ts")
        for actor in (a, b):
            item = feedback(db, actor)[0]
            self.assertEqual(item["next"], "recheck")
            self.assertNotEqual(item["case"], case)
            self.assertTrue(discuss(db, actor, item["case"])["stale"])
            self.assertEqual(len(db.inbox(b)), 1)
        c = publish(db, "claude", "late", paths=["common.ts"])["id"]
        item = feedback(db, c)[0]
        self.assertEqual(item["next"], "recheck")
        self.assertNotIn("Private summary", str(discuss(db, c, item["case"])))
        self.assertNotIn("Private summary", str(report(db, c, quick=True)))
        self.assertFalse(db.inbox(c))
        with self.assertRaises(ValueError):
            discuss(db, c, item["case"], reopen=True)
        self.assertEqual(discuss(db, a, item["case"], reopen=True)["next"], "ask")
        self.assertEqual(discuss(db, b, item["case"])["next"], "pending")

    def test_a_rewritten_history_cannot_reuse_the_proof_another_commit_settled_an_edit(self):
        put(self.root, "common.ts", "export const old=1")
        self.hook("a", "PostToolUse", "common.ts")
        put(self.root, "common.ts", "export const combined=2")
        self.hook("b", "PostToolUse", "common.ts")
        self.commit(self.root)
        db = self.db()
        one = actor_id(db.repo, "codex", "a")
        self.assertFalse(feedback(db, one))
        put(self.root, "common.ts", "export const unrelated=3")
        git(self.root, "add", "--", "common.ts")
        git(self.root, "commit", "--amend", "-qm", "different contents")
        put(self.root, "common.ts", "export const pending=4")
        self.assertTrue(any(h["code"] == "same-file" for h in feedback(self.db(), one)))

    def test_large_commit_history_does_not_load_every_revision_of_every_file(self):
        repo = Repo(self.root)
        names = [f"n{n}.ts" for n in range(64)]
        raw = b"".join(
            (f":100644 100644 {i:040x} {i + 1:040x} M\0{names[i % 64]}\0").encode()
            for i in range(64 * 64)
        )
        with (
            patch("workmesh.git.git", return_value=raw),
            patch.object(repo, "objects", return_value={}) as load,
        ):
            versions = repo.committed("1" * 40, "a" * 40, names)
        self.assertLessEqual(sum(len(c.args[0]) for c in load.call_args_list), 64)
        self.assertTrue(set(versions) <= set(names))

    def test_refreshing_a_case_works_through_the_public_mcp_and_cli(self):
        import json
        import subprocess
        import sys

        from support import ROOT
        from test_mcp import call, init, invoke

        db = self.db()
        a, b = self.pair(db)
        case = feedback(db, a)[0]["case"]
        discuss(db, a, case)
        discuss(db, a, case, "Confirmed only for the original version")
        put(self.root, "common.ts", "export const changed=1")
        current = feedback(db, a)[0]["case"]
        item = invoke(
            self.root,
            init()
            + [
                call("discuss", actor=b, case=current),
                call("discuss", actor=b, case=current, reopen=True),
                call("discuss", actor=a, case=current, reopen=True),
            ],
        )
        self.assertEqual(item[1]["result"]["structuredContent"]["next"], "recheck")
        self.assertTrue(item[2]["result"]["isError"])
        self.assertEqual(item[3]["result"]["structuredContent"]["next"], "ask")
        discuss(db, a, current, "Another answer")
        put(self.root, "common.ts", "export const changed=2")
        latest = feedback(db, a)[0]["case"]
        result = subprocess.run(
            [
                sys.executable,
                "-IBS",
                ROOT / "run.py",
                "--json",
                "--actor",
                a,
                "discuss",
                latest,
                "--reopen",
            ],
            text=True,
            check=True,
            capture_output=True,
            cwd=self.root,
            timeout=5,
        )
        self.assertEqual(json.loads(result.stdout)["next"], "ask")
        self.assertEqual(discuss(db, b, latest)["next"], "pending")

    def test_objection_survives_changed_file_until_plans_are_reconciled(self):
        db = self.db()
        a, b = self.pair(db)
        case = feedback(db, a)[0]["case"]
        discuss(db, a, case)
        discuss(db, a, case, "Original")
        discuss(db, b, case, concern="Different requirement")
        put(self.root, "common.ts", "export const x = 44")
        item = feedback(db, b)[0]
        self.assertEqual(item["next"], "contested")
        status = discuss(db, a, item["case"])
        self.assertTrue(status["stale"])
        self.assertTrue(status["had_concerns"])
        with self.assertRaises(ValueError):
            discuss(db, a, item["case"], "Overridden")
        with self.assertRaises(ValueError):
            discuss(db, a, item["case"], reopen=True)

    def test_old_finished_sessions_outside_dashboard_cannot_stop_a_live_decision(self):
        db = self.db()
        for i in range(129):
            publish(db, "codex", f"closed{i}", use={"order": "legacy"}, status="done")
        db.db.execute("UPDATE sessions SET seen=seen-30")
        a = publish(db, "codex", "api", provide={"order": "v2"})["id"]
        b = publish(db, "codex", "mobile", use={"order": "v1"})["id"]
        case = feedback(db, a)[0]["case"]
        self.assertEqual(discuss(db, a, case)["next"], "ask")
        self.assertEqual(discuss(db, b, case)["next"], "pending")

    def test_owner_receives_a_changed_case_instead_of_repeating_the_question(self):
        db = self.db()
        a, b = self.pair(db)
        case = feedback(db, a)[0]["case"]
        discuss(db, a, case)
        self.assertIn(case, str(self.hook("a")))
        put(self.root, "common.ts", "export const different=1")
        current = feedback(db, b)[0]["case"]
        self.assertNotEqual(case, current)
        second = self.hook("a")
        self.assertIn(current, str(second))
        self.assertNotIn("systemMessage", second)
        self.assertNotIn(current, str(self.hook("a")))

    def test_commit_to_a_different_file_does_not_hide_the_disagreement(self):
        db = self.db()
        a = publish(db, "codex", "a", provide={"order": "v2"})["id"]
        b = publish(db, "codex", "b", use={"order": "v1"})["id"]
        case = feedback(db, a)[0]["case"]
        discuss(db, a, case)
        put(self.root, "another.ts", "export const version=3")
        self.commit(self.root)
        fresh = self.db()
        hit = feedback(fresh, b)[0]
        self.assertEqual(hit["code"], "contract-recheck")
        self.assertEqual(hit["next"], "pending")
        self.assertEqual(hit["case"], case)
        self.assertFalse(report(fresh, a, quick=True)["order"]["dependencies"])
        self.assertEqual(discuss(fresh, a, case, "Confirm before integration")["next"], "answered")

    def test_source_backed_decision_can_be_checked_after_switch_or_removed_worktree(self):
        peer = self.tree()
        with closing(Store(Repo(peer))) as source:
            publish(
                source,
                "claude",
                "prior",
                decide={"order.submit": "manual"},
                source="common.ts",
                status="done",
            )
        git(peer, "switch", "-qc", "another")
        db = self.db()
        b = publish(db, "codex", "b", use={"order.submit": "auto"})["id"]
        item = feedback(db, b)[0]
        self.assertEqual(item["sources"], ["common.ts"])
        self.assertNotIn("case", item)
        git(self.root, "worktree", "remove", str(peer))
        current = self.db()
        self.assertEqual(feedback(current, b)[0]["next"], "inform")
        put(self.root, "common.ts", "changed")
        self.assertFalse(feedback(current, b))

    def test_two_live_sessions_may_coordinate_about_one_historical_source(self):
        db = self.db()
        historic = publish(
            db, "claude", "before", decide={"wire": "manual"}, source="common.ts", status="done"
        )["id"]
        a, b = [publish(db, "codex", name, use={"wire": "auto"})["id"] for name in ("a", "b")]
        case = feedback(db, a)[0]["case"]
        self.assertEqual(feedback(db, b)[0]["case"], case)
        self.assertEqual(discuss(db, b, case)["next"], "ask")
        self.assertEqual(discuss(db, a, case)["next"], "pending")
        discuss(db, b, case, "Follow current rule")
        self.assertFalse(db.inbox(historic))
        self.assertEqual(len(db.inbox(a)), 1)

    def test_child_in_another_worktree_routes_to_parent_after_long_wait(self):
        cross = self.tree("worker")
        db = self.db()
        self.hook("root", "SessionStart")
        parent = actor_id(db.repo, "codex", "root")
        db.db.execute("UPDATE sessions SET seen=seen-? WHERE id=?", (db.ttl + 10, parent))
        self.hook("root", "PostToolUse", "common.ts", cross, agent_id="kid")
        b = publish(db, "codex", "b", paths=["common.ts"])["id"]
        other = self.db(cross)
        child = actor_id(other.repo, "codex", "root:kid")
        case = feedback(db, b)[0]["case"]
        self.assertEqual(feedback(db, parent)[0]["case"], case)
        self.assertEqual(discuss(db, b, case)["next"], "ask")
        discuss(db, b, case, "Keep working independently")
        self.assertEqual(len(db.inbox(parent)), 1)
        self.assertFalse(other.inbox(child))
        self.hook("root", "SessionEnd")
        self.assertFalse(feedback(db, b))

    def test_child_reports_to_parent_and_never_attempts_to_claim_for_the_user(self):
        self.hook("root", "SessionStart")
        self.hook("peer", "PreToolUse", "common.ts")
        child = self.hook("root", "PreToolUse", "common.ts", agent_id="kid")
        self.assertIn("same-file", str(child))
        self.assertIn("parent", str(child))
        self.assertNotIn("workmesh_discuss", str(child))
        self.assertNotIn("systemMessage", child)
