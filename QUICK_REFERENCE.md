# Kurzablauf (Version 0.9.3)

[Deutsch](#kurzablauf-version-093) · [English](#quick-reference-version-093)

Die komplette Bedienung steht in `README.md`, die Änderungen dieser Version in
`CHANGELOG.md`, alle Bilder in `SCREENSHOTS.md`.

## Erstmalige Einrichtung

1. Panel starten, bevorzugt **standalone** im Installationsordner (er muss nicht in
   einer LinuxCNC-Konfiguration liegen):
   `qtvcp -c easystep -u ./lathe_easystep_handler.py ./lathe_easystep.ui`.
   Alternativ eingebettet in QtDragon-Lathe (siehe `README.md`).
2. Beim ersten Start öffnet sich das Fenster **Maschinenprofil** von selbst (bei
   mehreren QtVCP-Prozessen mit derselben INI nur in einem). Später erreichen
   Sie es im Reiter "Programm" über die Zeile **Zielmaschine** und die
   Schaltfläche "Maschinenprofil...".
3. Die Werkzeugtabelle laden und die tatsächlichen Werkzeugdaten kontrollieren
   (die Tabelle wird nur gelesen, nie verändert). Außerhalb einer
   Konfiguration einmal über "Laden..." wählen; die Auswahl wird gemerkt.
4. Fensteraufteilung: in breiten Standalone-Fenstern (ab etwa 1500 Pixel) links
   oben Vorschau und Schnittansicht, darunter die Schrittliste, rechts das
   Formular des gewählten Schritts; sonst Schrittliste links, rechts Vorschau
   über dem Formular. Alle Trenner sind verschiebbar; Größe und Trenner werden
   gespeichert. Das Mausrad scrollt das Formular und ändert nur fokussierte
   Felder.

## Maschinenprofil einrichten

- **Eingebettet in QtDragon:** Es gilt immer die aktive LinuxCNC-Konfiguration. Das
  Profil wird beim ersten Start aus ihr ermittelt; ein anderes kann nicht gewählt
  werden.
- **Standalone:** Wählen Sie mit "Zielmaschine wählen..." den Konfigurationsordner
  Ihrer Maschine (bei mehreren INI-Dateien die passende). Nichts wird automatisch
  gesucht. Ohne Auswahl gibt es keine Zielmaschine; Programme entstehen dann nur als
  Entwurf. Die Maschinenart (Simulation oder reale Maschine) bestätigen Sie
  einmal selbst.
- **Drei Spalten, drei Bedeutungen:** *Maschine* ist der aus der Konfiguration
  gelesene Wert, *Benutzer* Ihr eigener Wert, *Wirksam* der Wert, der tatsächlich
  gilt. Ihr Wert darf enger sein (z. B. 2000 statt 3000 U/min); ein Wert über der
  Maschinengrenze wird rot markiert, hebt die Maschinengrenze aber nicht auf.
- **Unbekannte Werte** zeigt die Tabelle als `?` - nie als 0. Fehlt etwas, das
  Ihre Bearbeitung braucht (z. B. Verfahrbereich oder Spindelgrenze), tragen Sie
  es als eigene Arbeitsgrenze ein. Eine eigene Grenze ist als "nicht
  verifiziert" gekennzeichnet. Bleibt etwas unbekannt, entsteht ein Entwurf.
- **Aktualisieren:** "Neu ermitteln" liest die Konfiguration erneut. Ihre eigenen
  Werte bleiben; neue oder geänderte Maschinenwerte werden gemeldet. Das
  Fenster öffnet sich auch selbst, wenn sich die Konfiguration geändert hat.
- **Wechseln:** Standalone über "Zielmaschine wählen..."; eingebettet ist die
  Maschine fest. Profile lassen sich als JSON exportieren und importieren;
  ein Import überschreibt nie ein vorhandenes Profil.
- **Projekt zuordnen:** "Projekt dieser Maschine zuordnen" speichert nur einen
  Verweis im Projekt. Die Statuszeile zeigt, ob das Projekt zur aktiven Maschine
  passt. Ältere Projekte haben keine Zuordnung. Die Zuordnung ist kein
  Nachweis, dass ein Programm geprüft wurde.

## Programm anlegen

1. Im Programmkopf Rohteil (Zylinder, Rohr, Rechteck/Vierkant oder N-Eck),
   sichere Rückzugsebenen und Werkzeugwechsel-/Endposition festlegen. Bei
   Rechteck und N-Eck zeigt das Formular Rotations- und Vollmaterialdurchmesser;
   die Herstellbarkeit wird gegen den aktuellen Materialzustand geprüft.
2. Konturen und Bearbeitungsschritte anlegen; bei Innenbearbeitung den freien
   Innenraum beachten. Fase 1 = 1 mm radial und 1 mm axial; Fasen älterer
   Projekte heißen "Fase (Maß vor 0.9.1)". Gewindefreistiche wählen Sie als
   Kein, Normal oder Kurz (DIN 76-1); ein eigener Freistich-Schritt hat den
   Reiter "Freistich". Gewindebohren (G84) läuft ohne Spindelsynchronisation und
   braucht ein Gewindebohrer-Futter mit Längenausgleich.
3. Schrittfolge, Vorschau und die Hinweise in der Statuszeile prüfen.
4. Programm speichern. Projekte (Format 7) lassen sich nicht mit 0.9.1 oder
   älter öffnen; Projekte mit Rechteck- oder N-Eck-Rohteil gehören zu 0.9.3 und
   sollten nicht mit 0.9.2 bearbeitet werden.

## Hinweise, Grenzüberschreitungen, Korrekturvorschläge

- **Hinweis:** Etwas ist möglich, aber beachtenswert (z. B. LinuxCNC begrenzt den
  Vorschub selbst). Die Erzeugung läuft weiter.
- **Nicht prüfbar:** Eine Grundlage fehlt (unbekannte Grenze, unbekannter
  Nullpunkt, Parameter im G-Code). Das ist keine Freigabe: es entsteht nur ein
  Entwurf.
- **Grenzüberschreitung:** Ein nachgewiesener Wert liegt über einer wirksamen
  Grenze. Das Programm wird nicht erzeugt; die Meldung nennt Schritt, Wert, Grenze
  und Herkunft. Eine Bestätigung kann das nicht umgehen.
- **Korrekturvorschlag** bei Drehzahl, G96-Maximum und Vorschub: Die Frage nennt
  Schritt, Feld, alten und neuen Wert, Einheit und Grenze. Mit "Ja" wird der
  Vorschlag übernommen und das Programm neu geprüft, mit "Nein" bleibt alles
  unverändert. Der vorgeschlagene Wert ist der Wert, der im G-Code steht. Kann
  kein zulässiger Wert dargestellt werden, gibt es keinen Vorschlag - dann den
  Schritt selbst ändern. Werkzeugdaten werden nie verändert.
- **Korrekturwerte bei Werkzeugwarnungen** (Anlaufweg, Gewindelänge,
  Werkzeugbreite, Bohrdurchmesser): im Dialog vorbelegt; "Wert prüfen" rechnet
  neu, erzeugt wird mit dem zuletzt geprüften Wert.
- **Werkzeugwarnungen** erscheinen als ein Dialog; "Abbrechen" ist die Vorgabe.
  "Trotzdem erzeugen" vermerkt die Warnungen im Programmkopf.

## NC-Entwurf und Übergabe an LinuxCNC

1. "Programm erzeugen" wählen. Fehlt eine Prüfgrundlage, erscheint ein Dialog;
   mit "Als Entwurf erzeugen" entsteht das Programm, mit "Abbrechen" nichts.
2. Der NC-Kopf nennt den Prüfstatus, die Maschine und die offenen Prüfungen.
3. Ein **Entwurf** wird nicht an LinuxCNC übergeben. Für die direkte
   Übergabe muss das Programm den Status "vollständig" haben: ein aktives
   Profil, bekannte Grenzen, Nullpunkt und Werkzeugoffsets sowie keine
   nicht bestimmbare Bewegung. Ändert sich Programm, Profil oder Nullpunkt,
   ist eine frühere Bestätigung ungültig und die Prüfung läuft neu.
4. "Vollständig" heißt: gegen die in der Konfiguration eingestellten Grenzen
   geprüft - keine Aussage über die mechanische Leistung der Maschine. Ein mit
   einem Simulationsprofil geprüftes Programm gilt nicht als für eine reale
   Maschine geprüft.
5. G-Code an der eigenen LinuxCNC-Konfiguration simulieren und vor Bearbeitung
   trocken prüfen. Die Vorschau in LES ist keine vollständige G-Code-Simulation;
   den Werkzeugweg des erzeugten G-Codes zeigt eingebettet die Hauptansicht von
   QtDragon-Lathe.

Warnungen über unbekannte Werkzeugabmessungen sind keine Freigabe für beliebige
Platten-/Halterlängen. LES prüft keine Kollision von Halter, Bohrstange oder
Maschine und erzeugt keine C-Achsen-Bearbeitung. Die Keilnut-Bearbeitung ist
vorbereitet, aber nicht verfügbar (Reiter ausgeblendet, kein G-Code). Ein
NC-Entwurf entsteht auch, wenn Bewegungen in parametrierten Unterprogrammen oder
Zyklen nicht vollständig bestimmbar sind; das ist eine Prüfgrenze, kein
Generatorfehler. Vor dem Einsatz an der realen Maschine bleibt Ihre eigene
Prüfung nötig.

# Quick reference (version 0.9.3)

The complete operating instructions are in `README.md` (German, with an English
overview), the changes of this version in `CHANGELOG.md`, all images in
`SCREENSHOTS.md`.

## First setup

1. Start the panel, preferably **standalone**, from the installation folder (it
   does not have to be inside a LinuxCNC configuration):
   `qtvcp -c easystep -u ./lathe_easystep_handler.py ./lathe_easystep.ui`.
   Alternatively embedded in QtDragon-Lathe (see `README.md`).
2. The **machine profile** window opens by itself on the first start (with
   several QtVCP processes using the same INI, in only one of them). Later, open
   it in the "Program" tab via the "Target machine" row and the "Machine
   profile..." button.
3. Load the tool table and check the real tool data (the table is only read,
   never changed). Outside a configuration, choose it once with "Load..."; the
   choice is remembered.
4. Window layout: in wide standalone windows (from about 1500 pixels) the
   preview and section view are at the top left, the step list below, the form
   of the selected step on the right; otherwise the step list is on the left
   with the preview above the form. All splitters can be moved; size and
   splitters are stored. The mouse wheel scrolls the form and changes only
   focused fields.

## Machine profile

- **Embedded:** the active LinuxCNC configuration applies. **Standalone:** choose
  the configuration folder of your machine with "Choose target machine…";
  nothing is searched automatically. Without a choice there is no target machine
  and programs are created only as a draft.
- *Machine* is the value read from the configuration, *User* your own value (it
  may be stricter), *Effective* the value that applies. Unknown values show as
  `?`, never as 0. Own limits are marked "not verified".
- "Detect again" reads the configuration again; your own values are kept. Profiles
  can be exported and imported as JSON. "Assign project to this machine" stores
  only a reference and is no proof that a program was checked.

## Creating a program

1. In the program header set the stock (cylinder, tube, rectangle/square or
   N-gon), safe retract planes and tool change/end position. For rectangle and
   N-gon the form shows the rotation and full-material diameter; manufacturability
   is checked against the current material state.
2. Create contours and machining steps; thread relief grooves (DIN 76-1) are
   chosen as None, Normal or Short, and a separate relief groove step has its own
   "Relief groove" tab. G84 tapping is not spindle-synchronized and needs a tap
   holder with axial compensation.
3. Check step sequence, preview and the hints in the status line.
4. Save the program. Projects (format 7) cannot be opened by 0.9.1 or older;
   projects with rectangular or N-gon stock belong to 0.9.3 and should not be
   edited with 0.9.2.

## Notes, limit violations, corrections

- **Note:** possible but worth knowing; generation continues. **Cannot be
  checked:** a basis is missing (unknown limit or work offset, parameters in the
  G-code); this is no approval, only a draft is created. **Limit violation:** a
  proven value above an effective limit; no program is generated and a
  confirmation cannot override it.
- A **correction proposal** for speed, G96 maximum and feed names step, field, old
  and new value, unit and limit; it is applied only after your consent. Tool
  data are never changed.
- Tool warnings appear in one dialog; "Cancel" is the default, "Generate anyway"
  records the warnings in the program header.

## NC draft and handoff to LinuxCNC

1. Choose "Generate program". If a basis for checking is missing, a dialog
   appears; "Generate as draft" creates the program, "Cancel" creates nothing.
2. A **draft** is not handed to LinuxCNC. Direct handoff needs the status
   "complete": an active profile, known limits, work offset and tool offsets, and
   no motion that cannot be determined. "Complete" means checked against the limits
   set in the configuration, not a statement about the mechanical capability of
   the machine; a program checked with a simulation profile is not checked for a
   real machine.
3. Simulate the G-code with your own LinuxCNC configuration and dry-run it
   before machining. The preview in LES is not a full G-code simulation; embedded,
   the QtDragon-Lathe main view shows the tool path of the generated G-code.

LES does not check collisions of holder, boring bar or machine and generates no
C-axis machining. Keyway machining is prepared but not available (tab hidden, no
G-code). A draft is also created when motions in parametrised subroutines or
cycles cannot be determined completely; this is a check limit, not a generator
error. Before use on a real machine your own verification remains necessary.
