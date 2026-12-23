# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Start kino independently of the caller (browser): systemd-run --user, otherwise Popen in a new session."""
import os
import shlex
import shutil
import subprocess

SYSTEMD_TIMEOUT = 20  # s: systemd-run --user answers at once; longer counts as failure
# a unit does not inherit the caller's environment: without these mpv plays invisibly or silently
PASS_ENV = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "PULSE_SERVER",
            "LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES", "KINO_CONF")


def spawn_detached(argv, leave_cmd):
    """Start argv apart from the calling process.

    leave_cmd: a list (vt_leave from the config) or None; it goes into the unit's ExecStopPost,
    so that the VT comes back even if the player is killed.
    """
    if shutil.which("systemd-run") and not os.environ.get("KINO_NO_SYSTEMD"):
        cmd = ["systemd-run", "--user", "--collect", "--quiet"]
        cmd += [f"--setenv={k}={os.environ[k]}" for k in PASS_ENV if k in os.environ]
        if leave_cmd:
            cmd += ["-p", "ExecStopPost=" + shlex.join(leave_cmd)]
        cmd += ["--"] + list(argv)
        try:
            r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=SYSTEMD_TIMEOUT)
            if r.returncode == 0:
                return
        except (OSError, subprocess.SubprocessError):
            pass
    subprocess.Popen(list(argv), start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
