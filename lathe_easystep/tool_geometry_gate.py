"""Werkzeugwarnungen mit ausdruecklicher Bestaetigung durch den Bediener (Qt-frei), 19J.

Grundregel: der Bediener waehlt das Werkzeug. Werkzeugbezogene Befunde - die Werkzeugdaten der
LinuxCNC-Tabelle reichen fuer eine Pruefung nicht aus (I/J/Q fehlen oder widersprechen sich) ODER die
Pruefung erkennt einen Widerspruch zwischen Werkzeug und Bearbeitung (Schneidenlage, Plattenkoerper,
Plattenbreite, Kollision des Gewindewerkzeugs ...) - sperren nicht endgueltig: sie laufen ueber
`gate_unverified()`, werden in EINEM Dialog erklaert und gelten nach Bestaetigung fuer genau diesen
Programmstand. Danach wird der NC-Code mit unveraenderten Werkzeugdaten erzeugt; die bestaetigten
Befunde stehen als WARN-Kommentare im Programm. Grund `conflict`: erkannter Widerspruch (der Befund
traegt die Parameter der Meldung); die uebrigen Gruende: Daten fuer die Pruefung unvollstaendig.

Alle anderen Ablehnungen bleiben gewoehnliche Fehler ohne Freigabe: ungueltige oder fehlende Parameter,
NC-Geometrie, die LinuxCNC nicht ausfuehren kann, Futter-Sperrzone (Maschinenschutz) und Fahrwege, die
unabhaengig vom Werkzeug ins Material fuehren (Eingabe-/Geometriefehler, keine Werkzeugwahl).
Datengrundlage sind ausschliesslich die Werte der Werkzeugtabelle; ISO-/Halterangaben im Kommentar
und die Geometrie des Werkzeugpiktogramms (`tool_pictogram`) werden hier nie verwendet (Test: keine
Importe in den Generatormodulen).

Freigabe: `generate_program_gcode` kennt drei Modi ueber `program_settings["unverified_geometry_ack"]`:
- fehlt / None ("strict"): B-Pruefungen werfen `UnverifiedToolGeometryError` (gleicher Schluessel und
  gleiche Meldung wie bisher, nur eine Unterklasse von `LocalizedValueError`).
- "collect": B-Pruefungen werden protokolliert, die nicht durchfuehrbare Pruefung entfaellt, die
  Erzeugung laeuft weiter - nur um alle Befunde zu sammeln (Ergebnis wird nie geschrieben).
- Freigabe-Token (String): wie "collect", aber am Ende muss der Fingerabdruck von Programm,
  Parametern, Werkzeugdaten und Befunden zum Token passen. Aenderung irgendeiner dieser Angaben
  nach der Bestaetigung -> `UnverifiedToolGeometryError` (erneute Bestaetigung noetig). Das Token
  gilt nur fuer genau diesen Lauf und wird nirgends gespeichert.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .gcode_utils import LocalizedValueError
from .tool_geometry import insert_wedge

MODE_STRICT = "strict"
MODE_COLLECT = "collect"
MODE_ACK = "ack"
ACK_COLLECT = "collect"
ACK_KEY = "unverified_geometry_ack"
GATE_KEY = "_geometry_gate"

# Gruende (Schluessel der Katalogtexte `geometry.reason.*`)
REASON_IJ_MISSING = "ij_missing"            # I und/oder J fehlen in der Tabelle
REASON_IJ_ZERO = "ij_zero"                  # I0 J0: LinuxCNC-Vorgabe "nicht angegeben"
REASON_IJ_DEGENERATE = "ij_degenerate"      # I = J oder >= 180 Grad: kein Plattenwinkel
REASON_IJ_CONTRADICTS_Q = "ij_contradicts_q"  # I/J passen nicht zur Schneidenlage Q
REASON_NO_TOOL = "tool_not_in_table"
REASON_IJ_VALID = "ij_valid"
REASON_CONFLICT = "conflict"                 # 19J: erkannter Widerspruch Werkzeug/Bearbeitung (Meldung in `params`)


def _num(value: object) -> Optional[float]:
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None


def _field(tool_info: object, key: str) -> object:
    if tool_info is None:
        return None
    getter = getattr(tool_info, "get", None)
    return getter(key) if callable(getter) else getattr(tool_info, key, None)


def classify_ij(tool_info: object) -> str:
    """Zustand der Werkzeugwinkel I/J (nur Werte der LinuxCNC-Tabelle). "ij_valid": gueltiger Keil
    (`insert_wedge`); sonst der Grund, warum keiner bekannt ist. Fehlende Angaben sind NICHT
    automatisch eine geometrische Unzulaessigkeit - sie bedeuten nur, dass die Pruefung nicht
    moeglich ist."""
    if tool_info is None:
        return REASON_NO_TOOL
    if insert_wedge(tool_info) is not None:
        return REASON_IJ_VALID
    front, back = _num(_field(tool_info, "front_angle")), _num(_field(tool_info, "back_angle"))
    if front is None or back is None:
        return REASON_IJ_MISSING
    if abs(front) < 1e-9 and abs(back) < 1e-9:
        return REASON_IJ_ZERO
    included = abs(((front - back) + 180.0) % 360.0 - 180.0)
    if included < 1e-9 or included >= 180.0 - 1e-9:
        return REASON_IJ_DEGENERATE
    return REASON_IJ_CONTRADICTS_Q if _num(_field(tool_info, "q")) is not None else REASON_IJ_MISSING


@dataclass(frozen=True)
class GeometryFinding:
    """Ein Befund der Klasse B: welche Pruefung wegen welcher Werkzeugdaten nicht durchfuehrbar ist."""
    key: str                      # Katalogschluessel der bisherigen Ablehnung (message.*)
    tool: int
    step: int                     # sichtbare Schrittnummer (0 = unbekannt)
    op_type: str
    reason: str                   # REASON_*
    skipped: Tuple[str, ...]      # entfallene Pruefungen (Schluessel `geometry.check.*`)
    q: Optional[int] = None
    front: Optional[float] = None
    back: Optional[float] = None
    contradictory: bool = False   # I/J vorhanden, aber widerspruechlich (nicht nur fehlend)
    params: Tuple[Tuple[str, str], ...] = ()   # Werte der Meldung `key` (Anzeige, Kommentar, Fingerabdruck)
    # Korrekturwert (Schrittparameter, Wert), den die Pruefung selbst berechnet hat - im Dialog editierbar angeboten,
    # nie automatisch uebernommen (19J-2). Leer: keine fachlich begruendete Korrektur.
    correction: Optional[Tuple[str, float]] = None

    @property
    def message_params(self) -> Dict[str, str]:
        return dict(self.params)

    def as_json(self) -> Dict[str, object]:
        return dataclasses.asdict(self)


class UnverifiedToolGeometryError(LocalizedValueError):
    """B-Ablehnung im Modus "strict": dieselbe Meldung wie bisher, zusaetzlich mit Befund."""

    def __init__(self, key: str, finding: Optional[GeometryFinding] = None, **params: object):
        super().__init__(key, **params)
        self.finding = finding


def unverified_cause(exc: Optional[BaseException]) -> Optional[UnverifiedToolGeometryError]:
    seen = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, UnverifiedToolGeometryError):
            return exc
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return None


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, default=_default, separators=(",", ":"))


def _default(obj: object) -> object:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    if isinstance(obj, (set, frozenset)):
        return sorted(obj, key=repr)
    return repr(obj)


def digest(*parts: object) -> str:
    return hashlib.sha256("\x1f".join(_canonical(part) for part in parts).encode("utf-8")).hexdigest()


@dataclass
class GeometryGate:
    mode: str = MODE_STRICT
    token: Optional[str] = None
    input_digest: str = ""
    findings: List[GeometryFinding] = field(default_factory=list)
    step: int = 0
    op_type: str = ""

    @property
    def active(self) -> bool:
        return self.mode != MODE_STRICT

    def set_context(self, step: int, op_type: str) -> None:
        self.step, self.op_type = int(step), str(op_type)

    def mark(self) -> int:
        return len(self.findings)

    def since(self, mark: int) -> List[GeometryFinding]:
        return self.findings[mark:]

    def record(self, finding: GeometryFinding) -> None:
        if finding not in self.findings:
            self.findings.append(finding)

    def fingerprint(self) -> str:
        return digest(self.input_digest, [finding.as_json() for finding in self.findings])


def gate_for(settings: Optional[Dict[str, object]]) -> Optional[GeometryGate]:
    gate = (settings or {}).get(GATE_KEY)
    return gate if isinstance(gate, GeometryGate) else None


def make_gate(ack: object) -> GeometryGate:
    if ack in (None, "", False):
        return GeometryGate(MODE_STRICT)
    if ack == ACK_COLLECT:
        return GeometryGate(MODE_COLLECT)
    return GeometryGate(MODE_ACK, token=str(ack))


def gate_unverified(settings: Optional[Dict[str, object]], key: str, *, tool: int, skipped: Sequence[str],
                    reason: Optional[str] = None, tool_info: object = None,
                    correction: Optional[Tuple[str, float]] = None, **params: object) -> None:
    """Werkzeugbezogener Befund (Daten unvollstaendig oder - `reason=REASON_CONFLICT` - erkannter Widerspruch).
    "strict": wirft die Meldung `key` (freigebbar). "collect"/"ack": protokolliert den Befund und kehrt zurueck -
    der Aufrufer erzeugt dann mit unveraenderten Werkzeugdaten weiter, alle anderen Pruefungen laufen weiter."""
    gate = gate_for(settings)
    info = tool_info if tool_info is not None else ((settings or {}).get("tools") or {}).get(tool)
    reason = reason or classify_ij(info)
    error = UnverifiedToolGeometryError(key, None, tool=tool, **params)
    finding = GeometryFinding(
        key=key, tool=int(tool), step=gate.step if gate else 0, op_type=gate.op_type if gate else "",
        reason=reason, skipped=tuple(skipped),
        q=int(_num(_field(info, "q"))) if _num(_field(info, "q")) is not None else None,
        front=_num(_field(info, "front_angle")), back=_num(_field(info, "back_angle")),
        contradictory=reason in (REASON_IJ_CONTRADICTS_Q, REASON_IJ_DEGENERATE),
        params=tuple(sorted((name, str(value)) for name, value in error.params.items())),
        correction=(str(correction[0]), round(float(correction[1]), 3)) if correction else None)
    if gate is None or not gate.active:
        error.finding = finding
        raise error
    gate.record(finding)


@dataclass(frozen=True)
class GeometryReview:
    """Ergebnis eines Sammellaufs: alle Befunde und das Freigabe-Token fuer genau diesen Programmstand."""
    findings: Tuple[GeometryFinding, ...]
    token: str


__all__ = [
    "ACK_COLLECT", "ACK_KEY", "GATE_KEY", "GeometryFinding", "GeometryGate", "GeometryReview", "MODE_ACK",
    "MODE_COLLECT", "MODE_STRICT", "REASON_CONFLICT", "REASON_IJ_CONTRADICTS_Q", "REASON_IJ_DEGENERATE",
    "REASON_IJ_MISSING", "REASON_IJ_VALID", "REASON_IJ_ZERO", "REASON_NO_TOOL", "UnverifiedToolGeometryError",
    "classify_ij", "digest", "gate_for", "gate_unverified", "make_gate", "unverified_cause",
]
