# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""The player by its IPC socket: find processes in /proc, stop, pid file, check for an old player.

The player is started through sudo/openvt, so kino cannot signal its root parents:
we find processes by the --input-ipc-server=<path> argument and touch only our own (our uid).
The /proc root can be overridden with KINO_PROC_ROOT (for tests).
"""
import json
import os
import signal
import socket
import time

from . import klog

PID_NAME = "kino-player.pid"
OLD_VO = "--vo=drm_omap"
OLD_IPC = "--input-ipc-server="


def proc_root():
    return klog.proc_root()


def _pids(root):
    try:
        names = os.listdir(root)
    except OSError:
        return []
    return [int(n) for n in names if n.isdigit()]


def _cmdline(root, pid):
    try:
        with open(os.path.join(root, str(pid), "cmdline"), "rb") as f:
            raw = f.read()
    except OSError:
        return None
    return [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]


def _stat_fields(root, pid):
    """Fields of /proc/pid/stat after the name: [state, ppid, ..., starttime]; None if missing."""
    try:
        with open(os.path.join(root, str(pid), "stat"), encoding="utf-8", errors="replace") as f:
            data = f.read()
    except OSError:
        return None
    rest = data[data.rfind(")") + 2:].split()
    return rest if len(rest) > 19 else None


def _starttime(root, pid):
    f = _stat_fields(root, pid)
    return f[19] if f else None


def _state(root, pid):
    f = _stat_fields(root, pid)
    return f[0] if f else None


def _owner_uid(root, pid):
    try:
        return os.stat(os.path.join(root, str(pid))).st_uid
    except OSError:
        return None


def find_players(ipc_path, root=None):
    """All pids that have the argument --input-ipc-server=<ipc_path> (including root wrappers)."""
    root = root or proc_root()
    want = "--input-ipc-server=" + ipc_path
    out = []
    for pid in _pids(root):
        argv = _cmdline(root, pid)
        if argv and want in argv:
            out.append(pid)
    return out


def own_players(ipc_path, root=None):
    """Our (our uid) live players: not zombies and not dead."""
    root = root or proc_root()
    uid = os.getuid()
    out = []
    for pid in find_players(ipc_path, root):
        if _owner_uid(root, pid) != uid:
            continue
        if _state(root, pid) in (None, "Z"):
            continue
        out.append(pid)
    return out


def send_quit(ipc_path):
    """IPC quit command to mpv; no reply expected."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        s.connect(ipc_path)
        s.sendall(b'{"command": ["quit"]}\n')
    except OSError:
        pass
    finally:
        s.close()


def _signal_pgid(pgid, sig):
    if pgid is None or pgid <= 1:
        return
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _signal_pids(pids, sig):
    for pid in pids:
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass


