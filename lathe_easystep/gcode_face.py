from __future__ import annotations

from typing import Callable, Dict, List, Tuple

from .gcode_utils import LocalizedValueError, float_or_none, gcode_comment, resolve_enum_index
from .model import Operation
from .face_geometry import face_primitives
from .gcode_roughing import contour_sub_from_primitives
from .gcode_safety import _motion_state, activate_pending_css
from .contour_features import primitive_to_points
from .tool_geometry import edge_into_generated_surface
from .tool_geometry_gate import REASON_CONFLICT, gate_unverified
from .numeric import finite_float, validate_finite_data
from .nc_arc import primitive_arc_problem

FACE_MODE_INDEX = {"rough": 0, "finish": 1, "rough_finish": 2}
FACE_EDGE_TYPE_INDEX = {"none": 0, "chamfer": 1, "radius": 2}


def _reject_face_nose_outside_cutting_side(settings, tool_num: int, end_x: float, end_z: float) -> None:
    """Planen faehrt ohne Radiuskorrektur (G72/G70 auf die Planflaeche), der
    Steuerpunkt liegt auf der Flaeche. Sicherheitsblock 2026-10-04: reicht
    der Schneidenkreis in -Z ueber den Steuerpunkt hinaus, schneidet er die
    fertige Stirn um diesen Ueberstand an (Lage 6 r 0,4: 0,4 mm, bei Schruppen +
    Schlichten auch im Eilgang). Endet das Planen ueber stehendem Material
    (Zapfen unter end_x, kein Rohr bzw. keine Bohrung so gross), darf er auch
    in -X nicht ueberstehen. Ueberstand aus Radius und Mittelpunktlage;
    unbekannte Lage oder Radius 0: wie bisher."""
    from .gcode_roughing import known_material_x
    from .jaw_limit import nose_center_offset, tool_nose
    radius, orientation = tool_nose(settings or {}, tool_num)
    if radius <= 1e-9 or orientation not in range(1, 9):
        return
    d_r, d_z = nose_center_offset(radius, orientation)
    over_z = radius - d_z
    over_x = radius - d_r
    stub = False
    if end_x > 1e-6 and over_x > 1e-9:
        xi = float_or_none((settings or {}).get("xi")) or 0.0
        bore = known_material_x(settings, end_z + 0.05, False, xi)
        stub = bore is None or bore < end_x - 1e-6
    if over_z > 1e-9 or stub:
        gate_unverified(settings, "message.face.nose_outside_cutting_side", tool=tool_num,
                        skipped=("nose_cutting_side",), reason=REASON_CONFLICT, orientation=orientation,
                        radius=radius, over_z=over_z, over_x=over_x if stub else 0.0)


def _reject_face_start_inside_material(settings, tool_num: int, start_x: float, start_z: float,
                                       end_z: float) -> None:
    """Planen mit Start-X innerhalb des Materials (2026-10-05, rs274): G72
    stellt jedes Band im Eilgang axial auf X = start_x zu (Band darunter noch
    ungeschnitten), G70 faehrt im Eilgang von der Startebene auf die
    Planebene und LES danach radial auf XRA - beides ohne Radiuskorrektur.
    Steht im Z-Bereich des Steps Material ueber start_x (Rohteil oder eine
    noch nicht abgedrehte Stufe, obere Schranke `_known_external_surface_max`),
    liegen diese Eilgaenge im Material bzw. im stehenden Ring; ein
    bewegungsbasierter Weg muesste dort ebenso axial eintauchen, mit dem
    Halter ueber dem Ring. Mit bekanntem Schneidenradius und bekannter Lage
    zaehlt zusaetzlich der Ueberstand des Schneidenkreises in -X ueber den
    Steuerpunkt. Ohne Radius/Lage nur der Steuerpunkt."""
    from .gcode_roughing import _known_external_surface_max
    from .jaw_limit import nose_center_offset, tool_nose
    stock = float_or_none((settings or {}).get("xa"))
    if stock is None or stock <= 0.0:
        return
    material = _known_external_surface_max(settings, (end_z, start_z), stock)
    if material is None:
        return
    radius, orientation = tool_nose(settings or {}, tool_num)
    overhang = 0.0
    if radius > 1e-9 and orientation in range(1, 10):
        d_r, _ = nose_center_offset(radius, orientation)
        overhang = max(0.0, 2.0 * (radius - d_r))          # Durchmesser
    if material > start_x - overhang + 1e-6:
        raise LocalizedValueError("message.face.start_inside_material", start_x=start_x, material=material,
                                  z_from=start_z, z_to=end_z, overhang=overhang, tool=tool_num)


