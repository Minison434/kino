# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""A blanked screen is turned on before going to VT8."""
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from kinolib import session  # noqa: E402


class WakeScreen(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        e = mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.d.name})
        e.start()
        self.addCleanup(e.stop)
        os.makedirs(os.path.join(self.d.name, "card0-LVDS-1"))
        self.f = os.path.join(self.d.name, "card0-LVDS-1", "enabled")

    def put(self, v):
        with open(self.f, "w") as f:
            f.write(v + "\n")

    def wake(self, cmd, timeout=1.0):
        return session._wake_screen(self.d.name, cmd, timeout, 0)

    def test_off_is_switched_on(self):
        self.put("disabled")
        self.assertTrue(self.wake(["sh", "-c", f"echo enabled > {self.f}"]))

    def test_on_is_left_alone(self):
        self.put("enabled")
        self.assertFalse(self.wake(["sh", "-c", f"echo disabled > {self.f}"]))
        self.assertEqual(open(self.f).read().strip(), "enabled")

    def test_failure_does_not_block_video(self):
        self.put("disabled")
        t = time.monotonic()
        self.assertFalse(self.wake(["false"], 0.3))
        self.assertFalse(self.wake(["/no/such/program"], 0.3))
        self.assertLess(time.monotonic() - t, 2)

    def test_no_outputs(self):
        os.rmdir(os.path.join(self.d.name, "card0-LVDS-1"))
        self.assertFalse(self.wake(["false"]))


if __name__ == "__main__":
    unittest.main()
