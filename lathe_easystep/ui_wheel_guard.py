"""Zentraler Mausrad-Schutz fuer Eingabefelder.

Ein Mausrad-Ereignis ueber einem nicht fokussierten Auswahl- oder Zahlenfeld aendert dessen Wert nicht mehr, sondern scrollt den
umgebenden Bereich (Formular, Schrittliste ...). Ein Feld, das der Anwender bewusst angeklickt hat (Fokus), bleibt per Mausrad
bedienbar. Gilt identisch fuer Standalone und Einbettung; Zoom/Pan der Vorschau (eigene Widgets) ist nicht betroffen."""

from __future__ import annotations

from qtpy import QtCore, QtGui, QtWidgets

_GUARDED = (QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox)


def _is_guarded(widget) -> bool:
    return isinstance(widget, _GUARDED)


def _scroll_ancestor(widget):
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QtWidgets.QAbstractScrollArea):
            return parent
        parent = parent.parentWidget()
    return None


def _field_of(obj):
    """Das zu schuetzende Feld zu einem Ereignisziel (auch interne Kindwidgets wie das Editfeld einer SpinBox)."""
    widget = obj if isinstance(obj, QtWidgets.QWidget) else None
    while widget is not None:
        if _is_guarded(widget):
            return widget
        widget = widget.parentWidget()
    return None


class WheelGuard(QtCore.QObject):
    def __init__(self, root):
        super().__init__(root)
        self.root = root

    def eventFilter(self, obj, event):
        if event.type() != QtCore.QEvent.Wheel:
            return False
        field = _field_of(obj)
        if field is None or not self.root.isAncestorOf(field):
            return False
        if field.hasFocus() or (field.isEditable() if isinstance(field, QtWidgets.QComboBox) else False) and field.lineEdit() and field.lineEdit().hasFocus():
            return False
        if isinstance(field, QtWidgets.QAbstractSpinBox) and field.lineEdit() is not None and field.lineEdit().hasFocus():
            return False
        area = _scroll_ancestor(field)
        if area is not None:
            # Ereignis an den Bildlauf-Bereich weiterreichen statt das Feld zu aendern
            forwarded = QtGui.QWheelEvent(
                area.viewport().mapFromGlobal(event.globalPos()) if hasattr(event, "globalPos") else QtCore.QPointF(0, 0),
                event.globalPosF() if hasattr(event, "globalPosF") else QtCore.QPointF(event.globalPos()),
                event.pixelDelta(), event.angleDelta(), event.buttons(), event.modifiers(), event.phase(), event.inverted(),
            )
            QtWidgets.QApplication.sendEvent(area.viewport(), forwarded)
        event.accept()
        return True


def install(handler, root=None) -> None:
    """Schutz einmal pro Panel installieren; Felder erhalten StrongFocus (kein Fokus allein durch das Rad)."""
    if getattr(handler, "_wheel_guard", None) is not None:
        return
    root = root or getattr(handler, "root_widget", None) or handler._find_root_widget()
    app = QtWidgets.QApplication.instance()
    if root is None or app is None:
        return
    guard = WheelGuard(root)
    app.installEventFilter(guard)
    handler._wheel_guard = guard
    for field in root.findChildren(QtWidgets.QWidget):
        if _is_guarded(field):
            field.setFocusPolicy(QtCore.Qt.StrongFocus)
