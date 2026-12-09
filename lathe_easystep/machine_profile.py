"""Zentrales Maschinenprofil (LES-055, MP-1): Datenmodell, Parameterdefinitionen,
wirksame Grenzen und Validierung. Qt-frei, ohne Dateizugriff (Speicherung:
`machine_store.py`).

Grundsaetze (praxisgerechte Genauigkeit fuer Hobby-Drehmaschinen):

* Automatisch ermittelte Werte (`auto`) und Benutzerwerte (`user`) stehen getrennt;
  ein Benutzerwert ueberschreibt den Maschinenwert nie. Der wirksame Wert wird aus beiden
  **berechnet** (`MachineProfile.evaluate`) und nicht gespeichert.
* Es gibt keine Standardwerte fuer Maschinenparameter. Was nicht ermittelt oder eingetragen
  ist, ist `None` (unbekannt) - niemals 0 und nie ein erfundener Wert.
* Nur Maschinenwerte mit Verlaesslichkeit `live`, `ini` oder `stored` gelten als nachgewiesene
  Maschinengrenze (`proven`); `ini_inconsistent` wirkt zur Sicherheit begrenzend, gilt aber nicht
  als nachgewiesen; `default` (LinuxCNC-Standard, nicht in der INI gesetzt) wird ignoriert.
* Eine Bestaetigung der Ueberschreitung gilt nur fuers Speichern und hebt die Maschinengrenze
  im wirksamen Wert nie auf.

Die Erweiterung um neue Parameter erfolgt ausschliesslich ueber `PARAMETERS` (bzw. eine eigene
Definitionsliste, die an die Funktionen uebergeben werden kann), nicht ueber das Datenmodell.
"""

from __future__ import annotations

import copy
import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

PROFILE_FORMAT = "lathe_easystep.machine_profile"
CURRENT_PROFILE_VERSION = 1       # unabhaengig vom .lse-Projektformat (storage.CURRENT_FORMAT_VERSION)
DEFINITIONS_VERSION = 3           # Stand der Parameterdefinitionen (fuer "neue Parameter seit ...")

KINDS = ("real", "sim", "unknown")
RELIABILITIES = ("live", "ini", "ini_inconsistent", "default", "stored", "manual", "unknown")
AUTO_RELIABILITIES = ("live", "ini", "ini_inconsistent", "default", "stored", "unknown")
PROVEN_RELIABILITIES = frozenset({"live", "ini", "stored"})
SCAN_MODES = ("live", "ini", "stored", "manual")

GROUPS = (
    ("axes", "Achsen und Gelenke"),
    ("travel", "Verfahrgrenzen"),
    ("velocity", "Geschwindigkeit"),
    ("acceleration", "Beschleunigung"),
    ("path", "Bahnplanung"),
    ("spindle", "Spindel"),
    ("spindle_sync", "Spindelsynchronisation"),
    ("encoder_index", "Encoder und Index"),
    ("work", "Maschinen- und Arbeitsgrenzen"),
)
_GROUP_KEYS = frozenset(key for key, _ in GROUPS)

# Zustaende des wirksamen Werts (Rangfolge: erster zutreffender Eintrag gewinnt)
STATUS_INVALID = "invalid"                     # z. B. leere Schnittmenge
STATUS_USER_EXCEEDS = "user_exceeds"           # Benutzerwert ueberschreitet Maschinengrenze
STATUS_AUTO_INCONSISTENT = "auto_inconsistent"  # Maschinenwert widerspruechlich
STATUS_MANUAL = "manual_unverified"            # nur Benutzerwert, Maschinengrenze unbekannt
STATUS_USER_RESTRICTIVE = "user_restrictive"   # Benutzerwert restriktiver als Maschinenwert
STATUS_STALE = "stored_stale"                  # gespeichert, moeglicherweise veraltet
STATUS_OK = "ok"                               # verlaesslicher Maschinenwert
STATUS_UNKNOWN = "unknown"                     # weder Maschinen- noch Benutzerwert


class ProfileValueError(ValueError):
    """Formal ungueltiger Wert (wird abgewiesen, nie gespeichert)."""

    def __init__(self, code: str, key: str, message: str = ""):
        self.code = code
        self.key = key
        super().__init__(f"{key}: {code}" + (f" ({message})" if message else ""))


class ProfileFormatError(ValueError):
    """Profildaten (Datei/Import) sind unvollstaendig, falsch typisiert oder widerspruechlich."""

    def __init__(self, code: str, message: str = ""):
        self.code = code
        super().__init__(f"{code}" + (f": {message}" if message else ""))


class UnsupportedProfileVersion(ProfileFormatError):
    """Formatversion ist neuer als unterstuetzt (oder nicht migrierbar); die Daten bleiben unveraendert."""

    def __init__(self, version: object, message: str = ""):
        self.version = version
        super().__init__("unsupported_version", message or f"Formatversion {version!r}")


