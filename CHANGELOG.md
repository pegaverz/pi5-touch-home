# Változásnapló

## v0.7.1 – tervezett

### Billentyűzet
- **Új ötsoros magyar kiosztás:** a számok, a magyar ékezetes betűk, a `@ / !`, a `Tab`, a kurzornyilak (`◀ ▶`), egyetlen `#+=` oldal (`Esc`, jelek) és a háromoldalas, saját kinézetű emodzsi-nézet közvetlenül elérhető; a földgömb gomb és a menüje megszűnt, az elrejtő gomb a sávéval azonos ikont kap. A `Ctrl` kimaradt, mert a `squeekboard 1.43.1` nem kapcsolja ki magától a következő gomb után.
- **Nagyobb, arányos magasság:** Normál méretnél a képernyő 37%-a (Extra nagynál legfeljebb 42%), a Széles és a Középső változat is megmaradt.
- **Számbillentyűzet szám- és PIN-mezőkhöz:** négysoros, nagy gombos számlap (Szélesnél 60%, Középsőnél 45% szélességben, azonos magassággal), PIN-nél írásjelek nélkül; az `ABC` gomb a teljes magyar kiosztásra vált, onnan a `123` vissza.
- **Chromium indítása után nem ugrik fel a billentyűzet:** csak a mezőnek szóló koppintás nyitja. Ha a mező válaszol, azonnal jön; ha az oldal elveszi a fókuszt, akkor sem villan fel, ha ez lassan történik; az ablak fejléce, a gombjai és az ablakmenü soha nem hozzák elő. A már kijelölt címsorra koppintva 0,25 mp múlva jön, mert arra az app nem ad jelet.

### Alsó sáv
- **Futó appok az alsó sávon:** ha az „Appok az alsó sávon” be van kapcsolva, a kitűzöttek után halvány függőleges elválasztóval a kitűzetlen futó appok is megjelennek (a kitűzöttek előnyben, a többi buborék nem mozdul, stabil sorrend, koppintásra előhozás/lerakás, hosszú nyomásra Kitűzés és Bezárás).
- **Animáció az appsoron és az Összes appban:** a kitűzetlen app ikonja és az elválasztó ~200 ms alatt kinő és előtűnik, bezáráskor ~180 ms alatt összemegy és elhalványul, kitűzéskor és levételkor átcsúszik az elválasztó másik oldalára, a futásjel középről nyílik és záródik a sávon és az Összes appban is; mozgás közben a látható helyen koppintható, az eltűnő ikon nem koppintható, kikapcsolt animációnál minden azonnal vált.

### Ablakok
- **Szélre húzható ablakok az osztott nézet helyett:** az ablakot a fejlécénél a bal vagy jobb szélre húzva fél, sarokba negyed, felülre teljes méretű lesz, húzás közben a kiemelőszínnel kijelölve látszik, hova kerül. Minden ablak önálló: lerakáskor és bezáráskor csak az az egy megy el, a mellette látszó a helyén marad. A régi ▭ gomb, a húzható elválasztó és az ablakpárok megszűntek.
- **Gépelés a félre tett ablakban:** a fél és a negyed ablak a saját szélességében a billentyűzet fölé megy, záráskor pontosan a helyére tér vissza.

### Hibajavítások és takarékosság
- **Sáv, gyorspanel és Android megbízhatósága:** javult az állapotikonok és üres appsor frissítése, a kapcsolók és hangkimenetek hibakezelése, az Android háttérzene védelme, a félbehagyott appindítás és bezárás kezelése, valamint az Appváltó és az Összes app lista pontossága.
- **Kézi ventilátor és ablakkezelés:** a ventilátor-parancsok sorrendje biztosított, az automatikus visszaállás minden helyzetben érvényesül, az ablakparancsok nem tévesztenek célt, a szélső csíkok és a belső kapcsolatok hibából is helyreállnak, a billentyűzet zárása pedig nem akadhat be.
- **Kevesebb felesleges munka:** csukott gyorspanel mellett nem töltődik borítókép, a percenkénti átszínezés csak valódi téma-, szín- vagy méretváltáskor fut, a megszakított Appváltó-mozgás azonnal elengedi a képét, és kikerült a használaton kívüli kód.
- **Ablakmozgás, Android-fejléc és billentyűzet:** teljes képernyőből kilépve a képkivágás mind a négy oldalon vág (üres téglalapnál azonnali váltás), Android-app bezárásakor a fejléc azonnal eltűnik vagy az előkerülő appot mutatja, gyors nyit-zárnál a billentyűzet parancsai sorrendben hajtódnak végre, a sáv érintésolvasója pedig ismétlődő hibánál sem pörög.
- **Android-app azonnali eltűnése bezáráskor:** a bezárás kérésekor az app azonnal kikerül az egységes futóállapotból a sávon, az Összes appban, a Kezdőlapon és az Appváltóban is; késő ablakesemény nem hozza vissza, sikertelen bezárásnál visszakerül, bezárás közbeni újranyitásnál pedig nyitva marad.
- **Mért pazarlások javítása (takarékosság):** a billentyűhang csak ténylegesen látható billentyűzetnél nyit hangcsatornát, gépelési szünetben elpihen (Bluetooth-on tovább marad meleg), kikapcsolva minden figyelője leáll; a hangszóró HTTP-kiszolgálója eseményre vár félmásodperces ébredés nélkül; a CPU-grafikon egyetlen nyitott leíróval, közös 1 mp-es órával mér tovább takarásban rajzolás nélkül; frissítés után csak egy VNC-őr és felügyeleti hurok marad; a Kezdőlap WiFi- és Bluetooth-állapota a sáv D-Bus jelzéseiből jön külön programindítások nélkül.
- **Ablakmozgás és képkivágás hibatűrése:** a képkivágás minden bemenetet egy helyen ellenőriz (véges, pozitív, pufferen belüli téglalap), hibás vagy hiányzó ablakhelynél és képméret-eltérésnél naplóval azonnali váltásra esik vissza, és egy animáció hibája egyik mozgásnál (teljes képernyő, osztott nézet, méretváltás, Appváltó) sem hagyhat beragadt réteget vagy omolhat össze.
- **Billentyűhang a kijelző hangszóróján (Beállítások › Hang):** új háromállású választó (*Kijelző / Mint a többi hang / Ki*, alapértelmezett: *Kijelző*). *Kijelző* módban a kattanás HDMI-n szól Bluetooth-zene mellett is (a fő kimenet és a HDMI tárolt hangerejének átállítása nélkül, némításkor elhallgatva, eltűnő HDMI-nél visszaesve és visszatérve); *Mint a többi hang* módban Bluetooth-nál a csatorna nyitva marad, amíg a billentyűzet látszik, így nem marad ki az első hang.
- **Egységes WiFi-, Bluetooth- és hangerő-állapot mindenhol:** újracsatlakozáskor a köztes állapotok nem törlik a hálózat nevét, kapcsolódás közben „Kapcsolódás…” látszik, 2 mp-nél rövidebb kiesésnél sehol nem villan fel a „Nincs kapcsolat”, állapotváltás elcsendesedése után egyszer lekérdezi a valódi D-Bus állapotot (állandó lekérdezés nélkül), és a Bluetooth- meg hangerő-változások a gyorspanelt is azonnal frissítik.
- **Alsó sáv Android-kezelés és visszatartott billentyűzet:** két futó Android-appnál csak a ténylegesen elöl lévő (saját ablak vagy közös Waydroid ablak aktív csomagja) számít elöl lévőnek, így a másikra koppintva vált, nem lerak; a nyitott Android beállítások saját ikonnal és névvel megjelenik a sávon; a visszatartott billentyűzet koppintás után rövid, együtemű fókusz-ellenőrzéssel kiszűri az üres területre, linkre vagy lapváltásra tett koppintást, a lassan fókuszáló mezőnél (nehéz oldal, hideg indulás) pedig már az első koppintásra feljön.

### Apró javítások
- **„Alacsony táp” jelzés:** 4,80 V helyett 4,70 V alatt szól, így rendes terhelésnél nincs kint.
- **Bezárt Android-app ablaka:** akkor sem marad rejtve a háttérben, ha közben más Android-app is nyitva van.
- **Nyitott billentyűzet téma- és színváltáskor:** a fölötte lévő ablak egy képpontot sem mozdul; ehhez a billentyűzet magassága egyes méretekben pár képponttal igazodott.

