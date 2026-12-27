"""T3 message provenance. Never infer people from channels or machines.

This module's stdin view works by itself, including on Windows, without Git.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

CHANNELS = ("mobile", "web")
# The hook has 1.75 seconds, or 2.4 on Windows, and still has to compose its notices.
LIMIT = 1.3 if os.name == "nt" else 1.1
DISPLAY = {"web": "web", "mobile": "móvil", "unknown": "canal desconocido"}
KIND = {"mobile": "móvil", "tablet": "tableta", "desktop": "escritorio"}
THREAD = re.compile(r"[A-Za-z0-9][A-Za-z0-9:_-]{15,199}")
SKILL = re.compile(r"(?<!\S)\$(?=[A-Za-z])")


def human(item):
    return (
        isinstance(item, dict)
        and item.get("createdBy") == "user"
        and item.get("creationSource") not in ("mcp", "provider")
        and not item.get("senderThreadId")
        and not item.get("sourceThreadId")
        and item.get("visibility", "local") == "local"
    )


def labels(items):
    """Project only the source of human T3 messages. Never use a thread's creationSource."""
    if not isinstance(items, list) or len(items) > 100:
        raise ValueError("Expected one page of T3 metadata")
    rows = []
    for item in items:
        if not human(item) or item.get("type") != "user_message":
            continue
        pos, source = item.get("position"), item.get("creationSource")
        if type(pos) is int and pos >= 0:
            rows.append({"position": pos, "channel": source if source in CHANNELS else "unknown"})
    return rows


def windows_t3(shell, shim, args):
    """The Windows launcher is a batch file. Only plain words may reach its shell."""
    if re.search(r'["%!&|<>^\x00-\x1f]', shell + shim) or not all(
        re.fullmatch(r"[A-Za-z0-9:_-]+", a) for a in args
    ):
        raise ValueError("Unsupported T3 command")
    return f'"{shell}" /d /v:off /s /c ""{shim}" {" ".join(args)}"'