# ---------------------------------------------------------------------------
# Parameterdefinitionen
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ParamDef:
    """Definition eines Maschinenparameters (rein beschreibend, ohne Werte).

    kind: `max` (Obergrenze), `min` (Untergrenze), `range` (Bereich [unten, oben]),
    `capability` (boolesche Faehigkeit), `info` (nur Maschinenwert, kein Benutzerwert).
    """
    key: str
    group: str
    dtype: str                  # "float" | "int" | "bool"
    kind: str                   # "max" | "min" | "range" | "capability" | "info"
    unit: str = ""
    allow_negative: bool = False
    allow_zero: bool = False
    required: bool = False
    since: int = 1              # DEFINITIONS_VERSION, in der der Parameter eingefuehrt wurde

    def __post_init__(self):
        if self.group not in _GROUP_KEYS:
            raise ValueError(f"{self.key}: unbekannte Gruppe {self.group!r}")
        if self.dtype not in ("float", "int", "bool"):
            raise ValueError(f"{self.key}: unbekannter Datentyp {self.dtype!r}")
        if self.kind not in ("max", "min", "range", "capability", "info"):
            raise ValueError(f"{self.key}: unbekannte Einschraenkungsart {self.kind!r}")
        if self.kind == "capability" and self.dtype != "bool":
            raise ValueError(f"{self.key}: Faehigkeiten sind bool")
        if self.dtype == "bool" and self.kind not in ("capability", "info"):
            raise ValueError(f"{self.key}: bool nur als capability/info")
        if self.kind == "range" and self.dtype == "bool":
            raise ValueError(f"{self.key}: Bereich nicht bool")

    @property
    def user_editable(self) -> bool:
        return self.kind != "info"

    @property
    def label_key(self) -> str:
        return f"machine.param.{self.key}"


def _p(key, group, dtype, kind, unit="", **kw) -> ParamDef:
    return ParamDef(key, group, dtype, kind, unit, **kw)


# Es werden keine Maschinenwerte hinterlegt - nur beschrieben, was es geben kann.
PARAMETERS: Tuple[ParamDef, ...] = (
    _p("machine.joint_count", "axes", "int", "info"),
    _p("axes.x.present", "axes", "bool", "capability"),
    _p("axes.z.present", "axes", "bool", "capability"),
    _p("axes.c.present", "axes", "bool", "capability"),
    _p("axes.x.travel", "travel", "float", "range", "mm", allow_negative=True, allow_zero=True),
    _p("axes.z.travel", "travel", "float", "range", "mm", allow_negative=True, allow_zero=True),
    _p("axes.x.max_velocity", "velocity", "float", "max", "mm/s"),
    _p("axes.z.max_velocity", "velocity", "float", "max", "mm/s", required=True),
    _p("axes.x.max_acceleration", "acceleration", "float", "max", "mm/s^2"),
    _p("axes.z.max_acceleration", "acceleration", "float", "max", "mm/s^2", required=True),
    _p("axes.c.continuous", "axes", "bool", "capability", since=3),
    _p("axes.c.travel", "travel", "float", "range", "deg", allow_negative=True, allow_zero=True, since=2),
    _p("axes.c.max_velocity", "velocity", "float", "max", "deg/s", since=2),
    _p("axes.c.max_acceleration", "acceleration", "float", "max", "deg/s^2", since=2),
    _p("path.max_velocity", "path", "float", "max", "mm/s"),
    _p("path.max_acceleration", "path", "float", "max", "mm/s^2"),
    _p("path.servo_period", "path", "float", "info", "s"),
    _p("spindle.max_rpm", "spindle", "float", "max", "1/min", required=True),
    _p("spindle.min_rpm", "spindle", "float", "min", "1/min", allow_zero=True),
    _p("spindle.count", "spindle", "int", "info", since=2),
    _p("spindle.max_rpm_reverse", "spindle", "float", "max", "1/min", since=2),
    _p("spindle.min_rpm_reverse", "spindle", "float", "min", "1/min", allow_zero=True, since=2),
    _p("spindle.reverse", "spindle", "bool", "capability"),
    _p("spindle.css", "spindle", "bool", "capability"),
    _p("spindle.sync.threading", "spindle_sync", "bool", "capability"),
    _p("spindle.sync.feed_per_rev", "spindle_sync", "bool", "capability"),
    _p("spindle.encoder.present", "encoder_index", "bool", "capability"),
    _p("spindle.index.present", "encoder_index", "bool", "capability"),
    _p("spindle.encoder.counts_per_rev", "encoder_index", "int", "info", "1/rev"),
    _p("work.max_feed_rate", "work", "float", "max", "mm/min"),
    _p("work.max_rapid_rate", "work", "float", "max", "mm/min"),
)


def build_registry(definitions: Iterable[ParamDef]) -> Dict[str, ParamDef]:
    registry: Dict[str, ParamDef] = {}
    for definition in definitions:
        if definition.key in registry:
            raise ValueError(f"doppelte Parameterdefinition {definition.key!r}")
        registry[definition.key] = definition
    return registry


REGISTRY: Dict[str, ParamDef] = build_registry(PARAMETERS)


