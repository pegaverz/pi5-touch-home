# Változásnapló

## v0.7.0 – tervezett

### Új kinézet
- **Nyugodt, semleges alap:** a Kezdőlap gombjai, az alsó sáv, az ablakok fejléce, a panelek, a Beállítások és a billentyűzet ugyanazokat a szürkéket kapta, nappal világosat, este majdnem feketét. A felületek síkok: nincs derengés, színes fény és színátmenet.
- **Öt kiemelőszín:** *Megjelenés › Kiemelés*. Fekete-fehér (ez az alap), bordó, kobalt, petrol és szilva. Ami be van kapcsolva vagy ki van választva, teljesen kitöltődik vele. Koppintásra minden azonnal átvált, az alsó sáv, az ablakok fejléce és a billentyűzet is.
- **A veszélyes gombokon ikon is van**, így a piros a bordó mellett sem keverhető össze. A figyelmeztetés citromsárga.
- **Égbolt háttér:** az óra ege és dombjai az egész Kezdőlapon. Napkeltekor kivilágosodik, este vörösödik, éjjel csillagos, mindig a valódi napállás szerint. Ez az új alapértelmezett; a többi beépített és a saját képed megmarad a *Megjelenés* lapon.
- **Appok a dombon:** az alsó doboz eltűnt, az ikonok nagyobbak, és a tájon állnak. A futó app alatt rövid fehér vonal áll. Saját képnél a kép alja lágyan sötétedik, így a nevek szinte fehér fotón is olvashatók.

### Kezdőlap
- **Widgetek a Kezdőlapon:** a nagy óra, az időjárás és az időzítő helyén mostantól egy 8 × 4 kockás rács van, amelyet te rendezel be. Az első widget az óra, a többi sorban követi.
- **Óra:** az idő és a dátum egy tájon áll: a szám a dombokon, fölötte szabad az ég. A nap a valódi helyén jár, reggel a dombok mögül jön fel, este vörösen lemegy, éjjel csillagok vannak. A hold alakja a valódi holdfázis, a déli féltekén tükrözve. A nap és a hold sosem kerül a szám vagy a dátum mögé, akármekkora az óra: 2 × 1 kockától a teljes rácsig bármilyen lehet.
- **Időjárás az órában, a Home Assistantból:** az óra ege azt mutatja, ami kint van: felhő, eső, hó, köd vagy villámlás, és kiírja az időjárást a hőfokkal. A csapadék és a köd mozog, amíg az óra látszik. Ha nincs Home Assistant, vagy nincs benne időjárás, az óra ugyanolyan marad, mint nélküle.
- **Az időjárás részletei:** az órára koppintva kinő belőle egy ablak a következő 12 óra görbéjével és öt nappal, alatta szél, pára, csapadék esélye, napkelte, napnyugta és a hold állapota. Csak az látszik benne, amit a forrás megad.
- **Honnan jöjjön:** *Szolgáltatások › Home Assistant › Időjárás*. A forrás alapból az otthonod időjárása, de választhatsz másikat, vagy kikapcsolhatod. Ha megadod a kinti hőmérőt (ez ugyanaz, mint a Hőmérséklet lapon), az óra annak a hőfokát írja ki.
- **Rendezés ujjal:** tartsd rajta az ujjad fél másodpercig. A widgetet húzva viszed, a többi félrecsúszik előle; a jobb alsó fogantyúval átméretezed, az X-szel leveszed. Alul a tálcából újat tehetsz fel, az „Alaphelyzet” visszaadja az eredetit.
- **Több oldal:** legfeljebb öt, oldalra húzva lapozhatsz. Az üres oldal magától eltűnik, a Kezdőlap gomb az elsőre visz.
- **Folyamatos nyitás:** az időjárás ablaka egyetlen mozdulattal nő ki az órából, és húzódik vissza bele. Semmi nem nyúlik meg és nem élesedik ki utólag; a köd, az eső és a hó már az első képkockától rajta van (ha késik, 0,1 mp után nélküle indul, és 0,3 mp alatt úszik be), a kártyán pedig időjárás-váltáskor az éggel együtt úszik át. Mozgás közben koppintva onnan fordul vissza, ahol tart.
- **Élő háttér:** a Kezdőlap mindig él, amikor látszik belőle valami: az app felhúzása és lerakása közben, a Gyorsbeállítások, a hangerő vagy az Appváltó mögött, és lapozás közben is. App mögött, képkeretnél és alvó kijelzőnél teljesen áll, így nem fogyaszt.
- **Az első lapozás sem akad:** a szomszéd oldalak előre elkészülnek.
- **Az időzítő kártyája** csak akkor látszik, ha fut vagy épp lejárt. Új időzítőt a Gyorsbeállítások *Időzítő* csempéjéről indíthatsz; a képkeret időjárása megmaradt.
- **Az időzítő pontos marad, ha a gép órája átáll:** bekapcsolás után az óra a hálózatról áll be; egy korán indított időzítő ettől eddig azonnal megszólalhatott vagy órákat csúszhatott. A „kész” időpont az új órához igazodik.

