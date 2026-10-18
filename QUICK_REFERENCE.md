# Kurzablauf

1. Werkzeugtabelle laden und die tatsaechlichen Werkzeugdaten kontrollieren.
2. Im Programmkopf Rohteil, sichere Rueckzugsebenen und Werkzeugwechsel-/Endposition festlegen.
3. Konturen und Bearbeitungsschritte anlegen; bei Innenbearbeitung den freien Innenraum beachten.
   Fase 1 = 1 mm radial und 1 mm axial; Fasen aelterer Projekte heissen "Fase (Mass vor 0.9.1)".
4. Schrittfolge, Vorschau und angezeigte Warnungen pruefen.
5. Programm speichern und G-Code erzeugen.
6. G-Code an der eigenen LinuxCNC-Konfiguration simulieren und vor Bearbeitung trocken pruefen.

Warnungen ueber unbekannte Werkzeugabmessungen sind keine Freigabe fuer beliebige
Platten-/Halterlaengen. Die komplette Bedienung ist in `README.md` beschrieben.
