# Ikonok

A mappában lévő SVG ikonokat ehhez a projekthez rajzoltuk (24×24-es rács, 2 egységnyi vonal,
lekerekített végek, egy szín: `currentColor`). Külső ikonkészletből nem vettünk át semmit.

Licencük megegyezik a tárolóéval: MIT, lásd a gyökérben lévő `LICENSE` fájlt.

A színt a felület tölti be futás közben (`ds.icon()`: a `currentColor` helyére a téma és a
kiemelőszín szerinti szín kerül, a képpontméret pedig pontosan a megjelenítendő méret, így
720p-n és FullHD-n is éles).