### Ablakok
- **Működik a kisebb ablak gombja:** a fejléc harmadik gombja a képernyő kétharmadára teszi az ablakot, középre, újabb koppintásra vissza teljes méretre. Ha elhúzod vagy átméretezed, legközelebb azt a méretet és helyet kapod vissza. A fejléc közepét lehúzva ugyanígy kisebb lesz.
- **A kis ablak megtartja a méretét** lerakás, billentyűzet és osztott nézet után is, és lerakáskor azonnal eltűnik.
- **Folyamatos méretváltás:** a kisebb ablak és a teljes méret között az ablak négy oldala egyszerre, simán mozog, a fejléce közben nem nyúlik. Ha mozgás közben újra megnyomod a gombot, onnan fordul vissza, ahol tart.
- **Folyamatos osztott nézet:** az ablak összehúzódik a saját felére, a párja a mostani helyéről átmegy a másikra, vagy ha takarva volt, halványból előjön. Ugyanígy mozog a két ablak cseréje, a 30, 50 és 70 százalékos arány, és az is, amikor az egyik ablak bezárul vagy lekerül, és a másik teljes méretre nő. Az újranyitott pár a helyén, halványból jön elő.
- **Folyamatos teljes képernyő:** a linuxos ablak a helyéről nő a teljes képernyőre, a fejléce és az alsó sáv közben kiúszik; visszafelé ugyanígy.
- **A teljes képernyőről a Kezdőlapra lépve** az osztott pár lerakva marad, nem jön vissza magától.
- **A kis ablak is a csempéjébe repül:** lerakáskor a saját helyéről és méretéből indul, felhúzáskor követi az ujjad, újranyitáskor pedig a csempéből a saját helyére nő ki. Bezáráskor helyben tűnik el.
- **Nincs színes csík az Android-appok fejlécén**, és kilépéskor a fejléc egy képpontot sem ugrik.

