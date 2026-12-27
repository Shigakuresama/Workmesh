"""Acceptance coverage for cross-worktree aliases, barrels, branches and homonymous modules."""

from support import Project, git, put

from workmesh.git import Repo
from workmesh.impact import impact
from workmesh.service import discuss, publish, report
from workmesh.state import Store


def pair_alerts(data, first, second):
    expected = {first, second}
    return [a for a in data["alerts"] if set(a["files"]) == expected]


class PeerCoverageTest(Project):
    def ledger(self, root):
        store = Store(Repo(root))
        self.addCleanup(store.close)
        return store

    def test_unregistered_detached_consumer_of_removed_export(self):
        put(self.root, "tsconfig.json", '{"compilerOptions":{"paths":{"@contracts/*":["src/*"]}}}')
        put(self.root, "src/orders.ts", "export interface LegacyQuote { total: number }\n")
        self.commit(self.root)
        peer = self.tmp / "detached-consumer"
        git(self.root, "worktree", "add", "-q", "--detach", str(peer))
        put(self.root, "src/orders.ts", "export interface ActiveOrder { id: string }\n")
        put(
            peer,
            "app/quote.ts",
            "import type {LegacyQuote} from '@contracts/orders'\nexport const quote: LegacyQuote = {total: 10}\n",
        )
        data = report(self.ledger(self.root), deep=True)
        hits = pair_alerts(data, "src/orders.ts", "app/quote.ts")
        self.assertIn(
            ("export-removed", "LegacyQuote", "high"),
            [(a["code"], a["evidence"], a["severity"]) for a in hits],
        )
        self.assertEqual(data["coverage"]["peer_trees"], 1)
        self.assertEqual(data["coverage"]["skipped_trees"], 0)

    def test_detached_observation_rejects_a_moved_or_different_tree(self):
        peer = self.tmp / "detached-drift"
        git(self.root, "worktree", "add", "-q", "--detach", str(peer))
        origin = Repo(self.root)
        row = next(r for r in origin.worktrees if r["root"] == peer)
        other = Repo(peer)
        self.assertTrue(other.matches_worktree(origin.key, row))
        self.assertFalse(other.matches_worktree("different project", row))
        self.assertFalse(other.matches_worktree(origin.key, dict(row, id=origin.tid)))
        self.assertFalse(other.matches_worktree(origin.key, dict(row, branch=other.branch + "0")))
        git(peer, "switch", "-qc", "named")
        self.assertFalse(Repo(peer).matches_worktree(origin.key, row))
        git(peer, "switch", "--detach", "-q")
        put(peer, "change.ts", "export const total = 3")
        self.commit(peer)
        self.assertFalse(Repo(peer).matches_worktree(origin.key, row))

    def test_uncommitted_peer_consumer_over_shared_alias(self):
        put(
            self.root,
            "tsconfig.json",
            '{"compilerOptions":{"baseUrl":".","paths":{"@contracts/*":["packages/domain/src/*"]}}}',
        )
        put(
            self.root,
            "packages/domain/src/orders.ts",
            "export interface LegacyQuote { total: number }\n"
            "export interface ActiveOrder { id: string }\n",
        )
        self.commit(self.root)
        peer = self.tree("checkout")
        put(
            self.root,
            "packages/domain/src/orders.ts",
            "export interface ActiveOrder { id: string }\n",
        )
        put(
            peer,
            "apps/checkout/summary.ts",
            "import type { LegacyQuote } from '@contracts/orders';\n"
            "export const draft: LegacyQuote = { total: 10 };\n",
        )
        peer_db = self.ledger(peer)
        actor = publish(
            peer_db,
            "claude",
            "checkout",
            paths=["apps/checkout/summary.ts"],
            title="checkout summary",
        )
        for view in (
            report(peer_db, focus=actor["id"], deep=True),
            report(self.ledger(self.root), deep=True),
        ):
            hits = pair_alerts(view, "packages/domain/src/orders.ts", "apps/checkout/summary.ts")
            self.assertIn("export-removed", [h["code"] for h in hits])
            removed = next(h for h in hits if h["code"] == "export-removed")
            self.assertEqual(removed["evidence"], "LegacyQuote")

        service = self.ledger(self.root)
        other = publish(service, "codex", "orders", paths=["packages/domain/src/orders.ts"])
        from unittest.mock import patch

        from test_hooks import event

        from workmesh.hook import handle

        with patch("workmesh.hook.schedule"):
            handle(
                "codex",
                event(self.root, "codex", "orders", "PostToolUse", "packages/domain/src/orders.ts"),
            )
            handle(
                "claude", event(peer, "claude", "checkout", "PostToolUse", "apps/checkout/summary.ts")
            )
        full = report(peer_db, focus=actor["id"], deep=True)
        issue = next(x for x in full["alerts"] if x["code"] == "export-removed" and "case" in x)
        case = issue["case"]
        self.assertEqual(discuss(peer_db, actor["id"], case)["next"], "ask")
        self.assertEqual(discuss(service, other["id"], case)["next"], "pending")
        put(peer, "tsconfig.json", '{"compilerOptions":{"paths":{"@contracts/*":["other/*"]}}}')
        with self.assertRaises(ValueError):
            discuss(peer_db, actor["id"], case, "Apply the old answer")

    def test_uncommitted_worktrees_through_barrel_intermediary(self):
        put(
            self.root,
            "tsconfig.json",
            '{"compilerOptions":{"paths":{"@contracts/*":["packages/domain/src/*"]}}}',
        )
        put(
            self.root,
            "packages/domain/src/orders.ts",
            "export function formatQuote(cents: number) { return String(cents); }\n"
            "export function formatOrder(id: string) { return id; }\n",
        )
        put(
            self.root,
            "packages/ui/src/index.ts",
            "export { formatQuote, formatOrder } from '@contracts/orders';\n",
        )
        self.commit(self.root)
        peer = self.tree("portal")
        put(
            self.root,
            "packages/domain/src/orders.ts",
            "export function formatOrder(id: string) { return id; }\n",
        )
        put(
            peer,
            "apps/portal/receipt.ts",
            "import { formatQuote } from '../../packages/ui/src';\n"
            "export const line = formatQuote(250);\n",
        )
        peer_db = self.ledger(peer)
        actor = publish(
            peer_db,
            "codex",
            "portal",
            paths=["apps/portal/receipt.ts"],
            title="portal receipt",
        )
        for view in (
            report(peer_db, focus=actor["id"], deep=True),
            report(self.ledger(self.root), deep=True),
        ):
            hits = pair_alerts(view, "packages/domain/src/orders.ts", "apps/portal/receipt.ts")
            self.assertTrue({"indirect-consumer", "export-removed"} & {h["code"] for h in hits})

    def test_homonymous_modules_and_ambiguous_imports_avoid_false_export_removed(self):
        for app in ("billing", "catalog"):
            put(self.root, f"{app}/tsconfig.json", '{"compilerOptions":{"paths":{"@/*":["src/*"]}}}')
            put(
                self.root,
                f"{app}/src/item.ts",
                "export interface PriceTag { cents: number }\n"
                "export interface RecordRef { id: string }\n",
            )
        put(
            self.root,
            "catalog/src/shelf.ts",
            "import type { PriceTag } from '@/item';\n"
            "export const shelfPrice: PriceTag = { cents: 50 };\n",
        )
        self.commit(self.root)
        peer = self.tree("catalog-ui")
        put(
            self.root,
            "billing/src/item.ts",
            "export interface RecordRef { id: string }\n",
        )
        put(
            peer,
            "catalog/src/card.ts",
            "import type { PriceTag } from '@/item';\n"
            "export const cardPrice: PriceTag = { cents: 99 };\n",
        )
        put(
            peer,
            "billing/src/line.ts",
            "import type { RecordRef } from '@/item';\n"
            "import type { PriceTag } from '../../catalog/src/item';\n"
            "export type Line = RecordRef & PriceTag;\n",
        )
        peer_db = self.ledger(peer)
        safe = publish(
            peer_db,
            "claude",
            "safe",
            paths=["catalog/src/card.ts", "billing/src/line.ts"],
            title="catalog card and billing line",
        )
        safe_view = report(peer_db, focus=safe["id"], deep=True)
        self.assertNotIn("export-removed", [a["code"] for a in safe_view["alerts"]])
        self.assertFalse(safe_view["partial"])
        imp = impact(self.ledger(self.root), ["billing/src/item.ts"])
        self.assertNotIn("catalog/src/shelf.ts", imp["consumers"])
        self.assertNotIn("export-removed", [f["code"] for f in imp["findings"]])

        put(
            peer,
            "orphan/use.ts",
            "import type { PriceTag } from '@/item';\n"
            "export const unknownPrice: PriceTag = { cents: 10 };\n",
        )
        orphan = publish(peer_db, "claude", "orphan", paths=["orphan/use.ts"], title="unscoped alias")
        ambiguous_view = report(peer_db, focus=orphan["id"], deep=True)
        self.assertNotIn("export-removed", [a["code"] for a in ambiguous_view["alerts"]])
        self.assertTrue(ambiguous_view["partial"])

        put(
            peer,
            "billing/src/broken.ts",
            "import type { PriceTag } from '@/item';\n"
            "export const brokenPrice: PriceTag = { cents: 1 };\n",
        )
        broken = publish(
            peer_db, "claude", "broken", paths=["billing/src/broken.ts"], title="billing price"
        )
        broken_view = report(peer_db, focus=broken["id"], deep=True)
        hits = pair_alerts(broken_view, "billing/src/item.ts", "billing/src/broken.ts")
        self.assertIn("export-removed", [h["code"] for h in hits])

    def test_branch_changes_and_alias_cache_invalidation(self):
        put(
            self.root,
            "tsconfig.json",
            '{"compilerOptions":{"paths":{"@auth/*":["packages/auth/src/*"]}}}',
        )
        for pkg in ("auth", "legacy-auth"):
            put(
                self.root,
                f"packages/{pkg}/src/claims.ts",
                "export function verifySession(token: string) { return Boolean(token); }\n"
                "export function guestSession() { return 'guest'; }\n",
            )
            put(
                self.root,
                f"packages/{pkg}/src/index.ts",
                "export { verifySession, guestSession } from './claims';\n",
            )
        self.commit(self.root)
        feature = self.tree("feature/guard")
        put(
            feature,
            "apps/api/guard.ts",
            "import { verifySession } from '@auth/claims';\nexport const ok = verifySession('tok');\n",
        )
        put(
            feature,
            "apps/api/middleware.ts",
            "import { verifySession } from '@auth/index';\n"
            "export const allowed = verifySession('hdr');\n",
        )
        actor = publish(
            self.ledger(feature),
            "antigravity",
            "guard",
            paths=["apps/api/guard.ts", "apps/api/middleware.ts"],
            title="session guard",
        )
        warm = report(self.ledger(feature), focus=actor["id"], deep=True)
        self.assertNotIn("export-removed", [a["code"] for a in warm["alerts"]])

        git(self.root, "switch", "-qc", "refactor/claims")
        put(
            self.root,
            "packages/auth/src/claims.ts",
            "export function guestSession() { return 'guest'; }\n",
        )
        self.commit(self.root, "remove verifySession")
        git(self.root, "switch", "-q", "main")

        branched = report(self.ledger(feature), focus=actor["id"], branches=4, deep=True)
        self.assertTrue(any(n["branch"] == "refactor/claims" for n in branched["work"]))
        direct = pair_alerts(branched, "packages/auth/src/claims.ts", "apps/api/guard.ts")
        self.assertIn("export-removed", [h["code"] for h in direct])
        via_barrel = pair_alerts(branched, "packages/auth/src/claims.ts", "apps/api/middleware.ts")
        self.assertTrue({"indirect-consumer", "export-removed"} & {h["code"] for h in via_barrel})

        git(self.root, "merge", "--ff-only", "refactor/claims")
        advanced = report(self.ledger(feature), focus=actor["id"], deep=True)
        self.assertTrue(advanced["base"]["advanced"])
        self.assertIn(
            "export-removed",
            [
                h["code"]
                for h in pair_alerts(advanced, "packages/auth/src/claims.ts", "apps/api/guard.ts")
            ],
        )

        put(
            feature,
            "tsconfig.json",
            '{"compilerOptions":{"paths":{"@auth/*":["packages/legacy-auth/src/*"]}}}',
        )
        retargeted = report(self.ledger(feature), focus=actor["id"], deep=True)
        self.assertFalse(
            {"export-removed", "indirect-consumer"} & {a["code"] for a in retargeted["alerts"]}
        )
        put(
            self.root,
            "packages/legacy-auth/src/claims.ts",
            "export function guestSession() { return 'guest'; }\n",
        )
        retargeted_break = report(self.ledger(feature), focus=actor["id"], deep=True)
        self.assertIn(
            "export-removed",
            [
                h["code"]
                for h in pair_alerts(
                    retargeted_break, "packages/legacy-auth/src/claims.ts", "apps/api/guard.ts"
                )
            ],
        )

    def test_large_repo_barrel_and_alias_across_worktrees_and_impact(self):
        for i in range(780):
            put(self.root, f"aaa/f{i:03}.ts", f"export const filler{i} = {i};\n")
        put(
            self.root,
            "tsconfig.json",
            '{"compilerOptions":{"paths":{"@sdk/*":["core/sdk/*"]}}}',
        )
        put(
            self.root,
            "core/sdk/rates.ts",
            "export function computeTariff(units: number) { return units * 3; }\n"
            "export function baseCurrency() { return 'USD'; }\n",
        )
        put(
            self.root,
            "shared/barrel/index.ts",
            "export { computeTariff, baseCurrency } from '@sdk/rates';\n",
        )
        put(
            self.root,
            "zzz/billing/invoice.ts",
            "import { computeTariff } from '../../shared/barrel';\n"
            "export const fee = computeTariff(4);\n",
        )
        put(self.root, "zzz/billing/invoice.test.ts", "import './invoice';\n")
        self.commit(self.root)

        peer = self.tree("quote-ui")
        put(
            self.root,
            "core/sdk/rates.ts",
            "export function baseCurrency() { return 'USD'; }\n",
        )
        put(
            peer,
            "zzz/quotes/panel.ts",
            "import { computeTariff } from '../../shared/barrel';\n"
            "export const quote = computeTariff(2);\n",
        )
        imp = impact(self.ledger(self.root), ["core/sdk/rates.ts"])
        self.assertIn("shared/barrel/index.ts", imp["consumers"])
        self.assertIn("zzz/billing/invoice.ts", imp["consumers"])
        self.assertIn("zzz/billing/invoice.test.ts", imp["tests"])
        self.assertIn("export-removed", [f["code"] for f in imp["findings"]])

        peer_db = self.ledger(peer)
        actor = publish(peer_db, "claude", "quotes", paths=["zzz/quotes/panel.ts"], title="quote panel")
        deep_view = report(peer_db, focus=actor["id"], deep=True)
        hits = pair_alerts(deep_view, "core/sdk/rates.ts", "zzz/quotes/panel.ts")
        self.assertTrue({"indirect-consumer", "export-removed"} & {h["code"] for h in hits})
