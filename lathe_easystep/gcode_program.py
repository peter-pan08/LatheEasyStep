from __future__ import annotations

import math
import re
import textwrap
from copy import deepcopy

from .numeric import validate_finite_data
from typing import Dict, List, Optional, Tuple

from .checks import (format_warning, thread_tool_data_state, validate_program_setup,
                     validate_tool_table_completeness)
from .comments import unnumbered_comment
from .contour_logic import (
    RELIEF_UNDECIDED,
    build_contour_variants,
    contour_relief_problems,
    normalize_thread_relief_mode,
    relief_fit_rank,
    relief_problem,
    relief_unassigned_problem,
    relief_proposals,
    relief_source_spec,
    thread_relief_binding,
    thread_core_diameter,
)
from .gcode_drill import generate_drill_gcode, resolve_drill_mode
from .preview_geometry import drill_tip_length
from .gcode_face import generate_face_gcode
from .gcode_groove import generate_groove_gcode, groove_center_from_ref, groove_sub_definition
from .gcode_keyway import generate_keyway_gcode
from .gcode_roughing import (
    _motion_segments,
    _record_roughed_material,
    contour_sub_from_points,
    face_material_cuts,
    contour_sub_from_primitives,
    generate_abspanen_gcode,
    operation_machines_relief,
)
from .gcode_safety import (
    append_initial_tool_check,
    append_tool_and_spindle,
    emit_approach,
    emit_safe_retract_for_op,
    estimate_operation_end_pos,
    external_step_audit,
    get_end_park_lines,
    get_machine_limit_warnings,
    _motion_state,
    _toolchange_position_is_les,
    get_safe_position_for_mode,
    validate_external_retract_clearance,
)
from .gcode_thread import generate_thread_gcode
from .nc_arc import first_invalid_arc
from .tool_geometry_gate import (
    ACK_COLLECT, ACK_KEY, GATE_KEY, MODE_ACK, GeometryFinding, GeometryGate, GeometryReview,
    REASON_CONFLICT, UnverifiedToolGeometryError, digest as geometry_digest, gate_for, gate_unverified, make_gate,
)
from . import stock_state
from .stock_geometry import is_finishing_mode as stock_is_finishing, normalize_settings as normalize_stock_settings, partial_round_contour_hit
from .gcode_utils import (
    REQUIRED_KEYS,
    work_coordinate_system,
    LocalizedValueError,
    localized_cause,
    clean_path,
    emit_coolant,
    float_or_none,
    gcode_comment,
    get_tool_number,
    is_internal_side,
    is_left_hand,
    primitives_to_points,
    require,
    require_positive,
    require_tool,
    sanitize_comment_text,
)
from .machine_limits import (
    DRAFT_ACK_KEY as MACHINE_DRAFT_ACK_KEY,
    REPORT_SINK_KEY as MACHINE_REPORT_SINK_KEY,
    SETTINGS_KEY as MACHINE_LIMITS_KEY,
    SEV_VIOLATION as MACHINE_VIOLATION,
    MachineDraftRequired,
    build_report as build_machine_report,
    check_operations as check_machine_operations,
    correction_direction,
    header_lines as machine_header_lines,
    offsets_from_settings as machine_offsets,
)
from .machine_scan import scan as scan_machine
from .jaw_limit import jaw_limit, nose_center_offset, operation_is_external, tool_nose, tool_reach_min_z
from .tool_geometry import insert_wedge
from .model import OpType, Operation


def _active_retract_mode_for_op(op: Operation) -> str:
    params = op.params or {}
    if op.op_type == OpType.THREAD and is_internal_side(params.get("orientation", 0)):
        return "internal"
    if op.op_type == OpType.ABSPANEN and is_internal_side(params.get("side", 0)):
        return "internal"
    if op.op_type == OpType.GROOVE and int(float(params.get("lage", 0) or 0)) == 1:
        # Mantel - Innen (ID): Werkzeug arbeitet in der Bohrung, Rueckzug ueber
        # XRI/ZRI statt der aussenbezogenen XRA/ZRA (mit automatischem Fallback,
        # falls XRI/ZRI nicht gesetzt sind, siehe gcode_safety.get_safe_position).
        return "internal"
    return "external"


def gcode_from_path(path, feed: float, safe_z: float) -> List[str]:
    lines: List[str] = []
    if not path:
        return lines
    x0, z0 = path[0]
    lines.append(f"G0 X{x0:.3f} Z{safe_z:.3f}")
    if len(path) > 1:
        lines.append(f"G1 Z{z0:.3f} F{feed:.3f}")
    for x, z in path[1:]:
        lines.append(f"G1 X{x:.3f} Z{z:.3f}")
    return lines


def gcode_for_turn(op: Operation, settings: Dict[str, object] | None = None) -> List[str]:
    settings = settings or {}
    p = op.params
    require_tool(p, "TURN")
    path = op.path or []
    if not path:
        raise LocalizedValueError("message.operation.geometry_missing", operation="TURN")
    validate_finite_data(p, "TURN")
    validate_finite_data(path, "TURN path")
    feed = float(p.get("feed", 0.2))
    safe_z = float(p.get("safe_z", 2.0))
    if float(f"{feed:.3f}") <= 0.0:
        raise ValueError("TURN: Vorschub muss auch nach Ausgaberundung groesser als null sein.")
    lines: List[str] = []
    append_tool_and_spindle(lines, get_tool_number(p), p.get("spindle"), settings)
    # Direktes "M8" ohne zugehoeriges "M9" - Kuehlmittel
    # blieb nach dieser (heute nur noch ueber alte gespeicherte Programme
    # erreichbaren) Operation dauerhaft an. `emit_coolant()` gibt immer explizit den aktuellen Sollzustand aus
    # (M7/M8/M9), wie alle anderen Operationstypen es bereits tun.
    emit_coolant(lines, p.get("coolant_mode", p.get("coolant", False)))
    lines.extend(gcode_from_path(path, feed, safe_z))
    return lines


def gcode_for_bore(op: Operation, settings: Dict[str, object] | None = None) -> List[str]:
    settings = settings or {}
    p = op.params
    require_tool(p, "BORE")
    path = op.path or []
    if not path:
        raise LocalizedValueError("message.operation.geometry_missing", operation="BORE")
    validate_finite_data(p, "BORE")
    validate_finite_data(path, "BORE path")
    feed = float(p.get("feed", 0.15))
    safe_z = float(p.get("safe_z", 2.0))
    if float(f"{feed:.3f}") <= 0.0:
        raise ValueError("BORE: Vorschub muss auch nach Ausgaberundung groesser als null sein.")
    lines: List[str] = []
    append_tool_and_spindle(lines, get_tool_number(p), p.get("spindle"), settings)
    # Siehe gcode_for_turn oben.
    emit_coolant(lines, p.get("coolant_mode", p.get("coolant", False)))
    lines.extend(gcode_from_path(path, feed, safe_z))
    return lines


def gcode_for_drill(op: Operation, settings: Dict[str, object] | None = None) -> List[str]:
    return generate_drill_gcode(
        op,
        settings,
        require=require,
        require_tool=require_tool,
        get_tool_number=get_tool_number,
        append_tool_and_spindle=append_tool_and_spindle,
        emit_coolant=emit_coolant,
        emit_approach=emit_approach,
    )


def gcode_for_groove(op: Operation, settings: Dict[str, object] | None = None) -> List[str]:
    return generate_groove_gcode(
        op,
        settings,
        require_tool=require_tool,
        get_tool_number=get_tool_number,
        append_tool_and_spindle=append_tool_and_spindle,
        emit_coolant=emit_coolant,
    )


def gcode_for_keyway(op: Operation, settings: Dict[str, object] | None = None) -> List[str]:
    return generate_keyway_gcode(op, settings, require=require, require_positive=require_positive)


def gcode_for_face(op: Operation, settings: Dict[str, object] | None = None) -> List[str]:
    return generate_face_gcode(
        op,
        settings,
        require_tool=require_tool,
        append_tool_and_spindle=append_tool_and_spindle,
        emit_coolant=emit_coolant,
        emit_approach=emit_approach,
        clean_path=clean_path,
    )


def gcode_for_thread(op: Operation, settings: Dict[str, object] | None = None) -> List[str]:
    return generate_thread_gcode(
        op,
        settings,
        require_tool=require_tool,
        get_tool_number=get_tool_number,
        append_tool_and_spindle=append_tool_and_spindle,
        emit_coolant=emit_coolant,
        emit_approach=emit_approach,
        sanitize_comment_text=sanitize_comment_text,
    )


def gcode_for_relief(op: Operation, settings: Dict[str, object] | None = None) -> List[str]:
    """Reiter "Freistich": der Freistich ist ein Konturmerkmal und wird von den zugeordneten Abspan-Steps mit
    deren Strategie gedreht (Modus "Separat"/"Voll in Kontur"); der Step selbst fuehrt keine Bewegung aus und traegt nur
    die Angabe der DIN-Kontur in den G-Code."""
    spec = op.params.get("_derived_relief")
    if not isinstance(spec, dict):
        return []
    lang = (settings or {}).get("lang")
    orientation = "Innen" if spec.get("internal") else "Aussen"          # wie der Gewinde-Step (THREAD_ORIENTATION_LABELS)
    variant = " " + gcode_comment("gcode.comment.thread.din_relief_short", lang) if spec.get("variant") == "short" else ""
    return ["(" + gcode_comment("gcode.comment.thread.din_relief", lang, norm=str(spec.get("norm", "DIN 76-1")),
                                size=str(spec["thread_size"]), orientation=orientation,
                                width=float(spec["width"]), depth=float(spec["depth"]), variant=variant) + ")",
            "(" + gcode_comment("gcode.comment.relief.face", lang, face_z=f"{float(spec['face_z']):.3f}") + ")"]


def gcode_for_operation(op: Operation, settings: Dict[str, object] | None = None) -> List[str]:
    settings = settings or {}
    if op.op_type == OpType.PROGRAM_HEADER:
        result: List[str] = []
    elif op.op_type == OpType.FACE:
        result = gcode_for_face(op, settings)
    elif op.op_type == OpType.CONTOUR:
        result = []
    elif op.op_type == OpType.TURN:
        result = gcode_for_turn(op, settings)
    elif op.op_type == OpType.BORE:
        result = gcode_for_bore(op, settings)
    elif op.op_type == OpType.DRILL:
        result = gcode_for_drill(op, settings)
    elif op.op_type == OpType.GROOVE:
        result = gcode_for_groove(op, settings)
    elif op.op_type == OpType.ABSPANEN:
        result = generate_abspanen_gcode(op.params, op.path, settings)
    elif op.op_type == OpType.THREAD:
        result = gcode_for_thread(op, settings)
    elif op.op_type == OpType.KEYWAY:
        result = gcode_for_keyway(op, settings)
    elif op.op_type == OpType.RELIEF:
        result = gcode_for_relief(op, settings)
    else:
        raise ValueError(f"Unbekannter Operationstyp: {op.op_type!r}")
    comment = sanitize_comment_text(unnumbered_comment(op.params.get("comment"))).strip()
    if comment:
        result.insert(0, f"(STEP: {comment})")
    return result


def _thread_start_is_free(thread_op: Operation, operations: List[Operation], settings: Dict[str, object],
                          contours: List[Tuple[bool, Dict[str, List]]]) -> bool:
    """Gewindestart und - mit Anlaufweg - der davor liegende G76-Startpunkt
    muessen beide im Freien liegen. Freistich, Einstich und Stirnseite sind
    jeweils zusammenhaengende Bereiche; liegen beide Punkte darin, liegt der
    ganze Anlaufweg darin."""
    p = thread_op.params
    try:
        start_z = float(p.get("thread_start_z", 0.0) or 0.0)
        approach = float(p.get("approach_length", 0.0) or 0.0)
    except (TypeError, ValueError):
        return True
    z_dir = 1.0 if is_left_hand(p.get("hand", 0)) else -1.0
    starts = [start_z] + ([start_z - z_dir * approach] if approach > 0.0 else [])
    return all(_thread_z_is_free(thread_op, z, operations, settings, contours) for z in starts)


def _thread_z_is_free(thread_op: Operation, start_z: float, operations: List[Operation], settings: Dict[str, object],
                      contours: List[Tuple[bool, Dict[str, List]]]) -> bool:
    """G76 stellt am Gewindestart bei
    jedem Zug im Eilgang radial bis zur Schnitttiefe zu. Der Start muss daher
    im Freien liegen: vor der (geplanten) Stirnseite, in einem Freistich,
    in einem Einstich bis mindestens Gewindetiefe oder vor einem kleineren
    (aussen) bzw. groesseren (innen) Konturabschnitt."""
    p = thread_op.params
    tol = 1e-3
    try:
        r_major = float(p.get("major_diameter", 0.0) or 0.0) / 2.0
        pitch = float(p.get("pitch", 0.0) or 0.0)
        depth = float(p.get("thread_depth", 0.0) or 0.0) or 0.6134 * pitch
    except (TypeError, ValueError):
        return True
    internal = is_internal_side(p.get("orientation", 0))
    r_core = r_major - depth
    if internal:
        # Innengewinde-Kern D1 aus der zentralen Gewindegeometrie (wie
        # Freistich-Zuordnung und Bohrungswarnung), nicht aus der Schnitttiefe.
        core = thread_core_diameter({"diameter": 2.0 * r_major}, thread_op)
        if core is not None:
            r_core = core / 2.0
    fronts = [float(settings["za"])] if settings.get("za") not in (None, "") else []
    for op in operations:
        if op.op_type == OpType.FACE and op.params.get("end_z") not in (None, ""):
            fronts.append(float(op.params["end_z"]))
    if not fronts or start_z >= min(fronts) - tol:
        return True
    # Bei Innengewinde liegt die Kontur auf
    # dem Kerndurchmesser; der Start kann in der bereits offenen Bohrung (xi)
    # liegen, die kleiner als der Kerndurchmesser ist. Der bekannte
    # Materialstand (xi, Bohrung, vorherige Steps) ist massgeblich.
    if internal:
        # Eine Kern-/Vorbereitungsbohrung ist
        # der regulaere Ausgangszustand. Der Start ist frei, wenn die
        # Bohrung, die die vorherigen Steps hinterlassen haben (Rohr XI,
        # Bohren, Innen-Schruppen/-Schlichten - aufgerufen direkt vor dem
        # Gewinde-Step), dort mindestens D1 erreicht. Eine nur definierte,
        # aber noch nicht (oder spaeter) gedrehte Innenkontur zaehlt nicht.
        from .gcode_roughing import known_material_x
        xi = float_or_none(settings.get("xi"))
        stock_x = xi if xi is not None and xi > 1e-9 else 0.0
        material = known_material_x(settings, start_z, False, stock_x)
        if material is not None and material >= 2.0 * r_core - tol:
            return True
    for contour_internal, variants in contours:
        if contour_internal != internal:
            continue
        feature = variants.get("feature_points") or []
        if feature:
            zs = [pt[1] for pt in feature]
            if min(zs) - tol <= start_z <= max(zs) + tol:
                return True
        radii = []
        points = variants.get("finish_points") or []
        probe = start_z + 0.05
        for (x0, z0), (x1, z1) in zip(points, points[1:]):
            if min(z0, z1) - tol <= probe <= max(z0, z1) + tol:
                if abs(z1 - z0) <= tol:
                    radii.extend((x0 / 2.0, x1 / 2.0))
                else:
                    radii.append((x0 + (x1 - x0) * (probe - z0) / (z1 - z0)) / 2.0)
        if radii and not internal and max(radii) <= r_core + tol:
            return True
    for op in operations:
        if op.op_type != OpType.GROOVE:
            continue
        g = op.params
        try:
            lage = int(float(g.get("lage", 0) or 0))
            width = float(g.get("width", 0.0) or 0.0)
            center = groove_center_from_ref(float(g.get("z", 0.0) or 0.0), width, int(float(g.get("ref", 0) or 0)))
            diameter = float(g.get("diameter", 0.0) or 0.0)
            g_depth = float(g.get("depth", 0.0) or 0.0)
        except (TypeError, ValueError):
            continue
        if lage != (1 if internal else 0) or not (center - width / 2.0 - tol <= start_z <= center + width / 2.0 + tol):
            continue
        floor = (diameter + 2.0 * g_depth if internal else diameter - 2.0 * g_depth) / 2.0
        if (not internal and floor <= r_core + tol) or (internal and floor >= r_major - tol):
            return True
    return False


