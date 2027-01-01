"""Materialzustand und Herstellbarkeit bei nicht rotationssymmetrischem Rohteil.

Eine gemeinsame Grundlage fuer Aussenkontur, Innenkontur, Bohren, Einstich, Abstich, Gewinde und Planen. Es gibt keine zweite
Materialberechnung: die aktuelle Aussenflaeche und die aktuelle Bohrung je Z kommen aus dem bestehenden Materialstand
(`gcode_roughing.material_profile_pieces`, Huelle aus Rohmass und allen bisher erfassten Vorschubstrecken); der Ausgangsquerschnitt kommt
aus `stock_geometry` (`d_rot`, `d_full`).

Begriffe (Durchmesser):

* `d_rot`, `d_full` - Eigenschaften des AUSGANGSquerschnitts. `d_full` ist nur die ursprüngliche obere Schranke des Vollmaterials.
* `S(z)`  - aktuelle aeussere Materialgrenze (nach den bisherigen Schnitten; unbearbeitet: `d_rot`).
* `B(z)`  - aktuelle innere Materialgrenze (Bohrung; ohne Innenbearbeitung `xi`).
* `L(z) = min(d_full, S(z))` - aktuell ueber den ganzen Umfang vorhandener Durchmesser: bis dorthin ist der Querschnitt vollstaendig
  rund. Ein Umfangsschnitt auf `D <= d_full` macht den Abschnitt rund (`S = D`); ein Schnitt auf `D > d_full` laesst ihn teilweise
  (zwischen `d_full` und `S` nur ein Teil des Umfangs).
* Radiale Wand einer Bohrung `B`: `(L - B) / 2` - `<= 0`: kein geschlossener Wandring, seitlicher Durchbruch.

Bewertung (keine Mindestwandstaerke, keine Festigkeitsaussage):

* `block`: vorgesehene Fertiggeometrie nachweislich nicht herstellbar (Schlichtkontur/Gewinde ueber `L`, Gewinde ohne Substanz).
* `warn`: technisch moeglich, aber unvollstaendig/durchbrechend (Durchbruch, Einstichgrund im Teilbereich, Gewinde in nicht
  rundgedrehtem Bereich) - sichtbar im NC-Kommentar und im Hinweisdialog.
* `hint`: reiner unterbrochener Schnitt - nur NC-Kommentar des betroffenen Schritts.
* `info`: verbleibende Wandstaerke eines Innenmerkmals (NC-Kommentar).

Rundmaterial: keine Bewertung (leere Liste)."""
from __future__ import annotations

from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .stock_geometry import StockGeometry

TOL = 1e-3                      # mm; Durchmessergrenzen sind auf 1 µm gerundet
FINDINGS_KEY = "_stock_findings"

Point = Tuple[float, float]
Finding = Dict[str, object]


def finding(kind: str, severity: str, key: str, **params: object) -> Finding:
    return {"kind": kind, "severity": severity, "key": key, "params": params}


def report(settings: Dict[str, object], item: Finding) -> None:
    """Befund eines Generators fuer den laufenden Step ablegen (der Programmlauf holt ihn nach dem Step ab)."""
    settings.setdefault(FINDINGS_KEY, []).append(item)


def _num(value: object) -> Optional[float]:
    try:
        return float(value)                                      # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


# ---- Zustandsabfragen (auf dem bestehenden Materialstand) -----------------------------------------------------------------

def _pieces(settings: Mapping[str, object], external: bool, stock_x: float, z_a: float, z_b: float):
    from .gcode_roughing import material_profile_pieces
    lo, hi = min(z_a, z_b), max(z_a, z_b)
    if hi - lo < 1e-5:                       # Punktabfrage: das Materialmodell liefert nur Stuecke mit Z-Ausdehnung
        lo, hi = lo - 5e-6, hi + 5e-6
    return material_profile_pieces(dict(settings), external, stock_x, lo, hi)


def outer_range(settings: Mapping[str, object], z_a: float, z_b: float) -> Optional[Tuple[float, float]]:
    """(kleinste, groesste) aktuelle Aussenflaeche S ueber [z_a, z_b]; None ausserhalb des Rohteils."""
    stock = _num(settings.get("xa"))
    if stock is None:
        return None
    from .gcode_roughing import _stock_front_z
    front = _stock_front_z(settings, 0.0, stock)
    upper = max(z_a, z_b)
    if front is not None:
        upper = min(upper, front - 1e-3)       # vor der (geplanten) Stirn steht kein Material; die Planflaeche selbst ist keine Aussenflaeche
    lower = min(z_a, z_b)
    if upper < lower - 1e-12:
        return None
    values = [x for z0, x0, z1, x1 in _pieces(settings, True, stock, lower, upper) for x in (x0, x1)]
    return (min(values), max(values)) if values else None


