"""Maschinenprofil-Verwaltung: Zusammenspiel von Reader, Identitaet und Speicher.
Qt-frei - die Dialoge (`ui_machine_profile.py`) rufen nur diese Schicht auf.

* `MachineProfileManager`: erkennt die Zielmaschine (eingebettet: aktive INI; Standalone: ausdruecklich gewaehlte INI),
  entscheidet, ob das Popup geoeffnet werden muss (`startup_decision`), fuehrt Ermittlungen aus (`scan`) und
  uebertraegt sie ueber `MachineProfile.update_auto` (`apply_scan`).
* `ProfileEditSession`: Arbeitskopie eines Profils fuer den Dialog (Bearbeiten, Pruefen, Speichern, Abbrechen).
* `machine_context`: zentrale Schnittstelle fuer die spaetere Grenzwertpruefung.

Keine automatischen Wiederholungen, keine Schreibzugriffe ausser den Profildateien im Profilordner.
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from . import machine_identity as ident
from . import machine_reader as reader
from .machine_profile import (
    EffectiveValue,
    MachineProfile,
    ParamDef,
    ProfileValueError,
    Reading,
    UpdateReport,
    utc_now,
)
from .machine_store import MachineProfileStore, NeedsConfirmation, ProfileFileError

MODES = ("embedded", "standalone")

# Gruende fuer das automatische Oeffnen (Reihenfolge = Anzeigereihenfolge)
REASON_FIRST_USE = "first_use"
REASON_NEW_MACHINE = "new_machine"
REASON_CONFIG_CHANGED = "config_changed"
REASON_NEW_REQUIRED = "new_required_params"
REASON_AMBIGUOUS = "ambiguous"
REASON_KIND_UNCONFIRMED = "kind_unconfirmed"
REASON_NO_TARGET = "no_target"           # Standalone: noch keine Zielmaschine gewaehlt

SCAN_COMPLETE = "complete"
SCAN_PARTIAL = "partial"
SCAN_CONFLICTING = "conflicting"
SCAN_UNREACHABLE = "config_unreachable"
SCAN_INVALID = "config_invalid"


# ---------------------------------------------------------------------------
# Ermittlung
# ---------------------------------------------------------------------------

@dataclass
class ScanResult:
    static: reader.ReadResult
    runtime: reader.RuntimeSnapshot
    sync: Optional[reader.SyncInterface]
    fingerprint: Optional[ident.Fingerprint]
    readings: Dict[str, Reading]
    conflicts: List[reader.Conflict]
    outcome: str
    runtime_note: str = ""

    @property
    def usable(self) -> bool:
        return self.outcome in (SCAN_COMPLETE, SCAN_PARTIAL, SCAN_CONFLICTING)


def combine_readings(static: reader.ReadResult, runtime_readings: Mapping[str, Reading]) -> Tuple[Dict[str, Reading], List[reader.Conflict]]:
    """Statische und Laufzeitwerte zusammenfuehren: gleiche Werte -> `live`; Abweichung -> Laufzeitwert, `ini_inconsistent`,
    beide Quellen im Hinweis und als Konflikt. Statische Werte ohne Laufzeitgegenstueck bleiben `ini` (nie als `live` bestaetigt)."""
    merged = dict(static.readings)
    conflicts: List[reader.Conflict] = []
    for key, live in runtime_readings.items():
        ini_reading = static.readings.get(key)
        if ini_reading is None or ini_reading.value is None:
            merged[key] = live
        elif _same(ini_reading.value, live.value):
            merged[key] = Reading(live.value, "stat", f"{live.source_ref} = {ini_reading.source_ref}", "live" if ini_reading.reliability == "ini" else ini_reading.reliability)
        else:
            merged[key] = Reading(live.value, "stat", f"{live.source_ref} weicht ab von {ini_reading.source_ref} ({ini_reading.value})", "ini_inconsistent")
            conflicts.append(reader.Conflict(key, "static_vs_runtime", "statische INI und LinuxCNC-Laufzeit liefern verschiedene Werte",
                                             (("INI", ini_reading.value), ("Laufzeit", live.value))))
    return merged, conflicts


def _same(a, b) -> bool:
    if isinstance(a, (tuple, list)) and isinstance(b, (tuple, list)) and len(a) == len(b):
        return all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9)
    except (TypeError, ValueError):
        return a == b


def scan_configuration(ini_path: str, *, stat: object = None, use_runtime: bool = False,
                       runtime_ini: Optional[str] = None) -> ScanResult:
    """Ermittelt Maschinenparameter. Laufzeitwerte werden nur genutzt, wenn `use_runtime` gesetzt ist **und** der Status zu
    derselben INI gehoert (sonst wuerde ein fremder LinuxCNC-Lauf ein anderes Profil bestaetigen)."""
    static = reader.read_static_ini(ini_path)
    snap = reader.RuntimeSnapshot()
    note = ""
    sync = None
    fingerprint = None
    if static.ok:
        fingerprint = ident.compute_fingerprint(ini_path)
        sync = reader.scan_hal_text(static.hal_files, library_hint=any(("basic_sim" in n) for n in static.hal_files))
    if use_runtime:
        snap = reader.read_runtime(stat)
        if not snap.available:
            note = snap.error
        elif snap.ini_filename and ident.normalize_path(snap.ini_filename) != ident.normalize_path(ini_path):
            note = f"LinuxCNC laeuft mit anderer Konfiguration ({snap.ini_filename}) - Laufzeitwerte nicht uebernommen"
            snap = reader.RuntimeSnapshot(error=note)
    live = reader.runtime_readings(snap, static) if snap.available else {}
    readings, conflicts = combine_readings(static, live)
    conflicts = list(static.conflicts) + conflicts
    if not static.ok:
        missing = any(i.code == "not_found" for i in static.issues)
        outcome = SCAN_UNREACHABLE if missing or any(i.code in ("unreadable", "not_a_file") for i in static.issues) else SCAN_INVALID
        readings = {}
    elif conflicts:
        outcome = SCAN_CONFLICTING
    elif not static.complete:
        outcome = SCAN_PARTIAL
    else:
        outcome = SCAN_COMPLETE
    return ScanResult(static, snap, sync, fingerprint, readings, conflicts, outcome, note)


# ---------------------------------------------------------------------------
# Entscheidung beim Start
# ---------------------------------------------------------------------------

@dataclass
class StartupDecision:
    action: str                                   # "none" | "open_dialog" | "defer"
    reasons: List[str] = field(default_factory=list)
    status: str = ""                              # Statustext-Schluessel fuer die Statuszeile
    mode: str = "standalone"
    candidate: Optional[ident.TargetCandidate] = None
    resolution: Optional[ident.Resolution] = None
    profile: Optional[MachineProfile] = None
    notice: str = ""


class MachineProfileManager:
    def __init__(self, store: MachineProfileStore, mode: str, *, env: Optional[Dict[str, str]] = None,
                 now: Optional[Callable[[], str]] = None, linuxcnc_version: Optional[str] = None):
        if mode not in MODES:
            raise ValueError(f"unbekannter Betrieb {mode!r}")
        self.store = store
        self.mode = mode
        self.env = os.environ if env is None else env
        self._now = now or utc_now
        self.linuxcnc_version = linuxcnc_version

    # -- Zielmaschine ------------------------------------------------------------------
    def detect_target(self, *, stat_ini: Optional[str] = None) -> Tuple[Optional[ident.TargetCandidate], str]:
        """Eingebettet: aktive INI (nie eine gespeicherte). Standalone: zuletzt ausdruecklich gewaehlte INI, sofern erreichbar."""
        if self.mode == "embedded":
            path, note = ident.embedded_ini_path(self.env, stat_ini)
            if path is None:
                return None, note
            return ident.candidate_from_ini(path, origin="embedded", linuxcnc_version=self.linuxcnc_version), note
        selection = ident.load_selection(self.store.root)
        if selection is None or not selection.ini_path:
            return None, "noch keine Zielmaschine gewaehlt"
        if not os.path.isfile(selection.ini_path):
            return None, f"gewaehlte Konfiguration nicht mehr erreichbar: {selection.ini_path}"
        return ident.candidate_from_ini(selection.ini_path, origin="standalone", linuxcnc_version=self.linuxcnc_version), "gewaehlt"

    def choose_standalone_folder(self, folder: str) -> Tuple[List[str], List[Tuple[str, str]]]:
        """Geeignete INI-Dateien eines ausdruecklich gewaehlten Ordners (Auswahl/Speichern erst mit `confirm_standalone_target`)."""
        return ident.find_ini_files(folder)

    def confirm_standalone_target(self, ini_path: str, profile_id: Optional[str] = None) -> ident.TargetCandidate:
        """Speichert die ausdruecklich gewaehlte Zielmaschine fuer spaetere Starts."""
        if self.mode != "standalone":
            raise RuntimeError("Zielmaschinen-Auswahl nur im Standalone-Betrieb")
        candidate = ident.candidate_from_ini(ini_path, origin="standalone", linuxcnc_version=self.linuxcnc_version)
        ident.save_selection(self.store.root, ident.TargetSelection(profile_id, candidate.ini_path, os.path.dirname(candidate.ini_path), self._now()))
        return candidate

    # -- Profile ------------------------------------------------------------------------
    def valid_profiles(self) -> List[MachineProfile]:
        profiles = []
        for entry in self.store.list_profiles():
            if entry.status == "ok" and entry.id:
                try:
                    profiles.append(self.store.load(entry.id))
                except ProfileFileError:
                    continue
        return profiles

    def startup_decision(self, *, stat_ini: Optional[str] = None, busy: bool = False) -> StartupDecision:
        """Soll das Popup automatisch oeffnen? Nicht bei unveraendertem, gueltigem Profil; nie bei Momentanwerten;
        waehrend einer laufenden Bearbeitung nur `defer`."""
        decision = StartupDecision("none", mode=self.mode)
        candidate, notice = self.detect_target(stat_ini=stat_ini)
        decision.candidate, decision.notice = candidate, notice
        profiles = self.valid_profiles()
        reasons: List[str] = []
        if candidate is None:
            if self.mode == "standalone":
                selection = ident.load_selection(self.store.root)
                if selection is None or not selection.ini_path:
                    reasons.append(REASON_FIRST_USE if not profiles else REASON_NO_TARGET)
                else:
                    # ausdruecklich gewaehlte, aber nicht erreichbare Konfiguration: Profil bleibt, Status offline, kein Zwang zum Popup
                    decision.status = "offline"
                    stored = next((p for p in profiles if p.id == selection.profile_id), None)
                    decision.profile = stored
                    return decision
            else:
                decision.status = "target_unknown"            # sichtbar melden, nichts anderes verwenden
                reasons.append(REASON_NO_TARGET)
        else:
            resolution = ident.resolve_target(candidate, profiles)
            decision.resolution = resolution
            if resolution.kind == "new":
                reasons.append(REASON_FIRST_USE if not profiles else REASON_NEW_MACHINE)
            elif resolution.kind == "ambiguous":
                reasons.append(REASON_AMBIGUOUS)
            else:
                profile = next(p for p in profiles if p.id == resolution.profile_id)
                decision.profile = profile
                if resolution.kind == "changed":
                    failed = profile.target.extra.get("scan_status") or {}
                    if not (isinstance(failed, dict) and failed.get("ok") is False and failed.get("fingerprint") == candidate.fingerprint.value):
                        reasons.append(REASON_CONFIG_CHANGED)       # keine Dauerschleife bei bereits gescheiterter Ermittlung
                if profile.new_required_since():
                    reasons.append(REASON_NEW_REQUIRED)
                if profile.kind == "unknown" and not profile.target.extra.get("kind_confirmed"):
                    reasons.append(REASON_KIND_UNCONFIRMED)
                decision.status = "ok" if not reasons else ""
        if reasons:
            decision.reasons = reasons
            decision.action = "defer" if busy else "open_dialog"
        return decision

    def new_profile_for(self, candidate: ident.TargetCandidate, name: Optional[str] = None, *, kind: Optional[str] = None) -> MachineProfile:
        """Neues, noch ungespeichertes Profil fuer eine Zielmaschine (Maschinenart: Hinweis, nie `real` ohne Bestaetigung)."""
        profile = MachineProfile.new(name or candidate.machine_name or os.path.basename(candidate.ini_path), kind or candidate.kind_hint, now=self._now)
        self._set_target(profile, candidate)
        return profile

    def _set_target(self, profile: MachineProfile, candidate: ident.TargetCandidate) -> None:
        t = profile.target
        t.ini_path, t.origin, t.machine_name = candidate.ini_path, candidate.origin, candidate.machine_name or t.machine_name
        t.config_fingerprint = candidate.fingerprint.value
        t.linuxcnc_version = candidate.linuxcnc_version or t.linuxcnc_version

    # -- Ermittlung anwenden ---------------------------------------------------------------------------
    def apply_scan(self, profile: MachineProfile, scan: ScanResult, candidate: Optional[ident.TargetCandidate] = None) -> UpdateReport:
        """Uebertraegt eine Ermittlung in `profile` (im Speicher; Speichern ist Sache des Aufrufers/Dialogs).

        Erfolg/Teilerfolg: `update_auto` (Benutzerwerte bleiben, neue/entfallene Ueberschreitungen im Bericht), Fingerprint, Zeitpunkt.
        Nicht erreichbar/fehlerhaft: Maschinenwerte werden `stored` (nicht mehr aktuell), nichts geht verloren, Status wird vermerkt."""
        stamp = self._now()
        if not scan.usable:
            report = UpdateReport()
            report.unavailable = profile.demote_to_stored(now=self._now)
            profile.target.extra["scan_status"] = {"ok": False, "outcome": scan.outcome, "at": stamp,
                                                   "fingerprint": candidate.fingerprint.value if candidate else (scan.fingerprint.value if scan.fingerprint else None)}
            return report
        report = profile.update_auto(scan.readings, scan_mode="live" if scan.runtime.available else "ini", read_at=stamp, now=self._now)
        if candidate is not None:
            self._set_target(profile, candidate)
        elif scan.fingerprint is not None:
            profile.target.config_fingerprint = scan.fingerprint.value
            profile.target.ini_path = scan.static.ini_path
        if scan.static.machine_name:
            profile.target.machine_name = scan.static.machine_name
        profile.target.extra["scan_status"] = {"ok": True, "outcome": scan.outcome, "at": stamp,
                                               "fingerprint": scan.fingerprint.value if scan.fingerprint else None,
                                               "conflicts": [c.key for c in scan.conflicts]}
        profile.definitions_version = max(profile.definitions_version, profile.newest_definition_version())
        return report

    # -- Zentrale Schnittstelle fuer Generator und Pruefungen --------------------------------------------------------------------
    def machine_context(self, profile: Optional[MachineProfile], *, stat_ini: Optional[str] = None) -> "MachineContext":
        return build_machine_context(self, profile, stat_ini=stat_ini)


# ---------------------------------------------------------------------------
# Kontext fuer die spaetere Grenzwertpruefung
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MachineContext:
    """Was die spaetere maschinenspezifische Pruefung wissen muss. Kein Nachweis der Ausfuehrbarkeit eines NC-Programms.

    `basis`: `active_configuration` (eingebettet/gewaehlte INI erreichbar, Fingerprint verglichen), `profile_only` (Profil ohne erreichbare
    Konfiguration: gespeicherte/importierte Werte), `none` (kein Profil)."""
    basis: str
    profile_id: Optional[str]
    profile_name: Optional[str]
    kind: Optional[str]
    config_fingerprint: Optional[str]
    active_fingerprint: Optional[str]
    config_matches: Optional[bool]
    effective: Mapping[str, EffectiveValue]
    needs_recheck: bool
    recheck_reasons: Tuple[str, ...]
    exceedances: Tuple[str, ...]

    def limit(self, key: str) -> EffectiveValue:
        return self.effective[key]


def build_machine_context(manager: MachineProfileManager, profile: Optional[MachineProfile], *, stat_ini: Optional[str] = None) -> MachineContext:
    if profile is None:
        return MachineContext("none", None, None, None, None, None, None, {}, True, ("no_profile",), ())
    reasons: List[str] = []
    candidate, _note = manager.detect_target(stat_ini=stat_ini)
    active_fp = candidate.fingerprint.value if candidate else None
    matches: Optional[bool] = None
    basis = "profile_only"
    if candidate is not None:
        resolution = ident.resolve_target(candidate, [profile])
        if resolution.kind in ("match", "changed") and resolution.profile_id == profile.id:
            basis = "active_configuration"
            matches = resolution.kind == "match"
            if not matches:
                reasons.append("config_changed")
        else:
            reasons.append("other_machine")
    else:
        reasons.append("configuration_unreachable")
    states = profile.evaluate_all()
    if any(ev.machine_reliability == "stored" for ev in states.values()):
        reasons.append("stored_values")
    if any(ev.status == "invalid" for ev in states.values()):
        reasons.append("invalid_parameters")
    if profile.new_required_since():
        reasons.append("new_required_params")
    exceed = tuple(key for key, ev in states.items() if ev.exceeds)
    return MachineContext(basis, profile.id, profile.name, profile.kind, profile.target.config_fingerprint, active_fp, matches, states,
                          bool(reasons), tuple(reasons), exceed)


# ---------------------------------------------------------------------------
# Bearbeitung (Arbeitskopie fuer den Dialog)
# ---------------------------------------------------------------------------

_BOOL_TRUE = {"1", "true", "yes", "y", "ja", "j", "si", "sí", "s", "wahr", "an", "ein", "on"}
_BOOL_FALSE = {"0", "false", "no", "n", "nein", "off", "aus", "falso"}
_RANGE_SPLIT = re.compile(r"\s*(?:\.\.|;|\s+bis\s+|\s+to\s+|\s+a\s+|\s+…\s+)\s*", re.IGNORECASE)


def parse_user_text(defn: ParamDef, text: str):
    """Text aus dem Eingabefeld -> Wert. Leerer Text: `None` (Benutzerwert entfernen). Wirft `ProfileValueError` bei Unsinn."""
    raw = (text or "").strip()
    if not raw:
        return None
    key = defn.key
    if defn.dtype == "bool":
        word = raw.lower()
        if word in _BOOL_TRUE:
            return True
        if word in _BOOL_FALSE:
            return False
        raise ProfileValueError("type", key, "ja/nein erwartet")

    def number(part: str):
        part = part.strip().replace(",", ".")
        try:
            value = float(part)
        except ValueError:
            raise ProfileValueError("type", key, f"Zahl erwartet: {part!r}") from None
        if not math.isfinite(value):
            raise ProfileValueError("not_finite", key)
        return int(value) if defn.dtype == "int" and value == int(value) else value

    if defn.kind == "range":
        parts = [p for p in _RANGE_SPLIT.split(raw) if p != ""]
        if len(parts) != 2:
            parts = [p for p in re.split(r"\s+", raw.replace(",", ".")) if p]
        if len(parts) != 2:
            raise ProfileValueError("type", key, "Bereich 'unten .. oben' erwartet")
        return (number(parts[0]), number(parts[1]))
    return number(raw)


@dataclass(frozen=True)
class Change:
    key: str
    kind: str          # "user_set" | "user_changed" | "user_cleared" | "machine_changed" | "machine_added" | "machine_unavailable"
    old: object
    new: object


class ProfileEditSession:
    """Arbeitskopie eines Profils. Der Original-Datensatz wird bis `save()` nie veraendert; Abbrechen verwirft alles."""

    def __init__(self, store: MachineProfileStore, original: MachineProfile):
        self.store = store
        self.original = original
        self.working = MachineProfile.from_dict(original.to_dict(), registry=original.registry)
        self.last_error: Optional[str] = None
        self.last_report: Optional[UpdateReport] = None

    # -- Bearbeiten -----------------------------------------------------------------
    def set_user_text(self, key: str, text: str) -> Tuple[bool, str, Optional[EffectiveValue]]:
        """Setzt/entfernt einen Benutzerwert aus Text. Rueckgabe (ok, Fehlercode, Zustand). Bei Fehler bleibt der Wert unveraendert."""
        defn = self.working.registry[key]
        try:
            value = parse_user_text(defn, text)
            if value is None:
                self.working.clear_user(key)
                return True, "", self.working.evaluate(key)
            return True, "", self.working.set_user(key, value)
        except ProfileValueError as exc:
            return False, exc.code, self.working.evaluate(key)

    def clear_user(self, key: str) -> None:
        self.working.clear_user(key)

    def clear_all_user(self) -> List[str]:
        keys = [k for k, r in self.working.records.items() if r.user is not None]
        for key in keys:
            self.working.clear_user(key)
        return keys

    def rename(self, name: str) -> None:
        self.working.rename(name)

    def set_kind(self, kind: str) -> None:
        from .machine_profile import KINDS, ProfileFormatError
        if kind not in KINDS:
            raise ProfileFormatError("kind", kind)
        self.working.kind = kind
        self.working.target.extra["kind_confirmed"] = True

    def apply_scan(self, manager: MachineProfileManager, scan: ScanResult, candidate: Optional[ident.TargetCandidate] = None) -> UpdateReport:
        """Ermittlung in die Arbeitskopie uebernehmen (Benutzerwerte bleiben; noch nicht gespeichert)."""
        self.last_report = manager.apply_scan(self.working, scan, candidate)
        return self.last_report

    # -- Pruefen ----------------------------------------------------------------------
    def evaluate_all(self) -> Dict[str, EffectiveValue]:
        return self.working.evaluate_all()

    def pending_confirmations(self) -> List[EffectiveValue]:
        return self.working.unacknowledged_exceedances()

    def invalid(self) -> List[EffectiveValue]:
        return self.working.invalid_parameters()

    def changes(self) -> List[Change]:
        out: List[Change] = []
        keys = sorted(set(self.original.records) | set(self.working.records))
        for key in keys:
            a, b = self.original.records.get(key), self.working.records.get(key)
            old_u, new_u = (a.user.value if a and a.user else None), (b.user.value if b and b.user else None)
            if old_u != new_u:
                kind = "user_set" if old_u is None else ("user_cleared" if new_u is None else "user_changed")
                out.append(Change(key, kind, old_u, new_u))
            old_m, new_m = (a.auto.value if a and a.auto else None), (b.auto.value if b and b.auto else None)
            old_r, new_r = (a.auto.reliability if a and a.auto else None), (b.auto.reliability if b and b.auto else None)
            if old_m != new_m:
                out.append(Change(key, "machine_added" if old_m is None else "machine_changed", old_m, new_m))
            elif old_r != new_r and old_m is not None and new_r == "stored":
                out.append(Change(key, "machine_unavailable", old_m, new_m))
        return out

    @property
    def dirty(self) -> bool:
        return bool(self.changes()) or self.original.name != self.working.name or self.original.kind != self.working.kind \
            or self.original.target.config_fingerprint != self.working.target.config_fingerprint or self.original.target.extra != self.working.target.extra

    # -- Speichern ---------------------------------------------------------------------
    def save(self, acknowledged: Iterable[str] = ()) -> bool:
        """Speichert die Arbeitskopie atomar. Bei Fehlern bleiben Arbeitskopie und Original erhalten (`last_error` erklaert)."""
        self.last_error = None
        try:
            # nach der Durchsicht gilt der aktuelle Definitionsstand als bekannt (neue Pflichtparameter oeffnen das Popup nur einmal)
            self.working.definitions_version = max(self.working.definitions_version, self.working.newest_definition_version())
            self.store.save(self.working, acknowledged=acknowledged)
        except NeedsConfirmation as exc:
            self.last_error = "confirmation_required:" + ",".join(exc.keys)
            return False
        except ProfileFileError as exc:
            self.last_error = f"file:{exc.code}"
            return False
        except OSError as exc:
            self.last_error = f"io:{exc.strerror or exc}"
            return False
        except Exception as exc:     # ProfileFormatError u. a.: nichts speichern, Werte nicht verlieren
            self.last_error = f"invalid:{getattr(exc, 'code', type(exc).__name__)}"
            return False
        self.original = MachineProfile.from_dict(self.working.to_dict(), registry=self.working.registry)
        return True


class StartupDialogLock:
    """Prozessuebergreifende Sperre fuer das automatische Start-Popup.

    Ursache des doppelten Dialogs beim eingebetteten Start: qtvcp instanziiert ein eingebettetes Panel in JEDEM qtvcp-Prozess mit
    derselben INI (z. B. Handrad-Fenster per `loadusr qtvcp ...` in der HAL-Datei). Jeder Prozess oeffnete sein eigenes Popup; zwei
    Speicherungen ergaben zwei Profile fuer denselben INI-Pfad ("Zuordnung nicht eindeutig"). Jetzt oeffnet nur der Prozess, der die
    Sperre erhaelt, das Popup; die anderen laden das Profil ohne Dialog (nichts wird unterdrueckt, sie zeigen ihn nur nicht ein
    zweites Mal). Die Sperre (flock) faellt beim Prozessende automatisch weg."""

    def __init__(self, root: str):
        self.path = os.path.join(root, ".startup-dialog.lock")
        self._fd = None

    def acquire(self) -> bool:
        try:
            import fcntl
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.close(fd)
                return False
            self._fd = fd
            return True
        except Exception:
            return True          # ohne Sperrmoeglichkeit wie bisher verfahren (Dialog zeigen), nie Dialoge verschlucken

    def release(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)          # gibt die flock frei
            finally:
                self._fd = None
