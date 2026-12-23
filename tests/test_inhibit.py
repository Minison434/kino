# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Idle/sleep inhibitor while video plays (inhibit.py); the watchdog releases it if kino dies."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(REPO, "lib")
sys.path.insert(0, LIB)

from kinolib import config as config_mod  # noqa: E402
from kinolib import inhibit  # noqa: E402

PY = sys.executable
SLEEP = [PY, "-c", "import time; time.sleep(1000)"]


def alive(pid):
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as f:
            for line in f:
                if line.startswith("State:"):
                    return "Z" not in line
    except OSError:
        return False
    return False


def wait_dead(pid, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return not alive(pid)


class InhibitorTest(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.logged = []
        self.patch = mock.patch.object(inhibit.klog, "write", side_effect=self.logged.append)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        for p in getattr(self, "_extra", []):
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass

    def make(self, cmds):
        return inhibit.Inhibitor(cmds, on_change=lambda kind, pid: self.events.append((kind, pid)))

    def test_acquire_release_reacquire(self):
        ih = self.make([SLEEP, SLEEP])
        ih.acquire()
        pids = [pid for kind, pid in self.events if kind == "inhibit"]
        self.assertEqual(len(pids), 2)
        self.assertTrue(all(alive(p) for p in pids))
        ih.release()
        self.assertTrue(all(wait_dead(p) for p in pids))
        self.assertEqual([k for k, _ in self.events[2:]], ["release", "release"])
        self.assertFalse(ih.held)
        ih.acquire()
        self.assertTrue(ih.held)
        ih.release()

    def test_missing_binary_only_logged(self):
        ih = self.make([["/nonexistent/kino-inhibit-xyz"], SLEEP])
        ih.acquire()  # does not raise
        self.assertTrue(any("kino-inhibit-xyz" in m for m in self.logged), self.logged)
        self.assertTrue(ih.held)
        ih.release()

    def test_early_exit_logged_once(self):
        ih = self.make([[PY, "-c", "pass"]])
        ih.acquire()
        ih.procs[0].wait(timeout=20)  # the process exits at once; under load we wait for it instead of sleeping
        ih.check()
        ih.check()
        self.assertEqual(len([m for m in self.logged if "inhibit" in m]), 1, self.logged)
        ih.release()

    def test_release_when_nothing_held_is_noop(self):
        ih = self.make([SLEEP])
        ih.release()
        self.assertEqual(self.events, [])


class SessionOrderTest(unittest.TestCase):
    """kino as a whole: the inhibitor starts before vt enter (enter waits for its pid file), gone after exit."""

    def test_inhibit_before_enter_and_gone_after_exit(self):
        tmp = tempfile.mkdtemp(prefix="kino-inhs-")
        try:
            log = os.path.join(tmp, "order.log")
            pidf = os.path.join(tmp, "inh.pid")
            inh_py = os.path.join(tmp, "inh.py")
            enter_py = os.path.join(tmp, "enter.py")
            leave_py = os.path.join(tmp, "leave.py")
            with open(inh_py, "w", encoding="utf-8") as f:
                f.write("import os, sys, time\n"
                        "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
                        "time.sleep(1000)\n")
            with open(enter_py, "w", encoding="utf-8") as f:
                f.write("import os, sys, time\n"
                        "end = time.time() + 5\n"
                        "while time.time() < end and not os.path.exists(sys.argv[1]):\n"
                        "    time.sleep(0.02)\n"
                        "ok = os.path.exists(sys.argv[1])\n"
                        "open(sys.argv[2], 'a').write(('enter-after-inhibit' if ok else 'enter-no-inhibit') + chr(10))\n")
            with open(leave_py, "w", encoding="utf-8") as f:
                f.write("import sys\nopen(sys.argv[1], 'a').write('leave' + chr(10))\n")
            conf = os.path.join(tmp, "kino.conf")
            mpv = os.path.join(REPO, "tests", "stubs", "fake_mpv.py")
            with open(conf, "w", encoding="utf-8") as f:
                f.write(f"[player]\ncmd = {PY} {mpv}\n"
                        f"[vt]\nenter = {PY} {enter_py} {pidf} {log}\nleave = {PY} {leave_py} {log}\n"
                        "[limits]\nstart_timeout = 10\nhang_timeout = 10\nresolve_timeout = 3\n"
                        "[resolve]\nservice = no\n[touch]\nenabled = no\n")
            env = dict(os.environ, KINO_CONF=conf, XDG_STATE_HOME=os.path.join(tmp, "state"),
                       XDG_RUNTIME_DIR=os.path.join(tmp, "run"), FAKE_MODE="normal-exit", FAKE_RUN_SECS="3",
                       FAKE_PID_FILE=os.path.join(tmp, "pid"), FAKE_ARGV_LOG=os.path.join(tmp, "argv"),
                       KINO_INHIBIT_GNOME=f"{PY} {inh_py} {pidf}", KINO_INHIBIT_SYSTEMD="",
                       PYTHONDONTWRITEBYTECODE="1")
            os.makedirs(env["XDG_RUNTIME_DIR"])
            r = subprocess.run([PY, os.path.join(REPO, "bin", "kino"), "http://example.invalid/film.mp4"],
                               env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(log, encoding="utf-8") as f:
                rows = f.read().split()
            self.assertEqual(rows, ["enter-after-inhibit", "leave"])
            with open(pidf, encoding="utf-8") as f:
                self.assertTrue(wait_dead(int(f.read()), 10), "the inhibitor stayed after exit")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ConfigTest(unittest.TestCase):
    def test_defaults_and_overrides(self):
        tmp = tempfile.mkdtemp(prefix="kino-inh-")
        try:
            conf = os.path.join(tmp, "kino.conf")
            with open(conf, "w", encoding="utf-8") as f:
                f.write("[inhibit]\npause_release = 42\ngnome = sleep 5\nsystemd =\n")
            cfg = config_mod.load(conf)
            self.assertEqual(cfg.inhibit_pause_release, 42)
            self.assertEqual(cfg.inhibit_gnome, ["sleep", "5"])
            self.assertIsNone(cfg.inhibit_systemd)
            cfg2 = config_mod.load(os.path.join(tmp, "none.conf"))
            self.assertEqual(cfg2.inhibit_pause_release, 600)
            self.assertEqual(cfg2.inhibit_gnome[0], "gnome-session-inhibit")
            self.assertEqual(cfg2.inhibit_systemd[0], "systemd-inhibit")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class WatchdogKillsInhibitorsTest(unittest.TestCase):
    def test_eof_kills_inhibitor_groups(self):
        tmp = tempfile.mkdtemp(prefix="kino-inhw-")
        try:
            env = dict(os.environ, PYTHONPATH=LIB, XDG_STATE_HOME=os.path.join(tmp, "state"))
            inh = subprocess.Popen(SLEEP, start_new_session=True, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            wd = subprocess.Popen([PY, "-m", "kinolib.watchdog", "[]", os.path.join(tmp, "no.sock")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
            try:
                self.assertEqual(wd.stdout.readline().strip(), b"ready")
                wd.stdin.write(f"inhibit {inh.pid}\n".encode())
                wd.stdin.flush()
                wd.stdin.close()  # kino died without ok
                wd.wait(timeout=60)
                self.assertTrue(wait_dead(inh.pid, 10), "the inhibitor outlived the watchdog")
            finally:
                for p in (wd, inh):
                    if p.poll() is None:
                        p.kill()
                        p.wait()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestDefaultCommands(unittest.TestCase):
    def test_reason_is_one_word(self):
        """Default commands are split on spaces: a two-word reason would turn into running a program."""
        from kinolib import config
        d = config.DEFAULTS["inhibit"]
        g, s = d["gnome"].split(), d["systemd"].split()
        self.assertEqual(g[g.index("--reason") + 2], "--inhibit")
        self.assertEqual([a for a in s[1:] if not a.startswith("--")], ["sleep", "infinity"])
        self.assertIn("--what=idle", s)


if __name__ == "__main__":
    unittest.main()
