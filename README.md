# kino

![Cover: a browser button, a resolver and a full-screen player](docs/cover.png)

A front end for watching web video on slow Linux devices: a "To player" button in Firefox sends the video to mpv
instead of playing it inside the page. Around mpv it adds a waiting screen, resume from the last position,
touch gestures, an optional separate virtual console and a light YouTube app.
It is for people who run Linux on a weak tablet or computer where the browser cannot play video smoothly.
English | [Russian](README.ru.md)

**Read this first.** On real hardware kino worked on exactly one device: a Samsung Galaxy Tab 2 10.1 (GT-P5110) with
our own mpv build that decodes H.264 on the IVA-HD block. **This public build (English/Russian interface, generic
default config, no session retry) has not been run on that tablet.** It was run live on 23.12.2026 in a Debian 13
container without a real screen or sound card (Xvfb, PulseAudio with a null output) with mpv 0.40.0, Firefox ESR
153.5.1 and Python 3.13.5. A normal desktop session (GNOME, KDE) was not tried. The automated tests use stubs for mpv
and yt-dlp.

## What works, what does not, what was not checked

Worked on the tablet (with the internal version that preceded this one):

- The play request of the Firefox button (sent by a test script) through to mpv; the panel of the extension opening
  in Firefox (clicked from a script); HLS with a separate audio track.
- Cancelling the waiting screen by touch.
- A whole 96 minute film without dropped frames (numbers below).

Worked in the live run of this public version (the Debian 13 container above):

- Installation and `--uninstall` (the files came back as they were).
- MP4, and HLS with a separate audio track; resuming from the saved position.
- From the Firefox button to a visible mpv window; a video from the cache and in an iframe; choosing 360p in HLS.
- Through a real yt-dlp 2026.12.12: a film page on archive.org and a video page on Wikimedia Commons (VP9, the site
  has no H.264 there). The yt-dlp packaged in Debian 13 (2025.04.30) failed on the archive.org page.
- Refusal on DRM; playing without a sound device; the English and Russian interface; search in the YouTube app.

Does not work, or has known problems:

- **DRM is not bypassed.** Protected streams are refused (Netflix, Disney+ and the like will not play).
- DASH-only video is not played. The format choice prefers H.264 and AAC and takes another codec
  only when a site has nothing else.
- **On our tablet the whole system hung twice out of about nine YouTube starts** (none in about 30 starts of local
  files). About 110 later starts did not reproduce it. The cause is not known.
- The tablet also hung on shutdown and reboot, with no cause found either; see
  https://github.com/Minison434/espresso10-linux.
- Two of five YouTube starts in one series ended with a player error after 13-14 s. The cause is not known.
- 720p60 loses about 30% of frames on that tablet, hence the 30 fps limit in the tablet example.
- With Firefox busy at the same time, an HLS stream dropped many frames (CPU). The `[calm]` option lowers
  Firefox's CPU weight; how much it helps was not measured properly.
- One video at a time.

Not checked:

- YouTube playback with this public version: in the live run, from a server, YouTube asked to confirm it was not a
  bot; kino showed the refusal and did not try again.
- A normal desktop session (GNOME, KDE).
- Picture and sound of the long run were not judged by eye or ear.
- Touch gestures, resuming from the saved position, the light YouTube app: not confirmed by a person on the tablet.
- A whole film in 720p.
- Bluetooth audio.
- Distributions other than the one on the tablet and Debian 13; Snap or Flatpak Firefox (native messaging will probably not work).
- A real sudo/udev installation by this version of the installer (it was tested into a temporary directory).

## Measurements

GT-P5110 (OMAP4430, 1 GB), Linux 7.1.5, our mpv build with IVA-HD, player on its own virtual console.
The internal version used `player_client=visionos` and retried with a new yt-dlp session after a refusal.
**This public version has no such retry and leaves `player_client` empty, so your YouTube start times will differ.**

| What | Result |
|---|---|
| 480p film, 96 min (5753 s), from YouTube over the network, with sound | 0 dropped frames, max A/V offset 2 ms, up to 58.5 C |
| YouTube, the button's request sent by a script, 720p: time to picture | 17.3 s cold, 5.2 s the second time |
| Resolving a YouTube link to 720p: `player_client=visionos` against the default | about 6 s against about 76 s |

## Requirements

- Linux, Python 3 (the tests were run with 3.12).
- `mpv`.
- `yt-dlp`, installed by you: kino does not include or download it. YouTube support in yt-dlp changes often and may
  need extra components, see the yt-dlp documentation. If the system `python3` can `import yt_dlp`, kino keeps a warm
  resolving service; otherwise it runs the `yt-dlp` command each time. If you change `[resolve] yt_dlp` from plain
  `yt-dlp`, the service is not used and your command runs each time.
