import copy
import json
import re
import unittest

from workmesh.adapters import (
    ANTIGRAVITY_EDIT_MATCHER,
    CLAUDE_EDIT_MATCHER,
    CLIENTS,
    CODEX_EDIT_MATCHER,
    TIMEOUT,
    normalize,
    registration,
    render,
)

EXPECTED_KEYS = {"event", "session", "cwd", "paths", "failed", "deletes"}


class NormalizeCodexTest(unittest.TestCase):
    def test_lifecycle_events_strip_content_and_keep_metadata(self):
        for event_name in ("SessionStart", "UserPromptSubmit", "SessionEnd"):
            payload = {
                "hook_event_name": event_name,
                "session_id": "thr_123",
                "cwd": "/repo/project",
                "prompt": "SECRET_PROMPT_VALUE",
                "transcript_path": "/tmp/SECRET_TRANSCRIPT.jsonl",
                "last_assistant_message": "SECRET_ASSISTANT_REPLY",
                "source": "startup",
                "reason": "other",
            }
            original = copy.deepcopy(payload)
            result = normalize("codex", payload)
            self.assertEqual(payload, original)
            self.assertEqual(
                result,
                {
                    "event": event_name,
                    "session": "thr_123",
                    "cwd": "/repo/project",
                    "paths": [],
                    "failed": False,
                    "deletes": [],
                },
            )
            self.assertEqual(set(result.keys()), EXPECTED_KEYS)
            serialized = json.dumps(result)
            for secret in ("SECRET_PROMPT_VALUE", "SECRET_TRANSCRIPT", "SECRET_ASSISTANT_REPLY"):
                self.assertNotIn(secret, serialized)

    def test_subagent_session_suffix_and_idempotence(self):
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "thr_root",
            "agent_id": "sub_42",
            "cwd": "/repo",
            "tool_name": "apply_patch",
            "tool_input": {"command": "*** Begin Patch\n*** Update File: a.py\n*** End Patch"},
        }
        self.assertEqual(normalize("codex", payload)["session"], "thr_root:sub_42")

        already_suffixed = dict(payload, session_id="thr_root:sub_42")
        self.assertEqual(normalize("codex", already_suffixed)["session"], "thr_root:sub_42")

        same_id = dict(payload, agent_id="thr_root")
        self.assertEqual(normalize("codex", same_id)["session"], "thr_root")

    def test_apply_patch_operations_and_fake_diff_headers(self):
        patch_text = """*** Begin Patch
*** Add File: src/new.py
+*** Delete File: fake/from-add.py
+SECRET_ADDED_LINE
*** Update File: src/old.py
*** Move to: src/renamed.py
@@
-*** Delete File: fake/from-del.py
 *** Move to: fake/from-ctx.py
*** Delete File: src/removed.py
*** Delete File: src/recreated.py
*** Add File: src/recreated.py
+fresh
*** Update File: src/edited.py
@@
+hello
*** End Patch"""
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "thr_1",
            "cwd": "/repo",
            "tool_name": "apply_patch",
            "tool_input": {"command": patch_text},
        }
        result = normalize("codex", payload)
        self.assertEqual(
            result["paths"],
            [
                "src/new.py",
                "src/old.py",
                "src/renamed.py",
                "src/removed.py",
                "src/recreated.py",
                "src/edited.py",
            ],
        )
        self.assertEqual(result["deletes"], ["src/old.py", "src/removed.py"])
        self.assertNotIn("SECRET_ADDED_LINE", json.dumps(result))
        self.assertNotIn("fake/", json.dumps(result))

    def test_apply_patch_string_and_dict_aliases(self):
        raw = "*** Begin Patch\n*** Update File: ../relative.ts\n*** End Patch"
        for tool_input in (raw, {"patch": raw}, {"input": raw}):
            result = normalize(
                "codex",
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": "s1",
                    "cwd": "/repo",
                    "tool_name": "apply_patch",
                    "tool_input": tool_input,
                },
            )
            self.assertEqual(result["paths"], ["../relative.ts"])
            self.assertEqual(result["deletes"], [])

    def test_shell_tools_are_ignored(self):
        for tool_name in ("Bash", "exec_command", "unified_exec", "write_stdin"):
            result = normalize(
                "codex",
                {
                    "hook_event_name": "PostToolUse",
                    "session_id": "s1",
                    "cwd": "/repo",
                    "tool_name": tool_name,
                    "tool_input": {"command": "rm -rf SECRET_CMD && touch a.py"},
                    "tool_response": "SECRET_OUTPUT",
                },
            )
            self.assertEqual(result["paths"], [])
            self.assertEqual(result["deletes"], [])
            self.assertFalse(result["failed"])
            self.assertNotIn("SECRET_CMD", json.dumps(result))
            self.assertNotIn("SECRET_OUTPUT", json.dumps(result))

    def test_post_tool_use_failure_detection(self):
        base = {
            "hook_event_name": "PostToolUse",
            "session_id": "s1",
            "cwd": "/repo",
            "tool_name": "apply_patch",
            "tool_input": {"command": "*** Begin Patch\n*** Update File: a.py\n*** End Patch"},
        }
        self.assertFalse(
            normalize(
                "codex", dict(base, tool_response="Success. Updated the following files:\nM a.py")
            )["failed"]
        )
        self.assertTrue(
            normalize(
                "codex",
                dict(base, tool_response="apply_patch verification failed: Failed to find context"),
            )["failed"]
        )
        self.assertTrue(normalize("codex", dict(base, tool_response={"exit_code": 1}))["failed"])
        self.assertTrue(normalize("codex", dict(base, tool_response={"success": False}))["failed"])
        self.assertTrue(normalize("codex", dict(base, tool_response={"status": "failed"}))["failed"])
        self.assertFalse(normalize("codex", dict(base, tool_response={"exit_code": 0}))["failed"])
        self.assertFalse(normalize("codex", dict(base, tool_response={"exit_code": False}))["failed"])
        self.assertTrue(
            normalize("codex", dict(base, tool_response={"exit_code": True}))["failed"] is False
        )


