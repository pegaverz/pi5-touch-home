# Pi5 Touch Home – dizájnrendszer (v0.3)

Kód: [`src/design.py`](../src/design.py) (tokenek, paletták, téma, CSS – GTK nélkül is importálható),
[`src/ds.py`](../src/ds.py) (GTK-elemek), mintaoldal: [`src/settings_frame.py`](../src/settings_frame.py).
Tesztek: [`tests/unit/test_design.py`](../tests/unit/test_design.py).

## 1. Irány

Egy 15,6"-es konyhai érintőkijelző, amit ujjal, gyakran félig odafigyelve, menet közben kezelnek. A
felületnek nem telefonosnak, hanem a konyha egy berendezésének kell hatnia. Ezért a saját
kezdőlapjából építkezik, nem egy általános beállításkészletből.

**Ami megmaradt a kezdőlapról (ez a rendszer gyökere):**

- **Az égbolt az alap.** A kezdőlap háttere a valódi napállást követi. A Beállítások kategóriasávja
  ugyanez a szín (világosban a nappali, sötétben az éjszakai égbolt), a tartalom pedig egy
  világosabb lap rajta.
- **Lapos blokkok, 1 dp-es résekkel**, mint a kezdőlap időzítő-rácsa és csempesora. Nincs árnyék,
  nincs színátmenet, nincs elmosás.
- **Ubuntu Sans Condensed Bold** a címekhez, ugyanaz a hang, mint az óráé és a csempéké. A
  törzsszöveg Ubuntu Sans (változó betűtípus, a `fonts-ubuntu` csomagból, új függőség nélkül).

**Két új motívum, mindkettő a konyhából:**

1. **A kiválasztott kategória a lapból kivágott fül.** A sáv kiválasztott sora pontosan a tartalmi
   lap színét kapja, és rés nélkül olvad bele, mint a receptdoboz füle a kártyájába. Nincs
   kiemelő pirula, nincs színes csík: a kiválasztást maga a forma mondja meg.
2. **Főzőlap-csúszka.** A fokozatos értékeket (felületméret, később hangerő, ventilátor) az
   indukciós főzőlap teljesítményskálája mutatja: minden fokozat egy külön szegmens, a
   bekapcsoltak a kiemelőszínnel égnek, az aktuális magasabb. Így a lépésköz (5%) látszik, és
   ujjal egy szegmensre koppintani pontosabb, mint egy vékony csúszkát húzni.

**Amit elvetettem (az „első, mindenkinek ezt adnám” ötlet):** a GNOME / Android / iPadOS
beállítások mintája. Ikonos oldalsáv kiemelő pirulával, lekerekített kártyák egyforma lágy
árnyékkal, szürke háttér, pirula alakú kapcsolók, csupa nagybetűs szakaszcímek. Ez bármelyik
eszközre ráillene, és a régi felület szürke-kék csupa nagybetűs monospace címkéi is ebből a
„sablonkészletből” jöttek. Elvetettem még: a sötét sávot egyetlen élénk kiemelőszínnel (a második
leggyakoribb válasz), az ikonokat a sávban (a magyar szavak és az élő összefoglaló többet
mondanak, és nem kell hozzá ikontéma), valamint a teljes szélességű sorokat (a jobb oldali érték
900 px-re kerülne a címtől).

**Saroklekerekítés hierarchia szerint, nem egységesen:** a felületek (sáv, lap, sorlemez)
szögletesek, mint a kezdőlap csempéi; amit ujjal megnyomsz (gomb, kapcsoló, választó), az 4 dp-vel
lágyított; a rádiógomb és az állapotpötty kerek.

## 2. Alapelvek

1. **Egy oldal, egy kérdés.** A kategória lapja egy kérdésre felel (pl. „mekkora és milyen éles a
   kép?”); ami ritka vagy részletes, aloldalra kerül.
2. **Az érték látszik, mielőtt megnyitod.** A sáv minden kategóriája élő összefoglalót mutat
   (pl. „1280×720, felületméret 100%”), a sor jobb oldalán az aktuális érték áll.
3. **Az egész sor a gomb.** Kapcsoló, aloldal és rádió esetén a teljes ≥ 52 dp magas sor
   koppintható, nem csak a kis jelölő.
