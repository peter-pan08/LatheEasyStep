from __future__ import annotations

from copy import deepcopy
import builtins
import json
import os
import tempfile
from typing import List

from qtpy import QtCore, QtWidgets

from .model import OpType
from .tool_geometry_gate import unverified_cause
from .ui_geometry_ack import GcodeGenerationCancelled
from .ui_helpers import translate as _tr
from .persistence import build_program_data as build_program_data_payload
from .storage import CURRENT_FORMAT_VERSION, STEP_FILE_PATH_KEY, parse_program_payload, parse_step_payload, atomic_write_json
from .ui_messages import format_user_error
from .ui_step_list_view import StepListView
from .ui_contour import contour_name_taken


def build_program_data(handler):
    handler._update_selected_operation(force=True)
    # Abgeleitete Geometrie (u. a. ABSPANEN.source_path) wird bisher nur beim
    # Laden ueber _rebuild_all_operation_geometry() aufgefrischt. Wurde eine
    # Kontur bearbeitet, ohne dass jeder darauf verweisende Abspanen-Step
    # zwischenzeitlich erneut ausgewaehlt wurde, landete beim Speichern
    # weiterhin die veraltete Kontur im gespeicherten Programm (Vorschau in der
    # "alle Steps"-Uebersicht zeigt dann eine andere Kontur als die aktuell
    # gespeicherten Segmente). Vor jedem Speichern ebenfalls auffrischen.
    handler._rebuild_all_operation_geometry()
    header = handler._collect_program_header()
    tools = getattr(getattr(handler, "_tool_table", None), "tools", None)
    return build_program_data_payload(
        handler.model.operations,
        header,
        handler._program_file_meta(),
        tools,
        machine_ref=getattr(handler, "_machine_ref", None),
    )


def write_program_file(handler, file_path: str) -> None:
    """Die .lse enthaelt das vollstaendige Programm mit allen Steps; eigene
    .step.json-Dateien sind dafuer nicht noetig (Vorlagen-Block 2026-09-29,
    vorher erzwang LES-047 hier fuer jeden Step einen Dateidialog)."""
    program_path = handler._normalized_file_path(file_path) or file_path
    previous_program_path = handler._current_program_path
    handler._current_program_path = program_path
    try:
        program_data = handler._build_program_data()
        atomic_write_json(program_path, program_data, default=str)
    except Exception:
        handler._current_program_path = previous_program_path
        raise


def write_step_file(handler, op, file_path):
    """Step als wiederverwendbare Vorlage schreiben. Der Programmschritt
    wird NICHT mit der Datei verknuepft - spaetere Aenderungen am Step
    veraendern die Vorlage nie (Vorlagen-Block 2026-09-29)."""
    normalized = handler._normalized_file_path(file_path) or file_path
    snapshot = deepcopy(op)
    snapshot.params.pop(STEP_FILE_PATH_KEY, None)
    step_data = handler._operation_to_step_data(snapshot)
    step_data["version"] = CURRENT_FORMAT_VERSION
    atomic_write_json(normalized, step_data)
    return normalized


def drop_step_file_link(op) -> None:
    """Altbestand (LES-047): `__step_file_path` koppelte einen Step an eine
    .step.json, in die "Aenderungen speichern" zurueckschrieb. Vorlage und
    Programmschritt sind entkoppelt - die Verknuepfung wird beim Laden
    verworfen."""
    params = getattr(op, "params", None)
    if isinstance(params, dict):
        params.pop(STEP_FILE_PATH_KEY, None)


