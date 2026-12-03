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
- **Ubuntu Server 64-bit** (arm64, Raspberry Pi-hez), működő hálózattal és SSH-val
- HDMI érintőkijelző

## Telepítés

SSH-n a Raspberry Pi 5-ön:

```bash
git clone https://github.com/pegaverz/pi5-touch-home.git ~/pi5-touch-home
cd ~/pi5-touch-home
sudo bash setup.sh
sudo reboot
```

Nem gyári (nem USB-PD) 5 V-os táp esetén:

```bash
sudo bash setup.sh --non-official-psu
```

## Frissítés

A **Beállítások › Rendszer › Frissítés** menüpontban gombnyomással frissíthető az új kiadásokra (vagy kézzel: `cd ~/pi5-touch-home && git pull && sudo bash config.sh`).

Ellenőrzés:

```bash
pi5-touch-home-check
```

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