### Telepítés
- **Kevesebb csomag:** a `bindfs`, a `dmz-cursor-theme` és a `gir1.2-gtk-3.0` már nem kerül fel. A frissítő a már telepített gépekről is leveszi őket, de csak azt, amit igazolhatóan a telepítő tett fel, és amit más csomag nem használ (a `packages-retired.txt` alapján).

### Otthon ablak (Home Assistant)
- **Kamerák az Otthon ablakban, frissülő képekkel:** új „Kamerák” sor közvetlenül a Hőmérséklet fölött (elrejthető és átrendezhető a *Beállítások › Szolgáltatások › Home Assistant › Eszközök* lapon). A rács 1, 2, 2×2 vagy görgethető nézetben azonnal megnyílik, a képek háttérszálon, a megjelenítési méretre kicsinyítve, egyidejű kérés nélkül érkeznek (a kulcs csak fejlécben megy, kép és cím nem kerül lemezre vagy naplóba). A nagy ablak az Otthon ablak fölé nő, arányt tartva fekete csík nélkül, teljes képernyős nézettel, lapozással és különválasztott képforrással meg megjelenítővel a következő kör videólejátszásához.
- **Sorba állított kameraképek, régi kép felismerése, sima mozgás és menüikonok:** az Otthon ablak nyitásakor a látható kamerák egyesével, sorban előre töltődnek (lejátszáskor elsőbbséggel, hibánál egyszeri újrapróbálással, halk töltésjelzéssel); az elérhetetlen és bájtra azonos képet adó kamera elhalványítva „Nem elérhető” marad idő, „Élő” és Lejátszás gomb nélkül, elérhetőnél 10 mp azonos kép után „Nincs friss kép”. A teljes képernyő, a kilépés és az X egyetlen sima mozgással jár (kikapcsolt animációnál azonnal), és a bal sáv minden sora azonos oszlopban saját HA- vagy semleges szobaikont kapott.
- **Valódi kameravideó az Otthon ablakban (`gstreamer1.0-gtk4`, `gstreamer1.0-libav`, opcionális):** a lejátszás a rácsban helyben (egyszerre egy videó), a nagy ablakban és teljes képernyőn ugyanazzal a folyamattal megy, sima memóriás BGRA kicsinyítéssel (legfeljebb 15 kocka/mp, YUV/dmabuf nélkül), hang nélkül; H.265 hardveres dekóderrel (hiba vagy hiány esetén szoftveres tartalékkal), H.264 szoftveresen 360p-től 4K-ig (álló, 10-bites, hangos, fMP4 és MPEG-TS HLS folyamokkal is), MJPEG, ismeretlen tömörítésnél vagy csak WebRTC-s kameránál hiba nélküli frissülő képpel; eltűnő kamera „Nem elérhető”, visszatéréskor magától új állóképet kér, megszakadó videónál kétszer újrapróbál, utána marad a Lejátszás gomb; összeomlás esetén a videó biztonságos mód nélkül a következő frissítésig kikapcsol.
- **Egységes kameragombok:** egy közös képre tett gomb- és jelzéscsalád a csempén és teljes képernyőn (`48 dp` kör, `22 dp` ikon, egységes sötét alap, keret és margó), a Megnyitás minden méretben csak ikon, a Lejátszás optikailag a látható kép közepén áll (csak a gomb jelez), lejátszás közben koppintásra megjelenő és magától eltűnő Megállítás gomb, a nagy ablak fejlécében pedig azonos gombok és egy alapvonalra igazított név és állapot. A képen elhúzott vagy a csempén kívül felengedett ujj nem indít lejátszást.

---

## v0.7.0 – 2026-12-28

### Kezdőlap és óra időjárással
- **Widgetes Kezdőlap:** az óra, az időjárás és az időzítő helyén egy 8 × 4 kockás rács van, amelyet ujjal rendezhetsz be (hosszú nyomás: mozgatás, átméretezés, eltávolítás, tálca, több oldal).
- **Óra a tájon, időjárással:** az idő és a dátum a dombok fölött áll; a nap és a valódi fázisú hold az égen jár, este csillagokkal. Home Assistanttal a kinti időjárás (felhő, eső, hó, köd, villámlás) és a hőfok is megjelenik rajta. Rákoppintva kinyílik a 12 órás görbe és az 5 napos előrejelzés (*Szolgáltatások › Home Assistant › Időjárás*).
- **Égbolt háttér és appsor a dombon:** a napszakot követő égbolt és dombok az egész Kezdőlapon (új alapértelmezett; a többi háttérkép és a saját fotók megmaradnak). Az ikonok doboz nélkül, nagyobb méretben állnak a tájon, a futó app alatt rövid fehér vonallal.
- **Élő és takarékos háttér:** a Kezdőlap él, amikor látszik belőle valami (felhúzásnál, panelek mögött), de app mögött, képkeretnél és alvó kijelzőnél teljesen pihen.

### Otthon ablak (Home Assistant)
- **Közvetlen kapcsolat a lakás eszközeivel:** a *Szolgáltatások › Home Assistant* lapon megadott címmel és védett kulccsal minden eszköz magától betöltődik és élőben frissül. Az alsó sáv Otthon gombján riasztás (víz, füst, gáz), nyitott ajtó/ablak vagy az égő lámpák száma látszik.
- **Otthon ablak bármelyik app fölött:** balra a Kedvencek és a szobák, jobbra az eszközök nagy csempéken. Egy koppintás kapcsol, a redőny megáll, a zár és a kapu (és bármely megjelölt eszköz) megerősítést kér; a lámpák egy gombbal lekapcsolhatók.
- **Valódi színek és részletablak:** a lámpa a saját fényszínével és fényerejével világít, a klíma az üzemmódjáéval (hűtés, fűtés, szárítás, szellőzés), minden más a kiemelőszínnel. A részletablakban fényerő, fényszín, redőny, klíma, porszívó, ventilátor és érzékelők érhetők el; a csoportok tagjai külön is kapcsolhatók.
- **Hőmérséklet-oldal és napi görbe:** minden szoba a saját hőfokán áll, alul 6, 12 vagy 24 órás lejátszható idősávval és kinti hőfokkal. Egy szobára koppintva kinyílik a napi hőmérséklet- és páratartalom-görbe (*Szolgáltatások › Home Assistant › Hőmérséklet*).
- **Kedvencek, rendezés és kizárás:** a *Szolgáltatások › Home Assistant › Eszközök* lapon csillagozhatsz, elrejthetsz és szobát zárhatsz ki; az Otthon ablakban a csempék ujjal rendezhetők, és megadható a kijelző saját szobája is.

### Új gyorspanel, időzítő és felső sáv
- **Új gyorspanel:** felül a zene a borítójával (ha szól), alatta 6 nagy csempe, majd a teljes szélességben húzható hangerő- és fényerő-csúszka (némítás és sötét mód gombbal), legalul a kikapcsoló menü, a dátum és a Beállítások gomb.
- **WiFi, Bluetooth, Hang és Megjelenés a gyorspanelen:** a csempékre koppintva a panelen belül nyílnak a listák, egy koppintással csatlakozhatsz, és új WiFi jelszavát is itt adhatod meg.
- **Időzítő bármelyik appból:** a Gyorsbeállítások új csempéje két tekerhető dobos időzítőt nyit (gyorsgombokkal, kattogással, +1/+5 perc gombbal). Az időzítő kártyája a Kezdőlapon csak futás vagy lejárat közben látszik, és pontos marad óraátállításkor is.
- **Beszédes felső sáv:** a WiFi, a csatlakozott Bluetooth és a hangerő kapszulákban látszik; a *Kezdőlap › Felső sáv* lapon opcionális processzor-grafikon kapcsolható be. A Beállítások és a Kikapcsolás gomb átkerült a gyorspanelbe.

