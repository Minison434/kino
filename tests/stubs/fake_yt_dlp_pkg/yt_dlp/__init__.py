# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Fake yt_dlp for service tests. FAKE_YT_IMPORT_SLEEP: import delay, FAKE_YT_EXTRACT_SLEEP: extraction delay.

FAKE_YT_LOG: file every call is written to as JSON (option argv and url). FAKE_YT_MODE=error: extraction error; playlist: entries (a generator with None).
FAKE_YT_INIT_LOG: file the option argv is appended to each time a YoutubeDL is created.
"""
import json
import os
import time

_t = float(os.environ.get("FAKE_YT_IMPORT_SLEEP", "0") or 0)
if _t:
    time.sleep(_t)


class DownloadError(Exception):
    pass


class _Opts:
    def __init__(self, ydl_opts):
        self.ydl_opts = ydl_opts


def parse_options(argv=None):
    argv = list(argv or [])
    opts = {"argv": argv}
    if "-f" in argv:
        opts["format"] = argv[argv.index("-f") + 1]
    for a in argv:
        if a.startswith("--cookies="):
            opts["cookiefile"] = a.split("=", 1)[1]
    return _Opts(opts)


class YoutubeDL:
    def __init__(self, opts):
        self.opts = opts
        log = os.environ.get("FAKE_YT_INIT_LOG")
        if log:
            with open(log, "a", encoding="utf-8") as f:
                f.write(json.dumps(opts.get("argv")) + "\n")

    def extract_info(self, url, download=False):
        log = os.environ.get("FAKE_YT_LOG")
        if log:
            with open(log, "a", encoding="utf-8") as f:
                f.write(json.dumps({"url": url, "argv": self.opts.get("argv")}) + "\n")
        time.sleep(float(os.environ.get("FAKE_YT_EXTRACT_SLEEP", "0") or 0))
        if os.environ.get("FAKE_YT_MODE") == "error":
            raise DownloadError("ERROR: [fake] Video unavailable")
        if os.environ.get("FAKE_YT_MODE") == "playlist":
            entries = [
                None,
                {"title": "Sound only", "url": "https://p.example/a.mp3", "vcodec": "none", "acodec": "mp3"},
                {"_type": "playlist", "entries": (e for e in [
                    {"title": "Nested video", "url": "https://p.example/n.mp4", "vcodec": "avc1", "acodec": "none"}])},
            ]
            return {"_type": "playlist", "title": "List", "entries": (e for e in entries)}
        return {
            "title": "Fake",
            "requested_formats": [
                {"format_id": "140", "vcodec": "none", "acodec": "mp4a", "url": "https://a.example/a.m4a?expire=%d" % (int(time.time()) + 7200),
                 "http_headers": {"User-Agent": "UA"}},
                {"format_id": "137", "vcodec": "avc1", "acodec": "none", "url": "https://v.example/v.mp4?expire=%d" % (int(time.time()) + 7200),
                 "http_headers": {"User-Agent": "UA"}},
            ],
            "subtitles": {},
        }

    @staticmethod
    def sanitize_info(info):
        return info
