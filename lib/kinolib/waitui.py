#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Waiting window (GTK3, fullscreen, dark): "Opening video…", title, seconds, "Cancel".

Cancel or closing the window: exit code 10. No GTK or no display: code 3.
Cancel: mouse click or touch (TOUCH_END over the button), exactly once.
The content is at most 600x340, so it fits small scaled screens.
"""
import argparse
import os
import sys
import time

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kinolib.i18n import tr  # noqa: E402

CANCEL = 10
NO_GTK = 3
MAX_W = 600
MAX_H = 340

CSS = (
    "window { background-color: #101010; } "
    "label { color: #ffffff; } "
    "button, button:hover, button:active, button:focus { background-image: none; "
    "background-color: #1565c0; border-color: #0d47a1; color: #ffffff; } "
    "button label { color: #ffffff; font-size: 26px; font-weight: bold; } "
    "button { min-width: 320px; min-height: 72px; padding: 8px 32px; }"
).encode("utf-8")


def load_gtk():
    """(Gtk, Gdk, GLib, Pango). No GTK: ImportError/ValueError."""
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk, Pango
    return Gtk, Gdk, GLib, Pango


def _inside(widget, ev):
    """The touch (root window coordinates) is inside the widget rectangle."""
    gw = widget.get_window()
    if gw is None:
        return False
    o = gw.get_origin()
    ox, oy = o[-2], o[-1]
    a = widget.get_allocation()
    return ox + a.x <= ev.x_root < ox + a.x + a.width and oy + a.y <= ev.y_root < oy + a.y + a.height


def build(title, on_cancel):
    """Window without showing it. on_cancel() is called once: click, touch or closing the window.

    Returns SimpleNamespace(win, btn, head, title, elapsed).
    """
    Gtk, Gdk, GLib, Pango = load_gtk()
    from types import SimpleNamespace

    state = {"done": False}

    def cancel_once(*_):
        if not state["done"]:
            state["done"] = True
            on_cancel()
        return False

    def on_touch(widget, ev):
        if ev.type == Gdk.EventType.TOUCH_END and _inside(widget, ev):
            cancel_once()
            return True
        return False

    win = Gtk.Window(title="kino")
    win.set_default_size(MAX_W, MAX_H)
    css = Gtk.CssProvider()
    css.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css,
                                             Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
    box.set_halign(Gtk.Align.CENTER)
    box.set_valign(Gtk.Align.CENTER)
    box.set_margin_top(12)
    box.set_margin_bottom(12)
    box.set_margin_start(12)
    box.set_margin_end(12)
    head = Gtk.Label(label=tr("Opening video…"))
    head.set_markup("<span size='x-large' weight='bold'>" + GLib.markup_escape_text(tr("Opening video…")) + "</span>")
    box.pack_start(head, False, False, 0)
    tl = Gtk.Label(label=title or "")
    tl.set_line_wrap(True)
    tl.set_lines(2)
    tl.set_ellipsize(Pango.EllipsizeMode.END)
    tl.set_max_width_chars(48)
    tl.set_justify(Gtk.Justification.CENTER)
    box.pack_start(tl, False, False, 0)
    elapsed = Gtk.Label(label=tr("{n} s").format(n=0))
    box.pack_start(elapsed, False, False, 0)
    btn = Gtk.Button(label=tr("Cancel"))
    btn.set_size_request(320, 72)
    btn.connect("clicked", cancel_once)
    btn.connect("touch-event", on_touch)
    box.pack_start(btn, False, False, 0)
    win.add(box)
    win.connect("delete-event", cancel_once)
    return SimpleNamespace(win=win, btn=btn, head=head, title=tl, elapsed=elapsed)


def main(argv=None):
    p = argparse.ArgumentParser(prog="waitui")
    p.add_argument("--title", default="")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        Gtk, _Gdk, GLib, _Pango = load_gtk()
    except (ImportError, ValueError) as e:
        print(f"waitui: no GTK: {e}", file=sys.stderr)
        return NO_GTK
    ok, _ = Gtk.init_check([])
    if not ok:
        print("waitui: no display", file=sys.stderr)
        return NO_GTK

    rc = {"code": 0}
    t0 = time.monotonic()

    def on_cancel():
        rc["code"] = CANCEL
        if Gtk.main_level():
            Gtk.main_quit()

    w = build(args.title, on_cancel)

    def tick():
        w.elapsed.set_text(tr("{n} s").format(n=int(time.monotonic() - t0)))
        return True

    GLib.timeout_add(1000, tick)
    w.win.connect("destroy", lambda *_: Gtk.main_quit() if Gtk.main_level() else None)
    w.win.fullscreen()
    w.win.show_all()
    Gtk.main()
    return rc["code"]


if __name__ == "__main__":
    sys.exit(main())