class NormalizeClaudeTest(unittest.TestCase):
    def test_edit_write_multiedit_notebook_edit(self):
        edit = normalize(
            "claude",
            {
                "hook_event_name": "PostToolUse",
                "session_id": "cl_1",
                "cwd": "/repo",
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": "/repo/src/app.ts",
                    "old_string": "SECRET_OLD",
                    "new_string": "SECRET_NEW",
                },
                "tool_response": {"filePath": "/repo/src/app.ts", "type": "update"},
            },
        )
        self.assertEqual(edit["paths"], ["/repo/src/app.ts"])
        self.assertEqual(edit["deletes"], [])
        self.assertFalse(edit["failed"])
        self.assertNotIn("SECRET_OLD", json.dumps(edit))
        self.assertNotIn("SECRET_NEW", json.dumps(edit))

        write_win = normalize(
            "claude",
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cl_1",
                "cwd": r"C:\project",
                "tool_name": "Write",
                "tool_input": {"file_path": r"C:\project\src\index.ts", "content": "SECRET_BODY"},
            },
        )
        self.assertEqual(write_win["cwd"], r"C:\project")
        self.assertEqual(write_win["paths"], [r"C:\project\src\index.ts"])
        self.assertNotIn("SECRET_BODY", json.dumps(write_win))

        multi = normalize(
            "claude",
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cl_1",
                "cwd": "/repo",
                "tool_name": "MultiEdit",
                "tool_input": {
                    "file_path": "/repo/a.py",
                    "edits": [{"file_path": "/repo/b.py"}, {"old_string": "x", "new_string": "y"}],
                },
            },
        )
        self.assertEqual(multi["paths"], ["/repo/a.py", "/repo/b.py"])

        notebook = normalize(
            "claude",
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cl_1",
                "cwd": "/repo",
                "tool_name": "NotebookEdit",
                "tool_input": {
                    "notebook_path": "/repo/nb.ipynb",
                    "edit_mode": "delete",
                    "new_source": "SECRET_CELL",
                },
            },
        )
        self.assertEqual(notebook["paths"], ["/repo/nb.ipynb"])
        self.assertEqual(notebook["deletes"], [])
        self.assertNotIn("SECRET_CELL", json.dumps(notebook))

    def test_shell_bash_edit_diff_is_ignored(self):
        for tool_name in ("Bash", "PowerShell"):
            result = normalize(
                "claude",
                {
                    "hook_event_name": "PostToolUse",
                    "session_id": "cl_1",
                    "cwd": "/repo",
                    "tool_name": tool_name,
                    "tool_input": {"command": "echo SECRET_CMD > foo.ts"},
                    "tool_response": {
                        "stdout": "SECRET_STDOUT",
                        "bashEditDiff": {
                            "changedFiles": ["/repo/foo.ts"],
                            "createdFiles": ["/repo/foo.ts"],
                            "deletedFiles": ["/repo/bar.ts"],
                        },
                    },
                },
            )
            self.assertEqual(result["paths"], [])
            self.assertEqual(result["deletes"], [])
            self.assertNotIn("SECRET_CMD", json.dumps(result))
            self.assertNotIn("SECRET_STDOUT", json.dumps(result))

    def test_post_tool_use_failure_and_subagent_fields(self):
        failed = normalize(
            "claude",
            {
                "hook_event_name": "PostToolUseFailure",
                "session_id": "cl_root",
                "agent_id": "ag_9",
                "agent_type": "Explore",
                "cwd": "/repo",
                "tool_name": "Edit",
                "tool_input": {"file_path": "/repo/a.py"},
                "error": "old_string not found",
            },
        )
        self.assertEqual(failed["session"], "cl_root:ag_9")
        self.assertTrue(failed["failed"])
        self.assertEqual(failed["paths"], ["/repo/a.py"])

        post_err = normalize(
            "claude",
            {
                "hook_event_name": "PostToolUse",
                "session_id": "cl_root",
                "agent_type": "reviewer",
                "cwd": "/repo",
                "tool_name": "Edit",
                "tool_input": {"file_path": "/repo/a.py"},
                "tool_response": "Error: permission denied",
            },
        )
        self.assertEqual(post_err["session"], "cl_root")
        self.assertTrue(post_err["failed"])


