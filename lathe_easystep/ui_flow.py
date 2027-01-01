from __future__ import annotations

import os
import time
from copy import deepcopy

from qtvcp.core import Action
from qtpy import QtCore, QtWidgets

from .gcode_program import GENERATION_NOTES_KEY, review_machine_limits, review_unverified_tool_geometry
from .machine_limits import REPORT_SINK_KEY as MACHINE_REPORT_SINK_KEY
from .contour_logic import normalize_thread_relief_mode
from .gcode_utils import is_internal_side, is_left_hand, localized_cause
from .tool_geometry_gate import ACK_KEY
from .model import Operation, OpType
from .ui_visibility import HIDDEN_OP_TYPES
from .comments import is_generated_comment, update_auto_comment
from .ui_geometry_ack import GcodeGenerationCancelled
from .ui_helpers import current_language, status_notice, translate as _tr
from .ui_messages import format_user_error, parse_error_location
from .ui_step_list_view import StepListView
from .ui_contour import contour_name_taken

_ERROR_HIGHLIGHT_STYLE = "border: 2px solid #d9534f; background-color: #fff3f3;"

_looks_like_generated_step_comment = is_generated_comment
_ERROR_HIGHLIGHT_DURATION_MS = 4000


def _flash_error_highlight(widget) -> None:
    try:
        original = widget.styleSheet()
    except Exception:
        return
    try:
        widget.setStyleSheet(_ERROR_HIGHLIGHT_STYLE)
        QtCore.QTimer.singleShot(_ERROR_HIGHLIGHT_DURATION_MS, lambda: widget.setStyleSheet(original))
    except Exception:
        pass


def jump_to_error_location(handler, exc: Exception) -> None:
    """Springt beim Fehlschlagen der G-Code-Erzeugung automatisch zum
    betroffenen Step und Reiter und hebt das fehlerhafte Feld kurz hervor,
    damit der Nutzer genau sieht, was zu aendern ist."""
    location = parse_error_location(exc)
    op_number = location.get("op_number")
    op_type = location.get("op_type")
    field_key = location.get("field_key")
    try:
        handler._log(f"[LatheEasyStep][debug] jump_to_error_location: {location}", level="debug")
    except Exception:
        pass
    if not op_number:
        return
    list_ops = getattr(handler, "list_ops", None)
    if list_ops is None:
        return
    row = op_number - 1
    try:
        count = list_ops.count()
    except Exception:
        return
    if row < 0 or row >= count:
        return
    try:
        list_ops.setCurrentRow(row)
        handler._handle_selection_change(row)
    except Exception:
        return
    if not field_key or not op_type:
        return
    widgets = getattr(handler, "param_widgets", None) or {}
    widget = widgets.get(op_type, {}).get(field_key)
    if widget is None:
        return
    try:
        widget.setFocus()
    except Exception:
        pass
    _flash_error_highlight(widget)


def _translate_value(handler, prefix: str, value) -> str:
    normalized = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    if not normalized:
        return ""
    text = _tr(handler, f"{prefix}.{normalized}")
    return value if text == f"{prefix}.{normalized}" else text


def tool_change_position_lines(header: dict[str, object]) -> list[str]:
    """Generiert G-Code zum Anfahren der Werkzeugwechselposition (XT/ZT)."""
    xt = float(header.get("xt", 0.0))
    zt = float(header.get("zt", 0.0))
    coord_mode = str(header.get("toolchange_coords", "") or "").strip().lower()
    if coord_mode not in ("work", "machine"):
        xt_abs = bool(header.get("xt_absolute", True))
        zt_abs = bool(header.get("zt_absolute", True))
        if xt_abs != zt_abs:
            coord_mode = "mixed"
        else:
            coord_mode = "work" if xt_abs and zt_abs else "machine"

    lines: list[str] = []

    if coord_mode == "work":
        lines.append(f"G0 X{xt:.3f} Z{zt:.3f}")
        return lines
    if coord_mode == "mixed":
        xt_abs = bool(header.get("xt_absolute", True))
        zt_abs = bool(header.get("zt_absolute", True))
        if not xt_abs:
            lines.append(f"G53 G0 X{xt:.3f}")
        if not zt_abs:
            lines.append(f"G53 G0 Z{zt:.3f}")
        work_parts = []
        if xt_abs:
            work_parts.append(f"X{xt:.3f}")
        if zt_abs:
            work_parts.append(f"Z{zt:.3f}")
        if work_parts:
            lines.append(f"G0 {' '.join(work_parts)}")
        return lines
    lines.append(f"G53 G0 X{xt:.3f} Z{zt:.3f}")
    return lines


