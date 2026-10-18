from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List


_TOOL_KIND_BY_ORIENTATION: Dict[int, str] = {
    0: "turning",
    1: "drilling",
    2: "drilling",
    3: "drilling",
    4: "grooving",
    5: "grooving",
    6: "grooving",
    7: "grooving",
    8: "threading",
    9: "threading",
}
_ISO_PATTERN = re.compile(r"\b([A-Z]{2,}[A-Z0-9]*?)(\d{2})\b")
_INSERT_WIDTH_PATTERN = re.compile(r"\b(?:MGMN|MRMN)(\d{3})\b")


@dataclass(frozen=True)
class Tool:
    """Structured view of a LinuxCNC tool entry (for UI + compensation logic)."""

    t: int
    p: int
    d: float
    q: int | None
    comment: str
    iso_code: str | None
    iso_size: str | None
    radius_mm: float
    kind: str
    wear: bool = False
    radius_source: str | None = None
    # LES-052 Abschnitt 5: Tool-Tabellen-Token, die parse_tool_table() liest,
    # aber nicht in ein eigenes Tool-Feld uebernimmt (alles ausser T/P/D/Q,
    # z. B. X/Y/Z/A/B/C/U/V/W/I/J/R aus dem Standard-LinuxCNC-Tooltable-
    # Layout). Vorher stillschweigend verworfen - jetzt erhalten, reine
    # Datenerhaltung. Kein Zurueckschreiben in die Tool-Tabelle: das Panel
    # darf LinuxCNC-Konfigurationsdateien dauerhaft nur lesen. Rein additiv:
    # wird aktuell von keiner Fachlogik gelesen.
    unknown_fields: Dict[str, str] = field(default_factory=dict)

    @property
    def toolno(self) -> int:
        return self.t

    @property
    def orientation(self) -> int | None:
        return self.q

    def _angle_field(self, key: str) -> float | None:
        raw = self.unknown_fields.get(key)
        if raw in (None, ""):
            return None
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        return value if math.isfinite(value) else None

    @property
    def front_angle(self) -> float | None:
        """LinuxCNC-Tooltable Spalte I ("front angle (lathe)"), Grad."""
        return self._angle_field("I")

    @property
    def back_angle(self) -> float | None:
        """LinuxCNC-Tooltable Spalte J ("back angle (lathe)"), Grad."""
        return self._angle_field("J")

    @property
    def insert_width_mm(self) -> float | None:
        """LES-032: aus dem ISO-Einstich-Einsatzcode im Kommentar abgeleitete
        Schneidenbreite (z. B. "MGMN200" -> 2,00 mm), sofern erkennbar - siehe
        `extract_insert_width_from_comment()`. `None`, wenn kein passender
        Code im Kommentar gefunden wurde (kein Einstichwerkzeug oder anderes
        Bezeichnungsschema)."""
        return extract_insert_width_from_comment(self.comment)

    def __getitem__(self, key):
        if key == "toolno":
            return self.toolno
        if hasattr(self, key):
            return getattr(self, key)
        raise KeyError(f"{key!r} is not part of Tool")

    def get(self, key, default=None):
        if key == "toolno":
            return self.toolno
        if hasattr(self, key):
            return getattr(self, key)
        return default


def extract_iso_from_comment(comment: str) -> tuple[str | None, str | None, float | None]:
    if not comment:
        return None, None, None
    text = comment.upper()
    for match in _ISO_PATTERN.finditer(text):
        prefix = match.group(1)
        radius_digits = match.group(2)
        iso_candidate = prefix + radius_digits
        digits_only = re.sub(r"[^0-9]", "", iso_candidate)
        if len(digits_only) < 4:
            continue
        size_code = digits_only[:4]
        try:
            radius = int(radius_digits) / 10.0
        except Exception:
            radius = None
        return iso_candidate, size_code, radius
    return None, None, None


def extract_insert_width_from_comment(comment: str) -> float | None:
    """LES-032: der Standard-LinuxCNC-Tooltable-Aufbau (T P X Y Z A B C U V W
    D I J Q) hat keine eigene Spalte fuer die Stech-/Abstechbreite eines
    Einstichwerkzeugs - D ist der Werkzeug- bzw. Schneidendurchmesser, I/J
    sind in der real genutzten Tabelle
    (`Drehbank/tool.tbl`) durchgehend 0 und ungenutzt. Die tatsaechlich
    vorhandene Quelle ist der ISO-Einstich-Einsatzcode im Kommentar (z. B.
    "MGMN200" -> 2,00 mm Schneidenbreite, Ziffern 4-6 der Bezeichnung nach
    ISO 5608). Dieselbe Regel wurde bisher nur redundant in
    `tool_logic.py::infer_insert_profile()` fuer die Werkzeugvorschau
    verwendet, hier als gemeinsame, Qt-freie Quelle fuer Vorschau UND
    Pruefung (`checks.py`)."""
    if not comment:
        return None
    match = _INSERT_WIDTH_PATTERN.search(comment.upper())
    if not match:
        return None
    try:
        return int(match.group(1)) / 100.0
    except Exception:
        return None


