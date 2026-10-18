"""Darstellbarkeit eines G2/G3-Bogens mit den AUSGEGEBENEN Werten (G18, G7, G91.1; 2026-10-17).

X ist Durchmesser, I immer ein Radiuswert (inkremental vom Startpunkt), K inkremental in Z. Gemessen lokal mit
`/usr/bin/rs274` (LinuxCNC 2.10.0~pre2):
- "Zero-radius arc", sobald der Abstand Start- oder Endpunkt zum Mittelpunkt hoechstens 0,00127 mm (0,00005 Zoll)
  betraegt; ab 0,0013 mm angenommen.
- "Radius to end of arc differs from radius to start" erst ab rund 0,028 mm Abweichung - bei 3-Stellen-Rundung nicht
  massgeblich; geprueft wird enger (`ARC_RADIUS_MISMATCH_MM`), weil eine groessere Abweichung ein Rechenfehler waere.
Ein Bogen, dessen gerundeter Endpunkt auf die andere Seite des Startpunkts faellt, wird von rs274 angenommen, faehrt
aber nahezu einen Vollkreis - deshalb auch die Drehrichtung/Bogenlaenge gegen den Sollbogen.
"""
from __future__ import annotations

import math
import re
from typing import Optional, Sequence, Tuple

NC_DECIMALS = 3
ZERO_RADIUS_ARC_MM = 0.00127            # rs274: Radius <= 0,00005 Zoll ist "Zero-radius arc"
# Geprueft wird mit den ausgegebenen Werten selbst (so rechnet auch rs274); die Marge deckt nur Gleitkommarauschen.
# Kein ganzer Ausgabeschritt: Kehlen R0,002/R0,003 sind gueltig und duerfen nicht unnoetig gesperrt werden.
ARC_RADIUS_MARGIN_MM = 0.00023
MIN_ARC_RADIUS_MM = ZERO_RADIUS_ARC_MM + ARC_RADIUS_MARGIN_MM   # 0,0015
ARC_RADIUS_MISMATCH_MM = 0.005          # Rundung allein ergibt hoechstens ~0,0015
ARC_SWEEP_TOLERANCE_RAD = 1.0           # Rundungsfehler des Winkels bei r >= MIN_ARC_RADIUS_MM bis ~0,5 rad; ein
                                        # umgeschlagener Bogen (fast Vollkreis) weicht um ~2*pi ab

Point = Tuple[float, float]


def nc_round(value: float) -> float:
    return float(f"{float(value):.{NC_DECIMALS}f}")


def ccw_sweep(start_r: Point, end_r: Point, centre_r: Point, ccw: bool) -> float:
    """Ueberstrichener Winkel (0..2*pi) in Fahrtrichtung. Punkte als (Radius, Z); G3 ist in G18 gegen den
    Uhrzeigersinn in (Z, X) - wie `ccw` der Konturprimitive (cross((x, z)) < 0)."""
    a0 = math.atan2(start_r[0] - centre_r[0], start_r[1] - centre_r[1])
    a1 = math.atan2(end_r[0] - centre_r[0], end_r[1] - centre_r[1])
    sweep = (a1 - a0) % (2.0 * math.pi)
    return sweep if ccw else (2.0 * math.pi - sweep) % (2.0 * math.pi)


def emitted_arc_problem(start_d: Point, end_d: Point, i: float, k: float, ccw: bool,
                        expected_sweep: Optional[float] = None) -> Optional[Tuple[str, float, float]]:
    """Problem des Bogens mit den ausgegebenen Werten (Start/Ende X-Durchmesser und Z, I/K) oder None.
    Rueckgabe (Grund, r1, r2); Gruende: "same_point", "zero_radius", "radius_mismatch", "sweep"."""
    s = (start_d[0] / 2.0, start_d[1])
    e = (end_d[0] / 2.0, end_d[1])
    c = (s[0] + i, s[1] + k)
    r1 = math.hypot(s[0] - c[0], s[1] - c[1])
    r2 = math.hypot(e[0] - c[0], e[1] - c[1])
    if abs(s[0] - e[0]) < 1e-12 and abs(s[1] - e[1]) < 1e-12:
        return ("same_point", r1, r2)
    if min(r1, r2) < MIN_ARC_RADIUS_MM:
        return ("zero_radius", r1, r2)
    if abs(r1 - r2) > ARC_RADIUS_MISMATCH_MM:
        return ("radius_mismatch", r1, r2)
    if expected_sweep is not None and abs(ccw_sweep(s, e, c, ccw) - expected_sweep) > ARC_SWEEP_TOLERANCE_RAD:
        return ("sweep", r1, r2)
    return None


