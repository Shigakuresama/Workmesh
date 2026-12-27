"""A product disagreement can exist without overlapping edits or a merge conflict."""

import json
from contextlib import closing
from unittest.mock import patch

from support import Project, put
from test_hooks import event
from test_mcp import call, init, invoke

from workmesh.git import Repo
from workmesh.hook import handle
from workmesh.report import compact, text_status
from workmesh.service import discuss, feedback, publish, report
from workmesh.state import Store


class IntentTest(Project):
    def setUp(self):
        super().setUp()
        self.db = Store(Repo(self.root))
        self.addCleanup(self.db.close)
        hook = patch("workmesh.hook.schedule")
        hook.start()
        self.addCleanup(hook.stop)

    def test_opposing_titles_in_disjoint_worktrees_are_hints_and_never_asserted_as_decisions(self):
        peer = self.tree()
        # Like each CLI or MCP call, read the linked checkout list after it changes.
        self.db = Store(Repo(self.root))
        self.addCleanup(self.db.close)
        a = publish(self.db, "codex", "left", title="Guardar sin enviar", paths=["ui/Form.ts"])["id"]
        with closing(Store(Repo(peer))) as other:
            b = publish(other, "codex", "right", title="Enviar al guardar", paths=["server/queue.py"])[
                "id"
            ]
            for db, actor in [(self.db, a), (other, b)]:
                hit = feedback(db, actor)[0]
                self.assertEqual(
                    (hit["code"], hit["confidence"], hit["next"]),
                    ("intent-review", "inferred", "inform"),
                )
                self.assertEqual(report(db, actor, deep=True)["alerts"][0]["case"], hit["case"])
            result = handle("codex", event(self.root, "codex", "left", "UserPromptSubmit"))
            self.assertIn("intención", result["systemMessage"])
            self.assertNotIn("Enviar al guardar", str(result))
            self.assertNotIn("permissionDecision", str(result))
            case = feedback(self.db, a)[0]["case"]
            self.assertEqual(discuss(self.db, a, case)["next"], "ask")
            self.assertEqual(discuss(other, b, case)["next"], "pending")
            publish(other, "codex", "right", title="Solo guardar el borrador")
            self.assertFalse(feedback(self.db, a))
            with self.assertRaises(ValueError):
                discuss(self.db, a, case, "Old answer")

    def test_language_and_negative_controls(self):
        pairs = [
            ("Guardar visita sin enviar al portal", "Enviar al portal al guardar visita", True),
            ("Save invoice without sending", "Save invoice and send", True),
            ("Delete after export", "Do not delete after export", True),
            ("Guardar factura sin enviar correo", "Enviar mensaje al guardar perfil", False),
            ("Enviar al guardar", "Enviar al guardar el pedido", False),
            ("Guardar sin enviar", "No enviar al guardar", False),
            ("Actualizar la factura", "No guardar el pedido", False),
            ("Al guardar visita conservar sin enviar", "Enviar al portal al guardar visita", True),
            ("Guardar la ficha como borrador", "Enviar la ficha al guardar", True),
            ("Guardar sin enviar", "Send when saving", True),
            ("Guardar la ficha sin perder firmas", "Guardar la ficha y conservar firmas", False),
            ("Guardar borrador sin enviar", "Guardar borrador", False),
            ("No enviar factura al guardar", "Guardar factura sin enviar", False),
            ("Save without sending", "Save without publishing", False),
            ("Guardar factura sin enviar", "Enviar informe al guardar", False),
            ("Consultar al dueño antes de la visita", "Consultar al dueño al cerrar la visita", True),
            ("Confirm before checkout", "Confirm after checkout", True),
            ("Allow export without login", "Export without required login", False),
            ("Guardar el pago como borrador", "Enviar al guardar el correo", False),
            ("Fijar el botón de guardar", "Enviar la confirmación al guardar", False),
            ("Conservar la ficha", "Eliminar la ficha", True),
            ("Preservar las fotos de la visita", "Borrar las fotos de la visita", True),
            ("Keep invoice history", "Delete invoice history", True),
            ("Conservar la ficha", "No eliminar la ficha", False),
            ("Conservar la ficha de visita", "Eliminar la ficha de pedido", False),
            ("Conservar la ficha", "Eliminar otra ficha", False),
            ("Guardar visita sin enviar al portal", "Enviar al portal al guardar recibo", False),
            ("Save invoice without sending email", "Save profile and send email", False),
            ("Save invoice without sending reminders", "Save invoice and send updates", False),
            ("Guardar factura sin enviar correo", "Enviar recibo al guardar factura", False),
            ("Guardar factura sin enviar correo", "Enviar correo al guardar factura", True),
        ]
        for left, right, expected in pairs:
            with self.subTest(left=left, right=right):
                a = publish(self.db, "claude", "west", title=left)["id"]
                publish(self.db, "claude", "east", title=right)
                self.assertEqual(
                    any(h["code"] == "intent-review" for h in feedback(self.db, a)), expected
                )

    def test_proposals_are_visible_but_do_not_overrule_a_documented_decision(self):
        put(self.root, "docs/rule.md", "An explicit confirmation is required.\n")
        publish(
            self.db,
            "claude",
            "owner",
            decide={"order.send": "manual"},
            source="docs/rule.md",
            status="done",
        )
        b = publish(self.db, "codex", "ui", propose={"order.send": "automatic"})["id"]
        hit = feedback(self.db, b)[0]
        self.assertEqual((hit["code"], hit["next"]), ("proposal", "inform"))
        self.assertNotIn("case", hit)
        self.assertIn("docs/rule.md", hit["sources"])
        result = handle("codex", event(self.root, "codex", "ui", "UserPromptSubmit"))
        self.assertIn("systemMessage", result)
        self.assertNotIn("docs/rule.md", str(result))
        put(self.root, "docs/rule.md", "Obsolete")
        # The obsolete decision cannot overrule a proposal. The agent receives
        # an internal review hint, never another human notification.
        review = feedback(self.db, b)
        self.assertEqual([(h["code"], h["next"]) for h in review], [("source-review", "review")])
        self.assertNotIn("case", review[0])
        self.assertNotIn(
            "systemMessage", handle("codex", event(self.root, "codex", "ui", "UserPromptSubmit"))
        )
        self.assertIn(
            "source-changed", {d["validity"] for d in report(self.db, b, quick=True)["declarations"]}
        )

    def test_two_live_proposals_remain_provisional_with_one_question(self):
        a = publish(self.db, "codex", "west", propose={"order.send": "manual"})["id"]
        b = publish(self.db, "claude", "east", propose={"order.send": "automatic"})["id"]
        data = report(self.db, a, quick=True)
        self.assertEqual(data["alerts"][0]["severity"], "info")
        self.assertFalse(data["order"]["review_first"])
        self.assertEqual(feedback(self.db, b)[0]["next"], "inform")
        case = feedback(self.db, a)[0]["case"]
        self.assertEqual(discuss(self.db, b, case)["next"], "ask")
        self.assertEqual(discuss(self.db, a, case)["next"], "pending")
        publish(self.db, "claude", "east", propose={"order.send": "manual"})
        self.assertFalse(feedback(self.db, b))

    def test_unique_current_decision_is_consulted_before_a_caller_with_a_proposal(self):
        a = publish(self.db, "codex", "left", decide={"order.send": "manual"}, source="common.ts")["id"]
        b = publish(self.db, "claude", "right", propose={"order.send": "automatic"})["id"]
        c = publish(self.db, "codex", "third", use={"order.send": "automatic"})["id"]
        case = feedback(self.db, b)[0]["case"]
        req = discuss(self.db, b, case)
        self.assertEqual(req["next"], "pending")
        self.assertEqual(req["asker"], a)
        self.assertTrue(req["review_source"])
        self.assertEqual(len(self.db.inbox(a)), 1)
        self.assertEqual(feedback(self.db, c)[0]["case"], case)
        self.assertEqual(discuss(self.db, c, case)["next"], "pending")
        self.assertEqual(len(self.db.inbox(a)), 1)
        self.assertEqual(feedback(self.db, a)[0]["next"], "clarify")
        with self.assertRaises(ValueError):
            discuss(self.db, a, case, "No one checked")
        self.assertEqual(discuss(self.db, a, case)["next"], "ask")
        self.assertEqual(discuss(self.db, a, case)["next"], "pending")
        reply = discuss(self.db, a, case, "Keep manual")
        self.assertEqual(reply["next"], "answered")
        self.assertEqual(len(self.db.inbox(b)), 1)
        self.assertEqual(len(self.db.inbox(c)), 1)

    def test_an_unattended_source_check_does_not_reserve_the_question_forever(self):
        publish(self.db, "codex", "left", decide={"order.send": "manual"}, source="common.ts")
        b = publish(self.db, "claude", "right", propose={"order.send": "automatic"})["id"]
        case = feedback(self.db, b)[0]["case"]
        review = discuss(self.db, b, case)
        self.assertTrue(review["review_source"])
        with patch("workmesh.coordination.time.time", return_value=review["expires"] + 1):
            self.assertEqual(discuss(self.db, b, case)["next"], "ask")

    def test_query_in_plain_language_finds_structured_decision_keys_and_ranks_them(self):
        name = "order.submit"
        put(self.root, "docs/rules.md", "## Rules\norder.submit must remain compatible")
        self.commit(self.root)
        publish(self.db, "codex", "prior", decide={name: "manual"}, source="docs/rules.md")
        publish(self.db, "claude", "next", propose={f"order.other{k}": "v2" for k in range(14)})
        data = report(self.db, quick=True, topic="order submission")
        self.assertEqual(data["references"]["matches"], [{"path": "docs/rules.md", "line": 2}])
        self.assertEqual(data["declarations"][0]["name"], name)
        self.assertNotIn("must remain compatible", str(data))

    def test_expired_review_permits_one_new_notice_on_a_relevant_event(self):
        publish(self.db, "codex", "left", decide={"order.send": "manual"}, source="common.ts")
        b = publish(self.db, "codex", "right", propose={"order.send": "automatic"})["id"]

        def prompt():
            return handle("codex", event(self.root, "codex", "right", "UserPromptSubmit"))

        self.assertIn("systemMessage", prompt())
        review = discuss(self.db, b, feedback(self.db, b)[0]["case"])
        self.assertIn("pending", str(prompt()))
        with patch("workmesh.coordination.time.time", return_value=review["expires"] + 1):
            self.assertIn("systemMessage", prompt())
            self.assertNotIn("systemMessage", prompt())

    def test_reported_branch_only_flags_a_difference_in_the_current_section(self):
        peer = self.tree("save-policy")
        put(
            peer,
            "docs/save.md",
            "## Regla sustituida\naccion.guardar=sin-envio\n## Regla vigente\naccion.guardar=enviar\n",
        )
        put(
            peer,
            "docs/send.md",
            "# Superseded rules\n### Details\naccion.guardar=old\n# Current rule\naccion.guardar=manual\n",
        )
        put(
            peer,
            "docs/archive.md",
            "# Reglas obsoletas\n~~~md\n# Current\n~~~\naccion.guardar=ignored\n",
        )
        self.commit(peer)
        with closing(Store(Repo(self.root))) as db:
            actor = publish(db, "codex", "a", propose={"accion.guardar": "enviar"})["id"]
            status = report(db, actor, peer_branches=["save-policy"], topic="accion.guardar")
            alerts = [a for a in status["alerts"] if a["code"] == "branch-rule"]
            self.assertEqual([(a["files"], a["line"]) for a in alerts], [(["docs/send.md"], 5)])
            locations = {r["path"]: r["line"] for r in status["references"]["branches"]}
            self.assertEqual(locations, {"docs/save.md": 4, "docs/send.md": 5})

    def test_reported_branch_disagrees_in_another_document_without_disclosing_its_value(self):
        from support import git

        peer = self.tree("orders-policy")
        put(peer, "docs/current/contract.md", "# Order submission\norder.submit=explicit-consent\n")
        put(peer, "docs/private.md", "order.submit=should-not-surface\n")
        self.commit(peer)
        self.db.configure({"exclude": ["docs/private.md"]})
        with closing(Store(Repo(self.root))) as db:
            actor = publish(
                db, "codex", "local", paths=["ui/Save.ts"], propose={"order.submit": "automatic"}
            )["id"]
            local = report(db, actor, branches=0, quick=True)
            self.assertFalse(local["alerts"])
            remote = report(db, actor, peer_branches=["orders-policy"], topic="order submission")
            alert = next(x for x in remote["alerts"] if x["code"] == "branch-rule")
            self.assertEqual(alert["files"], ["docs/current/contract.md"])
            self.assertEqual(
                (alert["next"], alert["confidence"], alert["line"]), ("inform", "inferred", 2)
            )
            self.assertNotIn("case", alert)
            self.assertNotIn("explicit-consent", json.dumps(remote))
            self.assertNotIn("should-not-surface", json.dumps(remote))
            citation = remote["references"]["branches"][0]
            self.assertEqual(citation["head"], git(peer, "rev-parse", "HEAD"))
            self.assertEqual(citation["line"], 1)
            self.assertIn("docs/current/contract.md:1", text_status(remote))
            self.assertFalse(remote["order"]["dependencies"])
            self.assertEqual(len(remote["sessions"]), 1)
            publish(db, "codex", "local", propose={"order.submit": "explicit-consent"})
            self.assertFalse(
                any(
                    a["code"] == "branch-rule"
                    for a in report(db, actor, peer_branches=["orders-policy"])["alerts"]
                )
            )

    def test_document_search_only_on_request_and_returns_locations_without_text(self):
        for path in ("docs/current/save.md", "docs/history/obsolete.md", "docs/private.md", "notes.md"):
            put(self.root, path, "# Rules\nSubmit ONLY after confirmation. Never print this detail.\n")
        self.commit(self.root)
        put(self.root, "docs/history/obsolete.md", "No match any more.")
        self.db.configure({"exclude": ["notes.md"]})
        with patch.object(Repo, "matching_names", side_effect=AssertionError("expensive hook scan")):
            handle("codex", event(self.root, "codex", "west", "SessionStart"))
            report(self.db, quick=True)
        data = report(self.db, quick=True, topic="submit only")
        matches = data["references"]["matches"]
        self.assertEqual([(r["path"], r["line"]) for r in matches], [("docs/current/save.md", 2)])
        self.assertNotIn("Never print", json.dumps(data))
        self.assertIn("docs/current/save.md:2", text_status(data))
        self.assertEqual(compact(data)["references"], data["references"])
        result = invoke(
            self.root,
            init() + [call("status", topic="submit only"), call("status", topic="token=unsafe")],
        )
        self.assertEqual(result[1]["result"]["structuredContent"]["references"]["matches"], matches)
        self.assertTrue(result[2]["result"]["isError"])
        self.assertNotIn("token=unsafe", str(result))

    def test_search_prioritizes_a_definition_over_many_incidental_mentions(self):
        for i in range(50):
            put(self.root, f"archive/{i}/execution-plan.md", "See receipt queue for details.")
        put(self.root, "docs/manual/receipt.md", "See receipt queue\n# Receipt queue\nRules")
        self.commit(self.root)
        found = report(self.db, quick=True, topic="receipt queue")["references"]
        self.assertTrue(found["partial"])
        self.assertEqual(found["matches"][0], {"path": "docs/manual/receipt.md", "line": 2})
        self.assertLessEqual(len(found["matches"]), 10)

    def test_declared_rule_is_retrieved_by_key_even_when_not_in_top_sessions(self):
        publish(
            self.db,
            "codex",
            "author",
            decide={"visit.submission": "manual"},
            source="common.ts",
            status="done",
        )
        for i in range(12):
            publish(self.db, "codex", str(i), provide={f"unrelated{i}": "v1"})
        result = compact(report(self.db, quick=True, topic="visit.submission"), limit=1)
        self.assertEqual(result["claims"][0]["name"], "visit.submission")
        self.assertEqual(result["claims"][0]["source"], "common.ts")
