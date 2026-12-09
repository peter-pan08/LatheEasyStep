"""Speicherung der Maschinenprofile (LES-055, MP-1): ein JSON-Dokument je Maschine.

Speicherort: `$XDG_CONFIG_HOME/LatheEasyStep/machines/<uuid>.json` (Standard `~/.config/...`), also
ausserhalb des Programmverzeichnisses und der LinuxCNC-Konfiguration. Schreiben ausschliesslich atomar
(`storage.atomic_write_json`: temporaere Datei im Zielordner, dann `os.replace`; bei Fehlern bleibt die
vorhandene Datei unveraendert). Fehlerhafte oder neuere Dateien werden erkannt, aufgelistet und **nie**
stillschweigend repariert oder ueberschrieben. Es werden keine Profile automatisch angelegt.
Qt-frei.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Sequence

from .machine_profile import (
    MachineProfile, ProfileFormatError, UnsupportedProfileVersion, is_valid_profile_id, migrate_to_current,
    new_profile_id, utc_now, KINDS,
)
from .storage import atomic_write_json

PROFILE_SUFFIX = ".json"


class StoreError(Exception):
    pass


class ProfileFileError(StoreError):
    """Datei nicht lesbar/fehlerhaft/nicht unterstuetzt. `code`: unreadable | corrupt_json | invalid | unsupported_version | id_mismatch | exists | not_found."""

    def __init__(self, code: str, path: object, message: str = ""):
        self.code = code
        self.path = str(path)
        super().__init__(f"{code}: {path}" + (f" ({message})" if message else ""))


class NeedsConfirmation(StoreError):
    """Es gibt Benutzerwerte ueber der Maschinengrenze ohne ausdrueckliche Bestaetigung (nur fuers Speichern)."""

    def __init__(self, keys: Sequence[str]):
        self.keys = list(keys)
        super().__init__("Bestaetigung noetig fuer: " + ", ".join(self.keys))


@dataclass(frozen=True)
class ProfileEntry:
    id: Optional[str]
    name: Optional[str]
    path: str
    status: str                   # "ok" | "corrupt_json" | "invalid" | "unsupported_version" | "id_mismatch" | "unreadable"
    error: str = ""
    kind: Optional[str] = None
    modified: Optional[str] = None


def default_profile_root() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "LatheEasyStep" / "machines"


def _reject_constant(name: str):
    raise ValueError(f"nicht erlaubte JSON-Konstante {name}")


def read_profile_file(path: os.PathLike | str, *, expected_id: Optional[str] = None) -> MachineProfile:
    """Liest, migriert (auf Kopie) und validiert eine Profildatei. Aendert die Datei nie."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ProfileFileError("not_found", path) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ProfileFileError("unreadable", path, str(exc)) from None
    try:
        payload = json.loads(text, parse_constant=_reject_constant)
    except ValueError as exc:
        raise ProfileFileError("corrupt_json", path, str(exc)) from None
    try:
        profile = MachineProfile.from_dict(migrate_to_current(payload))
    except UnsupportedProfileVersion as exc:
        raise ProfileFileError("unsupported_version", path, str(exc)) from None
    except ProfileFormatError as exc:
        raise ProfileFileError("invalid", path, str(exc)) from None
    if expected_id is not None and profile.id != expected_id:
        raise ProfileFileError("id_mismatch", path, f"Datei enthaelt {profile.id}")
    return profile


