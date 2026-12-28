"""Pure hook payload, rendering, and registration adapters for supported coding agents.

Supports Codex CLI 0.180, Claude Code 2.1.354, and Antigravity CLI 1.6.4 using
only the Python 3.9+ standard library and performing zero filesystem or network I/O.
"""

from __future__ import annotations

import posixpath
import re
from typing import Any

CLIENTS = ("codex", "claude", "antigravity")
TIMEOUT = 3

CODEX_EDIT_MATCHER = "^(apply_patch|Edit|MultiEdit|Write|NotebookEdit)$"
CLAUDE_EDIT_MATCHER = "^(Edit|MultiEdit|Write|NotebookEdit)$"
# Claude changes most files from the terminal, so its commands are checked afterwards.
CLAUDE_CHANGE_MATCHER = "^(Edit|MultiEdit|Write|NotebookEdit|Bash|PowerShell)$"
CLAUDE_SHELL_MATCHER = "^(Bash|PowerShell)$"
ANTIGRAVITY_EDIT_MATCHER = (
    "^(write_file|edit_file|write_to_file|replace_file_content|"
    "multi_replace_file_content|create_file|file_write|delete_file|"
    "file_delete|delete_directory|move_file|rename_file|move|"
    "edit_notebook|notebook_edit|str_replace_editor|apply_patch)$"
)

_CODEX_EDIT_TOOLS = frozenset(
    ("Edit", "MultiEdit", "Write", "NotebookEdit", "write_file", "append_to_file")
)
_CLAUDE_EDIT_TOOLS = frozenset(("Edit", "MultiEdit", "Write", "NotebookEdit"))
_ANTIGRAVITY_EDIT_TOOLS = frozenset(
    (
        "write_file",
        "edit_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "create_file",
        "file_write",
        "edit_notebook",
        "notebook_edit",
    )
)
_ANTIGRAVITY_DELETE_TOOLS = frozenset(("delete_file", "file_delete", "delete_directory"))
_ANTIGRAVITY_MOVE_TOOLS = frozenset(("move_file", "rename_file", "move"))

_ANTIGRAVITY_EDIT_KEYS = (
    "Path",
    "TargetFile",
    "NotebookPath",
    "file_path",
    "target_file",
    "notebook_path",
    "path",
)
_ANTIGRAVITY_DELETE_KEYS = (
    "Path",
    "TargetFile",
    "DirectoryPath",
    "file_path",
    "target_file",
    "directory_path",
    "path",
)
_ANTIGRAVITY_MOVE_SRC_KEYS = (
    "SourcePath",
    "Source",
    "OldPath",
    "From",
    "source_path",
    "source",
    "old_path",
    "from",
)
_ANTIGRAVITY_MOVE_DST_KEYS = (
    "DestinationPath",
    "Destination",
    "NewPath",
    "TargetPath",
    "TargetFile",
    "To",
    "destination_path",
    "destination",
    "new_path",
    "target_path",
    "target_file",
    "to",
)

_RENDER_CONTEXT_EVENTS = frozenset(("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse"))
_ANTIGRAVITY_INJECT_EVENTS = frozenset(("SessionStart", "PreInvocation"))
_FAILED_STATUSES = frozenset(("failed", "error", "denied", "aborted"))

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_WIN_ABS_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\[^\\/]+[\\/][^\\/]+)")
_ERROR_TEXT_RE = re.compile(
    r"^(?:error\b|apply_patch verification failed\b|invalid patch\b|"
    r"failed to\b|unsupported apply_patch\b|tool_use_error\b|exit code [1-9]\d*\b)",
    re.IGNORECASE,
)


def _clean_str(value: Any) -> str:
    if isinstance(value, str) and not _CONTROL_RE.search(value):
        stripped = value.strip()
        if stripped:
            return stripped
    return ""


def _clean_path(value: Any) -> str:
    if isinstance(value, str) and not _CONTROL_RE.search(value) and value.strip():
        return value
    return ""


def _is_abs_path(value: Any) -> bool:
    return bool(
        isinstance(value, str)
        and value
        and not _CONTROL_RE.search(value)
        and (posixpath.isabs(value) or _WIN_ABS_RE.match(value))
    )


