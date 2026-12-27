from contextlib import closing

from support import Project, put

from workmesh.git import Repo
from workmesh.impact import impact
from workmesh.privacy import MAX_FILE
from workmesh.state import Store


class LargeTypesTest(Project):
    def test_changed_type_past_normal_limit_with_consumer_and_negative_control(self):
        api = "libs/types/src/public.ts"
        generated = "export type Schema = {\n" + "".join(f"  cell_{i}: string\n" for i in range(11500))
        generated += "  zip: number\n}\nexport type Id = string\n"
        self.assertGreater(len(generated), MAX_FILE)
        source = put(self.root, api, generated)
        put(
            self.root,
            "tsconfig.json",
            '{"compilerOptions":{"paths":{"@shop/types":["libs/types/src/public.ts"]}}}',
        )
        put(self.root, "mobile/use.ts", "import type { Schema } from '@shop/types'")
        put(self.root, "admin/use.ts", "import type { Id } from '@shop/types'")
        self.commit(self.root)
        source.write_text(generated.replace("zip: number", "zip: 'HiddenTypeValue'"))
        with closing(Store(Repo(self.root))) as db:
            initial = impact(db, [api])
            self.assertTrue(initial["partial"])
            self.assertFalse(initial["findings"])
            result = impact(db, [api], deep=True)
            self.assertEqual(
                [(x["code"], x["files"][-1]) for x in result["findings"]],
                [("signature", "mobile/use.ts")],
            )
            self.assertEqual(result["coverage"]["surface_only"], 1)
            self.assertTrue(result["partial"])
            self.assertEqual(impact(db, [api], deep=True)["coverage"]["parsed"], 0)
            for f in db.path.parent.iterdir():
                self.assertNotIn(b"HiddenTypeValue", f.read_bytes())
            source.write_text(generated[:-28])
            self.assertFalse(impact(db, [api], deep=True)["findings"])

    def test_large_type_files_cannot_prove_deletion(self):
        put(self.root, "lib.ts", "export type Cost = number")
        put(self.root, "view.ts", "import {Cost} from './lib'")
        self.commit(self.root)
        for text in [
            "export type Other = number\n" + "// ignored\n" * 21000,
            "export type Other = string\n" + " " * ((1 << 20) + 1),
        ]:
            put(self.root, "lib.ts", text)
            with closing(Store(Repo(self.root))) as db:
                result = impact(db, ["lib.ts"], deep=True)
                self.assertTrue(result["partial"])
                self.assertFalse(result["findings"])
