from __future__ import annotations

from typing import Dict, List, Tuple

from .contour_features import normalize_relief_mode, resolve_din_relief
from .contour_logic import (build_contour_variants, relief_release_findings, relief_source_spec, thread_core_diameter,
                            thread_relief_for_contour)
from .gcode_safety import validate_chuck_segment
from .gcode_utils import gcode_comment, is_internal_side, is_left_hand, thread_taper
from .jaw_limit import nose_center_offset, tool_nose
from .model import OpType
from .tool_geometry_gate import REASON_IJ_VALID, classify_ij
from .presets import thread_preset_values


# validate_program_setup() und ihre Hilfsfunktionen liefern KEINEN fertig
# lokalisierten Text, sondern stabile, sprachunabhaengige Warnungen
# (Schluessel + Parameter).
# Grund: dieselben Ergebnisse werden technisch weiterverarbeitet (Filtern und
# Vergleichen der Warnungen nach Inhalt) - Domainlogik darf dafuer keine
# lokalisierten Saetze erzeugen, die je nach Sprache auseinanderlaufen.
# Uebersetzt wird erst an der jeweiligen Darstellungsgrenze
# (format_warning(), unten) ueber gcode_comment() - dieselbe Qt-freie
# .lng-Mechanik wie alle anderen G-Code-Kommentare, da validate_program_setup()
# Teil der Qt-freien Generatorpipeline ist (auch in gcode_program.py
# genutzt) und deshalb nicht auf translations.py/Qt zugreifen soll.
CheckWarning = Dict[str, object]  # {"key": str, "params": Dict[str, object]}


def _warn(warnings: List[CheckWarning], key: str, **params: object) -> None:
    warnings.append({"key": key, "params": params})


_PRESET_LABEL_KEYS = {
    "warning.thread_preset_pitch_mismatch",
    "warning.thread_preset_major_mismatch",
    "warning.thread_preset_field_conflicts",
}


def format_warning(warning: CheckWarning, lang: str | None = None) -> str:
    """Uebersetzt eine strukturierte Warnung in sichtbaren Text - an der
    Darstellungsgrenze (G-Code-Kommentar oder Vorschau-Statusbox), nicht in
    der Pruefungslogik selbst."""
    key = warning["key"]
    params = dict(warning.get("params") or {})
    if key in _PRESET_LABEL_KEYS and not params.get("label"):
        params["label"] = gcode_comment("warning.unnamed_preset_label", lang)
    if key == "warning.relief_not_released":
        params["detail"] = gcode_comment(str(params.pop("problem_key")), lang, **dict(params.pop("problem_params")))
    if key == "warning.tool_radius_unknown" and not params.get("comment"):
        params["comment"] = gcode_comment("warning.no_tool_comment", lang)
    if key == "warning.thread_preset_field_conflicts":
        conflicts = params.pop("conflicts")
        params["conflicts"] = ", ".join(
            gcode_comment(
                "warning.thread_preset_field_conflict_item",
                lang,
                field=gcode_comment(f"field.{c['field_key']}", lang),
                actual=c["actual"],
                target=c["target"],
            )
            for c in conflicts
        )
    return gcode_comment(key, lang, **params)


def _is_internal_machining_op(op_type: str, params: Dict[str, object]) -> bool:
    if op_type == "abspanen":
        return is_internal_side(params.get("side", 0))
    if op_type == "groove":
        return is_internal_side(params.get("lage", 0))
    if op_type == "thread":
        return is_internal_side(params.get("orientation", 0))
    return False


def _check_drill_before_internal_machining(
    operations: List[object], warnings: List[CheckWarning], settings: Dict[str, object] | None = None
) -> None:
    """Der Generator darf Operationen nicht eigenmaechtig umsortieren, aber ein
    Werkzeug, das in eine Bohrung einfahren soll (Innen-Abspanen/-Einstich/
    -Gewinde), braucht diese Bohrung bereits vorher - sonst faehrt es in
    Vollmaterial. Warnt, sobald eine Innenbearbeitung vor der ersten Bohrung
    (oder ganz ohne Bohrung) in der Ablaufreihenfolge steht - ausser das
    Rohteil hat bereits eine Bohrung (Rohr, XI > 0)."""
    shape = str((settings or {}).get("shape") or "").strip().lower()
    try:
        raw_bore = float((settings or {}).get("xi") or 0.0)
    except (TypeError, ValueError):
        raw_bore = 0.0
    if shape in ("tube", "rohr") and raw_bore > 0.0:
        return
    first_drill_index: int | None = None
    for idx, op in enumerate(operations):
        if getattr(op, "op_type", "") == "drill":
            first_drill_index = idx
            break
    for idx, op in enumerate(operations):
        op_type = getattr(op, "op_type", "")
        params = getattr(op, "params", {}) or {}
        if not _is_internal_machining_op(op_type, params):
            continue
        if first_drill_index is None or idx < first_drill_index:
            comment = str(params.get("comment") or "").strip() or f"Operation {idx + 1}"
            _warn(warnings, "warning.drill_before_internal_machining", comment=comment)


