# Versionshinweise

## 0.9.2 — 2026-12-09

Zwischenversion. Wichtigste Neuerungen: ein **Maschinenprofil** mit maschinenabhängigen NC-Prüfungen und
Korrekturvorschlägen, ein neuer **DIN-76-1-Freistich** (Reiter "Freistich") sowie eine deutlich erweiterte
Werkzeug- und Gewindeprüfung. **Wichtig beim Update:** Projekte werden mit 0.9.2 im neuen Projektformat 7
gespeichert und lassen sich danach nicht mehr mit 0.9.1 oder älter öffnen. Siehe "Kompatibilität".

### Neue Funktionen

- **Maschinenprofil (Zielmaschine):** Im Reiter "Programm" zeigt die Zeile "Zielmaschine" das Profil der Maschine, für
  die programmiert wird; die Schaltfläche "Maschinenprofil..." öffnet die Verwaltung. LES liest Achsen,
  Verfahrbereiche, Geschwindigkeiten, Beschleunigungen und Spindelgrenzen aus der LinuxCNC-Konfiguration
  (nur lesend). Je Parameter zeigt die Tabelle Maschinenwert, eigenen Wert, wirksamen Wert und Status; unbekannte
  Werte erscheinen als `?`, nie als 0. Eigene Arbeitsgrenzen dürfen enger als die Maschinengrenzen sein; ein Wert
  über der Maschinengrenze wird markiert und hebt die Maschinengrenze nicht auf. Profile lassen sich neu ermitteln,
  importieren und exportieren (JSON) und liegen unter `~/.config/LatheEasyStep/machines/`.
- **Eingebettet und standalone:** Eingebettet in QtDragon-Lathe gilt immer die aktive LinuxCNC-Konfiguration.
  Standalone wählen Sie die Zielmaschine ausdrücklich über den Konfigurationsordner; nichts wird automatisch
  gesucht. Das Profil-Fenster öffnet sich selbst beim ersten Start, bei einer neuen oder geänderten
  Maschinenkonfiguration und bei neuen Pflichtparametern, nicht bei unverändertem Profil und nicht während eine
  Bearbeitung läuft.
- **Projektzuordnung:** Ein Projekt (`.lse`) merkt sich das Maschinenprofil als Verweis (keine Maschinenwerte). Die
  Statuszeile zeigt, ob das Projekt zur aktiven Maschine passt; "Projekt dieser Maschine zuordnen" ordnet bewusst zu.
  Die Zuordnung allein ist kein Nachweis, dass ein Programm für die Maschine geprüft wurde.
- **Maschinenabhängige NC-Prüfungen:** Beim Erzeugen prüft LES das Programm gegen die wirksamen Grenzen:
  Spindeldrehzahl (G97; bei G96 das Maximum D und je Durchmesser die Mindestdrehzahl; ein D über der Maschinengrenze ist bei G96 nur ein Hinweis, weil LinuxCNC selbst begrenzt), Z-Geschwindigkeit beim Gewindeschneiden (G76),
  Verfahrbereiche (Maschinenposition inklusive Werkstücknullpunkt (G54) und Werkzeugoffset; Bogen mit ihren Extrempunkten;
  Zyklen mit ihren inneren Bewegungen), Vorschubgrenzen und die C-Achse, sofern ein Programm sie verwendet. Eine
  nachgewiesene Überschreitung verhindert die Erzeugung mit einer Meldung (Schritt, Wert, Grenze, Herkunft).
  Gelesene Grenzen sind konfigurierte Steuerungsgrenzen aus der INI, kein Nachweis der mechanischen Leistung.
- **Korrekturvorschläge:** Bei zu hoher Drehzahl, zu hohem G96-Maximum oder zu hohem Vorschub schlägt LES einen
  zulässigen Wert vor (Feld, alter und neuer Wert, Einheit, Grenze). Er wird nur nach Ihrer Zustimmung übernommen
  und bei einem Fehler zurückgenommen. Gerundet wird immer in die zulässige Richtung auf die im NC-Code
  darstellbaren Stellen; gibt es keinen darstellbaren zulässigen Wert, wird kein Vorschlag gemacht.
  Werkzeugdaten werden nie verändert.
