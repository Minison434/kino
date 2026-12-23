# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""kino log: $XDG_STATE_HOME/kino/kino.log, at most 200 KB (old part is cut off)."""
import os
import time

from . import state

LIMIT = 200 * 1024
KEEP = 100 * 1024


def path():
    return os.path.join(state.state_dir(), "kino.log")


def write(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg + "\n"
    try:
        os.makedirs(state.state_dir(), exist_ok=True)
        p = path()
        with open(p, "a", encoding="utf-8") as f:
            f.write(line)
        if os.path.getsize(p) > LIMIT:
            with open(p, "rb") as f:
                f.seek(-KEEP, os.SEEK_END)
                tail = f.read()
            nl = tail.find(b"\n")
            if nl >= 0:
                tail = tail[nl + 1:]
            with open(p, "wb") as f:
                f.write(tail)
    except OSError:
        pass


def phoc_alive(root=None):
    """Is there a process with comm == phoc (the Phosh compositor)."""
    root = root or proc_root()
    try:
        entries = os.listdir(root)
    except OSError:
        return False
    for name in entries:
        if not name.isdigit():
            continue
        try:
            with open(os.path.join(root, name, "comm"), encoding="utf-8", errors="replace") as f:
                if f.read().strip() == "phoc":
                    return True
        except OSError:
            continue
    return False


def proc_root():
    return os.environ.get("KINO_PROC_ROOT") or "/proc"