4. **Mondatkezdő magyar szöveg**, csupa nagybetű és monospace nélkül (a monospace csak gépi
   szövegnek jár: parancs, IP, ujjlenyomat). Felsorolásnál vessző, nem középpont.
5. **Nincs általános „Frissítés” gomb** (CLAUDE.md 7.): a lapok maguktól frissülnek, amíg
   látszanak.
6. **60 FPS a Pi 5-ön** (lásd 8. fejezet).

## 3. Tokenek

**Mértékegység: dp = képpont 1280×720-on, 100%-os felületméretnél.** A kód
`dp × UI_SCALE × 1,5`-tel számol (a launcher `UI_SCALE`-je FullHD-hoz viszonyít), így FullHD-n
ugyanakkora a fizikai méret, a felületméret-csúszka pedig mindent arányosan nagyít.

### Betűméret-skála (Ubuntu Sans, ~1,2-es arány a 17-es törzs körül)

| Szerep | Méret (dp) | Súly | Megjegyzés |
| --- | ---: | --- | --- |
| Cím (kategória, aloldal) | 34 | 700, keskeny | a kezdőlap órájának hangja |
| Csúszka értéke | 26 | 700, keskeny | táblázatos számjegyek |
| Sáv címe („Beállítások”) | 24 | 700, keskeny | |
| Sor címe | 17 | 400 | |
| Kategória neve | 17 | 500 (kiválasztva 700) | |
| Sor értéke | 17 | 500 | táblázatos számjegyek (`tnum`) |
| Gomb | 16 | 600 | |
| Szakaszcím | 15 | 600 | mondatkezdő, halvány |
| Alcím, megjegyzés, állapotsor | 14 | 400 | halvány |
| Kategória összefoglalója | 13 | 400 | halvány |

### Térköz és méretek

- Térközlépcső: 2, 4, 8, 12, 16, 20, 24, 32, 40 dp.
- Érintési cél: **min. 44 dp** (gomb, vissza, választó). Listasor: **52 dp**, alcímmel **60 dp**.
  Sávelem: 58 dp. Csúszka érintési sávja: 44 dp.
- Kategóriasáv: 296 dp széles. Lap belső margója: 32 dp oldalt, 18 dp felül. Tartalomoszlop:
  legfeljebb 760 dp, balra igazítva (sorhossz, és a jobb oldali érték ne vándoroljon el).
- Kapcsoló: 52 × 30 dp, gomb 24 dp. Főzőlap-szegmens: 14 dp magas, az aktuális 30 dp, köztük 3 dp.
- Sorok közti rés a lemezben: 1 dp (a lap színe látszik át, nem vonal).

### Sarkok és mozgás

| Token | Érték | Használat |
| --- | --- | --- |
| `surface` | 0 | sáv, lap, sorlemez |
| `control` | 4 dp | gomb, kapcsolósín, választó, vissza |
| `knob` / `seg` | 3 / 2 dp | kapcsológomb, csúszkaszegmens |
| `round` | kör | rádió, állapotpötty |
| `category` | 150 ms áttűnés | kategóriaváltás a jobb panelen |
| `subpage` | 180 ms | aloldal be: rácsúszik jobbról (`OVER_LEFT`); vissza: jobbra lecsúszik (`UNDER_RIGHT`) |
| fő oldalváltás | 170 ms áttűnés | a launcher Stack-je (változatlan) |

Az „Animációk” kapcsoló kikapcsolva minden átmenetet 0 ms-ra állít.

### Színek

| Szerep | Világos | Sötét |
| --- | --- | --- |
| Sáv (égbolt) | `#c4cfd8` | `#0b121c` |
| Lap | `#e9eef2` | `#17222f` |
| Sorlemez | `#f8fafb` | `#1f2b3a` |
| Szöveg | `#0d131a` | `#e8edf2` |
| Halvány szöveg | szöveg 38%-ban a lemez felé | 42% |
| Kiemelőszín (kitöltés, felirattal) | a preset nappali árnyalata (zsálya: `#236b4e`) | ugyanaz (fehér felirat ≥ 4,5:1) |
| Kiemelőszín (jel, felirat nélkül) | nappali | éjszakai, élénkebb (zsálya: `#2d8662`) |
| Veszély | `#b3392b` | `#a83a2f` |
| Időzítő (COIL) | `#ff5b1f` – nem a rendszer része, az időzítőé marad | |

