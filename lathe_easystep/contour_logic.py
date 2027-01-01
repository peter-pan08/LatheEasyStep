from __future__ import annotations

import math
import re
from dataclasses import replace
from typing import Any, Dict, List, Optional, Tuple

from .contour_features import primitive_to_points, segment_feature
from .din76_undercut import Din76Error
from .gcode_utils import LocalizedValueError
from .nc_arc import primitive_arc_problem
from .presets.din_relief_presets import preset_thread_size
from .undercut_feature import basic_profile, din76_feature
from .undercut_fit import FitConflict, fit_din76, fit_thread_relief


def _is_internal(value: object) -> bool:
    return str(value or "").strip().lower() in ("1", "inside", "internal", "innen", "id")


def _is_left_hand(value: object) -> bool:
    return str(value or "").strip().lower() in ("1", "left", "links", "lh")


# Gewindefreistich: der Anwender waehlt nur Kein / Normal / Kurz; die DIN-76-Form (aussen A/B, innen C/D) und
# die ganze Geometrie kommen aus `undercut_feature.din76_feature` - es gibt keine zweite Freistichberechnung.
RELIEF_OFF = "off"
RELIEF_NORMAL = "normal"
RELIEF_SHORT = "short"
RELIEF_UNDECIDED = "undecided"          # altes Projekt mit unbekannter Einstellung: Anwender muss waehlen, NC gesperrt
SURFACE_NOMINAL_MODE = "nominal"
SURFACE_ACTUAL_MODE = "actual"
_RELIEF_OFF_VALUES = ("", "off", "aus", "none", "kein", "0", "false")
_RELIEF_LEGACY_ON = ("suggest", "suggest_din_relief", "auto", "automatic")      # bis Format 5: immer die Normalform


def normalize_thread_relief_mode(value: object) -> str:
    """Einzige Abbildung der gespeicherten/angezeigten Freistichwahl auf off/normal/short/undecided. Die alten Werte
    ("suggest", "suggest_din_relief", "auto", "automatic") waren die Normalform (die kurze Form wurde nur ersatzweise
    gewaehlt); alles Unbekannte ist `undecided` und wird nie geraten."""
    if value is None or isinstance(value, bool):
        return RELIEF_OFF if not value else RELIEF_UNDECIDED
    text = str(value).strip().lower()
    if text in _RELIEF_OFF_VALUES:
        return RELIEF_OFF
    if text in (RELIEF_NORMAL, "standard", "normal"):
        return RELIEF_NORMAL
    if text in (RELIEF_SHORT, "kurz"):
        return RELIEF_SHORT
    if text in _RELIEF_LEGACY_ON:
        return RELIEF_NORMAL
    return RELIEF_UNDECIDED


def normalize_relief_surface(value: object) -> str:
    return SURFACE_ACTUAL_MODE if str(value or "").strip().lower() in ("actual", "bore", "ist") else SURFACE_NOMINAL_MODE


def _thread_is_metric(thread_params: Dict[str, object]) -> bool:
    standard = thread_params.get("standard")
    profile = str(standard.get("profile") or "metric").strip().lower() if isinstance(standard, dict) else "metric"
    return profile != "tr"


def relief_source_spec(op: object) -> Dict[str, object] | None:
    """Freistich-Vorlage eines Steps (Gewinde; spaeter auch der Reiter "Freistich") oder None."""
    op_type = getattr(op, "op_type", "")
    params = getattr(op, "params", None) or {}
    if op_type == "thread":
        return thread_relief_spec(params)
    if op_type == "relief":
        return relief_op_spec(params)
    return None


def thread_bore_range(diameter: float, pitch: float) -> Tuple[float, float] | None:
    """Zulaessige reale Bohrung eines Innengewindes: D1 (ISO 724, Nennmass) bis D1 + TD1 (6H, `_MINOR_TOL_6H`, ISO 965-1
    - die im Projekt bereits verwendete Tabelle; Steigungen unter 0,5 mm stehen dort nicht). None, wenn nicht belegbar."""
    if pitch < _MINOR_TOL_6H[0][0] - 1e-9:
        return None
    d1 = basic_profile(diameter, pitch).minor_internal
    return d1, d1 + _minor_tol(pitch)


def thread_relief_spec(thread_params: Dict[str, object]) -> Dict[str, object] | None:
    """Freistich-Vorlage eines Gewinde-Steps (None bei "Kein Freistich"). Die Vorlage tragt Form, Masse und die Lage von
    Gewindestart und -ende; die STIRN (Schulter) steht erst fest, wenn eine Kontur zugeordnet ist
    (`thread_relief_for_contour`) - das G76-Ende bleibt die Eingabe des Anwenders und wird nie aus Normmassen abgeleitet.
    `entry_z`/`exit_z` sind hier nur der erwartete Bereich ab dem Gewindeende (fuer Meldungen)."""
    mode = normalize_thread_relief_mode(thread_params.get("relief_mode", RELIEF_OFF))
    if mode in (RELIEF_OFF, RELIEF_UNDECIDED):
        return None
    try:
        diameter = float(thread_params.get("major_diameter", 0.0) or 0.0)
        pitch = float(thread_params.get("pitch", 0.0) or 0.0)
        length = abs(float(thread_params.get("length", 0.0) or 0.0))
        start_z = float(thread_params.get("thread_start_z", 0.0) or 0.0)
    except (TypeError, ValueError) as exc:
        raise ValueError("Automatischer DIN-Freistich: Gewindedaten sind ungueltig.") from exc
    if not _thread_is_metric(thread_params):
        raise LocalizedValueError("message.relief.profile_unsupported")
    internal = _is_internal(thread_params.get("orientation", 0))
    short = mode == RELIEF_SHORT
    travel = 1.0 if _is_left_hand(thread_params.get("hand", 0)) else -1.0
    end_z = start_z + travel * length
    try:
        probe = din76_feature(diameter, pitch, internal=internal, short=short, face_z=end_z, direction=-travel)
    except Din76Error as exc:
        raise LocalizedValueError("message.relief.invalid", detail=str(exc)) from exc
    extent = abs(probe.z_extent[1] - probe.face_z)
    return {
        "feature_type": "din_relief",
        "source": "thread_auto",
        "mode": mode,
        "thread_size": f"M{diameter:g}x{pitch:g}",
        "norm": f"DIN 76-1 {probe.form}",
        "form": probe.form,
        "internal": internal,
        "short": short,
        "diameter": diameter,
        "pitch": pitch,
        "width": extent,
        "depth": abs(diameter - probe.undercut.dg) / 2.0,
        "variant": "short" if short else "standard",
        "surface": normalize_relief_surface(thread_params.get("relief_surface")),
        "thread_overlap": None,
        "entry_z": end_z,
        "exit_z": end_z + travel * extent,
        "_thread_start_z": start_z,
        "_thread_end_z": end_z,
        "_travel": travel,
        "_pitch": pitch,
    }


def _relief_direction(value: object) -> float:
    """Richtung Stirn -> Gewinde des Reiters "Freistich": "plus" (Gewinde bei groesserem Z) / "minus"; Zahlen -1/+1."""
    text = str(value if value is not None else "plus").strip().lower()
    return -1.0 if text in ("minus", "-", "-1", "-1.0") else 1.0


