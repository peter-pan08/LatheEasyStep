# LatheEasyStep

LatheEasyStep ist eine dialoggeführte CAM-Anwendung für CNC-Drehmaschinen unter
LinuxCNC. Bearbeitungsprogramme werden schrittweise erstellt, geometrisch in der
Vorschau dargestellt und als G-Code ausgegeben. Die Anwendung läuft bevorzugt
standalone und kann alternativ als QtVCP-Panel in QtDragon-Lathe eingebettet
werden. Ein Maschinenprofil macht die Grenzen der eigenen Maschine bekannt;
LES prüft das erzeugte Programm gegen diese Grenzen.

Aktuelle Version: 0.9.3. Die Änderungen stehen in `CHANGELOG.md`, den
Kurzablauf zeigt `QUICK_REFERENCE.md`, alle Bilder zeigt `SCREENSHOTS.md`.

## Überblick

LatheEasyStep entstand aus dem praktischen Bedarf nach einer modernen,
dialoggeführten Programmerstellung für CNC-Drehmaschinen unter LinuxCNC: typische
Drehbearbeitungen schrittweise erstellen, ohne manuelle G-Code-Programmierung
und ohne den Umweg über eine umfangreiche externe CAD/CAM-Anwendung.
Ursprünglich wurde es als eingebettetes QtVCP-Panel für QtDragon-Lathe entwickelt.

Wegen des stark gewachsenen Funktionsumfangs wird LatheEasyStep künftig
vorrangig als **eigenständige, dialoggeführte CAM-Anwendung** weiterentwickelt;
der Standalone-Betrieb ist die bevorzugte Betriebsart. Die **Einbettung in
QtDragon-Lathe bleibt ausdrücklich unterstützt** und muss funktional und sinnvoll
bedienbar bleiben. Beide Betriebsarten teilen dieselbe Codebasis, denselben
Funktionsumfang, dieselben Projektdateien und Bearbeitungsstrategien sowie die
maschinenbezogene Programmerstellung und Grenzwertprüfung. LatheEasyStep ist eine
CAM-Anwendung mit optionaler LinuxCNC-Integration und kein Ersatz für die
Maschinensteuerung.

[![Standalone-Hauptansicht mit Bearbeitungsplan, Werkstückvorschau und Formular](screenshots/de/01_main.png)](screenshots/de/01_main.png)

**Standalone-Hauptansicht** – Vorschau oben links, Schrittliste des Bearbeitungsplans darunter, Formular des gewählten Schritts rechts

Klick auf ein Bild öffnet die Originalauflösung.

| | |
| --- | --- |
| [![Reiter Programm mit Rohteil, Nullpunkt und Rückzugsebenen](screenshots/de/10_program.png)](screenshots/de/10_program.png) | [![Maschinenprofil-Fenster mit Maschinen-, Benutzer- und wirksamen Werten](screenshots/de/07_machine-profile.png)](screenshots/de/07_machine-profile.png) |
| **Programm** – globale Einstellungen: Zielmaschine, Nullpunkt, Rohteil, Rückzugs- und Sicherheitsebenen, Werkzeugwechselpunkt | **Maschinenprofil** – Grenzen der Zielmaschine aus der LinuxCNC-Konfiguration, eigene engere Werte, wirksame Werte |
| [![Reiter Planen mit Rechteck-Rohteil und Werkzeugweg](screenshots/de/11_facing.png)](screenshots/de/11_facing.png) | [![Sechskant-Rohteil mit Längsschnitt und Stirnansicht](screenshots/de/06_polygon-stock.png)](screenshots/de/06_polygon-stock.png) |
| **Planen** – Schruppen und Schlichten der Stirnfläche (hier an einem Rechteck-Rohteil 40 × 30) | **Vieleck-Rohteil** – Sechskant (Schlüsselweite 36) mit Längsschnitt und Stirnansicht |
| [![Reiter Kontur mit Segmenttabelle, Radien und Fasen](screenshots/de/02_contour.png)](screenshots/de/02_contour.png) | [![Reiter Abspanen mit Schnittansicht und Stirnansicht](screenshots/de/03_stock-removal.png)](screenshots/de/03_stock-removal.png) |
| **Kontur** – Segmenttabelle mit Radien und Fasen | **Abspanen** – Schruppen und Schlichten mit Schnittansicht und Stirnansicht |
| [![Reiter Einstich mit Werkzeug, Einstichmaßen und Vorschau](screenshots/de/12_grooving.png)](screenshots/de/12_grooving.png) | [![Reiter Abstich mit Abstichparametern und Vorschau](screenshots/de/13_parting-off.png)](screenshots/de/13_parting-off.png) |
| **Einstich** – Werkzeug, Lage, Einstichmaße, Zustellung und Spanbruch; der Einstich ist in der Vorschau markiert | **Abstich** – eigenständige Abstichbearbeitung mit reduziertem Vorschub vor dem Fertigmaß |
| [![Reiter Gewinde mit Gewindeprofil M30 x 3,5 und Schnittwerten](screenshots/de/04_threading.png)](screenshots/de/04_threading.png) | [![Gewindeschritt weiter unten mit DIN-76-Freistich und Spindelmodus](screenshots/de/05_thread-relief-groove.png)](screenshots/de/05_thread-relief-groove.png) |
| **Gewinde** – M30 × 3,5 (G76) mit Werkzeugwahl und Schnittwerten | **Gewinde mit Freistich** – Freistich nach DIN 76-1 im Gewindeschritt, Spindelmodus |
| [![Reiter Freistich als eigener Schritt mit berechneter Form nach DIN 76-1](screenshots/de/15_relief-groove.png)](screenshots/de/15_relief-groove.png) | [![Reiter Bohren mit G73-Spanbruchbohren, Werkzeug und Vorschau](screenshots/de/14_drilling.png)](screenshots/de/14_drilling.png) |
| **Freistich** – eigener Schritt: Form, Länge und Grund nach DIN 76-1 werden berechnet | **Bohren** – G73 Spanbruchbohren mit Werkzeug, Tiefe, Vorschub und Zustelltiefe |
| [![Panel eingebettet im Reiter UTILS von QtDragon-Lathe](screenshots/de/08_embedded-panel.png)](screenshots/de/08_embedded-panel.png) | [![Erzeugter G-Code als Werkzeugweg in der Hauptansicht von QtDragon-Lathe](screenshots/de/09_embedded-toolpath.png)](screenshots/de/09_embedded-toolpath.png) |
| **Eingebettet in QtDragon-Lathe** – dasselbe Panel im Reiter „UTILS“; Schrittliste links, Vorschau über dem Formular | **Werkzeugweg in QtDragon** – der erzeugte G-Code (markierter Entwurf) in der Hauptansicht von QtDragon-Lathe |

Die Bilder sind echte, unveränderte Aufnahmen der laufenden Anwendung in einer
isolierten Simulation (Bildschirm 1920 × 1080) und stehen zusammen mit der
englischen Fassung in [SCREENSHOTS.md](SCREENSHOTS.md). Sie zeigen den Stand
von Version 0.9.3. Die Vorschau zeigt Werkstück und geometrischen
Bearbeitungsweg; sie ist keine vollständige G-Code-Simulation.

## Funktionsumfang

- Bearbeitungen: Planen, Konturen (Fasen, Radien, DIN-76-1-Freistiche),
  Abspanen außen und innen (Schruppen, Schlichten, G71/G72 oder
  ausgeschrieben, Hinterschnitte), Gewinde (G76, außen und innen, rechts und
  links, metrisch und Trapez), Einstechen und Abstechen, Bohren (auch
  Gewindebohren G84 mit Ausgleichsfutter), eigener Reiter "Freistich" für
  DIN-76-1-Freistiche.
- Rohteilformen: Zylinder, Rohr (Außen- und Innendurchmesser), Rechteck/Vierkant
  und regelmäßiges Vieleck ("N-Eck", z. B. Sechskant) mit Stirnansicht und
  Längsschnitt. Die Herstellbarkeit wird gegen den jeweils aktuellen
  Materialzustand geprüft (siehe "Rohteil").
- Vorschau mit geometrischem Werkzeugweg, Schnittansicht, Raster und Fang;
  Werkzeugpiktogramme aus der Werkzeugtabelle. Die Vorschau ist keine
  vollständige G-Code-Simulation.
- Programme (`.lse`) und Schritt-Vorlagen speichern und laden.
- Maschinenprofil: Grenzen der Zielmaschine aus der LinuxCNC-Konfiguration lesen,
  eigene enger gefasste Arbeitsgrenzen setzen, Programme pro Maschine zuordnen.
- Maschinenabhängige Prüfungen mit Korrekturvorschlägen und NC-Entwurf, wenn
  eine Prüfgrundlage fehlt.
- Eingebettet als Reiter in QtDragon-Lathe oder standalone; Deutsch, Englisch
  und Spanisch.

Nicht enthalten: C-Achsen-Bearbeitungsstrategien, eine allgemeine
Kollisionsprüfung von Halter, Spannmitteln, Bohrstange und Maschine, eine
vollständige Simulation aller LinuxCNC-Bewegungen und eine integrierte
Darstellung des erzeugten G-Codes (Standalone). Die Keilnut-Bearbeitung ist
vorbereitet, aber nicht verfügbar: der Reiter "Keilnut" ist ausgeblendet und es
wird kein Keilnut-G-Code erzeugt.

## Entwicklung und Veröffentlichungen

LatheEasyStep wird kontinuierlich weiterentwickelt. Dieses Repository
enthält die veröffentlichten Versionen des Projekts. Neue Versionen werden
nach Abschluss der Entwicklung und Prüfung bereitgestellt. Änderungen und
neue Funktionen sind in den jeweiligen Versionshinweisen zusammengefasst.
Die interne Entwicklung und die zugehörigen Testverfahren werden getrennt
vom öffentlichen Repository verwaltet.

## Voraussetzungen und Installation

Benötigt werden LinuxCNC mit QTVCP, Python 3 sowie die zur LinuxCNC-
Installation passenden PyQt5-/QtPy-Pakete. Für G71/G72 muss der installierte
LinuxCNC-Interpreter diese Drehzyklen unterstützen. Die Maschinenkonfiguration
muss die eigene Kinematik, Werkzeugtabelle und sicheren Verfahrgrenzen festlegen.

Geprüft ist 0.9.3 mit LinuxCNC 2.10.0~pre2 (Entwicklungsstände vom Dezember
2026, uspace-Build; zuletzt `2:2.10.0~pre2+git20261228.1726.e919b4a5e6cc-1`) im
Interpreter und in der Simulation (standalone und in QtDragon-Lathe).
LinuxCNC 2.10 ist noch nicht veröffentlicht und ändert sich weiter; andere
Versionen wurden nicht geprüft, frühere Versionen sind nicht zugesichert.
Die Maschinenprofil-Funktionen nutzen nur Lesezugriffe auf INI, HAL-Dateien und
den LinuxCNC-Status. Es gibt keine zusätzlichen Python-Abhängigkeiten.

1. Eine veröffentlichte Version unter **Releases** oder einen Versionstag
   dieses Repositorys auswählen und herunterladen.
2. Den vollständigen Projektordner an einen beliebigen Ort kopieren.
   `lathe_easystep/`, die Sprachdateien und alle UI-Dateien zusammen mit
   `lathe_easystep.ui` und `lathe_easystep_handler.py` beibehalten. Für den
   Standalone-Betrieb muss der Ordner nicht in einem LinuxCNC-
   Konfigurationsordner liegen (ein Start aus einem Ordner außerhalb wurde
   geprüft); LinuxCNC mit QTVCP muss auf dem Rechner installiert sein. Für die
   Einbettung in QtDragon-Lathe liegt er üblicherweise in der Konfiguration der
   Maschine (z. B. unter `macros/`).
3. **Standalone starten** (bevorzugte Betriebsart) im Installationsordner:

```sh
qtvcp -c easystep -u ./lathe_easystep_handler.py ./lathe_easystep.ui
```

   Standalone braucht keine laufende Maschinensteuerung. Beim ersten Start wählen
   Sie im Maschinenprofil-Fenster die Zielmaschine (eine LinuxCNC-Konfiguration
   ist nur zum Einlesen der Grenzen nötig). Die Werkzeugtabelle wird nur
   automatisch geladen, wenn sie sich ermitteln lässt (Tabelle der laufenden
   Maschinen-INI, sonst `tool.tbl` im Konfigurationsordner, in dem das Panel
   installiert ist); liegt das Panel außerhalb einer Konfiguration, laden Sie die
   Werkzeugtabelle Ihrer Maschine einmal über "Laden..." - die Auswahl wird
   gemerkt. Die Tabelle wird nur gelesen, nie verändert.
4. **Optional: in QtDragon-Lathe einbetten.** Das Panel mit dem tatsächlichen
   Installationspfad in QTVCP einbinden. Beispiel für einen eingebetteten Tab
   (Pfad und Zielcontainer anpassen):

```ini
EMBED_TAB_NAME=LatheEasyStep
EMBED_TAB_COMMAND=qtvcp -x {XID} -c easystep /PFAD/ZU/LatheEasyStep/lathe_easystep
EMBED_TAB_LOCATION=tabWidget_utilities
```

   Jeder QtVCP-Prozess mit dieser INI erzeugt das Panel, auch ein zusätzliches
   Bedienfeld, das die HAL-Datei der Maschine per `loadusr qtvcp ...` startet.
   Eine Startsperre sorgt dafür, dass sich das Maschinenprofil-Fenster beim
   Start nur in einem dieser Prozesse öffnet; die anderen laden das Profil ohne
   Dialog. Die Sperre ist keine Aufforderung, zusätzliche Prozesse zu starten:
   Vermeiden Sie überflüssige zweite QtVCP-Prozesse mit derselben INI; jeder
   erzeugt eine weitere Panel-Instanz.

