# Változásnapló

## Fejlesztői ág (`dev`) – Waydroid bezárás-stabilitás és háttérbe kerüléskori Appváltó-előnézetek (2026-12-14)

- **`hwcomposer.waydroid.so` `SIGSEGV` megelőzése és szellem-kártyák szűrése (`src/android.py`, `src/app_switcher.py`, `src/navigation.py`):**
  - Az `android.close_app()` és `android.close_active()` többé nem hív `wlrctl toplevel close`-t Android ablakokra (ez okozhatta az `xdg_toplevel_handle_close`-ban bekövetkező `hwcomposer.waydroid.so` összeomlást). Helyette az `am force-stop` után az utolsó Android-appnál megvárja, míg a Waydroid magától lezárja a felületet (tartalékként minimalizálással), az `Appváltó` (`collect_switcher_snapshot`, `build_window_entries`), `find_existing_window` és `navigation._live_app_keys` pedig `open_packages` alapján kiszűri a már lezárt Wayland szellem-ablakokat. A munkamenet-újraindító helyreállítás vészhelyzeti tartalékként megmaradt (`_is_session_broken_error`: a `DEAD_OBJECT` / `Broken pipe` hibát a `waydroid app launch` tartalék már nem nyeli el).
- **Appváltó-előnézet csak háttérbe kerüléskor és töltőképernyő-védelem (`src/android_header.py`, `src/navigation.py`, `src/nav.py`, `src/app_switcher.py`, `src/window_thumbs.py`):**
  - Eltávolítva az indítás utáni `1500 ms`-os korai pillanatkép-időzítő (`android_header.py`); az előnézet csak akkor készül szinkronban a háttérbe rakás/minimalizálás/váltás/Kezdőlap előtt (`navigation.go_home`, `nav.go_home`, `navigation.minimize_active`, `android_header._on_minimize`, `note_app_launch`, `Appváltó`), és aktív indítókép alatt nem rögzít képet.
  - A `window_thumbs.is_loading_screen` / `_save_tmp_if_valid` szűri az egyszínű vagy töltőképernyős (`bg_ratio >= 0.87` és `mid_non_bg <= 0.05`) képeket, és meglévő jó előnézetnél megtartja a korábbit.

## Fejlesztői ág (`dev`) – Appváltó 2. lépés és Android lassú indulás / összeomlás-kezelés (2026-12-14)

- **Android indítási hiba és lassú indulás javítása (`src/android.py`, `src/android_splash.py`, `src/launcher.py`, `src/pi5-touch-home-root`):**
  - Az `android-window launch` / `launch-keep` többé nem nyeli el az `am start` hibakimenetét, és a `waydroid app launch` fallback elutasítja a `RuntimeError: Already tracking a session` ál-sikert.
  - Ha egy futó Waydroid munkamenetben a grafikus alrendszer (`hwcomposer`/`SurfaceFlinger`) összeomlása (`Broken pipe`) miatt az indítás elbukik, a `launch_app()` egyszer automatikusan újraindítja a Waydroid munkamenetet.
  - A `SplashStateMachine` és `wait_app_visual_ready` többé nem szakad meg téves hibával a 8. másodpercnél lassú ébredés/hidegindítás alatt (45 mp védőkorlát, 6,5 mp után *„Az alkalmazás még töltődik…”* alcím), és folyamatosan figyeli a valódi hibákat (`waydroid_stopped`, friss `logcat` `FATAL`/`ANR` összeomlás). Végső időkorlátnál ellenőrzi, nem jelent-e meg mégis az app, hiba esetén pedig leállítja a félbemaradt indítást, hogy a hibaüzenet után soha ne ugorjon fel az ablak. A gyors egymás utáni ismételt koppintás ugyanarra az appra deduplikálva van.
