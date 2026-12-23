# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Cancel in the kinolib.resolved service: the client left, so the work is not done (queued)
or the service restarts (running longer than ABANDON_GRACE). Extractor and abort are replaced, no network."""
import os
import socket
import sys
import threading
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(REPO, "lib")
sys.path.insert(0, LIB)

from kinolib import resolved  # noqa: E402


class FakeExtractor:
    """url 'blocked' waits for gate (up to 10 s), 'sleep1' sleeps 1 s, others return at once."""

    def __init__(self):
        self.gate = threading.Event()
        self.calls = []

    def extract(self, url, argv):
        self.calls.append(url)
        if url == "blocked":
            self.gate.wait(10)
        elif url == "sleep1":
            time.sleep(1.0)
        return {"title": url}


class CancelTest(unittest.TestCase):
    def setUp(self):
        self.svc = resolved.Service(900)
        self.svc.extractor = FakeExtractor()
        self.aborts = []
        self.svc.abort = lambda: self.aborts.append(time.monotonic())
        threading.Thread(target=self.svc.worker, daemon=True).start()
        self.pairs = []

    def tearDown(self):
        self.svc.extractor.gate.set()
        for a, b in self.pairs:
            for s in (a, b):
                try:
                    s.close()
                except OSError:
                    pass

    def pair(self, peer_alive=True):
        """(server end, client end). The client is closed if peer_alive=False."""
        a, b = socket.socketpair()
        self.pairs.append((a, b))
        if not peer_alive:
            b.close()
        return a

    def req(self, url):
        return {"cmd": "resolve", "url": url, "format": "best"}

    def test_gone_while_queued_is_not_run(self):
        blocker = {}
        t1 = threading.Thread(target=lambda: blocker.update(r=self.svc.dispatch(self.req("blocked"), self.pair())))
        t1.start()
        time.sleep(0.1)  # 'blocked' has taken the worker thread
        gone = {}
        t2 = threading.Thread(target=lambda: gone.update(r=self.svc.dispatch(self.req("queued"), self.pair(False))))
        t2.start()
        t2.join(5)
        self.assertEqual(gone.get("r"), {"ok": False, "error": "client gone"})
        self.svc.extractor.gate.set()
        t1.join(5)
        start = time.monotonic()
        r3 = self.svc.dispatch(self.req("quick"), self.pair())
        self.assertLess(time.monotonic() - start, 3.0)
        self.assertEqual(r3, {"ok": True, "info": {"title": "quick"}})
        self.assertNotIn("queued", self.svc.extractor.calls)
        self.assertEqual(self.aborts, [])

    def test_gone_while_running_finishes_in_grace_no_abort(self):
        start = time.monotonic()
        r = self.svc.dispatch(self.req("sleep1"), self.pair(False))
        self.assertEqual(r, {"ok": False, "error": "client gone"})
        self.assertLess(time.monotonic() - start, 3.5)
        self.assertEqual(self.svc.extractor.calls, ["sleep1"])
        self.assertEqual(self.aborts, [])

    def test_gone_while_running_long_aborts_once(self):
        start = time.monotonic()
        r = self.svc.dispatch(self.req("blocked"), self.pair(False))
        self.assertEqual(r, {"ok": False, "error": "client gone"})
        self.assertEqual(len(self.aborts), 1)
        self.assertLessEqual(self.aborts[0] - start, 3.5)

    def test_client_on_place_gets_reply(self):
        conn = self.pair(True)
        r = self.svc.dispatch(self.req("quick"), conn)
        self.assertEqual(r, {"ok": True, "info": {"title": "quick"}})
        self.assertEqual(self.aborts, [])

    def test_peer_gone_detection(self):
        a, b = socket.socketpair()
        self.pairs.append((a, b))
        a.settimeout(30)
        self.assertFalse(resolved._peer_gone(a))
        b.sendall(b"x")  # there is data, but the connection is in place
        self.assertFalse(resolved._peer_gone(a))
        self.assertEqual(a.recv(1), b"x")
        b.close()
        self.assertTrue(resolved._peer_gone(a))


if __name__ == "__main__":
    unittest.main()
