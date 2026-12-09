from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .contour_features import _tessellate_arc, normalize_relief_mode, primitive_to_points
from .numeric import finite_float, validate_finite_data
from .contour_logic import build_contour_variants
from .gcode_groove import generate_groove_gcode
from .model import OpType, Operation
from .radius_comp_check import (
    BASIS_GEOMETRY, BASIS_ROUNDING, KIND_ARC_TOO_SMALL, KIND_ENTRY, KIND_ENTRY_GOUGE, KIND_EXIT, KIND_EXIT_GOUGE, KIND_REVERSAL, KIND_SIDE,
    GEOMETRY_MARGIN_MM, RESERVE_REMAINING_MM, CompUnverifiable, _centre_offset, check_emitted_compensation, compensated_end_centre,
    reachable_concave_fillets, entry_overcut_mm,
    exit_overcut_limit_mm, exit_overcut_mm)
from .tool_geometry_gate import REASON_CONFLICT, gate_unverified
from .tool_geometry import _normalized_wedge, edge_into_generated_surface, insert_wedge, motion_clear_of_wedge, wedge_clearance_violation, z_monotonic_front_to_back
from .gcode_safety import _motion_state, activate_pending_css, append_tool_and_spindle, emit_approach, external_rear_reach, tool_rear_reach, get_safe_position, internal_entry, nose_compensation_command, validate_chuck_segment, suspend_css
from .gcode_utils import (
    LocalizedValueError,
    Point,
    emit_coolant,
    float_or_none,
    gcode_comment,
    get_tool_number,
    is_internal_side,
    is_monotonic_x,
    is_monotonic_z,
    require,
    require_positive,
    require_tool,
    resolve_enum_index,
    resolve_internal_safe_x,
    resolve_retract_plane,
    validate_internal_material_clearance,
    validate_internal_x_limit,
)

PARTING_MODE_INDEX = {"rough": 0, "finish": 1, "rough_finish": 2}


def _cycle_extrema_points(primitives):
    """Include analytic arc extrema; endpoint-only checks miss reversals.

    G18 G3 runs clockwise in the (radius X, Z) coordinate plane.
    """
    points = []
    for primitive in primitives or []:
        p1, p2 = primitive["p1"], primitive["p2"]
        points.append(tuple(p1))
        if primitive.get("type") == "arc":
            cx, cz = primitive["c"]
            start = math.atan2(p1[1] - cz, (p1[0] - cx) / 2)
            end = math.atan2(p2[1] - cz, (p2[0] - cx) / 2)
            direction = -1 if primitive.get("ccw") else 1
            sweep = ((end - start) * direction) % math.tau
            if sweep < 1e-12:
                sweep = math.tau
            radius = math.hypot((p1[0] - cx) / 2, p1[1] - cz)
            extrema = []
            for angle in (0, math.pi / 2, math.pi, 3 * math.pi / 2):
                distance = ((angle - start) * direction) % math.tau
                if 1e-10 < distance < sweep - 1e-10:
                    extrema.append((distance, (cx + 2 * radius * math.cos(angle),
                                               cz + radius * math.sin(angle))))
            points.extend(point for _, point in sorted(extrema))
        points.append(tuple(p2))
    return points


@dataclass(frozen=True)
class RetractCfg:
    x_value: Optional[float]
    z_value: Optional[float]
    x_absolute: bool
    z_absolute: bool


@dataclass
class Segment:
    x0: float
    z0: float
    x1: float
    z1: float


LEADOUT_LENGTH_DEFAULT = 2.0


def _normalize_output_preference(value: object | None) -> str:
    text = str(value or "").strip().lower()
    if text in ("cycle", "prefer_cycle", "standardzyklus", "1"):
        return "prefer_cycle"
    if text in ("explicit", "prefer_explicit", "ausgeschrieben", "2"):
        return "prefer_explicit"
    return "auto"


def _resolve_roughing_stock_x(
    settings: Dict[str, object],
    rough_path: List[Point],
    *,
    external: bool,
) -> float:
    contour_max_x = max(point[0] for point in rough_path)
    contour_min_x = min(point[0] for point in rough_path)
    stock_key = "xa" if external else "xi"
    fallback = contour_max_x
    try:
        stock_x = float(settings.get(stock_key))
    except Exception:
        return fallback
    if external:
        return max(stock_x, contour_max_x)
    if stock_x <= 0.0:
        # Kein (plausibles) XI im Programmkopf gesetzt - z. B. Rohteil startet
        # als Vollzylinder und die Bohrung entsteht erst durch einen
        # vorangehenden Bohren-Step. Ohne echten Freiraum wuerde G71 hier
        # praktisch nur die Fertigkontur selbst nachfahren (kein Schnitt),
        # weil kein Materialabstand zum Abtragen bekannt ist. Der zuletzt
        # gebohrte Durchmesser (siehe gcode_program.py) ist die naechst-
        # bessere reale Materialgrenze, wenn er kleiner als die Zielkontur ist.
        # Integrationsaudit 2026-10-05: mit bekanntem Innen-Materialstand
        # (Bohrungen mit Spitze, Stufenbohrungen, vorherige Innen-Schnitte)
        # gilt dieser ueber den Z-Bereich der Kontur - nicht nur die letzte
        # Bohrung bzw. der kleinste Kontur-Ø. Nach Ø10 tief und Ø20 flach
        # begann das Schruppen bisher erst bei Ø14 (kleinster Kontur-Ø) und
        # liess Ø10..14 stehen; im Spitzenkegel galt der volle Bohrer-Ø.
        if any(len(key) > 1 and not key[1] for key in (settings.get("_roughed_material") or {})):
            zs = [point[1] for point in rough_path]
            return min(contour_min_x, proven_internal_rough_start_x(settings, (min(zs), max(zs)), 0.0))
        drilled = float_or_none(settings.get("_last_drill_diameter"))
        if drilled is not None and 0.0 < drilled < contour_min_x - 1e-9:
            return drilled
        return contour_min_x
    # A positive XI is the existing bore, including XI below every target
    # diameter. Replacing it by the target removes the entire stock to cut.
    return stock_x


def _finish_entry_point(
    finish_points: List[Point],
    safe_z: float,
    *,
    lead_length: float = LEADOUT_LENGTH_DEFAULT,
) -> Point:
    start_x, start_z = finish_points[0]
    if safe_z > start_z + 1e-9:
        return (start_x, safe_z)
    return (start_x, start_z + max(lead_length, 0.5))


def _emit_finish_primitives(
    lines: List[str],
    primitives: List[Dict[str, object]],
    *,
    feed: float,
    initial_pos: Optional[Point] = None,
    as_emitted: bool = False,
) -> None:
    """`as_emitted` (nur unter aktiver Radiuskorrektur am Innenfreistich): Position und Bogenmittelpunkt werden
    mit den AUSGEGEBENEN, auf 0,001 gerundeten Koordinaten gefuehrt - ein Schritt, der nach der Rundung auf
    denselben Punkt faellt, wird nicht ausgegeben, und I/K gehen vom ausgegebenen Startpunkt aus (so, wie der
    Interpreter den Bogen sieht). Ohne das Flag bleibt die Ausgabe byteidentisch wie bisher."""
    cur_x: Optional[float] = initial_pos[0] if initial_pos is not None else None
    cur_z: Optional[float] = initial_pos[1] if initial_pos is not None else None

    def _nc(value: float) -> float:
        return float(f"{value:.3f}") if as_emitted else value

    def _ensure_linear_at(x: float, z: float) -> None:
        nonlocal cur_x, cur_z
        if as_emitted and cur_x is not None and cur_z is not None:
            if _nc(cur_x) == _nc(x) and _nc(cur_z) == _nc(z):
                cur_x, cur_z = x, z
                return
        if cur_x is None or cur_z is None or abs(cur_x - x) > 1e-9 or abs(cur_z - z) > 1e-9:
            lines.append(f"G1 X{x:.3f} Z{z:.3f} F{feed:.3f}")
            cur_x, cur_z = x, z

    for pr in primitives or []:
        typ = pr.get("type")
        if typ == "line":
            p1 = pr.get("p1")
            p2 = pr.get("p2")
            if p1 is None or p2 is None:
                continue
            x1, z1 = float(p1[0]), float(p1[1])
            x2, z2 = float(p2[0]), float(p2[1])
            _ensure_linear_at(x1, z1)
            _ensure_linear_at(x2, z2)
        elif typ == "arc":
            p1 = pr.get("p1")
            p2 = pr.get("p2")
            c = pr.get("c") or pr.get("center")
            if p1 is None or p2 is None or c is None:
                continue
            x1, z1 = float(p1[0]), float(p1[1])
            x2, z2 = float(p2[0]), float(p2[1])
            cx, cz = float(c[0]), float(c[1])
            _ensure_linear_at(x1, z1)
            # I ist in LinuxCNC/Fanuc-Lathe-Dialekten IMMER ein Radiuswert,
            # auch im Durchmessermodus (G7), in dem X/Z-Koordinaten selbst
            # Durchmesser sind. Die Kontur-Primitive speichern ihr Zentrum
            # aber konsistent im Durchmessermass (wie alle anderen X-Werte
            # auch) - die X-Differenz zum Zentrum muss daher fuer I halbiert
            # werden, K (Z, nicht durchmesserskaliert) bleibt unveraendert.
            # Ohne diese Umrechnung lehnt LinuxCNC den Bogen mit "Radius to
            # end of arc differs from radius to start" ab (real bestaetigt).
            i = (cx - _nc(cur_x if cur_x is not None else x1)) / 2.0
            k = cz - _nc(cur_z if cur_z is not None else z1)
            g = "G3" if pr.get("ccw") else "G2"
            lines.append(f"{g} X{x2:.3f} Z{z2:.3f} I{i:.3f} K{k:.3f} F{feed:.3f}")
            cur_x, cur_z = x2, z2


def _reject_nose_outside_cutting_side(settings: Optional[Dict[str, object]], tool_num: int,
                                      external: bool) -> None:
    """Unkorrigierte Abspan-Bewegungen (Schruppen, Vorraeumen, separater
    Freistich) setzen den Steuerpunkt auf das Ziel. Das ist nur sicher, wenn
    der Schneidenkreis ganz auf der vom Material abgewandten Seite (aussen
    +X, innen -X) und auf der +Z-Seite des Steuerpunkts liegt - sonst reicht
    er um bis zu 2r ueber den programmierten Punkt hinaus ins Teil bzw. in
    stehendes Material, auch bei Eilgang-Rueckzuegen (Sicherheitspruefung
    2026-10-04). Lage und Radius aus der Werkzeugtabelle (Mittelpunkt wie
    LinuxCNC `latheorigin`); unbekannte Lage oder Radius 0: wie bisher."""
    from .jaw_limit import nose_center_offset, tool_nose
    radius, orientation = tool_nose(settings or {}, tool_num)
    if radius <= 1e-9 or orientation not in range(1, 9):
        return
    offset_r, offset_z = nose_center_offset(radius, orientation)
    over_x = radius - offset_r if external else radius + offset_r   # Richtung Material
    over_z = radius - offset_z                                       # Richtung -Z (Vorschub)
    if max(over_x, over_z) > 1e-9:
        # 19J: Werkzeugwahl des Bedieners - bestaetigungspflichtige Warnung (z. B. Aussen-Schneidenlage innen)
        gate_unverified(settings, "message.abspanen.nose_outside_cutting_side", tool=tool_num,
                        skipped=("nose_cutting_side",), reason=REASON_CONFLICT, orientation=orientation,
                        radius=radius, over_x=over_x, over_z=over_z, needed=2 if external else 3)


def _emit_relief_pass(
    lines: List[str],
    feature_points: List[Point],
    feed: float,
    safe_z: float,
    settings: Dict[str, object],
    tool_num: int,
    spindle: float,
    op_params: Dict[str, object],
) -> None:
    if len(feature_points) < 2:
        return
    relief_tool = get_tool_number({"tool": op_params.get("undercut_tool", tool_num) or tool_num})
    _reject_nose_outside_cutting_side(settings, relief_tool, not is_internal_side(op_params.get("side", 0)))
    relief_spindle = float(op_params.get("undercut_spindle", spindle) or spindle)
    relief_feed = float(op_params.get("undercut_feed", feed) or feed)
    if bool(op_params.get("optional_stop_before_undercut", settings.get("optional_stop_before_undercut", False))):
        lines.append("M1")
    append_tool_and_spindle(
        lines, relief_tool, relief_spindle, settings,
        spindle_mode=op_params.get("spindle_mode"), spindle_max_rpm=op_params.get("spindle_max_rpm"),
        cutting_speed=op_params.get("cutting_speed"),
        css_start_diameter=abs(feature_points[0][0]),
    )
    emit_coolant(lines, op_params.get("coolant_mode", op_params.get("coolant", False)))
    lines.append(f"({gcode_comment('gcode.comment.relief_separate', settings.get('lang'))})")
    emit_approach(lines, feature_points[0][0], safe_z, settings)
    activate_pending_css(lines, settings)
    for idx, (x, z) in enumerate(feature_points):
        code = "G1"
        if idx == 0:
            lines.append(f"{code} X{x:.3f} Z{z:.3f} F{relief_feed:.3f}")
        else:
            lines.append(f"{code} X{x:.3f} Z{z:.3f} F{relief_feed:.3f}")
    suspend_css(lines, settings)
    lines.append(f"G0 Z{safe_z:.3f}")


def segments_from_polyline(path: List[Point]) -> List[Segment]:
    segs: List[Segment] = []
    for (x0, z0), (x1, z1) in zip(path, path[1:]):
        if abs(x1 - x0) < 1e-12 and abs(z1 - z0) < 1e-12:
            continue
        segs.append(Segment(x0, z0, x1, z1))
    return segs


def intersect_segment_with_x_band(seg: Segment, x_lo: float, x_hi: float) -> Optional[Tuple[float, float]]:
    x0, z0, x1, z1 = seg.x0, seg.z0, seg.x1, seg.z1
    dx = x1 - x0
    if abs(dx) < 1e-12:
        if x_lo - 1e-12 <= x0 <= x_hi + 1e-12:
            return (min(z0, z1), max(z0, z1))
        return None
    t_lo = (x_lo - x0) / dx
    t_hi = (x_hi - x0) / dx
    t_enter = min(t_lo, t_hi)
    t_exit = max(t_lo, t_hi)
    a = max(0.0, t_enter)
    b = min(1.0, t_exit)
    if b <= a:
        return None

    def z_at(t: float) -> float:
        return z0 + (z1 - z0) * t

    za, zb = z_at(a), z_at(b)
    return (min(za, zb), max(za, zb))


def merge_intervals(intervals: List[Tuple[float, float]], gap: float = 1e-6) -> List[Tuple[float, float]]:
    if not intervals:
        return []
    intervals = sorted(intervals, key=lambda it: it[0])
    merged: List[Tuple[float, float]] = []
    cur_a, cur_b = intervals[0]
    for a, b in intervals[1:]:
        if a <= cur_b + gap:
            cur_b = max(cur_b, b)
        else:
            merged.append((cur_a, cur_b))
            cur_a, cur_b = a, b
    merged.append((cur_a, cur_b))
    return merged


def even_pass_levels(start: float, target: float, max_step: float) -> List[float]:
    """Zustellebenen von `start` nach `target` in gleich grossen Schritten:
    so wenige Schnitte wie mit `max_step` noetig, jeder hoechstens `max_step`
    (10 mm mit hoechstens 3 mm: 4 x 2,5 statt 3/3/3/1). Beide Werte in
    derselben Einheit - Laengsschruppen im Durchmesser, Planschruppen axial.
    Ergebnis ohne `start`, letzter Wert exakt `target`."""
    total = abs(target - start)
    if max_step <= 0 or total <= 1e-9:
        return []
    count = max(1, int(math.ceil(total / max_step - 1e-9)))
    sign = 1.0 if target > start else -1.0
    while True:
        # Ebenen wie im G-Code auf 0,001 mm gerundet; ergibt die Rundung
        # einen Schnitt ueber max_step, einen Schnitt mehr.
        step = total / count
        levels = [round(start + sign * step * i, 3) for i in range(1, count)] + [target]
        bounds = [start] + levels
        if all(abs(b - a) <= max_step + 1e-9 for a, b in zip(bounds, bounds[1:])):
            return levels
        count += 1


# Eine Kante bekommt keine eigene Ebene, wenn sie naeher als dieser Anteil
# der Zustellung an einer anderen Grenze liegt (sonst ein unnoetig duenner
# Schnitt; der kleine Rest bleibt dem Schlichten).
ALIGN_MIN_GAP_FRACTION = 0.2


def aligned_pass_levels(start: float, target: float, max_step: float, keys: List[float]) -> List[float]:
    """Wie `even_pass_levels()`, zusaetzlich mit Ebenen genau auf `keys`
    (Durchmesser zylindrischer Abschnitte bzw. Z von Planflaechen): der
    Bereich wird an diesen Kanten in Teilbereiche zerlegt, jeder fuer sich
    gleichmaessig geteilt. Kein Schnitt groesser als `max_step`."""
    if max_step <= 0 or abs(target - start) <= 1e-9:
        return []
    sign = 1.0 if target > start else -1.0
    min_gap = ALIGN_MIN_GAP_FRACTION * max_step
    inner = sorted({round(k, 3) for k in keys if sign * (k - start) > 1e-9 and sign * (target - k) > 1e-9},
                   key=lambda k: sign * k)
    bounds = [start]
    for key in inner:
        if sign * (key - bounds[-1]) >= min_gap - 1e-9 and sign * (target - key) >= min_gap - 1e-9:
            bounds.append(key)
    bounds.append(target)
    levels: List[float] = []
    for a, b in zip(bounds, bounds[1:]):
        levels.extend(even_pass_levels(a, b, max_step))
    return levels


def compute_pass_x_levels(x_start: float, x_target: float, step: float, external: bool,
                          keys: Optional[List[float]] = None) -> List[Tuple[float, float]]:
    """Baender (x_hi, x_lo) im Durchmesser; `step` = Durchmesser-Zustellung.
    Gleichmaessig aufgeteilt (2026-09-30), an `keys` (Zylinderdurchmesser)
    ausgerichtet; kein Band groesser als `step`."""
    if step <= 0:
        return []
    if (external and x_start <= x_target + 1e-9) or (not external and x_start >= x_target - 1e-9):
        return []
    passes: List[Tuple[float, float]] = []
    prev = x_start
    for level in aligned_pass_levels(x_start, x_target, step, list(keys or [])):
        passes.append((prev, level) if external else (level, prev))
        prev = level
    return passes


def _cylinder_diameters(path: List[Point]) -> List[float]:
    """Durchmesser der zylindrischen Abschnitte (Laengsschruppen: Ebenen dort)."""
    return [float(x0) for (x0, z0), (x1, z1) in zip(path, path[1:])
            if abs(float(x1) - float(x0)) <= 1e-6 and abs(float(z1) - float(z0)) > 1e-6]


def _face_positions(path: List[Point]) -> List[float]:
    """Z der Planflaechen/Schultern (Planschruppen: Bandgrenzen dort)."""
    return [float(z0) for (x0, z0), (x1, z1) in zip(path, path[1:])
            if abs(float(z1) - float(z0)) <= 1e-6 and abs(float(x1) - float(x0)) > 1e-6]


def resolve_retract_targets(cfg: RetractCfg, *, external: bool, current_x: float, current_z: float, safe_z: float) -> Tuple[Optional[float], Optional[float]]:
    rx = cfg.x_value
    if rx is not None and not cfg.x_absolute:
        rx = current_x + (rx if external else -rx)
    rz = cfg.z_value
    if rz is not None and not cfg.z_absolute:
        rz = current_z + rz
    return rx, rz


def get_retract_cfg(settings: Dict[str, object], side_idx: int) -> RetractCfg:
    """Rueckzugsebenen des Programmkopfs fuer Abspanen (2026-10-05): XRA/ZRA
    bzw. XRI/ZRI sind geometrische Ebenen - aufgeloest ueber
    `resolve_retract_plane` (absolut der Wert, inkrementell XA/XI/ZA + Wert),
    hier stets als absolute Koordinate. Damit liegen Anfahrt, Schnitt-
    anfahrt und Rueckzuege auf derselben Ebene, unabhaengig davon, wo der
    vorige Schnitt endete. (`RetractCfg` mit absolute=False - Rueckzug als
    Delta zur aktuellen Position - bleibt als Hilfsfunktions-Vertrag
    erhalten, wird aus dem Kopf aber nicht mehr erzeugt.) Fehlt der Bezug
    (unvollstaendige Einstellungen), gilt er als 0."""
    keys = ("xra", "zra") if side_idx == 0 else ("xri", "zri")
    x = resolve_retract_plane(settings, keys[0], missing_reference=0.0)
    z = resolve_retract_plane(settings, keys[1], missing_reference=0.0)
    return RetractCfg(x, z, True, True)


_SUB_G1 = re.compile(r"^G1 X(-?\d+\.\d{3}) Z(-?\d+\.\d{3})$")
_SUB_MOVE_END = re.compile(r"^G[123] X(-?\d+\.\d{3}) Z(-?\d+\.\d{3})\b")


def _merge_collinear_sub_lines(lines: List[str]) -> List[str]:
    """19I-6: Zwei unmittelbar aufeinanderfolgende G1 eines Konturunterprogramms, die auf den AUSGEGEBENEN Koordinaten
    (3 Nachkommastellen, exakt in Tausendsteln gerechnet) auf einer Geraden in gleicher Richtung liegen, zu einer
    Strecke zusammenfassen. LinuxCNC G7X (interp_g7x.cc, straight_segment::intersect_end) schneidet benachbarte
    Strecken nach dem Aufmassversatz und bricht bei exakt paralleler Lage mit "Cannot intersect parallel lines" ab.
    Die Kontur bleibt dieselbe Punktmenge: nur ein Zwischenpunkt auf der Geraden entfaellt. Nicht zusammengefasst
    werden Umkehrpunkte (entgegengesetzte Richtung), Ecken, Boegen und die erste Bewegung (ihr Startpunkt ist der
    Zyklusstart, der hier nicht bekannt ist)."""
    out: List[str] = []
    for line in lines:
        m = _SUB_G1.match(line)
        if m and len(out) >= 2:
            prev, before = _SUB_G1.match(out[-1]), _SUB_MOVE_END.match(out[-2])
            if prev and before:
                a = [round(float(v) * 1000) for v in before.groups()]
                b = [round(float(v) * 1000) for v in prev.groups()]
                c = [round(float(v) * 1000) for v in m.groups()]
                d1 = (b[0] - a[0], b[1] - a[1])
                d2 = (c[0] - b[0], c[1] - b[1])
                if (d1 != (0, 0) and d2 != (0, 0) and d1[0] * d2[1] - d1[1] * d2[0] == 0
                        and d1[0] * d2[0] + d1[1] * d2[1] > 0):
                    out[-1] = line
                    continue
        out.append(line)
    return out


def contour_sub_from_points(points: List[Point], sub_num: int) -> List[str]:
    lines: List[str] = [f"o{sub_num} sub"]
    prev: Optional[Point] = None
    for x, z in points or []:
        if prev is None or (abs(prev[0] - x) > 1e-9 or abs(prev[1] - z) > 1e-9):
            lines.append(f"G1 X{x:.3f} Z{z:.3f}")
            prev = (x, z)
    lines.append(f"o{sub_num} endsub")
    return _merge_collinear_sub_lines(lines)


def contour_sub_from_primitives(primitives: List[Dict[str, object]], sub_num: int) -> List[str]:
    lines: List[str] = [f"o{sub_num} sub"]
    cur_x: Optional[float] = None
    cur_z: Optional[float] = None

    def _ensure_at(x: float, z: float) -> None:
        nonlocal cur_x, cur_z
        if cur_x is None or cur_z is None or abs(cur_x - x) > 1e-9 or abs(cur_z - z) > 1e-9:
            lines.append(f"G1 X{x:.3f} Z{z:.3f}")
            cur_x, cur_z = x, z

    for pr in primitives or []:
        typ = pr.get("type")
        if typ == "line":
            p1 = pr.get("p1")
            p2 = pr.get("p2")
            if p1 is None or p2 is None:
                continue
            x1, z1 = float(p1[0]), float(p1[1])
            x2, z2 = float(p2[0]), float(p2[1])
            _ensure_at(x1, z1)
            _ensure_at(x2, z2)
        elif typ == "arc":
            p1 = pr.get("p1")
            p2 = pr.get("p2")
            c = pr.get("c") or pr.get("center")
            if p1 is None or p2 is None or c is None:
                continue
            x1, z1 = float(p1[0]), float(p1[1])
            x2, z2 = float(p2[0]), float(p2[1])
            cx, cz = float(c[0]), float(c[1])
            _ensure_at(x1, z1)
            # Siehe Kommentar in _emit_finish_primitives(): I ist immer ein
            # Radiuswert, auch im Durchmessermodus - die X-Differenz zum
            # (im Durchmessermass gespeicherten) Zentrum muss halbiert werden.
            i = (cx - (cur_x if cur_x is not None else x1)) / 2.0
            k = cz - (cur_z if cur_z is not None else z1)
            g = "G3" if pr.get("ccw") else "G2"
            lines.append(f"{g} X{x2:.3f} Z{z2:.3f} I{i:.3f} K{k:.3f}")
            cur_x, cur_z = x2, z2

    lines.append(f"o{sub_num} endsub")
    return _merge_collinear_sub_lines(lines)


def _emit_segment_with_pauses(lines: List[str], start: Point, end: Point, feed: float, pause_enabled: bool, pause_distance: float, pause_duration: float):
    # Spanbruch/Vorschub-Unterbrechung: SICHERHEITSFUND 2026-09-13 - die
    # vorherige Ausgabe rief "o<step_line_pause> call [...]" auf, dessen
    # Subroutine-Definition (`step_line_pause_sub_definition()`, inzwischen
    # entfernt) NUR ein `G4 P[#7]` (Verweilzeit) enthielt - KEINE Bewegung.
    # Die gesamte Strecke von `start` nach `end` wurde dadurch NIE
    # tatsaechlich geschnitten, obwohl das Programm anschliessend so
    # weiterlief, als sei das Material entfernt worden (realer Fund per
    # rs274-Bewegungsspur bestaetigt: STRAIGHT_FEED nur fuer die kurze
    # Einfahrt, dann DWELL, dann direkter Eilgang-Rueckzug). Alle
    # bestehenden Tests pruefen nur die TEXTLICHEN Call-Parameter, nie die
    # tatsaechliche Bewegung - das hat den Fehler seit Einfuehrung der
    # Funktion (Commit e82d47c) unentdeckt gelassen. Jetzt: echte,
    # explizite G1/G4-Folge statt einer Laufzeit-Subroutine, damit die
    # gefahrene Strecke direkt aus dem G-Code ablesbar und von Hand
    # nachvollziehbar bleibt (siehe LES-022 "robuste explizite Ausgabe").
    x0, z0 = start
    x1, z1 = end
    single_axis_segment = abs(x1 - x0) < 1e-9 or abs(z1 - z0) < 1e-9
    long_enough = max(abs(x1 - x0), abs(z1 - z0)) > pause_distance
    if pause_enabled and pause_distance > 0 and single_axis_segment and long_enough:
        length = max(abs(x1 - x0), abs(z1 - z0))
        steps = max(1, math.ceil(length / pause_distance - 1e-9))
        for i in range(1, steps + 1):
            t = i / steps
            xi = x0 + (x1 - x0) * t
            zi = z0 + (z1 - z0) * t
            lines.append(f"G1 X{xi:.3f} Z{zi:.3f} F{feed:.3f}")
            if i < steps:
                lines.append(f"G4 P{pause_duration:.3f}")
        return
    lines.append(f"G1 X{x1:.3f} Z{z1:.3f} F{feed:.3f}")


def _undercut_entry_chain(path: List[Point], z_front_end: float, x_cut: float, x_prev: float,
                          external: bool) -> List[Point]:
    """Hinterschnitt-Schruppen: Weg vom oberen Ende der absteigenden Flanke
    (auf Hoehe der vorigen Zustellung oder am oertlichen Hochpunkt davor) die
    Kontur entlang bis zum Beginn des eingeschlossenen Bereichs bei x_cut.
    Ergebnis vorn -> hinten."""
    sign = 1.0 if external else -1.0
    ordered = [(float(x), float(z)) for x, z in _front_to_back(path)]
    tol = 1e-6
    start = None
    for i in range(len(ordered) - 1):
        (x0, z0), (x1, z1) = ordered[i], ordered[i + 1]
        if z1 - tol <= z_front_end <= z0 + tol and abs(z0 - z1) > tol:
            t = (z0 - z_front_end) / (z0 - z1)
            start = (i, (x0 + (x1 - x0) * t, z_front_end))
            break
    if start is None:
        return [(x_cut, z_front_end)]
    index, point = start
    chain = [(x_cut, point[1])]
    level = sign * x_cut
    for j in range(index, -1, -1):
        vx, vz = ordered[j]
        if abs(vz - chain[-1][1]) <= tol and abs(vx - chain[-1][0]) <= tol:
            continue
        if sign * vx < level - tol:
            break  # oertlicher Hochpunkt ueberschritten
        if sign * vx >= sign * x_prev - tol:
            px, pz = chain[-1]
            t = (sign * x_prev - sign * px) / (sign * vx - sign * px) if abs(vx - px) > tol else 1.0
            chain.append((x_prev, pz + (vz - pz) * t))
            break
        chain.append((vx, vz))
        level = sign * vx
    chain.reverse()
    return chain


def _locate_on_path(ordered: List[Tuple[float, float]], x: float, z: float, tol: float = 1e-4) -> Optional[int]:
    """Index i des ersten Segments (vorn -> hinten), auf dem (x, z) liegt."""
    for i in range(len(ordered) - 1):
        (x0, z0), (x1, z1) = ordered[i], ordered[i + 1]
        dx, dz = x1 - x0, z1 - z0
        length2 = dx * dx + dz * dz
        if length2 <= 0.0:
            continue
        t = ((x - x0) * dx + (z - z0) * dz) / length2
        if -1e-9 <= t <= 1.0 + 1e-9 and math.hypot(x0 + t * dx - x, z0 + t * dz - z) <= tol:
            return i
    return None


def _pull_chain_back(path: List[Point], z_at: float, x_from: float, x_to: float, external: bool) -> Optional[List[Point]]:
    """Nachziehen am Ende eines Laengszugs: vom Zugende (x_from, z_at) die
    Kontur nach hinten hinauf bis zur vorigen Ebene x_to. None, wenn die
    Kontur dazwischen wieder abfaellt oder endet (dann bleibt es beim
    bisherigen Rueckzug) oder wenn sie rein radial verlaeuft (keine Stufe)."""
    sign = 1.0 if external else -1.0
    ordered = [(float(x), float(z)) for x, z in _front_to_back(path)]
    index = _locate_on_path(ordered, x_from, z_at)
    if index is None:
        return None
    chain: List[Point] = []
    level = sign * x_from
    last = (x_from, z_at)
    for vx, vz in ordered[index + 1:]:
        if sign * vx < level - 1e-6:
            return None
        if sign * vx >= sign * x_to - 1e-6:
            px, pz = last
            t = (sign * x_to - sign * px) / (sign * vx - sign * px) if abs(vx - px) > 1e-9 else 1.0
            chain.append((x_to, pz + (vz - pz) * t))
            break
        chain.append((vx, vz))
        level, last = sign * vx, (vx, vz)
    else:
        return None
    if abs(chain[-1][1] - z_at) <= 1e-3:
        return None
    return chain


def _pull_chain_front(path: List[Point], z_at: float, x_from: float, z_to: float, external: bool) -> Optional[List[Point]]:
    """Nachziehen am Ende eines Planzugs: vom Zugende (x_from, z_at) die
    Kontur nach vorn bis zur Grenze des Bandes z_to, solange sie dorthin
    abfaellt (aussen kleiner, innen groesser). None ohne Stufe."""
    sign = 1.0 if external else -1.0
    ordered = [(float(x), float(z)) for x, z in _front_to_back(path)]
    index = _locate_on_path(ordered, x_from, z_at)
    if index is None:
        return None
    chain: List[Point] = []
    level = sign * x_from
    last = (x_from, z_at)
    for vx, vz in reversed(ordered[:index + 1]):
        if sign * vx > level + 1e-6:
            return None
        if vz >= z_to - 1e-6:
            px, pz = last
            t = (z_to - pz) / (vz - pz) if abs(vz - pz) > 1e-9 else 1.0
            chain.append((px + (vx - px) * t, z_to))
            break
        chain.append((vx, vz))
        level, last = sign * vx, (vx, vz)
    else:
        return None
    if sign * (x_from - chain[-1][0]) <= 1e-3:
        return None
    return chain


