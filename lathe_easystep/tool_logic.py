from __future__ import annotations

import math
import os
import re

from qtpy import QtCore, QtGui

from .gcode_utils import is_internal_side
from .tool_pictogram import GEOMETRY_INCONSISTENT, GEOMETRY_WEDGE, build_tool_pictogram, build_pictogram_shapes, classify_family
from .tool_visuals import ToolVisualProvider, ToolVisualRequest
from .translations import TRANSLATIONS


def tool_combo_label(_handler, tool, max_comment: int = 32) -> str:
    comment = (tool.comment or "").strip() or "kein Kommentar"
    if len(comment) > max_comment:
        comment = comment[: max_comment - 1].rstrip() + "…"
    diameter = f"{tool.d:.2f}".rstrip("0").rstrip(".")
    diameter = diameter if diameter else "0"
    return f"T{tool.t:02d} – {comment} ({diameter} mm)"


def operation_side_hint(_handler, op):
    params = op.params or {}
    if op.op_type == _handler.OpType.FACE:
        raw = params.get("finish_direction", 0)
        if isinstance(raw, str):
            idx = 1 if raw.strip().lower() == "inside_out" else 0
        else:
            try:
                idx = int(float(raw))
            except Exception:
                idx = 0
        return "outside" if idx == 0 else "inside"
    if op.op_type == _handler.OpType.GROOVE:
        try:
            idx = int(float(params.get("lage", 0)))
        except Exception:
            idx = 0
        if idx == 0:
            return "outside"
        if idx == 1:
            return "inside"
    if op.op_type == _handler.OpType.ABSPANEN:
        return "inside" if is_internal_side(params.get("side", 0)) else "outside"
    if op.op_type == _handler.OpType.THREAD:
        return "inside" if is_internal_side(params.get("orientation", 0)) else "outside"
    return None


def tool_comment_side_hint(_handler, comment: str):
    if not comment:
        return None
    normalized = re.sub(r"[^a-z0-9]+", " ", comment.lower())
    words = normalized.split()
    inside_words = {"innen", "inside", "inner", "id"}
    outside_words = {"außen", "aussen", "outside", "outer", "od"}
    if any(word in inside_words for word in words):
        return "inside"
    if any(word in outside_words for word in words):
        return "outside"
    return None


def tool_orientation_mismatch(handler, op):
    hint = handler._operation_side_hint(op)
    if not hint:
        return None
    try:
        tool_num = int(float(op.params.get("tool", 0)))
    except Exception:
        tool_num = 0
    if tool_num <= 0:
        return None
    tool = handler._tool_table.tools.get(tool_num)
    if not tool:
        return None
    comment_hint = handler._tool_comment_side_hint(tool.comment)
    if comment_hint and comment_hint != hint:
        detail = tool.comment or tool.iso_code or ""
        if detail:
            detail = f" ({detail})"
        return f"Tool T{tool.toolno:02d} scheint für {comment_hint} zu sein, die Operation wirkt aber wie {hint}{detail}."
    return None


def collect_tool_orientation_warnings(handler):
    warnings = []
    for idx, op in enumerate(handler.model.operations):
        message = handler._tool_orientation_mismatch(op)
        if message:
            warnings.append(f"Schritt {idx+1}: {message}")
    return warnings


def radius_warning_details(handler):
    """Gibt strukturierte Warnungen zurueck (Schluessel + Parameter, keine
    fertigen Saetze) - dieselbe Darstellung wie checks.py::CheckWarning,
    uebersetzt erst an der Darstellungsgrenze via checks.py::format_warning()
    (ID-only-Vollaudit 2026-09-21)."""
    details = []
    for idx, op in enumerate(handler.model.operations):
        if op.op_type != handler.OpType.ABSPANEN:
            continue
        tool_value = op.params.get("tool")
        try:
            tool_num = int(float(tool_value)) if tool_value is not None else 0
        except Exception:
            tool_num = 0
        if tool_num <= 0:
            continue
        tool = handler._tool_table.tools.get(tool_num)
        radius = tool.radius_mm if tool else 0.0
        if radius <= 0.0:
            comment = tool.comment if tool and tool.comment else ""
            details.append({
                "key": "warning.tool_radius_unknown",
                "params": {"idx": idx + 1, "tool_num": tool_num, "comment": comment},
            })
    return details


def build_program_filepath(_handler, name_raw):
    base = (name_raw or "").strip() or "conv_lathe"
    base = base.replace(" ", "_")
    base = re.sub(r"[^A-Za-z0-9_\-]", "", base) or "conv_lathe"
    filename = base if base.lower().endswith(".ngc") else f"{base}.ngc"
    return os.path.expanduser(os.path.join("~/linuxcnc/nc_files", filename))


def infer_insert_shape_key(handler, tool) -> str:
    iso = (tool.iso_code or "").upper().strip()
    if iso and iso[0] in handler._INSERT_SHAPE_KEYS:
        return iso[0]
    comment = (tool.comment or "").upper()
    if not comment:
        return ""
    token_pattern = re.compile(r"\b([A-Z][A-Z0-9]{2,})\b")
    for match in token_pattern.finditer(comment):
        token = match.group(1)
        if token and token[0] in handler._INSERT_SHAPE_KEYS:
            return token[0]
    return ""


