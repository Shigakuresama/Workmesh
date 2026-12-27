"""Which paired T3 client sent the latest message of a thread. Never which person.

T3 stores only the channel of a message. Its local diagnostics link each message to a
connection, and its local database dates the last connection of every paired client. The
diagnostics hold connection tickets, so only the fields named here are read and no line is kept.
Only the two tables named here are read, never a message, and nothing is ever written.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl

from .privacy import digest, public_note

TRACE = ".t3/userdata/logs/server.trace.ndjson"
BASE = ".t3/userdata/statev2.sqlite"
# The subject of the desktop app that runs T3 on this computer.
LOCAL = "desktop-bootstrap"
SENT = "ws.rpc.orchestration.dispatchCommand"
LAUNCHED = "ws.rpc.orchestration.launchThread"
OPENED = "EnvironmentAuth.authenticateWebSocket"
RECENT = 600
# T3 dates a client right after it accepts the connection.
GAP = 2
# T3 writes its diagnostics in batches of up to one second.
WAIT = 0.5
HOST = {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, "Linux")
KINDS = {"mobile": ("mobile", "tablet"), "desktop": ("desktop",)}
SYSTEMS = (
    ("okhttp", "Android"),
    ("CFNetwork", "iOS"),
    ("iPhone", "iOS"),
    ("iPad", "iOS"),
    ("Macintosh", "macOS"),
    ("Windows NT", "Windows"),
    ("Android", "Android"),
    ("Linux", "Linux"),
)
NAME = re.compile(r"[^\W_][\w .'-]{0,23}")


def device_id(session, subject, key):
    """T3 issues sessions again. The key of a device stays, and so does this computer."""
    if key:
        return digest("t3-device", key)[:8]
    return digest("t3-device", "local" if subject == LOCAL else "session:" + session)[:8]


def _logs():
    """The live file and its rotations, newest first."""
    first = Path.home() / TRACE
    found = []
    for path in (first, *(first.with_name(f"{first.name}.{n}") for n in range(1, 11))):
        try:
            if os.name == "nt":
                from .windows import local

                local(path)
            info = path.lstat()
        except OSError:
            continue
        if (
            stat.S_ISREG(info.st_mode)
            and (os.name == "nt" or info.st_uid == os.getuid())
            and info.st_size <= 32 << 20
        ):
            found.append((info.st_mtime, path))
    return [path for _, path in sorted(found, reverse=True)]


def _rows(path, needle):
    """Parse only the lines that contain a literal. The file can end in a partial line."""
    try:
        raw = path.read_bytes()
    except OSError:
        return
    at = 0
    while (at := raw.find(needle, at)) >= 0:
        start = raw.rfind(b"\n", 0, at) + 1
        end = raw.find(b"\n", at)
        at = len(raw) if end < 0 else end
        try:
            row = json.loads(raw[start:at])
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict) and isinstance(row.get("attributes"), dict):
            yield row


def _start(row):
    return int(row.get("startTimeUnixNano") or 0) / 1e9


def _t3(query, *values):
    base = Path.home() / BASE
    if os.name == "nt":
        from .windows import local

        local(base)
    with closing(sqlite3.connect(base.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
        return db.execute(query, values).fetchall()


def _created(thread, command):
    """The span that launches a thread names only its command. Receipts name the thread."""
    if not re.fullmatch(r"[\w:.-]{8,200}", command):
        return False
    rows = _t3(
        "SELECT DISTINCT aggregate_id FROM orchestration_command_receipts "
        "WHERE command_id >= ? AND command_id < ?",
        command,
        command + "~",
    )
    return rows == [(thread,)]


def _sent(thread, after, now):
    """Time, connection and kind of client of the messages sent to a thread, oldest first."""
    found = []
    for path in _logs()[:2]:
        rows = [*_rows(path, thread.encode()), *_rows(path, LAUNCHED.encode())]
        for row in rows:
            info, links, name = row["attributes"], row.get("links"), row.get("name")
            if not isinstance(links, list) or len(links) != 1 or not after < _start(row) <= now + GAP:
                continue
            if (
                name == SENT
                and info.get("orchestration_v2.command_type") == "message.dispatch"
                and info.get("orchestration_v2.thread_id") == thread
            ) or (name == LAUNCHED and _created(thread, str(info.get("orchestration_v2.command_id")))):
                agent = str(info.get("user_agent.original"))
                system = next((label for mark, label in SYSTEMS if mark in agent), "")
                kind = (str(info.get("t3.client.surface")), system)
                found.append((_start(row), str(links[0].get("traceId")), kind))
    return sorted(found)


def _opened(trace):
    for path in _logs():
        for row in _rows(path, trace.encode()):
            if row.get("traceId") == trace and str(row.get("name")).startswith(OPENED):
                return _start(row)
    return None


def _moment(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() if value else None


def _sessions():
    """Paired clients, also with a session that T3 has already replaced."""
    rows = _t3(
        "SELECT session_id, subject, proof_key_thumbprint, client_device_type, client_os, "
        "last_connected_at, revoked_at, expires_at FROM auth_sessions "
        "WHERE client_device_type != 'bot' ORDER BY issued_at DESC LIMIT 500"
    )
    now, found = time.time(), []
    for session, subject, key, kind, system, seen, revoked, expires in rows:
        system = HOST if subject == LOCAL and not system else system
        # Closed vocabularies in T3. Anything else could be free text.
        words = [w for w in (kind, system) if w != "unknown" and re.fullmatch(r"\w{2,16}", w or "")]
        found.append(
            {
                "id": device_id(session, subject, key),
                "system": " ".join(words) or "unknown",
                "seen": _moment(seen),
                "kind": (kind, system),
                "active": not revoked and _moment(expires) > now,
            }
        )
    return found


def _sender(sessions, opened, surface, system):
    """The client that connected at that moment or, without one, the only one of its kind."""
    kinds = KINDS.get(surface)
    able = [
        s
        for s in sessions
        if not kinds or (s["kind"][0] in kinds and (not system or s["kind"][1] in (system, None)))
    ]
    near = [s for s in able if opened and s["seen"] and abs(s["seen"] - opened) <= GAP]
    # A browser can belong to any of them, so only its time counts.
    left = near or ([s for s in able if s["active"]] if kinds else [])
    return left[0] if len({s["id"] for s in left}) == 1 else None


def _client_of(trace, kind):
    """Look once for each connection. The answer holds until that connection closes."""
    key, saved = digest(trace)[:20], _load(connections_file())
    client = saved.get(key)
    if isinstance(client, dict) and set(client) == {"id", "system"}:
        return client
    client = _sender(_sessions(), _opened(trace), *kind)
    if not client:
        return None
    client = {k: client[k] for k in ("id", "system")}
    _save(connections_file(), dict([*saved.items()][-40:], **{key: client}))
    return client


def search(thread):
    """The latest connection that sent something to a thread. It runs beside the hook."""
    until = time.monotonic() + (WAIT if _logs() else 0)
    while not (sent := _sent(thread, time.time() - RECENT, time.time())) and time.monotonic() < until:
        time.sleep(0.1)
    return {"trace": sent[-1][1], "client": _client_of(*sent[-1][1:])} if sent else None


def identify(db, thread, found):
    """The client of the one connection that can have sent this message, or None."""
    if not found or not found["client"]:
        return None
    now, key = time.time(), "t3-sent:" + digest(thread)[:20]
    sent = _sent(thread, max(db.cached(key) or 0, now - RECENT), now)
    if not sent:
        return None
    traces = {trace for _, trace, _ in sent}
    with db.transaction():
        # Messages wait in order. With several connections, start again after all of them.
        db.cache(key, sent[0][0] if len(traces) == 1 else sent[-1][0])
    if traces != {found["trace"]}:
        return None
    name = _names().get(found["client"]["id"])
    return dict(found["client"], name=name) if name else found["client"]


def _state(name):
    from .state import home

    return home() / name


def connections_file():
    return _state("connections.json")


def names_file():
    return _state("devices.json")


def _load(file):
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(file, data):
    from .state import private_dir

    fd, temporary = tempfile.mkstemp(dir=private_dir(file.parent), prefix=".devices-")
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
    os.replace(temporary, file)


def _names():
    return {
        k: v for k, v in _load(names_file()).items() if isinstance(v, str) and NAME.fullmatch(v)
    }


def _models():
    """T3 records the model of a phone when its connection closes."""
    for path in _logs():
        for row in _rows(path, b"clientDeviceModel="):
            if row["attributes"].get("http.route") == "/ws":
                query = dict(parse_qsl(str(row["attributes"].get("url.query"))))
                model = query.get("clientDeviceModel", "")
                if re.fullmatch(r"[\w ().,+-]{1,40}", model):
                    yield _start(row), model


def known():
    """Paired devices for a person to name, latest connection first."""
    names, models, found = _names(), list(_models()), {}
    for row in _sessions():
        device = found.setdefault(row["id"], {"id": row["id"], "system": row["system"], "seen": None})
        near = {m for at, m in models if row["seen"] and abs(at - row["seen"]) <= GAP}
        if len(near) == 1:
            device["model"] = near.pop()
        device["seen"] = max(filter(None, (device["seen"], row["seen"])), default=None)
        device["active"] = device.get("active", False) or row["active"]
    for ident, device in found.items():
        if ident in names:
            device["name"] = names[ident]
    kept = [d for d in found.values() if d.pop("active") or "name" in d]
    return sorted(kept, key=lambda d: -(d["seen"] or 0))


def rename(ident, name):
    """Save a label for one paired client, or remove it."""
    names = _names()
    if name is None:
        names.pop(ident, None)
    else:
        name = public_note(name, 24)
        if not NAME.fullmatch(name):
            raise ValueError("Use a short device name with letters, numbers and spaces")
        if ident not in {s["id"] for s in _sessions()}:
            raise ValueError("Unknown device. Run workmesh devices to see their identifiers")
        names[ident] = name
    _save(names_file(), names)
