# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Playback session: VT enter, player in its own group, IPC monitoring, guaranteed cleanup.

The screen is always given back: vt leave and player stop are in finally.
"""
import glob
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time

import shlex

from . import audio as audio_mod
from . import inhibit as inhibit_mod
from . import klog
from . import player
from . import state
from . import watchdog
from .i18n import tr
from .resolve import build_player_cmd

POLL_FAST = 0.05
POLL_PROP = 1.0
SAVE_EVERY = 10.0
VT_TIMEOUT = 15
_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


class _Stop(Exception):
    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


def _raise_stop(signum, frame):
    raise _Stop(signum)


def _ignore_signals():
    for s in _SIGNALS:
        signal.signal(s, signal.SIG_IGN)


class MpvIPC:
    """mpv JSON IPC client (unix socket)."""

    def __init__(self, path):
        self.path = path
        self.sock = None
        self.buf = b""
        self._rid = 0

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.5)
        try:
            s.connect(self.path)
        except OSError:
            s.close()
            return False
        self.sock = s
        self.buf = b""
        return True

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None
        self.buf = b""

    def command(self, args, timeout=1.0):
        """Reply with our request_id (dict) or None if there was none within timeout."""
        if self.sock is None and not self.connect():
            return None
        self._rid += 1
        rid = self._rid
        try:
            self.sock.sendall((json.dumps({"command": args, "request_id": rid}) + "\n").encode("utf-8"))
        except OSError:
            self.close()
            return None
        deadline = time.monotonic() + timeout
        while True:
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                try:
                    msg = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("request_id") == rid and "error" in msg:
                    return msg
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                return None
            except OSError:
                self.close()
                return None
            if not chunk:
                self.close()
                return None
            self.buf += chunk

    def get(self, prop):
        r = self.command(["get_property", prop])
        if r is None or r.get("error") != "success":
            return None
        return r.get("data")


def _numval(resp):
    if resp is None or resp.get("error") != "success":
        return None
    d = resp.get("data")
    if isinstance(d, (int, float)) and not isinstance(d, bool):
        return float(d)
    return None


def _log_path():
    d = state.state_dir()
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "player.log")


def _mpv_log_path():
    """mpv's own log: under openvt its output goes to VT8 and never reaches player.log."""
    return os.path.join(state.state_dir(), "mpv.log")


def _player_tail(lines=6):
    """Last mpv errors and warnings in one line, without URLs: why the player crashed."""
    keep = []
    for path, pat in ((_mpv_log_path(), r"\[\s*[\d.]+\]\[[efw]\]"), (_log_path(), r"(?!\s*(\(|AV?:|V:))")):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()[-60000:].replace("\r", "\n")
        except OSError:
            continue
        keep += [x.strip() for x in text.split("\n") if x.strip() and re.match(pat, x)][-lines:]
    text = re.sub(r"https?://\S+", "<url>", " | ".join(keep))
    # URLs without a scheme (videoplayback?expire=...&ip=...): a space-free chunk with a long query string
    text = re.sub(r"\S+\?\S{41,}", "<url>", text)
    return text[:600] or "log is empty"


def _forbidden():
    """True if mpv's log of this run has an HTTP 403 from the server."""
    try:
        with open(_mpv_log_path(), encoding="utf-8", errors="replace") as f:
            return "HTTP error 403" in f.read()[-60000:]
    except OSError:
        return False


def _ipc_path():
    rd = os.environ.get("XDG_RUNTIME_DIR")
    if not rd or not os.path.isdir(rd):
        rd = tempfile.gettempdir()
    path = os.path.join(rd, f"kino-mpv-{os.getpid()}.sock")
    try:
        os.unlink(path)
    except OSError:
        pass
    return path


def _vt(cmd, what):
    try:
        r = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=VT_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError) as e:
        print(f"kino: vt {what}: {e}", file=sys.stderr)
        return False
    if r.returncode != 0:
        print(f"kino: vt {what}: code {r.returncode} {r.stderr.strip()}", file=sys.stderr)
        return False
    return True


def _save(key, track):
    try:
        state.save(key, track["pos"], track["dur"])
    except OSError as e:
        print(f"kino: position not saved: {e}", file=sys.stderr)


AUDIO_WAIT = 5.0          # sound: video runs, audio-pts unchanged for this many seconds -> aid=no
AUDIO_TAIL = 5.0          # sound is not checked in the last seconds of a file
SEEK_JUMP = 3.0           # a time-pos jump larger than this is a seek
ADVANCING = 2.0           # time-pos changed within the last 2 s: video is running
_NOVAL = object()


