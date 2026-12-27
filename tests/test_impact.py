from contextlib import closing

from support import Project, put

from workmesh.git import Repo
from workmesh.impact import classify, impact, index_project, inspect_removal
from workmesh.service import publish
from workmesh.state import Store


class ImpactTest(Project):
    def test_impact_does_not_report_a_directory_as_one_file(self):
        put(self.root, "lib/order.ts", "export const id = 1")
        put(self.root, "order.test.ts", "import { id } from './lib/order'")
        with closing(Store(Repo(self.root))) as db:
            with self.assertRaisesRegex(ValueError, "directory"):
                impact(db, ["lib"], deep=True)
            self.assertIn("order.test.ts", impact(db, ["lib/order.ts"], deep=True)["tests"])

    def test_directory_inspection_cannot_report_clean_and_files_include_directory_plans(self):
        put(self.root, "lib/part.ts", "export const pending = 1")
        put(self.root, "library/other.ts", "export const independent = 1")
        with closing(Store(Repo(self.root))) as db:
            owner = publish(db, "codex", "refactor", paths=["lib"])["id"]
            with self.assertRaisesRegex(ValueError, "directory"):
                inspect_removal(db, "lib", deep=True)
            self.assertIn(owner, inspect_removal(db, "lib/part.ts", deep=True)["concurrent"])
            self.assertNotIn(owner, inspect_removal(db, "library/other.ts")["concurrent"])
            db.update(owner, "codex", event="SessionEnd")
            result = inspect_removal(db, "lib/part.ts")
            self.assertNotIn(owner, result["concurrent"])
            self.assertEqual(result["previous_sessions"], [])

    def test_inspection_rejects_a_removed_directory_with_tracked_children(self):
        put(self.root, "lib/part.ts", "export const pending = 1")
        self.commit(self.root)
        (self.root / "lib/part.ts").unlink()
        (self.root / "lib").rmdir()
        with closing(Store(Repo(self.root))) as db:
            with self.assertRaisesRegex(ValueError, "directory"):
                inspect_removal(db, "lib")
            with self.assertRaisesRegex(ValueError, "directory"):
                impact(db, ["lib"])
            self.assertEqual(inspect_removal(db, "lib/part.ts")["uncommitted"], " D")

    def test_inspect_preserves_an_ended_sessions_uncommitted_work(self):
        from workmesh.snapshot import describe
        from workmesh.state import actor_id

        with closing(Store(Repo(self.root))) as db:
            actor = actor_id(db.repo, "claude", "ending")
            put(self.root, "common.ts", "export type Order = { id: string, price: number }")
            db.update(actor, "claude", files=describe(db, ["common.ts"]))
            db.update(actor, "claude", event="SessionEnd")
            result = inspect_removal(db, "common.ts", deep=True)
            self.assertIn("local-" + db.repo.tid, result["concurrent"])
            self.assertEqual(result["uncommitted"], " M")
            self.assertEqual(result["previous_sessions"], [{"id": actor, "phase": "ended"}])
            self.assertNotIn(actor, result["concurrent"])
            self.assertFalse(result["automatic_delete"])

    def test_validation_levels(self):
        for path, kind in [
            ("docs/guide.md", "docs"),
            ("ui/i18n/es.ts", "copy"),
            ("styles/main.css", "visual"),
            ("web/src/Button.tsx", "component"),
            ("src/price.py", "logic"),
            ("src/api/checkout.ts", "api"),
            ("schemas/order.graphql", "api"),
            ("db/migrations/12.sql", "schema"),
            ("src/auth/acl.go", "security"),
            ("package-lock.json", "cross-cutting"),
            (".github/workflows/check.yml", "cross-cutting"),
            ("docs/auth.md", "docs"),
        ]:
            self.assertEqual(classify(path), kind, path)

    def test_related_only_and_no_scan_for_copy(self):
        put(self.root, "panel.ts", "import {Order} from './common'; export function renderOrder() {}")
        put(self.root, "ui/view.ts", "import {renderOrder} from '../panel';")
        put(self.root, "ui/view.test.ts", "import {view} from './view';")
        put(self.root, "other.test.ts", "it('ok', () => {})")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            for name in ["guide.md", "i18n/de.ts", "view.css"]:
                self.assertEqual(impact(db, [name])["indexed"], 0)
            report = impact(db, ["common.ts"])
            self.assertIn("ui/view.ts", report["consumers"])
            self.assertEqual(report["tests"], ["ui/view.test.ts"])
            self.assertFalse(report["automatic"])
            self.assertTrue(report["preserve_gates"])

    def test_inspect_does_not_assume_dead_and_explicitly_checks_concurrent_work(self):
        put(self.root, "panel.ts", "import {Order} from './common';")
        put(self.root, "docs/model.md", "Use Order in common.ts.")
        self.commit(self.root)
        peer = self.tree()
        with closing(Store(Repo(peer))) as db2:
            row = publish(db2, "antigravity", "a", paths=["common.ts"], title="pending usage")
        with closing(Store(Repo(self.root))) as db:
            result = inspect_removal(db, "common.ts", "Order")
            self.assertIn("docs/model.md", result["documentation"])
            self.assertIn("panel.ts", result["references"])
            self.assertIn(row["id"], result["concurrent"])
            self.assertEqual(result["external"], "unknown")
            self.assertFalse(result["automatic_delete"])
            self.assertTrue(index_project(db, ["common.ts"], cap=1)["partial"])

    def test_dependencies_and_checks_do_not_execute_repo_code(self):
        put(
            self.root,
            "package.json",
            '{"scripts":{"test":"touch BAD"},"dependencies":{"sdk":"1","maybe-unused":"2"}}',
        )
        put(self.root, "index.ts", "import {v} from 'sdk';")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            result = inspect_removal(db, "package.json")
            self.assertIn("maybe-unused", result["no_observed_import"])
            self.assertNotIn("sdk", result["no_observed_import"])
            self.assertFalse((self.root / "BAD").exists())

    def test_large_automatically_discovered_change_still_gets_risk_plan(self):
        from workmesh.cli import parser, run_command

        for i in range(80):
            put(self.root, f"docs/{i}.md", "hi")
        put(self.root, "z/auth/session.ts", "export const allowed = true")
        with closing(Store(Repo(self.root))) as db:
            results = run_command(db, parser().parse_args(["impact"]))
            self.assertTrue(results["partial"])
            self.assertIn("security", results["levels"])
            self.assertIn("docs", results["levels"])

    def test_removed_routes_need_consumer_tests_and_untracked_docs_are_evidence(self):
        api = put(self.root, "server.ts", "app.get('/api/invoice/:id',fn)")
        put(self.root, "ui.test.ts", "fetch('/api/invoice/123')")
        self.commit(self.root)
        api.write_text("app.get('/api/v2/invoice/:id',fn)")
        put(self.root, "new.md", "Reminder about server.ts")
        with closing(Store(Repo(self.root))) as db:
            self.assertIn("ui.test.ts", impact(db, ["server.ts"])["tests"])
            self.assertIn("new.md", inspect_removal(db, "server.ts")["documentation"])

    def test_contract_changes_against_existing_untouched_consumers(self):
        server = put(self.root, "server.ts", "app.get('/api/items/:id', h); res.json({price: 5})")
        put(self.root, "ui/Card.ts", "const data=fetch('/api/items/3'); show(data.price)")
        put(self.root, "ui/Card.test.ts", "import {Card} from './Card';")
        put(self.root, "ui/Other.ts", "show(data.price)")
        self.commit(self.root)
        server.write_text("app.get('/api/items/:id', h); res.json({total: 5})")
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["server.ts"])
            self.assertEqual(result["consumers"], ["ui/Card.ts"])
            self.assertEqual(result["tests"], ["ui/Card.test.ts"])
            self.assertEqual([f["code"] for f in result["findings"]], ["api-field-removed"])
            self.assertEqual(result["findings"][0]["files"], ["server.ts", "ui/Card.ts"])
            server.write_text("app.get('/api/items/:id', h); res.json({price: 5, total: 5})")
            self.assertFalse(impact(db, ["server.ts"])["findings"])

    def test_reuse_opportunity_in_existing_library_and_no_noise_on_old_body(self):
        body = "(value: string) { return value.trim().toLowerCase().replace(/ /g, '-'); }"
        put(self.root, "lib/sku.ts", "export function normalizeSku" + body)
        py = "(value):\n    return value.strip().lower().replace(' ', '-')\n"
        put(self.root, "lib/items.py", "def normalize_sku" + py)
        self.commit(self.root)
        put(self.root, "ui/key.ts", "export function indexItem" + body)
        put(self.root, "src/key.py", "def index_item" + py)
        with closing(Store(Repo(self.root))) as db:
            for source, peer in [("ui/key.ts", "lib/sku.ts"), ("src/key.py", "lib/items.py")]:
                with self.subTest(source=source):
                    results = impact(db, [source])
                    self.assertEqual([f["code"] for f in results["findings"]], ["same-logic"])
                    self.assertEqual(results["findings"][0]["files"], [source, peer])
                    self.assertFalse(impact(db, [peer])["findings"])

    def test_impact_checks_unstaged_contract_and_also_existing_import(self):
        put(self.root, "reader.ts", "import {Order} from './common'; const order: Order = load()")
        self.commit(self.root)
        put(self.root, "common.ts", "export type BillingInfo = { id: string }")
        with closing(Store(Repo(self.root))) as db:
            findings = impact(db, ["common.ts"])["findings"]
            self.assertEqual([f["code"] for f in findings], ["export-removed"])
            self.assertEqual(findings[0]["confidence"], "inferred")

    def test_ranks_real_tests_of_a_broken_consumer_ahead_of_incidental_imports(self):
        api = put(
            self.root,
            "store.ts",
            "export function calculateTax(price: number){return price}\nexport const active=true",
        )
        put(
            self.root,
            "shop/checkout.ts",
            "import {calculateTax} from '../store'; export const tax=calculateTax(5)",
        )
        put(self.root, "shop/checkout.test.ts", "import {tax} from './checkout'")
        put(self.root, "app/other.test.ts", "import {active} from '../store'")
        put(self.root, "test/fixtures/price.ts", "import {active} from '../../store'")
        put(self.root, "mocks/stub.ts", "import {active} from '../store'")
        put(self.root, "test/setup.ts", "import {active} from '../store'")
        put(self.root, "tests/conftest.py", "pass")
        self.commit(self.root)
        api.write_text("export const active=true")
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["store.ts"], deep=True)
        self.assertIn("export-removed", [f["code"] for f in result["findings"]])
        self.assertEqual(result["tests"], ["shop/checkout.test.ts", "app/other.test.ts"])
        self.assertEqual(result["test_count"], 2)
        self.assertEqual(result["direct_test_count"], 1)
        self.assertEqual(result["test_support_count"], 3)
        self.assertEqual(result["consumer_count"], 1)
        self.assertEqual(result["priority_tests"], ["shop/checkout.test.ts"])
        self.assertFalse(result["automatic"])

    def test_nearest_tests_cover_independent_paths_and_skip_unconnected_name_matches(self):
        put(self.root, "shop/summary.ts", "import '../common.js'")
        put(self.root, "shop/mobile.ts", "import '../common.js'")
        put(self.root, "shop/test/summary.test.ts", "import '../summary'")
        put(self.root, "shop/test/mobile.test.ts", "import '../mobile'")
        put(self.root, "orders/summary.test.ts", "const copy=1")
        put(self.root, "unrelated/__tests__/mobile.test.ts", "const copy=1")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["common.ts"])
        self.assertEqual(
            result["priority_tests"], ["shop/test/mobile.test.ts", "shop/test/summary.test.ts"]
        )
        self.assertEqual(result["tests"], result["priority_tests"])
        self.assertEqual(result["direct_test_count"], 0)

    def test_distinct_consumers_stay_visible_past_the_test_display_limit(self):
        put(self.root, "checkout.ts", "import './common'")
        put(self.root, "report.ts", "import './common'")
        for i in range(61):
            put(self.root, f"test/checkout{i}.test.ts", "import '../checkout'")
        put(self.root, "test/report.test.ts", "import '../report'")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["common.ts"])
        self.assertEqual(result["test_count"], 62)
        self.assertEqual(len(result["tests"]), 60)
        self.assertEqual(result["priority_tests"], ["test/checkout0.test.ts", "test/report.test.ts"])
        self.assertEqual(result["tests"][:2], result["priority_tests"])
        self.assertTrue(result["partial"])

    def test_fixture_feature_keeps_its_consumer_and_test(self):
        put(self.root, "src/sports/fixtures/next.ts", "import '../../../common'")
        put(self.root, "src/sports/fixtures/next.test.ts", "import './next'")
        put(self.root, "tests/fixtures/price.ts", "import '../../common'")
        put(self.root, "__mocks__/fake.ts", "import '../common'")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["common.ts"], deep=True)
        self.assertEqual(result["consumers"], ["src/sports/fixtures/next.ts"])
        self.assertEqual(result["priority_tests"], ["src/sports/fixtures/next.test.ts"])
        self.assertEqual(result["test_support_count"], 2)

    def test_shorter_incidental_import_does_not_hide_the_broken_path(self):
        api = put(self.root, "lib.ts", "export type OldOrder = number; export const count = 4;")
        put(self.root, "shop.ts", "import type {OldOrder} from './lib'; export const x:OldOrder = 4")
        put(
            self.root,
            "z-cart.test.ts",
            "import {count} from './lib'; import {x} from './shop'; assert.equal(x,count)",
        )
        put(self.root, "profile.test.ts", "import {count} from './lib'; assert.equal(count,4)")
        self.commit(self.root)
        api.write_text("export const count = 4;")
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["lib.ts"], deep=True)
        self.assertEqual(result["priority_tests"], ["z-cart.test.ts"])
        self.assertIn(["lib.ts", "shop.ts", "z-cart.test.ts"], result["paths"])
        self.assertEqual(result["direct_test_count"], 2)

    def test_independent_consumers_behind_one_package_get_distinct_suggestions(self):
        api = put(
            self.root, "library/types.ts", "export interface Charge {id:string}; export const live=true"
        )
        put(self.root, "library/index.ts", "export * from './types'")
        for number in range(8):
            put(
                self.root,
                f"app/view{number}.ts",
                "import type {Charge} from '../library'; export const data:Charge=load()",
            )
            put(self.root, f"app/view{number}.test.ts", f"import './view{number}'")
        self.commit(self.root)
        api.write_text("export const live=true")
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["library/types.ts"], deep=True)
        self.assertEqual(result["test_count"], 8)
        self.assertEqual(len([i for i in result["findings"] if i["code"] == "export-removed"]), 8)
        self.assertEqual(len(result["priority_tests"]), 6)
        self.assertEqual(result["priority_tests"], result["tests"][:6])

    def test_edited_suite_does_not_hide_affected_consumer_or_source_test(self):
        api = put(self.root, "price.ts", "export function quote() {return 42}; export const live=true")
        put(self.root, "price.test.ts", "import {live} from './price'; expect(live)")
        put(self.root, "checkout.ts", "import {quote} from './price'; export const result=quote()")
        put(self.root, "checkout.test.ts", "import {result} from './checkout'")
        edits = [f"flag{i}.test.ts" for i in range(7)]
        for p in edits:
            put(self.root, p, "import {live} from './price'")
        self.commit(self.root)
        api.write_text("export const live=true")
        with closing(Store(Repo(self.root))) as db:
            alone = impact(db, ["price.ts"])
            together = impact(db, ["price.ts", *edits])
        for d in [alone, together]:
            with self.subTest(selected=len(d["files"])):
                self.assertIn("price.test.ts", d["priority_tests"])
                self.assertIn("checkout.test.ts", d["priority_tests"])
                self.assertLessEqual(len(d["priority_tests"]), 6)
                self.assertEqual(d["direct_test_count"], 8)
        self.assertTrue(set(edits) & set(together["priority_tests"]))

    def test_direct_test_count_includes_test_that_was_also_selected(self):
        put(self.root, "common.test.ts", "import './common'")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["common.ts", "common.test.ts"])
        self.assertEqual(result["direct_test_count"], 1)
        self.assertEqual(result["priority_tests"], ["common.test.ts"])

    def test_helpers_and_check_script_cannot_displace_real_suites(self):
        put(self.root, "__tests__/room-helpers.ts", "import '../common'; export function openRoom() {}")
        put(self.root, "__tests__/room.test.ts", "import './room-helpers'")
        put(self.root, "__tests__/room.ts", "import './room-helpers'; it('works',()=>{})")
        put(self.root, "__tests__/support/user.ts", "import '../room-helpers'")
        put(self.root, "scripts/check-do-app-spec.mjs", "import '../common.js'")
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["common.ts"], deep=True)
        self.assertEqual(sorted(result["tests"]), ["__tests__/room.test.ts", "__tests__/room.ts"])
        self.assertEqual(result["priority_tests"], ["__tests__/room.test.ts"])
        self.assertEqual(result["test_support_count"], 2)
        self.assertIn("scripts/check-do-app-spec.mjs", result["consumers"])

        self.assertEqual(
            result["test_support"], ["__tests__/room-helpers.ts", "__tests__/support/user.ts"]
        )

    def test_a_broken_export_keeps_tests_for_an_independent_changed_module(self):
        source = put(self.root, "orders.ts", "export const cost = 100; export const id = 1")
        put(self.root, "checkout.ts", "import {cost} from './orders'; export const total=cost")
        put(self.root, "checkout.test.ts", "import './checkout'")
        put(self.root, "unaffected.test.ts", "import {id} from './orders'")
        put(self.root, "elsewhere.test.ts", "import './common'")
        self.commit(self.root)
        source.write_text("export const id = 1")
        with closing(Store(Repo(self.root))) as db:
            result = impact(db, ["orders.ts", "common.ts"])
        self.assertEqual(result["priority_tests"], ["checkout.test.ts", "elsewhere.test.ts"])
        self.assertIn("unaffected.test.ts", result["tests"])
