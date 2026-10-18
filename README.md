# LatheEasyStep

Konversationelles Drehbank-Panel fuer LinuxCNC: Konturen und Bearbeitungen
anlegen, Werkzeugwege in der Vorschau beurteilen und G-Code erzeugen.

## Entwicklung und Veröffentlichungen

LatheEasyStep wird kontinuierlich weiterentwickelt. Dieses Repository
enthaelt die veroeffentlichten Versionen des Projekts. Neue Versionen werden
nach Abschluss der Entwicklung und Pruefung bereitgestellt. Aenderungen und
neue Funktionen sind in den jeweiligen Versionshinweisen zusammengefasst.
Die interne Entwicklung und die zugehoerigen Testverfahren werden getrennt
vom oeffentlichen Repository verwaltet.

## Voraussetzungen und Installation

Benoetigt werden LinuxCNC mit QTVCP, Python 3 sowie die zur LinuxCNC-
Installation passenden PyQt5-/QtPy-Pakete. Fuer G71/G72 muss der installierte
LinuxCNC-Interpreter diese Drehzyklen unterstuetzen. Die Maschinenkonfiguration
muss die eigene Kinematik, Werkzeugtabelle und sicheren Verfahrgrenzen festlegen.

1. Eine veroeffentlichte Version unter **Releases** oder einen Versionstag
   dieses Repositorys auswaehlen und herunterladen.
2. Den vollstaendigen Projektordner in die eigene LinuxCNC-Konfiguration
   kopieren. `lathe_easystep/`, die Sprachdateien und alle UI-Dateien zusammen
   mit `lathe_easystep.ui` und `lathe_easystep_handler.py` beibehalten.
3. Das Panel mit dem tatsaechlichen Installationspfad in QTVCP einbinden.

Beispiel fuer einen eingebetteten Tab (Pfad und Zielcontainer anpassen):

```ini
EMBED_TAB_NAME=LatheEasyStep
EMBED_TAB_COMMAND=qtvcp -x {XID} -c easystep /PFAD/ZU/LatheEasyStep/lathe_easystep
EMBED_TAB_LOCATION=tabWidget_utilities
```

Standalone im Installationsordner starten:

```sh
qtvcp -c easystep -u ./lathe_easystep_handler.py ./lathe_easystep.ui
```

Deutsch, Englisch und Spanisch werden ueber die mitgelieferten Sprachdateien
unterstuetzt. Die Oberflaeche umfasst Programm, Planen, Kontur, Abspanen,
Gewinde, Einstich/Abstich und Bohren sowie Werkzeugweg- und Schnittansicht. Der
Reiter Keilnut ist vorbereitet, erzeugt aber noch keinen G-Code.

### Update von einer frueheren Version

- Den bisherigen Programmordner sichern und durch den neuen ersetzen; die eigene
  LinuxCNC-Konfiguration und die Werkzeugtabelle bleiben unberuehrt.
- Projekte (`.lse`), Step-Dateien und Vorlagen frueherer Versionen lassen sich
  oeffnen. Ab 0.9.1 gespeicherte Dateien verwenden ein neueres Format und
  koennen von 0.9.0 nicht mehr geoeffnet werden.
- Fasen aus frueheren Projekten behalten ihr bisheriges Mass und erscheinen als
  "Fase (Mass vor 0.9.1)" (siehe Reiter "Kontur").
- Durch Korrekturen im Generator kann sich der erzeugte G-Code alter Projekte
  trotzdem aendern: Kantenradien an Fasen- und Kegeluebergaengen, die frueher
  fehlten, werden jetzt erzeugt; zu grosse Kehlradien werden mit Meldung
  abgelehnt. G-Code nach dem Update neu erzeugen und wie immer vor dem
  Maschinenbetrieb pruefen.

## Sicherheit

Der erzeugte G-Code muss vor Maschinenbetrieb verstanden und mit der eigenen
Werkzeug-/Spannmittelkonfiguration durch Simulation und Trockenlauf geprueft
werden. Warnungen sind zu beachten; sie ersetzen keine vollstaendige
Kollisionspruefung von Platte, Halter, Bohrstange und Maschine.

## Grundsaetzlicher Workflow

Die Bedienung folgt einem festen Ablauf ueber die Reiter. Alle Eingaben wirken
sich direkt auf Vorschau und Step-Verwaltung aus.

## Reiter "Programm"

Hier werden die globalen Programmeinstellungen festgelegt:

- Sicherheitsabstaende und Rueckzugsebenen
- Rueckzugsebenen `XRA`/`ZRA` (aussen) und `XRI`/`ZRI` (innen) sind feste
  Ebenen: mit Haken "absolut" der eingetragene Wert, ohne Haken (Standard)
  ein Abstand zum Bezug - `XA + XRA`, `XI + XRI` (X als Durchmesser),
  `ZA + ZRA`, `ZA + ZRI` (Z innen wie aussen ab der Rohteil-Stirn ZA, nie ab
  ZI). Anfahrt nach dem Werkzeugwechsel, Bearbeitung, Rueckzuege zwischen
  den Schnitten und Vorschau benutzen dieselbe Ebene; sie haengt nicht davon
  ab, wo der vorige Schnitt endete. Beispiel: ZA 1, ZRI 0 inkrementell ->
  Ebene Z1.
- Sicherheitsabstand / Rueckzugsebene Z als Pflichtwert fuer sichere Anfahrten und Generatorvalidierung
- `XRI` als Pflichtwert fuer Innen-Gewinde und Innen-Abspanen; unplausible Innen-Rueckzugswerte werden generatorseitig abgewiesen
- `XRI` ist fuer Innenbearbeitung eine harte Sicherheitsgrenze: wenn ein
  Innengewinde, Inneneinstich oder Innen-Abspanen einen kleineren X-Wert als
  `XRI` anfahren muesste, wird kein G-Code erzeugt
- Rohteilgeometrie
- Nullpunkt und Bezug
- maximale Drehzahlen
- Werkzeugdatenbank
- Maschinenprofil, Spannfutter und Spannart
- `ZB` ist die Backengrenze: von Z0 aus gesehen beginnen dort die
  Spannbacken. Kein Teil eines Aussenwerkzeugs (Steuerpunkt, Schneidenkreis
  auch mit G41.1/G42.1, Einstich-/Abstichplatte, Gewindeprofil mit halber
  Steigung) darf naeher als der Sicherheitsrand des gewaehlten Futters an
  ZB heran (125er Futter: 2,5 mm; ohne Futter-Vorgabe ZB selbst) - sonst
  lehnt LES die Erzeugung ab. Geprueft werden Aussen-Abspanen (Schruppen,
  Schlichten, Freistiche, An-/Abfahrten im Step), Planen, Aussen-/
  Stirneinstich, Abstich und Aussengewinde. Innenbearbeitung (Innenkontur,
  Inneneinstich, Innengewinde, Bohren) faehrt in der Bohrung an den Backen
  vorbei und wird nicht gegen ZB geprueft. `ZB = 0` heisst "nicht gesetzt"
  (keine Pruefung, keine Backenlinie). Die Futter-Vorgabe setzt die
  "No-Go Z Grenze" auf ZB + Sicherheitsrand (bisher ZB - Backentiefe -
  Rand, also erst hinter den Backen); gespeicherte Programme behalten ihren
  Wert, die ZB-Pruefung gilt trotzdem. Die Vorschau zeigt die Backenlinie
  bei ZB, die Sperrzone ab ZB + Rand und markiert nur Aussen-Steps hinter
  dieser Grenze. Halter/Plattenkoerper jenseits der Schneide sind nicht
  bekannt und nicht geprueft.
