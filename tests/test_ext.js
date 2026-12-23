// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Minison434
"use strict";
// kino extension tests: lib.js directly, background.js and content.js through node:vm with a mock browser.
// Run: node --test tests/test_ext.js (from tests/test_ext.py)

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const EXT = path.join(__dirname, "..", "ext");
const messages = (lang) => JSON.parse(fs.readFileSync(path.join(EXT, "_locales", lang, "messages.json"), "utf8"));
// browser.i18n mock over _locales, the way Firefox picks the locale.
function i18nMock(lang) {
  const data = messages(lang);
  return {
    getMessage(key, subs) {
      const e = data[key];
      if (!e) return "";
      return e.message.replace(/\$(\w+)\$/g, (_, n) => [].concat(subs)[Number(e.placeholders[n.toLowerCase()].content.slice(1)) - 1]);
    },
  };
}
const I18N = i18nMock("en");
const read = (f) => fs.readFileSync(path.join(EXT, f), "utf8");
const lib = require(path.join(EXT, "lib.js"));
// Objects from a vm context have other prototypes: compare through JSON.
const J = (x) => JSON.parse(JSON.stringify(x));

const MASTER = [
  "#EXTM3U",
  "#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360",
  "360/index.m3u8",
  "#EXT-X-STREAM-INF:BANDWIDTH=2800000,RESOLUTION=1280x720",
  "720/index.m3u8",
  "#EXT-X-STREAM-INF:BANDWIDTH=1400000,RESOLUTION=854x480",
  "https://cdn.example/480/index.m3u8",
].join("\n");
const MEDIA_CLEAR = "#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI=\"k.bin\"\n#EXTINF:4,\nseg.ts\n";
const MEDIA_SAMPLE_AES = "#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI=\"skd://x\"\n#EXTINF:4,\nseg.ts\n";
const MPD_DRM = '<MPD><Period><AdaptationSet><ContentProtection schemeIdUri="urn:uuid:edef8ba9"/></AdaptationSet></Period></MPD>';
const MPD_CLEAR = "<MPD><Period><AdaptationSet><Representation/></AdaptationSet></Period></MPD>";

// ---------- lib.js ----------

test("classify: playlists, dash, files", () => {
  assert.equal(lib.classify("https://a.example/x/master.m3u8", ""), "hls");
  assert.equal(lib.classify("https://a.example/x?q=1", "application/vnd.apple.mpegurl"), "hls");
  assert.equal(lib.classify("https://a.example/x", "application/x-mpegURL; charset=utf-8"), "hls");
  assert.equal(lib.classify("https://a.example/m.mpd", ""), "dash");
  assert.equal(lib.classify("https://a.example/x", "application/dash+xml"), "dash");
  assert.equal(lib.classify("https://a.example/film.mp4", "application/octet-stream"), "file");
  assert.equal(lib.classify("https://a.example/film.WEBM", ""), "file");
  assert.equal(lib.classify("https://a.example/stream", "video/mp4"), "file");
});

test("classify: segments and unrelated are ignored", () => {
  assert.equal(lib.classify("https://a.example/seg1.ts", ""), null);
  assert.equal(lib.classify("https://a.example/seg1.m4s", ""), null);
  assert.equal(lib.classify("https://a.example/x", "video/mp2t"), null);
  assert.equal(lib.classify("https://a.example/x", "video/iso.segment"), null);
  assert.equal(lib.classify("https://a.example/x.ts", "video/mp4"), null);
  assert.equal(lib.classify("https://a.example/app.js", "text/javascript"), null);
  assert.equal(lib.classify("not a url", undefined), null);
});

const fx = (f) => fs.readFileSync(path.join(__dirname, "fixtures", f), "utf8");
const HLSAV = "https://player.example/v/master.m3u8";
const MULTI = "https://cdn.example.multi/master.m3u8";

test("parseMaster: heights sorted desc, relative urls resolved, codecs and audio group kept", () => {
  const m = J(lib.parseMaster(MASTER, "https://cdn.example/a/master.m3u8"));
  assert.deepEqual(m.variants.map((v) => v.height), [720, 480, 360]);
  assert.deepEqual(m.variants.map((v) => v.url), [
    "https://cdn.example/a/720/index.m3u8",
    "https://cdn.example/480/index.m3u8",
    "https://cdn.example/a/360/index.m3u8",
  ]);
  assert.equal(m.variants[0].codecs, null);
  assert.equal(m.variants[0].audio, null);
  assert.deepEqual(m.renditions, []);
});

test("parseMaster: media playlist has no variants and no renditions", () => {
  const m = J(lib.parseMaster(MEDIA_CLEAR, "https://cdn.example/a/index.m3u8"));
  assert.deepEqual(m, { variants: [], renditions: [] });
});

test("parseMaster: separate audio rendition (Vimeo-like) gives audio group and absolute uri", () => {
  const m = J(lib.parseMaster(fx("hls_vimeo_like.m3u8"), HLSAV));
  const avc720 = m.variants.find((v) => v.url === "https://player.example/v/video/720/avc.m3u8");
  assert.deepEqual(avc720, {
    height: 720,
    url: "https://player.example/v/video/720/avc.m3u8",
    codecs: "avc1.640028,mp4a.40.2",
    audio: "aud-mp4a",
  });
  assert.deepEqual(m.renditions, [
    { group: "aud-mp4a", url: "https://player.example/v/audio/en/index.m3u8", isDefault: true, autoselect: true },
    { group: "aud-mp4a", url: "https://player.example/v/audio/de/index.m3u8", isDefault: false, autoselect: true },
  ]);
});

test("parseMaster: muxed master keeps codecs, no audio group", () => {
  const m = J(lib.parseMaster(fx("hls_muxed.m3u8"), "https://media.fixture.example/muxed/master.m3u8"));
  assert.equal(m.variants.length, 5);
  assert.equal(m.variants[0].height, 1080);
  assert.equal(m.variants[0].codecs, "mp4a.40.2,avc1.640028");
  assert.ok(m.variants.every((v) => v.audio === null));
  assert.deepEqual(m.renditions, []);
});

test("isH264Variant: avc3 is H.264 too, kept like avc1", () => {
  assert.equal(lib.isH264Variant({ codecs: "avc3.640028,mp4a.40.2" }), true);
  assert.equal(lib.isH264Variant({ codecs: "mp4a.40.2,avc3.4d401f" }), true);
});

test("isH264Variant: avc1 kept, hvc1/hev1/audio-only dropped, no CODECS kept", () => {
  assert.equal(lib.isH264Variant({ codecs: "avc1.640028,mp4a.40.2" }), true);
  assert.equal(lib.isH264Variant({ codecs: "hvc1.1.6.L90.90,mp4a.40.2" }), false);
  assert.equal(lib.isH264Variant({ codecs: "hev1.1.6.L120.90" }), false);
  assert.equal(lib.isH264Variant({ codecs: "mp4a.40.2" }), false);
  assert.equal(lib.isH264Variant({ codecs: null }), true);
});

test("multi-language master: 360p button gets H.264 variant, not HEVC; audio-only is not a choice", () => {
  const m = lib.parseMaster(fx("hls_multilang.m3u8"), MULTI);
  const h264 = m.variants.filter((v) => lib.isH264Variant(v));
  assert.deepEqual(J(h264.map((v) => [v.height, v.url])), [
    [720, "https://cdn.example.multi/avc/720/index.m3u8"],
    [360, "https://cdn.example.multi/avc/360/index.m3u8"],
  ]);
});

test("pickRendition: DEFAULT=YES, then AUTOSELECT, else first of the group; other group ignored", () => {
  const m = lib.parseMaster(fx("hls_vimeo_like.m3u8"), HLSAV);
  assert.equal(lib.pickRendition(m.renditions, "aud-mp4a").url, "https://player.example/v/audio/en/index.m3u8");
  const r = [
    { group: "g", url: "https://a.example/1.m3u8", isDefault: false, autoselect: false },
    { group: "g", url: "https://a.example/2.m3u8", isDefault: false, autoselect: true },
    { group: "x", url: "https://a.example/3.m3u8", isDefault: true, autoselect: true },
  ];
  assert.equal(lib.pickRendition(r, "g").url, "https://a.example/2.m3u8");
  assert.equal(lib.pickRendition([r[0]], "g").url, "https://a.example/1.m3u8");
  assert.equal(lib.pickRendition(r, "none"), null);
});

test("multi-audio master (made up): 3 audio renditions, default English, many variants", () => {
  const base = "https://media.fixture.example/multi/master.m3u8";
  const m = lib.parseMaster(fx("hls_multiaudio.m3u8"), base);
  assert.equal(m.variants.length, 54);
  assert.deepEqual(m.renditions.map((r) => r.group), ["a1", "a2", "a3"]);
  assert.equal(lib.pickRendition(m.renditions, "a1").url,
    "https://media.fixture.example/multi/audio_a1/list.m3u8");
  const h264 = m.variants.filter((v) => lib.isH264Variant(v));
  assert.ok(h264.length > 0 && h264.length < m.variants.length);
  assert.ok(h264.every((v) => /avc1\./.test(v.codecs)));
});

