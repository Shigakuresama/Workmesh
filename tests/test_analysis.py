import unittest

from workmesh.analysis import compare, evaluate, graph_for, integration_order
from workmesh.signals import analyse, delta


def task(identifier, path, code="", previous="", **extra):
    meta = delta(analyse(path, code.encode()), analyse(path, previous.encode()))
    return dict(
        id=identifier,
        tree=identifier,
        phase="active",
        kind="session",
        branch=identifier,
        files={path: {"mode": "edit", "meta": meta}},
        **extra,
    )


class AnalysisTest(unittest.TestCase):
    def test_api_break_behind_different_files_and_order(self):
        front = task("ui", "web/Card.tsx", "const data = fetch('/api/orders/8'); display(data.price)")
        api = task(
            "api",
            "backend/order.ts",
            "app.get('/api/orders/:id', f); res.json({total: o.total})",
            "app.get('/api/orders/:id', f); res.json({price: o.price})",
        )
        other = task("docs", "README.md")
        result = evaluate([front, api, other])
        self.assertEqual(result["alerts"][0]["code"], "api-field-removed")
        self.assertIn("price", result["alerts"][0]["evidence"])
        self.assertEqual(result["order"]["parallel"][0], ["api", "docs"])
        self.assertEqual(result["order"]["parallel"][1], ["ui"])
        self.assertEqual(evaluate([api, front])["alerts"][0]["provider"], "api")
        self.assertEqual(evaluate([api, front], focus="ui")["alerts"][0]["severity"], "high")

    def test_unattributed_changes_are_not_a_second_agent(self):
        a, b = task("a", "new.py"), task("local", "new.py")
        a["tree"] = b["tree"]
        b["kind"] = "local"
        hit = compare(a, b)[0]
        self.assertEqual(hit["code"], "unattributed-change")
        self.assertNotEqual(hit["severity"], "high")

    def test_reuse_and_no_trivial_alerts(self):
        fn = "export function formatInvoice(serial) { return serial.trim().toLowerCase().replace(/ /g, '-'); }"
        a = task("a", "left/tools.ts", fn)
        b = task("b", "right/helpers.ts", fn.replace("formatInvoice", "printReference"))
        self.assertEqual(compare(a, b)[0]["code"], "same-logic")
        self.assertFalse(
            compare(
                task("a", "a.ts", "export function GET() {}"),
                task("b", "b.ts", "export function GET() {}"),
            )
        )
        self.assertFalse(compare(task("c", "c.ts", fn, fn), task("d", "d.ts", fn, fn)))

    def test_indirect_dependency_and_removed_export(self):
        a = task(
            "core",
            "lib/contract.ts",
            "export type Bill = { amount: number }",
            "export type Invoice = { price: number }",
        )
        b = task("app", "src/view.ts", "import {render} from './panel'; render()")
        c = task("c", "src/panel.ts", "import {Invoice} from '../lib/contract';")
        g = graph_for({p: f["meta"] for n in (a, b, c) for p, f in n["files"].items()})
        self.assertEqual(compare(a, c)[0]["code"], "export-removed")
        hit = compare(a, b, g)[0]
        self.assertEqual(hit["code"], "indirect-consumer")
        self.assertIn("src/panel.ts", hit["evidence"])

    def test_conflicting_declarations_and_precedence(self):
        a, b = task("a", "x.py"), task("b", "y.py")
        a["claims"] = [{"kind": "provide", "name": "invoice", "value": "v2", "validity": "current"}]
        b["claims"] = [{"kind": "use", "name": "invoice", "value": "v1", "validity": "current"}]
        self.assertEqual(compare(b, a)[0]["code"], "contract-mismatch")
        a["claims"][0]["validity"] = "source-changed"
        self.assertFalse(compare(a, b))
        for t in (a, b):
            t["claims"][0].update(kind="decide", validity="current")
        self.assertEqual(compare(a, b)[0]["code"], "decision-mismatch")
        a["claims"][0]["kind"] = "propose"
        self.assertEqual(compare(a, b)[0]["severity"], "info")

    def test_scope_pending_and_worktree(self):
        a = task("a", "invoice.py")
        b = task("b", "invoice.py")
        self.assertEqual(compare(a, b)[0]["code"], "same-path")
        b["tree"] = a["tree"]
        b["files"]["invoice.py"]["mode"] = "delete"
        self.assertEqual(compare(a, b)[0]["code"], "delete-in-progress")
        b["phase"] = "idle"
        self.assertFalse(evaluate([a, b])["alerts"])

    def test_schema_and_external_dependency(self):
        a = task("migration", "db/1.sql", "alter table orders drop column tax;")
        b = task("server", "src/api.ts", "db.from('orders').select('tax')")
        self.assertEqual(compare(a, b)[0]["code"], "schema-consumer")
        one = task("upgrade", "package.json", '{"dependencies":{"sdk":"3"}}')
        two = task("mobile", "index.ts", "import { Foo } from 'sdk'")
        self.assertEqual(compare(two, one)[0]["code"], "dependency-consumer")

    def test_fixtures_and_additive_migrations(self):
        server = task("api", "src/store.js", "db.from('orders').select('tax')")
        fixture = task("qa", "sql.test.mjs", "const fixture = 'alter table orders drop column price'")
        self.assertFalse(compare(fixture, server))
        benign = task("migration", "db/02.sql", "alter table orders add column state text;")
        self.assertNotEqual(compare(benign, server)[0]["severity"], "high")
        breaking = task("migration", "db/03.sql", "alter table orders drop column tax;")
        self.assertEqual(compare(breaking, server)[0]["severity"], "high")

    def test_cycle_does_not_serialize_independent_tasks(self):
        order = integration_order(["a", "b", "c", "d"], {("a", "b"), ("b", "a"), ("a", "d")})
        self.assertEqual(order["parallel"], [["c"]])
        self.assertEqual(order["unresolved"], ["a", "b", "d"])

    def test_unchanged_interface_is_not_a_merge_order_constraint(self):
        before = "export function formatInvoice(id: number) { return id }"
        after = "export function formatInvoice(id: number) { return Math.abs(id) }"
        provider = task("library", "price.ts", after, before)
        consumer = task(
            "consumer", "display.ts", "import {formatInvoice} from './price'; formatInvoice(2)"
        )
        result = evaluate([provider, consumer])
        self.assertIn("import", [h["code"] for h in result["alerts"]])
        self.assertEqual(result["order"]["dependencies"], [])
        added = task("library", "price.ts", after)
        self.assertEqual(evaluate([added, consumer])["order"]["dependencies"], [["library", "consumer"]])
