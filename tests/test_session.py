# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Integration tests: real bin/kino subprocesses, mpv and yt-dlp stubs, vt is a one-line python."""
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
sys.path.insert(0, os.path.join(REPO, "lib"))
KINO = os.path.join(REPO, "bin", "kino")
MPV_STUB = os.path.join(REPO, "tests", "stubs", "fake_mpv.py")
YTDLP_STUB = os.path.join(REPO, "tests", "stubs", "fake_yt_dlp.py")
PY = sys.executable
DIRECT_URL = "http://example.invalid/film.mp4"
VT_CODE = "import sys;open(sys.argv[1],'a').write(sys.argv[2]+chr(10))"
FAIL_CODE = "import sys;sys.exit(1)"


def pid_dead(pid):
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as f:
            for line in f:
                if line.startswith("State:"):
                    return "Z" in line
    except OSError:
        return True
    return False


def wait_for(cond, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.1)
    return cond()


def read_lines(path):
    try:
        with open(path, encoding="utf-8") as f:
            return [ln.strip() for ln in f if ln.strip()]
    except OSError:
        return []


def _kill_pid(pid):
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


class KinoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-test-")
        self.state_home = os.path.join(self.tmp, "state")
        self.run_dir = os.path.join(self.tmp, "run")
        os.makedirs(self.run_dir)
        self.conf = os.path.join(self.tmp, "kino.conf")
        self.vt_log = os.path.join(self.tmp, "vt.log")
        self.argv_log = os.path.join(self.tmp, "argv.log")
        self.pid_file = os.path.join(self.tmp, "player.pid")
        self.procs = []
        self.write_conf()

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
        pid = self.player_pid()
        if pid is not None and not pid_dead(pid):
            _kill_pid(pid)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_conf(self, start_timeout=2, hang_timeout=2, enter_fail=False):
        enter = PY + " -c \"" + (FAIL_CODE if enter_fail else VT_CODE) + "\" " + self.vt_log + " enter"
        leave = PY + " -c \"" + VT_CODE + "\" " + self.vt_log + " leave"
        text = (
            "[player]\n"
            f"cmd = {PY} {MPV_STUB}\n"
            "[vt]\n"
            f"enter = {enter}\n"
            f"leave = {leave}\n"
            "[limits]\n"
            f"start_timeout = {start_timeout}\n"
            f"hang_timeout = {hang_timeout}\n"
            "resolve_timeout = 3\n"
            "[resolve]\n"
            f"yt_dlp = {PY} {YTDLP_STUB}\n"
            "service = no\n"
        )
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write(text)

    def make_env(self, mode="normal-exit", run_secs=1.0, **extra):
        e = dict(os.environ)
        for k in ("FAKE_POS_BASE", "FAKE_DURATION", "FAKE_EXIT_AFTER_POLLS", "FAKE_YTDLP_MODE", "FAKE_YTDLP_LOG"):
            e.pop(k, None)
        e.update(
            {
                "KINO_CONF": self.conf,
                "XDG_STATE_HOME": self.state_home,
                "XDG_RUNTIME_DIR": self.run_dir,
                "FAKE_MODE": mode,
                "FAKE_RUN_SECS": str(run_secs),
                "FAKE_PID_FILE": self.pid_file,
                "FAKE_ARGV_LOG": self.argv_log,
                "PYTHONDONTWRITEBYTECODE": "1",
                "KINO_INHIBIT_GNOME": "",
                "KINO_INHIBIT_SYSTEMD": "",
            }
        )
        e.update({k: str(v) for k, v in extra.items()})
        return e

    def start(self, args, env):
        out_path = os.path.join(self.tmp, f"out{len(self.procs)}.log")
        out = open(out_path, "w", encoding="utf-8")
        p = subprocess.Popen(
            [PY, KINO] + args,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        out.close()
        p.out_path = out_path
        self.procs.append(p)
        return p

    def output(self, p):
        with open(p.out_path, encoding="utf-8", errors="replace") as f:
            return f.read()

    def player_pid(self):
        try:
            with open(self.pid_file, encoding="utf-8") as f:
                txt = f.read().strip()
        except OSError:
            return None
        return int(txt) if txt.isdigit() else None

    def wait_player_and_enter(self):
        ok = wait_for(lambda: self.player_pid() is not None and "enter" in read_lines(self.vt_log))
        self.assertTrue(ok, "the player did not start")
        return self.player_pid()

    def test_normal_exit_runs_vt_and_returns_0(self):
        p = self.start([DIRECT_URL], self.make_env("normal-exit", 0.5))
        self.assertEqual(p.wait(timeout=30), 0)
        self.assertEqual(read_lines(self.vt_log), ["enter", "leave"])

    def test_crash_calls_leave_and_returns_7(self):
        p = self.start([DIRECT_URL], self.make_env("crash", 0.3))
        self.assertEqual(p.wait(timeout=30), 7)
        self.assertEqual(read_lines(self.vt_log), ["enter", "leave"])

    def test_never_start_timeout_returns_5(self):
        self.write_conf(start_timeout=1)
        p = self.start([DIRECT_URL], self.make_env("never-start"))
        self.assertEqual(p.wait(timeout=30), 5)
        self.assertEqual(read_lines(self.vt_log), ["enter", "leave"])
        pid = self.player_pid()
        self.assertIsNotNone(pid)
        self.assertTrue(pid_dead(pid))

    def test_hang_timeout_returns_6(self):
        self.write_conf(hang_timeout=1)
        p = self.start([DIRECT_URL], self.make_env("hang-after-start", 1.5))
        self.assertEqual(p.wait(timeout=30), 6)
        self.assertEqual(read_lines(self.vt_log), ["enter", "leave"])
        pid = self.player_pid()
        self.assertTrue(wait_for(lambda: pid_dead(pid), 10))

    def test_sigterm_to_kino_runs_cleanup(self):
        p = self.start([DIRECT_URL], self.make_env("run-forever"))
        pid = self.wait_player_and_enter()
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(timeout=30), 128 + signal.SIGTERM)
        self.assertEqual(read_lines(self.vt_log), ["enter", "leave"])
        self.assertTrue(wait_for(lambda: pid_dead(pid), 10))

    def test_sigkill_to_kino_watchdog_cleans_up(self):
        p = self.start([DIRECT_URL], self.make_env("run-forever"))
        pid = self.wait_player_and_enter()
        os.kill(p.pid, signal.SIGKILL)
        p.wait(timeout=10)
        self.assertTrue(wait_for(lambda: read_lines(self.vt_log) == ["enter", "leave"], 15))
        self.assertTrue(wait_for(lambda: pid_dead(pid), 15))

    def test_second_instance_refused(self):
        p1 = self.start([DIRECT_URL], self.make_env("run-forever"))
        self.wait_player_and_enter()
        p2 = self.start([DIRECT_URL], self.make_env("run-forever"))
        self.assertEqual(p2.wait(timeout=20), 3)
        self.assertIn("Something is already playing", self.output(p2))
        self.assertEqual(read_lines(self.vt_log).count("enter"), 1)
        p1.send_signal(signal.SIGTERM)
        self.assertEqual(p1.wait(timeout=30), 128 + signal.SIGTERM)

    def test_position_saved_and_passed_as_start(self):
        # the position is saved by polling: the stub exits after three polls, however late they start
        env = self.make_env("normal-exit", 300, FAKE_POS_BASE=100, FAKE_DURATION=3600, FAKE_EXIT_AFTER_POLLS=3)
        p = self.start([DIRECT_URL], env)
        self.assertEqual(p.wait(timeout=30), 0)
        with open(os.path.join(self.state_home, "kino", "positions.json"), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertIn(DIRECT_URL, saved)
        self.assertGreaterEqual(saved[DIRECT_URL]["pos"], 100)

        env2 = self.make_env("normal-exit", 0.5, FAKE_POS_BASE=100, FAKE_DURATION=3600)
        p2 = self.start([DIRECT_URL], env2)
        self.assertEqual(p2.wait(timeout=30), 0)
        calls = [json.loads(x) for x in read_lines(self.argv_log)]
        self.assertEqual(len(calls), 2)
        self.assertFalse(any(a.startswith("--start=") for a in calls[0]))
        starts = [a for a in calls[1] if a.startswith("--start=")]
        self.assertEqual(len(starts), 1)
        self.assertGreaterEqual(float(starts[0].split("=", 1)[1]), 100)

    def test_vt_not_entered_when_resolve_fails(self):
        env = self.make_env("normal-exit", 1, FAKE_YTDLP_MODE="fail")
        p = self.start(["https://site.example/watch?v=1"], env)
        self.assertEqual(p.wait(timeout=30), 1)
        self.assertIn("boom happened", self.output(p))
        self.assertFalse(os.path.exists(self.vt_log))
        self.assertIsNone(self.player_pid())

    def test_vt_enter_failure_returns_4_and_leaves(self):
        self.write_conf(enter_fail=True)
        p = self.start([DIRECT_URL], self.make_env("normal-exit", 1))
        self.assertEqual(p.wait(timeout=30), 4)
        self.assertEqual(read_lines(self.vt_log), ["leave"])
        self.assertIsNone(self.player_pid())

    def test_key_option_stores_position_under_key(self):
        # the position is saved by polling: the stub exits after three polls, however late they start
        env = self.make_env("normal-exit", 300, FAKE_POS_BASE=100, FAKE_DURATION=3600, FAKE_EXIT_AFTER_POLLS=3)
        p = self.start([DIRECT_URL, "--key", "tok-1"], env)
        self.assertEqual(p.wait(timeout=30), 0)
        with open(os.path.join(self.state_home, "kino", "positions.json"), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertIn("tok-1", saved)
        self.assertNotIn(DIRECT_URL, saved)

        env2 = self.make_env("normal-exit", 0.5, FAKE_POS_BASE=100, FAKE_DURATION=3600)
        p2 = self.start([DIRECT_URL, "--key", "tok-1"], env2)
        self.assertEqual(p2.wait(timeout=30), 0)
        calls = [json.loads(x) for x in read_lines(self.argv_log)]
        starts = [a for a in calls[1] if a.startswith("--start=")]
        self.assertEqual(len(starts), 1)
        self.assertGreaterEqual(float(starts[0].split("=", 1)[1]), 100)


    def _run(self, factory, mode="normal-exit", run_secs=0.5):
        from kinolib import config as config_mod
        from kinolib import resolve
        from kinolib import session

        cfg = config_mod.load(self.conf)
        media = resolve.resolve(DIRECT_URL, cfg)
        env = self.make_env(mode, run_secs)
        with mock.patch.dict(os.environ, env, clear=False):
            return session.run_session(cfg, media, DIRECT_URL, None, None, controller_factory=factory)

    def test_controller_close_raises_leave_still_called(self):
        class RaisingClose:
            def poll(self):
                pass

            def close(self):
                raise RuntimeError("boom")

        code = self._run(lambda ipc: RaisingClose())
        self.assertEqual(code, 0)
        self.assertEqual(read_lines(self.vt_log), ["enter", "leave"])

    def test_controller_poll_raises_session_goes_on(self):
        class RaisingPoll:
            def poll(self):
                raise RuntimeError("poll boom")

            def close(self):
                pass

        code = self._run(lambda ipc: RaisingPoll())
        self.assertEqual(code, 0)
        self.assertEqual(read_lines(self.vt_log), ["enter", "leave"])

    def test_controller_factory_raises_session_continues(self):
        def bad(ipc):
            raise RuntimeError("no touch")

        code = self._run(bad)
        self.assertEqual(code, 0)
        self.assertEqual(read_lines(self.vt_log), ["enter", "leave"])


if __name__ == "__main__":
    unittest.main()
