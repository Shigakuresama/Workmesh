"""An edit retires once a later commit took it. Plans, removals and pending work stay visible."""

import sqlite3
import subprocess
import time
from contextlib import closing
from unittest.mock import patch

from support import Project, git, put
from test_hooks import event

from workmesh import git as plumbing
from workmesh.git import GitError, Repo
from workmesh.hook import handle
from workmesh.privacy import MAX_FILE
from workmesh.service import feedback, publish, report
from workmesh.state import Store, actor_id

SHARED = ("same-file", "delete-in-progress")
WEST, EAST, NORTH = [(name, "same-file") for name in ("west", "east", "north")]


class RetirementTest(Project):
    def setUp(self):
        super().setUp()
        scheduler = patch("workmesh.hook.schedule")
        scheduler.start()
        self.addCleanup(scheduler.stop)

    def store(self):
        return closing(Store(Repo(self.root)))

    def hook(self, session, text=None, name="PostToolUse", path="common.ts", delete=False):
        if text is not None:
            put(self.root, path, text)
        return handle("codex", event(self.root, "codex", session, name, path, delete))

    def plan(self, *sessions):
        with self.store() as db:
            for session in sessions:
                publish(db, "codex", session, paths=["common.ts"])

    def peers(self, session, path="common.ts"):
        """Whom a new process would warn this session about on one path."""
        with self.store() as db:
            names = {actor_id(db.repo, "codex", n): n for n in ("west", "east", "north")}
            return sorted(
                (names[item["peer"]], item["code"])
                for item in feedback(db, actor_id(db.repo, "codex", session))
                if item["code"] in SHARED and item["evidence"] == path
            )

    def save(self, path, title="fixture"):
        """Commit one path, leaving everything else as it is."""
        git(self.root, "add", "--", path)
        git(self.root, "commit", "-qm", title)

    def test_two_plans_still_overlap_after_a_peer_commits_the_file(self):
        self.plan("west", "east", "north")
        self.hook("west", "export const total = 3")
        self.assertEqual(self.peers("east"), [NORTH, WEST])
        self.commit(self.root)
        self.assertEqual(self.peers("east"), [NORTH])
        self.assertEqual(self.peers("north"), [EAST])
        self.assertEqual(self.peers("west"), [])

    def test_a_later_edit_is_not_matched_with_work_already_in_the_history(self):
        self.hook("west", "export const total = 1")
        self.commit(self.root)
        for step in (2, 3):
            with self.subTest(commits=step - 1):
                reply = self.hook("east", f"export const total = {step}")
                self.assertNotIn("systemMessage", reply)
                self.assertEqual(self.peers("east"), [])
                self.commit(self.root)
        self.hook("east", "export const total = 4")
        self.assertIn("systemMessage", self.hook("west", "export const total = 5"))
        self.assertEqual(self.peers("east"), [WEST])

    def test_returning_to_a_committed_path_warns_before_the_next_save(self):
        self.hook("west", "export const total = 1")
        self.commit(self.root)
        self.hook("east", "export const total = 2")
        self.assertEqual(self.peers("east"), [])
        message = self.hook("west", name="PreToolUse")
        self.assertIn("same-file", str(message))
        self.assertEqual(self.peers("east"), [WEST])
        with patch("workmesh.service.time.time", return_value=time.time() + 181):
            self.assertEqual(self.peers("east"), [])

    def test_a_renewed_plan_lasts_beyond_one_tool_call_but_not_a_later_commit(self):
        self.hook("west", "export const total = 1")
        self.commit(self.root)
        self.plan("east")
        self.assertEqual(self.peers("east"), [])
        self.plan("west")
        self.hook("west", name="PreToolUse")
        with patch("workmesh.service.time.time", return_value=time.time() + 181):
            self.assertEqual(self.peers("east"), [WEST])
        self.hook("west", "export const total = 2")
        self.commit(self.root)
        self.assertEqual(self.peers("east"), [])

    def test_joint_edits_stay_settled_when_one_session_continues(self):
        large = "x" * MAX_FILE  # Beyond the semantic limit only the current file has a fingerprint.
        for path, body, rewritten in (
            ("saved.ts", "", None),
            ("formatted.ts", "", "export const formatted = 2;\n"),  # As a commit hook would.
            ("large.ts", large, None),
        ):
            with self.subTest(path):
                self.hook("west", body + "// 1", path=path)
                self.hook("east", body + "// 2", path=path)
                self.assertEqual(self.peers("east", path), [WEST])
                if rewritten:
                    put(self.root, path, rewritten)
                self.commit(self.root)
                self.hook("east", name="PreToolUse", path=path)
                self.hook("east", body + "// 3", path=path)
                self.assertEqual(self.peers("east", path), [])

    def test_work_left_out_of_a_peer_commit_stays_visible(self):
        self.plan("north")
        self.hook("west", "export const total = 1")
        git(self.root, "add", "--", "common.ts")
        self.hook("east", "export const total = 1 // pending")
        git(self.root, "commit", "-qm", "only what west staged")
        self.assertEqual(self.peers("north"), [EAST])
        self.hook("west", "export const total = 2 // pending")
        self.assertEqual(self.peers("west"), [EAST, NORTH])

    def test_rewritten_branch_does_not_retire_a_lost_edit_on_a_sibling_commit(self):
        git(self.root, "switch", "-qc", "other")
        put(self.root, "common.ts", "export const sibling = 1")
        self.commit(self.root)
        git(self.root, "switch", "-qc", "topic", "main")
        put(self.root, "first.ts", "export const first = 1")
        self.commit(self.root)
        self.plan("north")
        self.hook("west", "export const onlyInOldWork = 2")
        put(self.root, "common.ts", git(self.root, "show", "HEAD:common.ts") + "\n")
        git(self.root, "switch", "-q", "other")
        git(self.root, "branch", "-m", "topic", "previous-topic")
        git(self.root, "branch", "-m", "topic")
        self.assertEqual(self.peers("north"), [WEST])
        with self.store() as db:
            owner = actor_id(db.repo, "codex", "west")
            session = next(s for s in report(db)["sessions"] if s["id"] == owner)
            self.assertEqual(session["paths"]["common.ts"], "recheck")

    def test_a_clean_file_is_no_evidence_without_a_commit_on_it(self):
        for session in ("west", "east"):
            self.hook(session, "export const total = 1")
        git(self.root, "stash", "-q")
        put(self.root, "other.ts", "export const other = 1")
        self.save("other.ts")
        self.assertEqual(self.peers("east"), [WEST])

    def test_a_removal_outside_the_tools_does_not_pass_for_integration(self):
        for session in ("west", "east"):
            self.hook(session, "export const total = 1")
        git(self.root, "rm", "-qf", "--", "common.ts")
        git(self.root, "commit", "-qm", "removed from a terminal")
        self.assertEqual(self.peers("east"), [WEST])

    def test_both_sides_of_a_merge_are_integrated(self):
        for case, resolution in (("combined", "// west and side"), ("theirs", "// side")):
            path = case + ".ts"
            with self.subTest(case):
                put(self.root, path, "// base")
                self.save(path)
                git(self.root, "switch", "-qc", case)
                put(self.root, path, "// side")
                self.save(path)
                git(self.root, "switch", "-q", "main")
                self.hook("west", "// west", path=path)
                self.save(path)
                with self.assertRaises(subprocess.CalledProcessError):
                    git(self.root, "merge", "-q", case)
                self.hook("east", resolution, path=path)
                self.save(path, "merge")
                self.hook("north", "// north", path=path)
                self.assertEqual(self.peers("north", path), [])
                self.hook("east", "// north and east", path=path)
                self.assertEqual(self.peers("north", path), [EAST])

    def test_undoing_the_commit_brings_the_overlap_back(self):
        self.hook("west", "export const total = 1")
        self.hook("east", "export const total = 2")
        self.save("common.ts")
        self.assertEqual(self.peers("east"), [])
        git(self.root, "reset", "-q", "HEAD~1")
        put(self.root, "other.ts", "export const other = 1")
        self.save("other.ts")
        self.assertEqual(self.peers("east"), [WEST])

    def test_a_removal_stays_visible_before_and_after_its_commit(self):
        self.plan("east")
        (self.root / "common.ts").unlink()
        self.hook("west", delete=True)
        put(self.root, "other.ts", "export const other = 1")
        for path in ("other.ts", "common.ts"):
            self.save(path)
            with self.subTest(committed=path):
                self.assertEqual(self.peers("east"), [("west", "delete-in-progress")])

    def test_the_author_of_an_edit_learns_that_the_file_was_removed(self):
        for path, integrated in (("integrated.ts", True), ("pending.ts", False)):
            with self.subTest(path):
                self.hook("west", "export const total = 1", path=path)
                if integrated:
                    self.save(path)
                (self.root / path).unlink()
                self.hook("east", path=path, delete=True)
                self.assertEqual(self.peers("west", path), [("east", "delete-in-progress")])
                put(self.root, "other.ts", "// " + path)
                self.commit(self.root)
                self.assertEqual(self.peers("west", path), [("east", "delete-in-progress")])

    def test_the_first_commit_of_a_project_takes_earlier_edits(self):
        self.root = self.tmp / "fresh"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "main")
        for session in ("west", "east"):
            self.hook(session, "export const total = 1")
        self.assertEqual(self.peers("east"), [WEST])
        self.commit(self.root)
        self.assertEqual(self.peers("east"), [])

    def test_a_linked_worktree_is_checked_without_opening_it(self):
        other = self.tree()
        for session in ("west", "east"):
            put(other, "common.ts", "export const total = 1")
            handle("codex", event(other, "codex", session, path="common.ts"))
        self.commit(other)
        with self.store() as db, patch("workmesh.service.Repo") as opened:
            work = [n for n in report(db, quick=True)["work"] if n["kind"] == "session"]
        self.assertEqual([n["files"] for n in work], [{"common.ts": "committed"}] * 2)
        opened.assert_not_called()

    def test_git_is_asked_once_and_only_when_an_edit_could_retire(self):
        def commands():
            with self.store() as db, patch.object(plumbing, "git", wraps=plumbing.git) as run:
                feedback(db, actor_id(db.repo, "codex", "east"))
            return [call.args[1] for call in run.call_args_list]

        self.plan("east", "north")
        put(self.root, "common.ts", "export const total = 1")
        self.commit(self.root)
        self.assertEqual(commands(), [])
        for session in ("west", "east"):
            self.hook(session, "export const total = 2")
        self.assertEqual(commands(), [])
        put(self.root, "other.ts", "export const other = 1")
        self.save("other.ts")
        self.assertEqual(len(commands()), 1)
        self.assertEqual(commands(), [])
        self.save("common.ts")
        self.assertLessEqual(len(commands()), 3)
        self.assertEqual(commands(), [])

    def test_the_history_query_never_launches_a_configured_program(self):
        for session in ("west", "east"):
            self.hook(session, "export const total = 1")
        launched = self.tmp / "launched"
        program = put(
            self.tmp,
            "signer",
            f"#!/bin/sh\ntouch '{launched}'\n"
            "printf '%s\\n' '-----BEGIN PGP SIGNATURE-----' '-----END PGP SIGNATURE-----'\n"
            "printf '\\n[GNUPG:] SIG_CREATED \\n' >&2\n",
        )
        program.chmod(0o755)
        git(self.root, "config", "gpg.program", str(program))
        git(self.root, "config", "log.showSignature", "true")
        git(self.root, "add", "--", "common.ts")
        git(self.root, "commit", "-qS", "-m", "signed")
        launched.unlink()  # Signing ran it, so the setting is in use.
        self.assertEqual(self.peers("east"), [])
        self.assertFalse(launched.exists())

    def test_a_failed_check_keeps_the_warning(self):
        for session in ("west", "east"):
            self.hook(session, "export const total = 1")
        self.assertEqual(self.peers("east"), [WEST])
        self.commit(self.root)
        with patch.object(Repo, "committed", side_effect=GitError("unavailable")):
            self.assertEqual(self.peers("east"), [WEST])
        with patch.object(Store, "cache", side_effect=sqlite3.OperationalError("locked")):
            self.assertEqual(self.peers("east"), [WEST])
        self.assertEqual(self.peers("east"), [])
