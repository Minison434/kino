# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""YouTube without a browser: search (youtubei), channel resolving, Atom feeds of channels, local storage.

stdlib only, no GTK. Network: urllib, 15 s timeout. Parsers are pure functions.
Network and parsing errors: YtError with a localized text.
"""
import concurrent.futures
import datetime
import json
import os
import re
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from .i18n import tr, views_text, youtube_locale

TIMEOUT = 15
MAX_SEARCH = 24
MAX_FEED = 40
MAX_HISTORY = 100
PARALLEL = 4

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:120.0) Gecko/20100101 Firefox/120.0"
CONTEXT = {"client": {"clientName": "WEB", "clientVersion": "2.20260101.00.00", "hl": youtube_locale()[0], "gl": youtube_locale()[1]}}
SEARCH_URL = "https://www.youtube.com/youtubei/v1/search?prettyPrint=false"
RESOLVE_URL = "https://www.youtube.com/youtubei/v1/navigation/resolve_url?prettyPrint=false"
FEED_URL = "https://www.youtube.com/feeds/videos.xml?channel_id="
WATCH_URL = "https://www.youtube.com/watch?v="

ATOM = "{http://www.w3.org/2005/Atom}"
YT_NS = "{http://www.youtube.com/xml/schemas/2015}"
MEDIA_NS = "{http://search.yahoo.com/mrss/}"

_CHANNEL_ID_RE = re.compile(r"^UC[\w-]{22}$")
_CHANNEL_URL_RE = re.compile(r"youtube\.com/channel/(UC[\w-]{22})")
_HANDLE_RE = re.compile(r"(?:youtube\.com/)?(@[\w.\-]+)")


class YtError(Exception):
    """Error of a YouTube request or of parsing the reply."""


# ---------- network ----------

def _post_json(url, payload):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "Accept-Language": youtube_locale()[0],
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError) as e:
        raise YtError(tr("No reply from YouTube: {e}").format(e=e))


def _get_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.read()
    except OSError as e:
        raise YtError(tr("No reply from YouTube: {e}").format(e=e))


# ---------- parsing (pure functions) ----------

def _text(node):
    """Text from {simpleText} or {runs:[{text}]}."""
    if not isinstance(node, dict):
        return ""
    if "simpleText" in node:
        return str(node["simpleText"])
    runs = node.get("runs")
    if isinstance(runs, list):
        return "".join(str(r.get("text", "")) for r in runs if isinstance(r, dict))
    return ""


def _thumb(video_id):
    return f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"


def _walk_renderers(obj, name, out):
    """Collect all objects under key name (without descending into found ones)."""
    if isinstance(obj, dict):
        if name in obj and isinstance(obj[name], dict):
            out.append(obj[name])
            return
        for v in obj.values():
            _walk_renderers(v, name, out)
    elif isinstance(obj, list):
        for v in obj:
            _walk_renderers(v, name, out)


def parse_search(data, limit=MAX_SEARCH):
    """youtubei/v1/search reply -> list of videos without duplicates."""
    renderers = []
    _walk_renderers(data, "videoRenderer", renderers)
    result, seen = [], set()
    for r in renderers:
        vid = r.get("videoId")
        if not isinstance(vid, str) or not vid or vid in seen:
            continue
        seen.add(vid)
        views = _text(r.get("shortViewCountText")) or _text(r.get("viewCountText"))
        channel = _text(r.get("longBylineText")) or _text(r.get("ownerText"))
        result.append({
            "id": vid,
            "title": _text(r.get("title")),
            "channel": channel,
            "duration": _text(r.get("lengthText")),
            "views": views,
            "published": _text(r.get("publishedTimeText")),
            "thumb": _thumb(vid),
        })
        if len(result) >= limit:
            break
    return result


def parse_resolve(data):
    """navigation/resolve_url reply -> channel browseId or None."""
    found = []
    _walk_renderers(data.get("endpoint") if isinstance(data, dict) else None, "browseEndpoint", found)
    for b in found:
        bid = b.get("browseId")
        if isinstance(bid, str) and _CHANNEL_ID_RE.match(bid):
            return bid
    return None


def _format_views(raw):
    try:
        return views_text(int(raw))
    except (TypeError, ValueError):
        return ""


def parse_feed(xml_bytes):
    """Channel Atom feed -> (channel name, [(iso_published, video), ...]) in feed order."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        raise YtError(tr("Channel feed not parsed: {e}").format(e=e))
    name = ""
    t = root.find(ATOM + "title")
    if t is not None and t.text:
        name = t.text.strip()
    items = []
    seen = set()
    for entry in root.findall(ATOM + "entry"):
        vid_el = entry.find(YT_NS + "videoId")
        if vid_el is None or not (vid_el.text or "").strip():
            continue
        vid = vid_el.text.strip()
        if vid in seen:
            continue
        seen.add(vid)
        title_el = entry.find(ATOM + "title")
        author = entry.find(ATOM + "author/" + ATOM + "name")
        pub_el = entry.find(ATOM + "published")
        iso = (pub_el.text or "").strip() if pub_el is not None else ""
        views = ""
        stat = entry.find(MEDIA_NS + "group/" + MEDIA_NS + "community/" + MEDIA_NS + "statistics")
        if stat is not None:
            views = _format_views(stat.get("views"))
        items.append((iso, {
            "id": vid,
            "title": (title_el.text or "").strip() if title_el is not None else "",
            "channel": (author.text or "").strip() if author is not None and author.text else name,
            "duration": "",
            "views": views,
            "published": iso[:10],
            "thumb": _thumb(vid),
        }))
    return name, items


