"""Tell which paired T3 client sent a message, without keeping tickets or guessing."""

import json
import os
import sqlite3
import stat
import subprocess
import sys
import time
import unittest
from contextlib import closing
from datetime import datetime, timezone
from unittest.mock import patch

from support import ROOT, Project
from test_hooks import event
from test_origins import THREAD, reply

from workmesh import devices
from workmesh.git import Repo
from workmesh.hook import handle
from workmesh.origins import windows_t3
from workmesh.state import Store, actor_id

SENT = "ws.rpc.orchestration.dispatchCommand"
LAUNCHED = "ws.rpc.orchestration.launchThread"
OPENED = "EnvironmentAuth.authenticateWebSocketUpgrade"
TICKET = "NEVER_KEEP_TICKET"


class Devices(Project):
    def setUp(self):
        super().setUp()
        self.db = Store(Repo(self.root))
        self.addCleanup(self.db.close)
        self.now = time.time()
        self.log = self.home / ".t3/userdata/logs/server.trace.ndjson"
        self.log.parent.mkdir(parents=True)
        self.log.touch()
        self.base = self.home / ".t3/userdata/statev2.sqlite"
        with closing(sqlite3.connect(self.base)) as t3:
            t3.execute(
                "CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY, subject TEXT, client_ip_address TEXT,"
                "client_device_type TEXT, client_os TEXT, issued_at TEXT, expires_at TEXT,"
                "last_connected_at TEXT, revoked_at TEXT, proof_key_thumbprint TEXT)"
            )
            t3.execute(
                "CREATE TABLE orchestration_command_receipts(command_id TEXT PRIMARY KEY, aggregate_id TEXT)"
            )
        for ctx in (
            patch("workmesh.hook.schedule"),
            patch("workmesh.devices.Path.home", return_value=self.home),
            patch("workmesh.devices.WAIT", 0),
            patch.dict(os.environ, {"T3CODE_THREAD_ID": THREAD}),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def span(self, name, trace, ident, at, attributes=None, links=()):
        row = {
            "name": name,
            "traceId": trace,
            "spanId": ident,
            "startTimeUnixNano": str(int(at * 1e9)),
            "endTimeUnixNano": str(int(at * 1e9)),
            "attributes": attributes or {},
            "links": [{"traceId": t, "spanId": s} for t, s in links],
        }
        with self.log.open("a", encoding="utf-8") as out:
            out.write(json.dumps(row) + "\n")

    def client(self, ident, at, kind="mobile", system="Android", key=None, subject="one-time-token", **row):
        def moment(value):
            return value and datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")

        data = {
            "session_id": ident,
            "subject": subject,
            "client_ip_address": "10.9.8.7",
            "client_device_type": kind,
            "client_os": system,
            "issued_at": moment(self.now - 9999),
            "expires_at": moment(self.now + 9999),
            "last_connected_at": moment(at),
            "revoked_at": moment(row.get("revoked")),
            "proof_key_thumbprint": key,
        }
        with closing(sqlite3.connect(self.base)) as t3, t3:
            t3.execute(
                f"INSERT INTO auth_sessions({','.join(data)}) VALUES({','.join('?' * len(data))})",
                [*data.values()],
            )
        return devices.device_id(ident, subject, key)

    def connect(self, trace, ago):
        self.span(OPENED, trace, trace + "-auth", self.now - ago)
        return self.now - ago

    def send(self, trace, ago=1, thread=THREAD, surface="mobile", agent="okhttp/5.4.0"):
        self.span(
            SENT,
            "rpc" + trace,
            f"s{ago}{trace}",
            self.now - ago,
            {
                "orchestration_v2.command_type": "message.dispatch",
                "orchestration_v2.thread_id": thread,
                "t3.client.surface": surface,
                "user_agent.original": agent,
            },
            [(trace, trace + "-ws")],
        )

    def prompt(self, channel="mobile"):
        with patch("workmesh.origins.latest", return_value=reply(channel)):
            return str(handle("claude", dict(event(self.root, "claude", "a", "UserPromptSubmit"))))

    def device(self):
        row = json.loads(self.db.get(actor_id(self.db.repo, "claude", "a"))["details"])
        return (row.get("input") or {}).get("device")

    def test_an_open_connection_names_only_the_client_that_started_it(self):
        ident = self.client("phone-session", self.connect("aa", 300) + 0.3)
        self.client("laptop-session", self.now - 9000, "desktop", "macOS")
        self.send("aa")
        text = self.prompt()
        self.assertIn(f"mobile Android [{ident}]", text)
        self.assertIn("unnamed", text)
        self.assertEqual(self.device(), {"id": ident, "system": "mobile Android"})

        devices.rename(ident, "Móvil de Ana")
        self.send("aa", 0.5)
        text = self.prompt()
        self.assertIn('device label "Móvil de Ana"', text)
        self.assertIn("does not prove who", text)
        self.assertEqual(self.device()["name"], "Móvil de Ana")

    def test_doubtful_evidence_never_picks_a_device(self):
        with self.subTest("two clients connected at the same moment"):
            start = self.connect("aa", 300)
            self.client("one", start + 0.3)
            self.client("two", start + 0.9)
            self.send("aa", 5)
            self.assertIn("T3 mobile · input channel only", self.prompt())
            self.assertIsNone(self.device())
        with self.subTest("two waiting messages from different connections, then a clear one"):
            with closing(sqlite3.connect(self.base)) as t3, t3:
                t3.execute("DELETE FROM auth_sessions")
            ident = self.client("three", self.connect("bb", 200) + 0.2)
            self.send("aa", 4)
            self.send("bb", 3)
            self.prompt()
            self.assertIsNone(self.device())
            self.send("bb", 2)
            self.prompt()
            self.assertEqual(self.device()["id"], ident)
        with self.subTest("a prompt that nobody sent from a client"):
            self.prompt()
            self.assertIsNone(self.device())
        with self.subTest("two phones of a kind and a start that was rotated away"):
            self.client("four", self.now - 8000)
            self.send("cc", 1)
            self.prompt()
            self.assertIsNone(self.device())
        with self.subTest("another thread"):
            self.send("bb", 0.5, thread="00000000-0000-4000-8000-000000000000")
            self.prompt()
            self.assertIsNone(self.device())

    def test_the_only_paired_client_of_its_kind_is_named_without_a_start_time(self):
        mac = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/152 Electron/44"
        self.client("phone", self.now - 7000)
        remote = self.client("remote", None, "desktop", "macOS")
        # The desktop app of this machine reports no system.
        self.client("local", self.now - 9000, "desktop", None, subject="desktop-bootstrap")
        for host, found in (("Windows", remote), ("macOS", None)):
            with self.subTest(host), patch("workmesh.devices.HOST", host):
                devices.connections_file().unlink(missing_ok=True)
                self.send("old", 3 if found else 2, surface="desktop", agent=mac)
                self.prompt("web")
                self.assertEqual((self.device() or {}).get("id"), found)
        with self.subTest("a browser could be any computer or phone"):
            self.send("tab", 1, surface="web", agent=mac)
            self.prompt("web")
            self.assertIsNone(self.device())

    def test_tickets_addresses_and_session_ids_never_leave_the_reader(self):
        start = self.connect("aa", 300)
        self.client("raw-session-id", start + 0.3, key="raw-device-key")
        self.span(
            "http.server GET",
            "aa",
            "aa-ws",
            start,
            {
                "http.route": "/ws",
                "url.query": f"clientDeviceModel=SM-1&clientOs=Android&wsTicket={TICKET}",
                "url.full": f"http://10.9.8.7/ws?wsTicket={TICKET}",
                "client.address": "10.9.8.7",
            },
        )
        self.send("aa")
        text = self.prompt() + json.dumps(devices.known())
        self.assertIn("SM-1", text)
        ledger = "".join(str(tuple(r)) for r in self.db.db.execute("SELECT * FROM cache"))
        ledger += "".join(str(tuple(r)) for r in self.db.db.execute("SELECT * FROM sessions"))
        for secret in (TICKET, "10.9.8.7", "raw-session-id", "raw-device-key", "NEVER_RECORD_PROMPT"):
            self.assertNotIn(secret, text + ledger)

    def test_the_person_sees_the_device_once_and_again_when_it_changes(self):
        def visible(trace, ago):
            self.send(trace, ago, agent="CFNetwork/3 Darwin/27" if trace == "bb" else "okhttp/5.4.0")
            with patch("workmesh.origins.latest", return_value=reply("mobile")):
                answer = handle("claude", dict(event(self.root, "claude", "a", "UserPromptSubmit")))
            return answer.get("systemMessage", "")

        phone = self.client("phone", self.connect("aa", 400) + 0.3)
        tablet = self.client("tablet", self.connect("bb", 300) + 0.3, "tablet", "iOS")
        devices.rename(phone, "Sergio's Samsung")
        self.assertEqual(visible("aa", 9), "Workmesh · Enviado desde Sergio's Samsung")
        self.assertEqual(visible("aa", 8), "")
        self.assertEqual(visible("bb", 7), f"Workmesh · Enviado desde tableta iOS sin nombre ({tablet})")
        self.assertEqual(visible("aa", 6), "Workmesh · Enviado desde Sergio's Samsung")
        self.client("spare", self.now - 8000)
        self.assertEqual(visible("zz", 5), "Workmesh · Enviado desde móvil, aparato sin identificar")

    def launch(self, trace, command, thread):
        self.span(
            LAUNCHED,
            "rpc" + command,
            command,
            self.now - 5,
            {
                "orchestration_v2.command_id": command,
                "t3.client.surface": "mobile",
                "user_agent.original": "okhttp/5.4.0",
            },
            [(trace, trace + "-ws")],
        )
        with closing(sqlite3.connect(self.base)) as t3, t3:
            t3.execute("INSERT INTO orchestration_command_receipts VALUES(?,?)", (command + ":create", thread))

    def test_the_message_that_creates_a_thread_is_found_by_its_command(self):
        other = "00000000-0000-4000-8000-000000000000"
        first = self.client("one", self.connect("aa", 400) + 0.3)
        self.client("two", self.connect("bb", 300) + 0.3)
        self.launch("bb", "command-b", other)
        self.prompt()
        self.assertIsNone(self.device())
        self.launch("aa", "command-a", THREAD)
        self.prompt()
        self.assertEqual(self.device()["id"], first)

    def test_a_name_survives_the_sessions_that_t3_issues_again(self):
        start = self.connect("aa", 300)
        first = self.client("session-1", start + 0.3, key="phone-key", revoked=self.now - 100)
        devices.rename(first, "Sergio's Samsung")
        # The open connection still belongs to the revoked session of the same phone.
        self.assertEqual(self.client("session-2", None, key="phone-key"), first)
        self.client("other", self.now - 5000, key="other-key")
        self.send("aa")
        self.prompt()
        self.assertEqual(self.device()["name"], "Sergio's Samsung")
        desktop = [self.client(f"start-{n}", None, "desktop", None, subject="desktop-bootstrap") for n in (1, 2)]
        self.assertEqual(len(set(desktop)), 1)
        self.assertEqual(sorted(d["id"] for d in devices.known() if d.get("name")), [first])

    def test_the_sessions_are_read_once_per_connection(self):
        self.client("phone", self.connect("aa", 300) + 0.3)
        with patch("workmesh.devices._sessions", side_effect=devices._sessions) as run:
            for ago in (3, 2, 1):
                self.send("aa", ago)
                self.prompt()
                self.assertTrue(self.device())
        self.assertEqual(run.call_count, 1)

    def test_a_missing_or_failing_source_keeps_the_plain_channel(self):
        self.connect("aa", 300)
        self.send("aa")
        self.base.unlink()
        self.assertIn("T3 mobile · input channel only", self.prompt())
        self.base.write_bytes(b"not a database, and longer than one hundred bytes " * 4)
        self.send("aa", 0.5)
        self.assertIn("T3 mobile · input channel only", self.prompt())
        self.log.unlink()
        self.assertIn("T3 mobile · input channel only", self.prompt())

    def test_a_slow_t3_never_costs_the_other_notices(self):
        def slow(*_):
            time.sleep(1.5)
            return reply("mobile")

        begun = time.monotonic()
        with patch("workmesh.origins.LIMIT", 0.2), patch("workmesh.origins.latest", side_effect=slow):
            text = str(handle("claude", event(self.root, "claude", "a", "UserPromptSubmit")))
        self.assertLess(time.monotonic() - begun, 1.4)
        self.assertIn("Workmesh " + actor_id(self.db.repo, "claude", "a"), text)
        self.assertNotIn("T3 mobile", text)
        self.assertIsNone(self.device())

    def test_a_limited_installation_asks_nothing_about_other_projects(self):
        here = json.dumps([str(self.root / ".git")])
        prompt = event(self.root, "claude", "a", "UserPromptSubmit")
        with patch("workmesh.origins.latest", return_value=reply("mobile")) as read:
            with patch.dict(os.environ, {"WORKMESH_PROJECTS": json.dumps(["/elsewhere/.git"])}):
                with self.assertRaises(ValueError):
                    handle("claude", prompt)
                self.assertEqual(read.call_count, 0)
            with patch.dict(os.environ, {"WORKMESH_PROJECTS": here}):
                self.assertIn("T3 mobile", str(handle("claude", prompt)))
                tree = self.tree("linked")
                self.assertIn("T3 mobile", str(handle("claude", dict(prompt, cwd=str(tree)))))

    def test_names_are_short_plain_private_and_removable(self):
        ident = self.client("phone", self.now)
        for wrong in ("", "x" * 25, "two\nlines", "a]b", 'a"b', "ana@example.com"):
            with self.assertRaises(ValueError):
                devices.rename(ident, wrong)
        with self.assertRaises(ValueError):
            devices.rename("ffffffff", "Móvil")
        devices.rename(ident, "Móvil 2")
        self.assertEqual(devices.known()[0]["name"], "Móvil 2")
        file = devices.names_file()
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        devices.rename(ident, None)
        self.assertNotIn("name", devices.known()[0])


class Commands(unittest.TestCase):
    def test_windows_shim_receives_only_plain_arguments(self):
        shell, shim = r"C:\Windows\System32\cmd.exe", r"C:\Users\Ana López\.t3\bin\t3.cmd"
        self.assertEqual(
            windows_t3(shell, shim, ("auth", "session", "list", "--json")),
            f'"{shell}" /d /v:off /s /c ""{shim}" auth session list --json"',
        )
        for unsafe in ("a&b", "a b", "%PATH%", 'a"b', "a|b", "^"):
            with self.assertRaises(ValueError):
                windows_t3(shell, shim, ("thread", "show", unsafe))
        with self.assertRaises(ValueError):
            windows_t3(shell, r"C:\Users\%x%\t3.cmd", ("auth",))

    def test_cli_help_lists_devices(self):
        p = subprocess.run(
            [sys.executable, "-IBS", str(ROOT / "run.py"), "devices", "--help"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("--name", p.stdout)


if __name__ == "__main__":
    unittest.main()