- PyGObject and GTK 3 (waiting screen, YouTube app).
- For the button: Firefox 115 or newer; ESR for a permanent install.
- Optional: systemd (user services), `notify-send`. Without `notify-send` you will not see the error text when a video
  is started with the button; it is only in `~/.local/state/kino/kino.log`.
- Only for `--with-vt`: `sudo`, `openvt`, `chvt`, `setpriv`.
- Only for tests: Node.js; `Xvfb` for the window tests.

## Installation

Get the repository, then in its directory:

```sh
sudo ./install.sh
```

This installs the player, the YouTube app, the native messaging host, the packed extension and `/etc/kino.conf`
(an existing file is kept). It adds no root rules and does not change Firefox settings. At the end it lists what
is missing. It searches with root's `PATH`, so a `yt-dlp` installed in your home directory may be reported
as missing; make sure the user who plays video can run it, or set `[resolve] yt_dlp` to its full path.

Then, as your normal user:

```sh
kino https://example.org/video.mp4
kino-youtube
```

### Adding the button without changing Firefox

Open `about:debugging`, "This Firefox", "Load Temporary Add-on", and choose `/usr/local/share/kino/kino.xpi`.
It stays until Firefox is closed.

### `--with-firefox`: permanent button (changes Firefox settings)

```sh
sudo ./install.sh --with-firefox
```

It works with Firefox ESR in `/usr/lib/firefox-esr` and:

- merges into `distribution/policies.json`: force-installs the extension and, unless you already have such a rule,
  allows installing add-ons only from addons.mozilla.org;
- writes `defaults/pref/kino-autoconfig.js` and `kino.cfg`, which **switch off the signature requirement for all
  add-ons** (`xpinstall.signatures.required = false`), because the extension is not signed. This weakens the browser.
  Builds of Firefox that enforce signing ignore it.

The installer stops if another `general.config.filename` is already set. Overwritten files are saved for rollback.

### `--with-vt`: separate virtual console (root rules)

For devices where mpv has to draw directly to the display, outside the desktop session.

```sh
sudo KINO_USER=yourname ./install.sh --with-vt
```

It adds:

- `/usr/local/libexec/kino-vt`, a helper run as root: switches to VT 8 and back and starts the player there as your user;
- `/etc/sudoers.d/kino`: your user may run `kino-vt enter`, `leave` and `play` without a password;
- `/etc/udev/rules.d/92-kino.rules`: your user gets the touch device whose `phys` starts with `rmi4` and write access
  to the backlight.

`kino-vt` runs `/usr/bin/mpv`. For a player elsewhere, set its path at install time, and its library directory if it
needs one (`LD_LIBRARY_PATH`, not set by default):

```sh
sudo KINO_MPV=/opt/iva/bin/mpv KINO_MPV_LIBS=/opt/iva/lib ./install.sh --with-vt
```

Know what the sudo rule gives: `kino-vt play` takes any mpv arguments, and the player gets the `video` and `audio`
groups even if your user is not a member of them.