class NormalizeAntigravityTest(unittest.TestCase):
    def test_cwd_priority_and_workspace_paths_fallback(self):
        with_cwd = normalize(
            "antigravity",
            {
                "hookEventName": "SessionStart",
                "conversationId": "conv_1",
                "cwd": "/primary",
                "workspacePaths": ["/fallback1", "/fallback2"],
                "lastUserInput": "SECRET_INPUT",
                "transcriptPath": "/tmp/SECRET_TRANSCRIPT.jsonl",
            },
        )
        self.assertEqual(with_cwd["cwd"], "/primary")
        self.assertNotIn("SECRET_INPUT", json.dumps(with_cwd))
        self.assertNotIn("SECRET_TRANSCRIPT", json.dumps(with_cwd))

        single_ws = normalize(
            "antigravity",
            {
                "hookEventName": "SessionStart",
                "conversationId": "conv_1",
                "cwd": "",
                "workspacePaths": ["/only-workspace"],
            },
        )
        self.assertEqual(single_ws["cwd"], "/only-workspace")

        self.assertIsNone(
            normalize(
                "antigravity",
                {
                    "hookEventName": "SessionStart",
                    "conversationId": "conv_1",
                    "workspacePaths": ["/ws1", "/ws2"],
                },
            )
        )
        self.assertIsNone(
            normalize(
                "antigravity",
                {
                    "hookEventName": "SessionStart",
                    "conversationId": "conv_1",
                    "workspacePaths": [],
                },
            )
        )
        self.assertIsNone(
            normalize(
                "antigravity",
                {
                    "hookEventName": "SessionStart",
                    "conversationId": "conv_1",
                    "cwd": "relative/dir",
                    "workspacePaths": ["/only-workspace"],
                },
            )
        )

    def test_native_edit_delete_move_and_ignored_tools(self):
        edit_cases = [
            ("write_file", {"Path": "/repo/a.py", "Content": "SECRET"}),
            ("edit_file", {"Path": "/repo/b.py", "Target": "x", "Replacement": "SECRET"}),
            ("write_to_file", {"TargetFile": "/repo/c.py", "CodeContent": "SECRET"}),
            ("replace_file_content", {"TargetFile": "/repo/d.py", "ReplacementContent": "SECRET"}),
            ("multi_replace_file_content", {"TargetFile": "/repo/e.py"}),
            ("edit_notebook", {"NotebookPath": "/repo/f.ipynb"}),
            ("str_replace_editor", {"command": "str_replace", "path": "/repo/g.py"}),
        ]
        for tool_name, args in edit_cases:
            result = normalize(
                "antigravity",
                {
                    "hookEventName": "PreToolUse",
                    "conversationId": "conv_1",
                    "cwd": "/repo",
                    "toolCall": {"name": tool_name, "args": args},
                },
            )
            self.assertEqual(len(result["paths"]), 1, tool_name)
            self.assertEqual(result["deletes"], [], tool_name)
            self.assertNotIn("SECRET", json.dumps(result))

        for tool_name, args in (
            ("str_replace_editor", {"command": "view", "path": "/repo/view.py"}),
            ("run_command", {"CommandLine": "rm -rf SECRET_CMD"}),
            ("read_file", {"Path": "/repo/secret.txt"}),
            ("view_file", {"AbsolutePath": "/repo/secret.txt"}),
        ):
            result = normalize(
                "antigravity",
                {
                    "hookEventName": "PreToolUse",
                    "conversationId": "conv_1",
                    "cwd": "/repo",
                    "toolCall": {"name": tool_name, "args": args},
                },
            )
            self.assertEqual(result["paths"], [], tool_name)
            self.assertEqual(result["deletes"], [], tool_name)
            self.assertNotIn("SECRET_CMD", json.dumps(result))

        deleted = normalize(
            "antigravity",
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv_1",
                "cwd": "/repo",
                "toolCall": {"name": "delete_file", "args": {"Path": "/repo/obsolete.py"}},
            },
        )
        self.assertEqual(deleted["paths"], ["/repo/obsolete.py"])
        self.assertEqual(deleted["deletes"], ["/repo/obsolete.py"])

        deleted_dir = normalize(
            "antigravity",
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv_1",
                "cwd": "/repo",
                "toolCall": {"name": "delete_directory", "args": {"DirectoryPath": "/repo/old_dir"}},
            },
        )
        self.assertEqual(deleted_dir["paths"], ["/repo/old_dir"])
        self.assertEqual(deleted_dir["deletes"], ["/repo/old_dir"])

        moved = normalize(
            "antigravity",
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv_1",
                "cwd": "/repo",
                "toolCall": {
                    "name": "move_file",
                    "args": {"SourcePath": "/repo/src.py", "DestinationPath": "/repo/dst.py"},
                },
            },
        )
        self.assertEqual(moved["paths"], ["/repo/src.py", "/repo/dst.py"])
        self.assertEqual(moved["deletes"], ["/repo/src.py"])

    def test_post_tool_use_result_never_leaked_and_error_sets_failed(self):
        ok = normalize(
            "antigravity",
            {
                "hookEventName": "PostToolUse",
                "conversationId": "conv_1",
                "cwd": "/repo",
                "toolCall": {"name": "edit_file", "args": {"Path": "/repo/a.py"}},
                "result": "Error: SECRET_TOOL_RESULT_TOKEN",
                "error": "",
            },
        )
        self.assertFalse(ok["failed"])
        self.assertNotIn("SECRET_TOOL_RESULT_TOKEN", json.dumps(ok))

        err = normalize(
            "antigravity",
            {
                "hookEventName": "PostToolUse",
                "conversationId": "conv_1",
                "cwd": "/repo",
                "toolCall": {"name": "edit_file", "args": {"Path": "/repo/a.py"}},
                "result": "SECRET_TOOL_RESULT_TOKEN",
                "error": "permission denied",
            },
        )
        self.assertTrue(err["failed"])
        self.assertNotIn("SECRET_TOOL_RESULT_TOKEN", json.dumps(err))
        self.assertNotIn("permission denied", json.dumps(err))

        synth_dict = normalize(
            "antigravity",
            {
                "hookEventName": "PostToolUse",
                "conversationId": "conv_1",
                "cwd": "/repo",
                "toolCall": {"name": "edit_file", "args": {"Path": "/repo/a.py"}},
                "result": {"isError": True, "error": "SECRET_SYNTHETIC"},
            },
        )
        self.assertTrue(synth_dict["failed"])
        self.assertNotIn("SECRET_SYNTHETIC", json.dumps(synth_dict))


