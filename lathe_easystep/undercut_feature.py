"""Gemeinsame DIN-76-Freistichfunktion fuer Gewindereiter und Reiter "Freistich" (Aufgabe 19I-2, 2026-10-21).

Arbeitspaket 1 von 19I-1: aus den Gewindedaten die passende DIN-76-1-Form, die Grundprofilmasse und die Konturelemente
des Freistichs bestimmen - EINE Funktion fuer beide spaeteren Reiter. Isoliert, Qt-frei, noch nicht mit Generator,
Pruefungen, Oberflaeche oder Dateiformat verbunden.

Es gibt hier weder eine Normtabelle noch eine eigene Geometrie: Tabellen und Kontur kommen ausschliesslich aus
`din76_undercut.undercut` (Tabelle 1 und 2, Bild 3 und 5), die NC-Uebersetzung und ihre Pruefung aus `din76_nc`.
Neu sind nur die Auswahl der Form, die Grundprofilmasse und die Umsetzung in das Primitivformat der Kontur.

Festlegungen (19I-2):
- Form: aussen A (normal) / B (kurz), innen C (normal) / D (kurz).
- Grundprofil metrischer ISO-Gewinde nach ISO 724: H = sqrt(3)/2 * P, D1 = D - 5/4 * H, d3 = d - 17/12 * H. Das sind
  NORMATIVE NENNMASSE. Nicht daraus abgeleitet sind Toleranzlagen und die tatsaechlich gefertigten Masse (G76-Tiefe
  `thread_depth`, reale Bohrung, Konturdurchmesser); diese gehoeren in die Pruefung gegen die Werkstueckkontur.
- Gewinde-Oberflaeche: aussen der Nenndurchmesser d (so rechnet `din76_undercut`); innen standardmaessig das Nennmass
  D1. Wird die REALE Bohrung als `bore_diameter` uebergeben, ist sie die Oberflaeche, an der die Flanke endet (Bild 5:
  Kernlochdurchmesser); `surface_deviation` weist den Unterschied zu D1 aus. Eine Toleranzpruefung (z. B. 6H) findet
  hier ausdruecklich NICHT statt - sie ist Sache der Bauraumpruefung gegen die Werkstueckkontur.
- Flankenwinkel immer 30° (`din76_undercut.PREFERRED_FLANK_DEG`) und g2 immer der Normhoechstwert ("max"): beides ist
  hier keine Eingabe, nichts wird automatisch verkuerzt oder variiert.
- Offene Quellenfrage (dokumentiert, nicht entschieden): Tabelle 2 der DIN 76-1:2004-06 ueberschreibt die zweite
  Laengenspalte mit "g1 Max."; `din76_undercut` liest sie nach Bild 5 als g2 max (am deutschen Originaltext nicht
  bestaetigt). Alle Innenformen (C, D) tragen deshalb den Hinweis `TABLE_2_NOTE`.
Fehlerhafte oder nicht unterstuetzte Eingaben werden mit `Din76FeatureError` zurueckgewiesen; geometrisch nicht
erfuellbare Kombinationen (z. B. zu kleiner Durchmesser fuer die Tabellenzeile) wirft `din76_undercut` als `Din76Error`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from . import din76_nc
from .din76_undercut import (
    NORM,
    PREFERRED_FLANK_DEG,
    Arc,
    Din76Error,
    Din76Undercut,
    _TABLE_1,                      # nur Schluessel (unterstuetzte Steigungen) - keine zweite Tabelle
    undercut,
)

BASIC_PROFILE_NORM = "ISO 724"
TABLE_2_NOTE = "table2_second_length_column_read_as_g2_max_unconfirmed"
SURFACE_NOMINAL = "nominal"
SURFACE_ACTUAL = "actual"
PROFILE_METRIC = "metric"
_SQRT3_HALF = math.sqrt(3.0) / 2.0


class Din76FeatureError(Din76Error):
    """Eingabe fehlerhaft oder nicht unterstuetzt - nichts wird ersetzt oder angepasst."""


@dataclass(frozen=True)
class BasicProfile:
    """Grundprofilmasse eines metrischen ISO-Gewindes (ISO 724): NENNMASSE, keine Fertigungsmasse."""
    diameter: float            # Nenndurchmesser d bzw. D
    pitch: float
    height: float              # H = sqrt(3)/2 * P
    minor_internal: float      # D1 = D - 5/4 * H (Kernloch Innengewinde)
    minor_external: float      # d3 = d - 17/12 * H (Kern Aussengewinde)
    norm: str = BASIC_PROFILE_NORM


@dataclass(frozen=True)
class Din76Feature:
    """Ergebnis von `din76_feature`: Form, Grundprofil und die Konturelemente aus `din76_undercut`."""
    norm: str
    form: str                          # "A" / "B" aussen, "C" / "D" innen
    internal: bool
    short: bool
    diameter: float
    pitch: float
    face_z: float
    direction: float
    profile: BasicProfile
    surface_nominal: float             # Normmass der Gewindeoberflaeche (aussen d, innen D1)
    surface_used: float                # Oberflaeche, an der die Flanke endet
    surface_source: str                # SURFACE_NOMINAL | SURFACE_ACTUAL (reale Bohrung)
    undercut: Din76Undercut
    notes: Tuple[str, ...] = ()

    @property
    def surface_deviation(self) -> float:
        """Reale Oberflaeche minus Normmass in mm (0 beim Normmass)."""
        return self.surface_used - self.surface_nominal

    @property
    def elements(self):
        """Konturelemente (z, r) mit r als Radius, Stirn -> Gewinde - unveraendert aus `din76_undercut`."""
        return self.undercut.elements

    @property
    def z_extent(self) -> Tuple[float, float]:
        """(Stirn, Flankenende) in Z - die tatsaechliche Ausdehnung der berechneten Kontur."""
        return (self.face_z, self.undercut.points["flank_end"][0])

    def primitives(self) -> List[Dict[str, object]]:
        """Konturelemente im Primitivformat der Kontur (X als Durchmesser, [x, z]), Stirn -> Gewinde. `ccw` gilt wie
        im Modell ("Z nach rechts, r nach oben"; ccw -> G3)."""
        result: List[Dict[str, object]] = []
        for element in self.undercut.in_diameter():
            item: Dict[str, object] = {
                "role": "feature", "feature_type": "din_relief", "source": "din76",
                "p1": [element.start[1], element.start[0]], "p2": [element.end[1], element.end[0]],
            }
            if isinstance(element, Arc):
                item.update({"type": "arc", "c": [element.center[1], element.center[0]], "ccw": bool(element.ccw)})
            else:
                item["type"] = "line"
            result.append(item)
        return result

    def nc(self) -> "din76_nc.NcContour":
        """NC-Uebersetzung (G1/G2/G3) ueber `din76_nc` - dieselbe Kontur, kein zweiter Weg."""
        return din76_nc.translate(self.undercut)


def supported_pitches() -> Tuple[float, ...]:
    """Steigungen der Tabellen 1 und 2 (aus `din76_undercut`), aufsteigend."""
    return tuple(sorted(_TABLE_1))


def select_form(internal: bool, short: bool) -> str:
    """DIN-76-1-Form: aussen A (normal) / B (kurz), innen C (normal) / D (kurz)."""
    _require_bool("internal", internal)
    _require_bool("short", short)
    return ("D" if short else "C") if internal else ("B" if short else "A")


def _require_bool(name: str, value: object) -> None:
    if not isinstance(value, bool):
        raise Din76FeatureError(f"{name} muss True oder False sein, nicht {value!r}")


def _number(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Din76FeatureError(f"{name} muss eine Zahl sein, nicht {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise Din76FeatureError(f"{name} muss endlich sein, nicht {number}")
    return number


def basic_profile(diameter: float, pitch: float) -> BasicProfile:
    """Grundprofilmasse nach ISO 724 fuer d und P: H = sqrt(3)/2 P, D1 = d - 5/4 H, d3 = d - 17/12 H.
    Nur Nennmasse; keine Pruefung gegen die DIN-76-Tabellen (siehe `din76_feature`)."""
    d = _number("Nenndurchmesser", diameter)
    p = _number("Steigung", pitch)
    if d <= 0.0:
        raise Din76FeatureError(f"Nenndurchmesser muss positiv sein, nicht {d}")
    if p <= 0.0:
        raise Din76FeatureError(f"Steigung muss positiv sein, nicht {p}")
    h = _SQRT3_HALF * p
    d1 = d - 5.0 / 4.0 * h
    d3 = d - 17.0 / 12.0 * h
    if d1 <= 0.0 or d3 <= 0.0:
        raise Din76FeatureError(
            f"Nenndurchmesser {d} ist fuer die Steigung {p} zu klein (D1 {d1:.4f}, d3 {d3:.4f})")
    return BasicProfile(d, p, h, d1, d3)


def din76_feature(diameter: float, pitch: float, *, internal: bool, short: bool = False, face_z: float,
                  direction: float, bore_diameter: Optional[float] = None, profile: str = PROFILE_METRIC,
                  verify_nc: bool = True) -> Din76Feature:
    """DIN-76-1-Freistich fuer ein metrisches ISO-Gewinde.

    diameter, pitch  Nenndurchmesser d bzw. D und Steigung P (nur Steigungen der Tabellen 1/2, keine Interpolation)
    internal, short  Innen-/Aussengewinde, normale (A/C) oder kurze (B/D) Form - beide strikt bool
    face_z           Z der Stirn (Schulter bzw. Bohrungsgrund)
    direction        +1: Gewinde liegt von der Stirn aus bei groesserem Z, -1: bei kleinerem
    bore_diameter    nur innen, optional: reale Bohrung (Fertigungsmass) als Gewindeoberflaeche statt D1
    profile          nur "metric" (DIN 76 gilt fuer metrische ISO-Gewinde)
    verify_nc        prueft die NC-Uebersetzung (`din76_nc.check`) und wirft `Din76NcError` bei Abweichung
    Flankenwinkel (30°) und g2 (Normhoechstwert) sind keine Eingaben. Wirft `Din76FeatureError` fuer fehlerhafte oder
    nicht unterstuetzte Eingaben, `Din76Error` (aus `din76_undercut`) fuer geometrisch nicht erfuellbare."""
    _require_bool("internal", internal)
    _require_bool("short", short)
    if not isinstance(profile, str) or profile.strip().lower() != PROFILE_METRIC:
        raise Din76FeatureError(
            f"DIN 76-1 gilt fuer metrische ISO-Gewinde (profile 'metric'), nicht fuer {profile!r}")
    face = _number("face_z", face_z)
    way = _number("direction", direction)
    if way not in (1.0, -1.0):
        raise Din76FeatureError(f"direction muss +1 oder -1 sein, nicht {direction!r}")
    form = select_form(internal, short)
    pitch_value = _number("Steigung", pitch)
    if not any(abs(pitch_value - supported) <= 1e-9 for supported in supported_pitches()):
        raise Din76FeatureError(
            f"Steigung P {pitch_value} steht nicht in {NORM}, Tabelle 1/2 (unterstuetzt: "
            f"{', '.join(f'{value:g}' for value in supported_pitches())}) - keine Interpolation")
    basic = basic_profile(diameter, pitch_value)
    if not internal and bore_diameter is not None:
        raise Din76FeatureError("bore_diameter gilt nur fuer Innengewinde; aussen ist die Oberflaeche der Nenn-Ø")
    notes: Tuple[str, ...] = (TABLE_2_NOTE,) if internal else ()
    if internal:
        nominal = basic.minor_internal
        if bore_diameter is None:
            used, source = nominal, SURFACE_NOMINAL
        else:
            used, source = _number("bore_diameter", bore_diameter), SURFACE_ACTUAL
            if used <= 0.0 or used >= basic.diameter:
                raise Din76FeatureError(
                    f"bore_diameter {used} muss zwischen 0 und dem Nenndurchmesser {basic.diameter} liegen")
        geometry = undercut(basic.diameter, basic.pitch, form, flank_angle_deg=PREFERRED_FLANK_DEG, g2="max",
                            face_z=face, direction=way, minor_diameter=used)
    else:
        nominal = used = basic.diameter
        source = SURFACE_NOMINAL
        geometry = undercut(basic.diameter, basic.pitch, form, flank_angle_deg=PREFERRED_FLANK_DEG, g2="max",
                            face_z=face, direction=way, core_diameter=basic.minor_external)
    feature = Din76Feature(NORM, form, internal, short, basic.diameter, basic.pitch, face, way, basic, nominal, used,
                           source, geometry, notes)
    if verify_nc:
        din76_nc.check(geometry)
    return feature
