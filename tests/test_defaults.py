# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""The default config has nothing from the tablet kino was developed on; the tablet settings are an example."""
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import audio, config  # noqa: E402

SHIPPED = os.path.join(REPO, "etc", "kino.conf")
TABLET = os.path.join(REPO, "examples", "kino-omap4-tablet.conf")


class DefaultConfigTest(unittest.TestCase):
    def check(self, cfg):
        self.assertEqual(cfg.player_cmd, ["mpv", "--fs"])
        self.assertIsNone(cfg.vt_enter)
        self.assertIsNone(cfg.vt_leave)
        self.assertEqual(cfg.player_rotate, "")
        self.assertEqual(cfg.audio_card, "")
        self.assertFalse(cfg.audio_bluetooth)
        self.assertFalse(cfg.touch_enabled)
        self.assertFalse(cfg.touch_invert_x)
        self.assertFalse(cfg.touch_invert_y)
        self.assertFalse(cfg.calm_browser)
        self.assertEqual(cfg.youtube_player_client, "")

    def test_builtin_defaults(self):
        self.check(config.load("/nonexistent/kino.conf"))

    def test_shipped_file(self):
        self.check(config.load(SHIPPED))
        with open(SHIPPED, encoding="utf-8") as f:
            settings = "\n".join(ln for ln in f if not ln.lstrip().startswith("#"))
        for word in ("drm_omap", "kino-vt", "espresso", "/opt/", "rotate = 180"):
            self.assertNotIn(word, settings)

    def test_no_card_leaves_audio_to_mpv(self):
        plan = audio.plan(config.load(SHIPPED))
        self.assertEqual(plan.args, [])
        self.assertTrue(plan.enabled)
        self.assertIsNone(plan.notice)

    def test_tablet_example_loads(self):
        cfg = config.load(TABLET)
        self.assertIn("--vo=drm_omap", cfg.player_cmd)
        self.assertTrue(cfg.vt_enter and cfg.vt_leave)
        self.assertTrue(cfg.touch_enabled and cfg.touch_invert_x and cfg.touch_invert_y)
        self.assertEqual(cfg.youtube_player_client, "")

    def test_bad_player_client_rejected(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".conf") as f:
            f.write("[youtube]\nplayer_client = web --exec x\n")
            f.flush()
            with self.assertRaises(config.ConfigError):
                config.load(f.name)


if __name__ == "__main__":
    unittest.main()
