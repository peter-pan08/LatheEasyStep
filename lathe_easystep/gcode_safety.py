from __future__ import annotations

import math
import re
from typing import Dict, List, Optional, Tuple

from .gcode_utils import LocalizedValueError, float_or_none, gcode_comment, get_tool_number, resolve_internal_safe_x, resolve_retract_plane, sanitize_comment_text
from .model import OpType, Operation
from .motion_state import MotionState, SpindleState
from .numeric import finite_float, whole_number
from .tool_geometry import _field
from .tool_geometry_gate import gate_unverified


def _motion_state(settings: Dict[str, object] | None) -> MotionState:
    """Get-or-create den zentralen Bewegungszustand (LES-022) auf `settings`.

    Viele Aufrufer (insbesondere Tests) reichen rohe, handgebaute Dicts ohne
    vorherige Initialisierung durch `generate_program_gcode()` durch - daher
    legt diese Funktion `_motion` bei Bedarf lazy an, statt eine vorherige
    Initialisierung vorauszusetzen.
    """
    if settings is None:
        return MotionState()
    state = settings.get("_motion")
    if not isinstance(state, MotionState):
        state = MotionState()
        settings["_motion"] = state
    return state


def _spindle_state(settings: Dict[str, object] | None) -> SpindleState:
    """Get-or-create den CSS-Modalzustand (LES-022) auf `settings`."""
    if settings is None:
        return SpindleState()
    state = settings.get("_spindle")
    if not isinstance(state, SpindleState):
        state = SpindleState()
        settings["_spindle"] = state
    return state


def _safe_axis_value(
    settings: Dict[str, object] | None,
    *,
    axis: str,
    internal: bool,
) -> Optional[float]:
    if not settings:
        return None
    # Aufloesung zentral in gcode_utils.resolve_retract_plane (2026-10-05).
    # X: "innen" heisst radial zur Bohrungswand hin (xi = vorhandener Innen-
    # durchmesser), das kehrt sich zwischen aussen/innen tatsaechlich um.
    # Z: die Werkzeugfreifahrt erfolgt bei Innen- UND Aussenbearbeitung immer
    # zur vorderen, zugaenglichen Seite (za = "Vorderes Anfangsmass"), niemals
    # zum hinteren Ende (zi = "Hinteres Endmass"), das beim Innenbohren naeher
    # am Futter liegt und keine sichere Rueckzugsrichtung ist. zi + zri wuerde
    # hier eine Rueckzugsebene mitten im bzw. jenseits des Rohteils erzeugen
    # (siehe get_approach_warnings: "Rueckzugsebene schneidet den Futterbereich").
    return resolve_retract_plane(settings, f"{axis}{'ri' if internal else 'ra'}")


def get_safe_position(settings: Dict[str, object] | None) -> Optional[Tuple[float, float]]:
    if not settings:
        return None
    internal = str(settings.get("_active_retract_mode", "") or "").strip().lower() == "internal"
    x_safe = _safe_axis_value(settings, axis="x", internal=internal)
    z_safe = _safe_axis_value(settings, axis="z", internal=internal)
    if x_safe is None or z_safe is None:
        if internal:
            x_safe = _safe_axis_value(settings, axis="x", internal=False)
            z_safe = _safe_axis_value(settings, axis="z", internal=False)
        if x_safe is None or z_safe is None:
            return None
    return (x_safe, z_safe)


def get_safe_position_for_mode(
    settings: Dict[str, object] | None,
    *,
    internal: bool,
) -> Optional[Tuple[float, float]]:
    if not settings:
        return None
    saved = settings.get("_active_retract_mode")
    try:
        settings["_active_retract_mode"] = "internal" if internal else "external"
        return get_safe_position(settings)
    finally:
        if saved is None:
            settings.pop("_active_retract_mode", None)
        else:
            settings["_active_retract_mode"] = saved


def validate_external_retract_clearance(settings: Dict[str, object] | None) -> None:
    """Die AUSSEN-Rueckzugsebene (XRA/ZRA) darf nie innerhalb der Rohteil-
    Huellkurve liegen - anders als bei Innenbearbeitung (XRI/ZRI, das per
    Definition oft innerhalb der Huellkurve liegt, z. B. in einer bereits
    vorhandenen Bohrung) gibt es dafuer keinen legitimen Fall (Nutzer-
    entscheidung 2026-09-10). Diese Position wird u. a. fuer die
    Werkzeugwechsel-Positionierung genutzt (`append_tool_and_spindle()`),
    noch bevor irgendeine Operation beginnt - eine Rueckzugsebene im
    Rohteil wuerde diesen allerersten Eilgang direkt durchs Vollmaterial
    fahren lassen."""
    if not settings:
        return
    safe = get_safe_position_for_mode(settings, internal=False)
    if safe is None:
        return
    x, z = safe
    xa = float_or_none(settings.get("xa"))
    xi = float_or_none(settings.get("xi"))
    za = float_or_none(settings.get("za"))
    zi = float_or_none(settings.get("zi"))
    if xa is None or za is None or zi is None:
        return
    x_min = min(xi if xi is not None else 0.0, xa)
    x_max = max(xi if xi is not None else 0.0, xa)
    z_min = min(zi, za)
    z_max = max(zi, za)
    if x_min - 1e-6 <= x <= x_max + 1e-6 and z_min - 1e-6 <= z <= z_max + 1e-6:
        raise ValueError(
            f"Aussen-Rueckzugsebene X{x:.3f} Z{z:.3f} (XRA/ZRA) liegt innerhalb "
            "der Rohteil-Huellkurve. Ausser bei Innenbearbeitung darf eine "
            "Rueckzugsebene niemals im Rohteil liegen."
        )


def emit_safe_retract(lines: List[str], settings: Dict[str, object] | None) -> None:
    emit_safe_retract_for_op(lines, settings, None)


def emit_safe_retract_for_op(
    lines: List[str],
    settings: Dict[str, object] | None,
    op_type: Optional[str],
    current_pos: Optional[Tuple[float, float]] = None,
) -> None:
    suspend_css(lines, settings)
    safe = get_safe_position(settings)
    if not safe:
        return
    x_safe, z_safe = safe

    def _inside_stock_envelope(pos: Optional[Tuple[float, float]]) -> bool:
        if pos is None or settings is None:
            return False
        xa = float_or_none(settings.get("xa"))
        za = float_or_none(settings.get("za"))
        zi = float_or_none(settings.get("zi"))
        if xa is None or za is None or zi is None:
            return False
        xi = float_or_none(settings.get("xi"))
        if xi is None:
            xi = 0.0
        x, z = pos
        x_min = min(xi, xa)
        x_max = max(xi, xa)
        z_min = min(zi, za)
        z_max = max(zi, za)
        eps = 1e-6
        # X ist Durchmesser (G7): negatives X liegt jenseits der Drehachse im
        # selben Rohteil (Planen ueber die Mitte, 2026-10-05).
        return (x_min - eps) <= abs(x) <= (x_max + eps) and (z_min - eps) <= z <= (z_max + eps)

    def _inside_chuck_nogo(pos: Optional[Tuple[float, float]]) -> bool:
        if pos is None or settings is None:
            return False
        x_min = float_or_none(settings.get("chuck_no_go_x_min"))
        x_max = float_or_none(settings.get("chuck_no_go_x_max"))
        z_lim = float_or_none(settings.get("chuck_no_go_z_limit"))
        if x_min is None or x_max is None or z_lim is None:
            return False
        x, z = pos
        lo = min(x_min, x_max)
        hi = max(x_min, x_max)
        eps = 1e-6
        if x < lo - eps or x > hi + eps:
            return False
        za = float_or_none(settings.get("za"))
        if za is None:
            return z <= z_lim + eps
        if z_lim <= za:
            return z <= z_lim + eps
        return z >= z_lim - eps

    inside_stock = _inside_stock_envelope(current_pos)
    inside_chuck_nogo = _inside_chuck_nogo(current_pos)
    internal = str((settings or {}).get("_active_retract_mode", "") or "").strip().lower() == "internal"

    def _validate_second_leg(corner: Tuple[float, float]) -> None:
        # Erstes Teilstueck (Weg AUS der aktuellen, ggf. gefaehrlichen
        # Position hinaus) wird bewusst NICHT geprueft: es darf legitim in
        # der Rohteil-Huellkurve bzw. Futter-Sperrzone STARTEN (genau dafuer
        # existiert diese Fluchtbewegung). Das zweite Teilstueck haelt die
        # zuerst freigefahrene Achse konstant auf ihrem sicheren Wert - hier
        # deckt die Pruefung eine fehlkonfigurierte "sichere" Position auf
        # (z. B. XRA/ZRA, die tatsaechlich noch im Rohteil oder in der
        # Futterzone liegt). Die Rohteil-Pruefung gilt nur fuer echte
        # Aussen-Sicherheitspositionen, da die Huellkurve keine Bohrung
        # abbilden kann.
        if current_pos is None:
            return
        validate_chuck_segment(settings, corner, (x_safe, z_safe))
        if not internal:
            validate_stock_segment(settings, corner, (x_safe, z_safe))

    if op_type in (OpType.GROOVE, OpType.KEYWAY):
        if current_pos is not None:
            _validate_second_leg((x_safe, current_pos[1]))
        lines.append(f"G0 X{x_safe:.3f}")
        lines.append(f"G0 Z{z_safe:.3f}")
    elif op_type in (OpType.DRILL, OpType.THREAD):
        if current_pos is not None:
            _validate_second_leg((current_pos[0], z_safe))
        lines.append(f"G0 Z{z_safe:.3f}")
        lines.append(f"G0 X{x_safe:.3f}")
    elif inside_stock or inside_chuck_nogo:
        if current_pos is not None:
            _validate_second_leg((x_safe, current_pos[1]))
        lines.append(f"G0 X{x_safe:.3f}")
        lines.append(f"G0 Z{z_safe:.3f}")
    else:
        if current_pos is not None:
            validate_chuck_segment(settings, current_pos, (x_safe, z_safe))
            if not internal:
                validate_stock_segment(settings, current_pos, (x_safe, z_safe))
        lines.append(f"G0 X{x_safe:.3f} Z{z_safe:.3f}")
    if settings is not None:
        _motion_state(settings).record(x_safe, z_safe)


