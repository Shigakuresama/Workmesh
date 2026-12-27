"""Regressions from the independent design and freshness review."""

import json
from contextlib import closing
from unittest.mock import patch

from support import Project, git, put
from test_hooks import event

from workmesh.analysis import evaluate
from workmesh.git import Repo
from workmesh.hook import handle
from workmesh.service import publish, report, session_nodes
from workmesh.snapshot import snapshot
from workmesh.state import Store, actor_id


def codes(data):
    return {h["code"] for h in data["alerts"]}


class FreshnessTest(Project):
    def setUp(self):
        super().setUp()
        background = patch("workmesh.hook.schedule")
        background.start()
        self.addCleanup(background.stop)

    def test_plan_and_pre_edit_never_claim_anonymous_changes(self):
        put(self.root, "common.ts", "export const defaultSize = 5")
        with closing(Store(Repo(self.root))) as db:
            actor = publish(db, "claude", "one", paths=["common.ts"])["id"]
            for step in ("plan", "intent"):
                if step == "intent":
                    handle("claude", event(self.root, "claude", "one", "PreToolUse", "common.ts"))
                view = report(db, actor)
                self.assertIn("unattributed-change", codes(view))
                self.assertTrue(
                    any(n["kind"] == "local" and n["attribution"] == "unknown" for n in view["work"])
                )
                self.assertFalse(db.touches(actor)["common.ts"]["meta"].get("removed"))
            handle("claude", event(self.root, "claude", "one", path="common.ts"))
            self.assertNotIn("unattributed-change", codes(report(db, actor)))

    def test_commit_then_edit_still_shows_removed_export_and_adaptation(self):
        peer = self.tree()
        put(peer, "common.ts", "export type Purchase = {id: string}")
        self.commit(peer)
        put(peer, "common.ts", "export type Purchase = {id: string}\n// more")
        put(self.root, "panel.ts", "import {Order} from './common'; const v:Order={id:'1'}")
        handle("codex", event(peer, "codex", "a", path="common.ts"))
        handle("claude", event(self.root, "claude", "b", path="panel.ts"))
        with closing(Store(Repo(self.root))) as db:
            actor = actor_id(db.repo, "claude", "b")
            for quick in (False, True):
                self.assertIn("export-removed", codes(report(db, actor, quick=quick)))
            put(self.root, "panel.ts", "import {Purchase} from './common';")
            handle("claude", event(self.root, "claude", "b", path="panel.ts"))
            self.assertNotIn("export-removed", codes(report(db, actor)))

    def test_new_peer_version_is_not_muted_or_repeated(self):
        peer = self.tree()
        put(self.root, "Card.ts", "fetch('/api/rates')")
        put(peer, "server.ts", "app.get('/api/rates', oldHandler)")
        handle("claude", event(peer, "claude", "a", path="server.ts"))
        handle("antigravity", event(self.root, "antigravity", "b", path="Card.ts"))
        request = event(self.root, "antigravity", "b", "PreInvocation")
        for handler in ("oldHandler", "updatedHandler"):
            if handler != "oldHandler":
                put(peer, "server.ts", f"app.get('/api/rates', {handler})")
                handle("claude", event(peer, "claude", "a", path="server.ts"))
            self.assertIn("api-consumer", json.dumps(handle("antigravity", request)))
            self.assertNotIn("api-consumer", json.dumps(handle("antigravity", request)))
        put(peer, "server.ts", "// manual rollback")
        result = handle("codex", event(self.root, "codex", "third", path="Card.ts"))
        self.assertNotIn("api-consumer", json.dumps(result))

    def test_cached_before_dirty_stamp_is_not_mistaken_for_another_agent(self):
        put(self.root, "common.ts", "export const running = true")
        with closing(Store(Repo(self.root))) as db:
            snapshot(db, quick=True)
        put(self.root, "common.ts", "export const running = false")
        data = handle("codex", event(self.root, "codex", "x", path="common.ts"))
        self.assertNotIn("unattributed-change", json.dumps(data))

    def test_same_file_and_graph_survive_budget_and_focus(self):
        def node(key, prefix, n):
            return {
                "id": key,
                "branch": key,
                "tree": "one",
                "phase": "active",
                "kind": "session",
                "files": {f"{prefix}{i}.ts": {"mode": "edit", "meta": {}} for i in range(n)},
            }

        a, b, c, d = node("a", "a", 38), node("b", "b", 38), node("c", "a", 1), node("d", "d", 1)
        c["details"] = {"needs": ["b"]}
        d["details"] = {"needs": ["c"]}
        result = evaluate([a, b, c, d], "a", budget=1400)
        self.assertTrue(result["partial"])
        self.assertIn("same-file", codes(result))
        self.assertEqual(result["order"]["dependencies"], [["b", "c"], ["c", "d"]])
        self.assertTrue(all("a" in (h["a"], h["b"]) for h in result["alerts"]))

    def test_file_intent_expires_without_retiring_a_busy_session(self):
        with closing(Store(Repo(self.root))) as db:
            actor = publish(db, "codex", "a", paths=["common.ts"])["id"]
            db.db.execute("UPDATE touches SET seen=seen-? WHERE actor=?", (db.ttl + 1, actor))
            db.update(actor, "codex", event="UserPromptSubmit")
            sessions, active, _, _ = session_nodes(db)
            self.assertEqual(sessions[0]["phase"], "active")
            self.assertNotIn("common.ts", active[0]["files"])

    def test_switch_and_rebase_disambiguate_plans(self):
        feature = self.tree("account")
        put(feature, "view.ts", "fetch('/api/rates')")
        self.commit(feature)
        with closing(Store(Repo(feature))) as db:
            actor = publish(db, "claude", "a", paths=["view.ts"], provide={"client": "v1"})["id"]
        put(self.root, "rates.ts", "app.get('/api/rates', h)")
        self.commit(self.root)
        git(feature, "rebase", "main")
        with closing(Store(Repo(feature))) as db:
            self.assertEqual(db.declarations()[0]["validity"], "head-changed")
            self.assertTrue(report(db, actor)["base"]["advanced"])
        git(feature, "switch", "-qc", "elsewhere")
        with closing(Store(Repo(feature))) as db:
            self.assertEqual(db.sessions()[0]["phase"], "switched")
            with self.assertRaises(ValueError):
                report(db, actor)
