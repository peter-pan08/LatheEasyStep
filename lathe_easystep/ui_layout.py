"""Betriebsartabhaengige Fensteraufteilung (Standalone bevorzugt, eingebettet unveraendert bedienbar).

Eine Codebasis, ein Widgetbaum: dieses Modul veraendert nur Anordnung, Groessenverhaeltnisse und Standardwerte des vorhandenen
Baums (`workspaceSplitter`, `previewParamsSplitter`, Reiterseiten, Schrittliste) - keine zweite Oberflaeche.

* **Aufteilung** (`stacked`: Schrittliste | Vorschau ueber Formular; `wide`: Schrittliste | Vorschau | Formular): nur im Standalone-Betrieb
  und nur bei genug Fensterbreite (`WIDE_MIN_WIDTH`) wird die Vorschau neben das Formular gelegt und bekommt damit die ganze Hoehe.
  Eingebettet bleibt es bei der bisherigen Anordnung mit Scrollbereichen (ca. 640 x 350 bedienbar).
* **Standardgroessen** werden aus der tatsaechlichen Flaeche berechnet (keine festen Pixel fuer 1920 x 1080) und erst gespeichert, wenn der
  Anwender einen Trenner bewegt. Gespeichert wird als Anteil (Verhaeltnis), nicht als Pixelwert; beim Wiederherstellen wird auf die aktuelle
  Flaeche umgerechnet und durch die Mindestgroessen begrenzt.
* **Fensterposition/-groesse** (nur Standalone) werden gemerkt und beim Start auf den verfuegbaren Bildschirm begrenzt (geaenderte Aufloesung,
  abgesteckter Monitor).
* **Formulare**: Reiterseiten werden oben ausgerichtet (kein gleichmaessiges Aufspreizen der Zeilen auf die Hoehe der hoechsten Seite); nur die
  aktuelle Seite bestimmt die Hoehe des Reiterbereichs.
* **Schrittliste**: gekuerzter Text mit vollstaendigem Tooltip, keine horizontale Scrollleiste.
"""
from __future__ import annotations

import os
from typing import Optional, Sequence

from qtpy import QtCore, QtWidgets

WIDE_MIN_WIDTH = 1500                     # ab dieser Fensterbreite (Standalone) steht die Vorschau neben dem Formular
STEP_LIST_FRACTION = 0.18
STEP_LIST_LIMITS = (330, 470)             # Schrittliste: Mindest-/Hoechstbreite des Standardwerts
FORM_WIDE_FRACTION = 0.42
FORM_WIDE_LIMITS = (600, 860)
WIDE_PREVIEW_FRACTION = 0.56             # Anteil der Vorschau an der linken Spalte (breite Anordnung)
PREVIEW_STACKED_FRACTION = 0.42           # Anteil der Vorschau in der gestapelten Anordnung (Standard, ab 600 px Hoehe)
PREVIEW_STACKED_MIN = 180                 # bisheriger Standardwert (kleine eingebettete Flaeche)
MIN_WINDOW = (640, 480)

_SETTINGS_PREFIX = "LatheEasyStep/Layout/"
_WINDOW_KEY = "LatheEasyStep/Window/Geometry"


# --------------------------------------------------------------------------- Betriebsart


def is_standalone(handler) -> bool:
    """Gleiche Erkennung wie das Maschinenprofil (`INI_FILE_NAME`), mit Testuebersteuerung `handler._layout_mode_override`."""
    forced = getattr(handler, "_layout_mode_override", None)
    if forced in ("standalone", "embedded"):
        return forced == "standalone"
    try:
        from .ui_machine_profile import machine_mode
        return machine_mode(handler) == "standalone"
    except Exception:
        return not bool((os.environ.get("INI_FILE_NAME") or "").strip())


# --------------------------------------------------------------------------- Einstellungen


def _settings() -> Optional[QtCore.QSettings]:
    try:
        return QtCore.QSettings()
    except Exception:
        return None


def parse_ratios(raw, count: int) -> Optional[list]:
    """`a:b:c` (Anteile) -> Liste positiver Zahlen, sonst `None`. Defekte/fremde Werte werden verworfen, nie angewendet."""
    if not raw:
        return None
    try:
        values = [float(part) for part in str(raw).split(":")]
    except (TypeError, ValueError):
        return None
    if len(values) != count or any(not (v > 0) or v != v or v == float("inf") for v in values):
        return None
    return values


