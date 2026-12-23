# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""calm.py: firefox gets a low CPUWeight while a video is resolved and shown; systemctl is replaced."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import calm, cli, config as config_mod, session  # noqa: E402

UID = 1000
MARK = f"user@{UID}.service"


class FakeSystemctl:
    """Replacement of calm._run: keeps CPUWeight of units, logs the calls."""

    def __init__(self, weights):
        self.weights = dict(weights)  # unit -> string or None (not set)
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))
        if args[:2] == ["show", "-p"]:
            unit = args[-1]
            w = self.weights.get(unit)
            return "[not set]\n" if w is None else f"{w}\n"
        if args[0] == "set-property":
            unit, prop = args[2], args[3]
            _, _, val = prop.partition("=")
            self.weights[unit] = val or None
            return ""
        raise AssertionError(f"unexpected call {args}")


class CalmTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-calm-")
        self.proc = os.path.join(self.tmp, "proc")
        self.rt = os.path.join(self.tmp, "run")
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.proc)
        os.makedirs(self.rt)
        self.env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.rt, "XDG_STATE_HOME": self.state})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def add_proc(self, pid, comm, cgroup):
        d = os.path.join(self.proc, str(pid))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "comm"), "w") as f:
            f.write(comm + "\n")
        with open(os.path.join(d, "cgroup"), "w") as f:
            f.write(f"0::{cgroup}\n")

    def fake(self, weights):
        f = FakeSystemctl(weights)
        p = mock.patch.object(calm, "_run", side_effect=f)
        p.start()
        self.addCleanup(p.stop)
        return f

    def log_text(self):
        try:
            with open(os.path.join(self.state, "kino", "kino.log"), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    def state_file(self):
        return os.path.join(self.rt, calm.STATE_NAME)


class UnitsTest(CalmTest):
    def test_picks_firefox_scope_inside_user_manager(self):
        self.add_proc(10, "firefox-esr", f"/user.slice/user-{UID}.slice/{MARK}/app.slice/app-firefox.scope")
        self.add_proc(11, "firefox-bin", f"/user.slice/user-{UID}.slice/{MARK}/app.slice/app-x.service")
        self.add_proc(12, "firefox", f"/user.slice/user-{UID}.slice/{MARK}/app.slice/app-firefox.scope")
        self.assertEqual(calm.units(self.proc, UID), ["app-firefox.scope", "app-x.service"])

    def test_own_cgroup_is_never_touched(self):
        same = f"/user.slice/user-{UID}.slice/{MARK}/app.slice/app-firefox.scope"
        self.add_proc(10, "firefox", same)
        self.add_proc(os.getpid(), "python3", same)
        self.assertEqual(calm.units(self.proc, UID), [])

    def test_last_scope_wins_and_other_comm_ignored(self):
        self.add_proc(10, "firefox", f"/x/{MARK}/a.slice/outer.scope/inner.scope")
        self.add_proc(11, "chromium", f"/x/{MARK}/app-chromium.scope")
        self.add_proc(12, "firefox", f"/x/{MARK}/app.slice")  # no scope/service
        self.assertEqual(calm.units(self.proc, UID), ["inner.scope"])

    def test_outside_user_manager_ignored(self):
        self.add_proc(10, "firefox", f"/system.slice/firefox.service")
        self.add_proc(11, "firefox", f"/user.slice/user-{UID}.slice/session-3.scope")
        self.add_proc(12, "firefox", f"/user.slice/user@999.service/app-firefox.scope")
        self.assertEqual(calm.units(self.proc, UID), [])

    def test_excluded_units_never_touched(self):
        excluded = ["kino-player.scope", "init.scope", "session-2.scope", "app-phosh-x.scope",
                    "app-gnome-session.scope", "dbus-broker.service", "dbus-:1.4.service"]
        for i, unit in enumerate(excluded):
            self.add_proc(20 + i, "firefox", f"/user.slice/{MARK}/{unit}")
        self.assertEqual(calm.units(self.proc, UID), [])

    def test_only_scope_or_service_components(self):
        self.add_proc(10, "firefox", f"/user.slice/{MARK}/app-firefox.scope.d/child")
        self.assertEqual(calm.units(self.proc, UID), [])


class QuietTest(CalmTest):
    def test_lowers_and_restores_previous_value(self):
        self.add_proc(10, "firefox", f"/user.slice/{MARK}/app-firefox.scope")
        f = self.fake({"app-firefox.scope": "50"})
        with calm.quiet_browser(self.proc, UID):
            self.assertEqual(f.weights["app-firefox.scope"], "1")
            self.assertTrue(os.path.exists(self.state_file()))
        self.assertEqual(f.weights["app-firefox.scope"], "50")
        self.assertFalse(os.path.exists(self.state_file()))
        self.assertIn(["set-property", "--runtime", "app-firefox.scope", "CPUWeight=1"], f.calls)

    def test_unset_restored_as_empty(self):
        self.add_proc(10, "firefox", f"/user.slice/{MARK}/app-firefox.scope")
        f = self.fake({"app-firefox.scope": None})
        with calm.quiet_browser(self.proc, UID):
            self.assertEqual(f.weights["app-firefox.scope"], "1")
        self.assertIsNone(f.weights["app-firefox.scope"])
        self.assertEqual(f.calls[-1], ["set-property", "--runtime", "app-firefox.scope", "CPUWeight="])

    def test_restored_on_exception(self):
        self.add_proc(10, "firefox", f"/user.slice/{MARK}/app-firefox.scope")
        f = self.fake({"app-firefox.scope": "80"})
        with self.assertRaises(ValueError):
            with calm.quiet_browser(self.proc, UID):
                raise ValueError("boom")
        self.assertEqual(f.weights["app-firefox.scope"], "80")
        self.assertFalse(os.path.exists(self.state_file()))

    def test_restored_on_sigterm(self):
        self.add_proc(10, "firefox", f"/user.slice/{MARK}/app-firefox.scope")
        f = self.fake({"app-firefox.scope": "70"})
        before = signal.getsignal(signal.SIGTERM)
        with self.assertRaises(session._Stop):
            with calm.quiet_browser(self.proc, UID):
                os.kill(os.getpid(), signal.SIGTERM)
        self.assertEqual(f.weights["app-firefox.scope"], "70")
        self.assertIs(signal.getsignal(signal.SIGTERM), before)

    def test_state_file_written_while_lowered(self):
        self.add_proc(10, "firefox", f"/user.slice/{MARK}/app-firefox.scope")
        self.fake({"app-firefox.scope": "50"})
        with calm.quiet_browser(self.proc, UID):
            with open(self.state_file(), encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"units": {"app-firefox.scope": "50"}})
        self.assertFalse(os.path.exists(self.state_file()))

    def test_recovers_from_leftover_file_first(self):
        with open(self.state_file(), "w", encoding="utf-8") as f:
            json.dump({"units": {"app-firefox.scope": "60", "app-b.scope": None}}, f)
        f = self.fake({"app-firefox.scope": "1", "app-b.scope": "1"})
        with calm.quiet_browser(self.proc, UID):
            pass  # firefox is not running: nothing is lowered
        self.assertEqual(f.weights["app-firefox.scope"], "60")
        self.assertIsNone(f.weights["app-b.scope"])
        self.assertFalse(os.path.exists(self.state_file()))
        self.assertIn("restoring 2", self.log_text())

    def test_leftover_file_restored_before_new_lowering(self):
        with open(self.state_file(), "w", encoding="utf-8") as f:
            json.dump({"units": {"app-firefox.scope": "60"}}, f)
        self.add_proc(10, "firefox", f"/user.slice/{MARK}/app-firefox.scope")
        f = self.fake({"app-firefox.scope": "1"})
        with calm.quiet_browser(self.proc, UID):
            self.assertEqual(f.weights["app-firefox.scope"], "1")
        self.assertEqual(f.weights["app-firefox.scope"], "60")

    def test_broken_leftover_file_is_dropped(self):
        with open(self.state_file(), "w", encoding="utf-8") as f:
            f.write("{not json")
        self.fake({})
        with calm.quiet_browser(self.proc, UID):
            pass
        self.assertFalse(os.path.exists(self.state_file()))

    def test_no_firefox_no_systemctl_calls(self):
        f = self.fake({})
        with calm.quiet_browser(self.proc, UID):
            pass
        self.assertEqual(f.calls, [])

    def test_no_systemctl_is_swallowed(self):
        self.add_proc(10, "firefox", f"/user.slice/{MARK}/app-firefox.scope")
        with mock.patch("kinolib.calm.subprocess.run", side_effect=FileNotFoundError("systemctl")):
            with calm.quiet_browser(self.proc, UID):
                ran = True
        self.assertTrue(ran)
        self.assertIn("calm", self.log_text())

    def test_timeout_is_swallowed_and_limit_is_3s(self):
        self.add_proc(10, "firefox", f"/user.slice/{MARK}/app-firefox.scope")
        with mock.patch("kinolib.calm.subprocess.run",
                        side_effect=subprocess.TimeoutExpired("systemctl", 3)) as run:
            with calm.quiet_browser(self.proc, UID):
                ran = True
        self.assertTrue(ran)
        self.assertTrue(all(c.kwargs.get("timeout") == 3 for c in run.call_args_list))
        self.assertFalse(os.path.exists(self.state_file()))

    def test_no_cgroup_v2_nothing_done(self):
        d = os.path.join(self.proc, "10")
        os.makedirs(d)
        with open(os.path.join(d, "comm"), "w") as f:
            f.write("firefox\n")
        with open(os.path.join(d, "cgroup"), "w") as f:
            f.write("1:name=systemd:/user.slice\n")
        f = self.fake({})
        with calm.quiet_browser(self.proc, UID):
            pass
        self.assertEqual(f.calls, [])