def _reject_face_edge_below_face(settings, tool_num: int) -> None:
    """Planen erzeugt eine Planflaeche (Werkstueck auf der -Z-Seite). Reicht
    eine Schneidkante hinter die Spitze (-Z) oder liegt der Plattenkoerper in
    Schnittrichtung (-X), schneidet die Platte unter die Planebene bzw. faehrt
    mit dem Koerper voraus - bei jeder Kantenlaenge (2026-10-09, Gegenfall Q8
    I240/J300: Kante schon in der Zustellung des Planzyklus im Rohteil). Kein
    sicherer Werkzeugweg: Ablehnung (`tool_geometry.edge_into_generated_surface`)."""
    info = ((settings or {}).get("tools") or {}).get(tool_num)
    if info is None:
        return
    found = edge_into_generated_surface(info, True, facing=True)
    if found is None:
        return
    # 19J: eine Warnung mit Bestaetigung - erkannt (I/J bekannt: `conflict`) oder nur aus dem Q-Sektor vermutet
    # (I/J fehlen: nicht pruefbar)
    if found.get("known"):
        gate_unverified(settings, "message.face.tool_cuts_into_body", tool=tool_num, skipped=("face_edge_into_surface",),
                        reason=REASON_CONFLICT, tool_info=info, front=found["front"], back=found["back"])
    else:
        gate_unverified(settings, "message.face.tool_may_cut_into_body", tool=tool_num, q=int(found["q"]),
                        skipped=("face_edge_into_surface",), tool_info=info)


def _face_cycle_audit_lines(start_x: float, start_z: float, profile, allow: float, increment: float,
                            retract: float, rough: bool, finish: bool) -> dict:
    """Bewegungen von G72/G70 als G0/G1 - nur fuer die Freiraumpruefung
    (`gcode_safety.external_step_audit`), nicht ausgegeben. Muster per rs274
    (LinuxCNC 2.10.0~pre2) belegt: je Band Eilgang axial auf Start-X zur
    Bandtiefe, Vorschub nach innen bis zum um D versetzten Profil (ueber dem
    Profil bis zu dessen Ende), Eilgang 45 Grad um R ab, radial auf
    Start-X - 2R, 45 Grad zurueck auf den Bandanfang; danach Profilgang auf D
    und Vorschub am Profilende bis Start-Z. G70: Eilgang auf den Startpunkt, auf
    den Profilanfang, Profil im Vorschub. Konservativ: Bandvorschuebe enden am
    mit Spitzecken versetzten Profil (eher weniger Abtrag), die Rueckwege
    beginnen zusaetzlich am unversetzten Profil (eher mehr Eilgangposen)."""
    from .gcode_roughing import _cycle_envelope
    raw = primitive_to_points(profile) or []
    if len(raw) < 2:
        return {}
    front_to_back = list(reversed(raw)) if raw[0][1] <= raw[-1][1] else list(raw)
    env = _cycle_envelope(front_to_back, allow, True)            # vorn (Profilende) -> hinten (Profilanfang)

    def x_at(path, z, beyond):
        hits = [a[0] + (b[0] - a[0]) * (z - a[1]) / (b[1] - a[1])
                for a, b in zip(path, path[1:]) if abs(b[1] - a[1]) > 1e-12
                and min(a[1], b[1]) - 1e-9 <= z <= max(a[1], b[1]) + 1e-9]
        flat = [max(a[0], b[0]) for a, b in zip(path, path[1:]) if abs(b[1] - a[1]) <= 1e-12 and abs(a[1] - z) <= 1e-9]
        values = hits + flat
        if values:
            return max(values)
        # ueber dem Profil: bis zum Profilende, rs274 dort um 2 x D weiter aussen
        return path[0][0] + beyond if z > max(p[1] for p in path) else None

    out = {}
    if rough:
        lines = []
        z_floor = min(z for _, z in env)
        back = env[-1]

        def x_start(z):
            # Bandanfang auf der Geraden Startpunkt -> versetzter Profilanfang
            if abs(start_z - back[1]) <= 1e-12:
                return start_x
            return start_x + (back[0] - start_x) * (start_z - z) / (start_z - back[1])

        k, z = 0, start_z
        while z > z_floor + 1e-9:
            x_hi, x_lo = x_at(env, z, 2.0 * allow), x_at(front_to_back, z, 0.0)
            if x_hi is None:
                break
            x_lo = x_hi if x_lo is None else min(x_lo, x_hi)
            xs = x_start(z)
            lift_z = z + retract
            lines += [f"G0 X{xs:.4f} Z{z:.4f}", f"G1 X{x_hi:.4f} Z{z:.4f}",
                      f"G0 X{x_hi + 2 * retract:.4f} Z{lift_z:.4f}"]
            if x_lo < x_hi - 1e-9:
                lines += [f"G0 X{x_lo + 2 * retract:.4f} Z{lift_z:.4f}"]
            lines += [f"G0 X{xs - 2 * retract:.4f} Z{lift_z:.4f}", f"G0 X{xs:.4f} Z{z:.4f}"]
            k += 1
            z = start_z - k * increment
        lines += [f"G0 X{back[0]:.4f} Z{back[1]:.4f}"]
        lines += [f"G1 X{x:.4f} Z{zz:.4f}" for x, zz in reversed(env)]
        lines += [f"G1 X{env[0][0] + 2.0 * allow:.4f} Z{env[0][1]:.4f}", f"G1 X{env[0][0] + 2.0 * allow:.4f} Z{start_z:.4f}"]
        out["G72"] = lines
    if finish:
        lines = [f"G0 X{start_x:.4f} Z{start_z:.4f}", f"G0 X{raw[0][0]:.4f} Z{raw[0][1]:.4f}"]
        lines += [f"G1 X{x:.4f} Z{zz:.4f}" for x, zz in raw[1:]]
        out["G70"] = lines
    return out