def sizes_from_ratios(ratios: Sequence[float], total: int, minimums: Sequence[int]) -> list:
    """Verteilt `total` Pixel nach `ratios`, ohne eine Mindestgroesse zu unterschreiten (Summe bleibt `total`, soweit moeglich)."""
    total = max(int(total), sum(minimums))
    weight = sum(ratios)
    sizes = [max(minimum, int(round(total * r / weight))) for r, minimum in zip(ratios, minimums)]
    excess = sum(sizes) - total
    # Ueberschuss von den Teilen abziehen, die ueber ihrem Minimum liegen (groesster zuerst)
    while excess > 0:
        index = max(range(len(sizes)), key=lambda i: sizes[i] - minimums[i])
        room = sizes[index] - minimums[index]
        if room <= 0:
            break
        cut = min(room, excess)
        sizes[index] -= cut
        excess -= cut
    return sizes


def _save_ratios(splitter, key: str) -> None:
    settings = _settings()
    sizes = splitter.sizes()
    if settings is None or len(sizes) < 1 or sum(sizes) <= 0 or any(s <= 0 for s in sizes):
        return
    try:
        settings.setValue(_SETTINGS_PREFIX + key, ":".join(f"{s / sum(sizes):.4f}" for s in sizes))
    except Exception:
        pass


def _saved_ratios(key: str, count: int):
    settings = _settings()
    if settings is None:
        return None
    try:
        return parse_ratios(settings.value(_SETTINGS_PREFIX + key, "", type=str), count)
    except Exception:
        return None


# --------------------------------------------------------------------------- Bausteine des Arbeitsbereichs


class _Parts:
    """Die fuer die Aufteilung relevanten Widgets des bereits aufgebauten Baums (None, solange etwas fehlt)."""

    def __init__(self, root):
        find = lambda cls, name: root.findChild(cls, name, QtCore.Qt.FindChildrenRecursively)   # noqa: E731
        self.root = root
        self.workspace = find(QtWidgets.QSplitter, "workspaceSplitter")
        self.inner = find(QtWidgets.QSplitter, "previewParamsSplitter")
        self.step_panel = find(QtWidgets.QWidget, "stepListPanel")
        self.right_panel = find(QtWidgets.QWidget, "rightWorkspacePanel")
        self.preview_container = find(QtWidgets.QWidget, "previewDockContainer")
        self.params_scroll = find(QtWidgets.QScrollArea, "scrollParams")
        self.outer_scroll = find(QtWidgets.QScrollArea, "workspaceScrollArea")

    @property
    def complete(self) -> bool:
        return all(part is not None for part in (self.workspace, self.inner, self.step_panel, self.right_panel,
                                                  self.preview_container, self.params_scroll))


LEFT_COLUMN_NAME = "leftColumnSplitter"


def _mode_of(parts: _Parts) -> str:
    parent = parts.preview_container.parentWidget()
    return "wide" if parent is not None and parent.objectName() == LEFT_COLUMN_NAME else "stacked"


def _left_column(handler, parts: _Parts):
    """Senkrechter Trenner der breiten Anordnung: oben Vorschau (Werkstueck ist laenglich -> braucht Breite), darunter die Schrittliste."""
    left = getattr(handler, "_left_column", None)
    if left is None:
        left = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        left.setObjectName(LEFT_COLUMN_NAME)
        left.setChildrenCollapsible(False)
        left.setHandleWidth(parts.workspace.handleWidth())
        handler._left_column = left

        def persist(*_args):
            if not getattr(handler, "_layout_applying", False):
                _save_ratios(left, "wide/left")
        left.splitterMoved.connect(persist)
    return left


def _preview_row_direction(parts: _Parts, wide: bool) -> None:
    """Vorschau und Schnittansicht: nebeneinander (flache Flaeche), in der breiten Anordnung untereinander (hohe Flaeche)."""
    layout = parts.preview_container.layout()
    if layout is None:
        return
    preview = parts.root.findChild(QtWidgets.QWidget, "previewWidget", QtCore.Qt.FindChildrenRecursively)
    for index in range(layout.count()):
        item = layout.itemAt(index).layout()
        if isinstance(item, QtWidgets.QBoxLayout) and preview is not None and item.indexOf(preview) >= 0:
            item.setDirection(QtWidgets.QBoxLayout.LeftToRight)


