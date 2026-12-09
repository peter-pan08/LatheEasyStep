from __future__ import annotations

import json
import tempfile
import os
import re
from copy import deepcopy
from typing import Callable, Dict, List, Tuple

from .model import OpType, Operation
from .numeric import validate_finite_data

STEP_FILE_PATH_KEY = "__step_file_path"
PROGRAM_FILE_PATH_KEY = "__program_file_path"
GCODE_FILE_PATH_KEY = "__gcode_file_path"

# LES-053: zentrale, einzige Quelle der aktuellen Programm-/Step-Dateiformat-
# version. Programm- und Step-Dateien teilen sich denselben Versionszaehler
# und dieselbe Migrationskette (_MIGRATIONS) - eine Step-Datei ist inhaltlich
# dieselbe Operation-Form wie ein Eintrag in operations[] einer Programmdatei.
CURRENT_FORMAT_VERSION = 7


def _migrate_v1_to_v2(payload: Dict[str, object]) -> Dict[str, object]:
    """v1 -> v2: LES-032-Werkzeug-Snapshot (params["tool_snapshot"]) wird ab
    hier von Speicherpfaden optional geschrieben und beim Laden ausgewertet.
    Rein additiv fuer bestehende Daten - kein Feld wird umbenannt, entfernt
    oder umgedeutet. Migriert v1-Operationen bekommen ABSICHTLICH keinen
    nachtraeglich aus der aktuell geladenen Tooltable erzeugten Snapshot:
    zum Migrationszeitpunkt ist nicht bekannt, welche Werkzeugmerkmale beim
    urspruenglichen Speichern tatsaechlich galten - ein jetzt erzeugter
    Snapshot waere kein Schnappschuss der Vergangenheit, sondern ein
    erfundener Wert. Operationen ohne Snapshot werden von der Vergleichs-
    pruefung (`checks.py::_check_tool_matches_snapshot`) uebersprungen."""
    migrated = deepcopy(payload)
    migrated["version"] = 2
    return migrated


def _parting_v2_to_v3(params: Dict[str, object]) -> None:
    """Abstich bis v2: Z mit waehlbarem Bezug (Mitte/linke/rechte Flanke) und
    radiale Tiefe. Ab v3 (Funktionsaudit 2026-09-29, Eingaben X0/Z0/X2): Z ist die Kante des Fertigteils - die Stechbreite
    liegt immer auf der Futterseite - und das Ende ist ein Enddurchmesser.
    Umgerechnet so, dass der Werkzeugweg identisch bleibt."""
    def _num(key, default=0.0):
        try:
            return float(params.get(key, default) or 0.0)
        except (TypeError, ValueError):
            return float(default)

    try:
        lage = int(float(params.get("lage", 0) or 0))
        ref = int(float(params.get("ref", 0) or 0))
    except (TypeError, ValueError):
        return
    if lage != 0:
        return
    width = _num("width")
    z = _num("z")
    center = z + width / 2.0 if ref == 1 else z - width / 2.0 if ref == 2 else z
    params["z"] = center + width / 2.0
    params["ref"] = 2
    if params.get("end_diameter") in (None, ""):
        params["end_diameter"] = _num("diameter") - 2.0 * _num("depth")


def _migrate_v2_to_v3(payload: Dict[str, object]) -> Dict[str, object]:
    migrated = deepcopy(payload)
    migrated["version"] = 3
    entries = migrated.get("operations") if isinstance(migrated.get("operations"), list) else [migrated]
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("op_type") != OpType.GROOVE:
            continue
        params = entry.get("params")
        if isinstance(params, dict) and str(params.get("process_type") or "").strip().lower() == "parting":
            _parting_v2_to_v3(params)
    return migrated


def _migrate_v3_to_v4(payload: Dict[str, object]) -> Dict[str, object]:
    """v3 -> v4: eigener Eintauchvorschub `plunge_feed` fuer Abspanen (Eintauchen
    entlang der Flanke bei Hinterschnitt / Freistich "Voll in Kontur"). Bis v3
    tauchte LES dort mit dem Schruppvorschub ein - genau dieser Wert wird
    uebernommen, die Eintauchbewegungen behalten ihren Vorschub. Fehlt auch
    der Schruppvorschub, der damals wirksame Generator-Standard 0,15. (Andere
    Generatoraenderungen desselben Stands - gleichmaessige Schnittaufteilung,
    Nachziehen mit I/J - aendern Schruppwege absichtlich, unabhaengig von
    dieser Migration.)"""
    migrated = deepcopy(payload)
    migrated["version"] = 4
    entries = migrated.get("operations") if isinstance(migrated.get("operations"), list) else [migrated]
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("op_type") != OpType.ABSPANEN:
            continue
        params = entry.get("params")
        if isinstance(params, dict) and params.get("plunge_feed") in (None, ""):
            feed = params.get("feed")
            params["plunge_feed"] = 0.15 if feed in (None, "") else feed
    return migrated


