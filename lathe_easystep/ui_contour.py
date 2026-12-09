from __future__ import annotations

from qtpy import QtCore, QtGui, QtWidgets

from .contour_logic import contour_points, validate_contour_segments_for_profile
from .model import OpType
from .preview_geometry import build_contour_path
from .presets import relief_thread_sizes
from .translations import TRANSLATIONS
from .ui_helpers import current_language as _lang, populate_combo as _populate_combo
from .comments import update_auto_comment
from .ui_step_list_view import StepListView


RELIEF_THREAD_SIZES = relief_thread_sizes()

CONTOUR_EDGE_OPTIONS = [
    ("none", "combo.contour_edge_type.none"),
    ("chamfer", "combo.contour_edge_type.chamfer"),
    ("radius", "combo.contour_edge_type.radius"),
]
CONTOUR_ARC_OPTIONS = [
    ("auto", "runtime.contour.arc.auto"),
    ("outer", "runtime.contour.arc.outer"),
    ("inner", "runtime.contour.arc.inner"),
]
CONTOUR_FEATURE_OPTIONS = [
    ("none", "runtime.contour.feature.none"),
    ("din_relief", "runtime.contour.feature.din_relief"),
]
CONTOUR_RELIEF_FORM_OPTIONS = [
    ("normal", "combo.thread_relief_mode.normal"),
    ("short", "combo.thread_relief_mode.short"),
]
CONTOUR_SIDE_OPTIONS = [
    ("external", "runtime.contour.side.external"),
    ("internal", "runtime.contour.side.internal"),
]
CONTOUR_ORIENTATION_OPTIONS = [
    ("end", "runtime.contour.orientation.end"),
    ("start", "runtime.contour.orientation.start"),
]


def populate_relief_form_combo(combo, lang: str, current: object = None) -> None:
    """Form des Konturfreistichs: leer (noch nicht gewaehlt = "undecided", keine NC-Erzeugung), Normal oder Kurz.
    Ohne bekannte Wahl bleibt der leere Eintrag gewaehlt - LES nimmt keine Form an."""
    _populate_combo(combo, CONTOUR_RELIEF_FORM_OPTIONS, lang, current_value=current, allow_empty=True)
    if str(current or "").strip().lower() not in {value for value, _key in CONTOUR_RELIEF_FORM_OPTIONS}:
        combo.blockSignals(True)
        combo.setCurrentIndex(0)
        combo.blockSignals(False)


def _combo_data_or_default(combo, default: str = "") -> str:
    if combo is None:
        return default
    try:
        data = combo.currentData()
    except Exception:
        data = None
    text = str(data or "").strip().lower()
    return text if text else default


def available_contour_names(handler):
    names = []
    contour_idx = 0
    for op in handler.model.operations:
        if op is None or op.op_type != OpType.CONTOUR:
            continue
        name = handler._contour_name_or_fallback(op, contour_idx)
        if name and name not in names:
            names.append(name)
        contour_idx += 1
    if getattr(handler, "contour_name", None):
        live_name = handler.contour_name.text().strip()
        if not live_name and getattr(handler, "contour_segments", None) and handler.contour_segments.rowCount() > 0:
            live_name = handler._fallback_contour_name(handler._contour_count())
            try:
                handler.contour_name.blockSignals(True)
                handler.contour_name.setText(live_name)
            finally:
                handler.contour_name.blockSignals(False)
        if live_name and live_name not in names:
            names.append(live_name)
    return names


def current_parting_contour_name(handler) -> str:
    if getattr(handler, "parting_contour", None) is None:
        handler.parting_contour = handler._get_widget_by_name("parting_contour")
    if getattr(handler, "parting_contour", None) is None:
        return ""
    try:
        data = handler.parting_contour.currentData()
    except Exception:
        data = None
    if isinstance(data, str) and data.strip():
        return data.strip()
    return handler.parting_contour.currentText().strip()