### Saját alsó sáv, Összes app panel és gesztusok
- **Új, külön folyamatban futó alsó sáv:** kerek buborékos gombok, gyorsabb panelnyitás, jobb szélen az órával és a kapcsolati ikonokkal. Baj esetén magától a régi sáv indul el tartaléknak. A bezáró X kikerült a sávról (az appot a fejlécben és az Appváltóban zárhatod be); nyitott billentyűzetnél a billentyűzet-gomb lefelé nyilat mutat.
- **Összes app panel:** a középső gombra vagy a Kezdőlapon felfelé húzva az app fölött nyílik ki, keresővel, szűrővel és kitűzéssel; a régi teljes képernyős oldal megszűnt.
- **Appok az alsó sávon:** *Megjelenés › Navigációs sáv* (alapból kikapcsolva). Az appsor a Kezdőlapról a sávra költözik, egy közös buborékba a logóval, így minden app fölött kéznél van.
- **Gombok vagy Gesztusok, két elrendezés:** *Megjelenés › Navigációs sáv* (Gombok jobbra / Gombok balra). Gesztusoknál a navigációs gombok eltűnnek, és alulról felhúzva Kezdőlap, felhúzva-megállva Appváltó, a szélekről befelé húzva Vissza működik – egérrel (VNC) is.

### Mozgó ablakok
- **Kisebb ablak gomb:** a fejléc harmadik gombja (vagy a fejléc közepének lehúzása) a képernyő kétharmadára teszi az ablakot, és megjegyzi a méretét és a helyét.
- **Folyamatos ablakmozgások:** a kisebb és teljes méret váltása, az osztott nézet (30/50/70%, csere, kilépés), a teljes képernyő és a lerakás is simán, a helyéről a helyére mozog. A Lerakás gomb és a kis ablak is élő képpel a saját csempéjébe repül.

### Új kinézet és öt szín
- **Semleges szürke alap és öt kiemelőszín:** minden felület sík, egységes szürkéket kapott (nappal világos, este majdnem fekete). *Megjelenés › Kiemelés*: fekete-fehér (alapértelmezett), bordó, kobalt, petrol és szilva. A veszélyes gombokon ikon is van.
- **Saját logó és Beállítások X gomb:** új Pi5 Touch Home logó a Névjegyben, az első indításnál és az Összes app gombon; a Beállítások jobb felső sarkában közvetlen bezáró gomb.

### Bemondások, Android és rendszer
- **Bemondás feliratként a képernyőn:** a kimondott szavakkal haladó nagy felirat minden app és a képkeret fölött is látszik; a kritikus üzenet piros, és koppintásig marad (*Szolgáltatások › Bemondások*).
- **Hangosabb bemondás, biztos hang-visszaállítás:** a bemondás automatikusan a zene hangosságára erősödik; utána minden app (az Android és az mpv is) biztosan visszakapja az eredeti hangerejét, és frissítés sem vágja félbe. A `/status` végpont nem árulja el a küldő címét.
- **Android:** alvó Androidnál is bezáródik az app (a háttérben felébred, bezárja, majd visszaalszik); óvatosabb hálózat-helyreállítás, stabilabb rendszerfelület és tiszta fejléc.
- **Kézi ventilátor-szabályozás a Pi 5 kernelével is:** külön kernel-szabályozó nélkül is működik, leálláskor biztonságosan visszaáll automatikusra.
- **Frissítés és takarékosság:** frissítés után a felület magától átvált az új változatra, a félbemaradt frissítés következő induláskor befejeződik; csökkent a memóriahasználat hosszú futás után.

---

## v0.6.2 – 2026-12-24

### Navigáció
- **Élő kép az alulról felhúzáshoz:** az app képe az ujjad alatt összehúzódik, mögötte látszik a Kezdőlap, és elengedéskor az app a saját csempéjébe repül. Ha előbb visszahúzod az ujjad, minden marad a régiben. Teljes képernyőn, osztott nézetnél és nyitott billentyűzetnél is működik.
- **A Kezdőlap gomb is így megy:** az app képe magától összehúzódik, és a csempéjébe repül.
- **Újranyitáskor az app a csempéjéből nő ki:** ha egy futó appot a Kezdőlapra lépve hagytál ott, a csempéjére koppintva indítókép nélkül, azonnal jön vissza.
- **Fény a szélhúzáshoz:** ha a bal vagy a jobb szélről húzol befelé, zöld fény követi az ujjadat, és felerősödik, amint elég a Visszához. Szürke, ha nincs hova visszalépni. A böngészőben a saját nyila látszik helyette.
- **Nincs app-bezáró X az alsó sávon:** az appot a fejléc X-ével és az Appváltóban zárhatod be. Ha hiányzik, visszakapcsolhatod: *Megjelenés › Navigációs sáv › App bezárása gomb az alsó sávon*.

### Gyorsbeállítások
- **Bezáródik, ha az alsó sávra koppintasz:** a sáv üres részén is, érintésre és egérrel. A gombok előbb bezárják a panelt, aztán teszik a dolgukat; a Vissza csak a panelt zárja.
- **A billentyűzet nem marad mögötte:** a panel nyitásakor becsukódik, és csak akkor jön vissza, ha a szövegmezőbe vagy a billentyűzet gombjára koppintasz. A panelből indított képernyőképen sincs rajta.

### Android
- **A YouTube nem akad el töltésnél:** kb. 40 perc Android-használat után a videó helyén végtelenül forgott a karika, és csak az Android újraindítása segített. Az ok megszűnt.
- **Ha egy videó mégis elakad, magától helyrejön:** kb. 20 másodperc töltés után a rendszer újraindítja az Android videó- és hangkezelését, és ha ez nem elég, újranyitja a YouTube-ot. Az Android újraindítása előtt mindig kérdez.
- **Egy appnak egy ablaka van:** bezárás és újranyitás után nem marad hátra a régi, nem reagáló ablak.

### Kijelző
- **Elhalványulás leállítás előtt 40%-ra:** eddig 25%-ra ment.

---

## v0.6.1 – 2026-12-23

### Billentyűzet
- **Alacsonyabb:** a kijelző kb. egyharmadát foglalja el a fele helyett, és a színei a világos, illetve a sötét témát követik. A Fájlok így már kifér fölé; a Számológép alját továbbra is takarja.
- **Két kiosztás:** *Széles* (a gombok kitöltik a kijelzőt) vagy *Középső* (laptopnyi gombok középen). Váltás: *Megjelenés › Billentyűzet*, vagy az alsó sáv billentyűzet-gombjának hosszú nyomása.
- **Egyszerűbb bezárás:** nyitott billentyűzetnél a Vissza csak azt zárja be, az oldal és az app marad. Az alsó sáv billentyűzet-gombja ilyenkor X, és szintén bezárja. Az appot bezáró X addig eltűnik, így véletlenül sem zárod be az appot.
- **Osztott nézet:** a billentyűzet elrejtése után az az ablak marad aktív, amelyikbe írtál.

### Navigáció
- **Alulról felhúzás:** mindig a Kezdőlap, teljes képernyős videóból is egyetlen húzással. Az alsó sáv gombjairól is indíthatod.
- **Bal vagy jobb szélről behúzás:** Vissza. A böngészőben balról vissza, jobbról előre lapoz.
- **Felülről lehúzás:** csak a teljes képernyőből lép ki.
- **Vissza Androidban:** egyet lép az appon belül, és csak az app főoldaláról visz a Kezdőlapra.
- **Bezárás mentetlen munkával:** ha az app az X után kérdez (például „Menti a változtatásokat?”), a kérdés elöl marad, és a Kezdőlap csak a tényleges bezárás után jön.
- **Üres Appváltó:** az utolsó app bezárása után magától becsukódik.

### Kijelző
- **Elhalványul leállítás előtt:** kikapcsoláskor és újraindításkor a fényerő 25%-ra megy, Mégse után visszaáll. Teljes fényerőnél az újraindítás elakadhatott, mert a kijelző és az USB-s SSD együtt túl sok áramot vett fel.
- **Indulás legfeljebb 50% fényerővel:** utána szabadon állítható.

---

## v0.6.0 – 2026-12-23