def infer_insert_profile(handler, tool):
    comment = (tool.comment or "")
    text = comment.upper()
    shape_key = handler._infer_insert_shape_key(tool)
    family = "turning"
    handed = "neutral"
    groove_width_mm = 0.0
    if classify_family(comment, "turning") == "holder":
        family = "holder"
        shape_key = ""
    elif classify_family(comment, "turning") in ("drill", "tcap"):
        family = "drill"
        shape_key = ""
    elif re.search(r"\b(E|I)R\d+\b", text) or "GEWINDE" in text or "AG60" in text or "MMT" in text:
        family = "thread"
        if re.search(r"\bIR\d+\b", text) or "INNEN" in text:
            handed = "internal"
        elif re.search(r"\bER\d+\b", text) or "AUSSEN" in text or "AUßEN" in text:
            handed = "external"
        if not shape_key:
            shape_key = "V"
    elif re.search(r"\b(MGMN|MRMN)\d+\b", text) or "EINSTECH" in text or "ABSTECH" in text:
        family = "groove"
        if "INNEN" in text:
            handed = "internal"
        elif "AUSSEN" in text or "AUßEN" in text:
            handed = "external"
        # LES-032: dieselbe, jetzt gemeinsame Quelle wie die Pruefung in
        # checks.py (Tool.insert_width_mm, tools.py) statt einer zweiten,
        # unabhaengigen Regex-Kopie hier.
        groove_width_mm = tool.insert_width_mm or 0.0
        if not shape_key:
            shape_key = "S"
    elif "ER" in text and ("AUFNAHME" in text or "COLLET" in text or "SPAN" in text):
        family = "holder"
        handed = "neutral"
        if not shape_key:
            shape_key = ""
    return {"shape_key": shape_key, "family": family, "handed": handed, "groove_width_mm": groove_width_mm}


def build_insert_geometry(handler, shape_key, insert_size, family="turning", handed="neutral", groove_width_mm=0.0):
    key = (shape_key or "").upper().strip()
    if family in ("holder", "drill"):
        drill_len = insert_size * 1.6
        drill_half = insert_size * 0.12
        poly = QtGui.QPolygonF([QtCore.QPointF(drill_len, 0.0), QtCore.QPointF(-insert_size * 0.2, drill_half), QtCore.QPointF(-insert_size * 0.2, -drill_half)])
        return poly, 0.0
    if family == "thread":
        tip_angle = 60.0
        tip_x = insert_size * 0.95
        rear_x = insert_size * 0.55
        half_h = (tip_x + rear_x) * math.tan(math.radians(tip_angle) * 0.5)
        half_h = min(half_h, insert_size * 0.95)
        poly = QtGui.QPolygonF([QtCore.QPointF(tip_x, 0.0), QtCore.QPointF(-rear_x, half_h), QtCore.QPointF(-rear_x, -half_h)])
        return poly, 0.0
    if family == "groove":
        blade_h = max(insert_size * 0.16, min(insert_size * 0.55, insert_size * (groove_width_mm / 3.0) * 0.5)) if groove_width_mm > 0 else insert_size * 0.28
        blade_tip = insert_size * 0.95
        blade_back = insert_size * 0.9
        direction = -1.0 if handed == "internal" else 1.0
        poly = QtGui.QPolygonF([
            QtCore.QPointF(direction * blade_tip, -blade_h),
            QtCore.QPointF(-direction * blade_back, -blade_h),
            QtCore.QPointF(-direction * blade_back, blade_h),
            QtCore.QPointF(direction * blade_tip, blade_h),
        ])
        return poly, 0.0
    if key == "R":
        return None, insert_size * 0.56
    if key in ("C", "D", "V", "S"):
        angle_map = {"C": 80.0, "D": 55.0, "V": 35.0, "S": 90.0}
        corner_angle = angle_map[key]
        half_h = insert_size * 0.52
        tan_half = math.tan(math.radians(corner_angle) * 0.5) or 1e-6
        half_w = min(insert_size * 1.55, half_h / tan_half)
        poly = QtGui.QPolygonF([QtCore.QPointF(half_w, 0.0), QtCore.QPointF(0.0, half_h), QtCore.QPointF(-half_w, 0.0), QtCore.QPointF(0.0, -half_h)])
        return poly, 0.0
    if key in ("T", "W"):
        tip_angle = 60.0 if key == "T" else 80.0
        tip_x = insert_size * 0.9
        rear_x = insert_size * 0.55
        height = (tip_x + rear_x) * math.tan(math.radians(tip_angle) * 0.5)
        height = min(height, insert_size * 0.95)
        poly = QtGui.QPolygonF([QtCore.QPointF(tip_x, 0.0), QtCore.QPointF(-rear_x, height), QtCore.QPointF(-rear_x, -height)])
        return poly, 0.0
    return handler._build_insert_geometry("C", insert_size)


def _front_tool_view() -> bool:
    """Reine Anzeigeoption: Frontwerkzeug-Ansicht (+X nach unten) statt der
    Standard-Rueckwerkzeugansicht (+X oben). Aendert nur die Spiegelung der
    Zeichnung, nie Werkzeugdaten oder NC-Ausgabe."""
    try:
        return bool(QtCore.QSettings().value("LatheEasyStep/ToolPreviewFrontToolView", False, type=bool))
    except Exception:
        return False


