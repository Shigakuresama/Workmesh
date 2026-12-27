"""Offline user-notice probe. Runs Claude Code's real startup protocol in a disposable HOME."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def probe(claude):
    with tempfile.TemporaryDirectory(prefix="workmesh-notices-") as folder:
        home = Path(folder).resolve()
        repo = home / "checkout"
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

        def run(cmd, data=""):
            return subprocess.run(
                cmd,
                input=data,
                check=True,
                cwd=repo,
                text=True,
                env=env,
                capture_output=True,
                timeout=25,
            ).stdout

        run(["git", "init", "-q", "-b", "main"])
        run([sys.executable, "-IBS", ROOT / "setup.py", "install", "--clients", "claude"])
        launcher = home / ".local/bin/workmesh"
        identity = str(uuid.uuid4())
        first = json.loads(
            run(
                [
                    launcher,
                    "--json",
                    "--client",
                    "claude",
                    "--session",
                    identity,
                    "plan",
                    "Mobile",
                    "--use",
                    "invoice=v1",
                ]
            )
        )
        second = json.loads(
            run(
                [
                    launcher,
                    "--json",
                    "--client",
                    "claude",
                    "--session",
                    str(uuid.uuid4()),
                    "plan",
                    "API",
                    "--provide",
                    "invoice=v2",
                ]
            )
        )
        assert first["id"] != second["id"]
        request = {"type": "control_request", "request_id": "init", "request": {"subtype": "initialize"}}
        stream = run(
            [
                claude,
                "-p",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--verbose",
                "--no-session-persistence",
                "--session-id",
                identity,
            ],
            json.dumps(request) + "\n",
        )
        events = [json.loads(line) for line in stream.splitlines()]
        replies = [
            json.loads(e["output"])
            for e in events
            if e.get("subtype") == "hook_response"
            and e.get("hook_event") == "SessionStart"
            and e.get("outcome") == "success"
        ]
        assert len(replies) == 1
        payload = replies[0]
        notice = payload["systemMessage"]
        context = payload["hookSpecificOutput"]["additionalContext"]
        assert "contrato" in notice and "contract-mismatch" in context
        assert "workmesh_discuss" in context and first["id"] in context
        assert all(s["id"][:6] in notice for s in [first, second])
        assert "permissionDecision" not in json.dumps(payload)
        separate = any(e.get("subtype") != "hook_response" and notice in str(e) for e in events)
        return {
            "version": run([launcher, "--version"]).strip(),
            "session_start": True,
            "system_message": notice,
            "combined_with_guidance": True,
            "separate_user_event": separate,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--claude", required=True)
    print(json.dumps(probe(parser.parse_args().claude), ensure_ascii=False, indent=2))