### Újdonságok
- **Képkeret:** ha nem használod a gépet, a fotóid mennek teljes képernyőn, órával és időjárással (a Kezdőlapon 5, appban 15 perc után). Lejátszás közben nem indul el, és bármilyen érintésre eltűnik. A képeket a `Könyvtár/Képek/Képkeret` mappába tedd (almappa is lehet); amíg az üres, a beépített háttérképek mennek. Beállítás: *Megjelenés › Képkeret*, azonnali indítás a Gyorsbeállításokból.
- **Négy méret:** Kicsi, Normál, Nagy és Extra nagy a százalékos csúszka helyett; a korábbi beállításod a legközelebbire áll. A böngésző, a webappok, a többi Linux-app és az Android szövege most egyforma méretű.
- **Képernyőkép gomb a Gyorsbeállításokban:** a kép a `Könyvtár/Képek/Képernyőkép` mappába kerül, az üzenetre koppintva megnyílik. A régi `Képernyőképek` mappa képei is ide kerülnek át.
- **Simább Kezdőlap:** az animációkat a videokártya rajzolja, így kevesebbet dolgozik a processzor. Ha ez hibázik, a Kezdőlap magától visszavált a régi módra.

### Javítások
- **Mindig elinduló Kezdőlap:** tele lemezzel vagy sérült állapotfájllal is elindul, és a Biztonságos mód a saját hibája után is ad kezelhető felületet.
- **Félbeszakadt Linux-frissítés:** áramszünet után a felületről befejezhető, és a bejelentkezéskezelő frissítése után sem jön szöveges képernyő.
- **Android-összeomlás után** az Android egyszer, rendesen indul újra.
- **Gyors appváltás az Android betöltése közben:** a később megnyitott app marad elöl, és a fejléc meg az X gomb is hozzá tartozik.
- **Beállítások app fölött:** a Gyorsbeállítások csempéjének hosszú nyomására a Beállítások látszik, nem az app mögött nyílik meg.
- **Billentyűzet:** a böngésző, a webappok és a Szövegszerkesztő ablaka minden méretnél pontosan a billentyűzet fölé fér, rés és takarás nélkül. A Fájlok és a Számológép nem kicsinyíthető ennyire, az aljukat a billentyűzet eltakarja. A billentyűzet a Gyorsbeállítások bezárásakor nem jön fel magától.
- **Osztott nézet:** a Fájlok, a Szövegszerkesztő és a Számológép is pontosan leér az alsó sávig.
- **Saját fotók a háttérképek között:** a `Könyvtár/Képek` mappa képei is megjelennek.
- **Kevesebb memória:** az Appváltó bezárásakor a kártyák képei felszabadulnak.

### Kikerült
- **Esti fény:** a Gyorsbeállításokból és a Kijelző oldalról is.

---

## v0.5.2 – 2026-12-22

### Android
- **Nem fagy le teljes képernyőre váltáskor:** az Android kijelzőmérete rögzített, így a váltás nem méretezi át, és nem omlik össze tőle a grafikája. Ha felbontást váltasz, az Android szükség esetén szabályosan újraindul az új mérettel.
- **Az app teljes képernyőjét a rendszer is követi:** ha például egy videót teljes képernyőre teszel, a fejléc és az alsó sáv simán kicsúszik, kilépéskor visszacsúszik. A Vissza gomb előbb az appnak szól.
- **A „Betöltés…” kép időben eltűnik:** amint az app ablaka megjelent, nem csak a 15–40 másodperces időkorlátnál.

### Kijelző és billentyűzet
- **Gyorsabban eltűnő billentyűzet:** az ablak már a mező elhagyásakor visszakapja a teljes méretét, kikapcsolt animációnál is.
- **Biztonságosabb felbontásváltás:** a „Megtartod?” kérdés mindig látszik, a futó app sem takarja el, és válasz nélkül a régi felbontás a Kezdőlap újraindulása esetén is visszaáll.
- **Kezdőlap nagyított felületméretnél:** 1280×720-on 1,25× méretig teljesen kifér a dokk, 1–12 csempével.

### Appok és ablakok
- **Megbízható bezárás gomb:** az alsó sáv X gombja addig látszik, amíg app van a képernyőn, és azt az ablakot zárja be, amelynek a nevét a fejléc mutatja.
- **Az appok túlélik a Kezdőlap újraindulását:** a Chromium, a webappok, a többi Linux-app és az Android is tovább fut.
- **Gyorsabban nyíló Chromium:** az első megnyitás kb. 1,4 másodperccel rövidebb. Ezért a Chromium az utolsó ablaka bezárása után is fut a háttérben, kb. 270 MB memóriával.
- **Valós memóriaadat az Appváltóban:** a közösen használt memória csak egyszer számít; becslésnél „kb.” áll a szám előtt.

### Rendszer
- **Valódi haladás a Linux-frissítésnél:** a sáv a letöltést és a telepítést mutatja, és nem ugrik vissza.
- **Megmaradó rendszernapló:** újraindítás után is megvan (legfeljebb 200 MB, 1 hónap), így a hibanapló mentésében az előző indítás hibái is benne vannak.

---

## v0.5.1 – 2026-12-22

### Újdonságok
- **Android letöltése, haladása és törlése:** valódi folyamatjelzővel követhető az Android (Waydroid) letöltése és beállítása (folytatás, szabad hely és SHA-256 ellenőrzés, elakadásjelzés, megszakítás és újrapróbálás). A *Beállítások › Android* oldalon külön, megerősítést kérő „Android törlése” gomb található, amely biztonságosan leválasztja a csatolásokat, miközben a `~/Könyvtár`, a Chromium, a Linux-appok, a beállítások és a csempék megmaradnak.
- **Egyszerűbb helykereső:** egységes helykereső az első indítás varázslójában és a *Beállítások › Hely és idő* oldalon (városkeresés, „Helyem megkeresése” gomb, egysoros időzóna).
- **Alap csempék és Android-csempe értesítések:** friss telepítésen a YouTube csempe már az Android appot nyitja (a Xiaomi csempe kikerült az alapértékekből; a meglévő felhasználói csempék nem íródnak át). Ha egy Android-csempe appja nincs telepítve, vagy az Android még nincs fent / készül, a csempe halványul, koppintáskor rövid értesítő-buborék magyarázza meg a helyzetet, majd megnyílik a Play Áruház vagy a *Beállítások › Android*.

### Javítások
- **Android és `~/Könyvtár` stabilitás:** javított csatolás és leválasztás-védelem, megbízhatóbb hálózat- és fájlkezelés, biztonságos napló-maszkolás (a felhasználónév sem kerül ki az `android-init.log` exportba), pontosabb indítás-újrapróbálás friss bezárás után, valamint offline Waydroid-beállítás javításai.
- **Felület és billentyűzet:** az alsó sáv gombjai felbontás- és méretváltáskor is védettek és azonnal válaszolnak, a képernyő-billentyűzet elrejtő gombja megbízhatóan zár, az `AndroidHeader` közös méretarányból számol, az `osk_proxy` tisztán kezeli a Wayland-lekapcsolást és a félbevágott üzeneteket, a Home Assistant cím mentés előtt ellenőrzésre kerül, a megerősítő ablakok háttere teljesen átlátszatlan, és a frissítő fa-azonosító alapján is felismeri a naprakész állapotot.
- **Tesztek:** új osztályközi szerződés-teszt és izolált füstteszt-lépések.

---

## v0.5.0 – 2026-12-21

**Fontos váltás:** a Pi5 Touch Home ezentúl kizárólag a **Raspberry Pi OS Lite (64-bit, Debian 13 trixie)** rendszeren támogatott; az Ubuntu támogatása megszűnt (frissítésnél és telepítésnél a rendszer-ellenőrzés megvédi a régi telepítéseket).

