#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Resolve timing: cold (service not running), warm (service running, link cache not involved),
cached (hit in the link cache). Prints seconds.

Usage: python3 tests/bench_resolve.py <url>   (yt_dlp must be available to this python)
The client starts the service (KINO_NO_SYSTEMD=1) with its own XDG_RUNTIME_DIR; processes are killed afterwards.
"""
import os
import shutil
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import config, resolve, urlcache  # noqa: E402


def kill_services(rd):
    """Kill kinolib.resolved processes started with this XDG_RUNTIME_DIR."""
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/cmdline", "rb") as f:
                if b"kinolib.resolved" not in f.read():
                    continue
            with open(f"/proc/{name}/environ", "rb") as f:
                if (b"XDG_RUNTIME_DIR=" + rd.encode()) in f.read().split(b"\0"):
                    os.kill(int(name), 9)
        except OSError:
            continue


def bench(url, cfg=None):
    """dict: cold, warm, cached (seconds; cached None: the link has no expiry and is not cached)."""
    cfg = cfg or config.load()
    cfg.resolve_service = True
    tmp = tempfile.mkdtemp(prefix="kino-bench-")
    rd = os.path.join(tmp, "run")
    os.makedirs(rd)
    cache = os.path.join(tmp, "urls.json")
    saved = {k: os.environ.get(k) for k in ("XDG_RUNTIME_DIR", "KINO_NO_SYSTEMD")}
    os.environ["XDG_RUNTIME_DIR"] = rd
    os.environ["KINO_NO_SYSTEMD"] = "1"
    out = {"cold": None, "warm": None, "cached": None, "client": None}
    try:
        t = time.monotonic()
        media = resolve.resolve(url, cfg)
        out["cold"] = time.monotonic() - t
        out["client"] = media.client or "default"
        t = time.monotonic()
        resolve.resolve(url, cfg)
        out["warm"] = time.monotonic() - t
        fmt = resolve.format_string(cfg.max_height, cfg.max_fps)
        key = urlcache.make_key(url, fmt, None)
        if urlcache.put(key, media, cache):
            t = time.monotonic()
            urlcache.get(key, cache)
            out["cached"] = time.monotonic() - t
    finally:
        kill_services(rd)
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def main(argv):
    if len(argv) != 1:
        print("usage: bench_resolve.py <url>", file=sys.stderr)
        return 2
    try:
        res = bench(argv[0])
    except resolve.ResolveError as e:
        print(f"error: {e}")
        return 1
    print(f"client: {res['client']}")
    for k in ("cold", "warm", "cached"):
        v = res[k]
        print(f"{k}: {'none (link has no expiry)' if v is None else f'{v:.3f} s'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