def _bool_prop(ipc, prop):
    return ipc.get(prop) is True


def _aid_off(ipc):
    aid = ipc.get("aid")
    return aid is False or aid == "no"


def _no_sound(ipc, track):
    """mpv has no sound track selected: say whether the file has none or the output could not be opened."""
    tracks = ipc.get("track-list")
    if isinstance(tracks, list) and any(isinstance(t, dict) and t.get("type") == "audio" for t in tracks):
        track["no_output"] = True
        ipc.command(["show-text", audio_mod.NO_DEVICE, 4000], timeout=0.5)
        klog.write("no sound: the audio output did not open")
        return
    ipc.command(["show-text", audio_mod.NO_TRACK, 4000], timeout=0.5)
    klog.write("no sound: this video has no audio track")


AUDIO_INIT_ERROR = "audio output initialization failed"
END_QUIT = "3"  # reasons in mpv's "finished playback, <error> (reason N)" line
END_ERROR = "4"


def _audio_only_exit(track, quit_requested):
    """mpv exits with code 2 when the audio output did not open. "end"/"quit": nothing else went wrong and the
    video was played to the end / closed by the user. None: a real error."""
    try:
        with open(_mpv_log_path(), encoding="utf-8", errors="replace") as f:
            tail = f.read()[-60000:]
    except OSError:
        tail = ""
    ends = re.findall(r"finished playback, (.*?) \(reason (\d+)\)", tail)
    error, reason = ends[-1] if ends else (None, None)
    if not (track.get("no_output") or error == AUDIO_INIT_ERROR or "Could not open/initialize audio device" in tail):
        return None
    if quit_requested or reason == END_QUIT:
        return "quit"
    if reason == END_ERROR and error != AUDIO_INIT_ERROR:
        return None
    pos, dur = track.get("pos"), track.get("dur")
    if "video EOF reached" in tail or (pos is not None and dur is not None and pos >= dur - AUDIO_TAIL):
        return "end"
    return None


RECOVER_MAX = 3            # recoveries of frozen video per session
RECOVER_AID_WAIT = 6.0     # step 1: sound off (aid=no) for this many seconds, then back on
RECOVER_AID_TRIES = 3      # attempts to get sound back (the device may be busy, -16)
RECOVER_SEEK_WAIT = 8.0    # after step 1 and after the seek, wait this long for time to move
RECOVER_TEXT = tr("Recovering sound…")


def _aid_value_on(aid):
    return aid not in (None, False, "no")


class _Recovery:
    """Recovery of video that was running and froze.

    Step 1 (only if sound is enabled and aid is on): aid=no, after RECOVER_AID_WAIT s restore the old aid;
    if it did not come back, retry every RECOVER_AID_WAIT s, up to RECOVER_AID_TRIES times. Sound is always restored.
    Step 2: seek to the current position, wait RECOVER_SEEK_WAIT s. Step 3 (in _monitor): exit 8.
    tick() returns "ok" (video moved), "fail" (did not help) or None (waiting).
    """

    def __init__(self, ipc):
        self.ipc = ipc
        self.step = None
        self.t = 0.0
        self.pos = None
        self.prev_aid = None
        self.tries = 0
        self.moved = False

    def start(self, now, pos, prev_aid):
        self.t = now
        self.pos = pos
        self.ipc.command(["show-text", RECOVER_TEXT, 4000], timeout=0.5)
        if prev_aid is not None:
            self.prev_aid = prev_aid
            self.ipc.command(["set_property", "aid", "no"], timeout=0.5)
            self.step = "aid_off"
            klog.write(f"recovery: step 1, video frozen, aid=no for {RECOVER_AID_WAIT:g} s, then sound back")
        else:
            klog.write("recovery: no sound, step 2, seek")
            self._seek(now)

    def hold(self, now):
        """Pause (or buffering): the step timers start over."""
        self.t = now

    def _seek(self, now):
        self.ipc.command(["seek", self.pos, "absolute", "exact"], timeout=0.5)
        self.step = "seek"
        self.t = now
        klog.write(f"recovery: step 2, seek to {self.pos:.1f} s, waiting {RECOVER_SEEK_WAIT:g} s")

    def _restore(self, now):
        self.tries += 1
        self.ipc.command(["set_property", "aid", self.prev_aid], timeout=0.5)
        aid = self.ipc.get("aid")
        if _aid_value_on(aid):
            klog.write(f"recovery: sound is back, aid={aid}")
            self.step = "settle"
            self.t = now
            return None
        if self.tries < RECOVER_AID_TRIES:
            klog.write(f"recovery: aid did not come back (attempt {self.tries} of {RECOVER_AID_TRIES}), "
                       f"retry in {RECOVER_AID_WAIT:g} s")
            self.step = "retry"
            self.t = now
            return None
        klog.write(f"recovery: sound did not come back after {RECOVER_AID_TRIES} attempts, trying a seek")
        self._seek(now)
        return None

    def tick(self, now, pos):
        self.pos = pos
        if self.step in ("aid_off", "retry") and now - self.t >= RECOVER_AID_WAIT:
            return self._restore(now)
        if self.step == "settle":
            if self.moved:
                return "ok"
            if now - self.t >= RECOVER_SEEK_WAIT:
                self._seek(now)
            return None
        if self.step == "seek":
            if self.moved:
                return "ok"
            if now - self.t >= RECOVER_SEEK_WAIT:
                return "fail"
        return None