def inner_range(settings: Mapping[str, object], z_a: float, z_b: float) -> Optional[Tuple[float, float]]:
    """(kleinste, groesste) aktuelle innere Materialgrenze B ueber [z_a, z_b] (Bohrung); None ausserhalb des Rohteils."""
    xi = max(_num(settings.get("xi")) or 0.0, 0.0)
    values = [x for z0, x0, z1, x1 in _pieces(settings, False, xi, z_a, z_b) for x in (x0, x1)]
    return (min(values), max(values)) if values else None


def full_round_limit(stock: StockGeometry, settings: Mapping[str, object], z_a: float, z_b: float) -> Optional[float]:
    """Kleinster aktuell ueber den ganzen Umfang vorhandene Durchmesser L = min(d_full, S) ueber [z_a, z_b]."""
    surface = outer_range(settings, z_a, z_b)
    if surface is None:
        return None
    return min(stock.d_full, surface[0])


def wall_samples(stock: StockGeometry, settings: Mapping[str, object], profile: Sequence[Point]) -> List[Tuple[float, float, float]]:
    """(z, L, B_ist_Merkmal) je Stuetzstelle des geplanten Innenmerkmals (Punkte (Durchmesser, Z)); L aus dem aktuellen Zustand."""
    out: List[Tuple[float, float, float]] = []
    for d, z in profile:
        limit = full_round_limit(stock, settings, z, z)
        if limit is not None:
            out.append((float(z), limit, float(d)))
    return out


# ---- Befunde je Operationsart --------------------------------------------------------------------------------------------

def _label(stock: StockGeometry) -> str:
    return stock.label


def interrupted_cut(stock: StockGeometry, step: int, d_from: float, d_to: float) -> Finding:
    return finding("interrupted_cut", "hint", "message.stock.interrupted_cut_step", step=step, shape=_label(stock),
                   d_from=f"{d_from:.3f}", d_to=f"{d_to:.3f}", d_full=f"{stock.d_full:.3f}")


def _interpolate(points: Sequence[Point], z: float) -> Optional[Tuple[float, float]]:
    """(kleinster, groesster) Konturdurchmesser bei z (Segmente mit Z-Aenderung und Schultern an z)."""
    values: List[float] = []
    for (d0, z0), (d1, z1) in zip(points, points[1:]):
        if abs(z1 - z0) < 1e-9:
            if abs(z - z0) < 1e-9:
                values.extend((d0, d1))
            continue
        if min(z0, z1) - 1e-9 <= z <= max(z0, z1) + 1e-9:
            values.append(d0 + (d1 - d0) * (z - z0) / (z1 - z0))
    return (min(values), max(values)) if values else None


def _sample_zs(settings: Mapping[str, object], points: Sequence[Point], z_a: float, z_b: float) -> List[float]:
    zs = {float(z) for _d, z in points}
    zs.add(float(z_a)); zs.add(float(z_b))
    stock = _num(settings.get("xa"))
    if stock is not None:
        for z0, _x0, z1, _x1 in _pieces(settings, True, stock, z_a, z_b):
            zs.add(z0); zs.add(z1)
    lo, hi = min(z_a, z_b), max(z_a, z_b)
    inset = 1e-4 if hi - lo > 4e-4 else 0.0          # die Raender der Kontur liegen auf Streckenenden: knapp innerhalb abfragen
    return sorted({min(max(z, lo + inset), hi - inset) for z in zs if lo - 1e-9 <= z <= hi + 1e-9})


