# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""kino-host: the native messaging protocol on a real subprocess, a stub instead of kino."""
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = os.path.join(REPO, "host", "kino-host")

STUB_SH = """#!/bin/sh
{ printf '%s\\n' "$@"; echo '---'; } >> "$KINO_STUB_LOG"
"""


class Host:
    def __init__(self, tmp):
        self.tmp = tmp
        self.stub = os.path.join(tmp, "kino-stub")
        self.log = os.path.join(tmp, "stub.log")
        self.rt = os.path.join(tmp, "rt")
        os.makedirs(self.rt)
        conf = os.path.join(tmp, "kino.conf")
        open(conf, "w", encoding="utf-8").close()
        with open(self.stub, "w", encoding="utf-8") as f:
            f.write(STUB_SH)
        os.chmod(self.stub, stat.S_IRWXU)
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "KINO_BIN": self.stub,
            "KINO_NO_SYSTEMD": "1",
            "KINO_STUB_LOG": self.log,
            "KINO_CONF": conf,
            "XDG_RUNTIME_DIR": self.rt,
        }
        self.p = subprocess.Popen([sys.executable, HOST], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)

    def send_raw(self, data):
        self.p.stdin.write(data)
        self.p.stdin.flush()

    def send(self, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_raw(struct.pack("=I", len(data)) + data)

    def reply(self):
        hdr = self.p.stdout.read(4)
        self.assertLen(hdr)
        (n,) = struct.unpack("=I", hdr)
        body = self.p.stdout.read(n)
        self.assertLen(body, n)
        return json.loads(body.decode("utf-8"))

    @staticmethod
    def assertLen(data, n=4):  # noqa: N802
        if len(data) != n:
            raise AssertionError(f"short frame: {len(data)} of {n}")

    def call(self, obj):
        self.send(obj)
        return self.reply()

    def stub_calls(self, count, timeout=10.0):
        """Wait for count runs of the stub; return the list of argv."""
        end = time.time() + timeout
        while time.time() < end:
            if os.path.exists(self.log):
                with open(self.log, encoding="utf-8") as f:
                    blocks = f.read().split("---\n")[:-1]
                if len(blocks) >= count:
                    return [b.splitlines() for b in blocks]
            time.sleep(0.05)
        raise AssertionError("the kino stub did not start")

    def close(self):
        try:
            self.p.stdin.close()
        except OSError:
            pass
        self.p.wait(timeout=10)
        self.p.stdout.close()
        self.p.stderr.close()


class HostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-host-")
        self.h = Host(self.tmp)

    def tearDown(self):
        self.h.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ping(self):
        self.assertEqual(self.h.call({"cmd": "ping"}), {"ok": True})

    def test_unknown_command_and_non_object(self):
        self.assertFalse(self.h.call({"cmd": "nope"})["ok"])
        self.assertFalse(self.h.call([1, 2])["ok"])

    def test_bad_json_then_still_alive(self):
        self.h.send_raw(struct.pack("=I", 3) + b"{x}")
        r = self.h.reply()
        self.assertFalse(r["ok"])
        self.assertEqual(self.h.call({"cmd": "ping"}), {"ok": True})

    def test_play_argv_and_options(self):
        r = self.h.call({"cmd": "play", "url": "https://ex.com/a.m3u8", "referer": "https://ex.com/",
                         "ua": "UA/1.0", "title": "Film\n\tx", "key": "https://ex.com/page",
                         "max_height": 720})
        self.assertEqual(r, {"ok": True})
        (argv,) = self.h.stub_calls(1)
        self.assertEqual(argv, ["--referer=https://ex.com/", "--ua=UA/1.0", "--title=Film  x",
                                "--key=https://ex.com/page", "--max-height=720",
                                "--", "https://ex.com/a.m3u8"])

    def test_play_minimal_and_bad_max_height_ignored(self):
        self.assertEqual(self.h.call({"cmd": "play", "url": "http://ex.com/v.mp4", "max_height": 999}),
                         {"ok": True})
        (argv,) = self.h.stub_calls(1)
        self.assertEqual(argv, ["--", "http://ex.com/v.mp4"])

    def test_cookie_file_format_and_mode(self):
        cookies = [
            {"domain": ".ex.com", "hostOnly": False, "path": "/", "secure": True,
             "expirationDate": 1893456000.5, "httpOnly": True, "name": "sid", "value": "abc"},
            {"domain": "ex.com", "hostOnly": True, "path": "/p", "secure": False,
             "httpOnly": False, "name": "s", "value": "v"},
            {"domain": "ex.com", "hostOnly": True, "path": "/", "secure": False,
             "httpOnly": False, "name": "bad\tname", "value": "v"},
            {"domain": "ex.com", "hostOnly": True, "path": "/", "secure": False,
             "httpOnly": False, "name": "n", "value": "line\nbreak"},
        ]
        r = self.h.call({"cmd": "play", "url": "https://ex.com/a.mp4", "cookies": cookies})
        self.assertEqual(r, {"ok": True})
        (argv,) = self.h.stub_calls(1)
        self.assertIn("--rm-cookies", argv)
        path = [a for a in argv if a.startswith("--cookies=")][0][len("--cookies="):]
        self.assertTrue(os.path.basename(path).startswith("kino-cookies-"))
        self.assertTrue(path.endswith(".txt"))
        self.assertEqual(os.path.dirname(path), self.h.rt)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0], "# Netscape HTTP Cookie File")
        self.assertEqual(lines[2], "#HttpOnly_.ex.com\tTRUE\t/\tTRUE\t1893456000\tsid\tabc")
        self.assertEqual(lines[3], "ex.com\tFALSE\t/p\tFALSE\t0\ts\tv")
        self.assertEqual(len(lines), 4)

    def test_rejected_urls(self):
        for bad in ["-x", "--help", "ftp://ex.com/a", "https://", "file:///etc/passwd",
                    "", "https://ex.com/\nx", 5, None]:
            r = self.h.call({"cmd": "play", "url": bad})
            self.assertFalse(r["ok"], bad)
            self.assertIn("error", r)

    def test_control_characters_rejected_in_referer_ua_key(self):
        for field in ("referer", "ua", "key"):
            r = self.h.call({"cmd": "play", "url": "https://ex.com/a.m3u8", field: "a\x01b"})
            self.assertFalse(r["ok"], field)
        self.assertEqual(self.h.call({"cmd": "ping"}), {"ok": True})

    def test_oversize_frame_gets_error_and_stays_alive(self):
        n = 1024 * 1024 + 1
        self.h.send_raw(struct.pack("=I", n) + b"\0" * n)
        r = self.h.reply()
        self.assertFalse(r["ok"])
        self.assertEqual(self.h.call({"cmd": "ping"}), {"ok": True})

    def test_eof_ends_host_without_extra_output(self):
        self.assertEqual(self.h.call({"cmd": "ping"}), {"ok": True})
        self.h.p.stdin.close()
        self.assertEqual(self.h.p.wait(timeout=10), 0)
        self.assertEqual(self.h.p.stdout.read(), b"")


class AudioUrlTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-host-")
        self.h = Host(self.tmp)

    def tearDown(self):
        self.h.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_audio_url_passed_as_option_before_separator(self):
        r = self.h.call({"cmd": "play", "url": "https://ex.com/v/video.m3u8",
                         "audio_url": "https://ex.com/v/audio/en.m3u8", "max_height": 360})
        self.assertEqual(r, {"ok": True})
        (argv,) = self.h.stub_calls(1)
        self.assertEqual(argv, ["--max-height=360", "--audio-url=https://ex.com/v/audio/en.m3u8",
                                "--", "https://ex.com/v/video.m3u8"])

    def test_bad_audio_url_rejected_and_kino_not_started(self):
        for bad in ["-x", "--help", "ftp://ex.com/a.m3u8", "https://", "", "https://ex.com/\nx", 5, ["https://ex.com/a"]]:
            r = self.h.call({"cmd": "play", "url": "https://ex.com/v.m3u8", "audio_url": bad})
            self.assertFalse(r["ok"], bad)
            self.assertIn("error", r)
        self.assertFalse(os.path.exists(self.h.log))
        self.assertEqual(self.h.call({"cmd": "ping"}), {"ok": True})


if __name__ == "__main__":
    unittest.main()