class NormalizeBoundariesTest(unittest.TestCase):
    def test_invalid_inputs_and_missing_session(self):
        self.assertIsNone(normalize("unknown", {"hook_event_name": "SessionStart", "cwd": "/repo"}))
        self.assertIsNone(normalize(None, {"hook_event_name": "SessionStart", "cwd": "/repo"}))
        self.assertIsNone(normalize("codex", None))
        self.assertIsNone(normalize("codex", []))
        self.assertIsNone(normalize("codex", {"cwd": "/repo"}))
        self.assertIsNone(normalize("codex", {"hook_event_name": "SessionStart"}))
        self.assertIsNone(normalize("codex", {"hook_event_name": "SessionStart", "cwd": "rel"}))
        self.assertIsNone(normalize("codex", {"hook_event_name": "Bad\nEvent", "cwd": "/repo"}))

        no_session = normalize(
            "claude",
            {"hook_event_name": "SessionStart", "agent_id": "orphan", "cwd": "/repo"},
        )
        self.assertEqual(no_session["session"], "")
        self.assertEqual(set(no_session.keys()), EXPECTED_KEYS)


class RenderTest(unittest.TestCase):
    def test_codex_and_claude_render_contract(self):
        for client in ("codex", "claude"):
            for event in ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse"):
                out = render(client, event, "Peer touched common.ts")
                self.assertEqual(
                    out,
                    {
                        "hookSpecificOutput": {
                            "hookEventName": event,
                            "additionalContext": "Peer touched common.ts",
                        }
                    },
                )
            for event in ("SessionEnd", "Stop", "PostToolUseFailure", "PreInvocation"):
                self.assertEqual(render(client, event, "ignored"), {})

    def test_antigravity_render_contract(self):
        for event in ("SessionStart", "PreInvocation"):
            out = render("antigravity", event, "Peer touched common.ts")
            self.assertEqual(
                out,
                {"injectSteps": [{"systemMessage": {"systemMessage": "Peer touched common.ts"}}]},
            )
        for event in ("PreToolUse", "PostToolUse", "PostInvocation", "Stop", "SessionEnd"):
            out = render("antigravity", event, "Peer touched common.ts")
            self.assertEqual(out, {})
            self.assertNotIn("decision", out)
            self.assertNotIn("overwriteResult", out)
            self.assertNotIn("permissionOverrides", out)

    def test_empty_and_invalid_inputs_never_raise(self):
        for client in (*CLIENTS, "unknown", None, 123):
            for event in ("SessionStart", "PreInvocation", "PreToolUse", None, []):
                for ctx in ("", "   \n\t", None, 42, {"a": 1}):
                    self.assertEqual(render(client, event, ctx), {})