def _migrate_v4_to_v5(payload: Dict[str, object]) -> Dict[str, object]:
    """v4 -> v5 (2026-10-18): das Fasenmass der Kontur gilt jetzt in Werkstueckmass - gleiche Schenkel radial/axial
    (Fase 1 an der Stirn = 1 mm radial, X-Durchmesser 2 mm, und 1 mm axial). Bis v4 wurde es entlang der Segmente in
    Durchmesserkoordinaten abgetragen (dort 0,5 mm radial x 1 mm axial). Damit ein altes Programm nach dem Update kein
    anderes Werkstueck erzeugt, werden seine Konturfasen zur Kantenart "chamfer_legacy" (alte Berechnung, in der
    Oberflaeche als "Fase (Mass vor 0.9.1)" sichtbar). Eine Umrechnung auf das neue Mass gibt es nicht: die alte Fase
    hat ungleiche Schenkel. Planen-Fasen rechneten schon immer im Werkstueckmass und bleiben unveraendert."""
    migrated = deepcopy(payload)
    migrated["version"] = 5
    entries = migrated.get("operations") if isinstance(migrated.get("operations"), list) else [migrated]
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("op_type") != OpType.CONTOUR:
            continue
        params = entry.get("params")
        segments = params.get("segments") if isinstance(params, dict) else None
        for segment in segments if isinstance(segments, list) else []:
            if not isinstance(segment, dict):
                continue
            for key in ("edge", "edge_type"):
                if str(segment.get(key) or "").strip().lower() in ("chamfer", "fase"):
                    segment[key] = "chamfer_legacy"
    return migrated


def _legacy_relief_letter(norm: object) -> str | None:
    """Buchstabe der alten Freistich-Norm ("DIN 76-A", "din76_b", "C" ...) oder None (fehlt) / "?" (unbekannt)."""
    text = str(norm or "").strip().lower()
    if not text:
        return None
    match = re.fullmatch(r"(?:din\s*76\s*[-_ ]?)?([abc])", text)
    return match.group(1).upper() if match else "?"


def _migrate_contour_relief_features(entry: Dict[str, object]) -> None:
    """Manuelle Konturmerkmale `din_relief` (bis v5 ein Rechteck aus Presetmassen am Segmentende, Norm nur als Label):
    seit v6 der DIN-76-1-Freistich aus `din76_feature` an der Stirn des Segments. Die alte Rechteckgeometrie ist keine
    DIN-Kontur und liegt anders (sie begann am Segmentende und reichte darueber hinaus; der DIN-Freistich reicht von der
    Stirn ueber das Gewindesegment zurueck). Darum ist die Form nie ableitbar: jedes Merkmal wird "undecided", der
    Anwender waehlt Normal oder Kurz (Konturtabelle), bis dahin keine NC-Erzeugung. Gewindegroesse, Seite und Lage
    bleiben unveraendert; ein Merkmal, das schon eine Wahl traegt, wird nicht angefasst."""
    params = entry.get("params")
    segments = params.get("segments") if isinstance(params, dict) else None
    for segment in segments if isinstance(segments, list) else []:
        if not isinstance(segment, dict):
            continue
        nested = segment.get("feature")
        if isinstance(nested, dict):
            if str(nested.get("feature_type") or "").strip().lower() == "din_relief":
                nested.setdefault("relief_mode", "undecided")
                nested.pop("norm", None)
        elif str(segment.get("feature_type") or "").strip().lower() == "din_relief":
            segment.setdefault("feature_relief_mode", "undecided")
            segment.pop("feature_norm", None)