def external_contour(stock: StockGeometry, settings: Mapping[str, object], step: int, points: Sequence[Point]) -> List[Finding]:
    """Aussenkontur (Schruppen/Schlichten): Ein Schnitt zwischen Konturdurchmesser und aktueller Aussenflaeche ist unterbrochen, wo
    dieser Bereich ueber `d_full` hinausreicht. Die Herstellbarkeit der Fertigflaeche (Schlichten) prueft `partial_round_contour_hit`."""
    if stock.is_round or len(points) < 2:
        return []
    zs = [z for _d, z in points]
    worst = None
    for z in _sample_zs(settings, points, min(zs), max(zs)):
        surface = outer_range(settings, z, z)
        profile = _interpolate(points, z)
        if surface is None or profile is None:
            continue
        floor = max(profile[0], stock.d_full)
        if surface[1] > floor + TOL and (worst is None or surface[1] > worst[1]):
            worst = (floor, surface[1])
    found = [interrupted_cut(stock, step, *worst)] if worst else []
    samples = []
    for z in _sample_zs(settings, points, min(zs), max(zs)):
        profile = _interpolate(points, z)
        if profile is not None:
            samples.append((z, profile[0]))
    return found + wall_after_outer(stock, settings, step, samples)


def wall_after_outer(stock: StockGeometry, settings: Mapping[str, object], step: int, samples: Sequence[Tuple[float, float]]) -> List[Finding]:
    """Aussenbearbeitung NACH einer Bohrung/Innenbearbeitung: Stellen (z, Zieldurchmesser) gegen die aktuelle Bohrung `B` pruefen. Die
    Wand danach ist (min(d_full, D) - B) / 2; <= 0: die Aussenbearbeitung bricht in die Bohrung durch."""
    worst = None
    for z, diameter in samples:
        bore = inner_range(settings, z, z)
        if bore is None or bore[1] <= TOL:
            continue
        limit = min(stock.d_full, diameter)
        wall = (limit - bore[1]) / 2.0
        if worst is None or wall < worst[0]:
            worst = (wall, z, bore[1], limit)
    if worst is None:
        return []
    wall, z, bore, limit = worst
    params = dict(step=step, shape=_label(stock), z=f"{z:.3f}", bore=f"{bore:.3f}", limit=f"{limit:.3f}", wall=f"{wall:.3f}",
                  d_full=f"{stock.d_full:.3f}")
    if wall <= TOL / 2.0:
        return [finding("inner_breakthrough", "warn", "message.stock.inner_breakthrough", **params)]
    return [finding("inner_wall", "info", "message.stock.inner_wall", **params)]


def inner_feature(stock: StockGeometry, settings: Mapping[str, object], step: int, profile: Sequence[Point], what: str) -> List[Finding]:
    """Bohrung, Innenkontur, Inneneinstich: verbleibt ueber die ganze Z-Ausdehnung ein geschlossener Wandring?"""
    if stock.is_round or not profile:
        return []
    samples = wall_samples(stock, settings, _densify(settings, profile))
    if not samples:
        return []
    z_at, limit, bore = min(samples, key=lambda s: (s[1] - s[2]))
    wall = (limit - bore) / 2.0
    params = dict(step=step, shape=_label(stock), z=f"{z_at:.3f}", bore=f"{bore:.3f}", limit=f"{limit:.3f}", wall=f"{wall:.3f}",
                  d_full=f"{stock.d_full:.3f}", what=what)
    if wall <= TOL / 2.0:
        return [finding("inner_breakthrough", "warn", "message.stock.inner_breakthrough", **params)]
    return [finding("inner_wall", "info", "message.stock.inner_wall", **params)]


def _densify(settings: Mapping[str, object], profile: Sequence[Point]) -> List[Point]:
    """Stuetzstellen des Innenmerkmals ergaenzt um die Z-Knicke der aktuellen Aussenflaeche in seinem Z-Bereich."""
    zs = [z for _d, z in profile]
    out = list(profile)
    stock = _num(settings.get("xa"))
    if stock is None or len(profile) < 2:
        return out
    for z0, _x0, z1, _x1 in _pieces(settings, True, stock, min(zs), max(zs)):
        for z in (z0, z1):
            sample = _interpolate(profile, z)
            if sample is not None:
                out.append((sample[1], z))
    return out


def drilled_bore(stock: StockGeometry, settings: Mapping[str, object], step: int, diameter: float, z_front: float, z_full_depth: float) -> List[Finding]:
    return inner_feature(stock, settings, step, [(diameter, z_front), (diameter, z_full_depth)], "drill")