def estimate_operation_end_pos(op: Operation) -> Optional[Tuple[float, float]]:
    path = op.path or []
    if path:
        last = path[-1]
        if isinstance(last, (tuple, list)) and len(last) >= 2:
            try:
                return (float(last[0]), float(last[1]))
            except Exception:
                pass
    p = op.params or {}
    if op.op_type in (OpType.GROOVE, OpType.KEYWAY):
        a_end = float_or_none(p.get("A_end"))
        mode = int(float_or_none(p.get("mode")) or 0)
        c_val = float_or_none(p.get("C"))
        if a_end is not None and c_val is not None:
            return (a_end, c_val) if mode == 0 else (c_val, a_end)
    if op.op_type == OpType.FACE:
        x = float_or_none(p.get("end_x"))
        z = float_or_none(p.get("end_z"))
        if x is not None and z is not None:
            return (x, z)
    return None


def validate_chuck_segment(settings, start, end):
    """Closed X interval intersected with the chuck-side Z half-plane."""
    if not settings:
        return
    keys = ("chuck_no_go_x_min", "chuck_no_go_x_max", "chuck_no_go_z_limit")
    values = [float_or_none(settings.get(key)) for key in keys]
    if all(value is None for value in values):
        return
    if any(value is None for value in values):
        raise ValueError("Futter-Sperrzone ist unvollstaendig definiert.")
    lo, hi = sorted(values[:2])
    if hi <= 0.0:
        # "Kein Futter" laesst die Felder auf 0/0/0 (UI-Vorgabe). Eine Zone
        # ohne positiven Durchmesser ist keine Sperrzone - bisher sperrte sie
        # die Drehachse X0 und meldete jeden Abstich bis Mitte (Fund 2026-09-28).
        return
    z_limit = values[2]
    za = float_or_none(settings.get("za"))
    direction = 1.0 if za is None or z_limit <= za else -1.0
    # Parametric segment clipping, including boundary contact.
    t_min, t_max = 0.0, 1.0
    x, z = start
    dx, dz = end[0] - x, end[1] - z
    for origin, delta, lower, upper in (
        (x, dx, lo - 1e-6, hi + 1e-6),
        (direction * z, direction * dz, float("-inf"), direction * z_limit + 1e-6),
    ):
        if abs(delta) < 1e-12:
            if origin < lower or origin > upper:
                return
        else:
            a, b = sorted(((lower - origin) / delta, (upper - origin) / delta))
            t_min, t_max = max(t_min, a), min(t_max, b)
            if t_min > t_max:
                return
    raise ValueError(f"Futter-Sperrzone: Fahrweg {start} -> {end} ist gesperrt.")


def validate_stock_segment(settings, start, end):
    """Closed X/Z rectangle formed by the raw stock envelope (XA/XI, ZA/ZI).

    Nur fuer reine Diagonal-Eilgaenge gedacht, die beide Endpunkte bewusst
    ausserhalb der Rohteil-Huellkurve anfahren (z. B. sicherer Rueckzug,
    Werkzeugwechselposition). Die achsweise Anfahrt/Rueckzugsfolge in
    emit_approach haelt bereits je einen Achswert ausserhalb der Huellkurve
    und wird hier bewusst nicht geprueft, da deren Zielpunkt haeufig
    beabsichtigt innerhalb der Huellkurve liegt (z. B. Schlichten auf einem
    bereits abgetragenen Durchmesser).
    """
    if not settings:
        return
    xa = float_or_none(settings.get("xa"))
    za = float_or_none(settings.get("za"))
    zi = float_or_none(settings.get("zi"))
    if xa is None or za is None or zi is None:
        return
    xi = float_or_none(settings.get("xi"))
    if xi is None:
        xi = 0.0
    x_lo, x_hi = sorted((xi, xa))
    z_lo, z_hi = sorted((zi, za))
    # X ist Durchmesser (G7): das Rohteil liegt auch jenseits der Drehachse
    # (negatives X, z. B. Planen ueber die Mitte) - gespiegelte Huellkurve
    # (2026-10-05; bisher galt negatives X als ausserhalb).
    for box_lo, box_hi in ((x_lo, x_hi), (-x_hi, -x_lo)):
        if _segment_hits_box(start, end, (box_lo, box_hi), (z_lo, z_hi)):
            raise ValueError(f"Rohteil: Eilgang {start} -> {end} durchquert die Rohteil-Huellkurve.")


def _segment_hits_box(start, end, x_range, z_range) -> bool:
    """Parametrisches Clipping einer Strecke gegen ein X/Z-Rechteck,
    Randberuehrung eingeschlossen."""
    t_min, t_max = 0.0, 1.0
    x, z = start
    dx, dz = end[0] - x, end[1] - z
    for origin, delta, lower, upper in (
        (x, dx, x_range[0] - 1e-6, x_range[1] + 1e-6),
        (z, dz, z_range[0] - 1e-6, z_range[1] + 1e-6),
    ):
        if abs(delta) < 1e-12:
            if origin < lower or origin > upper:
                return False
        else:
            a, b = sorted(((lower - origin) / delta, (upper - origin) / delta))
            t_min, t_max = max(t_min, a), min(t_max, b)
            if t_min > t_max:
                return False
    return True


_Q_HALF_SECTOR_DEG = {1: 45.0, 2: 45.0, 3: 45.0, 4: 45.0, 5: 90.0, 6: 90.0, 7: 90.0, 8: 90.0}


def tool_rear_reach(tool_info: object) -> Optional[Dict[str, float]]:
    """Reicht die Schneidplatte hinter die Spitze (zur -Z-Seite, 2026-10-08)?

    Mit I/J: die Kante mit dem groessten -Z-Anteil k = -cos(Winkel) > 0
    (z. B. neutrale Innenplatte I240/J300: k = 0,5 - die Plattenecke liegt
    Kantenlaenge x 0,5 hinter der Spitze). Ohne I/J konservativ aus der
    Schneidenlage Q: erlaubt ihr Sektor eine Kante zur -Z-Seite (Q1, Q4,
    Q5, Q6, Q8 bzw. Q unbekannt), gilt k = 1. Die Kantenlaenge selbst kennt
    die Werkzeugtabelle nicht. None: kein Anteil hinter der Spitze."""
    from .tool_geometry import ORIENTATION_CENTER_DEG, insert_wedge

    wedge = insert_wedge(tool_info)
    if wedge is not None:
        angle = max(wedge, key=lambda a: -math.cos(math.radians(a)))
        k = -math.cos(math.radians(angle))
        return {"k": k, "known": 1.0, "angle": angle % 360.0} if k > 1e-6 else None
    q_raw = tool_info.get("q") if isinstance(tool_info, dict) else getattr(tool_info, "q", None)
    q = int(float_or_none(q_raw) or 0)
    center = ORIENTATION_CENTER_DEG.get(q)
    if center is None:
        return {"k": 1.0, "known": 0.0, "q": float(q)}
    half = _Q_HALF_SECTOR_DEG[q]
    lo, hi = center - half, center + half
    k = 1.0 if any(lo < 180.0 + 360.0 * n < hi for n in (-1, 0, 1)) else max(
        -math.cos(math.radians(lo)), -math.cos(math.radians(hi)))
    return {"k": k, "known": 0.0, "q": float(q)} if k > 1e-6 else None


