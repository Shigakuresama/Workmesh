"""End-to-end counterexamples from large, multi-package and mixed-language repositories."""

from contextlib import closing

from support import Project, put

from workmesh.git import Repo
from workmesh.impact import impact, index_project
from workmesh.state import Store


class SemanticTest(Project):
    def analyse(self, path):
        with closing(Store(Repo(self.root))) as db:
            return impact(db, [path])

    def test_remote_test_beyond_old_sample(self):
        for i in range(1300):
            put(self.root, f"code/f{i:03}.ts", f"export const value{i} = 0")
        put(self.root, "zzz/read.ts", "import {Order} from '../common.js'")
        put(self.root, "zzz/use.test.ts", "import './read.js'")
        self.commit(self.root)
        put(self.root, "common.ts", "export type Different = {}")
        result = self.analyse("common.ts")
        self.assertEqual(result["tests"], ["zzz/use.test.ts"])
        self.assertEqual([f["code"] for f in result["findings"]], ["export-removed"])

    def test_jsonc_nested_mapping_reexport_and_alias_edit(self):
        put(
            self.root,
            "tsconfig.base.json",
            """{
          // Maps with competing wildcards. URL-like strings are data.
          "schema": "https://example.invalid",
          "compilerOptions":{"paths":{"@/*":["./wrong/*"],"@/lib/*":["./missing/*","./core/*",],},},
        }""",
        )
        config = put(self.root, "web/tsconfig.json", '{"extends":"../tsconfig.base"}')
        put(self.root, "wrong/lib/orders.ts", "export interface Order {}")
        put(self.root, "core/orders.ts", "export interface Order { id: string }")
        put(self.root, "web/src/index.ts", "export type { Order as Receipt } from '@/lib/orders';")
        put(self.root, "web/src/cart.ts", "import type { Receipt as Item } from './index.js';")
        put(self.root, "web/cart.test.ts", "import './src/cart';")
        self.commit(self.root)
        put(self.root, "core/orders.ts", "export interface Replacement {}")
        result = self.analyse("core/orders.ts")
        self.assertEqual(result["tests"], ["web/cart.test.ts"])
        self.assertEqual(result["consumers"], ["web/src/index.ts", "web/src/cart.ts"])
        self.assertEqual(result["direct_count"], 1)
        self.assertIn(["core/orders.ts", "web/src/index.ts", "web/src/cart.ts"], result["paths"])
        self.assertIn("export-removed", {f["code"] for f in result["findings"]})
        self.assertFalse(self.analyse("wrong/lib/orders.ts")["consumers"])
        config.write_text('{"compilerOptions":{"baseUrl":"..","paths":{"@/*":["wrong/*"]}}}')
        self.assertFalse(self.analyse("core/orders.ts")["consumers"])
        self.assertIn("web/src/index.ts", self.analyse("wrong/lib/orders.ts")["consumers"])

    def test_local_workspace_and_lowercase_binding(self):
        put(
            self.root,
            "libs/kit/package.json",
            """{
          "name":"@org/kit", "exports":{"./rates":{"types":"./dist/rates.d.ts","import":"./dist/rates.js"}}
        }""",
        )
        put(self.root, "libs/kit/tsconfig.json", '{"compilerOptions":{"outDir":"dist","rootDir":"src"}}')
        put(self.root, "libs/kit/src/rates.ts", "export function price(q: number) {return q * 2}")
        put(self.root, "web/card.ts", "import { price as cost } from '@org/kit/rates'; cost(3)")
        put(self.root, "web/cart.spec.ts", "import './card';")
        self.commit(self.root)
        put(self.root, "libs/kit/src/rates.ts", "export function amount(q: number) {return 2*q}")
        result = self.analyse("libs/kit/src/rates.ts")
        self.assertEqual(result["tests"], ["web/cart.spec.ts"])
        self.assertEqual([f["code"] for f in result["findings"]], ["export-removed"])
        self.assertEqual(result["findings"][0]["evidence"], "price")

    def test_same_spelling_imported_elsewhere_is_not_a_break(self):
        put(self.root, "common.ts", "export type Order = {x: string}\nexport type Bill = number")
        put(self.root, "other.ts", "export type Order = string")
        put(self.root, "view.ts", "import {Bill} from './common'; import {Order} from './other';")
        self.commit(self.root)
        put(self.root, "common.ts", "export type Bill = number")
        result = self.analyse("common.ts")
        self.assertFalse(result["findings"])

    def test_python_module_import_keeps_origin(self):
        put(self.root, "srv/fees.py", "def compute(x):\n    return x\n")
        put(self.root, "srv/view.py", "from . import fees as rates\nprint(rates.compute(2))\n")
        put(self.root, "tests/test_fees.py", "from srv.view import display\n")
        self.commit(self.root)
        put(self.root, "srv/fees.py", "def amount(x):\n    return x\n")
        result = self.analyse("srv/fees.py")
        self.assertEqual(result["consumers"], ["srv/view.py"])
        self.assertEqual([f["code"] for f in result["findings"]], ["export-removed"])

    def test_deep_uses_the_consumer_worktrees_config(self):
        from workmesh.service import report

        config = '{"compilerOptions":{"paths":{"@cart":["./common.ts"]}}}'
        put(self.root, "tsconfig.json", config)
        put(self.root, "new.ts", "export type Order = {id: number}")
        self.commit(self.root)
        peer = self.tree()
        put(self.root, "common.ts", "export interface Cart {}")
        put(peer, "tsconfig.json", config.replace("common.ts", "new.ts"))
        put(peer, "read.ts", "import type {Order} from '@cart'")
        with closing(Store(Repo(self.root))) as db:
            alerts = report(db, deep=True)["alerts"]
            self.assertFalse([a for a in alerts if a["code"] == "export-removed"])
            put(peer, "tsconfig.json", config)
            self.assertIn("export-removed", {a["code"] for a in report(db, deep=True)["alerts"]})

    def test_identical_module_names_in_distinct_apps(self):
        for app in ("store", "ops"):
            put(self.root, app + "/tsconfig.json", '{"compilerOptions":{"paths":{"@/*":["src/*"]}}}')
            put(self.root, app + "/src/model.ts", "export interface Product {}")
            put(self.root, app + "/src/reader.ts", "import {Product} from '@/model'")
        with closing(Store(Repo(self.root))) as db:
            graph = index_project(db, ["store/src/model.ts"])["graph"]
            self.assertEqual(graph["ops/src/reader.ts"], ["ops/src/model.ts"])
            self.assertEqual(graph["store/src/reader.ts"], ["store/src/model.ts"])
