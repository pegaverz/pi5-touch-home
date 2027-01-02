# Pi5 Touch Home – dizájnrendszer (v0.3)

Kód: [`src/design.py`](../src/design.py) (tokenek, paletták, téma, CSS – GTK nélkül is importálható),
[`src/ds.py`](../src/ds.py) (GTK-elemek), mintaoldal: [`src/settings_frame.py`](../src/settings_frame.py).
Tesztek: [`tests/unit/test_design.py`](../tests/unit/test_design.py).

## 1. Irány

Egy 15,6"-es konyhai érintőkijelző, amit ujjal, gyakran félig odafigyelve, menet közben kezelnek. A
felületnek nem telefonosnak, hanem a konyha egy berendezésének kell hatnia. Ezért a saját
kezdőlapjából építkezik, nem egy általános beállításkészletből.

**Ami megmaradt a kezdőlapról (ez a rendszer gyökere):**

- **Semleges, sík alap.** A felület szürke, a táj és a szín a Kezdőlapé és a tartalomé. Az alap nem igazodik a háttérképhez
  vagy a widgethez, kékes árnyalata, derengése és színátmenete nincs.
- **Lapos blokkok, 1 dp-es résekkel**, mint a kezdőlap időzítő-rácsa és csempesora. Nincs árnyék,
  nincs színátmenet, nincs elmosás. A szakaszok (sorlemezek) külső sarka mértékkel kerekített.
- **Ubuntu Sans Condensed Bold** a címekhez, ugyanaz a hang, mint az óráé és a csempéké. A
  törzsszöveg Ubuntu Sans (változó betűtípus, a `fonts-ubuntu` csomagból, új függőség nélkül).

**Két új motívum, mindkettő a konyhából:**

1. **Ami aktív, az ki van töltve** a kiemelőszínnel: a kiválasztott kategória, a kapcsoló, a gomb, a választó és a csúszka is,
   rajta világos vagy sötét szöveggel. Külön csík, folt vagy fény nincs.
2. **Tömb-csúszka** (`ds.Slider`). A hangerő, a fényerő, a ventilátor egyetlen nagy tömb: a bal oldala az értékig kitöltött, a
   név és a szám rajta áll. Bárhol megfogható, kis fogantyút nem kell eltalálni.

**Amit elvetettem (az „első, mindenkinek ezt adnám” ötlet):** a GNOME / Android / iPadOS
beállítások mintája egy az egyben: lekerekített kártyák egyforma lágy árnyékkal, pirula alakú
kapcsolók, csupa nagybetűs szakaszcímek, átvett ikontéma. Elvetettem még a sötét sávot egyetlen
élénk kiemelőszínnel (a második leggyakoribb válasz).

**Ikonok (1. lépcső javítása):** saját, a tárolóban lévő vonalas készlet (`src/icons/`, MIT, lásd
`src/icons/LICENSE.md`), nem átvett ikontéma. Ahol lehetett, a ház saját tárgyát rajzolja: a
Kezdőlap ikonja a kezdőképernyő csempesora (két kicsi, egy széles), a Hely és időé napkelte a
horizonton (a hely adja a napkelte idejét, abból jön az Automatikus téma), a Megjelenésé félig
telt korong. 24-es rács, 2 egységnyi vonal, lekerekített végek, egy szín.

**Saroklekerekítés hierarchia szerint, mértékkel:** a nagy felületek (sáv, lap) a képernyő széléig
érnek, szögletesek; a szakasz (sorlemez) és a kiválasztott kategória 10 dp; amit ujjal megnyomsz
(gomb, kapcsoló, választó) 8 dp, a benne ülő elem (választó opció, kapcsológomb) 6 dp; a rádió, a
jelzőcsík és az állapotpötty kerek.

## 2. Alapelvek

1. **Egy oldal, egy kérdés.** A kategória lapja egy kérdésre felel (pl. „mekkora és milyen éles a
   kép?”); ami ritka vagy részletes, aloldalra kerül.
2. **Az érték látszik, mielőtt megnyitod.** A sáv minden kategóriája élő összefoglalót mutat
   (pl. „1280×720, Normál méret”), a sor jobb oldalán az aktuális érték áll.
3. **Az egész sor a gomb.** Kapcsoló, aloldal és rádió esetén a teljes ≥ 56 dp magas sor
   koppintható, nem csak a kis jelölő.
4. **Mondatkezdő magyar szöveg**, csupa nagybetű és monospace nélkül (a monospace csak gépi
   szövegnek jár: parancs, IP, ujjlenyomat). Felsorolásnál vessző, nem középpont.
5. **Nincs általános „Frissítés” gomb** (CLAUDE.md 7.): a lapok maguktól frissülnek, amíg
   látszanak.
6. **60 FPS a Pi 5-ön** (lásd 8. fejezet).
7. **Konyhatávolságból is olvasható:** a szürke magyarázó sorok 16 dp-sek (a kategória-
   összefoglaló 15 dp), a halvány szöveg is ≥ 4,5:1 kontrasztú.
8. **A tartalom kitölti a jobb panelt**, üres sáv nélkül; csak a hosszú magyarázó szöveg
   sorhossza korlátos (88 karakter, `ds.text()`).
9. **Egy vissza gomb:** sem a sáv tetején, sem az aloldalak fejlécében nincs külön „←”
   visszalépő gomb; az aloldal fejlécében csak a cím áll. A visszalépést az alsó dokk
   „← Vissza” gombja (és az Esc) intézi: előbb a nyitott aloldalról a kategória gyökerére
   lép, onnan az előző oldalra (jellemzően a kezdőlapra). Az aktív kategóriára újra koppintva
   is visszaáll a gyökérre.

## 3. Tokenek

**Mértékegység: dp = képpont 1280×720-on, Normál méretnél.** A kód
`dp × UI_SCALE × 1,5`-tel számol (a launcher `UI_SCALE`-je FullHD-hoz viszonyít), így FullHD-n
ugyanakkora a fizikai méret, a négy méretfokozat pedig mindent arányosan nagyít.

### Betűméret-skála (Ubuntu Sans, ~1,15-ös arány a 18-as törzs körül)

| Szerep | Méret (dp) | Súly | Megjegyzés |
| --- | ---: | --- | --- |
| Képkeret órája | 144 | 700, keskeny | táblázatos számjegyek (`tnum`), konyhából olvasható |
| Nagy kijelzőszám | 96 | 700, keskeny | tisztítási visszaszámláló és időzítő-számláló (`tnum`) |
| Cím (kategória, aloldal) | 34 | 700, keskeny | a kezdőlap órájának hangja |
| Csúszka értéke | 26 | 700, keskeny | táblázatos számjegyek |
| Sáv címe („Beállítások”) | 24 | 700, keskeny | |
| Sor címe | 18 | 400 | |
| Kategória neve | 18 | 500 (kiválasztva 700) | |
| Sor értéke | 18 | 500 | táblázatos számjegyek (`tnum`) |
| Gomb | 17 | 600 | |
| Szakaszcím | 16 | 600 | mondatkezdő, halvány |
| Alcím, megjegyzés, állapotsor | 16 | 400 | halvány (1. lépcsőben 14 volt) |
| Kategória összefoglalója | 15 | 400 | halvány (1. lépcsőben 13 volt) |
| Appsor neve | 15 | 600 | az app rövid neve az ikon alatt (10–12 appnál `14 dp`, max. 2 sor) |
| Appsor alcíme | 13 | 400 | élő állapot (pl. Android) vagy napnevek, a legkisebb olvasható méret |

### Térköz és méretek

- Térközlépcső: 2, 4, 8, 12, 16, 20, 24, 32, 40 dp.
- Érintési cél: **min. 44 dp** (gomb, vissza, választó). Listasor: **56 dp**, alcímmel **68 dp**.
  Sávelem: 66 dp, a sáv szélétől 10 dp-re beljebb. Csúszka: 66 dp magas, az egész felülete érinthető.
- Kategóriasáv: 316 dp széles; ikon 24 dp. Lap belső margója: 36 dp oldalt, 18 dp
  felül. Szakaszok között 36 dp. A sorok a teljes panelszélességet kitöltik; a hosszú szöveg
  legfeljebb 88 karakteres sorokban tördelődik.
- Kapcsoló: 52 × 30 dp, gomb 24 dp.
- Sorok közti rés a lemezben: 1 dp (a lap színe látszik át, nem vonal).

### Sarkok és mozgás

| Token | Érték | Használat |
| --- | --- | --- |
| `surface` | 0 | sáv, lap |
| `glass` | 18 dp | áttetsző „üveg” kártya a kezdőlapon |
| `wb_btn` | 18 dp | a tartalék alsó sáv (waybar) gombjai |
| `group` | 10 dp | sorlemez külső sarkai (`:first-child` / `:last-child`, vágás nélkül), kiválasztott kategória |
| `control` | 8 dp | gomb, kapcsolósín, választó |
| `inner` / `seg` | 6 / 2 dp | választó opciója, kapcsológomb / jelszint szegmense |
| `slider` | 20 dp | csúszka, a Gyorsbeállítások gombjai |
| `round` | kör | rádió, jelzőcsík, állapotpötty |
| `page` | 200 ms | fő oldalváltás irányhelyesen: Kezdőlap ↔ Beállítások egymás mellett csúszva (`SLIDE_LEFT` / `SLIDE_RIGHT`), egyéb `CROSSFADE` |
| `category` | 160 ms áttűnés | kategóriaváltás a Beállítások jobb panelén |
| `subpage` | 190 ms | aloldal be és vissza: a két lap egymás mellett csúszik (`SLIDE_LEFT` / `SLIDE_RIGHT`), mindenhol. Az egymás fölé csúszó `OVER` / `UNDER` a GTK 4.18-ban váltásonként kb. 13 kB-ot bent hagy |
| `dim` | 880 ms | elhalványulás a kikapcsolás / újraindítás megerősítésekor (`.ds-dim-cover`, `opacity` 0 → 0,35; alatta a monitor 4 lépésben, a csúszka 40%-áig) |
| `modal` / `modal_out` | 170 / 150 ms | párbeszédpanel és bekapcsoló menü be- és kiúszása (`opacity` + `scale(0.96)`) |
| `popover` / `popover_out` | 160 / 140 ms | kezdőlapi hangerő gyorspanel (`opacity` + finom függőleges csúszás) |
| `qs` / `qs_out` | 190 / 150 ms | a Gyorsbeállítások és az Összes app panel alulról felúszása / zárása |
| `switcher` / `switcher_out` | 180 / 150 ms | Appváltó nyitása / zárása |
| `card_close` | 170 ms | Appváltó kártya-bezárás (felfelé kiúszás + elhalványulás) |
| `toast` / `toast_out` | 160 / 150 ms | rendszer-pirula (toast) beúszása / elhalványulása |
| `home_in` | 220 ms | Kezdőlap csempék és kártyák első finom megjelenése (25 ms lépcsőzéssel, egyszer) |
| `press` | 90 ms | egységes gombnyomás-effekt (gombok `scale(0.96)`, csempék `0.94`, sorok `0.99`) |
| `splash_in` / `splash_fade` | 150 / 180 ms | Egységes app-indítókép (`Layer.OVERLAY`: Linux, Chromium, webapp, Android) beúszása és elhalványulása; valódi indításnál (`launch`, `switch`) kikapcsolt animációnál is min. 500 ms, előhozásnál azonnali; Linux időkorlát 15 mp |
| `fs_transition` | 250 ms | Android teljes képernyő be-/kilépés (`fs_transition.py`, áttetsző `Layer.OVERLAY`): fix kijelzőméretű (`persist.waydroid.width/height`) Android mellett átméretezés és teljes képernyős pillanatkép nélkül csak a valódi fejléc- és dokk-csík csúszik ki felfelé/lefelé (`EASING["out"]`) az élő videó fölött; kilépéskor a még teljes képernyős videó fölé csúszik vissza, majd villanás nélkül kapcsol ki a `labwc` teljes képernyő; a biztonsági időkorlát a takarás tényleges eltűnéséig él; kikapcsolt animációnál azonnali |

Görbék (`design.EASING`): `out` = `cubic-bezier(0.22, 1, 0.36, 1)` (nyitás / beúszás), `in` = `cubic-bezier(0.4, 0, 1, 1)` (zárás / eltűnés), `in_out` = `cubic-bezier(0.4, 0, 0.2, 1)` (gombnyomás / állapotváltás). Kizárólag GPU-kompozitált tulajdonságokat (`opacity`, `transform`, `background-color`) animálunk.

A *Beállítások › Megjelenés › „Animációk”* kapcsoló (alapból BE, `display.animations`) kikapcsolva minden átmenetet 0 ms-ra és azonnali megjelenésre állít (`.no-anim`).

### Színek

Egy palettából él minden felület (`design.palette("light" | "dark")`): a launcher, az alsó sáv, az ablakfejlécek, a
szélre húzás kijelölése, a billentyűzet, az indítókép és a felugró panelek.

| Szerep | Token | Világos | Sötét |
| --- | --- | --- | --- |
| Szöveg / halvány szöveg | `fg` / `dim` | `#111416` / `#575e65` | `#f2f4f5` / `#a0a6ac` |
| Lap, ablak, bal sáv | `sheet`, `rail` | `#d3d7da` | `#0c0d0e` |
| Csempe, sorlemez | `plate` | `#f4f5f6` | `#1d2022` |
| Alsó sáv, ablakfejléc | `bar` | `#f4f5f6` | `#131516` |
| Áttetsző felület a háttéren | `GLASS` | `#f4f5f6`, 94% | `#131516`, 90% |
| Aktív, kiválasztott, bekapcsolt | `on` | a kiemelőszín | a kiemelőszín |
| Rajta a szöveg / halvány szöveg | `on_fg` / `on_dim` | a kiemelőszín párja | a kiemelőszín párja |
| Némított csúszka kitöltése | `on_mute` | az `on` 34%-a a csempén | ugyanígy |
| Figyelmeztetés | `warn` | `#ffe600`, sötét peremmel | ugyanaz |
| Veszély | `danger` | `#c0341a` | `#cc3a2a` |
| Időzítő | `coil` | `#ff5b1f` | `#ff5b1f` |

**Kiemelőszínek** (`theme.ACCENTS`, *Beállítások › Megjelenés › Kiemelés*, mentve: `display.accent`):

| Kulcs | Név | Világos: kitöltés / szöveg | Sötét: kitöltés / szöveg |
| --- | --- | --- | --- |
| `mono` (alap) | Fekete-fehér | `#15181b` / fehér | `#f2f4f5` / `#111416` |
| `bordeaux` | Bordó | `#861c2c` / fehér | `#c0405a` / fehér |
| `cobalt` | Kobalt | `#2f49f5` / fehér | `#4b62f7` / fehér |
| `petrol` | Petrol | `#0b5f66` / fehér | `#17808a` / fehér |
| `plum` | Szilva | `#5f2a78` / fehér | `#9352b5` / fehér |

- **Új szín = egy új sor** az `ACCENTS`-ben: a választó, a paletta és a tesztek onnan veszik. Ismeretlen kulcs: fekete-fehér.
- **Egy helyen dől el:** `design.use_accent(beállítások)` állítja, a `palette()` magától azzal számol; paraméterként nem jár körbe.
- **Azonnal vált** (kb. 0,1 mp), újraindítás nélkül: a launcher újratölti a CSS-t, az alsó sáv és a billentyűzet a stílusfájlját, a
  labwc a témáját. Az ablakok `accent-<kulcs>` osztálya is vált: a GTK a stílusokat az osztálynevek szerint tárolja, és a már
  felépített, de még nem látott lapokon enélkül a régi szín maradna.
- **Árnyék** csak lebegő ablak és panel alatt lehet, halk és szürke. A Gyorsbeállítások alatt nincs: ott sötétített a háttér, és az
  árnyék az első megnyitást akasztaná.
- **A veszély nem csak szín:** a `danger` gombon felkiáltójeles ikon is van, így a bordó mellett sem keverhető össze.
- A Home Assistant bekapcsolt csempéinek meleg színe (`lit_*`) a lámpa fényét mutatja, nem a kiemelést.

Kontraszt (unittesztben, mindkét témában, mind az öt színnel): szöveg, halvány szöveg és a kitöltött elem felirata ≥ 4,5:1; a kitöltött
elem a csempéhez és a laphoz képest ≥ 3:1. Régi, kézzel beírt szín a forrásban nem maradhat, ezt is teszt nézi.

## 4. Elemek (`src/ds.py`)

| Elem | Osztály / függvény | Leírás |
| --- | --- | --- |
| Oldalváz | `Page(title)` | fejléc: cím, jobbra halvány állapotsor (+ opcionális folyamatjelző és művelet); alatta görgethető, a panelt kitöltő tartalom |
| Szakaszcím + sorlemez | `Page.section(cím)` | a visszaadott lemezbe kerülnek a sorok, 1 dp réssel; `set_section_visible(lemez, on)` a címmel együtt rejti |
| Hosszú szöveg | `text(szöveg)`, `Page.note(szöveg)` | tördelt, balra igazított, legfeljebb 88 karakteres sor |
| Ikon | `Icon(név)`, `icon_texture(név, szín, méret)` | `src/icons/<név>.svg`, a szín az SVG-be írva, pontos képpontméretű textúra (gyorsítótárral) |
| Logó | `Logo(méret_dp)`, `logo_texture(vonal, pont, méret)` | a Pi5 Touch Home két színnel festhető logója (`design.logo_svg`), pontos képpontméretben éles |
| Listasor | `Row(cím, alcím, value=…, on_tap=…)` | cím / alcím balra, érték jobbra; `on_tap`-pal az egész sor gomb |
| Aloldal-sor | `nav_row(…)` | mint a sor, `›` jellel |
| Kapcsoló | `SwitchRow(cím, alcím, active, on_toggle)` | az egész sor kapcsol, a `Gtk.Switch` csak kijelez (8 dp-s sín, 6 dp-s gomb) |
| Csúszka | `Slider`, `SliderCell` | 66 dp-s tömb: balra ikon, név, halványan megjegyzés, jobbra vékony, nagy szám. A felirat színe pontosan a kitöltés szélén vált (kétszer rajzolt, vágott szöveg). Koppintásra oda áll, húzásra finoman lép; az ikonja lehet külön gomb (némítás). Egyetlen `snapshot`, belső widgetek nélkül |
| Színminták | `Swatches(sorok, kiválasztott, on_select)` | 48 dp-s kör, a kiválasztott körül gyűrű, alatta a neve |
| Választó | `Choice([(kulcs, felirat)], kiválasztott, on_select)` | 2–4 elemű szegmentált választó, a kiválasztott kitöltött |
| Rádió | `RadioRow(cím, alcím, selected, on_tap)` | egyválasztós lista egy sora |
| Gomb | `button(szöveg, on_tap, kind)` | `secondary` (semleges), `primary` (kitöltött), `danger` (piros, ikonnal) |
| Művelet-sor | `action_row(cím, alcím, gomb, on_tap)` | sor jobb oldali gombbal (pl. „Zárolás”) |
| Aloldal-verem | `NavStack(root, widget)` | `push` / `pop` / `reset`, a fenti mozgással |
| Fejléc-művelet, folyamatjelző | `Page.add_action(gomb)`, `Page.set_busy(on, szöveg)` | jobbra fent pl. „Keresés” / „Mentés”; a forgó jel mutatja, hogy háttérben dolgozik valami, a felület közben használható |
| Szövegmező | `entry(helyőrző, password=…)`, `entry_cell(cím, mező, alcím)` | 48 dp magas, 18-as betű; jelszónál felfedő szem; fókuszra a képernyő-billentyűzet (magyar) feljön |
| Jelszint | `Meter(4, szint)` | 4 kis szegmens (WiFi-jelerősség), nem érinthető |
| Megerősítő gomb | `ConfirmButton(szöveg, művelet)` | veszélyes művelet: első koppintásra „Biztosan? Koppints újra”, 4 mp-ig élesítve, a második hajtja végre |
| Sor bal elemmel | `Row(…, leading=ikon)` | pl. app-ikon a lista elején |
| Háttér | `app.backdrop.paper(soft=…)` | a közös háttér (`src/backdrop.py`): élesen a Kezdőlapon, `soft`-tal az áttetsző felület színével a teljes oldalak alatt |
| Üvegkártya | `GlassCard(css, spacing)` | az áttetsző felület színe vékony felső peremmel, elmosás nélkül |

## 5. Téma: Világos / Sötét / Automatikus

- Beállítás: `settings.json` → `display.theme` = `light` | `dark` | `auto` (alap: `auto`).
  A régi `display.accent` érték hatástalan.
- **Automatikus:** napkeltétől napnyugtáig világos, utána sötét, a közös `design.sun_events`
  számítással (a beállított helyre; hiányzó hely esetén alapértelmezett tartalék koordinátával).
  Sarki nap / éjszaka esetén (nincs napkelte) a nap magassága dönt. Egyetlen közös forrás
  (`design.resolve_current_theme` / `display.resolved_appearance`) szolgálja ki a launchert, a
  `labwc` ablakfejlécet és az alsó sávot (`waybar`) is. A kezdőlap
  háttere közben folyamatosan az égboltot követi.
- **Világos / Sötét:** a dizájnrendszer rögzített palettája. Az Égbolt háttér és az óra
  a témától függetlenül a valódi napállást követi.
- **Rendszer és alkalmazások (`src/system_theme.py`):** indításkor, frissítés után és témaváltáskor
  a felbontott téma szinkronizálódik a GTK/Linux appok (`org.gnome.desktop.interface`
  `color-scheme`: `prefer-dark` / `default`, `gtk-theme`: `Adwaita-dark` / `Adwaita`), az
  `xdg-desktop-portal` (`/etc/xdg-desktop-portal/labwc-portals.conf` → `gtk` backend a
  Chromium / PWA-k számára, `WebContentsForceDark` nélkül) és a futó Android (`pi5-touch-home-root
  waydroid-night yes|no`, indításkor/ébredéskor az `android-tune` és az alváskezelő is
  szinkronizálja) felé.
- Megvalósítás: mindkét téma CSS-e egyszerre betöltve (`.ds.ds-light …` / `.ds.ds-dark …`), a
  váltás egyetlen osztálycsere a gyökéren, CSS-újratöltés nélkül. A launcher `_recolor()`-ja
  (percenként) dönt.
- Teszteléshez: `PTH_DEMO_THEME=light|dark|auto`.
- Az ikonok színe a témával és a kiválasztással együtt vált
  (`SettingsFrame.paint_icons()`); a textúrák gyorsítótárból jönnek.

## 6. A Beállítások új szerkezete

