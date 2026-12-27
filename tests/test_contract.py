from contextlib import closing

from support import Project, put

from workmesh.git import Repo
from workmesh.impact import impact
from workmesh.signals import analyse, delta
from workmesh.state import Store


class ContractTest(Project):
    def findings(self, name):
        with closing(Store(Repo(self.root))) as db:
            return impact(db, [name], deep=True)["findings"]

    def test_star_and_named_reexports_traced_to_consumer(self):
        put(self.root, "sdk/index.ts", "export * from '../common'")
        put(self.root, "sdk/bridge.ts", "export type {Order as Invoice} from './index.js'")
        put(self.root, "web/view.ts", "import type {Invoice as Bill} from '../sdk/bridge'")
        put(self.root, "web/misc.ts", "import {Something} from '../sdk/bridge'")
        self.commit(self.root)
        put(self.root, "common.ts", "export type Value = {newId: number}")
        hits = self.findings("common.ts")
        broken = [h["files"][-1] for h in hits if h["code"] == "export-removed"]
        self.assertIn("web/view.ts", broken)
        self.assertIn("sdk/bridge.ts", broken)
        self.assertNotIn("web/misc.ts", broken)

    def test_nested_response_and_spread_are_not_evidence_of_a_removed_field(self):
        start = "app.get('/items', h); res.json("
        api = put(self.root, "server.ts", start + "{price: 1})")
        put(self.root, "user.ts", "const data=fetch('/items'); show(data.price)")
        self.commit(self.root)
        for body in ("{price: 2, extra:{foo:true}})", "{...item})", "{price: 2, unfinished:{", "item)"):
            with self.subTest(body=body):
                api.write_text(start + body)
                self.assertFalse(self.findings("server.ts"))

    def test_multi_route_association_and_neighboring_fetch_methods(self):
        name = "src/app/(catalog)/api/items/[id]/route.ts"
        get = "export function GET() {return Response.json({price:1, meta:{id:2}})}\n"
        post = "export function POST() {return Response.json({price:2})}\n"
        api = put(self.root, name, get + post)
        put(self.root, "a.ts", "const data=fetch('/api/items/9'); console.log(data.price)")
        put(
            self.root,
            "b.ts",
            "const data=fetch('/api/items/7',{method:'POST'}); console.log(data.price)",
        )
        self.commit(self.root)
        api.write_text(get.replace("price:", "amount:") + post)
        hits = self.findings(name)
        self.assertEqual([h["files"][-1] for h in hits if h["code"] == "api-field-removed"], ["a.ts"])
        both = analyse("view.ts", b"fetch('/a'); fetch('/b', {method:'POST'});")
        self.assertEqual(both["calls"], ["GET /a", "POST /b"])

    def test_multiline_signature_and_local_body_changes(self):
        start = b"export function apply(\n  cents: number,\n  mode: string\n) {return cents + 2}"
        first = analyse("pay.ts", start)
        after = analyse("pay.ts", start.replace(b"mode: string", b"mode: number"))
        self.assertEqual(delta(after, first)["changed"], ["apply"])
        body = analyse("pay.ts", start.replace(b"+ 2", b"* 4"))
        self.assertEqual(delta(body, first)["changed"], [])

    def test_multiline_type_literals_change_without_leaking_the_value(self):
        order = b"export type Mode = 'InternalPlanValue' | 'ExternalPlanValue'"
        first = analyse("types.ts", order)
        second = analyse("types.ts", order.replace(b"External", b"Future"))
        self.assertNotIn("InternalPlanValue", str(first))
        self.assertEqual(delta(second, first)["changed"], ["Mode"])

    def test_python_private_method_is_not_a_top_level_function(self):
        put(
            self.root,
            "lib.py",
            "class Old:\n    def quote(self):\n        pass\ndef quote(x):\n    return x\n",
        )
        put(self.root, "ui.py", "from lib import quote\nprint(quote(1))")
        self.commit(self.root)
        put(self.root, "lib.py", "class Old:\n    def quote(self):\n        pass\n")
        self.assertEqual([h["code"] for h in self.findings("lib.py")], ["export-removed"])

    def test_reexported_python_module_is_limited_to_the_member_actually_called(self):
        mod = put(self.root, "pkg/events.py", "def submit(value): pass\ndef ping(): pass\n")
        put(self.root, "pkg/__init__.py", "from . import events as orders\n")
        put(self.root, "checkout.py", "from pkg import orders as purchase\npurchase.submit(1)\n")
        put(self.root, "metrics.py", "import pkg as service\nservice.orders.submit(2)\n")
        put(self.root, "health.py", "from pkg import orders\norders.ping()\n")
        put(self.root, "model.py", "import unrelated\nunrelated.orders.submit(1)\n")
        self.commit(self.root)
        mod.write_text("def ping(): pass\n")
        hits = self.findings("pkg/events.py")
        self.assertEqual(
            sorted(h["files"][-1] for h in hits if h["code"] == "export-removed"),
            ["checkout.py", "metrics.py"],
        )

    def test_next_handler_with_arrow_in_return_annotation(self):
        page = "app/api/pay/route.ts"
        earlier = b"export function POST(): Promise<{cb: () => void}> { return Response.json({price: 2}) }\nexport function GET(){return Response.json({price: 3})}"
        difference = delta(
            analyse(page, earlier.replace(b"price: 2", b"total: 2")), analyse(page, earlier)
        )
        self.assertEqual(difference["lost_fields"], {"POST /api/pay": ["price"]})
