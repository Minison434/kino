# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""bin/kino-youtube: import without a display does not crash; under Xvfb a smoke run of all tabs, a tap on a card, peak RSS."""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(REPO, "bin", "kino-youtube")
FIX = os.path.join(REPO, "tests", "fixtures")

# child process: everything touching GTK lives apart (needs Xvfb)
CHILD = r'''
import importlib.machinery, importlib.util, json, os, sys, time, urllib.request
from unittest import mock
from gi.repository import GLib, Gdk, GdkPixbuf

BIN, FIX, TMP = sys.argv[1], sys.argv[2], sys.argv[3]
loader = importlib.machinery.SourceFileLoader("kino_youtube", BIN)
spec = importlib.util.spec_from_loader("kino_youtube", loader)
mod = importlib.util.module_from_spec(spec)
loader.exec_module(mod)
from kinolib import ytapi

with open(os.path.join(FIX, "search_sample.json"), encoding="utf-8") as f:
    VIDEOS = ytapi.parse_search(json.load(f))
pb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 320, 180)
pb.fill(0x3366ccff)
PNG = os.path.join(TMP, "thumb.png")
pb.savev(PNG, "png", [], [])
with open(PNG, "rb") as f:
    PNG_BYTES = f.read()

class _Resp:
    def __init__(self, data): self.data = data
    def read(self): return self.data
    def __enter__(self): return self
    def __exit__(self, *a): return False

ytapi.search = lambda q: list(VIDEOS)
ytapi.subscriptions_feed = lambda ids, errors=None: list(reversed(VIDEOS))
urllib.request.urlopen = lambda req, timeout=None: _Resp(PNG_BYTES)

ytapi.add_channel("UCaaaaaaaaaaaaaaaaaaaaaa", "Test channel")
results = {"steps": []}

def pump(sec):
    end = time.monotonic() + sec
    ctx = GLib.MainContext.default()
    while time.monotonic() < end:
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.01)

def wait_for(cond, sec=10):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        pump(0.05)
        if cond():
            return True
    return False

def cards(view):
    # grid order (Gtk.Grid get_children goes in reverse)
    grid = view["grid"]
    n = len(grid.get_children())
    return [grid.get_child_at(i % 3, i // 3) for i in range(n)]

def btn(widget_ev, x, y, kind):
    e = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS if kind == "press" else Gdk.EventType.BUTTON_RELEASE)
    e.button.x_root = float(x)
    e.button.y_root = float(y)
    e.button.button = 1
    widget_ev.emit("button-press-event" if kind == "press" else "button-release-event", e)

def tap(card, x=100, y=100):
    btn(card, x, y, "press")
    btn(card, x, y, "release")

def spawns():
    p = os.environ["KINO_STUB_LOG"]
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as f:
        blocks = f.read().split("SPAWN\n")
    return [[x for x in b.split("\n") if x] for b in blocks if b.strip()]

app = mod.App(link_mode=False)
pump(0.3)
results["start_tab"] = app.stack.get_visible_child_name()

# search
app.search_entry.set_text("boats")
app.do_search()
ok = wait_for(lambda: len(cards(app.search_view)) == 3)
results["search_cards"] = len(cards(app.search_view))
results["search_ok"] = ok
wait_for(lambda: len(app.thumb_cache) == 3, 8)
results["thumbs_cached"] = len(app.thumb_cache)

# a tap that was a scroll: the vertical adjustment moved between press and release
sw = app.search_view["sw"]
vadj = sw.get_vadjustment()
vadj.set_upper(3000)
c0 = cards(app.search_view)[0]
btn(c0, 100, 100, "press")
vadj.set_value(vadj.get_value() + 40)
btn(c0, 100, 100, "release")
pump(0.5)
results["scroll_started"] = len(spawns())
vadj.set_value(0)

# a real tap
tap(cards(app.search_view)[0])
ok = wait_for(lambda: len(spawns()) == 1, 10)
results["spawned_after_tap"] = len(spawns())
results["banner_visible"] = app.banner.get_visible()
results["banner_text"] = app.banner.get_text()
argv = spawns()[0] if spawns() else []
results["argv"] = argv

# a repeated tap within 10 s is ignored
tap(cards(app.search_view)[1])
pump(0.8)
results["spawned_after_repeat"] = len(spawns())

# subscriptions
app.busy_until = 0.0
app.show_tab("subs")
ok = wait_for(lambda: len(cards(app.subs_view)) == 3, 10)
results["subs_cards"] = len(cards(app.subs_view))
results["subs_chips"] = len(app.chan_strip.get_children())

# history
app.show_tab("hist")
pump(0.3)
results["hist_cards_before"] = len(cards(app.hist_view))
app.clear_history()
results["hist_cards_after_clear"] = len(cards(app.hist_view))
app.busy_until = 0.0
app.show_tab("search")
pump(0.2)
app.search_entry.set_text("boats")
app.do_search()
wait_for(lambda: len(cards(app.search_view)) == 3, 10)
app.busy_until = 0.0
tap(cards(app.search_view)[2])
wait_for(lambda: len(spawns()) == 2, 10)
app.busy_until = 0.0
wait_for(lambda: len(ytapi.load_history()) == 1, 10)
app.show_tab("hist")
pump(0.3)
results["hist_cards_after_play"] = len(cards(app.hist_view))

# link
app.show_tab("link")
pump(0.2)
app.link_entry.set_text("ftp://wrong")
app.play_link()
pump(0.2)
results["link_bad_status"] = app.link_status.get_text()
app.link_entry.set_text("https://example.com/video.mp4")
app.busy_until = 0.0
app.play_link()
wait_for(lambda: len(spawns()) == 3, 10)
results["link_argv"] = spawns()[2] if len(spawns()) == 3 else []

# quality
app.busy_until = 0.0
app._toggle_quality(None)
results["quality"] = app.quality
results["quality_label"] = app.q_button.get_label()

# network error on screen
def boom(q):
    raise ytapi.YtError("No reply from YouTube: probe")
ytapi.search = boom
app.show_tab("search")
app.search_entry.set_text("error")
app.do_search()
wait_for(lambda: "probe" in app.search_view["status"].get_text(), 10)
results["error_text"] = app.search_view["status"].get_text()

with open("/proc/self/status", encoding="utf-8") as f:
    for ln in f:
        if ln.startswith("VmHWM:"):
            results["peak_rss_kb"] = int(ln.split()[1])
print("RESULT " + json.dumps(results, ensure_ascii=False))
'''


