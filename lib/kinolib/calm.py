# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Yield the CPU from Firefox while a video is resolved and shown.

Firefox units of systemd --user (cgroup v2) get CPUWeight=1 inside quiet_browser(),
the old value is restored on exit. Old values are written to $XDG_RUNTIME_DIR/kino-calm.json,
so that the next run restores them after SIGKILL. Any error is one line in klog and never blocks the video.
"""
import json
import os
import signal
import subprocess
from contextlib import contextmanager

from . import klog
from . import session

BROWSERS = ("firefox", "firefox-esr", "firefox-bin")
LOW_WEIGHT = 1
TIMEOUT = 3
STATE_NAME = "kino-calm.json"


def _skip(unit):
    return (unit.startswith("kino") or unit == "init.scope" or unit.startswith("session-")
            or "phosh" in unit or "gnome-session" in unit or unit.startswith("dbus"))


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def units(root=None, uid=None):
    """Sorted list of user@<uid>.service units that contain firefox."""
    root = root or klog.proc_root()
    uid = os.getuid() if uid is None else uid
    marker = f"user@{uid}.service"
    found = set()
    try:  # kino inside Firefox's group (started without systemd-run): do not throttle ourselves
        own = _read(os.path.join(root, str(os.getpid()), "cgroup")).strip()
    except OSError:
        own = None
    for name in os.listdir(root):
        if not name.isdigit():
            continue
        try:
            comm = _read(os.path.join(root, name, "comm")).strip()
            if comm not in BROWSERS:
                continue
            cgroup = _read(os.path.join(root, name, "cgroup"))
        except OSError:
            continue
        if cgroup.strip() == own:
            continue
        path = None
        for line in cgroup.splitlines():
            if line.startswith("0::"):
                path = line[3:]
                break
        if not path:
            continue
        parts = [p for p in path.split("/") if p]
        if marker not in parts:
            continue
        inside = parts[parts.index(marker) + 1:]
        cands = [p for p in inside if p.endswith((".scope", ".service"))]
        if not cands or _skip(cands[-1]):
            continue
        found.add(cands[-1])
    return sorted(found)


def _run(args):
    """systemctl --user; return stdout. Error or timeout raises."""
    proc = subprocess.run(["systemctl", "--user", *args], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=TIMEOUT)
    if proc.returncode != 0:
        raise RuntimeError(f"systemctl --user {args[0]}: code {proc.returncode}: {proc.stderr.strip()}")
    return proc.stdout


def _get_weight(unit):
    out = _run(["show", "-p", "CPUWeight", "--value", unit]).strip()
    return None if out in ("", "[not set]") else out


def _set_weight(unit, value):
    _run(["set-property", "--runtime", unit, f"CPUWeight={'' if value is None else value}"])


def _state_path():
    rd = os.environ.get("XDG_RUNTIME_DIR")
    return os.path.join(rd, STATE_NAME) if rd else None


def _write_state(saved):
    path = _state_path()
    if path is None:
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"units": saved}, f)


def _drop_state():
    path = _state_path()
    if path is None:
        return
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _restore(saved):
    for unit, prev in saved.items():
        try:
            _set_weight(unit, prev)
        except Exception as e:
            klog.write(f"calm: {unit}: CPUWeight not restored: {e}")
    _drop_state()


def _recover():
    """A file left by the previous run (kino got SIGKILL): restore the weights from it."""
    path = _state_path()
    if path is None or not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        saved = data.get("units", {}) if isinstance(data, dict) else {}
        klog.write(f"calm: restoring {len(saved)} unit(s) from the previous run")
        _restore({k: v for k, v in saved.items() if isinstance(k, str)})
    except Exception as e:
        klog.write(f"calm: previous run file not parsed: {e}")
    _drop_state()


def _lower(root, uid):
    saved = {}
    for unit in units(root, uid):
        try:
            saved[unit] = _get_weight(unit)
        except Exception as e:
            klog.write(f"calm: {unit}: CPUWeight not read: {e}")
    if not saved:
        return saved
    try:
        _write_state(saved)
    except OSError as e:
        klog.write(f"calm: state file not written: {e}")
    lowered = {}
    for unit, prev in saved.items():
        try:
            _set_weight(unit, LOW_WEIGHT)
            lowered[unit] = prev
        except Exception as e:
            klog.write(f"calm: {unit}: CPUWeight not lowered: {e}")
    if lowered:
        klog.write(f"calm: CPUWeight={LOW_WEIGHT} for {', '.join(sorted(lowered))}")
    return lowered


def _install_signals():
    """Same handler as session.run_session: SIGTERM/SIGINT/SIGHUP -> _Stop."""
    old = {}
    try:
        for s in session._SIGNALS:
            old[s] = signal.signal(s, session._raise_stop)
    except ValueError:  # not the main thread
        for s, h in old.items():
            signal.signal(s, h)
        return {}
    return old


@contextmanager
def quiet_browser(root=None, uid=None):
    try:
        _recover()
    except Exception as e:
        klog.write(f"calm: recovery: {e}")
    saved = {}
    old = _install_signals()
    try:
        try:
            saved = _lower(root, uid)
        except Exception as e:
            klog.write(f"calm: error: {e}")
        yield
    finally:
        if old:
            session._ignore_signals()
        try:
            _restore(saved)
        except Exception as e:
            klog.write(f"calm: restore: {e}")
        for s, h in old.items():
            signal.signal(s, h)
