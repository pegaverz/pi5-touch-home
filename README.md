<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/logo/logo.svg">
    <img src="docs/logo/logo.svg" alt="Pi5 Touch Home" width="120" height="120">
  </picture>
</p>

<h1 align="center">Pi5 Touch Home</h1>

<p align="center">
  Érintőkijelzőre tervezett, tablet-szerű kezdőlap és felület <strong>Raspberry Pi 5</strong> számítógépre (<strong>Raspberry Pi OS Lite 64-bit / Debian 13 trixie</strong> + Wayland / <code>labwc</code> + GTK4).
</p>

![Kezdőlap](docs/screenshots/kezdolap.png)
![Beállítások – Megjelenés](docs/screenshots/beallitasok.png)

## Fő funkciók

- **Widgetes Kezdőlap és élő égbolt:** a napszakot követő égbolt és dombok (valamint beépített hátterek és saját fotók a `~/Könyvtár/Képek` alól), ujjal rendezhető widgetrács (óra valódi nap- és holdállással, Home Assistant-időjárással és 12 órás / 5 napos előrejelzéssel), testreszabható appsor (`1–12` csempe, amely igény szerint az alsó sávra is áthelyezhető), és a Kezdőlapon felfelé húzással megnyíló kereshető *Összes app* panel.
- **Otthon ablak (Home Assistant):** közvetlen kapcsolat a lakás eszközeivel bármelyik app fölött – Kedvencek, szobák, csoportok, valódi lámpaszínek, klíma, **Kamerák** (élő videóval vagy frissülő képekkel rácsban, nagy ablakban és teljes képernyőn), Hőmérséklet-oldal 6/12/24 órás görbével és kinti hőfokkal, valamint riasztások és égő lámpák száma az alsó sávon.
- **Képkeret:** tétlenség után a `~/Könyvtár/Képek/Képkeret` mappa fotói (almappákkal) teljes képernyőn, órával és időjárással; érintésre eltűnik. Üres mappánál a beépített háttérképek mennek. Beállítás: *Beállítások › Megjelenés › Képkeret*.
- **Négy méret:** Kicsi, Normál, Nagy és Extra nagy (*Beállítások › Kijelző*); a Kezdőlap, a böngésző, a Linux-appok és az Android szövege együtt változik.
- **Képernyőkép gomb:** a Gyorsbeállításokból egy koppintás, a kép a `~/Könyvtár/Képek/Képernyőkép` mappába kerül.
- **Két paneles Beállítások, öt szín és rendszerszintű sötét mód:** világos / sötét / automatikus (napkelte–napnyugta) téma és öt választható kiemelőszín (fekete-fehér, bordó, kobalt, petrol, szilva), amely szinkronizálódik a GTK-alkalmazásokkal, a Chromiummal, az alsó sávval, a billentyűzettel és az Androiddal is.
- **Központi navigáció, szélre húzható önálló ablakok és tabletes Appváltó:** érintésre méretezett `44 dp`-s ablakfejléc kisebb ablak gombbal (2/3 méret, megjegyzett hellyel), szélre húzható önálló ablakokkal (bal/jobb szélre fél, sarokba negyed, felülre teljes méret, húzás közben a leendő hely kijelölésével; lerakáskor és bezáráskor a mellette látszó ablak a helyén marad, gépeléskor pedig a félre tett ablak a saját szélességében a billentyűzet fölé megy), valódi teljes képernyő, vízszintes 16:9 kártyás Appváltó és folyamatos ablakmozgások.
- **Saját alsó sáv (Gombok és Gesztusok):** külön folyamatban futó sáv Vissza, Kezdőlap, Appváltó, Összes app, billentyűzet és Otthon gombbal, a jobb szélén az idővel és a kapcsolatokkal. Az Összes app panel bármelyik app fölött kinyílik, keresővel és szűrővel. Két gombelrendezés (Gombok jobbra / Gombok balra), opcionális appsor a sávon (a kitűzöttek mellett elválasztóval a kitűzetlen futó appokkal is), vagy **Gesztusok** mód gombok nélkül (*Megjelenés › Navigációs sáv*).
- **Szélmozdulatok:** alulról felhúzva Kezdőlap, felhúzva és megállva Appváltó, balról vagy jobbról behúzva Vissza, felülről lehúzva kilépés a teljes képernyőből (egérrel / VNC-n is).
- **Koppintás-alapú ötsoros magyar képernyő-billentyűzet (`squeekboard`) és számlap:** csak szövegmezőre koppintásra vagy az alsó sáv gombjára nyílik meg, a kijelző kb. 37%-át foglalja el (legfeljebb 42%). Az alapnézetben ott vannak a számok, a magyar ékezetes betűk, a `@ / !`, a `Tab`, a kurzornyilak (`◀ ▶`), egyetlen `#+=` oldal (`Esc`, jelek) és a háromoldalas, saját kinézetű emodzsi-nézet; szám- és PIN-mezőkhöz nagy gombos számlap nyílik (`ABC` / `123` váltással). Bezárja a Vissza gomb, a billentyűzet saját elrejtés gombja és az alsó sáv billentyűzet-gombja. Két kiosztás közül választhatsz: Széles vagy Középső (*Megjelenés › Billentyűzet*, vagy a billentyűzet-gomb hosszú nyomása), a billentyűhang pedig a kijelző hangszórójára is tehető (*Beállítások › Hang*).
- **Gyorsbeállítások és takarítási zár:** alulról nyíló panel felül médialejátszóval (*Most szól*), WiFi, Bluetooth, Időzítő (tekerhető dobokkal), Képernyőkép, Képkeret és 30 másodperces takarítási zár csempékkel, alatta hangerő- és (támogatott kijelzőn) fényerő-csúszkával, némítás- és sötétmód-gombbal, belső WiFi-, Bluetooth-, Időzítő-, Hang- és Megjelenés-lapokkal, valamint kikapcsoló menüvel és Beállítások gombbal.
- **Fix Android-kijelző és több párhuzamos app (Waydroid):** az Android rögzített kijelzőmérettel fut a `44 dp`-s fejléc és az alsó sáv között; ha az app teljes képernyőre vált (pl. videónál), a rendszer követi, és a sávok simán kicsúsznak. Több párhuzamosan futó Android-app háttérben tartással, követhető letöltéssel és elakadás-figyeléssel, külön megerősített törléssel a *Beállítások › Android* oldalon, automatikus hálózat-ellenőrzéssel, biztonságos `~/Könyvtár` megosztással és alvó fagyasztással.
- **Szolgáltatások és diagnosztika:** hálózati hangbemondás képernyő-felirattal (`:8124`), SMB fájlmegosztás (`Könyvtár` – a **Beállítások › Szolgáltatások** oldalon kapcsolható be), önjavító VNC csak SSH-alagúton, SSH-kulcskezelés, beépített stabil/dev frissítő visszaállítással, biztonsági mód, valamint *Hibanapló mentése* a *Beállítások › Rendszer* menüben (`pi5-touch-home-events`).

