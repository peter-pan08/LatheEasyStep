from __future__ import annotations

from typing import Callable, Dict, List, Tuple

from .contour_logic import RELIEF_NORMAL, RELIEF_SHORT, normalize_thread_relief_mode, thread_relief_spec
from .model import Operation
from .numeric import finite_float, whole_number, validate_finite_data
from .gcode_utils import LocalizedValueError, float_or_none, gcode_comment, is_internal_side, is_left_hand, resolve_internal_safe_x, validate_internal_x_limit
from .gcode_safety import _motion_state, activate_pending_css


THREAD_ORIENTATION_LABELS: Tuple[str, str] = ("Aussen", "Innen")
THREAD_HAND_LABELS: Tuple[str, str] = ("Rechtsgewinde", "Linksgewinde")
def _check_internal_thread_bore(op: Operation, settings: Dict[str, object] | None, major: float,
                                approach_x: float, end_z: float, g76_start_z: float) -> None:
    """Innengewinde gegen den bekannten Materialstand (2026-10-06, rs274):
    G76 schneidet vom Kern-Ø nach aussen bis zum Nenn-Ø (M12x1,75: Zuege
    Ø10,08 -> Ø12) und faehrt nach jedem Zug im Eilgang auf der Treiblinie
    (Startdurchmesser approach_x, M12x1,75: Ø9,32) zurueck an den Start.
    Ueber den ganzen G76-Z-Bereich muss die Bohrung daher nachweislich bis
    approach_x offen sein (sonst Eilgang durchs Material, z. B. Bohrung Ø8),
    darf aber nicht schon auf dem Nenn-Ø stehen (sonst kein Material fuer
    das Gewinde - jeder Zug in Luft). Unbekannter Materialstand (kein XI,
    kein Innen-Datensatz) lehnt wie bisher nicht ab."""
    from .contour_logic import thread_core_diameter
    from .gcode_roughing import proven_internal_rough_start_x
    settings = settings or {}
    xi = float_or_none(settings.get("xi")) or 0.0
    if not (xi > 0.0 or any(len(key) > 1 and not key[1] for key in (settings.get("_roughed_material") or {}))):
        return
    opened = proven_internal_rough_start_x(settings, (end_z, g76_start_z), max(xi, 0.0))
    z_from, z_to = max(end_z, g76_start_z), min(end_z, g76_start_z)
    core = thread_core_diameter({"diameter": major}, op)
    if opened >= major - 1e-6:
        raise LocalizedValueError("message.thread.internal_no_material", size=f"M{major:g}", diameter=major,
                                  open=round(opened, 3), core=round(core or 0.0, 3), z_from=z_from, z_to=z_to)
    if opened < approach_x - 1e-6:
        raise LocalizedValueError("message.thread.internal_bore_too_small", size=f"M{major:g}",
                                  open=round(opened, 3), needed=round(approach_x, 3), core=round(core or 0.0, 3),
                                  z_from=z_from, z_to=z_to)