```
┌────────────────┬────────────────────────────────────────────┐
│ Beállítások    │ Kijelző                       (állapotsor) │
│                │ Felbontás és méret                         │
│ ≋ Hálózat      │ ╭────────────────────────────────────────╮ │
│   Otthon, 82%  │ │ Felbontás                   1280×720 › │ │
│╭──────────────╮│ ├────────────────────────────────────────┤ │
││┃▭ Kijelző    ││ │ Felületméret                     100%  │ │
││   1280×720, …││ │ ▬ ▬ ▬ ▬ █ ▬ ▬ ▬ ▬ ▬ ▬                  │ │
│╰──────────────╯│ │ [Alap (100%)] [Alkalmazás]             │ │
│ ◁ Hang         │ ╰────────────────────────────────────────╯ │
├────────────────┴────────────────────────────────────────────┤
│ ← Vissza │ Kezdőlap              (alsó dokk)      │ Bezárás │
└─────────────────────────────────────────────────────────────┘
  sáv = a lap színe; kiválasztva: kitöltve a kiemelőszínnel
```

- Bal oldalon **mindig** a kategóriasáv (élő összefoglalóval; a Rendszer mellett a frissítés-
  pöttyök), jobb oldalon a kategória lapja.
- Mélyebb részletek **aloldalon, a jobb panelen belül**, saját címmel (fejlécbeli vissza
  gomb nélkül). A kategóriára újra koppintva a gyökérre ugrik vissza; másik kategóriára
  váltáskor az előző visszaáll a gyökerére.
- A launcher Stack-jében a keret neve `settings`, és ez az egyetlen beállítás-nézet: a régi
  egy oszlopos oldalak (`settings_old`, `wifi`, `bt`, `audio`, `display`, `home_cfg`, `tiles`,
  `services`, `svc_*`, `perf`, `sys_cfg`, `about`, `dev`, `android_cfg`, `password`, `tile_edit`)
  a 2. lépcső B körében megszűntek. Kívülről `open_settings("kategória/aloldal")` nyit meg egy
  helyet (pl. az állapotsor TÁP gombja: `rendszer`, a VNC jelzés: `szolgaltatasok/vnc`).
- Kilépés: a jobb felső sarokban egy fix, kerek, `44 dp`-s semleges bezáró gomb (`nav_close`, érintési helye ≥ `56 × 56 dp` a sarokig, egyetlen elem a `settings_frame.py` keretén; a fejléc elemei `60 dp`-vel balrább állnak, első indításnál és biztonságos módban nincs) aloldalról is egyből a Kezdőlapra visz (`nav.go_home`). Az alsó sáv „← Vissza” gombja (Esc) előbb a kategória gyökerére, onnan az előző oldalra lép; a „Kezdőlap” gomb mindig a Kezdőlapra visz. A sáv tetején nincs külön vissza gomb.
- A Fejlesztői kategória csak fejlesztői módban látszik (Rendszer › Névjegy › Verzió 7 koppintás,
  mint eddig).

### Kategóriák

| Kategória | Tartalom | Modul |
| --- | --- | --- |
| **Hálózat** | WiFi, Bluetooth (aloldalak), tetejükön kapcsoló | `settings_net.py`, `net_model.py` |
| **Kijelző** | felbontás (aloldal), felületméret, képernyő tisztítása | `settings_frame.py` |
| **Hang** | hangerő, némítás, kimenet, automatikus BT-váltás, billentyűhang | `settings_sound.py` |
| **Megjelenés** | téma (Világos / Sötét / Automatikus), navigációs gombok helye, animációk, háttérkép | `settings_frame.py` |
| **Kezdőlap** | csempék (szerkesztő aloldallal), átvezető sor a Home Assistant címéhez | `settings_home.py` |
| **Android** | állapot, indítás, alvás, képsűrűség, ablakmód, közös mappa, gyári appok | `settings_android.py` |
| **Szolgáltatások** | Bemondások (+ Token), Fájlmegosztás (+ SMB-jelszó), SSH, Távoli képernyő | `settings_services.py` (háttér: `services_ui.py`) |
| **Hely és idő** | dátum és idő, hely (aloldal), a nap ma (24 szegmens), napkelte / napnyugta, időzóna (aloldal) | `settings_place.py` (háttér: `locate.py`) |
| **Rendszer** | frissítés (aloldal), ventilátor, órajel (aloldal), táp, névjegy (aloldal), GNOME | `settings_system.py`, `updates.py` |
| **Fejlesztői** | a „csak teszteléshez” adatok, tényleges méretarány | `settings_dev.py` |

Mind a tíz kategória az új rendszerben van (2. lépcső, B kör). A Kijelző és a Megjelenés
induláskor épül, a többi lustán (első látogatáskor, vagy induláskor 4 mp után tétlen időben).

A „Kezdőlap” kategória a javasolt listához képest új: a csempeszerkesztő és a Home Assistant címe
se a Kijelzőbe, se a Rendszerbe nem illik, és a kezdőlap a készülék fő képernyője.

## 7. Funkcióellenőrző lista (a régi Beállítások minden eleme, és hol van most)

A régi, egy oszlopos Beállítások oldalai a 2. lépcső B körében megszűntek. Minden régi elemhez
oda van írva, hol érhető el most; ami a régiben nem a Beállításokból nyílt (állapotsor,
kikapcsoló menü, Esc), az is szerepel, mert ezek a régi oldalakra mutattak. Mind ✓: semmi nem
maradt ki.

| Régi hely | Elem | Most itt | ✓ |
| --- | --- | --- | --- |
| Főlista | 11 sor összefoglalóval, frissítés-pöttyök a Rendszeren | Kategóriasáv (élő összefoglaló, pöttyök a Rendszer sorában) | ✓ |
| Főlista | Fejlesztői sor (rejtett) | Fejlesztői kategória, csak fejlesztői módban | ✓ |
| Főlista lábléce | „Régi Beállítások nézet” | megszűnt (nincs mire visszaváltani) | ✓ |
| WiFi | hálózatok keresése, lista, csatlakozás, jelszó | Hálózat › WiFi (jelszó: saját aloldal billentyűzettel) | ✓ |
| Bluetooth | keresés, párosítás / csatlakozás, megjegyzett eszköz elfelejtése | Hálózat › Bluetooth | ✓ |
| Hang | hangerő, −5% / +5% / némítás | Hang › Hangerő (csúszka) + Némítás | ✓ |
| Hang | kimenet: Bluetooth / Kijelző (HDMI); BT-re váltás csatlakozáskor | Hang › Kimenet | ✓ |
| Hang | billentyűhang be/ki, próbahang, hangerő (5–50%) | Hang › Billentyűhang | ✓ |
| Kijelző | felbontás (1920×1080 / 1280×720), info | Kijelző › Felbontás | ✓ |
| Kijelző | „Megtartod az új felbontást?” visszaszámlálás | marad a teljes képernyős kérdés; „Megtartom” után a Kijelző kategória nyílik, fejlécében az üzenettel | ✓ |
| Kijelző | tényleges méretarány (UI_SCALE) | Fejlesztői › Kijelző | ✓ |
| Kijelző | méret: Kicsi / Normál / Nagy / Extra nagy (belül 0,9–1,2) | Kijelző › Méret | ✓ |
| Kijelző | animációk be/ki | Megjelenés › Animációk | ✓ |
| Kijelző | képernyő tisztítása (30 mp érintészár) | Kijelző › Tisztítás (30 szegmenses visszaszámláló, utána vissza a Kijelzőre) | ✓ |
| – | téma | Megjelenés | ✓ |
| Kezdőlap | csempék szerkesztése (sorrend, új, törlés, szerkesztés) | Kezdőlap › Csempék (+ Csempe aloldal) | ✓ |
| Kezdőlap | Home Assistant címe | Szolgáltatások › Home Assistant: egyetlen helyen (a Kezdőlapról egy sor vezet oda) | ✓ |
| Kezdőlap | hely: 6 város, név + koordináták, mentés | Hely és idő › Hely (gyorsválasztás, kézzel) | ✓ |
| Kezdőlap | hely IP alapján / Home Assistantból (jóváhagyással) | Hely és idő › Hely › Lekérdezés jóváhagyással → Javaslat (Elfogadás / Elvetés) | ✓ |
| Kezdőlap + Rendszer | időzóna (6 gyakori, két helyen is) | Hely és idő › Időzóna: egyetlen helyen | ✓ |
| Kezdőlap | napkelte / napnyugta | Hely és idő › A nap ma (24 szegmens) + Napkelte / Napnyugta | ✓ |
| Rendszer | dátum és idő | Hely és idő › Dátum, Idő | ✓ |
| Rendszer | Linux frissítés (ellenőrzés, frissítés és újraindítás) | Rendszer › Frissítés | ✓ |
| Rendszer | Pi5 Touch Home frissítés (ellenőrzés, frissítés, újratelepítés, újraindítás most / később) | Rendszer › Frissítés (haladás: 20 szegmens) | ✓ |
| Rendszer | fejlesztői csatorna (dev ág) | Rendszer › Frissítés › Fejlesztői csatorna kapcsoló | ✓ |
| Rendszer | Asztal (GNOME), csak ha telepítve | Rendszer › Műveletek (és a kikapcsoló menü, változatlanul) | ✓ |
| Rendszer | sérült settings.json üzenete | Rendszer kategória tetején, külön sorban | ✓ |
| Teljesítmény és hűtés | ventilátor: automatikus, 20–100% | Rendszer › Ventilátor (kapcsoló + csúszka); hibaüzenet a Rendszer fejlécében | ✓ |
| Teljesítmény és hűtés | CPU / GPU órajel próbával, mentés és újraindítás | Rendszer › Órajel (rádiólista fokozatonként, két koppintásos mentés); a próba üzenetei és a próba vége ide nyitnak | ✓ |
| Teljesítmény és hűtés | táptípus, `usb_max_current_enable` | Rendszer › Táp (választó; a védelem és a root segéd hívása változatlan) | ✓ |
| Teljesítmény és hűtés | feszültség | Rendszer › Órajel › Táp és próba; Fejlesztői › Feszültség (EXT5V) | ✓ |
| Android | állapot, indítás / ébresztés / leállítás, automatikus indítás, alvás, ablakmód, közös mappa, gyári appok | Android (A kör) | ✓ |
| Szolgáltatások | főlista (4 szolgáltatás, Fut / Áll) | Szolgáltatások gyökér: Ezen a hálózaton / Távoli elérés | ✓ |
| Szolgáltatások | Bemondások: be/ki, kapcsolódási adatok, utolsó bemondás, próbahang | Szolgáltatások › Bemondások | ✓ |
| Szolgáltatások | Bemondások: zene szünetel / lehalkul, lehalkítás szintje, hangerő | Szolgáltatások › Bemondások (Zene bemondás alatt, Hangerő: csúszkák) | ✓ |
| Szolgáltatások | Bemondások: szöveg a képernyőn (felirat a hanggal együtt haladva: `announce_caption.py`, időzítés: `announce_timing.py`; mindig sötét fedés, a színek és méretek a modul elején) | Szolgáltatások › Bemondások | ✓ |
| Szolgáltatások | Bemondások: biztonsági token (nem kötelező): megadás, módosítás, törlés | Szolgáltatások › Bemondások › Token aloldal | ✓ |
| Szolgáltatások | SMB: be/ki jelszóval (min. 8 karakter), jelszó módosítása, adatok, megosztott mappa | Szolgáltatások › Fájlmegosztás (+ SMB-jelszó aloldal, karakterszámlálóval) | ✓ |
| Szolgáltatások | Home Assistant: cím, kulcs (Beillesztés / Törlés), állapotsor; eszközönként csillag és látszik / nem látszik (`settings_ha.py`, `Gtk.ListView`: csak a látható sorok készülnek el) | Szolgáltatások › Home Assistant (+ Eszközök aloldal) | ✓ |
| Szolgáltatások | VNC: be/ki (csak SSH mellett), adatok SSH-alagúton, biztonság, élő jelzés | Szolgáltatások › Távoli képernyő | ✓ |
| Szolgáltatások | SSH: be/ki, ujjlenyomatok, jelszavas belépés, kulcs beolvasása, 10 perces párosítás, kulcsok törlése | Szolgáltatások › SSH (párosítás: 10 szegmens = 10 perc; utolsó kulcs nem törölhető, ha a jelszavas belépés ki van kapcsolva) | ✓ |
| Névjegy | verzió és rendszerállapot (7 koppintás → fejlesztői mód) | Rendszer › Névjegy › Verzió | ✓ |
| Névjegy | IP, CPU, hőmérséklet, memória, üzemidő | Rendszer › Névjegy › Gép | ✓ |
| Névjegy | SSD / tárhely | Rendszer › Névjegy › Tárhely | ✓ |
| Névjegy | indulási idő | Rendszer › Névjegy › Indulás (részletek: Fejlesztői) | ✓ |
| Fejlesztői | elrejtés | Fejlesztői › Fejlesztői mód › Elrejtés | ✓ |
| Fejlesztői | feszültség, throttled magyarázat, VDD_CORE, táptípus | Fejlesztői › Feszültség | ✓ |
| Fejlesztői | hibanapló + törlés | Fejlesztői › Hibanapló (két koppintásos törlés) | ✓ |
| Fejlesztői | SSD-sebességmérés | Fejlesztői › SSD-sebesség | ✓ |
| Fejlesztői | terhelésmérés 15 / 60 mp | Fejlesztői › Terhelésmérés | ✓ |
| Fejlesztői | SSH / VNC parancsok | Fejlesztői › SSH és VNC (monospace) | ✓ |
| Fejlesztői | indulási részletek | Fejlesztői › Indulási részletek | ✓ |
| Kezdőlap állapotsora | WIFI, HANGSZÓRÓ | Hálózat › WiFi / Bluetooth | ✓ |
| Kezdőlap állapotsora | VNC aktív | Szolgáltatások › Távoli képernyő | ✓ |
| Kezdőlap állapotsora | TÁP | Rendszer | ✓ |
| Kezdőlap állapotsora | CPU · RAM · HŐ | Rendszer › Névjegy | ✓ |
| Kezdőlapi csempe, hosszú nyomás | Szerkesztés / Eltávolítás | Kezdőlap › Csempe aloldal / változatlan | ✓ |
| Kikapcsoló menü | Kikapcsolás, Újraindítás, Asztal (GNOME), Android indítás / leállítás | változatlan (a launcher függvényei) | ✓ |
| Esc / dokk „← Vissza” | vissza | aloldalról a kategóriára, onnan az előző oldalra; tisztításnál feloldás; a varázslóban az előző lépésre | ✓ |
| Tesztkapcsolók | `PTH_DEMO_PAGE=system`, `perf`, `about`, `svc_*` stb. | a régi nevek az új útvonalakra mutatnak (`DEMO_PAGE_ALIASES`), pl. `system` → `settings:rendszer/orajel` | ✓ |
| Első indítás | varázsló (WiFi, hely + időzóna, Home Assistant, csempék, táp + hangszóró) | ugyanezek a lépések, a dizájnrendszerben (lásd lent) | ✓ |

### Döntések (2. lépcső, A kör)

- **Hangerő = csúszka** (0–100%, 5%-os fokozat, 21 szegmens), nem vékony `Gtk.Scale`:
  vizes vagy lisztes ujjal egy széles szegmenst eltalálni könnyebb, mint egy gombot megfogni, és
  a fokozat látszik is. Ugyanaz az elem, mint a Felületméret, így a két „mennyi” beállítás
  egyformán működik. Húzás közben a `wpctl` legfeljebb 80 ms-enként kap új értéket, és 1,5 mp-ig
  a háttérből jövő hangerő nem írja felül a csúszkát. Alatta külön Némítás kapcsoló (a
  hangerő megmarad, a csúszka halványul).
- **WiFi-jelerősség = 4 szegmenses jelszint** (`Meter`), a csúszka nyelvén, nem a szokásos
  lépcsős „antenna” ikon: a lista így ugyanazt a vizuális szót használja, és a százalék mellette
  pontos.
- **Koppintás iránya:** ismeretlen hálózatra / új Bluetooth-eszközre koppintás azonnal csatlakozik
  (párosít), mert ez a gyakori eset; ami már ismert (mentett hálózat, párosított eszköz), arra
  koppintva részletek nyílnak, mert ott több művelet közül kell választani. A törlés jellegű
  műveletek (elfelejtés, eltávolítás, csempe törlése) két koppintásosak (`ConfirmButton`).
- **Jelszó a jobb panelben, nem felugró ablakban:** a jelszó-aloldal a mezőt felülre teszi, így a
  lentről felugró magyar billentyűzet nem takarja; a dokk „← Vissza” és a „Mégse” is visszavisz.
- **Hosszú műveletek háttérszálon:** keresés, csatlakozás, párosítás, kimenetváltás, app-lista; a
  fejlécben forgó jel és állapotszöveg, a lista addig nem fogad koppintást, a többi oldal
  használható.
- **Kezdőlap:** csempesor ↑ / ↓ gombokkal (húzásos rendezés érintőn könnyen görgetéssel
  keveredik); a szerkesztő ugyanabban a panelben nyílik. A hely és időzóna a Hely és idő
  kategóriába mutat (B kör), hogy egy beállítás egy helyen legyen.
- **Android › Alkalmazások:** soronként kompakt Fekvő / Álló választó, a futó appon azonnal
  érvényes. **Gyári alkalmazások:** kapcsolók; a bekapcsolt app megmarad a következő
  takarításnál is, kikapcsolva újra letiltódik.
- A régi oldalak (WiFi, Bluetooth, Hang, Kezdőlap, Csempék, Android) a „Régi Beállítások nézet”
  miatt a B kör végéig megmaradtak (a B körben törölve); a kezdőlap állapotsorának WIFI és
  HANGSZÓRÓ gombja már az A körben az új Hálózat › WiFi / Bluetooth aloldalt nyitotta.

### Döntések (2. lépcső, B kör)

- **Szolgáltatások gyökere két csoport:** „Ezen a hálózaton” (Bemondások, SMB) és „Távoli
  elérés” (SSH, VNC), soronként Fut / Áll értékkel. A sáv összefoglalója az élő állapotból jön
  („Fut: Bemondások, SSH, VNC”), ugyanabból, amiből a sorok értéke, így a kettő nem mondhat
  ellent egymásnak.
- **SSH-párosítás = 10 szegmens, egy szegmens egy perc:** a hátralévő idő szegmensekkel
  fogy, nem egy pörgő szám; a kulcstörlés két koppintásos, az utolsó kulcs zárolt, ha a jelszavas
  belépés ki van kapcsolva (a biztonsági viselkedés változatlan).
- **SMB-jelszó saját aloldalon,** a fejlécben karakterszámlálóval („5 / 8 karakter”), a mező
  felül; 8 karakter alatt a mentés üzenettel megáll. A jelszó stdin-en megy a root segédnek,
  mint eddig.
- **VNC kapcsolója követi az SSH-t:** SSH nélkül a sor halvány, és megmondja, miért („SSH kell
  hozzá”); a VNC jelszót nem kap, csak SSH-alagúton érhető el.
- **A nap ma = 24 szegmens, egy szegmens egy óra:** a világos órák világítanak, a mostani óra
  magasabb. Ugyanaz a sáv, mint a hangerőé, ezért egy pillantással olvasható, mennyi van még a
  napból. A sávban a Hely és idő összefoglalója a mai napnyugta (este a holnapi napkelte helyett
  a mai napkelte), mert a konyhában ez a kérdés.
- **Időzóna egy helyen** (Hely és idő › Időzóna, rádiólista város + magyarázat, pl. „Bukarest,
  Kelet-európai idő, egy órával több”); a Hely lekérdezése (IP / Home Assistant) javaslatként
  jelenik meg Elfogadás / Elvetés gombbal, elfogadáskor az időzónát is átveszi.
- **Rendszer:** a frissítés-haladás 20 szegmens; az órajel fokozatonként rádiósor (bevált /
  próba / előbb az előző fokozat), a mentés két koppintásos; a próba üzenetei és a próba vége az
  Órajel aloldalt nyitják. A ventilátor kapcsoló (automatikus) + csúszka.
- **Fejlesztői:** minden gépi szöveg (parancsok, naplók, throttled) monospace; a tényleges
  méretarány itt van.
- **Első indítás:** ugyanaz a két panel, mint a Beállításoké, mert a varázsló is beállítás. Bal
  oldalt a lépések sávja: felül annyi szegmens, ahány lépés (a mostani magasabb), alatta
  a lépésszámláló („N. lépés, összesen M”) és a lépések a már választott értékkel
  („Budapest, Budapest ideje”, „4 csempe”) – az utolsó lépésnél így a sáv maga az
  összefoglaló, és a már látott lépésekre vissza lehet koppintani. Jobbra a lépés lapja, alul
  elkülönített gombsáv (`.ds-foot`, sorlemez-háttér és 1 dp elválasztó a görgethető terület
  alatt) az „Előző” és „Tovább” / „Befejezés és indítás” gombokkal. A WiFi-lista a saját
  kártyáján belül görgethető, és a jelszómező felül nyílik meg a billentyűzet fölött, hogy a
  lista teteje és a mező se csússzon ki. A lépések, a vázlat és a mentés logikája változatlan.
- **Régi nézet megszüntetése:** `settings_ui.py` törölve, a `services_ui.py`-ban csak a GTK
  nélküli háttérlogika maradt, a launcher régi WiFi- / Bluetooth- / jelszóoldalai törölve; a régi
  oldalnevek (`PTH_DEMO_PAGE=system` stb.) az új útvonalakra mutatnak.

## 8. Teljesítmény (60 FPS, GSK `gl`)

- Nincs `box-shadow`, `filter`, `blur`, átlátszó réteg és színátmenet a rendszerben; minden felület
  egyszínű téglalap (a GL renderelő egy draw-hívásban rajzolja).
- A csúszka egyetlen rajzolt elem (`do_snapshot`): húzás közben nincs elrendezés, csak újrarajzolás.
- Téma = osztálycsere; a CSS egyszer töltődik be.
- Átmenetek: áttűnés (150 ms) és egymás mellett csúszó lapok (190 ms).
- Lekerekítés vágás (`overflow: hidden`) nélkül: a sorlemez első és utolsó sora kapja a sarkot.
- Ikonok: indításkor egyszer a librsvg rajzolja meg a 10 SVG-t a pontos képpontméretben
  (720p-n 24, FullHD-n 36 px), utána szín / méret szerint gyorsítótárból jönnek; váltáskor csak a
  kép cserélődik, nincs átméretezés.
