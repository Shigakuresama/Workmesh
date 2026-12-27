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
