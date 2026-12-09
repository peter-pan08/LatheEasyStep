"""Maschinenprofil-Zuordnung zu Projekten (LES-055, MP-7). Qt-frei.

Das `.lse`-Projekt traegt nur eine **Referenz** (`machine_ref`), keine Maschinenwerte:
`{"profile_id", "profile_name", "config_fingerprint", "kind"}`. Das Oeffnen und Bearbeiten ist unabhaengig vom Ergebnis des
Vergleichs immer moeglich; eine Zuordnung ist noch kein Nachweis, dass das Programm fuer diese Maschine geprueft wurde.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Mapping, Optional, Sequence

from .machine_profile import MachineProfile, is_valid_profile_id

REF_KEYS = ("profile_id", "profile_name", "config_fingerprint", "kind")

# Vergleichsergebnisse (Projekt <-> aktive Zielmaschine)
STATUS_MATCH = "match"
STATUS_CONFIG_CHANGED = "config_changed"
STATUS_OTHER_MACHINE = "other_machine"
STATUS_PROFILE_MISSING = "profile_missing"
STATUS_NO_REFERENCE = "no_reference"
STATUS_OFFLINE = "offline"
STATUS_NO_ACTIVE_TARGET = "no_active_target"     # keine aktive Zielmaschine (z. B. Standalone ohne Auswahl): Vergleich nicht moeglich


def machine_ref_from_profile(profile: MachineProfile) -> Dict[str, object]:
    return {"profile_id": profile.id, "profile_name": profile.name,
            "config_fingerprint": profile.target.config_fingerprint, "kind": profile.kind}


def validate_machine_ref(ref: object) -> Optional[Dict[str, object]]:
    """Gibt eine bereinigte Referenz zurueck oder `None` (keine/ungueltige Referenz). Unbekannte Felder bleiben erhalten."""
    if not isinstance(ref, Mapping) or not is_valid_profile_id(ref.get("profile_id")):
        return None
    out = dict(ref)
    for key in ("profile_name", "config_fingerprint", "kind"):
        if out.get(key) is not None and not isinstance(out[key], str):
            out[key] = None
    return out


@dataclass(frozen=True)
class ProjectMachineStatus:
    status: str
    ref: Optional[Dict[str, object]]
    active_profile_id: Optional[str] = None
    detail: str = ""

    @property
    def checked_for_machine(self) -> bool:
        """Bleibt immer False: die Profilzuordnung weist die Ausfuehrbarkeit eines NC-Programms nicht nach (MP-4/MP-5)."""
        return False


def compare_project_ref(ref: object, *, active_profile: Optional[MachineProfile], active_fingerprint: Optional[str],
                        known_profile_ids: Sequence[str], active_reachable: bool = True) -> ProjectMachineStatus:
    """Vergleicht die Projektreferenz mit der aktiven Zielmaschine.

    * keine Referenz: `no_reference`;
    * Profil unbekannt: `profile_missing`;
    * kein aktives Profil: `no_active_target`;
    * anderes Profil: `other_machine`;
    * gleiches Profil, Konfiguration (Fingerprint) abweichend: `config_changed`;
    * gleiches Profil, Konfiguration nicht erreichbar: `offline`; sonst `match`."""
    clean = validate_machine_ref(ref)
    if clean is None:
        return ProjectMachineStatus(STATUS_NO_REFERENCE, None)
    pid = clean["profile_id"]
    if pid not in known_profile_ids:
        return ProjectMachineStatus(STATUS_PROFILE_MISSING, clean, active_profile.id if active_profile else None,
                                    f"Profil {clean.get('profile_name') or pid} nicht vorhanden")
    if active_profile is None:
        return ProjectMachineStatus(STATUS_NO_ACTIVE_TARGET, clean)
    if active_profile.id != pid:
        return ProjectMachineStatus(STATUS_OTHER_MACHINE, clean, active_profile.id,
                                    f"Projekt: {clean.get('profile_name')}; aktiv: {active_profile.name}")
    if not active_reachable:
        return ProjectMachineStatus(STATUS_OFFLINE, clean, active_profile.id)
    ref_fp = clean.get("config_fingerprint")
    if ref_fp and active_fingerprint and ref_fp != active_fingerprint:
        return ProjectMachineStatus(STATUS_CONFIG_CHANGED, clean, active_profile.id, "Maschinenkonfiguration seit dem Speichern des Projekts geaendert")
    return ProjectMachineStatus(STATUS_MATCH, clean, active_profile.id)