- Mérés: `tests/perf.sh` 3b. fejezete (az átmenet alatti képkockák). 2026-12-06, Pi 5, valódi
  `wayland-0`, `gl`, a javított 1. lépcsővel: minden oldalváltó animáció ~60 FPS (átlag 63,1,
  legrosszabb 58,5, leghosszabb képkocka 31,3 ms), oldalváltás átlag 3,2 ms + 9,5 ms az első
  frame-ig; indulás első frame-ig 526 ms (az ikonok ~+14 ms az 1. lépcső 511 ms-éhez képest).
  Részletek: `tests/out/perf-v03b.md` (helyben).
- 2. lépcső, A kör: a négy új kategória **lustán épül** (első látogatáskor, vagy induláskor 4 mp
  után tétlen időben egyenként, 250 ms-os közökkel), így a kezdőlap első képkockáját nem
  késlelteti. Mérés 2026-12-06 (a Pi-n közben egy Chrome ~30% CPU-val futott, ezért az indulási
  idő zajos: 622–871 ms, ugyanekkor a régi e4a4819 808 ms): átmenetek átlag 62,2–63,3 FPS, az
  új „Android → Gyári alkalmazások” rácsúszás 61–64 FPS; görgetés: Hang 60,2, Gyári
  alkalmazások (hosszú lista) 60,4 FPS. Új oldalak első képkockáig 4–29 ms. Részletek:
  `tests/out/perf-v03c.md`, `perf-v03c-2.md`, összevetés: `perf-v03c-regi-e4a4819.md` (helyben).
- 2. lépcső, B kör: a Szolgáltatások, Hely és idő, Rendszer és Fejlesztői is lustán épül, a régi
  oldalak (`settings_old`, `wifi`, `bt`, `svc_*` …) nem épülnek fel induláskor. Mérés 2026-12-06,
  csendes Pi (a Chrome nyitva, de tétlen): indulás első frame-ig 658 ms (A kör: 622–871 ms,
  zajos), „összes oldal felépítése” 114 ms (A kör: 221 ms), modulimport 183 ms (223 ms).
  Átmenetek átlag 63,6 FPS, legrosszabb 56,8 (egy kategóriaváltás 27 ms-os képkockával),
  p95 jellemzően 16,8–17,7 ms (A kör: 25–27 ms). Görgetés 60,0–61,8 FPS, köztük az új
  Bemondások, SSH, Órajel és Fejlesztői oldal. Új oldalak első képkockáig 3–38 ms (a leglassabb
  a Szolgáltatások első megnyitása, 37,8 ms). Nincs 50 ms feletti fő szálas `subprocess.run`.
  Részletek: `tests/out/perf-v03d.md` (helyben).
- **App mögött a Kezdőlap nem ébreszti a processzort:** a másodperces óra és a WiFi-, táp- és VNC-lekérdezés (`launcher.POLLS`) csak addig jár, amíg
  látszik belőle valami; előkerüléskor a `_pace()` indítja újra, és 0,6 mp múlva frissül, ami elavult. Takarásban is megy: az óra futó időzítőnél,
  riasztásnál és a képkeret alatt, és kézi ventilátorfokozatnál a hőfokőr. **Kivétel:** a bekapcsolt CPU-grafikon másodpercenként egy olvasással takarásban
  is mér (0,1% alatt), hogy visszatéréskor az igazi elmúlt 30 másodperc látsszon; rajz ilyenkor nem készül, kikapcsolva se időzítő, se mérés nincs. Új ismétlődő időzítő csak akkor kerülhet a Kezdőlapra, ha a `_pace()` meg tudja állítani.
- **Szivárgás, amire figyelni kell:** (1) egy eldobott, saját rajzú elem a mozdulatfigyelőin át önmagát tartja, ezt a Python nem látja: lebontáskor
  `ds.free_gestures()`, és a kártya engedje el az elemeit; (2) a GTK minden új nagyításhoz külön betűkészletet tart meg: felirat fölött mozgó nagyítás
  csak a `ds.zoom()` lépéseiben mehet, vagy képként. Ellenőrzés: `tests/leak_probe.py` (200 nyitás és zárás), terhelés: `tests/usage_probe.py`.

## 9. Kiterjesztés a többi felületre (következő lépcsők)

A cél egységes, sűrűbb, konyhai berendezéshez illő elrendezés `1280×720`-as alapméreten (nem
telefonos óriásgombok), kizárólag a rendszer meglévő tokenjeivel és `src/icons/` ikonjaival.

### 1. lépcső – Kezdőlap (tablet-elrendezés, megvalósítva)

A korábbi tömör „óriásgombos” próba helyett teljes képernyős háttérképre épülő, kétoszlopos
tablet-kezdőlap (`1280×720` alap, `1920×1080`-on is arányos, érintésre méretezett):

- **Háttér (`src/backdrop.py`, `src/backdrop_sky.py`, `src/wallpaper.py`):** választás és 16:9-es előnézet a
  **Beállítások › Megjelenés** lapon.
  - **Égbolt (`builtin:egbolt`, alapértelmezett):** az óra jelenete teljes képernyőn, nap és hold nélkül: ég, éjjel csillagok, alul
    alacsony dombok, a látóhatár a Kezdőlap magasságának 0,81-énél. Mindig derült, a valódi napállást követi, mozgás nincs benne.
    Az árnyalója az óráé, a kártya pereme nélkül (`Job.frame`). Aki eddig nem választott, vagy a régi alapértelmezett
    (`builtin:konyha_hajnali`) volt nála, ezt kapja.
  - **Mikor készül:** percenként egy összehasonlítás; új kép csak akkor, ha az ég legalább 3/255-nyit változott (naponta
    60–320, évszaktól és helytől függően, zömmel napkelte és napnyugta körül). A közös képkészítő szálon készül, a legalacsonyabb
    elsőbbséggel (`LAST`), 5 ms-os csíkokban, és nagy mozgás alatt megáll. Váltáskor 0,8 mp-es áttűnés.
  - **Takarásban nem készül.** Előkerüléskor előbb egy kis felbontású, már mostani kép jön (`SEEN`), aztán az éles. Amíg
    egyik sincs kész, ugyanezekből a színekből álló sima átmenet látszik. A kép a widgetek memóriakorlátjába számít.
  - **Videokártya nélkül** a Cairo rajzolja, csillagok és felhőfoszlány nélkül.
  - **Beépített és saját képek:** 4 kódból rajzolt, szabad (CC0) kép (`Reggeli pára`, `Erdei csend`, `Esti öböl`, `Naplemente`),
    és a `~/Könyvtár/Képek`. Egyszer készül el a képernyő méretére (`~/.cache/pi5-touch-home/wallpapers/`), alul 170 dp
    magas, lágy `#060b16` sötétítéssel, hogy az appsor nevei szinte fehér képen is olvashatók legyenek.
- **Felső sáv (`src/topbar.py`):** `48 dp` magas, teljesen kerek, tömör kapszulák (`pill`), köztük `10 dp`; balra WiFi, Bluetooth, hangerő,
  jobbra az időnként megjelenő jelzések, a választható CPU-grafikon, a Beállítások és a Kikapcsolás.
  - **Állapotok (`Look.mode`):** `on`: a `40 dp`-s kör a kiemelőszínnel telve, mellette a név vagy a százalék; `warn`: sárga kör, „Nincs kapcsolat”;
    `grey`: semleges kör (néma, 0%); `none`: halvány kerek gomb felirat nélkül (kikapcsolva, nincs eszköz, kábelen van hálózat); `plain`: kerek gomb.
    A szabály a `netops.radio_state`; amíg egy elveszett kapcsolat oka még kérdés, a kapszula a régi marad.
  - **Szűk helyen** (`fit`): előbb a nevek rövidülnek (`180` → `90 dp`), aztán a CPU rajza tűnik el, végül a jelzések felirata rövidül, majd
    kerek gomb marad belőlük (az alacsony tápé utoljára).
  - **Alacsony táp (`LowPower`):** 4,70 V alatt, két egymás utáni alacsony mérés után jelenik meg, a `throttled` legalsó bitjére azonnal; kb. 1 perc rendes feszültség után tűnik el. A Beállítások a pillanatnyi értéket mutatják.
  - **Mozgás:** egyetlen elem rendezi el a kapszulákat, `queue_allocate`-tel; a sáv saját mérete állandó, ezért a Kezdőlap többi része soha nem
    rendeződik újra. Minden érték (`Tween`) a pillanatnyi állapotából indul új célra. Csak a kör és az ikon képe nagyul, felirat nem. Nincs mozgás
    az első ismert állapotnál, kikapcsolt animációnál, és ha a Kezdőlapot app takarja vagy réteg mutatja (`settle`). Nyugalomban nincs képkocka-figyelő.
  - **CPU-grafikon** (`display.cpu_graph`, alapból ki): 30 oszlop, 0–100%, az összes mag együtt, másodpercenként egy olvasás a `/proc/stat`-ból,
    saját előző értékkel. Alvás vagy kimaradás után üres oszlop marad. Csak a grafikon eleme rajzolódik újra, oszloponként lépve.
  - Koppintásra a `halozat/wifi`, a `halozat/bluetooth`, illetve a hangerőn közvetlenül alatta a **Hangerő gyorspanel** nyílik
    (`src/volume_popover.py`), hosszú nyomásra a **Beállítások › Hang**; a grafikon a **Rendszer** lapot nyitja.
      - *Hangerő gyorspanel:* fejlécben a hangszóró-ikon és „Hangerő” cím, alatta (ha ismert) az
        aktuális hangkimenet neve (`14 dp`, pl. `Konyhai hangszóró`, `Kijelző (HDMI)`), jobbra
        táblázatos `value_big` (`26 dp`, `tnum`) százalék vagy `Néma`; középen `48 dp`-s érintési
        sávú, 21 szegmenses csúszka (`ds.Level(0, 100, 5)`, `18/36 dp` szegmensek); alul
        `44 dp`-s **Némítás** gomb (`is-muted` állapotban `danger` kitöltéssel).
      - *Bezárás és vezérlés:* bezáródik mellé koppintásra, a dokk `← Vissza` / `Esc` gombjára, a
        hangszóró-ikon újbóli megérintésére vagy `5 mp` tétlenség után (húzás közben nem). A
        `wpctl` parancsok aszinkron, sorosított háttérszálon futnak `80 ms`-os ritkítással; a
        külső változásokat (Hang oldal, Bluetooth-gombok) élőben követi, a bemondás közbeni
        halkítást (`speaker.py`) nem írja felül, csúszka-lépésnél nem szól billentyűhang.
    - Egyéb technikai adat (tápfeszültség, RAM, hőmérséklet) **nem** szerepel a Kezdőlapon.
- **Középső rész:** a widgetek rácsa (10. pont): 8 × 4 kocka, ha pedig az appok az alsó sávon vannak, 8 × 5. Az időzítő üvegkártyája (`home_card_w = 432 dp`,
  jobbra lent) csak futó vagy lejárt időzítőnél látszik; az időjárás kártyája nem épül fel, de az adata
  (`src/weather.py`, Open-Meteo, 30 perces gyorsítótár) frissül, a képkeret és a hőmérséklet-oldal használja.
- **Appsor a dombon (`src/dock.py`, `src/dock_layout.py`, `src/tiles.py`):** doboz nincs, az ikonok az Égbolt dombjain állnak.
  - 1–12 kitűzött app + jobb szélen `Összes app`, középre zárva. Ikon: `72 dp` (1–6 app), `64 dp` (7–9), `56 dp` (10–12), a sarok
    az ikon 31%-a, köztük `44`, `26`, illetve 12 appnál annyi hely, amennyi kifér. A sor magassága állandó, ezért a
    widgetek rácsa az appok számától nem mozdul.
  - Az ikon fölső szélén vékony fénycsík, alatta lapos árnyék; az egyszínű keret teteje kissé világosabb.
  - **A futó app jele** 22 × 4 dp-s, lekerekített fehér vonal az ikon alatt, halk árnyékkal. Az árnyékok egyszer elkészített képek,
    futás közben nincs elmosás.
  - **Egységes ikonkompozíció és minimum 96 px minőségi kapu (`src/app_icons.py`):**
    - *Kitöltő (teljes négyzetes) ikonok:* élről élre kitöltik a kerekített négyzet keretet.
    - *Kerek vagy átlátszó szélű logók:* előbb eltávolítjuk a fölösleges átlátszó / fehér
      külső keretet (`visible_bbox`); ha a logó egy **egyszínű körben ül** (pl. Receptek /
      Nosalty piros köre fehér „n”-nel), a teljes kerekített négyzet keretet a kör tömör
      színével töltjük ki, közepén a kivont belső logóval (~`62%`). Minden más átlátszó szélű
      vagy kivágott logó ~`65%`-os méretben, pontosan középre igazítva jelenik meg a fő
      színéből képzett lágy (vagy világos logónál mély) háttéren – soha nem fehér matrica.
    - *Élességvédelem:* külső raszterforrásnál csak `>= 96 px` élhosszúságú kép (vagy vektoros
      SVG) használható; kis (pl. 32–76 px) favicon felnagyítása tilos, helyette a beépített
      vagy semleges ikon jelenik meg.
    - *Beépített ikonok (`src/icons/app_*.svg`, saját vonalas MIT készlet, tömör márkaszínű
      keretben fehér piktogrammal):* `Google Naptár` (`app_calendar`), `Google Térkép`
      (`app_maps`), `YouTube Music` (`app_music`), `Jegyzettömb` (`app_notes`), `Rádió`
      (`app_radio`), `Időjárás` (`app_weather`), `Hírek` (`app_news`), `Böngésző`
      (`app_browser`), valamint ikon hiányában semleges `webapp_fallback` / `android`. Ezek
      URL / app-id alapján elsőbbséget kapnak a közös vagy alacsony felbontású webes
      faviconokkal (pl. sima Google „G”) szemben.
    - *Összes app ikon:* megegyező méretű és sarkú, mélykék keret, rajta középre igazított fehér
      logó (a Pi5 Touch Home logója, vonal és pont is fehér).
    - *Kézi ikoncsere:* **Beállítások › Kezdőlap › Csempe › Ikon cseréje** – választható
      `Alapértelmezett`, a beépített ikonok listája, vagy saját kép `~/Könyvtár/Képek`
      alól; előnézettel, a csempe `icon` mezőjében mentve és előrenderelve gyorsítótárazva.
  - Alatta legfeljebb 2 soros, középre zárt, mindkét témában fehér név (`15 dp`, 10–12 appnál `14 dp`) halk árnyékkal, az
    állapot (pl. Android) halvány fehérrel.
  - **Ikonon belüli állapotjelzés:** indításkor az ikonkeret pulzál finoman és az ikonon belül forog a `Gtk.Spinner`
    (`.ds-icon-state.is-launch`); hiba esetén rövid (4 mp) ikonon belüli jelzés jelenik meg (`launch_err.svg`). Az appsor
    minden eleme alap, induló, futó és hibás állapotban pixelre azonos méretű.
  - **Android és helyi webapp ikonok:** a Waydroid appok valódi PNG-ikonjai (`~/.local/share/waydroid/data/icons/*.png`
    és `waydroid.*.desktop` `[Desktop Entry] Icon=`, `>= 48 px` küszöbbel) ugyanazon a kompozitoron
    mennek át, a `com.android.settings` megjelenített neve `Android beállítások`. Helyi címekre
    (`.local`, privát IP, `localhost`) a favicon-lekérés közvetlenül a szerverről megy (`manifest.json`,
    `apple-touch-icon`, Home Assistant `/static/icons/favicon-192x192.png` stb.) `2 mp`-es időkorláttal
    és 5 perces hiba-gyorsítótárral, Google favicon-szolgáltatás nélkül.
  - Megmarad a hosszú nyomás (`Szerkesztés` / `Eltávolítás`).
- **Átmenetek:** a fő oldalváltás (`home ↔ settings / apps`) `170 ms` áttűnés (`0 ms`, ha az
  animációk ki vannak kapcsolva).

> Tokenek: `glass` (`18 dp`) a kártyák kerekítése;
> `vol_panel_w` (`340 dp`), `vol_level` (`48 dp`), `vol_seg` (`18 dp`), `vol_seg_cur` (`36 dp`), `MOTION["popover"]` (`160 ms`) a
> hangerő gyorspanelhez; `GLASS`, `RIM` a háttér fölötti áttetsző felületekhez (kontrasztjuk unittesztben, mindkét témában).

### 2. lépcső – Összes app panel (57. kör)

A gyorspanel párja: a sáv középső gombja fölött nyílik, a futó app fölött is, az app közben a helyén marad és nem kerül le.
`src/apps_panel.py`: a réteg, a mozgás és a billentyűzet; `src/apps_page.py`: az appok listája, a keresés, a szűrés és az
indítás; `src/apps_swipe.py`: a fel- és lehúzás döntései (`Pull`).

- **Hely és méret (`panel_place`):** 780 × 580 dp, kisebb helyen arányosan kisebb, a szélektől és a tetejétől legalább 16 dp-re,
  a logó közepéhez igazítva. 6 oszlop, vagy annyi, hogy egy app érintési helye legalább 104 dp széles maradjon.
- **Kinézet:** a gyorspanel színe, sarka és sötétítése. Az ikon 60 dp, a Kezdőlap ikonjainak rajzával (`dock.Stand`), de
  sima lapra hangolva (`set_plain`): világosban leheletnyi, szoros árnyék (a dombon lévő ereje ötöde), sötétben semmi, a futó app
  alatt az alsó sáv vonalának színe (`run`), árnyék nélkül. A név legfeljebb két sor: magyar szótaghatáron vagy szóközön törik (`format_app_label`).
- **Mozgás (`Sheet`):** három szám (átlátszóság, eltolás, sötétítés) elrendezés nélkül. Gombra a gyorspanel ideje és görbéje;
  felhúzáskor a panel a sáv mögül jön az ujjal, elengedéskor 12 % vagy 300 px/mp dönt. Lehúzni a fejlécről, vagy a rács
  tetejéről lehet.
- **Zárás:** a gomb, mellé koppintás, lehúzás, Vissza és Escape (előbb a hosszú nyomás menüje), Kezdőlap, Appváltó, a
  billentyűzet gombja. A gyorspanel, az Otthon ablak és ez egyszerre csak egy lehet nyitva, a váltás átúszik.
- **Keresés:** nyitáskor nincs fókusz. A mezőbe koppintva a panel a billentyűzet fölé megy és alacsonyabb lesz (`PanelForm`),
  utána jön a billentyűzet (`panel_field`). Enterre az első találat indul.
- **Indítás:** a panel becsukódik, az app a szokásos úton indul. A lerakott app képe a csempéjéből, vagy ha az nem látszik, a
  panel ikonjából nő ki (`LiveHome.open(origin=…)`); a háttér ilyenkor az, ami tényleg ott van, a Kezdőlap nem villan be.
- **Takarékosság:** a rács tétlenben épül fel, appok változásakor csak az eltűnt és az új elemek cserélődnek. Zárva semmi nem fut.
- Magyar ábécérend (`hungarian_sort_key`), ékezet nélküli keresés (`fold_hungarian`), hiányzó webapp-ikonnál a névből képzett
  színű keret. Próba: `tests/apps_probe.py`.

### Egységes felugró párbeszédablak (`ds.Modal`, v0.3)

Minden régi `theme.py` / `.modal-panel` / `.mono` felugró ablak (`TileContextMenu` hosszú nyomás menü és a felbontásváltás megerősítő ablaka) egységes
`ds.Modal` komponensre épül:

- **Megjelenés:** `RGBA` elsötétített háttér (`scrim_modal`), középre igazított `RADIUS["glass"]`
  (`18 dp`) lekerekített panel (`sheet`, `rim`, finom árnyék, `modal_w = 460 dp`).
- **Tipográfia:** kizárólag normál `Ubuntu Sans` (soha nem `mono` és nem csupa nagybetű):
  `22 dp` vastag cím, `16 dp` sortört leírás, opcionális `64 dp` `tnum` visszaszámláló.
- **Gombok:** a dizájnrendszer gombjai (`ds.button`, `48 dp` érintőmagasság, `Elsődleges` /
  `Másodlagos` / `Veszélyes`), kéényelmes érintéssel, túlméretezett óriásgombok nélkül.
- **Animáció:** `MOTION["modal"] = 160 ms` finom átmenet (`opacity` + enyhe skálázás),
  amely az „Animációk” kapcsolóval (`ds-no-anim`) letiltható.

> Új/módosított tokenek indoklása: `modal_w` (`460 dp`), `modal_btn` (`48 dp`), `MOTION["modal"]`
> (`160 ms`), `scrim_modal`, `modal_bg`, `modal_border` az egységes kerekített üveg-párbeszédablakokhoz;
> `apps_icon = 60 dp` a sűrűbb, 7–8 oszlopos `Összes app` rácshoz (továbbra is `>= 56 dp`).

### 3. lépcső – Alsó sáv és ideiglenes Appváltó