def _pull_allowed(start: Point, chain: Optional[List[Point]], external: bool,
                  wedge: Optional[Tuple[float, float]], unverified: bool = False) -> bool:
    """Nachziehen an der Kontur. Mit Keil nur, wenn die Bewegung frei vom Plattenkoerper ist. Ohne Keil
    (I/J unbekannt) nur nach ausdruecklicher Anwenderfreigabe (`unverified`, Step mit freigegebenem
    Klasse-B-Befund): der Weg selbst ist aus der Kontur berechnet, nur die Freiheit der Platte ist
    nicht pruefbar."""
    if not chain:
        return False
    if wedge is None:
        return bool(unverified)
    points = [start] + list(chain)
    return all(motion_clear_of_wedge(a, b, external, wedge) for a, b in zip(points, points[1:]))


def rough_turn_parallel_x(path: List[Point], external: bool, x_stock: float, x_target: float, step_x: float, safe_z: float, feed: float, allow_undercut: bool = False, pause_enabled: bool = False, pause_distance: float = 0.0, pause_duration: float = 0.5, retract_cfg: Optional[RetractCfg] = None, leadout_length: float = LEADOUT_LENGTH_DEFAULT, pause_state: Dict[str, object] | None = None, lang: str | None = None, undercut: bool = False, plunge_feed: Optional[float] = None, pull_wedge: Optional[Tuple[float, float]] = None, enclosed: bool = False, retract_stock_x: Optional[float] = None, axial_free=None, short=None, pull_unverified: bool = False) -> List[str]:
    # enclosed/retract_stock_x (Vorraeumen beim Schlichten, 2026-10-01): der
    # Bereich liegt ganz unter bereits geschruppter Kontur - jeder Schnitt
    # wird radial angefahren (nie axial von vorn), Rueckzug und Anfahrt in Z
    # ausserhalb des echten Rohteils (retract_stock_x) statt ueber x_stock,
    # der hier nur der Materialstand ueber dem Bereich ist.
    segs = segments_from_polyline(path)
    passes = compute_pass_x_levels(x_stock, x_target, step_x, external, keys=_cylinder_diameters(path))
    lines: List[str] = [f"({gcode_comment('gcode.comment.abspanen_rough_parallel_z', lang)})"]
    xs = [p[0] for p in path] if path else []
    min_x = min(xs) if xs else None
    max_x = max(xs) if xs else None
    cfg = retract_cfg or RetractCfg(None, None, True, True)
    start_rx, start_rz = resolve_retract_targets(cfg, external=external,
                                                 current_x=x_stock if retract_stock_x is None else retract_stock_x,
                                                 current_z=safe_z, safe_z=safe_z)
    already_safe = (
        start_rx is not None
        and start_rz is not None
        and _motion_state(pause_state).at(start_rx, start_rz)
    )
    if not already_safe:
        state = _motion_state(pause_state) if pause_state is not None else None
        # Innenwerkzeug mit Kante hinter der Spitze (2026-10-08): radial in der
        # freiesten bekannten Hoehe, dann axial (`internal_entry`).
        entered = (not external and pause_state is not None and start_rx is not None and start_rz is not None
                   and internal_entry(lines, pause_state, start_rx, start_rz, (state.x, state.z)))
        if not entered:
            if start_rz is not None:
                lines.append(f"G0 Z{start_rz:.3f}")
            if start_rx is not None:
                lines.append(f"G0 X{start_rx:.3f}")
    # LES-022 (vierte Etappe): reale Endposition durch die Baender
    # mitfuehren, statt sie dem Aufrufer unbekannt zu lassen. Startwert ist
    # (start_rx, start_rz) - dahin fuehrt entweder der obige Rueckzug
    # deterministisch hin, oder die Position war laut `already_safe`
    # bereits nachweislich dort. `resolve_retract_targets` ist eine reine
    # Funktion von cfg/x_stock/safe_z, liefert also in beiden Faellen
    # denselben Wert wie die tatsaechlich emittierte Bewegung.
    last_x, last_z = start_rx, start_rz
    parked = False                       # Aussen: nach kurzem Uebergang SC vor dem Material
    z_dir = -1 if (min([p[1] for p in path]) if path else 0) < 0 else 1
    path_front_z = max((p[1] for p in path), default=0.0)
    if undercut and start_rx is None:
        raise LocalizedValueError("message.abspanen.undercut_needs_retract")
    if undercut and (plunge_feed is None or float(f"{plunge_feed:.3f}") <= 0.0):
        raise LocalizedValueError("message.abspanen.plunge_feed_missing")
    x_outer = (max(xs) if xs else x_stock) if not external else None

    def _enter(pass_lines: List[str], x_cut: float, z_entry: float, feed_to_entry: bool = True) -> None:
        """Naechste Bahn anfahren (2026-10-08): geparkt SC vor dem Material
        radial zustellen, sonst ueber die Rueckzugsebene; dann - wenn
        nachweislich frei - im Eilgang bis SC vor die Materialstirn statt im
        Vorschub ab der Rueckzugsebene. `feed_to_entry`: Vorschub bis zum
        Bahnanfang hier (sonst durch den Aufrufer)."""
        nonlocal last_x, last_z, parked
        own = _feed_segments(lines + pass_lines) if short is not None else []
        if (parked and last_x is not None and last_z is not None
                and short.path_free((last_x, last_z), (x_cut, last_z), own)):
            pass_lines.append(f"G0 X{x_cut:.3f}")
            last_x = x_cut
        else:
            if last_z is None or abs(last_z - safe_z) > 1e-9:
                pass_lines.append(f"G0 Z{safe_z:.3f}")
            pass_lines.append(f"G0 X{x_cut:.3f}")
            last_x, last_z = x_cut, safe_z
            if short is not None and z_dir < 0:
                target = (short.approach_z(x_cut, last_z, z_entry, own) if external
                          else short.approach_z(x_cut, last_z, z_entry, own, x_outer))
                if target is not None:
                    pass_lines.append(f"G0 Z{target:.3f}")
                    last_z = target
        parked = False
        activate_pending_css(pass_lines, pause_state)
        if feed_to_entry and abs(z_entry - last_z) > 1e-9:
            pass_lines.append(f"G1 Z{z_entry:.3f} F{feed:.3f}")
            last_z = z_entry

    def _leave(pass_lines: List[str]) -> bool:
        """Kurzer Uebergang nach der Bahn: schraeg (sonst gerade) um SC
        abheben, im freien Kanal SC vor das Material. False: nicht
        nachweisbar frei - der Aufrufer faehrt den bisherigen Rueckzug."""
        nonlocal last_x, last_z, parked
        if short is None or z_dir >= 0 or last_x is None or last_z is None:
            return False
        own = _feed_segments(lines + pass_lines)
        transition = (short.park_after_longitudinal((last_x, last_z), own) if external
                      else short.park_after_longitudinal((last_x, last_z), own, x_outer))
        if transition is None:
            return False
        (lift_x, lift_z), (park_x, park_z) = transition
        pass_lines.append(f"G0 X{lift_x:.3f}" + (f" Z{lift_z:.3f}" if abs(lift_z - last_z) > 1e-9 else ""))
        pass_lines.append(f"G0 Z{park_z:.3f}")
        last_x, last_z = park_x, park_z
        parked = True
        return True

    for pass_i, (x_hi, x_lo) in enumerate(passes, 1):
        band_lo, band_hi = (x_lo, x_hi) if x_lo <= x_hi else (x_hi, x_lo)
        x_cut = x_lo if external else x_hi
        # Materialreichweite bei DIESER Zustelltiefe, nicht nur ein
        # hauchduennes Fenster direkt an x_cut: bei x_cut ist noch ueberall
        # dort Material zu entfernen, wo die ZIELKONTUR ueber x_cut
        # hinausgeht (extern: Kontur-X <= x_cut, intern: Kontur-X >= x_cut).
        # Ein schmales Fenster fand fuer die meisten Segmente keinen Treffer
        # ("no cut region") und wies eine lange, parallel zu X verlaufende
        # Wand (z. B. eine Bohrungswand) komplett EINEM einzelnen Pass zu,
        # statt sie ueber mehrere Zustellungen zu verteilen (realer
        # Bugreport: "keine wirkliche Abspanaufgabe generiert").
        if external:
            reach_lo = min_x if min_x is not None else x_cut
            reach_hi = x_cut
        else:
            reach_lo = x_cut
            reach_hi = max_x if max_x is not None else x_cut
        z_intervals_raw: List[Tuple[float, float]] = []
        for s in segs:
            hit = intersect_segment_with_x_band(s, reach_lo, reach_hi)
            if hit:
                z_intervals_raw.append(hit)
        # Ohne Merge lieferten sich beruehrende/ueberlappende Segmente (z. B. eine
        # senkrechte Bohrungswand, die exakt am selben X endet, an dem eine
        # angrenzende Fase/Radius-Uebergangskontur startet) mehrere, sich
        # ueberschneidende Z-Intervalle fuer dasselbe X-Band - das Werkzeug fuhr
        # denselben Tiefenbereich mehrfach an (real reproduziert: Innenkontur mit
        # Fase am Bohrungsgrund erzeugte doppelte/near-zero Schnittbewegungen).
        z_intervals = merge_intervals(z_intervals_raw)
        # Ein nicht-leeres z_intervals kann trotzdem KEINEN einzigen echten
        # Schnitt ergeben (jedes Intervall zu flach/entartet, oder durch die
        # allow_undercut-Grenze ausgeschlossen). In dem Fall darf keine
        # "X-band"-Kopfzeile stehen bleiben, die einen Schnitt suggeriert, wo
        # in Wirklichkeit keine Bewegung folgt - stattdessen dieselbe
        # "no cut region"-Meldung wie bei von vornherein leerem z_intervals.
        pass_lines: List[str] = []
        if not z_intervals and pull_wedge is not None and path:
            # Letzte Ebene genau auf dem Anfangsdurchmesser der Kontur: das
            # Band ist leer, die Stufe davor steht aber noch (siehe unten).
            front_x, front_z = _front_to_back(path)[0]
            if abs(float(front_x) - x_cut) <= 1e-6:
                z_intervals = [(float(front_z), float(front_z))]
        for (za, zb) in z_intervals:
            if abs(zb - za) < 1e-9 and enclosed:
                continue  # nur Beruehrung; der Zugang von vorn waere durchs Teil
            if abs(zb - za) < 1e-9:
                # Die Ebene beruehrt die Kontur nur an deren Anfang (z. B.
                # Kegel ab einer Stirnflaeche): kein Laengszug, aber die Stufe
                # bis zur vorigen Ebene steht noch. Mit passendem Keil von vorn
                # (frei) an diesen Punkt und die Kontur entlang nachziehen.
                x_prev_level = x_hi if external else x_lo
                pull = (_pull_chain_back(path, za, x_cut, x_prev_level, external)
                        if pull_wedge is not None and z_dir < 0 and za >= path_front_z - 1e-6 else None)
                if _pull_allowed((x_cut, za), pull, external, pull_wedge):
                    # 2026-10-08: wie jede andere Bahn - von der Parkposition
                    # radial zustellen bzw. im Eilgang bis SC vor das Material,
                    # danach der kurze Uebergang (sonst Vollrueckzug wie bisher).
                    _enter(pass_lines, x_cut, za)
                    for px, pz in pull:
                        pass_lines.append(f"G1 X{px:.3f} Z{pz:.3f} F{feed:.3f}")
                    last_x, last_z = pull[-1]
                    rx_eff, rz_eff = resolve_retract_targets(cfg, external=external, current_x=last_x, current_z=last_z, safe_z=safe_z)
                    suspend_css(pass_lines, pause_state, resume=True)
                    if _leave(pass_lines):
                        continue
                    if external:
                        cmd = ["G0"]
                        if rx_eff is not None:
                            cmd.append(f"X{rx_eff:.3f}")
                            last_x = rx_eff
                        if rz_eff is not None:
                            cmd.append(f"Z{rz_eff:.3f}")
                            last_z = rz_eff
                        if len(cmd) > 1:
                            pass_lines.append(" ".join(cmd))
                    elif rx_eff is not None:
                        pass_lines.append(f"G0 X{rx_eff:.3f}")
                        last_x = rx_eff
                continue
            if undercut and (enclosed or max(za, zb) < path_front_z - 1e-6):
                # Eingeschlossener Bereich hinter einem groesseren (aussen)
                # bzw. kleineren (innen) Durchmesser: nie axial von vorn durch
                # die Kontur davor. Ausserhalb des Rohteils (aussen) bzw. auf
                # XRI (innen) bis ueber den Flankenanfang, radial in die
                # bereits geschnittene vorige Ebene, die Flanke entlang
                # eintauchen, laengs schneiden, radial zurueck. Die Spalten
                # oberhalb dieser Punkte haben alle vorigen Ebenen bereits
                # geraeumt (die Kontur liegt dort unter jeder vorigen Ebene).
                x_prev = x_hi if external else x_lo
                chain = _undercut_entry_chain(path, max(za, zb), x_cut, x_prev, external)
                qx, qz = chain[0]
                parked = False                    # endet radial auf dem Startdurchmesser
                if last_x is None or abs(last_x - start_rx) > 1e-9:
                    pass_lines.append(f"G0 X{start_rx:.3f}")
                if last_z is None or abs(last_z - qz) > 1e-9:
                    pass_lines.append(f"G0 Z{qz:.3f}")
                pass_lines.append(f"G0 X{x_prev:.3f}")
                activate_pending_css(pass_lines, pause_state)
                # Eintauchen (radial ueber den oertlichen Hochpunkt und die
                # Flanke entlang) mit dem Eintauchvorschub; der Laengsschnitt
                # danach wieder mit dem Schruppvorschub, der Rueckzug im Eilgang.
                if abs(qx - x_prev) > 1e-6:
                    pass_lines.append(f"G1 X{qx:.3f} F{plunge_feed:.3f}")
                chain_sign = 1.0 if external else -1.0
                for (px, _pz), (cx, cz) in zip(chain, chain[1:]):
                    # Nur Bewegungen ins Material hinein (Flanke abwaerts) sind
                    # Eintauchen; ein waagerechtes Stueck davor ist Laengsschnitt.
                    descending = chain_sign * (cx - px) < -1e-9
                    pass_lines.append(f"G1 X{cx:.3f} Z{cz:.3f} F{(plunge_feed if descending else feed):.3f}")
                z_end = min(za, zb)
                _emit_segment_with_pauses(pass_lines, (x_cut, chain[-1][1]), (x_cut, z_end), feed, pause_enabled, pause_distance, pause_duration)
                pull = _pull_chain_back(path, z_end, x_cut, x_prev, external)
                if _pull_allowed((x_cut, z_end), pull, external, pull_wedge, pull_unverified):
                    for px, pz in pull:
                        pass_lines.append(f"G1 X{px:.3f} Z{pz:.3f} F{feed:.3f}")
                    z_end = pull[-1][1]
                suspend_css(pass_lines, pause_state, resume=True)
                pass_lines.append(f"G0 X{start_rx:.3f}")
                last_x, last_z = start_rx, z_end
                continue
            if not allow_undercut and min_x is not None and max_x is not None:
                if external and x_cut < min_x - 1e-6:
                    continue
                if (not external) and x_cut > max_x + 1e-6:
                    continue
            # Innenbearbeitung folgt derselben sicheren Achsreihenfolge wie
            # der Inventor/LinuxCNC-Post: auf XRI axial vorfahren und erst am
            # Ziel-Z radial in die Bohrung zustellen. Ein diagonaler X/Z-G0
            # von der tiefen Bohrungsposition zur naechsten Zustellung kann
            # sonst durch Material laufen.
            # LES-056 (2026-09-29, Materialmodell-Nachweis): aussen war das ein
            # einziger diagonaler Eilgang vom Rueckzugspunkt am Passende zur
            # naechsten, tieferen Ebene - er lief durch die Schicht, die dieser
            # Pass erst abtragen soll. Jetzt wie innen: erst Z, dann X.
            z_low = min(za, zb)
            z_high = max(za, zb)
            z_entry, z_exit = (z_high, z_low) if z_dir < 0 else (z_low, z_high)
            _enter(pass_lines, x_cut, z_entry, feed_to_entry=False)
            # Innen (2026-10-07): liegt der Zug-Ø in einer vorhandenen Oeffnung
            # (z. B. Bohrung oberhalb ihres Spitzenkegels), im Eilgang axial
            # bis 1 mm vor die Tiefe, ab der er nachweislich nicht mehr frei
            # ist, dann im Vorschub - statt den ganzen Weg im Vorschub durch die
            # Bohrung. `axial_free(x)`: tiefste freie Z-Lage fuer Ø x.
            if axial_free is not None and not external and z_dir < 0:
                free_z = axial_free(x_cut)
                if free_z is not None:
                    rapid_z = free_z + 1.0
                    if z_exit + 1e-6 < rapid_z < min(z_entry, last_z) - 1e-6:
                        pass_lines.append(f"G0 Z{rapid_z:.3f}")
                        z_entry = last_z = float(f"{rapid_z:.3f}")
            if abs(z_entry - last_z) > 1e-9:
                pass_lines.append(f"G1 Z{z_entry:.3f} F{feed:.3f}")
                last_z = z_entry
            _emit_segment_with_pauses(pass_lines, (x_cut, z_entry), (x_cut, z_exit), feed, pause_enabled, pause_distance, pause_duration)
            last_x, last_z = x_cut, z_exit
            # Nachziehen (2026-09-30): am Zugende die Kontur hinauf bis zur
            # vorigen Ebene, damit keine Stufe im Aufmass stehen bleibt - nur
            # mit bekanntem, passendem Schneidplatten-Keil.
            x_prev_level = x_hi if external else x_lo
            pull = _pull_chain_back(path, z_exit, x_cut, x_prev_level, external) if z_dir < 0 else None
            if _pull_allowed((x_cut, z_exit), pull, external, pull_wedge):
                for px, pz in pull:
                    pass_lines.append(f"G1 X{px:.3f} Z{pz:.3f} F{feed:.3f}")
                last_x, last_z = pull[-1]
            rx_eff, rz_eff = resolve_retract_targets(cfg, external=external, current_x=last_x, current_z=last_z, safe_z=safe_z)
            suspend_css(pass_lines, pause_state, resume=True)
            if _leave(pass_lines):
                continue
            if external:
                cmd = ["G0"]
                if rx_eff is not None:
                    cmd.append(f"X{rx_eff:.3f}")
                    last_x = rx_eff
                if rz_eff is not None:
                    cmd.append(f"Z{rz_eff:.3f}")
                    last_z = rz_eff
                if len(cmd) > 1:
                    pass_lines.append(" ".join(cmd))
            elif rx_eff is not None:
                # XRI ist die harte Freigrenze. Z wird zu Beginn des naechsten
                # Passes ausschliesslich auf dieser freien X-Position bewegt.
                # Liegt XRI nicht innerhalb des gerade geschnittenen Durchmessers
                # (Ebenen im Bohrerspitzenkegel unter XRI, 2026-10-07), waere der
                # Weg auf XRI nach aussen ins noch stehende Material - dann im
                # eigenen Schnittkanal nach innen: auf die vorige Ebene (frei
                # ueber die ganze Zuglaenge).
                retract_x = rx_eff
                if rx_eff > last_x - 1e-6:
                    retract_x = max(0.0, x_lo)
                pass_lines.append(f"G0 X{retract_x:.3f}")
                last_x = retract_x
        if not pass_lines:
            lines.append(f"(Pass {pass_i}: no cut region in band X[{band_lo:.3f},{band_hi:.3f}])")
            continue
        lines.append(f"(Pass {pass_i}: X-band [{band_lo:.3f},{band_hi:.3f}])")
        lines.extend(pass_lines)
    if parked and last_x is not None and last_z is not None:
        # Nach der letzten Bahn wie bisher auf XRA/ZRA bzw. XRI/ZRI (von der
        # Parkposition SC vor dem Material aus frei).
        rx_end, rz_end = resolve_retract_targets(cfg, external=external, current_x=last_x, current_z=last_z, safe_z=safe_z)
        cmd = ["G0"] + ([f"X{rx_end:.3f}"] if rx_end is not None else []) + ([f"Z{rz_end:.3f}"] if rz_end is not None else [])
        if len(cmd) > 1:
            lines.append(" ".join(cmd))
            last_x = rx_end if rx_end is not None else last_x
            last_z = rz_end if rz_end is not None else last_z
    if pause_state is not None:
        if last_x is not None and last_z is not None:
            _motion_state(pause_state).record(last_x, last_z)
        else:
            _motion_state(pause_state).clear()
    return lines


def _band_profile_x(segs, band_lo: float, band_hi: float) -> List[float]:
    """Konturdurchmesser, die innerhalb eines Z-Bandes am Fertigteil liegen:
    Anteile schraeger/axialer Segmente im Band und Plan-Segmente echt im
    Bandinneren. Plan-Segmente genau an einer Bandgrenze (Schulter dahinter
    bzw. bereits bearbeitete Stirnseite davor) begrenzen diese Schicht nicht."""
    eps = 1e-9
    values: List[float] = []
    for s in segs:
        z_a, z_b = s.z0, s.z1
        if abs(z_b - z_a) <= eps:
            if band_lo + eps < z_a < band_hi - eps:
                values.extend((s.x0, s.x1))
            continue
        lo = max(band_lo, min(z_a, z_b))
        hi = min(band_hi, max(z_a, z_b))
        if hi - lo <= eps:
            continue
        for z in (lo, hi):
            t = (z - z_a) / (z_b - z_a)
            values.append(s.x0 + t * (s.x1 - s.x0))
    return values


def _known_external_surface_max(settings: Optional[Dict[str, object]], z_range: Tuple[float, float],
                                stock_x: float) -> Optional[float]:
    """Aussen: groesster Materialdurchmesser im Z-Bereich nach dem bekannten
    Materialstand (obere Schranke, Spiegel zu `proven_internal_rough_start_x`):
    Rohteil stock_x, abzueglich der erfassten Strecken vorheriger Steps mit
    Z-Ausdehnung. Je Intervall zwischen ihren Z-Endpunkten ist die
    Oberflaeche das Minimum linearer Strecken - nach oben begrenzt durch den
    groesseren Endwert jeder Strecke. Ausserhalb des Rohteils (Z) None."""
    settings = settings or {}
    lo, hi = sorted(float(z) for z in z_range)
    za = float_or_none(settings.get("za"))
    zi = float_or_none(settings.get("zi"))
    if za is not None and zi is not None:
        part_lo, part_hi = sorted((za, zi))
        lo, hi = max(lo, part_lo), min(hi, part_hi)
    if hi - lo <= 1e-9:
        return None
    cuts = [c for c in _known_cuts(settings, True) if abs(c[1][1] - c[0][1]) > 1e-9]
    marks = sorted({lo, hi} | {float(z) for c in cuts for _, z in c if lo < float(z) < hi})
    spans = lambda c, a, b: min(c[0][1], c[1][1]) - 1e-9 <= a and b <= max(c[0][1], c[1][1]) + 1e-9
    result: Optional[float] = None
    for a, b in zip(marks, marks[1:]):
        if b - a <= 1e-9:
            continue
        upper = min([stock_x] + [max(_linear_at(c, a), _linear_at(c, b)) for c in cuts if spans(c, a, b)])
        result = upper if result is None else max(result, upper)
    return result


def face_material_cuts(settings: Optional[Dict[str, object]], start_x: float, start_z: float, end_x: float,
                       z_face: float) -> List[Tuple[Point, Point]]:
    """Materialstand nach dem Planen (2026-10-05): der Plan-Datensatz gilt
    als Diagonale (start_x, start_z) -> (end_x, z_face) - fuer
    `known_material_x` ein Abtrag bis auf diese Linie ueber den ganzen
    Z-Bereich. Das stimmt nur, wo das bekannte Material vorher nicht ueber
    start_x hinausreichte: der G72-Zyklus raeumt nur X <= start_x; beginnt
    der Planstep innerhalb des Rohteils bzw. einer noch stehenden Stufe,
    bleibt darueber ein Ring stehen (rs274). Geliefert werden die Teile der
    Diagonale ueber den Z-Intervallen (zwischen den Z-Endpunkten der
    bisherigen Strecken), in denen die obere Schranke des Materials
    (`_known_external_surface_max`) start_x nicht ueberschreitet."""
    settings = settings or {}
    stock = float_or_none(settings.get("xa"))
    diagonal = ((float(start_x), float(start_z)), (float(end_x), float(z_face)))
    if stock is None or abs(start_z - z_face) <= 1e-9:
        return [diagonal]
    lo, hi = sorted((float(start_z), float(z_face)))
    cuts = [c for c in _known_cuts(settings, True) if abs(c[1][1] - c[0][1]) > 1e-9]
    marks = sorted({lo, hi} | {float(z) for c in cuts for _, z in c if lo < float(z) < hi})
    pieces: List[Tuple[Point, Point]] = []
    for a, b in zip(marks, marks[1:]):
        if b - a <= 1e-9:
            continue
        upper = _known_external_surface_max(settings, (a, b), stock)
        if upper is not None and upper > start_x + 1e-6:
            continue
        piece = ((_linear_at(diagonal, b), b), (_linear_at(diagonal, a), a))
        if pieces and abs(pieces[-1][1][1] - b) <= 1e-9:
            pieces[-1] = (pieces[-1][0], piece[1])
        else:
            pieces.append(piece)
    return pieces


def _facing_radial_rapid(settings: Optional[Dict[str, object]], external: bool, stock_x: float):
    """Planschruppen, jedes Band (2026-10-05, Entscheidung Startabstand):
    radial im Eilgang durch nachweislich freien Raum bis zum Sicherheits-
    abstand SC vor dem bekannten Material des Bandes, dann Vorschub. SC ist
    wie bei Einstich/Abstich ein radialer Abstand - in X (Durchmesser)
    2 x SC. Aussen: groesster Materialdurchmesser im Band
    (`_known_external_surface_max`) + 2 x SC; innen: kleinster nachgewiesen
    geoeffneter Durchmesser im Band (`proven_internal_rough_start_x` mit XI
    als Basis) - 2 x SC. Nie ueber das Bandziel hinaus. SC fehlt/0, kein
    Nachweis oder Rueckzugsebene schon im Vorschubbereich: kein Eilgang."""
    settings = settings or {}
    sc = float_or_none(settings.get("sc")) or 0.0
    if sc <= 0.0:
        return None
    if external:
        def rapid_end(z_lo, z_hi, x_now, target):
            material = _known_external_surface_max(settings, (z_lo, z_hi), stock_x)
            if material is None:
                return None
            end = max(material + 2.0 * sc, target)
            return end if end < x_now - 1e-6 else None
        return rapid_end
    xi = max(float_or_none(settings.get("xi")) or 0.0, 0.0)

    def rapid_end(z_lo, z_hi, x_now, target):
        opening = proven_internal_rough_start_x(settings, (z_lo, z_hi), xi)
        end = min(opening - 2.0 * sc, target)
        return end if end > x_now + 1e-6 else None
    return rapid_end


def _proven_free_column(settings: Optional[Dict[str, object]], external: bool, stock_x: float):
    """Pruefung "bei Durchmesser x ist Z-Bereich [z_lo, z_hi] nachweislich
    frei" fuer Zustellungen im Eilgang (2026-10-05). Aussen: x liegt
    ausserhalb des Rohteils (ueber stock_x = groesserer von XA und
    Konturdurchmesser). Innen: x liegt unter dem Durchmesser, den Rohteil (XI)
    und erfasste Strecken vorheriger Steps dort ueberall geoeffnet haben
    (`proven_internal_rough_start_x` mit XI als Basis - ohne XI und ohne
    Datensaetze nie frei). Material des laufenden Steps zaehlt nicht."""
    if external:
        return lambda x, z_lo, z_hi: x > stock_x + 1e-6
    xi = max(float_or_none((settings or {}).get("xi")) or 0.0, 0.0)
    return lambda x, z_lo, z_hi: x < proven_internal_rough_start_x(settings, (z_lo, z_hi), xi) - 1e-6


def _stock_front_z(settings: Optional[Dict[str, object]], x_lo: float, x_hi: float) -> Optional[float]:
    """Materialstirn ueber dem Durchmesserbereich [x_lo, x_hi] vor einem Step:
    ZA, oder die Planebene eines Plan-Datensatzes (Aussenseite, "faced"),
    dessen X-Bereich den ganzen Bereich enthaelt (wie in
    `internal_motion_through_material`). None ohne ZA."""
    settings = settings or {}
    za = float_or_none(settings.get("za"))
    if za is None:
        return None
    planes = [min(a[1], b[1]) for key, records in (settings.get("_roughed_material") or {}).items()
              if len(key) > 1 and bool(key[1]) for record in records if record.get("faced")
              for a, b in record.get("cuts", [])
              if min(a[0], b[0]) - 1e-6 <= x_lo and x_hi <= max(a[0], b[0]) + 1e-6]
    return min([za] + planes)


def _facing_path_from_stock_front(settings: Optional[Dict[str, object]], rough_path: List[Point], external: bool,
                                  start_x: float) -> List[Point]:
    """Planschruppen (2026-10-05): die Baender beginnen an der tatsaechlichen
    Materialstirn, nicht an der Vorderkante der Schruppkontur. Steht vor ihr
    noch Planaufmass (ZA bzw. Planebene hoeher als die Kontur plus Z-Aufmass),
    wird der Schruppweg dort bis zur Materialstirn verlaengert - auf dem
    Oeffnungsdurchmesser der Kontur (innen der groesste, aussen der kleinste
    Ø ihrer vordersten Punkte; derselbe Zugangsbereich, den
    `internal_motion_through_material` fuer G1 als geplant kennt). Bisher
    blieb dort ein Ring stehen: das erste Band lief mit Schneide und Halter
    darunter, der schraege Eilgang-Rueckzug auf die Rueckzugsebene durch ihn."""
    if not rough_path:
        return rough_path
    front_z = max(z for _, z in rough_path)
    front_xs = [x for x, z in rough_path if abs(z - front_z) <= 1e-6]
    opening = min(front_xs) if external else max(front_xs)
    stock_front = _stock_front_z(settings, min(opening, start_x), max(opening, start_x))
    if stock_front is None or stock_front <= front_z + 1e-6:
        return rough_path
    ordered = list(rough_path) if rough_path[0][1] >= rough_path[-1][1] else list(reversed(rough_path))
    if abs(ordered[0][1] - front_z) > 1e-6 or abs(ordered[0][0] - opening) > 1e-6:
        ordered.insert(0, (opening, front_z))
    return [(opening, stock_front)] + ordered


