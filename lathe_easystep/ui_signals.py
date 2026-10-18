from __future__ import annotations

from qtpy import QtCore, QtWidgets


def connect_resolver_fallbacks(handler) -> None:
    if handler.list_ops is not None:
        return
    if getattr(handler, "_list_ops_resolver_fallback_started", False):
        return
    handler._list_ops_resolver_fallback_started = True

    def on_list_ops_ready(widget, err):
        if err is not None:
            try:
                handler.LOG.error(f"listOperations resolve failed: {err}")
            except Exception:
                handler._log(err, level="info")
            return
        if not isinstance(widget, QtWidgets.QListWidget):
            return
        handler.list_ops = widget
        connect_list_ops_signals(handler)

    handler._resolver.resolve_later(
        QtWidgets.QListWidget,
        "listOperations",
        on_list_ops_ready,
        timeout_ms=5000,
        interval_ms=150,
        debug_context=True,
    )


def connect_tool_preview_signals(handler) -> None:
    # Split tabs are loaded after the initial widget-reference bootstrap.
    handler._ensure_tool_preview_widgets()
    for combo_name in ["face_tool", "drill_tool", "groove_tool", "thread_tool", "parting_tool", "key_tool"]:
        combo = getattr(handler, combo_name, None)
        if combo is not None and not getattr(handler, f"_{combo_name}_connected", False):
            combo.currentIndexChanged.connect(handler._update_tool_previews)
            setattr(handler, f"_{combo_name}_connected", True)
    # Reiter Programm: X-Richtung der Vorschau binden, Tabellenpfad anzeigen
    # (beides kann erst nach dem Laden der Split-Reiter verfuegbar sein).
    try:
        handler._init_tool_preview_x_direction()
        handler._refresh_tool_table_display()
        # Der Start-Autoload kann vor dem Laden der Split-Reiter laufen; dann
        # fehlten Werkzeug-Combos und Vorschauen trotz geladener Tabelle.
        loaded = getattr(getattr(handler, "_tool_table", None), "loaded_tools", None)
        if loaded:
            handler._populate_tool_combos(loaded)
            handler._update_tool_previews()
    except Exception as exc:
        handler._log(f"[LatheEasyStep] tool preview/table display init failed: {exc}", level="warning")


def connect_param_change_signals(handler) -> None:
    handler._setup_param_maps()
    for widgets in handler.param_widgets.values():
        for widget in widgets.values():
            if widget is None:
                continue
            if widget in handler._connected_param_widgets:
                continue
            if hasattr(widget, "set_paths") or hasattr(widget, "set_primitives"):
                continue
            if isinstance(widget, QtWidgets.QComboBox):
                widget.currentIndexChanged.connect(handler._handle_param_change)
            elif isinstance(widget, QtWidgets.QAbstractButton):
                widget.toggled.connect(handler._handle_param_change)
            elif hasattr(widget, "valueChanged"):
                widget.valueChanged.connect(handler._handle_param_change)
            handler._connected_param_widgets.add(widget)


_GLOBAL_FORM_WIDGET_NAMES = (
    "program_npv", "program_retract_mode", "program_machine_profile", "program_chuck_size",
    "program_chuck_part_type", "program_chuck_grip_mode", "program_chuck_profile",
    "program_spindle_mode", "program_toolchange_coords", "program_toolchange_position_mode",
    "program_park_mode", "program_park_coords", "program_xa", "program_xi", "program_za",
    "program_zi", "program_zb", "program_xra", "program_xri", "program_zra", "program_zri",
    "program_w", "program_l", "program_n", "program_sw", "program_xt", "program_zt",
    "program_sc", "program_chuck_x_min", "program_chuck_x_max", "program_chuck_z_limit",
    "program_spindle_max_rpm", "program_park_x", "program_park_z", "program_s1", "program_s3",
    "program_xra_absolute", "program_xri_absolute", "program_zra_absolute",
    "program_zri_absolute", "program_xt_absolute", "program_zt_absolute",
    "program_has_subspindle", "program_park_sequential", "program_optional_stop_toolchange",
    "program_preview_warnings", "program_name",
)