def _gcode_lines_with_confirmation(handler, undo: list) -> List[str]:
    """Regulaere Erzeugung; scheitert sie an einer Werkzeugwarnung (unvollstaendige Werkzeugdaten oder erkannter
    Widerspruch Werkzeug/Bearbeitung, `tool_geometry_gate`), zeigt ein Sammellauf alle Befunde in EINEM Dialog und der
    Anwender muss die Erzeugung ausdruecklich freigeben. Jede andere Ablehnung (technisch ungueltig, Eingabe-/
    Geometriefehler, Futter-Sperrzone) wird unveraendert geworfen - auch im Sammellauf. Abbruch:
    `GcodeGenerationCancelled`, bevor irgendeine Datei angefasst wird.

    19J-2: hat der Anwender im Dialog einen Korrekturwert geprueft (`Confirmation.changes`), erzeugt LES genau mit
    diesen Werten und dem Token dieser Pruefung; die Werte gehen erst jetzt in die Schritte. `undo` erhaelt den
    Zustand davor - der Aufrufer stellt ihn bei jedem Fehler bis zum geschriebenen Programm wieder her."""
    machine_ack = None
    token = None
    for _attempt in range(3):
        try:
            return _build_lines(handler, token, machine_ack)
        except Exception as exc:
            draft = _machine_draft_cause(exc)
            if draft is not None and machine_ack is None:
                # 20E: Maschinenpruefung unvollstaendig -> nur nach ausdruecklicher Bestaetigung als Entwurf erzeugen
                if not handler._confirm_machine_draft(draft.report):
                    raise GcodeGenerationCancelled(machine=True) from None
                machine_ack = draft.report.signature()
                continue
            if token is not None or unverified_cause(exc) is None:
                raise
            first = exc
        review = handler._review_unverified_geometry()      # andere Ablehnungen werfen hier
        if not review.findings:
            raise first
        result = handler._confirm_unverified_geometry(review)
        if not result:
            raise GcodeGenerationCancelled()
        changes = getattr(result, "changes", None) or {}
        token = getattr(result, "token", None) or review.token
        for index, values in changes.items():
            index = int(index)
            op = handler.model.operations[index]
            # Zustand VOR der ersten Aenderung festhalten (18H): scheitert schon die Uebernahme (z. B. die Anzeige),
            # nimmt der Aufrufer alles zurueck und es wird nichts mit halb uebernommenen Werten erzeugt
            undo.append((index, deepcopy(op.params), deepcopy(getattr(handler, "_dirty", None)),
                         getattr(handler, "_status_notice", "")))
            op.params.update(values)
            handler._mark_dirty(operation_index=index)
            if getattr(handler, "_active_form_operation_index", -1) == index:
                handler._load_params_to_form(op)
            handler._refresh_operation_list(handler._selected_operation_index())
    return _build_lines(handler, token, machine_ack)


def _build_lines(handler, token, machine_ack):
    """Aufruf wie vor 20E (ohne Argumente), solange weder Werkzeug- noch Maschinenfreigabe vorliegt."""
    kwargs = {}
    if token is not None:
        kwargs["unverified_ack"] = token
    if machine_ack is not None:
        kwargs["machine_ack"] = machine_ack
    return handler._build_gcode_lines(**kwargs)


def _machine_draft_cause(exc):
    from .machine_limits import MachineDraftRequired
    seen = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, MachineDraftRequired):
            return exc
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return None


def write_gcode_file(handler, file_path: str) -> None:
    gcode_path = handler._normalized_file_path(file_path) or file_path
    undo: list = []
    try:
        lines = _gcode_lines_with_confirmation(handler, undo)
        if not isinstance(lines, list) or len(lines) < 4:
            raise ValueError("G-Code-Erzeugung lieferte kein vollstaendiges Programm; Datei wurde nicht geschrieben.")
        directory = os.path.dirname(os.path.abspath(gcode_path)) or "."
        fd, temporary_path = tempfile.mkstemp(prefix=".lathe-easystep-", suffix=".ngc", dir=directory, text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write("\n".join(lines))
            os.replace(temporary_path, gcode_path)
        except Exception:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass
            raise
    except BaseException:
        if undo:                                   # uebernommene Korrekturwerte zuruecknehmen (19J-2)
            from .ui_flow import _restore_thread_lengths
            _restore_thread_lengths(handler, undo)
        raise
    handler._current_gcode_path = gcode_path


def update_save_step_button_state(handler) -> None:
    """LES-024 Entscheidung (2026-09-14): 'Step speichern' per Buttonzustand
    sperren statt die Ungueltigkeit erst beim Klick zu melden. Der Button
    ist nur aktiv, wenn eine Operation in der Step-Liste ausgewaehlt ist -
    exakt dieselbe Bedingung, die `handle_save_step()` unten weiterhin als
    letzte Sicherung prueft (z. B. falls der Aufrufer den Button woanders
    her direkt ausloest, ohne dass dieser Zustand aktuell ist)."""
    button = getattr(handler, "btn_save_step", None)
    if button is None:
        return
    try:
        button.setEnabled(handler._selected_operation_index() >= 0)
    except Exception:
        pass


def handle_save_step(handler, *, step_file_filter: str) -> None:
    if handler._runtime.saving_step:
        return
    handler._runtime.saving_step = True
    try:
        idx = handler._selected_operation_index()
        if idx < 0:
            parent = handler.root_widget or handler._find_root_widget()
            QtWidgets.QMessageBox.warning(parent, _tr(handler, "dialog.step.save.title"), _tr(handler, "message.step.select_operation_first"))
            return
        parent = handler.root_widget or handler._find_root_widget()
        settings = QtCore.QSettings()
        start_dir = handler._dialog_start_dir(
            settings,
            "LatheEasyStep/StepLastDir",
            "LatheEasyStep/LastDialogDir",
        )
        # Vorschlag aus Konturname bzw. Operationstyp; Ueberschreiben einer
        # vorhandenen Vorlage bestaetigt der Qt-Speichern-Dialog selbst.
        default_name = os.path.join(
            start_dir, handler._step_filename_stem(handler.model.operations[idx]) + ".step.json"
        )
        file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            parent,
            _tr(handler, "dialog.step.save.title"),
            default_name,
            step_file_filter,
        )
        if not file_path:
            return
        if not file_path.lower().endswith(".step.json"):
            file_path += ".step.json"
        try:
            handler._update_selected_operation(force=True)
            op = handler.model.operations[idx]
            write_step_file(handler, op, file_path)
        except Exception as exc:
            QtWidgets.QMessageBox.critical(parent, _tr(handler, "dialog.step.save.title"), format_user_error(handler, exc, fallback_title=_tr(handler, "message.step.save_failed")))
            return
        handler._remember_dialog_path(
            settings,
            file_path,
            "LatheEasyStep/StepLastDir",
            "LatheEasyStep/LastDialogDir",
        )
        # Vorlagen-Block 2026-09-29: der Export aendert weder das Programm
        # noch dessen Speicherzustand und schreibt keinen G-Code (vorher:
        # Dirty-Zustand des Steps geloescht, ggf. G-Code neu geschrieben).
        handler._set_status_notice(_tr(handler, "status.step.template_saved", name=os.path.basename(file_path)))
    finally:
        handler._runtime.saving_step = False


