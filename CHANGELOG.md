# Versionshinweise

## 0.9.3

Zwischenversion (keine abschließende Abnahme für Version 1.0). Wichtigste Neuerungen: **Rohteile als Rechteck/Vierkant
und regelmäßiges Vieleck** mit Prüfung gegen den aktuellen Materialzustand, **Standalone als bevorzugte Betriebsart** mit
angepasster Fensteraufteilung und eine vollständige, zweisprachige Bildübersicht. Das Projektformat bleibt 7; Hinweise
zum Update stehen unter "Kompatibilität". English version of these notes: see "0.9.3 (English)" below.

### Neue Funktionen

- **Rohteilformen:** Neben Zylinder und Rohr lassen sich Rechteck/Vierkant (Breite, Höhe) und ein regelmäßiges Vieleck
  ("N-Eck", 3 bis 99 Kanten, z. B. Sechskant) als Rohteil wählen. Programmkopf, Erzeugung, Vorschau und Prüfungen
  berücksichtigen die Form. Für Rundmaterial ändert sich die Ausgabe dadurch nicht.
- **Längsschnitt und Stirnansicht:** Die Vorschau zeigt bei unrunden Rohteilen die Hüllkurve, die Vollmaterialgrenze und das
  Teilmaterialband sowie die Stirnansicht mit dem tatsächlichen Querschnitt.
- **Rohteil-, Wandstärken- und Materialprüfungen:** siehe "Rohteilgeometrie und Materialzustand".
- **Gewinde ohne Werkzeugtabelle:** Ein Gewinde lässt sich auch erzeugen, wenn die Werkzeugtabelle oder die
  Schneidengeometrie fehlt; LES unterscheidet "Tabelle fehlt", "Eintrag fehlt" und "Geometrie unvollständig" und fragt
  bei unvollständiger Geometrie wie bei anderen Werkzeugwarnungen nach einer Bestätigung.
- **Standalone-Anwendung:** siehe "Standalone-Oberfläche und Bedienbarkeit".
- **Bildübersicht:** `SCREENSHOTS.md` zeigt 15 Ansichten je Sprache (Deutsch und Englisch), alle direkt eingebettet und in
  Originalauflösung anklickbar; die Hauptansichten sind auch in der README eingebettet.

### Rohteilgeometrie und Materialzustand

- **Rotationsdurchmesser und Vollmaterialdurchmesser:** Bei Rechteck und Vieleck rechnet LES mit dem Hüllkreis (bis dorthin
  kann bei laufender Spindel Material stehen) und dem Inkreis (nur bis dorthin ist der Umfang vollständig vorhanden).
  Anfahrt, Rückzug, Werkzeugwechselpunkt, Planen-Start und Verfahrgrenzen verwenden die Hülle; ein Umfangsschnitt
  verkleinert sie nur in seinem Z-Bereich, unbearbeitete Abschnitte behalten sie.
- **Herstellbarkeit:** Schlichtende Mantelflächen und Außengewinde im Bereich zwischen Vollmaterial- und
  Rotationsdurchmesser werden abgelehnt. Der Hinweis auf den unterbrochenen Schnitt steht je betroffenem Schritt (nicht
  pauschal) und entfällt, wenn der Bereich nachweislich rund bearbeitet ist. Es werden keine Schnittwerte erfunden oder
  geändert.
- **Aktueller Materialzustand:** Die Prüfungen rechnen mit dem jeweils vorhandenen Material statt nur mit dem
  Ausgangsrohteil: Bohrung, Inneneinstich und Innenkontur (verbleibender Wandring, seitlicher Durchbruch), Außenbearbeitung
  nach einer Bohrung, Außeneinstich, Abstich, Außengewinde, Innengewinde und Planen. Meldungen sind gestuft (Sperre, Warnung,
  Hinweis, Information). Es gibt keine Mindestwandstärke, und Wandwerte sind rein geometrisch, keine Festigkeitsaussage.
- **Ungültige Maße:** Unvollständige oder ungültige Rohteilmaße (auch in Altprojekten) werden mit Meldung abgelehnt und nie
  als Rundmaterial behandelt.
- **Vieleck-Beschriftung:** Schlüsselweite bei gerader, Inkreisdurchmesser bei ungerader Kantenzahl.

### Maschinenprofil und Prüfungen