def _monitor(cfg, proc, ipc, key, track, controller, audio, inhibit=None, no_audio=False):
    """Return code: 0 the player exited normally, 7 with an error, 5 did not start, 6 hung, 8 time stands still.

    Pause and buffering (paused-for-cache) reset the hang and sound timers.
    Sound (audio.enabled): if time-pos has moved and keeps moving but audio-pts is unchanged for AUDIO_WAIT s, aid=no once.
    If time-pos has never moved, aid=no only after cfg.audio_start_timeout s.
    No reply to the audio-pts request is not evidence, the sound timer resets. A seek resets the timers.
    Stall before the first time movement: cfg.stall_start_timeout, afterwards cfg.stall_timeout.
    """
    t0 = time.monotonic()
    started = False
    last_resp = t0
    last_prop = -1e9
    last_save = t0
    last_pos = None
    last_change = t0
    moved = False
    aud_prev = _NOVAL
    aud_change = t0
    aud_done = False
    notice_done = False
    nosound_done = False
    paused_since = None
    recovers = 0
    rec = None
    while True:
        rc = proc.poll()
        if rc is not None:
            if rc == 2:
                how = _audio_only_exit(track, bool(getattr(controller, "quit_requested", False)))
                if how is not None:
                    track["quit"] = how == "quit"
                    klog.write(f"player exited with code 2, only the sound failed ({how}): not an error")
                    return 0
            if rc != 0:
                klog.write(f"player exited with code {rc}: {_player_tail()}")
            return 0 if rc == 0 else 7
        if inhibit is not None:
            inhibit.check()
        if controller is not None:
            try:
                controller.poll()
            except Exception as e:
                print(f"kino: touch disabled after an error: {e}", file=sys.stderr)
                controller = None
        now = time.monotonic()
        if now - last_prop >= POLL_PROP:
            last_prop = now
            r_pos = ipc.command(["get_property", "time-pos"], timeout=0.5)
            r_dur = ipc.command(["get_property", "duration"], timeout=0.5)
            if r_pos is not None or r_dur is not None:
                last_resp = time.monotonic()
            pos = _numval(r_pos)
            if pos is not None:
                track["pos"] = pos
            dur = _numval(r_dur)
            if dur is not None:
                track["dur"] = dur
            now = time.monotonic()
            if started and track["pos"] is not None and now - last_save >= SAVE_EVERY:
                _save(key, track)
                last_save = now
            if not started and now - t0 >= cfg.start_timeout:
                return 5
            if started and now - last_resp >= cfg.hang_timeout:
                return 6
            stall_limit = cfg.stall_timeout if moved else cfg.stall_start_timeout
            if pos is not None:
                if not started:
                    started = True
                    last_change = now
                    if audio.notice and not notice_done:
                        notice_done = True
                        ipc.command(["show-text", audio.notice, 4000], timeout=0.5)
                    if audio.enabled and not nosound_done and (no_audio or _aid_off(ipc)):
                        nosound_done = True
                        _no_sound(ipc, track)
                if last_pos is not None and pos != last_pos:
                    moved = True
                    last_change = now
                    if rec is not None:
                        rec.moved = True
                    if abs(pos - last_pos) > SEEK_JUMP:
                        aud_change = now
                last_pos = pos
                paused = _bool_prop(ipc, "pause")
                cache = _bool_prop(ipc, "paused-for-cache")
                if inhibit is not None:
                    paused_since = _inhibit_on_pause(cfg, inhibit, paused, now, paused_since)
                if paused or cache:
                    last_change = now
                    aud_change = now
                    if rec is not None:
                        rec.hold(now)
                elif rec is not None:
                    res = rec.tick(now, pos)
                    if res == "ok":
                        klog.write("recovery: video moved")
                        rec = None
                        last_change = now
                        aud_change = now
                    elif res == "fail":
                        klog.write("recovery: did not help, closing")
                        return 8
                elif audio.enabled and not aud_done:
                    in_tail = track["dur"] is not None and pos > track["dur"] - AUDIO_TAIL
                    resp = ipc.command(["get_property", "audio-pts"], timeout=0.5)
                    if resp is None:
                        aud_change = now  # no reply is not evidence
                    else:
                        ap = _numval(resp)
                        if ap != aud_prev:
                            aud_prev = ap
                            aud_change = now
                    waiting_video = not moved
                    advancing = moved and now - last_change < ADVANCING
                    if in_tail or not (waiting_video or advancing):
                        aud_change = now
                    wait = cfg.audio_start_timeout if waiting_video else AUDIO_WAIT
                    if now - aud_change >= wait:
                        aud_done = True
                        if _aid_off(ipc):
                            if not nosound_done:
                                nosound_done = True
                                _no_sound(ipc, track)
                        else:
                            ipc.command(["set_property", "aid", "no"], timeout=0.5)
                            ipc.command(["show-text", tr("Sound did not open, playing without sound"), 4000], timeout=0.5)
                            klog.write("sound did not open: aid=no")
                            last_change = now
                if rec is None and not paused and not cache and now - last_change >= stall_limit:
                    if moved and recovers < RECOVER_MAX:
                        recovers += 1
                        klog.write(f"recovery: video frozen for {stall_limit} s, attempt {recovers} of {RECOVER_MAX}")
                        prev = ipc.get("aid") if audio.enabled else None
                        rec = _Recovery(ipc)
                        rec.start(now, pos, prev if _aid_value_on(prev) else None)
                    else:
                        klog.write(f"stop: time unchanged for {stall_limit} s, pos={pos}")
                        return 8
        time.sleep(POLL_FAST)