_THREAD_END_TOL = 1e-3
# Liste in den Programmeinstellungen, in die die Erzeugung Hinweise zu nicht durchgefuehrten Pruefungen eintraegt
# (das Panel zeigt sie nach dem Schreiben an); reine Ausgabe, nie gespeichert
GENERATION_NOTES_KEY = "_generation_notes"
_G76_WORD = re.compile(r"([A-Z])\s*(-?\d+(?:\.\d+)?)")


def _emitted_g76(op_lines: List[str],
                 start_pos: Optional[Tuple[float, float]] = None) -> Optional[Dict[str, float]]:
    """G76-Satz wie ausgegeben (gerundet): Woerter P Z I J K R Q H E L, dazu Antriebslinie X und Startpunkt Z aus den
    letzten G0 davor bzw. - wenn der Step dort schon steht - aus der Lage vor dem Step `start_pos` (X, Z). None,
    wenn nicht eindeutig lesbar."""
    x = z = None
    if start_pos is not None and None not in start_pos:
        x, z = float(start_pos[0]), float(start_pos[1])
    for raw in op_lines:
        line = raw.split("(", 1)[0].strip().upper()
        if not line:
            continue
        words = dict(_G76_WORD.findall(line))
        if line.startswith("G76"):
            if x is None or z is None or "Z" not in words or "K" not in words or "P" not in words:
                return None
            values = {k: float(v) for k, v in words.items() if k in "PZIJKRQHEL"}
            values.update(drive_x=x, start_z=z)
            return values
        if line.startswith(("G0", "G1")):
            if "X" in words:
                x = float(words["X"])
            if "Z" in words:
                z = float(words["Z"])
    return None


def _thread_tool_shape(settings: Dict[str, object], tool_num: int, internal: bool,
                       z_dir: float) -> Dict[str, object]:
    """Aus der Werkzeugtabelle nachweisbare Schneide des Gewindewerkzeugs - nur Q, D, I/J nach
    ihrer dokumentierten LinuxCNC-Bedeutung, keine Platten-/Halterabmessungen, kein angenommener Bezugspunkt, kein
    Zuschlag. Die eingemessenen X/Z-Offsets wendet LinuxCNC ueber G43 Hn an: der G76-Satz beschreibt bereits die
    Bahn des Steuerpunkts, die Offsets werden hier nicht noch einmal angewendet.
    - Q1-Q9 mit D: Schneidenkreis Radius D/2, Mittelpunkt zum Steuerpunkt nach `latheorigin`
      (`nose_center_offset`). Daraus: wie weit die Schneide zum Material hin tiefer liegt als der Steuerpunkt
      (`tip_extra`, radial) und wie weit der Mittelpunkt in Fahrtrichtung versetzt ist (`z_shift`).
    - D0 (Radius <= 0,001): die Schneide ist der Steuerpunkt.
    - I/J: Kantenrichtungen tangential am Kreis (`insert_wedge`, gegen den Sektor der Seite Q6 aussen/Q8 innen),
      nur wenn die Zustellrichtung zwischen den Kanten liegt; `beta` = Neigung der vorderen Kante gegen die
      Zustellrichtung. Die Kantenlaenge steht nicht in der Tabelle.
    Ergebnis "status": "ok" oder "unknown" (Werkzeug nicht in der Tabelle, Q0/ungueltig mit Radius - die Lage der
    Schneide ist nicht bestimmbar); "edges": "ok", "missing" (keine gueltigen I/J) oder "contradictory"."""
    info = (settings.get("tools") or {}).get(tool_num) if tool_num > 0 else None
    if info is None:
        return {"status": "unknown"}
    radius, q = tool_nose(settings, tool_num)
    if radius <= _THREAD_END_TOL:
        radius, d_r, d_z = 0.0, 0.0, 0.0
    elif q in range(1, 10):
        d_r, d_z = nose_center_offset(radius, q)
    else:
        return {"status": "unknown"}
    toward = 1.0 if internal else -1.0            # Richtung zum Material in X
    get = getattr(info, "get", None)
    field = (lambda key: get(key)) if callable(get) else (lambda key: getattr(info, key, None))
    wedge = insert_wedge({"front_angle": field("front_angle"), "back_angle": field("back_angle"),
                          "q": 8 if internal else 6})
    beta, rear_tilt, edges = None, None, "missing"
    if wedge is not None:
        tilts = [math.degrees(math.atan2(z_dir * math.cos(math.radians(a)), -toward * math.sin(math.radians(a))))
                 for a in wedge]
        front, rear = max(tilts), min(tilts)
        if -90.0 + 1e-6 < rear <= 1e-9 and -1e-9 <= front < 90.0 - 1e-6:
            beta, rear_tilt, edges = math.radians(max(0.0, front)), math.radians(min(0.0, rear)), "ok"
        else:
            edges = "contradictory"
    return {"status": "ok", "radius": radius, "tip_extra": toward * d_r + radius, "z_shift": z_dir * d_z,
            "beta": beta, "rear_tilt": rear_tilt, "edges": edges, "q": q, "d_r": d_r, "d_z": d_z}


def _shape_reach(shape: Dict[str, object], rho: float, engaged: float, sweep: float) -> Optional[float]:
    """Vordere Ausdehnung (ab Mittelpunkt-Z, in Fahrtrichtung) der nachweisbaren Schneide in der Hoehe `rho` ueber
    der tiefsten Spitzenlage am Gewindeende. Die Schneide wird dort von der Endtiefe bis zur Antriebslinie bewegt
    (`sweep`, radial). Nachweisbar ist der Schneidenkreis und - mit gueltigen I/J - die Kanten bis zur Eingriffshoehe
    `engaged` (Spitze bis Kamm im letzten Zug); dasselbe starre Stueck liegt in frueheren Zuegen und beim Rueckzug
    hoeher. Darueber ist nichts beschrieben: None."""
    radius, beta = float(shape["radius"]), shape["beta"]
    use_edges = beta is not None and engaged >= 2.0 * radius
    height = engaged if use_edges else 2.0 * radius
    lo, hi = max(0.0, rho - sweep), min(height, rho)
    if lo > hi + 1e-12 or (height <= 0.0 and not use_edges):
        return None
    if use_edges:
        h = hi                                       # die Breite nimmt mit der Hoehe zu
        y = h - radius
        if y >= -radius * math.sin(beta):
            return y * math.tan(beta) + radius / math.cos(beta)
        return math.sqrt(max(0.0, radius * radius - y * y))
    h = min(max(radius, lo), hi)                     # Kreis: groesste Breite in Mittelpunkthoehe
    return math.sqrt(max(0.0, radius * radius - (h - radius) ** 2))


def _g76_rapid_collision(settings: Dict[str, object], internal: bool, stock_x: float, shape: Dict[str, object],
                         g76: Dict[str, float], op_lines: List[str], z_dir: float,
                         start_pos: Optional[Tuple[float, float]],
                         thread_start: Optional[float] = None,
                         cache: Optional[Dict[str, object]] = None) -> Optional[Dict[str, object]]:
    """Alle Eilgaenge des Steps um das Gewinde (Anfahrt, jede G76-Zustellung, Rueckfahrt, Rueckzug - Bewegungen
    nach `g76_motion.g76_moves`, also wie im LinuxCNC-Interpreter mit der Verschiebung durch Q) gegen den
    Materialstand vor dem Step. Die nachweisbare Schneide (`tool_polygon`) wird entlang jeder Bewegung
    gefuehrt. Oertlicher Materialstand: vor jedem Eilgang das Material im Schwenkbereich minus die bis dahin
    tatsaechlich gefahrenen Vorschubflaechen - nur dort, wo sie liegen (`g76_motion.subtract`), exakt:
    - nachweisbar entfernt: Flaechen der nachweisbaren Schneide (Kreis, Kanten bis K/2);
    - hoechstens entfernt: Flaechen der groessten mit den Daten vereinbaren Schneide (Platte zwischen ihren Kanten, nach
      oben offen; ohne Kanten alles ueber der Spitze).
    Bleibt Material auch nach dem hoechstens Entfernten, ist es sicher noch da: Kollision ("rapid", Sperre). Bleibt es
    nur nach dem nachweisbar Entfernten, ist die Bewegung nicht nachweisbar frei ("rapid_unproven", Hinweis).
    Die Ueberschneidung ist die groesste radiale Dicke des verbliebenen Materials. Vor dem Gewindestart `thread_start` (Anlaufweg) ist kein Gewinde
    vorgesehen: dort darf auch ein Vorschub das Fertigteil nicht beruehren ("approach_feed",
    `_protected_before_start`). `cache` (Anlaufwegsuche): Schneide und Materialstuecke einmal fuer den ganzen
    Suchbereich ("window") berechnet - dieselben Daten, nur nicht je Kandidat neu. Rueckgabe des ersten Treffers
    oder None."""
    from .g76_motion import classify_rapid, g76_moves, material_in, swept_polygon, thickest, tool_polygon
    from .gcode_roughing import material_profile_pieces
    sign = -1.0 if internal else 1.0
    k_r = abs(float(g76["K"])) / 2.0
    radius = float(shape["radius"])
    with_edges = shape.get("beta") is not None and k_r + float(shape["tip_extra"]) >= 2.0 * radius
    if cache is not None and "poly" in cache:
        poly, poly_out, widest = cache["poly"], cache["poly_out"], cache["widest"]
    else:
        # Kreisbogen innen (Ecken auf dem Kreis) und aussen (Kanten tangential) angenaehert: was sicher getroffen
        # bzw. nachweisbar entfernt ist, mit dem inneren; ob eine Bewegung nachweisbar frei ist und was hoechstens
        # entfernt sein kann, mit dem aeusseren Polygon - die Annaeherung macht nie etwas freier oder sicherer
        poly = tool_polygon(shape, internal, z_dir, k_r if with_edges else None)
        poly_out = tool_polygon(shape, internal, z_dir, k_r if with_edges else None, outer=True)
        # groesste mit den Daten vereinbare Schneide: die Platte liegt zwischen ihren Kanten (Kegel ab Kreis, nach
        # oben offen); ohne Kanten kann sie ueber der Spitze beliebig breit sein
        widest = tool_polygon(shape, internal, z_dir, 1.0e3, outer=True) if with_edges else None
        if cache is not None:
            cache.update(poly=poly, poly_out=poly_out, widest=widest)
    moves: List[Tuple[str, str, int, Tuple[float, float], Tuple[float, float]]] = []
    x = z = None
    if start_pos is not None and None not in start_pos:
        x, z = float(start_pos[0]), float(start_pos[1])
    seen_g76 = False
    for raw in op_lines:
        line = raw.split("(", 1)[0].strip().upper()
        if line.startswith("G76"):
            if x is None or z is None:
                return None
            for m in g76_moves(g76, x / 2.0, z):
                (r0, z0), (r1, z1) = m["p0"], m["p1"]
                moves.append((m["kind"], m["label"], int(m["pass"]), (z0, sign * r0), (z1, sign * r1)))
            x, z = 2.0 * moves[-1][4][1] * sign, moves[-1][4][0]
            seen_g76 = True
            continue
        if not line.startswith(("G0", "G1")) or line.startswith(("G10", "G17", "G18", "G19")):
            continue
        words = dict(_G76_WORD.findall(line))
        nx = float(words["X"]) if "X" in words else x
        nz = float(words["Z"]) if "Z" in words else z
        if x is not None and z is not None and nx is not None and nz is not None and (nx, nz) != (x, z):
            kind = "feed" if re.match(r"G0?1\b", line) else "rapid"
            moves.append((kind, "retract" if seen_g76 else "approach", 0, (z, sign * x / 2.0), (nz, sign * nx / 2.0)))
        x, z = nx, nz
    if not moves:
        return None
    zs = [pt[0] for mv in moves for pt in mv[3:5]]
    reach = max(abs(pz) for pz, _py in poly_out) + 1.0
    lo, hi = min(zs) - reach, max(zs) + reach
    if cache is not None and "pieces" in cache:
        w_lo, w_hi = cache["window"]
        if lo < w_lo - 1e-9 or hi > w_hi + 1e-9:
            raise ValueError("Anlaufwegsuche: Bewegung ausserhalb des vorberechneten Bereichs")
        pieces, before = cache["pieces"], cache["before"]
    else:
        if cache is not None and "window" in cache:
            lo, hi = cache["window"]
        pieces = [(z0, sign * x0 / 2.0, z1, sign * x1 / 2.0) for z0, x0, z1, x1 in
                  material_profile_pieces(settings, not internal, stock_x, lo, hi)]
        before = _protected_before_start(settings, internal, stock_x, thread_start, z_dir, lo,
                                         hi) if thread_start is not None else []
        if cache is not None:
            cache.update(window=(lo, hi), pieces=pieces, before=before)
    if not pieces:
        return None
    proven: List[List[Tuple[float, float]]] = []       # Vorschubflaechen der nachweisbaren Schneide, in Reihenfolge
    possible: List[List[Tuple[float, float]]] = []     # ... der groessten mit den Daten vereinbaren Schneide
    top = max(lo, hi) + 1.0e3
    unproven = None

    def note(label, n, hit):
        return {"kind": "rapid_unproven", "move": label, "pass": n, "hit_z": hit["z"],
                "hit_x": 2.0 * sign * hit["y"], "depth": hit["depth"]}
    for kind, label, n, p0, p1 in moves:
        swept = swept_polygon(poly, p0, p1)             # liegt in der wahren Schwenkflaeche
        swept_out = swept_polygon(poly_out, p0, p1)     # enthaelt sie
        if kind == "feed":
            if before:
                hit = thickest(material_in(swept, before), before)
                if hit is not None and hit["depth"] > _THREAD_END_TOL:
                    return {"kind": "rapid", "move": "approach_feed", "pass": n, "hit_z": hit["z"],
                            "hit_x": 2.0 * sign * hit["y"], "depth": hit["depth"], "from": p0, "to": p1}
                hit = thickest(material_in(swept_out, before), before)
                if unproven is None and hit is not None and hit["depth"] > _THREAD_END_TOL:
                    unproven = note("approach_feed", n, hit)            # Grenzbereich der Kreisannaeherung
            proven.append(swept)
            if widest is not None:
                possible.append(swept_polygon(widest, p0, p1))
            else:
                tip = min(p0[1], p1[1]) + min(y for _z, y in poly_out)
                possible.append([(lo, tip), (hi, tip), (hi, top), (lo, top)])
            continue
        verdict, hit = classify_rapid(swept, swept_out, pieces, proven if widest is not None else possible,
                                      possible, _THREAD_END_TOL)
        if verdict == "block":                          # sicher: von keiner mit den Daten vereinbaren Schneide entfernt
            return {"kind": "rapid", "move": label, "pass": n, "hit_z": hit["z"], "hit_x": 2.0 * sign * hit["y"],
                    "depth": hit["depth"], "from": p0, "to": p1}
        if verdict == "hint" and unproven is None:      # nicht nachweisbar frei (Plattenteile oder Kreisgrenze)
            unproven = note(label, n, hit)
    return unproven


