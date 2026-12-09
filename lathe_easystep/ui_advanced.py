from __future__ import annotations

from qtpy import QtCore, QtWidgets

from .presets import relief_thread_sizes
from .ui_visibility import update_relief_op_visibility, update_thread_relief_visibility
from .ui_registry import COMBO_ITEM_REGISTRY, UI_TEXT_KEYS, UI_TOOLTIP_KEYS


RELIEF_THREAD_SIZES = relief_thread_sizes()


def _attach_translation_properties(widget) -> None:
    if widget is None or not hasattr(widget, "objectName"):
        return
    try:
        name = widget.objectName() or ""
    except Exception:
        name = ""
    if not name:
        return
    text_key = UI_TEXT_KEYS.get(name)
    if text_key:
        try:
            widget.setProperty("text_key", text_key)
        except Exception:
            pass
    tooltip_key = UI_TOOLTIP_KEYS.get(name)
    if tooltip_key:
        try:
            widget.setProperty("tooltip_key", tooltip_key)
        except Exception:
            pass
    if isinstance(widget, QtWidgets.QAbstractButton):
        try:
            widget.setProperty("setting_key", name)
        except Exception:
            pass


def _seed_text_from_key(name: str) -> str:
    return UI_TEXT_KEYS.get(name, name)


def ensure_advanced_widgets(handler) -> None:
    root = getattr(handler, "root_widget", None) or handler._find_root_widget()
    if root is None:
        return

    _ensure_program_widgets(handler, root)
    _ensure_face_widgets(handler, root)
    _ensure_parting_widgets(handler, root)
    _ensure_thread_widgets(handler, root)
    _ensure_relief_widgets(handler, root)
    _ensure_groove_widgets(handler, root)
    _ensure_status_widgets(handler, root)
    for name in ("thread_relief_mode", "thread_orientation"):
        combo = getattr(handler, name, None)
        if combo is not None and not combo.property("relief_visibility_connected"):
            combo.currentIndexChanged.connect(lambda *_: update_thread_relief_visibility(handler))
            combo.setProperty("relief_visibility_connected", True)
    update_thread_relief_visibility(handler)
    for name in ("relief_orientation", "relief_mode", "relief_direction"):
        combo = getattr(handler, name, None)
        if combo is not None and not combo.property("relief_op_connected"):
            combo.currentIndexChanged.connect(lambda *_: update_relief_op_visibility(handler))
            combo.setProperty("relief_op_connected", True)
    for name in ("relief_major_diameter", "relief_pitch", "relief_bore_diameter", "relief_face_z"):
        spin = getattr(handler, name, None)
        if spin is not None and not spin.property("relief_op_connected"):
            spin.valueChanged.connect(lambda *_: update_relief_op_visibility(handler))
            spin.setProperty("relief_op_connected", True)
    update_relief_op_visibility(handler)


def _form_layout(root, tab_name: str, layout_name: str):
    tab = root.findChild(QtWidgets.QWidget, tab_name, QtCore.Qt.FindChildrenRecursively)
    if tab is None:
        return None
    layout = tab.findChild(QtWidgets.QFormLayout, layout_name, QtCore.Qt.FindChildrenRecursively)
    if layout is None:
        layout = tab.layout()
    return layout if isinstance(layout, QtWidgets.QFormLayout) else None