# Schluessel, die zwei Operationen faelschlich als "verschieden" erscheinen
# liessen, obwohl sie fachlich identisch sind (Kommentar/Cache-/Herkunftsdaten,
# keine tatsaechlichen Bearbeitungsparameter).
_DUPLICATE_CHECK_IGNORED_KEYS = {
    "comment", "title", "__step_file_path",
    "source_path", "_contour_params", "_primitives", "path",
}


def _params_for_duplicate_compare(params: Dict[str, object]) -> tuple:
    items = tuple(
        sorted(
            (key, repr(value))
            for key, value in (params or {}).items()
            if key not in _DUPLICATE_CHECK_IGNORED_KEYS
        )
    )
    return items


def _check_duplicate_operations(operations: List[object], warnings: List[CheckWarning]) -> None:
    """Meldet fachlich identische Operationen (gleicher Typ, gleiche
    Bearbeitungsparameter) als Hinweis. Loescht oder aendert NICHTS automatisch
    - der Nutzer entscheidet, ob eine Mehrfachverwendung beabsichtigt ist."""
    seen: Dict[tuple, int] = {}
    for idx, op in enumerate(operations):
        op_type = getattr(op, "op_type", "")
        if op_type in ("program_header", "contour"):
            continue
        params = getattr(op, "params", {}) or {}
        key = (op_type, _params_for_duplicate_compare(params))
        first_idx = seen.get(key)
        if first_idx is not None:
            _warn(
                warnings,
                "warning.duplicate_operation",
                idx=idx + 1,
                first_idx=first_idx + 1,
                op_type=op_type,
            )
        else:
            seen[key] = idx


# Die fruehere Pruefung "Werkzeugart aus Q"
# (`_check_tool_kind_matches_operation`) entfaellt. Q ist in LinuxCNC die
# Schneidenlage (0-9), keine Werkzeugart; mit der realen tool.tbl meldete sie
# bei fast jeder Zuordnung einen Widerspruch (T01 DCMT Q2 "Bohrwerkzeug").


_TOOL_SNAPSHOT_FLOAT_TOL = 1e-6


def _tool_snapshot_value_differs(old_value: object, new_value: object, *, tol: float = _TOOL_SNAPSHOT_FLOAT_TOL) -> bool:
    if old_value is None and new_value is None:
        return False
    if old_value is None or new_value is None:
        return True
    try:
        return abs(float(old_value) - float(new_value)) > tol
    except (TypeError, ValueError):
        return old_value != new_value


def _check_tool_matches_snapshot(operations: List[object], tools: Dict[int, object], warnings: List[CheckWarning]) -> None:
    """`op.params["tool_snapshot"]` (siehe
    `tools.py::build_tool_snapshot()`) haelt fest, welche Radius-/
    Orientierungs-/Einstichbreiten-Werte beim letzten Speichern dieser
    Operation tatsaechlich galten. Weicht die AKTUELL geladene Tooltable
    davon ab, wurde das Werkzeug an dieser Nummer seither veraendert oder
    ausgetauscht - nur eine Warnung, keine Sperre.

    Nur Operationen MIT Snapshot werden geprueft: ueber Format v1 geladene
    (und nach v2 migrierte) Altprogramme haben keinen Snapshot - dafuer
    entsteht bewusst KEINE Warnung, da kein historischer Vergleichswert
    existiert (siehe `storage.py::_migrate_v1_to_v2`). Fehlt das Werkzeug in
    der aktuellen Tabelle komplett, meldet das bereits separat
    `validate_tool_table_completeness()` - hier keine Dopplung."""
    for idx, op in enumerate(operations):
        params = getattr(op, "params", {}) or {}
        snapshot = params.get("tool_snapshot")
        if not isinstance(snapshot, dict):
            continue
        try:
            tool_num = int(float(params.get("tool", 0) or 0))
        except Exception:
            continue
        if tool_num <= 0:
            continue
        tool = tools.get(tool_num)
        if tool is None:
            continue
        if _tool_snapshot_value_differs(snapshot.get("radius_mm"), getattr(tool, "radius_mm", None)):
            _warn(
                warnings,
                "warning.tool_snapshot_radius_changed",
                tool_num=tool_num,
                idx=idx + 1,
                old_radius=float(snapshot.get("radius_mm") or 0.0),
                new_radius=float(getattr(tool, "radius_mm", 0.0) or 0.0),
            )
        snap_orientation = snapshot.get("orientation")
        tool_orientation = getattr(tool, "q", None)
        if snap_orientation != tool_orientation:
            _warn(
                warnings,
                "warning.tool_snapshot_orientation_changed",
                tool_num=tool_num,
                idx=idx + 1,
                old_orientation=snap_orientation,
                new_orientation=tool_orientation,
            )
        if _tool_snapshot_value_differs(snapshot.get("insert_width_mm"), getattr(tool, "insert_width_mm", None)):
            _warn(
                warnings,
                "warning.tool_snapshot_width_changed",
                tool_num=tool_num,
                idx=idx + 1,
            )