def _relief_template(diameter: float, pitch: float, internal: bool, short: bool, face_z: float, way: float,
                     bore: float, mode: str, source: str) -> Dict[str, object]:
    """Vorlage eines frei platzierten Freistichs (Reiter "Freistich" und Konturmerkmal): Stirn `face_z`, `way` = Richtung
    Stirn -> Gewinde, alle Normmasse aus `din76_feature`. `bore` > 0 waehlt ausdruecklich die tatsaechliche Bohrung (nur
    innen) statt des Normmasses D1."""
    try:
        probe = din76_feature(diameter, pitch, internal=internal, short=short, face_z=face_z, direction=way,
                              bore_diameter=bore if bore > 0.0 else None)
    except Din76Error as exc:
        raise LocalizedValueError("message.relief.invalid", detail=str(exc)) from exc
    extent = abs(probe.z_extent[1] - probe.face_z)
    return {
        "feature_type": "din_relief",
        "source": "thread_auto",
        "_source": "relief",
        "_origin": source,
        "mode": mode,
        "thread_size": f"M{diameter:g}x{pitch:g}",
        "norm": f"DIN 76-1 {probe.form}",
        "form": probe.form,
        "internal": internal,
        "short": short,
        "diameter": diameter,
        "pitch": pitch,
        "width": extent,
        "depth": abs(diameter - probe.undercut.dg) / 2.0,
        "variant": "short" if short else "standard",
        "surface": SURFACE_ACTUAL_MODE if bore > 0.0 else SURFACE_NOMINAL_MODE,
        "bore_diameter": bore if bore > 0.0 else None,
        "face_z": face_z,
        "_direction": way,
        "thread_overlap": None,
        "entry_z": probe.z_extent[1],
        "exit_z": face_z,
        "_pitch": pitch,
    }


def relief_op_spec(params: Dict[str, object]) -> Dict[str, object] | None:
    """Freistich-Vorlage des Reiters "Freistich": wie beim Gewinde nur Normal / Kurz, alle Normmasse aus
    `din76_feature`. Die Stirn (Schulter) ist hier eine Eingabe (`face_z`), die Richtung Stirn -> Gewinde ebenso;
    die Zuordnung zur Kontur und die Bauraumpruefung sind dieselben wie beim Gewindereiter. `bore_diameter` > 0 waehlt
    ausdruecklich die tatsaechliche Bohrung (nur innen) statt des Normmasses D1; 0 = Normmass."""
    mode = normalize_thread_relief_mode(params.get("relief_mode", RELIEF_NORMAL))
    if mode in (RELIEF_OFF, RELIEF_UNDECIDED):
        return None
    try:
        diameter = float(params.get("major_diameter", 0.0) or 0.0)
        pitch = float(params.get("pitch", 0.0) or 0.0)
        face_z = float(params.get("face_z", 0.0) or 0.0)
        bore = float(params.get("bore_diameter", 0.0) or 0.0)
    except (TypeError, ValueError) as exc:
        raise ValueError("Freistich: Eingabedaten sind ungueltig.") from exc
    return _relief_template(diameter, pitch, _is_internal(params.get("orientation", 0)), mode == RELIEF_SHORT, face_z,
                            _relief_direction(params.get("direction")), bore, mode, "relief")


_THREAD_SIZE = re.compile(r"^M(\d+(?:\.\d+)?)(?:X(\d+(?:\.\d+)?))?$")


def thread_size_values(size: object) -> Tuple[float, float] | None:
    """(Nenndurchmesser, Steigung) aus "M12" (Regelgewinde der DIN-76-Tabelle) bzw. "M12x1.25"; sonst None."""
    text = str(size or "").strip().upper().replace(",", ".")
    match = _THREAD_SIZE.match(text)
    if match is None:
        return None
    if match.group(2):
        return float(match.group(1)), float(match.group(2))
    return preset_thread_size(text)


def contour_relief_mode(feature: Dict[str, object]) -> str:
    """Form des Kontur-Freistichs: Kein / Normal / Kurz. Ohne gespeicherte Wahl (aelteres Programm, nie entschieden)
    ist sie "undecided" - LES nimmt keine Form an."""
    raw = feature.get("relief_mode")
    return RELIEF_UNDECIDED if raw in (None, "") else normalize_thread_relief_mode(raw)


def contour_relief_spec(feature: Dict[str, object], p_prev: Tuple[float, float], p_anchor: Tuple[float, float],
                        anchor: str) -> Tuple[Dict[str, object] | None, Dict[str, object] | None]:
    """(Vorlage, Problem) eines manuellen Konturmerkmals `din_relief` am Segment p_prev -> p_anchor. Das Segment ist die
    Gewindeoberflaeche; die Stirn liegt an seinem Ende (`anchor` "end") bzw. Anfang ("start"), der Freistich reicht
    von dort ueber das Segment zurueck. Die Geometrie kommt ausschliesslich aus `din76_feature`; ob die Kontur dort eine
    Schulter hat und der Platz reicht, prueft `undercut_fit` an der Werkstueckkontur. Problem = `{"key", "params"}`
    (Entscheidung noetig bzw. Eingabe unvollstaendig); Vorlage None und Problem None = Merkmal ausgeschaltet."""
    size = str(feature.get("thread_size") or "")
    base = {"size": size}
    mode = contour_relief_mode(feature)
    if mode == RELIEF_OFF:
        return None, None
    if mode == RELIEF_UNDECIDED:
        return None, {"key": "message.relief.contour_undecided", "params": base}
    values = thread_size_values(size)
    if values is None:
        return None, {"key": "message.relief.contour_size", "params": base}
    dz = float(p_anchor[1]) - float(p_prev[1])
    if abs(dz) <= 1e-9 or abs(float(p_anchor[0]) - float(p_prev[0])) > 1e-9:
        return None, {"key": "message.relief.contour_segment", "params": base}
    travel = 1.0 if dz > 0.0 else -1.0
    if anchor == "start":
        face_z, way = float(p_prev[1]), travel
    else:
        face_z, way = float(p_anchor[1]), -travel
    internal = bool(feature.get("internal")) or str(feature.get("side") or "").strip().lower() in ("innen", "internal", "inner")
    try:
        bore = float(feature.get("bore_diameter") or 0.0) if internal else 0.0
    except (TypeError, ValueError):
        return None, {"key": "message.relief.contour_size", "params": base}
    spec = _relief_template(values[0], values[1], internal, mode == RELIEF_SHORT, face_z, way, bore, mode, "contour")
    spec["thread_size"] = size.strip().upper()
    return spec, None


def thread_core_diameter(feature: Dict[str, object], thread_op: object) -> float | None:
    """Kerndurchmesser des Gewindes. Bei Innengewinde liegt die Kontur
    (Bohrung) auf diesem Mass, nicht auf dem Nenndurchmesser. Metrisch ist
    D1 = D - 1,0825*P (ISO-Norm, wie checks.py); die LES-Groesse
    `thread_depth` ist die doppelte radiale Schnitttiefe (G76 K) und darf
    nicht direkt halbiert werden. Trapezgewinde: D - 2*(0,5*P). None, wenn
    unbekannt."""
    params = getattr(thread_op, "params", None) or {}
    try:
        pitch = float(params.get("pitch", 0.0) or 0.0)
    except (TypeError, ValueError):
        return None
    if pitch <= 0.0:
        return None
    profile = "metric"
    standard = params.get("standard")
    if isinstance(standard, dict):
        profile = str(standard.get("profile") or "metric").strip().lower()
    try:
        diameter = float(feature["diameter"])
    except (KeyError, TypeError, ValueError):
        return None
    if profile != "tr":
        try:
            return basic_profile(diameter, pitch).minor_internal      # ISO 724: D1 = D - 5/4 H
        except Din76Error:
            return None
    return diameter - 2.0 * 0.5 * pitch                                # Trapez: D - P (radial P/2)


# ISO 965-1, Toleranzgrad 6 (6H): Toleranz des Kerndurchmessers von
# Innengewinden je Steigung (mm) - wie checks.py._ISO965_TD1_GRADE6.
_MINOR_TOL_6H = (
    (0.5, 0.140), (0.6, 0.160), (0.7, 0.180), (0.75, 0.190), (0.8, 0.200), (1.0, 0.236),
    (1.25, 0.265), (1.5, 0.300), (1.75, 0.335), (2.0, 0.375), (2.5, 0.450), (3.0, 0.500),
    (3.5, 0.560), (4.0, 0.600), (4.5, 0.670), (5.0, 0.710), (5.5, 0.750), (6.0, 0.800),
)


def _minor_tol(pitch: float) -> float:
    best = _MINOR_TOL_6H[0][1]
    for step, tol in _MINOR_TOL_6H:
        if pitch + 1e-9 >= step:
            best = tol
    return best


