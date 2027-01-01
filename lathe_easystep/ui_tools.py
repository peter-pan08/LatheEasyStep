from __future__ import annotations

import os
import re

from qtpy import QtCore, QtGui, QtWidgets

from .tool_logic import tool_preview_tooltip
from .translations import TRANSLATIONS
from .ui_helpers import translate as _tr


def handle_load_tool_table(handler) -> None:
    """Load tool table and refresh all tool widgets."""
    try:
        settings = QtCore.QSettings()
        default_path = handler._dialog_start_dir(
            settings,
            "LatheEasyStep/ToolTableLastDir",
            "LatheEasyStep/LastDialogDir",
            "LatheEasyStep/ToolTablePath",
        )
        filepath, _ = QtWidgets.QFileDialog.getOpenFileName(
            handler.root_widget,
            _tr(handler, "dialog.tool_table.load.title"),
            default_path,
            _tr(handler, "dialog.tool_table.load.filter"),
        )
        if not filepath:
            return

        tools, missing_iso = handler._parse_tool_table(filepath)
        if not tools:
            # Bisherige Tabelle und gespeicherter Pfad bleiben unveraendert.
            QtWidgets.QMessageBox.critical(
                handler.root_widget or None,
                _tr(handler, "dialog.app.title"),
                _tr(handler, "message.tool_table.empty", path=filepath),
            )
            return
        handler._tool_table.tools = tools
        handler._tool_table.missing_iso = missing_iso
        handler._populate_tool_combos(tools)
        handler._update_tool_previews()

        if handler.tool_table_path:
            handler.tool_table_path.setText(filepath)
            handler.tool_table_path.setCursorPosition(0)
        if handler.lbl_tool_table_path:
            handler.lbl_tool_table_path.setText(filepath)
        _set_tool_table_display(handler, filepath)

        settings.setValue("LatheEasyStep/ToolTablePath", filepath)
        handler._remember_dialog_path(
            settings,
            filepath,
            "LatheEasyStep/ToolTableLastDir",
            "LatheEasyStep/LastDialogDir",
        )
        QtWidgets.QMessageBox.information(
            handler.root_widget or None,
            _tr(handler, "dialog.app.title"),
            _tr(handler, "message.tool_table.loaded", count=len(tools)),
        )
        if missing_iso:
            formatted = ", ".join(f"T{num:02d}" for num in missing_iso)
            QtWidgets.QMessageBox.information(
                handler.root_widget or None,
                _tr(handler, "dialog.tool_table.iso_missing.title"),
                _tr(handler, "message.tool_table.iso_missing", tools=formatted),
            )
    except Exception as exc:
        QtWidgets.QMessageBox.critical(
            handler.root_widget or None,
            _tr(handler, "dialog.app.title"),
            _tr(handler, "message.tool_table.load_failed", error=exc),
        )


def default_tool_table_path() -> str:
    """`tool.tbl` im LinuxCNC-Konfigurationsordner (LatheEasyStep liegt in
    `<config>/macros/LatheEasyStep/lathe_easystep/`)."""
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "tool.tbl"))


def ini_tool_table_path() -> str | None:
    """`[EMCIO]TOOL_TABLE` der laufenden Maschinen-INI (LinuxCNC setzt
    `INI_FILE_NAME`), relativ zum INI-Ordner. Nur lesend."""
    ini = os.environ.get("INI_FILE_NAME") or ""
    if not ini or not os.path.isfile(ini):
        return None
    section = ""
    try:
        with open(ini, "r", encoding="utf-8", errors="replace") as handle:
            for raw in handle:
                line = raw.split("#", 1)[0].strip()
                if line.startswith("[") and line.endswith("]"):
                    section = line[1:-1].strip().upper()
                elif section == "EMCIO" and "=" in line:
                    key, value = (part.strip() for part in line.split("=", 1))
                    if key.upper() == "TOOL_TABLE" and value:
                        return os.path.abspath(os.path.join(os.path.dirname(ini), value))
    except OSError:
        return None
    return None


