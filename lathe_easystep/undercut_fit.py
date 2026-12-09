"""Geometrische Bauraumpruefung fuer DIN-76-Freistiche (Aufgabe 19I-3, 2026-10-21).

Arbeitspaket 2 von 19I-1: vergleicht die TATSAECHLICH berechnete DIN-76-Kontur (`undercut_feature.din76_feature`, also
`din76_undercut`) mit der vorhandenen Werkstueckkontur (Konturprimitive wie `build_contour_variants`) - gemeinsam fuer
den Gewindereiter und den Reiter "Freistich". Isoliert, Qt-frei, nicht mit Generator, Oberflaeche, Speicherung oder
G76 verbunden. Keine zweite DIN-Geometrie: Kontur, Flankenende, Radien und Normmasse stammen aus dem `Din76Feature`.

Was geprueft wird (in der Ebene Z / u mit u = +r aussen, u = -r innen - dort liegt Material immer bei u <= Kontur):
  Der Freistich traegt nur Material AB, das innerhalb der Gewindeoberflaeche u_s liegt (Grund und Flanke liegen bei
  u <= u_s). Er passt deshalb genau dann in das Werkstueck, wenn
  1. die Werkstueckkontur entlang der gesamten berechneten Kontur - von der Stirn bis zum Flankenende, d. h. ueber die
     tatsaechliche Z-Ausdehnung der DIN-Elemente - mit der Gewindeoberflaeche u_s zusammenfaellt (jedes Stueck der
     Kontur, ob Linie oder Kreisbogen, exakt ausgewertet). Drei Faelle (19I-4): (a) Kontur UEBER der Oberflaeche
     (Schulter, Fase, Eckenradius im Freistichbereich) ist ein Konflikt; (b) Kontur UNTER der Oberflaeche ist bereits
     entferntes Material und KEIN Konflikt - gegen die DIN-Kontur gemessen (`FitResult.existing`: nichts mehr
     abzutragen oder Restmaterial; ist der ganze Bereich schon tiefer, ist `relief_needed` False); (c) endet die
     Kontur im Bereich, fehlen Daten: nicht bewertbar (`UNVERIFIABLE`, `contour_ends`). Eine teilweise vorhandene
     Vertiefung passt geometrisch, ist aber nicht automatisch fahrbar (`nc_blockers`, `releasable` False), und
  2. die Stirn an einer Schulter liegt: hinter der Stirn (vom Gewinde weg) steigt die Kontur ueber das Niveau der
     Gewindeseite, und zwar ab der Stirn (Abstand <= Toleranz); ein Zylinderstueck zwischen Stirn und Schulter, ein
     Absinken oder das Konturende sind Konflikte (`face_not_at_shoulder` bzw. `no_shoulder`).
  Gueltige, vorgesehene Materialabtragung ist KEIN Konflikt: der Freistichgrund und die Flanke liegen unter u_s.
  Verfuegbar ist die zur Gewindeoberflaeche deckungsgleiche Konturlaenge ab der Stirn in Gewindrichtung (nicht eine
  Laenge aus g2), erforderlich die tatsaechliche Z-Ausdehnung der berechneten DIN-Kontur, fehlend die Differenz.

Normative und tatsaechliche Masse: verglichen wird mit `feature.surface_used` (das Mass, mit dem die DIN-Kontur
berechnet wurde). Weicht die gemessene Konturoberflaeche gleichmaessig davon ab (`surface_offset`), wird das gemeldet
und NICHT stillschweigend gleichgesetzt - innen bietet die Pruefung dann die reale Bohrung als ausdruecklichen
Kandidaten an (`actual_bore`, mit der Abweichung zum Normmass D1; keine Toleranzpruefung, Entscheidung beim
Anwender). Aussen rechnet `din76_undercut` am Nenn-Ø d; ein abweichender Konturdurchmesser bleibt ein Konflikt.
Toleranzlagen werden nicht angenommen: die Koinzidenzgrenze `tolerance` (Vorgabe 0,001 mm = NC-Aufloesung) ist eine
Eingabe des Aufrufers. Die offene Auslegung der zweiten Laengenspalte von Tabelle 2 (DIN 76-1:2004-06) bleibt in
`Din76Feature.notes` (`TABLE_2_NOTE`) und in `normative` sichtbar.

Nicht Teil dieses Moduls (stehen in `FitResult.not_checked`): Werkzeugbewegungen, G76-Endprofil, Wandstaerke ohne
angegebene Materialgrenzen, Toleranz der Bohrung. Bei `CONFLICT` und `UNVERIFIABLE` darf die spaetere NC-Integration
nichts freigeben. Unverifizierbar sind fehlende oder mehrdeutige Angaben: leere oder ungueltige Kontur, getrennte
Elemente, mehrdeutige Kontur (ueberlappende Z-Bereiche), Stirn ausserhalb der Kontur, Kontur mit Freistich.

Vorschlaege: nur nachweislich passende Kandidaten (jeder erneut vollstaendig geprueft) - kurze Form, Stirn an eine
echte Konturkante (Schulter bzw. Eckenradius-Anfang) verschieben, reale Bohrung (innen), Gewindeende kuerzen oder bis
zum Freistich verlaengern. Nichts wird automatisch geaendert.

Gewindereiter (19I-4): `fit_thread_relief` bestimmt die Stirn aus der Werkstueckkontur (erste echte Schulter ab dem
Gewindeende in Gewindrichtung, `shoulder_faces`); das G76-Ende bleibt die Eingabe des Anwenders und wird nur auf Lage im
Freistichbereich geprueft (`thread_end_before_relief`, `thread_beyond_face`) - nie aus Normmassen abgeleitet.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .din76_undercut import Din76Error
from .undercut_feature import SURFACE_ACTUAL, Din76Feature, din76_feature

OK = "OK"
CONFLICT = "CONFLICT"
UNVERIFIABLE = "UNVERIFIABLE"

DEFAULT_TOLERANCE = 0.001           # mm - NC-Aufloesung (`nc_arc.NC_DECIMALS`); keine Toleranzannahme
MAX_CANDIDATES = 5

# Konfliktarten
NO_SHOULDER = "no_shoulder"
FACE_NOT_AT_SHOULDER = "face_not_at_shoulder"
SHOULDER_NOT_PLANE = "shoulder_not_plane"          # Anstieg hinter der Stirn ist Fase/Radius/Kegel statt Planflaeche
COLLAR_IN_SPAN = "collar_in_span"
RECESS_IN_SPAN = "recess_in_span"
CONTOUR_ENDS = "contour_ends"
SURFACE_OFFSET = "surface_offset"
WALL_BREAKTHROUGH = "wall_breakthrough"
THREAD_BEYOND_FACE = "thread_beyond_face"
THREAD_END_BEFORE_RELIEF = "thread_end_before_relief"
BORE_OUT_OF_RANGE = "bore_out_of_range"
# bereits vorhandene Vertiefung im Freistichbereich (KEIN Konflikt, 19I-4)
ALREADY_REMOVED = "already_removed"            # Kontur liegt ueberall mindestens so tief wie die DIN-Kontur
PARTIALLY_REMOVED = "partially_removed"        # Kontur liegt teils ueber der DIN-Kontur: Restmaterial zu entfernen
# Gruende, aus denen die NC-Erzeugung trotz passender Geometrie nicht automatisch freigegeben wird
NC_PARTIAL_RECESS = "existing_recess_partial"
# Kandidaten
SHORT_FORM = "short_form"
MOVE_FACE = "move_face"
MOVE_FACE_SHORT = "move_face_short"
ACTUAL_BORE = "actual_bore"
SHORTEN_THREAD = "shorten_thread"
LENGTHEN_THREAD = "lengthen_thread"
# Gruende fuer UNVERIFIABLE
CONTOUR_EMPTY = "contour_empty"
CONTOUR_INVALID = "contour_invalid"
CONTOUR_DISCONNECTED = "contour_disconnected"
CONTOUR_MULTIVALUED = "contour_multivalued"
THREAD_DIRECTION = "thread_direction_inconsistent"
NO_SHOULDER_FOUND = "no_shoulder_found"
CONTOUR_HAS_RELIEF = "contour_contains_relief"
FACE_OUTSIDE_CONTOUR = "face_outside_contour"

_EPS = 1e-9
_GAP = 1e-6                          # Konturstuecke, die weiter auseinander liegen, sind getrennt


@dataclass(frozen=True)
class FitConflict:
    kind: str
    z_from: float
    z_to: float
    position: Tuple[float, float]               # (X als Durchmesser, Z) der ersten betroffenen Stelle
    elements: Tuple[int, ...]                   # Indizes der betroffenen Konturprimitive (Eingabeliste)
    amount_mm: float                            # groesste radiale Abweichung bzw. Luecke/Ueberstand, mm
    available_mm: Optional[float] = None        # nur Konflikte des Freistichbereichs
    required_mm: Optional[float] = None
    missing_mm: Optional[float] = None
    detail: Optional[Dict[str, float]] = None


@dataclass(frozen=True)
class FitExisting:
    """Bereits vorhandene Vertiefung im Freistichbereich (kein Konflikt): die Kontur liegt dort unter der
    Gewindeoberflaeche. `removal_needed_mm` ist das Restmaterial ueber der DIN-Kontur (0 = nichts mehr abzutragen),
    `deeper_than_din_mm` die Tiefe, um die die Kontur unter der DIN-Kontur liegt (dort bleibt das Werkstueck tiefer)."""
    kind: str                                   # ALREADY_REMOVED | PARTIALLY_REMOVED
    z_from: float
    z_to: float
    position: Tuple[float, float]
    elements: Tuple[int, ...]
    depth_mm: float                             # groesste radiale Tiefe unter der Gewindeoberflaeche
    removal_needed_mm: float
    deeper_than_din_mm: float


@dataclass(frozen=True)
class FitCandidate:
    kind: str
    changes: Dict[str, object]                  # Eingabeaenderungen, z. B. {"short": True} / {"face_z": -18.5}
    delta_mm: float                             # Betrag der Verschiebung bzw. Laengenaenderung (0 beim Formwechsel)
    resulting: Dict[str, float]                 # resultierende Masse in mm
    result: "FitResult"                         # erneute Pruefung (status OK)
    needs_decision: Tuple[str, ...] = ()        # z. B. ("norm_surface",) bei der realen Bohrung


@dataclass(frozen=True)
class FitResult:
    status: str
    feature: Optional[Din76Feature]
    conflicts: Tuple[FitConflict, ...] = ()
    unverifiable: Tuple[str, ...] = ()
    required_mm: Optional[float] = None
    available_mm: Optional[float] = None
    missing_mm: float = 0.0
    contour_surface: Optional[float] = None     # gemessener Konturdurchmesser an der Stirn (Gewindeseite)
    shoulder_z: Optional[float] = None          # Z der gefundenen Schulter (Beginn des Anstiegs hinter der Stirn)
    shoulder_height_mm: Optional[float] = None
    thread_overlap_mm: Optional[float] = None
    not_checked: Tuple[str, ...] = ()
    normative: Optional[Dict[str, object]] = None
    candidates: Tuple[FitCandidate, ...] = ()
    no_solution: bool = False
    existing: Tuple[FitExisting, ...] = ()
    relief_needed: bool = True                  # False: das Werkstueck ist im ganzen Bereich schon tiefer als die DIN-Kontur
    nc_blockers: Tuple[str, ...] = ()           # Geometrie passt, ist aber nicht automatisch fahrbar (z. B. NC_PARTIAL_RECESS)
    coincident_mm: Optional[float] = None       # Laenge ab der Stirn, auf der die Kontur mit der Gewindeoberflaeche zusammenfaellt

    @property
    def releasable(self) -> bool:
        """Nur dann darf die NC-Erzeugung den Freistich automatisch uebernehmen."""
        return self.status == OK and not self.nc_blockers


# --- Werkstueckkontur als Z-Stuecke ---------------------------------------------------------------------------

class _Unverifiable(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class _Piece:
    index: int
    zlo: float
    zhi: float
    u_of_z: Callable[[float], float]


@dataclass
class _Wall:
    index: int
    z: float
    u0: float
    u1: float


def _finite_pair(value: object) -> Tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        raise _Unverifiable(CONTOUR_INVALID)
    a, b = value[0], value[1]
    if isinstance(a, bool) or isinstance(b, bool) or not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        raise _Unverifiable(CONTOUR_INVALID)
    a, b = float(a), float(b)
    if not (math.isfinite(a) and math.isfinite(b)):
        raise _Unverifiable(CONTOUR_INVALID)
    return a, b


def _build_profile(contour: Sequence[Dict[str, object]], sign: float) -> Tuple[List[_Piece], List[_Wall]]:
    """Zerlegt die Konturprimitive in in Z und r monotone Stuecke (Linien, Kreisbogen an den Quadrantenpunkten
    geteilt) und senkrechte Waende. u = sign * r."""
    if not isinstance(contour, (list, tuple)) or not contour:
        raise _Unverifiable(CONTOUR_EMPTY)
    pieces: List[_Piece] = []
    walls: List[_Wall] = []
    previous_end: Optional[Tuple[float, float]] = None
    for index, prim in enumerate(contour):
        if not isinstance(prim, dict):
            raise _Unverifiable(CONTOUR_INVALID)
        if str(prim.get("feature_type") or "").strip().lower() == "din_relief":
            raise _Unverifiable(CONTOUR_HAS_RELIEF)
        kind = prim.get("type")
        x1, z1 = _finite_pair(prim.get("p1"))
        x2, z2 = _finite_pair(prim.get("p2"))
        if min(x1, x2) < 0.0:
            raise _Unverifiable(CONTOUR_INVALID)
        start, end = (z1, x1 / 2.0), (z2, x2 / 2.0)
        if previous_end is not None and math.dist(previous_end, start) > _GAP:
            raise _Unverifiable(CONTOUR_DISCONNECTED)
        previous_end = end
        if kind == "line":
            if abs(z2 - z1) <= _EPS:
                if abs(end[1] - start[1]) > _EPS:
                    walls.append(_Wall(index, z1, sign * start[1], sign * end[1]))
                continue
            zlo, zhi = (z1, z2) if z1 < z2 else (z2, z1)
            r1, r2 = start[1], end[1]
            pieces.append(_Piece(index, zlo, zhi,
                                 lambda z, z1=z1, z2=z2, r1=r1, r2=r2: sign * (r1 + (r2 - r1) * (z - z1) / (z2 - z1))))
        elif kind == "arc":
            cx, cz = _finite_pair(prim.get("c"))
            ccw = prim.get("ccw")
            if not isinstance(ccw, bool):
                raise _Unverifiable(CONTOUR_INVALID)
            centre = (cz, cx / 2.0)
            radius = math.dist(start, centre)
            if radius <= _EPS or abs(math.dist(end, centre) - radius) > 1e-6:
                raise _Unverifiable(CONTOUR_INVALID)
            if math.dist(start, end) <= _EPS:
                continue
            a0 = math.atan2(start[1] - centre[1], start[0] - centre[0])
            a1 = math.atan2(end[1] - centre[1], end[0] - centre[0])
            sweep = (a1 - a0) % (2.0 * math.pi) if ccw else -((a0 - a1) % (2.0 * math.pi))
            cuts = [0.0, 1.0]
            for quarter in range(-8, 9):                      # Quadrantenpunkte im Bereich [a0, a0 + sweep]
                t = (quarter * math.pi / 2.0 - a0) / sweep if sweep != 0.0 else -1.0
                if 1e-9 < t < 1.0 - 1e-9:
                    cuts.append(t)
            cuts = sorted(set(round(c, 12) for c in cuts))
            for ta, tb in zip(cuts, cuts[1:]):
                theta_m = a0 + sweep * (ta + tb) / 2.0
                s = 1.0 if math.sin(theta_m) >= 0.0 else -1.0
                za = centre[0] + radius * math.cos(a0 + sweep * ta)
                zb = centre[0] + radius * math.cos(a0 + sweep * tb)
                pieces.append(_Piece(index, min(za, zb), max(za, zb),
                                     lambda z, s=s, c=centre, R=radius:
                                     sign * (c[1] + s * math.sqrt(max(0.0, R * R - (z - c[0]) ** 2)))))
        else:
            raise _Unverifiable(CONTOUR_INVALID)
    if not pieces and not walls:
        raise _Unverifiable(CONTOUR_EMPTY)
    return pieces, walls


@dataclass
class _Run:
    sign: int                       # +1 ueber, -1 unter der Referenz, 0 = Luecke (Kontur fehlt)
    t_start: float                  # Abstand vom Scanstart in Scanrichtung
    t_end: float
    dev_min: float                  # kleinste/groesste vorzeichenbehaftete Abweichung u - ref (an den Stuecken-Enden)
    dev_max: float
    u_start: float
    elements: List[int]
    t_origin: float = 0.0           # Anfang des Konturstuecks, in dem der Lauf beginnt (echte Konturkante)
    u_origin: float = 0.0


def _scan(pieces: List[_Piece], walls: List[_Wall], z0: float, direction: float, length: float, ref: float,
          tol: float, wall_start: float) -> Tuple[List[_Run], bool, bool]:
    """Laeuft von z0 in Richtung `direction` (+1/-1) ueber `length` und liefert die Laeufe, in denen die Kontur
    um mehr als `tol` von `ref` abweicht (oder fehlt), samt Anfangs- und Endluecke. Walls mit Abstand < wall_start
    gelten als vor dem Start. Alle Stuecke sind monoton: Schnittpunkte mit den Schwellen werden exakt (Linie) bzw. per
    Bisektion (Kreisbogen) bestimmt, Maxima liegen an den Stueckenden."""
    items: List[Tuple[float, int, float, object]] = []     # (t_start, kind, t_end, payload)
    for piece in pieces:
        t_a, t_b = (piece.zlo - z0) * direction, (piece.zhi - z0) * direction
        t_lo, t_hi = min(t_a, t_b), max(t_a, t_b)
        t_lo, t_hi = max(t_lo, 0.0), min(t_hi, length)
        if t_hi - t_lo > _EPS:
            items.append((t_lo, 1, t_hi, piece))
    for wall in walls:
        t = (wall.z - z0) * direction
        if wall_start - _EPS <= t <= length + _EPS:
            items.append((max(t, 0.0), 0, max(t, 0.0), wall))
    items.sort(key=lambda it: (it[0], it[1]))

    def band(u: float) -> int:
        d = u - ref
        return 0 if abs(d) <= tol + 1e-12 else (1 if d > 0 else -1)

    def u_at_t(piece: _Piece, t: float) -> float:
        return piece.u_of_z(z0 + direction * t)

    sub: List[Tuple[float, float, int, float, float, int, float, float]] = []   # t0, t1, band, u0, u1, element, Ursprung t/u
    cursor = 0.0
    start_gap = bool(items) and items[0][0] > _GAP or not items and length > _GAP
    end_gap = False
    last_u: Optional[float] = None
    for pos, (t_lo, kind, t_hi, payload) in enumerate(items):
        if t_lo > cursor + _GAP:
            sub.append((cursor, t_lo, 2, 0.0, 0.0, -1, cursor, 0.0))   # Luecke
        if kind == 0:
            wall = payload
            before_u, after_u = wall.u0, wall.u1
            if last_u is not None:
                if abs(wall.u1 - last_u) < abs(wall.u0 - last_u):
                    before_u, after_u = wall.u1, wall.u0
            else:
                nxt = next((p for p in items[pos + 1:] if p[1] == 1), None)
                if nxt is not None:
                    t_n = nxt[0]
                    u_n = u_at_t(nxt[3], t_n)
                    if abs(wall.u0 - u_n) < abs(wall.u1 - u_n):
                        before_u, after_u = wall.u1, wall.u0
            sub.append((t_lo, t_lo, band(before_u), before_u, before_u, wall.index, t_lo, before_u))
            sub.append((t_lo, t_lo, band(after_u), after_u, after_u, wall.index, t_lo, after_u))
            last_u = after_u
            cursor = max(cursor, t_lo)
            continue
        piece = payload
        u_a, u_b = u_at_t(piece, t_lo), u_at_t(piece, t_hi)
        cuts = [t_lo, t_hi]
        for level in (ref - tol, ref + tol):
            if min(u_a, u_b) < level < max(u_a, u_b):
                lo, hi = t_lo, t_hi
                for _ in range(80):
                    mid = (lo + hi) / 2.0
                    if (u_at_t(piece, mid) - level) * (u_a - level) > 0:
                        lo = mid
                    else:
                        hi = mid
                cuts.append((lo + hi) / 2.0)
        cuts = sorted(cuts)
        for ta, tb in zip(cuts, cuts[1:]):
            if tb - ta <= _EPS:
                continue
            ua, ub = u_at_t(piece, ta), u_at_t(piece, tb)
            mid_band = band(u_at_t(piece, (ta + tb) / 2.0))
            sub.append((ta, tb, mid_band, ua, ub, piece.index, t_lo, u_a))
        last_u = u_b
        cursor = max(cursor, t_hi)
    if cursor < length - _GAP:
        sub.append((cursor, length, 2, 0.0, 0.0, -1, cursor, 0.0))
        end_gap = True
    runs: List[_Run] = []
    for t0, t1, b, u0, u1, element, origin_t, origin_u in sub:
        if b == 0:
            continue
        sign = 0 if b == 2 else b
        d0, d1 = (u0 - ref, u1 - ref) if b != 2 else (0.0, 0.0)
        extend = (runs and runs[-1].sign == sign and abs(runs[-1].t_end - t0) <= _GAP)
        if extend:
            run = runs[-1]
            run.t_end = max(run.t_end, t1)
            run.dev_min, run.dev_max = min(run.dev_min, d0, d1), max(run.dev_max, d0, d1)
            if element >= 0 and element not in run.elements:
                run.elements.append(element)
        else:
            runs.append(_Run(sign, t0, t1, min(d0, d1), max(d0, d1), u0, [element] if element >= 0 else [],
                             origin_t, origin_u))
    return runs, start_gap, end_gap


def _check_single_valued(pieces: List[_Piece], z_lo: float, z_hi: float) -> None:
    near = [p for p in pieces if p.zhi > z_lo + _EPS and p.zlo < z_hi - _EPS]
    for i, a in enumerate(near):
        for b in near[i + 1:]:
            if min(a.zhi, b.zhi) - max(a.zlo, b.zlo) > 1e-7:
                raise _Unverifiable(CONTOUR_MULTIVALUED)


# --- Pruefung -----------------------------------------------------------------------------------------------------

def _number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{name} muss eine endliche Zahl sein, nicht {value!r}")
    return float(value)


def _u_at(pieces: List[_Piece], z: float) -> Optional[float]:
    for piece in pieces:
        if piece.zlo - 1e-9 <= z <= piece.zhi + 1e-9:
            return piece.u_of_z(min(max(z, piece.zlo), piece.zhi))
    return None


def _compare_with_din(pieces: List[_Piece], din_pieces: List[_Piece], face: float, way: float, t_a: float,
                      t_b: float) -> Tuple[float, float]:
    """(Restmaterial, Tiefe darunter) im Bereich t_a..t_b ab der Stirn: groesstes u_Werkstueck - u_DIN bzw. u_DIN -
    u_Werkstueck. Stuetzstellen: Raster 0,01 mm plus alle Stueckenden beider Konturen (Linien sind damit exakt)."""
    ts = {t_a, t_b}
    count = max(2, min(2000, int(math.ceil((t_b - t_a) / 0.01))))
    ts.update(t_a + (t_b - t_a) * i / count for i in range(count + 1))
    for piece in list(pieces) + list(din_pieces):
        for z in (piece.zlo, piece.zhi):
            t = (z - face) * way
            if t_a <= t <= t_b:
                ts.add(t)
    remaining = deeper = 0.0
    for t in sorted(ts):
        z = face + way * t
        u_work, u_din = _u_at(pieces, z), _u_at(din_pieces, z)
        if u_work is None or u_din is None:
            continue
        remaining = max(remaining, u_work - u_din)
        deeper = max(deeper, u_din - u_work)
    return remaining, deeper


def check_fit(feature: Din76Feature, contour: Sequence[Dict[str, object]], *, tolerance: float = DEFAULT_TOLERANCE,
              thread: Optional[Tuple[float, float]] = None,
              material_bounds: Optional[Tuple[Optional[float], Optional[float]]] = None,
              bore_range: Optional[Tuple[float, float]] = None,
              with_candidates: bool = True) -> FitResult:
    """Prueft `feature` gegen die Werkstueckkontur `contour` (Konturprimitive, X als Durchmesser, ohne Freistich).

    tolerance        Koinzidenzgrenze in mm (radial und axial); Vorgabe 0,001 mm - keine Toleranzannahme
    thread           optional (Start-Z, End-Z) der Gewindezone: ergibt `thread_overlap_mm` und den Konflikt
                     `thread_beyond_face`, wenn die Zone ueber die Stirn hinausreicht
    material_bounds  optional (Innen-Ø, Aussen-Ø) des Teils: Durchbruch des Freistichgrunds (aussen gegen Innen-Ø,
                     innen gegen Aussen-Ø); ohne Angabe steht "wall_thickness" in `not_checked`
    bore_range       optional (kleinste, groesste) zulaessige reale Bohrung in mm; nur wenn `feature` die reale Bohrung
                     als Oberflaeche nutzt: ausserhalb ist es der Konflikt `bore_out_of_range`. Die Grenzen sind eine
                     Eingabe des Aufrufers (keine Toleranzannahme hier); ohne sie bleibt `bore_tolerance` ungeprueft
    with_candidates  bei CONFLICT nachweislich passende Vorschlaege berechnen (jeder erneut geprueft)"""
    if not isinstance(feature, Din76Feature):
        raise TypeError("feature muss ein Din76Feature sein")
    tol = _number(tolerance, "tolerance")
    if tol <= 0.0:
        raise ValueError(f"tolerance muss positiv sein, nicht {tolerance!r}")
    face, way = feature.face_z, feature.direction
    sign = -1.0 if feature.internal else 1.0
    z_end = feature.z_extent[1]
    extent = abs(z_end - face)
    normative = {"surface_nominal": feature.surface_nominal, "surface_used": feature.surface_used,
                 "surface_source": feature.surface_source, "surface_deviation": feature.surface_deviation,
                 "tolerance_checked": False, "notes": feature.notes, "form": feature.form}
    not_checked = ["tool_motion", "g76_end_profile"]
    if material_bounds is None or all(b is None for b in material_bounds):
        not_checked.append("wall_thickness")
    bore_checked = bore_range is not None and feature.surface_source == SURFACE_ACTUAL
    if (feature.internal or feature.surface_source == SURFACE_ACTUAL) and not bore_checked:
        not_checked.append("bore_tolerance")

    def unverifiable(code: str) -> FitResult:
        return FitResult(UNVERIFIABLE, feature, unverifiable=(code,), required_mm=extent, not_checked=tuple(not_checked),
                         normative=normative)

    try:
        pieces, walls = _build_profile(contour, sign)
    except _Unverifiable as exc:
        return unverifiable(exc.code)
    u_s = sign * feature.surface_used / 2.0
    # Gewindeseite: Stirn -> Flankenende
    runs_f, gap_start_f, _gap_end_f = _scan(pieces, walls, face, way, extent, u_s, tol, wall_start=tol)
    # Rueckseite: Stirn -> weg vom Gewinde bis zum Konturende
    z_all = [p.zlo for p in pieces] + [p.zhi for p in pieces] + [w.z for w in walls]
    behind_len = max(0.0, (face - min(z_all)) if way > 0 else (max(z_all) - face))
    if face < min(z_all) - tol or face > max(z_all) + tol:
        return unverifiable(FACE_OUTSIDE_CONTOUR)
    try:
        _check_single_valued(pieces, min(face, z_end) - tol, max(face, z_end) + tol)
    except _Unverifiable as exc:
        return unverifiable(exc.code)

    conflicts: List[FitConflict] = []
    existing: List[FitExisting] = []
    nc_blockers: List[str] = []
    position = lambda t, u: (2.0 * sign * u, face + way * t)          # (X Durchmesser, Z)
    try:
        din_pieces, _din_walls = _build_profile(
            [{key: value for key, value in prim.items() if key != "feature_type"} for prim in feature.primitives()],
            sign)
    except _Unverifiable:                                              # nicht erwartet: eigene Kontur ist gueltig
        return unverifiable(CONTOUR_INVALID)

    def first_u_forward() -> Optional[float]:
        for piece in pieces:
            lo, hi = (piece.zlo, piece.zhi)
            if lo - tol <= face <= hi + tol and (hi - lo) > _EPS:
                ahead = piece.zhi - face if way > 0 else face - piece.zlo
                if ahead > _EPS:
                    return piece.u_of_z(min(max(face, lo), hi))
        return None

    level_ts = None if gap_start_f else first_u_forward()
    contour_surface = None if level_ts is None else 2.0 * sign * level_ts

    # 1) Freistichbereich entlang der berechneten Kontur
    available = extent
    runs_f = [r for r in runs_f if r.t_origin < extent - tol]
    if runs_f:
        first = runs_f[0]
        available = max(0.0, min(extent, first.t_origin)) if first.sign > 0 else extent
        uniform = (len(runs_f) == 1 and first.sign != 0 and first.t_origin <= tol and first.t_end >= extent - tol
                   and first.dev_max - first.dev_min <= tol)
        if uniform:
            offset = (first.dev_min + first.dev_max) / 2.0
            conflicts.append(FitConflict(
                SURFACE_OFFSET, face, z_end, position(first.t_origin, first.u_start), tuple(first.elements),
                abs(offset), detail={"contour_surface": 2.0 * sign * (u_s + offset),
                                     "surface_used": feature.surface_used, "offset_radial": offset * sign}))
            available = extent
        else:
            for run in runs_f:
                if run.sign == 0:
                    # Die Kontur endet im Freistichbereich: ueber ihr Ende fehlen Daten - nicht bewertbar, kein Konflikt
                    return unverifiable(CONTOUR_ENDS)
                z_a, z_b = face + way * run.t_origin, face + way * min(run.t_end, extent)
                amount = max(abs(run.dev_min), abs(run.dev_max))
                if run.sign > 0:
                    # Kontur ueber der Gewindeoberflaeche (Kragen, Schulter, Fase, Eckenradius im Bereich): dort fehlt
                    # der Raum fuer Freistich und Gewinde
                    conflicts.append(FitConflict(
                        COLLAR_IN_SPAN, min(z_a, z_b), max(z_a, z_b), position(run.t_origin, run.u_origin),
                        tuple(run.elements), amount, available_mm=available, required_mm=extent,
                        missing_mm=max(0.0, extent - available),
                        detail={"run_length": min(run.t_end, extent) - run.t_origin}))
                    continue
                # Kontur unter der Gewindeoberflaeche: bereits entferntes Material - kein Konflikt. Gegen die DIN-Kontur
                # gemessen: ueberall tiefer (nichts mehr abzutragen) oder Restmaterial ueber der DIN-Kontur.
                remaining, deeper = _compare_with_din(pieces, din_pieces, face, way, run.t_origin,
                                                      min(run.t_end, extent))
                kind = PARTIALLY_REMOVED if remaining > tol else ALREADY_REMOVED
                existing.append(FitExisting(
                    kind, min(z_a, z_b), max(z_a, z_b), position(run.t_origin, run.u_origin), tuple(run.elements),
                    amount, remaining if remaining > tol else 0.0, deeper if deeper > tol else 0.0))
            collars = [r.t_origin for r in runs_f if r.sign > 0]
            available = max(0.0, min(extent, min(collars))) if collars else extent
    # 2) Schulter hinter der Stirn
    shoulder_z: Optional[float] = None
    shoulder_height: Optional[float] = None
    if level_ts is not None:
        runs_b, _gs, _ge = _scan(pieces, walls, face, -way, behind_len, level_ts, tol, wall_start=0.0)
        first_b = runs_b[0] if runs_b else None
        if first_b is not None and first_b.sign > 0:
            shoulder_z = face - way * first_b.t_origin
            shoulder_height = max(abs(first_b.dev_min), abs(first_b.dev_max))
            # Die Stirn ist eine Planflaeche (senkrechte Wand, die auf der Gewindeoberflaeche beginnt). Steigt die Kontur
            # hinter der Stirn ueber eine Fase, einen Radius oder einen Kegel an, ist deren Anfang keine DIN-76-Stirn;
            # die Planflaeche liegt weiter hinten (dort ist der Anstieg im Freistichbereich ein Konflikt, `collar_in_span`).
            if not any(abs(w.z - shoulder_z) <= tol and min(w.u0, w.u1) <= level_ts + tol
                       and max(w.u0, w.u1) > level_ts + tol for w in walls):
                conflicts.append(FitConflict(
                    SHOULDER_NOT_PLANE, min(face, shoulder_z), max(face, shoulder_z), position(first_b.t_origin, level_ts),
                    tuple(first_b.elements), shoulder_height, detail={"shoulder_z": shoulder_z}))
            if first_b.t_origin > tol + 1e-9:
                conflicts.append(FitConflict(
                    FACE_NOT_AT_SHOULDER, min(face, shoulder_z), max(face, shoulder_z), position(0.0, level_ts),
                    tuple(first_b.elements), first_b.t_origin,
                    detail={"gap_to_shoulder": first_b.t_origin, "shoulder_z": shoulder_z}))
        else:
            reason = "drops" if first_b is not None and first_b.sign < 0 else "contour_end" if (
                first_b is not None) else "no_rise"
            conflicts.append(FitConflict(
                NO_SHOULDER, face - way * behind_len if behind_len > 0 else face, face, position(0.0, level_ts),
                tuple(first_b.elements) if first_b is not None else (), 0.0,
                detail={"reason": {"drops": 1.0, "contour_end": 2.0, "no_rise": 3.0}[reason]}))
    if bore_checked:
        lo_b, hi_b = _number(bore_range[0], "bore_range[0]"), _number(bore_range[1], "bore_range[1]")
        used = feature.surface_used
        if used < lo_b - tol or used > hi_b + tol:
            conflicts.append(FitConflict(
                BORE_OUT_OF_RANGE, face, z_end, (used, face), (), (lo_b - used) if used < lo_b else (used - hi_b),
                detail={"bore_diameter": used, "range_min": lo_b, "range_max": hi_b}))
    # 3) Materialgrenzen (optional)
    dg = feature.undercut.dg
    if material_bounds is not None:
        inner, outer = material_bounds
        if not feature.internal and inner is not None and dg <= _number(inner, "Innen-Ø") + _EPS:
            conflicts.append(FitConflict(
                WALL_BREAKTHROUGH, face, z_end, (dg, face), (), float(inner) - dg + 0.0,
                detail={"groove_diameter": dg, "inner_diameter": float(inner)}))
        if feature.internal and outer is not None and dg >= _number(outer, "Aussen-Ø") - _EPS:
            conflicts.append(FitConflict(
                WALL_BREAKTHROUGH, face, z_end, (dg, face), (), dg - float(outer) + 0.0,
                detail={"groove_diameter": dg, "outer_diameter": float(outer)}))
    # 4) Gewindezone (optional, rein geometrisch)
    overlap = None
    thread_beyond = 0.0
    if thread is not None:
        a, b = _number(thread[0], "thread[0]"), _number(thread[1], "thread[1]")
        lo, hi = min(a, b), max(a, b)
        span_lo, span_hi = min(face, z_end), max(face, z_end)
        overlap = max(0.0, min(hi, span_hi) - max(lo, span_lo))
        if abs(a - b) <= tol or (a - b) * way < 0.0:
            # Das Gewinde laeuft nicht auf die Stirn zu: Lage von Gewindeende und Freistich nicht eindeutig
            return unverifiable(THREAD_DIRECTION)
        d_end = (b - face) * way                      # Abstand des Gewindeendes von der Stirn (Gewindeseite positiv)
        if d_end < -tol:
            far = b
            conflicts.append(FitConflict(
                THREAD_BEYOND_FACE, min(far, face), max(far, face), (2.0 * sign * u_s, far), (), -d_end,
                detail={"thread_start_z": a, "thread_end_z": b}))
        elif d_end > extent + tol:
            # Das Gewinde endet vor dem Freistich: er dient nicht als Auslauf (G76-Ende liegt im vollen Material)
            conflicts.append(FitConflict(
                THREAD_END_BEFORE_RELIEF, min(z_end, b), max(z_end, b), (2.0 * sign * u_s, b), (), d_end - extent,
                available_mm=extent, required_mm=d_end,
                detail={"thread_start_z": a, "thread_end_z": b, "flank_end_z": z_end}))
    missing = max(0.0, extent - available)
    removed = sum(e.z_to - e.z_from for e in existing if e.kind == ALREADY_REMOVED)
    relief_needed = not (existing and all(e.kind == ALREADY_REMOVED for e in existing) and removed >= extent - tol)
    if existing and relief_needed:
        # Teilweise vorhandene Vertiefung: die Geometrie passt, aber der Freistich ersetzt dann keine durchgehende
        # Zylinderstrecke mehr (untere Huellkurve aus Werkstueck und DIN-Kontur) - noch nicht automatisch fahrbar
        nc_blockers.append(NC_PARTIAL_RECESS)
    coincident = extent if not runs_f else max(0.0, min(extent, runs_f[0].t_origin))
    result = FitResult(
        OK if not conflicts else CONFLICT, feature, tuple(conflicts), (), extent, available, missing, contour_surface,
        shoulder_z, shoulder_height, overlap, tuple(not_checked), normative, existing=tuple(existing),
        relief_needed=relief_needed, nc_blockers=tuple(nc_blockers), coincident_mm=coincident)
    if conflicts and with_candidates:
        found = _candidates(feature, contour, result, pieces, walls, tol, thread, material_bounds, bore_range)
        result = FitResult(result.status, feature, result.conflicts, (), extent, available, missing, contour_surface,
                           shoulder_z, shoulder_height, overlap, tuple(not_checked), normative, tuple(found),
                           no_solution=not found, existing=result.existing, relief_needed=relief_needed,
                           nc_blockers=result.nc_blockers, coincident_mm=coincident)
    return result


def _rebuild(feature: Din76Feature, **changes) -> Din76Feature:
    kwargs = {"face_z": feature.face_z, "direction": feature.direction, "short": feature.short,
              "bore_diameter": feature.surface_used if feature.surface_source == SURFACE_ACTUAL else None}
    kwargs.update(changes)
    return din76_feature(feature.diameter, feature.pitch, internal=feature.internal, verify_nc=False, **kwargs)


def _candidates(feature: Din76Feature, contour, result: FitResult, pieces: List[_Piece], walls: List[_Wall],
                tol: float, thread, material_bounds, bore_range=None) -> List[FitCandidate]:
    found: List[FitCandidate] = []

    def attempt(kind: str, changes: Dict[str, object], delta: float, decide: Tuple[str, ...] = (),
                thread_override=None, build: Optional[Dict[str, object]] = None) -> None:
        try:
            candidate = _rebuild(feature, **(build if build is not None else changes))
        except Din76Error:
            return
        verdict = check_fit(candidate, contour, tolerance=tol,
                            thread=thread_override if thread_override is not None else thread,
                            material_bounds=material_bounds, bore_range=bore_range, with_candidates=False)
        if not verdict.releasable:
            return
        found.append(FitCandidate(
            kind, changes, delta,
            {"face_z": candidate.face_z, "flank_end_z": candidate.z_extent[1],
             "extent_mm": abs(candidate.z_extent[1] - candidate.face_z), "form_" + candidate.form: 1.0},
            verdict, decide))

    kinds = {c.kind for c in result.conflicts}
    if not feature.short:
        attempt(SHORT_FORM, {"short": True}, 0.0)
    # Stirn an echte Konturkanten (Schulter bzw. Beginn eines Eckenradius) verschieben
    breaks = sorted({round(z, 9) for p in pieces for z in (p.zlo, p.zhi)} | {round(w.z, 9) for w in walls})
    for z in sorted((z for z in breaks if abs(z - feature.face_z) > tol), key=lambda z: abs(z - feature.face_z)):
        attempt(MOVE_FACE, {"face_z": z}, abs(z - feature.face_z))
        if not feature.short:
            attempt(MOVE_FACE_SHORT, {"face_z": z, "short": True}, abs(z - feature.face_z))
    if SURFACE_OFFSET in kinds and feature.internal:
        offset = next(c for c in result.conflicts if c.kind == SURFACE_OFFSET)
        measured = float(offset.detail["contour_surface"])
        attempt(ACTUAL_BORE, {"bore_diameter": measured}, abs(measured - feature.surface_used),
                decide=("norm_surface",))
    if THREAD_BEYOND_FACE in kinds and thread is not None:
        a, b = float(thread[0]), float(thread[1])
        end_beyond = (b < feature.face_z - tol) if feature.direction > 0 else (b > feature.face_z + tol)
        if end_beyond:
            new_end = feature.face_z
            amount = abs(new_end - b)
            attempt(SHORTEN_THREAD, {"thread_end_z": new_end, "thread_length": abs(new_end - a)}, amount,
                    thread_override=(a, new_end), build={})
    if THREAD_END_BEFORE_RELIEF in kinds and thread is not None:
        a = float(thread[0])
        conflict = next(c for c in result.conflicts if c.kind == THREAD_END_BEFORE_RELIEF)
        new_end = float(conflict.detail["flank_end_z"])
        attempt(LENGTHEN_THREAD, {"thread_end_z": new_end, "thread_length": abs(new_end - a)}, conflict.amount_mm,
                thread_override=(a, new_end), build={})
    # kleinste Aenderung zuerst; Formwechsel (0 mm) vor Verschiebungen
    order = {SHORT_FORM: 0, ACTUAL_BORE: 1, SHORTEN_THREAD: 1, LENGTHEN_THREAD: 1, MOVE_FACE: 2, MOVE_FACE_SHORT: 3}
    found.sort(key=lambda c: (round(c.delta_mm, 9), order.get(c.kind, 9)))
    return found[:MAX_CANDIDATES]


def fit_din76(contour: Sequence[Dict[str, object]], *, diameter: float, pitch: float, internal: bool,
              short: bool = False, face_z: float, direction: float, bore_diameter: Optional[float] = None,
              tolerance: float = DEFAULT_TOLERANCE, thread: Optional[Tuple[float, float]] = None,
              material_bounds: Optional[Tuple[Optional[float], Optional[float]]] = None,
              bore_range: Optional[Tuple[float, float]] = None,
              with_candidates: bool = True) -> FitResult:
    """Bequemer Einstieg fuer beide Reiter: baut das Merkmal mit `din76_feature` (dieselbe zentrale Funktion) und
    prueft es mit `check_fit`. Fehlerhafte Eingaben und geometrisch nicht erfuellbare DIN-Kombinationen werfen wie dort
    `Din76FeatureError` bzw. `Din76Error`."""
    feature = din76_feature(diameter, pitch, internal=internal, short=short, face_z=face_z, direction=direction,
                            bore_diameter=bore_diameter)
    return check_fit(feature, contour, tolerance=tolerance, thread=thread, material_bounds=material_bounds,
                     bore_range=bore_range, with_candidates=with_candidates)


def workpiece_contour(params: Dict[str, object]) -> List[Dict[str, object]]:
    """Werkstueckkontur ohne Freistichmerkmale aus den Parametern eines Konturschritts - vorhandene Funktion
    (`build_contour_variants`, `rough_primitives`: Freistiche ausgeblendet, Zylinder zusammengefasst)."""
    from .contour_logic import build_contour_variants
    return list(build_contour_variants(params)["rough_primitives"])


def shoulder_faces(contour: Sequence[Dict[str, object]], *, internal: bool, from_z: float, toward: float,
                   tolerance: float = DEFAULT_TOLERANCE, behind: bool = False) -> Tuple[float, ...]:
    """Z-Positionen der Konturkanten (Stueckenden, senkrechte Waende) ab `from_z` in Richtung `toward` (+1/-1),
    nach Abstand sortiert: die moeglichen Lagen einer Stirn. Ob eine Kante wirklich eine Schulter ist, entscheidet
    erst `check_fit` (Anstieg hinter der Stirn). `behind` liefert stattdessen die Kanten VOR `from_z` (entgegen
    `toward`). Ungueltige Kontur: leeres Ergebnis."""
    try:
        pieces, walls = _build_profile(contour, -1.0 if internal else 1.0)
    except _Unverifiable:
        return ()
    zs = {round(z, 9) for p in pieces for z in (p.zlo, p.zhi)} | {round(w.z, 9) for w in walls}
    if behind:
        chosen = [z for z in zs if (z - from_z) * toward < -tolerance]
    else:
        chosen = [z for z in zs if (z - from_z) * toward >= -tolerance]
    return tuple(sorted(chosen, key=lambda z: abs(z - from_z)))


def fit_thread_relief(contour: Sequence[Dict[str, object]], *, diameter: float, pitch: float, internal: bool,
                      short: bool, thread: Tuple[float, float], bore_diameter: Optional[float] = None,
                      tolerance: float = DEFAULT_TOLERANCE,
                      material_bounds: Optional[Tuple[Optional[float], Optional[float]]] = None,
                      bore_range: Optional[Tuple[float, float]] = None,
                      with_candidates: bool = True) -> FitResult:
    """Freistich am Gewindeende: die Stirn ist die erste echte Schulter der Werkstueckkontur ab dem Gewindeende in
    Gewindrichtung (`thread` = (Start-Z, End-Z)); die DIN-Kontur selbst kommt aus `din76_feature`. Das G76-Ende bleibt
    die Eingabe des Anwenders - es wird nur geprueft, ob es im Freistichbereich liegt (`thread_end_before_relief` bzw.
    `thread_beyond_face`), nie aus Normmassen abgeleitet. Findet sich keine Schulter, ist das Ergebnis UNVERIFIABLE
    (`no_shoulder_found`)."""
    a, b = _number(thread[0], "thread[0]"), _number(thread[1], "thread[1]")
    if abs(a - b) <= tolerance:
        feature = din76_feature(diameter, pitch, internal=internal, short=short, face_z=b, direction=1.0,
                                bore_diameter=bore_diameter)
        return FitResult(UNVERIFIABLE, feature, unverifiable=(THREAD_DIRECTION,),
                         required_mm=abs(feature.z_extent[1] - feature.face_z), not_checked=("tool_motion",
                                                                                              "g76_end_profile"))
    travel = 1.0 if b > a else -1.0
    way = -travel                                          # von der Stirn zum Gewinde
    faces = shoulder_faces(contour, internal=internal, from_z=b, toward=travel, tolerance=tolerance)
    # liegt keine Schulter vor dem Gewindeende, aber eine im Gewindebereich: das Gewinde reicht in die Schulter
    # (`thread_beyond_face`) - mit Vorschlag, statt "keine Schulter gefunden"
    faces += tuple(z for z in shoulder_faces(contour, internal=internal, from_z=b, toward=travel, tolerance=tolerance,
                                             behind=True) if (z - a) * travel > tolerance)
    chosen: Optional[float] = None
    for z in faces:
        probe = fit_din76(contour, diameter=diameter, pitch=pitch, internal=internal, short=short, face_z=z,
                          direction=way, bore_diameter=bore_diameter, tolerance=tolerance, thread=thread,
                          material_bounds=material_bounds, bore_range=bore_range, with_candidates=False)
        shoulder_conflict = any(c.kind in (NO_SHOULDER, FACE_NOT_AT_SHOULDER, SHOULDER_NOT_PLANE) for c in probe.conflicts)
        if probe.status != UNVERIFIABLE and not shoulder_conflict:
            chosen = z
            break
    if chosen is None:
        feature = din76_feature(diameter, pitch, internal=internal, short=short, face_z=b, direction=way,
                                bore_diameter=bore_diameter)
        return FitResult(UNVERIFIABLE, feature, unverifiable=(NO_SHOULDER_FOUND,),
                         required_mm=abs(feature.z_extent[1] - feature.face_z),
                         not_checked=("tool_motion", "g76_end_profile"))
    return fit_din76(contour, diameter=diameter, pitch=pitch, internal=internal, short=short, face_z=chosen,
                     direction=way, bore_diameter=bore_diameter, tolerance=tolerance, thread=thread,
                     material_bounds=material_bounds, bore_range=bore_range, with_candidates=with_candidates)
