"""Self-contained offline test using a disposable profile, independent clones and real Git.

No test command is read from a packet or a checkout. All artifacts except the
short JSON report disappear when the temporary directory closes.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NATIVE = os.name == "nt"
PY = [sys.executable, "-IBS"]
CLIENTS = ("codex", "claude", "antigravity")


def require(ok, test):
    if not ok:
        raise ProbeError(test)


class ProbeError(RuntimeError):
    """Only constant, non-personal step labels leave the probe."""


def run(area, incoming=None, export=False):
    home = area / "Perfil de ensayo"
    home.mkdir(mode=0o700)
    root = area / "Código con espacios"
    root.mkdir()
    peer = area / "Segundo árbol"
    clone = area / "Clon aislado"
    state = home / "Workmesh privado"
    env = {
        k: os.environ[k]
        for k in (
            "PATH",
            "LANG",
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "PATHEXT",
            "SYSTEMDRIVE",
            "PROCESSOR_ARCHITECTURE",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
        )
        if k in os.environ
    }
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        APPDATA=str(home / "AppData/Roaming"),
        LOCALAPPDATA=str(home / "AppData/Local"),
        TMPDIR=str(area),
        TEMP=str(area),
        TMP=str(area),
        WORKMESH_HOME=str(state),
        WORKMESH_T3_ORIGIN="0",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_ALLOW_PROTOCOL="file",
        GIT_AUTHOR_NAME="Fixture",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="Fixture",
        GIT_COMMITTER_EMAIL="test@example.invalid",
        GIT_AUTHOR_DATE="2025-01-01T00:00:00+00:00",
        GIT_COMMITTER_DATE="2025-01-01T00:00:00+00:00",
    )
    if NATIVE:
        sys.path.insert(0, str(ROOT))
        from workmesh.windows import elevated, executable, private, system_cmd

        require(not elevated(), "Use a standard Windows terminal without elevation")

        exe = executable("git.exe", env["PATH"])
    else:
        exe = shutil.which("git")
    require(exe, "git unavailable")

    def execute(cwd, args, data=b"", code=0, overrides=None, *, step="process"):
        try:
            p = subprocess.run(
                args,
                cwd=cwd,
                env={**env, **(overrides or {})},
                input=data,
                check=False,
                capture_output=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired as exc:
            raise ProbeError(f"Timeout during {step}") from exc
        if p.returncode != code:
            raise ProbeError(f"Unexpected exit {p.returncode} during {step}")
        return p.stdout

    def git(cwd, *args):
        return execute(cwd, [exe, *args], step="Git " + args[0]).decode("utf-8").strip()

    # The same initial commit can be recreated on the other OS without transferring files.
    git(root, "init", "-q", "--object-format=sha1", "-b", "main")
    git(root, "config", "core.autocrlf", "false")
    for name, raw in {
        "contract note.md": b"# Current\ninvoice.send=manual\n",
        "draft.py": b"def create(): return 0\n",
        "ui.ts": b"export const view=1\n",
    }.items():
        (root / name).write_bytes(raw)
        git(root, "add", "--", name)
    git(root, "commit", "-qm", "Workmesh fixture")
    git(root, "worktree", "add", "-qb", "feature", str(peer))
    git(root, "clone", "-q", "--no-local", str(root), str(clone))

    def setup(*args):
        return json.loads(execute(area, [*PY, ROOT / "setup.py", *args], step="profile " + args[0]))

    # Confirm an isolated home in the *child* before permitting any installer write.
    actual = execute(
        area,
        [
            *PY,
            "-c",
            "from pathlib import Path; import sys; sys.stdout.buffer.write(str(Path.home().resolve()).encode())",
        ],
    )
    require(Path(actual.decode()) == home.resolve(), "Profile isolation unavailable")
    paths = [
        home / loc for loc in (".codex/hooks.json", ".claude/settings.json", ".gemini/config/hooks.json")
    ]
    for p in paths:
        p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if NATIVE:
            # The Codex sandbox grants its own group this inherited access to a real profile.
            icacls = Path(system_cmd()).with_name("icacls.exe")
            readable = "*S-1-5-32-545:(OI)(CI)(RX)"
            execute(area, [icacls, p.parent, "/grant", readable], step="shared read access")
        p.write_bytes(b"{ }\n")
    before = [p.read_bytes() for p in paths]
    account = home / "AppData/Local/Segunda cuenta"
    account.mkdir(parents=True)
    # T3 gives Antigravity a profile of its own. On Windows it copies the MCP settings.
    shared = home / ".gemini/config"
    profile = home / ".t3/userdata/providers/antigravity" / ("a" * 64) / "config"
    profile.mkdir(parents=True)
    (shared / "mcp_config.json").write_bytes(b"")
    if NATIVE:
        (profile / "mcp_config.json").write_bytes(b"")
        entries = {"entries": [{"path": str(shared / "skills")}]}
        (profile / "skills.json").write_text(json.dumps(entries), encoding="utf-8")
    else:
        (profile / "mcp_config.json").symlink_to(shared / "mcp_config.json")
    receipt = setup("install", "--claude-profile", str(account), "--linked-antigravity")
    require("hook" in (account / "settings.json").read_text(encoding="utf-8"), "Second Claude account")
    linked = json.loads((profile / "hooks.json").read_bytes())
    require(linked == json.loads(paths[2].read_bytes()), "Linked Antigravity profile")
    launcher = Path(receipt["launcher"])
    require(launcher.is_relative_to(home) and setup("status")["intact"], "Isolated installation")
    binary = [*PY, launcher] if NATIVE else [launcher]
    require(setup("update")["writes"] == 0, "Update must be idempotent")

    def cli(cwd, *args, raw=b"", code=0):
        return json.loads(
            execute(cwd, [*binary, "--json", *args], data=raw, code=code, step="CLI " + args[0])
        )

    checked_shells = []

    def event(cwd, client, sid, event_name):
        payload = {"cwd": str(cwd)}
        if client == "antigravity":
            payload.update(hookEventName=event_name, conversationId=sid, invocationNum=0)
        else:
            payload.update(hook_event_name=event_name, session_id=sid)
        # Only commands just generated inside this disposable profile are run.
        raw = json.dumps(payload).encode()
        cfg = json.loads(paths[CLIENTS.index(client)].read_bytes())
        if client == "antigravity":
            handler = cfg["workmesh"][event_name][0]
        else:
            handler = cfg["hooks"][event_name][0]["hooks"][0]
        command = handler.get("commandWindows", handler["command"])
        if not NATIVE:
            argv = shlex.split(command)
            require(argv == [str(launcher), "hook", client], "Registered POSIX command")
        elif client == "claude":
            argv = [command, *handler["args"]]
            require(
                argv == [sys.executable, "-IBS", str(launcher), "hook", client], "Registered exec form"
            )
        else:
            cmd = system_cmd()
            require(str(launcher) in command and sys.executable in command, "Registered shell form")
            # Supply raw Windows strings to reproduce both cmd.exe quoting forms.
            argv = f'"{cmd}" /d /s /c "{command}"'
            if event_name == "SessionStart":
                extra = [("cmd /C", f'"{cmd}" /d /c {command}')]
                if client == "codex":
                    ps = Path(cmd).parent / "WindowsPowerShell/v1.0/powershell.exe"
                    if ps.is_file():
                        extra.append(
                            ("PowerShell", [ps, "-NoProfile", "-NonInteractive", "-Command", command])
                        )
                for i, (label, args) in enumerate(extra):
                    probe = json.dumps(
                        {**payload, "session_id": f"shell{i}", "conversationId": f"shell{i}"}
                    ).encode()
                    data = json.loads(execute(cwd, args, probe, step=client + " " + label))
                    require("Workmesh" in str(data), "Shell readback")
                    checked_shells.append(client + " " + label)
        return json.loads(execute(cwd, argv, raw, step=client + " " + event_name))

    version = execute(root, [*binary, "--version"]).decode().strip()
    require(version == receipt["version"], "Launcher version")
    doc = cli(root, "doctor")
    require(doc["database"] == "ok" and doc["tree_count"] == 2, "Git worktrees and SQLite")
    if NATIVE:
        private(state)
        private(Path(doc["state_directory"]))
        private(Path(doc["state_directory"]) / "ledger.db")
    hook_results = []
    for i, client in enumerate(CLIENTS):
        content = event(root, client, f"session{i}", "SessionStart")
        require(
            "Workmesh" in str(content) and "permissionDecision" not in str(content), f"Hook {client}"
        )
        hook_results.append(client)
    state_file = area / "blocked"
    state_file.write_text("fixture", encoding="utf-8")
    payload = json.dumps(
        {"cwd": str(root), "hook_event_name": "SessionStart", "session_id": "failed"}
    ).encode()
    require(
        json.loads(
            execute(
                root, [*binary, "hook", "codex"], payload, overrides={"WORKMESH_HOME": str(state_file)}
            )
        )
        == {},
        "Fail-open",
    )
    packet = cli(root, "relay", "offer", "contract note.md", "invoice.send", "--ttl", "86400")
    encoded = json.dumps(packet).encode()
    require(b"manual" not in encoded, "No value in relay")
    require(
        cli(clone, "relay", "check", raw=encoded)["status"] == "match", "Independent clone reference"
    )
    require(cli(clone, "doctor")["scope"]["ledger"] != doc["scope"]["ledger"], "Separate clone")
    if incoming is not None:
        require(cli(clone, "relay", "check", raw=incoming)["status"] == "match", "Cross-system relay")
    (clone / "contract note.md").write_bytes(b"# Retired\ninvoice.send=manual\n")
    require(
        cli(clone, "relay", "check", raw=encoded, code=3)["status"] == "uncommitted", "Revalidate source"
    )
    (root / "ui.ts").write_bytes(b"export const view=2\n")
    (peer / "draft.py").write_bytes(b"def create(): return 1\n")
    git(peer, "add", "--", "draft.py")
    (peer / "draft.py").write_bytes(b"def create(): return 2\n")
    before_git = [git(folder, "status", "--porcelain") for folder in (root, peer)]
    boxes = [root, root, peer, peer]

    def plan(i):
        flag = "--provide" if i == 0 else "--use"
        value = "v2" if i == 0 else "v1"
        return cli(
            boxes[i],
            "--client",
            CLIENTS[i] if i < 3 else "codex",
            "--session",
            f"session{i}",
            "plan",
            "Comprobar factura",
            "ui.ts" if i < 2 else "draft.py",
            flag,
            "invoice=" + value,
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        plans = list(pool.map(plan, range(4)))
        actors = [reply["id"] for reply in plans]
        require(len(set(actors)) == 4, "Distinct sessions")

        def command(i, *args):
            return cli(boxes[i], "--actor", actors[i], *args)

        view = command(0, "status", "--deep")
        case = next(x["case"] for x in view["alerts"] if x["code"] == "contract-mismatch")
        require(any(x["code"] == "same-file" for x in view["alerts"]), "Shared directory")
        require(
            any(n["kind"] == "index" and "draft.py" in n["files"] for n in view["work"]), "Staged layer"
        )
        require(
            any(n["kind"] == "local" and "draft.py" in n["files"] for n in view["work"]),
            "Unstaged layer",
        )
        notice = event(root, "codex", "session0", "UserPromptSubmit")
        # A session that already received the box hears nothing else about it.
        require(
            ("systemMessage" in notice or "question" in plans[0])
            and "permissionDecision" not in str(notice),
            "Advisory notification",
        )
        claims = list(pool.map(lambda i: command(i, "discuss", case), range(4)))
    steps = [c["next"] for c in claims]
    require(steps.count("ask") == 1 and steps.count("pending") == 3, "Single question")
    holder = steps.index("ask")
    other = (holder + 1) % 4
    require(
        command(holder, "discuss", case, "--answer", "Preservar la versión anterior")["next"]
        == "answered",
        "Answer",
    )
    require(command(other, "inbox")["messages"], "Delivered")
    require(
        command(other, "discuss", case, "--concern", "Revisar modo sin conexión")["next"] == "contested",
        "Objection",
    )

    messages = [
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "clientInfo": {"name": "smoke", "version": "1"},
                "capabilities": {},
            },
        },
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {
            "id": 3,
            "method": "tools/call",
            "params": {"name": "workmesh_status", "arguments": {"actor": actors[0]}},
        },
    ]
    stream = b"".join(json.dumps({"jsonrpc": "2.0", **m}).encode() + b"\n" for m in messages)
    raw = execute(root, [*binary, "mcp"], stream)
    replies = [json.loads(line)["result"] for line in raw.splitlines()]
    tools = len(replies[1]["tools"])
    require(
        tools >= 8
        and any(x.get("next") == "contested" for x in replies[2]["structuredContent"]["alerts"]),
        "MCP readback",
    )
    require(
        [git(folder, "status", "--porcelain") for folder in (root, peer)] == before_git,
        "Git inputs untouched",
    )
    require(cli(root, "doctor")["database"] == "ok", "Integrity")
    if NATIVE:
        # Both the junction and its destination are disposable fixtures.
        from workmesh.privacy import read_file

        (area / "outside").mkdir()
        (area / "outside" / "sample.txt").write_bytes(b"not a source")
        cmd = Path(system_cmd())
        negative = area / "empty ACL check"
        negative.mkdir(mode=0o700)
        private(negative)
        execute(
            area,
            [cmd.with_name("icacls.exe"), negative, "/grant", "*S-1-1-0:(R)"],
            step="private access negative control",
        )
        try:
            private(negative)
        except PermissionError:
            pass
        else:
            raise ProbeError("Public access was not rejected")
        private(negative, readers=True)
        execute(
            area,
            [cmd.with_name("icacls.exe"), negative, "/grant", "*S-1-1-0:(W)"],
            step="shared write negative control",
        )
        try:
            private(negative, readers=True)
        except PermissionError:
            pass
        else:
            raise ProbeError("Public write access was not rejected")
        execute(root, [cmd, "/d", "/c", "mklink", "/J", "demo_link", r"..\outside"])
        require(read_file(root, "demo_link/sample.txt") is None, "Junction refusal")
        (root / "demo_link").rmdir()
    setup("update", "--project", str(root))
    require(event(clone, "claude", "scope", "SessionStart") == {}, "Other projects stay out")
    require("Workmesh" in str(event(peer, "claude", "scope", "SessionStart")), "Scoped worktree")
    require(setup("uninstall")["state_preserved"], "State retention")
    require(
        [p.read_bytes() for p in paths] == before
        and not launcher.exists()
        and not (account / "settings.json").exists(),
        "Prior configuration restored",
    )
    result = {
        "version": version,
        "os": platform.system(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "git": git(root, "--version"),
        "synthetic_hook_clients": hook_results,
        "registered_commands": True,
        "additional_shells": checked_shells,
        "mcp_tools": tools,
        "sessions": 4,
        "questions": steps.count("ask"),
        "objection": "contested",
        "clones": 2,
        "worktrees": 2,
        "relay": "match",
        "project_scope": True,
        "incoming_checked": incoming is not None,
        "config_restored": True,
        "native_acl_and_junction": NATIVE,
        "shared_read_profile": NATIVE,
    }
    if export:
        result["packet"] = packet
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-windows", action="store_true")
    parser.add_argument("--export", action="store_true", help="Include a one-day synthetic reference")
    parser.add_argument(
        "--incoming", action="store_true", help="Check a second machine's packet on stdin"
    )
    args = parser.parse_args()
    if args.require_windows and (not NATIVE or platform.system() != "Windows"):
        parser.error("Native Windows is required. WSL, macOS and Linux results do not count.")
    if NATIVE and sys.version_info < (3, 13):
        parser.error("Use Python 3.13 or later on Windows")
    incoming = sys.stdin.buffer.read(2049) if args.incoming else None
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="Workmesh smoke ") as temp:
        result = run(Path(temp).resolve(), incoming, args.export)
    require(not Path(temp).exists(), "Cleanup")
    print(
        json.dumps({**result, "cleanup": True, "seconds": round(time.monotonic() - start, 3)}, indent=2)
    )


if __name__ == "__main__":
    try:
        main()
    except ProbeError as exc:
        raise SystemExit(f"Workmesh check failed. {exc}") from None
    except (
        KeyError,
        ValueError,
        OSError,
        RuntimeError,
        StopIteration,
        subprocess.SubprocessError,
    ) as exc:
        raise SystemExit(f"Workmesh environment check failed ({type(exc).__name__})") from None
