from __future__ import annotations

import functools
import unicodedata
from pathlib import Path
from typing import Dict, List, Tuple

from .model import OpType
from .numeric import finite_float, whole_number

Point = Tuple[float, float]
_GCODE_DEFAULT_LANGUAGE = "de"
_GCODE_LANGUAGES_DIR = Path(__file__).resolve().parent / "languages"


def require(params: Dict[str, object], keys: List[str], op_label: str) -> None:
    for key in keys:
        if key not in params:
            raise ValueError(f"Fehler in Operation {op_label}: Pflicht-Parameter fehlt: '{key}'. Bitte im Handler/UI bei dieser Operation nachtragen.")
        v = params[key]
        if v is None or v == "":
            raise ValueError(f"Fehler in Operation {op_label}: Pflicht-Parameter ist leer: '{key}'. Bitte im Handler/UI bei dieser Operation nachtragen.")


def require_positive(params: Dict[str, object], keys: List[str], op_label: str) -> None:
    for key in keys:
        try:
            val = finite_float(params.get(key, 0), key)
            if val <= 0:
                raise ValueError(f"Fehler in Operation {op_label}: Parameter '{key}' muss > 0 sein (aktuell: {val}). Bitte im Handler/UI bei dieser Operation nachtragen.")
        except (ValueError, TypeError):
            raise ValueError(f"Fehler in Operation {op_label}: Parameter '{key}' ist keine gültige positive Zahl. Bitte im Handler/UI bei dieser Operation nachtragen.")


def get_tool_number(params: Dict[str, object]) -> int:
    for key in ("tool", "toolno", "tool_number"):
        if params.get(key) not in (None, ""):
            number = whole_number(params[key], "Werkzeug")
            if number < 0:
                raise ValueError("Werkzeugnummer darf nicht negativ sein.")
            return number
    return 0


def get_param_float(params: Dict[str, object], keys: List[str], default: float | None = None) -> float | None:
    for key in keys:
        if key in params and params.get(key) not in (None, ""):
            return finite_float(params[key], key)
    return default


def get_param_int(params: Dict[str, object], keys: List[str], default: int | None = None) -> int | None:
    for key in keys:
        if key in params and params.get(key) not in (None, ""):
            return whole_number(params[key], key)
    return default


_INTERNAL_SIDE_TOKENS = {"internal", "inside", "innen", "in", "id"}
_EXTERNAL_SIDE_TOKENS = {"external", "outside", "aussen", "außen", "out", "od"}


def is_internal_side(value: object, default: bool = False) -> bool:
    """Interpretiert Seiten-/Orientierungswerte robust.

    Combos wie ``thread_orientation``, ``parting_side`` oder ``groove_lage``
    liefern seit der ID-only-Umstellung ueber ``currentData()`` String-IDs
    (z. B. ``"internal"``/``"external"``, ``"inside"``/``"outside"``) statt
    des frueheren numerischen Index (0/1). Diese Funktion versteht beide
    Formen, damit Alt-Daten (Save/Load, Tests mit rohen int-Werten) und neue
    UI-Werte gleichermassen korrekt als innen/aussen erkannt werden.
    """
    if value is None:
        return default
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _INTERNAL_SIDE_TOKENS:
            return True
        if token in _EXTERNAL_SIDE_TOKENS:
            return False
        try:
            return int(float(token)) == 1
        except (TypeError, ValueError):
            return default
    try:
        return int(float(value)) == 1
    except (TypeError, ValueError):
        return default


_LEFT_HAND_TOKENS = {"left", "links", "l"}
_RIGHT_HAND_TOKENS = {"right", "rechts", "r"}


def thread_taper(params: Dict[str, object]) -> Tuple[float, bool, bool]:
    """G76-Taper eines Gewinde-Steps wie in `gcode_thread`: (E, Einlauf-Taper, Auslauf-Taper). Gewinde-Vorlauf/
    -Auslauf setzen E und L (beide: L3, nur Vorlauf: L1, nur Auslauf: L2). rs274-belegt: der Taper liegt innerhalb
    der programmierten Gewindelaenge."""
    e_val = float(params.get("e", 0.0) or 0.0)
    l_val = int(float(params.get("l", 0) or 0))
    lead_in = float(params.get("lead_in", 0.0) or 0.0)
    lead_out = float(params.get("lead_out", 0.0) or 0.0)
    if lead_in > 0.0 or lead_out > 0.0:
        e_val = lead_in or lead_out
        l_val = 3 if lead_in > 0.0 and lead_out > 0.0 else (1 if lead_in > 0.0 else 2)
    return e_val, e_val > 0.0 and l_val in (1, 3), e_val > 0.0 and l_val in (2, 3)


