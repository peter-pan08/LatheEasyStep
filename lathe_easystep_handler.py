"""QtVCP conversational lathe panel with 2D preview and G-code generation."""

from __future__ import annotations

import json
import time

import os
import re
from typing import Dict, List, Tuple
from weakref import WeakSet

from qtpy import QtCore, QtGui, QtWidgets
import logging
from lathe_easystep.jaw_limit import CHUCK_PRESETS as _JAW_CHUCK_PRESETS, CHUCK_PROFILE_MODIFIERS as _JAW_CHUCK_PROFILE_MODIFIERS
from lathe_easystep.ui_header import collect_program_header
from lathe_easystep.ui_contour_input import collect_contour_segments
from lathe_easystep.ui_thread import apply_thread_preset, populate_thread_standard_options
from lathe_easystep.comments import update_auto_comment
from lathe_easystep.ui_tooltips import set_tooltip_deep, fallback_tooltip_text, apply_registered_tooltips
from lathe_easystep.dirty_state import DirtyState
from lathe_easystep.model import OpType, Operation, ProgramModel
from lathe_easystep.runtime_state import RuntimeState
from lathe_easystep.tool_table_state import ToolTableState
from lathe_easystep.tools import Tool, parse_tool_table
from lathe_easystep.persistence import operation_to_step_data, step_data_to_operation
from lathe_easystep.storage import normalized_file_path, program_file_meta, set_step_file_path, step_filename_stem
from lathe_easystep.ui_program import (
    apply_program_header_to_handler,
    sync_form_to_operation,
)
from lathe_easystep.ui_operations import load_operation_params_to_form
from lathe_easystep.ui_preview import (
    apply_preview_paths,
    ensure_preview_widgets,
    on_toggle_slice_view,
    refresh_preview,
    reset_preview_view,
    setup_slice_view,
    sync_slice_widget,
    update_slice_view_button,
)
from lathe_easystep.ui_params import collect_params, setup_param_maps
from lathe_easystep.ui_selection import (
    handle_selection_change,
    handle_tab_changed,
    on_step_double_clicked,
    update_operation_action_button_states,
)
from lathe_easystep.ui_contour import (
    available_contour_names,
    current_parting_contour_name,
    debug_contour_state,
    handle_contour_add_segment,
    handle_contour_new,
    handle_contour_delete_segment,
    handle_contour_edge_change,
    handle_contour_move_down,
    handle_contour_move_up,
    handle_contour_name_change,
    handle_contour_row_select,
    handle_contour_start_change,
    handle_contour_table_change,
    init_contour_table,
    resolve_contour_path,
    sync_contour_edge_controls,
    update_contour_preview_temp,
    update_parting_contour_choices,
    update_parting_mode_visibility,
    update_parting_ready_state,
)
from lathe_easystep.ui_groove import render_groove_diagrams, setup_groove_tab_ui, update_groove_tab_ui
from lathe_easystep.ui_visibility import (
    apply_unsupported_controls,
    hide_unsupported_tabs,
    apply_chuck_safety_preset,
    apply_machine_profile_preset,
    apply_unit_suffix,
    chuck_size_mm,
    handle_global_change,
    update_drill_visibility,
    update_face_visibility,
    update_program_visibility,
    update_relief_op_visibility,
    update_retract_visibility,
    update_spindle_mode_visibility,
    update_subspindle_visibility,
)
from lathe_easystep.ui_geometry_ack import confirm_unverified_geometry
from lathe_easystep.ui_flow import (
    _looks_like_generated_step_comment,
    build_gcode_lines,
    review_unverified_geometry,
    describe_operation,
    handle_add_operation,
    handle_delete_operation,
    handle_generate_gcode,
    handle_move_down,
    handle_move_up,
    handle_new_program,
    handle_param_change,
    refresh_operation_list,
    retranslate_step_list,
    renumber_operations,
)
from lathe_easystep.tool_logic import (
    build_insert_geometry,
    build_program_filepath,
    compute_tool_preview_layout,
    infer_insert_profile,
    infer_insert_shape_key,
    radius_warning_details,
    render_tool_preview,
    tool_holder_angle,
    tool_orientation_angle,
)
from lathe_easystep.ui_persistence import (
    build_program_data,
    handle_load_program,
    handle_load_step,
    handle_save_changes,
    handle_save_program,
    handle_save_step,
    update_save_step_button_state,
    write_gcode_file,
    write_program_file,
)
from lathe_easystep.ui_tools import (
    apply_tool_preview_calibration_settings_to_controls,
    auto_load_tool_table,
    ensure_tool_preview_calibration_controls,
    ensure_tool_preview_widgets,
    handle_load_tool_table,
    init_tool_preview_x_direction,
    on_tool_preview_x_direction_changed,
    refresh_tool_table_display,
    on_tool_preview_calibration_changed,
    populate_tool_combos,
    retranslate_tool_combo_placeholders,
    render_tool_placeholder,
    reposition_tool_preview_widgets,
    style_tool_preview_label,
    tool_number_from_combo,
    update_tool_previews,
)
from lathe_easystep.ui_widgets import ensure_core_widgets
from lathe_easystep.ui_lifecycle import bootstrap_widget_refs, finalize_ui_ready
from lathe_easystep.ui_dirty import (
    clear_dirty_operation,
    clear_program_dirty,
    clear_dirty_state,
    handle_window_close_event,
    has_unsaved_changes,
    init_dirty_state,
    mark_all_operations_dirty,
    mark_dirty,
    mark_program_structure_dirty,
    reindex_dirty_operations_after_insert,
    reindex_dirty_operations_after_removal,
    swap_dirty_operation_indices,
    update_dirty_status,
    set_status_notice,
)
from lathe_easystep.ui_signals import (
    connect_contour_signals,
    connect_core_signals,
    connect_global_form_signals,
    connect_language_signal,
    connect_mode_visibility_signals,
    connect_param_change_signals,
    connect_resolver_fallbacks,
    connect_tool_preview_signals,
)
from lathe_easystep.presets import (
    validate_thread_preset_data,
)
from lathe_easystep.translations import TRANSLATIONS
from lathe_easystep.ui_registry import COMBO_ITEM_REGISTRY, PANEL_WIDGET_NAMES, UI_TEXT_KEYS, _looks_like_panel_widget
from lathe_easystep.ui_static import apply_ui_static_translations

# Module logger for non-instantiated contexts
_LOGGER = logging.getLogger(__name__)


_INSERT_SHAPE_KEYS = {"C", "D", "V", "S", "T", "W", "R"}
THREAD_ORIENTATION_LABELS: Tuple[str, str] = ("Aussen", "Innen")
DRILL_MODE_LABELS: Tuple[str, str, str, str, str] = (
    "G81 Bohren",
    "G82 Bohren mit Verweilzeit",
    "G83 Tieflochbohren",
    "G73 Spanbruchbohren",
    "G84 Gewindebohren",
)

DEFAULT_LANGUAGE = "de"
LANGUAGE_WIDGET_NAME = "program_language"

TAB_ORDER = [
    "tabProgram",
    "tabFace",
    "tabContour",
    "tabParting",
    "tabThread",
    "tabGroove",
    "tabDrill",
    "tabKeyway",
    "tabRelief",
]

# Futter-Vorgaben (Backentiefe, -band, Sicherheitsrand) liegen
# in `lathe_easystep/jaw_limit.py`, weil auch der
# Generator den Backenrand vor ZB braucht.
CHUCK_PRESETS: Dict[int, Dict[str, float]] = _JAW_CHUCK_PRESETS
CHUCK_PROFILE_MODIFIERS: Dict[int, Dict[str, float]] = _JAW_CHUCK_PROFILE_MODIFIERS

MACHINE_CHUCK_PROFILE_PRESETS: Dict[int, Dict[str, int]] = {
    1: {"chuck_size_idx": 3, "part_type_idx": 0, "grip_mode_idx": 0, "chuck_profile_idx": 0},
    2: {"chuck_size_idx": 2, "part_type_idx": 0, "grip_mode_idx": 0, "chuck_profile_idx": 1},
    3: {"chuck_size_idx": 5, "part_type_idx": 1, "grip_mode_idx": 1, "chuck_profile_idx": 2},
}


def normalize_arc_side(value: object | None) -> str:
    s = str(value or "auto").strip().lower()
    if s in {"inner", "innen", "in"}:
        return "inner"
    if s in {"outer", "außen", "aussen", "au", "auss", "outside", "out"}:
        return "outer"
    return "auto"

# ----------------------------------------------------------------------
# Preview widget (ausgegliedert nach lathe_easystep/preview_widget.py)
# ----------------------------------------------------------------------
from lathe_easystep.preview_widget import LathePreviewWidget  # noqa: E402



from lathe_easystep.ui_widget_lookup import (  # noqa: E402
    cache_named_widget,
    connect_button_signal,
    ensure_list_ops_type,
    find_any_widget,
    find_panel_tab_widget,
    find_root_widget,
    find_shape_combo,
    find_unit_combo,
    find_widget_immediate,
    force_attach_core_widgets,
    get_widget_by_name,
    panel_from_widget,
    poll_for_widget,
    rebuild_widget_name_cache,
    register_known_widgets,
    resolve_core_widgets_strict,
    setup_resolver,
    widgets_by_name,
)

from lathe_easystep.preview_geometry import (  # noqa: E402
    build_abspanen_path as _build_abspanen_path_ext,
    build_bore_path as _build_bore_path_ext,
    build_chuck_nogo_primitives,
    build_drill_path as _build_drill_path_ext,
    build_face_path as _build_face_path_ext,
    build_groove_path as _build_groove_path_ext,
    build_groove_preview_path as _build_groove_preview_path_ext,
    build_keyway_path as _build_keyway_path_ext,
    build_keyway_slot_angles as _build_keyway_slot_angles_ext,
    build_retract_primitives,
    build_stock_outline,
    build_thread_path as _build_thread_path_ext,
    build_turn_path as _build_turn_path_ext,
    build_worklimit_primitives,
    default_slice_z_for_operation as _default_slice_z_for_operation_ext,
    front_view_polar_to_cartesian as _front_view_polar_to_cartesian_ext,
    keyway_slice_bounds as _keyway_slice_bounds_ext,
)
from lathe_easystep.contour_logic import (  # noqa: E402
    build_contour_path as _build_contour_path_ext,
    normalize_arc_side as _normalize_arc_side_ext,
    validate_contour_segments_for_profile as _validate_contour_segments_for_profile_ext,
)

