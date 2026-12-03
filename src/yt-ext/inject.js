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

  const capPlayer = () => {
    try {
      const p = document.getElementById("movie_player");
      if (p && typeof p.setPlaybackQualityRange === "function") {
        p.setPlaybackQualityRange("small", "hd720");
      }
      if (p && typeof p.getPlaybackQuality === "function" && typeof p.setPlaybackQuality === "function") {
        const q = p.getPlaybackQuality();
        if (q === "hd1080" || q === "hd1440" || q === "hd2160" || q === "highres") {
          p.setPlaybackQuality("hd720");
        }
      }
    } catch (_) {}
  };

  window.addEventListener("yt-navigate-finish", capPlayer, true);
  window.addEventListener("DOMContentLoaded", capPlayer, true);
  setInterval(capPlayer, 3000);
})();