def tool_orientation_angle(_handler, orientation):
    if orientation is None:
        return 0.0
    angle_map = {0: 0.0, 1: 225.0, 2: 225.0, 3: 135.0, 4: 180.0, 5: 225.0, 6: 270.0, 7: 315.0, 8: 225.0, 9: 315.0}
    angle = angle_map.get(int(orientation), 0.0)
    try:
        settings = QtCore.QSettings()
        offset = float(settings.value("LatheEasyStep/ToolPreviewOrientationOffsetDeg", 0.0))
        mirrored = bool(settings.value("LatheEasyStep/ToolPreviewOrientationMirror", False, type=bool))
        angle = -angle if mirrored else angle
        angle += offset
    except Exception:
        pass
    return angle


def tool_holder_angle(handler, orientation, family, handed):
    base = 0.0 if family in ("holder", "drill", "drilling") else handler._tool_orientation_angle(orientation)
    orthogonal = (0.0, 90.0, 180.0, 270.0)
    snapped = min(orthogonal, key=lambda candidate: abs(((base - candidate + 180.0) % 360.0) - 180.0))
    if handed == "internal" and snapped in (0.0, 180.0):
        snapped = 180.0 if snapped == 0.0 else 0.0
    return snapped


def compute_tool_preview_layout(handler, tool):
    """Reine Geometrieberechnung fuer render_tool_preview() - keine
    QPainter-Aufrufe, keine Seiteneffekte. LES-044: erster konkreter
    Umbau "Darstellungselement austauschbar, Geometrie von Zeichen-
    aufruf getrennt". Gibt alle fuer die Darstellung noetigen Werte als
    Dict zurueck; render_tool_preview() liest sie nur noch aus."""
    size = 140
    center_x = size / 2
    center_y = size / 2 - 6
    margin = 12
    profile = handler._infer_insert_profile(tool)
    shape_key = profile.get("shape_key", "")
    family = profile.get("family", "turning")
    handed = profile.get("handed", "neutral")
    groove_width_mm = profile.get("groove_width_mm", 0.0)
    visual_span = float(tool.d) if tool.d and tool.d >= 1.0 else (6.0 if family in ("turning", "thread", "groove") else 8.0 if family == "holder" else 4.0)
    tool_span = max(visual_span, 1.0)
    scale = max((size - margin * 2) / max(tool_span * 2.1, 1.0), 0.5)
    scale = min(scale, 12.0)
    insert_size = max(2.0, min(tool_span * 0.65, 5.5))
    polygon, circle_radius = handler._build_insert_geometry(shape_key, insert_size, family, handed, groove_width_mm)
    insert_angle = handler._tool_orientation_angle(tool.orientation)
    holder_angle = handler._tool_holder_angle(tool.orientation, family, handed)
    shank_on_positive_x = handed == "internal"
    if family == "holder":
        shank_rect = QtCore.QRectF(-insert_size * 2.1, -insert_size * 0.42, insert_size * 4.2, insert_size * 0.84)
    elif shank_on_positive_x:
        shank_rect = QtCore.QRectF(insert_size * 0.6, -insert_size * 0.28, insert_size * 1.4, insert_size * 0.56)
    else:
        shank_rect = QtCore.QRectF(-insert_size * 2.0, -insert_size * 0.28, insert_size * 1.4, insert_size * 0.56)
    nose_pt = None
    nose_radius = None
    if tool.radius_mm and tool.radius_mm > 0:
        nose_radius = max(tool.radius_mm, insert_size * 0.06)
        nose_radius = min(nose_radius, insert_size * 0.24)
        if polygon is not None and len(polygon) > 0:
            nose_pt = min((polygon[i] for i in range(len(polygon))), key=lambda p: p.x()) if handed == "internal" else max((polygon[i] for i in range(len(polygon))), key=lambda p: p.x())
        else:
            tip_x = -circle_radius if handed == "internal" else circle_radius
            nose_pt = QtCore.QPointF(tip_x, 0.0)
    info_text = f"T{tool.t:02d}"
    if tool.iso_code:
        info_text += f" · {tool.iso_code}"
    orientation_text = f"Q{tool.orientation}" if tool.orientation is not None else None
    return {
        "size": size,
        "center_x": center_x,
        "center_y": center_y,
        "margin": margin,
        "family": family,
        "handed": handed,
        "scale": scale,
        "insert_size": insert_size,
        "polygon": polygon,
        "circle_radius": circle_radius,
        "insert_angle": insert_angle,
        "holder_angle": holder_angle,
        "shank_rect": shank_rect,
        "nose_pt": nose_pt,
        "nose_radius": nose_radius,
        "info_text": info_text,
        "orientation_text": orientation_text,
        "pictogram": build_tool_pictogram(tool, profile),
        "front_view": _front_tool_view(),
        # Darstellungsmasstab des I/J-Keils (px je Zeicheneinheit, Keil ~10 Einheiten).
        "scale_px": (size - margin * 2) / 16.0,
    }


def resolve_tool_visual(handler, tool):
    """Resolve an optional external visual without storing it on ``Tool``."""
    profile = handler._infer_insert_profile(tool)
    request = ToolVisualRequest(
        family=profile.get("family", "turning"),
        handed=profile.get("handed", "neutral"),
        shape_key=profile.get("shape_key", ""),
        iso_code=tool.iso_code or "",
    )
    provider = getattr(handler, "_tool_visual_provider", None)
    if not isinstance(provider, ToolVisualProvider):
        provider = ToolVisualProvider()
    return provider.resolve(request)


