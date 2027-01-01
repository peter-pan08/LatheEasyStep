from __future__ import annotations

from qtpy import QtCore, QtWidgets

from .ui_contour import RELIEF_THREAD_SIZES, populate_relief_form_combo
from .contour_logic import RELIEF_UNDECIDED, normalize_relief_surface, normalize_thread_relief_mode
from .model import OpType, Operation
from .ui_visibility import update_relief_op_visibility, update_thread_relief_visibility
from .ui_helpers import current_language as _lang, populate_combo as _populate_combo
from .translations import TRANSLATIONS


CONTOUR_EDGE_OPTIONS = [
    ("none", "combo.contour_edge_type.none"),
    ("chamfer", "combo.contour_edge_type.chamfer"),
    ("radius", "combo.contour_edge_type.radius"),
]
# Nur in Zeilen, die eine Fase aus einem Programm vor Format 5 tragen (bleibt erhalten, bis der Anwender umstellt)
CONTOUR_EDGE_OPTIONS_LEGACY = CONTOUR_EDGE_OPTIONS + [("chamfer_legacy", "combo.contour_edge_type.chamfer_legacy")]
CONTOUR_ARC_OPTIONS = [
    ("auto", "runtime.contour.arc.auto"),
    ("outer", "runtime.contour.arc.outer"),
    ("inner", "runtime.contour.arc.inner"),
]
CONTOUR_FEATURE_OPTIONS = [
    ("none", "runtime.contour.feature.none"),
    ("din_relief", "runtime.contour.feature.din_relief"),
]
CONTOUR_SIDE_OPTIONS = [
    ("external", "runtime.contour.side.external"),
    ("internal", "runtime.contour.side.internal"),
]
CONTOUR_ORIENTATION_OPTIONS = [
    ("end", "runtime.contour.orientation.end"),
    ("start", "runtime.contour.orientation.start"),
]


def load_operation_params_to_form(handler, op: Operation) -> None:
    """Schritt ins Formular laden und danach die Werkzeugvorschauen aktualisieren.

    Die Widgetwerte werden unter blockSignals gesetzt, daher loest das Laden den Vorschau-Slot nicht aus; ohne diese zentrale
    Aktualisierung blieben die Werkzeugbilder nach Laden/Schrittwechsel leer bzw. beim vorherigen Schritt stehen."""
    try:
        _load_operation_params_to_form(handler, op)
    finally:
        _refresh_tool_previews_after_load(handler)
        _record_form_baseline(handler, op)


def _record_form_baseline(handler, op: Operation) -> None:
    """Formularinhalt unmittelbar nach dem Laden merken.

    Aeltere Projektdateien kennen neuere Parameter nicht; das Formular zeigt dafuer Vorgabewerte. Beim Verlassen des Schritts
    uebernahm `sync_form_to_operation` diese Vorgaben und markierte das Projekt als "geaendert", obwohl der Anwender nichts
    angefasst hatte (nur Schritt anklicken genuegte). Mit dem Vergleich gegen diesen Stand zaehlen nur echte Eingaben."""
    try:
        if op.op_type == OpType.PROGRAM_HEADER:
            collected = handler._collect_program_header()
        else:
            collected = handler._collect_params(op.op_type)
        handler._form_baseline = {"op": op, "content": _baseline_content(collected)}
    except Exception:
        handler._form_baseline = None


def _baseline_content(params) -> dict:
    from .ui_program import _content
    return dict(_content(params))


def _refresh_tool_previews_after_load(handler) -> None:
    try:
        handler._update_tool_previews()
    except Exception as exc:  # Vorschau darf das Laden nie verhindern
        try:
            handler._log(f"[LatheEasyStep] tool preview refresh failed: {exc}", level="warning")
        except Exception:
            pass


