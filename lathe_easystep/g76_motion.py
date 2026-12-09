"""G76-Bewegungen wie im LinuxCNC-Interpreter und ihre Pruefung gegen den Materialstand (Aufgabe 18J, 2026-10-18).

`g76_moves` bildet `Interp::convert_threading_cycle` / `threading_pass` (src/emc/rs274ngc/interp_convert.cc, lokal
unter /usr/src/linuxcnc-master) nach; die Tests vergleichen jede Bewegung mit der kanonischen Ausgabe des lokalen
rs274. Je Durchgang (Tiefe d ab |I|, d1 = |I| + |J|, dn = |I| + |J| * n^(1/R), zuletzt |I| + |K| und H Leerschnitte):
  zoff = (d - |I|) * tan(Q), Q negativ bei Fahrt nach +Z; Ziel target = Z + |K| * tan(Q)
  - Eilgang "zurueck" (back) auf X = sicher -/+ d + (|I| + |K|) bei Z = Start - zoff (vom vorigen Punkt aus schraeg),
  - Eilgang "zustellen" (in) auf X = sicher -/+ d - bzw. mit Einlaufschraege E (L1/L3) als Vorschub,
  - Vorschub "Gewinde" (over) bis target - zoff - mit Auslaufschraege E (L2/L3) zwei Vorschuebe,
  - Eilgang "heraus" (out) auf das X von "zurueck";
  zum Schluss Eilgang auf das G76-Ende. Durchmessermodus: I/J/K sind Durchmesser, Positionen hier Radius.
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

Point = Tuple[float, float]       # (z, y): y = Radius aussen, -Radius innen (Material bei kleinerem y)


def g76_moves(g76: Dict[str, float], start_r: float, start_z: float) -> List[Dict[str, object]]:
    """Bewegungen des Steuerpunkts (Radius, Z) eines G76-Satzes ab (start_r, start_z): je Bewegung "kind"
    ("rapid"/"feed"), "label" (back/in/in_taper/over/out_taper/out/end), "pass" (1..) und Anfangs-/Endpunkt."""
    i_r, j_r, k_r = g76.get("I", 0.0) / 2.0, g76.get("J", 0.0) / 2.0, g76.get("K", 0.0) / 2.0
    boring = i_r > 0.0
    safe = start_r
    full_dia_depth = abs(i_r)
    start_depth = abs(i_r) + abs(j_r)
    cut_increment = abs(j_r)
    full_threadheight = abs(k_r)
    end_depth = abs(k_r) + abs(i_r)
    end_z = g76["Z"]
    q = g76.get("Q", 0.0)
    if q == -1:
        q = 0.0
    compound = math.radians(q)
    if end_z > start_z:
        compound = -compound
    spring_cuts = int(g76["H"]) if "H" in g76 else 0
    degression = g76.get("R", 1.0) if "R" in g76 else 1.0
    if degression < 1.0:
        degression = 1.0
    taper_dist = max(0.0, g76.get("E", 0.0)) if "E" in g76 else 0.0
    if end_z > start_z:
        taper_dist = -taper_dist
    flags = max(0, int(g76.get("L", 0)))
    entry_taper, exit_taper = flags & 1, flags & 2
    target_z = end_z + abs(k_r) * math.tan(compound)
    x_at = (lambda d: safe + d) if boring else (lambda d: safe - d)
    x_back = (lambda d: safe + d - end_depth) if boring else (lambda d: safe - d + end_depth)
    x_full = (lambda d: safe + d - full_threadheight) if boring else (lambda d: safe - d + full_threadheight)
    moves: List[Dict[str, object]] = []
    pos = (start_r, start_z)

    def move(kind: str, label: str, n: int, x: float, z: float) -> None:
        nonlocal pos
        moves.append({"kind": kind, "label": label, "pass": n, "p0": pos, "p1": (x, z)})
        pos = (x, z)

    def threading_pass(n: int, depth: float, zoff: float) -> None:
        move("rapid", "back", n, x_back(depth), start_z - zoff)
        if taper_dist and entry_taper:
            move("feed", "in_taper", n, x_full(depth), start_z - zoff)
            move("feed", "in_taper", n, x_at(depth), start_z - zoff - taper_dist)
        else:
            move("rapid", "in", n, x_at(depth), start_z - zoff)
        if taper_dist and exit_taper:
            move("feed", "over", n, x_at(depth), target_z - zoff + taper_dist)
            move("feed", "out_taper", n, x_full(depth), target_z - zoff)
        else:
            move("feed", "over", n, x_at(depth), target_z - zoff)
        move("rapid", "out", n, x_back(depth), target_z - zoff)

    n, count = 1, 1
    depth = start_depth
    while depth < end_depth:
        threading_pass(count, depth, (depth - full_dia_depth) * math.tan(compound))
        n += 1
        count += 1
        depth = full_dia_depth + cut_increment * math.pow(n, 1.0 / degression)
    depth = end_depth
    for _ in range(spring_cuts + 1):
        threading_pass(count, depth, (depth - full_dia_depth) * math.tan(compound))
        count += 1
    move("rapid", "end", count - 1, start_r, end_z)
    return moves


# --- konvexe Polygone ---------------------------------------------------------------------------------------------

def _hull(points: Sequence[Point]) -> List[Point]:
    pts = sorted(set((round(z, 12), round(y, 12)) for z, y in points))
    if len(pts) <= 2:
        return list(pts)

    def cross(o: Point, a: Point, b: Point) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower: List[Point] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: List[Point] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _clip(poly: Sequence[Point], inside, cut) -> List[Point]:
    """Sutherland-Hodgman gegen eine Halbebene; `inside(p)` und `cut(a, b)` (Schnittpunkt)."""
    out: List[Point] = []
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        ia, ib = inside(a), inside(b)
        if ia:
            out.append(a)
        if ia != ib:
            out.append(cut(a, b))
    return out


def _clip_z(poly: Sequence[Point], lo: float, hi: float) -> List[Point]:
    def at_z(zc):
        return lambda a, b: (zc, a[1] + (b[1] - a[1]) * (zc - a[0]) / (b[0] - a[0]))
    poly = _clip(poly, lambda p: p[0] >= lo, at_z(lo))
    return _clip(poly, lambda p: p[0] <= hi, at_z(hi)) if poly else []


def _clip_y_below(poly: Sequence[Point], limit: float) -> List[Point]:
    return _clip(poly, lambda p: p[1] <= limit,
                 lambda a, b: (a[0] + (b[0] - a[0]) * (limit - a[1]) / (b[1] - a[1]), limit))


def tool_polygon(shape: Dict[str, object], internal: bool, z_dir: float, top: Optional[float],
                 chord: float = 1e-4, outer: bool = False) -> List[Point]:
    """Nachweisbare Schneide relativ zum Steuerpunkt in (z, y): Schneidenkreis (Mittelpunkt nach Q, Radius D/2) und,
    wenn `top` gesetzt ist (gueltige I/J), die tangentialen Kanten bis zur Hoehe `top` ueber dem Steuerpunkt. Ohne
    Radius und Kanten: der Punkt selbst.
    Der Kreisbogen wird in Schritten d mit Pfeilhoehe R*(1 - cos(d/2)) <= `chord` angenaehert (18N):
    - innen (`outer` False): Ecken auf dem Kreis - das Polygon liegt im Kreis, es fehlen hoechstens R*(1 - cos(d/2));
    - aussen (`outer` True): Kanten tangential am Kreis (Ecken auf R / cos(d/2)) - das Polygon enthaelt den Kreis, es
      ragt hoechstens R*(1/cos(d/2) - 1) darueber hinaus.
    Der wahre Rand liegt zwischen beiden; Abstand hoechstens R*(1/cos(d/2) - cos(d/2))."""
    radius = float(shape["radius"])
    sign = -1.0 if internal else 1.0
    cz, cy = float(shape["d_z"]), sign * float(shape["d_r"])
    step = 2.0 * math.acos(max(-1.0, 1.0 - chord / radius)) if 0.0 < chord < radius else math.pi / 2.0

    def arc(a0: float, span: float) -> List[Point]:
        count = max(1, int(math.ceil(abs(span) / step)))
        d = span / count
        if not outer:
            return [(cz + radius * math.cos(a0 + d * k), cy + radius * math.sin(a0 + d * k)) for k in range(count + 1)]
        far = radius / math.cos(d / 2.0)
        return ([(cz + radius * math.cos(a0), cy + radius * math.sin(a0))]
                + [(cz + far * math.cos(a0 + d * (k + 0.5)), cy + far * math.sin(a0 + d * (k + 0.5)))
                   for k in range(count)]
                + [(cz + radius * math.cos(a0 + span), cy + radius * math.sin(a0 + span))])

    if top is None or shape.get("beta") is None:
        if radius <= 0.0:
            return [(0.0, 0.0)]
        count = max(8, int(math.ceil(2.0 * math.pi / step)))
        far = radius / math.cos(math.pi / count) if outer else radius
        return [(cz + far * math.cos(2.0 * math.pi * k / count), cy + far * math.sin(2.0 * math.pi * k / count))
                for k in range(count)]
    rear, front = [(z_dir * math.sin(b), math.cos(b)) for b in (float(shape["rear_tilt"]), float(shape["beta"]))]
    bis = (rear[0] + front[0], rear[1] + front[1])

    def outward(d):
        n = (d[1], -d[0])
        return n if n[0] * bis[0] + n[1] * bis[1] <= 0.0 else (-n[0], -n[1])
    n_rear, n_front = outward(rear), outward(front)
    if radius > 0.0:
        a_rear, a_front = math.atan2(n_rear[1], n_rear[0]), math.atan2(n_front[1], n_front[0])
        a_down = math.atan2(-bis[1], -bis[0])
        ccw = (a_front - a_rear) % (2.0 * math.pi)
        span = ccw if (a_down - a_rear) % (2.0 * math.pi) <= ccw else ccw - 2.0 * math.pi
        points = arc(a_rear, span)
    else:
        points = [(cz, cy)]
    far = 10.0 * (abs(top) + radius + 1.0)
    pts = points + [(points[-1][0] + far * front[0], points[-1][1] + far * front[1]),
                    (points[0][0] + far * rear[0], points[0][1] + far * rear[1])]
    return _clip_y_below(_hull(pts), top)


# --- oertlicher Materialstand (Aufgabe 18L, 2026-10-19) ------------------------------------------------------------
# Material im Bereich einer Bewegung = konvexe Teilstuecke (Schwenkbereich der Schneide geschnitten mit dem Material
# unter jedem linearen Stueck der Oberflaeche vor dem Step). Davon wird jede bis dahin tatsaechlich gefahrene
# Vorschubflaeche (konvexe Huelle der nachweisbaren Schneide an Anfang und Ende des Vorschubs) exakt abgezogen - nur
# dort, wo sie liegt. Was bleibt, ist noch vorhandenes Material.

def swept_polygon(poly: Sequence[Point], p0: Point, p1: Point) -> List[Point]:
    """Von der Schneide `poly` (relativ zum Steuerpunkt, konvex, gegen den Uhrzeigersinn) zwischen p0 und p1
    ueberstrichene Flaeche = Minkowski-Summe mit der Strecke, gegen den Uhrzeigersinn; fuer eine Punktschneide die
    Strecke selbst. Linear ohne Sortieren: Kanten, deren Aussennormale in Bewegungsrichtung zeigt, gehoeren zur
    Endlage, die uebrigen zur Anfangslage; an den beiden Uebergaengen beide Punkte."""
    vz, vy = p1[0] - p0[0], p1[1] - p0[1]
    m = len(poly)
    if m < 3:
        hull = _hull([(z + p0[0], y + p0[1]) for z, y in poly] + [(z + p1[0], y + p1[1]) for z, y in poly])
        return hull * 2 if len(hull) == 1 else hull
    facing = []
    for i in range(m):
        (az, ay), (bz, by) = poly[i], poly[(i + 1) % m]
        facing.append((by - ay) * vz - (bz - az) * vy)          # Aussennormale (dy, -dz) mal Bewegung
    out: List[Point] = []
    for i in range(m):
        before, after = facing[i - 1], facing[i]
        q, back, front = poly[i], (poly[i][0] + p0[0], poly[i][1] + p0[1]), (poly[i][0] + p1[0], poly[i][1] + p1[1])
        if before <= 0.0 and after <= 0.0:
            out.append(back)
        elif before >= 0.0 and after >= 0.0:
            out.append(front)
        elif before < 0.0 < after:
            out.extend((back, front))
        else:
            out.extend((front, back))
    return out


def _cross(a: Point, b: Point, p: Point) -> float:
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _clip_halfplane(poly: Sequence[Point], a: Point, b: Point, keep_left: bool) -> List[Point]:
    """Teil von `poly` links (keep_left) bzw. rechts der Geraden a->b."""
    sign = 1.0 if keep_left else -1.0

    def inside(p: Point) -> bool:
        return sign * _cross(a, b, p) >= 0.0

    def cut(p: Point, q: Point) -> Point:
        cp, cq = _cross(a, b, p), _cross(a, b, q)
        s = cp / (cp - cq)
        return (p[0] + (q[0] - p[0]) * s, p[1] + (q[1] - p[1]) * s)
    return _clip(poly, inside, cut)


def _area(poly: Sequence[Point]) -> float:
    return 0.5 * abs(sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1]
                         for i in range(len(poly))))


def _bbox(poly: Sequence[Point]) -> Tuple[float, float, float, float]:
    zs, ys = [p[0] for p in poly], [p[1] for p in poly]
    return min(zs), max(zs), min(ys), max(ys)


def _overlaps(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1] and a[2] <= b[3] and b[2] <= a[3]


def material_in(swept: Sequence[Point], pieces: Sequence[Tuple[float, float, float, float]]) -> List[List[Point]]:
    """Schwenkflaeche geschnitten mit dem Material unter jedem Oberflaechenstueck (z0, y0, z1, y1) - konvexe Teile."""
    box = _bbox(swept)
    out: List[List[Point]] = []
    for z0, y0, z1, y1 in pieces:
        if z1 <= box[0] or z0 >= box[1] or max(y0, y1) < box[2]:
            continue                                        # ausserhalb bzw. Oberflaeche unter der Schwenkflaeche
        part = _clip_z(swept, z0, z1)
        if len(part) < 2:
            continue
        # unter der Oberflaechengeraden: rechts von (z0, y0) -> (z1, y1) bei steigendem z
        part = _clip_halfplane(part, (z0, y0), (z1, y1), keep_left=False)
        if len(part) >= 2:
            out.append(part)
    return out


def subtract(parts: List[List[Point]], cutter: Sequence[Point]) -> List[List[Point]]:
    """Konvexe Teile minus konvexe Flaeche `cutter` (gegen den Uhrzeigersinn), exakt in konvexe Teile zerlegt."""
    if len(cutter) < 3 or _area(cutter) <= 1e-15:
        return parts                                        # eine Punktschneide entfernt keine Flaeche
    cbox = _bbox(cutter)
    out: List[List[Point]] = []
    n = len(cutter)
    for part in parts:
        if not _overlaps(_bbox(part), cbox):
            out.append(part)
            continue
        degenerate = _area(part) <= 1e-15                   # Strecke (Punktschneide)
        rest = list(part)
        for i in range(n):
            a, b = cutter[i], cutter[(i + 1) % n]
            # Vorzeichen der Ecken: ganz auf einer Seite der Kante -> ohne Schnitt entschieden (gleiches Ergebnis)
            side = [(b[0] - a[0]) * (q[1] - a[1]) - (b[1] - a[1]) * (q[0] - a[0]) for q in rest]
            if min(side) >= 0.0:
                continue                                    # ganz innerhalb dieser Kante
            if max(side) < 0.0:
                if degenerate or _area(rest) > 1e-14:       # Flaechenrest ohne Flaeche (Randlinie) ist kein Material
                    out.append(rest)                        # ganz ausserhalb: Teil bleibt vollstaendig
                rest = []
                break
            outside = _clip_halfplane(rest, a, b, keep_left=False)
            if len(outside) >= 2 and (_area(outside) > 1e-14 if not degenerate else
                                      max(abs(q[0] - outside[0][0]) + abs(q[1] - outside[0][1])
                                          for q in outside) > 1e-12):
                out.append(outside)
            rest = _clip_halfplane(rest, a, b, keep_left=True)
            if len(rest) < 2:
                break
    return out


def _chord(part: Sequence[Point], z: float) -> Optional[Tuple[float, float]]:
    """Senkrechte Sehne (y_min, y_max) des konvexen Teils bei z oder None."""
    ys = []
    n = len(part)
    for i in range(n):
        (za, ya), (zb, yb) = part[i], part[(i + 1) % n]
        if abs(zb - za) <= 1e-12:
            if abs(za - z) <= 1e-12:
                ys.extend((ya, yb))
            continue
        if min(za, zb) - 1e-12 <= z <= max(za, zb) + 1e-12:
            ys.append(ya + (yb - ya) * (z - za) / (zb - za))
    return (min(ys), max(ys)) if ys else None


def thickest(parts: Sequence[Sequence[Point]],
             pieces: Sequence[Tuple[float, float, float, float]] = ()) -> Optional[Dict[str, float]]:
    """Groesste radiale Dicke des verbliebenen Materials (18N): an jeder Stelle z die Laenge der VEREINIGUNG der
    senkrechten Sehnen aller Teile - ueberlappende oder an gemeinsamen Kanten anliegende Teile zaehlen einmal, eine
    weitere Unterteilung derselben Flaeche aendert nichts. Die Laenge ist zwischen den Ecken aller Teile und den
    Schnittpunkten ihrer Kanten linear; dort (und nur dort) wird ausgewertet - exakt.
    Eine Punktschneide ueberstreicht nur eine Strecke: dort zaehlt, wie tief ihre Punkte unter der Oberflaeche
    `pieces` liegen (eine Punktschneide entfernt nichts)."""
    best = None
    for part in parts:
        if _area(part) > 1e-15:
            continue
        for z, y in part:
            for z0, y0, z1, y1 in pieces:
                if z0 - 1e-12 <= z <= z1 + 1e-12 and z1 > z0:
                    depth = y0 + (y1 - y0) * (z - z0) / (z1 - z0) - y
                    if best is None or depth > best["depth"]:
                        best = {"depth": depth, "z": z, "y": y}
    parts = [part for part in parts if _area(part) > 1e-15]
    if not parts:
        return best
    edges = [((part[i][0], part[i][1]), (part[(i + 1) % len(part)][0], part[(i + 1) % len(part)][1]))
             for part in parts for i in range(len(part))]
    marks = {p[0] for part in parts for p in part}
    sloped = [(a, b) for a, b in edges if abs(b[0] - a[0]) > 1e-12]
    for i, (a, b) in enumerate(sloped):
        for c, d in sloped[i + 1:]:
            lo, hi = max(min(a[0], b[0]), min(c[0], d[0])), min(max(a[0], b[0]), max(c[0], d[0]))
            if hi <= lo:
                continue
            s1 = (b[1] - a[1]) / (b[0] - a[0])
            s2 = (d[1] - c[1]) / (d[0] - c[0])
            if abs(s1 - s2) <= 1e-15:
                continue
            z = (c[1] - s2 * c[0] - a[1] + s1 * a[0]) / (s1 - s2)
            if lo < z < hi:
                marks.add(z)
    for z in sorted(marks):
        spans = sorted(chord for chord in (_chord(part, z) for part in parts) if chord is not None)
        total, bottom, reach = 0.0, None, -math.inf
        for y0, y1 in spans:
            if y0 > reach:
                total += y1 - y0
                reach = y1
            elif y1 > reach:
                total += y1 - reach
                reach = y1
            if bottom is None:
                bottom = y0
        if spans and (best is None or total > best["depth"]):
            best = {"depth": total, "z": z, "y": bottom}           # tiefste Stelle des verbliebenen Materials
    return best


def left_over(parts: List[List[Point]], cutters: Sequence[Sequence[Point]],
              pieces: Sequence[Tuple[float, float, float, float]], tol: float) -> Optional[Dict[str, float]]:
    """Verbliebenes Material `parts` minus der Vereinigung `cutters`, groesste radiale Dicke ueber `tol` oder None.
    Die Reihenfolge des Abziehens aendert das Ergebnis nicht; die juengsten (zuletzt angehaengten) zuerst, Abbruch
    sobald eine obere Schranke der Dicke (Summe der Hoehen aller Teile) `tol` nicht mehr erreicht."""
    for cut in reversed(list(cutters)):
        if not parts:
            break
        parts = subtract(parts, cut)
        if sum(max(q[1] for q in part) - min(q[1] for q in part) for part in parts) <= tol:
            return None
    hit = thickest(parts, pieces) if parts else None
    return hit if hit is not None and hit["depth"] > tol else None


def classify_rapid(swept_in: Sequence[Point], swept_out: Sequence[Point],
                   pieces: Sequence[Tuple[float, float, float, float]], proven: Sequence[Sequence[Point]],
                   possible: Sequence[Sequence[Point]], tol: float) -> Tuple[Optional[str], Optional[Dict[str, float]]]:
    """Dreistufige Einstufung einer Eilgangbewegung (18L/18N):
    - "block": in der INNEREN Schwenkflaeche (liegt in der wahren) bleibt nach Abzug alles HOECHSTENS Entfernten
      (aeussere, groesste mit den Daten vereinbare Schneide) Material ueber `tol` - sicher getroffen;
    - None (frei): in der AEUSSEREN Schwenkflaeche (enthaelt die wahre) bleibt nach Abzug des NACHWEISBAR Entfernten
      (innere Schneide) nichts ueber `tol` - nachweisbar frei;
    - "hint": dazwischen (nicht beschriebene Plattenteile oder Grenzbereich der Kreisannaeherung).
    `proven`/`possible` gleich (Werkzeug ohne Kanten): dann nur Sperre oder Hinweis nach dem hoechstens Entfernten."""
    outer = material_in(swept_out, pieces)
    if not outer:
        return None, None
    # Reihenfolge ohne Einfluss auf das Ergebnis: das sicher Verbliebene (innere Flaeche minus hoechstens Entferntes)
    # ist Teil des Rests der Freiheitspruefung (aeussere Flaeche minus nachweisbar Entferntes) - ist dieser schon
    # unter `tol`, kann nichts gesperrt sein
    note = left_over(outer, proven, pieces, tol)
    if note is None:
        return None, None
    hit = left_over(material_in(swept_in, pieces), possible, pieces, tol)
    return ("block", hit) if hit is not None else ("hint", note)
