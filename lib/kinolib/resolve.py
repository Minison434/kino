# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Link resolving: direct files without yt-dlp; everything else through the warm service (resolved) or yt-dlp -J.

The mpv command is built by build_player_cmd.
"""
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from . import klog
from .config import DEFAULTS
from .i18n import tr

DIRECT_EXT = (".m3u8", ".mp4", ".m4v", ".mkv", ".webm", ".mov", ".ts", ".mp3", ".m4a")
YT_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be")
REFUSED_RE = re.compile(r"HTTP Error 403|HTTP error 403|403: Forbidden|HTTP Error 429|Too Many Requests"
                        r"|Sign in to confirm|not a bot")
PROBE_TIMEOUT = 5.0
PAGE_TYPES = ("text/html", "application/xhtml+xml")
MAX_PLAYLIST_DEPTH = 2


class ResolveError(Exception):
    """Short localized error for a notification."""


def refused_text():
    return tr("YouTube refused, open it in the browser or try later")


class ResolveCancelled(Exception):
    """The user cancelled resolving (the Cancel window)."""


class Media:
    def __init__(self, video, audio=None, headers=None, title=None, subs=None, client="", no_audio=False):
        self.video = video
        self.audio = audio
        self.no_audio = bool(no_audio)  # neither a separate track nor sound in the chosen format (acodec none)
        self.headers = dict(headers or {})
        self.title = title
        self.subs = list(subs or [])
        self.client = client or ""  # player_client kino passed to yt-dlp, "" if none


def is_direct(url):
    if os.path.isfile(url):
        return True
    path = urlsplit(url).path.lower()
    return path.endswith(DIRECT_EXT)


def serves_page(url):
    """True: an http(s) address answers with a web page despite its media extension. Any failure: False.

    HEAD; if the server refuses it (405, 501), GET of one byte. The body is never read.
    """
    try:
        if urlsplit(url).scheme.lower() not in ("http", "https"):
            return False
        headers = {"User-Agent": "Mozilla/5.0 (compatible; kino link check)"}
        deadline = time.monotonic() + PROBE_TIMEOUT
        try:
            resp = urllib.request.urlopen(urllib.request.Request(url, headers=headers, method="HEAD"),
                                          timeout=PROBE_TIMEOUT)
        except urllib.error.HTTPError as e:
            e.close()
            left = deadline - time.monotonic()
            if e.code not in (405, 501) or left <= 0:
                return False
            headers["Range"] = "bytes=0-0"
            resp = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=left)
        with resp:
            return resp.headers.get_content_type() in PAGE_TYPES
    except Exception:
        return False


def is_youtube(url):
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return host in YT_HOSTS


def _user_config_paths():
    """User and system yt-dlp config files (yt-dlp reads them itself)."""
    home = os.path.expanduser("~")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    paths = []
    for root in (os.path.join(home, ".config"), base):
        for name in ("config", "config.txt"):
            paths.append(os.path.join(root, "yt-dlp", name))
    paths.append("/etc/yt-dlp.conf")
    return paths


def user_config_mentions_player_client():
    """If the yt-dlp config already sets player_client, kino's setting is not added."""
    for path in _user_config_paths():
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                if "player_client" in f.read():
                    return True
        except OSError:
            continue
    return False


def youtube_client(cfg):
    """player_client from kino.conf, "" if unset or if the yt-dlp config already sets one."""
    client = cfg.youtube_player_client
    return "" if client and user_config_mentions_player_client() else client


def _extractor_args(client):
    if not client:
        return []
    return ["--extractor-args", f"youtube:player_client={client}"]


def _headers(referer, ua, http_headers):
    h = {}
    user_agent = ua or http_headers.get("User-Agent")
    ref = referer or http_headers.get("Referer")
    if user_agent:
        h["User-Agent"] = user_agent
    if ref:
        h["Referer"] = ref
    return h


def _pick_subs(info):
    subs = []
    tracks = info.get("subtitles") or {}
    for lang in ("ru", "en"):
        for t in tracks.get(lang) or []:
            if isinstance(t, dict) and t.get("ext") in ("srt", "ass") and t.get("url"):
                subs.append(t["url"])
                break
    return subs