- **Saját sáv (`src/bar.py`, 56. kör):** a Kezdőlaptól független, kicsi GTK4-folyamat, processzorral rajzol (kb. 31 MB, képkockánként 0,6 ms).
  Nyugalomban percenként egyszer rajzol. A Kezdőlap leállása után is a helyén marad, az ablakok nem mozdulnak.
  - **Gombok helye (`src/bar_layout.py`):** egyetlen számítás. A sáv ebből rajzol és érzékel, és a kész helyeket elküldi a Kezdőlapnak
    (Otthon ablak, gyorspanel, érintésolvasó). *Gombok jobbra* (alap): Otthon · Összes app · navigáció, billentyűzet, állapot; *Gombok balra*:
    navigáció · Összes app · billentyűzet, Otthon, állapot. A közép félrecsúszik, ha egy szélső csoport odaérne.
  - **Appok az alsó sávon (`bar_dock.py`, `display.bar_apps`, alapból ki):** az Összes app logója és a kitűzött appok egyetlen közös buborékban:
    elöl a logó `52 dp`-s helyen, `30 dp`-sen (egyedül `24`), utána hézag nélkül az appok `36 dp`-s ikonnal, `52`–`46 dp`-s helyen.
    Nyitott panelnél csak a logó helye telik meg, lenyomva is csak az az egy hely nyomódik be. Ha a sor változik, a buborék a
    logóból nyílik szét és oda húzódik össze; ami a sor végén jön vagy megy, azt a széle takarja, ami középen, az a helyén tűnik
    elő vagy el. App nélkül a logó az önálló gombjában áll. Hogy hány fér ki, a leghosszabb állapot-buborékhoz számoljuk, így a jelek megjelenése csak tolja a
    csoportot. Otthon gombbal 90-es méretben 12, 100-asban 10, 120-asban 6; a többi az Összes appban van. A sáv kész képcsíkot kap
    (`bar-dock`, csak változáskor), a jeleket (`run`: 0, 1 fut, 2 elöl van; `busy`) a Kezdőlap ablakfigyelője adja.
    Jel: `6 × 3 dp`, az elöl lévőé `18 × 3 dp` a kiemelőszínnel. Az appsor helyéről a `Dock.on` dönt: a tartalék sáv alatt visszajön a
    Kezdőlapra. A mozgások célja egy helyen: `LiveHome._tile_rect` → `Dock.rect` (ami nem fért ki, azé a logó); a réteg ilyenkor
    a sáv fölé is leér, de ott csak a repülő kép látszik. A Kezdőlapon az appsor nem épül fel, a rács öt soros, a látóhatár `0.93`.
    Próba: `tests/dock_probe.py`.
  - **Gombok vagy Gesztusok (`src/nav_mode.py`, `display.nav_mode`, alapból `buttons`):** Gesztusoknál a `compute(nav=False)` ága fut, a navigációs
    buborék helyben elhalványul (a nagyítása 1 → 0,86), a többi `OPEN_MS` alatt a mostani helyéről a helyére csúszik (`Bar.set_nav`, `_boxes`). A `bar_layout`
    ilyenkor az Otthon gomb helye: `right` a bal szélen, `left` az óra előtt; a beállításban „Okosotthon…” néven, Home Assistant nélkül nem látszik.
    Érintőképernyő nélkül a gombok maradnak: a `NavMode` a `Gdk.Seat` jelzéséből tudja, lekérdezés nincs. A tartalék sávon mindig vannak gombok.
  - **Nyitott billentyűzet gombja:** `nav_keyboard_hide` (billentyűzet, alatta nyíl), a kiemelőszínnel telve; a tartalék sávon a `wb_close_*` színekkel. X a sávon nincs.
  - **Buborék:** 48 dp magas kapszula, `bubble` színnel (`#25292b` / `#dbdfe2`), 8 dp réssel; az érintési hely a sáv teljes magassága, a rés a
    közelebbi gombé. Nyitott panel gombja a kiemelőszínnel telik meg (170 ms), lenyomva 3,2 dp-vel keskenyebb.
  - **Állapot (`src/bar_status.py`):** a NetworkManager és a BlueZ jelzéseiből, lekérdezés nélkül. Az idő a jobb szélen áll, az ikonok tőle balra
    nyílnak (280 ms, a felső sáv görbéjével). A megszakadt WiFi 2,5 mp után jelez, hogy hálózatváltáskor ne villanjon.
  - **Kapcsolat (`src/bar_link.py`):** két helyi foglalat, a Kezdőlapé (`bar.sock`) és a billentyűzeté (`bar-touch.sock`); a sáv a foglalat
    megjelenésére csatlakozik. A Vissza logikája (`nav.py`) a Kezdőlap folyamatában fut; ha az nem él, a sáv külön indítja.
  - **Teljes képernyőn** a takart sáv a kész képét küldi el a Kezdőlapnak, így a visszacsúszó sáv a mostani időt mutatja.
- **Felügyelő és tartalék (`src/bar-run.sh`, `pi5-touch-home-bar.service`):** ha a saját sáv 5 mp-en belül háromszor leáll, a waybar indul helyette (a gép
  újraindításáig vagy a következő frissítésig), és a napló `bar fallback` eseményt kap. Kézzel: *Fejlesztői › Tartalék alsó sáv*. Visszaállított, régi
  Kezdőlap mellett magától a waybar jön. A waybart a saját sáv közvetlenül a megjelenése előtt állítja le, ezért nincs két sáv.
- **A waybar elrendezése** a régi `nav_align` (bal, közép, jobb); a fájljait a `display.sync_waybar_style()` a témával együtt frissen tartja.
- **Próba:** `tests/bar_probe.py` (képek, működés, húzás, tartalék, szivárgás), `tests/bar_latency.py` (koppintástól az első képkockáig).
- **Alulról nyíló ideiglenes Appváltó (`src/app_switcher.py` + `src/toplevels.py`):**
  - Közvetlenül az alsó navigációs sáv fölött nyílik (`160 ms` `ds-switcher-in` felcsúszó animációval), vízszintesen az `Appváltó` gombhoz igazítva (követve a sáv elrendezését). Később kártyás áttekintőre cserélhető moduláris ablaklista (`zwlr_foreign_toplevel_manager_v1` / `wlrctl`, koppintás = `activate`, `×` = `close`).
- **Gesztusok (`lisgd`):**
  - **Négy szélmozdulat (26. kör):** alulról fel = mindig a Kezdőlap, teljes képernyőből is egyetlen húzással; bal vagy jobb szélről be = `Vissza`, mint a gomb; felülről le = csak a teljes képernyőből lép ki, máshol nem csinál semmit. Nyitott saját billentyűzetnél az oldalsó húzás csak azt csukja, teljes képernyőnél csak abból lép ki. Képkeretnél az első mozdulat csak a keretet zárja.
  - **Chromium és webappok:** az oldalsó húzásunk ott nem lép, a Chromium saját, nyilas húzása dolgozik (balról vissza, jobbról előre; ehhez az ujjnak a képernyő kb. harmadát kell megtennie). Az `OverlayScrollbar` kapcsoló kell hozzá: a 15 képpontos görgetősáv elnyelné a jobb szélről indított húzást.
  - **Beállítás (`config.sh`, `gestures.sh`):** 70 egység úthossz, 2 mp időkorlát, 23° tűrés (kisebbnél a ferde húzás két irány közé esne). A `lisgd` megvárja a parancs végét, ezért mind `&`-tel indul. Vízszintes csúszka vagy kártyasor húzása közben a szélmozdulat nem lép vissza (`ds.note_h_drag`).
  - **Szélső csíkok (`fullscreen_edge.py`):** az app nem kapja meg a szélről indított érintést. Teljes képernyőn mind a négy szélen, előtérben lévő Android-appnál a két oldalon (a fejléctől az alsó sávig vagy az Android-billentyűzetig) áll láthatatlan, a kijelző 1/64-e széles réteg. Enélkül az Android Beállítások bal hasábja kapná a fókuszt, és onnan a Vissza hatástalan.
  - **Ablakfejléc (`rc.xml`, `Title` / `Drag`):** a teljes méretű, a félre tett és a kis ablak a fejlécénél húzható, az Android-ablak és a billentyűzet fölé került ablak nem. A képernyő szélén 12 egységnyi láthatatlan csík (`fullscreen_edge.py`, `title`) fogja meg a felülről lehúzott ujjat, hogy az ne rántsa el az appot; a gombokat nem takarja.
  - **A fejléc nem hoz billentyűzetet (`rc.xml`, `TitleBar` / `Press` és `Icon` / `Click` → `osk_proxy.py`):** az ide tett ujjról az app nem tud, ezért a labwc szól a közvetítőnek (`osk-titlebar` csővezeték: `t` fejléc, `m` az ikon menüje, ilyenkor a következő érintés is a labwc-é). Képernyőhely nem számít. Máshol a mező jelzése azonnal nyit, a fókuszvesztés lezár; ha 250 ms-ig semmi nem jön, a fókuszban maradt mezőre szólhatott, ezért nyit. Így a Chromium saját gombjai (vissza, menü, az aktív lap füle) is nyithatják, ha közben a címsorban marad a fókusz: a jelzésekből nem különböztethetők meg a címsortól.
  - **Kisebb ablak (`rc.xml` + `small_window.py`):** a kisebb méretet a labwc tárolja. Az ablakszabály a teljes méret előtt a `pth-small` régiót (17% / 66%) adja meg neki, így az első visszaváltás már oda visz; a gazda saját mérete ezután felülírja. A gomb `UnSnap`-pel vált vissza, nem `ToggleMaximize`-zal, mert a régió a teljes méret alatt is az ablakon marad. A `small_window.py` csak a váltás után lép: 90% fölötti tárolt méretnél újra a kétharmad jön, a legkisebb mérete miatt kilógó ablak középre kerül. A billentyűzet régióval, a szélre húzás a labwc saját félre tételével méretez, ezért a tárolt méretet egyik sem rontja el. A félre tett ablakhoz a `small_window.py` nem nyúl.
  - **Ablakok mozgása (`window_motion.py`, `live_home.py`):** ami méretet vált, a mostani helyéről a leendőre megy (260 ms, közös görbe); ami lekerül, a csempéjébe repül; ami bezárul, helyben tűnik el (200 ms).
    - *Menete:* a méretgomb és a duplakopp a `window-size.sh`-n és egy csövön át szól a felületnek (ha az nem fut, a labwc azonnal vált). Elkészül a képernyőkép, az élő kép rétege eltakarja az ablakot, alatta a labwc a `W-C-A-t` paranccsal vált, a réteg pedig a képet viszi a helyére, és 100 ms alatt elhalványul a valódi ablak fölött.
    - *A végső hely a labwc-től jön:* a `W-C-A-p` a rejtett mutatót az ablak két sarkába és a közepére viszi, a réteg pedig a belépéseiből olvassa ki a téglalapot. Kilógó ablaknál a hely nem olvasható, ott azonnali a váltás.
    - *A kép:* a fejléc állandó magasságú, a bal fele balra, a gombsora jobbra tapad; a tartalom arányosan méreteződik, a felesleg levágódik. Lassú appra legfeljebb 0,5 mp-et vár. Más látszó ablak mögött kicsinyítéskor a valódi háttér látszik.
    - *Azonnali váltás marad:* ahol az élő kép sem indulhat, nyitott billentyűzetnél, a saját fejlécű (GNOME) appok duplakoppintásánál és a fejlécnél lehúzásnál (az a labwc saját mozgatása).
    - *Félre (ablakmenü) és teljes képernyő (`Scenes`, `Scene`):* a végső hely előre ismert. A réteg az ablak képét a helyéről a helyére viszi, a mögötte lévő ablak 94%-ról nyílik ki, amikor már kirajzolta magát (200 ms). Alatta a `Placer` teszi helyre a valódi ablakot. Teljes képernyőnél a fejléc és a sáv kiúszik, a képük a visszaútra megmarad. Más látszó ablak mellől félre téve azonnal vált, mint a szélre húzás végén.
    - *Egyetlen ablak (`put_down`, `vanish(one=True)`):* ha a kis, félre vagy negyedbe tett ablak mellett más is látszik, a lerakás és a bezárás csak azt viszi el. A réteg ilyenkor átlátszó: a mozgó kép mögött a valódi képernyő látszik, a többi ablak a helyén marad, és nem nő meg.
    - *Megszakítás:* mozgás közben ugyanaz a gomb a végén fordul vissza (kétszer nyomva semmi). A Kezdőlap a képet onnan viszi el, ahol tart; ha a másik ablak már előtűnt, és bezárásnál vagy az Appváltónál is, előbb a helyére ér minden.
    - *Próba:* `tests/motion_probe.py` (képsorok, késő kockák, nyugalmi terhelés, szivárgás).
  - **Kilépő takarás (`app_exit.py`):** a fejléce a képernyő friss képe, így nem ugrik. Kis ablaknál nincs takarás, mögötte a Kezdőlap él.
  - **A sáv gombjáról indított felhúzás (`bar_touch.py`):** a saját sáv maga dönti el, hogy koppintás volt-e, ugyanezzel a határral. A tartalék waybar már az ujj letételekor elindítja a gomb parancsát, így a Python indulása belefér a koppintásba. A parancs a hatása előtt megkérdezi az `osk_proxy.py` érintésfigyelő szálát, és csak akkor lép, ha az ujj 24 egységen belül maradva felengedett. A húzás akkor sem süti el, ha az ujj a gomb fölé visszatérve enged fel. A parancsot az indulási ideje köti az érintéshez; egérnél (VNC) nincs érintés, ott azonnal lép. A sáv 56 egység magas, a `lisgd` szélsávja 50: a fölső csíkról indított felhúzást a figyelő viszi a Kezdőlapra (`nav.py edge-bar`).
  - **Fény a két szélen (`edge_glow.py`):** a `bar_touch.py` olvasójából kapja az ujjakat, és az `osk_proxy.py` folyamatában, saját szálon rajzol. A mozdulatot továbbra is a `lisgd` hajtja végre; a fény ugyanazokkal a határokkal dönt (a tesztje a `gestures.sh` beállításaival veti össze), azt is követve, hogy a `lisgd` balról fölfelé és jobbról lefelé 22°-nál, a másik irányban 23°-nál vált ferdére. Visszavitt, 2 mp-nél lassabb vagy ferde húzásnál visszagyengül.
    - *Szín:* semleges, a világos jel sötét alapon (`edge_glow.COLORS`); halványabb, ha a Kezdőlap van elöl, és nincs rajta mit bezárni (`nav-state.json` `menu`). Ha nem biztos, a világosabb.
    - *Nincs fény:* Chromiumban és webappban (kivéve teljes képernyőn, nyitott billentyűzetnél, Gyorsbeállításoknál és Appváltónál, mert ott a húzásunk lép), képkeretnél, takarítási zárnál (`clean-lock.pid`), csúszka vagy kártyasor húzásakor (`h-drag`).
    - *Réteg:* 1×1-es `OVERLAY` réteg a sarokban, két alfelülettel; a textúrát a kompozitor méretezi (`wp_viewporter`, `wp_alpha_modifier_v1`), érintést és fókuszt nem kap. Csak húzás közben létezik, az ablakonként készülő app-előnézetekbe nem kerül bele.
    - *Idők:* erősödés 90 ms, gyengülés 150 ms, eltűnés 180 ms (érvényes), visszahúzódás 220 ms (érvénytelen). Kikapcsolt animációnál csak az érvényes húzásnál jelenik meg, mozdulatlanul.
  - **Élő kép az alulról felhúzáshoz (`live_home.py`):** app fölött az ujj letételekor elkészül a képernyő app-részének képe (állandó `wlr-screencopy` kapcsolat) és a Kezdőlapé, 12 egység felfelé mozdulásnál pedig megjelenik a launcher `OVERLAY` rétege. Az ujjat a `bar_touch.py` foglalata adja (`live` feliratkozás, csak az alulról induló ujj). Az app a húzás alatt a helyén marad és fut.
    - *Mozgás:* `p = min(1, út / 520)`; a kép mérete `1 − 0,62·p`, a Kezdőlapé 1,08-ról 1-re megy, és 60%-os sötétből kivilágosodik. Elengedés után 280 ms alatt a csempéjébe repül (csempe nélkül középen tűnik el), mégse 220 ms.
    - *Mögötte él a Kezdőlap (`HomeView`):* egyszer teljes képként készül el, utána csak a változott kártya rajzolódik újra, amikor a videokártya ráér (`PATCH_REST`, `PATCH_WAIT_S`), mert a kirajzolás megvárja. Amíg a réteg kint van, a widgetek óráját is ez hajtja.
    - *Mikor elég:* ugyanaz a 70 egység és dőlés, mint a `lisgd`-nél (a tesztje összeveti), de időkorlát nélkül. A `lisgd` ugyanebből a húzásból jövő kérését a `go_home` eldobja.
    - *Vége:* az app a réteg alatt kerül le (`go_home(on_gone=…)`, kilépő takarás nélkül), a réteg a Kezdőlap új képkockái és a billentyűzet lecsúszása után tűnik el, legkésőbb 2 mp múlva.
    - *Kezdőlap gomb:* ugyanez a mozgás magától, 330 ms alatt. A sávra tett ujjnál már elkészült képpel, a felengedéskor indul (a gomb később érkező parancsa ilyenkor hatástalan).
    - *Lerakás gomb:* ugyanaz, mint a Kezdőlap gomb, de a kép a koppintáskor készül (kb. 60–85 ms). Ahol az élő kép nem indulhat, a kilépő takarás jön. Az X-é marad a helyben eltűnő takarás: ami a csempébe repül, az fut tovább, ami helyben tűnik el, az bezárult.
    - *Újranyitás a csempéről:* a Kezdőlapra lépéskor megőrzött kép (ablakonként, legfeljebb 4, 30 percig, csak a memóriában) 280 ms alatt a csempéből teljes méretre nő. Az ablak a réteg első képkockája után jön elő, és 100 ms-os áttűnéssel veszi át a helyét; ha 1,2 mp-ig sincs kint, az indítókép vár tovább. Nyitott billentyűzet képe nem őrződik meg. Ha a Kezdőlap mellett vagy a sáv alatt más ablak is látszik, a réteg átlátszó, és az ablak a mozgás végén jön elő; ami egy kis vagy félre tett ablak mellett már látszik, az mozgás nélkül csak előre jön. A sáv bármelyik gombja és a Kezdőlap másik gombja azonnal leállítja.
    - *Nincs élő kép* (marad a régi út): kikapcsolt animáció, processzoros rajzolás, fekete vagy 120 ms-nál később elkészülő kép, Kezdőlap, Beállítások, Appváltó, Gyorsbeállítások, képkeret, takarítási zár, induló vagy épp távozó app.
  - **Felhúzás és megállás = Appváltó (`switcher_flight.py`):** a `lisgd` tartást nem ismer, ezért a `live_home.py` figyeli ugyanazt az ujjat, 30 ms-onként, csak amíg felfelé elindulva lent van.
    - *Megállás (`Still`):* a 70 egységes határ fölött 0,3 mp, 9 egységnyi remegéssel; ha az idő két felének átlagos helye 3 egységnél jobban eltér (20 egység/mp fölött), az még húzás.
    - *Mozgás (`Flight`, 300 ms):* az Appváltó ablaka először ugyanazt a képet mutatja, mint az élő réteg, és csak utána tűnik el a réteg; innen egyetlen ablak mozog. A kép a kártyájába simul, a fejléce közben levágódik (a többi előnézeten sincs), a félre tett ablak a saját helyéről indul. A fátyol az út 55%-ára teljes, a Kezdőlap képe csak utána tűnik el mögüle. A friss előnézet a mozgás után készül, és átúszva veszi át a helyet (`Landed`).
    - *Egy mozdulat, egy művelet:* a mozdulat elhasználtnak számít (`bar_touch.note_spent`), a `lisgd` elengedéskor indított `nav.py` parancsa az indulási ideje alapján eldobja magát (`gesture_spent`).
    - *Élő kép nélkül* (kikapcsolt animáció, processzoros rajz, késő kép, Kezdőlap) az Appváltó a szokásos módján nyílik. Nyitott panelnél, képkeretnél, takarítási zárnál, első indításkor és betöltés közben a megállás semmit nem tesz.
    - *Teljes képernyős app fölött* az Appváltó az alsó sáv helyét is kitölti.
    - *Az Appváltóban* a szélsávból befelé húzott ujj a Visszáé, nem a kártyasoré (`is_edge_pull`): a görgetése közben a Vissza nem lépne.
  - **Egér (VNC):** a sávról húzott egeret a `bar.py` adja át (`pull`), a Kezdőlap ugyanazt teszi vele, mint az ujjal. Gesztusoknál a két szélen `2` képpontos csík (`fullscreen_edge.py`) fogja a befelé húzást; panel nyílásakor újra legfelülre kerül.
  - **Melyik csempéé az ablak (`running_apps.tile_rank`):** pontos azonosító, azonos app, névminta; ezen belül a hosszabb nyer. A címből lett mintánál a gépnév egésze számít. Próba: `tests/gesture_probe.py`.
- **Későbbi körök (tervezett sorrend):** 2. Gyorsbeállítások központ + Most szól + rendszer-pirula + takarítási zár; 3. Appváltó kártyás áttekintő + ablakfejléc + app újraindítás; 4. Egységes kereső, auto-visszatérés a Kezdőlapra, szövegméret, érintési hang + lenyomás-effekt, indítóképernyő.

> Új/finomított tokenek indoklása: `wb_height` (`56 dp`), `wb_btn_h` (`52 dp`), `wb_btn_min_w` (`68 dp`),
> `wb_icon` (`28 dp`), `RADIUS["wb_btn"]` (`18 dp`),
> `switcher_w` (`500 dp`), `switcher_row_h` (`68 dp`), `switcher_icon` (`40 dp`), az alsó navigációs sávhoz
> és az alulról nyíló Appváltóhoz.

### 4. lépcső – Ablakfejléc (labwc) és valódi teljes képernyő (v0.3, A + B)

Megmaradó ablakkezelési funkciók (egyik sem változott): címsor-húzás, duplakopp a címsoron
(teljes méret ki / be), szélre pattintás (`snapping`, felülre = teljes méret), `minimumArea`,
`W-A-r` / `W-A-l` / `W-A-p` álló / fekvő váltás, kicsinyítés / teljes méret / bezárás (Androidnál
a meglévő `android.py toggle-window` / `close-active` útvonallal), a Launcher alul rögzítve
(`ToggleAlwaysOnBottom` + `fixedPosition`), az egyablakos Android (`multi_windows=false`,
`no_background_subsurface=true`, a SurfaceView-hibák miatt) és a `waydroid*` illesztés.

- **Saját labwc téma (`pi5-touch-home`), a dizájnrendszerből generálva:** `design.build_labwc_themerc`
  + `design.wm_button_files` → `~/.local/share/themes/pi5-touch-home/labwc/` (`themerc` + SVG
  gombképek) és `~/.config/pi5-touch-home/labwc/themerc-override`. Témaváltáskor a
  `display.sync_waybar_theme` a waybarral együtt újragenerálja, a `labwc --reconfigure` viszont csak akkor
  megy ki, amikor látszik is (`theme_reload_due`: van keretes ablak elöl), különben megvárja; friss telepítésen a `display.py prepare` / `apply` készíti el (tartalék: a `config.sh`
  statikus `themerc-override`-ja). Betű: `Ubuntu Sans` félkövér (`wm_title`, `15 dp`).
- **Elrendezés (`WM_LAYOUT = icon:shade,max,iconify,menu,close`):** balra az app ikonja és a
  címe, jobbra `⛶` Teljes képernyő, `▢` Teljes
  méret (teljes méretben `win_restore`), `_` Kicsinyítés, egy üres rés, és a jobb szélen az `X`.
- **Miért nem 7 egyedi gomb:** a labwc fejléce csak a beépített gombtípusokat ismeri (`icon`, `menu`,
  `iconify`, `max`, `close`, `shade`, `desk`), saját gombot nem. A ki nem használt típusokat
  átkötöttük: `shade` → `ToggleFullscreen`, `menu`
  (`WindowMenu`) → semmi; a `desk` kimarad. Ez utóbbi adja a Bezárás előtti biztonsági távolságot, egy `1 egység`
  vékony, halvány jellel (`win_gap.svg`). Az ikonra koppintva kis ablakmenü (`pth-window`: Bal
  oldali félre, Jobb oldali félre, Teljes méret, Teljes képernyő, Kicsinyítés) nyílik. Az Android
  **Álló / fekvő** váltója nem fér a fejlécbe (nincs több gombtípus), ezért az alsó sáv kapott rá egy
  feltételes gombot (`custom/rotate`, `nav_rotate.svg`): csak akkor látszik, ha Android-ablak van elöl.
  A `W-A-r` billentyű is megmaradt.
