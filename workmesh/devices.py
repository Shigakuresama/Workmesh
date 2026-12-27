"""Which paired T3 client sent the latest message of a thread. Never which person.

T3 stores only the channel of a message. Its local diagnostics link each message to a
connection, and its command line dates the last connection of every paired client. The same
file holds connection tickets, so only the fields named here are read and no line is kept.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl

from .privacy import digest, public_note

TRACE = ".t3/userdata/logs/server.trace.ndjson"
SENT = "ws.rpc.orchestration.dispatchCommand"
OPENED = "EnvironmentAuth.authenticateWebSocket"
RECENT = 600
# T3 dates a client right after it accepts the connection.
GAP = 2
# T3 writes its diagnostics in batches of up to one second.
WAIT = 0.5
LIMIT = 1.5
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


def run_t3(*args, timeout):
    from .origins import t3_json

    return t3_json(*args, timeout=timeout)


def client_id(session):
    return digest("t3-client", session)[:8]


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


def _sent(thread, after, now):
    """Time, connection and kind of client of the messages sent to a thread, oldest first."""
    found = []
    for path in _logs()[:2]:
        for row in _rows(path, thread.encode()):
            info, links = row["attributes"], row.get("links")
            if (
                row.get("name") == SENT
                and info.get("orchestration_v2.command_type") == "message.dispatch"
                and info.get("orchestration_v2.thread_id") == thread
                and isinstance(links, list)
                and len(links) == 1
                and after < _start(row) <= now + GAP
            ):
                agent = str(info.get("user_agent.original"))
                system = next((name for mark, name in SYSTEMS if mark in agent), "")
                kind = (str(info.get("t3.client.surface")), system)
                found.append((_start(row), str(links[0].get("traceId")), kind))
    return sorted(found)


def _opened(trace):
    for path in _logs():
        for row in _rows(path, trace.encode()):
            if row.get("traceId") == trace and str(row.get("name")).startswith(OPENED):
                return _start(row)
    return None


def _clients(timeout):
    rows = run_t3("auth", "session", "list", "--json", timeout=timeout)
    found = []
    for row in rows if isinstance(rows, list) else []:
        info = row.get("client") or {}
        kind, system = info.get("deviceType"), info.get("os")
        if kind == "desktop" and not system and info.get("ipAddress") in ("127.0.0.1", "::1"):
            system = HOST
        # Closed vocabularies in T3. Anything else could be free text.
        words = [w for w in (kind, system) if re.fullmatch(r"\w{2,16}", w or "")]
        seen = row.get("lastConnectedAt")
        found.append(
            {
                "id": client_id(str(row.get("sessionId"))),
                "system": " ".join(w for w in words if w != "unknown") or "unknown",
                "kind": (kind, system),
                "seen": datetime.fromisoformat(seen.replace("Z", "+00:00")).timestamp() if seen else None,
            }
        )
    return found


def _sender(clients, opened, surface, system):
    """The client that connected at that moment or, without one, the only one of its kind."""
    kinds = KINDS.get(surface)
    able = [
        c
        for c in clients
        if not kinds or (c["kind"][0] in kinds and (not system or c["kind"][1] in (system, None)))
    ]
    near = [c for c in able if opened and c["seen"] and abs(c["seen"] - opened) <= GAP]
    # A browser can belong to any of them, so only its time counts.
    left = near or (able if kinds else [])
    return left[0] if len(left) == 1 else None


def _client_of(trace, kind):
    """Ask T3 once for each connection. Its answer holds until that connection closes."""
    key, saved = digest(trace)[:20], _load(connections_file())
    client = saved.get(key)
    if isinstance(client, dict) and set(client) == {"id", "system"}:
        return client
    client = _sender(_clients(LIMIT), _opened(trace), *kind)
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


def known(timeout=5):
    """Paired clients for a person to name, latest connection first."""
    clients, names = _clients(timeout), _names()
    models = list(_models())
    for client in clients:
        client.pop("kind")
        near = {m for at, m in models if client["seen"] and abs(at - client["seen"]) <= GAP}
        if len(near) == 1:
            client["model"] = near.pop()
        if client["id"] in names:
            client["name"] = names[client["id"]]
    return sorted(clients, key=lambda c: -(c["seen"] or 0))


def rename(ident, name):
    """Save a label for one paired client, or remove it."""
    names = _names()
    if name is None:
        names.pop(ident, None)
    else:
        name = public_note(name, 24)
        if not NAME.fullmatch(name):
            raise ValueError("Use a short device name with letters, numbers and spaces")
        if ident not in {c["id"] for c in _clients(5)}:
            raise ValueError("Unknown device. Run workmesh devices to see their identifiers")
        names[ident] = name
    _save(names_file(), names)
