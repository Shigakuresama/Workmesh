"""Changes at stage boundaries, during reads and across parser upgrades."""

import json
from contextlib import closing
from unittest.mock import patch

from support import Project, git, put
from test_analysis import task

from workmesh.analysis import evaluate
from workmesh.catalog import index_project
from workmesh.git import Repo
from workmesh.impact import impact, inspect_removal
from workmesh.service import publish
from workmesh.signals import analyse
from workmesh.state import Store


class StabilityTest(Project):
    def test_content_equivalence_survives_staging_and_commit(self):
        put(self.root, "buyer.ts", "import {Order} from './common.js'")
        with closing(Store(Repo(self.root))) as db:
            self.assertEqual(index_project(db, [])["coverage"]["local"], 1)
            git(self.root, "add", "--", "buyer.ts")
            self.assertEqual(index_project(db, [])["coverage"]["parsed"], 0)
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            stable = index_project(db, [])
            self.assertEqual(stable["coverage"]["reused"], 2)
            put(self.root, "buyer.ts", "export const changed=true")
            self.assertFalse(impact(db, ["common.ts"])["consumers"])
            put(self.root, "buyer.ts", "import {Order} from './common.js'")
            self.assertEqual(index_project(db, [])["coverage"]["parsed"], 0)

    def test_unrelated_edit_drops_only_changed_facts(self):
        put(self.root, "buyer.ts", "import './common'")
        put(self.root, "peer.ts", "import './common'")
        self.commit(self.root)

        def race(p, raw):
            if p == "common.ts":
                put(self.root, "peer.ts", "export const changed=2")
                git(self.root, "add", "--", "peer.ts")
            return analyse(p, raw)

        with closing(Store(Repo(self.root))) as db:
            with patch("workmesh.catalog.analyse", side_effect=race):
                result = impact(db, ["common.ts"])
            self.assertTrue(result["partial"])
            self.assertEqual(result["consumers"], ["buyer.ts"])
            self.assertEqual(result["coverage"]["invalidated"], 1)
            current = impact(db, ["common.ts"])
            self.assertFalse(current["partial"])
            self.assertEqual(current["consumers"], ["buyer.ts"])

    def test_config_change_invalidates_resolution(self):
        put(self.root, "buyer.ts", "import '@shop/model'")
        put(self.root, "tsconfig.json", '{"compilerOptions":{"paths":{"@shop/model":["common.ts"]}}}')

        def race(p, raw):
            if p == "common.ts":
                put(self.root, "tsconfig.json", '{"compilerOptions":{}}')
            return analyse(p, raw)

        with closing(Store(Repo(self.root))) as db, patch("workmesh.catalog.analyse", side_effect=race):
            result = impact(db, ["common.ts"])
            self.assertTrue(result["coverage"]["stale"])
            self.assertFalse(result["consumers"])

    def test_upgrade_scrubs_derived_text_and_keeps_provenance_once(self):
        with closing(Store(Repo(self.root))) as db:
            who = publish(db, "claude", "legacy", paths=["common.ts"], title="Review lifecycle")["id"]
            stamp = "f" * 64
            db.db.execute("DELETE FROM cache WHERE key='sanitized-lexer'")
            db.db.execute(
                "UPDATE touches SET meta=?", (json.dumps({"stamp": stamp, "uses": ["LegacyValue"]}),)
            )
            db.cache("sig:legacy", ["LegacyValue"])
        with closing(Store(Repo(self.root), fast=True)) as db:
            self.assertEqual(db.get(who)["title"], "Review lifecycle")
            self.assertEqual(db.touches(who)["common.ts"]["meta"], {"stamp": stamp, "partial": True})
            self.assertIsNone(db.cached("sig:legacy"))
            db.cache("sig:probe", ["NewPublicType"])
        with closing(Store(Repo(self.root))) as db:
            self.assertEqual(db.cached("sig:probe"), ["NewPublicType"])

    def test_big_pair_focuses_late_contract_even_under_small_budget(self):
        a, b = task("a", "a.ts"), task("b", "b.ts")
        for i in range(55):
            for node in (a, b):
                p = f"{node['id']}/{i}.ts"
                node["files"][p] = {"mode": "edit", "meta": {"stamp": p, "uses": ["Irrelevant"]}}
        a["files"].update(
            task(
                "a",
                "z.ts",
                "app.get('/orders',h);res.json({sum:5})",
                "app.get('/orders',h);res.json({total:5})",
            )["files"]
        )
        b["files"].update(task("b", "y.ts", "const v=fetch('/orders'); log(v.total)")["files"])
        result = evaluate([a, b], budget=3)
        self.assertTrue(result["partial"])
        self.assertIn("api-field-removed", [h["code"] for h in result["alerts"]])

    def test_indexed_inspect_probes_only_visible_files_and_prefers_dirty_content(self):
        put(self.root, "gone.ts", "const ref=Order")
        put(self.root, "stable.ts", "const ref=Order")
        put(self.root, "excluded/hidden.ts", "const ref=Order")
        put(self.root, "doc.md", "Order")
        self.commit(self.root)
        put(self.root, "gone.ts", "let v=1")
        put(self.root, "unsaved.ts", "const item=Order")
        with closing(Store(Repo(self.root))) as db:
            db.configure({"exclude": ["excluded/*"]})
            with patch.object(db.repo, "matching_names", wraps=db.repo.matching_names) as search:
                data = inspect_removal(db, "common.ts", "Order", deep=True)
            self.assertEqual(data["references"], ["stable.ts", "unsaved.ts"])
            self.assertEqual(data["documentation"], ["doc.md"])
            self.assertTrue(search.called)
            self.assertNotIn("excluded/hidden.ts", search.call_args[0][0])
            self.assertNotIn("gone.ts", search.call_args[0][0])

    def test_distances_and_full_counts_survive_display_limits(self):
        put(self.root, "z/direct.ts", "import '../common'")
        for i in range(90):
            put(self.root, f"a/indirect{i}.ts", "import '../z/direct'")
        put(self.root, "a/reader.test.ts", "import './indirect2'")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            data = impact(db, ["common.ts"], deep=True)
        self.assertEqual(data["direct_count"], 1)
        self.assertEqual(data["consumer_count"], 91)
        self.assertEqual(data["test_count"], 1)
        self.assertEqual(data["consumers"][0], "z/direct.ts")
        self.assertTrue(data["partial"])
        self.assertIn(["common.ts", "z/direct.ts"], data["paths"])

    def test_upgrading_preview_parser_invalidates_derived_data_once_even_on_fast_open(self):
        with closing(Store(Repo(self.root))) as db:
            db.cache("sanitized-lexer", True)
            db.cache("catalog:older", {"uses": ["OldName"]})
        with closing(Store(Repo(self.root), fast=True)) as db:
            self.assertIsNone(db.cached("catalog:older"))
            db.cache("catalog:new", {"exports": {}})
        with closing(Store(Repo(self.root))) as db:
            self.assertIsNotNone(db.cached("catalog:new"))

    def test_incomplete_identifier_search_keeps_positive_reference_and_warns(self):
        put(self.root, "visible.ts", "const row: Order = getOrder()")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            with patch.object(db.repo, "matching_names", return_value=({"visible.ts"}, False)):
                data = inspect_removal(db, "common.ts", "Order")
            self.assertEqual(data["references"], ["visible.ts"])
            self.assertTrue(data["coverage"]["search_partial"])
            self.assertTrue(data["partial"])
            self.assertFalse(data["automatic_delete"])