- **Appváltó 2. lépés és szellem-kártyák megszüntetése (`src/app_switcher.py`, `src/design.py`, `src/window_thumbs.py`, `src/android.py`):**
  - Erősen fedő (`92%`) `switcher_scrim` és a felső sor mögött `99%`-ról kifutó `switcher_top_scrim` gradiens világos és sötét módban is, így a Kezdőlap felső gombjai, az „Alacsony táp” jelzés és az alatta futó appok nem ütnek át.
  - Javított felső padding (`window.ds-switcher-win .ds-modal-backdrop` felülírás nélkül, `18 dp` felső margó) és függőlegesen egy vonalba igazított fejléc-elemek („Futó appok”, számláló, RAM-sáv, „Mind bezárása”).
  - Nagyobb `494 dp`-s kártyák (`464×261 dp` 16:9 előnézet `0.40` méretarányú pillanatképekkel, `1–2` appnál középen, `3+` appnál balról ~2,5 kártya látszik a görgetés jelzéséhez), vastagabb `3 px` akcent kerettel és kiemeléssel az aktív kártyán, valamint kapszulázott, kontrasztos alsó tipp-sorral.
  - Az `android.close_app(pkg, keep_hidden=True)` a csomag leállítása után a hozzá tartozó `waydroid.<pkg>` Wayland toplevel-t is lezárja (több `waydroid.*` felületnél csak a megfelelőt), így az Appváltóban nem marad szellem-kártya; a „Mind bezárása” Androidon is tisztán `close_app`-ot hív.

## Fejlesztői ág (`dev`) – Android teljes képernyő javítása és tabletes Appváltó (2026-12-14)

- **Android teljes képernyő pontos ablakcélzása (`src/toplevels.py`, `src/android.py`, `src/android_header.py`, `src/fullscreen_watch.py`, `src/nav.py`):** javítva a kapcsolatközi `handle_id` felcserélődés (`_find_handle_id` több `waydroid.*` ablaknál többé nem fogad el más Android-csomagot), az `app_id`-alapú méret-ellenőrzés (`_wait_waydroid_size`, `prepare_fullscreen_geometry`), a valódi Android top activity feloldása (`resolve_front_android_window`), a háttér-ablakok hibás fejléc-elrejtése (`resolve_header_window`) és az appváltáskori `android_fs` állapot-törlés (`fullscreen_watch.py`). Teljes képernyőben mindig pontosan az elöl lévő app fedi le a teljes `1280×720`-at a Kezdőlap sávjának kilátszása nélkül, kilépéskor pedig ugyanaz az app marad elöl.
- **Új tabletes Appváltó és valódi pillanatképek (`src/app_switcher.py`, `src/window_thumbs.py`, `src/design.py`, `src/ds.py`, `src/navigation.py`, `src/android_header.py`, `src/launcher.py`, `docs/DESIGN.md`):** a régi félképernyős (~60%-os) `Gtk.Window` helyett teljes szélességű `gtk4-layer-shell` (`Layer.OVERLAY`) felület nyílik az alsó sáv fölött, középre igazított, vízszintesen görgethető **fekvő 16:9** kártyákkal (~3 kártya látszik egyszerre), legutóbb használt balra (MRU) sorrendben, felül szerény fejléccel („Futó appok” + darabszám + RAM csík + másodlagos „Mind bezárása” gomb). Az appokról háttérszálon, kis felbontásban (`grim -T`, fekete kép kiszűrésével, `~/.cache/pi5-touch-home/thumbs/` `0o600`, bezáráskor törölve, naplómentesen) készül valódi pillanatkép Androidon és Linuxon is; kép hiányában témázott ikon-háttér jelenik meg.

## Fejlesztői ág (`dev`) – Folyékony felület: Android-indítókép, launcher animációk és állandó hibafigyelés (2026-12-14)

