from __future__ import annotations

from typing import Callable, Dict, List

from .gcode_safety import _motion_state
from .gcode_utils import LocalizedValueError, gcode_comment
from .model import Operation
from .numeric import finite_float, whole_number, validate_finite_data
from .tool_geometry_gate import REASON_CONFLICT, gate_unverified


# Mapping: combo index (float from _collect_params) -> G-code mode string
DRILL_MODE_MAP: Dict[int, str] = {
    0: "G81",  # Normal drilling
    1: "G82",  # Drilling with dwell
    2: "G83",  # Peck drilling (full retract)
    3: "G73",  # Chip breaking drilling (partial retract)
    4: "G84",  # Tapping
}


def _require_core_hole(settings: Dict[str, object], tap_end_z: float) -> None:
    """Gewindebohren (G84) braucht ein Kernloch. Eindeutig
    pruefbar ist nur: ist der Materialstand bekannt (XI oder erfasste
    Bohrungen/Innen-Schnitte), muss auf der Achse bis zur Gewindebohrtiefe
    (Ende des Gewindebohrers, wie G84 Z) ueberall eine Oeffnung nachgewiesen
    sein - bei einer Bohrung bis oberhalb ihrer Spitze. Der noetige
    Kernloch-Ø haengt vom Gewinde ab, das der Bohr-Step nicht kennt; ohne
    jeden Nachweis (kein XI, keine Bohrung) keine Aussage."""
    from .gcode_roughing import proven_internal_rough_start_x
    from .gcode_utils import float_or_none
    xi = max(float_or_none(settings.get("xi")) or 0.0, 0.0)
    known = xi > 0.0 or any(len(key) > 1 and not key[1] for key in (settings.get("_roughed_material") or {}))
    za = float_or_none(settings.get("za"))
    if not known or za is None or tap_end_z >= za:
        return
    if proven_internal_rough_start_x(settings, (tap_end_z, za), xi) <= 1e-6:
        raise LocalizedValueError("message.drill.tap_without_core_hole", depth=tap_end_z)


def resolve_drill_mode(params: Dict[str, object]) -> str:
    """G-Code des Bohrzyklus aus dem Step (ID-String oder Combo-Index)."""
    mode_raw_value = params.get("mode", "G81")
    if isinstance(mode_raw_value, str) and mode_raw_value.strip().upper() in DRILL_MODE_MAP.values():
        return mode_raw_value.strip().upper()
    mode_idx = whole_number(mode_raw_value, "DRILL mode")
    if mode_idx not in DRILL_MODE_MAP:
        raise ValueError("DRILL: unbekannter Bohrmodus.")
    return DRILL_MODE_MAP[mode_idx]


