#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""mpv stub for tests: an IPC socket and behaviour by FAKE_MODE.

FAKE_MODE: normal-exit | crash | never-start | hang-after-start | run-forever
FAKE_RUN_SECS (1), FAKE_POS_BASE (0), FAKE_DURATION (3600),
FAKE_ARGV_LOG: file the argv JSON is appended to; FAKE_PID_FILE: where the pid is written.
FAKE_CMD_LOG: file each IPC command is appended to as JSON.
FAKE_CMD_TIMES: file a line "<monotonic time of receipt> <command JSON>" is appended to for each command.
FAKE_EXIT_AFTER_POLLS=N: exit 0 after the N-th time-pos request is answered (does not depend on start-up time).
FAKE_IGNORE_QUIT=1: quit does not end it; FAKE_IGNORE_TERM=1: SIGTERM is ignored.
FAKE_FREEZE_TIME=1: time-pos does not grow after the start.
FAKE_PAUSE=1: pause=true; FAKE_CACHE=1: paused-for-cache=true.
FAKE_PAUSE_AFTER_AIDNO=a:b: pause=true and time stands from a to b seconds after the first aid=no command.
FAKE_FREEZE_AFTER=N: time stops once it has run N seconds since the first time-pos request (the player has
then surely seen it move, however late it asks); FAKE_UNFREEZE=aidno|seek|never:
what restarts it: the aid=no command, a seek, or never. Sound stops with the video.
FAKE_AID_FAIL=N: the first N aid=<track> commands do not open sound (aid stays false, as with -16).
FAKE_AUDIO_FROZEN=1: audio-pts stays at 0.5 (otherwise grows with time); FAKE_NO_AUDIO=1: audio-pts = null.
FAKE_NO_TRACK=1: the file has no audio track: aid = false.
FAKE_NO_DEVICE=1: the file has a track but the output does not open: aid = false, track-list has audio.
FAKE_EXIT_CODE=N: exit code of normal-exit, of quit and of FAKE_EXIT_AFTER_POLLS (0).
FAKE_MPV_LOG=text: written to the --log-file path when the stub starts.
"""
import json
import os
import select
import signal
import socket
import sys
import time


def _env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


def _flag(name):
    return os.environ.get(name, "") == "1"


def _pause_window():
    raw = os.environ.get("FAKE_PAUSE_AFTER_AIDNO", "")
    if ":" not in raw:
        return None
    a, b = raw.split(":", 1)
    return float(a), float(b)


def _write_pid(path):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    os.replace(tmp, path)


def _answer(cmd, base, duration, st):
    """(has_data, data) for get_property; other commands get an empty success."""
    if cmd[:2] == ["get_property", "time-pos"]:
        return True, base + (0.0 if _flag("FAKE_FREEZE_TIME") else st["clock"])
    if cmd[:2] == ["get_property", "duration"]:
        return True, duration
    if cmd[:2] == ["get_property", "pause"]:
        return True, _flag("FAKE_PAUSE") or st["paused"]
    if cmd[:2] == ["get_property", "paused-for-cache"]:
        return True, _flag("FAKE_CACHE")
    if cmd[:2] == ["get_property", "aid"]:
        return True, st["aid"]
    if cmd[:2] == ["get_property", "track-list"]:
        return True, [{"type": "video"}] + ([] if _flag("FAKE_NO_TRACK") else [{"type": "audio"}])
    if cmd[:2] == ["get_property", "audio-pts"]:
        if _flag("FAKE_NO_AUDIO"):
            return True, None
        if _flag("FAKE_AUDIO_FROZEN"):
            return True, 0.5
        return True, base + st["clock"]
    return False, None


def _command(cmd, st, base):
    """Side effects of commands: aid, seek, unfreezing."""
    if cmd[:2] == ["set_property", "aid"]:
        if cmd[2] == "no":
            st["aid"] = "no"
            if os.environ.get("FAKE_UNFREEZE") == "aidno":
                st["frozen"] = False
        elif st["aid_fail"] > 0:
            st["aid_fail"] -= 1
            st["aid"] = False
        else:
            st["aid"] = 1
    if cmd[:1] == ["seek"] and os.environ.get("FAKE_UNFREEZE") == "seek":
        st["frozen"] = False
        st["clock"] = float(cmd[1]) - base


def main(argv):
    ipc_path = None
    for a in argv:
        if a.startswith("--input-ipc-server="):
            ipc_path = a.split("=", 1)[1]
    mode = os.environ.get("FAKE_MODE", "normal-exit")
    run_secs = _env_float("FAKE_RUN_SECS", 1)
    base = _env_float("FAKE_POS_BASE", 0)
    duration = _env_float("FAKE_DURATION", 3600)
    freeze_after = _env_float("FAKE_FREEZE_AFTER", -1)
    window = _pause_window()
    code = int(os.environ.get("FAKE_EXIT_CODE", "0") or 0)
    st = {"aid": False if _flag("FAKE_NO_TRACK") or _flag("FAKE_NO_DEVICE") else 1, "clock": 0.0, "frozen": False,
          "frozen_done": False, "paused": False,
          "aid_fail": int(os.environ.get("FAKE_AID_FAIL", "0") or 0)}
    if _flag("FAKE_IGNORE_TERM"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)

    for a in argv:
        if a.startswith("--log-file=") and os.environ.get("FAKE_MPV_LOG"):
            with open(a.split("=", 1)[1], "w", encoding="utf-8") as f:
                f.write(os.environ["FAKE_MPV_LOG"] + "\n")
    log = os.environ.get("FAKE_ARGV_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(argv) + "\n")
    pid_file = os.environ.get("FAKE_PID_FILE")
    if pid_file:
        _write_pid(pid_file)

    if mode == "never-start" or not ipc_path:
        time.sleep(3600)
        return 0

    if os.path.exists(ipc_path):
        os.unlink(ipc_path)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(ipc_path)
    srv.listen(4)
    conns = []
    t0 = time.monotonic()
    last = t0
    cmd_log = os.environ.get("FAKE_CMD_LOG")
    cmd_times = os.environ.get("FAKE_CMD_TIMES")
    exit_polls = int(os.environ.get("FAKE_EXIT_AFTER_POLLS", "0") or 0)
    polls = 0
    first_poll = None  # clock value at the first time-pos request
    aid_no_at = None
    while True:
        now = time.monotonic()
        el = now - t0
        dt, last = now - last, now
        since = None if aid_no_at is None else now - aid_no_at
        st["paused"] = bool(window and since is not None and window[0] <= since < window[1])
        if not st["frozen"] and not st["paused"]:
            st["clock"] += dt
        if freeze_after >= 0 and not st["frozen_done"] and first_poll is not None \
                and st["clock"] - first_poll >= freeze_after:
            st["frozen_done"] = True
            st["frozen"] = True
            st["clock"] = first_poll + freeze_after
        if mode == "normal-exit" and el >= run_secs:
            return code
        if mode == "crash" and el >= run_secs:
            return 3
        if mode == "hang-after-start" and el >= run_secs:
            time.sleep(3600)
        r, _, _ = select.select([srv] + conns, [], [], 0.05)
        for s in r:
            if s is srv:
                c, _ = srv.accept()
                conns.append(c)
                continue
            try:
                data = s.recv(65536)
            except OSError:
                data = b""
            if not data:
                conns.remove(s)
                s.close()
                continue
            for line in data.split(b"\n"):
                if not line.strip():
                    continue
                req = json.loads(line.decode("utf-8"))
                cmd = req.get("command", [])
                rid = req.get("request_id")
                if cmd_log:
                    with open(cmd_log, "a", encoding="utf-8") as f:
                        f.write(json.dumps(cmd) + "\n")
                got = time.monotonic()
                if cmd_times:
                    with open(cmd_times, "a", encoding="utf-8") as f:
                        f.write("%.3f %s\n" % (got, json.dumps(cmd)))
                if aid_no_at is None and cmd == ["set_property", "aid", "no"]:
                    aid_no_at = got
                time_poll = cmd[:2] == ["get_property", "time-pos"]
                if time_poll and first_poll is None:
                    first_poll = st["clock"]
                _command(cmd, st, base)
                has, val = _answer(cmd, base, duration, st)
                resp = {"request_id": rid, "error": "success"}
                if has:
                    resp["data"] = val
                payload = json.dumps({"event": "property-change", "name": "stub"}) + "\n" + json.dumps(resp) + "\n"
                try:
                    s.sendall(payload.encode("utf-8"))
                except OSError:
                    pass
                polls += time_poll
                if exit_polls and polls >= exit_polls:
                    return code
                if cmd[:1] == ["quit"] and not _flag("FAKE_IGNORE_QUIT"):
                    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
