#!/bin/bash
# A fej nélküli teszt előkészítése a Pi-n (a gépről futtatva):
#   PI=user@host bash tests/upload.sh
set -e
PI="${PI:?Add meg a célgépet: PI=user@host bash tests/upload.sh}"
D="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
python - "$D/config.sh" "$TMP" <<'PY'
import re, sys, os
s = open(sys.argv[1], encoding="utf-8").read(); out = sys.argv[2]
for path in ["labwc/rc.xml", "labwc/themerc-override", "labwc/autostart", "labwc/menu.xml", "waybar/config.jsonc"]:
    pat = r'(?:cat > |put_file )"\$APP/' + re.escape(path) + r'(?:\.tpl)?"[^\n]*<<' + "'EOF'\n(.*?)\nEOF\n"
    t = re.search(pat, s, re.S).group(1) + "\n"
    os.makedirs(os.path.join(out, os.path.dirname(path)), exist_ok=True)
    open(os.path.join(out, path), "w", encoding="utf-8", newline="\n").write(t)
PY
ssh "$PI" 'T=~/.cache/pi5-touch-home-test; mkdir -p $T/src/yt-ext $T/src/icons $T/tpl $T/cfg $T/wr $T/scripts $T/unit
  [ -f $T/cfg/rc.xml ] || echo "<?xml version=\"1.0\"?><labwc_config/>" > $T/cfg/rc.xml
  [ -x $T/wr/usr/bin/wlr-randr ] || (cd $T && apt-get download wlr-randr >/dev/null && dpkg -x wlr-randr_*.deb wr)'