def _prepare_gcode_generation(handler) -> None:
    if not handler._tool_table.tools:
        try:
            handler._auto_load_tool_table()
        except Exception:
            pass
    header = handler._collect_program_header()
    handler.model.program_settings = header
    handler.model.program_settings["tools"] = handler._tool_table.tools
    # Die aktuelle UI-Sprache soll fuer G-Code-Kommentare gelten, ohne einen
    # zweiten Sprachzustand einzufuehren - deshalb hier frisch ueber den
    # bestehenden current_language()/_current_language_code()-Mechanismus
    # gelesen statt persistiert (siehe build_program_data(), das
    # _collect_program_header() unabhaengig davon erneut aufruft -
    # gespeicherte .lse-Programme werden dadurch nicht sprachabhaengig).
    # current_language() faengt fehlendes Handler-Setup (z. B. synthetische
    # Test-Handler ohne Widget-Baum) bereits ab und faellt auf "de" zurueck.
    handler.model.program_settings["lang"] = current_language(handler)
    unique_tools = set()
    for op in handler.model.operations:
        if op.op_type == OpType.PROGRAM_HEADER:
            continue
        try:
            val = op.params.get("tool")
            tool_val = int(float(val)) if val is not None else 0
        except Exception:
            tool_val = 0
        if tool_val > 0:
            unique_tools.add(tool_val)
    # XT/ZT
    # wird nur noch dann zwingend verlangt, wenn tatsaechlich etwas davon
    # Gebrauch macht - der Modus "LinuxCNC/Maschine" verzichtet bewusst auf
    # die LES-eigene Wechselpunktfahrt, und die Endposition kann jetzt auch
    # unabhaengig von XT/ZT gewaehlt werden (freie Parkposition oder
    # Programmstart-Position), siehe get_end_park_lines() (gcode_safety.py).
    toolchange_position_mode = str(header.get("toolchange_position_mode", "les") or "les").strip().lower()
    park_mode = str(header.get("park_mode", "toolchange") or "toolchange").strip().lower()
    toolchange_needs_xt_zt = bool(unique_tools) and toolchange_position_mode != "linuxcnc"
    end_needs_xt_zt = park_mode not in ("end_position", "park", "custom", "program_start")
    if toolchange_needs_xt_zt or end_needs_xt_zt:
        xt = header.get("xt")
        zt = header.get("zt")
        if xt is None or zt is None:
            raise ValueError(
                "Bitte XT und ZT im Programm-Tab eintragen, da ein Werkzeugwechsel oder die "
                "Werkzeugwechselpunkt-Endposition ausgegeben wird."
            )
    # header_lines positioniert nur den (seltenen) Fall eines Programms ganz
    # ohne Werkzeug-Operation vorab am Wechselpunkt - im LinuxCNC-Modus faehrt
    # LES auch dafuer nicht selbst zu XT/ZT.
    if unique_tools and toolchange_position_mode != "linuxcnc":
        handler.model.program_settings["header_lines"] = tool_change_position_lines(header)
    # footer_lines wird bewusst NICHT mehr hier gesetzt (vormals immer die
    # Werkzeugwechselposition, unabhaengig von park_mode) - das hat die
    # bereits vorhandene Parkmodus-Logik in get_end_park_lines()
    # (gcode_safety.py) faktisch unerreichbar gemacht.
    # generate_program_gcode() ruft get_end_park_lines()
    # jetzt wieder tatsaechlich auf, sobald program_settings["footer_lines"]
    # leer ist.



def build_gcode_lines(handler, unverified_ack=None, machine_ack=None):
    """Regulaere Erzeugung. `unverified_ack` ist das Freigabe-Token eines Sammellaufs
    (`review_unverified_geometry`) - ohne Token bricht die Erzeugung bei unbekannter
    Werkzeuggeometrie wie bisher ab. Das Token wird nie am Modell gespeichert.

    Die Maschinengrenzen (`machine_limits`) gehen nur fuer diesen Lauf in die Einstellungen. Ist die Pruefung
    unvollstaendig (Entwurf), erzeugt der Lauf nur mit `machine_ack` (Signatur des zuvor bestaetigten Berichts); der Bericht
    des Laufs steht danach in `handler._last_machine_report`."""
    _prepare_gcode_generation(handler)
    settings = handler.model.program_settings
    if unverified_ack:
        settings[ACK_KEY] = unverified_ack
    notes = getattr(handler, "_generation_notes", None)
    if isinstance(notes, list):
        # Hinweise zu nicht durchgefuehrten Pruefungen gelten nur fuer genau diesen Lauf
        notes.clear()
        settings[GENERATION_NOTES_KEY] = notes
    machine_keys = _install_machine_limits(handler, settings, machine_ack)
    sink = settings.get(MACHINE_REPORT_SINK_KEY)
    try:
        return handler.model.generate_gcode()
    finally:
        settings.pop(ACK_KEY, None)
        settings.pop(GENERATION_NOTES_KEY, None)
        if isinstance(sink, list):
            handler._last_machine_report = sink[0] if sink else None
        for key in machine_keys:
            settings.pop(key, None)


def _install_machine_limits(handler, settings, machine_ack):
    """Maschinengrenzen, Offsets und Berichtsablage fuer genau einen Lauf in die Programmeinstellungen legen. Gibt die
    gesetzten Schluessel zurueck (der Aufrufer entfernt sie wieder). Ohne aktive Maschinenprofilverwaltung (kein Start des
    Profilsystems, z. B. in Werkzeug-/Generatortests) bleibt alles wie ohne Maschinenpruefung."""
    from .machine_limits import DRAFT_ACK_KEY, REPORT_SINK_KEY, SETTINGS_KEY
    from .machine_source import current_machine_limits, current_work_offsets
    limits = current_machine_limits(handler)
    if limits is None:
        handler._last_machine_report = None
        return ()
    settings[SETTINGS_KEY] = limits
    settings[REPORT_SINK_KEY] = []
    if machine_ack is not None:
        settings[DRAFT_ACK_KEY] = machine_ack
    keys = [SETTINGS_KEY, REPORT_SINK_KEY, DRAFT_ACK_KEY]
    for key, value in current_work_offsets(handler).items():
        settings[key] = value
        keys.append(key)
    return tuple(keys)


def review_machine_report(handler):
    """Sammellauf fuer den Pruefbericht (ohne Ausgabe); `None`, wenn kein Maschinenprofilsystem aktiv ist. Nachgewiesene
    Ueberschreitungen werfen wie bei der Erzeugung."""
    from .machine_limits import REPORT_SINK_KEY, SETTINGS_KEY
    _prepare_gcode_generation(handler)
    settings = handler.model.program_settings
    keys = _install_machine_limits(handler, settings, None)
    if not keys:
        return None
    try:
        return review_machine_limits(handler.model.operations, settings)
    finally:
        for key in keys:
            settings.pop(key, None)


def review_unverified_geometry(handler, changes=None):
    """Sammellauf ohne Ausgabe: alle Werkzeugwarnungen samt Freigabe-Token; andere Ablehnungen werfen wie gewohnt.
    `changes` {Listenindex: {Parameter: Wert}} (Korrekturwert im Dialog): derselbe Sammellauf auf einer KOPIE
    der Schritte mit diesen Werten - die vorhandene Geometrie-/Kollisionspruefung, keine eigene Logik; das Modell
    bleibt unveraendert."""
    _prepare_gcode_generation(handler)
    operations = handler.model.operations
    if changes:
        operations = deepcopy(operations)
        for index, values in changes.items():
            operations[int(index)].params.update(values)
    return review_unverified_tool_geometry(operations, handler.model.program_settings)