def _ensure_row(handler, layout: QtWidgets.QFormLayout, label_name: str, _label_text: str, widget):
    existing_widget = getattr(handler, widget.objectName(), None)
    if existing_widget is not None and getattr(existing_widget, "objectName", lambda: "")() != widget.objectName():
        existing_widget = None
    if existing_widget is None:
        existing_widget = handler._get_widget_by_name(widget.objectName())
        # Funktionsaudit 2026-09-29: die tolerante Suche liefert fuer Namen mit
        # "preview" das Vorschau-Widget - "program_preview_warnings" wurde
        # dadurch nie angelegt (Einstellung im Panel nicht erreichbar).
        if existing_widget is not None and getattr(existing_widget, "objectName", lambda: "")() != widget.objectName():
            existing_widget = None
    if existing_widget is None:
        try:
            existing_widget = layout.parentWidget().findChild(type(widget), widget.objectName(), QtCore.Qt.FindChildrenRecursively)
        except Exception:
            existing_widget = None
    if existing_widget is not None:
        setattr(handler, widget.objectName(), existing_widget)
        _attach_translation_properties(existing_widget)
        existing_label = getattr(handler, label_name, None)
        if existing_label is not None and getattr(existing_label, "objectName", lambda: "")() != label_name:
            existing_label = None
        if existing_label is None:
            existing_label = handler._get_widget_by_name(label_name)
        if existing_label is None:
            try:
                existing_label = layout.parentWidget().findChild(QtWidgets.QLabel, label_name, QtCore.Qt.FindChildrenRecursively)
            except Exception:
                existing_label = None
        if existing_label is not None:
            setattr(handler, label_name, existing_label)
            _attach_translation_properties(existing_label)
        return existing_widget

    try:
        for row in range(layout.rowCount()):
            field_item = layout.itemAt(row, QtWidgets.QFormLayout.FieldRole)
            if field_item is not None:
                field_widget = field_item.widget()
                if field_widget is not None and getattr(field_widget, "objectName", lambda: "")() == widget.objectName():
                    setattr(handler, widget.objectName(), field_widget)
                    _attach_translation_properties(field_widget)
                    label_item = layout.itemAt(row, QtWidgets.QFormLayout.LabelRole)
                    label_widget = label_item.widget() if label_item is not None else None
                    if label_widget is not None:
                        setattr(handler, label_name, label_widget)
                        _attach_translation_properties(label_widget)
                    return field_widget
    except Exception:
        pass

    label = QtWidgets.QLabel(_seed_text_from_key(label_name))
    label.setObjectName(label_name)
    layout.addRow(label, widget)
    setattr(handler, label_name, label)
    setattr(handler, widget.objectName(), widget)
    _attach_translation_properties(label)
    _attach_translation_properties(widget)
    return widget


def _combo(items: list[tuple[str, object]], name: str) -> QtWidgets.QComboBox:
    widget = QtWidgets.QComboBox()
    widget.setObjectName(name)
    registry_items = COMBO_ITEM_REGISTRY.get(name)
    if registry_items:
        for data, text_key in registry_items:
            widget.addItem(text_key, data)
    else:
        for _text, data in items:
            widget.addItem(str(data), data)
    return widget


def _double_spin(name: str, suffix: str = "", minimum: float = -100000.0, maximum: float = 100000.0, value: float = 0.0, decimals: int = 3) -> QtWidgets.QDoubleSpinBox:
    widget = QtWidgets.QDoubleSpinBox()
    widget.setObjectName(name)
    widget.setDecimals(decimals)
    widget.setMinimum(minimum)
    widget.setMaximum(maximum)
    widget.setValue(value)
    if suffix:
        widget.setSuffix(suffix)
    return widget


def _check(name: str, _text: str) -> QtWidgets.QCheckBox:
    widget = QtWidgets.QCheckBox(_seed_text_from_key(name))
    widget.setObjectName(name)
    return widget


def _label(name: str, _text: str) -> QtWidgets.QLabel:
    widget = QtWidgets.QLabel(_seed_text_from_key(name))
    widget.setObjectName(name)
    return widget


