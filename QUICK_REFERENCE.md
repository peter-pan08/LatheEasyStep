# Kurzablauf

Die komplette Bedienung steht in `README.md`, die Änderungen dieser Version in
`CHANGELOG.md`.

## Erstmalige Einrichtung

1. Panel starten: eingebettet in QtDragon-Lathe oder standalone
   (`qtvcp -c easystep -u ./lathe_easystep_handler.py ./lathe_easystep.ui`).
2. Beim ersten Start öffnet sich das Fenster **Maschinenprofil** von selbst.
   Später erreichen Sie es im Reiter "Programm" über die Zeile **Zielmaschine**
   und die Schaltfläche "Maschinenprofil...".
3. Die Werkzeugtabelle laden und die tatsächlichen Werkzeugdaten kontrollieren
   (die Tabelle wird nur gelesen, nie verändert).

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

1. Im Programmkopf Rohteil, sichere Rückzugsebenen und Werkzeugwechsel-/
   Endposition festlegen.
2. Konturen und Bearbeitungsschritte anlegen; bei Innenbearbeitung den freien
   Innenraum beachten. Fase 1 = 1 mm radial und 1 mm axial; Fasen älterer
   Projekte heißen "Fase (Maß vor 0.9.1)". Gewindefreistiche wählen Sie als
   Kein, Normal oder Kurz (DIN 76-1).
3. Schrittfolge, Vorschau und die Hinweise in der Statuszeile prüfen.
4. Programm speichern. Mit 0.9.2 gespeicherte Projekte lassen sich nicht mehr
   mit 0.9.1 oder älter öffnen.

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
   trocken prüfen.

Warnungen über unbekannte Werkzeugabmessungen sind keine Freigabe für beliebige
Platten-/Halterlängen. LES prüft keine Kollision von Halter, Bohrstange oder
Maschine und erzeugt keine C-Achsen-Bearbeitung. Der Reiter "Keilnut" ist nur
vorbereitet: Keilnutstoßen und Keilnuträumen sind nicht umgesetzt, ein Keilnut-Schritt
erzeugt keinen G-Code.
