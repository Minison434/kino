# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Resolving service (socket 0600, ping during extraction, client disconnect, warm, yt-dlp config,
idle exit) and the resolve.py client (service or fallback to yt-dlp)."""
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(REPO, "lib")
FAKE_PKG = os.path.join(REPO, "tests", "stubs", "fake_yt_dlp_pkg")
YTDLP_STUB = os.path.join(REPO, "tests", "stubs", "fake_yt_dlp.py")
PY = sys.executable
sys.path.insert(0, LIB)

from kinolib import config, resolve, resolved  # noqa: E402


def kill_services(rd):
    """Kill service processes started with our XDG_RUNTIME_DIR (by /proc)."""
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/cmdline", "rb") as f:
                cmd = f.read()
            if b"kinolib.resolved" not in cmd:
                continue
            with open(f"/proc/{name}/environ", "rb") as f:
                env = f.read().split(b"\0")
            if (b"XDG_RUNTIME_DIR=" + rd.encode()) in env:
                os.kill(int(name), 9)
        except OSError:
            continue


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-rs-")
        self.rd = os.path.join(self.tmp, "run")
        os.makedirs(self.rd)
        self.sock = os.path.join(self.rd, "kino-resolve.sock")
        self.log = os.path.join(self.tmp, "yt.log")
        self.home_conf = os.path.join(self.tmp, "xdg", "yt-dlp")
        os.makedirs(self.home_conf)
        with open(os.path.join(self.home_conf, "config"), "w", encoding="utf-8") as f:
            f.write("# comment\n--js-runtimes quickjs\n")
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)
        kill_services(self.rd)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, **kw):
        e = dict(os.environ)
        e.update({"XDG_RUNTIME_DIR": self.rd, "XDG_CONFIG_HOME": os.path.join(self.tmp, "xdg"),
                  "PYTHONPATH": LIB + os.pathsep + FAKE_PKG, "FAKE_YT_LOG": self.log,
                  "KINO_RESOLVE_IDLE": "600", "PYTHONDONTWRITEBYTECODE": "1"})
        for k in ("FAKE_YT_MODE", "FAKE_YT_EXTRACT_SLEEP", "FAKE_YT_IMPORT_SLEEP"):
            e.pop(k, None)
        e.update({k: str(v) for k, v in kw.items()})
        return e

    def start(self, **kw):
        p = subprocess.Popen([PY, "-m", "kinolib.resolved"], env=self.env(**kw), cwd=LIB,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=True)
        self.procs.append(p)
        for _ in range(100):
            if os.path.exists(self.sock) and resolved._alive(self.sock):
                return p
            time.sleep(0.1)
        self.fail("the service did not start: " + p.stderr.read().decode("utf-8", "replace"))

    def ask(self, obj, timeout=30):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(self.sock)
        s.sendall(json.dumps(obj).encode() + b"\n")
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        s.close()
        return json.loads(buf.split(b"\n")[0])

    def yt_log(self):
        try:
            with open(self.log, encoding="utf-8") as f:
                return [json.loads(x) for x in f if x.strip()]
        except OSError:
            return []

    REQ = {"cmd": "resolve", "url": "https://x.example/v", "format": "bv*[height<=720]", "cookies": "",
           "referer": "", "ua": ""}

    def test_socket_mode_0600_and_resolve_info(self):
        self.start()
        self.assertEqual(stat.S_IMODE(os.stat(self.sock).st_mode), 0o600)
        r = self.ask(self.REQ)
        self.assertTrue(r["ok"])
        self.assertTrue(r["info"]["requested_formats"][1]["url"].startswith("https://v.example/v.mp4"))
        self.assertNotIn("subtitles_extra", r["info"])

    def test_user_config_is_honoured(self):
        self.start()
        self.ask(self.REQ)
        argv = self.yt_log()[-1]["argv"]
        self.assertIn("--js-runtimes", argv)
        self.assertEqual(argv[argv.index("--js-runtimes") + 1], "quickjs")
        self.assertEqual(argv[argv.index("-f") + 1], "bv*[height<=720]")

    def test_warm_creates_ydl_and_requests_nothing(self):
        init = os.path.join(self.tmp, "init.log")
        self.start(FAKE_YT_INIT_LOG=init)
        self.assertEqual(self.ask({"cmd": "warm"}), {"ok": True})
        for _ in range(200):
            if os.path.exists(init):
                break
            time.sleep(0.1)
        self.assertTrue(os.path.exists(init), "warm must create the YoutubeDL")
        time.sleep(0.5)
        self.assertEqual(self.yt_log(), [], "warm must not extract anything")

    def test_extraction_error_is_normal_reply(self):
        self.start(FAKE_YT_MODE="error")
        r = self.ask(self.REQ)
        self.assertFalse(r["ok"])
        self.assertIn("Video unavailable", r["error"])

    def test_ping_answered_during_slow_extraction(self):
        self.start(FAKE_YT_EXTRACT_SLEEP="3")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.sock)
        s.sendall(json.dumps(self.REQ).encode() + b"\n")
        time.sleep(0.5)
        t = time.monotonic()
        self.assertEqual(self.ask({"cmd": "ping"}, timeout=2), {"ok": True})
        self.assertLess(time.monotonic() - t, 2)
        s.close()

    def test_client_disconnect_does_not_crash(self):
        p = self.start(FAKE_YT_EXTRACT_SLEEP="1")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.sock)
        s.sendall(json.dumps(self.REQ).encode() + b"\n")
        s.close()
        time.sleep(2)
        self.assertIsNone(p.poll())
        self.assertEqual(self.ask({"cmd": "ping"}), {"ok": True})

    def test_idle_exit_and_socket_removed(self):
        p = self.start(KINO_RESOLVE_IDLE="2")
        self.assertEqual(p.wait(timeout=15), 0)
        self.assertFalse(os.path.exists(self.sock))

    def test_fresh_yt_dlp_import_failure_exit_1(self):
        e = self.env()
        blocked = os.path.join(self.tmp, "blocked", "yt_dlp")  # hides a yt_dlp installed in the system
        os.makedirs(blocked)
        with open(os.path.join(blocked, "__init__.py"), "w", encoding="utf-8") as f:
            f.write("raise ImportError('blocked by the test')\n")
        e["PYTHONPATH"] = os.path.dirname(blocked) + os.pathsep + LIB
        r = subprocess.run([PY, "-m", "kinolib.resolved"], env=e, cwd=LIB, capture_output=True, text=True,
                           timeout=30)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no yt_dlp", r.stderr)


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-rc-")
        self.rd = os.path.join(self.tmp, "run")
        os.makedirs(self.rd)
        self.log = os.path.join(self.tmp, "yt.log")
        self.saved = {k: os.environ.get(k) for k in ("XDG_RUNTIME_DIR", "PYTHONPATH", "FAKE_YT_LOG",
                                                    "KINO_NO_SYSTEMD", "XDG_CONFIG_HOME", "KINO_RESOLVE_IDLE")}
        os.environ.update({"XDG_RUNTIME_DIR": self.rd, "PYTHONPATH": LIB + os.pathsep + FAKE_PKG,
                           "FAKE_YT_LOG": self.log, "KINO_NO_SYSTEMD": "1",
                           "XDG_CONFIG_HOME": os.path.join(self.tmp, "xdg"), "KINO_RESOLVE_IDLE": "600"})
        for k in ("FAKE_YT_MODE", "FAKE_YT_EXTRACT_SLEEP", "FAKE_YT_IMPORT_SLEEP"):
            os.environ.pop(k, None)
        self.cfg = config.load("/nonexistent")
        self.cfg.resolve_service = True

    def tearDown(self):
        kill_services(self.rd)
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_client_uses_service_and_starts_it(self):
        m = resolve.resolve("https://x.example/watch?v=1", self.cfg, title="T")
        self.assertTrue(m.video.startswith("https://v.example/v.mp4"))
        self.assertTrue(m.audio.startswith("https://a.example/a.m4a"))
        self.assertEqual(m.title, "T")
        self.assertTrue(os.path.exists(os.path.join(self.rd, "kino-resolve.sock")))
        with open(self.log, encoding="utf-8") as f:
            self.assertEqual(len([x for x in f if x.strip()]), 1)

    def test_playlist_through_the_service(self):
        os.environ["FAKE_YT_MODE"] = "playlist"
        try:
            m = resolve.resolve("https://x.example/details/list", self.cfg)
        finally:
            os.environ.pop("FAKE_YT_MODE", None)
        self.assertEqual(m.video, "https://p.example/n.mp4")
        self.assertEqual(m.title, "Nested video")
        self.assertTrue(m.no_audio)

    def test_custom_command_is_run_instead_of_a_running_service(self):
        resolve.resolve("https://x.example/watch?v=8", self.cfg)  # the service is up now
        self.cfg.yt_dlp = [PY, YTDLP_STUB]
        with mock.patch.dict(os.environ, {"FAKE_YTDLP_MODE": "two"}):
            m = resolve.resolve("https://x.example/watch?v=9", self.cfg)
        self.assertEqual(m.video, "https://v.example/video.mp4")
        with open(self.log, encoding="utf-8") as f:
            self.assertEqual(len([x for x in f if x.strip()]), 1)

    def test_fallback_to_subprocess_when_service_unreachable(self):
        # the command keeps its default value (otherwise the service is not tried): a stub named yt-dlp in PATH
        stub = os.path.join(self.tmp, "yt-dlp")
        with open(stub, "w", encoding="utf-8") as f:
            f.write(f'#!/bin/sh\nexec "{PY}" "{YTDLP_STUB}" "$@"\n')
        os.chmod(stub, 0o755)
        path = self.tmp + os.pathsep + os.environ.get("PATH", "")
        old_wait, old_start = resolve.SERVICE_WAIT, resolve._start_service
        resolve.SERVICE_WAIT = 0.5
        resolve._start_service = lambda: None
        try:
            os.environ["FAKE_YTDLP_MODE"] = "two"
            with mock.patch.dict(os.environ, {"PATH": path}):
                m = resolve.resolve("https://x.example/watch?v=2", self.cfg)
        finally:
            resolve.SERVICE_WAIT, resolve._start_service = old_wait, old_start
            os.environ.pop("FAKE_YTDLP_MODE", None)
        self.assertEqual(m.video, "https://v.example/video.mp4")

    def test_service_error_is_normal_error_not_fallback(self):
        os.environ["FAKE_YT_MODE"] = "error"
        try:
            with self.assertRaises(resolve.ResolveError) as cm:
                resolve.resolve("https://x.example/watch?v=3", self.cfg)
        finally:
            os.environ.pop("FAKE_YT_MODE", None)
        self.assertIn("Video unavailable", str(cm.exception))

    def test_cancel_closes_request(self):
        import threading
        os.environ["FAKE_YT_EXTRACT_SLEEP"] = "5"
        try:
            ev = threading.Event()
            threading.Timer(1.0, ev.set).start()
            t = time.monotonic()
            with self.assertRaises(resolve.ResolveCancelled):
                resolve.resolve("https://x.example/watch?v=4", self.cfg, cancel=ev)
            self.assertLess(time.monotonic() - t, 4)
        finally:
            os.environ.pop("FAKE_YT_EXTRACT_SLEEP", None)

    def test_warm_returns_true(self):
        self.assertTrue(resolve.warm(self.cfg))


if __name__ == "__main__":
    unittest.main()