- **Werkstücknullpunkt:** Unter LinuxCNC 2.10 wurde G54 aus der Steuerung nie erkannt (die Drehung des Koordinatensystems
  wird dort als Matrix gemeldet); das ist behoben. Ein aktives G92 wird zum G54-Offset addiert, ein gedrehtes
  Koordinatensystem gilt als unbekannt. G55 bis G59.3 lassen sich aus der Steuerung nicht lesen.
- **Koordinatensystem im G-Code:** Die Wahl G55 bis G59.3 wird im G-Code ausgegeben; zuvor wurde stets G54 ausgegeben. Ein
  ungültiger Wert bricht die Erzeugung ab.
- **Start des Maschinenprofil-Fensters:** Mehrere QtVCP-Prozesse mit derselben INI (z. B. ein Zusatz-Bedienfeld per HAL)
  öffneten jeweils ihr eigenes Fenster und konnten zwei Profile für dieselbe Konfiguration anlegen. Eine Startsperre öffnet
  das Fenster nur in einem Prozess; die anderen laden das Profil ohne Dialog.
- **Drehzahlgrenzen:** Das wirkungslose Feld "max. Drehzahl S1" ist entfernt (siehe "Kompatibilität"). Wirksam begrenzen
  Schrittdrehzahl, G96-Maximum und Maschinenprofil; das wurde für G96 und G97 im Interpreter und in der Simulation
  nachgewiesen.
- **Gewindestart:** Die geometrischen Anlaufvorschläge des G76 sagen ausdrücklich, dass sie den Synchronisationsanlauf der
  Spindel nicht nachweisen.

### Standalone-Oberfläche und Bedienbarkeit

- **Standalone bevorzugt:** LatheEasyStep wird vorrangig als eigenständige, dialoggeführte Anwendung entwickelt; die
  Einbettung in QtDragon-Lathe bleibt unterstützt. Beide Betriebsarten teilen Code, Funktionsumfang und Projektdateien.
- **Adaptive Fensteraufteilung:** In breiten Standalone-Fenstern (ab etwa 1500 Pixel) stehen links oben Werkstück- und
  Schnittvorschau, darunter die Schrittliste, rechts das Formular des gewählten Schritts. In schmaleren Fenstern und
  eingebettet bleibt es bei Schrittliste links und Vorschau über dem Formular. Die Formularspalte braucht weniger Breite und
  scrollt nicht mehr waagerecht.
- **Fenstergröße und Trenner:** Alle Trenner sind verschiebbar; Fenstergröße, Position und Trennerstellung werden je
  Betriebsart gespeichert und bei kleinerem Bildschirm auf diesen begrenzt. Als Standalone-Fenstergrößen geprüft:
  1024 x 768, 1280 x 800, 1366 x 768, 1920 x 1080 und 2560 x 1440.
- **Mausrad:** Nicht fokussierte Zahlen- und Auswahlfelder ändern sich nicht mehr beim Scrollen; das Rad scrollt das
  Formular. Fokussierte Felder und der Zoom der Vorschau funktionieren wie zuvor.
- **Keilnut ausgeblendet:** Der Reiter "Keilnut" erzeugte nie G-Code und ist jetzt ausgeblendet (siehe "Kompatibilität").
- **Bedienhinweise:** G84, Gewindehand, Start Z und Anlaufweg sind in den Tooltips erklärt (Deutsch, Englisch, Spanisch).

### Fehlerkorrekturen

- Die Werkzeugvorschau war nach dem Laden eines Projekts, nach einem Schritt- oder Reiterwechsel leer.
- Das bloße Anklicken eines Schritts markierte das Projekt als geändert; nur echte Eingaben tun das noch.
- Die Statuszeile zeigte bei einem Sprachwechsel Texte in gemischten Sprachen; sie folgt jetzt der aktuellen Sprache.
  Fehlende Übersetzungen ergänzt; "Neues Programm" setzt eine Statusmeldung.
- Infozeilen der Stirnansicht überlagerten sich; der Rohteilhinweis veraltete; die Schnittansicht nahm die Sprache bei
  verborgenem Widget nicht an.
- Die Kantenzahl des Vielecks (3 bis 99) wurde früher still auf 20 gekappt.
- Innenfreistich: Eine gewählte Bohrung außerhalb des Gewindes meldet jetzt den tatsächlichen Grund.
- Der Tooltip "Gewindesteigung" beim Gewindebohren enthielt einen Satz doppelt.
- Bereinigung: ungenutzte Programmteile, Dateien und veraltete Bilder wurden entfernt; NC-Kommentare werden
  transliteriert statt zu `?`; kein Einfluss auf Fahrwege oder numerische NC-Werte.

### Kompatibilität und Migration

