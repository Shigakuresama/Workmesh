"""Probe configuration discovery only. Never submit a prompt or change trust settings."""

from __future__ import annotations

import argparse
import json
import shutil
import signal
import subprocess
from pathlib import Path


def app_server(binary, root, *, check_plugin=False):
    process = subprocess.Popen(
        [binary, "app-server"],
        cwd=root,
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )

    def request(method, params, ident=None):
        msg = {"method": method, "params": params}
        if ident is not None:
            msg["id"] = ident
        process.stdin.write(json.dumps(msg) + "\n")
        process.stdin.flush()
        if ident is None:
            return
        while True:
            line = process.stdout.readline()
            if not line:
                raise RuntimeError("Codex stopped before responding")
            response = json.loads(line)
            if response.get("id") == ident:
                if "error" in response:
                    raise RuntimeError(f"{method}: RPC {response['error']['code']}")
                return response["result"]

    def timeout(*_):
        raise TimeoutError("client probe timed out")

    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(40)
    try:
        request(
            "initialize",
            {
                "clientInfo": {"name": "workmesh_check", "version": "1.0.0"},
                "capabilities": {"experimentalApi": True},
            },
            1,
        )
        request("initialized", {})
        configured = request("hooks/list", {"cwds": [str(root)]}, 2)
        skills = request("skills/list", {"cwds": [str(root)], "forceReload": True}, 3)
        servers = []
        if check_plugin:
            mcp = request("mcpServerStatus/list", {"detail": "full", "serverName": "workmesh"}, 4)
            servers = [
                {
                    "name": r.get("name"),
                    "tools": sorted(r.get("tools", {})),
                    "error": r.get("toolsError"),
                }
                for r in mcp.get("data", [])
                if r.get("name") == "workmesh"
            ]
        entries = configured.get("data", [])
        hooks = [h for entry in entries for h in entry.get("hooks", [])]
        ours = [h for h in hooks if "workmesh" in json.dumps(h).lower()]
        existing = [h for h in hooks if h not in ours]
        skill = [
            s
            for entry in skills.get("data", [])
            for s in entry.get("skills", [])
            if str(s.get("name", "")).split(":")[-1] == "workmesh"
            or "/skills/workmesh/" in s.get("path", "")
        ]
        return {
            "existing": len(existing),
            "existing_trust": {
                str(key): sum(h.get("trustStatus") == key for h in existing)
                for key in {h.get("trustStatus") for h in existing}
            },
            "existing_enabled": sum(bool(h.get("enabled")) for h in existing),
            "source_entries": len(entries),
            "servers": servers,
            "schema": sorted(hooks[0].keys()) if hooks else [],
            "workmesh": [{k: h.get(k) for k in ("eventName", "enabled", "trustStatus")} for h in ours],
            "skill": [{"enabled": s.get("enabled"), "scope": s.get("scope")} for s in skill],
            "errors": sum(len(e.get("errors", [])) for e in entries),
        }
    finally:
        signal.alarm(0)
        process.stdin.close()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=3)
        process.stdout.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    options = parser.parse_args()
    print(json.dumps(app_server(shutil.which("codex"), options.root.resolve()), indent=2))