### Újdonságok
- **Átállás Raspberry Pi OS Lite (Debian 13 trixie) alapra:** `deb` alapú Chromium, új `bootfs` / firmware kezelés, `PLATFORM` védelem a frissítőben, valamint egyszerű, kezdőknek szóló telepítési útmutató a `README.md`-ben (előzetes `git` telepítéssel, USB-s SSD és tápegység tanácsokkal).
- **Képernyő-billentyűzet csak koppintásra:** a magyar képernyő-billentyűzet csak szövegmezőre koppintásra vagy az alsó sáv gombjára nyílik meg, új beépített elrejtő gombbal közvetlenül az Enter mellett; az alsó sáv billentyűzet gombja a Gyorsbeállítások mellé került.
- **Összes app húzással és ablakpárok:** a Kezdőlapon felfelé húzva ujjkövetéssel nyílik az Összes app (a tetején lefelé húzva visszacsúszik); az osztott nézetű Linux-ablakpárok együtt rakhatók le, hozhatók vissza és jelennek meg az Appváltóban.
- **Egységes indítókép és finomabb kilépés:** minden app egységes indítóképpel indul, a kilépés pedig billentyűzettel együtt is villanás- és torzításmentes takaróréteggel történik; a régi, nem-fix Android-ablakmód kivezetve.
- **Biztonságosabb `~/Könyvtár` csatolás Androidba:** kernel mount API + MediaProvider UID/GID ID-leképezés az `SSH` almappa elrejtésével.
- **Fejlesztői csatorna:** a fejlesztői csatorna a v0.5.0-tól újra a `dev` ágat figyeli.

### Javítások
- **Előnézet és kilépő takarókép:** visszatartott (képernyőn nem látható) billentyűzet mellett is készül friss előnézet a Chromiumhoz és a Számológéphez; a kilépő takarókép Linux SSD-ablaknál (pl. Chromium) a fejléc alá igazítva, ugrás nélkül jelenik meg (CSD-ablaknál, Androidnál, párnál és teljes képernyőnél is pontos helyen).
- **Billentyűzet koppintás-kapu:** ismételt, azonos sorban történt érintésnél lekérdezi az aktuális koordinátát (ismeretlen hely nem számít app-koppintásnak), így a sáv gombja elsőre villanás nélkül működik.
- **Android-ablakméret (`1280×620`):** friss indítás után automatikusan biztosítja a fix `1280×620` kliensméretet, hogy ne maradhasson `1280×664`-en.
- **Frissítés alatti hamis `dock_overlap`:** a sáv tervezett frissítés utáni újraindítása közben nem kerül hibák közé, de utána újra ellenőrzi, így a valódi hibák nem vesznek el.
- **Korábbi körök javításai:** `Appváltó` és `hwcomposer` stabilitás, `android_net_heal` diagnosztika, érzékeny adatok szűrése a hibanaplóban, alacsonyabb üresjárati terhelés és CI Debian trixie + CodeQL környezetben.

### Belső
- Minden megmaradt Ubuntu-ág, teszt- és CI-hivatkozás kivezetve (a betűtípusnál használt „Ubuntu” név maradt); a `CLAUDE.md` és a dokumentáció megtisztítva.

---

## Korábbi fejlesztési napló (v0.4.0 → v0.5.0 közben)

### Javítások
- **Billentyűzet-javítások, elrejtő gomb, egységes lerakás és könnyebb felhúzás (7b kör):**
  - *A (koppintás-kapu):* az alsó sávra és a billentyűzet saját felületére eső érintés, valamint a görgetés és a hosszú nyomás már nem számít beviteli koppintásnak (a sáv gombja első nyomásra villanás nélkül működik); osztott nézetben a másik ablakba tett első érintés is felhozza (a csempe-/Appváltó-váltásnál a felengedés megelőzi az ablakváltást); érintőeszköz újracsatlakozása `NETLINK_KOBJECT_UEVENT`-tel időzített lekérdezgetés nélkül helyreáll; a Számológépben csak a sáv gombja hozza fel; kézi bezárás után a sima koppintás (link) nem nyitja vissza (tartalék szabály, mivel a `labwc` nem ad mezőkoordinátát és a GTK4/Chromium újrakattintásra nem küld megbízható jelzést); az `osk/gate` napló rögzített `action`/`reason` szavakat enged át koordináta és szöveg nélkül.
  - *B (elrejtő gomb és sáv):* a magyar kiosztás mind az öt nézetébe bekerült a billentyűzet-elrejtő gomb közvetlenül az Enter mellé (a szóköz rovására, változatlan sorszélességgel és magassággal), jelzését az `osk_proxy.py` kiszűri (az app és a terminál sem kapja meg); az alsó sáv billentyűzet gombja mindhárom igazításnál a Gyorsbeállítások mellé került, és az X megjelenésekor sem mozdul el (a telepítő sablonja és a `design.py` egyezik).
  - *C (egységes lerakás):* a billentyűzet zárása minden kilépési úton (`Ház`, `Lerakás`, `X`, `gyökér-Vissza`, `Appváltó`) a takaróréteg alatt történik; a takarókép torzítás nélkül (`CONTAIN`) jelenik meg, nyitott billentyűzetnél Linux-ablakról nem készül zsugorított kép, Androidnál és párnál nem kerül rá a billentyűzet; a visszahozott ablak azonnal teljes méretűre áll vissza.
  - *D (Összes app húzás):* könnyebb határok (12% magasság vagy 300 px/mp pöccintés az elengedés előtti utolsó 100 ms-ból), a launcher alsó sávja fölötti részről is indulhat; a beúszás alatti koppintás/új húzás azonnal befejezi a céloldalt (az Összes app nem ragad a Kezdőlapon).
  - *Felügyelet:* javítva a `config.sh` `cleanup()` túlzottan tág `pkill` mintája, ami leállította az `osk_proxy.py` újraindító hurkát; a `post_update.py` hiányzó hurok esetén a normál felügyeleti hurkot indítja újra.
- **Összes app húzással, billentyűzet csak koppintásra és a 6. kör négy javítása (7. kör):**
  - *A1–A4:* 3. app indításakor a pár takaróképe a két ablak saját pufferéből áll össze (soha nem készül rá az indítókép); a leválasztás csak az adott párhoz tartozó osztóra hat (több párnál a másik osztója érintetlen marad); a pár visszahozása a `700 ms`-os védőidő megvárása nélkül jelzi a kész állapotot (cél: < 0,7 mp); bezáráskor az ablak azonosítós előnézete is azonnal törlődik.
  - *B (Összes app húzással):* a Kezdőlapon felfelé húzva az Összes app ujjkövetéssel (kb. 60 FPS, `root_overlay` eltolás, oldal-újraépítés nélkül) felcsúszik, az Összes app legtetején lefelé húzva visszacsúszik; görgetett listában a lehúzás görget, elengedéskor a távolság (negyed képernyő) vagy gyors pöccintés dönt; vízszintes/bizonytalan húzás, szélmozdulatok, szerkesztés, menük, Appváltó, Gyorsbeállítások és varázsló közben tiltva; kikapcsolt animációnál azonnali váltás.
  - *C (billentyűzet csak koppintásra):* az `osk_proxy.py` saját koppintás-kapuja (`OskTapGate`, új háttérfolyamat és üresjárati ébresztés nélkül, szöveg- és koordináta-naplózás nélkül) tiltja az automatikus fókusz miatti felugrást Linux/böngésző/jelszó ablakokban; valódi koppintásra (már fókuszban lévő mezőn is!) és az alsó sáv gombjára feljön, gépelés közbeni mezőváltásnál fent marad, az appot indító/váltó koppintást nem számítja be, hiba esetén pedig elérhető marad (Android, Összes app, Beállítások változatlanok).
