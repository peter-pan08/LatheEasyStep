"""Backengrenze ZB (Praxis-Audit F7, Definition des Anwenders 2026-10-02).

ZB ist die Z-Position, an der - von Z0 aus gesehen - die Spannbacken
beginnen. Fuer die Aussenbearbeitung ist sie eine harte Z-Grenze: kein Teil
eines Aussenwerkzeugs darf bis hinter ZB fahren. Der Sicherheitsrand um
Futter und Backen (`jaw_clearance` der Futter-Vorgabe, derselbe Rand, der
die Sperrzone radial ueber den Futterdurchmesser hinaus erweitert) liegt
VOR ZB auf der Werkstueckseite; ZB selbst wird nicht verschoben.

ZB = 0 bedeutet weiterhin "nicht gesetzt" (UI-Vorgabe des Feldes, keine
eigene Gesetzt-Information im Programmkopf): dann gibt es keine Grenze.

Innenbearbeitung (Innenkontur, Inneneinstich, Innengewinde, Bohren) faehrt
in der Bohrung und darf axial an den aussen liegenden Backen vorbei - sie
wird hier nicht geprueft; die vorhandene Sperrzone (`chuck_no_go_*`) gilt
unveraendert.
"""
from __future__ import annotations

import math
import re
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .gcode_utils import float_or_none, get_tool_number, is_internal_side
from .model import Operation, OpType

Point = Tuple[float, float]  # (Radius, Z)

# "jaw_clearance": Sicherheitsrand um Futter und Backen fuer die Futter-
# Sperrzone (radial und axial). Nicht der Sicherheitsabstand SC des
# Programmkopfs (Eilgang-Abstand zum Werkstueck) - bis 2026-09-30 hiessen
# beide "sc", und das Preset schrieb den Futterrand in das SC-Feld.
CHUCK_PRESETS: Dict[int, Dict[str, float]] = {
    80: {"jaw_depth_z": 18.0, "jaw_band": 12.0, "jaw_clearance": 1.5},
    100: {"jaw_depth_z": 22.0, "jaw_band": 14.0, "jaw_clearance": 2.0},
    125: {"jaw_depth_z": 26.0, "jaw_band": 16.0, "jaw_clearance": 2.5},
    160: {"jaw_depth_z": 32.0, "jaw_band": 20.0, "jaw_clearance": 3.0},
    200: {"jaw_depth_z": 38.0, "jaw_band": 24.0, "jaw_clearance": 3.5},
    250: {"jaw_depth_z": 45.0, "jaw_band": 28.0, "jaw_clearance": 4.0},
}

CHUCK_PROFILE_MODIFIERS: Dict[int, Dict[str, float]] = {
    0: {"jaw_depth_mul": 1.00, "jaw_band_mul": 1.00, "jaw_clearance_add": 0.0},   # 3-Backen Standard
    1: {"jaw_depth_mul": 0.75, "jaw_band_mul": 0.80, "jaw_clearance_add": -0.3},  # Softjaws
    2: {"jaw_depth_mul": 1.20, "jaw_band_mul": 1.30, "jaw_clearance_add": 0.8},   # Innenausdrehen
}

# IDs der Combo `program_chuck_profile` (Speicherformat) -> Index oben.
CHUCK_PROFILE_IDS = {"standard_3jaw": 0, "softjaws": 1, "boring": 2}


def jaw_clearance_for(size_mm: int, profile_idx: int) -> float:
    preset = CHUCK_PRESETS[size_mm]
    profile_mod = CHUCK_PROFILE_MODIFIERS.get(profile_idx, CHUCK_PROFILE_MODIFIERS[0])
    return max(0.2, float(preset["jaw_clearance"]) + float(profile_mod.get("jaw_clearance_add", 0.0)))


