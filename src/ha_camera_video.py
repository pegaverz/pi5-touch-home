#!/usr/bin/env python3
"""Pi5 Touch Home – kamerák valódi videólejátszója és HLS állókép-kinyerője (GStreamer, lusta betöltés).

A GStreamer csak az első lejátszáskor (vagy állókép-kinyeréskor) töltődik be; induláskor semmit nem
importál és semmit nem foglal. Ha a `gstreamer1.0-gtk4` (`gtk4paintablesink`) hiányzik vagy nem
töltődik be, a felület hiba nélkül a frissülő állóképnél marad.

Kiemelt szabályok:
- Egyszerre legfeljebb EGY videó megy, és legfeljebb EGY HLS állókép-kinyerés fut (lejátszáskor az sem).
- Hang nincs: a `select-stream` kizárólag a videósávot engedi be, így más hangot nem állít meg.
- A videó címe (kulcsot tartalmazhat) és a kamera neve/azonosítója soha nem kerül naplóba vagy lemezre.
- Megállításkor a teljes csővezeték leáll (`NULL`) és minden kapcsolat, szál és dekóder felszabadul.
"""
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
    """Igaz, ha a GStreamer és a gtk4paintablesink betölthető (csak első híváskor vizsgálja)."""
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


def _teardown_pipeline(Gst, pipe, bus, watch_id, sigs):
    """Egy GStreamer csővezeték teljes, tiszta leállítása és erőforrás-felszabadítása."""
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
    """Egyetlen élő videó-munkamenet (`gtk4paintablesink` paintable-lel)."""

    def __init__(self, eid, kind, callbacks, use_gl=False, timeout_s=cams.VIDEO_TIMEOUT_S):
        self.eid = eid
        self.kind = kind              # "hls" | "mjpeg" | "uri"
        self._cb = callbacks          # dict: on_first_frame, on_live, on_fallback, on_stop
        self.use_gl = bool(use_gl)
        self.timeout_s = float(timeout_s)
        self.paintable = None
        self.pipe = None
        self.bus = None
        self.sink = None
        self._watch_id = 0
        self._sigs = []
        self._timeout_src = 0
        self._watchdog_src = 0
        self._stopped = False
        self._started_mono = time.monotonic()
        self._first_frame_s = None
        self._last_frame_mono = None
        self._frame_count = 0
        self._dropped_frames = 0
        self._decoder = ""
        self._width = 0
        self._height = 0
        self._gst = None
        self._glib = None
        self._active_mode = "conv"
        self._first_pts_ns = None
        self._first_pts_wall = None

    def stats(self):
        """Titokmentes mérőszámok (kép és URL nélkül)."""
        dt = max(0.01, (time.monotonic() - self._started_mono) - (self._first_frame_s or 0.0))
        fps = (self._frame_count - 1) / dt if self._frame_count > 1 else 0.0
        return {
            "kind": self.kind,
            "mode": self._active_mode,
            "decoder": self._decoder,
            "width": self._width,
            "height": self._height,
            "first_frame_s": self._first_frame_s,
            "frames": self._frame_count,
            "fps": round(fps, 1),
            "dropped": self._dropped_frames,
            "live_fresh": self.is_live_fresh(),
        }

    def is_live_fresh(self):
        if self._stopped or self._last_frame_mono is None:
            return False
        return (time.monotonic() - self._last_frame_mono) < cams.VIDEO_LAG_SKIP_S

    def start(self, uri, token="", headers=None):
        """Elindítja a GStreamer csővezetéket a már feloldott címre."""
        if self._stopped:
            return False
        mod = _ensure_gst(require_gtk4=True)
        if mod is None:
            self._fail("no_gtk4")
            return False
        Gst, GLib = self._gst, self._glib = mod

        try:
            pipe = Gst.Pipeline.new(f"cam-{id(self) & 0xFFFF:x}")
            gtksink = Gst.ElementFactory.make("gtk4paintablesink", "gtk")
            vc = Gst.ElementFactory.make("videoconvert", "vc")
            if pipe is None or gtksink is None or vc is None:
                self._fail("gst_elements")
                return False

            is_hls = (self.kind == "hls")
            gtksink.set_property("sync", is_hls)
            gtksink.set_property("qos", True)
            pipe.add(vc)
            pipe.add(gtksink)
            vc.link(gtksink)
            self.pipe = pipe
            self.sink = gtksink
            self.paintable = gtksink.get_property("paintable")
            self._active_mode = "conv"

            if is_hls:
                ud = Gst.ElementFactory.make("uridecodebin3", "ud")
                if ud is None:
                    self._fail("gst_elements")
                    return False
                ud.set_property("uri", uri)
                ud.set_property("caps", Gst.Caps.from_string("video/x-raw(ANY)"))
                if self.use_gl:
                    glbin = Gst.ElementFactory.make("glsinkbin", "glb")
                    if glbin is not None:
                        pipe.remove(vc)
                        glbin.set_property("sink", gtksink)
                        pipe.add(glbin)
                        sink_head = glbin
                        self._active_mode = "gl"
                    else:
                        sink_head = vc
                else:
                    sink_head = vc
                pipe.add(ud)
                self._sigs.append((ud, ud.connect("pad-added", lambda _u, pad: self._on_pad_added(pad, sink_head))))
                self._sigs.append((ud, ud.connect("select-stream", self._on_select_stream)))
                extra = dict(headers or {})
                if extra:
                    self._sigs.append((ud, ud.connect("source-setup", lambda _u, src: self._on_source_setup(src, extra))))
            else:
                # MJPEG: közvetlen csővezeték (nincs hosszú pufferelés, nincs fölösleges typefind keresés)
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
                pipe.add(src)
                pipe.add(md)
                pipe.add(jd)
                src.link(md)
                jd.link(vc)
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
        # Hang most nincs: a hangsáv ne is dekódolódjon, más hangot ne állítson meg
        Gst = self._gst
        return stream.get_stream_type() == Gst.StreamType.VIDEO

    def _on_deep_element(self, _bin, _sub, el):
        fac = el.get_factory()
        if fac is None:
            return
        name = fac.get_name()
        if "dec" in name and name != "decodebin3":
            self._decoder = name

    def _on_pad_added(self, pad, sink_head):
        if self._stopped or self._gst is None:
            return
        Gst = self._gst
        caps = pad.get_current_caps() or pad.query_caps(None)
        cs = caps.to_string() if caps else ""
        if not cs.startswith(("video/", "image/")):
            return
        spad = sink_head.get_static_pad("sink")
        if spad is None or spad.is_linked():
            return
        if pad.link(spad) != Gst.PadLinkReturn.OK:
            self._fail("link_err")

    def _on_frame(self, _paintable):
        if self._stopped:
            return
        now = time.monotonic()
        self._frame_count += 1
        self._last_frame_mono = now
        if self._first_frame_s is None:
            self._first_frame_s = now - self._started_mono
            self._cancel_timeout()
            self._read_sink_caps()
            if self._decoder == "avdec_h264" and self._width > 0 and self._height > 0:
                if not cams.h264_allowed(self._width, self._height):
                    self._fail("h264_too_large")
                    return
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
        if self._stopped or self._gst is None:
            return
        Gst = self._gst
        mtype = msg.type
        if mtype == Gst.MessageType.ERROR:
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
        if not self._stopped and self._first_frame_s is None:
            _log_err("video_timeout")
            self._fail("timeout")
        return False

    def _on_watchdog(self):
        if self._stopped:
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
        if self._stopped:
            return
        self.stop(notify=False)
        cb = self._cb.get("on_fallback")
        if cb is not None:
            cb(self.eid, reason)

    def stop(self, notify=True):
        if self._stopped:
            return
        self._stopped = True
        self._cancel_timeout()
        self._cancel_watchdog()
        Gst = self._gst
        pipe, bus, watch_id = self.pipe, self.bus, self._watch_id
        self.pipe = self.bus = self.sink = self.paintable = None
        self._watch_id = 0
        if Gst is not None:
            _teardown_pipeline(Gst, pipe, bus, watch_id, self._sigs)
        if notify:
            cb = self._cb.get("on_stop")
            if cb is not None:
                cb(self.eid)


