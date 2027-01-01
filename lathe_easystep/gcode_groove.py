from __future__ import annotations

import math
from typing import Callable, Dict, List

from .model import Operation
from .gcode_utils import LocalizedValueError, float_or_none, gcode_comment, get_param_float, get_param_int, validate_internal_x_limit
from .gcode_safety import _motion_state, _spindle_state, activate_pending_css, get_safe_position
from .numeric import finite_float, validate_finite_data
from .tool_geometry_gate import REASON_CONFLICT, gate_unverified


def groove_sub_definition() -> List[str]:
    return [
        "(=== GROOVE CYCLE LIBRARY ===)",
        "o200 sub",
        "  #<Wbase> = #1",
        "  #<mode>  = #2",
        "  #<C>     = #3",
        "  #<camp>  = #4",
        "  #<Fsw>   = #5",
        "  #<cn>    = #6",
        "  o201 if [#<camp> GT 0.0001 AND #<cn> GT 0]",
        "    #<i> = [0]",
        "    o202 while [#<i> LT #<cn>]",
        "      o203 if [#<mode> EQ 0]",
        "        G1 Z[#<C> + #<Wbase> + #<camp>] F[#<Fsw>]",
        "        G1 Z[#<C> + #<Wbase> - #<camp>] F[#<Fsw>]",
        "        G1 Z[#<C> + #<Wbase>]           F[#<Fsw>]",
        "      o203 else",
        "        G1 X[#<C> + #<Wbase> + #<camp>] F[#<Fsw>]",
        "        G1 X[#<C> + #<Wbase> - #<camp>] F[#<Fsw>]",
        "        G1 X[#<C> + #<Wbase>]           F[#<Fsw>]",
        "      o203 endif",
        "      #<i> = [#<i> + 1]",
        "    o202 endwhile",
        "  o201 endif",
        "o200 endsub",
        "",
        "o210 sub",
        "  #<Atgt>  = #1",
        "  #<mode>  = #2",
        "  #<C>     = #3",
        "  #<Astart> = #4",
        "  #<retr>  = #5",
        "  #<sgn>   = #6",
        "  #<Fpl>   = #7",
        "  #<stepW> = #8",
        "  #<omin>  = #9",
        "  #<omax>  = #10",
        "  #<camp>  = #11",
        "  #<Fsw>   = #12",
        "  #<cn>    = #13",
        "  #<Arap>  = #14",
        "",
        "  (Offset order: 0, +stepW, -stepW, +2stepW, -2stepW, ...)",
        "  #<k> = [0]",
        "  o211 while [1]",
        "    o212 if [#<k> EQ 0]",
        "      #<Woff> = [0]",
        "    o212 else",
        "      #<tmp>  = [#<k> + 1]",
        "      #<tmp>  = [#<tmp> / 2]",
        "      #<m>    = [FIX[#<tmp>]]",
        "      #<kmod> = [#<k> MOD 2]",
        "      o213 if [#<kmod> EQ 1]",
        "        #<Woff> = [#<m> * #<stepW>]",
        "      o213 else",
        "        #<Woff> = [0 - #<m> * #<stepW>]",
        "      o213 endif",
        "    o212 endif",
        "",
        "    #<omin_lim> = [#<omin> - 0.0001]",
        "    #<omax_lim> = [#<omax> + 0.0001]",
        "    o214 if [#<Woff> LT #<omin_lim>]",
        "      o211 break",
        "    o214 endif",
        "    o215 if [#<Woff> GT #<omax_lim>]",
        "      o211 break",
        "    o215 endif",
        "",
        "    o216 if [#<mode> EQ 0]",
        "      (radial: width axis Z, plunge axis X)",
        "      G0 X[#<Astart>] Z[#<C> + #<Woff>]",
        "      (rapid through the depth already cut in this column)",
        "      G0 X[#<Arap>]",
        "      G1 X[#<Atgt>] F[#<Fpl>]",
        "      o200 call [#<Woff>] [#<mode>] [#<C>] [#<camp>] [#<Fsw>] [#<cn>]",
        "      (retract towards start)",
        "      G1 X[#<Atgt> - #<sgn> * #<retr>] F[#<Fpl>]",
        "      G0 X[#<Astart>]",
        "    o216 else",
        "      (face: width axis X in diameter, plunge axis Z)",
        "      G0 Z[#<Astart>] X[#<C> + #<Woff>]",
        "      G0 Z[#<Arap>]",
        "      G1 Z[#<Atgt>] F[#<Fpl>]",
        "      o200 call [#<Woff>] [#<mode>] [#<C>] [#<camp>] [#<Fsw>] [#<cn>]",
        "      G1 Z[#<Atgt> - #<sgn> * #<retr>] F[#<Fpl>]",
        "      G0 Z[#<Astart>]",
        "    o216 endif",
        "",
        "    #<k> = [#<k> + 1]",
        "    o217 if [#<k> GT 200]",
        "      o211 break",
        "    o217 endif",
        "  o211 endwhile",
        "",
        "o210 endsub",
        "",
        "o220 sub",
        "",
        "  M70",
        "  G90",
        "  G18",
        "",
        "  #<mode>   = [FIX[#1]]",
        "  #<wtool>  = [ABS[#2]]",
        "  #<wnut>   = [ABS[#3]]",
        "  #<C>      = [#4]",
        "  #<Astart> = [#5]",
        "  #<Aend>   = [#6]",
        "  #<stepA>  = [ABS[#7]]",
        "  #<over>   = [ABS[#8]]",
        "  #<retr>   = [ABS[#9]]",
        "  #<Fpl>    = [ABS[#10]]",
        "  #<Fsw>    = [ABS[#11]]",
        "  #<fin>    = [ABS[#12]]",
        "  #<camp>   = [ABS[#13]]",
        "  #<cn>     = [ABS[#14]]",
        "  #<cn>     = [FIX[#<cn>]]",
        "",
        "  (Checks: ungueltige Parameter brechen den Zyklus sofort ab)",
        "  o221 if [#<wtool> LE 0]",
        "    (ABBRUCH: Werkzeugbreite <= 0)",
        "    M99",
        "  o221 endif",
        "  o222 if [#<wnut> LE 0]",
        "    (ABBRUCH: Nutbreite <= 0)",
        "    M99",
        "  o222 endif",
        "  o223 if [#<stepA> LE 0]",
        "    (ABBRUCH: Zustellung <= 0)",
        "    M99",
        "  o223 endif",
        "  o224 if [#<wtool> GT #<wnut> + 0.0001]",
        "    (ABBRUCH: Werkzeug breiter als Nut)",
        "    M99",
        "  o224 endif",
        "",
        "  (Width stepping)",
        "  #<stepW> = [#<wtool> - #<over>]",
        "  o225 if [#<stepW> GT 0.8 * #<wtool>]",
        "    #<stepW> = [0.8 * #<wtool>]",
        "  o225 endif",
        "  o226 if [#<stepW> LE 0.001]",
        "    (ABBRUCH: Ueberdeckung zu gross)",
        "    M99",
        "  o226 endif",
        "",
        "  #<extra> = [#<wnut> - #<wtool>]",
        "  #<omin>  = [0 - 0.5 * #<extra>]",
        "  #<omax>  = [0.5 * #<extra>]",
        "  o227 if [#<stepW> GT #<omax>]",
        "    #<stepW> = #<omax>",
        "  o227 endif",
        "  (Keine Breitenreserve: nur ein Einstich in der Mitte)",
        "  o234 if [#<stepW> LE 0.0001]",
        "    #<stepW> = [#<wtool>]",
        "  o234 endif",
        "",
        "  (Direction along plunge axis: from start to end)",
        "  #<sgn> = [1]",
        "  o232 if [#<Aend> LT #<Astart>]",
        "    #<sgn> = [0 - 1]",
        "  o232 endif",
        "",
        "  (Rough target with finish allowance)",
        "  #<Arough> = [#<Aend> - #<sgn> * #<fin>]",
        "",
        "  (Roughing passes up to Arough)",
        "  #<Acur> = [#<Astart>]",
        "  #<rcnt> = [0]",
        "  o228 if [#<sgn> * [#<Arough> - #<Astart>] GT 0]",
        "    o229 while [#<sgn> * [#<Acur> - #<Arough>] LT 0]",
        "      #<Anext> = [#<Acur> + #<sgn> * #<stepA>]",
        "      o230 if [#<sgn> * [#<Anext> - #<Arough>] GT 0]",
        "        #<Anext> = [#<Arough>]",
        "      o230 endif",
        "      (Rapid to just before the previous depth - every width column is already cut to Acur)",
        "      #<Arap> = [#<Astart>]",
        "      o235 if [#<retr> GT 0.0001 AND #<sgn> * [#<Acur> - #<sgn> * #<retr> - #<Astart>] GT 0]",
        "        #<Arap> = [#<Acur> - #<sgn> * #<retr>]",
        "      o235 endif",
        "      o210 call [#<Anext>] [#<mode>] [#<C>] [#<Astart>] [#<retr>] [#<sgn>] [#<Fpl>] [#<stepW>] [#<omin>] [#<omax>] [#<camp>] [#<Fsw>] [#<cn>] [#<Arap>]",
        "      #<Acur> = [#<Anext>]",
        "      #<rcnt> = [#<rcnt> + 1]",
        "      (Sicherheitsabbruch gegen Endlosschleife bei Nullbewegung)",
        "      o233 if [#<rcnt> GT 500]",
        "        o229 break",
        "      o233 endif",
        "    o229 endwhile",
        "  o228 endif",
        "",
        "  (Finish pass optional)",
        "  o231 if [#<fin> GT 0.0001]",
        "    #<Arap> = [#<Astart>]",
        "    o236 if [#<retr> GT 0.0001 AND #<sgn> * [#<Acur> - #<sgn> * #<retr> - #<Astart>] GT 0]",
        "      #<Arap> = [#<Acur> - #<sgn> * #<retr>]",
        "    o236 endif",
        "    o210 call [#<Aend>] [#<mode>] [#<C>] [#<Astart>] [#<retr>] [#<sgn>] [#<Fpl>] [#<stepW>] [#<omin>] [#<omax>] [#<camp>] [#<Fsw>] [#<cn>] [#<Arap>]",
        "  o231 endif",
        "",
        "  M72",
        "o220 endsub",
        "(=== END GROOVE CYCLE LIBRARY ===)",
    ]