def debug_contour_state(handler, context: str = "") -> None:
    if not getattr(handler, "_verbose_widget_logs", False):
        return
    prefix = f"[LatheEasyStep][debug] parting contour ({context})" if context else "[LatheEasyStep][debug] parting contour"
    try:
        op_infos = []
        contour_idx = 0
        for idx, op in enumerate(handler.model.operations):
            if op.op_type != OpType.CONTOUR:
                continue
            name = handler._contour_name_or_fallback(op, contour_idx)
            segs = op.params.get("segments") if isinstance(op.params, dict) else None
            seg_count = len(segs) if isinstance(segs, list) else "n/a"
            path_len = len(op.path) if getattr(op, "path", None) else 0
            op_infos.append(f"op#{idx} contour_idx={contour_idx} name='{name}' segments={seg_count} path_len={path_len}")
            contour_idx += 1
        live_name = handler.contour_name.text().strip() if getattr(handler, "contour_name", None) else ""
        live_rows = handler.contour_segments.rowCount() if getattr(handler, "contour_segments", None) else 0
        available = handler._available_contour_names()
        handler._log(prefix, level="info")
        handler._log(f"  ops: {op_infos if op_infos else 'keine Kontur-Operationen'}", level="warning")
        handler._log(f"  live contour widget name='{live_name}' rows={live_rows}", level="info")
        handler._log(f"  available names for parting: {available}", level="info")
        if getattr(handler, "parting_contour", None):
            current = handler.parting_contour.currentText().strip()
            handler._log(f"  parting combo current text='{current}' editable={handler.parting_contour.isEditable()}", level="info")
    except Exception as exc:
        handler._log(f"[LatheEasyStep][debug] parting contour debug failed: {exc}", level="debug")


def resolve_contour_path(handler, contour_name: str):
    if not contour_name:
        return []
    contour_idx = 0
    for op in handler.model.operations:
        if op.op_type != OpType.CONTOUR:
            continue
        name = handler._contour_name_or_fallback(op, contour_idx)
        if name != contour_name:
            contour_idx += 1
            continue
        if not op.path:
            handler.model.update_geometry(op)
        try:
            return list(op.path or [])
        except Exception:
            return []
        finally:
            contour_idx += 1
    if getattr(handler, "contour_name", None) and getattr(handler, "contour_segments", None) and handler.contour_name.text().strip() == contour_name:
        try:
            return build_contour_path(
                {
                    "start_x": handler.contour_start_x.value() if getattr(handler, "contour_start_x", None) else 0.0,
                    "start_z": handler.contour_start_z.value() if getattr(handler, "contour_start_z", None) else 0.0,
                    "coord_mode": handler.contour_coord_mode.currentIndex() if getattr(handler, "contour_coord_mode", None) else 0,
                    "segments": handler._collect_contour_segments(),
                }
            )
        except Exception:
            return []
    return []


def update_parting_contour_choices(handler) -> None:
    if getattr(handler, "parting_contour", None) is None:
        handler.parting_contour = handler._get_widget_by_name("parting_contour")
    if getattr(handler, "parting_contour", None) is None:
        handler._log("[LatheEasyStep][debug] parting_contour widget not found -> skip refresh", level="debug")
        return
    names = handler._available_contour_names()
    current = handler._current_parting_contour_name()
    existing = [handler.parting_contour.itemText(i).strip() for i in range(handler.parting_contour.count())]
    if getattr(handler, "_startup_in_progress", False) and getattr(handler, "_parting_choices_initialized", False):
        if existing == names:
            handler._update_parting_ready_state()
            return
    if existing == names and (not current or current == handler._current_parting_contour_name()):
        handler._update_parting_ready_state()
        return
    handler._debug_contour_state("before refresh")
    handler.parting_contour.blockSignals(True)
    handler.parting_contour.clear()
    for name in names:
        handler.parting_contour.addItem(name, name)
    if current:
        idx = handler.parting_contour.findData(current, QtCore.Qt.UserRole)
        if idx >= 0:
            handler.parting_contour.setCurrentIndex(idx)
        else:
            handler.parting_contour.setCurrentText(current)
    elif names:
        handler.parting_contour.setCurrentIndex(0)
    handler.parting_contour.blockSignals(False)
    handler._parting_choices_initialized = True
    handler._update_parting_ready_state()
    handler._debug_contour_state("after refresh")


def update_parting_ready_state(handler, *args, **kwargs) -> None:
    if handler.btn_add is None:
        return
    if handler._current_op_type() != OpType.ABSPANEN:
        handler.btn_add.setEnabled(True)
        return
    if getattr(handler, "parting_contour", None) is None:
        handler.parting_contour = handler._get_widget_by_name("parting_contour")
    if getattr(handler, "parting_contour", None) is None:
        handler.btn_add.setEnabled(False)
        return
    available = handler._available_contour_names()
    name = handler._current_parting_contour_name()
    ready = bool(name) and name in available
    handler.btn_add.setEnabled(ready)