test("youtubeVideoUrl: embed forms on youtube.com and youtube-nocookie.com give canonical watch url", () => {
  const want = "https://www.youtube.com/watch?v=abc_DEF-123";
  assert.equal(lib.youtubeVideoUrl("https://www.youtube.com/embed/abc_DEF-123"), want);
  assert.equal(lib.youtubeVideoUrl("https://youtube.com/embed/abc_DEF-123?autoplay=1"), want);
  assert.equal(lib.youtubeVideoUrl("https://youtube-nocookie.com/embed/abc_DEF-123?start=5"), want);
  assert.equal(lib.youtubeVideoUrl("https://www.youtube-nocookie.com/embed/abc_DEF-123"), want);
});

test("youtubeVideoUrl: embed videoseries/live_stream and lookalike embed hosts are rejected", () => {
  assert.equal(lib.youtubeVideoUrl("https://www.youtube.com/embed/videoseries?list=PL1"), null);
  assert.equal(lib.youtubeVideoUrl("https://www.youtube.com/embed/live_stream?channel=UC1"), null);
  assert.equal(lib.youtubeVideoUrl("https://youtube.com.evil.example/embed/abc_DEF-123"), null);
  assert.equal(lib.youtubeVideoUrl("https://youtube-nocookie.com.evil.example/embed/abc_DEF-123"), null);
  assert.equal(lib.youtubeVideoUrl("https://evil-youtube-nocookie.com/embed/abc_DEF-123"), null);
});

test("hlsHasDrm: SAMPLE-AES and non-identity KEYFORMAT are DRM, plain AES-128 is not", () => {
  assert.equal(lib.hlsHasDrm(MEDIA_CLEAR), false);
  assert.equal(lib.hlsHasDrm(MEDIA_SAMPLE_AES), true);
  assert.equal(lib.hlsHasDrm('#EXT-X-KEY:METHOD=AES-128,KEYFORMAT="identity",URI="k"'), false);
  assert.equal(lib.hlsHasDrm('#EXT-X-KEY:METHOD=SAMPLE-AES-CTR,URI="x"'), true);
  assert.equal(lib.hlsHasDrm('#EXT-X-KEY:METHOD=AES-128,KEYFORMAT="com.widevine.alpha",URI="x"'), true);
  assert.equal(lib.hlsHasDrm('#EXT-X-SESSION-KEY:METHOD=SAMPLE-AES,KEYFORMAT="urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed"'), true);
  assert.equal(lib.hlsHasDrm('#EXT-X-KEY:METHOD=AES-128,KEYFORMAT="com.apple.streamingkeydelivery"'), true);
});

test("dashHasDrm: ContentProtection", () => {
  assert.equal(lib.dashHasDrm(MPD_DRM), true);
  assert.equal(lib.dashHasDrm(MPD_CLEAR), false);
});

test("youtubeVideoUrl: canonical forms", () => {
  const want = "https://www.youtube.com/watch?v=abc_DEF-123";
  assert.equal(lib.youtubeVideoUrl("https://www.youtube.com/watch?v=abc_DEF-123&t=5"), want);
  assert.equal(lib.youtubeVideoUrl("https://youtube.com/watch?v=abc_DEF-123"), want);
  assert.equal(lib.youtubeVideoUrl("https://m.youtube.com/watch?v=abc_DEF-123"), want);
  assert.equal(lib.youtubeVideoUrl("https://youtu.be/abc_DEF-123?si=x"), want);
  assert.equal(lib.youtubeVideoUrl("https://www.youtube.com/shorts/abc_DEF-123"), want);
  assert.equal(lib.youtubeVideoUrl("https://www.youtube.com/live/abc_DEF-123"), want);
});

test("youtubeVideoUrl: non-video and lookalike hosts are rejected", () => {
  assert.equal(lib.youtubeVideoUrl("https://www.youtube.com/"), null);
  assert.equal(lib.youtubeVideoUrl("https://www.youtube.com/watch"), null);
  assert.equal(lib.youtubeVideoUrl("https://www.youtube.com/results?search_query=x"), null);
  assert.equal(lib.youtubeVideoUrl("https://youtube.com.evil.example/watch?v=abc"), null);
  assert.equal(lib.youtubeVideoUrl("https://notyoutube.com/watch?v=abc"), null);
  assert.equal(lib.youtubeVideoUrl("https://evil-youtu.be/abc"), null);
  assert.equal(lib.youtubeVideoUrl("ftp://youtube.com/watch?v=abc"), null);
  assert.equal(lib.youtubeVideoUrl("garbage"), null);
});

test("parseMaster: FRAME-RATE kept as number when numeric, key absent otherwise", () => {
  const txt = [
    "#EXTM3U",
    "#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=1920x1080,FRAME-RATE=60.000",
    "a/index.m3u8",
    "#EXT-X-STREAM-INF:BANDWIDTH=1000000,RESOLUTION=640x360",
    "b/index.m3u8",
    "#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720,FRAME-RATE=abc",
    "c/index.m3u8",
  ].join("\n");
  const m = lib.parseMaster(txt, "https://cdn.example/x/master.m3u8");
  const by = (h) => m.variants.find((v) => v.height === h);
  assert.equal(by(1080).frameRate, 60);
  assert.equal("frameRate" in by(360), false);
  assert.equal("frameRate" in by(720), false);
});

test("pickVariant: skips variants above 31 fps, falls back to minimal height", () => {
  const v = (height, frameRate) => (frameRate === undefined ? { height, url: "u" + height } : { height, url: "u" + height, frameRate });
  const mixed = [v(1080, 60), v(720), v(360, 30)];
  assert.equal(lib.pickVariant(mixed, 1080).height, 720);
  assert.equal(lib.pickVariant(mixed, 360).height, 360);
  const all60 = [v(1080, 60), v(720, 60)];
  assert.equal(lib.pickVariant(all60, 720).height, 720);
  assert.equal(lib.pickVariant(all60, 360).height, 720);
  const picked = lib.pickVariant([v(720, 60), v(720), v(480)], 800);
  assert.equal(picked.height, 720);
  assert.equal("frameRate" in picked, false);
});

// ---------- mock browser and loading scripts into vm ----------

function mockBrowser() {
  const L = {};
  const reg = (name) => ({
    addListener(fn, filter, extra) {
      (L[name] = L[name] || []).push({ fn, filter, extra });
    },
  });
  const b = {
    L,
    sent: [],
    native: [],
    cookieQueries: [],
    cookieJar: [],
    hostReply: { ok: true },
    hostThrows: false,
    contentMsgs: [],
    webRequest: {
      onBeforeSendHeaders: reg("beforeSend"),
      onHeadersReceived: reg("headers"),
      onBeforeRequest: reg("beforeReq"),
      onBeforeRedirect: reg("redirect"),
      onCompleted: reg("completed"),
      onErrorOccurred: reg("errored"),
    },
    tabs: {
      onRemoved: reg("removed"),
      sendMessage: async (tabId, msg) => {
        b.sent.push({ tabId, msg });
        if (b.onTabMessage) return b.onTabMessage(tabId, msg);
        return undefined;
      },
    },
    runtime: {
      onMessage: reg("message"),
      sendMessage: async (msg) => {
        b.contentMsgs.push(msg);
        return { ok: true };
      },
      sendNativeMessage: async (name, msg) => {
        b.native.push({ name, msg });
        if (b.hostThrows) throw new Error("No such native application kino_host");
        return b.hostReply;
      },
    },
    cookies: {
      getAll: async (q) => {
        b.cookieQueries.push(q);
        if (b.cookieJarFor) return b.cookieJarFor(q);
        return b.cookieJar;
      },
    },
  };
  return b;
}

function loadBackground(fetchText) {
  const b = mockBrowser();
  const ctx = {
    browser: b,
    fetch: async (url) => ({ text: async () => fetchText(url) }),
    navigator: { userAgent: "UA-browser" },
    URL,
    console,
    setTimeout,
    clearTimeout,
  };
  vm.createContext(ctx);
  ctx.browser.i18n = I18N;
  vm.runInContext(read("lib.js"), ctx);
  vm.runInContext(read("background.js"), ctx);
  return { b, L: b.L };
}

const SITE = "https://site.example/watch";
const SENDER = (id, url = SITE, title = "Film") => ({ tab: { id, url, title } });

function fire(L, name, details) {
  return L[name][0].fn(details);
}

function onMessage(L, msg, sender) {
  return L.message[0].fn(msg, sender);
}

function sendHeaders(L, tabId, url, contentType, requestId = "r" + Math.random()) {
  fire(L, "beforeSend", {
    requestId,
    tabId,
    requestHeaders: [
      { name: "Referer", value: SITE },
      { name: "User-Agent", value: "UA-req" },
    ],
  });
  fire(L, "headers", {
    requestId,
    tabId,
    url,
    responseHeaders: contentType ? [{ name: "Content-Type", value: contentType }] : [],
  });
}

