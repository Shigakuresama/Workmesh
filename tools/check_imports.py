"""Cross-check selected package entry points against the TypeScript AST at a clean HEAD."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
from semantic_benchmark import literal_imports

from workmesh.catalog import index_project
from workmesh.git import Repo
from workmesh.privacy import allowed_name
from workmesh.state import Store

# Official TypeScript 5.9.3, package/lib/typescript.js. Only the optional benchmark needs Node.
COMPILER = "3ae902c92cc44dace175c0e69e13a4b0899f6983c6121d76b9ab8dd5795e7675"


def reference(repo, names, folder, sdk):
    raw = sdk.read_bytes()
    if hashlib.sha256(raw).hexdigest() != COMPILER:
        raise ValueError("Expected the TypeScript 5.9.3 package's lib/typescript.js")
    compiler = folder / "typescript.cjs"
    compiler.write_bytes(raw)
    listing = repo.entries(repo.index_listing())
    files = [p for p, oid in listing.items() if oid and p.endswith((".ts", ".tsx"))]
    matches, complete = repo.matching_names(files, names, deadline=time.monotonic() + 10)
    if not complete:
        raise RuntimeError("Candidate search incomplete. Repeat under lower load.")
    candidates = sorted(matches)
    samples, size = {}, 0
    for i in range(0, len(candidates), 56):
        block = repo.blobs(repo.head, candidates[i : i + 56])
        size += sum(len(b) for b in block.values() if b)
        if size > 24 << 20:
            raise ValueError("Narrow the comparison to fewer modules")
        for path, data in block.items():
            if data is not None:
                samples[path] = (path.rsplit(".", 1)[1], data.decode("utf-8", "replace"))
    result = json.loads(
        subprocess.check_output(
            ["node", ROOT / "tools" / "import_oracle.mjs", compiler],
            cwd=folder,
            env={"PATH": os.environ["PATH"], "HOME": str(folder)},
            input=json.dumps({"samples": list(samples.values()), "names": names}).encode(),
            timeout=45,
        )
    )
    if len(result["matches"]) != len(samples):
        raise RuntimeError("Unexpected reference count")
    readings = {p: keys for p, keys in zip(samples, result["matches"]) if keys is not None}
    return result["version"], readings, len(candidates) - len(readings)


def check(options, folder):
    repo = Repo(options.project)
    targets = options.target
    if (
        not repo.head
        or len(targets) > 12
        or any(not allowed_name(p) or not re.fullmatch(r"[@\w./-]{1,128}", n) for p, n in targets)
    ):
        raise ValueError("Use a committed project and 1 to 12 visible module paths and package names")

    def stable():
        if repo.head != Repo(options.project).head or any(
            p.endswith((".ts", ".tsx", ".json")) for p in repo.dirty()
        ):
            raise RuntimeError("This check compares against HEAD. Use a checkout with unchanged inputs.")

    stable()
    version, files, skipped = reference(repo, [name for _, name in targets], folder, options.typescript)
    rows = []
    # The expanded query checks all targets against one graph. The normal query
    # keeps a cold cache per target so one lookup cannot inflate the next.
    expanded = None
    if options.deep:
        with patch.dict(os.environ, WORKMESH_HOME=str(folder / "deep")), closing(Store(repo)) as db:
            expanded = index_project(db, [module for module, _ in targets], deep=True)
    for i, (module, name) in enumerate(targets):
        wanted = {p for p, names in files.items() if name in names}
        literal = literal_imports(repo, name)
        if expanded is None:
            with (
                patch.dict(os.environ, WORKMESH_HOME=str(folder / f"state-{i}")),
                closing(Store(Repo(options.project))) as db,
            ):
                view = index_project(db, [module])
        else:
            view = expanded
        edges = {p for p, links in view["graph"].items() if module in links}
        if view["coverage"]["stale"]:
            raise RuntimeError("Inputs changed during indexing")
        rows.append(
            {
                "specifier": name,
                "literal": len(literal),
                "excluded": sum(not allowed_name(p) for p in literal),
                "text_only": len((literal & files.keys()) - wanted),
                "ast": len(wanted),
                "matched": len(edges & wanted),
                "not_selected": len(wanted - view["index"].keys()),
                "other_edges": len(edges - wanted),
                "indexed": view["indexed"],
            }
        )
    stable()
    return {
        "head": repo.head[:12],
        "typescript": version,
        "candidates": len(files),
        "unreadable": skipped,
        "targets": rows,
        **({"deep": True, "coverage": expanded["coverage"]} if expanded is not None else {}),
    }


if __name__ == "__main__":
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--project", type=Path, required=True)
    arg.add_argument("--typescript", type=Path, required=True)
    arg.add_argument(
        "--target", nargs=2, metavar=("MODULE", "SPECIFIER"), action="append", required=True
    )
    arg.add_argument(
        "--deep", action="store_true", help="Compare all entry points against one expanded graph"
    )
    arg.add_argument("--output", type=Path)
    opts = arg.parse_args()
    with tempfile.TemporaryDirectory(prefix="workmesh-oracle-") as temporary:
        data = check(opts, Path(temporary).resolve())
    encoded = json.dumps(data, indent=2) + "\n"
    if opts.output:
        opts.output.write_text(encoded, encoding="utf-8")
    print(encoded, end="")