class RegistrationTest(unittest.TestCase):
    def test_registration_shapes_and_timeouts(self):
        cmd = "python3 /abs/run.py hook"
        codex_reg = registration("codex", f"{cmd} codex")
        claude_reg = registration("claude", f"{cmd} claude")
        agy_reg = registration("antigravity", f"{cmd} antigravity")

        self.assertEqual(
            set(codex_reg.keys()),
            {"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "SessionEnd"},
        )
        self.assertEqual(
            set(claude_reg.keys()),
            {
                "SessionStart",
                "UserPromptSubmit",
                "PreToolUse",
                "PostToolUse",
                "PostToolUseFailure",
                "SessionEnd",
            },
        )
        self.assertEqual(
            set(agy_reg.keys()),
            {"SessionStart", "PreInvocation", "PreToolUse", "PostToolUse"},
        )
        for reg in (codex_reg, claude_reg, agy_reg):
            self.assertNotIn("hooks", reg)
            self.assertNotIn("workmesh", reg)
            self.assertNotIn("Stop", reg)

        for reg, client in ((codex_reg, "codex"), (claude_reg, "claude")):
            for event, groups in reg.items():
                self.assertEqual(len(groups), 1)
                handler = groups[0]["hooks"][0]
                self.assertEqual(
                    handler,
                    {"type": "command", "command": f"{cmd} {client}", "timeout": TIMEOUT},
                )
                if event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
                    self.assertIn("matcher", groups[0])
                else:
                    self.assertNotIn("matcher", groups[0])

        for flat_event in ("SessionStart", "PreInvocation"):
            self.assertEqual(
                agy_reg[flat_event],
                [{"type": "command", "command": f"{cmd} antigravity", "timeout": 3}],
            )
        for grouped_event in ("PreToolUse", "PostToolUse"):
            group = agy_reg[grouped_event][0]
            self.assertEqual(group["matcher"], ANTIGRAVITY_EDIT_MATCHER)
            self.assertEqual(
                group["hooks"],
                [{"type": "command", "command": f"{cmd} antigravity", "timeout": 3}],
            )

        # Ensure handler dicts are not aliased across events.
        codex_reg["SessionStart"][0]["hooks"][0]["timeout"] = 99
        self.assertEqual(codex_reg["SessionEnd"][0]["hooks"][0]["timeout"], 3)

    def test_matchers_cover_edits_only(self):
        codex_re = re.compile(CODEX_EDIT_MATCHER)
        claude_re = re.compile(CLAUDE_EDIT_MATCHER)
        agy_re = re.compile(ANTIGRAVITY_EDIT_MATCHER)

        for name in ("apply_patch", "Edit", "MultiEdit", "Write", "NotebookEdit"):
            self.assertRegex(name, codex_re)
        for name in ("Bash", "exec_command", "write_stdin", "Read", "TodoWrite", "WebSearch"):
            self.assertNotRegex(name, codex_re)

        for name in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
            self.assertRegex(name, claude_re)
        for name in ("Bash", "PowerShell", "Read", "Grep", "Glob", "TodoWrite", "apply_patch"):
            self.assertNotRegex(name, claude_re)

        for name in (
            "write_file",
            "str_replace_editor",
            "edit_file",
            "write_to_file",
            "replace_file_content",
            "multi_replace_file_content",
            "create_file",
            "file_write",
            "delete_file",
            "file_delete",
            "delete_directory",
            "move_file",
            "rename_file",
            "move",
            "edit_notebook",
            "notebook_edit",
            "apply_patch",
        ):
            self.assertRegex(name, agy_re)
        for name in ("run_command", "read_file", "view_file", "grep_search", "memory_write"):
            self.assertNotRegex(name, agy_re)

    def test_registration_validation(self):
        with self.assertRaises(ValueError):
            registration("unknown", "python3 run.py hook unknown")
        with self.assertRaises(ValueError):
            registration("codex", "")
        with self.assertRaises(ValueError):
            registration("codex", "   ")
        with self.assertRaises(ValueError):
            registration("codex", "python3 run.py\nrm -rf /")


if __name__ == "__main__":
    unittest.main()