# Kantenarten "Fase": seit Format 5 gleiche Schenkel in Werkstueckmass; `CHAMFER_LEGACY` ist die Fase
# aus aelteren Programmen (Mass in Durchmesserkoordinaten), beim Laden migriert (storage._migrate_v4_to_v5).
CHAMFER_KINDS = ("chamfer", "fase")
CHAMFER_LEGACY = "chamfer_legacy"


def normalize_arc_side(value: object | None) -> str:
    text = str(value or "").strip().lower()
    if text in ("innen", "inner", "inside"):
        return "inner"
    if text in ("aussen", "außen", "outer", "outside"):
        return "outer"
    return "auto"


def build_contour_path(params) -> list:
    variants = build_contour_variants(params)
    return variants["finish_primitives"]


def _bind(feature: Dict[str, object], result) -> Dict[str, object]:
    """Gebundene Vorlage aus einem freigegebenen Pruefergebnis: Stirn, Flankenende, Ueberdeckung und die Parameter,
    mit denen `_splice_thread_relief` dieselbe DIN-Kontur neu aufbaut."""
    f = result.feature
    bound = dict(feature)
    bound.update({
        "face_z": f.face_z, "entry_z": f.z_extent[1], "exit_z": f.face_z, "thread_overlap": result.thread_overlap_mm,
        "relief_needed": result.relief_needed, "form": f.form,
        "_din76": {"diameter": f.diameter, "pitch": f.pitch, "internal": f.internal, "short": f.short,
                   "face_z": f.face_z, "direction": f.direction,
                   "bore_diameter": f.surface_used if f.surface_source == "actual" else None},
        "_source_feature_id": id(feature),
    })
    return bound


def thread_relief_binding(params: Dict[str, object], feature: Dict[str, object], thread_op: object):
    """Ordnet die Freistich-Vorlage einer Kontur zu: (gebundene Vorlage oder None, `FitResult`). Gewinde: die Stirn ist
    die erste echte Schulter der Werkstueckkontur ab dem Gewindeende in Gewindrichtung (`undercut_fit.fit_thread_relief`);
    Reiter "Freistich": die Stirn ist die Eingabe (`fit_din76`). Die gebundene Vorlage kommt nur bei passender, fahrbarer
    Geometrie (oder wenn das Werkstueck dort schon tiefer ist - `relief_needed` False). Jede andere Lage liefert das
    Pruefergebnis mit Konflikten bzw. Vorschlaegen, nie eine angepasste Geometrie. Ohne Kontur: (None, None)."""
    probe = {key: value for key, value in dict(params or {}).items() if key != "auto_thread_reliefs"}
    variants = build_contour_variants(probe)
    contour = variants["workpiece_primitives"]            # Werkstueckkontur ohne jeden Freistich
    if not contour:
        return None, None
    internal = bool(feature.get("internal"))
    diameter, pitch = float(feature["diameter"]), float(feature["pitch"])
    bore_range = thread_bore_range(diameter, pitch) if internal else None
    if feature.get("_source") == "relief":
        try:
            result = fit_din76(contour, diameter=diameter, pitch=pitch, internal=internal, short=bool(feature.get("short")),
                               face_z=float(feature["face_z"]), direction=float(feature["_direction"]),
                               bore_diameter=feature.get("bore_diameter"), bore_range=bore_range)
        except Din76Error as exc:
            raise LocalizedValueError("message.relief.invalid", detail=str(exc)) from exc
        return (_bind(feature, result) if result.releasable else None), result
    thread = (float(feature["_thread_start_z"]), float(feature["_thread_end_z"]))
    common = dict(diameter=diameter, pitch=pitch, internal=internal, short=bool(feature.get("short")), thread=thread)
    bore = None
    if internal and feature.get("surface") == SURFACE_ACTUAL_MODE:
        # Der Anwender hat die reale Bohrung als Oberflaeche gewaehlt: gemessen an der Kontur, Toleranzbereich 6H
        first = fit_thread_relief(contour, with_candidates=False, **common)
        offset = next((c for c in first.conflicts if c.kind == "surface_offset"), None)
        bore = offset.detail["contour_surface"] if offset is not None else first.contour_surface
    try:
        result = fit_thread_relief(contour, bore_diameter=bore, bore_range=bore_range, with_candidates=True, **common)
    except Din76Error:
        # gewaehlte tatsaechliche Bohrung ausserhalb des Gewindes (<= 0 oder >= Nenn-Ø): nicht verwendbar. Der Befund gegen
        # das Normmass bleibt (ohne Vorschlag), meldet aber die tatsaechliche Ursache: Bohrung ausserhalb des zulaessigen
        # Bereichs - nicht mehr "Oberflaechenversatz", der die ohnehin gewaehlte Bohrung erneut empfahl
        return None, _bore_outside_window(fit_thread_relief(contour, with_candidates=False, **common), bore, bore_range)
    return (_bind(feature, result) if result.releasable else None), result


def _bore_outside_window(result, bore, bore_range):
    """Ersetzt den Oberflaechenversatz-Befund durch `bore_out_of_range`, wenn die gewaehlte tatsaechliche Bohrung ausserhalb
    des Gewindes liegt (kein Din76Error-faehiger Wert). Alles andere bleibt unveraendert."""
    if bore is None or bore_range is None:
        return result
    offset = next((c for c in result.conflicts if c.kind == "surface_offset"), None)
    if offset is None:
        return result
    lo, hi = float(bore_range[0]), float(bore_range[1])
    amount = (lo - bore) if bore < lo else (bore - hi)
    moved = FitConflict("bore_out_of_range", offset.z_from, offset.z_to, (float(bore), offset.position[1]),
                        offset.elements, max(0.0, amount),
                        detail={"bore_diameter": float(bore), "range_min": lo, "range_max": hi})
    return replace(result, conflicts=tuple(moved if c is offset else c for c in result.conflicts))


def contour_relief_problems(params: Dict[str, object]) -> List[Dict[str, object]]:
    """Alle nicht freigegebenen manuellen Freistich-Merkmale einer Kontur: `{"index", "feature", "key", "params"}` je
    Merkmal mit offener Entscheidung, unvollstaendiger Eingabe, Konflikt oder nicht bewertbarer Geometrie. Leer = alle
    freigegeben (oder keine vorhanden). Einzige Quelle fuer Erzeugung (Sperre) und Programmpruefung (Meldung)."""
    if not (params or {}).get("segments"):
        return []
    found = []
    for entry in build_contour_variants(params)["contour_relief_checks"]:
        problem = entry.get("problem")
        if problem is not None:
            found.append({"index": entry["index"], "feature": entry["feature"], "key": problem["key"],
                          "params": dict(problem["params"])})
    return found


_FIT_RANK = {"CONFLICT": 3, "OK": 2, "UNVERIFIABLE": 1}


def relief_fit_rank(fit) -> int:
    """Welches Pruefergebnis eines nicht zugeordneten Freistichs gemeldet wird: eines mit gefundener Schulter (Konflikt
    oder nicht fahrbar) vor einem ohne Schulter, das zu einer fremden Kontur gehoert (`no_shoulder_found`)."""
    if fit is None:
        return 0
    if fit.status == "UNVERIFIABLE" and fit.unverifiable == ("no_shoulder_found",):
        return 1
    return _FIT_RANK.get(fit.status, 1) + 1


def relief_unassigned_problem(feature: Dict[str, object], thread_op: object) -> Dict[str, object]:
    """Meldung fuer einen Freistich, der zu keiner Kontur passt (seitenrichtig: innen liegt die Bohrung auf dem Kern-Ø,
    nicht auf dem Nenn-Ø) - Schluessel und Werte, ID-only."""
    z_from, z_to = sorted((float(feature["entry_z"]), float(feature["exit_z"])), reverse=True)
    size, diameter = str(feature["thread_size"]), float(feature["diameter"])
    if feature.get("_source") == "relief":
        key = "message.relief.unassigned_internal" if feature.get("internal") else "message.relief.unassigned_external"
        return {"key": key, "params": dict(size=size, diameter=diameter, z_from=z_from, z_to=z_to)}
    if feature.get("internal"):
        core = thread_core_diameter(feature, thread_op)
        return {"key": "message.thread.din_relief_unassigned_internal",
                "params": dict(size=size, core=round(core or 0.0, 3), diameter=diameter, z_from=z_from, z_to=z_to)}
    return {"key": "message.thread.din_relief_unassigned_external",
            "params": dict(size=size, diameter=diameter, z_from=z_from, z_to=z_to)}


