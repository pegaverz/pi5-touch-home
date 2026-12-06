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
  nincs színátmenet, nincs elmosás. A szakaszok (sorlemezek) külső sarka mértékkel kerekített.
- **Ubuntu Sans Condensed Bold** a címekhez, ugyanaz a hang, mint az óráé és a csempéké. A
  törzsszöveg Ubuntu Sans (változó betűtípus, a `fonts-ubuntu` csomagból, új függőség nélkül).

**Két új motívum, mindkettő a konyhából:**

1. **A kiválasztott kategória saját kiemelést kap** (1. lépcső javítása, a gazda kérésére). Az első
   változatban a kiválasztott sor a lap színét kapta, és beleolvadt a tartalomba: ez a sávban
   olvashatatlannak bizonyult. Most halvány kiemelőszínű, lekerekített folt (világosban a
   sávnál sötétebb, sötétben a lapnál világosabb, így egyikbe sem olvad bele), a bal szélén
   vékony kiemelőszínű csík, és az ikon is kiemelőszínű lesz.
2. **Főzőlap-csúszka.** A fokozatos értékeket (felületméret, később hangerő, ventilátor) az
   indukciós főzőlap teljesítményskálája mutatja: minden fokozat egy külön szegmens, a
   bekapcsoltak a kiemelőszínnel égnek, az aktuális magasabb. Így a lépésköz (5%) látszik, és
   ujjal egy szegmensre koppintani pontosabb, mint egy vékony csúszkát húzni.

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
   (pl. „1280×720, felületméret 100%”), a sor jobb oldalán az aktuális érték áll.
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
9. **Egy vissza gomb:** a Beállításokban nincs saját „←” a sáv tetején; az alsó dokk „← Vissza”
   gombja (és az Esc) előbb a nyitott aloldalról a kategória gyökerére lép, onnan az előző
   oldalra (jellemzően a kezdőlapra). Aloldalon a fejléc „← Kijelző” gombja ugyanezt teszi, és
   kiírja, hova visz.

## 3. Tokenek

**Mértékegység: dp = képpont 1280×720-on, 100%-os felületméretnél.** A kód
`dp × UI_SCALE × 1,5`-tel számol (a launcher `UI_SCALE`-je FullHD-hoz viszonyít), így FullHD-n
ugyanakkora a fizikai méret, a felületméret-csúszka pedig mindent arányosan nagyít.

### Betűméret-skála (Ubuntu Sans, ~1,15-ös arány a 18-as törzs körül)

| Szerep | Méret (dp) | Súly | Megjegyzés |
| --- | ---: | --- | --- |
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

### Térköz és méretek

- Térközlépcső: 2, 4, 8, 12, 16, 20, 24, 32, 40 dp.
- Érintési cél: **min. 44 dp** (gomb, vissza, választó). Listasor: **56 dp**, alcímmel **68 dp**.
  Sávelem: 66 dp, a sáv szélétől 10 dp-re beljebb. Csúszka érintési sávja: 44 dp.
- Kategóriasáv: 316 dp széles; ikon 24 dp, jelzőcsík 4 dp. Lap belső margója: 36 dp oldalt, 18 dp
  felül. Szakaszok között 36 dp. A sorok a teljes panelszélességet kitöltik; a hosszú szöveg
  legfeljebb 88 karakteres sorokban tördelődik.
- Kapcsoló: 52 × 30 dp, gomb 24 dp. Főzőlap-szegmens: 14 dp magas, az aktuális 30 dp, köztük 3 dp.
- Sorok közti rés a lemezben: 1 dp (a lap színe látszik át, nem vonal).

### Sarkok és mozgás

| Token | Érték | Használat |
| --- | --- | --- |
| `surface` | 0 | sáv, lap |
| `group` | 10 dp | sorlemez külső sarkai (`:first-child` / `:last-child`, vágás nélkül), kiválasztott kategória |
| `control` | 8 dp | gomb, kapcsolósín, választó, vissza |
| `inner` / `seg` | 6 / 2 dp | választó opciója, kapcsológomb / csúszkaszegmens |
| `round` | kör | rádió, jelzőcsík, állapotpötty |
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
| Sáv ikonja | szöveg 22%-ban a sáv felé | ugyanígy |
| Kiválasztott kategória foltja | sáv + 16% nappali kiemelőszín | lap + 24% éjszakai kiemelőszín |
| Jelzőcsík és kiválasztott ikon | nappali kiemelőszín 20%-ban a szöveg felé | éjszakai kiemelőszín 40%-ban fehér felé |
| Veszély | `#b3392b` | `#a83a2f` |
| Időzítő (COIL) | `#ff5b1f` – nem a rendszer része, az időzítőé marad | |