def handle_add_operation(handler) -> None:
    # Sicherheitsnetz: Widgets nachziehen, falls sie erst spaeter verfuegbar sind
    handler._ensure_core_widgets()
    handler._force_attach_core_widgets()
    if not handler._tool_table.tools:
        try:
            handler._auto_load_tool_table()
        except Exception:
            pass
    # Schutz gegen doppelte Ausloesung (UI kann Click-Events doppelt feuern)
    if handler._runtime.adding_operation:
        return
    now = time.monotonic()
    if now - handler._runtime.last_add_operation_ts < 0.8:
        return
    handler._runtime.last_add_operation_ts = now
    handler._runtime.adding_operation = True
    try:
        try:
            handler._log("[LatheEasyStep] add operation triggered", level="info")
        except Exception:
            pass
        op_type = handler._current_op_type()
        if op_type in HIDDEN_OP_TYPES:
            return                          # Nicht angebotene Bearbeitungsart (Keilnut)
        if op_type == OpType.PROGRAM_HEADER:
            params = handler._collect_program_header()
            # nur einen Programmkopf zulassen -> ersetzen oder neu hinzufuegen
            for i, existing in enumerate(handler.model.operations):
                if existing.op_type == OpType.PROGRAM_HEADER:
                    # Anders als beim Neu-Einfuegen unten (das update_geometry() VOR
                    # dem Insert aufruft) darf existing.params nicht ungeprueft
                    # uebernommen werden. Erst auf einem noch nicht uebernommenen
                    # Kandidaten validieren, damit ein ungueltiger Wert den
                    # bestehenden Kopf unveraendert laesst (wirft weiter,
                    # gleiches Verhalten wie der Insert-Zweig).
                    candidate = Operation(op_type, params)
                    handler.model.update_geometry(candidate)
                    existing.params = params
                    try:
                        handler._mark_dirty(program=True)
                    except Exception:
                        pass
                    if handler.list_ops:
                        item = handler.list_ops.item(i)
                        if item:
                            item.setText(handler._describe_operation(existing, i + 1))
                        handler.list_ops.setCurrentRow(i)
                    handler._active_form_operation_index = i
                    handler._refresh_preview()
                    return
            # noch kein Programmkopf: vorne einfuegen
            op = Operation(op_type, params)
            handler.model.update_geometry(op)
            handler.model.operations.insert(0, op)
            try:
                handler._reindex_dirty_operations_after_insert(0)
            except Exception:
                pass
            # Das
            # ist der einzige Weg, wie ein neues Programm ueberhaupt seinen
            # ersten Programmkopf bekommt - bisher wurde hier nie dirty
            # markiert.
            try:
                handler._mark_program_structure_dirty()
            except Exception:
                pass
            handler._refresh_operation_list(select_index=0)
            handler._active_form_operation_index = 0
            handler._refresh_preview()
        else:
            params = handler._collect_params(op_type)
            if op_type == OpType.ABSPANEN:
                contour_name = handler._current_parting_contour_name()
                contour_path = handler._resolve_contour_path(contour_name)
                if not contour_name or not contour_path:
                    handler._log("[LatheEasyStep] Abspanen benoetigt eine vorhandene Kontur-Auswahl", level="info")
                    handler._update_parting_ready_state()
                    return
                params["contour_name"] = contour_name
                params["source_path"] = contour_path
            if op_type == OpType.CONTOUR and contour_name_taken(handler, params.get("name")):
                # Eine zweite Kontur gleichen Namens wird abgelehnt:
                # Abspanen koennte sie nicht waehlen.
                parent = handler.root_widget or handler._find_root_widget()
                QtWidgets.QMessageBox.warning(
                    parent,
                    _tr(handler, "dialog.contour.name.title"),
                    _tr(handler, "message.contour.duplicate_name", name=str(params.get("name")).strip()),
                )
                return
            op = Operation(op_type, params)
            handler.model.update_geometry(op)
            # "Schritt hinzufuegen" uebernimmt den
            # Entwurf nur ins Programm - kein Dateidialog, keine .step.json
            # (die .lse enthaelt jeden Step vollstaendig; Vorlagen entstehen
            # nur ueber "Als Vorlage speichern").
            handler.model.add_operation(op)
            # Kommentar leer -> Erstbefuellung; sieht er bereits wie eine
            # maschinell nummerierte Beschreibung aus -> Nummer auffrischen
            # (gleiche Regel wie _insert_loaded_operation()). Ein
            # bewusst individueller Kommentar bleibt unangetastet.
            if _looks_like_generated_step_comment(op.params.get("comment")):
                update_auto_comment(op, handler._describe_operation(op, len(handler.model.operations)))
            try:
                # Geaendert ist das Programm (neuer Step).
                handler._mark_program_structure_dirty()
            except Exception:
                pass
            try:
                debug_ops = [f"{i}:{o.op_type}" for i, o in enumerate(handler.model.operations)]
                handler._log(f"[LatheEasyStep][debug] operations now: {debug_ops}", level="debug")
            except Exception:
                pass

            handler._refresh_operation_list(select_index=-1)
            from .ui_machine_check import check_step
            check_step(handler, len(handler.model.operations) - 1)
            # Nach "Hinzufuegen" gehoert das
            # Formular KEINEM Step - es bleibt Entwurf (mit den eben
            # verwendeten Werten als Vorlage) fuer den naechsten neuen Step.
            # Bearbeiten eines vorhandenen Steps nur nach Auswahl in der
            # Step-Liste; sonst aenderte die Live-Uebernahme den gerade
            # angelegten Step, sobald der Anwender Werte fuer den naechsten
            # eintraegt.
            handler._active_form_operation_index = -1
            handler._op_row_user_selected = False
            handler._refresh_preview()
            handler._update_parting_ready_state()
    finally:
        handler._runtime.adding_operation = False


