# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""The "Opening video…" waiting window: start and close (no GTK in this module).

Exit code 10 of the window means cancel (button or close). No display: no window, only a notification.
KINO_WAIT_CMD: window command instead of the standard one (for tests).
"""
import os
import shlex
import subprocess
import sys

CANCEL_CODE = 10
WAITUI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "waitui.py")


def spawn(title=""):
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    env_cmd = os.environ.get("KINO_WAIT_CMD")
    cmd = shlex.split(env_cmd) if env_cmd else [sys.executable, WAITUI]
    if title:
        cmd += ["--title", title]
    try:
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return None


def close(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    except OSError:
        pass
