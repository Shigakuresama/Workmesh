from support import Project, git, put

from workmesh.git import Repo
from workmesh.service import import_pulls, publish, report
from workmesh.snapshot import snapshot
from workmesh.state import Store


class IntegrationTest(Project):
    def ledger(self, root):
        store = Store(Repo(root))
        self.addCleanup(store.close)
        return store

    def test_unregistered_staged_and_unstaged_worktrees(self):
        put(self.root, "api.ts", "app.get('/api/tax', h); res.json({price: 5})")
        self.commit(self.root)
        other = self.tree()
        put(other, "api.ts", "app.get('/api/tax', h); res.json({total: 5})")
        git(other, "add", "--", "api.ts")
        put(other, "api.ts", "app.get('/api/tax', h); res.json({price: 5}) // restore")
        put(self.root, "Card.tsx", "const data = fetch('/api/tax'); view(data.price)")
        s = self.ledger(self.root)
        data = report(s)
        self.assertIn("api-field-removed", [a["code"] for a in data["alerts"]])
        self.assertEqual(len(data["trees"]), 2)
        self.assertEqual(
            next(t["dirty"] for t in data["trees"] if t["branch"] == "feature"), {"api.ts": "MM"}
        )
        self.assertFalse(data["sessions"])
        self.assertTrue(all(n["attribution"] == "unknown" for n in data["work"] if n["kind"] == "local"))

    def test_session_vs_uncommitted_and_message(self):
        other = self.tree()
        a, b = self.ledger(self.root), self.ledger(other)
        put(self.root, "common.ts", "export type Order = { id: number }")
        put(other, "Card.ts", "import {Order} from './common'; const x: Order = {id:'abc'}")
        left = publish(
            a, "codex", "1", title="change Order", paths=["common.ts"], provide={"orders": "v2"}, pr=9
        )
        right = publish(b, "claude", "2", title="render order", paths=["Card.ts"], use={"orders": "v1"})
        data = report(b, focus=right["id"])
        self.assertIn("signature", [x["code"] for x in data["alerts"]])
        self.assertIn("contract-mismatch", [x["code"] for x in data["alerts"]])
        self.assertNotIn("same-file", [x["code"] for x in data["alerts"]])
        self.assertEqual(data["order"]["dependencies"], [[left["id"], right["id"]]])
        mid = a.send(left["id"], right["id"], "Keep string until API v2")
        self.assertEqual(report(b, focus=right["id"])["inbox"][0]["id"], mid)
        self.assertTrue(b.ack(right["id"], mid))
        self.assertFalse(report(b, focus=right["id"])["inbox"])

    def test_just_integrated_and_stale_source(self):
        feature = self.tree()
        put(feature, "front.ts", "import {Order} from './common'; const x: Order = {id:'7'}")
        db = self.ledger(feature)
        who = publish(db, "antigravity", "a", paths=["front.ts"], title="client")
        put(self.root, "common.ts", "export type Purchase = { id: string }")
        tip = self.commit(self.root)
        updated = report(self.ledger(feature), focus=who["id"])
        self.assertEqual(updated["base"]["oid"], tip)
        self.assertTrue(updated["base"]["advanced"])
        self.assertIn("export-removed", [x["code"] for x in updated["alerts"]])
        self.assertTrue(any(n["kind"] == "base" for n in updated["work"]))
        put(feature, "front.ts", "export const active = true")
        after = report(self.ledger(feature), focus=who["id"])
        self.assertFalse(any(a["code"] == "export-removed" for a in after["alerts"]))
        self.assertTrue(after["recheck"])

    def test_branch_without_checkout_and_pr(self):
        git(self.root, "switch", "-qc", "api/rename")
        put(self.root, "common.ts", "export type Invoice = { price: number }")
        tip = self.commit(self.root)
        git(self.root, "switch", "-q", "main")
        put(self.root, "ui.ts", "import {Order} from './common';")
        db = self.ledger(self.root)
        actor = publish(db, "claude", "a", paths=["ui.ts"])
        import_pulls(
            db,
            [
                {
                    "number": 17,
                    "headBranch": "api/rename",
                    "baseBranch": "main",
                    "isDraft": True,
                    "state": "open",
                    "head": tip,
                }
            ],
        )
        result = report(db, focus=actor["id"], branches=4)
        node = next(n for n in result["work"] if n["branch"] == "api/rename")
        self.assertEqual(node["pr"], 17)
        self.assertTrue(node["draft"])
        self.assertIn("export-removed", [x["code"] for x in result["alerts"]])
        self.assertEqual(result["pulls"]["source"], "snapshot")
        with self.assertRaises(ValueError):
            import_pulls(db, [{"number": 1, "headBranch": "--help", "baseBranch": "main"}])

    def test_auto_cache_and_removed_worktree(self):
        other = self.tree()
        put(other, "common.ts", "export type Order = { id: number }")
        db = self.ledger(self.root)
        snap = snapshot(db, quick=True)
        self.assertTrue(snap["trees"])
        self.assertTrue(snapshot(db, quick=True, max_age=60)["cached"])
        git(other, "add", "--", "common.ts")
        self.commit(other)
        git(self.root, "worktree", "remove", str(other))
        self.assertEqual(len(snapshot(self.ledger(self.root), quick=True, max_age=60)["trees"]), 1)

    def test_pr_stack_and_unrelated_branch_are_distinguished(self):
        api = self.tree("api")
        put(api, "api.ts", "export const getInvoice = () => 42")
        anchor = self.commit(api)
        stacked = self.tmp / "stacked"
        git(api, "worktree", "add", "-qb", "reader", str(stacked))
        put(stacked, "view.ts", "import {getInvoice} from './api'")
        tip = self.commit(stacked)
        independent = self.tree("docs")
        put(independent, "guide.md", "new docs")
        side = self.commit(independent)
        db = self.ledger(self.root)
        import_pulls(
            db,
            [
                {"number": i, "headBranch": name, "baseBranch": base, "head": rev}
                for i, name, base, rev in [
                    (1, "api", "main", anchor),
                    (2, "reader", "api", tip),
                    (3, "docs", "main", side),
                ]
            ],
        )
        view = report(db)
        graph = view["order"]["pull_requests"]
        self.assertEqual(graph["parallel"], [["#1", "#3"], ["#2"]])
        self.assertEqual(graph["dependencies"], [["#1", "#2"]])
        self.assertEqual(view["order"]["ancestry"], [["api", "reader"]])
        self.assertTrue(
            all(n.get("pr_evidence") == "matching-head" for n in view["work"] if n.get("pr"))
        )

    def test_stale_pull_head_is_not_attached_to_different_work(self):
        api = self.tree("api")
        put(api, "new.ts", "const x=3")
        self.commit(api)
        put(api, "local.ts", "const x=4")
        db = self.ledger(self.root)
        import_pulls(db, [{"number": 8, "headBranch": "api", "baseBranch": "main", "head": "f" * 40}])
        result = report(db)
        self.assertTrue(any(n["branch"] == "api" for n in result["work"]))
        self.assertFalse(any(n.get("pr") == 8 for n in result["work"]))
        self.assertTrue(result["partial"])
        db.db.execute("UPDATE cache SET data='{\"items\":[],\"at\":1}' WHERE key='pulls'")
        self.assertTrue(report(db)["pulls"]["stale"])

    def test_finished_branch_integrated_is_recognized_without_overwriting_intent(self):
        api = self.tree("feature")
        put(api, "feature.ts", "export const newThing = true")
        self.commit(api)
        peer = self.ledger(api)
        who = publish(peer, "claude", "ship", title="feature complete", status="done")["id"]
        git(self.root, "merge", "--ff-only", "feature")
        result = report(self.ledger(self.root))
        session = next(s for s in result["sessions"] if s["id"] == who)
        self.assertEqual(session["integration"], "head-in-base")
        self.assertEqual(session["phase"], "done")

    def test_decision_outlives_author_and_respects_source_and_proposal(self):
        db = self.ledger(self.root)
        author = publish(
            db,
            "claude",
            "a",
            title="approved data contract",
            decide={"contract": "v2"},
            source="common.ts",
        )
        publish(db, "claude", "a", status="done")
        peer = publish(db, "codex", "b", title="rollout", propose={"contract": "v1"}, source="common.ts")
        first = report(db, peer["id"], quick=True)
        self.assertEqual([a["code"] for a in first["alerts"]], ["proposal"])
        self.assertNotIn(author["id"], first["order"]["parallel"][0])
        publish(db, "codex", "b", decide={"contract": "v1"}, source="common.ts")
        second = report(db, peer["id"], quick=True)
        self.assertEqual([a["code"] for a in second["alerts"]], ["decision-mismatch"])
        put(self.root, "common.ts", "export type Order = { id: number }")
        third = report(db, peer["id"], quick=True)
        self.assertFalse(third["alerts"])
        self.assertTrue(all(d["validity"] == "source-changed" for d in third["declarations"]))

    def test_oversized_replacement_is_unknown_in_index_and_branch(self):
        from workmesh.privacy import MAX_FILE

        other = self.tree("oversized")
        put(other, "common.ts", "export type Order = string\n" + " " * MAX_FILE)
        git(other, "add", "--", "common.ts")
        put(other, "common.ts", "export type Order = { id: string }\n// pending\n")
        put(self.root, "client.ts", "import { Order } from './common';")
        db = self.ledger(self.root)
        for stage in ("staged", "committed"):
            if stage == "committed":
                git(other, "commit", "-qm", "large revision")
            record = report(self.ledger(self.root))
            with self.subTest(stage=stage):
                self.assertNotIn("export-removed", [h["code"] for h in record["alerts"]])
                self.assertTrue(record["partial"])
        self.assertEqual(len(db.repo.worktrees), 2)

    def test_binary_and_conflicted_changes_are_not_confirmed_deletions(self):
        other = self.tree("binary")
        (other / "common.ts").write_bytes(b"\0binary")
        put(self.root, "client.ts", "import { Order } from './common';")
        record = report(self.ledger(self.root), quick=True)
        self.assertNotIn("export-removed", [h["code"] for h in record["alerts"]])
        self.assertTrue(record["partial"])

    def test_unmerged_index_remains_intact_and_is_never_a_confirmed_deletion(self):
        import subprocess

        other = self.tree("conflict")
        put(other, "common.ts", "export type Order = { id: number }\n")
        self.commit(other)
        put(self.root, "common.ts", "export type Order = { id: boolean }\n")
        self.commit(self.root)
        with self.assertRaises(subprocess.CalledProcessError):
            git(other, "merge", "--no-edit", "main")
        unmerged = git(other, "ls-files", "-u")
        content = (other / "common.ts").read_bytes()
        put(self.root, "client.ts", "import { Order } from './common';")
        view = report(self.ledger(self.root), quick=True)
        self.assertTrue(unmerged)
        self.assertEqual(git(other, "ls-files", "-u"), unmerged)
        self.assertEqual((other / "common.ts").read_bytes(), content)
        self.assertTrue(view["partial"])
        self.assertNotIn("export-removed", [h["code"] for h in view["alerts"]])