---

## Újratelepítés előtt

Ha egy már használt gépet telepítesz újra üres tárhelyre, előtte figyelj ezekre:

- **Amit érdemes elmenteni:** a **`~/Könyvtár`** mappa tartalmát (Képek, benne a Képernyőkép és a Képkeret mappa, Dokumentumok, Zene, SSH nyilvános kulcsok).
- **Ami elveszik az újratelepítéskor:** a telepített Android-appok és Google-/app-belépések, a Chromium-belépések és webalkalmazások (PWA-k), valamint a Kezdőlap csempeelrendezése és a beállítások (`~/.config/pi5-touch-home/`).
- **Amit az újratelepítés után újra meg kell adni:** WiFi (ha nem az Imagerben adtad meg), hely és időzóna, Home Assistant cím/token (ha használod), SMB-jelszó (ha bekapcsolod a fájlmegosztást), Bluetooth-párosítás, valamint az Android- és Chromium-belépések.

---

## Telepítés (kezdőknek, lépésenként)

### 1. Mire lesz szükséged?
- **Raspberry Pi 5**
- **Tápegység:** ajánlott a **hivatalos 27 W-os Raspberry Pi USB-PD (5 V / 5 A)** tápegység
- **microSD kártya vagy USB-s SSD** (legalább 32 GB ajánlott)
  - *USB-s SSD esetén:* friss Pi 5 bootloader ajánlott (**2026-12-02 vagy újabb**; a **2026-11-29-es** változat kerülendő). Ha USB túláram-figyelmeztetés jelenik meg, kösd az SSD-t **saját tápos USB hubra**.
