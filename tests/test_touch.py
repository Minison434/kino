# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""touch tests: gestures on packed events, Transform, find_device, TouchController (FIFO, file, errors)."""
import errno
import io
import os
import shutil
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import touch  # noqa: E402
from kinolib.touch import (  # noqa: E402
    EV_ABS, EV_SYN, ABS_MT_SLOT, ABS_MT_TRACKING_ID, ABS_MT_POSITION_X, ABS_MT_POSITION_Y,
    EVENT_FMT, EVENT_SIZE, Gestures, Transform, TouchController, find_device,
)

W, H = 1280, 800


def pack_events(events):
    """events: a list of (t, type, code, value), t in float seconds. Packed as struct input_event."""
    out = []
    for t, typ, code, val in events:
        sec = int(t)
        usec = int(round((t - sec) * 1e6))
        out.append(struct.pack(EVENT_FMT, sec, usec, typ, code, val))
    return b"".join(out)


class Seq:
    """Builder of protocol B frames: each frame ends with SYN_REPORT."""

    def __init__(self):
        self.ev = []

    def _frame(self, t, slot, items):
        self.ev.append((t, EV_ABS, ABS_MT_SLOT, slot))
        for code, val in items:
            self.ev.append((t, EV_ABS, code, val))
        self.ev.append((t, EV_SYN, 0, 0))
        return self

    def down(self, t, x, y, slot=0, tid=1):
        return self._frame(t, slot, [(ABS_MT_TRACKING_ID, tid), (ABS_MT_POSITION_X, x), (ABS_MT_POSITION_Y, y)])

    def move(self, t, x, y, slot=0):
        return self._frame(t, slot, [(ABS_MT_POSITION_X, x), (ABS_MT_POSITION_Y, y)])

    def up(self, t, slot=0):
        return self._frame(t, slot, [(ABS_MT_TRACKING_ID, -1)])

    def bytes(self):
        return pack_events(self.ev)


def run(g, packed):
    """Run packed events through Gestures, return all actions."""
    out = []
    for sec, usec, typ, code, val in struct.iter_unpack(EVENT_FMT, packed):
        out += g.feed(typ, code, val, sec + usec / 1e6)
    return out


class EventFormatTest(unittest.TestCase):
    def test_size_matches_platform(self):
        self.assertEqual(EVENT_SIZE, struct.calcsize("llHHi"))
        self.assertIn(EVENT_SIZE, (16, 24))