- **Ablakpárok az osztott nézethez és az 5. kör négy hibájának javítása (6. kör):**
  - *A1–A4:* javítva a `launcher.py --open` fordított kilépési kód feltétele (`0` = siker, így nincs dupla indítás); minden ablak-összevetés ugyanazon a Wayland-kapcsolaton zajlik, folyamatok között pedig stabil `ext-foreign-toplevel` azonosító (`identifier`, `app_id`-vel és címmel ellenőrizve) megy át két azonos appú ablak (pl. két Chromium) megkülönböztetésével; az üresablak-ellenőrzés a `grim -T` helyett a saját Wayland-ablakképet (`capture_toplevel_png`) használja; az ablak nélkül, hibakód nélkül kilépő parancs-csempe indítóképe min. 0,5 mp után hibaüzenet nélkül eltűnik.
  - *A5:* a `07:40:01`-es `SIGSEGV` és `07:49:58`-as `DEAD_OBJECT` valódi Waydroid-esemény volt (rövid időn belül egymást követő `close_app` / `am force-stop` és újraindítás közben); a későbbi `07:48:40`-es naplóbejegyzés ugyanazt a régi crash sort olvasta újra.
  - *B (ablakpárok):* új közös `window_pairs.py` modul tartja nyilván az osztott párokat stabil azonosítóval (Android nem lehet párban, több pár is lehet, egy ablak csak egyben, újraindítás után nem marad meg, és a félméretben maradt ablakok teljes méretűek lesznek). Közös lerakás / Ház gomb egyetlen teljes osztott nézetet mutató takaróképpel és animációval; visszahozás Appváltóból, csempéről és Összes appból takarás alatt, indítókép nélkül; az Appváltó egy széles kártyát mutat valódi arányú két előnézettel, hosszú nyomásra „Szétválasztás” és „Bezárás” műveletekkel (a darabszám két appnak számolja); 3. app indításakor együtt kerül háttérbe; teljes képernyőről kilépve visszaáll; fejléc / alsó sáv `X` csak az adott ablakot zárja be, a másik teljes méretű marad.
- **Egységes indítókép, Appváltó betöltés közben és Linux osztott nézet apróságai (5. kör):**
  - Az Appváltó mostantól az aktív indítókép fölé nyílik az indítás megszakítása nélkül: a töltődő app kártyája ikonnal és „Betöltés…” felirattal jelenik meg (pillanatkép nélkül), bezáráskor visszatér az indítókép vagy a kész app, a nyitott Appváltó alatt elkészült app nem ugrik elé; a Ház és Lerakás megszakítja az indítást és a háttérben tartja a később elkészülő ablakot, a kártya bezárása pedig bezárja az appot; másik app indításakor az előző a háttérben tölt be anélkül, hogy előugrana.
  - Közös indítókép (`android_splash.py`) minden appnál (Linux, Chromium, webapp, Android) és minden indítási úton (Kezdőlap, Összes app, Appváltó újraindítás, gyorsbillentyű); valódi indításnál (`launch` és `switch`) kikapcsolt animációnál is legalább 500 ms megjelenés, már futó app előhozásánál azonnali; Linuxon 15 mp időkorlát magyar hibaüzenettel, `StartupWMClass`/webapp/egypéldányos/párbeszédablak-felismeréssel.
  - Linux osztott nézet (`splitter.py`, `toplevels.py`, `config.sh`): az ikonmenü „Bal / Jobb oldali félre” pontjai két félre tett Linuxos ablaknál ugyanazt a húzható elválasztót indítják (egy ablaknál elválasztó nélkül); rendszer- és gyermek-párbeszédablakokon a felesleges fejlécgombok tétlenek, és az ilyen ablakok nem bontják fel az osztást; húzás és koppintás után mindig az előtte aktív app kapja vissza a fókuszt (az alsó sáv Bezárás gombja végig látható marad). *(A képernyőszélre húzás a `labwc 0.20.2`-ben nem figyelhető meg megbízhatóan.)*
- **A régi Android-ablakmód teljes kivezetése és háttérbeli médiatár-frissítés (4. kör):** megszűnt az `android.fixed_window` kapcsoló és minden nem-fix ág, az apponkénti álló/fekvő `app_modes` aloldal, az alsó sáv forgatás gombja (`custom/rotate`, `nav_rotate.svg`), a szimulált billentyűs átméretezés (`_apply_labwc_mode`, `toggle_window`, `maximize_btn`, `title_double_click`, `W-A-d`/`l`/`r`/`q`/`p`), a `_close_other_waydroid_windows`, a csak régi módban élő geometria-helyreállítás és belépés-tiltás a teljes képernyő figyelőben, valamint az Android osztott nézet nudge-trükkjei; a régi `settings.json` kulcsok csendben kikerülnek, a régi `android-window.json` módok nem okoznak hibát. A `~/Könyvtár` médiatár-átnézése (`scan_volume`) leválva a háttérben fut (saját zár, 180 mp korlát, alvásgátlás futás közben, szabályos leállítás `android-umount`-kor), így nem tartja fel az első app nyitását. A `run-static.sh` és az Android egységtesztek izolált `PTH_EVENTS_LOG`-ot használnak (a naplózott `DEAD_OBJECT` események mind egységtesztek hamis bejegyzései voltak).
- **A `~/Könyvtár` láthatósága és írhatósága futó Androidon belül (3c):** a csatolás mostantól csak a boot befejezése (`sys.boot_completed`) és a közös tárhely (`/storage/emulated/0`) felállása után történik (álló Androidnál nem csatol, a fent maradt csatolást biztonságosan leválasztja; látszólag kész, de Androidban nem látható csatolást lecseréli); az ID-leképezés célja a `data/system/packages.list`-ből biztonságosan (`dir_fd` + `O_NOFOLLOW`, 10000–19999) kiolvasott MediaProvider UID/GID (nincs 1023-as visszaesés, régi 1023-as csatolást lecseréli); az `android-library-probe` és a `pi5-touch-home-check` (csak `RUNNING` állapotban, ébresztés nélkül) a futó Androidon belül (`/storage/emulated/0/Könyvtár`) ellenőrzi az almappákat, az üres és nem írható `SSH`-t, valamint a `Zene` alatti fájl- és mappaműveleteket Linux-oldali tulajdonos-ellenőrzéssel.
- **A `~/Könyvtár` Android-írás és leválasztás-védelem (`B-01` javítás, 3b):** javítva a `library_mount.py` fordított ID-leképezése (`felhasználó → 1023`), utólagos és meglévő csatolásnál kötelező `1023:1023` tulajdonos-ellenőrzéssel (a fordított régi csatolást lecseréli, foglaltnál érthető hibával megáll); elakadt (`EBUSY`) leválasztásnál rövid újrapróbálás után az `SSH`-rejtés azonnal visszakerül (`MNT_DETACH` nélkül, megosztott örökölt csatolásnál `MS_PRIVATE` után); új, fix paraméteres `android-library-probe` művelet valódi `1023:1023`-as `O_EXCL` írás-próbával (külön folyamatban, kiegészítő csoportok eldobásával, a próba utáni törléssel), amelyet a `pi5-touch-home-check` is hív csatolt `Könyvtár` esetén, Android ébresztése nélkül.
- **A `~/Könyvtár` biztonságos csatolása Androidba (`B-01`):** a root segéd új, root tulajdonú fájlleíró-alapú Python-segéddel (`library_mount.py`) járja be a home mappától a forrást és a `media/0` célt (`dir_fd` + `O_NOFOLLOW` + `O_DIRECTORY`, tulajdonos- és inode-ellenőrzéssel, meglévő `~/Könyvtár` módosítása nélkül); a csatolás az új Linux mount API-val (`open_tree` → `mount_setattr` `MS_PRIVATE` + `MOUNT_ATTR_IDMAP` → `fsopen`/`fsconfig`/`fsmount` `tmpfs` az `SSH` almappára még a leválasztott fán → `move_mount`) készül, így megszűnt a TOCTOU verseny és a Pi OS 6.18-as kernelen tapasztalt `shared` propagáció miatti `SSH`-elrejtési hiba is. A nem biztonságos útvonal-alapú `bindfs` visszaesés megszűnt; leválasztáskor a `/proc/self/mountinfo` ellenőrzése után `fchdir` + `umount2(UMOUNT_NOFOLLOW)` fut, idegen csatolást soha nem választ le.
- **Appváltó stabilitás, Android hálózatjavítás, eltávolítás, frissítés és tesztizoláció (5. kör: T-01..T-03, U-01, H-01):**
  - Appváltó már nem zárul be magától, amikor Android- vagy Linux-appból nyitják (lerakott ablak nem számít eltűntnek; nyitott Appváltó mellett valódi bezáráskor csak a kártyája tűnik el).
  - Android hálózatjavítás: pontos hibaok (`no_ip`/`no_ping`/`no_dns`/`timeout`), nem-hiba állapotok (`stopped`/`frozen`/`booting`), host offline védelem egyszeri naplózással, `5/15/30` perces ritkuló újrapróbálás és hosszabb (`45 mp`) időkorlát.
  - Eltávolító (`T-01`): saját labwc téma biztonságos törlése (`[ ! -L ]`), újraindító hurkok és minden `$APP` alatti folyamat leállítása `-u "$U"` szűrővel, `waybar.service` unmask utáni user `daemon-reload`.
  - Frissítés (`T-02`, `T-03`): a régi `vnc_guard.py` újraindul (élő `wayvnc` megszakítása nélkül); `sys_fingerprint` figyeli a `labwc-portals.conf`, `waybar.service` maszk, `pi5-touch-home-speaker.service` és `99pi5-touch-home-display-manager` fájlokat (symlinknél `readlink`).
  - Watchdog és `live_smoke.py`: monoton óra (`/proc/uptime`) NTP-ugrások ellen, szabályos `Lost connection to Wayland compositor` leállás hibanaplózás nélkül, szűk tűrésű többpontos teljes képernyős szín-ellenőrzés.
  - `U-01` / `H-01` / CI: `RootSandbox` izolált `PATH`/`zoneinfo`/`runuser`/`smbpasswd` (rootként is zöld), új root és fejléc tesztek, `actions/checkout@v5` + `setup-python@v6` (Node 24), halott mező és elavult komment takarítva.