def handle_load_step(handler, *, step_file_filter: str) -> None:
    if handler._runtime.loading_step:
        return
    handler._runtime.loading_step = True
    try:
        parent = handler.root_widget or handler._find_root_widget()
        settings = QtCore.QSettings()
        start_dir = handler._dialog_start_dir(
            settings,
            "LatheEasyStep/StepLastDir",
            "LatheEasyStep/LastDialogDir",
        )
        file_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            parent,
            _tr(handler, "dialog.step.load.title"),
            start_dir,
            step_file_filter,
        )
        if not file_path:
            return
        try:
            with builtins.open(file_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception as exc:
            QtWidgets.QMessageBox.critical(parent, _tr(handler, "dialog.step.load.title"), _tr(handler, "message.step.open_failed", error=exc))
            return

        # LES-053-Audit-Fund: fehlende/ungueltige Version oder anderweitig
        # ungueltige Step-Daten (z. B. nicht-finite Zahlen, fehlerhafte
        # Pfadpunkte) duerfen keine unbehandelte Exception erzeugen, sondern
        # muessen ueber denselben Dialogpfad wie ein defektes JSON gemeldet
        # werden - vorher lief _step_data_to_operation() hier ungefangen.
        try:
            data = parse_step_payload(data)
            op = handler._step_data_to_operation(data)
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(
                parent,
                _tr(handler, "dialog.step.load.title"),
                format_user_error(handler, exc, fallback_title=_tr(handler, "message.step.load_failed")),
            )
            return
        if op is None:
            QtWidgets.QMessageBox.warning(parent, _tr(handler, "dialog.step.load.title"), _tr(handler, "message.step.invalid"))
            return
        if op.op_type == OpType.CONTOUR and contour_name_taken(handler, op.params.get("name")):
            # Wie beim Hinzufuegen: Abspanen waehlt Konturen ueber den Namen.
            QtWidgets.QMessageBox.warning(
                parent,
                _tr(handler, "dialog.contour.name.title"),
                _tr(handler, "message.contour.duplicate_name", name=str(op.params.get("name")).strip()),
            )
            return
        # Vorlage importieren: neuer, unabhaengiger Programmschritt - keine
        # Verknuepfung zur Datei (vorher `__step_file_path`, ueber die
        # "Aenderungen speichern" in die Vorlage zurueckschrieb).
        drop_step_file_link(op)
        handler._insert_loaded_operation(op)
        handler._remember_dialog_path(
            settings,
            file_path,
            "LatheEasyStep/StepLastDir",
            "LatheEasyStep/LastDialogDir",
        )
        handler._update_parting_ready_state()
        handler._setup_groove_tab_ui()
        # SICHERHEITSFUND 2026-09-20: das Einfuegen eines geladenen Steps in
        # ein bereits offenes Programm ist eine Strukturaenderung DIESES
        # Programms - genau wie "Operation hinzufuegen"
        # (handle_add_operation(), _mark_program_structure_dirty()). Hier
        # stand bisher _clear_dirty_state(), was faelschlich jeden
        # bestehenden Dirty-Zustand geloescht hat, nicht nur den des neu
        # eingefuegten Steps. _insert_loaded_operation() hat den neuen Step
        # bereits korrekt als sauber relativ zu SEINER EIGENEN Datei markiert
        # (_clear_dirty_operation()) - hier wird nur noch die Programmebene
        # als dirty markiert, ohne andere Indizes/Flags anzufassen.
        try:
            handler._mark_program_structure_dirty()
        except Exception:
            pass
        handler._set_status_notice(_tr(handler, "status.step.template_loaded", name=os.path.basename(file_path)))
    finally:
        handler._runtime.loading_step = False


def handle_save_program(handler) -> None:
    parent = handler.root_widget or handler._find_root_widget()
    try:
        settings = QtCore.QSettings()
        default_dir = handler._dialog_start_dir(
            settings,
            "LatheEasyStep/ProgramLastDir",
            "LatheEasyStep/LastDialogDir",
        )
        file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            parent,
            _tr(handler, "dialog.program.save.title"),
            default_dir,
            _tr(handler, "dialog.program.filter"),
        )
        if not file_path:
            return
        if not file_path.lower().endswith(".lse"):
            file_path += ".lse"
        handler._write_program_file(file_path)
        handler._current_program_path = handler._normalized_file_path(file_path)
        handler._remember_dialog_path(
            settings,
            file_path,
            "LatheEasyStep/ProgramLastDir",
            "LatheEasyStep/LastDialogDir",
        )
        # Die .lse enthaelt alle Steps: danach ist nichts mehr ungespeichert
        # (vorher blieben geaenderte Steps "ungespeichert", bis sie in eine
        # eigene Step-Datei geschrieben waren). Erfolg in der Statuszeile.
        try:
            handler._clear_dirty_state()
        except Exception:
            pass
        handler._set_status_notice(_tr(handler, "status.program.saved", name=os.path.basename(file_path)))
    except Exception as exc:
        QtWidgets.QMessageBox.critical(
            parent or None,
            _tr(handler, "dialog.program.save_error.title"),
            format_user_error(handler, exc, fallback_title=_tr(handler, "message.program.save_failed")),
        )