- **Projektformat 7 bleibt:** Mit 0.9.2 gespeicherte Projekte lassen sich unverändert öffnen. Projekte mit Rechteck- oder
  Vieleck-Rohteil gehören zu 0.9.3; 0.9.2 kennt diese Rohteilformen nicht. Projekte mit 0.9.2 oder 0.9.3 lassen sich
  weiterhin nicht mit 0.9.1 oder älter öffnen. Sichern Sie wichtige Projekte vorher.
- **Entfallene Bedienelemente:** "max. Drehzahl S1" (Altprojekte laden unverändert; der alte Wert bleibt unbeachtet
  erhalten) und der Reiter "Keilnut". Vorhandene Keilnut-Schritte bleiben in Projekten erhalten und lassen sich löschen;
  neue Keilnut-Schritte lassen sich nicht anlegen, und die Erzeugung eines Programms mit einem solchen Schritt bricht mit
  einer Meldung ab.
- **G-Code:** Programme, die ein anderes Koordinatensystem als G54 verwenden, enthielten bisher trotzdem G54; erzeugen Sie
  sie neu. Rundmaterial und die übrigen Bearbeitungen erzeugen durch die Rohteilerweiterung denselben G-Code; prüfen Sie
  neu erzeugte Programme trotzdem wie immer vor dem Maschinenbetrieb.
- **LinuxCNC:** Geprüft mit LinuxCNC 2.10.0~pre2 (Entwicklungsstände vom Dezember 2026, zuletzt
  `2:2.10.0~pre2+git20261228.1726.e919b4a5e6cc-1`) im Interpreter und in der Simulation. LinuxCNC 2.10 ist noch nicht
  veröffentlicht; andere Versionen wurden nicht geprüft.

### Prüfstand

- Automatisierte Tests im Stub-Modus (6307) und mit echtem Qt (474) bestanden; danach wurden nur Texte, Dokumente und
  Bilder geändert, gezielt nachgeprüft wurden die betroffenen Teile.
- Standalone-Bedienablauf durch die echte Oberfläche: 19 von 19 Prüfpunkten; Bedienung eingebettet in QtDragon-Lathe in der
  Simulation geprüft.
- Alle Referenzprogramme und 41 Matrixfälle laufen im LinuxCNC-Interpreter (`rs274`) ohne Fehler; die Referenzprogramme
  laufen in der beschleunigten Headless-Simulation ohne Fehler.
- Keine Prüfung an einer realen Maschine.

### Dokumentation

- README, Kurzablauf und Bildübersicht auf die Standalone-Ausrichtung, den aktuellen Funktionsumfang und die Bedienung
  abgestimmt; der Projektursprung als eingebettetes Panel ist beschrieben.
- 30 Bilder (15 Ansichten je Sprache, Deutsch und Englisch), unverändert aufgenommen in einer isolierten Simulation;
  Bilddateien ohne Metadaten.
- Abgrenzung: Die Vorschau ist keine vollständige G-Code-Simulation.

### Bekannte Einschränkungen

- Es gibt keine vollständige G-Code-Simulation; im Standalone-Betrieb gibt es keine integrierte Darstellung des erzeugten
  G-Codes (eingebettet zeigt die Hauptansicht von QtDragon-Lathe den Werkzeugweg). Eine integrierte Darstellung und
  Simulation ist ein langfristiges Ziel und nicht Teil von 0.9.3.
- Es gibt keine vollständige Kollisionsprüfung von Werkzeughalter, Spannmitteln, Bohrstange und Maschine.
- Die Material- und Werkzeuggeometriemodelle sind begrenzt (zentrisches Rohteil mit konstantem Querschnitt, keine C-Achsen-
  Ausrichtung, Werkzeug nur nach den Daten der Werkzeugtabelle); die Prüfungen sind nur so aussagekräftig wie diese Modelle.
- Bewegungen in parametrierten Unterprogrammen (etwa den Einstichzyklen) und innerhalb mancher Zyklen lassen sich nicht in
  jedem Fall vor der Ausführung auflösen. Solche Programme und Programme mit fehlenden oder nicht zuverlässig ermittelbaren
  Maschineninformationen (z. B. Nullpunkt G54 im Standalone-Betrieb, Spindelfähigkeiten, Werkzeugkorrekturen) entstehen nur
  als markierter NC-Entwurf und werden nicht an LinuxCNC übergeben. Das ist eine Prüfgrenze, kein Generatorfehler.
