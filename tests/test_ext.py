# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Wrapper: runs tests/test_ext.js through node (node:test, no npm)."""
import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


class ExtTest(unittest.TestCase):
    def test_extension_js_suite(self):
        node = shutil.which("node")
        if node is None:
            self.fail("node not found in PATH")
        r = subprocess.run([node, "--test", os.path.join(HERE, "test_ext.js")],
                           capture_output=True, text=True, timeout=300)
        out = (r.stdout + r.stderr)
        if r.returncode != 0:
            self.fail("node --test failed:\n" + "\n".join(out.splitlines()[-60:]))


if __name__ == "__main__":
    unittest.main()