def _protected_before_start(settings: Dict[str, object], internal: bool, stock_x: float, thread_start: float,
                            z_dir: float, z_lo: float, z_hi: float) -> List[Tuple[float, float, float, float]]:
    """Material vor dem Gewindestart, das ein Vorschub nicht beruehren darf, als Stuecke (z0, y0, z1, y1): das
    Fertigteil - Materialstand, begrenzt durch die geschlichtete Kontur dieser Seite, nur wo diese Kontur liegt.
    Aufmass vor der Stirn (z. B. 0,03 mm Planaufmass) gehoert nicht zum Teil. Ohne geschlichtete Kontur der Seite
    gilt der ganze Materialstand als Teil."""
    from .gcode_roughing import _known_cuts, material_profile_pieces
    sign = -1.0 if internal else 1.0
    lo, hi = (thread_start, z_hi) if z_dir < 0 else (z_lo, thread_start)
    if hi <= lo + 1e-12:
        return []
    contour = [((float(x0), float(z0)), (float(x1), float(z1)))
               for key, records in (settings.get("_roughed_material") or {}).items()
               if len(key) > 1 and bool(key[1]) == (not internal)
               for record in records if record.get("finished")
               for (x0, z0), (x1, z1) in zip(record.get("base") or [], (record.get("base") or [])[1:])
               if abs(z1 - z0) > 1e-9]
    if not contour:
        pieces = material_profile_pieces(settings, not internal, stock_x, lo, hi)
        return [(z0, sign * x0 / 2.0, z1, sign * x1 / 2.0) for z0, x0, z1, x1 in pieces]
    combined = {"za": settings.get("za"), "zi": settings.get("zi"),
                "_roughed_material": {("_teil", not internal): [{"cuts": _known_cuts(settings, not internal)
                                                                  + contour}]}}
    covered = sorted((min(z0, z1), max(z0, z1)) for (_x0, z0), (_x1, z1) in contour)
    out = []
    for a, b in covered:
        a, b = max(a, lo), min(b, hi)
        if b <= a + 1e-12:
            continue
        out.extend((z0, sign * x0 / 2.0, z1, sign * x1 / 2.0)
                   for z0, x0, z1, x1 in material_profile_pieces(combined, not internal, stock_x, a, b))
    return out


def _with_g76_start(op_lines: List[str], start_z: float) -> List[str]:
    """Programmzeilen des Steps mit anderem G76-Start: das letzte "G0 Z" vor dem G76 (so gibt LES den Start aus)."""
    lines = list(op_lines)
    g76_at = next((i for i, raw in enumerate(lines) if raw.split("(", 1)[0].strip().upper().startswith("G76")), None)
    for i in range(g76_at - 1 if g76_at is not None else -1, -1, -1):
        text = lines[i].split("(", 1)[0].strip().upper()
        if text.startswith("G0") and not text.startswith("G0X") and re.search(r"\bZ\s*-?[\d.]+", text) \
                and "X" not in text:
            lines[i] = re.sub(r"Z\s*-?[\d.]+", f"Z{start_z:.3f}", lines[i], count=1)
            return lines
    if g76_at is None:
        return []
    lines.insert(g76_at, f"G0 Z{start_z:.3f}")       # der Step stand schon auf dem bisherigen Start
    return lines


def _approach_candidates(settings: Dict[str, object], internal: bool, stock_x: float, shape: Dict[str, object],
                         g76: Dict[str, float], op_lines: List[str], z_dir: float,
                         start_pos: Optional[Tuple[float, float]], params: Dict[str, object],
                         stats: Dict[str, object]):
    """Laengere Anlaufwege im 0,01-mm-Raster, aufsteigend und lueckenlos, deren G76-Bewegungen alle frei sind
    (`_g76_rapid_collision`: oertlicher Materialstand, kein Vorschub vor dem Start im Fertigteil). Endlicher
    Suchbereich, fachlich begruendet: liegt jede Zustellung - Start minus groesste Verschiebung durch Q (K/2 * tan Q)
    minus Breite der nachweisbaren Schneide - ausserhalb des Rohteils (vor ZA bei Fahrt nach -Z, hinter ZI bei Fahrt
    nach +Z), kommt mit laengerem Anlaufweg nur Luft hinzu und das Ergebnis aendert sich nicht mehr; der letzte
    Rasterpunkt dort wird noch geprueft. Liefert die freien Anlaufwege der Reihe nach (der Aufrufer prueft jeden an
    einer Programmkopie und nimmt den ersten gueltigen). `stats`: Anzahl geprueft, Laufzeit, Grund ohne Kandidat."""
    import time
    from .g76_motion import tool_polygon
    t0 = time.perf_counter()
    stats.update(checked=0, seconds=0.0, reason=None)
    try:
        current = float(params.get("approach_length", 0.0) or 0.0)
        lead_in = float(params.get("lead_in", 0.0) or 0.0)
        thread_start = float(params.get("thread_start_z", 0.0) or 0.0)
    except (TypeError, ValueError):
        stats["reason"] = "unverified"
        return
    if lead_in > 0.0:
        stats["reason"] = "lead_in"              # Anlaufweg und schraeger Einlauf schliessen sich aus
        return
    za, zi = float_or_none(settings.get("za")), float_or_none(settings.get("zi"))
    if za is None or zi is None:
        stats["reason"] = "unverified"           # ohne Rohteillaenge kein endlicher Suchbereich
        return
    k_r = abs(float(g76["K"])) / 2.0
    radius = float(shape["radius"])
    with_edges = shape.get("beta") is not None and k_r + float(shape["tip_extra"]) >= 2.0 * radius
    poly = tool_polygon(shape, internal, z_dir, k_r if with_edges else None)
    poly_out = tool_polygon(shape, internal, z_dir, k_r if with_edges else None, outer=True)
    widest = tool_polygon(shape, internal, z_dir, 1.0e3, outer=True) if with_edges else None
    width = max(abs(pz) for pz, _py in poly_out)
    shift = k_r * math.tan(math.radians(abs(float(g76.get("Q", 0.0)))))
    clear = shift + width + 0.01
    front, back = max(za, zi), min(za, zi)
    if z_dir < 0:
        limit = front + clear - thread_start - current
    else:
        limit = thread_start - current - (back - clear)
    steps = int(math.ceil(max(0.0, limit) * 100.0 - 1e-6))
    stats["steps"] = steps
    if steps < 1:
        stats["reason"] = "too_short"
        return
    end_z = float(g76["Z"])
    # alle Z-Lagen der Bewegungen dieses Steps ueber den ganzen Suchbereich: Starts, Ende, Anfahrt, Rueckzug
    zs = [thread_start - z_dir * current, thread_start - z_dir * (current + steps / 100.0), end_z, thread_start]
    zs += [float(v) for raw in op_lines for v in re.findall(r"\bZ\s*(-?\d+(?:\.\d+)?)",
                                                          raw.split("(", 1)[0].upper())]
    if start_pos is not None and start_pos[1] is not None:
        zs.append(float(start_pos[1]))
    margin = shift + width + 2.0
    window = (min(zs) - margin, max(zs) + margin)
    cache: Dict[str, object] = {"poly": poly, "poly_out": poly_out, "widest": widest, "window": window}
    for k in range(1, steps + 1):
        extra = k / 100.0
        start = thread_start - z_dir * (current + extra)
        lines = _with_g76_start(op_lines, start)
        stats["checked"] = k
        if not lines:
            continue
        hit = _g76_rapid_collision(settings, internal, stock_x, shape, dict(g76, start_z=start), lines, z_dir,
                                   start_pos, thread_start, cache)
        stats["seconds"] = time.perf_counter() - t0
        if hit is None:
            yield round(current + extra, 2)
    stats["seconds"] = time.perf_counter() - t0
    if stats["reason"] is None:
        stats["reason"] = "too_short"


def thread_end_profile_check(thread_op: Operation, settings: Dict[str, object],
                             op_lines: List[str],
                             start_pos: Optional[Tuple[float, float]] = None) -> Optional[Dict[str, object]]:
    """Gewinde gegen Material ausserhalb des Gewindes, mit dem tatsaechlich
    ausgegebenen G76 (gerundet), der aus der Werkzeugtabelle nachweisbaren Schneide (`_thread_tool_shape`) und dem
    Materialstand direkt vor diesem Step (mit Freistichen, Einstichen und G70-Schlichtschnitten). rs274-belegt:
    G76 faehrt nie ueber den Endpunkt hinaus; nach jedem Zug zurueck auf die Antriebslinie und im Eilgang zum Start.
    - Gewindestrecke: Material jenseits der Bahn der tiefsten Schneidenstelle, wenn der Steuerpunkt auf der
      Antriebslinie faehrt (Zustellung, Rueckzug, Rueckfahrt).
    - hinter dem Ende: Material ueber dem oertlichen Auslaufbezug, das die nachweisbare Schneide erreicht
      (`_shape_reach`). Der Bezug ist der Kamm bzw. - wo das Teil dort schon ueber dem Kamm steht - die Oberflaeche,
      die vom Ende an ohne Anstieg weiterlaeuft (laufendes Minimum aussen, Maximum innen; Auslauf ins Material).
      Was vor dem Ende steht, beeinflusst den Bezug nicht. Exakt ueber die linearen Stuecke der Materialoberflaeche
      (`material_profile_pieces`); die Schneidenbreite ist ueber dem Kamm hoechstens gleich (Kreis) bzw. konstant
      (Kanten), daher entscheidet in jedem Stueck die tiefste Stelle ueber dem Bezug.
    Plattenkoerper, Kanten jenseits der Eingriffshoehe und Halter sind nicht beschrieben und nicht geprueft; ein
    Auslauf E wird nicht angerechnet und nicht vorgeschlagen.
    Rueckgabe None (das Nachweisbare ist frei), {"reason": "no_material_state"} (kein erfasster Materialstand der
    Seite), {"reason": "tool_unknown"} (Lage der Schneide nicht bestimmbar), sonst ein Befund mit Vorschlag
    `proposal` bzw. `reason`. Freie Ergebnisse mit unvollstaendiger Schneide melden das ueber "edges_unchecked"."""
    from .gcode_roughing import _known_cuts, known_material_x, material_beyond_intervals, material_profile_pieces
    internal = is_internal_side(thread_op.params.get("orientation", 0))
    if not _known_cuts(settings, not internal):
        return {"reason": "no_material_state", "end_z": None}
    g76 = _emitted_g76(op_lines, start_pos)
    if g76 is None:
        return {"reason": "unreadable", "end_z": None}
    p = thread_op.params
    try:
        pitch = float(g76["P"])
        length = abs(float(p.get("length", 0.0) or 0.0))
        thread_start = float(p.get("thread_start_z", 0.0) or 0.0)
    except (TypeError, ValueError):
        return {"reason": "unreadable", "end_z": None}
    drive = g76["drive_x"]                          # Durchmesser
    crest = drive + g76.get("I", 0.0)               # I/K im Durchmessermodus als Durchmesser (rs274-belegt)
    k_dia = abs(float(g76["K"]))
    g76_start, end_z = g76["start_z"], g76["Z"]
    z_dir = 1.0 if end_z > g76_start else -1.0
    tool_num = get_tool_number(p)
    shape = _thread_tool_shape(settings, tool_num, internal, z_dir)
    if shape["status"] != "ok":
        return {"reason": "tool_unknown", "end_z": end_z, "tool": tool_num}
    tip_extra, z_shift = float(shape["tip_extra"]), float(shape["z_shift"])
    stock = float_or_none(settings.get("xi") if internal else settings.get("xa"))
    stock_x = stock if stock is not None and stock > 1e-9 else 0.0
    e_val = float(g76.get("E", 0.0))
    l_val = int(g76.get("L", 0.0))
    taper_loss = e_val * (int(l_val in (1, 3)) + int(l_val in (2, 3))) if e_val > 0.0 else 0.0
    sign = -1.0 if internal else 1.0                # u = sign * x: Material liegt bei u <= Oberflaeche
    span_limit = drive - sign * 2.0 * tip_extra     # tiefste Schneidenstelle auf der Antriebslinie (Durchmesser)
    crest_u = sign * crest
    tip_u = crest_u - k_dia - 2.0 * tip_extra       # tiefste Schneidenstelle im letzten Zug
    engaged = (crest_u - tip_u) / 2.0               # Spitze bis Kamm, radial
    sweep = (sign * span_limit - tip_u) / 2.0       # Rueckzug bis zur Antriebslinie, radial
    x_tol = 2.0 * _THREAD_END_TOL                   # Durchmesser
    radius = float(shape["radius"])
    with_edges = shape["beta"] is not None and engaged >= 2.0 * radius
    widest = (_shape_reach(shape, engaged, engaged, sweep) or 0.0) if with_edges else radius
    max_reach = z_shift + widest

    def reach_at(u_level: float) -> Optional[float]:
        width = _shape_reach(shape, (u_level - tip_u) / 2.0, engaged, sweep)
        return None if width is None else z_shift + width

    def behind(end: float) -> List[Tuple[float, float, float]]:
        """(Abstand vom Ende, Ende des Bereichs, erreichte Breite) der Bereiche hinter dem Ende, in denen Material ueber
        dem oertlichen Auslaufbezug von der nachweisbaren Schneide erreicht wird."""
        if max_reach <= 1e-9:
            return []
        pieces = material_profile_pieces(settings, not internal, stock_x, end, end + z_dir * max_reach)
        steps = [((z0 - end) * z_dir, sign * x0, (z1 - end) * z_dir, sign * x1) for z0, x0, z1, x1 in pieces]
        if z_dir < 0:
            steps = [(t1, u1, t0, u0) for t0, u0, t1, u1 in reversed(steps)]
        at_end = known_material_x(settings, end, not internal, stock_x)
        running = sign * at_end if at_end is not None else crest_u
        found = []
        for t0, u0, t1, u1 in steps:
            running = min(running, u0) if u1 >= u0 else running
            level = max(running, crest_u) + x_tol
            if u1 < u0:
                running = min(running, u1)
            candidates = [level]
            if not with_edges and radius > 0.0:
                candidates.append(tip_u + 2.0 * radius)        # Kreis: groesste Breite in Mittelpunkthoehe
            for threshold in candidates:
                threshold = max(threshold, level)
                if u0 > threshold:
                    ta = t0
                elif u1 > threshold:
                    ta = t0 + (t1 - t0) * (threshold - u0) / (u1 - u0)
                else:
                    continue
                if u1 < u0 and u1 <= threshold:
                    tb = t0 + (t1 - t0) * (threshold - u0) / (u1 - u0)
                else:
                    tb = t1
                width = reach_at(threshold)
                if width is not None and tb > ta + 1e-9 and ta < width - 1e-9:
                    found.append((ta, tb, width))
        return found

    def violations(end: float) -> List[Tuple[str, float, float, float]]:
        """("span"/"end", Abstand vom G76-Start in Fahrtrichtung, Ende des Bereichs, Breite) der Materialbereiche."""
        found = []
        for a, b in material_beyond_intervals(settings, not internal, stock_x, span_limit, g76_start + z_dir * z_shift,
                                              end + z_dir * z_shift, _THREAD_END_TOL):
            ta, tb = sorted(((a - g76_start) * z_dir, (b - g76_start) * z_dir))
            found.append(("span", ta, tb, z_shift))     # Schneide um z_shift vor dem Steuerpunkt
        t_end_here = (end - g76_start) * z_dir
        found.extend(("end", t_end_here + ta, t_end_here + tb, width) for ta, tb, width in behind(end))
        return found

    edges_unchecked = not with_edges
    def rapid_finding() -> Optional[Dict[str, object]]:
        """Bewegungspruefung - erst, wenn Gewindestrecke und Ende frei sind: dort fuehrt ein kuerzeres
        Gewinde (mit erneuter Bewegungspruefung an der Programmkopie) zum Ziel."""
        rapid = _g76_rapid_collision(settings, internal, stock_x, shape, g76, op_lines, z_dir, start_pos,
                                     thread_start)
        if rapid is not None and rapid["kind"] == "rapid_unproven":
            # nicht nachweisbar frei: keine Sperre, aber sichtbar nicht als geprueft (Verantwortung des Anwenders)
            return {"reason": "moves_unproven", "end_z": end_z, "tool": tool_num, **rapid}
        if rapid is not None:
            # Eilgang in Material (z. B. Zustellung ausserhalb des Einstichs): ein kuerzeres Gewinde aendert daran
            # nichts; vorgeschlagen wird ein laengerer Anlaufweg, wenn damit jede Bewegung nachweisbar frei ist
            result = dict(rapid, end_z=end_z, length=length, tool=tool_num, q=shape["q"], proposal=None,
                          reason=None)
            if not settings.get("_thread_proposal_check"):
                # Kandidaten werden erst beim Pruefen an der Programmkopie erzeugt (aufsteigend, lueckenlos)
                stats: Dict[str, object] = {}
                result["approach_candidates"] = _approach_candidates(settings, internal, stock_x, shape, g76,
                                                                     op_lines, z_dir, start_pos, p, stats)
                result["approach_search"] = stats
                result["thread_start_z"] = thread_start
                result["z_dir"] = z_dir
            return result
        return None

    current = violations(end_z)
    if not current:
        moving = rapid_finding()
        if moving is not None:
            return moving
        return {"reason": "edges_unchecked", "end_z": end_z, "tool": tool_num, "edges": shape["edges"]} \
            if edges_unchecked else None
    t_end = (end_z - g76_start) * z_dir
    first_kind, first, _tb, first_width = min(current, key=lambda v: v[1])
    kind = "span" if any(v[0] == "span" for v in current) else "end"
    if kind == "span":
        # Strecke: wie tief die Schneide auf der Antriebslinie im Material laege (radial, exakt aus den Stuecken)
        pieces = material_profile_pieces(settings, not internal, stock_x, g76_start, end_z)
        overlap = max([sign * (x - span_limit) / 2.0 for _z0, x0, _z1, x1 in pieces for x in (x0, x1)] or [0.0])
    else:
        overlap = t_end + first_width - first        # axial: erreichte Breite hinter dem Ende im Material
    result: Dict[str, object] = {
        "end_z": end_z, "length": length, "full_length": length - taper_loss, "reach": first_width,
        "tip_extra": tip_extra, "tool": tool_num, "q": shape["q"], "edges": shape["edges"],
        "material_z": g76_start + z_dir * first, "overlap": overlap, "kind": kind,
        "proposal": None, "reason": None}
    # Auch mit Freistich wird ein Vorschlag berechnet - der Freistich liegt an der Schulter der Kontur (nicht am
    # Gewindeende) und verschiebt sich nicht mit; jede Kuerzung wird mit dem ganzen Programm nachgeprueft
    # (`_validate_thread_proposal`: die Bauraumpruefung lehnt ein Ende ausserhalb des Freistichs ab).
    # Ende vor den ersten Materialbereich legen (abzueglich der dort erreichten Breite), exakt nachpruefen
    t_new = t_end
    for _attempt in range(20):
        hits = violations(g76_start + z_dir * t_new)
        if not hits:
            break
        t_new = min(t_new, min(ta - width for _kind, ta, _tb, width in hits) - _THREAD_END_TOL)
        t_new = math.floor(t_new * 100.0 + 1e-9) / 100.0           # NC-Aufloesung, zur sicheren Seite
    else:
        result["reason"] = "unverified"
        return result
    new_length = round(length - (t_end - t_new), 3)
    if new_length < max(pitch, 2.0 * e_val) - 1e-9 or t_new <= 0.0:
        result["reason"] = "too_short"
        return result
    result["proposal"] = {"length": new_length, "end_z": thread_start + z_dir * new_length,
                          "full_length": new_length - taper_loss}
    return result