def relief_release_findings(operations: List[object]) -> List[Dict[str, object]]:
    """Alle DIN-76-Freistiche eines Programms, die NICHT freigegeben sind - dieselben Regeln wie die Erzeugung
    (Zuordnung, `thread_relief_binding`), aber ohne G-Code und ohne Ausnahme: `{"op", "problem": {"key","params"}}`.
    Quellen: Gewinde mit offener Wahl, Gewinde/Reiter "Freistich" ohne passende Kontur oder mit Konflikt/nicht bewertbarer
    Geometrie, manuelle Konturmerkmale. Leer = nichts offen. Fuer die Programmpruefung vor der NC-Erzeugung."""
    findings: List[Dict[str, object]] = []
    contours: Dict[str, object] = {}
    for op in operations:
        if getattr(op, "op_type", "") != "contour":
            continue
        params = getattr(op, "params", {}) or {}
        name = str(params.get("name") or "").strip()
        if name and params.get("segments"):
            contours.setdefault(name, op)
        for problem in contour_relief_problems(params):
            findings.append({"op": op, "problem": {"key": problem["key"], "params": problem["params"]}})
    users = [(op, str(getattr(op, "params", {}).get("contour_name") or "").strip())
             for op in operations if getattr(op, "op_type", "") == "abspanen"]
    for op in operations:
        params = getattr(op, "params", {}) or {}
        if getattr(op, "op_type", "") == "thread" and normalize_thread_relief_mode(
                params.get("relief_mode", "off")) == RELIEF_UNDECIDED:
            findings.append({"op": op, "problem": {"key": "message.relief.undecided", "params": {}}})
            continue
        try:
            feature = relief_source_spec(op)
        except LocalizedValueError as exc:
            findings.append({"op": op, "problem": {"key": exc.key, "params": dict(exc.params)}})
            continue
        except ValueError:
            continue
        if feature is None:
            continue
        assigned, best, failure = False, None, None
        for user, contour_name in users:
            contour_op = contours.get(contour_name)
            if contour_op is None:
                continue
            side_internal = _is_internal((getattr(user, "params", {}) or {}).get("side", 0))
            if side_internal != bool(feature.get("internal")):
                continue
            try:
                selected, fit = thread_relief_binding(contour_op.params, feature, op)
            except LocalizedValueError as exc:
                failure = {"key": exc.key, "params": dict(exc.params)}
                continue
            if selected is not None:
                assigned = True
                break
            if relief_fit_rank(fit) > relief_fit_rank(best):
                best = fit
        if assigned:
            continue
        problem = failure or (relief_problem(feature, best) if best is not None else None)
        findings.append({"op": op, "problem": problem or relief_unassigned_problem(feature, op)})
    return findings


def thread_relief_for_contour(params: Dict[str, object], feature: Dict[str, object],
                              thread_op: object) -> Dict[str, object] | None:
    """Einzige Zuordnungsregel Gewindefreistich -> Kontur fuer Erzeugung, Vorschau und Programmpruefung: die gebundene
    Vorlage (`thread_relief_binding`) oder None. Es gibt keinen Ersatz-Anker und keine stille Formumschaltung mehr."""
    return thread_relief_binding(params, feature, thread_op)[0]


_PROBLEM_NUMBERS = ("z_from", "z_to", "x", "z", "amount", "available", "required", "missing")


def relief_problem(feature: Dict[str, object], result) -> Dict[str, object] | None:
    """Maschinenlesbare Beschreibung, warum ein Freistich nicht freigegeben ist: `{"key", "params"}` fuer eine
    `LocalizedValueError` (ID-only; Werte in mm aus der geprueften Geometrie) oder None, wenn er freigegeben ist.
    Reihenfolge: nicht bewertbar, Konflikt (der erste), nicht automatisch fahrbar."""
    if result is None or result.releasable:
        return None
    base: Dict[str, object] = {"size": str(feature.get("thread_size", "")), "form": result.feature.form}
    base.update({name: 0.0 for name in _PROBLEM_NUMBERS})
    base.update(required=float(result.required_mm or 0.0), available=float(result.available_mm or 0.0),
                missing=float(result.missing_mm or 0.0))
    if result.status == "UNVERIFIABLE":
        return {"key": f"message.relief.unverifiable.{result.unverifiable[0]}", "params": base}
    if result.conflicts:
        c = result.conflicts[0]
        base.update(z_from=c.z_from, z_to=c.z_to, x=c.position[0], z=c.position[1], amount=c.amount_mm)
        if c.available_mm is not None:
            base.update(available=float(c.available_mm), required=float(c.required_mm or 0.0),
                        missing=float(c.missing_mm or 0.0))
        if c.kind == "bore_out_of_range" and c.detail:
            base.update(x=float(c.detail["bore_diameter"]))
        return {"key": f"message.relief.conflict.{c.kind}", "params": base}
    e = result.existing[0] if result.existing else None
    if e is not None:
        base.update(z_from=e.z_from, z_to=e.z_to, x=e.position[0], z=e.position[1], amount=e.depth_mm,
                    missing=e.removal_needed_mm)
    return {"key": f"message.relief.blocked.{result.nc_blockers[0]}", "params": base}


def relief_proposals(result, source: str = "thread") -> List[Dict[str, object]]:
    """Verifizierte Vorschlaege des Pruefmoduls (`FitResult.candidates`), abgebildet auf die Parameter des Steps:
    {"kind", "changes" ({Parameter: Wert}, leer = nur Hinweis), "key", "params", "needs_decision"}. Nichts wird
    uebernommen - das entscheidet der Anwender. Gewindereiter: die Stirn folgt der Kontur, ihr Verschieben waere eine
    Konturaenderung und bleibt ein Hinweis; Reiter "Freistich" (`source` "relief"): Stirn-Z und Bohrung sind Parameter."""
    proposals: List[Dict[str, object]] = []
    for cand in (result.candidates if result is not None else ()):
        changes: Dict[str, object] = {}
        value = 0.0
        if cand.kind == "short_form":
            changes = {"relief_mode": RELIEF_SHORT}
        elif cand.kind in ("lengthen_thread", "shorten_thread") and source == "thread":
            value = round(float(cand.changes["thread_length"]), 3)
            changes = {"length": value}
        elif cand.kind == "actual_bore":
            if source == "thread":
                changes = {"relief_surface": SURFACE_ACTUAL_MODE}
            else:
                value = round(float(cand.changes["bore_diameter"]), 3)
                changes = {"bore_diameter": value}
        elif cand.kind in ("move_face", "move_face_short"):
            value = round(float(cand.changes["face_z"]), 3)
            if source == "relief":
                changes = {"face_z": value}
                if cand.kind == "move_face_short":
                    changes["relief_mode"] = RELIEF_SHORT
        proposals.append({
            "kind": cand.kind, "changes": changes, "key": f"message.relief.proposal.{cand.kind}",
            "params": {"delta": float(cand.delta_mm), "extent": float(cand.resulting["extent_mm"]),
                       "face_z": float(cand.resulting["face_z"]), "flank_end_z": float(cand.resulting["flank_end_z"]),
                       "value": value},
            "needs_decision": tuple(cand.needs_decision)})
    return proposals


