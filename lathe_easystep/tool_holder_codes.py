"""Werkzeughalter-Bezeichnungen aus dem Kommentar der Werkzeugtabelle (Qt-frei, reine Anzeige).

Erkannt werden ausschliesslich Codefamilien, deren Bedeutung hier ausdruecklich
hinterlegt ist. Alles andere bleibt "unbekannter Halter" (schematischer
Rueckfall) - es wird nichts geraten.

Unterstuetzte Familien (siehe README "Werkzeugvorschau"):
- ISO 5608 (Aussendrehhalter, Rechteckschaft), z. B. "PCLNR2525M12":
  Klemmsystem, Plattenform, Halterform (Einstellwinkel, gerade/gekroepft),
  Freiwinkel der Platte, Ausfuehrung R/L/N, Schaft Hoehe x Breite, Laenge,
  Plattengroesse.
- ISO 5609 (Innendrehhalter/Bohrstange, Zylinderschaft), z. B. "S25T-PCLNR12":
  Schaftdurchmesser, Laenge, dann wie ISO 5608.
- Einstechhalter: "SNGR/SNGL" (Innen, Datenblatt "SNGR10K07" in `HOLDER_TYPES`),
  "MGEHR/MGEHL" (aussen, Nutbreite aus dem Suffix "-3") und "MGIVR/MGIVL"
  (innen). Die Schluessel dieser Familien sind Herstellerkonvention, nicht
  genormt.
- Sonstige Codes der Form 4 Buchstaben + 2 Ziffern + Buchstabe + 2 Ziffern
  ("XXXX10K07"): Halter erkannt, Eigenschaften unbekannt.

Nichts hier ist Kollisionsgeometrie oder eine Eignungsaussage.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

_B = r"(?<![A-Z0-9])"  # Wortgrenze, die auch "_" und Ziffern als Teil des Codes behandelt
_E = r"(?![A-Z0-9])"


@dataclass(frozen=True)
class HolderType:
    """Ausdruecklich unterstuetzte Halter-Typdefinition (Herstellerdatenblatt).
    Nur hier hinterlegte Masse gelten als bekannt; alles andere bleibt nominal."""
    code: str
    shank_mm: float
    max_groove_depth_mm: Optional[float]
    insert_family: str
    offset_head: bool
    internal: bool
    axis_to_edge_mm: Optional[float] = None  # Datenblatt "f": Stangenachse bis Schneidenspitze
    head_length_mm: Optional[float] = None  # Datenblatt "L1": Kopf-/Einstechlaenge


HOLDER_TYPES: Dict[str, HolderType] = {
    # Innenstechhalter SNGR/L (Herstellerzeichnung doc/snrg halter.avif, Zeile
    # S10K-SNGR07): Schaft Ø10, f = 6,8 mm, L1 = 15 mm, Plattenfamilie 7GR/L,
    # abgesetzter Kopf, W = 2 mm (als maximale Stechtiefe verwendet). Die
    # Schneidenbreite der 7GR/L-Platte steht NICHT im Datenblatt.
    "SNGR10K07": HolderType("SNGR10K07", 10.0, 2.0, "7GR/L", True, True, 6.8, 15.0),
}

# ISO 5608/5609 Laengenbuchstabe -> Gesamtlaenge in mm.
LENGTH_CODES_MM: Dict[str, int] = {
    "A": 32, "B": 40, "C": 50, "D": 60, "E": 70, "F": 80, "G": 90, "H": 100, "J": 110, "K": 125,
    "L": 140, "M": 150, "N": 160, "P": 170, "Q": 180, "R": 200, "S": 250, "T": 300, "U": 350,
    "V": 400, "W": 450, "Y": 500,
}
# 1. Stelle: Klemmsystem (nur die eindeutig bekannten Buchstaben).
CLAMPING = {"C": "Klemmpratze (Platte ohne Loch)", "M": "Pratze und Loch", "P": "Hebelklemmung (Loch)",
            "S": "Schraubklemmung (Loch)"}
# 2. Stelle: Plattenform (ISO 1832, gleiche Buchstaben wie die Plattenbezeichnung).
INSERT_SHAPES = set("ABCDEHKLMOPRSTVW")
# 3. Stelle: Halterform -> (Einstellwinkel kappa_r in Grad, gekroepft?). Nur eindeutig bekannte Buchstaben.
HOLDER_STYLES: Dict[str, Tuple[float, bool]] = {
    "A": (90.0, False), "B": (75.0, False), "D": (45.0, False), "E": (60.0, False),
    "F": (90.0, True), "J": (93.0, True), "K": (75.0, True), "L": (95.0, True), "M": (50.0, False),
    "N": (63.0, False), "R": (75.0, True), "S": (45.0, True), "T": (60.0, True), "V": (72.5, False),
    "Y": (85.0, True),
}
# 4. Stelle: Freiwinkel der Platte (wie ISO 1832).
CLEARANCE_DEG = {"A": 3.0, "B": 5.0, "C": 7.0, "D": 15.0, "E": 20.0, "F": 25.0, "G": 30.0, "N": 0.0, "P": 11.0}

_ISO5608 = re.compile(
    _B + r"([A-Z])([A-Z])([A-Z])([A-Z])([RLN])\s?(\d{2})(\d{2})\s?([A-Z])\s?(\d{2})(?:-[A-Z0-9]{1,3})?" + _E)
_ISO5609 = re.compile(
    _B + r"([A-Z])(\d{2})([A-Z])\s?-?\s?([A-Z])([A-Z])([A-Z])([A-Z])([RLN])\s?(\d{2})" + _E)
_SNG = re.compile(_B + r"SNG([RL])(?:\s?(\d{2})([A-Z])(\d{2}))?" + _E)
_MGEH = re.compile(_B + r"MGEH([RL])\s?(\d{2})(\d{2})(?:\s?-\s?(\d{1,2}(?:[.,]\d)?))?" + _E)
_MGIV = re.compile(_B + r"MGIV([RL])" + _E)
_GENERIC = re.compile(_B + r"[A-Z]{4}\s?\d{2}[A-Z]\d{2}" + _E)


@dataclass(frozen=True)
class HolderDesignation:
    code: str
    type: Optional[HolderType]  # None = keine Datenblatt-Typdefinition
    standard: str = "unknown"  # iso5608 | iso5609 | family | unknown
    side: Optional[str] = None  # external | internal | None (nicht codiert)
    tool_class: Optional[str] = None  # turning | groove | None
    insert_shape: Optional[str] = None  # Plattenform-Buchstabe (ISO 1832)
    insert_family: Optional[str] = None  # herstellerspezifisch, z. B. "7GR/L"
    clamping: Optional[str] = None
    approach_deg: Optional[float] = None
    offset: Optional[bool] = None  # gekroepfte Halterform
    clearance_deg: Optional[float] = None
    hand: Optional[str] = None  # R | L | N
    shank_height_mm: Optional[float] = None
    shank_width_mm: Optional[float] = None
    shank_dia_mm: Optional[float] = None
    length_mm: Optional[float] = None
    size_code: Optional[int] = None  # Plattengroesse laut Halter (z. B. 12 aus ...M12)
    groove_width_mm: Optional[float] = None
    partial: bool = False  # Struktur erkannt, aber nicht alle Buchstaben bekannt

    @property
    def decoded(self) -> bool:
        """Halter ist ueber eine hinterlegte Familie/Norm gedeutet (nicht nur 'ein Halter')."""
        return self.standard != "unknown"


def _iso_common(code, standard, side, groups, **extra) -> HolderDesignation:
    clamp, shape, style, clear, hand = groups
    partial = False
    shape_v = shape if shape in INSERT_SHAPES else None
    style_v = HOLDER_STYLES.get(style)
    if clamp not in CLAMPING or style_v is None:
        partial = True
    return HolderDesignation(
        code=code, type=None, standard=standard, side=side, tool_class="turning",
        insert_shape=shape_v, clamping=CLAMPING.get(clamp),
        approach_deg=style_v[0] if style_v else None, offset=style_v[1] if style_v else None,
        clearance_deg=CLEARANCE_DEG.get(clear), hand=hand, partial=partial, **extra)


def _parse_iso5608(m) -> Optional[HolderDesignation]:
    clamp, shape, style, clear, hand, h, b, length, size = m.groups()[:9]
    if shape not in INSERT_SHAPES or clear not in CLEARANCE_DEG or length not in LENGTH_CODES_MM:
        return None
    code = f"{clamp}{shape}{style}{clear}{hand}{h}{b}{length}{size}"
    return _iso_common(code, "iso5608", "external", (clamp, shape, style, clear, hand),
                       shank_height_mm=float(h), shank_width_mm=float(b),
                       length_mm=float(LENGTH_CODES_MM[length]), size_code=int(size))


def _parse_iso5609(m) -> Optional[HolderDesignation]:
    kind, dia, length, clamp, shape, style, clear, hand, size = m.groups()
    if shape not in INSERT_SHAPES or clear not in CLEARANCE_DEG or length not in LENGTH_CODES_MM:
        return None
    code = f"{kind}{dia}{length}-{clamp}{shape}{style}{clear}{hand}{size}"
    return _iso_common(code, "iso5609", "internal", (clamp, shape, style, clear, hand),
                       shank_dia_mm=float(dia), length_mm=float(LENGTH_CODES_MM[length]), size_code=int(size))


def _parse_sng(m) -> HolderDesignation:
    hand = m.group(1)
    if m.group(2):
        code = f"SNG{hand}{m.group(2)}{m.group(3)}{m.group(4)}"
        htype = HOLDER_TYPES.get(code) if hand == "R" else None
    else:
        code, htype = f"SNG{hand}", None
    return HolderDesignation(code=code, type=htype, standard="family", side="internal", tool_class="groove",
                             insert_family=htype.insert_family if htype else None, hand=hand,
                             shank_dia_mm=htype.shank_mm if htype else None,
                             length_mm=float(LENGTH_CODES_MM[m.group(3)]) if htype else None)


def _parse_mgeh(m) -> HolderDesignation:
    hand, h, b, width = m.groups()
    gw = float(width.replace(",", ".")) if width else None
    code = f"MGEH{hand}{h}{b}" + (f"-{width}" if width else "")
    return HolderDesignation(code=code, type=None, standard="family", side="external", tool_class="groove",
                             insert_family="MGMN", hand=hand, shank_height_mm=float(h), shank_width_mm=float(b),
                             groove_width_mm=gw)


def _parse_mgiv(m) -> HolderDesignation:
    return HolderDesignation(code=f"MGIV{m.group(1)}", type=None, standard="family", side="internal",
                             tool_class="groove", insert_family="MGMN", hand=m.group(1))


def _parse_generic(m) -> HolderDesignation:
    code = re.sub(r"\s", "", m.group(0))
    htype = HOLDER_TYPES.get(code)
    if htype is not None:  # Datenblatt-Typ (SNGR10K07) - kommt auch ueber _SNG, hier nur Rueckfall
        return HolderDesignation(code=code, type=htype, standard="family", side="internal" if htype.internal else None,
                                 tool_class="groove", insert_family=htype.insert_family, shank_dia_mm=htype.shank_mm)
    return HolderDesignation(code=code, type=None, standard="unknown")


_PARSERS = ((_ISO5609, _parse_iso5609), (_ISO5608, _parse_iso5608), (_MGEH, _parse_mgeh), (_MGIV, _parse_mgiv),
            (_SNG, _parse_sng), (_GENERIC, _parse_generic))


def parse_holder_designations(comment: str) -> Tuple[List[HolderDesignation], List[Tuple[int, int]]]:
    """Alle verschiedenen Halterbezeichnungen im Kommentar (Reihenfolge des Auftretens, ohne Doppelte) und ihre
    Textspannen (damit die Plattensuche sie ausblenden kann)."""
    text = (comment or "").upper()
    found: List[Tuple[int, int, HolderDesignation]] = []
    for pattern, parser in _PARSERS:
        for m in pattern.finditer(text):
            if any(m.start() < e and s < m.end() for s, e, _h in found):
                continue  # bereits von einer spezifischeren Familie belegt
            holder = parser(m)
            if holder is not None:
                found.append((m.start(), m.end(), holder))
    found.sort(key=lambda item: item[0])
    holders: List[HolderDesignation] = []
    for _s, _e, holder in found:
        if all(holder.code != other.code for other in holders):
            holders.append(holder)
    return holders, [(s, e) for s, e, _h in found]


def mask_holder_codes(comment: str) -> str:
    """Kommentar in Grossbuchstaben, Halterbezeichnungen durch Leerzeichen ersetzt."""
    text = (comment or "").upper()
    _holders, spans = parse_holder_designations(text)
    for s, e in sorted(spans, reverse=True):
        text = text[:s] + " " * (e - s) + text[e:]
    return text
