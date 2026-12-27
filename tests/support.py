import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    ).stdout.rstrip()


def put(root, path, text):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    return file


class Project(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="workmesh test ")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.root = self.tmp / "project"
        self.env = patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "USERPROFILE": str(self.home),
                "WORKMESH_HOME": str(self.home / "state"),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_NAME": "Fixture",
                "GIT_COMMITTER_NAME": "Fixture",
                "GIT_AUTHOR_EMAIL": "test@example.invalid",
                "GIT_COMMITTER_EMAIL": "test@example.invalid",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.init(self.root)

    def init(self, root):
        root.mkdir()
        git(root, "init", "-q", "-b", "main")
        put(root, ".gitignore", "ignored/\nlocal.txt\n")
        put(root, "common.ts", "export type Order = { id: string }\n")
        self.commit(root, "initial")

    def commit(self, root, title="fixture"):
        git(root, "add", "--", ".")
        git(root, "commit", "-qm", title)
        return git(root, "rev-parse", "HEAD")

    def tree(self, branch="feature"):
        path = self.tmp / (branch.replace("/", "-") + " tree")
        git(self.root, "worktree", "add", "-qb", branch, str(path))
        return path