def contour_points(params) -> List[Tuple[float, float]]:
    """Absolute Konturpunkte (X als Durchmesser, Z): Startpunkt und je Segment
    der Endpunkt, mit absoluter/inkrementeller Eingabe und leeren Zellen
    (= Wert des Vorgaengers) wie in der Konturerzeugung. Quelle fuer
    build_contour_variants() und die grafische Punktbearbeitung."""
    if isinstance(params, dict):
        segments = params.get("segments") or []
    else:
        segments = params or []

    start_x = 0.0
    start_z = 0.0
    if isinstance(params, dict):
        start_x = float(params.get("start_x", 0.0) or 0.0)
        start_z = float(params.get("start_z", 0.0) or 0.0)

    pts = [(start_x, start_z)]
    last_x = start_x
    last_z = start_z

    coord_mode = 0
    if isinstance(params, dict):
        try:
            coord_mode = int(params.get("coord_mode", 0) or 0)
        except Exception:
            coord_mode = 0

    incremental = coord_mode == 1

    for s in segments:
        if not isinstance(s, dict):
            continue

        def _axis_is_abs(axis: str) -> Optional[bool]:
            k_abs = f"{axis}_abs"
            if k_abs in s:
                try:
                    return bool(s.get(k_abs))
                except Exception:
                    pass
            k_inc = f"{axis}_incremental"
            if k_inc in s:
                try:
                    return not bool(s.get(k_inc))
                except Exception:
                    pass
            k_mode = f"{axis}_mode"
            if k_mode in s:
                v = str(s.get(k_mode) or "").strip().lower()
                if v in ("abs", "absolute"):
                    return True
                if v in ("ink", "inc", "incremental"):
                    return False
            return None

        x_is_abs = _axis_is_abs("x")
        z_is_abs = _axis_is_abs("z")
        if x_is_abs is None:
            x_is_abs = not incremental
        if z_is_abs is None:
            z_is_abs = not incremental

        def _raw_axis(key: str, fallback: float) -> float:
            # Nicht "s.get(key, fallback) or fallback" verwenden: ein
            # gueltiges, bewusst gesetztes Ziel von exakt 0.0 ist in Python
            # falsy und wuerde damit stillschweigend durch den vorherigen
            # Punkt ersetzt (X=0/Z=0 sind z. B. bei Plan-/Zentrierpunkten
            # voellig normale, haeufige Zielwerte).
            raw = s.get(key)
            return float(raw) if raw is not None else float(fallback)

        if s.get("x_empty"):
            x = last_x
        else:
            xv = _raw_axis("x", 0.0 if not x_is_abs else last_x)
            x = xv if x_is_abs else (last_x + xv)

        if s.get("z_empty"):
            z = last_z
        else:
            zv = _raw_axis("z", 0.0 if not z_is_abs else last_z)
            z = zv if z_is_abs else (last_z + zv)

        pts.append((x, z))
        last_x, last_z = x, z

    return pts