def _swap_active_form_index(handler, a: int, b: int) -> None:
    """Formular-Zuordnung mit dem verschobenen Step mitziehen."""
    active = getattr(handler, "_active_form_operation_index", -1)
    if active == a:
        handler._active_form_operation_index = b
    elif active == b:
        handler._active_form_operation_index = a


def handle_delete_operation(handler) -> None:
    if handler._runtime.deleting:
        return
    handler._runtime.deleting = True
    try:
        if handler.list_ops is None:
            return
        idx = handler.list_ops.currentRow()
        handler._log(
            f"[LatheEasyStep] delete: currentRow={idx}, "
            f"ops_count={len(handler.model.operations)}",
            level="info",
        )
        if idx < 0 or idx >= len(handler.model.operations):
            return
        if idx == 0:
            parent = handler.root_widget or handler._find_root_widget()
            if parent is not None:
                try:
                    QtWidgets.QMessageBox.warning(
                        parent,
                        _tr(handler, "dialog.delete.title"),
                        _tr(handler, "message.delete.program_header_forbidden"),
                    )
                except Exception:
                    handler._log(
                        "[LatheEasyStep] blocked delete of program header without Qt parent",
                        level="warning",
                    )
            else:
                handler._log(
                    "[LatheEasyStep] blocked delete of program header without Qt parent",
                    level="warning",
                )
            return
        handler.model.remove_operation(idx)
        # Das Formular zeigt noch den geloeschten Step; es darf beim naechsten
        # Wechsel in keinen (nachgerueckten) Step zurueckgeschrieben werden.
        active = getattr(handler, "_active_form_operation_index", -1)
        if active == idx:
            handler._active_form_operation_index = -1
        elif active > idx:
            handler._active_form_operation_index = active - 1
        try:
            handler._reindex_dirty_operations_after_removal(idx)
        except Exception:
            pass
        try:
            handler._mark_program_structure_dirty()
        except Exception:
            pass
        # Kein Nachbar-Step wird implizit Bearbeitungsziel (Formular zeigt
        # noch den geloeschten Step).
        handler._active_form_operation_index = -1
        handler._op_row_user_selected = False
        handler._refresh_operation_list(select_index=-1)
        handler._renumber_operations()
        handler._refresh_preview()
    finally:
        handler._runtime.deleting = False


def refresh_operation_list(handler, select_index: int) -> None:
    """Synchronisiert die linke Operationsliste mit dem internen Modell."""
    if handler.list_ops is not None:
        try:
            if handler.list_ops.objectName() not in ("listOperations", "list_ops"):
                handler.list_ops = None
        except Exception:
            handler.list_ops = None

    if handler.list_ops is None:
        root = handler.root_widget or handler._find_root_widget()
        if root:
            for w in root.findChildren(QtWidgets.QListWidget):
                if w.objectName() in ("listOperations", "list_ops"):
                    handler.list_ops = w
                    break

    if handler.list_ops is None:
        handler._update_parting_contour_choices()
        return

    # Nur die Operations-Liste updaten (nicht andere QListWidgets).
    for lst in [handler.list_ops]:
        lst.blockSignals(True)
        handler._op_row_user_selected = False
        lst.clear()
        for i, op in enumerate(handler.model.operations):
            lst.addItem(handler._describe_operation(op, i + 1))
        try:
            from .ui_layout import sync_step_tooltips
            sync_step_tooltips(lst)
        except Exception:
            pass

        if 0 <= select_index < lst.count():
            lst.setCurrentRow(select_index)
        else:
            # Auswahl = Bearbeitungsziel; ohne gueltigen Index keine Auswahl
            # (frueher: letzte Zeile markiert, ohne das Formular zu binden).
            lst.setCurrentRow(-1)
            if hasattr(lst, "clearSelection"):
                lst.clearSelection()
        lst.blockSignals(False)
        try:
            if getattr(handler, "_verbose_widget_logs", False):
                items = [lst.item(i).text() for i in range(lst.count())]
                handler._log(
                    f"[LatheEasyStep][debug] list '{lst.objectName()}' "
                    f"count={lst.count()} items={items} vis={lst.isVisible()} "
                    f"size={lst.size()}", level="debug")
            # Sichtbarkeit erzwingen - eigener Style gegen dunkle QSS
            lst.setStyleSheet(
                "QListWidget { background: #f5f5f5; color: #000000; }"
                "QListWidget::item:selected { background: #4fa3f7; color: #ffffff; }"
            )
            lst.show()
            lst.raise_()
            lst.setMinimumWidth(220)
        except Exception:
            pass
        try:
            lst.repaint()
            lst.update()
            # Zum selektierten Step scrollen, nicht immer ans Ende.
            sel_item = lst.item(lst.currentRow())
            if sel_item:
                lst.scrollToItem(sel_item)
            elif lst.count() > 0:
                lst.scrollToBottom()
        except Exception:
            pass

    handler._update_parting_contour_choices()
    handler._update_save_step_button_state()
    handler._update_operation_action_button_states()


def handle_param_change(handler, *_args) -> None:
    """Live-Uebernahme einer Formularaenderung.

    Ziel ist ausschliesslich der gebundene Step (`_active_form_operation_
    index`, gesetzt nur durch Auswahl in der Step-Liste) und nur, wenn der
    aktuelle Reiter zu dessen Typ gehoert. Ohne Bindung ist das Formular ein
    Entwurf fuer "Hinzufuegen". Programmgesteuertes Befuellen (`ui_loading`)
    ist keine Aenderung. Frueher kehrte die Funktion wegen des fehlenden
    `HandlerClass.sender()` immer sofort zurueck. Dirty wird in
    `sync_form_to_operation()` nur bei inhaltlicher Aenderung markiert."""
    if handler._runtime.ui_loading:
        return
    idx = getattr(handler, "_active_form_operation_index", -1)
    if idx < 0 or idx >= len(handler.model.operations):
        return
    op = handler.model.operations[idx]
    if op.op_type == OpType.PROGRAM_HEADER or op.op_type != handler._current_op_type():
        return
    try:
        handler._update_selected_operation(force=True)
    except Exception as exc:
        # _sync_form_to_
        # operation() rollt op.params bei einer ungueltigen Eingabe bereits
        # zurueck; das Formular wird mit dem Modellzustand neu
        # synchronisiert, nichts wird dirty.
        try:
            handler._log(f"[LatheEasyStep][debug] param change rejected: op_type={op.op_type} row={idx}: {exc!r}", level="warning")
        except Exception:
            pass
        try:
            handler._load_params_to_form(op)
        except Exception:
            pass
        return
    try:
        handler._update_spindle_mode_visibility()
    except Exception:
        pass


