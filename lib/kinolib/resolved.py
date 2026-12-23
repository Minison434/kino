# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Warm link resolving service: python -m kinolib.resolved.

yt_dlp is imported once. Socket $XDG_RUNTIME_DIR/kino-resolve.sock (0600), one JSON per connection:
  {"cmd":"resolve","url","format","cookies","referer","ua"} -> {"ok":true,"info":{...}} | {"ok":false,"error":"..."}
    {"cmd":"warm"}  -> {"ok":true}   (a YoutubeDL is created in the background; no network)
  {"cmd":"ping"}  -> {"ok":true}
Extractions run one at a time in a worker thread. Options are built as for the CLI; the user's yt-dlp config
is mixed in explicitly (parse_options with argv does not read configs). Idle for IDLE_SEC (env KINO_RESOLVE_IDLE): exit.
"""
import json
import os
import queue
import select
import shlex
import socket
import sys
import threading
import time

from . import config as config_mod
from . import resolve

IDLE_SEC = 900
MAX_REQUEST = 1 << 20
SOCK_NAME = "kino-resolve.sock"
KEEP_KEYS = ("title", "url", "http_headers", "requested_formats", "subtitles")
KEEP_FMT_KEYS = ("format_id", "vcodec", "acodec", "url", "http_headers")
ABANDON_GRACE = 2.0  # s: how long to wait for an abandoned extraction before restarting the service

yt_dlp = None  # imported in main()


def socket_path():
    rd = os.environ.get("XDG_RUNTIME_DIR")
    return os.path.join(rd, SOCK_NAME) if rd else None


def _exit_service():
    """Exit the process: remove the socket (the client starts the service again) and exit."""
    path = socket_path()
    if path:
        try:
            os.unlink(path)
        except OSError:
            pass
    os._exit(0)


def _peer_gone(conn):
    """The client disconnected: EOF or error on the socket. No data and still connected: False."""
    try:
        r, _, _ = select.select([conn], [], [], 0)
        if not r:
            return False
        return conn.recv(1, socket.MSG_PEEK) == b""
    except (BlockingIOError, socket.timeout):
        return False
    except OSError:
        return True


def user_config_args():
    """User yt-dlp config file (as yt-dlp does: ~/.config/yt-dlp/config, else config.txt)."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    for name in ("config", "config.txt"):
        path = os.path.join(base, "yt-dlp", name)
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                return shlex.split(f.read(), comments=True)
        except OSError:
            continue
        except ValueError:
            return []
    return []


def opts_argv(req):
    argv = ["--no-playlist", "--playlist-items", "1-10", "--no-warnings", "-f", str(req["format"])]
    if req.get("client") and not resolve.user_config_mentions_player_client():
        argv += resolve._extractor_args(str(req["client"]))
    if req.get("cookies"):
        argv.append("--cookies=" + str(req["cookies"]))
    if req.get("referer"):
        argv.append("--referer=" + str(req["referer"]))
    if req.get("ua"):
        argv.append("--user-agent=" + str(req["ua"]))
    return argv


class Extractor:
    """A YoutubeDL per option set (in-memory cache)."""

    MAX = 16

    def __init__(self):
        self._ydl = {}

    def _get(self, argv):
        key = tuple(argv)
        ydl = self._ydl.get(key)
        if ydl is None:
            parsed = yt_dlp.parse_options(user_config_args() + list(argv))
            opts = dict(parsed.ydl_opts)
            opts["quiet"] = True
            opts["ignoreerrors"] = False  # extraction error raises with yt-dlp's text, like CLI -J
            if len(self._ydl) >= self.MAX:
                self._ydl.pop(next(iter(self._ydl)))
            ydl = yt_dlp.YoutubeDL(opts)
            self._ydl[key] = ydl
        return ydl

    def prepare(self, argv):
        """Create the YoutubeDL for these options ahead of time. No network requests."""
        self._get(argv)

    def extract(self, url, argv):
        ydl = self._get(argv)
        info = ydl.extract_info(url, download=False)
        if info is None:
            raise RuntimeError("yt-dlp returned no data")
        return slim(ydl.sanitize_info(info))


def slim(info, depth=0):
    keys = KEEP_KEYS + ("vcodec", "acodec") if depth else KEEP_KEYS  # playlist entries are chosen by codecs
    out = {k: info[k] for k in keys if k in info}
    if isinstance(out.get("requested_formats"), list):
        out["requested_formats"] = [
            {k: f[k] for k in KEEP_FMT_KEYS if k in f} for f in out["requested_formats"] if isinstance(f, dict)
        ]
    if "entries" in info and depth >= resolve.MAX_PLAYLIST_DEPTH:
        out["entries"] = []
    elif "entries" in info:
        # may be a generator and may contain None; None stays so the numbering does not shift
        out["entries"] = [slim(e, depth + 1) if isinstance(e, dict) else None for e in info["entries"] or []]
    return out


