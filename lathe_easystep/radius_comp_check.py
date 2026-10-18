"""Geometrische Vorpruefung der Schneidenradiuskorrektur (G41.1/G42.1) fuer Innenkonturen mit DIN-Freistich.

Hintergrund: LES schaltete die Korrektur bei Innenfreistichen bisher pauschal ab (Steuerpunkt auf der
Sollkontur, `internal_relief_no_radius_comp`). Lokale RS274-Laeufe (LinuxCNC 2.10.0~pre2) zeigten, dass konkave
Innenkonturen nicht grundsaetzlich scheitern; Fehler entstehen bei zu kleinen Konturboegen und wenn
Korrekturuebergaenge ein Anschlusssegment aufbrauchen. Ein falsches G41.1/G42.1 wird dagegen anstandslos
interpretiert und schneidet eine falsche Kontur.

Geprueft wird die TATSAECHLICH AUSGEGEBENE Bahn (`check_emitted_compensation`): die G-Code-Zeilen ab dem
G41.1/G42.1 bis zur ersten Bewegung nach G40 werden mit den ausgegebenen, auf 3 Nachkommastellen gerundeten
Koordinaten (X als Durchmesser, I/K als Radius/Z-Versatz) gelesen. Damit gelten Anfahrt, Konturuebergaenge, Abwahl
und Rueckzug und es gibt keine Abweichung zwischen geprueftem und ausgegebenem Weg: Segmente, die durch die Rundung
verschwinden, sind in der Ausgabe nicht vorhanden; Segmente, die durch die Rundung entstehen oder bleiben, werden
mitgeprueft (es gibt keinen Mindestlaengen-Filter mehr; nur exakt gleiche Koordinaten sind eine Nullbewegung).
Laesst sich die Bahn nicht sicher lesen, ist das ein Fehler (`CompUnverifiable`), nie ein stillschweigendes Freigeben.

Das Modell ist ein Rechenmodell, KEIN Ersatz fuer den Interpreter:
- Harte Grenzen sind geometrisch: Versatzbogen R - r und Restlaenge nach den Korrekturuebergaengen muessen groesser
  als `GEOMETRY_MARGIN_MM` sein (2 Ausgabeschritte: jede Koordinate ist auf 0,001 gerundet, Laengen/Radien
  schwanken damit um bis zu etwa 0,002). Der Eintrittsweg muss laenger als r sein (Interpreterregel fuer den
  Korrektureintritt, im Programm bereits bestaetigt), der Abwahlweg laenger als 2r (bestehende Regel).
- Darueber liegt eine ausdrueckliche, NICHT kalibrierte Reserve (`RESERVE_OFFSET_ARC_MM`, `RESERVE_REMAINING_MM`),
  weil keine Interpretermessreihe vorliegt. Faelle, die nur an der Reserve scheitern, tragen `hard=False` und sind
  in doc/RADIUSKORREKTUR_INNENFREISTICH.md als lokal zu pruefen gefuehrt (moeglicherweise unnoetig gesperrt).
- Konkave Uebergaenge werden mit der exakten Linien-Formel r*tan(Delta/2) abgezogen; bei Bogenbeteiligung ist das eine
  Naeherung ueber den Tangentenwinkel.
Ein bestandener Check beweist weder die Interpreter-Akzeptanz noch die Massgenauigkeit.

Koordinaten: Primitive tragen X als Durchmesser (G7) und Z; intern wird auf (Radius, Z) umgerechnet. Die Ebene G18
liegt mit Z waagerecht (+Z rechts) und X senkrecht (+X oben). "Links" der Fahrtrichtung ist G41.1, "rechts" G42.1.
In (r, z)-Komponenten ist die linke Normale zu t = (tr, tz) gleich (tz, -tr): Fahrt in -Z -> links = -r (Achsseite).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

NC_RESOLUTION_MM = 0.001                    # Ausgabeaufloesung (`:.3f`)
GEOMETRY_MARGIN_MM = 2.0 * NC_RESOLUTION_MM  # harte Grenze: Rundungsunsicherheit von Laengen und Radien
# Reserve (kalibriert 2026-10-15, lokal rs274 + Schneidenkreismodell, r 0,05..1,2, beide Richtungen, schraege Boegen
# mit I/K-Rundung): rs274 akzeptiert jeden Versatzbogen bzw. jede Restlaenge ab +0,0005 mm, lehnt negative ab und
# entscheidet bei genau 0 zufaellig (Gleitkommarauschen); Ueberabtrag hoechstens 0,0005 mm. Die bisherigen 0,05 / 0,01
# waren dadurch nicht begruendet - es bleibt die harte Grenze `GEOMETRY_MARGIN_MM` (4-fach ueber der kleinsten
# gemessenen Annahme, zwei Ausgabeschritte).
RESERVE_OFFSET_ARC_MM = GEOMETRY_MARGIN_MM  # Versatzbogen R - r mindestens (bis 2026-10-15: 0,05)
RESERVE_REMAINING_MM = GEOMETRY_MARGIN_MM   # Restlaenge eines Segments (bis 2026-10-15: 0,01)
# Ersatzkehle fuer nicht erreichbare konkave Boegen (R <= r): R' = r + FILLET_MARGIN_MM. Zwei harte Grenzen, damit der
# ausgegebene Versatzbogen trotz Rundung der Koordinaten (bis ~0,0007) sicher ueber der harten Grenze liegt.
FILLET_MARGIN_MM = 2.0 * GEOMETRY_MARGIN_MM
MIN_OFFSET_ARC_MM = RESERVE_OFFSET_ARC_MM   # alte Namen
MIN_REMAINING_MM = RESERVE_REMAINING_MM
NEGLIGIBLE_MM = 1e-9                        # nur exakt gleiche Koordinaten sind eine Nullbewegung
_TANGENT_RAD = 1e-3                         # unterhalb: tangentialer Anschluss
_REVERSAL_RAD = math.pi - 1e-3              # oberhalb: Umkehr (Spitze)

KIND_SIDE = "side"
KIND_ARC_TOO_SMALL = "arc_too_small"
KIND_SEGMENT_CONSUMED = "segment_consumed"
KIND_REVERSAL = "reversal"
KIND_ENTRY = "entry"
KIND_EXIT = "exit"                      # Abwahlweg (programmiert) nicht laenger als 2r
KIND_EXIT_GOUGE = "exit_gouge"          # Schneidenmittelpunkt-Weg der Abwahl unterschreitet r zur Kontur (Überabtrag)
KIND_ENTRY_GOUGE = "entry_gouge"        # dasselbe fuer die Eintrittsbewegung nach G41.1/G42.1 (2026-10-15)

# Einordnung eines Befunds (wird bis in die Meldung getragen):
BASIS_GEOMETRY = "geometry"   # nachweislich unmoeglich: Versatzbogen <= 0 bzw. Segment ganz aufgebraucht, falsche Seite, ...
BASIS_ROUNDING = "rounding"   # innerhalb der Rundungs-/Rechenunsicherheit der 3-Stellen-Ausgabe (0 .. GEOMETRY_MARGIN_MM)
BASIS_RESERVE = "reserve"     # geometrisch moeglich, aber unter der nicht kalibrierten Sicherheitsreserve


class CompUnverifiable(ValueError):
    """Die ausgegebene Bahn laesst sich nicht sicher lesen/modellieren (`line` = betreffende NC-Zeile)."""

    def __init__(self, line: str):
        super().__init__(line)
        self.line = line


@dataclass(frozen=True)
class CompProblem:
    """Erstes nicht unterstuetztes Element: `x` als Durchmesser, `z`; need/have in mm (Bedeutung je kind).
    `basis` ordnet ein: BASIS_GEOMETRY / BASIS_ROUNDING (zusammen `hard=True`) oder BASIS_RESERVE (`hard=False`:
    scheitert nur an der nicht kalibrierten Reserve, nicht an der Geometrie)."""
    kind: str
    index: int
    x: float
    z: float
    need: float
    have: float
    hard: bool = True
    basis: str = BASIS_GEOMETRY


@dataclass(frozen=True)
class _Prim:
    kind: str                         # line | arc
    start: Tuple[float, float]        # (r, z)
    end: Tuple[float, float]
    t_start: Tuple[float, float]      # Einheitstangente (tr, tz)
    t_end: Tuple[float, float]
    length: float
    center: Optional[Tuple[float, float]] = None
    radius: float = 0.0
    sweep: float = 0.0


def _unit(a: Tuple[float, float], b: Tuple[float, float]) -> Optional[Tuple[float, float]]:
    d = (b[0] - a[0], b[1] - a[1])
    n = math.hypot(*d)
    return None if n < 1e-12 else (d[0] / n, d[1] / n)


def _arc_prim(p1, p2, c, ccw: bool) -> Optional[_Prim]:
    """Bogen wie `contour_features._tessellate_arc`: Winkel atan2(z - cz, r - cr), G3 (`ccw`) laeuft mit
    fallendem Winkel in dieser (Radius-X, Z)-Darstellung."""
    radius = math.hypot(p1[0] - c[0], p1[1] - c[1])
    if radius < 1e-9:
        return None
    direction = -1.0 if ccw else 1.0
    a0 = math.atan2(p1[1] - c[1], p1[0] - c[0])
    a1 = math.atan2(p2[1] - c[1], p2[0] - c[0])
    sweep = ((a1 - a0) * direction) % (2.0 * math.pi)
    if sweep < 1e-9:
        sweep = 2.0 * math.pi

    def tangent(a: float) -> Tuple[float, float]:
        return (-math.sin(a) * direction, math.cos(a) * direction)

    return _Prim("arc", p1, p2, tangent(a0), tangent(a1), radius * sweep, c, radius, sweep)


def _prims(primitives: Sequence[Dict[str, object]]) -> List[Tuple[int, _Prim]]:
    out: List[Tuple[int, _Prim]] = []
    for index, item in enumerate(primitives or []):
        if not isinstance(item, dict) or item.get("p1") is None or item.get("p2") is None:
            continue
        p1 = (float(item["p1"][0]) / 2.0, float(item["p1"][1]))
        p2 = (float(item["p2"][0]) / 2.0, float(item["p2"][1]))
        if str(item.get("type")) == "arc":
            center = item.get("c") or item.get("center")
            if center is None:
                continue
            prim = _arc_prim(p1, p2, (float(center[0]) / 2.0, float(center[1])), bool(item.get("ccw")))
        else:
            t = _unit(p1, p2)
            prim = None if t is None or math.dist(p1, p2) < NEGLIGIBLE_MM else _Prim("line", p1, p2, t, t, math.dist(p1, p2))
        if prim is not None:
            out.append((index, prim))
    return out


def _left(t: Tuple[float, float]) -> Tuple[float, float]:
    return (t[1], -t[0])


def _is_left(tool_normal) -> bool:
    """Ist `tool_normal` die G41.1-Normale (links der Fahrtrichtung)?"""
    probe = tool_normal((0.0, -1.0))
    return probe == _left((0.0, -1.0))


def _basis(value: float, floor: float) -> str:
    """value <= 0: geometrisch unmoeglich; unter `floor`: Rundungsunsicherheit; sonst nur Reserve."""
    if value <= 1e-9:                                   # exakt aufgebraucht (Gleitkomma-Nullrest eingeschlossen)
        return BASIS_GEOMETRY
    return BASIS_ROUNDING if value < floor else BASIS_RESERVE


def _centre_offset(radius: float, orientation: int) -> Tuple[float, float]:
    """(dr, dz) vom Steuerpunkt zum Schneidenmittelpunkt (LinuxCNC `latheorigin`, wie
    `jaw_limit.nose_center_offset`; Test haelt beide gleich)."""
    d_r = radius if orientation in (1, 2, 6) else (-radius if orientation in (3, 4, 8) else 0.0)
    d_z = radius if orientation in (2, 3, 7) else (-radius if orientation in (1, 4, 5) else 0.0)
    return d_r, d_z


def _polyline(prim: _Prim, step: float = math.radians(2.0)) -> List[Tuple[float, float]]:
    if prim.kind == "line":
        return [prim.start, prim.end]
    direction = -1.0 if prim.sweep and prim.t_start and _is_ccw(prim) else 1.0
    a0 = math.atan2(prim.start[1] - prim.center[1], prim.start[0] - prim.center[0])
    n = max(2, int(math.ceil(prim.sweep / step)) + 1)
    return [(prim.center[0] + prim.radius * math.cos(a0 + direction * prim.sweep * i / (n - 1)),
             prim.center[1] + prim.radius * math.sin(a0 + direction * prim.sweep * i / (n - 1))) for i in range(n)]


def _is_ccw(prim: _Prim) -> bool:
    """G3-Bogen? In (r, z)-Darstellung laeuft er mit fallendem Winkel (siehe `_arc_prim`): Tangente = (-sin a, cos a)*dir."""
    a0 = math.atan2(prim.start[1] - prim.center[1], prim.start[0] - prim.center[0])
    return prim.t_start[0] * -math.sin(a0) + prim.t_start[1] * math.cos(a0) < 0.0


def _segment_distance(p: Tuple[float, float], q: Tuple[float, float], a: Tuple[float, float],
                      b: Tuple[float, float]) -> float:
    """Kleinster Abstand der Strecken pq und ab (2D)."""
    def point_seg(pt, s0, s1) -> float:
        dx, dz = s1[0] - s0[0], s1[1] - s0[1]
        den = dx * dx + dz * dz
        t = 0.0 if den < 1e-18 else max(0.0, min(1.0, ((pt[0] - s0[0]) * dx + (pt[1] - s0[1]) * dz) / den))
        return math.hypot(pt[0] - (s0[0] + t * dx), pt[1] - (s0[1] + t * dz))

    d1, d2 = (q[0] - p[0], q[1] - p[1]), (b[0] - a[0], b[1] - a[1])
    cross = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(cross) > 1e-15:
        t = ((a[0] - p[0]) * d2[1] - (a[1] - p[1]) * d2[0]) / cross
        u = ((a[0] - p[0]) * d1[1] - (a[1] - p[1]) * d1[0]) / cross
        if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
            return 0.0
    return min(point_seg(p, a, b), point_seg(q, a, b), point_seg(a, p, q), point_seg(b, p, q))


def _exit_centre_path(prims: List[Tuple[int, _Prim]], tool_normal, ex: _Prim, r: float,
                      orientation: int) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """Mittelpunktweg der Abwahl: C = letzter Konturpunkt + r*Werkzeugnormale (Schneidenmittelpunkt am Satzende,
    LinuxCNC schliesst den letzten korrigierten Satz am Versatzpunkt ab) -> programmiertes Ziel + Versatz(Q)."""
    last = prims[-1][1]
    n = tool_normal(last.t_end)
    c0 = (last.end[0] + r * n[0], last.end[1] + r * n[1])
    d_r, d_z = _centre_offset(r, orientation)
    return c0, (ex.end[0] + d_r, ex.end[1] + d_z)


def _exit_clearance(prims: List[Tuple[int, _Prim]], tool_normal, ex: _Prim, r: float, orientation: int) -> float:
    """Kleinster Abstand des Mittelpunktwegs der Abwahl zur geschuetzten Grenze (2026-10-15): die korrigierte
    Kontur selbst UND ihre Verlaengerung ueber das Konturende hinaus (Tangente am Ende). Hinter dem Ende ist der
    Materialstand hier nicht bekannt - es wird nicht angenommen, dass er frei ist (z. B. Endwand einer Innenkontur,
    hinter der noch Material steht: lokaler Befund fg008, Q1, r=0,4: Kreis 0,27 mm hinter der Endwand).
    Der Kreis (Radius r) bleibt genau dann ausserhalb, wenn dieser Abstand nicht kleiner als r ist: der Weg beginnt
    tangential (Abstand r) auf der freien Seite und muesste die Grenze sonst kreuzen. Die Verlaengerung ist so lang
    gewaehlt, dass der Kreis entlang des ganzen Wegs keinen weiter entfernten Punkt erreichen kann."""
    c0, c1 = _exit_centre_path(prims, tool_normal, ex, r, orientation)
    last = prims[-1][1]
    reach = math.dist(c0, c1) + 2.0 * r + 1.0
    boundary = [(last.end, (last.end[0] + reach * last.t_end[0], last.end[1] + reach * last.t_end[1]))]
    for _idx, prim in prims:
        pts = _polyline(prim)
        boundary.extend(zip(pts, pts[1:]))
    return min(_segment_distance(c0, c1, a, b) for a, b in boundary)


def _entry_clearance(prims: List[Tuple[int, _Prim]], tool_normal, r: float, orientation: int,
                     extension: bool = False, air: int = 0) -> float:
    """Eintritt (2026-10-15, Spiegelbild der Abwahl; lokal mit rs274 belegt): der Mittelpunkt faehrt von Start +
    Versatz(Q) (Steuerpunkt vor G41.1/G42.1) gerade zum korrigierten Konturanfang P0 + r*Normale des ersten
    Kontursegments. Kleinster Abstand dieses Wegs zur Kontur (ohne die Eintrittsbewegung selbst) und zu ihrer
    Verlaengerung rueckwaerts ueber den Konturanfang hinaus, wenn `extension` (Konturanfang im Werkstueck, z. B.
    rueckwaerts an einer Endwand: Material davor nicht als frei angenommen; vor der Stirn liegt er in Luft).
    Befund: rueckwaerts an einer Endwand mit Q1/Q4/Q5/Q6/Q8 lag der Startmittelpunkt hinter der Wand (bis 0,48 mm).
    `air`: so viele Elemente nach der Eintrittsbewegung liegen in Luft und sind keine Materialgrenze (aussen die Anfahrt
    entlang Rohteil-Ø vor der Rohteilstirn, wenn der Konturanfang unter dem Rohteil liegt; 2026-10-16)."""
    entry, first = prims[0][1], prims[1][1]
    d_r, d_z = _centre_offset(r, orientation)
    c0 = (entry.start[0] + d_r, entry.start[1] + d_z)
    n = tool_normal(first.t_start)
    c1 = (first.start[0] + r * n[0], first.start[1] + r * n[1])
    # LinuxCNC (lokal mit rs274 belegt, 5 Faelle G41.1/G42.1, radial/schraeg): die Eintrittsbewegung wird wie ein
    # korrigierter Satz abgeschlossen - ihr Ende ist der Eckpunkt zwischen der um r versetzten Eintrittsgeraden und dem
    # versetzten ersten Segment: konkav deren Schnittpunkt, konvex Anfang + r*Normale der Eintrittsrichtung (danach
    # umfaehrt der Mittelpunkt den Anfang im Abstand r). Liegt der Start auf der Geraden des ersten Segments, ist das
    # Anfang + r*Normale.
    p0, e, f = first.start, entry.t_end, first.t_start
    n_e = tool_normal(e)
    cross = e[1] * f[0] - e[0] * f[1]
    concave = (cross > 0.0) if _is_left(tool_normal) else (cross < 0.0)
    if abs(cross) > 1e-9 and concave:
        a0 = (p0[0] + r * n_e[0], p0[1] + r * n_e[1])          # versetzte Eintrittsgerade: a0 + s*e
        b0 = c1                                                  # versetztes erstes Segment: b0 + u*f
        det = e[0] * f[1] - e[1] * f[0]
        s_ = ((b0[0] - a0[0]) * f[1] - (b0[1] - a0[1]) * f[0]) / det
        c1 = (a0[0] + s_ * e[0], a0[1] + s_ * e[1])
    elif abs(cross) > 1e-9:
        c1 = (p0[0] + r * n_e[0], p0[1] + r * n_e[1])
    reach = math.dist(c0, c1) + 2.0 * r + 1.0
    boundary = ([(first.start, (first.start[0] - reach * first.t_start[0], first.start[1] - reach * first.t_start[1]))]
                if extension else [])
    for _idx, prim in prims[1 + max(0, int(air)):]:
        pts = _polyline(prim)
        boundary.extend(zip(pts, pts[1:]))
    return min((_segment_distance(c0, c1, a, b) for a, b in boundary), default=math.inf)


def entry_overcut_mm(primitives: Sequence[Dict[str, object]], radius_mm: float, comp_code: str,
                     orientation: int, extension: bool = False) -> float:
    """Eindringtiefe (mm, >= 0) des Schneidenkreises bei der Eintrittsbewegung: `primitives[0]` ist die Eintritts-
    gerade (Steuerpunkt vor G41.1/G42.1 -> Konturanfang), danach die Kontur (X Durchmesser). Fuer die Planung des
    Eintritts im Generator (`gcode_roughing._comp_entry_z`), dasselbe Mass wie `entry_gouge`."""
    prims = _prims(primitives)
    r = float(radius_mm)
    if r <= 1e-9 or len(prims) < 2:
        return 0.0
    return max(0.0, r - _entry_clearance(prims, _normal_for(str(comp_code).strip().upper()), r, orientation,
                                         extension))


def exit_overcut_limit_mm() -> float:
    """Zulaessige Eindringtiefe des Schneidenkreises beim Abwahlweg: nur die Rundungsunsicherheit der 3-Stellen-
    Ausgabe (`GEOMETRY_MARGIN_MM`). Bis 2026-10-15 `0,6*r + 0,002` - lokal widerlegt (fg008: 0,27 mm axialer
    Ueberabtrag an der fertigen Endwand bei r=0,4 zugelassen); ein Bruchteil von r ist kein Massnachweis."""
    return GEOMETRY_MARGIN_MM


def _exit_gouge(prims: List[Tuple[int, _Prim]], tool_normal, ex: _Prim, r: float, orientation: int) -> Optional[float]:
    """Abwahl: kleinster Abstand des Mittelpunktwegs zur Kontur bzw. ihrer Verlaengerung, wenn der Kreis dabei
    um mehr als `exit_overcut_limit_mm` in das Material eindringt; sonst None."""
    clearance = _exit_clearance(prims, tool_normal, ex, r, orientation)
    return clearance if r - clearance > exit_overcut_limit_mm() else None


def reachable_concave_fillets(primitives: Sequence[Dict[str, object]], radius_mm: float, left: bool,
                              margin: float = FILLET_MARGIN_MM) -> Tuple[List[Dict[str, object]], List[Dict[str, float]]]:
    """Erreichbare Kontur an konkaven Boegen, die der Schneidenradius nicht ausarbeiten kann (2026-10-15).

    Ein konkaver Bogen (Werkzeug auf der Mittelpunktseite) mit R - r unter der harten Grenze (also R <= r, auch R = r,
    bei dem rs274 nur zufaellig annimmt) zwischen zwei Geraden wird durch einen Bogen
    R' = r + `margin` ersetzt, tangential an DIESELBEN Nachbargeraden. Nachweis, dass dabei kein Material der Sollkontur
    entfernt wird: beide Kehlen sind in denselben Winkel eingeschrieben; R' ist das Bild der Sollkehle unter der
    Streckung mit Faktor R'/R > 1 am Eckpunkt, liegt also ganz auf der Werkzeugseite der Sollkehle. Das Werkzeug folgt
    R' mit Versatzbogen `margin` (rs274: ab 0,0005 zuverlaessig). Zwischen beiden Kehlen bleibt Restmaterial; auch ein
    spaeter eingesetztes kleineres Werkzeug erzeugt hoechstens die Kehle R' > R, nie weniger als die Sollkontur.

    Nur Gerade - Bogen - Gerade; passt R' nicht zwischen die Nachbargeraden, bleibt der Bogen (die Pruefung sperrt).
    `left`: G41.1. Rueckgabe: neue Primitive (X Durchmesser) und je Ersatz x/z (Bogenanfang), Soll-/Ersatzradius und
    Restmaterial entlang der Winkelhalbierenden."""
    r = float(radius_mm)
    out: List[Dict[str, object]] = [dict(p) for p in primitives or []]
    residuals: List[Dict[str, float]] = []
    if r <= 1e-9:
        return out, residuals
    for i in range(1, len(out) - 1):
        prev, arc, nxt = out[i - 1], out[i], out[i + 1]
        if str(arc.get("type")) != "arc" or str(prev.get("type")) != "line" or str(nxt.get("type")) != "line":
            continue
        centre = arc.get("c") or arc.get("center")
        if centre is None:
            continue
        a0 = (float(prev["p1"][0]) / 2.0, float(prev["p1"][1]))
        p1 = (float(arc["p1"][0]) / 2.0, float(arc["p1"][1]))
        p2 = (float(arc["p2"][0]) / 2.0, float(arc["p2"][1]))
        b1 = (float(nxt["p2"][0]) / 2.0, float(nxt["p2"][1]))
        c = (float(centre[0]) / 2.0, float(centre[1]))
        d1, d2 = _unit(a0, p1), _unit(p2, b1)
        nominal = math.dist(p1, c)
        if d1 is None or d2 is None or nominal < 1e-9 or nominal - r >= GEOMETRY_MARGIN_MM:
            continue                                    # erreichbar (Versatzbogen ueber der harten Grenze)
        n = _left(d1) if left else (-_left(d1)[0], -_left(d1)[1])
        if n[0] * (c[0] - p1[0]) + n[1] * (c[1] - p1[1]) <= 0.0:
            continue                                    # konvex: das Werkzeug laeuft aussen herum
        cross = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(cross) < 1e-9:
            continue                                    # parallele Nachbarn: kein Eckpunkt
        # Eckpunkt X = Schnitt beider Geraden (a0 + s*d1 = b1 - u*d2)
        s_ = ((b1[0] - a0[0]) * d2[1] - (b1[1] - a0[1]) * d2[0]) / cross
        corner = (a0[0] + s_ * d1[0], a0[1] + s_ * d1[1])
        turn = math.atan2(abs(cross), d1[0] * d2[0] + d1[1] * d2[1])
        new_r = r + margin
        tangent = new_r * math.tan(turn / 2.0)
        if tangent >= math.dist(a0, corner) - NEGLIGIBLE_MM or tangent >= math.dist(corner, b1) - NEGLIGIBLE_MM:
            continue                                    # Ersatzkehle passt nicht zwischen die Nachbargeraden
        t1 = (corner[0] - tangent * d1[0], corner[1] - tangent * d1[1])
        t2 = (corner[0] + tangent * d2[0], corner[1] + tangent * d2[1])
        towards = ((c[0] - p1[0]) / nominal, (c[1] - p1[1]) / nominal)
        c_new = (t1[0] + new_r * towards[0], t1[1] + new_r * towards[1])
        out[i - 1] = dict(prev, p2=[2.0 * t1[0], t1[1]])
        out[i] = dict(arc, p1=[2.0 * t1[0], t1[1]], p2=[2.0 * t2[0], t2[1]])
        out[i].pop("center", None)
        out[i]["c"] = [2.0 * c_new[0], c_new[1]]
        out[i + 1] = dict(nxt, p1=[2.0 * t2[0], t2[1]])
        residuals.append({"x": 2.0 * p1[0], "z": p1[1], "radius_nominal": nominal, "radius_reached": new_r,
                          "residual": concave_corner_residual_mm(new_r, turn) - concave_corner_residual_mm(nominal, turn)})
    return out, residuals


def concave_corner_residual_mm(radius_mm: float, turn_rad: float) -> float:
    """Geometrische Grenze, KEIN Korrekturfehler: ein Schneidenkreis mit Radius r erreicht eine scharfe konkave Ecke
    mit Richtungswechsel `turn_rad` (0 = gerade, pi/2 = 90 Grad) nicht. Abstand Ecke - Kreis entlang der Winkelhalbierenden:
    r * (1 / cos(turn/2) - 1); die Beruehrpunkte liegen r*tan(turn/2) vor/hinter der Ecke auf den Waenden."""
    if radius_mm <= 0.0 or turn_rad <= 0.0:
        return 0.0
    return radius_mm * (1.0 / math.cos(min(turn_rad, math.pi - 1e-6) / 2.0) - 1.0)


def check_internal_relief_compensation(primitives: Sequence[Dict[str, object]], radius_mm: float,
                                       comp_code: str, *, internal: bool = True, entry: bool = False,
                                       exit_prim: Optional[Dict[str, object]] = None, orientation: int = 0,
                                       reserve: bool = True, exit_margin: Optional[float] = GEOMETRY_MARGIN_MM,
                                       entry_extension: bool = False, entry_air: int = 0) -> Optional[CompProblem]:
    """Erstes Problem der Korrektur `comp_code` ("G41.1"/"G42.1") mit Schneidenradius `radius_mm` auf der Bahn
    `primitives` (Fahrtrichtung wie ausgegeben, alle Bewegungen unter aktiver Korrektur), oder None.
    1. Seite: die Werkzeugseite muss auf der Hohlraumseite liegen (innen: zur Achse hin, gemessen an der laengsten
       achsparallelen Strecke) - sonst schneidet eine syntaktisch gueltige Korrektur die falsche Kontur.
    2. `entry`: das erste Primitiv ist die Eintrittsbewegung (muss eine Gerade und laenger als r sein).
    3. Konkavboegen (Werkzeug auf der Kreismittelpunktseite): R - r muss groesser als die Grenze sein.
    4. Konkave Ecken verbrauchen r*tan(Delta/2) je Nachbarsegment; die Restlaenge jedes Segments muss groesser als
       die Grenze sein. Umkehrspitzen sind nicht korrigierbar.
    5. `exit_prim`: erste unkorrigierte Bewegung nach G40 (programmiert Gerade, laenger als 2r). Die Abwahl ist KEINE
       weitere aktive Offset-Ecke und verbraucht keine Laenge am letzten Segment: LinuxCNC schliesst den letzten korrigierten
       Satz am Versatzpunkt ab (Schneidenmittelpunkt C = Endpunkt + r*Normale) und faehrt dann unkorrigiert gerade zum
       programmierten Punkt. Geprueft wird dieser Mittelpunktweg C -> Ziel + Mittelpunktversatz(Q): er darf der Kontur
       nirgends naeher als r (minus Rundungsmarge) kommen, sonst Ueberabtrag (`orientation` = Schneidenlage L).
    Grenzen: hart = GEOMETRY_MARGIN_MM; mit `reserve` zusaetzlich die nicht kalibrierte Reserve (Treffer
    dann `hard=False`). `exit_margin`: Marge der Abwahllaenge ueber 2r (Freistich: GEOMETRY_MARGIN_MM; Innenschlichten
    ohne Freistich 0 = bestehende Generatorregel, lokal mit rs274 bestaetigt: 0,8005 mm bei r=0,4 akzeptiert; None =
    keine Laengenregel, nur der Mittelpunktweg - Aussenschlichten 2026-10-16: LinuxCNC kennt keine Mindestlaenge der
    Abwahl, nur des Eintritts)."""
    r = float(radius_mm)
    prims = _prims(primitives)
    if r <= 1e-9 or len(prims) == 0:
        return None
    left = str(comp_code).strip().upper().startswith("G41")
    arc_floor = GEOMETRY_MARGIN_MM
    arc_reserve = max(RESERVE_OFFSET_ARC_MM, arc_floor) if reserve else arc_floor
    seg_floor = GEOMETRY_MARGIN_MM
    seg_reserve = max(RESERVE_REMAINING_MM, seg_floor) if reserve else seg_floor

    def tool_normal(t: Tuple[float, float]) -> Tuple[float, float]:
        n = _left(t)
        return n if left else (-n[0], -n[1])

    # Seite an der Kontur, nicht an der Eintrittsbewegung (2026-10-16: aussen rueckwaerts faehrt der Eintritt axial
    # von vorn zum hinteren Konturanfang - laengste axiale Strecke, aber in Luft und nicht Teil der Kontur).
    side_prims = prims[1:] if entry and len(prims) > 1 else prims
    axial = [(prim, idx) for idx, prim in side_prims if prim.kind == "line" and abs(prim.t_start[0]) < 1e-9]
    if axial:
        prim, idx = max(axial, key=lambda item: item[0].length)
        toward_axis = tool_normal(prim.t_start)[0] < 0.0
        if toward_axis != internal:
            return CompProblem(KIND_SIDE, idx, 2.0 * prim.start[0], prim.start[1], 0.0, 0.0)

    if entry:
        idx0, first = prims[0]
        if first.kind != "line":
            return CompProblem(KIND_ENTRY, idx0, 2.0 * first.start[0], first.start[1], r + seg_floor, 0.0)
        if first.length <= r + seg_floor:
            return CompProblem(KIND_ENTRY, idx0, 2.0 * first.start[0], first.start[1], r + seg_floor, first.length)

    consumed = [[0.0, 0.0] for _ in prims]             # (am Anfang, am Ende) je Primitiv

    def junction(j: int, t1, t2) -> Optional[CompProblem]:
        cross = t1[1] * t2[0] - t1[0] * t2[1]           # Bildschirmkreuzprodukt (z waagerecht, r senkrecht)
        dot = t1[0] * t2[0] + t1[1] * t2[1]
        delta = math.atan2(abs(cross), dot)
        if delta < _TANGENT_RAD:
            return None
        if delta > _REVERSAL_RAD:
            ib, b = prims[j]
            return CompProblem(KIND_REVERSAL, ib, 2.0 * b.start[0], b.start[1], 0.0, 0.0)
        concave = (cross > 0.0) if left else (cross < 0.0)
        if concave:
            take = r * math.tan(delta / 2.0)
            consumed[j - 1][1] += take
            if j < len(prims):
                consumed[j][0] += take
        return None

    for j in range(1, len(prims)):
        problem = junction(j, prims[j - 1][1].t_end, prims[j][1].t_start)
        if problem is not None:
            return problem

    ex: Optional[_Prim] = None
    if exit_prim is not None:
        exit_prims = _prims([exit_prim])
        if exit_prims:
            _, ex = exit_prims[0]
            if exit_margin is not None and ex.length <= 2.0 * r + exit_margin:
                return CompProblem(KIND_EXIT, len(prims), 2.0 * ex.start[0], ex.start[1], 2.0 * r + exit_margin, ex.length,
                                   basis=BASIS_GEOMETRY if ex.length <= 2.0 * r else BASIS_ROUNDING)

    for k, (idx, prim) in enumerate(prims):
        length = prim.length
        if prim.kind == "arc":
            n = tool_normal(prim.t_start)
            inside = n[0] * (prim.center[0] - prim.start[0]) + n[1] * (prim.center[1] - prim.start[1]) > 0.0
            if inside:
                offset_radius = prim.radius - r
                if offset_radius < arc_reserve:
                    return CompProblem(KIND_ARC_TOO_SMALL, idx, 2.0 * prim.start[0], prim.start[1],
                                       r + arc_reserve, prim.radius, hard=offset_radius < arc_floor,
                                       basis=_basis(offset_radius, arc_floor))
                length = offset_radius * prim.sweep
            else:
                length = (prim.radius + r) * prim.sweep
        remaining = length - consumed[k][0] - consumed[k][1]
        # Nur Verbrauch durch konkave Ecken begrenzt die Restlaenge; ein unverbrauchtes Kurzsegment (z. B. 0,001 mm
        # Rundungsrest zwischen Anfahrt und konvexer Kante, 2026-10-16) hat keinen Versatzschnittpunkt.
        if consumed[k][0] + consumed[k][1] > 0.0 and remaining < seg_reserve:
            return CompProblem(KIND_SEGMENT_CONSUMED, idx, 2.0 * prim.start[0], prim.start[1],
                               consumed[k][0] + consumed[k][1] + seg_reserve, length, hard=remaining < seg_floor,
                               basis=_basis(remaining, seg_floor))
    # Ueberabtrag beim Eintritt und beim Abwahlweg zuletzt: eine bereits nicht korrigierbare Kontur (Bogen, Segment)
    # bleibt die gemeldete Ursache, wie vor 2026-10-15.
    if entry and len(prims) >= 2:
        clearance = _entry_clearance(prims, tool_normal, r, orientation, entry_extension, entry_air)
        if r - clearance > exit_overcut_limit_mm():
            idx0, first = prims[0]
            return CompProblem(KIND_ENTRY_GOUGE, idx0, 2.0 * first.start[0], first.start[1], r, clearance)
    if ex is not None:
        # Grenze ist die Kontur, nicht die Eintrittsbewegung (Luft; aussen rueckwaerts kreuzt der radiale Abwahlweg
        # an der Stirn die axiale Eintrittsstrecke - 2026-10-16)
        gouge = _exit_gouge(prims[1:] if entry and len(prims) > 1 else prims, tool_normal, ex, r, orientation)
        if gouge is not None:
            return CompProblem(KIND_EXIT_GOUGE, len(prims), 2.0 * ex.start[0], ex.start[1], r, gouge)
    return None


# --- Lesen der ausgegebenen Bahn -------------------------------------------------------------------------------

_WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
_COMMENT = re.compile(r"\([^)]*\)|;.*")
_BENIGN_G = {7.0, 8.0, 18.0, 21.0, 90.0, 94.0, 95.0, 96.0, 97.0}   # Modi ohne Wirkung auf die Bahn (G7: X = Durchmesser)
_BENIGN_M = {3.0, 4.0, 5.0}
_PATH_LETTERS = set("GXZIKFMS")


def _words(line: str) -> List[Tuple[str, float]]:
    text = _COMMENT.sub("", line).strip()
    if text.replace(" ", "") != "".join(f"{m.group(1)}{m.group(2)}" for m in _WORD.finditer(text)).replace(" ", ""):
        raise CompUnverifiable(line)                    # Reste, die kein Wort sind (z. B. Parameter #<..>, Ausdruecke)
    return [(m.group(1).upper(), float(m.group(2))) for m in _WORD.finditer(text)]


def _read_emitted(lines: Sequence[str], start: Tuple[float, float], *, require_cancel: bool = True):
    """Liest die ausgegebene korrigierte Bahn: (Code, Schneidenlage L, korrigierte Primitive, erste Bewegung nach
    G40 oder None). Ohne `require_cancel` darf die Bahn vor dem G40 enden (Planung der Abwahl im Generator)."""
    if not lines:
        raise CompUnverifiable("")
    head = _words(lines[0])
    codes = [v for k, v in head if k == "G"]
    if not (len(codes) == 1 and codes[0] in (41.1, 42.1)):
        raise CompUnverifiable(lines[0])
    code = "G41.1" if codes[0] == 41.1 else "G42.1"
    orientation = int(next((v for k, v in head if k == "L"), 0))
    x, z = float(start[0]), float(start[1])
    mode: Optional[int] = None
    comp: List[Dict[str, object]] = []
    exit_prim: Optional[Dict[str, object]] = None
    cancelled = False
    for line in lines[1:]:
        words = _words(line)
        if not words:
            continue
        gs = [v for k, v in words if k == "G"]
        if any(k not in _PATH_LETTERS for k, _ in words):
            raise CompUnverifiable(line)
        if any(v not in _BENIGN_M for k, v in words if k == "M"):
            raise CompUnverifiable(line)
        has_cancel = 40.0 in gs
        for g in gs:
            if g in (0.0, 1.0, 2.0, 3.0):
                mode = int(g)
            elif g != 40.0 and g not in _BENIGN_G:
                raise CompUnverifiable(line)
        if has_cancel:
            if cancelled or any(k in "XZIK" for k, _ in words):
                raise CompUnverifiable(line)
            cancelled = True
            continue
        vals = {k: v for k, v in words if k in "XZIK"}
        if "X" not in vals and "Z" not in vals:
            if "I" in vals or "K" in vals:
                raise CompUnverifiable(line)
            continue                                    # reine Modalzeile (F/S/G96 ...)
        if mode is None:
            raise CompUnverifiable(line)
        nx, nz = vals.get("X", x), vals.get("Z", z)
        if mode in (0, 1):
            if "I" in vals or "K" in vals:
                raise CompUnverifiable(line)
            prim: Dict[str, object] = {"type": "line", "p1": (x, z), "p2": (nx, nz)}
        else:
            if "I" not in vals and "K" not in vals:
                raise CompUnverifiable(line)
            prim = {"type": "arc", "p1": (x, z), "p2": (nx, nz),
                    "c": (x + 2.0 * vals.get("I", 0.0), z + vals.get("K", 0.0)), "ccw": mode == 3}
        if cancelled:
            if mode not in (0, 1):
                raise CompUnverifiable(line)
            exit_prim = prim
            break
        if prim["type"] == "line" and math.dist(prim["p1"], prim["p2"]) < NEGLIGIBLE_MM:
            x, z = nx, nz
            continue                                    # exakt gleiche Koordinaten: Nullbewegung
        comp.append(prim)
        x, z = nx, nz
    if (require_cancel and not cancelled) or not comp:
        raise CompUnverifiable(lines[-1] if lines else "")
    return code, orientation, comp, exit_prim


def check_emitted_compensation(lines: Sequence[str], start: Tuple[float, float], radius_mm: float,
                               expected_code: str, *, internal: bool = True,
                               reserve: bool = True, exit_margin: Optional[float] = GEOMETRY_MARGIN_MM,
                               entry_extension: bool = False, entry_air: int = 0) -> Optional[CompProblem]:
    """Prueft die ausgegebene korrigierte Bahn. `lines[0]` muss das G41.1/G42.1 sein (wie `expected_code`), `start`
    die Position (X Durchmesser, Z) davor. Gelesen werden alle Bewegungen bis G40 und die erste Bewegung danach
    (Rueckzug). Nicht lesbares (Zeilen mit Fremdwoertern, Parameter, Inkremental, Dwell, Werkzeugwechsel, kein G40,
    Bogen ohne I/K) wirft `CompUnverifiable` - dann darf nichts freigegeben werden."""
    code, orientation, comp, exit_prim = _read_emitted(lines, start)
    if code != str(expected_code).strip().upper():
        raise CompUnverifiable(lines[0])
    return check_internal_relief_compensation(comp, radius_mm, code, internal=internal, entry=True,
                                              exit_prim=exit_prim, orientation=orientation, reserve=reserve,
                                              exit_margin=exit_margin, entry_extension=entry_extension,
                                              entry_air=entry_air)


def _normal_for(code: str):
    left = code.startswith("G41")

    def tool_normal(t: Tuple[float, float]) -> Tuple[float, float]:
        n = _left(t)
        return n if left else (-n[0], -n[1])
    return tool_normal


def compensated_end_centre(lines: Sequence[str], start: Tuple[float, float],
                           radius_mm: float) -> Tuple[float, float, int]:
    """Schneidenmittelpunkt (Radius, Z) am Ende der bisher ausgegebenen korrigierten Bahn (`lines[0]` = G41.1/G42.1,
    noch ohne G40) und die Schneidenlage L. Grundlage fuer einen Abwahlweg, der den Mittelpunkt auf der freien Seite
    haelt. Nicht lesbar: `CompUnverifiable`."""
    code, orientation, comp, _exit = _read_emitted(lines, start, require_cancel=False)
    prims = _prims(comp)
    if not prims:
        raise CompUnverifiable(lines[-1])
    last = prims[-1][1]
    n = _normal_for(code)(last.t_end)
    r = float(radius_mm)
    return last.end[0] + r * n[0], last.end[1] + r * n[1], orientation


def exit_overcut_mm(lines: Sequence[str], start: Tuple[float, float], radius_mm: float) -> float:
    """Eindringtiefe (mm, >= 0) des Schneidenkreises beim Abwahlweg der ausgegebenen Bahn (mit G40 und erster
    Bewegung danach) in die Kontur bzw. ihre Verlaengerung ueber das Ende - dasselbe Mass wie `exit_gouge`.
    Nicht lesbar oder ohne Bewegung nach G40: `CompUnverifiable`."""
    code, orientation, comp, exit_prim = _read_emitted(lines, start)
    prims = _prims(comp)
    exit_prims = _prims([exit_prim]) if exit_prim is not None else []
    if not prims or not exit_prims:
        raise CompUnverifiable(lines[-1])
    if len(prims) > 1:
        prims = prims[1:]                                # erste Bewegung = Eintritt (Luft), keine Materialgrenze
    r = float(radius_mm)
    return max(0.0, r - _exit_clearance(prims, _normal_for(code), exit_prims[0][1], r, orientation))


__all__ = [
    "BASIS_GEOMETRY", "BASIS_RESERVE", "BASIS_ROUNDING", "CompProblem", "CompUnverifiable", "GEOMETRY_MARGIN_MM", "KIND_EXIT_GOUGE", "KIND_ARC_TOO_SMALL", "KIND_ENTRY", "KIND_ENTRY_GOUGE", "KIND_EXIT",
    "KIND_REVERSAL", "KIND_SEGMENT_CONSUMED", "KIND_SIDE", "MIN_OFFSET_ARC_MM", "MIN_REMAINING_MM", "NC_RESOLUTION_MM",
    "NEGLIGIBLE_MM", "RESERVE_OFFSET_ARC_MM", "RESERVE_REMAINING_MM", "check_emitted_compensation",
    "check_internal_relief_compensation", "compensated_end_centre", "FILLET_MARGIN_MM", "reachable_concave_fillets", "concave_corner_residual_mm", "exit_overcut_limit_mm",
    "entry_overcut_mm", "exit_overcut_mm",
]