test("hls: m3u8 request -> list hides variants -> play picks variant height and pauses tab", async () => {
  const playlists = {
    "https://cdn.example/a/master.m3u8": MASTER,
    "https://cdn.example/a/720/index.m3u8": MEDIA_CLEAR,
  };
  const { b, L } = loadBackground((url) => playlists[url] || MEDIA_CLEAR);
  b.cookieJar = [{ domain: ".cdn.example", hostOnly: false, path: "/", secure: true,
                 expirationDate: 1900000000, httpOnly: true, name: "t", value: "1" }];
  sendHeaders(L, 7, "https://cdn.example/a/master.m3u8", "application/vnd.apple.mpegurl");
  // a variant already listed in the master must not appear as a separate stream
  sendHeaders(L, 7, "https://cdn.example/a/720/index.m3u8", "application/vnd.apple.mpegurl");
  const list = await onMessage(L, { cmd: "list" }, SENDER(7));
  assert.equal(list.youtube, false);
  assert.equal(list.drm, false);
  assert.equal(list.items.length, 1);
  const item = list.items[0];
  assert.equal(item.type, "hls");
  assert.equal(item.label, "HLS: master.m3u8");
  assert.deepEqual(J(item.variants.map((v) => v.height)), [720, 480, 360]);

  const reply = await onMessage(L, { cmd: "play", id: item.id, height: 480 }, SENDER(7));
  assert.deepEqual(J(reply), { ok: true });
  assert.equal(b.native.length, 1);
  assert.equal(b.native[0].name, "kino_host");
  const m = b.native[0].msg;
  assert.equal(m.cmd, "play");
  assert.equal(m.url, "https://cdn.example/480/index.m3u8");
  assert.equal(m.referer, SITE);
  assert.equal(m.ua, "UA-req");
  assert.equal(m.title, "Film");
  assert.equal(m.key, SITE);
  assert.equal(m.max_height, 480);
  assert.deepEqual(J(b.cookieQueries), [{ url: "https://cdn.example/480/index.m3u8" }]);
  assert.equal(m.cookies[0].name, "t");
  assert.equal(m.cookies[0].hostOnly, false);
  assert.deepEqual(J(b.sent), [{ tabId: 7, msg: { cmd: "pause" } }]);
});

test("hls: DRM in variant playlist marks master and play refuses", async () => {
  const { b, L } = loadBackground((url) => (url.endsWith("master.m3u8") ? MASTER : MEDIA_SAMPLE_AES));
  sendHeaders(L, 3, "https://cdn.example/m/master.m3u8", "application/vnd.apple.mpegurl");
  const list = await onMessage(L, { cmd: "list" }, SENDER(3));
  assert.equal(list.items[0].drm, true);
  const reply = await onMessage(L, { cmd: "play", id: list.items[0].id, height: 720 }, SENDER(3));
  assert.equal(reply.ok, false);
  assert.equal(reply.error, "The site is protected (DRM), it will not play");
  assert.equal(b.native.length, 0);
});

test("dash: DRM detected from mpd, file stream plays with page referer and ua fallback", async () => {
  const { b, L } = loadBackground((url) => (url.endsWith(".mpd") ? MPD_DRM : ""));
  sendHeaders(L, 5, "https://cdn.example/d/x.mpd", "application/dash+xml");
  sendHeaders(L, 5, "https://cdn.example/f/film.mp4", "video/mp4");
  sendHeaders(L, 5, "https://cdn.example/f/seg.ts", "video/mp2t");
  const list = await onMessage(L, { cmd: "list" }, SENDER(5));
  assert.equal(list.items.length, 2);
  const dash = list.items.find((i) => i.type === "dash");
  const file = list.items.find((i) => i.type === "file");
  assert.equal(dash.drm, true);
  assert.equal(file.label, "File: film.mp4");
  assert.equal(file.drm, false);
  const bad = await onMessage(L, { cmd: "play", id: dash.id, height: 360 }, SENDER(5));
  assert.equal(bad.error, "The site is protected (DRM), it will not play");
  // a file without a request with Referer: referer = tab address, UA from the browser
  const ok = await onMessage(L, { cmd: "play", id: file.id }, SENDER(5));
  assert.equal(ok.ok, true);
  assert.equal(b.native[0].msg.url, "https://cdn.example/f/film.mp4");
  assert.equal(b.native[0].msg.referer, SITE);
  assert.equal(b.native[0].msg.ua, "UA-req");
  assert.equal(b.native[0].msg.max_height, undefined);
});

test("list keeps at most 30 items and dedupes urls", async () => {
  const { L } = loadBackground(() => "");
  for (let i = 0; i < 40; i++) sendHeaders(L, 9, `https://cdn.example/v${i}.mp4`, "video/mp4");
  sendHeaders(L, 9, "https://cdn.example/v0.mp4", "video/mp4");
  const list = await onMessage(L, { cmd: "list" }, SENDER(9));
  assert.equal(list.items.length, 30);
});

test("main_frame request clears the tab, tab removal clears too", async () => {
  const { L } = loadBackground(() => "");
  sendHeaders(L, 4, "https://cdn.example/v.mp4", "video/mp4");
  fire(L, "beforeReq", { tabId: 4, type: "main_frame", url: "https://site.example/next" });
  let list = await onMessage(L, { cmd: "list" }, SENDER(4));
  assert.equal(list.items.length, 0);
  sendHeaders(L, 4, "https://cdn.example/w.mp4", "video/mp4");
  fire(L, "removed", 4);
  list = await onMessage(L, { cmd: "list" }, SENDER(4));
  assert.equal(list.items.length, 0);
});

test("drm-detected from a frame marks the tab; list reports drm", async () => {
  const { L } = loadBackground(() => "");
  sendHeaders(L, 11, "https://cdn.example/v.mp4", "video/mp4");
  assert.deepEqual(J(await onMessage(L, { cmd: "drm-detected" }, SENDER(11))), { ok: true });
  const list = await onMessage(L, { cmd: "list" }, SENDER(11));
  assert.equal(list.drm, true);
});

test("missing host gives readable error and no pause", async () => {
  const { b, L } = loadBackground(() => "");
  b.hostThrows = true;
  sendHeaders(L, 2, "https://cdn.example/v.mp4", "video/mp4");
  const list = await onMessage(L, { cmd: "list" }, SENDER(2));
  const reply = await onMessage(L, { cmd: "play", id: list.items[0].id }, SENDER(2));
  assert.equal(reply.ok, false);
  assert.match(reply.error, /kino is not installed/);
  assert.equal(b.sent.length, 0);
});

test("youtube page: list flag, play with canonical url, pause", async () => {
  const { b, L } = loadBackground(() => "");
  const yt = { id: 21, url: "https://youtu.be/abc_DEF-123", title: "Clip" };
  const list = await onMessage(L, { cmd: "list" }, { tab: yt });
  assert.equal(list.youtube, true);
  const reply = await onMessage(L, { cmd: "play", youtube: true, height: 720 }, { tab: yt });
  assert.equal(reply.ok, true);
  const m = b.native[0].msg;
  assert.equal(m.url, "https://www.youtube.com/watch?v=abc_DEF-123");
  assert.equal(m.key, "https://www.youtube.com/watch?v=abc_DEF-123");
  assert.equal(m.max_height, 720);
  assert.equal(m.title, "Clip");
  assert.deepEqual(J(b.cookieQueries), [{ url: "https://youtu.be/abc_DEF-123" }]);
  assert.deepEqual(J(b.sent), [{ tabId: 21, msg: { cmd: "pause" } }]);
});

test("page url play for pages with a video but no detected stream", async () => {
  const { b, L } = loadBackground(() => "");
  const reply = await onMessage(L, { cmd: "play", page: true }, SENDER(8, "https://site.example/p"));
  assert.equal(reply.ok, true);
  assert.equal(b.native[0].msg.url, "https://site.example/p");
});

test("hls separate audio: cookies collected for video and audio url, merged without duplicates", async () => {
  const { b, L } = loadBackground((url) => (url === HLSAV ? fx("hls_vimeo_like.m3u8") : MEDIA_CLEAR));
  sendHeaders(L, 21, HLSAV, "application/vnd.apple.mpegurl");
  sendHeaders(L, 21, "https://player.example/v/audio/en/index.m3u8", "application/vnd.apple.mpegurl");
  const list = await onMessage(L, { cmd: "list" }, SENDER(21));
  b.cookieJarFor = (q) => {
    if (q.url === "https://player.example/v/video/360/avc.m3u8") {
      return [
        { domain: ".player.example", hostOnly: false, path: "/", secure: true, expirationDate: 1900000000, httpOnly: true, name: "sess", value: "v1" },
        { domain: ".player.example", hostOnly: false, path: "/", secure: true, expirationDate: 1900000000, httpOnly: true, name: "t", value: "video" },
      ];
    }
    if (q.url === "https://player.example/v/audio/en/index.m3u8") {
      return [
        { domain: ".player.example", hostOnly: false, path: "/", secure: true, expirationDate: 1900000000, httpOnly: true, name: "t", value: "audio" },
        { domain: "audio.example", hostOnly: true, path: "/a", secure: false, expirationDate: 1900000000, httpOnly: false, name: "aud", value: "a1" },
      ];
    }
    return [];
  };
  const reply = await onMessage(L, { cmd: "play", id: list.items[0].id, height: 360 }, SENDER(21));
  assert.equal(reply.ok, true);
  assert.deepEqual(J(b.cookieQueries), [
    { url: "https://player.example/v/video/360/avc.m3u8" },
    { url: "https://player.example/v/audio/en/index.m3u8" },
  ]);
  const m = b.native[0].msg;
  assert.deepEqual(J(m.cookies.map((c) => c.name + "=" + c.value)), ["sess=v1", "t=video", "aud=a1"]);
});