def set_layout_mode(handler, mode: str) -> None:
    """Schaltet zwischen `stacked` und `wide` um (Widgets werden nur umgehaengt, nicht neu erzeugt)."""
    parts = _Parts(getattr(handler, "root_widget", None) or handler._find_root_widget())
    if not parts.complete or mode not in ("stacked", "wide") or _mode_of(parts) == mode:
        return
    workspace, inner, container = parts.workspace, parts.inner, parts.preview_container
    if mode == "wide":
        left = _left_column(handler, parts)
        container.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        left.addWidget(container)
        left.addWidget(parts.step_panel)
        workspace.insertWidget(0, left)
        left.show()
        parts.params_scroll.setMinimumHeight(0)
        inner.setChildrenCollapsible(False)
    else:
        left = getattr(handler, "_left_column", None)
        container.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Maximum)
        inner.insertWidget(0, container)
        workspace.insertWidget(0, parts.step_panel)
        if left is not None:
            left.hide()
            left.setParent(None)
        params = parts.params_scroll
        params.setMinimumHeight(params.fontMetrics().lineSpacing() * 14)
    container.show()
    _preview_row_direction(parts, mode == "wide")
    handler._layout_mode = mode
    _apply_sizes(handler, parts, mode)


def _apply_sizes(handler, parts: _Parts, mode: str) -> None:
    """Standardgroessen bzw. gespeicherte Anteile der Anordnung auf die aktuelle Flaeche anwenden."""
    handler._layout_applying = True
    try:
        workspace, inner = parts.workspace, parts.inner
        total_w = max(workspace.width(), workspace.size().width())
        step_min, right_min = parts.step_panel.minimumWidth(), parts.right_panel.minimumWidth()
        if mode == "wide":
            left = getattr(handler, "_left_column", None)
            left_min = max(step_min, 520)
            saved = _saved_ratios("wide/workspace", 2)
            if saved:
                workspace.setSizes(sizes_from_ratios(saved, total_w, (left_min, max(right_min, FORM_WIDE_LIMITS[0] - 140))))
            else:
                form = int(min(max(total_w * FORM_WIDE_FRACTION, FORM_WIDE_LIMITS[0]), FORM_WIDE_LIMITS[1]))
                workspace.setSizes([max(left_min, total_w - form), form])
            if left is not None:
                total_h = max(left.height(), 1)
                saved_left = _saved_ratios("wide/left", 2)
                if saved_left:
                    left.setSizes(sizes_from_ratios(saved_left, total_h, (220, 160)))
                else:
                    left.setSizes([int(total_h * WIDE_PREVIEW_FRACTION), total_h - int(total_h * WIDE_PREVIEW_FRACTION)])
            inner.setSizes([max(inner.height(), 1)])
        else:
            saved = _saved_ratios("stacked/workspace", 2)
            if saved:
                workspace.setSizes(sizes_from_ratios(saved, total_w, (step_min, right_min)))
            else:
                step = int(min(max(total_w * STEP_LIST_FRACTION, STEP_LIST_LIMITS[0]), STEP_LIST_LIMITS[1])) if total_w >= 1000 else step_min
                workspace.setSizes([step, max(right_min, total_w - step)])
            total_h = inner.height()
            params_min = max(parts.params_scroll.minimumHeight(), 100)
            saved_inner = _saved_ratios("stacked/inner", 2)
            if saved_inner:
                inner.setSizes(sizes_from_ratios(saved_inner, total_h, (140, params_min)))
            elif total_h >= 600:
                preview = int(max(PREVIEW_STACKED_MIN, total_h * PREVIEW_STACKED_FRACTION))
                inner.setSizes([preview, max(params_min, total_h - preview)])
            else:
                preview = int(max(PREVIEW_STACKED_MIN, total_h * 0.36))
                inner.setSizes([preview, max(params_min, total_h - preview)])
    finally:
        handler._layout_applying = False