def _apply_loaded_tool_table(handler, filepath, tools, missing_iso) -> None:
    handler._tool_table.tools = tools
    handler._tool_table.missing_iso = missing_iso
    handler._populate_tool_combos(tools)
    handler._update_tool_previews()
    if handler.tool_table_path:
        handler.tool_table_path.setText(filepath)
        handler.tool_table_path.setCursorPosition(0)
    if handler.lbl_tool_table_path:
        handler.lbl_tool_table_path.setText(filepath)
    _set_tool_table_display(handler, filepath)


def auto_load_tool_table(handler) -> None:
    """Load the remembered/default tool table quietly during startup.

    Prioritaet: 1. vom Anwender ueber "Laden..." gewaehlte (gespeicherte)
    Tabelle, ausschliesslich - ist sie nicht mehr vorhanden oder nicht lesbar,
    wird das angezeigt und KEINE andere Tabelle stattdessen geladen; der
    gespeicherte Pfad bleibt unveraendert. 2. Ohne gespeicherte Auswahl die
    Tabelle der laufenden Maschinen-INI ([EMCIO]TOOL_TABLE, nur gelesen), dann
    der Konfigurationsordner. Diese Vorgaben werden NICHT als Anwenderwahl
    gespeichert. Die Tabelle selbst wird nie geschrieben."""
    if getattr(handler, "_tool_table_auto_loaded", False):
        return
    handler._tool_table_auto_loaded = True

    remembered = ""
    try:
        remembered = QtCore.QSettings().value("LatheEasyStep/ToolTablePath", "", type=str) or ""
    except Exception:
        pass

    if remembered:
        error = ""
        if not os.path.isfile(remembered):
            error = _tr(handler, "message.tool_table.missing", path=remembered)
        else:
            try:
                tools, missing_iso = handler._parse_tool_table(remembered)
            except Exception as exc:
                tools, missing_iso = {}, []
                error = _tr(handler, "message.tool_table.unreadable", path=remembered, error=exc)
            else:
                if not tools:
                    error = _tr(handler, "message.tool_table.empty", path=remembered)
        if error:
            _set_tool_table_display(handler, remembered, error)
            handler._log(f"[LatheEasyStep] {error}", level="warning")
            return
        _apply_loaded_tool_table(handler, remembered, tools, missing_iso)
        handler._log(f"[LatheEasyStep] Werkzeugtabelle automatisch geladen: {remembered}", level="info")
        return

    candidates: list[str] = []
    for default in (ini_tool_table_path(), default_tool_table_path()):
        if default and default not in candidates:
            candidates.append(default)
    for filepath in candidates:
        try:
            if not filepath or not os.path.exists(filepath):
                continue
            tools, missing_iso = handler._parse_tool_table(filepath)
            if not tools:
                continue
            _apply_loaded_tool_table(handler, filepath, tools, missing_iso)
            handler._log(f"[LatheEasyStep] Werkzeugtabelle automatisch geladen: {filepath}", level="info")
            return
        except Exception as exc:
            handler._log(f"[LatheEasyStep] auto-load tool.tbl fehlgeschlagen ({filepath}): {exc}", level="debug")


def populate_tool_combos(handler, tools) -> None:
    """Populate all tool comboboxes with the same set of tools."""
    handler._tool_table.set_tools(tools)
    sorted_tools = sorted(tools.values(), key=lambda t: t.t)
    if sorted_tools:
        items = []
        for tool in sorted_tools:
            extras = []
            # LinuxCNC: D = Durchmesser, Radius = D/2 (daher nicht
            # "⌀0.4 R0.4" fuer denselben D-Wert).
            if tool.d and tool.d > 0:
                extras.append(f"⌀{tool.d:.2f}".rstrip("0").rstrip(".") if tool.d % 1 else f"⌀{int(tool.d)}")
            if tool.radius_mm and tool.radius_mm > 0:
                extras.append(f"R{tool.radius_mm:.2f}".rstrip("0").rstrip("."))
            label_parts = [f"T{tool.t:02d}"]
            comment = (tool.comment or "").strip()
            if tool.iso_code:
                label_parts.append(tool.iso_code)
            elif comment:
                label_parts.append(comment.split(";")[0].strip())
            if extras:
                label_parts.append(f"({' '.join(extras)})")
            items.append((tool.t, " – ".join(label_parts)))
    else:
        items = []

    for combo_name in TOOL_COMBO_NAMES:
        combo = getattr(handler, combo_name, None)
        if combo is None:
            combo = handler._get_widget_by_name(combo_name)
        if combo is None or not hasattr(combo, "clear"):
            continue

        previous = combo.currentData() if hasattr(combo, "currentData") else None
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(_tr(handler, "runtime.tool.combo.select"), 0)
        for tool_no, text in items:
            combo.addItem(text, tool_no)

        if previous is not None:
            idx = combo.findData(previous)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        combo.blockSignals(False)