### Alsó sáv
- **Új alsó sáv:** a gombok kerek buborékokban ülnek, koppintásra azonnal benyomódnak, és a panelek érezhetően gyorsabban nyílnak. A nyitott panel gombja a kiemelőszínnel telik meg.
- **Idő és kapcsolatok a sávon:** a jobb szélén mindig látszik az idő, a WiFi ereje vagy a kábel, a csatlakozott Bluetooth, a némítás, és egy pötty, ha van frissítés. Ide koppintva nyílik a gyorspanel.
- **Összes app panel:** a sáv középső gombja a futó app fölött nyitja ki az appjaidat, az app közben a helyén marad. Kereső és szűrő van benne, hosszú nyomásra a Kezdőlapra tűzheted az appot. A Kezdőlapon felfelé húzva az ujjadat követve jön elő. A régi, teljes képernyős oldal megszűnt. Az ikonok alatt világosban alig látszó árnyék van, sötétben semmi, a futó app vonala olyan, mint az alsó sávon.
- **App indítása bárhonnan:** a panelről indítva egyik appból a másikba nem villan be a Kezdőlap; a lerakott app a csempéjéből vagy a panelen lévő ikonjából nő ki.
- **Appok az alsó sávon:** *Megjelenés › Navigációs sáv*, alapból ki van kapcsolva. Az appsor a Kezdőlapról az alsó sávra kerül, így app fölött is kéznél van, a Kezdőlapon pedig több hely jut a widgeteknek. A logó és az appok egyetlen közös buborékban állnak, amely be- és kikapcsoláskor a logóból nyílik szét és oda húzódik össze. Koppintásra az app elindul vagy előjön, ha elöl van, lekerül; hosszú nyomásra a menüje jön. A futó app alatt kis vonal van, az elöl lévőé hosszabb. Az appok az ikonjukból nőnek ki, és oda húzódnak vissza. Ami nem fér ki, az az Összes appban van.
- **Két elrendezés:** *Megjelenés › Navigációs sáv*: Gombok jobbra (ez az alap) vagy Gombok balra. A régi beállításod magától átkerül: a Balból Gombok balra lesz, a Középből és a Jobbból Gombok jobbra.
- **Kevesebb memória, külön folyamat:** a sáv akkor is a helyén marad, ha a Kezdőlap újraindul. Ha a sávval baj van, magától a régi indul el helyette, akkor is, ha csak lassan, de újra és újra leáll.
- **Nincs app-bezáró X az alsó sávon:** az appot a fejlécben és az Appváltóban zárhatod be. A nyitott billentyűzet gombja sem X többé, hanem billentyűzet, alatta lefelé mutató nyíllal.
- **Felhúzás és megállás = Appváltó:** ha az alulról felhúzott ujj félúton megáll, az Appváltó jön elő, és az app képe egyetlen mozgással a saját kártyájába simul. Az app közben fut tovább; mellé koppintva ott folytatod. Megállás nélkül elengedve továbbra is a Kezdőlap jön.
- **Gombok vagy Gesztusok:** *Megjelenés › Navigációs sáv*. Gesztusoknál a Vissza, a Kezdőlap és az Appváltó gombja eltűnik a sávról, a helyét az appok kapják. Alapból a gombok maradnak, és érintőképernyő nélkül maguktól visszajönnek.
- **Egérrel is (VNC):** a sávról felfelé húzva Kezdőlap, megállva Appváltó; Gesztusoknál a két szélről befelé húzva Vissza.
- **Az óra a sávon percre pontos:** a percfordulón néha az előző percet rajzolta ki, és az a következő percig kint maradt.
- **Az Appváltóban minden Android-app a saját képével látszik:** a háttérben lévő app kártyájára az épp elöl lévő képe kerülhetett. Amíg egy appról nincs saját kép, az ikonja látszik.
- **A futó app jele mindig a jó ikonon van:** ha egy app neve vagy címe benne van egy másikéban, a jel és a mozgás is a pontosan egyezőé.

### Gyorsbeállítások
- **Új elrendezés:** felül a hangerő és a fényerő, alatta hat nagy gomb, legalul a zene a borítójával. A legnagyobb felületméretnél is elfér görgetés nélkül.
- **Biztonságosabb borítókép:** a letöltés átirányítása nem vezethet a helyi hálózatra, a túl nagy vagy sérült kép egyszerűen kimarad.
- **Új csúszka:** egyetlen nagy tömb, bárhol megfogod és húzod, vagy odakoppintasz, ahová szeretnéd. Az ikonjára koppintva a hang elnémul, majd visszajön. Ugyanez a csúszka van a hangerő-panelen és a Beállításokban is.

