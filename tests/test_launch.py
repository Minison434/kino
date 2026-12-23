# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""spawn_detached: systemd-run with ExecStopPost; if systemd-run fails, a plain Popen."""
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import launch  # noqa: E402


FAKE_SYSTEMD = """#!/bin/sh
printf '%s\\n' "$@" > "$FAKE_LOG"
exit ${FAKE_RC:-0}
"""


class SpawnDetachedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-launch-")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.log = os.path.join(self.tmp, "argv.log")
        sd = os.path.join(self.bin, "systemd-run")
        with open(sd, "w", encoding="utf-8") as f:
            f.write(FAKE_SYSTEMD)
        os.chmod(sd, stat.S_IRWXU)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, argv, leave, rc="0", no_systemd=False, extra=None):
        env = {"PATH": self.bin + os.pathsep + os.environ.get("PATH", ""),
               "FAKE_LOG": self.log, "FAKE_RC": rc}
        with mock.patch.dict(os.environ, env):
            for k in launch.PASS_ENV:
                os.environ.pop(k, None)
            os.environ.update(extra or {})
            os.environ.pop("KINO_NO_SYSTEMD", None)
            if no_systemd:
                os.environ["KINO_NO_SYSTEMD"] = "1"
            launch.spawn_detached(argv, leave)

    def _argv_log(self):
        with open(self.log, encoding="utf-8") as f:
            return f.read().splitlines()

    def test_listed_environment_is_passed_and_nothing_else(self):
        extra = {k: "v-" + k for k in launch.PASS_ENV}
        extra["SECRET_TOKEN"] = "x"
        self._run(["/usr/bin/kino"], None, extra=extra)
        args = self._argv_log()
        self.assertEqual([a for a in args if a.startswith("--setenv=")],
                         [f"--setenv={k}=v-{k}" for k in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR",
                                                          "PULSE_SERVER", "LANG", "LANGUAGE", "LC_ALL",
                                                          "LC_MESSAGES", "KINO_CONF")])
        self.assertNotIn("SECRET_TOKEN", " ".join(args))
        self.assertEqual(args[-2:], ["--", "/usr/bin/kino"])

    def test_only_set_variables_are_passed(self):
        self._run(["/usr/bin/kino"], None, extra={"DISPLAY": ":1"})
        self.assertEqual([a for a in self._argv_log() if a.startswith("--setenv=")], ["--setenv=DISPLAY=:1"])

    def test_systemd_args_with_exec_stop_post(self):
        self._run(["/usr/bin/kino", "--", "https://e/x.m3u8"], ["sudo", "-n", "/usr/local/libexec/kino-vt", "leave"])
        self.assertEqual(self._argv_log(), [
            "--user", "--collect", "--quiet",
            "-p", "ExecStopPost=sudo -n /usr/local/libexec/kino-vt leave",
            "--", "/usr/bin/kino", "--", "https://e/x.m3u8",
        ])

    def test_no_leave_cmd_has_no_exec_stop_post(self):
        self._run(["kino", "u"], None)
        self.assertEqual(self._argv_log(), ["--user", "--collect", "--quiet", "--", "kino", "u"])

    def test_systemd_failure_falls_back_to_popen(self):
        out = os.path.join(self.tmp, "fallback")
        script = os.path.join(self.tmp, "child.sh")
        with open(script, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho ok > \"$1\"\n")
        os.chmod(script, stat.S_IRWXU)
        self._run([script, out], ["leave"], rc="1")
        self._wait(out)
        self.assertTrue(os.path.exists(out))
        self.assertEqual(self._argv_log(), ["--user", "--collect", "--quiet", "-p",
                                            "ExecStopPost=leave", "--", script, out])

    def test_kino_no_systemd_skips_systemd_run(self):
        out = os.path.join(self.tmp, "nosd")
        script = os.path.join(self.tmp, "child.sh")
        with open(script, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho ok > \"$1\"\n")
        os.chmod(script, stat.S_IRWXU)
        self._run([script, out], ["leave"], no_systemd=True)
        self._wait(out)
        self.assertTrue(os.path.exists(out))
        self.assertFalse(os.path.exists(self.log))

    def _wait(self, path):
        for _ in range(100):
            if os.path.exists(path):
                return
            time.sleep(0.05)

    def test_real_popen_starts_child_detached(self):
        out = os.path.join(self.tmp, "started")
        script = os.path.join(self.tmp, "child.sh")
        with open(script, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho ok > \"$1\"\n")
        os.chmod(script, stat.S_IRWXU)
        with mock.patch.dict(os.environ, {"KINO_NO_SYSTEMD": "1"}):
            launch.spawn_detached([script, out], None)  # no mock: the real Popen
        self._wait(out)
        self.assertTrue(os.path.exists(out))


if __name__ == "__main__":
    unittest.main()
