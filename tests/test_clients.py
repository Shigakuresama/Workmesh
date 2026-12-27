"""Native bundles invoke the same server and lifecycle hooks as the local installer."""

import json
import os
import re
import subprocess
import sys
import zipfile
from contextlib import closing

from support import ROOT, Project
from test_hooks import event

from tools.pack import MARKET_PATH, build, native
from workmesh.git import Repo
from workmesh.state import Store


class ClientTest(Project):
    def test_reproducible_and_no_configuration_or_secrets_shipped(self):
        dest = self.tmp / "native"
        a = build(dest, native_only=True)
        self.assertEqual(a, build(dest, native_only=True))
        self.assertEqual(len(a), 3)
        for name in a:
            with zipfile.ZipFile(dest / name) as bundle:
                self.assertIsNone(bundle.testzip())
                for item in bundle.namelist():
                    self.assertFalse(item.startswith("/"))
                    self.assertFalse(
                        {"..", ".git", ".env", "state", "__pycache__"} & set(item.split("/"))
                    )
                    self.assertNotIn(str(self.home).encode(), bundle.read(item))
        self.assertEqual(json.loads((dest / MARKET_PATH).read_text())["plugins"][0]["name"], "workmesh")

    def test_portable_archive_accepts_an_isolated_python_and_refuses_false_windows_proof(self):
        import hashlib
        from io import BytesIO

        from tools.pack import smoke_app, windows_bundle
        from workmesh import __version__

        name = f"Probar-Workmesh-{__version__}.pyz"
        archive = windows_bundle(name, smoke_app())
        with zipfile.ZipFile(BytesIO(archive)) as z:
            self.assertEqual(set(z.namelist()), {"LEEME.txt", "SHA256SUMS", name})
            self.assertEqual(z.read(name), smoke_app())
            self.assertIn(f"{name} --require-windows", z.read("LEEME.txt").decode())
            self.assertIn("pendiente", z.read("LEEME.txt").decode())
            self.assertEqual(
                z.read("SHA256SUMS").decode().strip(),
                hashlib.sha256(z.read(name)).hexdigest() + "  " + name,
            )

        path = self.tmp / "Probar Workmesh.pyz"
        path.write_bytes(smoke_app())
        with zipfile.ZipFile(path) as archive:
            self.assertIn("__main__.py", archive.namelist())
            self.assertIn("tools/portable_smoke.py", archive.namelist())
            self.assertNotIn("docs/handoff.md", archive.namelist())
        self.assertEqual(path.read_bytes(), smoke_app())
        if os.name != "nt":
            out = subprocess.run(
                [sys.executable, "-IBS", path, "--require-windows"],
                check=False,
                capture_output=True,
                timeout=8,
            )
            self.assertEqual(out.returncode, 2)
            self.assertIn(b"Native Windows", out.stderr)

    def test_generated_hook_commands_and_stdio_startup(self):
        work = self.tmp / "output with spaces"
        build(work, native_only=True)
        for client in ("codex", "claude", "antigravity"):
            bundle = work / "plugins" / client
            env = {**os.environ, "PLUGIN_ROOT": str(bundle), "CLAUDE_PLUGIN_ROOT": str(bundle)}
            agy = client == "antigravity"
            manifest = native(client)
            hook = json.loads(manifest["hooks.json" if agy else "hooks/hooks.json"])
            group = hook["workmesh" if agy else "hooks"]["PostToolUse"][0]
            payload = event(self.root, client, "self", path="common.ts")
            tool = {"codex": "apply_patch", "claude": "Edit", "antigravity": "edit_file"}[client]
            self.assertTrue(re.fullmatch(group["matcher"], tool))
            if agy:
                self.assertTrue(re.fullmatch(group["matcher"], "str_replace_editor"))
            result = subprocess.run(
                ["/bin/sh", "-c", group["hooks"][0]["command"]],
                cwd=bundle if agy else self.root,
                env=env,
                text=True,
                check=True,
                input=json.dumps(payload),
                capture_output=True,
                timeout=5,
            )
            self.assertIsInstance(json.loads(result.stdout), dict)
            config = {"codex": "mcp.json", "claude": ".mcp.json", "antigravity": "mcp_config.json"}[
                client
            ]
            doc = json.loads(manifest[config])
            server = doc.get("mcpServers", doc)["workmesh"]
            argv = [
                server["command"],
                *[re.sub(r"\$\{(\w+)\}", lambda m, env=env: env[m[1]], v) for v in server["args"]],
            ]
            discover = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "fixture", "version": "1"},
                },
            }
            p = subprocess.run(
                argv,
                input=json.dumps(discover) + "\n",
                cwd=self.root,
                env=env,
                text=True,
                capture_output=True,
                timeout=5,
                check=True,
            )
            self.assertEqual(json.loads(p.stdout)["result"]["serverInfo"]["name"], "workmesh")
        with closing(Store(Repo(self.root))) as db:
            self.assertEqual({s["client"] for s in db.sessions()}, {"antigravity", "claude", "codex"})

    def test_codex_bootstrap_names_the_user_guide_if_catalogue_is_truncated(self):
        subprocess.run(
            [sys.executable, "-IBS", ROOT / "setup.py", "install"],
            cwd=self.root,
            check=True,
            capture_output=True,
            timeout=8,
        )
        launcher = self.home / ".local/bin/workmesh"
        skill = "~/.agents/skills/workmesh/SKILL.md"
        self.assertTrue((self.home / skill[2:]).is_file())

        def fire(client, name, installed=True):
            command = [launcher] if installed else [sys.executable, "-IBS", ROOT / "run.py"]
            return subprocess.run(
                [*command, "hook", client],
                input=json.dumps(event(self.root, client, "truncated", name)),
                cwd=self.root,
                text=True,
                capture_output=True,
                check=True,
                timeout=5,
            ).stdout

        intro = fire("codex", "SessionStart")
        self.assertIn(skill, intro)
        self.assertNotIn(str(self.home), intro)
        self.assertNotIn(skill, fire("codex", "UserPromptSubmit"))
        self.assertNotIn(skill, fire("claude", "SessionStart"))
        self.assertNotIn(skill, fire("codex", "SessionStart", installed=False))

    def test_background_refresh_and_coalescing(self):
        import time
        from unittest.mock import patch

        from workmesh.hook import schedule

        payload = event(self.root, "codex", "one", "SessionStart")
        result = subprocess.run(
            [sys.executable, "-IBS", str(ROOT / "run.py"), "hook", "codex"],
            input=json.dumps(payload),
            cwd=self.root,
            text=True,
            capture_output=True,
            timeout=3,
            check=True,
        )
        self.assertIn("Workmesh", result.stdout)
        with closing(Store(Repo(self.root))) as db:
            deadline = time.monotonic() + 5
            while not db.cached("quick:" + db.repo.tid) and time.monotonic() < deadline:
                time.sleep(0.03)
            self.assertTrue(db.cached("quick:" + db.repo.tid))
            with patch("workmesh.hook.os.posix_spawn") as runner:
                schedule(db)
                runner.assert_not_called()