def _inhibit_on_pause(cfg, inhibit, paused, now, paused_since):
    """Pause longer than inhibit_pause_release releases the inhibitor; resume takes it back. Returns new paused_since."""
    if not paused:
        if paused_since is not None and not inhibit.held:
            inhibit.acquire()
        return None
    if paused_since is None:
        paused_since = now
    if inhibit.held and now - paused_since >= cfg.inhibit_pause_release:
        klog.write("long pause: idle inhibitor released")
        inhibit.release()
    return paused_since


WAKE_CMD = ["gdbus", "call", "--session", "-d", "org.gnome.ScreenSaver", "-o", "/org/gnome/ScreenSaver",
            "-m", "org.gnome.ScreenSaver.SetActive", "false"]


def _wake_screen(drm="/sys/class/drm", cmd=None, timeout=3.0, settle=0.4):
    """Wake a blanked screen before going to VT8: starting mpv with the output off hung our test tablet.

    True: the screen was off and is now on; False: nothing to wake or it failed (video starts anyway)."""
    def states():
        return [open(p, encoding="ascii").read().strip() for p in glob.glob(os.path.join(drm, "card*-*", "enabled"))]
    try:
        if not states() or "enabled" in states():
            return False
        subprocess.run(cmd or WAKE_CMD, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=timeout)
        end = time.monotonic() + timeout
        while time.monotonic() < end and "enabled" not in states():
            time.sleep(0.05)
        woke = "enabled" in states()
    except (OSError, subprocess.SubprocessError) as e:
        klog.write(f"screen is off, could not wake it: {e}")
        return False
    klog.write("screen was off, " + ("turned it on before video" if woke else "could not turn it on"))
    if woke:
        time.sleep(settle)
    return woke


def _inhibit_cmds(cfg):
    """Inhibitor commands: env KINO_INHIBIT_GNOME/KINO_INHIBIT_SYSTEMD (for tests) override the config; empty: none."""
    out = []
    for env_name, value in (("KINO_INHIBIT_GNOME", cfg.inhibit_gnome),
                            ("KINO_INHIBIT_SYSTEMD", cfg.inhibit_systemd)):
        if env_name in os.environ:
            value = shlex.split(os.environ[env_name]) or None
        if value:
            out.append(list(value))
    return out