class _ExternalShortTransitions:
    """Kurzer Uebergang zwischen zwei Aussen-Schruppbahnen (2026-10-07).

    Statt nach jeder Bahn auf die Rueckzugsebenen XRA/ZRA: um den
    Sicherheitsabstand SC vom eben geschnittenen Material freistellen, im
    nachweislich freien Raum auf eine Parkposition SC vor dem Material und
    von dort zur naechsten Bahn - wie der Abspanzyklus zwischen zwei
    Zustellungen ("um den Sicherheitsabstand abheben, im Eilgang auf den
    Startpunkt der naechsten Zustellung"). Jede Teilstrecke wird ganz
    abgetastet (nicht nur Start/Ende) gegen den Materialstand vor dem Step
    (`known_material_x`, Planebenen) und die eigenen Schnitte des Steps; mit
    bekanntem Schneidplatten-Keil (I/J) zusaetzlich beide Kanten bis zum
    Verlassen des Rohteils. Was nicht nachweisbar frei ist, faehrt wie
    bisher ueber XRA/ZRA."""

    _STEP = 0.1

    def __init__(self, settings: Dict[str, object], stock_x: float, sc: float,
                 wedge: Optional[Tuple[float, float]], x_floor: float):
        self.settings = settings
        self.stock_x = float(stock_x)
        self.sc = float(sc)
        self.wedge = wedge
        # Kantenrichtungen einmal je Werkzeug (dieselben Werte wie je Punkt).
        self._edges = [(math.sin(math.radians(angle)), math.cos(math.radians(angle))) for angle in (wedge or ())]
        self.x_floor = float(x_floor)
        za = float_or_none(settings.get("za"))
        self._za_raw = za
        self.za = za if za is not None else 0.0
        self._prior: Dict[float, float] = {}
        # Planebenen einmal je Step (Laufzeit 2026-10-07; dieselbe Bedingung wie
        # `_stock_front_z(settings, x, x)` - der Materialstand aendert sich
        # waehrend der Bahnen eines Steps nicht).
        self._planes = [(min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]))
                        for key, records in (settings.get("_roughed_material") or {}).items()
                        if len(key) > 1 and bool(key[1]) for record in records if record.get("faced")
                        for a, b in record.get("cuts", [])]

    def _prior_surface(self, z: float) -> float:
        key = round(z, 3)
        if key not in self._prior:
            value = known_material_x(self.settings, key, True, self.stock_x)
            self._prior[key] = self.stock_x if value is None else min(self.stock_x, value)
        return self._prior[key]

    _BUCKET = 0.5
    _TOL = 1e-3

    def _front(self, x: float) -> Optional[float]:
        if self._za_raw is None:
            return None
        return min([self._za_raw] + [plane for lo, hi, plane in self._planes if lo - 1e-6 <= x and x <= hi + 1e-6])

    def _index(self, own: List[Tuple[Point, Point]]) -> Dict[int, List[Tuple[float, float, float, float, float, float]]]:
        """Eigene Strecken mit Z-Ausdehnung nach Z-Faechern (Laufzeit
        2026-10-07): jede Strecke steht - mit vorberechneten Grenzen
        min(z) - tol, max(z) + tol und dx, dz - in allen Faechern, die dieses
        Intervall beruehrt. Eine Abfrage bei z sieht damit jede Strecke, die
        die Bedingung erfuellen kann, und rechnet x0 + dx * (z - z0) / dz in
        derselben Reihenfolge wie zuvor (bitgleiche Werte)."""
        index: Dict[int, List[Tuple[float, float, float, float, float, float]]] = {}
        tol = self._TOL
        # Abgeschlossene eigene Schnitte: Spanbruch-Stuecke zusammengefasst
        # (Mengenaussage, siehe `merge_material_cuts`).
        for (x0, z0), (x1, z1) in merge_material_cuts(list(own)):
            if abs(z1 - z0) <= 1e-9:
                continue
            entry = (min(z0, z1) - tol, max(z0, z1) + tol, x0, z0, x1 - x0, z1 - z0)
            for bucket in range(math.floor(entry[0] / self._BUCKET), math.floor(entry[1] / self._BUCKET) + 1):
                index.setdefault(bucket, []).append(entry)
        return index

    def _free(self, x: float, z: float, own: Dict[int, List[Tuple[float, float, float, float, float, float]]]) -> bool:
        """Frei, wenn x ueber der Materialoberflaeche bei z liegt (Rohteil vor
        dem Step und eigene Strecken: Minimum). Statt das Minimum zu bilden und
        dann zu vergleichen, endet die Pruefung beim ersten Wert, fuer den
        x >= Wert - tol gilt - dieselbe Entscheidung (das Minimum ist hoechstens
        kleiner, die Subtraktion monoton)."""
        tol = self._TOL
        if x >= self.stock_x - tol or z > self.za + tol:
            return True
        front = self._front(x)
        if front is not None and z > front + tol:
            return True
        if x >= self._prior_surface(z) - tol:
            return True
        for lo, hi, x0, z0, dx, dz in own.get(math.floor(z / self._BUCKET), ()):
            if lo <= z <= hi and x >= (x0 + dx * (z - z0) / dz) - tol:
                return True
        return False

    def _point_clear(self, x: float, z: float, own) -> bool:
        if not self._free(x, z, own):
            return False
        if self.wedge is None:
            return True
        for dr, dz in self._edges:
            t = self._STEP
            while t < 200.0:
                px, pz = x + 2.0 * t * dr, z + t * dz
                if px >= self.stock_x or pz > self.za or px < 0.0:
                    break
                if not self._free(px, pz, own):
                    return False
                t += self._STEP * 2.5
        return True

    def path_free(self, p0: Point, p1: Point, own: List[Tuple[Point, Point]]) -> bool:
        n = max(1, int(math.ceil(math.hypot((p1[0] - p0[0]) / 2.0, p1[1] - p0[1]) / self._STEP)))
        index = self._index(own)
        return all(self._point_clear(p0[0] + (p1[0] - p0[0]) * i / n, p0[1] + (p1[1] - p0[1]) * i / n, index)
                   for i in range(n + 1))

    def park_after_longitudinal(self, end: Point, own: List[Tuple[Point, Point]]) -> Optional[Tuple[Point, Point]]:
        """Laengs: schraeg von der Oberflaeche abheben (2026-10-08: Ø +2 x SC
        und Z +SC, wie das Abheben unter 45 Grad der Abspanzyklen), sonst
        radial um 2 x SC; axial bis SC vor die Materialstirn ueber dem ganzen
        noch zu bearbeitenden Ø-Bereich. Jede Teilstrecke samt Keil geprueft."""
        x_lift = float(f"{end[0] + 2.0 * self.sc:.3f}")
        front = _stock_front_z(self.settings, min(self.x_floor, x_lift), x_lift)
        if front is None:
            return None
        park = (x_lift, float(f"{max(front, end[1]) + self.sc:.3f}"))
        for lift in ((x_lift, float(f"{end[1] + self.sc:.3f}")), (x_lift, end[1])):
            if lift[1] > park[1]:
                continue
            if self.path_free(end, lift, own) and self.path_free(lift, park, own):
                return lift, park
        return None

    def approach_z(self, x: float, z_from: float, z_entry: float, own: List[Tuple[Point, Point]]) -> Optional[float]:
        """Erste Bahn (2026-10-08): im Eilgang bei Ø x bis SC vor die
        Materialstirn (nicht unter den Bahnanfang), wenn nachweislich frei."""
        front = _stock_front_z(self.settings, min(self.x_floor, x), max(x, self.x_floor))
        if front is None:
            return None
        target = float(f"{max(front, z_entry) + self.sc:.3f}")
        if target >= z_from - 1e-6 or not self.path_free((x, z_from), (x, target), own):
            return None
        return target

    def park_after_facing(self, end: Point, start_x: float, own: List[Tuple[Point, Point]],
                          z_back: float) -> Optional[Tuple[Point, Point]]:
        """Plan: axial um SC von der eben geplanten Flaeche abheben, radial
        auf 2 x SC (Durchmesser) ueber das groesste bekannte Material der noch
        zu planenden Baender (`_known_external_surface_max`) - nicht auf den
        Startdurchmesser, der auf der Rohteiloberflaeche liegen kann."""
        lift_z = float(f"{end[1] + self.sc:.3f}")
        surface = _known_external_surface_max(self.settings, (z_back, end[1]), self.stock_x)
        park_x = float(start_x) if surface is None else surface + 2.0 * self.sc
        park = (float(f"{max(park_x, end[0]):.3f}"), lift_z)
        # 2026-10-08: zuerst schraeg (Ø +2 x SC, Z +SC), sonst axial.
        for lift in ((float(f"{min(end[0] + 2.0 * self.sc, park[0]):.3f}"), lift_z), (end[0], lift_z)):
            if self.path_free(end, lift, own) and self.path_free(lift, park, own):
                return lift, park
        return None


def _short_transitions(settings: Optional[Dict[str, object]], external: bool, stock_x: float,
                       tool_info: object, path: List[Point]) -> Optional["_ExternalShortTransitions"]:
    """Kurze Uebergaenge nur aussen, nur mit SC > 0 und bekanntem Rohteil
    (XA); sonst None - Vollrueckzug wie bisher."""
    settings = settings or {}
    sc = float_or_none(settings.get("sc")) or 0.0
    if not external or sc <= 0.0 or float_or_none(settings.get("xa")) is None or not path:
        return None
    # Kante hinter der Spitze moeglich, aber ohne gueltiges I/J unbekannt
    # (2026-10-09): das Keilmodell kennt die Kante nicht - die Querfahrt SC vor
    # der Stirn waere nur fuer die Spitze geprueft, eine flach steigende oder
    # abfallende Kante schneidet dabei die Stirn. Vollrueckzug wie bisher
    # (Querfahrt auf ZRA).
    if insert_wedge(tool_info) is None and external_rear_reach(tool_info) is not None:
        return None
    return _ExternalShortTransitions(settings, stock_x, sc, insert_wedge(tool_info),
                                     min(float(x) for x, _ in path))


class _InternalShortTransitions:
    """Kurzer Uebergang zwischen zwei Innen-Schruppbahnen (2026-10-08).

    Statt nach jeder Bahn auf XRI und ZRI: um SC von der eben geschnittenen
    Flaeche schraeg zur Achse und nach vorn abheben (sonst nur zur Achse bzw.
    nur axial), im nachweislich freien Innenraum vor das Material bzw. auf
    die Startlage des naechsten Bandes, von dort zur naechsten Bahn. Frei ist
    nur, was der Materialstand belegt: vor der Stirn (ZA bzw. Planebene), im
    Rohteil-Ø XI bzw. in den erfassten Strecken vorheriger Steps
    (`known_material_x`, innen) und in den eigenen Schnitten des Steps. Mit
    bekanntem Keil (I/J) auch beide Schneidkanten bis zur Achse bzw. bis vor
    die Stirn. Was nicht nachweisbar frei ist, faehrt wie bisher ueber XRI/ZRI
    - die Bewegungspruefung `internal_motion_through_material` bleibt danach
    unveraendert wirksam."""

    _STEP = 0.1
    _TOL = 1e-3

    def __init__(self, settings: Dict[str, object], sc: float, wedge: Optional[Tuple[float, float]]):
        self.settings = settings
        self.sc = float(sc)
        self.wedge = wedge
        self._edges = [(math.sin(math.radians(angle)), math.cos(math.radians(angle))) for angle in (wedge or ())]
        self.xi = max(float_or_none(settings.get("xi")) or 0.0, 0.0)
        self._za = float_or_none(settings.get("za"))
        self._opening: Dict[float, Optional[float]] = {}
        self._planes = [(min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]))
                        for key, records in (settings.get("_roughed_material") or {}).items()
                        if len(key) > 1 and bool(key[1]) for record in records if record.get("faced")
                        for a, b in record.get("cuts", [])]

    def _front(self, x: float) -> Optional[float]:
        if self._za is None:
            return None
        return min([self._za] + [plane for lo, hi, plane in self._planes if lo - 1e-6 <= x <= hi + 1e-6])

    def _prior_opening(self, z: float) -> Optional[float]:
        key = round(z, 3)
        if key not in self._opening:
            self._opening[key] = known_material_x(self.settings, key, False, self.xi)
        return self._opening[key]

    @staticmethod
    def _index(own: List[Tuple[Point, Point]]) -> List[Tuple[float, float, float, float, float, float]]:
        return [(min(z0, z1) - 1e-3, max(z0, z1) + 1e-3, x0, z0, x1 - x0, z1 - z0)
                for (x0, z0), (x1, z1) in merge_material_cuts(list(own)) if abs(z1 - z0) > 1e-9]

    def _free(self, x: float, z: float, own) -> bool:
        tol = self._TOL
        front = self._front(x)
        if front is None:
            return False
        if z > front + tol:
            return True
        opening = self._prior_opening(z)
        if opening is None:                      # hinter dem Teil: nicht nachgewiesen
            return False
        if x <= opening + tol:
            return True
        return any(lo <= z <= hi and x <= x0 + dx * (z - z0) / dz + tol for lo, hi, x0, z0, dx, dz in own)

    def _point_clear(self, x: float, z: float, own) -> bool:
        if x < -1e-9 or not self._free(x, z, own):
            return False
        for dr, dz in self._edges:
            t = self._STEP
            while t < 200.0:
                px, pz = x + 2.0 * t * dr, z + t * dz
                front = self._front(max(px, 0.0))
                if px <= 0.0 or front is None or pz > front:
                    break
                if not self._free(px, pz, own):
                    return False
                t += self._STEP * 2.5
        return True

    def path_free(self, p0: Point, p1: Point, own: List[Tuple[Point, Point]]) -> bool:
        n = max(1, int(math.ceil(math.hypot((p1[0] - p0[0]) / 2.0, p1[1] - p0[1]) / self._STEP)))
        index = self._index(own)
        return all(self._point_clear(p0[0] + (p1[0] - p0[0]) * i / n, p0[1] + (p1[1] - p0[1]) * i / n, index)
                   for i in range(n + 1))

    def park_after_longitudinal(self, end: Point, own: List[Tuple[Point, Point]],
                                x_outer: float) -> Optional[Tuple[Point, Point]]:
        """Laengs: schraeg (Ø -2 x SC, Z +SC) bzw. radial zur Achse abheben,
        axial im freien Kanal bis SC vor die Materialstirn ueber dem Ø-Bereich
        bis zur aeussersten Bahn `x_outer`."""
        x_lift = float(f"{end[0] - 2.0 * self.sc:.3f}")
        if x_lift <= 0.0:
            return None
        front = _stock_front_z(self.settings, x_lift, max(x_outer, x_lift))
        if front is None:
            return None
        park_z = float(f"{max(front, end[1]) + self.sc:.3f}")
        for lift in ((x_lift, float(f"{end[1] + self.sc:.3f}")), (x_lift, end[1])):
            park = (x_lift, park_z)
            if lift[1] > park_z:
                continue
            if self.path_free(end, lift, own) and self.path_free(lift, park, own):
                return lift, park
        return None

    def approach_z(self, x: float, z_from: float, z_entry: float, own: List[Tuple[Point, Point]],
                   x_outer: Optional[float] = None) -> Optional[float]:
        """Erste Bahn: im Eilgang bei Ø x bis SC vor die Materialstirn."""
        front = _stock_front_z(self.settings, x, max(x, x_outer if x_outer is not None else x))
        if front is None:
            return None
        target = float(f"{max(front, z_entry) + self.sc:.3f}")
        if target >= z_from - 1e-6 or not self.path_free((x, z_from), (x, target), own):
            return None
        return target

    def park_after_facing(self, end: Point, own: List[Tuple[Point, Point]],
                          z_back: float) -> Optional[Tuple[Point, Point]]:
        """Plan: schraeg (Ø -2 x SC, Z +SC) bzw. axial um SC von der eben
        geplanten Flaeche abheben, radial zur Achse auf 2 x SC unter die
        nachgewiesene Oeffnung der noch zu planenden Baender."""
        opening = proven_internal_rough_start_x(self.settings, (z_back, end[1]), self.xi)
        park_x = float(f"{opening - 2.0 * self.sc:.3f}")
        if park_x <= 0.0 or opening <= self.xi + 1e-6 and self.xi <= 0.0:
            return None
        lift_z = float(f"{end[1] + self.sc:.3f}")
        for lift in ((float(f"{max(end[0] - 2.0 * self.sc, park_x):.3f}"), lift_z), (end[0], lift_z)):
            park = (min(park_x, lift[0]), lift_z)
            if self.path_free(end, lift, own) and self.path_free(lift, park, own):
                return lift, park
        return None


def _internal_short_transitions(settings: Optional[Dict[str, object]], tool_info: object
                                ) -> Optional["_InternalShortTransitions"]:
    """Innen nur mit SC > 0 und bekannter Stirn (ZA); sonst None - Rueckzug
    ueber XRI/ZRI wie bisher."""
    settings = settings or {}
    sc = float_or_none(settings.get("sc")) or 0.0
    if sc <= 0.0 or float_or_none(settings.get("za")) is None:
        return None
    return _InternalShortTransitions(settings, sc, insert_wedge(tool_info))


# --- LinuxCNC-Abspanzyklen G71/G72 (2026-10-08) --------------------------------
#
# Verhalten des installierten Interpreters (rs274, LinuxCNC 2.10.0~pre2):
# - geschnitten wird in Profilrichtung; G71 stellt radial zu und schneidet
#   axial, G72 stellt axial um I zu und schneidet radial;
# - die erste Bahn liegt auf X (G71) bzw. Z (G72) des Startpunkts;
# - die Bahnen beginnen auf der Geraden vom Startpunkt zum (um D versetzten)
#   ersten Profilpunkt - Material vor dieser Geraden kennt der Zyklus nicht;
# - nach jeder Bahn Eilgang unter 45 Grad um R (radial R, axial R), zurueck
#   im eben geschnittenen Kanal, zum Bahnanfang und zum naechsten Bahnanfang;
# - zum Schluss ein Profilgang im Abstand D (aequidistant, Ecken gerundet),
#   dann bis auf X (G71) bzw. Z (G72) des Startpunkts;
# - innen arbeiten beide Zyklen wie aussen, wenn der Startpunkt in der
#   Bohrung liegt (Startpunkt ausserhalb des Profils: nur der Profilgang);
# - zwei aufeinanderfolgende kollineare Profilstrecken: "Cannot intersect
#   parallel lines".
# LES legt deshalb Startpunkt und Profilanfang so, dass diese Gerade
# achsparallel ganz im nachweislich freien Raum liegt: G71 - Profil vorn bis
# auf die Start-Z (SC vor der Materialstirn) verlaengert; G72 - Profil hinten
# bis auf den Start-X (aussen 2 x SC ueber dem Rohteil, innen 2 x SC in der
# nachgewiesenen Oeffnung) verlaengert. Damit liegen alle Bahnanfaenge vor dem
# Material bzw. ausserhalb des Rohteils, alle Rueckwege im eben geschnittenen
# Bereich.

def _reverse_primitives(primitives: List[Dict[str, object]]) -> List[Dict[str, object]]:
    out = []
    for primitive in reversed(primitives):
        item = dict(primitive)
        item["p1"], item["p2"] = primitive["p2"], primitive["p1"]
        if primitive.get("type") == "arc":
            item["ccw"] = not bool(primitive.get("ccw"))
        out.append(item)
    return out


def _merge_collinear_lines(primitives: List[Dict[str, object]]) -> List[Dict[str, object]]:
    """Aufeinanderfolgende kollineare Geraden gleicher Richtung zu einer -
    LinuxCNC G7x lehnt sie ab ("Cannot intersect parallel lines")."""
    out: List[Dict[str, object]] = []
    for primitive in primitives:
        if out and primitive.get("type") == "line" and out[-1].get("type") == "line":
            (ax, az), (bx, bz) = out[-1]["p1"], out[-1]["p2"]
            (cx, cz), (dx, dz) = primitive["p1"], primitive["p2"]
            u, v = ((bx - ax) / 2.0, bz - az), ((dx - cx) / 2.0, dz - cz)
            if (math.dist((bx, bz), (cx, cz)) <= 1e-9 and abs(u[0] * v[1] - u[1] * v[0]) <= 1e-9
                    and u[0] * v[0] + u[1] * v[1] > 0.0):
                out[-1] = dict(out[-1], p2=primitive["p2"])
                continue
        out.append(dict(primitive))
    return out


# Radiale Mikrostufe in der G71/G72-Schruppkontur (2026-10-16, lokal mit rs274): LinuxCNC G7x versetzt das Profil um
# das Aufmass D; ein radialer Absatz zwischen zwei axialen Geraden faellt dabei weg und die parallelen Nachbarn sind
# nicht schneidbar ("G7X error: Cannot intersect parallel lines"). Gemessen bei D > 0: aussen bis 0,002 mm, innen bis
# 0,001 mm radial (D = 0 und Zustellung ohne Einfluss). Ueberbrueckt wird bis 0,01 mm radial (4-fach ueber der
# gemessenen Grenze, unter jedem praxisueblichen Schlichtaufmass, fuer Hobby-Drehteile ohne Bedeutung).
CYCLE_MICRO_STEP_MM = 0.01


def _bridge_cycle_micro_steps(primitives: List[Dict[str, object]], external: bool
                              ) -> Tuple[List[Dict[str, object]], List[Dict[str, float]]]:
    """Schruppkontur des Zyklus (nicht Sollkontur, nicht Schlichtbahn): ein radialer Absatz bis
    `CYCLE_MICRO_STEP_MM` (auf den AUSGEGEBENEN, gerundeten Koordinaten) zwischen zwei axialen Geraden wird
    ueberbrueckt, indem die Nachbargerade auf der Seite des Fertigteils leicht kegelig zum Endpunkt der Stufe gefuehrt
    wird - aussen die mit dem kleineren, innen die mit dem groesseren Durchmesser. Jeder Punkt der neuen Geraden liegt
    zwischen beiden Durchmessern und damit auf der materialabgewandten Seite der Sollkontur: es entsteht hoechstens
    Restmaterial (die Stufenhoehe, linear auslaufend), nie Abtrag im Fertigteil; das Aufmass bleibt. Die Endpunkte
    sind vorhandene Konturpunkte (keine neue Rundung). Nicht beruehrt: Boegen und Konturmerkmale mit Rolle
    (Freistich, Einstich), Nachbarn unter 0,1 mm Laenge. Rueckgabe: Primitive und je Ueberbrueckung X/Z/Stufe."""
    q = lambda v: float(f"{float(v):.3f}")
    sign = 1.0 if external else -1.0
    out = [dict(p) for p in primitives]
    bridges: List[Dict[str, float]] = []
    i = 1
    while i < len(out) - 1:
        a, step, b = out[i - 1], out[i], out[i + 1]
        if all(p.get("type") == "line" and not p.get("role") for p in (a, step, b)):
            (ax1, az1), (ax2, az2) = ((q(v[0]), q(v[1])) for v in (a["p1"], a["p2"]))
            (sx1, sz1), (sx2, sz2) = ((q(v[0]), q(v[1])) for v in (step["p1"], step["p2"]))
            (bx1, bz1), (bx2, bz2) = ((q(v[0]), q(v[1])) for v in (b["p1"], b["p2"]))
            height = abs(sx2 - sx1) / 2.0
            if (ax1 == ax2 and bx1 == bx2 and sz1 == sz2 and 1e-9 < height <= CYCLE_MICRO_STEP_MM + 1e-9
                    and abs(az2 - az1) >= 0.1 and abs(bz2 - bz1) >= 0.1):
                if sign * (sx1 - sx2) < 0.0:            # Gerade davor liegt auf der Fertigteilseite
                    out[i - 1] = dict(a, p2=tuple(step["p2"]))
                    removed = tuple(step["p1"])
                else:                                   # Gerade danach
                    out[i + 1] = dict(b, p1=tuple(step["p1"]))
                    removed = tuple(step["p2"])
                del out[i]
                bridges.append({"x": float(removed[0]), "z": float(removed[1]), "step": height})
                continue
        i += 1
    return out, bridges


def _cycle_allowance_holds(points: List[Point], depth: float, allow_x: float, allow_z: float) -> bool:
    """Aufmassnachweis fuer ein aequidistantes Zyklus-Aufmass D (radial):
    die Dicke des stehenbleibenden Materials, gemessen in X bzw. in Z, ist an
    einem Profilelement mit Normale (n_r, n_z) D / |n_r| bzw. D / |n_z|. Der
    Zyklus haelt das angeforderte X-Aufmass (radial allow_x / 2) und Z-Aufmass
    an JEDEM Element ein, wenn allow_x / 2 * |n_r| <= D und
    allow_z * |n_z| <= D. Keine pauschale Regel: an Kegeln, Radien und
    Planflaechen der tatsaechlichen Kontur geprueft (Bogen als Polygon)."""
    radial = allow_x / 2.0
    for (x0, z0), (x1, z1) in zip(points, points[1:]):
        dr, dz = (x1 - x0) / 2.0, z1 - z0
        length = math.hypot(dr, dz)
        if length <= 1e-12:
            continue
        n_r, n_z = abs(dz) / length, abs(dr) / length
        if radial * n_r > depth + 1e-9 or allow_z * n_z > depth + 1e-9:
            return False
    return True


def _cycle_envelope(points_front_to_back: List[Point], depth: float, external: bool) -> List[Point]:
    """Bahn des abschliessenden Zyklus-Profilgangs fuer den Materialstand:
    Profil um D (radial) zur abgetragenen Seite versetzt. Konkave Ecken exakt,
    konvexe als Schnittpunkt der versetzten Geraden (liegt ausserhalb des
    gerundeten Profilgangs - mehr Material als tatsaechlich, nie weniger)."""
    sign = 1.0 if external else -1.0
    pts: List[Tuple[float, float]] = []
    for x, z in points_front_to_back:
        point = (float(x) / 2.0, float(z))
        if not pts or math.dist(pts[-1], point) > 1e-9:
            pts.append(point)
    if len(pts) < 2 or depth <= 1e-12:
        return [(2.0 * r, z) for r, z in pts]
    lines_: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    for (r0, z0), (r1, z1) in zip(pts, pts[1:]):
        dr, dz = r1 - r0, z1 - z0
        length = math.hypot(dr, dz)
        n = (sign * -dz / length, sign * dr / length)
        lines_.append(((r0 + depth * n[0], z0 + depth * n[1]), (dr / length, dz / length)))
    out = [lines_[0][0]]
    for (p, t), (q, u) in zip(lines_, lines_[1:]):
        cross = t[0] * u[1] - t[1] * u[0]
        if abs(cross) <= 1e-9:
            out.append(q)
            continue
        s = ((q[0] - p[0]) * u[1] - (q[1] - p[1]) * u[0]) / cross
        out.append((p[0] + s * t[0], p[1] + s * t[1]))
    (r_last, z_last), (t_last) = pts[-1], lines_[-1][1]
    n_last = (sign * -t_last[1], sign * t_last[0])
    out.append((r_last + depth * n_last[0], z_last + depth * n_last[1]))
    return [(2.0 * r, z) for r, z in out]


def _plan_roughing_cycle(kind: str, external: bool, primitives: List[Dict[str, object]], points: List[Point],
                         settings: Dict[str, object], stock_x: float, safe_z: float, allow_x: float,
                         allow_z: float, tool_info: object) -> Tuple[Optional[Dict[str, object]], Optional[str]]:
    """G71 (kind "g71", Laengs) bzw. G72 ("g72", Plan) fuer aussen und innen:
    (Plan, None) oder (None, Fallback-Kommentarschluessel). Der Plan enthaelt
    das verlaengerte, richtig orientierte Zyklusprofil, Startpunkt, D, R und
    die Materialhuelle. Bedingungen (sonst ausgeschrieben):
    - Profil in Zyklusrichtung monoton (G71 vorn -> hinten, G72 hinten -> vorn);
    - Aufmassnachweis `_cycle_allowance_holds`;
    - bekannter Keil (I/J): beide Kanten im Quadranten der Bearbeitungsseite
      (Rueckwege des Zyklus im geschnittenen Bereich halten den Keil frei) und
      keilfrei entlang des Profils; ohne I/J wie bisher nur die Spitze;
    - innen: SC > 0 und eine ueber den ganzen Z-Bereich nachgewiesene Oeffnung,
      in der Startpunkt und Rueckzug (2 x R zur Achse) Platz haben."""
    contour_reason = f"gcode.comment.fallback_contour_not_{kind}"
    pts = [(float(x), float(z)) for x, z in points or []]
    prims = [dict(primitive) for primitive in primitives or []]
    if len(pts) < 2 or not prims:
        return None, contour_reason
    if pts[0][1] < pts[-1][1]:
        pts.reverse()
        prims = _reverse_primitives(prims)
    first = tuple(prims[0]["p1"])
    if math.dist((float(first[0]), float(first[1])), pts[0]) > 1e-6:
        prims = _reverse_primitives(prims)          # Punkte und Elemente gleich orientieren
    front_to_back = list(pts)
    sign = 1.0 if external else -1.0
    tol = 1e-6
    if kind == "g72" and sign * (pts[-1][0] - pts[0][0]) > tol:
        # G72 schneidet in Profilrichtung radial: aussen von aussen nach innen,
        # innen von der Bohrung nach aussen (X monoton in dieser Richtung).
        pts.reverse()
        prims = _reverse_primitives(prims)
    order = _cycle_extrema_points(prims)
    steps = list(zip(order, order[1:]))
    if kind == "g71":
        monotonic = all(z1 <= z0 + tol and sign * (x1 - x0) >= -tol for (x0, z0), (x1, z1) in steps)
    else:
        z_dir = 1.0 if pts[-1][1] >= pts[0][1] else -1.0
        monotonic = all(sign * (x1 - x0) <= tol and z_dir * (z1 - z0) >= -tol for (x0, z0), (x1, z1) in steps)
    if not monotonic:
        return None, contour_reason
    depth = allow_x / 2.0
    if not _cycle_allowance_holds(front_to_back, depth, allow_x, allow_z):
        return None, "gcode.comment.fallback_z_allowance_larger"
    wedge = insert_wedge(tool_info)
    if wedge is not None:
        lo, hi = _normalized_wedge(wedge, external)
        if lo < -1e-6 or hi > 90.0 + 1e-6 or wedge_clearance_violation(front_to_back, external, wedge) is not None:
            return None, "gcode.comment.fallback_cycle_tool"
    elif not external and tool_info is not None and tool_rear_reach(tool_info) is not None:
        # Innen ohne gueltiges I/J (2026-10-09): erlaubt die Schneidenlage eine
        # Kante hinter der Spitze, sind die Zyklusbewegungen nicht nachweisbar
        # frei - ausgeschrieben (dort jede Strecke geprueft).
        return None, "gcode.comment.fallback_cycle_rear_edge_unknown"
    elif external:
        # Ohne gueltiges I/J mit moeglicher Kante hinter der Spitze (2026-10-09):
        # die Zustellungen des Zyklus bei SC vor der Stirn sind nicht
        # nachweisbar frei - ausgeschriebene Wege (Warnung).
        if external_rear_reach(tool_info) is not None:
            return None, "gcode.comment.fallback_cycle_rear_edge_unknown"
    sc = float_or_none(settings.get("sc")) or 0.0
    retract = sc if sc > 0.0 else LEADOUT_LENGTH_DEFAULT
    xs = [x for x, _ in pts]
    zs = [z for _, z in pts]
    if external:
        start_x = max(stock_x + 2.0 * sc, max(xs))
        front = _stock_front_z(settings, min(xs), start_x)
    else:
        if sc <= 0.0:
            return None, "gcode.comment.fallback_cycle_start_not_free"
        front = _stock_front_z(settings, min(xs), max(xs))
        xi = max(float_or_none(settings.get("xi")) or 0.0, 0.0)
        top = front if front is not None else max(zs)
        opening = proven_internal_rough_start_x(settings, (min(zs) - depth, max(top, max(zs))), xi)
        start_x = float(f"{opening - 2.0 * sc:.3f}")
        if (opening <= xi + 1e-9 and xi <= 0.0) or start_x - 2.0 * retract <= 1e-6 \
                or start_x >= min(xs) - 2.0 * depth - 1e-6:
            return None, "gcode.comment.fallback_cycle_start_not_free"
    start_z = front + sc if (sc > 0.0 and front is not None) else safe_z
    if start_z < max(zs) + depth + 0.1:
        start_z = max(zs) + depth + max(sc, 0.1)
    start_x, start_z = float(f"{start_x:.3f}"), float(f"{start_z:.3f}")
    # Profil bis zur Startlage verlaengern (Schliessgerade achsparallel).
    x0, z0 = pts[0]
    head = prims[0]
    if kind == "g71" and z0 < start_z - 1e-9:
        new_start = (x0, start_z)
        axial = head.get("type") == "line" and abs(float(head["p1"][0]) - float(head["p2"][0])) <= 1e-9
    elif kind == "g72" and sign * (start_x - x0) > 1e-9:
        new_start = (start_x, z0)
        axial = head.get("type") == "line" and abs(float(head["p1"][1]) - float(head["p2"][1])) <= 1e-9
    else:
        new_start = None
        axial = False
    if new_start is not None:
        if axial:
            prims[0] = dict(head, p1=new_start)
        else:
            prims.insert(0, {"type": "line", "p1": new_start, "p2": (x0, z0)})
        pts.insert(0, new_start)
    prims = _merge_collinear_lines(prims)
    bridges: List[Dict[str, float]] = []
    if depth > 1e-9:
        # nur mit Aufmass D: ohne D tritt der G7x-Fehler nicht auf (Ausgabe bleibt bytegleich)
        prims, bridges = _bridge_cycle_micro_steps(prims, external)
        for item in bridges:                            # Materialhuelle aus der tatsaechlichen Schruppkontur
            pts = [p for p in pts if math.dist(p, (item["x"], item["z"])) > 1e-6]
    ordered = pts if pts[0][1] >= pts[-1][1] else list(reversed(pts))
    envelope = _cycle_envelope(ordered, depth, external)
    return {"kind": kind, "primitives": prims, "start": (start_x, start_z), "depth": depth, "retract": retract,
            "envelope": list(zip(envelope, envelope[1:])), "bridges": bridges}, None


