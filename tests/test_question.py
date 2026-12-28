"""A person sees one ready question when two conversations meet, and both follow the reply."""

import json
import os
import time
from contextlib import closing

from support import Conversations, put
from test_hooks import event

from workmesh.git import Repo
from workmesh.hook import handle
from workmesh.mcp import dispatch
from workmesh.question import routine
from workmesh.service import publish
from workmesh.shell import writes
from workmesh.state import Store, actor_id


class QuestionTest(Conversations):
    asking = True

    def setUp(self):
        super().setUp()
        self.thread("one", title="Página de Usuario")
        self.thread("two", title="RentCast en el mapa")

    def store(self):
        return closing(Store(Repo(self.root)))

    def join(self, session, client="claude", paths=("common.ts",), **plan):
        """Start a conversation and share its plan the way an agent does."""
        handle(client, event(self.root, client, session, "SessionStart"))
        with self.store() as db:
            actor = actor_id(db.repo, client, session)
            args = {"actor": actor, "title": "Change " + session, "paths": list(paths), **plan}
            return actor, dispatch(db, "workmesh_plan", args)

    def edit(self, session, path="common.ts", client="claude", when="PreToolUse"):
        return handle(client, event(self.root, client, session, when, path))

    def prompt(self, session, client="claude"):
        return json.dumps(
            handle(client, event(self.root, client, session, "UserPromptSubmit")), ensure_ascii=False
        )

    @staticmethod
    def held(reply):
        return reply.get("hookSpecificOutput", reply).get("permissionDecision", reply.get("decision")) == "deny"

    @staticmethod
    def call(text):
        """The exact input that the agent has to copy into its question tool."""
        return json.JSONDecoder().raw_decode(text[text.index("exactly this input: ") + 20 :])[0]

    def discuss(self, actor, case, **args):
        with self.store() as db:
            return dispatch(db, "workmesh_discuss", {"actor": actor, "case": case, **args})

    def test_the_second_plan_on_a_file_gets_one_ready_question(self):
        _, first = self.join("one")
        _, second = self.join("two")
        self.assertNotIn("question", first)
        box = self.call(second["question"])["questions"][0]
        self.assertEqual(box["header"], "Workmesh")
        self.assertIn("«Página de Usuario» también está cambiando common.ts", box["question"])
        self.assertEqual(len(box["options"]), 3)
        self.assertTrue(all(o["label"] and o["description"] for o in box["options"]))

    def test_each_client_gets_the_input_of_its_own_tool(self):
        self.join("one")
        self.thread("cx", driver="codex", title="Codex")
        self.thread("ag", driver="antigravity", title="Antigravity")
        codex = self.join("cx", "codex")[1]["question"]
        self.assertIn("request_user_input_async", codex)
        self.assertEqual(set(self.call(codex)["questions"][0]), {"title", "options"})
        gravity = self.join("ag", "antigravity")[1]["question"]
        self.assertIn("ask_question", gravity)
        self.assertEqual(set(self.call(gravity)["questions"][0]), {"question", "options", "is_multi_select"})

    def test_an_edit_without_the_question_is_held_once(self):
        self.join("one")
        for client, driver in (("claude", None), ("codex", "codex"), ("antigravity", "antigravity")):
            with self.subTest(client):
                name = "late-" + client
                self.thread(name, driver=driver or "claudeAgent", title=name)
                first = self.edit(name, client=client)
                self.assertTrue(self.held(first), first)
                self.assertIn("held this edit once", json.dumps(first))
                self.assertFalse(self.held(self.edit(name, client=client)))

    def test_only_one_of_the_two_chats_asks(self):
        self.join("one")
        self.join("two")
        heard = self.prompt("one")
        self.assertIn("«RentCast en el mapa» ya está preguntando cómo seguir con common.ts", heard)
        self.assertNotIn("exactly this input", heard)
        self.assertFalse(self.held(self.edit("one")))

    def test_the_other_chat_learns_the_reply_even_without_an_overlap(self):
        other, _ = self.join("one")
        actor, plan = self.join("two")
        case = plan["question"].split("Workmesh question ")[1][:16]
        self.assertEqual(self.discuss(actor, case)["next"], "ask")
        self.assertEqual(self.discuss(other, case)["next"], "pending")
        self.discuss(actor, case, answer="Lo hace el otro chat")
        with self.store() as db:
            publish(db, "claude", "two", actor=actor, title="Other work", paths=["else.ts"], replace=True)
        heard = self.prompt("one")
        self.assertIn("ya se decidió cómo seguir con common.ts", heard)
        self.assertEqual(self.discuss(other, case)["answer"], "Lo hace el otro chat")
        self.assertNotIn("ya se decidió", self.prompt("one"))

    def test_a_decided_pair_is_not_asked_again_that_day(self):
        self.join("one", paths=("common.ts", "more.ts"))
        actor, plan = self.join("two")
        self.discuss(actor, plan["question"].split("Workmesh question ")[1][:16], answer="Seguir los dos")
        self.age(3600)
        self.assertNotIn("question", self.join("two", paths=("common.ts", "more.ts"))[1])
        self.assertFalse(self.held(self.edit("two")))
        self.assertFalse(self.held(self.edit("one", "more.ts")))

    def test_only_the_chat_that_asks_records_the_reply(self):
        other, _ = self.join("one")
        _, plan = self.join("two")
        with self.assertRaises(ValueError):
            self.discuss(other, plan["question"].split("Workmesh question ")[1][:16], answer="No")

    def test_an_unanswered_question_returns_with_the_next_message(self):
        self.join("one")
        self.join("two")
        self.assertIn("exactly this input", self.prompt("two"))
        self.assertNotIn("exactly this input", self.prompt("two"))
        with self.store() as db:
            db.db.execute("UPDATE notices SET seen=seen-1000")
        self.assertIn("exactly this input", self.prompt("two"))

    def test_a_settled_chat_leaves_nothing_to_ask(self):
        self.join("one")
        self.settle("one", time.time() + 1)
        self.assertNotIn("question", self.join("two")[1])
        self.assertFalse(self.held(self.edit("two")))

    def test_a_third_chat_gets_one_question_that_names_both(self):
        first, _ = self.join("one")
        self.join("two", paths=("else.ts",))
        self.join("two", paths=("common.ts",))
        self.thread("three", title="Tercera")
        actor, plan = self.join("three")
        text = self.call(plan["question"])["questions"][0]["question"]
        self.assertIn("«Página de Usuario»", text)
        self.assertIn("«RentCast en el mapa»", text)
        self.assertIn("también están cambiando common.ts", text)
        case = plan["question"].split("Workmesh question ")[1][:16]
        self.discuss(actor, case, answer="Seguir los tres")
        self.assertEqual(self.discuss(first, case)["answer"], "Seguir los tres")
        self.assertFalse(self.held(self.edit("three")))

    def test_lists_that_every_change_touches_never_ask(self):
        for path in (
            "web/src/lib/translations/es.ts",
            "web/src/lib/changelog-data.ts",
            "package-lock.json",
            "docs/plan.md",
            "packages/db-types/src/database.types.ts",
        ):
            self.assertTrue(routine(path), path)
        for path in ("backend/src/domains/fill/application-repository.ts", "web/src/styles/customer-page.css"):
            self.assertFalse(routine(path), path)
        self.join("one", paths=("src/translations/es.ts",))
        self.assertNotIn("question", self.join("two", paths=("src/translations/es.ts",))[1])

    def test_a_helper_conversation_never_asks_nor_is_asked_about(self):
        self.join("one")
        self.thread("helper", title="Helper", lineage={"relationshipToParent": "subagent"})
        self.assertNotIn("question", self.join("helper")[1])
        self.assertFalse(self.held(self.edit("helper")))
        self.settle("one", time.time() + 1)
        self.assertNotIn("question", self.join("two")[1])

    def test_a_pair_that_disagrees_and_shares_a_file_gets_one_question(self):
        self.join("one", propose={"order.submit": "manual"})
        actor, plan = self.join("two", propose={"order.submit": "on-save"})
        self.assertIn("no coinciden en order.submit", plan["question"])
        self.discuss(actor, plan["question"].split("Workmesh question ")[1][:16], answer="Decidirlo después")
        self.assertFalse(self.held(self.edit("two")))
        self.assertFalse(self.held(self.edit("one")))

    def test_opposite_proposals_ask_with_both_values(self):
        self.join("one", paths=(), propose={"order.submit": "manual"})
        plan = self.join("two", paths=(), propose={"order.submit": "on-save"})[1]
        box = self.call(plan["question"])["questions"][0]
        self.assertIn("order.submit", box["question"])
        self.assertEqual([o["label"] for o in box["options"]][:2], ["on-save", "manual"])

    def shell(self, session, command, root=None):
        return handle(
            "claude",
            {
                "session_id": session,
                "hook_event_name": "PostToolUse",
                "cwd": str(root or self.root),
                "tool_name": "Bash",
                "tool_input": {"command": command},
                "tool_response": {"stdout": "error: a later step failed"},
            },
        )

    def test_a_change_from_the_terminal_asks_right_after_it(self):
        self.join("one")
        tree = self.tree()
        put(tree, "common.ts", "changed by a script")
        reply = self.shell("two", f"cd {tree.as_posix()} && python fix.py")
        self.assertEqual(reply["decision"], "block")
        self.assertIn("«Página de Usuario» también está cambiando common.ts", reply["reason"])
        self.assertNotIn("decision", self.shell("two", f"cd {tree.as_posix()} && python fix.py"))

    def test_a_terminal_change_counts_as_the_work_of_its_chat(self):
        tree = self.tree()
        put(tree, "common.ts", "changed by a script")
        self.assertNotIn("decision", self.shell("one", "python fix.py", tree))
        # The other chat runs something later in the same folder. The author stays the same.
        self.shell("two", "python other.py", tree)
        with self.store() as db:
            rows = db.db.execute("SELECT COUNT(DISTINCT actor) FROM touches").fetchone()[0]
        self.assertEqual(rows, 1)
        self.assertIn("también está cambiando common.ts", self.join("two")[1]["question"])

    def test_commands_and_old_changes_leave_no_trace(self):
        self.join("one")
        file = put(self.root, "common.ts", "older")
        os.utime(file, (time.time() - 3600,) * 2)
        self.assertEqual(self.shell("two", "python fix.py --note NEVER_RECORD_COMMAND"), {})
        put(self.root, "common.ts", "newer")
        self.shell("two", "python fix.py --note NEVER_RECORD_COMMAND")
        with self.store() as db:
            self.assertNotIn("NEVER_RECORD_COMMAND", "".join(db.db.iterdump()))

    def test_reading_commands_never_reach_the_ledger(self):
        for command in ("git diff | head", "sed -n 1,20p a.ts", "grep -rn x . 2>/dev/null", "ls -la 2>&1"):
            self.assertFalse(writes(command), command)
        for command in (
            "cat > a.ts <<EOF",
            "sed -i s/a/b/ a.ts",
            '"$PY" -I x.py; python3 fix.py',
            "git apply p.diff",
            "echo a >> b.md",
        ):
            self.assertTrue(writes(command), command)

    def test_work_that_already_reached_the_base_does_not_ask(self):
        tree = self.tree("done")
        put(tree, "common.ts", "finished")
        self.shell("one", "python fix.py", tree)
        self.commit(tree)
        put(self.root, "common.ts", "finished")
        self.commit(self.root)
        self.assertNotIn("question", self.join("two")[1])

    def test_without_t3_two_terminals_still_get_the_question(self):
        self.base.unlink()
        self.join("one")
        plan = self.join("two")[1]
        self.assertIn("otra conversación de Claude", self.call(plan["question"])["questions"][0]["question"])