class _LayoutAdvisor(QtCore.QObject):
    """Beobachtet die Groesse des Arbeitsbereichs: waehlt die Anordnung und wendet beim ersten Mal die Standardgroessen an."""

    def __init__(self, handler, parts: _Parts):
        super().__init__(parts.workspace)
        self.handler, self.parts = handler, parts
        self._initial_done = False
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.evaluate)
        parts.workspace.installEventFilter(self)

    def eventFilter(self, obj, event):
        parts = getattr(self, "parts", None)          # beim Abbau kann das Python-Objekt schon teilweise entfernt sein
        if parts is not None and obj is parts.workspace and event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self._timer.start()
        return False

    def evaluate(self) -> None:
        handler, parts = self.handler, self.parts
        if not parts.workspace.isVisible() and parts.workspace.width() < 50:
            return
        wanted = "stacked"
        if is_standalone(handler) and self._window_width() >= WIDE_MIN_WIDTH:
            wanted = "wide"
        current = _mode_of(parts)
        if wanted != current:
            set_layout_mode(handler, wanted)
            self._initial_done = True
        elif not self._initial_done:
            self._initial_done = True
            _apply_sizes(handler, parts, current)

    def _window_width(self) -> int:
        override = getattr(self.handler, "_layout_width_override", None)
        if override is not None:
            return int(override)
        return self.parts.workspace.width() + (self.parts.outer_scroll.verticalScrollBar().width() if self.parts.outer_scroll else 0)


def _connect_persistence(handler, parts: _Parts) -> None:
    def persist(splitter, key_suffix):
        def handler_(*_args):
            if getattr(handler, "_layout_applying", False):
                return
            _save_ratios(splitter, f"{getattr(handler, '_layout_mode', 'stacked')}/{key_suffix}")
        return handler_

    parts.workspace.splitterMoved.connect(persist(parts.workspace, "workspace"))
    parts.inner.splitterMoved.connect(persist(parts.inner, "inner"))


# --------------------------------------------------------------------------- Formulare und Schrittliste


_PAGE_NAMES = ("tabProgram", "tabFace", "tabContour", "tabParting", "tabThread", "tabGroove", "tabDrill", "tabKeyway", "tabRelief")


def _has_expanding_content(page) -> bool:
    layout = page.layout()
    if layout is None:
        return False
    return bool(layout.expandingDirections() & QtCore.Qt.Vertical)


def compact_tab_pages(handler) -> None:
    """Seiten oben ausrichten und nur die aktuelle Seite die Hoehe des Reiterbereichs bestimmen lassen.

    Ursache der grossen Luecken: der Reiterbereich ist so hoch wie die hoechste Seite (mehrere Hundert Pixel); die kuerzeren Seiten
    verteilten ihre Restflaeche gleichmaessig auf ihre Zeilen. Seiten mit einem wachsenden Element (z. B. Konturtabelle) behalten ihr
    Wachstum, alle anderen bekommen am Ende einen Spacer."""
    root = getattr(handler, "root_widget", None) or handler._find_root_widget()
    tabs = root.findChild(QtWidgets.QTabWidget, "tabParams", QtCore.Qt.FindChildrenRecursively) if root is not None else None
    if tabs is None or getattr(handler, "_tabs_compacted", False):
        return
    handler._tabs_compacted = True
    for name in _PAGE_NAMES:
        page = root.findChild(QtWidgets.QWidget, name, QtCore.Qt.FindChildrenRecursively)
        layout = page.layout() if page is not None else None
        if not isinstance(layout, QtWidgets.QBoxLayout):
            continue
        if not _has_expanding_content(page):
            layout.addStretch(1)

    def sync(_index=None):
        current = tabs.currentWidget()
        for i in range(tabs.count()):
            page = tabs.widget(i)
            policy = QtWidgets.QSizePolicy.Preferred if page is current else QtWidgets.QSizePolicy.Ignored
            page.setSizePolicy(QtWidgets.QSizePolicy.Expanding, policy)
        tabs.updateGeometry()

    shrink_wide_combos(tabs)
    tabs.currentChanged.connect(sync)
    sync()