def rough_turn_parallel_z(path: List[Point], external: bool, z_stock: float, z_target: float, step_z: float, safe_z: float, feed: float, start_x: float, allow_undercut: bool = False, pause_enabled: bool = False, pause_distance: float = 0.0, pause_duration: float = 0.5, leadout_length: float = LEADOUT_LENGTH_DEFAULT, retract_cfg: Optional[RetractCfg] = None, pause_state: Dict[str, object] | None = None, lang: str | None = None, undercut: bool = False, pull_wedge: Optional[Tuple[float, float]] = None, free_column=None, radial_rapid=None, short=None, pull_unverified: bool = False) -> List[str]:
    # radial_rapid(z_lo, z_hi, x_jetzt, x_ziel) (2026-10-05): Ende eines
    # radialen Eilgangs vor dem Planschnitt jedes Bandes (nachgewiesenes
    # Material im Band +/- 2 x SC) oder None - dann wie bisher im Vorschub.
    # free_column(x, z_lo, z_hi) (2026-10-05): True, wenn bei Durchmesser x
    # der ganze Z-Bereich nachweislich frei ist - dann faehrt die axiale
    # Zustellung von der Rueckzugsebene auf das naechste Band im Eilgang
    # (bisher immer im Vorschub, mit fester Ebene je Band laenger).
    segs = segments_from_polyline(path)
    passes: List[Tuple[float, float]] = []
    if step_z <= 0:
        return []
    # LES-056 (2026-09-29): Baender immer von vorn (z_stock = groesstes Z)
    # nach hinten. Der fruehere Innenzweig lief "while z < z_target" mit
    # z_stock > z_target und erzeugte innen nie ein einziges Band - das
    # Planschruppen innen brach deshalb immer mit "kein Schnitt" ab.
    # 2026-09-30: gleichmaessig aufgeteilt, kein Band tiefer als step_z (axial).
    prev = z_stock
    for level in (aligned_pass_levels(z_stock, z_target, step_z, _face_positions(path)) if z_stock > z_target + 1e-9 else []):
        passes.append((prev, level))
        prev = level
    xs = [p[0] for p in path] if path else []
    min_x = min(xs) if xs else None
    max_x = max(xs) if xs else None
    lines: List[str] = [f"({gcode_comment('gcode.comment.abspanen_rough_parallel_x', lang)})"]
    if not passes:
        return lines
    cfg = retract_cfg or RetractCfg(None, None, True, True)
    # Anfahr-Ø (2026-10-08): mit kurzen Uebergaengen 2 x SC ausserhalb des
    # Rohteils (aussen) bzw. innerhalb der nachgewiesenen Oeffnung (innen) -
    # die Zustellung auf das erste Band faehrt dann wie jede weitere im
    # Eilgang durch die nachweislich freie Saeule, nicht im Vorschub.
    approach_x = start_x
    if short is not None:
        candidate = float(f"{start_x + (2.0 if external else -2.0) * short.sc:.3f}")
        # Innen nur, wenn die Saeule ueber den ganzen Step nachweislich frei ist.
        if candidate > 0.0 and (external or (free_column is not None
                                             and free_column(candidate, min(z_stock, z_target), safe_z))):
            approach_x = candidate
    state = _motion_state(pause_state) if pause_state is not None else None
    if external or pause_state is None or not internal_entry(lines, pause_state, approach_x, safe_z,
                                                                 (state.x, state.z)):
        lines.append(f"G0 Z{safe_z:.3f}")
        lines.append(f"G0 X{approach_x:.3f}")
    # LES-022 (vierte Etappe): siehe Kommentar in rough_turn_parallel_x -
    # die beiden vorangehenden G0-Zeilen fuehren deterministisch immer auf
    # (approach_x, safe_z), unbedingt (kein already_safe-Kurzschluss hier).
    last_x, last_z = approach_x, safe_z
    band_cut = False
    parked = False
    own_faces: List[Tuple[Point, Point]] = []    # geplante Baender: frei ab cut_target ueber die Bandhoehe
    for pass_i, (z_hi, z_lo) in enumerate(passes, 1):
        band_lo, band_hi = (z_lo, z_hi) if z_lo <= z_hi else (z_hi, z_lo)
        x_intervals: List[Tuple[float, float]] = []
        for s in segs:
            pseudo = Segment(s.z0, s.x0, s.z1, s.x1)
            hit = intersect_segment_with_x_band(pseudo, band_lo, band_hi)
            if hit:
                x_intervals.append(hit)
        x_work = merge_intervals(x_intervals)
        if not x_work:
            lines.append(f"(Pass {pass_i}: no cut region in band Z[{band_lo:.3f},{band_hi:.3f}])")
            continue
        lines.append(f"(Pass {pass_i}: Z-band [{band_lo:.3f},{band_hi:.3f}])")
        # Fund 2026-09-28: je Band darf die Planbewegung nur bis zum
        # GROESSTEN (aussen) bzw. kleinsten (innen) Konturdurchmesser des
        # ganzen Bandes gehen. Mit dem kleinsten Wert schnitt z. B. der erste
        # Pass bei Z-0,5 bis X0 durch die fertige Stirnseite, bei Kegeln
        # jedes Band um die Steigung ins Teil.
        band_edges = _band_profile_x(segs, band_lo, band_hi)
        if not band_edges:
            lines[-1] = f"(Pass {pass_i}: no cut region in band Z[{band_lo:.3f},{band_hi:.3f}])"
            continue
        band_target = max(band_edges) if external else min(band_edges)
        for (xa, xb) in [(band_target, band_target)]:
            if not allow_undercut and min_x is not None and max_x is not None:
                if xb < min_x - 1e-6 or xa > max_x + 1e-6:
                    continue
            # LES-056 (rs274-Nachweis 2026-09-28): steht das Werkzeug nach dem
            # Rueckzug noch innerhalb des Startdurchmessers (Rueckzugsebene
            # bzw. relativer Rueckzug einer von Hand gebauten RetractCfg dort),
            # fuhr die axiale Zustellung bei einer Schulter ins Teil - erst
            # radial auf den Startdurchmesser ausserhalb des Rohteils.
            # Geparkt (2026-10-07): die Parkposition liegt nachweislich 2 x SC
            # ueber allem Material der restlichen Baender - kein Umweg ueber
            # den Startdurchmesser.
            if (not parked and last_x is not None
                    and ((external and last_x < approach_x - 1e-6) or (not external and last_x > approach_x + 1e-6))):
                lines.append(f"G0 X{approach_x:.3f}")
                last_x = approach_x
            # Zustellung im Eilgang, wenn die Saeule nachweislich frei ist
            # (2026-10-08 auch das erste Band, sofern der Anfahr-Ø ausserhalb
            # des Materials liegt; geparkt: Strecke gegen Materialstand und
            # eigene Baender geprueft) - sonst im Vorschub wie bisher.
            column_free = (free_column is not None and last_x is not None and last_z is not None
                           and last_z > band_lo + 1e-9 and free_column(last_x, band_lo, last_z))
            if (not column_free and parked and last_x is not None and last_z is not None and last_z > band_lo + 1e-9
                    and short.path_free((last_x, last_z), (last_x, band_lo),
                                        own_faces + [c for c in _feed_segments(lines) if abs(c[1][1] - c[0][1]) > 1e-9])):
                column_free = True
            if column_free:
                lines.append(f"G0 Z{band_lo:.3f}")
            else:
                activate_pending_css(lines, pause_state)
                lines.append(f"G1 Z{band_lo:.3f} F{feed:.3f}")
            activate_pending_css(lines, pause_state)
            last_z = band_lo
            cut_target = band_target
            # Radialer Eilgang bis 2 x SC vor das im Band nachgewiesene
            # Material - auch im ersten Band (2026-10-05): dessen Eintauchen
            # bleibt am Startdurchmesser im Vorschub, der Startdurchmesser ist
            # aber der Rohteil-Ø bzw. der ueber den ganzen Step nachgewiesene
            # Ø; im Band selbst kann das Material naeher liegen.
            if radial_rapid is not None and last_x is not None:
                rapid_x = radial_rapid(band_lo, band_hi, last_x, cut_target)
                if rapid_x is not None:
                    lines.append(f"G0 X{rapid_x:.3f}")
                    last_x = rapid_x
            _emit_segment_with_pauses(lines, (last_x if last_x is not None else start_x, band_lo), (cut_target, band_lo), feed, pause_enabled, pause_distance, pause_duration)
            own_faces.append(((cut_target, band_lo), (cut_target, band_hi)))
            band_cut = True
            last_x, last_z = cut_target, band_lo
            # Nachziehen (2026-09-30): die Kontur im Band nach vorn bis zur
            # Bandgrenze, damit keine Stufe im Aufmass bleibt - nur mit
            # bekanntem, passendem Schneidplatten-Keil.
            pull = _pull_chain_front(path, band_lo, cut_target, band_hi, external)
            if _pull_allowed((cut_target, band_lo), pull, external, pull_wedge, pull_unverified and undercut):
                for px, pz in pull:
                    lines.append(f"G1 X{px:.3f} Z{pz:.3f} F{feed:.3f}")
                last_x, last_z = pull[-1]
            rx_eff, rz_eff = resolve_retract_targets(cfg, external=external, current_x=last_x, current_z=last_z, safe_z=safe_z)
            suspend_css(lines, pause_state, resume=True)
            if undercut:
                # Im Hinterschnitt kann vor dem Band eine hoehere (aussen)
                # bzw. engere (innen) Kontur liegen - der schraege Rueckzug
                # nach vorn liefe hinein. Radial in der eben geschnittenen
                # Spalte zurueck auf den Startdurchmesser.
                lines.append(f"G0 X{start_x:.3f}")
                last_x = start_x
                continue
            own_now = own_faces + [c for c in _feed_segments(lines) if abs(c[1][1] - c[0][1]) > 1e-9]
            transition = None
            if short is not None:
                transition = (short.park_after_facing((last_x, last_z), approach_x, own_now, min(z_stock, z_target))
                              if external else short.park_after_facing((last_x, last_z), own_now, min(z_stock, z_target)))
            if transition is not None:
                # Aussen (2026-10-07) und innen (2026-10-08): um SC von der
                # Planflaeche abheben (schraeg, sonst axial), radial vor das
                # Material der restlichen Baender - statt diagonal auf die
                # Rueckzugsebenen.
                (lift_x, lift_z), (park_x, park_z) = transition
                lines.append(f"G0 Z{lift_z:.3f}" if abs(lift_x - last_x) <= 1e-9 else f"G0 X{lift_x:.3f} Z{lift_z:.3f}")
                if abs(park_x - lift_x) > 1e-9:
                    lines.append(f"G0 X{park_x:.3f}")
                last_x, last_z = park_x, park_z
                parked = True
                continue
            parked = False
            cmd = ["G0"]
            if rx_eff is not None:
                cmd.append(f"X{rx_eff:.3f}")
                last_x = rx_eff
            if rz_eff is not None:
                cmd.append(f"Z{rz_eff:.3f}")
                last_z = rz_eff
            if len(cmd) > 1:
                lines.append(" ".join(cmd))
    if parked:
        rx_end, rz_end = resolve_retract_targets(cfg, external=external, current_x=last_x, current_z=last_z, safe_z=safe_z)
        if not external:
            # Innen geparkt in der Bohrung: axial in der freien Saeule heraus,
            # erst vor der Stirn radial auf XRI.
            if rz_end is not None:
                lines.append(f"G0 Z{rz_end:.3f}")
                last_z = rz_end
            if rx_end is not None:
                lines.append(f"G0 X{rx_end:.3f}")
                last_x = rx_end
        else:
            cmd = ["G0"] + ([f"X{rx_end:.3f}"] if rx_end is not None else []) + ([f"Z{rz_end:.3f}"] if rz_end is not None else [])
            if len(cmd) > 1:
                lines.append(" ".join(cmd))
                last_x = rx_end if rx_end is not None else last_x
                last_z = rz_end if rz_end is not None else last_z
    if pause_state is not None:
        if last_x is not None and last_z is not None:
            _motion_state(pause_state).record(last_x, last_z)
        else:
            _motion_state(pause_state).clear()
    return lines


def _front_to_back(path: List[Point]) -> List[Tuple[float, float]]:
    points = [(float(x), float(z)) for x, z in (path or [])]
    if len(points) >= 2 and points[0][1] < points[-1][1]:
        points = list(reversed(points))
    return points


def _roughing_undercut(path: List[Point], external: bool) -> Optional[Tuple[float, float, float]]:
    """Erste Stelle, an der die Kontur von vorn gesehen hinter einen bereits
    erreichten Durchmesser zurueckgeht: aussen kleiner, innen groesser.
    Ergebnis (Z, X dort, X davor). Massgeblich sind nur Segmente mit
    Z-Ausdehnung (eine Plan-Stirnseite ist kein Hinterschnitt)."""
    sign = 1.0 if external else -1.0
    points = [(sign * x, z) for x, z in _front_to_back(path)]
    tol = 1e-3
    best = None
    for (x0, z0), (x1, z1) in zip(points, points[1:]):
        if abs(z1 - z0) <= tol:
            continue
        (x_front, z_front), (x_back, z_back) = ((x0, z0), (x1, z1)) if z0 > z1 else ((x1, z1), (x0, z0))
        reference = x_front if best is None else max(best, x_front)
        if x_back < reference - tol or (best is not None and x_front < best - tol):
            z_at = z_back if x_back < reference - tol else z_front
            return (z_at, sign * min(x_front, x_back), sign * reference)
        best = reference if best is None else max(best, x_back)
    return None


def _reject_roughing_undercut(path: List[Point], external: bool) -> None:
    """Per rs274 an den tatsaechlichen Werkzeugwegen nachgewiesen: geht die Kontur von vorn gesehen
    hinter einen bereits erreichten Durchmesser zurueck (aussen kleiner,
    innen groesser), fahren die Schruppstrategien durch das Fertigteil
    (aussen: G71 ein Zug, G72 bis 7 mm; innen: Laengsschruppen 2,9 mm,
    Planschruppen per Eilgang) oder muessten unter einem Ueberhang
    zurueckschneiden, was Standardwerkzeuge nicht koennen."""
    found = _roughing_undercut(path, external)
    if found is not None:
        z, x, x_front = found
        key = "message.abspanen.undercut_external" if external else "message.abspanen.undercut_internal"
        raise LocalizedValueError(key, z=z, x=x, x_front=x_front)


def _undercut_valleys(path: List[Point], external: bool, tol: float = 1e-3) -> List[Dict[str, object]]:
    """Einzelne Hinterschnitte (2026-10-01): Bereiche, in denen die Kontur von
    vorn gesehen unter einen bereits erreichten Durchmesser zurueckgeht
    (aussen kleiner, innen groesser - wie `_roughing_undercut`). Je Bereich:
    Index des Randpunkts davor (vorn -> hinten), Wiedereintritt auf Randhoehe
    (Punkt, Segmentindex) bzw. None bis zum Konturende, Randdurchmesser und
    Z-Grenzen."""
    sign = 1.0 if external else -1.0
    ordered = _front_to_back(path)
    valleys: List[Dict[str, object]] = []
    if len(ordered) < 2:
        return valleys
    # Wie `_roughing_undercut`: massgeblich sind nur Punkte an Segmenten mit
    # Z-Ausdehnung (eine Plan-Stirnseite vorn ist kein Hinterschnitt).
    def counts(k: int) -> bool:
        return any(0 <= a and b < len(ordered) and abs(ordered[a][1] - ordered[b][1]) > tol
                   for a, b in ((k - 1, k), (k, k + 1)))

    best_i = next((k for k in range(len(ordered)) if counts(k)), None)
    if best_i is None:
        return valleys
    i = best_i + 1
    while i < len(ordered):
        if not counts(i):
            i += 1
            continue
        level = sign * ordered[best_i][0]
        s = sign * ordered[i][0]
        if s >= level - tol:
            if s >= level - tol and s >= sign * ordered[best_i][0]:
                best_i = i
            i += 1
            continue
        # Abstieg hinter den Randpunkt best_i: Ende beim Wiedererreichen.
        end = None
        j = i
        while j < len(ordered):
            if sign * ordered[j][0] >= level - tol:
                (x0, z0), (x1, z1) = ordered[j - 1], ordered[j]
                s0, s1 = sign * x0, sign * x1
                t = (level - s0) / (s1 - s0) if abs(s1 - s0) > 1e-12 else 1.0
                t = min(1.0, max(0.0, t))
                end = (j, (sign * level, z0 + (z1 - z0) * t))
                break
            j += 1
        z_front = ordered[best_i][1]
        z_back = end[1][1] if end is not None else ordered[-1][1]
        valleys.append({"rim": best_i, "end": end, "x_rim": sign * level,
                        "z_front": z_front, "z_back": z_back})
        if end is None:
            break
        best_i = end[0]
        i = end[0] + 1
    return valleys


def _bridge_valleys(path: List[Point], external: bool, valleys: List[Dict[str, object]]) -> List[Point]:
    """Kontur mit ueberbrueckten Hinterschnitten: von jedem Randpunkt
    waagerecht auf Randdurchmesser bis zum Wiedereintritt (bzw. bis zum
    Konturende). Orientierung wie die Eingabe."""
    ordered = _front_to_back(path)
    reversed_input = len(path) >= 2 and float(path[0][1]) < float(path[-1][1])
    out: List[Point] = []
    skip_to = -1
    by_rim = {int(v["rim"]): v for v in valleys}
    for idx, point in enumerate(ordered):
        if idx < skip_to:
            continue
        out.append(point)
        valley = by_rim.get(idx)
        if valley is None:
            continue
        end = valley["end"]
        if end is None:
            out.append((float(valley["x_rim"]), ordered[-1][1]))
            skip_to = len(ordered)
        else:
            out.append(end[1])
            skip_to = end[0]
    deduped: List[Point] = []
    for point in out:
        if not deduped or math.dist(deduped[-1], point) > 1e-9:
            deduped.append(point)
    if reversed_input:
        deduped.reverse()
    return deduped


def classify_roughing_undercuts(rough_contour_path: List[Point], finish_path: List[Point], *, external: bool,
                                relief_full: bool, wedge: Optional[Tuple[float, float]],
                                unverified_ok: bool = False
                                ) -> Tuple[List[Point], List[Dict[str, object]]]:
    """Hinterschnitte einzeln fuer das Schruppen bewerten (2026-10-01).

    Ziel ist die Fertigkontur ohne Freistiche bzw. mit ihnen ("Voll in
    Kontur"). Jeder Hinterschnitt des Ziels wird fuer sich gegen den Keil
    der Schneidplatte (I/J/Q) geprueft - die uebrigen dabei ueberbrueckt,
    geprueft nur innerhalb des Bereichs (`wedge_clearance_violation`,
    `z_range`). A: erreichbar -> wird geschruppt; B: nicht erreichbar (keine
    Werkzeugwinkel, Platte passt nicht, Ueberhang) -> ueberbrueckt, bleibt
    stehen. Ergebnis: Schruppkontur (nur B ueberbrueckt) und die Bereiche
    mit z_front, z_back, kind ("contour"/"relief"), reachable, reason.

    Ohne Keil (I/J fehlen oder passen nicht zu Q): `unverified_ok=False` (bisher) - "no_tool_angles",
    bleibt stehen. `unverified_ok=True` (Erzeugung/Panel, siehe `tool_geometry_gate`): ist die Bahn aus der
    Kontur eindeutig berechenbar (in Z monoton), gilt der Bereich als "unverified" - erreichbar, nur
    die Plattenpassung ist nicht pruefbar und braucht die Anwenderfreigabe; Ueberhaenge (Kontur laeuft in
    Z zurueck) bleiben auch dann stehen ("overhang"), weil dafuer keine eindeutige Bahn existiert."""
    sign = 1.0 if external else -1.0
    target = list(finish_path) if relief_full and finish_path else list(rough_contour_path)
    if relief_full and not z_monotonic_front_to_back(target):
        # Freistich nicht monoton (Ueberhang): Freistiche nicht schruppen.
        target = list(rough_contour_path)
    valleys = _undercut_valleys(target, external)
    if not valleys:
        return target, []
    contour_valleys = _undercut_valleys(rough_contour_path, external) if target is not rough_contour_path else valleys
    monotonic = z_monotonic_front_to_back(target)
    regions: List[Dict[str, object]] = []
    for index, valley in enumerate(valleys):
        z_lo, z_hi = sorted((float(valley["z_back"]), float(valley["z_front"])))
        kind = "contour" if any(
            min(z_hi, max(c["z_front"], c["z_back"])) - max(z_lo, min(c["z_front"], c["z_back"])) > 1e-6
            for c in contour_valleys) else "relief"
        if wedge is None and not unverified_ok:
            reachable, reason, found = False, "no_tool_angles", None
        elif wedge is None:
            reachable, reason, found = (True, "unverified", None) if monotonic else (False, "overhang", None)
        elif not monotonic:
            reachable, reason, found = False, "overhang", None
        else:
            others = [v for k, v in enumerate(valleys) if k != index]
            probe = _bridge_valleys(target, external, others)
            found = wedge_clearance_violation(probe, external, wedge, z_range=(z_lo, z_hi))
            reachable, reason = found is None, ("" if found is None else "tool_geometry")
        valley_points = [x for x, z in target if z_lo - 1e-9 <= z <= z_hi + 1e-9]
        deepest = (min(valley_points) if external else max(valley_points)) if valley_points else valley["x_rim"]
        regions.append({"z_front": z_hi, "z_back": z_lo, "kind": kind, "reachable": reachable,
                        "reason": reason, "x_rim": float(valley["x_rim"]), "x_bottom": float(deepest),
                        "violation": found})
    standing = [v for v, r in zip(valleys, regions) if not r["reachable"]]
    return _bridge_valleys(target, external, standing), regions


def undercut_standing_warning(region: Dict[str, object], tool_num: int) -> Dict[str, object]:
    """Meldung zu einem Hinterschnitt, der mit dem Schruppwerkzeug nicht
    geschruppt werden kann und stehen bleibt (Schluessel nach Grund,
    Parameter fuer den Katalogtext). Panel (checks) und G-Code nutzen sie."""
    return {"key": f"warning.undercut_left_standing_{region['reason']}",
            "params": {"tool": tool_num, "z_front": f"{float(region['z_front']):.3f}",
                       "z_back": f"{float(region['z_back']):.3f}"}}


def _operation_paths(params: Dict[str, object], contour_params: Dict[str, object]):
    """Pfade eines Abspanen-Steps wie in `generate_abspanen_gcode`:
    Schruppkontur (ohne Freistiche), Fertigkontur, Freistich-Punkte."""
    relief_mode = normalize_relief_mode(params.get("undercut_mode"))
    variants = build_contour_variants(contour_params)
    finish_path = variants["finish_points"] or []
    rough_contour_path = variants["rough_points"] or finish_path
    feature_path = variants["feature_points"] or []
    return rough_contour_path, finish_path or rough_contour_path, feature_path, relief_mode


def _tool_number(params: Dict[str, object]) -> int:
    try:
        return int(float(params.get("tool", 0) or 0))
    except (TypeError, ValueError):
        return 0


def roughed_target_for_operation(params: Dict[str, object], contour_params: Dict[str, object],
                                 tools: Dict[int, object]) -> Tuple[Optional[List[Point]], List[Dict[str, object]]]:
    """Panel: Kontur, auf die ein Schrupp-Anteil schruppt (stehenbleibende
    Hinterschnitte ueberbrueckt; mit separatem Freistichschnitt inklusive
    Freistich), und die Bereichsbewertung - dieselbe Klassifikation wie die
    Erzeugung. (None, []) fuer reine Schlichtsteps bzw. wenn die Erzeugung
    den Hinterschnitt ohnehin ablehnt."""
    if resolve_enum_index(params.get("mode", 0), PARTING_MODE_INDEX, default=0) not in (0, 2):
        return None, []
    external = not is_internal_side(params.get("side", 0))
    rough_contour_path, finish_path, feature_path, relief_mode = _operation_paths(params, contour_params)
    if not rough_contour_path:
        return None, []
    relief_full = relief_mode == "full" and bool(feature_path)
    if not bool(params.get("allow_undercut", False)) and _roughing_undercut(rough_contour_path, external) is not None:
        return None, []
    target, regions = classify_roughing_undercuts(
        rough_contour_path, finish_path, external=external, relief_full=relief_full,
        wedge=insert_wedge((tools or {}).get(_tool_number(params))), unverified_ok=True,
    )
    if relief_mode == "separate" and feature_path:
        target = list(finish_path)  # der separate Durchgang raeumt die Freistiche
    return target, regions


def standing_undercut_warnings(params: Dict[str, object], contour_params: Dict[str, object],
                               tools: Dict[int, object]) -> List[Dict[str, object]]:
    """Panel (checks.validate_program_setup): Hinterschnitte, die ein
    Schrupp-Anteil mit seinem Werkzeug nicht schruppen kann und stehen
    laesst - dieselben Pfade und dieselbe Klassifikation wie die Erzeugung
    (`classify_roughing_undercuts`), keine eigene Geometriepruefung.
    `contour_params` mit den zugeordneten Gewindefreistichen."""
    _target, regions = roughed_target_for_operation(params, contour_params, tools)
    tool_num = _tool_number(params)
    warnings = [undercut_standing_warning(region, tool_num) for region in regions if not region["reachable"]]
    # Unbekannte Werkzeuggeometrie: die Erzeugung schruppt den Hinterschnitt nur nach ausdruecklicher Freigabe.
    warnings.extend({"key": "warning.undercut_needs_confirmation",
                     "params": {"tool": tool_num, "z_front": f"{float(r['z_front']):.3f}",
                                "z_back": f"{float(r['z_back']):.3f}"}}
                    for r in regions if r["reason"] == "unverified")
    return warnings


def finished_target_for_operation(params: Dict[str, object], contour_params: Dict[str, object]) -> Optional[List[Point]]:
    """Panel: Kontur, die ein Schlicht-Anteil fertig schlichtet (fuer
    spaetere Schlichtsteps derselben Kontur/Seite, wie in der Erzeugung)."""
    if resolve_enum_index(params.get("mode", 0), PARTING_MODE_INDEX, default=0) not in (1, 2):
        return None
    rough_contour_path, finish_path, _feature_path, relief_mode = _operation_paths(params, contour_params)
    points = rough_contour_path if relief_mode == "ignore" else finish_path
    return list(points) if points else None


def operation_machines_relief(params: Dict[str, object], contour_params: Dict[str, object],
                              tools: Dict[int, object], z_range: Tuple[float, float]) -> bool:
    """Stellt dieser Abspanen-Step den (Gewinde-)Freistich im Z-Bereich
    z_range tatsaechlich her? Massgeblich ist, worauf sein Schrupp-Anteil
    schruppt bzw. was sein Schlicht-Anteil schlichtet - dieselben Ziele wie
    in der Erzeugung (roughed_/finished_target_for_operation). Der Freistich
    ist hergestellt, wenn eines davon dort tiefer liegt als die Kontur ohne
    Freistich (2026-10-05: "Ignorieren", "Nur Schlichten" in einem reinen
    Schruppstep oder ein nicht erreichbarer "Voll in Kontur"-Freistich ohne
    Schlicht-Anteil stellen ihn nicht her)."""
    external = not is_internal_side(params.get("side", 0))
    rough_contour_path, _finish_path, _feature_path, _relief_mode = _operation_paths(params, contour_params)
    rough_target, _regions = roughed_target_for_operation(params, contour_params, tools)
    targets = [target for target in (rough_target, finished_target_for_operation(params, contour_params)) if target]
    lo, hi = sorted(float(value) for value in z_range)
    for target in targets:
        for z_lo, z_hi in _deeper_regions(rough_contour_path, target, external):
            if min(z_hi, hi) - max(z_lo, lo) > 1e-6:
                return True
    return False


def finish_undercut_warnings(params: Dict[str, object], contour_params: Dict[str, object],
                             tools: Dict[int, object], roughed: List[List[Point]]) -> List[Dict[str, object]]:
    """Panel: vorab, was die Erzeugung eines Schlicht-Anteils ablehnen wird -
    nicht geschruppte Bereiche (gegen die Schruppziele `roughed` der
    vorangehenden Schrupp-Steps derselben Kontur/Seite) ohne Option, ohne
    Werkzeugwinkel bzw. mit nicht passender Platte; ohne Schruppstep ein
    Hinterschnitt mit unbekanntem Materialstand. Gleiche Funktionen und
    Katalogtexte wie die Erzeugung; der genaue Materialstand (Strecken)
    folgt dort."""
    if resolve_enum_index(params.get("mode", 0), PARTING_MODE_INDEX, default=0) not in (1, 2):
        return []
    external = not is_internal_side(params.get("side", 0))
    rough_contour_path, finish_path, feature_path, relief_mode = _operation_paths(params, contour_params)
    finish_points = rough_contour_path if relief_mode == "ignore" else finish_path
    if not finish_points:
        return []
    tool_num = _tool_number(params)
    wedge = insert_wedge((tools or {}).get(tool_num))
    if not roughed:
        if relief_mode == "separate" and feature_path:
            finish_points = rough_contour_path
        valleys = _undercut_valleys(finish_points, external)
        return [{"key": "message.abspanen.finish_undercut_material_unknown", "params": {
            "z_front": f"{max(v['z_front'], v['z_back']):.3f}", "z_back": f"{min(v['z_front'], v['z_back']):.3f}",
            "x_material": f"{float(v['x_rim']):.3f}",
            "x_finish": f"{_extreme_x(finish_points, v, external):.3f}"}} for v in valleys[:1]]
    regions: Optional[List[Tuple[float, float]]] = None
    for base in roughed:
        found = _deeper_regions(base, finish_points, external)
        regions = found if regions is None else [
            (max(a, c), min(b, d)) for a, b in regions for c, d in found if min(b, d) - max(a, c) > 1e-9]
    if not regions:
        return []
    z_back, z_front = regions[0]
    finish_xs = [x for x, z in finish_points if z_back - 1e-9 <= z <= z_front + 1e-9]
    base_x = _profile_x_at(roughed[-1], (z_back + z_front) / 2.0)
    info = {"z_front": f"{z_front:.3f}", "z_back": f"{z_back:.3f}",
            "x_material": f"{float(base_x if base_x is not None else 0.0):.3f}",
            "x_finish": f"{(min(finish_xs) if external else max(finish_xs)) if finish_xs else 0.0:.3f}"}
    if not bool(params.get("allow_undercut", False)):
        return [{"key": "message.abspanen.finish_material_not_roughed", "params": info}]
    if wedge is None:
        return [{"key": "message.abspanen.preclear_needs_tool_angles", "params": dict(info, tool=tool_num)}]
    for lo, hi in regions:
        found = wedge_clearance_violation(finish_points, external, wedge, z_range=(lo, hi))
        if found is not None:
            return [{"key": _preclear_fit_key(found), "params": dict(
                info, z_front=f"{hi:.3f}", z_back=f"{lo:.3f}", tool=tool_num, x=f"{found['x']:.3f}",
                z=f"{found['z']:.3f}", needed=f"{abs(found['needed']):.3f}",
                available=f"{abs(found['available']):.3f}")}]
    return []


def _extreme_x(points: List[Point], valley: Dict[str, object], external: bool) -> float:
    lo, hi = sorted((float(valley["z_front"]), float(valley["z_back"])))
    xs = [x for x, z in points if lo - 1e-9 <= z <= hi + 1e-9]
    if not xs:
        return float(valley["x_rim"])
    return min(xs) if external else max(xs)


def _preclear_fit_key(found: Dict[str, float]) -> str:
    """Seite der Kante (2026-10-07): vorn (Kante zur +Z-Seite, Kontur davor)
    braucht mindestens `needed`; hinten (Kante zur -Z-Seite) darf hoechstens
    `needed` haben - ein gemeinsamer Text "noetig/vorhanden" las sich dort,
    als waere die Bedingung erfuellt (z. B. noetig 116,9, vorhanden 117,5)."""
    return ("message.abspanen.preclear_tool_does_not_fit" if found.get("side", 0.0) == 0.0
            else "message.abspanen.preclear_tool_does_not_fit_back")


def _reject_tool_clearance(points: List[Point], external: bool, wedge: Tuple[float, float], tool_num: int,
                           settings: Optional[Dict[str, object]] = None) -> None:
    """Bekannte Plattenkante gegen die Schlichtkontur - 19J: bestaetigungspflichtige Werkzeugwarnung."""
    found = wedge_clearance_violation(points, external, wedge)
    if found is not None:
        key = ("message.abspanen.tool_clearance_front" if found["side"] == 0.0
               else "message.abspanen.tool_clearance_back")
        gate_unverified(settings, key, tool=tool_num, skipped=("insert_body_clearance",), reason=REASON_CONFLICT,
                        x=found["x"], z=found["z"], needed=abs(found["needed"]), available=abs(found["available"]))