def _validate_thread_proposal(operations: List[Operation], program_settings: Dict[str, object], step: int,
                              finding: Dict[str, object]) -> Dict[str, object]:
    """Vorschlag nur anzeigen, wenn eine unabhaengige Kopie des ganzen Programms damit alle Generatorpruefungen
    besteht (Rohteilueberdeckung, Futter, Freistich, Gewindestart, erneut das Gewindeende, ...). Das Original bleibt
    unveraendert."""
    candidate_ops = deepcopy(operations)
    index = step - 1
    if not (0 <= index < len(candidate_ops)) or candidate_ops[index].op_type != OpType.THREAD:
        return dict(finding, proposal=None, reason="unverified")
    proposal = finding["proposal"]
    if "approach_length" in proposal:
        candidate_ops[index].params["approach_length"] = proposal["approach_length"]
    else:
        candidate_ops[index].params["length"] = proposal["length"]
    candidate_settings = deepcopy(program_settings or {})
    candidate_settings["_thread_proposal_check"] = True
    # Werkzeuggeometrie-Freigabe: Sammelmodus (Befunde nur protokollieren) - ein vorhandenes Token gilt fuer die alte
    # Laenge; die Freigabe selbst bleibt im echten Lauf erforderlich
    candidate_settings[ACK_KEY] = ACK_COLLECT
    candidate_settings[MACHINE_DRAFT_ACK_KEY] = "collect"     # Entwurfsstatus ist fuer die Vorschlagspruefung unerheblich
    try:
        _lines, candidate_gate = _generate_program(candidate_ops, candidate_settings)
    except Exception as exc:                       # jede Ablehnung verwirft den Vorschlag
        cause = localized_cause(exc)
        return dict(finding, proposal=None, reason="candidate:" + (cause.key if cause is not None else "error"))
    # Ein Vorschlag muss im geaenderten Schritt frei von erkannten Widerspruechen sein. Warnungen ANDERER Schritte
    # haengen nicht vom Vorschlag ab (sie stehen ohnehin im Dialog) - sie verwarfen sonst jeden Kandidaten
    conflict = next((f for f in candidate_gate.findings if f.reason == REASON_CONFLICT and f.step == step), None)
    if conflict is not None:
        return dict(finding, proposal=None, reason="candidate:" + conflict.key)
    return finding


def _first_valid_approach(operations: List[Operation], program_settings: Dict[str, object], step: int,
                          finding: Dict[str, object]) -> Dict[str, object]:
    """Kleinster Anlaufweg des Rasters, dessen Bewegungen frei sind UND dessen ganze Programmkopie alle
    Generatorpruefungen besteht. Ohne solchen: Befund ohne Vorschlag, mit dem letzten Ablehnungsgrund."""
    last_reason = None
    for approach in finding["approach_candidates"]:
        proposal = {"approach_length": approach,
                    "start_z": float(finding["thread_start_z"]) - float(finding["z_dir"]) * approach}
        checked = _validate_thread_proposal(operations, program_settings, step, dict(finding, proposal=proposal))
        if checked.get("proposal"):
            return dict(checked, approach_candidates=None)
        last_reason = checked.get("reason")
    stats = finding.get("approach_search") or {}
    return dict(finding, approach_candidates=None, proposal=None,
                reason=last_reason or stats.get("reason") or "too_short")


def _thread_end_collision(step: int, finding: Dict[str, object]) -> Tuple[str, Dict[str, object]]:
    """Meldung (Schluessel, Werte) zu einem G76-Befund am Gewindeende bzw. in den G76-Bewegungen."""
    if finding.get("kind") == "rapid":
        group = {"in": "infeed", "approach": "approach", "approach_feed": "feed_before_start"}.get(
            str(finding["move"]), "return")
        params = dict(step=step, g76_pass=finding["pass"], z=f"{finding['hit_z']:.3f}", x=f"{finding['hit_x']:.3f}",
                      depth=f"{finding['depth']:.3f}", tool=finding["tool"])
        proposal = finding.get("proposal")
        if proposal:
            return f"message.thread.g76_rapid_collision_{group}_proposal", dict(
                params, proposed_approach=f"{proposal['approach_length']:.2f}",
                proposed_start_z=f"{proposal['start_z']:.3f}")
        reason = str(finding.get("reason") or "")
        if reason.startswith("candidate:"):
            return "message.thread.g76_rapid_collision_candidate_rejected", dict(params, check=reason.split(":", 1)[1])
        return f"message.thread.g76_rapid_collision_{group}", params
    common = dict(step=step, end_z=f"{finding['end_z']:.3f}", length=f"{finding['length']:.3f}",
                  full_length=f"{finding['full_length']:.3f}", overlap=f"{max(0.0, finding['overlap']):.3f}",
                  material_z=f"{finding['material_z']:.3f}", reach=f"{round(finding['reach'], 3) + 0.0:.3f}")
    if finding.get("kind") == "span" and float(finding.get("tip_extra") or 0.0) > 0.0:
        # Schneide tiefer als der Steuerpunkt (z. B. Q9): G76 ist fuer die Schneidenspitze als Steuerpunkt gerechnet
        return "message.thread.end_tip_below_drive_line", dict(common, tool=finding["tool"], q=finding["q"],
                                                               extra=f"{finding['tip_extra']:.3f}")
    proposal = finding.get("proposal")
    if proposal:
        return "message.thread.end_profile_collision", dict(
            common, proposed_length=f"{proposal['length']:.3f}", proposed_end_z=f"{proposal['end_z']:.3f}",
            proposed_full_length=f"{proposal['full_length']:.3f}")
    reason = str(finding.get("reason") or "")
    if reason.startswith("candidate:"):
        return "message.thread.end_profile_collision_candidate_rejected", dict(common, check=reason.split(":", 1)[1])
    return "message.thread.end_profile_collision_no_proposal", common


def _confirm_thread_end_collision(settings: Dict[str, object], step: int, tool: int,
                                  finding: Dict[str, object]) -> None:
    """Ein erkannter Kollisionsbefund des Gewindewerkzeugs (G76-Zustellung/-Rueckzug, Profil am Gewindeende,
    Schneide unter der Fuehrungslinie) ist eine bestaetigungspflichtige Werkzeugwarnung - mit dem geprueften
    Vorschlag in der Meldung. Ist das Gewindeende gar nicht bestimmbar, bleibt es eine Sperre."""
    if finding.get("end_z") is None:
        raise LocalizedValueError("message.thread.end_unverifiable", step=step)
    key, params = _thread_end_collision(step, finding)
    params.pop("tool", None)
    # Der gepruefte Vorschlag (Anlaufweg bzw. Gewindelaenge) wird im Dialog editierbar angeboten
    proposal = finding.get("proposal") or {}
    correction = (("approach_length", proposal["approach_length"]) if "approach_length" in proposal
                  else ("length", proposal["length"]) if "length" in proposal else None)
    gate_unverified(settings, key, tool=int(finding.get("tool") or tool), skipped=("g76_tool_clearance",),
                    reason=REASON_CONFLICT, correction=correction, **params)


# Diese Step-Arten entfernen Material und sind
# nach einem Abstich nicht mehr erzeugbar. CONTOUR (reine Definition, kein
# G-Code) und KEYWAY (rotierendes Fraeswerkzeug am abgetrennten Rest, kein
# stiller Luftweg) bleiben erlaubt.
_MATERIAL_OPS_AFTER_PARTING = frozenset({
    OpType.FACE, OpType.ABSPANEN, OpType.GROOVE, OpType.THREAD, OpType.DRILL,
})


def _is_parting_off(op: Operation) -> bool:
    """Ein Abstich trennt das Werkstueck auf der bearbeiteten Seite ab.
    Dasselbe Kriterium wie der o220-Zyklus in gcode_groove.py."""
    if op.op_type != OpType.GROOVE:
        return False
    p = op.params or {}
    try:
        lage = int(float(p.get("lage", 0) or 0))
        mode = int(float(p.get("mode", 0) or 0))
    except (TypeError, ValueError):
        return False
    return (str(p.get("process_type") or "").strip().lower() == "parting"
            and lage == 0 and mode == 0)


def _record_face_material(op: Operation, settings: Dict[str, object]) -> None:
    """Planen im Materialzustand: aus den Step-
    Parametern ist eindeutig bestimmbar, welcher Bereich der Stirnseite
    entfernt wurde - Z start_z -> end_z, X start_x -> end_x. Die Z-
    Zustellungen des G72-Zyklus und das Aufmass (D im Zyklus, hier
    finish_allow_z) ergeben sich daraus; Fase/Radius am aeußersten Randpunkt
    ist fuer den Materialstand vernachlässigbar. Nur tatsaechlich bearbeitete
    Bereiche werden erfasst - keine pauschale Annahme ueber die ganze Stirn."""
    p = op.params or {}
    try:
        mode = int(float(p.get("mode", 0) or 0)) if not isinstance(p.get("mode"), str) else {"rough": 0, "finish": 1, "rough_finish": 2}.get(str(p.get("mode")).strip().lower(), 0)
        start_x = float(p.get("start_x"))
        start_z = float(p.get("start_z"))
        end_x = float(p.get("end_x"))
        end_z = float(p.get("end_z"))
    except (TypeError, ValueError, KeyError):
        return
    if mode not in (0, 1, 2) or abs(end_z - start_z) <= 1e-9 or abs(end_x - start_x) <= 1e-9:
        return
    allow_z = float_or_none(p.get("finish_allow_z")) or 0.0 if mode == 0 else 0.0
    # Schruppen (mode 0/2) belaesst das Z-Aufmass; Schlichten (1/2) faehrt
    # auf end_z. Der Datensatz beschreibt die tatsaechlich verbliebene
    # Materialoberflaeche: aussen = X >= end_x (Planen schneidet von aussen
    # nach innen), Z ab der tatsaechlichen Stirnlage.
    z_face = end_z if mode in (1, 2) else end_z + allow_z
    # Materialstand: G72 raeumt nur bis start_x - ueber einer
    # noch hoeheren Materialoberflaeche (Planstart innerhalb des Rohteils)
    # bleibt ein Ring stehen; dort gilt der Bereich nicht als abgetragen.
    # Die Planebene (cuts, "faced") bleibt auf ihren X-Bereich beschraenkt.
    material_cuts = face_material_cuts(settings, max(start_x, end_x), start_z, min(start_x, end_x), z_face)
    record = _record_roughed_material(
        settings, ("", True, "face"),
        base=[], cuts=[((max(start_x, end_x), start_z), (min(start_x, end_x), z_face))],
        allow=(0.0, allow_z),
    )
    record["faced"] = True
    record["material_cuts"] = material_cuts