def _chuck_size(value: object) -> int:
    if isinstance(value, str):
        token = value.strip().lower()
        return int(token) if token.isdigit() else 0
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _profile_index(value: object) -> int:
    if isinstance(value, str):
        token = value.strip().lower()
        if token in CHUCK_PROFILE_IDS:
            return CHUCK_PROFILE_IDS[token]
        return int(token) if token.isdigit() else 0
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def jaw_limit(settings: Optional[Dict[str, object]]) -> Optional[Tuple[float, float]]:
    """(ZB, Sicherheitsrand) oder None, wenn ZB nicht gesetzt ist (0/leer).
    Ohne Futter-Vorgabe ist kein Backenrand bekannt: Rand 0, ZB selbst
    bleibt die Grenze."""
    if not settings:
        return None
    zb = float_or_none(settings.get("zb"))
    if zb is None or abs(zb) < 1e-9:
        return None
    size = _chuck_size(settings.get("chuck_size"))
    margin = jaw_clearance_for(size, _profile_index(settings.get("chuck_profile"))) if size in CHUCK_PRESETS else 0.0
    return zb, margin


def operation_is_external(op: Operation) -> bool:
    """Aussenbearbeitung nach der Operations-Klassifikation (nicht nach X)."""
    p = op.params or {}
    if op.op_type == OpType.ABSPANEN:
        return not is_internal_side(p.get("side", 0))
    if op.op_type in (OpType.FACE, OpType.TURN):
        return True
    if op.op_type == OpType.GROOVE:
        try:
            lage = int(float(p.get("lage", 0) or 0))
        except (TypeError, ValueError):
            lage = 1 if is_internal_side(p.get("lage")) else 0
        return lage != 1
    if op.op_type == OpType.THREAD:
        return not is_internal_side(p.get("orientation", "external"))
    return False


def _tool_value(tool_info: object, key: str) -> object:
    getter = getattr(tool_info, "get", None)
    if callable(getter):
        return getter(key)
    return getattr(tool_info, key, None)


def tool_nose(settings: Dict[str, object], tool_num: int) -> Tuple[float, int]:
    """(Schneidenradius, Schneidenlage) aus der Werkzeugtabelle; unbekannt:
    (0, 0) - dann zaehlt der Steuerpunkt selbst."""
    info = (settings.get("tools") or {}).get(tool_num)
    if info is None:
        return 0.0, 0
    radius = float_or_none(_tool_value(info, "radius_mm")) or 0.0
    q = _tool_value(info, "q")
    if q is None:
        q = _tool_value(info, "orientation")
    try:
        q = int(float(q or 0))
    except (TypeError, ValueError):
        q = 0
    return max(0.0, radius), q


def nose_center_offset(radius: float, orientation: int) -> Tuple[float, float]:
    """(dX als Radius, dZ) vom Steuerpunkt zum Schneidenmittelpunkt (LinuxCNC
    `latheorigin`); Lage 0/9 bzw. unbekannt: Mittelpunkt = Steuerpunkt."""
    d_r = radius if orientation in (1, 2, 6) else (-radius if orientation in (3, 4, 8) else 0.0)
    d_z = radius if orientation in (2, 3, 7) else (-radius if orientation in (1, 4, 5) else 0.0)
    return d_r, d_z


def _nose_min_z_uncompensated(z: float, radius: float, orientation: int) -> float:
    """Tiefster Z-Punkt des Schneidenkreises zu einem Steuerpunkt (LinuxCNC
    `latheorigin`: Lage 2/3/7 Mittelpunkt +R in Z, 1/4/5 -R, sonst 0)."""
    if orientation in (2, 3, 7):
        center = z + radius
    elif orientation in (1, 4, 5):
        center = z - radius
    else:
        center = z
    return center - radius


_WORD = re.compile(r"([A-Z])\s*([-+]?\d*\.?\d+)")


def _words(line: str) -> Tuple[List[str], Dict[str, float]]:
    text = re.sub(r"\([^)]*\)", "", line.split(";", 1)[0]).upper()
    gcodes: List[str] = []
    values: Dict[str, float] = {}
    for letter, number in _WORD.findall(text):
        if letter == "G":
            gcodes.append(number.lstrip("+"))
        elif letter not in values:
            values[letter] = float(number)
    return gcodes, values