Kontraszt (unittesztben ellenőrizve, mindhárom kiemelőszínnel): szöveg ≥ 7:1, halvány szöveg és
gombfelirat ≥ 4,5:1, a kiválasztott fül elválik a sávtól.

## 4. Elemek (`src/ds.py`)

| Elem | Osztály / függvény | Leírás |
| --- | --- | --- |
| Oldalváz | `Page(title, back_label, on_back)` | fejléc: (← vissza) + cím, jobbra halvány állapotsor; alatta görgethető, legfeljebb 760 dp széles tartalom |
| Szakaszcím + sorlemez | `Page.section(cím)` | a visszaadott lemezbe kerülnek a sorok, 1 dp réssel |
| Listasor | `Row(cím, alcím, value=…, on_tap=…)` | cím / alcím balra, érték jobbra; `on_tap`-pal az egész sor gomb |
| Aloldal-sor | `nav_row(…)` | mint a sor, `›` jellel |
| Kapcsoló | `SwitchRow(cím, alcím, active, on_toggle)` | az egész sor kapcsol, a `Gtk.Switch` csak kijelez (szögletes, 4 dp) |
| Csúszka | `Level`, `LevelCell(cím, lo, hi, step, érték, fmt, on_change)` | főzőlap-skála koppintással és húzással; a cellában nagy érték és opcionális gombsor (`add_action`) |
| Választó | `Choice([(kulcs, felirat[, színminta])], kiválasztott, on_select)` | 2–4 elemű szegmentált választó, a kiválasztott kiemelőszínű |
| Rádió | `RadioRow(cím, alcím, selected, on_tap)` | egyválasztós lista egy sora |
| Gomb | `button(szöveg, on_tap, kind)` | `secondary` (semleges), `primary` (kiemelőszín), `danger` |
| Művelet-sor | `action_row(cím, alcím, gomb, on_tap)` | sor jobb oldali gombbal (pl. „Zárolás”) |
| Aloldal-verem | `NavStack(root, widget)` | `push` / `pop` / `reset`, a fenti mozgással |
| Szélességkorlát | `Clamp(gyermek, max)` | balra igazított, legfeljebb `max` széles gyermek |
| Aloldal fejléc | `Page(…, back_label="Kijelző", on_back=…)` | „← Kijelző”: a gomb azt mondja meg, hova visz vissza |

Az elemek CSS-osztályai `ds-` előtagúak, és minden szabály a `.ds` gyökér alá van szűkítve, így a
még át nem írt oldalak (launcher `STATIC_CSS` / `DYN_CSS`) változatlanok.

## 5. Téma: Világos / Sötét / Automatikus

- Beállítás: `settings.json` → `display.theme` = `light` | `dark` | `auto` (alap: `auto`), a
  kiemelőszín `display.accent` = `sage` | `slate_blue` | `teal` (eddig is olvasta a launcher, de
  nem volt mentve – most a Megjelenés oldalon választható).
- **Automatikus:** napkeltétől napnyugtáig világos, utána sötét, a meglévő `sun_events` számítással
  (a beállított helyre). Sarki nap / éjszaka esetén (nincs napkelte) a nap magassága dönt. A
  kezdőlap és a régi oldalak háttere közben – mint eddig – folyamatosan az égboltot követi.
- **Világos / Sötét:** a dizájnrendszer rögzített palettája, és a kezdőlap meg a régi oldalak is a
  nappali (`#c4cfd8`) / éjszakai (`#0b121c`) égbolt színét kapják.
- Megvalósítás: mindkét téma CSS-e egyszerre betöltve (`.ds.ds-light …` / `.ds.ds-dark …`), a
  váltás egyetlen osztálycsere a gyökéren, CSS-újratöltés nélkül. A launcher `_recolor()`-ja
  (percenként) dönt. Kiemelőszín-váltáskor a dizájnrendszer CSS-e újraépül (ritka).
- Teszteléshez: `PTH_DEMO_THEME=light|dark|auto`.

## 6. A Beállítások új szerkezete