def definitions_by_group(registry: Optional[Mapping[str, ParamDef]] = None) -> Dict[str, List[ParamDef]]:
    result: Dict[str, List[ParamDef]] = {key: [] for key, _ in GROUPS}
    for definition in (registry or REGISTRY).values():
        result[definition.group].append(definition)
    return result


# ---------------------------------------------------------------------------
# Wertvalidierung
# ---------------------------------------------------------------------------

def _check_scalar(defn: ParamDef, value: object, key: str):
    if defn.dtype == "bool":
        if not isinstance(value, bool):
            raise ProfileValueError("type", key, "bool erwartet")
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProfileValueError("type", key, f"{defn.dtype} erwartet")
    if defn.dtype == "int":
        if not isinstance(value, int):
            raise ProfileValueError("type", key, "ganze Zahl erwartet")
        number: float = value
    else:
        number = float(value)
        if not math.isfinite(number):
            raise ProfileValueError("not_finite", key)
    if number < 0 and not defn.allow_negative:
        raise ProfileValueError("negative_not_allowed", key)
    if number == 0 and not defn.allow_zero:
        raise ProfileValueError("zero_not_allowed", key)
    return value if defn.dtype == "int" else float(value)


def normalize_value(defn: ParamDef, value: object):
    """Prueft/normalisiert einen Wert nach Definition; wirft `ProfileValueError`.

    Bereiche werden als Tupel `(unten, oben)` mit `unten < oben` geliefert.
    """
    key = defn.key
    if defn.kind == "range":
        if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 2:
            raise ProfileValueError("type", key, "Bereich [unten, oben] erwartet")
        low = _check_scalar(defn, value[0], key)
        high = _check_scalar(defn, value[1], key)
        if not low < high:
            raise ProfileValueError("range_empty", key, "untere Grenze muss kleiner als die obere sein")
        return (low, high)
    return _check_scalar(defn, value, key)


def _as_comparable(value):
    return tuple(value) if isinstance(value, (list, tuple)) else value


# ---------------------------------------------------------------------------
# Datensaetze
# ---------------------------------------------------------------------------

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class AutoValue:
    value: object
    source_type: str = "unknown"      # z. B. "stat", "ini", "hal", "default", "import" (erweiterbar)
    source_ref: str = ""              # Bezeichnung innerhalb der Quelle, z. B. "[AXIS_Z]MAX_ACCELERATION"
    reliability: str = "unknown"
    read_at: Optional[str] = None


@dataclass
class UserValue:
    value: object
    set_at: Optional[str] = None
    ack: Optional[Dict[str, object]] = None   # {"at": ..., "machine_value": ...}: bestaetigte Ueberschreitung


@dataclass
class ParamRecord:
    auto: Optional[AutoValue] = None
    user: Optional[UserValue] = None
    extra: Dict[str, object] = field(default_factory=dict)   # unbekannte Felder bleiben erhalten


@dataclass
class TargetInfo:
    ini_path: Optional[str] = None
    origin: Optional[str] = None          # "embedded" | "standalone" | "imported" | "manual" (MP-3 legt fest)
    machine_name: Optional[str] = None
    config_fingerprint: Optional[str] = None   # Berechnung erst MP-3
    linuxcnc_version: Optional[str] = None
    last_scan_time: Optional[str] = None
    last_scan_mode: Optional[str] = None
    extra: Dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Reading:
    """Ein von MP-2 gelieferter Maschinenwert (`value=None`: ermittelt versucht, nicht bestimmbar)."""
    value: object
    source_type: str
    source_ref: str = ""
    reliability: str = "ini"


@dataclass(frozen=True)
class EffectiveValue:
    """Berechneter Zustand eines Parameters - Grundlage fuer Generatoren und spaetere Oberflaeche."""
    key: str
    value: object                       # wirksamer Wert (None = unbekannt/ungueltig, nie 0)
    proven: bool                        # beruht der Wert auf nachgewiesener Maschinengrenze?
    status: str
    flags: Tuple[str, ...]
    machine_value: object
    machine_reliability: Optional[str]
    user_value: object
    exceeds: bool                       # Benutzerwert ueberschreitet Maschinengrenze (rot markieren)
    acknowledged: bool                  # Ueberschreitung fuer das Speichern bestaetigt (fuer den aktuellen Maschinenwert)
    restrictive: bool                   # Benutzerwert enger als Maschinenwert (kein Hinweis noetig)

    @property
    def needs_confirmation(self) -> bool:
        return self.exceeds and not self.acknowledged

    @property
    def known(self) -> bool:
        return self.value is not None


@dataclass
class UpdateReport:
    changed: List[Tuple[str, object, object]] = field(default_factory=list)
    added: List[str] = field(default_factory=list)
    unavailable: List[str] = field(default_factory=list)     # frueher ermittelt, jetzt nicht mehr geliefert -> `stored`
    rejected: List[Tuple[str, str]] = field(default_factory=list)   # (Schluessel, Fehlercode)
    new_exceedances: List[str] = field(default_factory=list)
    resolved_exceedances: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Wirksame Grenzen
# ---------------------------------------------------------------------------