def generate_thread_gcode(
    op: Operation,
    settings: Dict[str, object] | None,
    *,
    require_tool: Callable[[Dict[str, object], str], int],
    get_tool_number: Callable[[Dict[str, object]], int],
    append_tool_and_spindle: Callable[[List[str], object | None, object | None, Dict[str, object] | None], None],
    emit_coolant: Callable[[List[str], object], None],
    emit_approach: Callable[[List[str], float, float, Dict[str, object] | None], None],
    sanitize_comment_text: Callable[[object], str],
) -> List[str]:
    settings = settings or {}
    validate_finite_data(op.params, "THREAD")
    validate_finite_data(settings, "Programmkopf")
    require_tool(op.params, "THREAD")
    lang = settings.get("lang")
    safe_z = float(op.params.get("safe_z", 2.0))
    major_diameter = float(op.params.get("major_diameter", 0.0))
    pitch = float(op.params.get("pitch", 1.5))
    if pitch <= 0.0:
        raise ValueError("THREAD pitch muss groesser als 0 sein.")
    if float(f"{pitch:.4f}") <= 0.0:
        raise ValueError("THREAD pitch muss auch nach Ausgaberundung groesser als 0 sein.")
    length = float(op.params.get("length", 0.0))
    start_z = float(op.params.get("thread_start_z", 0.0) or 0.0)
    hand_raw = op.params.get("hand", 0)
    hand_idx = 1 if is_left_hand(hand_raw) else 0
    hand_label = gcode_comment(
        "gcode.comment.thread.hand.left" if hand_idx == 1 else "gcode.comment.thread.hand.right", lang
    )
    z_dir = -1.0 if hand_idx == 0 else 1.0
    end_z = start_z + (z_dir * abs(length))
    # LES-056 (2026-09-29): ein Gewinde, dessen Z-Bereich das Rohteil nicht
    # mindestens eine Steigung lang ueberdeckt, schneidet nur Luft - z. B.
    # Linksgewinde (Richtung +Z) mit "Gewindestart Z" an der Stirnseite.
    # Ein bewusst vor das Werkstueck gelegter Anlauf bleibt zulaessig.
    stock_front = float_or_none((settings or {}).get("za"))
    stock_back = float_or_none((settings or {}).get("zi"))
    if stock_front is not None:
        lo, hi = sorted((start_z, end_z))
        back = stock_back if stock_back is not None and stock_back < stock_front else lo
        if min(hi, stock_front) - max(lo, back) < abs(pitch) - 1e-9:
            raise LocalizedValueError("message.thread.outside_stock", start_z=start_z, end_z=end_z,
                                      stock_front=stock_front)

    def automatic_positive(key, default):
        raw = op.params.get(key)
        value = 0.0 if raw in (None, "") else finite_float(raw, key)
        if value < 0:
            raise ValueError(f"THREAD {key} darf nicht negativ sein.")
        return value or default

    thread_depth = automatic_positive("thread_depth", pitch * 0.6134)
    first_depth = automatic_positive("first_depth", max(thread_depth * 0.1, pitch * 0.05))
    raw_peak_offset = op.params.get("peak_offset")
    peak_offset = abs(finite_float(raw_peak_offset, "peak_offset")) if raw_peak_offset not in (None, "") else 0.0
    # LES-028: ein explizit gesetzter, aber winziger peak_offset (z. B.
    # 0.00001) war bisher weder exakt 0 (der bestehende "or"-Fallback
    # greift nur bei EXAKT 0.0) noch gross genug, um im vierstellig
    # gerundeten I-Wort sichtbar zu bleiben - er verschwand lautlos zu
    # "I0.0000" statt entweder den Fallback zu bekommen oder abzulehnen.
    # Behandelt das konsistent mit dem bestehenden Verhalten fuer einen
    # nicht gesetzten/exakt-0 Wert (derselbe Fallback), statt eine neue,
    # inkonsistente Fehlerablehnung nur fuer diesen einen Fall einzufuehren.
    if float(f"{peak_offset:.4f}") <= 0.0:
        peak_offset = 0.0
    peak_offset = peak_offset or max(first_depth, pitch * 0.05)
    retract_r = finite_float(op.params.get("retract_r", 1.5), "retract_r")
    infeed_q = finite_float(op.params.get("infeed_q", 29.5), "infeed_q")
    raw_spring = op.params.get("spring_passes")
    spring_passes = whole_number(op.params.get("passes", 1) if raw_spring in (None, "") else raw_spring, "spring_passes")
    e_val = finite_float(op.params.get("e", 0.0), "e")
    l_val = whole_number(op.params.get("l", 0), "l")
    lead_in = finite_float(op.params.get("lead_in", 0.0) or 0.0, "lead_in")
    lead_out = finite_float(op.params.get("lead_out", 0.0) or 0.0, "lead_out")
    if major_diameter <= 0 or length <= 0 or 2 * thread_depth >= major_diameter:
        raise ValueError("THREAD Durchmesser, Laenge und Kerndurchmesser muessen positiv sein.")
    if float(f"{2.0 * thread_depth:.4f}") <= 0.0:
        raise ValueError("THREAD Gewindetiefe muss auch nach Ausgaberundung groesser als 0 sein.")
    if first_depth > thread_depth:
        raise ValueError("THREAD first_depth darf thread_depth nicht uebersteigen.")
    if retract_r < 1 or spring_passes < 0 or l_val not in (0, 1, 2, 3):
        raise ValueError("THREAD erfordert R >= 1, H >= 0 und L in 0..3.")
    # Q ist der Zustellwinkel des G76-Kompoundschlittens: 0 Grad bedeutet
    # radiale Zustellung (gueltig, z. B. fuer quadratische Gewinde), Werte
    # nahe/ueber 90 Grad sind physikalisch keine Zustellung mehr entlang der
    # Flanke. Bisher wurde ein negativer oder unplausibel grosser Wert
    # ungeprueft direkt in die Q-Ausgabe uebernommen.
    if not (0.0 <= infeed_q < 90.0) or float(f"{infeed_q:.4f}") >= 90.0:
        raise ValueError("THREAD Zustellwinkel (infeed_q/Q) muss im Bereich 0 bis <90 Grad liegen.")
    if min(e_val, lead_in, lead_out) < 0:
        raise ValueError("THREAD Taperlaengen duerfen nicht negativ sein.")
    if lead_in > 0.0 or lead_out > 0.0:
        if lead_in > 0.0 and lead_out > 0.0 and abs(lead_in - lead_out) > 1e-6:
            raise ValueError(
                "G76 unterstuetzt nur eine gemeinsame Taperlaenge E. "
                "Gewinde-Vorlauf und -Auslauf muessen deshalb gleich sein "
                "oder es darf nur einer der beiden Werte gesetzt werden."
            )
        e_val = lead_in or lead_out
        l_val = 3 if lead_in > 0.0 and lead_out > 0.0 else (1 if lead_in > 0.0 else 2)

    if e_val > length / 2:
        raise ValueError("THREAD Taperlaenge E darf die halbe Gewindelaenge nicht uebersteigen.")

    # Anlaufweg: G76 beginnt jeden Zug um diesen Weg vor "Gewindestart Z"
    # (gegen die Schnittrichtung), damit die Z-Achse nach dem Spindel-Index
    # schon auf Gewindevorschub ist, wenn der Gewindeanfang erreicht wird.
    # Die Steigung bleibt synchron, das Gewinde beginnt nur frueher - der Weg
    # muss im Freien liegen (siehe `_thread_start_is_free`). Ein schraeger
    # Einlauf (G76 E/L am Anfang) beginnt am G76-Startpunkt und laege dann im
    # Freien - beides zusammen ist widerspruechlich.
    approach_length = finite_float(op.params.get("approach_length", 0.0) or 0.0, "approach_length")
    if approach_length < 0.0:
        raise LocalizedValueError("message.thread.approach_negative")
    if approach_length > 0.0 and lead_in > 0.0:
        raise LocalizedValueError("message.thread.approach_with_lead_in")
    g76_start_z = start_z - z_dir * approach_length

    orientation_raw = op.params.get("orientation", 0)
    internal = is_internal_side(orientation_raw)
    orientation_idx = 1 if internal else 0
    orientation_label = gcode_comment(
        "gcode.comment.thread.orientation.internal" if internal else "gcode.comment.thread.orientation.external", lang
    )
    standard_data = op.params.get("standard")
    standard_label = ""
    if isinstance(standard_data, dict):
        std_label_tmp = standard_data.get("label")
        if isinstance(std_label_tmp, str):
            standard_label = std_label_tmp

    minor_diameter = major_diameter - 2.0 * thread_depth
    full_thread_depth = abs(major_diameter - minor_diameter)
    first_cut_depth = max(first_depth * 2.0, 0.0001)

    if internal:
        peak_offset = abs(peak_offset)
        approach_x = minor_diameter - peak_offset
        safe_x = validate_internal_x_limit(
            settings,
            [major_diameter, minor_diameter, approach_x],
            op_label="Innengewinde",
        )
        _check_internal_thread_bore(op, settings, major_diameter, approach_x, end_z, g76_start_z)
    else:
        peak_offset = -abs(peak_offset)
        approach_x = major_diameter - peak_offset

    comments: List[str] = []
    if standard_label and standard_label != "Benutzerdefiniert":
        comments.append(f"({gcode_comment('gcode.comment.thread.standard', lang, label=sanitize_comment_text(standard_label))})")
    comments.append(f"({gcode_comment('gcode.comment.thread.type', lang, orientation=orientation_label)})")
    comments.append(f"({gcode_comment('gcode.comment.thread.hand_label', lang, hand=hand_label)})")
    comments.append(f"({gcode_comment('gcode.comment.thread.start_end', lang, start_z=f'{start_z:.3f}', end_z=f'{end_z:.3f}')})")
    if lead_in > 0.0 or lead_out > 0.0:
        comments.append(
            f"({gcode_comment('gcode.comment.thread.taper', lang, lead_in=f'{lead_in:.3f}', lead_out=f'{lead_out:.3f}', e_val=f'{e_val:.3f}', l_val=l_val)})"
        )
    if approach_length > 0.0:
        comments.append(
            f"({gcode_comment('gcode.comment.thread.approach', lang, length=f'{approach_length:.3f}', z=f'{g76_start_z:.3f}')})"
        )
    relief_mode = normalize_thread_relief_mode(op.params.get("relief_mode", "off"))
    if relief_mode in (RELIEF_NORMAL, RELIEF_SHORT):
        relief_data = op.params.get("_derived_relief")
        if not isinstance(relief_data, dict):
            relief_data = thread_relief_spec(op.params)
        if relief_data:
            relief_size = str(relief_data["thread_size"])
            relief_width = float(relief_data["width"])
            relief_depth = float(relief_data["depth"])
            variant_suffix = (
                " " + gcode_comment("gcode.comment.thread.din_relief_short", lang)
                if relief_data.get("variant") == "short"
                else ""
            )
            comments.append(
                "("
                + gcode_comment(
                    "gcode.comment.thread.din_relief", lang,
                    norm=str(relief_data.get("norm", "DIN 76-1")), size=relief_size, orientation=orientation_label,
                    width=relief_width, depth=relief_depth, variant=variant_suffix,
                )
                + ")"
            )
            if relief_data.get("thread_overlap") is not None:
                overlap_value = float(relief_data["thread_overlap"])
                comments.append(
                    f"({gcode_comment('gcode.comment.thread.end_overlap', lang, end_z=f'{end_z:.3f}', overlap=f'{overlap_value:.3f}')})"
                )

    lines: List[str] = []
    append_tool_and_spindle(
        lines,
        get_tool_number(op.params),
        op.params.get("spindle"),
        settings,
        spindle_mode=op.params.get("spindle_mode"),
        spindle_max_rpm=op.params.get("spindle_max_rpm"),
        cutting_speed=op.params.get("cutting_speed"),
        css_start_diameter=abs(approach_x),
    )
    emit_coolant(lines, op.params.get("coolant_mode", op.params.get("coolant", False)))
    lines.extend(comments)

    if bool(op.params.get("optional_stop_before", False)):
        lines.append("M1")
    lines.append(f"({gcode_comment('gcode.comment.approach_before_thread', lang)})")
    if internal:
        safe_x = resolve_internal_safe_x(settings)
        if safe_x is None:
            raise ValueError("Innengewinde erfordert ein gueltiges XRI im Programmkopf.")
        # Direkt auf (XRI, start_z) anfahren statt zusaetzlich ueber das
        # eigene "Sicherheits-Z"-Feld des Gewinde-Steps zu routen: XRI ist per
        # Definition bei JEDER Z-Position innerhalb der Bohrung sicher, ein
        # zusaetzlicher Zwischenstopp bei einem ggf. abweichenden safe_z
        # erzeugte sonst einen unnoetigen Rueckzug (Z wird zwischenzeitlich
        # groesser/weiter vom Material weg, bevor wieder auf start_z
        # zugefahren wird) - real beobachtet und gemeldet.
        emit_approach(lines, safe_x, g76_start_z, settings)
        if abs(approach_x - safe_x) > 1e-9:
            lines.append(f"G0 X{approach_x:.3f}")
    else:
        emit_approach(lines, approach_x, safe_z, settings)
        if abs(g76_start_z - safe_z) > 1e-9:
            lines.append(f"G0 Z{g76_start_z:.3f}")
    activate_pending_css(lines, settings)
    lines.append(
        (
            "G76 "
            f"P{pitch:.4f} "
            f"Z{end_z:.3f} "
            f"I{peak_offset:.4f} "
            f"J{first_cut_depth:.4f} "
            f"R{retract_r:.4f} "
            f"K{full_thread_depth:.4f} "
            f"Q{infeed_q:.4f} "
            f"H{spring_passes:d} "
            f"E{e_val:.4f} "
            f"L{l_val:d}"
        )
    )
    # LES-022 (dritte Etappe): G76 endet nachweislich (rs274-Verifikation)
    # exakt bei (approach_x, end_z) - der letzte Gewindeschnitt faehrt auf
    # volle Tiefe bis zum Gewindeende und retraktiert NICHT automatisch.
    # Vorher blieb der gemeinsame Bewegungszustand faelschlich auf der
    # Anfahrposition VOR dem Gewindeschneiden stehen (insbesondere Z blieb
    # auf start_z statt end_z) - ein Folgeschritt haette einen noetigen
    # Rueckzug potenziell faelschlich als bereits erledigt angesehen.
    if settings is not None:
        _motion_state(settings).record(approach_x, end_z)
    return lines
