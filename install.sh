#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
# kino installer. Run as root.
#   install.sh                  player, YouTube app, native host, extension file, default /etc/kino.conf
#   install.sh --with-vt        also the root helper kino-vt with its sudo and udev rules
#   install.sh --with-firefox   also change Firefox ESR settings (policies.json, autoconfig)
#   install.sh --uninstall      undo everything, by the manifest /var/lib/kino-install/manifest
# DESTDIR=dir: install into a temporary root (for tests): no udevadm.
# KINO_USER: the user of the device, needed for --with-vt (default SUDO_USER).
# KINO_MPV: the player kino-vt runs (default /usr/bin/mpv); KINO_MPV_LIBS: its LD_LIBRARY_PATH (default none).
# yt-dlp and mpv are not included and not downloaded: the installer only checks for them.
set -eu

SRC=$(cd "$(dirname "$0")" && pwd)
DESTDIR=${DESTDIR:-}
USER_NAME=${KINO_USER:-${SUDO_USER:-}}
MPV_PATH=${KINO_MPV:-/usr/bin/mpv}
MPV_LIBS=${KINO_MPV_LIBS:-}
STATE=$DESTDIR/var/lib/kino-install
MANIFEST=$STATE/manifest
BAKDIR=$STATE/bak
LIBDIR=/usr/local/lib/kino
FF=/usr/lib/firefox-esr
POLICIES=$FF/distribution/policies.json
AUTOCFG=$FF/defaults/pref/kino-autoconfig.js
KINOCFG=$FF/kino.cfg
NMH=/usr/lib/mozilla/native-messaging-hosts/kino_host.json
WITH_VT=
WITH_FIREFOX=
TMPD=$(mktemp -d "${TMPDIR:-/tmp}/kino-install.XXXXXX")
trap 'rm -rf "$TMPD"' EXIT

die() {
    echo "install.sh: $*" >&2
    exit 1
}

# ---------- manifest ----------
# Lines: "dir <path>" (directory created), "new <path>" (file created),
# "bak <path> <copy name>" (file overwritten, copy in $BAKDIR), "conf <path> <sha256>" (/etc/kino.conf).
# Paths are system paths (without DESTDIR).

recorded() {
    [ -f "$MANIFEST" ] && awk -v p="$1" '$2 == p { f = 1 } END { exit f ? 0 : 1 }' "$MANIFEST"
}

record() {
    mkdir -p "$STATE"
    printf '%s\n' "$*" >> "$MANIFEST"
}

sha_of() {
    python3 -I -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$1"
}

ensure_dir() {
    # create missing directories top down and record each in the manifest
    missing=
    p=$1
    while [ ! -d "$DESTDIR$p" ]; do
        [ "$p" != / ] && [ "$p" != . ] || die "no root directory: ${DESTDIR:-/}"
        missing="$p $missing"
        p=$(dirname "$p")
    done
    for m in $missing; do
        mkdir "$DESTDIR$m" || die "cannot create directory $m"
    done
    for m in $missing; do
        record dir "$m"
    done
}

# put_file <source> <system path> <mode> [conf]
put_file() {
    src=$1
    dst=$2
    mode=$3
    kind=${4:-new}
    t=$DESTDIR$dst
    ensure_dir "$(dirname "$dst")"
    if [ -e "$t" ] || [ -L "$t" ]; then
        # first time: keep the original; a repeated install does not touch it
        if ! recorded "$dst"; then
            n=$(echo "$dst" | tr / _)
            mkdir -p "$BAKDIR"
            cp -p "$t" "$BAKDIR/$n"
            record bak "$dst" "$n"
        fi
    elif ! recorded "$dst"; then
        if [ "$kind" = conf ]; then
            record conf "$dst" "$(sha_of "$src")"
        else
            record new "$dst"
        fi
    fi
    cp "$src" "$t.kino-tmp"
    chmod "$mode" "$t.kino-tmp"
    mv -f "$t.kino-tmp" "$t"
    echo "  $dst"
}

# ---------- uninstall ----------

