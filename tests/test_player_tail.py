# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""The reason of a player crash gets into kino.log, video URLs do not."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from kinolib import session  # noqa: E402


class PlayerTail(unittest.TestCase):
    def test_reason_without_url(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}):
            self.assertEqual(session._player_tail(), "log is empty")
            with open(session._log_path(), "w", encoding="utf-8") as f:
                f.write("AV: 00:00:01\rAV: 00:00:02\n[ffmpeg] https: HTTP error 403\nFailed to open https://a.b/c?sig=1.\n")
            with open(session._mpv_log_path(), "w", encoding="utf-8") as f:
                f.write("[   0.1][v][cplayer] detail\n[   2.7][e][ffmpeg] https: HTTP error 403\n")
            r = session._player_tail()
        self.assertEqual(r, "[   2.7][e][ffmpeg] https: HTTP error 403 | [ffmpeg] https: HTTP error 403 | Failed to open <url>")

    def test_query_string_without_scheme_hidden(self):
        q = "expire=1700000000&ip=1.2.3.4&id=o-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
        self.assertGreater(len(q), 40)
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}):
            with open(session._log_path(), "w", encoding="utf-8") as f:
                f.write(f"stream videoplayback?{q} failed\nshort x.mp4?t=1 ok\n")
            r = session._player_tail()
        self.assertEqual(r, "stream <url> failed | short x.mp4?t=1 ok")
        self.assertNotIn("1.2.3.4", r)


if __name__ == "__main__":
    unittest.main()