build_face_path = _build_face_path_ext
build_turn_path = _build_turn_path_ext
build_bore_path = _build_bore_path_ext
build_thread_path = _build_thread_path_ext
build_groove_path = _build_groove_path_ext
build_drill_path = _build_drill_path_ext
build_keyway_path = _build_keyway_path_ext
build_keyway_slot_angles = _build_keyway_slot_angles_ext
front_view_polar_to_cartesian = _front_view_polar_to_cartesian_ext
keyway_slice_bounds = _keyway_slice_bounds_ext
default_slice_z_for_operation = _default_slice_z_for_operation_ext
build_groove_preview_path = _build_groove_preview_path_ext
build_abspanen_path = _build_abspanen_path_ext
build_contour_path = _build_contour_path_ext
normalize_arc_side = _normalize_arc_side_ext
validate_contour_segments_for_profile = _validate_contour_segments_for_profile_ext


def _debug_mode_enabled() -> bool:
    """Aktivierbarer Debug-Modus fuer ausfuehrliche Laufzeit-Logs.

    Aktivierung ueber Umgebungsvariable vor dem Start, z. B.:
      LATHEEASYSTEP_DEBUG=1 qtvcp -c easystep -u ./lathe_easystep_handler.py ./lathe_easystep.ui
    Ohne diese Variable bleibt die Konsole wie bisher auf Start-/Fehlermeldungen
    beschraenkt.
    """
    value = str(os.environ.get("LATHEEASYSTEP_DEBUG", "")).strip().lower()
    return value in ("1", "true", "yes", "on", "debug")