- **Állandó hibafigyelés és `pi5-touch-home-events --problems --since <idő>` (`src/event_log.py`, `src/pi5-touch-home-events`, `CLAUDE.md`):** új `--problems` és `--since` kapcsoló (relatív `10m`/`2h` és abszolút `HH:MM`/ISO időpontokkal), amely egyetlen összefoglalóban vizsgálja az eseménynapló hibáit/időtúllépéseit, az `errors.log`-ot, a launcher user journalját és a Waydroid logcat `FATAL`/`ANR` sorait (`--json` támogatással).
- **Android-indítókép és villanásmentes átmenetek (`src/android_splash.py`, `src/android_header.py`, `src/android.py`, `src/waydroid_input.py`, `src/pi5-touch-home-root`, `src/launcher.py`, `src/tiles.py`, `src/apps_page.py`, `src/app_switcher.py`, `src/navigation.py`, `src/nav.py`, `src/fullscreen_watch.py`):** fix Android-módban indításkor, lerakásból visszahozáskor, app-váltáskor és teljes képernyőre lépéskor/kilépéskor `gtk4-layer-shell` (`Layer.OVERLAY`) indítókép fedi a fejléc és a Waydroid területét (téma-háttérszín, középen app ikon és név). Csak akkor halványul el (`180 ms`), amikor a Waydroid ablak elérte a végleges méretet (`1280×620` / `1280×720`) ÉS Android oldalon kirajzolta a valódi ablakát (`waydroid-drawn` / `mDrawState=HAS_DRAWN`, nem `Splash Screen`); a `Layer.TOP` fejléc még a takarás alatt frissül és jelenik meg, így az ablakkal pontosan egyszerre válik láthatóvá. `8 mp`-es időkorlát (hiba-toasttal) és azonnali megszakítás garantálja, hogy sosem ragad fent; a több párhuzamos Android-app háttérben futása változatlan.
- **Finom launcher animációk és `Beállítások › Megjelenés › Animációk` (`src/design.py`, `src/ds.py`, `src/launcher.py`, `src/app_switcher.py`, `src/quick_settings.py`, `src/toast.py`, `src/volume_popover.py`, `src/power_menu.py`, `src/tiles.py`, `src/settings_frame.py`, `docs/DESIGN.md`):** központi `design.MOTION` és `design.EASING` konstansok (`90–220 ms`, GPU-barát `opacity`/`transform`); irányhelyes fő oldalváltások (*Kezdőlap ↔ Összes app* `OVER_UP`/`UNDER_DOWN`, *Beállítások* `OVER_LEFT`/`UNDER_RIGHT`), nyitás + zárás animációk az Appváltóhoz (kártya-bezárással), Gyorsbeállításokhoz, bekapcsoló menühöz, toastokhoz és párbeszédablakokhoz, egységes gombnyomás-effekt (`scale(0.96)` / `0.94` / `0.99`), és a Kezdőlap csempéinek/kártyáinak első finom megjelenése. Az *Animációk* kapcsoló a *Beállítások › Megjelenés* kategóriába került (alapból BE; kikapcsolva minden azonnali).

## Fejlesztői ág (`dev`) – Központi tablet-navigáció, több Android-app lerakása, OSK fókusz-javítás és fekete doboz napló (2026-12-14)

- **„Fekete doboz” eseménynapló (`src/event_log.py`, `src/pi5-touch-home-events`, `src/settings_system.py`, `src/android_sleep.py`, `src/pi5-touch-home-root`):** közös időbélyeges JSONL napló (`~/.cache/pi5-touch-home/events.log`, 2 MB-nál rotálva és `.1.gz`–`.3.gz`-be tömörítve, pufferelt háttérszálú íróval), amely jelszó, SSID és gépelt szöveg nélkül rögzíti a koppintásokat, alsó sáv gombokat, gesztusokat, navigációs átmeneteket, appindítást/lerakást/bezárást, Wayland ablakeseményeket, Waydroid állapotváltásokat és összeomlásokat (`waydroid-crashes`), hálózati eseményeket és az OSK megjelenését/eltűnését. Olvasható CLI kiolvasó (`pi5-touch-home-events 07:10-07:15`, `--last`, `--cat`, `--json`) és *Beállítások › Rendszer › Hibanapló mentése* gomb (`~/Könyvtár/hibanaplo-*.tar.gz`).
- **Központi navigációs vezérlő (`src/navigation.py`, `src/launcher.py`, `src/nav.py`, `src/waybar_nav.py`, `src/tiles.py`, `docs/DESIGN.md`):** egyetlen állapotgép (`NavigationState` + `NavigationController`) kezeli a jelenlegi helyet és az `origin`-t minden belépési ponton; Ház mindig Kezdőlapra visz, Vissza egy szinttel vissza (Android gyökér-Vissza → `origin`), Lerakás és `X` az `origin`-re tér vissza (Összes appnál a görgetési pozíció megőrzésével, több nyitott appnál más háttérapp nem ugrik elő), és kiszűri a lerakás közbeni közbenső Wayland `win_vanished` versenyhelyzetet is.
- **Több Android-app lerakása/bezárása és fejléc-szinkron (`src/toplevels.py`, `src/android.py`, `src/android_header.py`, `src/app_switcher.py`):** a `multi_windows=false` egyablakos Waydroidnál a `_find_handle_id` már nem ütközik kapcsolatközi handle-azonosítókkal, a 2./3. Android-app lerakása is megbízható (`minimize_all_app_windows`), az `X` csak az adott appot zárja be a többi előugrása nélkül, az Android-fejléc pedig mindig az elöl lévő csomag nevét és ikonját mutatja.
- **Összes app billentyűzet-hiba és automatikus fókusz audit (`src/ds.py`, `src/apps_page.py`, `src/settings_*.py`, `src/first_run.py`):** oldalváltás előtt és után fókusz-törlés + `ds.tap_only_entry` védelem az összes nem-jelszavas beviteli mezőn; az Összes app megnyitásakor a billentyűzet nem ugrik fel, csak a keresőmezőre koppintva.