def _machine_side(record: Optional[ParamRecord]):
    """(Wert, Verlaesslichkeit, nachgewiesen?, Flags) des Maschinenwerts, soweit er begrenzend wirkt."""
    auto = record.auto if record else None
    if auto is None or auto.value is None:
        return None, None, False, []
    rel = auto.reliability
    if rel == "default":
        return None, rel, False, ["default_ignored"]
    flags: List[str] = []
    if rel == "stored":
        flags.append("stale")
    if rel == "ini_inconsistent":
        flags.append("inconsistent")
    if rel == "unknown":
        return None, rel, False, []
    return auto.value, rel, rel in PROVEN_RELIABILITIES, flags


def _status_from_flags(flags: Sequence[str], value) -> str:
    if "invalid" in flags:
        return STATUS_INVALID
    if "exceeds" in flags:
        return STATUS_USER_EXCEEDS
    if "inconsistent" in flags:
        return STATUS_AUTO_INCONSISTENT
    if "manual" in flags:
        return STATUS_MANUAL
    if "restrictive" in flags:
        return STATUS_USER_RESTRICTIVE
    if "stale" in flags:
        return STATUS_STALE
    return STATUS_OK if value is not None else STATUS_UNKNOWN


def evaluate_param(defn: ParamDef, record: Optional[ParamRecord]) -> EffectiveValue:
    machine, rel, proven, flags = _machine_side(record)
    flags = list(flags)
    user_rec = record.user if (record and defn.user_editable) else None
    user = user_rec.value if user_rec else None
    exceeds = restrictive = False
    value = None
    kind = defn.kind

    if kind in ("max", "min"):
        if machine is None and user is None:
            value = None
        elif user is None:
            value = machine
        elif machine is None:
            value = user
            flags.append("manual")
            proven = False
        else:
            if kind == "max":
                exceeds, restrictive = user > machine, user < machine
                value = min(machine, user)
            else:
                exceeds, restrictive = user < machine, user > machine
                value = max(machine, user)
    elif kind == "range":
        if machine is None and user is None:
            value = None
        elif user is None:
            value = machine
        elif machine is None:
            value = user
            flags.append("manual")
            proven = False
        else:
            lo, hi = max(machine[0], user[0]), min(machine[1], user[1])
            exceeds = user[0] < machine[0] or user[1] > machine[1]
            restrictive = (not exceeds) and (user[0] > machine[0] or user[1] < machine[1])
            if lo < hi:
                value = (lo, hi)
            else:
                value = None
                flags.append("invalid")
    elif kind == "capability":
        if machine is None and user is None:
            value = None
        elif user is None:
            value = machine
        elif machine is None:
            # Faehigkeit vom Benutzer behauptet bzw. abgeschaltet, Maschine unbekannt: nicht nachgewiesen
            value = user
            flags.append("manual")
            proven = False
        else:
            if machine is False and user is True:
                exceeds = True                    # fehlende Faehigkeit wird nicht kuenstlich verfuegbar
                value = False
            elif machine is True and user is False:
                restrictive = True
                value = False
            else:
                value = machine
    else:  # info
        value = machine

    if exceeds:
        flags.append("exceeds")
    if restrictive:
        flags.append("restrictive")
    if value is None and "invalid" not in flags:
        proven = False
    acknowledged = False
    if exceeds and user_rec and user_rec.ack is not None:
        acknowledged = _as_comparable(user_rec.ack.get("machine_value")) == _as_comparable(machine)
    status = _status_from_flags(flags, value)
    return EffectiveValue(
        key=defn.key, value=value, proven=bool(proven and value is not None), status=status,
        flags=tuple(dict.fromkeys(flags)), machine_value=machine, machine_reliability=rel,
        user_value=user, exceeds=exceeds, acknowledged=acknowledged, restrictive=restrictive,
    )


# ---------------------------------------------------------------------------
# Profil
# ---------------------------------------------------------------------------

def new_profile_id() -> str:
    return str(uuid.uuid4())