def handle_move_up(handler):
    if handler._runtime.moving_up:
        return
    handler._runtime.moving_up = True
    try:
        step_list = StepListView(handler)
        if not step_list.is_bound():
            return
        idx = step_list.selected_row()
        if idx <= 0:
            return
        operations = getattr(handler.model, "operations", None)
        if operations is not None:
            if idx >= len(operations) or (
                getattr(operations[idx], "op_type", None) == OpType.PROGRAM_HEADER
                or getattr(operations[idx - 1], "op_type", None) == OpType.PROGRAM_HEADER
            ):
                return
        handler.model.move_up(idx)
        _swap_active_form_index(handler, idx - 1, idx)
        try:
            handler._swap_dirty_operation_indices(idx - 1, idx)
        except Exception:
            pass
        try:
            handler._mark_program_structure_dirty()
        except Exception:
            pass
        handler._refresh_operation_list(select_index=idx - 1)
        handler._renumber_operations()
        handler._refresh_preview()
    finally:
        handler._runtime.moving_up = False


def handle_move_down(handler):
    if handler._runtime.moving_down:
        return
    handler._runtime.moving_down = True
    try:
        step_list = StepListView(handler)
        if not step_list.is_bound():
            return
        idx = step_list.selected_row()
        if idx < 0 or idx >= step_list.count() - 1:
            return
        operations = getattr(handler.model, "operations", None)
        if operations is not None:
            if idx >= len(operations) or getattr(operations[idx], "op_type", None) == OpType.PROGRAM_HEADER:
                return
        handler.model.move_down(idx)
        _swap_active_form_index(handler, idx, idx + 1)
        try:
            handler._swap_dirty_operation_indices(idx, idx + 1)
        except Exception:
            pass
        try:
            handler._mark_program_structure_dirty()
        except Exception:
            pass
        handler._refresh_operation_list(select_index=idx + 1)
        handler._renumber_operations()
        handler._refresh_preview()
    finally:
        handler._runtime.moving_down = False


def handle_new_program(handler):
    if handler._runtime.creating_new_program:
        return
    handler._runtime.creating_new_program = True
    try:
        handler.model.operations.clear()
        handler._current_program_path = None
        handler._current_gcode_path = None
        handler._op_row_user_selected = False
        handler._active_form_operation_index = -1
        try:
            from .ui_machine_profile import assign_active_machine_to_project
            assign_active_machine_to_project(handler)      # neues Projekt: aktive Maschine (nur wenn ein Profil aktiv ist)
        except Exception:
            pass
        try:
            handler._clear_dirty_state()
        except Exception:
            pass
        try:
            # Werkzeugtabelle bleibt ueber "Neues Programm" hinweg geladen;
            # Combos ggf. erst jetzt verfuegbarer Reiter-Widgets werden mit
            # der bereits geladenen Tabelle aufgefrischt.
            if handler._tool_table.tools:
                handler._populate_tool_combos(handler._tool_table.tools)
        except Exception:
            pass
        handler._refresh_operation_list(select_index=-1)
        handler._refresh_preview()
        # Die Meldung des vorherigen Projekts ("Programm geladen: ...") darf nicht stehen bleiben
        handler._set_status_notice(status_notice(handler, "status.program.new"))
    finally:
        handler._runtime.creating_new_program = False