```
┌──────────────┬──────────────────────────────────────────────┐
│ ← Beállítások│ Kijelző                         (állapotsor) │
│              │ Felbontás és méret                           │
│ Hálózat      │ ┌──────────────────────────────────────────┐ │
│  Otthon, 82% │ │ Felbontás                     1280×720 › │ │
│▐Kijelző     ─┤ ├──────────────────────────────────────────┤ │
│▐ 1280×720, … │ │ Felületméret                       100%  │ │
│ Hang         │ │ ▬ ▬ ▬ ▬ █ ▬ ▬ ▬ ▬ ▬ ▬                    │ │
│ Megjelenés   │ │ [Alap (100%)] [Alkalmazás]               │ │
│ …            │ └──────────────────────────────────────────┘ │
└──────────────┴──────────────────────────────────────────────┘
  sáv = égbolt     a kiválasztott fül = a lap színe
```

- Bal oldalon **mindig** a kategóriasáv (élő összefoglalóval; a Rendszer mellett a frissítés-
  pöttyök), jobb oldalon a kategória lapja.
- Mélyebb részletek **aloldalon, a jobb panelen belül**, „← <szülő>” fejléccel. A kategóriára
  újra koppintva a gyökérre ugrik vissza; másik kategóriára váltáskor az előző visszaáll a
  gyökerére.
- A launcher Stack-jében a keret neve `settings` (a kezdőlap Beállítások gombja, minden régi
  oldal „← Vissza”-ja és a dokk Vissza gombja ide visz); a régi főlista `settings_old` néven
  megmaradt („Régi Beállítások nézet” a sáv alján).
- A Fejlesztői kategória csak fejlesztői módban látszik (Rendszer › Névjegy › Verzió 7 koppintás,
  mint eddig).

### Kategóriák

| Kategória | Tartalom | Állapot (1. lépcső) |
| --- | --- | --- |
| Hálózat | WiFi, Bluetooth | híd a régi oldalakra |
| **Kijelző** | felbontás (aloldal), felületméret, animációk, képernyő tisztítása | **új rendszerben kész** |
| Hang | hangerő, kimenet, automatikus BT-váltás, billentyűhang | híd |
| **Megjelenés** | téma (Világos / Sötét / Automatikus), kiemelőszín | **új rendszerben kész** |
| Kezdőlap | csempék, Home Assistant címe | híd |
| Android | állapot, indítás, alvás, ablakmód, közös mappa, takarítás | híd |
| Szolgáltatások | Bemondások, SMB, VNC, SSH | híd (közvetlenül a négy aloldalra) |
| Hely és idő | hely és napkelte, időzóna, dátum és idő | híd |
| Rendszer | frissítés, teljesítmény és hűtés (ventilátor, órajel, táp), névjegy, GNOME | híd |
| Fejlesztői | a „csak teszteléshez” adatok | híd |

A „Kezdőlap” kategória a javasolt listához képest új: a csempeszerkesztő és a Home Assistant címe
se a Kijelzőbe, se a Rendszerbe nem illik, és a kezdőlap a készülék fő képernyője.

## 7. Mi hova kerül (a mostani Beállítások összes eleme)

Jelölés: **kész** = már az új rendszerben; a többi az átírásig a hídon át a régi oldalon érhető el,
semmi nem veszett el.