def is_valid_profile_id(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


class MachineProfile:
    """Ein Maschinenprofil (eine Maschine). Keine Bindung an eine bestimmte Konfiguration."""

    def __init__(self, *, id: str, name: str, kind: str = "unknown", created: str, modified: str,
                 target: Optional[TargetInfo] = None, registry: Optional[Mapping[str, ParamDef]] = None,
                 definitions_version: int = DEFINITIONS_VERSION):
        if not is_valid_profile_id(id):
            raise ProfileFormatError("id", f"ungueltige Profil-ID {id!r}")
        self.id = id
        self.name = self._check_name(name)
        if kind not in KINDS:
            raise ProfileFormatError("kind", f"unbekannte Maschinenart {kind!r}")
        self.kind = kind
        self.created = created
        self.modified = modified
        self.target = target or TargetInfo()
        self.registry: Mapping[str, ParamDef] = registry or REGISTRY
        self.definitions_version = definitions_version
        self.records: Dict[str, ParamRecord] = {}
        self.foreign_params: Dict[str, object] = {}    # Parameter, die diese LES-Version nicht kennt (bleiben erhalten)
        self.unknown_fields: Dict[str, object] = {}    # unbekannte Felder der Datei (bleiben erhalten)

    # -- Erzeugung -------------------------------------------------------
    @classmethod
    def new(cls, name: str, kind: str = "unknown", *, now: Optional[Callable[[], str]] = None,
            registry: Optional[Mapping[str, ParamDef]] = None, id: Optional[str] = None) -> "MachineProfile":
        stamp = (now or utc_now)()
        return cls(id=id or new_profile_id(), name=name, kind=kind, created=stamp, modified=stamp, registry=registry)

    @staticmethod
    def _check_name(name: object) -> str:
        if not isinstance(name, str) or not name.strip():
            raise ProfileFormatError("name", "Maschinenname fehlt")
        if len(name.strip()) > 200:
            raise ProfileFormatError("name", "Maschinenname zu lang")
        return name.strip()

    def rename(self, name: str, *, now: Optional[Callable[[], str]] = None) -> None:
        self.name = self._check_name(name)
        self._touch(now)

    def _touch(self, now: Optional[Callable[[], str]] = None) -> None:
        self.modified = (now or utc_now)()

    def _definition(self, key: str) -> ParamDef:
        try:
            return self.registry[key]
        except KeyError:
            raise ProfileValueError("unknown_parameter", key, "Parameter nicht definiert") from None

    def _record(self, key: str) -> ParamRecord:
        return self.records.setdefault(key, ParamRecord())

    # -- Maschinenwerte (automatisch ermittelt) -----------------------------
    def set_auto(self, key: str, value: object, *, source_type: str, source_ref: str = "",
                 reliability: str = "ini", read_at: Optional[str] = None,
                 now: Optional[Callable[[], str]] = None) -> None:
        """Setzt den Maschinenwert; Benutzerwerte bleiben unberuehrt. `value=None` = nicht bestimmbar."""
        defn = self._definition(key)
        if reliability not in AUTO_RELIABILITIES:
            raise ProfileValueError("reliability", key, f"{reliability!r} nicht fuer Maschinenwerte")
        if not isinstance(source_type, str) or not source_type:
            raise ProfileValueError("source", key, "Quelle fehlt")
        if value is None:
            normalized = None
            reliability = "unknown"
        else:
            normalized = normalize_value(defn, value)
            if reliability == "unknown":
                raise ProfileValueError("reliability", key, "Wert ohne Verlaesslichkeit")
        self._record(key).auto = AutoValue(normalized, source_type, str(source_ref), reliability,
                                           read_at or (now or utc_now)())
        self._touch(now)

    def clear_auto(self, key: str, *, now: Optional[Callable[[], str]] = None) -> None:
        self._definition(key)
        record = self.records.get(key)
        if record:
            record.auto = None
            self._drop_if_empty(key)
            self._touch(now)

    # -- Benutzerwerte ------------------------------------------------------
    def set_user(self, key: str, value: object, *, now: Optional[Callable[[], str]] = None) -> EffectiveValue:
        """Setzt den Benutzerwert (nach Pruefung) und liefert den berechneten Zustand.

        Formal ungueltige Werte werden mit `ProfileValueError` abgewiesen (keine Aenderung). Eine
        Ueberschreitung der Maschinengrenze wird **nicht** abgewiesen, sondern im Ergebnis gemeldet
        (`exceeds`/`needs_confirmation`); gespeichert wird erst nach ausdruecklicher Bestaetigung.
        """
        defn = self._definition(key)
        if not defn.user_editable:
            raise ProfileValueError("not_user_editable", key)
        normalized = normalize_value(defn, value)
        record = self._record(key)
        record.user = UserValue(normalized, (now or utc_now)(), None)
        self._touch(now)
        return self.evaluate(key)

    def clear_user(self, key: str, *, now: Optional[Callable[[], str]] = None) -> None:
        """Setzt den Parameter auf den Maschinenwert zurueck (Benutzerwert entfernen)."""
        self._definition(key)
        record = self.records.get(key)
        if record and record.user is not None:
            record.user = None
            self._drop_if_empty(key)
            self._touch(now)

    def _drop_if_empty(self, key: str) -> None:
        record = self.records.get(key)
        if record and record.auto is None and record.user is None and not record.extra:
            del self.records[key]

    # -- Berechnung ----------------------------------------------------------
    def evaluate(self, key: str) -> EffectiveValue:
        return evaluate_param(self._definition(key), self.records.get(key))

    def evaluate_all(self) -> Dict[str, EffectiveValue]:
        return {key: evaluate_param(defn, self.records.get(key)) for key, defn in self.registry.items()}

    def exceedances(self) -> List[EffectiveValue]:
        return [ev for ev in self.evaluate_all().values() if ev.exceeds]

    def unacknowledged_exceedances(self) -> List[EffectiveValue]:
        return [ev for ev in self.evaluate_all().values() if ev.needs_confirmation]

    def invalid_parameters(self) -> List[EffectiveValue]:
        return [ev for ev in self.evaluate_all().values() if ev.status == STATUS_INVALID]

    def unknown_parameters(self) -> List[str]:
        """Definierte Parameter ohne Maschinen- und Benutzerwert (neue Parameter erscheinen hier)."""
        return [key for key, ev in self.evaluate_all().items() if ev.status == STATUS_UNKNOWN]

    def missing_required(self) -> List[str]:
        return [key for key, defn in self.registry.items()
                if defn.required and self.evaluate(key).value is None]

    def acknowledge_exceedances(self, keys: Iterable[str], *, now: Optional[Callable[[], str]] = None) -> List[str]:
        """Vermerkt die ausdrueckliche Bestaetigung (nur fuers Speichern). Gibt die bestaetigten Schluessel zurueck.

        Die Bestaetigung gilt fuer den **aktuellen** Maschinenwert; aendert er sich, ist sie hinfaellig."""
        done: List[str] = []
        for key in keys:
            ev = self.evaluate(key)
            if not ev.exceeds:
                continue
            record = self.records[key]
            record.user.ack = {"at": (now or utc_now)(), "machine_value": _as_comparable(ev.machine_value)}
            done.append(key)
        if done:
            self._touch(now)
        return done

    # -- Aktualisierung der Maschinenwerte (MP-2/MP-8 liefern die Readings) -------
    def update_auto(self, readings: Mapping[str, Reading], *, scan_mode: str,
                    read_at: Optional[str] = None, now: Optional[Callable[[], str]] = None) -> UpdateReport:
        """Ersetzt ausschliesslich Maschinenwerte; Benutzerwerte bleiben unveraendert.

        * geliefert und gueltig: ersetzt den Maschinenwert (Verlaesslichkeit der Quelle);
        * geliefert, aber formal ungueltig: abgewiesen, bisheriger Wert bleibt (`rejected`);
        * frueher ermittelt, jetzt nicht geliefert: bleibt als `stored` erhalten, gilt nicht mehr als aktuell (`unavailable`);
        * neu entstandene/entfallene Ueberschreitungen werden gemeldet.
        """
        if scan_mode not in SCAN_MODES:
            raise ProfileValueError("scan_mode", "*", f"{scan_mode!r}")
        stamp = read_at or (now or utc_now)()
        before = {key: ev for key, ev in self.evaluate_all().items()}
        report = UpdateReport()
        for key, reading in readings.items():
            if key not in self.registry:
                report.rejected.append((key, "unknown_parameter"))
                continue
            old = self.records.get(key).auto.value if (self.records.get(key) and self.records[key].auto) else None
            try:
                self.set_auto(key, reading.value, source_type=reading.source_type, source_ref=reading.source_ref,
                              reliability=reading.reliability, read_at=stamp, now=now)
            except ProfileValueError as exc:
                report.rejected.append((key, exc.code))
                continue
            new = self.records[key].auto.value
            if old is None and new is not None:
                report.added.append(key)
            elif _as_comparable(old) != _as_comparable(new):
                report.changed.append((key, old, new))
        for key, record in list(self.records.items()):
            if key in readings or key not in self.registry or record.auto is None:
                continue
            if record.auto.reliability in ("live", "ini", "ini_inconsistent") and record.auto.value is not None:
                record.auto.reliability = "stored"
                report.unavailable.append(key)
        after = self.evaluate_all()
        for key, ev in after.items():
            was = before[key].exceeds
            if ev.exceeds and not was:
                report.new_exceedances.append(key)
            elif was and not ev.exceeds:
                report.resolved_exceedances.append(key)
        self.target.last_scan_time = stamp
        self.target.last_scan_mode = scan_mode
        self._touch(now)
        return report

    def demote_to_stored(self, *, now: Optional[Callable[[], str]] = None) -> List[str]:
        """Fehlende aktuelle Verifizierung: `live`/`ini`-Maschinenwerte gelten nur noch als `stored` (moeglicherweise veraltet).
        Benutzerwerte bleiben unveraendert. Gibt die betroffenen Schluessel zurueck."""
        changed: List[str] = []
        for key, record in self.records.items():
            if key in self.registry and record.auto is not None and record.auto.value is not None \
                    and record.auto.reliability in ("live", "ini"):
                record.auto.reliability = "stored"
                changed.append(key)
        if changed:
            self._touch(now)
        return changed

    def new_required_since(self, definitions_version: Optional[int] = None) -> List[str]:
        """Pflichtparameter, die seit dem gespeicherten Definitionsstand neu sind und noch unbekannt (weder Maschinen- noch Benutzerwert)."""
        base = self.definitions_version if definitions_version is None else definitions_version
        return [key for key, defn in self.registry.items()
                if defn.required and defn.since > base and self.evaluate(key).value is None]

    def newest_definition_version(self) -> int:
        return max((d.since for d in self.registry.values()), default=1)

    # -- (De-)Serialisierung -------------------------------------------------
    def to_dict(self) -> Dict[str, object]:
        """JSON-faehige Darstellung. Prueft alle Werte erneut (nichts Ungueltiges wird geschrieben)."""
        params: Dict[str, object] = {}
        for key, record in self.records.items():
            defn = self._definition(key)
            entry: Dict[str, object] = dict(record.extra)
            if record.auto is not None:
                value = None if record.auto.value is None else _jsonable(normalize_value(defn, record.auto.value))
                entry["auto"] = {"value": value, "source": {"type": record.auto.source_type, "ref": record.auto.source_ref},
                                 "reliability": record.auto.reliability, "read_at": record.auto.read_at}
            if record.user is not None:
                if not defn.user_editable:
                    raise ProfileValueError("not_user_editable", key)
                user: Dict[str, object] = {"value": _jsonable(normalize_value(defn, record.user.value)),
                                           "set_at": record.user.set_at}
                if record.user.ack is not None:
                    user["ack"] = {"at": record.user.ack.get("at"),
                                   "machine_value": _jsonable(record.user.ack.get("machine_value"))}
                entry["user"] = user
            params[key] = entry
        for key, raw in self.foreign_params.items():
            params.setdefault(key, raw)
        target = dict(self.target.extra)
        target.update({
            "ini_path": self.target.ini_path, "origin": self.target.origin, "machine_name": self.target.machine_name,
            "config_fingerprint": self.target.config_fingerprint, "linuxcnc_version": self.target.linuxcnc_version,
            "last_scan": {"time": self.target.last_scan_time, "mode": self.target.last_scan_mode},
        })
        payload = dict(self.unknown_fields)
        payload.update({
            "format": PROFILE_FORMAT, "format_version": CURRENT_PROFILE_VERSION, "definitions_version": self.definitions_version,
            "id": self.id, "name": self.name, "kind": self.kind, "created": self.created, "modified": self.modified,
            "target": target, "params": params,
        })
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, object], *, registry: Optional[Mapping[str, ParamDef]] = None) -> "MachineProfile":
        """Streng: unvollstaendige/falsch typisierte Daten werden abgewiesen (`ProfileFormatError`), nie repariert.
        Erwartet bereits auf die aktuelle Version migrierte Daten (`migrate_to_current`)."""
        registry = registry or REGISTRY
        if not isinstance(payload, Mapping):
            raise ProfileFormatError("structure", "Profil ist kein Objekt")
        if payload.get("format") != PROFILE_FORMAT:
            raise ProfileFormatError("format", f"unbekanntes Format {payload.get('format')!r}")
        version = payload.get("format_version")
        if isinstance(version, bool) or version != CURRENT_PROFILE_VERSION:
            raise ProfileFormatError("version", "Daten nicht auf die aktuelle Formatversion migriert")
        for field_name in ("id", "name", "kind", "created", "modified", "target", "params"):
            if field_name not in payload:
                raise ProfileFormatError("missing_field", field_name)
        for stamp_name in ("created", "modified"):
            _check_timestamp(payload[stamp_name], stamp_name)
        target_raw = payload["target"]
        if not isinstance(target_raw, Mapping):
            raise ProfileFormatError("structure", "target")
        definitions_version = payload.get("definitions_version", 1)
        if isinstance(definitions_version, bool) or not isinstance(definitions_version, int) or definitions_version < 1:
            raise ProfileFormatError("definitions_version")
        profile = cls(id=payload["id"], name=payload["name"], kind=payload["kind"], created=payload["created"],
                      modified=payload["modified"], registry=registry, definitions_version=definitions_version)
        known_top = {"format", "format_version", "definitions_version", "id", "name", "kind", "created", "modified", "target", "params"}
        profile.unknown_fields = {k: v for k, v in payload.items() if k not in known_top}
        profile.target = _target_from_dict(target_raw)
        params = payload["params"]
        if not isinstance(params, Mapping):
            raise ProfileFormatError("structure", "params")
        for key, raw in params.items():
            if key not in registry:
                profile.foreign_params[key] = raw          # unbekannter (z. B. neuerer) Parameter: erhalten, nicht auswerten
                continue
            profile.records[key] = _record_from_dict(registry[key], raw)
        return profile