def _render_resource_pixmap(path, size: int):
    source = QtGui.QPixmap(str(path))
    if source.isNull():
        return None
    target = QtGui.QPixmap(size, size)
    target.fill(QtGui.QColor("#f4f7fb"))
    scaled = source.scaled(
        size, size, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation
    )
    painter = QtGui.QPainter(target)
    painter.drawPixmap((size - scaled.width()) // 2, (size - scaled.height()) // 2, scaled)
    painter.end()
    return target


def render_tool_preview(handler, tool):
    layout = handler._compute_tool_preview_layout(tool)
    size = layout["size"]
    visual = resolve_tool_visual(handler, tool)
    diagnostic = visual.diagnostic
    if visual.uses_resource:
        pixmap = _render_resource_pixmap(visual.resource_path, size)
        if pixmap is not None:
            return pixmap
        diagnostic = (
            f"Tool visual '{visual.matched_key}': resource cannot be decoded; "
            "using procedural fallback."
        )
    if diagnostic:
        logger = getattr(handler, "_log", None)
        if callable(logger):
            logger(f"[LatheEasyStep] {diagnostic}", level="warning")
    center_x = layout["center_x"]
    center_y = layout["center_y"]
    margin = layout["margin"]
    pixmap = QtGui.QPixmap(size, size)
    pixmap.fill(QtGui.QColor("#f4f7fb"))
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    axis_pen = QtGui.QPen(QtGui.QColor("#63707c"))
    axis_pen.setWidth(1)
    painter.setPen(axis_pen)
    painter.drawLine(QtCore.QLineF(float(margin), float(center_y), float(size - margin), float(center_y)))
    painter.drawLine(QtCore.QLineF(float(center_x), float(margin), float(center_x), float(size - margin)))
    painter.setFont(_preview_font(14))
    painter.drawText(QtCore.QPointF(float(size - margin + 4), float(center_y - 2)), "Z")
    x_label_y = size - margin - 24 if layout.get("front_view") else margin + 26
    painter.drawText(QtCore.QPointF(float(center_x + 3), float(x_label_y)), "X")
    picto = layout["pictogram"]
    _draw_shapes_pictogram(painter, picto, layout)
    painter.setFont(_preview_font(14))
    painter.setPen(QtGui.QColor("#1c1e26"))
    painter.drawText(margin, 15, painter.fontMetrics().elidedText(_pictogram_caption(handler, picto), QtCore.Qt.ElideRight, size - margin * 2))
    painter.setFont(_preview_font(13))
    note, warning = _pictogram_note(handler, picto)
    painter.setPen(QtGui.QColor("#b45309" if warning else "#4b5563"))
    painter.drawText(margin, size - 3, painter.fontMetrics().elidedText(note, QtCore.Qt.ElideRight, size - margin * 2))
    painter.setFont(_preview_font(14))
    painter.setPen(QtGui.QColor("#1c1e26"))
    painter.drawText(margin, size - margin - 5, painter.fontMetrics().elidedText(layout["info_text"], QtCore.Qt.ElideRight, size - margin * 2 - 30))
    if layout["orientation_text"] is not None:
        painter.drawText(size - margin - 32, size - margin - 5, layout["orientation_text"])
    if picto.wedge is not None:
        parts = [f"I{picto.front_angle:g}", f"J{picto.back_angle:g}"]
        if picto.nose_radius_mm:
            parts.append(f"R{picto.nose_radius_mm:g}")
        painter.setFont(_preview_font(12))
        painter.drawText(margin, 29, painter.fontMetrics().elidedText(" ".join(parts), QtCore.Qt.ElideRight, size - margin * 2))
    if diagnostic:
        painter.setPen(QtGui.QPen(QtGui.QColor("#7c2d12"), 1))
        painter.setBrush(QtGui.QColor("#fb923c"))
        painter.drawEllipse(QtCore.QPointF(float(size - 13), 13.0), 9.0, 9.0)
        painter.drawText(QtCore.QRectF(float(size - 18), 5.0, 10.0, 16.0), QtCore.Qt.AlignCenter, "!")
    painter.end()
    return pixmap


def _preview_font(pixels):
    font = QtGui.QFont("Arial")
    font.setPixelSize(pixels)
    return font


def _view_painter(painter, layout, points_mm, scale_cap=6.0, fit_w=104.0, fit_h=64.0):
    """Abbildung mm -> Bild: Zeichnung (Platte + Halter) zentriert, Massstab
    mm-treu und nur bei grossen Zeichnungen verkleinert, damit nichts
    abgeschnitten wird. Gibt (mm-Punkt -> Bildpunkt relativ zum Mittelpunkt, Massstab)."""
    xs = [p[0] for p in points_mm]
    ys = [p[1] for p in points_mm]
    w, h = max(max(xs) - min(xs), 1e-6), max(max(ys) - min(ys), 1e-6)
    scale = min(scale_cap, fit_w / w, fit_h / h)
    cx, cy = (max(xs) + min(xs)) / 2.0, (max(ys) + min(ys)) / 2.0
    ysign = 1.0 if layout.get("front_view") else -1.0
    return (lambda p: QtCore.QPointF((p[0] - cx) * scale, ysign * (p[1] - cy) * scale)), scale


def _draw_shapes_pictogram(painter, picto, layout):
    """Halter (schematisch, gestrichelt, achsparallel), vollstaendige Platte
    (Umriss immer sichtbar, gestrichelt bei Nennmassen) und wirksame
    Schneidkanten laut I (rot) / J (blau) darueber."""
    shapes = build_pictogram_shapes(picto)
    pts = list(shapes["plate"] or [])
    if shapes["circle"] is not None:
        (ccx, ccy), cr = shapes["circle"]
        pts += [(ccx - cr, ccy - cr), (ccx + cr, ccy + cr)]
    pts += list(shapes["fan"] or [])
    for x0, y0, x1, y1 in shapes["holder"]:
        pts += [(x0, y0), (x1, y1)]
    for x0, y0, x1, y1 in shapes["lines"]:
        pts += [(x0, y0), (x1, y1)]
    pts.append((0.0, 0.0))
    to_img, scale = _view_painter(painter, layout, pts)
    painter.save()
    painter.translate(layout["center_x"], layout["center_y"])
    if shapes["holder_solid"]:  # Gewindewerkzeuge: Halter/Kopf deutlich sichtbar
        painter.setPen(QtGui.QPen(QtGui.QColor("#4b5563"), 1))
        painter.setBrush(QtGui.QColor("#aeb6c1"))
    else:
        painter.setPen(QtGui.QPen(QtGui.QColor("#6b7280"), 1, QtCore.Qt.DashLine))
        painter.setBrush(QtGui.QColor(209, 213, 219, 110))
    if shapes["holder_polys"]:  # Kopf mit Abschraegung
        for poly in shapes["holder_polys"]:
            painter.drawPolygon(QtGui.QPolygonF([to_img(p) for p in poly]))
    else:
        for x0, y0, x1, y1 in shapes["holder"]:
            painter.drawPolygon(QtGui.QPolygonF([to_img(p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]))
    if shapes["pockets"]:  # Plattentasche: dunkler Rand um die Platte, nur im Kopf
        clip = QtGui.QPainterPath()
        if shapes["holder_polys"]:
            for poly in shapes["holder_polys"]:
                clip.addPolygon(QtGui.QPolygonF([to_img(p) for p in poly]))
        else:
            for x0, y0, x1, y1 in shapes["holder"]:
                clip.addPolygon(QtGui.QPolygonF([to_img(p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]))
        painter.save()
        painter.setClipPath(clip)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor("#5b6472"))
        for poly in shapes["pockets"]:
            painter.drawPolygon(QtGui.QPolygonF([to_img(p) for p in poly]))
        painter.restore()
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(QtGui.QColor("#f4f7fb"))
    for x0, y0, x1, y1 in shapes["cutouts"]:
        painter.drawPolygon(QtGui.QPolygonF([to_img(p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]))
    painter.setPen(QtGui.QPen(QtGui.QColor("#6b7280"), 1))
    for x0, y0, x1, y1 in shapes["lines"]:
        painter.drawLine(QtCore.QLineF(to_img((x0, y0)), to_img((x1, y1))))
    if shapes["fan"]:  # Orientierungssektor (Q) bzw. Keil zwischen den wirksamen Kanten (I/J): keine Platte
        painter.setPen(QtGui.QPen(QtGui.QColor("#64748b"), 1, QtCore.Qt.DashLine))
        painter.setBrush(QtGui.QColor(148, 163, 184, 70))
        painter.drawPolygon(QtGui.QPolygonF([to_img(p) for p in shapes["fan"]]))
    dashed = shapes["nominal"] or shapes["pose_assumed"]
    pen = QtGui.QPen(QtGui.QColor("#2c3e50"), 1, QtCore.Qt.DashLine if dashed else QtCore.Qt.SolidLine)
    painter.setPen(pen)
    painter.setBrush(QtGui.QColor(231, 111, 81, 235 if shapes["holder_solid"] else (200 if not dashed else 130)))
    if shapes["circle"] is not None:
        painter.drawEllipse(to_img((ccx, ccy)), cr * scale, cr * scale)
    elif shapes["plate"]:
        painter.drawPolygon(QtGui.QPolygonF([to_img(p) for p in shapes["plate"]]))
    painter.setPen(QtGui.QPen(QtGui.QColor("#6b7280"), 1))
    for x0, y0, x1, y1 in shapes["grooves"]:  # vereinfachte Spanformrille
        painter.drawLine(QtCore.QLineF(to_img((x0, y0)), to_img((x1, y1))))
    for angle, length, _name in shapes["edges"]:
        color = "#b91c1c" if _name == "I" else "#1d4ed8"
        painter.setPen(QtGui.QPen(QtGui.QColor(color), 2))
        end = (math.cos(math.radians(angle)) * length, math.sin(math.radians(angle)) * length)
        painter.drawLine(QtCore.QLineF(to_img((0.0, 0.0)), to_img(end)))
    painter.setPen(QtGui.QPen(QtGui.QColor("#b91c1c"), 2))
    for x0, y0, x1, y1 in shapes["edge_segments"]:
        painter.drawLine(QtCore.QLineF(to_img((x0, y0)), to_img((x1, y1))))
    painter.setPen(QtGui.QPen(QtGui.QColor("#1f2937"), 1))
    painter.setBrush(QtGui.QColor("#374151"))
    for sx, sy, sr in shapes["screws"]:
        painter.drawEllipse(to_img((sx, sy)), max(sr * scale, 2.0), max(sr * scale, 2.0))
    if shapes["tip"] is not None:  # Bezugspunkt: wirksame Schneidenspitze (LinuxCNC-Steuerpunkt)
        tip = to_img(shapes["tip"])
        painter.setPen(QtGui.QPen(QtGui.QColor("#111827"), 1))
        painter.setBrush(QtGui.QColor("#fde047"))
        painter.drawEllipse(tip, 2.6, 2.6)
        painter.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(tip.x() - 5, tip.y()), QtCore.QPointF(tip.x() + 5, tip.y())]))
        painter.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(tip.x(), tip.y() - 5), QtCore.QPointF(tip.x(), tip.y() + 5)]))
    painter.restore()