class GesturesTest(unittest.TestCase):
    def setUp(self):
        self.g = Gestures(W, H)

    def test_single_tap_after_window(self):
        acts = run(self.g, Seq().down(0.0, 100, 100).up(0.1).bytes())
        self.assertEqual(acts, [])
        self.assertEqual(self.g.tick(0.3), [])
        self.assertEqual(self.g.tick(0.5), [("tap",)])
        self.assertEqual(self.g.tick(0.6), [])

    def test_long_hold_is_not_tap(self):
        acts = run(self.g, Seq().down(0.0, 100, 100).up(0.5).bytes())
        self.assertEqual(acts, [])
        self.assertEqual(self.g.tick(1.0), [])

    def test_double_tap_left_seeks_back(self):
        s = Seq().down(0.0, 100, 400).up(0.1).down(0.2, 150, 400).up(0.3)
        self.assertEqual(run(self.g, s.bytes()), [("seek", -10)])
        self.assertEqual(self.g.tick(1.0), [])

    def test_double_tap_right_seeks_forward(self):
        s = Seq().down(0.0, 1000, 400).up(0.1).down(0.2, 1000, 400).up(0.3)
        self.assertEqual(run(self.g, s.bytes()), [("seek", 10)])
        self.assertEqual(self.g.tick(1.0), [])

    def test_double_tap_middle_is_single_tap(self):
        s = Seq().down(0.0, 640, 400).up(0.1).down(0.2, 640, 400).up(0.3)
        self.assertEqual(run(self.g, s.bytes()), [("tap",)])
        self.assertEqual(self.g.tick(1.0), [])

    def test_taps_far_apart_are_two_singles(self):
        s = Seq().down(0.0, 640, 400).up(0.1).down(0.6, 640, 400).up(0.7)
        self.assertEqual(run(self.g, s.bytes()), [("tap",)])
        self.assertEqual(self.g.tick(1.2), [("tap",)])

    def test_long_press_quits_from_tick_only_once(self):
        acts = run(self.g, Seq().down(0.0, 500, 400).bytes())
        self.assertEqual(acts, [])
        self.assertEqual(self.g.tick(1.19), [])
        self.assertEqual(self.g.tick(1.2), [("quit",)])
        self.assertEqual(self.g.tick(1.5), [])
        self.assertEqual(run(self.g, Seq().up(1.5).bytes()), [])
        self.assertEqual(self.g.tick(2.0), [])

    def test_horizontal_swipe_forward_seeks_on_lift(self):
        s = Seq().down(0.0, 300, 400).move(0.1, 400, 400).move(0.2, 600, 400).up(0.4)
        self.assertEqual(run(self.g, s.bytes()), [("seek", 28)])
        self.assertEqual(self.g.tick(1.0), [])

    def test_horizontal_swipe_backward_seeks_on_lift(self):
        s = Seq().down(0.0, 800, 400).move(0.1, 700, 400).move(0.2, 500, 400).up(0.4)
        self.assertEqual(run(self.g, s.bytes()), [("seek", -28)])

    def test_vertical_right_half_is_volume_steps_while_moving(self):
        s = (Seq().down(0.0, 1000, 400).move(0.1, 1000, 380).move(0.2, 1000, 350)
             .move(0.3, 1000, 300).move(0.4, 1000, 280).up(0.5))
        self.assertEqual(run(self.g, s.bytes()), [("volume", 5)] * 3)
        self.assertEqual(self.g.tick(1.0), [])

    def test_vertical_left_half_down_is_brightness(self):
        s = Seq().down(0.0, 200, 300).move(0.1, 200, 330).move(0.2, 200, 360).up(0.3)
        self.assertEqual(run(self.g, s.bytes()), [("brightness", -5)])
        self.assertEqual(self.g.tick(1.0), [])

    def test_moving_gesture_never_taps(self):
        s = Seq().down(0.0, 200, 300).move(0.1, 200, 200).up(0.2)
        run(self.g, s.bytes())
        self.assertEqual(self.g.tick(1.0), [])

    def test_second_finger_is_ignored(self):
        s = (Seq().down(0.0, 100, 100, slot=0, tid=1)
             .down(0.05, 900, 500, slot=1, tid=2)
             .move(0.1, 1000, 100, slot=1)
             .up(0.15, slot=1)
             .up(0.2, slot=0))
        self.assertEqual(run(self.g, s.bytes()), [])
        self.assertEqual(self.g.tick(0.6), [("tap",)])

    def test_second_finger_movement_does_not_seek(self):
        s = (Seq().down(0.0, 100, 100, slot=0, tid=1)
             .down(0.05, 900, 500, slot=1, tid=2)
             .move(0.1, 200, 500, slot=1)
             .move(0.15, 1200, 500, slot=1)
             .up(0.2, slot=1)
             .up(0.3, slot=0))
        self.assertEqual(run(self.g, s.bytes()), [])
        self.assertEqual(self.g.tick(1.0), [("tap",)])

    def test_gesture_after_lift_starts_fresh(self):
        s = Seq().down(0.0, 640, 400).up(0.1).down(1.0, 640, 400).up(1.1)
        # the first tap expired before the second touch: it is emitted when that one presses
        self.assertEqual(run(self.g, s.bytes()), [("tap",)])
        self.assertEqual(self.g.tick(2.0), [("tap",)])


