# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Stop on frozen time, rotation, sound (card, pactl, stuck sound)."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))
KINO = os.path.join(REPO, "bin", "kino")
MPV_STUB = os.path.join(REPO, "tests", "stubs", "fake_mpv.py")
PY = sys.executable

from kinolib import audio, config, resolve  # noqa: E402

CARDS = (
    " 0 [Intel          ]: HDA-Intel - HDA Intel\n"
    "                      HDA Intel at 0xf7210000 irq 31\n"
    " 1 [samplecodec    ]: sample-codec - sample-codec\n"
    "                      sample-codec at 0xf7300000\n"
)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-sa-")
        self.run = os.path.join(self.tmp, "run")
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.run)
        self.vt_log = os.path.join(self.tmp, "vt.log")
        self.conf = os.path.join(self.tmp, "kino.conf")
        self.cmd_log = os.path.join(self.tmp, "cmd.log")
        self.argv_log = os.path.join(self.tmp, "argv.log")
        self.cards = os.path.join(self.tmp, "cards")
        with open(self.cards, "w", encoding="utf-8") as f:
            f.write(CARDS)
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wait_until(self, cond, timeout=40.0):
        """Wait for a condition (under load the mpv stub starts and replies late)."""
        end = time.monotonic() + timeout
        while time.monotonic() < end and not cond():
            time.sleep(0.2)
        self.assertTrue(cond(), "condition not met within %s s" % timeout)

    def write_conf(self, stall=3, card="sample-codec", bluetooth="no", rotate="", start_timeout=6):
        enter = f"{PY} -c \"import sys;open(sys.argv[1],'a').write('enter'+chr(10))\" {self.vt_log}"
        leave = f"{PY} -c \"import sys;open(sys.argv[1],'a').write('leave'+chr(10))\" {self.vt_log}"
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write(f"[player]\ncmd = {PY} {MPV_STUB}\nrotate = {rotate}\n"
                    f"[vt]\nenter = {enter}\nleave = {leave}\n"
                    f"[limits]\nstart_timeout = {start_timeout}\nhang_timeout = 30\nstall_timeout = {stall}\n"
                    f"stall_start_timeout = {stall}\n"
                    f"[audio]\ncard = {card}\nbluetooth = {bluetooth}\n"
                    "[touch]\nenabled = no\n")

    def env(self, **extra):
        e = dict(os.environ)
        e.update({"KINO_CONF": self.conf, "XDG_RUNTIME_DIR": self.run, "XDG_STATE_HOME": self.state,
                  "KINO_ASOUND_CARDS": self.cards, "FAKE_MODE": "run-forever", "FAKE_POS_BASE": "20",
                  "FAKE_CMD_LOG": self.cmd_log, "FAKE_ARGV_LOG": self.argv_log,
                  "FAKE_PID_FILE": os.path.join(self.tmp, "mpv.pid"), "PYTHONDONTWRITEBYTECODE": "1",
                  "KINO_INHIBIT_GNOME": "", "KINO_INHIBIT_SYSTEMD": ""})
        e.update({k: str(v) for k, v in extra.items()})
        return e

    def start(self, env, args=("https://example.invalid/film.mp4",)):
        p = subprocess.Popen([PY, KINO] + list(args), env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        self.procs.append(p)
        return p

    def cmds(self):
        try:
            with open(self.cmd_log, encoding="utf-8") as f:
                return [json.loads(x) for x in f if x.strip()]
        except OSError:
            return []

    def kino_log(self):
        try:
            with open(os.path.join(self.state, "kino", "kino.log"), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    def argv(self):
        with open(self.argv_log, encoding="utf-8") as f:
            return json.loads(f.readline())


class StallTest(Base):
    def test_frozen_time_stops_with_exit_8_and_saves(self):
        self.write_conf(stall=3)
        t = time.monotonic()
        r = subprocess.run([PY, KINO, "https://example.invalid/film.mp4"],
                           env=self.env(FAKE_FREEZE_TIME="1"), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=120)
        el = time.monotonic() - t
        self.assertEqual(r.returncode, 8, r.stderr)
        self.assertIn("Video froze, the position is saved", r.stderr)
        self.assertGreaterEqual(el, 3)
        self.assertLess(el, 30)
        with open(os.path.join(self.state, "kino", "positions.json"), encoding="utf-8") as f:
            self.assertIn("https://example.invalid/film.mp4", json.load(f))
        with open(self.vt_log, encoding="utf-8") as f:
            self.assertEqual(f.read().split(), ["enter", "leave"])

    def test_pause_and_cache_do_not_stall(self):
        for flag in ("FAKE_PAUSE", "FAKE_CACHE"):
            self.write_conf(stall=2)
            p = self.start(self.env(**{flag: "1", "FAKE_FREEZE_TIME": "1"}))
            time.sleep(6)
            self.assertIsNone(p.poll(), f"{flag}: exited too early")
            p.send_signal(signal.SIGTERM)
            p.communicate(timeout=60)
            self.assertEqual(p.returncode, 128 + signal.SIGTERM, flag)
            self.assertNotIn("stop: time unchanged", self.kino_log())
            shutil.rmtree(self.state, ignore_errors=True)


class RotateTest(unittest.TestCase):
    def test_rotate_option(self):
        tmp = tempfile.mkdtemp()
        try:
            p = os.path.join(tmp, "k.conf")
            with open(p, "w", encoding="utf-8") as f:
                f.write("[player]\nrotate = 180\n")
            cfg = config.load(p)
            cmd = resolve.build_player_cmd(cfg, resolve.Media("/v.mp4"), "/s", 0, None)
            self.assertIn("--drm-omap-rotate=180", cmd)
            self.assertLess(cmd.index("--drm-omap-rotate=180"), cmd.index("--"))
            cfg2 = config.load("/nonexistent")
            cmd2 = resolve.build_player_cmd(cfg2, resolve.Media("/v.mp4"), "/s", 0, None)
            self.assertFalse(any(a.startswith("--drm-omap-rotate") for a in cmd2))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class AudioPlanTest(Base):
    def cfg(self, card="sample-codec", bluetooth=False):
        p = os.path.join(self.tmp, "a.conf")
        with open(p, "w", encoding="utf-8") as f:
            f.write(f"[audio]\ncard = {card}\nbluetooth = {'yes' if bluetooth else 'no'}\n")
        return config.load(p)

    def test_card_number_from_cards_file(self):
        self.assertEqual(audio.find_card("sample-codec", self.cards), 1)
        self.assertIsNone(audio.find_card("nope", self.cards))
        self.assertIsNone(audio.find_card("sample-codec", "/nonexistent"))

    def test_card_plan(self):
        os.environ["KINO_ASOUND_CARDS"] = self.cards
        try:
            p = audio.plan(self.cfg())
        finally:
            os.environ.pop("KINO_ASOUND_CARDS", None)
        self.assertTrue(p.enabled)
        self.assertIsNone(p.notice)
        self.assertEqual(p.args, ["--audio-samplerate=48000", "--volume=60", "--volume-max=100",
                                  "--audio-stream-silence=yes", "--audio-device=alsa/plughw:1,0"])

    def test_no_card_no_bt_is_no_audio(self):
        os.environ["KINO_ASOUND_CARDS"] = self.cards
        try:
            p = audio.plan(self.cfg(card="missing-card"))
        finally:
            os.environ.pop("KINO_ASOUND_CARDS", None)
        self.assertFalse(p.enabled)
        self.assertIn("--no-audio", p.args)
        self.assertEqual(p.notice, "Sound card not found, playing without sound")

    def fake_pactl(self, out, sleep=0):
        d = os.path.join(self.tmp, "bin")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "pactl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"#!{sys.executable}\nimport time,sys\ntime.sleep({sleep})\n"
                    f"print({out!r})\n")
        os.chmod(path, 0o755)
        return d

    def run_plan_with_pactl(self, bindir, bt=True):
        old_path = os.environ.get("PATH", "")
        old_cards = os.environ.get("KINO_ASOUND_CARDS")
        os.environ["PATH"] = bindir + os.pathsep + old_path
        os.environ["KINO_ASOUND_CARDS"] = self.cards
        try:
            return audio.plan(self.cfg(bluetooth=bt))
        finally:
            os.environ["PATH"] = old_path
            if old_cards is None:
                os.environ.pop("KINO_ASOUND_CARDS", None)
            else:
                os.environ["KINO_ASOUND_CARDS"] = old_cards

    def test_bluez_sink_uses_pulse(self):
        p = self.run_plan_with_pactl(self.fake_pactl("bluez_output.AA_BB.1"))
        self.assertIn("--audio-device=alsa/pulse", p.args)
        self.assertTrue(p.enabled)

    def test_other_sink_uses_card(self):
        p = self.run_plan_with_pactl(self.fake_pactl("alsa_output.sample"))
        self.assertIn("--audio-device=alsa/plughw:1,0", p.args)

    def test_pactl_timeout_is_not_bluetooth(self):
        t = time.monotonic()
        p = self.run_plan_with_pactl(self.fake_pactl("bluez_output.x", sleep=30))
        self.assertLess(time.monotonic() - t, 10)
        self.assertIn("--audio-device=alsa/plughw:1,0", p.args)


class StuckAudioTest(Base):
    def test_frozen_audio_pts_sets_aid_no_once_and_keeps_playing(self):
        self.write_conf(stall=3, card="sample-codec")
        p = self.start(self.env(FAKE_AUDIO_FROZEN="1"))
        self.wait_until(lambda: any(c[:2] == ["set_property", "aid"] for c in self.cmds()))
        time.sleep(2)
        self.assertIsNone(p.poll(), "video must not stop because of sound")
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=60)
        self.assertEqual(p.returncode, 128 + signal.SIGTERM)
        aid = [c for c in self.cmds() if c[:2] == ["set_property", "aid"]]
        self.assertEqual(aid, [["set_property", "aid", "no"]])
        self.assertIn(["show-text", "Sound did not open, playing without sound", 4000], self.cmds())
        self.assertIn("sound did not open: aid=no", self.kino_log())
        self.assertNotIn("stop: time unchanged", self.kino_log())

    def test_no_audio_track_in_file_does_nothing_and_checks_once(self):
        self.write_conf(stall=3, card="sample-codec")
        p = self.start(self.env(FAKE_AUDIO_FROZEN="1", FAKE_NO_TRACK="1"))
        self.wait_until(lambda: any(c == ["get_property", "aid"] for c in self.cmds()))
        time.sleep(2)
        self.assertIsNone(p.poll(), "video must not stop because of sound")
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=60)
        self.assertEqual(p.returncode, 128 + signal.SIGTERM)
        self.assertFalse([c for c in self.cmds() if c[:2] == ["set_property", "aid"]])
        self.assertNotIn(["show-text", "Sound did not open, playing without sound", 4000], self.cmds())
        self.assertNotIn("sound did not open: aid=no", self.kino_log())
        self.assertEqual(len([c for c in self.cmds() if c == ["get_property", "aid"]]), 1)

    def test_growing_audio_pts_no_action(self):
        self.write_conf(stall=3, card="sample-codec")
        p = self.start(self.env())
        time.sleep(7)
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=60)
        self.assertFalse([c for c in self.cmds() if c[:2] == ["set_property", "aid"]])

    def test_no_audio_device_passes_no_audio_and_notice(self):
        self.write_conf(stall=3, card="missing-card")
        p = self.start(self.env())
        end = time.monotonic() + 20  # under load the mpv stub starts late
        while time.monotonic() < end and not any(c[:1] == ["show-text"] for c in self.cmds()):
            time.sleep(0.2)
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=60)
        self.assertIn("--no-audio", self.argv())
        self.assertIn("--volume=60", self.argv())
        self.assertIn("--audio-samplerate=48000", self.argv())
        self.assertIn(["show-text", "Sound card not found, playing without sound", 4000], self.cmds())


