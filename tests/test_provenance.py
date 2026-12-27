from contextlib import closing
from unittest.mock import patch

from support import Project, git, put

from workmesh import __version__
from workmesh.git import Repo
from workmesh.report import compact, text_status
from workmesh.service import publish, report
from workmesh.state import Store


class Provenance(Project):
    def test_non_default_remote_is_just_a_local_copy_with_a_commit_date(self):
        git(self.root, "checkout", "-qb", "local")
        put(self.root, "docs/current/orders.md", "order.save=manual\n")
        sha = self.commit(self.root)
        git(self.root, "update-ref", "refs/remotes/team/policy", sha)
        git(self.root, "checkout", "-q", "main")
        with closing(Store(Repo(self.root))) as db:
            actor = publish(db, "codex", "desk", use={"order.save": "send"})["id"]
            data = report(db, actor, peer_branches=["team/policy", "absent"])
            scope = compact(data)["scope"]
            self.assertEqual(scope["version"], __version__)
            self.assertFalse(scope["other_hosts_observed"])
            self.assertIn(__version__, text_status(data))
            branch, missing = scope["reported_branches"]
            self.assertEqual(branch["evidence"], "local-ref")
            self.assertEqual(missing["evidence"], "unknown")
            version = branch["versions"][0]
            self.assertEqual((version["head"], version["source"]), (sha, "remote-tracking"))
            self.assertTrue(version["compared"])
            self.assertIsNone(version["fetched_at"])
            self.assertEqual(
                version["committed_at"], int(git(self.root, "show", "-s", "--format=%ct", sha))
            )
            self.assertIn("branch-rule", [a["code"] for a in data["alerts"]])
            self.assertIn("copia local", text_status(data))
            from workmesh.service import _reported_refs

            def changed(store, peers, snapshot):
                git(self.root, "update-ref", "refs/remotes/team/policy", "HEAD")
                return _reported_refs(store, peers, snapshot)

            with patch("workmesh.service._reported_refs", side_effect=changed):
                changed_data = report(db, actor, peer_branches=["team/policy"])
            self.assertTrue(changed_data["moved"])
            self.assertNotIn("branch-rule", [a["code"] for a in changed_data["alerts"]])

    def test_two_versions_and_a_base_are_not_reported_as_live_observations(self):
        peer = self.tree("next")
        put(peer, "logic.py", "pass\n")
        self.commit(peer)
        git(self.root, "update-ref", "refs/remotes/origin/next", "HEAD")
        with closing(Store(Repo(self.root))) as db:
            data = report(db, peer_branches=["next", "main"])
            first, base = data["scope"]["reported_branches"]
            self.assertEqual(
                {r["source"] for r in first["versions"]}, {"local-branch", "remote-tracking"}
            )
            self.assertTrue(first["diverged"])
            self.assertIn("versiones", text_status(data))
            self.assertFalse(base["versions"][0]["compared"])
            self.assertFalse(data["scope"]["other_clones_observed"])
            self.assertTrue(data["partial"])