def _jsonable(value):
    return list(value) if isinstance(value, tuple) else value


def _check_timestamp(value: object, name: str) -> None:
    if not isinstance(value, str):
        raise ProfileFormatError("timestamp", name)
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise ProfileFormatError("timestamp", name) from None


def _opt_str(value: object, name: str) -> Optional[str]:
    if value is None or isinstance(value, str):
        return value
    raise ProfileFormatError("structure", name)


def _target_from_dict(raw: Mapping[str, object]) -> TargetInfo:
    scan = raw.get("last_scan") or {}
    if not isinstance(scan, Mapping):
        raise ProfileFormatError("structure", "target.last_scan")
    mode = _opt_str(scan.get("mode"), "target.last_scan.mode")
    if mode is not None and mode not in SCAN_MODES:
        raise ProfileFormatError("structure", "target.last_scan.mode")
    scan_time = _opt_str(scan.get("time"), "target.last_scan.time")
    if scan_time is not None:
        _check_timestamp(scan_time, "target.last_scan.time")
    known = {"ini_path", "origin", "machine_name", "config_fingerprint", "linuxcnc_version", "last_scan"}
    return TargetInfo(
        ini_path=_opt_str(raw.get("ini_path"), "target.ini_path"), origin=_opt_str(raw.get("origin"), "target.origin"),
        machine_name=_opt_str(raw.get("machine_name"), "target.machine_name"),
        config_fingerprint=_opt_str(raw.get("config_fingerprint"), "target.config_fingerprint"),
        linuxcnc_version=_opt_str(raw.get("linuxcnc_version"), "target.linuxcnc_version"),
        last_scan_time=scan_time, last_scan_mode=mode,
        extra={k: v for k, v in raw.items() if k not in known},
    )