def _check_groove_reaches_chuck_no_go_zone(
    operations: List[object], tools: Dict[int, object], settings: Dict[str, object], warnings: List[CheckWarning]
) -> None:
    """Erreichbarkeits-/Werkzeughuellenpruefung mit Tooltable-Daten.

    Bisher wurde die Futter-Sperrzone (`chuck_no_go_x_min/x_max/z_limit`,
    siehe `gcode_safety.py::validate_chuck_segment()`) nur fuer die
    SEPARATEN Rueckzugswege vor/nach einer Operation geprueft
    (`emit_safe_retract_for_op()`) - die eigentliche Stechbewegung selbst
    (Z-Position der Operation, in `gcode_groove.py` erzeugt) hatte NIE
    eine Pruefung, und selbst die Rueckzugspruefung behandelt das Werkzeug
    als punktfoermig. Ein Stechwerkzeug hat aber eine reale Schneidenbreite
    (`Tool.insert_width_mm`, siehe die Breitenpruefung in
    `gcode_groove.generate_groove_gcode`) - die dem Futter zugewandte Kante der Einsatzbreite kann in die
    Sperrzone reichen, auch wenn die programmierte Z-Mitte selbst noch
    ausserhalb liegt.

    Prueft die tiefste Stechposition (Nutgrund) an beiden Kanten der
    bekannten Werkzeugbreite (0, wenn keine ableitbar ist - dann bleibt nur
    die Z-Mitte selbst geprueft) gegen dieselbe, bereits produktiv genutzte
    Sperrzonen-Logik wie die Rueckzugswege. Wie diese bewusst nur aktiv,
    wenn ueberhaupt eine Sperrzone konfiguriert ist (`validate_chuck_segment()`
    kehrt sonst folgenlos zurueck)."""
    for idx, op in enumerate(operations):
        if getattr(op, "op_type", "") != "groove":
            continue
        params = getattr(op, "params", {}) or {}
        try:
            z = float(params.get("z", 0.0) or 0.0)
            diameter = float(params.get("diameter", 0.0) or 0.0)
            depth = float(params.get("depth", 0.0) or 0.0)
        except Exception:
            continue
        floor_diameter = diameter + 2.0 * depth if is_internal_side(params.get("lage", 0)) else diameter - 2.0 * depth

        tool = None
        try:
            tool_num = int(float(params.get("tool", 0) or 0))
        except Exception:
            tool_num = 0
        if tool_num > 0:
            tool = tools.get(tool_num)
        insert_width = getattr(tool, "insert_width_mm", None) if tool is not None else None
        half_width = (insert_width / 2.0) if insert_width else 0.0

        for z_edge in {z - half_width, z + half_width}:
            point = (floor_diameter, z_edge)
            try:
                validate_chuck_segment(settings, point, point)
            except ValueError:
                # Die eigene Meldung von validate_chuck_segment() wird bewusst
                # nicht relayed (bliebe sonst unuebersetztes Deutsch) - der
                # umgebende Kontext (Schritt, "Futter-Sperrzone") ist bereits
                # eindeutig genug.
                _warn(warnings, "warning.groove_reaches_chuck_no_go_zone", step=idx + 1)
                break


