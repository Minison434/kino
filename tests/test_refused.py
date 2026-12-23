# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""A YouTube refusal (403): one clear message, no second resolve, no other client or session."""
import http.server
import io
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import cli, config, klog, resolve, urlcache  # noqa: E402

YT = "https://www.youtube.com/watch?v=abc"
LINK = "https://v.example/x.mp4?expire=4102444800"
INFO = {"url": LINK, "title": "T"}
MESSAGE = "YouTube refused, open it in the browser or try later"


class Base(unittest.TestCase):
    client = ""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="kino-ref-")
        self.cfg = config.load("/nonexistent/kino.conf")
        self.cfg.resolve_service = False
        self.cfg.youtube_player_client = self.client
        self.calls = []
        self.runs = []
        self.messages = []
        self.patches = [
            mock.patch.dict(os.environ, {"HOME": self.home, "LC_ALL": "C.UTF-8",
                                         "XDG_STATE_HOME": os.path.join(self.home, "state")}),
            mock.patch.object(resolve, "_user_config_paths", return_value=[]),
            mock.patch.object(cli, "notify", side_effect=self.messages.append),
            mock.patch.object(cli.state, "load", return_value=None),
            mock.patch.object(cli.waitproc, "spawn", return_value=None),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        shutil.rmtree(self.home, ignore_errors=True)

    def ytdlp(self, result=None):
        def sub(url, fmt, cfg, referer, ua, cookies, cancel, client=""):
            self.calls.append((client, referer, ua, cookies))
            if isinstance(result, Exception):
                raise result
            return dict(INFO)
        return mock.patch.object(resolve, "_subprocess_info", side_effect=sub)

    def player(self, *outcomes):
        queue = list(outcomes)

        def run(cfg, media, key, start, cookies, controller_factory=None, info=None):
            self.runs.append((media.client, start))
            code, pos, forbidden = queue.pop(0)
            if info is not None:
                info.update({"pos": pos, "dur": 3600.0, "quit": False, "forbidden": forbidden})
            return code
        return mock.patch.object(cli.session, "run_session", side_effect=run)

    def play(self, *extra):
        return cli._play(cli.build_parser().parse_args([YT] + list(extra)), self.cfg)

    def shown(self):
        return [m for m in self.messages if m != "Opening video…"]


class RefusedTest(Base):
    def test_refused_link_one_message_no_second_resolve(self):
        with self.ytdlp(), self.player(), mock.patch.object(resolve, "link_refused", return_value=True):
            self.assertEqual(self.play(), 1)
        self.assertEqual(self.shown(), [MESSAGE])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.runs, [])

    def test_refused_by_ytdlp_itself(self):
        err = resolve.ResolveError("yt-dlp: ERROR: unable to download: HTTP Error 403: Forbidden")
        with self.ytdlp(err), self.player():
            self.assertEqual(self.play(), 1)
        self.assertEqual(self.shown(), [MESSAGE])
        self.assertEqual(len(self.calls), 1)

    def test_refused_cached_link_is_dropped_without_resolving(self):
        fmt = resolve.format_string(self.cfg.max_height, self.cfg.max_fps)
        key = urlcache.make_key(YT, fmt, None)
        self.assertTrue(urlcache.put(key, resolve.Media(video=LINK)))
        with self.ytdlp(), self.player(), mock.patch.object(resolve, "link_refused", return_value=True):
            self.assertEqual(self.play(), 1)
        self.assertEqual(self.shown(), [MESSAGE])
        self.assertEqual(self.calls, [])
        self.assertIsNone(urlcache.get(key))

    def test_403_in_the_player_log_no_retry(self):
        with self.ytdlp(), self.player((7, 120.0, True)), \
                mock.patch.object(resolve, "link_refused", return_value=False):
            self.assertEqual(self.play(), 1)
        self.assertEqual(self.shown(), [MESSAGE])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.runs), 1)

    def test_break_then_link_refuses_no_retry(self):
        with self.ytdlp(), self.player((8, 120.0, False)), \
                mock.patch.object(resolve, "link_refused", side_effect=[False, True]):
            self.assertEqual(self.play(), 1)
        self.assertEqual(self.shown(), [MESSAGE])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.runs), 1)

    def test_other_error_is_not_called_a_refusal(self):
        with self.ytdlp(resolve.ResolveError("yt-dlp: Video unavailable")), self.player():
            self.assertEqual(self.play(), 1)
        self.assertEqual(self.shown(), ["yt-dlp: Video unavailable"])
        self.assertEqual(len(self.calls), 1)

    def test_bot_check_and_similar_show_our_phrase_once(self):
        for line in ("ERROR: [youtube] x: Sign in to confirm you\u2019re not a bot. Use --cookies-from-browser",
                     "ERROR: [youtube] x: Sign in to confirm your age. This video may be inappropriate",
                     "ERROR: unable to download: HTTP Error 429: Too Many Requests"):
            del self.calls[:], self.messages[:]
            with self.ytdlp(resolve.ResolveError(resolve._error_text(line))), self.player():
                self.assertEqual(self.play(), 1)
            self.assertEqual(self.shown(), [MESSAGE], line)
            self.assertEqual(len(self.calls), 1)

    def test_other_ytdlp_error_is_our_phrase_plus_its_last_line_and_logged(self):
        text = "WARNING: x\nERROR: Unsupported URL: https://a.example/p?token=1\n"
        with self.ytdlp(resolve.ResolveError(resolve._error_text(text, 1))), self.player():
            self.assertEqual(self.play(), 1)
        self.assertEqual(self.shown(), ["yt-dlp could not open the link: ERROR: Unsupported URL: "
                                        "https://a.example/p?token=1"])
        with open(klog.path(), encoding="utf-8") as f:
            log = f.read()
        self.assertIn("resolve failed: yt-dlp could not open the link: ERROR: Unsupported URL: <url>", log)

    def test_drm_is_refused_with_one_attempt(self):
        with self.ytdlp(resolve.ResolveError(resolve._error_text("ERROR: This video is DRM protected"))), \
                self.player():
            self.assertEqual(self.play(), 1)
        self.assertEqual(self.shown(), ["The site is protected (DRM), it will not play"])
        self.assertEqual(len(self.calls), 1)