### Fenster und Layout

- Standalone passt sich die Aufteilung der Fenstergröße an: In breiten Fenstern
  (ab etwa 1500 Pixel) stehen links oben Werkstück- und Schnittvorschau, darunter
  die Schrittliste, rechts das Formular des gewählten Schritts. In schmaleren
  Fenstern und eingebettet steht die Schrittliste links, rechts Vorschau über
  Formular. Eine gespeicherte oder beim ersten Start gewählte Fenstergröße wird
  nie kleiner als 640 x 480 Pixel gesetzt; als kleinste Standalone-Größe ist
  1024 x 768 geprüft, kleinere Fenster sind nicht zugesichert. Eingebettet ist
  etwa 640 x 350 Pixel bedienbar (mit Scrollbereichen).
- Alle Trenner lassen sich mit der Maus verschieben. Fenstergröße, Position und
  Trennerstellung werden je Betriebsart gespeichert und bei einer kleineren
  Bildschirmauflösung automatisch auf den Bildschirm begrenzt.
- Das Mausrad ändert keine Eingabefelder, solange sie nicht fokussiert sind; es
  scrollt dann das Formular. Die Vorschau zoomt weiterhin mit dem Mausrad.
- Geprüft wurden 1024 x 768, 1280 x 800, 1366 x 768, 1920 x 1080 und 2560 x 1440.

Deutsch, Englisch und Spanisch werden über die mitgelieferten Sprachdateien
unterstützt. Die Oberfläche umfasst Programm, Planen, Kontur, Abspanen,
Gewinde, Freistich, Einstich/Abstich und Bohren sowie Werkzeugweg- und
Schnittansicht. Der Reiter Keilnut ist vorbereitet, aber ausgeblendet und nicht
verfügbar.

### Update von einer früheren Version

- Den bisherigen Programmordner sichern und durch den neuen ersetzen; die eigene
  LinuxCNC-Konfiguration und die Werkzeugtabelle bleiben unberührt.
- Projekte (`.lse`), Step-Dateien und Vorlagen früherer Versionen lassen sich
  öffnen; ältere Projektformate werden beim Laden schrittweise umgestellt. Ab 0.9.2 gespeicherte Projekte verwenden das Projektformat 7 und
  können von 0.9.1 und älter nicht mehr geöffnet werden - wichtige Projekte
  vorher sichern. Die Umstellung geschieht beim Laden im Speicher; eine alte
  Datei ändert sich erst beim Speichern. Version 0.9.3 bleibt beim
  Projektformat 7: mit 0.9.2 gespeicherte Projekte lassen sich unverändert
  öffnen. Projekte mit Rechteck- oder Vieleck-Rohteil gehören zu 0.9.3; 0.9.2
  kennt diese Rohteilformen nicht, bearbeiten Sie solche Projekte nur mit 0.9.3
  oder neuer.
- Seit 0.9.2 entfallen: das wirkungslose Feld "max. Drehzahl S1" (die Drehzahl
  begrenzen Schrittdrehzahl, G96-Maximum und Maschinenprofil; ein alter Wert in
  einem Projekt bleibt unbeachtet erhalten) und der Reiter "Keilnut" (ausgeblendet,
  siehe dort). Das Werkstück-Koordinatensystem G55 bis G59.3 wird jetzt ausgegeben
  wie gewählt; zuvor wurde stets G54 ausgegeben. Erzeugen Sie Programme, die ein
  anderes Koordinatensystem als G54 verwenden, nach dem Update neu.
- Beim ersten Start öffnet sich das Maschinenprofil-Fenster (siehe "Maschinenprofil").
  Ältere Projekte erhalten keine Maschinenzuordnung; sie können Sie über das
  Fenster bewusst zuordnen. Ohne bekannte Grenzen entstehen Programme als Entwurf.
- Gewindefreistiche folgen jetzt DIN 76-1. Nur die alte Einstellung "Aus" wird
  zu "Kein Freistich". Der frühere automatische Vorschlag wird "Normal", wenn
  die alte Norm fehlte, Form A oder bei einem Innengewinde Form C war. Jede
  andere Einstellung (andere Norm, z. B. B, oder unbekannter Wert) steht danach
  auf "nicht gewählt"; ebenso manuelle Freistich-Konturmerkmale. Dann Kein,
  Normal oder Kurz wählen - bis dahin wird kein G-Code erzeugt.
- Fasen aus früheren Projekten behalten ihr bisheriges Maß und erscheinen als
  "Fase (Maß vor 0.9.1)" (siehe Reiter "Kontur").
- Durch Korrekturen im Generator und die zusätzlichen Prüfungen kann sich der
  erzeugte G-Code alter Projekte trotzdem ändern oder ein Programm abgelehnt
  werden: Kantenradien an Fasen- und Kegelübergängen, die früher
  fehlten, werden jetzt erzeugt; zu große Kehlradien werden mit Meldung
  abgelehnt. G-Code nach dem Update neu erzeugen und wie immer vor dem
  Maschinenbetrieb prüfen.

## Sicherheit

Der erzeugte G-Code muss vor Maschinenbetrieb verstanden und mit der eigenen
Werkzeug-/Spannmittelkonfiguration durch Simulation und Trockenlauf geprüft
werden. Warnungen sind zu beachten; sie ersetzen keine vollständige
Kollisionsprüfung von Platte, Halter, Bohrstange und Maschine.

## Grundsätzlicher Workflow

Die Bedienung folgt einem festen Ablauf über die Reiter. Alle Eingaben wirken
sich direkt auf Vorschau und Step-Verwaltung aus.

## Reiter "Programm"

Hier werden die globalen Programmeinstellungen festgelegt:

- Sicherheitsabstände und Rückzugsebenen
- Rückzugsebenen `XRA`/`ZRA` (außen) und `XRI`/`ZRI` (innen) sind feste
  Ebenen: mit Haken "absolut" der eingetragene Wert, ohne Haken (Standard)
  ein Abstand zum Bezug - `XA + XRA`, `XI + XRI` (X als Durchmesser),
  `ZA + ZRA`, `ZA + ZRI` (Z innen wie außen ab der Rohteil-Stirn ZA, nie ab
  ZI). Anfahrt nach dem Werkzeugwechsel, Bearbeitung, Rückzüge zwischen
  den Schnitten und Vorschau benutzen dieselbe Ebene; sie hängt nicht davon
  ab, wo der vorige Schnitt endete. Beispiel: ZA 1, ZRI 0 inkrementell ->
  Ebene Z1.
- Sicherheitsabstand / Rückzugsebene Z als Pflichtwert für sichere Anfahrten und Generatorvalidierung
- `XRI` als Pflichtwert für Innen-Gewinde und Innen-Abspanen; unplausible Innen-Rückzugswerte werden generatorseitig abgewiesen
- `XRI` ist die radiale Sicherheitsebene der Innenbearbeitung und zugleich die
  untere Grenze für die programmierte Geometrie: Verlangt ein Innengewinde, ein
  Inneneinstich oder eine Innenkontur (Innen-Abspanen) irgendwo einen kleineren
  Durchmesser als `XRI`, wird kein G-Code erzeugt. Das heißt nicht, dass nie
  unter `XRI` gespant wird: Beim Abspanen können einzelne Schruppebenen im noch
  stehenden Material (z. B. im Bohrerspitzenkegel) unter `XRI` liegen; Eilgänge
  laufen dort nur durch nachweislich freien Raum (siehe Reiter "Abspanen")
- Rohteilgeometrie (siehe "Rohteil")
- Nullpunkt und Bezug
- maximale Drehzahlen
- Werkzeugdatenbank
- Zielmaschine (Maschinenprofil, siehe unten) sowie Futter-Voreinstellung und Spannart
- `ZB` ist die Backengrenze: von Z0 aus gesehen beginnen dort die
  Spannbacken. Kein Teil eines Außenwerkzeugs (Steuerpunkt, Schneidenkreis
  auch mit G41.1/G42.1, Einstich-/Abstichplatte, Gewindeprofil mit halber
  Steigung) darf näher als der Sicherheitsrand des gewählten Futters an
  ZB heran (125er Futter: 2,5 mm; ohne Futter-Vorgabe ZB selbst) - sonst
  lehnt LES die Erzeugung ab. Geprüft werden Außen-Abspanen (Schruppen,
  Schlichten, Freistiche, An-/Abfahrten im Step), Planen, Außen-/
  Stirneinstich, Abstich und Außengewinde. Innenbearbeitung (Innenkontur,
  Inneneinstich, Innengewinde, Bohren) fährt in der Bohrung an den Backen
  vorbei und wird nicht gegen ZB geprüft. `ZB = 0` heißt "nicht gesetzt"
  (keine Prüfung, keine Backenlinie). Die Futter-Vorgabe setzt die
  "No-Go Z Grenze" auf ZB + Sicherheitsrand (bisher ZB - Backentiefe -
  Rand, also erst hinter den Backen); gespeicherte Programme behalten ihren
  Wert, die ZB-Prüfung gilt trotzdem. Die Vorschau zeigt die Backenlinie
  bei ZB, die Sperrzone ab ZB + Rand und markiert nur Außen-Steps hinter
  dieser Grenze. Halter/Plattenkörper jenseits der Schneide sind nicht
  bekannt und nicht geprüft.
- explizite Koordinatensystemwahl für Werkzeugwechsel- und Parkpositionen (`Werkstückkoordinaten` oder `Maschinenkoordinaten / G53`)
- Auswahl, wer die Werkzeugwechselposition anfährt: `LES` (Standard, wie
  bisher: sicherer Rückzug, dann `XT`/`ZT`-Wechselpunktfahrt, dann `T.. M6`)
  oder `LinuxCNC/Maschine` (LES erzeugt weiterhin die sicheren Rückzüge
  und `T.. M6`, fährt aber keinen eigenen Wechselpunkt an - die Fahrt zur
  Wechselposition liegt dann vollständig bei LinuxCNC/der Maschinenkonfiguration)
- separate Auswahl für die Position am Programmende, unabhängig vom
  Werkzeugwechsel: definierte Parkposition X/Z, Werkzeugwechselpunkt `XT`/`ZT`
  (bisheriges Standardverhalten) oder die beim Start des G-Code-Programms
  tatsächlich vorhandene Position (zur Laufzeit über LinuxCNC-
  Interpreterparameter erfasst, nicht die Position zum Zeitpunkt der
  G-Code-Erzeugung); vor der Endpositionierung wird immer zuerst der
  vorhandene sichere Bearbeitungsrückzug angefahren, nie eine direkte
  Bewegung aus dem Werkstück heraus

### Rohteil

Die Rohteilform wählen Sie im Reiter "Programm":

- **Zylinder** (Rundmaterial): Außendurchmesser `XA`.
- **Rohr:** Außendurchmesser `XA` und Innendurchmesser `XI`.
- **Rechteck/Vierkant:** Breite und Höhe.
- **N-Eck** (regelmäßiges Vieleck, z. B. Sechskant): Kantenzahl (3 bis 99) und
  Schlüsselweite; bei ungerader Kantenzahl ist das Maß der Inkreisdurchmesser.

Für Rechteck und Vieleck rechnet LES mit zwei Durchmessern, die das Formular
anzeigt: dem **Rotationsdurchmesser** (Hüllkreis - bis dorthin kann bei laufender
Spindel Material stehen; Anfahrten, Rückzüge, Eilgänge, Werkzeugwechsel und
Verfahrgrenzen rechnen damit) und dem **Vollmaterialdurchmesser** (Inkreis - nur
bis dorthin ist der Umfang vollständig vorhanden). Ein Umfangsschnitt auf einen
Durchmesser verkleinert die Hülle nur in seinem Z-Bereich; unbearbeitete
Abschnitte behalten die ursprüngliche Hülle. Schlichtende Mantelflächen und
Außengewinde im Bereich zwischen Vollmaterial- und Rotationsdurchmesser werden
abgelehnt, weil der Querschnitt dort nicht vollständig rund wäre. Wo unrunder
Querschnitt geschnitten wird, weist der NC-Kopf auf den unterbrochenen Schnitt
hin; LES schlägt dafür keine Schnittwerte vor und ändert keine.

Die Herstellbarkeit wird gegen den **aktuellen Materialzustand** geprüft, nicht
nur gegen das Ausgangsrohteil: Bohrungen, Inneneinstiche und Innenkonturen
(verbleibender Wandring, seitlicher Durchbruch), Außenbearbeitung nach einer
Bohrung, Außeneinstiche, Abstich, Außen- und Innengewinde sowie Planen. Die
Meldungen sind nach Schwere gestuft (Sperre, Warnung, Hinweis, Information);
eine Mindestwandstärke gibt es nicht, und die Wandstärke-Angabe ist rein
geometrisch, keine Festigkeitsaussage. Das Rohteil wird als zentrisch mit über
die Länge konstantem Querschnitt angenommen; die Lage eines Vierkants oder
Vielecks zur Spindel (C-Achse) wird nicht berücksichtigt. Ungültige oder
unvollständige Maße werden abgelehnt und nie als Rundmaterial gewertet. Die
Vorschau zeigt Längsschnitt mit Hülle, Vollmaterialgrenze und Teilmaterialband
sowie die Stirnansicht; sie zeigt den Ausgangsquerschnitt, keine Simulation des
Abtrags.