- explizite Koordinatensystemwahl fuer Werkzeugwechsel- und Parkpositionen (`Werkstueckkoordinaten` oder `Maschinenkoordinaten / G53`)
- Auswahl, wer die Werkzeugwechselposition anfaehrt: `LES` (Standard, wie
  bisher: sicherer Rueckzug, dann `XT`/`ZT`-Wechselpunktfahrt, dann `T.. M6`)
  oder `LinuxCNC/Maschine` (LES erzeugt weiterhin die sicheren Rueckzuege
  und `T.. M6`, faehrt aber keinen eigenen Wechselpunkt an - die Fahrt zur
  Wechselposition liegt dann vollstaendig bei LinuxCNC/der Maschinenkonfiguration)
- separate Auswahl fuer die Position am Programmende, unabhaengig vom
  Werkzeugwechsel: definierte Parkposition X/Z, Werkzeugwechselpunkt `XT`/`ZT`
  (bisheriges Standardverhalten) oder die beim Start des G-Code-Programms
  tatsaechlich vorhandene Position (zur Laufzeit ueber LinuxCNC-
  Interpreterparameter erfasst, nicht die Position zum Zeitpunkt der
  G-Code-Erzeugung); vor der Endpositionierung wird immer zuerst der
  vorhandene sichere Bearbeitungsrueckzug angefahren, nie eine direkte
  Bewegung aus dem Werkstueck heraus

## Reiter "Planen"

Hier wird das Planen der Stirnflaeche definiert:

- zu planender Bereich
- Schruppen, Schlichten oder kombiniert
- optionales Schlichtaufmass
- Kantenform und Kantenmass

Start-X muss mindestens auf dem vorhandenen Material-Ø liegen (Rohteil bzw.
das, was fruehere Steps im Z-Bereich des Planens stehen gelassen haben,
einschliesslich Aufmass). Der Planzyklus stellt jedes Band im Eilgang auf
Start-X zu; laege Start-X im Material, liefe diese Zustellung durchs
Material. LES lehnt den Step dann ab. Ist Schneidenradius und -lage in der
Werkzeugtabelle bekannt, zaehlt zusaetzlich der Ueberstand des
Schneidenkreises in -X (z. B. Lage 3, r 0,8: Start-X mindestens 3,2 mm
ueber dem Material-Ø; Lage 2: kein Zuschlag). Der Sicherheitsabstand SC
wirkt beim Planen nicht - Start-X selbst ist der Anfahrdurchmesser.

## Step-Verwaltung

Links befindet sich die Liste aller Bearbeitungsschritte.

Moeglich sind:

- komplette Programme speichern und wieder laden (`.lse`, enthaelt alle Steps vollstaendig)
- einzelne Steps als wiederverwendbare Vorlage speichern und in beliebige Programme laden (`.step.json`)
- bestehende Programme gezielt aendern und ueber `Aenderungen speichern` in ihre `.lse` (und den verknuepften G-Code) zurueckschreiben

Programm und Step-Vorlagen:

- `Schritt hinzufuegen` uebernimmt den Formularentwurf als Step ins Programm - ohne Dateidialog und ohne eigene Datei.
- `Als Vorlage speichern` schreibt den ausgewaehlten Step bewusst als `.step.json` (Vorlagenbibliothek, z. B. `Planen`, `Welle_abdrehen`, `Bohren`). Eine vorhandene Vorlage wird nur nach Bestaetigung im Speichern-Dialog ueberschrieben.
- `Vorlage laden` fuegt eine `.step.json` als neuen, unabhaengigen Step ins Programm ein; Werkzeug, Vorschub, Drehzahl/CSS, Kuehlung, Strategie usw. kommen aus der Vorlage, danach werden die Masse angepasst.
- Vorlage und Programmschritt sind danach entkoppelt: Aenderungen am Step veraendern die Vorlagendatei nie; dieselbe Vorlage kann mehrfach geladen werden. Eine `.step.json` wird nur durch `Als Vorlage speichern` geschrieben.
- Ein Step braucht keine eigene `.step.json`, um gespeichert zu sein - gespeichert wird das Programm. Kontur-Vorlagen werden abgewiesen, wenn im Programm schon eine Kontur dieses Namens existiert.
- Offene Aenderungen zeigt die Statuszeile (`Ungespeichert: Programm (N Steps geaendert)`, `Aenderungen speichern *`); Erfolg von Speichern, Laden und G-Code-Erzeugung meldet sie ebenfalls - ohne Dialog. Reiter- und Stepwechsel zeigen keinen Hinweisdialog und speichern nichts automatisch.
- `Aenderungen speichern` schreibt das Programm in seine `.lse` und - falls schon einmal erzeugt - den G-Code neu; ohne verknuepfte `.lse` fragt es nach dem Speicherort.
- Dateidialoge starten immer im zuletzt verwendeten Ordner.

Neuen Step anlegen oder bestehenden Step bearbeiten:

- Das Formular gehoert genau dem Step, der in der Step-Liste ausgewaehlt ist. Aenderungen daran werden sofort in diesen Step uebernommen; das Programm gilt dann als ungespeichert.
- Ist kein Step ausgewaehlt, ist das Formular ein Entwurf fuer einen neuen Step; `Schritt hinzufuegen` legt ihn an. Die zuletzt verwendeten Werte bleiben als Vorlage stehen.
- Ein Reiterwechsel waehlt keinen Step aus; nach `Schritt hinzufuegen` und nach `Schritt loeschen` ist ebenfalls kein Step ausgewaehlt. Einen vorhandenen Step bearbeiten: in der Step-Liste anklicken.
- Mehrere Steps desselben Typs sind voneinander unabhaengig; eine Formularaenderung wirkt nur auf den ausgewaehlten Step.
- Konturnamen muessen eindeutig sein (Abspanen waehlt die Kontur ueber den Namen); wird eine ausgewaehlte Kontur umbenannt, ziehen die Abspanen-Steps, die sie verwenden, mit.

## Reiter "Kontur"

In diesem Reiter wird nur Geometrie definiert, keine Bearbeitung.

Unterstuetzt werden:

- nur X
- nur Z
- X und Z kombiniert
- Kanten als Fase oder Radius
- Innen-/Aussenseite pro Radius

Fasenmass: Das Kantenmass einer Fase ist die Schenkellaenge in mm, auf beiden
Seiten gleich. Fase 1 an einer rechtwinkligen Kante = 1 mm radial und 1 mm
axial (1 x 45 Grad, im Durchmesser X 2 mm); an einem Kegel 1 mm entlang Kegel
und Nachbarsegment. Fasen aus Projekten vor 0.9.1 wurden anders berechnet (Fase
1 an der Stirn = 0,5 mm radial x 1 mm axial). Sie bleiben beim Laden unveraendert
und heissen in der Kontur-Tabelle "Fase (Mass vor 0.9.1)"; diese Kantenart wird
nur in solchen Zeilen angeboten. Wird dort "Fase" gewaehlt, gilt das neue Mass.
Passt eine Fase nicht auf die Nachbarsegmente (auch zusammen mit einer
Nachbarkante am selben Segment), wird sie an einer Werkstueckkante gekuerzt und
im G-Code steht ein Hinweis; an einer Kehle wird mit Meldung abgelehnt, weil
eine kleinere Kehlfase Material der Sollkontur abtragen wuerde.

