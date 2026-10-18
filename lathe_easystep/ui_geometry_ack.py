"""Dialog zur ausdruecklichen Freigabe der G-Code-Erzeugung bei unbekannter Werkzeuggeometrie.

Erscheint nur, wenn die Erzeugung ausschliesslich an Klasse-B-Befunden (siehe `tool_geometry_gate`)
scheitert und ein Sammellauf sonst fehlerfrei durchlaeuft. Die Freigabe gilt nur fuer genau diese eine
Erzeugung (Token an Programm, Parameter und Werkzeugdaten gebunden), wird nirgends gespeichert und
nie automatisch erteilt: Standard- und Escape-Schaltflaeche ist "Abbrechen".
"""
from __future__ import annotations

from typing import List, Tuple

from qtpy import QtWidgets

from .tool_geometry_gate import GeometryFinding, GeometryReview
from .ui_helpers import translate as _tr


class GcodeGenerationCancelled(Exception):
    """Der Anwender hat die Erzeugung bei unbekannter Werkzeuggeometrie abgebrochen: es wurde nichts
    geschrieben und keine vorhandene Datei veraendert."""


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


def describe_findings(handler, review: GeometryReview) -> Tuple[str, str]:
    """(Haupttext, Zusatztext) des Dialogs: Werkzeug, Bearbeitung, fehlende/widerspruechliche Daten,
    nicht durchfuehrbare Pruefungen; Datenquellen und Risikohinweis."""
    blocks: List[str] = [_tr(handler, "dialog.unverified_geometry.intro")]
    hinted = set()
    for finding in review.findings:
        tool = _tool_entry(handler, finding.tool)
        comment = _attr(tool, "comment")
        lines = [_tr(handler, "dialog.unverified_geometry.item", tool=f"{finding.tool:02d}",
                     tool_comment=f" ({comment})" if comment else "",
                     operation=_operation_label(handler, finding),
                     reason=_tr(handler, f"geometry.reason.{finding.reason}"), values=_values(finding))]
        checks = "; ".join(_tr(handler, f"geometry.check.{name}") for name in finding.skipped)
        lines.append("  " + _tr(handler, "dialog.unverified_geometry.skipped", checks=checks))
        blocks.append("\n".join(lines))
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


def confirm_unverified_geometry(handler, review: GeometryReview) -> bool:
    """True nur, wenn der Anwender aktiv die Freigabe-Schaltflaeche gewaehlt hat; Schliessen,
    Escape oder jede andere Antwort bedeutet Abbruch."""
    parent = getattr(handler, "root_widget", None) or handler._find_root_widget()
    box, confirm, _cancel = build_dialog(handler, review, parent)
    box.exec()
    return box.clickedButton() is confirm