def tool_kind_from_orientation(orientation: int | None) -> str:
    if orientation is None:
        return "turning"
    return _TOOL_KIND_BY_ORIENTATION.get(orientation, "parting")


def build_tool_snapshot(tool_value: object, tools: Dict[int, "Tool"] | None) -> Dict[str, object] | None:
    """LES-032/LES-053 (Format v2): minimaler, ABGELEITETER Schnappschuss der
    zum Speicherzeitpunkt tatsaechlich bekannten, G-Code-/pruefungsrelevanten
    Werkzeugmerkmale (Radius, Orientierung, Einstichbreite) - bewusst NICHT
    die vollstaendige Tooltable-Zeile (kein P/D/Kommentar/iso_size/wear/
    unknown_fields) und keine zweite dauerhafte Datenquelle neben der
    LinuxCNC-Tooltable selbst.

    Liefert None (kein Snapshot), wenn keine positive Werkzeugnummer gesetzt
    ist oder das Werkzeug in der aktuell geladenen Tabelle nicht gefunden
    wird - dann gibt es nichts tatsaechlich Bekanntes zu snapshotten, und es
    wird bewusst kein Wert erfunden."""
    if not tools:
        return None
    try:
        tool_num = int(float(tool_value)) if tool_value is not None else 0
    except (TypeError, ValueError):
        return None
    if tool_num <= 0:
        return None
    tool = tools.get(tool_num)
    if tool is None:
        return None
    return {
        "radius_mm": tool.radius_mm,
        "orientation": tool.q,
        "insert_width_mm": tool.insert_width_mm,
    }


def parse_tool_table(
    filepath: str,
    *,
    log: Callable[[str, str], None] | None = None,
) -> tuple[Dict[int, Tool], List[int]]:
    tools: Dict[int, Tool] = {}
    missing_iso: List[int] = []
    duplicates: set[int] = set()

    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        for lineno, line in enumerate(f, 1):
            raw = line.strip()
            if not raw or raw.startswith(";") or raw.startswith("#"):
                continue
            left, _, comment = raw.partition(";")
            left = left.strip()
            comment = comment.strip()
            if not left:
                continue

            tokens = left.split()
            token_map: Dict[str, str] = {}
            for token in tokens:
                if len(token) < 2:
                    continue
                key = token[0].upper()
                value = token[1:]
                if not value:
                    continue
                token_map.setdefault(key, value)

            if "T" not in token_map or "P" not in token_map:
                continue
            try:
                toolno = int(float(token_map["T"]))
            except Exception:
                continue
            if toolno <= 0 or toolno >= 10000:
                continue
            if toolno in tools:
                duplicates.add(toolno)
                continue
            try:
                pocket = int(float(token_map.get("P", "0")))
            except Exception:
                pocket = 0
            try:
                diameter = float(token_map.get("D", "0"))
            except Exception:
                diameter = 0.0

            orientation = None
            q_value = token_map.get("Q")
            if q_value is not None:
                try:
                    orientation = int(float(q_value))
                except Exception:
                    orientation = None

            iso_code, iso_size, _iso_radius = extract_iso_from_comment(comment)
            if not iso_code:
                missing_iso.append(toolno)
            # LinuxCNC-Tooltable (Doku V2.10, "Tool Table Format"): D ist der
            # Werkzeugdurchmesser, bei Drehwerkzeugen der Schneidendurchmesser
            # (tool nose diameter) - der Schneidenradius ist immer D/2.
            # Funktionsaudit 2026-09-29: vorher las LES D <= 5 als Radius und
            # nahm ersatzweise den Radius aus der ISO-Bezeichnung im Kommentar
            # (LES-Sonderkonvention) - beides entfaellt.
            radius_value = diameter / 2.0 if diameter > 0 else 0.0
            radius_source = "D" if radius_value > 0 else None
            kind = tool_kind_from_orientation(orientation)
            unknown_fields = {
                key: value for key, value in token_map.items() if key not in ("T", "P", "D", "Q")
            }
            tool = Tool(
                t=toolno,
                p=pocket,
                d=diameter,
                q=orientation,
                comment=comment,
                iso_code=iso_code,
                iso_size=iso_size,
                radius_mm=radius_value,
                kind=kind,
                radius_source=radius_source,
                unknown_fields=unknown_fields,
            )
            tools[toolno] = tool

    if missing_iso and log:
        formatted = ", ".join(f"T{num:02d}" for num in sorted(set(missing_iso)))
        log("warning", f"[LatheEasyStep] Hinweis: ISO/Radius fehlt bei: {formatted} (optional)")
    if duplicates and log:
        log(
            "info",
            "[LatheEasyStep] Tool-Tabelle: Duplikate ignoriert für "
            + ", ".join(f"T{num:02d}" for num in sorted(duplicates)),
        )

    return tools, sorted(set(missing_iso))