| Mostani hely | Elem | Új hely | Megjegyzés |
| --- | --- | --- | --- |
| Főlista | 11 sor összefoglalóval, frissítés-pöttyök a Rendszeren | Kategóriasáv | **kész** – élő összefoglaló, pöttyök a Rendszer sorában |
| Főlista | Fejlesztői sor (rejtett) | Fejlesztői kategória | **kész** – csak fejlesztői módban |
| WiFi | hálózatok keresése, lista, csatlakozás, jelszó | Hálózat › WiFi (aloldal) | |
| Bluetooth | eszközök keresése, párosítás / csatlakozás, megjegyzett eszköz elfelejtése | Hálózat › Bluetooth (aloldal) | |
| Hang | hangerő-csúszka, −5% / +5% / némítás | Hang › Hangerő | főzőlap-csúszka 5%-os fokozatokkal; némítás kapcsoló |
| Hang | kimenet: Bluetooth / Kijelző (HDMI) | Hang › Kimenet | rádiólista |
| Hang | BT csatlakozáskor váltson rá | Hang › Kimenet | kapcsoló |
| Hang | billentyűhang be/ki, próbahang, hangerő (5–50%) | Hang › Billentyűhang | kapcsoló + választó + gomb |
| Kijelző | felbontás (1920×1080 / 1280×720), info | Kijelző › Felbontás (aloldal) | **kész** – rádiólista, frissítési gyakoriság, méretarány |
| Kijelző | felületméret 80–130%, ±5%, Alap, Alkalmazás | Kijelző › Felületméret | **kész** – főzőlap-csúszka (11 fokozat), Alap, Alkalmazás |
| Kijelző | animációk be/ki | Kijelző › Mozgás | **kész** – kapcsoló |
| Kijelző | képernyő tisztítása (30 mp érintészár) | Kijelző › Tisztítás | **kész** – „Zárolás”, utána vissza az új Kijelzőre |
| – (csak `PTH_ACCENT` / kód) | kiemelőszín | Megjelenés › Kiemelőszín | **kész** – új, mentett beállítás |
| – | téma | Megjelenés › Téma | **kész** – új |
| Kezdőlap | csempék szerkesztése (sorrend, új, törlés, szerkesztés) | Kezdőlap › Csempék (aloldal, a régi csempeszerkesztő) | |
| Kezdőlap | Home Assistant címe | Kezdőlap › Home Assistant | |
| Kezdőlap | hely: 6 város, név + koordináták, mentés | Hely és idő › Hely | napkelte/napnyugta kiírva |
| Kezdőlap + Rendszer | időzóna (6 gyakori, két helyen is) | Hely és idő › Időzóna | egyetlen helyen, rádiólista |
| Rendszer | dátum és idő kijelzése | Hely és idő › Dátum és idő | |
| Rendszer | Linux frissítés (ellenőrzés, frissítés és újraindítás) | Rendszer › Frissítés (aloldal) | |
| Rendszer | pi5-touch-home frissítés (ellenőrzés, frissítés, újratelepítés, újraindítás most / később) | Rendszer › Frissítés | |
| Rendszer | fejlesztői csatorna (dev ág) Ki / Be | Rendszer › Frissítés | kapcsoló |
| Rendszer | Asztal (GNOME) – csak ha telepítve | Rendszer › Műveletek | |
| Teljesítmény és hűtés | ventilátor: automatikus, 20–100% | Rendszer › Teljesítmény és hűtés | kapcsoló (auto) + főzőlap-csúszka |
| Teljesítmény és hűtés | CPU / GPU órajel (próbaidővel), mentés és újraindítás | Rendszer › Teljesítmény és hűtés › Órajel (aloldal) | a próbaidő-logika változatlan |
| Teljesítmény és hűtés | táptípus (gyári / nem gyári), feszültség, `usb_max_current_enable` | Rendszer › Teljesítmény és hűtés | választó; a `usb_max_current_enable=1` védelem változatlan |
| Android | állapot, indítás / ébresztés / leállítás | Android › Állapot | |
| Android | automatikus indítás | Android › Állapot | kapcsoló |
| Android | alvó Android (Ki / 5 / 10 / 30 perc) | Android › Alvás | választó |
| Android | appankénti fekvő / álló mód | Android › Alkalmazások (aloldal) | |
| Android | közös mappa és vágólap (info) | Android › Közös mappa | |
| Android | letiltott alkalmazások visszakapcsolása | Android › Takarítás (aloldal) | |
| Szolgáltatások | Bemondások: be/ki, kapcsolódási adatok, próbahang, zene szünetel / lehalkul, hangerő, token | Szolgáltatások › Bemondások (aloldal) | |
| Szolgáltatások | SMB: be/ki (jelszóval), adatok, jelszó módosítása, megosztott mappák | Szolgáltatások › Fájlmegosztás (aloldal) | |
| Szolgáltatások | VNC: be/ki, adatok (SSH-alagút), beállítások és biztonság, élő jelzés | Szolgáltatások › Távoli képernyő (aloldal) | |
| Szolgáltatások | SSH: be/ki, ujjlenyomat, jelszavas belépés, kulcs beolvasása, 10 perces párosítás, kulcsok törlése | Szolgáltatások › SSH (aloldal) | |
| Névjegy | verzió és rendszerállapot (7 koppintás → fejlesztői mód) | Rendszer › Névjegy | |
| Névjegy | IP, CPU, hőmérséklet, memória; SSD; indulási idő | Rendszer › Névjegy | |
| Fejlesztői | elrejtés | Fejlesztői | |
| Fejlesztői | feszültség, throttled magyarázat, VDD_CORE | Fejlesztői | „csak teszteléshez” adatok |
| Fejlesztői | hibanapló + törlés | Fejlesztői | |
| Fejlesztői | SSD-sebességmérés | Fejlesztői | |
| Fejlesztői | terhelésmérés 15 / 60 mp | Fejlesztői | |
| Fejlesztői | SSH / VNC parancsok | Fejlesztői | monospace (gépi szöveg) |
| Fejlesztői | indulási részletek | Fejlesztői | |
| Első indítás | varázsló | marad külön (nem Beállítás) | később ugyanezekkel az elemekkel |

