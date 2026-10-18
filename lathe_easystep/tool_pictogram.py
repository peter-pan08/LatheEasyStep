"""Qt-freie Datenaufbereitung fuer das Werkzeugpiktogramm (reine Anzeige).

Aus einem `Tool` (tools.py, einziger Parser) wird abgeleitet, WAS das
Piktogramm zeigen darf - ohne zu zeichnen. Gezeichnet wird in
`tool_logic.render_tool_preview()`.

Quellen und Grenzen:
- I/J/Q: LinuxCNC-Tooltable (siehe `tool_geometry.py`); der Schneidkeil
  kommt ausschliesslich aus `tool_geometry.insert_wedge()` - dieselbe
  Plausibilitaetsregel wie fuer die Sicherheitspruefungen, keine zweite
  Auslegung. Winkel absolut: 0 = +Z, 90 = +X (Richtung der Schneidkanten
  von der Spitze in den Plattenkoerper).
- R = D/2 (Schneidendurchmesser laut `tools.py`), nur wenn D > 0.
- Familie/Seite kommen aus dem Kommentar (Bezeichnung) und sind nur ein
  Anzeigehinweis, keine geometrische Definition.
- Der Halter ist immer schematisch; nichts hier ist Kollisionsgeometrie
  oder Eignungsaussage.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from .tool_geometry import _ORIENTATION_HALF_SECTOR_DEG as _HALF_SECTOR_DEG
from .tool_geometry import ORIENTATION_CENTER_DEG, insert_wedge
from .tool_holder_codes import (  # noqa: F401  (Re-Export: bisherige Importpfade bleiben gueltig)
    HOLDER_TYPES, HolderDesignation, HolderType, mask_holder_codes, parse_holder_designations,
)

# Geometriestatus: "wedge" = Keil aus I/J+Q gesichert, "inconsistent" = I/J
# vorhanden, passen aber nicht zu Q, "unknown" = keine (auswertbaren) I/J.
GEOMETRY_WEDGE = "wedge"
GEOMETRY_INCONSISTENT = "inconsistent"
GEOMETRY_UNKNOWN = "unknown"

_DRILL = re.compile(r"\b(U-?DRILL|DRILL|BOHRER|SPIRALBOHRER)\b|BOHRER")
_HOLDER = re.compile(r"AUFNAHME|COLLET|SPANNZANGE")
_FACING = re.compile(r"\bPLAN|\bFACE\b|\bFACING\b")
_INTERNAL = re.compile(r"INNEN|BOHRSTANGE|\bBORING\b|\bINTERNAL\b|\bIR\d+\b|MMT\d+IR")
_EXTERNAL = re.compile(r"AUSSEN|\bEXTERNAL\b|\bER\d+\b")


# --- ISO-Wendeschneidplatte (ISO 1832) aus der Bezeichnung im Kommentar -------
# Plattenform -> (Eckenwinkel an der Schneidenspitze, Bauart).
_SHAPES = {
    "C": (80.0, "rhombus"), "D": (55.0, "rhombus"), "V": (35.0, "rhombus"),
    "M": (86.0, "rhombus"), "S": (90.0, "rhombus"), "T": (60.0, "triangle"),
    "W": (80.0, "trigon"), "R": (None, "round"),
    # X = Sonderform: Kontur aus dem Buchstaben allein nicht ableitbar. Konkrete
    # Sonderplatten (z. B. XCMT...) koennen spaeter in SPECIAL_INSERTS mit
    # eindeutigen Herstellermassen ergaenzt werden; bis dahin schematisch.
    "X": (None, "special"),
}
# Registry fuer Sonderplatten: Bezeichnung (Praefix, z. B. "XCMT070204") ->
# Umriss-Definition. Absichtlich leer - es werden keine Umrisse erfunden.
SPECIAL_INSERTS: dict = {}
# Groessencode -> Inkreisdurchmesser IC in mm. Der Code ist je nach Form die
# IC (C, S), die Kantenlaenge (D, T, V, W) oder der Durchmesser (R) in
# gerundeten mm - daher je Form eine eigene Tabelle (Normwerte, keine
# externe Werkzeugdatenbank). Unbekannte Codes -> Groesse unbekannt.
_IC_BY_SIZE = {
    "C": {3: 3.97, 4: 4.76, 5: 5.56, 6: 6.35, 8: 7.94, 9: 9.525, 12: 12.7, 16: 15.875, 19: 19.05, 25: 25.4},
    "D": {7: 6.35, 11: 9.525, 15: 12.7},
    "V": {11: 6.35, 16: 9.525, 22: 12.7},
    "T": {9: 5.56, 11: 6.35, 16: 9.525, 22: 12.7, 27: 15.875},
    "W": {4: 6.35, 6: 9.525, 8: 12.7},
}
_IC_BY_SIZE["S"] = _IC_BY_SIZE["C"]
_RADIUS_STEP_MM = 0.1  # letzte zwei Ziffern der ISO-Bezeichnung: Eckenradius in 1/10 mm
# Wortgrenzen: Buchstaben und Ziffern gehoeren zum Code, Trennzeichen (Leerzeichen, "_", ":", "(" ...)
# nicht - die Platte wird an jeder Stelle des Kommentars gefunden, aber nicht mitten in einem
# laengeren Wort. 4. Buchstabe = ISO-1832-Spanform/Loch-Kennung.
_B = r"(?<![A-Z0-9])"
_E = r"(?![A-Z0-9])"
_TYPE_LETTERS = "ABFGHJMNQRTUWX"
_ISO_FULL = re.compile(_B + r"([CDVSTWRMX])([A-GNP])([ACEFGHJKLMNU])([" + _TYPE_LETTERS + r"])(\d{2})([0-9T]\d)(\d{2})" + _E)
_ISO_SHORT = re.compile(_B + r"([CDVSTWRMX])([A-GNP])([ACEFGHJKLMNU])([" + _TYPE_LETTERS + r"])" + _E)
# Plattenartige Codes mit nicht unterstuetzter Form (z. B. KNUX160405): erkannt, aber nicht gedeutet.
_ISO_LIKE = re.compile(_B + r"[A-Z]{4}\d{2}[0-9T]\d\d{2}" + _E)
# ISO 1832: Freiwinkel-Buchstabe (2. Stelle) und Dickencode (Stellen 7/8).
_CLEARANCE_DEG = {"A": 3.0, "B": 5.0, "C": 7.0, "D": 15.0, "E": 20.0, "F": 25.0, "G": 30.0, "N": 0.0, "P": 11.0}
_THICKNESS_MM = {"01": 1.59, "T1": 1.98, "02": 2.38, "T2": 2.78, "03": 3.18, "T3": 3.97, "04": 4.76,
                 "05": 5.56, "06": 6.35, "07": 7.94, "09": 9.52}
_ANGLE_TOL_DEG = 1.0
_RADIUS_TOL_MM = 0.005


# Werkzeughalter-Bezeichnungen: siehe tool_holder_codes.py (Bezeichnung != Plattenbezeichnung).
_INSERT_FAMILY = re.compile(r"(?<![A-Z0-9])(\d{1,2}GR)(?:/([LR]))?(?![A-Z0-9])")


# T-CAP-Multifunktionsbohrer (Herstellerzeichnung doc/TCAP.png, Tabelle
# "TCAP ..R/L"): Plattengroessencode -> (Bohrdurchmesser phi D, Schaft D, Flaeche H).
# Die Platten sind XCMT mit 83,5 Grad Spitzenwinkel; Kopflaenge L (2,25D/3,25D)
# und R/L-Ausfuehrung ergeben sich nicht aus dem Kommentar und bleiben offen.
TCAP_SIZES = {
    "040104": (8.0, 12.0, 9.5), "050204": (10.0, 12.0, 11.5), "060204": (12.0, 12.0, 15.0),
    "070304": (14.0, 16.0, 15.0), "080304": (16.0, 20.0, 19.0), "10T304": (20.0, 25.0, 24.0),
}
XCMT_NOSE_DEG = 83.5
_TCAP = re.compile(r"\bT-?CAP\b")
_THREAD_PROFILE = re.compile(r"\bAG(\d{2})\b")


def parse_holder_designation(comment: str) -> Optional[HolderDesignation]:
    """Erste erkannte Halterbezeichnung im Kommentar (oder None)."""
    holders, _spans = parse_holder_designations(comment)
    return holders[0] if holders else None


def parse_insert_family(comment: str) -> Optional[str]:
    """Herstellerspezifische Plattenfamilie (z. B. "7GR" oder "7GR/L") -
    keine ISO-Plattenbezeichnung, Abmessungen unbekannt."""
    match = _INSERT_FAMILY.search((comment or "").upper())
    if match is None:
        return None
    return match.group(1) + ("/" + match.group(2) if match.group(2) else "")


@dataclass(frozen=True)
class IsoInsert:
    code: str  # erkannter Teil der Bezeichnung, z. B. "DCMT070204" oder "CCMT"
    shape: str  # C D V S T W R M
    nose_angle: Optional[float]  # Grad, None bei runder Platte
    complete: bool  # vollstaendiger Code mit Groesse und Radius
    ic_mm: Optional[float]
    side_mm: Optional[float]  # Kantenlaenge (Rund: None)
    corner_radius_mm: Optional[float]
    clearance_deg: Optional[float] = None  # Freiwinkel laut 2. Buchstabe (0 = negative Platte)
    thickness_mm: Optional[float] = None
    size_code: Optional[int] = None  # Groessencode (Stellen 5/6), z. B. 12 bei CNMG120408

    @property
    def special(self) -> bool:
        return self.shape == "X"


def _insert_from_match(match, complete: bool) -> IsoInsert:
    shape = match.group(1)
    nose, kind = _SHAPES[shape]
    clearance = _CLEARANCE_DEG.get(match.group(2))
    ic = side = radius = thickness = size_code = None
    if kind == "special":
        complete = False
    if complete:
        size_code = int(match.group(5))
        ic = float(size_code) if shape == "R" else _IC_BY_SIZE.get(shape, {}).get(size_code)
        rn = int(match.group(7))
        radius = rn * _RADIUS_STEP_MM if rn > 0 else None
        thickness = _THICKNESS_MM.get(match.group(6))
        if ic is not None:
            if kind == "rhombus":
                side = ic / math.sin(math.radians(nose))
            elif kind == "triangle":
                side = ic * math.sqrt(3.0)
            elif kind == "trigon":
                side = ic * 0.684
    return IsoInsert(match.group(0), shape, nose, complete and ic is not None, ic, side, radius,
                     clearance, thickness, size_code)


def parse_all_iso_inserts(comment: str) -> List[IsoInsert]:
    """Alle verschiedenen ISO-Plattenbezeichnungen im Kommentar, unabhaengig von der Position;
    vollstaendige Codes zuerst (jeweils in Textreihenfolge). Eine Kurzform, die Anfang eines
    vollstaendigen Codes ist ("CCMT" neben "CCMT060204"), zaehlt nicht als eigene Platte.
    Halterbezeichnungen sind ausgeblendet."""
    text = mask_holder_codes(comment)
    full = [_insert_from_match(m, True) for m in _ISO_FULL.finditer(text)]
    out: List[IsoInsert] = []
    for ins in full:
        if all(ins.code != other.code for other in out):
            out.append(ins)
    for m in _ISO_SHORT.finditer(text):
        ins = _insert_from_match(m, False)
        if all(not other.code.startswith(ins.code) and ins.code != other.code for other in out):
            out.append(ins)
    return out


def parse_unsupported_insert_codes(comment: str) -> List[str]:
    """Plattenartige Codes (4 Buchstaben + 6 Ziffern), deren Form hier nicht unterstuetzt wird."""
    text = mask_holder_codes(comment)
    known = {ins.code for ins in parse_all_iso_inserts(comment)}
    return [m.group(0) for m in _ISO_LIKE.finditer(text) if m.group(0) not in known]


def parse_iso_insert(comment: str) -> Optional[IsoInsert]:
    """ISO-Plattenform aus dem Kommentar; vollstaendig (Form, Groesse, Radius)
    oder nur die Form (z. B. "CCMT" - regulaerer Rueckfall, kein Fehler).
    Bei mehreren verschiedenen Codes die erste Platte (Textreihenfolge, vollstaendige zuerst);
    `parse_all_iso_inserts` liefert alle."""
    inserts = parse_all_iso_inserts(comment)
    return inserts[0] if inserts else None


def _interior_angles(shape: str, nose: float) -> List[float]:
    kind = _SHAPES[shape][1]
    if kind == "rhombus":
        return [nose, 180.0 - nose, nose, 180.0 - nose]
    if kind == "triangle":
        return [60.0, 60.0, 60.0]
    return [80.0, 160.0] * 3  # trigon


def _round_corner(prev, vertex, nxt, radius, steps=6):
    u1 = (prev[0] - vertex[0], prev[1] - vertex[1])
    u2 = (nxt[0] - vertex[0], nxt[1] - vertex[1])
    l1, l2 = math.hypot(*u1), math.hypot(*u2)
    u1, u2 = (u1[0] / l1, u1[1] / l1), (u2[0] / l2, u2[1] / l2)
    theta = math.acos(max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1])))
    if radius <= 0 or theta < 1e-6 or theta > math.pi - 1e-6:
        return [vertex]
    tangent = min(radius / math.tan(theta / 2.0), 0.45 * min(l1, l2))
    r = tangent * math.tan(theta / 2.0)
    bis = (u1[0] + u2[0], u1[1] + u2[1])
    bl = math.hypot(*bis)
    dist = r / math.sin(theta / 2.0)
    center = (vertex[0] + bis[0] / bl * dist, vertex[1] + bis[1] / bl * dist)
    p1 = (vertex[0] + u1[0] * tangent, vertex[1] + u1[1] * tangent)
    p2 = (vertex[0] + u2[0] * tangent, vertex[1] + u2[1] * tangent)
    a1 = math.atan2(p1[1] - center[1], p1[0] - center[0])
    a2 = math.atan2(p2[1] - center[1], p2[0] - center[0])
    delta = (a2 - a1 + math.pi) % (2.0 * math.pi) - math.pi
    return [(center[0] + r * math.cos(a1 + delta * i / steps), center[1] + r * math.sin(a1 + delta * i / steps))
            for i in range(steps + 1)]


def plate_outline(insert: IsoInsert, edge_a: float, edge_b: float, side_mm: Optional[float] = None,
                  radius_mm: Optional[float] = None, nose_deg: Optional[float] = None) -> dict:
    """Umriss der Platte in mm, X/Z-Ebene (x = Z, y = X, Mathematik-Winkel:
    0 = +Z, 90 = +X), Schneidenspitze im Ursprung. Die Plattenform kommt
    ausschliesslich aus der ISO-Bezeichnung (Spitzenwinkel, Kantenlaenge); edge_a/
    edge_b (I/J) legen nur die LAGE fest (Winkelhalbierende). Die Platte wird
    nie an I/J verformt - ein abweichender Winkel bleibt als Widerspruch
    sichtbar. Ohne bekannte Groesse wird ein Nennwert verwendet (`nominal`)."""
    kind = _SHAPES[insert.shape][1]
    if kind == "special":
        if nose_deg is None:
            raise ValueError("Sonderplatte: Kontur aus der Bezeichnung nicht ableitbar")
        kind = "rhombus"  # nur schematisch, mit ausdruecklich uebergebenem Spitzenwinkel (nominal)
    mid = (edge_a + edge_b) / 2.0
    side = side_mm or insert.side_mm
    nominal = side is None
    if kind == "round":
        ic = insert.ic_mm or 8.0
        rad = math.radians(mid)
        return {"points": None, "circle": ((math.cos(rad) * ic / 2.0, math.sin(rad) * ic / 2.0), ic / 2.0),
                "nominal": insert.ic_mm is None}
    side = side or 8.0
    nose = nose_deg if nose_deg is not None else _SHAPES[insert.shape][0]
    lo = mid - nose / 2.0
    heading = math.radians(lo)
    pts = [(0.0, 0.0)]
    angles = [nose, 180.0 - nose, nose, 180.0 - nose] if insert.shape == "X" else _interior_angles(insert.shape, nose)
    for interior in angles[1:]:
        last = pts[-1]
        pts.append((last[0] + side * math.cos(heading), last[1] + side * math.sin(heading)))
        heading += math.radians(180.0 - interior)  # innen = links
    if radius_mm:
        out: List[Tuple[float, float]] = []
        for i, vertex in enumerate(pts):
            out.extend(_round_corner(pts[i - 1], vertex, pts[(i + 1) % len(pts)], radius_mm))
        pts = out
    return {"points": pts, "circle": None, "nominal": nominal}


def groove_outline(width_mm: float, length_mm: float, direction_deg: float, radius_mm: Optional[float]) -> List[Tuple[float, float]]:
    """Stechplatte als Rechteck (Breite aus z. B. MGMN200 = 2,00 mm), die
    Schneidkante liegt mittig im Ursprung, der Koerper erstreckt sich in
    direction_deg (Q-Mittellinie); Radius an den beiden Schneidenecken."""
    d = math.radians(direction_deg)
    c, n = (math.cos(d), math.sin(d)), (-math.sin(d), math.cos(d))
    h = width_mm / 2.0
    pts = [(-n[0] * h, -n[1] * h), (n[0] * h, n[1] * h),
           (n[0] * h + c[0] * length_mm, n[1] * h + c[1] * length_mm),
           (-n[0] * h + c[0] * length_mm, -n[1] * h + c[1] * length_mm)]
    out: List[Tuple[float, float]] = []
    for i, vertex in enumerate(pts):
        if radius_mm and i < 2:
            out.extend(_round_corner(pts[i - 1], vertex, pts[(i + 1) % 4], radius_mm))
        else:
            out.append(vertex)
    return out


@dataclass(frozen=True)
class PictogramIssue:
    """Widerspruch zwischen Angaben (Bezeichnung, Halter, Tabelle). Nur Anzeige:
    die Tabelle bleibt massgeblich, nichts wird korrigiert oder geschrieben.
    kind: "radius" (mm) | "angle" (Grad) | "multiple_inserts" | "multiple_holders" |
    "holder_insert_shape" | "holder_insert_size" | "holder_insert_family" | "holder_width" |
    "class_holder" | "side_holder" | "side_words" (bei den letzten steht der Text in `detail`)."""
    kind: str
    designation_value: float = 0.0
    table_value: float = 0.0
    detail: str = ""


@dataclass(frozen=True)
class ToolPictogram:
    tool_no: int
    q: Optional[int]
    front_angle: Optional[float]
    back_angle: Optional[float]
    nose_radius_mm: Optional[float]
    family: str  # turning | facing | groove | thread | drill | holder
    side: str  # external | internal | unknown
    geometry: str  # GEOMETRY_*
    wedge: Optional[Tuple[float, float]]  # (klein, gross), absolut in Grad
    center_deg: Optional[float]  # Q-Mittellinie
    groove_width_mm: Optional[float]
    insert: Optional[IsoInsert] = None
    issues: Tuple[PictogramIssue, ...] = ()
    render_mode: str = "base"  # plate | tcap | groove | groove_internal | thread | wedge | holder | base
    holder: Optional[HolderDesignation] = None
    insert_family: Optional[str] = None  # z. B. "7GR/L" (herstellerspezifisch)
    tcap: Optional[Tuple[float, float, float]] = None  # (phi D, Schaft D, H) laut Datenblatt
    thread_profile_deg: Optional[float] = None  # "AG60" im Kommentar
    notes: Tuple[str, ...] = ()  # z. B. "tcap_xcmt", "insert_unsupported", "pose_from_q"
    pose_assumed: bool = False  # Plattenlage nur aus Q (keine gueltigen I/J)
    unsupported_codes: Tuple[str, ...] = ()  # plattenartige Codes mit nicht unterstuetzter Form


def classify_family(comment: str, profile_family: str) -> str:
    text = (comment or "").upper()
    # "ER25 Aufnahme" ist eine Spannzangenaufnahme, kein ER-Aussengewinde.
    if _HOLDER.search(text):
        return "holder"
    if _TCAP.search(text):
        return "tcap"  # Multifunktionsbohrer mit EINER Platte, kein gewoehnlicher U-Bohrer
    if profile_family in ("thread", "groove", "holder"):
        return profile_family
    if _DRILL.search(text):
        return "drill"
    if _FACING.search(text):
        return "facing"
    return "turning"


def classify_side(comment: str, profile_handed: str) -> str:
    if profile_handed in ("internal", "external"):
        return profile_handed
    text = (comment or "").upper()  # "ß".upper() == "SS"
    if _INTERNAL.search(text):
        return "internal"
    if _EXTERNAL.search(text):
        return "external"
    return "unknown"


def _family_number(family: Optional[str]) -> Optional[str]:
    match = re.match(r"(\d{1,2})GR", family or "")
    return match.group(1).lstrip("0") if match else None


def build_tool_pictogram(tool, profile: dict | None = None) -> ToolPictogram:
    """Stufenweise Darstellung: Q (Basis) -> I/J (wirksame Schneidenrichtungen) ->
    ISO-Plattenbezeichnung (Form/Groesse/Radius) -> Halterbezeichnung (Klasse/Seite/Masse).
    Jede Stufe ergaenzt nur, was eindeutig codiert ist; Widersprueche bleiben als `issues`
    sichtbar, die Darstellung bleibt erhalten. Die Werkzeugnummer geht nirgends ein."""
    profile = profile or {}
    comment = getattr(tool, "comment", "") or ""
    text = comment.upper()
    holders, _spans = parse_holder_designations(comment)
    holder = holders[0] if holders else None
    family = classify_family(comment, profile.get("family", "turning"))
    issues: List[PictogramIssue] = []
    if holder is not None and holder.tool_class == "groove" and family == "turning":
        family = "groove"  # Einstechhalter im Kommentar, Klasse sonst nicht genannt
    elif holder is not None and holder.tool_class and (
            (holder.tool_class == "turning" and family in ("groove", "thread", "drill", "tcap", "holder"))
            or (holder.tool_class == "groove" and family in ("facing", "thread", "drill", "tcap", "holder"))):
        issues.append(PictogramIssue("class_holder", detail=f"{family}|{holder.code}"))
    side = classify_side(comment, profile.get("handed", "neutral"))
    if family not in ("holder", "drill", "tcap"):
        if holder is not None and holder.side is not None:
            if side in ("internal", "external") and side != holder.side:
                issues.append(PictogramIssue("side_holder", detail=f"{side}|{holder.code}"))
            side = holder.side  # Haltercode vor freiem Kommentarwort
        elif _INTERNAL.search(text) and _EXTERNAL.search(text):
            issues.append(PictogramIssue("side_words", detail="internal|external"))
    if family in ("holder", "drill", "tcap"):
        side = "unknown"
    q = getattr(tool, "q", None)
    front = getattr(tool, "front_angle", None)
    back = getattr(tool, "back_angle", None)
    inserts = [] if family in ("holder", "groove", "thread") else parse_all_iso_inserts(comment)
    insert = inserts[0] if inserts else None
    unsupported = tuple(parse_unsupported_insert_codes(comment)) if family not in ("holder", "groove", "thread") else ()
    wedge = None
    # Aufnahmen haben keine Schneide; Bohrer nur mit erkannter Wendeplatte
    # (U-Bohrer), sonst bleibt I/J ungedeutet.
    if family != "holder" and (family != "drill" or insert is not None):
        wedge = insert_wedge(tool)
    has_ij = (front is not None and back is not None
              and not (abs(front) < 1e-9 and abs(back) < 1e-9)
              and abs(front - back) % 360.0 > 1e-9)  # I == J: kein Plattenwinkel
    if wedge is not None:
        geometry = GEOMETRY_WEDGE
    elif has_ij and family != "holder" and (family != "drill" or insert is not None):
        geometry = GEOMETRY_INCONSISTENT
    else:
        geometry = GEOMETRY_UNKNOWN
    d = getattr(tool, "d", 0.0) or 0.0
    table_radius = d / 2.0 if d > 0 else None
    if insert is not None and insert.corner_radius_mm and table_radius is not None \
            and abs(insert.corner_radius_mm - table_radius) > _RADIUS_TOL_MM:
        issues.append(PictogramIssue("radius", insert.corner_radius_mm, table_radius))
    if insert is not None and insert.nose_angle and wedge is not None and family != "drill" \
            and abs((wedge[1] - wedge[0]) - insert.nose_angle) > _ANGLE_TOL_DEG:
        issues.append(PictogramIssue("angle", insert.nose_angle, wedge[1] - wedge[0]))
    center = ORIENTATION_CENTER_DEG.get(q) if q is not None else None
    groove_w = profile.get("groove_width_mm") or None
    insert_family = parse_insert_family(comment)
    # --- Konflikte zwischen den Angaben (keine stille Auswahl) ---
    if len(inserts) > 1:
        issues.append(PictogramIssue("multiple_inserts", detail=", ".join(i.code for i in inserts)))
    if len(holders) > 1:
        issues.append(PictogramIssue("multiple_holders", detail=", ".join(h.code for h in holders)))
    if holder is not None and insert is not None:
        if holder.insert_shape and holder.insert_shape != insert.shape:
            issues.append(PictogramIssue("holder_insert_shape", detail=f"{holder.code}|{holder.insert_shape}|{insert.code}|{insert.shape}"))
        if holder.size_code is not None and insert.size_code is not None and holder.size_code != insert.size_code:
            issues.append(PictogramIssue("holder_insert_size", float(insert.size_code), float(holder.size_code),
                                         f"{holder.code}|{insert.code}"))
    if holder is not None and holder.insert_family and insert_family \
            and holder.insert_family.startswith(("1", "2", "3", "4", "5", "6", "7", "8", "9")) \
            and _family_number(holder.insert_family) != _family_number(insert_family):
        issues.append(PictogramIssue("holder_insert_family", detail=f"{holder.code}|{holder.insert_family}|{insert_family}"))
    if holder is not None and holder.groove_width_mm and groove_w and abs(holder.groove_width_mm - groove_w) > 0.005:
        issues.append(PictogramIssue("holder_width", groove_w, holder.groove_width_mm, holder.code))
    if not groove_w and holder is not None and holder.groove_width_mm and family == "groove":
        groove_w = holder.groove_width_mm  # Nutbreite nur aus dem Haltercode (z. B. MGEHR2525-3)
    tcap = None
    notes = []
    if family == "tcap" and insert is not None:
        size_code = insert.code[4:]
        tcap = TCAP_SIZES.get(size_code)
        if insert.shape != "X":
            # Datenblatt nennt fuer T-CAP XCMT-Platten (83,5 Grad); der Kommentar nicht.
            notes.append("tcap_xcmt")
    if unsupported and insert is None:
        notes.append("insert_unsupported")
    profile_match = _THREAD_PROFILE.search(text)
    thread_profile = float(profile_match.group(1)) if profile_match else None
    # Gewinde: eingeschlossener Profilwinkel aus I/J (kleinster Winkel zwischen beiden Kantenrichtungen,
    # auch ueber den 0/360-Uebergang) gegen die eindeutige Profilvorgabe "AG60" im Kommentar. Die
    # Seiten des Plattengrundkoerpers sind keine wirksamen Flanken und werden NICHT verglichen.
    if family == "thread" and thread_profile and front is not None and back is not None \
            and not (abs(front) < 1e-9 and abs(back) < 1e-9):
        included = abs(((front - back) + 180.0) % 360.0 - 180.0)
        if abs(included - thread_profile) > _ANGLE_TOL_DEG:
            issues.append(PictogramIssue("angle", thread_profile, included))
    pose_assumed = False
    groove_holder = holder is not None and holder.tool_class == "groove"
    if family == "groove" and center is not None and (side == "internal" or (groove_holder and side != "external")):
        mode = "groove_internal"
    elif family == "groove" and groove_w and center is not None:
        mode = "groove"
    elif family == "tcap" and wedge is not None and insert is not None:
        mode = "tcap"
    elif family == "thread" and side in ("external", "internal"):
        mode = "thread"
    elif insert is not None and not insert.special and family in ("turning", "facing", "drill") \
            and (wedge is not None or center is not None):
        mode = "plate"
        pose_assumed = wedge is None  # ISO-Plattenform bekannt, Lage nur aus Q (Standardlage)
        if pose_assumed:
            notes.append("pose_from_q")
    elif wedge is not None:
        mode = "wedge"
    elif family == "holder":
        mode = "holder"
    else:
        mode = "base"
    return ToolPictogram(
        tool_no=int(getattr(tool, "t", 0) or 0),
        q=q,
        front_angle=front,
        back_angle=back,
        nose_radius_mm=table_radius,
        family=family,
        side=side,
        geometry=geometry,
        wedge=wedge,
        center_deg=center,
        groove_width_mm=groove_w,
        insert=insert,
        issues=tuple(issues),
        render_mode=mode,
        holder=holder,
        insert_family=insert_family,
        tcap=tcap,
        thread_profile_deg=thread_profile,
        notes=tuple(notes),
        pose_assumed=pose_assumed,
        unsupported_codes=unsupported,
    )


# --- Gesamtdarstellung (Halter + Platte + wirksame Schneide), Qt-frei ----------
# Koordinaten in mm: x = Z, y = X (Mathematik-Winkel 0 = +Z, 90 = +X), die
# wirksame Schneidenspitze (LinuxCNC-Steuerpunkt) liegt im Ursprung.
# Abmessungen sind nur dort massstaeblich, wo sie aus Bezeichnung oder
# Herstellerzeichnung folgen (`nominal` = False); alles andere ist ein
# gekennzeichneter Nennwert (gestrichelt) bzw. mit Bruchmarken gekuerzt.
_NOMINAL_EDGE_MM = 8.0
_HOLDER_LENGTH_MM = 14.0
_BAR_LENGTH_MM = 16.0
_NOMINAL_BAR_MM = 6.0  # Bohrstangendurchmesser: nicht in den Werkzeugdaten, Nennwert
_AXIS_TOL = 0.17  # sin/cos darunter: Richtung nicht aus Q ableitbar -> Konvention (+X bzw. +Z)

Rect = Tuple[float, float, float, float]  # (x0, y0, x1, y1), x = Z, y = X
Segment = Tuple[float, float, float, float]


def holder_axis(family: str, side: str, mid_deg: float) -> Tuple[str, int]:
    """Schematische Halterachse (Konvention, keine Haltergeometrie): sie liegt
    IMMER parallel zu Z oder X und wird nie aus I/J gedreht.
    - Aussenwerkzeuge (Drehen, Plan, Stechen, Gewinde, unbekannte Seite):
      Halter kommt aus X an die Schneide.
    - Innenwerkzeuge (Bohrstangen: Drehen, Stechen, Gewinde), Bohrer, T-CAP
      und Aufnahmen: Achse parallel Z.
    Das Vorzeichen folgt der Richtung zur Plattenmitte (ab +-0,17 des
    Achsanteils), sonst +X bzw. +Z. Orientierungen, bei denen die Plattenmitte
    nahezu senkrecht zur Halterachse liegt (z. B. Aussenwerkzeug mit Q7), sind
    ein dokumentierter Konventionskonflikt: der Halter bleibt achsparallel."""
    rad = math.radians(mid_deg)
    if family in ("drill", "tcap", "holder") or side == "internal":
        return "Z", (-1 if math.cos(rad) < -_AXIS_TOL else 1)
    return "X", (-1 if math.sin(rad) < -_AXIS_TOL else 1)


def _rect(x0: float, y0: float, x1: float, y1: float) -> Rect:
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _bbox(points: Sequence[Tuple[float, float]]) -> Tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _break_marks(axis: str, along: float, p0: float, p1: float) -> List[Segment]:
    """Zwei Schraegstriche quer zur Halterachse: Werkzeug ist gekuerzt dargestellt."""
    out = []
    for d in (-0.5, 0.5):
        a0, a1 = along + d - 0.5, along + d + 0.5
        out.append((a0, p0, a1, p1) if axis == "Z" else (p0, a0, p1, a1))
    return out


def holder_rects(points: Sequence[Tuple[float, float]], axis: str, sign: int, shank_mm: Optional[float] = None,
                 offset_head: bool = False, length: float = _HOLDER_LENGTH_MM) -> List[Rect]:
    """Achsparalleler Halterblock hinter der Platte (Aussenwerkzeuge): er beginnt
    in der Plattenmitte und ist quer zur Achse auf die Platte zentriert.
    Breite nur mit bekannter Typdefinition (shank_mm), sonst nominal."""
    x0, y0, x1, y1 = _bbox(points)
    cx = sum(p[0] for p in points) / len(points)
    cy = sum(p[1] for p in points) / len(points)
    if axis == "Z":
        along_c, perp_c, p_min, p_max = cx, cy, y0, y1
    else:
        along_c, perp_c, p_min, p_max = cy, cx, x0, x1
    width = shank_mm or max(p_max - p_min, 4.0) * 1.25
    mid_p = (p_min + p_max) / 2.0
    s0, s1 = mid_p - width / 2.0, mid_p + width / 2.0
    a0, a1 = along_c, along_c + sign * length
    return [_rect(a0, s0, a1, s1) if axis == "Z" else _rect(s0, a0, s1, a1)]


def _bar_rects(points, sign, width=None, length=_BAR_LENGTH_MM, start_frac=0.35, protrusion=None):
    """Bohrstange parallel Z am vorderen Ende der Platte. Breite ist ein
    Nennwert (Stangendurchmesser steht nicht in den Werkzeugdaten); die Stange
    ist mit Bruchmarken gekuerzt. Ohne `protrusion` liegt die Stange mittig zur
    Platte, sonst steht die Schneidenseite der Platte um `protrusion` ueber."""
    x0, y0, x1, y1 = _bbox(points)
    width = width or _NOMINAL_BAR_MM
    if protrusion is None:
        mid_y = (y0 + y1) / 2.0
        ys = (mid_y - width / 2.0, mid_y + width / 2.0)
    elif (y0 + y1) / 2.0 < 0:  # Platte liegt unterhalb der Spitze
        ys = (y1 - protrusion - width, y1 - protrusion)
    else:
        ys = (y0 + protrusion, y0 + protrusion + width)
    start = x0 + start_frac * (x1 - x0) if sign > 0 else x1 - start_frac * (x1 - x0)
    end = start + sign * length
    return _rect(start, ys[0], end, ys[1]), ys, end


def _block_behind(points, axis, sign, width, protrusion, length=_HOLDER_LENGTH_MM):
    """Halterblock aus X (oder Z) hinter einer Platte: Stirnflaeche liegt
    `protrusion` hinter der Schneidenspitze, Breite mittig zur Platte."""
    x0, y0, x1, y1 = _bbox(points)
    if axis == "X":
        c = (x0 + x1) / 2.0
        face = y0 + protrusion if sign > 0 else y1 - protrusion
        return _rect(c - width / 2, face, c + width / 2, face + sign * length)
    c = (y0 + y1) / 2.0
    face = x0 + protrusion if sign > 0 else x1 - protrusion
    return _rect(face, c - width / 2, face + sign * length, c + width / 2)


def groove_corner_outline(width_mm: float, length_mm: float, body_ysign: int,
                         radius_mm: Optional[float]) -> List[Tuple[float, float]]:
    """Rechteckige Stechplatte (Inventor-Vereinfachung). Bezugspunkt = Z--Schneidenecke im Ursprung,
    die zweite Schneidenecke liegt um die Schneidenbreite in Z+ bei (width, 0); der Plattenkoerper
    erstreckt sich nach body_ysign * X. Nie als Mittelpunkt der Schneide berechnet; unabhaengig von I/J.
    Radius an den beiden Schneidenecken."""
    k = float(body_ysign)
    pts = [(0.0, 0.0), (width_mm, 0.0), (width_mm, k * length_mm), (0.0, k * length_mm)]
    out: List[Tuple[float, float]] = []
    for i, vertex in enumerate(pts):
        if radius_mm and i < 2:
            out.extend(_round_corner(pts[i - 1], vertex, pts[(i + 1) % 4], radius_mm))
        else:
            out.append(vertex)
    return out


def chamfered_rect(rect: Rect, corner_x: str, corner_y: str, size_x: float, size_y: float) -> List[Tuple[float, float]]:
    """Achsparalleles Rechteck mit einer abgeschraegten Ecke (Werkzeugkopf). corner_x: "min"|"max",
    corner_y: "min"|"max". Die Hauptachsen des Halters bleiben parallel zu X bzw. Z."""
    x0, y0, x1, y1 = rect
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]  # gegen den Uhrzeigersinn
    target = (x0 if corner_x == "min" else x1, y0 if corner_y == "min" else y1)
    out: List[Tuple[float, float]] = []
    for i, c in enumerate(corners):
        if c != target:
            out.append(c)
            continue
        prev, nxt = corners[i - 1], corners[(i + 1) % 4]

        def toward(other):
            dx, dy = other[0] - c[0], other[1] - c[1]
            size = size_x if dy == 0 else size_y  # waagerechte Kante: size_x, senkrechte: size_y
            length = math.hypot(dx, dy)
            return (c[0] + dx / length * size, c[1] + dy / length * size)
        out += [toward(prev), toward(nxt)]
    return out


def _centroid(points):
    return (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))


def _rotate(points, deg):
    r = math.radians(deg)
    c, s_ = math.cos(r), math.sin(r)
    return [(x * c - y * s_, x * s_ + y * c) for x, y in points]


# --- Feste Einbaulage der Gewindeplatten T8/T9 (Inventor-Referenzbilder) -------------------
# Die Plattenlage im Halter ist eine FESTE Vorlage je Bauform und haengt weder von I/J noch von Q
# ab. Relativgeometrie aus den Inventor-Screenshots (Einheit = Plattenseite s, nominal 7 mm):
#  - aussen (rechteckiger Schaft aus X, Schaft zeigt zum Betrachter nach +X): gleichseitiges
#    Dreieck, eine Seite steht senkrecht (entlang X) buendig mit der -Z-Flaeche des Schafts, die
#    dritte Ecke zeigt nach +Z; wirksame Spitze = Ecke am -X-Ende dieser Seite, sie steht ca.
#    0,09 s ueber die Schaftkante vor; Schaftbreite ~ 1,0 s.
#  - innen (Bohrstange entlang Z): gleiche Dreiecksform und -ausrichtung (senkrechte Seite
#    auf der -Z-Seite, dritte Ecke nach +Z), wirksame Spitze = Ecke am +X-Ende der Seite, sie steht
#    ca. 0,11 s radial ueber die Stange vor; Stangendurchmesser ~ 1,15 s.
# Die Zuordnung der Bilder zu T8 (rechteckiger Schaft) bzw. T9 (Bohrstange) ist aus der
# Halterform erschlossen, nicht beschriftet. Abmessungen sind nominal; nur Verhaeltnisse
# stammen aus den Bildern. Wirksame Flanken der Platte = die beiden Dreiecksseiten an der Spitze.
@dataclass(frozen=True)
class ThreadPlateTemplate:
    side: str  # "external" | "internal"
    plate: Tuple[Tuple[float, float], ...]  # Dreieck in Einheiten s, Spitze im Ursprung (x = Z, y = X)
    holder: Tuple[float, float, float, float]  # (x0, y0, x1, y1) in s; Laenge nach +Z bzw. +X ist offen
    axis: str  # Halterachse "X" (Schaft) | "Z" (Stange)
    sign: int  # Richtung der Halterachse weg von der Platte

    def flank_angles(self) -> Tuple[float, float]:
        """Richtungen (Grad, 0 = +Z, 90 = +X) der beiden Dreiecksseiten an der Spitze."""
        return tuple(sorted(
            math.degrees(math.atan2(p[1], p[0])) % 360.0 for p in (self.plate[1], self.plate[2])))


_H = math.sqrt(3.0) / 2.0
THREAD_PLATE_TEMPLATES = {
    "external": ThreadPlateTemplate(
        "external", ((0.0, 0.0), (0.0, 1.0), (_H, 0.5)), (0.0, 0.094, 1.0, 0.094), "X", 1),
    "internal": ThreadPlateTemplate(
        "internal", ((0.0, 0.0), (_H, -0.5 - 0.0), (0.0, -1.0)), (0.0, -1.26, 1.0, -0.106), "Z", 1),
}
_THREAD_SIDE_MM = 7.0  # Plattenseite: Nennwert
_THREAD_HOLDER_LENGTH_MM = 13.0
_THREAD_BAR_LENGTH_MM = 17.0
_THREAD_TIP_FREE = {"external": 0.094, "internal": 0.106}  # Spitze steht um so viel s ueber den Halter


def thread_template_geometry(side: str) -> dict:
    """Plattenumriss, Halterrechteck und Bruchmarken (mm) aus der festen Vorlage; keine I/J-Abhaengigkeit."""
    t = THREAD_PLATE_TEMPLATES[side]
    k = _THREAD_SIDE_MM
    plate = [(x * k, y * k) for x, y in t.plate]
    if side == "external":
        x0, y0, x1, y1 = t.holder
        far = y0 * k + _THREAD_HOLDER_LENGTH_MM
        rect = _rect(x0 * k, y0 * k, x1 * k, far)
        lines = _break_marks("X", far, x0 * k, x1 * k)
    else:
        x0, y0, x1, y1 = t.holder
        # Stangendurchmesser ~1,15 s, buendig mit der Plattenunterseite (-X-Seite) der freien Ecke
        far = _THREAD_BAR_LENGTH_MM
        rect = _rect(x0 * k, y0 * k, far, y1 * k)
        lines = _break_marks("Z", far, y0 * k, y1 * k)
    return {"plate": plate, "holder": rect, "lines": lines, "template": t}


def neutral_holder_axis(family: str, side: str, center_deg: float) -> Tuple[str, int]:
    """Halterachse der neutralen Darstellungen (nur Q, bzw. Q+I/J ohne Plattenbezeichnung): bei bekannter
    Seite/Klasse wie `holder_axis`, sonst die Achse, zu der die Q-Mittellinie naeher liegt (Gleichstand -> X).
    Ausschliesslich aus Q - I/J drehen oder verschieben den Halter nicht."""
    if side in ("external", "internal") or family in ("drill", "tcap", "holder"):
        return holder_axis(family, side, center_deg)
    rad = math.radians(center_deg)
    if abs(math.cos(rad)) > abs(math.sin(rad)) + 1e-9:
        return "Z", (1 if math.cos(rad) >= 0 else -1)
    return "X", (1 if math.sin(rad) >= 0 else -1)


def _fan_points(lo: float, hi: float, radius: float, steps: int = 12) -> List[Tuple[float, float]]:
    """Kreissektor (Spitze im Ursprung) zwischen den Richtungen lo und hi in Grad."""
    pts = [(0.0, 0.0)]
    for i in range(steps + 1):
        a = math.radians(lo + (hi - lo) * i / steps)
        pts.append((radius * math.cos(a), radius * math.sin(a)))
    return pts


def build_pictogram_shapes(picto: ToolPictogram) -> dict:
    """Alle Zeichenelemente: `plate` (Umriss) / `circle`, `edges` (wirksame
    Kanten I/J als Strahlen), `edge_segments` (hervorgehobene Schneidkante ohne
    I/J-Strahl), `holder` (achsparallele Rechtecke, schematisch), `cutouts`
    (Aussparungen im Hintergrundton), `lines` (Bruchmarken/Mittellinien) und
    `nominal` (Plattenmasse nicht aus den Daten)."""
    mode = picto.render_mode
    out = {"mode": mode, "plate": None, "circle": None, "nominal": False, "edges": [], "edge_segments": [],
           "holder": [], "cutouts": [], "lines": [], "axis": None, "sign": 1,
           "screws": [], "tip": None, "pockets": [], "grooves": [], "holder_solid": False,
           "template_flanks": None, "holder_polys": [], "fan": None, "pose_assumed": False}
    htype = picto.holder.type if picto.holder else None
    lo = hi = None
    if picto.wedge is not None:
        lo, hi = picto.wedge
    mid = (lo + hi) / 2.0 if lo is not None else (picto.center_deg if picto.center_deg is not None else 0.0)
    out["pose_assumed"] = picto.pose_assumed

    if mode == "plate":
        ins = picto.insert
        radius = ins.corner_radius_mm or picto.nose_radius_mm
        if lo is None:  # keine gueltigen I/J: Standardlage der ISO-Platte um die Q-Mittellinie
            half = (ins.nose_angle or 0.0) / 2.0
            plo, phi = mid - half, mid + half
        else:
            plo, phi = lo, hi
        outline = plate_outline(ins, plo, phi, radius_mm=radius)
        out["nominal"] = outline["nominal"]
        edge_len = (ins.side_mm or _NOMINAL_EDGE_MM) * 0.9
        if outline["circle"] is not None:
            (cx, cy), cr = outline["circle"]
            out["circle"] = ((cx, cy), cr)
            points = [(cx - cr, cy - cr), (cx + cr, cy + cr), (0.0, 0.0)]
        else:
            out["plate"] = outline["points"]
            points = list(outline["points"]) + [(0.0, 0.0)]
        if lo is not None:  # wirksame Schneidenrichtungen nur aus gueltigen I/J
            out["edges"] = [(picto.front_angle, edge_len, "I"), (picto.back_angle, edge_len, "J")]
        out["tip"] = (0.0, 0.0)
        if out["circle"] is not None:
            out["screws"] = [(out["circle"][0][0], out["circle"][0][1], min(0.32 * out["circle"][1], 1.0))]
        else:
            out["screws"] = [(*_centroid(outline["points"]), min(0.16 * (ins.side_mm or _NOMINAL_EDGE_MM), 1.0))]
        axis, sign = holder_axis(picto.family, picto.side, mid)
        out["axis"], out["sign"], out["holder_solid"] = axis, sign, True
        bx0, by0, bx1, by1 = _bbox(points)
        bw, bh = bx1 - bx0, by1 - by0
        pcx, pcy = _centroid(points)
        if axis == "Z":
            # Innendrehen (Inventor T5): Bohrstange entlang Z, Platte am vorderen Ende, Stangendurchmesser
            # ~ Plattengroesse (Nennwert), Schneidenseite der Platte schliesst fast buendig mit der Stange ab.
            width = min(max(0.85 * bh, 5.0), 10.0)
            inset = 0.06 * bh
            ys = (by1 - inset - width, by1 - inset) if pcy < 0 else (by0 + inset, by0 + inset + width)
            front = bx0 + 0.15 * bw if sign > 0 else bx1 - 0.15 * bw
            end = front + sign * 20.0
            out["holder"] = [_rect(front, ys[0], end, ys[1])]
            out["lines"] = _break_marks("Z", end, ys[0], ys[1])
        else:
            # Aussendrehen (Inventor T2/T12): massiver Schaft aus X, ca. 1,8-fache Plattenbreite, Platte
            # sitzt am Kopf buendig an der Spitzenseite in der Tasche; Kopfecke auf der Koerperseite abgeschraegt.
            width = max(1.8 * bw, 7.0)
            if abs(pcx) < 0.15 * bw:
                hx0, flank = pcx - width / 2.0, "max"
            elif pcx > 0:
                hx0, flank = bx0 + 0.1 * bw, "max"
            else:
                hx0, flank = bx1 - 0.1 * bw - width, "min"
            face = by0 + 0.3 * bh if sign > 0 else by1 - 0.3 * bh
            rect = _rect(hx0, face, hx0 + width, face + sign * 14.0)
            out["holder"] = [rect]
            cut = 0.4 * width
            out["holder_polys"] = [chamfered_rect(rect, flank, "min" if sign > 0 else "max", cut, cut)]
        if out["plate"]:
            k = 1.12  # Plattentasche: dunkler Rand um die Platte, nur im Halter sichtbar
            out["pockets"] = [[(pcx + (px - pcx) * k, pcy + (py - pcy) * k) for px, py in out["plate"]]]

    elif mode == "tcap":
        # T-CAP: zylindrischer Koerper parallel Z, EINE Platte an der planen
        # Stirnseite (Zeichnung doc/TCAP.png). Plattenmasse (XCMT) unbekannt -> nominal.
        ins = picto.insert
        known = picto.tcap
        phi = known[0] if known else 10.0
        shank = known[1] if known else 12.0
        radius = ins.corner_radius_mm or picto.nose_radius_mm
        side_len = 0.55 * phi
        outline = plate_outline(ins, lo, hi, side_mm=side_len, radius_mm=radius, nose_deg=XCMT_NOSE_DEG)
        out["plate"], out["nominal"] = outline["points"], True
        out["edges"] = [(picto.front_angle, side_len * 0.9, "I"), (picto.back_angle, side_len * 0.9, "J")]
        axis, sign = holder_axis("tcap", "unknown", mid)
        out["axis"], out["sign"] = axis, sign
        head_len, shank_len = 12.0, 8.0
        yc = -phi / 2.0
        face = 0.0
        far = sign * head_len
        out["holder"] = [_rect(face, yc - phi / 2, far, yc + phi / 2),
                         _rect(far, yc - shank / 2, far + sign * shank_len, yc + shank / 2)]
        out["lines"] = _break_marks("Z", far + sign * shank_len, yc - shank / 2, yc + shank / 2) \
            + [(face, yc, far + sign * shank_len, yc)]
        out["tip"] = (0.0, 0.0)
        out["screws"] = [(*_centroid(outline["points"]), 0.10 * phi)]
        # angedeuteter Spanraum hinter der Platte (Fotos: Ausfraesung vor dem Schaft); Form/Tiefe nicht bekannt
        out["cutouts"] = [_rect(sign * (side_len + 0.8), -0.34 * phi, sign * (head_len - 1.0), -0.06 * phi)]

    elif mode == "groove":
        # Aussenstechen (Inventor T4): breiter massiver Halter aus X mit abgeschraegter Schulter, langes
        # schmales rechteckiges Blatt, Blattkante buendig an der Z--Seite des Halters. Bezugspunkt = Z--
        # Schneidenecke (nie die Schneidenmitte); zweite Ecke um die Breite (MGMN200: 2,00 mm) in Z+.
        # Blattlaenge/Halterbreite sind schematisch (nominal); I/J beeinflussen die Kontur nicht.
        w = picto.groove_width_mm
        c = picto.center_deg
        ysign = -1 if (c is not None and math.sin(math.radians(c)) < -_AXIS_TOL) else 1
        protrude, inside, holder_w, holder_len = 7.0, 2.5, 4.0 * w, 11.0
        out["plate"] = groove_corner_outline(w, protrude + inside, ysign, picto.nose_radius_mm)
        out["nominal"], out["holder_solid"] = True, True
        out["axis"], out["sign"] = "X", ysign
        face = ysign * protrude
        far = face + ysign * holder_len
        rect = _rect(0.0, face, holder_w, far)
        out["holder"] = [rect]
        slope = holder_w - w
        out["holder_polys"] = [[(0.0, face), (w, face), (holder_w, face + ysign * slope),
                                (holder_w, far), (0.0, far)]]
        out["edge_segments"] = [(0.0, 0.0, w, 0.0)]  # Schneidkante von der Z--Ecke (Bezugspunkt) nach Z+
        out["tip"] = (0.0, 0.0)

    elif mode == "groove_internal":
        # Inneneinstich (Inventor T7): Bohrstange entlang Z (SNGR: Schaft, f, L1 aus dem Datenblatt),
        # rechteckige Stechplatte, Z--Seite frei, Plattenfront buendig mit der Stangenstirnflaeche,
        # Schneide steht radial um f - d/2 ueber die Stange. Bezugspunkt = Z--Schneidenecke, zweite
        # Ecke um die Plattenbreite in Z+. Plattenbreite/-hoehe sind unbekannt -> nominal (2,0 / 5,8 mm).
        d = htype.shank_mm if htype else 8.0
        f = (htype.axis_to_edge_mm if htype and htype.axis_to_edge_mm else d / 2.0 + 1.5)
        head = (htype.head_length_mm if htype and htype.head_length_mm else 12.0)
        up = 1 if (picto.center_deg is None or math.sin(math.radians(picto.center_deg)) < 0) else -1
        plate_w = picto.groove_width_mm or 2.0  # Breite aus MGMN/MRMN-Code oder Haltercode, sonst nominal
        plate_h = (f - d / 2.0) + 4.0
        bar_top = -(f - d / 2.0)
        out["plate"] = groove_corner_outline(plate_w, plate_h, -up, picto.nose_radius_mm)
        out["nominal"], out["holder_solid"] = True, True
        bar = _rect(0.0, up * (-f - d / 2.0), head, up * (-f + d / 2.0))
        shoulder = _rect(0.0, up * bar_top, 4.5, up * (bar_top + 0.9)) if htype and htype.offset_head else None
        out["holder"] = [bar] + ([shoulder] if shoulder else [])
        out["lines"] = _break_marks("Z", head, up * (-f - d / 2.0), up * (-f + d / 2.0)) \
            + [(0.0, up * -f, head, up * -f)]
        out["edge_segments"] = [(0.0, 0.0, plate_w, 0.0)]
        out["edges"] = [(picto.front_angle, 2.5, "I"), (picto.back_angle, 2.5, "J")] if lo is not None else []
        out["axis"], out["sign"] = "Z", 1
        out["tip"] = (0.0, 0.0)

    elif mode == "thread":
        # Gewindewerkzeug: FESTE Haltervorlage je Bauform (Inventor-Referenz), unabhaengig von I/J/Q.
        # Reihenfolge: Halter/Kopf -> Plattentasche -> Platte -> wirksame Flanken (I/J) -> Spitze.
        geo = thread_template_geometry(picto.side)
        pts = geo["plate"]
        out["plate"], out["nominal"], out["holder_solid"] = pts, True, True
        out["holder"], out["lines"] = [geo["holder"]], geo["lines"]
        out["axis"], out["sign"] = geo["template"].axis, geo["template"].sign
        out["tip"] = (0.0, 0.0)
        cx, cy = _centroid(pts)
        out["screws"] = [(cx, cy, 0.9)]
        k = 1.16  # Plattentasche: etwas groesser als die Platte, nur innerhalb des Halters sichtbar
        out["pockets"] = [[(cx + (px - cx) * k, cy + (py - cy) * k) for px, py in pts]]
        out["template_flanks"] = geo["template"].flank_angles()
        # wirksame Schneidkanten laut Tabelle (I/J): nur gezeichnet, drehen nichts
        if picto.front_angle is not None and picto.back_angle is not None \
                and not (abs(picto.front_angle) < 1e-9 and abs(picto.back_angle) < 1e-9):
            out["edges"] = [(picto.front_angle, 2.4, "I"), (picto.back_angle, 2.4, "J")]

    elif mode == "wedge" and lo is not None:
        # Nur I/J gueltig, keine Plattenbezeichnung: es wird KEINE Plattenform erfunden. Gezeigt werden die
        # wirksamen Schneidenrichtungen und der von ihnen eingeschlossene Keil (Faecher, schematisch).
        edge_len = _NOMINAL_EDGE_MM
        out["fan"] = _fan_points(lo, hi, edge_len)
        out["nominal"] = True
        out["edges"] = [(picto.front_angle, edge_len, "I"), (picto.back_angle, edge_len, "J")]
        axis, sign = neutral_holder_axis(picto.family, picto.side, picto.center_deg if picto.center_deg is not None else mid)
        out["axis"], out["sign"] = axis, sign
        out["holder"] = holder_rects(out["fan"], axis, sign)
        out["tip"] = (0.0, 0.0)

    elif mode == "base":
        # Grunddarstellung nur aus Q: Orientierungssektor (Richtungen, in denen der Plattenkoerper liegen darf),
        # Q-Mittellinie und ein neutraler, gestrichelter Schaft. Weder Plattenform noch Werkzeugtyp sind
        # aus Q allein ableitbar - deshalb keine Platte. Ohne gueltiges Q bleibt nur die Spitze.
        out["nominal"] = True
        out["tip"] = (0.0, 0.0)
        c = picto.center_deg
        if c is not None and picto.q in _HALF_SECTOR_DEG:
            out["fan"] = _fan_points(c - _HALF_SECTOR_DEG[picto.q], c + _HALF_SECTOR_DEG[picto.q], _NOMINAL_EDGE_MM * 0.75)
            rad = math.radians(c)
            out["lines"] = [(0.0, 0.0, _NOMINAL_EDGE_MM * 0.75 * math.cos(rad), _NOMINAL_EDGE_MM * 0.75 * math.sin(rad))]
            axis, sign = neutral_holder_axis(picto.family, picto.side, c)
            out["axis"], out["sign"] = axis, sign
            width, length = 6.0, _HOLDER_LENGTH_MM
            t = math.sin(rad) if axis == "Z" else math.cos(rad)
            lo_p, hi_p = (-width / 2.0, width / 2.0) if abs(t) < _AXIS_TOL else \
                ((0.0, width) if t > 0 else (-width, 0.0))
            rect = _rect(0.0, lo_p, sign * length, hi_p) if axis == "Z" else _rect(lo_p, 0.0, hi_p, sign * length)
            out["holder"] = [rect]
            far = sign * length
            out["lines"] += _break_marks(axis, far, lo_p, hi_p)

    elif mode == "holder":
        # ER25-Aufnahme: Zylinder parallel Z mit Spannmutter, Spannzangenoeffnung zur
        # Werkzeugseite. Konvention: die Werkzeugspitze zeigt entgegen der Q-Mittellinie
        # (Q7: Mittellinie +Z -> Oeffnung nach -Z); ohne Q-Angabe -Z (zum Spannfutter).
        c = picto.center_deg
        open_sign = -1.0
        if c is not None and abs(math.cos(math.radians(c))) > _AXIS_TOL:
            open_sign = -1.0 if math.cos(math.radians(c)) > 0 else 1.0
        out["axis"], out["sign"] = "Z", int(-open_sign)  # Koerper zeigt von der Oeffnung weg
        nut, body = 6.0, 10.0
        away = -open_sign  # Oeffnungsflaeche bei x = 0, Koerper erstreckt sich von der Oeffnung weg
        out["holder"] = [_rect(0.0, -6.0, away * nut, 6.0), _rect(away * nut, -4.5, away * (nut + body), 4.5)]
        out["cutouts"] = [_rect(0.0, -2.0, away * 5.0, 2.0)]
        out["lines"] = [(0.0, 0.0, away * (nut + body), 0.0)] \
            + _break_marks("Z", away * (nut + body), -4.5, 4.5)
    return out