rmdir_report() {
    [ -d "$DESTDIR$1" ] || return 0
    rmdir "$DESTDIR$1" 2>/dev/null || echo "  directory $1 is not empty, left in place"
}

do_uninstall() {
    [ -f "$MANIFEST" ] || die "nothing to undo: no $MANIFEST"
    awk '{ a[NR] = $0 } END { for (i = NR; i > 0; i--) print a[i] }' "$MANIFEST" > "$TMPD/rev"
    : > "$TMPD/deferred"
    while IFS= read -r line; do
        set -- $line
        type=$1
        p=$2
        x=${3:-}
        case $type in
            new)
                rm -f "$DESTDIR$p"
                echo "  removed $p"
                ;;
            bak)
                cp -p "$BAKDIR/$x" "$DESTDIR$p"
                echo "  restored $p"
                ;;
            conf)
                if [ -f "$DESTDIR$p" ] && [ "$(sha_of "$DESTDIR$p")" = "$x" ]; then
                    rm -f "$DESTDIR$p"
                    echo "  removed $p"
                else
                    echo "  $p was changed after installation, left in place"
                fi
                ;;
            dir)
                # state directories (/var, /var/lib, /var/lib/kino-install): after the manifest is removed
                case $p in
                    /var|/var/lib|/var/lib/kino-install) echo "$p" >> "$TMPD/deferred" ;;
                    *) rmdir_report "$p" ;;
                esac
                ;;
        esac
    done < "$TMPD/rev"
    rm -rf "$STATE"
    while IFS= read -r p; do
        rmdir_report "$p"
    done < "$TMPD/deferred"
    if [ -z "$DESTDIR" ]; then
        udevadm control --reload 2>/dev/null || true
    fi
    echo "Uninstalled. Firefox was not restarted: restart it yourself if it is running."
}

# ---------- checks before any change ----------