def _draw_wedge_pictogram(painter, picto, layout):
    """Kompatibilitaetsname (Tests): gleiche Zeichenroutine fuer alle Modi."""
    _draw_shapes_pictogram(painter, picto, layout)


def _pictogram_text(handler, key: str, default: str) -> str:
    lang = handler._current_language_code() if hasattr(handler, "_current_language_code") else "de"
    text = TRANSLATIONS.tr(key, lang)
    return default if text == key else text


def _pictogram_caption(handler, picto) -> str:
    cls = _pictogram_text(handler, f"runtime.tool.preview.class.{picto.family}", picto.family)
    if picto.side in ("internal", "external"):
        cls += " " + _pictogram_text(handler, f"runtime.tool.preview.side.{picto.side}", picto.side)
    return cls


_ISSUE_PRIORITY = ("class_holder", "side_holder", "side_words", "multiple_inserts", "multiple_holders",
                   "holder_insert_shape", "holder_insert_size", "holder_insert_family", "holder_width",
                   "radius", "angle")
_ISSUE_NOTES = {
    "class_holder": ("class_holder", "Klasse ≠ Halter"),
    "side_holder": ("side_holder", "Seite ≠ Halter"),
    "side_words": ("side_words", "Innen + Außen"),
    "multiple_inserts": ("multiple_inserts", "Mehrere Platten"),
    "multiple_holders": ("multiple_holders", "Mehrere Halter"),
    "holder_insert_shape": ("holder_insert_shape", "Halter ≠ Form"),
    "holder_insert_size": ("holder_insert_size", "Halter ≠ Größe"),
    "holder_insert_family": ("holder_insert_family", "Halter ≠ Familie"),
    "holder_width": ("holder_width", "Halter ≠ Breite"),
    "radius": ("radius_conflict", "R-Widerspruch"),
    "angle": ("angle_conflict", "I/J weicht von Platte ab"),
}