def external_groove(stock: StockGeometry, settings: Mapping[str, object], step: int, a_start: float, a_end: float,
                    z_lo: float, z_hi: float, parting: bool) -> List[Finding]:
    """Aussenstich/Abstich: Stichgrund `a_end`; zerspant wird zwischen aktueller Aussenflaeche und `a_end` ueber die Nutbreite."""
    if stock.is_round:
        return []
    surface = outer_range(settings, z_lo, z_hi)
    if surface is None:
        return []
    out: List[Finding] = []
    floor = max(a_end, stock.d_full)
    if surface[1] > floor + TOL:
        out.append(interrupted_cut(stock, step, floor, surface[1]))
    if a_end > TOL:
        out.extend(wall_after_outer(stock, settings, step, [(z_lo, a_end), (z_hi, a_end)]))
    base_limit = min(stock.d_full, surface[0])
    if not parting and a_end > base_limit + TOL and a_end < surface[1] - TOL:
        out.append(finding("groove_partial", "warn", "message.stock.groove_partial", step=step, shape=_label(stock),
                           base=f"{a_end:.3f}", d_full=f"{stock.d_full:.3f}", limit=f"{base_limit:.3f}"))
    return out


def inner_groove(stock: StockGeometry, settings: Mapping[str, object], step: int, a_end: float, z_lo: float, z_hi: float) -> List[Finding]:
    return inner_feature(stock, settings, step, [(a_end, z_lo), (a_end, z_hi)], "groove")


def external_thread(stock: StockGeometry, settings: Mapping[str, object], step: int, major: float, z_a: float, z_b: float) -> List[Finding]:
    """Aussengewinde (Nenn-Ø = Spitzendurchmesser): Substanz bis `major` ueber den ganzen Umfang und ueber die ganze Gewindelaenge."""
    if stock.is_round:
        return []
    surface = outer_range(settings, z_a, z_b)
    if surface is None:
        return []
    if major > stock.d_full + TOL:
        return [finding("thread_partial", "block", "message.stock.partial_round_thread", step=step, diameter=f"{major:.3f}",
                        shape=_label(stock), d_full=f"{stock.d_full:.3f}")]
    if major > surface[0] + TOL:
        return [finding("thread_no_substance", "block", "message.stock.thread_no_substance", step=step, diameter=f"{major:.3f}",
                        shape=_label(stock), surface=f"{surface[0]:.3f}")]
    if surface[1] > stock.d_full + TOL:
        return [finding("thread_unturned", "warn", "message.stock.thread_unturned", step=step, shape=_label(stock),
                        d_full=f"{stock.d_full:.3f}", surface=f"{surface[1]:.3f}", diameter=f"{major:.3f}")]
    return []


def internal_thread(stock: StockGeometry, settings: Mapping[str, object], step: int, major: float, z_a: float, z_b: float) -> List[Finding]:
    """Innengewinde: der Gewindegrund (Nenn-Ø) braucht einen geschlossenen Wandring ueber die ganze Gewindelaenge."""
    if stock.is_round:
        return []
    limit = full_round_limit(stock, settings, z_a, z_b)
    if limit is None:
        return []
    if major >= limit - TOL / 2.0:
        return [finding("thread_no_wall", "block", "message.stock.thread_internal_no_wall", step=step, diameter=f"{major:.3f}",
                        shape=_label(stock), limit=f"{limit:.3f}", d_full=f"{stock.d_full:.3f}")]
    return [finding("inner_wall", "info", "message.stock.inner_wall", step=step, shape=_label(stock), z=f"{z_a:.3f}",
                    bore=f"{major:.3f}", limit=f"{limit:.3f}", wall=f"{(limit - major) / 2.0:.3f}", d_full=f"{stock.d_full:.3f}",
                    what="thread")]


def facing(stock: StockGeometry, settings: Mapping[str, object], step: int, x_a: float, x_b: float, z_a: float, z_b: float) -> List[Finding]:
    """Planen: eingriff zwischen x_a..x_b (Durchmesser) an der aktuellen Stirnflaeche; unterbrochen, wo das ueber `d_full` hinausreicht."""
    if stock.is_round:
        return []
    surface = outer_range(settings, z_a, z_b)
    top = max(x_a, x_b)
    if surface is not None:
        top = min(top, surface[1])
    floor = max(min(x_a, x_b), stock.d_full)
    return [interrupted_cut(stock, step, floor, top)] if top > floor + TOL else []


def classify(findings: Iterable[Finding]) -> Dict[str, List[Finding]]:
    out: Dict[str, List[Finding]] = {"block": [], "warn": [], "hint": [], "info": []}
    for item in findings:
        out[str(item["severity"])].append(item)
    return out
