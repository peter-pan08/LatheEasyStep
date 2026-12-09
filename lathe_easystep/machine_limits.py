"""Zentrale Maschinenlimit-Pruefung (20E, MP-4/MP-5). Qt-frei, ohne INI-/HAL-/LinuxCNC-Zugriff.

Einzige Quelle fuer die Bewertung von Bearbeitungsparametern und NC-Positionen gegen die wirksamen Maschinengrenzen:
`MachineLimits` (aus `MachineProfileManager.machine_context()`), `check_operations()` (Spindel, G96, Vorschub,
Gewindesynchronisation) und `scan_positions()` (Verfahrgrenzen anhand des erzeugten NC-Textes). Die Generatoren und
Dialoge rufen keine eigenen Grenzpruefungen auf.

Grundsaetze:
- Eine aus der INI gelesene Grenze ist eine *konfigurierte Steuerungsgrenze*, kein mechanischer Nachweis.
- Bekannte, anwendbare Grenzen (Maschine `live`/`ini`, restriktivere Benutzergrenze, manuelle Arbeitsgrenze) werden nie
  ueberschritten (`violation`). Ein bestaetigter hoeherer Benutzerwert hebt eine bekannte niedrigere Maschinengrenze nicht auf
  (das Profil liefert dann den Maschinenwert als wirksamen Wert).
- Veraltete/widerspruechliche Grenzen: Ueberschreitung nur `uncertain`; unbekannte Parameter: Pruefung `unverifiable`.
  Es werden nie Standardwerte erfunden.
- `uncertain`, `unverifiable` und `capability_missing` machen den NC-Text zum Entwurf (ausdrueckliche Bestaetigung, keine
  direkte Uebergabe); `violation` laesst sich nicht durch eine Entwurfsbestaetigung umgehen.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .gcode_utils import LocalizedValueError

SEV_VIOLATION = "violation"             # nachgewiesene Ueberschreitung einer bekannten Grenze (sperrt die Erzeugung)
SEV_UNCERTAIN = "uncertain"             # Grenze veraltet/widerspruechlich: Ueberschreitung moeglich (Entwurf)
SEV_UNVERIFIABLE = "unverifiable"       # Pruefung mangels Daten nicht moeglich (Entwurf)
SEV_CAPABILITY = "capability_missing"   # Faehigkeit nachweislich nicht vorhanden (Entwurf, keine Uebergabe)
SEV_WARNING = "warning"                 # praktischer Hinweis, kein Grund fuer Entwurf/Sperre
SEV_INFO = "info"

DRAFT_SEVERITIES = (SEV_UNCERTAIN, SEV_UNVERIFIABLE, SEV_CAPABILITY)

STATUS_COMPLETE = "complete"
STATUS_PARTIAL = "partial"
STATUS_UNCHECKED = "unchecked"
STATUS_VIOLATION = "violation"

SYNC_PROVEN = "proven"          # Faehigkeit nachgewiesen
SYNC_CONFIGURED = "configured"  # behauptet (manuell) oder nur veraltet/widerspruechlich bekannt - praktisch nicht bestaetigt
SYNC_ABSENT = "absent"          # nachweislich nicht vorhanden
SYNC_UNKNOWN = "unknown"

SETTINGS_KEY = "machine_limits"           # MachineLimits im program_settings (nur fuer einen Lauf)
DRAFT_ACK_KEY = "machine_draft_ack"       # Entwurf ausdruecklich bestaetigt (bool, nur fuer einen Lauf)
REPORT_SINK_KEY = "_machine_report_sink"  # Liste, in die der Lauf seinen Bericht legt

TOL = 1e-6
# Praxis-Massstab fuer den Gewindeanlauf (20B-1, 4A.8): nur ein Hinweis, keine Anforderung und keine Sperre.
THREAD_HINT_DELTA = 0.05
CATCHUP_FACTOR = math.sqrt(1.5)           # Achse faehrt beim Aufholen bis 1,2247 v
LC_WARN_FACTOR = 1.0 + math.sqrt(2.0)      # LinuxCNC-Anlaufmeldung: Restweg < 2,414 v^2/a

KEY_UNITS = {
    "spindle.max_rpm": "1/min", "spindle.min_rpm": "1/min", "spindle.max_rpm_reverse": "1/min", "spindle.min_rpm_reverse": "1/min",
    "axes.x.max_velocity": "mm/s", "axes.z.max_velocity": "mm/s", "axes.c.max_velocity": "deg/s",
    "axes.x.max_acceleration": "mm/s^2", "axes.z.max_acceleration": "mm/s^2", "axes.c.max_acceleration": "deg/s^2",
    "path.max_velocity": "mm/s", "path.max_acceleration": "mm/s^2", "axes.x.travel": "mm", "axes.z.travel": "mm",
    "axes.c.travel": "deg", "work.max_feed_rate": "mm/min", "work.max_rapid_rate": "mm/min",
}


# ---------------------------------------------------------------------------
# Grenzen
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Limit:
    """Wirksame Grenze eines Parameters samt Herkunft. `basis`: `machine` (Steuerungsgrenze), `user` (Benutzergrenze enger als die
    Maschine), `manual` (nur Benutzerwert, Maschine unbekannt: Arbeitsgrenze, nicht verifiziert), `none` (unbekannt)."""
    key: str
    value: object
    unit: str = ""
    basis: str = "none"
    reliability: Optional[str] = None
    proven: bool = False
    stale: bool = False
    inconsistent: bool = False

    @property
    def known(self) -> bool:
        return self.value is not None

    @property
    def binding(self) -> bool:
        """Darf eine Ueberschreitung als nachgewiesen gelten? Nein bei veralteten/widerspruechlichen Maschinenwerten."""
        if not self.known:
            return False
        if self.basis in ("user", "manual"):
            return True
        return self.basis == "machine" and not self.stale and not self.inconsistent

    @property
    def verified(self) -> bool:
        return self.basis in ("machine", "user") and self.proven and not self.stale and not self.inconsistent


def _unit(key: str) -> str:
    return KEY_UNITS.get(key, "")


def limit_from_effective(ev) -> Limit:
    """`machine_profile.EffectiveValue` -> `Limit`."""
    unit = _unit(ev.key)
    if ev.value is None:
        return Limit(ev.key, None, unit, "none", ev.machine_reliability)
    stale = "stale" in ev.flags
    inconsistent = "inconsistent" in ev.flags
    if ev.user_value is not None and ev.machine_value is None:
        basis = "manual"
    elif ev.user_value is not None and ev.restrictive:
        basis = "user"
    else:
        basis = "machine"
    return Limit(ev.key, ev.value, unit, basis, ev.machine_reliability, bool(ev.proven), stale, inconsistent)


class MachineLimits:
    """Maschinenparameter fuer die Pruefung (unveraenderlich nach dem Aufbau)."""

    def __init__(self, limits: Mapping[str, Limit], *, profile_name: Optional[str] = None, profile_id: Optional[str] = None,
                 kind: Optional[str] = None, fingerprint: Optional[str] = None, basis: str = "none",
                 reasons: Sequence[str] = (), outdated: bool = False):
        self._limits = dict(limits)
        self.profile_name, self.profile_id, self.kind = profile_name, profile_id, kind
        self.fingerprint, self.basis = fingerprint, basis
        self.reasons = tuple(reasons)
        self.outdated = outdated

    # -- Aufbau ---------------------------------------------------------------------------
    @classmethod
    def unknown(cls) -> "MachineLimits":
        return cls({}, basis="none", reasons=("no_profile",))

    @classmethod
    def from_context(cls, context) -> "MachineLimits":
        """Aus `MachineContext` (`MachineProfileManager.machine_context()`). Weicht die aktive Konfiguration vom Profil ab
        (`config_changed`), gelten alle Maschinenwerte als moeglicherweise veraltet: Ueberschreitungen sind dann nur `uncertain`."""
        if context is None or getattr(context, "basis", "none") == "none":
            return cls.unknown()
        outdated = "config_changed" in context.recheck_reasons or "stored_values" in context.recheck_reasons
        limits: Dict[str, Limit] = {}
        for key, ev in context.effective.items():
            lim = limit_from_effective(ev)
            if outdated and lim.basis == "machine":
                lim = dataclasses.replace(lim, stale=True)
            limits[key] = lim
        return cls(limits, profile_name=context.profile_name, profile_id=context.profile_id, kind=context.kind,
                   fingerprint=context.config_fingerprint, basis=context.basis, reasons=context.recheck_reasons, outdated=outdated)

    @classmethod
    def from_values(cls, values: Mapping[str, object], *, name: str = "Testprofil", kind: str = "sim", reliability: str = "ini",
                    user: Optional[Mapping[str, object]] = None, stale: bool = False, inconsistent: bool = False,
                    proven: Optional[bool] = None, fingerprint: str = "0" * 16) -> "MachineLimits":
        """Hilfskonstruktor fuer Tests und SIM-Profile: Maschinenwerte (`values`) und Benutzerwerte (`user`) ohne Profildatei.
        Die Bewertung entspricht `machine_profile.evaluate_param` (min/max-Schnitt, Benutzerwert enger = `user`)."""
        user = dict(user or {})
        limits: Dict[str, Limit] = {}
        keys = set(values) | set(user)
        for key in keys:
            mv, uv = values.get(key), user.get(key)
            is_proven = reliability in ("live", "ini", "stored") if proven is None else proven
            if mv is None and uv is None:
                continue
            if mv is None:
                limits[key] = Limit(key, uv, _unit(key), "manual", None, False)
                continue
            value, basis = mv, "machine"
            if uv is not None:
                if isinstance(mv, bool):
                    if mv and not uv:
                        value, basis = False, "user"
                elif isinstance(mv, tuple):
                    lo, hi = max(mv[0], uv[0]), min(mv[1], uv[1])
                    if (lo, hi) != tuple(mv) and lo < hi:
                        value, basis = (lo, hi), "user"
                elif key.endswith("min_rpm") or key.endswith("min_rpm_reverse"):
                    if uv > mv:
                        value, basis = uv, "user"
                elif uv < mv:
                    value, basis = uv, "user"
            limits[key] = Limit(key, value, _unit(key), basis, reliability, is_proven, stale and basis == "machine",
                                inconsistent and basis == "machine")
        return cls(limits, profile_name=name, profile_id="test-" + name, kind=kind, fingerprint=fingerprint, basis="active_configuration",
                   outdated=stale)

    # -- Zugriff --------------------------------------------------------------------------
    @property
    def has_profile(self) -> bool:
        return self.basis != "none"

    def get(self, key: str) -> Limit:
        return self._limits.get(key) or Limit(key, None, _unit(key))

    def value(self, key: str):
        return self.get(key).value

    def keys(self) -> Iterable[str]:
        return self._limits.keys()

    def as_dict(self) -> Dict[str, object]:
        return {"profile": self.profile_name, "id": self.profile_id, "kind": self.kind, "basis": self.basis,
                "fingerprint": self.fingerprint, "outdated": self.outdated,
                "limits": {k: dataclasses.asdict(v) for k, v in sorted(self._limits.items())}}

    # -- abgeleitete Zustaende ----------------------------------------------------------------
    def spindle_range(self, direction: str = "forward") -> Tuple[Limit, Limit]:
        """(Obergrenze, Untergrenze) der Drehzahl in Drehrichtung. Rueckwaerts: eigene Werte, sonst - wie in LinuxCNC - die der
        Vorwaertsrichtung."""
        if direction == "reverse":
            mx, mn = self.get("spindle.max_rpm_reverse"), self.get("spindle.min_rpm_reverse")
            if not mx.known:
                mx = self.get("spindle.max_rpm")
            if not mn.known:
                mn = self.get("spindle.min_rpm")
            return mx, mn
        return self.get("spindle.max_rpm"), self.get("spindle.min_rpm")

    def sync_state(self) -> str:
        """Gewindesynchronisation: nachgewiesen / konfiguriert (praktisch nicht bestaetigt) / nachweislich fehlend / unbekannt.
        Index und Spindelgeber werden zusammen betrachtet - fehlt eines nachweislich, fehlt die Synchronisation."""
        parts = [self.get(k) for k in ("spindle.sync.threading", "spindle.index.present", "spindle.encoder.present")]
        if any(p.known and p.value is False and p.basis in ("machine", "user", "manual") and not p.stale for p in parts):
            return SYNC_ABSENT
        main = parts[0]
        if not main.known:
            return SYNC_UNKNOWN
        if main.value is True:
            return SYNC_PROVEN if main.verified else SYNC_CONFIGURED
        return SYNC_ABSENT if main.basis in ("machine", "user", "manual") else SYNC_UNKNOWN


# ---------------------------------------------------------------------------
# Befunde und Bericht
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Finding:
    code: str                                  # Katalogschluessel `machine.finding.<code>`
    severity: str
    step: int = 0                              # Listenposition des Schritts (1-basiert, 0 = Programm)
    op_type: str = ""
    param: str = ""                            # betroffener Maschinenparameter (Profilschluessel)
    value: object = None
    limit: object = None
    unit: str = ""
    basis: str = ""                            # Herkunft des Grenzwerts (machine/user/manual)
    reliability: Optional[str] = None
    params: Tuple[Tuple[str, str], ...] = ()   # weitere Meldungsparameter (Text)
    correction: Tuple[Tuple[str, float], ...] = ()   # Schrittparameter -> Vorschlagswert (nie automatisch uebernommen)
    correction_bound: Optional[float] = None   # exakte (ungerundete) Grenze des Schrittwerts; Richtung: `correction_direction(code)`

    @property
    def message_params(self) -> Dict[str, str]:
        base = {"step": str(self.step), "where": "@machine.where.step" if self.step else "@machine.where.program", "value": _fmt(self.value), "limit": _fmt(self.limit), "unit": _unit_text(self.unit),
                "basis": f"@machine.basis.{self.basis or 'none'}", "reliability": f"@machine.rel.{self.reliability or 'unknown'}",
                "param": f"@machine.param.{self.param}" if self.param in KEY_UNITS or self.param.startswith(("spindle.", "axes.", "path.", "work.")) else self.param}
        base.update(dict(self.params))
        return base


_UNIT_TEXT = {"1/min": "@machine.unit.rpm", "mm/s^2": "mm/s²", "deg": "°", "deg/s": "°/s", "deg/s^2": "°/s²"}


def _unit_text(unit: str) -> str:
    return _UNIT_TEXT.get(unit, unit)


def _fmt(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, (tuple, list)):
        return " .. ".join(_fmt(v) for v in value)
    if isinstance(value, float):
        return f"{value:.3f}".rstrip("0").rstrip(".") if abs(value) < 1e6 else f"{value:g}"
    return str(value)


def _p(**kw) -> Tuple[Tuple[str, str], ...]:
    return tuple((k, _fmt(v)) for k, v in kw.items())


@dataclass
class MachineReport:
    findings: List[Finding] = field(default_factory=list)
    limits_info: Dict[str, object] = field(default_factory=dict)
    scan_note: str = ""
    coverage: Dict[str, int] = field(default_factory=dict)      # was die Positionspruefung tatsaechlich erfasst hat

    def of(self, *severities: str) -> List[Finding]:
        return [f for f in self.findings if f.severity in severities]

    @property
    def violations(self) -> List[Finding]:
        return self.of(SEV_VIOLATION)

    @property
    def draft_findings(self) -> List[Finding]:
        return self.of(*DRAFT_SEVERITIES)

    @property
    def status(self) -> str:
        if self.violations:
            return STATUS_VIOLATION
        if any(f.code == "no_profile" for f in self.findings):
            return STATUS_UNCHECKED
        return STATUS_PARTIAL if self.draft_findings else STATUS_COMPLETE

    @property
    def is_draft(self) -> bool:
        return self.status in (STATUS_PARTIAL, STATUS_UNCHECKED)

    @property
    def handoff_allowed(self) -> bool:
        """Direkte Uebergabe an LinuxCNC nur bei vollstaendiger Pruefung ohne Ueberschreitung."""
        return self.status == STATUS_COMPLETE

    def signature(self) -> str:
        """Fingerabdruck der Entwurfsbefunde: eine Bestaetigung gilt nur fuer genau diese Lage (nicht fuer veraenderte Grenzen)."""
        payload = [(f.code, f.severity, f.step, _fmt(f.value), _fmt(f.limit), f.basis, f.reliability) for f in self.findings
                   if f.severity in DRAFT_SEVERITIES + (SEV_VIOLATION,)]
        text = json.dumps([self.limits_info.get("id"), self.limits_info.get("fingerprint"), self.limits_info.get("values"), self.limits_info.get("context"), payload],
                          sort_keys=True, default=str)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _mk(code: str, severity: str, lim: Optional[Limit], *, step=0, op_type="", value=None, params=(), correction=(), param=None,
        limit_value=None, bound=None) -> Finding:
    return Finding(code, severity, step, str(op_type or ""), param or (lim.key if lim else ""), value,
                   limit_value if limit_value is not None else (lim.value if lim else None), lim.unit if lim else "",
                   lim.basis if lim else "", lim.reliability if lim else None, tuple(params), tuple(correction), bound)


FEED_NC_DECIMALS = 3          # der Generator schreibt F mit drei Nachkommastellen: dieser Wert gilt, nicht der Formularwert
_GRID_EPS = 1e-6              # Gleitkomma-Rest auf dem Rasterwert (0.53 * 100 = 53.000000000000007)


def correction_direction(code: str) -> str:
    """Richtung der Rundung eines Korrekturvorschlags: Untergrenze -> aufwaerts, Obergrenze -> abwaerts."""
    return "up" if code == "spindle_under_min" else "down"


def fit_to_grid(bound: float, decimals: int, direction: str, maximum: Optional[float] = None) -> Optional[float]:
    """Groesster (`down`) bzw. kleinster (`up`) auf `decimals` Nachkommastellen darstellbarer Wert, der die exakte Grenze `bound`
    einhaelt; ein exakt zulaessiger Wert bleibt unveraendert. None, wenn kein zulaessiger Wert darstellbar ist (<= 0 bei `down`,
    ueber `maximum` bei `up`)."""
    scale = 10 ** max(0, int(decimals))
    shifted = float(bound) * scale
    nearest = round(shifted)
    steps = nearest if abs(shifted - nearest) <= _GRID_EPS * max(1.0, abs(shifted)) else (math.ceil(shifted) if direction == "up" else math.floor(shifted))
    value = round(steps / scale, int(decimals))
    if direction == "down" and value <= 0:
        return None
    if direction == "up" and maximum is not None and value > maximum + TOL:
        return None
    return float(value)


def _fitted(key: str, bound: float, decimals: int, direction: str) -> Tuple[Tuple[str, float], ...]:
    value = fit_to_grid(bound, decimals, direction)
    return ((key, value),) if value is not None else ()


def _exceed_severity(lim: Limit) -> str:
    return SEV_VIOLATION if lim.binding else SEV_UNCERTAIN


# ---------------------------------------------------------------------------
# Bearbeitungsparameter (Spindel, G96, Vorschub, Gewinde)
# ---------------------------------------------------------------------------

def _num(value) -> Optional[float]:
    try:
        if value in (None, ""):
            return None
        out = float(value)
        return out if math.isfinite(out) else None
    except (TypeError, ValueError):
        return None


def _mode(params: Mapping[str, object], settings: Mapping[str, object]) -> str:
    raw = params.get("spindle_mode")
    if raw is None:
        raw = settings.get("spindle_mode", "fixed")
    return "css" if str(raw or "fixed").strip().lower() in ("css", "g96", "1") else "fixed"


def operation_rpm(params: Mapping[str, object], settings: Mapping[str, object]) -> Tuple[str, Optional[float], str]:
    """(Modus, hoechste auftretende Drehzahl, Parameter dieser Drehzahl). G97: Festdrehzahl `spindle`. G96: das D-Wort
    (`spindle_max_rpm`) ist die Obergrenze, die LinuxCNC bei kleinem Durchmesser tatsaechlich erreicht - Worst-Case."""
    if _mode(params, settings) == "css":
        d = _num(params.get("spindle_max_rpm"))
        if d is None:
            d = _num(settings.get("spindle_max_rpm"))
        return "css", (float(int(d)) if d is not None else None), "spindle_max_rpm"        # NC: `G96 D{int(max_rpm)}`
    rpm = _num(params.get("spindle"))
    return "fixed", (float(round(rpm)) if rpm is not None else None), "spindle"          # NC: `S{int(round(rpm))}`


def check_spindle(step: int, op_type: str, params: Mapping[str, object], settings: Mapping[str, object], limits: MachineLimits,
                  direction: str = "forward") -> List[Finding]:
    out: List[Finding] = []
    mode, rpm, rpm_param = operation_rpm(params, settings)
    if rpm is None or rpm <= 0:
        return out
    mx, mn = limits.spindle_range(direction)
    if not mx.known:
        out.append(_mk("spindle_limit_unknown", SEV_UNVERIFIABLE, mx, step=step, op_type=op_type, value=rpm, param="spindle.max_rpm"))
    elif rpm > mx.value + TOL:
        if mode == "css" and mx.basis == "machine" and mx.binding:
            # G96: D ist nur eine Obergrenze; die Steuerung begrenzt selbst auf die Maschinengrenze - kein unzulaessiges Programm
            out.append(_mk("css_d_above_limit", SEV_WARNING, mx, step=step, op_type=op_type, value=rpm,
                           params=_p(mode=mode, field=rpm_param)))
        else:
            out.append(_mk("spindle_over_max", _exceed_severity(mx), mx, step=step, op_type=op_type, value=rpm,
                           params=_p(mode=mode, field=rpm_param), correction=_fitted(rpm_param, mx.value, 0, "down"), bound=mx.value))
    if mn.known and mn.value > 0 and rpm < mn.value - TOL:
        out.append(_mk("spindle_under_min", _exceed_severity(mn), mn, step=step, op_type=op_type, value=rpm,
                       params=_p(mode=mode, field=rpm_param), correction=_fitted(rpm_param, mn.value, 0, "up"), bound=mn.value))
    if mode == "css":
        css = limits.get("spindle.css")
        if css.known and css.value is False and css.basis in ("machine", "user") and not css.stale:
            out.append(_mk("css_unsupported", SEV_CAPABILITY, css, step=step, op_type=op_type))
    return out


def check_feed(step: int, op_type: str, params: Mapping[str, object], settings: Mapping[str, object], limits: MachineLimits) -> List[Finding]:
    """Vorschub (G95, mm/U): Bahngeschwindigkeit `F*n/60` gegen Bahn-/Achsgrenze. Ueberschreitung ist *keine* Sperre - LinuxCNC
    begrenzt selbst (Hinweis: effektiver Vorschub kleiner). Nur eine Benutzer-/Arbeitsgrenze `work.max_feed_rate` (mm/min) ist
    ein von LES durchsetzbarer Wert (Sperre, Korrekturvorschlag auf den Vorschub)."""
    out: List[Finding] = []
    feed = _num(params.get("feed"))
    mode, rpm, _field_name = operation_rpm(params, settings)
    if not feed or feed <= 0 or not rpm or rpm <= 0:
        return out
    feed = round(feed, FEED_NC_DECIMALS)                  # so steht der Vorschub im NC-Programm
    v_mm_s = feed * rpm / 60.0
    path = limits.get("path.max_velocity")
    if path.known and v_mm_s > path.value + TOL:
        out.append(_mk("feed_limited_by_control", SEV_WARNING, path, step=step, op_type=op_type, value=v_mm_s,
                       params=_p(feed=feed, rpm=rpm, effective=path.value / rpm * 60.0)))
    wf = limits.get("work.max_feed_rate")
    if wf.known and v_mm_s * 60.0 > wf.value + TOL:
        factor = wf.value / (v_mm_s * 60.0)
        out.append(_mk("feed_over_user_limit", _exceed_severity(wf), wf, step=step, op_type=op_type, value=v_mm_s * 60.0,
                       params=_p(feed=feed, rpm=rpm), correction=_fitted("feed", feed * factor, FEED_NC_DECIMALS, "down"), bound=feed * factor))
    return out


def thread_speed(pitch: float, rpm: float) -> float:
    return pitch * rpm / 60.0


def thread_required_runin(v: float, a: float, delta: float = THREAD_HINT_DELTA) -> float:
    """20B-1, 4A.4: Anlaufweg, nach dem der kumulative Phasenfehler <= delta ist. Nur als Hinweis (keine Gewindequalitaetsgrenze)."""
    if v <= 0 or a <= 0 or delta <= 0:
        return 0.0
    ratio = v * v / (2.0 * a * delta)
    if ratio <= 1.0:
        return 0.0
    return (v * v / a) * (1.5 + 2.0 * math.log(ratio))


def thread_max_rpm_for_runin(pitch: float, a: float, runin: float, delta: float = THREAD_HINT_DELTA, n_cap: float = 1e6) -> float:
    """Groesste Drehzahl, deren Anlaufbedarf `thread_required_runin` nicht ueber `runin` liegt (Bisektion, monoton)."""
    if thread_required_runin(thread_speed(pitch, n_cap), a, delta) <= runin:
        return n_cap
    lo, hi = 0.0, n_cap
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if thread_required_runin(thread_speed(pitch, mid), a, delta) <= runin:
            lo = mid
        else:
            hi = mid
    return lo


def check_thread(step: int, params: Mapping[str, object], settings: Mapping[str, object], limits: MachineLimits) -> List[Finding]:
    """G76 (20B-1): `v = P*n/60` gegen die Z-Grenze (Sperre bei bekannter Grenze), Aufholmoeglichkeit, LinuxCNC-Anlaufmeldung,
    Anlaufhinweis; Synchronisationsfaehigkeit der Maschine. Keine Sicherheitsfaktoren, keine pauschale Phasentoleranz."""
    out: List[Finding] = []
    op_type = "thread"
    sync = limits.sync_state()
    if sync == SYNC_ABSENT:
        out.append(_mk("sync_absent", SEV_CAPABILITY, limits.get("spindle.sync.threading"), step=step, op_type=op_type,
                       param="spindle.sync.threading"))
    elif sync == SYNC_UNKNOWN:
        out.append(_mk("sync_unknown", SEV_UNVERIFIABLE, limits.get("spindle.sync.threading"), step=step, op_type=op_type,
                       param="spindle.sync.threading"))
    elif sync == SYNC_CONFIGURED:
        out.append(_mk("sync_configured", SEV_WARNING, limits.get("spindle.sync.threading"), step=step, op_type=op_type,
                       param="spindle.sync.threading"))
    pitch = _num(params.get("pitch"))
    mode, rpm, rpm_param = operation_rpm(params, settings)
    if not pitch or pitch <= 0 or not rpm or rpm <= 0:
        return out
    v = thread_speed(pitch, rpm)
    vz, az = limits.get("axes.z.max_velocity"), limits.get("axes.z.max_acceleration")
    mx, _mn = limits.spindle_range("forward")
    n_cap = mx.value if mx.known else None
    if not vz.known:
        out.append(_mk("thread_z_velocity_unknown", SEV_UNVERIFIABLE, vz, step=step, op_type=op_type, value=v, param="axes.z.max_velocity",
                       params=_p(pitch=pitch, rpm=rpm)))
    else:
        n_a = 60.0 * vz.value / pitch                       # Interpreter-Grenze (LinuxCNC bricht sonst ab)
        n_catch = n_a / CATCHUP_FACTOR                     # Aufholen moeglich
        if v > vz.value + TOL:
            n_prop = n_catch if n_cap is None else min(n_catch, n_cap)
            if az.known and az.value > 0:
                runin = _thread_runin(params)
                if runin is not None and runin > 0:
                    n_prop = min(n_prop, thread_max_rpm_for_runin(pitch, az.value, runin))
            if n_prop < n_a * 0.3:                          # Anlaufbedingung nicht erfuellbar: Aufholgrenze genuegt
                n_prop = min(n_catch, n_cap if n_cap is not None else n_catch)
            out.append(_mk("thread_speed_over_z", _exceed_severity(vz), vz, step=step, op_type=op_type, value=v,
                           params=_p(pitch=pitch, rpm=rpm, n_max=math.floor(n_a), n_prop=math.floor(n_prop)),
                           correction=_fitted(rpm_param, n_prop, 0, "down"), bound=n_prop))
        elif v * CATCHUP_FACTOR > vz.value + TOL:
            out.append(_mk("thread_catchup_limited", SEV_WARNING, vz, step=step, op_type=op_type, value=v,
                           params=_p(pitch=pitch, rpm=rpm, n_catch=math.floor(n_catch))))
    if not az.known:
        out.append(_mk("thread_z_acceleration_unknown", SEV_UNVERIFIABLE, az, step=step, op_type=op_type, value=v, param="axes.z.max_acceleration",
                       params=_p(pitch=pitch, rpm=rpm)))
    elif vz.known and v <= vz.value + TOL:
        runin = _thread_runin(params)
        segment = (runin or 0.0) + abs(_num(params.get("length")) or 0.0)
        need_warn = LC_WARN_FACTOR * v * v / az.value
        if segment < need_warn - TOL:
            out.append(_mk("thread_segment_short", SEV_WARNING, az, step=step, op_type=op_type, value=segment,
                           params=_p(need=need_warn, pitch=pitch, rpm=rpm)))
        need_runin = thread_required_runin(v, az.value)
        have = runin if runin is not None else 0.0
        if have < need_runin - TOL:
            n_ok = thread_max_rpm_for_runin(pitch, az.value, have)
            out.append(_mk("thread_runin_short", SEV_WARNING, az, step=step, op_type=op_type, value=have,
                           params=_p(need=need_runin, pitch=pitch, rpm=rpm, n_ok=math.floor(n_ok), delta=THREAD_HINT_DELTA)))
    return out


def _thread_runin(params: Mapping[str, object]) -> Optional[float]:
    """Anlaufweg vor dem Gewindeanfang; beim Q-Winkel wird der tiefste Durchgang um `tiefe*tan(Q)` frueher begonnen (kuerzerer Anlauf)."""
    approach = _num(params.get("approach_length")) or 0.0
    depth = _num(params.get("thread_depth"))
    q = _num(params.get("infeed_q"))
    zoff = 0.0
    if depth and q and 0 < q < 90:
        zoff = depth * math.tan(math.radians(q))
    return max(0.0, approach - zoff) if approach > 0 else 0.0


_SPINDLE_OPS = ("face", "abspanen", "turn", "bore", "thread", "groove", "drill")


def check_operations(operations: Sequence[object], settings: Mapping[str, object], limits: MachineLimits,
                     step_of: Optional[Callable[[object], int]] = None) -> List[Finding]:
    """Bearbeitungsparameter jedes Schritts gegen die wirksamen Grenzen. Ohne Profil ein einziger Befund `no_profile`."""
    ops = [op for op in operations if str(getattr(op, "op_type", "")) != "program_header"]
    if not limits.has_profile:
        if any(operation_rpm(op.params, settings)[1] for op in ops):
            return [Finding("no_profile", SEV_UNVERIFIABLE)]
        return []
    out: List[Finding] = []
    if limits.outdated:
        out.append(Finding("profile_outdated", SEV_WARNING))        # Konfiguration seit der Ermittlung geaendert: Neu ermitteln empfohlen
    rapid = limits.get("work.max_rapid_rate")
    if rapid.known and rapid.basis in ("user", "manual") and rapid.binding:
        # 20E: LES erzeugt G0 ohne eigene Geschwindigkeit; eine niedrigere Benutzergrenze fuer den Eilgang laesst sich nicht
        # durchsetzen (globale LinuxCNC-Einstellungen werden nicht angefasst) - das wird nicht verschwiegen
        out.append(_mk("rapid_not_enforceable", SEV_INFO, rapid, step=0))
    for index, op in enumerate(operations):
        op_type = str(getattr(op, "op_type", ""))
        if op_type == "program_header":
            continue
        step = step_of(op) if step_of else index + 1
        params = op.params or {}
        out.extend(check_spindle(step, op_type, params, settings, limits))
        out.extend(check_feed(step, op_type, params, settings, limits))
        if op_type == "thread":
            out.extend(check_thread(step, params, settings, limits))
    return out


# ---------------------------------------------------------------------------
# Verfahrgrenzen (NC-Text) - MP-5
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Offsets:
    """Bekannte Koordinatenverschiebung Werkstueck -> Maschine (radial X, Z) und Werkzeugkorrektur je Werkzeug.
    `None`: unbekannt (keine Pruefung der Werkstueckkoordinaten)."""
    work_x: Optional[float] = None
    work_z: Optional[float] = None
    tools: Mapping[int, Tuple[Optional[float], Optional[float]]] = field(default_factory=dict)   # Werkzeug -> (X radial, Z)
    radii: Mapping[int, float] = field(default_factory=dict)              # Werkzeug -> Schneidenradius (nur fuer die Radiuskorrektur G41/G42)


def scan_positions(lines: Sequence[str], limits: MachineLimits, offsets: Optional[Offsets] = None,
                   step_map: Optional[Mapping[int, int]] = None) -> List[Finding]:
    """Verfahrgrenzen am erzeugten NC-Text (Details und Umfang: `machine_scan.scan`)."""
    from .machine_scan import scan
    return scan(lines, limits, offsets, step_map).findings


def min_reachable_program_x(limits: MachineLimits, offsets: Offsets, tool: Optional[int], g7: bool = True) -> Optional[float]:
    """Kleinster programmierbarer X-Wert (Durchmesser bei G7) fuer ein Werkzeug - `None`, wenn unbekannt. Grundlage fuer den
    Hinweis zum Planen ueber die Mitte (X-1): entscheidend ist die Maschinenposition, nicht die Maschinenuntergrenze X0."""
    lim = limits.get("axes.x.travel")
    if not lim.known or offsets.work_x is None:
        return None
    off = 0.0
    if tool is not None:
        pair = offsets.tools.get(tool)
        if pair is None or pair[0] is None:
            return None
        off = pair[0]
    radial = lim.value[0] - offsets.work_x - off
    return radial * (2.0 if g7 else 1.0)


# ---------------------------------------------------------------------------
# Zusammenfassung / Kopf / Anzeige
# ---------------------------------------------------------------------------

def build_report(limits: MachineLimits, findings: Iterable[Finding], scan_note: str = "", coverage: Optional[Mapping[str, int]] = None,
                 context: str = "") -> MachineReport:
    values = {key: [_fmt(lim.value), lim.basis, lim.reliability, lim.stale, lim.inconsistent] for key, lim in sorted(limits._limits.items())}
    info = {"name": limits.profile_name, "id": limits.profile_id, "kind": limits.kind, "basis": limits.basis,
            "fingerprint": limits.fingerprint, "outdated": limits.outdated, "values": values, "context": context}
    ordered = sorted(findings, key=lambda f: (f.step, f.code))
    return MachineReport(list(ordered), info, scan_note, dict(coverage or {}))


def resolve_tokens(params: Mapping[str, str], lang: Optional[str] = None, translate: Optional[Callable[[str], str]] = None) -> Dict[str, str]:
    """Werte der Form `@katalogschluessel` durch den Katalogtext ersetzen (Basis, Verlaesslichkeit, Parametername, Einheit).
    `translate` (UI) ersetzt den ASCII-Katalog der NC-Kommentare."""
    from .gcode_utils import gcode_comment
    out = {}
    for key, value in params.items():
        if isinstance(value, str) and value.startswith("@"):
            value = translate(value[1:]) if translate is not None else gcode_comment(value[1:], lang)
            value = value.replace("{step}", str(params.get("step", "")))
        out[key] = value
    return out


def describe_finding(finding: Finding, lang: Optional[str] = None) -> str:
    from .gcode_utils import gcode_comment
    key = f"machine.finding.{finding.code}"
    try:
        return gcode_comment(key, lang, **resolve_tokens(finding.message_params, lang))
    except (KeyError, IndexError, ValueError):
        return key


def header_lines(report: MachineReport, limits: MachineLimits, lang: Optional[str] = None, *, draft_confirmed: bool = False,
                 max_open: int = 8) -> List[str]:
    """NC-Kopfkommentare zum Pruefstatus (deterministisch: keine Zeitstempel, keine Pfade, keine Personenangaben)."""
    from .gcode_utils import gcode_comment, sanitize_comment_text

    def c(key: str, **kw) -> str:
        text = gcode_comment(key, lang, **kw)
        return f"({text})"

    status = report.status
    lines = [c("gcode.comment.machine_check." + status)]
    if limits.has_profile:
        fp = (limits.fingerprint or "-")[:12]
        pid = (limits.profile_id or "-")[:8]
        lines.append(c("gcode.comment.machine_profile", name=sanitize_comment_text(limits.profile_name or "-"), id=pid, fingerprint=fp,
                       kind=gcode_comment("gcode.comment.machine_kind." + (limits.kind or "unknown"), lang),
                       basis=gcode_comment("gcode.comment.machine_basis." + (limits.basis or "none"), lang)))
        lines.append(c("gcode.comment.machine_limits_note"))
        cov = report.coverage
        if cov:
            lines.append(c("gcode.comment.machine_scope", positions=cov.get("positions", 0), arcs=cov.get("arcs", 0), cycles=cov.get("cycles", 0)))
        if limits.outdated:
            lines.append(c("gcode.comment.machine_outdated"))
        if (limits.kind or "unknown") != "real":
            lines.append(c("gcode.comment.machine_not_real"))
    else:
        lines.append(c("gcode.comment.machine_no_profile"))
    if report.is_draft:
        lines.append(c("gcode.comment.machine_draft_confirmed" if draft_confirmed else "gcode.comment.machine_draft"))
        seen = []
        for f in report.draft_findings:
            token = f.code if f.code != "no_profile" else None
            if token and token not in seen:
                seen.append(token)
        for token in seen[:max_open]:
            lines.append(c("gcode.comment.machine_open", item=gcode_comment("machine.finding." + token + ".short", lang)))
        if len(seen) > max_open:
            lines.append(c("gcode.comment.machine_open_more", count=len(seen) - max_open))
    return lines


class MachineDraftRequired(LocalizedValueError):
    """Die Pruefung gegen die Maschine ist unvollstaendig (Entwurf): ohne ausdrueckliche Bestaetigung wird nichts erzeugt.
    `report` enthaelt die offenen Pruefungen; `report.signature()` ist das Bestaetigungstoken dieses Laufs."""

    def __init__(self, key: str, report: "MachineReport", **params: object):
        super().__init__(key, **params)
        self.report = report


def offsets_from_settings(settings: Mapping[str, object]) -> Offsets:
    """Offsets aus den Programmeinstellungen: `work_offset_x/z` (vom Panel aus dem Maschinenzustand, radial) und die
    Werkzeugtabelle (`tools`: X/Z der LinuxCNC-Tabelle). Unbekanntes bleibt `None`."""
    tools: Dict[int, Tuple[Optional[float], Optional[float]]] = {}
    radii: Dict[int, float] = {}
    for number, tool in (settings.get("tools") or {}).items():
        radius = _num(getattr(tool, "radius_mm", None))
        if radius:
            try:
                radii[int(number)] = abs(radius)
            except (TypeError, ValueError):
                pass
        raw = getattr(tool, "unknown_fields", None)
        if raw is None and isinstance(tool, Mapping):
            raw = tool
        if not isinstance(raw, Mapping):
            continue
        try:
            tools[int(number)] = (_num(raw.get("X", raw.get("x"))), _num(raw.get("Z", raw.get("z"))))
        except (TypeError, ValueError):
            continue
    return Offsets(_num(settings.get("work_offset_x")), _num(settings.get("work_offset_z")), tools, radii)


__all__ = [
    "MachineDraftRequired", "offsets_from_settings",
    "DRAFT_ACK_KEY", "DRAFT_SEVERITIES", "Finding", "Limit", "MachineLimits", "MachineReport", "Offsets", "REPORT_SINK_KEY",
    "SETTINGS_KEY", "SEV_CAPABILITY", "SEV_INFO", "SEV_UNCERTAIN", "SEV_UNVERIFIABLE", "SEV_VIOLATION", "SEV_WARNING",
    "STATUS_COMPLETE", "STATUS_PARTIAL", "STATUS_UNCHECKED", "STATUS_VIOLATION", "SYNC_ABSENT", "SYNC_CONFIGURED", "SYNC_PROVEN",
    "SYNC_UNKNOWN", "build_report", "check_feed", "check_operations", "check_spindle", "check_thread", "describe_finding",
    "header_lines", "min_reachable_program_x", "resolve_tokens", "operation_rpm", "scan_positions", "thread_max_rpm_for_runin",
    "thread_required_runin", "thread_speed",
]
