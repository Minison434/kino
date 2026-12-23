# Third-party software

<!-- SPDX-License-Identifier: Apache-2.0, Copyright 2026 Minison434 -->

No third-party code, binaries, fonts or media are included in this repository. The programs below are used
at run time or by the tests; you install them yourself and each comes under its own license.

| Software | Used for | Project | License (check the version you install) |
|---|---|---|---|
| mpv | playback | https://mpv.io | GPL-2.0-or-later, or LGPL-2.1-or-later depending on the build |
| yt-dlp | resolving page links | https://github.com/yt-dlp/yt-dlp | Unlicense |
| Python 3 | everything except the extension | https://www.python.org | PSF License |
| GTK 3 | waiting window, YouTube app | https://www.gtk.org | LGPL-2.1-or-later |
| PyGObject | GTK from Python | https://pygobject.gnome.org | LGPL-2.1-or-later |
| Firefox (ESR) | the browser the extension runs in | https://www.mozilla.org/firefox | MPL-2.0 |
| Node.js | tests of the extension only | https://nodejs.org | MIT |

yt-dlp is deliberately neither included nor downloaded by the installer.

## Test fixtures

Everything in `tests/fixtures` is made up for these tests: titles, channel names, identifiers and addresses.
The files copy only the structure of the data (the shape of a YouTube search reply and channel feed, of HLS
master playlists, and of yt-dlp JSON output).

## Services

The YouTube app talks to YouTube's internal `youtubei` endpoints and public channel feeds. No code from YouTube is included.