# ---------- public API ----------

def search(query):
    """Search videos by a string. Empty query -> YtError."""
    q = (query or "").strip()
    if not q:
        raise YtError(tr("Empty query"))
    data = _post_json(SEARCH_URL, {"context": CONTEXT, "query": q})
    return parse_search(data)


def resolve_channel(text):
    """'UC...' id, channel link or '@handle' -> channel id. Otherwise YtError."""
    t = (text or "").strip()
    if _CHANNEL_ID_RE.match(t):
        return t
    m = _CHANNEL_URL_RE.search(t)
    if m:
        return m.group(1)
    m = _HANDLE_RE.search(t)
    if not m:
        raise YtError(tr("Need an @handle, a channel link or an id like UC..."))
    url = "https://www.youtube.com/" + m.group(1)
    data = _post_json(RESOLVE_URL, {"context": CONTEXT, "url": url})
    cid = parse_resolve(data)
    if not cid:
        raise YtError(tr("Channel {name} not found").format(name=m.group(1)))
    return cid


def channel_feed_with_name(channel_id):
    """Channel feed -> (name, [videos]). channel_id is a UC... id."""
    if not _CHANNEL_ID_RE.match(channel_id or ""):
        raise YtError(tr("Bad channel id"))
    name, items = parse_feed(_get_text(FEED_URL + channel_id))
    return name, [v for _, v in items]


def channel_feed(channel_id):
    """Channel feed -> [videos] (same shape as search)."""
    return channel_feed_with_name(channel_id)[1]


def subscriptions_feed(channel_ids, errors=None):
    """Merged feed of channels, newest first, at most MAX_FEED.

    A failure of one channel does not break the rest: the error text goes to errors (a list) if given.
    """
    ids = []
    for c in channel_ids:
        if c not in ids:
            ids.append(c)
    merged, seen = [], set()

    def fetch(cid):
        name, items = parse_feed(_get_text(FEED_URL + cid))
        return cid, items

    with concurrent.futures.ThreadPoolExecutor(max_workers=PARALLEL) as pool:
        futures = {pool.submit(fetch, cid): cid for cid in ids}
        for fut in concurrent.futures.as_completed(futures):
            cid = futures[fut]
            try:
                _, items = fut.result()
            except Exception as e:  # one channel must not break the rest
                if errors is not None:
                    errors.append(f"{cid}: {e}")
                continue
            for iso, video in items:
                if video["id"] in seen:
                    continue
                seen.add(video["id"])
                merged.append((iso, video))
    merged.sort(key=lambda p: p[0], reverse=True)
    return [v for _, v in merged[:MAX_FEED]]


# ---------- storage ----------

def _xdg(env_name, fallback):
    base = os.environ.get(env_name) or os.path.join(os.path.expanduser("~"), fallback)
    return os.path.join(base, "kino")


def channels_path():
    return os.path.join(_xdg("XDG_CONFIG_HOME", ".config"), "channels.json")


def history_path():
    return os.path.join(_xdg("XDG_STATE_HOME", ".local/state"), "history.json")


def prefs_path():
    return os.path.join(_xdg("XDG_STATE_HOME", ".local/state"), "youtube.json")


QUALITIES = (480, 720)
DEFAULT_QUALITY = 480


def _read_list(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _write_atomic(path, data):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_channels(path=None):
    """[{id,name}]. A broken file or junk entries are skipped / give empty."""
    out = []
    for item in _read_list(path or channels_path()):
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]:
            out.append({"id": item["id"], "name": str(item.get("name") or item["id"])})
    return out


def save_channels(channels, path=None):
    _write_atomic(path or channels_path(), [{"id": c["id"], "name": c["name"]} for c in channels])


def add_channel(channel_id, name, path=None):
    chans = load_channels(path)
    if any(c["id"] == channel_id for c in chans):
        return chans
    chans.append({"id": channel_id, "name": name})
    save_channels(chans, path)
    return chans


def remove_channel(channel_id, path=None):
    chans = [c for c in load_channels(path) if c["id"] != channel_id]
    save_channels(chans, path)
    return chans


def load_history(path=None):
    out = []
    for item in _read_list(path or history_path()):
        if isinstance(item, dict) and isinstance(item.get("url"), str) and item["url"]:
            out.append(item)
    return out[:MAX_HISTORY]


def save_history(items, path=None):
    _write_atomic(path or history_path(), items[:MAX_HISTORY])


def load_quality(path=None):
    """Quality 480 or 720, 480 by default."""
    try:
        with open(path or prefs_path(), "r", encoding="utf-8") as f:
            q = json.load(f).get("quality")
    except (OSError, ValueError, AttributeError):
        return DEFAULT_QUALITY
    return q if q in QUALITIES else DEFAULT_QUALITY


def save_quality(q, path=None):
    if q not in QUALITIES:
        raise YtError(tr("Quality: 480 or 720"))
    _write_atomic(path or prefs_path(), {"quality": q})


def add_history(video, path=None):
    """Put a video at the head of history: video['url'] or WATCH_URL+video['id']; unique by url; at most MAX_HISTORY."""
    url = video.get("url") or WATCH_URL + video["id"]
    entry = {
        "url": url,
        "title": video.get("title", ""),
        "channel": video.get("channel", ""),
        "duration": video.get("duration", ""),
        "thumb": video.get("thumb", ""),
        "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    }
    items = [i for i in load_history(path) if i["url"] != url]
    items.insert(0, entry)
    save_history(items, path)
    return items


def clear_history(path=None):
    save_history([], path)