- G84 läuft ohne Spindelsynchronisation (kein starres Gewindebohren) und braucht ein Gewindebohrer-Futter mit Längenausgleich.
- Die Keilnut-Bearbeitung ist nicht verfügbar; eine C-Achsen-Bearbeitung gibt es nicht.
- Vor dem Einsatz an einer realen Maschine ist eine anwender- und maschinenspezifische Prüfung (Simulation, Trockenlauf)
  erforderlich. Simulation und Interpreter bestätigen die Software, nicht die mechanische Leistung der Maschine.
- Die übrigen Einschränkungen von 0.9.2 gelten weiter.

## 0.9.3 (English)

Interim version (not the final acceptance for version 1.0). Main changes: **rectangular/square and regular polygon stock**
with checks against the current material state, **standalone as the preferred mode** with an adaptive window layout, and a
complete bilingual image gallery. The project format stays 7; see "Compatibility and migration" for update notes.

### New functions

- **Stock shapes:** besides cylinder and tube, rectangle/square (width, height) and a regular polygon ("N-gon", 3 to 99
  edges, for example hexagon) can be selected as stock. Program header, generation, preview and checks take the shape
  into account. The output for round stock does not change.
- **Longitudinal section and front view:** for non-round stock the preview shows the envelope, the full-material limit and
  the partial-material band, and the front view with the real cross section.
- **Stock, wall thickness and material checks:** see "Stock geometry and material state".
- **Threads without a tool table:** a thread can also be generated when the tool table or the insert geometry is missing;
  LES distinguishes "table missing", "entry missing" and "geometry incomplete" and asks for confirmation if the geometry is
  incomplete, as with other tool warnings.
- **Standalone application:** see "Standalone interface and usability".
- **Image gallery:** `SCREENSHOTS.md` shows 15 views per language (German and English), all embedded directly and
  clickable in original resolution; the main views are also embedded in the README.

### Stock geometry and material state

- **Rotation diameter and full-material diameter:** for rectangle and polygon, LES works with the enveloping circle (material
  can be present up to there while the spindle turns) and the inscribed circle (the circumference is complete only up to
  there). Approach, retract, tool change point, facing start and travel limits use the envelope; a circumferential cut
  reduces it only within its Z range, unmachined sections keep it.
- **Manufacturability:** finishing cylindrical faces and external threads in the range between the full-material and
  rotation diameter are rejected. The interrupted-cut note appears per affected step (not globally) and disappears once the
  range is proven to be machined round. No cutting values are invented or changed.
- **Current material state:** the checks work with the material that is actually present instead of only the initial stock:
  drilling, internal grooving and internal contours (remaining wall ring, side breakthrough), external machining after a
  bore, external grooving, parting-off, external and internal threads, and facing. Messages are graded (block, warning, hint,
  information). There is no minimum wall thickness, and wall values are purely geometric, not a strength statement.
- **Invalid dimensions:** incomplete or invalid stock dimensions (also in old projects) are rejected with a message and
  never treated as round stock.
- **Polygon labelling:** across flats for an even, inscribed-circle diameter for an odd number of edges.

### Machine profile and checks

- **Work offset:** under LinuxCNC 2.10 the G54 offset was never recognised from the control (the rotation of the coordinate
  system is reported as a matrix there); this is fixed. An active G92 is added to the G54 offset, a rotated coordinate
  system counts as unknown. G55 to G59.3 cannot be read from the control.
- **Coordinate system in the G-code:** the choice G55 to G59.3 is output in the G-code; before, G54 was always output. An
  invalid value aborts the generation.
- **Start of the machine profile window:** several QtVCP processes with the same INI (for example an additional panel
  started from HAL) each opened their own window and could create two profiles for the same configuration. A startup lock
  opens the window in only one process; the others load the profile without a dialog.
- **Speed limits:** the ineffective field "max. speed S1" has been removed (see "Compatibility and migration"). Step speed,
  G96 maximum and machine profile limit the speed effectively; this was verified for G96 and G97 in the interpreter and in
  the simulation.
- **Thread start:** the geometric run-up suggestions of G76 state explicitly that they do not prove the spindle
  synchronisation run-up.

### Standalone interface and usability

- **Standalone preferred:** LatheEasyStep is developed primarily as a standalone, dialog-driven application; embedding in
  QtDragon-Lathe remains supported. Both modes share code, function set and project files.
- **Adaptive window layout:** in wide standalone windows (from about 1500 pixels) the workpiece and section previews are at
  the top left, the step list below them, the form of the selected step on the right. In narrower windows and embedded, the
  step list stays on the left with the preview above the form. The form column needs less width and no longer scrolls
  horizontally.
