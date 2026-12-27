"""Coverage for incidental drafts, privacy upgrades and bounded reads."""

from contextlib import closing
from unittest.mock import patch

from support import Project, put

from workmesh.catalog import index_project
from workmesh.git import Repo
from workmesh.signals import analyse
from workmesh.snapshot import snapshot
from workmesh.state import Store


class RetentionTest(Project):
    def test_incidental_draft_metadata_stays_out_of_persistent_index(self):
        put(self.root, "common.ts", "export function EphemeralChange() { return 3 }")
        draft = put(self.root, "draft.py", "def transient_calculation():\n    return 42\n")
        with closing(Store(Repo(self.root))) as db:
            view = index_project(db, [], deep=True)
            self.assertIn("transient_calculation", view["index"]["draft.py"]["exports"])
            snapshot(db)
            for file in db.path.parent.iterdir():
                self.assertNotIn(b"transient_calculation", file.read_bytes())
                self.assertNotIn(b"EphemeralChange", file.read_bytes())
            draft.unlink()
            self.assertNotIn("draft.py", index_project(db, [])["index"])
        instrument = patch("workmesh.catalog.analyse", wraps=analyse)
        with closing(Store(Repo(self.root))) as db, instrument as parse:
            index_project(db, [])
            self.assertEqual(parse.call_count, 1)

    def test_catalog_older_than_ledger_version_is_purged(self):
        with closing(Store(Repo(self.root))) as db:
            db.cache("catalog:stale", {"exports": {"Obsolete": "1"}})
            db.cache("index-version", "0")
        with closing(Store(Repo(self.root))) as new:
            self.assertIsNone(new.cached("catalog:stale"))

    def test_root_config_wins_under_small_limit(self):
        put(self.root, "tsconfig.json", '{"compilerOptions":{"paths":{"@order":["./common.ts"]}}}')
        put(self.root, "apps/child/package.json", '{"name":"child"}')
        put(self.root, "use.ts", "import '@order'")
        with closing(Store(Repo(self.root))) as db, patch("workmesh.catalog.MAX_CONFIGS", 1):
            data = index_project(db, [])
            self.assertEqual(data["graph"].get("use.ts"), ["common.ts"])
            self.assertTrue(data["partial"])

    def test_git_reads_are_split_not_silently_truncated(self):
        paths = [f"p{i}.ts" for i in range(36)]
        for p in paths:
            put(self.root, p, "a" * 180000)
        self.commit(self.root)
        repo = Repo(self.root)
        self.assertEqual(set(paths), set(repo.blobs(repo.head, paths)))