class ImportTest(unittest.TestCase):
    def test_import_without_display_does_not_crash(self):
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        r = subprocess.run([sys.executable, BIN], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("no display", r.stderr)

    def test_module_loads_without_display(self):
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        code = ("import importlib.machinery as m, importlib.util as u\n"
                "l = m.SourceFileLoader('ky', %r); s = u.spec_from_loader('ky', l)\n"
                "mod = u.module_from_spec(s); l.exec_module(mod); print('loaded', callable(mod.main))\n") % BIN
        r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("loaded True", r.stdout)


@unittest.skipUnless(shutil.which("xvfb-run"), "no xvfb-run")
class SmokeTest(unittest.TestCase):
    def test_smoke_all_tabs_and_tap(self):
        tmp = tempfile.mkdtemp(prefix="kino-ytapp-")
        try:
            conf = os.path.join(tmp, "kino.conf")
            with open(conf, "w") as f:
                f.write("[vt]\nenter =\nleave =\n[resolve]\nservice = no\n")  # no service left running after the test
            stub = os.path.join(tmp, "kino-stub")
            with open(stub, "w") as f:
                f.write('#!/bin/sh\necho SPAWN >> "$KINO_STUB_LOG"\nprintf \'%s\\n\' "$@" >> "$KINO_STUB_LOG"\n')
            os.chmod(stub, 0o755)
            child = os.path.join(tmp, "child.py")
            with open(child, "w", encoding="utf-8") as f:
                f.write(CHILD)
            env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
            env.update({
                "PYTHONDONTWRITEBYTECODE": "1",
                "KINO_BIN": stub,
                "KINO_NO_SYSTEMD": "1",
                "KINO_CONF": conf,
                "KINO_STUB_LOG": os.path.join(tmp, "stub.log"),
                "XDG_CONFIG_HOME": os.path.join(tmp, "cfg"),
                "XDG_STATE_HOME": os.path.join(tmp, "state"),
            })
            r = subprocess.run(["xvfb-run", "-a", sys.executable, child, BIN,
                                os.path.join(REPO, "tests", "fixtures"), tmp],
                               env=env, capture_output=True, text=True, timeout=240)
            line = [x for x in r.stdout.splitlines() if x.startswith("RESULT ")]
            self.assertTrue(line, "no result:\n" + r.stdout[-2000:] + r.stderr[-3000:])
            res = json.loads(line[0][len("RESULT "):])
            print("\nsmoke:", json.dumps({k: v for k, v in res.items() if k != "steps"}, ensure_ascii=False))
            self.assertEqual(res["start_tab"], "search")
            self.assertEqual(res["search_cards"], 3)
            self.assertEqual(res["thumbs_cached"], 3)
            self.assertEqual(res["scroll_started"], 0, "scrolling must not start a video")
            self.assertEqual(res["spawned_after_tap"], 1)
            self.assertTrue(res["banner_visible"])
            self.assertEqual(res["banner_text"], "Opening…")
            self.assertIn("--max-height=480", res["argv"])
            self.assertIn("--", res["argv"])
            self.assertEqual(res["argv"][-1], "https://www.youtube.com/watch?v=sampleVid01")
            self.assertEqual(res["spawned_after_repeat"], 1, "a repeat within 10 s must be ignored")
            self.assertEqual(res["subs_cards"], 3)
            self.assertEqual(res["subs_chips"], 1)
            self.assertEqual(res["hist_cards_after_clear"], 0)
            self.assertEqual(res["hist_cards_after_play"], 1)
            self.assertTrue(res["link_bad_status"])
            self.assertEqual(res["link_argv"][-1], "https://example.com/video.mp4")
            self.assertEqual(res["quality_label"], "720p")
            self.assertIn("probe", res["error_text"])
            print("peak RSS kB:", res.get("peak_rss_kb"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
