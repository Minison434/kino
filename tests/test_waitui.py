# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Waiting window: contrast, size, touch, cancel within 1 s.

GUI tests start their own Xvfb (skipped without Xvfb or GTK). Resolve cancel tests need no GUI.
"""
import os
import shutil
import subprocess
import sys
import time
import types
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))
PY = sys.executable
XVFB = shutil.which("Xvfb")

from kinolib import cli, resolve, waitproc, waitui  # noqa: E402


def _start_xvfb():
    """Own Xvfb: -displayfd picks a free display. (process, ':N') or (None, None)."""
    r, w = os.pipe()
    try:
        p = subprocess.Popen([XVFB, "-displayfd", str(w), "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             pass_fds=(w,))
    except OSError:
        os.close(r)
        os.close(w)
        return None, None
    os.close(w)
    end = time.monotonic() + 15
    buf = b""
    os.set_blocking(r, False)
    while time.monotonic() < end and b"\n" not in buf:
        try:
            chunk = os.read(r, 64)
        except BlockingIOError:
            chunk = None
        if chunk == b"":
            break  # Xvfb exited without opening a display
        if chunk:
            buf += chunk
        else:
            time.sleep(0.05)
    os.close(r)
    if b"\n" in buf and p.poll() is None:
        return p, ":" + buf.split(b"\n", 1)[0].decode("ascii", "replace").strip()
    if p.poll() is None:
        p.kill()
    p.wait()
    return None, None


class GuiTest(unittest.TestCase):
    xvfb = None

    @classmethod
    def setUpClass(cls):
        if XVFB is None:
            raise unittest.SkipTest("no Xvfb")
        # the gi override of Gtk sets initialized at import: DISPLAY is set before the first gi import
        cls.xvfb, disp = _start_xvfb()
        if disp is None:
            raise unittest.SkipTest("Xvfb did not start")
        os.environ["DISPLAY"] = disp
        try:
            Gtk = waitui.load_gtk()[0]
        except (ImportError, ValueError) as e:
            raise unittest.SkipTest(f"no GTK: {e}")
        if not Gtk.init_check([])[0]:
            raise unittest.SkipTest("GTK did not open a display")

    @classmethod
    def tearDownClass(cls):
        if cls.xvfb is not None:
            cls.xvfb.kill()
            cls.xvfb.wait()

    def build(self, title="", calls=None):
        calls = [] if calls is None else calls
        w = waitui.build(title, lambda: calls.append(1))
        w.win.show_all()
        self.flush()
        return w, calls

    def flush(self, secs=0.3):
        Gtk = waitui.load_gtk()[0]
        end = time.monotonic() + secs
        while time.monotonic() < end:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(0.01)

    def root_center(self, w, widget):
        gw = w.win.get_window()
        o = gw.get_origin()
        ox, oy = o[-2], o[-1]
        a = widget.get_allocation()
        return ox + a.x + a.width // 2, oy + a.y + a.height // 2, ox, oy, a

    def touch(self, w, x_root, y_root):
        """Touch on the button: BEGIN + END, delivered through the button's touch-event signal.

        Gtk.main_do_event with a synthetic TOUCH does not deliver the event to the widget in Xvfb (checked),
        so the signal is emitted directly; the real GDK path is not checked.
        """
        Gdk = waitui.load_gtk()[1]
        for typ in (Gdk.EventType.TOUCH_BEGIN, Gdk.EventType.TOUCH_END):
            ev = Gdk.Event.new(typ)
            ev.touch.window = w.win.get_window()
            ev.touch.x = ev.touch.x_root = float(x_root)
            ev.touch.y = ev.touch.y_root = float(y_root)
            ev.touch.emulating_pointer = False
            ev.touch.device = Gdk.Display.get_default().get_default_seat().get_pointer()
            ev.touch.time = 1
            w.btn.emit("touch-event", ev)
        self.flush(0.1)

    def test_default_size_within_600x340(self):
        w, _ = self.build("T")
        dw, dh = w.win.get_default_size()
        self.assertLessEqual(dw, 600)
        self.assertLessEqual(dh, 340)

    def test_long_title_window_stays_within_600x340(self):
        title = "a very long name of a series episode " * 40
        w, _ = self.build(title)
        self.assertLessEqual(w.win.get_size()[0], 600)
        self.assertLessEqual(w.win.get_size()[1], 340)
        nat = w.win.get_child().get_preferred_size()[1]
        self.assertLessEqual(nat.width, 600)
        self.assertLessEqual(nat.height, 340)

    def test_title_two_lines_ellipsized(self):
        Gtk, Gdk, GLib, Pango = waitui.load_gtk()
        w, _ = self.build("word " * 200)
        labels = [c for c in w.win.get_child().get_children() if isinstance(c, Gtk.Label)]
        title = labels[1]
        self.assertEqual(title.get_lines(), 2)
        self.assertEqual(title.get_ellipsize(), Pango.EllipsizeMode.END)

    def test_button_size_and_fully_visible(self):
        w, _ = self.build("T")
        self.assertGreaterEqual(w.btn.get_allocated_width(), 320)
        self.assertGreaterEqual(w.btn.get_allocated_height(), 72)
        ww, wh = w.win.get_size()
        _, _, _, _, a = self.root_center(w, w.btn)
        self.assertLessEqual(a.x + a.width, ww)
        self.assertLessEqual(a.y + a.height, wh)

    def test_button_colours_dark_theme(self):
        Gtk = waitui.load_gtk()[0]
        w, _ = self.build("T")
        bg = w.btn.get_style_context().get_background_color(Gtk.StateFlags.NORMAL)
        self.assertAlmostEqual(bg.red, 0x15 / 255, places=2)
        self.assertAlmostEqual(bg.green, 0x65 / 255, places=2)
        self.assertAlmostEqual(bg.blue, 0xC0 / 255, places=2)
        fg = w.btn.get_child().get_style_context().get_color(Gtk.StateFlags.NORMAL)
        self.assertGreaterEqual(fg.red, 0.99)
        self.assertGreaterEqual(fg.green, 0.99)
        self.assertGreaterEqual(fg.blue, 0.99)
        head = w.head.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        self.assertGreaterEqual(head.red, 0.99)

    def test_mouse_click_cancels_once(self):
        w, calls = self.build("T")
        w.btn.clicked()
        w.btn.clicked()
        self.flush(0.1)
        self.assertEqual(len(calls), 1)

    def test_touch_tap_on_button_cancels_once(self):
        w, calls = self.build("T")
        x, y, *_ = self.root_center(w, w.btn)
        self.touch(w, x, y)
        self.assertEqual(len(calls), 1)

    def test_touch_tap_then_emulated_click_still_once(self):
        w, calls = self.build("T")
        x, y, *_ = self.root_center(w, w.btn)
        self.touch(w, x, y)
        w.btn.clicked()
        self.flush(0.1)
        self.assertEqual(len(calls), 1)

    def test_touch_outside_button_no_cancel(self):
        w, calls = self.build("T")
        self.touch(w, 1200, 790)
        self.assertEqual(len(calls), 0)


class CancelTest(unittest.TestCase):
    """Cancelling a resolve: a hung resolve is not waited for more than 0.7 s after the window is cancelled."""

    def setUp(self):
        self.orig_resolve = resolve.resolve
        self.orig_spawn = waitproc.spawn
        self.args = types.SimpleNamespace(url="https://www.example.invalid/v?x=1", referer=None, ua=None,
                                          cookies=None, title="T", max_height=None, audio_url=None)

    def tearDown(self):
        resolve.resolve = self.orig_resolve
        waitproc.spawn = self.orig_spawn

    def test_blocking_resolver_ignoring_cancel_raises_in_time(self):
        def blocker(*_a, **_k):
            time.sleep(5)
            return None

        import tempfile
        tmp = tempfile.mkdtemp(prefix="kino-wt-blk-")
        exitfile = os.path.join(tmp, "exit")

        def fake_window(title=""):
            # cancel window: writes the exit moment (CLOCK_MONOTONIC is common to processes) and exits with 10
            return subprocess.Popen([PY, "-c", "import sys,time; time.sleep(0.3); "
                                     f"open({exitfile!r},'w').write(repr(time.monotonic())); sys.exit(10)"],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)

        resolve.resolve = blocker
        waitproc.spawn = fake_window
        try:
            with self.assertRaises(resolve.ResolveCancelled):
                cli._resolve_waiting(self.args, types.SimpleNamespace())
            raised = time.monotonic()
            with open(exitfile, encoding="utf-8") as f:
                cancel_at = float(f.read())
            self.assertLess(raised - cancel_at, 1.0, f"cancel took {raised - cancel_at:.2f} s")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_slow_ytdlp_killed_and_cancel_fast(self):
        import tempfile
        tmp = tempfile.mkdtemp(prefix="kino-wt-slow-")
        try:
            slow = os.path.join(tmp, "slow_ytdlp.py")
            pidfile = os.path.join(tmp, "pid")
            exitfile = os.path.join(tmp, "exit")
            with open(slow, "w", encoding="utf-8") as f:
                f.write("import os,sys,time\n"
                        "open(sys.argv[1],'w').write(str(os.getpid()))\n"
                        "time.sleep(60)\n")

            def fake_window(title=""):
                # the window waits for the pid from yt-dlp, 0.3 s later writes the exit moment and exits with 10
                while not os.path.exists(pidfile):
                    time.sleep(0.05)
                return subprocess.Popen([PY, "-c", "import sys,time; time.sleep(0.3); "
                                         f"open({exitfile!r},'w').write(repr(time.monotonic())); sys.exit(10)"],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)

            waitproc.spawn = fake_window
            cfg = types.SimpleNamespace(yt_dlp=[PY, slow, pidfile], resolve_timeout=60, max_height=720,
                                        max_fps=60, resolve_service=False)
            with self.assertRaises(resolve.ResolveCancelled):
                cli._resolve_waiting(self.args, cfg)
            raised = time.monotonic()
            with open(exitfile, encoding="utf-8") as f:
                cancel_at = float(f.read())
            self.assertLess(raised - cancel_at, 1.0, f"cancel took {raised - cancel_at:.2f} s")
            with open(pidfile, encoding="utf-8") as f:
                pid = int(f.read())
            alive = True
            try:
                with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
                    alive = f.read().split(")")[-1].split()[0] != "Z"
            except OSError:
                alive = False
            self.assertFalse(alive, "yt-dlp orphaned after cancel")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
