"""Measure real index passes in disposable ledgers. With --pilot, only the fixture is written."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "19d31d80be5e1c90f7414b2fad8dc98c773ea55660fd2c7d14d48a006fd22c14"
FIXTURE_TARGET = "lib/model.ts"
POSITIVES = {"lib/public.ts", "app/a.ts", "app/b.ts", "zzz/use.ts", "zzz/load.ts", "zzz/view.tsx"}
CONTROLS = {"zzz/unrelated.ts", "lib/other.ts", "zzz/note.ts", "zzz/remote.ts"}
ROUTER = re.compile(rb"""\b\w*[rR]outer\s*\.\s*(?:get|post|put|patch|delete)\s*\(\s*['"\x60]/""")
API = re.compile(rb"""\w+(?:<[^>\n]*>)?\(\s*['"\x60](?:\$\{\w+\})?/api/""")


def fixture(folder):
    def git(*args):
        subprocess.run(
            ["git", "-C", folder, *args],
            check=True,
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(folder.parent),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
            },
        )

    folder.mkdir()
    git("init", "-q", "-b", "main")
    files = {
        "tsconfig.json": '{"compilerOptions":{"paths":{"@sales/*":["./lib/*"]}}}',
        FIXTURE_TARGET: "export interface Invoice { fee: number }",
        "lib/public.ts": "export {Invoice as Receipt} from './model.js'",
        "lib/other.ts": "export interface Invoice { value: string }",
        "app/a.ts": "import {Invoice} from '../lib/model'",
        "app/b.ts": "import type { Invoice } from '@sales/model'",
        "app/c.ts": "import {Receipt} from '../lib/public.js'",
        "app/c.test.ts": "import './c'",
        "zzz/use.ts": "import type { Invoice } from '../lib/model.js'",
        "zzz/load.ts": "const item = import('@sales/model')",
        "zzz/view.tsx": "import {Invoice as Sale} from '@sales/model'",
        "zzz/unrelated.ts": "import type { Invoice } from '@sales/other'",
        "zzz/note.ts": "// import {Invoice} from '@sales/model'",
        "zzz/remote.ts": "import {Invoice} from 'another-package/model'",
    }
    files.update({f"middle/n{i:04}.ts": f"export const Entry{i}=42" for i in range(1800)})
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text + "\n", encoding="utf-8")
    git("add", "--", ".")
    git("-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", "commit", "-qm", "initial")