def update_parting_mode_visibility(handler) -> None:
    def _widget(name):
        # Widgets aus den nachgeladenen Reiterdateien sind nicht immer als
        # Attribut gebunden - dann ueber die Namenssuche. Befund 2026-10-01:
        # im echten Panel war `handler.parting_mode` dabei None, die
        # Modus-Sichtbarkeit galt immer als "Schruppen".
        found = getattr(handler, name, None)
        lookup = getattr(handler, "_get_widget_by_name", None)
        if found is None and callable(lookup):
            try:
                found = lookup(name)
            except Exception:
                found = None
        return found

    mode_combo = _widget("parting_mode")
    mode_value = _combo_data_or_default(mode_combo, default="rough")
    if str(mode_value or "").strip() == "":
        mode_idx = mode_combo.currentIndex() if mode_combo else 0
        mode_value = {0: "rough", 1: "finish", 2: "rough_finish"}.get(mode_idx, "rough")
    show_roughing = str(mode_value).strip().lower() in {"rough", "rough_finish"}
    undercut_mode = _combo_data_or_default(_widget("parting_undercut_mode"), default="")
    show_separate_relief = undercut_mode == "separate"

    allow_box = _widget("parting_allow_undercut")
    is_checked = getattr(allow_box, "isChecked", None)
    allow_undercut = bool(callable(is_checked) and is_checked())
    show_finishing = str(mode_value).strip().lower() in {"finish", "rough_finish"}
    # Vorraeumen (2026-10-01): beim Schlichten mit "Hinterschnitt erlauben"
    # raeumt das Schlichtwerkzeug nicht geschruppte Hinterschnitte/Freistiche
    # in begrenzten Zustellungen vor.
    show_preclear = show_finishing and allow_undercut
    for widget in (_widget("label_parting_preclear_depth"), _widget("parting_preclear_depth")):
        if widget is not None:
            widget.setVisible(show_preclear)
    # Eintauchvorschub nur, wo eingetaucht wird: Hinterschnitt erlauben oder
    # Freistich "Voll in Kontur" beim Schruppen, Vorraeumen beim Schlichten.
    show_plunge = (show_roughing and (allow_undercut or undercut_mode == "full")) or show_preclear
    for widget in (_widget("label_parting_plunge_feed"), _widget("parting_plunge_feed")):
        if widget is not None:
            widget.setVisible(show_plunge)
    # "Hinterschnitt erlauben" und Hinterschnitt-Modus wirken auch beim
    # reinen Schlichten (Freistich in der Schlichtkontur, Vorraeumen,
    # Hinterschnitt hinter groesserem Durchmesser) - dort bisher verborgen.
    for widget in (
        _widget("label_parting_allow_undercut"),
        _widget("parting_allow_undercut"),
        _widget("label_parting_undercut_mode"),
        _widget("parting_undercut_mode"),
    ):
        if widget is not None:
            widget.setVisible(show_roughing or show_finishing)
    for widget in (
        _widget("label_parting_depth"),
        _widget("parting_depth_per_pass"),
        _widget("label_parting_pause"),
        _widget("parting_pause_enabled"),
        _widget("label_parting_pause_distance"),
        _widget("parting_pause_distance"),
        _widget("label_parting_slice_strategy"),
        _widget("parting_slice_strategy"),
        _widget("label_parting_finish_allow_x"),
        _widget("parting_finish_allow_x"),
        _widget("label_parting_finish_allow_z"),
        _widget("parting_finish_allow_z"),
        _widget("label_parting_output_preference"),
        _widget("parting_output_preference"),
    ):
        if widget is not None:
            widget.setVisible(show_roughing)
    for widget in (
        _widget("label_parting_undercut_tool"),
        _widget("parting_undercut_tool"),
        _widget("label_parting_undercut_spindle"),
        _widget("parting_undercut_spindle"),
        _widget("label_parting_undercut_feed"),
        _widget("parting_undercut_feed"),
        _widget("label_parting_optional_stop_before_undercut"),
        _widget("parting_optional_stop_before_undercut"),
    ):
        if widget is not None:
            widget.setVisible(show_roughing and show_separate_relief)
    for hidden_widget in (_widget("label_parting_slice_step"), _widget("parting_slice_step")):
        if hidden_widget is not None:
            hidden_widget.setVisible(False)