class Job:
    def __init__(self, fn):
        self.fn = fn
        self.done = threading.Event()
        self.result = None
        self.error = None
        self.running = False
        self.cancelled = False


class Service:
    def __init__(self, idle):
        self.idle = idle
        self.jobs = queue.Queue()
        self.extractor = Extractor()
        self.lock = threading.Lock()
        self.active = 0
        self.busy = 0
        self.last = time.monotonic()
        self.warm_pending = False
        self.abort = _exit_service

    def touch(self):
        self.last = time.monotonic()

    def worker(self):
        while True:
            job = self.jobs.get()
            if job.cancelled:
                job.done.set()
                continue
            with self.lock:
                self.busy += 1
            try:
                job.running = True
                job.result = job.fn()
            except Exception as e:  # extraction error is a normal error for the client
                job.error = str(e) or e.__class__.__name__
            finally:
                job.done.set()
                with self.lock:
                    self.busy -= 1
                self.touch()

    def _warm_job(self, client=""):
        return Job(lambda: self.extractor.prepare(self._default_argv(client)))

    def _default_argv(self, client=""):
        cfg = config_mod.load()
        return opts_argv({"format": resolve.format_string(cfg.max_height, cfg.max_fps), "client": client})

    def handle(self, conn):
        try:
            conn.settimeout(30)
            buf = b""
            while b"\n" not in buf:
                chunk = conn.recv(65536)
                if not chunk:
                    return
                buf += chunk
                if len(buf) > MAX_REQUEST:
                    return
            req = json.loads(buf.split(b"\n", 1)[0].decode("utf-8", "replace"))
            reply = self.dispatch(req, conn)
            conn.sendall((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
        except (OSError, ValueError, KeyError, TypeError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
            with self.lock:
                self.active -= 1
            self.touch()

    def dispatch(self, req, conn=None):
        cmd = req.get("cmd") if isinstance(req, dict) else None
        if cmd == "ping":
            return {"ok": True}
        if cmd == "warm":
            with self.lock:
                if not self.warm_pending:
                    self.warm_pending = True
                    job = self._warm_job(str(req.get("client") or ""))
                    self.jobs.put(job)
                    threading.Thread(target=self._after_warm, args=(job,), daemon=True).start()
            return {"ok": True}
        if cmd == "resolve":
            job = Job(lambda: self._resolve_job(req))
            self.jobs.put(job)
            while not job.done.wait(0.25):
                if conn is not None and _peer_gone(conn):
                    self._abandon(job)
                    return {"ok": False, "error": "client gone"}
            if job.error is not None:
                return {"ok": False, "error": job.error}
            return {"ok": True, "info": job.result}
        return {"ok": False, "error": "unknown command"}

    def _resolve_job(self, req):
        """Resolve in the worker thread."""
        return self.extractor.extract(str(req["url"]), opts_argv(req))

    def _abandon(self, job):
        """The client is gone: skip the work, or if it is running give it ABANDON_GRACE and restart if needed."""
        job.cancelled = True
        if job.running and not job.done.wait(ABANDON_GRACE):
            print("kino-resolve: an abandoned extraction is still running, restarting", file=sys.stderr)
            self.abort()

    def _after_warm(self, job):
        job.done.wait()
        with self.lock:
            self.warm_pending = False


def _serve(svc, conn):
    svc.handle(conn)


def _alive(path):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(1)
    try:
        s.connect(path)
        s.sendall(b'{"cmd":"ping"}\n')
        return b"ok" in s.recv(1024)
    except OSError:
        return False
    finally:
        s.close()


def main(argv=None):
    global yt_dlp
    try:
        os.nice(5)
    except OSError:
        pass
    path = socket_path()
    if not path:
        print("kino-resolve: no XDG_RUNTIME_DIR", file=sys.stderr)
        return 1
    if os.path.exists(path):
        if _alive(path):
            return 0
        os.unlink(path)
    try:
        import yt_dlp as _ytdlp
    except ImportError as e:
        print(f"kino-resolve: no yt_dlp: {e}", file=sys.stderr)
        return 1
    yt_dlp = _ytdlp
    idle = int(os.environ.get("KINO_RESOLVE_IDLE") or IDLE_SEC)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        srv.bind(path)
    finally:
        os.umask(old)
    srv.listen(8)
    srv.settimeout(1.0)
    svc = Service(idle)
    threading.Thread(target=svc.worker, daemon=True).start()
    try:
        while True:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                with svc.lock:
                    quiet = svc.active == 0 and svc.busy == 0 and svc.jobs.empty()
                if quiet and time.monotonic() - svc.last >= svc.idle:
                    return 0
                continue
            with svc.lock:
                svc.active += 1
            svc.touch()
            threading.Thread(target=_serve, args=(svc, conn), daemon=True).start()
    finally:
        srv.close()
        try:
            os.unlink(path)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