def _ensure_program_widgets(handler, root) -> None:
    layout = _form_layout(root, "tabProgram", "formLayoutProgram")
    if layout is None:
        return
    try:
        from .ui_machine_profile import install_machine_profile_ui
        install_machine_profile_ui(handler, layout)
    except Exception as exc:            # das Panel bleibt auch ohne Maschinenprofil-Zeile nutzbar
        try:
            handler._log(f"[LatheEasyStep] machine profile row failed: {exc}", level="warning")
        except Exception:
            pass
    # LES-013: G96/G97 ist keine Programm-globale Einstellung mehr, sondern
    # pro Operation waehlbar (Planen/Abspanen/Einstich/Gewinde) - eine
    # Festdrehzahl-Bohrung braucht z. B. nie CSS, waehrend ein Aussendrehen
    # in derselben Ablaufreihenfolge davon profitieren kann. Die globale
    # Combo entfaellt daher hier; die Maximaldrehzahl bleibt als
    # programmweite Sicherheitsobergrenze fuer alle CSS-Operationen erhalten.
    _ensure_row(
        handler,
        layout,
        "label_program_spindle_max_rpm",
        "CSS Max-RPM",
        _double_spin("program_spindle_max_rpm", " U/min", minimum=0.0, maximum=50000.0, value=2500.0, decimals=0),
    )
    _ensure_row(
        handler,
        layout,
        "label_program_toolchange_position_mode",
        "Werkzeugwechselposition",
        _combo(
            [("LES (XT/ZT anfahren)", "les"), ("LinuxCNC/Maschine (kein XT/ZT)", "linuxcnc")],
            "program_toolchange_position_mode",
        ),
    )
    _ensure_row(
        handler,
        layout,
        "label_program_park_mode",
        "Parkmodus",
        _combo(
            [
                ("Werkzeugwechselpunkt", "toolchange"),
                ("Freie Parkposition", "end_position"),
                ("Position bei Programmstart", "program_start"),
            ],
            "program_park_mode",
        ),
    )
    _ensure_row(
        handler,
        layout,
        "label_program_toolchange_coords",
        "Werkzeugwechsel-Koordinaten",
        _combo([("Werkstueckkoordinaten", "work"), ("Maschinenkoordinaten (G53)", "machine")], "program_toolchange_coords"),
    )
    _ensure_row(
        handler,
        layout,
        "label_program_park_coords",
        "Park-Koordinaten",
        _combo([("Werkstueckkoordinaten", "work"), ("Maschinenkoordinaten (G53)", "machine")], "program_park_coords"),
    )
    _ensure_row(
        handler,
        layout,
        "label_program_park_x",
        "Park X",
        _double_spin("program_park_x", " mm", minimum=-10000.0, maximum=10000.0, value=0.0),
    )
    _ensure_row(
        handler,
        layout,
        "label_program_park_z",
        "Park Z",
        _double_spin("program_park_z", " mm", minimum=-10000.0, maximum=10000.0, value=0.0),
    )
    _ensure_row(
        handler,
        layout,
        "label_program_park_sequential",
        "Parkbewegung",
        _check("program_park_sequential", "achsenweise fahren"),
    )
    _ensure_row(
        handler,
        layout,
        "label_program_optional_stop_toolchange",
        "Optionalstop Werkzeugwechsel",
        _check("program_optional_stop_toolchange", "M1 vor Werkzeugwechsel"),
    )
    _ensure_row(
        handler,
        layout,
        "label_program_preview_warnings",
        "Sicherheitswarnungen in Vorschau",
        _check("program_preview_warnings", "im Preview markieren"),
    )


def _ensure_face_widgets(handler, root) -> None:
    layout = _form_layout(root, "tabFace", "formLayoutFace")
    if layout is None:
        return
    _ensure_row(
        handler,
        layout,
        "label_face_spindle_mode",
        "Spindelmodus",
        _combo([("Festdrehzahl (G97)", "fixed"), ("CSS (G96)", "css")], "face_spindle_mode"),
    )
    _ensure_row(
        handler,
        layout,
        "label_face_cutting_speed",
        "Schnittgeschwindigkeit Vc",
        _double_spin("face_cutting_speed", " m/min", minimum=0.0, maximum=2000.0, value=180.0, decimals=0),
    )


