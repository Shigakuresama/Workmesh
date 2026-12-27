"""Replay the same edit stream in two isolated ledgers with freshly launched hook processes."""

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from support import Project, put
from test_hooks import event


def replay(previous, rounds):
    project = Project()
    project.setUp()
    try:
        root = project.root
        for i in range(rounds + 1):
            put(root, f"other-{i}.ts", f"export const id = {i}")
        project.commit(root)
        runners = {"previous": previous, "current": ROOT / "run.py"}
        results = {
            name: {"fresh": [], "shared": [], "user_notices": 0, "agent_overlap": 0} for name in runners
        }

        def hook(name, session, path, kind="PreToolUse"):
            env = dict(os.environ, WORKMESH_HOME=str(project.home / name))
            payload = json.dumps(event(root, "codex", session, kind, path))
            started = time.perf_counter_ns()
            result = subprocess.run(
                [sys.executable, "-IBS", runners[name], "hook", "codex"],
                cwd=root,
                capture_output=True,
                timeout=5,
                text=True,
                check=True,
                input=payload,
                env=env,
            )
            elapsed = (time.perf_counter_ns() - started) / 1e6
            if result.stderr:
                raise AssertionError("Hook produced diagnostic output")
            return json.loads(result.stdout), elapsed

        for name in runners:
            hook(name, "solo", "other-0.ts")
        for i in range(1, rounds + 1):
            put(root, "common.ts", f"export type Order = {{ price{i}: number }}")
            for name in list(runners) if i % 2 else list(reversed(runners)):
                current = results[name]
                solo, fresh = hook(name, "solo", f"other-{i}.ts")
                assert "systemMessage" not in solo
                hook(name, "first", "common.ts", "PostToolUse")
                item, shared = hook(name, "second", "common.ts")
                current["fresh"].append(fresh)
                current["shared"].append(shared)
                current["user_notices"] += int("systemMessage" in item)
                current["agent_overlap"] += int("same-file" in str(item))
                assert "permissionDecision" not in str(item)
        for row in results.values():
            assert row["agent_overlap"] >= 1
            for family in ("shared", "fresh"):
                values = row.pop(family)
                row[family + "_median_ms"] = round(statistics.median(values), 2)
                row[family + "_max_ms"] = round(max(values), 2)
        assert results["current"]["user_notices"] == 1
        return {"rounds": rounds, "python": sys.version.split()[0], **results}
    finally:
        project.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("previous", type=Path, help="Trusted previous run.py")
    parser.add_argument("--rounds", type=int, default=16)
    args = parser.parse_args()
    print(json.dumps(replay(args.previous.resolve(strict=True), args.rounds), indent=2))
