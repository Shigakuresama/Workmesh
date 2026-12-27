"""Run local, prompt-free client checks. A disposable HOME never gets login credentials."""

import argparse
import json
import os
import selectors
import shutil
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BASE), str(BASE / "tools")]
from client_probe import app_server

from workmesh.git import Repo
from workmesh.state import Store


def acp(binary, cwd):
    with subprocess.Popen(
        [binary, "acp", "--disable-telemetry"],
        cwd=cwd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    ) as cli:
        try:
            result = {}
            with selectors.DefaultSelector() as sel:
                sel.register(cli.stdout, selectors.EVENT_READ)
                for i, (method, params) in enumerate(
                    [
                        (
                            "initialize",
                            {
                                "protocolVersion": 1,
                                "clientCapabilities": {},
                                "clientInfo": {"name": "workmesh-probe", "version": "1"},
                            },
                        ),
                        ("session/new", {"cwd": str(cwd), "mcpServers": []}),
                    ],
                    1,
                ):
                    cli.stdin.write(
                        json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
                        + "\n"
                    )
                    cli.stdin.flush()
                    if not sel.select(12):
                        result[method] = "timeout"
                        break
                    line = cli.stdout.readline()
                    if not line:
                        result[method] = "closed"
                        break
                    msg = json.loads(line)
                    result[method] = msg["error"]["code"] if "error" in msg else "ok"
                    if "error" in msg:
                        break
            return result
        finally:
            cli.stdin.close()
            try:
                cli.wait(timeout=3)
            except subprocess.TimeoutExpired:
                cli.terminate()
                cli.wait(timeout=5)


def probe(claude, codex, agy, *, acp_check=False):
    def run(command, payload=""):
        return subprocess.run(
            command, input=payload, text=True, cwd=repo, check=True, capture_output=True, timeout=25
        ).stdout

    def startup(extra):
        request = {
            "type": "control_request",
            "request_id": "setup",
            "request": {"subtype": "initialize"},
        }
        messages = json.dumps(request) + "\n"
        if extra:
            messages += (
                json.dumps(
                    {
                        "type": "control_request",
                        "request_id": "tools",
                        "request": {"subtype": "mcp_status"},
                    }
                )
                + "\n"
            )
        out = run(
            [
                claude,
                "-p",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--verbose",
                "--no-session-persistence",
                *extra,
            ],
            messages,
        )
        responses = [json.loads(row) for row in out.splitlines()]
        start = any(
            r.get("subtype") == "hook_response" and "Workmesh" in r.get("output", "") for r in responses
        )
        with closing(Store(Repo(repo))) as db:
            ends = sum(
                r["client"] == "claude" and r["phase"] == "ended" and r["revision"] >= 2
                for r in db.sessions()
            )
        servers = [
            srv
            for msg in responses
            if msg.get("type") == "control_response"
            for srv in msg["response"].get("response", {}).get("mcpServers", [])
            if "workmesh" in srv.get("name", "")
        ]
        return {
            "started": start,
            "closed": ends,
            "connected_tools": sum(
                len(s.get("tools", [])) for s in servers if s["status"] == "connected"
            ),
        }

    def discover(native=False):
        data = app_server(codex, repo, check_plugin=native)
        return {k: data[k] for k in ("workmesh", "errors", "skill", "servers")}

    dist = BASE / "dist"
    with tempfile.TemporaryDirectory(prefix="workmesh-client-") as tmp:
        home = Path(tmp).resolve()
        repo = home / "repo"
        repo.mkdir()
        env = {
            "HOME": str(home),
            "TERM": "dumb",
            "LANG": "en_US.UTF-8",
            "PATH": os.environ["PATH"],
            "CLAUDE_CONFIG_DIR": str(home / ".claude"),
            "CODEX_HOME": str(home / ".codex"),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "WORKMESH_HOME": str(home / "state"),
            "CI": "true",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_TELEMETRY": "1",
            "ANTHROPIC_BASE_URL": "http://127.0.0.1:1",
        }
        with patch.dict(os.environ, env, clear=True):
            run(["git", "init", "-q", "-b", "main"])
            setup = [sys.executable, "-IBS", BASE / "setup.py"]
            run([*setup, "install"])
            results = {}
            if claude:
                valid = json.loads(
                    run([claude, "plugin", "validate", "--strict", "--json", dist / "plugins/claude"])
                )
                results["claude"] = {"strict": valid["success"], "user": startup([])}
            if agy:
                valid = json.loads(
                    run([agy, "plugin", "validate", dist / "plugins/antigravity", "--strict", "--json"])
                )
                results["antigravity"] = {"strict": True, "components": valid["components"]}
                if acp_check:
                    results["antigravity"]["acp"] = acp(agy, repo)
            if codex:
                results["codex"] = {"user": discover()}
            run([*setup, "uninstall"])
            if agy:
                run([agy, "plugin", "install", dist / "plugins/antigravity"])
                results["antigravity"]["installed"] = "workmesh" in run(
                    [agy, "plugin", "list", "--json"]
                )
                run([agy, "plugin", "uninstall", "workmesh"])
                results["antigravity"]["removed"] = "workmesh" not in run(
                    [agy, "plugin", "list", "--json"]
                )
            if codex:
                run([codex, "plugin", "marketplace", "add", dist])
                plugin = "workmesh@workmesh-local"
                run([codex, "plugin", "add", plugin, "--json"])
                results["codex"]["native"] = discover(True)
                run([codex, "plugin", "remove", plugin])
            if claude:
                results["claude"]["native"] = startup(
                    ["--plugin-dir", str(dist / "plugins/claude"), "--setting-sources", "project"]
                )
            return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--claude", default=shutil.which("claude"))
    parser.add_argument("--acp", action="store_true")
    options = parser.parse_args()
    print(
        json.dumps(
            probe(options.claude, shutil.which("codex"), shutil.which("agy"), acp_check=options.acp),
            indent=2,
        )
    )