- **NC-Entwurf:** Lässt sich etwas nicht prüfen (kein Profil, unbekannte Grenzen, unbekannter Werkstücknullpunkt oder
  Werkzeugoffset, nicht bestimmbare Bewegungen), erscheint ein Dialog; nur nach "Als Entwurf erzeugen" entsteht das
  Programm. Der NC-Kopf nennt Prüfstatus, Maschine und offene Prüfungen. Ein Entwurf wird nicht an LinuxCNC
  übergeben. Ein mit einem Simulationsprofil geprüftes Programm gilt nicht als für eine reale Maschine geprüft.
- **Reiter "Freistich" und DIN-76-1-Freistich:** Der Gewindefreistich folgt jetzt DIN 76-1 (Formen A bis D, Normal oder
  Kurz). LES berechnet die Maße aus Gewindedurchmesser und Steigung, prüft den Bauraum gegen die Werkstückkontur und
  bietet bei Platzmangel nachgeprüfte Vorschläge an. Der Freistich ist als Gewindeoption, als Konturmerkmal und als
  eigener Schritt (Reiter "Freistich") verfügbar; Vorschau, Schruppen, Schlichten und Unterprogramm verwenden
  dieselbe Kontur.
- **Gewindeprüfung (G76):** LES rechnet alle G76-Durchgänge wie der LinuxCNC-Interpreter nach und prüft Zustellung,
  Rückfahrt und Anfahrt mit der aus der Werkzeugtabelle nachweisbaren Schneide gegen das noch stehende Material.
  Liegt der Start zu nah am Material, wird gesperrt und ein längerer, nachgeprüfter Anlaufweg vorgeschlagen.
  Das Gewindeende an einer Schulter wird geprüft. Der Gewindefreistich muss von einem Abspan-Schritt tatsächlich
  gedreht werden.
- **Werkzeugwarnungen mit einer gemeinsamen Bestätigung (erweitert):** Passt ein Werkzeug offensichtlich nicht zur Bearbeitung oder reichen
  die Werkzeugdaten nicht für eine Prüfung, erscheint beim Erzeugen ein Dialog mit allen Befunden. "Abbrechen"
  (Vorgabe) erzeugt nichts; "Trotzdem erzeugen" erzeugt mit unveränderten Werkzeugdaten und vermerkt die Warnungen
  im Programmkopf. Berechnete Korrekturwerte (Anlaufweg, Werkzeugbreite, Bohrdurchmesser) können im Dialog
  geprüft und übernommen werden.

### Verbesserungen

- Bedienung auf kleiner Fläche (eingebettetes Panel in QtDragon-Lathe, etwa 640 x 350 Pixel): der Arbeitsbereich
  scrollt senkrecht, der Parameterbereich behält eine Mindesthöhe, Statuszeilen brechen um und zeigen den vollen
  Text als Tooltip, die Buttonspalten passen sich der gewählten Sprache an.
- Wichtige Dialoge und Statusmeldungen zur Maschinenprüfung sind auf Deutsch, Englisch und Spanisch verfügbar.
- Fachbegriffe in der deutschen, englischen und spanischen Oberfläche überarbeitet und vereinheitlicht (u. a.
  Freistich = relief groove / ranura de alivio, Hinterschnitt = undercut / socavado, Abstechen = parting-off /
  tronzado, Gewindebohren = tapping / roscado con macho); die deutschen Texte verwenden durchgehend Umlaute.
  Die Tooltips des Reiters "Keilnut" versprechen kein Stoßen oder Räumen mehr, die Step-Liste kennzeichnet einen
  Keilnut-Schritt als "noch ohne G-Code".

### Fehlerkorrekturen

- G71/G72: direkt aufeinanderfolgende Strecken auf einer Geraden werden im Konturunterprogramm zusammengefasst;
  vorher konnte LinuxCNC an einem geteilten Zylinder (z. B. am Anfang eines Freistichs) mit "Cannot intersect
  parallel lines" abbrechen. Die Kontur selbst ändert sich dadurch nicht.

### Kompatibilität