TOOL_COMBO_NAMES = (
    "face_tool", "drill_tool", "groove_tool", "thread_tool", "parting_tool", "parting_undercut_tool", "key_tool",
)


def retranslate_tool_combo_placeholders(handler) -> None:
    """Der Platzhalter "Werkzeug waehlen" (Eintrag 0, Wert 0) bleibt beim Sprachwechsel nicht in der alten Sprache.
    Nur der Text dieses Eintrags wird getauscht - Auswahl und Werkzeugeintraege bleiben unveraendert."""
    text = _tr(handler, "runtime.tool.combo.select")
    for name in TOOL_COMBO_NAMES:
        combo = getattr(handler, name, None)
        if combo is None:
            lookup = getattr(handler, "_get_widget_by_name", None)
            combo = lookup(name) if lookup else None
        if combo is None or not hasattr(combo, "setItemText") or combo.count() < 1:
            continue
        if combo.itemData(0) == 0 and combo.itemText(0) != text:
            combo.setItemText(0, text)


def update_tool_previews(handler) -> None:
    """Update tool preview images for all tool combos."""
    handler._ensure_tool_preview_widgets()
    handler._ensure_tool_preview_calibration_controls()
    handler._reposition_tool_preview_widgets()
    tool_combos = ["face_tool", "drill_tool", "groove_tool", "thread_tool", "parting_tool", "key_tool"]

    for combo_name in tool_combos:
        combo = getattr(handler, combo_name, None)
        img_label = getattr(handler, combo_name + "_img", None)
        if combo is None or img_label is None:
            continue
        handler._style_tool_preview_label(img_label)

        tool_num = handler._tool_number_from_combo(combo)
        tool = handler._tool_table.tools.get(tool_num)
        if tool:
            try:
                pixmap = handler._render_tool_preview(tool)
                scaled = pixmap.scaled(
                    max(1, img_label.width() - 6),
                    max(1, img_label.height() - 6),
                    QtCore.Qt.KeepAspectRatio,
                    QtCore.Qt.SmoothTransformation,
                )
                img_label.setPixmap(scaled)
                try:
                    img_label.setToolTip(tool_preview_tooltip(handler, tool))
                except Exception:
                    img_label.setToolTip("")
                img_label.setText("")
            except Exception as exc:
                handler._log(f"[LatheEasyStep] tool preview render failed for T{tool_num:02d}: {exc}", level="warning")
                lang = handler._current_language_code() if hasattr(handler, "_current_language_code") else "de"
                txt = TRANSLATIONS.tr("runtime.tool.preview.error", lang)
                img_label.setPixmap(handler._render_tool_placeholder(txt))
                img_label.setText("")
        else:
            lang = handler._current_language_code() if hasattr(handler, "_current_language_code") else "de"
            txt = TRANSLATIONS.tr("runtime.tool.preview.select", lang)
            img_label.setPixmap(handler._render_tool_placeholder(txt))
            img_label.setText("")


def ensure_tool_preview_widgets(handler) -> None:
    for combo_name in ("face_tool", "drill_tool", "groove_tool", "thread_tool", "parting_tool", "key_tool"):
        if getattr(handler, combo_name, None) is None:
            try:
                setattr(handler, combo_name, handler._get_widget_by_name(combo_name))
            except Exception:
                pass
    for img_name in ("face_tool_img", "drill_tool_img", "groove_tool_img", "thread_tool_img", "parting_tool_img"):
        if getattr(handler, img_name, None) is None:
            try:
                setattr(handler, img_name, handler._get_widget_by_name(img_name))
            except Exception:
                pass