def _external_shadowed_finish_ends(path: List[Point]) -> Dict[str, Dict[str, float]]:
    """LES-056: der Aussen-Schlicht-An-/Rueckzug laeuft normal axial von bzw.
    nach vorn. Liegt Anfangs- oder Endpunkt der Schlichtkontur (in
    Fahrtrichtung) unter einem groesseren Durchmesser weiter vorn, ginge dieser
    Eilgang durch das Fertigteil (rs274-Nachweis). Ergebnis: "start"/"end" mit
    x, z, x_front. Innen zieht LES radial vor axial zurueck - dort nicht noetig."""
    points = [(float(x), float(z)) for x, z in (path or [])]
    found: Dict[str, Dict[str, float]] = {}
    if len(points) < 2:
        return found
    tol = 1e-3
    for name, (px, pz) in (("start", points[0]), ("end", points[-1])):
        front_max = max((x for x, z in points if z > pz + tol), default=None)
        if front_max is not None and px < front_max - tol:
            found[name] = {"x": px, "z": pz, "x_front": front_max}
    return found


def _reject_external_shadowed_finish_end(path: List[Point]) -> None:
    for name, info in _external_shadowed_finish_ends(path).items():
        raise LocalizedValueError(f"message.abspanen.finish_{name}_shadowed", **info)


# --- Vorraeumen beim Schlichten (2026-10-01) ---------------------------------
# Befund realer Panel-Fall (M30 mit DIN-76-Freistich): der Schruppstep liess
# den Freistich stehen, der Schlichtschnitt fuhr ihn in voller Tiefe (2,5 mm
# radial in einem Zug). Jetzt: Materialstand nach dem Schruppen aus den
# tatsaechlich ausgegebenen Schruppbewegungen; wo die Schlichtkontur tiefer
# liegt als die geschruppte Kontur, raeumt das Schlichtwerkzeug in begrenzten
# Zustellungen bis aufs Schlichtaufmass vor - oder der Step wird abgelehnt.

# Ab dieser Differenz (Durchmesser) liegt die Schlichtkontur tiefer als die
# geschruppte Kontur; darunter nur Rundungsrauschen der Konturpunkte.
PRECLEAR_TOLERANCE = 0.01


def _feed_segments(lines: List[str]) -> List[Tuple[Point, Point]]:
    """Vorschubstrecken (G1, G2/G3) einer eigenen Ausgabe in
    Programmreihenfolge (Teilmenge von `_motion_segments`)."""
    return [(a, b) for kind, a, b in _motion_segments(lines) if kind == "feed"]


def _motion_segments(lines: List[str], start: Optional[Point] = None, *,
                     with_end: bool = False):
    """Bewegungen ("rapid" G0, "feed" G1/G2/G3) einer eigenen Ausgabe in
    Programmreihenfolge, ab `start` (sonst ab der ersten bekannten Position);
    mit `with_end` zusaetzlich die Endposition (None, falls unbekannt).
    Eilgaenge fuehren nur die Position mit; G53 (Maschinenkoordinaten,
    Werkzeugwechsel) macht sie unbekannt. Subroutinen-Definitionen (Kontur
    fuer G71/G72) sind keine Bewegungen an dieser Stelle; Zyklen liefern keine
    Einzelbewegungen - dafuer `_record_roughed_material`. G2/G3 (2026-10-05)
    gehen als Polygon des wahren Bogens ein (dieselbe Zerlegung wie die
    Konturpunkte); bis dahin blieb die Position am Bogenanfang stehen und die
    naechste G1-Strecke begann dort - eine nie gefahrene Gerade."""
    segments: List[Tuple[str, Point, Point]] = []
    x: Optional[float] = None if start is None else float(start[0])
    z: Optional[float] = None if start is None else float(start[1])
    in_sub = False
    for raw in lines:
        line = raw.split("(", 1)[0].strip()
        if re.match(r"o\d+\s+sub\b", line, re.IGNORECASE):
            in_sub = True
            continue
        if re.match(r"o\d+\s+endsub\b", line, re.IGNORECASE):
            in_sub = False
            continue
        if in_sub:
            continue
        if "G53" in line:
            x = z = None
            continue
        motion = re.match(r"G([0123])(?!\d)", line)
        if not motion:
            continue
        words = {axis: float(value) for axis, value in re.findall(r"([XZIK])(-?\d+(?:\.\d+)?)", line)}
        nx = words.get("X", x)
        nz = words.get("Z", z)
        if motion.group(1) in "23":
            if None not in (x, z, nx, nz):
                # I ist im Radiusmass (siehe _emit_finish_primitives), K in Z.
                center = (x + 2.0 * words.get("I", 0.0), z + words.get("K", 0.0))
                previous = (x, z)
                for point in _tessellate_arc((x, z), (nx, nz), center, motion.group(1) == "3"):
                    if math.dist(previous, point) > 1e-9:
                        segments.append(("feed", previous, point))
                    previous = point
            x, z = nx, nz
            continue
        if None not in (x, z, nx, nz) and (abs(nx - x) > 1e-9 or abs(nz - z) > 1e-9):
            segments.append(("feed" if motion.group(1) == "1" else "rapid", (x, z), (nx, nz)))
        x, z = nx, nz
    if with_end:
        return segments, ((x, z) if x is not None and z is not None else None)
    return segments


def merge_material_cuts(cuts: List[Tuple[Point, Point]]) -> List[Tuple[Point, Point]]:
    """Abgeschlossene Materialstrecken ohne kuenstliche Segmentierung
    (2026-10-07): der Materialstand ist eine Mengenaussage - eine durch
    Spanbruch (G1-Stuecke mit G4 dazwischen, ohne Rueckzug) zerlegte Bahn
    raeumt dasselbe ab wie die durchgehende. Zusammengefasst werden nur zwei
    UNMITTELBAR aufeinanderfolgende Strecken, die exakt am selben Punkt
    aneinanderstossen, exakt achsparallel auf derselben Linie liegen (gleiches
    X bzw. gleiches Z, ohne Toleranz) und in dieselbe Richtung laufen. Lucken,
    Richtungswechsel, schraege Strecken und alles andere bleiben unveraendert.
    Nicht fuer die Bewegungsfolge (`_motion_segments`,
    `internal_motion_through_material`): dort zaehlt die Reihenfolge."""
    merged: List[Tuple[Point, Point]] = []
    for segment in cuts:
        a, b = segment
        if merged:
            p, q = merged[-1]
            if q[0] == a[0] and q[1] == a[1]:
                axial = p[0] == q[0] == a[0] == b[0] and p[1] != q[1] and a[1] != b[1]
                radial = p[1] == q[1] == a[1] == b[1] and p[0] != q[0] and a[0] != b[0]
                if axial and (q[1] - p[1] > 0) == (b[1] - a[1] > 0):
                    merged[-1] = (p, b)
                    continue
                if radial and (q[0] - p[0] > 0) == (b[0] - a[0] > 0):
                    merged[-1] = (p, b)
                    continue
        merged.append(segment)
    return merged


def _radial_pass_bands(cuts: List[Tuple[Point, Point]], external: bool,
                       front_z: Optional[float]) -> List[Tuple[Point, Point]]:
    """Ausgeschriebenes Planschruppen: ein radialer Zug auf der Ebene z (aussen nach innen, innen nach aussen) raeumt
    das Band zwischen der vorigen Ebene (bzw. der Rohteilstirn) und z bis zu seinem Enddurchmesser - als Strecke mit
    Z-Ausdehnung fuer das Materialmodell. Sicher, weil ein Zug nie unterhalb der vorhandenen Oberflaeche beginnt (das
    waere ein Eilgang ins Material und wird vorher abgelehnt)."""
    planes: Dict[float, float] = {}
    for (x0, z0), (x1, z1) in cuts:
        if abs(z1 - z0) > 1e-9 or abs(x1 - x0) <= 1e-9:
            continue
        if (x1 < x0) != external:
            continue
        end = min(x0, x1) if external else max(x0, x1)
        key = round(z0, 9)
        planes[key] = end if key not in planes else (min(planes[key], end) if external else max(planes[key], end))
    bands: List[Tuple[Point, Point]] = []
    previous = front_z
    for z in sorted(planes, reverse=True):
        if previous is not None and previous > z + 1e-9:
            bands.append(((planes[z], previous), (planes[z], z)))
        previous = z
    return bands


def _record_roughed_material(settings: Dict[str, object], key: Tuple[str, bool], *, base: List[Point],
                             cuts: List[Tuple[Point, Point]], allow: Tuple[float, float]) -> Dict[str, object]:
    """Materialstand nach dem Schruppen fuer spaetere Schlichtschnitte
    derselben Kontur/Seite: `base` ist die Kontur, auf die geschruppt wurde
    (ohne Aufmass; mit Freistich nur, wenn er mitgeschruppt wurde), `cuts`
    die tatsaechlichen Vorschubstrecken, `allow` das Schlichtaufmass X/Z."""
    record = {"base": [(float(x), float(z)) for x, z in base], "cuts": merge_material_cuts(list(cuts)), "allow": allow}
    settings.setdefault("_roughed_material", {}).setdefault(key, []).append(record)
    return record


def _profile_x_at(path: List[Point], z: float) -> Optional[float]:
    """X der Kontur bei z (erstes Segment mit Z-Ausdehnung; Kontur in Z
    monoton). None ausserhalb."""
    for (x0, z0), (x1, z1) in zip(path, path[1:]):
        if abs(z1 - z0) <= 1e-9:
            continue
        if min(z0, z1) - 1e-9 <= z <= max(z0, z1) + 1e-9:
            return x0 + (x1 - x0) * (z - z0) / (z1 - z0)
    return None


def _faces_away_from_z_plus(points: List[Point], external: bool) -> bool:
    """True, wenn die (vorn -> hinten geordnete) Kontur eine Wand bzw. Flanke
    hat, deren stehenbleibendes Material auf der +Z-Seite liegt: aussen faellt
    der Durchmesser nach hinten, innen waechst er (Hinterschnitt-Vorderwand)."""
    sign = 1.0 if external else -1.0
    return any(sign * (x1 - x0) < -1e-9 for (x0, _), (x1, _) in zip(points, points[1:]))


def _allowance_path(path: List[Point], allow_x: float, allow_z: float, external: bool) -> List[Point]:
    """Kontur plus Schlichtaufmass (Praxis-Audit 2026-10-04): das Material,
    das stehen bleibt, ist das Teil erweitert um das Aufmass-Rechteck
    (X-Aufmass radial nach aussen bzw. innen, Z-Aufmass nach beiden Seiten).
    Seine Grenze ist an jeder Stelle z der groesste (aussen) bzw. kleinste
    (innen) Konturdurchmesser im Fenster z +/- Z-Aufmass, plus X-Aufmass - an
    Waenden mit Material auf der -Z-Seite liegt das Aufmass also vor der Wand
    (+Z), an Waenden mit Material auf der +Z-Seite dahinter (-Z). Bisher wurde
    die Kontur pauschal um +Z verschoben; an der zweiten Art Wand lag das Ziel
    damit jenseits der Fertigkontur. Ohne solche Wand (Regelfall) ist das
    Ergebnis exakt die bisherige Verschiebung (Punktfolge unveraendert). Der
    Z-Bereich bleibt der der Verschiebung (Konturanfang/-ende + Z-Aufmass).
    Bogen gehen als Polygonzug ein (die Kontur liegt hier bereits abgetastet
    vor)."""
    sign = 1.0 if external else -1.0
    shifted = [(x + sign * allow_x, z + allow_z) for x, z in path]
    ordered = _front_to_back(path)
    if allow_z <= 1e-12 or len(ordered) < 2 or not _faces_away_from_z_plus(ordered, external):
        return shifted
    # Hoehenwerte so, dass "mehr Material" immer groesser ist (innen gespiegelt).
    pts = [(sign * x, z) for x, z in ordered]
    segments: List[Tuple[float, float, float, float]] = []   # (z_vorn, x_vorn, z_hinten, x_hinten)
    for (x0, z0), (x1, z1) in zip(pts, pts[1:]):
        if abs(z0 - z1) > 1e-12:
            for offset in (allow_z, -allow_z):
                segments.append((z0 + offset, x0, z1 + offset, x1))
    for x, z in pts:
        segments.append((z + allow_z, x, z - allow_z, x))

    def x_on(segment: Tuple[float, float, float, float], z: float) -> float:
        za, xa, zb, xb = segment
        return xa + (xb - xa) * (z - za) / (zb - za)

    breaks = {z for seg in segments for z in (seg[0], seg[2])}
    for i, a in enumerate(segments):
        for b in segments[i + 1:]:
            lo, hi = max(a[2], b[2]), min(a[0], b[0])
            if hi - lo <= 1e-12:
                continue
            da0, da1 = x_on(a, hi) - x_on(b, hi), x_on(a, lo) - x_on(b, lo)
            if da0 * da1 < 0.0:
                breaks.add(hi + (lo - hi) * da0 / (da0 - da1))
    z_front, z_back = ordered[0][1] + allow_z, ordered[-1][1] + allow_z

    def envelope(z: float, from_front: bool) -> Optional[float]:
        values = [x_on(seg, z) for seg in segments
                  if (seg[2] - 1e-12 <= z < seg[0] - 1e-12 if from_front else seg[2] + 1e-12 < z <= seg[0] + 1e-12)]
        return max(values) if values else None

    result: List[Point] = []
    for z in sorted((z for z in breaks if z_back - 1e-9 <= z <= z_front + 1e-9), reverse=True):
        for value in (envelope(z, True), envelope(z, False)):
            if value is None:
                continue
            point = (sign * value + sign * allow_x, z)
            if not result or abs(result[-1][0] - point[0]) > 1e-9 or abs(result[-1][1] - point[1]) > 1e-9:
                result.append(point)
    if path and path[0][1] < path[-1][1]:
        result.reverse()       # Reihenfolge der Eingabe beibehalten
    return result


def _verify_emitted_relief_compensation(emitted: List[str], start: Tuple[float, float], tool_num: int,
                                        radius: float, comp_code: str, *, family: str = "relief_comp",
                                        entry_extension: bool = False, internal: bool = True,
                                        entry_air: int = 0) -> None:
    """Innen-Schlichtkontur mit aktiver Schneidenradiuskorrektur: die AUSGEGEBENEN Zeilen (Eintritt, Kontur, Abwahl,
    Rueckzug; gerundete Koordinaten) mit `radius_comp_check` nachrechnen; sonst Sperre mit konkreter Meldung. Ist die
    Bahn nicht sicher lesbar, wird ebenfalls gesperrt - nie stillschweigend unkorrigiert. Rechenmodell, kein
    Interpreternachweis. `family`: Meldungsschluessel "relief_comp" (Innenfreistich) bzw. "internal_comp" (Innen-
    schlichten ohne Freistich, seit 2026-10-15 dieselbe vollstaendige Pruefung)."""
    key = f"message.abspanen.{family}"
    try:
        # Abwahllaenge innen ohne Freistich: bestehende Regel (> 2r auf den ausgegebenen Werten), keine Zusatzmarge;
        # aussen keine Laengenregel (LinuxCNC hat keine), nur der geometrisch gepruefte Mittelpunktweg der Abwahl
        exit_margin = GEOMETRY_MARGIN_MM if family == "relief_comp" else (0.0 if internal else None)
        problem = check_emitted_compensation(emitted, start, radius, comp_code, internal=internal,
                                             exit_margin=exit_margin,
                                             entry_extension=entry_extension, entry_air=entry_air)
    except CompUnverifiable as exc:
        raise LocalizedValueError(f"{key}_unverifiable", tool=tool_num, code=comp_code, line=exc.line) from exc
    if problem is None:
        return
    common = dict(tool=tool_num, code=comp_code, radius=radius, d=2.0 * radius, x=problem.x, z=problem.z)
    if problem.kind == KIND_SIDE:
        raise LocalizedValueError(f"{key}_wrong_side", **common)
    # Einordnung bis in die Meldung: geometrisch unmoeglich / Rundungsgrenze / nur Sicherheitsreserve
    suffix = "" if problem.basis == BASIS_GEOMETRY else ("_rounding" if problem.basis == BASIS_ROUNDING else "_reserve")
    if problem.kind == KIND_ARC_TOO_SMALL:
        raise LocalizedValueError(f"{key}_arc_too_small{suffix}", **common,
                                  arc_radius=problem.have, needed=problem.need, offset=problem.have - radius)
    if problem.kind == KIND_REVERSAL:
        raise LocalizedValueError(f"{key}_reversal", **common)
    if problem.kind == KIND_ENTRY_GOUGE:
        raise LocalizedValueError(f"{key}_entry_gouge", **common, distance=problem.have,
                                  overcut=radius - problem.have)
    if problem.kind == KIND_EXIT_GOUGE:
        raise LocalizedValueError(f"{key}_exit_gouge", **common, distance=problem.have,
                                  overcut=radius - problem.have)
    if problem.kind in (KIND_ENTRY, KIND_EXIT):
        raise LocalizedValueError(f"{key}_{'entry' if problem.kind == KIND_ENTRY else 'exit'}", **common,
                                  length=problem.have, needed=problem.need)
    consumed = problem.need - RESERVE_REMAINING_MM           # need = Verbrauch + Reserve (reserve=True)
    raise LocalizedValueError(f"{key}_segment_consumed{suffix}", **common,
                              length=problem.have, consumed=consumed, remaining=problem.have - consumed,
                              minimum=RESERVE_REMAINING_MM)


EDGE_DEVIATION_LIMIT_MM = 0.0005     # halbe Ausgabeaufloesung: darunter ist eine Kantenabweichung nicht darstellbar


def _edge_adjustment_notes(lines: List[str], variants: Dict[str, object], internal: bool, lang) -> None:
    """Kantenradien, die `build_contour_variants` nicht wie angegeben erzeugen konnte (2026-10-17): Segment zu kurz
    (auch gemeinsam mit einer Nachbarkante) oder Bogen nach Ausgaberundung ungueltig (rs274 "Zero-radius arc").
    Materialseite aus der Umlaufrichtung des Fertigteils (aussen bis zur Achse, innen bis ueber die Kontur):
    - konvexe Kante (Radius bricht eine Werkstueckecke): kleinerer Radius bzw. scharfe Ecke laesst nur Restmaterial
      stehen - Ausgabe mit Hinweis;
    - konkave Kante (Kehle): kleinerer Radius bzw. scharfe Ecke truege Material der Sollkontur ab - Sperre, ausser
      die Abweichung bleibt unter der halben Ausgabeaufloesung (z. B. 0,999 statt 1 am voll genutzten Segment)."""
    adjustments = variants.get("edge_adjustments") or []
    points = variants.get("finish_points") or []
    if not adjustments or len(points) < 2:
        return
    closing_x = max(x for x, _ in points) + 10.0 if internal else 0.0
    polygon = list(points) + [(closing_x, points[-1][1]), (closing_x, points[0][1])]
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(polygon, polygon[1:] + polygon[:1]))
    material_sign = 1.0 if area > 0.0 else -1.0
    for item in adjustments:
        requested = float(item["requested"])
        applied = float(item["applied"])
        if item.get("kind") == "chamfer":
            # Fase (2026-10-18): auf das Segment gekuerzt. Kante (konvex): Hinweis, es bleibt nur Material stehen.
            # Kehlfase (konkav): eine kuerzere Fase truege Material der Sollkontur ab - Sperre wie bei Kehlradien,
            # ausser die Aenderung bleibt unter der halben Ausgabeaufloesung.
            if requested - applied > EDGE_DEVIATION_LIMIT_MM and float(item["turn"]) * material_sign <= 0.0:
                raise LocalizedValueError("message.contour.edge_chamfer_too_large", row=int(item["index"]) + 1,
                                          x=f"{float(item['x']):.3f}", z=f"{float(item['z']):.3f}",
                                          requested=f"{requested:.3f}", applied=f"{applied:.3f}",
                                          maximum=f"{float(item['max']):.3f}")
            if requested - applied > EDGE_DEVIATION_LIMIT_MM:
                lines.append("(WARN: " + gcode_comment(
                    "gcode.comment.edge_chamfer_reduced", lang, x=f"{float(item['x']):.3f}",
                    z=f"{float(item['z']):.3f}", requested=f"{requested:.3f}", applied=f"{applied:.3f}",
                    row=int(item["index"]) + 1) + ")")
            continue
        attempted = float(item.get("arc_radius", applied))
        bulge = 1.0 / math.sin(float(item["angle"]) / 2.0) - 1.0
        convex = float(item["turn"]) * material_sign > 0.0
        common = dict(x=f"{float(item['x']):.3f}", z=f"{float(item['z']):.3f}", requested=f"{requested:.3f}",
                      row=int(item["index"]) + 1)
        deviation = (requested - applied) * bulge
        if applied > 0.0 and deviation <= EDGE_DEVIATION_LIMIT_MM:
            continue        # z. B. Faktor 0,999 am voll genutzten Segment: in der Ausgabe nicht unterscheidbar
        if convex:
            if item["reason"] == "reduced":
                text = gcode_comment("gcode.comment.edge_radius_reduced", lang, applied=f"{applied:.3f}", **common)
            else:
                text = gcode_comment("gcode.comment.edge_radius_sharp", lang, residual=f"{attempted * bulge:.4f}",
                                     **common)
            lines.append("(WARN: " + text + ")")
            continue
        if deviation <= EDGE_DEVIATION_LIMIT_MM:
            lines.append("(WARN: " + gcode_comment("gcode.comment.edge_radius_within_resolution", lang,
                                                   applied=f"{applied:.3f}", deviation=f"{deviation:.4f}",
                                                   **common) + ")")
            continue
        if item["reason"] == "reduced":
            raise LocalizedValueError("message.contour.edge_radius_too_large", maximum=f"{float(item['max']):.3f}",
                                      deviation=f"{deviation:.3f}", **common)
        raise LocalizedValueError("message.contour.edge_radius_not_representable", radius=f"{attempted:.4f}",
                                  deviation=f"{deviation:.3f}", **common)


def _reachable_fillets(lines: List[str], primitives: Sequence[Dict[str, object]], exit_line_index: Optional[int],
                       compensation_command: Optional[str], tool_info: Optional[Dict[str, object]],
                       lang: Optional[str], external: bool = False) -> List[Dict[str, object]]:
    """Korrigierte Schlichtkontur (innen 2026-10-15, aussen 2026-10-16): konkave Boegen, die der Schneidenradius nicht
    ausarbeiten kann (R <= r), durch die erreichbare Ersatzkehle ersetzen (`reachable_concave_fillets`) und das
    Restmaterial im G-Code vermerken. Keine Kollision, kein Abbruch: das Werkzeug entfernt nichts von der Sollkontur.
    Ohne aktive Innenkorrektur unveraendert."""
    if exit_line_index is None or not compensation_command or not tool_info:
        return list(primitives)
    radius = float(tool_info.get("radius_mm") or 0.0)
    reachable, residuals = reachable_concave_fillets(primitives, radius, compensation_command.startswith("G41"))
    key = "gcode.comment.external_corner_residual" if external else "gcode.comment.internal_corner_residual"
    for item in residuals:
        lines.append("(WARN: " + gcode_comment(
            key, lang, x=f"{item['x']:.3f}", z=f"{item['z']:.3f}",
            radius_nominal=f"{item['radius_nominal']:.3f}", radius_tool=f"{radius:.3f}",
            radius_reached=f"{item['radius_reached']:.3f}", residual=f"{item['residual']:.3f}") + ")")
    return reachable


def _comp_entry_z(entry_x: float, entry_z: float, finish_points: Sequence[Point], radius: float,
                  compensation_command: str, extension: bool = False) -> float:
    """Steuerpunkt-Z des Eintritts (Anfahrt auf XRI, G41.1/G42.1, Gerade zum Konturanfang) einer korrigierten Innen-
    Schlichtkontur (2026-10-15, Spiegelbild von `_comp_exit_cancel_z`). Lokaler Befund: rueckwaerts an einer Endwand
    lag der Mittelpunkt bei Q1/Q4/Q5/Q6/Q8 am Eintrittsstart auf bzw. hinter der Wand (bis 0,48 mm Ueberabtrag).
    Der bisherige Start bleibt, wenn der Kreis frei bleibt (`entry_overcut_mm`); sonst Z so, dass der Mittelpunkt in
    der Hoehe des korrigierten Konturanfangs (Anfang + r*Normale) bleibt: Z_Mittelpunkt - Versatz(Q). Ist auch das
    nicht frei, bleibt der bisherige Start - die Endpruefung sperrt (`entry_gouge`)."""
    pts = [p for i, p in enumerate(finish_points or []) if i == 0 or math.dist(p, finish_points[i - 1]) > 1e-9]
    if radius <= 1e-9 or len(pts) < 2:
        return entry_z
    code = compensation_command.split()[0].upper()
    match = re.search(r"\bL\s*(\d+)", compensation_command)
    orientation = int(match.group(1)) if match else 0
    contour = [{"type": "line", "p1": a, "p2": b} for a, b in zip(pts, pts[1:])]
    (x0, z0), (x1, z1) = pts[0], pts[1]
    t = ((x1 - x0) / 2.0, z1 - z0)
    length = math.hypot(*t)
    n = (t[1] / length, -t[0] / length)                 # links von der Fahrtrichtung (G41.1), (Radius, Z)
    if not code.startswith("G41"):
        n = (-n[0], -n[1])
    candidate = float(f"{z0 + radius * n[1] - _centre_offset(radius, orientation)[1]:.3f}")
    for z in (entry_z, candidate):
        entry = {"type": "line", "p1": (entry_x, z), "p2": (x0, z0)}
        if entry_overcut_mm([entry] + contour, radius, code, orientation, extension) <= exit_overcut_limit_mm():
            return z
    return entry_z


def _comp_exit_cancel_z(comp_lines: List[str], start: Tuple[float, float], retract_x: float, end_z: float,
                          cancel_z: float, radius: float) -> float:
    """Steuerpunkt-Z des Abwahlwegs (G40, danach G1 auf XRI) bei aktiver Radiuskorrektur einer Innen-Schlicht-
    kontur (2026-10-15, Innenfreistich und jede andere korrigierte Innenkontur). Der bisherige Weg bleibt, wenn der
    Schneidenkreis dabei nachweislich ausserhalb der Kontur und ihrer Verlaengerung bleibt (`exit_overcut_mm`). Sonst: Z so, dass der Mittelpunkt in der Hoehe bleibt, die er
    am Ende des letzten korrigierten Satzes hat (Z_Mittelpunkt - Versatz(Q)) - der Kreis faehrt dann parallel zur
    Endwand im Abstand r ab, statt (Befund fg008: Q1, Steuerpunkt auf der End-Z) den Mittelpunkt um r hinter die
    Wand zu legen. Ist auch das nicht frei, bleibt der bisherige Weg: die Endpruefung sperrt dann hart."""
    candidates = [cancel_z]
    try:
        _cr, centre_z, orientation = compensated_end_centre(comp_lines, start, radius)
        candidates.append(float(f"{centre_z - _centre_offset(radius, orientation)[1]:.3f}"))
    except CompUnverifiable:
        return cancel_z
    for candidate in candidates:
        exit_line = (f"G1 X{retract_x:.3f} Z{candidate:.3f}" if abs(candidate - end_z) > 1e-9
                     else f"G1 X{retract_x:.3f}")
        try:
            if exit_overcut_mm(list(comp_lines) + ["G40", exit_line], start, radius) <= exit_overcut_limit_mm():
                return candidate
        except CompUnverifiable:
            return cancel_z
    return cancel_z


def _internal_end_lead_out(finish_points: List[Point], end_x: float, end_z: float, retract_x: float,
                           settings: Optional[Dict[str, object]], stock_x: float, radius: float,
                           compensation_command: str) -> Optional[Tuple[float, float]]:
    """Innen-Konturende (Praxis-Audit 2026-10-04): endet die korrigierte
    Innenkontur mit Z-Ausdehnung, steht der Schneidenmittelpunkt am Ende auf
    der End-Z - der Kreis reicht r ueber das Konturende hinaus. Steht dort laut
    Materialstand (Rohr XI, Bohren, Innen-Schruppen/-Schlichten) noch Material
    innerhalb des Kreises, wird mit aktiver Korrektur ein Planstueck radial
    nach innen in der Ebene des Konturendes gefahren (konkave Ecke: der Kreis
    legt sich an die Ebene, nicht mehr darueber hinaus) und erst danach
    abgewaehlt; die Abwahl fuehrt den Kreis in derselben Ebene auf XRI.
    Ergebnis: (X am Ende des Planstuecks, Steuerpunkt-Z der Abwahl) oder None
    (kein Material im Kreis bzw. Kontur endet bereits plan). Reicht der
    radiale Weg bis XRI nicht fuer Planstueck (> r) und Abwahl (> 2r):
    Ablehnung statt Ueberlauf."""
    pts = [p for i, p in enumerate(finish_points or []) if i == 0 or math.dist(p, finish_points[i - 1]) > 1e-9]
    if radius <= 1e-9 or len(pts) < 2:
        return None
    (x0, z0), (x1, z1) = pts[-2], pts[-1]
    if abs(z1 - z0) <= 1e-9:
        return None                           # endet plan: Kreis liegt an der Ebene
    travel = 1.0 if z1 > z0 else -1.0
    material = known_material_x(settings, end_z + travel * 0.05, False, stock_x)
    if material is None or material >= end_x - 1e-6:
        return None                           # hinter dem Ende frei (Bohrung >= Kontur-Ø)
    available = (end_x - retract_x) / 2.0 - 3.0 * radius
    if available <= 1e-6:
        raise LocalizedValueError("message.abspanen.internal_end_no_room", z=end_z, x_end=end_x,
                                  x_material=material, xri=retract_x, radius=radius)
    face_x = end_x - 2.0 * (radius + available / 2.0)
    # Schneidenlage aus der Korrektur: Steuerpunkt-Z so, dass der Kreismittel-
    # punkt nach der Abwahl r vor der Ebene bleibt (LinuxCNC latheorigin).
    match = re.search(r"\bL\s*(\d+)", compensation_command or "")
    orientation = int(match.group(1)) if match else 0
    center_offset = radius if orientation in (2, 3, 7) else (-radius if orientation in (1, 4, 5) else 0.0)
    cancel_z = end_z - travel * radius - center_offset
    return float(f"{face_x:.3f}"), float(f"{cancel_z:.3f}")


def _material_x_at(cuts: List[Tuple[Point, Point]], z: float, external: bool, stock_x: float) -> float:
    """Materialoberflaeche bei z nach den Vorschubstrecken: aussen der
    kleinste, innen der groesste dort gefahrene Durchmesser; sonst Rohmass."""
    best = stock_x
    for (x0, z0), (x1, z1) in cuts:
        if abs(z1 - z0) <= 1e-9 or not (min(z0, z1) - 1e-9 <= z <= max(z0, z1) + 1e-9):
            continue
        x = x0 + (x1 - x0) * (z - z0) / (z1 - z0)
        best = min(best, x) if external else max(best, x)
    return best


def known_material_x(settings: Optional[Dict[str, object]], z: float, external: bool,
                     stock_x: float) -> Optional[float]:
    """Materialoberflaeche bei z nach dem bekannten Materialstand dieser Seite
    (Praxis-Audit 2026-10-02, F2/F3): Rohteil, abzueglich aller bisher
    erfassten Strecken (Schruppen, Vorraeumen, Schlichten, Einstiche) beliebiger
    Konturen. Ausserhalb des Rohteils (Z) None - dort steht kein Material.
    Nichts gilt als entfernt, was nicht aus vorherigen Steps hervorgeht."""
    settings = settings or {}
    za = float_or_none(settings.get("za"))
    zi = float_or_none(settings.get("zi"))
    if za is not None and zi is not None:
        lo, hi = sorted((za, zi))
        if not (lo - 1e-6 <= z <= hi + 1e-6):
            return None
    return _material_x_at(_known_cuts(settings, external), z, external, stock_x)


