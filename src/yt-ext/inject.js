(() => {
  "use strict";
  const BLOCKED_RE = /\bav0?1\b|codecs\s*=[^;]*av0?1/i;
  const MAX_W = 1280;
  const MAX_H = 720;

  if (typeof MediaSource !== "undefined" && typeof MediaSource.isTypeSupported === "function") {
    const origIsType = MediaSource.isTypeSupported.bind(MediaSource);
    MediaSource.isTypeSupported = function (type) {
      if (typeof type === "string" && BLOCKED_RE.test(type)) {
        return false;
      }
      return origIsType(type);
    };
  }

  if (typeof HTMLMediaElement !== "undefined" && HTMLMediaElement.prototype && HTMLMediaElement.prototype.canPlayType) {
    const origCanPlay = HTMLMediaElement.prototype.canPlayType;
    HTMLMediaElement.prototype.canPlayType = function (type) {
      if (typeof type === "string" && BLOCKED_RE.test(type)) {
        return "";
      }
      return origCanPlay.call(this, type);
    };
  }

  if (navigator.mediaCapabilities && typeof navigator.mediaCapabilities.decodingInfo === "function") {
    const origDec = navigator.mediaCapabilities.decodingInfo.bind(navigator.mediaCapabilities);
    navigator.mediaCapabilities.decodingInfo = function (cfg) {
      const v = cfg && cfg.video;
      if (v) {
        const ct = typeof v.contentType === "string" ? v.contentType : "";
        if (BLOCKED_RE.test(ct) || (v.height && v.height > MAX_H) || (v.width && v.width > MAX_W)) {
          return Promise.resolve({ supported: false, smooth: false, powerEfficient: false });
        }
      }
      return origDec(cfg);
    };
  }

  try {
    const now = Date.now();
    localStorage.setItem(
      "yt-player-quality",
      JSON.stringify({
        data: JSON.stringify({ quality: 720, previousQuality: 720 }),
        expiration: now + 365 * 24 * 3600 * 1000,
        creation: now,
      })
    );
  } catch (_) {}

  const hookedPlayers = new WeakSet();
  let capTimer = 0;

  const capPlayer = () => {
    try {
      const p = document.getElementById("movie_player");
      if (!p) {
        return false;
      }
      if (typeof p.setPlaybackQualityRange === "function") {
        p.setPlaybackQualityRange("small", "hd720");
      }
      if (typeof p.getPlaybackQuality === "function" && typeof p.setPlaybackQuality === "function") {
        const q = p.getPlaybackQuality();
        if (q === "hd1080" || q === "hd1440" || q === "hd2160" || q === "highres") {
          p.setPlaybackQuality("hd720");
        }
      }
      if (!hookedPlayers.has(p) && typeof p.addEventListener === "function") {
        hookedPlayers.add(p);
        p.addEventListener("onStateChange", (st) => {
          // -1: unstarted, 1: playing, 3: buffering, 5: cued
          if (st === -1 || st === 1 || st === 3 || st === 5) {
            capPlayer();
          }
        });
      }
      return true;
    } catch (_) {
      return false;
    }
  };

  let observer = null;
  const watchForPlayer = () => {
    if (capPlayer()) {
      if (observer) {
        observer.disconnect();
        observer = null;
      }
      return;
    }
    if (observer || typeof MutationObserver === "undefined") {
      return;
    }
    const root = document.documentElement || document.body;
    if (!root) {
      return;
    }
    observer = new MutationObserver(() => {
      if (capPlayer() && observer) {
        observer.disconnect();
        observer = null;
      }
    });
    observer.observe(root, { childList: true, subtree: true });
  };

  const scheduleCap = () => {
    watchForPlayer();
    if (capTimer) {
      clearTimeout(capTimer);
    }
    capTimer = setTimeout(() => {
      capTimer = 0;
      watchForPlayer();
    }, 1000);
  };

  window.addEventListener("yt-navigate-finish", scheduleCap, true);
  window.addEventListener("yt-page-data-updated", scheduleCap, true);
  window.addEventListener("yt-player-updated", scheduleCap, true);
  window.addEventListener("DOMContentLoaded", scheduleCap, true);
  scheduleCap();
})();