def thread_tool_data_state(tools: Dict[int, object], tool_num: int) -> str | None:
    """Zustand der Werkzeugdaten fuer die G76-Pruefungen - `table_missing` (keine Werkzeugtabelle geladen),
    `entry_missing` (Nummer nicht in der geladenen Tabelle), `geometry_incomplete` (Schneidenlage Q/Radius D oder
    Kantenwinkel I/J nicht verwertbar) oder None (Daten vollstaendig). Eine fehlende Pruefmoeglichkeit ist keine
    nachgewiesene Kollision und keine bestandene Pruefung."""
    if not tools:
        return "table_missing"
    if tool_num <= 0 or tool_num not in tools:
        return "entry_missing"
    nose_radius, nose_q = tool_nose({"tools": tools}, tool_num)
    if not (nose_radius > 1e-3 and nose_q in range(1, 10)) or classify_ij(tools[tool_num]) != REASON_IJ_VALID:
        return "geometry_incomplete"
    return None


def validate_thread_tool_data(operations: List[object], tools: Dict[int, object]) -> List[CheckWarning]:
    """Sichtbarer Hinweis im Panel, wenn die Werkzeugpruefungen eines Gewinde-Steps wegen fehlender
    Werkzeugdaten nicht oder nur eingeschraenkt moeglich sind. Nur Hinweis (das Programm bleibt erzeugbar); getrennt
    von `validate_program_setup`, damit der G-Code-Kopf unveraendert bleibt - der Generator vermerkt dieselbe
    Luecke bei der Erzeugung selbst (Kommentar, Bestaetigung)."""
    warnings: List[CheckWarning] = []
    for idx, op in enumerate(operations):
        if getattr(op, "op_type", None) != OpType.THREAD:
            continue
        params = getattr(op, "params", {}) or {}
        try:
            tool_num = int(float(params.get("tool", 0) or 0))
        except Exception:
            tool_num = 0
        state = thread_tool_data_state(tools, tool_num)
        if state is not None:
            _warn(warnings, f"warning.thread_tool_{state}", step=idx + 1, tool_num=tool_num)
    return warnings


def validate_tool_table_completeness(operations: List[object], tools: Dict[int, object]) -> None:
    """Jede verwendete Werkzeugnummer muss einen Eintrag in der
    geladenen Werkzeugtabelle haben, sobald ueberhaupt eine geladen wurde.

    Ohne geladene Tabelle (leeres/fehlendes `tools`-Dict - z. B. reine
    Generatortests oder die Referenzregeneration ohne echtes `tool.tbl`)
    bleibt das unveraendert ungeprueft, damit dieser Aufruf nicht jeden
    bestehenden Test/jede Referenz ohne Tooltable-Kontext bricht. Sobald
    eine reale Tabelle vorliegt (der ueblich Fall in der laufenden UI,
    `_auto_load_tool_table()` laedt sie automatisch), ist eine fehlende
    Werkzeugnummer ein harter Fehler statt nur einer Warnung.
    """
    if not tools:
        return
    missing: set[int] = set()
    for op in operations:
        if getattr(op, "op_type", None) == OpType.PROGRAM_HEADER:
            continue
        params = getattr(op, "params", {}) or {}
        try:
            tool_num = int(float(params.get("tool", 0) or 0))
        except Exception:
            tool_num = 0
        if tool_num > 0 and tool_num not in tools:
            missing.add(tool_num)
    if missing:
        formatted = ", ".join(f"T{num:02d}" for num in sorted(missing))
        raise ValueError(
            f"Werkzeug(e) {formatted} werden verwendet, haben aber keinen "
            "Eintrag in der geladenen Werkzeugtabelle."
        )


# ISO 965-1, Toleranzgrad 6 (6H): Toleranz T_D1 des Kerndurchmessers von
# Innengewinden je Steigung (mm).
_ISO965_TD1_GRADE6 = (
    (0.5, 0.140), (0.6, 0.160), (0.7, 0.180), (0.75, 0.190), (0.8, 0.200), (1.0, 0.236),
    (1.25, 0.265), (1.5, 0.300), (1.75, 0.335), (2.0, 0.375), (2.5, 0.450), (3.0, 0.500),
    (3.5, 0.560), (4.0, 0.600), (4.5, 0.670), (5.0, 0.710), (5.5, 0.750), (6.0, 0.800),
)