def init_contour_table(handler) -> None:
    table = handler.contour_segments
    if table is None:
        return
    lang = _lang(handler)
    table.setColumnCount(11)
    table.setHorizontalHeaderLabels(
        [
            TRANSLATIONS.tr("runtime.contour.header.type", lang),
            "X",
            "Z",
            TRANSLATIONS.tr("runtime.contour.header.edge", lang),
            TRANSLATIONS.tr("runtime.contour.header.size", lang),
            TRANSLATIONS.tr("runtime.contour.header.arc", lang),
            TRANSLATIONS.tr("runtime.contour.header.feature", lang),
            TRANSLATIONS.tr("runtime.contour.header.thread", lang),
            TRANSLATIONS.tr("runtime.contour.header.relief_form", lang),
            TRANSLATIONS.tr("runtime.contour.header.side", lang),
            TRANSLATIONS.tr("runtime.contour.header.location", lang),
        ]
    )
    try:
        table.setEditTriggers(QtWidgets.QAbstractItemView.AllEditTriggers)
        table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectItems)
    except Exception:
        pass
    try:
        header = table.horizontalHeader()
        header.setStretchLastSection(True)
    except Exception:
        pass
    try:
        table.setStyleSheet(
            "QTableWidget { background: #f5f5f5; color: #000000; gridline-color: #808080; }"
            "QHeaderView::section { background: #d0d0d0; color: #000000; }"
            "QTableWidget::item { color: #000000; background: #ffffff; }"
        )
        table.setAlternatingRowColors(True)
        table.setShowGrid(True)
    except Exception:
        pass
    try:
        widths = [60, 80, 80, 80, 80, 80, 110, 90, 90, 80, 70]
        for i, w in enumerate(widths):
            table.setColumnWidth(i, w)
    except Exception:
        pass


def _bound_contour_index(handler) -> int:
    """Index des Kontur-Steps, dem das Formular gehoert, sonst -1 (Entwurf
    einer neuen Kontur). Seit 2026-09-29 bestimmt die Formularbindung das
    Ziel, nicht mehr die Listenzeile plus `_op_row_user_selected`."""
    idx = getattr(handler, "_active_form_operation_index", -1)
    operations = getattr(getattr(handler, "model", None), "operations", None) or []
    if 0 <= idx < len(operations) and operations[idx].op_type == OpType.CONTOUR:
        return idx
    return -1


def contour_name_taken(handler, name, *, ignore_index: int = -1) -> bool:
    wanted = str(name or "").strip()
    if not wanted:
        return False
    return any(
        index != ignore_index
        and op.op_type == OpType.CONTOUR
        and str(op.params.get("name") or "").strip() == wanted
        for index, op in enumerate(handler.model.operations)
    )


def _sync_selected_contour_operation_or_restore(handler) -> None:
    """Kontur-Aenderung in den gebundenen Kontur-Step uebernehmen. Ein
    direkter Zellen-Text-Edit (`handle_contour_table_change()`) oder ein
    Kantentyp-Wechsel kann ueber eine ANDERE Zeile mit ungueltigem Text
    scheitern (LES-052 Abschnitt 3, Audit 2026-09-21);
    `sync_form_to_operation()` rollt `op.params` dann zurueck, hier wird
    zusaetzlich die Tabelle aus dem unveraenderten Step wiederhergestellt.
    Dirty markiert `sync_form_to_operation()` bei inhaltlicher Aenderung."""
    idx = _bound_contour_index(handler)
    try:
        handler._update_selected_operation()
    except Exception as exc:
        handler._log(f"[LatheEasyStep][debug] Kontur-Aenderung abgelehnt (Step {idx}): {exc!r}", level="warning")
        if idx >= 0:
            try:
                handler._load_params_to_form(handler.model.operations[idx])
            except Exception:
                pass


def handle_contour_new(handler) -> None:
    """"Neue Kontur" (Funktionsaudit 2026-09-29): das Formular wird Entwurf
    einer neuen, leeren Kontur. Ein bisher bearbeiteter Step wird vorher
    abgeglichen und losgeloest (wie beim Reiterwechsel); danach leert die
    Aktion nur das Formular (Segmente, Name) - kein vorhandener Step wird
    veraendert. Vorher musste jede vorbefuellte Zeile einzeln geloescht
    werden."""
    from .ui_selection import release_form_binding

    release_form_binding(handler, None)
    handler._ensure_contour_widgets()
    table = handler.contour_segments
    if table is not None:
        table.blockSignals(True)
        try:
            table.setRowCount(0)
        finally:
            table.blockSignals(False)
    name = getattr(handler, "contour_name", None)
    if name is not None:
        name.blockSignals(True)
        try:
            name.clear()
        finally:
            name.blockSignals(False)
    handler._contour_row_user_selected = False
    handler._update_contour_preview_temp()
    handler._sync_contour_edge_controls()


