# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""resolve tests: direct links, parsing yt-dlp JSON (through a stub), errors, the mpv command."""
import http.server
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import config, klog, resolve  # noqa: E402

YTDLP_STUB = os.path.join(REPO, "tests", "stubs", "fake_yt_dlp.py")
PY = sys.executable
PAGE = "https://site.example/watch?v=1"


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-resolve-")
        self.log = os.path.join(self.tmp, "ytdlp.log")
        self.conf = os.path.join(self.tmp, "kino.conf")
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write(
                "[player]\n"
                "cmd = /bin/true\n"
                "[resolve]\n"
                f"yt_dlp = {PY} {YTDLP_STUB}\nservice = no\n"
                "[limits]\n"
                "resolve_timeout = 2\n"
            )
        self.cfg = config.load(self.conf)
        self._saved = {k: os.environ.get(k) for k in ("FAKE_YTDLP_MODE", "FAKE_YTDLP_LOG")}
        os.environ["FAKE_YTDLP_LOG"] = self.log
        os.environ.pop("FAKE_YTDLP_MODE", None)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def mode(self, m):
        os.environ["FAKE_YTDLP_MODE"] = m

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    def test_is_direct(self):
        local = os.path.join(self.tmp, "a.bin")
        open(local, "w").close()
        self.assertTrue(resolve.is_direct(local))
        self.assertTrue(resolve.is_direct("https://x.example/a/B.MP4?token=1"))
        self.assertTrue(resolve.is_direct("https://x.example/live.m3u8"))
        self.assertFalse(resolve.is_direct("https://x.example/watch?v=abc.mp4"))
        self.assertFalse(resolve.is_direct("https://x.example/watch"))

    def test_direct_skips_ytdlp(self):
        m = resolve.resolve("https://x.example/a.mp4", self.cfg, referer="https://r.example/", ua="UA-X", title="T")
        self.assertEqual(m.video, "https://x.example/a.mp4")
        self.assertIsNone(m.audio)
        self.assertEqual(m.headers, {"User-Agent": "UA-X", "Referer": "https://r.example/"})
        self.assertEqual(m.title, "T")
        self.assertEqual(m.subs, [])
        self.assertEqual(self.calls(), [])

    def test_two_formats(self):
        self.mode("two")
        m = resolve.resolve(PAGE, self.cfg)
        self.assertEqual(m.video, "https://v.example/video.mp4")
        self.assertEqual(m.audio, "https://a.example/audio.m4a")
        self.assertEqual(m.headers, {"User-Agent": "UA-V", "Referer": "https://ref.example/"})
        self.assertEqual(m.title, "Title Two")
        self.assertEqual(m.subs, ["https://s.example/ru.srt", "https://s.example/en.ass"])
        self.assertNotIn("https://auto.example/ru.srt", m.subs)
        argv = self.calls()[0]
        self.assertIn("-J", argv)
        self.assertIn("--no-playlist", argv)
        self.assertIn("--playlist-items", argv)
        fmt = argv[argv.index("-f") + 1]
        self.assertIn("height<=?720", fmt)
        self.assertEqual(argv[-2:], ["--", PAGE])

    def test_explicit_ua_wins(self):
        self.mode("two")
        m = resolve.resolve(PAGE, self.cfg, ua="UA-EXPLICIT")
        self.assertEqual(m.headers["User-Agent"], "UA-EXPLICIT")
        argv = self.calls()[0]
        self.assertEqual(argv[argv.index("--user-agent") + 1], "UA-EXPLICIT")

    def test_cookies_and_referer_passed_to_ytdlp(self):
        self.mode("two")
        resolve.resolve(PAGE, self.cfg, referer="https://r.example/", cookies="/tmp/c.txt")
        argv = self.calls()[0]
        self.assertEqual(argv[argv.index("--cookies") + 1], "/tmp/c.txt")
        self.assertEqual(argv[argv.index("--referer") + 1], "https://r.example/")

    def test_single_format(self):
        self.mode("single")
        m = resolve.resolve(PAGE, self.cfg)
        self.assertEqual(m.video, "https://single.example/s.m3u8")
        self.assertIsNone(m.audio)
        self.assertEqual(m.headers, {"User-Agent": "UA-S", "Referer": "https://sref.example/"})
        self.assertEqual(m.title, "Single")
        self.assertEqual(m.subs, [])

    def test_only_vtt_subs_dropped(self):
        self.mode("subs")
        m = resolve.resolve(PAGE, self.cfg)
        self.assertEqual(m.subs, [])

    def test_drm_message(self):
        self.mode("drm")
        with self.assertRaises(resolve.ResolveError) as cm:
            resolve.resolve(PAGE, self.cfg)
        self.assertEqual(str(cm.exception), "The site is protected (DRM), it will not play")

    def test_timeout_message(self):
        self.mode("timeout")
        with self.assertRaisesRegex(resolve.ResolveError, "timed out"):
            resolve.resolve(PAGE, self.cfg)

    def test_bad_json_message(self):
        self.mode("badjson")
        with self.assertRaisesRegex(resolve.ResolveError, "JSON"):
            resolve.resolve(PAGE, self.cfg)

    def test_nonzero_exit_last_stderr_line(self):
        self.mode("fail")
        with self.assertRaisesRegex(resolve.ResolveError, "boom happened"):
            resolve.resolve(PAGE, self.cfg)

    def test_build_player_cmd(self):
        m = resolve.Media(
            video="https://v/x.mp4",
            audio="https://a/x.m4a",
            headers={"User-Agent": "U", "Referer": "R"},
            title="T",
            subs=["https://s/1.srt"],
        )
        cmd = resolve.build_player_cmd(self.cfg, m, "/run/ipc.sock", 12.5, "/c.txt")
        n = len(self.cfg.player_cmd)
        self.assertEqual(cmd[:n], self.cfg.player_cmd)
        rest = cmd[n:]
        self.assertIn("--input-ipc-server=/run/ipc.sock", rest)
        self.assertIn("--force-media-title=T", rest)
        self.assertIn("--start=12.5", rest)
        self.assertIn("--user-agent=U", rest)
        self.assertIn("--referrer=R", rest)
        self.assertIn("--cookies", rest)
        self.assertIn("--cookies-file=/c.txt", rest)
        self.assertIn("--audio-file=https://a/x.m4a", rest)
        self.assertIn("--sub-file=https://s/1.srt", rest)
        self.assertEqual(rest[-2:], ["--", "https://v/x.mp4"])

    def test_build_player_cmd_no_start_at_zero(self):
        m = resolve.Media(video="https://v/x.mp4")
        cmd = resolve.build_player_cmd(self.cfg, m, "/run/ipc.sock", 0, None)
        self.assertFalse(any(a.startswith("--start=") for a in cmd))
        self.assertFalse(any(a.startswith("--cookies") for a in cmd))


    def test_playlist_through_the_command(self):
        self.mode("playlist")
        m = resolve.resolve(PAGE, self.cfg)
        self.assertEqual(m.video, "https://p.example/1.ogv")
        self.assertEqual(m.title, "First video")
        with open(klog.path(), encoding="utf-8") as f:
            self.assertIn("playlist: took entry 2 of 3", f.read())

    def test_playlist_choice(self):
        video = {"url": "https://p.example/v.mp4"}
        sound = {"url": "https://p.example/a.mp3", "vcodec": "none"}
        pair = {"requested_formats": [{"url": "https://p.example/pv", "vcodec": "avc1"},
                                      {"url": "https://p.example/pa", "vcodec": "none"}]}
        nested = {"entries": [sound, video]}
        m = resolve.media_from_info({"entries": (e for e in [None, sound, nested])})
        self.assertEqual(m.video, "https://p.example/v.mp4")
        m = resolve.media_from_info({"entries": [{"title": "no link"}, pair, video]})
        self.assertEqual((m.video, m.audio), ("https://p.example/pv", "https://p.example/pa"))

    def test_playlist_without_video(self):
        too_deep = {"entries": [{"entries": [{"entries": [{"url": "https://p.example/v.mp4"}]}]}]}
        for info in ({"entries": []}, {"entries": None}, {"entries": [None]}, too_deep):
            with self.assertRaises(resolve.ResolveError) as cm:
                resolve.media_from_info(info)
            self.assertEqual(str(cm.exception), "yt-dlp: no video link")

    def test_custom_yt_dlp_does_not_use_the_service(self):
        self.cfg.resolve_service = True
        self.mode("single")
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.tmp}), \
                mock.patch.object(resolve, "_connect") as connect, \
                mock.patch.object(resolve, "_start_service") as start:
            m = resolve.resolve(PAGE, self.cfg)
            self.assertFalse(resolve.warm(self.cfg))
        connect.assert_not_called()
        start.assert_not_called()
        self.assertEqual(m.video, "https://single.example/s.m3u8")
        self.assertEqual(len(self.calls()), 1)