class BrokenStreamTest(Base):
    """A connection drop mid-film: one retry with the same settings from the last position."""

    def run_play(self, *outcomes):
        with self.ytdlp(), self.player(*outcomes), mock.patch.object(resolve, "link_refused", return_value=False):
            return self.play()

    def test_retry_once_from_position_with_same_client(self):
        self.assertEqual(self.run_play((7, 120.0, False), (0, 3599.0, False)), 0)
        self.assertEqual([c[0] for c in self.calls], ["", ""])
        self.assertEqual(self.runs, [("", None), ("", 120.0)])

    def test_only_one_retry(self):
        self.assertEqual(self.run_play((7, 120.0, False), (7, 130.0, False)), 7)
        self.assertEqual(len(self.runs), 2)

    def test_normal_end_no_retry(self):
        self.assertEqual(self.run_play((0, 3590.0, False)), 0)
        self.assertEqual(len(self.runs), 1)

    def test_hang_no_retry(self):
        self.assertEqual(self.run_play((6, 120.0, False)), 6)
        self.assertEqual(len(self.runs), 1)


    def test_code_0_early_end_retries(self):
        self.run_play((0, 100.0, False), (0, 3599.0, False))
        self.assertEqual(len(self.runs), 2)

    def test_signal_no_retry(self):
        self.run_play((128 + 15, 120.0, False))
        self.assertEqual(len(self.runs), 1)