def handle_contour_add_segment(handler) -> None:
    handler._ensure_contour_widgets()
    table = handler.contour_segments
    if table is None:
        return
    handler._init_contour_table()
    row = table.rowCount()
    # Bedienfehler-Block 2026-10-05: das neue Segment beginnt und endet am
    # aktuellen Konturende (Nullsegment), in beiden Eingabearten gleich -
    # absolut der Endpunkt, inkrementell Delta 0/0. Bisher wurden die
    # Rohwerte der Vorzeile kopiert; inkrementell entstand dadurch ein
    # weiteres gleich langes Segment.
    mode_widget = getattr(handler, "contour_coord_mode", None)
    if mode_widget is not None and mode_widget.currentIndex() == 1:
        default_x = default_z = 0.0
    else:
        try:
            default_x, default_z = contour_points(_contour_params_from_form(handler))[-1]
        except Exception:
            # ungueltige Zelle: am Startpunkt beginnen (Anwender korrigiert ohnehin)
            default_x = handler.contour_start_x.value() if handler.contour_start_x else 0.0
            default_z = handler.contour_start_z.value() if handler.contour_start_z else 0.0
    table.insertRow(row)

    def _mk_item(text):
        it = QtWidgets.QTableWidgetItem(text)
        try:
            it.setFlags(QtCore.Qt.ItemIsSelectable | QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsEditable)
        except Exception:
            pass
        try:
            it.setForeground(QtGui.QBrush(QtGui.QColor("#000000")))
            it.setBackground(QtGui.QBrush(QtGui.QColor("#ffffff")))
        except Exception:
            pass
        return it

    table.setItem(row, 0, _mk_item("XZ"))
    table.setItem(row, 1, _mk_item(f"{default_x:.3f}"))
    table.setItem(row, 2, _mk_item(f"{default_z:.3f}"))
    edge_data = str(getattr(handler, "_contour_edge_template_data", "none") or "none").strip().lower()
    edge_size = handler._contour_edge_template_size if edge_data in {"chamfer", "radius"} else 0.0
    edge_combo = QtWidgets.QComboBox()
    _populate_combo(edge_combo, CONTOUR_EDGE_OPTIONS, _lang(handler), current_value=edge_data)
    edge_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
    table.setCellWidget(row, 3, edge_combo)
    table.setItem(row, 4, _mk_item(f"{edge_size:.3f}"))
    arc_data = str(getattr(handler, "_contour_arc_template_data", "auto") or "auto").strip().lower()
    arc_combo = QtWidgets.QComboBox()
    _populate_combo(arc_combo, CONTOUR_ARC_OPTIONS, _lang(handler), current_value=arc_data)
    arc_combo.setEnabled(_combo_data_or_default(edge_combo, "none") == "radius")
    arc_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
    table.setCellWidget(row, 5, arc_combo)
    feature_combo = QtWidgets.QComboBox()
    _populate_combo(feature_combo, CONTOUR_FEATURE_OPTIONS, _lang(handler), current_value="none")
    feature_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
    table.setCellWidget(row, 6, feature_combo)
    thread_combo = QtWidgets.QComboBox()
    thread_combo.addItem("", "")
    for value in RELIEF_THREAD_SIZES:
        thread_combo.addItem(value, value)
    thread_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
    table.setCellWidget(row, 7, thread_combo)
    norm_combo = QtWidgets.QComboBox()
    populate_relief_form_combo(norm_combo, _lang(handler))
    norm_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
    table.setCellWidget(row, 8, norm_combo)
    side_combo = QtWidgets.QComboBox()
    _populate_combo(side_combo, CONTOUR_SIDE_OPTIONS, _lang(handler), current_value="external")
    side_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
    table.setCellWidget(row, 9, side_combo)
    orient_combo = QtWidgets.QComboBox()
    _populate_combo(orient_combo, CONTOUR_ORIENTATION_OPTIONS, _lang(handler), current_value="end")
    orient_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
    table.setCellWidget(row, 10, orient_combo)
    table.setCurrentCell(row, 0)
    try:
        table.setRowHeight(row, 22)
        table.show()
        table.raise_()
    except Exception:
        pass
    try:
        cells = []
        for r in range(table.rowCount()):
            cells.append([table.item(r, c).text() if table.item(r, c) else "" for c in range(table.columnCount())])
        handler._log(f"[LatheEasyStep][debug] contour rows={table.rowCount()} data={cells}", level="debug")
    except Exception:
        pass
    handler._contour_row_user_selected = False
    handler._update_selected_operation()
    handler._update_contour_preview_temp()
    handler._sync_contour_edge_controls()


def handle_contour_delete_segment(handler) -> None:
    table = handler.contour_segments
    if table is None:
        return
    row = table.currentRow()
    if row < 0:
        return
    table.removeRow(row)
    # SICHERHEITSFUND 2026-09-20 (LES-052 Abschnitt 3, bestaetigt und
    # reproduziert): Loeschen der letzten verbleibenden Segmentzeile liess
    # update_geometry() ueber build_contour_path() mit einem TypeError
    # scheitern (siehe contour_logic.build_contour_variants()-Fix). Die
    # Tabellenzeile war zu diesem Zeitpunkt aber schon entfernt - siehe
    # _sync_selected_contour_operation_or_restore() fuer die Wiederherstellung.
    _sync_selected_contour_operation_or_restore(handler)
    handler._update_contour_preview_temp()
    handler._sync_contour_edge_controls()