def handle_load_program(handler) -> None:
    parent = handler.root_widget or handler._find_root_widget()
    try:
        settings = QtCore.QSettings()
        default_dir = handler._dialog_start_dir(
            settings,
            "LatheEasyStep/ProgramLastDir",
            "LatheEasyStep/LastDialogDir",
        )
        file_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            parent,
            _tr(handler, "dialog.program.load.title"),
            default_dir,
            _tr(handler, "dialog.program.filter"),
        )
        if not file_path:
            return
        with builtins.open(file_path, "r", encoding="utf-8") as handle:
            program_data = json.load(handle)

        handler._remember_dialog_path(
            settings,
            file_path,
            "LatheEasyStep/ProgramLastDir",
            "LatheEasyStep/LastDialogDir",
        )
        try:
            header, ops_data, current_program_path, current_gcode_path = parse_program_payload(
                program_data,
                file_path,
            )
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(
                parent,
                _tr(handler, "dialog.program.load.title"),
                format_user_error(handler, exc, fallback_title=_tr(handler, "message.program.load_failed")),
            )
            return

        # SICHERHEITSFUND 2026-09-20 (LES-052 Abschnitt 3): das komplette neue
        # Programm erst ausserhalb von handler.model aufbauen/validieren -
        # ein Fehler in einer SPAETEREN Operation (_step_data_to_operation()
        # kann z. B. bei einem strukturell ungueltigen path-Eintrag werfen,
        # was parse_program_payload()s reine Zahlen-Endlichkeitspruefung oben
        # nicht abdeckt) darf das noch offene, ggf. ungespeicherte Programm
        # nicht durch einen kaputten Teilimport ersetzen. handler.model wird
        # erst nach vollstaendigem Erfolg angefasst.
        new_operations = []
        for op_dict in ops_data:
            op = handler._step_data_to_operation(op_dict)
            if op is not None:
                drop_step_file_link(op)
                new_operations.append(op)

        handler.model.operations.clear()
        handler.model.operations.extend(new_operations)
        handler._op_row_user_selected = False
        handler._active_form_operation_index = -1
        handler._load_program_header_to_form(header)
        handler._current_program_path = current_program_path
        handler._current_gcode_path = current_gcode_path
        try:
            from .ui_machine_profile import on_project_loaded
            on_project_loaded(handler, program_data)       # Maschinenreferenz (Format 7) uebernehmen; alte Projekte: keine
        except Exception:
            pass

        handler._rebuild_all_operation_geometry()

        try:
            # Werkzeug-Combos moeglicherweise erst jetzt (lazy) angelegter
            # Reiter-Widgets mit der bereits geladenen Werkzeugtabelle neu
            # befuellen - _auto_load_tool_table() ist nach dem ersten Aufruf
            # (Programmstart) dauerhaft gesperrt und wuerde hier nichts tun.
            if handler._tool_table.tools:
                handler._populate_tool_combos(handler._tool_table.tools)
            else:
                handler._auto_load_tool_table()
        except Exception:
            pass

        # Ausgangspunkt nach dem Laden ist immer der Programmkopf (Zeile 0),
        # nicht der erste fachliche Schritt - unabhaengig davon, wie viele
        # Operationen das geladene Programm enthaelt.
        selected_row = 0
        handler._refresh_operation_list(select_index=selected_row)
        step_list = StepListView(handler)
        if step_list.is_bound() and 0 <= selected_row < step_list.count():
            step_list.select_row(selected_row)
            handler._op_row_user_selected = False
            handler._handle_selection_change(selected_row)
        handler._refresh_preview()
        try:
            handler._clear_dirty_state()
        except Exception:
            pass
        handler._set_status_notice(
            _tr(handler, "status.program.loaded", name=os.path.basename(file_path), count=len(ops_data))
        )
    except Exception as exc:
        QtWidgets.QMessageBox.critical(
            parent or None,
            _tr(handler, "dialog.program.load_error.title"),
            format_user_error(handler, exc, fallback_title=_tr(handler, "message.program.load_failed")),
        )