Kantenradien werden tangential an beide Nachbarsegmente gelegt, auch an Fasen
und Kegeln. Passt ein Radius nicht oder ist er kleiner als die NC-Aufloesung,
bekommt eine Werkstueckkante einen kleineren Radius bzw. eine scharfe Ecke mit
Hinweis (es bleibt nur Material stehen); an einer Kehle wird mit Meldung
abgelehnt, weil sonst Material der Sollkontur abgetragen wuerde.
- manuelle Konturfeatures fuer DIN-Freistich / Hinterschnitt am Konturanfang oder -ende
- `Neue Kontur` leert Segmente und Namen fuer eine neue Kontur (vorhandene Konturen bleiben unveraendert)
- `Segment hinzufuegen` legt ein Nullsegment am aktuellen Konturende an
  (absolut: Endpunkt, inkrementell: 0/0); danach das Ziel eintragen

Aktueller Generatorstand fuer Konturfeatures:

- eine Kontur kann intern als Fertigkontur, Schruppkontur ohne Hinterschnitt und reine Feature-Teilkontur ausgewertet werden
- dieselbe Geometrie wird fuer Vorschau und G-Code wiederverwendet
- fuer DIN-Freistiche sind Standarddaten von `M3` bis `M30` hinterlegt
- die Segmentbearbeitung im Panel fuehrt jetzt auch Feature-Felder fuer `DIN-Freistich`, `Gewindegroesse`, `Norm`, `Innen/Aussen` und `Start/Ende`

Grafische Punktbearbeitung, Raster und Fang (Vorschau-Leiste):

- `Raster` zeigt ein Raster im Werkstueckkoordinatensystem: Linien liegen bei
  Vielfachen der Rasterweite (Z in mm, X als Durchmesser - Weite 0,5 heisst
  Ø20,0 / Ø20,5 / Ø21,0) und bewegen sich bei Zoom und Verschieben mit dem
  Werkstueck. Beim starken Herauszoomen wird die Anzeige vergroebert.
- `Punkte bearbeiten` (nur im Kontur-Reiter): Klick in die Vorschau haengt
  einen Punkt als neues Segment an, Ziehen verschiebt den Startpunkt oder
  einen Segment-Endpunkt; oben rechts steht die Mausposition (X Ø, Z).
  Ansicht verschieben dann mit mittlerer oder rechter Maustaste. Geschrieben
  wird in die Kontur-Tabelle bzw. den Startpunkt (absolut oder inkrementell;
  inkrementell bleibt der folgende Punkt an seiner Stelle), danach wie bei
  einer Tabelleneingabe. Fasen, Radien und Features der Zeilen bleiben.
- `Fang` legt gesetzte und gezogene Punkte auf die Rasterweite (`Rasterweite`,
  0,01 bis 5 mm, eine Weite fuer X und Z). Vorhandene Konturen werden beim
  Einschalten oder Laden nicht veraendert - nur Klick oder Ziehen setzt
  Koordinaten.
- Raster, Fang, Rasterweite und Bearbeitungsmodus sind Bedieneinstellungen
  des Rechners, nicht Teil des Programms (.lse).
- Alle Angaben (Geometrie, Raster, Skala, Mausposition, Fang) verwenden
  dieselbe Abbildung Werkstueck <-> Bildschirm: ein Punkt bei Ø20 / Z-30
  bleibt bei jedem Zoom/Pan Ø20 / Z-30.

## Reiter "Abspanen"

Hier wird eine zuvor definierte Kontur bearbeitet:

- Auswahl der Kontur ueber ihren Namen
- innen oder aussen
- Schruppen, Schlichten oder Schruppen + Schlichten
- Werkzeug
- Zustellung, Vorschub und Drehzahl (Zustellung: beim Laengsschruppen am
  Durchmesser - radial die Haelfte -, beim Planschruppen axial in Z)
- die Zustellung ist die groesste zulaessige: LES teilt die Abnahme in
  gleich grosse Schnitte (10 mm mit hoechstens 3 mm: 4 x 2,5 statt
  3/3/3/1). Zusaetzlich liegen Schnittebenen auf den Kanten der Kontur:
  laengs auf den Durchmessern zylindrischer Abschnitte, plan auf den
  Z-Lagen von Planflaechen/Schultern (jeweils mit Aufmass). Dazwischen wird
  jeder Teilbereich fuer sich gleichmaessig geteilt; so bleibt ueber
  Absaetzen und vor Schultern nur das Aufmass. Eine Kante naeher als 20 %
  der Zustellung an einer anderen Grenze bekommt keine eigene Ebene (kein
  unnoetig duenner Schnitt). Gilt fuer das zeilenweise Laengs- und
  Planschruppen; G71/G72 teilt LinuxCNC selbst (dort keine Ausrichtung)
- Nachziehen an der Kontur: mit Werkzeugwinkeln I/J in der
  Werkzeugtabelle folgt jeder Schruppzug am Ende der Kontur bis zur vorigen
  Ebene (laengs) bzw. bis zur Bandgrenze (plan), sodass an Schraegen und
  Radien ein gleichmaessiges Aufmass bleibt. Nur wenn die Platte entlang
  der Schruppkontur frei bleibt und die Bewegung ausserhalb des Keils
  zwischen den Schneidkanten liegt - beides mit demselben Freiwinkel von
  1 Grad wie alle Plattenpruefungen; nie unter das Aufmass; ohne I/J wie
  bisher (Treppenstufen)
- Schneidenradiuskorrektur beim Schlichten: die Seite (G41.1/G42.1) richtet
  sich nach der Fahrtrichtung - vorn nach hinten aussen G42.1, innen
  G41.1, hinten nach vorn umgekehrt. Aussen wird die Korrektur vor dem
  Rueckzug abgewaehlt, der Rueckzug geht zuerst radial ueber das Rohteil
- Konturende/-anfang unter Material (aussen, futterseitiges Ende, Kontur
  vorher geschruppt oder geschlichtet; die Stirnseite bleibt Sache des
  Planens): endet die Schlichtkontur vor noch vorhandenem Material
  (z. B. Rohteil hinter dem Konturende vor dem Abstich), wird das Ende als
  Planflaeche bis zum Materialdurchmesser weitergefahren und erst dann
  abgewaehlt und herausgefahren - kein Eilgang mit Eingriff, keine
  Schneidenkreis-Kerbe in der Rohteilstirn. Rueckwaerts (Konturanfang
  hinten unter Material) faehrt das Werkzeug vor der Stirn auf den
  Materialdurchmesser und plant bis zum Konturanfang herunter, statt die
  fertige Kante bei der Korrektur-Anfahrt zu kerben
