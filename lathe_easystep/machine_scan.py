"""Maschinengrenzen am erzeugten NC-Text (20E/20F, MP-5). Qt-frei; Bewertung der Grenzen bleibt in `machine_limits`.

Gelesen wird der Text, den LES erzeugt hat - keine zweite Nachbildung der Generatoren und kein vollstaendiger Interpreter. Erfasst:
Geraden, Boegen (G2/G3 mit I/K, Extrempunkte nur im durchfahrenen Teil), die von LES erzeugten Zyklen (G70/G71/G72 ueber die
Konturunterprogramme, G76 ueber `g76_motion.g76_moves`, Bohrzyklen G73/G81-G84), `G53`, G7/G8, G20/G21, G43, Werkstuecknullpunkt, die
C-Achse (nur wenn C-Woerter vorkommen) und die G96-Drehzahl je Durchmesser.

Alles, was sich nicht zuverlaessig bestimmen laesst, wird als `unverifiable` gemeldet (nie geraten) und verhindert den Status
"vollstaendig". Bekannte, bindende Grenzen fuehren zu `violation`; eine Vermutung ("noch nicht angetastet") stuft nichts herab."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from .machine_limits import (
    Finding, Limit, MachineLimits, Offsets, SEV_CAPABILITY, SEV_INFO, SEV_UNVERIFIABLE, SEV_UNCERTAIN, SEV_VIOLATION, SEV_WARNING,
    TOL, _mk, _p,
)

_WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+)|#<[^>]*>|\[[^\]]*\]|#\d+)")
_STEP = re.compile(r"^\(Step\s+(\d+)\s*:")
_SUB = re.compile(r"^o\s*(\d+)\s+(sub|endsub)\b", re.I)
_CALL = re.compile(r"^o\s*(\d+)\s+call\b", re.I)
_G = re.compile(r"G\s*(\d+\.?\d*)")
_DRILL = {73.0, 81.0, 82.0, 83.0, 84.0, 85.0, 86.0, 87.0, 88.0, 89.0}


def _strip(line: str) -> str:
    text = re.sub(r"\([^)]*\)", " ", line)
    return text.split(";", 1)[0].strip()


@dataclass
class ScanResult:
    findings: List[Finding] = field(default_factory=list)
    coverage: Dict[str, int] = field(default_factory=dict)


def arc_extrema(start: Tuple[float, float], end: Tuple[float, float], center: Tuple[float, float], clockwise: bool) -> Tuple[float, float, float, float]:
    """Achsparallele Begrenzung (u_min, u_max, v_min, v_max) des durchfahrenen Kreisbogens in der Ebene (u, v).

    `clockwise` im Sinn der Ebene (u, v) (LES/G18: u = Z, v = X: G2 = im Uhrzeigersinn). Fallen Start- und Endpunkt zusammen, ist es ein Vollkreis.
    Nur Extrempunkte, die im durchfahrenen Winkelbereich liegen, zaehlen - der uebrige Teil des Kreises ergibt keine Grenzverletzung."""
    cu, cv = center
    r = math.hypot(start[0] - cu, start[1] - cv)
    a0 = math.atan2(start[1] - cv, start[0] - cu)
    a1 = math.atan2(end[1] - cv, end[0] - cu)
    full = math.hypot(start[0] - end[0], start[1] - end[1]) < 1e-9
    sweep = (a0 - a1) % (2 * math.pi) if clockwise else (a1 - a0) % (2 * math.pi)
    if full or sweep < 1e-12:
        sweep = 2 * math.pi
    us, vs = [start[0], end[0]], [start[1], end[1]]
    for k in range(4):
        ang = k * math.pi / 2
        delta = (a0 - ang) % (2 * math.pi) if clockwise else (ang - a0) % (2 * math.pi)
        if delta <= sweep + 1e-12:
            us.append(cu + r * math.cos(ang))
            vs.append(cv + r * math.sin(ang))
    return min(us), max(us), min(vs), max(vs)


class _Scanner:
    def __init__(self, limits: MachineLimits, offsets: Offsets, step_map: Optional[Mapping[int, int]]):
        self.limits, self.offsets, self.step_map = limits, offsets, step_map or {}
        self.x_lim, self.z_lim = limits.get("axes.x.travel"), limits.get("axes.z.travel")
        self.out: List[Finding] = []
        self.cov: Dict[str, int] = {}
        self.seen_viol: set = set()
        self.notes: Dict[str, int] = {}
        self.step = 0
        # modale Zustaende
        self.g7, self.rel, self.inch, self.comp, self.g43 = True, False, False, False, False
        self.origin_shift, self.wcs_other = False, False         # G10/G92 (bleibt) bzw. G55-G59 (bis G54)
        self.plane, self.tool, self.motion = 18, None, None
        self.cur: List[Optional[float]] = [None, None]          # (x radial, z) in Programmkoordinaten (mm)
        self.css: Optional[Tuple[float, float]] = None          # (Vc m/min, D 1/min)
        self.css_worst: Dict[int, Tuple[float, float, str]] = {}  # Schritt -> (Durchmesser, Drehzahl, Art)
        self.subs: Dict[int, List[float]] = {}                  # Unterprogramm -> [x_min, x_max, z_min, z_max] (Programmkoordinaten)
        self.in_sub: Optional[int] = None
        self.c_cur: Optional[float] = None

    # -- Hilfen ------------------------------------------------------------------------------------
    def count(self, key: str, n: int = 1) -> None:
        self.cov[key] = self.cov.get(key, 0) + n

    def note(self, reason: str) -> None:
        self.notes[reason] = self.notes.get(reason, 0) + 1

    def _machine(self, axis: str, prog: float, g53: bool) -> Optional[float]:
        if g53:
            return prog
        if self.origin_shift or self.wcs_other:
            self.note("work_shift")
            return None
        work = self.offsets.work_x if axis == "x" else self.offsets.work_z
        if work is None:
            self.note("work_offset_unknown")
            return None
        tool_off = 0.0
        if self.g43 and self.tool is not None:
            pair = self.offsets.tools.get(self.tool)
            comp = None if pair is None else (pair[0] if axis == "x" else pair[1])
            if comp is None:
                self.note("tool_offset_unknown")
                return None
            tool_off = comp
        elif self.tool is not None and not self.g43:
            self.note("tool_offset_not_active")
        return prog + work + tool_off

    def check(self, axis: str, prog: float, g53: bool, shown: Optional[float] = None) -> None:
        """Eine Position (Programmkoordinate, radial bei X) gegen den Verfahrbereich; mehrere Extrema pro Schritt werden zusammengefasst."""
        if self.in_sub is not None:
            return                      # Unterprogramme laufen mit dem Werkzeug-/Nullpunktzustand der AUFRUFSTELLE: dort wird ihr Bereich geprueft
        lim = self.x_lim if axis == "x" else self.z_lim
        if not lim.known:
            self.note("travel_unknown")
            return
        pos = self._machine(axis, prog, g53)
        if pos is None:
            return
        self.count("positions")
        lo, hi = lim.value
        if self.comp and not g53:
            # Schneidenradiuskorrektur: die Steuerpunktbahn weicht um bis zu den Schneidenradius von der programmierten Kontur ab.
            # Innerhalb des Bandes +-Radius an der Grenze ist das Ergebnis nicht bestimmbar (kein Befund geraten), sonst eindeutig.
            radius = self.offsets.radii.get(self.tool) if self.tool is not None else None
            if radius is None:
                self.note("radius_compensation")
            elif lo - radius < pos < lo + radius or hi - radius < pos < hi + radius:
                self.note("radius_compensation_edge")
                return
        if lo - TOL <= pos <= hi + TOL:
            return
        key = (axis, self.step, "lo" if pos < lo else "hi", g53)
        if key in self.seen_viol:
            return
        self.seen_viol.add(key)
        sev = SEV_VIOLATION if lim.binding else SEV_UNCERTAIN
        program = shown if shown is not None else (prog * (2.0 if (axis == "x" and self.g7) else 1.0))
        self.out.append(_mk("travel_exceeded", sev, lim, step=self.step, value=pos, param=lim.key,
                            params=_p(axis=axis.upper(), program=program, g53="G53" if g53 else "G54", lo=lo, hi=hi)))

    def check_box(self, xs: Sequence[float], zs: Sequence[float], g53: bool) -> None:
        if xs:
            self.check("x", min(xs), g53)
            self.check("x", max(xs), g53)
        if zs:
            self.check("z", min(zs), g53)
            self.check("z", max(zs), g53)

    def _record_sub_box(self, xs: Sequence[float], zs: Sequence[float]) -> None:
        if self.in_sub is None or not xs or not zs:
            return
        box = self.subs.setdefault(self.in_sub, [min(xs), max(xs), min(zs), max(zs)])
        box[0], box[1] = min(box[0], min(xs)), max(box[1], max(xs))
        box[2], box[3] = min(box[2], min(zs)), max(box[3], max(zs))

    # -- Zeilen -----------------------------------------------------------------------------------
    def run(self, lines: Sequence[str]) -> None:
        for raw in lines:
            m = _STEP.match(raw.strip())
            if m:
                self.step = self.step_map.get(int(m.group(1)), int(m.group(1)))
            text = _strip(raw)
            if text:
                self.line(text)

    def line(self, text: str) -> None:
        low = text.lower()
        sub = _SUB.match(low)
        if sub:
            self.in_sub = int(sub.group(1)) if sub.group(2) == "sub" else None
            self.cur = [None, None]
            return
        call = _CALL.match(low)
        if call:
            box = self.subs.get(int(call.group(1)))
            if box is None:
                self.note("cycle_unresolved")
            else:
                self.count("cycles")
                self.check_box(box[0:2], box[2:4], False)
            self.cur = [None, None]
            return
        if low.startswith("o"):
            self.cur = [None, None]           # Programmfluss (if/else/endif/call): Lage danach nicht bestimmbar
            return
        up = text.upper()
        gs = [float(g) for g in _G.findall(up)]
        words: Dict[str, str] = {}
        for letter, value in _WORD.findall(up):
            if letter != "G":
                words.setdefault(letter, value)
        if 20 in gs:
            self.inch = True
        if 21 in gs:
            self.inch = False
        if 7 in gs:
            self.g7 = True
        if 8 in gs:
            self.g7 = False
        if 90 in gs:
            self.rel = False
        if 91 in gs:
            self.rel = True
        for p in (17, 18, 19):
            if p in gs:
                self.plane = p
        if any(g in (10, 92, 92.1, 92.2, 92.3) for g in gs):
            self.origin_shift = True
        if any(g in (55, 56, 57, 58, 59, 59.1, 59.2, 59.3) for g in gs):
            self.wcs_other = True
        if 54 in gs:
            self.wcs_other = False
        if any(g in (41, 41.1, 42, 42.1) for g in gs):
            self.comp = True
        if 40 in gs:
            self.comp = False
        if "T" in words:
            self.tool = _int(words["T"], self.tool)
        if "H" in words and 43 in gs:
            self.tool = _int(words["H"], self.tool)
        if 43 in gs:
            self.g43 = True
        if 49 in gs:
            self.g43 = False
        if 96 in gs:
            vc, d = _num(words.get("S")), _num(words.get("D"))
            self.css = (vc, d) if vc and vc > 0 else None
        if 97 in gs:
            self.css = None
        g53 = 53 in gs
        motion = next((g for g in gs if g in (0, 1, 2, 3, 33, 70, 71, 72, 76) or g in _DRILL), None)
        if 80 in gs:
            self.motion = None
        if motion is not None and motion not in (70, 71, 72, 76):      # G70-G72/G76 sind nicht modal
            self.motion = motion
        effective = motion if motion is not None else self.motion
        has_axis = any(k in words for k in "XZC")
        if "C" in words:
            self.c_axis(words)
        if not has_axis or effective is None:
            return
        if effective in (0, 1, 33):
            self.linear(words, g53, effective)
        elif effective in (2, 3):
            self.arc(words, g53, effective)
        elif effective == 76:
            self.g76(words, g53)
        elif effective in (70, 71, 72):
            self.contour_cycle(words, effective)
        elif effective in _DRILL:
            self.drill(words, g53)

    # -- Zielposition -----------------------------------------------------------------------------
    def target(self, words: Mapping[str, str], g53: bool) -> Tuple[List[Optional[float]], Dict[str, float]]:
        """(neue Lage (x radial, z) oder None je Achse, angegebene Programmwerte). Relative Bewegung nur bei bekannter Lage."""
        scale = 25.4 if self.inch else 1.0
        new = list(self.cur)
        shown: Dict[str, float] = {}
        for idx, axis in enumerate("XZ"):
            if axis not in words:
                continue
            raw = words[axis]
            if raw.startswith(("#", "[")):
                self.note("parametric")
                new[idx] = None
                continue
            value = float(raw) * scale
            shown[axis] = float(raw)
            radial = value * (0.5 if (axis == "X" and self.g7) else 1.0)
            if self.rel and not g53:
                new[idx] = None if self.cur[idx] is None else self.cur[idx] + radial
                if self.cur[idx] is None:
                    self.note("relative")
            else:
                new[idx] = radial
        return new, shown

    def linear(self, words: Mapping[str, str], g53: bool, motion: float) -> None:
        new, shown = self.target(words, g53)
        for idx, axis in enumerate("xz"):
            if "XZ"[idx] in words and new[idx] is not None:
                self.check(axis, new[idx], g53, shown.get("XZ"[idx]))
        self.cur = [None, None] if g53 else new
        if not g53:
            self._record_sub_box([v for v in (new[0],) if v is not None], [v for v in (new[1],) if v is not None])
            if motion == 1:
                self.css_move(new[0])

    def arc(self, words: Mapping[str, str], g53: bool, motion: float) -> None:
        new, shown = self.target(words, g53)
        scale = 25.4 if self.inch else 1.0
        if self.plane != 18:
            self.note("arc_plane")
            self.cur = [None, None]
            return
        i_raw, k_raw = words.get("I"), words.get("K")
        if "R" in words or (i_raw is None and k_raw is None) or any(v is not None and v.startswith(("#", "[")) for v in (i_raw, k_raw)):
            self.note("arc_unresolved")
            self.cur = new if not g53 else [None, None]
            return
        sx, sz = self.cur
        ex, ez = new
        if None in (sx, sz, ex, ez):
            self.note("arc_unresolved")
            self.cur = [None, None] if g53 else new
            return
        i, k = float(i_raw or 0.0) * scale, float(k_raw or 0.0) * scale        # unter G7 ist I radial (rs274 geprueft), K axial
        centre = (sz + k, sx + i)                                             # (u = Z, v = X radial)
        z0, z1, x0, x1 = arc_extrema((sz, sx), (ez, ex), centre, clockwise=(motion == 2))
        self.count("arcs")
        self.check_box([x0, x1], [z0, z1], g53)
        self.cur = [None, None] if g53 else new
        if not g53:
            self._record_sub_box([x0, x1], [z0, z1])
            self.css_move(ex)
            self.css_move(x0)

    def g76(self, words: Mapping[str, str], g53: bool) -> None:
        sx, sz = self.cur
        if None in (sx, sz) or "Z" not in words or "P" not in words or "K" not in words:
            self.note("cycle_unresolved")
            self.cur = [None, None]
            return
        from .g76_motion import g76_moves
        scale = 25.4 if self.inch else 1.0
        diameter_mode = 1.0 if self.g7 else 2.0
        try:
            g76 = {k: float(v) * (scale * diameter_mode if k in "IJK" else scale if k in "ZP" else 1.0) for k, v in words.items() if k in "PZIJKRQHEL"}
            moves = g76_moves(g76, sx, sz)
        except (ValueError, KeyError, ZeroDivisionError):
            self.note("cycle_unresolved")
            self.cur = [None, None]
            return
        xs = [p for m in moves for p in (m["p0"][0], m["p1"][0])]
        zs = [p for m in moves for p in (m["p0"][1], m["p1"][1])]
        self.count("cycles")
        self.check_box(xs, zs, g53)
        self.cur = [sx, g76["Z"]]
        self.css_move(sx)

    def drill(self, words: Mapping[str, str], g53: bool) -> None:
        """G73/G81-G89 (G98): Wege auf der Bohrachse zwischen Startebene, R-Ebene und Tiefe, X fest."""
        new, _shown = self.target(words, g53)
        z0 = self.cur[1]
        scale = 25.4 if self.inch else 1.0
        r_raw = words.get("R")
        r_ok = r_raw is not None and not r_raw.startswith(("#", "[")) and "Z" in words and new[1] is not None
        if new[0] is None or z0 is None or not r_ok:
            self.note("cycle_unresolved")
        else:
            self.count("cycles")
            self.check_box([new[0]], [new[1], float(r_raw) * scale, z0], g53)
        self.cur = [None, None] if g53 else [new[0], z0]

    def contour_cycle(self, words: Mapping[str, str], motion: float) -> None:
        """G70/G71/G72: Bahnen liegen im Bereich aus Startpunkt und Kontur (Unterprogramm Q), Rueckzuege um R/D darueber hinaus.
        Der Bereich wird mit R + D (+ I) aufgeweitet geprueft; liegt er in den Grenzen, sind alle Zyklusbewegungen erfasst. Liegt er
        darueber, ist offen, ob die tatsaechlichen Bewegungen die Grenze beruehren: `unverifiable` (Kontur und Startpunkt selbst sind
        bereits einzeln als Positionen geprueft und koennen eine echte Verletzung melden)."""
        new, _shown = self.target(words, False)
        sx, sz = new
        q = _int(words.get("Q"), None)
        box = self.subs.get(q) if q is not None else None
        if None in (sx, sz) or box is None:
            self.note("cycle_unresolved")
            self.cur = new
            return
        self.check_box(box[0:2], box[2:4], False)              # die Kontur selbst: sichere Positionen am Aufrufort (Werkzeug/Nullpunkt dort)
        self.check("x", sx, False)
        self.check("z", sz, False)
        margin = sum(abs(float(words[k]) * (25.4 if self.inch else 1.0)) for k in "RDI" if k in words and not words[k].startswith(("#", "[")))
        margin = abs(margin) if motion != 70 else 0.0
        def widen(lo: float, hi: float, start: float) -> List[float]:
            # Rueckzuege fuehren vom Material weg zum Startpunkt hin: nur auf dessen Seite der Kontur wird aufgeweitet
            if start >= hi:
                return [lo, start + margin]
            if start <= lo:
                return [start - margin, hi]
            return [lo - margin, hi + margin]
        xs = widen(box[0], box[1], sx)
        zs = widen(box[2], box[3], sz)
        outside = _Probe(self).outside(xs, zs)
        if outside is None:
            self.note("cycle_unresolved")
        elif outside:
            self.note("cycle_envelope")
        else:
            self.count("cycles")
        self.cur = new
        self.css_move(sx)

    # -- C-Achse ---------------------------------------------------------------------------------------
    def c_axis(self, words: Mapping[str, str]) -> None:
        present = self.limits.get("axes.c.present")
        step = self.step
        self.count("c_moves")
        if present.known and present.value is False and present.basis in ("machine", "user") and not present.stale:
            self._once("c_axis_absent", SEV_CAPABILITY, present, step)
            return
        if not (present.known and present.value is True):
            self._once("c_axis_unknown", SEV_UNVERIFIABLE, present, step)
            return
        raw = words["C"]
        if raw.startswith(("#", "[")) or self.rel:
            self.note("c_unresolved")
            return
        value = float(raw)
        travel = self.limits.get("axes.c.travel")
        continuous = self.limits.get("axes.c.continuous")
        if continuous.known and continuous.value is True and not continuous.stale:
            pass                                  # nachweislich unbegrenzt drehbar (INI ROTARY_MODULO oder Benutzerangabe)
        elif travel.known and (value < travel.value[0] - TOL or value > travel.value[1] + TOL):
            sev = SEV_VIOLATION if travel.binding else SEV_UNCERTAIN
            key = ("c", step, value)
            if key not in self.seen_viol:
                self.seen_viol.add(key)
                self.out.append(_mk("c_travel_exceeded", sev, travel, step=step, value=value, param="axes.c.travel",
                                    params=_p(lo=travel.value[0], hi=travel.value[1])))
        elif not travel.known:
            self._once("c_travel_unknown", SEV_UNVERIFIABLE, travel, step)
        f = _num(words.get("F"))
        vmax = self.limits.get("axes.c.max_velocity")
        if f and not any(a in words for a in "XZ") and vmax.known and f / 60.0 > vmax.value + TOL:
            self._once("c_feed_limited", SEV_WARNING, vmax, step, value=f / 60.0)

    def _once(self, code: str, severity: str, lim: Limit, step: int, value=None) -> None:
        key = (code, step)
        if key in self.seen_viol:
            return
        self.seen_viol.add(key)
        self.out.append(_mk(code, severity, lim, step=step, value=value, param=lim.key))

    # -- G96 ---------------------------------------------------------------------------------------------
    def css_move(self, x_radial: Optional[float]) -> None:
        if self.css is None or x_radial is None:
            return
        vc, cap = self.css
        mn = self.limits.spindle_range("forward")[1]
        mx = self.limits.spindle_range("forward")[0]
        dia = abs(x_radial) * 2.0
        rpm = float("inf") if dia < 1e-9 else 1000.0 * vc / (math.pi * dia)
        eff = min(rpm, cap) if cap else rpm
        if mn.known and mn.value > 0 and rpm < mn.value - TOL and cap is not None:
            worst = self.css_worst.get(self.step)
            if worst is None or dia > worst[0]:
                self.css_worst[self.step] = (dia, rpm, "min")
        elif mx.known and eff > mx.value + TOL and math.isfinite(eff):
            worst = self.css_worst.get(-self.step - 1)
            if worst is None or dia < worst[0]:
                self.css_worst[-self.step - 1] = (dia, eff, "max")

    def finish(self) -> ScanResult:
        mn = self.limits.spindle_range("forward")[1]
        mx = self.limits.spindle_range("forward")[0]
        for key, (dia, rpm, kind) in sorted(self.css_worst.items()):
            step = key if key >= 0 else -key - 1
            if kind == "min":
                self.out.append(_mk("css_below_min", SEV_WARNING, mn, step=step, value=rpm, params=_p(diameter=dia)))
            else:
                self.out.append(_mk("css_clamped_by_max", SEV_WARNING, mx, step=step, value=rpm, params=_p(diameter=dia)))
        for reason in sorted(self.notes):
            sev = SEV_INFO if reason in ("radius_compensation", "tool_offset_not_active") else SEV_UNVERIFIABLE
            param = "work_offset" if reason == "work_offset_unknown" else "axes.x.travel"
            self.out.append(Finding("travel_check_" + reason, sev, 0, "", param, params=_p(count=self.notes[reason])))
        return ScanResult(self.out, self.cov)


class _Probe:
    """Prueft einen Bereich (Programmkoordinaten) ohne Befunde zu erzeugen: True = ausserhalb der Grenzen, False = innerhalb, None = nicht bestimmbar."""

    def __init__(self, scanner: _Scanner):
        self.s = scanner

    def outside(self, xs: Sequence[float], zs: Sequence[float]) -> Optional[bool]:
        s = self.s
        result = False
        for axis, values, lim in (("x", xs, s.x_lim), ("z", zs, s.z_lim)):
            if not lim.known:
                return None
            for v in values:
                saved = dict(s.notes)
                pos = s._machine(axis, v, False)
                s.notes = saved                 # Sondierung zaehlt nicht als eigene Beobachtung
                if pos is None:
                    return None
                if pos < lim.value[0] - TOL or pos > lim.value[1] + TOL:
                    result = True
        return result


def _num(value) -> Optional[float]:
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None


def _int(value, default):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def scan(lines: Sequence[str], limits: MachineLimits, offsets: Optional[Offsets] = None,
         step_map: Optional[Mapping[int, int]] = None) -> ScanResult:
    """Positionspruefung des NC-Textes; ohne Profil leer."""
    if not limits.has_profile:
        return ScanResult()
    scanner = _Scanner(limits, offsets or Offsets(), step_map)
    scanner.run(lines)
    return scanner.finish()


__all__ = ["ScanResult", "arc_extrema", "scan"]
