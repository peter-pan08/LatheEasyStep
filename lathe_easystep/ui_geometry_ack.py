"""Gemeinsamer Bestaetigungsdialog fuer Werkzeugwarnungen (19J, siehe `tool_geometry_gate`).

Ein Dialog je Erzeugung fasst alle Befunde zusammen: unvollstaendige Werkzeugdaten (nicht durchfuehrbare
Pruefung) und erkannte Widersprueche zwischen Werkzeug und Bearbeitung (mit der konkreten Meldung).
Erscheint nur, wenn ein Sammellauf sonst fehlerfrei durchlaeuft. Die Freigabe gilt nur fuer genau diese
eine Erzeugung (Token an Programm, Parameter, Werkzeugdaten und Befunde gebunden), wird nirgends
gespeichert und nie automatisch erteilt: Standard- und Escape-Schaltflaeche ist "Abbrechen".
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from qtpy import QtWidgets

from .tool_geometry_gate import REASON_CONFLICT, GeometryFinding, GeometryReview
from .ui_helpers import translate as _tr


class GcodeGenerationCancelled(Exception):
    """Der Anwender hat die Erzeugung bei unbekannter Werkzeuggeometrie (oder - `machine=True` - bei unvollstaendiger
    Maschinenpruefung, 20E) abgebrochen: es wurde nichts geschrieben und keine vorhandene Datei veraendert."""

    def __init__(self, *args, machine: bool = False):
        super().__init__(*args)
        self.machine = machine


def _tool_entry(handler, number: int):
    try:
        return (handler._tool_table.tools or {}).get(number)
    except Exception:
        return None


def _attr(tool, name: str) -> str:
    value = tool.get(name) if isinstance(tool, dict) else getattr(tool, name, None)
    return str(value or "").strip()


def _operation_label(handler, finding: GeometryFinding) -> str:
    try:
        from .gcode_program import visible_step_number
        operations = list(handler.model.operations)
        for op in operations:
            if visible_step_number(operations, op) == finding.step and op.op_type == finding.op_type:
                return str(handler._describe_operation(op, finding.step))
    except Exception:
        pass
    if finding.step:
        return f"{finding.step}. {finding.op_type}"
    return _tr(handler, "dialog.unverified_geometry.no_operation")


def _values(finding: GeometryFinding) -> str:
    def fmt(prefix: str, value) -> str:
        return f"{prefix}-" if value is None else f"{prefix}{value:g}"
    return ", ".join((fmt("Q", finding.q), fmt("I", finding.front), fmt("J", finding.back)))


def _comment_hints(tool) -> str:
    """Nur zur Anzeige: ISO-/Halterangaben im Kommentar. Nicht verifiziert, nie Entscheidungsgrundlage."""
    comment = _attr(tool, "comment")
    if not comment:
        return ""
    from .tool_pictogram import parse_all_iso_inserts, parse_holder_designations
    codes = [ins.code for ins in parse_all_iso_inserts(comment)]
    codes += [holder.code for holder in parse_holder_designations(comment)[0]]
    return ", ".join(codes)


def _finding_lines(handler, finding: GeometryFinding, tool, comment: str) -> List[str]:
    operation = _operation_label(handler, finding)
    tool_comment = f" ({comment})" if comment else ""
    if finding.reason == REASON_CONFLICT:
        message = _tr(handler, finding.key)
        try:
            message = message.format(**finding.message_params)
        except (KeyError, IndexError, ValueError):
            pass
        return [_tr(handler, "dialog.unverified_geometry.conflict_item", tool=f"{finding.tool:02d}",
                    tool_comment=tool_comment, operation=operation, message=message)]
    checks = "; ".join(_tr(handler, f"geometry.check.{name}") for name in finding.skipped)
    return [_tr(handler, "dialog.unverified_geometry.item", tool=f"{finding.tool:02d}", tool_comment=tool_comment,
                operation=operation, reason=_tr(handler, f"geometry.reason.{finding.reason}"), values=_values(finding)),
            "  " + _tr(handler, "dialog.unverified_geometry.skipped", checks=checks)]


def describe_findings(handler, review: GeometryReview) -> Tuple[str, str]:
    """(Haupttext, Zusatztext) des Dialogs: je Befund Werkzeug, Schritt und Grund - der konkrete Widerspruch bzw.
    die fehlenden Daten mit der nicht durchfuehrbaren Pruefung; Datenquellen und Risikohinweis."""
    blocks: List[str] = [_tr(handler, "dialog.unverified_geometry.intro")]
    hinted = set()
    for finding in review.findings:
        tool = _tool_entry(handler, finding.tool)
        blocks.append("\n".join(_finding_lines(handler, finding, tool, _attr(tool, "comment"))))
        if finding.tool not in hinted and tool is not None:
            hinted.add(finding.tool)
            hints = _comment_hints(tool)
            if hints:
                blocks.append(_tr(handler, "dialog.unverified_geometry.comment_hints",
                                  tool=f"{finding.tool:02d}", hints=hints))
    extra = _tr(handler, "dialog.unverified_geometry.risk") + "\n\n" + _tr(handler, "dialog.unverified_geometry.sources")
    return "\n\n".join(blocks), extra


def build_dialog(handler, review: GeometryReview, parent=None):
    """(Dialog, Freigabe-Schaltflaeche, Abbrechen-Schaltflaeche). Abbrechen ist Standard und Escape."""
    box = QtWidgets.QMessageBox(parent)
    box.setIcon(QtWidgets.QMessageBox.Warning)
    box.setWindowTitle(_tr(handler, "dialog.unverified_geometry.title"))
    text, extra = describe_findings(handler, review)
    box.setText(text)
    box.setInformativeText(extra)
    cancel = box.addButton(_tr(handler, "dialog.unverified_geometry.cancel"), QtWidgets.QMessageBox.RejectRole)
    confirm = box.addButton(_tr(handler, "dialog.unverified_geometry.confirm"), QtWidgets.QMessageBox.DestructiveRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    return box, confirm, cancel


@dataclass
class Confirmation:
    """Ergebnis des Dialogs mit Korrekturwerten (19J-2): erzeugt wird genau mit `changes` ({Listenindex: {Parameter:
    Wert}}) und dem Token der Pruefung dieser Werte. Wahrheitswert = bestaetigt."""
    confirmed: bool
    token: Optional[str] = None
    changes: Dict[int, Dict[str, float]] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.confirmed


_WIDTH_PARAMS = ("wtool", "W_tool", "tool_width", "cutting_width", "groove_cutting_width")


# Sichere Rundungsrichtung eines Vorschlags auf die Stellen des Formularfelds (19J-3): laenger anlaufen, breitere
# Platte annehmen; kuerzeres Gewinde, kleinere Bohrung. Der gerundete Wert wird danach wie jeder andere geprueft.
_ROUND_UP = ("approach_length",) + _WIDTH_PARAMS


def _field_decimals(handler, index: int, param: str) -> int:
    """Nachkommastellen des Eingabefelds, in dem der Schritt den Wert haelt - der geprufte Wert muss dort exakt
    darstellbar sein, sonst schriebe das Formular spaeter einen gerundeten, ungeprueften Wert zurueck."""
    try:
        op_type = handler.model.operations[index].op_type
        widget = (getattr(handler, "param_widgets", None) or {}).get(op_type, {}).get(param)
        return int(widget.decimals())
    except Exception:
        return 3


def _rounded(value: float, decimals: int, param: str) -> float:
    import math
    scale = 10 ** decimals
    shifted = round(float(value) * scale, 6)                 # Gleitkomma-Rest (0.53*100 = 53.000000001) ignorieren
    return (math.ceil(shifted) if param in _ROUND_UP else math.floor(shifted)) / scale


def _param_label(handler, param: str) -> str:
    return _tr(handler, "dialog.correction.param." + ("tool_width" if param in _WIDTH_PARAMS else param))


def corrections(review: Optional[GeometryReview]) -> Dict[Tuple[int, str], float]:
    """{(Listenindex, Parameter): vorgeschlagener Wert} aus den Befunden (Schrittnummer = Listenindex + 1)."""
    found: Dict[Tuple[int, str], float] = {}
    for finding in (review.findings if review is not None else ()):
        if finding.correction and finding.step > 0:
            found.setdefault((finding.step - 1, finding.correction[0]), float(finding.correction[1]))
    return found


_CORRECTION_DIALOG = None


def correction_dialog_class():
    """Klasse erst bei Bedarf bilden (Qt-Stubs der Generatortests kennen keinen QDialog)."""
    global _CORRECTION_DIALOG
    if _CORRECTION_DIALOG is not None:
        return _CORRECTION_DIALOG

    class CorrectionDialog(QtWidgets.QDialog):
        """Bestaetigungsdialog mit editierbaren Korrekturwerten. Die Pruefung eines Werts ist derselbe Sammellauf des
        Generators auf einer Kopie der Schritte (`handler._review_unverified_geometry(changes)`); das Modell aendert sich
        hier nie. Erzeugt wird immer mit dem zuletzt GEPRUEFTEN Stand (urspruenglich oder korrigiert) - solange eine
        Eingabe nicht geprueft ist, ist die Erzeugung gesperrt. Abbrechen ist Standard und Escape."""

        def __init__(self, handler, review: GeometryReview, parent=None):
            super().__init__(parent)
            self.handler = handler
            self.setWindowTitle(_tr(handler, "dialog.unverified_geometry.title"))
            self.checked_changes: Dict[int, Dict[str, float]] = {}
            self.checked_review: Optional[GeometryReview] = review
            self.checked_error: Optional[str] = None
            self.edited = False
            self.rows: List[Tuple[int, str, object]] = []
            layout = QtWidgets.QVBoxLayout(self)
            layout.setSizeConstraint(QtWidgets.QLayout.SetMinimumSize)   # Zeilen nie ueberlappen lassen
            self.setMinimumWidth(680)
            # Befundtext scrollbar (umbrechende QLabel werden in Layouts in der Hoehe abgeschnitten)
            self.text = QtWidgets.QPlainTextEdit()
            self.text.setReadOnly(True)
            self.text.setMinimumHeight(170)
            layout.addWidget(self.text)
            self.form = QtWidgets.QFormLayout()
            layout.addLayout(self.form)
            self.check_button = QtWidgets.QPushButton(_tr(handler, "dialog.correction.check"))
            self.check_button.setAutoDefault(False)
            self.check_button.clicked.connect(self.check)
            layout.addWidget(self.check_button)
            self.status = QtWidgets.QLabel()
            self.status.setWordWrap(True)
            layout.addWidget(self.status)
            extra = QtWidgets.QLabel(_tr(handler, "dialog.unverified_geometry.risk") + "\n\n"
                                     + _tr(handler, "dialog.unverified_geometry.sources"))
            extra.setWordWrap(True)
            layout.addWidget(extra)
            buttons = QtWidgets.QHBoxLayout()
            self.cancel_button = QtWidgets.QPushButton(_tr(handler, "dialog.unverified_geometry.cancel"))
            self.generate_button = QtWidgets.QPushButton()
            self.cancel_button.setDefault(True)
            self.generate_button.setAutoDefault(False)
            self.cancel_button.clicked.connect(self.reject)
            self.generate_button.clicked.connect(self.accept)
            buttons.addStretch(1)
            buttons.addWidget(self.cancel_button)
            buttons.addWidget(self.generate_button)
            layout.addLayout(buttons)
            self._rebuild()

        def _current_value(self, index: int, param: str) -> float:
            try:
                return float(self.handler.model.operations[index].params.get(param) or 0.0)
            except (TypeError, ValueError, IndexError):
                return 0.0

        def _rebuild(self) -> None:
            handler = self.handler
            if self.checked_error is not None:
                self.text.setPlainText(self.checked_error)
            elif self.checked_review is not None and self.checked_review.findings:
                self.text.setPlainText(describe_findings(handler, self.checked_review)[0])
            else:
                self.text.setPlainText(_tr(handler, "dialog.correction.no_warning"))
            proposed = corrections(self.checked_review)
            keys = [key for key in ((i, p) for i, values in self.checked_changes.items() for p in values)]
            keys += [key for key in proposed if key not in keys]
            while self.form.rowCount():
                self.form.removeRow(0)
            self.rows = []
            for index, param in keys:
                decimals = _field_decimals(handler, index, param)
                spin = QtWidgets.QDoubleSpinBox()
                spin.setObjectName(f"correction_{index}_{param}")
                spin.setDecimals(decimals)
                spin.setRange(0.0, 10000.0)
                spin.setSuffix(" mm")
                if (index, param) in proposed:
                    spin.setValue(_rounded(proposed[(index, param)], decimals, param))
                else:
                    spin.setValue(self.checked_changes.get(index, {}).get(param, 0.0))
                spin.valueChanged.connect(self._edited)
                label = _tr(handler, "dialog.correction.row", step=index + 1, param=_param_label(handler, param),
                            current=f"{self._current_value(index, param):.{decimals}f}")
                self.form.addRow(label, spin)
                self.rows.append((index, param, spin))
            self.edited = False
            self._update_state()
            # nicht adjustSize(): Qt begrenzt damit auf 2/3 des Bildschirms und umbrechende Zeilen ueberlappen
            self.resize(self.sizeHint().expandedTo(self.minimumSizeHint()).expandedTo(self.size()))

        def _edited(self, *_args) -> None:
            self.edited = True
            self._update_state()

        def _update_state(self) -> None:
            handler = self.handler
            # Beschriftung = der Stand, mit dem erzeugt wuerde (zuletzt geprueft); eine ungepruefte Eingabe sperrt nur
            if self.checked_error is not None:
                status, label = "dialog.correction.status_error", "dialog.correction.generate_original"
            elif not self.checked_changes:
                status, label = "dialog.correction.status_unchecked", "dialog.correction.generate_original"
            elif self.checked_review is not None and self.checked_review.findings:
                status, label = "dialog.correction.status_warnings", "dialog.correction.generate_checked_warning"
            else:
                status, label = "dialog.correction.status_clean", "dialog.correction.generate_checked"
            if self.edited:
                status = "dialog.correction.status_edited"
            values = ", ".join(f"{_param_label(handler, p)} {v:.{_field_decimals(handler, i, p)}f} mm"
                               for i, vals in self.checked_changes.items() for p, v in vals.items())
            self.status.setText(_tr(handler, status, values=values or "-"))
            # 19J-4: die Schaltflaeche nennt die Werte, mit denen sie erzeugt - das Feld kann nach einer Pruefung schon
            # einen neuen Vorschlag zeigen, der erst nach "Wert pruefen" gilt
            self.generate_button.setText(_tr(handler, label, values=values or "-"))
            self.generate_button.setEnabled(not self.edited and self.checked_error is None
                                            and self.checked_review is not None)

        def check(self) -> None:
            changes: Dict[int, Dict[str, float]] = {}
            for index, param, spin in self.rows:
                changes.setdefault(index, {})[param] = round(float(spin.value()), spin.decimals())
            self.checked_changes = changes
            try:
                self.checked_review = self.handler._review_unverified_geometry(changes)
                self.checked_error = None
            except Exception as exc:                 # technischer Fehler mit diesem Wert: anzeigen, nicht erzeugbar
                from .ui_messages import format_user_error
                self.checked_review = None
                self.checked_error = format_user_error(self.handler, exc, fallback_title="")
            self._rebuild()

        def result_confirmation(self) -> Confirmation:
            review = self.checked_review
            return Confirmation(True, review.token if review is not None else None, dict(self.checked_changes))

    _CORRECTION_DIALOG = CorrectionDialog
    return CorrectionDialog


def confirm_unverified_geometry(handler, review: GeometryReview):
    """True bzw. eine `Confirmation` nur, wenn der Anwender aktiv erzeugen laesst; Schliessen, Escape oder jede
    andere Antwort bedeutet Abbruch. Mit Korrekturwerten (19J-2) der Dialog mit Eingabefeldern, sonst wie bisher."""
    parent = getattr(handler, "root_widget", None) or handler._find_root_widget()
    if corrections(review):
        dialog = correction_dialog_class()(handler, review, parent)
        if dialog.exec() == QtWidgets.QDialog.Accepted:
            return dialog.result_confirmation()
        return False
    box, confirm, _cancel = build_dialog(handler, review, parent)
    box.exec()
    return box.clickedButton() is confirm