def _resolve_global_form_widgets(handler) -> None:
    """Fund 2026-09-28: `bootstrap_widget_refs()` laeuft, bevor der
    Programm-Reiter (Split-UI) geladen ist; die `program_*`-Attribute waren
    beim Verbinden deshalb `None` und wurden erst spaeter lazy in
    `collect_program_header()` gesetzt. Im echten Panel hatten Rohteil-,
    Rueckzugs-, Futter-, Maschinenprofil-, Form- und Namensfelder dadurch
    keinerlei Wirkung auf Vorschau, Futter-Preset, Sichtbarkeit und
    Dirty-State."""
    for name in _GLOBAL_FORM_WIDGET_NAMES:
        if getattr(handler, name, None) is None:
            try:
                widget = handler._get_widget_by_name(name)
            except Exception:
                widget = None
            if widget is not None:
                setattr(handler, name, widget)
    if getattr(handler, "program_unit", None) is None:
        try:
            handler.program_unit = handler._find_unit_combo()
        except Exception:
            pass
    if getattr(handler, "program_shape", None) is None:
        try:
            handler.program_shape = handler._find_shape_combo()
        except Exception:
            pass


def _global_change_relay(handler, widget):
    """`HandlerClass` ist kein QObject und hat kein `sender()`; ohne Absender
    wendete `handle_global_change()` weder das Maschinenprofil an noch
    markierte es Programmkopf-Aenderungen als ungespeichert (Fund 2026-09-28).
    Der Absender wird deshalb explizit mitgegeben."""
    def _relay(*_args):
        previous = getattr(handler, "_global_change_sender", None)
        handler._global_change_sender = widget
        try:
            handler._handle_global_change()
        finally:
            handler._global_change_sender = previous
    return _relay


def connect_global_form_signals(handler) -> None:
    _resolve_global_form_widgets(handler)
    for widget in (
        getattr(handler, "program_npv", None),
        getattr(handler, "program_shape", None),
        getattr(handler, "program_retract_mode", None),
        getattr(handler, "program_machine_profile", None),
        getattr(handler, "program_chuck_size", None),
        getattr(handler, "program_chuck_part_type", None),
        getattr(handler, "program_chuck_grip_mode", None),
        getattr(handler, "program_chuck_profile", None),
        getattr(handler, "program_spindle_mode", None),
        getattr(handler, "program_toolchange_coords", None),
        getattr(handler, "program_toolchange_position_mode", None),
        getattr(handler, "program_park_mode", None),
        getattr(handler, "program_park_coords", None),
    ):
        if widget and widget not in handler._connected_global_widgets:
            widget.currentIndexChanged.connect(_global_change_relay(handler, widget))
            handler._connected_global_widgets.add(widget)
    for widget in (
        getattr(handler, "program_xa", None),
        getattr(handler, "program_xi", None),
        getattr(handler, "program_za", None),
        getattr(handler, "program_zi", None),
        getattr(handler, "program_zb", None),
        getattr(handler, "program_xra", None),
        getattr(handler, "program_xri", None),
        getattr(handler, "program_zra", None),
        getattr(handler, "program_zri", None),
        getattr(handler, "program_w", None),
        getattr(handler, "program_l", None),
        getattr(handler, "program_n", None),
        getattr(handler, "program_sw", None),
        getattr(handler, "program_xt", None),
        getattr(handler, "program_zt", None),
        getattr(handler, "program_sc", None),
        getattr(handler, "program_chuck_x_min", None),
        getattr(handler, "program_chuck_x_max", None),
        getattr(handler, "program_chuck_z_limit", None),
        getattr(handler, "program_spindle_max_rpm", None),
        getattr(handler, "program_park_x", None),
        getattr(handler, "program_park_z", None),
        getattr(handler, "program_s1", None),
        getattr(handler, "program_s3", None),
    ):
        if widget and widget not in handler._connected_global_widgets and hasattr(widget, "valueChanged"):
            widget.valueChanged.connect(_global_change_relay(handler, widget))
            handler._connected_global_widgets.add(widget)
    for widget in (
        getattr(handler, "program_xra_absolute", None),
        getattr(handler, "program_xri_absolute", None),
        getattr(handler, "program_zra_absolute", None),
        getattr(handler, "program_zri_absolute", None),
        getattr(handler, "program_xt_absolute", None),
        getattr(handler, "program_zt_absolute", None),
        getattr(handler, "program_has_subspindle", None),
        getattr(handler, "program_park_sequential", None),
        getattr(handler, "program_optional_stop_toolchange", None),
        getattr(handler, "program_preview_warnings", None),
    ):
        if widget and widget not in handler._connected_global_widgets and hasattr(widget, "toggled"):
            widget.toggled.connect(_global_change_relay(handler, widget))
            handler._connected_global_widgets.add(widget)
    line_edit = getattr(handler, "program_name", None)
    if line_edit and line_edit not in handler._connected_global_widgets and hasattr(line_edit, "textChanged"):
        line_edit.textChanged.connect(_global_change_relay(handler, line_edit))
        handler._connected_global_widgets.add(line_edit)
    if handler.program_unit and handler.program_unit not in handler._connected_global_widgets:
        handler.program_unit.currentIndexChanged.connect(_global_change_relay(handler, handler.program_unit))
        handler._connected_global_widgets.add(handler.program_unit)
    if (
        handler.program_has_subspindle
        and hasattr(handler.program_has_subspindle, "toggled")
        and not getattr(handler, "_program_has_subspindle_visibility_connected", False)
    ):
        handler.program_has_subspindle.toggled.connect(handler._update_subspindle_visibility)
        handler._program_has_subspindle_visibility_connected = True