class PlayerClientTest(Base):
    client = "someclient"

    def test_client_is_passed_without_page_headers_or_cookies(self):
        with self.ytdlp(), self.player((0, 3590.0, False)), \
                mock.patch.object(resolve, "link_refused", return_value=False):
            self.assertEqual(self.play("--cookies", "/c.txt", "--referer", "https://p.example/", "--ua", "U"), 0)
        self.assertEqual(self.calls, [("someclient", None, None, None)])
        self.assertEqual(self.runs, [("someclient", None)])

    def test_ytdlp_config_wins(self):
        conf = os.path.join(self.home, "yt-dlp.conf")
        with open(conf, "w", encoding="utf-8") as f:
            f.write("--extractor-args youtube:player_client=web\n")
        with mock.patch.object(resolve, "_user_config_paths", return_value=[conf]):
            self.assertEqual(resolve.youtube_client(self.cfg), "")

    def test_empty_by_default_and_no_extractor_args(self):
        self.assertEqual(config.load("/nonexistent/kino.conf").youtube_player_client, "")
        with mock.patch.object(resolve.subprocess, "Popen", side_effect=FileNotFoundError) as pop:
            with self.assertRaises(resolve.ResolveError):
                resolve._subprocess_info(YT, "b", self.cfg, None, None, None, None)
        self.assertNotIn("--extractor-args", pop.call_args[0][0])


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        rng = self.headers.get("Range")
        self.server.ranges.append(rng)
        if rng == "bytes=0-":
            code, body = self.server.full_status, b""
        elif rng == "bytes=0-99":
            code, body = 206, b"x" * 100
        else:
            code, body = 200, b"x" * 100
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def log_message(self, *a):
        pass


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True


class LinkRefusedTest(unittest.TestCase):
    def setUp(self):
        self.srv = _Server(("127.0.0.1", 0), _Handler)
        self.srv.ranges = []
        self.srv.full_status = 403
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v.mp4"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def media(self, headers=None):
        return resolve.Media(video=self.url, headers=headers or {"User-Agent": "UA/1"}, client="someclient")

    def test_403_on_bytes_0_dash_is_refused(self):
        self.srv.full_status = 403
        self.assertTrue(resolve.link_refused(self.media()))
        self.assertIn("bytes=0-", self.srv.ranges)

    def test_bytes_0_99_still_206_on_same_server(self):
        # the server refuses only bytes=0-; a probe with bytes=0-99 would falsely say all is well
        self.srv.full_status = 403
        req = urllib.request.Request(self.url, headers={"Range": "bytes=0-99"})
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 206)

    def test_range_and_headers_sent(self):
        resolve.link_refused(self.media({"User-Agent": "UA/1"}))
        self.assertEqual(self.srv.ranges, ["bytes=0-"])

    def test_206_is_not_refused(self):
        self.srv.full_status = 206
        self.assertFalse(resolve.link_refused(self.media()))

    def test_500_is_not_refused(self):
        self.srv.full_status = 500
        self.assertFalse(resolve.link_refused(self.media()))

    def test_timeout_is_not_refused(self):
        # a listening socket without accept: the TCP connection exists, no reply
        lst = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        lst.bind(("127.0.0.1", 0))
        lst.listen(1)
        try:
            m = resolve.Media(video=f"http://127.0.0.1:{lst.getsockname()[1]}/v.mp4")
            self.assertFalse(resolve.link_refused(m, timeout=0.5))
        finally:
            lst.close()

    def test_no_video_is_not_refused(self):
        self.assertFalse(resolve.link_refused(resolve.Media(video="")))


class PlayerCmdTest(unittest.TestCase):
    def test_mpv_gets_ytdl_no(self):
        cfg = config.load("/nonexistent/kino.conf")
        cmd = resolve.build_player_cmd(cfg, resolve.Media(video="https://v/x.mp4"), "/s", None, None)
        self.assertIn("--ytdl=no", cmd)
        self.assertEqual(cmd[-2:], ["--", "https://v/x.mp4"])


if __name__ == "__main__":
    unittest.main()
