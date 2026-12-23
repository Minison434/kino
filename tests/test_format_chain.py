# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""format_string chain, selection by the real yt-dlp on fixtures, media_from_info, the mpv command.

Format selection goes through yt_dlp.YoutubeDL.process_ie_result (no network) on fixtures from tests/fixtures.
Needs the yt_dlp package; without it the selection tests are skipped.
"""
import json
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))
FIX = os.path.join(REPO, "tests", "fixtures")

from kinolib import config, resolve  # noqa: E402

try:
    import yt_dlp
except ImportError:  # pragma: no cover
    yt_dlp = None


def load_fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        data = json.load(fh)
    return {k: v for k, v in data.items() if not k.startswith("_")}


def select(name, height, fps):
    """What yt-dlp picks with our chain for a fixture (info with requested_formats or a single format)."""
    ydl = yt_dlp.YoutubeDL({"format": resolve.format_string(height, fps), "quiet": True,
                            "no_warnings": True, "skip_download": True, "simulate": True})
    return ydl.process_ie_result(load_fixture(name), download=False)


def ids_of(info):
    rf = info.get("requested_formats")
    if rf:
        return sorted(f["format_id"] for f in rf)
    return [info["format_id"]]


class FormatStringTest(unittest.TestCase):
    def parts(self, h=720, f=30):
        return resolve.format_string(h, f).split("/")

    def test_six_steps_in_order(self):
        p = self.parts()
        self.assertEqual(len(p), 7)  # step 6 is two fallbacks joined with "/"
        self.assertIn("bv[vcodec^=avc1]", p[0])
        self.assertIn("ba[acodec^=mp4a]", p[0])
        self.assertIn("protocol^=http]", p[0])
        self.assertTrue(p[1].startswith("b[vcodec^=avc1]") and "protocol^=http" in p[1])
        self.assertIn("protocol^=m3u8", p[2])
        self.assertIn("ba[protocol^=m3u8]", p[2])
        self.assertTrue(p[3].startswith("b[vcodec^=avc1]"))
        self.assertIn("ext=mp4", p[4])
        self.assertIn("vcodec!^=?mp4v", p[4])

    def test_dash_excluded_everywhere_but_hls(self):
        for part in self.parts():
            if "m3u8" in part:
                continue
            self.assertIn("protocol!*=dash", part, part)

    def test_unknown_height_fps_pass(self):
        for part in self.parts()[:5]:
            self.assertIn("<=?720", part)
            self.assertIn("<=?30", part)

    def test_mp4_step_drops_avi_and_mpeg4_part2_labels(self):
        p = self.parts()[4]
        self.assertIn("ext=mp4", p)
        self.assertIn("format!~=?MPEG]", p)


@unittest.skipIf(yt_dlp is None, "yt_dlp is needed")
class SelectorTest(unittest.TestCase):
    def test_youtube_like_prefers_https_pair_not_dash(self):
        info = select("ytdlp_youtube_like.json", 720, 30)
        self.assertEqual(ids_of(info), ["136", "140"])
        for f in info["requested_formats"]:
            self.assertNotIn("dash", f["protocol"])

    def test_720p60_only_default_picks_480p30(self):
        # max_fps = 30: 720p60 is cut off, take 480p30 H.264 + AAC
        cfg = config.load("/nonexistent/kino.conf")
        info = select("ytdlp_720p60_480p30.json", cfg.max_height, 30)
        self.assertEqual(ids_of(info), ["135", "140"])
        self.assertEqual(info["requested_formats"][0]["height"], 480)

    def test_fps_cap_60_allows_60fps(self):
        info = select("ytdlp_youtube_like.json", 1080, 60)
        self.assertEqual(ids_of(info), ["140", "299"])

    def test_vimeo_like_hls_pair_has_audio(self):
        info = select("ytdlp_vimeo_hls_like.json", 720, 30)
        self.assertEqual(ids_of(info), ["hls-720p", "hls-audio-128k"])

    def test_archive_like_mp4_h264_not_avi_nor_mpeg4(self):
        info = select("ytdlp_archive_like.json", 720, 30)
        self.assertEqual(ids_of(info), ["0"])
        self.assertEqual(info["ext"], "mp4")

    def test_dash_only_fails_cleanly(self):
        with self.assertRaises((yt_dlp.utils.DownloadError, yt_dlp.utils.ExtractorError)):
            select("ytdlp_dash_only.json", 720, 30)


class MediaFromInfoTest(unittest.TestCase):
    UA = "UA-VIDEO"

    def pair(self, vh=None, ah=None):
        vh = {"User-Agent": self.UA, "Referer": "https://site.example/"} if vh is None else vh
        ah = {"User-Agent": "UA-AUDIO", "Referer": "https://cdn.example/"} if ah is None else ah
        v = {"format_id": "v", "vcodec": "avc1.64001f", "acodec": "none", "url": "https://v.example/v.m3u8",
             "protocol": "m3u8_native", "http_headers": vh}
        a = {"format_id": "a", "vcodec": "none", "acodec": "mp4a.40.2", "url": "https://a.example/a.m3u8",
             "protocol": "m3u8_native", "http_headers": ah}
        return {"id": "x", "title": "T", "requested_formats": [v, a]}

    def test_pair_video_and_audio_urls(self):
        m = resolve.media_from_info(self.pair(), referer=None, ua=None)
        self.assertEqual(m.video, "https://v.example/v.m3u8")
        self.assertEqual(m.audio, "https://a.example/a.m3u8")

    def test_pair_uses_video_headers_when_they_differ(self):
        m = resolve.media_from_info(self.pair(), referer=None, ua=None)
        self.assertEqual(m.headers, {"User-Agent": self.UA, "Referer": "https://site.example/"})

    def test_pair_reaches_player_cmd_with_audio_file_headers_cookies(self):
        m = resolve.media_from_info(self.pair(), referer=None, ua=None)
        cfg = config.load("/nonexistent/kino.conf")
        cmd = resolve.build_player_cmd(cfg, m, "/tmp/x.sock", None, "/tmp/c.txt")
        self.assertIn("--audio-file=https://a.example/a.m3u8", cmd)
        self.assertIn(f"--user-agent={self.UA}", cmd)
        self.assertIn("--referrer=https://site.example/", cmd)
        self.assertIn("--cookies-file=/tmp/c.txt", cmd)
        self.assertEqual(cmd[-1], "https://v.example/v.m3u8")

    @unittest.skipIf(yt_dlp is None, "yt_dlp is needed")
    def test_real_selector_pair_to_media(self):
        info = select("ytdlp_vimeo_hls_like.json", 720, 30)
        m = resolve.media_from_info(info)
        self.assertEqual(m.video, "https://media.fixture.example/hls-720p.mp4")
        self.assertEqual(m.audio, "https://media.fixture.example/hls-audio-128k.mp4")
        self.assertEqual(m.headers.get("Referer"), "https://site.fixture.example/")


if __name__ == "__main__":
    unittest.main()