def connect_language_signal(handler) -> None:
    if not hasattr(handler, "_language_connected_widgets"):
        handler._language_connected_widgets = set()
    widgets = []
    try:
        widgets = list(handler._widgets_by_name("program_language"))
    except Exception:
        combo = handler._get_widget_by_name("program_language")
        if combo is not None:
            widgets = [combo]
    for lang_combo in widgets:
        if lang_combo is None:
            continue
        key = id(lang_combo)
        if key in handler._language_connected_widgets:
            continue
        try:
            lang_combo.currentIndexChanged.connect(handler._handle_language_change)
            handler._language_connected_widgets.add(key)
        except Exception:
            continue
    handler._language_connected = bool(handler._language_connected_widgets)


def connect_mode_visibility_signals(handler) -> None:
    try:
        if getattr(handler, "face_mode", None) and not getattr(handler, "_face_mode_visibility_connected", False):
            handler.face_mode.currentIndexChanged.connect(lambda *_: handler._update_face_visibility())
            handler._face_mode_visibility_connected = True
        if getattr(handler, "face_edge_type", None) and not getattr(handler, "_face_edge_type_visibility_connected", False):
            handler.face_edge_type.currentIndexChanged.connect(lambda *_: handler._update_face_visibility())
            handler._face_edge_type_visibility_connected = True
    except Exception:
        pass
    try:
        if getattr(handler, "drill_mode", None) and not getattr(handler, "_drill_mode_visibility_connected", False):
            handler.drill_mode.currentIndexChanged.connect(lambda *_: handler._update_drill_visibility())
            handler._drill_mode_visibility_connected = True
    except Exception:
        pass