- **Egységes `44 dp` fejléc teljes méretben is:** a labwc témának egyetlen fejlécmagassága van, a
  teljes méretű ablakra nem adható külön, vékonyabb (`32 dp`) fejléc. A `44 dp` az érintési minimum,
  ezért az összes állapotban ez marad.
- **Alapból teljes méret:** az első `windowRule` (`identifier="*" type="normal"`) minden ablakot
  teljes méretre nyit (tablet-szerűen). Az Android-ablakok és a Launcher kivételek, mert azok a saját
  álló / fekvő szabályukat kapják.
- **Elakadt Android-videó (`src/codec_heal.py`, 28. kör):**
  - *Az ok:* az Android videódekódere (OMX), hangfolyamata és `mediaserver`-e 32 bites, a zárjuk 16 biten tárolja a tulajdonos szál számát. A teljes képernyő figyelése sok rövid folyamatot indít, így a konténer számlálója kb. 30–40 perc előtérben lévő app után túllépte a 65535-öt; onnantól minden új médiaszál önmagára várt, és egyetlen videó sem indult el. A dekóder `TIMED_OUT` hibája csak következmény.
  - *Megelőzés:* a `waydroid_input.py` démonja induláskor és az `android-tune` a konténer folyamat-névterében 65535-re állítja a `kernel.pid_max`-ot (`nsenter -p`; a konténerben a `/proc/sys` csak olvasható). A gép korlátja változatlan.
  - *Gyógyítás:* a démon 3 mp-enként nézi az új `MediaCodec`-hibasort és a lejátszó állapotát (csak elöl lévő Android-appnál). Jelez, ha van hibasor, vagy ha a lejátszó 12 mp-ig ugyanott tölt. Megerősítés után (nem szól semmi, nem jön adat, van internet) a három folyamat újraindul; ha ez kevés, a YouTube újranyílik; végül kérdés az Android újraindításáról. 5 percen belül legfeljebb két próba.
- **Egy Android-app, egy ablak:** ha bezáráskor más Android-app is nyitva van, a Waydroid otthagyja a leállított app ablakát. Ezt a bezárás szünteti meg, de csak ha az app minden folyamata leállt (`_close_dead_windows`). Ha az appot közben újranyitották, 1 mp-cel később a `fullscreen_watch.py` a régit bezárja (`dead_android_ids`: mindig a legújabb az élő).
- **Valódi teljes képernyő (`src/fullscreen_watch.py`, `src/fs_transition.py`):** az elöl lévő Android-app immerzív módját
  (pl. YouTube-videó) a root segéd `waydroid-fswatch` alparancsa figyeli. A meglévő tartós
  `lxc-attach` csatornán `0,25 mp`-enként lekérdezi a legfelső ablak valódi attribútumait
  (`fl=` `FULLSCREEN`, `vsysui=` `FULLSCREEN` / `HIDE_NAVIGATION`, `requestedVisibilities=` `-statusBars` / `-navigationBars`,
  nem a `LAYOUT_*` elrendezési flageket; `mCurrentFocus` csomaggal és `cur=WxH`-val), és csak változáskor küld sort (`pkg=` tokennel). (Az `mTopIsFullscreen` Waydroidban a `policy_control=immersive.full=*` miatt Play Áruházban, Beállításokban és Shorts után a YouTube kezdőlapján is hamisan `true` volt.) A figyelő erre `zwlr_foreign_toplevel`
  `set_fullscreen`-t hív: se fejléc, se alsó sáv, és az ablak nem méreteződik át, így nincs fekete
  sáv. Kilépéskor visszaállítja. A lekérdezés csak akkor fut, ha Android-ablak van elöl, alvó
  (fagyasztott) Androidot nem ébreszt, az eseményhurok pedig `select`-alapú (üresjáratban 0 tick
  CPU). Billentyűzet- és rendszerpárbeszéd-fókusznál nem kapcsol. Belépéskor és kilépéskor (a kézi `⛶` gombnál is) a `fs_transition.py` memóriába (`memfd`) rögzített pillanatképet 280 ms alatt aránytartóan növeszt / zsugorít (`EASING["out"]`), majd 140 ms alatt áttűnik az élő képbe (időkorlát: 2,5 mp; kikapcsolt animációnál azonnali).
- **Az Android saját sávjai (`src/android_bars.py`, 71f. kör):** ablakban a mi fejlécünk és alsó sávunk alatt foglalják a helyet; a fejléc `⛶` gombjával kért teljes képernyőn eltűnnek, és az app a helyüket is kitölti.
  - *Két külön állapot:* a gazda kérése (`manual`) és az app saját teljes képernyője (`android_fs`). Csak az elsőnél rejtünk. Ha a kettő egyszerre áll (videó a gazda teljes képernyőjén), a Vissza előbb az appot lépteti, a gazdáé marad; nyitott Android-billentyűzetnél ugyanígy.
  - *Hogyan:* a Waydroid Androidja (13) a `policy_control` pontosan két értékét figyeli (`immersive.full=*`, `immersive.status=*`), appra szólót (`immersive.full=<csomag>`) **nem ismer**. Ezért a `*` csak a teljes képernyő idejére él (`waydroid-immersive`), és a `waydroid.pth_immersive` tulajdonság jelzi, hogy a miénk: Android-újraindítás után ez elvész, így a root segéd a maradványt törli. A sávmagasság rétegei váltáskor nem változnak.
  - *Panel és óra:* a lenyitás és a felső sáv tartalma végleg tiltva (`cmd statusbar send-disable-flag`), minden Android-app előtérbe kerülésekor és az `android-tune`-ban újra elküldve. A széli húzásra előbukkanó sávokat a `system_gestures_start_threshold = 0` réteg szünteti meg (egyszer íródik).
  - *Átmenet:* az Android 150–250 ms alatt jelez, az app viszont akár 0,6 mp-cel később rajzolja az új elrendezését. Ezért az app rögzített képe a fejléccel együtt csúszik, és csak akkor tűnik át az élőbe, ha az ablak valódi képe `REDRAW_STAY_S` ideje ugyanott mutatja ugyanazt.
  - *Visszaállás:* a figyelő `Keeper`-e lerakás, bezárás, appváltás, összeomlás és ébredés után az elöl lévő ablakhoz igazítja a sávokat.
- **Kilépés:** felső vagy oldalsó szélről húzás (`lisgd` → `nav.py edge-top` / `back`), alsó szélről felhúzás (`edge-bottom`:
  kilép, és rögtön a Kezdőlap jön, `leave_for_home`), VNC-nél az alsó csík utolsó `2 px`-ére vitt egér (`edge-mouse`), illetve az `Esc` vagy a
  `Vissza`. Az app által kért teljes képernyőnél (`auto=True`) a `nav.py back` **előbb** elküldi a `KEYCODE_BACK`-et az Androidnak, megvárja a kilépést, és csak utána állítja vissza a normál méretet (így egyetlen Vissza kicsinyíti a videót és nem ragad be a `suppressed`). A kézi kilépést
  az állapotfájl (`$XDG_RUNTIME_DIR/pi5-touch-home/fullscreen.json`, `suppressed`) jegyzi meg: amíg
  az app teljes képernyős marad, ablakváltás után sem ugrik vissza.
- **Átmenet-zár (`enter_blocked()`):** az app `fs=0 → 1` váltását a figyelő csak
  nyugalmi állapotban követi. Ablakmód-váltás közben és után `3,5 mp`-ig (saját `enter`/`exit` után `1,6 mp`-ig),
  illetve ha az Android kijelzőmérete nem a nyugalmi ablakméret (±8 px), az `fs=1` csak új alapállapot. Ok: a videóoldalon álló YouTube elforgatáskor magától
  teljes képernyős videóra vált – ez a mi átméretezésünk mellékhatása, nem felhasználói kérés. Visszahozáskor (Ház / Lerakás / Appváltó) az első `dumpsys` válasz `reconcile=True`-val összhangba hozza az ablak és az app állapotát.
- **Egeres kilépő csík:** minden bekapcsoláskor új `Gtk.Window`; kiváltáskor nem rejtjük el a mutató
  alatt (a GTK a mutató alatt elrejtett, majd újra megjelenő felületnél nem ad belépési eseményt).

> Új tokenek indoklása: `wm_bar = 44 dp` (érintési minimum, egyben a fejléc magassága),
> `wm_btn_w = 48 dp` (a gomb szélesebb, mint magas, így könnyebb eltalálni. `52 dp`-vel az álló,
> 9:16-os Android-ablakon (`372 px` 720p-n, `558 px` 1080p-n) a labwc elhagyta a `⛶` gombot; `48 dp`-vel
> az ikon és mind az 5 gombhely kifér, ezt egységteszt őrzi), `wm_btn_gap = 2 dp`, `wm_pad_x = 4 dp`,
> `wm_glyph = 22 dp` (a `28 dp`-s alsó sávnál kisebb, mert a fejléc másodlagos), `wm_title`
> (`15 dp` / 600), `RADIUS["wm_window"] = 10 dp` (`cornerRadius`). Színek: a fejléc
> mindig a paletta `bar` színe (egy anyag az alsó sávval), az aktív ablakot a világos cím és a `mark` színű keret
> jelöli, az inaktív cím `dim` (`≥ 4,5:1`), az ablakmenü a `plate` / `sel` színekből áll.

### 5. lépcső – Szélre húzható ablakok és kártyás Appváltó

**Szélre húzható ablakok (`rc.xml`, `<snapping>`).** Az ablakot a fejlécénél a szélre húzva, elengedéskor a labwc teszi oda:

| Hová | Mi lesz |
|---|---|
| bal vagy jobb szél (36 egység FullHD-n) | a képernyő fele |
| sarok (96 egység) | negyed |
| felső szél | teljes méret |
| máshol | ott marad, a saját méretében |

- **Kijelölés:** húzás közben a labwc rajzolja, pontosan a leendő helyen, a sáv fölött. A színe a kiemelőszín 30%-os kitöltéssel és
  kettős kerettel (`snapping.overlay.edge.*`, a `design.build_labwc_themerc` írja), így sötét és világos háttéren is látszik.
- **Minden ablak önálló:** nincs pár és nincs osztó. A félre tett ablak a fejlécénél elhúzva, vagy a ▢ gombbal teljes méretre, onnan
  újabb nyomásra a saját kisebb méretére vált; teljes képernyőből a felébe tér vissza. A széleinél méretezve szabad ablak lesz belőle.
- **Mi kerül le:** ha a nem teljes méretű ablak mellett más is látszik, a Lerakás, a Bezárás és a sáv ikonja csak azt az egyet viszi
  el (`toplevels.seen_beside`, `NavigationController._others_seen`). Teljes méretűnél, vagy ha más nem látszik, a Kezdőlap jön. A
  Kezdőlap gomb és a felhúzás mindent lerak. A billentyűzet fölé húzódott teljes méretű ablak teljes méretűnek számít (`lifted`).
- **Amit a labwc (0.20.2) nem tud:** nem jelzi, hogy egy ablak félre került; a parancsok a `tiled` lekérdezést, a felület az ablak
  mért helyét használja (`window_motion.is_tiled`). Az alsó szélt nem lehet külön kikapcsolni: oda húzva az alsó felet adja.
  A saját fejlécű (GNOME) appokat csak egérrel mozgatja, ujjal nem.
- **Android:** mindig teljes méretű, nem húzható és nem tehető félre.
- **Próba:** `tests/snap_probe.py` (kijelölés képei, a teljes menet, gépelés félre tett ablakban).

**Kártyás Appváltó (`src/app_switcher.py`).** Teljes szélességű alsó panel az alsó sáv fölött:
fejlécben cím + ablakszám, RAM-sáv (`/proc/meminfo`, `RAM: 3,9 / 8 GB`, `mark` kitöltés),
`Mind bezárása` (`ds.ConfirmButton`, második koppintásra hat) és tőle elválasztva az `56 dp`-s
kerek X. Alatta vízszintesen görgethető kártyák (`232 dp` széles, `200 dp` törzs): fej = ikon +
cím + „forrás, memória”, törzs = az app színe (`is-tint-0..7`, a csempék 8 színe) nagy ikonnal.
Élőkép nincs: a foreign-toplevel nem ad ablakonkénti képet, a `grim` teljes képernyős mentése
pedig drága és rossz ablakot mutatna. Kézmozdulatok: koppintás = előtérbe, felfelé söprés
(> `90 dp`, közben halványul) = bezárás, hosszú nyomás = „Újraindítás?” lap a kártyán. Memória:
az app folyamatának RSS-e + leszármazottai; Android (közös konténer) és webapp (közös Chromium)
esetén nem írunk számot, mert félrevezető lenne. Az aktív ablak kártyája `mark` keretet kap.
Android-ablakoknál (`waydroid.*` és egyablakos `Waydroid` + aktív csomag) az Appváltó szintén a
dokk/Összes app `android` ikonfeloldását használja (`>= 48 px`), így valódi alkalmazásikon jelenik
meg általános földgömb helyett.

**Otthon gomb és ablak (`src/home_panel.py`, `src/ha_text.py`).** A gombot az alsó sáv rajzolja
(`236 × 48 dp`), csak mentett Home Assistant-kulcsnál van kint, és az ablak a gombja oldalán nyílik. A szövegét a
launcher küldi, a szélessége rögzített, csak a név rövidül. Az ablak `OVERLAY` réteg, amely nyitva a gomb helyét is kirajzolja, ezért a kinövés
elrendezés nélkül, egyetlen `snapshot`-ból megy (`grow_rect`, `380 / 260 ms`). A panel `1056 × 584 dp`, a kisebb
képernyőhöz igazodik. A bemeneti terület a sáv gombjait kihagyja, így azok nyitott ablaknál is élnek.
Csukva nincs képkocka-óra és nincs frissítés; a gomb szövege csak változáskor íródik.
**Részletablak (`src/home_detail.py`).** Ugyanabban a rétegben, a panel közepe fölött (`600 × 476 dp`, `340 / 240 ms`).
A kártya végig a végső helyén van elrendezve, mozgás közben csak a kivágása, a háttere és az eltolása változik. A
tartalmát a `ha_text.detail()` írja le az eszköz képességeiből; csak képességváltozáskor épül újra. Húzás és léptetés
alatt a saját érték látszik, amíg a valódi utoléri. Nyitva a csempék sorrendje nem mozdul. A csempe jele a gomb mellett van.
**Aktív jelzés, fény (`src/home_color.py` a szín, `src/home_light.py` a rajz).** Egyetlen függvény, a `home_color.tone()` adja a
csempe, a függőleges csúszka és a kinövő kártya színét; a táblázatok és az OKLCH-számítás a `theme.py`-ban vannak:
- **Lámpa:** a valódi színe. Fehérnél a `WHITES` sorai közt (2000–6500 K, gyenge és teljes fényerő), színesnél a saját színe
  78–100%-os erővel, legfeljebb 0,21 krómával. Színhőmérséklet nélkül a 2700 K sora. Csoportnál az égő tagok fényerővel
  súlyozott színe; nagyon eltérő színezetnél a legerősebbé. A részben égő csoport arányosan halványabb.
- **Klíma, fűtés:** az üzemmód színe (`CLIMATE`), automatánál azé, amit épp csinál (`hvac_action`). Ha vár: 82%-os erő, a
  felirat végén „vár”. A kiválasztott üzemmódgomb ugyanezt a színt kapja.
- **Minden más:** a kiemelőszín (`on`, `on_fg`, `on_dim`), sima felületként.

A felső fény a csempe színének világos változata (55% fehér): egyetlen fehér kép, színenként csak az ereje más. A szöveg a szín
nagyon sötét változata (`theme.ink`), legalább 4,5:1; a színezete lépcsős, így folyamatosan változó fénynél is csak néhány tucat
ikonkép készül. A csempe a Home Assistantot magától követi (másodpercenként egy új cél), 0,25 mp alatt vált, a nem látható
eltérésért nem mozog; csukott ablaknál semmi nem fut. Derengés és színes fény nincs körülötte. Az
árnyék egyszer elkészített, méret szerint közös kép (legfeljebb `MAX_IMAGES`), képkockánként nincs elmosás. A figyelmeztető szín `warn`.
**Forma.** Ablak, részletablak, csúszka sarka 30, csempe 20, gomb és választó 22 (belül 20), sáv sora 18 dp. A Kedvencekben a
szoba neve az alsó sorban áll; az érzékelő értéke vékony, nagy szám, a hossza szerint kisebb.
**Csoportok (`ha_model.py`).** Csoport az a lámpa, kapcsoló, redőny vagy ventilátor, amely az `entity_id` vagy a
`group_entities` jellemzőjében felsorolja a tagjait; mindig a végső tagok számítanak. Alapból az látszik, amelynek
legalább két tagja és szobája van (saját, vagy a tagoké közös), vagy amelynek a tagjait a Home Assistantban rejtették el.
Név, gyártó vagy nyelv alapján semmi nem dőlhet el.
**Sorrend és rendezés (`ha_model.arranged`, `src/home_arrange.py`).** Alapsorrend: a kijelző szobája, a HA szobasorrendje,
azon belül csoport, lámpa, konnektor és kapcsoló, egyéb, érzékelő. A saját sorrend a `ha-devices.json` `order` mezőjében
van laponként. Rendezés közben a rács nem rendeződik újra, csak a csempék rajza tolódik el; a képkocka-óra áll, ha
semmi nem mozog. Nyitott ablaknál csempe magától nem mozdul el.
**Hőmérséklet-oldal (`ha_temps.py` számol, `home_temps.py` rajzol, `home_day.py` a napi ablak, `settings_temps.py` a
beállítása).** A választott minta az „Óriás hőmérő”: fokonként egy sík színsáv (°F-es házban két fokonként, a szín
mindig Celsius szerint), a szobák doboz és ikon nélkül, saját oszlopban, csak függőlegesen mozognak. A skála 5–12 sáv, a
többséghez igazodik, a kilógó szoba a szélén áll nyíllal. Az egész egy kézzel rajzolt elem, elrendezés mozgás közben
nincs; a napi görbe egyszer készül el képként. A választott időtartam (6, 12 vagy 24 óra, `ha_temps.RANGES`) a napi rács
végéből egy szakasz: az idősáv, a skála és a lejátszás ebből számol, új kérés nem kell hozzá. Az elmúlt nap egy közös `recorder/statistics_during_period` kérés, amiről
nincs statisztika, ahhoz egy `history/history_during_period`; csak nyitott oldalnál, 5 percenként (`watch_history`).
Alapból szobánként egy hőmérő van kint: a HA-ban megadott, különben az első látható; más célú gép (`ha_model.machines`)
csak kérésre, de a levegőt mérő érzékelők (CO₂, szálló por, mozgás) nem tesznek géppé egy eszközt. A döntések a
`ha-devices.json` `thermo_on`, `thermo_off` és `outside` mezőjében vannak.
**Kinövő kártya (`home_detail.Card`).** Minden részletablak ebből készül; záráskor annak a mostani színére és helyére megy,
amiből kinőtt.
**A sáv `:hover` stílusa csak elmúló animáció lehet:** érintés után a kiemelés a gombon maradhat.
**Sorgombba nem kerülhet másik gomb** (a külső elvinné a koppintást): `ds.split_row` teszi mellé.

### 6. lépcső – Gyorsbeállítások központ, fényerő, Most szól, pirula és takarítási zár (v0.3)

**Gyorsbeállítások központ (`src/quick_settings.py`, `gtk4-layer-shell`).** Az alsó sáv jobb
szélén lévő állapot-buborék alulról, a külső szélére igazítva, az alsó sáv fölé nyitja a felületet
`Gtk4LayerShell.Layer.OVERLAY` rétegen (`KeyboardMode.ON_DEMAND`, `exclusive_zone = -1`), így a háttér-sötétítés (`ds-modal-backdrop`) a teljes képernyőt egyenletesen elsötétíti az alsó sáv (`waybar`) fölött a dokk sávjában is, miközben a `waybar` érintetlen marad.
Így a panel nem ablak (`toplevel`), nem jelenik meg az Appváltóban, nem zavarja az egymás
mellett álló ablakokat és a `waydroid-fswatch`-ot, és valódi teljes képernyős Android/Linux appok fölött is
látszik. *(Fontos technikai szabály: `libgtk4-layer-shell.so.0` betöltése `ctypes.CDLL` +
`RTLD_GLOBAL` útján, szigorúan a `import gi` előtt történik a `launcher.py` és a `clean_lock.py`
folyamatokban; globális `LD_PRELOAD` tilos, mert a GTK3-as `waybar` összeomlik tőle.)*
Bezárás: mellé koppintás, lefelé söprés, a felső *Vissza* vagy a *Gyorsbeállítások* gomb újbóli
érintése. Fölépítése fentről lefelé:

Cím nincs, felül a fogantyú áll. A panel sarka 28, a belső margója 14, minden rés 10 dp; a legnagyobb méretnél is elfér görgetés nélkül.

1. **Feltételes zenesor (`src/mpris.py`, 70 dp, felül):** D-Bus MPRIS2 figyelővel borító (`load_cover`, ha van), cím, előadó és keret nélküli
   Előző / Lejátszás-Szünet / Következő gombok; csak aktív lejátszónál látszik, felül áll, így megjelenése nem mozgatja a többi elemet.
2. **Hat gomb, 3 × 2** (20-as sarok; `.is-compact`: alacsonyabb): *WiFi*, *Bluetooth*, *Időzítő* (futás közben kitöltve, a hátralévő idővel), *Képernyőkép*, *Képkeret*, *Takarítási zár (`30 mp`)*. A *WiFi*, a *Bluetooth* és az *Időzítő* koppintásra belső lapot nyit, a többi művelet; hosszú nyomás = a megfelelő Beállítások-oldal.
3. **Csúszkasorok (`ds.Slider`, `auto_hide_value=True`):** a % csak állítás közben látszik, 1,2 mp-cel elengedés után halványul el. A *Hangerő* mellett kerek némítás gomb és nyíl (**Hang** belső lap: HDMI + párosított BT hangeszközök, nem hangeszközök kiszűrve, automatikus BT-váltás, Bluetooth-beállítások); alatta a *Fényerő* (ha nem állítható, **Megjelenés** sor) mellett kerek sötét mód gomb (automatikus témánál a most láthatónak az ellenkezőjére vált kézi módban) és nyíl (**Megjelenés** belső lap, a Beállításokkal közös `AppearancePicker`). A két belső lap `NavStack` (`hhomogeneous`/`vhomogeneous`) alatt, azonos panelmérettel csúszik oldalra.
4. **Alsó sor:** balra *Kikapcsolás* (fölötte kis menü a `power_menu.PowerActions` közös logikájával, teljes képet sötétítő `dim_cover` réteggel), középen a mai dátum, jobbra *Beállítások* gomb frissítés pöttyel. A Kezdőlap felső sávjáról eltűnt a Beállítások és a Kikapcsolás gomb; a CPU-grafikon a jobb szélre került, frissítésnél külön „Frissítés” kapszula jelenik meg.