test("hls separate audio: 360/720 send H.264 variant plus audio_url, audio playlist is not a separate item", async () => {
  const { b, L } = loadBackground((url) => (url === HLSAV ? fx("hls_vimeo_like.m3u8") : MEDIA_CLEAR));
  sendHeaders(L, 20, HLSAV, "application/vnd.apple.mpegurl");
  sendHeaders(L, 20, "https://player.example/v/audio/en/index.m3u8", "application/vnd.apple.mpegurl");
  const list = await onMessage(L, { cmd: "list" }, SENDER(20));
  assert.equal(list.items.length, 1);
  assert.deepEqual(J(list.items[0].variants.map((v) => v.height)), [720, 360]);
  const reply = await onMessage(L, { cmd: "play", id: list.items[0].id, height: 360 }, SENDER(20));
  assert.equal(reply.ok, true);
  const m = b.native[0].msg;
  assert.equal(m.url, "https://player.example/v/video/360/avc.m3u8");
  assert.equal(m.audio_url, "https://player.example/v/audio/en/index.m3u8");
  assert.equal(m.max_height, 360);
});

test("hls multi-language: 360p button does not pick HEVC variant", async () => {
  const { b, L } = loadBackground((url) => (url === MULTI ? fx("hls_multilang.m3u8") : MEDIA_CLEAR));
  sendHeaders(L, 21, MULTI, "application/vnd.apple.mpegurl");
  const list = await onMessage(L, { cmd: "list" }, SENDER(21));
  const reply = await onMessage(L, { cmd: "play", id: list.items[0].id, height: 360 }, SENDER(21));
  assert.equal(reply.ok, true);
  assert.equal(b.native[0].msg.url, "https://cdn.example.multi/avc/360/index.m3u8");
  assert.equal(b.native[0].msg.audio_url, "https://cdn.example.multi/a/de/index.m3u8");
});

test("hls without audio rendition (Mux): no audio_url in native message", async () => {
  const { b, L } = loadBackground((url) => (url.endsWith("muxed/master.m3u8") ? fx("hls_muxed.m3u8") : MEDIA_CLEAR));
  sendHeaders(L, 22, "https://media.fixture.example/muxed/master.m3u8", "application/vnd.apple.mpegurl");
  const list = await onMessage(L, { cmd: "list" }, SENDER(22));
  const reply = await onMessage(L, { cmd: "play", id: list.items[0].id, height: 480 }, SENDER(22));
  assert.equal(reply.ok, true);
  assert.equal(b.native[0].msg.url, "https://media.fixture.example/muxed/level_480/sample_480.m3u8");
  assert.equal("audio_url" in b.native[0].msg, false);
});

test("hls no H.264 at all: list says so, play refuses, nothing sent", async () => {
  const { b, L } = loadBackground((url) => (url.endsWith("hevc_only.m3u8") ? fx("hls_noh264_hevc_only.m3u8") : MEDIA_CLEAR));
  sendHeaders(L, 23, "https://cdn.example/hevc_only.m3u8", "application/vnd.apple.mpegurl");
  const list = await onMessage(L, { cmd: "list" }, SENDER(23));
  assert.equal(list.items[0].no_h264, true);
  const reply = await onMessage(L, { cmd: "play", id: list.items[0].id, height: 360 }, SENDER(23));
  assert.deepEqual(J(reply), { ok: false, error: "No H.264, it will not play" });
  assert.equal(b.native.length, 0);
});

test("hls DRM in separate audio playlist marks item and play refuses", async () => {
  const { b, L } = loadBackground((url) => (url.includes("/audio/en/") ? MEDIA_SAMPLE_AES : url === HLSAV ? fx("hls_vimeo_like.m3u8") : MEDIA_CLEAR));
  sendHeaders(L, 24, HLSAV, "application/vnd.apple.mpegurl");
  const list = await onMessage(L, { cmd: "list" }, SENDER(24));
  assert.equal(list.items[0].drm, true);
  const reply = await onMessage(L, { cmd: "play", id: list.items[0].id, height: 720 }, SENDER(24));
  assert.equal(reply.error, "The site is protected (DRM), it will not play");
  assert.equal(b.native.length, 0);
});

test("embedded youtube: list gets canonical embeds, play sends watch url with page referer and youtube cookies", async () => {
  const { b, L } = loadBackground(() => "");
  const page = "https://news.example/article";
  const e1 = "https://www.youtube.com/watch?v=AAAaaa11111";
  const e2 = "https://www.youtube.com/watch?v=BBBbbb22222";
  const list = await onMessage(L, { cmd: "list", embeds: [e1, e2, "https://evil.example/watch?v=x", e1] }, SENDER(25, page));
  assert.deepEqual(J(list.embeds), [e1, e2]);
  const reply = await onMessage(L, { cmd: "play", embed: e2, height: 480 }, SENDER(25, page));
  assert.equal(reply.ok, true);
  const m = b.native[0].msg;
  assert.equal(m.url, e2);
  assert.equal(m.referer, page);
  assert.equal(m.key, e2);
  assert.equal(m.max_height, 480);
  assert.deepEqual(J(b.cookieQueries), [{ url: e2 }]);
  assert.deepEqual(J(b.sent), [{ tabId: 25, msg: { cmd: "pause" } }]);
});

test("embedded youtube: play refuses urls not reported by the page", async () => {
  const { b, L } = loadBackground(() => "");
  await onMessage(L, { cmd: "list", embeds: ["https://www.youtube.com/watch?v=AAAaaa11111"] }, SENDER(26));
  const other = await onMessage(L, { cmd: "play", embed: "https://www.youtube.com/watch?v=ZZZzzz99999", height: 360 }, SENDER(26));
  assert.deepEqual(J(other), { ok: false, error: "The video is not on the page any more, reload the page" });
  const lookalike = await onMessage(L, { cmd: "play", embed: "https://youtube.com.evil.example/watch?v=AAAaaa11111", height: 360 }, SENDER(26));
  assert.equal(lookalike.ok, false);
  assert.equal(b.native.length, 0);
});

test("end to end: background list/play drive content pause", async () => {
  const { b, L } = loadBackground((url) => (url.endsWith("master.m3u8") ? MASTER : MEDIA_CLEAR));
  // content script in the same frame: pause is delivered through tabs.sendMessage
  const contentBrowser = mockBrowser();
  const cctx = { browser: contentBrowser, location: { href: SITE }, Date: { now: () => 1000 } };
  const els = [{ paused: false, calls: 0, pause() { this.paused = true; this.calls++; } }];
  const docListeners = {};
  cctx.document = {
    body: null,
    addEventListener(type, fn) { (docListeners[type] = docListeners[type] || []).push(fn); },
    querySelectorAll() { return els; },
    querySelector() { return null; },
  };
  cctx.window = cctx;
  cctx.top = cctx;
  vm.createContext(cctx);
  cctx.browser.i18n = I18N;
  vm.runInContext(read("lib.js"), cctx);
  vm.runInContext(read("content.js"), cctx);
  b.onTabMessage = (tabId, msg) => contentBrowser.L.message[0].fn(msg);
  sendHeaders(L, 12, "https://cdn.example/a/master.m3u8", "application/vnd.apple.mpegurl");
  const list = await onMessage(L, { cmd: "list" }, SENDER(12));
  const reply = await onMessage(L, { cmd: "play", id: list.items[0].id, height: 360 }, SENDER(12));
  assert.equal(reply.ok, true);
  assert.equal(b.native[0].msg.url, "https://cdn.example/a/360/index.m3u8");
  assert.equal(els[0].paused, true);
});

// ---------- content.js ----------

function loadContent(now) {
  const cb = mockBrowser();
  const els = [{ paused: false, calls: 0, pause() { this.paused = true; this.calls++; } }];
  const docListeners = {};
  const ctx = {
    browser: cb,
    location: { href: SITE },
    Date: { now: () => now.t },
    console,
  };
  ctx.document = {
    body: null,
    addEventListener(type, fn) { (docListeners[type] = docListeners[type] || []).push(fn); },
    querySelectorAll() { return els; },
    querySelector() { return null; },
    createElement() { throw new Error("UI is not needed in this test"); },
  };
  ctx.window = ctx;
  ctx.top = ctx;
  vm.createContext(ctx);
  ctx.browser.i18n = I18N;
  vm.runInContext(read("lib.js"), ctx);
  vm.runInContext(read("content.js"), ctx);
  return { cb, els, docListeners };
}

test("content: encrypted event sends drm-detected from every frame", () => {
  const { cb, docListeners } = loadContent({ t: 0 });
  docListeners.encrypted[0]({});
  assert.deepEqual(J(cb.contentMsgs), [{ cmd: "drm-detected" }]);
});