def _task_state(path):
    """State of one thread (state field of its stat) or None if the file is gone."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            data = f.read()
    except OSError:
        return None
    rest = data[data.rfind(")") + 2:].split()
    return rest[0] if rest else None


def _pid_alive(root, pid, starttime=None):
    """The process has not gone yet: /proc/pid exists and at least one thread is not in Z/X.

    An empty cmdline is not a sign of death (a process may be exiting and still hold files).
    A zombie leader with a live thread (D) is alive. If starttime is given and differs, the pid was reused.
    No task directory: look at /proc/pid/stat.
    """
    base = os.path.join(root, str(pid))
    if not os.path.isdir(base):
        return False
    if starttime is not None and _starttime(root, pid) != starttime:
        return False
    tdir = os.path.join(base, "task")
    try:
        tids = os.listdir(tdir)
    except OSError:
        tids = None
    if tids is None:
        st = _state(root, pid)
        return st is not None and st not in ("Z", "X")
    for tid in tids:
        st = _task_state(os.path.join(tdir, tid, "stat"))
        if st is not None and st not in ("Z", "X"):
            return True
    return False


def _group_pids(root, pgid):
    """Our processes of group pgid (pgrp field in stat)."""
    if pgid is None or pgid <= 1:
        return []
    uid = os.getuid()
    out = []
    for pid in _pids(root):
        f = _stat_fields(root, pid)
        if f and f[2].isdigit() and int(f[2]) == pgid and _owner_uid(root, pid) == uid:
            out.append(pid)
    return out


def _remember(seen, ipc_path, root, pgid, use_pidfile):
    """Remember every player pid seen: own_players, group pgid and (if use_pidfile)
    the pid from the pid file. use_pidfile only when this session started the player: otherwise the pid file
    may hold someone else's live player (an old one, refusal code 9), which must not be touched.

    seen: pid -> starttime (at first sighting).
    """
    found = own_players(ipc_path, root) if ipc_path else []
    found += _group_pids(root, pgid)
    rec = _read_pid() if use_pidfile else None
    if rec is not None and _starttime(root, rec[0]) == rec[1]:
        found.append(rec[0])
    for pid in found:
        if pid not in seen:
            seen[pid] = _starttime(root, pid)


def _alive(seen, root):
    return [pid for pid, st in seen.items() if _pid_alive(root, pid, st)]


def _wait_gone(seen, ipc_path, root, pgid, limit, use_pidfile):
    deadline = time.monotonic() + limit
    while True:
        _remember(seen, ipc_path, root, pgid, use_pidfile)
        if not _alive(seen, root):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def stop_player(ipc_path, pgid=None, root=None, quit_wait=2.0, term_wait=3.0, gone_wait=5.0, use_pidfile=False):
    """quit over IPC -> 2 s -> SIGTERM (group and pid) -> 3 s -> SIGKILL -> up to 5 s of waiting.

    Waiting and signals use the remembered pid set (see _remember/_pid_alive).
    use_pidfile=True: take the pid from the pid file into account (only for a player this session started).
    True: no player left. False: still alive after SIGKILL (logged).
    """
    root = root or proc_root()
    seen = {}
    _remember(seen, ipc_path, root, pgid, use_pidfile)
    if not _alive(seen, root):
        return True
    if ipc_path:
        send_quit(ipc_path)
    if _wait_gone(seen, ipc_path, root, pgid, quit_wait, use_pidfile):
        return True
    _remember(seen, ipc_path, root, pgid, use_pidfile)
    _signal_pgid(pgid, signal.SIGTERM)
    _signal_pids(_alive(seen, root), signal.SIGTERM)
    if _wait_gone(seen, ipc_path, root, pgid, term_wait, use_pidfile):
        return True
    _remember(seen, ipc_path, root, pgid, use_pidfile)
    _signal_pgid(pgid, signal.SIGKILL)
    _signal_pids(_alive(seen, root), signal.SIGKILL)
    if _wait_gone(seen, ipc_path, root, pgid, gone_wait, use_pidfile):
        return True
    left = _alive(seen, root)
    klog.write(f"player alive 5 s after SIGKILL: pid {left}")
    return False


def _rd():
    rd = os.environ.get("XDG_RUNTIME_DIR")
    if not rd or not os.path.isdir(rd):
        import tempfile
        rd = tempfile.gettempdir()
    return rd


def pid_path():
    return os.path.join(_rd(), PID_NAME)


def write_pid(pid, root=None):
    root = root or proc_root()
    st = _starttime(root, pid)
    if st is None:
        return False
    tmp = pid_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(f"{pid} {st}\n")
    os.replace(tmp, pid_path())
    return True


def remove_pid():
    try:
        os.unlink(pid_path())
    except OSError:
        pass


def _read_pid():
    try:
        with open(pid_path(), encoding="utf-8") as f:
            pid_s, st = f.read().split()
        return int(pid_s), st
    except (OSError, ValueError):
        return None


def old_player_alive(root=None):
    """An old player is still alive: the pid file points to a process with the same starttime (including Z/D),
    or there is a process with --vo=drm_omap or with the IPC option of a kino player in this runtime directory."""
    root = root or proc_root()
    rec = _read_pid()
    if rec is not None:
        pid, st = rec
        if _starttime(root, pid) == st and st is not None:
            return True
        remove_pid()
    rd = os.environ.get("XDG_RUNTIME_DIR")
    ours = f"{OLD_IPC}{os.path.join(rd, 'kino-mpv-')}" if rd else None
    for pid in _pids(root):
        argv = _cmdline(root, pid)
        if not argv:
            continue
        if OLD_VO in argv or (ours and any(a.startswith(ours) for a in argv)):
            return True
    return False
