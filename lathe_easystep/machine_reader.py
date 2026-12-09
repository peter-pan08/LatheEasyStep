"""Maschinenparameter-Reader (LES-055, MP-2): ermittelt Parameter aus einer LinuxCNC-Konfiguration - nur lesend.

Drei getrennte Quellen, drei getrennte Ergebnisse:

* **Statisch** (`read_static_ini`): ausdruecklich uebergebene INI-Datei, Auswertung nach der Semantik des
  installierten LinuxCNC (2.10-pre, Commit `39d7bb19c670`, `src/emc/ini/inifile.cc`): Schluessel und
  Abschnitte unterscheiden Gross-/Kleinschreibung, **keine** Inline-Kommentare, bei doppelten Schluesseln gilt der
  erste, `#INCLUDE` relativ zur einbindenden Datei (Rekursionsschutz, Tiefe 16), Fortsetzungszeilen mit `\\`.
  Es wird nichts ausgefuehrt (keine HAL-Dateien, keine Skripte, keine Substitution).
* **Laufzeit** (`read_runtime`): schreibgeschuetzter Schnappschuss von `linuxcnc.stat()` (kein Befehl, kein
  Zustandswechsel). Dauerhafte Parameter (Positionsgrenzen, Einheiten, Gelenkzahl) und **momentane** Zustaende
  (Override, Referenzierung, aktuelle Geschwindigkeitsgrenze) bleiben getrennt; Momentanwerte gelangen nie in ein Profil.
* **HAL-Text** (`scan_hal_text`): rein textuelle Suche nach Spindel-Pins in den in der INI genannten HAL-Dateien. Das
  Vorhandensein eines Pins oder Netzes ist **kein** Nachweis eines funktionierenden Encoders.

Das Ergebnis (`ReadResult.readings`) ist direkt fuer `MachineProfile.update_auto(...)` verwendbar. Der Reader speichert
und aendert kein Profil. Nicht bestimmbare Parameter bleiben unbekannt; Widersprueche werden gemeldet, nicht stillschweigend
aufgeloest.
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .machine_profile import Reading

MAX_INCLUDE_DEPTH = 16
AXIS_LETTERS = "XYZABCUVW"
LINEAR_AXES = "XYZUVW"
ROTARY_AXES = "ABC"
_ID_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_0123456789")
_WS = " \t\v\f\r\n"

# Parameter, die der Reader fuer die Achsen X, Z und C kennt (weitere Buchstaben werden erkannt und gemeldet, aber
# nicht abgebildet, solange keine Parameterdefinition existiert).
MAPPED_AXES = "XZC"


# ---------------------------------------------------------------------------
# Ergebnisobjekte
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Issue:
    severity: str        # "error" | "warning" | "info"
    code: str
    message: str
    source: str = ""     # Datei:Zeile bzw. Abschnitt/Schluessel


@dataclass(frozen=True)
class Conflict:
    key: str                         # Profilparameter
    code: str
    detail: str
    values: Tuple[Tuple[str, object], ...]   # (Quelle, Wert)


@dataclass
class ReadResult:
    ok: bool = False                                  # INI gelesen und ausgewertet (False: Datei fehlt/fehlerhaft)
    complete: bool = False                            # alles Relevante gelesen (keine nicht unterstuetzten Konstrukte)
    ini_path: Optional[str] = None
    files_read: List[str] = field(default_factory=list)        # INI plus Includes (normalisiert)
    machine_name: Optional[str] = None
    kinematics: Optional[str] = None
    linear_units: Optional[str] = None
    angular_units: Optional[str] = None
    joint_count: Optional[int] = None
    spindle_count: Optional[int] = None
    axes: Tuple[str, ...] = ()                         # Achsbuchstaben der Konfiguration in Gelenkreihenfolge (soweit bestimmbar)
    joint_axis: Dict[int, str] = field(default_factory=dict)    # Gelenkindex -> Achsbuchstabe (nur wenn bestimmbar)
    axis_kinds: Dict[str, str] = field(default_factory=dict)    # Buchstabe -> "linear" | "rotary"
    readings: Dict[str, Reading] = field(default_factory=dict)
    conflicts: List[Conflict] = field(default_factory=list)
    issues: List[Issue] = field(default_factory=list)
    unavailable: List[str] = field(default_factory=list)       # Parameter, die die INI nicht festlegt
    gui_limits: Dict[str, Tuple[float, str]] = field(default_factory=dict)       # GUI-Grenzen (nie Maschinenlimits)
    declared_limits: Dict[str, Tuple[float, str]] = field(default_factory=dict)  # vom Anwender angegeben, von LinuxCNC nicht erzwungen
    hal_files: List[str] = field(default_factory=list)

    def errors(self) -> List[Issue]:
        return [i for i in self.issues if i.severity == "error"]


@dataclass
class RuntimeSnapshot:
    available: bool = False
    error: str = ""
    ini_filename: Optional[str] = None
    linear_units: Optional[float] = None            # Faktor Maschineneinheit -> mm... (stat.linear_units: Einheiten je mm bzw. 1.0 = mm)
    angular_units: Optional[float] = None
    joints: int = 0
    axis_mask: int = 0
    spindles: int = 0
    kinematics_type: Optional[int] = None
    joint_limits: List[Tuple[float, float]] = field(default_factory=list)       # (min, max) je Gelenk
    joint_types: List[int] = field(default_factory=list)
    # momentane Betriebszustaende - dauerhaft nie speichern
    estop: Optional[bool] = None
    enabled: Optional[bool] = None
    homed: Tuple[int, ...] = ()
    task_mode: Optional[int] = None
    interp_state: Optional[int] = None
    task_state: Optional[int] = None
    program_running: bool = False
    feed_override: Optional[float] = None
    rapid_override: Optional[float] = None
    spindle_override: Tuple[float, ...] = ()
    spindle_speed: Tuple[float, ...] = ()
    max_velocity: Optional[float] = None            # momentane TRAJ-Geschwindigkeitsgrenze (Regler), keine Maschinenfaehigkeit
    max_acceleration: Optional[float] = None


# ---------------------------------------------------------------------------
# INI-Parser (Semantik des installierten LinuxCNC)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class IniEntry:
    value: str
    path: str
    line: int


class IniParseError(Exception):
    def __init__(self, code: str, message: str, source: str = ""):
        self.code = code
        self.source = source
        super().__init__(message)


class IniData:
    def __init__(self):
        self.sections: Dict[str, Dict[str, List[IniEntry]]] = {}
        self.files: List[str] = []
        self.warnings: List[Issue] = []

    def get(self, section: str, key: str) -> Optional[str]:
        entries = self.sections.get(section, {}).get(key)
        return entries[0].value if entries else None

    def entry(self, section: str, key: str) -> Optional[IniEntry]:
        entries = self.sections.get(section, {}).get(key)
        return entries[0] if entries else None

    def get_all(self, section: str, key: str) -> List[str]:
        return [e.value for e in self.sections.get(section, {}).get(key, [])]

    def keys(self, section: str) -> List[str]:
        return list(self.sections.get(section, {}))

    def has_section(self, section: str) -> bool:
        return section in self.sections


def _process_value(value: str, source: str) -> str:
    """LinuxCNC-Escapes (`\\n`, `\\t`, `\\\\`, ...); unbekannte Escapes bleiben buchstaeblich erhalten."""
    if "\\" not in value:
        if "\0" in value:
            raise IniParseError("nul", "NUL-Zeichen in Wert nicht unterstuetzt", source)
        return value
    simple = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "\\": "\\"}
    out: List[str] = []
    pos = 0
    while pos < len(value):
        ch = value[pos]
        if ch == "\0":
            raise IniParseError("nul", "NUL-Zeichen in Wert nicht unterstuetzt", source)
        if ch == "\\" and pos + 1 < len(value):
            nxt = value[pos + 1]
            if nxt in simple:
                out.append(simple[nxt])
                pos += 2
                continue
            out.append("\\" + nxt)       # unbekannter Escape: Original behalten
            pos += 2
            continue
        out.append(ch)
        pos += 1
    return "".join(out)


def parse_ini_text(text: str, path: str, data: IniData, *, state: Dict[str, object], loader: Callable[[str], str],
                   stack: Sequence[str] = ()) -> None:
    """Parst `text` (Datei `path`) in `data`. Wirft `IniParseError` beim ersten Fehler (wie LinuxCNC)."""
    lines: List[Tuple[int, str]] = []
    pending = ""
    pending_line = 1
    raw_lines = text.split("\n")
    if raw_lines and raw_lines[-1] == "":
        raw_lines.pop()
    for number, raw in enumerate(raw_lines, start=1):
        line = raw.rstrip(_WS)
        if not pending:
            pending_line = number
        if line.endswith("\\"):
            pending += line[:-1]
            continue
        lines.append((pending_line, pending + line))
        pending = ""
    if pending:
        raise IniParseError("continuation", "letzte Zeile endet mit Fortsetzung", f"{path}:{pending_line}")
    section: Optional[str] = None
    for number, line in lines:
        source = f"{path}:{number}"
        if line.startswith("#INCLUDE"):
            if len(line) <= 8 or line[8] not in " \t":
                raise IniParseError("include", "Dateiname nach #INCLUDE fehlt", source)
            argument = line[8:].strip(_WS)
            if not argument:
                raise IniParseError("include", "Dateiname nach #INCLUDE fehlt", source)
            expanded = os.path.expanduser(argument) if argument.startswith("~") else argument
            if not expanded.startswith("/") and "/" in path:
                expanded = path[: path.rfind("/") + 1] + expanded
            normal = os.path.normpath(expanded)
            if normal in stack or normal == os.path.normpath(path):
                raise IniParseError("include_recursion", f"Include-Rekursion bei {argument}", source)
            if len(stack) + 1 >= MAX_INCLUDE_DEPTH:
                raise IniParseError("include_depth", f"Include-Tiefe {MAX_INCLUDE_DEPTH} erreicht bei {argument}", source)
            try:
                included = loader(expanded)
            except OSError as exc:
                raise IniParseError("include_unreadable", f"Include {argument} nicht lesbar: {exc.strerror or exc}", source) from None
            except UnicodeDecodeError:
                raise IniParseError("encoding", f"Include {argument} ist nicht UTF-8", source) from None
            data.files.append(normal)
            parse_ini_text(included, expanded, data, state=state, loader=loader, stack=tuple(stack) + (normal,))
            # Abschnitt nach Rueckkehr: LinuxCNC behaelt den zuletzt aktiven Abschnitt der Include-Datei bei dessen Ende nicht;
            # sicherer Zustand hier: der Abschnitt der einbindenden Datei bleibt aktiv.
            continue
        stripped = line.lstrip(_WS)
        if not stripped or stripped[0] in "#;":
            continue
        if stripped[0] == "[":
            end = stripped.find("]")
            if end < 0:
                raise IniParseError("section", "Abschnitt ohne ']'", source)
            name = stripped[1:end].strip(_WS)
            if not name:
                raise IniParseError("section", "leerer Abschnittsname", source)
            if any(c not in _ID_CHARS for c in name) or name[0].isdigit():
                raise IniParseError("section", f"ungueltiger Abschnittsname {name!r}", source)
            if name in data.sections:
                data.warnings.append(Issue("warning", "section_merged", f"Abschnitt [{name}] mehrfach - zusammengefuehrt", source))
            data.sections.setdefault(name, {})
            section = name
            continue
        eq = stripped.find("=")
        if eq < 0:
            raise IniParseError("tag", f"'=' nach Schluessel fehlt: {stripped[:40]!r}", source)
        if eq == 0:
            raise IniParseError("tag", "Schluessel vor '=' fehlt", source)
        tag = stripped[:eq].rstrip(_WS)
        if any(c not in _ID_CHARS for c in tag) or tag[0].isdigit():
            raise IniParseError("tag", f"ungueltiger Schluessel {tag!r}", source)
        if section is None:
            raise IniParseError("tag", f"Schluessel {tag} ohne vorherigen Abschnitt", source)
        value = _process_value(stripped[eq + 1:].strip(_WS), source)
        data.sections[section].setdefault(tag, []).append(IniEntry(value, path, number))


def load_ini(path: str | os.PathLike) -> IniData:
    """Liest eine INI samt `#INCLUDE`-Dateien. Wirft `IniParseError` (Fehler) bzw. `FileNotFoundError`."""
    path = os.path.abspath(os.path.expanduser(str(path)))

    def loader(name: str) -> str:
        with open(name, "rb") as handle:
            return handle.read().decode("utf-8")

    data = IniData()
    try:
        text = loader(path)
    except UnicodeDecodeError:
        raise IniParseError("encoding", "Datei ist nicht UTF-8", path) from None
    data.files.append(os.path.normpath(path))
    parse_ini_text(text, path, data, state={}, loader=loader, stack=(os.path.normpath(path),))
    return data


# ---------------------------------------------------------------------------
# Wertumwandlung
# ---------------------------------------------------------------------------

_LINEAR_UNITS = {"mm": 1.0, "metric": 1.0, "inch": 25.4, "imperial": 25.4, "in": 25.4, "cm": 10.0}
_ANGULAR_UNITS = {"deg": 1.0, "degree": 1.0, "rad": 180.0 / math.pi, "radian": 180.0 / math.pi, "grad": 0.9, "gon": 0.9}


def _real(text: Optional[str]) -> Optional[float]:
    if text is None:
        return None
    try:
        value = float(text.strip())
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _integer(text: Optional[str]) -> Optional[int]:
    if text is None:
        return None
    try:
        return int(text.strip(), 0)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Statische Auswertung
# ---------------------------------------------------------------------------

def _src(entry: Optional[IniEntry], section: str, key: str) -> str:
    return f"[{section}]{key}"


class _Builder:
    def __init__(self, ini: IniData, result: ReadResult):
        self.ini = ini
        self.result = result

    def issue(self, severity: str, code: str, message: str, source: str = "") -> None:
        self.result.issues.append(Issue(severity, code, message, source))

    def put(self, key: str, value: object, ref: str, reliability: str = "ini", source_type: str = "ini") -> None:
        self.result.readings[key] = Reading(value, source_type, ref, reliability)

    def number(self, section: str, key: str) -> Optional[float]:
        """Zahl aus der INI; nicht numerische Werte werden gemeldet (LinuxCNC wuerde sie ablehnen/auf Standard setzen)."""
        entry = self.ini.entry(section, key)
        if entry is None:
            return None
        value = _real(entry.value)
        if value is None:
            self.issue("warning", "not_numeric", f"[{section}]{key} = {entry.value!r} ist keine Zahl (Inline-Kommentare werden von LinuxCNC nicht unterstuetzt)",
                       f"{entry.path}:{entry.line}")
        return value

    def unavailable(self, key: str, reason: str) -> None:
        if key not in self.result.unavailable:
            self.result.unavailable.append(key)
        self.result.readings.setdefault(key, Reading(None, "ini", reason, "unknown"))


def _axis_letters_from_kins(kins: str, joints: Optional[int]) -> Tuple[Optional[str], str]:
    """Gelenk -> Achsbuchstaben aus `[KINS]KINEMATICS` (trivkins `coordinates=`). Rueckgabe (Buchstaben | None, Hinweis)."""
    tokens = kins.split()
    module = tokens[0] if tokens else ""
    if module not in ("trivkins", "trivkins.so"):
        return None, f"Kinematik {module!r}: Zuordnung Gelenk/Achse nicht bestimmbar"
    for token in tokens[1:]:
        if token.lower().startswith("coordinates="):
            letters = token.split("=", 1)[1].upper()
            if letters and all(c in AXIS_LETTERS for c in letters) and len(set(letters)) == len(letters):
                return letters, "trivkins coordinates="
            return None, f"trivkins coordinates={letters!r} ungueltig"
    # ohne coordinates= gilt bei trivkins die Standardreihenfolge XYZABCUVW (LinuxCNC-Dokumentation)
    if joints:
        return AXIS_LETTERS[:joints], "trivkins ohne coordinates= (Standardreihenfolge angenommen)"
    return None, "trivkins ohne coordinates= und ohne JOINTS"


def read_static_ini(ini_path: str | os.PathLike) -> ReadResult:
    """Wertet eine INI ausschliesslich lesend aus. Fehler/Einschraenkungen stehen in `issues`."""
    result = ReadResult(ini_path=os.path.abspath(os.path.expanduser(str(ini_path))))
    try:
        ini = load_ini(result.ini_path)
    except FileNotFoundError:
        result.issues.append(Issue("error", "not_found", "INI-Datei nicht gefunden", result.ini_path))
        return result
    except IsADirectoryError:
        result.issues.append(Issue("error", "not_a_file", "Pfad ist keine Datei", result.ini_path))
        return result
    except PermissionError as exc:
        result.issues.append(Issue("error", "unreadable", f"nicht lesbar: {exc.strerror}", result.ini_path))
        return result
    except OSError as exc:
        result.issues.append(Issue("error", "unreadable", f"nicht lesbar: {exc}", result.ini_path))
        return result
    except IniParseError as exc:
        result.issues.append(Issue("error", exc.code, str(exc), exc.source))
        return result
    result.files_read = list(dict.fromkeys(ini.files))
    result.issues.extend(ini.warnings)
    result.ok = True
    b = _Builder(ini, result)

    for needed in ("EMC", "TRAJ", "KINS"):
        if not ini.has_section(needed):
            b.issue("warning", "missing_section", f"Abschnitt [{needed}] fehlt", result.ini_path)

    result.machine_name = ini.get("EMC", "MACHINE")

    # Einheiten ------------------------------------------------------------------
    lin = ini.get("TRAJ", "LINEAR_UNITS")
    ang = ini.get("TRAJ", "ANGULAR_UNITS")
    result.linear_units, result.angular_units = lin, ang
    lin_factor = _LINEAR_UNITS.get((lin or "").strip().lower())
    ang_factor = _ANGULAR_UNITS.get((ang or "").strip().lower())
    if lin is None:
        b.issue("warning", "units_missing", "[TRAJ]LINEAR_UNITS fehlt - Linearwerte werden nicht umgerechnet/uebernommen", "[TRAJ]LINEAR_UNITS")
    elif lin_factor is None:
        b.issue("warning", "units_unknown", f"[TRAJ]LINEAR_UNITS = {lin!r} nicht unterstuetzt - Linearwerte nicht uebernommen", "[TRAJ]LINEAR_UNITS")
    if ang is None:
        b.issue("info", "units_missing", "[TRAJ]ANGULAR_UNITS fehlt - Winkelwerte nicht uebernommen", "[TRAJ]ANGULAR_UNITS")
    elif ang_factor is None:
        b.issue("warning", "units_unknown", f"[TRAJ]ANGULAR_UNITS = {ang!r} nicht unterstuetzt - Winkelwerte nicht uebernommen", "[TRAJ]ANGULAR_UNITS")

    def lin_val(v: Optional[float]) -> Optional[float]:
        return None if v is None or lin_factor is None else v * lin_factor

    def ang_val(v: Optional[float]) -> Optional[float]:
        return None if v is None or ang_factor is None else v * ang_factor

    def unit_note(factor: Optional[float]) -> str:
        return "" if factor in (None, 1.0) else f" (x{factor:g} umgerechnet)"

    # Kinematik, Gelenke, Achsen ------------------------------------------------------
    kins = ini.get("KINS", "KINEMATICS")
    result.kinematics = kins
    joints = _integer(ini.get("KINS", "JOINTS"))
    if ini.get("KINS", "JOINTS") is not None and joints is None:
        b.issue("warning", "not_numeric", f"[KINS]JOINTS = {ini.get('KINS','JOINTS')!r} ist keine ganze Zahl", "[KINS]JOINTS")
    result.joint_count = joints
    if joints is not None and joints >= 1:
        b.put("machine.joint_count", joints, "[KINS]JOINTS")
    else:
        b.unavailable("machine.joint_count", "[KINS]JOINTS nicht bestimmbar")

    letters, kins_note = (None, "[KINS]KINEMATICS fehlt") if kins is None else _axis_letters_from_kins(kins, joints)
    traj_coords = ini.get("TRAJ", "COORDINATES")
    traj_letters = "".join(c for c in (traj_coords or "").upper() if c in AXIS_LETTERS) if traj_coords else None
    if letters is None:
        b.issue("warning", "mapping_unknown", f"Gelenk-Achsen-Zuordnung nicht bestimmbar: {kins_note}", "[KINS]KINEMATICS")
        if traj_letters:
            result.axes = tuple(traj_letters)
    else:
        if "angenommen" in kins_note:
            b.issue("info", "mapping_assumed", kins_note, "[KINS]KINEMATICS")
        result.axes = tuple(letters)
        result.joint_axis = {i: c for i, c in enumerate(letters)}
        if joints is not None and joints != len(letters):
            b.issue("warning", "joints_mismatch", f"[KINS]JOINTS = {joints}, aber {len(letters)} Achsen in der Kinematik ({letters})", "[KINS]")
            result.conflicts.append(Conflict("machine.joint_count", "joints_vs_coordinates", "Gelenkzahl und Achsliste widersprechen sich",
                                             (("[KINS]JOINTS", joints), ("[KINS]KINEMATICS", letters))))
        if traj_letters is not None and set(traj_letters) != set(letters):
            b.issue("warning", "coordinates_mismatch", f"[TRAJ]COORDINATES ({traj_letters}) und Kinematik ({letters}) nennen verschiedene Achsen", "[TRAJ]COORDINATES")
    result.axis_kinds = {c: ("rotary" if c in ROTARY_AXES else "linear") for c in result.axes}
    for c in result.axes:
        if c not in MAPPED_AXES:
            b.issue("info", "axis_not_mapped", f"Achse {c} ist konfiguriert, hat aber (noch) keine Parameterdefinitionen", f"[AXIS_{c}]")

    for letter in MAPPED_AXES:
        if result.axes:
            b.put(f"axes.{letter.lower()}.present", letter in result.axes, "[KINS]KINEMATICS/[TRAJ]COORDINATES")
        else:
            b.unavailable(f"axes.{letter.lower()}.present", "Achsliste nicht bestimmbar")

    # Achs-/Gelenkgrenzen ---------------------------------------------------------------
    for letter in MAPPED_AXES:
        low = letter.lower()
        if result.axes and letter not in result.axes:
            for suffix in ("travel", "max_velocity", "max_acceleration"):
                key = f"axes.{low}.{suffix}"
                b.unavailable(key, f"Achse {letter} nicht konfiguriert")
            continue
        rotary = letter in ROTARY_AXES
        factor = ang_factor if rotary else lin_factor
        conv = ang_val if rotary else lin_val
        axis_sec = f"AXIS_{letter}"
        joint_index = next((i for i, c in result.joint_axis.items() if c == letter), None)
        joint_sec = f"JOINT_{joint_index}" if joint_index is not None else None
        ratio = b.number(axis_sec, "OFFSET_AV_RATIO") or 0.0
        if not 0.0 <= ratio <= 0.9:
            b.issue("warning", "offset_ratio", f"[{axis_sec}]OFFSET_AV_RATIO = {ratio} ausserhalb 0..0,9 - LinuxCNC verwendet 0,1", f"[{axis_sec}]OFFSET_AV_RATIO")
            ratio = 0.1
        for suffix, ini_key in (("max_velocity", "MAX_VELOCITY"), ("max_acceleration", "MAX_ACCELERATION")):
            key = f"axes.{low}.{suffix}"
            axis_raw = b.number(axis_sec, ini_key)
            joint_raw = b.number(joint_sec, ini_key) if joint_sec else None
            axis_v, joint_v = conv(axis_raw), conv(joint_raw)
            if axis_raw is not None and factor is None:
                b.unavailable(key, "Einheit unbekannt")
                continue
            for raw, name in ((axis_raw, axis_sec), (joint_raw, joint_sec)):
                if raw is not None and raw <= 0:
                    b.issue("warning", "not_positive", f"[{name}]{ini_key} = {raw} ist nicht positiv", f"[{name}]{ini_key}")
            if axis_v is not None and axis_v <= 0:
                axis_v = None
            if joint_v is not None and joint_v <= 0:
                joint_v = None
            if axis_v is None and joint_v is None:
                b.unavailable(key, f"[{axis_sec}]{ini_key} nicht gesetzt (LinuxCNC-Standardwert gilt, keine Maschinenangabe)")
                continue
            if axis_v is not None and ratio and suffix == "max_velocity":
                note_ratio = f", OFFSET_AV_RATIO {ratio:g}: programmierte Bewegung nutzt {100 * (1 - ratio):g} %"
                eff_axis = round(axis_v * (1 - ratio), 9)
            elif axis_v is not None and ratio and suffix == "max_acceleration":
                note_ratio = f", OFFSET_AV_RATIO {ratio:g}: programmierte Bewegung nutzt {100 * (1 - ratio):g} %"
                eff_axis = round(axis_v * (1 - ratio), 9)
            else:
                note_ratio, eff_axis = "", axis_v
            if axis_v is not None and joint_v is None:
                where = f"[{axis_sec}]{ini_key}{unit_note(factor)}{note_ratio}"
                if joint_sec:
                    where += f"; [{joint_sec}]{ini_key} nicht gesetzt"
                b.put(key, eff_axis, where)
            elif axis_v is None and joint_v is not None:
                b.put(key, joint_v, f"[{joint_sec}]{ini_key}{unit_note(factor)}; [{axis_sec}]{ini_key} nicht gesetzt")
            elif abs(eff_axis - joint_v) <= 1e-9 * max(eff_axis, joint_v):
                b.put(key, eff_axis, f"[{axis_sec}]{ini_key} = [{joint_sec}]{ini_key}{unit_note(factor)}{note_ratio}")
            else:
                conservative = min(eff_axis, joint_v)
                detail = (f"Achs- und Gelenkwert widersprechen sich: [{axis_sec}]{ini_key}={axis_raw:g}{note_ratio}, [{joint_sec}]{ini_key}={joint_raw:g}; "
                          "LinuxCNC nutzt den Achswert fuer koordinierte Bahnen, den Gelenkwert fuer Joint-Bewegungen")
                b.put(key, conservative, f"konservativ: min([{axis_sec}]{ini_key}={axis_raw:g}, [{joint_sec}]{ini_key}={joint_raw:g}){unit_note(factor)}",
                      reliability="ini_inconsistent")
                result.conflicts.append(Conflict(key, "axis_vs_joint", detail,
                                                 ((f"[{axis_sec}]{ini_key}", axis_raw), (f"[{joint_sec}]{ini_key}", joint_raw))))
                b.issue("warning", "axis_vs_joint", detail, f"[{axis_sec}]/[{joint_sec}]")
        # Verfahrbereich
        key = f"axes.{low}.travel"
        if rotary:
            # LinuxCNC 2.10: ROTARY_MODULO = beliebige Absolutwerte, kuerzester Weg (kein Verfahrbereich);
            # WRAPPED_ROTARY = Winkel 0..360 (Wirkung der Grenzen nicht belegt); sonst gelten MIN/MAX_LIMIT.
            modulo = b.number(axis_sec, "ROTARY_MODULO")
            wrapped = b.number(axis_sec, "WRAPPED_ROTARY")
            if modulo:
                b.put(f"axes.{low}.continuous", True, f"[{axis_sec}]ROTARY_MODULO = {modulo:g}")
            elif wrapped:
                b.issue("info", "rotary_wrapped", f"[{axis_sec}]WRAPPED_ROTARY = {wrapped:g}: Winkelumbruch 0..360 Grad, nicht gleichbedeutend mit unbegrenzter Drehbarkeit", f"[{axis_sec}]WRAPPED_ROTARY")
                b.unavailable(key, f"[{axis_sec}]WRAPPED_ROTARY: Wirkung von MIN/MAX_LIMIT bei Winkelumbruch nicht belegt")
                continue
        a_lo, a_hi = b.number(axis_sec, "MIN_LIMIT"), b.number(axis_sec, "MAX_LIMIT")
        j_lo, j_hi = (b.number(joint_sec, "MIN_LIMIT"), b.number(joint_sec, "MAX_LIMIT")) if joint_sec else (None, None)
        axis_range = (conv(a_lo), conv(a_hi)) if a_lo is not None and a_hi is not None else None
        joint_range = (conv(j_lo), conv(j_hi)) if j_lo is not None and j_hi is not None else None
        if (a_lo is None) != (a_hi is None):
            b.issue("warning", "range_half", f"[{axis_sec}] nennt nur eine der Grenzen MIN_LIMIT/MAX_LIMIT", f"[{axis_sec}]")
        if (j_lo is None) != (j_hi is None):
            b.issue("warning", "range_half", f"[{joint_sec}] nennt nur eine der Grenzen MIN_LIMIT/MAX_LIMIT", f"[{joint_sec}]")
        if factor is None and (axis_range or joint_range or a_lo is not None or j_lo is not None):
            b.unavailable(key, "Einheit unbekannt")
        elif axis_range is None and joint_range is None:
            b.unavailable(key, f"[{axis_sec}]/[{joint_sec or 'JOINT_n'}] MIN_LIMIT/MAX_LIMIT nicht gesetzt (LinuxCNC-Standard gilt, keine Maschinenangabe)")
        else:
            ranges = [(r, n) for r, n in ((axis_range, axis_sec), (joint_range, joint_sec)) if r is not None]
            lo, hi = max(r[0][0] for r in ranges), min(r[0][1] for r in ranges)
            if lo >= hi:
                b.put(key, None, "Achs- und Gelenkbereich schliessen sich aus", reliability="unknown")
                result.conflicts.append(Conflict(key, "range_disjoint", "Achs- und Gelenkgrenzen haben keine gemeinsame Schnittmenge",
                                                 tuple((f"[{n}]MIN/MAX_LIMIT", r) for r, n in ranges)))
                b.issue("warning", "range_disjoint", f"{key}: Achs- und Gelenkbereich ohne Schnittmenge", f"[{axis_sec}]/[{joint_sec}]")
            else:
                refs = " und ".join(f"[{n}]MIN/MAX_LIMIT" for _, n in ranges)
                b.put(key, (lo, hi), f"{refs}{unit_note(factor)}" + ("; Schnittmenge" if len(ranges) > 1 and axis_range != joint_range else ""))

    # Bahnplanung -------------------------------------------------------------------------
    for key, ini_key in (("path.max_velocity", "MAX_LINEAR_VELOCITY"), ("path.max_acceleration", "MAX_LINEAR_ACCELERATION")):
        raw = b.number("TRAJ", ini_key)
        if raw is None or lin_factor is None:
            b.unavailable(key, f"[TRAJ]{ini_key} nicht gesetzt (LinuxCNC-Standard 1e99 ist keine Maschinenangabe)" if raw is None else "Einheit unbekannt")
        elif raw <= 0 or raw >= 1e90:
            b.unavailable(key, f"[TRAJ]{ini_key} = {raw:g} nicht als Grenze verwendbar")
        else:
            b.put(key, raw * lin_factor, f"[TRAJ]{ini_key}{unit_note(lin_factor)}")
    period = b.number("EMCMOT", "SERVO_PERIOD")
    if period is not None and period > 0:
        b.put("path.servo_period", period * 1e-9, "[EMCMOT]SERVO_PERIOD (ns)")
    else:
        b.unavailable("path.servo_period", "[EMCMOT]SERVO_PERIOD nicht bestimmbar")

    # Spindel ----------------------------------------------------------------------------------
    spindles = _integer(ini.get("TRAJ", "SPINDLES")) if ini.get("TRAJ", "SPINDLES") is not None else 1
    if spindles is None or spindles < 1:
        b.issue("warning", "not_numeric", "[TRAJ]SPINDLES ungueltig", "[TRAJ]SPINDLES")
        spindles = None
        b.unavailable("spindle.count", "[TRAJ]SPINDLES ungueltig")
    else:
        b.put("spindle.count", spindles, "[TRAJ]SPINDLES" if ini.get("TRAJ", "SPINDLES") is not None else "[TRAJ]SPINDLES nicht gesetzt (LinuxCNC-Standard 1)",
              reliability="ini")
    result.spindle_count = spindles
    if spindles and spindles > 1:
        b.issue("info", "spindles_not_mapped", f"{spindles} Spindeln konfiguriert; Parameter werden nur fuer Spindel 0 uebernommen", "[TRAJ]SPINDLES")
    s0 = "SPINDLE_0"
    max_f, min_f = b.number(s0, "MAX_FORWARD_VELOCITY"), b.number(s0, "MIN_FORWARD_VELOCITY")
    max_r, min_r = b.number(s0, "MAX_REVERSE_VELOCITY"), b.number(s0, "MIN_REVERSE_VELOCITY")
    # Semantik laut inispindle.cc: Vorwaertswerte gelten symmetrisch, solange keine Rueckwaertswerte gesetzt sind
    if max_f is not None and max_f > 0:
        b.put("spindle.max_rpm", max_f, f"[{s0}]MAX_FORWARD_VELOCITY")
    else:
        b.unavailable("spindle.max_rpm", f"[{s0}]MAX_FORWARD_VELOCITY nicht gesetzt - LinuxCNC kennt keine Drehzahlgrenze")
    if min_f is not None and min_f >= 0:
        b.put("spindle.min_rpm", min_f, f"[{s0}]MIN_FORWARD_VELOCITY")
    else:
        b.unavailable("spindle.min_rpm", f"[{s0}]MIN_FORWARD_VELOCITY nicht gesetzt")
    if max_r is not None and max_r != 0:
        b.put("spindle.max_rpm_reverse", abs(max_r), f"[{s0}]MAX_REVERSE_VELOCITY")
    elif max_f is not None and max_f > 0:
        b.put("spindle.max_rpm_reverse", max_f, f"[{s0}]MAX_FORWARD_VELOCITY (gilt laut LinuxCNC auch rueckwaerts, solange MAX_REVERSE_VELOCITY fehlt)")
    else:
        b.unavailable("spindle.max_rpm_reverse", f"[{s0}]MAX_REVERSE_VELOCITY nicht gesetzt")
    if min_r is not None:
        b.put("spindle.min_rpm_reverse", abs(min_r), f"[{s0}]MIN_REVERSE_VELOCITY")
    elif min_f is not None and min_f >= 0:
        b.put("spindle.min_rpm_reverse", min_f, f"[{s0}]MIN_FORWARD_VELOCITY (gilt laut LinuxCNC auch rueckwaerts)")
    else:
        b.unavailable("spindle.min_rpm_reverse", f"[{s0}]MIN_REVERSE_VELOCITY nicht gesetzt")
    # Faehigkeiten und Encoder/Index sind aus der INI nicht bestimmbar
    for key in ("spindle.reverse", "spindle.css", "spindle.sync.threading", "spindle.sync.feed_per_rev", "spindle.encoder.present",
                "spindle.index.present", "spindle.encoder.counts_per_rev"):
        b.unavailable(key, "aus der INI nicht bestimmbar (HAL/Hardware)")

    # nicht von LinuxCNC erzwungene Angaben und GUI-Grenzen -----------------------------------------------------
    for key in ("MAX_RPM", "MIN_RPM"):
        value = b.number(s0, key)
        if value is not None:
            result.declared_limits[f"[{s0}]{key}"] = (value, "1/min")
            b.issue("info", "legacy_spindle_key", f"[{s0}]{key} wird von LinuxCNC 2.10 nicht ausgewertet (nur MAX/MIN_FORWARD/REVERSE_VELOCITY) - nur als Angabe gefuehrt", f"[{s0}]{key}")
    for key in ini.keys("DISPLAY"):
        upper = key.upper()
        if any(word in upper for word in ("SPEED", "VELOCITY", "OVERRIDE")) and ("MAX" in upper or "MIN" in upper or "DEFAULT" in upper):
            value = _real(ini.get("DISPLAY", key))
            if value is not None:
                if "SPINDLE" in upper and "OVERRIDE" not in upper:
                    unit = "1/min"
                elif "OVERRIDE" in upper:
                    unit = "Faktor"
                elif "ANGULAR" in upper:
                    unit = "deg/s"          # 20E: GUI-Winkelgeschwindigkeit ist keine Linearangabe
                else:
                    unit = "mm/s"
                result.gui_limits[f"[DISPLAY]{key}"] = (value, unit)

    # HAL-Dateien nur benennen (nicht ausfuehren) -----------------------------------------------------------------
    base = os.path.dirname(result.ini_path)
    for hal_key in ("HALFILE", "POSTGUI_HALFILE", "SHUTDOWN"):
        for name in ini.get_all("HAL", hal_key):
            if name.startswith("LIB:"):
                continue
            result.hal_files.append(os.path.normpath(os.path.join(base, os.path.expanduser(name.split()[0])) if name else name))
    result.complete = not any(i.severity == "error" for i in result.issues) and letters is not None
    return result


# ---------------------------------------------------------------------------
# Laufzeit (nur lesend)
# ---------------------------------------------------------------------------

def read_runtime(stat: object = None) -> RuntimeSnapshot:
    """Schnappschuss von `linuxcnc.stat()` (oder eines gleichartigen Objekts). Sendet nichts an LinuxCNC.

    Ohne Modul/Sitzung: `available=False` mit Grund; die statische Auswertung bleibt unabhaengig davon nutzbar."""
    snap = RuntimeSnapshot()
    if stat is None:
        try:
            import linuxcnc  # type: ignore
            stat = linuxcnc.stat()
        except ImportError:
            snap.error = "Python-Modul linuxcnc nicht verfuegbar"
            return snap
        except Exception as exc:       # keine Sitzung o. ae.
            snap.error = f"linuxcnc.stat(): {exc}"
            return snap
    try:
        stat.poll()
    except Exception as exc:
        snap.error = f"poll(): {exc}"
        return snap

    def get(name, default=None):
        try:
            return getattr(stat, name)
        except Exception:
            return default

    snap.available = True
    snap.ini_filename = get("ini_filename") or None
    snap.linear_units, snap.angular_units = get("linear_units"), get("angular_units")
    snap.joints = int(get("joints", 0) or 0)
    snap.axis_mask = int(get("axis_mask", 0) or 0)
    snap.spindles = int(get("spindles", 0) or 0)
    snap.kinematics_type = get("kinematics_type")
    joints = get("joint", ()) or ()
    for index in range(min(snap.joints, len(joints))):
        joint = joints[index]
        try:
            snap.joint_limits.append((float(joint["min_position_limit"]), float(joint["max_position_limit"])))
            snap.joint_types.append(int(joint.get("jointType", 0)) if hasattr(joint, "get") else 0)
        except Exception:
            snap.joint_limits.append((math.nan, math.nan))
            snap.joint_types.append(0)
    snap.estop = None if get("estop") is None else bool(get("estop"))
    snap.enabled = None if get("enabled") is None else bool(get("enabled"))
    snap.homed = tuple(get("homed", ()) or ())
    snap.task_mode, snap.interp_state, snap.task_state = get("task_mode"), get("interp_state"), get("task_state")
    # laufende Bearbeitung: Interpreter nicht IDLE (LinuxCNC: INTERP_IDLE = 1)
    snap.program_running = snap.interp_state not in (None, 1)
    snap.feed_override, snap.rapid_override = get("feedrate"), get("rapidrate")
    spindle = get("spindle", ()) or ()
    try:
        snap.spindle_override = tuple(float(s["override"]) for s in spindle)
        snap.spindle_speed = tuple(float(s["speed"]) for s in spindle)
    except Exception:
        pass
    snap.max_velocity, snap.max_acceleration = get("max_velocity"), get("max_acceleration")
    return snap


def runtime_readings(snapshot: RuntimeSnapshot, static: Optional[ReadResult] = None) -> Dict[str, Reading]:
    """Dauerhafte Laufzeitwerte als `Reading` (`live`). Momentanwerte (Override, Referenzierung, TRAJ-Regler) fehlen absichtlich.

    Verwendet die Gelenk-Achsen-Zuordnung der statischen Auswertung, falls vorhanden; ohne Zuordnung werden keine
    Achsgrenzen abgeleitet."""
    readings: Dict[str, Reading] = {}
    if not snapshot.available:
        return readings
    ref = "linuxcnc.stat()"
    if snapshot.joints >= 1:
        readings["machine.joint_count"] = Reading(snapshot.joints, "stat", f"{ref}.joints", "live")
    if snapshot.spindles >= 1:
        readings["spindle.count"] = Reading(snapshot.spindles, "stat", f"{ref}.spindles", "live")
    mapping = static.joint_axis if static else {}
    lin, ang = snapshot.linear_units, snapshot.angular_units     # stat: Maschineneinheiten je mm bzw. je Grad
    if mapping:
        for index, (lo, hi) in enumerate(snapshot.joint_limits):
            letter = mapping.get(index)
            if letter not in MAPPED_AXES or not (math.isfinite(lo) and math.isfinite(hi)) or not lo < hi:
                continue
            if abs(lo) >= 1e90 or abs(hi) >= 1e90:
                continue                      # LinuxCNC-Standardwerte (praktisch unbegrenzt) sind keine Maschinenangabe
            unit = ang if letter in ROTARY_AXES else lin
            if not unit or unit <= 0:
                continue                      # Einheit unbekannt: keine Ableitung
            scale = 1.0 / unit
            readings[f"axes.{letter.lower()}.travel"] = Reading((lo * scale, hi * scale), "stat",
                                                               f"{ref}.joint[{index}].min/max_position_limit", "live")
    return readings


# ---------------------------------------------------------------------------
# HAL-Text (keine Ausfuehrung)
# ---------------------------------------------------------------------------

@dataclass
class SyncInterface:
    """Textbefund zu Spindelsynchronisation. `state` je Eintrag: `found_in_text` | `not_found` | `not_determinable`."""
    revs: str = "not_determinable"
    index_enable: str = "not_determinable"
    at_speed: str = "not_determinable"
    speed_in: str = "not_determinable"
    files_scanned: List[str] = field(default_factory=list)
    files_missing: List[str] = field(default_factory=list)
    unsupported: List[str] = field(default_factory=list)       # Konstrukte, die den Befund unsicher machen (z. B. loadusr)
    note: str = ("Pin/Netz im Text gefunden ist KEIN Nachweis eines funktionierenden Encoders oder Index; "
                 "Funktion im Betrieb nicht nachgewiesen.")


_SYNC_PINS = {
    "revs": re.compile(r"\bspindle\.\d+\.revs\b"),
    "index_enable": re.compile(r"\bspindle\.\d+\.index-enable\b"),
    "at_speed": re.compile(r"\bspindle\.\d+\.at-speed\b"),
    "speed_in": re.compile(r"\bspindle\.\d+\.speed-in\b"),
}
_UNSUPPORTED_HAL = re.compile(r"^\s*(loadusr|source|exec|loadrt\s+hal_|\$|set\s+|proc\s)", re.IGNORECASE)


def scan_hal_text(files: Iterable[str], *, library_hint: bool = False) -> SyncInterface:
    """Sucht in den genannten HAL-Dateien textuell nach den Spindel-Synchronisations-Pins. Fuehrt nichts aus."""
    info = SyncInterface()
    found = {name: False for name in _SYNC_PINS}
    readable = 0
    for name in files:
        try:
            text = Path(name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            info.files_missing.append(str(name))
            continue
        readable += 1
        info.files_scanned.append(str(name))
        for line in text.splitlines():
            code = line.split("#", 1)[0]
            if not code.strip():
                continue
            if _UNSUPPORTED_HAL.match(code) and str(name) not in info.unsupported:
                info.unsupported.append(str(name))
            for key, pattern in _SYNC_PINS.items():
                if pattern.search(code):
                    found[key] = True
    reliable = readable > 0 and not info.files_missing and not info.unsupported and not library_hint
    for key, hit in found.items():
        setattr(info, key, "found_in_text" if hit else ("not_found" if reliable else "not_determinable"))
    return info