test("content: pause pauses media and re-pauses restarts within 10 s only", () => {
  const now = { t: 1000 };
  const { cb, els, docListeners } = loadContent(now);
  cb.L.message[0].fn({ cmd: "pause" });
  assert.equal(els[0].paused, true);
  docListeners.play[0]({ target: els[0] });
  assert.equal(els[0].calls, 2);
  now.t = 1000 + 10001;
  els[0].paused = false;
  docListeners.play[0]({ target: els[0] });
  assert.equal(els[0].paused, false);
});

// Minimal fake DOM: check that the panel is built and the "To player" button opens the list.
class FakeEl {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.listeners = {};
    this.style = {};
    this.className = "";
    this.textContent = "";
    this.disabled = false;
    this.attrs = {};
  }
  appendChild(c) { this.children.push(c); return c; }
  get textContent() { return this._text; }
  set textContent(v) {
    this._text = v;
    if (v === "") this.children = [];
  }
  setAttribute(k, v) { this.attrs[k] = v; }
  attachShadow(init) { this.shadowMode = init.mode; this.shadow = new FakeEl("#shadow"); return this.shadow; }
  addEventListener(t, f) { this.listeners[t] = f; }
  // press: by the person (trusted); click() and dispatchEvent: by a page script, as in Firefox.
  press(type = "click") { if (this.listeners[type]) this.listeners[type]({ type, isTrusted: true }); }
  click() { this.dispatchEvent({ type: "click" }); }
  dispatchEvent(e) { if (this.listeners[e.type]) this.listeners[e.type]({ type: e.type, isTrusted: false }); }
  querySelector() { return null; }
  all() { return [this, ...this.children.flatMap((c) => c.all())]; }
  find(cls) { return this.all().find((e) => e.className === cls); }
  texts() { return this.all().map((e) => e.textContent).filter((t) => t); }
}

test("content UI: fab shows list with DRM note and quality buttons, no host error on empty panel", async () => {
  const cb = mockBrowser();
  const bodyEl = new FakeEl("body");
  const videoEl = { paused: false, pause() {} };
  cb.runtime.sendMessage = async (msg) => {
    if (msg.cmd === "list") {
      return { youtube: false, drm: false, items: [{ id: 5, type: "hls", label: "HLS: a.m3u8", drm: true, variants: [{ height: 720, url: "u" }] }] };
    }
    return { ok: true };
  };
  const ctx = {
    browser: cb,
    location: { href: SITE },
    Date: { now: () => 0 },
    console,
    setInterval: () => 0,
    document: {
      body: bodyEl,
      addEventListener() {},
      querySelectorAll() { return [videoEl]; },
      querySelector() { return videoEl; },
      createElement(tag) { return new FakeEl(tag); },
    },
  };
  ctx.window = ctx;
  ctx.top = ctx;
  vm.createContext(ctx);
  ctx.browser.i18n = I18N;
  vm.runInContext(read("lib.js"), ctx);
  vm.runInContext(read("content.js"), ctx);
  const host = bodyEl.children[0];
  const fab = host.shadow.find("fab");
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(fab.style.display, "block");
  fab.press("click");
  await new Promise((r) => setTimeout(r, 20));
  const panel = host.shadow.find("panel");
  assert.equal(panel.style.display, "block");
  const texts = panel.texts();
  assert.ok(texts.includes("HLS: a.m3u8"));
  assert.ok(texts.includes("The site is protected (DRM), it will not play"));
  const q = panel.all().filter((e) => e.className === "q");
  assert.deepEqual(q.map((e) => e.textContent), ["360p", "480p", "720p"]);
  assert.ok(q.every((e) => e.disabled));
});

test("content: top frame reports youtube embeds from iframe src and data-src to background", async () => {
  const cb = mockBrowser();
  const bodyEl = new FakeEl("body");
  const frames = [
    { getAttribute: (a) => ({ src: "https://www.youtube.com/embed/AAAaaa11111?rel=0" })[a] || null },
    { getAttribute: (a) => ({ src: "about:blank", "data-src": "https://www.youtube-nocookie.com/embed/BBBbbb22222" })[a] || null },
    { getAttribute: (a) => ({ src: "https://www.youtube.com/embed/videoseries?list=PL1" })[a] || null },
    { getAttribute: (a) => ({ src: "https://youtube.com.evil.example/embed/CCCccc33333" })[a] || null },
  ];
  const ctx = {
    browser: cb,
    location: { href: SITE },
    Date: { now: () => 0 },
    console,
    URL,
    setInterval: () => 0,
    document: {
      body: bodyEl,
      addEventListener() {},
      querySelectorAll(sel) { return sel.indexOf("iframe") >= 0 ? frames : []; },
      querySelector() { return null; },
      createElement(tag) { return new FakeEl(tag); },
    },
  };
  ctx.window = ctx;
  ctx.top = ctx;
  vm.createContext(ctx);
  ctx.browser.i18n = I18N;
  vm.runInContext(read("lib.js"), ctx);
  vm.runInContext(read("content.js"), ctx);
  await new Promise((r) => setTimeout(r, 20));
  const listMsgs = cb.contentMsgs.filter((m) => m.cmd === "list");
  assert.ok(listMsgs.length >= 1);
  assert.deepEqual(J(listMsgs[0].embeds), [
    "https://www.youtube.com/watch?v=AAAaaa11111",
    "https://www.youtube.com/watch?v=BBBbbb22222",
  ]);
});

test("content UI: one row per youtube embed with play buttons", async () => {
  const cb = mockBrowser();
  const bodyEl = new FakeEl("body");
  const e1 = "https://www.youtube.com/watch?v=AAAaaa11111";
  const e2 = "https://www.youtube.com/watch?v=BBBbbb22222";
  cb.runtime.sendMessage = async (msg) => {
    if (msg.cmd === "list") return { youtube: false, drm: false, items: [], embeds: [e1, e2] };
    return { ok: true };
  };
  const ctx = {
    browser: cb,
    location: { href: SITE },
    Date: { now: () => 0 },
    console,
    URL,
    setInterval: () => 0,
    document: {
      body: bodyEl,
      addEventListener() {},
      querySelectorAll() { return []; },
      querySelector() { return null; },
      createElement(tag) { return new FakeEl(tag); },
    },
  };
  ctx.window = ctx;
  ctx.top = ctx;
  vm.createContext(ctx);
  ctx.browser.i18n = I18N;
  vm.runInContext(read("lib.js"), ctx);
  vm.runInContext(read("content.js"), ctx);
  const host = bodyEl.children[0];
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(host.shadow.find("fab").style.display, "block");
  host.shadow.find("fab").press("click");
  await new Promise((r) => setTimeout(r, 20));
  const texts = host.shadow.find("panel").texts();
  assert.ok(texts.includes("YouTube in a frame: " + e1));
  assert.ok(texts.includes("YouTube in a frame: " + e2));
  assert.equal(host.shadow.find("panel").all().filter((e) => e.className === "q").length, 6);
});

// ---------- height buttons with FRAME-RATE > 31 ----------

function loadPanelWithItems(items) {
  const cb = mockBrowser();
  const bodyEl = new FakeEl("body");
  cb.runtime.sendMessage = async (msg) => {
    if (msg.cmd === "list") return { youtube: false, drm: false, items, embeds: [] };
    return { ok: true };
  };
  const ctx = {
    browser: cb,
    location: { href: SITE },
    Date: { now: () => 0 },
    console,
    URL,
    setInterval: () => 0,
    document: {
      body: bodyEl,
      addEventListener() {},
      querySelectorAll() { return []; },
      querySelector() { return null; },
      createElement(tag) { return new FakeEl(tag); },
    },
  };
  ctx.window = ctx;
  ctx.top = ctx;
  vm.createContext(ctx);
  ctx.browser.i18n = I18N;
  vm.runInContext(read("lib.js"), ctx);
  vm.runInContext(read("content.js"), ctx);
  return bodyEl.children[0];
}

async function panelQualityTexts(items) {
  const host = loadPanelWithItems(items);
  await new Promise((r) => setTimeout(r, 20));
  host.shadow.find("fab").press("click");
  await new Promise((r) => setTimeout(r, 20));
  return host.shadow.find("panel").all().filter((e) => e.className === "q").map((e) => e.textContent);
}

test("content: HLS over 31 fps offers only heights that give a different variant", async () => {
  const variants = [
    { height: 1080, url: "u1080", frameRate: 60 },
    { height: 720, url: "u720", frameRate: 60 },
    { height: 480, url: "u480", frameRate: 30 },
    { height: 360, url: "u360", frameRate: 30 },
  ];
  const q = await panelQualityTexts([{ id: 1, type: "hls", label: "HLS: a", drm: false, variants }]);
  assert.deepEqual(q, ["360p", "480p"]);
});

test("content: HLS with only over-31 fps variants offers just 360p", async () => {
  const variants = [
    { height: 1080, url: "u1080", frameRate: 60 },
    { height: 720, url: "u720", frameRate: 60 },
  ];
  const q = await panelQualityTexts([{ id: 2, type: "hls", label: "HLS: b", drm: false, variants }]);
  assert.deepEqual(q, ["360p"]);
});

