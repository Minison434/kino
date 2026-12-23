# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
""""No sound" on screen and in kino.log, once; the older card and stuck sound messages stay as before."""
import os
import shutil
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import config, resolve, session  # noqa: E402
from kinolib.audio import NOTICE, Plan  # noqa: E402

NO_TRACK = "No sound: this video has no audio track"


class FakeProc:
    def __init__(self, running_polls):
        self.left = running_polls

    def poll(self):
        if self.left > 0:
            self.left -= 1
            return None
        return 0


class FakeIPC:
    """time-pos is always 1.0 (the film runs), aid is the given value, audio-pts does not reply."""

    def __init__(self, aid):
        self.aid = aid
        self.cmds = []

    def command(self, args, timeout=1.0):
        self.cmds.append(list(args))
        if args[:2] == ["get_property", "time-pos"]:
            return {"data": 1.0, "error": "success"}
        if args[:2] == ["get_property", "duration"]:
            return {"data": 100.0, "error": "success"}
        return None

    def get(self, prop):
        return self.aid if prop == "aid" else False

    def shown(self):
        return [c[1] for c in self.cmds if c and c[0] == "show-text"]


class NoSoundMonitorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-nosound-")
        self._env = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = self.tmp
        self._poll = session.POLL_PROP
        self.cfg = config.load("/nonexistent/kino.conf")

    def tearDown(self):
        session.POLL_PROP = self._poll
        if self._env is None:
            os.environ.pop("XDG_STATE_HOME", None)
        else:
            os.environ["XDG_STATE_HOME"] = self._env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_monitor(self, ipc, audio, no_audio=False, polls=2):
        track = {"pos": None, "dur": None}
        return session._monitor(self.cfg, FakeProc(polls), ipc, "key", track, None, audio,
                                inhibit=None, no_audio=no_audio)

    def klog(self):
        path = os.path.join(self.tmp, "kino", "kino.log")
        if not os.path.exists(path):
            return ""
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def test_media_without_audio_says_so_once(self):
        session.POLL_PROP = 0
        ipc = FakeIPC(aid=False)
        self.run_monitor(ipc, Plan([], True), no_audio=True, polls=6)
        self.assertEqual(ipc.shown().count(NO_TRACK), 1)
        self.assertIn("no sound", self.klog().lower())

    def test_aid_false_after_start_says_so(self):
        ipc = FakeIPC(aid=False)
        self.run_monitor(ipc, Plan([], True))
        self.assertEqual(ipc.shown().count(NO_TRACK), 1)

    def test_aid_no_string_says_so(self):
        ipc = FakeIPC(aid="no")
        self.run_monitor(ipc, Plan([], True))
        self.assertEqual(ipc.shown().count(NO_TRACK), 1)

    def test_aid_present_no_message(self):
        ipc = FakeIPC(aid=1)
        self.run_monitor(ipc, Plan([], True))
        self.assertNotIn(NO_TRACK, ipc.shown())

    def test_no_sound_card_keeps_old_notice_only(self):
        ipc = FakeIPC(aid=False)
        self.run_monitor(ipc, Plan([], False, NOTICE))
        self.assertIn(NOTICE, ipc.shown())
        self.assertNotIn(NO_TRACK, ipc.shown())

    def test_audio_disabled_with_no_audio_media_no_message(self):
        ipc = FakeIPC(aid=False)
        self.run_monitor(ipc, Plan([], False, NOTICE), no_audio=True)
        self.assertNotIn(NO_TRACK, ipc.shown())


class NoAudioFlagTest(unittest.TestCase):
    def test_single_format_acodec_none_flags_no_audio(self):
        info = {"url": "https://s.example/x.mp4", "vcodec": "avc1", "acodec": "none", "title": "S"}
        m = resolve.media_from_info(info)
        self.assertTrue(m.no_audio)
        self.assertIsNone(m.audio)

    def test_single_format_unknown_acodec_not_flagged(self):
        info = {"url": "https://s.example/x.mp4", "title": "S"}
        self.assertFalse(resolve.media_from_info(info).no_audio)

    def test_pair_not_flagged(self):
        info = {"id": "x", "title": "T", "requested_formats": [
            {"url": "https://v.example/v.m3u8", "vcodec": "avc1", "acodec": "none"},
            {"url": "https://a.example/a.m3u8", "vcodec": "none", "acodec": "mp4a"}]}
        m = resolve.media_from_info(info)
        self.assertFalse(m.no_audio)
        self.assertEqual(m.audio, "https://a.example/a.m3u8")

    def test_urlcache_keeps_no_audio_flag(self):
        from kinolib import urlcache
        d = tempfile.mkdtemp(prefix="kino-uc-")
        try:
            path = os.path.join(d, "uc.json")
            m = resolve.Media(video="https://s.example/x.mp4?expire=2000000000", no_audio=True)
            urlcache.put("k", m, path=path, now=1000.0)
            got = urlcache.get("k", path=path, now=1001.0)
            self.assertTrue(got.no_audio)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