def material_beyond_intervals(settings: Optional[Dict[str, object]], external: bool, stock_x: float,
                              threshold_x: float, z_from: float, z_to: float,
                              tol: float = 1e-3) -> List[Tuple[float, float]]:
    """Exakt (ohne Abtastung, 2026-10-18): Z-Intervalle in [z_from, z_to], in denen der bekannte Materialstand
    ausserhalb von `threshold_x` liegt - aussen Materialoberflaeche > threshold_x + 2*tol (Durchmesser), innen
    < threshold_x - 2*tol. Grundlage wie `known_material_x`: Oberflaeche = Rohmass, begrenzt durch jede Vorschub-
    strecke, die z ueberdeckt (stueckweise linear). Material liegt dort ausserhalb, wo keine Strecke innerhalb der
    Schwelle liegt - das Komplement der (je Strecke linear berechneten) "geraeumten" Intervalle; schmale Bereiche
    zwischen Streckenenden werden so nicht uebersehen. Ausserhalb des Rohteils (za/zi) liegt kein Material."""
    settings = settings or {}
    lo, hi = sorted((float(z_from), float(z_to)))
    za = float_or_none(settings.get("za"))
    zi = float_or_none(settings.get("zi"))
    if za is not None and zi is not None:
        s_lo, s_hi = sorted((za, zi))
        lo, hi = max(lo, s_lo), min(hi, s_hi)
    if hi < lo:
        return []
    limit = float(threshold_x) + (2.0 * tol if external else -2.0 * tol)
    outside = (lambda x: x > limit) if external else (lambda x: x < limit)
    if not outside(float(stock_x)):
        return []
    cleared: List[Tuple[float, float]] = []
    for (x0, z0), (x1, z1) in _known_cuts(settings, external):
        if abs(z1 - z0) <= 1e-9:
            continue
        a, b = sorted((z0, z1))
        xa_, xb_ = (x0, x1) if z0 <= z1 else (x1, x0)
        if not outside(xa_) and not outside(xb_):
            cleared.append((a, b))
            continue
        if outside(xa_) and outside(xb_):
            continue
        z_cross = a + (b - a) * (limit - xa_) / (xb_ - xa_)
        cleared.append((a, z_cross) if not outside(xa_) else (z_cross, b))
    cleared.sort()
    result: List[Tuple[float, float]] = []
    cursor = lo
    for a, b in cleared:
        if b < cursor - 1e-9:
            continue
        if a > cursor + 1e-9:
            result.append((cursor, min(a, hi)))
        cursor = max(cursor, b)
        if cursor >= hi:
            break
    if cursor < hi - 1e-9:
        result.append((cursor, hi))
    return [(a, b) for a, b in result if b > a + 1e-9 and a < hi + 1e-9]


def material_profile_pieces(settings: Optional[Dict[str, object]], external: bool, stock_x: float,
                            z_from: float, z_to: float) -> List[Tuple[float, float, float, float]]:
    """Exakt (2026-10-18, 18H): die Materialoberflaeche wie `known_material_x` in [z_from, z_to] als lineare Stuecke
    (z0, x0, z1, x1), Z aufsteigend. Die Oberflaeche ist die Huelle (aussen kleinster, innen groesster Durchmesser)
    aus Rohmass und jeder Vorschubstrecke, die z ueberdeckt; zwischen allen Streckenenden und allen Schnittpunkten
    zweier Strecken ist dieselbe Strecke massgebend - die Stuecke sind deshalb exakt linear, nichts wird abgetastet.
    An Streckenenden darf die Oberflaeche springen (Stufe); die Stuecke sind dort offen. Ausserhalb des Rohteils
    (za/zi) kein Stueck - dort steht kein Material."""
    settings = settings or {}
    lo, hi = sorted((float(z_from), float(z_to)))
    za = float_or_none(settings.get("za"))
    zi = float_or_none(settings.get("zi"))
    if za is not None and zi is not None:
        s_lo, s_hi = sorted((za, zi))
        lo, hi = max(lo, s_lo), min(hi, s_hi)
    if hi <= lo + 1e-12:
        return []
    sign = 1.0 if external else -1.0
    # (z_a, z_b, x bei z_a, Steigung); das Rohmass gilt ueberall
    lines: List[Tuple[float, float, float, float]] = [(lo, hi, float(stock_x), 0.0)]
    for (x0, z0), (x1, z1) in _known_cuts(settings, external):
        if abs(z1 - z0) <= 1e-9:
            continue
        a, b = sorted((z0, z1))
        if b < lo - 1e-9 or a > hi + 1e-9:
            continue
        slope = (x1 - x0) / (z1 - z0)
        lines.append((a, b, x0 + slope * (a - z0), slope))
    marks = {lo, hi}
    for a, b, _x, _s in lines:
        marks.update(z for z in (a, b) if lo < z < hi)
    for i, (a1, b1, x1, s1) in enumerate(lines):
        for a2, b2, x2, s2 in lines[i + 1:]:
            if abs(s1 - s2) <= 1e-12:
                continue
            z = (x2 - s2 * a2 - x1 + s1 * a1) / (s1 - s2)
            if max(a1, a2, lo) < z < min(b1, b2, hi):
                marks.add(z)
    ordered = sorted(marks)
    pieces: List[Tuple[float, float, float, float]] = []
    for p, q in zip(ordered, ordered[1:]):
        if q - p <= 1e-12:
            continue
        mid = 0.5 * (p + q)
        a, _b, x, s = min((line for line in lines if line[0] - 1e-9 <= mid <= line[1] + 1e-9),
                          key=lambda line: sign * (line[2] + line[3] * (mid - line[0])))
        pieces.append((p, x + s * (p - a), q, x + s * (q - a)))
    return pieces


def _known_cuts(settings: Dict[str, object], external: bool) -> List[Tuple[Point, Point]]:
    """Alle erfassten Strecken einer Seite (Grundlage von `known_material_x`).
    Ein Datensatz mit "material_cuts" (Planen) gilt fuer den Materialstand
    nur mit diesen; "cuts" bleibt die Planebene (`_stock_front_z`)."""
    return [segment for key, records in (settings.get("_roughed_material") or {}).items()
            if len(key) > 1 and bool(key[1]) == bool(external)
            for record in records for segment in record.get("material_cuts", record.get("cuts", []))]


def _internal_free_depth(settings: Optional[Dict[str, object]], x: float, target_z: float) -> Optional[float]:
    """Tiefste Z-Lage (nicht tiefer als target_z), bis zu der der Durchmesser
    x laut Materialstand von der Stirn aus nachweislich frei ist (2026-10-07).
    None ohne bekannten Innen-Materialstand (dann wie bisher bis target_z);
    auf 0,001 nach vorn gerundet."""
    settings = settings or {}
    xi = float_or_none(settings.get("xi")) or 0.0
    if not (xi > 0.0 or any(len(key) > 1 and not key[1] for key in (settings.get("_roughed_material") or {}))):
        return None
    top = float_or_none(settings.get("za"))
    if top is None or target_z >= top:
        return None
    free = lambda z: proven_internal_rough_start_x(settings, (z, top), max(xi, 0.0)) >= x - 1e-6
    if free(target_z):
        return target_z
    lo, hi = target_z, top          # free(hi) gilt (ausserhalb des Teils)
    for _ in range(40):
        mid = (lo + hi) / 2.0
        lo, hi = (lo, mid) if free(mid) else (mid, hi)
    return math.ceil(hi * 1000.0 - 1e-6) / 1000.0


def proven_internal_rough_start_x(settings: Optional[Dict[str, object]], z_range: Tuple[float, float],
                                  stock_x: float) -> float:
    """Innen-Schruppstart (2026-10-05): der kleinste Durchmesser, bis zu dem
    der bekannte Materialstand (`known_material_x`) ueber den GANZEN Z-Bereich
    z_range nachweislich frei ist - nie kleiner als stock_x. Nur ein lokaler
    Startwert fuer die Schruppebenen; stock_x bleibt fuer alle Material- und
    Sicherheitsabfragen unveraendert.

    Ausgewertet wird zwischen allen Z-Endpunkten der erfassten Strecken: dort
    ist die Menge der ueberdeckenden Strecken konstant, jede ist linear und
    hat ihr Minimum an einem Intervallende. Je Intervall zaehlt die beste
    einzelne Strecke mit ihrem kleineren Endwert (untere Schranke, auch bei
    sich kreuzenden Kegeln), eine Stufe wird nie uebersprungen. Strecken ohne
    Z-Ausdehnung (radiale Planschnitte) beweisen nichts. Z ausserhalb des
    Rohteils steht nach `known_material_x` kein Material; liefert es im
    verbleibenden Bereich None oder bleibt kein Bereich, gilt stock_x."""
    settings = settings or {}
    lo, hi = sorted(float(z) for z in z_range)
    za = float_or_none(settings.get("za"))
    zi = float_or_none(settings.get("zi"))
    if za is not None and zi is not None:
        part_lo, part_hi = sorted((za, zi))
        lo, hi = max(lo, part_lo), min(hi, part_hi)
    if hi - lo <= 1e-9:
        return stock_x
    cuts = _known_cuts(settings, False)
    marks = sorted({lo, hi} | {float(z) for segment in cuts for _, z in segment if lo < float(z) < hi})
    proven: Optional[float] = None
    for a, b in zip(marks, marks[1:]):
        if b - a <= 1e-9:
            continue
        if known_material_x(settings, a, False, stock_x) is None or known_material_x(settings, b, False, stock_x) is None:
            return stock_x
        clear = max((min(_material_x_at([segment], a, False, stock_x), _material_x_at([segment], b, False, stock_x))
                     for segment in cuts), default=stock_x)
        proven = clear if proven is None else min(proven, clear)
    return max(stock_x, proven) if proven is not None else stock_x


def _linear_at(segment: Tuple[Point, Point], z: float) -> float:
    (x0, z0), (x1, z1) = segment
    return x0 + (x1 - x0) * (z - z0) / (z1 - z0)


def _above_all(line: Tuple[Point, Point], limits: List[Tuple[Point, Point]], a: float, b: float,
               tol: float) -> Optional[Tuple[float, float]]:
    """Teil von [a, b], in dem `line` um mehr als tol (Durchmesser) ueber
    JEDER Grenze in `limits` liegt; alle linear und ueber [a, b] definiert -
    je Grenze ein Teilintervall (lineare Differenz), deren Schnittmenge.
    None, wenn leer bzw. kuerzer als 1e-6."""
    z_lo, z_hi = a, b
    for limit in limits:
        ha = _linear_at(line, a) - tol - _linear_at(limit, a)
        hb = _linear_at(line, b) - tol - _linear_at(limit, b)
        if ha <= 0.0 and hb <= 0.0:
            return None
        if ha <= 0.0 or hb <= 0.0:
            root = a + (b - a) * ha / (ha - hb)
            z_lo, z_hi = (max(z_lo, root), z_hi) if ha <= 0.0 else (z_lo, min(z_hi, root))
    return (z_lo, z_hi) if z_hi - z_lo > 1e-6 else None


def internal_contour_already_removed(settings: Optional[Dict[str, object]], contour: List[Point],
                                     tol: float = PRECLEAR_TOLERANCE) -> Optional[Dict[str, float]]:
    """Fertigkontur innen bereits verletzt (2026-10-05)? Ein vorheriger Step
    hat nachweislich (erfasste Strecken mit Z-Ausdehnung, wie
    `known_material_x`) bei einem Z innerhalb des Rohteils einen groesseren
    Durchmesser geoeffnet, als die Fertigkontur `contour` dort zulaesst.

    Exakt, ohne Abtastung: zwischen allen Z-Endpunkten der Strecken und der
    Kontur sind beide linear. Verletzt ist ein Intervall, wenn es dort ein z
    gibt, an dem eine Strecke um mehr als `tol` (Durchmesser) ueber JEDEM
    Kontursegment liegt (bei Hinterschnitten zaehlt der groesste zulaessige
    Durchmesser). Plansegmente der Kontur und radiale Strecken haben keine
    Z-Ausdehnung und begrenzen nichts. Liefert den ersten zusammenhaengenden
    verletzten Bereich (z_front, z_back, x_removed, x_contour) oder None."""
    settings = settings or {}
    cuts = [segment for segment in _known_cuts(settings, False) if abs(segment[1][1] - segment[0][1]) > 1e-9]
    profile = [(a, b) for a, b in zip(contour, contour[1:]) if abs(b[1] - a[1]) > 1e-9]
    if not cuts or not profile:
        return None
    lo, hi = -math.inf, math.inf
    za = float_or_none(settings.get("za"))
    zi = float_or_none(settings.get("zi"))
    if za is not None and zi is not None:
        lo, hi = sorted((za, zi))
    marks = sorted({float(z) for segment in cuts + profile for _, z in segment if lo <= float(z) <= hi}
                   | ({lo, hi} - {-math.inf, math.inf}))
    spans = lambda segment, a, b: min(segment[0][1], segment[1][1]) - 1e-9 <= a and b <= max(segment[0][1], segment[1][1]) + 1e-9
    found: Optional[Dict[str, float]] = None
    for a, b in zip(marks, marks[1:]):
        if b - a <= 1e-9:
            continue
        walls = [segment for segment in profile if spans(segment, a, b)]
        if not walls:
            continue
        for cut in (segment for segment in cuts if spans(segment, a, b)):
            above = _above_all(cut, walls, a, b, tol)
            if above is None:
                continue
            z_lo, z_hi = above
            z_mid = (z_lo + z_hi) / 2.0
            removed = _linear_at(cut, z_mid)
            allowed = max(_linear_at(wall, z_mid) for wall in walls)
            if found is None:
                found = {"z_front": z_hi, "z_back": z_lo, "x_removed": removed, "x_contour": allowed}
            elif z_lo <= found["z_front"] + 1e-6:   # schliesst an (Z aufsteigend): erweitern
                found["z_back"] = min(found["z_back"], z_lo)
                found["z_front"] = max(found["z_front"], z_hi)
                found["x_removed"] = max(found["x_removed"], removed)
                found["x_contour"] = min(found["x_contour"], allowed)
    return found


def _segment_above(p0: Point, p1: Point, kind: str, limits: List[Tuple[Point, Point]],
                   z_window: Tuple[float, float], covers, tol: float) -> Optional[Dict[str, object]]:
    """Erste Stelle der Strecke p0-p1 (mit Z-Ausdehnung) im Z-Fenster, an der
    sie um mehr als tol ueber allen dort definierten Grenzen liegt."""
    z_lo, z_hi = sorted((p0[1], p1[1]))
    z_lo, z_hi = max(z_lo, z_window[0]), min(z_hi, z_window[1])
    if z_hi - z_lo <= 1e-9:
        return None
    marks = sorted({z_lo, z_hi} | {float(z) for segment in limits for _, z in segment if z_lo < float(z) < z_hi})
    for a, b in zip(marks, marks[1:]):
        if b - a <= 1e-9:
            continue
        active = [limit for limit in limits if covers(limit, a) and covers(limit, b)]
        if not active:
            continue
        above = _above_all((p0, p1), active, a, b, tol)
        # Keine Oeffnung (X0-Pruefluecke 2026-10-13): wo jede Grenze hoechstens
        # tol betraegt, steht Vollmaterial bis zur Achse - auch ein Punkt auf
        # X0 liegt darin (Innenwerkzeug: Koerper zur Achse hin, siehe
        # `internal_motion_through_material`).
        closed = _above_all(((tol, a), (tol, b)), active, a, b, 0.0)
        above = above or closed
        if above is not None:
            z = (above[0] + above[1]) / 2.0
            return {"kind": kind, "x": _linear_at((p0, p1), z), "z": z,
                    "x_free": max(_linear_at(limit, z) for limit in active)}
    return None


def _axis_symmetric(moves: List[Tuple[str, Point, Point]]) -> List[Tuple[str, Point, Point]]:
    """Bewegungen als Abstand zur Achse (Durchmesser |X|): das Werkstueck ist
    rotationssymmetrisch, X-5 liegt so tief im Material wie X5. Eine Strecke
    ueber die Achse wird dort geteilt (X0-Pruefluecke 2026-10-13: negatives X
    galt bisher als unterhalb jeder Grenze und damit frei)."""
    result: List[Tuple[str, Point, Point]] = []
    for kind, p0, p1 in moves:
        if p0[0] * p1[0] < 0.0:
            t = p0[0] / (p0[0] - p1[0])
            mid = (0.0, p0[1] + t * (p1[1] - p0[1]))
            pieces = [(p0, mid), (mid, p1)]
        else:
            pieces = [(p0, p1)]
        result.extend((kind, (abs(a[0]), a[1]), (abs(b[0]), b[1])) for a, b in pieces)
    return result


def internal_motion_through_material(settings: Optional[Dict[str, object]], moves: List[Tuple[str, Point, Point]],
                                     prior_cuts: List[Tuple[Point, Point]], contour: List[Point],
                                     tol: float = PRECLEAR_TOLERANCE,
                                     planned: Optional[List[Point]] = None) -> Optional[Dict[str, object]]:
    """Bewegungen eines Innen-Steps gegen Material und Fertigkontur
    (2026-10-05, Anlass ZRI hinter dem Teil). Massgeblich sind die
    tatsaechlich ausgegebenen Bewegungen `moves` (`_motion_segments`), nicht
    die Koordinate der Rueckzugsebene:
    - frei ist, was das Rohteil (XI) und die erfassten Strecken der VORHERIGEN
      Steps (`prior_cuts`, wie `known_material_x`) sowie die bisherigen
      Vorschubstrecken dieses Steps nachweislich geoeffnet haben; ausserhalb
      des Rohteils (Z) steht kein Material;
    - G0 nur durch Freies;
    - G1 zusaetzlich durch Material bis zur Fertigkontur `contour` bzw. bis
      zur Schruppkontur `planned` (Fertigkontur plus Aufmass nach
      `_allowance_path`, reicht um das Z-Aufmass vor die Kontur - das darf
      der Step planmaessig entfernen), nie darueber hinaus.
    Ein radialer Vorschub dieses Steps (Planschruppen) oeffnet das Band bis
    zu seinem vorigen radialen Vorschub bzw. bis zum Beginn der Eintauch-
    bewegung davor, hoechstens bis zum vorderen Ende der Kontur (geplanter
    Bereich) - dieselbe Durchmesser-je-Z-Semantik wie `_material_x_at`.
    Vor der Konturoeffnung darf G1 bis zum Oeffnungsdurchmesser abtragen
    (Zugang von vorn, z. B. Planaufmass); G0 bleibt auf Freies beschraenkt.
    Vor der Stirnseite: ein Planen-Datensatz (Aussenseite, "faced") legt die
    Stirn fuer Bewegungen, die ganz in seinem X-Bereich liegen, auf seine
    Planebene (das Planen hat das Material davor entfernt).
    Ohne jede Aussage ueber freien Innenraum (kein XI, keine erfassten
    Strecken) prueft nur G1 gegen die Fertigkontur - wie
    `validate_internal_material_clearance` bewusst keine Annahme ueber eine
    fehlende Bohrung. Exakt je Z-Intervall wie
    `internal_contour_already_removed`. Liefert die erste Verletzung oder
    None."""
    settings = settings or {}
    xi = float_or_none(settings.get("xi")) or 0.0
    stock = max(xi, 0.0)
    known = stock > 0.0 or bool(prior_cuts)
    lo, hi = -math.inf, math.inf
    za = float_or_none(settings.get("za"))
    zi = float_or_none(settings.get("zi"))
    if za is not None and zi is not None:
        lo, hi = sorted((za, zi))
    faces = [segment for key, records in (settings.get("_roughed_material") or {}).items()
             if len(key) > 1 and bool(key[1]) for record in records if record.get("faced")
             for segment in record.get("cuts", [])]

    def front_for(p0: Point, p1: Point) -> float:
        """Vordere Materialgrenze fuer eine Bewegung: za, oder die Planebene
        eines Plan-Datensatzes, dessen X-Bereich die Bewegung ganz enthaelt."""
        x_lo, x_hi = sorted((p0[0], p1[0]))
        planes = [min(a[1], b[1]) for a, b in faces if min(a[0], b[0]) - 1e-6 <= x_lo and x_hi <= max(a[0], b[0]) + 1e-6]
        return min([hi] + planes)

    extended = lambda segment: abs(segment[1][1] - segment[0][1]) > 1e-9
    outlines = [list(contour)] + ([list(planned)] if planned else [])
    walls = [(a, b) for outline in outlines for a, b in zip(outline, outline[1:]) if extended((a, b))]
    # Planflaechen der Kontur: ein Vorschub genau auf ihrer Z-Ebene (Schlichten
    # entlang der Stirn/Schulter) darf bis zu ihrem groessten Durchmesser.
    plane_walls = [(a, b) for outline in outlines for a, b in zip(outline, outline[1:]) if not extended((a, b))]
    contour_lo = min((z for outline in outlines for _, z in outline), default=0.0)
    contour_hi = max((z for outline in outlines for _, z in outline), default=0.0)
    # Zugang vor der Konturoeffnung: eine Innenkontur wird von vorn bearbeitet,
    # das Material davor bis zum Oeffnungsdurchmesser (groesster Ø der
    # vordersten Konturpunkte) darf der Step im Vorschub abtragen - z. B.
    # Planaufmass vor der Stirn, wenn erst danach geplant wird. Nur fuer G1.
    for outline in outlines:
        if outline:
            front_z = max(z for _, z in outline)
            opening = max(x for x, z in outline if abs(z - front_z) <= 1e-6)
            walls.append(((opening, front_z), (opening, front_z + 1e3)))
    covers = lambda segment, z: min(segment[0][1], segment[1][1]) - 1e-9 <= z <= max(segment[0][1], segment[1][1]) + 1e-9
    stock_line = ((stock, lo if math.isfinite(lo) else -1e6), (stock, hi if math.isfinite(hi) else 1e6))
    own: List[Tuple[Point, Point]] = []
    own_radial: List[Tuple[Point, Point]] = []   # eigene radiale Vorschuebe: ihre Linie ist frei
    last_radial_z: Optional[float] = None
    plunge_top: Optional[float] = None
    for kind, p0, p1 in _axis_symmetric(moves):
        feed = kind == "feed"
        free = [segment for segment in list(prior_cuts) + own if extended(segment)] + [stock_line]
        limits = free + (walls if feed else [])
        check = known or feed
        hit = None
        front = front_for(p0, p1)
        if check and extended((p0, p1)):
            hit = _segment_above(p0, p1, kind, limits, (max(lo, contour_lo), min(front, contour_hi)) if not known
                                 else (lo, front), covers, tol)
        elif check and lo + 1e-6 < p0[1] < front - 1e-6 and (known or contour_lo - 1e-6 <= p0[1] <= contour_hi + 1e-6):
            z = p0[1]
            allowed = max(_linear_at(limit, z) for limit in limits if covers(limit, z))
            on_plane = plane_walls if feed else []
            allowed = max([allowed] + [max(a[0], b[0]) for a, b in list(on_plane) + own_radial if abs(a[1] - z) <= 1e-6])
            x = max(p0[0], p1[0])
            if x > allowed + tol or allowed <= tol:
                hit = {"kind": kind, "x": x, "z": z, "x_free": allowed}
        if hit is not None:
            return hit
        if feed:
            if extended((p0, p1)):
                own.append((p0, p1))
                plunge_top = max(p0[1], p1[1])
            else:
                z0 = p0[1]
                own_radial.append((p0, p1))
                top = last_radial_z if last_radial_z is not None and last_radial_z > z0 + 1e-9 else plunge_top
                if top is None:
                    # Erstes Band ohne Eintauchen im Vorschub (2026-10-08: im
                    # Eilgang durch die nachweislich freie Saeule zugestellt):
                    # der radiale Schnitt raeumt das Band bis zur Materialstirn.
                    top = front
                if top is not None and walls:
                    top = min(top, contour_hi)   # nur der geplante Bereich, nie bis zur Eintauch-Ebene
                if top is not None and top > z0 + 1e-9:
                    reach = max(p0[0], p1[0])
                    own.append(((reach, z0), (reach, top)))
                last_radial_z = z0
    return None


def _end_under_material(points: List[Point], at_end: bool, settings: Optional[Dict[str, object]],
                        external: bool, stock_x: float) -> Optional[float]:
    """Steht direkt hinter dem Konturende (bzw. vor dem Konturanfang, in
    Fahrtrichtung gesehen) noch Material ueber dem Konturdurchmesser (aussen),
    liefert es den Materialdurchmesser dort - sonst None. Nur fuer Enden mit
    axialer Fahrtrichtung (ein Plansegment am Ende hat keinen Ueberlauf in Z).
    Nur das hintere (futterseitige) Ende: vor der Stirnseite bestimmt das
    Planen den Materialstand, und das ist in den Datensaetzen nicht erfasst."""
    ordered = list(points) if at_end else list(reversed(points))
    end_x, end_z = ordered[-1]
    neighbour = next(((x, z) for x, z in reversed(ordered[:-1])
                      if abs(x - end_x) > 1e-9 or abs(z - end_z) > 1e-9), None)
    if neighbour is None or end_z >= neighbour[1] - 1e-9:
        return None
    probe_z = end_z - 0.05
    material = known_material_x(settings, probe_z, external, stock_x)
    if material is None:
        return None
    sign = 1.0 if external else -1.0
    return material if sign * (material - end_x) > PRECLEAR_TOLERANCE else None


def _deeper_regions(base: List[Point], finish: List[Point], external: bool) -> List[Tuple[float, float]]:
    """Z-Bereiche (hinten, vorn), in denen die Schlichtkontur tiefer im Teil
    liegt als die geschruppte Kontur (aussen kleiner, innen groesser)."""
    sign = 1.0 if external else -1.0
    zs = sorted({z for _, z in base} | {z for _, z in finish})
    regions: List[Tuple[float, float]] = []
    for z_lo, z_hi in zip(zs, zs[1:]):
        if z_hi - z_lo <= 1e-9:
            continue
        z_mid = (z_lo + z_hi) / 2.0
        x_base = _profile_x_at(base, z_mid)
        x_finish = _profile_x_at(finish, z_mid)
        if x_base is None or x_finish is None or sign * (x_base - x_finish) <= PRECLEAR_TOLERANCE:
            continue
        if regions and abs(regions[-1][1] - z_lo) <= 1e-9:
            regions[-1] = (regions[-1][0], z_hi)
        else:
            regions.append((z_lo, z_hi))
    return regions


def _clip_path_z(path: List[Point], z_lo: float, z_hi: float) -> List[Point]:
    """Teil der (vorn -> hinten geordneten) Kontur mit z_lo <= Z <= z_hi;
    Plansegmente genau an den Grenzen gehoeren dazu (Freistichwand)."""
    out: List[Point] = []

    def add(point: Point) -> None:
        if not out or math.dist(out[-1], point) > 1e-9:
            out.append(point)

    for (x0, z0), (x1, z1) in zip(path, path[1:]):
        if abs(z1 - z0) <= 1e-9:
            if z_lo - 1e-9 <= z0 <= z_hi + 1e-9:
                add((x0, z0))
                add((x1, z1))
            continue
        t_a, t_b = (z_hi - z0) / (z1 - z0), (z_lo - z0) / (z1 - z0)
        t0, t1 = max(0.0, min(t_a, t_b)), min(1.0, max(t_a, t_b))
        if t1 - t0 <= 1e-12:
            continue
        add((x0 + (x1 - x0) * t0, z0 + (z1 - z0) * t0))
        add((x0 + (x1 - x0) * t1, z0 + (z1 - z0) * t1))
    return out


def _preclear_regions(records: List[Dict[str, object]], finish_points: List[Point], *, external: bool,
                      stock_x: float, extra_cuts: Optional[List[Tuple[Point, Point]]] = None) -> List[Dict[str, object]]:
    """Nicht geschruppte Bereiche vor dem Schlichtschnitt. Je Bereich:
    Z-Grenzen (Fertigkontur), Materialdurchmesser (aus den Schruppbewegungen),
    tiefster Fertigdurchmesser und die Zielkontur (Fertigkontur + Aufmass),
    auf die vorgeraeumt wird."""
    sign = 1.0 if external else -1.0
    # Nicht geschruppt ist nur, was KEIN Schruppstep dieser Kontur/Seite
    # erreicht hat: Schnittmenge der Bereiche aller Schruppsteps.
    regions_all: Optional[List[Tuple[float, float]]] = None
    for record in records:
        found = _deeper_regions(record["base"], finish_points, external)
        if regions_all is None:
            regions_all = found
            continue
        regions_all = [(max(a, c), min(b, d)) for a, b in regions_all for c, d in found
                       if min(b, d) - max(a, c) > 1e-9]
    if not regions_all:
        return []
    cuts = [segment for record in records for segment in record["cuts"]] + list(extra_cuts or [])
    # Vorgeraeumt wird auf das Schlichtaufmass der Schruppsteps; ein
    # Schlicht-Datensatz (Aufmass 0) bestimmt es nicht.
    allow_records = [record for record in records if not record.get("finished")] or records
    allow_x = min(float(record["allow"][0]) for record in allow_records)
    allow_z = min(float(record["allow"][1]) for record in allow_records)
    target = _allowance_path(_front_to_back(finish_points), allow_x, allow_z, external)
    result: List[Dict[str, object]] = []
    for z_lo, z_hi in regions_all:
        # Das Aufmass liegt an beiden Waenden eines Bereichs (vor bzw. hinter
        # der Wand, je nach Materialseite) - Ziel im Fenster +/- Z-Aufmass.
        region_path = _clip_path_z(target, z_lo - allow_z, z_hi + allow_z)
        if len(region_path) < 2:
            continue
        # Nur wo laut Schruppstrecken noch Material ueber dem Ziel steht
        # (teilweise geraeumt: nur der Rest). Abtastung <= 0,1 mm plus Ecken.
        lo, hi = z_lo - allow_z, z_hi + allow_z
        count = max(2, int(math.ceil((hi - lo) / 0.1)))
        samples = sorted({z for _, z in region_path} | {lo + (hi - lo) * k / count for k in range(count + 1)})
        material = [_material_x_at(cuts, z, external, stock_x) for z in samples]
        targets = [_profile_x_at(region_path, z) for z in samples]
        marked = [t is not None and sign * (m - t) > PRECLEAR_TOLERANCE for m, t in zip(material, targets)]
        spans: List[Tuple[int, int]] = []
        for k, flag in enumerate(marked):
            if not flag:
                continue
            first, last = max(0, k - 1), min(len(samples) - 1, k + 1)  # Nachbarn: nichts auslassen
            if spans and first <= spans[-1][1]:
                spans[-1] = (spans[-1][0], last)
            else:
                spans.append((first, last))
        for first, last in spans:
            span_lo, span_hi = samples[first], samples[last]
            if first == 0:
                span_lo = lo
            if last == len(samples) - 1:
                span_hi = hi
            sub = region_path if (span_lo <= lo + 1e-9 and span_hi >= hi - 1e-9) else _clip_path_z(target, span_lo, span_hi)
            if len(sub) < 2:
                continue
            span_material = [m for m, z in zip(material, samples) if span_lo - 1e-9 <= z <= span_hi + 1e-9]
            x_top = max(span_material) if external else min(span_material)
            x_bottom = min(x for x, _ in sub) if external else max(x for x, _ in sub)
            # Gemeldet wird der Bereich der Fertigkontur (wie im Panel): was
            # nur um das Z-Aufmass vor bzw. hinter einer Wand endet, gehoert zu
            # dieser Wand; der Fahrweg (path) laesst dort das Aufmass stehen.
            front = z_hi if span_hi >= z_hi - allow_z - 1e-6 else span_hi
            back = z_lo if span_lo <= z_lo + allow_z + 1e-6 else span_lo
            finish_xs = [x for x, z in finish_points if back - 1e-9 <= z <= front + 1e-9]
            result.append({
                "z_front": front, "z_back": back, "x_material": x_top, "path": sub, "x_bottom": x_bottom,
                "x_finish": (min(finish_xs) if external else max(finish_xs)) if finish_xs else x_bottom,
            })
    return result


def strategy_for_check(p: Dict[str, object]) -> Optional[str]:
    raw = p.get("slice_strategy")
    if isinstance(raw, (int, float)):
        return "parallel_x" if int(raw) == 1 else "parallel_z" if int(raw) == 2 else None
    return raw if isinstance(raw, str) else None


