# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""The format chain with max_fps and the player rotation option."""
import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import config, resolve  # noqa: E402


class FormatChainTest(unittest.TestCase):
    def test_chain_order_and_fps_filter(self):
        f = resolve.format_string(720, 30).split("/")
        self.assertEqual(len(f), 7)
        self.assertIn("[fps<=?30]", f[0])
        self.assertIn("[fps<=?30]", f[1])
        self.assertIn("[fps<=?30]", f[3])
        self.assertEqual(f[-1], "b[height<=?720][protocol!*=dash]")

    def test_no_60fps_unless_nothing_else(self):
        f = resolve.format_string(720, 30)
        self.assertLess(f.index("fps<=?30"), f.index("b[height<=?720][protocol!*=dash]"))

    def test_max_fps_from_config(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "kino.conf")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("[limits]\nmax_fps = 25\n")
        cfg = config.load(p)
        self.assertEqual(cfg.max_fps, 25)
        self.assertIn("fps<=?25", resolve.format_string(cfg.max_height, cfg.max_fps))

    def test_default_max_fps_60(self):
        cfg = config.load("/nonexistent/kino.conf")
        self.assertEqual(cfg.max_fps, 60)

    def test_tablet_example_caps_at_30(self):
        cfg = config.load(os.path.join(REPO, "examples", "kino-omap4-tablet.conf"))
        f = resolve.format_string(cfg.max_height, cfg.max_fps)
        self.assertIn("fps<=?30", f)
        self.assertNotIn("fps<=?60", f)

if __name__ == "__main__":
    unittest.main()