def _check_stock_producibility(operations: List[Operation], stock) -> None:
    """Bei nicht rotationssymmetrischem Rohteil ist eine vollstaendig runde Fertigflaeche nur bis zum Vollmaterialdurchmesser
    herstellbar (`d_full` ist die obere Schranke des Ausgangsquerschnitts; Abschnitte, die kleiner gedreht werden, sind rund). Abgelehnt wird
    das Schlichten einer Aussenkontur, deren Mantelflaeche zwischen Vollmaterial- und Rotationsdurchmesser liegt; reines Schruppen
    (Zwischenbearbeitung) bleibt erlaubt. Aussengewinde, Innenmerkmale, Einstiche und Planen bewertet `stock_state` je Step mit dem
    aktuellen Materialzustand. Keine Aenderung der Sollkontur."""
    if stock.is_round:
        return
    contours = {str(op.params.get("name") or "").strip(): op for op in operations if op.op_type == OpType.CONTOUR}
    shape_label = stock.label
    for op in operations:
        if op.op_type == OpType.ABSPANEN and not is_internal_side(op.params.get("side", 0)) \
                and stock_is_finishing(op.params.get("mode")):
            contour = contours.get(str(op.params.get("contour_name") or "").strip())
            if contour is None or not contour.params.get("segments"):
                continue
            hit = partial_round_contour_hit(stock, build_contour_variants(contour.params)["finish_points"])
            if hit is not None:
                raise LocalizedValueError("message.stock.partial_round_contour", step=visible_step_number(operations, op),
                                          diameter=f"{hit[0]:.3f}", x=f"{hit[0]:.3f}", z=f"{hit[1]:.3f}", shape=shape_label,
                                          d_full=f"{stock.d_full:.3f}", d_rot=f"{stock.d_rot:.3f}")


def _stock_step_findings(op: Operation, settings: Dict[str, object], step: int) -> List[Dict[str, object]]:
    """Befunde zum Materialzustand VOR diesem Step (nicht rotationssymmetrisches Rohteil). Gibt `[]` bei Rundmaterial. Gegenstand sind
    die geplanten Merkmale des Steps; der aktuelle Zustand stammt aus dem Materialstand der vorherigen Steps."""
    stock = settings.get("_stock_geometry")
    if stock is None or stock.is_round:
        return []
    params = op.params
    if op.op_type == OpType.ABSPANEN and op.path:
        points = [(float(p[0]), float(p[1])) for p in op.path]
        if is_internal_side(params.get("side", 0)):
            return stock_state.inner_feature(stock, settings, step, points, "contour")
        return stock_state.external_contour(stock, settings, step, points)
    if op.op_type == OpType.DRILL:
        diameter = float_or_none(params.get("diameter"))
        depth = float_or_none(op.path[-1][1]) if op.path else None
        if depth is None and op.path:
            raw = float_or_none(params.get("depth"))
            depth = -abs(raw) if raw is not None else None
        if diameter is None or diameter <= 0.0 or depth is None:
            return []
        if resolve_drill_mode(params) != "G84":
            diameter = float_or_none(settings.get("_last_drill_diameter")) or diameter
        z_front = float(settings.get("za") or 0.0)
        return stock_state.drilled_bore(stock, settings, step, diameter, z_front, min(depth + drill_tip_length(diameter), z_front))
    if op.op_type == OpType.THREAD:
        major = float_or_none(params.get("major_diameter"))
        length = float_or_none(params.get("length"))
        if major is None or major <= 0.0 or length is None or length <= 0.0:
            return []
        z_a = float_or_none(params.get("thread_start_z")) or 0.0
        z_b = z_a - abs(length)
        relief = params.get("_derived_relief")
        entry = float_or_none(relief.get("entry_z")) if isinstance(relief, dict) else None
        if entry is not None and z_b < entry < z_a:
            z_b = entry                     # das Gewindeende laeuft bestimmungsgemaess in den DIN-Freistich: dort kein Gewindeprofil
        if is_internal_side(params.get("orientation", 0)):
            return stock_state.internal_thread(stock, settings, step, major, z_a, z_b)
        return stock_state.external_thread(stock, settings, step, major, z_a, z_b)
    if op.op_type == OpType.FACE:
        x_a, x_b = float_or_none(params.get("start_x")), float_or_none(params.get("end_x"))
        z_a, z_b = float_or_none(params.get("start_z")), float_or_none(params.get("end_z"))
        if None in (x_a, x_b, z_a, z_b):
            return []
        return stock_state.facing(stock, settings, step, x_a, x_b, z_a, z_b)
    return []


def _stock_apply_findings(findings: List[Dict[str, object]], op_lines: List[str], lang, sink, step: int, tool: int) -> None:
    """Befunde des Steps ausgeben: `block` bricht ab, sonst NC-Kommentar am Step-Anfang; `warn` zusaetzlich im Hinweisdialog."""
    parts = stock_state.classify(findings)
    if parts["block"]:
        first = parts["block"][0]
        raise LocalizedValueError(str(first["key"]), **first["params"])
    seen = set()
    comment_lines: List[str] = []
    for severity, prefix in (("warn", "WARN: "), ("hint", "WARN: "), ("info", "")):
        for item in parts[severity]:
            item = dict(item, params=dict(item["params"], step=step))        # Generatoren kennen die Listennummer nicht
            marker = (item["key"], tuple(sorted((k, str(v)) for k, v in item["params"].items() if k != "step")))
            if marker in seen:
                continue
            seen.add(marker)
            text = sanitize_comment_text(gcode_comment(str(item["key"]), lang, **item["params"]))
            wrapped = [text] if len(f"({prefix}{text})") < 240 else textwrap.wrap(text, width=200) or [""]
            comment_lines.extend(f"({prefix}{part})" for part in wrapped)
            if severity == "warn" and isinstance(sink, list):
                sink.append({"key": item["key"], "step": step, "tool": tool, "params": item["params"], "hint": True})
    op_lines[0:0] = comment_lines


def visible_step_number(operations: List[Operation], op: Operation) -> int:
    """Schrittnummer, wie die Programmliste im Panel sie zeigt: Position in
    der uebergebenen Operationsliste (dieselbe Reihenfolge wie
    `model.operations`, Programmkopf eingeschlossen), 1-basiert
    (`ui_flow.renumber_operations`). Einzige Quelle fuer Schrittnummern in
    Generatormeldungen; die G-Code-Kommentare "(Step N: ...)" zaehlen davon
    unabhaengig weiter ohne Programmkopf."""
    for index, candidate in enumerate(operations):
        if candidate is op:
            return index + 1
    raise ValueError("Operation ist nicht Teil des Programms.")


def generate_program_gcode(operations: List[Operation], program_settings: Dict[str, object]) -> List[str]:
    return _generate_program(operations, program_settings)[0]


def review_unverified_tool_geometry(operations: List[Operation], program_settings: Dict[str, object]) -> GeometryReview:
    """Sammellauf: erzeugt das Programm wie `generate_program_gcode`, protokolliert aber alle Werkzeugwarnungen
    (unvollstaendige Werkzeugdaten und erkannte Widersprueche) statt beim ersten abzubrechen. Jede andere
    Ablehnung wirft wie gewohnt - dann gibt es nichts freizugeben. Das Ergebnis enthaelt nie das Programm, nur die
    Befunde und das Freigabe-Token fuer genau diesen Stand."""
    settings = dict(program_settings or {})
    settings[ACK_KEY] = ACK_COLLECT
    settings[MACHINE_DRAFT_ACK_KEY] = "collect"
    _lines, gate = _generate_program(operations, settings)
    return GeometryReview(tuple(gate.findings), gate.fingerprint())


def review_machine_limits(operations: List[Operation], program_settings: Dict[str, object]):
    """Sammellauf ohne Ausgabe: Bericht der Maschinenpruefung (`machine_limits.MachineReport`) fuer genau diesen Stand; nachgewiesene
    Ueberschreitungen und alle anderen Ablehnungen werfen wie bei der Erzeugung. Ohne Grenzen im Programm: `None`."""
    settings = dict(program_settings or {})
    sink: list = []
    settings[MACHINE_REPORT_SINK_KEY] = sink
    settings[ACK_KEY] = ACK_COLLECT
    settings[MACHINE_DRAFT_ACK_KEY] = "collect"
    _generate_program(operations, settings)
    return sink[0] if sink else None


def _geometry_note_lines(findings: List[GeometryFinding], lang: object, *, header: bool) -> List[str]:
    """Dokumentierende Kommentarzeilen zu bestaetigten Werkzeugwarnungen; reine Kommentare ohne Wirkung
    auf die NC-Ausfuehrung (Klammern entfernt, auf Blocklaenge begrenzt)."""
    lines: List[str] = []
    for finding in findings:
        if finding.reason == REASON_CONFLICT:
            # Bestaetigter Widerspruch - die Meldung selbst steht im Programm (Kopf: ganz, Schritt: Kurzform)
            if not header:
                text = gcode_comment("gcode.comment.confirmed_conflict_step", lang, tool=f"{finding.tool:02d}")
            else:
                text = gcode_comment("gcode.comment.confirmed_conflict_header", lang, tool=f"{finding.tool:02d}",
                                     step=finding.step,
                                     message=gcode_comment(finding.key, lang, **finding.message_params))
            for part in textwrap.wrap(sanitize_comment_text(text), width=200) or [""]:
                lines.append(f"(WARN: {part})")
            continue
        checks = ", ".join(gcode_comment(f"geometry.check_short.{name}", lang) for name in finding.skipped)
        reason = gcode_comment(f"geometry.reason.{finding.reason}", lang)
        text = gcode_comment("gcode.comment.unverified_geometry_header" if header
                             else "gcode.comment.unverified_geometry_step", lang,
                             tool=f"{finding.tool:02d}", step=finding.step, reason=reason, checks=checks)
        for part in textwrap.wrap(sanitize_comment_text(text), width=200) or [""]:
            lines.append(f"(WARN: {part})")
    return lines


def _relief_error(problem, fit, feature, thread_op, operations, source_operations, source_settings,
                  settings) -> ValueError:
    """Ablehnung eines nicht freigegebenen Freistichs mit allen Werten aus der geprueften Geometrie. Nachweislich
    passende Vorschlaege (Pruefmodul) werden zusaetzlich am ganzen Programm geprueft und als weitere Zeilen angefuegt;
    der erste uebernehmbare steht in `error.proposal`. Nichts wird geaendert."""
    error = LocalizedValueError(problem["key"], **problem["params"])
    error.proposal = None
    if thread_op is not None and not (settings or {}).get("_thread_proposal_check"):
        step = visible_step_number(operations, thread_op)
        source = "relief" if thread_op.op_type == OpType.RELIEF else "thread"
        for proposal in relief_proposals(fit, source):
            if proposal["changes"]:
                # uebernehmbarer Vorschlag: nur anbieten, wenn das ganze Programm damit alle Pruefungen besteht
                if not _validate_relief_proposal(source_operations, source_settings, operations.index(thread_op),
                                                 proposal["changes"]):
                    continue
                if error.proposal is None:
                    error.proposal = dict(proposal, step=step)
            error.extra_lines.append((proposal["key"], proposal["params"]))
    if thread_op is None:
        return error
    wrapped = ValueError(f"Operation {visible_step_number(operations, thread_op)} ({thread_op.op_type}): {error}")
    wrapped.__cause__ = error
    return wrapped


def _validate_relief_proposal(operations: List[Operation], program_settings: Dict[str, object], index: int,
                              changes: Dict[str, object]) -> bool:
    """Wie `_validate_thread_proposal`: nur wenn eine unabhaengige Kopie des ganzen Programms mit der Aenderung alle
    Generatorpruefungen besteht, wird der Vorschlag als uebernehmbar angeboten. Das Original bleibt unveraendert."""
    candidate_ops = deepcopy(operations)
    if not (0 <= index < len(candidate_ops)):
        return False
    candidate_ops[index].params.update(changes)
    candidate_settings = deepcopy(program_settings or {})
    candidate_settings["_thread_proposal_check"] = True
    candidate_settings[ACK_KEY] = ACK_COLLECT
    candidate_settings[MACHINE_DRAFT_ACK_KEY] = "collect"     # Entwurfsstatus ist fuer die Vorschlagspruefung unerheblich
    try:
        _lines, candidate_gate = _generate_program(candidate_ops, candidate_settings)
    except Exception:
        return False
    return not any(f.reason == REASON_CONFLICT and f.step == index + 1 for f in candidate_gate.findings)


