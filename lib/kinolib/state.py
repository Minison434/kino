# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Watch positions: $XDG_STATE_HOME/kino/positions.json, keyed by the original url argument."""
import json
import os
import time

MAX_ENTRIES = 500
MIN_POS = 15.0
END_MARGIN = 60.0


def state_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "kino")


def positions_path():
    return os.path.join(state_dir(), "positions.json")


def _read():
    try:
        with open(positions_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data):
    os.makedirs(state_dir(), exist_ok=True)
    path = positions_path()
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def save(url, pos, duration):
    data = _read()
    data.pop(url, None)
    near_end = bool(duration) and pos > duration - END_MARGIN
    if pos >= MIN_POS and not near_end:
        data[url] = {
            "pos": float(pos),
            "duration": float(duration) if duration else None,
            "ts": time.time(),
        }
    if len(data) > MAX_ENTRIES:
        # dict keeps order: pop+insert on save puts the newest at the end
        data = dict(list(data.items())[-MAX_ENTRIES:])
    _write(data)


def load(url):
    entry = _read().get(url)
    if isinstance(entry, dict):
        pos = entry.get("pos")
        if isinstance(pos, (int, float)) and not isinstance(pos, bool):
            return float(pos)
    return 0.0
