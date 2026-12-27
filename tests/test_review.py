"""Regressions from the cross-platform review. No actual client installation used."""

import json
import sqlite3
import threading
import time
from contextlib import closing
from unittest.mock import patch

from support import Project, put
from test_hooks import event

from workmesh.git import Repo
from workmesh.hook import handle
from workmesh.privacy import allowed_name
from workmesh.service import publish, report
from workmesh.signals import analyse, delta
from workmesh.snapshot import features
from workmesh.state import Store, actor_id


class ReviewTest(Project):
    def test_descriptive_migration_filename_not_an_encoded_secret(self):
        a = "db/migrations/20261219165500_add_state_column_to_customer_orders.sql"
        b = "db/migrations/20261220101500_drop_tax_column_from_customer_orders.sql"
        self.assertTrue(allowed_name(a))
        for path in [
            "x" * 48 + ".sql",
            "db/migrations/20260101010101_add_" + "x" * 50 + ".sql",
            "db/migrations/20260101010101_add_secret_column_to_customer_orders.sql",
            "db/migrations/20260101010101_ghp_abcdefghijk_more_long_filler.sql",
        ]:
            self.assertFalse(allowed_name(path))
        put(self.root, a, "ALTER TABLE orders ADD COLUMN state TEXT;")
        put(self.tree(), b, "ALTER TABLE orders DROP COLUMN tax;")
        with closing(Store(Repo(self.root))) as db:
            self.assertIn("parallel-schema", [h["code"] for h in report(db)["alerts"]])

    def test_excluded_content_cannot_be_reintroduced_by_reader_or_old_hook(self):
        name = "margins.ts"
        raw = put(self.root, name, "export function MarginFormula() {}").read_bytes()
        with closing(Store(Repo(self.root))) as old, closing(Store(Repo(self.root))) as db:
            who = publish(old, "claude", "s", paths=[name], source=name, decide={"fees": "fixed"})["id"]
            db.configure({"exclude": [name]})
            features(old, name, raw)
            with self.assertRaises(ValueError):
                old.update(who, "claude", files={name: ("edit", {"partial": True})})
            self.assertFalse(db.db.execute("SELECT path FROM touches WHERE path=?", (name,)).fetchall())
            self.assertFalse(
                db.db.execute("SELECT source FROM declarations WHERE source=?", (name,)).fetchall()
            )
            self.assertFalse(
                db.db.execute("SELECT key FROM cache WHERE data LIKE '%MarginFormula%'").fetchall()
            )
            self.assertIsNotNone(db.get(who))
            db.configure({"exclude": []})
            self.assertFalse(db.touches(who))

    def test_array_and_buffer_literals_are_not_tables(self):
        for code in [
            "Buffer.from('Review_Canary','base64')",
            "Array.from('Review_Canary')",
            "app.get('/x',h); res.json({names:['A','Review_Canary','B']})",
        ]:
            self.assertNotIn("review_canary", json.dumps(analyse("view.ts", code.encode())).lower())

    def test_apostrophes_do_not_disclose_literals_or_hide_exports(self):
        before = b"export function A() {return <p>Do not</p>}\nconst msg='Review_Canary'\nexport function Quote(){}"
        for prefix in [
            "export function A() {return <p>Don't</p>}",
            "const A = x => x.replace(/'/g, '')",
            "const f = (a) => "
            + chr(96)
            + "x "
            + "$"
            + "{"
            + chr(96)
            + "Review_Canary"
            + chr(96)
            + "}"
            + chr(96),
        ]:
            after = prefix + "\nconst msg='Review_Canary'\nexport function Quote(){}"
            with self.subTest(prefix=prefix):
                meta = analyse("view.tsx", after.encode())
                self.assertNotIn("Review_Canary", json.dumps(meta))
                self.assertNotIn("Quote", delta(meta, analyse("view.tsx", before))["removed"])
                put(self.root, "view.tsx", after)
                handle("claude", event(self.root, "claude", "one", path="view.tsx"))
                with closing(Store(Repo(self.root))) as db:
                    for file in db.path.parent.iterdir():
                        self.assertNotIn(b"Review_Canary", file.read_bytes())

    def test_200ms_writer_does_not_lose_the_edit(self):
        with closing(Store(Repo(self.root))) as db:
            ready = threading.Event()

            def hold():
                with closing(sqlite3.connect(db.path, isolation_level=None)) as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    ready.set()
                    time.sleep(0.2)
                    conn.rollback()

            worker = threading.Thread(target=hold)
            worker.start()
            self.assertTrue(ready.wait(2))
            handle("claude", event(self.root, "claude", "late", path="common.ts"))
            worker.join()
            self.assertIn("common.ts", db.touches(actor_id(db.repo, "claude", "late")))

    def test_failed_render_must_not_consume_a_notice(self):
        payload = event(self.root, "claude", "test", path="common.ts")
        probe = patch("workmesh.hook.evaluate", side_effect=TimeoutError)
        with probe, self.assertRaises(TimeoutError):
            handle("claude", payload)
        self.assertIn("For substantive", str(handle("claude", payload)))
        self.assertNotIn("For substantive", str(handle("claude", payload)))

    def test_truncating_mentions_alone_does_not_hide_valid_removals(self):
        text = "\n".join(f"const Value{i} = Compute{i}(1)" for i in range(150))
        old = analyse("f.ts", ("export function readOrder() {}\n" + text).encode())
        new = analyse("f.ts", text.encode())
        self.assertTrue(new["partial"])
        self.assertIn("readOrder", delta(new, old)["removed"])