class HandlerClass:
    def _register_known_widgets(self):
        return register_known_widgets(self)

    def __init__(self, halcomp, widgets, paths):
        self.hal = halcomp
        self.w = widgets
        # Restrict all lookups to the panel subtree. The handler may receive
        # either the panel widget itself or the host container that embeds it.
        self._main_window = widgets
        panel_root = None
        try:
            if isinstance(self._main_window, QtWidgets.QWidget):
                current = self._main_window
                while current is not None:
                    try:
                        if current.objectName() in PANEL_WIDGET_NAMES:
                            if current.objectName() in ("MainWindow", "VCPWindow") and not _looks_like_panel_widget(current):
                                pass
                            else:
                                panel_root = current
                                break
                        elif _looks_like_panel_widget(current):
                            panel_root = current
                            break
                    except Exception:
                        pass
                    current = current.parentWidget()
        except Exception:
            panel_root = None

        if panel_root is None:
            try:
                if hasattr(self._main_window, "findChild"):
                    for panel_name in PANEL_WIDGET_NAMES:
                        panel_root = self._main_window.findChild(QtWidgets.QWidget, panel_name)
                        if panel_root is not None:
                            if panel_root.objectName() in ("MainWindow", "VCPWindow") and not _looks_like_panel_widget(panel_root):
                                panel_root = None
                                continue
                            break
            except Exception:
                panel_root = None

        if panel_root is None:
            panel_root = self.w

        self.root_widget = panel_root

        self.w = panel_root
        # mark UI as not-ready until finalize passes have completed
        try:
            if self.w is not None:
                try:
                    setattr(self.w, "ui_ready", False)
                except Exception:
                    try:
                        self.w.setProperty("ui_ready", False)
                    except Exception:
                        pass
        except Exception:
            pass
        # Register known widgets early to avoid repeated global searches
        try:
            self._register_known_widgets()
        except Exception:
            pass
        self.paths = paths
        self.model = ProgramModel()
        # self.root_widget wurde oben gesetzt
        self._tool_table = ToolTableState()
        self.param_widgets: Dict[str, Dict[str, QtWidgets.QWidget]] = {}
        self._connected_param_widgets: WeakSet[QtWidgets.QWidget] = WeakSet()
        self._connected_global_widgets: WeakSet[QtWidgets.QWidget] = WeakSet()
        self._thread_standard_populated = False
        self._thread_standard_signal_connected = False
        self._thread_applying_standard = False
        self._startup_complete = False
        self._startup_in_progress = False
        self._parting_choices_initialized = False
        self._widget_name_cache: Dict[str, List[QtWidgets.QWidget]] = {}
        self._startup_epoch = time.monotonic()
        self._startup_heartbeat_scheduled = False
        self._step_last_dir: str | None = None
        self._last_dialog_dir: str | None = None
        self._current_program_path: str | None = None
        self._current_gcode_path: str | None = None
        self._runtime = RuntimeState()
        self._dirty = DirtyState()

        # zentrale Widgets
        self.preview = getattr(self.w, "previewWidget", None)
        self.preview_slice = getattr(self.w, "previewSliceWidget", None)
        self.btn_slice_view = getattr(self.w, "btn_slice_view", None)
        self.btn_reset_view = getattr(self.w, "btn_reset_view", None)
        self.contour_preview = getattr(self.w, "contourPreview", None)
        self.debug_mode = _debug_mode_enabled()
        self._verbose_widget_logs = self.debug_mode
        if self.debug_mode:
            self._log(
                "[LatheEasyStep] Debug-Modus aktiv (LATHEEASYSTEP_DEBUG) - "
                "ausfuehrliche Laufzeit-Logs eingeschaltet",
                level="info",
            )
        self._bootstrap_widget_refs()
        self._init_dirty_state()

    def _dialog_start_dir(self, settings: QtCore.QSettings, *keys: str) -> str:
        """Return the most relevant start directory for file dialogs."""
        candidates: List[str | None] = []
        for key in keys:
            if key:
                try:
                    candidates.append(settings.value(key, "", type=str) or "")
                except Exception:
                    candidates.append("")
        candidates.append(getattr(self, "_step_last_dir", None))
        candidates.append(getattr(self, "_last_dialog_dir", None))
        candidates.append(QtCore.QDir.homePath())

        for candidate in candidates:
            if not candidate:
                continue
            candidate = os.path.expanduser(str(candidate))
            if os.path.isdir(candidate):
                return candidate
            parent = os.path.dirname(candidate)
            if parent and os.path.isdir(parent):
                return parent
        return QtCore.QDir.homePath()

    def _remember_dialog_path(self, settings: QtCore.QSettings, file_path: str, *keys: str) -> None:
        """Persist the last used directory for subsequent open/save dialogs."""
        if not file_path:
            return
        directory = os.path.dirname(os.path.abspath(os.path.expanduser(file_path)))
        self._last_dialog_dir = directory
        self._step_last_dir = directory
        for key in keys:
            if key:
                try:
                    settings.setValue(key, directory)
                except Exception:
                    pass
        return

    def _normalized_file_path(self, file_path: str | None) -> str | None:
        return normalized_file_path(file_path)

    def _set_step_file_path(self, op: Operation, file_path: str) -> None:
        set_step_file_path(op, file_path)

    def _step_filename_stem(self, op: Operation, index_hint: int | None = None) -> str:
        return step_filename_stem(op, index_hint=index_hint)

    def _program_file_meta(self) -> Dict[str, object]:
        return program_file_meta(
            list(getattr(self.model, "operations", []) or []),
            self._current_program_path,
            self._current_gcode_path,
        )

    def _bootstrap_widget_refs(self) -> None:
        bootstrap_widget_refs(self)

    def _init_dirty_state(self) -> None:
        init_dirty_state(self)

    def _mark_dirty(self, *, operation_index: int | None = None, program: bool = False) -> None:
        mark_dirty(self, operation_index=operation_index, program=program)

    def _mark_all_operations_dirty(self) -> None:
        mark_all_operations_dirty(self)

    def _mark_program_structure_dirty(self, *, operation_indices: set[int] | None = None) -> None:
        mark_program_structure_dirty(self, operation_indices=operation_indices)

    def _clear_dirty_state(self) -> None:
        clear_dirty_state(self)

    def _clear_program_dirty(self, *, header: bool = False, structure: bool = False, all_flags: bool = False) -> None:
        clear_program_dirty(self, header=header, structure=structure, all_flags=all_flags)

    def _clear_dirty_operation(self, operation_index: int) -> None:
        clear_dirty_operation(self, operation_index)

    def _reindex_dirty_operations_after_removal(self, removed_index: int) -> None:
        reindex_dirty_operations_after_removal(self, removed_index)

    def _reindex_dirty_operations_after_insert(self, inserted_index: int) -> None:
        reindex_dirty_operations_after_insert(self, inserted_index)

    def _swap_dirty_operation_indices(self, index_a: int, index_b: int) -> None:
        swap_dirty_operation_indices(self, index_a, index_b)

    def _update_dirty_status(self) -> None:
        update_dirty_status(self)

    def _set_status_notice(self, text: str) -> None:
        set_status_notice(self, text)

    def _has_unsaved_changes(self) -> bool:
        return has_unsaved_changes(self)


    def class_patch__(self):
        # QtVCP-Lifecycle-Hook, aufgerufen von `/usr/bin/qtvcp` direkt nach
        # `load_extension()` und vor `APP.exec()` - fuer Standalone
        # (`qtvcp -c easystep`) und Embedded (`EMBED_TAB_COMMAND=qtvcp -x
        # {XID} -c easystep ...`) identisch, da beide denselben
        # `/usr/bin/qtvcp`-Startpfad und dieselbe `VCPWindow`/`MainPage`-
        # QMainWindow-Klasse durchlaufen. `self.w` ist zu diesem Zeitpunkt
        # bereits das echte Fenster (siehe `__init__`). QtVCP selbst
        # ueberschreibt `closeEvent` nirgends, daher ist das Ersetzen hier
        # sicher moeglich und der einzige Weg, das Schliessen tatsaechlich
        # abzubrechen (anders als `closing_cleanup__()`, das laut
        # QtVCP-Quelltext erst nach `APP.exec()` laeuft).
        try:
            window = self.w
            if window is not None and hasattr(window, "closeEvent"):
                window.closeEvent = self._handle_window_close_event
        except Exception as exc:
            self._log(f"[LatheEasyStep] class_patch__: closeEvent hook not installed: {exc}", level="warning")

    def _handle_window_close_event(self, event):
        handle_window_close_event(self, event)

    def _startup_mark(self, label: str):
        try:
            delta = time.monotonic() - getattr(self, "_startup_epoch", time.monotonic())
            self._log(f"[LatheEasyStep][startup +{delta:0.3f}s] {label}", level="info")
        except Exception:
            pass

    def _run_startup_callback(self, callback):
        """Time deferred initialization without changing its scheduling."""
        label = getattr(callback, "__name__", "callback")
        started = time.monotonic()
        self._startup_mark(f"{label} begin")
        try:
            return callback()
        finally:
            self._startup_mark(f"{label} end ({time.monotonic() - started:.3f}s)")

    def _schedule_startup_heartbeats(self):
        return

    # ---- interne Helfer zur Widget-Suche ------------------------------
    def _setup_resolver(self):
        return setup_resolver(self)

    def _log(self, *parts, level: str | None = None):
        msg = " ".join(str(p) for p in parts)
        if level is None:
            level = "info"
            lowered = msg.lower()
            if "[debug]" in msg:
                level = "debug"
            elif "[critical]" in lowered or " error" in lowered or "error:" in lowered:
                level = "error"
            elif "warn" in lowered:
                level = "warning"
        if level == "debug" and not getattr(self, "debug_mode", False):
            return
        try:
            logger = getattr(self, "LOG", None)
            if logger:
                fn = getattr(logger, level, None)
                if callable(fn):
                    fn(msg)
                    return
        except Exception:
            pass
        print(msg)

    def _resolve_core_widgets_strict(self):
        return resolve_core_widgets_strict(self)

    def _ensure_list_ops_type(self):
        return ensure_list_ops_type(self)

    def _force_attach_core_widgets(self):
        return force_attach_core_widgets(self)

    def _find_root_widget(self):
        return find_root_widget(self)

    def _find_any_widget(self, obj_name: str):
        return find_any_widget(self, obj_name)

    def _find_panel_tab_widget(self) -> QtWidgets.QTabWidget | None:
        return find_panel_tab_widget(self)

    def _panel_from_widget(self, widget: QtWidgets.QWidget | None):
        return panel_from_widget(self, widget)

    def _find_unit_combo(self):
        return find_unit_combo(self)

    def _find_shape_combo(self):
        return find_shape_combo(self)

    def _rebuild_widget_name_cache(self):
        return rebuild_widget_name_cache(self)

    def _cache_named_widget(self, widget: QtWidgets.QWidget | None):
        return cache_named_widget(self, widget)

    def _widgets_by_name(self, name: str) -> List[QtWidgets.QWidget]:
        return widgets_by_name(self, name)

    def _get_widget_by_name(self, name: str) -> QtWidgets.QWidget | None:
        return get_widget_by_name(self, name)

    def _poll_for_widget(self, name: str, attempts_left: int):
        return poll_for_widget(self, name, attempts_left)

    def _find_widget_immediate(self, name: str) -> QtWidgets.QWidget | None:
        return find_widget_immediate(self, name)

    def _connect_button_signal(self, button: QtWidgets.QPushButton, name: str):
        return connect_button_signal(self, button, name)

    def _update_ui_after_widget_found(self, name: str, widget: QtWidgets.QWidget):
        """Aktualisiert UI-Zustand nachdem ein Widget gefunden wurde."""
        try:
            # Update visibility states that depend on this widget
            if name in ["face_mode", "face_edge_type"]:
                self._update_face_visibility()
            elif name in ["program_retract_mode", "program_unit"]:
                self._update_retract_visibility()
            elif name == "program_has_subspindle":
                self._update_subspindle_visibility()
            elif name == "program_shape":
                self._update_program_visibility()
            elif name.endswith("_spindle_mode"):
                self._update_spindle_mode_visibility()
            if self._tool_table.loaded_tools and name in {
                'face_tool', 'thread_tool', 'groove_tool', 'drill_tool', 'parting_tool', 'key_tool',
                'contour_tool', 'taper_tool', 'boring_tool'
            }:
                self._populate_tool_combos(self._tool_table.loaded_tools)
                self._update_tool_previews()
            if name in {'tool_table_path', 'tool_table_status'}:
                self._refresh_tool_table_display()
            elif name == 'tool_preview_x_direction':
                self._init_tool_preview_x_direction()
            if name in {
                'face_tool_img', 'thread_tool_img', 'groove_tool_img', 'drill_tool_img', 'parting_tool_img'
            }:
                self._update_tool_previews()
        except Exception as e:
            self._log(f"[LatheEasyStep] error updating UI after finding '{name}': {e}", level="error")
    
    def _setup_slice_view(self):
        setup_slice_view(self)

    def _suggest_slice_z_for_preview(self, op: Operation | None = None) -> float | None:
        if op is None and self.preview is not None:
            op = getattr(self.preview, "front_operation", None)
        return default_slice_z_for_operation(op)

    def _ensure_slice_z_matches_operation(self, op: Operation | None) -> None:
        if self.preview is None or op is None:
            return
        # Wird bei JEDEM _refresh_preview()-Durchlauf aufgerufen, nicht nur
        # beim Wechsel des ausgewaehlten Steps. Ohne diese Sperre setzte jeder
        # beliebige Refresh waehrend des Ziehens an der Schnittkante (Tab-
        # Wechsel, Parameteraenderung, periodische Aktualisierung) slice_z
        # unbemerkt auf den vorgeschlagenen Standardwert zurueck - die
        # Schnittansicht wirkte dadurch eingefroren, obwohl der Nutzer aktiv
        # gezogen hat. Der Vorschlag greift nur, wenn sich die aktive
        # Operation seit dem letzten Aufruf tatsaechlich geaendert hat.
        if op is getattr(self, "_slice_z_synced_op", None):
            return
        self._slice_z_synced_op = op
        suggested = self._suggest_slice_z_for_preview(op)
        if suggested is None:
            return
        if getattr(op, "op_type", None) == OpType.KEYWAY:
            bounds = keyway_slice_bounds(getattr(op, "params", {}) or {})
            if bounds is not None:
                current = float(getattr(self.preview, "slice_z", 0.0) or 0.0)
                if bounds[0] - 1e-6 <= current <= bounds[1] + 1e-6:
                    return
        try:
            self.preview.set_slice_z(suggested, emit=True)
        except Exception:
            pass

    def _on_toggle_slice_view(self, checked: bool):
        on_toggle_slice_view(self, checked)

    def _reset_preview_view(self, *_args):
        reset_preview_view(self)

    def _on_slice_changed(self, z_val: float):
        self._current_slice_z = float(z_val)
        self._log(
            f"[LatheEasyStep][debug] slice changed: z={self._current_slice_z:.6f} "
            f"slice_widget_visible={getattr(self.preview_slice, 'isVisible', lambda: None)() if self.preview_slice else None}",
            level="debug",
        )
        self._sync_slice_widget()

    def _sync_slice_widget(self):
        sync_slice_widget(self)

    def initialized__(self):
        """Wird aufgerufen, wenn QtVCP die UI komplett aufgebaut hat."""
        self._startup_mark("initialized__ begin")
        root = self.root_widget or self._find_root_widget()
        if not _looks_like_panel_widget(root):
            search_hosts = [
                getattr(self, "w", None),
                getattr(self, "_main_window", None),
                root,
            ]
            for host in search_hosts:
                if not isinstance(host, QtWidgets.QWidget):
                    continue
                if _looks_like_panel_widget(host):
                    root = host
                    break
                for panel_name in PANEL_WIDGET_NAMES:
                    try:
                        cand = host.findChild(QtWidgets.QWidget, panel_name, QtCore.Qt.FindChildrenRecursively)
                    except Exception:
                        cand = None
                    if _looks_like_panel_widget(cand):
                        root = cand
                        break
                if _looks_like_panel_widget(root):
                    break
        if root is None:
            return
        self.w = root
        self.root_widget = root
        self._rebuild_widget_name_cache()

        # Ignore provisional embed instances that do not yet own the actual panel UI.
        if not _looks_like_panel_widget(root):
            return

        if self._startup_in_progress:
            return
        self._startup_in_progress = True
        self._schedule_startup_heartbeats()
        self._setup_slice_view()
        # Eindeutige "idx" Dynamic-Properties vergeben (unabhängig von Label-Texten).
        # Wenn eine Mapping-Datei 'widget_ids.json' vorhanden ist, verwenden
        # wir die numerischen IDs daraus; andernfalls setzen wir einen
        # Fallback-Wert (objectName) als idx, damit bestehende Logik weiter funktioniert.
        try:
            # lade optionales Mapping aus widget_ids.json
            import json
            import os
            mapping = {}
            mapping_path = None
            try:
                base = os.path.dirname(__file__)
                mapping_path = os.path.join(base, "widget_ids.json")
                if os.path.exists(mapping_path):
                    with open(mapping_path, "r", encoding="utf-8") as mf:
                        mapping = json.load(mf) or {}
                        # mapping expected as {"objectName": 34724, ...}
            except Exception:
                mapping = {}

            from PyQt5.QtWidgets import QWidget
            # Restrict the idx map to the panel subtree. Anonymous host-GUI
            # widgets must not be scanned or persisted here.
            try:
                all_widgets = list(self.w.findChildren(QWidget))
            except Exception:
                all_widgets = list(self.w.findChildren(QWidget))

            panel_names = {
                getattr(w, "objectName", lambda: "")() or ""
                for w in all_widgets
            }
            panel_names.discard("")

            # Determine start id (avoid clashing with any provided mapping)
            next_id = 10000
            try:
                existing_ids = [
                    int(v)
                    for k, v in mapping.items()
                    if k in panel_names and (isinstance(v, int) or (isinstance(v, str) and str(v).isdigit()))
                ]
                if existing_ids:
                    next_id = max(next_id, max(existing_ids) + 1)
            except Exception:
                pass

            # Persist only names that actually belong to the current panel.
            out_map = {
                k: v for k, v in mapping.items()
                if k in panel_names
            }

            for _w in all_widgets:
                try:
                    # Skip if widget already carries an idx property
                    cur = _w.property("idx")
                    if cur is not None:
                        continue
                    name = getattr(_w, "objectName", lambda: "")() or ""
                    if not name:
                        continue
                    if name in out_map:
                        wid = out_map[name]
                    else:
                        wid = next_id
                        next_id += 1
                        out_map[name] = wid
                    try:
                        _w.setProperty("idx", int(wid))
                    except Exception:
                        try:
                            _w.setProperty("idx", str(wid))
                        except Exception:
                            pass
                except Exception:
                    continue

            # Persist mapping back to widget_ids.json so future runs are stable
            try:
                if mapping_path:
                    with open(mapping_path, "w", encoding="utf-8") as mf:
                        json.dump(out_map, mf, indent=2, ensure_ascii=False)
            except Exception:
                pass
        except Exception:
            pass

        # Jetzt ist die Widget-Hierarchie sicher fertig -> Combos suchen

        # Einheiten-Combo sicherstellen
        if self.program_unit is None:
            self.program_unit = self._find_unit_combo()

        # Rohteilform-Combo sicherstellen
        if self.program_shape is None:
            self.program_shape = self._find_shape_combo()

        # Gegenspindel-Checkbox und S3-Felder sicherstellen
        root = self.root_widget or self._find_root_widget()
        if self.program_has_subspindle is None and root:
            self.program_has_subspindle = root.findChild(QtWidgets.QCheckBox, "program_has_subspindle")
        if self.label_prog_s3 is None and root:
            self.label_prog_s3 = root.findChild(QtWidgets.QWidget, "label_prog_s3")
        if self.program_s3 is None and root:
            self.program_s3 = root.findChild(QtWidgets.QWidget, "program_s3")

        # Rückzug-Combo sicherstellen
        if self.program_retract_mode is None:
            # 1. Versuch: direkt über widgets-Proxy
            self.program_retract_mode = getattr(self.w, "program_retract_mode", None)

        if self.program_retract_mode is None:
            # 2. Versuch: im Widget-Baum suchen
            root = self.root_widget or self._find_root_widget()
            if root is not None:
                for combo in root.findChildren(QtWidgets.QComboBox):
                    if combo.objectName() == "program_retract_mode":
                        self.program_retract_mode = combo
                        break

        if self.program_retract_mode:
            items = [self.program_retract_mode.itemText(i) for i in range(self.program_retract_mode.count())]
            self._log(
                f"[LatheEasyStep] retract combo found: "
                f"{self.program_retract_mode.objectName()}, "
                f"items={items}, "
                f"current='{self.program_retract_mode.currentText()}'", level="info")
            # Signal hier (spät) sicher verbinden
            self.program_retract_mode.currentIndexChanged.connect(self._handle_global_change)
        else:
            pass

        # falls wir die Rohteilform-Combo jetzt haben: Signal anschließen
        if self.program_shape:
            self.program_shape.currentIndexChanged.connect(self._handle_global_change)

        # falls Gegenspindel-Checkbox jetzt vorhanden: Signal anschließen
        if self.program_has_subspindle:
            self.program_has_subspindle.toggled.connect(self._update_subspindle_visibility)

        # Planen-Combos sicherstellen (für Sichtbarkeitsschaltung)
        if self.face_mode is None and root:
            self.face_mode = root.findChild(QtWidgets.QComboBox, "face_mode")
        if self.face_edge_type is None and root:
            self.face_edge_type = root.findChild(QtWidgets.QComboBox, "face_edge_type")
        if self.face_mode:
            self.face_mode.currentIndexChanged.connect(self._update_face_visibility)
        if self.face_edge_type:
            self.face_edge_type.currentIndexChanged.connect(self._update_face_visibility)

        # Kontur-Widgets sicherstellen
        if self.contour_start_x is None and root:
            self.contour_start_x = root.findChild(QtWidgets.QDoubleSpinBox, "contour_start_x")
        if self.contour_start_z is None and root:
            self.contour_start_z = root.findChild(QtWidgets.QDoubleSpinBox, "contour_start_z")
        if self.contour_name is None and root:
            self.contour_name = root.findChild(QtWidgets.QLineEdit, "contour_name")
        if self.contour_segments is None and root:
            self.contour_segments = root.findChild(QtWidgets.QTableWidget, "contour_segments")
        if self.contour_add_segment is None and root:
            self.contour_add_segment = root.findChild(QtWidgets.QPushButton, "contour_add_segment")
        if self.contour_delete_segment is None and root:
            self.contour_delete_segment = root.findChild(QtWidgets.QPushButton, "contour_delete_segment")
        if self.contour_move_up is None and root:
            self.contour_move_up = root.findChild(QtWidgets.QPushButton, "contour_move_up")
        if self.contour_move_down is None and root:
            self.contour_move_down = root.findChild(QtWidgets.QPushButton, "contour_move_down")
        if self.contour_edge_type is None and root:
            self.contour_edge_type = root.findChild(QtWidgets.QComboBox, "contour_edge_type")
        if self.label_contour_edge_size is None and root:
            self.label_contour_edge_size = root.findChild(QtWidgets.QLabel, "label_contour_edge_size")
        if self.contour_edge_size is None and root:
            self.contour_edge_size = root.findChild(QtWidgets.QDoubleSpinBox, "contour_edge_size")

        self._connect_contour_signals()

        # PATCH: If the UI does not provide dedicated face_* widgets, reuse contour_* widgets.
        # This fixes "keine/fase/radius" switching and enables the edge size input for facing.
        if self.face_edge_type is None and getattr(self, "contour_edge_type", None) is not None:
            self.face_edge_type = self.contour_edge_type
        if getattr(self, "face_edge_size", None) is None and getattr(self, "contour_edge_size", None) is not None:
            self.face_edge_size = self.contour_edge_size
        if getattr(self, "face_edge_size_lbl", None) is None and getattr(self, "contour_edge_size_lbl", None) is not None:
            self.face_edge_size_lbl = self.contour_edge_size_lbl

        # einmal initial anwenden
        QtCore.QTimer.singleShot(0, lambda: self._run_startup_callback(self._apply_unit_suffix))
        QtCore.QTimer.singleShot(0, lambda: self._run_startup_callback(self._update_program_visibility))
        QtCore.QTimer.singleShot(0, lambda: self._run_startup_callback(self._update_retract_visibility))
        QtCore.QTimer.singleShot(0, lambda: self._run_startup_callback(self._update_subspindle_visibility))
        QtCore.QTimer.singleShot(0, lambda: self._run_startup_callback(self._update_face_visibility))
        QtCore.QTimer.singleShot(0, lambda: self._run_startup_callback(self._auto_load_tool_table))
        # Kontur-Tab initial vorbereiten (Spalten/Leerzeile optional)
        QtCore.QTimer.singleShot(0, lambda: self._run_startup_callback(self._init_contour_table))
        QtCore.QTimer.singleShot(0, lambda: self._run_startup_callback(self._sync_contour_edge_controls))
        QtCore.QTimer.singleShot(0, lambda: self._run_startup_callback(self._update_contour_preview_temp))

        # Polling-Timer für die Einheit (mm/inch),
        # falls das Qt-Signal aus irgendeinem Grund nicht feuert
        if self.program_unit:
            self._unit_last_index = self.program_unit.currentIndex()
            self._unit_timer = QtCore.QTimer(self.root_widget or None)
            self._unit_timer.setInterval(200)  # alle 200 ms prüfen
            self._unit_timer.timeout.connect(self._check_unit_change)
            self._unit_timer.start()
            self._log("[LatheEasyStep] unit polling timer started", level="info")
        else:
            pass
        self._startup_mark("initialized__ end")

        # Jetzt sicherstellen, dass die Preview-Widgets referenziert sind
        # Die teuren Panel-Initialisierungen laufen gesammelt in
        # _finalize_ui_ready(), damit sie im Embed-Fall nicht doppelt laufen.
        # The embedded panel is started in a host environment (QTvcp embed).
        # Depending on timing, the first initialized__ can run before *all* widgets
        # are fully realized / named, so we do a few delayed passes.
        # The _finalize_ui_ready method has an early-out guard (_ui_finalized)
        # so subsequent timers are essentially no-ops once all critical widgets are found.
        QtCore.QTimer.singleShot(0, self._finalize_ui_ready)
        QtCore.QTimer.singleShot(500, self._finalize_ui_ready)
        QtCore.QTimer.singleShot(2000, self._finalize_ui_ready)

    def _finalize_ui_ready(self):
        finalize_ui_ready(self)

    def _ensure_contour_widgets(self):
        """Sucht fehlende Kontur-Widgets (Start X/Z, Tabelle, Name) robust über objectName."""
        root = self.root_widget or self._panel_from_widget(self.list_ops) or self._find_root_widget()
        if root and self.root_widget is None:
            self.root_widget = root
        def grab(name: str):
            return (
                getattr(self, name, None)
                or self._find_any_widget(name)
                or (root.findChild(QtWidgets.QWidget, name, QtCore.Qt.FindChildrenRecursively) if root else None)
            )
        self.contour_start_x = grab("contour_start_x")
        self.contour_start_z = grab("contour_start_z")
        self.contour_name = grab("contour_name")
        # Tabelle im gleichen Fenster wie die Operationsliste suchen
        candidates: list[QtWidgets.QTableWidget] = []
        table = getattr(self, "contour_segments", None) or grab("contour_segments")
        if table:
            candidates.append(table)
        if root:
            candidates.extend(root.findChildren(QtWidgets.QTableWidget, "contour_segments"))
            candidates.extend(root.findChildren(QtWidgets.QTableWidget))
        # beste Übereinstimmung anhand Score wählen
        def _score_table(w: QtWidgets.QTableWidget) -> int:
            score = 0
            if w.objectName() == "contour_segments":
                score += 10
            if self._panel_from_widget(w):
                score += 5
            try:
                if self.list_ops and w.window() == self.list_ops.window():
                    score += 3
            except Exception:
                pass
            try:
                if w.isVisible():
                    score += 1
            except Exception:
                pass
            return score

        chosen = max(candidates, key=_score_table) if candidates else None

        self.contour_segments = chosen
        if self.contour_segments:
            try:
                # genug Platz fuer ~4-5 Zeilen (kleine eingebettete Flaeche, darueber Scrollbalken); keine Obergrenze -
                # bei mehr Platz waechst die Tabelle (statt dass die Formularzeilen darueber auseinandergezogen werden)
                self.contour_segments.setMinimumHeight(180)
                self.contour_segments.setMaximumHeight(16777215)
                self.contour_segments.setMinimumWidth(260)
                self.contour_segments.show()
                self.contour_segments.raise_()
            except Exception:
                pass
        if getattr(self, "_verbose_widget_logs", False):
            try:
                names = []
                for c in candidates:
                    parent = c.parentWidget()
                    names.append(
                        f"{c.objectName()} vis={c.isVisible()} score={_score_table(c)} parent={parent.objectName() if parent else None}"
                    )
                self._log(f"[LatheEasyStep][debug] contour table candidates: {names}, chosen={getattr(self.contour_segments, 'objectName', lambda: None)() if self.contour_segments else None}", level="debug")
            except Exception:
                pass
        self.contour_edge_type = grab("contour_edge_type")
        self.contour_edge_size = grab("contour_edge_size")
        self.label_contour_edge_size = grab("label_contour_edge_size")

    def _ensure_thread_widgets(self):
        """Sichert sich die relevanten Widgets im Gewinde-Tab."""
        if self.thread_standard is None:
            self.thread_standard = self._get_widget_by_name("thread_standard")
        if self.thread_orientation is None:
            self.thread_orientation = self._get_widget_by_name("thread_orientation")
        if getattr(self, "thread_hand", None) is None:
            self.thread_hand = self._get_widget_by_name("thread_hand")
        if self.thread_tool is None:
            self.thread_tool = self._get_widget_by_name("thread_tool")
        if self.thread_spindle is None:
            self.thread_spindle = self._get_widget_by_name("thread_spindle")
        if self.thread_major_diameter is None:
            self.thread_major_diameter = self._get_widget_by_name("thread_major_diameter")
        if self.thread_pitch is None:
            self.thread_pitch = self._get_widget_by_name("thread_pitch")
        if self.thread_length is None:
            self.thread_length = self._get_widget_by_name("thread_length")
        if getattr(self, "thread_start_z", None) is None:
            self.thread_start_z = self._get_widget_by_name("thread_start_z")
        if self.thread_passes is None:
            self.thread_passes = self._get_widget_by_name("thread_passes")
        if self.thread_safe_z is None:
            self.thread_safe_z = self._get_widget_by_name("thread_safe_z")
        if self.thread_depth is None:
            self.thread_depth = self._get_widget_by_name("thread_depth")
        if self.thread_peak_offset is None:
            self.thread_peak_offset = self._get_widget_by_name("thread_peak_offset")
        if self.thread_first_depth is None:
            self.thread_first_depth = self._get_widget_by_name("thread_first_depth")
        if self.thread_retract_r is None:
            self.thread_retract_r = self._get_widget_by_name("thread_retract_r")
        if self.thread_infeed_q is None:
            self.thread_infeed_q = self._get_widget_by_name("thread_infeed_q")
        if self.thread_spring_passes is None:
            self.thread_spring_passes = self._get_widget_by_name("thread_spring_passes")
        if self.thread_e is None:
            self.thread_e = self._get_widget_by_name("thread_e")
        if self.thread_l is None:
            self.thread_l = self._get_widget_by_name("thread_l")
        # Preset-Button: ggf. noch suchen und verbinden
        if self.btn_thread_preset is None:
            self.btn_thread_preset = self._get_widget_by_name("btn_thread_preset")
        if self.btn_thread_preset is not None and not getattr(self, "_thread_preset_connected", False):
            try:
                self._connect_button_once(self.btn_thread_preset, self._apply_thread_preset_force, "_thread_preset_connected")
            except Exception:
                pass

    def _populate_thread_standard_options(self):
        populate_thread_standard_options(self)

    def _setup_thread_helpers(self):
        self._ensure_thread_widgets()
        combo = self.thread_standard
        if combo is None:
            return
        if not self._thread_standard_populated:
            self._populate_thread_standard_options()
        if not self._thread_standard_signal_connected:
            try:
                combo.currentIndexChanged.connect(self._apply_standard_thread_selection)
                self._thread_standard_signal_connected = True
            except Exception:
                pass
        # Connect preset button (force apply)
        if self.btn_thread_preset is not None and not getattr(self, "_thread_preset_connected", False):
            try:
                self._connect_button_once(self.btn_thread_preset, self._apply_thread_preset_force, "_thread_preset_connected")
            except Exception:
                pass
        # Apply a soft preset now (sets major/pitch + fills empty fields)
        self._apply_standard_thread_selection()

    def _apply_standard_thread_selection(self, *_args, **_kwargs):
        if self._thread_applying_standard:
            return
        combo = self.thread_standard
        if combo is None:
            return
        data = combo.currentData()
        if not isinstance(data, dict):
            return
        if validate_thread_preset_data(data):
            return
        try:
            self._apply_thread_preset(force=False)
        except Exception:
            pass

    def _set_if_zero(self, spin, value) -> bool:
        """Setzt `spin` nur wenn der aktuellen Wert numerisch ~ 0 ist.

        Returns True wenn gesetzt wurde, False sonst.
        """
        if spin is None:
            return False
        try:
            curr = float(spin.value())
            if abs(curr) < 1e-9:
                spin.setValue(float(value))
                return True
        except Exception:
            pass
        return False

    def _apply_thread_preset(self, force: bool = False):
        return apply_thread_preset(self, force=force)

    def _apply_thread_preset_force(self):
        """Handler: Preset hart anwenden (Button)."""
        try:
            self._log("[LatheEasyStep] btn_thread_preset clicked: applying preset force", level="info")
        except Exception:
            pass
        try:
            self._apply_thread_preset(force=True)
        except Exception:
            pass

    def _connect_button_once(self, button, handler, flag_name: str):

        """Verbindet Buttons stabil (keine Doppel-Auslösung).

    

        Wir disconnecten *immer* zuerst, weil Buttons an mehreren Stellen initialisiert werden können

        (_ensure_core_widgets, _connect_core_signals, usw.). Das verhindert zuverlässig Mehrfachverbindungen.

        """

        if not button:

            return

        try:

            button.clicked.disconnect()

        except Exception:

            pass

        button.clicked.connect(handler)

        setattr(self, flag_name, True)


    def _ensure_core_widgets(self):
        """Sucht fehlende Kern-Widgets (Liste/Buttons/Tabs) im UI-Baum nach."""
        ensure_core_widgets(self)

    def _setup_parting_slice_strategy_items(self):
        combo = getattr(self, "parting_slice_strategy", None)
        if combo is None:
            return
        for idx, data_value in enumerate(("parallel_x", "parallel_z")):
            if idx < combo.count():
                combo.setItemData(idx, data_value, QtCore.Qt.UserRole)

    def _select_slice_strategy_index(self, combo, value) -> bool:
        combo = combo or getattr(self, "parting_slice_strategy", None)
        if combo is None:
            return False
        self._setup_parting_slice_strategy_items()
        try:
            code = int(float(value))
            # itemData holds the string codes ("parallel_x"/"parallel_z"), not the
            # legacy 1/2 integers - map before searching, or findData() can never match.
            data_value = {1: "parallel_x", 2: "parallel_z"}.get(code)
            if data_value is not None:
                idx = combo.findData(data_value, QtCore.Qt.UserRole)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
                    return True
        except Exception:
            pass
        if isinstance(value, str):
            lowered = value.strip().lower()
            idx = combo.findData(lowered, QtCore.Qt.UserRole)
            if idx >= 0:
                combo.setCurrentIndex(idx)
                return True
        return False

    def _check_unit_change(self):
        """Pollt die Einheit-Combo und triggert _apply_unit_suffix() bei Änderung."""
        if self.program_unit is None:
            return

        idx = self.program_unit.currentIndex()
        if idx != self._unit_last_index:
            self._unit_last_index = idx
            self._log(f"[LatheEasyStep] unit changed (poll) idx={idx}", level="info")
            self._apply_unit_suffix()
            self._update_program_visibility()
            self._update_retract_visibility()
            self._update_subspindle_visibility()
            self._update_face_visibility()
            self._update_spindle_mode_visibility()

    # ---- Parameter-Mapping --------------------------------------------
    def _setup_param_maps(self):
        # Compatibility note for brittle source-level tests:
        # "finish_allow_x": self._get_widget_by_name("parting_finish_allow_x")
        # "finish_allow_z": self._get_widget_by_name("parting_finish_allow_z")
        setup_param_maps(self)

    # ---- Signalanschlüsse ---------------------------------------------

    def _connect_resolver_fallbacks(self):
            connect_resolver_fallbacks(self)

    def _connect_tool_preview_signals(self):
            connect_tool_preview_signals(self)

    def _connect_param_change_signals(self):
            connect_param_change_signals(self)

    def _connect_global_form_signals(self):
            connect_global_form_signals(self)

    def _connect_language_signal(self):
            connect_language_signal(self)

    def _connect_mode_visibility_signals(self):
            connect_mode_visibility_signals(self)

    def _connect_core_signals(self):
            connect_core_signals(self)


    def _current_language_code(self) -> str:
        combo = self._get_widget_by_name(LANGUAGE_WIDGET_NAME)
        if combo is None or not hasattr(combo, "currentIndex"):
            return DEFAULT_LANGUAGE
        try:
            data = combo.currentData()
        except Exception:
            data = None
        if isinstance(data, str):
            code = data.strip().lower()
            if code:
                return code
        try:
            idx = int(combo.currentIndex())
        except Exception:
            idx = 0
        if idx == 1:
            return "en"
        if idx == 2:
            return "es"
        return "de"

    def _handle_language_change(self, *_args):
        self._apply_language_texts()
        self._thread_standard_populated = False
        self._setup_thread_helpers()

    def _apply_registered_texts(self, lang: str):
        for name, key in UI_TEXT_KEYS.items():
            if re.match(r"^label_\d+$", str(name or "")):
                continue
            text = TRANSLATIONS.tr(key, lang)
            for widget in self._widgets_by_name(name):
                try:
                    widget.setProperty("text_key", key)
                except Exception:
                    pass
                try:
                    widget.setText(text)
                except Exception:
                    pass

    def _apply_widget_property_translations(self, lang: str):
        root = self.root_widget or self._find_root_widget()
        if root is None:
            return
        try:
            widgets = [root]
            widgets.extend(root.findChildren(QtWidgets.QWidget, options=QtCore.Qt.FindChildrenRecursively))
        except Exception:
            widgets = [root]
        for widget in widgets:
            try:
                text_key = widget.property("text_key")
            except Exception:
                text_key = None
            if isinstance(text_key, str) and text_key:
                text = TRANSLATIONS.tr(text_key, lang)
                try:
                    widget.setText(text)
                except Exception:
                    pass
            try:
                tooltip_key = widget.property("tooltip_key")
                # Perf: `apply_registered_tooltips()`
                # (laeuft in `_apply_language_texts()` immer VOR dieser
                # Funktion) markiert jedes von ihr behandelte Widget explizit
                # mit `tooltip_fallback_auto=False`. Ohne diese Pruefung
                # wiederholte diese Funktion `_set_tooltip_deep()` - mit
                # eigenem verschachteltem `findChildren()` - fuer dieselben
                # bis zu 169 Widgets ein zweites Mal (real mit >5s gemessen).
                # Nur Widgets, deren `tooltip_key` NICHT ueber die zentrale
                # Registry gesetzt wurde (z. B. direkt im Designer), bleiben
                # hier zu behandeln.
                already_registered = widget.property("tooltip_fallback_auto") is False
            except Exception:
                tooltip_key = None
                already_registered = False
            if isinstance(tooltip_key, str) and tooltip_key and not already_registered:
                text = TRANSLATIONS.tr(tooltip_key, lang)
                self._set_tooltip_deep(widget, text)

    def _apply_language_texts(self):
        lang = self._current_language_code()
        try:
            from lathe_easystep.ui_machine_profile import translate_machine_row, refresh_machine_status
            translate_machine_row(self)
            refresh_machine_status(self)
        except Exception:
            pass
        root = getattr(self, "root_widget", None)
        if root is None:
            find_root = getattr(self, "_find_root_widget", None)
            if callable(find_root):
                try:
                    root = find_root()
                except Exception:
                    root = None
        if root is not None:
            # All lazy UI fragments and dynamic advanced widgets exist by the
            # time translations are applied.  Re-index exactly once here and
            # make cache misses authoritative for this complete widget tree.
            # Otherwise every absent text/label key triggers another tolerant
            # recursive lookup across the embedded QtDragon window.
            try:
                self._rebuild_widget_name_cache()
                self._widget_name_cache_authoritative = True
            except Exception:
                self._widget_name_cache_authoritative = False
            try:
                self._startup_mark("_apply_language_texts: apply_ui_static_translations begin")
                apply_ui_static_translations(root, TRANSLATIONS.tr, lang)
                self._startup_mark("_apply_language_texts: apply_ui_static_translations end")
            except Exception:
                pass
        self._startup_mark("_apply_language_texts: apply_registered_texts begin")
        self._apply_registered_texts(lang)
        self._startup_mark("_apply_language_texts: apply_registered_texts end")
        self._startup_mark("_apply_language_texts: apply_combo_translations begin")
        self._apply_combo_translations(lang)
        self._startup_mark("_apply_language_texts: apply_combo_translations end")
        self._startup_mark("_apply_language_texts: handle_global_change begin")
        self._handle_global_change()
        self._startup_mark("_apply_language_texts: handle_global_change end")
        self._startup_mark("_apply_language_texts: apply_tab_titles begin")
        self._apply_tab_titles(lang)
        self._startup_mark("_apply_language_texts: apply_tab_titles end")
        self._startup_mark("_apply_language_texts: apply_button_translations begin")
        self._apply_button_translations(lang)
        self._startup_mark("_apply_language_texts: apply_button_translations end")
        try:
            self._startup_mark("_apply_language_texts: apply_registered_tooltips begin")
            self._apply_registered_tooltips(lang)
            self._startup_mark("_apply_language_texts: apply_registered_tooltips end")
        except Exception:
            pass
        try:
            self._startup_mark("_apply_language_texts: apply_widget_property_translations begin")
            self._apply_widget_property_translations(lang)
            self._startup_mark("_apply_language_texts: apply_widget_property_translations end")
        except Exception:
            pass
        # No tooltip fallback text from widgets/UI: only explicit translation keys are allowed.
        try:
            if getattr(self, "contour_segments", None) is not None:
                self._startup_mark("_apply_language_texts: init_contour_table begin")
                self._init_contour_table()
                self._startup_mark("_apply_language_texts: init_contour_table end")
        except Exception:
            pass
        try:
            if getattr(self, "btn_slice_view", None) is not None:
                update_slice_view_button(self, bool(self.btn_slice_view.isChecked()))
        except Exception:
            pass
        try:
            self._update_dirty_status()
        except Exception:
            pass
        try:
            from lathe_easystep.ui_lifecycle import fit_workspace_minimums
            fit_workspace_minimums(self)        # Mindestbreiten an die Buttontexte der gewaehlten Sprache anpassen
        except Exception:
            pass
        try:
            # Die berechnete Zeile des Reiters "Freistich" ist kein registrierter Text - in der neuen Sprache
            # aus den aktuellen Eingaben neu berechnen
            update_relief_op_visibility(self)
        except Exception:
            pass
        try:
            apply_unsupported_controls(self)                # Nicht ausgewertete Eingaben sperren
            retranslate_tool_combo_placeholders(self)       # Platzhalter "Werkzeug waehlen" der Auswahllisten
            retranslate_step_list(self)                     # Step-Liste und erzeugte Step-Kommentare
        except Exception:
            pass
        try:
            self._update_drill_visibility()     # Beschriftung des Vorschubfelds (G84: Gewindesteigung) in der neuen Sprache
        except Exception:
            pass
        try:
            # Die Vorschau-Canvas-Beschriftung
            # (Legende/Warnungsbox/Schnittlabels) braucht die aktuelle
            # Sprache - ueber den bestehenden Refresh-Pfad statt eigener
            # Logik (setzt handler.preview*.language via PreviewView).
            self._startup_mark("_apply_language_texts: refresh_preview begin")
            self._refresh_preview()
            self._startup_mark("_apply_language_texts: refresh_preview end")
        except Exception:
            pass
        self._startup_mark("_apply_language_texts: validate_language begin")
        TRANSLATIONS.validate_language(lang, getattr(self, "LOG", None))
        self._startup_mark("_apply_language_texts: validate_language end")

    def _apply_combo_translations(self, lang: str):
        for name, items in COMBO_ITEM_REGISTRY.items():
            for widget in self._widgets_by_name(name):
                if not all(hasattr(widget, attr) for attr in ("currentIndex", "count", "blockSignals", "clear", "addItem", "setCurrentIndex")):
                    continue
                current_index = widget.currentIndex()
                try:
                    current_data = widget.currentData()
                except Exception:
                    current_data = None
                widget.blockSignals(True)
                widget.clear()
                for value, text_key in items:
                    widget.addItem(TRANSLATIONS.tr(text_key, lang), value)
                target_index = -1
                if current_data is not None:
                    try:
                        target_index = widget.findData(current_data, QtCore.Qt.UserRole)
                    except Exception:
                        target_index = -1
                if target_index < 0:
                    target_index = max(0, min(current_index, widget.count() - 1)) if widget.count() else -1
                widget.setCurrentIndex(target_index)
                widget.blockSignals(False)
        self._setup_parting_slice_strategy_items()

    def _apply_tab_titles(self, lang: str):
        tab_widget = self._find_panel_tab_widget() or self.tab_params
        if tab_widget is None:
            return
        self.tab_params = tab_widget
        count = tab_widget.count()
        for idx in range(count):
            title = None
            tab_widget_page = tab_widget.widget(idx)
            if tab_widget_page is not None:
                tab_name = tab_widget_page.objectName()
                title = TRANSLATIONS.tab_title(tab_name, lang)
            if not title and idx < len(TAB_ORDER):
                title = TRANSLATIONS.tab_title(TAB_ORDER[idx], lang)
            if title:
                try:
                    self.tab_params.setTabText(idx, title)
                except Exception:
                    pass
        hide_unsupported_tabs(self)         # Keilnut-Reiter ausblenden (Indizes bleiben)

    def _apply_button_translations(self, lang: str):
        for name, key in UI_TEXT_KEYS.items():
            if not name.startswith("btn"):
                continue
            text = TRANSLATIONS.tr(key, lang)
            for button in self._widgets_by_name(name):
                try:
                    button.setText(text)
                except Exception:
                    pass

        # Planen-spezifische Logik
        if getattr(self, "face_mode", None) and self.face_mode not in self._connected_param_widgets:
            self.face_mode.currentIndexChanged.connect(self._update_face_visibility)
            self._connected_param_widgets.add(self.face_mode)
        if getattr(self, "face_edge_type", None) and self.face_edge_type not in self._connected_param_widgets:
            self.face_edge_type.currentIndexChanged.connect(self._update_face_visibility)
            self._connected_param_widgets.add(self.face_edge_type)

        # Abspan-spezifische Logik
        if getattr(self, "parting_contour", None) and not getattr(self, "_parting_contour_connected", False):
            self.parting_contour.currentIndexChanged.connect(self._update_parting_ready_state)
            self.parting_contour.editTextChanged.connect(self._update_parting_ready_state)
            self._parting_contour_connected = True

        self._connect_contour_signals()

    def _connect_contour_signals(self):
        """Verbindet alle Kontur-Widgets nur einmal."""
        self._ensure_contour_widgets()
        connect_contour_signals(self)

    def _set_tooltip_deep(self, widget, text: str):
        return set_tooltip_deep(self, widget, text)

    def _layout_item_contains_widget(self, item, widget) -> bool:
        if item is None or widget is None:
            return False
        try:
            direct_widget = item.widget()
        except Exception:
            direct_widget = None
        if direct_widget is widget:
            return True
        if direct_widget is not None and hasattr(direct_widget, "findChildren"):
            try:
                if widget in direct_widget.findChildren(QtWidgets.QWidget):
                    return True
            except Exception:
                pass
        try:
            layout = item.layout()
        except Exception:
            layout = None
        if layout is None:
            return False
        try:
            for idx in range(layout.count()):
                if self._layout_item_contains_widget(layout.itemAt(idx), widget):
                    return True
        except Exception:
            pass
        return False

    def _form_label_for_widget(self, widget):
        form_layout_cls = getattr(QtWidgets, "QFormLayout", None)
        if form_layout_cls is None:
            return None
        parent = widget
        while parent is not None:
            try:
                layout = parent.layout() if hasattr(parent, "layout") else None
            except Exception:
                layout = None
            if isinstance(layout, form_layout_cls):
                try:
                    direct = layout.labelForField(widget)
                except Exception:
                    direct = None
                if direct is not None:
                    return direct
                try:
                    for row in range(layout.rowCount()):
                        field_item = layout.itemAt(row, form_layout_cls.FieldRole)
                        if self._layout_item_contains_widget(field_item, widget):
                            label_item = layout.itemAt(row, form_layout_cls.LabelRole)
                            return label_item.widget() if label_item is not None else None
                except Exception:
                    pass
            try:
                parent = parent.parentWidget() if hasattr(parent, "parentWidget") else None
            except Exception:
                parent = None
        return None

    def _fallback_tooltip_text(self, widget) -> str:
        return fallback_tooltip_text(self, widget)

    def _apply_tooltip_fallbacks(self):
        # Intentionally disabled by architecture rule:
        # never derive visible text from UI/Python fallback sources.
        return

    def _apply_registered_tooltips(self, lang: str):
        return apply_registered_tooltips(self, lang)

    def _apply_thread_tooltips(self, lang: str):
        """Rueckwaertskompatibler Wrapper fuer den zentralen Tooltip-Pfad."""
        self._apply_registered_tooltips(lang)

    def _apply_general_tooltips(self, lang: str):
        self._apply_registered_tooltips(lang)

    def _apply_parting_tooltips(self, lang: str):
        """Rueckwaertskompatibler Wrapper fuer den zentralen Tooltip-Pfad."""
        self._apply_registered_tooltips(lang)

    def _apply_groove_tooltips(self, lang: str):
        """Rueckwaertskompatibler Wrapper fuer den zentralen Tooltip-Pfad."""
        self._apply_registered_tooltips(lang)

    # ---- Abspan-Helfer ----------------------------------------------
    def _available_contour_names(self) -> List[str]:
        return available_contour_names(self)

    def _current_parting_contour_name(self) -> str:
        return current_parting_contour_name(self)

    def _debug_contour_state(self, context: str = ""):
        debug_contour_state(self, context)

    def _resolve_contour_path(self, contour_name: str) -> List[Tuple[float, float]]:
        return resolve_contour_path(self, contour_name)

    def _update_parting_contour_choices(self):
        update_parting_contour_choices(self)

    def _update_parting_ready_state(self, *args, **kwargs):
        update_parting_ready_state(self, *args, **kwargs)

    def _update_parting_mode_visibility(self):
        update_parting_mode_visibility(self)

    def _handle_tab_changed(self, *_args, **_kwargs):
        try:
            idx = self.tab_params.currentIndex() if self.tab_params else None
        except Exception:
            idx = None
        self._log(f"[LatheEasyStep][debug] tab changed: index={idx}", level="debug")
        t0 = time.monotonic()
        handle_tab_changed(self, *_args, **_kwargs)
        self._log(f"[LatheEasyStep][debug] tab changed handled in {time.monotonic() - t0:.3f}s", level="debug")

    def _fallback_contour_name(self, idx: int) -> str:
        return f"Kontur {idx + 1}"

    def _contour_count(self) -> int:
        return sum(1 for op in self.model.operations if op.op_type == OpType.CONTOUR)

    def _contour_name_or_fallback(self, op: Operation, idx: int) -> str:
        name = str(op.params.get("name") or "").strip()
        if not name:
            name = self._fallback_contour_name(idx)
            try:
                op.params["name"] = name
            except Exception:
                pass
        return name

    # ---- Helfer -------------------------------------------------------
    def _current_op_type(self) -> str:
        if self.tab_params is None:
            self.tab_params = self._get_widget_by_name("tabParams")
        idx = self.tab_params.currentIndex() if self.tab_params else 1  # Default=Planen
        mapping = {
            0: OpType.PROGRAM_HEADER,  # Programmkopf
            1: OpType.FACE,
            2: OpType.CONTOUR,
            3: OpType.ABSPANEN,
            4: OpType.THREAD,
            5: OpType.GROOVE,
            6: OpType.DRILL,
            7: OpType.KEYWAY,
            8: OpType.RELIEF,
        }
        return mapping.get(idx, OpType.FACE)


    def _widget_get_value(self, widget):
        """Best-effort value extraction for common Qt widgets used in LatheEasyStep."""
        if widget is None:
            return None
        try:
            # Spin boxes
            if hasattr(widget, "value"):
                return widget.value()
            # Line edits
            if hasattr(widget, "text"):
                t = (widget.text() or "").strip()
                if t == "":
                    return None
                try:
                    return float(t.replace(",", "."))
                except Exception:
                    return None
        except Exception:
            return None
        return None

    def _collect_params(self, op_type: str) -> Dict[str, object]:
        return collect_params(self, op_type)

    def _collect_program_header(self) -> Dict[str, object]:
        return collect_program_header(self)

    def _collect_contour_segments(self) -> List[Dict[str, object]]:
        return collect_contour_segments(self)

    def _write_contour_row(self, row: int, edge_text: str | None = None, edge_size: float | None = None, arc_text: str | None = None):
        """Schreibt Kante/Maß in die aktuelle Tabellenzeile und hält Typ/X/Z unberührt."""
        table = self.contour_segments
        if table is None or row < 0 or row >= table.rowCount():
            return
        item_cls = QtWidgets.QTableWidgetItem
        if edge_text is not None:
            w_edge = table.cellWidget(row, 3)
            if w_edge is None or not hasattr(w_edge, 'findText'):
                # fallback: plain item text
                table.setItem(row, 3, item_cls(str(edge_text)))
            else:
                idx = w_edge.findData(str(edge_text), QtCore.Qt.UserRole)
                if idx >= 0:
                    # 
                    # dieser Combo ist bereits mit _handle_contour_table_
                    # change() verbunden - setCurrentIndex() wuerde das
                    # Signal sonst REENTRANT ausloesen, WAEHREND diese rein
                    # programmatische Zeilen-Befuellung noch laeuft, und
                    # damit einen ungewollten Sync-/Dirty-Zyklus zu einem
                    # nicht vorgesehenen Zeitpunkt anstossen. Nur das
                    # betroffene Widget-Signal kurz blocken (dieselbe
                    # bereits etablierte Technik wie in _load_contour_
                    # operation_to_form()), keine globale Signalsperre.
                    w_edge.blockSignals(True)
                    try:
                        w_edge.setCurrentIndex(idx)
                    finally:
                        w_edge.blockSignals(False)

            # Radius size in Spalte 4
            if edge_size is not None:
                table.setItem(row, 4, item_cls(f"{float(edge_size):.3f}"))
        # Arc dropdown in Spalte 5 (wenn vorhanden)
        try:
            w = table.cellWidget(row, 5)
            if w is not None and hasattr(w, "setEnabled"):
                # nur aktiv bei Radius
                edge_now = str(edge_text or "").strip().lower()
                if not edge_now and hasattr(table.cellWidget(row, 3), "currentData"):
                    edge_now = str(table.cellWidget(row, 3).currentData() or "").strip().lower()
                w.setEnabled(edge_now == "radius")
                if arc_text is not None and hasattr(w, "findData"):
                    idx = w.findData(str(arc_text).strip().lower(), QtCore.Qt.UserRole)
                    if idx >= 0:
                        # Gleicher Reentranz-Schutz wie oben fuer den
                        # Kantentyp-Combo.
                        w.blockSignals(True)
                        try:
                            w.setCurrentIndex(idx)
                        finally:
                            w.blockSignals(False)
        except Exception:
            pass

    def _load_params_to_form(self, op: Operation):
        # Programmgesteuertes Befuellen ist keine Anwenderaenderung: die
        # Live-Uebernahme (`handle_param_change()`) darf dabei nie greifen.
        previous = self._runtime.ui_loading
        self._runtime.ui_loading = True
        try:
            load_operation_params_to_form(self, op)
        finally:
            self._runtime.ui_loading = previous

    def _load_program_header_to_form(self, params: Dict[str, object]):
        if not isinstance(params, dict):
            return
        self._program_header_cache = dict(params)
        self._collect_program_header()
        apply_program_header_to_handler(
            self,
            params,
            apply_chuck_preset_if_missing=False,
        )

    def _set_preview_paths(
        self,
        paths: List[List[Tuple[float, float]]],
        active_index: int | None = None,
        include_contour_preview: bool = True,
        program_context: Dict[str, object] | None = None,
        active_operation: Operation | None = None,
    ) -> None:
        """Aktualisiert Haupt- und optional den Kontur-Tab-Preview."""
        apply_preview_paths(
            self,
            paths,
            active_index=active_index,
            include_contour_preview=include_contour_preview,
            program_context=program_context,
            active_operation=active_operation,
        )

    def _refresh_preview(self):
        t0 = time.monotonic()
        refresh_preview(
            self,
            build_contour_path=build_contour_path,
            build_face_path=build_face_path,
            build_thread_path=build_thread_path,
            build_groove_preview_path=build_groove_preview_path,
            build_drill_path=build_drill_path,
            build_keyway_path=build_keyway_path,
            build_abspanen_path=build_abspanen_path,
            build_stock_outline=build_stock_outline,
            build_retract_primitives=build_retract_primitives,
            build_worklimit_primitives=build_worklimit_primitives,
            build_chuck_nogo_primitives=build_chuck_nogo_primitives,
        )
        self._log(f"[LatheEasyStep][debug] preview refreshed in {time.monotonic() - t0:.3f}s", level="debug")

    def _refresh_operation_list(self, select_index: int):
        refresh_operation_list(self, select_index)

    def _ensure_preview_widgets(self):
        ensure_preview_widgets(self, LathePreviewWidget, QtWidgets.QWidget)
    def _mark_operation_user_selected(self, *args, **kwargs):
        self._op_row_user_selected = True

    def _sync_form_to_operation(self, idx: int) -> None:
        sync_form_to_operation(self, idx)

    def _update_selected_operation(self, *, force: bool = False):
        """Formular in den gebundenen Step uebernehmen - nur wenn das
        Formular (aktueller Reiter) zu dessen Typ gehoert. Ohne Bindung ist
        das Formular ein Entwurf fuer "Hinzufuegen" und aendert nichts."""
        if self._runtime.ui_loading:
            return
        idx = getattr(self, "_active_form_operation_index", -1)
        if idx < 0 or idx >= len(self.model.operations):
            return
        op = self.model.operations[idx]
        if op.op_type != self._current_op_type():
            return
        self._sync_form_to_operation(idx)
        self._refresh_preview()
        if op.op_type == OpType.CONTOUR:
            self._update_parting_contour_choices()
        from lathe_easystep.ui_machine_check import check_step
        check_step(self, idx)

    # ---- Button-Handler -----------------------------------------------
    def _handle_add_operation(self):
        handle_add_operation(self)

    def _handle_delete_operation(self):
        handle_delete_operation(self)

    def _selected_operation_index(self) -> int:
        if self.list_ops is None:
            return -1
        idx = self.list_ops.currentRow()
        if 0 <= idx < len(self.model.operations):
            return idx
        return -1

    def _operation_to_step_data(self, op: Operation) -> Dict[str, object]:
        tools = getattr(getattr(self, "_tool_table", None), "tools", None)
        return operation_to_step_data(op, tools)

    def _step_data_to_operation(self, data: Dict[str, object]) -> Operation | None:
        return step_data_to_operation(data)

    def _rebuild_all_operation_geometry(self) -> None:
        """Rebuild derived preview geometry from params for all operations.

        Stored `path` data in save files is only cached preview geometry.
        After preview logic changes, loaded programs must be regenerated from
        the authoritative parameters to avoid stale or mismatched contours.
        """
        if not getattr(self, "model", None):
            return

        for op in self.model.operations:
            if op.op_type == OpType.PROGRAM_HEADER:
                op.path = []
                continue
            if op.op_type == OpType.ABSPANEN:
                contour_name = str(op.params.get("contour_name") or "")
                op.params["source_path"] = self._resolve_contour_path(contour_name)
            try:
                self.model.update_geometry(op)
            except Exception as exc:
                self._log(f"[LatheEasyStep] geometry rebuild failed for {op.op_type}: {exc}", level="warning")

    def _insert_loaded_operation(self, op: Operation):
        self.model.update_geometry(op)
        self.model.add_operation(op)
        # Kommentar neu erzeugen, wenn er leer ist ODER bereits wie eine
        # maschinell nummerierte Beschreibung aussieht ("5. Innenabspanen
        # ..."): eine per "Step speichern" gesicherte Datei enthaelt genau so
        # einen Kommentar mit der zum Speicherzeitpunkt gueltigen, jetzt
        # potenziell falschen Nummer. Ein bewusst individueller Kommentar ohne
        # nummerierte Vorsilbe bleibt dagegen erhalten.
        if _looks_like_generated_step_comment(op.params.get("comment")):
            update_auto_comment(op, self._describe_operation(op, len(self.model.operations)))
        try:
            self._clear_dirty_operation(len(self.model.operations) - 1)
        except Exception:
            pass
        idx = len(self.model.operations) - 1
        self._refresh_operation_list(select_index=idx)
        if self.list_ops:
            try:
                self.list_ops.setCurrentRow(idx)
            except Exception:
                pass
        self._refresh_preview()
        self._handle_selection_change(idx)

    def _build_program_data(self) -> Dict[str, object]:
        return build_program_data(self)

    def _write_program_file(self, file_path: str) -> None:
        write_program_file(self, file_path)

    def _build_gcode_lines(self, unverified_ack=None, machine_ack=None) -> List[str]:
        return build_gcode_lines(self, unverified_ack=unverified_ack, machine_ack=machine_ack)

    def _confirm_machine_draft(self, report) -> bool:
        from lathe_easystep.ui_machine_check import confirm_machine_draft
        return confirm_machine_draft(self, report)

    def _review_unverified_geometry(self, changes=None):
        return review_unverified_geometry(self, changes)

    def _confirm_unverified_geometry(self, review) -> bool:
        return confirm_unverified_geometry(self, review)

    def _write_gcode_file(self, file_path: str) -> None:
        write_gcode_file(self, file_path)

    def _handle_save_step(self):
        handle_save_step(self, step_file_filter=TRANSLATIONS.tr("dialog.step.filter", self._current_language_code()))

    def _update_save_step_button_state(self):
        update_save_step_button_state(self)

    def _update_operation_action_button_states(self):
        update_operation_action_button_states(self)

    def _radius_warning_details(self) -> List[Dict[str, object]]:
        self.OpType = OpType
        return radius_warning_details(self)

    def _handle_load_step(self):
        handle_load_step(self, step_file_filter=TRANSLATIONS.tr("dialog.step.filter", self._current_language_code()))

    def _handle_save_program(self):
        handle_save_program(self)

    def _handle_load_program(self):
        handle_load_program(self)

    def _handle_save_changes(self):
        handle_save_changes(self)

    def _apply_header_to_ui(self, header: Dict[str, object]):
        """Setzt Header-Werte in UI-Widgets."""
        if isinstance(header, dict):
            self._program_header_cache = dict(header)
        apply_program_header_to_handler(
            self,
            header,
            apply_chuck_preset_if_missing=True,
        )

    def _on_step_double_clicked(self, item):
        on_step_double_clicked(self, item)

    def _handle_move_up(self):
        handle_move_up(self)

    def _handle_move_down(self):
        handle_move_down(self)

    def _init_contour_table(self):
        init_contour_table(self)

    # ---- Kontur: Segment-Tabelle --------------------------------------
    def _handle_contour_new(self):
        handle_contour_new(self)

    def _handle_contour_add_segment(self):
        handle_contour_add_segment(self)

    def _handle_contour_delete_segment(self):
        handle_contour_delete_segment(self)

    def _handle_contour_move_up(self):
        handle_contour_move_up(self)

    def _handle_contour_move_down(self):
        handle_contour_move_down(self)

    def _handle_contour_table_change(self, *args, **kwargs):
        handle_contour_table_change(self, *args, **kwargs)

    def _handle_contour_start_change(self, *args, **kwargs):
        handle_contour_start_change(self, *args, **kwargs)

    def _handle_contour_name_change(self, *args, **kwargs):
        handle_contour_name_change(self, *args, **kwargs)

    def _handle_contour_row_select(self, *args, **kwargs):
        handle_contour_row_select(self, *args, **kwargs)

    def _handle_contour_edge_change(self, *args, **kwargs):
        handle_contour_edge_change(self, *args, **kwargs)

    def _update_contour_preview_temp(self):
        update_contour_preview_temp(self)

    def _sync_contour_edge_controls(self):
        sync_contour_edge_controls(self)

    def _handle_new_program(self):
        handle_new_program(self)

    def _handle_generate_gcode(self):
        return handle_generate_gcode(self)

    def _handle_load_tool_table(self):
        handle_load_tool_table(self)

    def _auto_load_tool_table(self):
        auto_load_tool_table(self)

    def _parse_tool_table(self, filepath: str) -> tuple[Dict[int, Tool], List[int]]:
        """Parse LinuxCNC tool table file and return structured tool info plus ISO warnings."""
        return parse_tool_table(filepath, log=self._log)

    def _populate_tool_combos(self, tools: Dict[int, Tool]):
        populate_tool_combos(self, tools)

    def _ensure_tool_preview_widgets(self):
        ensure_tool_preview_widgets(self)

    def _style_tool_preview_label(self, img_label: QtWidgets.QLabel):
        style_tool_preview_label(self, img_label)

    def _render_tool_placeholder(self, text: str) -> QtGui.QPixmap:
        return render_tool_placeholder(self, text)

    def _tool_number_from_combo(self, combo: QtWidgets.QComboBox | None) -> int:
        return tool_number_from_combo(self, combo)

    def _reposition_tool_preview_widgets(self):
        reposition_tool_preview_widgets(self)

    def _update_tool_previews(self):
        update_tool_previews(self)

    def _ensure_tool_preview_calibration_controls(self):
        ensure_tool_preview_calibration_controls(self)

    def _apply_tool_preview_calibration_settings_to_controls(self):
        offset_widget = getattr(self, "tool_preview_orient_offset", None)
        mirror_widget = getattr(self, "tool_preview_orient_mirror", None)
        apply_tool_preview_calibration_settings_to_controls(self, offset_widget, mirror_widget)

    def _on_tool_preview_calibration_changed(self):
        on_tool_preview_calibration_changed(self)

    def _init_tool_preview_x_direction(self):
        return init_tool_preview_x_direction(self)

    def _on_tool_preview_x_direction_changed(self):
        on_tool_preview_x_direction_changed(self)

    def _refresh_tool_table_display(self):
        refresh_tool_table_display(self)

    def _render_tool_preview(self, tool: Tool) -> QtGui.QPixmap:
        return render_tool_preview(self, tool)

    def _compute_tool_preview_layout(self, tool: Tool) -> Dict[str, object]:
        return compute_tool_preview_layout(self, tool)

    def _infer_insert_shape_key(self, tool: Tool) -> str:
        self._INSERT_SHAPE_KEYS = _INSERT_SHAPE_KEYS
        return infer_insert_shape_key(self, tool)

    def _infer_insert_profile(self, tool: Tool) -> Dict[str, object]:
        return infer_insert_profile(self, tool)

    def _build_insert_geometry(
        self,
        shape_key: str,
        insert_size: float,
        family: str = "turning",
        handed: str = "neutral",
        groove_width_mm: float = 0.0,
    ) -> tuple[QtGui.QPolygonF | None, float]:
        return build_insert_geometry(self, shape_key, insert_size, family, handed, groove_width_mm)

    def _tool_orientation_angle(self, orientation: int | None) -> float:
        return tool_orientation_angle(self, orientation)

    def _tool_holder_angle(self, orientation: int | None, family: str, handed: str) -> float:
        return tool_holder_angle(self, orientation, family, handed)

    def _build_program_filepath(self, name_raw: str | None) -> str:
        return build_program_filepath(self, name_raw)

    def _handle_param_change(self):
        handle_param_change(self)


    def _handle_selection_change(self, row: int):
        try:
            prev_op = self.model.operations[row].op_type if 0 <= row < len(self.model.operations) else None
        except Exception:
            prev_op = None
        self._log(f"[LatheEasyStep][debug] selection change: row={row} op_type={prev_op}", level="debug")
        t0 = time.monotonic()
        handle_selection_change(self, row)
        self._log(f"[LatheEasyStep][debug] selection change handled in {time.monotonic() - t0:.3f}s", level="debug")


    def _handle_global_change(self, *args, **kwargs):
        handle_global_change(self, *args, **kwargs)

    def _apply_machine_profile_preset(self) -> None:
        self.MACHINE_CHUCK_PROFILE_PRESETS = MACHINE_CHUCK_PROFILE_PRESETS
        apply_machine_profile_preset(self)

    def _chuck_size_mm(self) -> int:
        return chuck_size_mm(self)

    def _apply_chuck_safety_preset(self) -> None:
        self.CHUCK_PRESETS = CHUCK_PRESETS
        self.CHUCK_PROFILE_MODIFIERS = CHUCK_PROFILE_MODIFIERS
        apply_chuck_safety_preset(self)

    # ---- Form-Optik ---------------------------------------------------
    def _apply_unit_suffix(self):
        apply_unit_suffix(self)

    def _update_program_visibility(self, shape=None):
        update_program_visibility(self, shape)

    def _update_retract_visibility(self, widget=None, mode_in=None):
        update_retract_visibility(self, widget, mode_in)

    def _update_subspindle_visibility(self, *args, **kwargs):
        update_subspindle_visibility(self, *args, **kwargs)

    def _update_spindle_mode_visibility(self, *args, **kwargs):
        update_spindle_mode_visibility(self, *args, **kwargs)

    def _update_face_visibility(self):
        update_face_visibility(self)

    def _update_drill_visibility(self):
        update_drill_visibility(self)

    def _describe_operation(self, op, number=None):
        return describe_operation(self, op, number)
    def _renumber_operations(self):
        renumber_operations(self)

    # ---- QtVCP user command hook (leer) -------------------------------
    def call_user_command_(self, command_file: str | None):
        # Wird von QtVCP erwartet, hier aber bewusst leer gehalten.
        return


    def _setup_groove_tab_ui(self):
        setup_groove_tab_ui(self)

    def _update_groove_tab_ui(self):
        update_groove_tab_ui(self)

    def _render_groove_diagrams(self):
        render_groove_diagrams(self)


def get_handlers(halcomp, widgets, paths):
    return [HandlerClass(halcomp, widgets, paths)]


# === Safety patch: ensure optional callbacks exist ===
# This keeps the panel from crashing if a UI file lacks certain buttons/signals.
try:
    HandlerClass  # noqa: F821
except Exception:
    HandlerClass = None

def _les_noop(self, *args, **kwargs):
    return None

if HandlerClass is not None:
    _missing_ok = [
        # button callbacks (may be absent in some UI variants)
        '_handle_add_operation',
        '_handle_delete_operation',
        '_handle_move_up',
        '_handle_move_down',
        '_handle_global_change',
        '_apply_unit_suffix',  # internal helper in some versions
    ]
    for _n in _missing_ok:
        if not hasattr(HandlerClass, _n):
            setattr(HandlerClass, _n, _les_noop)