- **UI-simaság, zombik, versenyhelyzetek és Android-újrapróbálás (S-03, S-05, S-06, S-07, S-08, `session_recover`):**
  - `launcher.py`, `android_splash.py` (S-03): a `launch_android_app` a gyorsítótárazott `self._toplevel_monitor_wins` listát adja át a `find_existing_window`-nak; a `_on_android_splash_before_timeout` háttérszálra viszi a `find_existing_window` + `is_app_drawn` ellenőrzést (`"checking"` állapot, `2 mp` őr-időzítővel, kivétel esetén azonnali időkorlát, generáció-ellenőrzéssel).
  - `navigation.py`, `keyclick.py`, `fullscreen_watch.py`, `waydroid_input.py`, `launcher.py`, `osk_proxy.py` (S-05): a `_focus_launcher_window` daemon szálon `subprocess.run(..., timeout=2.0)` hívást használ; `kill()` után mindenhol `wait(timeout=1.0)`, és `keyclick._play_click_blocking` `TimeoutExpired` esetén `kill()` + `wait()`.
  - `app_switcher.py`, `window_thumbs.py` (S-06): Android kártya *Újraindítás* csak a kiválasztott csomagot zárja (`close_app(pkg, keep_hidden=True)` háttérszálon), majd a központi `launch_android_app` útján indítja újra; `prune_thumbs` a háttérszálon fut a `_refresh_thumbs_bg` után, kihagyja a friss `.th.*` fájlokat és takarítja a 10 percnél régebbi árvákat.
  - `android_splash.py`, `app_exit.py` (S-07): `fade_ms`/`exit_ms == 0` (kikapcsolt animáció) esetén is `"fading"`/`"exiting"` állapot marad a `finish_fade`/`finish_exit` hívásig; a `cancel()` továbbra is azonnali.
  - `toplevels.py`, `android.py`, `speaker.py` (S-08): `_pending_syncs` csak a kiküldött `wl_display::sync` callback ID-kat fogadja el és törli feldolgozás után (a `wl_seat::capabilities` figyelmen kívül hagyva); nem blokkoló küldési puffer a `destroy` üzenethez; kis-/nagybetű-független `app_id` egyezés a `_find_handle_id`-ban; `fcntl.flock` kizárólagos zár (`0,5 mp` korláttal, külső belépési pontokon) az `android-window.json` módosításokhoz; `tempfile.mkstemp` hibaági törléssel a `speaker.make_test_wav`-ban.
  - `android.py` (`session_recover`): nem törött indítási hibánál (`_is_session_broken_error` hamis) előbb `1,5 mp` múlva egy sima újrapróbálás; teljes Waydroid munkamenet-újraindítás csak `broken` esetén vagy a második hiba után (max. 1×). A `session_recover` és `launch_err` naplóüzenet `sanitize_log_text` után max. `400` karakter.
- **Üresjárati terhelés és háttérébresztések csökkentése (E-01..E-05, dokk-figyelő):**
  - `vnc_guard.py`: `settings.json` mtime-cache, `PROBE_INTERVAL_S = 120.0`, `/proc/net/tcp` gyors figyelőport-ellenőrzés `probe_rfb` előtt, `is_ssh_active` (30 mp) és kikapcsolt `find_wayvnc_pids` (60 mp) ritkítás + `POLL_S = 15.0` / `STOPPED_POLL_S = 30.0` (a `SIGUSR1` azonnal ébreszt).
  - `android_sleep.py`: `NET_CHECK_INTERVAL_S = 300.0`, `CRASH_CHECK_INTERVAL_S = 300.0`, `IDLE_POLL_S = 15.0`, `FROZEN_POLL_S = 20.0`, és az `active_window_fn` a meglévő `_wl_watch_loop` gyorsítótárát használja új Wayland-kapcsolat helyett.
  - `android.py`: `wait_app_visual_ready` tartós `WaylandToplevelClient` kapcsolattal dolgozik és `0.25` mp-re korlátozza a `waydroid-drawn` hívásokat.
  - `event_log.py`, `osk_proxy.py`, `keyclick.py`: `EventLogger` blokkoló várakozással + `None` sentinellel ébred, az `osk_proxy` üresjáratban `None` timeouttal alszik (ha nincs halasztott visszaállítás), a `keyclick` démon 10 mp-re ritkít és `pactl` fallbacket csak hibás `SinkWatcher` esetén futtat.
  - `system_theme.py` és `navigation.py`: hiányzó cgroup könyvtár létező `/sys/fs/cgroup` mellett `"STOPPED"`-ként kezelve (`waydroid-night` nélkül), a `persist_state()` pedig csak állapotváltozáskor ír `nav-controller.json`-t.
  - `launcher.py`: a 3 mp-es `_geom_watch` dokk-időzítő kivezetve (a meglévő Waybar, OSK, toplevel, képernyő- és ablak-események lefedik), és az üresjárati `HOME_POWER_POLL_S` 60 mp-re ritkítva (beállításoknál / alacsony tápnál marad 5 mp).
- **`pi5-touch-home-check` Waydroid `booting` kezelés:** amíg a Waydroid még indul (`booting`), a teljes ellenőrzés legfeljebb 60 mp-et vár rá, utána pedig `[HIBA]` helyett tájékoztató `[INFO]` („Android még indul, az internetkapcsolatot később ellenőrzöm”) sort ír.
- **Hibanapló adatvédelme és szűrése (A-01..A-04):** a *Beállítások › Rendszer › Hibanapló mentése* mostantól a `~/Könyvtár/Hibanaplók/` almappába ment (`0600`, legfeljebb az utolsó 10 csomag megtartásával), és csomagolás előtt minden naplófájlból (`events.log*`, `errors.log*`, `journal.txt`, `logcat.txt`, `summary.txt` stb.) kiszűri az érzékeny adatokat (jelszavak, tokenek, API-kulcsok, `Authorization`/`Cookie` fejlécek, URL-paraméterek, Wi-Fi SSID/PSK, MAC-címek, külső IP-k, e-mail-címek) `[REJTVE:...]` jelöléssel; a rotált `events.log.*.gz` `0600` joggal jön létre, az `android_sleep` `logcat` sorai és a `speaker.py` URL-naplói szintén szűrtek.
- **Kezdőlap dokk-javítás korlátja:** `_repair_home_geometry()` korlátozása (`evaluate_home_repair_limit`: legfeljebb 1 javítás / 2 mp és 5 javítás / perc), túllépéskor egyszeri `dock_repair_limit` eseménnyel (`--problems` észleléssel) és `dock_repair` (`count`, `reason`) naplózással.
- **Kezdőlap dokk-átlógás figyelése és önjavítása:** `event_log` események a `launcher_geom` geometriához, a `waybar` újratöltéséhez és az `osk_proxy` zónaváltozásához; `dock_overlap` hibaészlelés (`pi5-touch-home-events --problems`), `Gtk.Stack` `vhomogeneous=False`, automatikus méret-helyreállítás (unmaximize/maximize) `Home` visszatéréskor és `waybar`/kimenet változáskor, valamint dokk-láthatósági ellenőrzés a `live_smoke.py`-ban és a `pi5-touch-home-check`-ben.
- **Waydroid-bezárás stabilitása (S-01):** a `toplevels.py:close_handle()` Waydroid-ablakra (`is_android_app_id`) a `close-app` / `close-active` futtatása után azonnal visszatér, többé nem küld Wayland `close` (opcode 5) kérést (`hwcomposer` `SIGSEGV` megelőzése).
- **Háttérszálak és átmeneti takarás védelme (S-02, S-04):** `try`/`except`/`finally` burkolás a `launcher.py`, `android_header.py`, `fullscreen_watch.py` és `navigation.py` háttérszálaiban; teljes képernyőre lépés közbeni azonnali appbezáráskor a folyamatban lévő `fs_enter`/`fs_exit` splash azonnali megszakítása; `android_header._on_minimize` elmenti az `_active_win`-t `hide_immediate()` előtt.

