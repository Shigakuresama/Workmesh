"""Paired, local-only benchmark. Creates two isolated HOME directories and throwaway Git histories."""

import argparse
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from support import ROOT, Project, git, put

sys.path.insert(0, str(ROOT))
from test_hooks import event

from workmesh.git import Repo
from workmesh.state import Store


def sample(start):
    return round((time.perf_counter_ns() - start) / 1e6, 3)


def summary(values):
    ordered = sorted(values)
    return {
        "n": len(values),
        "p50": round(statistics.median(values), 3),
        "p95": ordered[math.ceil(0.95 * len(ordered)) - 1],
        "ms": values,
    }


def command(root, argv, data=None):
    return subprocess.run(
        argv,
        cwd=root,
        check=True,
        text=True,
        capture_output=True,
        input=json.dumps(data) if data else "",
        timeout=15,
    ).stdout


def measure(count, hook_count):
    project = Project()
    project.setUp()
    try:
        before = project.tmp / "baseline"
        project.init(before)
        alternative = project.tmp / "bare-home"
        alternative.mkdir()
        profiles = {"before": (before, alternative), "after": (project.root, project.home)}
        exe = project.home / ".local/bin/workmesh"
        command(project.root, [sys.executable, "-IBS", ROOT / "setup.py", "install"])
        pairs = {name: {kind: [] for kind in profiles} for name in ("commit", "merge_ff")}
        for index in range(count + 2):
            for name in ("before", "after") if index % 2 else ("after", "before"):
                root, home = profiles[name]
                with patch.dict(os.environ, {"HOME": str(home), "WORKMESH_HOME": str(home / "state")}):
                    branch = "feature" + str(index)
                    git(root, "switch", "-qc", branch)
                    put(root, "notes.md", f"fixture {index}\n")
                    git(root, "add", "--", "notes.md")
                    start = time.perf_counter_ns()
                    git(root, "commit", "-qm", "notes")
                    commit = sample(start)
                    git(root, "switch", "-q", "main")
                    start = time.perf_counter_ns()
                    git(root, "merge", "--ff-only", "-q", branch)
                    merge = sample(start)
                    if index >= 2:
                        pairs["commit"][name].append(commit)
                        pairs["merge_ff"][name].append(merge)
        assert git(before, "rev-parse", "HEAD^{tree}") == git(project.root, "rev-parse", "HEAD^{tree}")
        dbroot = project.root
        other = project.tree("catalogue")
        mobile = project.tree("mobile")
        put(other, "api.ts", "app.get('/api/product', handler); res.json({sku: 4})")
        put(mobile, "read.ts", "fetch('/api/product')")
        put(dbroot, "readme.md", "active")
        traces = {}
        sizes = []
        defs = {
            "session_start": ("codex", "SessionStart", ""),
            "prompt": ("claude", "UserPromptSubmit", ""),
            "edit_pre": ("codex", "PreToolUse", "common.ts"),
            "edit_post": ("codex", "PostToolUse", "common.ts"),
            "invocation": ("antigravity", "PreInvocation", ""),
        }
        for case, (client, name, path) in defs.items():
            inputs = event(dbroot, client, "bench-" + client, name, path)
            timings = []
            for i in range(hook_count + 1):
                if name == "PostToolUse":
                    put(dbroot, path, "export type Order = { id: string }\n// " + str(i))
                start = time.perf_counter_ns()
                result = command(dbroot, [exe, "hook", client], inputs)
                elapsed = sample(start)
                if i:
                    timings.append(elapsed)
                if name in ("PreToolUse", "PostToolUse") and i:
                    sizes.append(len(result.strip()) - 2)
            traces[case] = summary(timings)
        with closing(Store(Repo(dbroot))) as db:
            assert len(db.sessions()) == 3
            assert all(s["revision"] >= hook_count + 1 for s in db.sessions())
            assert db.cached("quick:" + db.repo.tid)
        for case, params in {
            "status_3_trees": ["status", "--quick"],
            "impact_docs": ["impact", "notes.md"],
            "impact_logic": ["impact", "common.ts"],
        }.items():
            timings = []
            for i in range(hook_count):
                start = time.perf_counter_ns()
                data = json.loads(command(dbroot, [exe, "--json", *params]))
                timings.append(sample(start))
                if case == "impact_docs":
                    assert data["indexed"] == 0
                if case == "status_3_trees":
                    assert len(data["trees"]) == 3
                    assert "api-consumer" in [a["code"] for a in data["alerts"]]
            traces[case] = summary(timings)
        outcomes = {}
        counter = project.tmp / "executions"
        exercise = [
            sys.executable,
            "-IBS",
            "-c",
            "import pathlib,sys; p=pathlib.Path(sys.argv[1]); p.write_text((p.read_text() if p.exists() else '')+'x')",
            str(counter),
        ]
        for mode, (root, home) in profiles.items():
            with patch.dict(os.environ, {"HOME": str(home), "WORKMESH_HOME": str(home / "state")}):
                counter.write_text("")
                for actor in ("one", "two"):
                    if mode == "before":
                        command(root, exercise)
                    else:
                        result = command(
                            root,
                            [
                                exe,
                                "--json",
                                "--session",
                                actor,
                                "verify",
                                "--tag",
                                "probe",
                                "--context",
                                "hermetic-v1",
                                "--share",
                                "--",
                                *exercise,
                            ],
                        )
                        assert json.loads(result)["outcome"] == (
                            "passed" if actor == "one" else "reused"
                        )
                outcomes[mode] = len(counter.read_text())
        result = {
            "date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "os": platform.system(),
            "cpu": platform.machine(),
            "python": platform.python_version(),
            "git": git(dbroot, "--version"),
            "git_runs": {op: {k: summary(v) for k, v in values.items()} for op, values in pairs.items()},
            "events": traces,
            "optional_executions": outcomes,
            "hot_edit_responses": len(sizes),
            "empty_hot_edit_responses": sizes.count(0),
            "warmups_git": 2,
            "warmups_hooks": 1,
        }
        command(dbroot, [sys.executable, "-IBS", ROOT / "setup.py", "uninstall"])
        assert not exe.exists()
        return result
    finally:
        project.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=40)
    parser.add_argument("--hooks", type=int, default=20)
    parser.add_argument("--output", type=Path)
    opts = parser.parse_args()
    result = measure(opts.rounds, opts.hooks)
    data = json.dumps(result, ensure_ascii=False, indent=2)
    if opts.output:
        opts.output.write_text(data + "\n")
    else:
        print(data)
