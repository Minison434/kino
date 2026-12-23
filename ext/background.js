// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Minison434
/* kino extension background: watches media requests per tab, answers the content script,
 * sends the play request to the native host kino_host. Uses functions from lib.js (loaded first). */

var HOST_NAME = "kino_host";
var MAX_ITEMS = 30;
var MAX_REQ_INFO = 2000;
var MAX_EMBEDS = 10;
var MAX_REDIRECTS = 500;
var MAX_PAGE_URLS = 10;
var KIND_NAMES = { hls: "HLS", dash: "DASH" };
var HEIGHTS = [360, 480, 720];
var LIST_WAIT = 300;  // how long we wait for playlist analysis before answering the list (ms)

var tabStates = new Map();  // tabId -> {items, urls, hidden, drm}
var reqInfo = new Map();    // requestId -> {referer, ua}
var pageRequests = new Map();  // tabId -> requestId of the last main_frame request
var nextItemId = 1;
var ALL_URLS = { urls: ["<all_urls>"] };

function tabState(tabId) {
  var s = tabStates.get(tabId);
  if (!s) {
    s = { items: [], urls: new Set(), hidden: new Set(), drm: false, embeds: [], redirects: new Map() };
    tabStates.set(tabId, s);
  }
  return s;
}

function headerValue(headers, name) {
  if (!headers) return null;
  var want = name.toLowerCase();
  for (var i = 0; i < headers.length; i++) {
    if (String(headers[i].name).toLowerCase() === want) return headers[i].value;
  }
  return null;
}

function fileName(url) {
  var name;
  try {
    var parts = new URL(url).pathname.split("/").filter(function (p) { return p.length > 0; });
    name = decodeURIComponent(parts[parts.length - 1] || url);
  } catch (e) {
    name = String(url);
  }
  return name.length > 60 ? name.slice(0, 57) + "..." : name;
}

function noQuery(url) {
  return String(url || "").split("#")[0].split("?")[0];
}

// Full file name (last path segment), not shortened.
function rawName(url) {
  try {
    var parts = new URL(url).pathname.split("/").filter(function (p) { return p.length > 0; });
    return decodeURIComponent(parts[parts.length - 1] || url);
  } catch (e) {
    return String(url);
  }
}

function makeLabel(kind, url) {
  var name = kind === "file" ? msgText("kindFile") : KIND_NAMES[kind] || kind;
  return name + ": " + fileName(url);
}

function fetchText(url) {
  return fetch(url, { credentials: "include" }).then(function (r) { return r.text(); });
}

function analyze(tabId, item) {
  return fetchText(item.url).then(function (text) {
    if (item.type === "dash") {
      item.drm = dashHasDrm(text);
      return;
    }
    item.drm = hlsHasDrm(text);
    var master = parseMaster(text, item.url);
    // variant folders: all variants and audio tracks (including non H.264); their files are hidden in the list
    var dirs = [];
    master.variants.map(function (v) { return v.url; })
      .concat(master.renditions.filter(function (r) { return r.url; }).map(function (r) { return r.url; }))
      .forEach(function (u) {
        var d = noQuery(u);
        d = d.slice(0, d.lastIndexOf("/") + 1);
        if (dirs.indexOf(d) < 0) dirs.push(d);
      });
    if (dirs.length) item.variantDirs = dirs;
    if (!master.variants.length) return;
    // Video: H.264 only (when CODECS is given); audio tracks are hidden as variants.
    var choices = master.variants.filter(isH264Variant);
    item.variants = choices;
    item.renditions = master.renditions;
    item.no_h264 = choices.length === 0;
    var hide = master.variants.map(function (v) { return v.url; });
    master.renditions.forEach(function (r) { if (r.url) hide.push(r.url); });
    var s = tabStates.get(tabId);
    if (s) {
      hide.forEach(function (u) { s.hidden.add(u); });
      s.items = s.items.filter(function (i) {
        return i === item || hide.indexOf(i.url) < 0;
      });
    }
    // DRM of a master is usually in the variants and audio playlists: check them all.
    var toCheck = choices.map(function (v) { return v.url; });
    master.renditions.forEach(function (r) { if (r.url) toCheck.push(r.url); });
    return Promise.all(toCheck.map(function (u) {
      return fetchText(u).then(function (t) {
        if (hlsHasDrm(t)) item.drm = true;
      }, function () {});
    }));
  }).catch(function () {
    item.error = true;
  });
}

// Where a chain of redirects seen for this tab ends.
function redirectEnd(s, url) {
  for (var n = 0; n < 20 && s.redirects.has(url); n++) url = s.redirects.get(url);
  return url;
}

