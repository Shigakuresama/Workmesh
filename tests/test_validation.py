import os
import sys
import threading
from contextlib import closing
from unittest.mock import patch

from support import Project, git, put

from workmesh.git import Repo
from workmesh.state import Store, actor_id
from workmesh.validation import verify


class VerificationTest(Project):
    def setUp(self):
        super().setUp()
        self.db = Store(Repo(self.root))
        self.addCleanup(self.db.close)
        self.a = actor_id(self.db.repo, "codex", "check")
        self.b = actor_id(self.db.repo, "claude", "check")
        self.command = [sys.executable, "-I", "-S", "-c", "assert 3 == 3"]

    def run_check(self, **changes):
        kwargs = {
            "actor": self.a,
            "command": self.command,
            "tag": "unit",
            "context": "python-local-1",
            "share": True,
        }
        kwargs.update(changes)
        return verify(self.db, **kwargs)

    def test_same_state_opt_in_and_nothing_else(self):
        self.assertEqual(self.run_check()["outcome"], "passed")
        self.assertEqual(self.run_check(actor=self.b)["outcome"], "reused")
        self.assertEqual(self.run_check(share=False)["outcome"], "passed")
        self.assertEqual(self.run_check(context="python-local-2")["outcome"], "passed")
        with patch.dict(os.environ, {"MY_TEST_ENV": "changed"}):
            self.assertEqual(self.run_check()["outcome"], "passed")
        put(self.root, "common.ts", "index")
        git(self.root, "add", "--", "common.ts")
        self.assertEqual(self.run_check()["outcome"], "passed")
        put(self.root, "common.ts", "working copy")
        self.assertEqual(self.run_check()["outcome"], "passed")
        put(self.root, "pytest.ini", "[pytest]")
        self.assertEqual(self.run_check()["outcome"], "passed")

    def test_no_reuse_for_sensitive_ignored_or_failing(self):
        failing = self.command[:-1] + ["raise SystemExit(3)"]
        self.assertEqual(self.run_check(command=failing)["returncode"], 3)
        self.assertEqual(self.run_check(command=failing)["outcome"], "failed")
        put(self.root, "ignored/state", "local")
        for _ in range(2):
            result = self.run_check()
            self.assertNotEqual(result["outcome"], "reused")
            self.assertFalse(result["shareable"])
        with self.assertRaises(ValueError):
            self.run_check(context="")
        with self.assertRaises(ValueError):
            self.run_check(command=["npm", "run", "pr-ready"])

    def test_change_during_execution_is_not_a_pass(self):
        cmd = self.command[:-1] + ["open('common.ts','w').write('changed')"]
        result = self.run_check(command=cmd)
        self.assertEqual(result["outcome"], "obsolete")
        self.assertNotEqual(result["returncode"], 0)

    def test_detached_worktrees_on_one_commit_do_not_share_a_success(self):
        peer = self.tree("peer")
        command = self.command[:-1] + [
            f"import os; raise SystemExit(0 if os.getcwd() == {str(self.root)!r} else 9)"
        ]
        for root, expected in ((self.root, "passed"), (peer, "failed")):
            git(root, "switch", "--detach")
            with closing(Store(Repo(root))) as db:
                actor = actor_id(db.repo, "codex", "check")
                result = verify(db, actor, command, "unit", "local", True)
                self.assertEqual(result["outcome"], expected)

    def test_relative_program_is_resolved_from_the_test_directory(self):
        subdir = self.root / "subdir"
        subdir.mkdir()
        program = put(self.tmp, "tools/check", "#!/bin/sh\nexit 0\n")
        program.chmod(0o700)
        put(self.root, "tools/check", "#!/bin/sh\nexit 0\n").chmod(0o700)
        original = os.getcwd()
        try:
            os.chdir(subdir)
            with patch.dict(os.environ, {"PATH": "../tools" + os.pathsep + os.environ["PATH"]}):
                for command in (["../tools/check"], ["check"]):
                    with self.subTest(command=command):
                        program.write_text("#!/bin/sh\nexit 0\n")
                        self.assertEqual(self.run_check(command=command)["outcome"], "passed")
                        program.write_text("#!/bin/sh\nexit 19\n")
                        self.assertEqual(self.run_check(command=command)["returncode"], 19)
        finally:
            os.chdir(original)

    def test_concurrent_exclusion_invalidates_a_running_check(self):
        def change_config(*args):
            with closing(Store(Repo(self.root))) as other:
                other.configure({"exclude": ["common.ts"]})
            return 0

        with patch("workmesh.validation.execute", side_effect=change_config):
            result = self.run_check()
        self.assertEqual(result["outcome"], "obsolete")
        self.assertFalse(result["shareable"])

    def test_concurrent_equivalent_check_has_one_executor(self):
        entered, leave = threading.Event(), threading.Event()
        results = []

        def runner(*args, **kwargs):
            entered.set()
            leave.wait(3)
            return 0

        def checking():
            with closing(Store(Repo(self.root))) as db:
                results.append(verify(db, self.b, self.command, "unit", "python-local-1", True))

        with patch("workmesh.validation.execute", side_effect=runner) as execute:
            thread = threading.Thread(target=checking)
            thread.start()
            try:
                self.assertTrue(entered.wait(3))
                second = self.run_check()
                self.assertEqual(second["outcome"], "running")
                self.assertNotEqual(second["returncode"], 0)
            finally:
                leave.set()
                thread.join()
            self.assertEqual(execute.call_count, 1)
            self.assertEqual(results[0]["outcome"], "passed")

    def test_cached_success_is_rechecked_after_a_concurrent_change(self):
        from workmesh.validation import capture

        self.assertEqual(self.run_check()["outcome"], "passed")
        calls = []

        def capture_then_edit(*args):
            result = capture(*args)
            calls.append(result)
            if len(calls) == 1:
                put(self.root, "common.ts", "another session edited this during lookup")
            return result

        with patch("workmesh.validation.capture", side_effect=capture_then_edit):
            changed = self.run_check(actor=self.b)
        self.assertEqual(changed["outcome"], "obsolete")
        self.assertFalse(changed["shareable"])
        self.assertEqual(changed["returncode"], 75)
        self.assertEqual(self.run_check(actor=self.b)["outcome"], "passed")
