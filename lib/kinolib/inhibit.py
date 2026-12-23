# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Block idle and sleep while video plays: two child processes, each in its own session (own pgid).

gnome-session-inhibit (idle+suspend) and systemd-inhibit (idle+sleep). Missing binary or early exit:
only a line in kino.log. Released with killpg. Commands: [inhibit] gnome/systemd in the config, env KINO_INHIBIT_GNOME /
KINO_INHIBIT_SYSTEMD (for tests). Empty value: off.
"""
import os
import signal
import subprocess

from . import klog


class Inhibitor:
    def __init__(self, cmds, on_change=None):
        self.cmds = [list(c) for c in (cmds or []) if c]
        self.on_change = on_change
        self.procs = []
        self.held = False

    def _notify(self, kind, pid):
        if self.on_change is not None:
            try:
                self.on_change(kind, pid)
            except Exception:
                pass

    def acquire(self):
        if self.held:
            return
        self.procs = []
        for argv in self.cmds:
            try:
                p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError as e:
                klog.write(f"inhibit: {argv[0]}: {e}")
                continue
            self.procs.append(p)
            self._notify("inhibit", p.pid)
        self.held = True

    def check(self):
        """Log (once) inhibitor processes that have already exited."""
        keep = []
        for p in self.procs:
            rc = p.poll()
            if rc is None:
                keep.append(p)
            else:
                klog.write(f"inhibit: process {p.pid} exited with code {rc}")
                self._notify("release", p.pid)
        self.procs = keep

    def release(self):
        if not self.held:
            return
        for p in self.procs:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            self._notify("release", p.pid)
        self.procs = []
        self.held = False