def build_contour_variants(params) -> Dict[str, List[Dict[str, object]]]:
    pts = contour_points(params)
    if isinstance(params, dict):
        segments = params.get("segments") or []
    else:
        segments = params or []

    if len(pts) < 2:
        # Fruehere Version
        # gab hier eine blanke Liste zurueck, obwohl jeder andere Rueckgabepfad
        # dieser Funktion ein Dict mit finish_primitives/feature_primitives/...
        # liefert - build_contour_path()s variants["finish_primitives"] warf
        # dadurch einen verwirrenden TypeError statt einer fachlichen
        # Fehlermeldung. Kein Segment (0 Zeilen) ist wie in
        # validate_contour_segments_for_profile() ein ungueltiger, kein
        # legitim leerer Zustand - konsistent damit hier ebenfalls ablehnen,
        # statt eine neue "leere Kontur ist gueltig"-Bedeutung zu erfinden.
        raise ValueError("Kontur: mindestens ein Segment erforderlich, um eine Geometrie zu erzeugen.")

    def _v(a, b):
        return (b[0] - a[0], b[1] - a[1])

    def _norm(v):
        l = math.hypot(v[0], v[1])
        if l <= 1e-12:
            return (0.0, 0.0), 0.0
        return (v[0] / l, v[1] / l), l

    def _perp_ccw(u):
        return (-u[1], u[0])

    def _dot(a, b):
        return a[0] * b[0] + a[1] * b[1]

    def _cross(a, b):
        return a[0] * b[1] - a[1] * b[0]

    prim = []
    reliefs: List[List[Dict[str, object]]] = []
    cur = pts[0]
    # Primitive-Indexbereich [start, end) je Segment - wird gebraucht, um
    # einen Freistich (din_relief) spaeter an der RICHTIGEN Stelle in `prim`
    # einzufuegen, statt ihn immer nur vor/nach der GESAMTEN Kontur anzuhaengen.
    segment_prim_bounds: List[Tuple[int, int]] = []

    def _emit_line(p1, p2):
        if math.hypot(p2[0] - p1[0], p2[1] - p1[1]) <= 1e-9:
            return
        prim.append({"type": "line", "p1": [float(p1[0]), float(p1[1])], "p2": [float(p2[0]), float(p2[1])]})

    def _emit_arc(p1, p2, c, ccw):
        if math.hypot(p2[0] - p1[0], p2[1] - p1[1]) <= 1e-9:
            return
        prim.append({
            "type": "arc",
            "p1": [float(p1[0]), float(p1[1])],
            "p2": [float(p2[0]), float(p2[1])],
            "c": [float(c[0]), float(c[1])],
            "ccw": bool(ccw),
        })

    # Kantenradien/Fasen: Laengenbedarf je Ecke im RADIUSMASS (X/2, Z) auf ihren beiden Nachbarsegmenten.
    # Beanspruchen zwei Kanten zusammen mehr als ein Segment hergibt, werden beide anteilig verkleinert (vorher nahm
    # jede bis 99,9 % des Segments fuer sich - die Kontur lief zurueck). Jede Abweichung vom gewuenschten Radius steht
    # in `edge_adjustments` (Generator: Hinweis oder Sperre je nach Materialseite), nie stillschweigend.
    def _radial(p):
        return (p[0] / 2.0, p[1])

    def _corner_demand(i):
        seg = segments[i - 1] if (i - 1) < len(segments) else {}
        kind = (seg.get("edge") or "none").strip().lower()
        size = float(seg.get("edge_size") or 0.0)
        if size <= 1e-9 or not (1 <= i < len(pts) - 1):
            return 0.0, 0.0
        if kind in ("radius", "fillet"):
            u1, l1 = _norm(_v(_radial(pts[i]), _radial(pts[i - 1])))
            u2, l2 = _norm(_v(_radial(pts[i]), _radial(pts[i + 1])))
            if l1 <= 1e-9 or l2 <= 1e-9:
                return 0.0, 0.0
            ang = math.acos(max(-1.0, min(1.0, _dot(u1, u2))))
            if ang <= 1e-6 or abs(math.pi - ang) <= 1e-6:
                return 0.0, 0.0
            t = size / math.tan(ang / 2.0)
            return t, t
        if kind in CHAMFER_KINDS:
            l1 = math.dist(_radial(pts[i - 1]), _radial(pts[i]))
            l2 = math.dist(_radial(pts[i]), _radial(pts[i + 1]))
            if l1 <= 1e-9 or l2 <= 1e-9:
                return 0.0, 0.0
            d = min(size, l1 * 0.999, l2 * 0.999)
            return d, d
        if kind == CHAMFER_LEGACY:
            u1, l1 = _norm(_v(pts[i - 1], pts[i]))
            u2, l2 = _norm(_v(pts[i], pts[i + 1]))
            if l1 <= 1e-9 or l2 <= 1e-9:
                return 0.0, 0.0
            d = min(size, l1 * 0.999, l2 * 0.999)
            return d * math.hypot(u1[0] / 2.0, u1[1]), d * math.hypot(u2[0] / 2.0, u2[1])
        return 0.0, 0.0

    demands = [_corner_demand(i) for i in range(len(pts))]
    edge_factor = [1.0] * len(pts)
    for j in range(1, len(pts) - 2):
        need = demands[j][1] + demands[j + 1][0]
        length_r = math.dist(_radial(pts[j]), _radial(pts[j + 1]))
        # erst bei echter Ueberbelegung: passen beide genau (Bedarf = Laenge), treffen sich die Boegen im Segment wie
        # bisher (jede Ecke bleibt einzeln unter 0,999 * Laenge)
        if demands[j][1] > 0.0 and demands[j + 1][0] > 0.0 and need > length_r + 1e-12:
            share = 0.999 * length_r / need
            edge_factor[j] = min(edge_factor[j], share)
            edge_factor[j + 1] = min(edge_factor[j + 1], share)
    edge_adjustments: List[Dict[str, object]] = []

    for i in range(1, len(pts)):
        p_next = pts[i]
        seg_prim_start = len(prim)
        if 1 <= i < len(pts) - 1:
            seg = segments[i - 1] if (i - 1) < len(segments) else {}
            edge_kind = (seg.get("edge") or "none").strip().lower()
            edge_size = float(seg.get("edge_size") or 0.0)

            if edge_kind in ("radius", "fillet") and edge_size > 1e-9:
                p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
                p0_r = (p0[0] / 2.0, p0[1])
                p1_r = (p1[0] / 2.0, p1[1])
                p2_r = (p2[0] / 2.0, p2[1])
                u1, l1 = _norm(_v(p1_r, p0_r))
                u2, l2 = _norm(_v(p1_r, p2_r))
                if l1 > 1e-9 and l2 > 1e-9:
                    cosang = max(-1.0, min(1.0, _dot(u1, u2)))
                    ang = math.acos(cosang)
                    if ang > 1e-6 and abs(math.pi - ang) > 1e-6:
                        r = edge_size * edge_factor[i]
                        tan_half = math.tan(ang / 2.0)
                        if tan_half <= 1e-9:
                            r = 0.0
                        # Tangentenlaenge r / tan(Winkel/2) (Winkel zwischen den Nachbarsegmenten), nicht r * tan(...):
                        # das waere nur bei 90 Grad gleich - an Fasen/Kegeln fand die Mittelpunktsuche dann keinen
                        # Kreis, der Radius fehlte stillschweigend; an Mikrosegmenten fing die grobe Toleranz einen
                        # falschen Mittelpunkt ein (rs274 "Zero-radius arc").
                        t = r / tan_half if r > 0.0 else 0.0
                        max_t = min(l1, l2) * 0.999
                        if t > max_t and tan_half > 1e-9:
                            r = max_t * tan_half
                            t = max_t
                        turn = _cross(_v(p0_r, p1_r), _v(p1_r, p2_r))
                        adjustment = {"index": i - 1, "kind": "radius", "requested": edge_size, "applied": r,
                                      "x": float(p1[0]), "z": float(p1[1]), "turn": turn, "angle": ang,
                                      "max": min(l1, l2) * 0.999 * tan_half}

                        if r > 1e-9 and t > 1e-9:
                            pt1_r = (p1_r[0] + u1[0] * t, p1_r[1] + u1[1] * t)
                            pt2_r = (p1_r[0] + u2[0] * t, p1_r[1] + u2[1] * t)
                            n1 = _perp_ccw(u1)
                            n2 = _perp_ccw(u2)
                            tol = max(1e-7, r * 1e-6)
                            candidates = []
                            for s1 in (1.0, -1.0):
                                c1 = (pt1_r[0] + n1[0] * r * s1, pt1_r[1] + n1[1] * r * s1)
                                for s2 in (1.0, -1.0):
                                    c2 = (pt2_r[0] + n2[0] * r * s2, pt2_r[1] + n2[1] * r * s2)
                                    if math.hypot(c1[0] - c2[0], c1[1] - c2[1]) <= tol:
                                        candidates.append(((c1[0] + c2[0]) * 0.5, (c1[1] + c2[1]) * 0.5))
                            if candidates:
                                arc_side = normalize_arc_side(seg.get("arc_side"))
                                bx = u1[0] + u2[0]
                                bz = u1[1] + u2[1]
                                bl = math.hypot(bx, bz)
                                if bl > 1e-9:
                                    bx /= bl
                                    bz /= bl
                                best_r = None
                                best_score = -1e9
                                for c in candidates:
                                    dx = c[0] - p1_r[0]
                                    dz = c[1] - p1_r[1]
                                    score = dx * bx + dz * bz
                                    if arc_side == "inner" and score < 0:
                                        continue
                                    if arc_side == "outer" and score > 0:
                                        continue
                                    if abs(score) > best_score:
                                        best_score = abs(score)
                                        best_r = c
                                if best_r is None:
                                    best_r = candidates[0]
                                pt1_d = (pt1_r[0] * 2.0, pt1_r[1])
                                pt2_d = (pt2_r[0] * 2.0, pt2_r[1])
                                best_d = (best_r[0] * 2.0, best_r[1])
                                v1 = (pt1_r[0] - best_r[0], pt1_r[1] - best_r[1])
                                v2 = (pt2_r[0] - best_r[0], pt2_r[1] - best_r[1])
                                ccw = _cross(v1, v2) < 0.0
                                problem = primitive_arc_problem(pt1_d, pt2_d, best_d, ccw)
                                if problem is None:
                                    if r < edge_size - 1e-9:
                                        edge_adjustments.append(dict(adjustment, reason="reduced"))
                                    _emit_line(cur, pt1_d)
                                    _emit_arc(pt1_d, pt2_d, best_d, ccw)
                                    cur = pt2_d
                                    segment_prim_bounds.append((seg_prim_start, len(prim)))
                                    continue
                                # Nach Ausgaberundung kein gueltiger Bogen: scharfe Ecke (unten), gemeldet
                                edge_adjustments.append(dict(adjustment, applied=0.0, reason="not_representable",
                                                             arc_radius=r, arc_problem=problem[0]))
                            else:
                                edge_adjustments.append(dict(adjustment, applied=0.0, reason="no_centre"))
                        else:
                            edge_adjustments.append(dict(adjustment, applied=0.0, reason="not_representable",
                                                         arc_radius=r, arc_problem="zero_radius"))

            elif edge_kind in CHAMFER_KINDS and edge_size > 1e-9:
                # Fase (ab Projektformat 5): gleiche Schenkel `edge_size` in Werkstueckmass (Radius, Z) auf beiden
                # Nachbarsegmenten - an einer 90-Grad-Ecke 1 x 45 Grad: 1 mm radial (X-Durchmesser 2 mm), 1 mm axial.
                p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
                u1, l1 = _norm(_v(_radial(p0), _radial(p1)))
                u2, l2 = _norm(_v(_radial(p1), _radial(p2)))
                if l1 > 1e-9 and l2 > 1e-9:
                    d = min(edge_size, l1 * 0.999, l2 * 0.999) * edge_factor[i]
                    pc1 = ((p1[0] / 2.0 - u1[0] * d) * 2.0, p1[1] - u1[1] * d)
                    pc2 = ((p1[0] / 2.0 + u2[0] * d) * 2.0, p1[1] + u2[1] * d)
                    if d < edge_size - 1e-9:
                        # turn wie bei Radien (Generator: Kante oder Kehle); max = groesster Schenkel allein
                        edge_adjustments.append({"index": i - 1, "kind": "chamfer", "requested": edge_size,
                                                 "applied": d, "x": float(p1[0]), "z": float(p1[1]),
                                                 "reason": "reduced", "max": min(l1, l2) * 0.999,
                                                 "turn": _cross(_v(_radial(p0), _radial(p1)),
                                                                _v(_radial(p1), _radial(p2)))})
                    _emit_line(cur, pc1)
                    _emit_line(pc1, pc2)
                    cur = pc2
                    segment_prim_bounds.append((seg_prim_start, len(prim)))
                    continue

            elif edge_kind == CHAMFER_LEGACY and edge_size > 1e-9:
                # Fase aus Programmen vor Projektformat 5 (bis 0.9.0): Mass entlang der Segmente in Durchmesser-
                # koordinaten - an der Stirn "1" = 0,5 mm radial x 1 mm axial. Unveraendert, damit alte Programme
                # dieselbe Geometrie behalten; in der Oberflaeche als eigene Kantenart sichtbar.
                p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
                u1, l1 = _norm(_v(p0, p1))
                u2, l2 = _norm(_v(p1, p2))
                if l1 > 1e-9 and l2 > 1e-9:
                    d = min(edge_size, l1 * 0.999, l2 * 0.999) * edge_factor[i]
                    pc1 = (p1[0] - u1[0] * d, p1[1] - u1[1] * d)
                    pc2 = (p1[0] + u2[0] * d, p1[1] + u2[1] * d)
                    _emit_line(cur, pc1)
                    _emit_line(pc1, pc2)
                    cur = pc2
                    segment_prim_bounds.append((seg_prim_start, len(prim)))
                    continue

        _emit_line(cur, p_next)
        cur = p_next
        segment_prim_bounds.append((seg_prim_start, len(prim)))

    # Manuelle Freistiche (Konturmerkmal din_relief) sind DIN-76-1-Freistiche aus `din76_feature`: das Segment
    # ist die Gewindeoberflaeche, die Stirn sein Ende bzw. Anfang. Die Bauraumpruefung (`undercut_fit`) laeuft gegen
    # die Kontur VOR allen Freistichen; nur ein freigegebener Freistich wird eingefuegt, jedes andere Ergebnis steht in
    # `contour_relief_checks` (die Erzeugung lehnt ab, Vorschau und Programmpruefung melden es).
    snapshot = list(prim)
    contour_relief_checks: List[Dict[str, object]] = []
    for idx, seg in enumerate(segments):
        feature = segment_feature(seg if isinstance(seg, dict) else {})
        if feature.get("feature_type") != "din_relief" or idx >= len(segment_prim_bounds):
            continue
        anchor_mode = str(feature.get("orientation") or "end").strip().lower()
        if anchor_mode not in ("start", "end"):
            anchor_mode = "end"
        p_anchor = pts[idx + 1] if idx + 1 < len(pts) else pts[idx]
        entry: Dict[str, object] = {"index": idx, "feature": feature, "spec": None, "result": None, "problem": None}
        contour_relief_checks.append(entry)
        try:
            spec, problem = contour_relief_spec(feature, pts[idx], p_anchor, anchor_mode)
        except LocalizedValueError as exc:
            entry["problem"] = {"key": exc.key, "params": dict(exc.params)}
            continue
        entry["spec"], entry["problem"] = spec, problem
        if spec is None:
            continue
        try:
            result = fit_din76(snapshot, diameter=float(spec["diameter"]), pitch=float(spec["pitch"]),
                               internal=bool(spec["internal"]), short=bool(spec["short"]), face_z=float(spec["face_z"]),
                               direction=float(spec["_direction"]), bore_diameter=spec.get("bore_diameter"),
                               bore_range=thread_bore_range(float(spec["diameter"]), float(spec["pitch"]))
                               if spec["internal"] and spec.get("bore_diameter") else None)
        except Din76Error as exc:
            entry["problem"] = {"key": "message.relief.invalid", "params": {"detail": str(exc)}}
            continue
        entry["result"] = result
        if not result.releasable:
            entry["problem"] = relief_problem(spec, result)
            continue
        relief = _splice_thread_relief(prim, _bind(spec, result))
        if relief:
            reliefs.append(relief)
        elif result.relief_needed:
            entry["problem"] = {"key": "message.relief.contour_not_inserted", "params": {"size": str(spec["thread_size"])}}

    # Automatische DIN-76-Freistiche kommen von einer Gewindeoperation. Sie
    # werden nur in eine passende zylindrische Gewindestrecke eingespleisst;
    # ein beliebiges Konturende ist bewusst kein zulassiger Ersatzanker.
    auto_reliefs = []
    if isinstance(params, dict):
        auto_reliefs = params.get("auto_thread_reliefs") or []
    for feature in auto_reliefs:
        if not isinstance(feature, dict):
            continue
        relief = _splice_thread_relief(prim, feature)
        if relief:
            reliefs.append(relief)

    feature_primitives = [item for relief in reliefs for item in relief]
    # Es gibt keinen manuell gestochenen Rechteck-Freistich: jeder Freistich ist die DIN-76-Kontur und
    # Teil der Fertigkontur. Die Schluessel bleiben fuer die Erzeugung erhalten (leer bzw. gleich der Fertigkontur).
    return {
        "auto_feature_points": primitive_to_points(feature_primitives),
        "contour_relief_checks": contour_relief_checks,
        "workpiece_primitives": snapshot,
        "finish_primitives": prim,
        "rough_primitives": _primitives_without_relief(prim),
        "feature_primitives": feature_primitives,
        "finish_points": primitive_to_points(prim),
        "rough_points": primitive_to_points(_primitives_without_relief(prim)),
        "feature_points": primitive_to_points(feature_primitives),
        "edge_adjustments": edge_adjustments,
    }