def _minor_tolerance(pitch: float) -> float:
    best = _ISO965_TD1_GRADE6[0][1]
    for step, tol in _ISO965_TD1_GRADE6:
        if pitch + 1e-9 >= step:
            best = tol
    return best


def _profile_radius_at(points, z: float):
    radii = []
    for (x0, z0), (x1, z1) in zip(points, points[1:]):
        if min(z0, z1) - 1e-6 <= z <= max(z0, z1) + 1e-6:
            if abs(z1 - z0) <= 1e-6:
                radii.extend((x0 / 2.0, x1 / 2.0))
            else:
                radii.append((x0 + (x1 - x0) * (z - z0) / (z1 - z0)) / 2.0)
    return max(radii) if radii else None


def _check_internal_thread_bore(operations: List[object], settings: Dict[str, object], warnings: List[CheckWarning]) -> None:
    """Warnt vor einer zu weiten Bohrung fuer ein Innengewinde (z. B. M30x3,5 in einer
    Ø29-Bohrung). Ist die Bohrung im Gewindebereich aus
    den Programmdaten bekannt - Innenkontur (Abspanen innen), Bohren-Step
    (Ø bis Bohrtiefe) oder Rohr (XI) - und groesser als der Kerndurchmesser
    plus Toleranz 6H (ISO 965-1), entsteht das Gewindeprofil nur teilweise.
    Unbekannte Bohrung: keine Aussage."""
    contours = {}
    for op in operations:
        if getattr(op, "op_type", "") == OpType.CONTOUR:
            params = getattr(op, "params", {}) or {}
            name = str(params.get("name") or "").strip()
            if name and params.get("segments"):
                try:
                    contours[name] = build_contour_variants(params)["finish_points"]
                except Exception:
                    continue
    profiles = []
    drills = []
    for op in operations:
        op_type = getattr(op, "op_type", "")
        params = getattr(op, "params", {}) or {}
        if op_type == OpType.ABSPANEN and is_internal_side(params.get("side", 0)):
            points = contours.get(str(params.get("contour_name") or "").strip())
            if points is None:
                path = getattr(op, "path", None) or []
                points = [tuple(p) for p in path if isinstance(p, (list, tuple)) and len(p) >= 2]
            if len(points) >= 2:
                profiles.append(points)
        elif op_type == OpType.DRILL:
            try:
                diameter = float(params.get("diameter", 0.0) or 0.0)
                depth = abs(float(params.get("depth", 0.0) or 0.0))
            except (TypeError, ValueError):
                continue
            if diameter > 0.0 and depth > 0.0:
                drills.append((diameter / 2.0, -depth))
    try:
        tube_r = float(settings.get("xi") or 0.0) / 2.0
    except (TypeError, ValueError):
        tube_r = 0.0
    for idx, op in enumerate(operations):
        if getattr(op, "op_type", "") != OpType.THREAD:
            continue
        params = getattr(op, "params", {}) or {}
        if not is_internal_side(params.get("orientation", 0)):
            continue
        try:
            major = float(params.get("major_diameter", 0.0) or 0.0)
            pitch = float(params.get("pitch", 0.0) or 0.0)
            length = abs(float(params.get("length", 0.0) or 0.0))
            start_z = float(params.get("thread_start_z", 0.0) or 0.0)
        except (TypeError, ValueError):
            continue
        standard = params.get("standard")
        # Kerndurchmesser D1 = D - 1,0825 P gilt fuer metrische ISO-Gewinde;
        # ohne bekanntes Profil keine Aussage.
        if major <= 0.0 or pitch <= 0.0 or length <= 0.0 or not (
            isinstance(standard, dict) and str(standard.get("profile") or "").lower() == "metric"
        ):
            continue
        end_z = start_z + (1.0 if is_left_hand(params.get("hand", 0)) else -1.0) * length
        lo, hi = sorted((start_z, end_z))
        samples = [lo + 0.05 + (hi - lo - 0.1) * k / 20.0 for k in range(21)]
        bore_r = None
        for z in samples:
            candidates = [tube_r] if tube_r > 0.0 else []
            candidates += [r for r, z_bottom in drills if z >= z_bottom - 1e-6]
            candidates += [r for r in (_profile_radius_at(points, z) for points in profiles) if r is not None]
            if not candidates:
                bore_r = None
                break
            # Engste Stelle ueber die Gewindelaenge: eine Einlauffase am
            # Gewindestart ist gewollt und kein zu grosser Kern.
            value = max(candidates)
            bore_r = value if bore_r is None else min(bore_r, value)
        if bore_r is None:
            continue
        # Dieselbe Kerngeometrie wie Freistich-Zuordnung und Startpruefung.
        minor = thread_core_diameter({"diameter": major}, op)
        if minor is None:
            continue
        tolerance = _minor_tolerance(pitch)
        if 2.0 * bore_r <= minor + tolerance + 1e-6:
            continue
        share = max(0.0, min(1.0, (major - 2.0 * bore_r) / (major - minor)))
        _warn(
            warnings,
            "warning.thread_internal_bore_too_large",
            idx=idx + 1,
            bore=2.0 * bore_r,
            minor=minor,
            tolerance=tolerance,
            share=round(share * 100.0),
        )


