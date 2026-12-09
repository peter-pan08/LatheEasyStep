"""Anzeige und Bestaetigung der Maschinenpruefung (20E). Rein darstellend: die Bewertung liegt in `machine_limits`.

Ein Dialog je Erzeugung fasst die nicht durchfuehrbaren Pruefungen zusammen (Entwurf). Die Bestaetigung gilt nur fuer genau diesen
Pruefstand (Signatur des Berichts), wird nirgends gespeichert und nie automatisch erteilt: Standard und Escape ist "Abbrechen".
"""
from __future__ import annotations

from typing import List

from qtpy import QtWidgets

from .machine_limits import DRAFT_SEVERITIES, SEV_UNCERTAIN, SEV_WARNING, Finding, MachineReport, resolve_tokens
from .ui_helpers import translate as _tr


def finding_text(handler, finding: Finding) -> str:
    """Katalogtext des Befunds in der Anzeigesprache (Platzhalter aufgeloest, nie eine Ausnahme)."""
    key = f"machine.finding.{finding.code}"
    template = _tr(handler, key)
    try:
        return template.format(**resolve_tokens(finding.message_params, translate=lambda k: _tr(handler, k)))
    except (KeyError, IndexError, ValueError):
        return template


def _unique(findings: List[Finding]) -> List[Finding]:
    seen, out = set(), []
    for f in findings:
        marker = (f.code, f.step) if f.step else (f.code,)
        if marker not in seen:
            seen.add(marker)
            out.append(f)
    return out


def draft_text(handler, report: MachineReport, *, max_items: int = 12) -> str:
    blocks = [_tr(handler, "dialog.machine_draft.intro")]
    open_items = [f for f in _unique(report.draft_findings) if f.code != "no_profile"]
    if not report.findings or any(f.code == "no_profile" for f in report.findings):
        blocks.append(_tr(handler, "machine.finding.no_profile"))
    if open_items:
        lines = [_tr(handler, "dialog.machine_draft.open")]
        lines += ["- " + finding_text(handler, f) for f in open_items[:max_items]]
        if len(open_items) > max_items:
            lines.append(f"... (+{len(open_items) - max_items})")
        blocks.append("\n".join(lines))
    hints = [f for f in _unique(report.of(SEV_WARNING)) ]
    if hints:
        lines = [_tr(handler, "dialog.machine_draft.hints")] + ["- " + finding_text(handler, f) for f in hints[:max_items]]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def build_draft_dialog(handler, report: MachineReport, parent=None):
    """(Dialog, Bestaetigen-Schaltflaeche, Abbrechen-Schaltflaeche); Abbrechen ist Standard und Escape."""
    box = QtWidgets.QMessageBox(parent)
    box.setIcon(QtWidgets.QMessageBox.Warning)
    box.setWindowTitle(_tr(handler, "dialog.machine_draft.title"))
    box.setText(draft_text(handler, report))
    cancel = box.addButton(_tr(handler, "dialog.machine_draft.cancel"), QtWidgets.QMessageBox.RejectRole)
    confirm = box.addButton(_tr(handler, "dialog.machine_draft.confirm"), QtWidgets.QMessageBox.DestructiveRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    return box, confirm, cancel


def confirm_machine_draft(handler, report: MachineReport) -> bool:
    """True nur, wenn der Anwender ausdruecklich als Entwurf erzeugen laesst; jede andere Antwort bedeutet Abbruch."""
    parent = getattr(handler, "root_widget", None) or handler._find_root_widget()
    box, confirm, _cancel = build_draft_dialog(handler, report, parent)
    box.exec()
    return box.clickedButton() is confirm


def step_notice(handler, findings: List[Finding]) -> str:
    """Kurzer Hinweis fuer die Statuszeile nach dem Anlegen/Aendern eines Schritts (kein Dialog): schwerster Befund zuerst."""
    order = {"violation": 0, "uncertain": 1, "capability_missing": 2, "unverifiable": 3, "warning": 4, "info": 5}
    ranked = sorted((f for f in findings if f.severity in order and f.code != "no_profile"), key=lambda f: order[f.severity])
    return finding_text(handler, ranked[0]) if ranked else ""


def check_step(handler, index: int) -> str:
    """Leichte Pruefung eines einzelnen Schritts beim Anlegen/Aendern (20E): Hinweis in der Statuszeile, nie ein Dialog, nie eine
    Aenderung der Eingaben. Grenzen werden kurz zwischengespeichert (kein INI-Zugriff je Tastendruck)."""
    import time
    from .machine_limits import check_operations
    from .machine_source import current_machine_limits
    try:
        operations = handler.model.operations
        if not (0 <= index < len(operations)):
            return ""
        cache = getattr(handler, "_machine_limits_cache", None)
        profile = getattr(handler, "_machine_profile", None)
        profile_key = (id(profile), getattr(profile, "modified", None))
        now = time.monotonic()
        if cache and cache[0] == profile_key and now - cache[1] < 2.0:
            limits = cache[2]
        else:
            limits = current_machine_limits(handler)
            handler._machine_limits_cache = (profile_key, now, limits)
        if limits is None or not limits.has_profile:
            return ""
        findings = check_operations([operations[index]], handler.model.program_settings or {}, limits, step_of=lambda _op: index + 1)
        text = step_notice(handler, findings)
        if text:
            handler._set_status_notice(text)
        return text
    except Exception:
        return ""


def announce_recheck(handler) -> str:
    """Nach Profilwechsel/-aenderung: das Programm unveraendert gegen die neuen Grenzen pruefen und das Ergebnis in der Statuszeile
    nennen. Aendert weder Schritte noch Projekt; eine fruehere Bestaetigung gilt dafuer nie (sie ist an den Pruefstand gebunden)."""
    from .ui_flow import review_machine_report
    handler._machine_limits_cache = None
    try:
        if not handler.model.operations:
            return ""
        report = review_machine_report(handler)
    except Exception as exc:
        from .gcode_utils import localized_cause
        cause = localized_cause(exc)
        count = 1 + (len(getattr(cause, "extra_lines", ())) if cause is not None else 0)
        text = _tr(handler, "status.machine.recheck_violations", count=count)
        handler._set_status_notice(text)
        return text
    if report is None:
        return ""
    text = _tr(handler, "status.machine.recheck_ok" if report.status == "complete"
               else "status.machine.recheck_draft", count=len(_unique(report.draft_findings)))
    handler._set_status_notice(text)
    return text


__all__ = ["announce_recheck", "check_step", "build_draft_dialog", "confirm_machine_draft", "draft_text", "finding_text", "step_notice"]
