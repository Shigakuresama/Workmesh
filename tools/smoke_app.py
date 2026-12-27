"""Entry point of the self-contained Workmesh verification archive."""

import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def main():
    with tempfile.TemporaryDirectory(prefix="Workmesh package ") as folder:
        root = Path(folder).resolve()
        with zipfile.ZipFile(sys.argv[0]) as archive:
            for name in archive.namelist():
                if name == "__main__.py":
                    continue
                if name not in (
                    "run.py",
                    "setup.py",
                    "tools/portable_smoke.py",
                    "skills/workmesh/SKILL.md",
                ) and not re.fullmatch(r"workmesh/[a-z_]+\.py", name):
                    raise ValueError("Unexpected packet entry")
                target = root / name
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with target.open("xb") as out:
                    out.write(archive.read(name))
        # Keep the control process outside the test, including on Windows.
        result = subprocess.run(
            [sys.executable, "-IBS", root / "tools/portable_smoke.py", *sys.argv[1:]],
            cwd=root,
            check=False,
            capture_output=True,
            input=sys.stdin.buffer.read(2049) if "--incoming" in sys.argv else b"",
        )
    sys.stdout.buffer.write(result.stdout)
    sys.stderr.buffer.write(result.stderr)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