class SwitchTest(CalmTest):
    def test_config_default_on_and_off_switch(self):
        self.assertFalse(config_mod.load("/nonexistent/kino.conf").calm_browser)
        path = os.path.join(self.tmp, "kino.conf")
        with open(path, "w", encoding="utf-8") as f:
            f.write("[calm]\nbrowser = yes\n")
        self.assertTrue(config_mod.load(path).calm_browser)
        with open(path, "w", encoding="utf-8") as f:
            f.write("[calm]\nbrowser = no\n")
        self.assertFalse(config_mod.load(path).calm_browser)

    def test_play_wraps_body_only_when_on(self):
        on = config_mod.load("/nonexistent/kino.conf")
        on.calm_browser = True
        off = config_mod.load("/nonexistent/kino.conf")
        off.calm_browser = False
        args = object()
        with mock.patch.object(calm, "quiet_browser") as qb, \
                mock.patch.object(cli, "_play_body", return_value=7) as body:
            self.assertEqual(cli._play(args, on), 7)
            self.assertEqual(qb.call_count, 1)
            qb.reset_mock()
            self.assertEqual(cli._play(args, off), 7)
            self.assertEqual(qb.call_count, 0)
            self.assertEqual(body.call_count, 2)


if __name__ == "__main__":
    unittest.main()