## Fejlesztői ág (`dev`) – Fix Android-ablak: gyorsítás, több app és 3 gombos fejléc (2026-12-14)

- **Android valódi hálózat-ellenőrzés, önjavítás és figyelő (`pi5-touch-home-root`, `android.py`, `android_sleep.py`, `pi5-touch-home-check`):** a `waydroid-net-heal` és az új csak-olvasó `waydroid-net-check [diag]` valódi IPv4 + DNS-próbát futtat az Android konténeren belül (`connectivitycheck.gstatic.com` / `google.com`, ~25–40 ms ha rendben), hiba esetén pedig a host oldali `ip_forward` / UFW / `nft` NAT (`ip lxc` + `inet lxc`) szabályokat és az Android `eth0` / DNS-feloldót is helyreállítja; az `AndroidSleepManager` menet közben (45 mp-enként és host-útvonal váltáskor, alvó konténer ébresztése nélkül) automatikusan javít, a `pi5-touch-home-check` pedig jelzi, ha az Androidban nincs internet.

- **Indítás és újranyitás gyorsítása (`pi5-touch-home-root`, `android.py`, `apps_page.py`, `tiles.py`, `toplevels.py`):** javítva a `waydroid-net-heal` `ip route show table all` ellenőrzése (korábban az `eth0` táblában lévő default útvonalat nem látta, ezért minden indításnál `4,67 mp`-et várt és bontotta az `eth0`-t); a `sync_tune` nem fut újra minden appindításnál ugyanabban a munkamenetben (`1,57 mp` megtakarítás); meglévő (lerakott vagy háttérben lévő) Android-ablakot fix módban bármely indítási pont (*Összes app*, dokk, Kezdőlap, Appváltó) „Indítás” felirat és újraindítás nélkül, azonnal (`< 0,5 mp`) előtérbe hoz (`activate_existing_window`).
- **Több párhuzamos Android-app fix módban (`android.py`, `pi5-touch-home-root`, `app_switcher.py`, `android_header.py`):** a Waydroid `persist.waydroid.multi_windows=false` mellett marad (mert a `multi_windows=true` 294×586-os freeform telefonablakot ad és figyelmen kívül hagyja a `ResizeTo`/teljes képernyő méretet), de új Android-app indításakor a `launch-keep` nem állítja le az előzőt (`am force-stop` nélkül), így egyszerre több Android-app él a háttérben; az Appváltó az `open_packages` lista alapján mindegyikhez külön kártyát jelenít meg, a bezárás (`close-app` / `close-only`) pedig csak az adott appot zárja be. A kikapcsolt fix mód működése változatlan.
- **Saját 3 gombos Android-fejléc (`android_header.py`, `display.py`, `launcher.py`, `settings_android.py`, `config.sh`):** a `labwc 0.20.1` nem támogat ablakonkénti fejléc-gombsort, ezért fix módban a Waydroid ablakok `serverDecoration="no"` + `MoveTo(0, bar_h)` + `ResizeTo(W, H - dock_h - bar_h)` szabályt kapnak, fölöttük pedig a `gtk4-layer-shell` fejléc kizárólag a 3 működő gombot mutatja (*Teljes képernyő* a bevált `W-A-f → W-A-0` úton, *Lerakás*, *Bezárás*). A láthatóság nem a fókuszhoz, hanem a legfelső nem-lerakott ablakhoz igazodik (`resolve_header_window`), így fókuszvesztésnél és launcher-újraindítás után is megmarad, de Kezdőlap / Appváltó / Gyorsbeállítások / teljes képernyő / Linux-ablak esetén eltűnik. A Linux-ablakok fejléce változatlan.