## Maschinenprofil (Zielmaschine)

LatheEasyStep verwaltet ein **Maschinenprofil**: die aus LinuxCNC gelesenen
Maschinenparameter (Achsen, Verfahrbereiche, Geschwindigkeiten,
Beschleunigungen, Spindel) und Ihre eigenen Arbeitsgrenzen. Im Reiter "Programm"
steht ganz oben die Zeile **Zielmaschine** mit der Schaltfläche
"Maschinenprofil...". (Die "Futter-Voreinstellung" im selben Reiter hat
damit nichts zu tun.)

- **Automatisches Öffnen:** beim ersten Start, bei einer neuen Maschine, nach
  einer geänderten Maschinenkonfiguration, bei neuen Pflichtparametern oder
  unklarer Zuordnung. Bei unverändertem Profil kommt kein Fenster; während
  einer laufenden Bearbeitung wird nichts geöffnet.
- **Eingebettet in QtDragon** gilt immer die aktive LinuxCNC-Konfiguration; ein
  Profil einer anderen Maschine kann nicht gewählt werden. **Standalone:** Sie
  wählen ausdrücklich den Konfigurationsordner (bei mehreren INI-Dateien die
  passende); nichts wird automatisch gesucht. Ist die Konfiguration nicht
  erreichbar, bleibt das Profil mit den gespeicherten Werten erhalten und wird
  als "nicht erreichbar" gekennzeichnet.
- **Tabelle:** Je Parameter Maschinenwert, Ihr Benutzerwert, wirksamer Wert und
  Status (Symbol und Text). Unbekannte Werte erscheinen als `?`, nie als 0. Ein
  Klick auf die Zeile zeigt Quelle und Verlässlichkeit. Ein **engerer**
  Benutzerwert (z. B. 2000 statt 3000 U/min) ist normal und braucht keine
  Bestätigung. Ein Wert **über** der Maschinengrenze wird rot markiert; beim
  Speichern erscheint eine gemeinsame Bestätigung. Sie erlaubt nur das
  Speichern - für die NC-Erzeugung gilt weiter die Maschinengrenze. Ungültige
  Eingaben lassen sich nicht speichern.
- **Neu ermitteln** liest die Konfiguration erneut: Ihre Benutzerwerte bleiben,
  neue oder geänderte Maschinenwerte und neue Überschreitungen werden gemeldet.
  Grenzen der Bedienoberfläche und `MAX_RPM` der INI sind keine Maschinengrenzen
  und werden nicht übernommen.
- **Import/Export** als JSON; ein Import mit bereits vorhandener Kennung legt ein
  neues Profil an und überschreibt nichts. Profile liegen unter
  `~/.config/LatheEasyStep/machines/`. LES schreibt nie in Ihre LinuxCNC-
  Konfiguration oder Werkzeugtabelle.
- **Projekte** (`.lse`, Format 7) merken sich das Profil als Verweis. Alte Projekte
  öffnen unverändert ohne Zuordnung; die Statuszeile zeigt, ob ein Projekt zur
  aktiven Maschine passt, und das Fenster bietet "Projekt dieser Maschine
  zuordnen". Die Zuordnung allein ist kein Nachweis, dass ein NC-Programm für
  diese Maschine geprüft wurde - maßgeblich ist der Prüfstatus im NC-Kopf.

### Maschinengrenzen bei Bearbeitung und NC-Erzeugung

LatheEasyStep prüft die Bearbeitung gegen die **wirksamen Grenzen** des Profils
(Maschine, engere Benutzergrenze, eigene Arbeitsgrenze). Gelesene Grenzen sind
**konfigurierte Steuerungsgrenzen aus der INI**, kein Nachweis dessen, was die
Mechanik leistet.

- **Drehzahl:** Die G97-Drehzahl darf Spindelgrenze und Mindestdrehzahl nicht
  verletzen (Sperre). Bei G96 gilt das D-Wort (Drehzahl-Maximum) als
  Obergrenze: Liegt es über der *Maschinen*grenze, ist das nur ein Hinweis, weil
  LinuxCNC selbst auf die Maschinengrenze begrenzt; liegt es über einer
  *eigenen* Arbeitsgrenze, ist es eine Sperre mit Korrekturvorschlag, und ein D
  unter der Mindestdrehzahl ist ebenfalls eine Sperre. Je Durchmesser nennt eine
  Meldung, wo Mindestdrehzahl oder Maschinengrenze die Schnittgeschwindigkeit
  begrenzen (Hinweis). Ein höherer, bestätigter Benutzerwert hebt die
  Maschinengrenze nicht auf.
- **Gewinde (G76):** die nötige Z-Geschwindigkeit `Steigung x Drehzahl / 60` darf
  die Z-Grenze nicht überschreiten (sonst bricht LinuxCNC ab). Hinweise (keine
  Sperren): LinuxCNC kann bei sehr kurzem Gewindeweg eine Anlaufmeldung ausgeben;
  bei kurzem Anlauf erreicht die Z-Achse den Gewindevorschub je nach Drehzahl
  möglicherweise nicht rechtzeitig - die Meldung nennt eine passende Drehzahl. Ob die Maschine Gewinde synchron
  schneiden kann (Spindelposition und Index), lässt sich aus der Konfiguration
  nicht beweisen: unbekannt oder fehlend ergibt einen **Entwurf**.
- **Verfahrbereich:** Positionen werden als Maschinenposition geprüft (X radial;
  unter G7 ist `G53 X150` = 75 mm). Planen über die Mitte (X-1) bleibt möglich,
  wenn Werkstücknullpunkt und Werkzeugkorrektur die Maschinenposition im Bereich
  lassen. Eine Position genau auf der Grenze ist erlaubt. Der Werkstücknullpunkt
  wird nur für G54 aus der laufenden LinuxCNC-Sitzung gelesen (nur lesend); das
  Werkzeugoffset stammt aus der Werkzeugtabelle und zählt nur mit `G43`. Ein
  Offset von 0 gilt als gesetzter Wert. Fehlen lesbare Werte oder verwendet das
  Programm G55-G59, `G10`, `G92`, relative Positionen oder Parameter, wird das
  als nicht prüfbar gemeldet statt geraten. Mit Schneidenradiuskorrektur gilt
  die Prüfung nur im Rahmen des Schneidenradius.
- **Vorschub:** ein Vorschub, den LinuxCNC wegen der Bahngrenze begrenzt, wird als
  Hinweis genannt. Eine eigene Vorschubgrenze im Profil wird eingehalten. Eine
  Benutzergrenze für den Eilgang kann LES nicht durchsetzen und sagt das.
- **Bögen, Zyklen, C-Achse:** bei Bögen (G2/G3) zählen auch die Extrempunkte
  im durchfahrenen Teil. Zyklen (G76, G70-G72, Bohrzyklen) werden mit ihren
  inneren Bewegungen geprüft, soweit bestimmbar; was nicht bestimmbar ist, wird
  genannt und macht das Programm zum Entwurf. Die C-Achse wird nur geprüft, wenn
  das Programm sie verwendet. Ob die Spindel mechanisch beliebig weit dreht, sagt
  nichts über die Grenzen der Steuerung: Maßgeblich sind `MIN_LIMIT`/`MAX_LIMIT`
  der Konfiguration, unabhängig von ihrer Größe. Eine Drehachse gilt nur dann
  als unbegrenzt, wenn die Konfiguration es belegt (`ROTARY_MODULO`) oder Sie es
  angeben; bei Winkelumbruch (`WRAPPED_ROTARY`) bleibt der Verfahrbereich nicht
  prüfbar. LES erzeugt selbst keine C-Achsen-Bewegungen.
- **Überschreitung:** die Erzeugung bricht mit einer Meldung ab (Schritt, Wert,
  Grenze, Herkunft). Für Drehzahl, G96-Maximum und Vorschub wird ein
  Korrekturvorschlag angeboten: Feld, alter und neuer Wert, Einheit, Grenze.
  Er wird nur nach Ihrer Zustimmung übernommen und bei einem Fehler
  zurückgenommen. Gerundet wird in die zulässige Richtung auf die im NC-Code
  darstellbaren Stellen; ohne darstellbaren zulässigen Wert gibt es keinen
  Vorschlag. Der angezeigte, bestätigte, gespeicherte und ausgegebene Wert ist
  derselbe. Werkzeugdaten werden nie verändert.
- **Entwurf:** Kann etwas nicht geprüft werden (kein Profil, unbekannte Grenzen,
  unbekannter Nullpunkt, Parameter- oder Relativpositionen, unbekannte
  Synchronisation), erscheint **ein** Dialog; nur nach "Als Entwurf erzeugen"
  entsteht das Programm. Der NC-Kopf nennt den Status, die Maschine und die
  offenen Prüfungen; ein Entwurf wird **nicht** an LinuxCNC übergeben.
  Bekannte Überschreitungen lassen sich so nicht umgehen. Ein mit einem
  Simulationsprofil geprüftes Programm gilt nicht als für eine reale Maschine
  geprüft.
- **Direkte Übergabe an LinuxCNC:** nur bei vollständig geprüftem Programm
  (Status "vollständig" im NC-Kopf).
- **Statuszeile:** nach dem Anlegen oder Ändern eines Schritts und nach einem
  Profilwechsel erscheint ein kurzer Hinweis; Eingaben und Projekt bleiben
  unverändert.

## Reiter "Planen"

Hier wird das Planen der Stirnfläche definiert:

- zu planender Bereich
- Schruppen, Schlichten oder kombiniert
- optionales Schlichtaufmaß
- Kantenform und Kantenmaß

Start-X muss mindestens auf dem vorhandenen Material-Ø liegen (Rohteil bzw.
das, was frühere Steps im Z-Bereich des Planens stehen gelassen haben,
einschließlich Aufmaß). Der Planzyklus stellt jedes Band im Eilgang auf
Start-X zu; läge Start-X im Material, liefe diese Zustellung durchs
Material. LES lehnt den Step dann ab. Ist Schneidenradius und -lage in der
Werkzeugtabelle bekannt, zählt zusätzlich der Überstand des
Schneidenkreises in -X (z. B. Lage 3, r 0,8: Start-X mindestens 3,2 mm
über dem Material-Ø; Lage 2: kein Zuschlag). Der Sicherheitsabstand SC
wirkt beim Planen nicht - Start-X selbst ist der Anfahrdurchmesser.

## Step-Verwaltung

Links befindet sich die Liste aller Bearbeitungsschritte.

Möglich sind:

- komplette Programme speichern und wieder laden (`.lse`, enthält alle Steps vollständig)
- einzelne Steps als wiederverwendbare Vorlage speichern und in beliebige Programme laden (`.step.json`)
- bestehende Programme gezielt ändern und über `Änderungen speichern` in ihre `.lse` (und den verknüpften G-Code) zurückschreiben

Programm und Step-Vorlagen:

- `Schritt hinzufügen` übernimmt den Formularentwurf als Step ins Programm - ohne Dateidialog und ohne eigene Datei.
- `Als Vorlage speichern` schreibt den ausgewählten Step bewusst als `.step.json` (Vorlagenbibliothek, z. B. `Planen`, `Welle_abdrehen`, `Bohren`). Eine vorhandene Vorlage wird nur nach Bestätigung im Speichern-Dialog überschrieben.
- `Vorlage laden` fügt eine `.step.json` als neuen, unabhängigen Step ins Programm ein; Werkzeug, Vorschub, Drehzahl/CSS, Kühlung, Strategie usw. kommen aus der Vorlage, danach werden die Maße angepasst.
- Vorlage und Programmschritt sind danach entkoppelt: Änderungen am Step verändern die Vorlagendatei nie; dieselbe Vorlage kann mehrfach geladen werden. Eine `.step.json` wird nur durch `Als Vorlage speichern` geschrieben.
- Ein Step braucht keine eigene `.step.json`, um gespeichert zu sein - gespeichert wird das Programm. Kontur-Vorlagen werden abgewiesen, wenn im Programm schon eine Kontur dieses Namens existiert.
- Offene Änderungen zeigt die Statuszeile (`Ungespeichert: Programm (N Steps geändert)`, `Änderungen speichern *`); Erfolg von Speichern, Laden und G-Code-Erzeugung meldet sie ebenfalls - ohne Dialog. Reiter- und Stepwechsel zeigen keinen Hinweisdialog und speichern nichts automatisch.
- `Änderungen speichern` schreibt das Programm in seine `.lse` und - falls schon einmal erzeugt - den G-Code neu; ohne verknüpfte `.lse` fragt es nach dem Speicherort.
- Dateidialoge starten immer im zuletzt verwendeten Ordner.

Neuen Step anlegen oder bestehenden Step bearbeiten:

- Das Formular gehört genau dem Step, der in der Step-Liste ausgewählt ist. Änderungen daran werden sofort in diesen Step übernommen; das Programm gilt dann als ungespeichert.
- Ist kein Step ausgewählt, ist das Formular ein Entwurf für einen neuen Step; `Schritt hinzufügen` legt ihn an. Die zuletzt verwendeten Werte bleiben als Vorlage stehen.
- Ein Reiterwechsel wählt keinen Step aus; nach `Schritt hinzufügen` und nach `Schritt löschen` ist ebenfalls kein Step ausgewählt. Einen vorhandenen Step bearbeiten: in der Step-Liste anklicken.
- Mehrere Steps desselben Typs sind voneinander unabhängig; eine Formularänderung wirkt nur auf den ausgewählten Step.
- Konturnamen müssen eindeutig sein (Abspanen wählt die Kontur über den Namen); wird eine ausgewählte Kontur umbenannt, ziehen die Abspanen-Steps, die sie verwenden, mit.