def _check_din76_relief_release(operations: List[object], warnings: List[CheckWarning]) -> None:
    """DIN-76-Freistiche: Konflikte, offene Entscheidungen und nicht bewertbare Geometrie schon in der
    Programmpruefung, vor dem Start der NC-Erzeugung - dieselben Regeln und dieselben Meldungstexte wie die Erzeugung,
    die in jedem dieser Faelle ablehnt (keine NC-Freigabe)."""
    numbers = {id(op): index + 1 for index, op in enumerate(operations)}
    try:
        findings = relief_release_findings(operations)
    except (ValueError, TypeError, KeyError):
        return                                   # unvollstaendige Daten: die Erzeugung meldet den Fehler
    for finding in findings:
        problem = finding["problem"]
        _warn(warnings, "warning.relief_not_released", step=numbers.get(id(finding["op"]), 0),
              problem_key=problem["key"], problem_params=dict(problem["params"]))


def validate_program_setup(operations: List[object], settings: Dict[str, object]) -> List[CheckWarning]:
    warnings: List[CheckWarning] = []
    contour_by_name: Dict[str, object] = {}
    roughed_by_contour: Dict[Tuple[str, bool], List[object]] = {}
    relief_warned: set = set()                  # Gewinde, deren Auslauf E gegen die Ueberdeckung f geprueft ist
    tools = settings.get("tools", {}) if isinstance(settings.get("tools", {}), dict) else {}
    _check_drill_before_internal_machining(operations, warnings, settings)
    _check_duplicate_operations(operations, warnings)
    _check_internal_thread_bore(operations, settings, warnings)
    _check_tool_matches_snapshot(operations, tools, warnings)
    _check_din76_relief_release(operations, warnings)
    _check_groove_reaches_chuck_no_go_zone(operations, tools, settings, warnings)
    for op in operations:
        op_type = getattr(op, "op_type", "")
        params = getattr(op, "params", {}) or {}
        try:
            tool_num = int(float(params.get("tool", 0) or 0))
        except Exception:
            tool_num = 0
        tool = tools.get(tool_num) if tool_num > 0 else None
        # Werkzeug und Bearbeitungsseite prueft der Generator aus Q/D/I/J (bestaetigungspflichtige
        # Werkzeugwarnung `nose_outside_cutting_side`) - keine Vermutung aus dem Kommentartext mehr
        if op_type == "contour":
            name = str(params.get("name") or "").strip()
            if name:
                contour_by_name[name] = op
        if op_type == "thread":
            try:
                pitch = float(params.get("pitch", 0.0) or 0.0)
                length = float(params.get("length", 0.0) or 0.0)
                depth = float(params.get("thread_depth", 0.0) or 0.0)
                start_z = float(params.get("thread_start_z", 0.0) or 0.0)
                left_hand = is_left_hand(params.get("hand", 0))
                end_z = start_z + ((1.0 if left_hand else -1.0) * abs(length))
                za = float(settings.get("za", 0.0) or 0.0)
                zi = float(settings.get("zi", 0.0) or 0.0)
            except Exception:
                pitch, length, depth = 0.0, 0.0, 0.0
                start_z, end_z = 0.0, 0.0
                za, zi = 0.0, 0.0
            if pitch <= 0.0 or length <= 0.0:
                _warn(warnings, "warning.thread_g76_invalid_pitch_length")
            if depth < 0.0:
                _warn(warnings, "warning.thread_g76_negative_depth")
            if abs(start_z - end_z) <= 1e-9:
                _warn(warnings, "warning.thread_start_end_identical")
            z_min = min(zi, za)
            z_max = max(zi, za)
            if start_z < z_min - 1e-9 or start_z > z_max + 1e-9:
                _warn(warnings, "warning.thread_start_outside_stock")
            if end_z < z_min - 1e-9 or end_z > z_max + 1e-9:
                _warn(warnings, "warning.thread_end_outside_stock")
            # Auslauf E gegen die Ueberdeckung f des automatischen DIN-Freistichs: E liegt innerhalb der
            # Gewindelaenge - bei E > f endet das volle Gewinde vor dem Freistich. Funktionshinweis, keine Kollision;
            # E und Freistich bleiben unveraendert.
            # (die Ueberdeckung f ist erst mit der zugeordneten Kontur bekannt - Pruefung unten bei den Abspan-Steps)
            if tool is not None:
                # Schneidenlage: G76 beschreibt die Bahn des Steuerpunkts; LES rechnet die Gewindetiefe fuer die
                # Schneidenspitze als Steuerpunkt. Liegt die Schneide laut Q/D tiefer (z. B. Q9: Mittelpunkt), schneidet
                # sie um diesen Betrag tiefer
                nose_radius, nose_q = tool_nose({"tools": tools}, tool_num)
                if nose_radius > 1e-3 and nose_q in range(1, 10):
                    toward = 1.0 if is_internal_side(params.get("orientation", 0)) else -1.0
                    extra = toward * nose_center_offset(nose_radius, nose_q)[0] + nose_radius
                    if extra > 1e-3:
                        _warn(warnings, "warning.thread_tool_tip_below_control", tool_num=tool_num, q=nose_q,
                              radius=f"{nose_radius:.3f}", extra=f"{extra:.3f}")
            standard = params.get("standard")
            if isinstance(standard, dict):
                # "standard" (Preset-Metadaten, z. B. label_key
                # "m30x3_5") und das tatsaechlich fuer die G76-Erzeugung
                # verwendete "pitch"/"major_diameter" koennen auseinanderlaufen,
                # wenn ein Preset gewaehlt und danach manuell ueberschrieben
                # wurde (oder die Preset-Anwendung nicht alle Felder aktualisiert
                # hat). Kommentar/Vorschau und G-Code muessen aus denselben
                # Werten stammen - eine Abweichung wird hier nur gemeldet, nicht
                # automatisch aufgeloest (unklar, welcher Wert der gewollte ist).
                std_pitch = standard.get("pitch")
                if std_pitch not in (None, "") and abs(float(std_pitch) - pitch) > 1e-6:
                    label = str(standard.get("label") or standard.get("label_key") or "").strip()
                    _warn(
                        warnings,
                        "warning.thread_preset_pitch_mismatch",
                        label=label,
                        preset_value=float(std_pitch),
                        actual_value=pitch,
                    )
                std_major = standard.get("major")
                major_diameter = float(params.get("major_diameter", 0.0) or 0.0)
                if std_major not in (None, "") and abs(float(std_major) - major_diameter) > 1e-6:
                    label = str(standard.get("label") or standard.get("label_key") or "").strip()
                    _warn(
                        warnings,
                        "warning.thread_preset_major_mismatch",
                        label=label,
                        preset_value=float(std_major),
                        actual_value=major_diameter,
                    )
                expected = thread_preset_values(standard)
                if expected is not None:
                    field_keys = (
                        "thread_depth", "first_depth", "peak_offset", "retract_r",
                        "infeed_q", "spring_passes", "e", "l",
                    )
                    conflicts = []
                    for field_key in field_keys:
                        if field_key not in params or params.get(field_key) in (None, ""):
                            continue
                        try:
                            actual = float(params[field_key])
                        except (TypeError, ValueError):
                            continue
                        target = expected[field_key]
                        # Presets liefern ungerundete Werte
                        # (z. B. 2,5 * 0,6134 = 1,5335), die Eingabefelder
                        # halten 3 Nachkommastellen. Ein per Button
                        # uebernommenes Preset darf nicht als Konflikt gelten.
                        if abs(actual - target) > 0.0005 + 1e-9:
                            conflicts.append({"field_key": field_key, "actual": actual, "target": target})
                    if conflicts:
                        label = str(standard.get("label") or standard.get("label_key") or "").strip()
                        _warn(
                            warnings,
                            "warning.thread_preset_field_conflicts",
                            label=label,
                            conflicts=conflicts,
                        )
        if op_type != "abspanen":
            continue
        contour_name = str(params.get("contour_name") or "").strip()
        contour_op = contour_by_name.get(contour_name)
        if contour_op is None:
            # Eine ABSPANEN-Operation verweist
            # per contour_name auf eine CONTOUR-Operation. Wird diese Kontur
            # spaeter geloescht (oder umbenannt), blieb das bisher hier
            # STUMM - erst bei "Programm erzeugen"/"Speichern" kam ein
            # harter ValueError ("Kontur X fehlt oder ist leer"). Diese
            # Funktion liefert aber genau die Warnungen, die schon waehrend
            # der Bearbeitung in Vorschau/Programmkopf angezeigt werden -
            # der Nutzer sollte den kaputten Verweis SOFORT sehen, nicht
            # erst beim naechsten Speicherversuch.
            if contour_name:
                _warn(warnings, "warning.dangling_contour_reference", contour_name=contour_name)
            continue
        contour_params = getattr(contour_op, "params", {}) or {}
        segments = contour_params.get("segments") or []
        relief_mode = normalize_relief_mode(params.get("undercut_mode"))
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            feature = resolve_din_relief((seg.get("feature") if isinstance(seg.get("feature"), dict) else seg))
            if str(feature.get("feature_type") or "").strip().lower() == "din_relief":
                if not str(feature.get("thread_size") or "").strip():
                    _warn(warnings, "warning.din_relief_missing_thread_size")
                if "internal" not in feature and "side" not in feature:
                    _warn(warnings, "warning.din_relief_missing_side")
        if relief_mode == "separate" and not params.get("undercut_tool") and not params.get("tool"):
            _warn(warnings, "warning.relief_separate_no_tool")
        for settings_key in ("xt", "zt", "xra", "xri", "zra", "zri"):
            if settings.get(settings_key) in (None, ""):
                _warn(warnings, "warning.retract_plane_not_set", axis_key=settings_key.upper())
        # Hinterschnitte, die das Schruppwerkzeug nicht erreicht und stehen
        # laesst - schon beim Schrupp-Step melden; beim
        # Schlicht-Step vorab, was die Erzeugung ablehnen wird. Gleiche
        # Klassifikation wie die Erzeugung; Gewindefreistiche wie dort.
        try:
            from .gcode_roughing import (finish_undercut_warnings, finished_target_for_operation,
                                         roughed_target_for_operation, standing_undercut_warnings)
            internal = is_internal_side(params.get("side", 0))
            reliefs = []
            for thread_op in operations:
                if getattr(thread_op, "op_type", "") not in ("thread", "relief"):
                    continue
                feature = relief_source_spec(thread_op)
                if feature is None or bool(feature.get("internal")) != internal:
                    continue
                selected = thread_relief_for_contour(contour_params, feature, thread_op)
                if selected is not None:
                    reliefs.append(selected)
                    # Auslauf E gegen die Ueberdeckung f des Freistichs (Gewindezone im Freistichbereich): bei E > f
                    # endet das volle Gewinde vor dem Freistich - Funktionshinweis, keine Kollision
                    if id(thread_op) not in relief_warned and selected.get("thread_overlap") is not None:
                        relief_warned.add(id(thread_op))
                        t_params = getattr(thread_op, "params", {}) or {}
                        e_val, entry_taper, exit_taper = thread_taper(t_params)
                        overlap = float(selected["thread_overlap"])
                        if exit_taper and e_val > overlap + 1e-9:
                            full = abs(float(t_params.get("length", 0.0) or 0.0)) - e_val * (int(entry_taper) + 1)
                            _warn(warnings, "warning.thread_lead_out_exceeds_relief_overlap", e=f"{e_val:.3f}",
                                  f=f"{overlap:.3f}", shortfall=f"{e_val - overlap:.3f}", full_length=f"{full:.3f}")
            variant_params = dict(contour_params)
            if reliefs:
                variant_params["auto_thread_reliefs"] = reliefs
            key = (contour_name, internal)
            target, _regions = roughed_target_for_operation(params, variant_params, tools)
            if target is not None:
                roughed_by_contour.setdefault(key, []).append(target)
            warnings.extend(standing_undercut_warnings(params, variant_params, tools))
            for warning in finish_undercut_warnings(params, variant_params, tools, roughed_by_contour.get(key, [])):
                _warn(warnings, warning["key"], **warning["params"])
            finished = finished_target_for_operation(params, variant_params)
            if finished is not None:
                roughed_by_contour.setdefault(key, []).append(finished)
        except (ValueError, TypeError, KeyError):
            pass  # unvollstaendige Daten: die Erzeugung meldet den Fehler
    return warnings
