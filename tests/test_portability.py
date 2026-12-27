"""Transport and filesystem policy tests. Run tools/portable_smoke.py on real Windows too."""

import os
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from workmesh.git import GitError, _threaded
from workmesh.privacy import allowed_name, unavailable
from workmesh.windows import acl_safe, hook_commands, only_reads, portable


class Portable(unittest.TestCase):
    def test_portable_filenames_reject_devices_streams_and_aliases(self):
        for unsafe in [
            "NUL",
            "con.py",
            "COM1.md",
            "Case/AUX .ts",
            "lpt³.ts",
            "nul.txt",
            "PRN",
            "C:relative",
            "doc.ts:stream.ts",
            "src/X::$DATA",
            "NUL./x",
            "real./file.py",
            "unsafe /x",
            "src/SHORT~1.ts",
            "a?b.md",
            "<xy>",
        ]:
            with self.subTest(name=unsafe):
                self.assertFalse(portable(unsafe))
        for safe in [
            "src/Nombre largo.ts",
            "Café/test.py",
            "src/contact.ts",
            "CONSUMER.ts",
            "cp100.test.py",
            "app/[id]/page.tsx",
        ]:
            self.assertTrue(portable(safe) and allowed_name(safe))

    def test_redirection_and_cloud_markers_are_not_ordinary_sources(self):
        for attr in [0x400, 0x1000, 0x40000, 0x400000]:
            self.assertTrue(unavailable(SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=attr)))

    def test_only_current_owner_with_private_access(self):
        user = "S-1-5-21-101"
        allowed = ["S-1-5-18", "S-1-5-32-544", "S-1-3-4", user]
        self.assertTrue(acl_safe(user, user, allowed))
        self.assertFalse(acl_safe("other", user, allowed))
        for extra in ["S-1-1-0", "S-1-5-32-545", "guest", ""]:
            self.assertFalse(acl_safe(user, user, [*allowed, extra]))
        self.assertFalse(acl_safe(user, user, []))

    def test_another_account_may_read_a_client_setting_but_never_change_it(self):
        read, execute, generic_read = 0x120089, 0x1200A0, 0x80000000
        for mask in (read, execute, read | execute, generic_read):
            self.assertTrue(only_reads(mask), hex(mask))
        write, append, delete, change_acl, own = 0x2, 0x4, 0x10000, 0x40000, 0x80000
        full, generic_write, generic_all = 0x1F01FF, 0x40000000, 0x10000000
        for mask in (write, append, delete, change_acl, own, full, generic_write, generic_all):
            self.assertFalse(only_reads(read | mask), hex(mask))

    def test_windows_notices_name_the_installed_interpreter(self):
        from workmesh import windows_command

        start = '" -IBS "$HOME/.local/share/workmesh/start.py"'
        python = r"C:\Users\Ana\AppData\Roaming\uv\python\cpython 3.13\python.exe"
        self.assertEqual(
            windows_command(python, r"C:\Users\Ana"),
            '"$HOME/AppData/Roaming/uv/python/cpython 3.13/python.exe' + start,
        )
        self.assertEqual(
            windows_command(r"C:\Python313\python.exe", r"C:\Users\Ana"), '"C:/Python313/python.exe' + start
        )

    def test_native_hook_invocations_are_constant_and_preserve_spaces(self):
        python = r"C:\Users\Jane Doe\python.exe"
        script = r"C:\Users\Jane Doe\Workmesh\run.py"
        for client in ("claude", "codex", "antigravity"):
            out = hook_commands(client, python, script, interpreter=r"C:\Windows\System32\cmd.exe")
            if client == "claude":
                self.assertEqual(out["command"], python)
                self.assertEqual(out["args"], ["-IBS", script, "hook", "claude"])
            else:
                self.assertIn('"' + python + '"', out["command"])
                self.assertIn('"' + script + '"', out["command"])
            if client == "codex":
                self.assertEqual(out["commandWindows"], out["command"])
        for name in ["%HOME%", "evil&x", 'a"b', "x!x", "foo|exit", "\n", "$env"]:
            with self.assertRaises(ValueError):
                hook_commands("codex", python, script + name)


class WindowsRecovery(unittest.TestCase):
    def test_preserve_original_and_concurrent_edits_on_documented_failure_modes(self):
        from workmesh.windows import replace

        def swap(target, src, backup, *args):
            self.assertTrue(backup)
            original = Path(target)
            if failure in (1177, 99):
                original.rename(backup)
                if failure == 99:
                    original.write_text("concurrent")
            if failure:
                raise OSError(failure, "replace")
            original.rename(backup)
            Path(src).rename(original)
            return True

        kernel = SimpleNamespace(ReplaceFileW=swap)
        with patch("workmesh.windows._libraries", return_value=(kernel, None)):
            for failure in (1175, 1176, 1177, 99, 0):
                with self.subTest(error=failure), TemporaryDirectory() as directory:
                    target = Path(directory) / "settings.json"
                    tmp = Path(directory) / "replacement"
                    target.write_text("prior")
                    tmp.write_text("new")
                    if failure:
                        with self.assertRaises(OSError):
                            replace(target, tmp)
                    else:
                        backup = replace(target, tmp)
                        self.assertEqual(backup.read_text(), "prior")
                        backup.unlink()
                    expected = "concurrent" if failure == 99 else "prior" if failure else "new"
                    self.assertEqual(target.read_text(), expected)
                    old = [p.read_text() for p in Path(directory).iterdir() if p not in (target, tmp)]
                    self.assertEqual(old, ["prior"] if failure == 99 else [])

    def test_registered_shell_form_starts_without_fragile_outer_quotes(self):
        for client in ("codex", "antigravity"):
            command = hook_commands(
                client,
                r"C:\Program Files\Python\python.exe",
                r"C:\A B\start.py",
                interpreter=r"C:\Windows\System32\cmd.exe",
            )["command"]
            self.assertFalse(command.startswith('"'))
            self.assertNotIn("%", command)
            self.assertIn('if exist "', command)


class ThreadedPipes(unittest.TestCase):
    def pipe(self, code, data=None, limit=2 << 20, timeout=4):
        return _threaded([sys.executable, "-IBS", "-c", code], dict(os.environ), data, timeout, limit)

    def test_simultaneous_in_and_out_larger_than_both_pipes(self):
        n = 512 * 1024
        code = f"import sys;sys.stdout.buffer.write(b'z'*{n});sys.stdout.flush();sys.stdout.buffer.write(sys.stdin.buffer.read())"
        self.assertEqual(self.pipe(code, b"a" * n), (0, b"z" * n + b"a" * n))
        self.assertEqual(self.pipe("raise SystemExit(7)"), (7, b""))

    def test_limit_and_timeout_are_bounded(self):
        with self.assertRaises(GitError):
            self.pipe("import sys;sys.stdout.buffer.write(b'x'*1000000)", limit=500)
        before = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            self.pipe("import time;time.sleep(8)", b"a" * 900000, timeout=0.2)
        self.assertLess(time.monotonic() - before, 3)
