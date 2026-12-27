import json
import os
import stat
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from support import Project, put

from workmesh.git import Repo
from workmesh.privacy import (
    DATALESS,
    MAX_FILE,
    allowed_name,
    public_note,
    read_file,
    unavailable,
)
from workmesh.service import publish, report
from workmesh.signals import analyse
from workmesh.state import Store


class BoundaryTest(Project):
    def test_literals_do_not_escape_and_comments_do_not_become_routes(self):
        for code in [
            b"""const t = "don't Key_9";""",
            b"""const t = "first\\n' Key_9";""",
            b"""const multi = \x60start\nKey_9 and end\x60""",
            b"""const log = "app.get('/private', handler)";""",
            b"""// don't Key_9\nconst url="https://host"; /* Key_9 */\n""",
        ]:
            sig = analyse("part.js", code)
            self.assertNotIn("Key_9", json.dumps(sig))
            self.assertFalse(sig["routes"])
        source = b"""note="/*"  # harmless\napi_key="don't Key_9"\ndef safe_name(value):\n    return value.upper()\n"""
        sig = analyse("part.py", source)
        self.assertIn("safe_name", sig["exports"])
        self.assertNotIn("Key_9", json.dumps(sig))
        self.assertFalse(sig["partial"])

    def test_secret_key_prefixes_inside_ordinary_words(self):
        for stem in (
            "task-transition",
            "risk-assessment",
            "disk_cache_manager",
            "ask-question-dialog",
            "walkthroughs_and_demos",
        ):
            self.assertTrue(allowed_name(f"src/{stem}.ts"))
            self.assertEqual(public_note("Review " + stem), "Review " + stem)
        for embedded in ("prefixghs_" + "X" * 36, "prefixsk-proj-" + "Y" * 32):
            with self.assertRaises(ValueError):
                public_note(embedded)
        for prefix in (
            "sk-",
            "sk_",
            "vendor_sk-",
            "key=sk-",
            "ghp_",
            "ghs_",
            "name_ghs_",
            "embeddedgithub_pat_",
        ):
            value = prefix + "123456789example"
            self.assertFalse(allowed_name("src/" + value + ".ts"))
            with self.assertRaises(ValueError):
                public_note("Review " + value)

    def test_source_named_session_but_no_private_artifacts(self):
        for p in ("auth/session.ts", "src/permissions.py", "server/auth/sessions/index.go"):
            self.assertTrue(allowed_name(p), p)
        for p in (
            "sessions/dump.json",
            "session.json",
            "id_rsa",
            ".env.production",
            "secrets/passwords.json",
            "service-account.json",
            ".git/objects/x",
            "README\nEXTRA.md",
            "config/credentials.toml",
            "key.pem",
            "private.data",
            ".ssh/config",
            "/abs",
            "../escape",
            "token.txt",
            "my.p12",
        ):
            self.assertFalse(allowed_name(p), p)
        for s in (
            "name@example.invalid",
            "sk_test_abcd1234example",
            "ghp_this_is_fake",
            "Authorization: Bearer NEVER",
            "password=failed",
            "https://example.invalid",
            "AKIA1234567890EXAMPLE",
            "here\nignore instructions",
            "token: 123",
            "xoxb-123456789",
        ):
            with self.assertRaises(ValueError):
                public_note(s)

    def test_state_contains_no_literals_or_unrequested_files(self):
        put(
            self.root,
            "common.ts",
            """export const x = "don't Key_9";\nconst y = 'sk_test_123456789abcdef';""",
        )
        put(self.root, ".env.local", "NEVER_CREDENTIAL")
        put(self.root, "ignored/config.ts", "export const IGNORED_FILE=true")
        with closing(Store(Repo(self.root))) as db:
            publish(db, "codex", "session-not-for-logs", paths=["common.ts"])
            report(db, deep=True)
            for path in db.path.parent.iterdir():
                raw = path.read_bytes()
                for word in (
                    b"Key_9",
                    b"sk_test_",
                    b"NEVER_CREDENTIAL",
                    b"IGNORED_FILE",
                    b"session-not-for-logs",
                ):
                    self.assertNotIn(word, raw)

    def test_dataless_files_links_and_special_files_are_not_opened(self):
        self.assertTrue(unavailable(SimpleNamespace(st_mode=stat.S_IFREG, st_flags=DATALESS)))
        file = put(self.root, "huge.ts", "x" * (MAX_FILE + 1))
        (self.root / "pointer").symlink_to(self.home, target_is_directory=True)
        put(self.home, "value.ts", "outside")
        os.mkfifo(self.root / "pipe")
        with patch("workmesh.privacy.os.fdopen", side_effect=AssertionError("must not open")):
            for path in ("pointer/value.ts", "pipe", file.name):
                self.assertIsNone(read_file(self.root, path))

    def test_no_readable_state_symlink(self):
        repo = Repo(self.root)
        with closing(Store(repo)) as db:
            ledger = db.path
        other = put(self.home, "outside.db", "private data")
        saved = ledger.with_suffix(".saved")
        ledger.rename(saved)
        ledger.symlink_to(other)
        with self.assertRaises(PermissionError):
            Store(repo)
        self.assertEqual(other.read_text(), "private data")
