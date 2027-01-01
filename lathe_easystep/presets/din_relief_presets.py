"""Gewindegroessen fuer das Konturmerkmal "DIN-Freistich" (Auswahlliste und Regelsteigung).

Dieses Modul enthaelt KEINE Freistichmasse: die Geometrie des DIN-76-1-Freistichs kommt ausschliesslich
aus `undercut_feature.din76_feature` (Tabellen in `din76_undercut`). Rechteck-Presets (Breite/Tiefe/Uebergang)
und eine zweite Maßtabelle gibt es nicht; hier steht nur die Zuordnung "Gewindegroesse -> Nenndurchmesser und Steigung" aus
den Gewinde-Presets (`thread_presets.METRIC_THREAD_PRESETS`).
"""
from __future__ import annotations

from typing import List, Tuple

from .thread_presets import METRIC_THREAD_PRESETS


def relief_thread_sizes() -> List[str]:
    """Auswahlliste der Konturtabelle: die metrischen Regelgewinde der Gewinde-Presets, nach Durchmesser sortiert."""
    return [label for label, _diameter, _pitch in sorted(METRIC_THREAD_PRESETS, key=lambda item: item[1])]


def preset_thread_size(size: object) -> Tuple[float, float] | None:
    """(Nenndurchmesser, Steigung) einer Regelgewinde-Groesse wie "M12"; unbekannt -> None."""
    text = str(size or "").strip().upper()
    for label, diameter, pitch in METRIC_THREAD_PRESETS:
        if label.upper() == text:
            return float(diameter), float(pitch)
    return None
