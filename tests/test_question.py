"""A person sees one ready question when two conversations meet, and both follow the reply."""

import json
import os
import time
from contextlib import closing
from unittest.mock import patch

from support import Conversations, put
from test_hooks import event

import workmesh.git as git_module
from workmesh import question
from workmesh.git import Repo
from workmesh.hook import handle
from workmesh.mcp import dispatch
from workmesh.question import reserve_delivery, routine
from workmesh.report import text_coordination
from workmesh.service import publish, session_nodes
from workmesh.shell import ran, writes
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

    def delete(self, session, path):
        return json.dumps(
            handle("codex", event(self.root, "codex", session, "PreToolUse", path, True)), ensure_ascii=False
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

    def steps(self, actor):
        """What a report says about each finding of this session with another one."""
        with self.store() as db:
            return {a["next"] for a in dispatch(db, "workmesh_status", {"actor": actor})["alerts"]}

    @staticmethod
    def case(plan):
        return plan["question"].split("Workmesh question ")[1][:16]

    def shift(self, field, seconds, drop=()):
        """Age a moment that the open questions keep."""
        with self.store() as db:
            for key, data in db.db.execute("SELECT key,data FROM cache WHERE key GLOB 'box:*'").fetchall():
                row = {k: v for k, v in json.loads(data).items() if k not in drop}
                row[field] = row.get(field, 0) - seconds
                db.db.execute("UPDATE cache SET data=? WHERE key=?", (json.dumps(row), key))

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
        case = self.case(plan)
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
        self.discuss(actor, self.case(plan), answer="Seguir los dos")
        self.age(3600)
        self.assertNotIn("question", self.join("two", paths=("common.ts", "more.ts"))[1])
        self.assertFalse(self.held(self.edit("two")))
        self.assertFalse(self.held(self.edit("one", "more.ts")))

    def test_only_the_chat_that_asks_records_the_reply(self):
        other, _ = self.join("one")
        _, plan = self.join("two")
        with self.assertRaises(ValueError):
            self.discuss(other, self.case(plan), answer="No")

    def test_an_unanswered_question_returns_with_the_next_message(self):
        self.join("one")
        self.join("two")
        self.assertNotIn("exactly this input", self.prompt("two"))
        self.shift("leased", 1000)
        self.shift("sent", 1000)
        self.assertIn("exactly this input", self.prompt("two"))
        self.assertNotIn("exactly this input", self.prompt("two"))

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
        case = self.case(plan)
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

    def test_a_person_who_is_away_does_not_stop_the_work(self):
        self.join("one")
        self.assertIn("asked not to be asked now, do not open it", self.join("two")[1]["question"])

    def test_a_pair_that_disagrees_and_shares_a_file_gets_one_question(self):
        self.join("one", propose={"order.submit": "manual"})
        actor, plan = self.join("two", propose={"order.submit": "on-save"})
        self.assertIn("no coinciden en order.submit", plan["question"])
        self.discuss(actor, self.case(plan), answer="Decidirlo después")
        self.assertFalse(self.held(self.edit("two")))
        self.assertFalse(self.held(self.edit("one")))

    def test_only_what_the_box_shows_counts_as_asked(self):
        self.join("one", propose={"orders": "v1", "billing": "v1"})
        self.thread("other", title="Otro archivo")
        self.join("other", paths=("else.ts",))
        actor, plan = self.join("two", paths=("else.ts",), propose={"orders": "v2", "billing": "v2"})
        # Nobody has asked about this file yet, so the third chat can ask instead of waiting for nothing.
        seen, told = [], self.prompt("other")
        self.assertIn("también está cambiando else.ts", told)
        for _ in range(3):
            seen.append(self.call(plan["question"])["questions"][0]["question"])
            self.discuss(actor, self.case(plan), answer="Lo de este chat")
            heard = self.prompt("two")
            if "exactly this input" not in heard:
                break
            plan = {"question": json.loads(heard)["hookSpecificOutput"]["additionalContext"]}
        self.assertEqual(len(seen), 2)
        for part in ("no coinciden en billing", "no coinciden en orders"):
            self.assertEqual(sum(part in text for text in seen), 1, part)

    def test_every_value_of_a_disagreement_is_an_option(self):
        self.join("one", paths=(), propose={"orders": "v1"})
        self.join("two", paths=(), propose={"orders": "v1"})
        self.thread("three", title="Tercera")
        self.thread("four", title="Cuarta")
        self.join("three", paths=(), propose={"orders": "v3"})
        box = self.call(self.join("four", paths=(), propose={"orders": "v4"})[1]["question"])["questions"][0]
        self.assertEqual({o["label"] for o in box["options"]}, {"v4", "v1", "v3", "Decidirlo después"})

    def test_the_same_disagreement_is_asked_in_one_chat(self):
        self.join("one", paths=(), propose={"orders": "v2"})
        asker, plan = self.join("two", paths=(), propose={"orders": "v1"})
        self.thread("three", title="Tercera")
        late, other = self.join("three", paths=(), propose={"orders": "v1"})
        self.assertNotIn("question", other)
        self.assertIn("«RentCast en el mapa» ya está preguntando cómo seguir con orders", self.prompt("three"))
        self.assertEqual(self.discuss(late, self.case(plan))["next"], "pending")
        self.discuss(asker, self.case(plan), answer="Queda v2")
        self.assertIn("ya se decidió cómo seguir con orders", self.prompt("three"))
        # Another value was not in that box, so somebody has to ask about it.
        self.thread("four", title="Cuarta")
        self.assertIn("question", self.join("four", paths=(), propose={"orders": "v4"})[1])

    def test_a_new_value_is_a_new_question_unless_the_person_chose_it(self):
        self.join("one", paths=(), propose={"orders": "v1"})
        actor, plan = self.join("two", paths=(), propose={"orders": "v2"})
        self.discuss(actor, self.case(plan), answer="Queda V5 en los dos")
        self.assertNotIn("question", self.join("two", paths=(), propose={"orders": "v5"})[1])
        self.assertIn("Aquí: 5", self.join("two", paths=(), propose={"orders": "5"})[1]["question"])
        self.assertIn("Aquí: v3", self.join("two", paths=(), propose={"orders": "v3"})[1]["question"])

    def test_a_reply_names_whole_versions(self):
        for answer, same in (("Usar v3.1 en ambos", False), ("Usar v3-beta", False), ("Queda v3.", True)):
            row = {"answer": answer}
            self.assertEqual(question._chosen("v3", row), same, answer)
        self.assertFalse(question._chosen("auto", {"answer": "Guardado semi-auto o automático"}))

    def test_a_second_declaration_of_the_same_chat_is_compared_too(self):
        self.join("one", paths=(), provide={"orders": "v1"})
        actor, plan = self.join("two", paths=(), use={"orders": "v2"})
        self.discuss(actor, self.case(plan), answer="Queda v1")
        both = self.join("two", paths=(), use={"orders": "v1"}, propose={"orders": "v3"})[1]
        options = self.call(both["question"])["questions"][0]["options"]
        self.assertEqual([o["label"] for o in options], ["v1", "v3", "Decidirlo después"])

    def test_a_reopened_question_goes_before_an_older_reply(self):
        self.join("one", paths=(), provide={"orders": "v1"})
        actor, first = self.join("two", paths=(), use={"orders": "v2"})
        self.discuss(actor, self.case(first), answer="Queda v1")
        second = self.join("two", paths=(), use={"orders": "v2"}, propose={"orders": "v3"})[1]
        self.discuss(actor, self.case(second), answer="Queda v2")
        self.join("two", paths=(), use={"orders": "v2"}, propose={"orders": "v2"})
        self.assertEqual(self.discuss(actor, self.case(second), reopen=True)["next"], "ask")
        self.assertEqual(self.steps(actor), {"pending"})
        self.discuss(actor, self.case(second), answer="Queda v1 y v2")
        self.assertEqual(self.steps(actor), {"answered"})

    def test_a_box_that_another_reply_settled_does_not_silence_its_chat(self):
        self.join("one", paths=(), propose={"orders": "v1"})
        actor, plan = self.join("two", paths=(), propose={"orders": "v2"})
        self.thread("three", title="Tercera")
        self.assertIn("question", self.join("three", paths=(), propose={"orders": "v3"})[1])
        self.discuss(actor, self.case(plan), answer="Queda v3")
        # The order of the two boxes does not matter, not even within one second.
        with self.store() as db:
            db.db.execute("UPDATE cache SET seen=seen-5 WHERE key=?", (question.PREFIX + self.case(plan),))
        self.thread("four", title="Cuarta")
        with patch("workmesh.mcp.question", return_value={}):
            self.join("four", paths=("common.ts",))
        later = self.join("three", paths=("common.ts",), propose={"orders": "v3"})[1]
        self.assertIn("«Cuarta» también está cambiando common.ts", later["question"])

    def test_long_values_are_compared_whole(self):
        start = "guardar en cada cambio del carrito sin esperar a que nadie pulse "
        self.assertGreater(len(start), 60)
        self.join("one", paths=(), propose={"orders": start + "nada"})
        actor, plan = self.join("two", paths=(), propose={"orders": start + "Pagar"})
        self.discuss(actor, self.case(plan), answer="Lo de este chat")
        self.thread("three", title="Tercera")
        self.assertIn("question", self.join("three", paths=(), propose={"orders": start + "Enviar"})[1])

    def test_a_chat_outside_a_box_never_reads_its_reply(self):
        self.join("one", paths=(), propose={"orders": "v2"})
        asker, plan = self.join("two", paths=(), propose={"orders": "v1"})
        self.discuss(asker, self.case(plan), answer="Queda v2")
        with self.store() as db:
            db.configure({"questions": False})
        self.thread("three", title="Tercera")
        outside, _ = self.join("three", paths=(), propose={"orders": "v1"})
        with self.store() as db:
            seen = dispatch(db, "workmesh_status", {"actor": outside})
        self.assertNotIn("Queda v2", str(seen))
        self.assertEqual({a["next"] for a in seen["alerts"]}, {"inform"})

    def test_a_question_that_was_never_shown_moves_to_the_other_chat(self):
        self.join("one")
        self.join("two")
        self.assertNotIn("exactly this input", self.prompt("one"))
        self.shift("at", 60, drop=("sent", "leased"))
        self.assertIn("exactly this input", self.prompt("one"))

    def test_a_hold_that_was_cut_off_does_not_silence_the_next_file(self):
        self.join("one")
        self.thread("three", title="Tercera")
        self.join("three", paths=("more.ts",))
        self.assertTrue(self.held(self.edit("two")))
        self.shift("at", 60, drop=("sent", "leased", "held"))
        reply = self.edit("two", "more.ts")
        self.assertTrue(self.held(reply), reply)
        self.assertIn("more.ts", json.dumps(reply))

    def test_a_disagreement_says_nothing_about_the_files_of_two_other_chats(self):
        with patch("workmesh.mcp.question", return_value={}):
            self.join("one", paths=("common.ts", "more.ts"), propose={"orders": "v1"})
            self.join("two", propose={"orders": "v1"})
        self.thread("three", title="Tercera")
        plan = self.join("three", paths=("more.ts",), propose={"orders": "v3"})[1]
        self.assertIn("comparten more.ts", plan["question"])
        self.assertIn("«Página de Usuario» también está cambiando common.ts", self.prompt("two"))

    def test_two_chats_of_a_box_can_still_ask_about_a_file_it_did_not_show(self):
        with patch("workmesh.mcp.question", return_value={}):
            self.join("one", paths=("common.ts", "else.ts"))
            self.join("two", paths=("more.ts", "else.ts"))
        self.thread("three", title="Tercera")
        self.assertIn("common.ts, more.ts", self.join("three", paths=("common.ts", "more.ts"))[1]["question"])
        self.assertIn("«Página de Usuario» también está cambiando else.ts", self.prompt("two"))

    def test_many_closed_chats_do_not_hide_the_one_that_asked(self):
        with patch("workmesh.mcp.question", return_value={}):
            self.join("one")
        actor, plan = self.join("two")
        self.thread("three", title="Tercera")
        self.join("three")
        with self.store() as db:
            row = dict(db.get(actor))
            marks = ",".join("?" * len(row))
            for i in range(140):
                values = {**row, "id": f"{i:016x}", "status": "done", "seen": row["seen"] - 5}
                db.db.execute(f"INSERT INTO sessions({','.join(values)}) VALUES({marks})", [*values.values()])
            db.db.execute("UPDATE sessions SET seen=seen-60 WHERE id=?", (actor,))
            self.assertNotIn(actor, {s["id"] for s in db.sessions()})
        self.prompt("one")
        self.assertEqual(self.discuss(actor, self.case(plan))["next"], "ask")

    def test_a_chat_that_asked_while_another_was_reading_is_not_taken_for_closed(self):
        with patch("workmesh.mcp.question", return_value={}):
            self.join("one")
            reader, _ = self.join("two")
        self.thread("three", title="Tercera")
        with self.store() as db:
            before = {n["id"]: n for n in session_nodes(db)[1]}
            actor, plan = self.join("three")
            question.review(db, reader, [], before)
        self.assertEqual(self.discuss(actor, self.case(plan))["next"], "ask")

    def test_the_ordinary_case_and_the_box_share_one_reply(self):
        other, _ = self.join("one")
        with patch("workmesh.mcp.question", return_value={}):
            actor, plan = self.join("two")
        ordinary = next(item["case"] for item in plan["related"] if item.get("case"))
        plan = self.join("two")[1]
        self.assertNotEqual(ordinary, self.case(plan))
        # From here on, reports lead to the box.
        self.assertEqual({item["case"] for item in plan["related"]}, {self.case(plan)})
        self.assertEqual(self.discuss(actor, ordinary)["next"], "ask")
        self.discuss(actor, self.case(plan), answer="Seguir en paralelo")
        self.assertEqual(self.discuss(actor, ordinary)["answer"], "Seguir en paralelo")
        self.assertEqual(self.steps(actor), {"answered"})
        with self.assertRaises(ValueError):
            self.discuss(actor, self.case(plan), answer="Otra cosa")
        self.discuss(other, self.case(plan), concern="Aquí no sirve")
        self.assertEqual(self.steps(actor), {"contested"})
        self.assertIn("Hay desacuerdo", self.prompt("two"))
        self.assertEqual(
            self.discuss(actor, self.case(plan))["objections"],
            [{"from": "the other conversation", "note": "Aquí no sirve"}],
        )
        self.assertEqual(self.discuss(actor, self.case(plan), reopen=True)["next"], "ask")
        self.assertEqual(self.discuss(actor, self.case(plan), answer="Otra cosa")["next"], "answered")

    def test_a_held_deletion_does_not_open_a_second_question(self):
        self.join("one")
        request = event(self.root, "codex", "two", "PreToolUse", "common.ts", True)
        held = handle("codex", request)
        self.assertIn("va a borrar common.ts", json.dumps(held, ensure_ascii=False))
        self.assertNotIn("exactly this input", self.prompt("one"))
        self.assertFalse(self.held(self.edit("one")))

    def test_a_new_plan_keeps_the_question_of_its_conversation(self):
        self.join("one")
        actor, plan = self.join("two")
        self.assertNotIn("question", self.join("two", replace=True)[1])
        self.assertNotIn("exactly this input", self.prompt("two"))
        self.assertEqual(self.discuss(actor, self.case(plan), answer="Seguir")["next"], "answered")

    def test_two_edits_at_once_are_held_only_once(self):
        self.join("one")
        _, plan = self.join("two")
        self.shift("leased", 5)
        self.shift("sent", 5)
        with self.store() as db:
            self.assertEqual([reserve_delivery(db, self.case(plan), hold=True) for _ in "ab"], [True, False])
        # The hook that reserved it was stopped before it could answer.
        for field in ("leased", "held", "sent"):
            self.shift(field, 60)
        with self.store() as db:
            self.assertTrue(reserve_delivery(db, self.case(plan), hold=True))

    def test_a_chat_closed_without_a_reply_leaves_the_question_to_the_rest(self):
        with patch("workmesh.mcp.question", return_value={}):
            self.join("one")
            self.join("two")
        self.thread("three", title="Tercera")
        self.assertIn("question", self.join("three")[1])
        self.assertIn("«Tercera» ya está preguntando", self.prompt("two"))
        self.settle("three", time.time() + 1)
        heard = self.prompt("two")
        self.assertIn("exactly this input", heard)
        self.assertNotIn("Tercera", heard)

    def test_an_unrelated_edit_reserves_nothing(self):
        self.join("one", paths=("common.ts",))
        self.thread("late", title="Tarde")
        handle("claude", event(self.root, "claude", "late", "SessionStart"))
        with self.store() as db, patch("workmesh.mcp.question", return_value={}):
            actor = actor_id(db.repo, "claude", "late")
            dispatch(db, "workmesh_plan", {"actor": actor, "title": "Late work", "paths": ["common.ts"]})
        self.edit("late", "unrelated.ts")
        with self.store() as db:
            self.assertEqual(question._rows(db), {})
        self.assertTrue(self.held(self.edit("late")))

    def test_a_reply_is_never_lost_as_undelivered(self):
        other, _ = self.join("one")
        actor, plan = self.join("two")
        self.discuss(actor, self.case(plan), answer="Seguir")
        self.shift("at", 3600, drop=("sent",))
        self.prompt("one")
        self.assertEqual(self.discuss(other, self.case(plan))["answer"], "Seguir")

    def test_a_deletion_only_answers_for_its_own_files(self):
        self.join("one", paths=("common.ts", "more.ts"))
        request = event(self.root, "codex", "two", "PreToolUse", "common.ts", True)
        held = handle("codex", request)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertNotIn("more.ts", held)
        with self.store() as db:
            actor = actor_id(db.repo, "codex", "two")
        self.discuss(actor, self.case({"question": held}), answer="No borrarlo todavía")
        self.assertTrue(self.held(self.edit("two", "more.ts", "codex")))

    def test_a_second_deletion_asks_only_about_its_own_file(self):
        self.join("one", paths=("common.ts", "more.ts"))
        first = json.loads(self.delete("two", "common.ts"))["hookSpecificOutput"]["permissionDecisionReason"]
        with self.store() as db:
            actor = actor_id(db.repo, "codex", "two")
        self.discuss(actor, self.case({"question": first}), answer="Borrarlo")
        (self.root / "common.ts").unlink()
        handle("codex", event(self.root, "codex", "two", "PostToolUse", "common.ts", True))
        self.assertIn("va a borrar more.ts y", self.delete("two", "more.ts"))
        self.assertEqual(self.discuss(actor, self.case({"question": first}))["items"], ["common.ts"])

    def test_a_reply_by_hand_about_edits_does_not_allow_a_deletion(self):
        self.join("one")
        with patch("workmesh.mcp.question", return_value={}):
            actor, plan = self.join("two", "codex")
        ordinary = next(item["case"] for item in plan["related"] if item.get("case"))
        self.assertEqual(self.discuss(actor, ordinary)["next"], "ask")
        self.discuss(actor, ordinary, answer="Los dos pueden editar")
        self.assertFalse(self.held(self.edit("two", client="codex")))
        self.assertIn("va a borrar common.ts", self.delete("two", "common.ts"))

    def test_a_reply_by_hand_stays_when_a_box_asks_about_another_file(self):
        with patch("workmesh.mcp.question", return_value={}):
            self.join("one", paths=("common.ts", "more.ts"))
            actor, plan = self.join("two")
        ordinary = next(item["case"] for item in plan["related"] if item.get("case"))
        self.discuss(actor, ordinary)
        self.discuss(actor, ordinary, answer="A mano")
        plan = self.join("two", paths=("common.ts", "more.ts"))[1]
        self.assertIn("cambiando more.ts", plan["question"])
        self.discuss(actor, self.case(plan), answer="Con la caja")
        self.assertEqual(self.discuss(actor, ordinary)["answer"], "A mano")

    def test_a_peer_with_files_in_two_worktrees(self):
        tree = self.tree()
        self.join("one", paths=("common.ts",))
        with closing(Store(Repo(tree))) as db:
            publish(db, "claude", "one", title="Other half", paths=["more.ts"])
            lineage = question.json.loads(db.db.execute("SELECT details FROM sessions LIMIT 1").fetchone()[0])
            db.db.execute("UPDATE sessions SET details=?", (json.dumps({"lineage": lineage["lineage"]}),))
        for path in ("common.ts", "more.ts"):
            self.edit("two", path, "codex")
        patch_text = "*** Begin Patch\n*** Delete File: common.ts\n*** Delete File: more.ts\n*** End Patch"
        request = event(self.root, "codex", "two", "PreToolUse", "common.ts", True)
        request["tool_input"]["command"] = patch_text
        self.assertIn("va a borrar common.ts, more.ts", json.dumps(handle("codex", request), ensure_ascii=False))

    def test_a_case_settled_by_hand_is_not_asked_again(self):
        self.join("one", paths=(), propose={"orders": "v1"})
        with patch("workmesh.mcp.question", return_value={}), self.store() as db:
            handle("claude", event(self.root, "claude", "two", "SessionStart"))
            actor = actor_id(db.repo, "claude", "two")
            args = {"actor": actor, "title": "By hand", "propose": {"orders": "v2"}}
            ordinary = dispatch(db, "workmesh_plan", args)["related"][0]["case"]
        self.assertEqual(self.discuss(actor, ordinary)["next"], "ask")
        self.discuss(actor, ordinary, answer="v2")
        self.assertNotIn("question", self.join("two", paths=(), propose={"orders": "v2"})[1])

    def test_a_retry_with_another_name_keeps_the_first_author(self):
        self.join("one")
        actor, plan = self.join("two")
        self.discuss(actor, self.case(plan), answer="Seguir", speaker="Ana", channel="mobile")
        again = self.discuss(actor, self.case(plan), answer="Seguir", speaker="Luis", channel="web")
        self.assertEqual(again["answer_origin"]["speaker"], "Ana")

    def test_old_plans_do_not_ask_from_either_side(self):
        self.join("one")
        self.age(25 * 3600)
        self.assertNotIn("question", self.join("two")[1])
        self.assertNotIn("exactly this input", self.prompt("one"))

    def test_many_shared_files_cost_few_git_calls(self):
        names = [f"src/part{n}.ts" for n in range(24)]
        for name in names:
            put(self.root, name, "base")
        self.commit(self.root)
        trees = [self.tree("left"), self.tree("right")]
        for session, tree in zip(("one", "two"), trees):
            for name in names:
                put(tree, name, "changed in " + session)
            handle("claude", event(tree, "claude", session, "SessionStart"))
            with closing(Store(Repo(tree))) as db:
                publish(db, "claude", session, actor=actor_id(db.repo, "claude", session), paths=names)
                db.db.execute("UPDATE touches SET mode='edit', meta=json_set(meta,'$.stamp','x')")
        with closing(Store(Repo(trees[1]))) as db, patch("workmesh.git.git", wraps=git_module.git) as calls:
            nodes = session_nodes(db)[1]
            calls.reset_mock()
            question._merged(db, nodes, set(names))
        self.assertLess(calls.call_count, 12)

    def test_a_person_at_a_terminal_can_read_the_question_and_its_reply(self):
        self.join("one")
        actor, plan = self.join("two")
        self.assertIn("exactly this input", text_coordination("plan", dict(plan, title="")))
        reply = self.discuss(actor, self.case(plan), answer="Seguir")
        self.assertIn("esta conversación", text_coordination("discuss", reply))

    def test_an_excluded_file_leaves_the_questions(self):
        self.join("one")
        actor, plan = self.join("two")
        with self.store() as db:
            db.configure({"exclude": ["unrelated.ts"]})
        self.assertEqual(self.discuss(actor, self.case(plan))["next"], "ask")
        with self.store() as db:
            db.configure({"exclude": ["common.ts"]})
        with self.assertRaises(ValueError):
            self.discuss(actor, self.case(plan))

    def test_an_excluded_file_keeps_a_disagreement_about_a_name(self):
        self.join("one", paths=(), propose={"session.expiry": "30m"})
        actor, plan = self.join("two", paths=(), propose={"session.expiry": "60m"})
        with self.store() as db:
            db.configure({"exclude": ["unrelated.ts"]})
        self.assertEqual(self.discuss(actor, self.case(plan))["next"], "ask")

    def test_opposite_proposals_ask_with_both_values(self):
        self.join("one", paths=(), propose={"order.submit": "manual"})
        plan = self.join("two", paths=(), propose={"order.submit": "on-save"})[1]
        box = self.call(plan["question"])["questions"][0]
        self.assertIn("order.submit", box["question"])
        self.assertEqual([o["label"] for o in box["options"]][:2], ["on-save", "manual"])

    def shell(self, session, command, root=None, event="PostToolUse", lasted=400):
        return handle(
            "claude",
            {
                "session_id": session,
                "hook_event_name": event,
                "cwd": str(root or self.root),
                "tool_name": "Bash",
                "tool_input": {"command": command},
                "tool_response": {"stdout": "error: a later step failed"},
                "duration_ms": lasted,
            },
            arrived=time.time() + 0.2,
        )

    def test_a_command_never_takes_what_it_did_not_write(self):
        self.join("one")
        file = put(self.root, "common.ts", "written by a person")
        os.utime(file, (time.time() - 20,) * 2)
        self.assertEqual(self.shell("two", "python --version"), {})
        self.assertIn("block", str(self.shell("two", "python slow.py", lasted=60_000)))
        self.assertEqual(ran("claude", self.payload("python x.py", lasted=10**334))[1], 0)

    @staticmethod
    def payload(command, lasted):
        return {
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "duration_ms": lasted,
        }

    def test_a_command_that_fails_can_still_have_changed_a_file(self):
        self.join("one")
        put(self.root, "common.ts", "changed before the tests failed")
        reply = self.shell("two", "python fix.py && npm test", event="PostToolUseFailure")
        self.assertEqual(reply["hookSpecificOutput"]["hookEventName"], "PostToolUseFailure")
        self.assertIn("exactly this input", reply["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn("decision", reply)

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

    def test_the_boxes_can_be_turned_off(self):
        with self.store() as db:
            db.configure({"questions": False})
        self.join("one")
        self.assertNotIn("question", self.join("two")[1])
        self.assertFalse(self.held(self.edit("two")))

    def test_the_reply_also_reaches_the_inbox_with_its_channel(self):
        other, _ = self.join("one")
        actor, plan = self.join("two")
        self.discuss(actor, self.case(plan), answer="Seguir en paralelo", channel="mobile")
        with self.store() as db:
            [note] = db.inbox(other)
        self.assertIn("Seguir en paralelo", note["body"])
        self.assertEqual(note["origin"]["channel"], "mobile")

    def test_without_t3_two_terminals_still_get_the_question(self):
        self.base.unlink()
        self.join("one")
        plan = self.join("two")[1]
        self.assertIn("otra conversación de Claude", self.call(plan["question"])["questions"][0]["question"])