def external_rear_reach(tool_info: object) -> Optional[Dict[str, float]]:
    """`tool_rear_reach` fuer Aussenwerkzeuge (2026-10-09): ohne gueltiges I/J
    UND ohne eingetragene Schneidenlage Q (1-8) gibt es keine Grundlage fuer
    eine Aussage - das Werkzeug bleibt wie bisher unveraendert (Innen gilt
    dagegen konservativ k = 1, siehe `tool_rear_reach`). Reine Tabellen-
    Platzhalter ohne Q sollen keine Zyklen oder Wege aendern."""
    from .tool_geometry import ORIENTATION_CENTER_DEG

    reach = tool_rear_reach(tool_info)
    if reach is not None and not reach.get("known") and int(reach.get("q", 0)) not in ORIENTATION_CENTER_DEG:
        return None
    return reach


_REAR_SECTOR_STEP_DEG = 1.0


def _rear_edge_directions(tool_info: object, reach: Dict[str, float]) -> List[Tuple[float, float]]:
    """Kantenrichtungen (dr, dz) hinter der Spitze (dz < 0): mit I/J die
    tatsaechlichen Kanten, sonst alle Richtungen des Q-Sektors (ohne gueltiges Q
    die ganze rueckwaertige Halbebene) - die Lage der Kante ist dann unbekannt."""
    from .tool_geometry import ORIENTATION_CENTER_DEG, insert_wedge

    wedge = insert_wedge(tool_info)
    if wedge is not None:
        angles = list(wedge)
    else:
        center = ORIENTATION_CENTER_DEG.get(int(reach.get("q", 0)))
        lo, hi = (90.0, 270.0) if center is None else (center - _Q_HALF_SECTOR_DEG[int(reach["q"])],
                                                       center + _Q_HALF_SECTOR_DEG[int(reach["q"])])
        count = int((hi - lo) / _REAR_SECTOR_STEP_DEG)
        angles = [lo + i * _REAR_SECTOR_STEP_DEG for i in range(count + 1)]
    return [(math.sin(math.radians(a)), math.cos(math.radians(a))) for a in angles
            if math.cos(math.radians(a)) < -1e-6]


def _ray_box_interval(r0: float, z0: float, dr: float, dz: float,
                      box: Tuple[float, float, float, float]) -> Optional[Tuple[float, float]]:
    """(Eintritt, Austritt) des Strahls in den Quader (r_lo, r_hi, z_lo, z_hi)
    oder None, wenn er ihn nie trifft."""
    r_lo, r_hi, z_lo, z_hi = box
    t_in, t_out = 0.0, math.inf
    for pos, step, lo, hi in ((r0, dr, r_lo, r_hi), (z0, dz, z_lo, z_hi)):
        if abs(step) < 1e-12:
            if pos < lo or pos > hi:
                return None
            continue
        a, b = (lo - pos) / step, (hi - pos) / step
        t_in, t_out = max(t_in, min(a, b)), min(t_out, max(a, b))
    return (t_in, t_out) if t_in <= t_out and t_out > 0.0 else None


def _ray_distance_to_box(r0: float, z0: float, dr: float, dz: float,
                         box: Tuple[float, float, float, float]) -> float:
    hit = _ray_box_interval(r0, z0, dr, dz, box)
    return math.inf if hit is None else hit[0]


def _stock_box(settings: Dict[str, object] | None) -> Optional[Tuple[float, float, float, float]]:
    xa = float_or_none((settings or {}).get("xa"))
    za = float_or_none((settings or {}).get("za"))
    zi = float_or_none((settings or {}).get("zi"))
    if xa is None or za is None or zi is None:
        return None
    xi = max(float_or_none((settings or {}).get("xi")) or 0.0, 0.0)
    return (xi / 2.0, xa / 2.0, min(zi, za), max(zi, za))


def external_rear_free_length(settings: Dict[str, object] | None, tool_info: object,
                              poses: List[Tuple[float, float]],
                              directions: Optional[List[Tuple[float, float]]] = None) -> float:
    """Kantenlaenge, bis zu der eine Schneidkante hinter der Spitze von allen
    `poses` (X als Durchmesser, Z) aus das Rohteil (Huellkurve XI/XA, ZI/ZA -
    obere Schranke des Materialstands) nachweislich nicht trifft. math.inf:
    nie (kein Anteil hinter der Spitze oder die Kanten zeigen vom Rohteil
    weg). Posen im Rohteil selbst (Schnittbeginn) zaehlen nicht - dort
    schneidet die Kante, statt zu kollidieren. Der Materialstand eines
    Steps (bereits abgetragenes Material) kommt in `external_step_audit`
    hinzu und verschiebt die Grenze nur nach oben."""
    reach = external_rear_reach(tool_info)
    box = _stock_box(settings)
    if reach is None or box is None:
        return math.inf
    if directions is None:
        directions = _rear_edge_directions(tool_info, reach)
    best = math.inf
    for x, z in poses:
        r = abs(x) / 2.0
        if box[0] < r < box[1] and box[2] < z < box[3]:
            continue
        for dr, dz in directions:
            best = min(best, _ray_distance_to_box(r, z, dr, dz, box))
    return best


class _RemainingStock:
    """Restmaterial der Aussenbearbeitung (obere Schranke, 2026-10-09): Rohteil
    abzueglich der Vorschubwege der bisherigen Aussen-Steps. Ein Schnitt der
    Spitze bei (r, z) raeumt - wie im Pruefmodell der Verfahrwege - alles weiter
    aussen und weiter vorn (z' >= z) ab. Z-Raster, Praefix-Minimum ueber einen
    Fenwick-Baum. Nicht erfasste Bearbeitungen (Zyklen, Nuten, Bogenwege) bleiben
    als Material stehen: das kann nur zu mehr, nie zu weniger Warnungen fuehren."""

    _GRID = 0.1

    def __init__(self, box: Tuple[float, float, float, float]) -> None:
        self.box = box
        self.n = int(math.ceil((box[3] - box[2]) / self._GRID)) + 2
        self._tree = [box[1]] * (self.n + 1)

    def _index(self, z: float) -> int:
        return max(0, min(self.n - 1, int(round((z - self.box[2]) / self._GRID))))

    def remove(self, r: float, z: float) -> None:
        i = self._index(z) + 1
        while i <= self.n:
            if r < self._tree[i]:
                self._tree[i] = r
            i += i & -i

    def surface(self, z: float) -> float:
        i, outer = self._index(z) + 1, self.box[1]
        while i > 0:
            outer = min(outer, self._tree[i])
            i -= i & -i
        return outer

    def material_at(self, r: float, z: float, margin: float = 0.02) -> bool:
        r_lo, r_hi, z_lo, z_hi = self.box
        if z > z_hi - margin or z < z_lo + margin or r < r_lo + margin or r > r_hi - margin:
            return False
        return r < self.surface(z) - margin

    def first_hit(self, r0: float, z0: float, dr: float, dz: float, t_start: float, t_end: float,
                  step: float = 0.2) -> float:
        t = t_start
        while t <= t_end + 1e-9:
            if self.material_at(r0 + dr * t, z0 + dz * t):
                return t
            t += step
        return math.inf


_AUDIT_SAMPLE_MM = 1.0
_AUDIT_MAX_SAMPLES = 120
_AUDIT_EMBEDDED_MM = 1.0
_AUDIT_MAX_EDGE_MM = 100.0            # laengere Kanten betrachtet das Modell nicht


