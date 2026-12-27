"""Index contracts. Worktree state takes priority over a prior cache hit."""

from contextlib import closing
from unittest.mock import patch

from support import Project, git, put
from test_mcp import call, init, invoke

from workmesh.catalog import index_project
from workmesh.cli import parser, run_command
from workmesh.git import GitError, Repo
from workmesh.impact import impact
from workmesh.privacy import MAX_FILE
from workmesh.resolver import config_data
from workmesh.signals import analyse
from workmesh.state import Store


class IndexTest(Project):
    def test_resume_then_reuse_and_rebuild_only_the_dirty_path(self):
        for i in range(12):
            put(self.root, f"z/{i}.ts", "import {Order} from '../common.js'")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            prior = (self.root / ".git/index").read_bytes()
            view = index_project(db, [], seconds=0)
            self.assertEqual(view["coverage"]["pending"], 13)
            self.assertTrue(view["partial"])
            initial = index_project(db, [], cap=5)
            self.assertEqual(initial["coverage"]["parsed"], 5)
            self.assertTrue(initial["partial"])
            full = run_command(db, parser().parse_args(["index"]))
            self.assertEqual(full["coverage"]["reused"], 5)
            self.assertEqual(full["coverage"]["parsed"], 8)
            self.assertFalse(full["partial"])
            self.assertEqual(prior, (self.root / ".git/index").read_bytes())
            with patch("workmesh.catalog.analyse", side_effect=AssertionError("Unexpected parse")):
                warm = impact(db, ["common.ts"])
                self.assertEqual(warm["coverage"]["reused"], 13)
            put(self.root, "z/4.ts", "import {Order} from '../missing'")
            edited = impact(db, ["common.ts"])
            self.assertEqual(edited["coverage"]["parsed"], 1)
            self.assertEqual(edited["coverage"]["local"], 1)
            self.assertNotIn("z/4.ts", edited["consumers"])
            self.assertEqual(impact(db, ["common.ts"])["coverage"]["parsed"], 0)

    def test_content_reused_between_worktrees_but_never_borrow_local_changes(self):
        put(self.root, "view.ts", "import {Order} from './common'")
        self.commit(self.root)
        sibling = self.tree()
        with closing(Store(Repo(self.root))) as first, closing(Store(Repo(sibling))) as other:
            impact(first, ["common.ts"])
            self.assertEqual(impact(other, ["common.ts"])["coverage"]["reused"], 2)
            put(sibling, "view.ts", "export const independent=1")
            git(sibling, "add", "--", "view.ts")
            self.assertFalse(impact(other, ["common.ts"])["consumers"])
            put(sibling, "view.ts", "import './common.js'")
            self.assertEqual(impact(other, ["common.ts"])["consumers"], ["view.ts"])
            (sibling / "view.ts").unlink()
            self.assertFalse(impact(other, ["common.ts"])["consumers"])
            self.assertEqual(impact(first, ["common.ts"])["consumers"], ["view.ts"])

    def test_drift_same_dirty_marker_discards_inferences(self):
        put(self.root, "consumer.ts", "import {Order} from './common'")
        with closing(Store(Repo(self.root))) as db:

            def mutate(path, raw):
                if path == "consumer.ts":
                    put(self.root, path, "export const version=2")
                return analyse(path, raw)

            with patch("workmesh.catalog.analyse", side_effect=mutate):
                result = impact(db, ["common.ts"])
            self.assertTrue(result["coverage"]["stale"])
            self.assertTrue(result["partial"])
            self.assertFalse(result["consumers"])
            self.assertFalse(result["findings"])
            self.assertFalse(impact(db, ["common.ts"])["consumers"])

    def test_exclusions_and_concurrent_policy_change_have_priority(self):
        put(self.root, "temporary/view.ts", "import {Order} from '../common'")
        with closing(Store(Repo(self.root))) as db, closing(Store(Repo(self.root))) as peer:

            def change_settings(path, raw):
                if path == "common.ts":
                    peer.configure({"exclude": ["temporary/*"]})
                return analyse(path, raw)

            with patch("workmesh.catalog.analyse", side_effect=change_settings):
                view = index_project(db, [])
            self.assertTrue(view["coverage"]["stale"])
            self.assertFalse(
                db.db.execute("SELECT count(*) FROM cache WHERE key LIKE 'catalog:%'").fetchone()[0]
            )
            self.assertFalse(impact(peer, ["common.ts"])["consumers"])

    def test_masked_large_linked_and_missing_objects_remain_unknown(self):
        put(self.root, "secret.env", "DONT_CACHE_THIS")
        put(self.root, "masked.ts", "import './common'")
        put(self.root, "large.ts", " " * (MAX_FILE + 1))
        (self.root / "link.ts").symlink_to(self.root / "secret.env")
        self.commit(self.root)
        git(self.root, "update-index", "--assume-unchanged", "masked.ts")
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["common.ts"], deep=True)
            self.assertEqual(result["coverage"]["unavailable"], 3)
            self.assertTrue(result["partial"])
            self.assertFalse(result["consumers"])
            for f in db.path.parent.iterdir():
                self.assertNotIn(b"DONT_CACHE_THIS", f.read_bytes())
            db.configure({"ttl": 1500})
            with patch.object(db.repo, "objects", side_effect=GitError("No local object")):
                missing = impact(db, ["common.ts"])
            self.assertTrue(missing["partial"])
            self.assertFalse(missing["findings"])

    def test_cli_mcp_coverage_and_no_cost_for_docs(self):
        put(self.root, "pkg/view.ts", "import {Order} from '../common'")
        self.commit(self.root)  # Only Git-verified facts persist between MCP requests.
        with closing(Store(Repo(self.root))) as db:
            with patch("workmesh.impact.index_project", side_effect=AssertionError("No source scan")):
                self.assertIsNone(impact(db, ["guide.md"], deep=True)["coverage"])
            result = run_command(db, parser().parse_args(["impact", "--deep", "common.ts"]))
            self.assertEqual(result["coverage"]["indexed"], 2)
        result = invoke(
            self.root,
            init()
            + [
                call("impact", paths=["common.ts"], deep=True),
                call("status", deep=True),
                call("inspect", path="common.ts", deep=True),
                call("impact", paths=["common.ts"], deep="true"),
            ],
        )
        for row in result[1:4]:
            self.assertEqual(row["result"]["structuredContent"]["coverage"]["reused"], 2)
        self.assertTrue(result[-1]["result"]["isError"])

    def test_configs_are_data_only_and_aliases_cannot_escape(self):
        self.assertEqual(config_data(b'{"path":",} // x", /**/ }')["path"], ",} // x")
        put(
            self.root,
            "tsconfig.json",
            '{"extends":"./tsconfig.json","compilerOptions":{"paths":{"@/*":["../*"]}}}',
        )
        put(self.tmp, "model.ts", "export const OFF_LIMITS=1")
        put(self.root, "a/model.ts", "export const available=1")
        put(self.root, "a/read.ts", "import * as m from '@/model'")
        put(self.root, "package.json", '{"name":"one","scripts":{"test":"touch OUTSIDE"}}')
        with closing(Store(Repo(self.root))) as db:
            result = index_project(db, [])
            self.assertTrue(result["partial"])
            self.assertNotIn("a/read.ts", result["graph"])
            self.assertFalse((self.root / "OUTSIDE").exists())
            for f in db.path.parent.iterdir():
                self.assertNotIn(b"OFF_LIMITS", f.read_bytes())
                self.assertNotIn(b"touch OUTSIDE", f.read_bytes())

    def test_selective_query_prioritizes_import_alias_before_unrelated_neighbors(self):
        put(self.root, "libs/kit/src/contract.gen.ts", "export interface Receipt {id: string}")
        put(
            self.root,
            "libs/kit/package.json",
            '{"name":"@company/tax","exports":{".":"./src/contract.gen.ts"}}',
        )
        put(
            self.root,
            "tsconfig.json",
            '{"compilerOptions":{"paths":{"@current":["libs/kit/src/contract.gen.ts"]}}}',
        )
        for i in range(1100):
            put(self.root, f"libs/kit/other/entry{i}.ts", "export const other=1")
        put(self.root, "z/report.ts", "import type {Receipt} from '@company/tax'")
        put(self.root, "z/client.ts", "import type {Receipt} from '@current'")
        put(self.root, "z/not-a-user.ts", "// import {Receipt} from '@current'")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["libs/kit/src/contract.gen.ts"])
            self.assertEqual(result["consumers"], ["z/client.ts", "z/report.ts"])
            self.assertLess(result["coverage"]["parsed"], 350)
            self.assertTrue(result["partial"])

    def test_package_entry_does_not_spend_budget_on_src_or_sibling_exports(self):
        entry = "packages/kit/src/index.ts"
        put(self.root, entry, "export const tax = 1")
        put(self.root, "packages/kit/src/other.ts", "export const total = 3")
        put(
            self.root,
            "packages/kit/package.json",
            '{"name":"@app/kit","exports":{".":"./src/index.ts","./other":"./src/other.ts"}}',
        )
        for i in range(1050):
            put(self.root, f"app/consumer{i}.ts", "import {total} from '@app/kit/other'\nconst src = 2")
        put(self.root, "zzz/consumer.ts", "import {tax} from '@app/kit'")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            found = impact(db, [entry])
        self.assertEqual(found["consumers"], ["zzz/consumer.ts"])
        self.assertLess(found["coverage"]["parsed"], 350)

    def test_interrupted_prefilter_keeps_verified_candidates_and_reports_incompleteness(self):
        repo = Repo(self.root)
        paths = ["matched.ts"] + [f"src/file{i:05d}.ts" for i in range(4200)]
        with patch(
            "workmesh.git.git", side_effect=[b"matched.ts\0unexpected.ts\0", GitError("late batch")]
        ):
            hits, complete = repo.matching_names(paths, ["needle"], deadline=float("inf"))
        self.assertEqual(hits, {"matched.ts"})
        self.assertFalse(complete)
        with patch("workmesh.git.git") as grep:
            self.assertEqual(repo.matching_names(paths, ["needle"], deadline=0), (set(), False))
            self.assertEqual(repo.matching_names([], ["needle"], deadline=0), (set(), True))
            grep.assert_not_called()
