# Pi5 Touch Home

Érintőkijelzőre tervezett, tablet-szerű kezdőlap és felület **Raspberry Pi 5** számítógépre (Ubuntu Server + Wayland / `labwc` + GTK4).

## Fő funkciók

- **Tablet-elrendezésű kezdőlap:** teljes képernyős, előre elmosott hátterek (beépített témák és saját képek `~/Könyvtár/Képek` alól), nagy óra, időjárás- és időzítő üvegkártya, testreszabható alkalmazásdokk (`1–12` csempe) és kereshető *Összes app* oldal.
- **Egységes érintéses dizájn és két paneles Beállítások:** világos / sötét / automatikus (napkelte–napnyugta) téma, kiemelőszínek, nagy érintőgombok és kategóriákra osztott beállítások.
- **Alsó navigáció, ablakkezelés és Appváltó:** érintésre méretezett ablakfejléc, kétablakos osztott nézet áthúzható elválasztóval, valódi teljes képernyő, kártyás Appváltó és magyar képernyő-billentyűzet (`squeekboard`).
- **Gyorsbeállítások és takarítási zár:** alulról nyíló hangerő- és fényerő-csúszka, WiFi/Bluetooth/Némítás/Esti fény gyorsgombok, médialejátszó (*Most szól*) és 30 másodperces képernyő-takarítási zár.
- **Szolgáltatások és Android:** hálózati hangbemondás (`:8124`), SMB fájlmegosztás (`Könyvtár`), VNC csak SSH-alagúton, SSH kulcskezelés, Chrome/Chromium PWA-támogatás és opcionális Android (Waydroid).
- **Megbízhatóság:** beépített stabil/fejlesztői frissítő, automatikus visszaállítás hiba esetén és **biztonsági mód** indítási hiba esetére.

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
   - **Gépnév (Hostname):** adj meg egy rövid, ékezet nélküli nevet (pl. `pi5` vagy `konyha`). Ebből lesz a `<gepnev>.local` hálózati cím és a hálózati fájlmegosztás neve (`\\<gepnev>\Könyvtár`).
   - **Felhasználónév és jelszó:** adj meg egy kisbetűs, ékezet nélküli felhasználónevet és erős jelszót (ezzel lépsz majd be SSH-n, és a fájlmegosztásnál is ez használható).
   - **WiFi:** kapcsold be, írd be a WiFi hálózatod nevét és jelszavát, az országot állítsd `HU`-ra.
   - **Időzóna és billentyűzet:** válaszd ki az időzónát (pl. `Europe/Budapest`) és a magyar (`hu`) billentyűzetet.
   - **Szolgáltatások (Services):** kapcsold be az **SSH**-t (*jelszóval történő hitelesítés* vagy saját nyilvános SSH-kulcs).
6. Írd ki a képfájlt a kártyára / SSD-re.

> **Csak nem gyári (nem USB-PD) 5 V-os táp esetén:** a kiírás után nyisd meg a számítógépen a `boot` partíción lévő `config.txt` fájlt, és az utolsó `[all]` rész alá írd be az `usb_max_current_enable=1` sort. Enélkül a Pi 5 az első indításkor korlátozott USB-árammal indul (USB SSD-nél meg is állhat). A telepítő és a frissítő ezt a sort soha nem törli.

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

### C) Telepítés után

- **Első indítási varázsló:** az első grafikus induláskor végigvezet a WiFi-csatlakozáson (ha még nincs), a hely és időzóna beállításán, a Home Assistant cím megadásán (opcionális), a kezdőlapi csempéken, valamint a táptípus és hangszóró-szolgáltatás kiválasztásán.
- **Frissítés a felületről:** **Beállítások › Rendszer › Frissítés**
  - Alapértelmezésben a **stabil** kiadásokat követi.
  - A **Fejlesztői csatorna (dev ág)** kapcsolóval átválthatsz a legfrissebb, még tesztelés alatt álló fejlesztői verziókra (bármikor visszakapcsolható).
  - Ugyanitt ellenőrizhetők és telepíthetők a Linux (`apt` és `snap`) rendszerfrissítések is.
- **Biztonsági mód:** ha a fő felület indításkor egymás után **3 alkalommal** leállna, automatikusan elindul a *Biztonságos mód*, ahol közvetlenül elérhető a **Beállítások › Rendszer › Frissítés**, az utolsó hibanapló, a *Normál mód újrapróbálása* és az *Újraindítás*.
- **Vészhelyzeti frissítés SSH-n** (ha a felület nem érhető el vagy elakadna):
  ```bash
  sudo /opt/pi5-touch-home/pi5-touch-home-root app-update stable v0.3.0 "$USER"
  ```
  *(Fejlesztői ághoz: `sudo /opt/pi5-touch-home/pi5-touch-home-root app-update dev dev "$USER"`)*
  Rendszerellenőrzés:
  ```bash
  pi5-touch-home-check
  ```
- **Eltávolítás:**
  - Felület és konfiguráció eltávolítása (`~/Könyvtár`, a Chromium profil és az `usb_max_current_enable=1` megmarad):
    ```bash
    sudo pi5-touch-home-uninstall
    ```
  - Teljes eltávolítás az extra csomagokkal és a Waydroid (Android) adataival együtt:
    ```bash
    sudo pi5-touch-home-uninstall --full
    ```
    *(A `~/Könyvtár` tartalmának törléséhez add hozzá a `--delete-library` kapcsolót.)*

---

### D) Támogatott környezet, ismert korlátok és hibák

- **Támogatott:**
  - **Raspberry Pi 5** (a `setup.sh` ellenőrzi a `/proc/device-tree/model` fájlt)
  - **Ubuntu Server 26.10 (64-bit, arm64)** (4096-os kernel lapmérettel az Androidhoz)
  - HDMI érintőkijelző
- **Nem támogatott:**
  - Korábbi Raspberry Pi modellek (Pi 4 és régebbiek)
  - **Raspberry Pi OS**
  - **Asztali Ubuntu (Ubuntu Desktop)** – tiszta Ubuntu Server arm64-re telepítsd (ha GNOME asztalra is szükség van, használd a `setup.sh --with-desktop` kapcsolót)
- **Ismert korlátok és hibák:**
  - **Fényerő-állítás HDMI-n:** ha a kijelző nem támogatja a **DDC/CI** vezérlést (és nincs háttérvilágítás- vagy gamma-vezérlés), a fényerő-állítás és az esti fény nem elérhető.
  - **Waydroid (Android) ablak:** az Android ritkán előfordulhat, hogy induláskor nem nyit ablakot — **megoldás:** állítsd le és indítsd újra az Androidot a **Beállítások › Android** menüben, vagy indítsd újra a Pi-t.
  - **Tápfeszültség:** a Raspberry Pi 5 stabil működéséhez legalább **5,0 V** szükséges (ajánlott a hivatalos 27 W-os táp); alacsony tápfeszültség vagy feszültségesés esetén a felület figyelmeztetést jelenít meg.

## Fejlesztőknek

Statikus ellenőrzés és Pi nélküli egységtesztek (Linuxon vagy Windowson Git Bash-ből):

```bash
bash tests/run-static.sh
```

A Pi-n futó homokozós tesztek előkészítése: `PI=user@gepnev.local bash tests/upload.sh`.

## Licenc

[MIT](LICENSE)