def handle_contour_move_up(handler) -> None:
    table = handler.contour_segments
    if table is None:
        return
    row = table.currentRow()
    if row <= 0:
        return
    table.insertRow(row - 1)
    for col in range(table.columnCount()):
        item = table.takeItem(row + 1, col)
        table.setItem(row - 1, col, item)
        try:
            w = table.cellWidget(row + 1, col)
            if w is not None:
                table.removeCellWidget(row + 1, col)
                table.setCellWidget(row - 1, col, w)
        except Exception:
            pass
    table.removeRow(row + 1)
    table.setCurrentCell(row - 1, 0)
    handler._update_selected_operation()
    handler._update_contour_preview_temp()


def handle_contour_move_down(handler) -> None:
    table = handler.contour_segments
    if table is None:
        return
    row = table.currentRow()
    if row < 0 or row >= table.rowCount() - 1:
        return
    table.insertRow(row + 2)
    for col in range(table.columnCount()):
        item = table.takeItem(row, col)
        table.setItem(row + 2, col, item)
        try:
            w = table.cellWidget(row, col)
            if w is not None:
                table.removeCellWidget(row, col)
                table.setCellWidget(row + 2, col, w)
        except Exception:
            pass
    table.removeRow(row)
    table.setCurrentCell(row + 1, 0)
    handler._update_selected_operation()
    handler._update_contour_preview_temp()
    handler._sync_contour_edge_controls()


def handle_contour_table_change(handler, *args, **kwargs) -> None:
    # SICHERHEITSFUND 2026-09-21 (LES-052 Abschnitt 3, bestaetigt und
    # reproduziert): ein direkter Zellen-Text-Edit auf eine nicht-numerische
    # Eingabe (z. B. X/Z/Kantenmass) laesst finite_float() ueber
    # _collect_contour_segments() mit einem ValueError scheitern - vorher
    # unbehandelt, Tabelle blieb auf dem abgelehnten Text stehen, obwohl
    # op.params bereits korrekt zurueckgerollt war, und nie dirty markiert.
    _sync_selected_contour_operation_or_restore(handler)
    handler._update_contour_preview_temp()
    handler._sync_contour_edge_controls()


def handle_contour_start_change(handler, *args, **kwargs) -> None:
    """LES-052 Abschnitt 3 (Audit 2026-09-20, bestaetigter Fund):
    contour_start_x/contour_start_z sind fachliche Kontur-Parameter (Teil
    von `_collect_params(OpType.CONTOUR)`, siehe `ui_params.py`), waren
    aber nur an `_update_contour_preview_temp()` angebunden (siehe
    `lathe_easystep_handler.py`) - eine Aenderung aktualisierte damit
    ausschliesslich die Live-Vorschau, nie zuverlaessig das Modell eines
    bereits bestehenden, ausgewaehlten Kontur-Steps und nie dessen
    Dirty-State (auch der Katch-up-Sync beim Stepwechsel in
    `handle_selection_change()` markiert nicht dirty). Diese zusaetzliche
    Anbindung synchronisiert wie jede andere Kontur-Aenderung."""
    handler._update_selected_operation()


def handle_contour_name_change(handler, *args, **kwargs) -> None:
    """Der Konturname identifiziert die Kontur fuer verweisende
    ABSPANEN-Steps (`contour_name`). Anwenderpruefung 2026-09-29: das
    Umbenennen der gebundenen Kontur liess diese Verweise auf dem alten
    Namen stehen (Kontur danach nicht mehr auffindbar). Verweise ziehen
    jetzt mit; ein leerer oder bereits von einer anderen Kontur belegter
    Name wird (noch) nicht uebernommen - beim Tippen eines neuen Namens
    koennen Zwischenstaende kurz kollidieren."""
    idx = _bound_contour_index(handler)
    if idx < 0:
        return
    op = handler.model.operations[idx]
    old = str(op.params.get("name") or "").strip()
    widget = getattr(handler, "contour_name", None)
    new = str(widget.text() if widget is not None else "").strip()
    if not new or (new != old and contour_name_taken(handler, new, ignore_index=idx)):
        return
    handler._update_selected_operation()
    if not old or new == old or str(op.params.get("name") or "").strip() != new:
        return
    for index, other in enumerate(handler.model.operations):
        if other.op_type == OpType.ABSPANEN and str(other.params.get("contour_name") or "").strip() == old:
            other.params["contour_name"] = new
            try:
                description = handler._describe_operation(other, index + 1)
                StepListView(handler).set_item_text(index, description)
                update_auto_comment(other, description)
                handler._mark_dirty(operation_index=index)
            except Exception:
                pass
    try:
        handler._update_parting_contour_choices()
    except Exception:
        pass


