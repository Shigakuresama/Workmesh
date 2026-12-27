from contextlib import closing

from support import Project, put
from test_analysis import task

from workmesh.analysis import compare
from workmesh.git import Repo
from workmesh.impact import impact
from workmesh.signals import analyse, delta
from workmesh.state import Store


class RoutingTest(Project):
    def test_disjoint_express_mounts_and_generic_api_client(self):
        put(
            self.root,
            "app.ts",
            "import {ordersRouter} from './orders.js'; app.use('/api/orders', ordersRouter)",
        )
        api = put(
            self.root,
            "orders.ts",
            "export const ordersRouter=Router(); ordersRouter.get('/:id', h); res.json({amount:3})",
        )
        put(
            self.root,
            "ui.ts",
            "const result = await apiClient.get<Invoice>('/api/orders/8'); show(result.amount)",
        )
        put(self.root, "other.ts", "apiGet('/api/sales/8')")
        put(self.root, "client.test.ts", "import './ui'")
        self.commit(self.root)
        api.write_text(
            "export const ordersRouter=Router(); ordersRouter.get('/:id', h); res.json({total:3})"
        )
        with closing(Store(Repo(self.root))) as db:
            data = impact(db, ["orders.ts"], deep=True)
            self.assertIn("ui.ts", data["consumers"])
            self.assertNotIn("other.ts", data["consumers"])
            self.assertIn("client.test.ts", data["tests"])
            self.assertEqual([h["code"] for h in data["findings"]], ["api-field-removed"])
            api.write_text("export const ordersRouter=Router(); ordersRouter.get('/detail/:id', h)")
            self.assertEqual(impact(db, ["orders.ts"])["findings"][0]["code"], "api-route-removed")

    def test_calls_are_method_scoped(self):
        code = b"apiFetch('/api/a');apiPost('/api/order', input); const data=await api.get('/api/fees/3');fetch('/api/orders/' + id);"
        facts = analyse("client.ts", code)
        self.assertEqual(
            facts["calls"], ["GET /api/a", "GET /api/fees/{}", "GET /api/orders/{}", "POST /api/order"]
        )
        self.assertFalse(facts["routes"])

    def test_reads_bound_to_other_calls_are_not_attributed_to_api(self):
        server = task(
            "server",
            "server.ts",
            "app.get('/api/tax',h); res.json({total:1})",
            "app.get('/api/tax',h); res.json({price:1,total:1})",
        )
        client = task(
            "ui",
            "view.ts",
            "const t=await fetch('/api/tax'); log(t.total); const data=await load('/anything'); view(data.price)",
        )
        self.assertNotIn("api-field-removed", [h["code"] for h in compare(server, client)])
        destruct = task(
            "ui", "form.ts", "const { price }=await (await fetch('/api/tax')).json(); show(price)"
        )
        self.assertIn("api-field-removed", [h["code"] for h in compare(server, destruct)])

    def test_moving_route_or_reexporting_symbol_preserves_consumer(self):
        api = task("server", "old.ts", "export const moved=1", "app.get('/api/offer', h)")
        api["files"].update(task("second", "new.ts", "app.get('/api/offer', other)")["files"])
        client = task("client", "view.ts", "fetch('/api/offer')")
        self.assertNotIn("api-route-removed", [a["code"] for a in compare(api, client)])
        provider = task(
            "lib", "lib.ts", "export {Order} from './model'", "export type Order = {x:string}"
        )
        reader = task("ui", "view.ts", "import { Order } from './lib'")
        self.assertNotIn("export-removed", [a["code"] for a in compare(provider, reader)])

    def test_sql_modifiers_rpc_and_lower_risk_drop_not_null(self):
        for text, table in [
            ("create index concurrently if not exists index_tax on public.orders(tax)", "orders"),
            ("alter table only public.orders drop column tax", "orders"),
        ]:
            self.assertIn(table, analyse("one.sql", text.encode())["schema"])
        f = analyse("two.sql", b"alter table orders alter column tax drop not null")
        self.assertFalse(f["destructive"])
        self.assertIn("read_orders", analyse("load.ts", b"supabase.rpc('read_orders', input)")["tables"])

    def test_changing_method_signature_changes_public_class(self):
        start = b"export class Svc { total(id: string) { return 1 } }"
        a = analyse("svc.ts", start)
        b = analyse("svc.ts", start.replace(b"id: string", b"id: string, fee: number"))
        self.assertEqual(delta(b, a)["changed"], ["Svc"])
        self.assertFalse(delta(analyse("svc.ts", start.replace(b"return 1", b"return 2")), a)["changed"])

    def test_post_reading_json_and_local_result_aliases(self):
        name = "packages/app/src/app/api/orders/route.ts"
        prefix = (
            "export async function POST(req: Request): Promise<{price:number}> {"
            "const p = await req.json(); return Response.json({"
        )
        api = task("orders", name, prefix + "total: 3})}", prefix + "price: 3})}")
        for read in (
            "const item = await r.json(); log(item.price)",
            "const {price: previous} = await r.json(); log(previous)",
            "log((await r.json()).price)",
        ):
            ui = task("web", "client.ts", "const r=await fetch('/api/orders',{method:'POST'});" + read)
            with self.subTest(read=read):
                self.assertIn("api-field-removed", [h["code"] for h in compare(api, ui)])

    def test_unrelated_helper_and_dynamic_verb_never_prove_a_break(self):
        name = "app/api/orders/route.ts"
        text = (
            "function helper() {return {cost:1}}\nexport function GET() {"
            "const data=xs.map(x=>{return {price:x}}); return Response.json({data})}"
        )
        api = task("orders", name, text.replace("cost", "amount").replace("price", "amount"), text)
        ui = task("ui", "client.ts", "const data=fetch('/api/orders'); log(data.cost,data.price)")
        self.assertNotIn("api-field-removed", [h["code"] for h in compare(api, ui)])
        self.assertFalse(analyse("ui.ts", b"fetch('/api/orders', {method: desiredVerb})")["calls"])

    def test_python_http_return_scope_and_json_body_reader(self):
        text = (
            "@app.route('/api/orders', methods=['POST'])\n"
            "def post_order():\n    return JSONResponse({'price': 5})\n"
            "def unrelated():\n    return {'quantity': 1}\n"
        )
        seller = task("orders", "shop.py", text.replace("price", "amount"), text)
        client = task(
            "buyer", "request.py", "r = requests.post('/api/orders')\nlog(r.json()['price'])\n"
        )
        self.assertIn("api-field-removed", [h["code"] for h in compare(seller, client)])
        self.assertNotIn("quantity", seller["files"]["shop.py"]["meta"]["responses"])

    def test_mount_information_crosses_live_worktrees(self):
        from test_hooks import event

        from workmesh.hook import handle
        from workmesh.service import report
        from workmesh.state import actor_id

        put(
            self.root,
            "app.ts",
            "import {ordersRouter} from './orders'; app.use('/api/orders', ordersRouter)",
        )
        put(
            self.root,
            "orders.ts",
            "export const ordersRouter=Router(); ordersRouter.get('/:id', h); res.json({price:2})",
        )
        self.commit(self.root)
        other = self.tree()
        put(
            other,
            "orders.ts",
            "export const ordersRouter=Router(); ordersRouter.get('/:id', h); res.json({amount:2})",
        )
        put(self.root, "view.ts", "const o=await apiGet<Details>('/api/orders/123'); log(o.price)")
        with closing(Store(Repo(self.root))) as db, closing(Store(Repo(other))) as peer:
            handle("codex", event(self.root, "codex", "ui", path="view.ts"))
            handle("claude", event(other, "claude", "api", path="orders.ts"))
            ui = actor_id(db.repo, "codex", "ui")
            api = actor_id(peer.repo, "claude", "api")
            for ledger in (db, peer):
                result = report(ledger, deep=True)
                self.assertTrue(
                    any(
                        h["code"] == "api-field-removed" and {h["a"], h["b"]} == {ui, api}
                        for h in result["alerts"]
                    )
                )

    def test_wrapped_targets_are_possible_consumers_without_an_order_edge(self):
        api = task(
            "api",
            "server.ts",
            "app.post('/orders',h); res.json({fee: 1})",
            "app.post('/orders',h); res.json({sum: 1})",
        )
        for code in (
            "const x=await fetch(withFilters('/orders', state), {method:'POST'}); show(x.sum)",
            "const path=addContext('/orders',a); fetch(path,{method:'POST'})",
            "fetchPayment('/orders', { method: 'POST' })",
        ):
            hits = compare(api, task("client", "ui.ts", code))
            self.assertEqual([h["code"] for h in hits], ["api-review"])
            self.assertIsNone(hits[0]["provider"])
        self.assertFalse(analyse("ui.ts", b"redirect('/orders'); x.startsWith('/orders')")["calls"])

    def test_static_rewrite_scoped_to_frontend_is_a_hint_and_never_executes_config(self):
        put(
            self.root,
            "web/next.config.ts",
            "export default { async rewrites() {return [{source: '/api/proxy/:rest*', "
            "destination: "
            + chr(96)
            + "$"
            + "{backendUrl}/:rest*"
            + chr(96)
            + "}]}}; require('fs').writeFileSync('marker', 'bad')",
        )
        api = put(self.root, "server.ts", "app.get('/orders/:id',h); res.json({price:1})")
        put(self.root, "web/view.ts", "const r=await fetch('/api/proxy/orders/2'); log(r.price)")
        put(self.root, "ops/other.ts", "fetch('/api/proxy/orders/2')")
        put(self.root, "web/unrelated.ts", "fetch('/api/proxy/sub/orders/2')")
        self.commit(self.root)
        api.write_text("app.get('/orders/:id',h); res.json({total:1})")
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["server.ts"], deep=True)
            self.assertEqual(result["consumers"], ["web/view.ts"])
            self.assertEqual([x["code"] for x in result["findings"]], ["api-review"])
            self.assertFalse((self.root / "marker").exists())
            put(self.root, "web/next.config.ts", "export default { rewrites: [] }")
            self.assertFalse(impact(db, ["server.ts"], deep=True)["consumers"])

    def test_request_keys_are_advisory_and_specific_to_the_handler(self):
        old = (
            "app.post('/orders', (req,res)=>{ setQuantity(req.body.qty); res.json({ok:true}) });"
            "app.post('/returns', (req,res)=>{ setQuantity(req.body.qty); res.json({ok:true}) })"
        )
        new = old.replace("req.body.qty", "req.body.quantity", 1)
        source = put(self.root, "orders.ts", old)
        put(self.root, "screen.ts", "fetch('/orders',{method:'POST',body:JSON.stringify({qty:1})})")
        put(self.root, "correct.ts", "apiPost('/orders',{quantity:1})")
        put(self.root, "returns.ts", "axios.post('/returns',{qty:1})")
        put(self.root, "unknown.ts", "apiPost('/orders',{...payload})")
        self.commit(self.root)
        source.write_text(new)
        with closing(Store(Repo(self.root))) as db:
            found = impact(db, ["orders.ts"], deep=True)["findings"]
        self.assertEqual(
            [(h["code"], h["files"][1]) for h in found], [("api-request-review", "screen.ts")]
        )
        self.assertIn("qty", found[0]["evidence"])
        self.assertEqual("medium", found[0]["severity"])
        hits = compare(
            task("a", "orders.ts", new, old), task("b", "ui.ts", "apiPost('/orders',{qty:3})")
        )
        self.assertEqual(hits[0]["code"], "api-request-review")
        self.assertIsNone(hits[0]["provider"])

    def test_default_anonymous_class_with_semicolon_free_field(self):
        text = b"export default class {\n private cache = true\n request(id: string) {return id}\n}"
        first = analyse("sdk.ts", text)
        second = analyse("sdk.ts", text.replace(b"id: string", b"id: number"))
        self.assertEqual(delta(second, first)["changed"], ["default"])
        self.assertFalse(delta(analyse("sdk.ts", text.replace(b"true", b"false")), first)["changed"])
