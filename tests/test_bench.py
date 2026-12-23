# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Timing cold > warm > cached on a fake yt_dlp (with import and extraction delays)."""
import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tests"))
FAKE_PKG = os.path.join(REPO, "tests", "stubs", "fake_yt_dlp_pkg")
LIB = os.path.join(REPO, "lib")

import bench_resolve  # noqa: E402
from kinolib import config  # noqa: E402


class BenchTest(unittest.TestCase):
    def test_cached_lt_warm_lt_cold(self):
        # if the service failed, the fallback must not reach a real yt-dlp
        tmp = tempfile.TemporaryDirectory(prefix="kino-bench-path-")
        self.addCleanup(tmp.cleanup)
        stub = os.path.join(tmp.name, "yt-dlp")
        with open(stub, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(stub, 0o755)
        keys = ("PATH", "PYTHONPATH", "FAKE_YT_IMPORT_SLEEP", "FAKE_YT_EXTRACT_SLEEP", "FAKE_YT_MODE", "KINO_RESOLVE_IDLE")
        saved = {k: os.environ.get(k) for k in keys}
        os.environ["PATH"] = tmp.name + os.pathsep + os.environ.get("PATH", "")
        os.environ["PYTHONPATH"] = LIB + os.pathsep + FAKE_PKG
        os.environ["FAKE_YT_IMPORT_SLEEP"] = "1.0"
        os.environ["FAKE_YT_EXTRACT_SLEEP"] = "0.5"
        os.environ.pop("FAKE_YT_MODE", None)
        os.environ["KINO_RESOLVE_IDLE"] = "60"
        cfg = config.load("/nonexistent")
        # a link with expire, otherwise cached cannot be timed
        url = "https://www.example.invalid/watch?v=bench"
        try:
            res = bench_resolve.bench(url, cfg)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        print(f"\nbench (fake yt_dlp): cold={res['cold']:.3f} s warm={res['warm']:.3f} s cached={res['cached']:.4f} s")
        self.assertIsNotNone(res["cached"], "link without expiry: the cache would not work")
        self.assertLess(res["cached"], res["warm"])
        self.assertLess(res["warm"], res["cold"])
        self.assertIn(res["client"], ("default",))


if __name__ == "__main__":
    unittest.main()
