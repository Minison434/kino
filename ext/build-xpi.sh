#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
# Pack the extension into build/kino.xpi (zip of ext/, without a wrapping directory).
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
OUT="$ROOT/build/kino.xpi"
mkdir -p "$ROOT/build"
rm -f "$OUT"
python3 -I - "$HERE" "$OUT" <<'PY'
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
echo "$OUT"
