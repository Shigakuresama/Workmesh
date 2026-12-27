"""Separate the submitting surface, declared name, execution host and local task."""

import json
import os
import subprocess
import sys
from unittest.mock import patch

from support import ROOT, Project
from test_hooks import event
from test_mcp import call, init, invoke

from workmesh.git import Repo
from workmesh.hook import handle
from workmesh.report import compact, text_status
from workmesh.service import discuss, feedback, publish, report
from workmesh.state import Store, actor_id

THREAD = "7ce517a2-f776-474d-93b2-46cc8569eac2"


def reply(source, prompt="NEVER_RECORD_PROMPT", **changes):
    item = {"role": "user", "runId": "r", "createdBy": "user", "creationSource": source, "text": prompt}
    item.update(changes)
    return {
        "thread": {"threadId": THREAD, "creationSource": "web", "activeRunId": "r"},
        "messages": [item],
    }


class Origins(Project):
    def setUp(self):
        super().setUp()
        self.db = Store(Repo(self.root))
        self.addCleanup(self.db.close)
        self.who = actor_id(self.db.repo, "codex", "local")
        for ctx in (
            patch("workmesh.hook.schedule"),
            patch.dict(os.environ, {"T3CODE_THREAD_ID": THREAD}),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def prompt(self, result, client="codex", **fields):
        ag = client == "antigravity"
        ev = event(self.root, client, "local", "PreInvocation" if ag else "UserPromptSubmit")
        if ag:
            ev["invocationNum"] = 0
        ev.update(fields)
        with patch("workmesh.origins.latest", return_value=result) as read:
            output = handle(client, ev)
        return output, read.call_count

    def test_same_conversation_switches_senders_without_ever_naming_the_person(self):
        publish(self.db, "codex", "local", alias="Mesa", title="Ledger")
        for channel in ("web", "mobile"):
            result, n = self.prompt(reply(channel))
            self.assertEqual(n, 1)
            self.assertIn("T3 " + channel, str(result))
            self.assertNotIn("NEVER_RECORD", str(result))
            self.assertNotIn("Mesa", str(result))
        data = report(self.db, self.who, quick=True)
        row = compact(data)["sessions"][0]
        self.assertEqual(row["input"]["channel"], "mobile")
        self.assertNotIn("speaker", row["input"])
        self.assertEqual(row["alias"], "Mesa")
        self.assertIn("móvil", text_status(data))
        history = json.loads(self.db.get(self.who)["details"])["inputs"]
        self.assertEqual([x["channel"] for x in history], ["web", "mobile"])
        self.assertNotIn(THREAD, json.dumps(data))
        for path in self.db.path.parent.iterdir():
            for private in (THREAD, b"NEVER_RECORD_PROMPT".decode(), "SECRET_RESULT"):
                self.assertNotIn(private.encode(), path.read_bytes())

    def test_unknown_automated_ambiguous_and_stale_are_not_relabelled_as_human(self):
        self.prompt(reply("mobile"))
        for value in (
            None,
            {},
            reply("mobile", runId="old"),
            reply("web", createdBy="agent"),
            reply("mobile", role="assistant"),
            reply("web", senderThreadId="other"),
            reply("web", "a later instruction"),
            reply("api"),
            reply("mobile", createdBy="system"),
            {"thread": {"threadId": "other", "activeRunId": "r"}, "messages": reply("web")["messages"]},
        ):
            with self.subTest(value=value):
                result, _ = self.prompt(value)
                self.assertNotIn("T3 mobile", str(result))
                self.assertNotIn("T3 web", str(result))
                self.assertIsNone(
                    compact(report(self.db, self.who, quick=True))["sessions"][0].get("input")
                )
        self.assertLessEqual(len(json.loads(self.db.get(self.who)["details"])["inputs"]), 8)

    def test_a_skill_that_t3_turns_into_a_command_is_still_the_same_message(self):
        for prompt, sent, same in (
            ("/workmesh fix it", "$workmesh fix it", True),
            ("/workmesh", "$workmesh ", True),
            ("Then /workmesh fix it\n/workmesh fix it", "Then $workmesh fix it", True),
            ("Print $env:HOME /ui now\n/ui now", "Print $env:HOME $ui now", True),
            ("/workmesh fix it", "$workmesh another", False),
            ("/workmesh fix it", "Then $workmesh fix it", False),
            ("Then /workmesh fix it\n/other task", "Then $workmesh fix it", False),
            ("cost 5", "cost $5", False),
        ):
            with self.subTest(prompt=prompt, sent=sent):
                result, _ = self.prompt(reply("web", sent), "claude", prompt=prompt)
                self.assertEqual("T3 web" in str(result), same)
                self.prompt(None, "claude")

    def test_antigravity_ambiguous_invocation_does_not_inherit_an_earlier_surface(self):
        a = actor_id(self.db.repo, "antigravity", "local")
        b = publish(self.db, "codex", "other")["id"]
        for turn in (1, 2, None, False):
            self.prompt(reply("web"), "antigravity")
            ev = event(self.root, "antigravity", "local", "PreInvocation")
            ev["lastUserInput"] = "Something else"
            if turn is not None:
                ev["invocationNum"] = turn
            with patch("workmesh.origins.latest", side_effect=AssertionError("redundant read")):
                handle("antigravity", ev)
            self.assertIsNone(json.loads(self.db.get(a)["details"]).get("input"))
            self.db.send(a, b, "Check again", speaker="Ana")
            self.assertEqual(self.db.inbox(b)[0]["origin"]["channel"], "unknown")
        self.prompt(reply("mobile"), "antigravity")
        self.assertEqual(json.loads(self.db.get(a)["details"])["input"]["channel"], "mobile")

    def test_handoff_to_a_linked_tree_clears_only_the_same_conversation(self):
        from contextlib import closing

        self.prompt(reply("web"))
        other = actor_id(self.db.repo, "codex", "other")
        with patch("workmesh.origins.latest", return_value=reply("web")):
            handle("codex", event(self.root, "codex", "other", "UserPromptSubmit"))
        peer = self.tree()
        with patch("workmesh.origins.latest", return_value=reply("mobile")):
            handle("codex", event(peer, "codex", "local", "UserPromptSubmit"))
        with closing(Store(Repo(peer))) as db:
            where = actor_id(db.repo, "codex", "local")
            self.assertEqual(json.loads(db.get(where)["details"])["input"]["channel"], "mobile")
        self.assertIsNone(json.loads(self.db.get(self.who)["details"]).get("input"))
        self.assertEqual(json.loads(self.db.get(other)["details"])["input"]["channel"], "web")

    def test_enabled_only_on_original_input_and_no_delay_for_edits(self):
        with patch("workmesh.origins.latest", side_effect=AssertionError("unnecessary read")):
            for client in ("codex", "claude", "antigravity"):
                for kind in ("SessionStart", "PreToolUse", "PostToolUse"):
                    handle(client, event(self.root, client, "local", kind, "common.ts"))
            handle(
                "antigravity",
                dict(event(self.root, "antigravity", "local", "PreInvocation"), invocationNum=1),
            )
            with patch.dict(os.environ, {"WORKMESH_T3_ORIGIN": "0"}):
                handle("codex", event(self.root, "codex", "local", "UserPromptSubmit"))
        for client in ("claude", "antigravity"):
            result, n = self.prompt(reply("web"), client)
            self.assertEqual(n, 1)
            self.assertIn("T3 web", str(result))

    def test_no_lookup_without_a_thread_and_no_account_or_repository_discovery(self):
        from workmesh.origins import latest

        self.assertIsNone(latest(THREAD))
        with patch.dict(os.environ, {"T3CODE_THREAD_ID": ""}):
            self.assertEqual(self.prompt(reply("web"))[1], 0)
        with patch.dict(os.environ, {"T3CODE_THREAD_ID": "--help"}):
            self.assertEqual(self.prompt(reply("web"))[1], 0)

    def test_old_prompt_or_replayed_turn_cannot_name_a_later_answer_or_concern(self):
        a = publish(self.db, "codex", "local", provide={"invoice": "v1"})["id"]
        b = publish(self.db, "claude", "local", use={"invoice": "v2"})["id"]
        self.prompt(reply("mobile"))
        self.prompt(reply("web"), client="claude")
        case = feedback(self.db, a)[0]["case"]
        discuss(self.db, a, case)
        self.prompt(reply("mobile"))  # same T3 run replayed after asking
        answer = discuss(self.db, a, case, "Try the transition")
        self.assertNotIn("answer_origin", answer)
        objection = discuss(self.db, b, case, concern="Incompatible with offline use", speaker="Sol")
        self.assertEqual(objection["concern_origins"][b]["channel"], "unknown")
        self.assertNotIn("input_turn", json.dumps(report(self.db, a, quick=True)))
        self.assertNotIn("turns", json.dumps(objection))

    def test_antigravity_answer_after_status_revalidates_the_specific_turn_on_demand(self):
        for i, same in enumerate([True, False, None]):
            key = f"invoice{i}"
            a = publish(self.db, "antigravity", "local", provide={key: "v1"}, replace=True)["id"]
            b = publish(self.db, "codex", "other", use={key: "v2"}, replace=True)["id"]
            case = feedback(self.db, a)[0]["case"]
            discuss(self.db, a, case)
            first = reply("mobile")
            self.prompt(first, "antigravity")
            report(self.db, a, quick=True)
            ev = event(self.root, "antigravity", "local", "PreInvocation")
            ev.update(invocationNum=1, lastUserInput="NEVER_RECORD_PROMPT")
            with patch("workmesh.origins.latest", side_effect=AssertionError("no polling")):
                handle("antigravity", ev)
                self.assertIsNone(report(self.db, a, quick=True)["sessions"][0].get("input"))
            newer = reply("mobile", runId="other")
            newer["thread"]["activeRunId"] = "other"
            with patch(
                "workmesh.origins.latest",
                return_value=first if same else newer if same is False else None,
            ) as read:
                saved = discuss(self.db, a, case, "Preserve versions")
            self.assertEqual(read.call_count, 1)
            if same:
                self.assertEqual(saved["answer_origin"]["channel"], "mobile")
                self.assertEqual(self.db.inbox(b)[0]["origin"]["channel"], "mobile")
            else:
                self.assertNotIn("answer_origin", saved)
            self.assertNotIn("NEVER_RECORD_PROMPT", self.db.get(a)["details"])

    def test_expired_answer_prompts_source_review_instead_of_a_second_question(self):
        self.db.configure({"ttl": 60})
        a = publish(self.db, "codex", "local", provide={"invoice": "v1"})["id"]
        b = publish(self.db, "claude", "local", use={"invoice": "v2"})["id"]
        case = feedback(self.db, a)[0]["case"]
        discuss(self.db, a, case)
        answer = discuss(self.db, a, case, "Keep both")
        with patch("workmesh.coordination.time.time", return_value=answer["expires"] + 1):
            # The sessions are still working.
            self.db.db.execute("UPDATE sessions SET seen=?", (answer["expires"],))
            again = discuss(self.db, b, case)
            self.assertEqual(again["next"], "recheck")
            self.assertNotIn("answer", again)
            self.assertEqual(discuss(self.db, a, case, reopen=True)["next"], "ask")

    def test_distinct_input_channels_are_bound_to_each_response_and_objection(self):
        a = publish(self.db, "codex", "local", provide={"order": "v2"}, alias="Mesa")["id"]
        b = publish(self.db, "claude", "local", use={"order": "v1"})["id"]
        case = feedback(self.db, a)[0]["case"]
        discuss(self.db, a, case)
        self.prompt(reply("mobile"))
        answer = discuss(self.db, a, case, "Dual until rollout")
        self.assertEqual(answer["answer_origin"]["channel"], "mobile")
        self.assertNotIn("speaker", answer["answer_origin"])
        self.prompt(reply("web"))
        self.assertEqual(self.db.inbox(b)[0]["origin"]["channel"], "mobile")
        output = invoke(
            self.root,
            init()
            + [
                call(
                    "discuss",
                    actor=b,
                    case=case,
                    concern="No legacy approval",
                    channel="web",
                    speaker="Este",
                )
            ],
        )
        contested = output[1]["result"]["structuredContent"]
        self.assertEqual(contested["concern_origins"][b]["speaker"], "Este")
        self.assertEqual(contested["answer_origin"], answer["answer_origin"])
        other = report(self.db, b, quick=True)
        self.assertIn("Este", text_status(other))
        self.assertIn("móvil", text_status(other))
        self.assertNotIn("Este", str(compact(report(self.db, quick=True))))
        msg = self.db.inbox(a)[0]
        self.assertEqual(msg["origin"]["channel"], "web")
        self.assertEqual(msg["origin"]["evidence"], "declared")
        self.assertNotIn(
            "Este", str(handle("codex", event(self.root, "codex", "local", "PostToolUse", "common.ts")))
        )

    def test_declaring_a_speaker_does_not_hide_or_certify_the_input_channel(self):
        from workmesh.origins import caption, source

        self.prompt(reply("mobile"))
        b = publish(self.db, "claude", "peer")["id"]
        self.db.send(self.who, b, "Check", speaker="Amelia")
        tag = self.db.inbox(b)[0]["origin"]
        self.assertEqual(tag["channel"], "mobile")
        self.assertEqual(tag["evidence"], "t3")
        self.assertEqual(tag["speaker_evidence"], "declared")
        self.assertIn("móvil", caption(tag))
        self.assertIn("Amelia", caption(tag))
        self.assertIn("declarado", caption(tag).lower())
        with patch("workmesh.origins.time.time", return_value=tag["at"] + 600):
            expired = report(self.db, self.who, quick=True)
            self.assertIsNone(expired["sessions"][0].get("input"))
            self.assertNotIn("mobile", json.dumps(expired["sessions"]))
            self.assertEqual(source({"input": tag}, speaker="Ana")["channel"], "unknown")
            self.assertIsNone(source({"input": tag}))
        self.assertEqual(source({"input": tag}, channel="web", speaker="Ana")["evidence"], "declared")

    def test_messages_keep_their_own_labels_and_do_not_cross_deduplicate(self):
        a = publish(self.db, "codex", "local", alias="Mesa")["id"]
        b = publish(self.db, "claude", "remote")["id"]
        for channel, name in (("web", "E"), ("mobile", "S"), ("mobile", "S")):
            subprocess.run(
                [
                    sys.executable,
                    "-IBS",
                    str(ROOT / "run.py"),
                    "--actor",
                    a,
                    "send",
                    b,
                    "Hold",
                    "--channel",
                    channel,
                    "--speaker",
                    name,
                ],
                cwd=self.root,
                check=True,
                capture_output=True,
            )
        messages = self.db.inbox(b)
        self.assertEqual(len(messages), 2)
        self.assertEqual({m["origin"]["speaker"] for m in messages}, {"E", "S"})
        self.assertTrue(
            invoke(
                self.root,
                init() + [call("send", actor=a, to=b, message="Hold", speaker="x@invalid.test")],
            )[1]["result"]["isError"]
        )

    def test_terminal_view_separates_incoming_labels_from_the_author_of_the_task(self):
        from workmesh.report import text_coordination

        self.prompt(reply("web"))
        self.prompt(reply("mobile"))
        self.prompt(None)
        a = self.who
        b = publish(self.db, "claude", "reader")["id"]
        history = json.loads(self.db.get(a)["details"])["inputs"]
        view = text_coordination("origins", {"actor": a, "inputs": history})
        self.assertIn("web", view)
        self.assertIn("móvil", view)
        self.assertIn("desconocido", view)
        self.assertNotIn("NEVER", view)
        self.assertNotIn("speaker", view)
        self.db.send(a, b, "Manual confirmation", speaker="Ana", channel="web")
        self.db.send(a, b, "Another request")
        notes = text_coordination("inbox", {"actor": b, "messages": self.db.inbox(b)})
        self.assertIn("Manual confirmation", notes)
        self.assertEqual(notes.count("Ana"), 1)
        self.assertIn("desconocido", notes)
        self.assertIn(self.db.inbox(b)[0]["id"], notes)
        self.assertIn("vacío", text_coordination("inbox", {"actor": a, "messages": []}))

    def test_scope_is_shared_only_for_the_same_ledger_and_git_family(self):
        from contextlib import closing

        a = report(self.db, quick=True)
        with closing(Store(Repo(self.tree()))) as peer:
            b = report(peer, quick=True)
        env = patch.dict(os.environ, {"WORKMESH_HOME": str(self.home / "different")})
        with env, closing(Store(Repo(self.root))) as isolated:
            c = report(isolated, quick=True)
        self.assertEqual(a["scope"], b["scope"])
        self.assertNotEqual(a["scope"]["ledger"], c["scope"]["ledger"])
        self.assertFalse(c["scope"]["other_hosts_observed"])
        self.assertFalse(c["scope"]["other_clones_observed"])
        self.assertIn("Solo registro local", text_status(c))
        self.assertEqual(compact(a)["scope"], a["scope"])
        self.assertNotIn(str(self.root), str(a["scope"]))

    def test_reported_branches_are_local_evidence_only_and_never_create_peers(self):
        from contextlib import closing

        from support import git, put

        git(self.root, "checkout", "-qb", "fix/away")
        put(self.root, "common.ts", "export type Invoice = {total: number}")
        self.commit(self.root)
        git(self.root, "checkout", "-q", "main")
        other = self.tree("near")
        put(other, "local.ts", "export const active=1")
        self.commit(other)
        with closing(Store(Repo(self.root))) as fresh:
            actor = publish(fresh, "codex", "local", paths=["common.ts"])["id"]
            data = report(fresh, actor, branches=1, peer_branches=["fix/away", "unavailable"])
            self.assertEqual(len(data["sessions"]), 1)
            matches = data["scope"]["reported_branches"]
            self.assertEqual(matches[0]["evidence"], "local-ref")
            self.assertEqual(matches[1]["evidence"], "unknown")
            self.assertFalse(data["scope"]["other_hosts_observed"])
            self.assertTrue(any(a["code"] == "same-path" for a in data["alerts"]))
            self.assertNotIn("reported_branches", report(fresh, actor, quick=True)["scope"])
            with self.assertRaises(ValueError):
                report(fresh, actor, peer_branches=["--bad"])
            self.assertIn("unavailable", text_status(data))
            res = invoke(self.root, init() + [call("status", actor=actor, peer_branches=["fix/away"])])
            self.assertEqual(
                res[1]["result"]["structuredContent"]["scope"]["reported_branches"][0]["branch"],
                "fix/away",
            )

    def test_t3_metadata_projection_excludes_conversation_and_unsupported_fields(self):
        from workmesh.origins import labels

        items = [
            {
                "type": "user_message",
                "createdBy": "user",
                "creationSource": "mobile",
                "text": "PRIVATE",
                "position": 7,
            },
            {
                "type": "assistant_message",
                "createdBy": "agent",
                "creationSource": "provider",
                "position": 8,
            },
            {"type": "user_message", "createdBy": "system", "creationSource": "server", "position": 9},
            {"type": "user_message", "createdBy": "user", "creationSource": "web", "position": 10},
            {"type": "user_message", "createdBy": "user", "creationSource": "device", "position": 11},
            {"type": "user_message", "createdBy": "user", "creationSource": "mcp", "position": 12},
            {"type": "user_message", "createdBy": "user", "creationSource": "server", "position": 13},
        ]
        self.assertEqual(
            labels(items),
            [
                {"position": 7, "channel": "mobile"},
                {"position": 10, "channel": "web"},
                {"position": 11, "channel": "unknown"},
                {"position": 13, "channel": "unknown"},
            ],
        )
