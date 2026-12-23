# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""kino config: configparser. Path: $KINO_CONF, otherwise /etc/kino.conf. No file: defaults."""
import configparser
import os
import re
import shlex

from .i18n import tr

DEFAULT_PATH = "/etc/kino.conf"

DEFAULTS = {
    "player": {
        "cmd": "mpv --fs",
        "env": "",
        "rotate": "",
    },
    "vt": {
        "enter": "",
        "leave": "",
    },
    "limits": {
        "start_timeout": "60",
        "hang_timeout": "30",
        "resolve_timeout": "180",
        "max_height": "720",
        "max_fps": "60",
        "stall_timeout": "8",
        "stall_start_timeout": "30",
        "audio_start_timeout": "20",
    },
    "audio": {
        "card": "",
        "bluetooth": "no",
    },
    "resolve": {"yt_dlp": "yt-dlp", "service": "yes"},
    "youtube": {"player_client": ""},
    "inhibit": {
        "gnome": "gnome-session-inhibit --app-id kino --reason kino-video --inhibit idle:suspend --inhibit-only",
        "systemd": "systemd-inhibit --what=idle --who=kino --why=kino-video --mode=block sleep infinity",
        "pause_release": "600",
    },
    "touch": {
        "enabled": "no",
        "device": "auto",
        "swap_xy": "no",
        "invert_x": "no",
        "invert_y": "no",
    },
    "calm": {"browser": "no"},
}


class ConfigError(Exception):
    """Config error."""


def _cmd(section, key, value):
    try:
        return shlex.split(value)
    except ValueError as e:
        raise ConfigError(f"[{section}] {key}: {e}")


def _opt_cmd(section, key, value):
    value = value.strip()
    if not value:
        return None
    return _cmd(section, key, value)


def _env(value):
    result = {}
    for tok in value.split():
        k, sep, v = tok.partition("=")
        if not sep or not k:
            raise ConfigError(tr("[player] env: expected K=V, got {tok}").format(tok=repr(tok)))
        result[k] = v
    return result


def _int(parser, section, key):
    try:
        return int(parser.get(section, key))
    except ValueError:
        raise ConfigError(tr("[{section}] {key}: an integer is required").format(section=section, key=key))


def _bool(parser, section, key):
    try:
        return parser.getboolean(section, key)
    except ValueError:
        raise ConfigError(tr("[{section}] {key}: yes or no is required").format(section=section, key=key))


class Config:
    def __init__(self, parser):
        g = parser.get
        self.player_cmd = _cmd("player", "cmd", g("player", "cmd"))
        if not self.player_cmd:
            raise ConfigError(tr("[player] cmd is empty"))
        self.player_env = _env(g("player", "env"))
        self.vt_enter = _opt_cmd("vt", "enter", g("vt", "enter"))
        self.vt_leave = _opt_cmd("vt", "leave", g("vt", "leave"))
        self.vt_timeout = 15
        self.start_timeout = _int(parser, "limits", "start_timeout")
        self.hang_timeout = _int(parser, "limits", "hang_timeout")
        self.resolve_timeout = _int(parser, "limits", "resolve_timeout")
        self.max_height = _int(parser, "limits", "max_height")
        self.max_fps = _int(parser, "limits", "max_fps")
        self.stall_timeout = _int(parser, "limits", "stall_timeout")
        self.stall_start_timeout = _int(parser, "limits", "stall_start_timeout")
        self.audio_start_timeout = _int(parser, "limits", "audio_start_timeout")
        self.player_rotate = g("player", "rotate").strip()
        self.audio_card = g("audio", "card").strip()
        self.audio_bluetooth = _bool(parser, "audio", "bluetooth")
        self.resolve_service = _bool(parser, "resolve", "service")
        self.yt_dlp = _cmd("resolve", "yt_dlp", g("resolve", "yt_dlp"))
        if not self.yt_dlp:
            raise ConfigError(tr("[resolve] yt_dlp is empty"))
        self.youtube_player_client = g("youtube", "player_client").strip()
        if not re.fullmatch(r"[A-Za-z0-9_,-]*", self.youtube_player_client):
            raise ConfigError(tr("[youtube] player_client: letters, digits, _ - and commas only"))
        self.inhibit_gnome = _opt_cmd("inhibit", "gnome", g("inhibit", "gnome"))
        self.inhibit_systemd = _opt_cmd("inhibit", "systemd", g("inhibit", "systemd"))
        self.inhibit_pause_release = _int(parser, "inhibit", "pause_release")
        self.touch_enabled = _bool(parser, "touch", "enabled")
        self.touch_device = g("touch", "device")
        self.touch_swap_xy = _bool(parser, "touch", "swap_xy")
        self.touch_invert_x = _bool(parser, "touch", "invert_x")
        self.touch_invert_y = _bool(parser, "touch", "invert_y")
        self.calm_browser = _bool(parser, "calm", "browser")


def load(path=None):
    """Load the config. path=None: take it from KINO_CONF or /etc/kino.conf."""
    if path is None:
        path = os.environ.get("KINO_CONF") or DEFAULT_PATH
    parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"))
    parser.read_dict(DEFAULTS)
    try:
        parser.read(path, encoding="utf-8")
    except (OSError, configparser.Error) as e:
        raise ConfigError(f"{path}: {e}")
    return Config(parser)
