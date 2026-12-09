"""NC-Uebersetzung der DIN-76-Freistichkontur (Aufgabe 19H-1, 2026-10-20).

Isoliertes, Qt-freies Modul - nicht mit dem Generator verbunden. Es uebersetzt nur die Linien und Kreisboegen von
`din76_undercut.Din76Undercut` in G1/G2/G3-Zeilen und prueft Geometrie vor und nach der NC-Rundung. Es erzeugt weder
Werkzeugkorrektur, Anfahr- oder Rueckzugsbewegungen noch Vorschub, Zyklen oder Bearbeitungsstrategie; der Aufrufer
fuehrt das Werkzeug zum Startpunkt (`NcContour.start`) und setzt F.

Konventionen (wie der produktive Generator, `gcode_roughing.py`; Programmkopf `G18 G7 G90 G91.1 G40 G80`):
- G18: Ebene Z/X, Z waagerecht. G7: X-Werte sind Durchmesser, auch die Endpunkte der Boegen.
- G91.1: I/K sind inkrementell vom Bogenstart zum Mittelpunkt. I gehoert zu X und ist IMMER ein Radiuswert - die
  Durchmesserdifferenz zum Mittelpunkt wird halbiert -, K gehoert zu Z und bleibt unveraendert. Ohne die Halbierung
  lehnt LinuxCNC den Bogen ab ("Radius to end of arc differs from radius to start").
- Drehsinn: `Arc.ccw` des Modells gilt in der Ebene "Z nach rechts, r nach oben"; ccw -> G3, sonst G2 (dieselbe
  Zuordnung wie im Generator und in der Wegpruefung). Am installierten rs274 bestaetigt (576
  Programme, alle Formen/Steigungen/Richtungen; ARC_FEED rotation +1 fuer G3, Mittelpunkte wie berechnet).
- Zahlen mit drei Nachkommastellen (`nc_arc.nc_round`). Die Rundung wird KETTENFOERMIG angewandt: Endpunkt eines
  Elements = gerundeter Startpunkt des naechsten, I/K beziehen sich auf den gerundeten Bogenstart - keine Drift.
- Bogenpruefung mit den AUSGEGEBENEN Werten ueber `nc_arc.emitted_arc_problem` (gemessene rs274-Grenzen: Zero-radius
  arc, Radiusabweichung, umgeschlagener Bogen gegen den Sollbogen) - dieselbe Pruefung wie das Netz des Generators
  (`nc_arc.first_invalid_arc`), hier zusaetzlich ueber die ganze Kette.
- `check` (19H-4) prueft den NC-Text ausdruecklich je Element gegen die Normkontur: tatsaechliche Endpunkte (nicht auf
  den Sollkreis projiziert), Mittelpunkt, Start- und Endradius, Drehsinn und den Bewegungswinkel so, wie LinuxCNC ihn
  bildet (`interpreter_sweep`: gleiche Start-/Endrichtung -> Vollkreis). Die Abtastung (`max_deviation`) kommt nur
  zusaetzlich hinzu - sie ist eine numerische Naeherung, kein Beweis der groessten Abweichung.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple, Union

from .din76_undercut import Arc, Din76Error, Din76Undercut, Line
from .nc_arc import ARC_RADIUS_MISMATCH_MM, NC_DECIMALS, ccw_sweep, emitted_arc_problem, first_invalid_arc, nc_round

Point = Tuple[float, float]                 # (z, x) - x als Durchmesser (G7)

# Eigene Obergrenze der Konturabweichung nach der Rundung (keine LinuxCNC-Groesse):
MAX_CONTOUR_DEVIATION = 0.003               # Abstand der NC-Kontur von der exakten Kontur, mm


class Din76NcError(Din76Error):
    """Kontur laesst sich nicht verlustarm in G-Code uebersetzen - nichts wird still angepasst."""


@dataclass(frozen=True)
class NcSegment:
    kind: str                               # "line" | "arc"
    start: Point                            # gerundet, (z, x_durchmesser)
    end: Point                              # gerundet
    code: str                               # fertige Zeile, z. B. "G3 X30.000 Z-1.000 I-0.200 K0.000"
    i: Optional[float] = None               # nur Bogen: gerundet wie ausgegeben (Radiuswert)
    k: Optional[float] = None
    ccw: Optional[bool] = None


@dataclass(frozen=True)
class NcContour:
    start: Point                            # (z, x_durchmesser) - vom Aufrufer anzufahren
    segments: Tuple[NcSegment, ...]
    max_endpoint_deviation: float           # groesste Abweichung eines gerundeten Endpunkts je Achse
    max_radius_mismatch: float              # groesster Unterschied Start-/Endradius eines gerundeten Bogens

    def lines(self) -> List[str]:
        return [segment.code for segment in self.segments]


def _round(value: float) -> float:
    rounded = nc_round(value)
    return 0.0 if rounded == 0.0 else rounded   # kein "-0.000"


def _fmt(value: float) -> str:
    return f"{_round(value):.{NC_DECIMALS}f}"


def _finite_point(name: str, point: Sequence[float]) -> Point:
    z, x = float(point[0]), float(point[1])
    if not (math.isfinite(z) and math.isfinite(x)):
        raise Din76NcError(f"{name}: Koordinaten sind nicht endlich")
    return z, x


def translate(undercut: Din76Undercut) -> NcContour:
    """Freistichkontur -> G1/G2/G3 in G18/G7/G91.1 (Reihenfolge Stirn -> Gewinde wie `undercut.elements`)."""
    elements = undercut.in_diameter()
    if not elements:
        raise Din76NcError("Freistich ohne Konturelemente")
    start = _finite_point("Start", elements[0].start)
    cursor = (_round(start[0]), _round(start[1]))
    first = cursor
    segments: List[NcSegment] = []
    worst_end = max(abs(cursor[0] - start[0]), abs(cursor[1] - start[1]))
    worst_radius = 0.0
    for index, element in enumerate(elements, 1):
        exact_start = _finite_point(f"Element {index} Start", element.start)
        if index > 1 and math.dist(exact_start, elements[index - 2].end) > 1e-9:
            raise Din76NcError(f"Element {index} schliesst nicht an das vorige an")
        end_exact = _finite_point(f"Element {index} Ende", element.end)
        end = (_round(end_exact[0]), _round(end_exact[1]))
        worst_end = max(worst_end, abs(end[0] - end_exact[0]), abs(end[1] - end_exact[1]))
        if isinstance(element, Line):
            if end == cursor:
                continue                                       # nach der Rundung ohne Laenge
            segments.append(NcSegment("line", cursor, end, f"G1 X{_fmt(end[1])} Z{_fmt(end[0])}"))
        else:
            centre = _finite_point(f"Element {index} Mittelpunkt", element.center)
            # I: Radiuswert (Durchmesserdifferenz halbiert), K: Z unveraendert - bezogen auf den GERUNDETEN Start
            i = _round((centre[1] - cursor[1]) / 2.0)
            k = _round(centre[0] - cursor[0])
            # Pruefung mit den ausgegebenen Werten, Punkte fuer nc_arc als (X-Durchmesser, Z); Sollbogen exakt
            exact_sweep = ccw_sweep((exact_start[1] / 2.0, exact_start[0]), (end_exact[1] / 2.0, end_exact[0]),
                                    (centre[1] / 2.0, centre[0]), bool(element.ccw))
            problem = emitted_arc_problem((cursor[1], cursor[0]), (end[1], end[0]), i, k, bool(element.ccw),
                                          expected_sweep=exact_sweep)
            if problem is not None:
                reason, r1, r2 = problem
                raise Din76NcError(f"Element {index}: Bogen mit den ausgegebenen Werten ungueltig ({reason}; "
                                   f"Start-/Endradius {r1:.4f}/{r2:.4f} mm, Grenze Abweichung "
                                   f"{ARC_RADIUS_MISMATCH_MM} mm)")
            r1, r2 = _radii(cursor, end, i, k)
            worst_radius = max(worst_radius, abs(r1 - r2))
            segments.append(NcSegment(
                "arc", cursor, end,
                f"{'G3' if element.ccw else 'G2'} X{_fmt(end[1])} Z{_fmt(end[0])} I{_fmt(i)} K{_fmt(k)}",
                i, k, bool(element.ccw)))
        cursor = end
    return NcContour(first, tuple(segments), worst_end, worst_radius)


def _radii(start: Point, end: Point, i: float, k: float) -> Tuple[float, float]:
    """Radien Mittelpunkt -> Start und -> Ende mit den ausgegebenen Werten (Z und X/2)."""
    centre = (start[0] + k, start[1] / 2.0 + i)
    return (math.hypot(start[0] - centre[0], start[1] / 2.0 - centre[1]),
            math.hypot(end[0] - centre[0], end[1] / 2.0 - centre[1]))


# --- Rueckwaertsrechnung aus dem Text und Abweichung -----------------------------------------------------------------

# Einzig unterstuetztes Format - genau das, was `translate` schreibt: "G1 X.. Z.." bzw. "G2|G3 X.. Z.. I.. K..",
# Zahlen mit genau drei Nachkommastellen, ein Leerzeichen als Trenner, nichts sonst (keine Kommentare, keine weiteren
# Woerter, keine Exponenten, kein "G3.1").
_NUM = r"(-?[0-9]+\.[0-9]{%d})" % NC_DECIMALS
_LINE_FORMAT = re.compile(r"G1 X%s Z%s" % (_NUM, _NUM))
_ARC_FORMAT = re.compile(r"G([23]) X%s Z%s I%s K%s" % (_NUM, _NUM, _NUM, _NUM))


def parse_line(raw: str) -> Tuple[int, float, float, Optional[float], Optional[float]]:
    """(G, X, Z, I, K) einer Zeile im unterstuetzten Format; alles andere wird abgelehnt, nichts ignoriert."""
    if not isinstance(raw, str):
        raise Din76NcError(f"Zeile ist kein Text: {raw!r}")
    m = _LINE_FORMAT.fullmatch(raw)
    if m:
        values = (1, float(m.group(1)), float(m.group(2)), None, None)
    else:
        m = _ARC_FORMAT.fullmatch(raw)
        if not m:
            raise Din76NcError(f"Zeile nicht im unterstuetzten Format (G1 X Z bzw. G2/G3 X Z I K, drei "
                               f"Nachkommastellen, keine weiteren Woerter): {raw!r}")
        values = (int(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4)), float(m.group(5)))
    if any(v is not None and not math.isfinite(v) for v in values[1:]):
        raise Din76NcError(f"Zeile mit nicht endlicher Zahl: {raw!r}")
    return values


def replay(lines: Sequence[str], start: Point) -> List[Union[Line, Arc]]:
    """Liest die erzeugten Zeilen wie ein Interpreter (G7, G91.1) zurueck in Elemente (z, r) mit r als RADIUS.
    Bewusst nur aus dem Text - unabhaengig von den Zwischenwerten der Uebersetzung. Streng: nur das Format von
    `translate` (`parse_line`), endlicher Startpunkt. Der Radius eines Bogens ist der Startradius; der tatsaechliche
    Endpunkt bleibt unveraendert (er kann neben dem Kreis liegen - `check` prueft das ausdruecklich)."""
    z, x = _finite_point("Startpunkt", start)
    out: List[Union[Line, Arc]] = []
    for raw in lines:
        code, nx, nz, i, k = parse_line(raw)
        p0, p1 = (z, x / 2.0), (nz, nx / 2.0)
        if code == 1:
            out.append(Line(p0, p1))
        else:
            centre = (z + k, x / 2.0 + i)
            out.append(Arc(p0, p1, centre, math.hypot(p0[0] - centre[0], p0[1] - centre[1]), code == 3))
        z, x = nz, nx
    return out


CART_FUZZ = 1.0e-8                          # LinuxCNC posemath.h (pmCircleInit), Kreuzprodukt-Schwelle
CIRCLE_FUZZ = 1.0e-6                        # Ersatz fuer einen verbleibenden Nullwinkel


def interpreter_sweep(start: Point, end: Point, centre: Point, ccw: bool) -> float:
    """Bewegungswinkel (0 < w <= 2 pi) eines Bogens, wie LinuxCNC ihn bildet (`pmCircleInit`, _posemath.c):
    Der Endvektor wird zuerst auf den Startradius normiert (auch bei Spiralen). Danach folgt
    acos(Skalarprodukt / r^2); liegt das Kreuzprodukt in Drehrichtung unter
    CART_FUZZ (Ende auf derselben oder der rueckwaertigen Seite), wird 2 pi - Winkel gefahren; liegen Start und Ende
    naeher als CART_FUZZ beieinander, ein Vollkreis. Punkte in (z, r) mit Radius; ccw gegen den Uhrzeigersinn in
    (Z nach rechts, r nach oben) = G3."""
    sz, sr = start[0] - centre[0], start[1] - centre[1]
    ez, er = end[0] - centre[0], end[1] - centre[1]
    radius2 = sz * sz + sr * sr
    if radius2 <= 0.0:
        return 2.0 * math.pi
    radius = math.sqrt(radius2)
    end_radius = math.sqrt(ez * ez + er * er)
    if end_radius > 0.0:
        # Gleiche Operationsfolge wie pmCartUnit und pmCartScalMult, auch an den Fuzz-Grenzen.
        ez, er = (ez / end_radius) * radius, (er / end_radius) * radius
    dot = (sz * ez + sr * er) / (radius * radius)
    angle = 0.0 if dot > 1.0 else (math.pi if dot < -1.0 else math.acos(dot))
    cross = (sz * er - sr * ez) * (1.0 if ccw else -1.0)
    if cross < CART_FUZZ:
        angle = 2.0 * math.pi - angle
    if math.sqrt((end[0] - start[0])**2 + (end[1] - start[1])**2) < CART_FUZZ:
        angle = 2.0 * math.pi
    if angle == 0.0:
        angle = CIRCLE_FUZZ / 2.0
    return angle


def _distance_to_line(p: Point, a: Point, b: Point) -> float:
    dz, dr = b[0] - a[0], b[1] - a[1]
    length2 = dz * dz + dr * dr
    t = 0.0 if length2 == 0.0 else max(0.0, min(1.0, ((p[0] - a[0]) * dz + (p[1] - a[1]) * dr) / length2))
    return math.hypot(p[0] - (a[0] + t * dz), p[1] - (a[1] + t * dr))


def _angle_on_arc(arc: Arc, p: Point) -> bool:
    """Liegt der Winkel von p (um den Mittelpunkt) innerhalb des Bogens (Drehsinn ccw: Z nach rechts, r nach oben)?"""
    def ang(q: Point) -> float:
        return math.atan2(q[1] - arc.center[1], q[0] - arc.center[0])
    a0, a1, ap = ang(arc.start), ang(arc.end), ang(p)
    sweep = (a1 - a0) % (2 * math.pi) if arc.ccw else -((a0 - a1) % (2 * math.pi))
    offset = (ap - a0) % (2 * math.pi) if arc.ccw else -((a0 - ap) % (2 * math.pi))
    return abs(offset) <= abs(sweep) + 1e-12


def _distance_to_arc(p: Point, arc: Arc) -> float:
    radius = math.hypot(arc.start[0] - arc.center[0], arc.start[1] - arc.center[1])
    if _angle_on_arc(arc, p):
        return abs(math.hypot(p[0] - arc.center[0], p[1] - arc.center[1]) - radius)
    return min(math.hypot(p[0] - arc.start[0], p[1] - arc.start[1]), math.hypot(p[0] - arc.end[0], p[1] - arc.end[1]))


def _samples(element: Union[Line, Arc], steps: int) -> List[Point]:
    if isinstance(element, Line):
        return [(element.start[0] + (element.end[0] - element.start[0]) * t / steps,
                 element.start[1] + (element.end[1] - element.start[1]) * t / steps) for t in range(steps + 1)]
    a0 = math.atan2(element.start[1] - element.center[1], element.start[0] - element.center[0])
    a1 = math.atan2(element.end[1] - element.center[1], element.end[0] - element.center[0])
    sweep = (a1 - a0) % (2 * math.pi) if element.ccw else -((a0 - a1) % (2 * math.pi))
    radius = math.hypot(element.start[0] - element.center[0], element.start[1] - element.center[1])
    return [(element.center[0] + radius * math.cos(a0 + sweep * t / steps),
             element.center[1] + radius * math.sin(a0 + sweep * t / steps)) for t in range(steps + 1)]


def max_deviation(exact_elements: Sequence[Union[Line, Arc]], replayed: Sequence[Union[Line, Arc]],
                  steps: int = 200) -> float:
    """Groesster Abstand der zurueckgelesenen NC-Kontur von der exakten Kontur UND umgekehrt (beide Elemente in
    (z, r) mit Radius, wie `Din76Undercut.elements`) - NUMERISCHE ABTASTUNG mit `steps` Punkten je Element, kein
    mathematischer Beweis der groessten Abweichung. Boegen werden mit dem Startradius abgetastet; Endpunkte neben dem
    Kreis und Vollkreise prueft erst `check` ausdruecklich."""
    if isinstance(steps, bool) or not isinstance(steps, int) or steps <= 0:
        raise Din76NcError(f"steps muss eine positive ganze Zahl sein, nicht {steps!r}")
    def one_way(source: Sequence[Union[Line, Arc]], target: Sequence[Union[Line, Arc]]) -> float:
        worst = 0.0
        for element in source:
            for p in _samples(element, steps):
                worst = max(worst, min(_distance_to_line(p, e.start, e.end) if isinstance(e, Line)
                                       else _distance_to_arc(p, e) for e in target))
        return worst
    return max(one_way(exact_elements, replayed), one_way(replayed, exact_elements))


def _validated_limit(name: str, value: object) -> float:
    """Pruefgrenze: nur echte Zahlen (kein bool, kein Text), endlich, >= 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Din76NcError(f"{name} muss eine Zahl sein, nicht {value!r}")
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise Din76NcError(f"{name} muss eine endliche Zahl >= 0 sein, nicht {value!r}")
    return number