def format_string(height, fps):
    """yt-dlp format chain for mpv (H.264 + AAC, HLS TS, no DASH).

    Order: 1) separate H.264 + AAC over http(s); 2) progressive H.264 http;
    3) HLS video + audio pair; 4) muxed H.264 (not DASH); 5) mp4 without MPEG-4 Part 2 (archive.org);
    6) fallbacks, not DASH. Height and fps use "?": unknown values pass.
    """
    h = f"<=?{height}"
    f = f"<=?{fps}"
    nodash = "[protocol!*=dash]"
    return (
        f"bv[vcodec^=avc1][height{h}][fps{f}][protocol^=http]{nodash}"
        f"+ba[acodec^=mp4a][protocol^=http]{nodash}/"
        f"b[vcodec^=avc1][height{h}][fps{f}][protocol^=http]{nodash}/"
        f"bv*[vcodec^=avc1][height{h}][fps{f}][protocol^=m3u8]+ba[protocol^=m3u8]/"
        f"b[vcodec^=avc1][height{h}][fps{f}]{nodash}/"
        f"b[ext=mp4][vcodec!^=?mp4v][format!~=?MPEG][height{h}][fps{f}]{nodash}/"
        f"bv*[height{h}]{nodash}+ba{nodash}/"
        f"b[height{h}]{nodash}"
    )


def _has_video(info):
    rf = info.get("requested_formats")
    if isinstance(rf, list) and len(rf) == 2:
        return any(isinstance(f, dict) and f.get("vcodec") != "none" and f.get("url") for f in rf)
    return bool(info.get("url")) and info.get("vcodec") != "none"


def _pick_entry(info, depth=1):
    """(entry, its number like "2" or "2.1", number of top entries) for the first playable entry, or None."""
    entries = list(info.get("entries") or [])
    for n, entry in enumerate(entries, 1):
        if not isinstance(entry, dict):
            continue
        if "entries" in entry:
            found = _pick_entry(entry, depth + 1) if depth < MAX_PLAYLIST_DEPTH else None
            if found is not None:
                return found[0], f"{n}.{found[1]}", len(entries)
        elif _has_video(entry):
            return entry, str(n), len(entries)
    return None


def media_from_info(info, referer=None, ua=None, title=None, client=""):
    """Media from a yt-dlp dict (as after -J)."""
    if not isinstance(info, dict):
        raise ResolveError(tr("yt-dlp returned unreadable JSON"))
    if "entries" in info:
        found = _pick_entry(info)
        if found is None:
            raise ResolveError(tr("yt-dlp: no video link"))
        info, number, count = found
        klog.write(f"playlist: took entry {number} of {count}")
    rf = info.get("requested_formats")
    if isinstance(rf, list) and len(rf) == 2:
        vids = [f for f in rf if f.get("vcodec") != "none"]
        if not vids:
            raise ResolveError(tr("yt-dlp: no video track"))
        vfmt = vids[0]
        afmt = rf[1] if rf[0] is vfmt else rf[0]
        video = vfmt.get("url")
        audio = afmt.get("url")
    else:
        vfmt = info
        video = info.get("url")
        audio = None
    if not video:
        raise ResolveError(tr("yt-dlp: no video link"))

    http_headers = vfmt.get("http_headers") or info.get("http_headers") or {}
    return Media(
        video=video,
        audio=audio,
        no_audio=audio is None and vfmt.get("acodec") == "none",
        headers=_headers(referer, ua, http_headers),
        title=title or info.get("title"),
        subs=_pick_subs(info),
        client=client,
    )


