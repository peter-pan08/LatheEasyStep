"""Maschinenidentitaet und Zielmaschinen-Auswahl (LES-055, MP-3). Qt-frei, nur lesend.

* **Identitaet** eines Profils ist seine UUID (`machine_profile`). Pfad, Name und Fingerprint sind nur Hinweise,
  mit denen eine Zielmaschine einem Profil *zugeordnet* wird. Eine geaenderte Konfiguration derselben Maschine
  (gleicher Pfad, anderer Fingerprint) ergibt **kein** neues Profil; gleichnamige Maschinen mit anderer
  Konfiguration werden **nicht** zusammengefuehrt (Benutzerentscheidung).
* **Fingerprint** (`compute_fingerprint`): SHA-256 ueber normalisierte, fuer LES relevante INI-Werte (Kinematik, Achsen,
  Gelenke, Spindeln, Einheiten, Bahngrenzen, GUI-Grenzen) und ueber die spindelbezogenen Zeilen der genannten HAL-Dateien.
  Kommentare, Reihenfolge, Leerraum, nicht relevante Schluessel (Pfade, Hilfetexte, Protokolle) und Dateien ausserhalb der
  genannten Liste aendern ihn nicht. Fehlende/nicht lesbare Bestandteile gehen ausdruecklich ein. Er ist kein Nachweis
  der realen Maschinenfaehigkeiten.
* **Auswahl** (`find_ini_files`, `TargetSelection`): im Standalone-Betrieb waehlt der Anwender den Konfigurationsordner
  ausdruecklich; nichts wird automatisch gesucht. Im eingebetteten Betrieb ist die aktive INI massgeblich.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .machine_profile import MachineProfile, utc_now
from .machine_reader import IniData, IniParseError, ReadResult, load_ini, read_static_ini
from .storage import atomic_write_json

FINGERPRINT_VERSION = 1
_RELEVANT_SECTIONS = ("EMC", "TRAJ", "KINS", "EMCMOT", "SPINDLE_", "AXIS_", "JOINT_")
_RELEVANT_DISPLAY = re.compile(r"(MAX|MIN|DEFAULT)_.*(SPEED|VELOCITY|OVERRIDE)", re.IGNORECASE)
_IGNORED_KEYS = {  # innerhalb relevanter Abschnitte: reine Anzeige-/Hilfe-/Protokollangaben
    ("EMC", "DEBUG"), ("EMC", "VERSION"),
}
_SPINDLE_HAL = re.compile(r"\bspindle\.\d+\.")


# ---------------------------------------------------------------------------
# Fingerprint
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Fingerprint:
    value: str                                   # "v1:<sha256>"
    components: Tuple[Tuple[str, str], ...]      # (Name, Teil-Hash) fuer die Ursache einer Aenderung
    missing: Tuple[str, ...] = ()                # genannte, aber nicht lesbare HAL-Dateien
    incomplete: bool = False                     # INI nicht lesbar/fehlerhaft: Wert nur eingeschraenkt aussagekraeftig

    def differs_in(self, other: "Fingerprint") -> List[str]:
        mine, theirs = dict(self.components), dict(other.components)
        return sorted(name for name in set(mine) | set(theirs) if mine.get(name) != theirs.get(name))


def _is_relevant_section(name: str) -> bool:
    return name in ("EMC", "TRAJ", "KINS", "EMCMOT") or name.startswith(("SPINDLE_", "AXIS_", "JOINT_"))


def _normalized_ini(ini: IniData) -> Dict[str, Dict[str, List[str]]]:
    out: Dict[str, Dict[str, List[str]]] = {}
    for section, tags in ini.sections.items():
        if _is_relevant_section(section):
            kept = {k: [e.value for e in v] for k, v in tags.items() if (section, k) not in _IGNORED_KEYS}
        elif section == "DISPLAY":
            kept = {k: [e.value for e in v] for k, v in tags.items() if _RELEVANT_DISPLAY.search(k)}
        else:
            continue
        if kept:
            out[section] = {k: kept[k] for k in sorted(kept)}
    # [HAL]-Dateinamen gehen ein (andere HAL-Datei = andere Konfiguration), jedoch nicht ihre Verzeichnisse
    hal = {k: [os.path.basename(e.value.split()[0]) if e.value.split() else "" for e in ini.sections.get("HAL", {}).get(k, [])]
           for k in ("HALFILE", "POSTGUI_HALFILE", "SHUTDOWN")}
    hal = {k: v for k, v in hal.items() if v}
    if hal:
        out["HAL"] = hal
    return dict(sorted(out.items()))


def _hash(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def compute_fingerprint(ini_path: str | os.PathLike, *, result: Optional[ReadResult] = None) -> Fingerprint:
    """Fingerprint der relevanten Konfiguration (INI inkl. Includes, spindelbezogene Zeilen der genannten HAL-Dateien).

    Keine Ausfuehrung, kein Hashen von Verzeichnisbaeumen; nur die in der INI genannten Dateien werden gelesen."""
    path = os.path.abspath(os.path.expanduser(str(ini_path)))
    try:
        ini = load_ini(path)
    except (OSError, IniParseError) as exc:
        marker = f"{type(exc).__name__}"
        parts = (("ini", f"unreadable:{marker}"),)
        return Fingerprint(f"v{FINGERPRINT_VERSION}:" + _hash({"unreadable": marker}), parts, (), True)
    components: List[Tuple[str, str]] = []
    normalized = _normalized_ini(ini)
    for section, tags in normalized.items():
        components.append((f"ini:{section}", _hash(tags)))
    missing: List[str] = []
    base = os.path.dirname(path)
    hal_names: List[str] = []
    for key in ("HALFILE", "POSTGUI_HALFILE", "SHUTDOWN"):
        for name in ini.get_all("HAL", key):
            token = name.split()[0] if name.split() else ""
            if token and not token.startswith("LIB:"):
                hal_names.append(token)
    for name in hal_names:
        full = os.path.normpath(os.path.join(base, os.path.expanduser(name)))
        try:
            text = Path(full).read_text(encoding="utf-8", errors="replace")
        except OSError:
            missing.append(os.path.basename(full))
            components.append((f"hal:{os.path.basename(full)}", "missing"))
            continue
        lines = sorted({" ".join(line.split("#", 1)[0].split()) for line in text.splitlines() if _SPINDLE_HAL.search(line.split("#", 1)[0])})
        components.append((f"hal:{os.path.basename(full)}", _hash(lines)))
    components.sort()
    value = f"v{FINGERPRINT_VERSION}:" + _hash({"ini": normalized, "components": components})
    return Fingerprint(value, tuple(components), tuple(sorted(missing)), False)


# ---------------------------------------------------------------------------
# Maschinenart
# ---------------------------------------------------------------------------

def guess_kind(ini_path: str | os.PathLike, result: Optional[ReadResult] = None) -> Tuple[str, str]:
    """Hinweis auf SIM/real - **nie** als gesichert behandeln. Rueckgabe (`sim`|`unknown`, Grund).

    `real` wird nie geraten: eine reale Maschine muss der Anwender bestaetigen."""
    path = str(ini_path).lower()
    reasons: List[str] = []
    if re.search(r"(^|[/._-])sim([/._-]|$)", path) or "/sim." in path:
        reasons.append("Pfad nennt 'sim'")
    try:
        ini = load_ini(ini_path)
        for key in ("HALFILE", "POSTGUI_HALFILE"):
            for name in ini.get_all("HAL", key):
                if "basic_sim" in name or "sim_" in name.lower() or "simulated" in name.lower():
                    reasons.append(f"HAL nennt {name.split()[0]}")
        machine = (ini.get("EMC", "MACHINE") or "").lower()
        if "sim" in machine.split("-") or "sim" in machine:
            reasons.append("Maschinenname nennt 'sim'")
    except (OSError, IniParseError):
        pass
    if reasons:
        return "sim", "; ".join(dict.fromkeys(reasons))
    return "unknown", "weder real noch SIM zuverlaessig bestimmbar - Bestaetigung durch den Anwender noetig"


# ---------------------------------------------------------------------------
# Zielmaschine
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TargetCandidate:
    ini_path: str
    machine_name: Optional[str]
    fingerprint: Fingerprint
    kind_hint: str
    kind_reason: str
    origin: str                                  # "embedded" | "standalone"
    linuxcnc_version: Optional[str] = None

    @property
    def normalized_path(self) -> str:
        return normalize_path(self.ini_path)


def normalize_path(path: str | os.PathLike) -> str:
    try:
        return os.path.realpath(os.path.expanduser(str(path)))
    except OSError:
        return os.path.abspath(str(path))


def candidate_from_ini(ini_path: str | os.PathLike, *, origin: str, linuxcnc_version: Optional[str] = None,
                       result: Optional[ReadResult] = None) -> TargetCandidate:
    path = os.path.abspath(os.path.expanduser(str(ini_path)))
    result = result or read_static_ini(path)
    kind, reason = guess_kind(path, result)
    return TargetCandidate(path, result.machine_name, compute_fingerprint(path), kind, reason, origin, linuxcnc_version)


def embedded_ini_path(env: Optional[Dict[str, str]] = None, stat_ini: Optional[str] = None) -> Tuple[Optional[str], str]:
    """Aktive INI im eingebetteten Betrieb: `INI_FILE_NAME`, sonst `stat.ini_filename`. Kein Rueckgriff auf Gespeichertes.
    Rueckgabe (Pfad | None, Hinweis). Nicht eindeutig (Widerspruch) -> (None, Grund)."""
    env = os.environ if env is None else env
    from_env = (env.get("INI_FILE_NAME") or "").strip() or None
    from_stat = (stat_ini or "").strip() or None
    if from_env and from_stat and normalize_path(from_env) != normalize_path(from_stat):
        return None, f"INI_FILE_NAME ({from_env}) und LinuxCNC-Status ({from_stat}) widersprechen sich"
    chosen = from_env or from_stat
    if not chosen:
        return None, "aktive LinuxCNC-Konfiguration nicht bestimmbar"
    if not os.path.isfile(chosen):
        return None, f"aktive INI nicht lesbar: {chosen}"
    return chosen, "INI_FILE_NAME" if from_env else "linuxcnc.stat().ini_filename"


def find_ini_files(folder: str | os.PathLike) -> Tuple[List[str], List[Tuple[str, str]]]:
    """Geeignete INI-Dateien im ausdruecklich gewaehlten Ordner (nicht rekursiv).

    Geeignet: lesbar, UTF-8, mit [EMC] und ([TRAJ] oder [KINS]). Rueckgabe (geeignet, [(abgelehnt, Grund)])."""
    folder = Path(folder).expanduser()
    suitable: List[str] = []
    rejected: List[Tuple[str, str]] = []
    if not folder.is_dir():
        return [], [(str(folder), "Ordner nicht erreichbar")]
    for path in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if not path.is_file() or path.suffix.lower() != ".ini" or path.name.startswith("."):
            continue
        try:
            ini = load_ini(path)
        except (OSError, IniParseError) as exc:
            rejected.append((str(path), f"nicht lesbar/fehlerhaft: {exc}"))
            continue
        if ini.has_section("EMC") and (ini.has_section("TRAJ") or ini.has_section("KINS")):
            suitable.append(str(path))
        else:
            rejected.append((str(path), "keine LinuxCNC-Maschinen-INI ([EMC] und [TRAJ]/[KINS])"))
    return suitable, rejected


# --- Zuordnung ------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Resolution:
    """Ergebnis der Zuordnung Zielmaschine -> Profil. `kind`:
    `match` (Profil, Konfiguration unveraendert), `changed` (gleiche Maschine, Konfiguration geaendert), `new` (kein Profil),
    `ambiguous` (Benutzerentscheidung noetig), `offline` (Profil bekannt, Konfiguration nicht erreichbar)."""
    kind: str
    profile_id: Optional[str] = None
    candidates: Tuple[str, ...] = ()
    reason: str = ""
    changed_components: Tuple[str, ...] = ()


def _profile_path(profile: MachineProfile) -> Optional[str]:
    return normalize_path(profile.target.ini_path) if profile.target.ini_path else None


def resolve_target(candidate: TargetCandidate, profiles: Sequence[MachineProfile]) -> Resolution:
    """Ordnet die Zielmaschine einem Profil zu - ohne automatische Zusammenfuehrung bei Unklarheit.

    * gleicher (normalisierter) INI-Pfad: dieselbe Maschine; gleicher Fingerprint -> `match`, sonst `changed`;
    * anderer Pfad, aber gleicher Fingerprint oder gleicher Maschinenname -> `ambiguous` (verschobene Konfiguration,
      Kopie oder gleichnamige Maschine kann nicht unterschieden werden);
    * sonst `new`."""
    path = candidate.normalized_path
    same_path = [p for p in profiles if _profile_path(p) == path]
    if len(same_path) > 1:
        return Resolution("ambiguous", None, tuple(p.id for p in same_path), "mehrere Profile verweisen auf dieselbe Konfiguration")
    if len(same_path) == 1:
        profile = same_path[0]
        old = profile.target.config_fingerprint
        if old == candidate.fingerprint.value:
            return Resolution("match", profile.id)
        return Resolution("changed", profile.id, (profile.id,), "Konfiguration seit der letzten Ermittlung geaendert" if old else "noch kein Fingerprint gespeichert")
    related = [p for p in profiles
               if (p.target.config_fingerprint and p.target.config_fingerprint == candidate.fingerprint.value)
               or (candidate.machine_name and p.target.machine_name and p.target.machine_name == candidate.machine_name)]
    if related:
        return Resolution("ambiguous", None, tuple(p.id for p in related),
                          "anderer Konfigurationspfad, aber gleicher Fingerprint oder Maschinenname - nicht eindeutig zuzuordnen")
    return Resolution("new", None, (), "keine Zuordnung")


def profile_connectivity(profile: MachineProfile) -> str:
    """`offline` wenn die zugeordnete Konfiguration nicht erreichbar ist, `none` ohne Zuordnung, sonst `reachable`."""
    if not profile.target.ini_path:
        return "none"
    return "reachable" if os.path.isfile(profile.target.ini_path) else "offline"


# --- zuletzt ausdruecklich gewaehlte Zielmaschine (Standalone) ---------------------------------------------------------

SELECTION_FILE = ".target.json"     # beginnt mit '.', damit die Profilliste sie ignoriert


@dataclass
class TargetSelection:
    profile_id: Optional[str] = None
    ini_path: Optional[str] = None
    folder: Optional[str] = None
    selected_at: Optional[str] = None


def load_selection(root: str | os.PathLike) -> Optional[TargetSelection]:
    path = Path(root) / SELECTION_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    def text(name):
        value = raw.get(name)
        return value if isinstance(value, str) else None
    return TargetSelection(text("profile_id"), text("ini_path"), text("folder"), text("selected_at"))


def save_selection(root: str | os.PathLike, selection: TargetSelection) -> None:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    atomic_write_json(root / SELECTION_FILE, {"profile_id": selection.profile_id, "ini_path": selection.ini_path,
                                              "folder": selection.folder, "selected_at": selection.selected_at or utc_now()})