def _generate_program(operations: List[Operation], program_settings: Dict[str, object]) -> Tuple[List[str], GeometryGate]:
    source_operations, source_settings = operations, program_settings   # fuer die Pruefung von Vorschlaegen
    # All derived geometry and state belong to this invocation, never the editor.
    operations = deepcopy(operations)
    settings = deepcopy(program_settings or {})
    gate = make_gate(settings.pop(ACK_KEY, None))
    machine_limits = settings.pop(MACHINE_LIMITS_KEY, None)         # Maschinengrenzen nur fuer diesen Lauf
    machine_draft_ack = settings.pop(MACHINE_DRAFT_ACK_KEY, None)
    for key in list(settings):
        if key.startswith("_") or key.startswith("needs_step_") or key in ("sub_allocator", "contour_subs"):
            settings.pop(key)
    validate_finite_data(settings, "Programmkopf")
    stock_geometry = normalize_stock_settings(settings)      # Rotationshuelle als xa, Vollmaterialdurchmesser getrennt
    settings["_stock_geometry"] = stock_geometry
    _check_stock_producibility(operations, stock_geometry)
    validate_external_retract_clearance(settings)
    for i, op in enumerate(operations):
        try:
            validate_finite_data(op.params, f"Operation {i+1}")
            validate_finite_data(op.path, f"Operation {i+1}.path")
            op.params.pop("_derived_relief", None)
            if op.op_type == OpType.ABSPANEN and op.params.get("contour_name"):
                for key in ("_primitives", "_contour_params"):
                    op.params.pop(key, None)
            if op.op_type == OpType.CONTOUR and "segments" in op.params:
                op.path = build_contour_variants(op.params)["finish_primitives"]
            if op.op_type == OpType.KEYWAY:
                # Ein vorhandener Keilnut-Schritt (altes Projekt) sperrt die Erzeugung mit einer verstaendlichen
                # Meldung - vor jeder Pflichtparameter-Pruefung, nie stillschweigend ausgelassen
                raise LocalizedValueError("message.keyway.unsupported")
            if op.op_type in REQUIRED_KEYS:
                require(op.params, REQUIRED_KEYS[op.op_type], op.op_type)
                if op.op_type in (OpType.FACE, OpType.ABSPANEN, OpType.KEYWAY, OpType.DRILL):
                    require_positive(op.params, REQUIRED_KEYS[op.op_type], op.op_type)
        except ValueError as exc:
            raise ValueError(f"Operation {i+1} ({op.op_type}): {exc}") from exc
    validate_tool_table_completeness(operations, settings.get("tools", {}))
    # Freigabe unbekannter Werkzeuggeometrie (tool_geometry_gate): Stand dieses Laufs festhalten, damit
    # eine spaetere Aenderung an Programm, Parametern oder Werkzeugdaten die Freigabe ungueltig macht.
    settings[GATE_KEY] = gate
    used_tools = set()
    for op in operations:
        try:
            used_tools.add(get_tool_number(op.params))
        except (ValueError, TypeError):
            pass
    tool_table = settings.get("tools") or {}
    gate.input_digest = geometry_digest(
        [(op.op_type, {k: v for k, v in op.params.items() if not str(k).startswith("_")}, op.path) for op in operations],
        {k: v for k, v in settings.items() if not str(k).startswith("_") and k not in ("tools", "lang")},
        {n: tool_table.get(n) for n in sorted(used_tools) if n in tool_table})
    validation_warnings = validate_program_setup(operations, settings)
    machine_findings = []
    if machine_limits is not None:
        machine_findings = check_machine_operations(operations, settings, machine_limits,
                                                    step_of=lambda candidate: visible_step_number(operations, candidate))
        _raise_machine_violations(machine_findings, operations)

    # A DIN-76 relief belongs to the thread endpoint, not to the final point
    # of a contour.  Prepare an immutable per-generation contour variant here
    # so the contour subroutine and every linked rough/finish operation share
    # exactly the same derived geometry.
    contour_by_name = {}
    for op in operations:
        if op.op_type != OpType.CONTOUR:
            continue
        name = str(op.params.get("name") or "").strip()
        if not name:
            continue
        if name in contour_by_name:
            raise ValueError(f"Konturname ist nicht eindeutig: {name!r}")
        contour_by_name[name] = op
        for problem in contour_relief_problems(op.params):
            # manueller DIN-76-Freistich nicht freigegeben (offene Entscheidung, Konflikt oder nicht bewertbar): kein NC
            error = LocalizedValueError(problem["key"], **problem["params"])
            raise ValueError(f"Operation {visible_step_number(operations, op)} ({op.op_type}): {error}") from error
    automatic_reliefs = []
    relief_threads: Dict[int, Operation] = {}
    for thread_op in operations:
        if thread_op.op_type == OpType.THREAD and normalize_thread_relief_mode(
                thread_op.params.get("relief_mode", "off")) == RELIEF_UNDECIDED:
            # altes Projekt mit unbekannter Freistich-Einstellung: nichts wird geraten, der Anwender waehlt
            error = LocalizedValueError("message.relief.undecided")
            raise ValueError(f"Operation {visible_step_number(operations, thread_op)} ({thread_op.op_type}): "
                             f"{error}") from error
        feature = relief_source_spec(thread_op)
        if feature is not None:
            feature["_thread_op_id"] = id(thread_op)
            relief_threads[id(thread_op)] = thread_op
            automatic_reliefs.append(feature)

    derived_contours: Dict[str, Tuple[Dict[str, object], Dict[str, List[Dict[str, object]]]]] = {}
    assigned_reliefs: set[int] = set()
    relief_fits: Dict[int, object] = {}               # nicht zugeordnete Vorlage -> aussagekraeftigstes Pruefergebnis
    relief_users: Dict[int, List[Operation]] = {}      # Gewinde -> Abspan-Steps, die seinen Freistich tragen
    for abspanen_op in (op for op in operations if op.op_type == OpType.ABSPANEN):
        contour_name = str(abspanen_op.params.get("contour_name") or "").strip()
        contour_op = contour_by_name.get(contour_name)
        if contour_op is None or not contour_op.params.get("segments"):
            continue
        side_internal = is_internal_side(abspanen_op.params.get("side", 0))
        candidates = [feature for feature in automatic_reliefs if bool(feature.get("internal")) == side_internal]
        # Der Anker einer Innenkontur ist die
        # Kernbohrung (Konturdurchmesser), nicht der Nenndurchmesser. Eine
        # Kontur im Nenn-Ø wird dagegen weiter abgelehnt (in ihr entstuende
        # kein Gewindeprofil); aussen unveraendert der Nenndurchmesser.
        applicable = []
        for feature in candidates:
            thread_op = relief_threads.get(int(feature.get("_thread_op_id", 0) or 0))
            selected, fit = thread_relief_binding(contour_op.params, feature, thread_op)
            if selected is not None:
                applicable.append(selected)
            elif fit is not None:
                key = id(feature)
                if relief_fit_rank(fit) > relief_fit_rank(relief_fits.get(key)):
                    relief_fits[key] = fit
        if not applicable:
            continue
        params = dict(contour_op.params)
        params["auto_thread_reliefs"] = [dict(feature) for feature in applicable]
        variants = build_contour_variants(params)
        derived_contours[contour_name] = (params, variants)
        for feature in applicable:
            assigned_reliefs.add(int(feature.get("_source_feature_id", id(feature)) or id(feature)))
            thread_op = relief_threads.get(int(feature.get("_thread_op_id", 0) or 0))
            if thread_op is not None:
                thread_op.params["_derived_relief"] = dict(feature)
                relief_users.setdefault(id(thread_op), []).append(abspanen_op)

    # Gewinde-Freistich nicht hergestellt: das Gewinde setzt
    # seinen DIN-Freistich als Gewindeauslauf voraus (G76-Ueberdeckung, freier
    # Bereich der Startpruefung). Stellt keiner der Abspan-Steps, ueber die
    # der Freistich der Kontur zugeordnet ist, ihn mit seinem tatsaechlichen
    # Werkzeugweg her (z. B. "Ignorieren", "Nur Schlichten" ohne Schlicht-
    # Anteil), wird abgelehnt - die Einstellungen bleiben verbindlich.
    for thread_key, users in relief_users.items():
        thread_op = relief_threads[thread_key]
        relief = thread_op.params.get("_derived_relief") or {}
        z_range = (float(relief.get("entry_z", 0.0)), float(relief.get("exit_z", 0.0)))
        if not relief.get("relief_needed", True):
            continue                       # Werkstueck dort schon tiefer als die DIN-Kontur: nichts zu drehen
        if users and not any(
            operation_machines_relief(
                user.params, derived_contours[str(user.params.get("contour_name") or "").strip()][0],
                settings.get("tools") or {}, z_range)
            for user in users
        ):
            try:
                raise LocalizedValueError(
                    "message.relief.not_machined" if thread_op.op_type == OpType.RELIEF
                    else "message.thread.din_relief_ignored", size=str(relief.get("thread_size", "")),
                    contour=str(users[0].params.get("contour_name") or "").strip())
            except LocalizedValueError as exc:
                raise ValueError(
                    f"Operation {visible_step_number(operations, thread_op)} ({thread_op.op_type}): {exc}") from exc

    for feature in automatic_reliefs:
        if id(feature) not in assigned_reliefs:
            fit = relief_fits.get(id(feature))
            problem = relief_problem(feature, fit) if fit is not None else None
            if problem is not None:
                thread_op = relief_threads.get(int(feature.get("_thread_op_id", 0) or 0))
                raise _relief_error(problem, fit, feature, thread_op, operations, source_operations, source_settings,
                                    settings)
            # Seitenrichtige Meldung: innen muss die Kontur die
            # Bohrung auf dem Kern-Ø enthalten, nicht den Gewinde-Nenn-Ø.
            thread_op = relief_threads.get(int(feature.get("_thread_op_id", 0) or 0))
            unassigned = relief_unassigned_problem(feature, thread_op)
            error = LocalizedValueError(unassigned["key"], **unassigned["params"])
            if thread_op is None:
                raise error
            raise ValueError(f"Operation {visible_step_number(operations, thread_op)} ({thread_op.op_type}): {error}") from error

    thread_contours: List[Tuple[bool, Dict[str, List]]] = []
    for abspanen_op in (op for op in operations if op.op_type == OpType.ABSPANEN):
        contour_name = str(abspanen_op.params.get("contour_name") or "").strip()
        if contour_name in derived_contours:
            thread_contours.append((is_internal_side(abspanen_op.params.get("side", 0)), derived_contours[contour_name][1]))
            continue
        contour_op = contour_by_name.get(contour_name)
        if contour_op is not None and contour_op.params.get("segments"):
            thread_contours.append((is_internal_side(abspanen_op.params.get("side", 0)), build_contour_variants(contour_op.params)))
    step_ops = [op for op in operations if op.op_type != OpType.PROGRAM_HEADER]
    for thread_op in step_ops:
        # Innengewinde erst im Ablauf direkt vor ihrem Step:
        # massgeblich ist die Bohrung, die die VORHERIGEN Steps
        # hinterlassen haben - dieser Materialstand entsteht erst beim Erzeugen.
        if (thread_op.op_type == OpType.THREAD and not is_internal_side(thread_op.params.get("orientation", 0))
                and not _thread_start_is_free(thread_op, operations, settings, thread_contours)):
            try:
                raise LocalizedValueError("message.thread.start_in_material",
                                          start_z=float(thread_op.params.get("thread_start_z", 0.0) or 0.0))
            except LocalizedValueError as exc:
                raise ValueError(f"Operation {visible_step_number(operations, thread_op)} ({thread_op.op_type}): {exc}") from exc

    class SubAllocator:
        def __init__(self, start: int = 100):
            self.next_id = start

        def allocate(self) -> int:
            result = self.next_id
            self.next_id += 1
            return result

    settings["sub_allocator"] = SubAllocator()
    lang = settings.get("lang")
    program_name = sanitize_comment_text(settings.get("program_name", "Program"))
    unit = sanitize_comment_text(settings.get("unit", "mm"))
    header_lines: List[str] = [
        "%",
        f"({gcode_comment('gcode.comment.program_generated', lang)})",
        f"({gcode_comment('gcode.comment.program_name', lang, program_name=program_name)})",
        f"({gcode_comment('gcode.comment.unit', lang, unit=unit)})",
    ]
    handler_header_lines = [str(x) for x in settings.get("header_lines", []) or []]
    footer_lines_from_settings = [str(x) for x in settings.get("footer_lines", []) or []]
    park_mode = str(settings.get("park_mode", "toolchange") or "toolchange").strip().lower()
    if park_mode == "program_start":
        # Die Startposition
        # kann nur zur LAUFZEIT bekannt sein (Werkstattbediener faehrt vor
        # Zyklusstart frei), niemals zum Zeitpunkt der G-Code-Erzeugung -
        # deshalb #<_x>/#<_z> (Interpreter-Parameter, "current relative
        # position ... including all offsets", siehe LinuxCNC-Dokumentation
        # docs/src/gcode/overview.adoc) statt eines in Python berechneten
        # Literalwerts. Erfassung VOR jeder eigenen Bewegung/Werkzeugaktion,
        # damit unveraendert die Position gilt, die der Bediener vor
        # Zyklusstart tatsaechlich angefahren hat.
        header_lines.append(f"({gcode_comment('gcode.comment.program_start_position_capture', lang)})")
        header_lines.append("#<_les_start_x> = #<_x>")
        header_lines.append("#<_les_start_z> = #<_z>")
        header_lines.append("")
    header_lines.extend(["G18 G7 G90 G91.1 G40 G80", "G20" if str(unit).strip().lower() in ("inch", "in", "zoll", "imperial") else "G21", "G95", work_coordinate_system(settings), ""])
    stock_info = settings.get("_stock_geometry")
    if stock_info is not None and not stock_info.is_round:
        # Rohteilform und die beiden Durchmesser im Programmkopf; Hinweis auf unterbrochenen Schnitt
        common = dict(d_rot=f"{stock_info.d_rot:.3f}", d_full=f"{stock_info.d_full:.3f}")
        if stock_info.edges is None:
            header_lines.append("(" + sanitize_comment_text(gcode_comment(
                "gcode.comment.stock_rectangle", lang, w=f"{stock_info.width:g}", h=f"{stock_info.height:g}", **common)) + ")")
        else:
            header_lines.append("(" + sanitize_comment_text(gcode_comment(
                "gcode.comment.stock_polygon_odd" if stock_info.edges % 2 else "gcode.comment.stock_polygon", lang, n=stock_info.edges, sw=f"{stock_info.across_flats:g}", **common)) + ")")
    header_lines.append(f"({gcode_comment('gcode.comment.safety_params_begin', lang)})")
    xt = settings.get("xt")
    zt = settings.get("zt")
    toolchange_coords = str(settings.get("toolchange_coords", "") or "").strip().lower()
    if toolchange_coords not in ("work", "machine"):
        xt_abs = settings.get("xt_absolute", True)
        zt_abs = settings.get("zt_absolute", True)
        if bool(xt_abs) != bool(zt_abs):
            toolchange_coords = "mixed"
        else:
            toolchange_coords = "work" if xt_abs and zt_abs else "machine"
    if xt is not None and zt is not None:
        try:
            if toolchange_coords == "machine":
                coord_note = " " + gcode_comment("gcode.comment.coord_note_machine", lang)
            elif toolchange_coords == "mixed":
                coord_note = " " + gcode_comment("gcode.comment.coord_note_mixed", lang)
            else:
                coord_note = " " + gcode_comment("gcode.comment.coord_note_work", lang)
            header_lines.append(
                f"({gcode_comment('gcode.comment.toolchange_point', lang, xt=f'{float(xt):.3f}', zt=f'{float(zt):.3f}', coord_note=coord_note)})"
            )
        except (TypeError, ValueError):
            pass
    xra = settings.get("xra")
    xri = settings.get("xri")
    zra = settings.get("zra")
    zri = settings.get("zri")
    if xra is not None and xri is not None:
        header_lines.append(f"({gcode_comment('gcode.comment.retract_planes_xr', lang, xra=f'{float(xra):.3f}', xri=f'{float(xri):.3f}')})")
    else:
        header_lines.append(f"({gcode_comment('gcode.comment.retract_planes_xr_undefined', lang)})")
    zr_indent = " " * 15  # rein kosmetische Spaltenausrichtung unter XRA/XRI, sprachunabhaengig fix
    if zra is not None and zri is not None:
        header_lines.append(f"({zr_indent}{gcode_comment('gcode.comment.retract_planes_zr', lang, zra=f'{float(zra):.3f}', zri=f'{float(zri):.3f}')})")
    else:
        header_lines.append(f"({zr_indent}{gcode_comment('gcode.comment.retract_planes_zr_undefined', lang)})")
    xa = settings.get("xa")
    za = settings.get("za")
    zi = settings.get("zi")
    if xa is not None:
        try:
            header_lines.append(f"({gcode_comment('gcode.comment.stock_outer_diameter', lang, xa=f'{float(xa):.3f}')})")
        except (TypeError, ValueError):
            pass
    if za is not None and zi is not None:
        try:
            header_lines.append(f"({gcode_comment('gcode.comment.stock_z_range', lang, za=f'{float(za):.3f}', zi=f'{float(zi):.3f}')})")
        except (TypeError, ValueError):
            pass
    header_lines.extend([f"({gcode_comment('gcode.comment.safety_params_end', lang)})", ""])
    for warning in get_machine_limit_warnings(settings):
        header_lines.append(f"(WARN: {sanitize_comment_text(warning)})")
    for warning in validation_warnings:
        # rs274 lehnt Zeilen ab 256 Zeichen ab ("Command too long"): nur dann umbrechen - kuerzere Hinweise (und damit
        # alle bisherigen Programme) bleiben unveraendert
        text = sanitize_comment_text(format_warning(warning, lang))
        parts = [text] if len(f"(WARN: {text})") < 240 else textwrap.wrap(text, width=200) or [""]
        header_lines.extend(f"(WARN: {part})" for part in parts)
    header_lines.append("")

    all_subs: List[List[str]] = []

    def _extract_sub_blocks(block_lines: List[str]) -> List[str]:
        out: List[str] = []
        i = 0
        while i < len(block_lines):
            line = block_lines[i].strip()
            m = re.match(r"^o\s*<?\s*(\d+)\s*>?\s+sub\b", line, flags=re.IGNORECASE)
            if m:
                sub_block = [block_lines[i]]
                i += 1
                while i < len(block_lines):
                    sub_block.append(block_lines[i])
                    if re.match(rf"^o\s*<?\s*{re.escape(m.group(1))}\s*>?\s+endsub\b", block_lines[i].strip(), flags=re.IGNORECASE):
                        i += 1
                        break
                    i += 1
                all_subs.append(sub_block)
                continue
            out.append(block_lines[i])
            i += 1
        return out

    def _check_jaw_limit(op: Operation, op_lines: List[str], settings: Dict[str, object],
                         start_z: Optional[float], start_x: Optional[float] = None,
                         active_tool: Optional[int] = None) -> None:
        """ZB ist die Backengrenze. Kein Teil
        eines Aussenwerkzeugs (Steuerpunkt, Schneidenkreis auch unter
        G41.1/G42.1, Einstichplatte, Gewindeprofil) darf naeher als der
        Backen-Sicherheitsrand an ZB oder dahinter fahren. Innenbearbeitung
        nicht (siehe jaw_limit.py)."""
        limit = jaw_limit(settings)
        if limit is None or not operation_is_external(op):
            return
        zb, margin = limit
        subs: Dict[int, List[str]] = dict(contour_sub_blocks)
        for block in all_subs:
            m = re.match(r"^o\s*<?\s*(\d+)\s*>?\s+sub\b", str(block[0]).strip(), flags=re.IGNORECASE) if block else None
            if m:
                subs.setdefault(int(m.group(1)), [str(line) for line in block])
        tool = get_tool_number(op.params) if active_tool is None else active_tool
        radius, orientation = tool_nose(settings, tool)
        from .jaw_limit import axial_half_width_for, guard_machine_moves
        half_width = axial_half_width_for(op, settings, tool)
        reach, where = tool_reach_min_z(op_lines, nose_radius=radius, orientation=orientation, subs=subs,
                                        start_z=start_z, start_x=start_x, tools=settings.get("tools"),
                                        axial_half_width=half_width)
        # Werkstueck auf der +Z-Seite der Backen (Z0 vorn, Backen bei ZB < 0).
        allowed = zb + margin
        if reach is not None and reach < allowed - 1e-7:
            raise LocalizedValueError("message.chuck.jaw_limit_exceeded", z_tool=reach, zb=zb, margin=margin,
                                      z_allowed=allowed, line=where[:60])
        op_lines[:] = guard_machine_moves(op_lines, op, settings, tool)

    contour_subs: Dict[str, int] = {}
    contour_geom_map: Dict[tuple, int] = {}

    def _round6(val: object) -> float:
        try:
            return round(float(val), 6)
        except Exception:
            return 0.0

    def _contour_key_from_primitives(prims: List[Dict[str, object]]) -> tuple:
        key_items: List[tuple] = []
        for pr in prims:
            typ = pr.get("type")
            if typ == "line":
                p1 = pr.get("p1") or (0.0, 0.0)
                p2 = pr.get("p2") or (0.0, 0.0)
                key_items.append(("l", _round6(p1[0]), _round6(p1[1]), _round6(p2[0]), _round6(p2[1])))
            elif typ == "arc":
                p1 = pr.get("p1") or (0.0, 0.0)
                p2 = pr.get("p2") or (0.0, 0.0)
                c = pr.get("c") or pr.get("center") or (0.0, 0.0)
                key_items.append(("a", _round6(p1[0]), _round6(p1[1]), _round6(p2[0]), _round6(p2[1]), _round6(c[0]), _round6(c[1]), bool(pr.get("ccw"))))
        return tuple(key_items)

    def _contour_key_from_points(points: List[Tuple[float, float]]) -> tuple:
        return tuple((_round6(x), _round6(z)) for x, z in points)

    # Kontur-Subroutinen werden hier fuer JEDE Kontur mit Namen vorab allokiert,
    # weil generate_abspanen_gcode() die zugewiesene Nummer schon kennen muss,
    # falls es einen G71/G72-Zyklus (Q<num>) darauf aufbaut. Ob das tatsaechlich
    # passiert, steht aber erst nach der Haupt-Ablaufgenerierung fest (z. B.
    # faellt Innenbearbeitung ohne zyklustaugliche Kontur auf Move-based-Code
    # zurueck und referenziert die Subroutine nie). Der Rumpf wird deshalb erst
    # NACH main_flow_lines eingehaengt (siehe unten), gefiltert auf tatsaechlich
    # per "Q<num>" referenzierte Nummern - sonst bliebe eine "o<n> sub ... endsub"
    # -Definition im Programm stehen, die nie aufgerufen wird.
    contour_sub_blocks: Dict[int, List[str]] = {}
    for op in operations:
        if op.op_type != OpType.CONTOUR:
            continue
        name = str(op.params.get("name") or "").strip()
        if not name or not op.path:
            continue
        derived = derived_contours.get(name)
        path_for_sub = derived[1]["finish_primitives"] if derived else op.path
        if isinstance(path_for_sub[0], dict):
            key = ("prims", _contour_key_from_primitives(path_for_sub))
            if key not in contour_geom_map:
                contour_geom_map[key] = settings["sub_allocator"].allocate()
                contour_sub_blocks[contour_geom_map[key]] = contour_sub_from_primitives(path_for_sub, contour_geom_map[key])
            contour_subs[name] = contour_geom_map[key]
        else:
            key = ("pts", _contour_key_from_points(path_for_sub))
            if key not in contour_geom_map:
                contour_geom_map[key] = settings["sub_allocator"].allocate()
                contour_sub_blocks[contour_geom_map[key]] = contour_sub_from_points(path_for_sub, contour_geom_map[key])
            contour_subs[name] = contour_geom_map[key]

    settings["contour_subs"] = contour_subs
    helper_subs = settings.get("helper_subs", None)
    if helper_subs:
        for sb in helper_subs:
            all_subs.append([str(x) for x in sb])
    if any(op.op_type == OpType.GROOVE for op in operations):
        all_subs.append(groove_sub_definition())

    main_flow_lines: List[str] = []
    if handler_header_lines:
        has_tool = any(get_tool_number(op.params) > 0 for op in operations if op.op_type not in (OpType.PROGRAM_HEADER, OpType.CONTOUR))
        if not has_tool:
            main_flow_lines.extend(handler_header_lines)
    first_tool = 0
    for op in operations:
        if op.op_type in (OpType.PROGRAM_HEADER, OpType.CONTOUR):
            continue
        tval = get_tool_number(op.params)
        if tval > 0:
            first_tool = tval
            break
    if first_tool > 0 and int(float(settings.get("_current_tool", 0))) == 0:
        pre_tool_lines: List[str] = []
        # Der Bediener hat nach dem Einrichten bzw. Werkstueckwechsel manuell
        # freigefahren. Das aktuell geladene Werkzeug prueft LinuxCNC erst zur
        # Laufzeit; die Generatorposition bleibt danach bewusst unbekannt.
        append_initial_tool_check(pre_tool_lines, first_tool, settings)
        main_flow_lines.extend(pre_tool_lines)
    main_flow_lines.append("")

    step_num = 0
    step_map: Dict[int, int] = {}
    previous_op = None
    for op in operations:
        if op.op_type == OpType.PROGRAM_HEADER:
            continue
        step_num += 1
        list_number = visible_step_number(operations, op)
        step_map[step_num] = list_number
        gate.set_context(list_number, op.op_type)
        geometry_mark = gate.mark()
        settings["_active_retract_mode"] = _active_retract_mode_for_op(op)
        if op.op_type == OpType.DRILL and resolve_drill_mode(op.params) != "G84":
            # Gewindebohren (G84) oeffnet keinen zylindrischen Freiraum ueber die
            # Kernbohrung hinaus (Gewindeprofil) - nur Bohrzyklen gehen in den
            # Materialstand (bisher auch G84 mit dem eingetragenen Ø).
            drill_diameter = float_or_none(op.params.get("diameter"))
            from .jaw_limit import tool_nose as _drill_tool_nose
            drill_tool_radius, _ = _drill_tool_nose(settings, get_tool_number(op.params))
            if drill_diameter is not None and drill_diameter > 0.0 and drill_tool_radius > 1e-9:
                # Weicht der Bohrer-Ø der Werkzeugtabelle ab (bestaetigte Warnung), gilt der kleinere als Bohrung
                drill_diameter = min(drill_diameter, 2.0 * drill_tool_radius)
            if drill_diameter is not None and drill_diameter > 0.0:
                settings["_last_drill_diameter"] = drill_diameter
            # Die Tiefe steht im Bohrpfad (Panel: build_drill_path) bzw. in
            # params["depth"] (positiv, wie G8x). Ohne Bohrpfad erzeugt
            # generate_drill_gcode keinen Bohrzyklus - dann darf auch keine
            # Bohrung in den Materialstand.
            drill_depth = float_or_none(op.path[-1][1]) if op.path else None
            if drill_depth is None and op.path:
                _d_raw = float_or_none(op.params.get("depth"))
                drill_depth = -abs(_d_raw) if _d_raw is not None else None
            # Ohne Bohrer-Ø traegt der Step
            # nichts in den Materialstand ein - ein Ø0-Datensatz machte den
            # Innen-Materialstand sonst "bekannt" (Schruppstart, Kernloch).
            if drill_depth is not None and (drill_diameter or 0.0) > 0.0:
                # Die Bohrung gehoert zum
                # Materialstand (innen). Die Bohrtiefe ist die Position der
                # Spitze (LES-Definition, `build_drill_path`): der volle Ø
                # reicht nur bis zum Spitzenansatz, darunter der Kegel bis zur
                # Spitze (bisher voller Ø bis zur Spitze - der
                # Kegel galt als frei). Liegt der Spitzenansatz vor der Stirn,
                # beginnt der Kegel an der Stirn mit dem dort erreichten Ø.
                _za = float(settings.get("za") or 0.0) + 1e-3
                _d = drill_diameter or 0.0
                _tip = drill_tip_length(_d)
                _full_depth = drill_depth + _tip
                if _full_depth < _za:
                    _top_d = _d
                    _cuts = [((0.0, _za), (_d, _za)), ((_d, _za), (_d, _full_depth)), ((_d, _full_depth), (0.0, drill_depth))]
                else:
                    _top_d = _d * (_za - drill_depth) / _tip if _tip > 1e-9 else _d
                    _cuts = [((0.0, _za), (_top_d, _za)), ((_top_d, _za), (0.0, drill_depth))]
                settings["_last_drill_depth"] = drill_depth
                settings["_last_drill_full_depth"] = min(_full_depth, _za)
                _record_roughed_material(settings, ("", False, "drill"), base=[], cuts=_cuts, allow=(0.0, 0.0))
        op_tool = get_tool_number(op.params)
        if op_tool > 0:
            tool_lines: List[str] = []
            previous_tool = int(settings.get("_current_tool", 0))
            previous_pos = (_motion_state(settings).x, _motion_state(settings).z)
            # Reine Werkzeugwechsel-Positionierung vor dem Operationskoerper -
            # die eigentliche, operationsspezifische Drehzahl (inkl. CSS-
            # Parametern) wird gleich danach vom jeweiligen Operations-
            # Generator selbst per append_tool_and_spindle() gesetzt.
            append_tool_and_spindle(tool_lines, op_tool, None, settings, require_spindle=False)
            if tool_lines:
                change = next((i for i, line in enumerate(tool_lines) if re.match(r"T\d+ M6", line)), len(tool_lines))
                before, after = tool_lines[:change], tool_lines[change:]
                if previous_op is not None:
                    _check_jaw_limit(previous_op, before, settings, previous_pos[1], previous_pos[0], previous_tool)
                _check_jaw_limit(op, after, settings, None)
                if op.op_type == OpType.ABSPANEN:
                    # Anfahrt nach dem Werkzeugwechsel gehoert zur Bewegungs-
                    # pruefung des Innen-Abspanens (ZRI hinter dem Teil).
                    known = previous_pos if None not in previous_pos else None
                    _, changed_at = _motion_segments(before, known, with_end=True)
                    if not _toolchange_position_is_les(settings):
                        changed_at = None   # LinuxCNC faehrt beim M6 selbst: Position danach unbekannt
                    settings["_approach_moves"] = _motion_segments(after, changed_at)
                tool_lines = before + after
                main_flow_lines.extend(tool_lines)
        if op.op_type == OpType.ABSPANEN:
            contour_name = op.params.get("contour_name")
            if contour_name:
                contour_op = contour_by_name.get(str(contour_name).strip())
                if contour_op and contour_op.path:
                    derived = derived_contours.get(str(contour_name).strip())
                    if derived:
                        op.params["_contour_params"] = derived[0]
                        op.params["_primitives"] = derived[1]["finish_primitives"]
                        op.path = primitives_to_points(derived[1]["finish_primitives"])
                    elif isinstance(contour_op.params, dict):
                        op.params["_contour_params"] = dict(contour_op.params)
                    if not derived and isinstance(contour_op.path[0], dict):
                        op.params["_primitives"] = contour_op.path
                        op.path = primitives_to_points(contour_op.path)
                    else:
                        if not derived:
                            op.path = contour_op.path
                else:
                    raise ValueError(f"Operation {list_number} ({op.op_type}): Kontur {contour_name!r} fehlt oder ist leer.")
        main_flow_lines.append("")
        op_title = sanitize_comment_text(op.params.get("title", op.op_type))
        tool_val = get_tool_number(op.params)
        tools = settings.get("tools", {})
        tool_desc = ""
        if tool_val > 0 and tool_val in tools:
            tool_desc = f" | T{tool_val}: {sanitize_comment_text(tools[tool_val].get('comment', ''))}"
        start_z_before_op = _motion_state(settings).z
        start_x_before_op = _motion_state(settings).x
        # Nach einem Abstich ist das Werkstueck
        # auf der bearbeiteten Seite abgetrennt - weitere materialbearbeitende
        # Steps duerfen nicht stillschweigend erzeugt werden.
        if settings.pop("_parted_off", False) and op.op_type in _MATERIAL_OPS_AFTER_PARTING:
            try:
                raise LocalizedValueError("message.program.step_after_parting", step=list_number, op_type=str(op.op_type))
            except LocalizedValueError as exc:
                raise ValueError(f"Operation {list_number} ({op.op_type}): {exc}") from exc
        try:
            if (op.op_type == OpType.THREAD and is_internal_side(op.params.get("orientation", 0))
                    and not _thread_start_is_free(op, operations, settings, thread_contours)):
                raise LocalizedValueError("message.thread.start_in_material",
                                          start_z=float(op.params.get("thread_start_z", 0.0) or 0.0))
            settings.pop(stock_state.FINDINGS_KEY, None)
            stock_findings = _stock_step_findings(op, settings, list_number)
            op_lines = _extract_sub_blocks(gcode_for_operation(op, settings))
            stock_findings = stock_findings + list(settings.pop(stock_state.FINDINGS_KEY, None) or [])
            if op.op_type == OpType.THREAD:
                # Gewinde gegen Material ausserhalb des Gewindes mit dem ausgegebenen G76 und dem Materialstand direkt
                # vor diesem Step; die Pruefungen des Gewindegenerators haben Vorrang
                end_finding = thread_end_profile_check(op, settings, op_lines,
                                                       (start_x_before_op, start_z_before_op))
                end_note = None
                confirmed_by_gate = False
                reason = (end_finding or {}).get("reason")
                if reason in ("no_material_state", "tool_unknown", "edges_unchecked", "moves_unproven"):
                    # Nicht durchgefuehrte bzw. nur teilweise moegliche Pruefung ist keine bestandene: sichtbar im
                    # Programm und im Panel; der nicht beschriebene Bereich liegt beim Anwender
                    end_note = {"no_material_state": "gcode.comment.thread_end_material_unchecked",
                                "tool_unknown": "gcode.comment.thread_end_tool_unchecked",
                                "edges_unchecked": "gcode.comment.thread_end_edges_unchecked",
                                "moves_unproven": "gcode.comment.thread_g76_moves_unproven"}[reason]
                    end_finding = None
                relief_note = None
                derived = op.params.get("_derived_relief")
                if end_note is not None and isinstance(derived, dict) and derived.get("relief_needed", True):
                    if reason in ("tool_unknown", "edges_unchecked"):
                        # Fall C: die DIN-76-Kontur ist gueltig, die Schneide des Gewindewerkzeugs aber nicht
                        # vollstaendig bekannt - die Kollisionsfreiheit Werkzeug/Freistich ist nicht nachweisbar. Wie jede
                        # Klasse-B-Pruefung der Werkzeuggeometrie: ohne ausdrueckliche Freigabe (Dialog, Token) wird
                        # abgelehnt; nur genau dieser Befund entfaellt, alle anderen Pruefungen laufen weiter. Nachgewiesene
                        # Kollisionen kommen hier nie an (sie lehnen vorher ohne Freigabemoeglichkeit ab).
                        gate_unverified(settings, "message.thread.relief_tool_unverified",
                                        tool=get_tool_number(op.params), skipped=("thread_relief_tool_collision",),
                                        step=list_number)
                    else:
                        relief_note = "gcode.comment.thread_relief_unverified"
                elif end_note is not None and reason in ("tool_unknown", "edges_unchecked"):
                    # Gewinde ohne Werkzeugtabelle bzw. mit unvollstaendigen Werkzeugdaten bleibt erzeugbar. Im
                    # Sammel-/Freigabelauf des Panels wird die fehlende Pruefmoeglichkeit ueber die gemeinsame Freigabe
                    # (Dialog, Abbrechen als Standard) bestaetigt; ohne Freigabelauf (Generator-API) bleibt es beim
                    # Kommentar und Hinweis. Fehlender Eintrag in geladener Tabelle: Vollstaendigkeitspruefung.
                    gate = gate_for(settings)
                    if gate is not None and gate.active:
                        tool_no = get_tool_number(op.params)
                        key = ("message.thread.tool_table_missing"
                               if thread_tool_data_state(tools, tool_no) == "table_missing"
                               else "message.thread.tool_geometry_unverified")
                        gate_unverified(settings, key, tool=tool_no, skipped=("thread_end_tool_check",), step=list_number)
                        confirmed_by_gate = True
                if end_note is not None:
                    note = sanitize_comment_text(gcode_comment(end_note, lang, step=list_number,
                                                               tool=f"{get_tool_number(op.params):02d}"))
                    # wie die Kopfwarnungen: erst ab 240 Zeichen umbrechen (rs274: Zeilen ab 256 Zeichen ungueltig)
                    parts = [note] if len(f"(WARN: {note})") < 240 else textwrap.wrap(note, width=200) or [""]
                    op_lines[0:0] = [f"(WARN: {part})" for part in parts]
                    sink = (source_settings or {}).get(GENERATION_NOTES_KEY)
                    if isinstance(sink, list) and not confirmed_by_gate:    # bestaetigte Luecke nicht zweimal melden
                        sink.append({"key": end_note, "step": list_number, "tool": get_tool_number(op.params)})
                    if relief_note is not None:
                        extra = sanitize_comment_text(gcode_comment(relief_note, lang, step=list_number,
                                                                    tool=f"{get_tool_number(op.params):02d}"))
                        op_lines[0:0] = [f"(WARN: {part})" for part in
                                         ([extra] if len(f"(WARN: {extra})") < 240 else textwrap.wrap(extra, width=200))]
                        if isinstance(sink, list):
                            sink.append({"key": relief_note, "step": list_number, "tool": get_tool_number(op.params)})
                if end_finding is not None:
                    if end_finding.get("approach_candidates") is not None:
                        end_finding = _first_valid_approach(source_operations, source_settings, list_number,
                                                            end_finding)
                    elif end_finding.get("proposal") and not (source_settings or {}).get("_thread_proposal_check"):
                        end_finding = _validate_thread_proposal(source_operations, source_settings, list_number,
                                                                end_finding)
                    _confirm_thread_end_collision(settings, list_number, get_tool_number(op.params), end_finding)
            if op_lines and any(not line.startswith("(") for line in op_lines) and op.op_type not in (OpType.CONTOUR, OpType.PROGRAM_HEADER):
                emit_safe_retract_for_op(op_lines, settings, op.op_type, current_pos=estimate_operation_end_pos(op))
                previous_op = op
            _check_jaw_limit(op, op_lines, settings, start_z_before_op, start_x_before_op)
            if op_lines and (op.op_type == OpType.FACE
                             or (op.op_type == OpType.ABSPANEN and not is_internal_side(op.params.get("side", 0)))):
                # Aussenwerkzeug mit Kante hinter der Spitze: die
                # ausgegebenen Eilgaenge gegen den Restmaterialstand ausgewertet.
                rear_warning = external_step_audit(
                    op_lines, settings, get_tool_number(op.params),
                    (start_x_before_op, start_z_before_op) if None not in (start_x_before_op, start_z_before_op) else None,
                    face_end=((float(op.params.get("end_x", 0.0) or 0.0), float(op.params.get("end_z", 0.0) or 0.0))
                              if op.op_type == OpType.FACE else None))
                if rear_warning:
                    # LinuxCNC limits an input block to 255 bytes, including
                    # comments. Keep the complete warning in shorter blocks,
                    # with room left for optional line numbers on export.
                    parts = textwrap.wrap(rear_warning[len("(WARN: "):-1], width=220)
                    op_lines[0:0] = [f"(WARN: {part})" for part in parts]
            if stock_findings:
                _stock_apply_findings(stock_findings, op_lines, lang, (source_settings or {}).get(GENERATION_NOTES_KEY),
                                      list_number, get_tool_number(op.params))
            if op.op_type == OpType.GROOVE and _is_parting_off(op):
                settings["_parted_off"] = True
            if op.op_type == OpType.FACE:
                _record_face_material(op, settings)
        except ValueError as exc:
            raise ValueError(f"Operation {list_number} ({op.op_type}): {exc}") from exc
        step_geometry_notes = _geometry_note_lines(gate.since(geometry_mark), lang, header=False)
        if op_lines and any(not line.startswith("(") for line in op_lines):
            main_flow_lines.append(f"(Step {step_num}: {op_title}{tool_desc})")
            main_flow_lines.extend(step_geometry_notes)
            main_flow_lines.extend(op_lines)
        elif op_lines and op.op_type != OpType.CONTOUR:
            main_flow_lines.append(f"(Step {step_num}: {op_title}{tool_desc})")
            main_flow_lines.extend(step_geometry_notes)
            main_flow_lines.extend(op_lines)

    if contour_sub_blocks:
        referenced_text = "\n".join(main_flow_lines)
        referenced_blocks = [
            contour_sub_blocks[sub_num]
            for sub_num in sorted(contour_sub_blocks)
            if re.search(rf"\bQ{sub_num}\b", referenced_text)
        ]
        all_subs[0:0] = referenced_blocks

    if gate.mode == MODE_ACK and gate.findings and gate.fingerprint() != gate.token:
        # Programm, Parameter, Werkzeugdaten oder Befunde weichen vom bestaetigten Stand ab.
        raise UnverifiedToolGeometryError("message.geometry.confirmation_outdated", gate.findings[0])
    if gate.findings and header_lines and header_lines[-1] == "":
        header_lines[-1:-1] = _geometry_note_lines(gate.findings, lang, header=True)   # vor der Leerzeile am Kopfende
    lines: List[str] = []
    lines.extend(header_lines)
    if all_subs:
        lines.extend(["", "(=== Subroutine Definitions ===)"])
        for sb in all_subs:
            lines.extend(sb)
        lines.extend(["(=== End Subroutines ===)", ""])
    lines.extend(main_flow_lines)
    end_lines = footer_lines_from_settings or get_end_park_lines(settings)
    # Programmende nach einer Innenbearbeitung mit Rueckzugsebene hinter der
    # Rohteil-Stirn: die Endfahrt begann schraeg am Innenpunkt
    # und lief je nach Endposition durch das Rohteil. Erst wie vor einem
    # Werkzeugwechsel axial auf die aeussere Z-Ebene, dann radial auf die
    # aeussere X-Ebene. Ebene vor der Stirn: unveraendert.
    state = _motion_state(settings)
    outer = get_safe_position_for_mode(settings, internal=False)
    za_end = float_or_none(settings.get("za"))
    if (end_lines and outer and state.x is not None and state.z is not None and za_end is not None
            and state.z < za_end - 1e-6
            and str(settings.get("_active_retract_mode", "") or "").strip().lower() == "internal"):
        end_lines = [f"G0 Z{outer[1]:.3f}", f"G0 X{outer[0]:.3f}"] + list(end_lines)
    if previous_op is not None:
        _check_jaw_limit(previous_op, end_lines, settings, _motion_state(settings).z,
                         _motion_state(settings).x, int(settings.get("_current_tool", 0)))
    lines.append("")
    lines.extend(end_lines)
    lines.append("")
    lines.extend(["M5", "M9", "M30", "%"])
    invalid_arc = first_invalid_arc(lines)
    if invalid_arc is not None:
        # Sicherheitsnetz: kein Programm mit einem Bogen, den LinuxCNC als "Zero-radius arc" o. Ae.
        # ablehnen wuerde; die Kontur selbst prueft schon beim Erzeugen (`build_contour_variants`).
        raise LocalizedValueError("message.gcode.invalid_arc", line=invalid_arc[0], reason=invalid_arc[1],
                                  r1=f"{invalid_arc[2]:.4f}", r2=f"{invalid_arc[3]:.4f}")
    if machine_limits is not None:
        lines = _finish_machine_check(lines, operations, settings, machine_limits, machine_findings, machine_draft_ack,
                                      (source_settings or {}).get(MACHINE_REPORT_SINK_KEY), step_map)
    return lines, gate


