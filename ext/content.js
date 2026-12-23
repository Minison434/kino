// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Minison434
/* kino content script (all frames): DRM signal, pause on command from the background.
 * In the top frame: a floating "To player" button and a choice panel (shadow DOM, textContent only). */
(function () {
  var PAUSE_WINDOW_MS = 10000;
  var POLL_MS = 2000;
  var HEIGHTS = [360, 480, 720];
  var FOLLOW_MS = 500;  // while the list is still searching, ask again at this interval
  var pauseUntil = 0;

  function send(msg) {
    try {
      return Promise.resolve(browser.runtime.sendMessage(msg)).catch(function (e) {
        return { ok: false, error: String(e && e.message ? e.message : e) };
      });
    } catch (e) {
      return Promise.resolve({ ok: false, error: String(e) });
    }
  }

  function pauseAll() {
    var els = document.querySelectorAll("video,audio");
    for (var i = 0; i < els.length; i++) {
      try { els[i].pause(); } catch (e) { /* ignore */ }
    }
  }

  document.addEventListener("encrypted", function () {
    send({ cmd: "drm-detected" });
  }, true);

  // After the command the pause is held for 10 s: if the page's player restarts by itself, pause again.
  document.addEventListener("play", function (e) {
    if (Date.now() < pauseUntil && e.target && typeof e.target.pause === "function") {
      try { e.target.pause(); } catch (err) { /* ignore */ }
    }
  }, true);

  // A video served from the cache, or requested before the extension started, is not seen by webRequest:
  // tell the background which http(s) address each <video> plays (every frame).
  function mediaUrls(v) {
    var list = [];
    if (v.currentSrc) {
      list.push(v.currentSrc);
    } else if (typeof v.querySelectorAll === "function") {
      var sources = v.querySelectorAll("source");
      for (var i = 0; i < sources.length; i++) list.push(sources[i].src);
    }
    return list.filter(function (u) { return /^https?:\/\//i.test(u || ""); });
  }

  function reportMedia(v) {
    if (!v || String(v.tagName).toUpperCase() !== "VIDEO") return;
    var urls = mediaUrls(v);
    if (urls.length) send({ cmd: "media-src", urls: urls });
  }

  document.addEventListener("loadedmetadata", function (e) { reportMedia(e.target); }, true);
  document.addEventListener("playing", function (e) { reportMedia(e.target); }, true);
  var present = document.querySelectorAll("video");
  for (var n = 0; n < present.length; n++) reportMedia(present[n]);

  browser.runtime.onMessage.addListener(function (msg) {
    if (msg && msg.cmd === "pause") {
      pauseUntil = Date.now() + PAUSE_WINDOW_MS;
      pauseAll();
    }
    return undefined;
  });

  if (window.top !== window || !document.body) return;
  initPanel();

  // Every listener on the button and the panel goes through here: only the person at the device
  // can use them, events made by a page script (isTrusted false) are ignored.
  function onUser(el, type, fn) {
    el.addEventListener(type, function (e) {
      if (!e.isTrusted) return;
      fn(e);
    });
  }

  function initPanel() {
    var host = document.createElement("div");
    host.setAttribute("data-kino", "1");
    var root = host.attachShadow({ mode: "closed" });

    var style = document.createElement("style");
    style.textContent = [
      ".fab{position:fixed;right:16px;bottom:16px;min-width:64px;min-height:64px;padding:0 20px;",
      "border:none;border-radius:32px;background:#1e88e5;color:#fff;font:600 20px sans-serif;",
      "box-shadow:0 4px 16px rgba(0,0,0,.4);z-index:2147483647;display:none;}",
      ".fab.pressed,.fab:active{background:#1565c0;}",
      ".panel{position:fixed;left:16px;right:16px;bottom:96px;max-height:60vh;overflow:auto;",
      "background:#fff;color:#111;border-radius:16px;padding:12px;box-shadow:0 4px 24px rgba(0,0,0,.4);",
      "z-index:2147483647;display:none;font:18px sans-serif;}",
      ".row{padding:10px 0;border-bottom:1px solid #ddd;}",
      ".label{word-break:break-all;margin-bottom:8px;}",
      ".q{min-width:96px;min-height:56px;margin:4px 8px 4px 0;font:600 18px sans-serif;border:none;",
      "border-radius:12px;background:#1e88e5;color:#fff;}",
      ".q:disabled{background:#9e9e9e;}",
      ".note{color:#555;margin:8px 0;}",
      ".status{margin-top:8px;color:#0d47a1;word-break:break-all;}",
      ".act{min-height:56px;font:600 18px sans-serif;border:none;border-radius:12px;background:#43a047;",
      "color:#fff;padding:0 16px;margin-top:6px;}",
    ].join("");
    root.appendChild(style);

    var fab = document.createElement("button");
    fab.className = "fab";
    fab.textContent = msgText("toPlayer");
    root.appendChild(fab);

    var panel = document.createElement("div");
    panel.className = "panel";
    root.appendChild(panel);

    var last = { youtube: false, items: [], drm: false, embeds: [], pending: false };
    var hasVideo = false;
    // What the panel shows in this follow chain: redraw only when the list changes.
    var renderedKey = null;
    // Counter: grows on open, close and on pressing play. A stale reply does nothing.
    var seq = 0;

    // YouTube in embedded frames: src and data-src (lazy players). Canonical watch links only.
    function collectEmbeds() {
      var out = [];
      try {
        var frames = document.querySelectorAll("iframe");
        for (var i = 0; i < frames.length; i++) {
          var f = frames[i];
          if (!f || typeof f.getAttribute !== "function") continue;
          ["src", "data-src"].forEach(function (attr) {
            var v = f.getAttribute(attr);
            if (!v) return;
            var abs;
            try {
              abs = new URL(v, location.href).href;
            } catch (e) {
              return;
            }
            var w = youtubeVideoUrl(abs);
            if (w && out.indexOf(w) < 0) out.push(w);
          });
        }
      } catch (e) {
        return [];
      }
      return out;
    }

    function refresh() {
      hasVideo = !!document.querySelector("video");
      var yt = youtubeVideoUrl(location.href) !== null;
      return send({ cmd: "list", embeds: collectEmbeds() }).then(function (list) {
        if (list && Array.isArray(list.items)) {
          last = {
            youtube: !!list.youtube,
            items: list.items,
            drm: !!list.drm,
            embeds: Array.isArray(list.embeds) ? list.embeds : [],
            pending: !!list.pending,
          };
        }
        var visible = last.items.length > 0 || hasVideo || yt || last.youtube || last.embeds.length > 0;
        fab.style.display = visible ? "block" : "none";
      });
    }

    function button(text, onClick, disabled) {
      var b = document.createElement("button");
      b.className = "q";
      b.textContent = text;
      b.disabled = !!disabled;
      onUser(b, "click", onClick);
      return b;
    }

    function note(parent, text) {
      var n = document.createElement("div");
      n.className = "note";
      n.textContent = text;
      parent.appendChild(n);
    }

    function setStatus(text) {
      var s = root.querySelector(".status");
      if (!s) {
        s = document.createElement("div");
        s.className = "status";
        panel.appendChild(s);
      }
      s.textContent = text;
    }

    function play(msg) {
      seq++;
      setStatus(msgText("sending"));
      send(msg).then(function (r) {
        if (r && r.ok) setStatus(msgText("sent"));
        else setStatus(msgText("errPrefix", [String((r && r.error) || msgText("errNoReply"))]));
      });
    }

    // HLS with a frame rate above 31: buttons only for heights that give a different variant.
    function itemHeights(variants) {
      var vs = variants || [];
      if (!vs.some(function (v) { return v.frameRate > 31; })) return HEIGHTS;
      var out = [];
      var prev = null;
      HEIGHTS.forEach(function (h) {
        var has = vs.some(function (v) { return frameOk(v) && v.height <= h; });
        if (!has) return;
        var pick = pickVariant(vs, h);
        var key = pick ? pick.url : null;
        if (key === prev) return;
        prev = key;
        out.push(h);
      });
      return out.length ? out : [360];
    }

    function heightButtons(row, base, disabled, heights) {
      (heights || HEIGHTS).forEach(function (h) {
        row.appendChild(button(h + "p", function () {
          play(Object.assign({ cmd: "play", height: h }, base));
        }, disabled));
      });
    }

    function render() {
      panel.textContent = "";
      var list = last;
      (list.embeds || []).forEach(function (url) {
        var erow = document.createElement("div");
        erow.className = "row";
        var el = document.createElement("div");
        el.className = "label";
        el.textContent = msgText("ytInFrame", [url]);
        erow.appendChild(el);
        heightButtons(erow, { embed: url }, false);
        panel.appendChild(erow);
      });
      if (list.youtube) {
        var yrow = document.createElement("div");
        yrow.className = "row";
        var yl = document.createElement("div");
        yl.className = "label";
        yl.textContent = msgText("ytFromPage");
        yrow.appendChild(yl);
        heightButtons(yrow, { youtube: true }, false);
        panel.appendChild(yrow);
      }
      list.items.forEach(function (item) {
        var row = document.createElement("div");
        row.className = "row";
        var label = document.createElement("div");
        label.className = "label";
        label.textContent = item.label;
        row.appendChild(label);
        var drm = !!(item.drm || list.drm);
        var noH = !!item.no_h264;
        if (drm) note(row, msgText("errDrm"));
        if (noH) note(row, msgText("errNoH264"));
        // A single file or a playlist without variants has nothing to choose a height from.
        if (item.type === "file" || (item.type === "hls" && !(item.variants || []).length)) {
          row.appendChild(button(msgText("playFile"), function () {
            play({ cmd: "play", id: item.id });
          }, drm || noH));
        } else {
          heightButtons(row, { id: item.id }, drm || noH, itemHeights(item.variants));
        }
        panel.appendChild(row);
      });
      if (!list.youtube && list.items.length === 0 && (list.embeds || []).length === 0) {
        var prow = document.createElement("div");
        prow.className = "row";
        if (list.drm) {
          note(prow, msgText("errDrm"));
        } else if (hasVideo) {
          note(prow, msgText("startVideoFirst"));
          var pb = document.createElement("button");
          pb.className = "act";
          pb.textContent = msgText("openViaYtdlp");
          onUser(pb, "click", function () { play({ cmd: "play", page: true }); });
          prow.appendChild(pb);
        } else {
          note(prow, list.pending ? msgText("searching") : msgText("videoNotFound"));
        }
        panel.appendChild(prow);
      }
      setStatus("");
    }

    function setPressed(on) {
      fab.className = on ? "fab pressed" : "fab";
    }

    // The list is shown while it is still searching (pending), with the same open counter.
    function follow(my) {
      refresh().then(function () {
        if (my !== seq || panel.style.display !== "block") return;
        var key = JSON.stringify([last, hasVideo]);
        if (key !== renderedKey) {
          renderedKey = key;
          render();
        }
        if (last.pending) setTimeout(function () { follow(my); }, FOLLOW_MS);
      });
    }

    function openPanel() {
      var my = ++seq;
      renderedKey = null;
      panel.textContent = "";
      note(panel, msgText("searching"));
      panel.style.display = "block";
      follow(my);
    }

    onUser(fab, "pointerdown", function () { setPressed(true); });
    onUser(fab, "pointerup", function () { setPressed(false); });
    onUser(fab, "pointercancel", function () { setPressed(false); });
    onUser(fab, "click", function () {
      setPressed(false);
      if (panel.style.display === "block") {
        seq++;
        panel.style.display = "none";
        return;
      }
      openPanel();
    });

    document.body.appendChild(host);
    refresh();
    setInterval(refresh, POLL_MS);
  }
})();