## Reiter "Kontur"

In diesem Reiter wird nur Geometrie definiert, keine Bearbeitung.

Unterstützt werden:

- nur X
- nur Z
- X und Z kombiniert
- Kanten als Fase oder Radius
- Innen-/Außenseite pro Radius

Fasenmaß: Das Kantenmaß einer Fase ist die Schenkellänge in mm, auf beiden
Seiten gleich. Fase 1 an einer rechtwinkligen Kante = 1 mm radial und 1 mm
axial (1 x 45 Grad, im Durchmesser X 2 mm); an einem Kegel 1 mm entlang Kegel
und Nachbarsegment. Fasen aus Projekten vor 0.9.1 wurden anders berechnet (Fase
1 an der Stirn = 0,5 mm radial x 1 mm axial). Sie bleiben beim Laden unverändert
und heißen in der Kontur-Tabelle "Fase (Maß vor 0.9.1)"; diese Kantenart wird
nur in solchen Zeilen angeboten. Wird dort "Fase" gewählt, gilt das neue Maß.
Passt eine Fase nicht auf die Nachbarsegmente (auch zusammen mit einer
Nachbarkante am selben Segment), wird sie an einer Werkstückkante gekürzt und
im G-Code steht ein Hinweis; an einer Kehle wird mit Meldung abgelehnt, weil
eine kleinere Kehlfase Material der Sollkontur abtragen würde.

Kantenradien werden tangential an beide Nachbarsegmente gelegt, auch an Fasen
und Kegeln. Passt ein Radius nicht oder ist er kleiner als die NC-Auflösung,
bekommt eine Werkstückkante einen kleineren Radius bzw. eine scharfe Ecke mit
Hinweis (es bleibt nur Material stehen); an einer Kehle wird mit Meldung
abgelehnt, weil sonst Material der Sollkontur abgetragen würde.
- manuelle Konturfeatures für DIN-Freistich / Hinterschnitt am Konturanfang oder -ende
- `Neue Kontur` leert Segmente und Namen für eine neue Kontur (vorhandene Konturen bleiben unverändert)
- `Segment +` legt ein Nullsegment am aktuellen Konturende an
  (absolut: Endpunkt, inkrementell: 0/0); danach das Ziel eintragen

Aktueller Generatorstand für Konturfeatures:

- eine Kontur kann intern als Fertigkontur, Schruppkontur ohne Hinterschnitt und reine Feature-Teilkontur ausgewertet werden
- dieselbe Geometrie wird für Vorschau und G-Code wiederverwendet
- für DIN-Freistiche sind Standarddaten von `M3` bis `M30` hinterlegt
- die Segmentbearbeitung im Panel führt jetzt auch Feature-Felder für `DIN-Freistich`, `Gewindegroesse`, `Norm`, `Innen/Aussen` und `Start/Ende`

Grafische Punktbearbeitung, Raster und Fang (Vorschau-Leiste):

- `Raster` zeigt ein Raster im Werkstückkoordinatensystem: Linien liegen bei
  Vielfachen der Rasterweite (Z in mm, X als Durchmesser - Weite 0,5 heißt
  Ø20,0 / Ø20,5 / Ø21,0) und bewegen sich bei Zoom und Verschieben mit dem
  Werkstück. Beim starken Herauszoomen wird die Anzeige vergröbert.
- `Punkte bearbeiten` (nur im Kontur-Reiter): Klick in die Vorschau hängt
  einen Punkt als neues Segment an, Ziehen verschiebt den Startpunkt oder
  einen Segment-Endpunkt; oben rechts steht die Mausposition (X Ø, Z).
  Ansicht verschieben dann mit mittlerer oder rechter Maustaste. Geschrieben
  wird in die Kontur-Tabelle bzw. den Startpunkt (absolut oder inkrementell;
  inkrementell bleibt der folgende Punkt an seiner Stelle), danach wie bei
  einer Tabelleneingabe. Fasen, Radien und Features der Zeilen bleiben.
- `Fang` legt gesetzte und gezogene Punkte auf die Rasterweite (`Rasterweite`,
  0,01 bis 5 mm, eine Weite für X und Z). Vorhandene Konturen werden beim
  Einschalten oder Laden nicht verändert - nur Klick oder Ziehen setzt
  Koordinaten.
- Raster, Fang, Rasterweite und Bearbeitungsmodus sind Bedieneinstellungen
  des Rechners, nicht Teil des Programms (.lse).
- Alle Angaben (Geometrie, Raster, Skala, Mausposition, Fang) verwenden
  dieselbe Abbildung Werkstück <-> Bildschirm: ein Punkt bei Ø20 / Z-30
  bleibt bei jedem Zoom/Pan Ø20 / Z-30.

## Reiter "Abspanen"

Hier wird eine zuvor definierte Kontur bearbeitet:

- Auswahl der Kontur über ihren Namen
- innen oder außen
- Schruppen, Schlichten oder Schruppen + Schlichten
- Werkzeug
- Zustellung, Vorschub und Drehzahl (Zustellung: beim Längsschruppen am
  Durchmesser - radial die Hälfte -, beim Planschruppen axial in Z)
- die Zustellung ist die größte zulässige: LES teilt die Abnahme in
  gleich große Schnitte (10 mm mit höchstens 3 mm: 4 x 2,5 statt
  3/3/3/1). Zusätzlich liegen Schnittebenen auf den Kanten der Kontur:
  längs auf den Durchmessern zylindrischer Abschnitte, plan auf den
  Z-Lagen von Planflächen/Schultern (jeweils mit Aufmaß). Dazwischen wird
  jeder Teilbereich für sich gleichmäßig geteilt; so bleibt über
  Absätzen und vor Schultern nur das Aufmaß. Eine Kante näher als 20 %
  der Zustellung an einer anderen Grenze bekommt keine eigene Ebene (kein
  unnötig dünner Schnitt). Gilt für das zeilenweise Längs- und
  Planschruppen; G71/G72 teilt LinuxCNC selbst (dort keine Ausrichtung)
- Nachziehen an der Kontur: mit Werkzeugwinkeln I/J in der
  Werkzeugtabelle folgt jeder Schruppzug am Ende der Kontur bis zur vorigen
  Ebene (längs) bzw. bis zur Bandgrenze (plan), sodass an Schrägen und
  Radien ein gleichmäßiges Aufmaß bleibt. Nur wenn die Platte entlang
  der Schruppkontur frei bleibt und die Bewegung außerhalb des Keils
  zwischen den Schneidkanten liegt - beides mit demselben Freiwinkel von
  1 Grad wie alle Plattenprüfungen; nie unter das Aufmaß; ohne I/J wie
  bisher (Treppenstufen)
- Schneidenradiuskorrektur beim Schlichten: die Seite (G41.1/G42.1) richtet
  sich nach der Fahrtrichtung - vorn nach hinten außen G42.1, innen
  G41.1, hinten nach vorn umgekehrt. Außen wird die Korrektur vor dem
  Rückzug abgewählt, der Rückzug geht zuerst radial über das Rohteil
- Konturende/-anfang unter Material (außen, futterseitiges Ende, Kontur
  vorher geschruppt oder geschlichtet; die Stirnseite bleibt Sache des
  Planens): endet die Schlichtkontur vor noch vorhandenem Material
  (z. B. Rohteil hinter dem Konturende vor dem Abstich), wird das Ende als
  Planfläche bis zum Materialdurchmesser weitergefahren und erst dann
  abgewählt und herausgefahren - kein Eilgang mit Eingriff, keine
  Schneidenkreis-Kerbe in der Rohteilstirn. Rückwärts (Konturanfang
  hinten unter Material) fährt das Werkzeug vor der Stirn auf den
  Materialdurchmesser und plant bis zum Konturanfang herunter, statt die
  fertige Kante bei der Korrektur-Anfahrt zu kerben
