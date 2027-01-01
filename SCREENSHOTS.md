# LatheEasyStep – Screenshots / Screenshots

[Deutsch](#deutsch) · [English](#english)

## Deutsch

Alle Bilder sind unveränderte Aufnahmen der laufenden Anwendung in einer
isolierten LinuxCNC-Simulation (Bildschirm 1920 × 1080, eigenes Fenster, kein
nachträglich bearbeiteter Bildinhalt, ohne Metadaten). Gezeigt wird derselbe
Bearbeitungsplan (12 Schritte: Konturen, Planen, Abspanen außen und innen,
Einstich, Gewinde mit Freistich, Bohren, Innengewinde); für die Rohteilbilder
dienen ein Rechteck- und ein Sechskant-Beispiel, für den Abstich das
Sechskant-Beispiel. Die deutschen und die englischen Bilder zeigen jeweils
denselben Zustand. Alle Bilder sind anklickbar (Originalauflösung).

> **Stand der Aufnahmen:** Die Bilder zeigen Version 0.9.3, darunter das
> Rechteck- und Vieleck-Rohteil mit Stirnansicht und Schnittansicht, die in
> 0.9.2 nicht enthalten waren. Verbindlich für eine Version sind deren
> Versionshinweise in `CHANGELOG.md`.

### Standalone-Anwendung und eingebettet

LatheEasyStep läuft bevorzugt als eigenständige, dialoggeführte Anwendung. In
der breiten Anordnung (hier 1920 × 1080) stehen links oben die Werkstück- und
Schnittvorschau, darunter die Schrittliste des Bearbeitungsplans, rechts das
Formular des gewählten Schritts. Alle Trenner sind verschiebbar. Die
Reihenfolge der Bilder folgt dem typischen Ablauf: Programm und Maschine,
Rohteil, Kontur und Abspanen, Einstechen und Abstechen, Gewinde, Bohren, danach
die Einbettung in QtDragon-Lathe.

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

Die Fläche im eingebetteten Betrieb hängt von der Größe des QtDragon-Fensters ab
(die Bilder 08 und 09 zeigen ein maximiertes Fenster auf 1920 × 1080; bedienbar
bleibt es bis etwa 640 × 350 Pixel, dann mit Scrollbereichen). Schrittliste links,
rechts Vorschau über Formular; der Trenner zwischen Vorschau und Formular ist
verschiebbar. Die Bedienoberfläche von QtDragon-Lathe selbst ist nur auf
Englisch verfügbar; die Hauptansicht (Bild 09) ist sprachunabhängig und in
beiden Sprachordnern identisch.

**Umfang der Vorschau:** Die Vorschau zeigt Werkstück, geometrische
Bearbeitungswege und Schnittansichten. Sie ist keine vollständige
G-Code-Simulation; den erzeugten G-Code als Werkzeugweg zeigt nur die
Hauptansicht von QtDragon-Lathe (Bild 09).

## English

All images are unmodified captures of the running application in an isolated
LinuxCNC simulation (1920 × 1080 screen, no edited image content, no metadata).
They show the same machining plan (12 steps: contours, facing, external and
internal stock removal, grooving, threading with relief groove, drilling,
internal thread); a rectangular and a hexagon example serve for the stock
images, the hexagon example for parting-off. The German and English images show
the same state. All images are clickable (original resolution).

> **State of the captures:** The images show version 0.9.3, including the
> rectangular and polygon stock with front view and section view, which were not
> part of 0.9.2. The release notes in `CHANGELOG.md` are authoritative for a
> version.

### Standalone application and embedded

LatheEasyStep preferably runs as a standalone, dialog-driven application. In the
wide arrangement (here 1920 × 1080) the workpiece and section previews are at
the top left, the step list of the machining plan below them, and the form of
the selected step on the right. All splitters can be moved. The order of the
images follows the typical workflow: program and machine, stock, contour and
stock removal, grooving and parting-off, threading, drilling, and finally the
embedding in QtDragon-Lathe.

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

The area in embedded mode depends on the size of the QtDragon window (images 08
and 09 show a maximised window on 1920 × 1080; it stays usable down to about
640 × 350 pixels, then with scroll areas). Step list on the left, preview above
the form on the right; the splitter between preview and form can be moved. The
QtDragon-Lathe interface itself is only available in English; the main view
(image 09) does not depend on the language and is identical in both language
folders.

**Scope of the preview:** The preview shows the workpiece, geometric machining
paths and section views. It is not a full G-code simulation; only the
QtDragon-Lathe main view (image 09) shows the generated G-code as a tool path.