def style_tool_preview_label(handler, img_label) -> None:
    try:
        min_sz = img_label.minimumSize()
        if min_sz.width() <= 0 or min_sz.height() <= 0:
            img_label.setMinimumSize(96, 96)
        max_sz = img_label.maximumSize()
        if max_sz.width() <= 0 or max_sz.height() <= 0:
            img_label.setMaximumSize(96, 96)
        img_label.setFrameShape(QtWidgets.QFrame.Box)
        img_label.setLineWidth(1)
        img_label.setMidLineWidth(0)
        img_label.setAlignment(QtCore.Qt.AlignCenter)
        img_label.setWordWrap(True)
        img_label.setScaledContents(False)
    except Exception:
        pass


def render_tool_placeholder(_handler, text: str):
    w, h = 96, 96
    pixmap = QtGui.QPixmap(w, h)
    pixmap.fill(QtGui.QColor("#f4f7fb"))

    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setPen(QtGui.QPen(QtGui.QColor("#7a8794"), 1, QtCore.Qt.DashLine))
    painter.drawRect(1, 1, w - 2, h - 2)
    painter.setPen(QtGui.QPen(QtGui.QColor("#9aa5b1"), 1))
    painter.drawLine(18, h - 24, w - 18, 24)
    painter.drawLine(18, 24, w - 18, h - 24)
    painter.setPen(QtGui.QPen(QtGui.QColor("#2d3748"), 1))
    painter.setFont(QtGui.QFont("Arial", 8))
    painter.drawText(QtCore.QRectF(8, h - 30, w - 16, 24), QtCore.Qt.AlignCenter, text)
    painter.end()
    return pixmap


def tool_number_from_combo(_handler, combo) -> int:
    if combo is None:
        return 0
    try:
        data = combo.currentData()
    except Exception:
        data = None

    if isinstance(data, (int, float)):
        try:
            n = int(data)
            if n > 0:
                return n
        except Exception:
            pass

    if isinstance(data, str):
        m = re.search(r"\bT\s*(\d+)\b", data, re.IGNORECASE)
        if not m:
            m = re.search(r"(\d+)", data)
        if m:
            try:
                n = int(m.group(1))
                if n > 0:
                    return n
            except Exception:
                pass

    try:
        txt = combo.currentText() or ""
    except Exception:
        txt = ""
    m = re.search(r"\bT\s*(\d+)\b", txt, re.IGNORECASE)
    if m:
        try:
            n = int(m.group(1))
            if n > 0:
                return n
        except Exception:
            pass
    return 0


def reposition_tool_preview_widgets(handler) -> None:
    if getattr(handler, "_tool_preview_repositioned", False):
        return
    handler._ensure_tool_preview_widgets()

    pairs = [
        ("face_tool", "face_tool_img"),
        ("drill_tool", "drill_tool_img"),
        ("groove_tool", "groove_tool_img"),
        ("thread_tool", "thread_tool_img"),
        ("parting_tool", "parting_tool_img"),
    ]

    moved_any = False
    for combo_name, img_name in pairs:
        combo = getattr(handler, combo_name, None)
        img_label = getattr(handler, img_name, None)
        if combo is None or img_label is None:
            continue
        parent = combo.parentWidget()
        if parent is None:
            continue
        layout = parent.layout()
        if not isinstance(layout, QtWidgets.QFormLayout):
            continue

        row, _role = layout.getWidgetPosition(combo)
        if row < 0:
            continue

        try:
            layout.removeWidget(img_label)
        except Exception:
            pass

        target_row = row + 1
        while layout.itemAt(target_row, QtWidgets.QFormLayout.FieldRole) is not None:
            target_row += 1

        layout.setWidget(target_row, QtWidgets.QFormLayout.FieldRole, img_label)
        handler._style_tool_preview_label(img_label)
        try:
            img_label.show()
        except Exception:
            pass
        moved_any = True

    if moved_any:
        handler._tool_preview_repositioned = True