def is_left_hand(value: object, default: bool = False) -> bool:
    """Analog zu is_internal_side(), aber fuer die Gewinderichtung
    (thread_hand: 'right'/'left' seit der ID-only-Umstellung statt 0/1)."""
    if value is None:
        return default
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _LEFT_HAND_TOKENS:
            return True
        if token in _RIGHT_HAND_TOKENS:
            return False
        try:
            return int(float(token)) == 1
        except (TypeError, ValueError):
            return default
    try:
        return int(float(value)) == 1
    except (TypeError, ValueError):
        return default


def resolve_enum_index(value: object, mapping: Dict[str, int], default: int = 0) -> int:
    """Loest einen Enum-Parameter zu seinem legacy-numerischen Index auf.

    Combos wie ``face_mode`` (rough/finish/rough_finish) oder ``parting_mode``
    (rough/finish) liefern seit der ID-only-Umstellung String-IDs ueber
    ``currentData()`` statt des frueheren numerischen Combo-Index. Bestehende
    Generatorlogik vergleicht weiterhin gegen den Index (0/1/2); diese Funktion
    versteht beide Formen, damit alte Zahlenwerte (Tests, Altdaten) und neue
    String-IDs gleichermassen korrekt aufgeloest werden.
    """
    if isinstance(value, str):
        token = value.strip().lower()
        if token in mapping:
            return mapping[token]
        try:
            return int(float(token))
        except (TypeError, ValueError):
            return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


# Bezug der inkrementellen Rueckzugsebenen (Programmkopf). Z bezieht sich bei
# Innen- UND Aussenbearbeitung auf ZA (vordere, zugaengliche Seite) - nie auf
# ZI, das beim Innenbohren am Futter liegt.
RETRACT_PLANE_REFERENCE = {"xra": "xa", "xri": "xi", "zra": "za", "zri": "za"}


def resolve_retract_plane(settings: Dict[str, object] | None, key: str, *,
                          missing_reference: float | None = None) -> float | None:
    """XRA/XRI/ZRA/ZRI als geometrische Rueckzugsebene (einzige
    Aufloesung fuer Anfahrt, Abspanen, Rueckzuege, Pruefungen und Vorschau):
    absolut der eingetragene Wert, inkrementell Bezug + Wert (XA, XI bzw. ZA;
    X im Durchmesser wie eingetragen, vorzeichenbehaftet). Nie relativ zur
    jeweils aktuellen Werkzeugposition. Fehlt der Bezug, gilt
    `missing_reference` (None: keine Ebene)."""
    settings = settings or {}
    value = float_or_none(settings.get(key))
    if value is None:
        return None
    if bool(settings.get(f"{key}_absolute", False)):
        return value
    reference = float_or_none(settings.get(RETRACT_PLANE_REFERENCE[key]))
    if reference is None:
        reference = missing_reference
    return None if reference is None else reference + value


def resolve_internal_safe_x(settings: Dict[str, object]) -> float | None:
    return resolve_retract_plane(settings, "xri")


def validate_internal_x_limit(settings: Dict[str, object], x_values: List[object], *, op_label: str) -> float:
    safe_x = resolve_internal_safe_x(settings)
    if safe_x is None or safe_x <= 0.0:
        raise ValueError(f"{op_label} erfordert ein gueltiges XRI im Programmkopf.")
    numeric_values: List[float] = []
    for value in x_values:
        numeric_values.append(finite_float(value, op_label))
    if not numeric_values:
        return safe_x
    min_x = min(numeric_values)
    if min_x < safe_x - 1e-9:
        raise ValueError(
            f"XRI={safe_x:.3f} ist fuer {op_label} unplausibel. "
            f"Der kleinste angeforderte X-Wert waere {min_x:.3f}; XRI ist eine harte Sicherheitsgrenze und darf nicht unterschritten werden."
        )
    return safe_x