def _arc_points(start: Point, end: Point, center: Point, ccw: bool, step: float = 0.05) -> List[Point]:
    """Bogen im (Radius, Z)-System, G3 = positiver Drehsinn von +Z nach +X
    (G18, wie die rs274-Kanonik `ARC_FEED`)."""
    cr, cz = center
    a0 = math.atan2(start[0] - cr, start[1] - cz)
    a1 = math.atan2(end[0] - cr, end[1] - cz)
    radius = math.hypot(start[0] - cr, start[1] - cz)
    sweep = a1 - a0
    if ccw:
        while sweep <= 0.0:
            sweep += 2.0 * math.pi
    else:
        while sweep >= 0.0:
            sweep -= 2.0 * math.pi
    n = max(2, int(abs(sweep) * radius / step) + 1)
    fractions = [i / n for i in range(n + 1)]
    # Include exact axial extrema: a sample grid alone can miss the jaw
    # boundary even when both arc endpoints are clear.
    for angle in (0.0, math.pi):
        delta = (angle - a0) % (2 * math.pi) if sweep > 0 else -((a0 - angle) % (2 * math.pi))
        if 0 <= delta / sweep <= 1:
            fractions.append(delta / sweep)
    return [(cr + radius * math.sin(a0 + sweep * t), cz + radius * math.cos(a0 + sweep * t))
            for t in sorted(set(fractions))]


def compensated_nose_min_z(path: Sequence[Point], radius: float, right: bool) -> Optional[float]:
    """Axial envelope of a compensated polyline, including corner swings.

    Concave corners trim the two offset lines at their intersection;
    convex corners join them around the vertex. Compute endpoints and
    the downward normal analytically, never by a finite candidate grid.
    LinuxCNC rejects paths whose segments cannot accommodate compensation.
    """
    pts = [p for i, p in enumerate(path) if i == 0 or math.dist(p, path[i - 1]) > 1e-9]
    if len(pts) < 2 or radius <= 1e-9:
        return min((p[1] - radius for p in pts), default=None)
    side = 1.0 if right else -1.0
    directions, normals = [], []
    starts, ends = [], []
    for a, b in zip(pts, pts[1:]):
        dr, dz = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dr, dz)
        d = (dr / length, dz / length)
        n = (-d[1] * side, d[0] * side)
        directions.append(d)
        normals.append(n)
        starts.append((a[0] + radius * n[0], a[1] + radius * n[1]))
        ends.append((b[0] + radius * n[0], b[1] + radius * n[1]))
    swings = []
    for i in range(1, len(pts) - 1):
        d, e = directions[i - 1], directions[i]
        cross = d[0] * e[1] - d[1] * e[0]
        if abs(cross) < 1e-10:
            # A reversal has no unique offset intersection. Keep the full
            # circle as a conservative bound; rs274 validates the path.
            if d[0] * e[0] + d[1] * e[1] < 0:
                swings.append(pts[i][1] - radius)
            continue
        if cross * side > 0:  # concave: intersect offset lines
            a, b = ends[i - 1], starts[i]
            t = ((b[0] - a[0]) * e[1] - (b[1] - a[1]) * e[0]) / cross
            point = (a[0] + t * d[0], a[1] + t * d[1])
            ends[i - 1] = starts[i] = point
        else:  # convex: circular join about the programmed corner
            a0 = math.atan2(normals[i - 1][0], normals[i - 1][1])
            a1 = math.atan2(normals[i][0], normals[i][1])
            sweep = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
            down = (math.pi - a0 + math.pi) % (2 * math.pi) - math.pi
            if min(0, sweep) <= down <= max(0, sweep):
                swings.append(pts[i][1] - radius)
    return min([p[1] for p in starts + ends] + swings) - radius


def _groove_call_min_z(line: str) -> Optional[float]:
    """o220-Zyklus: Breitenachse Z (Mantel) - die Platte reicht bis zur
    Nutflanke C - Nutbreite/2, mit Spanbruch um dessen Amplitude weiter;
    Stirneinstich: Zustellachse Z bis Aend."""
    args = [float(v) for v in re.findall(r"\[\s*([-+]?\d*\.?\d+)\s*\]", line)]
    if len(args) < 14:
        return None
    mode, _wtool, wnut, c_val, start, end = args[:6]
    camp, chip_n = abs(args[12]), args[13]
    if int(round(mode)) == 0:
        return c_val - 0.5 * wnut - (camp if chip_n > 0 else 0.0)
    return min(start, end)


