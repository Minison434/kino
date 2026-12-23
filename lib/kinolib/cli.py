# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""kino command line: argument parsing, single instance, notifications."""
import argparse
import fcntl
import os
import shutil
import subprocess
import sys
import threading
from urllib.parse import urlsplit

from . import calm
from . import config as config_mod
from . import resolve
from . import session
from . import state
from . import touch
from . import urlcache
from . import waitproc
from .i18n import tr

ERRORS = {
    4: tr("Could not switch the screen (VT)"),
    5: tr("Video did not start: start timeout"),
    6: tr("The player hung and was stopped"),
    7: tr("The player exited with an error"),
    8: tr("Video froze, the position is saved"),
    9: tr("The old player is still alive, wait or reboot the device"),
}


def notify(text):
    print(text, file=sys.stderr, flush=True)
    if shutil.which("notify-send"):
        try:
            subprocess.run(
                ["notify-send", "kino", text],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            pass


def build_parser():
    p = argparse.ArgumentParser(prog="kino", description=tr("Watch a video with mpv"))
    p.add_argument("--referer", metavar="R", help=tr("Referer for the request"))
    p.add_argument("--ua", metavar="UA", help=tr("User-Agent for the request"))
    p.add_argument("--cookies", metavar="FILE", help=tr("cookies file (Netscape)"))
    p.add_argument("--rm-cookies", action="store_true", help=tr("delete the cookies file on exit"))
    p.add_argument("--title", metavar="T", help=tr("title"))
    p.add_argument("--start", metavar="SEC", type=float, help=tr("start at this second"))
    p.add_argument("--max-height", metavar="N", type=int, help=tr("maximum video height (does not apply to a direct media link)"))
    p.add_argument("--key", metavar="K", help=tr("position key instead of the url (for links with expiring tokens)"))
    p.add_argument("--audio-url", metavar="URL", help=tr("separate audio track (http/https) for a direct media link"))
    p.add_argument("url", help=tr("http(s) link or local file"))
    return p


def valid_url(url):
    if not url or url.startswith("-"):
        return False
    if os.path.isfile(url):
        return True
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def valid_audio_url(url):
    if not url or url.startswith("-"):
        return False
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def _lock_path():
    rd = os.environ.get("XDG_RUNTIME_DIR")
    if rd and os.path.isdir(rd):
        return os.path.join(rd, "kino.lock")
    return f"/tmp/kino-{os.getuid()}.lock"


def acquire_lock():
    """Lock fd, or None if something is already playing. os.open gives a non-inheritable fd."""
    fd = os.open(_lock_path(), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


WAIT_AFTER = 0.7
CANCEL_JOIN = 0.7


def _resolve_waiting(args, cfg):
    """Resolve in the background; if longer than WAIT_AFTER, show the Cancel window. Cancel -> ResolveCancelled."""
    done = threading.Event()
    cancel = threading.Event()
    box = {}

    def work():
        try:
            box["media"] = resolve.resolve(
                args.url, cfg, referer=args.referer, ua=args.ua, cookies=args.cookies,
                title=args.title, max_height=args.max_height, cancel=cancel,
                audio_url=args.audio_url)
        except BaseException as e:  # passed to the main thread
            box["err"] = e
        finally:
            done.set()

    t = threading.Thread(target=work, daemon=True)
    t.start()
    win = None
    try:
        if not done.wait(WAIT_AFTER):
            win = waitproc.spawn(args.title or "")
        while not done.wait(0.1):
            if win is not None and win.poll() is not None:
                if win.returncode == waitproc.CANCEL_CODE:
                    cancel.set()
                    # resolve kills yt-dlp itself within 0.2 s; a hung service/socket is not waited for beyond CANCEL_JOIN
                    t.join(CANCEL_JOIN)
                    raise resolve.ResolveCancelled()
                win = None
    finally:
        waitproc.close(win)
    t.join()
    if "err" in box:
        raise box["err"]
    return box["media"]


def _midplay_broken(url, code, info):
    """A YouTube stream broke mid-film: not a user quit, not a signal; code 5/7/8, or 0 before the end."""
    if not resolve.is_youtube(url) or info.get("quit") or code >= 128:
        return False
    if code in (5, 7, 8):
        return True
    if code == 0:
        pos, dur = info.get("pos"), info.get("dur")
        return pos is not None and dur is not None and pos < dur - 15
    return False


def _refused(url, media, code, info):
    """The player stopped because YouTube answered 403: report it, never retry."""
    if not resolve.is_youtube(url) or info.get("quit") or code >= 128 or code not in (0, 5, 7, 8):
        return False
    if info.get("forbidden"):
        return True
    return _midplay_broken(url, code, info) and resolve.link_refused(media)


def _play(args, cfg):
    if not cfg.calm_browser:
        return _play_body(args, cfg)
    with calm.quiet_browser():
        return _play_body(args, cfg)


def _play_body(args, cfg):
    notify(tr("Opening video…"))
    key = args.key if args.key else args.url
    cache_key = None
    media = None
    if not resolve.is_direct(args.url):
        fmt = resolve.format_string(args.max_height or cfg.max_height, cfg.max_fps)
        client = resolve.youtube_client(cfg) if resolve.is_youtube(args.url) else ""
        # with a player_client the link does not depend on page cookies: cache it without them
        cache_key = urlcache.make_key(args.url, fmt, None if client else args.cookies)
        media = urlcache.get(cache_key)
        if media is not None and resolve.is_youtube(args.url):
            if media.client != client:
                media = None  # resolved with another setting
            elif resolve.link_refused(media):
                urlcache.drop(cache_key)
                notify(resolve.refused_text())
                return 1
        if media is not None and args.title:
            media.title = args.title
    if media is None:
        try:
            media = _resolve_waiting(args, cfg)
        except resolve.ResolveCancelled:
            return 10
        except resolve.ResolveError as e:
            notify(str(e))
            return 1
        if cache_key is not None:
            urlcache.put(cache_key, media)
    start = args.start if args.start is not None else state.load(key)
    factory = (lambda ipc: touch.TouchController(ipc, cfg)) if cfg.touch_enabled else None
    info = {}
    code = session.run_session(cfg, media, key, start, args.cookies, controller_factory=factory, info=info)
    refused = _refused(args.url, media, code, info)
    if not refused and _midplay_broken(args.url, code, info):
        # the connection broke mid-film: one retry with the same settings from the last position
        if cache_key is not None:
            urlcache.drop(cache_key)
        try:
            media = _resolve_waiting(args, cfg)
        except resolve.ResolveCancelled:
            return 10
        except resolve.ResolveError as e:
            notify(str(e))
            return 1
        if info.get("pos") is not None:
            start = info["pos"]
        info = {}
        code = session.run_session(cfg, media, key, start, args.cookies, controller_factory=factory, info=info)
        refused = _refused(args.url, media, code, info)
    if refused:
        if cache_key is not None:
            urlcache.drop(cache_key)
        notify(resolve.refused_text())
        return 1
    if code in (5, 7) and cache_key is not None:
        urlcache.drop(cache_key)
    if code in ERRORS:
        notify(ERRORS[code])
    return code


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    args = build_parser().parse_args(argv)
    try:
        if not valid_url(args.url):
            print(tr("kino: need an http(s) link or an existing local file"), file=sys.stderr)
            return 2
        if args.audio_url is not None and not valid_audio_url(args.audio_url):
            print(tr("kino: --audio-url needs an http(s) link"), file=sys.stderr)
            return 2
        if args.start is not None and args.start < 0:
            print(tr("kino: --start cannot be negative"), file=sys.stderr)
            return 2
        try:
            cfg = config_mod.load()
        except config_mod.ConfigError as e:
            notify(tr("Config error: {e}").format(e=e))
            return 1
        lock_fd = acquire_lock()
        if lock_fd is None:
            notify(tr("Something is already playing"))
            return 3
        try:
            return _play(args, cfg)
        except session._Stop as e:  # SIGTERM during resolving (before session.run_session)
            return 128 + e.signum
        finally:
            os.close(lock_fd)
    finally:
        if args.rm_cookies and args.cookies:
            try:
                os.unlink(args.cookies)
            except OSError:
                pass
