"""Behavioral regressions for selective semantic analysis review points."""

from contextlib import closing

from support import Project, put

from workmesh.git import Repo
from workmesh.impact import impact
from workmesh.signals import analyse, delta
from workmesh.state import Store


class SourcesTest(Project):
    def inspect_impact(self, target):
        with closing(Store(Repo(self.root))) as db:
            return impact(db, [target], deep=True)

    def test_dual_star_reexports_unique_vs_ambiguous_symbol_removal(self):
        orders = put(
            self.root,
            "sdk/orders.ts",
            "export interface CheckoutOrder { id: string }\n"
            "export interface SharedQuote { total: number }\n",
        )
        put(
            self.root,
            "sdk/billing.ts",
            "export interface Invoice { amount: number }\n"
            "export interface SharedQuote { total: number }\n",
        )
        put(self.root, "sdk/index.ts", "export * from './orders'\nexport * from './billing'\n")
        put(self.root, "sdk/open.ts", "export * from './orders'\nexport * from 'vendor-billing'\n")
        put(self.root, "web/unique.ts", "import type { CheckoutOrder } from '../sdk'\n")
        put(self.root, "web/ambiguous.ts", "import type { SharedQuote } from '../sdk'\n")
        put(self.root, "web/unknown_star.ts", "import type { CheckoutOrder } from '../sdk/open'\n")
        put(self.root, "web/control.ts", "import type { Invoice } from '../sdk'\n")
        self.commit(self.root)

        orders.write_text("export interface ReplacementOrder { id: string }\n", encoding="utf-8")
        result = self.inspect_impact("sdk/orders.ts")
        removed = [f["files"][-1] for f in result["findings"] if f["code"] == "export-removed"]
        self.assertEqual(removed, ["web/unique.ts"])

    def test_python_init_alias_reexport_vs_unqualified_logging_import(self):
        mod = put(
            self.root,
            "pkg/logging.py",
            "def emit(event: str) -> str:\n    return event\n\n"
            "def info(message: str) -> None:\n    pass\n",
        )
        put(
            self.root,
            "pkg/__init__.py",
            "from .logging import emit as record_event\nfrom .logging import info as package_info\n",
        )
        put(
            self.root,
            "app/consumer.py",
            "from pkg import record_event\n\ndef run() -> str:\n    return record_event('paid')\n",
        )
        put(
            self.root,
            "app/keep.py",
            "from pkg import package_info\n\ndef ping() -> None:\n    package_info('ok')\n",
        )
        put(
            self.root,
            "app/stdlib_user.py",
            "import logging\n\ndef boot() -> None:\n    logging.info('starting')\n",
        )
        put(
            self.root,
            "app/direct.py",
            "from pkg.logging import info\n\ndef custom() -> None:\n    info('explicit')\n",
        )
        self.commit(self.root)

        mod.write_text(
            "def emit(event: str, level: int) -> str:\n    return event\n\n"
            "def info(message: str) -> None:\n    pass\n",
            encoding="utf-8",
        )
        sig_result = self.inspect_impact("pkg/logging.py")
        self.assertNotIn("app/stdlib_user.py", sig_result["consumers"])
        self.assertIn("app/consumer.py", sig_result["consumers"])
        sig_files = [f["files"][-1] for f in sig_result["findings"] if f["code"] == "signature"]
        self.assertIn("app/consumer.py", sig_files)
        self.assertNotIn("app/keep.py", sig_files)
        self.assertNotIn("app/direct.py", sig_files)
        self.assertNotIn("app/stdlib_user.py", sig_files)

        mod.write_text("def flush() -> None:\n    pass\n", encoding="utf-8")
        rem_result = self.inspect_impact("pkg/logging.py")
        self.assertNotIn("app/stdlib_user.py", rem_result["consumers"])
        rem_files = [f["files"][-1] for f in rem_result["findings"] if f["code"] == "export-removed"]
        self.assertIn("app/consumer.py", rem_files)
        self.assertIn("app/direct.py", rem_files)
        self.assertNotIn("app/stdlib_user.py", rem_files)

    def test_default_class_with_named_import_and_nested_component_helper(self):
        api_before = (
            "export class ApiError extends Error {\n"
            "  constructor(message: string) {\n    super(message)\n  }\n}\n\n"
            "export default class ApiClient {\n"
            "  request(path: string): Promise<string> {\n    return Promise.resolve(path)\n  }\n}\n"
        )
        panel_before = (
            "import ApiClient, { ApiError } from './api'\n\n"
            "export function OrderPanel(props: { orderId: string }) {\n"
            "  function formatBadge(label: string) {\n    return label.trim().toUpperCase()\n  }\n"
            "  const buildKey = (prefix: string) => `${prefix}:${props.orderId}`\n"
            "  const client = new ApiClient()\n"
            "  if (!props.orderId) throw new ApiError('missing')\n"
            "  return <section>{formatBadge(buildKey('ORD'))}{String(client.request('/x'))}</section>\n"
            "}\n"
        )
        api = put(self.root, "src/api.ts", api_before)
        panel = put(self.root, "src/OrderPanel.tsx", panel_before)
        put(
            self.root,
            "src/ErrorBanner.tsx",
            "import { ApiError } from './api'\n"
            "export function ErrorBanner(props: { err: ApiError }) {\n"
            "  return <span>{props.err.message}</span>\n}\n",
        )
        put(
            self.root,
            "src/Screen.tsx",
            "import { OrderPanel } from './OrderPanel'\n"
            'export function Screen() {\n  return <OrderPanel orderId="1" />\n}\n',
        )
        put(
            self.root,
            "src/LazyScreen.tsx",
            "const LazyPanel = lazy(() => import('./OrderPanel'))\n"
            "export function LazyScreen() {\n"
            "  const text = formatBadge('local')\n"
            "  return <div>{text}{String(LazyPanel)}</div>\n}\n",
        )
        self.commit(self.root)

        api.write_text(
            api_before.replace("Promise.resolve(path)", "Promise.resolve(path.trim())"),
            encoding="utf-8",
        )
        self.assertFalse(self.inspect_impact("src/api.ts")["findings"])

        api.write_text(
            api_before.replace("request(path: string)", "request(path: string, timeoutMs: number)"),
            encoding="utf-8",
        )
        api_hits = [
            f["files"][-1]
            for f in self.inspect_impact("src/api.ts")["findings"]
            if f["code"] == "signature"
        ]
        self.assertEqual(api_hits, ["src/OrderPanel.tsx"])
        api.write_text(api_before, encoding="utf-8")

        panel_after = (
            "import ApiClient, { ApiError } from './api'\n\n"
            "export function OrderPanel(props: { orderId: string }) {\n"
            "  function formatBadge(label: string, tone: string) {\n    return `${tone}:${label}`\n  }\n"
            "  const client = new ApiClient()\n"
            "  if (!props.orderId) throw new ApiError('missing')\n"
            "  return <section>{formatBadge(props.orderId, 'ok')}{String(client.request('/x'))}</section>\n"
            "}\n"
        )
        diff = delta(
            analyse("src/OrderPanel.tsx", panel_after.encode()),
            analyse("src/OrderPanel.tsx", panel_before.encode()),
        )
        self.assertEqual(diff["changed"], [])
        self.assertEqual(diff["removed"], [])
        panel.write_text(panel_after, encoding="utf-8")
        panel_breaks = [
            f
            for f in self.inspect_impact("src/OrderPanel.tsx")["findings"]
            if f["code"] in ("signature", "export-removed")
        ]
        self.assertEqual(panel_breaks, [])

        panel.write_text(
            panel_before.replace(
                "props: { orderId: string }", "props: { orderId: string; compact: boolean }"
            ),
            encoding="utf-8",
        )
        comp_hits = [
            f["files"][-1]
            for f in self.inspect_impact("src/OrderPanel.tsx")["findings"]
            if f["code"] == "signature"
        ]
        self.assertIn("src/Screen.tsx", comp_hits)

    def test_monorepo_post_route_with_req_json_and_promise_object_type(self):
        route_path = "packages/app/src/app/(checkout)/api/orders/[id]/route.ts"
        route_before = (
            "import { NextResponse } from 'next/server'\n\n"
            "export async function GET(): Promise<Response> {\n"
            "  return NextResponse.json({ status: 'ok' })\n}\n\n"
            "export async function POST(\n"
            "  req: Request,\n"
            "): Promise<{ price: number; receipt: string }> {\n"
            "  const body = await req.json()\n"
            "  return NextResponse.json({ price: body.amount, receipt: 'issued' })\n}\n"
        )
        facts = analyse(route_path, route_before.encode())
        self.assertEqual(facts["routes"], ["GET /api/orders/{}", "POST /api/orders/{}"])

        route_file = put(self.root, route_path, route_before)
        put(
            self.root,
            "packages/app/src/checkout.ts",
            "export async function submit() {\n"
            "  const data = await fetch('/api/orders/42', { method: 'POST' })\n"
            "  return data.price\n}\n",
        )
        put(
            self.root,
            "packages/app/src/receipt.ts",
            "export async function loadReceipt() {\n"
            "  const data = await fetch('/api/orders/42', { method: 'POST' })\n"
            "  return data.receipt\n}\n",
        )
        put(
            self.root,
            "packages/app/src/health.ts",
            "export async function checkHealth() {\n"
            "  const info = await fetch('/api/orders/42')\n"
            "  return info.status\n}\n",
        )
        put(
            self.root,
            "packages/app/src/wrong_prefix.ts",
            "export async function wrongPrefix() {\n"
            "  const bad = await fetch('/src/app/api/orders/42', { method: 'POST' })\n"
            "  return bad.price\n}\n",
        )
        self.commit(self.root)

        route_file.write_text(
            route_before.replace("price: body.amount", "total: body.amount"),
            encoding="utf-8",
        )
        result = self.inspect_impact(route_path)
        self.assertNotIn("packages/app/src/wrong_prefix.ts", result["consumers"])
        broken = [f["files"][-1] for f in result["findings"] if f["code"] == "api-field-removed"]
        self.assertEqual(broken, ["packages/app/src/checkout.ts"])