def ensure_tool_preview_calibration_controls(handler) -> None:
    if getattr(handler, "_tool_preview_calibration_ready", False):
        return
    try:
        existing_offset = handler._get_widget_by_name("tool_preview_orient_offset")
    except Exception:
        existing_offset = None
    try:
        existing_mirror = handler._get_widget_by_name("tool_preview_orient_mirror")
    except Exception:
        existing_mirror = None
    try:
        existing_label = handler._get_widget_by_name("label_tool_preview_orientation")
    except Exception:
        existing_label = None

    if existing_offset is not None and existing_mirror is not None:
        handler.tool_preview_orient_offset = existing_offset
        handler.tool_preview_orient_mirror = existing_mirror
        handler.tool_preview_orient_label = existing_label
        handler._apply_tool_preview_calibration_settings_to_controls()
        handler._tool_preview_calibration_ready = True
        return

    tool_path = getattr(handler, "tool_table_path", None) or handler._get_widget_by_name("tool_table_path")
    load_btn = getattr(handler, "btn_load_tool_table", None) or handler._get_widget_by_name("btn_load_tool_table")

    parent = None
    if tool_path is not None:
        parent = tool_path.parentWidget()
    if parent is None and load_btn is not None:
        parent = load_btn.parentWidget()
    if parent is None:
        return

    layout = parent.layout()
    if layout is None:
        return

    label = QtWidgets.QLabel(parent)
    label.setObjectName("label_tool_preview_orientation")
    label.setProperty("text_key", "runtime.tool.preview.orientation")
    label.setText(_tr(handler, "runtime.tool.preview.orientation"))

    row_widget = QtWidgets.QWidget(parent)
    row_widget.setObjectName("tool_preview_orientation_row")
    row_layout = QtWidgets.QHBoxLayout(row_widget)
    row_layout.setContentsMargins(0, 0, 0, 0)
    row_layout.setSpacing(8)

    offset = QtWidgets.QDoubleSpinBox(row_widget)
    offset.setObjectName("tool_preview_orient_offset")
    offset.setRange(-360.0, 360.0)
    offset.setSingleStep(5.0)
    offset.setDecimals(1)
    offset.setSuffix(" °")
    offset.setProperty("tooltip_key", "runtime.tool.preview.orientation_offset.tooltip")
    offset.setToolTip(_tr(handler, "runtime.tool.preview.orientation_offset.tooltip"))

    mirror = QtWidgets.QCheckBox(row_widget)
    mirror.setObjectName("tool_preview_orient_mirror")
    mirror.setProperty("text_key", "runtime.tool.preview.mirror")
    mirror.setProperty("tooltip_key", "runtime.tool.preview.mirror.tooltip")
    mirror.setText(_tr(handler, "runtime.tool.preview.mirror"))
    mirror.setToolTip(_tr(handler, "runtime.tool.preview.mirror.tooltip"))

    row_layout.addWidget(offset)
    row_layout.addWidget(mirror)
    row_layout.addStretch(1)

    inserted = False
    if isinstance(layout, QtWidgets.QFormLayout):
        insert_row = layout.rowCount()
        layout.insertRow(insert_row, label, row_widget)
        inserted = True
    elif isinstance(layout, QtWidgets.QGridLayout):
        row = layout.rowCount()
        layout.addWidget(label, row, 0)
        layout.addWidget(row_widget, row, 1)
        inserted = True

    if not inserted:
        try:
            label.setParent(None)
            row_widget.setParent(None)
        except Exception:
            pass
        return

    handler.tool_preview_orient_offset = offset
    handler.tool_preview_orient_mirror = mirror
    handler.tool_preview_orient_label = label
    handler._apply_tool_preview_calibration_settings_to_controls()
    handler._tool_preview_calibration_ready = True

    try:
        offset.valueChanged.connect(handler._on_tool_preview_calibration_changed)
    except Exception:
        pass
    try:
        mirror.toggled.connect(handler._on_tool_preview_calibration_changed)
    except Exception:
        pass


