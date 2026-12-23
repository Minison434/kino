// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Minison434
/* Pure kino functions: media classification, playlist parsing, DRM, YouTube links.
 * No browser access except msgText: used by the background, the content script and the tests (node). */

// Localized text from _locales.
function msgText(key, subs) {
  return browser.i18n.getMessage(key, subs);
}

var SEGMENT_EXT = [".ts", ".m4s"];
var SEGMENT_TYPES = ["video/mp2t", "video/iso.segment"];

function _urlPath(url) {
  try {
    return new URL(url).pathname.toLowerCase();
  } catch (e) {
    return String(url || "").split("?")[0].split("#")[0].toLowerCase();
  }
}

function _mime(contentType) {
  return String(contentType || "").split(";")[0].trim().toLowerCase();
}

function classify(url, contentType) {
  var path = _urlPath(url);
  var ct = _mime(contentType);
  if (SEGMENT_TYPES.indexOf(ct) >= 0) return null;
  for (var i = 0; i < SEGMENT_EXT.length; i++) {
    if (path.endsWith(SEGMENT_EXT[i])) return null;
  }
  if (path.endsWith(".m3u8") || ct.indexOf("mpegurl") >= 0) return "hls";
  if (path.endsWith(".mpd") || ct.indexOf("dash+xml") >= 0) return "dash";
  if (path.endsWith(".mp4") || path.endsWith(".webm") || ct.indexOf("video/") === 0) return "file";
  return null;
}

// HLS tag attributes: KEY=value or KEY="value" (commas inside quotes are not split).
function parseAttrs(line) {
  var attrs = {};
  var re = /([A-Z0-9-]+)=("([^"]*)"|[^,]*)/g;
  var m;
  while ((m = re.exec(line)) !== null) {
    attrs[m[1]] = m[3] !== undefined ? m[3] : m[2];
  }
  return attrs;
}

function _resolve(uri, baseUrl) {
  if (!uri) return null;
  try {
    return new URL(uri, baseUrl).href;
  } catch (e) {
    return null;
  }
}

// variants: all STREAM-INF (by height, descending), with codecs (string or null) and audio (group or null).
// renditions: EXT-X-MEDIA TYPE=AUDIO, url absolute or null (audio inside the video).
function parseMaster(text, baseUrl) {
  var lines = String(text || "").split(/\r?\n/);
  var variants = [];
  var renditions = [];
  for (var i = 0; i < lines.length; i++) {
    var line = lines[i].trim();
    if (line.indexOf("#EXT-X-MEDIA:") === 0) {
      var a = parseAttrs(line);
      if (a.TYPE !== "AUDIO" || !a["GROUP-ID"]) continue;
      renditions.push({
        group: a["GROUP-ID"],
        url: _resolve(a.URI, baseUrl),
        isDefault: a.DEFAULT === "YES",
        autoselect: a.AUTOSELECT === "YES",
      });
      continue;
    }
    if (line.indexOf("#EXT-X-STREAM-INF") !== 0) continue;
    var attrs = parseAttrs(line);
    var m = /x(\d+)$/.exec(attrs.RESOLUTION || "");
    var height = m ? parseInt(m[1], 10) : 0;
    var uri = null;
    for (var j = i + 1; j < lines.length; j++) {
      var next = lines[j].trim();
      if (next === "" || next.charAt(0) === "#") continue;
      uri = next;
      break;
    }
    var abs = _resolve(uri, baseUrl);
    if (abs === null) continue;
    var variant = {
      height: height,
      url: abs,
      codecs: attrs.CODECS || null,
      audio: attrs.AUDIO || null,
    };
    if (/^\d+(\.\d+)?$/.test(attrs["FRAME-RATE"] || "")) variant.frameRate = parseFloat(attrs["FRAME-RATE"]);
    variants.push(variant);
  }
  variants.sort(function (a, b) { return b.height - a.height; });
  return { variants: variants, renditions: renditions };
}

