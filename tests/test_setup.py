import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import ROOT

from workmesh import __version__


class SetupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="workmesh install ' ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.bin = self.home / ".local/bin/workmesh"
        self.codex = self.home / ".codex/hooks.json"
        self.claude = self.home / ".claude/settings.json"
        self.agy = self.home / ".gemini/config/hooks.json"
        self.initial = {
            self.codex: b'{"hooks":{"SessionStart":[{"hooks":[{"command":"keep","type":"command"}]}]}}\n',
            self.claude: b'{\n  "permissions": {"allow": ["Read"]},\n  "env":{"EXAMPLE":"DO_NOT_COPY_VALUE"}\n}\n',
            self.agy: b'{"existing":{"PreInvocation":[{"command":"keep"}]}}',
        }
        for p, b in self.initial.items():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b)
        # Windows reads USERPROFILE. Without it these tests replace the real installation.
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "WORKMESH_HOME": str(self.home / "statedir"),
        }

    def manage(self, *args, good=True):
        p = subprocess.run(
            [sys.executable, "-IBS", str(ROOT / "setup.py"), *args],
            cwd=self.home,
            env=self.env,
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if good:
            self.assertEqual(p.returncode, 0, p.stderr)
        else:
            self.assertNotEqual(p.returncode, 0)
            self.assertNotIn("Traceback", p.stderr)
        self.assertNotIn("DO_NOT_COPY_VALUE", p.stdout + p.stderr)
        return p

    def test_roundtrip_preserves_existing_settings_and_reversible_install(self):
        self.manage("install", "--dry-run")
        self.assertFalse(self.bin.exists())
        self.manage("install")
        existing = {p: p.read_bytes() for p in self.initial}
        self.assertTrue(os.access(self.bin, os.X_OK))
        p = subprocess.run(
            [self.bin, "--version"], env=self.env, check=False, capture_output=True, text=True
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), __version__)
        for a in (".claude", ".agents"):
            self.assertTrue((self.home / a / "skills/workmesh/SKILL.md").exists())
        self.assertIn("keep", self.codex.read_text())
        self.assertIn("existing", self.agy.read_text())
        self.assertIn("workmesh", self.agy.read_text())
        self.assertIn("DO_NOT_COPY_VALUE", self.claude.read_text())
        self.assertEqual(len(json.loads(self.codex.read_text())["hooks"]["SessionStart"]), 2)
        for method in ("install", "update", "status"):
            self.manage(method)
            self.assertEqual(existing, {p: p.read_bytes() for p in self.initial})
        for p in (self.home / ".local/share/workmesh").rglob("*"):
            if p.is_file():
                self.assertNotIn(b"DO_NOT_COPY_VALUE", p.read_bytes())
        self.manage("uninstall")
        self.assertFalse(self.bin.exists())
        self.assertEqual(self.initial, {p: p.read_bytes() for p in self.initial})
        self.manage("uninstall")

    def test_project_scope_ignores_every_other_repository(self):
        work, other = self.home / "trabajo", self.home / "ajeno"
        tree = self.home / "trabajo-arbol"
        state = self.home / "statedir"

        def git(folder, *args):
            identity = ("-c", "user.name=Fixture", "-c", "user.email=test@example.invalid")
            subprocess.run(["git", *identity, *args], cwd=folder, env=self.env, check=True, capture_output=True)

        for repo in (work, other):
            repo.mkdir()
            git(repo, "init", "-q", "-b", "main")
            git(repo, "commit", "-q", "--allow-empty", "-m", "base")
        git(work, "worktree", "add", "-q", "-b", "arbol", str(tree))

        def start(folder):
            event = {"session_id": "s", "cwd": str(folder), "hook_event_name": "SessionStart"}
            p = subprocess.run(
                [self.bin, "hook", "claude"],
                input=json.dumps(event),
                cwd=folder,
                env=self.env,
                check=True,
                capture_output=True,
                text=True,
            )
            return json.loads(p.stdout)

        def status(folder):
            return subprocess.run(
                [self.bin, "status"], cwd=folder, env=self.env, check=False, capture_output=True, text=True
            )

        self.manage("install", "--project", str(self.home), good=False)
        self.assertFalse(self.bin.exists())
        self.manage("install", "--project", str(work))
        self.assertEqual(start(other), {})
        self.assertNotEqual(status(other).returncode, 0)
        self.assertFalse(state.exists())
        self.assertIn("Workmesh", json.dumps(start(work)))
        self.assertIn("Workmesh", json.dumps(start(tree)))
        self.assertEqual(status(work).returncode, 0)
        self.assertEqual(len(list(state.glob("*/ledger.db"))), 1)

        # An update keeps the limit unless it names another project.
        self.manage("update")
        self.assertEqual(json.loads(self.manage("status").stdout)["projects"], [str(work / ".git")])
        self.assertEqual(start(other), {})
        self.manage("update", "--project", str(other))
        self.assertEqual(start(work), {})
        self.assertIn("Workmesh", json.dumps(start(other)))
        self.manage("uninstall")
        for path, content in self.initial.items():
            self.assertEqual(path.read_bytes(), content)

    def test_removes_only_own_entries_even_after_user_edit(self):
        self.manage("install")
        d = json.loads(self.claude.read_bytes())
        d["permissions"]["allow"].append("extra")
        d["hooks"]["PostToolUse"].append({"hooks": [{"command": "new"}]})
        self.claude.write_text(json.dumps(d))
        self.manage("uninstall")
        after = json.loads(self.claude.read_bytes())
        self.assertIn("extra", after["permissions"]["allow"])
        self.assertEqual(after["hooks"], {"PostToolUse": [{"hooks": [{"command": "new"}]}]})

    def test_no_partial_change_when_unsafe(self):
        self.agy.write_bytes(b"{broken")
        self.manage("install", good=False)
        self.assertEqual(self.codex.read_bytes(), self.initial[self.codex])
        self.assertFalse(self.bin.exists())
        self.agy.write_bytes(self.initial[self.agy])
        self.agy.rename(self.home / "links")
        self.agy.symlink_to(self.home / "links")
        self.manage("install", good=False)
        self.assertEqual(self.codex.read_bytes(), self.initial[self.codex])
        self.assertFalse(self.bin.exists())

    def test_keep_personal_binary_and_edited_skill(self):
        self.bin.parent.mkdir(parents=True, exist_ok=True)
        self.bin.write_bytes(b"personal")
        self.manage("install", good=False)
        self.assertEqual(self.bin.read_bytes(), b"personal")
        self.bin.rename(self.home / "saved")
        self.manage("install")
        skill = self.home / ".agents/skills/workmesh/SKILL.md"
        skill.write_text("manual change")
        self.manage("update", good=False)
        self.assertEqual(skill.read_text(), "manual change")

    def test_new_profile_clean_uninstall(self):
        for path in self.initial:
            path.unlink()
        self.manage("install", "--clients", "codex")
        self.assertTrue(self.codex.exists())
        self.assertFalse(self.claude.exists())
        self.assertFalse(self.agy.exists())
        self.manage("uninstall")
        self.assertFalse(self.codex.exists())

    def test_update_keeps_order_and_manual_hook_edit_is_preserved(self):
        self.manage("install")
        data = json.loads(self.claude.read_bytes())
        hooks = data["hooks"]["SessionStart"]
        hooks.append({"hooks": [{"type": "command", "command": "later"}]})
        self.claude.write_text(json.dumps(data))
        self.assertTrue(json.loads(self.manage("status").stdout)["intact"])
        self.assertEqual(json.loads(self.manage("update").stdout)["writes"], 0)
        self.assertEqual(json.loads(self.claude.read_bytes()), data)
        hooks[0]["hooks"][0]["timeout"] = 42
        self.claude.write_text(json.dumps(data))
        self.manage("uninstall", good=False)
        self.assertEqual(json.loads(self.claude.read_bytes()), data)
        self.assertTrue(self.bin.exists())

    def test_interrupted_apply_rolls_back_and_keeps_late_user_write(self):
        from unittest.mock import patch

        from workmesh import install

        original = install._atomic

        def collision(base, path, before, after, mode):
            if path == self.codex:
                path.write_text('{"late":true}')
            return original(base, path, before, after, mode)

        with (
            patch.dict(os.environ, self.env),
            patch("workmesh.install._atomic", side_effect=collision),
            self.assertRaises(install.Conflict),
        ):
            install.manage("install")
        self.assertEqual(self.codex.read_text(), '{"late":true}')
        self.assertEqual(self.agy.read_bytes(), self.initial[self.agy])
        self.assertEqual(self.claude.read_bytes(), self.initial[self.claude])
        self.assertFalse(self.bin.exists())
        self.assertFalse((self.home / ".local/share/workmesh/install.json").exists())

    def test_new_setting_appearing_at_publication_is_never_replaced(self):
        from unittest.mock import patch

        from workmesh import install

        self.codex.unlink()
        read = install.readable
        count = 0

        def race(base, path):
            nonlocal count
            raw = read(base, path)
            count += 1
            if count == 2:
                path.write_text('{"parallel":true}')
            return raw

        with patch("workmesh.install.readable", side_effect=race), self.assertRaises(install.Conflict):
            install._atomic(self.home, self.codex, None, b"{}", 0o600)
        self.assertEqual(self.codex.read_text(), '{"parallel":true}')

    def test_failed_unlink_after_publish_does_not_leave_a_dangling_hook(self):
        from unittest.mock import patch

        from workmesh import install

        self.codex.unlink()
        original = Path.unlink

        def locked(temp, *args, **kwargs):
            if temp.parent == self.codex.parent and temp.name.startswith(".workmesh-"):
                raise PermissionError("locked temporary")
            return original(temp, *args, **kwargs)

        with (
            patch.dict(os.environ, self.env),
            patch.object(Path, "unlink", locked),
            self.assertRaises((install.Conflict, PermissionError)),
        ):
            install.manage("install")
        self.assertFalse(self.codex.exists())
        self.assertFalse(self.bin.exists())
        self.assertEqual(self.agy.read_bytes(), self.initial[self.agy])
        self.assertEqual(self.claude.read_bytes(), self.initial[self.claude])

    def test_configuration_keeps_the_original_used_to_merge_hooks(self):
        from unittest.mock import patch

        from workmesh import install

        read = install.readable
        count = 0

        def race(base, path):
            nonlocal count
            raw = read(base, path)
            if path == self.codex:
                count += 1
                if count == 2:
                    path.write_text('{"parallel":true}')
            return raw

        with (
            patch.dict(os.environ, self.env),
            patch("workmesh.install.readable", side_effect=race),
            self.assertRaises(install.Conflict),
        ):
            install.manage("install")
        self.assertEqual(self.codex.read_text(), '{"parallel":true}')
        self.assertEqual(self.agy.read_bytes(), self.initial[self.agy])
        self.assertEqual(self.claude.read_bytes(), self.initial[self.claude])
        self.assertFalse(self.bin.exists())

    def test_backup_cleanup_failure_rolls_back_the_current_change_too(self):
        from unittest.mock import Mock, patch

        from workmesh import install

        commit = install._atomic
        locked = Mock()
        locked.unlink.side_effect = PermissionError("in use")

        def write(*args):
            backup = commit(*args)
            if args[1] == self.codex and args[2] == self.initial[self.codex]:
                return locked
            return backup

        with (
            patch.dict(os.environ, self.env),
            patch("workmesh.install._atomic", side_effect=write),
            self.assertRaises(PermissionError),
        ):
            install.manage("install")
        self.assertEqual({p: p.read_bytes() for p in self.initial}, self.initial)
        self.assertFalse(self.bin.exists())
        self.assertFalse((self.home / ".local/share/workmesh/install.json").exists())

    def test_missing_profile_is_not_recreated_by_uninstall(self):
        self.manage("install")
        self.agy.unlink()
        self.manage("uninstall")
        self.assertFalse(self.agy.exists())

    def test_other_claude_accounts_get_hooks_only_when_named(self):
        used, fresh, untouched = (self.home / ".cuentas" / name for name in ("Uno", "Nueva", "Otra"))
        original = b'{"model":"opus","hooks":{"Stop":[{"hooks":[{"type":"command","command":"keep"}]}]}}'
        for folder in (used, fresh, untouched):
            folder.mkdir(parents=True)
        for folder in (used, untouched):
            (folder / "settings.json").write_bytes(original)

        with tempfile.TemporaryDirectory() as outside:
            for wrong in (self.home / "ausente", outside, self.claude.parent):
                self.manage("install", "--claude-profile", str(wrong), good=False)
        self.assertFalse(self.bin.exists())
        self.manage("install", "--claude-profile", str(used), str(fresh))
        for folder in (used, fresh):
            hooks = json.loads((folder / "settings.json").read_text())["hooks"]
            self.assertIn("hook claude", json.dumps(hooks["SessionStart"]))
            self.assertTrue((folder / "skills/workmesh/SKILL.md").is_file())
        self.assertIn("keep", (used / "settings.json").read_text())
        self.assertEqual((untouched / "settings.json").read_bytes(), original)

        self.assertEqual(json.loads(self.manage("update").stdout)["writes"], 0)
        status = json.loads(self.manage("status").stdout)
        self.assertTrue(status["intact"])
        self.assertEqual(status["claude_profiles"], [".cuentas/Nueva", ".cuentas/Uno"])
        self.manage("uninstall")
        self.assertEqual((used / "settings.json").read_bytes(), original)
        self.assertFalse((fresh / "settings.json").exists())
        self.assertFalse((used / "skills/workmesh").exists())

    def test_opt_in_linked_antigravity_profile_is_scoped_and_reversible(self):
        link = self.home / ".gemini/config/mcp_config.json"
        link.write_text("{}")
        root = self.home / ".t3/userdata/providers/antigravity"
        profile = root / ("a" * 64) / "config"
        untouched = root / ("b" * 64) / "config"
        for base in (profile, untouched):
            base.mkdir(parents=True)
        (profile / "mcp_config.json").symlink_to(link)
        (untouched / "mcp_config.json").write_text("{}")
        initial = b'{"private":{"SessionStart":[]}}'
        (profile / "hooks.json").write_bytes(initial)
        self.manage("install")
        self.assertTrue((self.home / ".gemini/config/skills/workmesh/SKILL.md").exists())
        self.assertEqual((profile / "hooks.json").read_bytes(), initial)
        result = self.manage("update", "--linked-antigravity")
        self.assertEqual(json.loads(result.stdout)["linked_antigravity"], 1)
        self.assertTrue((profile / "skills/workmesh/SKILL.md").exists())
        self.assertIn("workmesh", json.loads((profile / "hooks.json").read_bytes()))
        self.assertFalse((untouched / "hooks.json").exists())
        self.assertEqual(json.loads(self.manage("update", "--dry-run").stdout)["writes"], 0)
        self.manage("uninstall")
        self.assertEqual((profile / "hooks.json").read_bytes(), initial)
        self.assertTrue((profile / "mcp_config.json").is_symlink())
        self.assertFalse((profile / "skills/workmesh/SKILL.md").exists())
        self.assertEqual(link.read_text(), "{}")
