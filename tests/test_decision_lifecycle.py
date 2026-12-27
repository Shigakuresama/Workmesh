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

    def test_original_participant_can_object_after_a_commit_without_reviving_the_answer(self):
        a, b, case, _ = self.answered()
        put(self.root, "other.py", "pass\n")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            result = discuss(db, b, case, concern="Mobile still needs v2")
            self.assertEqual(result["next"], "contested")
            self.assertNotIn("answer", result)
            self.assertIn("Mobile still needs v2", db.inbox(a)[0]["body"])
            self.assertEqual(feedback(db, a)[0]["next"], "contested")
            with self.assertRaises(ValueError):
                discuss(db, a, case, reopen=True)

    def test_answer_can_be_contested_after_an_edit_but_not_by_a_new_participant(self):
        a, b = [publish(self.db, "codex", name, paths=["common.ts"])["id"] for name in ("one", "two")]
        case = feedback(self.db, a)[0]["case"]
        discuss(self.db, a, case)
        discuss(self.db, a, case, "Retire the old field")
        put(self.root, "common.ts", "export const price = 1")
        newcomer = publish(self.db, "claude", "new", paths=["common.ts"])["id"]
        current = feedback(self.db, b)[0]["case"]
        self.assertNotEqual(case, current)
        with self.assertRaises(ValueError):
            discuss(self.db, newcomer, current, concern="New session")
        result = discuss(self.db, b, current, concern="Client still needs the old field")
        self.assertEqual(result["next"], "contested")
        self.assertNotIn("answer", result)
        self.assertFalse(self.db.inbox(newcomer))
        self.assertEqual(feedback(self.db, newcomer)[0]["next"], "contested")

    def test_a_replaced_task_does_not_receive_a_stale_objection(self):
        a, b, c = [
            publish(self.db, "codex", v, propose={"ship": v})["id"] for v in ("manual", "auto", "batch")
        ]
        case = feedback(self.db, a)[0]["case"]
        discuss(self.db, a, case)
        discuss(self.db, a, case, "Only send on confirmation")
        publish(self.db, "codex", "batch", replace=True, propose={"ship": "batch"})
        before = self.db.inbox(c)
        current = feedback(self.db, b)[0]["case"]
        with self.assertRaises(ValueError):
            discuss(self.db, c, current, concern="Not an original participant")
        discuss(self.db, b, current, concern="Keep the existing workflow")
        self.assertEqual(self.db.inbox(c), before)

    def test_unresolved_objection_survives_departure_of_the_asker(self):
        a, b, c = [
            publish(self.db, "codex", v, propose={"ship": v})["id"] for v in ("manual", "auto", "batch")
        ]
        case = feedback(self.db, a)[0]["case"]
        discuss(self.db, a, case)
        discuss(self.db, a, case, "Only send on confirmation")
        discuss(self.db, c, case, concern="Check the scheduled batch")
        self.db.update(a, "codex", status="done")
        current = feedback(self.db, b)[0]
        self.assertEqual(current["next"], "contested")
        self.assertEqual(discuss(self.db, b, current["case"])["next"], "contested")
        with self.assertRaises(ValueError):
            discuss(self.db, b, current["case"], "Ignore the other answer")
        with self.assertRaises(ValueError):
            discuss(self.db, c, current["case"], reopen=True)
        self.db.db.execute("UPDATE sessions SET seen=seen-1860 WHERE id IN (?,?)", (b, c))
        for plan in ("auto", "batch"):
            publish(self.db, "codex", plan, status="active", propose={"ship": plan})
        renewed = feedback(self.db, b)[0]
        self.assertEqual(renewed["next"], "contested")
        self.assertNotIn("answer", renewed)
        self.assertEqual(discuss(self.db, c, renewed["case"])["next"], "contested")

    def test_replacing_every_original_task_releases_a_dispute_without_erasing_mail(self):
        a, b, case, _ = self.answered()
        discuss(self.db, b, case, concern="Keep the first contract")
        earlier = self.db.inbox(b)
        objection = self.db.inbox(a)
        publish(self.db, "codex", "server", replace=True, provide={"ship": "v4"})
        self.assertEqual(feedback(self.db, b)[0]["next"], "contested")
        publish(self.db, "claude", "ui", replace=True, use={"ship": "v5"})
        current = feedback(self.db, a)[0]
        self.assertNotEqual(current["case"], case)
        self.assertEqual(current["next"], "clarify")
        self.assertNotIn("answer", current)
        self.assertEqual(discuss(self.db, a, current["case"])["next"], "ask")
        self.assertEqual(discuss(self.db, b, current["case"])["next"], "pending")
        self.assertEqual(self.db.inbox(b), earlier)
        self.assertEqual(self.db.inbox(a), objection)

    def test_renewing_both_idle_plans_does_not_drop_an_objection(self):
        a, b, case, _ = self.answered()
        discuss(self.db, b, case, concern="Keep the first contract")
        self.db.db.execute("UPDATE sessions SET seen=seen-1860")
        publish(self.db, "codex", "server", provide={"ship": "v1"}, status="active")
        publish(self.db, "claude", "ui", use={"ship": "v2"}, status="active")
        current = feedback(self.db, b)[0]
        self.assertNotEqual(current["case"], case)
        self.assertEqual(current["next"], "contested")
        self.assertEqual(discuss(self.db, a, current["case"])["next"], "contested")
        with self.assertRaises(ValueError):
            discuss(self.db, b, current["case"], reopen=True)

    def test_reopening_terminals_preserves_an_objection_until_the_last_task_changes(self):
        a, b, case, _ = self.answered()
        discuss(self.db, b, case, concern="Keep the first contract")
        for actor, client in ((a, "codex"), (b, "claude")):
            self.db.update(actor, client, event="SessionEnd")
            self.db.update(actor, client, event="SessionStart")
        self.assertEqual(feedback(self.db, b)[0]["next"], "contested")
        publish(self.db, "codex", "server", replace=True, provide={"ship": "v4"})
        self.db.db.execute("UPDATE sessions SET seen=seen-1860 WHERE id=?", (b,))
        publish(self.db, "claude", "ui", status="active", use={"ship": "v2"})
        self.assertEqual(feedback(self.db, b)[0]["next"], "contested")
        publish(self.db, "claude", "ui", replace=True, use={"ship": "v3"})
        self.assertEqual(feedback(self.db, b)[0]["next"], "clarify")

    def test_renewed_participants_can_still_object_but_cannot_repeat_the_question(self):
        a, b, case, expires = self.answered()
        with patch("workmesh.coordination.time.time", return_value=expires + 60):
            publish(self.db, "codex", "server", status="active", provide={"ship": "v1"})
            publish(self.db, "claude", "ui", status="active", use={"ship": "v2"})
            current = feedback(self.db, b)[0]
            self.assertNotEqual(current["case"], case)
            self.assertEqual(current["next"], "recheck")
            self.assertEqual(discuss(self.db, a, current["case"])["next"], "recheck")
            result = discuss(self.db, b, current["case"], concern="Still need v2")
            self.assertEqual(result["next"], "contested")
            self.assertIn("Still need v2", self.db.inbox(a)[0]["body"])

    def test_closed_sessions_cannot_claim_a_clean_result(self):
        from workmesh.report import text_status

        a, b, _, _ = self.answered()
        self.db.update(a, "codex", event="SessionEnd")
        self.db.update(b, "claude", status="done")
        for actor in (a, b):
            result = report(self.db, actor, quick=True)
            self.assertTrue(result["partial"])
            self.assertTrue(result["renew_plan"])
            self.assertNotIn("Sin coincidencias en la muestra analizada", text_status(result))

    def test_new_fields_for_the_same_endpoint_keep_one_pending_question(self):
        from workmesh.snapshot import describe
        from workmesh.state import actor_id

        route = "app.get('/api/orders', h); res.json({%s})"
        put(self.root, "api.ts", route % "id:1, price:2, qty:3")
        put(self.root, "mobile.ts", "const data = fetch('/api/orders'); view(data.price, data.qty)")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            a, b = (actor_id(db.repo, "codex", name) for name in ("api", "mobile"))
            put(self.root, "api.ts", route % "id:1, qty:3")
            db.update(a, "codex", files=describe(db, ["api.ts"]))
            db.update(b, "codex", files=describe(db, ["mobile.ts"]))

            def issue(who):
                return next(h for h in feedback(db, who) if h["code"] == "api-field-removed")

            case = issue(a)["case"]
            self.assertEqual(discuss(db, a, case)["next"], "ask")
            put(self.root, "api.ts", route % "id:1")
            db.update(a, "codex", files=describe(db, ["api.ts"]))
            current = issue(b)["case"]
            self.assertNotEqual(current, case)
            self.assertEqual(discuss(db, b, current)["next"], "pending")
            self.assertEqual(discuss(db, a, current, "Retain both")["next"], "answered")

    def test_idle_focus_cannot_report_a_clean_result_or_silently_revive(self):
        from workmesh.report import compact, text_status

        a, b, _, _ = self.answered()
        self.db.db.execute("UPDATE sessions SET seen=seen-1860 WHERE id=?", (a,))
        before = self.db.get(a)
        result = report(self.db, a, quick=True)
        self.assertTrue(result["partial"])
        self.assertTrue(compact(result)["renew_plan"])
        self.assertIn("Renueva el plan", text_status(result))
        self.assertNotIn("Sin coincidencias en la muestra analizada", text_status(result))
        self.assertEqual(self.db.get(a), before)
        self.assertFalse(report(self.db, b, quick=True).get("renew_plan"))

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
