"""Qt-freier Zugang des Panels zu den Maschinengrenzen.

`ui_flow`/`ui_machine_check` holen Grenzen und Offsets nur hierueber: solange das Profilsystem im Panel nicht aktiv ist (Tests
ohne Maschinenprofil, Standalone ohne Start), wird weder Qt noch `ui_machine_profile` geladen und die Erzeugung laeuft ohne Maschinenpruefung."""
from __future__ import annotations

from typing import Dict, Optional

from .machine_limits import MachineLimits


def _profile_system_active(handler) -> bool:
    return (getattr(handler, "_machine_profile", None) is not None or bool(getattr(handler, "_machine_state", ""))
            or getattr(handler, "_machine_limits_override", None) is not None)


def current_machine_limits(handler) -> Optional[MachineLimits]:
    forced = getattr(handler, "_machine_limits_override", None)
    if forced is not None:
        return forced
    if not _profile_system_active(handler):
        return None
    from .ui_machine_profile import current_machine_limits as resolve
    return resolve(handler)


def current_work_offsets(handler) -> Dict[str, float]:
    forced = getattr(handler, "_work_offsets_override", None)
    if forced is not None:
        return dict(forced)
    if not _profile_system_active(handler):
        return {}
    from .ui_machine_profile import current_work_offsets as resolve
    return resolve(handler)


__all__ = ["current_machine_limits", "current_work_offsets"]