def _last_line(text):
    lines = [ln for ln in (text or "").strip().splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def _error_text(text, rc=None):
    """yt-dlp error text for the user. DRM has its own phrase."""
    if "DRM" in (text or ""):
        return tr("The site is protected (DRM), it will not play")
    last = _last_line(text)
    return tr("yt-dlp could not open the link: {last}").format(last=last or tr("code {rc}").format(rc=rc))


def link_refused(media, timeout=5):
    """True: googlevideo answered 403 to Range: bytes=0-. Anything else: False. Used only to report it."""
    url = getattr(media, "video", None)
    if not url:
        return False
    headers = dict(getattr(media, "headers", None) or {})
    headers["Range"] = "bytes=0-"
    try:
        resp = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            e.close()
        except Exception:
            pass
        return e.code == 403
    except Exception:
        return False
    try:
        resp.close()
    except Exception:
        pass
    return False


def _subprocess_info(url, fmt, cfg, referer, ua, cookies, cancel, client=""):
    cmd = list(cfg.yt_dlp) + ["-J", "--no-playlist", "--playlist-items", "1-10", "--no-warnings", "-f", fmt] + _extractor_args(client)
    if cookies:
        cmd += ["--cookies", cookies]
    if referer:
        cmd += ["--referer", referer]
    if ua:
        cmd += ["--user-agent", ua]
    cmd += ["--", url]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)
    except FileNotFoundError:
        raise ResolveError(tr("yt-dlp not found"))
    except OSError as e:
        raise ResolveError(tr("yt-dlp did not start: {e}").format(e=e))
    deadline = time.monotonic() + cfg.resolve_timeout
    while True:
        try:
            out, err = proc.communicate(timeout=0.2)
            break
        except subprocess.TimeoutExpired:
            if cancel is not None and cancel.is_set():
                _kill(proc)
                raise ResolveCancelled()
            if time.monotonic() >= deadline:
                _kill(proc)
                raise ResolveError(tr("yt-dlp: resolving timed out"))
    if proc.returncode != 0:
        raise ResolveError(_error_text(err.decode("utf-8", "replace"), proc.returncode))
    try:
        info = json.loads(out.decode("utf-8", "replace"))
    except ValueError:
        raise ResolveError(tr("yt-dlp returned unreadable JSON"))
    if not isinstance(info, dict):
        raise ResolveError(tr("yt-dlp returned unreadable JSON"))
    return info


def _kill(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.communicate(timeout=5)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        pass


def _socket_path():
    rd = os.environ.get("XDG_RUNTIME_DIR")
    return os.path.join(rd, "kino-resolve.sock") if rd else None


def _connect(path):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.2)
    try:
        s.connect(path)
    except OSError:
        s.close()
        return None
    return s


