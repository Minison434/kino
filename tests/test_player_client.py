# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""[youtube] player_client: how it reaches yt-dlp, the service, the cache and the player command."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import cli, config, resolve, resolved, urlcache  # noqa: E402

# link_refused goes to the network (the addresses here are made up)
NOT_REFUSED = mock.patch.object(resolve, "link_refused", return_value=False)

YT = "https://www.youtube.com/watch?v=abc"
VIMEO = "https://vimeo.example/v/1"
OK_INFO = {"url": "https://v.example/x.mp4", "title": "T"}
VIS_URL = "https://v.example/x.mp4?expire=4102444800"


def client_cfg():
    cfg = config.load("/nonexistent/kino.conf")
    cfg.resolve_service = False
    cfg.youtube_player_client = "someclient"
    return cfg


def setUpModule():
    NOT_REFUSED.start()


def tearDownModule():
    NOT_REFUSED.stop()


class HostTest(unittest.TestCase):
    def test_youtube_hosts(self):
        for u in ("https://youtube.com/watch?v=1", "https://www.youtube.com/watch?v=1",
                  "https://m.youtube.com/watch?v=1", "https://youtu.be/1"):
            self.assertTrue(resolve.is_youtube(u), u)

    def test_other_hosts_not_youtube(self):
        for u in (VIMEO, "https://evil.example/?x=youtube.com", "https://notyoutube.com/a"):
            self.assertFalse(resolve.is_youtube(u), u)


class ResolveOnceTest(unittest.TestCase):
    def setUp(self):
        self.cfg = client_cfg()
        self.calls = []
        self.paths = mock.patch.object(resolve, "_user_config_paths", return_value=[])
        self.paths.start()

    def tearDown(self):
        self.paths.stop()

    def fake(self, behaviour):
        def _sub(url, fmt, cfg, referer, ua, cookies, cancel, client=""):
            self.calls.append(client)
            return behaviour(client)
        return mock.patch.object(resolve, "_subprocess_info", side_effect=_sub)

    def test_youtube_gets_the_client_once(self):
        with self.fake(lambda c: dict(OK_INFO)):
            m = resolve.resolve(YT, self.cfg)
        self.assertEqual(self.calls, ["someclient"])
        self.assertEqual(m.client, "someclient")

    def test_error_has_no_second_attempt(self):
        def beh(c):
            raise resolve.ResolveError("yt-dlp: Requested format is not available")
        with self.fake(beh):
            with self.assertRaises(resolve.ResolveError):
                resolve.resolve(YT, self.cfg)
        self.assertEqual(self.calls, ["someclient"])

    def test_cancel(self):
        def beh(c):
            raise resolve.ResolveCancelled()
        with self.fake(beh):
            with self.assertRaises(resolve.ResolveCancelled):
                resolve.resolve(YT, self.cfg)
        self.assertEqual(self.calls, ["someclient"])

    def test_non_youtube_gets_no_client(self):
        with self.fake(lambda c: dict(OK_INFO)):
            m = resolve.resolve(VIMEO, self.cfg)
        self.assertEqual(self.calls, [""])
        self.assertEqual(m.client, "")