### Belső
- **Tesztjavítások és S110-rendezés:** a `tests/test-android-nav.sh` 1e esete a `_try_socket_ex` függvényre igazítva; az érintett Python modulokban (`android.py`, `navigation.py`, `osk_proxy.py`, `system_theme.py`) az S110 kivételkezelések naplózva vagy indokolt `# noqa: S110` megjegyzéssel ellátva; egységtesztek bővítése az E-01..E-05 optimalizálásokhoz.
- **Audit 2. kör biztonsági és teszt-javítások (B-04, B-07, `live_smoke.py`, S110):** `speaker-fw on` ellenőrzi a felhasználó `settings.json` (`speaker.enabled=true`) és `speaker.json` (`port`) adatait és tiltja az `5900` portot; `atomic_put` + `mktemp` és pontos `awk`-alapú `kv_set` a root segédben; `tests/live_smoke.py` Android ágának átállítása a fix ablak módra (`fixed_window=True`: 3 gombos saját fejléc, lerakás, `X` + S-01 ellenőrzés, a régi `fixed_window=False` ág megtartásával); érintett modulok S110-es kivételkezelései naplózva vagy indokolva.
- **Audit 1. kör biztonsági és telepítő-keményítés (B-02, B-03, B-05, B-06):** `android_tune_run` és `android.sh` a `target_dpi`-t felhasználói joggal számolja (`ensure-props --density`, `--home` nélkül); `tiles-sync` szigorított `app_id` regex (`^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`) és `--` opciózáró; `smb enable` rollback (`smbpasswd -d`) és sorrendváltás `testparm` utánra; `config.sh` `as_user` + `runuser -u`, valamint `pi5-touch-home-uninstall` `[ ! -L ]` és `pkill -u` védelem az új egységtesztekkel együtt.
- **Automatikus kódellenőrzés és CI (0. kör):** `pyproject.toml` (`ruff`, `bandit`, `vulture`), `.shellcheckrc` és `.gitleaks.toml` konfigurációk; kibővített `tests/run-static.sh` (beleértve a `subprocess` `timeout` AST-ellenőrzést); GitHub Actions (`.github/workflows/check.yml`) statikus ellenőrzésekkel, Pi nélküli egységtesztekkel és Python CodeQL-lel; nyilvánvaló kódtisztítások (fel nem használt importok/változók, duplikált tesztmetódus, `sha1(..., usedforsecurity=False)`).

## v0.4.0 – 2026-12-14

### Újdonságok
- **Fix Android-ablak (alapértelmezett új telepítésen) és 3 gombos fejléc:** új telepítésen alapból bekapcsolt a fix, teljes képernyőszélességű Android-mód (`android.fixed_window`, a *Beállítások › Android* alatt továbbra is kikapcsolható az egyéni ablakméretezéshez; a meglévő beállítás megmarad). Saját `44 dp`-s fejléc nyílik az ablak fölött (*Teljes képernyő*, *Lerakás*, *Bezárás*), amely fókuszvesztésnél és újraindítás után is stabilan a legfelső Android-ablakhoz igazodik.
- **Több párhuzamos Android-alkalmazás és villanásmentes indítás/kilépés:** egyszerre több Android-alkalmazás futhat a háttérben; meglévő app újranyitása `< 0,5 mp` alatt előtérbe ugrik. Indításkor, váltáskor és teljes képernyőre lépéskor témás indítókép (`android_splash`) fedi az ablakot és csak a végleges méret + első kirajzolás (`HAS_DRAWN`) után fedi fel együtt a fejlécet és az appot; elhagyáskor, lerakáskor, bezáráskor, Appváltó nyitásakor és gyökér-Vissza esetén atomi kilépő réteg (`app_exit`) zsugorítja és halványítja le egyben a fejlécet és az ablakot (kikapcsolt animációknál is egy lépésben).
- **Tabletes 16:9 Appváltó élő előnézetekkel:** teljes szélességű `Layer.OVERLAY` váltó vízszintesen görgethető, 16:9-es kártyákkal, aktív kiemeléssel, RAM-jelzővel, kártyánkénti bezárással / felfelé söpréssel, hosszú nyomásra *Újraindítás* lehetőséggel és *Mind bezárása* gombbal. A pillanatképek kizárólag háttérbe kerüléskor / Appváltó nyitásakor készülnek, a fehér vagy töltőképernyős képek szűrésével.
- **Központi tablet-navigáció:** egységes *origin*-követés a Kezdőlap, *Összes app* (görgetési pozícióval), *Beállítások*, Appváltó és Android gyökér-Vissza között; több nyitott appnál lerakás/bezárás után nem ugrik elő váratlan háttérapp.
- **Sötét mód szinkronizálása az appokkal és finom animációk:** közös napállás-alapú témakezelés (`system_theme`) a GTK-appokhoz, az `xdg-desktop-portal`/Chromium felületekhez és a Waydroid éjszakai módjához; egységes 60 FPS-es mozgások (`Beállítások › Megjelenés › Animációk` kapcsolóval).
- **„Fekete doboz” napló és Hibanapló mentése:** rotált, tömörített JSONL eseménynapló jelszó/SSID nélkül (`pi5-touch-home-events` és `--problems --since`), valamint egyérintéses *Hibanapló mentése* (`~/Könyvtár/hibanaplo-*.tar.gz`) a *Beállítások › Rendszer* menüben.

### Javítások
- **Android-hálózat és indítás/bezárás stabilitás:** valódi IP/DNS-próba (`waydroid-net-check`), gyorsított `waydroid-net-heal` az újraindítás nélküli önjavítással, maximális belső Android médiahangero megtartása, lassú Android-indulás hibamentes kezelése (45 mp védőkorlát, összeomlás-figyelés, `DEAD_OBJECT`/`Broken pipe` észlelése és egyszeri automatikus munkamenet-helyreállítás), valamint a `wlrctl toplevel close` elhagyása Android-bezárásnál (`hwcomposer.waydroid.so` `SIGSEGV` megelőzése) szellem-kártya szűréssel.
- **Megbízható VNC és WiFi-stabilitás:** külön figyelőszolgáltatás (`vnc_guard`) védi és szükség esetén újraindítja a `wayvnc`-t; NetworkManager `wifi.powersave = 2` az alvásmentes WiFi-kapcsolatért; gyári `waybar.service` maszkolása és állandó aktív jelölés eltávolítása a Kezdőlap sávgombról.
- **Összes app és képernyő-billentyűzet:** az *Összes app* megnyitásakor megszűnt a kéretlen billentyűzet-felugrás (fókusz-audit, `tap_only_entry`); `osk_proxy` fájlleíró- és CPU-terhelés-javítások.
- **Teljes képernyő és ablakkezelés:** pontos `app_id`-célzás több nyitott Android-appnál, felső sáv átfedés nélküli teljes képernyő és megbízható visszaállás.

### Belső
- **Audit 1–7. kör és erőforrás-biztonság:** izolált `systemd-run` Linux-frissítő, biztonságosabb `setup.sh` és `app-update` visszaállítás/zár/ág-ellenőrzés, szálbiztos háttérhívások, sorosított hangszóró-lejátszás, eseményvezérelt `event_log` író (0% üresjárati CPU) és bővített egység- valamint élő káosztesztek.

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