def _splice_thread_relief(primitives: List[Dict[str, object]], feature: Dict[str, object]) -> List[Dict[str, object]]:
    """Setzt den DIN-76-Freistich an die Stelle der Gewinde-Zylinderstrecke von der Stirn bis zum Flankenende. Die
    Kontur des Freistichs ist genau die von `din76_feature` (Linien und Boegen wie in `din76_nc` geprueft); hier wird
    nichts nachgerechnet. Die Zylinderstrecke muss die Gewindeoberflaeche sein (`undercut_fit` hat das geprueft);
    ohne passende Strecke bleibt die Kontur unveraendert (Rueckgabe leer)."""
    if not feature.get("relief_needed", True):
        return []                                  # Werkstueck dort schon tiefer als die DIN-Kontur: nichts einzufuegen
    spec = feature.get("_din76")
    if not isinstance(spec, dict):
        return []
    try:
        f = din76_feature(spec["diameter"], spec["pitch"], internal=spec["internal"], short=spec["short"],
                          face_z=spec["face_z"], direction=spec["direction"], bore_diameter=spec["bore_diameter"])
    except (KeyError, Din76Error):
        return []
    surface = f.surface_used
    z_a, z_b = f.z_extent
    lo, hi = min(z_a, z_b), max(z_a, z_b)
    eps, tol = 1e-6, 1e-3
    # aufeinanderfolgende gerade Zylinderstuecke auf der Gewindeoberflaeche suchen, die [lo, hi] zusammen abdecken
    for first, primitive in enumerate(primitives):
        run = _surface_run(primitives, first, surface, tol, eps)
        if run is None:
            continue
        last, z_run_lo, z_run_hi = run
        if z_run_lo > lo + eps or z_run_hi < hi - eps:
            continue
        travel = 1.0 if float(primitives[first]["p2"][1]) >= float(primitives[first]["p1"][1]) else -1.0
        way = f.direction                                    # Stirn -> Gewinde
        items = [dict(item, source="thread_auto") for item in f.primitives()]
        if travel * way < 0.0:                               # Kontur laeuft von der Stirn weg: Profil gespiegelt durchlaufen
            items = [_reversed_primitive(item) for item in reversed(items)]
        # Zylinderstuecke vor/nach dem Freistichbereich bleiben (in Konturlaufrichtung)
        entry_z = lo if travel > 0 else hi
        exit_z = hi if travel > 0 else lo
        start = primitives[first]["p1"]
        end = primitives[last]["p2"]
        replacement: List[Dict[str, object]] = []
        if abs(float(start[1]) - entry_z) > eps:
            replacement.append({"type": "line", "p1": [float(start[0]), float(start[1])], "p2": [surface, entry_z]})
        replacement.extend(items)
        if abs(float(end[1]) - exit_z) > eps:
            replacement.append({"type": "line", "p1": [surface, exit_z], "p2": [float(end[0]), float(end[1])]})
        primitives[first:last + 1] = replacement
        return items
    return []