def _posix_t3(args):
    import pwd

    home = Path.home()
    user = pwd.getpwuid(os.getuid())
    if home != Path(user.pw_dir):
        return None
    binary = home / ".t3/bin/t3"
    for path in (home, home / ".t3", binary.parent, binary):
        s = path.lstat()
        if stat.S_ISLNK(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o022:
            return None
    if not stat.S_ISREG(s.st_mode):
        return None
    env = {
        "HOME": str(home),
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
        "LANG": "en_US.UTF-8",
        "USER": user.pw_name,
        "LOGNAME": user.pw_name,
    }
    if "TMPDIR" in os.environ:
        env["TMPDIR"] = os.environ["TMPDIR"]
    return [str(binary), *args], env


def _native_t3(args):
    from .windows import local, private, system_cmd

    shim = Path.home() / ".t3/bin/t3.cmd"
    local(shim)
    # Whoever can change this file could run code as this account.
    for path in (shim.parent, shim):
        private(path, readers=True)
    keep = ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATH", "PATHEXT", "USERPROFILE")
    keep += ("HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "USERNAME")
    return windows_t3(system_cmd(), str(shim), args), {k: os.environ[k] for k in keep if k in os.environ}


def t3_json(*args, timeout):
    """Read-only answer of the installed local T3. Never search PATH or open its database."""
    from .git import GitError, _bounded

    try:
        command = _native_t3(args) if os.name == "nt" else _posix_t3(args)
        if not command:
            return None
        rc, raw = _bounded(*command, None, timeout, 192 * 1024)
        return json.loads(raw) if rc == 0 else None
    except (
        OSError,
        KeyError,
        ValueError,
        RuntimeError,
        RecursionError,
        GitError,
        subprocess.SubprocessError,
    ):
        return None


def latest(thread):
    """Only the current message, from the installed local CLI."""
    if not THREAD.fullmatch(thread):
        return None
    return t3_json("thread", "show", thread, "--messages", "1", "--json", timeout=LIMIT)


class Question:
    """T3 answers while the hook gathers its own evidence. A late answer is dropped."""

    def __init__(self, thread, text):
        from .devices import search

        self.thread, self.text = thread, text
        self.until = time.monotonic() + LIMIT
        self.found = {}
        self.jobs = {
            "message": threading.Thread(target=self._run, args=("message", latest), daemon=True),
            "device": threading.Thread(target=self._run, args=("device", search), daemon=True),
        }
        for job in self.jobs.values():
            job.start()

    def _run(self, name, read):
        try:
            self.found[name] = read(self.thread)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error):
            # T3's diagnostics are not a stable interface. Without them the origin is unknown.
            pass

    def answer(self, name):
        self.jobs[name].join(max(0, self.until - time.monotonic()))
        return self.found.get(name)


def ask(payload):
    """Start before the slower Git checks. Nothing is asked without a thread and a text."""
    thread = os.environ.get("T3CODE_THREAD_ID", "")
    text = payload.get("prompt") or payload.get("lastUserInput")
    if (
        not THREAD.fullmatch(thread)
        or os.getenv("WORKMESH_T3_ORIGIN") == "0"
        or not isinstance(text, str)
        or not text
        or len(text) > 65536
    ):
        return None
    return Question(thread, text)


def capture(question, db):
    """Match a hook input in memory and discard both texts. Fail closed for provenance only."""
    result = question and _matched(question.answer("message"), question.thread, question.text)
    if not result:
        return None
    from .devices import identify

    device = identify(db, question.thread, question.answer("device"))
    if device:
        result["device"] = device
    return result


def _same(prompt, sent):
    """T3 gives Claude `$skill` as `/skill`. After other text it repeats the command on a last line."""
    if prompt == sent or not isinstance(sent, str):
        return prompt == sent
    prompt, sent = (SKILL.sub("/", text).rstrip() for text in (prompt, sent))
    command = prompt[len(sent) + 1 :]
    return prompt == sent or (
        command.startswith("/") and sent.endswith(command) and prompt == f"{sent}\n{command}"
    )


def _matched(value, thread, text):
    if not isinstance(value, dict):
        return None
    meta, rows = value.get("thread"), value.get("messages")
    if (
        not isinstance(meta, dict)
        or meta.get("threadId") != thread
        or not meta.get("activeRunId")
        or not isinstance(rows, list)
        or len(rows) != 1
    ):
        return None
    row = rows[0]
    if (
        not human(row)
        or row.get("role") != "user"
        or (text is not None and not _same(text, row.get("text")))
        or row.get("runId") != meta["activeRunId"]
        or row.get("creationSource") not in CHANNELS
    ):
        return None
    from .privacy import digest

    # Keep only an internal turn marker for detecting replayed hook events.
    return {
        "channel": row["creationSource"],
        "evidence": "t3",
        "at": int(time.time()),
        "_turn": digest("input", thread, meta["activeRunId"])[:20],
    }


def recheck_input(details):
    """Only for a pending answer after an ambiguous Antigravity continuation.

    The first invocation already matched the complete input. A later tool call
    must still find the same active T3 run and channel. Never renew the timestamp.
    """
    history = details.get("inputs", [])
    thread = os.environ.get("T3CODE_THREAD_ID", "")
    if (
        details.get("input")
        or not details.get("input_turn")
        or len(history) < 2
        or history[-1].get("channel") != "unknown"
        or os.getenv("WORKMESH_T3_ORIGIN") == "0"
        or not THREAD.fullmatch(thread)
    ):
        return None
    previous = source({"input": history[-2]})
    if not previous:
        return None
    current = _matched(latest(thread), thread, None)
    if (
        current
        and current["_turn"] == details["input_turn"]
        and current["channel"] == previous["channel"]
    ):
        return previous
    return None


def source(details, channel=None, speaker=None, *, now=None):
    """A short-lived observed input, or explicit metadata for this message only."""
    from .privacy import public_note

    if channel is not None and channel not in (*CHANNELS, "unknown"):
        raise ValueError("Invalid input channel")
    at = int(time.time()) if now is None else now
    row = details.get("input")
    if (
        channel is None
        and isinstance(row, dict)
        and row.get("evidence") == "t3"
        and row.get("channel") in CHANNELS
        and type(row.get("at")) is int
        and 0 <= at - row["at"] < 600
    ):
        out = {k: row[k] for k in ("channel", "evidence", "at", "device") if k in row}
    elif channel is not None or speaker is not None:
        out = {"channel": channel or "unknown", "evidence": "declared"}
    else:
        return None
    if speaker is not None:
        speaker = public_note(speaker, 24)
        if not re.fullmatch(r"[^\W\d_][\w.-]{0,23}", speaker):
            raise ValueError("Use a short declared name without spaces")
        out.update(speaker=speaker, speaker_evidence="declared")
    return out


def caption(origin):
    if not origin:
        return ""
    evidence = "Última entrada de T3" if origin["evidence"] == "t3" else "Canal declarado"
    who = origin.get("speaker")
    return f"{evidence} · {place(origin)}" + (f" · nombre declarado {who}" if who else "")


def shown(origin):
    """A device for a person to recognise. Without a name, its kind and identifier."""
    device = origin.get("device")
    if not device:
        return DISPLAY[origin["channel"]] + ", aparato sin identificar"
    kind, _, system = device["system"].partition(" ")
    plain = f"{KIND.get(kind, kind)} {system}".strip()
    return device.get("name") or f"{plain} sin nombre ({device['id']})"


def place(origin):
    return DISPLAY[origin["channel"]] + (f" · {shown(origin)}" if origin.get("device") else "")


def main():
    try:
        block = sys.stdin.buffer.read(256 * 1024 + 1)
        if len(block) > 256 * 1024:
            raise ValueError
        data = json.loads(block)
        print(json.dumps(labels(data["items"] if isinstance(data, dict) else data)))
    except (KeyError, TypeError, ValueError, RecursionError):
        print("Expected T3 item metadata, up to 100 items", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
