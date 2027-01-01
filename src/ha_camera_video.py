#!/usr/bin/env python3
"""Pi5 Touch Home – kamerák valódi videólejátszója és összeomlás-védelme (GStreamer, lusta betöltés).

A GStreamer csak az első lejátszáskor (vagy állókép-kinyeréskor) töltődik be; induláskor semmit nem
importál és semmit nem foglal. Ha a `gstreamer1.0-gtk4` (`gtk4paintablesink`) hiányzik, vagy a
videó egy korábbi összeomlás miatt a következő frissítésig ki van kapcsolva, a felület hiba nélkül
a frissülő állóképnél marad.

Kiemelt szabályok:
- A GTK-nak soha nem jut YUV vagy dmabuf puffer: a dekóder után sima memóriás BGRA készül, már
  a megjelenítési méretre kicsinyítve, legfeljebb `VIDEO_MAX_FPS` (15) kocka/mp sebességgel.
- Méretváltáskor (rács ↔ nagy ablak ↔ teljes képernyő) a folyam nem indul újra, csak a kimeneti
  capsfilter mérete változik.
- Leállítás mindig egyetlen helyen (`CameraVideoController._stop_session`) és a főszálon történik:
  előbb az utolsó kocka mentése és a paintable leválasztása (`before_stop`), utána a csővezeték
  lezárása (`NULL`).
- Egyszerre legfeljebb EGY videó megy; hang nincs (`select-stream` csak videósávot enged be).
- A videó címe (kulcsot tartalmazhat) és a kamera neve/azonosítója soha nem kerül naplóba vagy lemezre.
"""
import glob
import json
import os
import threading
import time

import event_log
import ha_camera_feed as feed
import ha_cameras as cams

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None

# GStreamer csak lustán töltődik be az első lejátszáskor
_gst_lock = threading.Lock()
_gst_state = None                # None = még nem próbáltuk, False = nem elérhető, (Gst, GLib) = kész
_last_err_log = {}
LOG_THROTTLE_S = 60.0
HLS_RETRY_DELAY_S = 2.0

_LIB_GLOBS = (
    "/usr/lib/*/gstreamer-1.0/libgstgtk4.so",
    "/usr/lib/*/libgstreamer-1.0.so.*",
)


# ------------------------------------------------------------------ összeomlás-védelem (GTK nélkül)
def _cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "pi5-touch-home")


def active_marker_path():
    return os.environ.get("PTH_CAM_VIDEO_ACTIVE_FILE") or os.path.join(_cache_dir(), "camera-video-active")


def disabled_marker_path():
    return os.environ.get("PTH_CAM_VIDEO_DISABLED_FILE") or os.path.join(_cache_dir(), "camera-video-disabled.json")


def _guard_enabled():
    if os.environ.get("PTH_TEST"):
        return bool(os.environ.get("PTH_CAM_VIDEO_ACTIVE_FILE") or os.environ.get("PTH_CAM_VIDEO_DISABLED_FILE"))
    return True


def video_version_tag():
    """A telepített változat és a GStreamer azonosítója; változásakor a videó új esélyt kap."""
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")
    try:
        with open(here, encoding="utf-8") as f:
            ver = f.read().strip()
    except OSError:
        ver = ""
    out = [ver]
    for pat in _LIB_GLOBS:
        out += sorted(os.path.basename(p) for p in glob.glob(pat))
    return "|".join(out)


def _atomic_write(path, text):
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def _safe_unlink(path):
    try:
        os.unlink(path)
        return True
    except OSError:
        return False


def mark_video_active():
    """Jelzi, hogy élő kameravideó indult; szabályos leálláskor eltűnik."""
    if not _guard_enabled():
        return False
    return _atomic_write(active_marker_path(), f"{os.getpid()}\n")


def clear_video_active():
    """Szabályos leálláskor törli az aktív videó jelzőjét."""
    if not _guard_enabled():
        return False
    return _safe_unlink(active_marker_path())


def check_crash_on_startup(err_log_path=None):
    """Induláskori ellenőrzés: ha az előző folyamat videó közben omlott össze, kikapcsolja a videót
    a következő frissítésig és egyetlen sort ír a naplóba. Igaz, ha összeomlást talált."""
    if not _guard_enabled():
        return False
    marker = active_marker_path()
    if not os.path.exists(marker):
        return False
    try:
        with open(marker, encoding="utf-8") as f:
            prev_pid = f.read().strip()
    except OSError:
        prev_pid = ""
    if prev_pid == str(os.getpid()):
        return False
    _safe_unlink(marker)
    rec = json.dumps({"version": video_version_tag(), "reason": "crash_recovery"})
    _atomic_write(disabled_marker_path(), rec + "\n")
    event_log.log_event("ha", "camera_video_disabled", "ha_camera_video", ok=False, reason="crash_recovery")
    err_path = err_log_path or os.environ.get("PTH_ERROR_LOG") or os.path.join(_cache_dir(), "errors.log")
    try:
        os.makedirs(os.path.dirname(err_path), mode=0o700, exist_ok=True)
        with open(err_path, "a", encoding="utf-8") as f:
            f.write(
                f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} (pid {os.getpid()})\n"
                "kameravideó kikapcsolva a következő frissítésig (összeomlás után, frissülő kép aktív)\n"
            )
    except OSError:
        pass
    return True


def is_disabled_after_crash():
    """Igaz, ha a videó összeomlás miatt a következő frissítésig ki van kapcsolva."""
    if not _guard_enabled():
        return False
    path = disabled_marker_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(data, dict):
        return False
    if data.get("version") == video_version_tag():
        return True
    # Frissítés történt: a videó újra engedélyezett
    _safe_unlink(path)
    return False


# ------------------------------------------------------------------ GStreamer segédek
def _ensure_gst(require_gtk4=True):
    """Lusta GStreamer betöltés. Visszaad: (Gst, GLib) vagy None."""
    global _gst_state
    with _gst_lock:
        if _gst_state is None:
            try:
                import gi
                gi.require_version("Gst", "1.0")
                from gi.repository import GLib, Gst
                Gst.init(None)
                _gst_state = (Gst, GLib)
            except Exception:
                _gst_state = False
        if not _gst_state:
            return None
        Gst, GLib = _gst_state
        if require_gtk4 and Gst.ElementFactory.find("gtk4paintablesink") is None:
            return None
        return Gst, GLib