def generate_drill_gcode(
    op: Operation,
    settings: Dict[str, object] | None,
    *,
    require: Callable[[Dict[str, object], List[str], str], None],
    require_tool: Callable[[Dict[str, object], str], int],
    get_tool_number: Callable[[Dict[str, object]], int],
    append_tool_and_spindle: Callable[[List[str], object | None, object | None, Dict[str, object] | None], None],
    emit_coolant: Callable[[List[str], object], None],
    emit_approach: Callable[[List[str], float, float, Dict[str, object] | None], None],
) -> List[str]:
    settings = settings or {}
    path = op.path or []
    if not path:
        # Eine vorgesehene Bohrung darf nicht kommentarlos entfallen (Skript-API ohne update_geometry)
        raise LocalizedValueError("message.operation.geometry_missing", operation="DRILL")
    p = op.params
    validate_finite_data(p, "DRILL")
    validate_finite_data(path, "DRILL path")
    require_tool(p, "DRILL")
    lang = settings.get("lang")

    # ID-only-Combo liefert die G-Code-ID direkt (z. B. 'g83'), unabhaengig von Gross-/Kleinschreibung.
    mode = resolve_drill_mode(p)

    if mode != "G84":
        # der Bohrdurchmesser des Steps geht in
        # den Materialstand ein - spaetere Innen-Steps (Gewindestart,
        # Innen-Konturende) gelten danach als frei. Ist der Werkzeugdurchmesser
        # aus der Werkzeugtabelle bekannt und weicht ab, entstuende bei einem
        # zu gross eingetragenen Step-Durchmesser ein Eilgang ins Material.
        from .jaw_limit import tool_nose
        tool_radius, _ = tool_nose(settings, get_tool_number(p))
        step_diameter = float(p.get("diameter") or 0.0)
        if tool_radius > 1e-9 and step_diameter > 0.0 and abs(2.0 * tool_radius - step_diameter) > 0.01:
            # Bestaetigungspflichtige Werkzeugwarnung; der Materialstand rechnet danach mit dem kleineren der
            # beiden Durchmesser (`gcode_program`), damit spaetere Innen-Steps nie zu viel Freiraum annehmen
            gate_unverified(settings, "message.drill.diameter_differs", tool=get_tool_number(p),
                            skipped=("drill_diameter",), reason=REASON_CONFLICT,
                            correction=("diameter", 2.0 * tool_radius),       # Bohr-Ø = Bohrer der Tabelle
                            tool_diameter=2.0 * tool_radius, diameter=step_diameter)
    if mode == "G84":
        _require_core_hole(settings, finite_float(path[-1][1], "DRILL depth_z"))
    if mode == "G82":
        require(p, ["dwell"], "DRILL G82")
    elif mode in ["G83", "G73"]:
        require(p, ["peck_depth"], "DRILL " + mode)

    safe_z = finite_float(p.get("safe_z", 2.0), "DRILL safe_z")
    feed = finite_float(p.get("feed", 0.12), "DRILL feed")
    depth_z = finite_float(path[-1][1], "DRILL depth_z")
    x_start = finite_float(path[0][0], "DRILL x_start")
    retract = finite_float(p.get("retract", safe_z), "DRILL retract")
    if feed <= 0 or float(f"{feed:.3f}") <= 0:
        raise ValueError("DRILL: Vorschub muss in der Ausgabe groesser als null sein.")
    if mode == "G82":
        dwell = finite_float(p["dwell"], "DRILL dwell")
        if dwell < 0:
            raise ValueError("DRILL: Verweilzeit darf nicht negativ sein.")
    if mode in ("G83", "G73"):
        peck_depth = finite_float(p["peck_depth"], "DRILL peck_depth")
        if peck_depth <= 0 or float(f"{peck_depth:.3f}") <= 0:
            raise ValueError("DRILL: Zustelltiefe muss in der Ausgabe groesser als null sein.")

    lines: List[str] = []
    append_tool_and_spindle(
        lines,
        get_tool_number(op.params),
        op.params.get("spindle"),
        settings,
        spindle_mode="fixed",
        spindle_max_rpm=op.params.get("spindle_max_rpm"),
    )
    emit_coolant(lines, op.params.get("coolant_mode", op.params.get("coolant", False)))
    if retract < safe_z:
        lines.append(
            f"(WARN: {gcode_comment('gcode.comment.retract_below_safe_z', lang, retract=f'{retract:.3f}', safe_z=f'{safe_z:.3f}')})"
        )
        retract = safe_z

    lines.append(f"({gcode_comment('gcode.comment.approach_before_cycle', lang)})")
    # Nutzte zuvor eine eigene, dupliziert-und-abweichende Anfahrlogik (generische
    # sichere Position ueber Z/X, danach nochmal separat auf x_start/safe_z -
    # teils redundante Bewegungen). Verwendet jetzt denselben Sicherheits-Helfer
    # wie jede andere Operation (Abspanen, Einstich), damit Anfahrt und die
    # bereits als korrekt bestaetigte Rueckzugssequenz (emit_safe_retract_for_op)
    # strukturell zueinander passen.
    emit_approach(lines, x_start, safe_z, settings)
    lines.append(f"({gcode_comment('gcode.comment.drill_g17_note', lang)})")
    lines.append("G17")
    lines.append(f"F{feed:.3f}")
    if mode == "G81":
        lines.append(f"G81 X{x_start:.3f} Z{depth_z:.3f} R{retract:.3f} F{feed:.3f}")
    elif mode == "G82":
        lines.append(f"G82 X{x_start:.3f} Z{depth_z:.3f} R{retract:.3f} P{dwell:.3f} F{feed:.3f}")
    elif mode == "G83":
        lines.append(f"G83 X{x_start:.3f} Z{depth_z:.3f} R{retract:.3f} Q{peck_depth:.3f} F{feed:.3f}")
    elif mode == "G73":
        lines.append(f"G73 X{x_start:.3f} Z{depth_z:.3f} R{retract:.3f} Q{peck_depth:.3f} F{feed:.3f}")
    elif mode == "G84":
        lines.append(f"G84 X{x_start:.3f} Z{depth_z:.3f} R{retract:.3f} F{feed:.3f}")
    else:
        lines.append(f"G81 X{x_start:.3f} Z{depth_z:.3f} R{retract:.3f} F{feed:.3f}")
    lines.append("G80")
    # LinuxCNC kehrt nach dem Zyklus (G80) auf die Rueckzugsebene R zurueck
    # (Default-Modus G99, real gegen rs274 verifiziert: nach STRAIGHT_FEED
    # zur Bohrtiefe folgt STRAIGHT_TRAVERSE zurueck auf R, nicht auf die vor
    # dem Zyklus aktive Z-Position). Steht R (retract) bereits auf safe_z -
    # der Standardfall, da retract ohne Angabe auf safe_z faellt - ist ein
    # zusaetzlicher G0 auf denselben Wert eine bedeutungslose Nullbewegung.
    # Nur wenn retract > safe_z explizit gesetzt wurde, ist die Freifahrt
    # auf safe_z eine echte Bewegung.
    if retract > safe_z:
        lines.append(f"G0 Z{safe_z:.3f}")
    lines.append("G18")
    # Der Bohrzyklus endet nachweislich (siehe
    # Kommentar oben, per rs274 verifiziert) immer auf X{x_start}
    # Z{safe_z} - X bewegt sich in keinem Bohrmodus, Z kehrt ueber G80
    # zuverlaessig auf die Ruecklaufebene zurueck. Reale Endposition ist
    # damit bekannt und kann direkt vermerkt werden.
    _motion_state(settings).record(x_start, safe_z)
    return lines
