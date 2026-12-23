# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""state tests: positions, thresholds, limit of 500, broken file, atomic write."""
import json
import os
import shutil
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import state  # noqa: E402

URL = "https://site.example/film.mp4"


class StateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-state-")
        self._old = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = self.tmp

    def tearDown(self):
        if self._old is None:
            os.environ.pop("XDG_STATE_HOME", None)
        else:
            os.environ["XDG_STATE_HOME"] = self._old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_gives_zero(self):
        self.assertEqual(state.load(URL), 0.0)

    def test_save_and_load(self):
        state.save(URL, 120.0, 3600.0)
        self.assertEqual(state.load(URL), 120.0)

    def test_short_position_not_stored(self):
        state.save(URL, 10.0, 3600.0)
        self.assertEqual(state.load(URL), 0.0)

    def test_short_position_drops_old_entry(self):
        state.save(URL, 300.0, 3600.0)
        state.save(URL, 5.0, 3600.0)
        self.assertEqual(state.load(URL), 0.0)

    def test_near_end_dropped(self):
        state.save(URL, 3560.0, 3600.0)
        self.assertEqual(state.load(URL), 0.0)

    def test_corrupt_file_then_recovers(self):
        os.makedirs(state.state_dir(), exist_ok=True)
        with open(state.positions_path(), "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertEqual(state.load(URL), 0.0)
        state.save(URL, 200.0, None)
        self.assertEqual(state.load(URL), 200.0)

    def test_cap_500_keeps_newest(self):
        # 510 entries are written into the file directly (a save for each is slow because of fsync)
        entries = {
            f"https://site.example/v{i}.mp4": {"pos": 100.0 + i, "duration": None, "ts": float(i)}
            for i in range(510)
        }
        os.makedirs(state.state_dir(), exist_ok=True)
        with open(state.positions_path(), "w", encoding="utf-8") as f:
            json.dump(entries, f)
        state.save("https://site.example/new.mp4", 300.0, None)
        data = state._read()
        self.assertEqual(len(data), 500)
        self.assertNotIn("https://site.example/v0.mp4", data)
        self.assertNotIn("https://site.example/v10.mp4", data)
        self.assertIn("https://site.example/v11.mp4", data)
        self.assertIn("https://site.example/new.mp4", data)

    def test_no_tmp_files_left(self):
        state.save(URL, 50.0, None)
        self.assertEqual(sorted(os.listdir(state.state_dir())), ["positions.json"])


if __name__ == "__main__":
    unittest.main()