def _record_from_dict(defn: ParamDef, raw: object) -> ParamRecord:
    key = defn.key
    if not isinstance(raw, Mapping):
        raise ProfileFormatError("structure", f"params.{key}")
    record = ParamRecord(extra={k: v for k, v in raw.items() if k not in ("auto", "user")})
    try:
        auto = raw.get("auto")
        if auto is not None:
            if not isinstance(auto, Mapping):
                raise ProfileFormatError("structure", f"params.{key}.auto")
            reliability = auto.get("reliability")
            if reliability not in AUTO_RELIABILITIES:
                raise ProfileFormatError("reliability", key)
            source = auto.get("source") or {}
            if not isinstance(source, Mapping):
                raise ProfileFormatError("structure", f"params.{key}.auto.source")
            value = auto.get("value")
            value = None if value is None else normalize_value(defn, value)
            if value is None and reliability != "unknown":
                raise ProfileFormatError("reliability", f"{key}: Wert fehlt")
            if value is not None and reliability == "unknown":
                raise ProfileFormatError("reliability", f"{key}: Wert ohne Verlaesslichkeit")
            read_at = _opt_str(auto.get("read_at"), f"params.{key}.auto.read_at")
            if read_at is not None:
                _check_timestamp(read_at, f"params.{key}.auto.read_at")
            record.auto = AutoValue(value, str(source.get("type") or "unknown"), str(source.get("ref") or ""), reliability, read_at)
        user = raw.get("user")
        if user is not None:
            if not defn.user_editable:
                raise ProfileFormatError("not_user_editable", key)
            if not isinstance(user, Mapping) or "value" not in user:
                raise ProfileFormatError("structure", f"params.{key}.user")
            set_at = _opt_str(user.get("set_at"), f"params.{key}.user.set_at")
            ack = user.get("ack")
            if ack is not None and (not isinstance(ack, Mapping) or "machine_value" not in ack):
                raise ProfileFormatError("structure", f"params.{key}.user.ack")
            record.user = UserValue(normalize_value(defn, user["value"]), set_at,
                                    None if ack is None else {"at": ack.get("at"), "machine_value": _as_comparable(ack["machine_value"])})
    except ProfileValueError as exc:
        raise ProfileFormatError("value", f"{exc}") from None
    return record