def _ensure_parting_widgets(handler, root) -> None:
    layout = _form_layout(root, "tabParting", "formLayoutParting")
    if layout is None:
        return
    _ensure_row(
        handler,
        layout,
        "label_parting_undercut_mode",
        "Hinterschnitt-Modus",
        _combo(
            [
                ("Ignorieren", "ignore"),
                ("Nur Schlichten", "finish_only"),
                ("Separat schruppen", "separate"),
                ("Voll in Kontur", "full"),
            ],
            "parting_undercut_mode",
        ),
    )
    _ensure_row(
        handler,
        layout,
        "label_parting_output_preference",
        "Ausgabe bevorzugen",
        _combo(
            [
                ("Automatisch", "auto"),
                ("Zyklus bevorzugen", "prefer_cycle"),
                ("Ausgeschrieben bevorzugen", "prefer_explicit"),
            ],
            "parting_output_preference",
        ),
    )
    _ensure_row(
        handler,
        layout,
        "label_parting_undercut_tool",
        "Hinterschnitt-Werkzeug",
        _named_combo("parting_undercut_tool"),
    )
    _ensure_row(
        handler,
        layout,
        "label_parting_undercut_spindle",
        "Hinterschnitt-Drehzahl",
        _double_spin("parting_undercut_spindle", " U/min", minimum=0.0, maximum=50000.0, value=1200.0, decimals=0),
    )
    _ensure_row(
        handler,
        layout,
        "label_parting_undercut_feed",
        "Hinterschnitt-Vorschub",
        _double_spin("parting_undercut_feed", " mm/U", minimum=0.0, maximum=1000.0, value=0.15),
    )
    _ensure_row(
        handler,
        layout,
        "label_parting_optional_stop_before_undercut",
        "Optionalstop Hinterschnitt",
        _check("parting_optional_stop_before_undercut", "M1 vor separatem Hinterschnitt"),
    )
    _ensure_row(
        handler,
        layout,
        "label_parting_spindle_mode",
        "Spindelmodus",
        _combo([("Festdrehzahl (G97)", "fixed"), ("CSS (G96)", "css")], "parting_spindle_mode"),
    )
    _ensure_row(
        handler,
        layout,
        "label_parting_cutting_speed",
        "Schnittgeschwindigkeit Vc",
        _double_spin("parting_cutting_speed", " m/min", minimum=0.0, maximum=2000.0, value=150.0, decimals=0),
    )


def _ensure_relief_widgets(handler, root) -> None:
    """Reiter "Freistich" (19I-4): DIN-76-1-Freistich als eigener Step. Nur Eingaben, die der Anwender entscheidet;
    Form (A-D), Laenge, Tiefe, Radien und Flankenwinkel berechnet LES aus Durchmesser und Steigung (`din76_feature`)."""
    layout = _form_layout(root, "tabRelief", "formLayoutRelief")
    if layout is None:
        return
    _ensure_row(handler, layout, "label_relief_orientation", "Freistich fuer",
                _combo([("Aussengewinde", "external"), ("Innengewinde", "internal")], "relief_orientation"))
    _ensure_row(handler, layout, "label_relief_mode", "Form",
                _combo([("Normal", "normal"), ("Kurz", "short")], "relief_mode"))
    _ensure_row(handler, layout, "label_relief_major_diameter", "Gewinde-Nenndurchmesser",
                _double_spin("relief_major_diameter", " mm", minimum=0.5, maximum=200.0, value=12.0, decimals=3))
    _ensure_row(handler, layout, "label_relief_pitch", "Steigung",
                _double_spin("relief_pitch", " mm", minimum=0.1, maximum=10.0, value=1.0, decimals=3))
    _ensure_row(handler, layout, "label_relief_bore_diameter", "Tatsaechliche Bohrung (0 = Normmass D1)",
                _double_spin("relief_bore_diameter", " mm", minimum=0.0, maximum=200.0, value=0.0, decimals=3))
    _ensure_row(handler, layout, "label_relief_face_z", "Stirn / Schulter Z",
                _double_spin("relief_face_z", " mm", minimum=-1000.0, maximum=1000.0, value=0.0, decimals=3))
    _ensure_row(handler, layout, "label_relief_direction", "Gewinde liegt bei",
                _combo([("+Z von der Stirn", "plus"), ("-Z von der Stirn", "minus")], "relief_direction"))
    _ensure_row(handler, layout, "label_relief_info", "Berechnet (DIN 76-1)", _label("relief_info", ""))
    info = getattr(handler, "relief_info", None)
    if info is not None:
        info.setWordWrap(True)
        info.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        info.setProperty("les_computed_text", True)       # 19I-6: nicht von apply_unit_suffix kuerzen lassen
    hint = getattr(handler, "relief_hint", None)
    if hint is None:
        hint = _label("relief_hint", "")
        hint.setWordWrap(True)
        hint.setProperty("les_computed_text", True)
        layout.addRow(hint)
        setattr(handler, "relief_hint", hint)
        _attach_translation_properties(hint)


