from contextlib import closing
from unittest.mock import patch

from support import Project, git, put
from test_hooks import event

from workmesh.analysis import evaluate
from workmesh.git import Repo
from workmesh.hook import handle
from workmesh.service import publish, report
from workmesh.state import Store, actor_id


class LifecycleTest(Project):
    def setUp(self):
        super().setUp()
        refresh = patch("workmesh.hook.schedule")
        refresh.start()
        self.addCleanup(refresh.stop)

    def test_destination_checkout_for_absolute_edits_and_linked_session_end(self):
        peer = self.tree()
        nested = self.root / ".claude" / "worktrees" / "one"
        git(self.root, "worktree", "add", "-qb", "nested", str(nested))
        for checkout in [self.root, peer, nested]:
            put(checkout, "common.ts", "export type Cart = number")
            handle("claude", event(self.root, "claude", "joint", path=checkout / "common.ts"))
        unrelated = self.tmp / "unrelated"
        self.init(unrelated)
        handle("claude", event(self.root, "claude", "joint", path=unrelated / "common.ts"))
        with closing(Store(Repo(unrelated))) as other:
            self.assertFalse(other.sessions())
        with closing(Store(Repo(self.root))) as db:
            self.assertEqual(len(db.sessions()), 3)
            self.assertTrue(all(list(db.touches(a["id"])) == ["common.ts"] for a in db.sessions()))
            self.assertFalse(report(db, quick=True)["alerts"])
            handle("claude", event(self.root, "claude", "joint", "SessionEnd"))
            self.assertEqual({s["phase"] for s in db.sessions()}, {"ended"})

    def test_only_verified_own_edits_survive_branch_switch_and_idle_touch(self):
        put(self.root, "server.ts", "app.get('/api/rates', h)")
        handle("claude", event(self.root, "claude", "same", path="server.ts"))
        git(self.root, "switch", "-qc", "work")
        put(self.root, "ui.ts", "fetch('/api/rates')")
        handle("claude", event(self.root, "claude", "same", path="ui.ts"))
        with closing(Store(Repo(self.root))) as db:
            who = actor_id(db.repo, "claude", "same")
            db.db.execute("UPDATE touches SET seen=seen-? WHERE path='server.ts'", (db.ttl + 1,))
            self.assertFalse(report(db, who, quick=True)["alerts"])
            put(self.root, "server.ts", "app.get('/api/rates', other)")
            self.assertIn("api-consumer", [h["code"] for h in report(db, who, quick=True)["alerts"]])

    def test_moved_contract_stays_actionable_but_does_not_order_branches(self):
        peer = self.tree()
        with closing(Store(Repo(peer))) as other, closing(Store(Repo(self.root))) as db:
            publish(db, "claude", "v2", provide={"billing": "v2"})
            who = publish(other, "codex", "v1", use={"billing": "v1"})["id"]
        put(self.root, "lib.ts", "export const api=2")
        self.commit(self.root)
        with closing(Store(Repo(peer))) as other:
            result = report(other, who)
            self.assertIn("contract-recheck", [h["code"] for h in result["alerts"]])
            self.assertFalse(result["order"]["dependencies"])

    def test_confirmed_decision_applies_to_future_consumers(self):
        with closing(Store(Repo(self.root))) as db:
            publish(db, "codex", "owner", source="common.ts", decide={"wire": "v2"}, status="done")
            consumer = publish(db, "claude", "mobile", use={"wire": "v1"})["id"]
            self.assertIn("decision-mismatch", [a["code"] for a in report(db, consumer)["alerts"]])

    def test_deletion_ranks_before_eight_less_severe_overlaps(self):
        def item(name):
            return {
                "id": name,
                "kind": "session",
                "tree": name,
                "phase": "active",
                "files": {f"p{i}.ts": {"mode": "edit", "meta": {}} for i in range(9)},
            }

        a, b = item("a"), item("b")
        b["files"]["p8.ts"]["mode"] = "delete"
        result = evaluate([a, b])
        self.assertEqual(result["alerts"][0]["code"], "delete-in-progress")
        self.assertTrue(result["partial"])

    def test_synchronized_base_is_not_presented_as_a_new_dependency(self):
        other = self.tree()
        with closing(Store(Repo(other))) as db:
            actor = publish(db, "codex", "billing", title="Order conversion")["id"]
        put(self.root, "common.ts", "export type Order = {id:number}")
        self.commit(self.root)
        git(other, "rebase", "main")
        put(other, "view.ts", "import {Order} from './common'; const order: Order={id:1}")
        handle("codex", event(other, "codex", "billing", path="view.ts"))
        with closing(Store(Repo(other))) as db:
            result = report(db, actor, quick=True)
            self.assertTrue(result["base"]["advanced"])
            self.assertFalse([a for a in result["alerts"] if a["code"] == "signature"])