def generate_abspanen_gcode(p: Dict[str, object], path: List[Point], settings: Dict[str, object]) -> List[str]:
    lang = settings.get("lang")
    lines: List[str] = [f"({gcode_comment('gcode.comment.abspanen', lang)})"]
    validate_finite_data(p, "ABSPANEN")
    validate_finite_data(path, "ABSPANEN path")
    validate_finite_data(settings, "Programmkopf")
    require(p, ["depth_per_pass"], "ABSPANEN")
    require_positive(p, ["depth_per_pass"], "ABSPANEN")
    side_idx = 1 if is_internal_side(p.get("side", 0)) else 0
    feed = finite_float(p.get("feed", 0.15), "ABSPANEN feed")
    depth_per_pass = finite_float(p["depth_per_pass"], "ABSPANEN depth_per_pass")
    pause_enabled = bool(p.get("pause_enabled", False))
    pause_distance = finite_float(p.get("pause_distance", 0.0), "ABSPANEN pause_distance")
    pause_duration = 0.5
    mode_idx = resolve_enum_index(p.get("mode", 0), PARTING_MODE_INDEX, default=0)
    finish_allow_x = finite_float(p.get("finish_allow_x", 0.0), "ABSPANEN finish_allow_x")
    finish_allow_z = finite_float(p.get("finish_allow_z", 0.0), "ABSPANEN finish_allow_z")
    if float(f"{feed:.3f}") <= 0.0:
        raise ValueError("ABSPANEN: Vorschub muss auch nach Ausgaberundung groesser als null sein.")
    if float(f"{depth_per_pass:.3f}") <= 0.0:
        raise ValueError("ABSPANEN: Zustelltiefe muss auch nach Ausgaberundung groesser als null sein.")
    if min(pause_distance, finish_allow_x, finish_allow_z) < 0.0:
        raise ValueError("ABSPANEN: Spanbruchdistanz und Schlichtaufmasse duerfen nicht negativ sein.")
    if finish_allow_x > 0.0 or finish_allow_z > 0.0:
        lines.append(f"({gcode_comment('gcode.comment.finish_allowance', lang, x=f'{finish_allow_x:.3f}', z=f'{finish_allow_z:.3f}')})")
    tool_num = require_tool(p, "ABSPANEN")
    spindle = finite_float(p.get("spindle", 0.0), "ABSPANEN spindle")
    contour_variants = None
    contour_params = p.get("_contour_params")
    if isinstance(contour_params, dict) and contour_params.get("segments"):
        contour_variants = build_contour_variants(contour_params)
        _edge_adjustment_notes(lines, contour_variants, bool(side_idx), lang)
    finish_path = path
    rough_path = path
    feature_path: List[Point] = []
    relief_mode = normalize_relief_mode(p.get("undercut_mode"))
    if contour_variants:
        finish_path = contour_variants["finish_points"] or finish_path
        rough_path = contour_variants["rough_points"] or finish_path
        feature_path = contour_variants["feature_points"] or []
    elif path and isinstance(path[0], dict):
        finish_path = primitive_to_points(path) or []
        rough_path = finish_path
    if not finish_path and not rough_path:
        return lines
    if not rough_path:
        rough_path = finish_path
    if not finish_path:
        finish_path = rough_path

    path = finish_path
    if side_idx != 0:
        # Vorbearbeitung gegen die Fertigkontur (2026-10-05): Materialstand der
        # VORHERIGEN Steps (dieser Step traegt erst unten ein) gegen die
        # Fertigkontur mit allen Freistichen - was dort bereits weiter
        # geoeffnet ist, laesst sich nicht mehr herstellen.
        removed_beyond = internal_contour_already_removed(
            settings, (contour_variants or {}).get("finish_points") or finish_path)
        if removed_beyond is not None:
            raise LocalizedValueError("message.abspanen.internal_contour_already_removed",
                                      **{key: round(value, 3) for key, value in removed_beyond.items()})
    stock_x = _resolve_roughing_stock_x(settings, rough_path, external=side_idx == 0)
    # Innen-Schruppstart (2026-10-05): nachweislich leere innere Ebenen
    # ueberspringen - nur fuer die Schruppbewegungen und die Anfahrdrehzahl;
    # stock_x bleibt Rohmass/Rueckfall aller Material- und Sicherheitsabfragen.
    # Z-Bereich wie geschruppt (Kontur plus Z-Aufmass); unten mit der
    # endgueltigen Schruppkontur nochmals (kleinerer Wert gilt).
    rough_start_x = stock_x
    planned_path: Optional[List[Point]] = None   # Planschruppen: Schruppweg ab der Materialstirn
    if side_idx != 0 and mode_idx in (0, 2):
        _start_zs = [z for _, z in _allowance_path(rough_path, finish_allow_x, finish_allow_z, False)]
        rough_start_x = proven_internal_rough_start_x(settings, (min(_start_zs), max(_start_zs)), stock_x)
    append_tool_and_spindle(
        lines, tool_num, spindle, settings,
        spindle_mode=p.get("spindle_mode"), spindle_max_rpm=p.get("spindle_max_rpm"),
        cutting_speed=p.get("cutting_speed"), css_start_diameter=abs(rough_start_x),
    )
    # Fund 2026-09-28: der Kuehlmittel-Parameter des Abspanen-Reiters wurde
    # nie ausgegeben - der Step erbte M8/M9 vom vorherigen Step bzw. vom
    # Werkzeugwechsel. Wie bei allen anderen Operationstypen explizit setzen.
    emit_coolant(lines, p.get("coolant_mode", p.get("coolant", False)))
    lines.append(f"F{feed:.3f}")
    # Bewegungspruefung innen (2026-10-05): ab hier die Bewegungen dieses
    # Steps, Startposition und Materialstand VOR dem Step.
    motion_start = len(lines)
    approach_moves = settings.pop("_approach_moves", None) or []   # Anfahrt nach M6 (gcode_program)
    _state = _motion_state(settings)
    motion_from = (_state.x, _state.z) if _state.x is not None and _state.z is not None else None
    prior_cuts = list(_known_cuts(settings, False)) if side_idx != 0 else []
    # Fertigkontur ohne Hinterschnitt, VOR der Aufmass-Verschiebung unten.
    # Schlichtschnitt und Zyklus-Subroutine muessen darauf laufen; bis
    # 2026-09-28 lief der Schlichtschnitt bei "Schruppen + Schlichten" mit
    # Hinterschnitt-Modus "Ignorieren" (UI-Vorgabe) auf der verschobenen
    # Schruppkontur und liess das Aufmass stehen.
    rough_contour_path = list(rough_path)
    tool_info = (settings.get("tools", {}) or {}).get(tool_num)
    undercut_mode = False
    unverified_step = False             # freigegebener Klasse-B-Befund in diesem Step: Nachziehen ohne Keil
    relief_rough = False
    relief_rough_note = None
    rough_regions: List[Dict[str, object]] = []
    rough_target = list(rough_contour_path)  # Kontur, auf die geschruppt wird
    if mode_idx in (0, 2):
        _reject_nose_outside_cutting_side(settings, tool_num, side_idx == 0)
        # Schneidkante gegen die erzeugte Flaeche (2026-10-09): laengs liegt das
        # Werkstueck auf der -X-Seite (innen gespiegelt), plan auf der -Z-Seite.
        # Eine Kante dort schnitte unter die Flaeche bzw. der Koerper liefe dem
        # Schnitt voraus - kein Werkzeugweg, Ablehnung.
        # Nur mit I/J: ohne I/J bleibt es bei der bisherigen Behandlung (Zyklus-
        # Fallback, gepruefte Uebergaenge, Warnung) - die Schneidenlage allein
        # haengt von der Maschinenausrichtung ab und dient vielfach als Platzhalter.
        body = (edge_into_generated_surface(tool_info, side_idx == 0, strategy_for_check(p) == "parallel_x",
                                            use_orientation=False)
                if tool_info is not None else None)
        if body is not None:
            gate_unverified(settings, "message.abspanen.tool_cuts_into_body", tool=tool_num,
                            skipped=("insert_body_clearance",), reason=REASON_CONFLICT, tool_info=tool_info,
                            front=body["front"], back=body["back"])
        allow_undercut = bool(p.get("allow_undercut", False))
        if not allow_undercut:
            _reject_roughing_undercut(rough_contour_path, external=side_idx == 0)
        elif (_roughing_undercut(rough_contour_path, side_idx == 0) is not None
              and not z_monotonic_front_to_back(rough_contour_path)):
            raise LocalizedValueError("message.abspanen.undercut_overhang")
        # Hinterschnitte einzeln (2026-10-01): jeder Bereich wird fuer sich
        # gegen den Keil geprueft. Erreichbare werden geschruppt, die anderen
        # ueberbrueckt (bleiben stehen, Meldung im Panel ueber
        # checks.validate_program_setup, die dieselbe Funktion aufruft) - ein
        # ungeeigneter Bereich verhindert nicht mehr das Schruppen der
        # uebrigen. "Voll in Kontur" nimmt die Freistiche in das Ziel auf.
        rough_target, rough_regions = classify_roughing_undercuts(
            rough_contour_path, finish_path, external=side_idx == 0,
            relief_full=relief_mode == "full" and bool(feature_path), wedge=insert_wedge(tool_info),
            unverified_ok=True,
        )
        unverified_regions = [r for r in rough_regions if r["reason"] == "unverified"]
        if unverified_regions:
            # Klasse B: die Bahn des Hinterschnitts ist aus der Kontur eindeutig berechenbar, ob die Platte
            # (I/J unbekannt) hineinpasst, nicht. Ohne Freigabe Ablehnung (kein stilles Stehenlassen);
            # mit Freigabe wird der Bereich wie bei passender Platte geschruppt, nur die Pass- und
            # Nachziehpruefung entfallen.
            first = unverified_regions[0]
            gate_unverified(settings, "message.abspanen.undercut_unverified_tool_geometry", tool=tool_num,
                            skipped=("undercut_fit", "pull_clearance"), tool_info=tool_info,
                            z_front=first["z_front"], z_back=first["z_back"])
            unverified_step = True
        undercut_mode = any(r["reachable"] for r in rough_regions)
        relief_rough = any(r["reachable"] and r["kind"] == "relief" for r in rough_regions)
        unreachable_reliefs = [r for r in rough_regions if not r["reachable"] and r["kind"] == "relief"]
        if unreachable_reliefs:
            relief_rough_note = ("gcode.comment.relief_full_needs_tool_angles"
                                 if unreachable_reliefs[0]["reason"] == "no_tool_angles"
                                 else "gcode.comment.relief_full_tool_does_not_fit")
        # Stock allowance keeps move-based roughing (parallel_z/parallel_x
        # "ISO"-Fallback, siehe can_use_cycles unten) von der Fertigkontur
        # entfernt - GENAU wie der G71/G72-Zyklus fuer Aussenbearbeitung
        # ueber sein eigenes stock_x_adj bereits eine Reserve haelt (siehe
        # G72-Zweig). Bis 2026-09-10 galt das nur fuer Innenbearbeitung
        # (kleinere Bohrung, flacheres Ende); Aussenbearbeitung liess dabei
        # explizite/"ISO"-Schruppdurchgaenge bis exakt auf das Fertigmass
        # laufen (0.000mm statt des konfigurierten Aufmasses) - reproduziert
        # und in gleicher Sitzung behoben, nachdem ein Vergleich Zyklus- vs.
        # expliziter Ausgabe fuer dieselbe Kontur das aufgedeckt hat.
        rough_path = _allowance_path(rough_target, finish_allow_x, finish_allow_z, side_idx == 0)
        if side_idx != 0:
            _start_zs = [z for _, z in rough_path]
            rough_start_x = min(rough_start_x, proven_internal_rough_start_x(
                settings, (min(_start_zs), max(_start_zs)), stock_x))
    # Eintauchvorschub (2026-09-30): eigener Wert, nie aus dem Schruppvorschub
    # abgeleitet. Alte Dateien bekommen beim Laden den bisher wirksamen Wert
    # (= Schruppvorschub, storage._migrate_v3_to_v4).
    # Nachziehen an der Kontur nur mit bekanntem Keil, der entlang der ganzen
    # Schruppkontur frei bleibt (dieselbe Pruefung wie beim Schlichten).
    pull_wedge = insert_wedge(tool_info) if mode_idx in (0, 2) else None
    if pull_wedge is not None and not (
        z_monotonic_front_to_back(rough_path) and wedge_clearance_violation(rough_path, side_idx == 0, pull_wedge) is None
    ):
        pull_wedge = None
    # Gebraucht nur beim Laengsschruppen (Eintauchen entlang der Flanke);
    # Planschruppen schneidet radial mit dem Schruppvorschub.
    raw_plunge = p.get("plunge_feed")
    plunge_feed = None if raw_plunge in (None, "") else finite_float(raw_plunge, "ABSPANEN plunge_feed")
    cfg = get_retract_cfg(settings, side_idx)
    if cfg.z_value is None:
        raise ValueError("ZRA/ZRI ist nicht gesetzt (oder 0). Bitte im Programm-Tab eintragen.")
    safe_z = float(cfg.z_value)
    external = side_idx == 0
    if not external:
        safe_x = validate_internal_x_limit(
            settings,
            [pt[0] for pt in finish_path] + [pt[0] for pt in rough_path],
            op_label="Innenbearbeitung",
        )
        validate_internal_material_clearance(
            settings,
            safe_x,
            [pt[1] for pt in finish_path] + [pt[1] for pt in rough_path],
            op_label="Innenbearbeitung",
        )
    compensation_command = nose_compensation_command(tool_info, external)
    nose_disabled = bool(p.get("nose_comp_disabled", False))
    relief_comp_check = False
    comp_line_index: Optional[int] = None
    comp_start: Optional[Tuple[float, float]] = None
    # Jede korrigierte Innen-Schlichtkontur (2026-10-15): Beginn der korrigierten Bahn fuer die Ausgabe wie geprueft
    # (`as_emitted`), die Planung des Abwahlwegs (G40) und die vollstaendige Bahnpruefung; `comp_line_index` markiert
    # zusaetzlich den Innenfreistich (Meldungen `relief_comp_*`, sonst `internal_comp_*`).
    exit_line_index: Optional[int] = None
    entry_in_part = False
    if not external and feature_path and compensation_command and not nose_disabled:
        if mode_idx in (1, 2):
            # Schlichten einer Innenkontur mit DIN-Freistich (2026-10-15): die Radiuskorrektur bleibt aktiv.
            # Bis 2026-10-14 wurde sie hier pauschal abgeschaltet (Steuerpunkt auf der Sollkontur; LinuxCNC-
            # Meldung "Straight feed in concave corner" in einem frueheren Fall). Lokale RS274-Laeufe zeigen:
            # konkave Innenkonturen scheitern nicht grundsaetzlich, sondern bei zu kleinen Konturboegen und
            # aufgebrauchten Anschlusssegmenten. Deshalb wird die Kontur unten geometrisch nachgerechnet
            # (`radius_comp_check`); nicht unterstuetzte Konturen werden mit konkreter Meldung gesperrt - es
            # gibt keine stillschweigende unkorrigierte Ausgabe mehr. Nur der ausdrueckliche Parameter
            # `nose_comp_disabled` schaltet die Korrektur weiterhin ab.
            relief_comp_check = True
        else:
            # Nur Schruppen: keine Schlichtbahn, die Korrektur ist ohnehin nicht im Einsatz (wie bisher).
            nose_disabled = True
            lines.append(f"({gcode_comment('gcode.comment.internal_relief_no_radius_comp', lang)})")
    slice_strategy = p.get("slice_strategy")
    output_preference = _normalize_output_preference(p.get("output_preference", settings.get("output_preference")))
    strategy_code = None
    if isinstance(slice_strategy, (int, float)):
        strategy_code = "parallel_x" if int(slice_strategy) == 1 else "parallel_z" if int(slice_strategy) == 2 else None
    elif isinstance(slice_strategy, str):
        strategy_code = slice_strategy
    contour_name = p.get("contour_name")
    contour_subs = settings.get("contour_subs", {}) if settings else {}
    contour_sub_num = contour_subs.get(contour_name) if contour_name else None
    primitives = p.get("_primitives")
    if contour_variants:
        primitives = contour_variants["finish_primitives"]
        # Die global vorab allokierte Kontur-Subroutine enthaelt immer die
        # Fertigkontur. Fuer ignore/finish_only/separate muss ein G71/G72 aber
        # die relief-freie Schruppkontur bekommen; bei full ist ein Zyklus mit
        # dem U-foermigen Freistich nicht LinuxCNC-monoton. Deshalb wird die
        # passende lokale Subroutine erzeugt bzw. der Zyklus unten verworfen.
        if feature_path:
            contour_sub_num = None

    lines.append(f"({gcode_comment('gcode.comment.strategy', lang, strategy=strategy_code or gcode_comment('gcode.comment.strategy_manual', lang))})")
    lines.append(f"({gcode_comment('gcode.comment.output_preference', lang, preference=output_preference)})")
    lines.append(f"({gcode_comment('gcode.comment.relief_mode', lang, mode=relief_mode)})")
    if relief_rough:
        lines.append(f"({gcode_comment('gcode.comment.relief_full_roughed', lang)})")
    if relief_rough_note:
        lines.append(f"({gcode_comment(relief_rough_note, lang)})")
    for region in rough_regions:
        if not region["reachable"]:
            warning = undercut_standing_warning(region, tool_num)
            lines.append(f"({gcode_comment(warning['key'], lang, **warning['params'])})")
    if undercut_mode:
        lines.append(f"({gcode_comment('gcode.comment.undercut_strategy', lang)})")
    if finish_allow_x > 0.0 or finish_allow_z > 0.0:
        lines.append(f"({gcode_comment('gcode.comment.allowance', lang, x=f'{finish_allow_x:.3f}', z=f'{finish_allow_z:.3f}')})")

    def _build_cycle_sub(sub_num: int) -> List[str]:
        active_primitives = primitives
        active_points = finish_path
        if relief_mode in ("ignore", "finish_only", "separate") and contour_variants:
            active_primitives = contour_variants["rough_primitives"]
            active_points = rough_contour_path
        return contour_sub_from_primitives(active_primitives, sub_num) if active_primitives else contour_sub_from_points(active_points, sub_num)

    # Ein in die Kontur eingespleisster Freistich kehrt axial um und ist damit
    # fuer LinuxCNC G71/G72 nicht monoton. Explizites Move-based-Schruppen
    # verarbeitet diese Geometrie dagegen ohne einen ungueltigen Zyklus.
    # Realer Bugreport 2026-09-10: das eigene Spanbruch-/Pausen-Feature
    # (`pause_enabled`/`pause_distance`, ein an einen Siemens-Zyklus
    # angelehnter Vorschub-Unterbrecher, den LinuxCNC nicht kennt) wurde
    # bisher STILLSCHWEIGEND ignoriert, sobald die Kontur sonst
    # zyklustauglich war - G71/G72 gewann, ohne jede Pause auszugeben,
    # obwohl die (ungenutzte) Pause-Subroutine trotzdem definiert wurde.
    # Nutzerhinweis: dieses Feature wird in der Praxis haeufig genutzt und
    # gilt ausschliesslich fuers Schruppen (nie Schlichten) - genau der
    # Fall, den `can_use_cycles` hier steuert.
    # Realer Bugreport 2026-09-10 (D/I-Parametersemantik): der reale
    # LinuxCNC-G7x-Zyklus (Quelle interp_g7x.cc, Version 2.10.0~pre1,
    # empirisch per rs274-Trace bestaetigt) versteht D als "Final distance
    # to profile" (senkrechtes Aufmass, RADIUS-Einheiten) und I als
    # "Increment of cutting" (Zustelltiefe pro Schnitt, ebenfalls RADIUS).
    # U/W (getrennter X/Z-Versatz) werden vom installierten Interpreter gar
    # nicht als gueltige Adressbuchstaben akzeptiert ("Bad character 'u'
    # used", per rs274-Test verifiziert). Der Zyklus kann daher NUR EIN
    # einzelnes, isotropes (aequidistantes) Aufmass abbilden (`D`). Ob es die
    # getrennten X-/Z-Aufmasse einhaelt, entscheidet seit 2026-10-08 der
    # Nachweis je Konturelement in `_plan_roughing_cycle`, nicht mehr die
    # Pauschalregel "Z <= X" (sie verglich ein Radius- mit einem
    # Durchmessermass und liess an Planflaechen zu wenig Z-Aufmass zu).
    can_use_cycles = (
        output_preference != "prefer_explicit"
        and not (feature_path and relief_mode == "full")
        and not (pause_enabled and pause_distance > 0.0)
        # Hinterschnitt: LinuxCNC-G71/G72 fahren eingeschlossene Bereiche
        # nicht nach der hier nachgewiesenen Strategie - auch nicht
        # stehenbleibende (das Zyklusprofil enthielte sie).
        and not undercut_mode
        and not rough_regions
    )
    # Aufmass (2026-10-08): statt der bisherigen Pauschalregel Z <= X prueft
    # `_plan_roughing_cycle` an jedem Element der Kontur, ob das aequidistante
    # D die angeforderten X-/Z-Aufmasse einhaelt (`_cycle_allowance_holds`).
    cycle_primitives = primitives
    if contour_variants and relief_mode in ("ignore", "finish_only", "separate"):
        cycle_primitives = contour_variants["rough_primitives"]
    if not cycle_primitives and rough_target:
        cycle_primitives = [{"type": "line", "p1": a, "p2": b} for a, b in zip(rough_target, rough_target[1:])
                            if math.dist(a, b) > 1e-9]
    if can_use_cycles and external and mode_idx in (0, 2) and cycle_primitives:
        extrema = _cycle_extrema_points(cycle_primitives)
        axis_monotonic = (is_monotonic_z(extrema) if strategy_code == "parallel_z"
                          else is_monotonic_x(extrema) if strategy_code == "parallel_x" else True)
        if not axis_monotonic and any(pr.get("type") == "arc" for pr in cycle_primitives):
            raise ValueError("Kontur-Bogen ist fuer G71/G72 nicht monoton; Kontur oder Strategie pruefen.")
    rough_done = False
    cycle_finish_done = False
    roughing_section_start = len(lines)
    cycle_plan: Optional[Dict[str, object]] = None
    cycle_reason: Optional[str] = None
    if can_use_cycles and mode_idx in (0, 2) and strategy_code in ("parallel_x", "parallel_z"):
        cycle_plan, cycle_reason = _plan_roughing_cycle(
            "g72" if strategy_code == "parallel_x" else "g71", external, cycle_primitives or [], rough_target,
            settings, stock_x, safe_z, finish_allow_x, finish_allow_z, tool_info)

    def _fallback_reason(kind: str) -> Optional[str]:
        if output_preference == "prefer_explicit":
            return "gcode.comment.fallback_explicit_code_preferred"
        if pause_enabled and pause_distance > 0.0:
            return "gcode.comment.fallback_pauses_active"
        if relief_mode == "separate" and kind == "g71" and feature_path:
            return "gcode.comment.fallback_relief_separate"
        if feature_path and relief_mode == "full":
            return "gcode.comment.fallback_relief_not_monotonic"
        if cycle_reason is not None:
            return cycle_reason
        if output_preference == "prefer_cycle":
            return f"gcode.comment.fallback_contour_not_{kind}"
        return "gcode.comment.fallback_automatic_movebased"

    # mode_idx == 1 (reiner Schlichtstep) darf NIE einen G71/G72-Schruppzyklus
    # erzeugen - ein separater Schruppstep (typischerweise mit eigenem
    # Werkzeug) hat das Material bereits abgetragen.
    # Innen (2026-10-08, rs274 LinuxCNC 2.10.0~pre2): G71/G72 schruppen
    # innen gestuft wie aussen, wenn der Startpunkt in der nachgewiesenen
    # Bohrung liegt. Die fruehere Sperre beruhte auf einem Startpunkt
    # ausserhalb des Profils - dann faehrt der Zyklus nur den Profilgang.
    if cycle_plan is not None:
        kind = cycle_plan["kind"]
        start_x, start_z = cycle_plan["start"]
        allocator = settings.get("sub_allocator")
        sub_num = allocator.allocate() if allocator else 100
        lines.append(f"({gcode_comment('gcode.comment.abspanen_rough_parallel_x' if kind == 'g72' else 'gcode.comment.abspanen_rough_parallel_z', lang)})")
        for item in cycle_plan.get("bridges") or []:
            note = gcode_comment("gcode.comment.cycle_micro_step_bridged", lang, x=f"{item['x']:.3f}",
                                 z=f"{item['z']:.3f}", step=f"{item['step']:.4f}", cycle=kind.upper())
            lines.append(f"({note})")
        lines.extend(contour_sub_from_primitives(cycle_plan["primitives"], sub_num))
        lines.append(f"({gcode_comment('gcode.comment.approach_before_cycle', lang)})")
        emit_approach(lines, start_x, start_z, settings)
        activate_pending_css(lines, settings)
        # D = Aufmass (radial), I = Zustellung (G71 radial, G72 axial in Z),
        # R = Abheben unter 45 Grad nach jeder Bahn: SC (ohne SC bisheriger Wert).
        increment = depth_per_pass / 2.0 if kind == "g71" else depth_per_pass
        lines.append(f"{kind.upper()} Q{sub_num} X{start_x:.3f} Z{start_z:.3f} D{cycle_plan['depth']:.3f} "
                     f"I{increment:.3f} R{cycle_plan['retract']:.3f}")
        if not external:
            # Zyklusende innen: G71 auf Start-X in der Tiefe (Saeule nachweislich
            # frei) - erst axial heraus; G72 auf Start-Z vor der Stirn - erst radial.
            xri_x = resolve_internal_safe_x(settings)
            moves = [f"G0 Z{safe_z:.3f}", f"G0 X{xri_x:.3f}"] if kind == "g71" else [f"G0 X{xri_x:.3f}", f"G0 Z{safe_z:.3f}"]
            if xri_x is not None:
                lines.extend(moves)
        if settings is not None and external and contour_sub_num is not None:
            settings.setdefault("_cycle_defined_subs", set()).add((contour_sub_num, external))
        if mode_idx in (1, 2) and relief_mode == "full" and external:
            finish_sub = contour_sub_num
            if finish_sub is None:
                finish_sub = allocator.allocate() if allocator else sub_num + 1
                lines.extend(_build_cycle_sub(finish_sub))
            lines.append(f"G70 Q{finish_sub} X{start_x:.3f} Z{safe_z:.3f}")
            cycle_finish_done = True
        rough_done = True
    elif strategy_code == "parallel_x" and mode_idx in (0, 2):
        lines.append(f"({gcode_comment(_fallback_reason('g72'), lang)})")
        facing_path = _facing_path_from_stock_front(settings, rough_path, external, rough_start_x)
        planned_path = facing_path
        z_vals = [pp[1] for pp in facing_path] if facing_path else [0.0]
        rough_lines = rough_turn_parallel_z(facing_path, external=external, z_stock=max(z_vals), z_target=min(z_vals), step_z=depth_per_pass, safe_z=safe_z, feed=feed, start_x=rough_start_x, pause_enabled=pause_enabled, pause_distance=pause_distance, pause_duration=pause_duration, retract_cfg=cfg, pause_state=settings, lang=lang, undercut=undercut_mode, pull_wedge=pull_wedge, pull_unverified=unverified_step,
                                            free_column=_proven_free_column(settings, external, stock_x),
                                            radial_rapid=_facing_radial_rapid(settings, external, stock_x),
                                            short=(_short_transitions(settings, external, stock_x, tool_info, facing_path)
                                                   if external else _internal_short_transitions(settings, tool_info)))
        if rough_lines:
            rough_lines[0] = f"({gcode_comment('gcode.comment.abspanen_rough_parallel_x_movebased', lang)})"
        lines.extend(rough_lines)
    elif strategy_code == "parallel_z" and mode_idx in (0, 2):
        lines.append(f"({gcode_comment(_fallback_reason('g71'), lang)})")
        xs = [pp[0] for pp in rough_path] if rough_path else [stock_x]
        rough_lines = rough_turn_parallel_x(rough_path, external=external, x_stock=rough_start_x, x_target=min(xs) if external else max(xs), step_x=depth_per_pass, safe_z=safe_z, feed=feed, pause_enabled=pause_enabled, pause_distance=pause_distance, pause_duration=pause_duration, retract_cfg=cfg, pause_state=settings, lang=lang, undercut=undercut_mode, plunge_feed=plunge_feed, pull_wedge=pull_wedge, pull_unverified=unverified_step,
                                            axial_free=None if external else (lambda x, _z=min(z for _, z in rough_path): _internal_free_depth(settings, x + 0.1, _z)),
                                            short=(_short_transitions(settings, external, stock_x, tool_info, rough_path)
                                                   if external else _internal_short_transitions(settings, tool_info)))
        if rough_lines:
            rough_lines[0] = f"({gcode_comment('gcode.comment.abspanen_rough_parallel_z_movebased', lang)})"
        lines.extend(rough_lines)
    if mode_idx in (0, 2) and contour_name and settings is not None:
        # Nachweis fuer spaetere Schlichtsteps derselben Kontur: der Bereich
        # ueber der Schruppkontur ist geraeumt (radiale An-/Abfahrt, s. u.).
        settings.setdefault("_roughed_contours", set()).add((str(contour_name), external))
    if mode_idx in (0, 2):
        # LES-002: ein Schruppstep (oder der Schrupp-Anteil von "Schruppen +
        # Schlichten"), der keinen einzigen echten Schnittbefehl erzeugt (egal
        # ob wegen fehlender Bearbeitungsrichtung, einer nicht zyklustauglichen
        # Kontur ohne Schnittbereich in jedem Band, oder aus anderen Gruenden),
        # darf nicht als scheinbar gueltiges, aber leeres Programm durchgehen -
        # das war zuvor bestenfalls ein Kommentar/eine Warnung im G-Code, die
        # beim realen Abfahren leicht uebersehen wird.
        roughing_lines = lines[roughing_section_start:]
        has_cut = any(ln.startswith(("G1 ", "G71", "G72")) for ln in roughing_lines)
        if not has_cut:
            raise ValueError(
                "Abspanen-Schruppen erzeugt keinen einzigen Schnitt - Programmerzeugung "
                "abgebrochen. Bitte Bearbeitungsrichtung (Parallel X/Z), Kontur und "
                "Aufmass fuer diesen Step pruefen."
            )
        # LES-022: weder der G71/G72-Zyklus noch die Move-based Zustellungen
        # in rough_turn_parallel_x/z fuehren die reale Position laufend mit -
        # ein direkt anschliessender emit_approach()-Aufruf fuer den
        # Schlichtschritt (siehe unten) darf sich deshalb NICHT auf eine
        # Position von VOR dem Schruppen verlassen. Ohne diese Invalidierung
        # konnte ein veraltetes "bereits sicher"-Flag den noetigen Rueckzug
        # auf die sichere Ebene unterdruecken und stattdessen einen Eilgang
        # direkt durch das gerade stehengebliebene Restmaterial ausloesen
        # (reproduziert: Aussen-Operation vor einer kombinierten Innen-
        # rough_finish-Bohrung mit Move-based Fallback).
        # LES-022 (dritte Etappe): Ausnahme, wenn der kombinierte Zyklus
        # bereits ein abschliessendes G70 emittiert hat (`cycle_finish_done`)
        # - per rs274 empirisch bestaetigt, dass G70 IMMER exakt am letzten
        # Punkt der referenzierten Kontur endet, unabhaengig von den X/Z-
        # Parametern des vorangehenden G71/G72. Bei relief_mode=="full"
        # (die einzige Bedingung fuer cycle_finish_done) ist das genau
        # `finish_path[-1]`.
        if settings is not None:
            if cycle_finish_done:
                fx, fz = finish_path[-1]
                _motion_state(settings).record(fx, fz)
            elif rough_done:
                # G71/G72-Zyklus ohne abschliessendes G70 (reines Schruppen):
                # der Zyklus fuehrt alle Passes intern selbst aus, seine
                # tatsaechliche Endposition ist von aussen nicht bekannt.
                _motion_state(settings).clear()
            # else: der bewegungsbasierte Pfad (rough_turn_parallel_x/z) hat
            # seine tatsaechlich erreichte Endposition bereits selbst
            # eingetragen (LES-022, vierte Etappe, 2026-09-13) - hier NICHT
            # erneut ueberschreiben.
    material_key = (str(contour_name), external) if contour_name else None
    own_record: Optional[Dict[str, object]] = None
    if mode_idx in (0, 2) and settings is not None:
        # Materialstand nach dem Schruppen (Vorraeumen beim Schlichten, auch
        # fuer spaetere Schlichtsteps derselben Kontur): die tatsaechlich
        # ausgegebenen Vorschubstrecken dieses Steps (Schruppen; ein
        # separater Freistichdurchgang wird unten ergaenzt - er muss den
        # Materialstand nach dem Schruppen bereits sehen, F3). G71/G72
        # schruppen bis auf ihr Profil plus D.
        cuts = _feed_segments(lines[roughing_section_start:])
        if strategy_code == "parallel_x" and cycle_plan is None and external:
            # Ausgeschriebenes Planschruppen aussen (2026-10-18): die Zuege sind radial (ohne Z-Ausdehnung) und blieben
            # im Materialstand unsichtbar - dort galt weiter das Rohmass. Jeder Zug raeumt das Band bis zur vorigen
            # Ebene. Innen bleibt es bei der konservativen Annahme (Folgestep faehrt ab der Bohrung an, 2026-10-05).
            cuts.extend(_radial_pass_bands(cuts, external, float_or_none((settings or {}).get("za"))))
        # Zyklus (2026-10-08): die tatsaechliche Bahn des Profilgangs - das um
        # D aequidistant versetzte, verlaengerte Zyklusprofil (`_cycle_envelope`),
        # nicht mehr die Kontur um (X-Aufmass, D) verschoben: an Kegeln und
        # Radien laesst der Zyklus weniger stehen als die ausgeschriebene Bahn.
        cycle_envelope: List[Tuple[Point, Point]] = list(cycle_plan["envelope"]) if cycle_plan is not None else []
        cuts.extend(cycle_envelope)
        # Geschruppt wurde auf `rough_target`: Fertigkontur ohne bzw. mit
        # Freistichen, nicht erreichbare Hinterschnitte ueberbrueckt. Ein
        # separater Freistichschnitt steckt in den Strecken.
        roughed_base = rough_target
        # Ohne Konturnamen gilt der Materialstand nur in diesem Step
        # (Schruppen + Schlichten); ein spaeterer Schlichtstep kann ihn nicht
        # zuordnen.
        own_record = _record_roughed_material(
            settings, material_key if material_key is not None else ("", external, id(p)),
            base=roughed_base, cuts=cuts, allow=(finish_allow_x, finish_allow_z))
    relief_tool_changed = False
    if relief_mode == "separate" and feature_path:
        _emit_relief_pass(lines, feature_path, feed, safe_z, settings, tool_num, spindle, p)
        relief_tool_changed = True
    if relief_tool_changed and mode_idx in (1, 2) and get_tool_number({"tool": p.get("undercut_tool", tool_num) or tool_num}) != tool_num:
        # Nach dem separaten Freistich mit eigenem Werkzeug schlichtet wieder
        # das Werkzeug des Steps (bisher blieb das Freistichwerkzeug stehen).
        append_tool_and_spindle(
            lines, tool_num, spindle, settings,
            spindle_mode=p.get("spindle_mode"), spindle_max_rpm=p.get("spindle_max_rpm"),
            cutting_speed=p.get("cutting_speed"), css_start_diameter=abs(stock_x),
        )
    if own_record is not None and relief_tool_changed:
        own_record["cuts"] = merge_material_cuts(_feed_segments(lines[roughing_section_start:]) + cycle_envelope)
    # LES-018: ein REINER Schlichtstep (eigene Operation, typischerweise eigenes
    # Werkzeug) darf den Kontur-Sub eines FRUEHEREN, separaten Schruppschritts
    # per G70 wiederverwenden, statt die Fertigkontur nochmal explizit als G1/
    # G2/G3-Liste auszugeben - aber NUR, wenn dieser exakte Sub (dieselbe
    # Kontur, dieselbe Aussen-/Innenseite) bereits nachweislich per G71/G72
    # zyklisch definiert wurde (_cycle_defined_subs; bei Innenbearbeitung, die
    # G71/G72 nie nutzt, bleibt die Menge fuer diese Seite leer - der Fallback
    # greift automatisch) und keine Werkzeugradiuskorrektur noetig ist (der
    # bestehende G70-Pfad der kombinierten Schruppen+Schlichten-Ausgabe
    # unterstuetzt diese ebenfalls nicht, siehe oben). mode_idx == 2
    # (kombiniert) bleibt bewusst aussen vor: das ist bereits der bestehende,
    # separat abgesicherte Pfad ueber cycle_finish_done.
    # Liefert die Werkzeugtabelle die Kantenwinkel I/J, muss die Schneidplatte
    # entlang der ganzen Schlichtkontur frei bleiben (G1/G2/G3 wie G70) - auch
    # ohne Hinterschnitt, z. B. Freistich mit senkrechter Wand oder neutrales
    # Werkzeug vor einer Schulter. Ohne I/J unveraendert.
    finish_wedge = insert_wedge(tool_info)
    finish_check_points = rough_contour_path if relief_mode == "ignore" else finish_path
    # Vorraeumen (2026-10-01): was das Schruppen nicht erreicht hat (Freistich
    # bei "Ignorieren"/"Nur Schlichten", Hinterschnitt, den das
    # Schruppwerkzeug stehen liess ...), raeumt das Schlichtwerkzeug je
    # Bereich in begrenzten Zustellungen bis aufs Schlichtaufmass vor - nie
    # mehr in voller Tiefe im Schlichtschnitt. Massgeblich ist der aus den
    # Schruppstrecken bekannte Materialstand.
    preclear: List[Dict[str, object]] = []
    if material_key is not None and settings is not None:
        records = settings.get("_roughed_material", {}).get(material_key) or []
    else:
        records = [own_record] if own_record is not None else []
    own_cuts = _feed_segments(lines[roughing_section_start:])
    if mode_idx in (1, 2) and not cycle_finish_done and not records:
        # Kein Schruppstep derselben Kontur: Materialstand unbekannt. Eine
        # Kontur ohne Hinterschnitt schlichtet wie bisher; ein Hinterschnitt
        # (auch ein Freistich), den nicht dieser Step selbst geraeumt hat
        # (separater Freistichschnitt), wird nicht als leer angenommen.
        valleys = _undercut_valleys(finish_check_points, external)
        if valleys:
            unknown = _preclear_regions(
                [{"base": _bridge_valleys(finish_check_points, external, valleys), "cuts": [], "allow": (0.0, 0.0)}],
                finish_check_points, external=external, stock_x=stock_x, extra_cuts=own_cuts)
            if unknown:
                region = unknown[0]
                rim = next((v["x_rim"] for v in valleys
                            if min(v["z_front"], v["z_back"]) - 1e-6 <= region["z_front"]
                            and region["z_back"] <= max(v["z_front"], v["z_back"]) + 1e-6), region["x_material"])
                raise LocalizedValueError("message.abspanen.finish_undercut_material_unknown",
                                          z_front=region["z_front"], z_back=region["z_back"],
                                          x_material=float(rim), x_finish=region["x_finish"])
    if mode_idx in (1, 2) and not cycle_finish_done and records:
        preclear = _preclear_regions(records, finish_check_points, external=external, stock_x=stock_x,
                                     extra_cuts=own_cuts)
    if preclear:
        first = preclear[0]
        info = {"z_front": first["z_front"], "z_back": first["z_back"],
                "x_material": first["x_material"], "x_finish": first["x_finish"]}
        if not bool(p.get("allow_undercut", False)):
            raise LocalizedValueError("message.abspanen.finish_material_not_roughed", **info)
        if finish_wedge is None:
            # Klasse B: ohne gueltige I/J laesst sich nicht nachweisen, dass die Platte in den
            # Hinterschnitt passt. Ohne Freigabe Ablehnung wie bisher; mit Freigabe entfaellt nur
            # diese Passpruefung (Ueberhang und alle uebrigen Pruefungen bleiben).
            gate_unverified(settings, "message.abspanen.preclear_needs_tool_angles", tool=tool_num,
                            skipped=("undercut_fit", "pull_clearance"), tool_info=tool_info, **info)
        if not z_monotonic_front_to_back(finish_check_points):
            raise LocalizedValueError("message.abspanen.undercut_overhang")
        for region in preclear:
            # Je verbliebenem Bereich: passt die Platte des Schlichtwerkzeugs
            # hinein? Sonst Ablehnung mit Bereich und Kantenwinkel.
            found = None if finish_wedge is None else wedge_clearance_violation(
                finish_check_points, external, finish_wedge, z_range=(region["z_back"], region["z_front"]))
            if found is not None:
                gate_unverified(settings, _preclear_fit_key(found), tool=tool_num, skipped=("undercut_fit",),
                                reason=REASON_CONFLICT, tool_info=tool_info,
                                z_front=region["z_front"], z_back=region["z_back"], x_material=region["x_material"],
                                x_finish=region["x_finish"], x=found["x"], z=found["z"],
                                needed=abs(found["needed"]), available=abs(found["available"]))
        _reject_nose_outside_cutting_side(settings, tool_num, external)
        raw_preclear = p.get("preclear_depth")
        preclear_depth = None if raw_preclear in (None, "") else finite_float(raw_preclear, "ABSPANEN preclear_depth")
        if preclear_depth is None or float(f"{preclear_depth:.3f}") <= 0.0:
            raise LocalizedValueError("message.abspanen.preclear_depth_missing", **info)
        for region in preclear:
            values = {key: f"{float(region[name]):.3f}" for key, name in (
                ("z_front", "z_front"), ("z_back", "z_back"), ("x_from", "x_material"), ("x_to", "x_bottom"))}
            lines.append(f"({gcode_comment('gcode.comment.relief_preclear', lang, depth=f'{preclear_depth:.3f}', **values)})")
            # Laengs in Baendern wie das Laengsschruppen (Zustellung am
            # Durchmesser, gleichmaessig, keine tiefer als preclear_depth),
            # jeder Schnitt radial angefahren, Flanke mit Eintauchvorschub,
            # Nachziehen an der Kontur mit dem geprueften Keil.
            region_lines = rough_turn_parallel_x(
                region["path"], external=external, x_stock=region["x_material"], x_target=region["x_bottom"],
                step_x=preclear_depth, safe_z=safe_z, feed=feed, pause_enabled=pause_enabled,
                pause_distance=pause_distance, pause_duration=pause_duration, retract_cfg=cfg,
                pause_state=settings, lang=lang, undercut=True, plunge_feed=plunge_feed,
                pull_wedge=finish_wedge, enclosed=True, retract_stock_x=stock_x,
                pull_unverified=finish_wedge is None,
            )
            lines.extend(region_lines[1:])
    # Liefert die Werkzeugtabelle die Kantenwinkel I/J, muss die Schneidplatte
    # entlang der ganzen Schlichtkontur frei bleiben (s. o.).
    if (mode_idx in (1, 2) and finish_wedge is not None and finish_check_points
            and z_monotonic_front_to_back(finish_check_points)):
        _reject_tool_clearance(finish_check_points, external, finish_wedge, tool_num, settings)
    can_reuse_cycle_sub = (
        not preclear
        and mode_idx == 1
        and output_preference != "prefer_explicit"
        and contour_sub_num is not None
        and (not compensation_command or nose_disabled)
        and settings is not None
        and (contour_sub_num, external) in settings.get("_cycle_defined_subs", set())
    )
    if can_reuse_cycle_sub:
        lines.append(f"({gcode_comment('gcode.comment.finish_contour_g70_reuse', lang)})")
        emit_approach(lines, stock_x, safe_z, settings)
        activate_pending_css(lines, settings)
        lines.append(f"G70 Q{contour_sub_num} X{stock_x:.3f} Z{safe_z:.3f}")
        suspend_css(lines, settings)
        # LES-022 (dritte Etappe): G70 endet nachweislich (rs274-Verifikation,
        # siehe oben) exakt am letzten Punkt der referenzierten Kontur -
        # hier immer die eigene Fertigkontur dieses (reinen) Schlichtschritts.
        if settings is not None:
            finish_points = rough_contour_path if relief_mode == "ignore" else finish_path
            if finish_points:
                fx, fz = finish_points[-1]
                _motion_state(settings).record(fx, fz)
    elif mode_idx in (1, 2) and not cycle_finish_done:
        lines.append(f"({gcode_comment('gcode.comment.finish_contour', lang)})")
        finish_points = rough_contour_path if relief_mode == "ignore" else finish_path
        if compensation_command and len(finish_points) >= 2 and finish_points[0][1] < finish_points[-1][1] - 1e-9:
            # Geschlichtet wird in Definitionsrichtung. Hinten -> vorn (+Z)
            # liegt das Werkstueck auf der anderen Seite des Weges: aussen
            # G41.1, innen G42.1. Bis 2026-09-30 immer aussen G42.1/innen
            # G41.1 - der Schneidenmittelpunkt lag dann 2r im Teil.
            swap = {"G41.1": "G42.1", "G42.1": "G41.1"}
            code, rest = compensation_command.split(" ", 1)
            compensation_command = f"{swap[code]} {rest}"
        shadowed = _external_shadowed_finish_ends(finish_points) if external else {}
        radial_x = None
        if shadowed:
            # Hinterschnitt hinter groesserem Ø (2026-09-30): statt axial
            # durchs Teil radial in der bereits geraeumten Spalte an- bzw.
            # abfahren, in Z nur ausserhalb des Rohteils. Nur mit Option,
            # passendem Keil (Schlichtkontur oben geprueft) und nachweislich
            # geschruppter Kontur (dieser Step oder frueherer Schruppstep).
            roughed = mode_idx == 2 or (
                contour_name and settings is not None
                and (str(contour_name), external) in settings.get("_roughed_contours", set())
            )
            wedge_ok = finish_wedge is not None and z_monotonic_front_to_back(finish_points)
            if not (bool(p.get("allow_undercut", False)) and wedge_ok):
                if bool(p.get("allow_undercut", False)) and finish_wedge is None and z_monotonic_front_to_back(finish_points):
                    # Klasse B: radiale An-/Abfahrt ist berechenbar, die Plattenpassung ohne I/J nicht.
                    first_name, first_info = next(iter(shadowed.items()))
                    gate_unverified(settings, f"message.abspanen.finish_{first_name}_shadowed", tool=tool_num,
                                    skipped=("undercut_fit",), tool_info=tool_info, **first_info)
                else:
                    _reject_external_shadowed_finish_end(finish_points)
            if not roughed:
                name, info = next(iter(shadowed.items()))
                raise LocalizedValueError(f"message.abspanen.finish_{name}_shadowed_not_roughed", **info)
            radial_x = resolve_retract_targets(cfg, external=True, current_x=stock_x, current_z=safe_z, safe_z=safe_z)[0]
            if radial_x is None:
                raise LocalizedValueError("message.abspanen.undercut_needs_retract")
        # F2 (Praxis-Audit 2026-10-02): steht hinter dem Konturende bzw. vor
        # dem Konturanfang (Fahrtrichtung) noch Material ueber dem
        # Konturdurchmesser - typisch Rohteil vor dem Abstich -, lief der
        # Schneidenkreis r in diese Stirn, der Rueckzug radial im Eilgang mit r
        # Eingriff heraus bzw. die Korrektur-Anfahrt kehrte an der fertigen
        # Kante um (Kerbe 2r). Jetzt wird diese Stirn als Planflaeche mit
        # aktiver Korrektur bis ueber das Material geschlichtet (konkave Ecke,
        # kein Ueberlauf) und erst dort abgewaehlt bzw. radial angefahren.
        end_material = start_material = None
        face_x = None
        # Nur mit bekanntem Materialstand dieser Kontur (Schruppen in diesem
        # oder einem vorherigen Step): ohne ihn setzt LES - wie bisher beim
        # reinen Schlichten einer Kontur ohne Hinterschnitt - ein vorgedrehtes
        # Teil voraus und erfindet kein Material hinter dem Konturende.
        if external and len(finish_points) >= 2 and records:
            end_material = _end_under_material(finish_points, True, settings, True, stock_x)
            start_material = _end_under_material(finish_points, False, settings, True, stock_x)
            if start_material is not None:
                # Anfahrt ausserhalb des Materials (Rueckzugs-Ø), mindestens
                # 1 mm radial ueber dem Material.
                face_x = resolve_retract_targets(cfg, external=True, current_x=stock_x, current_z=safe_z,
                                                 safe_z=safe_z)[0]
                if face_x is None or face_x < start_material + 2.0:
                    face_x = start_material + 2.0
        nose_r = float(tool_info["radius_mm"]) if (tool_info is not None and compensation_command
                                                    and not nose_disabled) else 0.0
        profile_start_x, profile_start_z = finish_points[0]
        if start_material is not None:
            # Eilgang ueber dem Material bis vor die Stirn, Korrektur ein,
            # radial auf den Material-Ø, axial an die Stirn, die Stirn hinunter.
            entry_x, entry_z = face_x, profile_start_z + max(1.0, 4.0 * nose_r + 0.5)
        elif external and "start" in shadowed:
            entry_x, entry_z = radial_x, profile_start_z
        elif external:
            entry_x, entry_z = _finish_entry_point(finish_points, safe_z)
        else:
            # Innen immer zuerst auf XRI axial bis zur Z-Lage des
            # Konturstarts fahren. Erst dort wird radial auf den
            # Schnittdurchmesser zugestellt. Damit bleibt die Schneide beim
            # tiefen axialen Eilgang auf der konfigurierten XRI-Ebene.
            entry_x = resolve_internal_safe_x(settings)
            entry_z = profile_start_z
            # Konturanfang im Werkstueck (unter der Rohteilstirn, z. B. rueckwaerts an einer Endwand): der Bereich vor
            # dem Anfang gilt fuer die Eintrittspruefung als Material; vor der Stirn liegt er in Luft.
            stock_front = float_or_none((settings or {}).get("za"))
            entry_in_part = stock_front is None or profile_start_z < stock_front - 1e-6
            if entry_x is None:
                raise ValueError("Innen-Schlichtanfahrt erfordert ein gueltiges XRI.")
            if compensation_command and not nose_disabled:
                # Eintritt so legen, dass der Schneidenkreis nicht hinter die Kontur greift (2026-10-15)
                entry_z = _comp_entry_z(float(entry_x), entry_z, finish_points, nose_r, compensation_command,
                                        entry_in_part)
                emitted_entry_x = float(f"{entry_x:.3f}")
                emitted_start_x = float(f"{profile_start_x:.3f}")
                lead_distance = (emitted_start_x - emitted_entry_x) / 2.0
                tool_diameter = float(f"{float(tool_info['radius_mm']) * 2:.4f}")
                if lead_distance <= tool_diameter:
                    raise ValueError(
                        "Einfahrweg der Werkzeugradiuskorrektur: radialer Weg "
                        "von XRI bis zum Konturstart muss laenger als der "
                        "Werkzeugdurchmesser sein."
                    )
        # War zuvor ein einzelner diagonaler G0 (X und Z gleichzeitig) direkt aus der
        # jeweils vorherigen Position - potenziell noch im/am Rohteil bzw. in der
        # Futter-Sperrzone. emit_approach() prueft das (WARN-Zeilen) und faehrt bei
        # Bedarf erst Z, dann X auf die sichere Ebene, bevor der eigentliche
        # Kontur-Einfahrpunkt angefahren wird - dieselbe Absicherung, die die
        # Schrupp-Zustellung oben bereits nutzt.
        if external and ("start" in shadowed or start_material is not None):
            emit_approach(lines, entry_x, safe_z, settings)
            validate_chuck_segment(settings, (entry_x, safe_z), (entry_x, entry_z))
            lines.append(f"G0 Z{entry_z:.3f}")
        elif not external:
            # Innen (2026-10-07): auf XRI im Eilgang nur so tief, wie XRI laut
            # Materialstand (vorherige Steps, eigenes Schruppen) frei ist - z. B.
            # Z-Aufmass ueber einem Bohrerspitzenkegel; den Rest im Vorschub.
            free_z = _internal_free_depth(settings, entry_x, entry_z)
            if free_z is not None and free_z > entry_z + 1e-6:
                emit_approach(lines, entry_x, free_z, settings)
                lines.append(f"G1 Z{entry_z:.3f} F{feed:.3f}")
            else:
                emit_approach(lines, entry_x, entry_z, settings)
        else:
            emit_approach(lines, entry_x, entry_z, settings)
        activate_pending_css(lines, settings)
        if compensation_command and not nose_disabled:
            # Innen und - seit 2026-10-16 - aussen: Beginn der korrigierten Bahn fuer Ausgabe wie geprueft, Ersatzkehle,
            # Planung der Abwahl und vollstaendige Bahnpruefung.
            exit_line_index = len(lines)
            comp_start = (float(f"{entry_x:.3f}"), float(f"{entry_z:.3f}"))
            if external:
                # Aussen faehrt der Eintritt immer radial aus dem freien Raum ueber der Kontur an; Rohteil hinter einem
                # Konturende unter dem Rohteil-Durchmesser begrenzen die erzeugten Anfahrelemente selbst (geprueft).
                # Die Verlaengerung des ersten Elements rueckwaerts als Material (innen) waere hier Luft - z. B. die
                # Anfahrt auf Rohteil-Ø rueckwaerts (2026-10-16, Scheintreffer "entry_gouge").
                entry_in_part = False
            if relief_comp_check:
                comp_line_index = len(lines)
            lines.append(compensation_command)
        compensated = bool(compensation_command and not nose_disabled)
        # Innen beginnt auch ohne Kompensation am XRI-Punkt: die erste
        # Profilbewegung stellt radial im Bearbeitungsvorschub zu. Ein G0
        # von der vorhandenen Bohrung bis auf Fertigdurchmesser koennte bei
        # einem separaten Schlichtstep noch vorhandenes Aufmass treffen.
        prev_point = ((entry_x, entry_z) if compensated or not external or "start" in shadowed
                      or start_material is not None else None)
        end_x_c, end_z_c = finish_points[-1]
        lead_in_points = ([(start_material, entry_z), (start_material, profile_start_z),
                           (profile_start_x, profile_start_z)] if start_material is not None else [])
        lead_out_points = [(end_x_c, end_z_c), (end_material, end_z_c)] if end_material is not None else []
        lead_in = [{"type": "line", "p1": a, "p2": b} for a, b in zip(lead_in_points, lead_in_points[1:])]
        lead_out = [{"type": "line", "p1": a, "p2": b} for a, b in zip(lead_out_points, lead_out_points[1:])]
        for segment in lead_in + lead_out:
            validate_chuck_segment(settings, segment["p1"], segment["p2"])
        if contour_variants and relief_mode != "ignore":
            finish_primitives = contour_variants["finish_primitives"] or []
            finish_primitives = _reachable_fillets(lines, finish_primitives, exit_line_index, compensation_command,
                                                   tool_info, lang, external)
            _emit_finish_primitives(lines, lead_in + list(finish_primitives) + lead_out, feed=feed,
                                    initial_pos=prev_point, as_emitted=exit_line_index is not None)
            if finish_points:
                prev_point = (end_material, end_z_c) if lead_out else finish_points[-1]
        elif primitives and not contour_variants:
            reachable = _reachable_fillets(lines, primitives, exit_line_index, compensation_command, tool_info, lang,
                                           external)
            _emit_finish_primitives(lines, lead_in + list(reachable) + lead_out, feed=feed, initial_pos=prev_point,
                                    as_emitted=exit_line_index is not None)
            prev_point = tuple((lead_out or primitives)[-1]["p2"])
        else:
            finish_points = lead_in_points[:-1] + list(finish_points) + lead_out_points[1:]
            for idx, (x, z) in enumerate(finish_points):
                current_point = (x, z)
                if idx == 0 and compensation_command and not nose_disabled and abs(entry_z - z) <= 1e-9 and abs(entry_x - x) <= 1e-9:
                    continue
                if current_point != prev_point:
                    lines.append(f"G1 X{x:.3f} Z{z:.3f} F{feed:.3f}")
                    prev_point = current_point
        # Nullbewegung vermeiden: wenn der letzte Konturpunkt bereits auf
        # safe_z liegt (z. B. Kontur endet an der Stirnflaeche bei Z0, safe_z
        # ebenfalls 0), ist der Rueckzug bereits erreicht - ein zusaetzliches
        # G0 auf dieselbe Position ist eine bedeutungslose Nullbewegung.
        suspend_css(lines, settings)
        if not external:
            # X is a diameter. Validate the emitted coordinates, including
            # the physical length required after cancelling compensation.
            retract_x = float(f"{resolve_internal_safe_x(settings):.3f}")
            end_x, end_z = (float(f"{value:.3f}") for value in prev_point)
            radial_distance = (end_x - retract_x) / 2
            if radial_distance < 0:
                raise ValueError("Innen-Schlichtrueckzug muss radial nach innen erfolgen.")
            compensated = bool(compensation_command and not nose_disabled)
            cancel_z = end_z
            if compensated and radial_distance > 0:
                lead = _internal_end_lead_out(finish_points, end_x, end_z, retract_x, settings, stock_x,
                                              float(tool_info["radius_mm"]), compensation_command)
                if lead is not None:
                    face_x, cancel_z = lead
                    lines.append(f"G1 X{face_x:.3f} Z{end_z:.3f} F{feed:.3f}")
                    end_x = face_x
                    radial_distance = (end_x - retract_x) / 2
            if compensated:
                tool_diameter = float(f"{float(tool_info['radius_mm']) * 2:.4f}")
                if radial_distance <= tool_diameter:
                    raise ValueError("Abwahl der Werkzeugradiuskorrektur: radialer Weg bis XRI "
                                     "muss laenger als der Werkzeugdurchmesser sein.")
                if exit_line_index is not None and comp_start is not None:
                    cancel_z = _comp_exit_cancel_z(lines[exit_line_index:], comp_start, retract_x, end_z, cancel_z,
                                                   float(tool_info["radius_mm"]))
            validate_chuck_segment(settings, (end_x, end_z), (retract_x, cancel_z))
            validate_chuck_segment(settings, (retract_x, cancel_z), (retract_x, safe_z))
            if compensated:
                lines.append("G40")
                if abs(cancel_z - end_z) > 1e-9:
                    lines.append(f"G1 X{retract_x:.3f} Z{cancel_z:.3f} F{feed:.3f}")
                    end_z = cancel_z
                else:
                    lines.append(f"G1 X{retract_x:.3f} F{feed:.3f}")
            elif radial_distance > 0:
                lines.append(f"G0 X{retract_x:.3f}")
            if abs(end_z - safe_z) > 1e-6:
                lines.append(f"G0 Z{safe_z:.3f}")
            # LES-022 (dritte Etappe): Innen-Schlichtrueckzug endet immer auf
            # XRI/safe_z (siehe obige Retract-Logik - X faehrt immer auf
            # retract_x, Z immer auf safe_z, unabhaengig davon, ob die
            # jeweilige Einzelbewegung als Nullbewegung uebersprungen wurde).
            if settings is not None:
                _motion_state(settings).record(retract_x, safe_z)
        elif "end" in shadowed:
            # Ende hinter groesserem Ø: radial in der geraeumten Spalte heraus,
            # dann ausserhalb des Rohteils in Z.
            if compensation_command and not nose_disabled:
                lines.append("G40")
            lines.append(f"G0 X{radial_x:.3f}")
            lines.append(f"G0 Z{safe_z:.3f}")
            if settings is not None:
                _motion_state(settings).record(radial_x, safe_z)
        else:
            # Korrektur vor dem Rueckzug abwaehlen: mit aktiver Korrektur
            # versetzte LinuxCNC den axialen Eilgang um r zur Werkstueckseite
            # (Befund 2026-09-30: streifte eine vordere Kante auf Rohmass).
            if compensation_command and not nose_disabled:
                # Die Abwahlbewegung zuerst radial nach aussen: der Schneiden-
                # kreis liegt am Konturende tangential an; axial nach vorn
                # streifte er eine Kante am Konturende (Befund 2026-09-30,
                # rueckwaerts geschlichtete Kontur bis zur vorderen Kante).
                exit_x = resolve_retract_targets(cfg, external=True, current_x=stock_x, current_z=safe_z, safe_z=safe_z)[0]
                radial = exit_x is not None and prev_point is not None and exit_x > prev_point[0] + 1e-6
                exit_z = float(f"{prev_point[1]:.3f}") if prev_point is not None else None
                cancel_z = exit_z
                if radial and exit_line_index is not None and comp_start is not None:
                    # 2026-10-16 (lokal rs274 + Materialmodell): mit Q-Versatz dz <= 0 legte der Eilgang nach G40 den
                    # Schneidenkreis hinter die Endstirn ins Rohteil (bis 1,27 mm) - Abwahl wie innen planen.
                    cancel_z = _comp_exit_cancel_z(lines[exit_line_index:], comp_start, float(f"{exit_x:.3f}"), exit_z,
                                                   exit_z, float(tool_info["radius_mm"]))
                lines.append("G40")
                if radial:
                    lines.append(f"G0 X{exit_x:.3f}" + (f" Z{cancel_z:.3f}" if abs(cancel_z - exit_z) > 1e-9 else ""))
                    prev_point = (exit_x, cancel_z)
            if not (prev_point is not None and abs(prev_point[1] - safe_z) <= 1e-6):
                lines.append(f"G0 Z{safe_z:.3f}")
            # LES-022 (dritte Etappe): Aussen-Schlichtrueckzug bewegt nur Z
            # auf safe_z (siehe oben) - X bleibt auf dem letzten Konturpunkt.
            if settings is not None and prev_point is not None:
                _motion_state(settings).record(prev_point[0], safe_z)
    if comp_line_index is not None and comp_start is not None:
        _verify_emitted_relief_compensation(lines[comp_line_index:], comp_start, tool_num,
                                            float(tool_info["radius_mm"]), compensation_command.split()[0],
                                            entry_extension=entry_in_part)
    elif exit_line_index is not None and comp_start is not None and external:
        # Aussenschlichten mit Korrektur (2026-10-16): dieselbe vollstaendige Pruefung, Materialseite aussen (Werkzeug
        # von der Achse weg); lokal lehnte rs274 sonst 240 von 720 Programmen ab bzw. akzeptierte Ueberabtrag.
        _verify_emitted_relief_compensation(lines[exit_line_index:], comp_start, tool_num,
                                            float(tool_info["radius_mm"]), compensation_command.split()[0],
                                            family="external_comp", entry_extension=entry_in_part, internal=False,
                                            entry_air=1 if start_material is not None else 0)
    elif exit_line_index is not None and comp_start is not None:
        # Innenschlichten ohne Freistich (2026-10-15): dieselbe vollstaendige Pruefung der ausgegebenen korrigierten
        # Bahn (Eintritt, Ecken, Boegen, Abwahl) - lokal lehnte rs274 sonst bei r=0,8 aufgebrauchte Segmente ab.
        _verify_emitted_relief_compensation(lines[exit_line_index:], comp_start, tool_num,
                                            float(tool_info["radius_mm"]), compensation_command.split()[0],
                                            family="internal_comp", entry_extension=entry_in_part)
    if mode_idx in (1, 2) and settings is not None and finish_check_points:
        # Praxis-Audit 2026-10-02 (F6): auch der Schlicht-Anteil (Vorraeumen
        # und Schlichtschnitt) schreibt den Materialstand fort - ein weiterer
        # Schlichtstep derselben Kontur wurde sonst abgelehnt bzw. raeumte
        # bereits Geraeumtes erneut vor. Geschlichtet ist genau die
        # Schlichtkontur dieses Steps (ohne Freistich bei "Ignorieren").
        finish_cuts = _feed_segments(lines[roughing_section_start:])
        if any(line.startswith("G70 ") for line in lines[roughing_section_start:]):
            # G70 faehrt die Schlichtkontur im Unterprogramm - keine G1-Zeilen hier; ohne diese Strecken blieb das
            # Schlichtaufmass im Materialstand stehen (2026-10-18, z. B. Ø30,2 statt Ø30,0 nach G71 + G70).
            finish_cuts = finish_cuts + list(zip(finish_check_points, finish_check_points[1:]))
        _record_roughed_material(
            settings, material_key if material_key is not None else ("", external, id(p)),
            base=finish_check_points, cuts=finish_cuts, allow=(0.0, 0.0),
        )["finished"] = True
    if not external:
        through = internal_motion_through_material(
            settings, list(approach_moves) + _motion_segments(lines[motion_start:], motion_from), prior_cuts,
            (contour_variants or {}).get("finish_points") or finish_path,
            planned=(planned_path or rough_path) if mode_idx in (0, 2) else None)
        if through is not None:
            key = ("message.abspanen.internal_rapid_through_material" if through["kind"] == "rapid"
                   else "message.abspanen.internal_feed_beyond_contour")
            raise LocalizedValueError(key, x=round(through["x"], 3), z=round(through["z"], 3),
                                      x_free=round(through["x_free"], 3))
    return lines


__all__ = [
    "LEADOUT_LENGTH_DEFAULT",
    "RetractCfg",
    "Segment",
    "compute_pass_x_levels",
    "contour_sub_from_points",
    "contour_sub_from_primitives",
    "generate_abspanen_gcode",
    "get_retract_cfg",
    "intersect_segment_with_x_band",
    "merge_intervals",
    "rough_turn_parallel_x",
    "rough_turn_parallel_z",
    "segments_from_polyline",
]
