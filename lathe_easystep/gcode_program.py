from __future__ import annotations

import re
import textwrap
from copy import deepcopy

from .numeric import validate_finite_data
from typing import Dict, List, Optional, Tuple

from .checks import format_warning, validate_program_setup, validate_tool_table_completeness
from .comments import unnumbered_comment
from .contour_logic import (
    build_contour_variants,
    thread_relief_for_contour,
    thread_core_diameter,
    thread_relief_spec,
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
    UnverifiedToolGeometryError, digest as geometry_digest, make_gate,
)
from .gcode_utils import (
    REQUIRED_KEYS,
    LocalizedValueError,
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
from .jaw_limit import jaw_limit, operation_is_external, tool_nose, tool_reach_min_z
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
        return []
    validate_finite_data(p, "TURN")
    validate_finite_data(path, "TURN path")
    feed = float(p.get("feed", 0.2))
    safe_z = float(p.get("safe_z", 2.0))
    if float(f"{feed:.3f}") <= 0.0:
        raise ValueError("TURN: Vorschub muss auch nach Ausgaberundung groesser als null sein.")
    lines: List[str] = []
    append_tool_and_spindle(lines, get_tool_number(p), p.get("spindle"), settings)
    # SICHERHEITSFUND 2026-09-13 (LES-042): direktes "M8" ohne zugehoeriges
    # "M9" - Kuehlmittel blieb nach dieser (heute nur noch ueber alte
    # gespeicherte Programme erreichbaren, siehe TODO.md) Operation dauerhaft
    # an. `emit_coolant()` gibt immer explizit den aktuellen Sollzustand aus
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
        return []
    validate_finite_data(p, "BORE")
    validate_finite_data(path, "BORE path")
    feed = float(p.get("feed", 0.15))
    safe_z = float(p.get("safe_z", 2.0))
    if float(f"{feed:.3f}") <= 0.0:
        raise ValueError("BORE: Vorschub muss auch nach Ausgaberundung groesser als null sein.")
    lines: List[str] = []
    append_tool_and_spindle(lines, get_tool_number(p), p.get("spindle"), settings)
    # SICHERHEITSFUND 2026-09-13 (LES-042): siehe gcode_for_turn oben.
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
    """LES-056 (2026-09-29, rs274-Nachweis): G76 stellt am Gewindestart bei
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
        # F4: Innengewinde-Kern D1 aus der zentralen Gewindegeometrie (wie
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
    # F4/F5 (Praxis-Audit 2026-10-02): bei Innengewinde liegt die Kontur auf
    # dem Kerndurchmesser; der Start kann in der bereits offenen Bohrung (xi)
    # liegen, die kleiner als der Kerndurchmesser ist. Der bekannte
    # Materialstand (xi, Bohrung, vorherige Steps) ist massgeblich.
    if internal:
        # F4/F5 (Praxis-Audit 2026-10-02): eine Kern-/Vorbereitungsbohrung ist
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


# F9 (Praxis-Audit 2026-10-02): diese Step-Arten entfernen Material und sind
# nach einem Abstich nicht mehr erzeugbar. CONTOUR (reine Definition, kein
# G-Code) und KEYWAY (rotierendes Fraeswerkzeug am abgetrennten Rest, kein
# stiller Luftweg) bleiben erlaubt.
_MATERIAL_OPS_AFTER_PARTING = frozenset({
    OpType.FACE, OpType.ABSPANEN, OpType.GROOVE, OpType.THREAD, OpType.DRILL,
})


def _is_parting_off(op: Operation) -> bool:
    """F9: ein Abstich trennt das Werkstueck auf der bearbeiteten Seite ab.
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
    """Planen im Materialzustand (Praxis-Audit 2026-10-02): aus den Step-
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
    # Materialstand (2026-10-05): G72 raeumt nur bis start_x - ueber einer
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
    """Sammellauf: erzeugt das Programm wie `generate_program_gcode`, protokolliert aber alle Klasse-B-
    Befunde (Werkzeuggeometrie nicht bekannt) statt beim ersten abzubrechen. Jede andere Ablehnung
    (Klasse C) wirft wie gewohnt - dann gibt es nichts freizugeben. Das Ergebnis enthaelt nie das
    Programm, nur die Befunde und das Freigabe-Token fuer genau diesen Stand."""
    settings = dict(program_settings or {})
    settings[ACK_KEY] = ACK_COLLECT
    _lines, gate = _generate_program(operations, settings)
    return GeometryReview(tuple(gate.findings), gate.fingerprint())


def _geometry_note_lines(findings: List[GeometryFinding], lang: object, *, header: bool) -> List[str]:
    """Dokumentierende Kommentarzeilen zu freigegebenen Klasse-B-Befunden; reine Kommentare ohne Wirkung
    auf die NC-Ausfuehrung (Klammern entfernt, auf Blocklaenge begrenzt)."""
    lines: List[str] = []
    for finding in findings:
        checks = ", ".join(gcode_comment(f"geometry.check_short.{name}", lang) for name in finding.skipped)
        reason = gcode_comment(f"geometry.reason.{finding.reason}", lang)
        text = gcode_comment("gcode.comment.unverified_geometry_header" if header
                             else "gcode.comment.unverified_geometry_step", lang,
                             tool=f"{finding.tool:02d}", step=finding.step, reason=reason, checks=checks)
        for part in textwrap.wrap(sanitize_comment_text(text), width=200) or [""]:
            lines.append(f"(WARN: {part})")
    return lines


def _generate_program(operations: List[Operation], program_settings: Dict[str, object]) -> Tuple[List[str], GeometryGate]:
    # All derived geometry and state belong to this invocation, never the editor.
    operations = deepcopy(operations)
    settings = deepcopy(program_settings or {})
    gate = make_gate(settings.pop(ACK_KEY, None))
    for key in list(settings):
        if key.startswith("_") or key.startswith("needs_step_") or key in ("sub_allocator", "contour_subs"):
            settings.pop(key)
    validate_finite_data(settings, "Programmkopf")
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
    automatic_reliefs = []
    relief_threads: Dict[int, Operation] = {}
    for thread_op in operations:
        if thread_op.op_type != OpType.THREAD:
            continue
        feature = thread_relief_spec(thread_op.params)
        if feature is not None:
            feature["_thread_op_id"] = id(thread_op)
            relief_threads[id(thread_op)] = thread_op
            automatic_reliefs.append(feature)

    derived_contours: Dict[str, Tuple[Dict[str, object], Dict[str, List[Dict[str, object]]]]] = {}
    assigned_reliefs: set[int] = set()
    relief_users: Dict[int, List[Operation]] = {}      # Gewinde -> Abspan-Steps, die seinen Freistich tragen
    for abspanen_op in (op for op in operations if op.op_type == OpType.ABSPANEN):
        contour_name = str(abspanen_op.params.get("contour_name") or "").strip()
        contour_op = contour_by_name.get(contour_name)
        if contour_op is None or not contour_op.params.get("segments"):
            continue
        side_internal = is_internal_side(abspanen_op.params.get("side", 0))
        candidates = [feature for feature in automatic_reliefs if bool(feature.get("internal")) == side_internal]
        # F4 (Praxis-Audit 2026-10-02): der Anker einer Innenkontur ist die
        # Kernbohrung (Konturdurchmesser), nicht der Nenndurchmesser. Eine
        # Kontur im Nenn-Ø wird dagegen weiter abgelehnt (in ihr entstuende
        # kein Gewindeprofil); aussen unveraendert der Nenndurchmesser.
        applicable = []
        for feature in candidates:
            thread_op = relief_threads.get(int(feature.get("_thread_op_id", 0) or 0))
            selected = thread_relief_for_contour(contour_op.params, feature, thread_op)
            if selected is not None:
                applicable.append(selected)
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

    # Gewinde-Freistich nicht hergestellt (2026-10-05): das Gewinde setzt
    # seinen DIN-Freistich als Gewindeauslauf voraus (G76-Ueberdeckung, freier
    # Bereich der Startpruefung). Stellt keiner der Abspan-Steps, ueber die
    # der Freistich der Kontur zugeordnet ist, ihn mit seinem tatsaechlichen
    # Werkzeugweg her (z. B. "Ignorieren", "Nur Schlichten" ohne Schlicht-
    # Anteil), wird abgelehnt - die Einstellungen bleiben verbindlich.
    for thread_key, users in relief_users.items():
        thread_op = relief_threads[thread_key]
        relief = thread_op.params.get("_derived_relief") or {}
        z_range = (float(relief.get("entry_z", 0.0)), float(relief.get("exit_z", 0.0)))
        if users and not any(
            operation_machines_relief(
                user.params, derived_contours[str(user.params.get("contour_name") or "").strip()][0],
                settings.get("tools") or {}, z_range)
            for user in users
        ):
            try:
                raise LocalizedValueError(
                    "message.thread.din_relief_ignored", size=str(relief.get("thread_size", "")),
                    contour=str(users[0].params.get("contour_name") or "").strip())
            except LocalizedValueError as exc:
                raise ValueError(
                    f"Operation {visible_step_number(operations, thread_op)} ({thread_op.op_type}): {exc}") from exc

    for feature in automatic_reliefs:
        if id(feature) not in assigned_reliefs:
            # Seitenrichtige Meldung (2026-10-06): innen muss die Kontur die
            # Bohrung auf dem Kern-Ø enthalten, nicht den Gewinde-Nenn-Ø.
            thread_op = relief_threads.get(int(feature.get("_thread_op_id", 0) or 0))
            z_from, z_to = sorted((float(feature["entry_z"]), float(feature["exit_z"])), reverse=True)
            if feature.get("internal"):
                core = thread_core_diameter(feature, thread_op)
                error = LocalizedValueError("message.thread.din_relief_unassigned_internal",
                                            size=str(feature["thread_size"]), core=round(core or 0.0, 3),
                                            diameter=float(feature["diameter"]), z_from=z_from, z_to=z_to)
            else:
                error = LocalizedValueError("message.thread.din_relief_unassigned_external",
                                            size=str(feature["thread_size"]), diameter=float(feature["diameter"]),
                                            z_from=z_from, z_to=z_to)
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
        # Innengewinde erst im Ablauf direkt vor ihrem Step (F4, Praxis-Audit
        # 2026-10-02): massgeblich ist die Bohrung, die die VORHERIGEN Steps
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
        # LES-Audit 2026-09-23 (Programmende-Positionen): die Startposition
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
    header_lines.extend(["G18 G7 G90 G91.1 G40 G80", "G20" if str(unit).strip().lower() in ("inch", "in", "zoll", "imperial") else "G21", "G95", "G54", ""])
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
        header_lines.append(f"(WARN: {sanitize_comment_text(format_warning(warning, lang))})")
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
        """F7 (Praxis-Audit 2026-10-02): ZB ist die Backengrenze. Kein Teil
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
    previous_op = None
    for op in operations:
        if op.op_type == OpType.PROGRAM_HEADER:
            continue
        step_num += 1
        list_number = visible_step_number(operations, op)
        gate.set_context(list_number, op.op_type)
        geometry_mark = gate.mark()
        settings["_active_retract_mode"] = _active_retract_mode_for_op(op)
        if op.op_type == OpType.DRILL and resolve_drill_mode(op.params) != "G84":
            # Gewindebohren (G84) oeffnet keinen zylindrischen Freiraum ueber die
            # Kernbohrung hinaus (Gewindeprofil) - nur Bohrzyklen gehen in den
            # Materialstand (2026-10-05; bisher auch G84 mit dem eingetragenen Ø).
            drill_diameter = float_or_none(op.params.get("diameter"))
            if drill_diameter is not None and drill_diameter > 0.0:
                settings["_last_drill_diameter"] = drill_diameter
            # Die Tiefe steht im Bohrpfad (Panel: build_drill_path) bzw. in
            # params["depth"] (positiv, wie G8x). Ohne Bohrpfad erzeugt
            # generate_drill_gcode keinen Bohrzyklus - dann darf auch keine
            # Bohrung in den Materialstand (Sicherheitsblock 2026-10-04).
            drill_depth = float_or_none(op.path[-1][1]) if op.path else None
            if drill_depth is None and op.path:
                _d_raw = float_or_none(op.params.get("depth"))
                drill_depth = -abs(_d_raw) if _d_raw is not None else None
            # Ohne Bohrer-Ø (Integrationsaudit 2026-10-05) traegt der Step
            # nichts in den Materialstand ein - ein Ø0-Datensatz machte den
            # Innen-Materialstand sonst "bekannt" (Schruppstart, Kernloch).
            if drill_depth is not None and (drill_diameter or 0.0) > 0.0:
                # F5 (Praxis-Audit 2026-10-02): die Bohrung gehoert zum
                # Materialstand (innen). Die Bohrtiefe ist die Position der
                # Spitze (LES-Definition, `build_drill_path`): der volle Ø
                # reicht nur bis zum Spitzenansatz, darunter der Kegel bis zur
                # Spitze (2026-10-05; bisher voller Ø bis zur Spitze - der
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
                    # pruefung des Innen-Abspanens (2026-10-05, ZRI hinter dem Teil).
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
        # F9 (Praxis-Audit 2026-10-02): nach einem Abstich ist das Werkstueck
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
            op_lines = _extract_sub_blocks(gcode_for_operation(op, settings))
            if op_lines and any(not line.startswith("(") for line in op_lines) and op.op_type not in (OpType.CONTOUR, OpType.PROGRAM_HEADER):
                emit_safe_retract_for_op(op_lines, settings, op.op_type, current_pos=estimate_operation_end_pos(op))
                previous_op = op
            _check_jaw_limit(op, op_lines, settings, start_z_before_op, start_x_before_op)
            if op_lines and (op.op_type == OpType.FACE
                             or (op.op_type == OpType.ABSPANEN and not is_internal_side(op.params.get("side", 0)))):
                # Aussenwerkzeug mit Kante hinter der Spitze (2026-10-09): die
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

    if settings.get("_needs_groove_sub") and not any(op.op_type == OpType.GROOVE for op in operations):
        # Manueller Freistich im Abspanen wird mit o220 gestochen.
        all_subs.append(groove_sub_definition())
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
    # Rohteil-Stirn (2026-10-05): die Endfahrt begann schraeg am Innenpunkt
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
        # Sicherheitsnetz (2026-10-17): kein Programm mit einem Bogen, den LinuxCNC als "Zero-radius arc" o. Ae.
        # ablehnen wuerde; die Kontur selbst prueft schon beim Erzeugen (`build_contour_variants`).
        raise LocalizedValueError("message.gcode.invalid_arc", line=invalid_arc[0], reason=invalid_arc[1],
                                  r1=f"{invalid_arc[2]:.4f}", r2=f"{invalid_arc[3]:.4f}")
    return lines, gate


__all__ = ["gcode_for_operation", "generate_program_gcode", "review_unverified_tool_geometry"]