### Beállítások
- **A sáv billentyűzet-gombja nyitott billentyűzetnél nem zárja be a panelt:** ha az Összes appban, a gyorspanel WiFi-jelszó lapján vagy az Otthon ablakban nyitva a billentyűzet, a sáv billentyűzet-gombja (és dupla koppintása is) csak a billentyűzetet csukja be, a panel visszacsúszik a helyére és a beírt szöveg megmarad.
- **Bezáró X gomb a Beállítások jobb felső sarkában:** kerek, 44 dp-s semleges gomb nagy érintési hellyel a sarokig; aloldalról is egyből a Kezdőlapra visz, a nyitott billentyűzetet bezárja, lapváltáskor nem mozdul, dupla koppintásra sem indít el semmit a Kezdőlapon.
- **Saját logó a Névjegyben, az első indításnál, a GitHub-oldalon és az „Összes app” gombján:** háztetős π betű ponttal, minden méretben élesen; az alsó sáv gombján zártan `fg` vonallal és kiemelőszínű ponttal, nyitott panelnél `on_fg`-vel, a Kezdőlap „Összes app” csempéjén fehérrel.
- **Frissítés után magától az új változat fut:** akkor is, ha a frissítést nem a *Frissítés* oldalról indították. Ha épp egy app van elöl, megvárja, amíg újra a Kezdőlap látszik.
- **A billentyűzet nem ugrik elő színváltáskor:** sem a kiemelés, sem más megjelenési beállítás, sem frissítés nem nyitja ki magától, és a nyitottat sem csukja be. Csak a szövegmezőre koppintás és a billentyűzet gombja nyitja.
- **Kevesebb memória hosszú használat után:** az Otthon ablak, a részletablakok és az óra ablaka minden nyitáskor, a gyorspanel és a Beállítások minden lapváltáskor bent hagyott egy keveset, ez megszűnt. A Beállítások lapjai is egymás mellett csúsznak.
- **App mögött a Kezdőlap teljesen pihen:** az órája és a lekérdezései csak addig járnak, amíg látszik; visszatéréskor azonnal friss.
- **Visszalépéskor friss az előző lap:** ha egy aloldalon változtatsz valamit, a sor értéke az előző lapon rögtön a helyes, minden kategóriában. A görgetés és a félbehagyott szöveg megmarad.
- **Színváltás mindenhol:** az Otthon ablak még meg nem nyitott szobáiban is azonnal az új kiemelőszín áll, és automatikus témaváltáskor a nyitott *Eszközök* lap csillagai is átszíneződnek.
- **Első indításkor a jelszó rögtön írható:** jelszavas WiFi kiválasztásakor a mezőben ott a kurzor, és feljön a billentyűzet.
- **Hangosabb bemondás, jobb háttérzene:** a bemondás automatikusan a zene hangosságára erősödik (kb. −12 LUFS, csúcskorlátozóval, érezhető késés és felirat-csúszás nélkül), a próbahang ugyanazon az úton szól. „Lehalkul” módban a csúszka 20–80% között jár (alap: 50%; a régi 10%-os alap 50%-ra áll, a 20% alatti saját érték 20% lesz); „Szünetel” módban a nem megállítható lejátszó teljesen elhalkul, akkor is, ha mellette másik lejátszó megállítható.
- **Új gyorspanel, tisztább Kezdőlap-tető:** a Gyorsbeállítások tetején szól a zene (ha aktív), alatta a 6 csempe, majd a hangerő és a fényerő (nem állítható kijelzőnél „Megjelenés” sor) kerek mellékgombokkal (némítás, sötét mód) és a panelen belül csúszó **Hang** és **Megjelenés** lapokkal; a százalék csak állítás közben látszik. Alul a kikapcsolás (fölötte kis menüvel, közös logikával), a dátum és a Beállítások gomb (frissítés pöttyel). A Kezdőlap tetejéről eltűnt a Beállítások és a Kikapcsolás gomb; a CPU-grafikon a jobb szélre került.
- **WiFi és Bluetooth a gyorspanelen:** a két csempe lapot nyit. Ott látod a hálózatokat és az eszközöket, egy koppintással csatlakozol, és a fejlécben kapcsolod ki vagy be. Új hálózatnál a jelszót is itt írod be: a panel a billentyűzet fölé csúszik. A listák megnyitáskor azonnal ott vannak, és frissüléskor nem ugrálnak a sorok.
- **A Bluetooth lapja nem kapcsolja be a kikapcsolt Bluetoothot**, a Beállításokban sem. A Beállítások WiFi és Bluetooth lapjának tetejére is került kapcsoló. Ha épp Bluetooth-hangszórón szól valami, csak a „Keresés” gombra keres, hogy a hang ne akadozzon.
- **A bemondás az mpv lejátszó mellett is hallható:** eddig átvette a lehalkított zene hangerejét, „Szünetel” módban teljesen néma maradt.
- **Időzítő bármelyik appból:** a Gyorsbeállítások új csempéje két tekerhető dobot nyit, perccel és másodperccel. Az ujjaddal pörgeted, a lendületével megy tovább, és minden értéknél halkan kattan (a Billentyűhang kapcsolója és hangereje szerint). Gyorsgombok 3 és 30 perc között; a legutóbb indított idő legközelebb is ott áll. Futás közben a csempén is látszik a hátralévő idő, a lapon +1 perc, +5 perc és Leállítás. A némítás a hangerő melletti kerek gombon maradt.
- **A billentyűzet gombja mindig az egész panelt zárja**, a Vissza mozdulat viszont egy lapot lép vissza. A panel fogaskereke a Beállításokat nyitja.
- **A billentyűhang nem némul el egy bemondás után:** a közben lehalkított hangerő eddig megragadhatott.
- **Nem vész el a billentyűzet jelzése**, ha a felület egyszerre kettőt küld (például panel nyitása közben színt váltasz).
- **Beszédes felső sáv:** a WiFi neve, a csatlakozott Bluetooth-eszköz és a hangerő százaléka egy-egy kapszulában látszik, a színes kör mutatja, hogy él. Kikapcsolva vagy eszköz nélkül halvány kerek gomb marad; ha megszakadt a kapcsolat, sárga kör és „Nincs kapcsolat” jelzi. Változáskor a kapszula simán kinyílik, összehúzódik vagy nevet vált. Szűk helyen a nevek rövidülnek, semmi nem ér össze.
- **Nyugodt „Alacsony táp” jelzés:** két egymás utáni alacsony mérés után jelenik meg, és kb. egy perc rendes feszültség után tűnik el. Ha a gép maga jelez, azonnal látszik.
- **Processzor grafikonja:** *Beállítások › Kezdőlap › Felső sáv*. Bekapcsolva az elmúlt 30 másodperc terhelése látszik a Beállítások gombja mellett. Alapból ki van kapcsolva, és olyankor semmit nem fogyaszt.
- **Halkabban indul a kézi ventilátor:** kézire kapcsoláskor a mostani fordulathoz legközelebbi fokozatról indul, nem ugrik fel.
- **Kézi ventilátor-szabályozás a Pi 5 kernelével is:** a kézi mód külön kernel-szabályozó nélkül is működik, visszaváltáskor, leálláskor és összeomláskor a hőfokhoz illő fokozatra áll vissza, a csúszka pedig automatikus módban a valódi százalékot mutatja halványan.