def tool_reach_min_z(lines: Iterable[str], *, nose_radius: float, orientation: int,
                     subs: Optional[Dict[int, List[str]]] = None,
                     start_z: Optional[float] = None, start_x: Optional[float] = None,
                     tools: Optional[Dict[int, object]] = None,
                     axial_half_width: float = 0.0) -> Tuple[Optional[float], str]:
    """Tiefster Z-Punkt, den das Werkzeug mit diesen G-Code-Zeilen erreicht
    (Steuerpunkt + Schneidenkreis; korrigierte Abschnitte geometrisch, o220-
    Einstiche mit Plattenbreite, G76 mit halber Steigung = Gewindeprofil,
    G71/G72 ueber die Kontur-Subroutine)."""
    best: Optional[float] = None
    where = ""
    x: Optional[float] = start_x
    z: Optional[float] = start_z
    motion = None
    comp: Optional[Tuple[float, int, bool]] = None
    comp_path: List[Point] = []
    comp_line = ""

    def physical_z(value: float) -> float:
        return min(_nose_min_z_uncompensated(value, nose_radius, orientation), value - axial_half_width)

    def take(value: Optional[float], text: str) -> None:
        nonlocal best, where
        if value is not None and (best is None or value < best - 1e-12):
            best, where = value, text.strip()

    def flush_comp() -> None:
        nonlocal comp_path
        if comp is not None and len(comp_path) >= 2:
            take(compensated_nose_min_z(comp_path, comp[0], comp[2]), comp_line)
        comp_path = []

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("(") or line.lower().startswith("o") and " call" not in line.lower():
            continue
        if re.match(r"^o\d+\s+call\b", line, re.IGNORECASE):
            if line.lower().startswith("o220"):
                take(_groove_call_min_z(line), line)
            continue
        gcodes, words = _words(line)
        if "T" in words and re.search(r"\bM0?6\b", line, re.I):
            flush_comp()
            comp = None
            nose_radius, orientation = tool_nose({"tools": tools or {}}, int(words["T"]))
            info = (tools or {}).get(int(words["T"]))
            axial_half_width = (float_or_none(_tool_value(info, "insert_width_mm")) or 0.0) / 2.0
            x = z = None
            continue
        if "53" in gcodes:
            # A machine-coordinate endpoint cannot become a work-coordinate
            # starting point. Frame moves receive a runtime guard separately.
            x = z = None
            continue
        if "40" in gcodes:
            flush_comp()
            comp = None
            # Die naechste Bewegung (Abwahl) endet am unkorrigierten Punkt.
        for code in ("41.1", "42.1"):
            if code in gcodes:
                flush_comp()
                d = words.get("D", 0.0)
                comp = (abs(d) / 2.0, int(words.get("L", orientation) or orientation), code == "42.1")
                comp_line = line
                comp_path = []
        if "76" in gcodes:
            if "Z" in words:
                take(min(physical_z(words["Z"]), words["Z"] - 0.5 * abs(words.get("P", 0.0))), line)
            continue
        if any(code in gcodes for code in ("70", "71", "72")) and "Q" in words:
            sub = (subs or {}).get(int(words["Q"]))
            if sub:
                inner, _ = tool_reach_min_z([l for l in sub if not l.strip().lower().startswith("o")],
                                            nose_radius=nose_radius, orientation=orientation,
                                            start_x=words.get("X", x), start_z=words.get("Z", z),
                                            tools=tools, axial_half_width=axial_half_width)
                take(inner, line)
            if "Z" in words:
                take(physical_z(words["Z"]), line)
            x = z = None
            continue
        for code in ("0", "00", "1", "01", "2", "02", "3", "03"):
            if code in gcodes:
                motion = int(code)
        if motion is None or ("X" not in words and "Z" not in words):
            continue
        new_x = words.get("X", x)
        new_z = words.get("Z", z)
        if new_z is None:
            x = new_x
            continue
        end = ((new_x or 0.0) / 2.0, new_z)
        start = ((x or 0.0) / 2.0, z) if z is not None else None
        points: List[Point] = [end]
        if motion in (2, 3) and start is not None and ("I" in words or "K" in words):
            center = (start[0] + words.get("I", 0.0), start[1] + words.get("K", 0.0))
            points = _arc_points(start, end, center, ccw=(motion == 3))
            if comp is not None:
                # Exact untrimmed offset-arc envelope, including Z extrema.
                # At adjacent concave corners this may be conservative; it
                # must never underestimate reach through chord sampling.
                arc_r = math.dist(start, center)
                offset_r = arc_r + (comp[0] if comp[2] == (motion == 3) else -comp[0])
                if arc_r > 1e-12:
                    take(min(center[1] + (p[1] - center[1]) * offset_r / arc_r for p in points) - comp[0], line)
        if comp is not None:
            if not comp_path and start is not None:
                # Anfahrbewegung: Start unkorrigiert, Ende auf der Bahn.
                take(physical_z(start[1]), line)
                comp_path.append(end)
            else:
                comp_path.extend(points[1:] if len(points) > 1 else points)
        else:
            for p in points:
                take(physical_z(p[1]), line)
        x, z = new_x, new_z
    flush_comp()
    return best, where