def handle_contour_row_select(handler, *args, **kwargs) -> None:
    table = handler.contour_segments
    handler._contour_row_user_selected = bool(table and table.currentRow() >= 0)
    handler._sync_contour_edge_controls()


def handle_contour_edge_change(handler, *args, **kwargs) -> None:
    edge_data = _combo_data_or_default(handler.contour_edge_type, default="none")
    edge_size = handler.contour_edge_size.value() if handler.contour_edge_size else 0.0
    handler._contour_edge_template_data = edge_data
    handler._contour_edge_template_size = edge_size
    table = handler.contour_segments
    if table is not None and table.currentRow() >= 0:
        handler._write_contour_row(table.currentRow(), edge_text=edge_data, edge_size=edge_size)
        # SICHERHEITSFUND 2026-09-21 (LES-052 Abschnitt 3): derselbe
        # geteilte Fehlerfall wie handle_contour_table_change() - eine
        # ANDERE Zeile kann bereits ungueltigen Text enthalten, auch wenn
        # der hier geschriebene Kantenwert selbst immer aus begrenzten
        # Widgets (Combo/DoubleSpinBox) stammt.
        _sync_selected_contour_operation_or_restore(handler)
        handler._update_contour_preview_temp()
    handler._sync_contour_edge_controls()


def update_contour_preview_temp(handler) -> None:
    try:
        segs = handler._collect_contour_segments()
        if not segs:
            handler._set_preview_paths([])
            return
        params = {
            "start_x": getattr(handler, "contour_start_x", None).value() if getattr(handler, "contour_start_x", None) else 0.0,
            "start_z": getattr(handler, "contour_start_z", None).value() if getattr(handler, "contour_start_z", None) else 0.0,
            "coord_mode": getattr(handler, "contour_coord_mode", None).currentIndex() if getattr(handler, "contour_coord_mode", None) else 0,
            "segments": segs,
        }
        _ok, errs = validate_contour_segments_for_profile(params)
        if errs:
            handler._log("[LatheEasyStep][contour][INVALID]", level="error")
            for err in errs:
                handler._log("  -", err, level="info")
            handler._set_preview_paths([])
            return
        primitives = build_contour_path(params)
        handler._log(f"[LatheEasyStep][debug] contour preview OK: {len(segs)} segments, {len(primitives)} primitives", level="debug")
        handler._set_preview_paths([primitives])
    except Exception as exc:
        handler._log("[LatheEasyStep] _update_contour_preview_temp ERROR:", exc, level="error")
        handler._set_preview_paths([])


def sync_contour_edge_controls(handler) -> None:
    table = handler.contour_segments
    if table is None:
        return
    row = table.currentRow()
    edge_data = str(getattr(handler, "_contour_edge_template_data", "none") or "none")
    size_val = handler._contour_edge_template_size
    if row >= 0:
        edge_item = table.item(row, 3)
        edge_widget = table.cellWidget(row, 3)
        size_item = table.item(row, 4)
        if edge_widget is not None and hasattr(edge_widget, "currentData"):
            edge_data = str(edge_widget.currentData() or "none").strip().lower()
        elif edge_item and edge_item.text():
            edge_data = edge_item.text().strip().lower()
        if size_item and size_item.text():
            try:
                size_val = float(size_item.text())
            except Exception:
                size_val = 0.0
    if handler.contour_edge_type:
        idx = handler.contour_edge_type.findData(edge_data, QtCore.Qt.UserRole)
        if idx < 0:
            idx = 0
        handler.contour_edge_type.blockSignals(True)
        handler.contour_edge_type.setCurrentIndex(idx)
        handler.contour_edge_type.blockSignals(False)
    edge_data_ctrl = _combo_data_or_default(handler.contour_edge_type, default=edge_data)
    enable_size = edge_data_ctrl in {"chamfer", "radius"} or edge_data == "chamfer_legacy"
    if handler.label_contour_edge_size:
        handler.label_contour_edge_size.setVisible(True)
        handler.label_contour_edge_size.setEnabled(True)
    if handler.contour_edge_size:
        handler.contour_edge_size.blockSignals(True)
        handler.contour_edge_size.setVisible(True)
        handler.contour_edge_size.setEnabled(enable_size)
        handler.contour_edge_size.setValue(size_val)
        handler.contour_edge_size.blockSignals(False)


