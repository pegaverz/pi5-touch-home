# Ikonok

A mappában lévő SVG ikonokat ehhez a projekthez rajzoltuk (24×24-es rács, 2 egységnyi vonal,
lekerekített végek, egy szín: `currentColor`). Külső ikonkészletből nem vettünk át semmit
(kivéve az alább jelölt Home Assistant emblémát). A `room_*.svg` szobaikonok szintén saját
készítésű, egységes vonalas ikonok.

Licencük megegyezik a tárolóéval: MIT, lásd a gyökérben lévő `LICENSE` fájlt.

A színt a felület tölti be futás közben (`ds.icon()`: a `currentColor` helyére a téma és a
kiemelőszín szerinti szín kerül, a képpontméret pedig pontosan a megjelenítendő méret, így
720p-n és FullHD-n is éles).

Kivétel: a `nav_ha.svg` a Home Assistant jelképe, a Material Design Icons készletből (Pictogrammers,
Apache 2.0 licenc). A Home Assistant név és jelkép az Open Home Foundation védjegye.
