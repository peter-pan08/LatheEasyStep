# Versionshinweise

## 0.9.1 — 2026-10-18

**Wichtig - Fasenmass:** Das Kantenmass einer Konturfase ist jetzt die Schenkellaenge im echten Werkstueckmass,
auf beiden Seiten gleich: Fase 1 an einer rechtwinkligen Kante = 1 mm radial und 1 mm axial (1 x 45 Grad, im
Durchmesser X 2 mm). Bisher ergab Fase 1 an der Stirn nur 0,5 mm radial. Bestehende Projekte behalten ihre Fasen
unveraendert: sie erscheinen als "Fase (Mass vor 0.9.1)". Wer eine solche Fase auf das neue Mass umstellen will,
waehlt in der Zeile "Fase" und prueft das Mass. Planen-Fasen waren schon richtig und bleiben gleich. Passt eine
neue Fase an einer Kehle nicht, wird mit Meldung abgelehnt statt sie zu verkleinern.

- Schruppen mit G71/G72 zuverlaessiger: sehr kleine Absaetze in der Kontur fuehren nicht mehr zum Abbruch des
  LinuxCNC-Zyklus; Planen mit G72 beruecksichtigt hintere Schneidkanten.
- Schneidenradiuskorrektur (G41.1/G42.1) beim Innen- und Aussenschlichten abgesichert: die erzeugte Bahn wird
  vollstaendig nachgerechnet, auch An- und Abfahrt. Kehlradien kleiner als der Schneidenradius werden mit
  Hinweis als erreichbarer Radius gefertigt; nicht korrigierbare Details sperren die Erzeugung mit Meldung.
- Kantenradien werden an jeder Ecke richtig erzeugt, auch an Fasen und Kegeln (dort fehlten sie bisher). Sehr
  kleine Radien und kurze Segmente erzeugen keine ungueltigen Kreisboegen mehr. Passt ein Radius nicht, gibt es
  an Werkstueckkanten einen Hinweis im G-Code, an Kehlen eine Meldung.
- Unbekannte Werkzeuggeometrie (fehlende Werkzeugwinkel in der Werkzeugtabelle): LES fragt bei betroffenen
  Bearbeitungen nach einer Freigabe, statt Bereiche stillschweigend stehen zu lassen.

- Werkzeugpiktogramme zeigen Schneidkanten, Lage und Radius aus der
  Werkzeugtabelle; Auswahlwechsel und erneutes Laden aktualisieren die Bilder.
  Bei vollstaendiger ISO-Plattenbezeichnung werden Form, Groesse und Eckenradius
  gezeichnet; Widersprueche zur Werkzeugtabelle werden nur angezeigt.

- Konturbearbeitung mit Raster und Fang verbessert; Bearbeitungsschritte und
  ungespeicherte Aenderungen werden zuverlaessiger verwaltet.
- Innen- und Aussenbearbeitung beruecksichtigt den bereits abgetragenen
  Materialzustand genauer; Schruppzyklen und kurze Freifahrwege wurden korrigiert.
- Anfahrt und Rueckzug von Innenwerkzeugen mit rueckwaertig ueberstehenden
  Schneidkanten verbessert. Begrenzte Freiraumnachweise werden als Warnungen
  mit ihrer gueltigen Kantenlaenge ausgegeben.
- Werkzeugwinkel, Innengewinde, Bohrerspitzen und Sicherheitsabstaende werden
  bei der Erzeugung konsistenter beruecksichtigt.
- G-Code-Warnungen werden in interpretertauglichen Kommentarzeilen ausgegeben.

## 0.9.0 — 2026-09-21

- Verwaltung ungespeicherter Programm-/Schrittaenderungen und der zugehoerigen
  Zustandsanzeigen verbessert.
- Laden, Speichern und Bearbeiten von Konturen und Schritten stabilisiert.
- Werkzeugdaten, Vorschau und Eingabepruefungen verbessert.

## 0.8.0 — 2026-09-16

- Innenbearbeitung von Stufen, Kegeln und Radien sowie lokale Freistiche erweitert.
- Werkzeugdarstellung, Seiten- und Schnittansicht verbessert.
- Werkzeugbreite, Schneidenradius und Futter-Sperrzonen genauer beruecksichtigt.
- G-Code-Erzeugung, Eingabevalidierung und sprachabhaengige Anzeige verbessert.

## 0.7.0 — 2026-07-08

- Vorschau-, Kontur- und G-Code-Bausteine neu organisiert; bestehende
  Bedienablaeufe und Speicherformate beibehalten.

Aeltere Tags und veroeffentlichte Quellstaende bleiben unveraendert.