The values above are those of our tablet build (https://github.com/Minison434/omap4-ivahd-mainline). Both must be
absolute paths made of letters, digits and `/ . _ + -`. They are written into the installed copy of `kino-vt`; the
user who calls it through sudo cannot change them. To change them, install again. The user name is taken from
`SUDO_USER`; from a root shell set `KINO_USER`. Read the script before you give it root.

The installer does not change the config for you. The settings of our tablet are in
[examples/kino-omap4-tablet.conf](examples/kino-omap4-tablet.conf); copy what you need to `/etc/kino.conf`.
They are for that hardware only. For Phosh on a tablet like this, see also https://github.com/Minison434/phoc-vt-patches.

## Rollback

```sh
sudo ./install.sh --uninstall
```

It removes what the installer created and restores the files it overwrote, including Firefox files. A `/etc/kino.conf`
you have edited is left in place. Restart Firefox yourself. Files in your home directory stay; delete
`~/.local/state/kino`, `~/.cache/kino` and `~/.config/kino` if you want them gone.

## Use

- Button "To player": pick a stream. YouTube, DASH and HLS with several variants offer heights; a single file or a
  plain playlist has one "Play" button. On the command line `--max-height` does not limit a direct media link.
- Touch gestures (off by default, `[touch] enabled`): tap to pause; double tap on the left or right third for -10 / +10 s;
  horizontal swipe to seek; vertical swipe on the right for volume, on the left for brightness; long press to quit.
  kino grabs the touch device, so enable it only for a real touch screen you can read in `/dev/input`.
- The position is saved and playback resumes from it (not in the first 15 s and the last minute).

## How it works

```
Firefox page
  | extension: sees media requests of the tab, shows the button
  v
native messaging  ->  kino-host  ->  kino
                                      | direct file or HLS: used as is
                                      | otherwise: yt-dlp (warm service kino-resolve, or the command)
                                      v
                        waiting screen  ->  mpv  <- IPC: position, hangs, gestures
                                            (optionally on VT 8 through kino-vt)
kino-youtube (GTK app)  ->  kino
```

The interface is English, and Russian under a Russian locale (the extension follows the Firefox language).

## YouTube

- kino opens YouTube videos through yt-dlp. **This may be at odds with YouTube's terms of service; using it is your
  own responsibility.**
- The light app uses YouTube's internal `youtubei` address for search and channel lookup. It is not a public API and
  **can break on any day**.
- `[youtube] player_client` in `/etc/kino.conf` is the ordinary yt-dlp setting of the same name, empty by default.
  On our tablet `visionos` cut resolving from about 76 s to about 6 s. Whether to turn it on is your decision.
- If YouTube answers 403, kino says "YouTube refused, open it in the browser or try later" and does nothing else:
  no other client, no new session, no second attempt. If the connection merely breaks in the middle of a video,
  it resolves once more with the same settings and continues from the same place.

## Privacy

What the code does:

- The extension has access to all sites. It watches the requests of each tab and the addresses the `<video>`
  elements of its pages play, to find video and keeps the list in
  memory. It fetches the HLS or DASH playlists it finds once more, with the site's cookies, to read the qualities
  and to detect DRM.
- Nothing is passed to the local program until you press play. Then the extension passes to the local program on the same computer:
  the video address, the page address, Referer, User-Agent, the tab title and the cookies the browser holds for
  the address being played. For a YouTube page these are your YouTube cookies, including the signed-in ones.
- kino writes the cookies to a file readable only by you (in `$XDG_RUNTIME_DIR`; if there is none, in the temporary directory with mode 0600), deletes it when playback ends
  (leftovers older than a day are removed at a later start), and gives it to yt-dlp and mpv, which send the cookies to the sites they
  belong to. With `player_client` set, cookies are not used for YouTube.
- A page cannot press the button by itself, but it can hide or cover it and trick you into pressing it.
- In a container tab or a private window the play cookies come from that tab, but the HLS and DASH playlists are read
  with the cookies of the default container.
- kino has no telemetry and no server of its own. Network requests it makes itself: the video link check for YouTube
  (403 or not); for an `http(s)` link typed by hand that ends like a media file (`.mp4`, `.webm` and so on), one short
  request (HEAD, or a one-byte GET if HEAD is refused; up to 5 s, the body is not read) to see whether it is really a
  web page; and in the YouTube app search, channel feeds and thumbnails. When the app starts, the warm service
  only loads yt-dlp; this makes no network request. Everything else is done by yt-dlp and mpv.
- Kept on disk: watch positions and history, subscribed channels, a cache of resolved links, and logs
  (`~/.local/state/kino`). They contain the addresses of what you watched.

## Troubleshooting

- Some sites do not open: the `yt-dlp` packaged in Debian is often old. Install a current one.

- "kino is not installed (host kino_host)": the native host manifest is in `/usr/lib/mozilla/native-messaging-hosts`;
  some distributions look in another directory.
- A site that needs a login does not play and its address has a port (`http://host:8123/`): mpv with ffmpeg 7.1.5
  (Debian 13) does not send cookies to such addresses. On ordinary addresses they are sent (checked).
- "YouTube refused" again and again: the warm service keeps its yt-dlp session while it is in use (it exits after
  15 idle minutes). Open the video in the browser, or try later; you can also update yt-dlp.
- Nothing happens or the player fails: see `~/.local/state/kino/kino.log` and `mpv.log`.

## Tests

```sh
python3 tests/run.py
```

Seven format selection tests are skipped unless `yt_dlp` can be imported.

## Related projects

- https://github.com/Minison434/espresso10-linux
- https://github.com/Minison434/omap4-ivahd-mainline
- https://github.com/Minison434/phoc-vt-patches

## License

Apache-2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE). Programs used but not included: [THIRD-PARTY.md](THIRD-PARTY.md).

This project is not affiliated with YouTube, Google or Mozilla.

Copyright 2026 Minison434. Made with Claude, an AI model by Anthropic. Not affiliated with or endorsed by Anthropic.

<!-- SPDX-License-Identifier: Apache-2.0 -->
