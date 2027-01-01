"""Zentrale Rohteilgeometrie: Rund, Rohr, Rechteck/Vierkant und regelmaessiges Vieleck.

Eine einzige Quelle fuer alle geometrischen Groessen des Rohteilquerschnitts. Vorschau, Generatoren, Sicherheitspruefungen und
Formulare rechnen nicht selbst, sondern fragen `StockGeometry`.

Zwei Durchmesser sind zu unterscheiden:

* `d_rot`  - aeusserer Rotationsdurchmesser (Huellkreis um die Spindelachse). Bei rotierender Spindel ist alles bis dorthin
  potenziell materialbelegt; Eilgaenge, Anfahrten und Rueckzuege rechnen mit dieser Huelle.
* `d_full` - Vollmaterialdurchmesser (Inkreis). Nur bis dorthin ist der Querschnitt ueber den ganzen Umfang vorhanden; eine
  vollstaendig runde Fertigflaeche ist nur bis `d_full` herstellbar.

Die Erzeugung rechnet mit `xa = d_rot` (aufgerundet auf 1 µm, damit ein nach aussen noetiger Abstand durch NC-Rundung nie kleiner wird);
das bestehende Materialmodell (bekannte Oberflaeche je Z-Abschnitt aus den Schnitten frueherer Schritte) liefert damit die fortschreitende
Reduktion der Rotationshuelle: ein Umfangsschnitt auf Durchmesser D entfernt alles ausserhalb D, die Huelle wird zu D.

Modellgrenzen: Rohteil zentrisch, konstanter Querschnitt ueber die Rohteillaenge, regelmaessiges Vieleck, keine C-Achsen-Ausrichtung."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Tuple

from .gcode_utils import LocalizedValueError

SHAPE_CYLINDER = "cylinder"
SHAPE_TUBE = "tube"
SHAPE_RECTANGLE = "rectangle"
SHAPE_POLYGON = "polygon"
ROUND_SHAPES = (SHAPE_CYLINDER, SHAPE_TUBE)
NON_ROUND_SHAPES = (SHAPE_RECTANGLE, SHAPE_POLYGON)
MAX_EDGES = 99
EPS = 1e-6

Point = Tuple[float, float]


def _number(value: object) -> Optional[float]:
    try:
        number = float(value)                      # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def ceil_um(value: float) -> float:
    """Auf 1 µm nach oben: die Huelle wird in der NC-Ausgabe nie kleiner als die Geometrie."""
    return math.ceil(value * 1000.0 - 1e-7) / 1000.0


def rotation_diameter_rectangle(width: float, height: float) -> float:
    return math.hypot(width, height)


def rotation_diameter_polygon(across_flats: float, edges: int) -> float:
    return across_flats / math.cos(math.pi / edges)


@dataclass(frozen=True)
class StockGeometry:
    shape: str
    d_rot: float                       # aeusserer Rotationsdurchmesser (exakt)
    d_full: float                      # Vollmaterialdurchmesser (Inkreis)
    width: Optional[float] = None      # Rechteck: Breite
    height: Optional[float] = None     # Rechteck: Hoehe
    edges: Optional[int] = None        # Vieleck: Kantenzahl
    across_flats: Optional[float] = None   # Vieleck: Inkreisdurchmesser (gerade Kantenzahl: Schluesselweite)

    @property
    def is_round(self) -> bool:
        return self.shape in ROUND_SHAPES

    @property
    def r_rot(self) -> float:
        return self.d_rot / 2.0

    @property
    def r_full(self) -> float:
        return self.d_full / 2.0

    @property
    def label(self) -> str:
        """Sprachneutrale Kurzbezeichnung fuer Meldungen: `40x30 mm` bzw. `n=6, Ø36 mm`."""
        if self.shape == SHAPE_RECTANGLE:
            return f"{self.width:g}x{self.height:g} mm"
        if self.shape == SHAPE_POLYGON:
            return f"n={self.edges} / Ø{self.across_flats:g} mm"
        return f"Ø{self.d_rot:g} mm"

    @property
    def xa(self) -> float:
        """Rohteildurchmesser fuer Erzeugung und Sicherheitsabstaende: Huelle, auf 1 µm nach oben."""
        return self.d_rot if self.is_round else ceil_um(self.d_rot)

    def is_partial_round(self, diameter: float, tol: float = 1e-4) -> bool:
        """True: ein Umfangsschnitt auf `diameter` liefert KEINEN vollstaendig runden Querschnitt (Vollmaterialdurchmesser
        < diameter < Rotationsdurchmesser). Rundmaterial: nie."""
        return (not self.is_round) and self.d_full + tol < diameter < self.d_rot - tol

    def cross_section(self) -> List[Point]:
        """Eckpunkte des Querschnitts (X, Y) um die Spindelachse; Rund/Rohr: leer (Kreis). Flachseite des Vielecks oben."""
        if self.shape == SHAPE_RECTANGLE:
            w, h = (self.width or 0.0) / 2.0, (self.height or 0.0) / 2.0
            return [(-w, -h), (w, -h), (w, h), (-w, h)]
        if self.shape == SHAPE_POLYGON and self.edges:
            radius = self.r_rot
            offset = math.pi / 2.0 + math.pi / self.edges
            return [(radius * math.cos(offset + 2.0 * math.pi * k / self.edges),
                     radius * math.sin(offset + 2.0 * math.pi * k / self.edges)) for k in range(self.edges)]
        return []

    def describe(self) -> Dict[str, object]:
        return {"shape": self.shape, "d_rot": self.d_rot, "d_full": self.d_full, "width": self.width, "height": self.height,
                "edges": self.edges, "across_flats": self.across_flats}


def normalize_shape(value: object) -> str:
    text = str(value if value is not None else "").strip().lower()
    return {"": SHAPE_CYLINDER, "zylinder": SHAPE_CYLINDER, "rund": SHAPE_CYLINDER, "bar": SHAPE_CYLINDER, "round": SHAPE_CYLINDER, "rohr": SHAPE_TUBE, "rechteck": SHAPE_RECTANGLE,
            "vierkant": SHAPE_RECTANGLE, "n-eck": SHAPE_POLYGON, "polygon": SHAPE_POLYGON}.get(text, text)


def from_settings(settings: Optional[Mapping[str, object]]) -> StockGeometry:
    """Rohteilgeometrie aus den Programmeinstellungen. Ungueltige oder unvollstaendige Angaben -> `LocalizedValueError`
    (nie stillschweigend als Rundmaterial gedeutet). Rund/Rohr: Durchmesser `xa` unveraendert."""
    s = settings or {}
    shape = normalize_shape(s.get("shape"))
    if shape in ROUND_SHAPES:
        xa = _number(s.get("xa"))
        value = xa if xa is not None else 0.0
        return StockGeometry(shape, value, value)
    if shape == SHAPE_RECTANGLE:
        w, h = _number(s.get("w")), _number(s.get("l"))
        if w is None or h is None or w <= EPS or h <= EPS:
            raise LocalizedValueError("message.stock.rectangle_invalid", w=_fmt(s.get("w")), h=_fmt(s.get("l")))
        return StockGeometry(shape, rotation_diameter_rectangle(w, h), min(w, h), width=w, height=h)
    if shape == SHAPE_POLYGON:
        raw_n, sw = _number(s.get("n_edges")), _number(s.get("sw"))
        if raw_n is None or abs(raw_n - round(raw_n)) > 1e-9 or not 3 <= round(raw_n) <= MAX_EDGES:
            raise LocalizedValueError("message.stock.polygon_edges_invalid", n=_fmt(s.get("n_edges")))
        if sw is None or sw <= EPS:
            raise LocalizedValueError("message.stock.polygon_size_invalid", sw=_fmt(s.get("sw")))
        n = int(round(raw_n))
        return StockGeometry(shape, rotation_diameter_polygon(sw, n), sw, edges=n, across_flats=sw)
    raise LocalizedValueError("message.stock.shape_unknown", shape=str(s.get("shape")))


def _fmt(value: object) -> str:
    number = _number(value)
    return "?" if number is None else f"{number:g}"


def normalize_settings(settings: Dict[str, object]) -> StockGeometry:
    """Setzt bei Rechteck/Vieleck `xa` auf die Rotationshuelle und legt `stock_d_rot`/`stock_d_full` ab (idempotent). Rund/Rohr:
    keine Aenderung der Einstellungen. Rueckgabe: die Geometrie."""
    geometry = from_settings(settings)
    if not geometry.is_round:
        settings["xa"] = geometry.xa
        settings["stock_d_rot"] = geometry.d_rot
        settings["stock_d_full"] = geometry.d_full
        settings["stock_shape"] = geometry.shape
    return geometry


def from_normalized(settings: Optional[Mapping[str, object]]) -> Optional[StockGeometry]:
    """Geometrie ohne Fehler (None bei ungueltiger Definition) - fuer Vorschau und Anzeige."""
    try:
        return from_settings(settings)
    except LocalizedValueError:
        return None


# ---- Herstellbarkeit der Sollgeometrie ----------------------------------------------------------------------------------

_FINISH_MODES = {"finish": True, "rough_finish": True, "rough": False, 1: True, 2: True, 0: False, 1.0: True, 2.0: True, 0.0: False}


def partial_round_contour_hit(stock: StockGeometry, points: List[Point]):
    """Erste Konturstelle einer Aussenkontur (Durchmesser, Z), deren Mantelflaeche (Zylinder/Kegel/Bogen, also mit Z-Aenderung)
    im Bereich zwischen Vollmaterial- und Rotationsdurchmesser liegt: dort entsteht kein vollstaendig runder Querschnitt.
    Planflaechen (konstantes Z, Schultern) sind davon nicht betroffen. None: herstellbar."""
    if stock.is_round:
        return None
    for (d1, z1), (d2, z2) in zip(points, points[1:]):
        if abs(z2 - z1) < 1e-9:
            continue
        lo, hi = sorted((float(d1), float(d2)))
        if hi > stock.d_full + 1e-4 and lo < stock.d_rot - 1e-4:
            diameter = min(hi, stock.d_rot)
            z = z2 if abs(d2 - diameter) < abs(d1 - diameter) else z1
            return diameter, z
    return None


def is_finishing_mode(mode: object) -> bool:
    key = mode.strip().lower() if isinstance(mode, str) else mode
    return bool(_FINISH_MODES.get(key, False))