## Fejlesztői ág (`dev`) – Fix Android-ablak javítása: normál `labwc` fejléc és toast (2026-12-14)

- **`android_header.py` eltávolítva, normál `labwc` ablakfejléc visszaállítva (`display.py`, `launcher.py`, `settings_android.py`, `config.sh`):** a külön `gtk4-layer-shell` fejléc helyett az Android-ablak fix módban is a `labwc` saját fejlécét (`serverDecoration="yes"`) kapja a deklaratív `fixedPosition="yes"`, `UnMaximize`, `MoveTo(0, 0)` és `ResizeTo(W, hh - dh - bh - border)` szabályokkal, így a fejléc és a kliens hézag és `waybar`-átfedés nélkül tölti ki a használható területet.
- **Lerakás megmarad, teljes képernyő régi út + tiltott gomboknál toast (`android.py`, `fullscreen_watch.py`, `nav.py`, `display.py`, `splitter.py`, `toast.py`, `config.sh`):** fix módban a teljes képernyő a bevált előkészítéssel (`W-A-f` → `W-A-0`, benne `SetDecorations decorations="none"`) lép be, kilépéskor a `W-A-x` (`SetDecorations decorations="full"` + `1280×619`) állítja vissza a fix ablakot (a YouTube-videó saját teljes képernyője is ugrálás és felső rés nélkül tér vissza), a kicsinyítés/lerakás (`_`, visszahozva Appváltóból/dokkból a fix helyre kerül) és a bezárás (`X`) működik; az osztott nézet (`▭` és menü félképernyő) és a nagyítás/átméretezés (`▢`, *Teljes méret*) nem mozdítja az ablakot, csak a `„Android-appoknál nem elérhető”` rendszer-pirulát mutatja (`toast.show_remote()`).

## Fejlesztői ág (`dev`) – Fix, mindig teljes méretű Android-ablak mód (1. lépés, 2026-12-13)

- **Új kapcsoló (`android.fixed_window`, alapértelmezés KI):** a *Beállítások › Android › Megjelenés* alatt bekapcsolható a fix, mindig teljes méretű Android-ablak mód. Kikapcsolt állásban minden pontosan a korábbiak szerint működik.
- **Deklaratív ablakkezelés `wtype` nélkül (`display.py`, `android.py`, `fullscreen_watch.py`, `nav.py`, `splitter.py`):** bekapcsolt módban a `labwc` `windowRule` deklaratívan kényszeríti a Waydroid ablak helyét és méretét (`serverDecoration="no"`, `fixedPosition="yes"`, `MoveTo(0, bar_h)`, `ResizeTo(W, client_h)`), így megszűnik a szimulált billentyűs (`wtype`) és időzítéses méretezés, az osztott nézet (`splitter.py`) pedig nem fogad el Android-ablakot.
- **Dedikált Android-fejléc (`src/android_header.py`):** a felső `gtk4-layer-shell` fejléc kizárólag aktív, nem teljes képernyős Android-ablaknál jelenik meg, és csak az alkalmazás nevét/ikonját, a *Teljes képernyő* (`⛶`) és a *Bezárás* (`X`) gombot tartalmazza (kicsinyítés, átméretezés és osztott nézet gomb nélkül). A valódi teljes képernyő (pl. YouTube videó) a fejlécet és az alsó sávot is elrejti, majd kilépéskor pontosan visszaáll.

## Fejlesztői ág (`dev`) – WiFi-stabilitás, téma-összehangolás és sötét mód az appokban (2026-12-13)