def _load_operation_params_to_form(handler, op: Operation) -> None:
    handler._setup_param_maps()
    if op.op_type == OpType.PROGRAM_HEADER:
        handler._load_program_header_to_form(op.params)
        return

    widgets = handler.param_widgets.get(op.op_type, {})
    for key, widget in widgets.items():
        if widget is None:
            continue
        if key == "spindle_mode" and key not in op.params:
            # Aeltere/geladene Operationen ohne gespeicherten spindle_mode
            # (der Parameter wurde spaeter eingefuehrt) duerfen die Combo NICHT
            # auf dem Wert der zuvor angezeigten Operation stehen lassen -
            # sonst zeigt z. B. ein Wechsel von einer CSS- zu einer
            # Festdrehzahl-Operation weiterhin "CSS" und damit das falsche
            # Feld (Drehzahl/Schnittgeschwindigkeit) an.
            # Fehlender Wert faellt explizit auf "fixed" (G97) zurueck -
            # rueckwaertskompatibel zum bisherigen alleinigen Verhalten.
            widget.blockSignals(True)
            idx = widget.findData("fixed")
            widget.setCurrentIndex(idx if idx >= 0 else 0)
            widget.blockSignals(False)
            continue
        if key == "preclear_depth" and key not in op.params:
            # Vorraeumen: Steps ohne diesen Wert (vorher erstellt)
            # zeigen ausdruecklich 0 = "nicht gesetzt" - nicht den Wert des
            # zuvor angezeigten Steps. Der Generator lehnt 0 mit Grund ab,
            # sobald vorgeraeumt werden muss.
            widget.blockSignals(True)
            widget.setValue(0.0)
            widget.blockSignals(False)
            continue
        if key not in op.params:
            continue
        widget.blockSignals(True)
        val = op.params[key]
        if op.op_type == OpType.THREAD and key == "relief_mode":
            val = normalize_thread_relief_mode(val)
            if val == RELIEF_UNDECIDED:
                # unbekannte Altdaten: keine Auswahl anzeigen, nichts raten - der Anwender waehlt (NC bleibt gesperrt)
                widget.setCurrentIndex(-1)
                widget.blockSignals(False)
                continue
        if op.op_type == OpType.THREAD and key == "relief_surface":
            val = normalize_relief_surface(val)
        if isinstance(widget, QtWidgets.QComboBox):
            if key == "slice_strategy":
                # slice_strategy has domain-specific codes (1=parallel_x,
                # 2=parallel_z); a value that doesn't map to one of those must
                # show as "no selection", not fall through to the generic
                # int-as-index guess below, which would silently display an
                # unrelated (or entirely fabricated) strategy as if chosen.
                if not handler._select_slice_strategy_index(widget, val):
                    widget.setCurrentIndex(-1)
                widget.blockSignals(False)
                continue
            if key == "tool":
                # Werkzeug-Combos werden aus der geladenen Werkzeugtabelle neu
                # aufgebaut (siehe populate_tool_combos()); ihre Item-Reihenfolge
                # ist die Werkzeugnummer-Sortierung, kein stabiler Index. Wurde
                # die Combo noch nicht (oder mit einer anderen Tabelle) befuellt,
                # darf int(val) NICHT als Positions-Index missverstanden werden -
                # das wuerde ein falsches Werkzeug zeigen, ohne dass es auffaellt.
                # Ohne Treffer bleibt die Combo auf dem "bitte waehlen"-Platzhalter.
                try:
                    data_idx = widget.findData(val)
                except Exception:
                    data_idx = -1
                if data_idx < 0:
                    # Werkzeug nicht in der geladenen
                    # Tabelle (z. B. Programm mit anderer tool.tbl) - vorher
                    # sprang die Combo auf "0"; beim naechsten Abgleich bekam
                    # der Step still Werkzeug 0. Die Nummer bleibt als eigener,
                    # gekennzeichneter Eintrag erhalten.
                    try:
                        tool_no = int(float(val))
                    except (TypeError, ValueError):
                        tool_no = 0
                    if tool_no > 0:
                        widget.addItem(
                            TRANSLATIONS.tr("runtime.tool.combo.missing", _lang(handler)).format(tool=tool_no),
                            tool_no,
                        )
                        data_idx = widget.count() - 1
                widget.setCurrentIndex(data_idx if data_idx >= 0 else 0)
                widget.blockSignals(False)
                continue
            handled = False
            try:
                data_idx = widget.findData(val)
            except Exception:
                data_idx = -1
            if data_idx >= 0:
                widget.setCurrentIndex(data_idx)
                handled = True
            if not handled:
                try:
                    widget.setCurrentIndex(int(val))
                    handled = True
                except Exception:
                    try:
                        txt = str(val).strip()
                        idx = widget.findText(txt)
                        if idx >= 0:
                            widget.setCurrentIndex(idx)
                            handled = True
                    except Exception:
                        pass
        elif isinstance(widget, QtWidgets.QAbstractButton):
            widget.setChecked(bool(val))
        else:
            try:
                if isinstance(widget, QtWidgets.QSpinBox):
                    widget.setValue(int(val))
                else:
                    widget.setValue(val)
            except Exception:
                try:
                    widget.setValue(float(val))
                except Exception:
                    pass
        widget.blockSignals(False)

    if op.op_type == OpType.THREAD:
        update_thread_relief_visibility(handler)
    elif op.op_type == OpType.RELIEF:
        update_relief_op_visibility(handler)
    if op.op_type == OpType.CONTOUR:
        _load_contour_operation_to_form(handler, op)
        return

    if op.op_type == OpType.ABSPANEN and getattr(handler, "parting_contour", None):
        name = str(op.params.get("contour_name") or "")
        handler.parting_contour.blockSignals(True)
        idx = handler.parting_contour.findData(name, QtCore.Qt.UserRole)
        if idx >= 0:
            handler.parting_contour.setCurrentIndex(idx)
        else:
            handler.parting_contour.setCurrentText(name)
        handler.parting_contour.blockSignals(False)
        handler._update_parting_ready_state()
        handler._update_parting_mode_visibility()
    if op.op_type == OpType.GROOVE:
        try:
            handler._update_groove_tab_ui()
        except Exception:
            pass