### Home Assistant
- **Csoportok és lámpák színválasztója:** csoportnál a színek csak akkor jelennek meg, ha minden ismert végső lámpatag tud színt (átmenetileg elérhetetlen tag nem kapcsolgatja). Ha egy lámpa színt jelent, a részletablakban helyi „Színválasztó” kapcsolóval kikapcsolható (a csoport döntése ezt is figyelembe veszi). A fehér árnyalatok sora a két végén „Meleg” és „Hideg” feliratot kapott.
- **Valódi piros a lámpáknál:** a lámpának küldött tiszta, telített színek (piros 0°, narancs 28°, zöld 120°, kék 230°, lila 275°, rózsaszín 325°) és a képernyőn látszó visszafogott pöttyök különváltak; a piros pötty, a piros csempe és a csúszka is valódi piros lett, olvasható fehér felirattal. A kiválasztott pötty 0°/360° körül és kissé eltérő visszajelzett értéknél is pontosan egyet jelöl. A piros–narancs és piros–rózsaszín átmenet ugrásmentes, minden köztes színen legalább 4,5:1 feliratkontraszttal.
- **A csempe annyira világít, amennyire a lámpa:** a bekapcsolt eszköz csempéje meleg színű. Gyenge lámpánál mélyebb, erősnél világosabb a színe, és húzás közben folyamatosan követi.
- **A csempék a valódi színüket mutatják:** a bekapcsolt lámpa olyan színű, amilyen fénnyel ég, a meleg narancstól a hideg kékesig, a színes fény pedig a saját színében. Ha a Home Assistant napközben állítja a fényt, a csempe magától, simán követi. A csoport az égő lámpái közös színét kapja.
- **A klíma és a fűtés az üzemmódja színét kapja:** hűtés kék, fűtés narancs, szárítás türkiz, szellőzés szürke. Automatánál azt mutatja, amit épp csinál; ha csak vár, halványabb, és a felirat végén ott áll, hogy „vár”.
- **Minden más bekapcsolt eszköz a kiemelőszínnel telik meg**, mint a kiválasztott szoba. A részletablak és a csúszka ugyanazt a színt használja, mint a csempe.
- **Új forma az Otthon ablaknak:** egy anyagból van, kerekebb, vékony, nagy számokkal. A részletablak a csempéből nő ki, és oda húzódik vissza.
- **Kedvencek teljes névvel:** fent az eszköz neve, alatta a szoba és az állapot, így a név nem vágódik le.
- **Hőmérséklet esti színekkel:** sötétben mélyebbek a sávok, a szobák száma nagyobb.
- **Nincs téves hibaüzenet kapcsolatváltás után:** a már lecserélt kapcsolat sikertelen műveletét nem írja ki.
- **Egyféle kinti hőfok:** az Otthon ablak ugyanazt írja ki, mint az óra.
- **6, 12 vagy 24 óra a Hőmérséklet-oldalon:** a fejlécben választható, és a koppintás rögtön le is játssza az elejétől mostanáig. A rövidebb időszakhoz a fokskála is igazodik, így a kisebb változás is jól látszik. Egy szoba napi ablakában is megvan a 6 óra.