class RequestArgsTest(unittest.TestCase):
    def setUp(self):
        self.cfg = client_cfg()

    def test_subprocess_argv_has_extractor_args_before_url_separator(self):
        with mock.patch.object(resolve, "_user_config_paths", return_value=[]), \
                mock.patch.object(resolve.subprocess, "Popen", side_effect=FileNotFoundError) as pop:
            with self.assertRaises(resolve.ResolveError):
                resolve._subprocess_info(YT, "b", self.cfg, None, None, None, None, client="someclient")
        argv = pop.call_args[0][0]
        i = argv.index("--extractor-args")
        self.assertEqual(argv[i + 1], "youtube:player_client=someclient")
        self.assertLess(i, argv.index("--"))

    def test_service_request_carries_client(self):
        seen = {}

        def req(sock, obj, cfg, cancel):
            seen.update(obj)
            return {"ok": True, "info": dict(OK_INFO)}
        with mock.patch.object(resolve, "_user_config_paths", return_value=[]), \
                mock.patch.object(resolve, "_service_sock", return_value=mock.Mock()), \
                mock.patch.object(resolve, "_service_request", side_effect=req):
            m = resolve.resolve(YT, self.cfg)
        self.assertEqual(seen["client"], "someclient")
        self.assertEqual(m.client, "someclient")

    def test_warm_carries_client(self):
        seen = {}

        def req(sock, obj, cfg, cancel):
            seen.update(obj)
            return {"ok": True}
        with mock.patch.object(resolve, "_user_config_paths", return_value=[]), \
                mock.patch.object(resolve, "_service_sock", return_value=mock.Mock()), \
                mock.patch.object(resolve, "_service_request", side_effect=req):
            self.assertTrue(resolve.warm(self.cfg))
        self.assertEqual(seen.get("client"), "someclient")

    def test_resolved_opts_argv_client(self):
        with mock.patch.object(resolve, "_user_config_paths", return_value=[]):
            argv = resolved.opts_argv({"format": "b", "client": "someclient"})
            self.assertIn("youtube:player_client=someclient", argv)
            self.assertIn("--extractor-args", argv)
            plain = resolved.opts_argv({"format": "b", "client": ""})
            self.assertNotIn("--extractor-args", plain)

    def test_resolved_default_argv_client(self):
        with mock.patch.object(resolve, "_user_config_paths", return_value=[]):
            svc = resolved.Service(900)
            self.assertIn("youtube:player_client=someclient", svc._default_argv("someclient"))
            self.assertNotIn("--extractor-args", svc._default_argv(""))


class UrlCacheClientTest(unittest.TestCase):
    def test_client_kept_in_cache(self):
        tmp = tempfile.mkdtemp(prefix="kino-vc-")
        try:
            path = os.path.join(tmp, "urls.json")
            url = "https://v.example/x.mp4?expire=4102444800"
            m = resolve.Media(video=url, client="someclient")
            self.assertTrue(urlcache.put("k", m, path, now=0))
            got = urlcache.get("k", path, now=1)
            self.assertEqual(got.client, "someclient")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class CookiesCmdTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load("/nonexistent/kino.conf")

    def test_someclient_media_has_no_cookies_args(self):
        m = resolve.Media(video="https://v.example/x.mp4", client="someclient")
        cmd = resolve.build_player_cmd(self.cfg, m, "/tmp/ipc", None, "/c.txt")
        self.assertFalse(any("cookies" in a for a in cmd), cmd)

    def test_plain_media_gets_cookies_args(self):
        m = resolve.Media(video="https://v.example/x.mp4", client="")
        cmd = resolve.build_player_cmd(self.cfg, m, "/tmp/ipc", None, "/c.txt")
        self.assertIn("--cookies-file=/c.txt", cmd)


class CacheKeyTest(unittest.TestCase):
    """cli._play: with a player_client the link is cached without cookies and reused with another cookie file."""

    def setUp(self):
        self.cfg = client_cfg()
        self.home = tempfile.mkdtemp(prefix="kino-home-")
        self.resolves = []

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def run_once(self, cookies):
        args = cli.build_parser().parse_args([YT, "--cookies", cookies])

        def fake_resolve(url, cfg, **kw):
            self.resolves.append(kw.get("cookies"))
            return resolve.Media(video=VIS_URL, client="someclient")

        def fake_run(cfg, media, key, start, cookies_, controller_factory=None, info=None):
            return 0

        patches = [
            mock.patch.dict(os.environ, {"HOME": self.home}),
            mock.patch.object(cli.resolve, "resolve", side_effect=fake_resolve),
            mock.patch.object(cli.session, "run_session", side_effect=fake_run),
            mock.patch.object(cli, "notify"),
            mock.patch.object(cli.state, "load", return_value=None),
        ]
        for p in patches:
            p.start()
        try:
            return cli._play(args, self.cfg)
        finally:
            for p in patches:
                p.stop()

    def test_second_run_with_other_cookies_uses_cache(self):
        self.assertEqual(self.run_once("/c.txt"), 0)
        self.assertEqual(len(self.resolves), 1)
        self.assertEqual(self.run_once("/other.txt"), 0)
        self.assertEqual(len(self.resolves), 1)

    def test_cached_link_of_another_setting_is_not_used(self):
        self.assertEqual(self.run_once("/c.txt"), 0)
        self.cfg.youtube_player_client = ""
        self.assertEqual(self.run_once("/c.txt"), 0)
        self.assertEqual(len(self.resolves), 2)


if __name__ == "__main__":
    unittest.main()
