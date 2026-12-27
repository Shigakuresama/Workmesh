import json
import unittest

from workmesh.signals import analyse, delta, imports_path, normalized_route


class SignalTest(unittest.TestCase):
    def test_route_consumer_and_schema(self):
        s = analyse(
            "src/Order.tsx", b"const data=await fetch('/api/orders/123?expand=true'); view(data.amount)"
        )
        p = analyse(
            "src/routes.ts", b"app.get('/api/orders/:id', handler); res.json({total: item.price})"
        )
        self.assertIn("GET /api/orders/{}", s["calls"])
        self.assertIn("amount", s["reads"])
        self.assertIn("GET /api/orders/{}", p["routes"])
        self.assertIn("total", p["responses"])
        self.assertEqual(normalized_route("/api/orders/[id]"), "/api/orders/{}")
        self.assertIn(
            "GET /api/orders/{}",
            analyse("app/api/orders/[order]/route.ts", b"export async function GET(req) {}")["routes"],
        )
        self.assertEqual(
            analyse("ui.jsx", b"fetch('/api/items', {method: 'POST'})")["calls"], ["POST /api/items"]
        )

    def test_ambiguous_feature_folder_is_distinct_from_reserved_test_data(self):
        source = b"app.get('/api/fixtures/next', handler)"
        self.assertEqual(
            analyse("src/sports/fixtures/next.ts", source)["routes"], ["GET /api/fixtures/next"]
        )
        for path in (
            "src/sports/fixtures/next.test.ts",
            "test/fixtures/next.ts",
            "__mocks__/api.ts",
            "pkg/__fixtures__/data.ts",
            "mocks/next.ts",
            "pkg/testdata/example.ts",
        ):
            with self.subTest(path=path):
                self.assertNotIn("GET /api/fixtures/next", analyse(path, source).get("routes", []))

    def test_only_test_declarations_in_code_mark_a_nameless_suite(self):
        path = "tests/summary.ts"
        for content in [
            b"\n" * 4000 + b"\tit('works',()=>{})",
            b"import 'lib'; test.only('case',()=>{})",
        ]:
            self.assertTrue(analyse(path, content).get("test_declaration"))
        for content in [
            b"\n" * 4000 + b"// test('comment',()=>{})",
            b"""const text = "it('text',()=>{})" """,
            b"export function setup() {}",
        ]:
            self.assertFalse(analyse(path, content).get("test_declaration"))

    def test_transitive_sources(self):
        m = analyse("src/view/use.ts", b"import {readOrder as order} from '../domain/order'; order()")
        self.assertIn("readOrder", m["uses"])
        self.assertTrue(imports_path("src/view/use.ts", m["imports"], "src/domain/order.ts"))
        self.assertFalse(imports_path("src/view/use.ts", m["imports"], "other/order.ts"))
        p = analyse("shop/cart.py", b"from .models import Cart\nimport shared.money as currency\n")
        self.assertIn("Cart", p["uses"])
        self.assertTrue(imports_path("shop/cart.py", p["imports"], "shop/models.py"))
        self.assertTrue(imports_path("shop/cart.py", p["imports"], "shared/money.py"))

    def test_delta_and_no_raw_text(self):
        prev = analyse(
            "o.ts",
            b"export interface Order { id: number; price: number }\n"
            b"export function oldName(user: string) { return user }",
        )
        after = analyse(
            "o.ts",
            b"export interface Order { id: string; total: number }\n"
            b"const x='CUSTOMER-PRIVATE-DATA'; // app.get('/fake', bad)",
        )
        diff = delta(after, prev)
        self.assertIn("oldName", diff["removed"])
        self.assertIn("Order", diff["changed"])
        self.assertNotIn("CUSTOMER-PRIVATE-DATA", json.dumps(after))
        self.assertFalse(after["routes"])
        stable = analyse(
            "o.ts",
            b"export interface Order { id: number; price: number }\n"
            b"export function oldName(user: string) { return user.toLowerCase() }",
        )
        self.assertFalse(delta(stable, prev)["changed"])

    def test_sql_and_packages(self):
        self.assertIn(
            "orders", analyse("migration.sql", b"ALTER TABLE public.orders DROP COLUMN tax;")["schema"]
        )
        self.assertIn(
            "orders", analyse("src/svc.ts", b"return db.from('orders').select('tax');")["tables"]
        )
        self.assertIn(
            "shop-sdk", analyse("ui/package.json", b'{"dependencies":{"shop-sdk":"2.0"}}')["deps"]
        )
        self.assertIn(
            "shop-sdk", analyse("index.ts", b"import {cart} from 'shop-sdk/cart';")["packages"]
        )
        py = analyse(
            "server.py", b"@app.get('/orders/{oid}')\ndef read_order(oid: str):\n return {'total': 3}\n"
        )
        self.assertIn("GET /orders/{}", py["routes"])
        self.assertIn("read_order", py["exports"])
        self.assertIn("total", py["responses"])

    def test_other_stacks_and_duplicate_fingerprint(self):
        for name, text, symbol in [
            ("main.go", "func LoadProfile(id int) string { return lookup(id) }", "LoadProfile"),
            ("main.rs", "pub fn read_order(id: u32) -> Order {}", "read_order"),
            ("app.kt", "data class Purchase(val id: Int)", "Purchase"),
            ("App.swift", "public struct Profile {}", "Profile"),
            ("Card.java", "public class Card {}", "Card"),
            ("view.rb", "def load_data(id)\n lookup(id)\nend", "load_data"),
        ]:
            self.assertIn(symbol, analyse(name, text.encode())["exports"])
        body = b"(value: string) { return value.trim().toLowerCase().replace(/ /g, '-'); }"
        a = analyse("a.ts", b"export function normalizeSKU" + body)
        b = analyse("b.ts", b"export function cleanLabel" + body)
        self.assertTrue(set(a["logic"]) & set(b["logic"]))
        self.assertFalse(analyse("empty.ts", b"function helper() {}")["logic"])

    def test_redact_literals_commented_code_and_unknowns(self):
        meta = analyse("x.ts", b"/* app.get('/api/no', fn) */ fetch('/api/items?api_key=SECRET');")
        self.assertNotIn("SECRET", json.dumps(meta))
        self.assertNotIn("no", " ".join(meta["routes"]))
        self.assertFalse(analyse("demo.ts", b"x\0binary"))
        self.assertFalse(analyse("a.pdf", b"app.get('/api/no', fn)"))

    def test_partial_parse_cannot_prove_a_removal_or_a_new_interface(self):
        valid = analyse(
            "service.py", b"@app.get('/api/cart')\ndef list_items():\n    return {'price': 1}\n"
        )
        broken = analyse("service.py", b"@app.get('/api/cart')\ndef list_items(")
        self.assertTrue(broken["partial"])
        diff = delta(broken, valid)
        self.assertFalse(diff["removed"])
        self.assertFalse(diff["lost_routes"])
        self.assertFalse(diff["lost_responses"])
        restored = delta(valid, broken)
        self.assertTrue(restored["partial"])
        self.assertFalse(restored["added"])
        self.assertFalse(restored["added_routes"])
        self.assertIn("list_items", delta({}, valid)["removed"])

    def test_unfinished_or_truncated_manifest_is_not_dependency_removal(self):
        prev = analyse("package.json", b'{"dependencies":{"sdk":"1.0"}}')
        broken = analyse("package.json", b'{"dependencies": {"sdk": ')
        self.assertTrue(broken["partial"])
        self.assertFalse(delta(broken, prev)["changed_deps"])
        manifest = {"dependencies": {f"sdk{i}": "2" for i in range(392)}}
        limited = analyse("package.json", json.dumps(manifest).encode())
        self.assertTrue(limited["partial"])
        self.assertLessEqual(len(limited["deps"]), 384)
