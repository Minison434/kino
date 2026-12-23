# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""The --audio-url option (http/https only) -> --audio-file for a direct media link."""
import argparse
import contextlib
import io
import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import cli, config, resolve  # noqa: E402

VIDEO = "https://v.example/film.mp4"
AUDIO = "https://a.example/film.m4a"


class AudioUrlOptionTest(unittest.TestCase):
    def test_parser_takes_audio_url(self):
        ns = cli.build_parser().parse_args([f"--audio-url={AUDIO}", VIDEO])
        self.assertEqual(ns.audio_url, AUDIO)
        self.assertEqual(ns.url, VIDEO)

    def test_default_is_none(self):
        ns = cli.build_parser().parse_args([VIDEO])
        self.assertIsNone(ns.audio_url)

    def test_valid_audio_url_http_only(self):
        self.assertTrue(cli.valid_audio_url(AUDIO))
        self.assertTrue(cli.valid_audio_url("http://a.example/x.m4a"))
        self.assertFalse(cli.valid_audio_url("ftp://a.example/x.m4a"))
        self.assertFalse(cli.valid_audio_url("file:///etc/passwd"))
        self.assertFalse(cli.valid_audio_url("/tmp/local.m4a"))
        self.assertFalse(cli.valid_audio_url("-x"))
        self.assertFalse(cli.valid_audio_url("https://"))

    def test_main_rejects_bad_audio_url_with_code_2(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = cli.main([f"--audio-url=ftp://a.example/x.m4a", VIDEO])
        self.assertEqual(rc, 2)
        self.assertIn("--audio-url", err.getvalue())

    def test_resolve_direct_sets_audio(self):
        cfg = config.load("/nonexistent/kino.conf")
        m = resolve.resolve(VIDEO, cfg, audio_url=AUDIO)
        self.assertEqual(m.video, VIDEO)
        self.assertEqual(m.audio, AUDIO)

    def test_resolve_direct_without_audio_url_has_no_audio(self):
        cfg = config.load("/nonexistent/kino.conf")
        m = resolve.resolve(VIDEO, cfg)
        self.assertIsNone(m.audio)

    def test_player_cmd_gets_audio_file(self):
        cfg = config.load("/nonexistent/kino.conf")
        m = resolve.resolve(VIDEO, cfg, audio_url=AUDIO)
        cmd = resolve.build_player_cmd(cfg, m, "/tmp/x.sock", None, None)
        self.assertIn(f"--audio-file={AUDIO}", cmd)

    def test_resolve_waiting_passes_audio_url(self):
        seen = {}

        def fake_resolve(url, cfg, **kw):
            seen.update(kw)
            seen["url"] = url
            return resolve.Media(video=url)

        ns = argparse.Namespace(url=VIDEO, referer=None, ua=None, cookies=None, title=None,
                                max_height=None, audio_url=AUDIO)
        cfg = config.load("/nonexistent/kino.conf")
        orig = resolve.resolve
        resolve.resolve = fake_resolve
        try:
            cli._resolve_waiting(ns, cfg)
        finally:
            resolve.resolve = orig
        self.assertEqual(seen.get("audio_url"), AUDIO)


if __name__ == "__main__":
    unittest.main()
