# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""libexec/kino-vt: behaviour with chvt stubs, and end to end scenarios with bin/kino (instant crash and SIGKILL)."""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VT = os.path.join(REPO, "libexec", "kino-vt")
KINO = os.path.join(REPO, "bin", "kino")
FAKE_MPV = os.path.join(REPO, "tests", "stubs", "fake_mpv.py")

# chvt stub: logs the argument; if KINO_VT_ACTIVE is set, also switches the active VT (like the kernel)
CHVT_STUB = """#!/bin/sh
echo "$1" >> "$KINO_VT_LOG"
if [ -n "${KINO_VT_SETACTIVE:-}" ]; then echo "tty$1" > "$KINO_VT_SETACTIVE"; fi
exit ${FAKE_CHVT_RC:-0}
"""


def _clean_env(extra=None):
    env = {k: v for k, v in os.environ.items() if k != "SUDO_USER"}
    env.update(extra or {})
    return env


class KinoVtTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-vt-")
        self.chvt = os.path.join(self.tmp, "chvt")
        with open(self.chvt, "w") as f:
            f.write(CHVT_STUB)
        os.chmod(self.chvt, 0o755)
        self.log = os.path.join(self.tmp, "chvt.log")
        self.active = os.path.join(self.tmp, "active")
        self.run = os.path.join(self.tmp, "run")
        self.set_active("tty7")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def set_active(self, name):
        with open(self.active, "w") as f:
            f.write(name + "\n")

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [x.strip() for x in f if x.strip()]

    def vt(self, arg, **extra):
        env = _clean_env({
            "KINO_VT_CHVT": self.chvt,
            "KINO_VT_ACTIVE": self.active,
            "KINO_VT_RUN": self.run,
            "KINO_VT_LOG": self.log,
        })
        env.update(extra)
        return subprocess.run([VT] + ([arg] if arg is not None else []), env=env,
                              capture_output=True, text=True, timeout=20)

    def saved(self):
        p = os.path.join(self.run, "vt")
        if not os.path.exists(p):
            return None
        with open(p) as f:
            return f.read().strip()

    def test_enter_from_7_saves_and_switches_to_8(self):
        r = self.vt("enter")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.saved(), "7")
        self.assertEqual(self.calls(), ["8"])

    def test_enter_when_already_8_saves_nothing(self):
        self.set_active("tty8")
        r = self.vt("enter")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.saved())
        self.assertEqual(self.calls(), ["8"])

    def test_leave_returns_saved_and_deletes_file(self):
        self.vt("enter")
        r = self.vt("leave")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.saved())
        self.assertEqual(self.calls(), ["8", "7"])

    def test_double_leave_is_noop(self):
        self.vt("enter")
        self.assertEqual(self.vt("leave").returncode, 0)
        self.set_active("tty7")  # as after a successful return
        r = self.vt("leave")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls(), ["8", "7"])

    def test_leave_without_file_from_8_goes_to_7(self):
        self.set_active("tty8")
        r = self.vt("leave")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls(), ["7"])

    def test_leave_without_file_elsewhere_does_nothing(self):
        r = self.vt("leave")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls(), [])

    def test_bad_args(self):
        self.assertEqual(self.vt("bogus").returncode, 2)
        self.assertEqual(self.vt(None).returncode, 2)
        self.assertEqual(self.vt("enter --x").returncode, 2)
        self.assertEqual(self.calls(), [])

    def test_chvt_failure_is_nonzero(self):
        r = self.vt("enter", FAKE_CHVT_RC="1")
        self.assertNotEqual(r.returncode, 0)
        r = self.vt("leave", FAKE_CHVT_RC="1")
        self.set_active("tty8")
        r = self.vt("leave", FAKE_CHVT_RC="1")
        self.assertNotEqual(r.returncode, 0)

    def test_unreadable_active_is_error(self):
        os.unlink(self.active)
        self.assertNotEqual(self.vt("enter").returncode, 0)
        self.assertEqual(self.calls(), [])

    # With SUDO_USER the script uses fixed paths of the real system. It is never run like that here: a copy
    # is run with its fixed PATH, RUN and ACTIVE_FILE pointed into the temporary directory (the installed
    # script reads nothing that could do this), and the caller's PATH holds only stubs, so even a broken
    # script cannot reach the real chvt or openvt.
    PATH_LINE = "PATH=/usr/sbin:/usr/bin:/sbin:/bin; export PATH"
    SYSTEM_TOOLS = ("chvt", "openvt", "setpriv", "getent", "id")
    FILE_TOOLS = ("cut", "cat", "mktemp", "mkdir", "rm", "tr")

    def stub(self, directory, name, body):
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(path, 0o755)

    def sudo_copy(self):
        """(path of the copy, environment of a hostile caller)."""
        safe, evil = os.path.join(self.tmp, "safe"), os.path.join(self.tmp, "evil")
        self.safelog, self.evillog = os.path.join(self.tmp, "safe.log"), os.path.join(self.tmp, "evil.log")
        for name in self.SYSTEM_TOOLS + self.FILE_TOOLS:
            self.stub(evil, name, f'echo {name} >> "{self.evillog}"\n')
        replies = {
            "getent": 'case $1 in passwd) echo "u:x:1000:1000::/home/u:/bin/sh" ;; *) echo "$2:x:44:" ;; esac\n',
            "id": "echo 1000\n",
            # openvt switches nothing: it runs the command after "--", where setpriv is the stub and starts no player
            "openvt": 'while [ "$1" != -- ]; do shift; done; shift; exec "$@"\n',
        }
        for name in self.SYSTEM_TOOLS:
            self.stub(safe, name, f'echo "{name} $*" >> "{self.safelog}"\n' + replies.get(name, ""))
        for name in self.FILE_TOOLS:
            os.symlink(shutil.which(name), os.path.join(safe, name))
        with open(VT, encoding="utf-8") as f:
            text = f.read()
        for old, new in ((self.PATH_LINE, f"PATH={safe}; export PATH"),
                         ("ACTIVE_FILE=/sys/class/tty/tty0/active\n", f"ACTIVE_FILE={self.active}\n"),
                         ("RUN=/run/kino\n", f"RUN={self.run}\n")):
            self.assertEqual(text.count(old), 1, old)
            text = text.replace(old, new)
        copy = os.path.join(self.tmp, "kino-vt")
        with open(copy, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(copy, 0o755)
        env = {"PATH": evil, "SUDO_USER": "tester", "SUDO_UID": "1000", "SUDO_GID": "1000", "IFS": "/",
               "KINO_VT_CHVT": self.chvt, "KINO_VT_LOG": self.log}
        return copy, env

    def test_callers_path_is_not_used_under_sudo(self):
        copy, env = self.sudo_copy()
        for arg in (["enter"], ["leave"], ["play", "--", "x.mp4"]):
            r = subprocess.run([copy] + arg, env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(r.returncode, 0, (arg, r.stderr))
        self.assertFalse(os.path.exists(self.evillog), "a program from the caller's PATH was run")
        with open(self.safelog) as f:
            used = [x.split()[0] for x in f]
        self.assertEqual(sorted(set(used)), sorted(self.SYSTEM_TOOLS))
        self.assertFalse(os.path.exists(self.log), "the KINO_VT_CHVT stub must not be called under sudo")

    def test_path_is_set_first_under_sudo(self):
        with open(VT, encoding="utf-8") as f:
            text = f.read()
        branch = text.split('if [ -z "${SUDO_USER:-}" ]; then', 1)[1].split("\nelse\n", 1)[1]
        self.assertEqual(branch.strip().splitlines()[0], self.PATH_LINE)


class KinoEndToEndTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-e2e-")
        self.chvt = os.path.join(self.tmp, "chvt")
        with open(self.chvt, "w") as f:
            f.write(CHVT_STUB)
        os.chmod(self.chvt, 0o755)
        self.log = os.path.join(self.tmp, "chvt.log")
        self.active = os.path.join(self.tmp, "active")
        with open(self.active, "w") as f:
            f.write("tty7\n")
        self.run = os.path.join(self.tmp, "run")
        self.media = os.path.join(self.tmp, "video.mp4")
        with open(self.media, "wb") as f:
            f.write(b"not really a video")
        self.pidfile = os.path.join(self.tmp, "mpv.pid")
        self.conf = os.path.join(self.tmp, "kino.conf")
        with open(self.conf, "w") as f:
            f.write(
                "[player]\n"
                "cmd = %s %s\n"
                "env = FAKE_RUN_SECS=1 FAKE_POS_BASE=0 FAKE_PID_FILE=%s FAKE_MODE=%s\n"
                "[vt]\n"
                "enter = %s enter\n"
                "leave = %s leave\n"
                "[touch]\n"
                "enabled = no\n"
                "[limits]\n"
                "start_timeout = 20\n"
                "hang_timeout = 30\n"
                % (sys.executable, FAKE_MPV, self.pidfile, "%(mode)s", VT, VT))
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
        # kill mpv by the pid from the file (not by name)
        try:
            with open(self.pidfile) as f:
                pid = int(f.read().strip())
            os.kill(pid, signal.SIGKILL)
        except (OSError, ValueError):
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, mode):
        with open(self.conf) as f:
            text = f.read().replace("%(mode)s", mode)
        conf = self.conf + "." + mode
        with open(conf, "w") as f:
            f.write(text)
        return _clean_env({
            "KINO_CONF": conf,
            "XDG_STATE_HOME": os.path.join(self.tmp, "state"),
            "XDG_RUNTIME_DIR": self.tmp,
            "KINO_VT_CHVT": self.chvt,
            "KINO_VT_ACTIVE": self.active,
            "KINO_VT_RUN": self.run,
            "KINO_VT_LOG": self.log,
            "KINO_VT_SETACTIVE": self.active,
            "KINO_NO_SYSTEMD": "1",
        })

    def chvt_calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [x.strip() for x in f if x.strip()]

    def active_now(self):
        with open(self.active) as f:
            return f.read().strip()

    def test_crash_player_returns_vt_to_7(self):
        r = subprocess.run([sys.executable, KINO, "--key=e2e", self.media], env=self.env("crash"),
                           capture_output=True, text=True, timeout=120)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.chvt_calls(), ["8", "7"])
        self.assertEqual(self.active_now(), "tty7")

    def test_sigkill_kino_watchdog_restores_vt_7(self):
        env = self.env("run-forever")
        p = subprocess.Popen([sys.executable, KINO, "--key=e2e-kill", self.media], env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        self.procs.append(p)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and self.chvt_calls() != ["8"]:
            time.sleep(0.1)
        self.assertEqual(self.chvt_calls(), ["8"], "kino did not switch to VT 8")
        self.assertEqual(self.active_now(), "tty8")
        os.kill(p.pid, signal.SIGKILL)
        p.wait(timeout=10)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and self.active_now() != "tty7":
            time.sleep(0.1)
        self.assertEqual(self.active_now(), "tty7", "the watchdog did not return to VT 7")
        self.assertEqual(self.chvt_calls(), ["8", "7"])


if __name__ == "__main__":
    unittest.main()