def is_available():
    """Igaz, ha a GStreamer + gtk4paintablesink betölthető és nincs összeomlás miatt letiltva."""
    if is_disabled_after_crash():
        return False
    return _ensure_gst(require_gtk4=True) is not None


def _log_err(code):
    """Korlátozott, titokmentes hibanaplózás (cím, kulcs, kameranév soha)."""
    safe = cams.sanitize_gst_err(code)
    now = time.monotonic()
    with _gst_lock:
        last = _last_err_log.get(safe, -LOG_THROTTLE_S)
        if now - last < LOG_THROTTLE_S:
            return
        _last_err_log[safe] = now
    event_log.log_event("ha", "camera_video_err", "ha_camera_video", ok=False, err=safe)


def _scale_rgba_frame(width, height, raw_rgba, max_w, max_h, mode="cover"):
    """Kinyert 1 RGBA videókocka azonnali kicsinyítése a csempe méretére (lemezre semmi nem kerül)."""
    if not raw_rgba or width <= 0 or height <= 0:
        return None
    aspect = cams.clamp_aspect(width, height)
    if Image is None:
        return None
    expected = width * height * 4
    if len(raw_rgba) < expected:
        return None
    im = None
    try:
        im = Image.frombytes("RGBA", (width, height), raw_rgba[:expected])
        tw, th = cams.target_decode_size(width, height, max_w, max_h, mode=mode)
        if (tw, th) != (width, height):
            scaled = im.resize((tw, th), Image.Resampling.BILINEAR)
            im.close()
            im = scaled
        rgba_out = im.tobytes()
        fw, fh = im.width, im.height
    except Exception:
        return None
    finally:
        if im is not None:
            try:
                im.close()
            except Exception:
                pass
    return feed.Frame(fw, fh, rgba_out, aspect, time.time(), time.monotonic(), int(time.monotonic() * 1000) & 0x7FFFFFFF)


def _safe_disconnect(obj, handler_id):
    if obj is not None and handler_id:
        try:
            obj.disconnect(handler_id)
        except Exception:
            pass


def _safe_remove_probe(pad, probe_id):
    if pad is not None and probe_id:
        try:
            pad.remove_probe(probe_id)
        except Exception:
            pass


def _disable_hw_decoders(Gst):
    """Ideiglenesen elrejti a hardveres videódekódereket a szoftveres tartalékhoz (HW nélküli gépen üres)."""
    saved = []
    try:
        reg = Gst.Registry.get()
        for fac in reg.get_feature_list(Gst.ElementFactory):
            klass = fac.get_metadata("klass") or ""
            if "Decoder" in klass and "Video" in klass and cams.is_hw_decoder(fac.get_name(), klass):
                rank = fac.get_rank()
                if rank > Gst.Rank.NONE:
                    saved.append((fac, rank))
                    fac.set_rank(Gst.Rank.NONE)
    except Exception:
        pass
    return saved


def _restore_hw_decoders(saved):
    """Visszaállítja az ideiglenesen elrejtett hardveres dekóderek rangját."""
    for fac, rank in saved:
        try:
            fac.set_rank(rank)
        except Exception:
            pass
    if isinstance(saved, list):
        saved.clear()