## 8. Teljesítmény (60 FPS, GSK `gl`)

- Nincs `box-shadow`, `filter`, `blur`, átlátszó réteg és színátmenet a rendszerben; minden felület
  egyszínű téglalap (a GL renderelő egy draw-hívásban rajzolja).
- A főzőlap-csúszka szegmensei sima `Gtk.Box`-ok CSS-háttérrel (nincs Cairo-rajzolás, nincs
  textúrafeltöltés húzás közben); a sorok közti „vonal” valójában 1 dp rés.
- Téma = osztálycsere; a CSS egyszer töltődik be (kiemelőszín-váltáskor újra).
- Átmenetek: áttűnés (150 ms) és egyoldali rácsúszás (180 ms, `OVER_LEFT` / `UNDER_RIGHT`: csak az
  egyik lap mozog).
- Mérés: `tests/perf.sh` 3b. fejezete (az átmenet alatti képkockák). 2026-12-06, Pi 5, valódi
  `wayland-0`, `gl`: minden oldalváltó animáció ~60 FPS (átlag 61,3, legrosszabb 56,5), első
  frame 0,6–16,5 ms, a régi oldalak oldalváltása változatlan; indulás 511 ms (B4: 476 ms – az új
  keret felépítése ~+25 ms). Részletek: `tests/out/perf-v03-ds.md` (helyben).

## 9. Kiterjesztés a többi felületre (következő lépcsők)

- **Kezdőlap:** a háttér marad az élő égbolt (ez a rendszer forrása). Az állapotsor és az
  időzítőrács a rendszer tipográfiáját kapja (mondatkezdő, monospace nélkül); a csempék szögletes
  `surface` blokkok maradnak, a lenyomás `plate_press`. Rögzített témánál a nappali / éjszakai
  égbolt (már most így működik).
- **Összes app:** két panel ugyanezzel a sávval: bal oldalon kategóriák (Android, Linux, webappok)
  élő darabszámmal, jobbra a rács; a kiválasztott kategória ugyanúgy fül.
- **Alsó sáv (waybar):** a sáv színe = az éjszakai égbolt (`#0b121c`), feliratok a 16 dp-es
  gombstílusban; a CSS-t a `design.py` palettájából lehet generálni (`config.sh` sablon).
- Minden új oldal: `ds.Page` + szakaszok; régi `chip`-rácsok helyett `Choice` / `RadioRow`,
  `Gtk.Scale` helyett `LevelCell`, „Be / Ki” gombpár helyett `SwitchRow`.

## 10. Képernyőképek (1. lépcső)

Fej nélkül a Pi-n, 1280×720 (a Pi-n: `~/.cache/pi5-touch-home-test/`):
`ds-kijelzo-light.png`, `ds-kijelzo-dark.png`, `ds-kijelzo-felbontas-light.png`,
`ds-megjelenes-light.png`, `ds-megjelenes-dark.png`, `ds-hang-light.png` (híd),
`ds-kijelzo-light-1080.png` (FullHD, azonos fizikai méret).

```
bash run-headless.sh 1280x720 ds-kijelzo-light.png PTH_DEMO_PAGE=settings:kijelzo PTH_DEMO_THEME=light
```
