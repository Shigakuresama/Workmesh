import json
import subprocess
import sys
from contextlib import closing
from unittest.mock import patch

from support import ROOT, Project, git, put

from workmesh.git import Repo
from workmesh.relay import check, offer, read_packet
from workmesh.state import Store


class Relay(Project):
    def setUp(self):
        super().setUp()
        self.file = "docs/contract note.md"
        self.key = "shipping.release"
        self.rule = "# Current\nshipping.release=approval\nKeep the existing order\n"
        put(self.root, self.file, self.rule)
        self.head = self.commit(self.root)
        self.other = self.tmp / "other clone"
        git(self.root, "clone", "-q", "--no-local", str(self.root), str(self.other))
        self.origin = Store(Repo(self.root))
        self.addCleanup(self.origin.close)
        self.packet = offer(self.origin, self.file, self.key, 600)

    def read(self, packet=None, **kwargs):
        with closing(Store(Repo(self.other))) as db:
            self.assertNotEqual(db.scope["ledger"], self.origin.scope["ledger"])
            result = check(db, self.packet if packet is None else packet, **kwargs)
            self.assertEqual(db.sessions(), [])
            self.assertFalse(result["integration_verified"])
            self.assertFalse(result["other_hosts_observed"])
            return result

    def test_no_copied_values_paths_people_or_history_and_no_persistent_peer(self):
        self.assertEqual(self.packet["head"], self.head)
        self.assertEqual(self.packet["line"], 2)
        result = self.read()
        self.assertEqual(result["status"], "match")
        self.assertEqual(result["returncode"], 0)
        for private in ["approval", "Keep the existing", str(self.tmp), self.origin.scope["ledger"]]:
            self.assertNotIn(private, json.dumps([result, self.packet]))
        put(self.other, self.file, self.rule.replace("\n", "\r\n"))
        self.assertEqual(self.read()["status"], "match")
        put(self.other, self.file, self.rule + "# Something else\nedit\n")
        self.assertEqual(self.read()["status"], "uncommitted")
        self.commit(self.other)
        self.assertEqual(self.read()["status"], "match")
        put(self.other, self.file, self.rule.replace("existing", "prior"))
        self.commit(self.other)
        self.assertEqual(self.read()["status"], "recheck")
        put(self.other, self.file, self.rule.replace("approval", "auto"))
        self.commit(self.other)
        self.assertEqual(self.read()["status"], "different")
        put(self.other, self.file, self.rule.replace("Current", "Retired"))
        self.commit(self.other)
        self.assertEqual(self.read()["status"], "recheck")

    def test_invalid_dirty_excluded_and_moved(self):
        put(self.root, self.file, self.rule + "Edit\n")
        git(self.root, "add", "--", self.file)
        put(self.root, self.file, self.rule)
        with self.assertRaises(ValueError):
            offer(self.origin, self.file, self.key)
        with closing(Store(Repo(self.other))) as peer:
            peer.configure({"exclude": ["docs/*"]})
            with self.assertRaises(ValueError):
                check(peer, self.packet)
        with self.assertRaises(ValueError):
            offer(self.origin, ".env", "secret.value")

    def test_user_supplied_fields_untrusted(self):
        for bad in [
            {"head": "--help"},
            {"head": self.head[:8]},
            {"path": "../docs/note.md"},
            {"path": "README.md:private.md"},
            {"path": "//server/report.md"},
            {"path": "x/.git/hello.md"},
            {"command": "no"},
            {"key": "token=anything"},
            {"line": True},
            {"line": 0},
            {"issued": False},
            {"expires": self.packet["issued"] + 90000},
            {"kind": "permission"},
            {"issued": -20, "expires": -1},
            {"issued": 10**100, "expires": 10**100 + 60},
            {"path": "docs/aux.md"},
            {"path": "docs/example./a.md"},
            {"path": "docs/archive/rule.md"},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.read({**self.packet, **bad})
        with patch("workmesh.relay.time.time", return_value=self.packet["expires"]):
            self.assertEqual(self.read()["status"], "expired")
        self.assertNotEqual(self.read(dict(self.packet, line=1))["returncode"], 0)
        self.assertNotEqual(self.read(dict(self.packet, head="a" * 40))["returncode"], 0)

    def test_only_reachable_revision_or_specifically_checked_peer_branch_counts(self):
        git(self.root, "checkout", "-qb", "next")
        put(self.root, self.file, self.rule.replace("approval", "new"))
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as changed:
            candidate = offer(changed, self.file, self.key)
        self.assertEqual(self.read(candidate)["status"], "unavailable")
        git(self.other, "fetch", "-q", "origin", "next")
        self.assertEqual(self.read(candidate)["status"], "unavailable")
        self.assertEqual(self.read(candidate, branch="origin/next")["status"], "different")
        git(self.other, "update-ref", "refs/remotes/origin/next", self.head)
        self.assertEqual(self.read(candidate, branch="origin/next")["status"], "unavailable")

    def test_proposal_cannot_be_upgraded_in_transit(self):
        put(self.other, self.file, self.rule.replace("Current", "Draft"))
        self.commit(self.other)
        with closing(Store(Repo(self.other))) as db:
            p = offer(db, self.file, self.key)
        self.assertEqual(p["kind"], "proposed")
        self.assertEqual(self.read(p)["status"], "proposal")
        self.assertNotEqual(self.read(dict(p, kind="current"))["returncode"], 0)

    def test_relocated_line_and_a_second_rule_in_other_tracked_docs(self):
        put(self.other, self.file, "## Preface\n\n" + self.rule)
        self.commit(self.other)
        r = self.read()
        self.assertEqual((r["status"], r["line"], r["local_line"]), ("match", 2, 4))
        put(self.other, "docs/current/release.md", self.key + "=different-policy")
        self.commit(self.other)
        r = self.read()
        self.assertEqual((r["status"], r["returncode"]), ("conflicting-documents", 3))
        self.assertEqual(r["other_rules"], [{"path": "docs/current/release.md", "line": 1}])
        self.assertNotIn("different-policy", str(r))
        put(self.other, "docs/current/release.md", "# Retired\n" + self.key + "=different-policy")
        self.commit(self.other)
        self.assertEqual(self.read()["status"], "match")

    def test_staged_disagreement_cannot_be_hidden_by_the_working_copy(self):
        path = "docs/current/policy.md"
        put(self.other, path, self.key + "=different-policy")
        git(self.other, "add", "--", path)
        put(self.other, path, self.rule)
        result = self.read()
        self.assertIn(result["status"], ("conflicting-documents", "recheck"))
        self.assertEqual(result["returncode"], 3)
        self.assertNotIn("different-policy", str(result))
        git(self.other, "add", "--", path)
        self.assertEqual(self.read()["status"], "match")

    def test_ambiguous_second_document_requires_review(self):
        path = "docs/current/policy.md"
        put(self.other, path, self.rule + self.key + "=different-policy\n")
        self.commit(self.other)
        result = self.read()
        self.assertEqual(result["status"], "recheck")
        self.assertTrue(result["other_documents_partial"])
        self.assertNotIn("different-policy", str(result))

    def test_a_small_clock_difference_never_extends_expiry(self):
        with patch("workmesh.relay.time.time", return_value=self.packet["issued"] - 1):
            r = self.read()
            self.assertEqual(r["status"], "match")
            self.assertEqual(r["clock_offset_seconds"], 1)
        with patch("workmesh.relay.time.time", return_value=self.packet["issued"] - 61):
            self.assertEqual(self.read()["status"], "future")
        with patch("workmesh.relay.time.time", return_value=self.packet["expires"]):
            self.assertEqual(self.read()["status"], "expired")

    def test_qualified_keys_and_checked_descendants_require_unchanged_rules(self):
        name = "orders/api:send"
        put(self.root, self.file, self.rule.replace(self.key, name))
        sha = self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            packet = offer(db, self.file, name)
        put(self.root, "another.py", "pass")
        tip = self.commit(self.root)
        git(self.other, "fetch", "-q", "origin", "main")
        git(self.other, "checkout", "-q", "--detach", sha)
        response = self.read(packet, branch="origin/main")
        self.assertEqual(response["compared_tip"], tip)
        self.assertEqual(response["status"], "match")
        put(self.root, self.file, self.rule.replace(self.key, name).replace("approval", "draft"))
        self.commit(self.root)
        git(self.other, "fetch", "-q", "origin", "main")
        self.assertEqual(self.read(packet, branch="origin/main")["status"], "recheck")

    def test_duplicate_keys_large_nested_and_non_json_rejected(self):
        import io

        for raw in (b'{"x":1,"x":2}', b" " * 3000, b"[" * 1500, b"Not JSON", b"\xff"):
            with self.subTest(length=len(raw)), self.assertRaises(ValueError):
                read_packet(io.BytesIO(raw))

    def test_stdin_cli_and_missing_document_do_not_execute_anything(self):
        cmd = [sys.executable, "-IBS", str(ROOT / "run.py"), "--json", "relay"]

        def run(cwd, *args, data=b""):
            return subprocess.run(
                [*cmd, *args], input=data, cwd=cwd, check=False, capture_output=True, timeout=7
            )

        out = run(self.root, "offer", self.file, self.key)
        incoming = run(self.other, "check", data=out.stdout)
        self.assertEqual(json.loads(incoming.stdout)["status"], "match")
        self.assertEqual(run(self.other, "check", data=b"{}").returncode, 2)
        self.assertEqual(run(self.other, "offer", "missing.md", self.key).returncode, 2)
        self.assertFalse(git(self.other, "status", "--porcelain"))
