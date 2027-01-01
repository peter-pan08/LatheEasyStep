"""2D-Vorschau-Widget fuer die Drehbank-Kontur (Front-/Slice-Ansicht).

Rein darstellungsbezogen (Qt-Paint-Code, Koordinatentransformation); enthaelt
keine Programmlogik und ist daher unabhaengig vom Handler nutzbar. Als
promoted Widget in lathe_easystep.ui referenziert (siehe <customwidget>
<header>lathe_easystep_handler</header></customwidget> - der Handler
re-exportiert diese Klasse, damit uic.loadUi sie weiterhin ueber den
bestehenden Header findet).
"""

from __future__ import annotations

import logging
import os
from typing import Dict, List, Tuple

from qtpy import QtCore, QtGui, QtWidgets

from .model import Operation, OpType
from .translations import TRANSLATIONS
from .view_state import ViewState
from .preview_scene import (
    build_front_view_draw_plan,
    build_stock_section_plan,
    build_front_view_screen_plan,
    build_preview_draw_plan,
    primitive_strokes,
    stroke_bounding_rectangle,
)
from .preview_geometry import (
    build_keyway_front_polygons,
    apply_side_navigation,
    compute_side_viewport,
    circular_view_layout,
    front_operation_side,
    front_reference_diameter,
    front_slice_profile,
    FRONT_VIEW_FILL_COLORS,
    FRONT_VIEW_RING_STYLES,
    interp_x_at_z,
    interp_x_hits_at_z,
    legend_layout,
    legend_entries_for,
    offset_polygons_to_screen,
    point_cross_lines,
    preview_primitives_to_points,
    PREVIEW_CHROME_FILLS,
    PREVIEW_CHROME_STYLES,
    sample_preview_arc,
    PREVIEW_DRAW_STYLES,
    side_view_grid_layout,
    side_screen_to_view,
    side_grid_lines,
    side_view_to_screen,
    nearest_screen_point,
    screen_to_workpiece,
    snap_to_grid,
    side_points_to_screen,
    side_strokes_to_screen,
    STATUS_BOX_STYLE,
    status_message_layout,
    zoom_navigation_state,
)

_LOGGER = logging.getLogger(__name__)