class _PopupFit(QtCore.QObject):
    """Beim Oeffnen der Auswahlliste auf die Breite des laengsten Eintrags erweitern (das Feld selbst bleibt schmal)."""

    def __init__(self, combo):
        super().__init__(combo)
        self.combo = combo

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Show:
            try:
                view = self.combo.view()
                needed = view.sizeHintForColumn(0) + 2 * view.frameWidth() + view.verticalScrollBar().sizeHint().width() + 12
                if needed > obj.width():
                    obj.resize(needed, obj.height())
            except Exception:
                pass
        return False


def shrink_wide_combos(root, limit: int = 220) -> None:
    """Auswahlfelder mit langen Eintraegen (Werkzeugnamen) bestimmen nicht mehr die Mindestbreite des Formulars.

    Ohne das forderten die Werkzeug-Auswahlfelder ca. 450 px Mindestbreite und erzwangen damit ein horizontales Scrollen des
    Formulars; der volle Text bleibt in der aufgeklappten Liste und im Tooltip lesbar."""
    for combo in root.findChildren(QtWidgets.QComboBox):
        if combo.isEditable() or combo.minimumSizeHint().width() <= limit:
            continue
        combo.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(16)
        # Qt ignoriert die Anpassungsregel beim minimumSizeHint; erst eine explizite Mindestbreite wird vom Layout beachtet.
        combo.setMinimumWidth(150)
        combo.updateGeometry()
        parent = combo.parentWidget()
        while parent is not None and parent is not root:
            for lay in [parent.layout()] + parent.findChildren(QtWidgets.QLayout):
                if lay is not None:
                    lay.invalidate()
            parent.updateGeometry()
            parent = parent.parentWidget()
        try:
            window = combo.view().window()
            window.installEventFilter(_PopupFit(combo))
        except Exception:
            pass


def configure_step_list(handler) -> None:
    root = getattr(handler, "root_widget", None) or handler._find_root_widget()
    lst = root.findChild(QtWidgets.QListWidget, "listOperations", QtCore.Qt.FindChildrenRecursively) if root is not None else None
    if lst is None:
        return
    lst.setTextElideMode(QtCore.Qt.ElideRight)
    lst.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    lst.setWordWrap(False)
    lst.setMouseTracking(True)
    sync_step_tooltips(lst)


def sync_step_tooltips(lst) -> None:
    """Jeder Eintrag zeigt seinen vollstaendigen Text als Tooltip (die Anzeige wird bei schmaler Liste gekuerzt)."""
    for index in range(lst.count()):
        item = lst.item(index)
        if item is not None and item.toolTip() != item.text():
            item.setToolTip(item.text())


# --------------------------------------------------------------------------- Fensterposition (Standalone)


def clamp_geometry(rect: QtCore.QRect, available: QtCore.QRect, minimum: Sequence[int] = MIN_WINDOW) -> QtCore.QRect:
    """Begrenzt eine gespeicherte Fensterposition/-groesse auf den verfuegbaren Bildschirm (z. B. nach Aufloesungswechsel)."""
    width = min(max(rect.width(), minimum[0]), available.width())
    height = min(max(rect.height(), minimum[1]), available.height())
    x = min(max(rect.x(), available.left()), available.right() - width + 1)
    y = min(max(rect.y(), available.top()), available.bottom() - height + 1)
    return QtCore.QRect(x, y, width, height)


def default_window_rect(available: QtCore.QRect) -> QtCore.QRect:
    """Erststart: rund 85 % der verfuegbaren Flaeche (hoechstens 1720 x 1000), zentriert."""
    width = int(min(available.width() * 0.85, 1720))
    height = int(min(available.height() * 0.85, 1000))
    rect = QtCore.QRect(0, 0, max(width, MIN_WINDOW[0]), max(height, MIN_WINDOW[1]))
    rect.moveCenter(available.center())
    return clamp_geometry(rect, available)


def _headless() -> bool:
    return (os.environ.get("QT_QPA_PLATFORM") or "").lower() in ("offscreen", "minimal")


def _screen_available(window) -> QtCore.QRect:
    try:
        from qtpy import QtGui
        app = QtWidgets.QApplication.instance()
        screen = None
        handle = window.windowHandle() if hasattr(window, "windowHandle") else None
        if handle is not None:
            screen = handle.screen()
        screen = screen or app.primaryScreen()
        return screen.availableGeometry()
    except Exception:
        return QtCore.QRect(0, 0, 1024, 768)


