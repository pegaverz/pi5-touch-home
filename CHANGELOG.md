# Változásnapló

## Fejlesztés alatt (dev)

- **v0.3 javító kör 3 – ablakkezelési regresszió (`src/fullscreen_watch.py`, `src/osk_proxy.py`, `src/splitter.py`, `src/android.py`, `src/fullscreen_edge.py`, `tests/live_smoke.py`, `tests/unit/test_v03_fix3.py`):**
  - **Hamis teljes képernyő ablakváltáskor (`fullscreen_watch.py`):** videóoldalon álló YouTube az álló ↔ fekvő / felezés váltáskor magától teljes képernyős videóra vált (`fs=0 → 1`), és a figyelő ezt a saját átméretezésünk közepén „enter”-nek vette: az ablak `1280×716`-on (a `W-A-f` előkészítő méret) ragadt teljes képernyőn, és az ablakmód-váltással harcolt. Új `enter_blocked()`: ablakmód-átmenet közben (az Android állapotfájl `3,5 mp`-en belül frissült), futó osztónál vagy nem nyugalmi kijelzőméretnél (pl. `1280×716`) az app `fs=1`-e csak új alapállapot; a felhasználói kérésre (videó ⛶ gomb nyugalmi ablakban) továbbra is teljes képernyőre vált.
  - **Képernyő-billentyűzet és osztó ütközése (`osk_proxy.py`):** a `WindowAvoider` futó osztó mellett nem méretez, és csak akkor állít vissza (`W-C-A-j` = Maximize), ha az ablak még a saját zsugorított méretén áll; a halasztott visszaállítás korábban az osztás közben maximalizálta a szerkesztőt.
  - **Osztott nézet: az Android ablak utolsóként (`splitter.py`, `android.py`):** a Waydroid a következő configure-nál (fókuszvesztés, másik ablak áthelyezése) a megelőző nudge-méretre ugrik vissza (`626 → 624`, rés az osztó előtt); a `placement_steps()` ezért az Android ablakot a többi ablak és az osztó után méretezi, és ő marad fókuszban. A `_stop_splitter()` előbb frissíti a grace-időbélyeget, így az osztó leállása és az új mód közti résben a geometria-helyreállítás nem szól bele. A fix2 kétlépcsős fejléc-szinkron (`h-4` / `w-2` nudge) változatlan.
  - **Egeres kilépés minden alkalommal (`fullscreen_edge.py`):** a `2 px`-es alsó csík minden bekapcsoláskor új ablakot kap, és kiváltáskor nem rejtjük el a mutató alatt (élesben minden második egeres kilépés elmaradt).
  - **Füstteszt (`tests/live_smoke.py`):** az elején minden nyitott ablakot bezár (Android force-stop, osztó leáll, billentyűzet le), új `20b–20e` lépés a videóoldalas forgatásra, és a `kb-android` ellenőrzés nem marad ki csendben, ha az Android ablak késik, villanásnak pedig csak a váltás előtti képhez képest új fekete számít. Éles eredmény: két egymás utáni tiszta futás `176 OK, 0 HIBA`; képek: `tests/out/v03-fix3/`.
- **v0.3 – Képernyő-billentyűzet javítása (`src/osk_proxy.py`, `src/display.py`, `src/ds.py`, `src/settings_home.py`, `src/settings_net.py`, `src/launcher.py`, `src/post_update.py`, `config.sh`, `tests/upload.sh`, `src/pi5-touch-home-check`, `tests/live_smoke.py`, `tests/unit/test_osk_proxy.py`):**
  - **Villanás- és átrendeződés-mentes `squeekboard` Wayland-proxy (`src/osk_proxy.py`, `config.sh`):** a `zwlr_layer_surface_v1.set_exclusive_zone` kérése `0`-ra van állítva, így a *Kezdőlap* háttere és elrendezése egyáltalán nem mozdul el, és a `Waydroid` (`hwcomposer`) sem zsugorodik össze fekete sávokkal.
  - **160 ms-os csúszó animáció (`src/osk_proxy.py`):** másodlagos `wl_shm` rétegfelületen (`Animációk` beállítást követve) simán felcsúszik a `waybar` fölé és lecsúszik mögé, az indítási próba villanása és az alsó sáv letakarása nélkül.
  - **Beviteli mezők védelme (`src/display.py`, `src/ds.py`, `src/settings_home.py`, `src/settings_net.py`, `src/launcher.py`):** a normál Linux / Chromium / PWA ablakok a `W-C-A-k` / `W-C-A-j` billentyűkkel kizárólag a nyitott billentyűzet takarásában méreteződnek át és állnak vissza (0 fekete / fehér villanás); a `Beállítások` és az első indítás varázsló minden szövegmezője (`settings_home.py` és `settings_net.py` is) `watch_entry`-vel és `OSK_SHARE = 0.56`-tal az elrendezés után a billentyűzet fölé gördül, figyelve az `sm.puri.OSK0` `Visible` D-Bus jelet is.
  - **Tesztek:** új `tests/unit/test_osk_proxy.py` egységtesztek és bővített `tests/live_smoke.py` (`check_keyboard`: 50 ms-os sorozatképes villanás- és geometria-ellenőrzés Kezdőlapon, Összes appban, Beállításokban, Chromiumban és Androidban).
- **v0.3 javító kör 2 – Android/labwc ablakkeret-szinkron, korlátozott `fswatch` helyreállítás, `live_smoke.py` és YouTube Music PWA fejlécikon (`src/display.py`, `src/android.py`, `src/splitter.py`, `src/fullscreen_watch.py`, `src/waydroid_input.py`, `src/toplevels.py`, `src/nav.py`, `src/chromium_pwa.py`, `src/launcher.py`, `src/pi5-touch-home-root`, `config.sh`, `tests/live_smoke.py`):**
  - **Android és `labwc` SSD keret/fejléc-szinkron (`display.py`, `android.py`, `splitter.py`, `config.sh`):** kétlépcsős átméretezési billentyűk (`W-A-f`, `W-A-d`, `W-A-q`, `splitter.nudge_keybinds_xml`) kényszerítik ki a Waydroid + `labwc` SSD közös újrarajzolást módváltáskor és teljes képernyő előkészítésekor; normál módban az ablak a két sáv között `x=0`-tól teljes kliensméretű; a címsor duplakopp Androidnál `android.py title-double-click`-re vált (`menu.xml` *Teljes méret* → `apply`), nem osztott módváltáskor pedig tisztán bezárja az osztót.
  - **Korlátozott geometriai helyreállítás (`waydroid_input.py`, `fullscreen_watch.py`):** a `waydroid-fswatch` folyam közli a felület jelenlegi felbontását (`cur=WxH`), és a `fullscreen_watch` eltérésnél visszaállítja a mentett módot, legfeljebb `3` próbálkozással (`1,5 s` türelmi idővel), majd naplóz.
  - **Élő geometria-ellenőrzés (`toplevels.py`, `tests/live_smoke.py`):** `ext_image_copy_capture_manager_v1`-re épülő `query_toplevel_size()` ellenőrzi, hogy az élő Wayland-ablak és a Waydroid felülete megegyezik-e a `live_smoke.py` minden átmenete után (`grim` képekkel a `tests/out/v03-fix2/`-ben).
  - **YouTube Music PWA fejlécikon (`chromium_pwa.py`, `pi5-touch-home-root`, `launcher.py`):** `quote_exec_arg()` és a `tiles-sync` idézőjelezi a FreeDesktop `Exec` fenntartott karaktereit (`?`, `&`, `%%`), hogy a `libsfdo` ne dobja el a `chrome-music.youtube.com__-Default.desktop` bejegyzést, a `sync_webapps()` pedig utána újratölti a `labwc`-t.