def handle_generate_gcode(handler):
    if handler._runtime.generating_gcode:
        return
    handler._runtime.generating_gcode = True
    try:
        header = handler._collect_program_header()
        settings = QtCore.QSettings()
        default_filepath = handler._build_program_filepath(header.get("program_name", ""))
        dialog_dir = handler._dialog_start_dir(
            settings,
            "LatheEasyStep/GcodeLastDir",
            "LatheEasyStep/LastDialogDir",
        )
        default_filename = os.path.basename(default_filepath)
        default_filepath = os.path.join(dialog_dir, default_filename)
        os.makedirs(os.path.dirname(default_filepath), exist_ok=True)
        filepath, _ = QtWidgets.QFileDialog.getSaveFileName(
            handler.root_widget,
            _tr(handler, "dialog.gcode.save.title"),
            default_filepath,
            _tr(handler, "dialog.gcode.filter"),
        )
        if not filepath:
            return
        handler._log(f"[LatheEasyStep][debug] generate gcode: {len(handler.model.operations)} operations -> {filepath}", level="debug")
        t0 = time.monotonic()
        handler._update_selected_operation(force=True)
        accepted = []          # Zustand vor jeder Uebernahme eines Vorschlags in diesem Lauf
        handler._generation_notes = []
        try:
            while True:
                try:
                    handler._write_gcode_file(filepath)
                    break
                except ValueError as exc:
                    # Freistich passt nicht (harte Sperre): geprueften Vorschlag anbieten; bei Zustimmung neu
                    # erzeugen und damit erneut pruefen. G76-Vorschlaege (Anlaufweg, Gewindelaenge) sind
                    # Werkzeugwarnungen und werden im Bestaetigungsdialog als editierbarer Wert angeboten.
                    if accepted or not _accept_relief_proposal(handler, exc, accepted):
                        raise
        except BaseException:
            # Jede gescheiterte oder abgebrochene Erzeugung nach einer Uebernahme (Ablehnung, Schreibfehler,
            # Abbruch der Werkzeugfreigabe, ...): Step und Aenderungszustand wie vor der Uebernahme
            _restore_thread_lengths(handler, accepted)
            raise
        notes = list(getattr(handler, "_generation_notes", None) or [])
        handler._log(f"[LatheEasyStep][debug] generate gcode finished in {time.monotonic() - t0:.3f}s", level="debug")
        handler._current_gcode_path = handler._normalized_file_path(filepath)
        handler._remember_dialog_path(
            settings,
            filepath,
            "LatheEasyStep/GcodeLastDir",
            "LatheEasyStep/LastDialogDir",
        )
        report = getattr(handler, "_last_machine_report", None)
        handoff_blocked = report is not None and not report.handoff_allowed      # Entwurf geht nie direkt an LinuxCNC
        open_fn = None if handoff_blocked else getattr(Action, "CALLBACK_OPEN_PROGRAM", None)
        if handoff_blocked:
            handler._log(f"[LatheEasyStep] Entwurf gespeichert (Maschinenpruefung {report.status}): {filepath}, keine direkte Uebergabe", level="info")
        elif callable(open_fn):
            open_fn(filepath)
        else:
            handler._log(f"[LatheEasyStep] Hinweis: Programm geschrieben nach {filepath}, automatisches Öffnen nicht verfügbar", level="info")
        # Erfolg in der Statuszeile statt modalem Dialog. Nicht durchgefuehrte Pruefungen sind kein
        # Erfolg: deutlich als Warnung anzeigen.
        if handoff_blocked:
            handler._set_status_notice(status_notice(handler, "status.gcode.saved_draft", name=os.path.basename(filepath)))
        elif notes:
            unchecked = [n for n in notes if not n.get("hint")]
            status_key, count = ("status.gcode.saved_with_unchecked", len(unchecked)) if unchecked else \
                ("status.gcode.saved_with_hints", len(notes))
            handler._set_status_notice(status_notice(handler, status_key, name=os.path.basename(filepath), count=count))
            QtWidgets.QMessageBox.warning(handler.root_widget or None, _tr(handler, "dialog.app.title"),
                                          _generation_notes_text(handler, notes))
        else:
            handler._set_status_notice(status_notice(handler, "status.gcode.saved", name=os.path.basename(filepath)))
    except GcodeGenerationCancelled as cancelled:
        handler._set_status_notice(status_notice(handler, "status.gcode.cancelled_machine_draft" if cancelled.machine
                                       else "status.gcode.cancelled_unverified_geometry"))
    except Exception as exc:
        try:
            jump_to_error_location(handler, exc)
        except Exception:
            pass
        QtWidgets.QMessageBox.critical(
            handler.root_widget or None,
            _tr(handler, "dialog.app.title"),
            format_user_error(handler, exc, fallback_title=_tr(handler, "message.gcode.generate_failed")),
        )
    finally:
        handler._generation_notes = None
        handler._runtime.generating_gcode = False


def _generation_notes_text(handler, notes) -> str:
    unchecked = [n for n in notes if not n.get("hint")]
    hints = [n for n in notes if n.get("hint")]
    lines: list = []
    if unchecked:
        lines.append(_tr(handler, "dialog.generation_notes.intro"))
        for note in unchecked:
            lines.append("- " + _tr(handler, str(note.get("key")), step=note.get("step"), tool=f"{int(note.get('tool') or 0):02d}"))
    if hints:
        if lines:
            lines.append("")
        lines.append(_tr(handler, "dialog.generation_notes.intro_hints"))
        for note in hints:
            params = dict(note.get("params") or {})
            params.update(step=note.get("step"), tool=f"{int(note.get('tool') or 0):02d}")
            lines.append("- " + _tr(handler, str(note.get("key")), **params))
    return "\n".join(lines)