- **Window size and splitters:** all splitters can be moved; window size, position and splitter positions are stored per
  mode and limited to a smaller screen. Standalone window sizes tested: 1024 x 768, 1280 x 800, 1366 x 768, 1920 x 1080 and
  2560 x 1440.
- **Mouse wheel:** unfocused number and selection fields no longer change while scrolling; the wheel scrolls the form.
  Focused fields and preview zoom work as before.
- **Keyway hidden:** the "Keyway" tab never generated G-code and is now hidden (see "Compatibility and migration").
- **Usage notes:** G84, thread hand, start Z and run-up are explained in the tooltips (German, English, Spanish).

### Bug fixes

- The tool preview was empty after loading a project and after a step or tab change.
- Merely clicking a step marked the project as modified; only real input does so now.
- The status line showed mixed languages after a language change; it now follows the current language. Missing translations
  were added; "New program" sets a status message.
- Info lines of the front view overlapped; the stock hint became outdated; the section view did not take the language while
  its widget was hidden.
- The polygon edge count (3 to 99) used to be silently capped at 20.
- Internal relief groove: a selected bore outside the thread now reports the actual reason.
- The "thread pitch" tooltip for tapping contained one sentence twice.
- Clean-up: unused program parts, files and outdated images were removed; NC comments are transliterated instead of turning
  into `?`; no effect on tool paths or numeric NC values.

### Compatibility and migration

- **Project format 7 stays:** projects saved with 0.9.2 open unchanged. Projects with rectangular or polygon stock belong to
  0.9.3; 0.9.2 does not know these stock shapes. Projects saved with 0.9.2 or 0.9.3 still cannot be opened by 0.9.1 or
  older. Back up important projects first.
- **Removed controls:** "max. speed S1" (old projects load unchanged; the old value is kept and ignored) and the "Keyway"
  tab. Existing keyway steps remain in projects and can be deleted; new keyway steps cannot be created, and generating a
  program containing one aborts with a message.
- **G-code:** programs that use a work offset other than G54 contained G54 anyway; regenerate them. Round stock and the
  other operations produce the same G-code despite the stock extension; still check newly generated programs before
  machine operation as usual.
- **LinuxCNC:** tested with LinuxCNC 2.10.0~pre2 (development states of December 2026, last
  `2:2.10.0~pre2+git20261228.1726.e919b4a5e6cc-1`) in the interpreter and in the simulation. LinuxCNC 2.10 is not yet
  released; other versions were not tested.

### Verification status

- Automated tests in stub mode (6307) and with real Qt (474) passed; afterwards only texts, documents and images were
  changed, and the affected parts were re-checked specifically.
- Standalone operating flow through the real interface: 19 of 19 check points; operation embedded in QtDragon-Lathe checked in
  the simulation.
- All reference programs and 41 matrix cases run in the LinuxCNC interpreter (`rs274`) without errors; the reference
  programs run in the accelerated headless simulation without errors.
- No test on a real machine.

### Documentation

- README, quick reference and image gallery aligned with the standalone direction, the current function set and the
  operation; the origin as an embedded panel is described.
- 30 images (15 views per language, German and English), captured unmodified in an isolated simulation; image files
  without metadata.
- Delimitation: the preview is not a full G-code simulation.

### Known limitations

- There is no full G-code simulation; standalone has no integrated display of the generated G-code (embedded, the
  QtDragon-Lathe main view shows the tool path). An integrated display and simulation is a long-term goal and not part of
  0.9.3.
- There is no full collision check of tool holder, workholding, boring bar and machine.
- The material and tool geometry models are limited (centred stock with constant cross section, no C-axis alignment, tool
  only as described by the tool table data); the checks are only as meaningful as these models.
- Motions inside parametrised subroutines (for example the grooving cycles) and inside some cycles cannot always be
  resolved before execution. Such programs, and programs with missing or unreliably determinable machine information (for
  example the G54 offset when running standalone, spindle capabilities, tool offsets), are created only as a marked NC draft
  and are not handed to LinuxCNC. This is a check limit, not a generator error.
- G84 runs without spindle synchronisation (no rigid tapping) and needs a tap holder with axial compensation.
- Keyway machining is not available; there is no C-axis machining.
- Before use on a real machine, a user- and machine-specific verification (simulation, dry run) is required. Simulation and
  interpreter confirm the software, not the mechanical capability of the machine.
- The remaining limitations of 0.9.2 still apply.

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
