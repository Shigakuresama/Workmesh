import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

from support import ROOT, Project, git

from workmesh.git import Repo
from workmesh.state import Store


class CliTest(Project):
    def call(self, *args, ok=True, data="", cwd=None):
        p = subprocess.run(
            [sys.executable, "-IBS", str(ROOT / "run.py"), "--json", *args],
            input=data,
            check=False,
            capture_output=True,
            text=True,
            cwd=cwd or self.root,
            timeout=8,
        )
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)
        self.assertNotEqual(p.returncode, 0)
        self.assertNotIn("Traceback", p.stderr)
        return p.stderr

    def test_nested_clients_do_not_guess_the_owner_of_an_action(self):
        with patch.dict(os.environ, {"CODEX_THREAD_ID": "outer", "CLAUDE_CODE_SESSION_ID": "inner"}):
            a = self.call("--client", "codex", "plan", "Original plan")["id"]
            b = self.call("--client", "claude", "plan", "Nested plan")["id"]
            self.assertNotEqual(a, b)
            self.call("--actor", b, "send", a, "Keep the old fields")
            for command in [("plan", "Wrong owner"), ("inbox",), ("finish",)]:
                self.assertIn("--actor", self.call(*command, ok=False))
            self.assertEqual(len(self.call("--actor", a, "inbox")["messages"]), 1)
            self.assertNotIn(a, [self.call("--session", "explicit", "plan", "Manual")["id"], b])
            plans = {s["id"]: s["title"] for s in self.call("status", "--quick")["sessions"]}
            self.assertEqual(plans[a], "Original plan")

    def test_eight_processes_share_one_question_and_each_receives_the_objection(self):
        trees = [self.root, self.tree("consumer"), self.tree("server")]
        clients = ["codex", "codex", "claude", "antigravity", "codex", "claude", "antigravity", "codex"]
        participants = range(len(clients))
        # This measures the election that an agent starts by hand. A box would already have asked.
        with closing(Store(Repo(self.root))) as db:
            db.configure({"questions": False})

        def invoke(i, *args):
            return self.call(*args, cwd=trees[i % len(trees)])

        def plan(i):
            return invoke(
                i,
                "--session",
                f"task-{i}",
                "--client",
                clients[i],
                "plan",
                f"Edit area {i}",
                "common.ts",
            )["id"]

        def act(i, *args):
            return invoke(i, "--actor", ids[i], *args)

        with ThreadPoolExecutor(len(clients)) as pool:
            ids = list(pool.map(plan, participants))
            self.assertEqual(len(set(ids)), len(clients))
            alerts = act(0, "status", "--quick")["alerts"]
            case = next(a["case"] for a in alerts if a["code"] == "same-file")
            replies = list(pool.map(lambda i: act(i, "discuss", case)["next"], participants))
            self.assertCountEqual(replies, ["ask"] + ["pending"] * 7)
            owner = replies.index("ask")
            act(
                owner,
                "discuss",
                case,
                "--answer",
                "Keep baseline",
                "--speaker",
                "Ana",
                "--channel",
                "mobile",
            )
            for i, inbox in enumerate(pool.map(lambda i: act(i, "inbox")["messages"], participants)):
                self.assertEqual(len(inbox), int(i != owner))
                if inbox:
                    origin = inbox[0]["origin"]
                    self.assertEqual((origin["channel"], origin["speaker"]), ("mobile", "Ana"))
            act(
                (owner + 1) % len(clients),
                "discuss",
                case,
                "--concern",
                "Check the API first",
                "--channel",
                "web",
            )
            states = list(pool.map(lambda i: act(i, "discuss", case)["next"], participants))
            self.assertEqual(states, ["contested"] * len(clients))
        for tree in trees:
            self.assertFalse(git(tree, "status", "--short"))

    def test_lifecycle_two_cli_processes_and_snapshot(self):
        a = self.call("--session", "a", "plan", "edit pricing", "common.ts", "--provide", "price=v2")
        b = self.call("--session", "b", "plan", "adjust checkout", "--use", "price=v1")
        self.assertNotEqual(a["id"], b["id"])
        status = self.call("--actor", b["id"], "status")
        self.assertIn("contract-mismatch", [a["code"] for a in status["alerts"]])
        mid = self.call("--actor", a["id"], "send", b["id"], "keep public field")["id"]
        self.assertEqual(self.call("--actor", b["id"], "inbox")["messages"][0]["id"], mid)
        self.assertTrue(self.call("--actor", b["id"], "ack", mid)["acknowledged"])
        self.assertFalse(self.call("--actor", b["id"], "inbox")["messages"])
        self.call("--actor", a["id"], "update", "--status", "blocked")
        self.assertEqual(self.call("--actor", a["id"], "finish")["status"], "done")
        self.assertEqual(
            self.call("prs", data='[{"number":8,"headBranch":"a","baseBranch":"main"}]')["imported"], 1
        )
        self.assertEqual(self.call("status")["pulls"]["items"][0]["number"], 8)
        self.assertFalse(git(self.root, "status", "--porcelain"))

    def test_rejects_private_paths_unsafe_inputs_and_unknown_actors(self):
        self.call("plan", "test", "../other", ok=False)
        self.call("plan", "test", ".env", ok=False)
        self.call("plan", "test", "ignored/value.ts", ok=False)
        self.call("--actor", "notalocalactor", "update", "--status", "done", ok=False)
        self.call("config", data='{"run":["test"]}', ok=False)
        self.assertNotIn("DO_NOT_LEAK_1234", self.call("plan", "token=DO_NOT_LEAK_1234", ok=False))
        self.call("status", cwd=self.tmp, ok=False)
        self.assertEqual(self.call("config", data='{"ttl":300}')["ttl"], 300)
        self.assertEqual(self.call("doctor")["database"], "ok")

    def test_routine_commands_and_fast_paths(self):
        self.assertEqual(self.call("impact", "docs/blog.md")["levels"], ["docs"])
        self.assertFalse(self.call("inspect", "common.ts", "--symbol", "Order")["automatic_delete"])
        self.assertEqual(
            self.call("verify", "--tag", "unit", "--", sys.executable, "-c", "pass")["outcome"], "passed"
        )
        self.call("verify", "--tag", "unit", "--", sys.executable, "-c", "raise SystemExit(3)", ok=False)

    def test_json_output_of_a_check_remains_machine_readable(self):
        result = self.call(
            "verify", "--tag", "syntax", "--", sys.executable, "-c", "print('ordinary runner output')"
        )
        self.assertEqual(result["outcome"], "passed")

    def test_lost_base_can_be_repaired_without_losing_the_session(self):
        git(self.root, "branch", "release")
        self.call("config", data='{"base":"release"}')
        who = self.call("--session", "mine", "plan", "A new view")["id"]
        git(self.root, "branch", "-m", "release", "renamed")
        result = self.call("--actor", who, "status")
        self.assertTrue(result["partial"])
        self.assertTrue(result["base"]["unavailable"])
        self.assertFalse(result["base"]["advanced"])
        self.assertEqual(result["base"]["name"], "release")
        self.assertFalse(self.call("doctor")["base_available"])
        self.assertEqual(self.call("config", data='{"base":"renamed"}')["base"], "renamed")
        self.assertTrue(self.call("doctor")["base_available"])
        self.assertEqual(self.call("--actor", who, "status")["base"]["name"], "renamed")
        self.call("config", data='{"base":false}', ok=False)
        self.assertIsNone(self.call("config", data='{"base":null}')["base"])
        self.assertEqual(self.call("status")["base"]["name"], "main")
