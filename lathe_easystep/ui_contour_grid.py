"""Raster/Fang und grafische Konturpunkt-Bearbeitung in der Vorschau
(2026-10-04): Verdrahtung der Bedienelemente mit LathePreviewWidget und der
Kontur-Tabelle.

Raster, Fang, Rasterweite und Bearbeitungsmodus sind reine Bedien-
einstellungen (QSettings, nicht Teil der .lse): sie aendern keine
Werkstueckkoordinate. Nur ein Klick bzw. Ziehen im Kontur-Reiter schreibt einen
Punkt - ueber dieselbe Abbildung wie die Geometrie (preview_geometry)."""
from __future__ import annotations

import logging

from qtpy import QtCore

from .model import OpType
from .translations import TRANSLATIONS
from .ui_contour import contour_edit_add_point, contour_edit_move_point, contour_edit_points

_LOGGER = logging.getLogger(__name__)

SETTINGS_PREFIX = "LatheEasyStep/PreviewGrid/"
DEFAULT_STEP = "1"


def _settings():
    return QtCore.QSettings()


def _read_bool(settings, key: str) -> bool:
    value = settings.value(SETTINGS_PREFIX + key, False)
    return str(value).strip().lower() in ("1", "true", "yes")


def _apply(handler) -> None:
    preview = getattr(handler, "preview", None)
    if preview is None:
        return
    grid, snap = handler._preview_grid_button, handler._preview_snap_button
    edit, step_combo = handler._contour_edit_button, handler._preview_grid_step_combo
    preview.grid_enabled = bool(grid.isChecked()) if grid is not None else False
    preview.snap_enabled = bool(snap.isChecked()) if snap is not None else False
    preview.edit_enabled = bool(edit.isChecked()) if edit is not None else False
    try:
        preview.grid_step = float(step_combo.currentData()) if step_combo is not None else 1.0
    except (TypeError, ValueError):
        preview.grid_step = 1.0
    preview.update()


def _store(handler) -> None:
    try:
        settings = _settings()
        for key, widget in (("grid", handler._preview_grid_button), ("snap", handler._preview_snap_button),
                            ("edit", handler._contour_edit_button)):
            if widget is not None:
                settings.setValue(SETTINGS_PREFIX + key, bool(widget.isChecked()))
        combo = handler._preview_grid_step_combo
        if combo is not None and combo.currentData() is not None:
            settings.setValue(SETTINGS_PREFIX + "step", str(combo.currentData()))
    except Exception as exc:
        _LOGGER.debug("[LatheEasyStep] %s: unexpected exception suppressed: %s", "contour_grid_store", exc)


def _changed(handler, *_args) -> None:
    _apply(handler)
    _store(handler)


def setup_contour_grid_controls(handler) -> None:
    if getattr(handler, "_contour_grid_setup_done", False) or getattr(handler, "preview", None) is None:
        return
    lookup = handler._get_widget_by_name
    handler._preview_grid_button = lookup("btn_preview_grid")
    handler._preview_snap_button = lookup("btn_preview_snap")
    handler._contour_edit_button = lookup("btn_contour_edit_points")
    handler._preview_grid_step_combo = lookup("preview_grid_step")
    settings = _settings()
    combo = handler._preview_grid_step_combo
    if combo is not None:
        if combo.count() == 0:
            lang = handler._current_language_code() if hasattr(handler, "_current_language_code") else "de"
            combo.blockSignals(True)
            for text, value in TRANSLATIONS.combo_items("preview_grid_step", lang):
                combo.addItem(text, value)
            combo.blockSignals(False)
        wanted = str(settings.value(SETTINGS_PREFIX + "step", DEFAULT_STEP))
        index = combo.findData(wanted)
        if index < 0:
            index = combo.findData(DEFAULT_STEP)
        if index >= 0:
            combo.setCurrentIndex(index)
        combo.currentIndexChanged.connect(lambda *_a: _changed(handler))
    for key, widget in (("grid", handler._preview_grid_button), ("snap", handler._preview_snap_button),
                        ("edit", handler._contour_edit_button)):
        if widget is None:
            continue
        widget.setChecked(_read_bool(settings, key))
        widget.toggled.connect(lambda *_a: _changed(handler))
    preview = handler.preview
    preview.edit_points_provider = lambda: contour_edit_points(handler)
    preview.edit_active_check = lambda: handler._current_op_type() == OpType.CONTOUR
    preview.on_edit_add_point = lambda x, z: contour_edit_add_point(handler, x, z)
    preview.on_edit_move_point = lambda index, x, z: contour_edit_move_point(handler, index, x, z)
    _apply(handler)
    handler._contour_grid_setup_done = True
