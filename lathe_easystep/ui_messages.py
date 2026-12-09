from __future__ import annotations

import re

from .gcode_utils import localized_cause
from .model import OpType
from .translations import TRANSLATIONS
from .ui_helpers import current_language as _lang, tab_label as _tab

OP_FIELDS = {
    OpType.FACE: {
        "depth_max", "feed", "spindle", "tool", "safe_z", "mode",
        "start_x", "start_z", "end_x", "end_z", "finish_allow_z", "retract", "edge_size",
    },
    OpType.THREAD: {
        "pitch", "length", "major_diameter", "spindle", "tool", "safe_z", "thread_start_z",
    },
    OpType.GROOVE: {"feed", "safe_z", "tool", "width", "depth"},
    OpType.DRILL: {"feed", "safe_z", "tool", "depth", "dwell", "peck_depth"},
    OpType.KEYWAY: {"depth_per_pass", "tool", "feed"},
    OpType.RELIEF: {"major_diameter", "pitch", "face_z", "bore_diameter"},
    OpType.ABSPANEN: {"depth_per_pass", "tool", "undercut_tool"},
}


def _field(handler, key: str) -> str:
    return TRANSLATIONS.tr(f"field.{key}", _lang(handler))


def _field_allowed_for_tab(op_type: str | None, field_key: str | None) -> bool:
    if op_type is None or field_key is None:
        return False
    op_type = _normalize_op_type(op_type)
    return field_key in OP_FIELDS.get(op_type, set())


def _normalize_op_type(op_type: str | None) -> str | None:
    if not isinstance(op_type, str):
        return op_type
    lookup = {
        "PROGRAM_HEADER": OpType.PROGRAM_HEADER,
        "FACE": OpType.FACE,
        "CONTOUR": OpType.CONTOUR,
        "ABSPANEN": OpType.ABSPANEN,
        "THREAD": OpType.THREAD,
        "GROOVE": OpType.GROOVE,
        "DRILL": OpType.DRILL,
        "KEYWAY": OpType.KEYWAY,
        "RELIEF": OpType.RELIEF,
    }
    return lookup.get(op_type.strip().upper(), op_type)


def parse_error_location(exc: Exception) -> dict:
    """Zerlegt eine generatorseitige ValueError-Meldung (Qt-frei, testbar) in
    Step-Nummer, Operationstyp, Feldname und den restlichen Detailtext, damit
    sowohl die Nachrichtenformatierung als auch die UI-Navigation ('zum
    betroffenen Step/Feld springen') dieselbe Analyse verwenden."""
    text = str(exc or "").strip()
    op_match = re.search(r"Operation\s+(\d+)\s+\(([^)]+)\):\s*(.*)", text)
    op_type = None
    op_number = None
    detail = text
    if op_match:
        op_number = int(op_match.group(1))
        op_type = op_match.group(2)
        detail = op_match.group(3).strip()
    field_match = re.search(r"'([A-Za-z0-9_]+)'", detail)
    field_key = field_match.group(1) if field_match else None
    return {"op_number": op_number, "op_type": op_type, "field_key": field_key, "detail": detail}


def _resolve_tokens(params, lang):
    """20E: Parameterwerte der Form `@katalogschluessel` (Maschinenbefunde) in der Anzeigesprache aufloesen."""
    return {key: (TRANSLATIONS.tr(value[1:], lang).replace("{step}", str(params.get("step", "")))
                  if isinstance(value, str) and value.startswith("@") else value)
            for key, value in params.items()}


def format_user_error(handler, exc: Exception, *, fallback_title: str = "") -> str:
    lang = _lang(handler)
    location = parse_error_location(exc)
    op_type = location["op_type"]
    op_number = location["op_number"]
    detail = location["detail"]
    field_key = location["field_key"]
    tab = _tab(handler, op_type)
    localized = localized_cause(exc)
    if localized is not None:
        detail = TRANSLATIONS.tr(localized.key, lang).format(**_resolve_tokens(localized.params, lang))
        for extra_key, extra_params in getattr(localized, "extra_lines", ()) or ():
            detail += "\n- " + TRANSLATIONS.tr(extra_key, lang).format(**_resolve_tokens(extra_params, lang))
        if op_number:
            return TRANSLATIONS.tr("message.step_error", lang).format(step=op_number, tab=tab, detail=detail)
        return TRANSLATIONS.tr("message.generic_error", lang).format(detail=detail)
    field = _field(handler, field_key) if _field_allowed_for_tab(op_type, field_key) else ""

    if "Pflicht-Parameter fehlt" in detail or "Missing parameter" in detail:
        key = "message.required_field_missing_named" if field else "message.required_field_missing"
        return TRANSLATIONS.tr(key, lang).format(tab=tab, field=field)
    if "Pflicht-Parameter ist leer" in detail or "Empty parameter" in detail:
        key = "message.required_field_empty_named" if field else "message.required_field_empty"
        return TRANSLATIONS.tr(key, lang).format(tab=tab, field=field)
    if "muss > 0 sein" in detail or "must be > 0" in detail:
        key = "message.value_gt_zero_named" if field else "message.value_invalid"
        return TRANSLATIONS.tr(key, lang).format(tab=tab, field=field)
    if "XT und ZT" in detail:
        return TRANSLATIONS.tr("message.xt_zt_required", lang)
    if "ZRA/ZRI" in detail:
        return TRANSLATIONS.tr("message.retract_plane_required", lang)
    if "tool wider than groove" in detail:
        return TRANSLATIONS.tr("message.tool_wider_than_groove", lang)
    if fallback_title:
        return f"{fallback_title}:\n{detail}"
    if op_number:
        return TRANSLATIONS.tr("message.step_error", lang).format(step=op_number, tab=tab, detail=detail)
    # ID-only-Vollaudit 2026-09-21: auch der letzte Fallback (kein bekanntes
    # Muster, kein fallback_title, kein op_number) darf nie rohen,
    # unuebersetzten Text zurueckgeben - der sichtbare Rahmen kommt aus
    # .lng, die technische Detailmeldung bleibt eingebettet.
    return TRANSLATIONS.tr("message.generic_error", lang).format(detail=detail)