test("content: HLS without FRAME-RATE keeps all three heights", async () => {
  const variants = [
    { height: 720, url: "u720" },
    { height: 480, url: "u480" },
    { height: 360, url: "u360" },
  ];
  const q = await panelQualityTexts([{ id: 3, type: "hls", label: "HLS: c", drm: false, variants }]);
  assert.deepEqual(q, ["360p", "480p", "720p"]);
});

// ---------- duplicates in the panel ----------

const BIP = "https://cdn.example/bip/master.m3u8";
const BIP_MASTER = [
  "#EXTM3U",
  "#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720,CODECS=\"avc1.64001f,mp4a.40.2\"",
  "v5/prog_index.m3u8",
  "#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=1920x1080,CODECS=\"avc1.640028,mp4a.40.2\"",
  "v9/prog_index.m3u8",
].join("\n");

// a request with a response: headers and status, as in onHeadersReceived
function sendResp(L, tabId, url, responseHeaders, statusCode = 200) {
  const requestId = "d" + Math.random();
  fire(L, "beforeSend", { requestId, tabId, requestHeaders: [] });
  fire(L, "headers", { requestId, tabId, url, statusCode, responseHeaders });
}
const MP4 = [{ name: "Content-Type", value: "video/mp4" }];
const sized = (n) => [{ name: "Content-Type", value: "video/mp4" }, { name: "Content-Length", value: String(n) }];

test("duplicates: bipbop-like master hides its variant playlists, variant mp4s and subfolder playlists", async () => {
  const { L } = loadBackground((url) => (url === BIP ? BIP_MASTER : MEDIA_CLEAR));
  sendHeaders(L, 30, BIP, "application/vnd.apple.mpegurl");
  sendHeaders(L, 30, "https://cdn.example/bip/v5/prog_index.m3u8", "application/vnd.apple.mpegurl");
  sendHeaders(L, 30, "https://cdn.example/bip/v9/prog_index.m3u8", "application/vnd.apple.mpegurl");
  sendHeaders(L, 30, "https://cdn.example/bip/v5/main.mp4", "video/mp4");
  sendHeaders(L, 30, "https://cdn.example/bip/v9/main.mp4", "video/mp4");
  sendHeaders(L, 30, "https://cdn.example/bip/v5/sub/prog_index.m3u8", "application/vnd.apple.mpegurl");
  const list = await onMessage(L, { cmd: "list" }, SENDER(30));
  assert.deepEqual(J(list.items.map((i) => i.label)), ["HLS: master.m3u8"]);
});

test("duplicates: files that arrived before the master are hidden too", async () => {
  const { L } = loadBackground((url) => (url === BIP ? BIP_MASTER : MEDIA_CLEAR));
  sendHeaders(L, 31, "https://cdn.example/bip/v5/main.mp4", "video/mp4");
  sendHeaders(L, 31, "https://cdn.example/bip/v9/prog_index.m3u8", "application/vnd.apple.mpegurl");
  sendHeaders(L, 31, BIP, "application/vnd.apple.mpegurl");
  const list = await onMessage(L, { cmd: "list" }, SENDER(31));
  assert.deepEqual(J(list.items.map((i) => i.label)), ["HLS: master.m3u8"]);
});

test("duplicates: mp4 in another folder of the same site stays", async () => {
  const { L } = loadBackground((url) => (url === BIP ? BIP_MASTER : MEDIA_CLEAR));
  sendHeaders(L, 32, BIP, "application/vnd.apple.mpegurl");
  sendHeaders(L, 32, "https://cdn.example/other/film.mp4", "video/mp4");
  sendHeaders(L, 32, "https://cdn.example/bip/v5/main.mp4", "video/mp4");
  const list = await onMessage(L, { cmd: "list" }, SENDER(32));
  assert.deepEqual(J(list.items.map((i) => i.label)), ["HLS: master.m3u8", "File: film.mp4"]);
});

test("duplicates: same mp4 url with different query shows once", async () => {
  const { L } = loadBackground(() => "");
  sendHeaders(L, 33, "https://cdn.example/f/film.mp4?t=1", "video/mp4");
  sendHeaders(L, 33, "https://cdn.example/f/film.mp4?t=2", "video/mp4");
  const list = await onMessage(L, { cmd: "list" }, SENDER(33));
  assert.equal(list.items.length, 1);
  assert.equal(list.items[0].label, "File: film.mp4");
});

test("duplicates: same file name and size on different hosts shows once, other size stays", async () => {
  const { L } = loadBackground(() => "");
  sendResp(L, 34, "https://a.example/x/film.mkv", sized(1000));
  sendResp(L, 34, "https://b.example/y/film.mkv", sized(1000));
  sendResp(L, 34, "https://c.example/z/film.mkv", sized(2000));
  const list = await onMessage(L, { cmd: "list" }, SENDER(34));
  assert.equal(list.items.length, 2);
});

test("duplicates: partial 206 uses Content-Range total; 206 without total has no size", async () => {
  const { L } = loadBackground(() => "");
  sendResp(L, 35, "https://a.example/x/film.mp4?k=1", [
    { name: "Content-Type", value: "video/mp4" },
    { name: "Content-Range", value: "bytes 0-99/5000" },
    { name: "Content-Length", value: "100" },
  ], 206);
  sendResp(L, 35, "https://b.example/y/film.mp4?k=2", sized(5000));
  sendResp(L, 35, "https://c.example/z/film.mp4", [
    { name: "Content-Type", value: "video/mp4" },
    { name: "Content-Length", value: "100" },
  ], 206);
  const list = await onMessage(L, { cmd: "list" }, SENDER(35));
  assert.equal(list.items.length, 2);
});

test("duplicates: same name without size on different hosts stays two", async () => {
  const { L } = loadBackground(() => "");
  sendResp(L, 36, "https://a.example/x/clip.webm", [{ name: "Content-Type", value: "video/webm" }]);
  sendResp(L, 36, "https://b.example/y/clip.webm", [{ name: "Content-Type", value: "video/webm" }]);
  const list = await onMessage(L, { cmd: "list" }, SENDER(36));
  assert.equal(list.items.length, 2);
});

// ---------- first tap: waiting for the list, pending ----------

const tick = (ms = 20) => new Promise((r) => setTimeout(r, ms));

test("background list returns within the limit with pending:true when fetch never resolves", async () => {
  const { L } = loadBackground(() => new Promise(() => {}));
  sendHeaders(L, 41, "https://cdn.example/a/master.m3u8", "application/vnd.apple.mpegurl");
  const t0 = Date.now();
  const list = await onMessage(L, { cmd: "list" }, SENDER(41));
  assert.ok(Date.now() - t0 < 1000, "list must return quickly");
  assert.equal(list.pending, true);
  assert.equal(list.items.length, 1);
  sendHeaders(L, 42, "https://cdn.example/f/film.mp4", "video/mp4");
  const plain = await onMessage(L, { cmd: "list" }, SENDER(42));
  assert.equal(plain.pending, false);
});

test("background play waits for the item to be analyzed: DRM in a variant still refuses", async () => {
  const MASTER_URL = "https://cdn.example/g/master.m3u8";
  let releaseMaster;
  const gate = new Promise((r) => { releaseMaster = r; });
  const { b, L } = loadBackground(async (url) => {
    if (url === MASTER_URL) { await gate; return MASTER; }
    return url.indexOf("/720/") >= 0 ? MEDIA_SAMPLE_AES : MEDIA_CLEAR;
  });
  sendHeaders(L, 43, MASTER_URL, "application/vnd.apple.mpegurl");
  const list = await onMessage(L, { cmd: "list" }, SENDER(43));
  assert.equal(list.pending, true);
  const playP = onMessage(L, { cmd: "play", id: list.items[0].id, height: 720 }, SENDER(43));
  await tick();
  assert.equal(b.native.length, 0, "the player must not get a request before it is ready");
  releaseMaster();
  const reply = await playP;
  assert.equal(reply.error, "The site is protected (DRM), it will not play");
  assert.equal(b.native.length, 0);
});

function loadPanelCustom(listReply) {
  const cb = mockBrowser();
  const bodyEl = new FakeEl("body");
  cb.runtime.sendMessage = async (msg) => (msg.cmd === "list" ? listReply(msg) : { ok: true });
  const ctx = {
    browser: cb,
    location: { href: SITE },
    Date: { now: () => 0 },
    console,
    URL,
    setInterval: () => 0,
    setTimeout,
    document: {
      body: bodyEl,
      addEventListener() {},
      querySelectorAll() { return []; },
      querySelector() { return null; },
      createElement(tag) { return new FakeEl(tag); },
    },
  };
  ctx.window = ctx;
  ctx.top = ctx;
  vm.createContext(ctx);
  ctx.browser.i18n = I18N;
  vm.runInContext(read("lib.js"), ctx);
  vm.runInContext(read("content.js"), ctx);
  return bodyEl.children[0];
}

