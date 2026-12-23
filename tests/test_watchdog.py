# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Watchdog outside kino's cgroup (systemd-run --scope), ready, vt leave always and with retries."""
import io
import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(REPO, "lib")
sys.path.insert(0, LIB)

from kinolib import player  # noqa: E402
from kinolib import watchdog  # noqa: E402

PY = sys.executable

FAKE_SYSTEMD_RUN = (
    "#!" + PY + "\n"
    "import json, os, sys\n"
    "open(os.environ['FAKE_SR_LOG'], 'a').write(json.dumps(sys.argv[1:]) + chr(10))\n"
    "if os.environ.get('FAKE_SR_FAIL'):\n"
    "    sys.exit(1)\n"
    "i = sys.argv.index('--')\n"
    "os.execvp(sys.argv[i + 1], sys.argv[i + 1:])\n"
)

COUNT_LEAVE = (
    "import sys\n"
    "p = sys.argv[1]\n"
    "n = 0\n"
    "try:\n"
    "    n = len(open(p).read().split())\n"
    "except OSError:\n"
    "    pass\n"
    "open(p, 'a').write('x\\n')\n"
    "sys.exit(0 if n + 1 >= int(sys.argv[2]) else 1)\n"
)


class WatchdogStartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-wd-")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.sr_log = os.path.join(self.tmp, "sr.log")
        self.leave_log = os.path.join(self.tmp, "leave.log")
        self.fake = os.path.join(self.bin, "systemd-run")
        with open(self.fake, "w", encoding="utf-8") as f:
            f.write(FAKE_SYSTEMD_RUN)
        os.chmod(self.fake, 0o755)
        self.env = {
            "PATH": self.bin + os.pathsep + os.environ.get("PATH", ""),
            "FAKE_SR_LOG": self.sr_log,
            "XDG_STATE_HOME": os.path.join(self.tmp, "state"),
        }
        self.patch = mock.patch.dict(os.environ, self.env)
        self.patch.start()
        os.environ.pop("KINO_NO_SYSTEMD", None)

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def leave_cmd(self):
        return [PY, "-c", "open(%r,'a').write('leave\\n')" % self.leave_log]

    def test_start_goes_through_systemd_run_scope(self):
        wd = watchdog.start(self.leave_cmd(), os.path.join(self.tmp, "no.sock"))
        try:
            args = json.loads(open(self.sr_log, encoding="utf-8").read().splitlines()[0])
            self.assertEqual(args[:5], ["--user", "--scope", "--quiet", "--collect", "--"])
            self.assertEqual(args[5], PY)
            self.assertEqual(args[6:8], ["-m", "kinolib.watchdog"])
        finally:
            wd.ok()

    def test_fallback_direct_when_systemd_run_fails(self):
        self.env_patch = mock.patch.dict(os.environ, {"FAKE_SR_FAIL": "1"})
        self.env_patch.start()
        try:
            wd = watchdog.start(self.leave_cmd(), os.path.join(self.tmp, "no.sock"))
            try:
                self.assertEqual(wd._p.args[0], PY)
            finally:
                wd.ok()
        finally:
            self.env_patch.stop()

    def test_fallback_when_kino_no_systemd(self):
        with mock.patch.dict(os.environ, {"KINO_NO_SYSTEMD": "1"}):
            wd = watchdog.start(self.leave_cmd(), os.path.join(self.tmp, "no.sock"))
            try:
                self.assertEqual(wd._p.args[0], PY)
            finally:
                wd.ok()
        self.assertFalse(os.path.exists(self.sr_log))


class WatchdogMainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-wdm-")
        self.leave_log = os.path.join(self.tmp, "leave.log")
        self.patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": os.path.join(self.tmp, "state")})
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_main(self, leave, stdin_bytes=b""):
        fake_stdin = mock.Mock()
        fake_stdin.buffer = io.BytesIO(stdin_bytes)
        with mock.patch.object(sys, "stdin", fake_stdin), mock.patch.object(sys, "stdout", io.StringIO()), \
                mock.patch.object(watchdog, "_detach_stdio"):
            return watchdog.main([json.dumps(leave), ""])

    def lines(self):
        try:
            return open(self.leave_log, encoding="utf-8").read().splitlines()
        except OSError:
            return []

    def test_leave_runs_when_stop_player_raises(self):
        leave = [PY, "-c", "open(%r,'a').write('leave\\n')" % self.leave_log]
        with mock.patch.object(player, "stop_player", side_effect=RuntimeError("boom")):
            self.run_main(leave)
        self.assertEqual(self.lines(), ["leave"])

    def test_leave_retried_until_ok_max_3(self):
        leave = [PY, "-c", COUNT_LEAVE, self.leave_log, "3"]
        with mock.patch.object(player, "stop_player"):
            self.run_main(leave)
        self.assertEqual(len(self.lines()), 3)

    def test_leave_gives_up_after_3(self):
        leave = [PY, "-c", COUNT_LEAVE, self.leave_log, "99"]
        with mock.patch.object(player, "stop_player"):
            self.run_main(leave)
        self.assertEqual(len(self.lines()), 3)


class WatchdogReadyTest(unittest.TestCase):
    def test_prints_ready_first(self):
        tmp = tempfile.mkdtemp(prefix="kino-wdr-")
        try:
            env = dict(os.environ, PYTHONPATH=LIB, XDG_STATE_HOME=os.path.join(tmp, "state"))
            p = subprocess.Popen([PY, "-m", "kinolib.watchdog", "[]", os.path.join(tmp, "no.sock")],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
            ready, _, _ = select.select([p.stdout], [], [], 5)
            first = p.stdout.readline().decode().strip() if ready else ""
            self.assertEqual(first, "ready")
            p.stdin.write(b"ok\n")
            p.stdin.close()
            self.assertEqual(p.wait(timeout=20), 0)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