def _dedupe(items: list[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        path = _clean_path(item)
        if path and path not in seen:
            seen.add(path)
            result.append(path)
    return result


def _first_path(mapping: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        path = _clean_path(mapping.get(key))
        if path:
            return path
    return ""


def _parse_apply_patch(patch_text: str) -> tuple[list[str], list[str]]:
    """Extract unresolved touched and deleted paths from column-0 apply_patch headers."""
    paths: list[str] = []
    delete_candidates: list[str] = []
    active_deletes: set[str] = set()
    pending_update: str | None = None

    for line in patch_text.splitlines():
        if line.startswith("*** Add File: "):
            path = _clean_path(line[len("*** Add File: ") :].strip())
            if pending_update is not None:
                active_deletes.discard(pending_update)
                pending_update = None
            if path:
                paths.append(path)
                active_deletes.discard(path)
        elif line.startswith("*** Delete File: "):
            path = _clean_path(line[len("*** Delete File: ") :].strip())
            if pending_update is not None:
                active_deletes.discard(pending_update)
                pending_update = None
            if path:
                paths.append(path)
                delete_candidates.append(path)
                active_deletes.add(path)
        elif line.startswith("*** Update File: "):
            path = _clean_path(line[len("*** Update File: ") :].strip())
            if pending_update is not None:
                active_deletes.discard(pending_update)
            pending_update = path or None
            if path:
                paths.append(path)
        elif line.startswith("*** Move to: ") and pending_update is not None:
            dst = _clean_path(line[len("*** Move to: ") :].strip())
            src = pending_update
            pending_update = None
            if dst:
                paths.append(dst)
                if dst != src:
                    delete_candidates.append(src)
                    active_deletes.add(src)
                    active_deletes.discard(dst)
            else:
                active_deletes.discard(src)
        else:
            if pending_update is not None:
                active_deletes.discard(pending_update)
                pending_update = None

    if pending_update is not None:
        active_deletes.discard(pending_update)

    deletes = [p for p in delete_candidates if p in active_deletes]
    return _dedupe(paths), _dedupe(deletes)


def _extract_codex_paths(tool: Any, tool_input: Any) -> tuple[list[str], list[str]]:
    if tool == "apply_patch":
        patch_text = ""
        if isinstance(tool_input, str):
            patch_text = tool_input
        elif isinstance(tool_input, dict):
            raw = tool_input.get("command") or tool_input.get("patch") or tool_input.get("input")
            if isinstance(raw, str):
                patch_text = raw
        return _parse_apply_patch(patch_text) if patch_text else ([], [])

    if not isinstance(tool_input, dict):
        return [], []

    if tool in _CODEX_EDIT_TOOLS:
        items: list[Any] = [
            tool_input.get("file_path"),
            tool_input.get("notebook_path"),
            tool_input.get("path"),
        ]
        edits = tool_input.get("edits")
        if isinstance(edits, list):
            for entry in edits:
                if isinstance(entry, dict):
                    items.append(entry.get("file_path") or entry.get("path"))
        return _dedupe(items), []

    if tool == "delete_file":
        path = _clean_path(tool_input.get("file_path") or tool_input.get("path"))
        return ([path], [path]) if path else ([], [])

    return [], []


def _extract_claude_paths(tool: Any, tool_input: Any) -> tuple[list[str], list[str]]:
    if not isinstance(tool_input, dict) or tool not in _CLAUDE_EDIT_TOOLS:
        return [], []

    if tool in ("Edit", "Write"):
        return _dedupe([tool_input.get("file_path")]), []

    if tool == "MultiEdit":
        items: list[Any] = [tool_input.get("file_path")]
        edits = tool_input.get("edits")
        if isinstance(edits, list):
            for entry in edits:
                if isinstance(entry, dict):
                    items.append(entry.get("file_path"))
        return _dedupe(items), []

    # NotebookEdit edit_mode="delete" deletes a cell, never the notebook file.
    return _dedupe([tool_input.get("notebook_path") or tool_input.get("file_path")]), []


def _extract_antigravity_paths(tool_call: Any) -> tuple[list[str], list[str]]:
    if not isinstance(tool_call, dict):
        return [], []
    tool = tool_call.get("name")
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return [], []

    if tool in _ANTIGRAVITY_EDIT_TOOLS:
        items: list[Any] = []
        primary = _first_path(args, _ANTIGRAVITY_EDIT_KEYS)
        if primary:
            items.append(primary)
        for list_key in ("TargetFiles", "target_files"):
            entries = args.get(list_key)
            if isinstance(entries, list):
                items.extend(entries)
        return _dedupe(items), []

    if tool == "str_replace_editor":
        cmd = args.get("command")
        if cmd is None:
            cmd = args.get("cmd")
        if cmd == "view":
            return [], []
        return _dedupe([args.get("path") or args.get("Path")]), []

    if tool == "apply_patch":
        raw = args.get("patch") or args.get("input") or args.get("command")
        return _parse_apply_patch(raw) if isinstance(raw, str) else ([], [])

    if tool in _ANTIGRAVITY_DELETE_TOOLS:
        path = _first_path(args, _ANTIGRAVITY_DELETE_KEYS)
        return ([path], [path]) if path else ([], [])

    if tool in _ANTIGRAVITY_MOVE_TOOLS:
        dst = _first_path(args, _ANTIGRAVITY_MOVE_DST_KEYS)
        src = _first_path(args, _ANTIGRAVITY_MOVE_SRC_KEYS)
        if not src and dst:
            src = _first_path(args, ("Path", "path"))
        paths = _dedupe([src, dst])
        deletes = _dedupe([src]) if src and src != dst else []
        return paths, deletes

    return [], []


def _has_error_value(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    return value is not None and bool(value)


def _response_failed(response: Any) -> bool:
    if isinstance(response, str):
        return bool(_ERROR_TEXT_RE.search(response.lstrip()))
    if not isinstance(response, dict):
        return False
    if response.get("is_error") is True or response.get("isError") is True:
        return True
    if response.get("success") is False or response.get("ok") is False:
        return True
    status = response.get("status")
    if isinstance(status, str) and status.strip().lower() in _FAILED_STATUSES:
        return True
    if _has_error_value(response.get("error")):
        return True
    for code_key in ("exit_code", "exitCode", "returncode"):
        code = response.get(code_key)
        if isinstance(code, int) and not isinstance(code, bool) and code != 0:
            return True
    return False


def _is_failed(client: str, event: str, payload: dict[str, Any]) -> bool:
    if client in ("codex", "claude"):
        if event in ("PostToolUseFailure", "StopFailure"):
            return True
        if event == "PostToolUse":
            return (
                payload.get("is_error") is True
                or _has_error_value(payload.get("error"))
                or _response_failed(payload.get("tool_response"))
            )
        return False

    # Antigravity 1.6.4 sends PostToolUse.result as raw text on stdin; never treat
    # that text as an error message or return it. Only explicit error (or a
    # synthetic dict result carrying error flags) signals failure.
    if event == "PostToolUse":
        if _has_error_value(payload.get("error")):
            return True
        result = payload.get("result")
        if isinstance(result, dict):
            return (
                result.get("isError") is True
                or result.get("is_error") is True
                or bool(_clean_str(result.get("error")))
            )
    return False


def normalize(client: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize a client hook payload into minimal metadata without content leaks."""
    if not isinstance(client, str) or client not in CLIENTS or not isinstance(payload, dict):
        return None

    raw_event = (
        payload.get("hookEventName") if client == "antigravity" else payload.get("hook_event_name")
    )
    event = _clean_str(raw_event)
    if not event:
        return None

    raw_cwd = payload.get("cwd")
    if raw_cwd is not None and raw_cwd != "":
        if not _is_abs_path(raw_cwd):
            return None
        cwd = raw_cwd
    else:
        workspace_paths = payload.get("workspacePaths")
        if (
            isinstance(workspace_paths, list)
            and len(workspace_paths) == 1
            and _is_abs_path(workspace_paths[0])
        ):
            cwd = workspace_paths[0]
        else:
            return None

    if client == "antigravity":
        base_session = _clean_str(payload.get("conversationId"))
        agent_id = _clean_str(payload.get("agentId"))
        paths, deletes = _extract_antigravity_paths(payload.get("toolCall"))
    else:
        base_session = _clean_str(payload.get("session_id"))
        agent_id = _clean_str(payload.get("agent_id"))
        tool = payload.get("tool_name")
        tool_input = payload.get("tool_input")
        if client == "codex":
            paths, deletes = _extract_codex_paths(tool, tool_input)
        else:
            paths, deletes = _extract_claude_paths(tool, tool_input)

    if base_session:
        if agent_id and agent_id != base_session and not base_session.endswith(":" + agent_id):
            session = f"{base_session}:{agent_id}"
        else:
            session = base_session
    else:
        session = ""

    return {
        "event": event,
        "session": session,
        "cwd": cwd,
        "paths": paths,
        "failed": bool(_is_failed(client, event, payload)),
        "deletes": deletes,
    }


def render(client: str, event: str, context: str, notice: str = "") -> dict[str, Any]:
    """Render non-blocking advisory context in the client's native stdout schema."""
    if not isinstance(client, str) or not isinstance(event, str) or not isinstance(context, str):
        return {}
    if not context.strip():
        return {}

    if client in ("codex", "claude") and event in _RENDER_CONTEXT_EVENTS:
        return {
            **({"systemMessage": notice} if notice else {}),
            "hookSpecificOutput": {
                "hookEventName": event,
                "additionalContext": context,
            },
        }

    if client == "antigravity" and event in _ANTIGRAVITY_INJECT_EVENTS:
        return {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": context,
                        **({"metadata": {"user_markdown": notice}} if notice else {}),
                    }
                }
            ]
        }

    return {}


def hold(client: str, event: str, reason: str) -> dict[str, Any]:
    """Stop the agent once, before or after one change, in the client's native schema."""
    if event == "PostToolUse":
        return {"decision": "block", "reason": reason}
    if client == "antigravity":
        return {"decision": "deny", "reason": reason}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def after_failure(reply: dict[str, Any]) -> dict[str, Any]:
    """A command that fails can still have changed files. Claude only takes context from that event."""
    output = reply.get("hookSpecificOutput", {})
    text = reply.get("reason") or output.get("additionalContext")
    if not text:
        return {}
    return {
        **({"systemMessage": reply["systemMessage"]} if "systemMessage" in reply else {}),
        "hookSpecificOutput": {"hookEventName": "PostToolUseFailure", "additionalContext": text},
    }


def registration(client: str, command: str) -> dict[str, Any]:
    """Return event hook entries without the outer client wrapper object."""
    if not isinstance(client, str) or client not in CLIENTS:
        raise ValueError(f"Unsupported client: {client!r}")
    if not isinstance(command, str) or not command.strip() or _CONTROL_RE.search(command):
        raise ValueError("Hook command must be a non-empty single-line string")

    def handler() -> dict[str, Any]:
        return {"type": "command", "command": command, "timeout": TIMEOUT}

    if client == "codex":
        return {
            "SessionStart": [{"hooks": [handler()]}],
            "UserPromptSubmit": [{"hooks": [handler()]}],
            "PreToolUse": [{"matcher": CODEX_EDIT_MATCHER, "hooks": [handler()]}],
            "PostToolUse": [{"matcher": CODEX_EDIT_MATCHER, "hooks": [handler()]}],
            "SessionEnd": [{"hooks": [handler()]}],
        }

    if client == "claude":
        return {
            "SessionStart": [{"hooks": [handler()]}],
            "UserPromptSubmit": [{"hooks": [handler()]}],
            "PreToolUse": [{"matcher": CLAUDE_EDIT_MATCHER, "hooks": [handler()]}],
            "PostToolUse": [{"matcher": CLAUDE_CHANGE_MATCHER, "hooks": [handler()]}],
            "PostToolUseFailure": [{"matcher": CLAUDE_SHELL_MATCHER, "hooks": [handler()]}],
            "SessionEnd": [{"hooks": [handler()]}],
        }

    return {
        "SessionStart": [handler()],
        "PreInvocation": [handler()],
        "PreToolUse": [{"matcher": ANTIGRAVITY_EDIT_MATCHER, "hooks": [handler()]}],
        "PostToolUse": [{"matcher": ANTIGRAVITY_EDIT_MATCHER, "hooks": [handler()]}],
    }
