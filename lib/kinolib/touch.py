# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Touch control of the video: reads /dev/input/event* directly (struct + fcntl, no evdev).

Layers:
- Transform: raw panel coordinates -> screen ones (normalize, swap, invert, scale).
- Gestures: pure gesture logic without I/O; takes screen coordinates.
- find_device / abs_range: find the device and axis ranges via ioctl.
- TouchController: reads events, maps them to the screen, drives Gestures, sends commands to mpv.
"""
import errno
import fcntl
import os
import re
import struct
import sys
import time

from .i18n import tr

# struct input_event format: sec, usec, type, code, value (native).
EVENT_FMT = "llHHi"
EVENT_SIZE = struct.calcsize(EVENT_FMT)

EV_SYN = 0x00
EV_ABS = 0x03
SYN_REPORT = 0
ABS_MT_SLOT = 0x2F
ABS_MT_TRACKING_ID = 0x39
ABS_MT_POSITION_X = 0x35
ABS_MT_POSITION_Y = 0x36

EVIOCGRAB = 0x40044590
ABSINFO_FMT = "iiiiii"  # value, minimum, maximum, fuzz, flat, resolution
ABSINFO_SIZE = struct.calcsize(ABSINFO_FMT)

SLOP = 30            # px: beyond this it is a movement
TAP_MAX = 0.35       # s: longer is not a tap
DOUBLE_WINDOW = 0.30 # s: double tap window from the release of the first
LONG_PRESS = 1.2     # s: hold -> quit
STEP_PX = 40         # px per volume/brightness step
VOL_STEP = 5         # % per step
SEEK_FULL = 120      # seconds for a horizontal swipe across the whole screen
SEEK_DOUBLE = 10     # seconds for a double tap near an edge
BRIGHT_MIN = 8


def _ioc_read(nr, size, typ="E"):
    """_IOR(typ, nr, size) for Linux (x86_64 and armv7 agree for these fields)."""
    return (2 << 30) | (size << 16) | (ord(typ) << 8) | nr


EVIOCGMTSLOTS_NR = 0x0A
MT_SLOTS = 10  # how many slots we read from the kernel at open


def read_mt_state(fd, slots=MT_SLOTS):
    """(current slot, xs, ys): slot values the kernel holds from before our open (EVIOCGMTSLOTS, EVIOCGABS)."""
    size = 4 + 4 * slots
    xs = ys = None
    for code in (ABS_MT_POSITION_X, ABS_MT_POSITION_Y):
        buf = bytearray(size)
        struct.pack_into("I", buf, 0, code)
        fcntl.ioctl(fd, _ioc_read(EVIOCGMTSLOTS_NR, size), buf)
        vals = list(struct.unpack_from("%di" % slots, bytes(buf), 4))
        if code == ABS_MT_POSITION_X:
            xs = vals
        else:
            ys = vals
    buf = bytearray(ABSINFO_SIZE)
    fcntl.ioctl(fd, _ioc_read(0x40 + ABS_MT_SLOT, ABSINFO_SIZE), buf)
    cur = struct.unpack(ABSINFO_FMT, bytes(buf))[0]
    return cur, xs, ys


def abs_range(fd, code):
    """(min, max) of axis code via EVIOCGABS. ioctl error: OSError."""
    buf = bytearray(ABSINFO_SIZE)
    fcntl.ioctl(fd, _ioc_read(0x40 + code, ABSINFO_SIZE), buf)
    vals = struct.unpack(ABSINFO_FMT, bytes(buf))
    return vals[1], vals[2]


class Transform:
    """Raw coordinates -> screen: normalize 0..1, swap, invert, scale to 0..width-1 / 0..height-1."""

    def __init__(self, raw_min_x, raw_max_x, raw_min_y, raw_max_y, swap_xy=False,
                 invert_x=False, invert_y=False, width=1280, height=800):
        self.min_x = raw_min_x
        self.max_x = raw_max_x
        self.min_y = raw_min_y
        self.max_y = raw_max_y
        self.swap_xy = swap_xy
        self.invert_x = invert_x
        self.invert_y = invert_y
        self.width = width
        self.height = height

    @staticmethod
    def _norm(v, lo, hi):
        if hi <= lo:
            return 0.0
        f = (v - lo) / (hi - lo)
        return min(1.0, max(0.0, f))

    def map(self, rx, ry):
        nx = self._norm(rx, self.min_x, self.max_x)
        ny = self._norm(ry, self.min_y, self.max_y)
        if self.swap_xy:
            nx, ny = ny, nx
        if self.invert_x:
            nx = 1.0 - nx
        if self.invert_y:
            ny = 1.0 - ny
        return round(nx * (self.width - 1)), round(ny * (self.height - 1))


class Gestures:
    """Gestures of the first finger. Pure logic: feed/tick return a list of actions.

    Actions: ("tap",), ("seek", seconds), ("volume", %), ("brightness", %), ("quit",).
    Coordinates in feed are already screen ones (ABS_MT_POSITION_X/Y).
    """

    def __init__(self, width, height):
        self.width = width
        self.height = height
        self._slot = 0
        self._pending = None  # (release time, x) of a single tap inside the double tap window
        self._reset()

    def _reset(self):
        self._prim = None     # slot of the first finger
        self._px = None
        self._py = None
        self._start = None    # (x0, y0) of the first known position
        self._down_t = 0.0
        self._lift = False
        self._moved = False
        self._dir = None      # "h" | "v" after leaving the slop
        self._kind = None     # for "v": "volume" | "brightness"
        self._anchor = 0      # reference y for steps
        self._quit = False

    # --- public ---

    def feed(self, etype, code, value, t):
        out = self._expire(t)
        if etype == EV_ABS:
            if code == ABS_MT_SLOT:
                self._slot = value
            elif code == ABS_MT_TRACKING_ID:
                if value >= 0:
                    if self._prim is None:
                        self._prim = self._slot
                        self._down_t = t
                        self._px = self._py = None
                        self._start = None
                        self._lift = False
                        self._moved = False
                        self._dir = None
                        self._quit = False
                elif self._prim is not None and self._slot == self._prim:
                    self._lift = True
            elif code == ABS_MT_POSITION_X and self._slot == self._prim:
                self._px = value
            elif code == ABS_MT_POSITION_Y and self._slot == self._prim:
                self._py = value
        elif etype == EV_SYN and code == SYN_REPORT:
            out += self._frame(t)
        return out

    def tick(self, t):
        return self._expire(t) + self._long_check(t)

    # --- internal ---

    def _frame(self, t):
        out = []
        if self._prim is None:
            return out
        if self._start is None and self._px is not None and self._py is not None:
            self._start = (self._px, self._py)
        if self._start is None:
            if self._lift:
                self._reset()
            return out
        out += self._long_check(t)
        if self._lift:
            out += self._finish(t)
            self._reset()
            return out
        x0, y0 = self._start
        dx = self._px - x0
        dy = self._py - y0
        if not self._moved and max(abs(dx), abs(dy)) > SLOP:
            self._moved = True
            self._dir = "h" if abs(dx) > abs(dy) else "v"
            self._kind = "volume" if x0 >= self.width / 2 else "brightness"
            self._anchor = y0
        if self._moved and self._dir == "v":
            out += self._vertical(self._py)
        return out

    def _vertical(self, y):
        out = []
        while self._anchor - y >= STEP_PX:
            out.append((self._kind, VOL_STEP))
            self._anchor -= STEP_PX
        while y - self._anchor >= STEP_PX:
            out.append((self._kind, -VOL_STEP))
            self._anchor += STEP_PX
        return out

    def _finish(self, t):
        x0, _y0 = self._start
        if self._moved:
            if self._dir == "h":
                n = round((self._px - x0) / self.width * SEEK_FULL)
                if n:
                    return [("seek", n)]
            return []
        if self._quit:
            return []
        if t - self._down_t <= TAP_MAX:
            return self._tap(self._down_t, t, x0)
        return []

    def _long_check(self, t):
        if (self._prim is not None and self._start is not None and not self._moved
                and not self._quit and t - self._down_t >= LONG_PRESS):
            self._quit = True
            return [("quit",)]
        return []

    def _expire(self, t):
        p = self._pending
        if p is None or t - p[0] <= DOUBLE_WINDOW:
            return []
        # A second touch is in progress and may still make a double tap: wait for its release.
        if self._prim is not None and self._down_t - p[0] <= DOUBLE_WINDOW:
            return []
        self._pending = None
        return [("tap",)]

    def _tap(self, down_t, up_t, x):
        out = []
        p = self._pending
        if p is not None and down_t - p[0] <= DOUBLE_WINDOW:
            self._pending = None
            third = self.width / 3
            if p[1] < third and x < third:
                return [("seek", -SEEK_DOUBLE)]
            if p[1] >= 2 * third and x >= 2 * third:
                return [("seek", SEEK_DOUBLE)]
            return [("tap",)]
        if p is not None:
            self._pending = None
            out.append(("tap",))
        self._pending = (up_t, x)
        return out


def find_device(spec, proc_path="/proc/bus/input/devices"):
    """spec != 'auto': return as is. 'auto': from /proc/bus/input/devices: rmi4, else touch (not touchpad)."""
    if spec != "auto":
        return spec
    try:
        with open(proc_path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    devs = []
    for block in text.split("\n\n"):
        name = phys = handlers = ""
        for line in block.splitlines():
            if line.startswith("N: Name="):
                name = line[len("N: Name="):]
            elif line.startswith("P: Phys="):
                phys = line[len("P: Phys="):]
            elif line.startswith("H: Handlers="):
                handlers = line[len("H: Handlers="):]
        m = re.search(r"\bevent(\d+)\b", handlers)
        if m:
            devs.append((name.lower(), phys.lower(), f"/dev/input/event{m.group(1)}"))
    for name, phys, path in devs:
        if "rmi4" in name or "rmi4" in phys:
            return path
    for name, phys, path in devs:
        if "touchpad" not in name and ("touch" in name or "touch" in phys):
            return path
    return None


# width/height: an abstract 1280x800 gesture space, the panel is scaled into it whatever its resolution.
class TouchController:
    """Reads the panel, drives gestures, runs actions over ipc. Any device error: no-op."""

    def __init__(self, ipc, cfg, device_path=None, backlight_dir="/sys/class/backlight",
                 transform=None, ranges=None, clock=None, width=1280, height=800, mt_reader=None):
        self.ipc = ipc
        self.cfg = cfg
        self.backlight_dir = backlight_dir
        self.clock = clock or time.monotonic
        self.gestures = Gestures(width, height)
        self.fd = None
        self.transform = transform
        self._buf = b""
        self._cur_slot = 0
        self._raw = {}
        path = device_path if device_path is not None else find_device(cfg.touch_device)
        if path is None:
            self._warn("touch device not found, gestures disabled")
            return
        try:
            self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError as e:
            self._warn(f"could not open {path}: {e}, gestures disabled")
            return
        try:
            cur, xs, ys = (mt_reader or read_mt_state)(self.fd)
            self._cur_slot = cur
            for slot, (x, y) in enumerate(zip(xs or [], ys or [])):
                self._raw[slot] = [x, y]
        except OSError:
            pass  # no initial state: wait for the first X/Y as before
        try:
            if self.transform is None:
                if ranges is None:
                    ranges = (abs_range(self.fd, ABS_MT_POSITION_X), abs_range(self.fd, ABS_MT_POSITION_Y))
                (min_x, max_x), (min_y, max_y) = ranges
                self.transform = Transform(min_x, max_x, min_y, max_y, cfg.touch_swap_xy,
                                           cfg.touch_invert_x, cfg.touch_invert_y, width, height)
        except OSError as e:
            self._warn(f"ioctl {path}: {e}, gestures disabled")
            self.close()
            return
        self._grab(1)

    def _warn(self, msg):
        print(f"kino: touch: {msg}", file=sys.stderr)

    def _grab(self, val):
        try:
            fcntl.ioctl(self.fd, EVIOCGRAB, val)
        except OSError:
            pass

    def poll(self):
        if self.fd is None:
            return
        now = self.clock()
        failed = None
        while True:
            try:
                data = os.read(self.fd, EVENT_SIZE * 256)
            except OSError as e:
                if e.errno in (errno.EAGAIN, errno.EINTR):
                    break
                failed = e
                break
            if not data:
                break
            self._buf += data
        usable = len(self._buf) - len(self._buf) % EVENT_SIZE
        raw, self._buf = self._buf[:usable], self._buf[usable:]
        actions = []
        for _sec, _usec, etype, code, value in struct.iter_unpack(EVENT_FMT, raw):
            if etype == EV_ABS and code == ABS_MT_SLOT:
                self._cur_slot = value
            elif etype == EV_ABS and code in (ABS_MT_POSITION_X, ABS_MT_POSITION_Y):
                r = self._raw.setdefault(self._cur_slot, [None, None])
                r[0 if code == ABS_MT_POSITION_X else 1] = value
                if r[0] is not None and r[1] is not None:
                    sx, sy = self.transform.map(r[0], r[1])
                    actions += self.gestures.feed(EV_ABS, ABS_MT_POSITION_X, sx, now)
                    actions += self.gestures.feed(EV_ABS, ABS_MT_POSITION_Y, sy, now)
                continue
            elif etype == EV_ABS and code == ABS_MT_TRACKING_ID and value >= 0:
                # The kernel does not send a position unchanged on a slot: a repeated tap on the same spot
                # would arrive without coordinates. Take the slot cache; new X/Y from this frame overwrite it.
                actions += self.gestures.feed(etype, code, value, now)
                r = self._raw.get(self._cur_slot)
                if r is not None and r[0] is not None and r[1] is not None:
                    sx, sy = self.transform.map(r[0], r[1])
                    actions += self.gestures.feed(EV_ABS, ABS_MT_POSITION_X, sx, now)
                    actions += self.gestures.feed(EV_ABS, ABS_MT_POSITION_Y, sy, now)
                continue
            actions += self.gestures.feed(etype, code, value, now)
        actions += self.gestures.tick(now)
        for a in actions:
            self._run(a)
        if failed is not None:
            self._warn(f"touch device lost ({failed}), gestures disabled")
            self.close()

    quit_requested = False

    def close(self):
        if self.fd is None:
            return
        self._grab(0)
        try:
            os.close(self.fd)
        except OSError:
            pass
        self.fd = None

    def _run(self, a):
        ipc = self.ipc
        kind = a[0]
        if kind == "tap":
            ipc.command(["cycle", "pause"], timeout=0.5)
            ipc.command(["show-progress"], timeout=0.5)
        elif kind == "seek":
            ipc.command(["seek", a[1], "relative"], timeout=0.5)
            ipc.command(["show-progress"], timeout=0.5)
        elif kind == "volume":
            ipc.command(["add", "volume", a[1]], timeout=0.5)
            r = ipc.command(["get_property", "volume"], timeout=0.5)
            if r is not None and r.get("error") == "success":
                v = r.get("data")
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    ipc.command(["show-text", tr("Volume: {n}%").format(n=round(v)), 1500], timeout=0.5)
        elif kind == "brightness":
            self._brightness(a[1])
        elif kind == "quit":
            self.quit_requested = True  # long press "quit": the user left on purpose
            ipc.command(["quit"], timeout=0.5)

    def _brightness(self, d):
        try:
            names = sorted(n for n in os.listdir(self.backlight_dir)
                           if os.path.isdir(os.path.join(self.backlight_dir, n)))
        except OSError:
            return
        if not names:
            return
        bdir = os.path.join(self.backlight_dir, names[0])
        try:
            with open(os.path.join(bdir, "max_brightness"), encoding="utf-8") as f:
                mx = int(f.read().strip())
            if mx <= 0:
                return
            with open(os.path.join(bdir, "brightness"), encoding="utf-8") as f:
                cur = int(f.read().strip())
            new = max(min(BRIGHT_MIN, mx), min(mx, cur + round(d * mx / 100)))
            with open(os.path.join(bdir, "brightness"), "w", encoding="utf-8") as f:
                f.write(str(new))
        except PermissionError:
            self.ipc.command(["show-text", tr("Brightness: no access"), 1500], timeout=0.5)
            return
        except (OSError, ValueError):
            return
        self.ipc.command(["show-text", tr("Brightness: {n}%").format(n=round(new * 100 / mx)), 1500], timeout=0.5)