### Bemondások
- **A `/status` válasz nem árulja el, ki küldte az utolsó bemondást**; a cím csak a *Beállítások › Szolgáltatások › Bemondások* lapon látszik, a fájlját más felhasználó nem olvashatja.

### Android
- **Óvatosabb hálózat-helyreállítás:** üres vagy egyszeri sikertelen hálózat-lekérdezésre az Android nem indul újra; csak több egymást követő azonos hiba után, és akkor sem, ha app van elöl vagy médialejátszás folyik (vagy a lejátszás állapota bizonytalan), egyetlen közös jelző alapján munkamenetenként legfeljebb egyszer, kézi leállítás–indítás után új eséllyel. Váratlanul bezáródó Android-appnál az ok bekerül az eseménynaplóba.

## v0.6.3 – tervezett

### Home Assistant
- **Otthon gomb az alsó sávon:** a Home Assistant ikonja mellett mindig látszik, ami a legfontosabb: víz-, füst- vagy gázriasztás, nyitott ajtó vagy ablak, vagy hogy hány lámpa ég. Mindhárom sávelrendezésben ott van, a többi gomb nem mozdul el miatta. Csak akkor jelenik meg, ha van beállított kulcs.
- **Otthon ablak:** a gombból nő ki, bármelyik app fölött. Balra a Kedvencek és a szobák hőfokkal és az égő lámpák számával, jobbra az eszközök nagy csempéken. Egy koppintás kapcsol, a redőny mozgás közben megáll, a zár és a kapu megerősítést kér. A „Lámpák lekapcsolása” csak akkor látszik, ha ég lámpa, és a ház összes látható lámpáját lekapcsolja.
- **Jól látszik, ami be van kapcsolva:** világos témában az aktív csempe, a kiválasztott szoba, a részletablak kiválasztott gombja és a „Kész” gomb a Beállításokban választott kiemelőszínt kapja, és a színváltást azonnal követi.
- **Részletablak minden eszközhöz:** hosszú nyomásra vagy a csempe jelére nő ki. Fényerő és redőny nagy csúszkával, fényszín, célhőmérséklet és üzemmód, porszívó, párásító, ventilátor, fogyasztás, érzékelők értéke és eleme. Mindig csak az látszik benne, amit az eszköz tud. Az érzékelő és a fűtés sima koppintásra is ezt nyitja.
- **Hőmérséklet-oldal:** az Otthon ablakban a Kedvencek alatt. Egy óriás hőmérőn minden szoba a saját hőfokának magasságában áll, a színsávok fokonként követik egymást. Lent az elmúlt nap idősávja: húzva megnézheted, mikor mennyi volt, a lejátszás gomb pedig végigpörgeti az egész napot. A fejlécben a kinti hőfok áll.
- **Egy szoba napja:** a szobára vagy a hőmérő csempéjére koppintva kinyílik az elmúlt nap görbéje, a legmelegebb és a leghidegebb pillanattal. Ujjal végighúzva az akkori értéket mutatja, és páratartalomra, illetve 12 órára is átváltható.
- **Te döntöd el, melyik hőmérő látszik:** *Szolgáltatások › Home Assistant › Hőmérséklet*. Alapból szobánként egy, a gépek saját hőmérője kimarad. Itt adható meg a kinti hőmérő is.
- **Az adat a Home Assistanté:** az elmúlt nap onnan jön, csak akkor, amikor az oldal nyitva van; a Pi nem gyűjt semmit. Ha ott nincs előzmény, az oldal a mostani hőfokokkal működik.
- **A részletablak a csempe mostani színére csukódik be**, akkor is, ha közben kapcsoltad az eszközt.
- **Home Assistant csoportok:** a lámpák, kapcsolók, redőnyök és ventilátorok csoportja magától megjelenik, ha legalább két tagja van, és van szobája. A csempéje kiírja, ha csak a tagok egy része megy („1 / 3 ég”), egy koppintás az egészet kapcsolja, a részletablakában pedig minden tagnak saját kapcsolója van. A Kedvencekben a csoport áll a tagjai helyett, és az égő lámpák számában semmi nem számít kétszer.
- **Kiszámítható sorrend:** a Kedvencek szobánként, azon belül fajtánként állnak: csoportok, lámpák, konnektorok és kapcsolók, a többi eszköz, végül az érzékelők. A sorrend magától nem változik, és az elérhetetlen eszköz is a helyén marad.
- **A kijelző szobája:** a *Szolgáltatások › Home Assistant* lapon megadható, melyik szobában van a kijelző. Annak az eszközei kerülnek előre a Kedvencekben.
- **Rendezés:** az Otthon ablak felső sorában lévő gombbal a csempék ujjal a helyükre húzhatók, a Kedvencekben és a szobákban is. Az „Alaphelyzet” visszaadja az eredeti sorrendet.
- **Megerősítés kapcsolás előtt:** bármelyik eszköznél bekapcsolható. Ilyenkor a csempe rákérdez, és a közös lámpalekapcsolás kihagyja.
- **Egész szoba kizárása:** az *Eszközök* lapon a szoba címsorában lévő kapcsolóval. A kizárt szoba eltűnik és nem számít bele semmibe, de a csillagozott eszközei a Kedvencekben maradnak, és a víz-, füst- és gázriasztás onnan is jelez.
- **Egyetlen közös cím:** a kapcsolat, az Otthon csempe és a hely lekérdezése ugyanazt a címet használja, a *Szolgáltatások › Home Assistant* lapon adható meg. A meglévő beállítás magától átkerül.
- **Közvetlen kapcsolat a lakás eszközeivel:** *Szolgáltatások › Home Assistant*. Add meg a címet, és illeszd be a Home Assistantban létrehozott kulcsot. Utána minden magától betöltődik, és ha ott új eszköz jön, átnevezel vagy törölsz egyet, az itt is azonnal látszik.
- **Értelmesen szűrt lista:** egy eszköz egy sor, szobánként. A lámpák, konnektorok, fűtés, redőnyök, hőmérők, ajtók, ablakok és a víz-, füst- és gázérzékelők látszanak; a beállítások, frissítések és automatizmusok nem.
- **Kedvencek és elrejtés:** az *Eszközök* lapon csillagozhatsz, és eldöntheted, mi látsszon. A Kedvencekbe magától nem kerül elérhetetlen eszköz és más gép (például nyomtató) lámpája; a név mellett ott a szoba is, hacsak nem ismételné a nevet. Az alapból rejtett, de kapcsolható eszközök a lista végén vannak.
- **A kulcs csak ezen a gépen marad:** külön, védett fájlban van, a képernyőn és a naplókban nem jelenik meg, beillesztés után a vágólapról is lekerül.