def _ensure_thread_widgets(handler, root) -> None:
    layout = _form_layout(root, "tabThread", "formLayoutThread")
    if layout is None:
        return
    _ensure_row(
        handler,
        layout,
        "label_thread_relief_mode",
        "Freistich",
        _combo([("Kein Freistich", "off"), ("Normal (DIN 76)", "normal"), ("Kurz (DIN 76)", "short")],
               "thread_relief_mode"),
    )
    _ensure_row(
        handler,
        layout,
        "label_thread_relief_surface",
        "Bohrung fuer Freistich",
        _combo([("Normmass D1", "nominal"), ("Tatsaechliche Bohrung", "actual")], "thread_relief_surface"),
    )
    _ensure_row(
        handler,
        layout,
        "label_thread_optional_stop_before",
        "Optionalstop Gewinde",
        _check("thread_optional_stop_before", "M1 vor Gewinde"),
    )
    _ensure_row(
        handler,
        layout,
        "label_thread_spindle_mode",
        "Spindelmodus",
        _combo([("Festdrehzahl (G97)", "fixed"), ("CSS (G96)", "css")], "thread_spindle_mode"),
    )
    _ensure_row(
        handler,
        layout,
        "label_thread_cutting_speed",
        "Schnittgeschwindigkeit Vc",
        _double_spin("thread_cutting_speed", " m/min", minimum=0.0, maximum=2000.0, value=100.0, decimals=0),
    )


def _ensure_groove_widgets(handler, root) -> None:
    layout = _form_layout(root, "tabGroove", "formLayoutGroove")
    if layout is None:
        return
    _ensure_row(
        handler,
        layout,
        "label_groove_process_type",
        "Betriebsart",
        _combo([("Einstich", "groove"), ("Abstich", "parting")], "groove_process_type"),
    )
    _ensure_row(
        handler,
        layout,
        "label_groove_spindle_mode",
        "Spindelmodus",
        _combo([("Festdrehzahl (G97)", "fixed"), ("CSS (G96)", "css")], "groove_spindle_mode"),
    )
    _ensure_row(
        handler,
        layout,
        "label_groove_cutting_speed",
        "Schnittgeschwindigkeit Vc",
        _double_spin("groove_cutting_speed", " m/min", minimum=0.0, maximum=2000.0, value=120.0, decimals=0),
    )


def _ensure_status_widgets(handler, root) -> None:
    button = root.findChild(QtWidgets.QPushButton, "btnSaveChanges", QtCore.Qt.FindChildrenRecursively)
    if button is None or button.parentWidget() is None:
        return
    existing = getattr(handler, "label_dirty_status", None)
    if existing is None:
        existing = root.findChild(QtWidgets.QLabel, "label_dirty_status", QtCore.Qt.FindChildrenRecursively)
    if existing is not None:
        handler.label_dirty_status = existing
        return
    layout = button.parentWidget().layout()
    if layout is None:
        return
    label = _label("label_dirty_status", "Keine offenen Aenderungen")
    try:
        label.setStyleSheet("QLabel { color: #2e7d32; font-weight: 600; }")
    except Exception:
        pass
    if isinstance(layout, QtWidgets.QGridLayout):
        # LES-050: stepActionsPanel.ui nutzt seit dem Buttonzustand-Umbau
        # (schmale Splitter/Fenster duerfen Buttontext nicht mehr quetschen)
        # ein QGridLayout statt QHBoxLayout - das hat kein insertWidget(),
        # daher hier die Grid-Position von btnSaveChanges ermitteln und das
        # Label eine Zeile darunter ueber die volle Spaltenzahl einfuegen.
        row, _col, _row_span, col_span = layout.getItemPosition(layout.indexOf(button))
        layout.addWidget(label, row + 1, 0, 1, max(col_span, layout.columnCount()))
    else:
        layout.insertWidget(max(layout.indexOf(button), 0), label)
    handler.label_dirty_status = label


def _named_combo(name: str) -> QtWidgets.QComboBox:
    widget = QtWidgets.QComboBox()
    widget.setObjectName(name)
    return widget