- `Eintauchvorschub` (bei "Hinterschnitt erlauben" bzw. Freistich "Voll in
  Kontur", ebenso beim Vorräumen im Schlichtstep): eigener Vorschub nur für das Eintauchen in den Hinterschnitt
  (radial und die Flanke abwärts); waagerechte Stücke und der
  Längsschnitt laufen mit dem Vorschub, der Rückzug im Eilgang. Kleiner
  oder größer als der Vorschub zulässig. Ältere Programme bekommen
  beim Laden den bisher wirksamen Wert (= Vorschub), ihr Eintauchen bleibt
  also gleich; ihre Schruppwege ändern sich dennoch durch die
  gleichmäßige Aufteilung und (mit I/J) das Nachziehen

Für Hinterschnitte und Freistiche im Abspanen-Schritt gibt es vier Strategien, die
der Hinterschnitt-Modus wählt:

- ignorieren (der Freistich wird nicht gedreht)
- nur beim Schlichten fahren (Schruppen ohne Freistich, Schlichten mit;
  das Schlichten räumt den Freistich zuerst vor, siehe "Vorräumen beim
  Schlichten")
- separat schruppen (eigener Durchgang mit wählbarem Werkzeug; danach
  schlichtet wieder das Werkzeug des Steps)
- voll in der Kontur: der Freistich wird im Schruppen desselben Steps mit
  ausgeräumt (wie ein Hinterschnitt, siehe unten), das Schlichten nimmt nur
  noch das Aufmaß. Voraussetzung: Werkzeugwinkel I/J in der
  Werkzeugtabelle und eine Platte, die in die Freistichflanke passt. Sonst
  bleibt der Freistich beim Schruppen stehen (der G-Code vermerkt den
  Grund) und das Schlichten räumt ihn vor. Keine G71/G72-Zyklen.

Der manuelle Freistich am Kontursegment (Konturmerkmal "DIN-Freistich") ist
keine fünfte Strategie, sondern Teil der Fertigkontur: derselbe geprüfte
DIN-76-1-Freistich wie beim Gewinde (Flanke 30 Grad, Bogen). Das Segment ist
die Gewindeoberfläche, die Stirn liegt an der Schulter; die Form (Spalte
"Form") ist Normal oder Kurz und wird nie geraten. Fehlt die Wahl, passt der
Durchmesser nicht, fehlt die Schulter oder steigt die Kontur an der Stirn über
eine Fase, einen Radius oder einen Kegel an, gibt es keine NC-Erzeugung und
eine Meldung mit den Werten. Wie der Freistich gedreht wird, steuert der
Hinterschnitt-Modus des Abspanen-Schritts.

Schneidenlage beim Schruppen: Schruppen, Vorräumen und separater
Freistich fahren ohne Radiuskorrektur - der programmierte Punkt ist die
Schneidenecke. Das ist nur mit einer Schneidenlage sicher, deren
Schneidenkreis ganz auf der vom Material abgewandten Seite liegt: außen
Lage 2, innen Lage 3 (Werkzeugtabelle, Q). Mit anderer Lage und Radius > 0
lehnt LES ab, weil der Schneidenkreis sonst ins Teil oder in stehendes
Material reichen würde (auch bei Eilgang-Rückzügen). Schlichten mit
Radiuskorrektur ist davon nicht betroffen. Planen fährt ebenfalls ohne
Korrektur: der Schneidenkreis muss auf der +Z-Seite liegen (z. B. Lage 2 oder
3), beim Planen auf einen Enddurchmesser über stehendem Material zusätzlich
ganz über dem Steuerpunkt (Lage 2).

Schlichtaufmaß beim Schruppen und Vorräumen: stehen bleibt die
Fertigkontur erweitert um X-Aufmaß (radial) und Z-Aufmaß (nach beiden
Seiten) - an einer Schulter liegt das Z-Aufmaß vor der Wand, an der
Vorderwand eines Hinterschnitts (Material auf der +Z-Seite) dahinter. Kein
Vorräum- oder Schruppweg liegt jenseits der Fertigkontur plus Aufmaß.

Vorräumen beim Schlichten: Hat das Schruppen einen Bereich der
Schlichtkontur nicht erreicht - typisch ein DIN-76-Gewindefreistich bei
Freistich "Ignorieren"/"Nur Schlichten" im Schruppstep oder ein
Schruppwerkzeug, das nicht in die Flanke passt -, fährt der Schlichtschnitt
ihn nicht mehr in voller Tiefe (Beispiel M30: vorher 2,5 mm radial in einem
Zug). LES bestimmt den Materialstand aus den tatsächlich ausgegebenen
Schruppbewegungen derselben Kontur und Seite und räumt diese Bereiche mit
dem Schlichtwerkzeug in mehreren Schnitten bis auf das Schlichtaufmaß des
Schruppsteps vor (längs wie das Längsschruppen, jeder Schnitt radial
angefahren, Flanke mit dem Eintauchvorschub, Nachziehen an der Kontur),
danach genau ein Schlichtschnitt. Einstellung im Abspanen-Reiter beim
Schlichten mit "Hinterschnitt erlauben": `Max. Zustellung Vorräumen`
(Zustellung am Durchmesser wie beim Längsschruppen, radial die Hälfte;
gleichmäßig aufgeteilt, nach Rundung nie größer). Der Eintauchvorschub
gilt dabei unverändert für das Eintauchen. Abgelehnt wird mit Ort und
Durchmessern, wenn "Hinterschnitt erlauben" fehlt, das Schlichtwerkzeug
keine Werkzeugwinkel I/J hat bzw. nicht in die Flanke passt, oder die
Zustellung 0 ist (0 = nicht gesetzt, Vorgabe). Außen und innen gleich.
Auch Vorräum- und Schlichtschnitte zählen zum Materialstand: ein
weiterer Schlicht-Step derselben Kontur räumt Geräumtes nicht erneut vor
und wird dafür nicht abgelehnt. Ohne vorangehendes Schruppen derselben
Kontur ist der Materialstand unbekannt: eine Kontur ohne Hinterschnitt schlichtet wie bisher, ein
Hinterschnitt oder Freistich wird nicht als geräumt angenommen - der
Schlicht-Step wird mit Bereich abgelehnt (vorher in voller Tiefe
geschlichtet).

Hinterschnitte beim Schruppen einzeln: mit "Hinterschnitt erlauben" (bzw.
Freistich "Voll in Kontur") prüft LES jeden Hinterschnitt für sich gegen
die Werkzeugwinkel I/J/Q des Schruppwerkzeugs. Erreichbare werden bis aufs
Schlichtaufmaß geschruppt, nicht erreichbare (Platte passt nicht, keine
I/J, Überhang) werden überbrückt und bleiben stehen - die übrigen
werden trotzdem geschruppt. Je stehenbleibendem Bereich erscheint eine
Meldung mit Werkzeug und Z-Bereich (G-Code-Kopf `WARN`, Kommentar im Step
und in der Vorschau bei "Warnungen im Preview markieren"). Das Schlichten
räumt genau die stehengebliebenen Bereiche vor, je Bereich mit Prüfung
der Schlichtplatte; passt sie nicht, wird mit Bereich und Kantenwinkel
abgelehnt. Was ein Schlicht-Step ablehnen wird (keine I/J, Platte passt
nicht, Option fehlt, Materialstand unbekannt), meldet die Vorschau schon
vorab.

Hinterschnitt: Außenkonturen, die von vorn gesehen kleiner werden (z. B.
vorn dicker Kegel, Hals hinter einem Bund), bzw. Bohrungen, die nach
hinten größer werden, schruppt LES nur mit `Hinterschnitt erlauben`:

- Die Werkzeugtabelle muss für das Werkzeug die Kantenwinkel I und J
  enthalten (LinuxCNC "front/back angle", Grad ab +Z Richtung +X, passend
  zur Schneidenlage Q; z. B. 93-Grad-Halter mit 55-Grad-Platte, Q2: I87
  J32). I und J sind die Richtungen der beiden Schneidkanten von der Spitze
  aus, |I - J| ist der Plattenwinkel; Q ist die Lage der gedachten Spitze.
  Der Plattenkörper muss in den Q-Sektor hineinreichen (Q1-Q4:
  Mittellinie +/- 45 Grad, Q5-Q8: +/- 90 Grad) - die Mittellinie selbst
  muss nicht zwischen I und J liegen. Beispiele: SCLCR/CCMT (95 Grad, 80-Grad-Platte) Q2 I85 J5,
  SDJCR/DCMT (93/55) Q2 I87 J32, SVJCR/VCMT (93/35) Q2 I87 J52, neutral
  SDNCN/DCMT Q6 I117.5 J62.5, innen gespiegelt (z. B. VCMT Q3 I273 J308).
  Die Nebenschneide (Kante zur +Z-Seite) bestimmt, wie steil eine Flanke
  vor der Schneide ansteigen darf: CCMT im 95-Grad-Halter nur 5 Grad - die
  30-Grad-Flanke eines DIN-76-Freistichs braucht mindestens 31 Grad (z. B.
  DCMT oder VCMT). I0 J0 gilt als "nicht angegeben".
- Die Platte muss an jeder Stelle der Kontur frei bleiben: jede abfallende
  Flanke flacher als die hintere Schneidkante, jede Schulter dahinter
  flacher als die vordere (je 1 Grad Freiwinkel). Sonst Ablehnung mit
  Ort und Winkel. Die Kontur darf in Z nicht zurücklaufen.
- Eingeschlossene Bereiche werden so geschruppt: außerhalb des Rohteils
  (innen: auf XRI) bis über den Flankenanfang, radial in die bereits
  geräumte vorige Ebene, die Flanke entlang eintauchen, längs schneiden,
  radial zurück. Planschruppen hebt im Hinterschnitt radial ab.
- Ohne die Option (oder ohne I/J) wird weiterhin abgelehnt, weil jede
  Strategie durch das Fertigteil fahren würde (per LinuxCNC-Interpreter
  nachgewiesen). Die Option schaltet keine Prüfung ab.

Beginnt oder endet die Außenkontur hinter einem größeren Durchmesser
(z. B. Kegel, der hinten auf kleinem Ø endet), fährt LES das Schlichten
dort radial an bzw. radial heraus (in der geräumten Spalte, in Z nur
außerhalb des Rohteils) - nur mit "Hinterschnitt erlauben", I/J und wenn
die Kontur vorher geschruppt wurde ("Schruppen + Schlichten" oder ein
früherer Schruppstep derselben Kontur). Sonst Ablehnung, weil die axiale
An- bzw. Rückfahrt durch das Teil ginge. Liefert die Werkzeugtabelle I/J,
wird der Schlichtweg gegen die Platte geprüft (z. B. senkrecht abfallende
Wand). "Parallel X" (Planschruppen) funktioniert jetzt auch innen. Die Kühlmittelwahl des Abspanen-Reiters wird ausgegeben (vorher
erbte der Step den Zustand des vorigen Steps).

Die Generatorausgabe dokumentiert zusätzlich:

- verwendete Strategie (`G71`, `G72`, move-based)
- Ausgabe-Präferenz (`auto`, Zyklus bevorzugt, ausgeschrieben bevorzugt)
- Aufmaß X/Z
- Fallback-Gründe bei nicht zyklustauglicher Kontur oder Expertenoptionen

Sicherheitsstand für Innen-Abspanen:

- `XRI` ist für Innen-Abspanen verpflichtend; die Innenkontur darf `XRI` nicht
  unterschreiten (siehe Reiter "Programm")
- `XRI` gehört zum bekannten Ausgangs-/Materialzustand: einzelne Schruppebenen
  im noch stehenden Material (z. B. im Bohrerspitzenkegel) dürfen unter `XRI`
  liegen und werden spanend bearbeitet; Eilgänge (auch die kurzen Übergänge
  und der Zyklus-Startpunkt) nur durch nachweislich freien Raum
- interne `G71`/`G72`-Starts liegen 2 x SC in der nachgewiesenen Bohrung, nie auf `X0/Z0`
- Anfahrt und Rückzug verwenden für Innenkonturen `XRI/ZRI`
- Innenwerkzeug mit Schneidkante hinter der Spitze (z. B. neutrale Platte
  I240/J300, oder ohne I/J eine Schneidenlage Q1/Q4/Q5/Q6/Q8 bzw. ohne Q):
  die radiale Querfahrt über die Stirn erfolgt in der freiesten bekannten
  Höhe (Werkzeugwechsel-Z, sonst ZRA), erst auf XRI geht es axial heran -
  ebenso beim Herausfahren zum nächsten Werkzeugwechsel. Die Plattenlänge
  steht nicht in der Werkzeugtabelle: eine `WARN`-Zeile im G-Code nennt die
  Kantenlänge, bis zu der dieser Weg nachweislich frei ist (ohne I/J nur
  den Abstand zur Stirn). Bohrstangen ohne Kante hinter der Spitze (z. B.
  I273/J308, Q3 ohne I/J) fahren unverändert 2 mm vor der Stirn quer.
- Außenwerkzeug mit Schneidkante hinter der Spitze (Schneidenlage Q1/Q4/Q5/
  Q6/Q8 ohne I/J, oder I/J mit Kante zur -Z-Seite): ohne gültiges I/J fahren
  die Bahnen nach jedem Schnitt auf die Rückzugsebene (keine kurzen
  Übergänge SC vor der Stirn, kein G71-Zyklus). Eine `WARN`-Zeile im
  G-Code nennt die Kantenlänge, bis zu der die Eilgänge des Steps gegen das
  Restmaterial nachweislich frei sind; die Plattenlänge steht nicht in der
  Werkzeugtabelle. Steigende Kanten (z. B. SSBCR I105/J15, Halter 95 Grad) und
  Werkzeuge ohne Kante hinter der Spitze bleiben unverändert und ohne Warnung;
  Werkzeuge ohne eingetragene Schneidenlage und ohne I/J werden außen nicht
  bewertet.
- der Schlicht-Einfahrweg für aktive Schneidenradiuskorrektur wird so erzeugt, dass LinuxCNC die Kompensation sauber annehmen kann

Die UI bietet dafür jetzt auch direkte Bedienfelder für:

- Hinterschnitt-Modus
- Ausgabe-Präferenz
- separates Hinterschnitt-Werkzeug samt Vorschub und Drehzahl
- Optionalstop vor separatem Hinterschnitt
- alle sicherheitsrelevanten Expertenfelder sind über zentrale Tooltips dokumentiert

## Reiter "Gewinde"

Dieser Reiter dient zum Gewindeschneiden:

- Innen- oder Außengewinde
- Werkzeugauswahl
- vollständige G76-Parameter
- Presets für metrische Gewinde und Trapezgewinde
- `Anlaufweg`: G76 beginnt jeden Zug um diesen Weg vor `Gewindestart Z`
  (gegen die Schnittrichtung), damit die Z-Achse bis zum Gewindeanfang auf
  Gewindevorschub kommen kann. LES prüft nur den geometrisch freien Weg:
  Gewindestart und G76-Start müssen beide im Freien liegen (vor der
  Stirnseite, im Freistich oder Einstich), und die Werkzeugdaten der Tabelle
  dürfen nicht verletzt werden. Ob der Gewindeanfang tatsächlich voll
  ausgebildet ist, hängt von der Spindelsynchronisation, der konfigurierten
  Achsgeschwindigkeit und -beschleunigung und der tatsächlichen
  Maschinenbewegung ab; das kann LES nicht zusichern. Richtwert: einige
  Steigungen, bei hoher Drehzahl oder geringer Z-Beschleunigung mehr; ein
  praktischer Bearbeitungsversuch ist aussagekräftiger als eine Rechnung.
- `Gewinde-Einlauf/-Auslauf schraeg`: G76-Taper (E/L) ab Gewindestart bzw.
  vor dem Gewindeende; der schräge Einlauf und der Anlaufweg schließen
  sich aus

Der Generator prüft zusätzlich auf fachlich unplausible `G76`-Parameter.

Prüfung der G76-Bewegungen: LES rechnet alle Durchgänge wie der
LinuxCNC-Interpreter nach (auch die Verschiebung durch den Zustellwinkel) und
prüft Zustellung, Rückfahrt und Anfahrt mit der Schneide, die sich aus den
Werten I, J, Q und D der Werkzeugtabelle nachweisen lässt, gegen das noch
stehende Material. Liegt der Start zu nah am oder im Material, wird gesperrt;
LES sucht den kleinsten längeren, nachgeprüften Anlaufweg und bietet ihn
zur Übernahme an. Das Gewindeende an einer Schulter wird ebenfalls geprüft;
ist die Schneide nicht bestimmbar, steht ein Hinweis im Programm. Plattenteile
außerhalb der Tabellenwerte und der Halter liegen in Ihrer Verantwortung.

DIN-76-1-Freistich am Gewinde: Im Gewinde-Schritt wählen Sie `Kein Freistich`,
`Normal` oder `Kurz`. LES bestimmt daraus die Form (außen Normal = Form A,
Kurz = Form B; innen Normal = Form C, Kurz = Form D) und berechnet Länge, Grund,
Radien und den Flankenwinkel von 30 Grad aus Gewindedurchmesser und Steigung
(nur metrische ISO-Gewinde, nur die in der Norm genannten Steigungen). Vorschau,
Schruppen, Schlichten und Konturunterprogramm verwenden dieselbe Kontur.

- Die Stirn des Freistichs ist die Schulter der Werkstückkontur. Das G76-Ende
  bleibt Ihre Eingabe; es wird geprüft und muss im Freistichbereich liegen.
- Bauraumprüfung: LES vergleicht die DIN-Kontur mit der Werkstückkontur. Bei
  Platzmangel nennt die Meldung Art und Position des Konflikts, benötigten und
  verfügbaren Platz und, wenn möglich, nachgeprüfte Vorschläge (kurze Form,
  Gewindelänge ändern, tatsächliche Bohrung). Ohne Ihre Zustimmung wird nichts
  geändert; nach der Übernahme wird erneut vollständig geprüft.
- Innen gilt das Normmaß D1 (ISO 724); weicht die Bohrung ab, bietet LES
  "tatsächliche Bohrung" als ausdrückliche Entscheidung an (zwischen D1 und
  D1 + Toleranz 6H).
- Der Freistich wird von einem Abspan-Schritt der Kontur gedreht
  (Hinterschnitt-Modus "Separat schruppen" oder "Voll in Kontur"). Dreht ihn
  keiner, wird abgelehnt, weil das Gewinde den Freistich als Auslauf braucht.
- Ungültige Freistichgeometrie (Gewinde hinter der Stirn, Gewindeende vor dem
  Freistich, keine senkrechte Planschulter) sperrt ohne Freigabemöglichkeit; die
  Programmprüfung zeigt es vorab. Ist die Kontur im Freistichbereich nicht sicher
  prüfbar, entsteht kein NC-Code.

Reiter "Freistich": eigener Schritt für einen DIN-76-1-Freistich ohne Gewinde
(außen/innen, Normal/Kurz, Gewindedurchmesser, Steigung, Z der Stirn und Seite
des Gewindes). Die Zeile "Berechnet (DIN 76-1)" zeigt Form, Länge, Grund und
Tiefe in der aktiven Sprache. Der Schritt selbst bewegt nichts; gedreht wird der
Freistich von den Abspan-Schritten. Wird er von keinem gedreht oder passt er zu
keiner Kontur, lehnt LES die Erzeugung mit einer Meldung ab.

Preset-Stand:

- metrische Gewinde-Presets zentral verfügbar bis `M30`
- Trapezgewinde-Presets zentral verfügbar
- DIN-Freistich-/Hinterschnitt-Daten zentral verfügbar bis `M30`

Gewinde-Stand:
- Linksgewinde laufen von `Gewindestart Z` in Richtung +Z: den Start am
  hinteren Gewindeende eintragen. Ein Gewinde, das das Rohteil nicht
  mindestens eine Steigung lang überdeckt, wird abgelehnt.
- G76 stellt bei jedem Schnitt am Gewindestart im Eilgang bis zur
  Schnitttiefe zu. Der Start muss deshalb vor der Stirnseite liegen oder
  dort muss Freiraum bestehen: ein Konturabschnitt bzw. Freistich
  außerhalb der Gewindetiefe oder ein Einstich derselben Seite, dessen
  Nutgrund die Gewindetiefe erreicht. Sonst wird das Gewinde abgelehnt.
  Linksgewinde (Start hinten) brauchen daher in der Regel einen Einstich
  am Start; der DIN-Freistich liegt an der Schulter am Gewindeende.
- Ein am Gewinde gewählter DIN-Freistich muss in mindestens einem
  Abspan-Step der Kontur tatsächlich gedreht werden; tut das keiner der
  zugeordneten Steps (z. B. überall Hinterschnitt-Modus "Ignorieren" oder
  nur ein reiner Schruppstep mit "Nur Schlichten"), lehnt LES ab.
- Innengewinde: eine Kern-/Vorbereitungsbohrung mit mindestens dem
  Kerndurchmesser D1 (metrisch D - 1,082532 x P) ist der reguläre
  Ausgangszustand - der Start gilt als frei, wenn die VORHERIGEN Steps
  (Rohr XI, Bohren, Innen-Schruppen/-Schlichten) dort mindestens D1
  hinterlassen haben. Abgelehnt wird eine zu kleine Bohrung, keine
  Bohrung, ein Schruppstand mit Aufmaß unter D1 und eine Innenkontur, die
  erst nach dem Gewinde gedreht wird. Eine Bohrung auf Nenn-Ø ist keine
  Gewindevorbereitung (Warnung zum Gewindeprofil, DIN-Freistich abgelehnt).
  Das Innengewinde wird vom Kern-Ø nach außen (X+) bis zum Nenn-Ø
  geschnitten; die Vorschau zeigt dasselbe Band. Ist die bekannte Bohrung
  über die ganze Gewindelänge schon auf dem Nenn-Ø offen, lehnt LES ab
  (kein Material für das Gewinde). Über die ganze Gewindelänge muss sie
  außerdem mindestens bis zum Startdurchmesser des Gewindezyklus offen sein
  (M12x1,75: Ø9,32) - dort fährt der Zyklus nach jedem Zug im Eilgang
  zurück; eine kleinere Bohrung oder der Spitzenkegel einer zu kurzen
  Bohrung wird abgelehnt. Ohne bekannten Materialstand keine Ablehnung.
- separates Feld `Gewindestart Z`
- separate Auswahl für Rechts- und Linksgewinde
- `XRI`-Pflicht und Plausibilitätsprüfung für Innengewinde
- Innengewinde werden abgewiesen, sobald Gewinde- oder Anfahrdurchmesser kleiner
  als `XRI` wären; `XRI` begrenzt die programmierte Geometrie und ist kein
  Nachweis des tatsächlich freien Raums
- Vorschau und Generator für:
  - Außengewinde rechts
  - Außengewinde links
  - Innengewinde rechts
  - Innengewinde links

## Reiter "Einstich / Abstich"

Hier werden Einstiche und Abstiche definiert:

- klare Betriebsart `Einstich` oder `Abstich`
- innen oder außen
- Abstich: `Ausgangsdurchmesser X0`,
  `Fertigteilkante Z0` (die Stechbreite liegt immer auf der Futterseite -
  die Schneidenbreite ändert die Fertigteillänge nicht), `Enddurchmesser
  X2` (0 = bis Mitte; > 0 z. B. Bohrungsdurchmesser). Tiefe und Bezugspunkt
  gibt es im Abstich-Modus nicht.
- Abstich-Endphase: ab `Reduzier-Durchmesser X1` fährt LES mit
  `Reduzierter Vorschub FR` (0 = Stechvorschub) und fester Drehzahl
  `Reduzierte Drehzahl SR` (`G97`); ohne SR bei G96 die Drehzahl aus Vc bei
  X1 (begrenzt durch die Maximaldrehzahl), bei G97 die eingestellte
  Drehzahl. Die Endphase beginnt eine Zustellung vor X1 im bereits
  geschnittenen Bereich. X1 = 0 oder X1 <= X2: keine Endphase.
- Abstich-Steps aus älteren Programmen werden beim Laden auf
  Fertigteilkante/Enddurchmesser umgerechnet, der Werkzeugweg bleibt gleich.
- Bohren: die Bohrtiefe ist die Position der Bohrerspitze. Der volle
  Durchmesser reicht bis Tiefe + Spitzenlänge (118 Grad, etwa 0,3 x Ø);
  nur so weit gelten spätere Innenbearbeitungen dort als frei, darunter der
  Kegel. Für eine zylindrische Bohrung bis Z entsprechend tiefer bohren.
  Gewindebohren (G84) schafft keinen Freiraum. Das Innenschruppen beginnt
  am nachweislich offenen Ø aller vorherigen Bohrungen und Innen-Steps
  (auch Stufenbohrungen in beliebiger Reihenfolge, im Spitzenkegel
  entsprechend kleiner); ein Bohr-Step ohne Ø zählt dafür nicht.
  Reicht die Innenkontur in den Spitzenkegel (z. B. Bohrung Ø10 bis Spitze
  Z-45, Ausdrehen Ø12 bis Z-44), dreht LES den Kegelrest spanend aus - auch
  enger als XRI: jede Ebene fährt im Eilgang nur so tief, wie ihr Ø
  nachweislich frei ist, schneidet den Rest im Vorschub und zieht im
  eigenen Schnittkanal zurück; das Schlichten fährt auf XRI im Eilgang nur
  bis zur freien Tiefe. Danach gilt der ausgedrehte Zylinder als frei.
  Besteht über die Tiefe gar keine Öffnung (Vollmaterial hinter einer zu
  kurzen Bohrung), wird weiter abgelehnt. Schaft- und Schneidenlänge
  kennt die Werkzeugtabelle nicht - eine Schaftkollision wird nicht geprüft.
- Gewindebohren (G84): im Feld Vorschub steht die Gewindesteigung (mm/U;
  LES arbeitet mit Vorschub pro Umdrehung, der Zyklus ist nicht
  spindelsynchron - Ausgleichsfutter). Die Tiefe ist das Ende des
  Gewindebohrers. Ist der Materialstand bekannt, muss vorher ein Kernloch
  bis über diese Tiefe hinaus gebohrt sein; den richtigen Kernloch-Ø
  prüft LES nicht. Linksgewinde (G74) wird nicht angeboten.
- Abspanzyklen G71 (längs) und G72 (plan), außen und innen (Ausgabe
  "auto"/"Zyklus bevorzugen"): LES legt das Zyklusprofil selbst in die von
  LinuxCNC verlangte Richtung (G71 von vorn nach hinten, G72 außen von
  außen nach innen, innen von der Bohrung nach außen) und verlängert es
  bis zum Startpunkt - G71 vorn bis SC vor die Materialstirn, G72 hinten bis
  2 x SC über das Rohteil bzw. in die Bohrung. Damit beginnen alle Bahnen
  des Zyklus vor dem Material (auch mit Planaufmaß vor der Kontur); vorher
  fuhr G71 dort im Eilgang ins Planaufmaß. Startpunkt außen 2 x SC über
  dem Rohteil, innen 2 x SC innerhalb der über die ganze Tiefe
  nachgewiesenen Bohrung; nach jeder Bahn hebt der Zyklus unter 45 Grad um
  SC ab (R = SC, ohne SC wie bisher 2 mm). Ausgeschrieben wird stattdessen
  (Begründung als Kommentar im G-Code), wenn die Kontur nicht monoton ist,
  das Z-Aufmaß an einer Plan- oder Schrägfläche der Kontur größer wäre
  als das Zyklus-Aufmaß D (= X-Aufmaß/2, LinuxCNC kennt nur ein Aufmaß -
  geprüft je Konturelement), die Schneidplatte laut I/J nicht in den
  Rückwegen des Zyklus frei bleibt (z. B. neutrale Platte) oder innen keine
  freie Bohrung bzw. kein SC nachgewiesen ist. G72 beginnt jedes Band am
  Start-X; Vorbearbeitungen nutzt nur die ausgeschriebene Ausgabe.
- Sicherheitsabstand SC beim Planschruppen: die Bänder werden im Eilgang
  durch die nachweislich freie Säule zugestellt (außen 2 x SC über dem
  Rohteil, innen 2 x SC in der nachgewiesenen Bohrung - auch das erste
  Band); radial fährt das Werkzeug im Eilgang bis SC (radial, in X 2 x SC)
  vor das bekannte Material des Bandes und schneidet von dort im Vorschub.
  Bekannt ist nur, was Rohteil (XA/XI), Bohrungen und vorherige
  Bearbeitungen belegen; ohne Nachweis und bei SC 0 bleibt es beim Vorschub.
- Sicherheitsabstand SC zwischen zwei Schruppbahnen (ausgeschrieben, Längs
  und Plan, außen und innen): nach jeder Bahn hebt das Werkzeug schräg um
  SC von der eben geschnittenen Fläche ab (Längs außen Ø +2 x SC und
  Z +SC, innen Ø -2 x SC und Z +SC; Plan entsprechend) - geht das nicht
  nachweisbar frei, gerade (radial bzw. axial) -, fährt im eben
  geschnittenen Kanal bzw. in der freien Bohrung SC vor das Material (Plan:
  2 x SC über bzw. unter das noch stehende Material) und von dort zur
  nächsten Bahn; die erste Längsbahn fährt im Eilgang bis SC vor die
  Stirn. XRA/ZRA bzw. XRI/ZRI nur vor der ersten und nach der letzten Bahn.
  Jede Teilstrecke wird ganz gegen den Materialstand, die eigenen Schnitte
  und (mit I/J) die Schneidkanten geprüft; was nicht nachweisbar frei ist,
  fährt wie bisher über die Rückzugsebenen (bei SC 0 immer).
- Sicherheitsabstand SC (Programmkopf): der Zyklus beginnt SC vor X0
  (Stirneinstich: vor Z0); von dort geht es im Vorschub. Vorher fuhr jede
  Breitenspalte im Eilgang genau auf X0 und versetzte dort seitlich - bei
  Rohmaß über X0 durchs Material. SC = 0: wie bisher.
- Anfahrdurchmesser gegen Material (außen): liegt "Durchmesser + 2 x SC"
  unter dem Material, das an der Stichstelle noch steht (Rohteil, abzüglich
  dessen, was vorherige Steps dort gedreht/gestochen haben), wird
  abgelehnt - der Eilgang auf den Zyklusstart liefe sonst durchs Material.
  Typisch: Abstich hinter der Kontur mit dem Fertig-Ø statt dem Rohteil-Ø.
  Manuelle Freistiche am Kontursegment setzen automatisch am tatsächlichen
  Materialdurchmesser an
- mit `Rückzug` > 0 fahren weitere Zustellungen im Eilgang bis kurz vor die
  vorige Tiefe (die Nut ist dort in voller Breite ausgeräumt) und erst dann
  im Vorschub
- Einstich, Bezug `Mitte`: die Flanken liegen bei Z +/- Breite/2
- `Werkzeugbreite separat angeben` aus: Werkzeugbreite = Nutbreite (ein
  Einstich); an: die eingetragene Schneidenbreite wird verwendet. Ist die
  Plattenbreite aus der Werkzeugtabelle bekannt (Einstechcode wie MGMN300
  im Kommentar) und weicht sie bei ausgeschalteter Option von der
  Nutbreite ab, wird abgelehnt - eine breitere Platte schnitte in die
  Nutflanken, eine schmalere ließe die Nut zu schmal (gilt auch für den
  Abstich)
- Spanbruch (Amplitude > 0): die Platte pendelt quer in der Nut; die Nut
  muss mindestens Plattenbreite + 2 x Amplitude breit sein (LES hält die
  Pendelbewegung innerhalb der Nutflanken)
- Breiten sind immer Radialmaße der Schneide, auch beim Stirneinstich
- "Stirn - Gegenspindel (Z+)" wird abgelehnt (Gegenspindel nicht verfügbar)

Der Groove-/Abstich-Zyklus wird generatorseitig jetzt so ausgegeben, dass LinuxCNC erst das Hauptprogramm ausführt und die O-Subroutinen erst später definiert werden. Damit läuft der Zyklus nicht mehr versehentlich in die Makrobibliothek hinein.

## Reiter "Bohren"

Der Bohr-Reiter ist bewusst einfach gehalten:

- Werkzeug auswählen
- Bohren (G81), Bohren mit Verweilzeit (G82)
- Tieflochbohren mit vollem Rückzug (G83)
- Spanbruchbohren mit teilweisem Rückzug (G73)
- Gewindebohren (G84, Voraussetzungen siehe unten)

**Gewindebohren (G84).** LES gibt den LinuxCNC-Zyklus G84 mit Vorschub pro
Umdrehung aus; im Feld "Gewindesteigung" steht die Steigung des Gewindes. Der
Zyklus läuft **ohne Spindelsynchronisation** (kein starres Gewindebohren, kein
G33.1): Die Steigung wird nur über den Vorschub vorgegeben, die Spindel kehrt am
Grund die Drehrichtung um. Dafür ist ein Gewindebohrer-Futter mit
Längenausgleich erforderlich. Die Tiefe ist das Ende des Gewindebohrers; ist der
Materialstand bekannt, muss vorher ein Kernloch bis über diese Tiefe hinaus
gebohrt sein (der richtige Kernloch-Durchmesser wird nicht geprüft). Ob
Drehrichtungsumkehr und Vorschub zu Ihrer Spindel passen, muss an der Maschine
geprüft werden.

## Reiter "Keilnut"

Die Keilnut-Bearbeitung ist vorbereitet, aber **derzeit nicht verfügbar**: Der
Reiter ist ausgeblendet, ein neuer Keilnut-Schritt lässt sich nicht anlegen und
es gibt keine G-Code-Erzeugung. Es gibt weder Keilnutstoßen noch Keilnuträumen
noch eine andere Bearbeitungsstrategie, und C-Achsen-Bearbeitung wird nicht
unterstützt. Ein in einem älteren Projekt vorhandener Keilnut-Schritt bleibt
erhalten und lässt sich löschen; die Erzeugung eines Programms mit einem solchen
Schritt wird mit einer Meldung abgebrochen, die Step-Liste kennzeichnet ihn mit
"noch ohne G-Code".

Im Programm sind nur Daten und Verwaltung vorhanden:

- Werkzeugauswahl
- Startwinkel und Winkelversatz für Wiederholungen (Abstand der Nutmitten von
  Wiederholung zu Wiederholung, Winkel in Grad)
- Die Eingaben werden mit dem Programm gespeichert und beim Laden wieder in die
  Felder geschrieben; Änderungen wirken auf Vorschau, Step-Datei und
  Programmspeicherung.

## Werkzeug-Piktogramme

Die fünf Werkzeug-Vorschaufelder zeigen Piktogramme aus den vorhandenen
Werkzeugdaten: Schneidkanten I/J, Schneidenlage Q und Radius R = D/2.
Aufnahmen und Bohrer werden schematisch dargestellt; fehlende oder nicht
plausible Winkeldaten werden als unbekannt gekennzeichnet. Die Bilder sind
keine maßstäbliche Werkzeughülle und kein Kollisionsnachweis.

Die Piktogrammachsen zeigen +Z nach rechts und +X nach oben, wie die
Panel-Vorschau. Dies entspricht der AXIS-Rückwerkzeugansicht; die normale
AXIS-Frontwerkzeugansicht ist in X gespiegelt. Die Kantenwinkel beziehen
sich auf dieselben Werkzeugkoordinaten, nicht auf die jeweilige Kamera.

## Werkzeugwechsel und LinuxCNC

Lathe EasyStep trennt jetzt sauber zwischen Generatorverhalten und Maschinenlogik:

- `Werkstückkoordinaten` erzeugen normale `G0 X.. Z..`-Bewegungen
- `Maschinenkoordinaten` erzeugen explizit `G53 G0 X.. Z..`
- der Generator fügt nach `T.. M6` kein zusätzliches `G0 X0 Z0` ein
- nach jedem `T.. M6` gibt der Generator zusätzlich `G43 H..` aus, um den
  Werkzeugoffset aus der Tooltable tatsächlich zu aktivieren (laut
  LinuxCNC-Dokumentation aktiviert `Tn M6` allein noch keinen Offset)
- im Modus `LES` (Standard) fährt LES vor `T.. M6` selbst den definierten
  Werkzeugwechselpunkt (`XT`/`ZT`) an; im Modus `LinuxCNC/Maschine`
  übernimmt das vollständig die LinuxCNC-Konfiguration - LES erzeugt in
  diesem Fall nur noch die sicheren Rückzüge und `T.. M6`/`G43`

Vor dem Einsatz an einer realen Maschine muss deshalb immer sowohl der erzeugte G-Code als auch die konkrete `M6`-/Toolchange-Konfiguration der LinuxCNC-Installation geprüft werden.

## Vorschau und Schnittansicht

Die Vorschau besteht derzeit aus einer Seitenansicht des Werkstücks und einer
zusätzlichen Vorderansicht für einen frei wählbaren Z-Schnitt.

**Umfang der Vorschau:** Die Vorschau stellt Werkstück, Rohteil und den geometrischen Bearbeitungsweg der Schritte dar. Sie ist keine vollständige G-Code-Simulation: Sie zeigt weder jede einzelne Bewegung der erzeugten NC-Datei (Eilgang und Vorschub getrennt, Zyklusbahnen von G71/G72/G76) noch einen fortschreitenden Materialabtrag. Den erzeugten G-Code als Werkzeugweg zeigt nur die Hauptansicht von QtDragon-Lathe (Backplot). Eine integrierte Darstellung und Simulation des erzeugten G-Codes ist ein langfristiges Ziel und kein Bestandteil des aktuellen Funktionsumfangs.

Aktueller Stand:

- die Seitenansicht bleibt sichtbar
- die Vorschau ist aus dem Scrollbereich gelöst und bleibt beim Bearbeiten dauerhaft sichtbar (standalone in breiten Fenstern links oben neben der Schnittansicht, sonst über dem Formular; der Trenner ist verschiebbar)
- die Schnittlage wird in der Seitenansicht farblich markiert
- die Schnittlage kann direkt in der Seitenansicht verschoben werden
- die Vorderansicht wird aus dem gesamten Programm berechnet
- die Vorderansicht nutzt den größten Werkstückdurchmesser als feste Referenz
- die aktuelle Endgeometrie wird in der Vorderansicht zusätzlich flächig hervorgehoben
- Start-, Rückzug- und Futter-Sperrzonenwarnungen werden im erzeugten G-Code dokumentiert; die Vorschau bleibt weiterhin auf Geometrie und Sicherheitsflächen fokussiert
- für Abspanoperationen können Schruppkontur und Freistichbereich jetzt getrennt in der Vorschau hervorgehoben werden
- Sicherheitswarnungen lassen sich optional direkt in der Vorschau einblenden

## Werkzeugwarnungen und Bestätigung

Der Bediener wählt das Werkzeug; LES nutzt die Werte der geladenen Werkzeugtabelle
(I, J, Q, D). Passt ein Werkzeug offensichtlich nicht zur Bearbeitung - z. B.
Schneidenlage für außen bei einer Innenbearbeitung, Platte passt nicht in den
Hinterschnitt, Plattenbreite oder Bohrerdurchmesser weicht von der Eingabe ab,
das Gewindewerkzeug fährt ins Material - oder reichen die Daten für eine Prüfung
nicht aus, erscheint beim Erzeugen **ein** Dialog mit allen Befunden. Mit
"Abbrechen" (Vorgabe) entsteht keine Datei; "Trotzdem erzeugen" erzeugt mit den
unveränderten Werkzeugdaten, und jede bestätigte Warnung steht als Kommentar im
Programmkopf. Die Bestätigung gilt nur für diese Erzeugung.

Hat die Prüfung einen Korrekturwert berechnet (Anlaufweg oder Gewindelänge,
Werkzeugbreite beim Einstich, Bohrdurchmesser), steht er vorbelegt im Dialog.
"Wert prüfen" rechnet die Werkzeugbahn mit dem eingetragenen Wert neu; erzeugt wird
immer mit dem zuletzt geprüften Wert, der danach in den Schritt übernommen wird.
Sperren bleiben, wo NC-Code technisch ungültig wäre (ungültige Parameter,
Werkzeug fehlt in der Tabelle, Futtergrenzen, Wege durch Material, unzulässige
Konturgeometrie). Die Prüfung ersetzt keine Prüfung von Halter und Bohrstange.

## Werkzeugtabelle

Die Werkzeugtabelle wird wie bisher manuell geladen, der zuletzt verwendete
Pfad wird aber gespeichert und beim nächsten Start des Panels automatisch
wieder verwendet. Ohne gespeicherten Pfad (oder wenn er nicht erreichbar
ist) lädt das Panel die Tabelle der laufenden Maschinen-INI
(`[EMCIO]TOOL_TABLE`), sonst `tool.tbl` im Konfigurationsordner; der
gespeicherte Pfad wird dabei nicht überschrieben. Die Tabelle wird nur
gelesen.

- Steht das Werkzeug eines Steps nicht in der geladenen Tabelle, zeigt die
  Auswahl `T07 – nicht in der Werkzeugtabelle`; der Step behält seine Nummer.
- Q ist die Schneidenlage (LinuxCNC), keine Werkzeugart - LES leitet daraus
  keine Werkzeugart-Warnungen mehr ab.
- I und J (front/back angle) sind die Kantenwinkel der Schneidplatte
  (Grad ab +Z Richtung +X). LES nutzt sie nur zur Freiwinkelprüfung
  (Hinterschnitt, Freistich "Voll in Kontur", Schlichten); 0/0 = nicht
  angegeben, dann keine Prüfung und kein Hinterschnitt-Schruppen.
- D ist wie in LinuxCNC der Werkzeugdurchmesser, bei Drehwerkzeugen der
  Schneidendurchmesser: Schneidenradius = D/2, die Radiuskorrektur gibt
  `G41.1/G42.1 D<Tabellen-D> L<Q>` aus. Die Auswahl zeigt `⌀D R(D/2)`.
  Radiusangaben im Kommentar werden nicht ausgewertet. Es gibt keine
  abweichende LES-Deutung und keine Umschaltung.
- Bei Tabellen aus älteren Versionen prüfen, ob D als Radius statt als
  Schneidendurchmesser eingetragen wurde. LinuxCNC erwartet den Durchmesser;
  Werkzeugtabelle und Antastung gemeinsam kontrollieren. Vorhandene
  Programme können nach der Korrektur eine geänderte Radiusangabe melden.

## Programmdaten und Reiterbindung

Die Eingabemasken arbeiten immer gegen die aktuell aktive Operation in der
Step-Liste.

Diese Kopplung gilt auch für den Programmkopf (und für die vorbereiteten,
derzeit nicht verfügbaren Keilnut-Daten), damit geladene Programme
nachvollziehbar editiert werden können.

## Bekannte Einschränkungen

- Das Panel ersetzt kein vollständiges CAM und keine Maschinenabnahme. Vor dem
  Einsatz an der realen Maschine ist eine Prüfung durch den Anwender mit der
  eigenen Werkzeug-, Spannmittel- und Maschinenkonfiguration nötig (Simulation,
  Trockenlauf).
- Die Vorschau ist keine vollständige G-Code-Simulation; im Standalone-Betrieb
  gibt es keine integrierte Darstellung des erzeugten G-Codes (eingebettet zeigt
  die Hauptansicht von QtDragon-Lathe den Werkzeugweg). Eine integrierte
  Darstellung und Simulation ist ein langfristiges Ziel, kein Bestandteil von
  0.9.3.
- Es gibt keine vollständige Kollisionsprüfung von Werkzeughalter, Spannmitteln
  und Maschine. Die Material- und Werkzeuggeometriemodelle sind begrenzt: das
  Rohteil gilt als zentrisch mit konstantem Querschnitt, Werkzeuge sind durch die
  Daten der Werkzeugtabelle beschrieben (keine vollständige Hülle), die
  Aussagekraft der Prüfungen reicht nicht weiter als diese Modelle.
- Fehlen Maschineninformationen oder lassen sie sich nicht zuverlässig ermitteln
  (z. B. der Werkstücknullpunkt G54 im Standalone-Betrieb ohne laufende
  Steuerung, Spindelfähigkeiten, Werkzeugkorrekturen), oder enthält das Programm
  Bewegungen, die sich nicht vollständig bestimmen lassen, entsteht das Programm
  nur als markierter **NC-Entwurf** und wird nicht an LinuxCNC übergeben. Das ist
  kein Fehler des Generators: Bewegungen in parametrierten Unterprogrammen
  (etwa den Einstichzyklen, die ihre Werte als Parameter übergeben) und innerhalb
  bestimmter Zyklen lassen sich nicht in jedem Fall vor der Ausführung auflösen.
  Ein Entwurf ist mit besonderer Sorgfalt in Simulation und Trockenlauf zu
  prüfen.
- Werkzeugtabelle und Kantenwinkel beschreiben nicht die ganze Werkzeughülle.
  Warnungen nennen gegebenenfalls nur die nachweislich freie Kantenlänge.
- Hinterschnitte werden nur bearbeitet, wenn Werkzeugwinkel und erlaubte
  Bearbeitungsstrategie dazu passen. Nicht erreichbare Bereiche werden
  abgelehnt oder bleiben nach der Schruppbearbeitung stehen.
- Vorräumen beim Schlichten setzt eine passende vorausgehende oder kombinierte
  Schruppbearbeitung voraus. Ein Restmaterialabtrag mit mehreren Werkzeugen
  für denselben Hinterschnitt ist nicht automatisch eingerichtet.
- G76 erzeugt seine Zustellungen im LinuxCNC-Interpreter. Gewindestart und
  Anlaufweg müssen zur realen Gewindeplatte und freien Startlage passen. Ein
  vollständig ausgebildetes Gewinde ab Gewindestart ist nicht zugesichert: es
  hängt von Spindelsynchronisation, Achsgeschwindigkeit, Beschleunigung und der
  tatsächlichen Maschinenbewegung ab.
- G84 wird als LinuxCNC-Zyklus ohne Spindelsynchronisation verwendet (kein
  starres Gewindebohren); Gewindesteigung als Vorschub und ein Gewindebohrer-
  Futter mit Längenausgleich vorsehen. Die Spindel kehrt am Grund die
  Drehrichtung um.
- Ein Abstich-Enddurchmesser größer null wird nicht gegen eine vorhandene
  Bohrung geprüft; ein bewusst stehen gelassener Zapfen ist möglich.
- Die Maschinenprüfung ist keine vollständige Simulation aller LinuxCNC-
  Bewegungen und keine Kollisionsprüfung von Halter, Bohrstange oder Maschine.
  Nicht bestimmbare Bewegungen werden benannt und machen das Programm zum
  Entwurf. Gelesene Maschinengrenzen sind konfigurierte Steuerungsgrenzen,
  keine mechanischen Nachweise.
- Für die C-Achse gibt es keine Bearbeitungsstrategie; ein Programm mit C-Wörtern
  wird nur gegen die Maschinengrenzen geprüft. Ob die Wirkung der Grenzen bei
  Winkelumbruch (`WRAPPED_ROTARY`) mit der LinuxCNC-Dokumentation übereinstimmt,
  ist nicht belegt; solche Positionen gelten als nicht prüfbar.
- Der Maschinenabgleich liest INI, HAL-Textdateien und den LinuxCNC-Status. Ob eine
  Spindel-Rückmeldung (Encoder, Index) tatsächlich funktioniert, ist daraus nicht
  nachweisbar.
- Auf kleiner eingebetteter Fläche (etwa 640 x 350 Pixel) ist der Arbeitsbereich
  scrollbar; Aktionsbuttons sind dort teils nur durch Scrollen erreichbar.
- Die Keilnut-Bearbeitung ist nicht verfügbar (Reiter ausgeblendet).
- Der Werkstücknullpunkt wird nur für G54 aus der Steuerung gelesen; G55 bis
  G59.3 lassen sich zwar ausgeben, aber nicht aus der Steuerung lesen.
- DIN-76-1-Freistich: nur metrische ISO-Gewinde und die in der Norm genannten
  Steigungen; die Stirn muss eine senkrechte Planfläche sein.
- Eine Prüfung an einer realen Maschine ist nicht erfolgt. Simulation und
  Interpreter bestätigen die Software, nicht die mechanische Leistung der Maschine.

## English overview

LatheEasyStep is a dialog-driven CAM application for CNC lathes running
LinuxCNC. Machining programs are created step by step, shown geometrically in a
preview and output as G-code. The application preferably runs standalone and can
alternatively be embedded as a QtVCP panel in QtDragon-Lathe. This repository
contains the published source versions, the user documentation and the language
resources (German, English, Spanish). The current version is 0.9.3. The detailed
operating instructions above are in German; the user interface is available in
German, English and Spanish.

**Origin and direction.** LatheEasyStep grew out of the practical need for a
modern, dialog-driven way to create programs for CNC lathes running LinuxCNC:
build typical turning operations step by step, without manual G-code programming
and without a detour through a large external CAD/CAM application. It was
originally developed as an embedded QtVCP panel for QtDragon-Lathe. Because its
scope has grown considerably, it will in future be developed primarily as a
**standalone, dialog-driven CAM application**; standalone is the preferred way
to run it. **Embedding in QtDragon-Lathe remains explicitly supported** and must
stay usable. Both modes share one code base, the same function set, the same
project files and machining strategies, and the same machine-aware program
generation and limit checks. LatheEasyStep is a CAM application with optional
LinuxCNC integration, not a replacement for the machine control.

**Screenshots.** Real, unmodified captures of the running application in an
isolated simulation (1920 × 1080 screen). The German and English captures are
collected in [SCREENSHOTS.md](SCREENSHOTS.md).

[![Standalone main view with machining plan, workpiece preview and form](screenshots/en/01_main.png)](screenshots/en/01_main.png)

**Standalone main view** – preview at the top left, the step list of the machining plan below it, the form of the selected step on the right

Click an image to open the original resolution.

| | |
| --- | --- |
| [![Program tab with stock, work offset and retract planes](screenshots/en/10_program.png)](screenshots/en/10_program.png) | [![Machine profile dialog with machine, user and effective values](screenshots/en/07_machine-profile.png)](screenshots/en/07_machine-profile.png) |
| **Program** – global settings: target machine, work offset, stock, retract and safety planes, tool change point | **Machine profile** – limits of the target machine read from the LinuxCNC configuration, own stricter values, effective values |
| [![Facing tab with rectangular stock and tool path](screenshots/en/11_facing.png)](screenshots/en/11_facing.png) | [![Hexagon stock with longitudinal section and front view](screenshots/en/06_polygon-stock.png)](screenshots/en/06_polygon-stock.png) |
| **Facing** – roughing and finishing of the end face (here on a 40 × 30 rectangular stock) | **Polygon stock** – hexagon (across flats 36) with longitudinal section and front view |
| [![Contour tab with segment table, radii and chamfers](screenshots/en/02_contour.png)](screenshots/en/02_contour.png) | [![Stock removal tab with section view and front view](screenshots/en/03_stock-removal.png)](screenshots/en/03_stock-removal.png) |
| **Contour** – segment table with radii and chamfers | **Stock removal** – roughing and finishing with section view and front view |
| [![Grooving tab with tool, groove dimensions and preview](screenshots/en/12_grooving.png)](screenshots/en/12_grooving.png) | [![Parting-off tab with parameters and preview](screenshots/en/13_parting-off.png)](screenshots/en/13_parting-off.png) |
| **Grooving** – tool, position, groove dimensions, infeed and chip breaking; the groove is highlighted in the preview | **Parting-off** – separate parting-off operation with reduced feed before the final size |
| [![Threading tab with thread M30 x 3.5 and cutting values](screenshots/en/04_threading.png)](screenshots/en/04_threading.png) | [![Thread step further down with DIN 76 relief groove and spindle mode](screenshots/en/05_thread-relief-groove.png)](screenshots/en/05_thread-relief-groove.png) |
| **Threading** – M30 × 3.5 (G76) with tool selection and cutting values | **Thread with relief groove** – DIN 76-1 relief groove in the thread step, spindle mode |
| [![Relief groove tab as a separate step with the DIN 76-1 form calculated](screenshots/en/15_relief-groove.png)](screenshots/en/15_relief-groove.png) | [![Drilling tab with G73 chip-breaking drilling, tool and preview](screenshots/en/14_drilling.png)](screenshots/en/14_drilling.png) |
| **Relief groove** – separate step: form, length and base diameter according to DIN 76-1 are calculated | **Drilling** – G73 chip-breaking drilling with tool, depth, feed and peck depth |
| [![Panel embedded in the UTILS tab of QtDragon-Lathe](screenshots/en/08_embedded-panel.png)](screenshots/en/08_embedded-panel.png) | [![The generated G-code as a tool path in the QtDragon-Lathe main view](screenshots/en/09_embedded-toolpath.png)](screenshots/en/09_embedded-toolpath.png) |
| **Embedded in QtDragon-Lathe** – the same panel in the "UTILS" tab; step list on the left, preview above the form | **Tool path in QtDragon** – the generated G-code (marked draft) in the QtDragon-Lathe main view |

The captures show version 0.9.3. The preview shows the workpiece and the
geometric machining path; it is not a full G-code simulation.

**Operations.** Facing, contours (chamfers, radii, DIN 76-1 thread relief
grooves), external and internal stock removal (roughing and finishing, G71/G72
cycles or explicit toolpaths, undercuts), threading (G76, external and
internal, right- and left-hand, metric and trapezoidal), grooving and
parting-off, drilling (including G84 tapping with a floating tap holder) and a
separate "Relief groove" tab for DIN 76-1 thread relief grooves. The preview shows the geometric tool path and a section view with
grid and snap (it is not a full G-code simulation; only the QtDragon-Lathe
main view shows the generated G-code as a tool path). Stock shapes: cylinder,
tube (outer and inner diameter), rectangle/square and regular polygon ("N-gon",
for example hexagon, 3 to 99 edges). Manufacturability is checked against the
current material state, not only against the initial stock; for rectangle and
polygon stock the application distinguishes the rotation diameter (enveloping
circle) from the full-material diameter (inscribed circle), rejects finishing
cylindrical faces and external threads in the range between them, and notes the
interrupted cut. There is no minimum wall thickness, and wall values are purely
geometric, not a strength statement. Programs (`.lse`) and single steps
(templates) can be saved, loaded and edited.

**Installation and operation.** Copy the complete release folder to any
location, keep the Python package and the UI and language files together, and
start it standalone with the QTVCP command above; LinuxCNC with QTVCP must be
installed, but the folder does not have to be inside a LinuxCNC configuration
folder (a start from a folder outside was tested), and no running machine
control is needed. For embedding in QtDragon-Lathe, adapt the `EMBED_TAB_*`
entries above to your configuration. Outside a configuration folder the tool
table is not found automatically unless the running INI names it; load it once
with "Load..." (it is only read, never changed). Every QtVCP process started with
the same INI creates a panel instance; a startup lock makes the machine profile
window open in only one of them at start. Windows are never set smaller than
640 × 480 pixels; 1024 × 768 is the smallest tested standalone size, embedded
about 640 × 350 pixels with scroll areas.

**Machine profile.** The panel reads axis, travel, speed, acceleration and
spindle limits from your LinuxCNC configuration (read-only) and lets you set
stricter working limits of your own. Embedded, the active configuration is
used; standalone, you choose the configuration folder. Generated programs are
checked against the effective limits. The checks distinguish three cases:

- A **note** points out something that is possible but worth knowing. Example
  with G96: a maximum speed (D word) above the *machine* limit is only a note,
  because LinuxCNC limits the speed itself.
- A **check that cannot be performed** (unknown limit, unknown work offset,
  parameters in the G-code) is not an approval. The program can then only be
  created as a clearly marked **NC draft**, which is not handed to LinuxCNC
  directly.
- A **limit violation** is a proven value above an effective limit, for
  example a G97 speed above the spindle limit or a G96 maximum above one of your
  *own* working limits. No program is generated, and a confirmation cannot
  override that.

For spindle speed, G96 maximum and feed, a **correction proposal** names step,
field, old and new value, unit and limit; it is applied only after your
consent. Tool data are never changed. Direct handoff to LinuxCNC requires the
status "complete" in the NC header, which means "checked against the limits set
in the configuration", not a statement about the mechanical capability of the
machine.

**Other points.** DIN 76-1 thread relief grooves are generated for metric ISO
threads. Version 0.9.3 keeps project format 7: projects saved with 0.9.2 open
unchanged, and older projects are converted when loading, but projects saved
with 0.9.2 or 0.9.3 cannot be opened by 0.9.1 or older. Projects with
rectangular or polygon stock belong to 0.9.3; 0.9.2 does not know these stock
shapes. Since 0.9.2 the ineffective field "max. speed S1" has been removed (the
speed is limited by the step speed, the G96 maximum and the machine profile),
the "Keyway" tab is hidden, and work offsets G55 to G59.3 are now output as
selected (they were output as G54 before); regenerate programs that use a
work offset other than G54. G84 tapping is not spindle-synchronized (no rigid
tapping, no G33.1): a tap holder with axial compensation is required, and the
spindle reverses at the bottom. Tested with LinuxCNC 2.10.0~pre2 (development
states of December 2026, last `2:2.10.0~pre2+git20261228.1726.e919b4a5e6cc-1`)
in the interpreter and in the simulation; no other version was tested, and no
test on a real machine took place.

**Limits.** Keyway machining is prepared but not available: the tab is hidden
and no G-code is generated (neither slotting nor broaching). C-axis machining
strategies are not supported. There is no full G-code simulation (standalone has
no integrated display of the generated G-code) and no full collision check of
tool holder, workholding, boring bar and machine; tool and material checks use
only the data of the LinuxCNC tool table and a simplified, centred stock model,
so their significance is limited to those models. If machine information is
missing or cannot be determined reliably (for example the G54 work offset when
running standalone without a running control, spindle capabilities, tool
offsets), or if motions cannot be resolved completely (parametrised
subroutines, motions inside some cycles), the program is created only as a
clearly marked **NC draft** that is not handed to LinuxCNC. Safety checks are not
weakened by this. Check the generated G-code, the actual tooling and the
workholding by simulation and dry run before machining; the checks do not replace
your own machine-specific verification. See the German operating instructions
above and the version notes in `CHANGELOG.md`.