def _record_pid(proc, ipc_path):
    """pid file: our player process (once visible by cmdline), otherwise the child pid."""
    pid = proc.pid
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        owned = player.own_players(ipc_path)
        if owned:
            pid = owned[0]
            if os.path.exists(ipc_path):  # mpv listens on IPC, monitoring can start
                break
        if proc.poll() is not None:
            break
        time.sleep(0.05)
    player.write_pid(pid)


def _session(cfg, media, key, start, cookies, controller_factory, wd, ipc_path, info=None):
    track = {"pos": None, "dur": None}
    proc = None
    ipc = None
    controller = None
    inh = None
    skip_leave = False
    try:
        if player.old_player_alive():
            klog.write("refused: the old player is still alive, leaving the screen alone")
            skip_leave = True
            return 9
        inh = inhibit_mod.Inhibitor(
            _inhibit_cmds(cfg),
            on_change=lambda kind, pid: wd.inhibit(pid) if kind == "inhibit" else wd.release(pid))
        inh.acquire()  # before vt enter: the session is still active
        if cfg.vt_enter:
            _wake_screen()
        if cfg.vt_enter and not _vt(cfg.vt_enter, "enter"):
            return 4
        audio = audio_mod.plan(cfg)
        os.makedirs(state.state_dir(), exist_ok=True)
        cmd = build_player_cmd(cfg, media, ipc_path, start, cookies,
                               extra=audio.args + ["--log-file=" + _mpv_log_path()])
        env = dict(os.environ)
        env.update(cfg.player_env)
        try:
            os.unlink(_mpv_log_path())  # a stale log must not be read as this run's
        except OSError:
            pass
        log = open(_log_path(), "w", encoding="utf-8")
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=env,
            )
        except OSError as e:
            print(f"kino: player did not start: {e}", file=sys.stderr)
            klog.write(f"player did not start: {e}")
            return 7
        finally:
            log.close()
        wd.pgid(proc.pid)
        _record_pid(proc, ipc_path)
        klog.write(f"start: {key} start={start} sound={'yes' if audio.enabled else 'no'}")
        ipc = MpvIPC(ipc_path)
        if controller_factory is not None:
            try:
                controller = controller_factory(ipc)
            except Exception as e:
                print(f"kino: touch not connected: {e}", file=sys.stderr)
                controller = None
        return _monitor(cfg, proc, ipc, key, track, controller, audio, inhibit=inh,
                        no_audio=getattr(media, "no_audio", False))
    finally:
        _ignore_signals()
        if track["pos"] is not None:
            _save(key, track)
        if info is not None:
            info.update({"pos": track["pos"], "dur": track["dur"],
                         "quit": bool(getattr(controller, "quit_requested", False) or track.get("quit")),
                         "forbidden": _forbidden()})
        if inh is not None:
            try:
                inh.release()
            except Exception as e:
                klog.write(f"idle inhibitor: error on release: {e}")
        if controller is not None:
            try:
                controller.close()
            except Exception as e:
                print(f"kino: touch: error on close: {e}", file=sys.stderr)
        if ipc is not None:
            ipc.close()
        gone = player.stop_player(ipc_path, pgid=proc.pid if proc is not None else None,
                                  use_pidfile=proc is not None)
        if proc is not None:
            proc.poll()
        if gone:
            player.remove_pid()
        try:
            os.unlink(ipc_path)
        except OSError:
            pass
        if cfg.vt_leave and not skip_leave:
            ok = _vt(cfg.vt_leave, "leave")
            klog.write(f"vt leave: {'ok' if ok else 'error'}; phoc {'alive' if klog.phoc_alive() else 'dead'}")


def run_session(cfg, media, key, start, cookies, controller_factory=None, info=None):
    """Play media. Returns the exit code.

    key: the key for saving the position (url or --key). 0 normal (including quit),
    4 VT did not switch, 5 player did not start, 6 hung, 7 player crashed, 128+N signal N.
    controller_factory(ipc) -> object with poll() and close() (optional); its errors do not break the session.
    """
    old = {}
    for s in _SIGNALS:
        old[s] = signal.signal(s, _raise_stop)
    ipc_path = _ipc_path()
    wd = watchdog.start(cfg.vt_leave, ipc_path)
    code = 1
    try:
        try:
            code = _session(cfg, media, key, start, cookies, controller_factory, wd, ipc_path, info=info)
        except _Stop as e:
            code = 128 + e.signum
    finally:
        _ignore_signals()
        wd.ok()
        for s, h in old.items():
            signal.signal(s, h)
        klog.write(f"end: code {code}")
    return code