scp -q -r "$TMP"/* "$PI":.cache/pi5-touch-home-test/tpl/
# A most élesben futó (régi) frissítő a test-app-update.sh átállási tesztjéhez
OLD_REF="${OLD_REF:-8719de4}"
if git -C "$D" show "$OLD_REF:src/pi5-touch-home-root" > "$TMP/old-root" 2>/dev/null; then
    ssh "$PI" 'mkdir -p ~/.cache/pi5-touch-home-test/old'
    scp -q "$TMP/old-root" "$PI":.cache/pi5-touch-home-test/old/pi5-touch-home-root
fi
scp -q "$D/config.sh" "$D/setup.sh" "$D/android.sh" "$D/packages.txt" "$D/packages-retired.txt" "$D/PLATFORM" "$D/pyproject.toml" "$D/.shellcheckrc" "$D/.gitleaks.toml" "$PI":.cache/pi5-touch-home-test/
scp -q "$D/scripts/version.sh" "$D/scripts/pack-crx.py" "$PI":.cache/pi5-touch-home-test/scripts/
scp -q "$D/tests/run-headless.sh" "$D/tests/probe.py" "$D/tests/perf.sh" "$D/tests/test-clock.sh" "$D/tests/test-trial.sh" "$D/tests/test-ssh.sh" "$D/tests/test-smb.sh" "$D/tests/test-speaker.sh" "$D/tests/test-app-update.sh" "$D/tests/test-android-nav.sh" "$D/tests/test-android-b4.sh" "$D/tests/test-quick-settings.sh" "$D/tests/test-fwcfg.sh" "$D/tests/test-install.sh" "$D/tests/test-root-safety.sh" "$D/tests/test-ssh-sync-order.sh" "$D/tests/test-display-manager.sh" "$D/tests/test-keyclick.sh" "$D/tests/keyclick-mem.py" "$D/tests/test-tiles-save.sh" "$D/tests/test-press-state.sh" "$D/tests/run-static.sh" "$D/tests/test-wm.sh" "$D/tests/wm_drive.py" "$D/tests/wm_demo_win.py" "$D/tests/live_smoke.py" "$D/tests/touch_inject.py" "$PI":.cache/pi5-touch-home-test/
scp -q "$D"/tests/unit/*.py "$PI":.cache/pi5-touch-home-test/unit/
scp -q "$D"/src/yt-ext/* "$PI":.cache/pi5-touch-home-test/src/yt-ext/
scp -q "$D"/src/icons/*.svg "$D/src/icons/LICENSE.md" "$PI":.cache/pi5-touch-home-test/src/icons/
scp -q "$D/src/launcher.py" "$D/src/safe_mode.py" "$D/src/bar_touch.py" "$D/src/bar.py" "$D/src/bar_layout.py" "$D/src/nav_mode.py" "$D/src/bar_link.py" "$D/src/bar_dock.py" "$D/src/bar_dock_anim.py" "$D/src/bar_status.py" "$D/src/bar-run.sh" "$D/src/edge_glow.py" "$D/src/live_home.py" "$D/src/switcher_flight.py" "$D/src/topbar.py" "$D/src/codec_heal.py" "$D/src/android_bars.py" "$D/src/close_question.py" "$D/src/launcher-watchdog.sh" "$D/src/android-init-once.sh" "$D/src/android_setup.py" "$D/src/squeekboard-hu.yaml" "$D/src/settings.py" "$D/src/event_log.py" "$D/src/navigation.py" "$D/src/chromium_pwa.py" "$D/src/pth_fwcfg.py" "$D/src/android.py" "$D/src/android_header.py" "$D/src/android_splash.py" "$D/src/fs_transition.py" "$D/src/app_exit.py" "$D/src/ask_layer.py" "$D/src/announce.py" "$D/src/announce_timing.py" "$D/src/announce_caption.py" "$D/src/ha_ws.py" "$D/src/ha_store.py" "$D/src/ha_model.py" "$D/src/ha_client.py" "$D/src/ha_service.py" "$D/src/settings_ha.py" "$D/src/ha_text.py" "$D/src/home_panel.py" "$D/src/home_detail.py" "$D/src/home_arrange.py" "$D/src/ha_temps.py" "$D/src/ha_cameras.py" "$D/src/ha_camera_feed.py" "$D/src/ha_camera_video.py" "$D/src/ha_weather.py" "$D/src/home_temps.py" "$D/src/home_cameras.py" "$D/src/home_light.py" "$D/src/home_color.py" "$D/src/countdown.py" "$D/src/timer_wheel.py" "$D/src/timer_page.py" "$D/src/click_link.py" "$D/src/home_day.py" "$D/src/settings_temps.py" "$D/src/settings_weather.py" "$D"/src/widget_*.py "$D/src/window_thumbs.py" "$D/src/apps_swipe.py" "$D/src/apps_panel.py" "$D/src/idle_watch.py" "$D/src/photo_frame.py" "$D/src/screenshot.py" "$D/src/photo_frame_ui.py" "$D/src/settings_photo.py" "$D/src/android_sleep.py" "$D/src/android_ui.py" "$D/src/app_filter.py" "$D/src/mime_defaults.py" "$D/src/nav.py" "$D/src/waydroid_input.py" "$D/src/waydroid_pyclip.py" "$D/src/theme.py" "$D/src/design.py" "$D/src/system_theme.py" "$D/src/ds.py" "$D/src/wallpaper.py" "$D/src/backdrop.py" "$D/src/backdrop_sky.py" "$D/src/dock.py" "$D/src/dock_layout.py" "$D/src/weather.py" "$D/src/app_icons.py" "$D/src/apps_page.py" "$D/src/running_apps.py" "$D/src/toplevels.py" "$D/src/fullscreen_watch.py" "$D/src/fullscreen_edge.py" "$D/src/small_window.py" "$D/src/window_motion.py" "$D/src/window-size.sh" "$D/src/waybar_nav.py" "$D/src/app_switcher.py" "$D/src/settings_frame.py" "$D/src/netops.py" "$D/src/settings_net.py" "$D/src/net_model.py" "$D/src/net_page.py" "$D/src/settings_sound.py" "$D/src/settings_home.py" "$D/src/settings_android.py" "$D/src/settings_services.py" "$D/src/settings_place.py" "$D/src/settings_system.py" "$D/src/settings_dev.py" "$D/src/locate.py" "$D/src/place_search.py" "$D/src/audio.py" "$D/src/volume_popover.py" "$D/src/quick_settings.py" "$D/src/display_brightness.py" "$D/src/mpris.py" "$D/src/clean_lock.py" "$D/src/toast.py" "$D/src/power_menu.py" "$D/src/preload.py" "$D/src/post_update.py" "$D/src/perf.py" "$D/src/render_gl.py" "$D/src/services_ui.py" "$D/src/speaker.py" "$D/src/stream_volume.py" "$D/src/tiles.py" "$D/src/first_run.py" "$D/src/updates.py" "$D/src/app_update.py" "$D/src/keyclick.py" "$D/src/keyclick_feedback.py" "$D/src/osk_proxy.py" "$D/src/osk_layout.py" "$D/src/vnc_guard.py" "$D/src/bt-reconnect.py" "$D/src/display.py" "$D/src/pi5-touch-home-root" "$D/src/library_mount.py" "$D/src/retire_packages.py" "$D/src/pi5-touch-home-check" "$D/src/pi5-touch-home-events" "$D/src/pi5-touch-home-uninstall" "$D/src/pi5-touch-home-measure" "$PI":.cache/pi5-touch-home-test/src/
ssh "$PI" 'chmod +x ~/.cache/pi5-touch-home-test/*.sh ~/.cache/pi5-touch-home-test/src/pi5-touch-home-root'
rm -rf "$TMP"; echo "kész"