def literal_imports(repo, spec):
    """Independent lexical check at HEAD. A textual reference may include a comment."""
    pattern = r"""(from[[:space:]]+|import[[:space:]]*\()["']""" + re.escape(spec) + r"""["']"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
    proc = subprocess.run(
        [
            "git",
            "--no-optional-locks",
            "-C",
            repo.root,
            "grep",
            "-lzE",
            "--no-textconv",
            "-e",
            pattern,
            repo.head,
            "--",
            "*.ts",
            "*.tsx",
        ],
        capture_output=True,
        timeout=20,
        check=False,
        env=env,
    )
    if proc.returncode not in (0, 1):
        proc.check_returncode()
    return {os.fsdecode(name).split(":", 1)[1] for name in proc.stdout.split(b"\0") if name}


def pilot_oracle(repo, spec):
    from workmesh.signals import TEST_PATH

    # Presence of a URL alone does not prove a network request.
    known = literal_imports(repo, spec)
    routers, web = {}, set()
    names = [
        p
        for p in repo.tracked()
        if p.endswith((".ts", ".tsx"))
        and not p.endswith(".d.ts")
        and not TEST_PATH.search(p)
        and p.startswith(("web/", "backend/"))
    ]
    for start in range(0, len(names), 56):
        for path, data in repo.blobs(repo.head, names[start : start + 56]).items():
            if not data:
                continue
            if path.startswith("backend/") and (count := len(ROUTER.findall(data))):
                routers[path] = count
            if path.startswith("web/") and "/app/api/" not in path and API.search(data):
                web.add(path)
    return known, web, routers


def worker(args):
    # This interpreter imports only this distribution or the pinned source release.
    root, checkout, target, mode, runs, spec, controls = args
    sys.path.insert(0, root)
    from workmesh import __version__
    from workmesh.git import Repo
    from workmesh.impact import index_project
    from workmesh.state import Store

    repo = Repo(checkout)
    stats = []
    indexes = []
    direct = set()
    for i in range(1 if mode == "fast" else int(runs) + 1):
        start = time.perf_counter()
        with closing(Store(repo)) as db:
            view = index_project(db, [target], **({"deep": True} if mode == "deep" else {}))
        stats.append(round(1000 * (time.perf_counter() - start), 2))
        indexes.append(view["indexed"])
        if i == 0:
            direct = {name for name, links in view["graph"].items() if target in links}
            cold = view["index"]
            cold_graph = view["graph"]
            first = view.get("coverage")
    result = {
        "version": __version__,
        "cold_ms": stats[0],
        "first_indexed": indexes[0],
        "warm_ms": stats[1:],
        "warm_median_ms": round(statistics.median(stats[1:]), 2) if len(stats) > 1 else None,
        "final_indexed": indexes[-1],
        "first_coverage": first,
        "final_coverage": view.get("coverage"),
        "partial": view["partial"],
    }
    if spec:
        known, web, routers = pilot_oracle(repo, spec)
        result.update(
            head=repo.head[:12],
            literal_imports=len(known),
            matched=len(known & direct),
            unmatched=len(known - direct),
            other_edges=len(direct - known),
            router_literals=sum(routers.values()),
            router_patterns=sum(len(cold.get(p, {}).get("routes", ())) for p in routers),
            web_candidates=len(web),
            web_with_call=sum(bool(cold.get(p, {}).get("calls")) for p in web),
        )
        # Controls do not influence indexing or candidate prioritization.
        result["holdouts"] = []
        for module, name in json.loads(controls):
            imported = literal_imports(repo, name)
            edges = {p for p, targets in cold_graph.items() if module in targets}
            result["holdouts"].append(
                {
                    "specifier": name,
                    "literal_imports": len(imported),
                    "matched": len(edges & imported),
                    "other_edges": len(edges - imported),
                }
            )
        if repo.head != Repo(checkout).head:
            raise RuntimeError("Ref changed during benchmark")
    else:
        result.update(
            literal_imports=len(POSITIVES),
            matched=len(POSITIVES & direct),
            controls=len(CONTROLS),
            false_positives=len(CONTROLS & direct),
            other_edges=len(direct - POSITIVES),
        )
        if mode in {"fast", "deep"} and (direct != POSITIVES or direct & CONTROLS):
            raise AssertionError("The selective query failed a controlled reference")
        if mode == "deep":
            (Path(checkout) / "app/a.ts").write_text("import '../lib/other'\n", encoding="utf-8")
            start = time.perf_counter()
            with closing(Store(repo)) as db:
                edited = index_project(db, [target], deep=True)
            if target in edited["graph"].get("app/a.ts", ()):
                raise AssertionError("Stale edge after a single edit")
            result.update(
                one_edit_ms=round(1000 * (time.perf_counter() - start), 2),
                one_edit_parsed=edited["coverage"]["parsed"],
            )
    return result


def benchmark(options):
    with tempfile.TemporaryDirectory(prefix="workmesh-metrics-") as directory:
        tmp = Path(directory).resolve()
        roots = {"fast": ROOT, "deep": ROOT}
        if options.baseline:
            if hashlib.sha256(options.baseline.read_bytes()).hexdigest() != RELEASE:
                raise ValueError("The local 1.0.0 source archive did not match its pinned checksum")
            with zipfile.ZipFile(options.baseline) as package:
                package.extractall(tmp / "reference")
            roots = {"before": tmp / "reference" / "Workmesh", **roots}
        fixture(tmp / "sources")
        cases = {"fixture": (tmp / "sources", FIXTURE_TARGET, "")}
        if options.pilot:
            if not (
                options.module
                and options.specifier
                and re.fullmatch(r"[@\w./-]{1,128}", options.specifier)
            ):
                raise ValueError("Use --module and --specifier with the pilot")
            if len(options.control) > 12 or any(
                not re.fullmatch(r"[@\w./-]{1,128}", name) for _, name in options.control
            ):
                raise ValueError("Supply at most twelve module paths and literal package names")
            cases["pilot"] = (options.pilot.resolve(), options.module, options.specifier)
        data = {
            "platform": platform.system() + " " + platform.machine(),
            "python": platform.python_version(),
            "git": subprocess.check_output(["git", "--version"], text=True).strip(),
            "warm_runs": options.runs,
        }
        for case, (checkout, target, spec) in cases.items():
            data[case] = {}
            for mode, root in roots.items():
                env = {**os.environ, "WORKMESH_HOME": str(tmp / f"ledger-{case}-{mode}")}
                args = [
                    sys.executable,
                    "-IBS",
                    Path(__file__).resolve(),
                    "--worker",
                    root,
                    checkout,
                    target,
                    mode,
                    str(options.runs),
                    spec,
                    json.dumps(options.control if spec else []),
                ]
                payload = subprocess.check_output(args, cwd=tmp, env=env, timeout=190)
                data[case][mode] = json.loads(payload)
                print(
                    case, mode, "indexed", data[case][mode]["first_indexed"], file=sys.stderr, flush=True
                )
        if options.pilot and len({row["head"] for row in data["pilot"].values()}) != 1:
            raise RuntimeError("Pilot moved between runs")
        return data


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--worker":
        print(json.dumps(worker(sys.argv[2:])))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--baseline", type=Path)
        parser.add_argument("--pilot", type=Path)
        parser.add_argument("--module")
        parser.add_argument("--specifier")
        parser.add_argument(
            "--control",
            nargs=2,
            action="append",
            default=[],
            metavar=("MODULE", "SPECIFIER"),
            help="Score an additional package in the same graph, without adding it to the search seeds",
        )
        parser.add_argument("--runs", type=int, choices=range(1, 21), default=5)
        parser.add_argument("--output", type=Path)
        opts = parser.parse_args()
        encoded = json.dumps(benchmark(opts), indent=2, ensure_ascii=False) + "\n"
        if opts.output:
            opts.output.write_text(encoded, encoding="utf-8")
        else:
            print(encoded, end="")
