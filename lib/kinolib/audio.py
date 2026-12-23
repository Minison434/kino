# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Player audio: which device to pass to mpv. An empty card name leaves mpv's defaults; otherwise the card is looked up by name in /proc/asound/cards (path: KINO_ASOUND_CARDS).

Volume is software (mpv); kino does not touch hardware mixers.
"""
import os
import re
import subprocess

from .i18n import tr

NOTICE = tr("Sound card not found, playing without sound")
NO_TRACK = tr("No sound: this video has no audio track")
NO_DEVICE = tr("No audio device, playing without sound")
PACTL_TIMEOUT = 3
COMMON = ["--audio-samplerate=48000", "--volume=60", "--volume-max=100"]
# ALSA is not closed on pause and seek (otherwise mpv gets -16 Device busy when reopening)
KEEP_OPEN = ["--audio-stream-silence=yes"]
_HEADER = re.compile(r"^\s*(\d+)\s+\[")


class Plan:
    def __init__(self, args, enabled, notice=None):
        self.args = list(args)
        self.enabled = enabled
        self.notice = notice


def find_card(name, path=None):
    """Number of the card whose block in /proc/asound/cards contains name (case-insensitive), else None."""
    if not name:
        return None
    path = path or os.environ.get("KINO_ASOUND_CARDS") or "/proc/asound/cards"
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    blocks = []
    for ln in lines:
        m = _HEADER.match(ln)
        if m:
            blocks.append([int(m.group(1)), ln])
        elif blocks:
            blocks[-1][1] += "\n" + ln
    want = name.lower()
    for num, text in blocks:
        if want in text.lower():
            return num
    return None


def bluetooth_sink():
    """True if the default pulse sink is bluez. 3 s timeout; errors give False."""
    try:
        r = subprocess.run(["pactl", "get-default-sink"], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, errors="replace", timeout=PACTL_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and r.stdout.strip().startswith("bluez")


def plan(cfg):
    if cfg.audio_bluetooth and bluetooth_sink():
        return Plan(COMMON + KEEP_OPEN + ["--audio-device=alsa/pulse"], True)
    if not cfg.audio_card:
        return Plan([], True)  # no card configured: mpv picks the output itself
    num = find_card(cfg.audio_card)
    if num is not None:
        return Plan(COMMON + KEEP_OPEN + [f"--audio-device=alsa/plughw:{num},0"], True)
    return Plan(COMMON + ["--no-audio"], False, NOTICE)