- **Projektformat 7:** Mit 0.9.2 gespeicherte Projekte (`.lse`) tragen Format 7 und lassen sich nicht mehr mit 0.9.1
  oder älter öffnen. Ältere Projektformate lassen sich in 0.9.2 öffnen und werden dabei schrittweise umgestellt; die Umstellung geschieht beim
  Laden im Speicher, die Datei ändert sich erst beim Speichern. Sichern Sie wichtige Projekte vorher.
- **Maschinenprofil bei bestehenden Projekten:** Ältere Projekte erhalten keine Maschinenzuordnung; es wird nie eine
  Maschine geraten. Ohne Profil und ohne bekannte Grenzen entstehen Programme nur als Entwurf (siehe oben).
- **Gewindefreistich:** Die alte Freistichgeometrie wird nicht weiterverwendet. Nur die alte Einstellung "Aus" wird
  zu "Kein Freistich". Der frühere automatische Vorschlag wird "Normal", wenn die alte Norm fehlte, Form A oder bei
  einem Innengewinde Form C war. Jede andere Einstellung (andere Norm oder unbekannter Wert) steht danach auf
  "nicht gewählt"; wählen Sie Kein, Normal oder Kurz, bis dahin wird kein NC erzeugt. Alte manuelle
  Freistich-Konturmerkmale stehen ebenfalls auf "nicht gewählt".
- **Erster Start:** Das Maschinenprofil-Fenster öffnet sich einmal von selbst. Ihre Werkzeugtabelle und LinuxCNC-
  Konfiguration werden nie verändert.
- **Erzeugter G-Code:** Durch die zusätzlichen Prüfungen kann ein Programm, das mit 0.9.1 erzeugt wurde, jetzt
  abgelehnt werden oder Warnungen zeigen. Erzeugen Sie G-Code nach dem Update neu und prüfen Sie ihn wie immer vor
  dem Maschinenbetrieb.
- **LinuxCNC:** Geprüft mit LinuxCNC 2.10.0~pre2 (Entwicklungsstand vom Dezember 2026) im Interpreter und in der
  Simulation. LinuxCNC 2.10 ist noch nicht veröffentlicht; andere Versionen wurden nicht geprüft.

### Bekannte Einschränkungen

- Es gibt keine C-Achsen-Bearbeitungsstrategie. Ein Programm mit C-Wörtern wird nur gegen die Maschinengrenzen
  geprüft; ob eine Drehachse unbegrenzt dreht, nimmt LES nur bei `ROTARY_MODULO` oder auf Ihre Angabe an. Dass eine Spindel mechanisch durchdreht, ersetzt die konfigurierten Grenzen `MIN_LIMIT`/`MAX_LIMIT` nicht; bei `WRAPPED_ROTARY` bleibt der Verfahrbereich nicht prüfbar.
- Die Maschinenprüfung ist keine vollständige Simulation aller LinuxCNC-Bewegungen und keine Kollisionsprüfung von
  Halter, Bohrstange oder Maschine. Bewegungen, die sich nicht bestimmen lassen (Parameter, relative Positionen,
  manche Zyklusrückzüge), werden benannt und machen das Programm zum Entwurf.
- Der Werkstücknullpunkt wird nur für G54 gelesen; G55-G59, `G10`, `G92`, relative Positionen und Parameter sind nicht prüfbar und ergeben einen Entwurf.
- Ob die Maschine Gewinde spindelsynchron schneiden kann, lässt sich aus der Konfiguration nicht beweisen; unbekannt
  ergibt einen Entwurf.
- Eine Benutzergrenze für den Eilgang kann LES nicht durchsetzen und sagt das.
- Auf kleiner eingebetteter Fläche erreichen Sie die Aktionsbuttons teils nur durch Scrollen.
- Der Reiter "Keilnut" ist als Eingabeoberfläche vorbereitet und erzeugt weiterhin keinen G-Code (weder Keilnutstoßen noch Keilnuträumen).
- Eine Prüfung an einer realen Maschine ist nicht erfolgt; Simulation und Interpreter bestätigen die Software, nicht
  die mechanische Leistung der Maschine.

## 0.9.1 — 2026-10-18