def generate_face_gcode(
    op: Operation,
    settings: Dict[str, object] | None,
    *,
    require_tool: Callable[[Dict[str, object], str], int],
    append_tool_and_spindle: Callable[[List[str], object | None, object | None, Dict[str, object] | None], None],
    emit_coolant: Callable[[List[str], object], None],
    emit_approach: Callable[[List[str], float, float, Dict[str, object] | None], None],
    clean_path: Callable[[List[Tuple[float, float]]], List[Tuple[float, float]]],
) -> List[str]:
    settings = settings or {}
    p = op.params
    validate_finite_data(p, "Planen")
    lines: List[str] = []

    def req_float(key: str) -> float:
        if key not in p:
            raise ValueError(f"Missing parameter: '{key}'")
        v = p.get(key)
        if v is None or v == "":
            raise ValueError(f"Empty parameter: '{key}'")
        try:
            return finite_float(v, key)
        except Exception:
            raise ValueError(f"Invalid float for '{key}': {v!r}")

    def req_int(key: str) -> int:
        return int(req_float(key))

    def opt_bool(key: str) -> bool:
        return bool(p.get(key, False))

    if "mode" not in p:
        raise ValueError("Missing parameter: 'mode'")
    mode = resolve_enum_index(p.get("mode"), FACE_MODE_INDEX, default=0)
    start_x = req_float("start_x")
    start_z = req_float("start_z")
    end_x = req_float("end_x")
    end_z = req_float("end_z")

    finish_allow_z = req_float("finish_allow_z")
    depth_per_pass = req_float("depth_max")
    retract = req_float("retract")
    feed = req_float("feed")
    spindle = req_float("spindle")
    tool_num = require_tool(p, "FACE")

    if "edge_type" not in p:
        raise ValueError("Missing parameter: 'edge_type'")
    edge_type = resolve_enum_index(p.get("edge_type"), FACE_EDGE_TYPE_INDEX, default=-1)
    edge_size = req_float("edge_size")
    if edge_size < 0.0:
        raise ValueError("edge_size must be >= 0")

    coolant_enabled = opt_bool("coolant")
    pause_enabled = opt_bool("pause_enabled")
    pause_distance = finite_float(p.get("pause_distance", 0.0), "pause_distance")

    if depth_per_pass <= 0.0:
        raise ValueError("depth_max must be > 0")
    if float(f"{depth_per_pass:.3f}") <= 0.0:
        raise ValueError("depth_max muss auch nach Ausgaberundung > 0 sein")
    if retract < 0.0:
        raise ValueError("retract must be >= 0")
    if finish_allow_z < 0.0:
        raise ValueError("finish_allow_z must be >= 0")
    if feed <= 0.0 or float(f"{feed:.3f}") <= 0.0:
        raise ValueError("feed muss auch nach Ausgaberundung > 0 sein")
    if spindle < 0.0:
        raise ValueError("spindle must be >= 0")
    if pause_distance < 0.0:
        raise ValueError("pause_distance must be >= 0")
    # SICHERHEITSFUND 2026-09-13: PLANEN-Schruppen nutzt ausschliesslich den
    # G72-Zyklus (siehe unten) - es gibt keinen bewegungsbasierten Pfad, in
    # den eine Vorschub-Unterbrechung eingefuegt werden koennte. Bisher
    # wurde die Checkbox stillschweigend ignoriert: eine Subroutine-
    # Definition landete zwar im Programm, wurde aber nie aufgerufen (die
    # Pause hatte ueberhaupt keine Wirkung). Jetzt lauter Abbruch statt
    # stiller Wirkungslosigkeit - konsistent mit LES-002 ("kein Schnitt"
    # bricht hart ab statt still durchzulaufen).
    if mode in (0, 2) and pause_enabled and pause_distance > 0.0:
        raise ValueError(
            "PLANEN: Vorschub-Unterbrechung (Spanbruch) wird beim Schruppen "
            "aktuell nicht unterstuetzt - Planen verwendet ausschliesslich den "
            "G72-Zyklus, der keine Zwischenpausen zulaesst. Bitte 'Spanbruch' "
            "fuer diesen Step deaktivieren."
        )

    _reject_face_nose_outside_cutting_side(settings, tool_num, end_x, end_z)
    _reject_face_start_inside_material(settings, tool_num, max(start_x, end_x), start_z, end_z)
    _reject_face_edge_below_face(settings, tool_num)
    append_tool_and_spindle(
        lines, tool_num, spindle, settings,
        spindle_mode=p.get("spindle_mode"), spindle_max_rpm=p.get("spindle_max_rpm"),
        cutting_speed=p.get("cutting_speed"), css_start_diameter=abs(start_x),
    )
    coolant_mode = p.get("coolant_mode", coolant_enabled)
    emit_coolant(lines, coolant_mode)
    lines.append(f"F{feed:.3f}")

    profile = face_primitives(start_x, end_x, end_z, edge_type, edge_size)
    if any(pr["type"] == "arc" and primitive_arc_problem(pr["p1"], pr["p2"], pr["c"], pr["ccw"]) for pr in profile):
        # Kantenradius im Bereich der NC-Aufloesung (2026-10-17, z. B. R0,001): als Bogen "Zero-radius arc". Die
        # Planradius-Kante ist immer die aeussere, konvexe Werkstueckecke - scharf bleibt nur Restmaterial stehen.
        profile = face_primitives(start_x, end_x, end_z, 0, 0.0)
        lines.append("(WARN: " + gcode_comment("gcode.comment.face_edge_radius_sharp", settings.get("lang"),
                                               requested=f"{edge_size:.4f}",
                                               residual=f"{edge_size * (2.0 ** 0.5 - 1.0):.4f}") + ")")

    allocator = settings.get("sub_allocator")
    if allocator:
        sub_num = allocator.allocate()
    else:
        sub_num = 100
    lines.extend(contour_sub_from_primitives(profile, sub_num))

    lines.append(f"({gcode_comment('gcode.comment.approach_before_cycle', settings.get('lang'))})")
    emit_approach(lines, start_x, start_z, settings)
    activate_pending_css(lines, settings)
    expansion = _face_cycle_audit_lines(start_x, start_z, profile, finish_allow_z, depth_per_pass, retract,
                                        mode in (0, 2), mode in (1, 2))
    audit = settings.setdefault("_cycle_audit_expansion", {})
    if mode in (0, 2):
        line = (f"G72 Q{sub_num} X{start_x:.3f} Z{start_z:.3f} D{finish_allow_z:.3f} "
                f"I{depth_per_pass:.3f} R{retract:.3f}")
        lines.append(line)
        if "G72" in expansion:
            audit[line] = expansion["G72"]
    if mode in (1, 2):
        line = f"G70 Q{sub_num} X{start_x:.3f} Z{start_z:.3f}"
        lines.append(line)
        if "G70" in expansion:
            audit[line] = expansion["G70"]

    # LES-022 (dritte Etappe): G70 endet nachweislich (rs274-Verifikation,
    # siehe gcode_roughing.py) immer exakt am letzten Punkt der referenzierten
    # Kontur - hier (end_x, end_z), das Ende von `profile`. Ohne folgendes
    # G70 (reines Schruppen, mode 0) bleibt die Endposition des G72-Zyklus
    # unbekannt (siehe gcode_roughing.py can_use_cycles-Kommentar) - dort
    # explizit ungueltig markieren statt die Anfahrposition stehen zu lassen.
    if settings is not None:
        if mode in (1, 2):
            _motion_state(settings).record(end_x, end_z)
        else:
            _motion_state(settings).clear()

    return lines