# these values go into sudo, udev and a script run as root: only plain characters
check_path() {
    case "$2" in
        /*) ;;
        *) die "$1 must be an absolute path" ;;
    esac
    case "$2" in
        *[!ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789/._+-]*)
            die "$1 may contain only letters, digits and / . _ + -" ;;
    esac
}

check_vt_settings() {
    [ -n "$USER_NAME" ] || die "--with-vt needs the user of the device: run through sudo or set KINO_USER=name"
    case "$USER_NAME" in
        -*|ALL|*[!ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-]*)
            die "bad user name: only letters, digits, _ and - (set KINO_USER)" ;;
    esac
    check_path KINO_MPV "$MPV_PATH"
    [ -z "$MPV_LIBS" ] || check_path KINO_MPV_LIBS "$MPV_LIBS"
}

preflight() {
    [ -d "$SRC/lib/kinolib" ] || die "no $SRC/lib/kinolib"
    [ -z "$WITH_VT" ] || check_vt_settings
    if [ -z "$DESTDIR" ]; then
        [ "$(id -u)" = 0 ] || die "root required"
        if [ -n "$WITH_VT" ]; then
            id "$USER_NAME" >/dev/null 2>&1 || die "no user $USER_NAME (set KINO_USER)"
        fi
    fi
    command -v python3 >/dev/null 2>&1 || die "python3 is required"
    if [ -n "$WITH_FIREFOX" ]; then
        if [ -d "$DESTDIR$FF/defaults/pref" ]; then
            for f in "$DESTDIR$FF/defaults/pref"/*.js; do
                [ -f "$f" ] || continue
                [ "$f" = "$DESTDIR$AUTOCFG" ] && continue
                if grep -q 'general.config.filename' "$f"; then
                    die "$f already sets general.config.filename; nothing changed, sort it out by hand"
                fi
            done
        fi
        [ -d "$DESTDIR$FF" ] || echo "warning: no $FF, Firefox ESR does not seem to be installed"
    fi
    if [ -n "$DESTDIR" ] && [ ! -d "$DESTDIR" ]; then
        mkdir -p "$DESTDIR" || die "DESTDIR $DESTDIR is not a directory and cannot be created"
    fi
}

# Report what is missing. Nothing is installed or downloaded.
check_deps() {
    missing=
    command -v mpv >/dev/null 2>&1 || missing="$missing mpv"
    command -v yt-dlp >/dev/null 2>&1 || missing="$missing yt-dlp"
    python3 -I -c 'import gi; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk' >/dev/null 2>&1 \
        || missing="$missing PyGObject+GTK3"
    if [ -n "$WITH_VT" ]; then
        for c in sudo openvt chvt setpriv; do
            command -v "$c" >/dev/null 2>&1 || missing="$missing $c"
        done
    fi
    if [ -n "$missing" ]; then
        echo "Missing (install them yourself):$missing"
    else
        echo "Dependencies found."
    fi
    if ! python3 -I -c 'import yt_dlp' >/dev/null 2>&1; then
        echo "Note: the Python module yt_dlp is not importable by the system python3; resolving will run the yt-dlp command each time."
    fi
}

make_files() {
    # extension: zip of ext/ (without .sh), built with python zipfile since zip may be missing
    python3 -I - "$SRC/ext" "$TMPD/kino.xpi" <<'PY'
import os
import sys
import zipfile

src, out = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for top, dirs, names in os.walk(src):
        dirs.sort()
        for name in sorted(names):
            path = os.path.join(top, name)
            if not name.endswith(".sh"):
                z.write(path, os.path.relpath(path, src))
PY
    sed "s|@HOST_PATH@|$LIBDIR/kino-host|" "$SRC/host/kino_host.json.in" > "$TMPD/kino_host.json"

    cat > "$TMPD/kino-resolve.service" <<UNIT
[Unit]
Description=kino: warm link resolving (yt-dlp)

[Service]
ExecStart=/usr/bin/python3 -m kinolib.resolved
Environment=PYTHONPATH=/usr/local/lib/kino
MemoryMax=120M
Nice=5
UNIT

    if [ -n "$WITH_VT" ]; then
    sed -e "s|^MPV_PATH=.*|MPV_PATH=$MPV_PATH|" -e "s|^MPV_LIBS=.*|MPV_LIBS=$MPV_LIBS|" \
        "$SRC/libexec/kino-vt" > "$TMPD/kino-vt"
    printf '%s ALL=(root) NOPASSWD: /usr/local/libexec/kino-vt enter, /usr/local/libexec/kino-vt leave, /usr/local/libexec/kino-vt play *\n' \
        "$USER_NAME" > "$TMPD/kino.sudoers"
    if command -v visudo >/dev/null 2>&1; then
        visudo -cf "$TMPD/kino.sudoers" >/dev/null || die "sudoers did not pass visudo -cf"
    fi

    cat > "$TMPD/92-kino.rules" <<EOF
KERNEL=="event*", SUBSYSTEM=="input", ATTRS{phys}=="rmi4*", GROUP="$USER_NAME", MODE="0660"
SUBSYSTEM=="backlight", ACTION=="add|change", RUN+="/bin/chgrp $USER_NAME /sys%p/brightness", RUN+="/bin/chmod g+w /sys%p/brightness"
EOF
    fi
    [ -n "$WITH_FIREFOX" ] || return 0
    # Firefox policies: merge with the existing file, keep the other keys
    python3 -I - "$DESTDIR$POLICIES" "$TMPD/policies.json" <<'PY' || die "cannot parse $POLICIES"
import json
import os
import sys

path, out = sys.argv[1], sys.argv[2]
data = {}
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
if not isinstance(data, dict):
    raise SystemExit("the root of policies.json is not an object")
pol = data.setdefault("policies", {})
ext = pol.setdefault("ExtensionSettings", {})
ext["kino@minison434.github.io"] = {
    "installation_mode": "force_installed",
    "install_url": "file:///usr/local/share/kino/kino.xpi",
}
# signatures are switched off for our unsigned extension, so sites may only install add-ons from the Mozilla catalogue
pol.setdefault("InstallAddonsPermission", {"Allow": ["https://addons.mozilla.org"], "Default": False})
with open(out, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
    f.write("\n")
PY

    cat > "$TMPD/kino-autoconfig.js" <<'EOF'
pref("general.config.filename", "kino.cfg");
pref("general.config.obscure_value", 0);
EOF

    cat > "$TMPD/kino.cfg" <<'EOF'
// kino: the extension is not signed, so signature checking is switched off (works only in builds that allow it, such as ESR).
lockPref("xpinstall.signatures.required", false);
EOF
}

do_install() {
    preflight
    make_files
    ensure_dir /var/lib/kino-install
    echo "Installing into ${DESTDIR:-/}:"

    ensure_dir "$LIBDIR"
    for f in $(cd "$SRC/lib" && find kinolib -name '*.py'); do
        put_file "$SRC/lib/$f" "$LIBDIR/$f" 0644
    done
    put_file "$SRC/bin/kino" /usr/local/bin/kino 0755
    put_file "$SRC/bin/kino-youtube" /usr/local/bin/kino-youtube 0755
    put_file "$SRC/host/kino-host" "$LIBDIR/kino-host" 0755
    put_file "$TMPD/kino_host.json" "$NMH" 0644
    put_file "$TMPD/kino.xpi" /usr/local/share/kino/kino.xpi 0644
    if [ -e "$DESTDIR/etc/kino.conf" ] || [ -L "$DESTDIR/etc/kino.conf" ]; then
        echo "  /etc/kino.conf exists, left as it is"
    else
        put_file "$SRC/etc/kino.conf" /etc/kino.conf 0644 conf
    fi
    for d in "$SRC"/desktop/*.desktop; do
        put_file "$d" "/usr/local/share/applications/$(basename "$d")" 0644
    done
    put_file "$TMPD/kino-resolve.service" /usr/lib/systemd/user/kino-resolve.service 0644
    if [ -n "$WITH_VT" ]; then
        put_file "$TMPD/kino-vt" /usr/local/libexec/kino-vt 0755
        put_file "$TMPD/kino.sudoers" /etc/sudoers.d/kino 0440
        put_file "$TMPD/92-kino.rules" /etc/udev/rules.d/92-kino.rules 0644
    fi
    if [ -n "$WITH_FIREFOX" ]; then
        put_file "$TMPD/policies.json" "$POLICIES" 0644
        put_file "$TMPD/kino-autoconfig.js" "$AUTOCFG" 0644
        put_file "$TMPD/kino.cfg" "$KINOCFG" 0644
    fi

    if [ -z "$DESTDIR" ] && [ -n "$WITH_VT" ]; then
        udevadm control --reload || echo "warning: udevadm control --reload failed"
        udevadm trigger --subsystem-match=input || echo "warning: udevadm trigger input failed"
        udevadm trigger --subsystem-match=backlight || echo "warning: udevadm trigger backlight failed"
    fi

    echo
    echo "Done. Uninstall manifest: $MANIFEST"
    check_deps
    echo "Check /etc/kino.conf."
    if [ -n "$WITH_VT" ]; then
        [ -x "$MPV_PATH" ] || echo "Warning: $MPV_PATH is not there or not executable (set KINO_MPV)."
        echo "kino-vt runs $MPV_PATH. Check: sudo -l -U $USER_NAME (three kino-vt commands: enter, leave, play)."
        echo "Tablet settings: examples/kino-omap4-tablet.conf"
    fi
    if [ -n "$WITH_FIREFOX" ]; then
        echo "Restart Firefox ESR: the extension appears after the restart."
        echo "WARNING: Firefox signature checking is now off for ALL add-ons, not only kino."
        echo "To turn it back on: run install.sh --uninstall as root, then restart Firefox."
    else
        echo "Firefox settings were not changed. To add the button, see README (--with-firefox or a temporary add-on)."
    fi
}

ACTION=install
for arg in "$@"; do
    case "$arg" in
        --with-vt) WITH_VT=1 ;;
        --with-firefox) WITH_FIREFOX=1 ;;
        --uninstall) ACTION=uninstall ;;
        -h|--help)
            echo "usage: install.sh [--with-vt] [--with-firefox] | --uninstall"
            exit 0
            ;;
        *) die "unknown argument: $arg" ;;
    esac
done
if [ "$ACTION" = uninstall ]; then
    do_uninstall
else
    do_install
fi