# --- Grafische Konturpunkt-Bearbeitung (2026-10-04) ---------------------------
# Die Vorschau liefert Werkstueckkoordinaten (X Durchmesser, Z; bei aktivem
# Fang bereits gerastert). Geschrieben wird ausschliesslich in die bestehenden
# Kontur-Eingaben (Startpunkt, Tabellenzeilen) - danach laeuft derselbe Weg wie
# bei einer Tabelleneingabe (Modell-Sync, Dirty-State, Vorschau). Nur eine
# Benutzeraktion (Klick/Ziehen) aendert Koordinaten; Laden oder Einschalten von
# Raster/Fang aendert nichts.

def _contour_params_from_form(handler) -> dict:
    start_x = getattr(handler, "contour_start_x", None)
    start_z = getattr(handler, "contour_start_z", None)
    mode = getattr(handler, "contour_coord_mode", None)
    return {
        "start_x": start_x.value() if start_x is not None else 0.0,
        "start_z": start_z.value() if start_z is not None else 0.0,
        "coord_mode": mode.currentIndex() if mode is not None else 0,
        "segments": handler._collect_contour_segments(),
    }


def contour_edit_points(handler) -> list:
    """Absolute Konturpunkte (Start + Segmentenden) der Kontur im Formular,
    nur im Kontur-Reiter; sonst leer (keine Bearbeitung)."""
    try:
        if handler._current_op_type() != OpType.CONTOUR:
            return []
        return contour_points(_contour_params_from_form(handler))
    except Exception:
        return []


def _set_cell(table, row: int, column: int, value: float) -> None:
    item = table.item(row, column)
    if item is None:
        item = QtWidgets.QTableWidgetItem("")
        table.setItem(row, column, item)
    item.setText(f"{value:.3f}")


def _write_contour_point(handler, index: int, x: float, z: float, points: list, incremental: bool) -> None:
    """Punkt index (0 = Start, i = Ende von Zeile i-1) auf (x, z) setzen; bei
    inkrementeller Eingabe die Folgezeile so nachfuehren, dass der naechste
    Punkt an seiner Stelle bleibt."""
    table = handler.contour_segments
    if index == 0:
        for widget, value in ((handler.contour_start_x, x), (handler.contour_start_z, z)):
            if widget is not None:
                widget.blockSignals(True)
                try:
                    widget.setValue(value)
                finally:
                    widget.blockSignals(False)
    else:
        prev_x, prev_z = points[index - 1]
        _set_cell(table, index - 1, 1, x - prev_x if incremental else x)
        _set_cell(table, index - 1, 2, z - prev_z if incremental else z)
    if incremental and index + 1 < len(points):
        next_x, next_z = points[index + 1]
        _set_cell(table, index, 1, next_x - x)
        _set_cell(table, index, 2, next_z - z)


def _after_contour_point_edit(handler, start_changed: bool) -> None:
    if start_changed:
        handler._handle_contour_start_change()
    handler._handle_contour_table_change()


def contour_edit_move_point(handler, index: int, x: float, z: float) -> None:
    if handler._current_op_type() != OpType.CONTOUR or handler.contour_segments is None:
        return
    params = _contour_params_from_form(handler)
    try:
        points = contour_points(params)
    except Exception:
        return
    if not 0 <= index < len(points):
        return
    table = handler.contour_segments
    table.blockSignals(True)
    try:
        _write_contour_point(handler, index, float(x), float(z), points, int(params["coord_mode"]) == 1)
    finally:
        table.blockSignals(False)
    _after_contour_point_edit(handler, index == 0)


def contour_edit_add_point(handler, x: float, z: float) -> None:
    """Neues Segment am Konturende mit Endpunkt (x, z) - wie "Segment
    hinzufuegen", danach die Koordinaten des Klicks."""
    if handler._current_op_type() != OpType.CONTOUR or handler.contour_segments is None:
        return
    params = _contour_params_from_form(handler)
    try:
        points = contour_points(params)
    except Exception:
        return
    table = handler.contour_segments
    table.blockSignals(True)
    try:
        handler._handle_contour_add_segment()
        row = table.rowCount() - 1
        last_x, last_z = points[-1]
        incremental = int(params["coord_mode"]) == 1
        _set_cell(table, row, 1, float(x) - last_x if incremental else float(x))
        _set_cell(table, row, 2, float(z) - last_z if incremental else float(z))
    finally:
        table.blockSignals(False)
    _after_contour_point_edit(handler, False)