def _expected_pairs(exact: Sequence[Union[Line, Arc]], nc: Sequence[Union[Line, Arc]],
                    tolerance: float) -> List[Tuple[Union[Line, Arc], Union[Line, Arc]]]:
    """Ordnet jedem NC-Element das Normelement zu. Uebersprungen werden nur Normlinien, die kuerzer als zwei
    Rundungsschritte sind (fallen beim Uebersetzen weg); jede andere Abweichung in Anzahl oder Art ist ein Fehler."""
    pairs, j = [], 0
    for element in exact:
        if j < len(nc) and type(nc[j]) is type(element) and math.dist(nc[j].end, element.end) <= tolerance:
            pairs.append((element, nc[j]))
            j += 1
        elif isinstance(element, Line) and math.dist(element.start, element.end) <= 2.0 * 10.0 ** -NC_DECIMALS:
            continue
        else:
            raise Din76NcError(f"NC-Element {j + 1} passt nicht zum Normelement ({type(element).__name__}, Ende "
                               f"{element.end}) - Art, Reihenfolge oder Endpunkt weicht ab")
    if j != len(nc):
        raise Din76NcError(f"{len(nc) - j} NC-Element(e) ohne Gegenstueck in der Normkontur")
    return pairs


def check(undercut: Din76Undercut, contour: Optional[NcContour] = None, *,
          max_contour_deviation: float = MAX_CONTOUR_DEVIATION, steps: int = 200) -> Dict[str, float]:
    """Geometrie vor und nach der Rundung, aus dem NC-TEXT (nicht aus Metadaten der Uebersetzung):
    1. Format streng (`parse_line`), Startpunkt endlich, Bogennetz des Generators (`nc_arc.first_invalid_arc`).
    2. Je Element ausdruecklich gegen die Normkontur: Start und tatsaechlicher Endpunkt, bei Boegen Mittelpunkt,
       Start- und Endradius, Drehsinn und Bewegungswinkel wie LinuxCNC (`interpreter_sweep`, gleiche Richtung von
       Start und Ende -> Vollkreis) - jeweils hoechstens `max_contour_deviation` (Winkel: Bogenlaenge auf dem Radius).
    3. Zusaetzlich die Abtastung `max_deviation` (numerisch, kein Beweis).
    Wirft Din76NcError mit dem ersten Verstoss. Rueckgabe: Kennzahlen (mm) aus dem geprueften Text."""
    tolerance = _validated_limit("max_contour_deviation", max_contour_deviation)
    if isinstance(steps, bool) or not isinstance(steps, int) or steps <= 0:
        raise Din76NcError(f"steps muss eine positive ganze Zahl sein, nicht {steps!r}")
    contour = contour or translate(undercut)
    start = _finite_point("Startpunkt", contour.start)
    lines = contour.lines()
    net = first_invalid_arc([f"G1 X{_fmt(start[1])} Z{_fmt(start[0])}"] + lines)
    if net is not None:
        raise Din76NcError(f"Netz des Generators (nc_arc.first_invalid_arc) lehnt {net[0]!r} ab: {net[1]}")
    back = replay(lines, start)
    exact = list(undercut.elements)
    if not exact:
        raise Din76NcError("Normkontur ohne Elemente")
    if math.dist((start[0], start[1] / 2.0), exact[0].start) > tolerance:
        raise Din76NcError(f"NC-Start {start} weicht vom Normstart ab")
    worst_end = worst_radius = 0.0
    for index, (norm, nc) in enumerate(_expected_pairs(exact, back, tolerance), 1):
        worst_end = max(worst_end, math.dist(nc.start, norm.start), math.dist(nc.end, norm.end))
        if math.dist(nc.start, norm.start) > tolerance or math.dist(nc.end, norm.end) > tolerance:
            raise Din76NcError(f"Element {index}: Endpunkt weicht um mehr als {tolerance} mm ab")
        if isinstance(nc, Arc):
            r1 = math.dist(nc.start, nc.center)
            r2 = math.dist(nc.end, nc.center)
            worst_radius = max(worst_radius, abs(r1 - r2))
            if nc.ccw != norm.ccw:
                raise Din76NcError(f"Element {index}: Drehsinn {'G3' if nc.ccw else 'G2'} gegen die Normkontur")
            if math.dist(nc.center, norm.center) > tolerance or abs(r1 - norm.radius) > tolerance \
                    or abs(r2 - norm.radius) > tolerance:
                raise Din76NcError(f"Element {index}: Mittelpunkt/Radius weicht ab (Start-/Endradius {r1:.4f}/"
                                   f"{r2:.4f} mm, Norm {norm.radius} mm)")
            moved = interpreter_sweep(nc.start, nc.end, nc.center, nc.ccw)
            wanted = interpreter_sweep(norm.start, norm.end, norm.center, norm.ccw)
            if abs(moved - wanted) * norm.radius > tolerance + 1e-12:
                raise Din76NcError(f"Element {index}: LinuxCNC faehrt {math.degrees(moved):.3f}° statt "
                                   f"{math.degrees(wanted):.3f}° (Vollkreis bzw. falscher Bogen)")
    deviation = max_deviation(exact, back, steps)
    if deviation > tolerance + 1e-12:
        raise Din76NcError(f"NC-Kontur weicht um {deviation:.4f} mm von der Normkontur ab (Grenze {tolerance} mm)")
    return {"contour_deviation": deviation, "endpoint_deviation": worst_end, "radius_mismatch": worst_radius}


def translate_to_lines(undercut: Din76Undercut) -> List[str]:
    return translate(undercut).lines()
