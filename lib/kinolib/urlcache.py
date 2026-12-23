# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Cache of resolved links: ~/.cache/kino/urls.json, key (url, format, has cookies).

Stored only if video (and audio) have an expiry (expire= in the query or /expire/N/ in the path).
Valid until min(expire) - 600 s. At most 100 entries. Mode 0600. A broken file counts as empty.
"""
import json
import os
import re
import time
from urllib.parse import parse_qs, urlsplit

from . import resolve

MAX = 100
MARGIN = 600
_EXPIRE_PATH = re.compile(r"/expire/(\d+)(/|$)")


def default_path():
    return os.path.join(os.path.expanduser("~"), ".cache", "kino", "urls.json")


def make_key(url, fmt, cookies):
    return json.dumps([url, fmt, bool(cookies)], ensure_ascii=False)


def expiry_of(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    q = parse_qs(parts.query).get("expire")
    if q and q[0].isdigit():
        return int(q[0])
    m = _EXPIRE_PATH.search(parts.path)
    if m:
        return int(m.group(1))
    return None


def media_expiry(media):
    exps = [expiry_of(media.video)]
    if media.audio:
        exps.append(expiry_of(media.audio))
    if any(e is None for e in exps):
        return None
    return min(exps)


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path, data):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def put(key, media, path=None, now=None):
    """True: stored. No expiry or already expired: not stored."""
    path = path or default_path()
    now = time.time() if now is None else now
    exp = media_expiry(media)
    if exp is None or exp - MARGIN <= now:
        return False
    data = _load(path)
    data.pop(key, None)
    data[key] = {
        "until": exp - MARGIN,
        "media": {"video": media.video, "audio": media.audio, "headers": media.headers,
                  "title": media.title, "subs": media.subs, "client": media.client,
                  "no_audio": media.no_audio},
    }
    if len(data) > MAX:
        data = dict(list(data.items())[-MAX:])
    try:
        _save(path, data)
    except OSError:
        return False
    return True


def get(key, path=None, now=None):
    """resolve.Media or None (missing, expired, broken)."""
    path = path or default_path()
    now = time.time() if now is None else now
    data = _load(path)
    entry = data.get(key)
    if not isinstance(entry, dict):
        return None
    until = entry.get("until")
    m = entry.get("media")
    if not isinstance(until, (int, float)) or isinstance(until, bool) or not isinstance(m, dict):
        return None
    if not isinstance(m.get("video"), str) or not m["video"]:
        return None
    if until <= now:
        drop(key, path)
        return None
    headers = m.get("headers") if isinstance(m.get("headers"), dict) else {}
    subs = m.get("subs") if isinstance(m.get("subs"), list) else []
    audio = m.get("audio") if isinstance(m.get("audio"), str) else None
    client = m.get("client") if isinstance(m.get("client"), str) else ""
    no_audio = m.get("no_audio") is True
    return resolve.Media(video=m["video"], audio=audio, headers=headers, title=m.get("title"), subs=subs,
                         client=client, no_audio=no_audio)


def drop(key, path=None):
    path = path or default_path()
    data = _load(path)
    if key in data:
        data.pop(key)
        try:
            _save(path, data)
        except OSError:
            pass
