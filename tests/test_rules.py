import json

from support import Project, put

from workmesh.git import Repo
from workmesh.service import feedback, publish, report
from workmesh.state import Store


class Rules(Project):
    def setUp(self):
        super().setUp()
        self.doc = "docs/current/ship.md"
        self.data = "# Shipping\n## Current rule\nshipping.send=manual\nAfter human review.\n## Other\nThis is unrelated.\n"
        put(self.root, self.doc, self.data)
        self.commit(self.root)
        self.db = Store(Repo(self.root))
        self.addCleanup(self.db.close)

    def test_conflict_survives_out_of_section_edits_and_expires_inside_section(self):
        a = publish(self.db, "codex", "main", source=self.doc, decide={"shipping.send": "manual"})["id"]
        b = publish(self.db, "codex", "peer", use={"shipping.send": "auto"})["id"]
        case = feedback(self.db, a)[0]["case"]
        put(self.root, self.doc, "# Change\n\n" + self.data.replace("unrelated", "unrelated to this"))
        for actor in (a, b):
            current = feedback(self.db, actor)[0]
            self.assertEqual((current["code"], current["case"]), ("decision-mismatch", case))
        self.assertEqual(next(x for x in self.db.declarations() if x["actor"] == a)["line"], 5)
        put(self.root, self.doc, self.data.replace("human review", "two reviews"))
        for actor in (a, b):
            change = feedback(self.db, actor)[0]
            self.assertEqual(change["code"], "source-review")
            self.assertNotIn("case", change)

    def test_ignored_code_cannot_define_an_assignment_but_invalidates_its_section(self):
        detail = self.data.replace(
            "After human review.", "After human review.\n~~~\nshipping.send=auto\n~~~"
        )
        put(self.root, self.doc, detail)
        publish(self.db, "codex", "main", source=self.doc, decide={"shipping.send": "manual"})
        self.assertEqual(self.db.declarations()[0]["validity"], "current")
        put(self.root, self.doc, detail.replace("=auto", "=deferred"))
        self.assertEqual(self.db.declarations()[0]["validity"], "source-changed")

    def test_proposal_or_use_cannot_silently_override_a_written_rule(self):
        with self.assertRaises(ValueError):
            publish(self.db, "codex", "x", source=self.doc, decide={"shipping.send": "auto"})
        b = publish(self.db, "codex", "b", source=self.doc, propose={"shipping.send": "auto"})["id"]
        alert = feedback(self.db, b)[0]
        self.assertEqual(alert["code"], "source-rule")
        self.assertIn(self.doc, alert["files"])
        self.assertNotIn("manual", json.dumps(alert))
        self.assertNotIn("case", alert)

    def test_inspecting_a_topic_contrasts_the_local_rule_without_surfacing_its_value(self):
        b = publish(self.db, "codex", "b", use={"shipping.send": "auto"})["id"]
        self.assertFalse(feedback(self.db, b))
        r = report(self.db, b, quick=True, topic="shipping.send")
        items = [x for x in r["alerts"] if x["code"] == "source-rule"]
        self.assertEqual([(i["files"], i["line"]) for i in items], [([self.doc], 3)])
        self.assertNotIn("manual", json.dumps(r))
        self.assertIn("source-rule", str(report(self.db, b, deep=True)))
        self.db.configure({"exclude": [self.doc]})
        self.assertNotIn("source-rule", str(report(self.db, b, deep=True)))
        self.assertNotIn("source-rule", str(report(self.db, b, topic="shipping.send")))

    def test_retired_invalid_expired_and_proposed_scopes_never_become_authority(self):
        for bad in [
            "# Propuesta\nshipping.send=auto",
            "# Decisión anulada\nshipping.send=auto",
            "# Historical\n## Nested\nshipping.send=auto",
            "# Ejemplos\nshipping.send=auto",
            "shipping.send=auto @until 2021-02-01",
            "shipping.send=auto @until 2026-02-30",
            "shipping.send=manual\nshipping.send=auto",
        ]:
            with self.subTest(bad=bad):
                put(self.root, self.doc, bad)
                with self.assertRaises(ValueError):
                    publish(self.db, "codex", "x", source=self.doc, decide={"shipping.send": "auto"})

    def test_markdown_scopes_expiry_and_inline_examples(self):
        from workmesh.rules import rules

        def status(text):
            return [r.status for r in rules(text.encode()).get("mode", [])]

        for title in (
            "# Ejemplos de uso",
            "## Retired <!-- issue -->",
            "## History: old",
            "### Archive - April",
            "## Reglas sustituidas por un nuevo acuerdo",
            "# Examples of use",
        ):
            with self.subTest(title=title):
                self.assertEqual(status(title + "\nmode=bad"), ["retired"])
        for title in ("# Draft: Important", "## Propuesta de contrato", "## Proposed rules / demo"):
            self.assertEqual(status(title + "\nmode=v3"), ["proposed"])
        self.assertEqual(status("# Archivo\nmode=manual"), ["current"])
        self.assertEqual(status("```x```\nmode=active"), ["current"])
        self.assertEqual(status("`mode=revisar @until 2099-01-02`"), ["current"])
        self.assertEqual(status("`mode=revisar` @until 2099-01-02"), ["current"])
        self.assertEqual(status("`mode=revisar @until 2000-01-02`"), ["expired"])
        self.assertEqual(status("<!--\nmode=secret\n-->\nmode=visible"), ["current"])

    def test_documentary_reference_is_not_a_mandatory_format(self):
        put(self.root, self.doc, "Human explanation without a structured key.\n")
        publish(self.db, "codex", "x", source=self.doc, decide={"shipping.send": "auto"})
        self.assertEqual(self.db.declarations()[0]["validity"], "current")
        put(self.root, self.doc, "A new explanation.\n")
        self.assertEqual(self.db.declarations()[0]["validity"], "source-changed")
