from __future__ import annotations

from typing import Callable, Dict, List

from .gcode_utils import LocalizedValueError
from .model import Operation


def generate_keyway_gcode(
    op: Operation,
    settings: Dict[str, object] | None,
    *,
    require: Callable[[Dict[str, object], List[str], str], None],
    require_positive: Callable[[Dict[str, object], List[str], str], None],
) -> List[str]:
    # Keilnut hat noch keine G-Code-Erzeugung. Ein vorhandener Schritt (altes Projekt) sperrt die Programmerzeugung
    # mit einer verstaendlichen Meldung; er wird nie stillschweigend ausgelassen.
    raise LocalizedValueError("message.keyway.unsupported")