Kontraszt (unittesztben ellenőrizve, mindkét témában, mindhárom kiemelőszínnel): szöveg ≥ 7:1,
halvány szöveg és gombfelirat ≥ 4,5:1; a kiválasztott kategórián a név ≥ 7:1, az összefoglaló
≥ 4,5:1, a csík és az ikon ≥ 3:1 (WCAG 1.4.11); a folt elválik a laptól (≥ 1,2:1) és a sávtól
(≥ 1,15:1), és valóban színes (nem szürke). Mért értékek: név 9,7–10,4:1, összefoglaló
5,0–5,3:1, ikon 4,0–5,4:1, folt a laptól 1,3–1,65:1.

## 4. Elemek (`src/ds.py`)

| Elem | Osztály / függvény | Leírás |
| --- | --- | --- |
| Oldalváz | `Page(title, back_label, on_back)` | fejléc: (← vissza) + cím, jobbra halvány állapotsor; alatta görgethető, a panelt kitöltő tartalom |
| Szakaszcím + sorlemez | `Page.section(cím)` | a visszaadott lemezbe kerülnek a sorok, 1 dp réssel; `set_section_visible(lemez, on)` a címmel együtt rejti |
| Hosszú szöveg | `text(szöveg)`, `Page.note(szöveg)` | tördelt, balra igazított, legfeljebb 88 karakteres sor |
| Ikon | `Icon(név)`, `icon_texture(név, szín, méret)` | `src/icons/<név>.svg`, a szín az SVG-be írva, pontos képpontméretű textúra (gyorsítótárral) |
| Listasor | `Row(cím, alcím, value=…, on_tap=…)` | cím / alcím balra, érték jobbra; `on_tap`-pal az egész sor gomb |
| Aloldal-sor | `nav_row(…)` | mint a sor, `›` jellel |
| Kapcsoló | `SwitchRow(cím, alcím, active, on_toggle)` | az egész sor kapcsol, a `Gtk.Switch` csak kijelez (8 dp-s sín, 6 dp-s gomb) |
| Csúszka | `Level`, `LevelCell(cím, lo, hi, step, érték, fmt, on_change)` | főzőlap-skála koppintással és húzással; a cellában nagy érték és opcionális gombsor (`add_action`) |
| Választó | `Choice([(kulcs, felirat[, színminta])], kiválasztott, on_select)` | 2–4 elemű szegmentált választó, a kiválasztott kiemelőszínű |
| Rádió | `RadioRow(cím, alcím, selected, on_tap)` | egyválasztós lista egy sora |
| Gomb | `button(szöveg, on_tap, kind)` | `secondary` (semleges), `primary` (kiemelőszín), `danger` |
| Művelet-sor | `action_row(cím, alcím, gomb, on_tap)` | sor jobb oldali gombbal (pl. „Zárolás”) |
| Aloldal-verem | `NavStack(root, widget)` | `push` / `pop` / `reset`, a fenti mozgással |
| Aloldal fejléc | `Page(…, back_label="Kijelző", on_back=…)` | „← Kijelző”: a gomb azt mondja meg, hova visz vissza |
| Fejléc-művelet, folyamatjelző | `Page.add_action(gomb)`, `Page.set_busy(on, szöveg)` | jobbra fent pl. „Keresés” / „Mentés”; a forgó jel mutatja, hogy háttérben dolgozik valami, a felület közben használható |
| Szövegmező | `entry(helyőrző, password=…)`, `entry_cell(cím, mező, alcím)` | 48 dp magas, 18-as betű; jelszónál felfedő szem; fókuszra a képernyő-billentyűzet (magyar) feljön |
| Jelszint | `Meter(4, szint)` | 4 kis szegmens a főzőlap nyelvén (WiFi-jelerősség), nem érinthető |
| Megerősítő gomb | `ConfirmButton(szöveg, művelet)` | veszélyes művelet: első koppintásra „Biztosan? Koppints újra”, 4 mp-ig élesítve, a második hajtja végre |
| Sor bal elemmel | `Row(…, leading=ikon)` | pl. app-ikon a lista elején |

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
- Teszteléshez: `PTH_DEMO_THEME=light|dark|auto`, kiemelőszín: `PTH_ACCENT=sage|slate_blue|teal`
  (ha nincs mentett `display.accent`).
- Az ikonok színe a témával, a kiemelőszínnel és a kiválasztással együtt vált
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
  sáv = égbolt; kiválasztva: halvány kiemelőszínű folt + ┃ csík + színes ikon