class _Handler(http.server.BaseHTTPRequestHandler):
    """The path tells the reply: /page* is HTML, /nohead* refuses HEAD, /slow* answers late."""

    def _reply(self):
        self.server.seen.append((self.command, self.path, self.headers.get("Range")))
        if self.path.startswith("/slow"):
            time.sleep(1.0)
        if self.path.startswith("/nohead") and self.command == "HEAD":
            self.send_response(int(self.path.split("-")[1].split(".")[0]))
            self.end_headers()
            return
        self.send_response(404 if self.path.startswith("/missing") else 200)
        html = self.path.startswith(("/page", "/nohead", "/slow", "/missing"))
        ctype = "application/xhtml+xml" if self.path.startswith("/pagex") else "text/html; charset=utf-8"
        self.send_header("Content-Type", ctype if html else "video/webm")
        self.end_headers()

    do_HEAD = do_GET = _reply

    def log_message(self, *args):
        pass


class PageProbeTest(unittest.TestCase):
    setUp_base = ResolveTest.setUp
    tearDown_base = ResolveTest.tearDown
    calls = ResolveTest.calls

    def setUp(self):
        self.setUp_base()
        os.environ["FAKE_YTDLP_MODE"] = "single"
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.srv.seen = []
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tearDown_base()

    def video(self, path, **kw):
        return resolve.resolve(self.base + path, self.cfg, **kw).video

    def test_web_page_named_like_a_file_goes_to_ytdlp(self):
        for path in ("/page/File:Name.webm", "/pagex.mp4"):
            self.assertEqual(self.video(path), "https://single.example/s.m3u8", path)
        self.assertEqual([x[0] for x in self.srv.seen], ["HEAD", "HEAD"])
        self.assertEqual(len(self.calls()), 2)

    def test_head_refused_then_one_byte_get(self):
        for code in (405, 501):
            del self.srv.seen[:]
            self.assertEqual(self.video(f"/nohead-{code}.mp4"), "https://single.example/s.m3u8")
            self.assertEqual([(x[0], x[2]) for x in self.srv.seen], [("HEAD", None), ("GET", "bytes=0-0")])

    def test_media_and_errors_stay_direct(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            closed = f"http://127.0.0.1:{s.getsockname()[1]}/a.mp4"
        for path in ("/film.webm", "/missing.mp4", "/nohead-403.mp4"):
            self.assertEqual(self.video(path), self.base + path)
        self.assertEqual(resolve.resolve(closed, self.cfg).video, closed)
        with mock.patch.object(resolve, "PROBE_TIMEOUT", 0.3):
            self.assertEqual(self.video("/slow.mp4"), self.base + "/slow.mp4")
        self.assertEqual(self.calls(), [])

    def test_link_from_the_extension_is_not_probed(self):
        for kw in ({"referer": "https://r.example/"}, {"ua": "UA-X"}):
            self.assertEqual(self.video("/page.mp4", **kw), self.base + "/page.mp4")
        self.assertEqual(self.srv.seen, [])


if __name__ == "__main__":
    unittest.main()