- **v0.3 javító kör 1 – Android teljes képernyő és egérkilépés, Chromium PWA fejléc és Appváltó-ikon, érintéses súgók tiltása, Gyorsbeállítások háttérsötétítés, magyar ékezetes helynév (`src/fullscreen_watch.py`, `src/fullscreen_edge.py`, `src/android.py`, `src/nav.py`, `src/display.py`, `src/chromium_pwa.py`, `src/preload.py`, `src/tiles.py`, `src/running_apps.py`, `src/app_switcher.py`, `src/ds.py`, `src/quick_settings.py`, `src/design.py`, `src/locate.py`, `src/settings.py`, `src/settings_place.py`, `src/first_run.py`, `src/launcher.py`, `config.sh`):**
  - **Android teljes képernyő és kilépés (`fullscreen_watch.py`, `android.py`, `nav.py`, `fullscreen_edge.py`, `display.py`):** teljes képernyőre váltás előtt `W-A-0` (`UnMaximize` + `MoveTo 0 0` + `ResizeTo`) + `0,4 mp` késleltetés gondoskodik róla, hogy álló vagy maximalizált állapotból is rés és eltolás nélkül (`1280×720`, `(0, 0)`) töltse ki a képernyőt; kilépéskor `restore_window_mode()` állítja vissza a normál méretet. Új `fullscreen_edge.py` (`2 px` átlátszó `Layer.OVERLAY` alsó szél) teljes képernyős ablak mellett egérmozgatásra (`edge-bottom`) kilép, így VNC-n és egérrel is működik (érintéses felhúzás és `Esc` mellett). A fejléc `⛶` gombja és az ablakmenü Android-ablaknál `fullscreen_watch.py toggle`-t hív.
  - **PWA egységes `labwc` fejléc és Appváltó-ikon (`chromium_pwa.py`, `preload.py`, `launcher.py`, `tiles.py`, `running_apps.py`, `app_switcher.py`):** `custom_chrome_frame=false` friss telepítésen is beállítva (`ensure_chromium_prefs()` a `config.sh`-ból és `preload.py`-ból), a `sync_webapps()` pedig a `--app-id=` indítású snap/desktop PWA-kat `Sync Data/LevelDB`-ből kiolvasott `--app=<start_url>` + `StartupWMClass=chrome-<host>__-Default` formára írja át (+ rejtett alias `.desktop`), így a PWA-ablak dupla sáv nélkül megkapja a `44 dp`-s `labwc` fejlécet; a `*youtube*` minta már nem nyeli el a `music.youtube.*` PWA-t, ezért az Appváltóban is a saját 512 px-es ikonja látszik.
  - **Súgó-buborékok tiltása érintésnél (`design.py`, `config.sh`, `ds.py`, `quick_settings.py`, `app_switcher.py`):** a `waybar` alsó sávban a `"tooltip"` teljesen kikapcsolva (`False`); a launcher gombjain érintési esemény (`TOUCHSCREEN`) után elnyomott `set_mouse_tooltip()` gondoskodik róla, hogy koppintásra ne ugorjon fel súgó, csak egér fölé húzásakor.
  - **Gyorsbeállítások teljes háttér-sötétítése és árnyéka (`quick_settings.py`, `design.py`):** `exclusive_zone = -1` használatával a `ds-modal-backdrop` a teljes alsó sáv fölötti területet (a dokk sávját is) egyenletesen sötétíti, miközben a `waybar` érintetlen marad, a `.ds-qs-panel` pedig erősebb kétlépcsős `box-shadow`-val válik el a kártyáktól és a dokktól.
  - **Magyar ékezetes helynév (`locate.py`, `launcher.py`, `settings.py`, `settings_place.py`, `first_run.py`):** `ip-api.com/?lang=hu` előrevéve az IP-helykeresőben; induláskor a nem kézzel megadott (`!manual`) mentett helyneveket az Open-Meteo geokódoló `language=hu` lekérdezése (`localize_city_hu`) automatikusan ékezetesre javítja, a kézzel beírt neveket pedig `manual: true` védi.