test("content: first tap opens the panel at once with 'Looking for video…' while the list is pending", async () => {
  const host = loadPanelCustom(() => new Promise(() => {}));
  await tick();
  host.shadow.find("fab").press("click");
  const panel = host.shadow.find("panel");
  assert.equal(panel.style.display, "block");
  assert.deepEqual(panel.texts(), ["Looking for video…"]);
});

test("content: close while the list is pending, then the list arrives: panel stays closed", async () => {
  const resolvers = [];
  const host = loadPanelCustom(() => new Promise((r) => resolvers.push(r)));
  await tick();
  const fab = host.shadow.find("fab");
  fab.press("click");
  fab.press("click");
  resolvers.forEach((r) => r({ youtube: false, drm: false, items: [{ id: 1, type: "hls", label: "HLS: late", drm: false, variants: [] }], embeds: [] }));
  await tick();
  const panel = host.shadow.find("panel");
  assert.equal(panel.style.display, "none");
  assert.equal(panel.texts().includes("HLS: late"), false);
});

test("content: pending list is asked again every 500 ms and rows appear when ready", async () => {
  let n = 0;
  const host = loadPanelCustom(async () => {
    n++;
    if (n <= 2) return { youtube: false, drm: false, items: [], embeds: [], pending: true };
    return { youtube: false, drm: false, items: [{ id: 7, type: "hls", label: "HLS: slow", drm: false, variants: [] }], embeds: [], pending: false };
  });
  await tick();
  host.shadow.find("fab").press("click");
  await tick();
  const panel = host.shadow.find("panel");
  assert.ok(panel.texts().includes("Looking for video…"));
  assert.equal(panel.texts().includes("No video found on the page"), false);
  await tick(700);
  assert.ok(host.shadow.find("panel").texts().includes("HLS: slow"));
});

test("content: fab is pressed on pointerdown and released on pointerup, pointercancel or click", () => {
  const host = loadPanelCustom(() => new Promise(() => {}));
  const fab = host.shadow.find("fab");
  fab.press("pointerdown");
  assert.equal(fab.className, "fab pressed");
  fab.press("pointerup");
  assert.equal(fab.className, "fab");
  fab.press("pointerdown");
  fab.press("pointercancel");
  assert.equal(fab.className, "fab");
  fab.press("pointerdown");
  fab.press("click");
  assert.equal(fab.className, "fab");
});

test("content: unchanged pending list is not re-rendered on follow ticks (button objects stay the same)", async () => {
  let n = 0;
  const host = loadPanelCustom(async () => {
    n++;
    return { youtube: false, drm: false, items: [{ id: 9, type: "hls", label: "HLS: still", drm: false, variants: [] }], embeds: [], pending: n <= 4 };
  });
  await tick();
  host.shadow.find("fab").press("click");
  await tick();
  const before = host.shadow.find("panel").all().filter((e) => e.className === "q");
  assert.ok(before.length > 0);
  await tick(1200);
  const after = host.shadow.find("panel").all().filter((e) => e.className === "q");
  assert.equal(after.length, before.length);
  after.forEach((b, i) => assert.equal(b, before[i]));
});

// ---------- only the person can use the panel ----------

test("content UI: click() and dispatchEvent from the page do nothing, a real press plays", async () => {
  const cb = mockBrowser();
  const bodyEl = new FakeEl("body");
  const sent = [];
  let items = [{ id: 1, type: "file", label: "File: a.mp4", variants: [] }];
  cb.runtime.sendMessage = async (msg) => {
    if (msg.cmd !== "list") { sent.push(msg); return { ok: true }; }
    return { youtube: false, drm: false, items };
  };
  const ctx = {
    browser: cb, location: { href: SITE }, Date: { now: () => 0 }, console, setInterval: () => 0,
    document: {
      body: bodyEl, addEventListener() {}, querySelectorAll() { return []; }, querySelector() { return {}; },
      createElement(tag) { return new FakeEl(tag); },
    },
  };
  ctx.window = ctx;
  ctx.top = ctx;
  vm.createContext(ctx);
  ctx.browser.i18n = I18N;
  vm.runInContext(read("lib.js"), ctx);
  vm.runInContext(read("content.js"), ctx);
  const host = bodyEl.children[0];
  assert.equal(host.shadowMode, "closed");
  const fab = host.shadow.find("fab");
  const panel = () => host.shadow.find("panel");
  await tick();
  fab.click();
  fab.dispatchEvent({ type: "click" });
  fab.dispatchEvent({ type: "pointerdown" });
  await tick();
  assert.notEqual(panel().style.display, "block");
  assert.equal(fab.className, "fab");
  // the row button and the "open through yt-dlp" button
  for (const [cls, want] of [["q", { cmd: "play", id: 1 }], ["act", { cmd: "play", page: true }]]) {
    fab.press();
    await tick();
    const b = panel().all().find((e) => e.className === cls);
    sent.length = 0;
    b.click();
    b.dispatchEvent({ type: "click" });
    assert.deepEqual(sent, []);
    b.press();
    assert.deepEqual(J(sent), [want]);
    fab.press();  // close
    items = [];
  }
});