def connect_contour_signals(handler) -> None:
    """Verbindet Kontur-Reiter-Widgets genau einmal.

    Fund 2026-09-28: diese Verbindungen lagen bis dahin ausschliesslich in
    `_apply_thread_tooltips()`/`_apply_groove_tooltips()`, die seit Juli 2026
    nirgends mehr aufgerufen werden - im echten Panel waren "Segment +/-",
    Zeile hoch/runter, Tabellen-Edits, Start X/Z, Konturname und die
    Kantenvorlage dadurch ohne Wirkung."""
    for btn_attr, slot, flag in (
        ("contour_new", handler._handle_contour_new, "_contour_new_connected"),
        ("contour_add_segment", handler._handle_contour_add_segment, "_contour_add_connected"),
        ("contour_delete_segment", handler._handle_contour_delete_segment, "_contour_delete_connected"),
        ("contour_move_up", handler._handle_contour_move_up, "_contour_move_up_connected"),
        ("contour_move_down", handler._handle_contour_move_down, "_contour_move_down_connected"),
    ):
        btn = getattr(handler, btn_attr, None)
        if btn is None:
            try:
                btn = handler._get_widget_by_name(btn_attr)
            except Exception:
                btn = None
            if btn is not None:
                setattr(handler, btn_attr, btn)
        if btn is not None and not getattr(handler, flag, False):
            btn.clicked.connect(slot)
            setattr(handler, flag, True)

    table = getattr(handler, "contour_segments", None)
    if table is not None and not getattr(handler, "_contour_table_connected", False):
        table.itemChanged.connect(handler._handle_contour_table_change)
        table.currentCellChanged.connect(handler._handle_contour_row_select)
        handler._contour_table_connected = True

    start_x = getattr(handler, "contour_start_x", None)
    if start_x is not None and not getattr(handler, "_contour_start_x_connected", False):
        start_x.valueChanged.connect(handler._update_contour_preview_temp)
        start_x.valueChanged.connect(handler._handle_contour_start_change)
        handler._contour_start_x_connected = True
    start_z = getattr(handler, "contour_start_z", None)
    if start_z is not None and not getattr(handler, "_contour_start_z_connected", False):
        start_z.valueChanged.connect(handler._update_contour_preview_temp)
        start_z.valueChanged.connect(handler._handle_contour_start_change)
        handler._contour_start_z_connected = True
    name = getattr(handler, "contour_name", None)
    if name is not None and not getattr(handler, "_contour_name_connected", False):
        name.textChanged.connect(handler._update_contour_preview_temp)
        name.textChanged.connect(handler._update_parting_contour_choices)
        name.textChanged.connect(handler._handle_contour_name_change)
        handler._contour_name_connected = True

    edge_type = getattr(handler, "contour_edge_type", None)
    if edge_type is not None and not getattr(handler, "_contour_edge_type_connected", False):
        edge_type.currentIndexChanged.connect(handler._handle_contour_edge_change)
        handler._contour_edge_type_connected = True
    edge_size = getattr(handler, "contour_edge_size", None)
    if edge_size is not None and not getattr(handler, "_contour_edge_size_connected", False):
        edge_size.valueChanged.connect(handler._handle_contour_edge_change)
        handler._contour_edge_size_connected = True


def connect_list_ops_signals(handler) -> None:
    widget = getattr(handler, "list_ops", None)
    if widget is None:
        return

    if getattr(handler, "_list_ops_signal_widget", None) is not widget:
        handler._list_ops_connected = False
        handler._list_ops_double_click_connected = False
        handler._list_ops_click_connected = False
        handler._list_ops_activate_connected = False
        handler._list_ops_signal_widget = widget

    # Anwenderpruefung 2026-09-29: ohne ausgewaehlte Zeile (Formular =
    # Entwurf fuer einen neuen Step) setzt eine QListWidget beim Erhalt des
    # Fokus per Fokuskette (z. B. wenn der Reiter mit dem fokussierten
    # Eingabefeld ausgeblendet wird) selbst Zeile 0 als aktuell - das waehlte
    # still den Programmkopf aus und schaltete den Reiter um. Fokus nur per
    # Klick; Pfeiltasten funktionieren danach wie gewohnt.
    try:
        widget.setFocusPolicy(QtCore.Qt.ClickFocus)
    except Exception:
        pass
    if not getattr(handler, "_list_ops_connected", False):
        try:
            widget.currentRowChanged.connect(handler._handle_selection_change)
        except Exception:
            pass
        handler._list_ops_connected = True
    if not getattr(handler, "_list_ops_double_click_connected", False):
        try:
            widget.itemDoubleClicked.connect(handler._on_step_double_clicked)
        except Exception:
            pass
        handler._list_ops_double_click_connected = True
    if not getattr(handler, "_list_ops_click_connected", False):
        try:
            widget.clicked.connect(handler._mark_operation_user_selected)
        except Exception:
            pass
        handler._list_ops_click_connected = True
    if not getattr(handler, "_list_ops_activate_connected", False):
        try:
            widget.itemActivated.connect(handler._on_step_double_clicked)
        except Exception:
            pass
        handler._list_ops_activate_connected = True