- **WiFi energiatakarékosság kikapcsolása:** a `config.sh` idempotens NetworkManager drop-int ír (`/etc/NetworkManager/conf.d/zz-pi5-touch-home-wifi-powersave.conf`, `wifi.powersave = 2`) a rendszer alapfájljának felülírása nélkül, élőben kapcsolatbontás nélkül kikapcsolja (`iw dev wlan0 set power_save off`), az eltávolító törli, a `pi5-touch-home-check` pedig ellenőrzi.
- **Közös napállás-alapú témaforrás:** a `design.py` közös `resolve_current_theme` / `sun_events` feloldása határozza meg a témát a launcher, a `labwc` ablakfejléc, a `waybar` alsó sáv, az osztó és a `live_smoke.py` számára (a korábbi `7 <= hr < 18` becslés megszűnt).
- **Sötét mód az appokban:** új `src/system_theme.py` modul szinkronizálja a `gsettings` (`color-scheme`, `gtk-theme`), az `xdg-desktop-portal` (`labwc-portals.conf` a Chromium/PWA-k számára, erőltetett sötétítés nélkül) és a futó/induló Android (`pi5-touch-home-root waydroid-night yes|no`, `android-tune`, ébresztés) sötét/világos állapotát indításkor, frissítés után és témaváltáskor.
- **Waybar védelem és egységes Kezdőlap gomb:** a rendszer gyári `waybar.service` user unitja maszkolva van (`/etc/systemd/user/waybar.service → /dev/null`), és a `display.py` / `post_update.py` / `config.sh` / `check` / `live_smoke.py` leállítja az idegen `waybar` folyamatokat; a `waybar` *Kezdőlap* gombja nem kap állandó aktív kiemelést (`design.py`, `waybar_nav.py`), csak a nyomáskori visszajelzés marad meg.
- **Android belső médiahangero maxon:** a `pi5-touch-home-root waydroid-volume [max]` és az `android-tune` Android-indításkor, ébredéskor (`android_sleep.py`) és a launcher indulásakor (`launcher.py`) maximumra állítja a média streamet (`cmd media_session volume --stream 3`), fagyasztott/leállított konténer ébresztése nélkül.
- **Telepítő üzenet:** a `setup.sh` és az `app-update` alól `PTH_NO_REBOOT_HINT=1`-gyel futó `config.sh` már nem ír ki közbenső `sudo reboot` sort (kritikus `usb_max_current_enable=1` figyelmeztetésnél és önálló futásnál megmarad).
- **Megbízható VNC (`src/vnc_guard.py`):** az egyszeri `autostart`-hívás (`exec wayvnc`) helyett egypéldányos figyelő tartja életben a `wayvnc 127.0.0.1:5900` kiszolgálót a `vnc.enabled` és az SSH állapota szerint; indítási versenyhelyzet, leállás vagy RFB-beragadás esetén exponenciális várakozással automatikusan újraindítja (`vnc.log` rotált naplóval), `launcher` / `post_update` is biztosítja, a `pi5-touch-home-check` pedig jelzi, ha bekapcsolva sem érhető el.

## Fejlesztői ág (`dev`) – Audit-javítások (2026-12-13)

### Stabilitás, biztonság és erőforrások (1–7. audit-kör)
- **Linux- és alkalmazásfrissítő:** izolált `systemd-run` (`Type=exec`) háttérfolyamat, `activating` állapot-követés, érthető hibanapló és újraindulás utáni állapot-visszaolvasás; `app-update` downgrade-tiltás és ág-ellenőrzés; `sys_fingerprint` bővítése a rendszer-unitokkal.
- **Telepítő és rendszervédelem:** friss telepítő (`setup.sh`) `ERR` hibakezelés és visszagörgetés, `universe` és `snapd` ellenőrzés, atomi `greetd`/PAM-írás, `gir1.2-gtk-3.0` és `ddcutil` felvétele a `packages.txt`-be, dinamikus `lisgd`-felbontás és időzóna-megőrzés, szigorúbb root-segéd és symlink-védelem az eltávolítóban.
- **Képernyő-billentyűzet és szálbiztonság:** `osk_proxy.py` FD-/buffer- és EOF CPU-javítások; `BrightnessController`, `AppSwitcher`, `MprisWatcher` és a beállításoldalak főszál-tehermentesítése; sorosított, megszakítható hangszóró-lejátszás (`speaker.py`) két gyors bemondásnál is biztos hangerő-visszaállítással.
- **Háttér-erőforrások és biztonság:** `sudo`-mentes cgroup v2 `android_sleep` + eseményvezérelt Wayland ébresztés, zombi-takarítás (`spawn_detached`), kötegelt `vcgencmd poll`, tiszta `do_shutdown()`, eseményvezérelt `keyclick`/`audio`/`yt-ext`, naplórotáció, `speaker` TLS/CIDR és `app_icons` SSRF-védelem, `waydroid_input` dupla-BACK védelem, illetve időzítő futása alatti kikapcsolás- és újraindítás-tiltás.