def _start_service():
    """systemctl --user start kino-resolve; no systemctl or refusal: a separate service process."""
    if not os.environ.get("KINO_NO_SYSTEMD"):
        try:
            r = subprocess.run(["systemctl", "--user", "start", "kino-resolve"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            if r.returncode == 0:
                return
        except (OSError, subprocess.SubprocessError):
            pass
    env = dict(os.environ)
    lib = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env["PYTHONPATH"] = lib + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    try:
        subprocess.Popen([sys.executable, "-m", "kinolib.resolved"], env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


SERVICE_WAIT = 15.0


def _service_sock(cfg, cancel=None):
    """Connection to the service (starting it if needed) or None if unavailable or not to be used."""
    path = _socket_path()
    if not path or not cfg.resolve_service:
        return None
    if cfg.yt_dlp != DEFAULTS["resolve"]["yt_dlp"].split():
        return None  # the service imports the system yt_dlp: it would ignore the configured command
    s = _connect(path)
    if s is not None:
        return s
    _start_service()
    deadline = time.monotonic() + SERVICE_WAIT
    while time.monotonic() < deadline:
        if cancel is not None and cancel.is_set():
            raise ResolveCancelled()
        s = _connect(path)
        if s is not None:
            return s
        time.sleep(0.2)
    return None


def _service_request(sock, obj, cfg, cancel):
    """Service reply (dict) or None if the connection broke (then fall back to yt-dlp)."""
    try:
        sock.settimeout(0.2)
        sock.sendall((json.dumps(obj) + "\n").encode("utf-8"))
    except OSError:
        return None
    buf = b""
    deadline = time.monotonic() + cfg.resolve_timeout
    while b"\n" not in buf:
        if cancel is not None and cancel.is_set():
            raise ResolveCancelled()
        if time.monotonic() >= deadline:
            raise ResolveError(tr("yt-dlp: resolving timed out"))
        try:
            chunk = sock.recv(1 << 16)
        except socket.timeout:
            continue
        except OSError:
            return None
        if not chunk:
            return None
        buf += chunk
    try:
        msg = json.loads(buf.split(b"\n", 1)[0].decode("utf-8", "replace"))
    except ValueError:
        return None
    return msg if isinstance(msg, dict) else None


def _service_info(url, fmt, cfg, referer, ua, cookies, cancel, client=""):
    """info from the service; None: the service is unavailable. Extraction error: ResolveError."""
    sock = _service_sock(cfg, cancel)
    if sock is None:
        return None
    try:
        req = {"cmd": "resolve", "url": url, "format": fmt, "cookies": cookies or "",
               "referer": referer or "", "ua": ua or "", "client": client or ""}
        reply = _service_request(sock, req, cfg, cancel)
    finally:
        sock.close()
    if reply is None:
        return None
    if reply.get("ok") is True and isinstance(reply.get("info"), dict):
        return reply["info"]
    if reply.get("ok") is False:
        raise ResolveError(_error_text(str(reply.get("error") or "")))
    return None


def warm(cfg):
    """Start the service and ask it to warm yt-dlp up (in the background on its side). True: sent."""
    try:
        sock = _service_sock(cfg)
    except ResolveCancelled:
        return False
    if sock is None:
        return False
    try:
        client = youtube_client(cfg)
        reply = _service_request(sock, {"cmd": "warm", "client": client}, cfg, None)
    finally:
        sock.close()
    return bool(reply and reply.get("ok") is True)


def _resolve_once(url, fmt, cfg, referer, ua, cookies, title, cancel, client):
    info = _service_info(url, fmt, cfg, referer, ua, cookies, cancel, client=client)
    if info is None:
        info = _subprocess_info(url, fmt, cfg, referer, ua, cookies, cancel, client=client)
    return media_from_info(info, referer, ua, title, client=client)


def resolve(url, cfg, referer=None, ua=None, cookies=None, title=None, max_height=None, cancel=None,
            audio_url=None):
    """Media for a link. cancel: threading.Event; when set, ResolveCancelled is raised.

    One attempt, no second client or session. A YouTube refusal (403) raises ResolveError with refused_text().
    With [youtube] player_client set, the page's referer, User-Agent and cookies are not passed on:
    googlevideo refuses such links with them.
    audio_url: separate audio track; used only for a direct media link.
    """
    # A link typed by a person (no referer, no User-Agent) may be a web page named like a media file.
    # The extension has already seen the content type of what it sends.
    if is_direct(url) and not (not referer and not ua and serves_page(url)):
        video = os.path.abspath(url) if os.path.isfile(url) else url
        return Media(video=video, audio=audio_url or None, headers=_headers(referer, ua, {}), title=title, subs=[])
    fmt = format_string(max_height or cfg.max_height, cfg.max_fps)
    youtube = is_youtube(url)
    client = youtube_client(cfg) if youtube else ""
    if client:
        referer = ua = cookies = None
    try:
        media = _resolve_once(url, fmt, cfg, referer, ua, cookies, title, cancel, client)
    except ResolveError as e:
        klog.write("resolve failed: " + re.sub(r"https?://\S+", "<url>", str(e)))
        if youtube and REFUSED_RE.search(str(e)):
            klog.write("YouTube refused while resolving")
            raise ResolveError(refused_text())
        raise
    if youtube and link_refused(media):
        klog.write("YouTube refused (403) the video link")
        raise ResolveError(refused_text())
    return media


def build_player_cmd(cfg, media, ipc_path, start, cookies, extra=()):
    cmd = list(cfg.player_cmd) + [f"--input-ipc-server={ipc_path}", "--ytdl=no"]
    if cfg.player_rotate:
        cmd.append(f"--drm-omap-rotate={cfg.player_rotate}")
    if media.title:
        cmd.append(f"--force-media-title={media.title}")
    if start and start > 0:
        cmd.append(f"--start={start}")
    ua = media.headers.get("User-Agent")
    if ua:
        cmd.append(f"--user-agent={ua}")
    ref = media.headers.get("Referer")
    if ref:
        cmd.append(f"--referrer={ref}")
    if cookies and not media.client:
        cmd += ["--cookies", f"--cookies-file={cookies}"]
    if media.audio:
        cmd.append(f"--audio-file={media.audio}")
    for s in media.subs:
        cmd.append(f"--sub-file={s}")
    cmd += list(extra)
    cmd += ["--", media.video]
    return cmd