**Wichtig - Fasenmaß:** Das Kantenmaß einer Konturfase ist jetzt die Schenkellänge im echten Werkstückmaß,
auf beiden Seiten gleich: Fase 1 an einer rechtwinkligen Kante = 1 mm radial und 1 mm axial (1 x 45 Grad, im
Durchmesser X 2 mm). Bisher ergab Fase 1 an der Stirn nur 0,5 mm radial. Bestehende Projekte behalten ihre Fasen
unverändert: sie erscheinen als "Fase (Maß vor 0.9.1)". Wer eine solche Fase auf das neue Maß umstellen will,
wählt in der Zeile "Fase" und prüft das Maß. Planen-Fasen waren schon richtig und bleiben gleich. Passt eine
neue Fase an einer Kehle nicht, wird mit Meldung abgelehnt statt sie zu verkleinern.

- Schruppen mit G71/G72 zuverlässiger: sehr kleine Absätze in der Kontur führen nicht mehr zum Abbruch des
  LinuxCNC-Zyklus; Planen mit G72 berücksichtigt hintere Schneidkanten.
- Schneidenradiuskorrektur (G41.1/G42.1) beim Innen- und Außenschlichten abgesichert: die erzeugte Bahn wird
  vollständig nachgerechnet, auch An- und Abfahrt. Kehlradien kleiner als der Schneidenradius werden mit
  Hinweis als erreichbarer Radius gefertigt; nicht korrigierbare Details sperren die Erzeugung mit Meldung.
- Kantenradien werden an jeder Ecke richtig erzeugt, auch an Fasen und Kegeln (dort fehlten sie bisher). Sehr
  kleine Radien und kurze Segmente erzeugen keine ungültigen Kreisbögen mehr. Passt ein Radius nicht, gibt es
  an Werkstückkanten einen Hinweis im G-Code, an Kehlen eine Meldung.
- Unbekannte Werkzeuggeometrie (fehlende Werkzeugwinkel in der Werkzeugtabelle): LES fragt bei betroffenen
  Bearbeitungen nach einer Freigabe, statt Bereiche stillschweigend stehen zu lassen.

- Werkzeugpiktogramme zeigen Schneidkanten, Lage und Radius aus der
  Werkzeugtabelle; Auswahlwechsel und erneutes Laden aktualisieren die Bilder.
  Bei vollständiger ISO-Plattenbezeichnung werden Form, Größe und Eckenradius
  gezeichnet; Widersprüche zur Werkzeugtabelle werden nur angezeigt.

- Konturbearbeitung mit Raster und Fang verbessert; Bearbeitungsschritte und
  ungespeicherte Änderungen werden zuverlässiger verwaltet.
- Innen- und Außenbearbeitung berücksichtigt den bereits abgetragenen
  Materialzustand genauer; Schruppzyklen und kurze Freifahrwege wurden korrigiert.
- Anfahrt und Rückzug von Innenwerkzeugen mit rückwärtig überstehenden
  Schneidkanten verbessert. Begrenzte Freiraumnachweise werden als Warnungen
  mit ihrer gültigen Kantenlänge ausgegeben.
- Werkzeugwinkel, Innengewinde, Bohrerspitzen und Sicherheitsabstände werden
  bei der Erzeugung konsistenter berücksichtigt.
- G-Code-Warnungen werden in interpretertauglichen Kommentarzeilen ausgegeben.

## 0.9.0 — 2026-09-21

- Verwaltung ungespeicherter Programm-/Schrittänderungen und der zugehörigen
  Zustandsanzeigen verbessert.
- Laden, Speichern und Bearbeiten von Konturen und Schritten stabilisiert.
- Werkzeugdaten, Vorschau und Eingabeprüfungen verbessert.

## 0.8.0 — 2026-09-16

- Innenbearbeitung von Stufen, Kegeln und Radien sowie lokale Freistiche erweitert.
- Werkzeugdarstellung, Seiten- und Schnittansicht verbessert.
- Werkzeugbreite, Schneidenradius und Futter-Sperrzonen genauer berücksichtigt.
- G-Code-Erzeugung, Eingabevalidierung und sprachabhängige Anzeige verbessert.

## 0.7.0 — 2026-07-08

- Vorschau-, Kontur- und G-Code-Bausteine neu organisiert; bestehende
  Bedienabläufe und Speicherformate beibehalten.

Ältere Tags und veröffentlichte Quellstände bleiben unverändert.
