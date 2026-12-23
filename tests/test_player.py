# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Finding the player by IPC path, refusal with an old player, stop order, log."""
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
PY = sys.executable

from kinolib import klog, player  # noqa: E402


def make_proc(root, pid, argv, state="S", starttime="555"):
    d = os.path.join(root, str(pid))
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "cmdline"), "wb") as f:
        f.write(b"\0".join(a.encode() for a in argv) + b"\0")
    rest = " ".join(["1"] * 18) + " " + starttime
    with open(os.path.join(d, "stat"), "w", encoding="utf-8") as f:
        f.write(f"{pid} (x) {state} {rest}\n")
    with open(os.path.join(d, "comm"), "w", encoding="utf-8") as f:
        f.write((argv[0].split("/")[-1][:15] if argv else "mpv") + "\n")


class ProcHelpersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-pl-")
        self.root = os.path.join(self.tmp, "proc")
        os.makedirs(self.root)
        self.rd = os.path.join(self.tmp, "run")
        os.makedirs(self.rd)
        self.old_rd = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = self.rd
        self.old_root = os.environ.get("KINO_PROC_ROOT")
        os.environ["KINO_PROC_ROOT"] = self.root

    def tearDown(self):
        for k, v in (("XDG_RUNTIME_DIR", self.old_rd), ("KINO_PROC_ROOT", self.old_root)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_find_by_exact_ipc_arg(self):
        make_proc(self.root, 10, ["/opt/iva/bin/mpv", "--input-ipc-server=/run/a.sock"])
        make_proc(self.root, 11, ["/opt/iva/bin/mpv", "--input-ipc-server=/run/a.sock.x"])
        make_proc(self.root, 12, ["sh", "--input-ipc-server=/run/a.sock", "x"])
        self.assertEqual(sorted(player.find_players("/run/a.sock", self.root)), [10, 12])

    def test_old_player_by_pid_file_starttime(self):
        make_proc(self.root, 20, ["mpv"], starttime="777")
        with open(os.path.join(self.rd, player.PID_NAME), "w") as f:
            f.write("20 777\n")
        self.assertTrue(player.old_player_alive(self.root))

    def test_old_player_zombie_counts_as_alive(self):
        make_proc(self.root, 21, ["mpv"], state="Z", starttime="888")
        with open(os.path.join(self.rd, player.PID_NAME), "w") as f:
            f.write("21 888\n")
        self.assertTrue(player.old_player_alive(self.root))

    def test_stale_pid_file_not_alive_and_removed(self):
        make_proc(self.root, 22, ["mpv"], starttime="999")
        pf = os.path.join(self.rd, player.PID_NAME)
        with open(pf, "w") as f:
            f.write("22 111\n")
        self.assertFalse(player.old_player_alive(self.root))
        self.assertFalse(os.path.exists(pf))

    def test_old_player_by_vo_drm_omap(self):
        make_proc(self.root, 30, ["/usr/bin/whatever", "--vo=drm_omap"])
        self.assertTrue(player.old_player_alive(self.root))

    def test_old_player_by_ipc_option_whatever_the_path(self):
        make_proc(self.root, 31, ["/usr/bin/mpv", "--input-ipc-server=%s/kino-mpv-31.sock" % self.rd])
        self.assertTrue(player.old_player_alive(self.root))

    def test_other_mpv_is_not_an_old_player(self):
        make_proc(self.root, 33, ["/usr/bin/mpv", "--input-ipc-server=/elsewhere/kino-mpv-33.sock"])
        make_proc(self.root, 34, ["/usr/bin/mpv", "--input-ipc-server=%s/other.sock" % self.rd])
        self.assertFalse(player.old_player_alive(self.root))

    def test_nothing_running(self):
        make_proc(self.root, 32, ["/bin/sleep", "1"])
        self.assertFalse(player.old_player_alive(self.root))

    def test_phoc_alive_from_comm(self):
        self.assertFalse(klog.phoc_alive(self.root))
        make_proc(self.root, 40, ["/usr/bin/phoc"])
        self.assertTrue(klog.phoc_alive(self.root))


def make_task(root, pid, tid, state, starttime="555"):
    d = os.path.join(root, str(pid), "task", str(tid))
    os.makedirs(d, exist_ok=True)
    rest = " ".join(["1"] * 18) + " " + starttime
    with open(os.path.join(d, "stat"), "w", encoding="utf-8") as f:
        f.write(f"{tid} (x) {state} {rest}\n")


class AliveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-al-")
        self.root = os.path.join(self.tmp, "proc")
        os.makedirs(self.root)
        self.rd = os.path.join(self.tmp, "run")
        os.makedirs(self.rd)
        self.old_rd = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = self.rd

    def tearDown(self):
        if self.old_rd is None:
            os.environ.pop("XDG_RUNTIME_DIR", None)
        else:
            os.environ["XDG_RUNTIME_DIR"] = self.old_rd
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_empty_cmdline_but_running_is_alive(self):
        make_proc(self.root, 70, [], state="R")
        self.assertEqual(player.find_players("/run/a.sock", self.root), [])
        self.assertTrue(player._pid_alive(self.root, 70))

    def test_zombie_leader_with_d_thread_is_alive(self):
        make_proc(self.root, 71, ["mpv"], state="Z")
        make_task(self.root, 71, 71, "Z")
        make_task(self.root, 71, 72, "D")
        self.assertTrue(player._pid_alive(self.root, 71))

    def test_all_threads_zombie_is_gone_even_if_not_reaped(self):
        make_proc(self.root, 73, ["mpv"], state="Z")
        make_task(self.root, 73, 73, "Z")
        make_task(self.root, 73, 74, "Z")
        self.assertFalse(player._pid_alive(self.root, 73))

    def test_zombie_without_task_dir_is_gone(self):
        make_proc(self.root, 75, ["mpv"], state="Z")
        self.assertFalse(player._pid_alive(self.root, 75))

    def test_missing_proc_dir_is_gone(self):
        self.assertFalse(player._pid_alive(self.root, 76))

    def test_reused_pid_with_other_starttime_is_gone(self):
        make_proc(self.root, 77, ["mpv"], state="R", starttime="900")
        self.assertFalse(player._pid_alive(self.root, 77, "555"))

    def _pid_file(self, pid, st):
        with open(os.path.join(self.rd, player.PID_NAME), "w") as f:
            f.write(f"{pid} {st}\n")

    def test_stop_waits_on_remembered_pid_with_empty_cmdline(self):
        make_proc(self.root, 80, [], state="R")
        self._pid_file(80, "555")

        def fake_signal(pids, sig):
            calls.append((sig, list(pids)))
            if sig == signal.SIGTERM:
                make_proc(self.root, 80, [], state="Z")
                make_task(self.root, 80, 80, "Z")

        calls = []
        with mock.patch.object(player, "send_quit"), \
                mock.patch.object(player, "_signal_pids", side_effect=fake_signal), \
                mock.patch.object(player, "_signal_pgid"):
            ok = player.stop_player("/run/a.sock", root=self.root, quit_wait=0.2, term_wait=0.5, gone_wait=0.5, use_pidfile=True)
        self.assertTrue(ok)
        self.assertEqual(calls, [(signal.SIGTERM, [80])])

    def test_stop_zombie_leader_with_d_thread_is_not_gone(self):
        make_proc(self.root, 81, [], state="Z")
        make_task(self.root, 81, 81, "Z")
        make_task(self.root, 81, 82, "D")
        self._pid_file(81, "555")
        calls = []
        with mock.patch.object(player, "send_quit"), \
                mock.patch.object(player, "_signal_pids", side_effect=lambda p, s: calls.append((s, list(p)))), \
                mock.patch.object(player, "_signal_pgid"), \
                mock.patch.object(player.klog, "write") as kw:
            ok = player.stop_player("/run/a.sock", root=self.root, quit_wait=0.1, term_wait=0.1, gone_wait=0.1, use_pidfile=True)
        self.assertFalse(ok)
        self.assertIn((signal.SIGKILL, [81]), calls)
        kw.assert_called_once()

    def test_pid_file_of_foreign_player_not_touched_without_session_flag(self):
        make_proc(self.root, 84, ["/opt/iva/bin/mpv"], state="R")
        self._pid_file(84, "555")
        with mock.patch.object(player, "send_quit"), \
                mock.patch.object(player, "_signal_pids") as sp, \
                mock.patch.object(player, "_signal_pgid") as sg:
            ok = player.stop_player(None, root=self.root, quit_wait=0.1, term_wait=0.1, gone_wait=0.1)
        self.assertTrue(ok)
        sp.assert_not_called()
        sg.assert_not_called()

    def test_stop_all_zombie_threads_no_signal(self):
        make_proc(self.root, 83, [], state="Z")
        make_task(self.root, 83, 83, "Z")
        self._pid_file(83, "555")
        with mock.patch.object(player, "send_quit"), \
                mock.patch.object(player, "_signal_pids") as sp, \
                mock.patch.object(player, "_signal_pgid") as sg:
            ok = player.stop_player("/run/a.sock", root=self.root, quit_wait=0.1, term_wait=0.1, gone_wait=0.1, use_pidfile=True)
        self.assertTrue(ok)
        sp.assert_not_called()
        sg.assert_not_called()


class SessionPlayerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-sp-")
        self.run = os.path.join(self.tmp, "run")
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.run)
        self.vt_log = os.path.join(self.tmp, "vt.log")
        self.pid_file = os.path.join(self.tmp, "mpv.pid")
        self.conf = os.path.join(self.tmp, "kino.conf")
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)
        try:
            with open(self.pid_file, encoding="utf-8") as f:
                pid = int(f.read().strip())
            os.kill(pid, signal.SIGKILL)
        except (OSError, ValueError):
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_conf(self):
        leave_code = ("import sys,os;p=open(sys.argv[1]).read().strip();"
                      "st=open('/proc/%s/stat'%p).read().split(')')[-1].split()[0] if os.path.exists('/proc/%s'%p) else 'X';"
                      "open(sys.argv[2],'a').write('leave alive=%d'%(st not in ('X','Z'))+chr(10))")
        enter = f"{PY} -c \"import sys;open(sys.argv[1],'a').write('enter'+chr(10))\" {self.vt_log}"
        leave = f"{PY} -c \"{leave_code}\" {self.pid_file} {self.vt_log}"
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write(f"[player]\ncmd = {PY} {MPV_STUB}\n[vt]\nenter = {enter}\nleave = {leave}\n"
                    "[limits]\nstart_timeout = 5\nhang_timeout = 30\n"
                    "[touch]\nenabled = no\n[audio]\nbluetooth = no\n")

    def env(self, **extra):
        e = dict(os.environ)
        e.update({"KINO_CONF": self.conf, "XDG_RUNTIME_DIR": self.run, "XDG_STATE_HOME": self.state,
                  "FAKE_MODE": "run-forever", "FAKE_PID_FILE": self.pid_file,
                  "PYTHONDONTWRITEBYTECODE": "1"})
        e.update(extra)
        return e

    def start(self, env):
        p = subprocess.Popen([PY, KINO, "https://example.invalid/film.mp4"], env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=True)
        self.procs.append(p)
        return p

    def wait_pid_file(self, timeout=15):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                with open(self.pid_file, encoding="utf-8") as f:
                    txt = f.read().strip()
                if txt:
                    return int(txt)
            except (OSError, ValueError):
                pass
            time.sleep(0.1)
        self.fail("mpv did not write the pid")

    def log_text(self):
        try:
            with open(os.path.join(self.state, "kino", "kino.log"), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    def test_sigterm_kino_stops_stubborn_player_before_vt_leave(self):
        self.write_conf()
        p = self.start(self.env(FAKE_IGNORE_QUIT="1", FAKE_IGNORE_TERM="1"))
        mpv_pid = self.wait_pid_file()
        end = time.monotonic() + 30  # under load kino waits longer for the mpv socket: SIGTERM after "start:"
        while time.monotonic() < end and "start:" not in self.log_text():
            time.sleep(0.1)
        p.send_signal(signal.SIGTERM)
        out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 128 + signal.SIGTERM, err)
        with open(self.vt_log, encoding="utf-8") as f:
            lines = f.read().split()
        self.assertEqual(lines[-2:], ["leave", "alive=0"], (lines, self.log_text(), err))
        self.assertFalse(os.path.exists(os.path.join(self.run, player.PID_NAME)))
        log = self.log_text()
        self.assertIn("start:", log)
        self.assertIn("end: code 143", log)
        self.assertRegex(log, r"vt leave: ok; phoc (alive|dead)")

    def test_old_player_refuses_exit_9_and_no_vt(self):
        self.write_conf()
        with open(os.path.join(self.run, player.PID_NAME), "w") as f:
            f.write(f"{os.getpid()} " + open(f"/proc/{os.getpid()}/stat").read().split(")")[-1].split()[19] + "\n")
        r = subprocess.run([PY, KINO, "https://example.invalid/film.mp4"], env=self.env(FAKE_MODE="normal-exit"),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 9, r.stderr)
        self.assertIn("The old player is still alive, wait or reboot the device", r.stderr)
        self.assertFalse(os.path.exists(self.vt_log))

    def test_stale_pid_file_does_not_block(self):
        self.write_conf()
        with open(os.path.join(self.run, player.PID_NAME), "w") as f:
            f.write("999999 1\n")
        r = subprocess.run([PY, KINO, "https://example.invalid/film.mp4"],
                           env=self.env(FAKE_MODE="normal-exit", FAKE_RUN_SECS="0.5"),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.vt_log, encoding="utf-8") as f:
            self.assertIn("enter", f.read())


if __name__ == "__main__":
    unittest.main()