def _teardown_pipeline(Gst, pipe, bus, watch_id, sigs, probes=()):
    """Egy GStreamer csővezeték teljes, tiszta leállítása és erőforrás-felszabadítása (főszálon)."""
    for pad, pid in probes:
        _safe_remove_probe(pad, pid)
    if isinstance(probes, list):
        probes.clear()
    for obj, hid in sigs:
        _safe_disconnect(obj, hid)
    sigs.clear()
    if bus is not None and watch_id:
        try:
            bus.remove_signal_watch()
        except Exception:
            pass
    if pipe is not None:
        try:
            pipe.set_state(Gst.State.NULL)
            pipe.get_state(Gst.SECOND // 2)
        except Exception:
            pass


class VideoSession:
    """Egyetlen élő videó-munkamenet (`gtk4paintablesink`, kizárólag sima memóriás BGRA-val)."""

    def __init__(self, eid, kind, callbacks, dispatch=None,
                 max_w=1280, max_h=720, scale_mode="contain",
                 max_fps=cams.VIDEO_MAX_FPS, timeout_s=cams.VIDEO_TIMEOUT_S,
                 allow_hw=True):
        self.eid = eid
        self.kind = kind              # "hls" | "mjpeg" | "uri"
        self.allow_hw = bool(allow_hw)
        self._cb = callbacks          # dict: on_first_frame, on_live, on_fallback
        self._dispatch = dispatch
        self._main_tid = threading.get_ident()
        self._req_w = max(2, int(max_w or 1280))
        self._req_h = max(2, int(max_h or 720))
        self._scale_mode = scale_mode or "contain"
        self.max_fps = max(1, int(max_fps or cams.VIDEO_MAX_FPS))
        self._min_ns = int(1e9 / self.max_fps)
        self._min_s = 1.0 / float(self.max_fps)
        self.timeout_s = float(timeout_s)
        self.paintable = None
        self.pipe = None
        self.bus = None
        self.sink = None
        self._cf = None
        self._watch_id = 0
        self._sigs = []
        self._probes = []
        self._saved_hw_ranks = []
        self._timeout_src = 0
        self._watchdog_src = 0
        self._stopped = False
        self._failing = False
        self._started_mono = time.monotonic()
        self._first_frame_s = None
        self._last_frame_mono = None
        self._last_frame_wall = None
        self._frame_count = 0
        self._dropped_frames = 0
        self._rate_dropped = 0
        self._next_pts = None
        self._last_pass_mono = 0.0
        self._decoder = ""
        self._used_hw = False
        self._unsupported_codec = False
        self._src_w = 0
        self._src_h = 0
        self._out_w = 0
        self._out_h = 0
        self._width = 0
        self._height = 0
        self._gst = None
        self._glib = None
        self._active_mode = "bgra_sysmem"

    def _run_on_main(self, fn):
        if threading.get_ident() == self._main_tid:
            fn()
        elif self._dispatch is not None:
            self._dispatch(fn)
        elif self._glib is not None:
            self._glib.idle_add(lambda: (fn(), False)[1])

    def stats(self):
        """Titokmentes mérőszámok (kép és URL nélkül)."""
        dt = max(0.01, (time.monotonic() - self._started_mono) - (self._first_frame_s or 0.0))
        fps = (self._frame_count - 1) / dt if self._frame_count > 1 else 0.0
        return {
            "kind": self.kind,
            "mode": self._active_mode,
            "decoder": self._decoder,
            "src_width": self._src_w,
            "src_height": self._src_h,
            "width": self._width or self._src_w,
            "height": self._height or self._src_h,
            "out_width": self._out_w,
            "out_height": self._out_h,
            "first_frame_s": self._first_frame_s,
            "frames": self._frame_count,
            "fps": round(fps, 1),
            "dropped": self._dropped_frames,
            "rate_dropped": self._rate_dropped,
            "live_fresh": self.is_live_fresh(),
        }

    def is_live_fresh(self):
        if self._stopped or self._last_frame_mono is None:
            return False
        return (time.monotonic() - self._last_frame_mono) < cams.VIDEO_LAG_SKIP_S

    def last_frame_wall(self):
        return self._last_frame_wall

    def used_hw(self):
        return self._used_hw

    def had_frame(self):
        return self._first_frame_s is not None

    def set_output_size(self, max_w, max_h, scale_mode=None):
        """Kimeneti méret váltása a folyam újraindítása nélkül (főszálon)."""
        if self._stopped:
            return
        nw = max(2, int(max_w or self._req_w))
        nh = max(2, int(max_h or self._req_h))
        nm = scale_mode or self._scale_mode
        if (nw, nh, nm) == (self._req_w, self._req_h, self._scale_mode):
            return
        self._req_w, self._req_h, self._scale_mode = nw, nh, nm
        self._apply_output_caps()

    def _apply_output_caps(self):
        if self._stopped or self._cf is None or self._gst is None:
            return
        if self._src_w <= 0 or self._src_h <= 0:
            return
        tw, th = cams.video_target_size(self._src_w, self._src_h, self._req_w, self._req_h, mode=self._scale_mode)
        if (tw, th) == (self._out_w, self._out_h):
            return
        self._out_w, self._out_h = tw, th
        self._cf.set_property("caps", self._gst.Caps.from_string(cams.video_caps_string(tw, th)))

    def _build_convert_chain(self, Gst, pipe, gtksink, leaky=False):
        """Sima memóriás BGRA átalakító és kicsinyítő lánc (soha nem enged át YUV-t vagy dmabuf-ot)."""
        q = Gst.ElementFactory.make("queue", "q")
        cf = Gst.ElementFactory.make("capsfilter", "cf")
        if q is None or cf is None:
            return None, None
        q.set_property("max-size-buffers", 2 if leaky else 3)
        if leaky:
            q.set_property("leaky", 2)
        cf.set_property("caps", Gst.Caps.from_string(cams.video_caps_string()))

        vcs = Gst.ElementFactory.make("videoconvertscale", "vcs")
        if vcs is not None:
            for prop, val in (("n-threads", 2), ("method", 0), ("dither", 0), ("chroma-mode", 3)):
                if vcs.find_property(prop) is not None:
                    vcs.set_property(prop, val)
            chain = [q, vcs, cf, gtksink]
        else:
            vc = Gst.ElementFactory.make("videoconvert", "vc")
            vs = Gst.ElementFactory.make("videoscale", "vs")
            if vc is None or vs is None:
                return None, None
            for prop, val in (("n-threads", 2), ("dither", 0), ("chroma-mode", 3)):
                if vc.find_property(prop) is not None:
                    vc.set_property(prop, val)
            for prop, val in (("n-threads", 2), ("method", 0)):
                if vs.find_property(prop) is not None:
                    vs.set_property(prop, val)
            chain = [q, vc, vs, cf, gtksink]

        for el in chain:
            pipe.add(el)
        for a, b in zip(chain, chain[1:], strict=False):
            if not a.link(b):
                return None, None
        self._cf = cf
        return q, cf

    def start(self, uri, token="", headers=None):
        """Elindítja a GStreamer csővezetéket a már feloldott címre (főszálon)."""
        if self._stopped:
            return False
        if is_disabled_after_crash():
            self._fail("disabled_after_crash")
            return False
        mod = _ensure_gst(require_gtk4=True)
        if mod is None:
            self._fail("no_gtk4")
            return False
        Gst, GLib = self._gst, self._glib = mod
        if self._dispatch is None:
            self._dispatch = lambda fn: GLib.idle_add(lambda: (fn(), False)[1])

        try:
            if not self.allow_hw:
                self._saved_hw_ranks = _disable_hw_decoders(Gst)
            pipe = Gst.Pipeline.new(f"cam-{id(self) & 0xFFFF:x}")
            gtksink = Gst.ElementFactory.make("gtk4paintablesink", "gtk")
            if pipe is None or gtksink is None:
                self._fail("gst_elements")
                return False

            use_uri = self.kind in ("hls", "uri")
            gtksink.set_property("sync", use_uri)
            gtksink.set_property("qos", True)
            if gtksink.find_property("max-lateness") is not None:
                gtksink.set_property("max-lateness", 40 * Gst.MSECOND)

            q, _cf = self._build_convert_chain(Gst, pipe, gtksink, leaky=not use_uri)
            if q is None:
                self._fail("gst_elements")
                return False

            self.pipe = pipe
            self.sink = gtksink
            self.paintable = gtksink.get_property("paintable")

            # Képszám-korlát (legfeljebb max_fps) + forrásméret-érzékelés a skálázás ELŐTT
            q_src = q.get_static_pad("src")
            if q_src is not None:
                pid = q_src.add_probe(Gst.PadProbeType.BUFFER, self._on_rate_probe)
                self._probes.append((q_src, pid))
            q_sink = q.get_static_pad("sink")
            if q_sink is not None:
                pid_c = q_sink.add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, self._on_caps_event_probe)
                self._probes.append((q_sink, pid_c))

            if use_uri:
                ud = Gst.ElementFactory.make("uridecodebin3", "ud")
                if ud is None:
                    self._fail("gst_elements")
                    return False
                ud.set_property("uri", uri)
                # Sima video/x-raw: soha nem kényszerít dmabuf/GLMemory-t a dekóder kimenetén
                ud.set_property("caps", Gst.Caps.from_string("video/x-raw"))
                pipe.add(ud)
                self._sigs.append((ud, ud.connect("pad-added", lambda _u, pad: self._on_pad_added(pad, q))))
                self._sigs.append((ud, ud.connect("select-stream", self._on_select_stream)))
                extra = dict(headers or {})
                if extra:
                    self._sigs.append((ud, ud.connect("source-setup", lambda _u, src: self._on_source_setup(src, extra))))
            else:
                src = Gst.ElementFactory.make("souphttpsrc", "src")
                md = Gst.ElementFactory.make("multipartdemux", "md")
                jd = Gst.ElementFactory.make("jpegdec", "jd")
                if not all((src, md, jd)):
                    self._fail("gst_elements")
                    return False
                src.set_property("location", uri)
                extra = dict(headers or {})
                if token:
                    extra["Authorization"] = f"Bearer {token}"
                self._on_source_setup(src, extra)
                self._decoder = "jpegdec"
                pipe.add(src)
                pipe.add(md)
                pipe.add(jd)
                src.link(md)
                jd.link(q)
                self._sigs.append((md, md.connect("pad-added", lambda _d, pad: self._on_pad_added(pad, jd))))

            self._sigs.append((self.paintable, self.paintable.connect("invalidate-contents", self._on_frame)))
            self._sigs.append((pipe, pipe.connect("deep-element-added", self._on_deep_element)))

            bus = pipe.get_bus()
            self.bus = bus
            bus.add_signal_watch()
            self._watch_id = bus.connect("message", self._on_bus_message)
            self._sigs.append((bus, self._watch_id))

            self._timeout_src = GLib.timeout_add(int(self.timeout_s * 1000), self._on_startup_timeout)
            self._watchdog_src = GLib.timeout_add(1000, self._on_watchdog)
            mark_video_active()
            pipe.set_state(Gst.State.PLAYING)
            return True
        except Exception as e:
            _log_err(type(e).__name__)
            self._fail("gst_start_err")
            return False

    def _on_source_setup(self, src, headers):
        fac = src.get_factory()
        if fac is None or fac.get_name() != "souphttpsrc":
            return
        Gst = self._gst
        src.set_property("is-live", True)
        src.set_property("do-timestamp", True)
        src.set_property("timeout", int(max(3, self.timeout_s)))
        if headers:
            st = Gst.Structure.new_empty("headers")
            for k, v in headers.items():
                st.set_value(k, v)
            src.set_property("extra-headers", st)

    def _on_select_stream(self, _ud, _collection, stream):
        # Hang nincs: csak támogatott videósáv (H.265 / H.264 / MJPEG) dekódolódjon
        Gst = self._gst
        if stream.get_stream_type() != Gst.StreamType.VIDEO:
            return False
        caps = stream.get_caps()
        mime = caps.get_structure(0).get_name() if (caps is not None and caps.get_size() > 0) else ""
        if mime and not cams.is_supported_video_mime(mime):
            self._unsupported_codec = True
            self._run_on_main(lambda: self._fail("unsupported_codec"))
            return False
        return True

    def _on_deep_element(self, _bin, _sub, el):
        fac = el.get_factory()
        if fac is None:
            return
        name = fac.get_name()
        if "dec" in name and name not in ("decodebin3", "uridecodebin3", "decodebin", "uridecodebin"):
            klass = fac.get_metadata("klass") or ""
            if "Video" in klass or "Image" in klass or not klass:
                self._decoder = name
            if cams.is_hw_decoder(name, klass):
                self._used_hw = True
            if el.find_property("qos") is not None:
                el.set_property("qos", True)
            if name in ("avdec_h264", "avdec_h265"):
                threads = max(1, min(4, os.cpu_count() or 2))
                if el.find_property("max-threads") is not None:
                    el.set_property("max-threads", threads)
                if el.find_property("output-corrupt") is not None:
                    el.set_property("output-corrupt", False)

    def _on_caps_event_probe(self, _pad, info):
        Gst = self._gst
        if self._stopped or Gst is None:
            return Gst.PadProbeReturn.OK if Gst is not None else 1
        ev = info.get_event()
        if ev is not None and ev.type == Gst.EventType.CAPS:
            caps = ev.parse_caps()
            if caps is not None and caps.get_size() > 0:
                st = caps.get_structure(0)
                ok_w, w = st.get_int("width")
                ok_h, h = st.get_int("height")
                if ok_w and ok_h and w > 0 and h > 0:
                    if (int(w), int(h)) != (self._src_w, self._src_h):
                        self._run_on_main(lambda sw=int(w), sh=int(h): self._on_source_size(sw, sh))
        return Gst.PadProbeReturn.OK

    def _on_source_size(self, w, h):
        if self._stopped:
            return
        self._src_w, self._src_h = w, h
        self._apply_output_caps()

    def _on_rate_probe(self, _pad, info):
        Gst = self._gst
        if self._stopped or Gst is None:
            return Gst.PadProbeReturn.OK if Gst is not None else 1
        buf = info.get_buffer()
        if buf is None:
            return Gst.PadProbeReturn.OK
        pts = buf.pts
        if pts != Gst.CLOCK_TIME_NONE:
            nxt = self._next_pts
            if nxt is None or pts + 2 * Gst.SECOND < nxt:
                self._next_pts = pts + self._min_ns
                return Gst.PadProbeReturn.OK
            if pts < nxt:
                self._rate_dropped += 1
                return Gst.PadProbeReturn.DROP
            while nxt <= pts:
                nxt += self._min_ns
            self._next_pts = nxt
            return Gst.PadProbeReturn.OK
        now = time.monotonic()
        if now - self._last_pass_mono < self._min_s:
            self._rate_dropped += 1
            return Gst.PadProbeReturn.DROP
        self._last_pass_mono = now
        return Gst.PadProbeReturn.OK

    def _on_pad_added(self, pad, sink_head):
        # GStreamer streaming szálon futhat: hibát csak a főszálra továbbítunk!
        if self._stopped or self._gst is None:
            return
        Gst = self._gst
        caps = pad.get_current_caps() or pad.query_caps(None)
        cs = caps.to_string() if caps else ""
        if not cs.startswith(("video/", "image/")):
            return
        if caps is not None and caps.get_size() > 0:
            st = caps.get_structure(0)
            ok_w, w = st.get_int("width")
            ok_h, h = st.get_int("height")
            if ok_w and ok_h and w > 0 and h > 0:
                self._run_on_main(lambda sw=int(w), sh=int(h): self._on_source_size(sw, sh))
        spad = sink_head.get_static_pad("sink")
        if spad is None or spad.is_linked():
            return
        if pad.link(spad) != Gst.PadLinkReturn.OK:
            self._run_on_main(lambda: self._fail("link_err"))

    def _on_frame(self, _paintable):
        if self._stopped or self._failing:
            return
        now = time.monotonic()
        self._frame_count += 1
        self._last_frame_mono = now
        self._last_frame_wall = time.time()
        if self._first_frame_s is None:
            self._first_frame_s = now - self._started_mono
            self._cancel_timeout()
            self._read_sink_caps()
            cb = self._cb.get("on_first_frame")
            if cb is not None:
                cb(self.eid, self.paintable, self.stats())
            return
        cb = self._cb.get("on_live")
        if cb is not None and (self._frame_count % 10 == 0):
            cb(self.eid, self.stats())

    def _read_sink_caps(self):
        if self.sink is None:
            return
        pad = self.sink.get_static_pad("sink")
        caps = pad.get_current_caps() if pad is not None else None
        if caps is not None and caps.get_size() > 0:
            st = caps.get_structure(0)
            ok_w, w = st.get_int("width")
            ok_h, h = st.get_int("height")
            if ok_w and ok_h:
                self._width, self._height = int(w), int(h)

    def _on_bus_message(self, _bus, msg):
        if self._stopped or self._failing or self._gst is None:
            return
        Gst = self._gst
        mtype = msg.type
        if mtype == Gst.MessageType.ELEMENT:
            st = msg.get_structure()
            if st is not None and st.get_name() == "missing-plugin":
                self._unsupported_codec = True
                self._fail("unsupported_codec")
        elif mtype == Gst.MessageType.ERROR:
            if self._unsupported_codec:
                self._fail("unsupported_codec")
                return
            gerr, _dbg = msg.parse_error()
            code = cams.sanitize_gst_err(gerr.message if gerr else "gst_err")
            _log_err(code)
            self._fail(code)
        elif mtype == Gst.MessageType.EOS:
            self._fail("eos")
        elif mtype == Gst.MessageType.QOS:
            self._dropped_frames += 1

    def _on_startup_timeout(self):
        self._timeout_src = 0
        if not self._stopped and not self._failing and self._first_frame_s is None:
            _log_err("video_timeout")
            self._fail("timeout")
        return False

    def _on_watchdog(self):
        if self._stopped or self._failing:
            self._watchdog_src = 0
            return False
        if self._last_frame_mono is not None:
            lag = time.monotonic() - self._last_frame_mono
            if lag >= cams.VIDEO_LAG_SKIP_S:
                _log_err("video_lag_jump")
                self._fail("lag")
                return False
        return True

    def _cancel_timeout(self):
        if self._timeout_src and self._glib is not None:
            self._glib.source_remove(self._timeout_src)
            self._timeout_src = 0

    def _cancel_watchdog(self):
        if self._watchdog_src and self._glib is not None:
            self._glib.source_remove(self._watchdog_src)
            self._watchdog_src = 0

    def _fail(self, reason):
        """Hiba jelzése a vezérlőnek (a csővezetéket a vezérlő zárja, az utolsó kocka mentése után)."""
        if threading.get_ident() != self._main_tid:
            self._run_on_main(lambda r=reason: self._fail(r))
            return
        if self._stopped or self._failing:
            return
        self._failing = True
        self._cancel_timeout()
        self._cancel_watchdog()
        cb = self._cb.get("on_fallback")
        if cb is not None:
            cb(self.eid, reason)
        else:
            self.stop()

    def stop(self):
        """A csővezeték tényleges lezárása (kizárólag főszálon, az utolsó kocka mentése után)."""
        if threading.get_ident() != self._main_tid:
            self._run_on_main(self.stop)
            return
        if self._stopped:
            return
        self._stopped = True
        self._failing = True
        self._cancel_timeout()
        self._cancel_watchdog()
        Gst = self._gst
        pipe, bus, watch_id = self.pipe, self.bus, self._watch_id
        self.pipe = self.bus = self.sink = self.paintable = self._cf = None
        self._cb = {}
        self._dispatch = None
        self._watch_id = 0
        if Gst is not None:
            _teardown_pipeline(Gst, pipe, bus, watch_id, self._sigs, self._probes)
        _restore_hw_decoders(self._saved_hw_ranks)
        clear_video_active()


