(() => {
  "use strict";
  const BLOCKED_RE = /\bav0?1\b|codecs\s*=[^;]*av0?1/i;

  // A korlát a kijelző felbontása: 1080p csak FullHD-tól, efölött soha. A screen mérete a kompozitoré, a böngésző
  // nagyítása és a felületméret (--force-device-scale-factor) nem változtatja, ellentétben a devicePixelRatio-val.
  // Minden használatkor újra kiolvassuk, így felbontásváltás után a következő videó már az új értékkel indul.
  const limit = () => {
    const a = Number(screen.width) || 0;
    const b = Number(screen.height) || 0;
    return Math.max(a, b) >= 1920 && Math.min(a, b) >= 1080
      ? { w: 1920, h: 1080, name: "hd1080" }
      : { w: 1280, h: 720, name: "hd720" };
  };
  const LEVELS = ["tiny", "small", "medium", "large", "hd720", "hd1080", "hd1440", "hd2160", "hd2880", "highres"];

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
        const max = limit();
        if (BLOCKED_RE.test(ct) || (v.height && v.height > max.h) || (v.width && v.width > max.w)) {
          return Promise.resolve({ supported: false, smooth: false, powerEfficient: false });
        }
      }
      return origDec(cfg);
    };
  }

  let stored = 0;
  const storeQuality = (h) => {
    if (stored === h) {
      return;
    }
    stored = h;
    try {
      const now = Date.now();
      localStorage.setItem(
        "yt-player-quality",
        JSON.stringify({
          data: JSON.stringify({ quality: h, previousQuality: h }),
          expiration: now + 365 * 24 * 3600 * 1000,
          creation: now,
        })
      );
    } catch (_) {}
  };
  storeQuality(limit().h);

  const hookedPlayers = new WeakSet();
  let capTimer = 0;

  const capPlayer = () => {
    try {
      const max = limit();
      storeQuality(max.h);
      const p = document.getElementById("movie_player");
      if (!p) {
        return false;
      }
      if (typeof p.setPlaybackQualityRange === "function") {
        p.setPlaybackQualityRange("small", max.name);
      }
      if (typeof p.getPlaybackQuality === "function" && typeof p.setPlaybackQuality === "function") {
        if (LEVELS.indexOf(p.getPlaybackQuality()) > LEVELS.indexOf(max.name)) {
          p.setPlaybackQuality(max.name);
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