def _pictogram_note(handler, picto):
    """(Text, ist_Warnung) fuer die Hinweiszeile im Piktogramm. Widersprueche
    zuerst, regulaere Rueckfaelle (unvollstaendige Bezeichnung) nur neutral."""
    kinds = [issue.kind for issue in picto.issues]
    if "tcap_xcmt" in picto.notes and not kinds:
        return _pictogram_text(handler, "runtime.tool.preview.note.tcap_name", "Name ≠ XCMT"), True
    for kind in _ISSUE_PRIORITY:
        if kind in kinds:
            key, default = _ISSUE_NOTES[kind]
            text = _pictogram_text(handler, f"runtime.tool.preview.note.{key}", default)
            return (text + f" (+{len(kinds) - 1})" if len(kinds) > 1 else text), True
    if picto.geometry == GEOMETRY_INCONSISTENT:
        return _pictogram_text(handler, "runtime.tool.preview.note.ij_mismatch", "I/J passen nicht zu Q"), True
    if picto.insert is not None and picto.insert.special:
        return _pictogram_text(handler, "runtime.tool.preview.note.special", "Sonderplatte"), False
    if picto.render_mode == "holder":
        return _pictogram_text(handler, "runtime.tool.preview.note.no_edge", "keine Schneide"), False
    if picto.render_mode == "tcap":
        return _pictogram_text(handler, "runtime.tool.preview.note.tcap", "XCMT schematisch"), False
    if picto.render_mode == "thread":
        return _pictogram_text(handler, "runtime.tool.preview.note.thread", "Platte schematisch"), False
    if picto.render_mode == "groove_internal":
        if picto.groove_width_mm:
            return _pictogram_text(handler, "runtime.tool.preview.note.holder_schematic", "Halter schematisch"), False
        return _pictogram_text(handler, "runtime.tool.preview.note.width_unknown", "Breite unbekannt"), False
    if "insert_unsupported" in picto.notes:
        return _pictogram_text(handler, "runtime.tool.preview.note.insert_unsupported", "Plattencode unbekannt"), False
    if picto.pose_assumed:
        return _pictogram_text(handler, "runtime.tool.preview.note.pose_from_q", "Lage aus Q"), False
    if picto.holder is not None and not picto.holder.decoded:
        return _pictogram_text(handler, "runtime.tool.preview.note.holder_unknown", "Halter unbekannt"), False
    if picto.render_mode == "plate":
        if picto.insert is not None and not picto.insert.complete:
            return _pictogram_text(handler, "runtime.tool.preview.note.insert_partial", "Größe nominal"), False
        return _pictogram_text(handler, "runtime.tool.preview.note.holder_schematic", "Halter schematisch"), False
    if picto.render_mode == "groove":
        return _pictogram_text(handler, "runtime.tool.preview.note.groove_nominal", "Länge nominal"), False
    if picto.render_mode == "wedge":
        return _pictogram_text(handler, "runtime.tool.preview.note.wedge_only", "nur I/J bekannt"), False
    if picto.render_mode == "base":
        if picto.center_deg is None:
            return _pictogram_text(handler, "runtime.tool.preview.note.q_missing", "Q fehlt: nur Spitze"), False
        return _pictogram_text(handler, "runtime.tool.preview.note.base_q", "nur Q bekannt"), False
    return _pictogram_text(handler, "runtime.tool.preview.note.unknown", "Geometrie unbekannt"), False