def validate_internal_material_clearance(
    settings: Dict[str, object], safe_x: float, z_values: List[float], *, op_label: str
) -> None:
    """Sicherstellen, dass die axiale Eilgangebene (XRI) nachweislich in
    bereits offenem Material liegt - nicht nur innerhalb der Fertigkontur
    (siehe `validate_internal_x_limit`), sondern auch innerhalb dessen, was
    laut Programmkopf (XI, vorgebohrtes/Rohr-Rohteil) oder einer
    vorangehenden Bohren-Operation tatsaechlich schon frei ist. XI deckt die
    gesamte Werkstuecklaenge ab; eine Bohrung nur bis zu ihrer Tiefe.
    Blockiert nur bei nachgewiesenem Widerspruch zu bekannten Werten - bei
    fehlender Angabe (weder XI noch vorangehende Bohrung) bleibt dies
    bewusst fehlerfrei, dafuer existiert die separate Reihenfolge-Warnung in
    `checks.py::validate_program_setup`."""
    xi = float_or_none(settings.get("xi"))
    drilled_diameter = float_or_none(settings.get("_last_drill_diameter"))
    drilled_depth = float_or_none(settings.get("_last_drill_depth"))
    deepest_z = min(z_values) if z_values else None

    if xi is not None and xi > 1e-9 and safe_x <= xi + 1e-6:
        return  # XI deckt die gesamte Werkstuecklaenge ab.

    # Materialstand: alle erfassten Bohrungen (mit Spitze) und
    # vorherigen Innen-Schnitte - nicht nur die letzte Bohrung. Weist er XRI
    # ueber den ganzen Z-Bereich als frei nach (z. B. Stufenbohrung: tiefer
    # kleiner Bohrer, danach groesserer flacher), ist die Ebene frei; sonst
    # gilt die bisherige Bohrungsregel mit ihrer Meldung.
    if z_values and (settings.get("_roughed_material") or {}):
        from .gcode_roughing import proven_internal_rough_start_x
        proven = proven_internal_rough_start_x(settings, (min(z_values), max(z_values)), max(xi or 0.0, 0.0))
        if safe_x <= proven + 1e-6:
            return
        # Spanend ausdrehen: besteht ueber den ganzen Z-Bereich
        # eine nachgewiesene Oeffnung (z. B. Bohrung mit Spitzenkegel, im Kegel
        # enger als XRI), entfernt die Innenbearbeitung den Rest spanend - die
        # Baender beginnen an dieser Oeffnung. Eilgaenge laufen nur durch
        # Freies (Rueckzug im eigenen Schnittkanal, Anfahrt auf XRI nur bis zur
        # freien Tiefe; geprueft von `internal_motion_through_material`).
        # Ohne Oeffnung (Vollmaterial hinter einer zu kurzen Bohrung) gilt
        # weiter die Bohrungsregel unten.
        if proven > 1e-6:
            return

    if drilled_diameter is not None and drilled_diameter > 1e-9 and safe_x <= drilled_diameter + 1e-6:
        # Bohrtiefe = Spitze: bei Ø safe_x ist die Bohrung nur bis
        # zur Kegelflaeche der Spitze frei - zwischen Spitzenansatz (voller Ø)
        # und Spitze linear.
        full_depth = float_or_none(settings.get("_last_drill_full_depth"))
        if drilled_depth is not None and full_depth is not None and full_depth > drilled_depth:
            drilled_depth = drilled_depth + (full_depth - drilled_depth) * min(1.0, max(0.0, safe_x / drilled_diameter))
        if drilled_depth is None or deepest_z is None or deepest_z >= drilled_depth - 1e-6:
            return
        raise ValueError(
            f"{op_label}: XRI={safe_x:.3f} ist nur bis Z{drilled_depth:.3f} (Bohrtiefe) "
            f"nachweislich frei, die Bearbeitung erreicht aber Z{deepest_z:.3f}. Bohrung "
            "vertiefen oder Z-Bereich der Operation pruefen."
        )

    have_xi = xi is not None and xi > 1e-9
    have_drill = drilled_diameter is not None and drilled_diameter > 1e-9
    if have_xi or have_drill:
        known = xi if have_xi else drilled_diameter
        source = "das im Programmkopf gesetzte XI" if have_xi else "die vorangehende Bohrung"
        raise ValueError(
            f"{op_label}: XRI={safe_x:.3f} ist groesser als der durch {source} "
            f"nachgewiesene offene Innendurchmesser (Ø{known:.3f}). Die axiale "
            "Eilgangebene waere nicht nachweislich frei von Material."
        )
    # Weder XI noch eine vorangehende Bohrung bekannt - keine gesicherte
    # Aussage moeglich, bewusst kein Fehler.


