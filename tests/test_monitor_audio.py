# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""_monitor with sound and stalls on a fake clock (no subprocesses)."""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import session  # noqa: E402

NORESP = object()


class Clock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeTime:
    def __init__(self, clock):
        self.monotonic = clock.monotonic
        self.sleep = clock.sleep


class FakeMpv:
    def __init__(self, clock, pos, audio, dur=3600.0):
        self.clock = clock
        self.pos = pos
        self.audio = audio
        self.dur = dur
        self.log = []

    def command(self, args, timeout=1.0):
        t = self.clock.t
        self.log.append((t, list(args)))
        if args[:2] == ["get_property", "time-pos"]:
            v = self.pos(t)
        elif args[:2] == ["get_property", "duration"]:
            v = self.dur
        elif args[:2] == ["get_property", "pause"]:
            v = bool(self.paused and self.paused(t))
        elif args[:2] == ["get_property", "paused-for-cache"]:
            v = False
        elif args[:2] == ["get_property", "audio-pts"]:
            v = self.audio(t)
        elif args[:2] == ["get_property", "aid"]:
            v = 1
        else:
            return {"error": "success"}
        if v is NORESP:
            return None
        return {"error": "success", "data": v}

    def get(self, prop):
        r = self.command(["get_property", prop])
        if r is None or r.get("error") != "success":
            return None
        return r.get("data")

    paused = None

    def aid_no_times(self):
        return [t for t, a in self.log if a == ["set_property", "aid", "no"]]


class FakeProc:
    def __init__(self, clock, end):
        self.clock = clock
        self.end = end

    def poll(self):
        return 0 if self.clock.t >= self.end else None


class FakeInhibit:
    def __init__(self):
        self.held = True
        self.calls = []

    def check(self):
        pass

    def acquire(self):
        self.held = True
        self.calls.append(("acquire", None))

    def release(self):
        self.held = False
        self.calls.append(("release", None))


def run(pos, audio, end, dur=3600.0, stall_timeout=8, stall_start=30, audio_start=20, paused=None, inhibit=None):
    clock = Clock()
    ipc = FakeMpv(clock, pos, audio, dur)
    proc = FakeProc(clock, end)
    cfg = SimpleNamespace(start_timeout=60, hang_timeout=1000, stall_timeout=stall_timeout,
                          stall_start_timeout=stall_start, audio_start_timeout=audio_start,
                          inhibit_pause_release=600)
    ipc.paused = paused
    au = SimpleNamespace(enabled=True, notice=None)
    track = {"pos": None, "dur": None}
    with mock.patch.object(session, "time", FakeTime(clock)), \
            mock.patch.object(session.klog, "write"), mock.patch("sys.stderr"):
        code = session._monitor(cfg, proc, ipc, "k", track, None, au, inhibit=inhibit)
    return code, ipc


def ident(t):
    return t


class MonitorAudioTest(unittest.TestCase):
    def test_backward_seek_does_not_disable_audio(self):
        # after a backward seek audio-pts grows but is below the old maximum: do not switch sound off
        pos = lambda t: t if t < 10 else t - 8
        code, ipc = run(pos, lambda t: t if t < 10 else t - 8, end=25)
        self.assertEqual(code, 0)
        self.assertEqual(ipc.aid_no_times(), [])

    def test_slow_start_does_not_disable_audio(self):
        # the decoder opens for ~10 s: time and sound stand, then run
        pos = lambda t: 0.0 if t < 10 else t - 10
        audio = lambda t: 0.0 if t < 10 else t - 10
        code, ipc = run(pos, audio, end=25)
        self.assertEqual(code, 0)
        self.assertEqual(ipc.aid_no_times(), [])

    def test_slow_start_stall_guard_is_30s(self):
        # before the first time movement the stall stop is after 30 s, not 8
        pos = lambda t: 0.0 if t < 20 else t - 20
        audio = lambda t: NORESP if t < 20 else t - 20
        code, ipc = run(pos, audio, end=25)
        self.assertEqual(code, 0)

    def test_stuck_audio_with_moving_video_disabled_once(self):
        code, ipc = run(ident, lambda t: 0.5, end=12)
        self.assertEqual(code, 0)
        self.assertEqual(len(ipc.aid_no_times()), 1)

    def test_seek_resets_audio_timer(self):
        # a 10 s forward seek at t=4: sound stands but the timer resets, aid=no not before ~9 s
        pos = lambda t: t if t < 4 else t + 10
        code, ipc = run(pos, lambda t: 0.5, end=20)
        times = ipc.aid_no_times()
        self.assertTrue(times and times[0] >= 8.9, times)

    def test_no_trigger_in_last_5_seconds(self):
        code, ipc = run(ident, lambda t: 0.5, end=7.5, dur=8.0)
        self.assertEqual(ipc.aid_no_times(), [])

    def test_unanswered_audio_request_is_not_evidence(self):
        code, ipc = run(ident, lambda t: NORESP, end=20)
        self.assertEqual(ipc.aid_no_times(), [])

    def test_never_moved_disables_only_after_20s(self):
        code, ipc = run(lambda t: 0.0, lambda t: 0.5, end=15)
        self.assertEqual(ipc.aid_no_times(), [])
        code, ipc = run(lambda t: 0.0, lambda t: 0.5, end=25)
        self.assertEqual(len(ipc.aid_no_times()), 1)
        self.assertGreaterEqual(ipc.aid_no_times()[0], 20)

    def test_pause_over_10_min_releases_inhibit_and_resume_reacquires(self):
        inh = FakeInhibit()
        code, ipc = run(lambda t: t, lambda t: t, end=720, dur=3600.0,
                        paused=lambda t: 5 <= t < 700, inhibit=inh)
        self.assertEqual(code, 0)
        self.assertEqual(inh.calls, [("release", None), ("acquire", None)])


if __name__ == "__main__":
    unittest.main()