def groove_center_from_ref(base: float, width: float, ref: int) -> float:
    if ref == 1:
        return base + (width / 2.0)
    if ref == 2:
        return base - (width / 2.0)
    return base


def generate_groove_gcode(
    op: Operation,
    settings: Dict[str, object] | None,
    *,
    require_tool: Callable[[Dict[str, object], str], int],
    get_tool_number: Callable[[Dict[str, object]], int],
    append_tool_and_spindle: Callable[[List[str], object | None, object | None, Dict[str, object] | None], None],
    emit_coolant: Callable[[List[str], object], None],
) -> List[str]:
    settings = settings or {}
    validate_finite_data(op.params, "GROOVE")
    validate_finite_data(settings, "Programmkopf")
    require_tool(op.params, "GROOVE")
    lines: List[str] = []
    p = op.params
    for aliases, label in (
        (("wnut", "W_nut", "width", "groove_width"), "Nutbreite"),
        (("wtool", "W_tool", "tool_width", "cutting_width", "groove_cutting_width"), "Werkzeugbreite"),
        (("depth",), "Tiefe"),
        (("stepA", "step_a", "depth_per_pass", "step"), "Zustellung"),
        (("overlap", "over"), "Ueberdeckung"),
        (("retract", "retr"), "Rueckzug"),
        (("F_plunge", "f_plunge", "plunge_feed", "feed"), "Eintauchvorschub"),
        (("F_sweep", "f_sweep", "sweep_feed"), "Seitvorschub"),
        (("finish", "fin"), "Aufmass"),
        (("chip_amp", "camp"), "Spanbruchamplitude"),
    ):
        explicit = get_param_float(p, list(aliases), None)
        if explicit is not None and explicit < 0.0:
            raise ValueError(f"GROOVE: {label} darf nicht negativ sein.")
    safe_z = finite_float(p.get("safe_z", 2.0), "GROOVE safe_z")
    lage = get_param_int(p, ["lage"], 0) or 0
    if lage == 3:
        # "Stirn - Gegenspindel (Z+)" stach auf der Hauptspindel von
        # der Stirnseite nach +Z in die Luft; die Gegenspindel ist nicht
        # umgesetzt - vor der Ausgabe ablehnen.
        raise LocalizedValueError("message.groove.subspindle_face_unsupported")

    mode = get_param_int(p, ["mode", "groove_mode"])
    if mode not in (0, 1):
        mode = 0 if lage in (0, 1) else 1

    wnut = get_param_float(p, ["wnut", "W_nut", "width", "groove_width"], 0.0) or 0.0
    use_tool_width = bool(p.get("use_tool_width", False))
    wtool = get_param_float(
        p,
        ["wtool", "W_tool", "tool_width", "cutting_width", "groove_cutting_width"],
        None,
    )
    if "use_tool_width" in p and not use_tool_width:
        # "Werkzeugbreite separat angeben" aus: das dann verborgene Feld
        # darf weder abbrechen noch die o220-Schrittbreite bestimmen
        wtool = None
    if use_tool_width and wtool is not None:
        if wtool < 0.0:
            raise ValueError("GROOVE: Werkzeugbreite darf nicht negativ sein.")
    manual_width = wtool is not None
    width_key = next((key for key in ("wtool", "W_tool", "tool_width", "cutting_width", "groove_cutting_width")
                      if p.get(key) not in (None, "")), None)
    if wtool is None:
        wtool = wnut
    wtool = finite_float(wtool, "GROOVE Werkzeugbreite")
    # Weicht die Plattenbreite der Werkzeugtabelle von der verwendeten Breite ab
    # (Nutbreite ohne "Werkzeugbreite separat angeben", sonst die eingetragene Werkzeugbreite), stiche eine breitere
    # Platte in die Nutflanken bzw. bliebe die Nut zu schmal - EINE Pruefung (frueher zusaetzlich eine Warnung der
    # Programmpruefung fuer die eingetragene Breite), bestaetigungspflichtige Werkzeugwarnung.
    tool_info = (settings.get("tools") or {}).get(get_tool_number(p))
    getter = getattr(tool_info, "get", None)
    insert_width = float_or_none(getter("insert_width_mm") if callable(getter)
                                 else getattr(tool_info, "insert_width_mm", None))
    if insert_width is not None and insert_width > 0.0 and abs(insert_width - wtool) > 0.05:
        # Nur die EINGETRAGENE Werkzeugbreite ist als Korrektur angeboten (Tabellenwert); die Nutbreite ist
        # Werkstueckgeometrie und wird nie aus dem Werkzeug vorgeschlagen
        gate_unverified(settings, "message.groove.tool_width_differs" if manual_width
                        else "message.groove.insert_width_differs", tool=get_tool_number(p),
                        skipped=("insert_width",), reason=REASON_CONFLICT, tool_info=tool_info,
                        correction=(width_key, insert_width) if manual_width and width_key else None,
                        insert_width=insert_width, width=wtool)

    # Abstich (Eingaben X0/Z0/X1/FR/SR/X2): Z ist die Kante des Fertigteils - die Stechbreite
    # liegt immer auf der Futterseite, die Fertiglaenge aendert sich nicht um
    # eine halbe Werkzeugbreite; das Ende ist ein Enddurchmesser.
    is_parting = str(p.get("process_type") or "").strip().lower() == "parting" and lage == 0 and mode == 0
    c_val = get_param_float(p, ["C", "c", "center"], None)
    ref = get_param_int(p, ["ref"], 0) or 0
    if is_parting:
        ref = 2
    if c_val is None:
        if mode == 0:
            c_val = groove_center_from_ref(finite_float(p.get("z", 0.0) or 0.0, "GROOVE z"), wnut, ref)
        else:
            # Stirneinstich: Breitenachse X ist Durchmesser - Flankenbezug um
            # die halbe RADIALE Nutbreite = wnut im Durchmesser.
            c_val = groove_center_from_ref(finite_float(p.get("diameter", 0.0) or 0.0, "GROOVE diameter"), 2.0 * wnut, ref)

    a_start = get_param_float(p, ["A_start", "Astart", "start"], None)
    if a_start is None:
        if mode == 0:
            a_start = finite_float(p.get("diameter", 0.0) or 0.0, "GROOVE diameter")
        else:
            a_start = finite_float(p.get("z", 0.0) or 0.0, "GROOVE z")

    a_end = get_param_float(p, ["A_end", "Aend", "end"], None)
    if a_end is None and is_parting and get_param_float(p, ["end_diameter"], None) is not None:
        a_end = finite_float(p.get("end_diameter"), "GROOVE end_diameter")
    if a_end is None:
        depth = finite_float(p.get("depth", 0.0) or 0.0, "GROOVE depth")
        if depth < 0.0:
            raise ValueError("GROOVE: Tiefe darf nicht negativ sein.")
        if mode == 0:
            dia_depth = 2.0 * depth
            if lage == 1:
                a_end = a_start + dia_depth
            else:
                a_end = a_start - dia_depth
        else:
            if lage == 3:
                a_end = a_start + depth
            else:
                a_end = a_start - depth

    step_a = get_param_float(p, ["stepA", "step_a", "depth_per_pass", "step"], 0.0) or 0.0
    if step_a <= 0.0:
        step_a = finite_float(p.get("depth", 0.0) or 0.0, "GROOVE depth")

    overlap = get_param_float(p, ["overlap", "over"], 0.0) or 0.0
    retr = get_param_float(p, ["retract", "retr"], 0.0) or 0.0
    f_plunge = get_param_float(p, ["F_plunge", "f_plunge", "plunge_feed", "feed"], 0.0) or 0.0
    f_sweep = get_param_float(p, ["F_sweep", "f_sweep", "sweep_feed"], f_plunge) or 0.0
    finish = get_param_float(p, ["finish", "fin"], 0.0) or 0.0
    chip_amp = get_param_float(p, ["chip_amp", "camp"], 0.0) or 0.0
    if min(wnut, wtool, step_a, overlap, retr, f_plunge, f_sweep, finish, chip_amp) < 0.0:
        raise ValueError("GROOVE: Breiten, Zustellung, Ueberdeckung, Rueckzug, Vorschuebe, Aufmass und Spanbruch duerfen nicht negativ sein.")
    chip_n = get_param_int(p, ["chip_n", "cn"], 0)
    if chip_n < 0:
        raise ValueError("GROOVE: Spanbruchanzahl darf nicht negativ sein.")

    if mode == 0:
        step_a *= 2.0
        retr *= 2.0
        finish *= 2.0

        if lage == 1 and not (a_end > a_start):
            raise ValueError("GROOVE innen: Aend muss groesser als Astart sein (ID + 2*Tiefe).")
        if lage != 1 and not (a_end < a_start):
            raise ValueError("GROOVE aussen: Aend muss kleiner als Astart sein (OD - 2*Tiefe).")
        if lage == 1:
            validate_internal_x_limit(settings, [a_start, a_end], op_label="Inneneinstich")
    else:
        # Beim
        # Stirneinstich ist die Breitenachse X ein Durchmesser. Werkzeug-/
        # Nutbreite, Ueberdeckung und Spanbruch-Amplitude sind Radialmasse
        # und muessen verdoppelt werden - sonst wurde die Ringnut mit einem
        # schmaleren Werkzeug zu schmal (4-mm-Nut mit 2-mm-Werkzeug: 3 mm).
        wtool *= 2.0
        wnut *= 2.0
        overlap *= 2.0
        chip_amp *= 2.0

    # Validate the values actually passed to o220, after diameter conversion
    # and three-decimal formatting. Positive inputs can otherwise become zero.
    wtool, wnut, step_a, overlap, f_plunge, f_sweep = (
        float(f"{value:.3f}") for value in
        (wtool, wnut, step_a, overlap, f_plunge, f_sweep)
    )
    if min(f_plunge, f_sweep) <= 0:
        raise ValueError("GROOVE: Vorschuebe muessen auch nach Ausgaberundung positiv sein.")

    # Diese Pruefungen verhindern degenerierte Zyklusparameter, die im o220-Zyklus
    # sonst zu einer Nullbewegung und damit zu einer Endlosschleife fuehren wuerden.
    if wtool <= 0.0:
        raise ValueError("GROOVE: Werkzeugbreite muss groesser als 0 sein.")
    if wnut <= 0.0:
        raise ValueError("GROOVE: Nutbreite muss groesser als 0 sein.")
    if step_a <= 0.0:
        raise ValueError("GROOVE: Zustellung pro Schnitt muss groesser als 0 sein.")
    if float(f"{a_start:.3f}") == float(f"{a_end:.3f}"):
        raise ValueError("GROOVE: Start und Ende fallen nach Ausgaberundung zusammen.")
    if wtool > wnut + 0.0001:
        raise ValueError("GROOVE: Werkzeug ist breiter als die Nut.")
    # der Spanbruch (o200) pendelt in jeder
    # Breitenspalte um +/- Amplitude quer zur Zustellung. An den aeusseren
    # Spalten liegt die Plattenkante bereits an der Nutflanke - das Pendeln
    # schnitt die Flanken bisher um die volle Amplitude nach (Nut 2 x
    # Amplitude zu breit, rs274). Der Zyklus bekommt deshalb die um 2 x
    # Amplitude verkleinerte Breite; die Pendelbewegung endet an der Flanke.
    wnut_cycle = wnut
    if chip_amp > 0.0 and chip_n > 0:
        wnut_cycle = float(f"{wnut - 2.0 * chip_amp:.3f}")
        if wtool > wnut_cycle + 0.0001:
            raise LocalizedValueError("message.groove.chip_break_exceeds_width",
                                      amplitude=chip_amp / (2.0 if mode == 1 else 1.0),
                                      width=wnut / (2.0 if mode == 1 else 1.0),
                                      tool_width=wtool / (2.0 if mode == 1 else 1.0))
    step_w = wtool - overlap
    if step_w > 0.8 * wtool:
        step_w = 0.8 * wtool
    if step_w <= 0.001:
        raise ValueError("GROOVE: Ueberdeckung ist im Verhaeltnis zur Werkzeugbreite zu gross.")

    # Sicherheitsabstand SC (Programmkopf): so nah darf das Werkzeug im
    # Eilgang an das Werkstueck. o210 faehrt jede Breitenspalte im Eilgang
    # auf Astart und versetzt dort seitlich - bisher genau auf dem
    # Ausgangsdurchmesser X0 (bzw. der Stirnflaeche Z0), also ohne Abstand.
    # Jetzt beginnt der Zyklus SC vor X0/Z0; bis X0 geht es im Vorschub.
    # SC fehlt/0: unveraendert.
    sc = float_or_none(settings.get("sc")) or 0.0
    if sc < 0.0:
        raise LocalizedValueError("message.program.sc_negative")
    plunge_sign = 1.0 if a_end > a_start else -1.0
    a_approach = a_start - plunge_sign * (2.0 * sc if mode == 0 else sc)
    if mode == 0 and lage == 1 and sc > 0.0:
        validate_internal_x_limit(settings, [a_approach], op_label="Inneneinstich")

    groove_lo, groove_hi = c_val - 0.5 * wnut, c_val + 0.5 * wnut
    stock_geometry = settings.get("_stock_geometry")
    if stock_geometry is not None and not stock_geometry.is_round and mode == 0:
        # Einstichgrund/Abstich gegen den aktuellen Materialzustand (nicht rotationssymmetrisches Rohteil)
        from . import stock_state
        if lage == 1:
            findings = stock_state.inner_groove(stock_geometry, settings, 0, a_end, groove_lo, groove_hi)
        else:
            findings = stock_state.external_groove(stock_geometry, settings, 0, a_start, a_end, groove_lo, groove_hi, is_parting)
        for item in findings:
            stock_state.report(settings, item)
    if mode == 0 and lage == 0:
        # o210 faehrt jede Breitenspalte im
        # Eilgang auf den Anfahrdurchmesser und versetzt dort seitlich. Er muss
        # ueber die ganze Nutbreite ausserhalb des bekannten Materials liegen
        # (Rohteil abzueglich der erfassten Strecken vorheriger Steps; nichts
        # gilt als entfernt, was nicht aus ihnen hervorgeht).
        from .gcode_roughing import known_material_x
        stock = float_or_none(settings.get("xa"))
        if stock is not None and stock > 0.0:
            count = max(2, int(math.ceil((groove_hi - groove_lo) / 0.05)))
            samples = [groove_lo + (groove_hi - groove_lo) * k / count for k in range(count + 1)]
            known = [m for m in (known_material_x(settings, z, True, stock) for z in samples) if m is not None]
            material = max(known) if known else None
            if material is not None and float(f"{a_approach:.3f}") < float(f"{material:.3f}") - 1e-9:
                raise LocalizedValueError("message.groove.start_in_material", z_from=groove_hi, z_to=groove_lo,
                                          material=material, start=a_approach)

    start_x = a_approach if mode == 0 else c_val
    append_tool_and_spindle(
        lines,
        get_tool_number(op.params),
        op.params.get("spindle"),
        settings,
        spindle_mode=op.params.get("spindle_mode"),
        spindle_max_rpm=op.params.get("spindle_max_rpm"),
        cutting_speed=op.params.get("cutting_speed"),
        css_start_diameter=abs(start_x),
    )
    emit_coolant(lines, op.params.get("coolant_mode", op.params.get("coolant", False)))
    lines.append(f"({gcode_comment('gcode.comment.approach_before_groove', settings.get('lang'))})")
    safe_pos = get_safe_position(settings)
    if safe_pos:
        x_safe, z_safe = safe_pos
        lines.append(f"G0 Z{z_safe:.3f}")
        lines.append(f"G0 X{x_safe:.3f}")
        if mode == 0:
            lines.append(f"G0 Z{c_val:.3f}")
            lines.append(f"G0 X{start_x:.3f}")
            _motion_state(settings).record(start_x, c_val)
        else:
            lines.append(f"G0 X{c_val:.3f}")
            lines.append(f"G0 Z{a_approach:.3f}")
            _motion_state(settings).record(c_val, a_approach)
    else:
        lines.append(f"G0 Z{safe_z:.3f}")
        lines.append(f"G0 X{start_x:.3f}")
    activate_pending_css(lines, settings)

    def macro_arg(value: float, digits: int = 3) -> str:
        if value < 0:
            return f"[-{abs(value):.{digits}f}]"
        return f"[{value:.{digits}f}]"

    def macro_arg_int(value: int) -> str:
        if value < 0:
            return f"[-{abs(value)}]"
        return f"[{value:d}]"

    def o220_call(start: float, end: float, feed_plunge: float, feed_sweep: float, fin: float) -> str:
        return (
            "o220 call "
            f"{macro_arg(float(int(mode)), 0)} "
            f"{macro_arg(wtool, 3)} "
            f"{macro_arg(wnut_cycle, 3)} "
            f"{macro_arg(c_val, 3)} "
            f"{macro_arg(start, 3)} "
            f"{macro_arg(end, 3)} "
            f"{macro_arg(step_a, 3)} "
            f"{macro_arg(overlap, 3)} "
            f"{macro_arg(retr, 3)} "
            f"{macro_arg(feed_plunge, 3)} "
            f"{macro_arg(feed_sweep, 3)} "
            f"{macro_arg(fin, 3)} "
            f"{macro_arg(chip_amp, 3)} "
            f"{macro_arg_int(chip_n)}"
        )

    reduce_x = get_param_float(p, ["reduced_feed_start_x"], None) if is_parting else None
    if reduce_x is not None and a_end < reduce_x - 1e-6:
        # Endphase ab X1: bis X1 mit Vorschub F und V/S, ab
        # X1 mit reduziertem Vorschub FR und konstanter Drehzahl SR - bei CSS
        # wird ab X1 nicht mehr mit konstanter Schnittgeschwindigkeit
        # gearbeitet. FR bzw. SR <= 0: normaler Vorschub bzw. die Drehzahl,
        # die bei X1 gerade anliegt.
        reduce_x = min(reduce_x, a_start)
        reduced_feed = get_param_float(p, ["reduced_feed"], 0.0) or 0.0
        reduced_rpm = get_param_float(p, ["reduced_rpm"], 0.0) or 0.0
        if reduced_feed < 0.0 or reduced_rpm < 0.0:
            raise ValueError("GROOVE: reduzierter Vorschub und reduzierte Drehzahl duerfen nicht negativ sein.")
        feed2 = float(f"{reduced_feed:.3f}") if reduced_feed > 0.0 else f_plunge
        if reduce_x < a_start - 1e-6:
            lines.append(o220_call(a_approach, reduce_x, f_plunge, f_sweep, 0.0))
        spindle_state = _spindle_state(settings)
        css = spindle_state.active
        if reduced_rpm > 0.0:
            rpm2 = reduced_rpm
        elif css is not None:
            max_rpm, vc = css
            rpm2 = min(max_rpm, vc * 1000.0 / (math.pi * max(reduce_x, 1e-3)))
        else:
            rpm2 = get_param_float(p, ["spindle"], 0.0) or 0.0
        rpm2 = int(round(rpm2))
        if rpm2 < 1:
            raise ValueError("GROOVE: Drehzahl fuer die Abstich-Endphase fehlt.")
        spindle_state.suspend()
        lines.append(f"({gcode_comment('gcode.comment.parting_reduced', settings.get('lang'), x=f'{reduce_x:.3f}')})")
        lines.append(f"G97 S{rpm2}")
        # Wiedereintritt eine Zustellung vor X1: jede Breitenspalte ist bis X1
        # ausgeraeumt (o210), der Eilgang dorthin bleibt in der Nut.
        start2 = min(a_start, reduce_x + step_a) if reduce_x < a_start - 1e-6 else a_approach
        lines.append(o220_call(start2, a_end, feed2, feed2, finish))
        if start2 < a_approach - 1e-6:
            lines.append(f"G0 X{a_approach:.3f}")
    else:
        lines.append(o220_call(a_approach, a_end, f_plunge, f_sweep, finish))
    # Der o220-Zyklus stuft die Nutbreite in einer
    # datenabhaengigen Reihenfolge (0, +stepW, -stepW, +2*stepW, ...) bis zum
    # Ueberschreiten von omin/omax - die real erreichte Endposition auf der
    # Breitenachse (Z bei mode 0, X sonst) haengt vom genauen Verhaeltnis aus
    # Werkzeugbreite/Nutbreite/Ueberdeckung ab und ist ohne Duplizieren dieser
    # Makro-Logik in Python nicht zuverlaessig vorherzusagen (die Plunge-Achse
    # kehrt zwar nachweislich immer auf Astart zurueck, die Breitenachse aber
    # nicht). Bisher blieb der gemeinsame Bewegungszustand hier stillschweigend
    # auf der Anfahrposition VOR dem Zyklus stehen - jetzt explizit als
    # unbekannt markiert, statt eine falsche Position anzunehmen.
    if settings is not None:
        _motion_state(settings).clear()
        if mode == 0 and lage == 0:
            # Materialstand fuer spaetere Steps: die Nut ist bis Aend geraeumt.
            settings.setdefault("_roughed_material", {}).setdefault(("", True, "groove"), []).append(
                {"base": [], "cuts": [((a_end, groove_hi), (a_end, groove_lo))], "allow": (0.0, 0.0),
                 "finished": True, "groove": True})
    return lines