class LathePreviewWidget(QtWidgets.QWidget):
    sliceChanged = QtCore.Signal(float)
    def __init__(self, parent=None):
        super().__init__(parent)
        self._view = ViewState()
        self.x_is_diameter = True  # X values are treated as radius for drawing but labeled as diameter
        self.paths: List[List[Tuple[float, float]]] = []
        self.primitives: List[List[dict]] = []
        self.preview_scene = None
        # Legend visibility & collision indication
        self._legend_click_rect = None

        self._collision_active = False
        self._blink_state = False
        self._blink_timer = QtCore.QTimer(self)
        self._blink_timer.setInterval(350)
        # Slice view support (side view + draggable Z-slice)
        self._slice_drag = False
        self._view_rect = None
        self._view_min_z = None
        self._view_max_z = None
        self._view_scale = None
        self._pan_drag = False
        self._pan_last_pos = None
        self.front_program: Dict[str, object] = {}
        self.front_operation: Operation | None = None
        self._blink_timer.timeout.connect(self._on_blink_timer)
        self.setMinimumHeight(200)
        self._base_span = 10.0  # Default 10x10 mm viewport
        self.setCursor(QtCore.Qt.OpenHandCursor)
        # Raster/Fang/Konturpunkt-Bearbeitung: reine Bedien-
        # einstellungen; Werkstueckkoordinaten entstehen nur aus einer
        # Benutzeraktion (Klick/Ziehen) ueber dieselbe Abbildung wie die
        # Geometrie (screen_to_workpiece).
        self.grid_enabled = False
        self.snap_enabled = False
        self.grid_step = 1.0
        self.edit_enabled = False
        self.edit_points_provider = None      # () -> [(X Durchmesser, Z), ...] oder []
        self.on_edit_add_point = None         # (x, z) -> None
        self.on_edit_move_point = None        # (index, x, z) -> None
        self.edit_active_check = None         # () -> bool
        self._edit_drag_index = None
        self._edit_drag_target = None
        self._cursor_world = None
        self._side_viewport = None
        try:
            self.setMouseTracking(True)
        except Exception:
            pass

    # ---- ViewState-Properties --------------------------------
    # Delegieren transparent an self._view, damit bestehende Lese-/
    # Schreibzugriffe (intern wie in Tests) unveraendert weiter funktionieren.
    @property
    def active_index(self) -> int | None:
        return self._view.active_index

    @active_index.setter
    def active_index(self, value: int | None) -> None:
        self._view.active_index = value

    @property
    def show_legend(self) -> bool:
        return self._view.show_legend

    @show_legend.setter
    def show_legend(self, value: bool) -> None:
        self._view.show_legend = value

    @property
    def _legend_collapsed(self) -> bool:
        return self._view.legend_collapsed

    @_legend_collapsed.setter
    def _legend_collapsed(self, value: bool) -> None:
        self._view.legend_collapsed = value

    @property
    def view_mode(self) -> str:
        return self._view.view_mode

    @view_mode.setter
    def view_mode(self, value: str) -> None:
        self._view.view_mode = value

    @property
    def slice_enabled(self) -> bool:
        return self._view.slice_enabled

    @slice_enabled.setter
    def slice_enabled(self, value: bool) -> None:
        self._view.slice_enabled = value

    @property
    def slice_z(self) -> float:
        return self._view.slice_z

    @slice_z.setter
    def slice_z(self, value: float) -> None:
        self._view.slice_z = value

    @property
    def language(self) -> str:
        return self._view.language

    @language.setter
    def language(self, value: str) -> None:
        self._view.language = value or "de"

    @property
    def _view_zoom(self) -> float:
        return self._view.zoom

    @_view_zoom.setter
    def _view_zoom(self, value: float) -> None:
        self._view.zoom = value

    @property
    def _view_pan(self) -> QtCore.QPointF:
        return QtCore.QPointF(self._view.pan_x, self._view.pan_y)

    @_view_pan.setter
    def _view_pan(self, value: QtCore.QPointF) -> None:
        self._view.pan_x = float(value.x())
        self._view.pan_y = float(value.y())

    @property
    def status_messages(self) -> List[str]:
        return self._view.status_messages

    @status_messages.setter
    def status_messages(self, value: List[str]) -> None:
        self._view.status_messages = value

    def reset_view(self) -> None:
        """Fit the model again without changing any machining geometry."""
        self._view_zoom = 1.0
        self._view_pan = QtCore.QPointF(0.0, 0.0)
        self.update()

    def _apply_side_navigation(self, viewport: Dict[str, float], rect: QtCore.QRect) -> Dict[str, float]:
        zoom = float(getattr(self, "_view_zoom", 1.0) or 1.0)
        pan = getattr(self, "_view_pan", QtCore.QPointF())
        center = rect.center()
        return apply_side_navigation(
            viewport,
            left=rect.left(),
            bottom=rect.bottom(),
            center=(center.x(), center.y()),
            zoom=zoom,
            pan=(pan.x(), pan.y()),
        )

    def _debug_slice(self, message: str) -> None:
        value = str(os.environ.get("LATHEEASYSTEP_DEBUG", "")).strip().lower()
        if value not in {"1", "true", "yes", "on", "debug"}:
            return
        try:
            print(f"[LatheEasyStep][debug] {message}")
        except (OSError, UnicodeError) as exc:
            # Nur Ausgabefehler abfangen (z. B. geschlossene Pipe/
            # Terminal, nicht kodierbare Zeichen) - ein reiner Debug-Print
            # ohne fachliche Logik, andere Ausnahmen sollen sichtbar bleiben.
            _LOGGER.debug("[LatheEasyStep] %s: print failed: %s", "_debug_slice", exc)

    def _x_to_display(self, x_val: float) -> float:
        """Map stored X values (diameter programming) to displayed X values (radius)."""
        try:
            x_num = float(x_val)
        except (TypeError, ValueError, OverflowError) as exc:
            _LOGGER.debug("[LatheEasyStep] %s: invalid numeric input: %s", "_x_to_display", exc)
            return 0.0
        return x_num * 0.5 if getattr(self, "x_is_diameter", False) else x_num

    def _display_x_to_label(self, x_display: float) -> float:
        """Map display-space X back to the user-facing axis label value."""
        try:
            x_num = float(x_display)
        except (TypeError, ValueError, OverflowError) as exc:
            _LOGGER.debug("[LatheEasyStep] %s: invalid numeric input: %s", "_display_x_to_label", exc)
            return 0.0
        return x_num * 2.0 if getattr(self, "x_is_diameter", False) else x_num


    def _on_blink_timer(self):
        # Blink when collision is active
        if not self._collision_active:
            if self._blink_state:
                self._blink_state = False
                self.update()
            return
        self._blink_state = not self._blink_state
        self.update()

    def set_collision(self, active: bool):
        self._collision_active = bool(active)
        if self._collision_active:
            if not self._blink_timer.isActive():
                self._blink_timer.start()
        else:
            if self._blink_timer.isActive():
                self._blink_timer.stop()
            self._blink_state = False
            self.update()

    def set_status_messages(self, messages):
        self.status_messages = [str(msg) for msg in (messages or []) if str(msg).strip()]
        self.update()

    def toggle_legend(self):
        # keep a small header visible, toggle between collapsed/expanded
        self._legend_collapsed = not getattr(self, "_legend_collapsed", False)
        self.update()

    def set_view_mode(self, mode: str):
        self.view_mode = mode
        self.update()

    def set_slice_enabled(self, enabled: bool):
        self.slice_enabled = bool(enabled)
        self._slice_drag = False
        self.update()

    def set_slice_z(self, z_val: float, emit: bool = False):
        try:
            z_val = float(z_val)
        except (TypeError, ValueError, OverflowError) as exc:
            _LOGGER.debug("[LatheEasyStep] %s: invalid numeric input: %s", "set_slice_z", exc)
            return
        old_z = float(getattr(self, "slice_z", 0.0) or 0.0)
        self.slice_z = z_val
        if abs(old_z - z_val) > 1e-9:
            self._debug_slice(
                f"preview slice_z updated: view_mode={getattr(self, 'view_mode', None)} "
                f"emit={emit} from={old_z:.6f} to={z_val:.6f}"
            )
        if emit:
            try:
                # Bewusst breit - emit() ruft synchron beliebigen
                # verbundenen Empfaengercode auf (Handler-Slots); dessen
                # Ausnahmeklassen liegen ausserhalb der Kontrolle dieser
                # Methode.
                self.sliceChanged.emit(self.slice_z)
            except Exception as exc:
                _LOGGER.debug("[LatheEasyStep] %s: unexpected exception suppressed: %s", "set_slice_z", exc)
                pass
            callback = getattr(self, "_slice_change_callback", None)
            if callable(callback):
                try:
                    # Bewusst breit - Fallback-Callback fuer
                    # denselben Zweck wie sliceChanged.emit() oben, ebenso
                    # beliebiger Fremdcode.
                    callback(self.slice_z)
                except Exception as exc:
                    _LOGGER.debug("[LatheEasyStep] %s: unexpected exception suppressed: %s", "set_slice_z", exc)
                    pass
        self.update()

    def _pixel_to_z(self, px: float):
        rect = getattr(self, "_view_rect", None)
        min_z = getattr(self, "_view_min_z", None)
        scale = getattr(self, "_view_scale", None)
        if rect is None or min_z is None or scale in (None, 0):
            return None
        # Dieselbe Umkehrabbildung wie Skala/Achskreuz (side_screen_to_view),
        # begrenzt auf den sichtbaren Bereich des Zeichenrechtecks.
        viewport = {"min_z": float(min_z), "min_x": 0.0, "scale": float(scale)}
        _, z = side_screen_to_view(px, rect.bottom(), viewport, left=rect.left(), bottom=rect.bottom())
        _, z_right = side_screen_to_view(rect.right(), rect.bottom(), viewport, left=rect.left(), bottom=rect.bottom())
        return max(float(min_z), min(z_right, z))

    def _set_slice_from_pos(self, pos: QtCore.QPoint):
        z = self._pixel_to_z(pos.x())
        if z is None:
            self._debug_slice("preview slice drag ignored: pixel position outside active view")
            return
        self.set_slice_z(z, emit=True)

    def _interp_x_at_z(self, path, z: float):
        return interp_x_at_z(path, z)

    def _interp_x_hits_at_z(self, path, z: float):
        return interp_x_hits_at_z(path, z)

    def _chrome_pen(self, key: str) -> QtGui.QPen:
        """Qt-Adaption fuer PREVIEW_CHROME_STYLES (preview_geometry.py)
        - Stil-Mapping bewusst lokal im Methodenkoerper (nicht Modulebene): der
        Stub-Qt-Testmodus faket QtCore.Qt als leeres Namespace-Objekt ohne
        SolidLine/DashLine/DashDotLine, siehe Begruendung bei den anderen
        lokalen Stil-Mappings in dieser Datei."""
        entry = PREVIEW_CHROME_STYLES[key]
        line_styles = {
            "solid": QtCore.Qt.SolidLine,
            "dash": QtCore.Qt.DashLine,
            "dashdot": QtCore.Qt.DashDotLine,
        }
        pen = QtGui.QPen(QtGui.QColor(*entry["color"]), entry["width"])
        pen.setStyle(line_styles[entry["style"]])
        return pen

    def _chrome_fill(self, key: str) -> QtGui.QColor:
        return QtGui.QColor(*PREVIEW_CHROME_FILLS[key])

    def _paint_slice_view(self, painter: QtGui.QPainter):
        painter.fillRect(self.rect(), QtCore.Qt.black)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)

        diam = None
        if self.paths:
            idx = self.active_index if self.active_index is not None else 0
            idx = max(0, min(idx, len(self.paths) - 1))
            path = self.paths[idx]
            if path and isinstance(path[0], (list, tuple)):
                diam = self._interp_x_at_z(path, self.slice_z)

        if diam is None:
            diam = 10.0

        r = self.rect().adjusted(20, 20, -20, -40)
        pan = getattr(self, "_view_pan", QtCore.QPointF())
        layout = circular_view_layout(
            float(diam), (r.left(), r.top(), r.right(), r.bottom()),
            zoom=float(getattr(self, "_view_zoom", 1.0) or 1.0),
            pan=(pan.x(), pan.y()), fit_factor=1.1,
        )
        cx, cy = layout["center"]
        pix_rad = layout["radius"]

        painter.setPen(self._chrome_pen("slice_view_circle"))
        painter.drawEllipse(QtCore.QPointF(cx, cy), pix_rad, pix_rad)

        painter.setPen(self._chrome_pen("slice_view_text"))
        slice_view_label = TRANSLATIONS.tr("runtime.preview.slice_view.label", self.language).format(
            z=f"{self.slice_z:.3f}"
        )
        painter.drawText(10, self.height() - 10, slice_view_label)

    def set_front_context(self, program: Dict[str, object] | None = None, operation: Operation | None = None):
        self.front_program = dict(program or {})
        self.front_operation = operation
        self.update()

    def _front_program_operations(self) -> List[Operation]:
        ops = getattr(self, "front_program", {}).get("__operations")
        if isinstance(ops, list):
            return [op for op in ops if isinstance(op, Operation)]
        op = getattr(self, "front_operation", None)
        return [op] if isinstance(op, Operation) else []

    def _front_operation_side(self, op: Operation) -> str | None:
        return front_operation_side(op)

    def _front_slice_profile(self) -> Dict[str, List[float] | float | None]:
        return front_slice_profile(
            front_program=getattr(self, "front_program", {}) or {},
            front_operations=self._front_program_operations(),
            paths=self.paths,
            active_index=self.active_index,
            slice_z=self.slice_z,
            to_points=self.primitives_to_points,
        )

    def _front_active_diameters(self) -> List[float]:
        profile = self._front_slice_profile()
        hits = profile.get("all_hits", [])
        return list(hits) if isinstance(hits, list) else []

    def _front_reference_diameter(self) -> float:
        return front_reference_diameter(
            front_program=getattr(self, "front_program", {}) or {},
            front_operations=self._front_program_operations(),
            to_points=self.primitives_to_points,
        )

    def _draw_stock_section(self, painter: QtGui.QPainter, center: QtCore.QPointF, scale: float, section: dict) -> None:
        """Querschnittspolygon des Rohteils (gefuellt; an abgedrehten Stellen auf den Kreis des Durchmessers begrenzt) und Beschriftung
        mit Rotations- und Vollmaterialdurchmesser. Keine eigene Geometrierechnung - alles aus `build_stock_section_plan`."""
        polygon = QtGui.QPolygonF([QtCore.QPointF(center.x() + x * scale, center.y() - y * scale) for x, y in section["polygon"]])
        path = QtGui.QPainterPath()
        path.addPolygon(polygon)
        path.closeSubpath()
        fill = section.get("fill_diameter")
        if fill:
            clip = QtGui.QPainterPath()
            radius = float(fill) * 0.5 * scale
            clip.addEllipse(center, radius, radius)
            path = path.intersected(clip)
        painter.save()
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QBrush(QtGui.QColor(*FRONT_VIEW_FILL_COLORS["end_contour_fill"])))
        painter.drawPath(path)
        entry = FRONT_VIEW_RING_STYLES["stock_section"]
        painter.setPen(QtGui.QPen(QtGui.QColor(*entry["color"]), entry["width"]))
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawPolygon(polygon)
        # Beschriftung nicht hier an feste Position zeichnen (lag auf "D final"); _paint_front_view stapelt alle Infozeilen
        self._front_section_label = TRANSLATIONS.tr(section["label_key"], self.language).format(**section["label_params"])
        painter.restore()

    def _draw_front_keyway_overlay(self, painter: QtGui.QPainter, center: QtCore.QPointF, scale: float):
        painter.save()
        painter.setPen(self._chrome_pen("front_keyway_line"))
        painter.setBrush(QtGui.QBrush(self._chrome_fill("front_keyway_fill")))
        polygons = []
        for op in self._front_program_operations():
            if op is None or getattr(op, "op_type", None) != OpType.KEYWAY:
                continue
            params = getattr(op, "params", {}) or {}
            polygons.extend(build_keyway_front_polygons(params, self.slice_z))
        for points in offset_polygons_to_screen(
            polygons, (center.x(), center.y()), scale
        ):
            painter.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(*point) for point in points]))
        painter.restore()

    def _paint_front_view(self, painter: QtGui.QPainter):
        painter.fillRect(self.rect(), QtCore.Qt.black)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)

        def _float(value: object, default: float = 0.0) -> float:
            try:
                if value is None:
                    return default
                return float(value)
            except (TypeError, ValueError, OverflowError) as exc:
                _LOGGER.debug("[LatheEasyStep] %s: invalid numeric input: %s", "_float", exc)
                return default

        prog = getattr(self, "front_program", {}) or {}
        stock_od = abs(_float(prog.get("xa"), 0.0))
        stock_id = abs(_float(prog.get("xi"), 0.0))
        profile = self._front_slice_profile()
        active_diams = [abs(d) for d in (profile.get("all_hits", []) if isinstance(profile.get("all_hits", []), list) else []) if abs(d) > 1e-6]
        outer_hits = [abs(d) for d in (profile.get("outer_hits", []) if isinstance(profile.get("outer_hits", []), list) else []) if abs(d) > 1e-6]
        inner_hits = [abs(d) for d in (profile.get("inner_hits", []) if isinstance(profile.get("inner_hits", []), list) else []) if abs(d) > 1e-6]
        outer_dia = abs(_float(profile.get("outer_fill"), 0.0))
        inner_dia = abs(_float(profile.get("inner_fill"), 0.0))

        max_diameter = max(self._front_reference_diameter(), 10.0)
        r = self.rect().adjusted(20, 20, -20, -36)
        pan = getattr(self, "_view_pan", QtCore.QPointF())
        layout = circular_view_layout(
            max_diameter, (r.left(), r.top(), r.right(), r.bottom()),
            zoom=float(getattr(self, "_view_zoom", 1.0) or 1.0),
            pan=(pan.x(), pan.y()),
        )
        center = QtCore.QPointF(*layout["center"])
        scale = float(layout["scale"])

        painter.setPen(self._chrome_pen("front_axes"))
        painter.drawLine(*(QtCore.QPointF(*point) for point in layout["horizontal_axis"]))
        painter.drawLine(*(QtCore.QPointF(*point) for point in layout["vertical_axis"]))

        # Nicht rotationssymmetrisches Rohteil - der Querschnitt ist das Polygon (nicht die Huellkreisflaeche)
        section = build_stock_section_plan(prog, outer_dia)
        unmachined = section is not None and outer_dia >= stock_od - 1e-3
        draw_plan = build_front_view_draw_plan(
            stock_od=stock_od,
            stock_id=stock_id,
            stock_full_diameter=section["d_full"] if section else 0.0,
            outer_fill_diameter=0.0 if unmachined else outer_dia,
            inner_fill_diameter=inner_dia,
            outer_hits=outer_hits,
            inner_hits=inner_hits,
            active_diameters=active_diams,
        )
        # Farben/Breiten/Stile kommen aus dem reinen
        # Datenvertrag FRONT_VIEW_RING_STYLES (preview_geometry.py). Stil-
        # Mapping bewusst lokal (nicht Modulebene) - siehe Begruendung beim
        # Legende-Stil-Mapping weiter unten in dieser Datei.
        front_ring_line_styles = {
            "solid": QtCore.Qt.SolidLine,
            "dash": QtCore.Qt.DashLine,
            "dashdot": QtCore.Qt.DashDotLine,
        }
        ring_styles = {
            key: (
                QtGui.QColor(*entry["color"]),
                entry["width"],
                front_ring_line_styles[entry["style"]],
            )
            for key, entry in FRONT_VIEW_RING_STYLES.items()
        }

        screen_plan = build_front_view_screen_plan(
            draw_plan, center=(center.x(), center.y()), scale=scale
        )

        def draw_ring(circle) -> None:
            color, width, style = ring_styles[circle.style_key]
            painter.setPen(QtGui.QPen(color, width, style))
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.drawEllipse(QtCore.QPointF(*circle.center), circle.radius, circle.radius)

        for circle in screen_plan["stock"]:
            draw_ring(circle)

        end_contour = screen_plan["filled"]
        if end_contour:
            painter.save()
            painter.setPen(QtCore.Qt.NoPen)
            for circle in end_contour:
                painter.setBrush(
                    QtGui.QBrush(QtGui.QColor(*FRONT_VIEW_FILL_COLORS[circle.style_key]))
                )
                painter.drawEllipse(QtCore.QPointF(*circle.center), circle.radius, circle.radius)
            painter.restore()

        if section is not None:
            self._draw_stock_section(painter, center, scale, section)

        self._draw_front_keyway_overlay(painter, center, scale)

        for circle in screen_plan["rings"]:
            draw_ring(circle)

        painter.setPen(self._chrome_pen("front_info_text"))
        front_view_label = TRANSLATIONS.tr("runtime.preview.front_view.label", self.language).format(
            z=f"{self.slice_z:.3f}"
        )
        painter.drawText(10, self.height() - 10, front_view_label)
        info_lines = []
        section_label = getattr(self, "_front_section_label", None)
        if section is not None and section_label:
            info_lines.append(section_label)
        self._front_section_label = None
        if active_diams:
            info_lines.append(TRANSLATIONS.tr("runtime.preview.front_view.d_final", self.language).format(
                values=", ".join(f"{d:.3f}" for d in active_diams[:3])
            ))
        info_lines.append(TRANSLATIONS.tr("runtime.preview.front_view.d_max", self.language).format(
            value=f"{max_diameter:.3f}"
        ))
        # Infozeilen untereinander (kein Uebereinanderschreiben), bei schmaler Vorschau gekuerzt statt abgeschnitten
        metrics = painter.fontMetrics()
        line_height = max(14, metrics.height() + 2)
        available = max(40, self.width() - 20)
        for index, line in enumerate(info_lines):
            painter.drawText(10, 16 + index * line_height,
                             metrics.elidedText(line, QtCore.Qt.ElideRight, available))

    # ---- Raster / Fang / Konturpunkte ----------------------
    def _edit_active(self) -> bool:
        """Bearbeitung nur im Bearbeitungsmodus, in der Seitenansicht und wenn
        der Besitzer sie zulaesst (Kontur-Reiter)."""
        if not getattr(self, "edit_enabled", False) or getattr(self, "view_mode", "side") != "side":
            return False
        check = getattr(self, "edit_active_check", None)
        try:
            return bool(check()) if callable(check) else True
        except Exception:
            return False

    def _edit_points(self):
        provider = getattr(self, "edit_points_provider", None)
        if not callable(provider):
            return []
        try:
            return list(provider() or [])
        except Exception as exc:
            _LOGGER.debug("[LatheEasyStep] %s: unexpected exception suppressed: %s", "_edit_points", exc)
            return []

    def _workpiece_at(self, pos) -> Tuple[float, float] | None:
        """Mausposition -> Werkstueckkoordinate (X Durchmesser, Z) ueber die
        gemeinsame Umkehrabbildung des zuletzt gezeichneten Viewports; mit
        Fang auf die eingestellte Rasterweite."""
        viewport = getattr(self, "_side_viewport", None)
        rect = getattr(self, "_view_rect", None)
        if viewport is None or rect is None:
            return None
        x_value, z_value = screen_to_workpiece(float(pos.x()), float(pos.y()), viewport, left=rect.left(),
                                               bottom=rect.bottom(), x_is_diameter=self.x_is_diameter)
        if getattr(self, "snap_enabled", False):
            step = float(getattr(self, "grid_step", 0.0) or 0.0)
            x_value, z_value = snap_to_grid(x_value, step), snap_to_grid(z_value, step)
        return (x_value, z_value)

    def _paint_side_grid(self, painter, viewport, rect) -> None:
        try:
            grid = side_grid_lines(viewport, left=rect.left(), top=rect.top(), right=rect.right(),
                                   bottom=rect.bottom(), step=float(self.grid_step or 0.0),
                                   x_is_diameter=self.x_is_diameter)
            minor, major = self._chrome_pen("side_grid_minor"), self._chrome_pen("side_grid_major")
            for _value, line, is_major in grid["z"] + grid["x"]:
                painter.setPen(major if is_major else minor)
                painter.drawLine(QtCore.QPointF(*line[0]), QtCore.QPointF(*line[1]))
        except Exception as exc:
            _LOGGER.debug("[LatheEasyStep] %s: unexpected exception suppressed: %s", "_paint_side_grid", exc)

    def _paint_edit_overlay(self, painter, viewport, rect) -> None:
        try:
            pen = self._chrome_pen("side_edit_point")
            painter.setPen(pen)
            painter.setBrush(QtCore.Qt.NoBrush)
            points = self._edit_points()
            for index, (x_value, z_value) in enumerate(points):
                if index == getattr(self, "_edit_drag_index", None) and self._edit_drag_target is not None:
                    x_value, z_value = self._edit_drag_target
                px, py = side_view_to_screen(x_value, z_value, viewport, left=rect.left(), bottom=rect.bottom(),
                                             x_is_diameter=self.x_is_diameter)
                painter.drawRect(QtCore.QRectF(px - 4.0, py - 4.0, 8.0, 8.0))
            cursor = getattr(self, "_cursor_world", None)
            if cursor is not None:
                px, py = side_view_to_screen(cursor[0], cursor[1], viewport, left=rect.left(), bottom=rect.bottom(),
                                             x_is_diameter=self.x_is_diameter)
                painter.setPen(self._chrome_pen("side_edit_cursor"))
                for p1, p2 in point_cross_lines((px, py), 6.0):
                    painter.drawLine(QtCore.QLineF(QtCore.QPointF(*p1), QtCore.QPointF(*p2)))
                label = TRANSLATIONS.tr("runtime.preview.cursor_position", self.language).format(
                    x=f"{cursor[0]:.3f}", z=f"{cursor[1]:.3f}")
                # oben rechts - oben links liegt die Legende
                width = float(painter.fontMetrics().horizontalAdvance(label))
                painter.drawText(QtCore.QPointF(rect.right() - width - 4.0, rect.top() + 14.0), label)
        except Exception as exc:
            _LOGGER.debug("[LatheEasyStep] %s: unexpected exception suppressed: %s", "_paint_edit_overlay", exc)

    def _edit_press(self, event) -> bool:
        """Linke Taste im Bearbeitungsmodus: vorhandenen Punkt greifen oder
        neuen Punkt setzen. True = Ereignis verbraucht."""
        if not self._edit_active():
            return False
        if event.button() != QtCore.Qt.LeftButton:
            return False
        viewport, rect = getattr(self, "_side_viewport", None), getattr(self, "_view_rect", None)
        if viewport is None or rect is None or not rect.contains(event.pos()):
            return False
        points = self._edit_points()
        index = nearest_screen_point(points, float(event.pos().x()), float(event.pos().y()), viewport,
                                     left=rect.left(), bottom=rect.bottom(), x_is_diameter=self.x_is_diameter)
        if index is not None:
            self._edit_drag_index = index
            self._edit_drag_target = tuple(points[index])
            return True
        target = self._workpiece_at(event.pos())
        callback = getattr(self, "on_edit_add_point", None)
        if target is not None and callable(callback):
            callback(target[0], target[1])
            self.update()
        return True

    def mousePressEvent(self, event):  # type: ignore[override]
        # Click on legend to toggle
        rect = getattr(self, "_legend_click_rect", None)
        if rect and rect.contains(event.pos()):
            self.toggle_legend()
            event.accept()
            return

        if self._edit_press(event):
            event.accept()
            return

        # Drag slice line in side view
        if getattr(self, "slice_enabled", False) and getattr(self, "view_mode", "side") == "side":
            vrect = getattr(self, "_view_rect", None)
            if vrect is not None and vrect.contains(event.pos()) and event.button() == QtCore.Qt.LeftButton:
                self._slice_drag = True
                self._set_slice_from_pos(event.pos())
                event.accept()
                return

        if event.button() in (QtCore.Qt.LeftButton, QtCore.Qt.MiddleButton, QtCore.Qt.RightButton):
            self._pan_drag = True
            self._pan_last_pos = event.pos()
            self.setCursor(QtCore.Qt.ClosedHandCursor)
            event.accept()
            return

        super().mousePressEvent(event)


    def mouseMoveEvent(self, event):  # type: ignore[override]
        if self._edit_active():
            self._cursor_world = self._workpiece_at(event.pos())
            if getattr(self, "_edit_drag_index", None) is not None and self._cursor_world is not None:
                self._edit_drag_target = self._cursor_world
            self.update()
            if getattr(self, "_edit_drag_index", None) is not None:
                event.accept()
                return
        if getattr(self, "_slice_drag", False) and getattr(self, "slice_enabled", False) and getattr(self, "view_mode", "side") == "side":
            self._set_slice_from_pos(event.pos())
            event.accept()
            return
        if getattr(self, "_pan_drag", False) and self._pan_last_pos is not None:
            delta = event.pos() - self._pan_last_pos
            self._view_pan = self._view_pan + QtCore.QPointF(float(delta.x()), float(delta.y()))
            self._pan_last_pos = event.pos()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # type: ignore[override]
        if getattr(self, "_edit_drag_index", None) is not None:
            index, target = self._edit_drag_index, self._edit_drag_target
            self._edit_drag_index, self._edit_drag_target = None, None
            callback = getattr(self, "on_edit_move_point", None)
            if target is not None and callable(callback):
                callback(index, target[0], target[1])
            self.update()
            event.accept()
            return
        if getattr(self, "_slice_drag", False):
            self._slice_drag = False
            event.accept()
            return
        if getattr(self, "_pan_drag", False):
            self._pan_drag = False
            self._pan_last_pos = None
            self.setCursor(QtCore.Qt.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):  # type: ignore[override]
        delta = event.angleDelta().y()
        if not delta:
            super().wheelEvent(event)
            return
        old_zoom = float(getattr(self, "_view_zoom", 1.0) or 1.0)
        pos = event.pos()
        center = self.rect().center()
        pan = getattr(self, "_view_pan", QtCore.QPointF())
        new_zoom, new_pan = zoom_navigation_state(
            old_zoom,
            (pan.x(), pan.y()),
            (pos.x(), pos.y()),
            (center.x(), center.y()),
            float(delta) / 120.0,
        )
        self._view_pan = QtCore.QPointF(*new_pan)
        self._view_zoom = new_zoom
        self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event):  # type: ignore[override]
        if event.button() == QtCore.Qt.LeftButton:
            self.reset_view()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _sample_arc(self, p1, p2, c, ccw):
        return sample_preview_arc(p1, p2, c, ccw)

    def primitives_to_points(self, prims):
        return preview_primitives_to_points(prims)

    def set_paths(self, paths, active_index: int | None = None):
        # paths can be:
        #   - list of list-of-(x,z) points (legacy)
        #   - list of primitives [{type:line/arc,...}, ...] for a single path
        #   - list of list-of-primitives for multiple paths
        self.active_index = active_index

        # IMPORTANT:
        # We keep "primitive" paths (list of dicts) as-is so the paintEvent
        # can style them by role (e.g. stock / retract) and still draw them.
        norm_paths = []
        for entry in paths or []:
            if isinstance(entry, dict) and "type" in entry:
                # single primitive dict
                norm_paths.append([entry])
                continue

            if isinstance(entry, (list, tuple)):
                # list of primitives (dict) or list of points
                if entry and isinstance(entry[0], dict) and "type" in entry[0]:
                    norm_paths.append(list(entry))
                    continue

                pts = []
                for pt in entry:
                    if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                        try:
                            pts.append((float(pt[0]), float(pt[1])))
                        except (TypeError, ValueError, OverflowError) as exc:
                            _LOGGER.debug("[LatheEasyStep] %s: invalid point ignored: %s", "set_paths", exc)
                            continue
                if pts:
                    norm_paths.append(pts)

        self.paths = norm_paths
        self.update()

    def set_preview_scene(self, scene) -> None:
        """Retain semantic layers; path transfer remains separately compatible."""
        self.preview_scene = scene

    def set_primitives(self, primitives):
        """
        Kompatibilität: Einige Teile des Codes arbeiten mit 'primitives'
        (Linien/Arcs/Polylines). Dieses Widget zeichnet aber über 'paths'.
        Daher: primitives -> points -> set_paths().
        """
        self.primitives = primitives or []
        try:
            paths = self.primitives_to_points(self.primitives)
        except (TypeError, ValueError, IndexError) as exc:
            # preview_primitives_to_points() liest p1/p2/c aus
            # primitive-Dicts per tuple()/Indexzugriff und rechnet damit
            # (math.hypot) - fehlerhafte Primitives (falsche Laenge/Typ)
            # loesen TypeError/IndexError/ValueError aus, keine anderen
            # Ausnahmeklassen.
            _LOGGER.debug("[LatheEasyStep] %s: malformed primitives ignored: %s", "set_primitives", exc)
            paths = []
        self.set_paths(paths)

    def paintEvent(self, event):  # type: ignore[override]
        painter = QtGui.QPainter(self)
        if getattr(self, "view_mode", "side") == "slice":
            try:
                self._paint_slice_view(painter)
            except Exception as exc:
                # Bewusst breit, wie beim Seitenansicht-Zweig weiter
                # unten - ohne dieses Netz beendet PyQt5 den ganzen Prozess,
                # sobald _paint_slice_view() eine unbehandelte Ausnahme
                # wirft (empirisch bestaetigt), statt nur diesen einen Frame
                # auszulassen.
                _LOGGER.debug("[LatheEasyStep] %s: unexpected exception suppressed: %s", "paintEvent/slice", exc)
            finally:
                painter.end()
            return
        if getattr(self, "view_mode", "side") == "front":
            try:
                self._paint_front_view(painter)
            except Exception as exc:
                # Siehe Begruendung beim Schnittansicht-Zweig oben.
                _LOGGER.debug("[LatheEasyStep] %s: unexpected exception suppressed: %s", "paintEvent/front", exc)
            finally:
                painter.end()
            return
        self._legend_click_rect = None
        try:
            painter.fillRect(self.rect(), QtCore.Qt.black)
            margin = 30
            rect = self.rect().adjusted(margin, margin, -margin, -margin)
            viewport = compute_side_viewport(
                self.paths,
                rect.width(),
                rect.height(),
                x_is_diameter=self.x_is_diameter,
                base_span=self._base_span,
            )
            viewport = self._apply_side_navigation(viewport, rect)
            min_x, max_x = viewport["min_x"], viewport["max_x"]
            min_z, max_z = viewport["min_z"], viewport["max_z"]
            scale = viewport["scale"]

            # store mapping for interactive slice
            self._side_viewport = dict(viewport)
            self._view_rect = rect
            self._view_min_z = min_z
            self._view_max_z = max_z
            self._view_scale = scale

            grid = side_view_grid_layout(
                viewport,
                left=rect.left(), top=rect.top(), right=rect.right(), bottom=rect.bottom(),
                x_is_diameter=self.x_is_diameter,
                slice_z=(
                    float(getattr(self, "slice_z", 0.0))
                    if getattr(self, "slice_enabled", False)
                    and getattr(self, "view_mode", "side") == "side"
                    else None
                ),
            )

            # optional slice indicator (selected Z)
            if grid["slice"] is not None:
                try:
                    zline = float(getattr(self, "slice_z", 0.0))
                    line = grid["slice"]["line"]
                    p1, p2 = QtCore.QPointF(*line[0]), QtCore.QPointF(*line[1])
                    painter.setPen(self._chrome_pen("side_slice_line"))
                    painter.drawLine(p1, p2)
                    label = TRANSLATIONS.tr("runtime.preview.side_view.slice_label", self.language).format(
                        z=f"{zline:.3f}"
                    )
                    text_pos = QtCore.QPointF(*grid["slice"]["label_pos"])
                    # Beschriftung innerhalb des Widgets halten (am rechten Rand wurde sie abgeschnitten)
                    label_width = painter.fontMetrics().horizontalAdvance(label)
                    if text_pos.x() + label_width > self.width() - 4:
                        text_pos.setX(max(4.0, self.width() - 4 - label_width))
                    painter.setPen(self._chrome_pen("side_slice_label"))
                    painter.drawText(text_pos, label)
                except Exception as exc:
                    _LOGGER.debug("[LatheEasyStep] %s: unexpected exception suppressed: %s", "paintEvent", exc)
                    pass

            if getattr(self, "grid_enabled", False):
                self._paint_side_grid(painter, viewport, rect)

            # Achsen und Skala (außen: links/unten)
            painter.setPen(self._chrome_pen("side_axes"))
            axes = grid["axes"]
            x_axis, x_axis_end = (QtCore.QPointF(*point) for point in axes["x_line"])
            z_axis, z_axis_end = (QtCore.QPointF(*point) for point in axes["z_line"])
            painter.drawLine(z_axis, z_axis_end)  # Z-Achse horizontal
            painter.drawLine(x_axis, x_axis_end)  # X-Achse vertikal

            tick_pen = self._chrome_pen("side_tick")
            font_pen = self._chrome_pen("side_axis_label")
            painter.setFont(QtGui.QFont("Sans", 8))

            # Z-Ticks (horizontal unten/oben)
            for tick in grid["z_ticks"]:
                painter.setPen(tick_pen)
                painter.drawLine(QtCore.QLineF(*(coordinate for point in tick["mark_line"] for coordinate in point)))
                painter.setPen(font_pen)
                painter.drawText(QtCore.QPointF(*tick["label_pos"]), tick["text"])

            # X-Ticks (vertikal links/rechts)
            for tick in grid["x_ticks"]:
                painter.setPen(tick_pen)
                painter.drawLine(QtCore.QLineF(*(coordinate for point in tick["mark_line"] for coordinate in point)))
                painter.setPen(font_pen)
                painter.drawText(QtCore.QPointF(*tick["label_pos"]), tick["text"])

            # Achsbeschriftungen
            painter.setPen(font_pen)
            painter.drawText(QtCore.QPointF(*grid["z_label_pos"]), "Z")
            painter.drawText(QtCore.QPointF(*grid["x_label_pos"]), "X")
            # Farben/Breiten/Stile kommen jetzt aus dem reinen
            # Datenvertrag PREVIEW_DRAW_STYLES (preview_geometry.py).
            preview_line_styles = {
                "solid": QtCore.Qt.SolidLine,
                "dash": QtCore.Qt.DashLine,
                "dashdot": QtCore.Qt.DashDotLine,
            }
            styles = {
                key: (
                    QtGui.QColor(*entry["color"]),
                    entry["width"],
                    preview_line_styles[entry["style"]],
                )
                for key, entry in PREVIEW_DRAW_STYLES.items()
            }
            draw_plan = build_preview_draw_plan(
                self.paths, self.active_index, self.preview_scene
            )
            for item in draw_plan:
                idx, role = item.index, item.role
                path = self.paths[idx]
                color, width, style = styles[item.style_key]

                pen = QtGui.QPen(color, width)
                pen.setStyle(style)
                painter.setPen(pen)

                # Primitive mode (dict primitives from build_*_outline helpers)
                if isinstance(path[0], dict):
                    # Every primitive is a separate stroke. Joining the sampled
                    # points of disconnected primitives would invent diagonal
                    # machine moves that neither model nor G-code contains.
                    strokes = primitive_strokes(path, self._sample_arc)
                    if role == "chuck_nogo":
                        region = stroke_bounding_rectangle(strokes)
                        if region:
                            fill_poly = QtGui.QPolygonF([
                                QtCore.QPointF(*point) for point in side_points_to_screen(
                                    region, viewport, left=rect.left(), bottom=rect.bottom(),
                                    x_is_diameter=self.x_is_diameter,
                                )
                            ])
                            painter.save()
                            painter.setPen(QtCore.Qt.NoPen)
                            painter.setBrush(QtGui.QBrush(self._chrome_fill("side_chuck_nogo_fill")))
                            painter.drawPolygon(fill_poly)
                            painter.restore()
                    screen_strokes = side_strokes_to_screen(
                        strokes, viewport, left=rect.left(), bottom=rect.bottom(),
                        x_is_diameter=self.x_is_diameter,
                    )
                    for stroke in screen_strokes:
                        if len(stroke) >= 2:
                            painter.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(*point) for point in stroke]))
                        elif len(stroke) == 1:
                            for p1, p2 in point_cross_lines(stroke[0]):
                                painter.drawLine(QtCore.QLineF(QtCore.QPointF(*p1), QtCore.QPointF(*p2)))
                    continue
                points = side_points_to_screen(
                    path, viewport, left=rect.left(), bottom=rect.bottom(),
                    x_is_diameter=self.x_is_diameter,
                )
                painter.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(*point) for point in points]))

            if self._edit_active():
                self._paint_edit_overlay(painter, viewport, rect)

            legend_enabled = getattr(self, "show_legend", True)
            collapsed = getattr(self, "_legend_collapsed", False)

            if legend_enabled:
                # --- Legend: "Legende" header is always visible, click toggles details ---
                try:
                    # Label/Farbe/Stil kommen jetzt aus dem reinen
                    # Datenvertrag LEGEND_ENTRIES (preview_geometry.py) - hier
                    # nur noch die Qt-Adaption (QPen/QColor-Konstruktion).
                    # Line-Style-Mapping bewusst lokal (nicht Modulebene): der
                    # Stub-Qt-Testmodus faket QtCore.Qt als leeres Namespace-
                    # Objekt ohne SolidLine/DashLine/DashDotLine - ein
                    # Modulebenen-Dict wuerde den Import schon fuer Tests
                    # brechen, die `LathePreviewWidget` nur referenzieren,
                    # ohne paintEvent() je aufzurufen.
                    line_styles = {
                        "solid": QtCore.Qt.SolidLine,
                        "dash": QtCore.Qt.DashLine,
                        "dashdot": QtCore.Qt.DashDotLine,
                    }
                    legend_items = [
                        (
                            TRANSLATIONS.tr(entry["label_key"], self.language),
                            QtGui.QPen(
                                QtGui.QColor(*entry["color"]),
                                entry["width"],
                                line_styles[entry["style"]],
                            ),
                        )
                        for entry in legend_entries_for(getattr(self, "front_program", None))
                    ]

                    layout = legend_layout(len(legend_items), collapsed=collapsed)

                    painter.setPen(self._chrome_pen("legend_border"))
                    painter.setBrush(QtGui.QBrush(self._chrome_fill("legend_background")))
                    painter.drawRoundedRect(QtCore.QRectF(*layout["box_rect"]), 6, 6)

                    # Click target = header area (always present)
                    self._legend_click_rect = QtCore.QRectF(*layout["click_rect"])

                    painter.setPen(self._chrome_pen("legend_header_text"))
                    painter.setFont(QtGui.QFont("Sans", 8))
                    painter.drawText(
                        QtCore.QRectF(*layout["header_text_rect"]),
                        QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                        TRANSLATIONS.tr("runtime.preview.legend.header", self.language)
                    )

                    for (label, pen), row in zip(legend_items, layout["rows"]):
                        painter.setPen(pen)
                        painter.drawLine(QtCore.QPointF(*row["line"][0]), QtCore.QPointF(*row["line"][1]))
                        painter.setPen(self._chrome_pen("legend_row_text"))
                        painter.drawText(QtCore.QPointF(*row["label_pos"]), label)

                except Exception as exc:
                    _LOGGER.debug("[LatheEasyStep] %s: unexpected exception suppressed: %s", "paintEvent", exc)
                    self._legend_click_rect = None

            status_layout = status_message_layout(
                getattr(self, "status_messages", None), widget_width=self.width()
            )
            if status_layout is not None:
                try:
                    # Farben/Kopfzeile kommen aus dem reinen
                    # Datenvertrag STATUS_BOX_STYLE (preview_geometry.py).
                    painter.setPen(QtGui.QPen(QtGui.QColor(*STATUS_BOX_STYLE["border_color"]), 1))
                    painter.setBrush(QtGui.QBrush(QtGui.QColor(*STATUS_BOX_STYLE["fill_color"])))
                    painter.drawRoundedRect(QtCore.QRectF(*status_layout["box_rect"]), 6, 6)
                    painter.setPen(QtGui.QPen(QtGui.QColor(*STATUS_BOX_STYLE["text_color"]), 1))
                    status_header = TRANSLATIONS.tr(STATUS_BOX_STYLE["header_key"], self.language)
                    painter.drawText(QtCore.QPointF(*status_layout["header_pos"]), status_header)
                    for msg, pos in zip(status_layout["messages"], status_layout["line_positions"]):
                        painter.drawText(QtCore.QPointF(*pos), f"- {msg}")
                except Exception as exc:
                    _LOGGER.debug("[LatheEasyStep] %s: unexpected exception suppressed: %s", "paintEvent", exc)
                    pass

        except Exception as exc:
            _LOGGER.debug("[LatheEasyStep] %s: unexpected exception suppressed: %s", "paintEvent", exc)
            self._legend_click_rect = None
        finally:
            painter.end()
