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
    def test_redeclaring_a_closed_plan_reactivates_only_ended_sessions(self):
        from test_hooks import event

        from workmesh.hook import handle

        handle("codex", event(self.root, "codex", "ended", "SessionStart"))
        actor = invoke(self.root, init() + [call("status")])[-1]["result"]["structuredContent"][
            "sessions"
        ][0]["id"]
        handle("codex", event(self.root, "codex", "ended", "SessionEnd"))
        msgs = [
            call("plan", actor=actor, title="Resume draft"),
            call("plan", actor=actor, status="blocked"),
            call("plan", actor=actor, title="Keep waiting"),
            call("plan", actor=actor, status="done"),
            call("plan", actor=actor, paths=["common.ts"]),
        ]
        replies = invoke(self.root, init() + msgs)[1:]
        self.assertEqual(
            [r["result"]["structuredContent"]["status"] for r in replies],
            ["active", "blocked", "blocked", "done", "done"],
        )

    def test_status_preserves_observed_edits_plans_and_changed_sources(self):
        from test_hooks import event

        from workmesh.hook import handle

        handle("codex", event(self.root, "codex", "editor", path="common.ts"))
        plan = call("plan", title="Check consumer", paths=["common.ts"])
        results = invoke(self.root, init() + [plan, call("status")])
        data = results[-1]["result"]["structuredContent"]
        for group in ("sessions", "work"):
            modes = {r["path_modes"]["common.ts"] for r in data[group] if "common.ts" in r["paths"]}
            self.assertEqual(modes, {"edit", "plan"})
        cli = subprocess.check_output(
            [sys.executable, "-IBS", str(ROOT / "run.py"), "status"], cwd=self.root
        ).decode()
        self.assertIn("common.ts (edición notificada)", cli)
        self.assertIn("common.ts (plan)", cli)
        (self.root / "common.ts").write_text("changed outside both sessions")
        result = invoke(self.root, init() + [call("status")])[-1]["result"]["structuredContent"]
        self.assertEqual({s["path_modes"]["common.ts"] for s in result["sessions"]}, {"recheck"})
        self.assertTrue(any(w["attribution"] == "unknown" for w in result["work"]))

    def test_confirmed_overlap_does_not_certify_a_conflict_or_authorship(self):
        from test_hooks import event

        from workmesh.hook import handle

        for i, session in enumerate(("one", "two")):
            (self.root / "common.ts").write_text(f"export const revision = {i}")
            handle("codex", event(self.root, "codex", session, path="common.ts"))
        view = invoke(self.root, init() + [call("status")])[-1]["result"]["structuredContent"]
        item = next(a for a in view["alerts"] if a["code"] == "same-file")
        self.assertEqual(item["confidence"], "observed")
        self.assertEqual(item["next"], "inform")
        self.assertEqual({s["path_modes"]["common.ts"] for s in view["sessions"]}, {"edit", "recheck"})

    def test_repeated_post_events_without_byte_changes_do_not_prove_an_overlap(self):
        from test_hooks import event

        from workmesh.hook import handle

        for session in ("one", "two"):
            handle("codex", event(self.root, "codex", session, path="common.ts"))
        view = invoke(self.root, init() + [call("status")])[-1]["result"]["structuredContent"]
        alert = next(a for a in view["alerts"] if a["code"] == "same-file")
        self.assertEqual(alert["confidence"], "inferred")
        self.assertEqual(alert["next"], "inform")

    def test_worktree_overlap_requires_a_modified_version_in_both_checkouts(self):
        from test_hooks import event

        from workmesh.hook import handle

        peer = self.tree()
        (self.root / "common.ts").write_text("export const first = 1")
        handle("codex", event(self.root, "codex", "a", path="common.ts"))
        for changed in (False, True):
            if changed:
                (peer / "common.ts").write_text("export const second = 1")
            handle("claude", event(peer, "claude", "b", path="common.ts"))
            view = invoke(self.root, init() + [call("status")])[-1]["result"]["structuredContent"]
            alert = next(a for a in view["alerts"] if a["code"] == "same-path" and "case" in a)
            self.assertEqual(alert["confidence"], "observed" if changed else "inferred")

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