def primitive_arc_problem(p1: Point, p2: Point, centre: Point, ccw: bool) -> Optional[Tuple[str, float, float]]:
    """Wie ausgegeben: Start/Ende gerundet, I/K aus dem Mittelpunkt (Durchmessermass) relativ zum Startpunkt,
    gerundet - beide Ausgabewege: vom exakten Startpunkt (`_emit_finish_primitives`, `contour_sub_from_primitives`)
    und vom gerundeten (`as_emitted` unter Radiuskorrektur) - und in beiden Fahrtrichtungen (rueckwaerts bearbeitete
    Kontur: I/K vom anderen Endpunkt). Sollbogen aus den exakten Werten."""
    for a, b, turn in ((p1, p2, ccw), (p2, p1, not ccw)):
        exact = ccw_sweep((a[0] / 2.0, a[1]), (b[0] / 2.0, b[1]), (centre[0] / 2.0, centre[1]), turn)
        start = (nc_round(a[0]), nc_round(a[1]))
        end = (nc_round(b[0]), nc_round(b[1]))
        for ref in (a, start):
            problem = emitted_arc_problem(start, end, nc_round((centre[0] - ref[0]) / 2.0),
                                          nc_round(centre[1] - ref[1]), turn, expected_sweep=exact)
            if problem is not None:
                return problem
    return None


_WORD = re.compile(r"([A-Z])\s*([-+]?\d*\.?\d+)")
_POSITION_UNKNOWN = re.compile(r"\bG(?:7[0-6]|8[0-9]|28|30|53|33)(?:\.\d)?\b|\bO\d+\s+CALL\b|\bO\d+\s+(?:END)?SUB\b")
_INCREMENTAL = re.compile(r"\bG91(?!\.)\b")
_ABSOLUTE = re.compile(r"\bG90(?!\.)\b")


def first_invalid_arc(lines: Sequence[str]) -> Optional[Tuple[str, str, float, float]]:
    """Sicherheitsnetz ueber das fertige Programm: erster G2/G3-Satz, der mit den ausgegebenen Werten ungueltig ist
    (Zeile, Grund, r1, r2), oder None. Startpunkt = vorige Position im Dateiverlauf; nach Zyklen, Unterprogramm-
    grenzen, G91 u. Ae. ist sie unbekannt und der folgende Bogen wird erst nach einer vollstaendigen Position geprueft.
    Ohne Sollbogen keine Richtungspruefung (die leistet `primitive_arc_problem` beim Erzeugen)."""
    x = z = None
    motion = None
    incremental = False
    for raw in lines:
        text = re.sub(r"\([^)]*\)", "", str(raw)).strip().upper()
        if not text or text.startswith(";"):
            continue
        if _INCREMENTAL.search(text):
            incremental = True
        elif _ABSOLUTE.search(text):
            incremental = False
        if incremental or _POSITION_UNKNOWN.search(text):
            x = z = None
            motion = None
            continue
        words = _WORD.findall(text)
        codes = [float(v) for letter, v in words if letter == "G"]
        for code in codes:
            if code in (0.0, 1.0, 2.0, 3.0):
                motion = int(code)
        values = {letter: float(v) for letter, v in words if letter in "XZIKR"}
        if "X" not in values and "Z" not in values:
            continue
        nx, nz = values.get("X", x), values.get("Z", z)
        if motion in (2, 3) and "R" not in values and x is not None and z is not None and nx is not None \
                and nz is not None:
            problem = emitted_arc_problem((x, z), (nx, nz), values.get("I", 0.0), values.get("K", 0.0), motion == 3)
            if problem is not None:
                return (str(raw).strip(),) + problem
        x, z = nx, nz
    return None
