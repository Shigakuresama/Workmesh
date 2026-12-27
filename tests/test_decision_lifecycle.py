"""Regression cases from cross-review. Never depend on an actual user profile."""

from contextlib import closing
from unittest.mock import patch

from support import Project, put

from workmesh.git import Repo
from workmesh.service import discuss, feedback, publish, report
from workmesh.state import Store


class DecisionLifecycle(Project):
    def setUp(self):
        super().setUp()
        self.db = Store(Repo(self.root))
        self.addCleanup(self.db.close)

    def answered(self):
        a = publish(self.db, "codex", "server", provide={"ship": "v1"})["id"]
        b = publish(self.db, "claude", "ui", use={"ship": "v2"})["id"]
        case = feedback(self.db, a)[0]["case"]
        self.assertEqual(discuss(self.db, a, case)["next"], "ask")
        reply = discuss(self.db, a, case, "Support both", channel="web")
        return a, b, case, reply["expires"]

    def test_commit_rechecks_an_answer(self):
        a, b, case, _ = self.answered()
        put(self.root, "other.py", "pass\n")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            hit = feedback(db, a)[0]
            self.assertEqual(hit["code"], "contract-recheck")
            self.assertEqual(hit["case"], case)
            self.assertEqual(hit["next"], "recheck")
            previous = discuss(db, b, hit["case"])
            self.assertNotIn("answer", previous)
            self.assertTrue(previous["stale"])
            self.assertEqual(discuss(db, a, case, reopen=True)["next"], "ask")
            self.assertEqual(discuss(db, a, case, "Reviewed the second revision")["next"], "answered")
            self.assertEqual(feedback(db, b)[0]["next"], "answered")
        put(self.root, "yet_another.py", "pass\n")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as latest:
            self.assertEqual(feedback(latest, a)[0]["next"], "recheck")

    def test_an_expired_uncontested_answer_can_be_reopened_after_review(self):
        self.db.configure({"ttl": 60})
        a, b, case, end = self.answered()
        with self.assertRaises(ValueError):
            discuss(self.db, b, case, reopen=True)
        with patch("workmesh.coordination.time.time", return_value=end + 1):
            self.db.db.execute("UPDATE sessions SET seen=?", (end,))
            self.assertEqual(discuss(self.db, b, case)["next"], "recheck")
            self.assertEqual(discuss(self.db, b, case, reopen=True)["next"], "ask")
            self.assertEqual(discuss(self.db, a, case)["next"], "pending")

    def test_config_and_a_replaced_plan_do_not_drop_a_live_objection(self):
        a, b, case, _ = self.answered()
        discuss(self.db, b, case, concern="Need a stable route", channel="mobile")
        self.db.configure({"guard": False, "exclude": ["private/*"]})
        self.assertEqual(feedback(self.db, b)[0]["next"], "contested")
        self.assertEqual(self.db.inbox(a)[0]["origin"]["channel"], "mobile")
        publish(self.db, "codex", "server", provide={"ship": "v1"}, replace=True)
        current = feedback(self.db, a)[0]
        self.assertEqual(current["next"], "contested")
        self.assertNotEqual(case, current["case"])
        view = discuss(self.db, b, current["case"])
        self.assertTrue(view["had_concerns"])
        self.assertNotIn("concerns", view)
        self.assertNotIn("answer", view)
        with self.assertRaises(ValueError):
            discuss(self.db, a, current["case"], reopen=True)
        publish(self.db, "codex", "server", provide={"ship": "v1+v2"})
        self.assertEqual(feedback(self.db, b)[0]["code"], "contract")

    def test_an_ignored_document_is_not_read_even_if_registered_earlier(self):
        path = "decision.md"
        put(self.root, path, "submit=manual")
        publish(self.db, "codex", "server", source=path, decide={"submit": "manual"})
        self.assertTrue(self.db.declarations())
        put(self.root, ".gitignore", "decision.md\n")
        with patch("workmesh.state.read_file", side_effect=AssertionError("private read")):
            self.assertEqual(self.db.declarations(), [])
            with self.assertRaises(ValueError):
                publish(self.db, "codex", "server", source=path, decide={"submit": "manual"})

    def test_review_an_outdated_rule_even_if_producer_has_finished_and_consumer_has_committed(self):
        path = "policy.md"
        put(self.root, path, "submit=manual")
        publish(self.db, "codex", "server", source=path, decide={"submit": "manual"})
        publish(self.db, "codex", "server", status="done")
        b = publish(self.db, "codex", "ui", use={"submit": "auto"})["id"]
        put(self.root, path, "submit=review")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            results = report(db, b, quick=True)["alerts"]
            candidate = [x for x in results if x["code"] == "source-review"]
            self.assertTrue(candidate)
            self.assertEqual(candidate[0]["next"], "review")
            self.assertNotIn("case", candidate[0])

    def test_consumers_after_committing_are_a_private_hint(self):
        a = publish(self.db, "codex", "server", use={"ship": "v1"})["id"]
        publish(self.db, "claude", "ui", use={"ship": "v2"})
        put(self.root, "other.py", "pass\n")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            hit = feedback(db, a)[0]
            self.assertEqual((hit["code"], hit["next"]), ("consumer-review", "review"))
            self.assertNotIn("case", hit)
