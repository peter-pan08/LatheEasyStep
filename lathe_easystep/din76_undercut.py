"""Gewindefreistich nach DIN 76-1:2004-06 als Kontur aus Linien und Boegen (Aufgaben 19B/19D, 2026-10-20).

Isoliertes, Qt-freies Geometriemodul - noch nicht mit Generator, Pruefungen, Oberflaeche oder Dateiformat verbunden.
Grundlage: DIN 76-1:2004-06 (englische Fassung des DIN-Sprachendienstes; bei Zweifeln gilt der deutsche Text).

Was die Norm festlegt
---------------------
- Tabelle 1 (S. 3), Aussengewinde, Form A (normal) und B (kurz): je Steigung P der Freistichdurchmesser
  dg = d - c (Toleranz h13, bis d = 3 mm h12), g1 min, g2 max und r (ungefaehr, "≈").
- Tabelle 2 (S. 5), Innengewinde (Grundloch), Form C (normal) und D (kurz): dg = d + c (H13), g1 min, eine zweite
  Laengenspalte und r (≈). OFFENE QUELLENFRAGE: diese Fassung ueberschreibt die zweite Laengenspalte mit "g1 Max.".
  Nach Bild 5 (g1 und g2 bemasst, nur eine Laenge kann eine Hoechstgrenze sein) wird sie als g2 max gelesen - am
  deutschen Originaltext noch nicht bestaetigt. Die Tabellenwerte selbst sind unveraendert uebernommen.
- Bild 3 (S. 2) bzw. Bild 5 (S. 4): Radius r an den beiden inneren Ecken (Stirn/Grund und Grund/Uebergangsflanke),
  Uebergangsflanke unter mindestens 30° zur Achse ("30° min."), scharfe Kante zum Gewinde.
- Massbezuege nach den Zeichnungen (vergroessert ausgewertet, 19D):
  - g2: Stirn bis zu dem Punkt, an dem die Flanke die Gewindeoberflaeche erreicht - aussen d (Bild 3), innen den
    Kernlochdurchmesser D1 (Bild 5).
  - g1: Stirn bis zu dem Punkt, an dem die Kontur den Gewindebezug schneidet - aussen die duenne Kernlinie d3
    (Bild 3: Hilfslinie von g1 genau am Schnitt Flanke/d3), innen die duenne Linie des Nenndurchmessers d (Bild 5:
    Hilfslinie von g1 am Schnitt mit dem Radius zwischen Grund und Flanke). Der Schnittpunkt kann auf der geraden
    Flanke oder auf dem Radius liegen.
  - Hilfsabstand (kein Normmass): Stirn bis zur theoretischen Ecke Grund/Flanke (`corner_length`). In 19B wurde er
    faelschlich als g1 verwendet.
- S. 5: "Bei Feingewinden sind die Masse ... in Abhaengigkeit von der Steigung zu waehlen" - Regel- und Feingewinde
  derselben Steigung nutzen dieselbe Tabellenzeile; dg haengt ueber d vom tatsaechlichen Nenndurchmesser ab.
- Die Zeile "ungefaehr gleich" (3,5 P, 2,5 P, 4 P, 0,5 P ...) ist keine Rechenregel; zwischen Zeilen wird nicht
  interpoliert. Steigungen ausserhalb der Tabellen werden abgelehnt.

Nicht in dieser Unterlage und deshalb ausdrueckliche Eingaben: der Kerndurchmesser d3 des Aussengewindes und der
Kernlochdurchmesser D1 des Innengewindes (DIN 13-1). Die Toleranzwerte IT13 (ISO 286) - die Kontur nutzt das Nennmass
dg.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Union

NORM = "DIN 76-1:2004-06"
MIN_FLANK_DEG = 30.0                      # Bild 3 / Bild 5: "30° min." zur Achse
_EPS = 1e-9


@dataclass(frozen=True)
class Din76Row:
    """Eine Tabellenzeile fuer eine Steigung und Form - Werte wie in der Norm."""
    pitch: float
    form: str                             # "A", "B" (aussen), "C", "D" (innen)
    dg_offset: float                      # aussen dg = d - offset, innen dg = d + offset
    g1_min: float
    g2_max: float
    radius: float                         # r ≈
    source: str


# Tabelle 1 (S. 3): P -> (c fuer dg = d - c, g1 min A, g1 min B, g2 max A, g2 max B, r)
_TABLE_1: Dict[float, Tuple[float, float, float, float, float, float]] = {
    0.2: (0.3, 0.45, 0.25, 0.7, 0.5, 0.1),
    0.25: (0.4, 0.55, 0.25, 0.9, 0.6, 0.12),
    0.3: (0.5, 0.6, 0.3, 1.05, 0.75, 0.16),
    0.35: (0.6, 0.7, 0.4, 1.2, 0.9, 0.16),
    0.4: (0.7, 0.8, 0.5, 1.4, 1.0, 0.2),
    0.45: (0.7, 1.0, 0.5, 1.6, 1.1, 0.2),
    0.5: (0.8, 1.1, 0.5, 1.75, 1.25, 0.2),
    0.6: (1.0, 1.2, 0.6, 2.1, 1.5, 0.4),
    0.7: (1.1, 1.5, 0.8, 2.45, 1.75, 0.4),
    0.75: (1.2, 1.6, 0.9, 2.6, 1.9, 0.4),
    0.8: (1.3, 1.7, 0.9, 2.8, 2.0, 0.4),
    1.0: (1.6, 2.1, 1.1, 3.5, 2.5, 0.6),
    1.25: (2.0, 2.7, 1.5, 4.4, 3.2, 0.6),
    1.5: (2.3, 3.2, 1.8, 5.2, 3.8, 0.8),
    1.75: (2.6, 3.9, 2.1, 6.1, 4.3, 1.0),
    2.0: (3.0, 4.5, 2.5, 7.0, 5.0, 1.0),
    2.5: (3.6, 5.6, 3.2, 8.7, 6.3, 1.2),
    3.0: (4.4, 6.7, 3.7, 10.5, 7.5, 1.6),
    3.5: (5.0, 7.7, 4.7, 12.0, 9.0, 1.6),
    4.0: (5.7, 9.0, 5.0, 14.0, 10.0, 2.0),
    4.5: (6.4, 10.5, 5.5, 16.0, 11.0, 2.0),
    5.0: (7.0, 11.5, 6.5, 17.5, 12.5, 2.5),
    5.5: (7.7, 12.5, 7.5, 19.0, 14.0, 3.2),
    6.0: (8.3, 14.0, 8.0, 21.0, 15.0, 3.2),
}

# Tabelle 2 (S. 5): P -> (c fuer dg = d + c, g1 min C, g1 min D, g2 max C, g2 max D, r)
_TABLE_2: Dict[float, Tuple[float, float, float, float, float, float]] = {
    0.2: (0.1, 0.8, 0.5, 1.2, 0.9, 0.1),
    0.25: (0.1, 1.0, 0.6, 1.4, 1.0, 0.12),
    0.3: (0.1, 1.2, 0.75, 1.6, 1.25, 0.16),
    0.35: (0.2, 1.4, 0.9, 1.9, 1.4, 0.16),
    0.4: (0.2, 1.6, 1.0, 2.2, 1.6, 0.2),
    0.45: (0.2, 1.8, 1.1, 2.4, 1.7, 0.2),
    0.5: (0.3, 2.0, 1.25, 2.7, 2.0, 0.2),
    0.6: (0.3, 2.4, 1.5, 3.3, 2.4, 0.4),
    0.7: (0.3, 2.8, 1.75, 3.8, 2.75, 0.4),
    0.75: (0.3, 3.0, 1.9, 4.0, 2.9, 0.4),
    0.8: (0.3, 3.2, 2.0, 4.2, 3.0, 0.4),
    1.0: (0.5, 4.0, 2.5, 5.2, 3.7, 0.6),
    1.25: (0.5, 5.0, 3.2, 6.7, 4.9, 0.6),
    1.5: (0.5, 6.0, 3.8, 7.8, 5.6, 0.8),
    1.75: (0.5, 7.0, 4.3, 9.1, 6.4, 1.0),
    2.0: (0.5, 8.0, 5.0, 10.3, 7.3, 1.0),
    2.5: (0.5, 10.0, 6.3, 13.0, 9.3, 1.2),
    3.0: (0.5, 12.0, 7.5, 15.2, 10.7, 1.6),
    3.5: (0.5, 14.0, 9.0, 17.7, 12.7, 1.6),
    4.0: (0.5, 16.0, 10.0, 20.0, 14.0, 2.0),
    4.5: (0.5, 18.0, 11.0, 23.0, 16.0, 2.0),
    5.0: (0.5, 20.0, 12.5, 26.0, 18.5, 2.5),
    5.5: (0.5, 22.0, 14.0, 28.0, 20.0, 3.2),
    6.0: (0.5, 24.0, 15.0, 30.0, 21.0, 3.2),
}

# Regelgewinde-Zuordnung der Tabellen (Spalte "Nominal diameter(s), d (coarse thread)") - nur zur Kennzeichnung
_COARSE: Dict[float, Tuple[float, ...]] = {
    0.25: (1.0, 1.2), 0.3: (1.4,), 0.35: (1.6, 1.7, 1.8), 0.4: (2.0, 2.3), 0.45: (2.2, 2.5, 2.6), 0.5: (3.0,),
    0.6: (3.5,), 0.7: (4.0,), 0.75: (4.5,), 0.8: (5.0,), 1.0: (6.0, 7.0), 1.25: (8.0,), 1.5: (10.0,),
    1.75: (12.0,), 2.0: (14.0, 16.0), 2.5: (18.0, 20.0, 22.0), 3.0: (24.0, 27.0), 3.5: (30.0, 33.0),
    4.0: (36.0, 39.0), 4.5: (42.0, 45.0), 5.0: (48.0, 52.0), 5.5: (56.0, 60.0), 6.0: (64.0, 68.0),
}


class Din76Error(ValueError):
    """Eingabe ausserhalb der Norm oder geometrisch nicht erfuellbar - kein Ersatzwert."""


def _pitch_key(pitch: float) -> float:
    for key in _TABLE_1:
        if abs(key - float(pitch)) <= 1e-9:
            return key
    raise Din76Error(f"Steigung P {pitch} steht nicht in {NORM}, Tabelle 1/2 - keine Interpolation")


def table_row(pitch: float, form: str) -> Din76Row:
    """Tabellenwerte fuer Steigung und Form (A/B Tabelle 1, C/D Tabelle 2)."""
    form = str(form).strip().upper()
    key = _pitch_key(pitch)
    if form in ("A", "B"):
        c, g1a, g1b, g2a, g2b, r = _TABLE_1[key]
        return Din76Row(key, form, c, g1a if form == "A" else g1b, g2a if form == "A" else g2b, r,
                        f"{NORM} Tabelle 1 (S. 3), P {key}")
    if form in ("C", "D"):
        c, g1c, g1d, g2c, g2d, r = _TABLE_2[key]
        return Din76Row(key, form, c, g1c if form == "C" else g1d, g2c if form == "C" else g2d, r,
                        f"{NORM} Tabelle 2 (S. 5), P {key} - zweite Laengenspalte als g2 max")
    raise Din76Error(f"Form {form!r} gibt es in {NORM} nicht (A, B aussen; C, D innen)")


def is_coarse_thread(diameter: float, pitch: float) -> bool:
    """True, wenn (d, P) in der Regelgewinde-Spalte der Tabellen steht; sonst Feingewinde (S. 5: Masse nach P)."""
    return any(abs(diameter - d) <= 1e-9 for d in _COARSE.get(_pitch_key(pitch), ()))


# --- Kontur ---------------------------------------------------------------------------------------------------

Point = Tuple[float, float]                # (z, r) - r als Radius


@dataclass(frozen=True)
class Line:
    start: Point
    end: Point


@dataclass(frozen=True)
class Arc:
    start: Point
    end: Point
    center: Point
    radius: float
    ccw: bool                              # gegen den Uhrzeigersinn in der Ebene z nach rechts, r nach oben


@dataclass
class Din76Undercut:
    """Berechneter Freistich. Elemente der Reihe nach von der Stirn (Schulter bzw. Bohrungsgrund) zum Gewinde,
    in (z, r) mit r als Radius; `in_diameter()` liefert dieselben Elemente mit X als Durchmesser (G7)."""
    row: Din76Row
    external: bool
    diameter: float                        # Nenndurchmesser d
    thread_surface: float                  # aussen d, innen D1 (Durchmesser, an dem die Flanke endet)
    g1_reference: float                    # aussen d3, innen d (Durchmesser, an dem g1 gemessen wird)
    dg: float                              # Freistichdurchmesser (Nennmass, Toleranz h13/H13 nicht eingerechnet)
    flank_angle_deg: float
    g1: float                              # normatives g1: Stirn -> Schnitt der Kontur mit dem g1-Bezug
    g1_on: str                             # "flank" oder "arc": wo der g1-Bezugspunkt liegt
    g2: float                              # Stirn -> Flanke erreicht die Gewindeoberflaeche
    corner_length: float                   # Hilfsabstand Stirn -> theoretische Ecke Grund/Flanke (kein Normmass)
    radius: float
    face_z: float
    direction: float                       # +1: Gewinde liegt von der Stirn aus bei groesserem Z, -1: kleinerem
    coarse: bool
    elements: List[Union[Line, Arc]] = field(default_factory=list)
    points: Dict[str, Point] = field(default_factory=dict)

    def in_diameter(self) -> List[Union[Line, Arc]]:
        """Dieselben Elemente mit X = 2 r fuer Punkte und Mittelpunkte (Durchmessermodus G7). Der Bogenradius bleibt
        ein Radius; wie ein G2/G3 im Durchmessermodus I/K und den Drehsinn erwartet, legt erst die NC-Schicht fest
        (dort mit rs274 zu pruefen)."""
        def d(p: Point) -> Point:
            return (p[0], 2.0 * p[1])
        out: List[Union[Line, Arc]] = []
        for e in self.elements:
            if isinstance(e, Line):
                out.append(Line(d(e.start), d(e.end)))
            else:
                out.append(Arc(d(e.start), d(e.end), d(e.center), e.radius, e.ccw))
        return out


PREFERRED_FLANK_DEG = MIN_FLANK_DEG        # bevorzugte Ausgangsauswahl (19D): 30°, wenn alle Normmasse passen


def _finite(name: str, value: object) -> float:
    """Jede Zahl vor der Konstruktion: endlich, sonst Ablehnung (NaN liesse alle Vergleiche still durchgehen)."""
    if isinstance(value, bool):
        raise Din76Error(f"{name}: keine Zahl")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise Din76Error(f"{name}: keine Zahl ({value!r})") from None
    if not math.isfinite(number):
        raise Din76Error(f"{name}: {number} ist keine endliche Zahl")
    return number


def flank_height(external: bool, dg: float, thread_surface: float) -> float:
    """Radiale Hoehe der Uebergangsflanke: aussen (d - dg)/2, innen (dg - D1)/2."""
    return (thread_surface - dg) / 2.0 if external else (dg - thread_surface) / 2.0


def undercut(diameter: float, pitch: float, form: str, *, flank_angle_deg: float = PREFERRED_FLANK_DEG,
             g2: Union[float, str], face_z: float = 0.0, direction: float = -1.0,
             core_diameter: Optional[float] = None, minor_diameter: Optional[float] = None) -> Din76Undercut:
    """Freistich DIN 76-1 als Kontur.

    Auswahl (die Norm laesst sie offen, beide ausdruecklich):
    - `flank_angle_deg`: Winkel der Uebergangsflanke zur Achse, >= 30°; bevorzugt 30° (Vorgabe). Er wird nie
      automatisch geaendert: verletzt die Kombination ein Normmass, gibt es einen Fehler mit dem verletzten Mass.
    - `g2`: Laenge Stirn -> Flankenende, <= g2 max, oder "max" (= g2 max).
    Profilmasse (nicht in DIN 76-1, deshalb Eingabe): Aussengewinde (Form A/B) `core_diameter` = d3, Innengewinde
    (Form C/D) `minor_diameter` = D1. `face_z`: Z der Stirn (Schulter bzw. Bohrungsgrund); `direction`: +1, wenn das
    Gewinde von dort zu groesserem Z liegt, sonst -1. Geprueft: g1 (normativ) >= g1 min, g2 <= g2 max, Winkel >= 30°,
    Radien passen. Unerfuellbares wirft `Din76Error` - nichts wird angepasst."""
    diameter = _finite("Nenndurchmesser", diameter)
    pitch = _finite("Steigung", pitch)
    angle = _finite("Flankenwinkel", flank_angle_deg)
    face_z = _finite("face_z", face_z)
    direction = _finite("direction", direction)
    length_raw = g2 if isinstance(g2, str) else _finite("g2", g2)
    core = None if core_diameter is None else _finite("Kerndurchmesser d3", core_diameter)
    minor = None if minor_diameter is None else _finite("Kernlochdurchmesser D1", minor_diameter)
    row = table_row(pitch, form)
    external = row.form in ("A", "B")
    if diameter <= 0.0:
        raise Din76Error("Nenndurchmesser muss positiv sein")
    if direction not in (1.0, -1.0):
        raise Din76Error("direction muss +1 oder -1 sein")
    if external:
        dg = diameter - row.dg_offset
        surface = diameter
        if dg <= 0.0:
            raise Din76Error(f"dg = d - {row.dg_offset} ist bei d {diameter} nicht positiv")
        if core is None:
            raise Din76Error("Aussengewinde: Kerndurchmesser d3 (DIN 13-1) muss angegeben werden - Bezug von g1")
        if not (dg < core < diameter):
            raise Din76Error(f"d3 {core} muss zwischen dg {dg:.4f} und d {diameter} liegen")
        reference = core
    else:
        if minor is None:
            raise Din76Error("Innengewinde: Kernlochdurchmesser D1 (DIN 13-1) muss angegeben werden - Bezug von g2")
        if not (0.0 < minor < diameter):
            raise Din76Error("D1 muss zwischen 0 und dem Nenndurchmesser liegen")
        surface = minor
        dg = diameter + row.dg_offset
        reference = diameter
    height = flank_height(external, dg, surface)
    if not (MIN_FLANK_DEG - _EPS <= angle < 90.0):
        raise Din76Error(f"Flankenwinkel {angle}° - die Norm verlangt mindestens {MIN_FLANK_DEG}° zur Achse")
    if isinstance(length_raw, str):
        if length_raw != "max":
            raise Din76Error(f"g2 {length_raw!r} unbekannt (Zahl <= g2 max oder 'max')")
        length = row.g2_max
    else:
        length = length_raw
        if length > row.g2_max + _EPS:
            raise Din76Error(f"g2 {length} ist groesser als g2 max {row.g2_max} ({row.source})")
        if length <= 0.0:
            raise Din76Error("g2 muss positiv sein")
    alpha = math.radians(angle)
    corner = length - height / math.tan(alpha)          # Hilfsabstand: theoretische Ecke Grund/Flanke
    r = row.radius
    if r > height + _EPS:
        raise Din76Error(f"Radius {r} ist groesser als die Freistichtiefe {height:.4f}")
    tangent = r * math.tan(alpha / 2.0)                 # Abstand der Tangentenpunkte von der Ecke Grund/Flanke
    if corner - tangent < r - 1e-9:
        raise Din76Error(f"die beiden Radien r {r} ueberschneiden sich auf dem Freistichgrund (g2 {length}, "
                         f"{angle}°)")
    if height / math.sin(alpha) < tangent - 1e-9:
        raise Din76Error("der Radius r ist laenger als die Flanke")
    # normatives g1: Schnitt der Kontur mit dem Bezug in der Hoehe v_ref ueber dem Grund - auf dem Radius (Hoehe bis
    # r * (1 - cos a)) oder auf der geraden Flanke
    v_ref = (reference - dg) / 2.0 if external else (dg - reference) / 2.0
    arc_top = r * (1.0 - math.cos(alpha))
    if v_ref <= arc_top:
        g1 = corner - tangent + math.sqrt(max(0.0, r * r - (r - v_ref) ** 2))
        g1_on = "arc"
    else:
        g1 = corner + v_ref / math.tan(alpha)
        g1_on = "flank"
    if g1 < row.g1_min - 1e-9:
        raise Din76Error(f"g1 {g1:.4f} < g1 min {row.g1_min} ({row.source}) bei {angle}° und g2 {length} - "
                         f"Flankenwinkel oder g2 anders waehlen")

    # kanonisch: u ab der Stirn, v = Hoehe ueber dem Freistichgrund zur Gewindeoberflaeche hin (beide Seiten gleich)
    def place(u: float, v: float) -> Point:
        rad = (dg / 2.0 + v) if external else (dg / 2.0 - v)
        return (face_z + direction * u, rad)
    corner_face_top = (0.0, height)
    fillet1 = ((0.0, r), (r, 0.0), (r, r))                                   # Stirn -> Grund
    t_bottom = (corner - tangent, 0.0)
    t_flank = (corner + tangent * math.cos(alpha), tangent * math.sin(alpha))
    center2 = (corner - tangent, r)
    flank_end = (length, height)
    mirrored = (direction < 0) != (not external)
    # kanonisch drehen beide Boegen gegen den Uhrzeigersinn (Stirn hinunter -> Grund -> Flanke hinauf); jede Spiegelung
    # (Richtung, Innenseite) kehrt den Drehsinn um
    ccw = not mirrored
    elements: List[Union[Line, Arc]] = []
    if height - r > 1e-12:
        elements.append(Line(place(*corner_face_top), place(*fillet1[0])))
    elements.append(Arc(place(*fillet1[0]), place(*fillet1[1]), place(*fillet1[2]), r, ccw))
    if t_bottom[0] - r > 1e-12:
        elements.append(Line(place(*fillet1[1]), place(*t_bottom)))
    elements.append(Arc(place(*t_bottom), place(*t_flank), place(*center2), r, ccw))
    elements.append(Line(place(*t_flank), place(*flank_end)))
    points = {
        "face_top": place(*corner_face_top), "face_tangent": place(*fillet1[0]), "face_center": place(*fillet1[2]),
        "bottom_start": place(*fillet1[1]), "bottom_end": place(*t_bottom), "bottom_corner": place(corner, 0.0),
        "flank_tangent": place(*t_flank), "flank_center": place(*center2), "flank_end": place(*flank_end),
        "g1_point": place(g1, v_ref),
    }
    return Din76Undercut(row=row, external=external, diameter=diameter, thread_surface=surface,
                         g1_reference=reference, dg=dg, flank_angle_deg=angle, g1=g1, g1_on=g1_on, g2=length,
                         corner_length=corner, radius=r, face_z=face_z, direction=direction,
                         coarse=is_coarse_thread(diameter, pitch), elements=elements, points=points)