class HlsFrameProbe:
    """Egyszeri, láthatatlan HLS állókép-kinyerő (1 kocka után azonnal leáll, sima memóriában)."""

    def __init__(self, eid, max_w, max_h, on_frame, on_done, timeout_s=cams.VIDEO_TIMEOUT_S):
        self.eid = eid
        self.max_w = max(1, int(max_w))
        self.max_h = max(1, int(max_h))
        self._on_frame = on_frame
        self._on_done = on_done
        self.timeout_s = float(timeout_s)
        self._stopped = False
        self._got = False
        self._gst = None
        self._glib = None
        self.pipe = None
        self.bus = None
        self._watch_id = 0
        self._sigs = []
        self._timeout_src = 0

    def start(self, sub_url):
        if self._stopped or is_disabled_after_crash():
            self._finish(None)
            return False
        mod = _ensure_gst(require_gtk4=False)
        if mod is None:
            self._finish(None)
            return False
        Gst, GLib = self._gst, self._glib = mod
        try:
            pipe = Gst.Pipeline.new(f"probe-{id(self) & 0xFFFF:x}")
            ud = Gst.ElementFactory.make("uridecodebin3", "ud")
            vc = Gst.ElementFactory.make("videoconvert", "vc")
            cf = Gst.ElementFactory.make("capsfilter", "cf")
            sink = Gst.ElementFactory.make("appsink", "asink")
            if not all((pipe, ud, vc, cf, sink)):
                self._finish(None)
                return False
            ud.set_property("uri", sub_url)
            ud.set_property("caps", Gst.Caps.from_string("video/x-raw"))
            cf.set_property("caps", Gst.Caps.from_string(cams.video_caps_string(fmt="RGBA")))
            sink.set_property("emit-signals", True)
            sink.set_property("max-buffers", 1)
            sink.set_property("drop", True)
            sink.set_property("sync", False)
            pipe.add(ud)
            pipe.add(vc)
            pipe.add(cf)
            pipe.add(sink)
            vc.link(cf)
            cf.link(sink)
            self.pipe = pipe
            self._sigs.append((ud, ud.connect("pad-added", lambda _u, p: self._on_pad(p, vc))))
            self._sigs.append((ud, ud.connect("select-stream", lambda _u, _c, s: s.get_stream_type() == Gst.StreamType.VIDEO)))
            self._sigs.append((sink, sink.connect("new-sample", self._on_sample)))
            bus = pipe.get_bus()
            self.bus = bus
            bus.add_signal_watch()
            self._watch_id = bus.connect("message", self._on_msg)
            self._sigs.append((bus, self._watch_id))
            self._timeout_src = GLib.timeout_add(int(self.timeout_s * 1000), self._on_timeout)
            pipe.set_state(Gst.State.PLAYING)
            return True
        except Exception as e:
            _log_err(type(e).__name__)
            self._finish(None)
            return False

    def _on_pad(self, pad, vc):
        if self._stopped or self._gst is None:
            return
        caps = pad.get_current_caps() or pad.query_caps(None)
        if caps and caps.to_string().startswith("video/"):
            spad = vc.get_static_pad("sink")
            if spad is not None and not spad.is_linked():
                pad.link(spad)

    def _on_sample(self, sink):
        if self._stopped or self._got:
            return self._gst.FlowReturn.EOS
        sample = sink.emit("pull-sample")
        if sample is None:
            return self._gst.FlowReturn.OK
        self._got = True
        buf = sample.get_buffer()
        caps = sample.get_caps()
        frame = None
        if buf is not None and caps is not None and caps.get_size() > 0:
            st = caps.get_structure(0)
            ok_w, w = st.get_int("width")
            ok_h, h = st.get_int("height")
            ok_m, mapinfo = buf.map(self._gst.MapFlags.READ)
            if ok_w and ok_h and ok_m:
                try:
                    frame = _scale_rgba_frame(int(w), int(h), bytes(mapinfo.data), self.max_w, self.max_h)
                finally:
                    buf.unmap(mapinfo)
        self._glib.idle_add(lambda: (self._finish(frame), False)[1])
        return self._gst.FlowReturn.EOS

    def _on_msg(self, _bus, msg):
        if self._stopped:
            return
        if msg.type in (self._gst.MessageType.ERROR, self._gst.MessageType.EOS):
            if not self._got:
                self._finish(None)

    def _on_timeout(self):
        self._timeout_src = 0
        if not self._stopped:
            self._finish(None)
        return False

    def _finish(self, frame):
        if self._stopped:
            return
        self.stop()
        if frame is not None and self._on_frame is not None:
            self._on_frame(self.eid, frame)
        if self._on_done is not None:
            self._on_done(self.eid, frame is not None)

    def stop(self):
        if self._stopped:
            return
        self._stopped = True
        if self._timeout_src and self._glib is not None:
            self._glib.source_remove(self._timeout_src)
            self._timeout_src = 0
        Gst = self._gst
        pipe, bus, watch_id = self.pipe, self.bus, self._watch_id
        self.pipe = self.bus = None
        self._watch_id = 0
        if Gst is not None:
            _teardown_pipeline(Gst, pipe, bus, watch_id, self._sigs)