def _migrate_v5_to_v6(payload: Dict[str, object]) -> Dict[str, object]:
    """v5 -> v6 (2026-10-21, 19I-4): der Gewindefreistich ist jetzt der DIN-76-1-Freistich aus `din76_feature` mit der
    Wahl Kein / Normal / Kurz (`relief_mode` "off"/"normal"/"short") statt der alten Rechteck-/Presetgeometrie mit
    Normlabel. Es gibt keinen Legacy-Modus: die alte Geometrie wird nie weiterverwendet, beim Erzeugen wird die neue
    Geometrie gegen die Kontur geprueft (Bauraumpruefung mit Vorschlaegen, NC gesperrt bei Konflikt).
    Ableitung der Form aus den alten Einstellungen:
    - "off" (oder leer/fehlend) bleibt "off";
    - die alten Werte "suggest"/"suggest_din_relief"/"auto"/"automatic" waren die Normalform (die Kurzform wurde nur
      ersatzweise gewaehlt, die Norm "DIN 76-A/B/C" war nur ein Label und beeinflusste die Geometrie nicht) -> "normal",
      wenn `relief_norm` fehlt, "A" oder zur Seite passend "C" (innen) ist;
    - eine andere Norm (B, oder C aussen) war moeglicherweise als Kurzform gemeint und ist nicht eindeutig; ebenso jeder
      unbekannte Wert -> "undecided": der Anwender waehlt Kein/Normal/Kurz, bis dahin ist die NC-Erzeugung gesperrt;
    - `relief_norm` entfaellt (die Form bestimmt LES aus Innen/Aussen und Normal/Kurz).
    Manuelle Konturmerkmale `din_relief` werden ebenfalls auf die DIN-Kontur umgestellt (`_migrate_contour_relief_features`):
    immer "undecided".
    Tatsaechliche Gewinde- oder Werkstueckmasse werden nicht angefasst."""
    from .contour_logic import RELIEF_NORMAL, RELIEF_UNDECIDED, normalize_thread_relief_mode
    from .gcode_utils import is_internal_side
    migrated = deepcopy(payload)
    migrated["version"] = 6
    entries = migrated.get("operations") if isinstance(migrated.get("operations"), list) else [migrated]
    for entry in entries:
        if isinstance(entry, dict) and entry.get("op_type") == OpType.CONTOUR:
            _migrate_contour_relief_features(entry)
            continue
        if not isinstance(entry, dict) or entry.get("op_type") != OpType.THREAD:
            continue
        params = entry.get("params")
        if not isinstance(params, dict):
            continue
        if "relief_mode" in params:
            mode = normalize_thread_relief_mode(params.get("relief_mode"))
            if mode == RELIEF_NORMAL:
                letter = _legacy_relief_letter(params.get("relief_norm"))
                internal = is_internal_side(params.get("orientation", 0))
                if letter not in (None, "A") and not (letter == "C" and internal):
                    mode = RELIEF_UNDECIDED
            params["relief_mode"] = mode
        params.pop("relief_norm", None)
    return migrated


def _migrate_v6_to_v7(payload: Dict[str, object]) -> Dict[str, object]:
    """v6 -> v7 (2026-12-08, 20D/MP-7): optionale Maschinenprofil-Referenz `machine_ref` auf Programmebene
    (`{"profile_id", "profile_name", "config_fingerprint", "kind"}`, keine Maschinenwerte). Rein additiv: aeltere
    Programme und Steps haben keine Referenz und bekommen auch keine - es wird NIE eine Maschine geraten oder
    automatisch zugeordnet. Beim Oeffnen aendert sich die Datei nicht (Migration nur im Speicher)."""
    migrated = deepcopy(payload)
    migrated["version"] = 7
    return migrated


def extract_machine_ref(program_data: Dict[str, object]) -> Dict[str, object] | None:
    """Gueltige Maschinenprofil-Referenz eines Programms (oder `None`: keine/ungueltige Referenz).

    Liest `machine_ref` unabhaengig von der Formatversion; fehlt das Feld (v1-v6), gibt es keine Zuordnung."""
    from .machine_project import validate_machine_ref
    if not isinstance(program_data, dict):
        return None
    return validate_machine_ref(program_data.get("machine_ref"))


_MIGRATIONS: Dict[int, Callable[[Dict[str, object]], Dict[str, object]]] = {
    1: _migrate_v1_to_v2,
    2: _migrate_v2_to_v3,
    3: _migrate_v3_to_v4,
    4: _migrate_v4_to_v5,
    5: _migrate_v5_to_v6,
    6: _migrate_v6_to_v7,
}