**Zárás és vissza.** `QuickSettingsPanel.close()` az egész panelt zárja (a billentyűzet gombja, a `close-quick-settings`),
`go_back()` egy lapot lép (Vissza mozdulat, fejléc nyila, Esc). A kettőt keverni nem szabad: a billentyűzet a nyitva maradt panel mögé jönne.

**Időzítő lap (`src/timer_page.py`, `src/timer_wheel.py`).** Két dob egyetlen saját rajzú elemen, fölöttük két átlátszó érintőmező
(két ujjal egyszerre is tekerhető). A `Wheel` GTK nélküli: a pörgés pontosan az elengedés sebességével indul, és egyetlen
`(1 − s)⁴` íven ér egy egész értékre, ezért nem lendül túl. A számjegyek méretenként egyszer elkészített képek: szövegként a GTK minden
nagyításhoz új betűkészletet tartana meg. Futás közben a két középső szám nő bele a visszaszámlálásba (`MOTION["timer"]`), a gombsorok
egymás után cserélődnek. Képkocka csak mozgás közben készül; az idő a launcher egyetlen számlálója (`countdown.py`).
Hang: a lap a `click_link.py` foglalatán a futó `keyclick.py`-tól kér kattanást; amíg a kapcsolat él, a hangfolyam nyitva áll.

**WiFi és Bluetooth lap (`src/net_page.py`, `src/net_model.py`).** A `NetModel` GTK nélküli, és egy van belőle: a gyorspanel, a Beállítások
és a csempék ugyanazt az állapotot nézik, ezért egyszerre csak egy keresés és egy művelet fut. Parancs csak háttérszálon indul, és csak
amíg egy lap látszik; a lap vagy a panel zárása a Bluetooth-keresést is leállítja. A kapcsoló azonnal átáll, hiba esetén visszaáll. Frissüléskor
a látszó sorok a helyükön maradnak, az új a végére kerül (`netops.keep_order`), rendezés csak megnyitáskor van. A Bluetooth lap megnyitása
semmit nem kapcsol be, és szóló BT-hangnál csak gombra keres. A sorok előre elkészülnek, csúszás közben nem változnak.

**Jelszó lap.** Az egyetlen lap, ahol a panel mérete változik (`PanelForm`): összemegy, és a billentyűzet fölé csúszik. A mező a mozgás végén
lesz aktív, a billentyűzet onnan indul, így nem akasztja meg a csúszást. A billentyűzet ilyenkor az `OVERLAY` rétegbe kerül (`panel_field`), az
alatta lévő app mérete nem változik. A jelszó az `nmcli` bemenetére megy, parancssorba, naplóba, üzenetbe nem; a lap elhagyása kiüríti a mezőt.
Próba: `tests/net_probe.py` (utánzott `nmcli` és `bluetoothctl`), `tests/leak_probe.py halozat`.

**Billentyűzet és rétegpanelek (`src/osk_proxy.py`, `OskTapGate`).** A panel nem ablak, ezért alatta az app
marad az aktív ablak. A panelre vagy koppintható üzenetre tett érintés nem számít az app mezőjébe tett
koppintásnak, így a bezáráskor visszatérő fókusz nem nyit billentyűzetet. Ha a panel nyitásakor a billentyűzet
kint volt, bezárás után visszajön.

**Egységes fényerő (`src/display_brightness.py`, `src/pi5-touch-home-root` `backlight`).**
Automatikus felismerés Pi-függetlenül, kizárólag valódi módszerekkel: `/sys/class/backlight` → DDC/CI
(`ddcutil`) → `zwlr_gamma_control_manager_v1` (`wlr gamma`). Szoftveres előtét-réteg (`overlay`)
nincs; ha a kijelző egyik módszert sem támogatja (`method = None`), a korábbi mentett szoftveres
érték visszaáll (`brightness = 100`), a Gyorsbeállítások elrejti a
*Fényerő* csúszkát, a *Beállítások › Kijelző* oldal pedig egyetlen sort
mutat: *„Ez a kijelző nem támogatja a fényerő állítását.”* A korábbi
színmelegítés kikerült; ha a monitor R/G/B erősítését átírva hagyta (`ddc-gains.json`), a Kezdőlap indulása vagy
az eltávolító egyszer visszaírja az eredetit.

**Közös rendszer-pirula (`src/toast.py`), felső sáv és takarítási zár (`src/clean_lock.py`).**
- `.ds-toast-win` / `.ds-toast-pill`: `Layer.OVERLAY`, középre igazítva közvetlenül az alsó sáv
  fölött (`~2 mp`, egyszerre egy, kattintás-/érintés-áteresztő üres `cairo.Region()`-nel és külső
  margóval a körbefutó árnyék levágása ellen). Koppintható üzenetnél (*Képernyőkép mentve*, `5 mp`) csak
  maga a pirula fogad érintést. Jelzések: külső hangerő-változás, WiFi/BT
  csatlakozás és bontás, takarítási zár feloldása, frissítés kész.
- **Felső sáv:** a működő WiFi és Bluetooth gombja semleges, mint a többi; kikapcsolva halvány, kapcsolat nélkül kis figyelmeztető
  pötty van rajta.
- **Takarítási zár (`src/clean_lock.py`):** külön `gtk4-layer-shell` folyamat `Layer.OVERLAY`,
  `exclusive_zone = -1` és `KeyboardMode.EXCLUSIVE` beállítással: a `waybar`-t, az ablakfejléceket
  és a teljes képernyős Androidot is lezárja `30 mp`-re. Ha a folyamat leáll, a zárfelület
  azonnal eltűnik (az érintés letiltása sosem ragadhat bent); a végén automatikus feloldás +
  toast.

**Indítási védelem, biztonságos mód és Chromium PWA-k (`src/safe_mode.py`, `src/launcher-watchdog.sh`, `packages.txt`):**
- `packages.txt`: `gir1.2-gtk4layershell-1.0` mellett a `libgtk4-layer-shell0` is külön szerepel (Debian 13 trixie-ben is biztosítva a futásidejű könyvtárat).
- Opcionális modulok (`display_brightness`, `quick_settings`, `toast`, `mpris`, `clean_lock`, `gtk4-layer-shell`) hibája vagy hiánya esetén a launcher naplóz és biztonságosan tovább fut (pl. belső toast-overlay, régi hangerő-panel, belső tisztítási oldal).
- `pi5-touch-home-launcher.service` (`Restart=on-failure`, `RestartForceExitStatus=SIGTERM`) + `launcher-watchdog.sh`: összeomláskor újraindít, 3 egymást követő sikertelen indítás után pedig a minimális `safe_mode.py` ablakot indítja (elérhető benne a *Beállítások › Rendszer › Frissítés*, a hibanapló, az újrapróbálás és az újraindítás).
- Chromium PWA (`chrome-*.desktop` a `~/Desktop`, `~/snap/chromium/current/Desktop` és `~/snap/chromium/current/.local/share/applications` mappákból): a `chromium_pwa.ensure_chromium_prefs()` friss telepítésen is beállítja a `custom_chrome_frame=false` értéket (`preload.py` és `config.sh`), a `sync_webapps()` pedig átemeli, kijavítja az ikont, és a `Sync Data/LevelDB`-ből kiolvasott `--app=<start_url>` + `StartupWMClass=chrome-<host>__-Default` (+ rejtett alias `.desktop`) alakba írja át a parancsot, így a PWA-ablak is dupla sáv nélkül a egységes `44 dp`-s `labwc` fejlécet kapja; az *Appváltó* és az *Összes app › Web* szűrő is a PWA saját 512 px-es ikonját jeleníti meg (`music.youtube.*` nem ütközik a `*youtube*` mintával). Chromium policy (`RestoreOnStartup: 5`) + flag-ek (`--disable-features=SessionRestoreInfobar`, `--hide-crash-restore-bubble`) és a `chromium-prefs.py` tiltják a „Ott folytathatja, ahol abbahagyta…” sávot.
- Magyar ékezetes helynév (`locate.py`, `launcher.py`, `settings.py`, `settings_place.py`, `first_run.py`): az `ip-api.com/?lang=hu` megelőzi az ékezetlen IP-forrásokat, és a nem kézzel (`!manual`) mentett ékezetlen városneveket az Open-Meteo geokódoló (`language=hu`) induláskor ékezetesre javítja.

### Képkeret és méretfokozatok (v0.6.0)

- **Indulás:** a kompozitor `ext-idle-notify` jelzéséből (`src/idle_watch.py`), lekérdezés nélkül. A döntés egy
  helyen van (`src/photo_frame.py`); bizonytalan állapotnál nem indul, alvó Androidot nem ébreszt.
- **Kilépés:** az első érintés, kattintás vagy billentyű csak bezár. Az ablak az ujj felengedéséig (egérnél még
  `0,7 mp`-ig) láthatatlanul megmarad, hogy alatta semmi ne süljön el.
- **Forrás:** kizárólag a `Könyvtár/Képek/Képkeret` mappa, almappákkal; a Képek többi része (így a képernyőképek) soha.
  Üres vagy hiányzó mappánál a beépített háttérképek. A mappát a telepítő hozza létre.
- **Kép:** képernyőméretre kicsinyítve, legfeljebb kettő a memóriában. Fekvő kép kitöltve, álló kép középen,
  mögötte önmaga elmosva. Az óra finom sötétítésen, néha a másik alsó sarokban.
- **Mozgás:** áttűnés `1,2 mp`, csúszás, lassú nagyítás (`100–106 %`, takarékos képkockaszámmal), vegyes;
  kikapcsolt rendszeranimációnál egyszerű csere. Kilépés `200 ms`.
- **Méret:** `SIZE_STEPS` (`src/settings.py`), más mentett érték a legközelebbi fokozatra áll. A Chromium és a GTK
  szorzója az Android sűrűségéhez igazodik (`display.app_scale()`); az Androidnál csak a `font_scale` változik, a
  DPI soha, mert attól az appok telefonos elrendezésre válthatnának. Százalék a felületen nem látszik.

### Új felületi szabvány (általános)

- Minden új oldal: `ds.Page` + szakaszok; régi `chip`-rácsok helyett `Choice` / `RadioRow`,
  `Gtk.Scale` helyett `LevelCell`, „Be / Ki” gombpár helyett `SwitchRow`.

## 10. Képernyőképek

A Pi-n minden kijelzős próba a `tests/probe.py` alatt fut: saját `XDG_RUNTIME_DIR`, D-Bus és folyamat-névtér (az élő folyamatokat nem látja),
és a végén (hibánál, megszakításnál, elszakadt SSH-nál is) minden leáll, ami a próbából indult. Új próbaszkript is ezzel
induljon; a `dbus-run-session` magában megszakításkor ott hagyja a buszt a szolgáltatásaival. A próba hibái a saját mappájába mennek (`PTH_ERROR_LOG`), nem az éles `errors.log`-ba. Ha a labwc, a sáv, a billentyűzet és a felület együtt kell,
a `tests/stage.py` adja a teljes, fej nélküli színpadot ál-Home Assistanttal, szövegmezővel és álérintéssel. Az ablakok méretezését a `tests/window_probe.py` méri valódi appokkal.

Fej nélkül a Pi-n (`~/.cache/pi5-touch-home-test/`), helyben `tests/out/v03b/` (a `tests/out/` és a
`*.png` a `.gitignore`-ban van: a képeken WiFi- és Bluetooth-nevek látszanak, nem kerülhetnek a
nyilvános tárolóba). Javított 1. lépcső, 1280×720:
`b-kijelzo-light-sage.png`, `b-kijelzo-dark-slate.png`, `b-megjelenes-light-teal.png`,
`b-megjelenes-dark-sage.png`, `b-felbontas-light-slate.png`, `b-felbontas-dark-teal.png`,
`b-hang-hid-light-teal.png`, `b-hang-hid-dark-slate.png` (híd), `b-fejlesztoi-dark-teal.png`,
valamint `b-kijelzo-1080-light-teal.png` (FullHD, azonos fizikai méret, éles ikonok).

```
bash run-headless.sh 1280x720 b-kijelzo-light-sage.png PTH_DEMO_PAGE=settings:kijelzo PTH_DEMO_THEME=light
```

2. lépcső, A kör (`tests/out/v03c/`, ál `nmcli` / `bluetoothctl` adatokkal): `01-halozat`,
`02-wifi-lista`, `03-wifi-jelszo`, `04-bluetooth`, `05-wifi-mentett`, `06-hang`,
`07-hang-vilagos`, `08-kezdolap`, `09-kezdolap-sotet`, `10-csempe-szerkeszto`, `11-android`,
`12-android-appok`, `13-android-gyari`, `14-rail-fejlesztoi` (a sáv alján lévő kategória is
látható helyre görgetődik). Egy aloldal-művelet kiváltása képhez: `PTH_DEMO_CALL="halozat._open_password Hálózatnév"`
(csak `PTH_TEST` mellett).

2. lépcső, B kör (`tests/out/v03d/`, ál `nmcli` / `bluetoothctl` adatokkal, világos és sötét
vegyesen): `01-szolgaltatasok`, `02-bemondasok`, `03-smb`, `04-smb-jelszo`, `05-ssh`, `06-vnc`,
`07-hely-ido`, `08-hely`, `09-idozona`, `10-rendszer`, `11-frissites`, `12-orajel`,
`13-nevjegy`, `14-hang`, `15-halozat` (az A kör apró javításai), `16-fejlesztoi`,
`17-fejlesztoi-vilagos`, a varázsló öt lépése (`20-varazslo-1-dark` … `24-varazslo-5-dark`,
váltakozó témával) és `25-varazslo-wifi-jelszo-light` (jelszavas hálózatra koppintva).

```
bash run-headless.sh 1280x720 21.png PI5TH_FIRST_RUN=1 PI5TH_FIRST_RUN_NOWIFI=1 PI5TH_FIRST_RUN_STEP=1 PTH_DEMO_THEME=light
bash run-headless.sh 1280x720 25.png PI5TH_FIRST_RUN=1 PI5TH_FIRST_RUN_NOWIFI=1 PTH_DEMO_FR_WIFI_PW=Hálózatnév
```

Javítókör (`tests/out/v03e/`, 1280×720, ál `nmcli` adatokkal): `01-wifi-dark`,
`02-felbontas-light` (aloldalak fejlécében csak a cím, nincs vissza gomb), a varázsló öt
lépése (`03-varazslo-1-dark` … `07-varazslo-5-dark`, egységes „N. lépés, összesen 5”
számlálóval és `.ds-foot` gombsávval), valamint `08-varazslo-wifi-jelszo-light` (felül
nyíló jelszómezővel és belső görgetésű WiFi-kártyával).

Kezdőlap a dizájnrendszerben, 1. lépcső (`tests/out/v03f/`, ál `nmcli` / `bluetoothctl`
adatokkal): `01-kezdolap-dark-sage-720`, `02-kezdolap-light-teal-720`,
`03-kezdolap-dark-slate-1080`, `04-kezdolap-light-sage-1080`, `05-kezdolap-timer-dark-720`,
`06-kezdolap-10tiles-light-720`, `07-kezdolap-auto-twilight-720`, valamint a két javítás:
`08-halozat-wifi-dark-720`, `09-halozat-root-light-720` (egységes Hálózat-összefoglaló) és
`10-varazslo-5-dark-720`, `11-varazslo-5-light-720` (barátságos tápszöveg + másodlagos
monospace `usb_max_current_enable=1` sor).

Kezdőlap újratervezése (tablet-elrendezés, `tests/out/v03g/`): `01-kezdolap-dark-hajnali-720`,
`02-kezdolap-light-erdos-720`, `03-kezdolap-dark-terrakotta-timer-720`,
`04-kezdolap-light-oboly-10app-720`, `05-kezdolap-dark-offline-720`,
`06-kezdolap-light-terrakotta-1080`, `07-kezdolap-dark-erdos-10app-1080`, valamint
`08-megjelenes-dark-720`, `09-megjelenes-light-720` (4 beépített + `~/Könyvtár/Képek` háttérválasztó).

Kezdőlap javítókör (`tests/out/v03h/`): `01-kezdolap-dark-3app-720`,
`02-kezdolap-light-10app-720`, `03-kezdolap-dark-timer-720`,
`04-kezdolap-dark-offline-720`, `05-kezdolap-light-3app-1080`,
`06-kezdolap-dark-10app-1080`, valamint `07-megjelenes-dark-sage-720` és
`08-megjelenes-light-teal-720` (egységes iPad-ikonkeretek, középre zárt dokk,
alsó óra, kártyamargó-javítás, állapotos felső sáv és kiemelőszín-minták).

Kezdőlap app-ikonok javítása (`tests/out/v03i/`, minden dokkesethez 3× nagyított `01z`–`05z`
dokk-kivágással): `01-kezdolap-dark-3app-sage-720`, `02-kezdolap-light-10app-slate-720`,
`03-kezdolap-dark-10app-teal-720`, `04-kezdolap-light-3app-teal-1080`,
`05-kezdolap-dark-10app-sage-1080` (egységes adaptív kompozitor `>= 96 px` minőségi kapuval,
8 beépített app-ikonnal, mindhárom kiemelőszínnel az `Összes app` fehér 3×3 pöttyrácson,
és pontos felső/alapvonal-igazítással), valamint `06-ikon-csere-dark-720` (*Beállítások ›
Kezdőlap › Csempe › Ikon cseréje* választó).

Összes app oldal és kör-logó javítás (`tests/out/v03j/`, `01z` + `02s/02z`, `03s/03z`,
`07s/07z`, `09s/09z` 3× nagyított kivágásokkal): `01-kezdolap-dokk-receptek-720` (tömör
piros keretet kitöltő Receptek ikon), `02-apps-dark-42app-720`, `03-apps-light-10app-720`,
`04-apps-dark-3app-720`, `05-apps-light-search-hit-720` (`idojaras` → `Időjárás`),
`06-apps-dark-search-empty-720`, `07-apps-light-filter-android-720`,
`08-apps-dark-longpress-720`, `09-apps-light-42app-1080`, `10-apps-dark-10app-1080`.

Összes app javítókör + egységes `ds.Modal` párbeszédablakok (`tests/out/v03k/`):
`01-apps-dark-10app-720` .. `10-apps-dark-42app-1080` (egysoros vezérlősáv kerekített
`entry.ds-apps-search` kapszulával, 7–8 oszlopos `60 dp` sűrű rács, magyar szóelválasztás,
átlátszó világos háttér, színes webapp földgömbök, `Számológép` és `Konzol` ikonkeret-javítás),
továbbá minden lecserélt felugró ablak sötét + világos témában (`11-modal-tile-apps-dark-720`,
`12-modal-tile-apps-light-720`, `13-modal-tile-home-dark-720`, `14-modal-tile-home-light-720`,
`15-modal-power-dark-720`, `16-modal-power-light-720`, `17-modal-ask-dark-720`,
`18-modal-ask-light-720`), valamint 3× nagyított kivágások (`01z`, `03s/03z`, `04s/04z`,
`09s/09z`, `11z`, `15z`, `17z`).

Élesben talált hibák javítva (v0.3, `tests/out/v03l/`, 720p, valódi Waydroid-ikonokkal és helyi
HA-kiszolgálóval): `01-kezdolap-dokk-alap-dark-720`, `02-kezdolap-dokk-indulo-dark-720`,
`03-kezdolap-dokk-futo-dark-720`, `04-kezdolap-dokk-hibas-dark-720`,
`05-kezdolap-dokk-futo-light-720`, `06-kezdolap-dokk-indulo-light-720` (és 3× nagyításuk `01z`–`06z`),
`07-apps-mind-dark-720`, `08-apps-android-light-720`, `09-apps-android-kereses-dark-720`,
`10-apps-indulo-dark-720` (fejléc `07s`–`10s` és 3× rács `07z`–`10z`).

Kezdőlap – hangerő gyorspanel (v0.3 A változat, `tests/out/v03m/`, 720p és 1080p):
`01-vol-panel-dark-720`, `02-vol-panel-light-720`, `03-vol-panel-muted-dark-720`,
`04-vol-panel-muted-light-720`, `05-vol-panel-drag-slate-720`, `06-vol-panel-teal-light-720`,
`07-vol-panel-dark-1080`, `08-vol-panel-light-1080`, valamint 3× nagyított kivágások (`01z`, `02z`, `03z`, `05z`, `07z`).

Alsó navigációs sáv (waybar) és ideiglenes Appváltó (v0.3, `tests/out/v03n/`, 720p és 1080p):
`01-kezdolap-dark-sage-720`, `02-kezdolap-light-slate-720`, `03-kezdolap-dark-teal-720`,
`04-chromium-dark-sage-720`, `05-chromium-light-teal-720`, `06-appvalto-dark-sage-720`,
`07-appvalto-light-slate-720`, `08-kezdolap-light-sage-1080`, `09-chromium-dark-slate-1080`,
valamint 3× nagyított alsó sáv kivágások (`01z`–`05z`, `08z`, `09z`).

Alsó navigáció finomítás – ikon-központú sáv, Bal/Közép/Jobb elrendezés, körvonalas házikó és alulról nyíló Appváltó (v0.3, `tests/out/v03o/`, 720p és 1080p):
`01-kezdolap-bal-dark-sage-720`, `02-kezdolap-kozep-light-slate-720`, `03-kezdolap-jobb-dark-teal-720`,
`04-chromium-bal-dark-sage-720`, `05-chromium-kozep-light-teal-720`, `06-chromium-jobb-dark-slate-720`,
`07-appvalto-bal-dark-sage-720`, `08-appvalto-kozep-light-slate-720`, `09-appvalto-jobb-dark-teal-720`,
`10-megjelenes-light-sage-720`, `11-kezdolap-kozep-light-sage-1080`, `12-chromium-jobb-dark-slate-1080`,
valamint 3× nagyított alsó sáv kivágások (`01z`–`06z`, `11z`, `12z`).

