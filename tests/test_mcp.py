import json
import subprocess
import sys

from support import ROOT, Project


def invoke(root, messages):
    stream = "".join(json.dumps({"jsonrpc": "2.0", **m}) + "\n" for m in messages)
    p = subprocess.run(
        [sys.executable, "-IBS", str(ROOT / "run.py"), "mcp"],
        input=stream,
        cwd=root,
        text=True,
        check=False,
        capture_output=True,
        timeout=10,
    )
    if p.returncode or p.stderr:
        raise AssertionError(p.stderr[:200])
    return [json.loads(line) for line in p.stdout.splitlines()]


def init():
    return [
        {
            "method": "initialize",
            "id": 0,
            "params": {
                "protocolVersion": "2025-11-25",
                "clientInfo": {"name": "test", "version": "1"},
                "capabilities": {},
            },
        },
        {"method": "notifications/initialized"},
    ]


def call(name, **args):
    return {"method": "tools/call", "params": {"name": "workmesh_" + name, "arguments": args}, "id": 3}


class MCPTest(Project):
    def test_cli_stdio_new_and_legacy_handshakes(self):
        response = invoke(
            self.root, init() + [{"id": 1, "method": "tools/list"}, {"id": 2, "method": "ping"}]
        )
        self.assertEqual(response[0]["result"]["protocolVersion"], "2025-11-25")
        exposed = {t["name"] for t in response[1]["result"]["tools"]}
        self.assertIn("workmesh_status", exposed)
        self.assertNotIn("workmesh_verify", exposed)
        self.assertEqual(len(response), 3)
        meta = {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
        }
        r = invoke(
            self.root,
            [
                {"id": 1, "method": "server/discover", "params": {"_meta": meta}},
                {"id": 2, "method": "tools/list", "params": {"_meta": meta}},
                {
                    "id": 3,
                    "method": "tools/list",
                    "params": {
                        "_meta": {**meta, "io.modelcontextprotocol/protocolVersion": "2099-01-01"}
                    },
                },
            ],
        )
        self.assertIn("2026-07-28", r[0]["result"]["supportedVersions"])
        self.assertEqual(r[1]["result"]["resultType"], "complete")
        for row in r[:2]:
            self.assertEqual(row["result"]["cacheScope"], "private")
            self.assertGreater(row["result"]["ttlMs"], 0)
        self.assertEqual(r[2]["error"]["code"], -32022)

    def test_cross_process_exchange(self):
        peer = self.tree()
        a = invoke(
            self.root,
            init()
            + [call("plan", title="invoice totals", paths=["common.ts"], provide={"invoice": "2"})],
        )[-1]["result"]["structuredContent"]
        b = invoke(peer, init() + [call("plan", title="UI totals", use={"invoice": "1"})])[-1]["result"][
            "structuredContent"
        ]
        out = invoke(
            peer,
            init()
            + [
                call("status", actor=b["id"]),
                call("send", actor=b["id"], to=a["id"], message="maintain v1"),
            ],
        )
        self.assertEqual(out[1]["result"]["structuredContent"]["alerts"][0]["code"], "contract-mismatch")
        mid = out[2]["result"]["structuredContent"]["id"]
        mail = invoke(
            self.root,
            init() + [call("inbox", actor=a["id"]), call("ack", actor=a["id"], message_id=mid)],
        )
        self.assertEqual(mail[1]["result"]["structuredContent"]["messages"][0]["id"], mid)
        self.assertTrue(mail[2]["result"]["structuredContent"]["acknowledged"])

    def test_rejects_malformed_arguments_cross_repo_and_secrets(self):
        messages = [
            call("plan", title="token=UNSAFE-VALUE"),
            call("plan", title="ok", paths=["../hidden"]),
            call("status", root=str(self.tmp)),
            call("status", deep="false"),
            call("verify", command="ls"),
        ]
        out = invoke(self.root, init() + messages)
        self.assertTrue(all("error" in m or m["result"].get("isError") for m in out[1:]))
        self.assertNotIn("UNSAFE-VALUE", json.dumps(out))
        self.assertTrue(invoke(self.tmp, init() + [call("status")])[-1]["result"]["isError"])
        self.assertIn("error", invoke(self.root, [call("status")])[0])

    def test_publishing_a_plan_gives_immediate_scoped_feedback(self):
        out = invoke(
            self.root,
            init()
            + [
                call("plan", title="mobile", use={"vouchers": "v1"}),
                call("plan", title="server", provide={"vouchers": "v2"}),
            ],
        )
        peer, current = [r["result"]["structuredContent"] for r in out[1:]]
        self.assertEqual(current["related"][0]["peer"], peer["id"])
        self.assertEqual(current["related"][0]["code"], "contract-mismatch")
        self.assertNotIn("title", current["related"][0])

    def test_focused_status_keeps_requester_and_relevant_contract_with_small_limit(self):
        actor = invoke(self.root, init() + [call("plan", title="reader", use={"tax": "v1"})])[-1][
            "result"
        ]["structuredContent"]["id"]
        result = invoke(
            self.root,
            init()
            + [
                call("plan", title="service", provide={"tax": "v2"}),
                call("plan", title="unrelated", provide={"stock": "v2"}),
            ],
        )
        peer, unrelated = (r["result"]["structuredContent"]["id"] for r in result[1:])
        result = invoke(
            self.root,
            init()
            + [
                call("plan", actor=unrelated, status="active"),
                call("status", actor=actor, limit=2),
            ],
        )
        data = result[-1]["result"]["structuredContent"]
        self.assertEqual([s["id"] for s in data["sessions"]], [actor, peer])
        self.assertEqual([c["name"] for c in data["claims"]], ["tax", "tax"])
        self.assertTrue(data["more"])