def apply_tool_preview_calibration_settings_to_controls(_handler, offset_widget, mirror_widget) -> None:
    if offset_widget is None or mirror_widget is None:
        return
    try:
        settings = QtCore.QSettings()
        offset = float(settings.value("LatheEasyStep/ToolPreviewOrientationOffsetDeg", 0.0))
        mirror = bool(settings.value("LatheEasyStep/ToolPreviewOrientationMirror", False, type=bool))
    except Exception:
        offset = 0.0
        mirror = False

    try:
        offset_widget.blockSignals(True)
        offset_widget.setValue(offset)
        offset_widget.blockSignals(False)
    except Exception:
        pass
    try:
        mirror_widget.blockSignals(True)
        mirror_widget.setChecked(mirror)
        mirror_widget.blockSignals(False)
    except Exception:
        pass


def on_tool_preview_calibration_changed(handler) -> None:
    try:
        offset_widget = getattr(handler, "tool_preview_orient_offset", None)
        mirror_widget = getattr(handler, "tool_preview_orient_mirror", None)
        if offset_widget is None or mirror_widget is None:
            return
        offset = float(offset_widget.value())
        mirror = bool(mirror_widget.isChecked())
        settings = QtCore.QSettings()
        settings.setValue("LatheEasyStep/ToolPreviewOrientationOffsetDeg", offset)
        settings.setValue("LatheEasyStep/ToolPreviewOrientationMirror", mirror)
    except Exception:
        return
    handler._update_tool_previews()


_X_DIRECTION_KEY = "LatheEasyStep/ToolPreviewFrontToolView"


def init_tool_preview_x_direction(handler) -> bool:
    """Bindet die (statisch im Reiter Programm liegende) Auswahl "X+ nach oben /
    unten" an die bestehende Einstellung `ToolPreviewFrontToolView` (reine
    Anzeige). Gibt False zurueck, solange das Widget noch nicht geladen ist
    (Split-Reiter werden spaeter geladen)."""
    combo = getattr(handler, "tool_preview_x_direction", None)
    if combo is None:
        try:
            combo = handler._get_widget_by_name("tool_preview_x_direction")
        except Exception:
            combo = None
    if combo is None:
        return False
    handler.tool_preview_x_direction = combo
    try:
        front = bool(QtCore.QSettings().value(_X_DIRECTION_KEY, False, type=bool))
    except Exception:
        front = False
    combo.blockSignals(True)
    combo.setCurrentIndex(1 if front else 0)
    combo.blockSignals(False)
    if not getattr(handler, "_tool_preview_x_direction_connected", False):
        combo.currentIndexChanged.connect(handler._on_tool_preview_x_direction_changed)
        handler._tool_preview_x_direction_connected = True
    return True


def on_tool_preview_x_direction_changed(handler) -> None:
    combo = getattr(handler, "tool_preview_x_direction", None)
    if combo is None:
        return
    try:
        QtCore.QSettings().setValue(_X_DIRECTION_KEY, combo.currentIndex() == 1)
    except Exception:
        return
    handler._update_tool_previews()


def refresh_tool_table_display(handler) -> None:
    """Zeigt Pfad und ggf. Fehler der Werkzeugtabelle in den (ggf. erst spaet
    geladenen) Widgets des Reiters Programm. Quelle ist der Zustand in
    `handler._tool_table` - nur Anzeige."""
    state = getattr(handler, "_tool_table", None)
    path = getattr(state, "path", "") or ""
    error = getattr(state, "error", "") or ""

    def _widget(name):
        widget = getattr(handler, name, None)
        if widget is None:
            try:
                widget = handler._get_widget_by_name(name)
            except Exception:
                widget = None
            if widget is not None:
                setattr(handler, name, widget)
        return widget

    field = _widget("tool_table_path")
    if field is not None and (path or error):
        try:
            field.setText(path)
            field.setCursorPosition(0)
            field.setToolTip(path)
            field.setStyleSheet("color: #b91c1c;" if error else "")
        except Exception:
            pass
    status = _widget("tool_table_status")
    if status is not None:
        try:
            status.setText(error)
            status.setStyleSheet("color: #b91c1c;")
            status.setVisible(bool(error))
        except Exception:
            pass


def _set_tool_table_display(handler, path: str, error: str = "") -> None:
    state = getattr(handler, "_tool_table", None)
    if state is not None:
        try:
            state.path = path
            state.error = error
        except Exception:
            pass
    refresh_tool_table_display(handler)
