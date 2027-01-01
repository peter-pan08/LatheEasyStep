"""Maschinenprofil-Popup und Panel-Anbindung. Die Fachlogik liegt in `machine_manager` (Qt-frei);
dieses Modul stellt nur die Oberflaeche dar und verdrahtet sie mit dem Panel.

* `MachineProfileDialog`: gruppierte, aus `REGISTRY` erzeugte Parametertabelle (keine fest verdrahteten Zeilen - neue
  Parameterdefinitionen erscheinen automatisch), Arbeitskopie (`ProfileEditSession`), rote/symbolische Kennzeichnung,
  Bestaetigung von Ueberschreitungen, Import/Export, Standalone-Zielauswahl. Dialoge (Dateiwahl, Rueckfragen) laufen ueber
  `DialogHooks` und sind in Tests ersetzbar.
* Panel-Funktionen: Zeile "Zielmaschine" im Programm-Reiter, Start-Entscheidung (kein Popup bei unveraendertem Profil,
  keines waehrend einer laufenden Bearbeitung), Projektzuordnung (`machine_ref`, Format 7).

Die bisherige Futter-Voreinstellung ("Futterprofil") bleibt unveraendert und hat mit diesem Profil nichts zu tun.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence

from qtpy import QtCore, QtGui, QtWidgets

from . import machine_identity as ident
from . import machine_manager as mm
from . import machine_project as proj
from . import machine_reader as reader
from .machine_profile import REGISTRY, GROUPS, STATUS_AUTO_INCONSISTENT, STATUS_INVALID, STATUS_MANUAL, STATUS_OK, STATUS_STALE, STATUS_UNKNOWN, \
    STATUS_USER_EXCEEDS, STATUS_USER_RESTRICTIVE, EffectiveValue, MachineProfile, ParamDef
from .machine_store import MachineProfileStore, ProfileFileError, read_profile_file
from .storage import atomic_write_json
from .translations import TRANSLATIONS

_SYMBOLS = {STATUS_OK: "✔", STATUS_UNKNOWN: "?", STATUS_USER_RESTRICTIVE: "✎", STATUS_USER_EXCEEDS: "⚠", STATUS_MANUAL: "✎",
            STATUS_AUTO_INCONSISTENT: "⚠", STATUS_STALE: "≈", STATUS_INVALID: "⚠"}
_RED = ("#ffd9d9", "#7a0000")
_AMBER = ("#fff0c9", "#5a3b00")
_GRAY = ("", "#707070")

Translate = Callable[..., str]


def make_translator(language: str = "de") -> Translate:
    def tr(key: str, **kwargs) -> str:
        text = TRANSLATIONS.tr(key, language)
        return text.format(**kwargs) if kwargs else text
    return tr


_UNIT_KEYS = {"1/min": "machine.unit.rpm", "mm/s^2": "machine.unit.mm_s2", "deg": "machine.unit.deg", "deg/s": "machine.unit.deg_s",
              "deg/s^2": "machine.unit.deg_s2", "1/rev": "machine.unit.per_rev", "Faktor": "machine.unit.factor"}


def display_unit(tr: Translate, unit: str) -> str:
    """Einheit lesbar (U/min, mm/s², °/s ...) statt der technischen Schreibweise des Profilformats."""
    key = _UNIT_KEYS.get(unit or "")
    return tr(key) if key else (unit or "")


def format_time(value: Optional[str], lang: str = "de") -> str:
    """ISO-Zeitstempel (UTC, `...Z`) als lokale Zeit in der Landesschreibweise; unlesbare Werte unveraendert."""
    if not value:
        return ""
    import datetime as _dt
    try:
        parsed = _dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone()
    except ValueError:
        return str(value)
    pattern = {"de": "%d.%m.%Y %H:%M", "es": "%d/%m/%Y %H:%M"}.get(lang, "%Y-%m-%d %H:%M")
    return parsed.strftime(pattern)


def format_value(tr: Translate, defn: ParamDef, value) -> str:
    if value is None:
        return "?"
    if isinstance(value, bool):
        return tr("machine.details.yes") if value else tr("machine.details.no")
    if isinstance(value, (tuple, list)):
        return " … ".join(f"{v:g}" for v in value)
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


# ---------------------------------------------------------------------------
# austauschbare Dialoge
# ---------------------------------------------------------------------------

class DialogHooks:
    """Rueckfragen und Dateiwahl. Tests ersetzen die Methoden; die Vorgaben nutzen Standard-Qt-Dialoge."""

    def ask_yes_no(self, parent, title: str, text: str, *, default_yes: bool = False) -> bool:
        box = QtWidgets.QMessageBox(parent)
        box.setWindowTitle(title)
        box.setText(text)
        box.setIcon(QtWidgets.QMessageBox.Question)
        yes = box.addButton(QtWidgets.QMessageBox.Yes)
        no = box.addButton(QtWidgets.QMessageBox.No)
        box.setDefaultButton(yes if default_yes else no)
        box.setEscapeButton(no)
        box.exec_()
        return box.clickedButton() is yes

    def confirm_exceedances(self, parent, title: str, text: str, rows: Sequence[str], accept_label: str, cancel_label: str) -> bool:
        box = QtWidgets.QMessageBox(parent)
        box.setIcon(QtWidgets.QMessageBox.Warning)
        box.setWindowTitle(title)
        box.setText(text)
        box.setInformativeText("\n".join(rows))
        accept = box.addButton(accept_label, QtWidgets.QMessageBox.AcceptRole)
        cancel = box.addButton(cancel_label, QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(cancel)               # Standard und Escape: Abbrechen
        box.setEscapeButton(cancel)
        box.exec_()
        return box.clickedButton() is accept

    def info(self, parent, title: str, text: str) -> None:
        QtWidgets.QMessageBox.information(parent, title, text)

    def warn(self, parent, title: str, text: str) -> None:
        QtWidgets.QMessageBox.warning(parent, title, text)

    def open_file(self, parent, title: str, file_filter: str) -> Optional[str]:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(parent, title, os.path.expanduser("~"), file_filter)
        return path or None

    def save_file(self, parent, title: str, file_filter: str, suggested: str) -> Optional[str]:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(parent, title, os.path.join(os.path.expanduser("~"), suggested), file_filter)
        return path or None

    def choose_directory(self, parent, title: str) -> Optional[str]:
        path = QtWidgets.QFileDialog.getExistingDirectory(parent, title, os.path.expanduser("~"))
        return path or None

    def choose_item(self, parent, title: str, label: str, items: Sequence[str]) -> Optional[int]:
        item, ok = QtWidgets.QInputDialog.getItem(parent, title, label, list(items), 0, False)
        return list(items).index(item) if ok and item in items else None


# ---------------------------------------------------------------------------
# Dialog
# ---------------------------------------------------------------------------

@dataclass
class DialogContext:
    """Was der Dialog von aussen braucht."""
    manager: mm.MachineProfileManager
    candidate: Optional[ident.TargetCandidate] = None
    resolution: Optional[ident.Resolution] = None
    reasons: Sequence[str] = ()
    scan_provider: Optional[Callable[[Optional[ident.TargetCandidate]], mm.ScanResult]] = None
    project_status: Optional[proj.ProjectMachineStatus] = None
    assign_project: Optional[Callable[[MachineProfile], None]] = None
    is_new: bool = False
    stat_ini: Optional[str] = None
    lang: str = "de"                  # Anzeigesprache (Zeitformat)


class MachineProfileDialog(QtWidgets.QDialog):
    COLUMNS = ("machine.col.param", "machine.col.unit", "machine.col.machine", "machine.col.user", "machine.col.effective", "machine.col.status")

    def __init__(self, parent, session: mm.ProfileEditSession, context: DialogContext, tr: Translate, hooks: Optional[DialogHooks] = None):
        super().__init__(parent)
        self.session = session
        self.ctx = context
        self.tr_ = tr
        self.hooks = hooks or DialogHooks()
        self.is_new = context.is_new
        self.manager = context.manager
        self.store = context.manager.store
        self.mode = context.manager.mode
        self._rows: Dict[str, int] = {}
        self._edits: Dict[str, QtWidgets.QLineEdit] = {}
        self._errors: Dict[str, str] = {}
        self._building = False
        self.setObjectName("machineProfileDialog")
        self.setWindowTitle(tr("machine.dialog.title"))
        self.setMinimumSize(620, 440)
        self._fit_to_screen()
        self._build()
        self.refresh_all()

    def _fit_to_screen(self) -> None:
        """Standardgroesse 940x680, nie groesser als 92 % der verfuegbaren Bildschirmflaeche (eingebettete QtDragon-Fenster sind klein)."""
        width, height = 940, 680
        try:
            screen = QtWidgets.QApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                width, height = min(width, int(area.width() * 0.92)), min(height, int(area.height() * 0.92))
        except Exception:
            pass
        self.resize(max(width, 620), max(height, 440))

    # -- Aufbau ----------------------------------------------------------------------
    def _build(self) -> None:
        tr = self.tr_
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        self.reasons_label = QtWidgets.QLabel()
        self.reasons_label.setObjectName("machine_reasons")
        self.reasons_label.setWordWrap(True)
        root.addWidget(self.reasons_label)

        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(3)
        self.name_edit = QtWidgets.QLineEdit()
        self.name_edit.setObjectName("machine_name")
        self.kind_combo = QtWidgets.QComboBox()
        self.kind_combo.setObjectName("machine_kind")
        for kind in ("real", "sim", "unknown"):
            self.kind_combo.addItem(tr(f"machine.kind.{kind}"), kind)
        self.config_label = QtWidgets.QLabel()
        self.config_label.setObjectName("machine_config")
        self.config_label.setWordWrap(True)
        self.config_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.state_label = QtWidgets.QLabel()
        self.state_label.setObjectName("machine_profile_state")
        self.state_label.setWordWrap(True)
        self.scan_label = QtWidgets.QLabel()
        self.scan_label.setObjectName("machine_last_scan")
        self.version_label = QtWidgets.QLabel()
        self.version_label.setObjectName("machine_linuxcnc")
        self.mode_label = QtWidgets.QLabel(tr(f"machine.dialog.mode.{self.mode}"))
        self.mode_label.setWordWrap(True)
        self.mode_label.setObjectName("machine_mode")
        def caption(key):
            label = QtWidgets.QLabel(tr(key))
            label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignTop)
            return label
        # kompakt: je zwei Angaben pro Zeile, damit die Parametertabelle den meisten Platz bekommt
        grid.addWidget(caption("machine.dialog.name"), 0, 0)
        grid.addWidget(self.name_edit, 0, 1)
        grid.addWidget(caption("machine.dialog.kind"), 0, 2)
        grid.addWidget(self.kind_combo, 0, 3)
        grid.addWidget(caption("machine.dialog.config"), 1, 0)
        grid.addWidget(self.config_label, 1, 1, 1, 3)
        grid.addWidget(caption("machine.dialog.profile_status"), 2, 0)
        grid.addWidget(self.state_label, 2, 1)
        grid.addWidget(caption("machine.dialog.last_scan"), 2, 2)
        grid.addWidget(self.scan_label, 2, 3)
        grid.addWidget(caption("machine.dialog.linuxcnc"), 3, 0)
        grid.addWidget(self.version_label, 3, 1, 1, 3)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(3, 2)
        root.addLayout(grid)
        root.addWidget(self.mode_label)

        # Profilwahl nur im Standalone-Betrieb; eingebettet bleibt die aktive Maschine massgeblich
        self.profile_combo = QtWidgets.QComboBox()
        self.profile_combo.setObjectName("machine_profile_combo")
        profile_row = QtWidgets.QHBoxLayout()
        profile_row.addWidget(QtWidgets.QLabel(tr("machine.label.profile")))
        profile_row.addWidget(self.profile_combo, 1)
        self.choose_target_button = QtWidgets.QPushButton(tr("machine.btn.choose_target"))
        self.choose_target_button.setObjectName("machine_choose_target")
        self.change_folder_button = QtWidgets.QPushButton(tr("machine.btn.change_folder"))
        self.change_folder_button.setObjectName("machine_change_folder")
        profile_row.addWidget(self.choose_target_button)
        profile_row.addWidget(self.change_folder_button)
        self.profile_row_widget = QtWidgets.QWidget()
        self.profile_row_widget.setLayout(profile_row)
        profile_row.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.profile_row_widget)

        self.table = QtWidgets.QTableWidget(0, len(self.COLUMNS))
        self.table.setObjectName("machine_table")
        self.table.setHorizontalHeaderLabels([tr(key) for key in self.COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for column, width in ((1, 78), (2, 100), (3, 130), (4, 100), (5, 250)):
            header.setSectionResizeMode(column, QtWidgets.QHeaderView.Interactive)
            self.table.setColumnWidth(column, width)
        self.table.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self._build_rows()
        root.addWidget(self.table, 10)
        self.table.setMinimumHeight(190)

        self.details = QtWidgets.QLabel(tr("machine.details.hint"))
        self.details.setObjectName("machine_details")
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.details.setMinimumHeight(48)
        self.details.setMaximumHeight(72)
        self.details.setFrameShape(QtWidgets.QFrame.StyledPanel)
        root.addWidget(self.details)
        self.message = QtWidgets.QLabel("")
        self.message.setObjectName("machine_message")
        self.message.setWordWrap(True)
        root.addWidget(self.message)
        legend = QtWidgets.QLabel(tr("machine.dialog.legend") + "\n" + tr("machine.dialog.note"))
        legend.setWordWrap(True)
        legend.setObjectName("machine_legend")
        legend_font = legend.font()
        if legend_font.pointSizeF() > 0:
            legend_font.setPointSizeF(max(7.0, legend_font.pointSizeF() * 0.88))
            legend.setFont(legend_font)
        root.addWidget(legend)

        self.rescan_button = QtWidgets.QPushButton(tr("machine.btn.rescan"))
        self.rescan_button.setObjectName("machine_rescan")
        self.review_button = QtWidgets.QPushButton(tr("machine.btn.review"))
        self.review_button.setObjectName("machine_review")
        self.import_button = QtWidgets.QPushButton(tr("machine.btn.import"))
        self.import_button.setObjectName("machine_import")
        self.export_button = QtWidgets.QPushButton(tr("machine.btn.export"))
        self.export_button.setObjectName("machine_export")
        self.reset_all_button = QtWidgets.QPushButton(tr("machine.btn.reset_all"))
        self.reset_all_button.setObjectName("machine_reset_all")
        self.assign_button = QtWidgets.QPushButton(tr("machine.btn.assign_project"))
        self.assign_button.setObjectName("machine_assign_project")
        self.save_button = QtWidgets.QPushButton(tr("machine.btn.save"))
        self.save_button.setObjectName("machine_save")
        self.cancel_button = QtWidgets.QPushButton(tr("machine.btn.cancel"))
        self.cancel_button.setObjectName("machine_cancel")
        self.cancel_button.setDefault(True)               # Standard: nichts speichern
        action_grid = QtWidgets.QGridLayout()
        action_grid.setHorizontalSpacing(6)
        for index, button in enumerate((self.rescan_button, self.review_button, self.import_button, self.export_button,
                                        self.reset_all_button, self.assign_button)):
            action_grid.addWidget(button, index // 3, index % 3)
        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.cancel_button)
        root.addLayout(action_grid)
        root.addLayout(buttons)

        self.name_edit.editingFinished.connect(self._on_name_edited)
        self.kind_combo.currentIndexChanged.connect(self._on_kind_changed)
        self.rescan_button.clicked.connect(self.rescan)
        self.review_button.clicked.connect(self.show_review)
        self.import_button.clicked.connect(self.import_profile)
        self.export_button.clicked.connect(self.export_profile)
        self.reset_all_button.clicked.connect(self.reset_all)
        self.assign_button.clicked.connect(self.assign_project)
        self.save_button.clicked.connect(self.save)
        self.cancel_button.clicked.connect(self.cancel)
        self.choose_target_button.clicked.connect(self.choose_target)
        self.change_folder_button.clicked.connect(self.choose_target)
        self.profile_combo.activated.connect(self._on_profile_chosen)
        self.table.currentCellChanged.connect(lambda row, *_: self._show_details_for_row(row))

    def _build_rows(self) -> None:
        """Eine Gruppenzeile je Gruppe, darunter die Parameter aus `REGISTRY` - nichts ist je Parameter fest verdrahtet."""
        tr = self.tr_
        self._group_rows: Dict[str, int] = {}
        by_group: Dict[str, List[ParamDef]] = {key: [] for key, _ in GROUPS}
        for defn in self.session.working.registry.values():
            by_group[defn.group].append(defn)
        self._row_keys: Dict[int, str] = {}
        for group, _label in GROUPS:
            params = by_group[group]
            if not params:
                continue
            row = self.table.rowCount()
            self.table.insertRow(row)
            item = QtWidgets.QTableWidgetItem(tr(f"machine.group.{group}"))
            font = item.font()
            font.setBold(True)
            item.setFont(font)
            item.setFlags(QtCore.Qt.ItemIsEnabled)
            self.table.setItem(row, 0, item)
            self.table.setSpan(row, 0, 1, len(self.COLUMNS))
            self.table.setRowHeight(row, 26)
            for defn in params:
                row = self.table.rowCount()
                self.table.insertRow(row)
                self._rows[defn.key] = row
                self._row_keys[row] = defn.key
                name = QtWidgets.QTableWidgetItem(tr(defn.label_key))
                name.setToolTip(defn.key)
                self.table.setItem(row, 0, name)
                self.table.setRowHeight(row, 30)
                self.table.setItem(row, 1, QtWidgets.QTableWidgetItem(display_unit(tr, defn.unit)))
                for column in (2, 4, 5):
                    self.table.setItem(row, column, QtWidgets.QTableWidgetItem(""))
                if defn.user_editable:
                    holder = QtWidgets.QWidget()
                    layout = QtWidgets.QHBoxLayout(holder)
                    layout.setContentsMargins(2, 0, 2, 0)
                    layout.setSpacing(2)
                    edit = QtWidgets.QLineEdit()
                    edit.setObjectName(f"machine_user_{defn.key}")
                    edit.setPlaceholderText("")
                    edit.setMinimumHeight(22)
                    edit.setMaximumHeight(26)
                    reset = QtWidgets.QToolButton()
                    reset.setText("↺")
                    reset.setToolTip(tr("machine.btn.reset_one"))
                    reset.setObjectName(f"machine_reset_{defn.key}")
                    reset.setFixedSize(24, 24)
                    layout.addWidget(edit, 1)
                    layout.addWidget(reset)
                    self.table.setCellWidget(row, 3, holder)
                    self._edits[defn.key] = edit
                    edit.editingFinished.connect(lambda k=defn.key: self._on_user_edited(k))
                    edit.textEdited.connect(lambda _t, k=defn.key: self._on_text_typing(k))
                    reset.clicked.connect(lambda _=False, k=defn.key: self.reset_one(k))
                else:
                    item = QtWidgets.QTableWidgetItem("–")
                    item.setFlags(QtCore.Qt.ItemIsEnabled)
                    self.table.setItem(row, 3, item)

    # -- Anzeige ---------------------------------------------------------------------------------
    def refresh_all(self) -> None:
        self._building = True
        try:
            self._refresh_header()
            for key in self._rows:
                self._refresh_row(key)
            self._refresh_profile_combo()
            self._refresh_buttons()
        finally:
            self._building = False

    def _refresh_header(self) -> None:
        tr = self.tr_
        working = self.session.working
        reasons = [tr(f"machine.reason.{r}") for r in self.ctx.reasons]
        self.reasons_label.setText((tr("machine.dialog.reasons") + ":\n• " + "\n• ".join(reasons)) if reasons else "")
        self.reasons_label.setVisible(bool(reasons))
        self.name_edit.setText(working.name)
        index = max(0, self.kind_combo.findData(working.kind))
        self.kind_combo.blockSignals(True)
        self.kind_combo.setCurrentIndex(index)
        self.kind_combo.blockSignals(False)
        self.config_label.setText(working.target.ini_path or tr("machine.dialog.config_none"))
        self.scan_label.setText(format_time(working.target.last_scan_time, self._language()) or tr("machine.dialog.never"))
        self.version_label.setText(working.target.linuxcnc_version or "?")
        self.state_label.setText(self._state_text())

    def _state_text(self) -> str:
        tr = self.tr_
        working = self.session.working
        if self.is_new:
            return tr("machine.profile_state.new")
        connectivity = ident.profile_connectivity(working)
        if connectivity == "offline":
            return tr("machine.profile_state.offline")
        resolution = self.ctx.resolution
        if resolution is not None and resolution.kind == "changed":
            return tr("machine.profile_state.changed")
        if connectivity == "none" or self.ctx.candidate is None:
            return tr("machine.profile_state.profile_only")
        return tr("machine.profile_state.ok")

    def _refresh_row(self, key: str) -> None:
        tr = self.tr_
        defn = self.session.working.registry[key]
        ev = self.session.working.evaluate(key)
        row = self._rows[key]
        machine_text = format_value(tr, defn, ev.machine_value)
        if ev.machine_value is not None and ev.machine_reliability not in (None, "ini", "live"):
            machine_text += "  (" + tr(f"machine.rel.{ev.machine_reliability}") + ")" if ev.machine_reliability in ("stored", "ini_inconsistent") else ""
        self.table.item(row, 2).setText(machine_text)
        self.table.item(row, 2).setToolTip(machine_text)
        self.table.item(row, 4).setText(format_value(tr, defn, ev.value) + ("" if ev.value is None or ev.proven else "  *"))
        error = self._errors.get(key)
        absent = not error and self._axis_absent(key)
        status = (tr(f"machine.status.{STATUS_INVALID}") + f": {error}") if error else (tr("machine.status.axis_absent") if absent
                                                                                     else tr(f"machine.status.{ev.status}"))
        symbol = _SYMBOLS[STATUS_INVALID] if error else ("–" if absent else _SYMBOLS.get(ev.status, "?"))
        self.table.item(row, 5).setText(f"{symbol} {status}")
        self.table.item(row, 5).setToolTip(f"{symbol} {status}")
        # Farben zusaetzlich zu Symbol und Text (nie nur Farbe)
        bad = bool(error) or ev.status in (STATUS_USER_EXCEEDS, STATUS_INVALID)
        for column in (2, 4, 5):
            item = self.table.item(row, column)
            background, foreground = (_RED if bad and column == 5 else (_AMBER if ev.status == STATUS_AUTO_INCONSISTENT and column in (2, 5) else (_GRAY if ev.status == STATUS_UNKNOWN else ("", ""))))
            item.setBackground(QtGui.QBrush(QtGui.QColor(background)) if background else QtGui.QBrush())
            item.setForeground(QtGui.QBrush(QtGui.QColor(foreground)) if foreground else QtGui.QBrush())
        edit = self._edits.get(key)
        if edit is not None:
            user = ev.user_value
            if key not in self._errors and not edit.hasFocus():
                text = "" if user is None else format_value(tr, defn, user).replace(" … ", " .. ")
                if edit.text() != text:
                    edit.setText(text)
            edit.setStyleSheet("background:#ffd9d9; color:#7a0000; border:1px solid #b00000;" if bad else "")
            edit.setToolTip(self._error_text(error) if error else "")
        self.table.item(row, 0).setBackground(QtGui.QBrush(QtGui.QColor("#ffd9d9")) if bad else QtGui.QBrush())
        self.table.item(row, 0).setForeground(QtGui.QBrush(QtGui.QColor("#7a0000")) if bad else QtGui.QBrush())
        if row == self.table.currentRow():
            self._show_details_for_row(row)

    def _language(self) -> str:
        return getattr(self.ctx, "lang", None) or "de"

    def _axis_absent(self, key: str) -> bool:
        """Achse nachweislich nicht vorhanden (`axes.<a>.present` = nein): ihre Parameter sind dann nicht "unbekannt", sondern
        gegenstandslos."""
        parts = key.split(".")
        if len(parts) != 3 or parts[0] != "axes" or parts[2] == "present":
            return False
        present = self.session.working.evaluate(f"axes.{parts[1]}.present")
        return present.value is False and present.machine_value is False

    def _status_text(self, key: str, ev) -> str:
        if self._axis_absent(key):
            return self.tr_("machine.status.axis_absent")
        return self.tr_(f"machine.status.{ev.status}")

    def _error_text(self, code: Optional[str]) -> str:
        if not code:
            return ""
        text = self.tr_(f"machine.err.{code}")
        return text if not text.startswith("machine.err.") else self.tr_("machine.err.unknown")

    def _show_details_for_row(self, row: int) -> None:
        key = self._row_keys.get(row)
        if key is None:
            self.details.setText(self.tr_("machine.details.hint"))
            return
        tr = self.tr_
        working = self.session.working
        defn = working.registry[key]
        ev = working.evaluate(key)
        record = working.records.get(key)
        auto = record.auto if record else None
        lines = [f"{tr(defn.label_key)}  [{defn.key}]  {display_unit(tr, defn.unit)}"]
        lines.append(f"{tr('machine.details.machine')}: {format_value(tr, defn, ev.machine_value)}  –  "
                     + (tr(f"machine.rel.{ev.machine_reliability}") if ev.machine_reliability else tr("machine.rel.unknown")))
        if auto is not None:
            lines.append(f"{tr('machine.details.source')}: {auto.source_type}: {auto.source_ref}" + (f"  ({format_time(auto.read_at, self._language())})" if auto.read_at else ""))
        lines.append(f"{tr('machine.details.user')}: {format_value(tr, defn, ev.user_value)}")
        lines.append(f"{tr('machine.details.status')}: {self._status_text(key, ev)}")
        if ev.flags:
            lines.append(", ".join(tr(f"machine.flag.{flag}") for flag in ev.flags))
        self.details.setText("\n".join(lines))

    def _refresh_buttons(self) -> None:
        standalone = self.mode == "standalone"
        self.profile_row_widget.setVisible(True)
        self.profile_combo.setEnabled(standalone)
        self.choose_target_button.setVisible(standalone)
        self.change_folder_button.setVisible(standalone)
        self.assign_button.setVisible(self.ctx.assign_project is not None)
        self.review_button.setEnabled(True)
        self.rescan_button.setEnabled(self.ctx.scan_provider is not None)
        self.export_button.setEnabled(True)

    def _refresh_profile_combo(self) -> None:
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        entries = [e for e in self.store.list_profiles() if e.status == "ok"]
        current = self.session.working.id
        for entry in entries:
            self.profile_combo.addItem(entry.name or entry.id, entry.id)
        if all(self.profile_combo.itemData(i) != current for i in range(self.profile_combo.count())):
            self.profile_combo.addItem(f"{self.session.working.name} ({self.tr_('machine.profile_state.new')})", current)
        self.profile_combo.setCurrentIndex(max(0, self.profile_combo.findData(current)))
        self.profile_combo.blockSignals(False)

    def set_message(self, text: str) -> None:
        self.message.setText(text)

    # -- Eingaben ------------------------------------------------------------------------------------
    def _on_text_typing(self, key: str) -> None:
        if key in self._errors:
            del self._errors[key]
            edit = self._edits[key]
            edit.setStyleSheet("")
            edit.setToolTip("")

    def _on_user_edited(self, key: str) -> None:
        if self._building:
            return
        text = self._edits[key].text()
        ok, code, _ev = self.session.set_user_text(key, text)
        if ok:
            self._errors.pop(key, None)
            self.set_message("")
        else:
            self._errors[key] = code
            self.set_message(self.tr_("machine.msg.invalid_value", param=self.tr_(REGISTRY[key].label_key if key in REGISTRY else key), reason=self._error_text(code)))
        self._refresh_row(key)

    def set_user_text(self, key: str, text: str) -> None:
        """Programmatisch wie eine Eingabe im Feld (Tests/Skripte)."""
        edit = self._edits[key]
        edit.setText(text)
        self._on_user_edited(key)

    def reset_one(self, key: str) -> None:
        self._errors.pop(key, None)
        self.session.clear_user(key)
        self._edits[key].setText("")
        self._refresh_row(key)

    def reset_all(self) -> None:
        if not self.hooks.ask_yes_no(self, self.tr_("machine.btn.reset_all"), self.tr_("machine.msg.reset_all_confirm")):
            return
        self._errors.clear()
        self.session.clear_all_user()
        for key, edit in self._edits.items():
            edit.setText("")
        self.refresh_all()

    def _on_name_edited(self) -> None:
        if self._building:
            return
        try:
            self.session.rename(self.name_edit.text())
        except Exception:
            self.name_edit.setText(self.session.working.name)

    def _on_kind_changed(self, _index: int) -> None:
        if self._building:
            return
        self.session.set_kind(self.kind_combo.currentData())

    # -- Ermittlung ----------------------------------------------------------------------------------
    def rescan(self) -> None:
        tr = self.tr_
        if self.ctx.scan_provider is None:
            return
        scan = self.ctx.scan_provider(self.ctx.candidate)
        report = self.session.apply_scan(self.manager, scan, self.ctx.candidate if scan.usable else None)
        self.refresh_all()
        notes: List[str] = []
        if scan.outcome == mm.SCAN_UNREACHABLE:
            notes.append(tr("machine.msg.scan_unreachable"))
        elif scan.outcome == mm.SCAN_INVALID:
            first = scan.static.errors()[0].message if scan.static.errors() else "?"
            notes.append(tr("machine.msg.scan_invalid", error=first))
        else:
            notes.append(tr("machine.msg.scan_done", changed=len(report.changed), added=len(report.added), unavailable=len(report.unavailable)))
            if scan.outcome == mm.SCAN_PARTIAL:
                notes.append(tr("machine.msg.scan_partial"))
            if scan.conflicts:
                notes.append(tr("machine.msg.scan_conflicts", count=len(scan.conflicts)))
            if report.new_exceedances:
                notes.append(tr("machine.msg.new_exceedances", count=len(report.new_exceedances)))
        if scan.runtime_note:
            notes.append(tr("machine.msg.runtime_unavailable"))
        self.set_message("\n".join(notes))

    # -- Pruefen/Speichern ---------------------------------------------------------------------------------
    def review_text(self) -> List[str]:
        tr = self.tr_
        rows = []
        for change in self.session.changes():
            defn = self.session.working.registry[change.key]
            rows.append(tr("machine.review.row", param=tr(defn.label_key), kind=tr(f"machine.review.{change.kind}"),
                           old=format_value(tr, defn, change.old), new=format_value(tr, defn, change.new)))
        return rows

    def show_review(self) -> None:
        rows = self.review_text()
        self.hooks.info(self, self.tr_("machine.review.title"), "\n".join(rows) if rows else self.tr_("machine.review.empty"))

    def _confirmation_rows(self, exceeding: Sequence[EffectiveValue]) -> List[str]:
        tr = self.tr_
        rows = []
        for ev in exceeding:
            defn = self.session.working.registry[ev.key]
            unit = f" {defn.unit}" if defn.unit else ""
            rows.append(tr("machine.confirm.row", param=tr(defn.label_key), machine=format_value(tr, defn, ev.machine_value) + unit,
                           user=format_value(tr, defn, ev.user_value) + unit, kind=tr(f"machine.confirm.kind.{defn.kind}")))
        return rows

    def save(self) -> bool:
        """Speichern: ungueltige Eingaben blockieren; Ueberschreitungen brauchen die ausdrueckliche Bestaetigung."""
        tr = self.tr_
        working = self.session.working
        blocking = [tr(working.registry[key].label_key) for key in self._errors] + \
                   [tr(working.registry[ev.key].label_key) for ev in self.session.invalid() if ev.key not in self._errors]
        if blocking:
            self.hooks.warn(self, tr("machine.dialog.title"), tr("machine.msg.invalid_blocking", params="\n".join(blocking)))
            return False
        if self.kind_combo.currentData() != working.kind or not working.target.extra.get("kind_confirmed"):
            self.session.set_kind(self.kind_combo.currentData())
        try:
            self.session.rename(self.name_edit.text())
        except Exception:
            self.hooks.warn(self, tr("machine.dialog.title"), tr("machine.msg.save_failed", error="name"))
            return False
        pending = self.session.pending_confirmations()
        acknowledged: List[str] = []
        if pending:
            if not self.hooks.confirm_exceedances(self, tr("machine.confirm.title"), tr("machine.confirm.text"), self._confirmation_rows(pending),
                                                 tr("machine.confirm.save"), tr("machine.btn.cancel")):
                return False
            acknowledged = [ev.key for ev in pending]
        if not self.session.save(acknowledged):
            self.hooks.warn(self, tr("machine.dialog.title"), tr("machine.msg.save_failed", error=self.session.last_error or "?"))
            self.set_message(tr("machine.msg.save_failed", error=self.session.last_error or "?"))
            return False
        if self.mode == "standalone" and self.ctx.candidate is not None:
            self.manager.confirm_standalone_target(self.ctx.candidate.ini_path, self.session.working.id)
        self.is_new = False
        self.refresh_all()
        self.accept()
        return True

    def cancel(self) -> None:
        if (self.session.dirty or self._errors) and not self.hooks.ask_yes_no(self, self.tr_("machine.dialog.title"), self.tr_("machine.msg.discard_changes")):
            return
        self.reject()

    # -- Import / Export ---------------------------------------------------------------------------------------
    def import_profile(self) -> None:
        tr = self.tr_
        path = self.hooks.open_file(self, tr("machine.import.title"), tr("machine.file.filter"))
        if not path:
            return
        try:
            incoming = read_profile_file(path)
            if self.store.path_for(incoming.id).exists() and not self.hooks.ask_yes_no(self, tr("machine.import.title"), tr("machine.import.conflict")):
                return                                      # ein vorhandenes Profil mit gleicher Kennung wird nie ueberschrieben
            imported = self.store.import_profile(path)
        except (ProfileFileError, OSError, ValueError) as exc:
            self.hooks.warn(self, tr("machine.import.title"), tr("machine.import.failed", error=str(exc)))
            return
        self.hooks.info(self, tr("machine.import.title"), tr("machine.import.done", name=imported.name))
        if self.mode == "standalone":
            self._switch_to(self.store.load(imported.id))
        else:
            self._refresh_profile_combo()                     # eingebettet: die aktive Maschine wird nicht ersetzt

    def export_profile(self) -> None:
        tr = self.tr_
        working = self.session.working
        path = self.hooks.save_file(self, tr("machine.export.title"), tr("machine.file.filter"), f"{working.name}.json")
        if not path:
            return
        if os.path.exists(path) and not self.hooks.ask_yes_no(self, tr("machine.export.title"), tr("machine.export.exists")):
            return
        try:
            atomic_write_json(path, working.to_dict())
        except Exception as exc:
            self.hooks.warn(self, tr("machine.export.title"), tr("machine.export.failed", error=str(exc)))
            return
        self.set_message(tr("machine.export.done", path=path))

    # -- Standalone: Zielmaschine und Profilwechsel ------------------------------------------------------------------
    def _confirm_discard(self) -> bool:
        return not (self.session.dirty or self._errors) or self.hooks.ask_yes_no(self, self.tr_("machine.dialog.title"), self.tr_("machine.msg.discard_changes"))

    def _switch_to(self, profile: MachineProfile, candidate: Optional[ident.TargetCandidate] = None, is_new: bool = False) -> None:
        self.session = mm.ProfileEditSession(self.store, profile)
        self.is_new = is_new
        self._errors.clear()
        if candidate is not None:
            self.ctx.candidate = candidate
            self.ctx.resolution = ident.resolve_target(candidate, self.manager.valid_profiles()) if not is_new else None
        self.refresh_all()

    def _on_profile_chosen(self, _index: int) -> None:
        if self.mode != "standalone":
            self.set_message(self.tr_("machine.msg.embedded_locked"))
            self._refresh_profile_combo()
            return
        profile_id = self.profile_combo.currentData()
        if profile_id == self.session.working.id or not self._confirm_discard():
            self._refresh_profile_combo()
            return
        try:
            profile = self.store.load(profile_id)
        except ProfileFileError as exc:
            self.hooks.warn(self, self.tr_("machine.dialog.title"), str(exc))
            self._refresh_profile_combo()
            return
        candidate = None
        if profile.target.ini_path and os.path.isfile(profile.target.ini_path):
            candidate = ident.candidate_from_ini(profile.target.ini_path, origin="standalone", linuxcnc_version=self.manager.linuxcnc_version)
        self.ctx.candidate = candidate
        self._switch_to(profile, candidate)

    def choose_target(self) -> None:
        """Standalone: Konfigurationsordner waehlen, INI auswaehlen (bei mehreren), Profil zuordnen oder neu anlegen."""
        tr = self.tr_
        if self.mode != "standalone":
            self.set_message(tr("machine.msg.embedded_locked"))
            return
        folder = self.hooks.choose_directory(self, tr("machine.target.pick_folder"))
        if not folder or not self._confirm_discard():
            return
        suitable, _rejected = self.manager.choose_standalone_folder(folder)
        if not suitable:
            self.hooks.warn(self, tr("machine.dialog.title"), tr("machine.target.none_found"))
            return
        if len(suitable) == 1:
            ini = suitable[0]
        else:
            index = self.hooks.choose_item(self, tr("machine.dialog.title"), tr("machine.target.pick_ini"), [os.path.basename(p) for p in suitable])
            if index is None:
                return
            ini = suitable[index]
        candidate = ident.candidate_from_ini(ini, origin="standalone", linuxcnc_version=self.manager.linuxcnc_version)
        profiles = self.manager.valid_profiles()
        resolution = ident.resolve_target(candidate, profiles)
        self.ctx.candidate, self.ctx.resolution = candidate, resolution
        if resolution.kind in ("match", "changed"):
            self._switch_to(self.store.load(resolution.profile_id), candidate)
        elif resolution.kind == "ambiguous":
            names = [next(p.name for p in profiles if p.id == pid) for pid in resolution.candidates] + [tr("machine.btn.new_profile")]
            self.set_message(tr("machine.msg.ambiguous"))
            index = self.hooks.choose_item(self, tr("machine.dialog.title"), tr("machine.msg.ambiguous"), names)
            if index is None:
                return
            if index < len(resolution.candidates):
                self._switch_to(self.store.load(resolution.candidates[index]), candidate)
            else:
                self._switch_to(self.manager.new_profile_for(candidate), candidate, is_new=True)
        else:
            self._switch_to(self.manager.new_profile_for(candidate), candidate, is_new=True)
        self.set_message(tr("machine.target.selected", path=candidate.ini_path))

    # -- Projekt ------------------------------------------------------------------------------------------------------------
    def assign_project(self) -> None:
        if self.ctx.assign_project is None:
            return
        if self.is_new or self.session.dirty:
            if not self.save():
                return
        self.ctx.assign_project(self.session.working)
        self.set_message(self.tr_("machine.msg.project_assigned", name=self.session.working.name))


# ---------------------------------------------------------------------------
# Panel-Anbindung
# ---------------------------------------------------------------------------

def _tr_for(handler) -> Translate:
    from .ui_helpers import current_language
    return make_translator(current_language(handler))


def _is_headless_platform() -> bool:
    try:
        return QtWidgets.QApplication.platformName() in ("offscreen", "minimal")
    except Exception:
        return True


def machine_mode(handler) -> str:
    forced = getattr(handler, "_machine_mode_override", None)
    if forced in mm.MODES:
        return forced
    return "embedded" if (os.environ.get("INI_FILE_NAME") or "").strip() else "standalone"


def get_manager(handler) -> mm.MachineProfileManager:
    manager = getattr(handler, "_machine_manager", None)
    if manager is None:
        from .machine_store import default_profile_root
        root = getattr(handler, "_machine_store_root", None)
        store = MachineProfileStore(root if root is not None else default_profile_root())
        env = getattr(handler, "_machine_env", None)
        manager = mm.MachineProfileManager(store, machine_mode(handler), env=env, linuxcnc_version=_linuxcnc_version())
        handler._machine_manager = manager
    return manager


def _linuxcnc_version() -> Optional[str]:
    import subprocess
    try:
        out = subprocess.run(["dpkg-query", "-W", "-f=${Version}", "linuxcnc-uspace"], capture_output=True, text=True, timeout=3)
        return out.stdout.strip() or None
    except Exception:
        return None


def _language_of(handler) -> str:
    try:
        from .ui_helpers import current_language
        return current_language(handler) or "de"
    except Exception:
        return "de"


def get_stat(handler):
    """Schreibgeschuetzter `linuxcnc.stat()` des Panels (nur Lesen, sendet nichts). Wird erst bei Bedarf und nur in einer
    eingebetteten LinuxCNC-Sitzung (`INI_FILE_NAME`) angelegt und am Panel gemerkt; ohne Modul/Sitzung `None`. Erst damit sind
    Laufzeitwerte, laufendes Programm (Rueckstellen von Dialogen) und der G54-Nullpunkt fuer die Pruefung verfuegbar."""
    stat = getattr(handler, "_machine_stat", None)
    if stat is not None:
        return stat
    if not (os.environ.get("INI_FILE_NAME") or "").strip():
        return None
    try:
        import linuxcnc  # type: ignore
        stat = linuxcnc.stat()
        stat.poll()
    except Exception:
        return None
    handler._machine_stat = stat
    return stat


def _stat_ini(handler) -> Optional[str]:
    stat = get_stat(handler)
    if stat is None:
        return None
    try:
        stat.poll()
        return stat.ini_filename
    except Exception:
        return None


def _scan_provider(handler) -> Callable[[Optional[ident.TargetCandidate]], mm.ScanResult]:
    def provide(candidate):
        manager = get_manager(handler)
        if candidate is None:
            return mm.scan_configuration("")
        return mm.scan_configuration(candidate.ini_path, stat=get_stat(handler), use_runtime=manager.mode == "embedded",
                                     runtime_ini=None)
    return provide


def install_machine_profile_ui(handler, layout) -> None:
    """Zeile "Zielmaschine" (Status + Schaltflaeche) im Programm-Reiter; idempotent."""
    if layout is None or getattr(handler, "btn_machine_profile", None) is not None:
        return
    status = QtWidgets.QLabel("")
    status.setObjectName("label_machine_profile_status_value")
    status.setWordWrap(True)
    button = QtWidgets.QPushButton("")
    button.setObjectName("btn_machine_profile")
    holder = QtWidgets.QWidget()
    row = QtWidgets.QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(status, 1)
    row.addWidget(button)
    label = QtWidgets.QLabel("")
    label.setObjectName("label_machine_profile_status")
    layout.insertRow(0, label, holder)
    handler.btn_machine_profile = button
    handler.label_machine_profile_status = label
    handler.label_machine_profile_status_value = status
    button.clicked.connect(lambda: open_machine_profile_dialog(handler))
    translate_machine_row(handler)
    refresh_machine_status(handler)


def translate_machine_row(handler) -> None:
    tr = _tr_for(handler)
    for name, key in (("btn_machine_profile", "text.btn_machine_profile"), ("label_machine_profile_status", "text.label_machine_profile_status")):
        widget = getattr(handler, name, None)
        if widget is not None:
            widget.setText(tr(key))
    button = getattr(handler, "btn_machine_profile", None)
    if button is not None:
        button.setToolTip(tr("tooltip.btn_machine_profile"))


def machine_status_text(handler) -> str:
    tr = _tr_for(handler)
    profile = getattr(handler, "_machine_profile", None)
    state = getattr(handler, "_machine_state", "")
    if state == "target_unknown":
        text = tr("machine.line.target_unknown")
    elif profile is None:
        text = tr("machine.line.none")
    elif state == "offline":
        text = tr("machine.line.offline", name=profile.name)
    else:
        text = tr("machine.line.profile", name=profile.name, kind=tr(f"machine.kind.{profile.kind}"))
    project = project_status_text(handler)
    return text + ("\n" + project if project else "")


def project_status_text(handler) -> str:
    status = getattr(handler, "_machine_project_status", None)
    if status is None:
        return ""
    tr = _tr_for(handler)
    name = (status.ref or {}).get("profile_name") or ""
    key = f"machine.project.{status.status}"
    text = tr(key, name=name)
    return text if not text.startswith("machine.project.") else ""


def refresh_machine_status(handler) -> None:
    label = getattr(handler, "label_machine_profile_status_value", None)
    if label is None:
        return
    text = machine_status_text(handler)
    label.setText(text)
    from .ui_dirty import make_label_readable
    make_label_readable(label, text + "\n\n" + _tr_for(handler)("machine.project.disclaimer"))


def _known_ids(manager) -> List[str]:
    return [p.id for p in manager.valid_profiles()]


def current_machine_limits(handler):
    """Wirksame Maschinengrenzen fuer die Pruefung: aus dem aktiven bzw. dem Projekt zugeordneten Profil ueber
    `MachineProfileManager.machine_context()`. `None`, solange das Profilsystem in diesem Panel nicht aktiv ist (z. B. Tests ohne
    Maschinenprofil) - dann laeuft die Erzeugung ohne Maschinenpruefung. Ein aktives System ohne Profil liefert `MachineLimits.unknown()`."""
    from .machine_limits import MachineLimits
    forced = getattr(handler, "_machine_limits_override", None)
    if forced is not None:
        return forced
    profile = getattr(handler, "_machine_profile", None)
    if profile is None and not getattr(handler, "_machine_state", ""):
        return None
    if profile is None:
        return MachineLimits.unknown()
    try:
        return MachineLimits.from_context(get_manager(handler).machine_context(profile, stat_ini=_stat_ini(handler)))
    except Exception:       # nie fatal: ohne belastbare Grenzen gilt die Pruefung als nicht moeglich
        return MachineLimits.unknown()


_IDENTITY_3X3 = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)


def _is_rotated(stat) -> bool:
    """Koordinatensystem gedreht (G10 L2 R, G68)? `rotation_xy` ist ein Winkel (Grad); `g68_rotation` ist in LinuxCNC 2.10 eine
    3x3-Drehmatrix (Einheitsmatrix = nicht gedreht), in aelteren Staenden ein Skalar. Vorher scheiterte `float(<Matrix>)`, der Fehler
    wurde verschluckt und der Werkstuecknullpunkt galt immer als unbekannt. Unlesbare Werte gelten vorsichtig als gedreht."""
    try:
        if abs(float(getattr(stat, "rotation_xy", 0.0) or 0.0)) > 1e-9:
            return True
        value = getattr(stat, "g68_rotation", 0.0)
        if value is None:
            return False
        if isinstance(value, (tuple, list)):
            numbers = [float(v) for v in value]
            if len(numbers) == 9:
                return any(abs(a - b) > 1e-9 for a, b in zip(numbers, _IDENTITY_3X3))
            return any(abs(v) > 1e-9 for v in numbers)
        return abs(float(value or 0.0)) > 1e-9
    except Exception:
        return True


def current_work_offsets(handler) -> Dict[str, float]:
    """Werkstuecknullpunkt G54 (radial X, Z) aus dem Maschinenzustand; leer, wenn unbekannt. Nur Lesen.

    Die Python-Schnittstelle `linuxcnc.stat` liefert nur das AKTIVE Koordinatensystem (`g5x_index`, `g5x_offset`), `g92_offset`
    (aktives G92) und Drehungen (`rotation_xy`, `g68_rotation`); die gespeicherten Offsets von G55-G59.3 stehen nur in der
    Parameterdatei (beim Beenden bzw. Programmende geschrieben, daher nicht zuverlaessig aktuell) und werden NICHT gelesen. Deshalb:

    * G54 aktiv: Offset = G54 + aktives G92 (ein aktives G92 wird beruecksichtigt);
    * gedrehtes Koordinatensystem (G10 L2 R / G68): Offset nicht einfach additiv -> unbekannt;
    * anderes Koordinatensystem aktiv: unbekannt (die Maschinenpruefung meldet das als nicht pruefbar).

    Die Werkzeugtabelle liest die Generatorschicht selbst aus den Programmeinstellungen."""
    forced = getattr(handler, "_work_offsets_override", None)
    if forced is not None:
        return dict(forced)
    stat = get_stat(handler)
    if stat is None:
        return {}
    try:
        stat.poll()
        if int(getattr(stat, "g5x_index", 0)) != 1:
            return {}
        if _is_rotated(stat):
            return {}
        offset = stat.g5x_offset
        shift = getattr(stat, "g92_offset", None) or (0.0,) * 9
        return {"work_offset_x": float(offset[0]) + float(shift[0]), "work_offset_z": float(offset[2]) + float(shift[2])}
    except Exception:
        return {}


def update_project_status(handler) -> None:
    """Vergleicht die Projektreferenz mit der aktiven Zielmaschine (nur Anzeige; aendert nichts)."""
    try:
        manager = get_manager(handler)
        ref = getattr(handler, "_machine_ref", None)
        profile = getattr(handler, "_machine_profile", None)
        candidate = getattr(handler, "_machine_candidate", None)
        reachable = bool(profile and ident.profile_connectivity(profile) != "offline")
        handler._machine_project_status = proj.compare_project_ref(
            ref, active_profile=profile, active_fingerprint=candidate.fingerprint.value if candidate else None,
            known_profile_ids=_known_ids(manager), active_reachable=reachable)
    except Exception:
        handler._machine_project_status = None
    refresh_machine_status(handler)


def assign_machine_to_project(handler, profile: MachineProfile) -> None:
    """Bewusste (Neu-)Zuordnung des Projekts; Bearbeitungsschritte und Eingaben bleiben unveraendert."""
    new_ref = proj.machine_ref_from_profile(profile)
    if getattr(handler, "_machine_ref", None) == new_ref:
        return
    handler._machine_ref = new_ref
    handler._machine_profile = profile
    try:
        from .ui_dirty import mark_dirty
        mark_dirty(handler, program=True)
    except Exception:
        pass
    update_project_status(handler)
    _announce_recheck(handler)


def _announce_recheck(handler) -> None:
    """Nach Profilwechsel/-aenderung: Ergebnis der Maschinenpruefung in der Statuszeile (aendert nichts am Projekt)."""
    try:
        from .ui_machine_check import announce_recheck
        announce_recheck(handler)
    except Exception:
        pass


def assign_active_machine_to_project(handler) -> None:
    """Neues Programm: der aktiven Maschine zuordnen (nur wenn ein Profil aktiv ist; sonst keine Referenz)."""
    profile = getattr(handler, "_machine_profile", None)
    handler._machine_ref = proj.machine_ref_from_profile(profile) if profile is not None else None
    update_project_status(handler)


def on_project_loaded(handler, program_data) -> None:
    """Nach dem Laden: Referenz uebernehmen (alte Projekte: keine) und Abgleich anzeigen. Aendert nie die Datei."""
    from .storage import extract_machine_ref
    handler._machine_ref = extract_machine_ref(program_data)
    update_project_status(handler)
    machine_event(handler, "project_loaded")
    _announce_recheck(handler)


def machine_event(handler, reason: str) -> Optional[str]:
    """Ereignisbezogene Profilaktualisierung: bei einem Ereignis (Projekt geladen, ...) wird nur geprueft, ob das Profil noch zur
    aktiven Konfiguration passt - keine Dauerueberwachung, kein Start/Stopp von LinuxCNC. Laeuft gerade ein NC-Programm, wird nichts
    geoeffnet oder geaendert (`handler._machine_deferred` merkt sich den Bedarf bis zum naechsten Ereignis). Derselbe Anlass oeffnet das
    Popup pro Panelstart nur einmal. Rueckgabe: `deferred`, die Aktion der Start-Entscheidung oder `None` (Profilsystem inaktiv/Fehler)."""
    if getattr(handler, "_machine_manager", None) is None or not getattr(handler, "_machine_state", ""):
        return None
    try:
        if program_is_running(handler):
            handler._machine_deferred = reason
            return "deferred"
        handler._machine_deferred = None
        manager = get_manager(handler)
        decision = manager.startup_decision(stat_ini=_stat_ini(handler), busy=False)
        key = (tuple(decision.reasons), decision.candidate.fingerprint.value if decision.candidate else None)
        handler._machine_candidate = decision.candidate
        handler._machine_state = decision.status
        handler._machine_decision = decision
        if decision.action == "open_dialog":
            if key != getattr(handler, "_machine_event_key", None):
                handler._machine_event_key = key
                handler._machine_profile = decision.profile
                update_project_status(handler)
                open_machine_profile_dialog(handler, decision)
        else:
            handler._machine_event_key = None
        return decision.action
    except Exception as exc:         # nie fatal fuer das Panel
        try:
            handler._log(f"[LatheEasyStep] machine profile event {reason} failed: {exc}", level="warning")
        except Exception:
            pass
        return None


def program_is_running(handler) -> bool:
    stat = get_stat(handler)
    if stat is None:
        return False
    try:
        return reader.read_runtime(stat).program_running
    except Exception:
        return False


def startup_machine_profile(handler, *, force: bool = False) -> Optional[mm.StartupDecision]:
    """Beim Start: Zielmaschine erkennen, Profil laden, Popup nur bei Bedarf oeffnen. Nie fatal fuer das Panel.

    Ohne echte Bildschirmplattform (offscreen/minimal, z. B. Tests) passiert beim Start nichts - kein Lesen des
    Benutzerprofilordners, kein Popup - ausser mit `force=True` bzw. `LES_MACHINE_PROFILE_AUTOSTART=1`."""
    if not force and _is_headless_platform() and os.environ.get("LES_MACHINE_PROFILE_AUTOSTART") != "1":
        return None
    try:
        manager = get_manager(handler)
        decision = manager.startup_decision(stat_ini=_stat_ini(handler), busy=program_is_running(handler))
        handler._machine_candidate = decision.candidate
        handler._machine_profile = decision.profile
        handler._machine_state = decision.status
        handler._machine_decision = decision
        update_project_status(handler)
        if decision.action == "open_dialog":
            lock = mm.StartupDialogLock(str(getattr(manager.store, "root", "") or ""))
            if lock.acquire():
                try:
                    open_machine_profile_dialog(handler, decision)
                finally:
                    lock.release()
            else:
                decision.action = "defer"          # ein anderer Prozess zeigt das Popup bereits
                try:
                    handler._log("[LatheEasyStep] machine profile dialog already open in another process - not shown twice", level="info")
                except Exception:
                    pass
        return decision
    except Exception as exc:        # das Panel muss auch ohne Maschinenprofil nutzbar bleiben
        try:
            handler._log(f"[LatheEasyStep] machine profile startup failed: {exc}", level="warning")
        except Exception:
            pass
        return None


def open_machine_profile_dialog(handler, decision: Optional[mm.StartupDecision] = None, *, hooks: Optional[DialogHooks] = None,
                                run: bool = True) -> Optional[MachineProfileDialog]:
    """Oeffnet das Popup (Schaltflaeche oder automatisch). Mit `run=False` wird der Dialog nur erzeugt (Tests)."""
    manager = get_manager(handler)
    if decision is None:
        decision = manager.startup_decision(stat_ini=_stat_ini(handler))
    candidate, resolution = decision.candidate, decision.resolution
    profile = decision.profile
    is_new = False
    tr = _tr_for(handler)
    parent = getattr(handler, "root_widget", None) or getattr(handler, "w", None)
    hooks = hooks or getattr(handler, "_machine_dialog_hooks", None) or DialogHooks()
    if profile is None:
        if candidate is not None and resolution is not None and resolution.kind == "ambiguous":
            profiles = {p.id: p for p in manager.valid_profiles()}
            names = [profiles[pid].name for pid in resolution.candidates if pid in profiles] + [tr("machine.btn.new_profile")]
            index = hooks.choose_item(parent, tr("machine.dialog.title"), tr("machine.msg.ambiguous"), names)
            if index is None:
                return None
            if index < len(names) - 1:
                profile = profiles[resolution.candidates[index]]
        if profile is None and candidate is not None:
            profile = manager.new_profile_for(candidate)
            is_new = True
        elif profile is None:
            profile = MachineProfile.new(tr("machine.dialog.title"))
            is_new = True
    session = mm.ProfileEditSession(manager.store, profile)
    context = DialogContext(manager=manager, candidate=candidate, resolution=resolution, reasons=decision.reasons,
                            scan_provider=_scan_provider(handler) if candidate is not None else None, is_new=is_new,
                            assign_project=lambda p: assign_machine_to_project(handler, p), lang=_language_of(handler))
    dialog = MachineProfileDialog(parent, session, context, tr, hooks)
    handler._machine_dialog = dialog
    if not run:
        return dialog
    result = dialog.exec_()
    handler._machine_dialog = None
    if result == QtWidgets.QDialog.Accepted:
        handler._machine_profile = dialog.session.working
        handler._machine_state = "ok"
        if candidate is not None:
            handler._machine_candidate = candidate
        update_project_status(handler)
        _announce_recheck(handler)
    return dialog