def handle_save_changes(handler) -> None:
    """"Aenderungen speichern": das Programm in die verknuepfte .lse und -
    falls verknuepft - den G-Code neu schreiben. Ohne verknuepfte .lse
    fragt "Programm speichern" nach dem Ziel.

    Vorlagen-Block 2026-09-29: Step-Vorlagen (.step.json) werden hier nie
    geschrieben. Vorher (LES-047) schrieb diese Aktion jeden geaenderten
    Step in "seine" verknuepfte Step-Datei zurueck bzw. forderte fuer jeden
    unverknuepften Step einen Dateidialog - ein aus einer Vorlage geladener
    und dann angepasster Step ueberschrieb so still die Vorlage."""
    if handler._runtime.saving_changes:
        return
    handler._runtime.saving_changes = True
    try:
        parent = handler.root_widget or handler._find_root_widget()
        settings = QtCore.QSettings()
        handler._update_selected_operation(force=True)
        program_path = handler._normalized_file_path(handler._current_program_path)
        if not program_path:
            handle_save_program(handler)
            return
        handler._write_program_file(program_path)
        handler._remember_dialog_path(
            settings,
            program_path,
            "LatheEasyStep/ProgramLastDir",
            "LatheEasyStep/LastDialogDir",
        )
        handler._clear_dirty_state()
        notice = _tr(handler, "status.changes.saved", name=os.path.basename(program_path))
        gcode_path = handler._normalized_file_path(handler._current_gcode_path)
        if gcode_path:
            try:
                handler._write_gcode_file(gcode_path)
            except GcodeGenerationCancelled:
                # Programm ist gespeichert; die vorhandene G-Code-Datei bleibt unveraendert.
                handler._set_status_notice(_tr(
                    handler, "status.changes.saved_gcode_not_updated",
                    name=os.path.basename(program_path), gcode=os.path.basename(gcode_path)))
                return
            handler._remember_dialog_path(
                settings,
                gcode_path,
                "LatheEasyStep/GcodeLastDir",
                "LatheEasyStep/LastDialogDir",
            )
            notice = _tr(
                handler, "status.changes.saved_with_gcode",
                name=os.path.basename(program_path), gcode=os.path.basename(gcode_path),
            )
        handler._set_status_notice(notice)
    except Exception as exc:
        QtWidgets.QMessageBox.critical(
            handler.root_widget or None,
            _tr(handler, "dialog.changes.save.title"),
            format_user_error(handler, exc, fallback_title=_tr(handler, "message.changes.save_failed")),
        )
    finally:
        handler._runtime.saving_changes = False
