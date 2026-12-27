from contextlib import closing
from unittest.mock import patch

from support import Project, put
from test_analysis import task
from test_hooks import event

from workmesh.analysis import compare, evaluate
from workmesh.git import Repo
from workmesh.hook import handle
from workmesh.service import report
from workmesh.state import Store


class HintTest(Project):
    def test_quiet_automatic_hint_then_resolve_against_consumer_checkout(self):
        put(self.root, "tsconfig.json", '{"compilerOptions":{"paths":{"@shop/*":["./*"]}}}')
        put(self.root, "prices.ts", "export function calculateFee(x:number) { return x }")
        self.commit(self.root)
        peer = self.tree()
        put(self.root, "prices.ts", "export function getFee(x:number) { return x }")
        put(peer, "consumer.ts", "import {calculateFee as sum} from '@shop/prices'; sum(1)")
        edit = event(peer, "codex", "user", path="consumer.ts")
        with patch("workmesh.catalog.index_project", side_effect=AssertionError("hook scan")):
            handle("claude", event(self.root, "claude", "provider", path="prices.ts"))
            answer = str(handle("codex", edit))
            self.assertIn("alias-review", answer)
            self.assertIn("status --deep", answer)
            self.assertNotIn("calculateFee", answer)
            self.assertNotIn("alias-review", str(handle("codex", edit)))
        with closing(Store(Repo(peer))) as db:
            data = report(db, deep=True)
            self.assertIn("export-removed", [h["code"] for h in data["alerts"]])
            put(peer, "alt/prices.ts", "export function calculateFee(x:number) { return x }")
            put(peer, "tsconfig.json", '{"compilerOptions":{"paths":{"@shop/*":["./alt/*"]}}}')
            data = report(db, deep=True)
            self.assertFalse({"alias-review", "export-removed"} & {h["code"] for h in data["alerts"]})

    def test_unverified_alias_is_not_a_required_dependency(self):
        provider = task("a", "wrong/src/orders.ts", "", "export interface OrderSummary { total:number }")
        ui = task("b", "app/view.ts", "import { OrderSummary } from '@/orders'")
        data = evaluate([provider, ui])
        self.assertEqual([h["code"] for h in data["alerts"]], ["alias-review"])
        self.assertFalse(data["order"]["dependencies"])
        other = task("c", "other.ts", "import { OrderSummary } from './unrelated'")
        self.assertFalse(compare(provider, other))

    def test_named_mount_hint_is_scoped_to_a_matching_segment(self):
        api = task(
            "a",
            "server.ts",
            "ordersRouter.get('/:id', h); res.json({sum:3})",
            "ordersRouter.get('/:id', h); res.json({amount:2})",
        )
        ui = task("b", "view.ts", "const data=fetch('/api/orders/3'); log(data.amount)")
        other = task("c", "other.ts", "fetch('/api/purchases/3')")
        self.assertEqual([h["code"] for h in compare(api, ui)], ["api-review"])
        self.assertFalse(compare(api, other))

    def test_terminal_summary_prioritizes_alert_and_keeps_json_for_pipes(self):
        import io
        import json
        from contextlib import redirect_stdout

        from workmesh.cli import cli

        put(self.root, "pricing.ts", "export function getTax() { return 2 }")
        put(self.root, "customer.ts", "import {getTax} from './pricing'; getTax()")
        put(self.root, "pricing.test.ts", "import './pricing'")
        self.commit(self.root)
        put(self.root, "pricing.ts", "export function sumTax() { return 3 }")
        with patch("workmesh.cli.os.getcwd", return_value=str(self.root)):
            for command in (
                ["impact", "pricing.ts"],
                ["inspect", "pricing.ts", "--symbol", "getTax"],
                ["index"],
            ):
                with self.subTest(command=command):
                    stream = io.StringIO()
                    with redirect_stdout(stream):
                        cli(command)
                    self.assertIn("coverage", json.loads(stream.getvalue()))
                    with (
                        redirect_stdout(io.StringIO()) as terminal,
                        patch.object(terminal, "isatty", return_value=True),
                    ):
                        cli(command)
                    text = terminal.getvalue()
                    self.assertIn("Índice local", text)
                    if command[0] == "impact":
                        self.assertIn("export-removed", text)
                        self.assertIn("customer.ts", text)
                        self.assertIn("pricing.test.ts", text)
                    if command[0] == "inspect":
                        self.assertIn("externos", text)
                    with (
                        redirect_stdout(io.StringIO()) as terminal,
                        patch.object(terminal, "isatty", return_value=True),
                    ):
                        cli(["--json", *command])
                    self.assertIn("coverage", json.loads(terminal.getvalue()))