class TransformTest(unittest.TestCase):
    def test_identity_and_clamp(self):
        t = Transform(0, 100, 0, 100, width=101, height=101)
        self.assertEqual(t.map(0, 0), (0, 0))
        self.assertEqual(t.map(100, 100), (100, 100))
        self.assertEqual(t.map(25, 50), (25, 50))
        self.assertEqual(t.map(-50, 500), (0, 100))

    def test_swap(self):
        t = Transform(0, 100, 0, 200, swap_xy=True, width=101, height=101)
        self.assertEqual(t.map(100, 0), (0, 100))
        self.assertEqual(t.map(0, 200), (100, 0))

    def test_invert_x_and_y(self):
        t = Transform(0, 100, 0, 100, invert_x=True, width=101, height=101)
        self.assertEqual(t.map(25, 0), (75, 0))
        t = Transform(0, 100, 0, 100, invert_y=True, width=101, height=101)
        self.assertEqual(t.map(0, 25), (0, 75))

    def test_swap_then_invert(self):
        t = Transform(0, 100, 0, 200, swap_xy=True, invert_y=True, width=101, height=101)
        self.assertEqual(t.map(100, 50), (25, 0))


PROC_SAMPLE = """I: Bus=0019 Vendor=0000 Product=0001 Version=0000
N: Name="Power Button"
P: Phys=LNXPWRBN/button/input0
H: Handlers=kbd event0

I: Bus=0018 Vendor=0000 Product=0000 Version=0000
N: Name="rmi4-00.fn11"
P: Phys=rmi4-00/input0
H: Handlers=event3

I: Bus=0003 Vendor=0001 Product=0001 Version=0000
N: Name="Generic Touch Pad"
P: Phys=usb-1/input0
H: Handlers=mouse0 event4
"""


class FindDeviceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-touch-")
        self.proc = os.path.join(self.tmp, "devices")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, text):
        with open(self.proc, "w", encoding="utf-8") as f:
            f.write(text)

    def test_rmi4_preferred_over_touch(self):
        self._write(PROC_SAMPLE)
        self.assertEqual(find_device("auto", self.proc), "/dev/input/event3")

    def test_touch_when_no_rmi4(self):
        self._write(PROC_SAMPLE.replace("rmi4-00.fn11", "other").replace("rmi4-00/input0", "x/input0"))
        self.assertEqual(find_device("auto", self.proc), "/dev/input/event4")

    def test_none_when_nothing_matches(self):
        self._write('N: Name="Power Button"\nP: Phys=x\nH: Handlers=kbd event0\n')
        self.assertIsNone(find_device("auto", self.proc))

    def test_missing_proc_file(self):
        self.assertIsNone(find_device("auto", os.path.join(self.tmp, "nope")))

    def test_explicit_spec_returned_as_is(self):
        self.assertEqual(find_device("/dev/input/event9", self.proc), "/dev/input/event9")


class FakeIPC:
    def __init__(self, volume=50):
        self.cmds = []
        self.volume = volume

    def command(self, args, timeout=1.0):
        self.cmds.append(list(args))
        if args[:2] == ["get_property", "volume"]:
            return {"error": "success", "data": self.volume}
        return {"error": "success"}


def _cfg():
    return SimpleNamespace(touch_device="auto", touch_swap_xy=False,
                           touch_invert_x=False, touch_invert_y=False)


class TouchControllerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-touchc-")
        self.clk = [0.0]
        self.ipc = FakeIPC()
        self.bl = os.path.join(self.tmp, "bl")
        os.makedirs(os.path.join(self.bl, "intel_backlight"))
        self._write_bl(50, 100)
        self.ident = Transform(0, 1279, 0, 799, width=W, height=H)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_bl(self, cur, mx):
        d = os.path.join(self.bl, "intel_backlight")
        with open(os.path.join(d, "brightness"), "w", encoding="utf-8") as f:
            f.write(str(cur))
        with open(os.path.join(d, "max_brightness"), "w", encoding="utf-8") as f:
            f.write(str(mx))

    def _bl_value(self):
        with open(os.path.join(self.bl, "intel_backlight", "brightness"), encoding="utf-8") as f:
            return f.read().strip()

    def _ctl(self, device):
        return TouchController(self.ipc, _cfg(), device_path=device, backlight_dir=self.bl,
                               transform=self.ident, clock=lambda: self.clk[0], width=W, height=H)

    def _data_file(self, packed):
        path = os.path.join(self.tmp, "events.bin")
        with open(path, "wb") as f:
            f.write(packed)
        return path

    def test_tap_through_fifo(self):
        fifo = os.path.join(self.tmp, "fifo")
        os.mkfifo(fifo)
        c = self._ctl(fifo)
        wfd = os.open(fifo, os.O_WRONLY)
        os.write(wfd, Seq().down(0.0, 640, 400).up(0.1).bytes())
        os.close(wfd)
        c.poll()
        self.assertEqual(self.ipc.cmds, [])
        self.clk[0] = 0.5
        c.poll()
        self.assertEqual(self.ipc.cmds, [["cycle", "pause"], ["show-progress"]])
        c.close()

    def test_second_tap_at_same_spot_without_position_events_seeks(self):
        # The kernel does not send X/Y if the slot position did not change: the second tap arrives without coordinates.
        fifo = os.path.join(self.tmp, "fifo")
        os.mkfifo(fifo)
        c = self._ctl(fifo)
        wfd = os.open(fifo, os.O_WRONLY)
        os.write(wfd, Seq().down(0.0, 1000, 400).up(0.1).bytes())
        c.poll()
        self.clk[0] = 0.1
        c.poll()
        os.write(wfd, pack_events([
            (0.2, EV_ABS, ABS_MT_SLOT, 0), (0.2, EV_ABS, ABS_MT_TRACKING_ID, 1), (0.2, EV_SYN, 0, 0),
            (0.3, EV_ABS, ABS_MT_TRACKING_ID, -1), (0.3, EV_SYN, 0, 0),
        ]))
        os.close(wfd)
        self.clk[0] = 0.3
        c.poll()
        self.clk[0] = 0.6
        c.poll()
        self.assertEqual(self.ipc.cmds, [["seek", 10, "relative"], ["show-progress"]])
        c.close()

    def test_first_tap_after_open_uses_kernel_slot_position(self):
        # The kernel does not send X/Y for an unchanged position. Values the kernel already holds
        # (from before our open) are read with EVIOCGMTSLOTS at open time.
        fifo = os.path.join(self.tmp, "fifo")
        os.mkfifo(fifo)
        xs = [1000] + [0] * 9
        ys = [400] + [0] * 9
        c = TouchController(self.ipc, _cfg(), device_path=fifo, backlight_dir=self.bl,
                            transform=self.ident, clock=lambda: self.clk[0], width=W, height=H,
                            mt_reader=lambda fd: (0, xs, ys))
        wfd = os.open(fifo, os.O_WRONLY)
        os.write(wfd, pack_events([
            (0.0, EV_ABS, ABS_MT_SLOT, 0), (0.0, EV_ABS, ABS_MT_TRACKING_ID, 1), (0.0, EV_SYN, 0, 0),
            (0.1, EV_ABS, ABS_MT_TRACKING_ID, -1), (0.1, EV_SYN, 0, 0),
        ]))
        os.close(wfd)
        c.poll()
        self.clk[0] = 0.5
        c.poll()
        self.assertEqual(self.ipc.cmds, [["cycle", "pause"], ["show-progress"]])
        c.close()

    def test_kernel_state_read_error_is_ignored(self):
        def boom(fd):
            raise OSError("ioctl does not work")
        c = TouchController(self.ipc, _cfg(), device_path=os.devnull,
                            backlight_dir=self.bl, transform=self.ident, clock=lambda: self.clk[0],
                            width=W, height=H, mt_reader=boom)
        self.assertIsNotNone(c.fd)
        c.close()

    def test_volume_swipe_from_file(self):
        path = self._data_file(Seq().down(0.0, 1000, 400).move(0.1, 1000, 350)
                               .move(0.2, 1000, 300).move(0.3, 1000, 280).up(0.4).bytes())
        c = self._ctl(path)
        c.poll()
        adds = [cmd for cmd in self.ipc.cmds if cmd[:2] == ["add", "volume"]]
        self.assertEqual(adds, [["add", "volume", 5]] * 3)
        self.assertIn(["show-text", "Volume: 50%", 1500], self.ipc.cmds)
        c.close()

    def test_brightness_swipe_writes_backlight(self):
        path = self._data_file(Seq().down(0.0, 200, 300).move(0.1, 200, 330)
                               .move(0.2, 200, 360).up(0.3).bytes())
        c = self._ctl(path)
        c.poll()
        self.assertEqual(self._bl_value(), "45")
        self.assertIn(["show-text", "Brightness: 45%", 1500], self.ipc.cmds)
        c.close()

    def test_brightness_clamped_to_minimum(self):
        self._write_bl(9, 100)
        path = self._data_file(Seq().down(0.0, 200, 300).move(0.1, 200, 360).up(0.3).bytes())
        c = self._ctl(path)
        c.poll()
        self.assertEqual(self._bl_value(), "8")
        c.close()

    def test_brightness_permission_error_shows_text(self):
        path = self._data_file(Seq().down(0.0, 200, 300).move(0.1, 200, 360).up(0.3).bytes())
        real_open = open

        def fake_open(p, mode="r", *a, **kw):
            if "w" in mode:
                raise PermissionError(errno.EACCES, "no")
            return real_open(p, mode, *a, **kw)

        c = self._ctl(path)
        with mock.patch("kinolib.touch.open", fake_open, create=True):
            c.poll()
        self.assertIn(["show-text", "Brightness: no access", 1500], self.ipc.cmds)
        c.close()

    def test_long_press_sends_quit(self):
        path = self._data_file(Seq().down(0.0, 640, 400).bytes())
        c = self._ctl(path)
        c.poll()
        self.assertEqual(self.ipc.cmds, [])
        self.clk[0] = 1.3
        c.poll()
        self.assertEqual(self.ipc.cmds, [["quit"]])
        self.assertTrue(c.quit_requested)  # for the retry logic: the exit was intentional
        c.close()

    def test_missing_device_is_noop_with_warning(self):
        buf = io.StringIO()
        with redirect_stderr(buf):
            c = self._ctl(os.path.join(self.tmp, "no-such-device"))
            c.poll()
            c.poll()
            c.close()
        self.assertEqual(self.ipc.cmds, [])
        self.assertEqual(buf.getvalue().count("kino: touch:"), 1)

    def test_device_gone_mid_play_is_noop(self):
        path = self._data_file(b"")
        c = self._ctl(path)
        with mock.patch("kinolib.touch.os.read", side_effect=OSError(errno.ENODEV, "gone")):
            buf = io.StringIO()
            with redirect_stderr(buf):
                c.poll()
        self.assertIsNone(c.fd)
        c.poll()
        c.close()
        c.close()
        self.assertEqual(self.ipc.cmds, [])

    def test_partial_event_bytes_are_kept(self):
        packed = Seq().down(0.0, 640, 400).up(0.1).bytes()
        path = os.path.join(self.tmp, "partial.bin")
        with open(path, "wb") as f:
            f.write(packed[:EVENT_SIZE + 5])
        c = self._ctl(path)
        c.poll()
        self.assertEqual(len(c._buf), 5)
        c.close()


if __name__ == "__main__":
    unittest.main()
