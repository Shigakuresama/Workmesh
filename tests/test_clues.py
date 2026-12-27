"""Weak clues lead to a targeted check without summoning a human or ordering branches."""

from unittest.mock import patch

from support import Project
from test_hooks import event

from workmesh.analysis import compare, evaluate
from workmesh.git import Repo
from workmesh.hook import handle
from workmesh.service import feedback, publish
from workmesh.state import Store


def node(idx, title="", role="use", key=None, value=None, validity="current"):
    claim = {"kind": role, "name": key, "value": value, "validity": validity}
    return {
        "id": idx,
        "kind": "session",
        "title": title,
        "files": {},
        "phase": "active",
        "claims": [claim] if key else [],
    }


class Clues(Project):
    def test_consumer_disagreement_and_similar_labels_are_not_provider_contracts(self):
        a = node("a", key="invoice.save", value="draft")
        for change, code in [
            ({"key": "invoice.save", "value": "send"}, "consumer-review"),
            ({"key": "invoice.guardar", "role": "decide", "value": "send"}, "key-review"),
            ({"key": "invoice.save", "role": "decide", "value": "draft-only"}, "wording-review"),
            ({"key": "invoice.save", "role": "decide", "value": "only-draft"}, "wording-review"),
            ({"key": "returns.guardar", "role": "decide", "value": "send"}, None),
            ({"key": "invoice.save", "value": "draft"}, None),
            ({"key": "invoice.guardar", "value": "send", "validity": "source-changed"}, None),
            ({"key": "invoice.save", "value": "send", "validity": "head-changed"}, "consumer-review"),
        ]:
            b = node("b", **change)
            for pair in [(a, b), (b, a)]:
                with self.subTest(change=change):
                    hits = evaluate(list(pair))["alerts"]
                    self.assertEqual([h["code"] for h in hits], [code] if code else [])
                    if hits:
                        self.assertEqual(hits[0]["severity"], "info")
                        self.assertIsNone(hits[0]["provider"])
        for value in ["only-draft", "draft", "v3"]:
            hit = compare(a, node("p", key="invoice.save", role="provide", value=value))[0]
            self.assertEqual(hit["code"], "contract" if value == "draft" else "contract-mismatch")
        self.assertEqual(
            compare(a, node("b", key="invoice.save", role="decide", value="not-draft"))[0]["code"],
            "decision-mismatch",
        )

    def test_compatibility_set_excludes_unaffected_clients_from_an_answer(self):
        from workmesh.service import discuss, report

        db = Store(Repo(self.root))
        self.addCleanup(db.close)
        a = publish(db, "codex", "service", provide={"invoice": "v1+v2"})["id"]
        b = publish(db, "codex", "app", use={"invoice": "v1"})["id"]
        c = publish(db, "codex", "mobile", use={"invoice": "v2"})["id"]
        for who in [a, b, c]:
            self.assertEqual({v["code"] for v in feedback(db, who)}, {"contract"})
        d = publish(db, "codex", "future", use={"invoice": "v3"})["id"]
        case = report(db, a, quick=True)["alerts"][0]
        self.assertEqual(set(case["participants"]), {a, d})
        self.assertEqual(discuss(db, d, case["case"])["next"], "ask")
        discuss(db, d, case["case"], "Keep v3 behind the new endpoint")
        self.assertTrue(db.inbox(a))
        for participant in (b, c):
            self.assertFalse(db.inbox(participant))
        for offered, needed in [
            ("v1.0.0+v2", "v2"),
            ("1+2", "1"),
            ("v11+v12", "v1"),
            ("manual+auto", "manual"),
        ]:
            self.assertEqual(
                compare(
                    node("a", key="type", role="provide", value=offered),
                    node("b", key="type", value=needed),
                )[0]["code"],
                "contract-mismatch",
            )

    def test_weak_aliases_do_not_remove_meaningful_manual_qualifiers(self):
        left = node("a", key="order.submit", role="decide", value="manual")
        self.assertEqual(
            compare(left, node("b", key="orders.submit", value="auto"))[0]["code"], "key-review"
        )
        self.assertEqual(
            compare(left, node("b", key="order.submit", value="solo-manual"))[0]["code"],
            "decision-mismatch",
        )
        self.assertFalse(compare(left, node("b", key="client.submit", value="auto")))

    def test_effects_trigger_review_with_subject_and_condition_but_no_questions(self):
        pairs = [
            ("Pedir el correo solo si falta", "Preguntar el correo incluso si ya existe"),
            (
                "Reintentar cobro al volver la conexión",
                "Al volver la conexión consultar el cobro y esperar",
            ),
            ("Optimizar entrega para minimizar tiempo", "Optimizar entrega para maximizar volumen"),
            ("Request email only if missing", "Ask for email even if present"),
            ("Retry booking on reconnect", "Check booking on reconnect and wait"),
        ]
        for left, right in pairs:
            for a, b in [(left, right), (right, left)]:
                with self.subTest(left=a):
                    hits = compare(node("a", a), node("b", b))
                    self.assertEqual([h["code"] for h in hits], ["intent-clue"])
                    self.assertEqual(hits[0]["confidence"], "inferred")

    def test_independent_targets_repeatable_checks_and_complementary_actions(self):
        for a, b in [
            ("Inspeccionar el archivo antes de publicar", "Inspeccionar el archivo después de publicar"),
            ("Verificar el acceso antes de facturar", "Verificar el acceso después de facturar"),
            ("Check stock before checkout", "Check stock after checkout"),
            ("Enviar alerta al guardar recibo", "No enviar alerta al guardar presupuesto"),
            ("Listar cuentas con saldo antes del corte", "Listar facturas sin saldo después del corte"),
            ("Mostrar el día inicial sin zona", "Mostrar la zona y día final"),
            ("Solicitar teléfono solo si falta", "Pedir email incluso si consta"),
            ("Minimizar demora del lector", "Maximizar memoria del servidor"),
            ("Evitar enviar dos veces una nota", "Enviar una vez una nota"),
            ("Reintentar el cobro al conectar", "Comprobar el usuario al conectar y esperar"),
        ]:
            with self.subTest(left=a):
                self.assertEqual(compare(node("a", a), node("b", b)), [])

    @patch("workmesh.hook.schedule")
    def test_hook_only_delivers_a_private_hint_and_keeps_the_two_people_working(self, _schedule):
        db = Store(Repo(self.root))
        self.addCleanup(db.close)
        a = publish(db, "codex", "aa", use={"invoice.save": "local"}, paths=["view.py"])["id"]
        publish(db, "codex", "bb", use={"invoice.save": "send"}, paths=["other.ts"])
        item = feedback(db, a)[0]
        self.assertEqual(item["next"], "review")
        self.assertNotIn("case", item)
        result = handle("codex", event(self.root, "codex", "aa", "UserPromptSubmit"))
        self.assertIn("consumer-review", str(result))
        self.assertNotIn("systemMessage", result)
        self.assertNotIn("permissionDecision", str(result))
        self.assertNotIn(
            "consumer-review", str(handle("codex", event(self.root, "codex", "aa", "UserPromptSubmit")))
        )