test("content: listeners are added only on the document and through onUser", () => {
  const added = read("content.js").match(/[\w.]+\.addEventListener\(/g);
  assert.deepEqual(added.filter((a) => a !== "document.addEventListener("), ["el.addEventListener("]);
});

// ---------- cookie store of the tab ----------

test("play: cookies come from the tab's store (container, private window)", async () => {
  for (const [store, want] of [["firefox-container-2", "firefox-container-2"], [undefined, undefined]]) {
    const { b, L } = loadBackground(() => "");
    sendHeaders(L, 77, PAGE_MP4, "video/mp4");
    const sender = SENDER(77);
    if (store) sender.tab.cookieStoreId = store;
    const rows = (await onMessage(L, { cmd: "list" }, sender)).items;
    await onMessage(L, { cmd: "play", id: rows[0].id }, sender);
    assert.equal(b.cookieQueries.length, 1);
    assert.equal(b.cookieQueries[0].storeId, want);
    assert.equal("storeId" in b.cookieQueries[0], !!store);
  }
});

// ---------- redirects: one row per file ----------

const hop = (L, id, url, code, h) => { fire(L, "beforeSend", { requestId: id, tabId: 77, requestHeaders: [] }); fire(L, "headers", { requestId: id, tabId: 77, url, statusCode: code, responseHeaders: h }); };
const V = { name: "Content-Type", value: "video/mp4" }, M = { name: "Content-Type", value: "application/vnd.apple.mpegurl" }, R = { name: "Content-Range", value: "bytes 0-99/5000" };
const to = (u) => ({ name: "Location", value: u }), A = "https://a.example/d/", B = "https://dn1.b.example/i/";
for (const [name, steps, want] of [
  ["302 then 206, same name", [["1", A + "f.mp4", 302, [V, to(B + "f.mp4")]], ["1", B + "f.mp4", 206, [V, R]]], ["File: f.mp4"]],
  ["307 to another name", [["1", A + "77.mp4", 307, [V, to(B + "film.mp4")]], ["1", B + "film.mp4", 206, [V, R]]], ["File: film.mp4"]],
  ["302 playlist", [["1", A + "m.m3u8", 302, [M, to(B + "m.m3u8")]], ["1", B + "m.m3u8", 200, [M]]], ["HLS: m.m3u8"]],
  ["304 from cache stays", [["1", A + "c.mp4", 304, [V]]], ["File: c.mp4"]],
  ["two different films stay two", [["1", A + "x.mp4", 302, [V, to(B + "x.mp4")]], ["1", B + "x.mp4", 206, [V, R]], ["2", B + "y.mp4", 206, [V, R]]], ["File: x.mp4", "File: y.mp4"]],
]) test("redirects: " + name, async () => { const { L } = loadBackground(() => MEDIA_CLEAR); steps.forEach((s) => hop(L, ...s)); const l = await onMessage(L, { cmd: "list" }, SENDER(77)); assert.deepEqual(J(l.items.map((i) => i.label)), want); });
test("redirects: chain of two redirects shows only the final file", async () => {
  const { L } = loadBackground(() => "");
  hop(L, "c", A + "f.mp4", 302, [V, to(B + "f.mp4")]); hop(L, "c", B + "f.mp4", 302, [V, to(B + "g/f.mp4")]); hop(L, "c", B + "g/f.mp4", 206, [V, R]);
  assert.equal((await onMessage(L, { cmd: "list" }, SENDER(77))).items.length, 1);
});

test("redirects: a redirected page keeps one row, the next page still clears the list", async () => {
  const { L } = loadBackground(() => "");
  const from = A + "redir.html", target = A + "renamed-target.mp4";
  const page = (requestId, url) => fire(L, "beforeReq", { requestId, tabId: 77, type: "main_frame", url });
  const list = async () => J((await onMessage(L, { cmd: "list" }, SENDER(77))).items.map((i) => i.label));
  page("p1", from);
  hop(L, "p1", from, 302, [to(target)]);
  fire(L, "redirect", { requestId: "p1", tabId: 77, url: from, redirectUrl: target });
  page("p1", target);
  hop(L, "p1", target, 200, [V]);
  await onMessage(L, { cmd: "media-src", urls: [from] }, SENDER(77, target));
  assert.deepEqual(await list(), ["File: renamed-target.mp4"]);
  page("p2", A + "next.html");
  assert.deepEqual(await list(), []);
  await onMessage(L, { cmd: "media-src", urls: [from] }, SENDER(77, A + "next.html"));
  assert.deepEqual(await list(), ["File: redir.html"]);
});

// ---------- languages ----------

test("_locales: en and ru have the same keys and placeholders, manifest defaults to en", () => {
  const en = messages("en");
  const ru = messages("ru");
  assert.deepEqual(Object.keys(ru).sort(), Object.keys(en).sort());
  Object.keys(en).forEach((k) => assert.deepEqual(ru[k].placeholders, en[k].placeholders, k));
  assert.equal(JSON.parse(read("manifest.json")).default_locale, "en");
});

test("_locales: every key used by the scripts exists", () => {
  const en = messages("en");
  ["lib.js", "background.js", "content.js"].forEach((f) => {
    for (const m of read(f).matchAll(/msgText\("(\w+)"/g)) assert.ok(en[m[1]], f + ": " + m[1]);
  });
});

test("_locales: Russian messages are used when the browser picks ru", () => {
  assert.equal(i18nMock("ru").getMessage("toPlayer"), "В плеер");
  assert.equal(i18nMock("en").getMessage("toPlayer"), "To player");
  assert.equal(i18nMock("ru").getMessage("errNoHost", ["kino_host", "x"]), "kino не установлен (хост kino_host): x");
});

// ---------- media the page plays but webRequest did not see ----------

const FRAME = "https://frame.example/player";
const PAGE_MP4 = "https://cdn.example/v/movie.mp4?sig=1";

const pageSays = (L, urls, tabId = 7) =>
  onMessage(L, { cmd: "media-src", urls }, Object.assign(SENDER(tabId), { url: FRAME + "#t=1" }));
const rowsOf = async (L, tabId = 7) => J(await onMessage(L, { cmd: "list" }, SENDER(tabId))).items;

test("media-src: a video from the cache becomes a row, Referer is the frame address", async () => {
  const { b, L } = loadBackground(() => "");
  await pageSays(L, [PAGE_MP4]);
  const rows = await rowsOf(L);
  assert.deepEqual(rows.map((r) => r.type), ["file"]);
  await onMessage(L, { cmd: "play", id: rows[0].id }, SENDER(7));
  assert.equal(b.native[0].msg.url, PAGE_MP4);
  assert.equal(b.native[0].msg.referer, FRAME);
  assert.equal(b.native[0].msg.ua, "UA-browser");
});

test("media-src: blob:, data: and segments are not taken; an address without extension is a file", async () => {
  const { L } = loadBackground(() => "");
  await pageSays(L, ["blob:https://site.example/1", "data:video/mp4;base64,AA", "https://cdn.example/s/1.ts", 5]);
  assert.equal((await rowsOf(L)).length, 0);
  await pageSays(L, ["https://cdn.example/get?id=1"]);
  assert.deepEqual((await rowsOf(L)).map((r) => r.type), ["file"]);
});

test("media-src: no second row when webRequest already added the file, or repeated reports", async () => {
  const { L } = loadBackground(() => "");
  sendHeaders(L, 7, PAGE_MP4, "video/mp4");
  await pageSays(L, [PAGE_MP4]);
  await pageSays(L, ["https://cdn.example/v/movie.mp4?sig=2"]);
  await pageSays(L, [PAGE_MP4]);
  assert.equal((await rowsOf(L)).length, 1);
});

test("media-src first, webRequest after: one row with the request's Referer", async () => {
  const { b, L } = loadBackground(() => "");
  await pageSays(L, [PAGE_MP4]);
  const id = (await rowsOf(L))[0].id;
  sendHeaders(L, 7, PAGE_MP4, "video/mp4");
  const rows = await rowsOf(L);
  assert.deepEqual(rows.map((r) => r.id), [id]);
  await onMessage(L, { cmd: "play", id }, SENDER(7));
  assert.equal(b.native[0].msg.referer, SITE);
});

test("media-src: after a 302 the page still reports the original address: one row", async () => {
  const from = "https://site.example/get?id=1";
  const via = "https://site.example/step";
  for (const pageFirst of [false, true]) {
    const { b, L } = loadBackground(() => "");
    if (pageFirst) await pageSays(L, [from]);
    fire(L, "redirect", { tabId: 7, url: from, redirectUrl: via });
    fire(L, "redirect", { tabId: 7, url: via, redirectUrl: PAGE_MP4 });
    sendHeaders(L, 7, PAGE_MP4, "video/mp4");
    await pageSays(L, [from]);
    const rows = await rowsOf(L);
    assert.equal(rows.length, 1, "pageFirst=" + pageFirst);
    await onMessage(L, { cmd: "play", id: rows[0].id }, SENDER(7));
    assert.equal(b.native[0].msg.url, PAGE_MP4);
  }
});

test("media-src: a variant hidden by a master playlist is not added again; DRM still refuses", async () => {
  const master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=640x360\nv/360.m3u8\n";
  const { b, L } = loadBackground((u) => (u.endsWith("master.m3u8") ? master : ""));
  sendHeaders(L, 7, "https://cdn.example/master.m3u8", "application/vnd.apple.mpegurl");
  await rowsOf(L);
  await pageSays(L, ["https://cdn.example/v/360.m3u8"]);
  assert.equal((await rowsOf(L)).length, 1);

  await onMessage(L, { cmd: "drm-detected" }, SENDER(8));
  await pageSays(L, [PAGE_MP4], 8);
  const rows = await rowsOf(L, 8);
  const r = await onMessage(L, { cmd: "play", id: rows[0].id }, SENDER(8));
  assert.equal(r.ok, false);
  assert.equal(b.native.length, 0);
});

test("content: reports currentSrc and <source> of videos present at load and on media events", () => {
  const video = (currentSrc, sources = []) => ({
    tagName: "VIDEO", currentSrc, pause() {},
    querySelectorAll: () => sources.map((src) => ({ src })),
  });
  const present = [video(PAGE_MP4), video("", ["https://cdn.example/a.webm", "blob:https://x/1"]), video("blob:https://x/2")];
  const cb = mockBrowser();
  const listeners = {};
  const ctx = {
    browser: cb,
    location: { href: FRAME },
    Date: { now: () => 0 },
    console,
    document: {
      body: null,
      addEventListener(type, fn) { listeners[type] = fn; },
      querySelectorAll: () => present,
      querySelector() { return null; },
    },
  };
  ctx.window = ctx;
  ctx.top = {};  // an inner frame
  vm.createContext(ctx);
  ctx.browser.i18n = I18N;
  vm.runInContext(read("lib.js"), ctx);
  vm.runInContext(read("content.js"), ctx);
  assert.deepEqual(J(cb.contentMsgs), [
    { cmd: "media-src", urls: [PAGE_MP4] },
    { cmd: "media-src", urls: ["https://cdn.example/a.webm"] },
  ]);
  cb.contentMsgs.length = 0;
  listeners.loadedmetadata({ target: video("https://cdn.example/b.mp4") });
  listeners.playing({ target: video("https://cdn.example/c.mp4") });
  listeners.playing({ target: { tagName: "AUDIO", currentSrc: "https://cdn.example/d.mp3" } });
  assert.deepEqual(J(cb.contentMsgs).map((m) => m.urls[0]), ["https://cdn.example/b.mp4", "https://cdn.example/c.mp4"]);
});

test("content UI: a file and a playlist without variants have one Play button, variants keep heights", async () => {
  const cb = mockBrowser();
  const bodyEl = new FakeEl("body");
  const sent = [];
  cb.runtime.sendMessage = async (msg) => {
    sent.push(msg);
    if (msg.cmd !== "list") return { ok: true };
    return { youtube: false, drm: false, items: [
      { id: 1, type: "file", label: "File: a.mp4", variants: [] },
      { id: 2, type: "hls", label: "HLS: b.m3u8", variants: [] },
      { id: 3, type: "hls", label: "HLS: c.m3u8", variants: [{ height: 720, url: "u" }] },
    ] };
  };
  const ctx = {
    browser: cb, location: { href: SITE }, Date: { now: () => 0 }, console, setInterval: () => 0,
    document: {
      body: bodyEl, addEventListener() {}, querySelectorAll() { return []; }, querySelector() { return null; },
      createElement(tag) { return new FakeEl(tag); },
    },
  };
  ctx.window = ctx;
  ctx.top = ctx;
  vm.createContext(ctx);
  ctx.browser.i18n = I18N;
  vm.runInContext(read("lib.js"), ctx);
  vm.runInContext(read("content.js"), ctx);
  const host = bodyEl.children[0];
  host.shadow.find("fab").press("click");
  await new Promise((r) => setTimeout(r, 20));
  const q = host.shadow.find("panel").all().filter((e) => e.className === "q");
  assert.deepEqual(q.map((e) => e.textContent), ["Play", "Play", "360p", "480p", "720p"]);
  q[0].press("click");
  assert.deepEqual(J(sent[sent.length - 1]), { cmd: "play", id: 1 });
});
