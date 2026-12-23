# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""The --audio-stream-silence=yes argument and recovery of frozen video (fake mpv).

Video ran, then froze (FAKE_FREEZE_AFTER). Step 1: aid=no and sound back after 6 s (up to 3 tries),
step 2: seek and 8 s of waiting, step 3: exit 8 with the position saved.
"""
import json
import os
import signal
import subprocess
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "lib"))
sys.path.insert(0, HERE)

from kinolib import audio, config  # noqa: E402
from test_stall_audio import Base, PY, KINO  # noqa: E402

RESTORE = ["set_property", "aid", 1]
AID_NO = ["set_property", "aid", "no"]


class StreamSilencePlanTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="kino-ar-")
        self.cards = os.path.join(self.tmp, "cards")
        with open(self.cards, "w", encoding="utf-8") as f:
            f.write(" 1 [samplecodec    ]: sample-codec - sample-codec\n")
        self.conf = os.path.join(self.tmp, "a.conf")
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write("[audio]\ncard = sample-codec\nbluetooth = no\n")
        os.environ["KINO_ASOUND_CARDS"] = self.cards

    def tearDown(self):
        os.environ.pop("KINO_ASOUND_CARDS", None)
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_enabled_card_plan_keeps_alsa_open_on_pause_seek(self):
        p = audio.plan(config.load(self.conf))
        self.assertTrue(p.enabled)
        self.assertIn("--audio-stream-silence=yes", p.args)

    def test_no_audio_plan_has_no_stream_silence(self):
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write("[audio]\ncard = nope\nbluetooth = no\n")
        p = audio.plan(config.load(self.conf))
        self.assertFalse(p.enabled)
        self.assertNotIn("--audio-stream-silence=yes", p.args)


class RecoverTest(Base):
    def conf_stall(self, card="sample-codec"):
        self.write_conf(stall=3, card=card)

    def kill(self, p):
        if p.poll() is None:
            p.send_signal(signal.SIGTERM)
            p.communicate(timeout=60)

    def test_unfreezes_after_aid_no_audio_comes_back(self):
        self.conf_stall()
        p = self.start(self.env(FAKE_FREEZE_AFTER="3", FAKE_UNFREEZE="aidno"))
        self.wait_until(lambda: RESTORE in self.cmds(), timeout=60)
        time.sleep(2)
        self.assertIsNone(p.poll(), "after sound is back the player must stay open")
        self.kill(p)
        self.assertEqual(p.returncode, 128 + signal.SIGTERM)
        cmds = self.cmds()
        self.assertLess(cmds.index(AID_NO), cmds.index(RESTORE))
        self.assertEqual(cmds.count(["show-text", "Recovering sound…", 4000]), 1)
        log = self.kino_log()
        self.assertIn("recovery: step 1", log)
        self.assertNotIn("stop: time unchanged", log)

    def test_unfreezes_only_after_seek(self):
        self.conf_stall()
        p = self.start(self.env(FAKE_FREEZE_AFTER="3", FAKE_UNFREEZE="seek"))
        self.wait_until(lambda: any(c[:1] == ["seek"] for c in self.cmds()), timeout=60)
        time.sleep(2)
        self.assertIsNone(p.poll(), "after the seek the player must stay open")
        self.kill(p)
        cmds = self.cmds()
        self.assertLess(cmds.index(RESTORE), [i for i, c in enumerate(cmds) if c[:1] == ["seek"]][0])
        seek = [c for c in cmds if c[:1] == ["seek"]][0]
        self.assertEqual(seek[2:], ["absolute", "exact"])
        self.assertIn("recovery: step 2", self.kino_log())

    def test_never_unfreezes_exit_8_and_position_saved(self):
        self.conf_stall()
        r = subprocess.run([PY, KINO, "https://example.invalid/film.mp4"],
                           env=self.env(FAKE_FREEZE_AFTER="3", FAKE_UNFREEZE="never"),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 8, r.stderr)
        self.assertIn("Video froze, the position is saved", r.stderr)
        cmds = self.cmds()
        self.assertIn(AID_NO, cmds)
        self.assertIn(RESTORE, cmds)
        self.assertTrue(any(c[:1] == ["seek"] for c in cmds))
        log = self.kino_log()
        self.assertIn("recovery: step 1", log)
        self.assertIn("recovery: step 2", log)
        self.assertIn("recovery: did not help", log)
        with open(os.path.join(self.state, "kino", "positions.json"), encoding="utf-8") as f:
            self.assertIn("https://example.invalid/film.mp4", json.load(f))

    def test_aid_restore_fails_twice_then_succeeds(self):
        self.conf_stall()
        p = self.start(self.env(FAKE_FREEZE_AFTER="3", FAKE_UNFREEZE="aidno", FAKE_AID_FAIL="2"))
        self.wait_until(lambda: self.cmds().count(RESTORE) == 3, timeout=90)
        time.sleep(2)
        self.assertIsNone(p.poll(), "sound came back on the third try, the player is alive")
        self.kill(p)
        self.assertEqual(p.returncode, 128 + signal.SIGTERM)
        self.assertEqual(self.cmds().count(RESTORE), 3)
        self.assertEqual(self.kino_log().count("aid did not come back"), 2)
        self.assertNotIn("stop: time unchanged", self.kino_log())

    def test_pause_during_recovery_resets_timers(self):
        # a pause of 12 s starting at aid=no: with the reset sound returns about 6 s after the pause ends (~18 s),
        # without it right after the pause (~12 s). Times are the stub's own receipt times, so load does not skew them.
        self.conf_stall()
        times = os.path.join(self.tmp, "times.log")
        p = self.start(self.env(FAKE_FREEZE_AFTER="3", FAKE_UNFREEZE="aidno", FAKE_PAUSE_AFTER_AIDNO="0:12",
                                FAKE_CMD_TIMES=times))
        self.wait_until(lambda: RESTORE in self.cmds(), timeout=90)
        stamped = []
        with open(times, encoding="utf-8") as f:
            for line in f.read().split("\n")[:-1]:
                t, cmd = line.split(" ", 1)
                stamped.append((float(t), json.loads(cmd)))
        t_no = next(t for t, c in stamped if c == AID_NO)
        t_r = next(t for t, c in stamped if c == RESTORE)
        self.assertGreaterEqual(t_r - t_no, 16.0, "during a pause sound must not return by the old timer")
        time.sleep(1)
        self.assertIsNone(p.poll())
        self.kill(p)
        self.assertNotIn("stop: time unchanged", self.kino_log())

    def test_no_audio_goes_straight_to_seek(self):
        self.write_conf(stall=3, card="nope")
        p = self.start(self.env(FAKE_FREEZE_AFTER="3", FAKE_UNFREEZE="seek"))
        self.wait_until(lambda: any(c[:1] == ["seek"] for c in self.cmds()), timeout=60)
        time.sleep(2)
        self.assertIsNone(p.poll(), "after the seek the player must stay open")
        self.kill(p)
        cmds = self.cmds()
        self.assertFalse(any(c[:2] == ["set_property", "aid"] for c in cmds))
        self.assertTrue(any(c[:1] == ["seek"] for c in cmds))
        self.assertIn("recovery: step 2", self.kino_log())


if __name__ == "__main__":
    unittest.main()