function onRedirect(details) {
  if (details.tabId < 0) return;
  var s = tabState(details.tabId);
  if (s.redirects.size >= MAX_REDIRECTS) s.redirects.delete(s.redirects.keys().next().value);
  s.redirects.set(details.url, details.redirectUrl);
}

// The address a <video> of the page plays, reported by the content script. Added only if webRequest missed it.
function addFromPage(tabId, url, referer) {
  if (typeof url !== "string" || !/^https?:\/\//i.test(url)) return;
  var s = tabState(tabId);
  if (s.redirects.has(url) || s.urls.has(url) || s.hidden.has(url)) return;  // a redirect means webRequest saw it
  var kind = classify(url, null);
  if (!kind) {
    var p = _urlPath(url);
    if (SEGMENT_EXT.some(function (e) { return p.endsWith(e); })) return;
    kind = "file";
  }
  var seen = { url: url, size: null };
  if (kind === "file" && s.items.some(function (i) { return sameFile(i, seen); })) return;
  addItem(tabId, kind, url, { referer: referer }, null, true);
}

function addItem(tabId, kind, url, info, size, fromPage) {
  var s = tabState(tabId);
  var id = null;
  if (!fromPage) {
    // webRequest knows more (type, Referer, User-Agent, final address): replace what the page reported.
    var old = s.items.findIndex(function (i) { return i.fromPage && redirectEnd(s, i.url) === url; });
    if (old >= 0) {
      id = s.items[old].id;
      s.urls.delete(s.items[old].url);
      s.items.splice(old, 1);
    }
  }
  if (s.urls.has(url) || s.hidden.has(url)) return;
  if (s.items.length >= MAX_ITEMS) return;
  s.urls.add(url);
  var item = {
    id: id === null ? nextItemId++ : id,
    fromPage: !!fromPage,
    type: kind,
    url: url,
    label: makeLabel(kind, url),
    drm: false,
    variants: [],
    renditions: [],
    no_h264: false,
    size: size === undefined ? null : size,
    referer: info.referer || null,
    ua: info.ua || null,
    done: false,
    ready: null,
  };
  s.items.push(item);
  var work = (kind === "hls" || kind === "dash") ? analyze(tabId, item) : Promise.resolve();
  item.ready = work.then(function () { item.done = true; });
}

// Links to embedded YouTube sent by the content script of the top frame.
// Only canonical youtube.com watch links, without duplicates.
function sanitizeEmbeds(list) {
  var out = [];
  if (!Array.isArray(list)) return out;
  list.forEach(function (e) {
    if (typeof e !== "string" || out.length >= MAX_EMBEDS) return;
    if (youtubeVideoUrl(e) === e && out.indexOf(e) < 0) out.push(e);
  });
  return out;
}

function onBeforeSend(details) {
  reqInfo.set(details.requestId, {
    referer: headerValue(details.requestHeaders, "Referer"),
    ua: headerValue(details.requestHeaders, "User-Agent"),
  });
  if (reqInfo.size > MAX_REQ_INFO) {
    reqInfo.delete(reqInfo.keys().next().value);
  }
}

function onHeaders(details) {
  if (details.tabId < 0) return;
  // A redirect (3xx with Location) is not a file: the final response comes separately. A 304 from cache does not get here.
  if (details.statusCode >= 300 && details.statusCode < 400 && headerValue(details.responseHeaders, "Location") !== null) return;
  var kind = classify(details.url, headerValue(details.responseHeaders, "Content-Type"));
  if (!kind) return;
  addItem(details.tabId, kind, details.url, reqInfo.get(details.requestId) || {}, totalSize(details));
}

// Full response size: the number after "/" in Content-Range; without it Content-Length, but not for 206.
function totalSize(details) {
  var cr = headerValue(details.responseHeaders, "Content-Range");
  if (cr !== null) {
    var m = /\/(\d+)\s*$/.exec(String(cr));
    return m ? parseInt(m[1], 10) : null;
  }
  if (details.statusCode === 206) return null;
  var cl = headerValue(details.responseHeaders, "Content-Length");
  return cl !== null && /^\d+$/.test(String(cl).trim()) ? parseInt(String(cl).trim(), 10) : null;
}

// A file from an HLS variant folder, or a playlist lying in such a folder, is not a separate stream.
function hiddenByMaster(item, items) {
  if (item.variantDirs && item.variantDirs.length) return false;
  var isFileOrPlaylist = (item.type === "file" && /\.(mp4|m4s)$/.test(_urlPath(item.url))) || item.type === "hls";
  if (!isFileOrPlaylist) return false;
  var u = noQuery(item.url);
  return items.some(function (m) {
    return m !== item && m.variantDirs && m.variantDirs.some(function (d) { return u.indexOf(d) === 0; });
  });
}

// The same file twice: the same url without query (mp4/webm/m4s), or the same name and the same size.
function sameFile(a, b) {
  if (noQuery(a.url) === noQuery(b.url) && /\.(mp4|webm|m4s)$/.test(_urlPath(a.url))) return true;
  return rawName(a.url) === rawName(b.url) && a.size !== null && a.size === b.size;
}

function handleList(tab, msg) {
  if (msg && Array.isArray(msg.embeds)) {
    tabState(tab.id).embeds = sanitizeEmbeds(msg.embeds);
  }
  var s0 = tabStates.get(tab.id);
  var waiting = s0 ? s0.items.map(function (i) { return i.ready; }) : [];
  var timer = null;
  var limit = new Promise(function (resolve) { timer = setTimeout(resolve, LIST_WAIT); });
  return Promise.race([Promise.all(waiting), limit]).then(function () {
    clearTimeout(timer);
    var s = tabStates.get(tab.id);
    var all = s ? s.items : [];
    var items = [];
    all.forEach(function (i) {
      if (hiddenByMaster(i, all)) return;
      if (i.type === "file" && items.some(function (k) { return k.type === "file" && sameFile(k, i); })) return;
      items.push(i);
    });
    var rows = items.map(function (i) {
      return {
        id: i.id,
        type: i.type,
        label: i.label,
        drm: i.drm,
        no_h264: !!i.no_h264,
        variants: i.variants.map(function (v) {
          var r = { height: v.height, url: v.url };
          if (v.frameRate !== undefined) r.frameRate = v.frameRate;
          return r;
        }),
      };
    });
    return {
      youtube: youtubeVideoUrl(tab.url) !== null,
      items: rows,
      embeds: s ? s.embeds.slice() : [],
      drm: !!(s && s.drm) || rows.some(function (r) { return r.drm; }),
      pending: !!(s && s.items.some(function (i) { return !i.done; })),
    };
  });
}

function pauseTab(tabId) {
  // No frameId: the message goes to every frame of the tab.
  return Promise.resolve(browser.tabs.sendMessage(tabId, { cmd: "pause" })).catch(function () {});
}

function playTarget(msg, tab) {
  var pageUrl = tab.url;
  var yt = youtubeVideoUrl(pageUrl);
  if (msg.youtube) {
    if (!yt) return { error: msgText("errNotYoutube") };
    return { url: yt, cookieUrl: pageUrl, referer: pageUrl, key: yt };
  }
  if (msg.page) {
    return { url: pageUrl, cookieUrl: pageUrl, referer: pageUrl, key: pageUrl };
  }
  if (msg.embed !== undefined) {
    var es = tabStates.get(tab.id);
    var known = es ? es.embeds : [];
    if (typeof msg.embed !== "string" || known.indexOf(msg.embed) < 0) {
      return { error: msgText("errNotFound") };
    }
    return { url: msg.embed, cookieUrl: msg.embed, referer: pageUrl, key: msg.embed };
  }
  var s = tabStates.get(tab.id);
  var item = s ? s.items.find(function (i) { return i.id === msg.id; }) : null;
  if (!item) return { error: msgText("errGone") };
  if (item.drm || (item.fromPage && s.drm)) return { error: msgText("errDrm") };
  if (item.no_h264) return { error: msgText("errNoH264") };
  var url = item.url;
  var audio = null;
  if (item.type === "hls" && typeof msg.height === "number" && item.variants.length) {
    var v = pickVariant(item.variants, msg.height);
    url = v.url;
    var rend = v.audio ? pickRendition(item.renditions, v.audio) : null;
    audio = rend && rend.url ? rend.url : null;
  }
  var t = { url: url, cookieUrl: url, referer: item.referer || pageUrl, ua: item.ua, key: pageUrl };
  if (audio) t.audio_url = audio;
  return t;
}

// The playlist that play by id refers to must be analysed (DRM, H.264, variants).
function waitItemReady(msg, tab) {
  var s = tabStates.get(tab.id);
  var item = s && msg.id !== undefined ? s.items.find(function (i) { return i.id === msg.id; }) : null;
  return item ? item.ready : Promise.resolve();
}

function handlePlay(msg, tab) {
  var t = playTarget(msg, tab);
  if (t.error) return Promise.resolve({ ok: false, error: t.error });
  var height = typeof msg.height === "number" ? msg.height : null;
  // cookies are taken for the video url and the audio url; duplicates (domain+path+name): the first one only.
  var cookieUrls = [t.cookieUrl];
  if (t.audio_url) cookieUrls.push(t.audio_url);
  return Promise.all(cookieUrls.map(function (u) {
    var query = { url: u };
    // a container tab or a private window keeps its cookies in its own store
    if (tab.cookieStoreId) query.storeId = tab.cookieStoreId;
    return Promise.resolve(browser.cookies.getAll(query)).then(function (list) {
      return list || [];
    }, function () {
      return null;
    });
  })).then(function (lists) {
    if (lists.some(function (l) { return l === null; })) return null;
    var seen = {};
    var cookies = [];
    lists.forEach(function (list) {
      list.forEach(function (c) {
        var key = c.domain + "\n" + c.path + "\n" + c.name;
        if (seen[key]) return;
        seen[key] = true;
        cookies.push({
          domain: c.domain, hostOnly: c.hostOnly, path: c.path, secure: c.secure,
          expirationDate: c.expirationDate, httpOnly: c.httpOnly, name: c.name, value: c.value,
        });
      });
    });
    return cookies;
  }).then(function (cookies) {
    if (cookies === null) return { ok: false, error: msgText("errCookies") };
    var out = {
      cmd: "play",
      url: t.url,
      referer: t.referer,
      ua: t.ua || navigator.userAgent,
      key: t.key,
      cookies: cookies,
    };
    if (t.audio_url) out.audio_url = t.audio_url;
    if (tab.title) out.title = tab.title;
    if (height !== null) out.max_height = height;
    return Promise.resolve(browser.runtime.sendNativeMessage(HOST_NAME, out)).then(function (reply) {
      if (reply && reply.ok) return pauseTab(tab.id).then(function () { return reply; });
      return reply || { ok: false, error: msgText("errEmptyReply") };
    }, function (e) {
      return { ok: false, error: msgText("errNoHost", [HOST_NAME, String(e && e.message ? e.message : e)]) };
    });
  });
}

function onMessage(msg, sender) {
  var tab = sender && sender.tab;
  if (!msg || typeof msg !== "object") return Promise.resolve({ ok: false, error: msgText("errBadMessage") });
  if (!tab) return Promise.resolve({ ok: false, error: msgText("errNoTab") });
  if (msg.cmd === "list") return handleList(tab, msg);
  if (msg.cmd === "media-src") {
    var frame = String(sender.url || tab.url || "").split("#")[0];
    if (Array.isArray(msg.urls)) {
      msg.urls.slice(0, MAX_PAGE_URLS).forEach(function (u) { addFromPage(tab.id, u, frame); });
    }
    return Promise.resolve({ ok: true });
  }
  if (msg.cmd === "drm-detected") {
    tabState(tab.id).drm = true;
    return Promise.resolve({ ok: true });
  }
  if (msg.cmd === "play") return waitItemReady(msg, tab).then(function () { return handlePlay(msg, tab); });
  return Promise.resolve({ ok: false, error: msgText("errUnknownCommand") });
}

browser.webRequest.onBeforeSendHeaders.addListener(onBeforeSend, ALL_URLS, ["requestHeaders"]);
browser.webRequest.onHeadersReceived.addListener(onHeaders, ALL_URLS, ["responseHeaders"]);
browser.webRequest.onBeforeRedirect.addListener(onRedirect, ALL_URLS);
// A new page load clears the tab. A redirect of the page comes here again with the same requestId:
// then the redirects seen so far are kept, so the old address reported by the page is not listed twice.
function onPageRequest(d) {
  if (d.tabId < 0) return;
  var old = tabStates.get(d.tabId);
  var redirected = pageRequests.get(d.tabId) === d.requestId;
  pageRequests.set(d.tabId, d.requestId);
  tabStates.delete(d.tabId);
  if (redirected && old) tabState(d.tabId).redirects = old.redirects;
}
browser.webRequest.onBeforeRequest.addListener(onPageRequest, { urls: ["<all_urls>"], types: ["main_frame"] });
function forgetRequest(d) { reqInfo.delete(d.requestId); }
browser.webRequest.onCompleted.addListener(forgetRequest, ALL_URLS);
browser.webRequest.onErrorOccurred.addListener(forgetRequest, ALL_URLS);
browser.tabs.onRemoved.addListener(function (tabId) {
  tabStates.delete(tabId);
  pageRequests.delete(tabId);
});
browser.runtime.onMessage.addListener(onMessage);