def install_window_persistence(handler) -> None:
    """Standalone: Groesse/Position/Maximierung beim Start wiederherstellen (begrenzt) und bei Aenderungen entprellt speichern."""
    root = getattr(handler, "root_widget", None) or handler._find_root_widget()
    window = root.window() if root is not None else None
    if window is None or getattr(handler, "_window_persistence", False) or not is_standalone(handler):
        return
    if _headless() and os.environ.get("LES_WINDOW_PERSISTENCE") != "1":
        return                      # Tests/Offscreen: Fenstergroesse gehoert dem Test
    if not getattr(window, "isWindow", lambda: False)() or window.parentWidget() is not None:
        return
    handler._window_persistence = True
    available = _screen_available(window)
    settings = _settings()
    raw = ""
    try:
        raw = settings.value(_WINDOW_KEY, "", type=str) if settings is not None else ""
    except Exception:
        raw = ""
    maximized = False
    rect = None
    try:
        parts = str(raw).split(",")
        if len(parts) == 5:
            rect = QtCore.QRect(int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3]))
            maximized = parts[4] == "1"
    except (TypeError, ValueError):
        rect = None
    if rect is None or rect.width() <= 0 or rect.height() <= 0:
        rect = default_window_rect(available)
    else:
        rect = clamp_geometry(rect, available)
    window.setGeometry(rect)
    if maximized:
        window.showMaximized()

    timer = QtCore.QTimer(window)
    timer.setSingleShot(True)
    timer.setInterval(400)

    def save():
        target = _settings()
        if target is None:
            return
        state = window.windowState()
        is_max = bool(state & (QtCore.Qt.WindowMaximized | QtCore.Qt.WindowFullScreen))
        geo = window.normalGeometry() if is_max and window.normalGeometry().isValid() else window.geometry()
        try:
            target.setValue(_WINDOW_KEY, f"{geo.x()},{geo.y()},{geo.width()},{geo.height()},{1 if is_max else 0}")
        except Exception:
            pass

    timer.timeout.connect(save)

    class _Watch(QtCore.QObject):
        def eventFilter(self, obj, event):
            if obj is window and event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Move, QtCore.QEvent.WindowStateChange):
                timer.start()
            elif obj is window and event.type() == QtCore.QEvent.Close:
                save()
            return False

    watch = _Watch(window)
    window.installEventFilter(watch)
    handler._window_watch = watch
    handler._window_save_now = save


# --------------------------------------------------------------------------- Einstieg


def apply_layout(handler) -> None:
    """Einmal nach dem Aufbau des Widgetbaums aufrufen (idempotent)."""
    if getattr(handler, "_layout_installed", False):
        return
    root = getattr(handler, "root_widget", None) or handler._find_root_widget()
    if root is None:
        return
    parts = _Parts(root)
    if not parts.complete:
        return
    handler._layout_installed = True
    handler._layout_mode = _mode_of(parts)
    compact_tab_pages(handler)
    for label in root.findChildren(QtWidgets.QLabel):
        if label.objectName().endswith("_tool_img"):
            label.setWordWrap(True)                      # Platzhaltertext "Werkzeugvorschau" wurde im 96-px-Feld abgeschnitten
            label.setAlignment(QtCore.Qt.AlignCenter)
    configure_step_list(handler)
    _connect_persistence(handler, parts)
    handler._layout_advisor = _LayoutAdvisor(handler, parts)
    try:
        tabs = root.findChild(QtWidgets.QTabWidget, "tabParams", QtCore.Qt.FindChildrenRecursively)
        if tabs is not None:
            # Bildlabels erhalten erst mit dem Anzeigen der Seite ihre Groesse; beim Tabwechsel neu rendern.
            tabs.currentChanged.connect(lambda *_a: QtCore.QTimer.singleShot(0, handler._update_tool_previews))
    except Exception:
        pass
    try:
        install_window_persistence(handler)
    except Exception as exc:                # nie fatal
        try:
            handler._log(f"[LatheEasyStep] window persistence failed: {exc}", level="warning")
        except Exception:
            pass
    handler._layout_advisor._timer.start()