### Beállítások
- **A csempék ↑ ↓ gombja újra mozgat:** a *Beállítások › Kezdőlap* lapon koppintásra eddig a szerkesztő nyílt meg helyette.

### Alsó sáv
- **Nem marad kiemelve gomb:** koppintás után a kiemelés magától elmúlik, a felugró ablakok bezárása után is.

### Bemondások
- **A bemondás feliratként a képernyőn:** ha a küldő a szöveget is mellékeli, az app elsötétül, és a szöveg nagy betűkkel, mondatonként jelenik meg. A már kimondott szavak fehérek, a hátralévők halványak, így a felirat a hanggal együtt halad. Minden app, teljes képernyős videó és a képkeret fölött is látszik, az alsó sáv közben használható.
- **A végén egyben is elolvasható:** a hang után a teljes szöveg 5 mp-ig kint marad (ha túl hosszú, az utolsó mondat). Koppintásra bárhol azonnal eltűnik, a hang tovább szól. Ha a hang nem játszható le, a szöveg akkor is megjelenik.
- **A kritikus üzenet piros, és addig marad, amíg rá nem koppintasz.** Ha közben másik bemondás jön, a végén visszatér.
- **Kikapcsolható:** *Szolgáltatások › Bemondások › Szöveg a képernyőn*.
- **Bemondás után minden hang visszaáll:** az Android hangja eddig halk maradhatott, ha a bemondás alatt megállt vagy új videó indult benne, és ez újraindítás után sem múlt el. Most minden app az eredeti hangerejét kapja vissza, akkor is, ha a bemondás félbeszakad. A már halkan ragadt Android magától helyreáll. Kikapcsolt bemondásnál is működik, és ha bemondás közben kapcsolod ki, akkor is minden visszaáll.
- **A bemondás közben induló hang is lehalkul**, és a végén visszaáll.

### Navigáció
- **A Lerakás gomb is élő képpel megy:** az app képe összehúzódik, és a saját csempéjébe repül, mögötte a Kezdőlap, ugyanúgy, mint a Kezdőlap gombnál. A csempéjére koppintva onnan nő ki, indítókép nélkül. Az X változatlan: ami a csempébe repül, az fut tovább, ami helyben tűnik el, az bezárult.

### Android
- **Alvó Androidnál is bezáródik az app:** eddig az X, az Appváltó és a „Mind bezárása” ilyenkor nem zárt be semmit. Most az app azonnal eltűnik, az Android a háttérben felébred, bezárja, és a beállított idő után magától visszaalszik. Ha közben újra megnyitod, nyitva marad.
- **Az Android rendszerfelülete nem omlik össze magától:** sok frissítés után az Android felső sávja egy pillanatra eltűnt és újraindult. Az ok megszűnt.

### Frissítés
- **Nem vágja félbe a bemondást:** ha frissítéskor épp bemondás szól, a hangszóró megvárja a végét (legfeljebb 1 percig), és utána vált az új változatra.
- **A félbemaradt frissítés is befejeződik:** ha az újratöltés közben megszakad, a következő induláskor magától pótolja.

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