# ---------------------------------------------------------------------------
# Formatversion / Migration
# ---------------------------------------------------------------------------

# Schluessel: Quellversion -> Funktion, die ein NEUES Dict der Folgeversion liefert (nie in-place).
# Es gibt bisher nur Version 1; es werden keine historischen Versionen erfunden. Eine neue Version erhoeht
# CURRENT_PROFILE_VERSION und traegt hier den Schritt `n -> n+1` ein (additiv, Benutzerwerte bleiben).
_MIGRATIONS: Dict[int, Callable[[Dict[str, object]], Dict[str, object]]] = {}


def migrate_to_current(payload: Mapping[str, object]) -> Dict[str, object]:
    """Einziger Einstieg fuer Formatpruefung und Migration. Arbeitet auf Kopien, `payload` bleibt unveraendert.

    Wirft `UnsupportedProfileVersion` bei neuerer (oder nicht migrierbarer) Version und
    `ProfileFormatError` bei fehlender/ungueltiger Kennung."""
    if not isinstance(payload, Mapping):
        raise ProfileFormatError("structure", "Profil ist kein Objekt")
    if payload.get("format") != PROFILE_FORMAT:
        raise ProfileFormatError("format", f"unbekanntes Format {payload.get('format')!r}")
    version = payload.get("format_version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ProfileFormatError("version", f"fehlende oder ungueltige Formatversion {version!r}")
    if version > CURRENT_PROFILE_VERSION:
        raise UnsupportedProfileVersion(version, f"Version {version} ist neuer als die unterstuetzte {CURRENT_PROFILE_VERSION}")
    current: Dict[str, object] = copy.deepcopy(dict(payload))
    while current["format_version"] < CURRENT_PROFILE_VERSION:
        step = _MIGRATIONS.get(current["format_version"])
        if step is None:
            raise UnsupportedProfileVersion(current["format_version"], "keine Migration verfuegbar")
        migrated = step(current)
        if not isinstance(migrated, dict) or migrated.get("format_version", 0) <= current["format_version"]:
            raise ProfileFormatError("migration", "Migrationsschritt hat die Version nicht erhoeht")
        current = migrated
    return current