## v0.3.0 – 2026-12-08

### Újdonságok és felület
- **Új dizájnrendszer és témák:** érintésre méretezett kezelőszervek (nagy gombok, főzőlap-csúszkák, saját vonalas ikonkészlet), *Világos*, *Sötét* és napkelte–napnyugta alapú *Automatikus* téma, választható kiemelőszínek.
- **Két paneles Beállítások és új első indítási varázsló:** bal oldalon élő összefoglalóval ellátott kategóriasáv (*Kijelző*, *Megjelenés*, *Hálózat*, *Hang*, *Kezdőlap*, *Szolgáltatások*, *Hely és idő*, *Android*, *Rendszer*, *Fejlesztői*), jobb oldalon a részletes beállítások és aloldalak. Alapértelmezésben GNOME nélküli könnyű rendszer önálló GTK alkalmazásokkal.
- **Tablet-elrendezésű Kezdőlap és Összes app:** teljes képernyős, előre elmosott hátterek (beépített témák és saját fotók `~/Könyvtár/Képek` alól), nagy óra és dátum, időjárás- és időzítő üvegkártya, egységes kerekített csempék (`1–12` db) indítási visszajelzéssel. A kereshető *Összes app* oldal ékezetmentes szűréssel, kategóriaszűrőkkel (*Mind / Linux / Android / Web*) és magyar ábécérenddel működik.
- **Alsó navigációs sáv és kártyás Appváltó:** kompakt ikon-alapú alsó sáv (*Vissza*, *Kezdőlap*, *Appváltó*, *Billentyűzet*, feltételes *Forgatás* Androidhoz, *Bezárás*, *Gyorsbeállítások*), választható elrendezéssel (*Bal / Közép / Jobb*). Az alulról felcsúszó *Appváltó* kártyákon mutatja a futó appokat és a memóriahasználatot, felfelé söpréssel bezárható ablakokkal.
- **Ablakkezelés, osztott nézet és valódi teljes képernyő:** érintésbarát `44 dp`-s ablakfejléc (teljes képernyő, félképernyő, teljes méret, kicsinyítés, bezárás, ablakmenü). A kétablakos *Osztott nézet* áthúzható elválasztóval (`30 / 50 / 70 %` pattanás, duplakoppra oldalcsere), a teljes képernyős mód (pl. videólejátszásnál) pedig kilép fentről/alulról húzásra, *Vissza* gombra vagy egérmozgatásra is.
- **Gyorsbeállítások központ és takarítási zár:** az alsó sáv fölé nyíló átlátszó panel *Hangerő* és (támogatott kijelzőn) *Fényerő* csúszkával, *WiFi*, *Bluetooth*, *Némítás*, *Esti fény* és *Takarítási zár* gyorsgombokkal, valamint aktív médialejátszó (*Most szól*) vezérléssel. A **30 másodperces takarítási zár** az egész képernyőt, az alsó sávot és a teljes képernyős appokat is védi a véletlen érintéstől.

### Stabilitás, Android, PWA és billentyűzet
- **Android (Waydroid) stabilitás:** megbízhatóbb hálózat-helyreállítás alvás/ébresztés után, magyar rendszernyelv, automatikus `~/Könyvtár` megosztás (`bindfs` támogatással), felesleges gyári háttércsomagok tiltása, valamint valódi Android-ikonok az Appváltóban.
- **Webalkalmazások (PWA):** Chrome/Chromium PWA-k automatikus felismerése saját ikonnal és egységes ablakfejléccel, a felbukkanó „Ott folytathatja…” sáv elrejtésével.
- **Képernyő-billentyűzet:** villogás- és ugrásmentes magyar képernyő-billentyűzet (`squeekboard`), sima felcsúszó animációval és a beviteli mezők automatikus elkerülésével (ablakokban és a Beállításokban egyaránt).
- **Biztonsági mód:** ha a fő felület egymás után 3 alkalommal leáll indításkor, automatikusan elindul a *Biztonságos mód*, ahonnan a frissítés, a hibanapló és a normál indítás újrapróbálása is elérhető.