def _issue_tooltip(handler, issue) -> str:
    parts = issue.detail.split("|")
    tt = lambda key, default: _pictogram_text(handler, f"runtime.tool.preview.tip.{key}", default)  # noqa: E731
    if issue.kind == "radius":
        return tt("radius_conflict",
                  "Eckenradius laut Bezeichnung {plate:g} mm, Werkzeugtabelle D{d:g} mm = R {table:g} mm. "
                  "Die Werkzeugtabelle bleibt maßgeblich, es wird nichts geändert.",
                  ).format(plate=issue.designation_value, table=issue.table_value, d=issue.table_value * 2.0)
    if issue.kind == "angle":
        return tt("angle_conflict",
                  "Plattenwinkel laut Bezeichnung {plate:g}°, Kantenwinkel I/J der Tabelle {table:g}°. "
                  "Die Werkzeugtabelle bleibt maßgeblich, es wird nichts geändert.",
                  ).format(plate=issue.designation_value, table=issue.table_value)
    if issue.kind == "multiple_inserts":
        return tt("multiple_inserts", "Der Kommentar nennt mehrere Plattencodes ({codes}); gezeichnet wird der erste.").format(codes=issue.detail)
    if issue.kind == "multiple_holders":
        return tt("multiple_holders", "Der Kommentar nennt mehrere Haltercodes ({codes}); ausgewertet wird der erste.").format(codes=issue.detail)
    if issue.kind == "holder_insert_shape":
        return tt("holder_insert_shape", "Halter {holder} verlangt Plattenform {hs}, der Plattencode {insert} hat Form {ins}.").format(
            holder=parts[0], hs=parts[1], insert=parts[2], ins=parts[3])
    if issue.kind == "holder_insert_size":
        return tt("holder_insert_size", "Halter {holder} ist für Plattengröße {hs:g} codiert, Plattencode {insert} hat Größe {ins:g}.").format(
            holder=parts[0], insert=parts[1], hs=issue.table_value, ins=issue.designation_value)
    if issue.kind == "holder_insert_family":
        return tt("holder_insert_family", "Halter {holder} gehört zur Plattenfamilie {hf}, der Kommentar nennt {insert}.").format(
            holder=parts[0], hf=parts[1], insert=parts[2])
    if issue.kind == "holder_width":
        return tt("holder_width", "Halter {holder} ist für Nutbreite {hw:g} mm codiert, der Plattencode nennt {iw:g} mm.").format(
            holder=issue.detail, hw=issue.table_value, iw=issue.designation_value)
    if issue.kind == "class_holder":
        return tt("class_holder", "Werkzeugklasse „{cls}“ passt nicht zum Haltertyp {holder}.").format(cls=parts[0], holder=parts[1])
    if issue.kind == "side_holder":
        return tt("side_holder", "Der Kommentar nennt „{side}“, der Haltercode {holder} bedeutet das Gegenteil; gezeichnet wird nach dem Haltercode.").format(
            side=parts[0], holder=parts[1])
    if issue.kind == "side_words":
        return tt("side_words", "Der Kommentar nennt sowohl Innen- als auch Außenbearbeitung; die Seite ist nicht eindeutig.")
    return issue.kind


def _holder_tooltip(handler, holder) -> str:
    tt = lambda key, default: _pictogram_text(handler, f"runtime.tool.preview.tip.{key}", default)  # noqa: E731
    if not holder.decoded:
        return tt("holder_unknown", "Haltercode {code}: nicht unterstützt, Halter nur schematisch.").format(code=holder.code)
    bits = []
    if holder.side:
        bits.append(tt("holder_internal", "Innenhalter") if holder.side == "internal" else tt("holder_external", "Außenhalter"))
    if holder.tool_class == "groove":
        bits.append(tt("holder_groove", "Einstechhalter"))
    if holder.insert_shape:
        bits.append(tt("holder_shape", "Plattenform {s}").format(s=holder.insert_shape))
    if holder.insert_family:
        bits.append(tt("holder_family", "Plattenfamilie {f}").format(f=holder.insert_family))
    if holder.clamping:
        bits.append(holder.clamping)
    if holder.approach_deg is not None:
        bits.append(tt("holder_approach", "Einstellwinkel {a:g}° ({k})").format(
            a=holder.approach_deg, k=tt("holder_offset", "gekröpft") if holder.offset else tt("holder_straight", "gerade")))
    if holder.clearance_deg is not None:
        bits.append(tt("holder_clearance", "Plattenfreiwinkel {c:g}°").format(c=holder.clearance_deg))
    if holder.hand:
        bits.append({"R": "rechts", "L": "links", "N": "neutral"}[holder.hand])
    if holder.shank_height_mm and holder.shank_width_mm:
        bits.append(tt("holder_shank_rect", "Schaft {h:g}×{b:g} mm").format(h=holder.shank_height_mm, b=holder.shank_width_mm))
    if holder.shank_dia_mm:
        bits.append(tt("holder_shank_round", "Schaft Ø{d:g} mm").format(d=holder.shank_dia_mm))
    if holder.length_mm:
        bits.append(tt("holder_length", "Länge {l:g} mm").format(l=holder.length_mm))
    if holder.size_code is not None:
        bits.append(tt("holder_size", "Plattengröße {s:02d}").format(s=holder.size_code))
    if holder.groove_width_mm:
        bits.append(tt("holder_groove_width", "Nutbreite {w:g} mm").format(w=holder.groove_width_mm))
    return f"{holder.code}: " + ", ".join(bits) + ("" if not holder.partial else " " + tt("holder_partial", "(Code nur teilweise gedeutet)"))