- **Szoftveres fényerő-előtét eltávolítása és éles füstteszt szabály (`src/display_brightness.py`, `src/launcher.py`, `src/quick_settings.py`, `src/settings_frame.py`, `tests/unit/test_quick_settings.py`, `CLAUDE.md`, `AGENTS.md`, `docs/DESIGN.md`):**
  - **Szoftveres előtét kivezetése:** törölve a `make_dimmer_overlay()` és az átlátszó `overlay` mód (`VC4 DRM` alatt szürke képernyőt okozott); fényerő csak valódi módszerrel (`/sys/class/backlight` → DDC/CI → `wlr gamma`), esti fény csak működő `wlr gamma` esetén aktív.
  - **Kijelző és Gyorsbeállítások támogatás nélküli kijelzőn:** ha egyik módszer sem érhető el, a korábbi mentett `brightness` / `night_light` automatikusan visszaáll (`100%` / `False`), a Gyorsbeállítások elrejti a *Fényerő* csúszkát és az *Esti fény* csempét (szimmetrikus `2 + 2` csemperács), a *Beállítások › Kijelző* oldalon pedig csak a *„Ez a kijelző nem támogatja a fényerő állítását.”* sor látszik.
  - **Kötelező éles füstteszt (`CLAUDE.md` #13, `AGENTS.md`):** minden kör végén push után hivatalos `app-update`, munkamenet-újraindítás, `errors.log`, `pi5-touch-home-check --brief`, `waydroid status` és valódi `grim` (`wayland-0`) képernyőkép + 3× kivágás ellenőrzése.

- **Sürgős launcher-javítás, tartós védelem, biztonságos mód, Chromium PWA-k és startup sáv tiltása (`packages.txt`, `src/safe_mode.py`, `src/launcher-watchdog.sh`, `src/launcher.py`, `src/ds.py`, `src/display_brightness.py`, `src/toast.py`, `src/quick_settings.py`, `src/clean_lock.py`, `src/settings_frame.py`, `src/apps_page.py`, `src/app_icons.py`, `src/tiles.py`, `src/running_apps.py`, `scripts/pack-crx.py`, `config.sh`, `setup.sh`, `src/pi5-touch-home-check`, `src/pi5-touch-home-uninstall`):**
  - **Hiányzó `libgtk4-layer-shell0` csomag és layer-shell védelem (`packages.txt`, `src/ds.py`, `29cabe9`):** az Ubuntu `gir1.2-gtk4layershell-1.0` csomagja nem függ közvetlenül a `libgtk4-layer-shell0` megosztott könyvtártól; felvéve a `packages.txt`-be, és minden `Gtk4LayerShell` hívás (`is_supported`, `init_for_window`) védett lett, hogy a modul hiánya sose vigye el a launchert.
  - **Tartós védelem és biztonságos mód (`src/safe_mode.py`, `src/launcher-watchdog.sh`, `config.sh`, `src/launcher.py`, `src/settings_frame.py`):** az opcionális modulok (`display_brightness`, `quick_settings`, `toast`, `mpris`, `clean_lock`) import- és futási hibáit a launcher naplózza és visszaesik (régi hangerő-panel, belső overlay toast, belső tisztítási oldal); fatális indítási hibánál kilép (nem ragad be ablak nélkül); a `pi5-touch-home-launcher.service` (`Restart=on-failure`) + `launcher-watchdog.sh` automatikusan újraindít, és 3 egymás utáni sikertelen indítás után a `safe_mode.py` biztonságos módú felületet nyit (*Beállítások › Rendszer › Frissítés*, hibanapló, normál mód újrapróbálása). A `config.sh` / `setup.sh` csomagtelepítési hibánál érthető magyar hibaüzenettel megáll.
  - **Chromium PWA-k az Összes app oldalon (`src/launcher.py`, `src/apps_page.py`, `src/app_icons.py`, `src/tiles.py`, `src/running_apps.py`):** a `sync_webapps()` a `~/Desktop` mellett figyeli és átveszi a `~/snap/chromium/current/Desktop` és `.local/share/applications` PWA `.desktop` fájljait, kijavítja a törött snap `Icon=` útvonalat, az `apps_page` pedig `--app-id=` alapján is a *Web* szűrőbe sorolja saját ikonnal.
  - **Chromium „Ott folytathatja, ahol abbahagyta…” sáv elrejtése (`scripts/pack-crx.py`, `config.sh`, `src/launcher.py`):** vállalati policy (`RestoreOnStartup: 5`), Chromium jelzők (`--disable-features=SessionRestoreInfobar`, `--hide-crash-restore-bubble`) és a `chromium-prefs.py` (`exit_type: Normal`, `session_restore_infobar_times_shown: 99`).
  - **Tesztek:** `tests/unit/test_resilience.py`, bővített `test_apps_page.py`, `test_app_icons.py`, `test_running_apps.py` és headless `tests/test-quick-settings.sh` (hiányzó layer-shell szimuláció + watchdog 3 hiba → biztonságos mód).

- **v0.3 – Gyorsbeállítások központ, fényerő / esti fény, Most szól, rendszer-pirula és takarítási zár (`packages.txt`, `config.sh`, `src/quick_settings.py`, `src/display_brightness.py`, `src/mpris.py`, `src/toast.py`, `src/clean_lock.py`, `src/design.py`, `src/ds.py`, `src/launcher.py`, `src/settings_frame.py`, `src/settings.py`, `src/netops.py`, `src/updates.py`, `src/waybar_nav.py`, `src/nav.py`, `src/pi5-touch-home-root`, `src/pi5-touch-home-check`, `src/icons/`):**
  - **Gyorsbeállítások központ (`src/quick_settings.py`):** alulról, az alsó sáv fölé nyíló `gtk4-layer-shell` (`Layer.OVERLAY`, `KeyboardMode.ON_DEMAND`) felület — nem jelenik meg az Appváltóban, nem zavarja az osztott nézetet és teljes képernyős Android fölött is látszik (`gir1.2-gtk4layershell-1.0` a `packages.txt`-ben, globális `LD_PRELOAD` helyett belső `ctypes.CDLL` betöltéssel a `waybar` védelmére). Bezárható mellé koppintással, lefelé söpréssel, Vissza gombbal.
  - **Csúszkák és gyors csempék (`2 + 3`):** azonos szélességű, 21 szegmenses *Hangerő* (`wpctl`) és *Fényerő* csúszkák; *WiFi* (SSID), *Bluetooth* (csatlakoztatott eszköz), *Némítás*, *Esti fény* (`3400 K`) és *Takarítási zár (`30 mp`)* csempék (≥ 48 dp érintési célpont), hosszú nyomásra a megfelelő Beállítások oldal megnyitása.
  - **Egységes fényerő és esti fény (`src/display_brightness.py`, `src/pi5-touch-home-root` `backlight`, `src/settings_frame.py`):** Pi-független automatikus felismerés (`/sys/class/backlight` → DDC/CI `ddcutil` → `zwlr_gamma_control_manager_v1` → `gtk4-layer-shell` kattintás-áteresztő szoftveres fátyol), közös színszámítással felülírás nélkül; a *Beállítások › Kijelző* oldalon is látszik a csúszkával és az aktív módszer nevével.
  - **Most szól (`src/mpris.py`):** feltételes MPRIS2 D-Bus médialap (tömör két egyenes csíkos `media_pause.svg` ikonnal); csak aktív lejátszónál látszik (a Waydroid nem ad MPRIS-t, így Android-média közben rejtett).
  - **Közös rendszer-pirula és felső sáv WiFi (`src/toast.py`, `src/launcher.py`, `src/updates.py`):** alul az alsó sáv fölött megjelenő ~2 mp-es kattintás-áteresztő toast pirula (külső hangerő, WiFi/BT csatlakozás-bontás, takarítási zár feloldása, frissítés kész); a felső sáv WiFi-ikonja csatlakozva megkapja az `is-accent` kiemelést.
  - **Valódi takarítási zár (`src/clean_lock.py`):** külön folyamatban futó teljes képernyős `Layer.OVERLAY` + `KeyboardMode.EXCLUSIVE` zár `30 mp`-re, amely a `waybar`-t, ablakfejléceket és a teljes képernyős Androidot is blokkolja, összeomlás esetén pedig magától megszűnik.
  - **Ellenőrzés és képek:** új egység- és layer-shell tesztek (`tests/unit/test_quick_settings.py`, `tests/test-quick-settings.sh`), képernyőképek és 3× kivágások (`tests/out/v03-qs/`).

- **Sürgős Waydroid indulási javítás (`src/android.py`, `tests/test-android-b4.sh`):**
  - Az éles `/var/lib/waydroid/waydroid.cfg`-ben a kis- és nagybetűben eltérő `ro.surface_flinger.has_HDR_display` / `has_hdr_display` kulcsok `DuplicateOptionError`-t okoztak a kisbetűs `ConfigParser` miatt (`waydroid status` és `waydroid prop` leállt, így az appok beragadtak „Android betöltése…” állapotba). A `ensure_waydroid_props()` kisbetűsen egyesíti a `waydroid.cfg` kulcsait (megtartva a pontos írásmódot a `waydroid_base.prop`-ban), a `netd_broken` helyreállító újraindítás pedig legfeljebb 1 alkalomra korlátozódik munkamenetenként (`~/.cache/pi5-touch-home/android-net.log`).

- **Android (Waydroid) stabilitás, `bindfs` közös mappa, bloatware-takarítás és Appváltó Android-ikonok (`packages.txt`, `config.sh`, `android.sh`, `src/android.py`, `src/android_sleep.py`, `src/app_switcher.py`, `src/pi5-touch-home-root`, `src/pi5-touch-home-check`, `src/pi5-touch-home-uninstall`):**
  - **Hálózat és alvás utáni kapcsolat (`waydroid-net-heal`, `android_sleep.py`, `config.sh`, `android.sh`):** perzisztens `net.ipv4.ip_forward=1` (`99-pi5-touch-home-waydroid.conf`), `waydroid-container.service.d/10-pi5-touch-home.conf` (`ExecStop` `lxc-unfreeze`), aktív UFW esetén `waydroid0` szabályok, ébresztéskori (`FROZEN → RUNNING`) háttérszálas DHCP/útvonal-helyreállítás, leállt `netd` vagy hiányzó `default` route automatikus javítása és újraindítása, valamint `start-session` leállási felolvasztó/leállító védelem.
  - **Play Áruház és stabilitás (`src/android.py`, `src/pi5-touch-home-root`):** `has_wide_color_display` / `use_color_management` / `has_HDR_display` `false`-ra állítva (SurfaceFlinger WCG `SIGABRT` ellen), `captive_portal_mode 0`, automatikus idő/időzóna + host időzóna szinkron (`persist.sys.timezone`), és az egyablakos `Waydroid` ablak védelme ablakcserekor.
  - **Közös mappa (`packages.txt`):** a `bindfs` csomag alaptelepítésként felvéve, így idmap nélküli kernelen is automatikusan működik a `~/Könyvtár` megosztás friss telepítésen és frissítés után.
  - **Bloatware-takarítás (`src/android.py`, `src/pi5-touch-home-root`):** 33 felesleges gyári/háttércsomag tiltása és azonnali leállítása (`am force-stop`), köztük az ANR-ező `com.google.android.projection.gearhead` (Android Auto), `apps.turbo`, `dynsystem`, `android.as`, `seedvault`, `waydroidupdater` és nyomtatási/mentési szolgáltatások.
  - **Appváltó Android-ikonok (`src/app_switcher.py`):** `resolve_android_package` + `synthetic_tile_for_entry` (`type: "android"`, `MIN_ANDROID_RASTER_PX = 48`) mind a `waydroid.*` többablakos, mind az egyablakos `Waydroid` (+ `android_active_pkg`) ablakoknál valódi Waydroid-ikont ad földgömb helyett.
  - **Ellenőrzés:** helyi `run-static.sh` (3 OK, 0 HIBA, 1 kihagyva, `201` unittest) és Pi homokozó (`run-static.sh` 3 OK / 0 HIBA, `test-android-b4.sh` 47 OK / 0 HIBA, `test-android-nav.sh` 11 OK / 0 HIBA, `test-root-safety.sh` 130 OK / 0 HIBA).

- **v0.3 – Ablakkezelés érintésre, 2. lépcső: osztó és kártyás Appváltó (`src/splitter.py`, `src/app_switcher.py`, `src/design.py`, `src/display.py`, `config.sh`, `src/toplevels.py`, `src/fullscreen_watch.py`, `src/launcher.py`):**
  - **Osztott nézet:** a `▭` gomb (és az ablakmenü *Osztott nézet* pontja) a két legutóbbi ablakot egymás mellé teszi, köztük `24 dp`-s fogantyúval; húzásra `30 / 50 / 70 %`-ra pattan, duplakoppra a két oldal helyet cserél. Harmadik app előtérbe kerülésekor, teljes méretnél vagy egy ablak bezárásakor az osztó eltűnik.
  - **Kártyás Appváltó:** teljes szélességű alsó panel ikonos színkártyákkal, RAM-sávval és appankénti memóriával (Linux-appoknál), koppintás = előtérbe, felfelé söprés = bezárás, hosszú nyomás = app újraindítása megerősítéssel, `Mind bezárása` második koppintásra.
  - **Javítás:** az automatikus teljes képernyő nem kapcsol be tévesen Android-app indulásakor (a Waydroidban nincs státuszsáv, ezért az induló „teljes képernyő” jelzést figyelmen kívül hagyjuk, csak a valódi átváltást követjük); labwc téma `menu.width.max` hiba megszűnt.
  - **Ellenőrzés:** `tests/test-wm.sh` 152 OK (720p / 1080p × Világos / Sötét), 200 unittest, `test-android-b4.sh` és `test-android-nav.sh` zöld; képek és 3× kivágások: `tests/out/v03p/`.

- **v0.3 – Ablakkezelés érintésre, 1. lépcső: ablakfejléc és valódi teljes képernyő (`src/design.py`, `src/display.py`, `config.sh`, `src/fullscreen_watch.py`, `src/waydroid_input.py`, `src/pi5-touch-home-root`, `src/nav.py`, `src/toplevels.py`, `src/waybar_nav.py`, `src/icons/win_*.svg`, `src/icons/nav_rotate.svg`):**
  - **Saját labwc téma a dizájnrendszerből (`pi5-touch-home`):** a fejléc színei a Világos / Sötét témát és a kiemelőszínt követik (az aktív ablak fejléce a kiemelőszín lágy árnyalata), `Ubuntu Sans` félkövér címmel. Téma- vagy színváltáskor a téma újragenerálódik, és `labwc --reconfigure` fut; friss telepítésen magától elkészül.
  - **`44 dp` érintéses fejléc saját vonalas ikonokkal:** balra az app ikonja és neve, jobbra `⛶` Teljes képernyő, `▭` Félképernyő (balra, újra koppintva jobbra), `▢` Teljes méret, `_` Kicsinyítés, és a nagyobb távolsággal elválasztott `X`. A gombok `48×44 dp`-sek. Az app ikonjára koppintva kis ablakmenü nyílik. Az Android álló / fekvő váltója az alsó sávba került, feltételes gombként (csak Android-ablaknál látszik). Minden ablak teljes méretben nyílik; a húzás, a pattintás és a duplakopp megmaradt.
  - **Valódi teljes képernyő:** az Android immerzív módját (pl. YouTube-videó) a meglévő `lxc-attach` csatornán, csak Android-ablak mellett, `1,2 mp`-enként figyeli (`pi5-touch-home-root waydroid-fswatch`), és ilyenkor az ablakot labwc-szintű teljes képernyőre teszi: nincs fejléc, nincs alsó sáv, nincs átméretezés. Kilépés felső szélről lehúzással, alsó szélről felhúzással vagy a Vissza gombbal. Kézi kilépés után nem ugrik vissza magától; az F11 és a kézi `⛶` minden ablakon működik.
  - **Ellenőrzés:** új fej nélküli ablakkezelő-teszt (`tests/test-wm.sh`, `tests/wm_drive.py`, `tests/wm_demo_win.py`: a valódi gombokra kattint virtuális egérrel, 132 ellenőrzés 720p / 1080p × Világos / Sötét), `tests/unit/test_wm.py` (189 unittest), a Pi homokozó tesztjei zöldek, a figyelők üresjáratban 0 tick CPU-t használnak. Képek és 3× fejléc-kivágások: `tests/out/v03p/`.

- **v0.3 – Alsó navigációs sáv finomítása (`src/design.py`, `src/display.py`, `src/settings_frame.py`, `src/app_switcher.py`, `src/icons/nav_home.svg`):**
  - **Csak ikonok, nagyobb érintési felület és buboréksúgó:** az alsó `waybar` `56 dp` magas lett, a gombok felirat nélkül `28 dp`-s saját vonalas ikonokkal és `68×52 dp` érintési felülettel jelennek meg (fölé húzásra / hosszú nyomásra stílusos buboréksúgóval); a `Kezdőlap` új, körvonalas házikó (`nav_home.svg`) ikont kapott, ami egyértelműen megkülönböztethető az `Összes app` és az `Otthon` ikonjától.
  - **Választható elrendezés (*Beállítások › Megjelenés › Navigációs gombok helye*):** `Bal` (alapértelmezett) / `Közép` / `Jobb` (`display.nav_align`); a 4 navigációs gomb a választott oldalra kerül, a `Bezárás` + `Gyorsbeállítások` pedig az ellenkező szélre (középső állásban jobbra). Váltáskor `display.sync_waybar_style()` azonnal újragenerálja a `config.jsonc` + `style.css` fájlokat és `SIGUSR2`-vel újratölti a `waybar`-t; friss telepítésen (`config.sh`) is működik.
  - **Alulról nyíló Appváltó (`src/app_switcher.py`, `src/design.py`):** a `Futó alkalmazások` panel közvetlenül az alsó sáv fölött, az `Appváltó` gombhoz igazítva (`START` / `CENTER` / `END`) és `160 ms` felcsúszó animációval nyílik meg.
  - **Ellenőrzés:** `tests/unit/test_design.py`, `test_templates.py`, `test_waybar_nav.py` (169 unittest), Pi homokozó tesztek (`run-static.sh`, `test-android-nav.sh`, `test-android-b4.sh`, `test-tiles-save.sh`, `test-press-state.sh`), valamint 720p/1080p képernyőképek és 3× nagyítások mindhárom elrendezésre (`tests/out/v03o/`).

- **v0.3 – Alsó navigációs sáv (waybar) és ideiglenes Appváltó:**
  - **Újratervezett alsó sáv (`src/design.py`, `src/display.py`, `config.sh`, `src/icons/nav_*.svg`):** `62 dp` magas sáv `56 dp` magas (`≥ 56 dp`) saját vonalas SVG ikon + felirat gombokkal: bal/közép `Vissza`, `Kezdőlap`, `Appváltó`, `Billentyűzet`, jobbra a csak aktív ablaknál látszó, finom semleges színű `Bezárás` és a `Gyorsbeállítások` gomb (egyelőre a meglévő hangerő-gyorspanelt nyitja). A régi `wlr/taskbar` szöveges ablaklista megszűnt, helyét az `Appváltó` vette át; a `labwc` ablakfejléc érintetlen maradt.
  - **Téma- és kiemelőszín-követés (`src/design.py`, `src/display.py`, `src/launcher.py`):** a `waybar` CSS-e és az előszínezett SVG-k követik a `Világos` / `Sötét` / `Automatikus` témát és a 3 kiemelőszínt (`sage`, `slate_blue`, `teal`), téma- vagy színváltáskor `SIGUSR2`-vel azonnal újratöltve; az aktív `Kezdőlap` (és nyitott `Appváltó`) gomb kiemelőszínű kapszulát kap.
  - **Valósidejű ablakfigyelő és lecserélhető Appváltó (`src/toplevels.py`, `src/waybar_nav.py`, `src/app_switcher.py`):** `zwlr_foreign_toplevel_manager_v1` alapú, 0% üresjárati CPU-s figyelő váltotta a pollingos `close-visible.sh`-t, az ideiglenes `Appváltó` pedig moduláris ablaklistát ad ikonnal, címmel, előtérbe hozással és `×` bezárással.
  - **Ellenőrzés:** `tests/unit/test_design.py`, `test_templates.py`, `test_waybar_nav.py` (168 teszt), 6 Pi homokozó teszt (`run-static.sh`, `test-android-nav.sh`, `test-android-b4.sh`, `test-trial.sh`, `test-tiles-save.sh`, `test-press-state.sh`), valamint 720p/1080p képernyőképek és 3× nagyítások (`tests/out/v03n/`).

- **v0.3 Kezdőlap – hangerő gyorspanel (A változat):**
  - **Üveg gyorspanel a felső sáv alatt (`src/volume_popover.py`, `src/design.py`, `src/ds.py`, `src/launcher.py`):** a felső sáv hangszóró-ikonjára koppintva (`160 ms` animációval) `340 dp` széles áttetsző `ds.GlassCard` panel nyílik alatta (`ds-vol-wrap`, `ds-vol-level`, `ds-vol-mute`), hosszú nyomásra pedig a *Beállítások › Hang* oldalra ugrik. A felső sáv hangszóró-ikonja élőben követi a hangerőszintet (`hang_low` / `hang_1` / `hang`) és a némítást (`hang_mute`).
  - **Érintésbarát csúszka, némítás és kimenetjelzés (`src/volume_popover.py`, `src/audio.py`, `src/ds.py`):** `48 dp` magas, 5%-os léptékű főzőlap-csúszka (`18/36 dp` kerekített szegmensek, `on_drag_state` jelzéssel), táblázatos (`tnum`) százalék / `Néma` kijelzés, `Némítás` / `Némítás feloldása` gomb (`.is-muted` kiemeléssel) és az aktuális hangkimenet neve (`audio.active_output_label`: csatlakoztatott Bluetooth eszköznév vagy `Kijelző (HDMI)`). Bezárul mellé koppintásra, a dokk `← Vissza` / `Esc` gombra, oldalváltáskor és `5 mp` tétlenség után (húzás közben szünetelve).
  - **Akadásmentes aszinkron PipeWire-vezérlés (`src/volume_popover.py`, `src/settings_sound.py`):** `VolumeThrottler` (`80 ms` leading + trailing összevonás) és egyszálas `AsyncWpctlRunner` (`wpctl set-volume` / `wpctl set-mute` összevonással, billentyűhang nélkül). Külső hangerő-/kimenetváltozásnál (Beállítások › Hang, Bluetooth, `AudioMonitor`) szinkronban frissül, a `speaker.py` bemondás közbeni `sink-input` halkítását érintetlenül hagyja.
  - **Csomagolás és tesztek:** `volume_popover.py` regisztrálva (`config.sh`, `src/pi5-touch-home-check`, `tests/upload.sh`), valamint új `tests/unit/test_volume_popover.py` egységtesztek.

- **v0.3 felület – élesben talált hibák javítása (dokk, Android-ikonok, helyi webapp, kereső):**
  - **Fix magasságú dokk és Összes app csempék (`src/design.py`, `src/tiles.py`, `src/apps_page.py`, `src/launcher.py`, `src/running_apps.py`):** megszűnt a név alatti „…” szövegsor és a csempék mögötti zöld/piros háttérfolt. Az ikon és a név között előre lefoglalt `6 dp`-s helyen kiemelőszínű futó pötty jelenik meg a `wlrctl toplevel list` alapján; indításkor kizárólag az ikonkeret pulzál és belül forog a `Gtk.Spinner`, hiba esetén pedig rövid (4 mp) ikonon belüli `launch_err.svg` jelzés látszik. A dokk és minden elem mérete alap, induló, futó és hibás állapotban `PTH_TEST_BOUNDS`-szal igazoltan pixelre azonos.
  - **Valódi Android-ikonok és „Android beállítások” (`src/android.py`, `src/app_icons.py`, `src/tiles.py`, `src/apps_page.py`, `src/settings_home.py`):** a Waydroid 72×72 px-es app-ikonjai (`waydroid.<pkg>.desktop` `[Desktop Entry] Icon=` és `~/.local/share/waydroid/data/icons/*.png`, `>= 48 px` küszöbbel) átmennek a közös kompozitoron; a `com.android.settings` megjelenített neve `Android beállítások`.
  - **Helyi webapp favicon-lekérés (`src/settings.py`, `src/app_icons.py`):** `.local`, privát IP és `localhost` címeknél közvetlenül a szerverről (`manifest.json`, `apple-touch-icon`, `/static/icons/favicon-192x192.png` stb.) próbálkozik Google favicon-szolgáltatás nélkül, `2 mp` időkorláttal és 5 perces hiba-gyorsítótárral.
  - **Összes app keresőmező (`src/apps_page.py`):** a szűrőgombok melletti keresőmező minden szűrőnél látható és fixen a jobb szélen marad, együtt működve a kategóriaszűrőkkel.

- **v0.3 felület – Összes app javítókör és egységes `ds.Modal` párbeszédablakok:**
  - Egységes lekerekített (`18 dp`) üveg párbeszédablak (`ds.Modal`, `src/design.py`, `src/ds.py`): elsötétített háttér, normál `Ubuntu Sans` tipográfia (`.mono` és csupa nagybetűs feliratok nélkül), `ds.button` műveletgombok, `160 ms` megjelenési animáció (`MOTION["modal"]`). Lecserélve mindhárom régi elem: bekapcsoló/módváltó menü (`PowerMenu`, `src/power_menu.py`), hosszú nyomás műveleti menü (`TileContextMenu`, `src/tiles.py`) és a felbontásváltás megerősítő ablaka (`Launcher._build_ask`, `src/launcher.py`), a holt régi modal/ask CSS-szabályok törlésével.
  - `Összes app` finomítások (`src/apps_page.py`, `src/design.py`, `src/wallpaper.py`): magyar összetett/szótag alapú szóelválasztás (`format_app_label`, pl. `Dokumentum-\nmegjelenítő`), egysoros kiegyensúlyozott fejléc kerekített (`entry.ds-apps-search`) keresővel, sűrű 7–8 oszlopos `60 dp`-s rács, átlátszóbb világos háttérkép-kezelés (`GLASS_TINT["light"]` α = `0,64` + enyhe élénkítés), felesleges alcím eltávolítása és `14 dp` találatszámláló kizárólag aktív keresés/szűrés közben.
  - Ikonkompozitor (`src/app_icons.py`, `src/tiles.py`): a `chrome-*.desktop` webalkalmazások nem kapnak tévesen böngésző-ikont; hiányzó webes favicon esetén a névből képzett harmonizáló hátterű fehér földgömb (`.is-wg-0..7`) jelenik meg (élesben a favicon-letöltés marad elsődleges); a kerekített sarkú/sötét ablak- és asztali ikonok (`Konzol`, `Számológép`, `mpv`) egységes világos semleges keretre (`#e0e7ee`) kerülnek sötétbe olvadás, vágási csík és véletlenszerű halvány pasztell háttér nélkül.
- **v0.3 felület – Összes app oldal és kör-logó javítás:**
  - Új `Összes app` felület (`src/apps_page.py`, `src/design.py`, `src/ds.py`): elmosott háttérkép-vászon (`WallpaperView(use_blur=True)`), felső keresőmező azonnali, ékezetmentes szűréssel (pl. `idojaras` → `Időjárás`), `Mind / Linux / Android / Web` szűrők (`Gio.AppInfo` alapján), hivatalos magyar ábécérend (`hungarian_sort_key`), egységes `76 dp`-s adaptív ikonrács két soros nevekkel, barátságos üres találati nézettel, `.launching` / `.launch-err` indítással és hosszú nyomás menüvel (`Kezdőlapra` / `Eltávolítás a kezdőlapról`).
  - Egyszínű körben ülő logók (pl. Receptek / Nosalty) teljes keretet kitöltő kompozitálása és apró színes részletek szűrése (`app_icons.py`), valamint a hosszú nyomásos felugró panel pontos függőleges középre igazítása (`tiles.py`).
- **v0.3 felület – Kezdőlap app-ikonok javítása:**
  - Egységes adaptív ikonkompozitor (`src/app_icons.py`) és `>= 96 px` minőségi kapu (a 32–76 px-es webes faviconok nagyítása megszűnt, helyettük beépített vagy semleges ikon jelenik meg). Kerek és átlátszó szélű logók látható tartalmi keretre vágva, ~65%-os méretben pontosan középre igazítva jelennek meg a fő színükből képzett lágy (vagy kontrasztos mély) háttéren – fehér matricahatás és fakó/kilógó Chromium ikon nélkül.
  - 8 beépített egységes app-ikon (`Google Naptár`, `Google Térkép`, `YouTube Music`, `Jegyzettömb`, `Rádió`, `Időjárás`, `Hírek`, `Böngésző` – URL/app-id alapján elsőbbséggel a közös domainikonokkal szemben), valamint tömör kiemelőszínű `Összes app` keret középre igazított fehér 3×3 pöttyráccsal (`app_dots.svg`).
  - Kézi „Ikon cseréje” választó a **Beállítások › Kezdőlap › Csempe** szerkesztőben (`Alapértelmezett`, beépített ikonok, illetve saját kép `~/Könyvtár/Képek` alól, gyorsítótárazva a csempe `icon` mezőjében), valamint egységes `Gtk.Image` + felső-alapvonalas dokk-igazítás.
- **v0.3 felület – Kezdőlap javítókör:**
  - Egységes iPad-stílusú kerekített app-ikonkeretek (`64 / 56 / 48 dp` app-számtól függően, pixelpontos méretezés `GdkPixbuf`-fal), átlátszó szélű ikonokhoz egységes fehér alátét és belső margó, monogramok kivezetése (semleges `webapp_fallback.svg` hálózati/hiányzó ikon esetére) és kétsoros app-nevek vágás nélkül.
  - Webes alkalmazások valódi márkaikonjainak feloldása (`src/app_icons.py`): előbb a Chromium / `tiles-sync` PNG-k, majd aszinkron HTML (`apple-touch-icon`, `icon`), Web Manifest és Google favicon gyorsítótárazással (`~/.cache/pi5-touch-home/app-icons/`).
  - Vízszintesen középre zárt dokk (az időjáráskártya elrejtésekor is), alsó élre hozott óra és dátum (a duplikált időjárássor törölve), valamint az üvegkártyák felső felesleges margójának eltüntetése.
  - Állapotjelző felső sáv ikonok saját SVG-kből (`wifi_off`, `wifi_0..3`, `hang_mute`, `hang_low`, `hang_1`, illetve kiemelt `bluetooth`), évszakhoz és `sun_events`-hez igazított teszt-időjárás, valamint javított Megjelenés › Kiemelőszín színminták kijelölt állapotban is.
- **v0.3 felület – Kezdőlap újratervezése (tablet-elrendezés, 1. lépcső):**
  - Teljes képernyős háttérkép és előre elmosott üvegkártya-gyorsítótár (`src/wallpaper.py`,
    `ds.WallpaperView`, `ds.GlassCard`, `python3-pil` a `packages.txt`-ben): 4 kódból rajzolt
    beépített háttér (`Reggeli pára`, `Erdei csend`, `Esti öböl`, `Naplemente`) és saját fotók
    `~/Könyvtár/Képek` alól, olvashatósági sötétítő réteggel. Kiválasztó és 16:9 előnézet:
    **Beállítások › Megjelenés**.
  - Időjárás-modul (`src/weather.py`): kulcs nélküli Open-Meteo lekérés a *Hely és idő*
    koordinátáira 30 perces lemezes gyorsítótárral, magyar WMO állapotokkal, saját vonalas
    időjárás- és vezérlőikonokkal (`src/icons/weather_*.svg`, `bluetooth.svg`, `beallitasok.svg`,
    `power.svg`). Net és gyorsítótár nélkül hibamentesen rejtőzik el.
  - Tablet-elrendezés (`src/launcher.py`, `src/tiles.py`, `src/design.py`): bal oldalon `144 dp`
    óra + dátum + egysoros időjárás; jobb oldalon Időjárás (most, következő órák, 3 nap,
    napkelte/napnyugta – kiváltotta a régi napsávot) és Időzítő üvegkártya (minden funkció
    megmaradt); alul áttetsző kerekített app-dokk valódi app-ikonokkal (`1–12` app + `Összes app`);
    felül minimalista ikonsáv (WiFi, Bluetooth, Hang, Beállítások frissítés-pöttyökkel, Bekapcsoló),
    a technikai adatok (táp, CPU, RAM, hő) lekerültek a Rendszer / Névjegy oldalakra.

- **v0.3 felület – Kezdőlap a dizájnrendszerben (1. lépcső) és két javítás:**
  - `docs/DESIGN.md` 9. fejezet: az új Kezdőlap, a két paneles Összes app és a kompaktabb alsó
    dokk (waybar) terve `1280×720`-as alapra.
  - Új Kezdőlap (`src/design.py`, `src/launcher.py`, `src/tiles.py`): mondatkezdő, monospace
    nélküli állapotsor (`44 dp` elemekkel, frissítés-pöttyökkel, VNC jelzővel), sűrűbb
    konyhai óra (`168 dp`) és főzőlap-időzítő (`68 dp` presetek, `96 dp` futó visszaszámláló),
    `44 dp` napfénysáv és kompaktabb szögletes csempesor (`112 dp` 1 sorban, `68 dp` 2 sorban,
    `kezdolap.svg` ikon az `Összes` csempén, `.launching` pulzálás és hosszú nyomás menü).
    `Automatikus` módban az élő égboltot követi szürkületi kontraszttal, `Világos` / `Sötét`
    módban és mindhárom kiemelőszínnel a dizájnrendszer palettáját használja.
  - **Hálózat összefoglaló:** a bal kategóriasáv, a kezdőlap állapotsora és a Hálózat / WiFi
    oldal ugyanabból a közös WiFi-állapotból és `netops` feldolgozóból dolgozik (`set_wifi_state`),
    így nem mondanak ellent egymásnak.
  - **Első indítás varázsló 5. lépés:** barátságos, nem technikai tápmagyarázat; a
    `config.txt (usb_max_current_enable=1 …)` részlet külön apró, monospace sorba került, így
    az `=1` is tisztán olvasható.

- **v0.3 felület – javítókör (aloldal-fejléc és első indítás varázsló):**
  - Az aloldalak fejlécéből kikerült a fölösleges vissza gomb („← Hálózat”, „← Kijelző” stb.,
    `ds.Page` és `design.py` `.ds-back` törölve); csak az aloldal címe látszik, a visszalépést
    továbbra is az alsó sáv „← Vissza” gombja (és az Esc, vagy az aktív kategória újabb
    megérintése) végzi. `docs/DESIGN.md` frissítve.
  - Első indítás varázsló (`src/first_run.py`): egységes lépésszámláló („N. lépés, összesen 5”);
    elkülönített gombsáv (`.ds-foot`: sorlemez-háttér és 1 dp-es felső elválasztó a
    `design.py`-ból), így a görgethető tartalom mindig a gombsáv fölött ér véget; a WiFi-lépés
    hálózatlistája saját görgethető kártyába (`.ds-plate-scroll`) került, a jelszómező pedig
    felül nyílik meg, így a lista teteje nem csúszik le és a kártyán belül görgethető.
- **v0.3 felület, 1. lépcső – dizájnrendszer és két paneles Beállítások:** új `src/design.py`
  (tokenek, világos / sötét paletta, CSS) és `src/ds.py` (listasor, kapcsoló, főzőlap-csúszka,
  választó, rádió, gomb, aloldal-fejléc), leírás: `docs/DESIGN.md`. A Beállítások két paneles lett
  (`src/settings_frame.py`): bal oldalon mindig a kategóriasáv élő összefoglalóval, jobbra a
  kategória; a Kijelző (felbontás aloldallal, felületméret, animációk, tisztítás) és az új
  Megjelenés (téma: Világos / Sötét / Automatikus napkelte–napnyugta szerint, kiemelőszín) már az
  új rendszerben készült, a többi kategória egyelőre a régi oldalakat nyitja meg. A régi főlista
  „Régi Beállítások nézet”-ként elérhető marad. Új beállítások: `display.theme`, `display.accent`.
- **v0.3 felület, 1. lépcső javítása:** a kategóriasáv saját, vonalas ikonkészletet kapott
  (`src/icons/`, MIT), az ikonok a témával és a kiemelőszínnel együtt színeződnek, 720p-n és
  FullHD-n is élesek. A kiválasztott kategória halvány kiemelőszínű foltot, bal oldali csíkot és
  színes ikont kap (nem olvad bele a tartalomba). Mértékkel kerekebb sarkok, több tér a szakaszok
  között, nagyobb szürke magyarázó sorok (16 dp) és menü-összefoglalók (15 dp); a tartalom kitölti
  a jobb panelt. A Frissítési gyakoriság a valódi értéket mutatja (pl. 60 Hz), vagy rejtve marad;
  a Tényleges méretarány a Fejlesztőibe került; a sáv tetejéről kikerült a második vissza gomb
  (a dokk „← Vissza” előbb az aloldalról lép vissza).
- **v0.3 felület, 2. lépcső, A kör – Hálózat, Hang, Kezdőlap, Android az új rendszerben:**
  négy új modul (`src/settings_net.py`, `settings_sound.py`, `settings_home.py`,
  `settings_android.py`) és a GTK nélküli `src/netops.py` (nmcli / bluetoothctl feldolgozás,
  unittest: `tests/unit/test_netops.py`). Hálózat › WiFi: lista jelszint-szegmensekkel, jelszó a
  jobb panelben magyar képernyő-billentyűzettel, mentett hálózat részletei, **új: hálózat
  elfelejtése**. Hálózat › Bluetooth: keresés, párosítás, csatlakozás, leválasztás, **új:
  eszköz eltávolítása**. Hang: hangerő főzőlap-csúszkán (5%-os fokozat) és Némítás kapcsoló,
  kimenet rádiólistán, automatikus BT-váltás, billentyűhang. Kezdőlap: csempék ↑ / ↓ sorrenddel,
  szerkesztő aloldal, törlés megerősítéssel, Home Assistant címe. Android: állapot és indítás /
  ébresztés / leállítás, automatikus indítás, alvás, képsűrűség, appankénti Fekvő / Álló, közös
  mappa, **gyári appok kapcsolói mindkét irányba**. Keresés és csatlakozás háttérszálon, forgó
  jellel. A kategóriasáv a kiválasztott elemet mindig látható helyre görgeti; a kezdőlap WIFI és
  HANGSZÓRÓ gombja az új aloldalakat nyitja. Új elemek: `entry`, `Meter`, `ConfirmButton`,
  fejléc-folyamatjelző. A régi oldalak a „Régi Beállítások nézet” miatt még megvannak.
- **v0.3 felület, 2. lépcső, B kör – minden kategória az új rendszerben, a régi nézet megszűnt
  (v0.3 előkészítés):** Szolgáltatások (`src/settings_services.py`): Bemondások (token
  opcionális), Fájlmegosztás SMB-jelszóval (legalább 8 karakter, számlálóval), SSH 10 perces
  párosítással (30 szegmenses visszaszámláló), Távoli képernyő (követi az SSH-t, jelszót nem
  kap); a biztonsági viselkedés változatlan, a sáv a lap élő állapotát mutatja. Hely és idő
  (`src/settings_place.py`, GTK nélküli segédek: `src/locate.py`, unittest:
  `tests/unit/test_locate.py`): hely IP alapján / Home Assistantból / kézzel vagy gyorsválasztóval,
  az időzóna csak itt állítható, a nap ma 24 szegmensen (napkelte, napnyugta). Rendszer
  (`src/settings_system.py`): Frissítés aloldal (stabil / dev csatorna, Újratelepítés),
  ventilátor, Órajel aloldal próbával, táp, Névjegy (verzió, hőmérséklet, tárhely, uptime),
  GNOME; az `usb_max_current_enable=1` kezelése nem változott. Fejlesztői (`src/settings_dev.py`,
  csak fejlesztői módban): Tényleges méretarány, feszültség, hibanapló, SSD-sebesség, terhelés,
  indulási részletek. Az első indítás varázsló a dizájnrendszerben készült újra: bal oldali
  lépéssáv főzőlap-szegmensekkel és összefoglalókkal, a témát követi, a WiFi-jelszó a lépésen
  belül kérhető, a mezők a képernyő-billentyűzet fölé gördülnek; a mentés logikája változatlan.
  Törölve: `src/settings_ui.py`, a `services_ui.py` felülete (a háttérlogika marad), a launcher
  régi WiFi / Bluetooth / jelszó / órajel oldalai, a hídlapok és a „Régi Beállítások nézet”;
  a régi tesztoldalnevek (`PTH_DEMO_PAGE=system`, `about`, `svc_ssh` …) az új útvonalra
  mutatnak. Funkcióellenőrző lista: `docs/DESIGN.md` 7. fejezet. Apró javítások: a Hang
  összefoglalója nem mutat „–”-t, ha a hangerő épp nem olvasható; a Hálózat az aktív kapcsolatot
  közvetlenül kérdezi le.
- **Önálló GTK alap appok (GNOME nélkül):** `nautilus` + `gvfs-backends`, `loupe`, `papers`,
  `gnome-text-editor`, `gnome-calculator`, `gnome-console` (`kgx`) bekerült a `packages.txt`-be
  (`# keep`). A `setup.sh` és `config.sh` GNOME nélküli rendszeren `xdg-desktop-portal-gnome-`
  kizárással telepíti a `nautilus`-t, így egyik csomag sem húzza be a `gnome-shell`, `gdm3`,
  `ubuntu-desktop` vagy `firefox` csomagokat. Az `src/mime_defaults.py` beállítja az
  alapértelmezett társításokat (`inode/directory` → Nautilus, kép → Loupe, PDF → Papers,
  szöveg → Text Editor, videó → `mpv`), az `app_filter.py` pedig láthatóan tartja a `Konzol`-t is.
- **Magyar Android és rejtett Android Fájlok:** az Android rendszernyelve friss telepítésen és
  meglévőn is `hu-HU` (`persist.sys.locale=hu-HU` + `system_locales=hu-HU` az `android-tune`-ban).
  Az Android Files (`com.android.documentsui`) rejtve marad az Összes appból és a csempeválasztóból
  (a Linuxos Fájlok a fő fájlkezelő), de engedélyezve marad az Android appok fájlválasztójához.
- **Alap felbontás (1280×720):** friss telepítésnél (`display.json` nélkül) a `display.py` és a
  beállítások `1280×720` @ 60 Hz-ről indulnak (a FullHD továbbra is választható), a meglévő
  `display.json` felhasználói beállítása érintetlen marad.
- **GNOME kihagyása alapból:** az `ubuntu-desktop-minimal` kikerült a `packages.txt`-ből, helyette
  csak a saját felülethez, a Chromiumhoz (portál/fájlválasztó, keyring, gvfs, betűtípusok) és a
  squeekboardhoz (dconf/gsettings, polkit, xkb) szükséges csomagok települnek. A GNOME opcionálisan a
  `setup.sh --with-desktop` kapcsolóval kérhető; nélküle az Asztal (GNOME) váltó nem jelenik meg és
  semmi nem hivatkozik `gnome-session`-re. Meglévő telepítésen a frissítő nem törli a GNOME-ot; a
  `dm-guard`, a `check` és az `uninstall` GNOME nélkül is működik.
- **Első indítás – 1. lépés:** kikerült a duplikált „Időzóna városa (offline)” gomb és a státuszsor
  ismétlődő „Időzóna: …” felirata, így az időzóna egyetlen helyen szerepel.
- **Magyar képernyő-billentyűzet:** a `squeekboard` `url`, `email` és `terminal` cél-nézetei is
  megkapták a magyar QWERTZ kiosztást (hogy pl. a Chromium címsorban és URL-mezőkben se essen vissza
  angol `us`-ra), a felhasználói dconf `input-sources` ág szinkronban tisztul, a `labwc` pedig
  `XKB_DEFAULT_LAYOUT=hu`-val indul.
- **Összes app és Android:** közös szűrő (`src/app_filter.py`) rejti el a rendszereszközöket, a
  Firefoxot, a `Waydroid.desktop`-ot és a letiltott gyári Android appokat (12 app, köztük a
  Számológép és a Galéria is); a Play Áruház, az Android Beállítások és a Fájlok látható marad, a
  `sync-desktops` pedig a Linux `.desktop` fájlok `NoDisplay` jelzőjét is azonnal szinkronizálja.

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