def connect_core_signals(handler) -> None:
    handler._ensure_core_widgets()
    if handler.tab_params is None:
        handler.tab_params = handler._get_widget_by_name("tabParams")
    handler._ensure_list_ops_type()

    handler._connect_button_once(handler.btn_add, handler._handle_add_operation, "_btn_add_connected")
    handler._connect_button_once(handler.btn_delete, handler._handle_delete_operation, "_btn_delete_connected")
    handler._connect_button_once(handler.btn_move_up, handler._handle_move_up, "_btn_move_up_connected")
    handler._connect_button_once(handler.btn_move_down, handler._handle_move_down, "_btn_move_down_connected")
    handler._connect_button_once(handler.btn_new_program, handler._handle_new_program, "_btn_new_program_connected")
    handler._connect_button_once(handler.btn_generate, handler._handle_generate_gcode, "_btn_generate_connected")
    handler._connect_button_once(handler.btn_save_changes, handler._handle_save_changes, "_btn_save_changes_connected")
    handler._connect_button_once(handler.btn_load_tool_table, handler._handle_load_tool_table, "_btn_load_tool_table_connected")
    handler._connect_button_once(handler.btn_save_program, handler._handle_save_program, "_btn_save_program_connected")
    handler._connect_button_once(handler.btn_load_program, handler._handle_load_program, "_btn_load_program_connected")
    connect_list_ops_signals(handler)
    handler._connect_contour_signals()
    if handler.tab_params and not getattr(handler, "_tab_params_connected", False):
        handler.tab_params.currentChanged.connect(handler._handle_tab_changed)
        handler._tab_params_connected = True
    # Befund 2026-10-01 (Real-Qt-Panel): die Reiter-Widgets sind beim
    # Verbinden nicht immer als Attribut gebunden (None) - dann blieb der
    # Moduswechsel ohne Sichtbarkeitsaktualisierung. Wie bei "Hinterschnitt
    # erlauben" ueber die Namenssuche.
    for name, flag in (("parting_mode", "_parting_mode_connected"),
                       ("parting_undercut_mode", "_parting_undercut_mode_connected")):
        combo = getattr(handler, name, None)
        if combo is None and callable(getattr(handler, "_get_widget_by_name", None)):
            combo = handler._get_widget_by_name(name)
        if combo is not None and hasattr(combo, "currentIndexChanged") and not getattr(handler, flag, False):
            combo.currentIndexChanged.connect(handler._update_parting_mode_visibility)
            setattr(handler, flag, True)
    allow_box = getattr(handler, "parting_allow_undercut", None)
    if allow_box is None and callable(getattr(handler, "_get_widget_by_name", None)):
        allow_box = handler._get_widget_by_name("parting_allow_undercut")
    if (
        allow_box is not None
        and hasattr(allow_box, "toggled")
        and not getattr(handler, "_parting_allow_undercut_connected", False)
    ):
        allow_box.toggled.connect(lambda _checked: handler._update_parting_mode_visibility())
        handler._parting_allow_undercut_connected = True
    # Funktionsaudit 2026-09-29: die Einstich-Reiter-Logik (Abstich-Felder,
    # Werkzeugbreite, Z-Beschriftung, Lage-/Bezugsbild) wurde nur ueber
    # "Vorlage laden" eingerichtet; im normalen Start brach
    # update_groove_tab_ui() mangels gebundener Widgets still ab.
    try:
        handler._setup_groove_tab_ui()
    except Exception:
        pass