def axial_half_width_for(op: Operation, settings: Dict[str, object], tool: int) -> float:
    """Known axial insert extent; never classify a tool from its X position."""
    info = (settings.get("tools") or {}).get(tool)
    width = float_or_none(_tool_value(info, "insert_width_mm")) or 0.0
    p = op.params or {}
    if op.op_type == OpType.GROOVE and int(float(p.get("lage", 0) or 0)) == 0:
        if p.get("use_tool_width"):
            width = float_or_none(p.get("cutting_width", p.get("wtool"))) or width
        elif width <= 0:
            width = float_or_none(p.get("width", p.get("wnut"))) or 0.0
    if op.op_type == OpType.THREAD:
        width = max(width, float_or_none(p.get("pitch")) or 0.0)
    return max(0.0, width / 2.0)


def guard_machine_moves(lines: List[str], op: Operation, settings: Dict[str, object], tool: int) -> List[str]:
    """G53/end expressions need the runtime work-to-machine Z translation.

    ZB is a work coordinate. Never compare a G53 literal with it in Python.
    M6's own machine movements remain the machine configuration's contract.
    The guard covers LES moves with a known externally classified tool.
    """
    from .gcode_utils import gcode_comment
    limit = jaw_limit(settings)
    if limit is None or not operation_is_external(op):
        return lines
    radius, orientation = tool_nose(settings, tool)
    half_width = axial_half_width_for(op, settings, tool)
    result = []
    for line in lines:
        gcodes, values = _words(line)
        if "T" in values and re.search(r"\bM0?6\b", line, re.I):
            tool = int(values["T"])
            radius, orientation = tool_nose(settings, tool)
            half_width = axial_half_width_for(op, settings, tool)
        target = None
        if "53" in gcodes and "Z" in values:
            target = f"{values['Z']:.9f} - [#<_abs_z> - #<_z>]"
        elif any(g in gcodes for g in ("0", "00", "1", "01")) and "Z[" in line:
            target = line.split("Z", 1)[1].split(" F", 1)[0].strip()
            if "53" in gcodes:
                target += " - [#<_abs_z> - #<_z>]"
        if target is not None:
            extent = min(_nose_min_z_uncompensated(0.0, radius, orientation), -half_width)
            number = int(settings.get("_jaw_guard_count", 0)) + 1
            settings["_jaw_guard_count"] = number
            name = f"o<les_jaw_{number}>"
            allowed = limit[0] + limit[1]
            result.extend((f"{name} if [[{target}] + [{extent:.9f}] LT [{allowed:.9f} - 0.0000001]]",
                           f"(abort, {gcode_comment('gcode.comment.jaw_runtime_abort', settings.get('lang'))})",
                           f"{name} endif"))
        result.append(line)
    return result