Ablakfejléc és valódi teljes képernyő (v0.3 A + B, `tests/out/v03p/`, 720p és 1080p, Világos és
Sötét, előtag: `720p-light-`, `720p-dark-`, `1080p-light-`, `1080p-dark-`). Fej nélküli labwc a
generált konfiggal, GTK3 próbaablakokkal: `pth-demo` (Linux, szerveroldali fejléc) és
`waydroid.com.android.vending` (szimulált Android, valódi álló 9:16-os mérettel):
`android-ablakos` (álló Android elöl, mögötte inaktív Linux fejléc, alul az álló / fekvő gomb),
`linux-max`, `linux-ablakos` (duplakopp után), `res-utan`, `linux-fs` és `linux-fs-utan`
(teljes képernyő előtte / utána), `linux-fel-bal`, `linux-fel-jobb`, `ikonmenu-elott`, `ikonmenu`,
`android-max`, `android-auto-fs` (az app kérte), `android-fs`, `android-fs-utan`, valamint
3× nagyított fejlécek: `linux-max-fejlec3x`, `linux-inaktiv-fejlec3x`, `linux-fel-jobb-fejlec3x`,
`android-max-fejlec3x`, `android-allo-fejlec3x`.
Két fél és Appváltó (ugyanott): `felek`, `felek-bal-3x`, valamint
`appvalto` és `appvalto-3x` (kártyás Appváltó, Linux + Android kártya).

Gyorsbeállítások központ, pirula, takarítási zár és Kijelző (v0.3, `tests/out/v03-qs/`, 1280×720,
Világos és Sötét): `qs-light`, `qs-dark` (látható alsó `waybar`-ral és kiemelt Gyorsbeállítások
gombbal), `qs-nomedia-dark` (MPRIS nélküli rejtett médialap), `qs-toast-light` (WiFi rendszer-pirula),
`kijelzo-dark` (*Fényerő* szakasz aktív módszerrel), `clean-lock-dark` (teljes
képernyős takarítási zár), valamint 3× nagyított kivágások (`qs-light-3x`, `qs-dark-3x`,
`qs-light-tiles-3x`, `qs-dark-tiles-3x`, `qs-toast-light-3x`).

v0.3 javító kör 1 (éles `wayland-0` `grim` képek és 3× kivágások: `tests/out/v03-fix1/`):
nyitott Gyorsbeállítások (egyenletes sötétítés az alsó sáv fölött, finom panelárnyék, ékezetes
városnév), teljes képernyős Android (`1280×720`, `(0, 0)`, felső rés és eltolás nélkül),
Chromium PWA egységes `44 dp` `labwc` fejléccel és dupla sáv nélkül, valamint Appváltó a PWA
saját ikonjával.

v0.3 javító kör 2 (`tests/out/v03-fix2/`, `tests/live_smoke.py`):
Android + `labwc` SSD keret- és fejléc-összehangolás kétlépcsős (`h-4` magasság-előkészítés + célméret)
újrarajzolással minden módváltásnál (`landscape`, `portrait`, `split_left`/`split_right`, teljes
képernyő előkészítés és duplakopp `title-double-click`), `fullscreen_watch.py` + `fswatch`
korlátozott geometriai helyreállítással (`cur=WxH`, max 3 próbálkozás), élő
`ext_image_copy_capture_manager_v1` toplevel-méret ellenőrzés a `live_smoke.py`-ban, valamint
FreeDesktop `Exec` idézőjelezés (`quote_exec_arg`) a YouTube Music PWA fejlécikonjához.

v0.3 javító kör 3 (`tests/out/v03-fix3/`, `tests/live_smoke.py`): a füstteszt tiszta állapotból
indul (minden ablak bezárva), és a videóoldalas forgatást (`20b–20e`) is ellenőrzi; két egymás
utáni éles futás `176 OK, 0 HIBA`.

Képernyő-billentyűzet javítása (`src/osk_proxy.py`, `src/ds.py`, `src/display.py`, `src/launcher.py`, `tests/out/v03-kb/`):
- **Gyökérok:** a `squeekboard` `zwlr_layer_surface_v1.set_exclusive_zone(360)` kérése minden maximalizált ablakot (`Launcher`, `Chromium`, `Waydroid`) összenyomott: a Kezdőlap elrendezése felugrott, záráskor a szűk ablakok mögött 0,5 mp-ig kilátszott a `labwc` fekete háttere, a `Waydroid` pedig átméretezéskor fekete villanást és `220 dp` sávosodást kapott.
- **Megoldás:** `osk_proxy.py` Wayland-proxy `0`-ra állítja az `exclusive_zone`-t (a Kezdőlap nem mozdul), `wl_shm` `memfd` segítségével `~160 ms`-os alulról felfelé / lefelé csúszó animációt rajzol az alsó sáv fölött (az `Animációk` kapcsolót követve), a `Beállítások` (`osk_layout.current_height()`, összes szövegmező `watch_entry` + D-Bus `Visible` figyelés) magától a billentyűzet fölé gördül, a normál `Chromium`/Linux ablakokat (`W-C-A-k` / `W-C-A-j`) pedig a nyitott billentyűzet takarásában méretezi át és állítja vissza villanás nélkül (a `Waydroid` mérete érintetlen marad). A 7–7b. körben beépített koppintás-kapu (`OskTapGate`) és érintés-figyelő (`TouchGestureTracker`) csak rövid, alig elmozduló, az app területére eső érintést fogad el koppintásnak (sáv, billentyűzet, húzás és hosszú nyomás kizárva), az egymás mellett álló ablakok közül a másikba tett első érintést átengedi, `NETLINK_KOBJECT_UEVENT`-tel követi az érintőeszköz újracsatlakozását, a Számológépben csak a sáv gombját engedi, kézi bezárás után a link-koppintást nem engedi vissza, a magyar kiosztás elrejtő gombját (`F24`) pedig a proxy az app elől kiszűri. Az `osk/gate` napló kizárólag rögzített `action`/`reason` szavakat ír (szöveg és koordináta soha).

---

## Központi navigáció, több Android-app lerakása és fekete doboz napló

### 1. Központi navigációs vezérlő (`src/navigation.py`)

A launcher teljes navigációját egyetlen állapotgép (`NavigationState`) és GTK/Wayland/Android illesztő (`NavigationController`) irányítja. Minden belépési pont (Kezdőlap, dokk, Összes app, Appváltó, keresés, alsó sáv gombjai, ablakfejléc gombjai, Android-fejléc, szélről húzás) ezen megy keresztül; szétszórt `show("home")` hívások nincsenek.

A vezérlő nyilvántartja:
- a jelenlegi helyet (`current_place`: `home`, `apps`, `settings`, `app`),
- a `Beállítások` aloldal-útvonalát (`settings_path`),
- és az `Appváltó` állapotát (`switcher_open`, `pre_switcher_place`).

> **Gazda döntése (2026-12-20):** **App alatt mindig a Kezdőlap legyen.** Ez felülírja a korábbi „oda térjen vissza, ahonnan indították” szabályt. Ha egy app (Android, Linux, böngésző) megnyílt és takar, a launcher alatta némán a Kezdőlapra vált; lerakás, bezárás (`X`), gyökér-`Vissza` és külső kilépés/összeomlás után mindig a Kezdőlap jön elő. Sikertelen indításkor marad a kiinduló oldal a hibaüzenettel. Az `Appváltó` `Layer.OVERLAY` rétegben a futó app fölé nyílik, lerakás és átméretezés nélkül.

#### Állapot-átmenet táblázat

| # | Kiinduló állapot | Esemény / gomb | Célállapot | Megjegyzés |
|---|---|---|---|---|
| 1 | Bármely képernyő / app | **Ház** (alsó sáv, `W-h`, alsó szélről húzás) | `home` | Minden aktív/háttérben lévő app-ablak lerakása (`minimize_all_app_windows`), Appváltó zárása. |
| 2 | `home` | Dokk / csempe indítás | `app` | A launcher alatta a Kezdőlapon marad. |
| 3 | `home` / `settings` / `app` | Összes app gomb | változatlan | A panel réteg, nem oldal: az app a helyén marad. Mindig tiszta állapotban, felülről nyílik, billentyűzet nélkül. |
| 4 | `home` | Beállítások gomb | `settings` (`[]`) | Főoldal. |
| 5 | `settings` | App indítása (Android / Linux / webapp) | `app` | Ha az app sikeresen takar, a launcher alatta némán `home`-ra vált; hiba esetén marad a kiinduló oldal a hibaüzenettel. |
| 6 | nyitott Összes app panel | **Vissza** | változatlan | Előbb a hosszú nyomás menüje, utána a panel csukódik. |
| 7 | `settings` (aloldal `["system", ...]`) | **Vissza** | `settings` (szülő) | Egy szinttel vissza a `settings_path` veremben (app nélkül változatlan). |
| 8 | `settings` (gyökér `[]`) | **Vissza** | `home` | Beállítások bezárása, vissza a Kezdőlapra. |
| 9 | `app` | **Lerakás (`_`)** vagy **Bezárás (`X`)** | `home` | Több nyitott appnál **egyik háttérben lévő app sem ugrik elő** (`minimize_all_app_windows`); mindig a Kezdőlap jön elő. Linux- és Chromium-ablaknál a bezárás csak kérés: a Kezdőlap akkor jön, ha az ablak tényleg eltűnt. |
| 10 | `app` (Android, mélyebb nézet) | **Vissza** | `app` | `waydroid shell input keyevent 4` az appnak; ha nem lépett ki a gyökeréből, elöl marad. |
| 11 | `app` (Android, gyökéroldal) | **Vissza** | `home` | Csak biztos kilépésnél: eltűnt az ablak, vagy a `dumpsys window displays` fókusza az Android-launcheren / másik nyitott appon áll. Ismeretlen állapotnál marad az app. Ha az ablak már eltűnt, nincs kilépő takarás, különben friss képből készül (ikonkép nem villanhat be). |
| 12 | `app` (Linux, ablak él) | **Vissza** | `app` | `Alt+Left` az appnak. |
| 13 | `app` (Linux / Android, ablak bezárult) | Ablak eltűnik | `home` | A Wayland toplevel-figyelő észleli, és a Kezdőlapra tér vissza (más app nem ugrik elő). |
| 14 | `home` / `settings` / `app` | **Appváltó** gomb | `switcher` | `Layer.OVERLAY` rétegben nyílik; futó app **nem** rakódik le és **nem** méreteződik át (videó/hang megy tovább). |
| 15 | `switcher` | Futó app kártyája | `app` | Csak bezárja az Appváltót, nincs indítókép vagy villanás. |
| 16 | `switcher` | Másik app kártyája | `app` | Közvetlen váltás, a Kezdőlap nem villan be; alatta `home` marad. |
| 17 | `switcher` | **Vissza** / **Appváltó** / üres terület | előző | Bezárja az Appváltót; ha app volt elöl, változatlanul elöl marad a fejlécével együtt. |
| 18 | `switcher` | App kártya `X` / felfelé söprés / `Mind bezárása` | `switcher` / `home` | Az app(ok) bezárulnak. A kérdező app (például mentést kér) a kérdésével előjön, több kérdezőnél egymás után. A lassan záródó app nem ugrik elő: amíg nyitva van, a kártyája látszik; az utolsó tényleges bezárulása után magától becsukódik, és a Kezdőlap látszik. |
| 19 | `home` vagy a panel (futó háttér-appnál) | Másik app indítása | `app` | Az új app elöl van; lerakásakor az előző háttér-app **nem** ugrik elő. |
| 20 | Bármely `app` | Külső / CLI indítás (`--open N`, ismeretlen forrás) | `app` | Alatta `home`. |

### 2. Egyablakos Waydroid (`multi_windows=false`) több-appos lerakás és fejléc

- A Waydroid `multi_windows=false` módban egyetlen Wayland-felületet (`waydroid.*`) tart fenn, amelyen belül az Android-appok váltanak.
- **Lerakás (`_`):** a `toplevels.py` többé nem támaszkodik vakon másik Wayland-kapcsolatból származó `handle_id`-re (ami 2. appnál elcsúszhatott), hanem azonosító + `app_id`/Android-osztály alapján keresi meg a látható Android-ablakot, és `minimize_all_app_windows()` hívással minden nem-launcher ablakot lerak (így a háttérben maradt appok sem ugranak elő). A futó Android-appok a `waydroid.open_packages` listában maradnak és az Appváltóban kártyaként látszanak.
- **Bezárás (`X`):** `android.close_app(pkg, keep_hidden=True)` csak a megadott csomagot állítja le (`am force-stop`), eltávolítja a nyitottak közül, és a Waydroid felületet lerakja ahelyett, hogy egy másik háttér-appot automatikusan előrehozna.
- **Bezárás kérdéssel (`close_question.py`):** Linux- és Chromium-ablaknál a takarás a képernyő friss képe, alatta megy a bezárási kérés. Ha az ablak eltűnt (általában 5–30 ms), jön a szokásos kifutás. Ha az app kérdez, a takarás azonnal eltűnik, és az ablak a kérdéssel elöl marad. A kérdést az akadálymentesítési buszon (AT-SPI) ismerjük fel: az ablakban `dialog` szerepű elem van. 0,6 mp után a lassan záródó app fölül is lekerül a takarás. A navigáció megjegyzi a bezárni kért ablakot (`_closing`), és a későbbi eltűnésekor viszi a felhasználót a Kezdőlapra. A kérdés gombjára tett koppintás nem hoz fel billentyűzetet (`asking` a `nav-state.json`-ban). Az Android-appok bezárása nem erre megy.
- **Android-fejléc szinkron:** az `AndroidHeader` figyeli a Wayland toplevel-változásokat és látható állapotban az `android-window.json` módosítását is, így mindig az éppen elöl lévő csomag nevét és ikonját mutatja.

### 3. Képernyő-billentyűzet automatikus fókusz tiltása (`ds.tap_only_entry`)

- **Gyökérok:** az `Összes app` megnyitásakor a `stack.set_visible_child_name("apps")` elvette a fókuszt a Kezdőlap gombjáról, és a GTK4 még a `set_focus(None)` előtt átadta az `apps_page.search_entry`-nek, ami egyszerre sütötte el a Wayland `text-input-v3` engedélyezést és a fókuszkezelő OSK-nyitását.
- **Megoldás:** a `launcher._show_raw()` oldalváltás **előtt és után** törli a fókuszt (`win.set_focus(None)`), továbbá a `ds.tap_only_entry(entry)` segéd alaphelyzetben `can_focus=False` állapotban tartja magát a `Gtk.Entry`-t és a belső `Gtk.Text` widgetet is; csak közvetlen koppintásra (`GestureClick`, `CAPTURE`) engedélyezi a fókuszt, elhagyáskor pedig újra hatástalanítja. Ugyanezt a védelmet kapta az összes nem-jelszavas beviteli mező a Beállításokban és az Első indítás varázslóban is.

### 4. „Fekete doboz” eseménynapló (`src/event_log.py`)

- **Fájl:** `~/.cache/pi5-touch-home/events.log`, soronként egy JSON objektum (`{"ts", "mono", "cat", "ev", "data"}`), 2 MB-nál rotálva és `.1.gz`–`.3.gz`-be tömörítve (összesen legfeljebb néhány MB).
- **Teljesítmény és SSD-védelem:** a launcherben háttérszálú, pufferelt író gyűjti az eseményeket (`2,0 s` vagy `16` sor után egyben `O_APPEND` kiírás), a rövid életű segédszkriptek közvetlenül fűznek hozzá `flock` alatt.
- **Adatvédelem:** a `sanitize_data()` minden érzékeny kulcsot (`password`, `passwd`, `secret`, `token`, `ssid`, `psk`, `query`, `text`, `_pw`, `pw_` stb.) kiszűr; a billentyűzetnél kizárólag a megjelenés/eltűnés (`visible: true|false`) kerül be, gépelt szöveg soha.
- **Kiolvasás és mentés:**
  - `pi5-touch-home-events 07:10-07:15` (vagy `07:10–07:15`, `--last 10m`, `--cat nav`, `--json`)
  - **Beállítások › Rendszer › „Hibanapló mentése”:** a `~/Könyvtár/hibanaplo-YYYYMMDD-HHMMSS.tar.gz` csomagba menti az `events.log` (+ rotált archívumok), `errors.log`, releváns `journalctl` és futó Waydroid esetén `logcat` kivonatot.

### 5. Tabletes Appváltó (`src/app_switcher.py`, `src/window_thumbs.py`)

- **Réteg és háttér:** teljes szélességű `gtk4-layer-shell` (`Layer.OVERLAY`) az alsó `waybar` fölött (`margin_bottom = dp(SIZE["wb_height"])`, `exclusive_zone = -1`, `KeyboardMode.ON_DEMAND`), erősen fedő (`96%`-os `switcher_scrim`) háttérrel és a felső sor mögött `99%`-ról kifutó `switcher_top_scrim` átmenettel, így a felső sáv gombjai/figyelmeztetései és az alsó appok nem ütnek át. Üres területre koppintás, `Escape`, `Ház` és `Vissza` bezárja.
- **Felső sor:** `18 dp` felső margóval, függőlegesen egy vonalba igazítva: balra „Futó appok” + kerek darabszám-jelvény + kompakt RAM kiírás és vékony (`5 px`) sáv; jobbra másodlagos stílusú (nem harsány piros) kétkoppintásos „Mind bezárása” gomb (`ConfirmButton(..., kind="secondary", armed_kind="danger")`, csak 2+ appnál).
- **Nagyobb fekvő 16:9 kártyák:** `494 dp` széles kártyák (`464×261 dp` előnézet, `32 dp` ikon, `17 px` cím), `1–2` appnál középre igazítva, `3+` appnál balról indulva úgy, hogy `1280 px`-en ~`2,5` kártya látszódjon (a 3. kártya belóg jobb szélen, jelezve a görgetést). Sorrend: aktív app elöl (`3 px` akcentszínű keret + külső akcent ragyogás + aktív pötty), többi legutóbb használt balra (MRU).
- **Alsó tipp-sor:** lekerekített, jó kontrasztú kapszulában (`ds-switcher-hint`) jelenik meg alul középen.
- **Valódi pillanatképek (`src/window_thumbs.py`):** háttérszálon, `0.40` méretarányban (`ext-image-copy-capture` + `wl_shm` `capture_toplevel_png`, `grim -T` nélkül), üres/fekete képkockák kiszűrésével (`is_blank_png`), csak `~/.cache/pi5-touch-home/thumbs/` alatt (`0o700`/`0o600`), bezáráskor és induláskor törölve, hibanaplóba nem naplózva. Kép hiányában témához illő lágy felületi háttéren `76 dp` app ikon jelenik meg.
- **Gesztusok:** koppintás = előhozás (Androidon splash-sel), sarok `×` (`38 dp`) vagy felfelé söprés = animált bezárás (`MOTION["card_close"]`, Androidon `close_app` az adott `waydroid.<pkg>` Wayland toplevel-t is lezárja), hosszú nyomás = inline újraindítás-megerősítés.
- **Minden ablak külön kártya,** az egymás mellett állók is; az aktív az első.

```
bash test-wm.sh                 # 1280x720 + 1920x1080, Világos + Sötét → out-wm/
```

### 6. v0.5.1 kiegészítések (helykereső, Android letöltés/törlés, Android-csempe állapot)

- **Közös helykereső (`src/place_search.py`, `src/locate.py`):** a varázsló és a *Beállítások › Hely és idő* ugyanazt a felületet használja (kiválasztott hely felül, „Település keresése” Open-Meteo / offline beépített listával, „Helyem megkeresése” IP-gomb azonnali kiválasztással, egy sorban összecsukott időzóna). Kézi koordináták és Home Assistant lekérdezés csak a Beállítások „Speciális” szekciójában maradnak.
- **Android letöltés és biztonságos törlés (`src/android_setup.py`, `src/settings_android.py`):** külön lépések (`Rendszer letöltése`, `Kiegészítő (vendor) letöltése`, `Ellenőrzés és kicsomagolás`, `Beállítás`), 20 szegmenses sáv, méret/sebesség/hátralévő idő, elakadás-jelzés (60 mp / 3 p), megszakítás megerősítéssel, „Letöltés újra” / „Android letöltése” gomb. Alul elkülönített piros „Android törlése” szakasz és `ds.Modal` megerősítés (`Nem` alapértelmezett) a felszabaduló hely becslésével, fail-closed csatolás-ellenőrzéssel (`~/Könyvtár` érintetlen).
- **Android-csempék állapota (`src/tiles.py`, `src/android.py`):** hiányzó Android (`Nincs Android`), letöltés (`Android készül…`) vagy hiányzó app (`Nincs telepítve`) esetén a csempe halványul (`.ds-dock-btn.is-dimmed`) rövid `.ds-dock-sub` felirattal; koppintásra a Beállítások › Android vagy a Play Áruház adott app-oldala nyílik meg, telepítés után újraindítás nélkül élővé válik.

### 7. Videokártyás rajzolás (`src/render_gl.py`, 21. kör)

- **Gyökérok:** a GTK 4.18 az `eglChooseConfig` hívásban nem ad `EGL_RENDERABLE_TYPE`-ot; ilyenkor a szabvány OpenGL ES 1-et ért alatta, amit a Raspberry Pi OS Mesája (26) már nem tud. Nulla találat → „No EGL configuration available” → processzoros rajzolás. Nem csoporttagság, nem hiányzó csomag és nem a kernel okozta.
- **Megoldás:** a Kezdőlap folyamatában a libepoxy `epoxy_eglChooseConfig` mutatója saját függvényre mutat, amely nulla találatnál ES 3-mal kérdez újra. Csomagot, a rendszert és más programot nem érint; ha a GTK vagy a Mesa megjavul, magától hatástalan. A `setup()` a GTK betöltése előtt fut.
- **Visszaút:** belső összeomlásnál (jel vagy Wayland-hiba) a `launcher-watchdog.sh` → `render_gl.py crashed`: a következő indulás processzoros, a gép újraindításáig, második összeomlás után a következő frissítésig (`launcher-gpu-crash.json`). A Biztonságos mód előtti utolsó próba és maga a Biztonságos mód mindig processzorral rajzol. A ténylegesen használt rajzoló: `pi5-touch-home-events` → `renderer`.
- **Képkeret:** a lassú nagyítás videokártyával legfeljebb 26, processzorral 6 kép/mp (720p).
- **Billentyűzet fölé (`display.osk_keybinds_xml`):** a `W-C-A-k` a teljes méretű, a fél és az alsó negyed ablakot régióba teszi (`pth-osk`, `pth-osk-left` …), a saját szélességében és oldalán, pontosan a billentyűzet fölé. A régió neve jegyzi meg, honnan jött: a `W-C-A-j` ebből teszi vissza (`Maximize`, `SnapToEdge`), a lerakott és a hátul lévő ablakot is (`ForEach`). Amit a gazda közben átméretezett, az már nincs a régióban, ahhoz nem nyúl. A felső negyed elfér a billentyűzet fölött, a szabadon álló kis ablak a helyén marad. A `ResizeTo` a tartalmat méretezi; a saját fejlécű (GNOME) appoknál nincs labwc-fejléc, ezért a parancs `<query decoration="…">` szerint választ méretet.
- **Memória (22. kör):** az Appváltó kártyájának kezelői csak gyengén (`weak_ref`) hivatkozhatnak a kártyára és a benne lévő elemekre, különben PyGObjectben kör keletkezik, és minden megnyitás kártyái a képeikkel bent maradnak. A nagy pufferek határát a `render_gl.return_big_blocks()` a folyamaton belül rögzíti (`mallopt`), nem környezeti változóval, mert azt a megnyitott appok örökölnék. Az Appváltó nyitása és zárása nem méretez (`scale`), az indítóképen csak az ikon nő fel, a felirat nem: a GTK videokártyás rajzolója minden új nagyítási arányhoz külön betűkészlet-másolatot tart meg, így minden képkocka memóriát hagyna maga után.