- `Eintauchvorschub` (bei "Hinterschnitt erlauben" bzw. Freistich "Voll in
  Kontur", ebenso beim Vorraeumen im Schlichtstep): eigener Vorschub nur fuer das Eintauchen in den Hinterschnitt
  (radial und die Flanke abwaerts); waagerechte Stuecke und der
  Laengsschnitt laufen mit dem Vorschub, der Rueckzug im Eilgang. Kleiner
  oder groesser als der Vorschub zulaessig. Aeltere Programme bekommen
  beim Laden den bisher wirksamen Wert (= Vorschub), ihr Eintauchen bleibt
  also gleich; ihre Schruppwege aendern sich dennoch durch die
  gleichmaessige Aufteilung und (mit I/J) das Nachziehen

Der aktuelle Stand unterstuetzt fuer Hinterschnitt/Freistich vier Bearbeitungsarten:

- ignorieren (der Freistich wird nicht gedreht)
- nur beim Schlichten fahren (Schruppen ohne Freistich, Schlichten mit;
  das Schlichten raeumt den Freistich zuerst vor, siehe "Vorraeumen beim
  Schlichten")
- separat schruppen (eigener Durchgang mit waehlbarem Werkzeug; danach
  schlichtet wieder das Werkzeug des Steps)
- manueller Freistich am Kontursegment: er ist ein Rechteck mit
  senkrechten Waenden und wird als Einstich (o220) mit der Plattenbreite
  des Stechwerkzeugs gestochen (Breite aus dem Einstechcode im Kommentar,
  z. B. MGMN200), Bezugspunkt Plattenmitte wie im Einstich-Reiter. Das
  Schlichten laeuft ueber die Freistichoeffnung. Werkzeug: bei "separat
  schruppen" das Freistich-Werkzeug, sonst das Werkzeug des Steps; ohne
  bekannte oder mit zu grosser Breite wird abgelehnt. Die automatischen
  DIN-76-Gewindefreistiche bleiben Kontur
- voll in der Kontur: der Freistich wird im Schruppen desselben Steps mit
  ausgeraeumt (wie ein Hinterschnitt, siehe unten), das Schlichten nimmt nur
  noch das Aufmass. Voraussetzung: Werkzeugwinkel I/J in der
  Werkzeugtabelle und eine Platte, die in die Freistichflanke passt. Sonst
  bleibt der Freistich beim Schruppen stehen (der G-Code vermerkt den
  Grund) und das Schlichten raeumt ihn vor. Keine G71/G72-Zyklen.

Schneidenlage beim Schruppen: Schruppen, Vorraeumen und separater
Freistich fahren ohne Radiuskorrektur - der programmierte Punkt ist die
Schneidenecke. Das ist nur mit einer Schneidenlage sicher, deren
Schneidenkreis ganz auf der vom Material abgewandten Seite liegt: aussen
Lage 2, innen Lage 3 (Werkzeugtabelle, Q). Mit anderer Lage und Radius > 0
lehnt LES ab, weil der Schneidenkreis sonst ins Teil oder in stehendes
Material reichen wuerde (auch bei Eilgang-Rueckzuegen). Schlichten mit
Radiuskorrektur ist davon nicht betroffen. Planen faehrt ebenfalls ohne
Korrektur: der Schneidenkreis muss auf der +Z-Seite liegen (z. B. Lage 2 oder
3), beim Planen auf einen Enddurchmesser ueber stehendem Material zusaetzlich
ganz ueber dem Steuerpunkt (Lage 2).

Schlichtaufmass beim Schruppen und Vorraeumen: stehen bleibt die
Fertigkontur erweitert um X-Aufmass (radial) und Z-Aufmass (nach beiden
Seiten) - an einer Schulter liegt das Z-Aufmass vor der Wand, an der
Vorderwand eines Hinterschnitts (Material auf der +Z-Seite) dahinter. Kein
Vorraeum- oder Schruppweg liegt jenseits der Fertigkontur plus Aufmass.

Vorraeumen beim Schlichten: Hat das Schruppen einen Bereich der
Schlichtkontur nicht erreicht - typisch ein DIN-76-Gewindefreistich bei
Freistich "Ignorieren"/"Nur Schlichten" im Schruppstep oder ein
Schruppwerkzeug, das nicht in die Flanke passt -, faehrt der Schlichtschnitt
ihn nicht mehr in voller Tiefe (Beispiel M30: vorher 2,5 mm radial in einem
Zug). LES bestimmt den Materialstand aus den tatsaechlich ausgegebenen
Schruppbewegungen derselben Kontur und Seite und raeumt diese Bereiche mit
dem Schlichtwerkzeug in mehreren Schnitten bis auf das Schlichtaufmass des
Schruppsteps vor (laengs wie das Laengsschruppen, jeder Schnitt radial
angefahren, Flanke mit dem Eintauchvorschub, Nachziehen an der Kontur),
danach genau ein Schlichtschnitt. Einstellung im Abspanen-Reiter beim
Schlichten mit "Hinterschnitt erlauben": `Max. Zustellung Vorräumen`
(Zustellung am Durchmesser wie beim Laengsschruppen, radial die Haelfte;
gleichmaessig aufgeteilt, nach Rundung nie groesser). Der Eintauchvorschub
gilt dabei unveraendert fuer das Eintauchen. Abgelehnt wird mit Ort und
Durchmessern, wenn "Hinterschnitt erlauben" fehlt, das Schlichtwerkzeug
keine Werkzeugwinkel I/J hat bzw. nicht in die Flanke passt, oder die
Zustellung 0 ist (0 = nicht gesetzt, Vorgabe). Aussen und innen gleich.
Auch Vorraeum- und Schlichtschnitte zaehlen zum Materialstand: ein
weiterer Schlicht-Step derselben Kontur raeumt Geraeumtes nicht erneut vor
und wird dafuer nicht abgelehnt. Ohne vorangehendes Schruppen derselben
Kontur ist der Materialstand unbekannt: eine Kontur ohne Hinterschnitt schlichtet wie bisher, ein
Hinterschnitt oder Freistich wird nicht als geraeumt angenommen - der
Schlicht-Step wird mit Bereich abgelehnt (vorher in voller Tiefe
geschlichtet).

Hinterschnitte beim Schruppen einzeln: mit "Hinterschnitt erlauben" (bzw.
Freistich "Voll in Kontur") prueft LES jeden Hinterschnitt fuer sich gegen
die Werkzeugwinkel I/J/Q des Schruppwerkzeugs. Erreichbare werden bis aufs
Schlichtaufmass geschruppt, nicht erreichbare (Platte passt nicht, keine
I/J, Ueberhang) werden ueberbrueckt und bleiben stehen - die uebrigen
werden trotzdem geschruppt. Je stehenbleibendem Bereich erscheint eine
Meldung mit Werkzeug und Z-Bereich (G-Code-Kopf `WARN`, Kommentar im Step
und in der Vorschau bei "Warnungen im Preview markieren"). Das Schlichten
raeumt genau die stehengebliebenen Bereiche vor, je Bereich mit Pruefung
der Schlichtplatte; passt sie nicht, wird mit Bereich und Kantenwinkel
abgelehnt. Was ein Schlicht-Step ablehnen wird (keine I/J, Platte passt
nicht, Option fehlt, Materialstand unbekannt), meldet die Vorschau schon
vorab.

Hinterschnitt: Aussenkonturen, die von vorn gesehen kleiner werden (z. B.
vorn dicker Kegel, Hals hinter einem Bund), bzw. Bohrungen, die nach
hinten groesser werden, schruppt LES nur mit `Hinterschnitt erlauben`:

- Die Werkzeugtabelle muss fuer das Werkzeug die Kantenwinkel I und J
  enthalten (LinuxCNC "front/back angle", Grad ab +Z Richtung +X, passend
  zur Schneidenlage Q; z. B. 93-Grad-Halter mit 55-Grad-Platte, Q2: I87
  J32). I und J sind die Richtungen der beiden Schneidkanten von der Spitze
  aus, |I - J| ist der Plattenwinkel; Q ist die Lage der gedachten Spitze.
  Der Plattenkoerper muss in den Q-Sektor hineinreichen (Q1-Q4:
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
  Ort und Winkel. Die Kontur darf in Z nicht zuruecklaufen.
- Eingeschlossene Bereiche werden so geschruppt: ausserhalb des Rohteils
  (innen: auf XRI) bis ueber den Flankenanfang, radial in die bereits
  geraeumte vorige Ebene, die Flanke entlang eintauchen, laengs schneiden,
  radial zurueck. Planschruppen hebt im Hinterschnitt radial ab.
- Ohne die Option (oder ohne I/J) wird weiterhin abgelehnt, weil jede
  Strategie durch das Fertigteil fahren wuerde (per LinuxCNC-Interpreter
  nachgewiesen). Die Option schaltet keine Pruefung ab.

Beginnt oder endet die Aussenkontur hinter einem groesseren Durchmesser
(z. B. Kegel, der hinten auf kleinem Ø endet), faehrt LES das Schlichten
dort radial an bzw. radial heraus (in der geraeumten Spalte, in Z nur
ausserhalb des Rohteils) - nur mit "Hinterschnitt erlauben", I/J und wenn
die Kontur vorher geschruppt wurde ("Schruppen + Schlichten" oder ein
frueherer Schruppstep derselben Kontur). Sonst Ablehnung, weil die axiale
An- bzw. Rueckfahrt durch das Teil ginge. Liefert die Werkzeugtabelle I/J,
wird der Schlichtweg gegen die Platte geprueft (z. B. senkrecht abfallende
Wand). "Parallel X" (Planschruppen) funktioniert jetzt auch innen. Die Kuehlmittelwahl des Abspanen-Reiters wird ausgegeben (vorher
erbte der Step den Zustand des vorigen Steps).

Die Generatorausgabe dokumentiert zusaetzlich:

- verwendete Strategie (`G71`, `G72`, move-based)
- Ausgabe-Praeferenz (`auto`, Zyklus bevorzugt, ausgeschrieben bevorzugt)
- Aufmass X/Z
- Fallback-Gruende bei nicht zyklustauglicher Kontur oder Expertenoptionen

Sicherheitsstand fuer Innen-Abspanen:

- `XRI` ist fuer Innen-Abspanen verpflichtend
- `XRI` gehoert zum bekannten Ausgangs-/Materialzustand: spanend darf innen
  auch unter XRI gearbeitet werden, Eilgaenge (auch die kurzen Uebergaenge
  und der Zyklus-Startpunkt) nur durch nachweislich freien Raum
- interne `G71`/`G72`-Starts liegen 2 x SC in der nachgewiesenen Bohrung, nie auf `X0/Z0`
- Anfahrt und Rueckzug verwenden fuer Innenkonturen `XRI/ZRI`
- Innenwerkzeug mit Schneidkante hinter der Spitze (z. B. neutrale Platte
  I240/J300, oder ohne I/J eine Schneidenlage Q1/Q4/Q5/Q6/Q8 bzw. ohne Q):
  die radiale Querfahrt ueber die Stirn erfolgt in der freiesten bekannten
  Hoehe (Werkzeugwechsel-Z, sonst ZRA), erst auf XRI geht es axial heran -
  ebenso beim Herausfahren zum naechsten Werkzeugwechsel. Die Plattenlaenge
  steht nicht in der Werkzeugtabelle: eine `WARN`-Zeile im G-Code nennt die
  Kantenlaenge, bis zu der dieser Weg nachweislich frei ist (ohne I/J nur
  den Abstand zur Stirn). Bohrstangen ohne Kante hinter der Spitze (z. B.
  I273/J308, Q3 ohne I/J) fahren unveraendert 2 mm vor der Stirn quer.
- Aussenwerkzeug mit Schneidkante hinter der Spitze (Schneidenlage Q1/Q4/Q5/
  Q6/Q8 ohne I/J, oder I/J mit Kante zur -Z-Seite): ohne gueltiges I/J fahren
  die Bahnen nach jedem Schnitt auf die Rueckzugsebene (keine kurzen
  Uebergaenge SC vor der Stirn, kein G71-Zyklus). Eine `WARN`-Zeile im
  G-Code nennt die Kantenlaenge, bis zu der die Eilgaenge des Steps gegen das
  Restmaterial nachweislich frei sind; die Plattenlaenge steht nicht in der
  Werkzeugtabelle. Steigende Kanten (z. B. SSBCR I105/J15, Halter 95 Grad) und
  Werkzeuge ohne Kante hinter der Spitze bleiben unveraendert und ohne Warnung;
  Werkzeuge ohne eingetragene Schneidenlage und ohne I/J werden aussen nicht
  bewertet.
- der Schlicht-Einfahrweg fuer aktive Schneidenradiuskorrektur wird so erzeugt, dass LinuxCNC die Kompensation sauber annehmen kann

Die UI bietet dafuer jetzt auch direkte Bedienfelder fuer:

- Hinterschnitt-Modus
- Ausgabe-Praeferenz
- separates Hinterschnitt-Werkzeug samt Vorschub und Drehzahl
- Optionalstop vor separatem Hinterschnitt
- alle sicherheitsrelevanten Expertenfelder sind ueber zentrale Tooltips dokumentiert

## Reiter "Gewinde"

Dieser Reiter dient zum Gewindeschneiden:

- Innen- oder Aussengewinde
- Werkzeugauswahl
- vollstaendige G76-Parameter
- Presets fuer metrische Gewinde und Trapezgewinde
- `Anlaufweg`: G76 beginnt jeden Zug um diesen Weg vor `Gewindestart Z`
  (gegen die Schnittrichtung), damit die Z-Achse beim Gewindeanfang schon
  auf Gewindevorschub ist; das Gewinde ist ab `Gewindestart Z` voll
  ausgebildet. Gewindestart und G76-Start muessen beide im Freien liegen
  (vor der Stirnseite, im Freistich oder Einstich). Richtwert: einige
  Steigungen, abhaengig von Drehzahl und Z-Beschleunigung der Maschine.
- `Gewinde-Einlauf/-Auslauf schraeg`: G76-Taper (E/L) ab Gewindestart bzw.
  vor dem Gewindeende; der schraege Einlauf und der Anlaufweg schliessen
  sich aus

Der Generator prueft zusaetzlich auf fachlich unplausible `G76`-Parameter.
Bei aktivem automatischem DIN-Freistich wird die Geometrie aus Gewindeende,
Hand, Durchmesser und DIN-Datensatz abgeleitet: Das G76-Ende liegt um die
normierte Ueberdeckung `f` innerhalb des Freistichs. Der Freistich wird in
eine passende zylindrische Aussen- bzw. Innenkontur eingespleisst und damit
identisch in Vorschau, Schruppen, Schlichten und Kontur-Subroutine verwendet.
Ist keine Konturstrecke ueber den gesamten Freistichbereich vorhanden, bricht
die G-Code-Erzeugung ab; ein Konturende wird niemals als Ersatz verwendet.

Preset-Stand:

- metrische Gewinde-Presets zentral verfuegbar bis `M30`
- Trapezgewinde-Presets zentral verfuegbar
- DIN-Freistich-/Hinterschnitt-Daten zentral verfuegbar bis `M30`

Gewinde-Stand:
- Linksgewinde laufen von `Gewindestart Z` in Richtung +Z: den Start am
  hinteren Gewindeende eintragen. Ein Gewinde, das das Rohteil nicht
  mindestens eine Steigung lang ueberdeckt, wird abgelehnt.
- G76 stellt bei jedem Schnitt am Gewindestart im Eilgang bis zur
  Schnitttiefe zu. Der Start muss deshalb vor der Stirnseite liegen oder
  dort muss Freiraum bestehen: ein Konturabschnitt bzw. Freistich
  ausserhalb der Gewindetiefe oder ein Einstich derselben Seite, dessen
  Nutgrund die Gewindetiefe erreicht. Sonst wird das Gewinde abgelehnt.
  Linksgewinde (Start hinten) brauchen daher in der Regel einen Einstich
  am Start; der automatische DIN-Freistich liegt am Gewindeende.
- Ein am Gewinde vorgeschlagener DIN-Freistich muss in mindestens einem
  Abspan-Step der Kontur tatsaechlich gedreht werden; tut das keiner der
  zugeordneten Steps (z. B. ueberall Hinterschnitt-Modus "Ignorieren" oder
  nur ein reiner Schruppstep mit "Nur Schlichten"), lehnt LES ab (das
  Gewinde setzt den Freistich als Auslauf voraus).
- Innengewinde: eine Kern-/Vorbereitungsbohrung mit mindestens dem
  Kerndurchmesser D1 (metrisch D - 1,082532 x P) ist der regulaere
  Ausgangszustand - der Start gilt als frei, wenn die VORHERIGEN Steps
  (Rohr XI, Bohren, Innen-Schruppen/-Schlichten) dort mindestens D1
  hinterlassen haben. Abgelehnt wird eine zu kleine Bohrung, keine
  Bohrung, ein Schruppstand mit Aufmass unter D1 und eine Innenkontur, die
  erst nach dem Gewinde gedreht wird. Eine Bohrung auf Nenn-Ø ist keine
  Gewindevorbereitung (Warnung zum Gewindeprofil, DIN-Freistich abgelehnt).
  Das Innengewinde wird vom Kern-Ø nach aussen (X+) bis zum Nenn-Ø
  geschnitten; die Vorschau zeigt dasselbe Band. Ist die bekannte Bohrung
  ueber die ganze Gewindelaenge schon auf dem Nenn-Ø offen, lehnt LES ab
  (kein Material fuer das Gewinde). Ueber die ganze Gewindelaenge muss sie
  ausserdem mindestens bis zum Startdurchmesser des Gewindezyklus offen sein
  (M12x1,75: Ø9,32) - dort faehrt der Zyklus nach jedem Zug im Eilgang
  zurueck; eine kleinere Bohrung oder der Spitzenkegel einer zu kurzen
  Bohrung wird abgelehnt. Ohne bekannten Materialstand keine Ablehnung.
- Automatischer DIN-Freistich innen: die Innenkontur muss im Freistich-
  bereich auf dem Kern-Ø liegen (Toleranz 6H, z. B. Kernloch Ø10,2 bei
  M12); der Freistich setzt an dieser Strecke an und oeffnet nach aussen
  auf D + 0,5. Erzeugung, Vorschau und Programmpruefung ordnen ihn gleich
  zu; die Fehlermeldung nennt den benoetigten Kern-Ø.

- separates Feld `Gewindestart Z`
- separate Auswahl fuer Rechts- und Linksgewinde
- `XRI`-Pflicht und Plausibilitaetspruefung fuer Innengewinde
- Innengewinde werden abgewiesen, sobald der benoetigte X-Wert die harte
  Sicherheitsgrenze `XRI` unterschreiten wuerde
- Vorschau und Generator fuer:
  - Aussengewinde rechts
  - Aussengewinde links
  - Innengewinde rechts
  - Innengewinde links

## Reiter "Einstich / Abstich"

Hier werden Einstiche und Abstiche definiert:

- klare Betriebsart `Einstich` oder `Abstich`
- innen oder aussen
- Abstich: `Ausgangsdurchmesser X0`,
  `Fertigteilkante Z0` (die Stechbreite liegt immer auf der Futterseite -
  die Schneidenbreite aendert die Fertigteillaenge nicht), `Enddurchmesser
  X2` (0 = bis Mitte; > 0 z. B. Bohrungsdurchmesser). Tiefe und Bezugspunkt
  gibt es im Abstich-Modus nicht.
- Abstich-Endphase: ab `Reduzier-Durchmesser X1` faehrt LES mit
  `Reduzierter Vorschub FR` (0 = Stechvorschub) und fester Drehzahl
  `Reduzierte Drehzahl SR` (`G97`); ohne SR bei G96 die Drehzahl aus Vc bei
  X1 (begrenzt durch die Maximaldrehzahl), bei G97 die eingestellte
  Drehzahl. Die Endphase beginnt eine Zustellung vor X1 im bereits
  geschnittenen Bereich. X1 = 0 oder X1 <= X2: keine Endphase.
- Abstich-Steps aus aelteren Programmen werden beim Laden auf
  Fertigteilkante/Enddurchmesser umgerechnet, der Werkzeugweg bleibt gleich.
- Bohren: die Bohrtiefe ist die Position der Bohrerspitze. Der volle
  Durchmesser reicht bis Tiefe + Spitzenlaenge (118 Grad, etwa 0,3 x Ø);
  nur so weit gelten spaetere Innenbearbeitungen dort als frei, darunter der
  Kegel. Fuer eine zylindrische Bohrung bis Z entsprechend tiefer bohren.
  Gewindebohren (G84) schafft keinen Freiraum. Das Innenschruppen beginnt
  am nachweislich offenen Ø aller vorherigen Bohrungen und Innen-Steps
  (auch Stufenbohrungen in beliebiger Reihenfolge, im Spitzenkegel
  entsprechend kleiner); ein Bohr-Step ohne Ø zaehlt dafuer nicht.
  Reicht die Innenkontur in den Spitzenkegel (z. B. Bohrung Ø10 bis Spitze
  Z-45, Ausdrehen Ø12 bis Z-44), dreht LES den Kegelrest spanend aus - auch
  enger als XRI: jede Ebene faehrt im Eilgang nur so tief, wie ihr Ø
  nachweislich frei ist, schneidet den Rest im Vorschub und zieht im
  eigenen Schnittkanal zurueck; das Schlichten faehrt auf XRI im Eilgang nur
  bis zur freien Tiefe. Danach gilt der ausgedrehte Zylinder als frei.
  Besteht ueber die Tiefe gar keine Oeffnung (Vollmaterial hinter einer zu
  kurzen Bohrung), wird weiter abgelehnt. Schaft- und Schneidenlaenge
  kennt die Werkzeugtabelle nicht - eine Schaftkollision wird nicht geprueft.
- Gewindebohren (G84): im Feld Vorschub steht die Gewindesteigung (mm/U;
  LES arbeitet mit Vorschub pro Umdrehung, der Zyklus ist nicht
  spindelsynchron - Ausgleichsfutter). Die Tiefe ist das Ende des
  Gewindebohrers. Ist der Materialstand bekannt, muss vorher ein Kernloch
  bis ueber diese Tiefe hinaus gebohrt sein; den richtigen Kernloch-Ø
  prueft LES nicht. Linksgewinde (G74) wird nicht angeboten.
- Abspanzyklen G71 (laengs) und G72 (plan), aussen und innen (Ausgabe
  "auto"/"Zyklus bevorzugen"): LES legt das Zyklusprofil selbst in die von
  LinuxCNC verlangte Richtung (G71 von vorn nach hinten, G72 aussen von
  aussen nach innen, innen von der Bohrung nach aussen) und verlaengert es
  bis zum Startpunkt - G71 vorn bis SC vor die Materialstirn, G72 hinten bis
  2 x SC ueber das Rohteil bzw. in die Bohrung. Damit beginnen alle Bahnen
  des Zyklus vor dem Material (auch mit Planaufmass vor der Kontur); vorher
  fuhr G71 dort im Eilgang ins Planaufmass. Startpunkt aussen 2 x SC ueber
  dem Rohteil, innen 2 x SC innerhalb der ueber die ganze Tiefe
  nachgewiesenen Bohrung; nach jeder Bahn hebt der Zyklus unter 45 Grad um
  SC ab (R = SC, ohne SC wie bisher 2 mm). Ausgeschrieben wird stattdessen
  (Begruendung als Kommentar im G-Code), wenn die Kontur nicht monoton ist,
  das Z-Aufmass an einer Plan- oder Schraegflaeche der Kontur groesser waere
  als das Zyklus-Aufmass D (= X-Aufmass/2, LinuxCNC kennt nur ein Aufmass -
  geprueft je Konturelement), die Schneidplatte laut I/J nicht in den
  Rueckwegen des Zyklus frei bleibt (z. B. neutrale Platte) oder innen keine
  freie Bohrung bzw. kein SC nachgewiesen ist. G72 beginnt jedes Band am
  Start-X; Vorbearbeitungen nutzt nur die ausgeschriebene Ausgabe.
- Sicherheitsabstand SC beim Planschruppen: die Baender werden im Eilgang
  durch die nachweislich freie Saeule zugestellt (aussen 2 x SC ueber dem
  Rohteil, innen 2 x SC in der nachgewiesenen Bohrung - auch das erste
  Band); radial faehrt das Werkzeug im Eilgang bis SC (radial, in X 2 x SC)
  vor das bekannte Material des Bandes und schneidet von dort im Vorschub.
  Bekannt ist nur, was Rohteil (XA/XI), Bohrungen und vorherige
  Bearbeitungen belegen; ohne Nachweis und bei SC 0 bleibt es beim Vorschub.
- Sicherheitsabstand SC zwischen zwei Schruppbahnen (ausgeschrieben, Laengs
  und Plan, aussen und innen): nach jeder Bahn hebt das Werkzeug schraeg um
  SC von der eben geschnittenen Flaeche ab (Laengs aussen Ø +2 x SC und
  Z +SC, innen Ø -2 x SC und Z +SC; Plan entsprechend) - geht das nicht
  nachweisbar frei, gerade (radial bzw. axial) -, faehrt im eben
  geschnittenen Kanal bzw. in der freien Bohrung SC vor das Material (Plan:
  2 x SC ueber bzw. unter das noch stehende Material) und von dort zur
  naechsten Bahn; die erste Laengsbahn faehrt im Eilgang bis SC vor die
  Stirn. XRA/ZRA bzw. XRI/ZRI nur vor der ersten und nach der letzten Bahn.
  Jede Teilstrecke wird ganz gegen den Materialstand, die eigenen Schnitte
  und (mit I/J) die Schneidkanten geprueft; was nicht nachweisbar frei ist,
  faehrt wie bisher ueber die Rueckzugsebenen (bei SC 0 immer).
- Sicherheitsabstand SC (Programmkopf): der Zyklus beginnt SC vor X0
  (Stirneinstich: vor Z0); von dort geht es im Vorschub. Vorher fuhr jede
  Breitenspalte im Eilgang genau auf X0 und versetzte dort seitlich - bei
  Rohmass ueber X0 durchs Material. SC = 0: wie bisher.
- Anfahrdurchmesser gegen Material (aussen): liegt "Durchmesser + 2 x SC"
  unter dem Material, das an der Stichstelle noch steht (Rohteil, abzueglich
  dessen, was vorherige Steps dort gedreht/gestochen haben), wird
  abgelehnt - der Eilgang auf den Zyklusstart liefe sonst durchs Material.
  Typisch: Abstich hinter der Kontur mit dem Fertig-Ø statt dem Rohteil-Ø.
  Manuelle Freistiche am Kontursegment setzen automatisch am tatsaechlichen
  Materialdurchmesser an
- mit `Rueckzug` > 0 fahren weitere Zustellungen im Eilgang bis kurz vor die
  vorige Tiefe (die Nut ist dort in voller Breite ausgeraeumt) und erst dann
  im Vorschub
- Einstich, Bezug `Mitte`: die Flanken liegen bei Z +/- Breite/2
- `Werkzeugbreite separat angeben` aus: Werkzeugbreite = Nutbreite (ein
  Einstich); an: die eingetragene Schneidenbreite wird verwendet. Ist die
  Plattenbreite aus der Werkzeugtabelle bekannt (Einstechcode wie MGMN300
  im Kommentar) und weicht sie bei ausgeschalteter Option von der
  Nutbreite ab, wird abgelehnt - eine breitere Platte schnitte in die
  Nutflanken, eine schmalere liesse die Nut zu schmal (gilt auch fuer den
  Abstich)
- Spanbruch (Amplitude > 0): die Platte pendelt quer in der Nut; die Nut
  muss mindestens Plattenbreite + 2 x Amplitude breit sein (LES haelt die
  Pendelbewegung innerhalb der Nutflanken)
- Breiten sind immer Radialmasse der Schneide, auch beim Stirneinstich
- "Stirn - Gegenspindel (Z+)" wird abgelehnt (Gegenspindel nicht verfuegbar)

Der Groove-/Abstich-Zyklus wird generatorseitig jetzt so ausgegeben, dass LinuxCNC erst das Hauptprogramm ausfuehrt und die O-Subroutinen erst spaeter definiert werden. Damit laeuft der Zyklus nicht mehr versehentlich in die Makrobibliothek hinein.

## Reiter "Bohren"

Der Bohr-Reiter ist bewusst einfach gehalten:

- Werkzeug auswaehlen
- normal bohren
- Spanbruch
- Spanbruch mit Rueckzug

## Reiter "Keilnut"

Dieser Reiter ist fuer Nutenstossen und spaetere Verzahnungsfunktionen
vorgesehen. Er erzeugt in dieser Version noch keinen G-Code; ein Keilnut-Schritt
wird bei der Erzeugung mit Meldung abgelehnt.


Die fuenf Werkzeug-Vorschaufelder zeigen Piktogramme aus den vorhandenen
Werkzeugdaten: Schneidkanten I/J, Schneidenlage Q und Radius R = D/2.
Aufnahmen und Bohrer werden schematisch dargestellt; fehlende oder nicht
plausible Winkeldaten werden als unbekannt gekennzeichnet. Die Bilder sind
keine massstaebliche Werkzeughuelle und kein Kollisionsnachweis.

Die Piktogrammachsen zeigen +Z nach rechts und +X nach oben, wie die
Panel-Vorschau. Dies entspricht der AXIS-Rueckwerkzeugansicht; die normale
AXIS-Frontwerkzeugansicht ist in X gespiegelt. Die Kantenwinkel beziehen
sich auf dieselben Werkzeugkoordinaten, nicht auf die jeweilige Kamera.

## Werkzeugwechsel und LinuxCNC

Lathe EasyStep trennt jetzt sauber zwischen Generatorverhalten und Maschinenlogik:

- `Werkstueckkoordinaten` erzeugen normale `G0 X.. Z..`-Bewegungen
- `Maschinenkoordinaten` erzeugen explizit `G53 G0 X.. Z..`
- der Generator fuegt nach `T.. M6` kein zusaetzliches `G0 X0 Z0` ein
- nach jedem `T.. M6` gibt der Generator zusaetzlich `G43 H..` aus, um den
  Werkzeugoffset aus der Tooltable tatsaechlich zu aktivieren (laut
  LinuxCNC-Dokumentation aktiviert `Tn M6` allein noch keinen Offset)
- im Modus `LES` (Standard) faehrt LES vor `T.. M6` selbst den definierten
  Werkzeugwechselpunkt (`XT`/`ZT`) an; im Modus `LinuxCNC/Maschine`
  uebernimmt das vollstaendig die LinuxCNC-Konfiguration - LES erzeugt in
  diesem Fall nur noch die sicheren Rueckzuege und `T.. M6`/`G43`

Vor dem Einsatz an einer realen Maschine muss deshalb immer sowohl der erzeugte G-Code als auch die konkrete `M6`-/Toolchange-Konfiguration der LinuxCNC-Installation geprueft werden.

Aktueller Stand:

- Werkzeugauswahl vorhanden
- Startwinkel und Winkelversatz fuer Wiederholungen vorhanden
- Winkelversatz bedeutet Abstand der Nutmitten von Wiederholung zu Wiederholung
- Winkeleingaben werden in Grad gefuehrt
- keine unnoetige Drehzahl-Eingabe fuer stillstehendes Werkstueck beim Nutenstossen
- geladene Programmdaten fuer Keilnut werden wieder sichtbar in die Eingabefelder geschrieben
- Aenderungen im Keilnut-Reiter wirken wieder auf Vorschau, Step-Datei und Programmspeicherung

## Vorschau und Schnittansicht

Die Vorschau besteht derzeit aus einer Seitenansicht des Werkstuecks und einer
zusaetzlichen Vorderansicht fuer einen frei waehlbaren Z-Schnitt.

Aktueller Stand:

- die Seitenansicht bleibt sichtbar
- die Vorschau ist aus dem Scrollbereich geloest und bleibt beim Bearbeiten dauerhaft im unteren Panel-Bereich sichtbar
- die Schnittlage wird in der Seitenansicht farblich markiert
- die Schnittlage kann direkt in der Seitenansicht verschoben werden
- die Vorderansicht wird aus dem gesamten Programm berechnet
- die Vorderansicht nutzt den groessten Werkstueckdurchmesser als feste Referenz
- die aktuelle Endgeometrie wird in der Vorderansicht zusaetzlich flaechig hervorgehoben
- Start-, Rueckzug- und Futter-Sperrzonenwarnungen werden im erzeugten G-Code dokumentiert; die Vorschau bleibt weiterhin auf Geometrie und Sicherheitsflaechen fokussiert
- fuer Abspanoperationen koennen Schruppkontur und Freistichbereich jetzt getrennt in der Vorschau hervorgehoben werden
- Sicherheitswarnungen lassen sich optional direkt in der Vorschau einblenden

## Werkzeugtabelle

Die Werkzeugtabelle wird wie bisher manuell geladen, der zuletzt verwendete
Pfad wird aber gespeichert und beim naechsten Start des Panels automatisch
wieder verwendet. Ohne gespeicherten Pfad (oder wenn er nicht erreichbar
ist) laedt das Panel die Tabelle der laufenden Maschinen-INI
(`[EMCIO]TOOL_TABLE`), sonst `tool.tbl` im Konfigurationsordner; der
gespeicherte Pfad wird dabei nicht ueberschrieben. Die Tabelle wird nur
gelesen.

- Steht das Werkzeug eines Steps nicht in der geladenen Tabelle, zeigt die
  Auswahl `T07 – nicht in der Werkzeugtabelle`; der Step behaelt seine Nummer.
- Q ist die Schneidenlage (LinuxCNC), keine Werkzeugart - LES leitet daraus
  keine Werkzeugart-Warnungen mehr ab.
- I und J (front/back angle) sind die Kantenwinkel der Schneidplatte
  (Grad ab +Z Richtung +X). LES nutzt sie nur zur Freiwinkelpruefung
  (Hinterschnitt, Freistich "Voll in Kontur", Schlichten); 0/0 = nicht
  angegeben, dann keine Pruefung und kein Hinterschnitt-Schruppen.
- D ist wie in LinuxCNC der Werkzeugdurchmesser, bei Drehwerkzeugen der
  Schneidendurchmesser: Schneidenradius = D/2, die Radiuskorrektur gibt
  `G41.1/G42.1 D<Tabellen-D> L<Q>` aus. Die Auswahl zeigt `⌀D R(D/2)`.
  Radiusangaben im Kommentar werden nicht ausgewertet. Es gibt keine
  abweichende LES-Deutung und keine Umschaltung.
- Bei Tabellen aus aelteren Versionen pruefen, ob D als Radius statt als
  Schneidendurchmesser eingetragen wurde. LinuxCNC erwartet den Durchmesser;
  Werkzeugtabelle und Antastung gemeinsam kontrollieren. Vorhandene
  Programme koennen nach der Korrektur eine geaenderte Radiusangabe melden.

## Programmdaten und Reiterbindung

Die Eingabemasken arbeiten immer gegen die aktuell aktive Operation in der
Step-Liste.

Fuer den aktuellen Stand wurde diese Kopplung vor allem fuer `Keilnut` und den
Programmkopf nachgezogen, damit geladene Programme wieder nachvollziehbar
editiert werden koennen.

## Bekannte Einschraenkungen

- Das Panel ersetzt kein vollstaendiges CAM und keine Maschinenabnahme.
- Werkzeugtabelle und Kantenwinkel beschreiben nicht die ganze Werkzeughuelle.
  Warnungen nennen gegebenenfalls nur die nachweislich freie Kantenlaenge.
- Hinterschnitte werden nur bearbeitet, wenn Werkzeugwinkel und erlaubte
  Bearbeitungsstrategie dazu passen. Nicht erreichbare Bereiche werden
  abgelehnt oder bleiben nach der Schruppbearbeitung stehen.
- Vorraeumen beim Schlichten setzt eine passende vorausgehende oder kombinierte
  Schruppbearbeitung voraus. Ein Restmaterialabtrag mit mehreren Werkzeugen
  fuer denselben Hinterschnitt ist nicht automatisch eingerichtet.
- G76 erzeugt seine Zustellungen im LinuxCNC-Interpreter. Gewindestart und
  Anlaufweg muessen zur realen Gewindeplatte und freien Startlage passen.
- G84 wird als LinuxCNC-Zyklus ohne Spindelsynchronisation verwendet;
  Gewindesteigung als Vorschub und geeignetes Ausgleichsfutter vorsehen.
- Ein Abstich-Enddurchmesser groesser null wird nicht gegen eine vorhandene
  Bohrung geprueft; ein bewusst stehen gelassener Zapfen ist moeglich.

## English overview

LatheEasyStep is a conversational LinuxCNC turning panel. This repository
contains published source versions, user documentation and language resources.
Development and its verification are maintained separately.

Install the complete release folder, preserve the Python package and UI/language
files, and adapt the QTVCP command above to your machine configuration. The panel
supports program setup, facing, contours, roughing/finishing, threads, grooves,
parting, drilling and keyways. Steps and whole programs can be saved and loaded.

Check generated G-code, actual tooling and workholding before machining. Preview
and warnings do not model the complete holder or boring-bar envelope. See the
German operating instructions above and the version notes in `CHANGELOG.md`.
