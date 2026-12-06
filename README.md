# Pi5 Touch Home

Érintőkijelzőre tervezett, tablet-szerű kezdőlap és felület **Raspberry Pi 5** számítógépre (Ubuntu Server + Wayland / labwc + GTK4).

## Fő funkciók

- **Napállás-alapú kezdőlap:** valós időben változó háttér, nagy óra, 24 órás fénysáv, időzítő, testreszabható csempék (1–12 db) és „Összes app” nézet.
- **Érintésre méretezett kezelés:** alsó dokk (Kezdőlap, Vissza, Bezárás), kézmozdulatok, magyar képernyő-billentyűzet billentyűhanggal, felületméret- és felbontásváltás.
- **Beállítások felület:** WiFi, Bluetooth (automatikus újracsatlakozással), hangkimenet (BT / HDMI), kijelző, teljesítmény és hűtés (ventilátor, CPU/GPU órajel próbaidővel), Linux és Pi5 Touch Home frissítés.
- **Szolgáltatások:** hálózati hangbemondás (`:8124`), SMB fájlmegosztás + Windows hálózati felderítés (`wsdd-server`), VNC távoli képernyő (csak SSH-alagúton), SSH kulcskezelés és 10 perces párosítási mód.
- **Opcionális Android (Waydroid)** és egygombos átváltás GNOME asztalra.

## Követelmények

- **Raspberry Pi 5** (a telepítő ellenőrzi a `/proc/device-tree/model` fájlt; más hardveren nem fut le)
- **Ubuntu 64-bit** (arm64, Raspberry Pi-hez) – Server vagy Desktop image, működő hálózattal és SSH-val.
  Desktop image-en a telepítő az alap GDM helyett a greetd-t állítja be, és egy későbbi gdm3-frissítés
  sem veszi vissza (apt-utóhook).
- HDMI érintőkijelző

## Telepítés

SSH-n a Raspberry Pi 5-ön:

```bash
git clone https://github.com/pegaverz/pi5-touch-home.git ~/pi5-touch-home
cd ~/pi5-touch-home
sudo bash setup.sh
sudo reboot
```

Nem gyári (nem USB-PD) 5 V-os táp esetén, vagy opcionális GNOME asztali környezettel:

```bash
sudo bash setup.sh --non-official-psu
sudo bash setup.sh --non-official-psu --with-desktop
```

> Nem gyári tápnál az `usb_max_current_enable=1` sort már az **első indítás előtt** írd be a
> microSD kártya `config.txt` fájljának végére (a PC-n, a Pi Imager után), különben a Pi 5 az USB-s
> eszközöket korlátozott árammal indítja. A telepítő és a felület ezt a sort soha nem törli.

A telepítő többször is lefuttatható. Friss image első indítása után megvárja, amíg a háttérben
futó cloud-init, automatikus frissítés és snap-előkészítés befejeződik.

## Frissítés

A **Beállítások › Rendszer › Frissítés** menüpontban gombnyomással frissíthető az új kiadásokra (vagy kézzel: `cd ~/pi5-touch-home && git pull && sudo bash config.sh`).

Ellenőrzés:

```bash
pi5-touch-home-check
```

## Fejlesztőknek

Statikus ellenőrzés és Pi nélküli egységtesztek (PC-n, Linuxon vagy Windowson Git Bash-ből):

```bash
bash tests/run-static.sh
```

A Pi-n futó homokozós tesztek előkészítése: `PI=user@pi5.local bash tests/upload.sh`.

## Eltávolítás

```bash
sudo pi5-touch-home-uninstall
```

A teljes eltávolításhoz (a telepített extra csomagokkal és Androiddal együtt):

```bash
sudo pi5-touch-home-uninstall --full
```

*(A Chromium profil és a `config.txt` `usb_max_current_enable=1` beállítása eltávolításkor is megmarad.)*

## Licenc

[MIT](LICENSE)