### Ismert hibák és korlátok
- **Fényerő-állítás HDMI-n:** ha a kijelző nem támogatja a DDC/CI vezérlést (és nincs hardveres háttérvilágítás- vagy gamma-vezérlés), a fényerő-állítás és az esti fény nem érhető el.
- **Waydroid ablak:** az Android ritkán indításkor nem nyit ablakot (megoldás: az Android leállítása és újraindítása a *Beállítások › Android* menüben, vagy a Pi újraindítása).
- **Tápegység:** a Raspberry Pi 5 stabil működéséhez legalább 5,0 V szükséges; alacsony tápfeszültségnél figyelmeztetés jelenik meg.

## v0.2.0 – 2026-12

### Újdonságok
- **Gyorsabb indulás és felület (B3):** rövidebb rendszerindítás (felesleges szolgáltatások ki,
  Waydroid igény szerint), előtöltés, aszinkron hívások, kikapcsolás menü, navigációs verem,
  Chromium GPU / YouTube 720p kiegészítő.
- **Android (B3c–B4):** appankénti fekvő / álló megjelenés, egyablakos modell érintésbarát
  labwc ablakkezeléssel, Alvó Android (inaktivitásnál fagyasztás, lejátszás védelmével), közös
  `~/Könyvtár` mappa az Android belső tárhelyén, közös vágólap, Android csempeválasztó,
  Beállítások › Android oldal, tablet DPI.
- **Beépített frissítő:** stabil és fejlesztői (dev) csatorna, egygombos Újratelepítés.

### Megbízhatóság
- **Frissítő:** saját root tárolóból fut, közös zár, időkorlátok a hálózati lépéseken, atomi
  visszaállítás hibánál, félbemaradt frissítés helyreállítása indításkor, ellenőrzés a telepítés
  után, a többi komponens újratöltése, ETag-gyorsítótár a GitHub API-hoz.
- **greetd védelem:** egy gdm3-frissítés nem veszi vissza a display managert (apt-utóhook +
  `dm-guard`: alias, `/etc/X11/default-display-manager`, debconf); a `pi5-touch-home-check`
  ellenőrzi és javítja.
- **SSH:** az indításkori szinkronegység nem okoz körbeérő systemd-sorrendet (az SSH mindig indul).
- **Friss telepítés:** a telepítő megvárja a cloud-init, az automatikus frissítés (dpkg zár) és a
  snap-előkészítés végét; a GDM → greetd átállás a közös ellenőrzésen megy át.

### Biztonság és javítások (audit 0–7. kör)
- Root műveletek csak a szigorúan ellenőrzött root segéden át (sudoers csak erre), symlink-védelem
  a felhasználói mappában, csempe- és gyorsbillentyű-injekciók szűrése.
- SSH: kanonikus `.pub` beolvasás, hibatűrő párosítás, `PermitRootLogin no`; SMB: legalább
  8 karakteres jelszó, titkosítás, SMB2 minimum; hangszóró: csak helyi címek, LAN tűzfal.
- Sérült `settings.json` megőrzése, atomi mentések, sorosított csempe-mentés.
- Ventilátor oktális hiba, napkelte-számítás ±90°-nál, időzítő túléli az újraindulást, WiFi-hiba
  nem törli a régi profilt, felület-blokkolások háttérszálba, keyclick és vágólap-híd korlátok.
- Közös, szekciótudatos `config.txt` kezelő: az `usb_max_current_enable=1` soha nem törlődik.
- Érintéses listák (Beállítások, Szolgáltatások, Android, Rendszer, Összes app, WiFi, Bluetooth…):
  megérintés után nem marad kiemelt (sötétkék) sor; csak lenyomás alatti visszajelzés van, amely
  elengedéskor, görgetéskor és oldalváltáskor eltűnik.

### Tesztek
- Homokozós tesztek a Pi-n (telepítés, frissítő, root segéd, SSH, SMB, Android, display manager…)
  szigorú, valódi assertekkel és negatív esetekkel; fej nélküli érintéses kiemelés-teszt
  (`tests/test-press-state.sh`, valódi kattintással is).
- Pi nélküli egységtesztek (`tests/unit`) és közös statikus futtató (`tests/run-static.sh`:
  bash -n, shellcheck, py_compile, unittest).

## v0.1.0
- Kezdeti nyilvános kiadás.
