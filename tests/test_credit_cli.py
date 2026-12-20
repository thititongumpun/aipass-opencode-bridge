"""credit.py CLI. Offline: a throw-away Unix socket in a temp dir stands in for the launcher; no network, no agents."""
import contextlib
import io
import json
import os
import socket
import stat
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

import credit

NOW = lambda: datetime(2026, 12, 20, 14, 3, 22)
OK = {"credits": {"available": 12.5, "limit": 50, "decimals": 2}, "selected": "EVIL-model\x1b[31m"}


class Tty(io.StringIO):
    def isatty(self):
        return True


class Server:
    """Accepts one connection, sends `payload` (bytes) then optionally hangs."""

    def __init__(self, tmp, payload, hang=False):
        self.path = os.path.join(tmp, "c.sock")
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(self.path)
        self.srv.listen(4)
        self.payload, self.hang, self.done = payload, hang, threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            with contextlib.suppress(OSError):
                c.sendall(self.payload)
            if self.hang:
                self.done.wait(5)
            c.close()

    def close(self):
        self.done.set()
        self.srv.close()


def line(obj):
    return json.dumps(obj).encode() + b"\n"


class CreditCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.servers = []

    def serve(self, payload, hang=False):
        s = Server(self.tmp.name, payload, hang)
        self.servers.append(s)
        self.addCleanup(s.close)
        return s.path

    def test_parse_accepts_only_sane_numbers_and_never_echoes_text(self):
        self.assertEqual(credit.parse(line({"credits": {"available": 10**400, "limit": 5}})), ("error", credit.MSG_INVALID))
        self.assertEqual(credit.money(17586.16111), "17,586.16111")
        self.assertEqual(credit.parse(line(OK)), ("ok", 12.5, 50.0))
        for bad in (b"{", b"[]", b"null", b'{"credits":{"available":"1","limit":5}}', b'{"credits":{"available":true,"limit":5}}',
                    b'{"credits":{"available":NaN,"limit":5}}', b'{"credits":{"available":-1,"limit":5}}',
                    b'{"credits":{"available":1e99,"limit":5}}', b'{"credits":{"limit":5}}', b"\xff\xfe"):
            self.assertEqual(credit.parse(bad), ("error", credit.MSG_INVALID), bad)
        self.assertEqual(credit.parse(b'{"error":"offline"}'), ("error", credit.MSG_OFFLINE))
        self.assertEqual(credit.parse(b'{"error":"unavailable"}'), ("error", credit.MSG_UNAVAILABLE))
        self.assertEqual(credit.parse(b'{"error":"<script>boom"}'), ("error", credit.MSG_INVALID))

    def test_render_shows_remaining_limit_used_percent_bar_time_but_no_model(self):
        text = credit.render(("ok", 12.5, 50.0), NOW())
        for want in ("12.50", "50.00", "37.50", "25.0%", "[#####---------------]", "2026-12-20 14:03:22"):
            self.assertIn(want, text)
        self.assertNotIn("EVIL", credit.render(credit.parse(line(OK)), NOW()))
        self.assertIn("0.0%", credit.render(("ok", 0.0, 10.0), NOW()))
        self.assertIn("100.0%", credit.render(("ok", 99.0, 10.0), NOW()))  # over limit is clamped, used never negative
        self.assertIn("0.00", credit.render(("ok", 99.0, 10.0), NOW()))
        zero = credit.render(("ok", 0.0, 0.0), NOW())  # no division by zero
        self.assertNotIn("%", zero)

    def test_fetch_reads_one_line_from_the_socket(self):
        self.assertEqual(credit.fetch(self.serve(line(OK))), ("ok", 12.5, 50.0))

    def test_fetch_is_safe_when_offline_hung_oversized_or_not_ours(self):
        missing = os.path.join(self.tmp.name, "none.sock")
        self.assertEqual(credit.fetch(missing), ("error", credit.MSG_OFFLINE))
        plain = Path(self.tmp.name, "plain")
        plain.write_text("x")
        self.assertFalse(stat.S_ISSOCK(plain.stat().st_mode))
        self.assertEqual(credit.fetch(str(plain)), ("error", credit.MSG_OFFLINE))
        stale = Path(self.tmp.name, "stale.sock")  # socket file left behind, nobody listening
        s = socket.socket(socket.AF_UNIX)
        s.bind(str(stale))
        s.close()
        self.assertEqual(credit.fetch(str(stale)), ("error", credit.MSG_OFFLINE))
        self.assertEqual(credit.fetch(self.serve(b'{"credits":', hang=True), timeout=0.3), ("error", credit.MSG_OFFLINE))
        os.unlink(self.servers[-1].path)
        big = self.serve(b"x" * 100_000)  # never a newline: read stops at the bound
        self.assertEqual(credit.fetch(big), ("error", credit.MSG_INVALID))
        os.unlink(big)
        self.assertEqual(credit.fetch(self.serve(b"\n")), ("error", credit.MSG_INVALID))

    def test_default_socket_follows_xdg_state_home(self):
        old = os.environ.get("XDG_STATE_HOME")
        self.addCleanup(lambda: os.environ.__setitem__("XDG_STATE_HOME", old) if old else os.environ.pop("XDG_STATE_HOME", None))
        os.environ["XDG_STATE_HOME"] = "/x/state"
        self.assertEqual(credit.default_socket(), "/x/state/opencode-aipass-mobile/credit.sock")

    def test_once_prints_and_sets_exit_code(self):
        out = io.StringIO()
        self.assertEqual(credit.main(["--socket", self.serve(line(OK))], out, now=NOW), 0)
        self.assertIn("12.50", out.getvalue())
        self.assertNotIn("\x1b", out.getvalue())
        out = io.StringIO()
        self.assertEqual(credit.main(["--socket", os.path.join(self.tmp.name, "none")], out, now=NOW), 1)
        self.assertIn(credit.MSG_OFFLINE, out.getvalue())

    def test_watch_redraws_in_place_never_shows_stale_value_and_ctrl_c_exits_cleanly(self):
        path = self.serve(line(OK))
        out, calls = Tty(), []

        def sleep(n):
            calls.append(n)
            if len(calls) == 1:
                os.unlink(path)  # launcher disappears between rounds
            else:
                raise KeyboardInterrupt

        self.assertEqual(credit.main(["--watch", "--socket", path], out, sleep=sleep, now=NOW), 0)
        self.assertEqual(calls, [60, 60])
        frames = out.getvalue().split("\x1b[H\x1b[J")[1:]
        self.assertEqual(len(frames), 2)
        self.assertIn("12.50", frames[0])
        self.assertIn(credit.MSG_OFFLINE, frames[1])
        self.assertNotIn("12.50", frames[1])

    def test_watch_without_a_tty_emits_no_escape_codes(self):
        out = io.StringIO()

        def sleep(n):
            raise KeyboardInterrupt

        credit.main(["--watch", "--interval", "30", "--socket", self.serve(line(OK))], out, sleep=sleep, now=NOW)
        self.assertNotIn("\x1b", out.getvalue())
        self.assertIn("30", out.getvalue())

    def test_interval_below_the_minimum_is_rejected(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
            credit.main(["--watch", "--interval", "14"], io.StringIO())
        self.assertEqual(e.exception.code, 2)

    def test_script_is_executable_with_a_shebang(self):
        p = Path(credit.__file__)
        self.assertTrue(os.access(p, os.X_OK))
        self.assertEqual(p.read_text().splitlines()[0], "#!/usr/bin/env python3")

    def test_offline_message_references_aipass_bridge(self):
        self.assertIn("AiPASS Bridge", credit.MSG_OFFLINE)
        self.assertNotIn("Desktop V2", credit.MSG_OFFLINE)


if __name__ == "__main__":
    unittest.main()