class HlsFrameProbe:
    """Egyszeri, láthatatlan HLS állókép-kinyerő (1 kocka után azonnal leáll)."""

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
        if self._stopped:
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
            ud.set_property("caps", Gst.Caps.from_string("video/x-raw(ANY)"))
            cf.set_property("caps", Gst.Caps.from_string("video/x-raw,format=RGBA"))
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
    """Egységes vezérlő: egyszerre legfeljebb 1 aktív videó és legfeljebb 1 HLS állókép-kinyerő."""

    def __init__(self, dispatch, request_stream, credentials_fn,
                 resolve_fn=cams.resolve_hls_subplaylist, use_gl=False,
                 timeout_s=cams.VIDEO_TIMEOUT_S):
        self._dispatch = dispatch
        self._request_stream = request_stream
        self._credentials_fn = credentials_fn
        self._resolve_fn = resolve_fn
        self.use_gl = bool(use_gl)
        self.timeout_s = float(timeout_s)
        self._session = None
        self._active_eid = None
        self._active_features = 0
        self._active_cb = None
        self._gen = 0
        self._retries = {}            # eid -> hányszor próbáltuk újra ebben a körben
        self._retry_src = 0
        self._probe = None
        self._probe_gen = 0

    def active_eid(self):
        return self._active_eid

    def paintable(self):
        return self._session.paintable if self._session is not None else None

    def is_live_fresh(self, eid):
        return (self._active_eid == eid and self._session is not None and self._session.is_live_fresh())

    def stats(self):
        return self._session.stats() if self._session is not None else None

    def has_active_probe(self):
        return self._probe is not None

    def start(self, eid, features, cb, is_retry=False):
        """Videó indítása egy kamerára; ha másik ment, az azonnal megáll. Igaz, ha elindult."""
        self.stop_probe()
        if self._active_eid == eid and self._session is not None and not is_retry:
            self._active_cb = cb
            return True
        if not is_retry:
            self._retries[eid] = 0
        self.stop(notify=False, clear_retries=not is_retry)
        if not is_available():
            cb("fallback", eid, None, "no_gtk4")
            return False

        self._gen += 1
        gen = self._gen
        self._active_eid = eid
        self._active_features = features
        self._active_cb = cb
        cb("loading", eid, None, None)

        addr, tok = self._credentials_fn()
        if not addr or not tok:
            self._handle_fallback(gen, eid, "offline")
            return False

        if cams.has_hls(features):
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

        def resolve_job():
            try:
                sub = self._resolve_fn(addr, rel_url, timeout=self.timeout_s)
                self._dispatch(lambda: self._on_subplaylist(gen, eid, sub, None))
            except Exception:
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
        cb = self._active_cb
        sess = VideoSession(
            eid, kind,
            callbacks={
                "on_first_frame": lambda e, p, st, g=gen: (g == self._gen and cb and cb("first_frame", e, p, st)),
                "on_live": lambda e, st, g=gen: (g == self._gen and cb and cb("live", e, None, st)),
                "on_fallback": lambda e, reason, g=gen: self._handle_fallback(g, e, reason),
                "on_stop": lambda _e: None,
            },
            use_gl=self.use_gl,
            timeout_s=self.timeout_s,
        )
        self._session = sess
        sess.start(uri, token=token)

    def _handle_fallback(self, gen, eid, reason):
        if gen != self._gen or self._active_eid != eid:
            return
        cb = self._active_cb
        features = self._active_features
        sess, self._session = self._session, None
        if sess is not None:
            sess.stop(notify=False)
        self._active_eid = None
        if cb is not None:
            cb("fallback", eid, None, reason)
        # Egyetlen háttérbeli újrapróbálás, ha még nem futott
        tries = self._retries.get(eid, 0)
        if tries < cams.VIDEO_RETRY_MAX and reason not in ("no_gtk4", "offline", "h264_too_large"):
            self._retries[eid] = tries + 1
            mod = _ensure_gst(require_gtk4=True)
            if mod is not None:
                _Gst, GLib = mod
                self._cancel_retry()

                def retry_now(e=eid, f=features, c=cb, g=gen):
                    self._retry_src = 0
                    if self._gen == g and self._active_eid is None and c is not None:
                        self.start(e, f, c, is_retry=True)
                    return False

                self._retry_src = GLib.timeout_add(int(HLS_RETRY_DELAY_S * 1000), retry_now)

    def _cancel_retry(self):
        if self._retry_src:
            mod = _gst_state
            if mod:
                mod[1].source_remove(self._retry_src)
            self._retry_src = 0

    def stop(self, notify=True, clear_retries=True):
        """Az aktív videó teljes leállítása (0 szál, 0 kapcsolat, 0 dekóder)."""
        self._gen += 1
        self._cancel_retry()
        eid = self._active_eid
        cb = self._active_cb
        self._active_eid = None
        self._active_cb = None
        if clear_retries:
            self._retries.clear()
        sess, self._session = self._session, None
        if sess is not None:
            sess.stop(notify=False)
        if notify and eid is not None and cb is not None:
            cb("stopped", eid, None, None)

    def probe_hls_frame(self, eid, max_w, max_h, on_frame, on_done):
        """Láthatatlan, egyszeri HLS állókép-kinyerés (egyszerre legfeljebb 1; lejátszásnál nem indul)."""
        if self._active_eid is not None or self._probe is not None:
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

    def stop_all(self):
        self.stop_probe()
        self.stop(notify=False, clear_retries=True)