class LocalizedValueError(ValueError):
    """Generator-Ablehnung mit `.lng`-Schluessel statt sichtbarem Text
    (ID-only). `str()` ist nur technisch (Schluessel + Werte) fuer
    Logs/Tests; die Anzeige uebersetzt `ui_messages.format_user_error()`."""

    def __init__(self, key: str, **params: object):
        self.key = key
        self.params = {name: (f"{value:.3f}" if isinstance(value, float) else value) for name, value in params.items()}
        # weitere Zeilen unter der Meldung als (Schluessel, Werte) - ebenfalls ID-only, z. B. geprueft Vorschlaege
        self.extra_lines: List[Tuple[str, Dict[str, object]]] = []
        super().__init__(key + " " + " ".join(f"{name}={value}" for name, value in sorted(self.params.items())))


def localized_cause(exc: BaseException | None) -> "LocalizedValueError | None":
    seen = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, LocalizedValueError):
            return exc
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return None


def require_tool(params: Dict[str, object], op_label: str) -> int:
    tool_num = get_tool_number(params)
    if tool_num <= 0:
        raise ValueError(f"Fehler in Operation {op_label}: Werkzeug fehlt/ungueltig (tool). Bitte im Handler/UI nachtragen.")
    return tool_num


def is_monotonic_z_decreasing(path: List[Point]) -> bool:
    if len(path) < 2:
        return True
    return all(z1 >= z2 for (_, z1), (_, z2) in zip(path, path[1:]))


def is_monotonic_z_increasing(path: List[Point]) -> bool:
    if len(path) < 2:
        return True
    return all(z1 <= z2 for (_, z1), (_, z2) in zip(path, path[1:]))


def is_monotonic_z(path: List[Point]) -> bool:
    """Wie is_monotonic_x(): eine Kontur ist G71-tauglich (parallel_z), wenn
    Z durchgehend faellt ODER durchgehend steigt - nicht nur fallend. Innen-
    konturen werden haeufig vom tiefsten Punkt zur Bohrungsoeffnung definiert
    (Z steigt monoton), was geometrisch genauso gueltig ist wie die bei
    Aussenkonturen uebliche Richtung (Z faellt monoton). Fehlte bisher als
    Gegenstueck zu is_monotonic_z_decreasing() und verwarf dadurch sonst
    zyklustaugliche Innenkonturen faelschlich als "nicht G71-tauglich"."""
    return is_monotonic_z_decreasing(path) or is_monotonic_z_increasing(path)


def is_monotonic_x_decreasing(path: List[Point]) -> bool:
    if len(path) < 2:
        return True
    return all(x1 >= x2 for (x1, _), (x2, _) in zip(path, path[1:]))


def is_monotonic_x_increasing(path: List[Point]) -> bool:
    if len(path) < 2:
        return True
    return all(x1 <= x2 for (x1, _), (x2, _) in zip(path, path[1:]))


def is_monotonic_x(path: List[Point]) -> bool:
    return is_monotonic_x_decreasing(path) or is_monotonic_x_increasing(path)


def primitives_to_points(primitives: List[Dict[str, object]]) -> List[Point]:
    points = []
    for pr in primitives:
        if pr.get("type") in ("line", "arc"):
            p1 = pr.get("p1")
            p2 = pr.get("p2")
            if p1 and p2:
                points.append(tuple(p1))
                points.append(tuple(p2))
    return points