def _step_segments(lines: List[str], start: Optional[Tuple[float, float]]):
    """(Art, Start, Ende) der Bewegungen des Steps (absolut, X als Durchmesser):
    "rapid" (G0) und "feed" (G1; Bogenwege nur zur Positionsfuehrung). Zyklen,
    Unterprogramme und inkrementelle Bewegung werden nicht ausgewertet, die
    Lage danach gilt als unbekannt."""
    x, z = start if start is not None else (None, None)
    motion, incremental = None, False
    for raw in lines:
        text = raw.split("(")[0].strip()
        if not text:
            continue
        if re.search(r"\bG91\b", text):
            incremental = True
        if re.search(r"\bG90\b", text):
            incremental = False
        if re.search(r"\b(G7[0-9]|G8[0-9]|M98|o<)", text) and not re.search(r"\bG0?[01]\b", text):
            x, z, motion = None, None, None
            continue
        gmatch = re.search(r"\bG0?([0-3])\b", text)
        if gmatch:
            motion = int(gmatch.group(1))
        nx = re.search(r"\bX(-?\d+(?:\.\d*)?)", text)
        nz = re.search(r"\bZ(-?\d+(?:\.\d*)?)", text)
        if motion is None or not (nx or nz) or incremental:
            continue
        end = (float(nx.group(1)) if nx else x, float(nz.group(1)) if nz else z)
        if x is not None and z is not None and None not in end and motion in (0, 1):
            yield ("rapid" if motion == 0 else "feed"), (x, z), end
        x, z = end
        if None in (x, z):
            x, z = None, None


