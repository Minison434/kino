# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Link cache (expiry, limit, mode, broken file, drop on player error) and the Cancel window."""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))
KINO = os.path.join(REPO, "bin", "kino")
MPV_STUB = os.path.join(REPO, "tests", "stubs", "fake_mpv.py")
YTDLP_STUB = os.path.join(REPO, "tests", "stubs", "fake_yt_dlp.py")
WAITUI = os.path.join(REPO, "lib", "kinolib", "waitui.py")
PY = sys.executable

from kinolib import resolve, urlcache, waitproc  # noqa: E402


class CacheUnitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-uc-")
        self.path = os.path.join(self.tmp, "urls.json")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def media(self, v="https://v.example/v?expire=2000000000", a="https://a.example/a?expire=2000000100"):
        return resolve.Media(video=v, audio=a, headers={"User-Agent": "UA"}, title="T", subs=["https://s/x.vtt"])

    def test_expiry_parsing(self):
        self.assertEqual(urlcache.expiry_of("https://h/x?expire=123&a=1"), 123)
        self.assertEqual(urlcache.expiry_of("https://h/expire/456/abc"), 456)
        self.assertIsNone(urlcache.expiry_of("https://h/x?y=1"))

    def test_no_expiry_not_stored(self):
        m = resolve.Media(video="https://h/v.mp4")
        self.assertFalse(urlcache.put("k", m, self.path, now=1000))
        self.assertFalse(os.path.exists(self.path))

    def test_put_get_until_min_expire_minus_600(self):
        now = 1_999_000_000
        self.assertTrue(urlcache.put("k", self.media(), self.path, now=now))
        got = urlcache.get("k", self.path, now=now + 10)
        self.assertEqual(got.video, "https://v.example/v?expire=2000000000")
        self.assertEqual(got.audio, "https://a.example/a?expire=2000000100")
        self.assertEqual(got.headers, {"User-Agent": "UA"})
        self.assertIsNone(urlcache.get("k", self.path, now=2_000_000_000 - 600))

    def test_expired_entry_removed(self):
        urlcache.put("k", self.media(), self.path, now=1_999_000_000)
        self.assertIsNone(urlcache.get("k", self.path, now=2_000_000_000))
        with open(self.path, encoding="utf-8") as f:
            self.assertNotIn("k", json.load(f))

    def test_mode_0600_and_limit_100(self):
        for i in range(105):
            urlcache.put(f"k{i}", self.media(), self.path, now=1_999_000_000)
        with open(self.path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(len(data), 100)
        self.assertNotIn("k0", data)
        self.assertIn("k104", data)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_corrupt_file_ignored_and_overwritten(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertIsNone(urlcache.get("k", self.path, now=1))
        self.assertTrue(urlcache.put("k", self.media(), self.path, now=1_999_000_000))
        self.assertIsNotNone(urlcache.get("k", self.path, now=1_999_000_001))

    def test_drop(self):
        urlcache.put("k", self.media(), self.path, now=1_999_000_000)
        urlcache.drop("k", self.path)
        self.assertIsNone(urlcache.get("k", self.path, now=1_999_000_001))


class CacheCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-cc-")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.run = os.path.join(self.tmp, "run")
        os.makedirs(self.run)
        self.conf = os.path.join(self.tmp, "kino.conf")
        self.yt_log = os.path.join(self.tmp, "yt.log")
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write(f"[player]\ncmd = {PY} {MPV_STUB}\n[vt]\nenter =\nleave =\n"
                    f"[limits]\nstart_timeout = 2\nhang_timeout = 30\nresolve_timeout = 20\n"
                    f"[resolve]\nyt_dlp = {PY} {YTDLP_STUB}\nservice = no\n"
                    "[touch]\nenabled = no\n[audio]\nbluetooth = no\ncard = none\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_kino(self, mpv_mode, url="https://www.example.invalid/watch?v=abc", extra=None):
        e = dict(os.environ)
        e.update({"KINO_CONF": self.conf, "HOME": self.home, "XDG_RUNTIME_DIR": self.run,
                  "XDG_STATE_HOME": os.path.join(self.tmp, "state"), "FAKE_MODE": mpv_mode,
                  "FAKE_RUN_SECS": "0.5", "FAKE_YTDLP_LOG": self.yt_log, "FAKE_YTDLP_MODE": "two",
                  "FAKE_YTDLP_EXPIRE": "2000000000", "PYTHONDONTWRITEBYTECODE": "1"})
        e.update(extra or {})
        return subprocess.run([PY, KINO, url], env=e, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=120)

    def yt_calls(self):
        try:
            with open(self.yt_log, encoding="utf-8") as f:
                return len([x for x in f if x.strip()])
        except OSError:
            return 0

    def cache_path(self):
        return os.path.join(self.home, ".cache", "kino", "urls.json")

    def test_second_play_uses_cache(self):
        r1 = self.run_kino("normal-exit")
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertTrue(os.path.exists(self.cache_path()))
        self.assertEqual(self.yt_calls(), 1)
        r2 = self.run_kino("normal-exit")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(self.yt_calls(), 1, "the second run must take the link from the cache")

    def test_player_start_failure_drops_entry(self):
        r1 = self.run_kino("normal-exit")
        self.assertEqual(r1.returncode, 0, r1.stderr)
        r2 = self.run_kino("never-start")
        self.assertEqual(r2.returncode, 5, r2.stderr)
        self.assertEqual(self.yt_calls(), 1)
        r3 = self.run_kino("normal-exit")
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertEqual(self.yt_calls(), 2, "after a start error the entry must be gone")


class WaitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-wt-")
        self.run = os.path.join(self.tmp, "run")
        os.makedirs(self.run)
        self.conf = os.path.join(self.tmp, "kino.conf")
        self.marker = os.path.join(self.tmp, "wait.marker")
        self.waitcmd = os.path.join(self.tmp, "wait.py")
        with open(self.waitcmd, "w", encoding="utf-8") as f:
            f.write("import sys,time\nopen(sys.argv[1],'a').write('x')\ntime.sleep(float(sys.argv[2]))\n"
                    "sys.exit(10)\n")
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write(f"[player]\ncmd = {PY} {MPV_STUB}\n[vt]\nenter =\nleave =\n"
                    "[limits]\nstart_timeout = 5\nresolve_timeout = 60\n"
                    f"[resolve]\nyt_dlp = {PY} {YTDLP_STUB}\nservice = no\n"
                    "[touch]\nenabled = no\n[audio]\nbluetooth = no\ncard = none\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, **kw):
        e = dict(os.environ)
        e.update({"KINO_CONF": self.conf, "XDG_RUNTIME_DIR": self.run,
                  "XDG_STATE_HOME": os.path.join(self.tmp, "state"), "HOME": self.tmp,
                  "FAKE_MODE": "normal-exit", "FAKE_RUN_SECS": "0.5", "DISPLAY": ":99",
                  "PYTHONDONTWRITEBYTECODE": "1",
                  "KINO_WAIT_CMD": f"{PY} {self.waitcmd} {self.marker} 1.0"})
        e.pop("FAKE_YTDLP_MODE", None)
        e.update(kw)
        return e

    def test_cancel_exit_10_and_resolution_killed(self):
        t = time.monotonic()
        r = subprocess.run([PY, KINO, "https://www.example.invalid/watch?v=slow"],
                           env=self.env(FAKE_YTDLP_MODE="timeout"), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=120)
        el = time.monotonic() - t
        self.assertEqual(r.returncode, 10, r.stderr)
        self.assertLess(el, 20)
        self.assertTrue(os.path.exists(self.marker))
        self.assertNotIn("Video did not start", r.stderr)
        for name in os.listdir("/proc"):
            if name.isdigit():
                try:
                    with open(f"/proc/{name}/cmdline", "rb") as f:
                        cmd = f.read()
                    with open(f"/proc/{name}/environ", "rb") as f:
                        ours = self.tmp.encode() in f.read()  # tests run in parallel: skip their stubs
                except OSError:
                    continue
                argv = cmd.split(b"\0")
                is_stub = ours and len(argv) > 1 and b"python" in argv[0] and argv[1].endswith(b"fake_yt_dlp.py")
                self.assertFalse(is_stub, "yt-dlp not killed on cancel")

    def test_direct_file_no_window(self):
        marker = os.path.join(self.tmp, "direct.marker")
        d = os.path.join(self.tmp, "v.mp4")
        open(d, "wb").close()
        r = subprocess.run([PY, KINO, d], env=self.env(KINO_WAIT_CMD=f"{PY} {self.waitcmd} {marker} 1"),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(marker))

    def test_no_display_no_window(self):
        e = self.env(KINO_WAIT_CMD=f"{PY} {self.waitcmd} {self.marker} 1")
        e.pop("DISPLAY", None)
        e.pop("WAYLAND_DISPLAY", None)
        old = dict(os.environ)
        os.environ.clear()
        os.environ.update(e)
        try:
            self.assertIsNone(waitproc.spawn("T"))
        finally:
            os.environ.clear()
            os.environ.update(old)
        self.assertFalse(os.path.exists(self.marker))

    def test_waitui_without_display_exit_3(self):
        e = dict(os.environ)
        e.pop("DISPLAY", None)
        e.pop("WAYLAND_DISPLAY", None)
        r = subprocess.run([PY, WAITUI, "--title", "x"], env=e, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 3, r.stderr)


if __name__ == "__main__":
    unittest.main()