```

- Bal oldalon **mindig** a kategóriasáv (élő összefoglalóval; a Rendszer mellett a frissítés-
  pöttyök), jobb oldalon a kategória lapja.
- Mélyebb részletek **aloldalon, a jobb panelen belül**, „← <szülő>” fejléccel. A kategóriára
  újra koppintva a gyökérre ugrik vissza; másik kategóriára váltáskor az előző visszaáll a
  gyökerére.
- A launcher Stack-jében a keret neve `settings` (a kezdőlap Beállítások gombja és minden régi
  oldal „← Vissza”-ja ide visz); a régi főlista `settings_old` néven megmaradt („Régi Beállítások
  nézet” a sáv alján).
- Kilépés: az alsó dokk „← Vissza” gombja (Esc) – nyitott aloldalnál előbb a kategória gyökerére,
  onnan az előző oldalra (a kezdőlapra, ha onnan jöttél). A dokk „Kezdőlap” gombja mindig a
  kezdőlapra visz. A sáv tetején nincs külön vissza gomb.
- A Fejlesztői kategória csak fejlesztői módban látszik (Rendszer › Névjegy › Verzió 7 koppintás,
  mint eddig).

### Kategóriák

| Kategória | Tartalom | Állapot (2. lépcső, A kör) |
| --- | --- | --- |
| **Hálózat** | WiFi, Bluetooth (aloldalak) | **új rendszerben kész** |
| **Kijelző** | felbontás (aloldal), felületméret, animációk, képernyő tisztítása | **új rendszerben kész** |
| **Hang** | hangerő, némítás, kimenet, automatikus BT-váltás, billentyűhang | **új rendszerben kész** |
| **Megjelenés** | téma (Világos / Sötét / Automatikus), kiemelőszín | **új rendszerben kész** |
| **Kezdőlap** | csempék (szerkesztő aloldallal), Home Assistant címe | **új rendszerben kész** |
| **Android** | állapot, indítás, alvás, képsűrűség, ablakmód, közös mappa, gyári appok | **új rendszerben kész** |
| Szolgáltatások | Bemondások, SMB, VNC, SSH | híd (közvetlenül a négy aloldalra) |
| Hely és idő | hely és napkelte, időzóna, dátum és idő | híd |
| Rendszer | frissítés, teljesítmény és hűtés (ventilátor, órajel, táp), névjegy, GNOME | híd |
| Fejlesztői | a „csak teszteléshez” adatok, tényleges méretarány | híd + új sor (méretarány) |

A „Kezdőlap” kategória a javasolt listához képest új: a csempeszerkesztő és a Home Assistant címe
se a Kijelzőbe, se a Rendszerbe nem illik, és a kezdőlap a készülék fő képernyője.

## 7. Mi hova kerül (a mostani Beállítások összes eleme)

Jelölés: **kész** = már az új rendszerben; a többi az átírásig a hídon át a régi oldalon érhető el,
semmi nem veszett el.

| Mostani hely | Elem | Új hely | Megjegyzés |
| --- | --- | --- | --- |
| Főlista | 11 sor összefoglalóval, frissítés-pöttyök a Rendszeren | Kategóriasáv | **kész** – élő összefoglaló, pöttyök a Rendszer sorában |
| Főlista | Fejlesztői sor (rejtett) | Fejlesztői kategória | **kész** – csak fejlesztői módban |
| WiFi | hálózatok keresése, lista, csatlakozás, jelszó | Hálózat › WiFi (aloldal) | **kész** – jelszint-szegmensek; ismeretlen hálózatra koppintás = csatlakozás (jelszavasnál jelszó-aloldal billentyűzettel), mentettre = részletek: csatlakozás / leválasztás / elfelejtés (új) |
| Bluetooth | eszközök keresése, párosítás / csatlakozás, megjegyzett eszköz elfelejtése | Hálózat › Bluetooth (aloldal) | **kész** – új eszközre koppintás = párosítás és csatlakozás; párosítottra = részletek: csatlakozás / leválasztás / eltávolítás (új) |
| Hang | hangerő-csúszka, −5% / +5% / némítás | Hang › Hangerő | **kész** – főzőlap-csúszka 5%-os fokozatokkal; némítás kapcsoló |
| Hang | kimenet: Bluetooth / Kijelző (HDMI) | Hang › Kimenet | **kész** – rádiólista |
| Hang | BT csatlakozáskor váltson rá | Hang › Kimenet | **kész** – kapcsoló |
| Hang | billentyűhang be/ki, próbahang, hangerő (5–50%) | Hang › Billentyűhang | **kész** – kapcsoló + választó + gomb |
| Kijelző | felbontás (1920×1080 / 1280×720), info | Kijelző › Felbontás (aloldal) | **kész** – rádiólista; a frissítési gyakoriság (pl. 60 Hz) csak akkor látszik, ha a kijelző megmondja |
| Kijelző | tényleges méretarány (UI_SCALE) | Fejlesztői › Kijelző | **kész** – csak teszteléshez kell, ezért a Fejlesztőibe került |
| Kijelző | felületméret 80–130%, ±5%, Alap, Alkalmazás | Kijelző › Felületméret | **kész** – főzőlap-csúszka (11 fokozat), Alap, Alkalmazás |
| Kijelző | animációk be/ki | Kijelző › Mozgás | **kész** – kapcsoló |
| Kijelző | képernyő tisztítása (30 mp érintészár) | Kijelző › Tisztítás | **kész** – „Zárolás”, utána vissza az új Kijelzőre |
| – (csak `PTH_ACCENT` / kód) | kiemelőszín | Megjelenés › Kiemelőszín | **kész** – új, mentett beállítás |
| – | téma | Megjelenés › Téma | **kész** – új |
| Kezdőlap | csempék szerkesztése (sorrend, új, törlés, szerkesztés) | Kezdőlap › Csempék | **kész** – sorok ↑ / ↓ gombbal, koppintásra szerkesztő aloldal a jobb panelben, törlés megerősítéssel; a kezdőlapi hosszú nyomás a régi szerkesztőt nyitja |
| Kezdőlap | Home Assistant címe | Kezdőlap › Home Assistant | **kész** |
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
| Android | állapot, indítás / ébresztés / leállítás | Android › Állapot | **kész** |
| Android | automatikus indítás | Android › Állapot | **kész** – kapcsoló |
| Android | alvó Android (Ki / 5 / 10 / 30 perc) | Android › Alvás | **kész** – választó |
| Android | appankénti fekvő / álló mód | Android › Alkalmazások (aloldal) | **kész** |
| Android | közös mappa és vágólap (info) | Android › Közös mappa | **kész** |
| Android | letiltott alkalmazások visszakapcsolása | Android › Gyári alkalmazások (aloldal) | **kész** – kapcsolók, mindkét irányba (be: megtartja, ki: újra letiltja) |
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

### Döntések (2. lépcső, A kör)

- **Hangerő = főzőlap-csúszka** (0–100%, 5%-os fokozat, 21 szegmens), nem vékony `Gtk.Scale`:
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
  miatt a B kör végéig megmaradnak; a kezdőlap állapotsorának WIFI és HANGSZÓRÓ gombja már az új
  Hálózat › WiFi / Bluetooth aloldalt nyitja.

## 8. Teljesítmény (60 FPS, GSK `gl`)

- Nincs `box-shadow`, `filter`, `blur`, átlátszó réteg és színátmenet a rendszerben; minden felület
  egyszínű téglalap (a GL renderelő egy draw-hívásban rajzolja).
- A főzőlap-csúszka szegmensei sima `Gtk.Box`-ok CSS-háttérrel (nincs Cairo-rajzolás, nincs
  textúrafeltöltés húzás közben); a sorok közti „vonal” valójában 1 dp rés.
- Téma = osztálycsere; a CSS egyszer töltődik be (kiemelőszín-váltáskor újra).
- Átmenetek: áttűnés (150 ms) és egyoldali rácsúszás (180 ms, `OVER_LEFT` / `UNDER_RIGHT`: csak az
  egyik lap mozog).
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

## 10. Képernyőképek

Fej nélkül a Pi-n (`~/.cache/pi5-touch-home-test/`), helyben `tests/out/v03b/` (a `tests/out/` és a
`*.png` a `.gitignore`-ban van: a képeken WiFi- és Bluetooth-nevek látszanak, nem kerülhetnek a
nyilvános tárolóba). Javított 1. lépcső, 1280×720:
`b-kijelzo-light-sage.png`, `b-kijelzo-dark-slate.png`, `b-megjelenes-light-teal.png`,
`b-megjelenes-dark-sage.png`, `b-felbontas-light-slate.png`, `b-felbontas-dark-teal.png`,
`b-hang-hid-light-teal.png`, `b-hang-hid-dark-slate.png` (híd), `b-fejlesztoi-dark-teal.png`,
valamint `b-kijelzo-1080-light-teal.png` (FullHD, azonos fizikai méret, éles ikonok).

```
bash run-headless.sh 1280x720 b-kijelzo-light-sage.png PTH_DEMO_PAGE=settings:kijelzo PTH_DEMO_THEME=light PTH_ACCENT=sage
```

2. lépcső, A kör (`tests/out/v03c/`, ál `nmcli` / `bluetoothctl` adatokkal): `01-halozat`,
`02-wifi-lista`, `03-wifi-jelszo`, `04-bluetooth`, `05-wifi-mentett`, `06-hang`,
`07-hang-vilagos`, `08-kezdolap`, `09-kezdolap-sotet`, `10-csempe-szerkeszto`, `11-android`,
`12-android-appok`, `13-android-gyari`, `14-rail-fejlesztoi` (a sáv alján lévő kategória is
látható helyre görgetődik). Egy aloldal-művelet kiváltása képhez: `PTH_DEMO_CALL="halozat._open_password Hálózatnév"`
(csak `PTH_TEST` mellett).
