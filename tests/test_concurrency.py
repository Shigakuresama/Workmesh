"""Separate processes, independent checkouts and a killed writer on a real local filesystem."""

import concurrent.futures
import json
import os
import subprocess
import sys
import threading
from contextlib import closing

from support import ROOT, Project, git, put
from test_hooks import event

from workmesh.git import Repo
from workmesh.service import publish, report
from workmesh.state import Store, actor_id


def launch(root, client, data):
    result = subprocess.run(
        [sys.executable, "-IBS", str(ROOT / "run.py"), "hook", client],
        input=json.dumps(data),
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
        cwd=root,
    )
    if result.stderr:
        raise AssertionError(result.stderr[:150])
    return json.loads(result.stdout)


class ConcurrencyTest(Project):
    def test_24_cold_processes_in_three_worktrees_no_lost_writes(self):
        roots = [self.root, self.tree("api"), self.tree("mobile")]
        clients = ["codex", "claude", "antigravity"]
        n = 24
        barrier = threading.Barrier(n, timeout=10)

        def worker(i):
            root, client = roots[i % 3], clients[(i // 3) % 3]
            p = f"module{i}.ts"
            put(root, p, f"export function independent{i}() {{ return {i} }}")
            evt = event(root, client, "writer" + str(i), path=p)
            barrier.wait()
            return launch(root, client, evt)

        with concurrent.futures.ThreadPoolExecutor(n) as pool:
            results = list(pool.map(worker, range(n)))
        self.assertEqual(len(results), n)
        with closing(Store(Repo(self.root))) as db:
            self.assertEqual(len(db.sessions()), n)
            self.assertEqual(len({s["tree"] for s in db.sessions()}), 3)
            self.assertEqual({s["client"] for s in db.sessions()}, set(clients))
            self.assertEqual(len({p for s in db.sessions() for p in db.touches(s["id"])}), n)
            self.assertEqual(db.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertFalse(report(db, branches=0)["alerts"])

    def test_killed_writer_rolls_back_and_next_agent_continues(self):
        with closing(Store(Repo(self.root))) as db:
            actor = publish(db, "claude", "first", title="original")["id"]
            path = db.path
        code = (
            "import sqlite3,sys,time\nc=sqlite3.connect(sys.argv[1]);c.execute('BEGIN IMMEDIATE')\n"
            "c.execute(\"UPDATE sessions SET title='incomplete'\")\nprint('locked',flush=True)\nsys.stdin.read()"
        )
        with subprocess.Popen(
            [sys.executable, "-IS", "-c", code, str(path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(), "locked")
                result = launch(
                    self.root, "codex", event(self.root, "codex", "second", path="common.ts")
                )
                self.assertEqual(result, {})
            finally:
                child.kill()
                child.wait(3)
        launch(self.root, "codex", event(self.root, "codex", "second", path="common.ts"))
        with closing(Store(Repo(self.root))) as db:
            self.assertEqual(db.get(actor)["title"], "original")
            self.assertEqual(len(db.sessions()), 2)

    def test_concurrent_publish_cas(self):
        with closing(Store(Repo(self.root))) as db:
            initial = publish(db, "cli", "tester", title="start")
        barrier = threading.Barrier(4, timeout=5)

        def writer(i):
            with closing(Store(Repo(self.root))) as other:
                barrier.wait()
                try:
                    publish(other, "cli", "tester", title=f"revision-{i}", expected=initial["revision"])
                except ValueError:
                    return False
                return True

        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(writer, range(4))), 1)

    def test_filesystem_edit_between_read_and_delete_never_gets_auto_permission(self):
        with closing(Store(Repo(self.root))) as db:
            db.configure({"guard": True})
        launch(self.root, "claude", event(self.root, "claude", "peer", path="common.ts"))
        put(self.root, "common.ts", "new by user")
        result = launch(
            self.root, "codex", event(self.root, "codex", "actor", "PreToolUse", "common.ts", True)
        )
        self.assertNotIn('"allow"', json.dumps(result))
        self.assertIn("va a borrar common.ts", json.dumps(result, ensure_ascii=False))
        self.assertEqual((self.root / "common.ts").read_text(), "new by user")

    def test_parallel_branches_independent_commits_and_incoming_base(self):
        left, right = self.tree("report"), self.tree("orders")
        put(right, "Card.tsx", "const data=fetch('/api/orders'); show(data.price)")
        launch(right, "codex", event(right, "codex", "client", path="Card.tsx"))

        def add(root, path, text):
            put(root, path, text)
            return self.commit(root, path)

        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            a = pool.submit(add, self.root, "routes.ts", "app.get('/api/orders', handler)")
            b = pool.submit(add, left, "README.md", "independent")
            head, peer = a.result(), b.result()
        with closing(Store(Repo(right))) as db:
            me = actor_id(db.repo, "codex", "client")
            data = report(db, focus=me)
            self.assertTrue(data["base"]["advanced"])
            self.assertIn("api-consumer", [h["code"] for h in data["alerts"]])
            self.assertFalse(any("README.md" in h["files"] for h in data["alerts"]))
        self.assertEqual(git(left, "rev-parse", "HEAD"), peer)
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), head)

    def test_same_worktree_under_independent_terminals(self):
        import pty
        from contextlib import ExitStack

        with ExitStack() as stack:
            procs = []
            for name in ("a", "b", "c"):
                master, slave = pty.openpty()
                stack.callback(os.close, master)
                stack.callback(os.close, slave)
                cmd = [
                    sys.executable,
                    "-IBS",
                    str(ROOT / "run.py"),
                    "--json",
                    "--session",
                    name,
                    "plan",
                    "work " + name,
                    "common.ts",
                ]
                proc = stack.enter_context(
                    subprocess.Popen(
                        cmd,
                        stdin=slave,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        cwd=self.root,
                        text=True,
                        start_new_session=True,
                    )
                )
                procs.append(proc)
            actors = []
            for proc in procs:
                out, err = proc.communicate(timeout=5)
                self.assertEqual(proc.returncode, 0, err)
                actors.append(json.loads(out)["id"])
            self.assertEqual(len(set(actors)), 3)
        with closing(Store(Repo(self.root))) as db:
            self.assertEqual(len(report(db, focus=actors[0])["alerts"]), 2)