def _surface_run(primitives: List[Dict[str, object]], first: int, surface: float, tol: float, eps: float):
    """(letzter Index, kleinstes z, groesstes z) der zusammenhaengenden, gleichlaufenden Zylinderlinien ab `first`."""
    def cylinder(item) -> bool:
        if item.get("type") != "line" or item.get("feature_type") == "din_relief":
            return False
        p1, p2 = item.get("p1") or (), item.get("p2") or ()
        return (len(p1) >= 2 and len(p2) >= 2 and abs(float(p1[0]) - float(p2[0])) <= eps
                and abs(float(p1[0]) - surface) <= tol and abs(float(p2[1]) - float(p1[1])) > eps)
    if not cylinder(primitives[first]):
        return None
    direction = 1.0 if float(primitives[first]["p2"][1]) > float(primitives[first]["p1"][1]) else -1.0
    last = first
    while last + 1 < len(primitives):
        nxt = primitives[last + 1]
        if (cylinder(nxt) and (float(nxt["p2"][1]) - float(nxt["p1"][1])) * direction > 0
                and abs(float(nxt["p1"][1]) - float(primitives[last]["p2"][1])) <= eps):
            last += 1
        else:
            break
    zs = [float(primitives[i][key][1]) for i in range(first, last + 1) for key in ("p1", "p2")]
    return last, min(zs), max(zs)


def _reversed_primitive(item: Dict[str, object]) -> Dict[str, object]:
    reversed_item = dict(item)
    reversed_item["p1"], reversed_item["p2"] = list(item["p2"]), list(item["p1"])
    if reversed_item.get("type") == "arc":
        reversed_item["ccw"] = not bool(item.get("ccw"))
    return reversed_item


def _primitives_without_relief(primitives: List[Dict[str, object]]) -> List[Dict[str, object]]:
    result: List[Dict[str, object]] = []
    eps = 1e-9
    for primitive in primitives or []:
        if str(primitive.get("feature_type") or "").strip().lower() == "din_relief":
            continue
        item = dict(primitive)
        if item.get("type") != "line" or not result or result[-1].get("type") != "line":
            result.append(item)
            continue
        previous = result[-1]
        p0, p1 = previous.get("p1"), previous.get("p2")
        q0, q1 = item.get("p1"), item.get("p2")
        if not all(isinstance(point, (list, tuple)) and len(point) >= 2 for point in (p0, p1, q0, q1)):
            result.append(item)
            continue
        # Nach dem Ausblenden eines U-foermigen Freistichs liegen zwei
        # Teilstuecke derselben zylindrischen Linie mit einer Luecke dazwischen.
        # Fuer die Schruppkontur ist genau diese Luecke wieder die unveraenderte
        # Zylinderflaeche; verbinden und zusammenfassen, damit G71/G72 keine
        # parallelen Null-/Folgesegmente erhaelt.
        if abs(float(p1[0]) - float(q0[0])) <= eps and abs(float(p1[0]) - float(p0[0])) <= eps and abs(float(q1[0]) - float(q0[0])) <= eps:
            previous["p2"] = [float(q1[0]), float(q1[1])]
            continue
        result.append(item)
    return result


def validate_contour_segments_for_profile(params: Dict[str, Any]) -> Tuple[bool, List[str]]:
    errors: List[str] = []
    segs = params.get("contour_segments", params.get("segments", [])) or []

    if not isinstance(segs, list) or len(segs) < 2:
        errors.append("Kontur: mindestens 2 Segmente/Zeilen erforderlich.")
        return False, errors

    try:
        start_x = float(params.get("start_x", 0.0))
        start_z = float(params.get("start_z", 0.0))
    except Exception:
        errors.append("Kontur: ungültiger Startpunkt (start_x/start_z).")
        return False, errors

    pts: List[Tuple[float, float]] = [(start_x, start_z)]
    x, z = start_x, start_z
    for i, seg in enumerate(segs):
        try:
            # Segmente, die nur eine Achse aendern (mode='x'/'z'), tragen fuer
            # die jeweils andere Achse einen Platzhalterwert (haeufig 0.0) mit
            # x_empty/z_empty == True. Dieser Platzhalter darf hier NICHT als
            # echtes Ziel uebernommen werden, sonst entstehen falsche Punkte
            # (z. B. Sprung nach Z=0 statt Beibehalten der vorherigen Z) - das
            # fuehrte zu falschen "Radius zu gross"/"colinear"-Fehlern und
            # damit zu einer geleerten Kontur-Vorschau.
            if not seg.get("x_empty"):
                x = float(seg.get("x", x))
            if not seg.get("z_empty"):
                z = float(seg.get("z", z))
        except Exception:
            errors.append(f"Zeile {i+1}: X/Z ungültig.")
            continue
        pts.append((x, z))

    if len(pts) != len(segs) + 1:
        errors.append("Kontur: interne Punktliste inkonsistent.")
        return False, errors

    for i, seg in enumerate(segs):
        etype = (seg.get("edge_type", seg.get("edge")) or "none").strip().lower()
        if etype in ("none", "", "keine"):
            continue
        if i == len(segs) - 1:
            errors.append(f"Zeile {i+1}: {etype} am Ende ist geometrisch unmöglich (keine Folge-Kante).")
            continue
        try:
            ev = float(seg.get("edge_value", seg.get("edge_size", 0.0)) or 0.0)
        except Exception:
            errors.append(f"Zeile {i+1}: Kantenmaß ungültig.")
            continue
        if ev <= 0.0:
            errors.append(f"Zeile {i+1}: Kantenmaß muss > 0 sein.")
            continue

        p0 = pts[i]
        p1 = pts[i + 1]
        p2 = pts[i + 2]

        def vlen(v):
            return (v[0] * v[0] + v[1] * v[1]) ** 0.5

        v1 = (p0[0] - p1[0], p0[1] - p1[1])
        v2 = (p2[0] - p1[0], p2[1] - p1[1])
        l1 = vlen(v1)
        l2 = vlen(v2)
        if l1 < 1e-9 or l2 < 1e-9:
            errors.append(f"Zeile {i+1}: Segmentlänge zu klein für {etype}.")
            continue

        cross = v1[0] * v2[1] - v1[1] * v2[0]
        if abs(cross) < 1e-9:
            errors.append(f"Zeile {i+1}: {etype} ist nur an einer Ecke möglich (Segmente sind colinear).")
            continue

        if etype in CHAMFER_KINDS:
            # Werkstueckmass (Radius, Z) wie in build_contour_variants (Format 5)
            l1_r = math.hypot(v1[0] / 2.0, v1[1])
            l2_r = math.hypot(v2[0] / 2.0, v2[1])
            if ev >= min(l1_r, l2_r):
                errors.append(f"Zeile {i+1}: Fase ist zu groß für die angrenzenden Segmente.")
        elif etype == CHAMFER_LEGACY:
            if ev >= min(l1, l2):
                errors.append(f"Zeile {i+1}: Fase ist zu groß für die angrenzenden Segmente.")
        elif etype in ("radius", "r", "fillet"):
            p0_r = (p0[0] / 2.0, p0[1])
            p1_r = (p1[0] / 2.0, p1[1])
            p2_r = (p2[0] / 2.0, p2[1])
            v1_r = (p0_r[0] - p1_r[0], p0_r[1] - p1_r[1])
            v2_r = (p2_r[0] - p1_r[0], p2_r[1] - p1_r[1])
            l1_r = vlen(v1_r)
            l2_r = vlen(v2_r)
            if l1_r < 1e-9 or l2_r < 1e-9:
                errors.append(f"Zeile {i+1}: Segmentlänge zu klein für Radius.")
                continue
            cosang = (v1_r[0] * v2_r[0] + v1_r[1] * v2_r[1]) / (l1_r * l2_r)
            cosang = max(-1.0, min(1.0, cosang))
            ang = math.acos(cosang)
            t = ev / math.tan(ang / 2.0)
            if t >= l1_r or t >= l2_r:
                errors.append(f"Zeile {i+1}: Radius ist zu groß für die angrenzenden Segmente.")
        else:
            errors.append(f"Zeile {i+1}: unbekannter Kantentyp '{etype}'.")

    return (len(errors) == 0), errors