def _load_contour_operation_to_form(handler, op: Operation) -> None:
    handler._ensure_contour_widgets()
    handler._init_contour_table()

    if getattr(handler, "contour_name", None):
        try:
            handler.contour_name.blockSignals(True)
            handler.contour_name.setText(str(op.params.get("name") or "").strip())
        finally:
            handler.contour_name.blockSignals(False)

    table = getattr(handler, "contour_segments", None)
    if table is not None:
        segs = op.params.get("segments") or []
        table.blockSignals(True)
        table.setRowCount(0)

        def mode_to_text(mode: str) -> str:
            mode = (mode or "xz").lower()
            if mode == "x":
                return "X"
            if mode == "z":
                return "Z"
            return "XZ"

        def edge_to_data(edge: str) -> str:
            edge = (edge or "none").lower()
            if edge in ("chamfer", "fase"):
                return "chamfer"
            if edge == "chamfer_legacy":
                return "chamfer_legacy"
            if edge == "radius":
                return "radius"
            return "none"

        def make_item(text: str) -> QtWidgets.QTableWidgetItem:
            item = QtWidgets.QTableWidgetItem(text)
            try:
                item.setFlags(
                    QtCore.Qt.ItemIsSelectable
                    | QtCore.Qt.ItemIsEnabled
                    | QtCore.Qt.ItemIsEditable
                )
            except Exception:
                pass
            return item

        for row, seg in enumerate(segs):
            table.insertRow(row)
            mode_txt = mode_to_text(seg.get("mode"))
            x_empty = bool(seg.get("x_empty", False))
            z_empty = bool(seg.get("z_empty", False))
            x_val = "" if x_empty else f"{float(seg.get('x', 0.0)):.3f}"
            z_val = "" if z_empty else f"{float(seg.get('z', 0.0)):.3f}"
            edge_data = edge_to_data(seg.get("edge"))
            size_val = f"{float(seg.get('edge_size', 0.0) or 0.0):.3f}"
            arc_txt = seg.get("arc_side", "auto")
            feature = seg.get("feature") if isinstance(seg.get("feature"), dict) else {}
            feature_type = str(feature.get("feature_type") or "none").strip().lower()
            thread_size_txt = str(feature.get("thread_size") or "").strip().upper()
            relief_form = str(feature.get("relief_mode") or "").strip().lower()
            side_data = "internal" if bool(feature.get("internal")) or str(feature.get("side") or "").strip().lower() in ("internal", "inner") else "external"
            orient_data = "start" if str(feature.get("orientation") or "end").strip().lower() == "start" else "end"
            lang = _lang(handler)

            table.setItem(row, 0, make_item(mode_txt))
            table.setItem(row, 1, make_item(x_val))
            table.setItem(row, 2, make_item(z_val))

            edge_combo = QtWidgets.QComboBox()
            _populate_combo(edge_combo, CONTOUR_EDGE_OPTIONS_LEGACY if edge_data == "chamfer_legacy"
                            else CONTOUR_EDGE_OPTIONS, lang, current_value=edge_data)
            edge_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
            table.setCellWidget(row, 3, edge_combo)

            table.setItem(row, 4, make_item(size_val))

            arc_combo = QtWidgets.QComboBox()
            _populate_combo(arc_combo, CONTOUR_ARC_OPTIONS, lang, current_value=arc_txt)
            arc_combo.setEnabled(edge_data == "radius")
            arc_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
            table.setCellWidget(row, 5, arc_combo)

            feature_combo = QtWidgets.QComboBox()
            _populate_combo(feature_combo, CONTOUR_FEATURE_OPTIONS, lang, current_value=feature_type)
            feature_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
            table.setCellWidget(row, 6, feature_combo)

            thread_combo = QtWidgets.QComboBox()
            thread_combo.addItem("", "")
            for value in RELIEF_THREAD_SIZES:
                thread_combo.addItem(value, value)
            if thread_size_txt:
                idx = thread_combo.findData(thread_size_txt, QtCore.Qt.UserRole)
                thread_combo.setCurrentIndex(idx if idx >= 0 else 0)
            thread_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
            table.setCellWidget(row, 7, thread_combo)

            norm_combo = QtWidgets.QComboBox()
            populate_relief_form_combo(norm_combo, lang, relief_form)
            norm_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
            table.setCellWidget(row, 8, norm_combo)

            side_combo = QtWidgets.QComboBox()
            _populate_combo(side_combo, CONTOUR_SIDE_OPTIONS, lang, current_value=side_data)
            idx = side_combo.findData(side_data, QtCore.Qt.UserRole)
            side_combo.setCurrentIndex(idx if idx >= 0 else 0)
            side_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
            table.setCellWidget(row, 9, side_combo)

            orient_combo = QtWidgets.QComboBox()
            _populate_combo(orient_combo, CONTOUR_ORIENTATION_OPTIONS, lang, current_value=orient_data)
            idx = orient_combo.findData(orient_data, QtCore.Qt.UserRole)
            orient_combo.setCurrentIndex(idx if idx >= 0 else 0)
            orient_combo.currentIndexChanged.connect(handler._handle_contour_table_change)
            table.setCellWidget(row, 10, orient_combo)

        table.blockSignals(False)
        if table.rowCount() > 0:
            table.setCurrentCell(0, 0)

    handler._contour_row_user_selected = False
    handler._sync_contour_edge_controls()
    handler._update_contour_preview_temp()
    handler._update_parting_contour_choices()
    handler._update_parting_ready_state()