class CameraVideoController:
    """Egységes vezérlő: egyszerre legfeljebb 1 aktív videó, egyetlen főszálas leállítási úttal."""

    def __init__(self, dispatch, request_stream, credentials_fn,
                 resolve_fn=cams.resolve_hls_subplaylist,
                 max_fps=cams.VIDEO_MAX_FPS,
                 timeout_s=cams.VIDEO_TIMEOUT_S,
                 schedule_retry=None,
                 cancel_retry=None):
        self._dispatch = dispatch
        self._main_tid = threading.get_ident()
        self._request_stream = request_stream
        self._credentials_fn = credentials_fn
        self._resolve_fn = resolve_fn
        self._schedule_retry_fn = schedule_retry
        self._cancel_retry_fn = cancel_retry
        self.max_fps = max(1, int(max_fps or cams.VIDEO_MAX_FPS))
        self.timeout_s = float(timeout_s)
        self._session = None
        self._active_eid = None
        self._active_features = 0
        self._active_stream_type = ""
        self._active_cb = None
        self._out_w = 1280
        self._out_h = 720
        self._scale_mode = "contain"
        self._gen = 0
        self._retries = {}            # eid -> hányszor próbáltuk újra ebben a körben
        self._retry_src = 0
        self._retry_eid = None
        self._had_frame = False       # az aktuális lejátszási körben érkezett-e már élő videókocka
        self._hw_disabled_for = set()
        self._resolve_cancel = None
        self._probe = None
        self._probe_gen = 0

    def active_eid(self):
        return self._active_eid

    def pending_eid(self):
        return self._retry_eid

    def is_managing(self, eid):
        return eid is not None and (self._active_eid == eid or self._retry_eid == eid)

    def paintable(self):
        return self._session.paintable if self._session is not None else None

    def last_frame_wall(self):
        return self._session.last_frame_wall() if self._session is not None else None

    def is_live_fresh(self, eid):
        return (self._active_eid == eid and self._session is not None and self._session.is_live_fresh())

    def stats(self):
        return self._session.stats() if self._session is not None else None

    def has_active_probe(self):
        return self._probe is not None

    def set_output_size(self, max_w, max_h, scale_mode=None):
        """Élő folyam kimeneti méretének váltása újraindítás nélkül."""
        if max_w and max_h:
            self._out_w = max(2, int(max_w))
            self._out_h = max(2, int(max_h))
        if scale_mode:
            self._scale_mode = scale_mode
        if self._session is not None:
            self._session.set_output_size(self._out_w, self._out_h, self._scale_mode)

    def start(self, eid, features, cb, is_retry=False, max_w=None, max_h=None,
              scale_mode=None, stream_type="", allow_hw=None):
        """Videó indítása egy kamerára; ha másik ment, az azonnal megáll. Igaz, ha elindult."""
        self.stop_probe()
        if max_w and max_h:
            self._out_w = max(2, int(max_w))
            self._out_h = max(2, int(max_h))
        if scale_mode:
            self._scale_mode = scale_mode
        if self._active_eid == eid and self._session is not None and not is_retry:
            self._active_cb = cb
            self._session.set_output_size(self._out_w, self._out_h, self._scale_mode)
            return True
        if not is_retry:
            self._retries[eid] = 0
            self._had_frame = False
            self._hw_disabled_for.discard(eid)
        self._stop_session(notify_event=None, reason="switch", clear_retries=not is_retry)

        mode = cams.stream_mode(features, stream_type)
        if mode == "webrtc":
            # Csak WebRTC: frissülő kép hibaüzenet és naplózás nélkül
            cb("fallback", eid, None, "webrtc_only")
            return False
        if is_disabled_after_crash():
            cb("fallback", eid, None, "disabled_after_crash")
            return False
        if not is_available():
            cb("fallback", eid, None, "no_gtk4")
            return False

        self._gen += 1
        gen = self._gen
        self._active_eid = eid
        self._active_features = features
        self._active_stream_type = str(stream_type or "")
        self._active_cb = cb
        self._allow_hw_next = (eid not in self._hw_disabled_for) if allow_hw is None else bool(allow_hw)
        cb("loading", eid, None, None)

        addr, tok = self._credentials_fn()
        if not addr or not tok:
            self._handle_fallback(gen, eid, "offline")
            return False

        if mode == "hls":
            self._request_stream(eid, lambda rel, err, g=gen, e=eid, a=addr: self._on_hls_url(g, e, a, rel, err))
            return True
        mjpeg_url = cams.mjpeg_stream_url(addr, eid)
        if not mjpeg_url:
            self._handle_fallback(gen, eid, "bad_addr")
            return False
        self._launch_session(gen, eid, "mjpeg", mjpeg_url, token=tok)
        return True

    def _on_hls_url(self, gen, eid, addr, rel_url, err):
        if gen != self._gen or self._active_eid != eid:
            return
        if err or not rel_url:
            self._handle_fallback(gen, eid, err or "no_stream")
            return

        cancel_ev = threading.Event()
        self._resolve_cancel = cancel_ev

        def resolve_job():
            try:
                if self._resolve_fn is cams.resolve_hls_subplaylist:
                    sub = self._resolve_fn(addr, rel_url, timeout=self.timeout_s, cancel_event=cancel_ev)
                else:
                    sub = self._resolve_fn(addr, rel_url, timeout=self.timeout_s)
                if not cancel_ev.is_set():
                    self._dispatch(lambda: self._on_subplaylist(gen, eid, sub, None))
            except Exception:
                if not cancel_ev.is_set():
                    self._dispatch(lambda: self._on_subplaylist(gen, eid, None, "playlist_err"))

        threading.Thread(target=resolve_job, name="ha-cam-hls", daemon=True).start()

    def _on_subplaylist(self, gen, eid, sub_url, err):
        if gen != self._gen or self._active_eid != eid:
            return
        if err or not sub_url:
            self._handle_fallback(gen, eid, err or "playlist_err")
            return
        self._launch_session(gen, eid, "hls", sub_url)

    def _launch_session(self, gen, eid, kind, uri, token=""):
        if gen != self._gen or self._active_eid != eid:
            return
        allow_hw = getattr(self, "_allow_hw_next", eid not in self._hw_disabled_for)

        def on_first(e, p, st, g=gen):
            if g != self._gen or self._active_eid != e:
                return
            self._had_frame = True
            self._retries[e] = 0
            if self._active_cb:
                self._active_cb("first_frame", e, p, st)

        sess = VideoSession(
            eid, kind,
            callbacks={
                "on_first_frame": on_first,
                "on_live": lambda e, st, g=gen: (
                    g == self._gen and self._active_cb and self._active_cb("live", e, None, st)
                ),
                "on_fallback": lambda e, reason, g=gen: self._handle_fallback(g, e, reason),
            },
            dispatch=self._dispatch,
            max_w=self._out_w,
            max_h=self._out_h,
            scale_mode=self._scale_mode,
            max_fps=self.max_fps,
            timeout_s=self.timeout_s,
            allow_hw=allow_hw,
        )
        self._session = sess
        sess.start(uri, token=token)

    def _stop_session(self, notify_event=None, reason=None, clear_retries=True):
        """Az EGYETLEN leállítási pont (főszálon): előbb az utolsó kocka mentése, utána a lezárás."""
        if threading.get_ident() != self._main_tid:
            self._dispatch(lambda: self._stop_session(notify_event=notify_event, reason=reason, clear_retries=clear_retries))
            return
        self._gen += 1
        self._cancel_retry()
        if self._resolve_cancel is not None:
            self._resolve_cancel.set()
            self._resolve_cancel = None
        eid = self._active_eid
        cb = self._active_cb
        sess = self._session
        self._active_eid = None
        self._active_cb = None
        self._session = None
        if clear_retries:
            self._retries.clear()
            self._had_frame = False
            self._hw_disabled_for.clear()
        # 1. Utolsó kocka mentése és paintable leválasztása a csővezeték lezárása ELŐTT
        if eid is not None and cb is not None:
            cb("before_stop", eid, sess.paintable if sess is not None else None, reason)
        # 2. A csővezeték tényleges lezárása és jelző törlése
        if sess is not None:
            sess.stop()
        else:
            clear_video_active()
        # 3. Végső állapotjelzés a felületnek
        if notify_event and eid is not None and cb is not None:
            cb(notify_event, eid, None, reason)

    def _handle_fallback(self, gen, eid, reason):
        if threading.get_ident() != self._main_tid:
            self._dispatch(lambda: self._handle_fallback(gen, eid, reason))
            return
        if gen != self._gen or self._active_eid != eid:
            return
        cb = self._active_cb
        features = self._active_features
        stream_type = self._active_stream_type
        out_w, out_h, scale_mode = self._out_w, self._out_h, self._scale_mode
        sess = self._session
        used_hw = bool(sess is not None and getattr(sess, "used_hw", lambda: False)())
        sess_had_frame = bool(sess is not None and getattr(sess, "had_frame", lambda: False)())
        had_frame = self._had_frame or sess_had_frame

        no_retry = ("no_gtk4", "offline", "disabled_after_crash", "webrtc_only", "unsupported_codec")
        # 1) Ha a hardveres dekóder hibázott, azonnal szoftveres tartalékra vált (próbaszám fogyasztása nélkül)
        if used_hw and eid not in self._hw_disabled_for and reason not in no_retry:
            self._hw_disabled_for.add(eid)
            self._stop_session(notify_event=None, reason="hw_to_sw", clear_retries=False)
            self._had_frame = had_frame
            self.start(
                eid, features, cb, is_retry=True,
                max_w=out_w, max_h=out_h, scale_mode=scale_mode,
                stream_type=stream_type, allow_hw=False,
            )
            return

        # 2) Ha már ment a videó, kétszer megpróbálja újraindítani, utána maradjon a Lejátszás gomb
        if had_frame:
            tries = self._retries.get(eid, 0)
            sched = self._schedule_retry_fn
            if sched is None:
                mod = _ensure_gst(require_gtk4=True)
                if mod is not None:
                    sched = mod[1].timeout_add
            if tries < cams.VIDEO_RETRY_MAX and reason not in no_retry and sched is not None:
                self._retries[eid] = tries + 1
                self._stop_session(notify_event="retrying", reason=reason, clear_retries=False)
                self._had_frame = True
                retry_gen = self._gen
                self._cancel_retry()
                self._retry_eid = eid

                def retry_now(e=eid, f=features, st=stream_type, c=cb, g=retry_gen, w=out_w, h=out_h, m=scale_mode):
                    self._retry_src = 0
                    self._retry_eid = None
                    if self._gen == g and self._active_eid is None and c is not None:
                        self.start(e, f, c, is_retry=True, max_w=w, max_h=h, scale_mode=m, stream_type=st)
                    return False

                self._retry_src = sched(int(HLS_RETRY_DELAY_S * 1000), retry_now)
                return
            self._stop_session(notify_event="give_up", reason=reason, clear_retries=True)
            return

        # 3) Eleve nem indult el (WebRTC, ismeretlen tömörítés, időtúllépés): frissülő állókép hiba nélkül
        self._stop_session(notify_event="fallback", reason=reason, clear_retries=True)

    def _cancel_retry(self):
        self._retry_eid = None
        if self._retry_src:
            if self._cancel_retry_fn is not None:
                self._cancel_retry_fn(self._retry_src)
            else:
                mod = _gst_state
                if mod:
                    mod[1].source_remove(self._retry_src)
            self._retry_src = 0

    def stop(self, notify=True, clear_retries=True, reason="stop"):
        """Az aktív videó teljes leállítása (0 szál, 0 kapcsolat, 0 dekóder)."""
        self._stop_session(
            notify_event=("stopped" if notify else None),
            reason=reason,
            clear_retries=clear_retries,
        )

    def probe_hls_frame(self, eid, max_w, max_h, on_frame, on_done):
        """Láthatatlan, egyszeri HLS állókép-kinyerés (egyszerre legfeljebb 1; lejátszásnál nem indul)."""
        if self._active_eid is not None or self._probe is not None or is_disabled_after_crash():
            return False
        addr, tok = self._credentials_fn()
        if not addr or not tok:
            return False
        self._probe_gen += 1
        pgen = self._probe_gen
        self._probe = True  # helyfoglalás a párhuzamos indítás ellen

        def on_url(rel, err):
            if pgen != self._probe_gen or self._active_eid is not None:
                self._probe = None
                return
            if err or not rel:
                self._probe = None
                on_done(eid, False)
                return

            def resolve_job():
                try:
                    sub = self._resolve_fn(addr, rel, timeout=self.timeout_s)
                    self._dispatch(lambda: self._start_probe_pipe(pgen, eid, sub, max_w, max_h, on_frame, on_done))
                except Exception:
                    self._dispatch(lambda: self._probe_fail(pgen, eid, on_done))

            threading.Thread(target=resolve_job, name="ha-cam-probe", daemon=True).start()

        self._request_stream(eid, on_url)
        return True

    def _probe_fail(self, pgen, eid, on_done):
        if pgen == self._probe_gen:
            self._probe = None
            on_done(eid, False)

    def _start_probe_pipe(self, pgen, eid, sub_url, max_w, max_h, on_frame, on_done):
        if pgen != self._probe_gen or self._active_eid is not None:
            if pgen == self._probe_gen:
                self._probe = None
            return

        def finish(e, ok):
            if pgen == self._probe_gen:
                self._probe = None
            on_done(e, ok)

        probe = HlsFrameProbe(eid, max_w, max_h, on_frame, finish, timeout_s=self.timeout_s)
        self._probe = probe
        probe.start(sub_url)

    def stop_probe(self):
        self._probe_gen += 1
        p, self._probe = self._probe, None
        if isinstance(p, HlsFrameProbe):
            p.stop()

    def stop_all(self, reason="stop_all"):
        self.stop_probe()
        self.stop(notify=False, clear_retries=True, reason=reason)
