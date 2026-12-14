# Pi5 Touch Home

Érintőkijelzőre tervezett, tablet-szerű kezdőlap és felület **Raspberry Pi 5** számítógépre (Ubuntu Server + Wayland / `labwc` + GTK4).

![Kezdőlap](docs/screenshots/kezdolap.png)
![Beállítások – Megjelenés](docs/screenshots/beallitasok.png)

## Fő funkciók

- **Tablet-elrendezésű kezdőlap és finom animációk:** teljes képernyős, előre elmosott hátterek (beépített témák és saját fotók `~/Könyvtár/Képek` alól), nagy óra, időjárás- és időzítő üvegkártya, testreszabható alkalmazásdokk (`1–12` csempe), kereshető *Összes app* oldal és kikapcsolható 60 FPS-es animációk (*Beállítások › Megjelenés › Animációk*).
- **Két paneles Beállítások és rendszerszintű sötét mód:** világos / sötét / automatikus (napkelte–napnyugta) téma, amely szinkronizálódik a GTK-alkalmazásokkal, a Chromium/PWA-kkal és az Androiddal is.
- **Központi navigáció és tabletes Appváltó:** érintésre méretezett `44 dp`-s ablakfejléc, kétablakos osztott nézet áthúzható elválasztóval, valódi teljes képernyő, vízszintes 16:9 kártyás Appváltó élő előnézetekkel, villanásmentes Android-indítókép és animált kilépési átmenetek, valamint magyar képernyő-billentyűzet (`squeekboard`).
- **Gyorsbeállítások és takarítási zár:** alulról nyíló hangerő- és fényerő-csúszka, WiFi/Bluetooth/Némítás/Esti fény gyorsgombok, médialejátszó (*Most szól*) és 30 másodperces képernyő-takarítási zár.
- **Fix Android-ablak és több párhuzamos app (Waydroid):** új telepítésen alapból bekapcsolva (a *Beállítások › Android* menüben kikapcsolható a hagyományos, appanként átméretezhető ablakmódhoz); több párhuzamosan futó Android-app háttérben tartással, automatikus hálózat-ellenőrzéssel és alvó fagyasztással.
- **Szolgáltatások és diagnosztika:** hálózati hangbemondás (`:8124`), SMB fájlmegosztás (`Könyvtár` – a használatához előbb a **Beállítások › Szolgáltatások** oldalon kell bekapcsolni), önjavító VNC csak SSH-alagúton, SSH-kulcskezelés, beépített stabil/dev frissítő visszaállítással, biztonsági mód, valamint *Hibanapló mentése* a *Beállítások › Rendszer* menüben (`pi5-touch-home-events`).

---

## Telepítés

### A) Nulláról (még nincs Ubuntu a Pi-n)

#### 1. Mire lesz szükséged?
- **Raspberry Pi 5**
- **Tápegység:** ajánlott a **hivatalos 27 W-os Raspberry Pi USB-PD (5 V / 5 A)** tápegység
- **microSD kártya vagy USB SSD** (legalább 32 GB ajánlott)
- **Érintőkijelző** (HDMI + USB érintés)
- **Egy másik számítógép** (Windows, Mac vagy Linux) a rendszer kiírásához és a távoli belépéshez