DEAD_AO = "[   8.331][e][cplayer] Could not open/initialize audio device -> no sound.\n"
END_EOF = ("[  74.428][v][cplayer] video EOF reached\n"
           "[  74.438][v][cplayer] finished playback, audio output initialization failed (reason 4)")
END_QUIT = "[  20.000][v][cplayer] finished playback, success (reason 3)"


class NoDeviceTest(Base):
    def play(self, log, **env):
        self.write_conf(stall=3)
        env = dict({"FAKE_MODE": "normal-exit", "FAKE_RUN_SECS": "300", "FAKE_EXIT_AFTER_POLLS": "4",
                    "FAKE_EXIT_CODE": "2", "FAKE_NO_DEVICE": "1", "FAKE_MPV_LOG": log}, **env)
        return subprocess.run([PY, KINO, "https://example.invalid/film.mp4"], env=self.env(**env),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)

    def test_played_to_the_end_without_a_device_is_success(self):
        r = self.play(DEAD_AO + END_EOF)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("The player exited with an error", r.stderr)
        self.assertIn(["show-text", "No audio device, playing without sound", 4000], self.cmds())
        self.assertNotIn(["show-text", "No sound: this video has no audio track", 4000], self.cmds())
        self.assertNotIn("has no audio track", self.kino_log())

    def test_closed_by_the_user_without_a_device_is_success(self):
        r = self.play(DEAD_AO + END_QUIT)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_other_error_with_dead_sound_stays_7(self):
        r = self.play(DEAD_AO + "[   9.000][v][cplayer] finished playback, loading failed (reason 4)")
        self.assertEqual(r.returncode, 7, r.stderr)

    def test_code_2_with_working_sound_stays_7(self):
        r = self.play("[  5.0][v][cplayer] finished playback, loading failed (reason 4)", FAKE_NO_DEVICE="0")
        self.assertEqual(r.returncode, 7, r.stderr)
        self.assertIn("The player exited with an error", r.stderr)

    def test_broke_before_the_end_stays_7(self):
        r = self.play(DEAD_AO)
        self.assertEqual(r.returncode, 7, r.stderr)

    def test_other_exit_code_stays_7(self):
        r = self.play(DEAD_AO + END_EOF, FAKE_EXIT_CODE="1")
        self.assertEqual(r.returncode, 7, r.stderr)


if __name__ == "__main__":
    unittest.main()
