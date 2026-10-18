"""Schneidplatten-Keil aus der LinuxCNC-Werkzeugtabelle und Freiwinkelpruefung
fuer Konturen mit Hinterschnitt.

LinuxCNC (Doku "Lathe User Information", Abbildung "Lathe Tool
Orientations"): I = front angle, J = back angle, beide im Uhrzeigersinn ab
einer Parallelen zu Z+ gemessen - in der X/Z-Ebene also von +Z nach +X.
Die beiden Winkel sind die Richtungen der Schneidkanten von der
Schneidenspitze in den Werkzeugkoerper; der Plattenkoerper liegt zwischen
ihnen, |I - J| ist der Plattenwinkel. AXIS zeichnet das Werkzeug genau so
(`glcanon.lathetool`: Kanten (X, Z) = (sin w, cos w) ab min/max(I, J)).

Die Schneidenlage Q (Q1 135, Q2 45, Q3 315, Q4 225, Q5 180, Q6 90, Q7 0,
Q8 270 Grad Mittellinie) legt nur fest, wo der Schneidenmittelpunkt zum
Steuerpunkt liegt (LinuxCNC-Schneidenradiuskorrektur: Q2 = Mittelpunkt
+R in X und Z); LinuxCNC knuepft daran keine Bedingung an I/J. Als
Plausibilitaet gegen vertauschte Angaben muss der Plattenkoerper in diesen
Quadranten bzw. diese Halbebene hineinreichen (Q1-Q4 Mittellinie +/- 45
Grad, Q5-Q8 +/- 90 Grad, offene Ueberlappung). Dass die Mittellinie
zwischen I und J liegt, verlangt LinuxCNC nicht (bis 2026-10-07 hier
verlangt - SVJCR/VCMT I87 J52 Q2 galt dadurch als Werkzeug ohne Winkel);
ebenso darf eine Kante ueber den Sektor hinausgehen (75-Grad-Halter
SSBCR I105 J15 Q2). Die Sicherheit liefert die Keilpruefung gegen die
Kontur, nicht diese Plausibilitaet.

Pruefmodell: der Keil zwischen beiden Kanten wird als nach hinten
unbegrenzt angenommen (Platte plus Halter in Kantenrichtung) - bewusst
konservativ. Er darf an keinem Punkt des Werkzeugwegs in das Fertigteil
ragen. Fuer eine von vorn nach hinten definierte, in Z monotone Kontur
genuegt es, das an den Konturpunkten selbst zu pruefen: jeder Schnittpunkt
liegt auf oder ueber (Materialseite abgewandt) der Kontur, und von dort
sieht der Keil die Kontur unter flacheren Winkeln.
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

Point = Tuple[float, float]  # (x als Durchmesser, z)

ORIENTATION_CENTER_DEG: Dict[int, float] = {
    1: 135.0, 2: 45.0, 3: 315.0, 4: 225.0, 5: 180.0, 6: 90.0, 7: 0.0, 8: 270.0,
}
# Mindestfreiwinkel zwischen Schneidkante und Kontur bzw. Bewegungsrichtung.
# Geometrisch reicht "Keil nicht im Teil"; der eine Grad verhindert, dass eine
# Schneidkante genau auf der Fertigflaeche liegt (Anliegen auf ganzer
# Kantenlaenge, Halter-/Aufspanntoleranz). Interne Reserve, keine
# Werkzeugeigenschaft - gilt einheitlich fuer Hinterschnitt, Schlichten und
# Nachziehen.
CLEARANCE_MARGIN_DEG = 1.0
_SAMPLE_STEP = 0.25
# Numerische Winkeltoleranz (Grad) fuer Vergleiche genau auf der Grenze.
_ANGLE_EPS = 1e-6


def _field(tool_info: object, key: str) -> Optional[float]:
    if tool_info is None:
        return None
    getter = getattr(tool_info, "get", None)
    value = getter(key) if callable(getter) else getattr(tool_info, key, None)
    if value in (None, ""):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


# Halbe Breite des Sektors, in den der Plattenkoerper zur Schneidenlage Q
# hineinreichen muss (Eckenlagen: Quadrant, Seitenlagen: Halbebene).
_ORIENTATION_HALF_SECTOR_DEG: Dict[int, float] = {1: 45.0, 2: 45.0, 3: 45.0, 4: 45.0,
                                                  5: 90.0, 6: 90.0, 7: 90.0, 8: 90.0}


def insert_wedge(tool_info: object) -> Optional[Tuple[float, float]]:
    """(kleinerer, groesserer) Kantenwinkel in Grad, absolut (0 = +Z, 90 = +X),
    oder None, wenn I/J fehlen, beide 0 sind (LinuxCNC-Vorgabe: nicht
    angegeben), keinen Plattenwinkel einschliessen (z. B. Einstechplatte
    I90 J90) oder nicht zur Schneidenlage Q passen (Koerper reicht nicht in
    den Q-Sektor)."""
    front = _field(tool_info, "front_angle")
    back = _field(tool_info, "back_angle")
    q = _field(tool_info, "q")
    if front is None or back is None or q is None:
        return None
    if abs(front) < 1e-9 and abs(back) < 1e-9:
        return None
    center = ORIENTATION_CENTER_DEG.get(int(q))
    if center is None:
        return None

    def relative(angle: float) -> float:
        return (angle - center + 180.0) % 360.0 - 180.0

    lo, hi = sorted((relative(front), relative(back)))
    half = _ORIENTATION_HALF_SECTOR_DEG[int(q)]
    if not (1e-9 < hi - lo < 180.0) or lo >= half - _ANGLE_EPS or hi <= -half + _ANGLE_EPS:
        return None
    return center + lo, center + hi


def _normalized_wedge(wedge: Tuple[float, float], external: bool) -> Tuple[float, float]:
    """Innen wird X gespiegelt (Material aussen, Luft zur Achse): die Kontur
    und der Keil liegen dann wie aussen. Winkel relativ zu +Z in (-180, 180]."""
    lo, hi = wedge
    if not external:
        lo, hi = -hi, -lo
    shift = math.floor((lo + 180.0) / 360.0) * 360.0
    return lo - shift, hi - shift


def _samples(points: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    for (r0, z0), (r1, z1) in zip(points, points[1:]):
        n = max(1, int(math.ceil(math.hypot(r1 - r0, z1 - z0) / _SAMPLE_STEP)))
        out.extend((r0 + (r1 - r0) * i / n, z0 + (z1 - z0) * i / n) for i in range(n))
    if points:
        out.append(points[-1])
    return out


def wedge_clearance_violation(points: Sequence[Point], external: bool, wedge: Tuple[float, float],
                              margin: float = CLEARANCE_MARGIN_DEG,
                              z_range: Optional[Tuple[float, float]] = None) -> Optional[Dict[str, float]]:
    """Erste Stelle, an der der Keil in das Teil ragen wuerde: vorn (Kante mit
    dem kleineren Winkel gegen die Kontur davor) oder hinten (Kante mit dem
    groesseren Winkel gegen die Kontur dahinter). Ergebnis: x, z der Stelle,
    benoetigter und vorhandener Kantenwinkel (Grad, normiert). `z_range`:
    nur Stellen in diesem Z-Bereich pruefen (Horizonte weiter gegen die
    ganze Kontur) - fuer die Bewertung einzelner Hinterschnitte."""
    sign = 1.0 if external else -1.0
    ordered = [(float(x), float(z)) for x, z in points]
    if len(ordered) >= 2 and ordered[0][1] < ordered[-1][1]:
        ordered.reverse()
    pts = [(sign * x / 2.0, z) for x, z in ordered]
    lo, hi = _normalized_wedge(wedge, external)
    samples = _samples(pts)
    eps = 1e-6
    z_lo, z_hi = (min(z_range) - eps, max(z_range) + eps) if z_range is not None else (-math.inf, math.inf)
    for r, z in samples:
        if not (z_lo <= z <= z_hi):
            continue
        front = max((math.degrees(math.atan2(rq - r, zq - z)) for rq, zq in samples if zq > z + eps),
                    default=None)
        if front is not None and lo < front + margin - _ANGLE_EPS:
            return {"x": sign * 2.0 * r, "z": z, "needed": front + margin, "available": lo, "side": 0.0}
        back = max((math.degrees(math.atan2(rq - r, z - zq)) for rq, zq in samples if zq < z - eps),
                   default=None)
        if back is not None and hi > 180.0 - back - margin + _ANGLE_EPS:
            return {"x": sign * 2.0 * r, "z": z, "needed": 180.0 - back - margin, "available": hi, "side": 1.0}
    return None


def motion_clear_of_wedge(p0: Point, p1: Point, external: bool, wedge: Tuple[float, float],
                          min_clearance: float = CLEARANCE_MARGIN_DEG) -> bool:
    """True, wenn die Bewegung p0 -> p1 (X als Durchmesser) mit mindestens
    `min_clearance` Grad Abstand ausserhalb des Schneidplatten-Keils liegt:
    das Werkzeug faehrt nicht in Richtung seines eigenen Koerpers. Laeuft die
    Bewegung auf einer bereits keilfrei geprueften Kontur (Nachziehen), folgt
    das schon aus `wedge_clearance_violation()`; die Pruefung sichert es fuer
    jede Bewegung ausdruecklich ab. Bis 2026-09-30 zusaetzlich fest 3 Grad -
    geometrisch nicht begruendet (verhinderte keilfreie Nachziehwege)."""
    sign = 1.0 if external else -1.0
    dr = sign * (float(p1[0]) - float(p0[0])) / 2.0
    dz = float(p1[1]) - float(p0[1])
    if math.hypot(dr, dz) < 1e-9:
        return True
    angle = math.degrees(math.atan2(dr, dz))
    lo, hi = _normalized_wedge(wedge, external)
    for shift in (-360.0, 0.0, 360.0):
        a = angle + shift
        if lo - min_clearance + _ANGLE_EPS < a < hi + min_clearance - _ANGLE_EPS:
            return False
    return True


def edge_into_generated_surface(tool_info: object, external: bool, facing: bool,
                                use_orientation: bool = True) -> Optional[Dict[str, float]]:
    """Liegt eine Schneidkante auf der Werkstueckseite der Flaeche, die der
    Schnitt erzeugt (2026-10-09)? Laengs (Zylinder): Werkstueck auf der -X-Seite
    (innen gespiegelt) - erlaubt sind normierte Kantenwinkel 0..180 Grad. Plan:
    Werkstueck auf der -Z-Seite - erlaubt -90..90 Grad. Eine Kante ausserhalb
    reicht um Kantenlaenge x Anteil unter die erzeugte Flaeche (beim Planen
    unter die Planebene, beim Schlichtband in die fertige Stirn), fuer jede
    Kantenlaenge > 0; liegt der Koerper zwischen den Kanten in Schnittrichtung,
    liefe er dem Schnitt voraus (Gegenfall Q8 I240/J300 beim Planen: Kante bei
    240 Grad schon in der Zustellung des Planzyklus im Rohteil).
    Mit I/J: die tatsaechlichen Kanten. Ohne I/J konservativ der offene
    Q-Sektor (`use_orientation`). Ohne I/J und ohne Q keine Aussage (None)."""
    lo_ok, hi_ok = (-90.0, 90.0) if facing else (0.0, 180.0)
    wedge = insert_wedge(tool_info)
    if wedge is not None:
        lo, hi = _normalized_wedge(wedge, external)
        if lo >= lo_ok - _ANGLE_EPS and hi <= hi_ok + _ANGLE_EPS:
            return None
        return {"known": 1.0, "front": wedge[0], "back": wedge[1]}
    q = _field(tool_info, "q") if use_orientation else None
    center = ORIENTATION_CENTER_DEG.get(int(q)) if q is not None else None
    if center is None:
        return None
    half = _ORIENTATION_HALF_SECTOR_DEG[int(q)]
    lo, hi = _normalized_wedge((center - half, center + half), external)
    if lo >= lo_ok - _ANGLE_EPS and hi <= hi_ok + _ANGLE_EPS:
        return None
    return {"known": 0.0, "q": float(int(q))}


def z_monotonic_front_to_back(points: Sequence[Point], tol: float = 1e-3) -> bool:
    ordered = [(float(x), float(z)) for x, z in points]
    if len(ordered) >= 2 and ordered[0][1] < ordered[-1][1]:
        ordered.reverse()
    return all(z1 <= z0 + tol for (_, z0), (_, z1) in zip(ordered, ordered[1:]))


__all__ = [
    "CLEARANCE_MARGIN_DEG",
    "motion_clear_of_wedge",
    "ORIENTATION_CENTER_DEG",
    "insert_wedge",
    "wedge_clearance_violation",
    "z_monotonic_front_to_back",
]