// Video choice: without CODECS take it as is; with CODECS only H.264 (avc1, avc3).
function isH264Variant(v) {
  return !v.codecs || /(^|,)\s*avc[13]\./i.test(v.codecs);
}

// Track of a group: DEFAULT=YES, else AUTOSELECT=YES, else the first of the group.
function pickRendition(renditions, group) {
  var cands = (renditions || []).filter(function (r) { return r.group === group; });
  if (!cands.length) return null;
  for (var i = 0; i < cands.length; i++) {
    if (cands[i].isDefault) return cands[i];
  }
  for (var k = 0; k < cands.length; k++) {
    if (cands[k].autoselect) return cands[k];
  }
  return cands[0];
}

// Height choice: up to 31 fps (no FRAME-RATE passes). variants are sorted by height, descending.
function frameOk(v) {
  return !v.frameRate || v.frameRate <= 31;
}

function pickVariant(variants, height) {
  // take the highest one not above the requested height
  for (var i = 0; i < variants.length; i++) {
    if (frameOk(variants[i]) && variants[i].height <= height) return variants[i];
  }
  // nothing fits: the lowest height available, in it the first suitable one, else the first
  var minH = Math.min.apply(null, variants.map(function (v) { return v.height; }));
  for (var k = 0; k < variants.length; k++) {
    if (variants[k].height === minH && frameOk(variants[k])) return variants[k];
  }
  for (var j = 0; j < variants.length; j++) {
    if (variants[j].height === minH) return variants[j];
  }
  return undefined;
}

function hlsHasDrm(text) {
  var lines = String(text || "").split(/\r?\n/);
  for (var i = 0; i < lines.length; i++) {
    var line = lines[i].trim();
    if (line.indexOf("#EXT-X-KEY") !== 0 && line.indexOf("#EXT-X-SESSION-KEY") !== 0) continue;
    var method = /METHOD=([A-Za-z0-9-]+)/.exec(line);
    if (method && method[1].indexOf("SAMPLE-AES") === 0) return true;
    var fmt = /KEYFORMAT="([^"]*)"/.exec(line);
    if (fmt && fmt[1] !== "identity") return true;
  }
  return false;
}

function dashHasDrm(text) {
  return /<ContentProtection[\s>\/]/i.test(String(text || ""));
}

var YT_HOSTS = ["youtube.com", "www.youtube.com", "m.youtube.com"];
var YT_EMBED_HOSTS = ["youtube.com", "www.youtube.com", "youtube-nocookie.com", "www.youtube-nocookie.com"];

function youtubeVideoUrl(pageUrl) {
  var u;
  try {
    u = new URL(pageUrl);
  } catch (e) {
    return null;
  }
  if (u.protocol !== "https:" && u.protocol !== "http:") return null;
  var host = u.hostname.toLowerCase();
  var id = null;
  var parts = u.pathname.split("/").filter(function (p) { return p.length > 0; });
  var embed = parts[0] === "embed";
  if (host === "youtu.be") {
    id = parts[0] || null;
  } else if (YT_HOSTS.indexOf(host) >= 0 && !embed) {
    if (parts[0] === "watch") {
      id = u.searchParams.get("v");
    } else if (parts[0] === "shorts" || parts[0] === "live") {
      id = parts[1] || null;
    }
  } else if (YT_EMBED_HOSTS.indexOf(host) >= 0 && embed) {
    // embedded player: /embed/ID; /embed/videoseries and /embed/live_stream are not videos
    id = parts[1] || null;
    if (id === "videoseries" || id === "live_stream") id = null;
  } else {
    return null;
  }
  if (!id || !/^[A-Za-z0-9_-]+$/.test(id)) return null;
  return "https://www.youtube.com/watch?v=" + id;
}

if (typeof module !== "undefined") {
  module.exports = {
    classify: classify,
    parseMaster: parseMaster,
    isH264Variant: isH264Variant,
    pickVariant: pickVariant,
    pickRendition: pickRendition,
    hlsHasDrm: hlsHasDrm,
    dashHasDrm: dashHasDrm,
    youtubeVideoUrl: youtubeVideoUrl,
  };
}