class MachineProfileStore:
    """Verwaltet die Profildateien eines Ordners (Standard: `default_profile_root()`)."""

    def __init__(self, root: os.PathLike | str | None = None, *, now: Optional[Callable[[], str]] = None):
        self.root = Path(root) if root is not None else default_profile_root()
        self._now = now or utc_now

    # -- Pfade -----------------------------------------------------------
    def path_for(self, profile_id: str) -> Path:
        if not is_valid_profile_id(profile_id):
            raise ProfileFileError("invalid", self.root, f"ungueltige Profil-ID {profile_id!r}")
        return self.root / f"{profile_id}{PROFILE_SUFFIX}"

    # -- Auflisten / Laden ---------------------------------------------------
    def list_profiles(self) -> List[ProfileEntry]:
        """Alle Profildateien, auch fehlerhafte (mit Status). Fehlt der Ordner, ist die Liste leer."""
        if not self.root.is_dir():
            return []
        entries: List[ProfileEntry] = []
        for path in sorted(self.root.iterdir()):
            if not path.is_file() or path.suffix != PROFILE_SUFFIX or path.name.startswith("."):
                continue
            stem = path.stem
            try:
                profile = read_profile_file(path, expected_id=stem if is_valid_profile_id(stem) else None)
                if not is_valid_profile_id(stem):
                    raise ProfileFileError("id_mismatch", path, "Dateiname ist keine Profil-ID")
            except ProfileFileError as exc:
                entries.append(ProfileEntry(stem if is_valid_profile_id(stem) else None, None, str(path), exc.code, str(exc)))
                continue
            entries.append(ProfileEntry(profile.id, profile.name, str(path), "ok", "", profile.kind, profile.modified))
        entries.sort(key=lambda e: ((e.name or "").lower(), e.path))
        return entries

    def load(self, profile_id: str) -> MachineProfile:
        return read_profile_file(self.path_for(profile_id), expected_id=profile_id)

    # -- Anlegen / Speichern ---------------------------------------------------
    def create(self, name: str, kind: str = "unknown") -> MachineProfile:
        """Legt ausdruecklich ein neues, leeres Profil an (alle Parameter unbekannt)."""
        if kind not in KINDS:
            raise ProfileFormatError("kind", f"unbekannte Maschinenart {kind!r}")
        profile = MachineProfile.new(name, kind, now=self._now)
        path = self.path_for(profile.id)
        if path.exists():
            raise ProfileFileError("exists", path)
        self._write(profile, path)
        return profile

    def save(self, profile: MachineProfile, *, acknowledged: Iterable[str] = ()) -> Path:
        """Speichert ein bestehendes oder neues Profil.

        Benutzerwerte ueber einer Maschinengrenze brauchen die ausdrueckliche Bestaetigung (`acknowledged`
        bzw. zuvor `profile.acknowledge_exceedances`); sonst `NeedsConfirmation`. Eine vorhandene Datei wird nur
        ersetzt, wenn sie selbst gueltig, unterstuetzt und dieselbe Profil-ID ist - sonst `ProfileFileError`."""
        acknowledged = list(acknowledged)
        if acknowledged:
            profile.acknowledge_exceedances(acknowledged, now=self._now)
        invalid = [ev.key for ev in profile.invalid_parameters()]
        if invalid:                                               # formal widerspruechlich: nie speicherbar, auch nicht mit Bestaetigung
            raise ProfileFormatError("invalid_parameters", ", ".join(invalid))
        pending = [ev.key for ev in profile.unacknowledged_exceedances()]
        if pending:
            raise NeedsConfirmation(pending)
        path = self.path_for(profile.id)
        if path.exists():
            read_profile_file(path, expected_id=profile.id)     # fehlerhafte/neuere/fremde Datei nie ueberschreiben
        self._write(profile, path)
        return path

    def _write(self, profile: MachineProfile, path: Path) -> None:
        data = profile.to_dict()                                  # Validierung vor dem Schreiben
        self.root.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, data)

    # -- Import / Export (strukturell; Oberflaeche spaeter) -------------------------
    def export_profile(self, profile_id: str, destination: os.PathLike | str, *, overwrite: bool = False) -> Path:
        destination = Path(destination)
        profile = self.load(profile_id)
        if destination.exists() and not overwrite:
            raise ProfileFileError("exists", destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(destination, profile.to_dict())
        return destination

    def import_profile(self, source: os.PathLike | str) -> MachineProfile:
        """Importiert eine Profildatei als neues Profil dieses Speichers.

        Bei Kollision der ID wird eine neue vergeben. Importierte Maschinenwerte mit `live`/`ini` gelten bis zum
        erneuten Einlesen als `stored` (moeglicherweise veraltet); Benutzerwerte bleiben unveraendert."""
        profile = read_profile_file(source)
        if self.path_for(profile.id).exists():
            profile.id = new_profile_id()
        for record in profile.records.values():
            if record.auto is not None and record.auto.reliability in ("live", "ini"):
                record.auto.reliability = "stored"
        profile.target.origin = "imported"
        profile.modified = self._now()
        self._write(profile, self.path_for(profile.id))
        return profile