def external_step_audit(op_lines: List[str], settings: Dict[str, object] | None, tool_num: int,
                        start: Optional[Tuple[float, float]] = None,
                        face_end: Optional[Tuple[float, float]] = None) -> Optional[str]:
    """Aussen-Step mit Schneidkante hinter der Spitze (2026-10-09): fuehrt den
    Restmaterialstand mit (`_RemainingStock`, Vorschubwege jedes Aussen-Steps)
    und wertet die ausgegebenen Eilgaenge des Werkzeugs gegen ihn aus. Liefert
    die Warnzeile mit der Kantenlaenge, bis zu der sie nachweislich frei sind
    (engste Stelle genannt), oder None - ohne Treffer im Modell (steigende
    Kante, Spitze ausserhalb, Material schon abgetragen), ohne Kante hinter
    der Spitze oder fuer Einstechwerkzeuge (Breite bekannt, eigener Pruefweg).
    Eilgaenge, die mit der Kante bereits im Material beginnen (Ende des
    Schnitts), beurteilt das Modell nicht: Abziehen aus dem Eingriff."""
    box = _stock_box(settings)
    if not settings or box is None:
        return None
    stock = settings.get("_rear_stock")
    if not isinstance(stock, _RemainingStock):
        stock = settings["_rear_stock"] = _RemainingStock(box)
    info = (settings.get("tools") or {}).get(tool_num) if tool_num > 0 else None
    reach = external_rear_reach(info) if info is not None else None
    checked = reach is not None and (_field(info, "insert_width_mm") or 0.0) <= 0.0
    directions = _rear_edge_directions(info, reach) if checked else []
    for index, line in enumerate(op_lines):                 # Eilgaenge des Vorwerkzeugs ausnehmen
        if re.match(r"\s*G43\b", line):
            op_lines, start = op_lines[index + 1:], None
            break
    # Zyklusbewegungen (2026-10-09): G72/G70 des Planens fuehrt der Generator
    # als G0/G1 mit (`_cycle_audit_expansion`, Muster per rs274 belegt) - sie
    # gehoeren zu den Eilgaengen dieses Steps. Bleibt ein Zyklus ohne diese
    # Bewegungen, kann die Kante dort nicht beurteilt werden: dann keine
    # Freiheitsaussage, sondern Abbruch.
    expansion = settings.get("_cycle_audit_expansion") or {}
    audited: List[str] = []
    for line in op_lines:
        text = line.split("(")[0].strip()
        if text in expansion:
            audited.extend(expansion[text])
            continue
        if checked and re.match(r"G7[0-6](\.\d)?\b|G8[0-9](\.\d)?\b", text):
            if reach.get("known"):
                # Kante aus gueltigen I/J bekannt, aber der Zyklus nicht pruefbar: Grenze des
                # Pruefmodells, keine unbekannte Werkzeuggeometrie - bleibt Ablehnung (Klasse C).
                raise LocalizedValueError("message.program.rear_edge_cycle_unchecked", tool=tool_num,
                                          cycle=text.split()[0])
            # Klasse B: die Kante hinter der Spitze ist nur aus Q vermutet (keine gueltigen I/J).
            # Ohne Freigabe Ablehnung wie bisher; mit Freigabe bleiben die Zyklus-Eilgaenge
            # ungeprueft, alle uebrigen Eilgaenge des Steps werden weiter ausgewertet.
            gate_unverified(settings, "message.program.rear_edge_cycle_unchecked", tool=tool_num,
                            skipped=("rear_edge_cycle_clearance",), tool_info=info, cycle=text.split()[0])
        audited.append(line)
    op_lines = audited
    if start is None:                                       # nach dem Wechsel: Wechselpunkt, sofern von LES angefahren
        xt, zt = float_or_none(settings.get("xt")), _toolchange_work_z(settings)
        start = (xt, zt) if xt is not None and zt is not None else None
    best, where, seen = math.inf, None, set()
    for kind, p0, p1 in _step_segments(op_lines, start):
        length = math.hypot((p1[0] - p0[0]) / 2.0, p1[1] - p0[1])
        count = max(1, min(_AUDIT_MAX_SAMPLES, int(math.ceil(length / _AUDIT_SAMPLE_MM))))
        poses = [(p0[0] + (p1[0] - p0[0]) * i / count, p0[1] + (p1[1] - p0[1]) * i / count) for i in range(count + 1)]
        if kind == "feed":
            for x, z in poses:
                stock.remove(abs(x) / 2.0, z)
            continue
        key = (round(p0[0], 3), round(p0[1], 3), round(p1[0], 3), round(p1[1], 3), stock.surface(p1[1]) // 0.05)
        if not checked or key in seen:
            continue
        seen.add(key)
        # Beginnt die Kante schon im Material (Ende des Schnitts), ist es ein
        # Abziehen aus dem Eingriff, kein Anfahren: vom Modell nicht beurteilt.
        r0, z0 = abs(poses[0][0]) / 2.0, poses[0][1]
        if any(stock.first_hit(r0, z0, dr, dz, 0.0, _AUDIT_EMBEDDED_MM) < math.inf for dr, dz in directions):
            continue
        candidates = []
        for i, (x, z) in enumerate(poses):
            r = abs(x) / 2.0
            if stock.material_at(r, z, 0.0):
                continue                                    # Spitze selbst im Material: Schnitt
            for dr, dz in directions:
                hit = _ray_box_interval(r, z, dr, dz, box)
                if hit is not None:
                    candidates.append((hit[0], hit[1], i, r, z, dr, dz))
        candidates.sort()
        for t_in, t_out, i, r, z, dr, dz in candidates:
            if t_in >= best:
                break
            found = stock.first_hit(r, z, dr, dz, t_in, min(t_out, best, _AUDIT_MAX_EDGE_MM))
            if found < best:
                best, where = found, (poses[i][0], z)
    if not math.isfinite(best) or where is None:
        if face_end is not None:
            stock.remove(abs(face_end[0]) / 2.0, face_end[1])
        return None
    if face_end is not None:
        stock.remove(abs(face_end[0]) / 2.0, face_end[1])
    lang = settings.get("lang")
    front = float_or_none(settings.get("za")) or 0.0
    common = dict(tool=f"{tool_num:02d}", x=f"{where[0]:.3f}", z=f"{where[1]:.3f}", front=f"{front:.3f}",
                  lmax=f"{best:.1f}")
    if reach.get("known"):
        text = gcode_comment("gcode.comment.external_rear_edge_known", lang, angle=f"{reach['angle']:.1f}", **common)
    else:
        text = gcode_comment("gcode.comment.external_rear_edge_unknown", lang, q=f"{int(reach['q'])}", **common)
    return f"(WARN: {sanitize_comment_text(text)})"


def _current_tool_rear_reach(settings: Dict[str, object] | None) -> Optional[Dict[str, float]]:
    if not settings:
        return None
    tool = int(float(settings.get("_current_tool", 0) or 0))
    info = (settings.get("tools") or {}).get(tool) if tool > 0 else None
    if info is None:
        return None
    reach = tool_rear_reach(info)
    if reach is not None:
        reach = dict(reach, tool=float(tool))
    return reach


def _toolchange_work_z(settings: Dict[str, object]) -> Optional[float]:
    """ZT als Werkstueckkoordinate (nur wenn LES den Wechselpunkt selbst
    anfaehrt und dessen Koordinaten Werkstueckkoordinaten sind), sonst None."""
    if not _toolchange_position_is_les(settings):
        return None
    mode = _coord_mode(settings, "toolchange_coords", legacy_x_key="xt_absolute", legacy_z_key="zt_absolute")
    return float_or_none(settings.get("zt")) if mode == "work" else None


def internal_crossing_z(settings: Dict[str, object], current_z: Optional[float], z_target: float) -> float:
    """Hoehe, in der ein Innenwerkzeug mit Kante hinter der Spitze radial
    ueber die Stirn quert: so weit vor dem Teil wie bekannt frei - die
    hoechste von aktueller Z (bekannt), Werkzeugwechsel-Z (Werkstueck-
    koordinaten), aeusserer Rueckzugsebene ZRA und Ziel-Z."""
    outer = get_safe_position_for_mode(settings, internal=False)
    candidates = [z_target]
    if outer:
        candidates.append(outer[1])
    zt = _toolchange_work_z(settings)
    if zt is not None:
        candidates.append(zt)
    if current_z is not None:
        candidates.append(current_z)
    return max(candidates)


def _rear_reach_warning(settings: Dict[str, object], reach: Dict[str, float], z_cross: float) -> str:
    lang = settings.get("lang")
    za = float_or_none(settings.get("za")) or 0.0
    clearance = z_cross - za
    tool = f"{int(reach['tool']):02d}"
    if reach.get("known"):
        text = gcode_comment("gcode.comment.internal_rear_edge_known", lang, tool=tool,
                             angle=f"{reach['angle']:.1f}", z=f"{z_cross:.3f}", front=f"{za:.3f}",
                             lmax=f"{clearance / reach['k']:.1f}")
    else:
        text = gcode_comment("gcode.comment.internal_rear_edge_unknown", lang, tool=tool,
                             q=f"{int(reach['q'])}", z=f"{z_cross:.3f}", clearance=f"{clearance:.3f}")
    return f"(WARN: {sanitize_comment_text(text)})"


def internal_entry(lines: List[str], settings: Dict[str, object] | None, x_target: float, z_target: float,
                   current: Optional[Tuple[Optional[float], Optional[float]]]) -> bool:
    """Einfahrt eines Innenwerkzeugs in die Bohrung (2026-10-08).

    Bisher: axial auf die Ziel-Z (ZRI, SC vor der Stirn) und dort radial
    ueber die ganze Stirnflaeche auf XRI. Reicht die Platte hinter die Spitze
    (`tool_rear_reach`), streift ihre Ecke dabei die Stirn, sobald
    Kantenlaenge x k > ZRI - ZA (neutrale Platte, ZRI = ZA + 2: ab 4 mm
    Kantenlaenge). Dann: in der freiesten bekannten Hoehe radial queren
    (`internal_crossing_z`), erst auf dem Ziel-Ø axial heran - und, weil die
    Kantenlaenge unbekannt ist, ausdruecklich als Warnung ausgeben, bis zu
    welcher Kantenlaenge dieser Weg frei ist. Werkzeuge ohne Anteil hinter
    der Spitze: False (bisherige Reihenfolge, im Modell frei).
    Liefert True, wenn die Einfahrt erzeugt wurde."""
    reach = _current_tool_rear_reach(settings)
    if reach is None or settings is None:
        return False
    cur_x, cur_z = current if current is not None else (None, None)
    xri_abs = resolve_internal_safe_x(settings)
    inner = max(x_target, xri_abs if xri_abs is not None else x_target)
    if cur_x is not None and cur_x <= inner + 1e-9:
        return False                       # schon innerhalb XRI bzw. Ziel-Ø: keine Querfahrt ueber die Stirn
    z_cross = internal_crossing_z(settings, cur_z, z_target)
    lines.append(_rear_reach_warning(settings, reach, z_cross))
    if cur_z is None or abs(cur_z - z_cross) > 1e-9:
        lines.append(f"G0 Z{z_cross:.3f}")
    lines.append(f"G0 X{x_target:.3f}")
    if abs(z_cross - z_target) > 1e-9:
        lines.append(f"G0 Z{z_target:.3f}")
    _motion_state(settings).record(x_target, z_target)
    return True


def emit_approach(lines: List[str], start_x: float, start_z: float, settings: Dict[str, object] | None) -> None:
    suspend_css(lines, settings, resume=True)
    start_x = finite_float(start_x, "Anfahrt X")
    start_z = finite_float(start_z, "Anfahrt Z")
    validate_chuck_segment(settings, (start_x, start_z), (start_x, start_z))
    safe = get_safe_position(settings)
    if safe:
        x_safe, z_safe = safe
        validate_chuck_segment(settings, safe, (x_safe, start_z))
        validate_chuck_segment(settings, (x_safe, start_z), (start_x, start_z))
        internal = str((settings or {}).get("_active_retract_mode", "") or "").strip().lower() == "internal"
        # Der Z-Zwischenzug haelt X bewusst auf der sicheren Aussenposition -
        # die Zielposition selbst (naechste Zeile oben) darf dagegen
        # absichtlich innerhalb der Rohteil-Huellkurve liegen (z. B.
        # Schlichten nach Schruppen). Fuer den Innen-Modus entfaellt die
        # Pruefung, da die Huellkurve eine Bohrung nicht abbilden kann.
        if not internal:
            validate_stock_segment(settings, safe, (x_safe, start_z))
    for warning in get_approach_warnings(settings, (start_x, start_z)):
        lines.append(f"(WARN: {sanitize_comment_text(warning)})")
    safe = get_safe_position(settings)
    if safe and settings is not None:
        x_safe, z_safe = safe
        internal = str(settings.get("_active_retract_mode", "") or "").strip().lower() == "internal"
        # In der Bohrung darf kein diagonaler Schnellgang vom Rueckzugspunkt
        # zum Konturstart entstehen. Der Inventor/LinuxCNC-Post faehrt erst
        # axial auf der freien XRI-Ebene und stellt erst dort radial zu.
        state = _motion_state(settings)
        if internal:
            if not state.at(x_safe, z_safe) and not internal_entry(lines, settings, x_safe, z_safe, (state.x, state.z)):
                lines.append(f"G0 Z{z_safe:.3f}")
                lines.append(f"G0 X{x_safe:.3f}")
            # Nach der (ggf. uebersprungenen) Anfahrt auf die sichere XRI-/
            # ZRI-Ebene steht das Werkzeug bereits auf z_safe - ein weiterer
            # G0 auf denselben Z-Wert (haeufig, da der Konturstart oft genau
            # auf der sicheren Z-Ebene liegt) waere eine bedeutungslose
            # Nullbewegung.
            if abs(start_z - z_safe) > 1e-9:
                lines.append(f"G0 Z{start_z:.3f}")
            if abs(start_x - x_safe) > 1e-9:
                lines.append(f"G0 X{start_x:.3f}")
            state.record(start_x, start_z)
            return
        if not state.at(x_safe, z_safe):
            lines.append(f"G0 Z{z_safe:.3f}")
            lines.append(f"G0 X{x_safe:.3f}")
        if abs(start_z - z_safe) > 1e-9:
            lines.append(f"G0 Z{start_z:.3f}")
        if abs(start_x - x_safe) > 1e-9:
            lines.append(f"G0 X{start_x:.3f}")
        state.record(start_x, start_z)
        return
    lines.append(f"G0 Z{start_z:.3f}")
    lines.append(f"G0 X{start_x:.3f}")
    if settings is not None:
        _motion_state(settings).record(start_x, start_z)


def append_tool_and_spindle(
    lines: List[str],
    tool_value: object | None,
    spindle_value: object | None,
    settings: Dict[str, object] | None = None,
    *,
    spindle_mode: object | None = None,
    spindle_max_rpm: object | None = None,
    cutting_speed: object | None = None,
    css_start_diameter: object | None = None,
    require_spindle: bool = True,
):
    suspend_css(lines, settings)
    if tool_value is None and settings is not None:
        tool_num = get_tool_number(settings)
    else:
        tool_num = get_tool_number({"tool": tool_value})

    if tool_num > 0:
        last_tool = int(float(settings.get("_current_tool", 0))) if settings else 0
        if tool_num != last_tool:
            if settings is None:
                raise ValueError("Werkzeugwechsel erfordert Programmkopf mit XT/ZT.")
            toolchange_lines = move_to_toolchange_pos(settings) if _toolchange_position_is_les(settings) else []
            lines.append(f"({gcode_comment('gcode.comment.tool_label', settings.get('lang'), tool=f'{tool_num:02d}')})")
            if settings is not None:
                # M1 VOR der angenommenen sicheren Rueckzugsbewegung, nicht
                # danach: bei unbekanntem Ausgangszustand (insbesondere vor
                # dem allerersten Werkzeugwechsel, wo Werkzeug und Position
                # nicht aus einer vorherigen Operation bekannt sind) soll der
                # Bediener vor JEDER angenommenen sicheren Bewegung pruefen
                # koennen - nicht erst danach. Bewusst nicht mehr auf
                # last_tool > 0 beschraenkt: das Tooltip verspricht "vor
                # jedem Werkzeugwechsel", nicht "vor jedem weiteren".
                if bool(settings.get("optional_stop_toolchange", False)):
                    lines.append("M1")
                safe = get_safe_position_for_mode(settings, internal=False)
                if safe:
                    x_safe, z_safe = safe
                    # Die vorherige Operation hat bereits per
                    # emit_safe_retract_for_op() exakt auf diese Aussen-
                    # Position zurueckgezogen (haeufigster Fall: Aussen- auf
                    # Aussen-Operation mit demselben XRA/ZRA) - ein erneuter
                    # G0 auf denselben Wert waere eine bedeutungslose
                    # Nullbewegung. Der zentrale Bewegungszustand (LES-022)
                    # haelt fest, WELCHE Position zuletzt tatsaechlich
                    # erreicht wurde (Innen- und Aussen-Sicherheitspositionen
                    # koennen sich unterscheiden, ein reines Flag reicht
                    # nicht).
                    already_here = _motion_state(settings).at(x_safe, z_safe)
                    # Ausfahrt eines Innenwerkzeugs mit Kante hinter der Spitze
                    # (2026-10-08): steht es noch auf XRI, quert es die Stirn
                    # wie bei der Einfahrt in der freiesten bekannten Hoehe.
                    state = _motion_state(settings)
                    xri_abs = resolve_internal_safe_x(settings)
                    reach = _current_tool_rear_reach(settings)
                    if (not already_here and reach is not None and state.x is not None and xri_abs is not None
                            and state.x <= xri_abs + 1e-6):
                        z_exit = internal_crossing_z(settings, state.z, z_safe)
                        lines.append(_rear_reach_warning(settings, reach, z_exit))
                        if state.z is None or abs(state.z - z_exit) > 1e-9:
                            lines.append(f"G0 Z{z_exit:.3f}")
                        lines.append(f"G0 X{x_safe:.3f}")
                        _motion_state(settings).record(x_safe, z_exit)
                    else:
                        if not already_here:
                            lines.append(f"G0 Z{z_safe:.3f}")
                            lines.append(f"G0 X{x_safe:.3f}")
                        _motion_state(settings).record(x_safe, z_safe)
                lines.append("M5")
                lines.append("M9")
                lines.extend(toolchange_lines)
            lines.append(f"T{tool_num:02d} M6")
            # LES-Audit 2026-09-23 (Werkzeugoffset): laut installierter
            # LinuxCNC-Dokumentation (docs/src/lathe/lathe-user.adoc,
            # docs/src/gcode/g-code.adoc "G43 Tool Length Offset") aktiviert
            # weder Tn noch M6 den Werkzeugoffset aus der Tooltable - das
            # dokumentierte Muster ist ausdruecklich "Tn M6 G43", auch fuer
            # Drehmaschinen. Explizites H<tool_num> statt bloss "G43" (das
            # implizit den zuletzt per M6 geladenen Werkzeug verwendet), um
            # nicht von dieser impliziten Kopplung abzuhaengen.
            lines.append(f"G43 H{tool_num}")
            if settings is not None:
                settings["_current_tool"] = tool_num
                safe = get_safe_position(settings)
                if safe:
                    x_safe, z_safe = safe
                    # Anfahrt nach dem Wechsel (2026-10-05): liegt die Innen-
                    # Rueckzugsebene hinter der Rohteil-Stirn (ZRI in einer
                    # vorhandenen Ansenkung/Bohrung), fuehrte der schraege
                    # Eilgang vom Wechselpunkt dorthin je nach XT/ZT durch das
                    # Rohteil. Dann wie der Rueckzug innen -> aussen in
                    # umgekehrter Folge: aeussere Sicherheitsposition, radial
                    # auf XRI, axial auf ZRI. Sonst unveraendert.
                    za = float_or_none(settings.get("za"))
                    internal_mode = str(settings.get("_active_retract_mode", "") or "").strip().lower() == "internal"
                    outer = get_safe_position_for_mode(settings, internal=False) if internal_mode else None
                    # Innenwerkzeug mit Kante hinter der Spitze (2026-10-08):
                    # radial in Werkzeugwechsel-Hoehe, dann axial (internal_entry).
                    after_change = None
                    if _toolchange_position_is_les(settings):
                        zt = _toolchange_work_z(settings)
                        xt = float_or_none(settings.get("xt")) if zt is not None else None
                        after_change = (xt, zt) if xt is not None else None
                    if internal_mode and internal_entry(lines, settings, x_safe, z_safe, after_change):
                        pass
                    elif outer and za is not None and z_safe < za - 1e-6:
                        lines.append(f"G0 X{outer[0]:.3f} Z{outer[1]:.3f}")
                        if abs(outer[0] - x_safe) > 1e-9:
                            lines.append(f"G0 X{x_safe:.3f}")
                        if abs(outer[1] - z_safe) > 1e-9:
                            lines.append(f"G0 Z{z_safe:.3f}")
                    else:
                        lines.append(f"G0 X{x_safe:.3f} Z{z_safe:.3f}")
                    _motion_state(settings).record(x_safe, z_safe)
    # Op-spezifischer Drehzahlmodus hat Vorrang; ohne Angabe gilt weiterhin
    # der globale Programmkopf-Wert (Rueckwaertskompatibilitaet).
    if spindle_mode is not None:
        effective_mode = str(spindle_mode or "fixed").strip().lower()
    else:
        effective_mode = str((settings or {}).get("spindle_mode", "fixed") or "fixed").strip().lower()
    if effective_mode in ("css", "g96"):
        # G96 (CSS) erwartet unter S die Schnittgeschwindigkeit Vc (m/min),
        # NICHT die Drehzahl - beide Werte duerfen nicht verwechselt werden,
        # auch wenn im Festdrehzahl-Modus (G97) dasselbe Feld "spindle" die
        # Drehzahl traegt. Fehlt cutting_speed (z. B. weil der Aufrufer den
        # neuen Parameter noch nicht befuellt), wird sicherheitshalber G97
        # mit der Drehzahl verwendet statt eine falsche Zahl als Vc zu senden.
        vc = float_or_none(cutting_speed)
        if spindle_max_rpm is not None:
            max_rpm = float_or_none(spindle_max_rpm)
        else:
            max_rpm = float_or_none((settings or {}).get("spindle_max_rpm"))
        if vc and vc > 0 and max_rpm and max_rpm > 0:
            diameter = float_or_none(css_start_diameter)
            if diameter is None or diameter <= 0 or float(f"{diameter:.3f}") <= 0:
                raise ValueError(
                    "CSS/G96 erfordert einen positiven ersten Bearbeitungsdurchmesser."
                )
            if float(f"{vc:.1f}") <= 0:
                raise ValueError("CSS/G96 Schnittgeschwindigkeit rundet in der Ausgabe auf null.")
            # Vc wird in der UI immer in m/min erfasst, X ist ein Durchmesser.
            # Die feste Anfahrdrehzahl entspricht deshalb n=1000*Vc/(pi*d)
            # und wird hart auf die programmweite Maximaldrehzahl begrenzt.
            rpm_limit = math.floor(max_rpm)
            if rpm_limit < 1:
                raise ValueError("CSS/G96 Maximaldrehzahl muss mindestens 1 U/min sein.")
            start_rpm = min(rpm_limit, (vc / diameter) * (1000.0 / math.pi))
            rpm_value = min(rpm_limit, max(1, int(round(start_rpm))))
            lines.append(
                f"G97 S{rpm_value} M3 ({gcode_comment('gcode.comment.css_start_rpm', (settings or {}).get('lang'), diameter=f'{diameter:.3f}')})"
            )
            if settings is None:
                raise ValueError("CSS/G96 erfordert Programmkopf-Einstellungen.")
            _spindle_state(settings).request(rpm_limit, vc, rpm_value)
            return
        rpm = float_or_none(spindle_value)
        rpm_value = int(round(rpm)) if rpm and rpm > 0 else 0
        if rpm_value > 0:
            css_lang = (settings or {}).get("lang")
            if not (vc and vc > 0):
                lines.append(f"(WARN: {gcode_comment('gcode.comment.css_missing_cutting_speed', css_lang)})")
            else:
                lines.append(f"(WARN: {gcode_comment('gcode.comment.css_missing_max_rpm', css_lang)})")
            lines.append(f"G97 S{rpm_value} M3")
        elif require_spindle:
            raise ValueError(
                "Drehzahl fehlt: weder vollstaendige CSS-Parameter (Schnittgeschwindigkeit "
                "und Maximaldrehzahl) noch eine positive feste Drehzahl als Ausweichwert "
                "vorhanden - die Spindel wuerde nicht gestartet."
            )
        return
    rpm = float_or_none(spindle_value)
    if settings is not None:
        _spindle_state(settings).pending = None
    rpm_value = int(round(rpm)) if rpm and rpm > 0 else 0
    if rpm_value > 0:
        lines.append(f"G97 S{rpm_value} M3")
    elif require_spindle:
        raise ValueError(
            "Drehzahl fehlt, ist nicht positiv oder rundet auf 0 U/min - die Spindel "
            "wuerde nicht gestartet."
        )


def activate_pending_css(lines: List[str], settings: Dict[str, object] | None) -> None:
    """Aktiviert ein vorbereitetes G96 erst an der Bearbeitungsposition."""
    if settings is None:
        return
    pending = _spindle_state(settings).activate()
    if pending is None:
        return
    max_rpm, vc = pending
    lines.append(f"G96 D{int(max_rpm)} S{float(vc):.1f}")


def suspend_css(lines: List[str], settings: Dict[str, object] | None, *, resume=False) -> None:
    """Use the bounded approach RPM for explicit clearance and tool changes."""
    if settings is None:
        return
    state = _spindle_state(settings)
    active = state.suspend(resume=resume)
    if active is not None:
        rpm = state.fixed_rpm
        if rpm is None:
            raise ValueError("CSS-Rueckzug erfordert eine bekannte Festdrehzahl.")
        lines.append(f"G97 S{int(rpm)} (CSS-Freifahrt)")


def nose_compensation_command(tool_info: Dict[str, object] | None, external: bool) -> Optional[str]:
    if not tool_info:
        return None
    radius = float_or_none(tool_info.get("radius_mm"))
    if radius is not None and radius < 0:
        raise ValueError("Werkzeugradius darf nicht negativ sein.")
    if radius is None or radius == 0:
        return None
    orientation_raw = tool_info.get("q")
    if orientation_raw is None:
        return None
    orientation_idx = whole_number(orientation_raw, "Werkzeugorientierung Q/L")
    if not 0 <= orientation_idx <= 9:
        raise ValueError("Werkzeugorientierung Q/L muss in 0..9 liegen.")
    diameter = finite_float(radius * 2, "Schneidendurchmesser")
    if float(f"{diameter:.4f}") <= 0:
        raise ValueError("Schneidendurchmesser rundet bei Radiuskorrektur auf null.")
    comp_code = "G42.1" if external else "G41.1"
    return f"{comp_code} D{diameter:.4f} L{orientation_idx}"


def _coord_mode(settings: Dict[str, object] | None, primary_key: str, *, legacy_x_key: str | None = None, legacy_z_key: str | None = None, default: str = "work") -> str:
    if settings is None:
        return default
    mode = str(settings.get(primary_key, "") or "").strip().lower()
    if mode in ("machine", "g53"):
        return "machine"
    if mode in ("work", "wcs", "g54"):
        return "work"
    if legacy_x_key and legacy_z_key:
        x_abs = bool(settings.get(legacy_x_key, True))
        z_abs = bool(settings.get(legacy_z_key, True))
        if x_abs != z_abs:
            return "mixed"
        return "work" if x_abs and z_abs else "machine"
    return default


def _toolchange_position_is_les(settings: Dict[str, object] | None) -> bool:
    """True (Default): LES faehrt selbst XT/ZT an. False ("linuxcnc"): LES
    ueberlaesst die reine Wechselbewegung vollstaendig LinuxCNC/der
    Maschine - sichere werkstueckbezogene Rueckzuege, Tn M6 und G43 bleiben
    in beiden Faellen LES-Aufgabe (siehe append_tool_and_spindle()/
    append_initial_tool_check())."""
    mode = str((settings or {}).get("toolchange_position_mode", "les") or "les").strip().lower()
    return mode != "linuxcnc"


def move_to_toolchange_pos(settings: Dict[str, object], label: str | None = None) -> List[str]:
    xt = float_or_none(settings.get("xt"))
    zt = float_or_none(settings.get("zt"))
    prefix = f"({label})" if label else f"({gcode_comment('gcode.comment.toolchange_move', settings.get('lang'))})"
    lines: List[str] = [prefix]
    if xt is None or zt is None:
        raise ValueError("Werkzeugwechselposition XT/ZT fehlt.")
    mode = _coord_mode(settings, "toolchange_coords", legacy_x_key="xt_absolute", legacy_z_key="zt_absolute")
    if mode == "machine":
        lines.append(f"G53 G0 X{xt:.3f} Z{zt:.3f}")
    elif mode == "mixed":
        if not bool(settings.get("xt_absolute", True)):
            lines.append(f"G53 G0 X{xt:.3f}")
        if not bool(settings.get("zt_absolute", True)):
            lines.append(f"G53 G0 Z{zt:.3f}")
        if bool(settings.get("xt_absolute", True)) and bool(settings.get("zt_absolute", True)):
            lines.append(f"G0 X{xt:.3f} Z{zt:.3f}")
        else:
            work_parts = []
            if bool(settings.get("xt_absolute", True)):
                work_parts.append(f"X{xt:.3f}")
            if bool(settings.get("zt_absolute", True)):
                work_parts.append(f"Z{zt:.3f}")
            if work_parts:
                lines.append(f"G0 {' '.join(work_parts)}")
    else:
        safe = get_safe_position_for_mode(settings, internal=False)
        validate_chuck_segment(settings, safe or (xt, zt), (xt, zt))
        validate_stock_segment(settings, safe or (xt, zt), (xt, zt))
        lines.append(f"G0 X{xt:.3f} Z{zt:.3f}")
    return lines


def append_initial_tool_check(
    lines: List[str],
    tool_value: object,
    settings: Dict[str, object],
) -> None:
    """Establish the first tool without assuming a known start position.

    The operator contract is that the machine has been jogged clear before
    cycle start (after touching off or loading the next identical blank).
    LinuxCNC's runtime parameter is authoritative for the loaded tool. Only
    when it differs do we travel to XT/ZT and execute M6. The motion state is
    deliberately left unknown because LinuxCNC evaluates the conditional.
    """
    tool_num = get_tool_number({"tool": tool_value})
    if tool_num <= 0:
        return
    toolchange_lines = (
        move_to_toolchange_pos(settings, gcode_comment("gcode.comment.first_toolchange", settings.get("lang")))
        if _toolchange_position_is_les(settings)
        else []
    )
    lines.append(f"({gcode_comment('gcode.comment.start_condition', settings.get('lang'))})")
    lines.append(f"o<les_first_tool> if [#<_current_tool> NE {tool_num}]")
    if bool(settings.get("optional_stop_toolchange", False)):
        lines.append("M1")
    lines.extend(("M5", "M9", *toolchange_lines, f"T{tool_num:02d} M6"))
    lines.append("o<les_first_tool> endif")
    # LES-Audit 2026-09-23 (Werkzeugoffset): unbedingt ausserhalb des
    # if/endif, nicht nur im Wechsel-Zweig - #<_current_tool> == n am
    # Programmstart (der "kein Wechsel noetig"-Zweig) garantiert NICHT, dass
    # der passende Werkzeugoffset bereits aktiv ist (z. B. nach einem
    # vorherigen Programm mit anderem G43/G49-Zustand oder nach dem
    # Einschalten). "G43 H<n>" ist idempotent und muss deshalb in jedem Fall
    # laufen, sobald feststeht, welches Werkzeug tatsaechlich geladen ist.
    lines.append(f"G43 H{tool_num}")
    settings["_current_tool"] = tool_num
    _motion_state(settings).clear()


def get_approach_warnings(settings: Dict[str, object] | None, start_pos: Tuple[float, float] | None) -> List[str]:
    warnings: List[str] = []
    if settings is None or start_pos is None:
        return warnings
    lang = settings.get("lang")
    x, z = start_pos
    xa = float_or_none(settings.get("xa"))
    xi = float_or_none(settings.get("xi"))
    za = float_or_none(settings.get("za"))
    zi = float_or_none(settings.get("zi"))
    if xa is not None and za is not None and zi is not None:
        z_min = min(zi, za)
        z_max = max(zi, za)
        if z_min - 1e-6 <= z <= z_max + 1e-6:
            # F5 (Praxis-Audit 2026-10-02): nicht das Rohteil-Rechteck, sondern
            # der bekannte Materialstand (Schruppen/Schlichten/Einstiche,
            # Bohrung, Planen) entscheidet. Eine Bohrung ist nach dem Bohren
            # kein Rohteil mehr; die rein rechteckige Heuristik meldete sie
            # faelschlich weiter als "im Rohteil".
            from .gcode_roughing import known_material_x
            ext = known_material_x(settings, z, True, xa)
            ext = ext if ext is not None else xa
            xi_stock = xi if xi is not None and xi > 1e-9 else 0.0
            int_x = known_material_x(settings, z, False, xi_stock)
            int_x = int_x if int_x is not None else xi_stock
            x_min = min(int_x, ext)
            x_max = max(int_x, ext)
            if x_min - 1e-6 <= x <= x_max + 1e-6:
                warnings.append(gcode_comment("gcode.comment.approach_start_in_stock", lang, x=f"{x:.3f}", z=f"{z:.3f}"))
    x_min = float_or_none(settings.get("chuck_no_go_x_min"))
    x_max = float_or_none(settings.get("chuck_no_go_x_max"))
    z_lim = float_or_none(settings.get("chuck_no_go_z_limit"))
    if x_min is not None and x_max is not None and z_lim is not None:
        if min(x_min, x_max) - 1e-6 <= x <= max(x_min, x_max) + 1e-6:
            if z <= z_lim + 1e-6:
                warnings.append(
                    gcode_comment("gcode.comment.approach_start_in_chuck_no_go", lang, x=f"{x:.3f}", z=f"{z:.3f}")
                )
        safe = get_safe_position(settings)
        if safe is not None:
            safe_x, safe_z = safe
            # Wie validate_chuck_segment() ist die Sperrzone ein Rechteck aus
            # X-Intervall UND Z-Halbebene - eine "sichere" Z-Ebene, die zwar
            # den Z-Grenzwert unterschreitet, deren X aber ausserhalb des
            # gesperrten X-Bereichs liegt, ist real nicht betroffen. Ohne
            # diese Pruefung widerspraeche die Warnung dem tatsaechlichen,
            # bereits durch validate_chuck_segment() abgesicherten Fahrweg.
            if safe_z <= z_lim + 1e-6 and min(x_min, x_max) - 1e-6 <= safe_x <= max(x_min, x_max) + 1e-6:
                warnings.append(
                    gcode_comment(
                        "gcode.comment.approach_retract_plane_crosses_chuck",
                        lang,
                        x=f"{safe_x:.3f}",
                        z=f"{safe_z:.3f}",
                    )
                )
    return warnings


def get_machine_limit_warnings(settings: Dict[str, object] | None) -> List[str]:
    if settings is None:
        return []
    lang = settings.get("lang")
    warnings: List[str] = []
    xa = float_or_none(settings.get("xa"))
    xi = float_or_none(settings.get("xi"))
    za = float_or_none(settings.get("za"))
    zi = float_or_none(settings.get("zi"))
    bounds = {
        "xt": float_or_none(settings.get("xt")),
        "zt": float_or_none(settings.get("zt")),
        "xra": float_or_none(settings.get("xra")),
        "xri": float_or_none(settings.get("xri")),
        "zra": float_or_none(settings.get("zra")),
        "zri": float_or_none(settings.get("zri")),
    }
    if xa is not None and xi is not None:
        span = max(abs(xa - xi), 1.0)
        low = min(xi, xa) - span * 2.0
        high = max(xi, xa) + span * 10.0 + 50.0
        for key in ("xt", "xra", "xri"):
            val = bounds.get(key)
            if val is not None and not (low <= val <= high):
                warnings.append(
                    gcode_comment("gcode.comment.limit_warning_x", lang, axis_key=key.upper(), val=f"{val:.3f}")
                )
    if za is not None and zi is not None:
        span = max(abs(za - zi), 1.0)
        low = min(zi, za) - span * 10.0 - 50.0
        high = max(zi, za) + span * 10.0 + 50.0
        for key in ("zt", "zra", "zri"):
            val = bounds.get(key)
            if val is not None and not (low <= val <= high):
                warnings.append(
                    gcode_comment("gcode.comment.limit_warning_z", lang, axis_key=key.upper(), val=f"{val:.3f}")
                )
    return warnings


def get_end_park_lines(settings: Dict[str, object] | None) -> List[str]:
    if settings is None:
        return []
    lang = settings.get("lang")
    park_mode = str(settings.get("park_mode", "toolchange") or "toolchange").strip().lower()
    sequential = bool(settings.get("park_sequential", False))
    if park_mode in ("end_position", "park", "custom"):
        x_park = float_or_none(settings.get("park_x"))
        z_park = float_or_none(settings.get("park_z"))
        label = f"({gcode_comment('gcode.comment.park_position_end', lang)})"
        if x_park is None or z_park is None:
            return [label, f"(WARN: {gcode_comment('gcode.comment.park_missing_coords', lang)})"]
        park_machine = _coord_mode(settings, "park_coords", default="work") == "machine"
        if sequential:
            return [label, f"{'G53 G0' if park_machine else 'G0'} X{x_park:.3f}", f"{'G53 G0' if park_machine else 'G0'} Z{z_park:.3f}"]
        return [label, f"{'G53 G0' if park_machine else 'G0'} X{x_park:.3f} Z{z_park:.3f}"]
    if park_mode == "program_start":
        # #<_les_start_x>/#<_les_start_z> wurden am Programmanfang erfasst
        # (gcode_program.py, "program_start_position_capture") - reine
        # Interpreter-Ausdruecke, kein in Python berechneter Literalwert.
        # #<_x> liefert bei Drehmaschinen laut LinuxCNC-Dokumentation immer
        # den RADIUS, auch im aktiven G7-Durchmessermodus - deshalb *2 beim
        # Zurueckschreiben als X-Wort, damit G7 es wieder korrekt halbiert.
        # Ausschliesslich Werkstueckkoordinaten: die erfassten Werte sind
        # bereits "including all offsets" im aktiven Koordinatensystem, ein
        # G53-Bezug wuerde sie falsch interpretieren.
        label = f"({gcode_comment('gcode.comment.program_start_position_end', lang)})"
        if sequential:
            return [label, "G0 X[#<_les_start_x>*2]", "G0 Z[#<_les_start_z>]"]
        return [label, "G0 X[#<_les_start_x>*2] Z[#<_les_start_z>]"]
    xt_end = float_or_none(settings.get("xt"))
    zt_end = float_or_none(settings.get("zt"))
    if xt_end is None or zt_end is None:
        return []
    toolchange_end_label = f"({gcode_comment('gcode.comment.toolchange_point_end', lang)})"
    mode = _coord_mode(settings, "toolchange_coords", legacy_x_key="xt_absolute", legacy_z_key="zt_absolute")
    if mode == "machine":
        return [toolchange_end_label, f"G53 G0 X{xt_end:.3f} Z{zt_end:.3f}"]
    if mode == "mixed":
        lines = [toolchange_end_label]
        if not bool(settings.get("xt_absolute", True)):
            lines.append(f"G53 G0 X{xt_end:.3f}")
        if not bool(settings.get("zt_absolute", True)):
            lines.append(f"G53 G0 Z{zt_end:.3f}")
        work_parts = []
        if bool(settings.get("xt_absolute", True)):
            work_parts.append(f"X{xt_end:.3f}")
        if bool(settings.get("zt_absolute", True)):
            work_parts.append(f"Z{zt_end:.3f}")
        if work_parts:
            lines.append(f"G0 {' '.join(work_parts)}")
        return lines
    return [toolchange_end_label, f"G0 X{xt_end:.3f} Z{zt_end:.3f}"]


__all__ = [
    "append_initial_tool_check",
    "append_tool_and_spindle",
    "activate_pending_css",
    "emit_approach",
    "emit_safe_retract",
    "emit_safe_retract_for_op",
    "estimate_operation_end_pos",
    "get_safe_position",
    "get_safe_position_for_mode",
    "get_approach_warnings",
    "get_end_park_lines",
    "get_machine_limit_warnings",
    "move_to_toolchange_pos",
    "nose_compensation_command",
    "validate_external_retract_clearance",
]
