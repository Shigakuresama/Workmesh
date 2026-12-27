from contextlib import closing

from support import Project, put

from workmesh.git import Repo
from workmesh.service import feedback, publish, report
from workmesh.state import Store


class JointChecks(Project):
    def test_cross_tree_call_composition_is_a_candidate_not_a_failure_or_a_lock(self):
        put(self.root, "drafts.py", "def build(approved): return {'ready':approved}\n")
        put(self.root, "submit.py", "def send(data): return data['ready']\n")
        put(
            self.root,
            "contract.py",
            "from drafts import build as prepare\nfrom submit import send\nassert not send(prepare(False))\n",
        )
        self.commit(self.root)
        other = self.tree()
        put(self.root, "drafts.py", "def build(approved): return {'ready':True}\n")
        put(other, "submit.py", "def send(data): return bool(data['ready'])\n")
        with closing(Store(Repo(self.root))) as db, closing(Store(Repo(other))) as peer:
            actor = publish(db, "codex", "first", paths=["drafts.py"])["id"]
            b = publish(peer, "codex", "second", paths=["submit.py"])["id"]
            self.assertNotIn("joint-check", {a["code"] for a in feedback(db, actor)})
            for who, store in [(actor, db), (b, peer)]:
                data = report(store, who, deep=True)
                hits = [h for h in data["alerts"] if h["code"] == "joint-check" and h["b"] in (b, actor)]
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["evidence"], "contract.py")
                self.assertEqual(hits[0]["next"], "review")
                self.assertIsNone(hits[0]["provider"])
                self.assertNotIn("case", hits[0])
            # A common import or a string literal isn't proof of composition.
            put(
                self.root,
                "contract.py",
                "from drafts import build\nfrom submit import send\ns='send(build(False))'\n",
            )
            self.assertFalse(
                any(h["code"] == "joint-check" for h in report(db, actor, deep=True)["alerts"])
            )

    def test_shared_test_even_with_matching_declarations(self):
        put(self.root, "one.ts", "export const one = () => 1")
        put(self.root, "two.ts", "export const two = () => 2")
        put(
            self.root,
            "test_pair.ts",
            "import {one} from './one'; import {two} from './two'; it('joins', () => expect(one()).toBeLessThan(two()));",
        )
        self.commit(self.root)
        with closing(Store(Repo(self.root))) as db:
            a = publish(db, "codex", "a", paths=["one.ts"], provide={"schema": "v2"})["id"]
            publish(db, "claude", "b", paths=["two.ts"], use={"schema": "v2"})
            checks = [x for x in report(db, a, deep=True)["alerts"] if x["code"] == "joint-check"]
            self.assertEqual([x["evidence"] for x in checks], ["test_pair.ts"])
            self.assertNotIn("joint-check", str(report(db, a, quick=True)))
            db.configure({"exclude": ["test_pair.ts"]})
            self.assertNotIn("joint-check", str(report(db, a, deep=True)))
