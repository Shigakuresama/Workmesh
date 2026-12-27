import os
from unittest.mock import patch

from support import Project, git, put

from workmesh.git import GitError, Repo
from workmesh.privacy import public_note, read_file, safe_path


class GitTest(Project):
    def test_worktree_identity_and_cwd(self):
        other = self.tree("api/orders")
        sub = other / "src"
        sub.mkdir()
        r, r2 = Repo(self.root), Repo(sub)
        self.assertEqual(r.key, r2.key)
        self.assertNotEqual(r.tid, r2.tid)
        self.assertEqual(r2.root, other)
        self.assertEqual(r2.branch, "api/orders")
        self.assertEqual(r2.base, "main")
        self.assertEqual(len(r.records()), 2)
        self.init(self.tmp / "unrelated")
        self.assertNotEqual(Repo(self.tmp / "unrelated").key, r.key)
        with self.assertRaises(GitError):
            Repo(self.tmp)

    def test_scoped_clean_status(self):
        r = Repo(self.root)
        put(self.root, "common.ts", "first")
        git(self.root, "add", "--", "common.ts")
        put(self.root, "common.ts", "second")
        for file in ["a b.py", ".env.local", "ignored/x.ts", "quoted\nname.js", "new/f.py", "token.pem"]:
            put(self.root, file, "secret")
        before = (self.root / ".git/index").read_bytes()
        self.assertEqual(r.dirty(), {"common.ts": "MM", "a b.py": "??", "new/f.py": "??"})
        self.assertEqual(r.allowed(["common.ts", "ignored/x.ts", "local.txt"]), ["common.ts"])
        self.assertEqual((self.root / ".git/index").read_bytes(), before)
        self.assertEqual(r.blob(":", "common.ts"), b"first")
        self.assertIn(b"Order", r.blob(r.head, "common.ts"))
        self.assertIsNone(r.blob(r.head, "missing.ts"))

    def test_safety(self):
        other = self.tmp / "outside"
        put(other, "sensitive.py", "unavailable")
        (self.root / "escape").symlink_to(other, target_is_directory=True)
        for file in (
            "../outside/sensitive.py",
            ".git/index",
            ".scratch/handoff.md",
            "test/.env.conda",
            "foo/id_rsa",
            "escape/sensitive.py",
            "a\0b",
            "/outside",
            ".npmrc",
            "a/credentials.json",
            "passwords.txt",
        ):
            self.assertIsNone(safe_path(self.root, file), file)
        self.assertIsNone(read_file(self.root, "escape/sensitive.py"))
        self.assertEqual(safe_path(self.root, self.root / "common.ts"), "common.ts")
        self.assertEqual(public_note("Prueba de sincronización"), "Prueba de sincronización")
        for value in ("secret=do-not-store", "Bearer SOMEVALUE", "ghp_" + "X" * 36, "a@b.com"):
            with self.assertRaises(ValueError):
                public_note(value)

    def test_path_sensitive_filters_are_not_executed(self):
        marker = self.tmp / "unexpected"
        git(self.root, "config", "filter.fixture.clean", "touch '" + str(marker) + "'; cat")
        put(self.root, ".gitattributes", "*.ts filter=fixture\n")
        put(self.root, "common.ts", "x")
        with patch.dict(os.environ, {"GIT_DIR": str(self.tmp / "bad")}):
            self.assertIn("common.ts", Repo(self.root).dirty())
        self.assertFalse(marker.exists())

    def test_empty_and_detached(self):
        tmp = self.tmp / "initial"
        tmp.mkdir()
        git(tmp, "init", "-q", "-b", "new")
        r = Repo(tmp)
        self.assertEqual(r.head, "")
        self.assertEqual(r.branch, "new")
        git(self.root, "switch", "--detach", "-q")
        self.assertTrue(Repo(self.root).branch.startswith("@"))

    def test_staged_deletion_and_untracked_recreation_keep_both_layers(self):
        git(self.root, "rm", "--cached", "common.ts")
        repo = Repo(self.root)
        self.assertEqual(repo.dirty()["common.ts"], "D?")
        from contextlib import closing

        from workmesh.snapshot import snapshot
        from workmesh.state import Store

        with closing(Store(repo)) as db:
            layers = snapshot(db)["nodes"]
            indexed = next(n for n in layers if n["kind"] == "index")
            local = next(n for n in layers if n["kind"] == "local")
            self.assertIn("Order", indexed["files"]["common.ts"]["meta"]["removed"])
            self.assertIn("Order", local["files"]["common.ts"]["meta"]["exports"])

    def test_bounded_output_and_timeout_do_not_modify_repo(self):
        from workmesh.git import git as read_git

        with self.assertRaises(GitError):
            read_git(self.root, "ls-files", "-z", limit=2)
        with self.assertRaises(GitError):
            read_git(self.root, "ls-files", "-z", timeout=0.000001)
        self.assertEqual(git(self.root, "status", "--porcelain"), "")