#### 2. Rendszer kiírása a Raspberry Pi Imagerrel
1. Töltsd le és indítsd el a másik gépen a [Raspberry Pi Imager](https://www.raspberrypi.com/software/) programot.
2. **Eszköz (Raspberry Pi Device):** válaszd a **Raspberry Pi 5**-öt.
3. **Operációs rendszer (Operating System):** válaszd az *Other general-purpose OS › Ubuntu › **Ubuntu Server 26.10 (64-bit / arm64)*** képfájlt (ezen teszteltük; ne asztali *Desktop* változatot válassz!).
4. **Tárhely (Storage):** válaszd ki a microSD kártyát vagy az USB SSD-t.
5. **Beállítások (Edit Settings / Testreszabás):** még a kiírás előtt állítsd be mindegyiket:
   - **Gépnév (Hostname):** adj meg egy rövid, ékezet nélküli nevet (pl. `pi5` vagy `otthon`). Ebből lesz a `<gepnev>.local` hálózati cím és a hálózati fájlmegosztás neve (`\\<gepnev>\Könyvtár`).
   - **Felhasználónév és jelszó:** adj meg egy kisbetűs, ékezet nélküli felhasználónevet és erős jelszót (ezzel lépsz majd be SSH-n, és a fájlmegosztásnál is ez használható).
   - **WiFi:** kapcsold be, írd be a WiFi hálózatod nevét és jelszavát, az országot állítsd `HU`-ra.
   - **Időzóna és billentyűzet:** válaszd ki az időzónát (pl. `Europe/Budapest`) és a magyar (`hu`) billentyűzetet.
   - **Szolgáltatások (Services):** kapcsold be az **SSH**-t (*jelszóval történő hitelesítés* vagy saját nyilvános SSH-kulcs).
6. Írd ki a képfájlt a kártyára / SSD-re.

> **Csak nem gyári (nem USB-PD) 5 V-os / DC-DC táp esetén:** a kiírás után nyisd meg a számítógépen a **`system-boot`** partíción lévő `config.txt` fájlt, és az utolsó `[all]` rész alá írd be az `usb_max_current_enable=1` sort. Enélkül a Pi 5 az első indításkor korlátozott USB-árammal indul (USB SSD-nél meg is állhat). A telepítő és a frissítő ezt a sort soha nem törli.
>
> *Tipp stabil 5 V / 5 A képességű külső DC-DC tápnál (csak saját felelősségre):* ha az EEPROM bootloaderben is beállítod a `PSU_MAX_CURRENT=5000` értéket, a rendszer 5 A-es tápegységként kezeli (ellenőrizd előtte, hogy a táp és a kábelezés terhelés alatt is tartja az ~5 V-ot).

#### 3. Első indítás és a Pi megtalálása
1. Helyezd a kártyát/SSD-t a Pi 5-be, csatlakoztasd a kijelzőt és a tápot.
2. **Várj kb. 2–5 percet**, amíg a rendszer az első indításkor elvégzi a kezdeti beállításokat, csatlakozik a WiFi-re és elindítja az SSH szolgáltatást.
3. A Pi elérése kétféleképpen történhet:
   - A gépnévvel: `<gepnev>.local` (például `pi5.local`).
   - Ha a `.local` név nem működik, nézd meg a routered webes felületén (a csatlakoztatott eszközök listájában) a Pi **IP-címét** (alább `<PI-IP>`).

#### 4. Belépés SSH-n a másik gépről
- **Windows (PowerShell vagy Windows Terminal):** nyisd meg a *PowerShell*-t, és add ki a parancsot a saját felhasználóneveddel és gépneveddel:
  ```powershell
  ssh felhasznalo@gepnev.local
  ```
  *(Ha a `.local` cím nem érhető el, írd a gépnév helyére a Pi IP-címét: `ssh felhasznalo@<PI-IP>`.)*
- **Mac (Terminal) vagy Linux (Terminál):**
  ```bash
  ssh felhasznalo@gepnev.local
  ```
- Az első csatlakozáskor a `Are you sure you want to continue connecting (yes/no/[fingerprint])?` kérdésre írd be: `yes`, majd nyomj Entert.
- Ezután add meg a Raspberry Pi Imagerben beállított jelszót (gépelés közben nem jelennek meg karakterek, ez normális), majd nyomj Entert.

#### 5. A Pi5 Touch Home telepítése GitHubról
Az SSH-munkamenetben futtasd ezt a parancsot:

```bash
git clone https://github.com/pegaverz/pi5-touch-home.git ~/pi5-touch-home && cd ~/pi5-touch-home && sudo bash setup.sh
```

*(Ha nem gyári 5 V-os tápot használsz, a végén add hozzá a `--non-official-psu` kapcsolót: `sudo bash setup.sh --non-official-psu`. Opcionális GNOME asztali környezethez: `--with-desktop`.)*

- **Mi történik közben?** Ha még fut az Ubuntu első indítási előkészítése (`cloud-init`, csomagzár, `snapd`), a telepítő automatikusan megvárja. Ezután frissíti a rendszert, telepíti a Wayland/GTK4 felületet, a Chromiumot, a magyar képernyő-billentyűzetet, az opcionális Androidot (Waydroid) és beállítja az automatikus grafikus indítást.
- **Mennyi ideig tart?** Internet- és tárhelysebességtől függően **kb. 10–25 perc**.
- **Mikor indul újra?** Nem indul újra magától. Amikor a végén megjelenik a `Kész! Indítsd újra: sudo reboot` üzenet, futtasd:
  ```bash
  sudo reboot
  ```
  Az újraindulás után a kijelzőn megjelenik a Pi5 Touch Home felület.

---

### B) Ha az Ubuntu Server már fent van

**Mire figyelj előtte:**
- A rendszer **Ubuntu Server 26.10 (64-bit, arm64)** legyen (tiszta Server telepítés).
- **Ne legyen rajta asztali környezet** (GNOME, KDE stb.).
- Legyen működő internetkapcsolat és SSH.

Lépj be SSH-n (`ssh felhasznalo@gepnev.local` vagy `ssh felhasznalo@<PI-IP>`), majd futtasd a telepítőt:

```bash
git clone https://github.com/pegaverz/pi5-touch-home.git ~/pi5-touch-home && cd ~/pi5-touch-home && sudo bash setup.sh
```

A sikeres befejezés után indítsd újra a Pi-t:

```bash
sudo reboot
```

---

### C) Telepítés után és gyakori műveletek

- **Első indítási varázsló:** az első grafikus induláskor végigvezet a WiFi-csatlakozáson (ha még nincs), a hely és időzóna beállításán, a Home Assistant cím megadásán (opcionális), a kezdőlapi csempéken, valamint a táptípus és hangszóró-szolgáltatás kiválasztásán.
- **SMB fájlmegosztás (`Könyvtár`):** alapértelmezésben ki van kapcsolva – a **Beállítások › Szolgáltatások › Fájlmegosztás** menüben kapcsolható be és adható meg hozzá jelszó.
- **Android vezérlés:** az Android indítása, leállítása és ébresztése a **Beállítások › Android** oldalon, valamint a jobb felső sarokban nyíló **Kikapcsolás menü** Android gombján érhető el.
- **Google Play tanúsítás (ha egy app „nem kompatibilis” vagy az eszköz nincs tanúsítva):**
  1. Kérdezd le az Android GSF azonosítóját a Pi-n (elindított Waydroidnál):
     ```bash
     sudo waydroid shell -- sh -c "ANDROID_RUNTIME_ROOT=/apex/com.android.runtime ANDROID_DATA=/data sqlite3 /data/data/com.google.android.gsf/databases/gservices.db \"select * from main where name = 'android_id';\""
     ```
  2. Nyisd meg a `https://www.google.com/android/uncertified/` oldalt a Google-fiókoddal, add meg a kapott `android_id` számot, majd indítsd újra az Androidot a **Beállítások › Android** menüben (*Leállítás* → *Indítás*).
- **Frissítés a felületről:** **Beállítások › Rendszer › Frissítés** (stabil és fejlesztői `dev` csatorna, Linux `apt` és `snap` frissítések).
- **Biztonsági mód:** ha a fő felület indításkor egymás után **3 alkalommal** leállna, automatikusan elindul a *Biztonságos mód*, ahonnan elérhető a *Frissítés*, az utolsó hibanapló, a *Normál mód újrapróbálása* és az *Újraindítás*.
- **Vészhelyzeti frissítés és ellenőrzés SSH-n:**
  ```bash
  sudo /opt/pi5-touch-home/pi5-touch-home-root app-update stable v0.4.0 "$USER"
  pi5-touch-home-check
  ```
  *(Fejlesztői ághoz: `sudo /opt/pi5-touch-home/pi5-touch-home-root app-update dev dev "$USER"`)*
- **Eltávolítás:**
  - Felület és konfiguráció eltávolítása (`~/Könyvtár`, Chromium profil és `usb_max_current_enable=1` megmarad): `sudo pi5-touch-home-uninstall`
  - Teljes eltávolítás csomagokkal és Waydroid adatokkal: `sudo pi5-touch-home-uninstall --full` *(a `~/Könyvtár` törléséhez: `--delete-library`)*

---

### D) Támogatott környezet, ismert korlátok és hibák

- **Támogatott:** **Raspberry Pi 5**, **Ubuntu Server 26.10 (64-bit, arm64)**, HDMI érintőkijelző.
- **Nem támogatott:** korábbi Pi modellek (Pi 4 és régebbiek), **Raspberry Pi OS**, **Ubuntu Desktop** (ha GNOME asztal is kell, használd a `setup.sh --with-desktop` kapcsolót).
- **Ismert korlátok:**
  - **Fényerő-állítás HDMI-n:** ha a kijelző nem támogatja a DDC/CI vezérlést (és nincs háttérvilágítás-/gamma-vezérlés), a fényerő-állítás és az esti fény nem elérhető.
  - **Waydroid (Android) ablak:** ha ritkán induláskor nem nyit ablakot, állítsd le és indítsd újra a **Beállítások › Android** menüben, vagy indítsd újra a Pi-t.
  - **Tápfeszültség:** a Raspberry Pi 5 stabil működéséhez legalább **5,0 V** szükséges; feszültségesésnél figyelmeztetés jelenik meg.

## Fejlesztőknek

Statikus ellenőrzés és Pi nélküli egységtesztek:

```bash
bash tests/run-static.sh
```

A Pi-n futó homokozós tesztek előkészítése: `PI=user@gepnev.local bash tests/upload.sh`.

## Licenc

[MIT](LICENSE)