def tool_preview_tooltip(handler, tool) -> str:
    """Ausfuehrlicher Text fuer den Tooltip des Vorschaufelds: bekannte
    Plattendaten und Widersprueche mit beiden Werten samt Einheit. Reine
    Anzeige - die Werkzeugtabelle bleibt massgeblich."""
    picto = build_tool_pictogram(tool, handler._infer_insert_profile(tool))
    lines = [_pictogram_caption(handler, picto)]
    ins = picto.insert
    if ins is not None:
        if ins.complete:
            parts = [f"{ins.code}: {ins.shape}"]
            if ins.nose_angle:
                parts.append(f"{ins.nose_angle:g}°")
            if ins.side_mm:
                parts.append(f"{_pictogram_text(handler, 'runtime.tool.preview.tip.edge', 'Kante')} {ins.side_mm:.2f} mm")
            if ins.corner_radius_mm:
                parts.append(f"R {ins.corner_radius_mm:g} mm")
            lines.append(", ".join(parts))
        else:
            lines.append(_pictogram_text(handler, "runtime.tool.preview.tip.partial",
                                         "Bezeichnung {code} unvollständig: nur die Form ist bekannt, Größe und Radius nicht.").format(code=ins.code))
    if ins is not None and ins.complete and (ins.clearance_deg is not None or ins.thickness_mm):
        extra = []
        if ins.clearance_deg is not None:
            extra.append(_pictogram_text(handler, "runtime.tool.preview.tip.clearance", "Freiwinkel {c:g}°").format(c=ins.clearance_deg))
        if ins.thickness_mm:
            extra.append(_pictogram_text(handler, "runtime.tool.preview.tip.thickness", "Dicke {t:g} mm").format(t=ins.thickness_mm))
        lines.append(", ".join(extra))
    if picto.holder is not None:
        lines.append(_holder_tooltip(handler, picto.holder))
    for issue in picto.issues:
        lines.append(_issue_tooltip(handler, issue))
    if "insert_unsupported" in picto.notes:
        lines.append(_pictogram_text(handler, "runtime.tool.preview.tip.insert_unsupported",
                                     "Plattencode {codes}: Form nicht unterstützt, keine Plattenform gezeichnet.").format(
            codes=", ".join(picto.unsupported_codes)))
    if picto.pose_assumed:
        lines.append(_pictogram_text(handler, "runtime.tool.preview.tip.pose_from_q",
                                     "I/J fehlen oder sind unbrauchbar: Plattenlage nur aus Q als Standardlage angenommen."))
    if picto.render_mode == "wedge":
        lines.append(_pictogram_text(handler, "runtime.tool.preview.tip.wedge_only",
                                     "Keine Plattenbezeichnung: gezeigt sind nur die wirksamen Schneidenrichtungen I/J."))
    if picto.render_mode == "base":
        lines.append(_pictogram_text(
            handler, "runtime.tool.preview.tip.base_q",
            "Nur Q bekannt: Orientierungssektor und Mittellinie; Plattenform und Werkzeugtyp sind daraus nicht ableitbar."
            if picto.center_deg is not None else "Q fehlt oder ist ungültig: nur der Werkzeugbezugspunkt wird gezeigt."))
    if "tcap_xcmt" in picto.notes:
        lines.append(_pictogram_text(
            handler, "runtime.tool.preview.tip.tcap_xcmt",
            "T-CAP-Datenblatt: Platte XCMT (83,5°), Kommentar nennt {code}. Die Werkzeugtabelle wird nicht geändert.",
        ).format(code=picto.insert.code if picto.insert else "?"))
    if picto.tcap:
        lines.append(_pictogram_text(
            handler, "runtime.tool.preview.tip.tcap_size",
            "T-CAP laut Datenblatt: Bohrdurchmesser {phi:g} mm, Schaft {d:g} mm; Kopflänge (2,25D/3,25D) und R/L offen.",
        ).format(phi=picto.tcap[0], d=picto.tcap[1]))
    if picto.render_mode == "groove_internal" and picto.holder is not None:
        ht = picto.holder.type
        lines.append(_pictogram_text(
            handler, "runtime.tool.preview.tip.groove_holder",
            "Halter {code}, Plattenfamilie {family}: Schaft Ø{d:g} mm, max. Stechtiefe {depth:g} mm; Plattenbreite unbekannt.",
        ).format(code=picto.holder.code, family=(ht.insert_family if ht else picto.insert_family or "?"),
                 d=(ht.shank_mm if ht else 0.0), depth=(ht.max_groove_depth_mm or 0.0 if ht else 0.0)))
    if picto.render_mode == "thread" and picto.thread_profile_deg:
        lines.append(_pictogram_text(
            handler, "runtime.tool.preview.tip.thread_profile",
            "Gewindeprofil {angle:g}°; Plattenkörper schematisch (keine Herstellerzeichnung).",
        ).format(angle=picto.thread_profile_deg))
    lines.append(_pictogram_text(handler, "runtime.tool.preview.tip.schematic",
                                 "Halter nur schematisch; keine Kollisions- oder Eignungsaussage."))
    return "\n".join(lines)
