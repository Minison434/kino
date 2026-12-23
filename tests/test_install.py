# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""install.sh into a temporary DESTDIR: install, policy merge, repeat, byte exact uninstall, conflicts."""
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALL = os.path.join(REPO, "install.sh")
UBLOCK = {"uBlock0@raymondhill.net": {"installation_mode": "force_installed",
                                      "install_url": "https://addons.mozilla.org/x.xpi"}}
POLICIES_ORIG = json.dumps({"policies": {"ExtensionSettings": UBLOCK, "DisableTelemetry": True}},
                           indent=2).encode("utf-8") + b"\n"
PREFIX = "/var/lib/kino-install"


def snapshot(root):
    snap = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        if rel_dir != ".":
            snap[rel_dir] = ("d", stat.S_IMODE(os.stat(dirpath).st_mode))
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root)
            with open(full, "rb") as f:
                data = f.read()
            snap[rel] = ("f", data, stat.S_IMODE(os.stat(full).st_mode))
    return snap


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-inst-")
        self.dest = os.path.join(self.tmp, "root")
        os.makedirs(os.path.join(self.dest, "usr/lib/firefox-esr/distribution"))
        self.policies = os.path.join(self.dest, "usr/lib/firefox-esr/distribution/policies.json")
        with open(self.policies, "wb") as f:
            f.write(POLICIES_ORIG)
        # udevadm stub: must not be called with DESTDIR
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.udev_log = os.path.join(self.tmp, "udevadm.log")
        with open(os.path.join(self.bin, "udevadm"), "w") as f:
            f.write('#!/bin/sh\necho "$@" >> "%s"\n' % self.udev_log)
        os.chmod(os.path.join(self.bin, "udevadm"), 0o755)
        self.before = snapshot(self.dest)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_sh(self, *args, plain=False, **extra):
        if not args and not plain:
            args = ("--with-vt", "--with-firefox")
        env = dict(os.environ)
        for k in ("SUDO_USER", "KINO_MPV", "KINO_MPV_LIBS"):
            env.pop(k, None)
        env["DESTDIR"] = self.dest
        env["KINO_USER"] = "tester"
        env["PATH"] = self.bin + os.pathsep + env.get("PATH", "")
        env["TMPDIR"] = self.tmp
        env.update(extra)
        return subprocess.run(["sh", INSTALL] + list(args), env=env, capture_output=True,
                              text=True, timeout=120)

    def p(self, rel):
        return os.path.join(self.dest, rel.lstrip("/"))

    def read(self, rel):
        with open(self.p(rel), "rb") as f:
            return f.read()

    def test_plain_install_has_no_root_rules_and_keeps_firefox_settings(self):
        r = self.run_sh(plain=True)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for rel in ("usr/local/bin/kino", "usr/local/lib/kino/kinolib/i18n.py", "etc/kino.conf",
                    "usr/lib/mozilla/native-messaging-hosts/kino_host.json", "usr/local/share/kino/kino.xpi"):
            self.assertTrue(os.path.isfile(self.p(rel)), rel)
        for rel in ("usr/local/libexec/kino-vt", "etc/sudoers.d/kino", "etc/udev/rules.d/92-kino.rules",
                    "usr/lib/firefox-esr/defaults/pref/kino-autoconfig.js", "usr/lib/firefox-esr/kino.cfg"):
            self.assertFalse(os.path.exists(self.p(rel)), rel)
        self.assertEqual(self.read("usr/lib/firefox-esr/distribution/policies.json"), POLICIES_ORIG)
        self.assertEqual(self.run_sh("--uninstall").returncode, 0)
        self.assertEqual(snapshot(self.dest), self.before)

    def test_missing_dependencies_are_reported_not_installed(self):
        os.makedirs(os.path.join(self.tmp, "only"))
        for name in ("sh", "python3", "dirname", "mktemp", "rm", "mkdir", "cp", "chmod", "mv", "sed", "cat",
                     "awk", "find", "tr", "grep", "rmdir", "basename", "id"):
            os.symlink(shutil.which(name), os.path.join(self.tmp, "only", name))
        env = dict(os.environ, DESTDIR=self.dest, TMPDIR=self.tmp, PATH=os.path.join(self.tmp, "only"))
        r = subprocess.run([shutil.which("sh"), INSTALL], env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        missing = [x for x in r.stdout.splitlines() if x.startswith("Missing")]
        self.assertEqual(len(missing), 1, r.stdout)
        self.assertIn(" mpv", missing[0])
        self.assertIn(" yt-dlp", missing[0])

    def test_xpi_has_locales(self):
        self.assertEqual(self.run_sh(plain=True).returncode, 0)
        with zipfile.ZipFile(self.p("usr/local/share/kino/kino.xpi")) as z:
            names = set(z.namelist())
        self.assertIn("_locales/en/messages.json", names)
        self.assertIn("_locales/ru/messages.json", names)

    def vt_values(self):
        lines = self.read("usr/local/libexec/kino-vt").decode().splitlines()
        return [ln for ln in lines if ln.startswith(("MPV_PATH=", "MPV_LIBS="))]

    def test_missing_destdir_is_created(self):
        dest = os.path.join(self.tmp, "no", "such", "root")
        r = self.run_sh(plain=True, DESTDIR=dest)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(dest, "usr/local/bin/kino")))

    def test_destdir_that_is_a_file_is_an_error(self):
        path = os.path.join(self.tmp, "file")
        open(path, "w").close()
        r = self.run_sh(plain=True, DESTDIR=path)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("DESTDIR", r.stderr)

    def test_kino_vt_mpv_default(self):
        self.assertEqual(self.run_sh("--with-vt").returncode, 0)
        self.assertEqual(self.vt_values(), ["MPV_PATH=/usr/bin/mpv", "MPV_LIBS="])

    def test_kino_vt_mpv_custom(self):
        r = self.run_sh("--with-vt", KINO_MPV="/opt/x-1.2/bin/mpv", KINO_MPV_LIBS="/opt/x-1.2/lib")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.vt_values(), ["MPV_PATH=/opt/x-1.2/bin/mpv", "MPV_LIBS=/opt/x-1.2/lib"])

    def test_bad_mpv_path_changes_nothing(self):
        for name in ("KINO_MPV", "KINO_MPV_LIBS"):
            for bad in ("bin/mpv", "/opt/my mpv", "/opt/a\"b", "/opt/a'b", "/opt/mpv\nrm", "/opt/$(id)",
                        "/opt/a|b"):
                r = self.run_sh("--with-vt", **{name: bad})
                self.assertNotEqual(r.returncode, 0, (name, bad))
                self.assertIn(name, r.stderr)
                self.assertEqual(snapshot(self.dest), self.before, (name, bad))

    def test_vt_needs_a_user(self):
        r = self.run_sh("--with-vt", KINO_USER="")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("KINO_USER", r.stderr)
        self.assertEqual(snapshot(self.dest), self.before)
        self.assertEqual(self.run_sh("--with-vt", KINO_USER="", SUDO_USER="ann_1-x").returncode, 0)
        self.assertIn(b"ann_1-x ALL=(root)", self.read("etc/sudoers.d/kino"))

    def test_bad_user_name_changes_nothing(self):
        for bad in ("a b", "ALL", "-x", "a,b", "a\nb", 'a"b', "a.b", "%wheel"):
            r = self.run_sh("--with-vt", KINO_USER=bad)
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertEqual(snapshot(self.dest), self.before, bad)

    def test_install_files(self):
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for rel in ("usr/local/bin/kino", "usr/local/bin/kino-youtube", "usr/local/lib/kino/kino-host",
                    "usr/local/libexec/kino-vt", "usr/local/lib/kino/kinolib/ytapi.py",
                    "usr/local/lib/kino/kinolib/launch.py", "usr/local/share/applications/kino.desktop",
                    "usr/local/share/applications/kino-youtube.desktop", "etc/kino.conf",
                    "etc/sudoers.d/kino", "etc/udev/rules.d/92-kino.rules",
                    "usr/lib/firefox-esr/defaults/pref/kino-autoconfig.js", "usr/lib/firefox-esr/kino.cfg",
                    "usr/lib/mozilla/native-messaging-hosts/kino_host.json", "usr/local/share/kino/kino.xpi"):
            self.assertTrue(os.path.isfile(self.p(rel)), rel)
        self.assertFalse(os.path.exists(self.p("usr/local/lib/kino/kinolib/__pycache__")))
        for rel, mode in (("usr/local/bin/kino", 0o755), ("usr/local/libexec/kino-vt", 0o755),
                          ("usr/local/lib/kino/kino-host", 0o755), ("etc/sudoers.d/kino", 0o440)):
            self.assertEqual(stat.S_IMODE(os.stat(self.p(rel)).st_mode), mode, rel)

    def test_content_and_native_manifest(self):
        self.assertEqual(self.run_sh().returncode, 0)
        nm = json.loads(self.read("usr/lib/mozilla/native-messaging-hosts/kino_host.json"))
        self.assertEqual(nm["path"], "/usr/local/lib/kino/kino-host")
        self.assertEqual(nm["allowed_extensions"], ["kino@minison434.github.io"])
        self.assertNotIn(b"@HOST_PATH@", self.read("usr/lib/mozilla/native-messaging-hosts/kino_host.json"))
        sudo = self.read("etc/sudoers.d/kino").decode()
        self.assertEqual(sudo, "tester ALL=(root) NOPASSWD: /usr/local/libexec/kino-vt enter, "
                               "/usr/local/libexec/kino-vt leave, /usr/local/libexec/kino-vt play *\n")
        udev = self.read("etc/udev/rules.d/92-kino.rules").decode()
        self.assertIn('KERNEL=="event*", SUBSYSTEM=="input", ATTRS{phys}=="rmi4*", GROUP="tester", MODE="0660"', udev)
        self.assertIn('SUBSYSTEM=="backlight", ACTION=="add|change", RUN+="/bin/chgrp tester /sys%p/brightness"', udev)
        self.assertIn('RUN+="/bin/chmod g+w /sys%p/brightness"', udev)
        cfg = self.read("usr/lib/firefox-esr/kino.cfg").decode().splitlines()
        self.assertTrue(cfg[0].startswith("//"))
        self.assertEqual(cfg[1], 'lockPref("xpinstall.signatures.required", false);')
        ac = self.read("usr/lib/firefox-esr/defaults/pref/kino-autoconfig.js").decode()
        self.assertIn('pref("general.config.filename", "kino.cfg");', ac)
        self.assertIn('pref("general.config.obscure_value", 0);', ac)

    def test_xpi_is_zip_without_scripts(self):
        self.assertEqual(self.run_sh().returncode, 0)
        with zipfile.ZipFile(self.p("usr/local/share/kino/kino.xpi")) as z:
            names = set(z.namelist())
        self.assertIn("manifest.json", names)
        self.assertIn("background.js", names)
        self.assertFalse([n for n in names if n.endswith(".sh")])

    def test_policies_merged_keeping_ublock(self):
        self.assertEqual(self.run_sh().returncode, 0)
        pol = json.loads(self.read("usr/lib/firefox-esr/distribution/policies.json"))["policies"]
        self.assertEqual(pol["ExtensionSettings"]["uBlock0@raymondhill.net"], UBLOCK["uBlock0@raymondhill.net"])
        self.assertEqual(pol["ExtensionSettings"]["kino@minison434.github.io"], {
            "installation_mode": "force_installed",
            "install_url": "file:///usr/local/share/kino/kino.xpi",
        })
        self.assertTrue(pol["DisableTelemetry"])

    def test_firefox_install_warns_about_signatures(self):
        r = self.run_sh("--with-firefox")
        self.assertEqual(r.returncode, 0, r.stderr)
        last = r.stdout.strip().splitlines()[-2:]
        self.assertIn("signature checking is now off for ALL add-ons", last[0])
        self.assertIn("--uninstall", last[1])
        self.assertNotIn("signature checking", self.run_sh(plain=True).stdout)

    def test_udevadm_not_called_with_destdir(self):
        self.assertEqual(self.run_sh().returncode, 0)
        self.assertFalse(os.path.exists(self.udev_log))

    def test_second_install_keeps_original_backup(self):
        self.assertEqual(self.run_sh().returncode, 0)
        after_first = self.read("usr/lib/firefox-esr/distribution/policies.json")
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr)
        manifest = open(self.p(PREFIX + "/manifest")).read().splitlines()
        self.assertEqual(sum(1 for x in manifest if x.startswith("bak ")), 1)
        bak_name = [x for x in manifest if x.startswith("bak ")][0].split()[2]
        with open(self.p(PREFIX + "/bak/" + bak_name), "rb") as f:
            self.assertEqual(f.read(), POLICIES_ORIG)
        self.assertEqual(self.read("usr/lib/firefox-esr/distribution/policies.json"), after_first)

    def test_uninstall_restores_byte_exact(self):
        self.assertEqual(self.run_sh().returncode, 0)
        r = self.run_sh("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(snapshot(self.dest), self.before)

    def test_uninstall_after_two_installs(self):
        self.assertEqual(self.run_sh().returncode, 0)
        self.assertEqual(self.run_sh().returncode, 0)
        self.assertEqual(self.run_sh("--uninstall").returncode, 0)
        self.assertEqual(snapshot(self.dest), self.before)

    def test_existing_conf_is_kept(self):
        os.makedirs(self.p("etc"), exist_ok=True)
        with open(self.p("etc/kino.conf"), "wb") as f:
            f.write(b"[player]\ncmd = mine\n")
        self.assertEqual(self.run_sh().returncode, 0)
        self.assertEqual(self.read("etc/kino.conf"), b"[player]\ncmd = mine\n")
        self.assertEqual(self.run_sh("--uninstall").returncode, 0)
        self.assertEqual(self.read("etc/kino.conf"), b"[player]\ncmd = mine\n")

    def test_changed_conf_is_kept_on_uninstall(self):
        self.assertEqual(self.run_sh().returncode, 0)
        with open(self.p("etc/kino.conf"), "ab") as f:
            f.write("# owner edit\n".encode("utf-8"))
        r = self.run_sh("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("# owner edit".encode("utf-8"), self.read("etc/kino.conf"))

    def test_conflicting_general_config_stops_before_changes(self):
        d = self.p("usr/lib/firefox-esr/defaults/pref")
        os.makedirs(d)
        with open(os.path.join(d, "other.js"), "w") as f:
            f.write('pref("general.config.filename", "other.cfg");\n')
        before = snapshot(self.dest)
        r = self.run_sh()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("general.config.filename", r.stderr)
        self.assertEqual(snapshot(self.dest), before)

    def test_broken_policies_stops_before_changes(self):
        with open(self.policies, "wb") as f:
            f.write("{not json".encode("utf-8"))
        before = snapshot(self.dest)
        r = self.run_sh()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(snapshot(self.dest), before)

    def test_uninstall_without_manifest_fails(self):
        r = self.run_sh("--uninstall")
        self.assertNotEqual(r.returncode, 0)

    def test_unknown_arg(self):
        self.assertEqual(self.run_sh("--nope").returncode, 1)


if __name__ == "__main__":
    unittest.main()
