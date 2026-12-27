"""Independent comparison with a trusted local tsc binary. Never run the target project's code."""

import argparse
import json
import os
import re
import subprocess
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from support import Project, put

from workmesh.git import Repo
from workmesh.impact import impact
from workmesh.state import Store


def check(tsc):
    project = Project()
    project.setUp()
    try:
        root = project.root
        env = {"PATH": os.environ["PATH"], "HOME": str(project.home)}
        version = subprocess.check_output([tsc, "--version"], cwd=root, env=env, text=True).strip()
        config = {
            "compilerOptions": {
                "strict": True,
                "noEmit": True,
                "incremental": False,
                "types": [],
                "module": "esnext",
                "target": "es2022",
                "moduleResolution": "bundler",
                "paths": {"@shop/*": ["./modules/*"]},
                "skipLibCheck": True,
            }
        }
        put(root, "tsconfig.json", json.dumps(config))
        start = "export type Invoice = {total: number}\nexport const keep = true\n"
        source = put(root, "modules/price.ts", start)
        put(root, "modules/other.ts", "export type Line = {name: string}")
        put(root, "modules/index.ts", "export * from './price.js'; export * from './other.js'")
        put(
            root,
            "view/detail.ts",
            "import type {Invoice as Bill} from '@shop/index'; export let bill: Bill",
        )
        put(root, "view/grid.ts", "import {Invoice} from '../modules/price.js'; export let row: Invoice")
        put(root, "view/note.ts", "import {Line} from '@shop/index'; export let note: Line")
        put(root, "view/untouched.ts", "import {keep} from '@shop/price'; export const valid = keep")
        project.commit(root)

        def compile_view(expected):
            result = subprocess.run(
                [tsc, "--noEmit", "--pretty", "false", "-p", "."],
                cwd=root,
                env=env,
                timeout=30,
                capture_output=True,
                text=True,
                check=False,
            )
            matches = re.findall(r"(?m)^([^(\n]+)\(\d+,\d+\): error TS(\d+):", result.stdout)
            if bool(expected) != bool(result.returncode) or {p for p, _ in matches} != expected:
                raise AssertionError((result.stdout + result.stderr)[:800])
            return matches

        broken = {"view/detail.ts", "view/grid.ts"}
        with closing(Store(Repo(root))) as db:
            compile_view(set())
            source.write_text(start.replace("Invoice", "Receipt"))
            diagnostics = compile_view(broken)
            report = impact(db, ["modules/price.ts"], deep=True)
            hits = {h["files"][-1] for h in report["findings"] if h["code"] == "export-removed"}
            if hits != broken:
                raise AssertionError(("Different consumer sets", sorted(hits)))
            source.write_text(start)
            compile_view(set())
            if impact(db, ["modules/price.ts"], deep=True)["findings"]:
                raise AssertionError("Outdated warning after restoration")
        return {
            "compiler": version,
            "before": 0,
            "after": len(diagnostics),
            "codes": sorted({"TS" + code for _, code in diagnostics}),
            "workmesh": len(hits),
            "same_files": True,
            "negative_controls": 2,
            "restored": 0,
        }
    finally:
        project.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    if not args.compiler.is_absolute():
        parser.error("Pass an absolute path to a trusted tsc")
    print(json.dumps(check(args.compiler)))