def _accept_relief_proposal(handler, exc: Exception, accepted: list) -> bool:
    """Freistich passt nicht (Bauraumpruefung): der Generator hat einen vom Pruefmodul nachgewiesenen und am ganzen
    Programm nachgepruefte Aenderung vorgeschlagen (`error.proposal`). Nur nach ausdruecklicher Zustimmung werden genau
    diese Parameter in den Step uebernommen - Ruecknahme bei jedem Fehler wie beim Gewindeende. Eine Entscheidung
    ueber Normmass/tatsaechliches Mass (`needs_decision`) wird eigens gekennzeichnet."""
    cause = localized_cause(exc)
    proposal = getattr(cause, "proposal", None) if cause is not None else None
    if not isinstance(proposal, dict) or not proposal.get("changes"):
        return False
    if proposal.get("machine"):
        return _accept_machine_proposal(handler, exc, proposal, accepted)
    try:
        index = int(proposal["step"]) - 1
    except (KeyError, TypeError, ValueError):
        return False
    if not (0 <= index < len(handler.model.operations)) or handler.model.operations[index].op_type not in (
            OpType.THREAD, OpType.RELIEF):
        return False
    text = (format_user_error(handler, exc, fallback_title=_tr(handler, "message.gcode.generate_failed")) + "\n\n"
            + _tr(handler, "dialog.relief.accept_question", step=index + 1))
    if proposal.get("needs_decision"):
        text += "\n\n" + _tr(handler, "dialog.relief.accept_decision")
    answer = QtWidgets.QMessageBox.question(
        handler.root_widget or None, _tr(handler, "dialog.app.title"), text,
        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
    if answer != QtWidgets.QMessageBox.Yes:
        return False
    op = handler.model.operations[index]
    accepted.append((index, deepcopy(op.params), deepcopy(handler._dirty), getattr(handler, "_status_notice", "")))
    for key, value in proposal["changes"].items():
        _set_thread_param(handler, index, key, value)
    return True


def _plain_number(value: float) -> str:
    """Anzeige ohne Verlust von Stellen (`%g` kuerzt auf sechs): genau der Wert, der gespeichert wird."""
    return f"{float(value):.6f}".rstrip("0").rstrip(".")


def _fit_machine_value(handler, index: int, key: str, value, detail):
    """Vorschlagswert auf die Darstellbarkeit im Formularfeld und im NC-Programm bringen: die exakte Grenze wird in Richtung des
    zulaessigen Werts gerundet (Obergrenze abwaerts, Untergrenze aufwaerts) und nie ueberschritten. None: kein zulaessiger Wert darstellbar
    - dann wird kein scheinbar gueltiger Vorschlag angeboten."""
    from .machine_limits import FEED_NC_DECIMALS, fit_to_grid
    from .ui_geometry_ack import _field_decimals
    bound = (detail or {}).get("bound")
    if bound is None:
        return value
    decimals = _field_decimals(handler, index, key)
    decimals = min(decimals, FEED_NC_DECIMALS if key == "feed" else 0)        # NC: F mit 3 Stellen, S/D ganzzahlig
    maximum = None
    try:
        op_type = handler.model.operations[index].op_type
        maximum = float(handler.param_widgets[op_type][key].maximum())
    except Exception:
        pass
    return fit_to_grid(float(bound), decimals, (detail or {}).get("direction") or "down", maximum)


def _accept_machine_proposal(handler, exc: Exception, proposal: dict, accepted: list) -> bool:
    """Die Maschinengrenzen verlangen Aenderungen (Drehzahl, G96-Maximaldrehzahl, Vorschub ...). Gebuendelter Vorschlag fuer alle
    betroffenen Schritte; nur nach ausdruecklicher Zustimmung uebernommen, bei jedem spaeteren Fehler wie die uebrigen Vorschlaege
    zurueckgenommen. Nichts wird still geaendert; Werkzeugdaten bleiben unberuehrt."""
    by_step = proposal.get("changes_by_step") or {}
    operations = handler.model.operations
    info = {(int(d["step"]), d["key"]): d for d in proposal.get("details") or []}
    valid = {}
    for step, values in by_step.items():
        index = int(step) - 1
        if 0 <= index < len(operations) and values:
            fitted = {key: _fit_machine_value(handler, index, key, value, info.get((index + 1, key))) for key, value in values.items()}
            fitted = {key: value for key, value in fitted.items() if value is not None}
            if fitted:
                valid[index] = fitted
    if not valid:
        return False
    lines = []
    for index, values in sorted(valid.items()):
        for key, value in values.items():
            detail = info.get((index + 1, key))
            old = operations[index].params.get(key)
            label = _tr(handler, f"dialog.machine_limits.field.{key}")
            if label.startswith("dialog.machine_limits.field."):
                label = key
            unit = _tr(handler, f"dialog.machine_limits.unit.{key}")
            unit = "" if unit.startswith("dialog.machine_limits.unit.") else unit
            try:
                old_text = _plain_number(float(old))
            except (TypeError, ValueError):
                old_text = "-"
            if detail:
                lines.append(_tr(handler, "dialog.machine_limits.change_detail", step=index + 1, field=label, old=old_text, new=_plain_number(value),
                                 unit=unit, limit=f"{float(detail['limit']):g}" if isinstance(detail.get("limit"), (int, float)) else "-",
                                 limit_unit=_tr(handler, "machine.unit.rpm") if detail.get("unit") == "1/min" else (detail.get("unit") or ""),
                                 basis=_tr(handler, f"machine.basis.{detail.get('basis') or 'none'}")))
            else:
                lines.append(_tr(handler, "dialog.machine_limits.change_line", step=index + 1, field=label, value=_plain_number(value)))
    text = (format_user_error(handler, exc, fallback_title=_tr(handler, "message.gcode.generate_failed")) + "\n\n"
            + _tr(handler, "dialog.machine_limits.accept_question", count=len(valid), changes="\n".join(lines)))
    answer = QtWidgets.QMessageBox.question(
        handler.root_widget or None, _tr(handler, "dialog.app.title"), text,
        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
    if answer != QtWidgets.QMessageBox.Yes:
        return False
    for index, values in sorted(valid.items()):
        op = operations[index]
        accepted.append((index, deepcopy(op.params), deepcopy(handler._dirty), getattr(handler, "_status_notice", "")))
        for key, value in values.items():
            _set_thread_param(handler, index, key, value)
    return True


def _set_thread_param(handler, index: int, key: str, value) -> None:
    op = handler.model.operations[index]
    op.params[key] = value
    if getattr(handler, "_active_form_operation_index", -1) == index:
        handler._load_params_to_form(op)
    handler._mark_dirty(operation_index=index)
    handler._refresh_operation_list(handler._selected_operation_index())


def _restore_thread_lengths(handler, accepted) -> None:
    """Uebernahme oder anschliessende Erzeugung gescheitert bzw. abgebrochen: Step-Parameter (auch eine vorher
    fehlende Laenge), Aenderungszustand und Statusmeldung wieder wie vor der Uebernahme - zuerst die Daten, dann die
    Anzeige. Jeder Anzeige-Schritt fuer sich: scheitert einer, laufen die uebrigen trotzdem, die Daten sind bereits
    zurueckgesetzt (keine teilweise uebernommene Aenderung)."""
    for index, params, dirty, notice in reversed(accepted):
        op = handler.model.operations[index]
        op.params.clear()
        op.params.update(params)
        handler._dirty = dirty
        handler._status_notice = notice
    for index, _params, _dirty, _notice in reversed(accepted):
        steps = [lambda: handler._refresh_operation_list(handler._selected_operation_index()),
                 handler._update_dirty_status]
        if getattr(handler, "_active_form_operation_index", -1) == index:
            steps.insert(0, lambda i=index: handler._load_params_to_form(handler.model.operations[i]))
        for step in steps:
            try:
                step()
            except Exception as exc:          # Anzeige nachrangig: Daten sind zurueckgesetzt
                try:
                    handler._log(f"[LatheEasyStep] Anzeige nach Ruecknahme nicht aktualisiert: {exc}", level="warning")
                except Exception:
                    pass


def retranslate_step_list(handler) -> None:
    """Step-Liste und automatisch erzeugte Step-Kommentare in der neuen Sprache. Anwenderkommentare und alle
    Parameter bleiben unveraendert (`update_auto_comment` fasst nur erzeugte Kommentare an); die Auswahl bleibt erhalten."""
    operations = list(getattr(getattr(handler, "model", None), "operations", None) or [])
    list_ops = getattr(handler, "list_ops", None)
    if not operations or list_ops is None:
        return
    for index, op in enumerate(operations):
        update_auto_comment(op, handler._describe_operation(op, index + 1))
    handler._refresh_operation_list(select_index=list_ops.currentRow())


def describe_operation(handler, op, number=None):
    def wrap(s):
        return f"{int(number)}. {s}" if number is not None else s
    try:
        t = op.op_type
        p = op.params or {}
    except Exception:
        return str(op)

    def fnum(v, nd=1):
        try:
            return f"{float(v):.{nd}f}"
        except Exception:
            return str(v)

    if t == OpType.PROGRAM_HEADER:
        wcs = str(p.get("wcs", "G54")).upper()
        return wrap(_tr(handler, "operation.program_header", wcs=wcs))
    if t == OpType.FACE:
        mode = p.get("mode", "schruppen")
        if isinstance(mode, (int, float)):
            mode = {0: "rough", 1: "finish", 2: "rough_finish"}.get(int(mode), "rough")
        mode = "rough" if mode is None else str(mode)
        mode = {
            "schruppen": "rough",
            "schlichten": "finish",
            "schruppen + schlichten": "rough_finish",
        }.get(mode.strip().lower(), mode)
        # Planen-Parameter heissen start_z/end_z (ui_params.py); z_start/z_end
        # gab es nie - die Step-Liste zeigte deshalb immer "Z 0.0->0.0".
        z_start = p.get("start_z", p.get("z_start", 0.0))
        z_end = p.get("end_z", p.get("z_end", 0.0))
        coolant = _tr(handler, "operation.face.coolant_suffix") if p.get("coolant") else ""
        tool = p.get("tool", "T01")
        mode_label = _tr(handler, f"operation.face.mode.{str(mode).replace(' ', '_').replace('+', '_')}")
        return wrap(_tr(handler, "operation.face", mode=mode_label, z_start=fnum(z_start), z_end=fnum(z_end), coolant=coolant, tool=tool))
    if t == OpType.CONTOUR:
        name = str(p.get("name") or "unbenannt").strip()
        return wrap(_tr(handler, "operation.contour", name=name))
    if t == OpType.DRILL:
        return wrap(
            _tr(
                handler,
                "operation.drill",
                mode=_translate_value(handler, "operation.drill.mode", p.get("mode", "normal")),
                z_start=fnum(p.get("z0", 0.0)),
                depth=fnum(p.get("depth", 0.0)),
                tool=p.get("tool", "T01"),
            )
        )
    if t == OpType.GROOVE:
        process_key = "operation.groove.parting" if str(p.get("process_type", "groove")).strip().lower() == "parting" else "operation.groove.groove"
        return wrap(_tr(handler, process_key, z=fnum(p.get("z", 0.0)), width=fnum(p.get("width", 0.0)), tool=p.get("tool", "T01")))
    if t == OpType.THREAD:
        relief = ""
        if normalize_thread_relief_mode(p.get("relief_mode", "off")) != "off":
            relief = _tr(handler, "operation.thread.relief_suffix")
        thread_internal = is_internal_side(p.get("orientation", 0))
        thread_left_hand = is_left_hand(p.get("hand", 0))
        thread_type = _tr(handler, "operation.thread.type.internal") if thread_internal else _tr(handler, "operation.thread.type.external")
        hand = _tr(handler, "operation.thread.hand.left") if thread_left_hand else _tr(handler, "operation.thread.hand.right")
        start_z = float(p.get("thread_start_z", 0.0) or 0.0)
        length = abs(float(p.get("length", 0.0) or 0.0))
        end_z = start_z + ((1.0 if thread_left_hand else -1.0) * length)
        return wrap(
            _tr(
                handler,
                "operation.thread",
                thread_type=thread_type,
                hand=hand,
                pitch=fnum(p.get("pitch", 0.0), 2),
                z_start=fnum(start_z),
                z_end=fnum(end_z),
                relief=relief,
                tool=p.get("tool", "T01"),
            )
        )
    if t == OpType.ABSPANEN:
        relief = str(p.get("undercut_mode", "finish_only"))
        return wrap(
            _tr(
                handler,
                "operation.parting",
                contour=p.get("contour_name", "unknown"),
                strategy=_translate_value(handler, "operation.parting.strategy", p.get("slice_strategy", "parallel_z")),
                relief=_translate_value(handler, "operation.parting.relief", relief),
                tool=p.get("tool", "T01"),
            )
        )
    if t == OpType.KEYWAY:
        slot_count = int(float(p.get("slot_count", 1) or 1))
        return wrap(_tr(handler, "operation.keyway", slots=slot_count, start_z=fnum(p.get("start_z", 0.0)), tool=p.get("tool", "T01")))
    if t == OpType.RELIEF:
        mode = normalize_thread_relief_mode(p.get("relief_mode", "normal"))
        return wrap(_tr(handler, "operation.relief",
                        type=_tr(handler, "operation.thread.type.internal" if is_internal_side(p.get("orientation", 0))
                                 else "operation.thread.type.external"),
                        form=_tr(handler, "operation.relief.short" if mode == "short" else "operation.relief.normal"),
                        diameter=fnum(p.get("major_diameter", 0.0), 3), pitch=fnum(p.get("pitch", 0.0), 3),
                        z=fnum(p.get("face_z", 0.0))))
    return wrap(f"{t}: {p}")


def renumber_operations(handler):
    """Refresh list numbers and generated descriptions, preserving user comments."""
    step_list = StepListView(handler)
    if not step_list.is_bound():
        return
    for i in range(step_list.count()):
        op = handler.model.operations[i]
        description = handler._describe_operation(op, i + 1)
        step_list.set_item_text(i, description)
        if op.op_type != OpType.PROGRAM_HEADER:
            update_auto_comment(op, description)
