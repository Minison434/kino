#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""yt-dlp stub: prints JSON by FAKE_YTDLP_MODE.

Modes: two (two formats, audio first), playlist (-J of a page with several entries), single, subs (vtt only), drm, fail, timeout, badjson.
FAKE_YTDLP_LOG: file the argv JSON of every call is appended to.
"""
import json
import os
import sys
import time


def main(argv):
    log = os.environ.get("FAKE_YTDLP_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(argv) + "\n")
    mode = os.environ.get("FAKE_YTDLP_MODE", "two")
    if mode == "timeout":
        time.sleep(3600)
    if mode == "drm":
        sys.stderr.write("WARNING: something\nERROR: [site] This video is DRM protected\n")
        return 1
    if mode == "fail":
        sys.stderr.write("ERROR: first problem\nERROR: boom happened\n")
        return 1
    if mode == "badjson":
        print("not json {")
        return 0

    if mode in ("two", "subs"):
        ru = [{"ext": "vtt", "url": "https://s.example/ru.vtt"}]
        if mode == "two":
            ru.append({"ext": "srt", "url": "https://s.example/ru.srt"})
        subs = {
            "ru": ru,
            "en": [{"ext": "ass", "url": "https://s.example/en.ass"}] if mode == "two" else [],
            "de": [{"ext": "srt", "url": "https://s.example/de.srt"}] if mode == "two" else [],
        }
        info = {
            "title": "Title Two",
            "subtitles": subs,
            "automatic_captions": {"ru": [{"ext": "srt", "url": "https://auto.example/ru.srt"}]},
            "requested_formats": [
                {
                    "format_id": "140",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "url": "https://a.example/audio.m4a" + (("?expire=" + os.environ["FAKE_YTDLP_EXPIRE"]) if os.environ.get("FAKE_YTDLP_EXPIRE") else ""),
                    "http_headers": {"User-Agent": "UA-A"},
                },
                {
                    "format_id": "137",
                    "vcodec": "avc1.640028",
                    "acodec": "none",
                    "url": "https://v.example/video.mp4" + (("?expire=" + os.environ["FAKE_YTDLP_EXPIRE"]) if os.environ.get("FAKE_YTDLP_EXPIRE") else ""),
                    "http_headers": {"User-Agent": "UA-V", "Referer": "https://ref.example/"},
                },
            ],
        }
    elif mode == "playlist":
        info = {"_type": "playlist", "title": "List", "entries": [
            None,
            {"title": "First video", "url": "https://p.example/1.ogv"},
            {"title": "Second video", "url": "https://p.example/2.mp4"},
        ]}
    elif mode == "single":
        info = {
            "title": "Single",
            "url": "https://single.example/s.m3u8",
            "vcodec": "avc1.4d401f",
            "acodec": "mp4a.40.2",
            "http_headers": {"User-Agent": "UA-S", "Referer": "https://sref.example/"},
            "subtitles": {},
        }
    else:
        info = {"title": "Unknown"}
    print(json.dumps(info))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