REQUIRED_KEYS = {
    OpType.FACE: ["depth_max", "feed", "spindle", "tool"],
    OpType.CONTOUR: [],
    OpType.TURN: ["feed", "safe_z", "tool"],
    OpType.BORE: ["feed", "safe_z", "tool"],
    OpType.THREAD: ["pitch", "length", "major_diameter", "spindle", "tool"],
    OpType.GROOVE: ["feed", "safe_z", "tool"],
    OpType.DRILL: ["feed", "safe_z", "tool"],
    OpType.KEYWAY: ["depth_per_pass"],
    OpType.ABSPANEN: ["depth_per_pass", "feed", "tool"],
}


# Symbole ohne Zerlegung in Grundbuchstabe + Akzent; Zeichen, die hier nicht stehen und sich nicht zerlegen lassen,
# werden weiterhin zu "?" (sichtbar statt verschwunden).
_ASCII_SYMBOLS = {
    "\u00bf": "", "\u00a1": "",                       # umgekehrtes Frage- bzw. Ausrufezeichen (spanisch)
    "\u2013": "-", "\u2014": "-", "\u2212": "-",     # Gedankenstriche, Minus
    "\u2026": "...", "\u00d7": "x", "\u00b1": "+/-",
    "\u00b5": "u", "\u00b7": ".", "\u00ba": "o", "\u00aa": "a",
    "\u00ab": '"', "\u00bb": '"', "\u201c": '"', "\u201d": '"', "\u201e": '"',
    "\u2018": "'", "\u2019": "'",
    "\u2264": "<=", "\u2265": ">=", "\u2248": "~", "\u0394": "delta", "\u00f1": "n", "\u00d1": "N",
}


WORK_COORDINATE_SYSTEMS = ("G54", "G55", "G56", "G57", "G58", "G59", "G59.1", "G59.2", "G59.3")


def work_coordinate_system(settings: Dict[str, object] | None) -> str:
    """Das im Programmkopf gewaehlte Werkstueckkoordinatensystem (`npv`, G54..G59.3). Leer oder fehlend = G54 (bisheriges
    Verhalten); ein anderer Wert ist ein Fehler statt stillschweigend G54."""
    raw = str((settings or {}).get("npv") or "").strip().upper()
    if not raw:
        return "G54"
    if raw not in WORK_COORDINATE_SYSTEMS:
        raise LocalizedValueError("message.program.wcs_invalid", value=raw)
    return raw


def sanitize_gcode_text(text: str) -> str:
    translit = {
        "ä": "ae",
        "Ä": "Ae",
        "ö": "oe",
        "Ö": "Oe",
        "ü": "ue",
        "Ü": "Ue",
        "ß": "ss",
        # Ohne diesen Eintrag griff der generische ASCII-Fallback unten
        # (encode("ascii", "replace")), der JEDES nicht-ASCII-Zeichen durch
        # ein bedeutungsloses "?" ersetzt - z. B. wurde ein gespeicherter
        # Planen-Kommentar "Z 0.0->0.0" (Pfeil) im G-Code zu "Z 0.0?0.0".
        "→": "->",
        # Durchmesserzeichen (Meldungen zu Hinterschnitten): wie
        # die uebrigen G-Code-Kommentare "D" statt "?".
        "Ø": "D",
        "ø": "D",
        # Meldungstexte mit Winkeln stehen als bestaetigte Werkzeugwarnung im Programmkopf
        "°": " deg",
    }
    for src, repl in translit.items():
        text = text.replace(src, repl)
    try:
        text.encode("ascii")
        return text
    except UnicodeEncodeError:
        pass
    # Kontrollierte Transliteration statt "?" - Akzente (spanisch, franzoesisch, ...) verlieren nur den Akzent
    # (Zustand -> Zustand, "Ranura de alivio" bleibt lesbar), Satzzeichen und Symbole bekommen ASCII-Entsprechungen.
    for src, repl in _ASCII_SYMBOLS.items():
        text = text.replace(src, repl)
    decomposed = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return text.encode("ascii", "replace").decode("ascii")


def sanitize_comment_text(text: object) -> str:
    raw = str(text or "")
    raw = raw.replace("(", " ").replace(")", " ")
    raw = " ".join(raw.split())
    return sanitize_gcode_text(raw)