def _raise_machine_violations(findings, operations) -> None:
    """Nachgewiesene Ueberschreitungen bekannter Grenzen: keine Erzeugung. Der erste Befund ist die Meldung, die uebrigen stehen
    darunter; vorhandene Korrekturen (Schrittparameter) gehen als gebuendelter Vorschlag an den Anwender (nie automatisch)."""
    violations = [f for f in findings if f.severity == MACHINE_VIOLATION]
    if not violations:
        return
    first = violations[0]
    error = LocalizedValueError(f"machine.finding.{first.code}", **first.message_params)
    for other in violations[1:]:
        error.extra_lines.append((f"machine.finding.{other.code}", other.message_params))
    by_step: Dict[int, Dict[str, float]] = {}
    for finding in violations:
        for key, value in finding.correction:
            if finding.step and key not in by_step.setdefault(finding.step, {}):
                by_step[finding.step][key] = value
    by_step = {step: values for step, values in by_step.items() if values}
    if by_step:
        details = [{"step": f.step, "key": key, "new": value, "limit": f.limit, "unit": f.unit, "basis": f.basis, "code": f.code,
                    "bound": f.correction_bound, "direction": correction_direction(f.code)}
                   for f in violations for key, value in f.correction if f.step and by_step.get(f.step, {}).get(key) == value]
        error.proposal = {"step": next(iter(by_step)), "machine": True, "changes_by_step": by_step, "details": details,
                          "changes": dict(by_step[next(iter(by_step))])}
    op_type = first.op_type or "program"
    raise ValueError(f"Operation {first.step or 1} ({op_type}): {error}") from error


