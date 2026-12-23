#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""All tests tests/test_*.py in parallel: each test is its own subprocess with its own TMPDIR and XDG_*.

Run: python3 tests/run.py [module ...]. Prints the number of tests and time per module, a total,
and failed tests with the tail of their output. Exit code 1 if anything failed.
"""
import concurrent.futures
import glob
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SUB_DIRS = ("tmp", "run", "state", "cache", "config")
# the slowest modules first, so the tail does not stretch the run
SLOW_FIRST = ("test_install", "test_session", "test_stall_audio", "test_urlcache_wait", "test_ytapp",
              "test_player", "test_resolved")


def modules(names=None):
    found = sorted(os.path.basename(p)[:-3] for p in glob.glob(os.path.join(HERE, "test_*.py")))
    if names:
        return [n for n in found if n in names or n + ".py" in names]
    return found


def test_ids(mod):
    """Test ids of a module (import without running)."""
    sys.path.insert(0, REPO)
    suite = unittest.TestLoader().loadTestsFromName(f"tests.{mod}")
    out = []

    def walk(s):
        for t in s:
            if isinstance(t, unittest.TestSuite):
                walk(t)
            else:
                out.append(t.id())
    walk(suite)
    return out


def clean_env(root):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("KINO_", "FAKE_", "XDG_", "TMPDIR"))}
    env.update({
        "TMPDIR": os.path.join(root, "tmp"),
        "XDG_RUNTIME_DIR": os.path.join(root, "run"),
        "XDG_STATE_HOME": os.path.join(root, "state"),
        "XDG_CACHE_HOME": os.path.join(root, "cache"),
        "XDG_CONFIG_HOME": os.path.join(root, "config"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "LC_ALL": "C.UTF-8",
        # no test goes outside: links to reserved names (the page probe) hit a closed local proxy
        "http_proxy": "http://127.0.0.1:9",
        "https_proxy": "http://127.0.0.1:9",
        "no_proxy": "127.0.0.1,localhost",
    })
    return env


def run_one(test_id, base, index):
    root = os.path.join(base, str(index))
    for d in SUB_DIRS:
        os.makedirs(os.path.join(root, d), exist_ok=True)
    t = time.monotonic()
    try:
        r = subprocess.run([sys.executable, "-m", "unittest", test_id], cwd=REPO, env=clean_env(root),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                           timeout=600)
        out, rc = r.stdout + r.stderr, r.returncode
    except subprocess.TimeoutExpired:
        out, rc = "test timeout (600 s)", 124
    return {"id": test_id, "rc": rc, "out": out, "sec": time.monotonic() - t}


def main(argv):
    mods = modules([a for a in argv if not a.startswith("-")] or None)
    if not mods:
        print("no test modules", file=sys.stderr)
        return 2
    ids = []
    for m in sorted(mods, key=lambda m: (m not in SLOW_FIRST, SLOW_FIRST.index(m) if m in SLOW_FIRST else 0)):
        ids += test_ids(m)
    base = tempfile.mkdtemp(prefix="kino-tests-")
    jobs = max(8, 3 * (os.cpu_count() or 4))
    t0 = time.monotonic()
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
            results = list(ex.map(lambda p: run_one(p[1], base, p[0]), enumerate(ids)))
    finally:
        shutil.rmtree(base, ignore_errors=True)
    wall = time.monotonic() - t0
    per_mod = {}
    for r in results:
        mod = r["id"].split(".")[1]
        cnt, bad = per_mod.get(mod, (0, 0))
        per_mod[mod] = (cnt + 1, bad + (1 if r["rc"] != 0 else 0))
    for mod in sorted(per_mod):
        cnt, bad = per_mod[mod]
        print(f"{mod:<28} tests {cnt:>3}  failed {bad}")
    failed = [r for r in results if r["rc"] != 0]
    for r in failed:
        print(f"\n=== FAILURE {r['id']} ===")
        lines = [ln for ln in r["out"].splitlines() if ln.strip()]
        for ln in lines[-12:]:
            print(ln[:300])
    print("\nSlowest:")
    for r in sorted(results, key=lambda r: -r["sec"])[:8]:
        print(f"  {r['sec']:6.1f} s  {r['id']}")
    print(f"\nTotal tests: {len(results)}, failed: {len(failed)}, time: {wall:.1f} s, parallel: {jobs}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
