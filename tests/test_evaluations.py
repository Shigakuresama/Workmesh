"""Ten independent, read-only MCP questions over a fresh demo repository."""

import xml.etree.ElementTree as ET

from support import ROOT, Project, put
from test_mcp import call, init, invoke


def fixture(project):
    root = project.root
    put(root, "routes.ts", "app.get('/api/orders/:id', order); res.json({price: 4})")
    put(root, "mobile/Card.test.ts", "import {Order} from '../common'; checkOrder()")
    project.commit(root)
    api = project.tree("api")
    put(api, "routes.ts", "app.get('/api/orders/:id', order); res.json({total: 4})")
    put(root, "mobile/Card.ts", "const data=fetch('/api/orders/42'); show(data.price)")
    put(root, "docs/migration.md", "Check Order in common.ts before changing.")
    provider = read(api, "plan", title="API totals", provide={"orders": "v2"}, paths=["routes.ts"])
    consumer = read(root, "plan", title="Mobile orders", use={"orders": "v1"}, paths=["mobile/Card.ts"])
    read(api, "send", actor=provider["id"], to=consumer["id"], message="Keep price for mobile v1")
    return provider["id"], consumer["id"]


def read(root, tool, **args):
    result = invoke(root, init() + [call(tool, **args)])[-1]["result"]
    if result["isError"]:
        raise AssertionError("Demo request failed")
    return result["structuredContent"]


def answers(root, provider, consumer):
    status = read(root, "status", actor=consumer, limit=16)
    claims = {d["actor"]: d["value"] for d in status["claims"] if d["name"] == "orders"}
    branches = {s["id"]: s["branch"] for s in status["sessions"]}
    kinds = {h["code"]: h for h in status["alerts"]}
    return [
        status["tree_count"],
        claims[provider],
        claims[consumer],
        kinds["contract-mismatch"]["code"],
        kinds["api-field-removed"]["evidence"].rsplit(" → ", 1)[-1],
        read(root, "inbox", actor=consumer)["messages"][0]["body"],
        branches[next(src for src, dst in status["dependencies"] if dst == consumer)],
        read(root, "impact", paths=["common.ts"])["tests"][0],
        read(root, "inspect", path="common.ts", symbol="Order")["documentation"][0],
        read(root, "impact", paths=["docs/migration.md"])["indexed"],
    ]


class EvaluationTest(Project):
    def test_mcp_answers(self):
        keys = fixture(self)
        actual = answers(self.root, *keys)
        questions = ET.parse(ROOT / "tests/evaluation.xml").getroot().findall("qa_pair")
        self.assertEqual(len(actual), len(questions))
        self.assertEqual(len(questions), 10)
        for pair, value in zip(questions, actual):
            with self.subTest(question=pair.findtext("question")):
                self.assertEqual(str(value), pair.findtext("answer"))