def _machine_context_digest(operations: List[Operation], offsets) -> str:
    """Fingerabdruck von Schritten (ohne abgeleitete Geometrie), Werkstuecknullpunkt und Werkzeugoffsets: eine Entwurfsbestaetigung
    gilt nur fuer genau diesen Stand."""
    import hashlib
    import json
    payload = [[str(op.op_type), {k: v for k, v in sorted(op.params.items()) if not str(k).startswith("_") and k not in ("source_path", "path")}]
               for op in operations]
    tools = {str(n): list(pair) for n, pair in sorted(offsets.tools.items())}
    text = json.dumps([payload, offsets.work_x, offsets.work_z, tools], sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _finish_machine_check(lines: List[str], operations: List[Operation], settings: Dict[str, object], limits, findings,
                          draft_ack, sink, step_map) -> List[str]:
    """Verfahrgrenzen am erzeugten NC-Text, Bericht, Kopfkommentare. Ein Entwurf (unvollstaendige Pruefung) braucht die
    ausdrueckliche Bestaetigung des Anwenders (`machine_draft_ack` = Signatur des Berichts); `"collect"` sammelt nur."""
    offsets = machine_offsets(settings)
    scanned = scan_machine(lines, limits, offsets, step_map)
    findings = list(findings) + scanned.findings
    _raise_machine_violations(findings, operations)
    report = build_machine_report(limits, findings, coverage=scanned.coverage, context=_machine_context_digest(operations, offsets))
    if isinstance(sink, list):
        sink.clear()
        sink.append(report)
    confirmed = False
    if report.is_draft and draft_ack != "collect":
        if draft_ack != report.signature():
            raise MachineDraftRequired("machine.draft_required" if draft_ack in (None, "") else "machine.draft_outdated", report)
        confirmed = True
    lang = settings.get("lang")
    lines = list(lines)
    lines[4:4] = machine_header_lines(report, limits, lang, draft_confirmed=confirmed)
    return lines


__all__ = ["gcode_for_operation", "generate_program_gcode", "review_machine_limits", "review_unverified_tool_geometry"]