@functools.lru_cache(maxsize=None)
def _gcode_translation_catalog(lang: str) -> Dict[str, str]:
    """Minimalistischer, Qt-freier `.lng`-Parser fuer Werkstattkommentare.

    Bewusst UNABHAENGIG von `translations.TranslationStore`: die haengt ueber
    `ui_registry.py` an `qtpy`, und der Generator darf keine Qt-Abhaengigkeit
    bekommen (der Generator ist von Qt getrennt - ein
    `import gcode_utils` wuerde sonst alle
    Generator-Aufrufe ohne PyQt5 zum Absturz bringen). Liest dieselben
    `languages/*.lng`-Dateien wie die UI, mit einem eigenen trivialen Parser.
    """
    path = _GCODE_LANGUAGES_DIR / f"{lang}.lng"
    catalog: Dict[str, str] = {}
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError:
        return catalog
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key:
            catalog[key] = value.strip()
    return catalog


def gcode_comment(key: str, lang: str | None, **kwargs: object) -> str:
    """Sprachabhaengiger Werkstatt-Kommentartext fuer den erzeugten
    G-Code, aus denselben `.lng`-Dateien wie die UI-Texte. Das Ergebnis wird
    wie bestehende Kommentare auf LinuxCNC-sichere ASCII-Zeichen
    normalisiert (`sanitize_gcode_text`). Fehlt `lang` (z. B. Generatortests/
    Referenzregeneration ohne UI-Kontext), wird die bisherige feste Sprache
    "de" verwendet, damit bestehende Aufrufer unveraendert bleiben."""
    catalog = _gcode_translation_catalog(lang or _GCODE_DEFAULT_LANGUAGE)
    text = catalog.get(key, key)
    if kwargs:
        text = text.format(**kwargs)
    return sanitize_gcode_text(text)


def emit_coolant(lines: List[str], mode: object) -> None:
    if isinstance(mode, str):
        m = mode.strip().lower()
        if m in ("mist", "m7"):
            lines.append("M7")
            return
        if m in ("flood", "m8", "on", "ein"):
            lines.append("M8")
            return
        if m in ("off", "aus", "m9", "0"):
            lines.append("M9")
            return
    if isinstance(mode, bool):
        lines.append("M8" if mode else "M9")
        return
    if isinstance(mode, (int, float)):
        # Manche Operationen (Drill/Groove/Thread) reichen params["coolant"]
        # unveraendert durch, ohne vorher wie FACE (opt_bool()) nach bool zu
        # wandeln. Ein gespeicherter Zahlenwert 1.0 traf dadurch weder den
        # str- noch den bool-Zweig und fiel stillschweigend auf M9 (AUS)
        # zurueck - obwohl 1.0 "an" bedeuten sollte (Innen-
        # Einstich/-Gewinde und Bohren mit coolant=1.0 bliebe sonst ohne Kuehlung).
        lines.append("M8" if float(mode) != 0.0 else "M9")
        return
    lines.append("M9")


def float_or_none(value: object | None) -> float | None:
    if value in (None, ""):
        return None
    return finite_float(value)


def clean_path(path: List[Point]) -> List[Point]:
    if not path:
        return path
    cleaned = [path[0]]
    for p in path[1:]:
        if p != cleaned[-1]:
            cleaned.append(p)
    return cleaned


__all__ = [
    "Point",
    "REQUIRED_KEYS",
    "clean_path",
    "emit_coolant",
    "float_or_none",
    "get_param_float",
    "get_param_int",
    "gcode_comment",
    "get_tool_number",
    "is_monotonic_x",
    "is_monotonic_x_decreasing",
    "is_monotonic_x_increasing",
    "is_monotonic_z",
    "is_monotonic_z_decreasing",
    "is_monotonic_z_increasing",
    "is_internal_side",
    "is_left_hand",
    "primitives_to_points",
    "resolve_enum_index",
    "require",
    "require_positive",
    "require_tool",
    "resolve_internal_safe_x",
    "validate_internal_x_limit",
    "sanitize_comment_text",
    "sanitize_gcode_text",
]