def _migrate_to_current(payload: Dict[str, object], *, label: str) -> Dict[str, object]:
    """Einziger Einstiegspunkt fuer Formatversionspruefung/-migration -
    keine Formaterkennung anhand vorhandener Felder an anderer Stelle im
    Loadpfad. Arbeitet ausschliesslich auf Kopien (`deepcopy` in jedem
    Migrationsschritt); `payload` selbst wird nie veraendert."""
    version = payload.get("version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise ValueError(f"{label}: fehlende oder ungültige Formatversion.")
    if version < 1:
        raise ValueError(f"{label}: ungültige Formatversion {version}.")
    if version > CURRENT_FORMAT_VERSION:
        raise ValueError(
            f"{label}: Version {version} ist neuer als die unterstützte Version "
            f"{CURRENT_FORMAT_VERSION} - bitte LatheEasyStep aktualisieren."
        )
    current = payload
    while current["version"] < CURRENT_FORMAT_VERSION:
        step = _MIGRATIONS.get(current["version"])
        if step is None:
            raise ValueError(f"{label}: keine Migration von Version {current['version']} verfügbar.")
        current = step(current)
    return current


def normalized_file_path(file_path: str | None) -> str | None:
    if not file_path:
        return None
    try:
        return os.path.abspath(os.path.expanduser(str(file_path)))
    except Exception:
        return str(file_path)


def step_file_path(op: Operation) -> str | None:
    params = getattr(op, "params", {}) or {}
    return normalized_file_path(params.get(STEP_FILE_PATH_KEY))


def set_step_file_path(op: Operation, file_path: str) -> None:
    op.params[STEP_FILE_PATH_KEY] = normalized_file_path(file_path)


def step_filename_stem(op: Operation, index_hint: int | None = None) -> str:
    params = getattr(op, "params", {}) or {}
    base = str(params.get("name") or params.get("contour_name") or op.op_type or "step").strip()
    if not base:
        base = "step"
    base = re.sub(r"[^A-Za-z0-9_.-]+", "_", base).strip("._") or "step"
    if index_hint is not None:
        return f"{index_hint:02d}_{base}"
    return base


def program_file_meta(
    operations: List[Operation],
    current_program_path: str | None,
    current_gcode_path: str | None,
) -> Dict[str, object]:
    meta: Dict[str, object] = {}
    program_path = normalized_file_path(current_program_path)
    gcode_path = normalized_file_path(current_gcode_path)
    if program_path:
        meta[PROGRAM_FILE_PATH_KEY] = program_path
    if gcode_path:
        meta[GCODE_FILE_PATH_KEY] = gcode_path
    step_files = []
    for idx, op in enumerate(operations or []):
        if getattr(op, "op_type", None) == OpType.PROGRAM_HEADER:
            continue
        # Seit 2026-09-29 sind Steps nicht mehr mit Step-Dateien verknuepft;
        # Eintraege ohne Pfad (= jeder Step) werden nicht mehr geschrieben.
        if not step_file_path(op):
            continue
        step_files.append(
            {
                "index": idx,
                "op_type": getattr(op, "op_type", ""),
                "path": step_file_path(op),
            }
        )
    if step_files:
        meta["step_files"] = step_files
    return meta


def parse_program_payload(
    program_data: Dict[str, object],
    file_path: str,
) -> Tuple[Dict[str, object], List[Dict[str, object]], str | None, str | None]:
    """Gueltige `.lse`-Programme hatten schon vor Format v2 immer ein
    "version"-Feld (siehe `persistence.py::build_program_data()`) - anders
    als bei Step-Dateien (siehe `parse_step_payload()`) wird eine fehlende
    Version hier NICHT stillschweigend angenommen, sondern abgelehnt."""
    validate_finite_data(program_data, "Programmdatei")
    program_data = _migrate_to_current(program_data, label="Programmdatei")
    header = program_data.get("header", {})
    if not isinstance(header, dict):
        header = {}
    meta = program_data.get("meta", {})
    if not isinstance(meta, dict):
        meta = {}
    operations = program_data.get("operations", [])
    if not isinstance(operations, list):
        operations = []
    program_path = normalized_file_path(meta.get(PROGRAM_FILE_PATH_KEY) or file_path)
    gcode_path = normalized_file_path(meta.get(GCODE_FILE_PATH_KEY))
    return header, operations, program_path, gcode_path


def parse_step_payload(data: Dict[str, object]) -> Dict[str, object]:
    """Zentraler Ladeweg fuer Step-Dateien (LES-053), analog zu
    `parse_program_payload()`. Eine fehlende "version" wird - ausdruecklich
    und ausschliesslich fuer Step-Dateien, nicht fuer Programmdateien -
    als historisches Step-v1 behandelt: das ist das einzige Step-Dateiformat,
    das je geschrieben wurde (vor LES-053 gab es dort ueberhaupt kein
    Versionsfeld), keine Formaterkennung anhand anderer vorhandener Felder."""
    validate_finite_data(data, "Step-Datei")
    if "version" not in data:
        data = deepcopy(data)
        data["version"] = 1
    return _migrate_to_current(data, label="Step-Datei")


def atomic_write_json(file_path, data, *, default=None):
    """Replace one JSON file only after complete serialization and close."""
    directory = os.path.dirname(os.path.abspath(file_path))
    fd, temporary_path = tempfile.mkstemp(prefix=".lathe-easystep-", suffix=".json", dir=directory, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, default=default, allow_nan=False)
        os.replace(temporary_path, file_path)
    except Exception:
        try:
            os.unlink(temporary_path)
        except OSError:
            pass
        raise
