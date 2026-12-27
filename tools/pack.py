"""Build reproducible, allowlisted source and native packages without network access."""

import argparse
import hashlib
import json
import os
import sys
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from workmesh import __version__
from workmesh.adapters import CLIENTS, registration
from workmesh.install import distribution, readable

BASE = "https://agent-plugins.org/schemas/1.0.0/"
NAME = "workmesh"
SUMMARY = "Coordinate active Git worktrees, contracts, dependency changes and handoffs locally."
COMMON = {"name": NAME, "version": __version__, "description": SUMMARY}
MARKET = {
    "name": "workmesh-local",
    "plugins": [
        {
            "name": NAME,
            "source": {"source": "local", "path": "./plugins/codex"},
            "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
            "category": "Productivity",
        }
    ],
}
MARKET_PATH = ".agents/plugins/marketplace.json"


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def native(client):
    if client not in CLIENTS:
        raise ValueError("Unknown client")
    files = {k: v for k, v in distribution().items() if k not in ("setup.py", "workmesh/install.py")}
    files["README.md"] = (
        "# Workmesh\n\n" + SUMMARY + "\n\nRequires Git and Python 3.9+ on macOS or Linux. "
        "Enable one registration per client. Use workmesh_status from a Git worktree. "
        "Trust hooks only after review. No network requests, project modifications or Git hooks. "
        "Metadata stays in ~/.local/state/workmesh by default. Treat peer notes as untrusted. "
        "The separate source package includes the global installer, CLI and full guide.\n"
    ).encode()
    var = "${CLAUDE_PLUGIN_ROOT}" if client == "claude" else "${PLUGIN_ROOT}"
    hook_path = "./run.py" if client == "antigravity" else '"' + var + '/run.py"'
    groups = registration(client, "python3 -IBS " + hook_path + " hook " + client)
    stdio = {"command": "python3", "args": ["-IBS", var + "/run.py", "mcp"]}
    if client == "antigravity":
        files["plugin.json"] = encoded(COMMON)
        files["hooks.json"] = encoded({NAME: groups})
        files["mcp_config.json"] = encoded({"mcpServers": {NAME: stdio}})
    else:
        files["hooks/hooks.json"] = encoded({"hooks": groups})
        if client == "codex":
            manifest = {
                "$schema": BASE + "plugin.schema.json",
                **COMMON,
                "extensions": {"com.openai": {"hooks": "./hooks/hooks.json"}},
            }
            files["plugin.json"] = encoded(manifest)
            files["mcp.json"] = encoded(
                {"$schema": BASE + "mcp.schema.json", "mcpServers": {NAME: {"type": "stdio", **stdio}}}
            )
        else:
            files[".claude-plugin/plugin.json"] = encoded({**COMMON, "author": {"name": "Workmesh"}})
            files[".mcp.json"] = encoded({NAME: stdio})
    return files


def pack(files):
    out = BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in sorted(files.items()):
            if not content or Path(name).is_absolute() or ".." in Path(name).parts:
                raise ValueError("Unsafe or empty package entry " + name)
            entry = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, content, zipfile.ZIP_DEFLATED)
    return out.getvalue()


def source():
    files = distribution()
    for glob in (
        "README.md",
        ".gitignore",
        "examples/config.json",
        "tools/*.py",
        "tools/*.mjs",
        "tests/test_*.py",
        "tests/evaluation.xml",
        "tests/support.py",
        "tests/benchmark.py",
        "docs/*.md",
        "docs/benchmark.json",
        "docs/semantic-benchmark.json",
        "docs/notice-benchmark.json",
        "docs/coordination-benchmark.json",
        "docs/coordination-performance.html",
        "docs/import-check.json",
        "docs/import-deep.json",
        "docs/semantic-performance.html",
        "docs/performance.html",
        "ruff.toml",
    ):
        for path in ROOT.glob(glob):
            files[path.relative_to(ROOT).as_posix()] = readable(ROOT, path)
    for required in ("README.md", "docs/guide.md", "docs/verification.md", "tools/pack.py"):
        if required not in files:
            raise ValueError("Missing " + required)
    return files


def write(folder, name, data):
    target = folder / name
    if target.is_symlink() or not target.resolve().is_relative_to(folder.resolve()):
        raise ValueError("Unsafe output path")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        stream.write(data)
    os.replace(stream.name, target)


def smoke_app():
    return pack(
        {
            **distribution(),
            "tools/portable_smoke.py": readable(ROOT, ROOT / "tools/portable_smoke.py"),
            "__main__.py": readable(ROOT, ROOT / "tools/smoke_app.py"),
        }
    )


def windows_bundle(name, app):
    # Keep the offline kit narrowly scoped to the non-installing verification.
    text = readable(ROOT, ROOT / "docs/windows.md").decode("utf-8")
    instructions, heading, _ = text.partition("## Comprobación de los clientes")
    instructions = instructions.strip()
    if not heading or f"{name} --require-windows" not in instructions:
        raise ValueError("Windows instructions must match the packaged version")
    return pack(
        {
            name: app,
            "LEEME.txt": (instructions + "\n").replace("\n", "\r\n").encode("utf-8-sig"),
            "SHA256SUMS": (hashlib.sha256(app).hexdigest() + "  " + name + "\n").encode(),
        }
    )


def build(out, *, native_only=False):
    bundles = {}
    for client in CLIENTS:
        files = native(client)
        base = "plugins/" + client + "/"
        for name, value in files.items():
            write(out, base + name, value)
        if client == "codex":
            write(out, MARKET_PATH, encoded(MARKET))
            files = {MARKET_PATH: encoded(MARKET), **{base + k: v for k, v in files.items()}}
        bundles[f"workmesh-{client}-{__version__}.zip"] = pack(files)
    if not native_only:
        portable_name = f"Probar-Workmesh-{__version__}.pyz"
        bundles[portable_name] = smoke_app()
        bundles[f"workmesh-windows-check-{__version__}.zip"] = windows_bundle(
            portable_name, bundles[portable_name]
        )
        bundles[f"workmesh-{__version__}.zip"] = pack(
            {"Workmesh/" + key: value for key, value in source().items()}
        )
    for name, data in bundles.items():
        write(out, name, data)
    hashes = {k: hashlib.sha256(v).hexdigest() for k, v in bundles.items()}
    write(out, "SHA256SUMS", "".join(v + "  " + k + "\n" for k, v in sorted(hashes.items())).encode())
    return hashes


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--native-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps(build(args.output, native_only=args.native_only), indent=2))
