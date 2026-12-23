# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Watchdog: a separate process. If kino dies without "ok", it kills the player group and runs vt leave.

The parent writes lines to stdin: "pgid N" and "ok". The watchdog ignores SIGTERM/SIGINT/SIGHUP.
Run: python -m kinolib.watchdog '<json of the leave command>' <player ipc path> with PYTHONPATH=<lib>.
EOF without "ok": the player is stopped by its IPC path (as in session), then vt leave, then a phoc check in the log.
"""
import json
import os
import select
import shutil
import signal
import subprocess
import sys

from . import klog
from . import player

LIB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Watchdog:
    """kino's side."""

    def __init__(self, proc):
        self._p = proc

    def pgid(self, pgid):
        self._write(f"pgid {int(pgid)}\n")

    def inhibit(self, pid):
        self._write(f"inhibit {int(pid)}\n")

    def release(self, pid):
        self._write(f"release {int(pid)}\n")

    def ok(self):
        self._write("ok\n")
        try:
            self._p.stdin.close()
        except OSError:
            pass
        try:
            self._p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self._p.kill()
            self._p.wait()

    def _write(self, text):
        try:
            self._p.stdin.write(text.encode("utf-8"))
            self._p.stdin.flush()
        except (OSError, ValueError):
            pass


READY_WAIT = 10.0


def _spawn(argv, env):
    """Start the watchdog and wait for the "ready" line. Watchdog or None (timed out)."""
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env,
                            start_new_session=True)
    ready = False
    try:
        r, _, _ = select.select([proc.stdout], [], [], READY_WAIT)
        if r:
            ready = proc.stdout.readline().strip() == b"ready"
    except (OSError, ValueError):
        ready = False
    if not ready:
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        return None
    proc.stdout.close()
    return Watchdog(proc)


def start(leave_cmd, ipc_path):
    """Watchdog outside kino's cgroup (systemd-run --scope), otherwise a direct start. Always returns a Watchdog."""
    env = dict(os.environ)
    old = env.get("PYTHONPATH")
    env["PYTHONPATH"] = LIB_DIR + (os.pathsep + old if old else "")
    tail = [sys.executable, "-m", "kinolib.watchdog", json.dumps(leave_cmd or []), ipc_path]
    if not os.environ.get("KINO_NO_SYSTEMD") and shutil.which("systemd-run"):
        argv = ["systemd-run", "--user", "--scope", "--quiet", "--collect", "--"] + tail
        try:
            wd = _spawn(argv, env)
        except OSError:
            wd = None
        if wd is not None:
            return wd
    wd = _spawn(tail, env)
    if wd is None:
        # without "ready" the watchdog is still started directly; kino carries on as before
        proc = subprocess.Popen(tail, stdin=subprocess.PIPE, env=env, start_new_session=True)
        return Watchdog(proc)
    return wd


def _detach_stdio():
    """After ready the watchdog does not depend on kino's stdout/stderr: everything goes to /dev/null."""
    fd = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(fd, 1)
        os.dup2(fd, 2)
    finally:
        os.close(fd)


def _kill_inhibitors(pids):
    """Release idle inhibitors kino did not release (processes in their own sessions)."""
    for pid in pids:
        if pid > 1:
            try:
                os.killpg(pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass


def _leave(leave):
    """vt leave: up to 3 attempts; a failure must not skip giving the screen back."""
    if not leave:
        return
    ok = False
    for _ in range(3):
        try:
            ok = subprocess.run(leave, stdin=subprocess.DEVNULL, timeout=20).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        if ok:
            break
    try:
        klog.write(f"watchdog: vt leave: {'ok' if ok else 'error'}; phoc {'alive' if klog.phoc_alive() else 'dead'}")
    except Exception:
        pass


def main(argv):
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, signal.SIG_IGN)
    leave = json.loads(argv[0]) if argv else []
    ipc_path = argv[1] if len(argv) > 1 else ""
    sys.stdout.write("ready\n")
    sys.stdout.flush()
    _detach_stdio()
    pgid = None
    inhibitors = set()
    for raw in sys.stdin.buffer:
        parts = raw.decode("utf-8", "replace").split()
        if len(parts) == 2 and parts[0] == "pgid" and parts[1].isdigit():
            pgid = int(parts[1])
        elif len(parts) == 2 and parts[0] == "inhibit" and parts[1].isdigit():
            inhibitors.add(int(parts[1]))
        elif len(parts) == 2 and parts[0] == "release" and parts[1].isdigit():
            inhibitors.discard(int(parts[1]))
        elif parts == ["ok"]:
            return 0
    # EOF without "ok": kino was killed. vt leave always runs, even if stopping the player failed.
    try:
        _kill_inhibitors(inhibitors)
    except Exception:
        pass
    try:
        klog.write("watchdog: kino died without ok, stopping the player")
        player.stop_player(ipc_path, pgid=pgid if pgid is not None and pgid > 1 else None)
    except Exception as e:
        try:
            klog.write(f"watchdog: stopping the player: {e}")
        except Exception:
            pass
    finally:
        _leave(leave)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
