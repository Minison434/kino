# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""kino-vt play: the exact openvt/setpriv argv (stubs), SUDO_* checks."""
import json
import os
import pwd
import sys
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VT = os.path.join(REPO, "libexec", "kino-vt")
STUB = (
    "import json,sys,os\n"
    "open(os.environ['STUB_LOG'],'a').write(json.dumps([os.path.basename(sys.argv[0])]+sys.argv[1:])+chr(10))\n"
)
# setpriv stub: logs and exits with STUB_EXIT (0 by default)
SETPRIV_STUB = STUB + "sys.exit(int(os.environ.get('STUB_EXIT', '0')))\n"
# openvt stub: like the real openvt -w, runs the command after '--' and exits 1
# (openvt returns non-zero even when the command ran).
OPENVT_STUB = (
    "import subprocess,sys\n"
    "subprocess.call(sys.argv[sys.argv.index('--') + 1:])\n"
    "sys.exit(1)\n"
)


def _uid_name(uid):
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return None


class VtPlayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-vtplay-")
        self.log = os.path.join(self.tmp, "stub.log")
        self.openvt = os.path.join(self.tmp, "openvt")
        self.setpriv = os.path.join(self.tmp, "setpriv")
        self.run_dir = os.path.join(self.tmp, "run")
        for p, body in ((self.openvt, OPENVT_STUB), (self.setpriv, SETPRIV_STUB)):
            with open(p, "w", encoding="utf-8") as f:
                f.write("#!" + sys.executable + "\n" + body)
            os.chmod(p, 0o755)
        self.uid = 1000
        self.gid = 1000

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, **kw):
        e = {k: v for k, v in os.environ.items() if not k.startswith("SUDO_")}
        e.update({"KINO_VT_OPENVT": self.openvt, "KINO_VT_SETPRIV": self.setpriv, "STUB_LOG": self.log,
                  "KINO_VT_RUN": self.run_dir, "PYTHONDONTWRITEBYTECODE": "1"})
        if "SUDO_UID" not in kw:
            e["SUDO_UID"] = str(self.uid)
        if "SUDO_GID" not in kw:
            e["SUDO_GID"] = str(self.gid)
        for k, v in kw.items():
            if v is None:
                e.pop(k, None)
            else:
                e[k] = v
        return e

    def run_play(self, args, **kw):
        return subprocess.run(["sh", VT, "play"] + args, env=self.env(**kw), capture_output=True,
                              text=True, timeout=30)

    def logged(self):
        with open(self.log, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    def test_exact_argv(self):
        r = self.run_play(["--no-config", "--vo=x11", "--title=a b", "--", "http://x/y"])
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = self.logged()
        self.assertEqual(len(rows), 1)
        self.assertEqual(os.listdir(self.run_dir), [], "rcfile must be removed")
        name = _uid_name(self.uid) or "nobody"
        ids = subprocess.run(["id", "-G", name], capture_output=True, text=True).stdout.split()
        groups = ",".join(ids)
        for g in ("video", "audio"):
            out = subprocess.run(["getent", "group", g], capture_output=True, text=True).stdout.strip()
            if out:
                groups += "," + out.split(":")[2]
        home = pwd.getpwuid(self.uid).pw_dir
        self.assertEqual(rows[0][0], "setpriv")
        self.assertEqual(rows[0][1], f"--reuid={self.uid}")
        self.assertEqual(rows[0][2], f"--regid={self.gid}")
        self.assertTrue(rows[0][3].startswith("--groups="))
        self.assertEqual(rows[0][4:], [
            "--", "/usr/bin/env",
            f"XDG_RUNTIME_DIR=/run/user/{self.uid}", f"HOME={home}",
            "/usr/bin/mpv", "--no-config", "--vo=x11", "--title=a b", "--", "http://x/y",
        ])
        self.assertEqual(rows[0][3], "--groups=" + groups)

    def test_installed_paths_and_caller_cannot_change_them(self):
        with open(VT, encoding="utf-8") as f:
            text = f.read()
        copy = os.path.join(self.tmp, "kino-vt")
        with open(copy, "w", encoding="utf-8") as f:
            f.write(text.replace("\nMPV_PATH=/usr/bin/mpv\n", "\nMPV_PATH=/opt/x/bin/mpv\n")
                    .replace("\nMPV_LIBS=\n", "\nMPV_LIBS=/opt/x/lib\n"))
        r = subprocess.run(["sh", copy, "play", "--x"], env=self.env(MPV_PATH="/evil", MPV_LIBS="/evil"),
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        argv = self.logged()[0]
        self.assertEqual(argv[argv.index("/usr/bin/env") + 1], "LD_LIBRARY_PATH=/opt/x/lib")
        self.assertEqual(argv[-2:], ["/opt/x/bin/mpv", "--x"])
        self.assertNotIn("/evil", " ".join(argv))

    def test_bad_sudo_env_exit_2(self):
        for kw in ({"SUDO_UID": None}, {"SUDO_UID": "abc"}, {"SUDO_UID": "0"},
                   {"SUDO_GID": None}, {"SUDO_GID": "x1"}):
            r = self.run_play(["--x"], **kw)
            self.assertEqual(r.returncode, 2, (kw, r.stderr))
        self.assertFalse(os.path.exists(self.log))

    def test_exit_code_of_mpv_despite_openvt_1(self):
        # openvt returned 1 (as on real hardware), mpv exited 0 -> kino-vt exits 0
        r = self.run_play([], STUB_EXIT="0")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_mpv_code_passed_through(self):
        r = self.run_play([], STUB_EXIT="3")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(os.listdir(self.run_dir), [], "rcfile must be removed")

    def test_openvt_failure_without_mpv_code_exit_1(self):
        # openvt did not run the command (no file with a code) and returned 1 -> 1
        with open(self.openvt, "w", encoding="utf-8") as f:
            f.write("#!" + sys.executable + "\nimport sys\nsys.exit(1)\n")
        r = self.run_play([])
        self.assertEqual(r.returncode, 1, r.stderr)

    def test_no_extra_args_ok(self):
        r = self.run_play([])
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