### 8. Ötsoros billentyűzet, magasság és kiosztás-változatok (`src/osk_layout.py`, 24. és 63. kör)

- **Miért volt fél képernyő:** a kijelző nem közli a fizikai méretét (a `wlr-randr` sem ír ilyet), a squeekboard 1.43.1 ilyenkor 60 × 120 mm-es, álló telefont feltételez. Emiatt a képernyő felét kéri, és a `scale-in-vertical-screen-orientation` értékével szoroz; mi csak a fekvőt állítottuk, ami így hatástalan volt. Most mindkettőt a `gsettings_values()` adja.
- **Egy helyen a magasság:** `kb_height()` = a kijelző 37%-a × felületméret, legfeljebb 42% (720p: 242 / 266 / 290 / 301, 1080p: 362 / 399 / 445 / 451 képpont), pár képponttal igazítva, hogy a fölötte maradó hely egész százalék legyen: a labwc régiója csak ilyet ismer, így az újratöltése egy képpontot sem mozdít az ablakon. Ezt használja a squeekboard, a `W-C-A-k` ablakméret és a Beállítások görgetése (nyitott billentyűzetnél a proxy által mért értékkel).
- **Kiosztás:** ötsoros, 14,5 alapgomb széles rács (`ROWS = 5`, `COLS = 14.5`, minden nézet minden sora pontosan ugyanolyan széles). Nézetek: `base` (számok, magyar ékezetek, `Tab`, `@ / !`, `◀ ▶`), `upper` (Shift: nagybetűk, magyar jelek), `symbols` (egyetlen `#+=` oldal `Esc`-kel), `emoji_1..3` (3 × 40 saját színű emodzsi, lapozó gombokkal). A földgömb gomb és a menüje megszűnt. A `Ctrl` (`modifier: "Control"`) kimaradt: a `squeekboard 1.43.1` kapcsolóként kezeli, nem kapcsol ki magától a következő gomb után (`Ctrl+a` után a sima betűk is `Ctrl`-lel mentek). A gombok méretét a `build_keyboard()` írja bele, mindig a panel arányával egyezően. Széles: teljes szélességben; Középső: ~17 mm-es laptop-gombok középen, két oldalt üres sávval. A generált fájlok helye: `~/.config/pi5-touch-home/squeekboard/`.
- **Stílus és ikon:** a squeekboard stíluslapja a programba van fordítva, a GLib `G_RESOURCE_OVERLAYS` változója viszont mappából adja helyette a miénket (`build_css()`, a `design.py` színeivel) és a saját `icons/nav-keyboard-hide-symbolic.svg` elrejtés ikont (kitöltött útvonalakkal, hogy a GTK3 szimbolikus átszínezője ne töltse ki tömörre). A téma a GTK-téma nevéhez tartozó fájllal élőben vált. Korlát: a gomb feliratának színe lenyomva nem változtatható (csak a háttér), a gombok margója csak egész egység, animáció nincs.
- **Váltás:** Beállítások › Megjelenés › Billentyűzet, vagy a sáv billentyűzet-gombjának 0,6 mp-es nyomva tartása (`hold_action`; nyitott billentyűzetnél is vált, nem zár). A választást egyetlen fájl (`squeekboard/variant`) tárolja, a Beállítások oldala ezt figyeli, így a két hely nem térhet el. Parancsból: `osk_layout.py [wide | center | toggle]`. A kiosztást a squeekboard csak induláskor olvassa, ezért a proxy ilyenkor újraindítja.
- **Elrejtő gomb:** utána 0,4 mp-ig a billentyűzet helye elnyeli az érintést (`CLOSE_GUARD`), különben az ujj második, akaratlan koppintása az alatta lévő ablakot tenné aktívvá.

### 9. A billentyűzet bezárása (`src/osk_proxy.py` `BarState`, `src/waybar_nav.py`, `src/nav.py`, 25. kör)

- **Három mód:** a Vissza gomb és kézmozdulat (`nav.close_own_osk()`: az első csak a billentyűzetet zárja, az app és az oldal marad; a következő a szokásos Vissza), a billentyűzet lefelé nyila, és a sáv billentyűzet-gombja, amely nyitva X. Mindez csak a saját (squeekboard) billentyűzetre vonatkozik, az Android sajátjára nem.
- **Szélső csíkok (`set_edge_guard`):** a Chromium a szélről indított húzást maga is visszalépésnek veszi. Amíg a billentyűzet nyitva van, mindkét szélen, a fejléc és a billentyűzet között egy láthatatlan, a kijelző 1/64-e széles réteg elnyeli az érintést az app elől; a kézmozdulatot a `lisgd` közvetlenül az érintőképernyőről olvassa, ezért az működik.
- **Állapot:** a proxy az `osk-state.json` `open` és `closed_at` mezőjébe írja, és változáskor a sávnak a nyitott foglalaton szól (a tartalék waybar figyelőjének `SIGUSR1`-gyel); nincs lekérdezés. Csukódáskor (`CLOSE_*`) már nem számít nyitottnak, kiosztásváltás közben viszont igen (`RELOAD_HOLD_S`), így az ikon nem villan.
- **Kezdőlap nyitott billentyűzetnél:** az ablakot az azonosítója alapján, közvetlenül állítjuk teljes méretre (`set_window_maximized`), lerakva is; egy billentyűparancs az épp aktív ablakra hatna, és elveszne. A kilépő takarás képe ilyenkor a képernyő pillanatképe a billentyűzettel együtt, ezért ikon nem villan be.
- **A saját újratöltéseink nem nyitják és nem csukják (46. kör):** a kiemelőszín a billentyűzet stíluslapjában van, ezért színváltáskor a squeekboard
  újraindul, és induláskor egy pillanatra megmutatja magát. A kapu ezt csak akkor engedheti ki, ha a compositor szerint van fókuszban szövegmező (az
  input-method `activate` / `deactivate` jelzése, `has_field`), és az újratöltés előtti koppintás nem számít (`on_reload`). Színváltásnál a nyitott
  billentyűzet a becsukásáig a régi színével marad (`restyle`), kiosztásváltásnál nyitva tér vissza; frissítés után az új közvetítő 15 mp-ig nyitja
  újra, ha az előző nyitva állt meg. Teszt: `tests/osk_reload_test.py` (tizenegy váltás, négy kiinduló állapot; külön a félre tett ablakok és a jelszólapok minden méretben).
- **Dupla koppintás a billentyűzet X-én:** a második érintés 0,5 mp-ig (`TOGGLE_GUARD_S`) nem nyitja újra a billentyűzetet.

### 10. A Kezdőlap widgetjei (`src/widget_*.py`, 39–41. kör)

| Fájl | Dolga |
|---|---|
| `widget_list.py` | a widgetek listája és az alap elrendezés |
| `widget_layout.py` | GTK nélkül: rács, ütközés, arrébb csúsztatás, oldalak, a két elrendezés (`Plans`), mentés (`~/.config/pi5-touch-home/widgets.json`) |
| `widget_scene.py` | a jelenetek közös GLSL-része és a képkészítő szál (`Studio`), GPU nélkül Cairóval |
| `widget_motion.py` | a kész kép fölött mozgó, olcsó rétegek (`Layer`) |
| `widget_base.py` | `Widget` (ebből származik mind), `Card` (kártya, perem, árnyék, hibakezelés), `Picture` (kép, átúszás), `Text`, `Canvas` |
| `widget_board.py`, `widget_tray.py` | a tábla: lapozás, rendezés ujjal; a rendezés tálcája |
| `widget_life.py` | GTK nélkül: látszik-e a Kezdőlap (`Sight`), a közös képkocka-óra (`Frames`), a memória felső határa |
| `widget_window.py`, `widget_pose.py` | egy widget részletablaka (`Sheet`: a kész kép és tartalom, `Window`: a kinövő kivágás), és a mozgás geometriája GTK nélkül |
| `widget_clock.py`, `widget_clock_scene.py`, `widget_clock_detail.py` | az óra, a jelenete, és az időjárás részletei |

**Új widget:** egy `widget_<név>.py` és egy sor a `widget_list.py`-ban. A telepítő és az ellenőrző magától felveszi. A legkisebb példa:

```python
from widget_base import PAD_X, PAD_Y, Canvas, Text, Widget, text_shade
from widget_scene import Scene

GLSL = "vec3 scene(vec2 p,vec2 u){return mix(vec3(.05,.2,.3),vec3(.1,.5,.4),u.y)*(.6+.4*E);}"

def paint(cr, w, h, values, light):          # ugyanez Cairóval, ha nincs GPU
    cr.set_source_rgb(0.08, 0.35, 0.35)
    cr.paint()

class Hello(Widget):
    kind, name = "hello", "Üdvözlet"         # a fájl neve: widget_hello.py
    least, usual = (2, 1), (3, 2)            # legkisebb és alap méret: oszlop, sor
    scene = Scene("hello", GLSL, paint)

    def build(self):
        self.canvas = Canvas(self.card, self.draw)
        return self.canvas

    def refresh(self, now):                  # percenként, átméretezéskor, megjelenéskor
        self.text = Text(self.canvas, "Szia!", 28 * self.card.k)
        at = PAD_X * self.card.k, PAD_Y * self.card.k
        shade = text_shade([(self.text, *at)], self.card.size[2:], 12 * self.card.k, 0.5)
        self.card.picture([], then=self.canvas.queue_draw, shades=[shade])

    def draw(self, snap, w, h):
        self.text.draw(snap, PAD_X * self.card.k, PAD_Y * self.card.k)
```

- **A jelenet** `scene(p, u)`: `p` képpont dp-ben, `u` 0–1, `R` a méret, `V[]` a widget értékei (legfeljebb 20), `T` az idő másodpercben (csak a mozgó rétegekben megy, a képben 0), `E` a fény (0 → 1 az indulás 0,9 mp-e alatt). Közös függvények: `h1`, `ns`, `fbm`, `sat`, `sky`, `ridge`. A peremet, a szöveg árnyékát és a szemcsét a közös rész teszi rá.
- **Mikor fut:** a kép külön szálon, saját, a GTK-val közös EGL-környezetben készül, csíkokban, hogy a felület ne akadjon. Csak akkor kérj újat, ha változott valami. Amíg a widget nem látszik, a `refresh` nem fut. Saját lekérdezést a `shown()` indítson, a `hidden()` állítson le.
- **Mikor él a Kezdőlap:** egyetlen helyen dől el (`Sight.seen`), kivétel máshol nincs. Teljes méretű app, képkeret, más oldal vagy olyan réteg mögött, amely miatt a kompozitor 1 mp-ig nem ad kért képkockát (alvó kijelző, teljes kérdés, két félre tett ablak), nincs se időzítő, se HA-figyelő, se képkészítés; a képek megmaradnak. Átlátszó felület (Gyorsbeállítások, hangerő, bekapcsoló menü, Otthon ablak, értesítés, bemondás, Appváltó a Kezdőlap fölött) mögött él. A gomb vagy az ujj letételekor előre éled (`about_to_show`), és ha 3 mp-ig mégsem kerül elő, megáll.
- **Sorrend:** a képkészítő először azt rajzolja, ami látszik, aztán a mozgó rétegeket, a szomszéd oldalakat, végül a részletablakokat (`SEEN`…`BIG`); a sürgősebb két csík közt is előre jut. Nagy mozgás (nyílás, lapozás, rendezés, élő réteg) alatt a két utóbbi vár (`Studio.quiet`). Nyugalomban a rajzoló egy sosem látszó képen előre megismeri a lapozás, a nyílás és a felhúzás árnyalóit és betűit (`_rehearse`), ezért az első mozgás sem akad.
- **Memória:** a képek felső határa 96 MB, 400 MB szabad memória alatt csak a látszó és a szomszéd oldal képei maradnak. Előbb a távoli oldalak képe megy ki, aztán a részletablakoké, a nagyobb előbb (`life.overflow`).
- **Szöveg:** a méretet mindig a `Text` mért szélessége adja (`width`, `ink`, az alapvonal: `baseline`), soha nem becslés. Az árnyék a képbe kerül (`text_shade`, az összes soré egyben), mert képkockánként elmosva a lapozás felére lassulna.
- **Hiba:** bármelyik metódus kivétele csak a saját kártyáját érinti („Ez a widget most nem működik”), a naplóban `widget_err`.
- **Saját beállítás:** `self.settings`, mentése `self.card.keep({...})`; ugyanabból a widgetből több is lehet, mindegyiknek a sajátja.
- **Elrendezés:** a húzás minden lépése a mozdulat előtti állapotból indul (`solve`), ezért elengedésig semmi nem vész el. Ismeretlen fajta a fájlban `parked`-ként megmarad; a sérült fájl `.broken-<idő>` néven félrekerül.
- **Két rács, közös widgetek (`Plans`, 76. kör):** a rács 8 × 4 kocka, amíg az appok a Kezdőlapon vannak (`Dock.on` hamis), és 8 × 5, amíg az alsó sávon; így a kocka mindkét helyen kb. ugyanakkora (720p-n 102 és 106 képpont). A sorok száma csak ettől függ, mérettől és felbontástól nem.
  - A két elrendezés a helyeket és a méreteket külön tudja; a felvétel, a levétel és a widget beállítása közös. Amelyiket a felhasználó kézzel rendezte (`touched`), az az övé. Amelyikhez nem nyúlt, az a másikból (`base`) számolódik, a változáskor, ezért maga a váltás soha nem ír fájlt; a tartalék sáv miatti ideiglenes sem.
  - *4 → 5 sor:* semmi nem mozdul, az ötödik sor üres. *5 → 4 sor (`derive`):* ami belefér, marad; a többi a saját oldalán a legközelebbi szabad helyre megy, ha kell, kisebben (a legkisebb méretéig), aztán a következő oldalra, ahol a méretében elfér, végül új oldalra. Ha az öt oldal betelt, ideiglenesen több is lehet; addig új widget nem tehető fel.
  - *Fájl (2. változat):* a `pages` a négysoros elrendezés a régi alakban, így egy régebbi program is elindul vele; az ötsoros hely minden bejegyzésben a `bar`. A régi fájl elrendezése ahhoz a helyhez kerül, ahol az appok épp vannak.
  - *Mozgás (`Board.dock_moved`):* a kártyák a régi képükkel állnak, amíg mindnek el nem készül az új méretű (`hold_still`), és egyszerre indulnak, az appsor pedig velük együtt tűnik elő. A kép mindig a saját arányaival tölti ki a kártyát (`widget_pose.fill`), a szöveg arányosan nagyít. Húzás közben a váltás megvárja az elengedést; app mögött minden azonnal a helyére kerül, és a kép előre elkészül.
  - *Mérve (Pi 5, 720p):* az átszámolás legfeljebb 1 ms; a mozgás 2–4 widgettel 60–130 ms múlva indul. Próba: `tests/widget_probe.py`, `tests/unit/test_widget_plans.py --random 20000`.
- **Az óra elrendezése** (`digit_size`, `free_sky`, `orbit`): a szám a dombokon áll, a látóhatár a teteje fölött van, az égitest csak a fölötte (egy sor magasan a mellette) maradó szabad égen jár. Három kockától a dátum a szám alapvonalán, jobbra áll; ha szűk a hely, előbb a betűje kisebb, aztán az alakja rövidebb, hogy a szám legalább háromszor akkora maradjon. A hold fázisa a dátumból jön (`moon_phase`). Az időjárás felirata a dombokon, a dátum fölött áll, két kockán fent jobbra; ha hosszú, a betűje kisebb, de 14 dp alá nem megy, inkább a szám zsugorodik.
- **Home Assistant-adat egy widgetben:** a `home(snap)` a közös kapcsolat pillanatképéből (`ha_client.py`) kiveszi, ami kell, és visszaadja; ez lesz a `self.card.data`. Csak addig fut, amíg a widget látszik, és `refresh` csak akkor jön, ha az eredménye más lett, ezért csak a kiírt értékeket add vissza (kerekítve), ne az egész állapotot. A csempék (`tiles`), a hőmérők (`temps`) és az időjárás (`weather`) mindig benne vannak; bármi más entitást az `entities()` kérjen azonosító szerint, az állapota a `snap["entities"]`-be kerül. Saját kapcsolatot ne nyiss.

```python
    def entities(self):
        return (self.settings["entity"],)        # egy érték, bármilyen fajta entitásé

    def home(self, snap):
        st = snap["entities"].get(self.settings["entity"])
        return st and st["state"]                # ha nincs kapcsolat vagy entitás: None
```

- **Időjárás** (`ha_weather.py`, GTK nélkül): a forrás a HA `weather` entitása. Magától az otthoni helyé (a gyári `home` azonosító, a HA koordinátája vagy a hely neve alapján), különben a HA sorrendjében az első működő. Az előrejelzést (`weather/subscribe_forecast`) csak a nyitott részletablak kéri (`watch_forecast`). Rövid kiesésnél az utolsó állapot marad, 2 óra után eltűnik; az entitás saját idejéből nem következtetünk semmire.
- **Mozgás:** a nagy kép közben áll, fölötte külön, átlátszó réteg fut: `self.card.picture(…, layers=[Layer(jelenet, fps)])`, ahol a jelenet `overlay=True`, és a `scene` előszorzott `vec4`-et ad. Csak akkor adj réteget, ha a `self.card.moving()` igaz, különben a képbe rajzold (az óránál `V[18]`). A következő képkockát az előző kirajzolása kéri, ezért ami nem látszik, magától megáll. Minden réteg közös ütemre lép. Lapozás, felhúzás és nyitott részletablak mögött fele ennyiszer, rendezés alatt nem; az ideje onnan folytatódik, ahol megállt, takarás után onnan, ahol járna. A villám képe egyszer készül el, csak az erőssége változik (`pulse`), két villanás közt semmi nem fut.
- **Részletablak:** az `opens()` mondja meg, van-e most mit megnyitni, a `detail()` adja a nézetet (a felületét a `widget_window.py` eleje írja le), az `extras` a benne használt jelenetek. A koppintás magától nyitja. A képe a kártya képe után, előre elkészül; ha koppintáskor mégsincs kész, előbb kisebb felbontásban jön. Kinövéskor (0,38 mp, záródás 0,30 mp) az ablak növekvő kivágás a nagy képen: minden kép csak arányosan nagyít, és a jelenet közös pontja (`Scene(focus=…)`, az óránál az égitest és a látóhatár) köti össze a kettőt. Koppintásra félúton onnan fordul vissza, ahol tart; az új adat a mozgás végéig vár. Lekerekített kivágásban egy nagy kép háromszor annyiba kerül a videokártyának, ezért az ablak három sávban rajzolódik (`clipped`), az árnyéka pedig kész kép: így egy 1080p-s képkocka 12 helyett 5,5 ms.
- **Mérve (Pi 5, 720p / 1080p):** az óra képe (4 × 2) derült időben nappal 13 / 31, éjjel 16 / 39 ms, felhővel, esővel 17–19 / 37–45 ms, percenként egyszer, kb. 5 ms-os lépésekben; a teljes rácsot kitöltő 57–74 / 133–169 ms; húzás és lapozás 11 widgettel kb. 60 kép/mp, GPU nélkül egy widgettel 36–45.
- **Késő képkockák (Pi 5, havazás, 720p / 1080p):** nyílás, záródás és félúton visszafordítás 0 / legfeljebb 1 ötvenből, lapozás 11 widgettel 0 / 0. Felhúzás, Kezdőlap gomb, Lerakás: mozgásonként 1–2 / 2–3, ugyanannyi, mint álló háttérrel. App mögött a processzor és a videokártya 0%. Egy hóréteg képe (915 × 357) kb. 4 ms a videokártyán.
- **A mozgás ára (Pi 5, az indító egy magból, 720p / 1080p):** az órán az eső 15 kép/mp-cel 2,5 / 2,5%, 20-szal 2,7 / 3,8%, 30-cal 4,5 / 4,7%; a köd 10-zel 1,3 / 1,8%; a villám 0,5%. A kompozitor ehhez 0,2–0,5%-ot tesz. Ezért 20 kép/mp megy, a köd 10. A nyitott részletablakban az eső 15 kép/mp-cel 5,1 / 6,0%, a köd 3,4 / 3,1%. Derült és felhős időben 0–0,3%. A processzor hőfoka közben nem változott (55–59 °C), lapozás közben marad a 60 kép/mp.

### 11. A logó szabályai

- **Alak:** háztetős π betű, a két lába között egy pont (`viewBox="0 0 100 100"`, `stroke-width="13"`, lekerekített végek és sarkok; forrás: `design.LOGO_SVG`, önálló fájlok: `docs/logo/logo.svg` és `docs/logo/logo-dark.svg`). Az arányok, a vonalvastagság és a sarkok nem változhatnak.
- **Színek:** világos háttéren vonal `#15181b`, pont `#2f49f5`; sötét háttéren vonal `#f2f4f5`, pont `#4b62f7`. A felületen belül a pont a választott kiemelőszín (`on`), kiemelőszínű csempén (pl. *Rendszer › Névjegy* `76 dp`-s csempe) a vonal és a pont is a csempe előtérszíne (`on_fg`).
- **Térköz és stílus:** körülötte legalább a szélessége nyolcadának megfelelő üres hely maradjon; árnyék, keret és átmenet nincs. A felület egyetlen közös `ds.Logo` elemmel rajzolja, pontos képpontméretben. Az alsó sáv „Összes app” gombján is ugyanez a logó áll (zártan `fg` vonal és `on` pont, nyitott panelnél `on_fg`, lágy áttűnéssel), a Kezdőlap „Összes app” csempéjén pedig fehér vonallal és ponttal.