- **Érintőkijelző** (HDMI + USB érintés)
- **Egy másik számítógép** (Windows, Mac vagy Linux) a rendszer kiírásához és a távoli belépéshez

### 2. Rendszer kiírása a Raspberry Pi Imagerrel
1. Töltsd le és indítsd el a másik gépen a [Raspberry Pi Imager](https://www.raspberrypi.com/software/) programot.
2. **Eszköz (Raspberry Pi Device):** válaszd a **Raspberry Pi 5**-öt.
3. **Operációs rendszer (Operating System):** válaszd a *Raspberry Pi OS (other) › **Raspberry Pi OS Lite (64-bit)*** (Debian 13 **trixie**) képfájlt! *(Ne asztali „Desktop” és ne 32 bites változatot válassz!)*
4. **Tárhely (Storage):** válaszd ki a microSD kártyát vagy az USB-s SSD-t.
5. **Beállítások (Edit Settings / Testreszabás):** még a kiírás előtt állítsd be mindegyiket:
   - **Gépnév (Hostname):** adj meg egy rövid, ékezet nélküli nevet (pl. `pi5`). Ebből lesz a `<gepnev>.local` hálózati cím és a fájlmegosztás címe (`\\<gepnev>\Könyvtár`).
   - **Felhasználónév és jelszó:** adj meg egy kisbetűs, ékezet nélküli felhasználónevet és erős jelszót (ezzel lépsz be SSH-n).
   - **WiFi:** kapcsold be, írd be a WiFi hálózatod nevét és jelszavát, az országot állítsd `HU`-ra.
   - **Időzóna és billentyűzet:** válaszd ki az időzónát (pl. `Europe/Budapest`) és a magyar (`hu`) billentyűzetet.
   - **Szolgáltatások (Services):** kapcsold be az **SSH**-t (*jelszóval történő hitelesítés* vagy saját nyilvános SSH-kulcs).
6. Írd ki a képfájlt a kártyára / SSD-re.

> **Ha nem gyári (nem USB-PD) 5 V-os tápot használsz:** a kiírás után nyisd meg a számítógépen a **`bootfs`** nevű kis FAT partíción lévő `config.txt` fájlt, és az utolsó `[all]` rész alá írd be ezt a sort:
> ```ini
> usb_max_current_enable=1
> ```
> Enélkül a Pi 5 nem ad teljes USB-áramot (USB-s SSD esetén el sem indulhat, vagy gyári tápot kér). A telepítőnél ilyenkor add meg a `--non-official-psu` kapcsolót is; a telepítő és a frissítő ezt a sort soha nem törli.

### 3. Első indítás és a Pi megtalálása
1. Helyezd a kártyát / SSD-t a Pi 5-be, csatlakoztasd a kijelzőt és a tápot.
2. **Várj kb. 2–5 percet**, amíg a rendszer elvégzi az első indítást, csatlakozik a WiFi-re és elindítja az SSH szolgáltatást.
3. A Pi elérése kétféleképpen történhet:
   - A gépnévvel: `<gepnev>.local` (például `pi5.local`).
   - Ha a `.local` név nem működik, nézd meg a routered admin felületén a Pi **IP-címét** (alább `<PI-IP>`).

### 4. Belépés SSH-n a másik gépről
- **Windows (PowerShell vagy Windows Terminal):**
  ```powershell
  ssh felhasznalo@gepnev.local
  ```
  *(Vagy IP-címmel: `ssh felhasznalo@<PI-IP>`.)*
- **Mac vagy Linux (Terminál):**
  ```bash
  ssh felhasznalo@gepnev.local
  ```
- Első csatlakozáskor a `yes/no` kérdésre írd be: `yes`, majd nyomj Entert.
- Írd be az Imagerben megadott jelszót (gépelés közben nem látszanak a karakterek, ez normális), majd Entert.

### 5. A Pi5 Touch Home telepítése GitHubról
A **Raspberry Pi OS Lite** alaprendszeren a `git` nincs előre telepítve, ezért az alábbi parancs először felteszi a `git`-et, majd letölti és elindítja a telepítőt:

```bash
sudo apt-get update && sudo apt-get install -y git && git clone https://github.com/pegaverz/pi5-touch-home.git ~/pi5-touch-home && cd ~/pi5-touch-home && sudo bash setup.sh
```

**Nem gyári 5 V-os táp esetén** a végén használd a `--non-official-psu` kapcsolót (idempotensen beírja az `usb_max_current_enable=1` sort a `/boot/firmware/config.txt` végére):

```bash
sudo apt-get update && sudo apt-get install -y git && git clone https://github.com/pegaverz/pi5-touch-home.git ~/pi5-touch-home && cd ~/pi5-touch-home && sudo bash setup.sh --non-official-psu
```

- **Mi történik közben?** A telepítő ellenőrzi, hogy Pi 5 + Raspberry Pi OS Lite 64-bit (trixie) fut-e, megvárja az esetleges csomagzárat, frissíti a rendszert, felteszi a Wayland (`labwc`) / GTK4 felületet, a `chromium` böngészőt, a magyar képernyő-billentyűzetet, előkészíti a Waydroid (Android) környezetet, és beállítja az automatikus grafikus indítást.
- **Mennyi ideig tart?** Internet- és tárhelysebességtől függően **kb. 10–25 perc**.
- **Újraindítás:** ha a végén megjelenik a `Kész! Indítsd újra: sudo reboot` üzenet, futtasd:
  ```bash
  sudo reboot
  ```
  Újraindulás után a kijelzőn már a Pi5 Touch Home jelenik meg.

### 6. Első beállítás (varázsló)
Az első grafikus induláskor egy rövid varázsló végigvezet:
1. WiFi-csatlakozás (ha még nincs hálózat),
2. helykereső (városkereső, „Helyem megkeresése” gomb és időzóna beállítása),
3. Home Assistant cím megadása (opcionális),
4. kezdőlapi csempék kiválasztása,
5. táptípus és hálózati hangszóró-szolgáltatás beállítása.

### 7. Android (Waydroid) beállítása
- Az Android letöltése, haladásának követése, indítása, leállítása, beállításai és törlése a **Beállítások › Android** oldalon érhetők el (megszakítással és újrapróbálással; törléskor a `~/Könyvtár`, a Chromium, a Linux-appok, a beállítások és a csempék megmaradnak). A **Gyorsbeállítások** kikapcsoló menüjének Android gombja szintén indítja/leállítja.
- Ha újraindítás után az Android még nincs befejezve, indítsd el egyszer a **Beállítások › Android** oldalról – az automatikus hangolás, a magyar nyelv és a `~/Könyvtár` megosztás magától beáll.
- **Google Play tanúsítás (ha a Play Áruház „nem tanúsított eszköz” üzenetet ad):**
  1. Kérdezd le az Android GSF azonosítóját a Pi-n (elindított Waydroidnál):
     ```bash
     sudo waydroid shell -- sh -c "ANDROID_RUNTIME_ROOT=/apex/com.android.runtime ANDROID_DATA=/data sqlite3 /data/data/com.google.android.gsf/databases/gservices.db \"select * from main where name = 'android_id';\""
     ```
  2. Nyisd meg a `https://www.google.com/android/uncertified/` oldalt a Google-fiókoddal, add meg a kapott `android_id` számot, majd indítsd újra az Androidot a **Beállítások › Android** menüben (*Leállítás* → *Indítás*).

---

## Frissítés, ellenőrzés és eltávolítás

- **Frissítés a felületről:** **Beállítások › Rendszer › Frissítés** (stabil kiadások a `main` ágról, opcionális fejlesztői csatorna a `dev` ágról, valamint Linux `apt` rendszerfrissítések).
- **Biztonsági mód:** ha a fő felület indításkor egymás után **3 alkalommal** leállna, automatikusan elindul a *Biztonságos mód*, ahonnan elérhető a *Frissítés*, az utolsó hibanapló, a *Normál mód újrapróbálása* és az *Újraindítás*.
- **Vészhelyzeti frissítés és ellenőrzés SSH-n:**
  ```bash
  sudo /opt/pi5-touch-home/pi5-touch-home-root app-update stable v0.8.1 "$USER"
  pi5-touch-home-check
  ```
  *(Fejlesztői csatornához: `sudo /opt/pi5-touch-home/pi5-touch-home-root app-update dev dev "$USER"`.)*
- **Kivezetett csomagok:** amire egy új változatnak már nincs szüksége (`packages-retired.txt`), azt a frissítő leveszi, de csak akkor, ha a telepítő tette fel, és más csomag nem használja. Ha nem állapítható meg, ki telepítette (például az `apt` naplója már törlődött), a csomag fent marad. Hogy mi maradt fent és miért, a `pi5-touch-home-check` kiírja.
- **SMB fájlmegosztás (`Könyvtár`):** alapértelmezésben ki van kapcsolva; a **Beállítások › Szolgáltatások › Fájlmegosztás** menüben kapcsolható be.
- **Eltávolítás:**
  - Felület és konfiguráció eltávolítása (`~/Könyvtár`, Chromium profil és `usb_max_current_enable=1` megmarad): `sudo pi5-touch-home-uninstall`
  - Teljes eltávolítás csomagokkal és Waydroid adatokkal: `sudo pi5-touch-home-uninstall --full` *(a telepítő által feltett, már kivezetett csomagokat is leveszi; a `~/Könyvtár` törléséhez: `--delete-library`)*

---

## Támogatott környezet és ismert korlátok

- **Támogatott:** **Raspberry Pi 5**, **Raspberry Pi OS Lite (64-bit, Debian 13 trixie)**, HDMI érintőkijelző.
- **Nem támogatott:** korábbi Pi modellek (Pi 4 és régebbiek), 32 bites rendszerek, **Ubuntu**, előre telepített asztali (*Desktop*) környezet.
- **Ismert korlátok:**
  - **Saját fejlécű GNOME-appok:** az ablakkezelő (`labwc`) korlátja miatt a saját fejlécű GNOME-alkalmazások (pl. Fájlok, Szövegszerkesztő) ujjal nem húzhatók a szélre (egérrel és az ablakmenüből igen).
  - **Billentyűzet Chromiumban:** a Chromium indítása után néhány gombja felhozhatja a képernyő-billentyűzetet.
  - **Fényerő-állítás HDMI-n:** ha a kijelző nem támogatja a DDC/CI vezérlést (és nincs háttérvilágítás-/gamma-vezérlés), a fényerő-állítás nem elérhető.
  - **Waydroid (Android) ablak:** ha ritkán induláskor nem nyit ablakot, állítsd le és indítsd újra a **Beállítások › Android** menüben, vagy indítsd újra a Pi-t.
  - **Tápfeszültség:** a Raspberry Pi 5 stabil működéséhez legalább **5,0 V** szükséges; feszültségesésnél figyelmeztetés jelenik meg.

## Fejlesztőknek

Statikus ellenőrzés és Pi nélküli egységtesztek:

```bash
bash tests/run-static.sh
```

A Pi-n futó homokozós tesztek feltöltése: `PI=user@gepnev.local bash tests/upload.sh`.

## Licenc

[MIT](LICENSE)
