"""
FAI - BRM deck generator (PowerPoint, native editable charts).

Structure follows the user's BRM templates (executive summary, actions, P&L with
Ach%, rolling forecast, revenue & GP analysis, human capital / opex, appendix),
made visual-first: message titles, KPI tiles, bridges and short bullets.

    python fai_deck.py sub   <approved_package.json> <commentary.json> <out.pptx>
    python fai_deck.py group <consolidation.json> <commentary.json> <round1_review.json> <out.pptx>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_TICK_LABEL_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

# ------------------------------------------------------------------ design
NAVY = RGBColor(0x1F, 0x38, 0x64)
TEAL = RGBColor(0x0E, 0x7C, 0x86)
INK = RGBColor(0x1D, 0x23, 0x30)
GREY = RGBColor(0x5B, 0x64, 0x75)
LIGHT = RGBColor(0xF3, 0xF5, 0xF9)
LINE = RGBColor(0xD5, 0xDA, 0xE3)
GREEN = RGBColor(0x2E, 0x7D, 0x5B)
RED = RGBColor(0xB0, 0x3A, 0x2E)
AMBER = RGBColor(0xC7, 0x8A, 0x1B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
BUD = RGBColor(0xA9, 0xB6, 0xCC)
FONT = "Calibri"
W, H = Inches(13.333), Inches(7.5)
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
SIGN = {"revenue": 1, "cogs": -1, "gross_profit": 1, "ga_expenses": -1, "payroll": -1, "operating_result": 1}
LABELS = {"revenue": "Revenue", "cogs": "Cost of goods sold", "gross_profit": "Gross profit",
          "ga_expenses": "G&A expenses", "payroll": "Payroll", "operating_result": "Operating profit"}


# ------------------------------------------------------------------ number formats
def m(x, dp=2):
    v = x / 1e6
    s = f"{abs(v):,.{dp}f}"
    return f"({s})" if v < 0 and round(abs(v), dp) else s


def k(x):
    v = x / 1e3
    s = f"{abs(v):,.0f}"
    return f"({s})" if v < 0 and round(abs(v)) else s


def pc(x, dp=1):
    if x is None:
        return "n/a"
    s = f"{abs(x) * 100:.{dp}f}%"
    return f"({s})" if x < 0 and round(abs(x) * 100, dp) else s


def sm(x, dp=2):
    """Signed amount in house style: +1.47m / −338k."""
    from fai_format import amt
    return f"{'+' if x >= 0 else '−'}{amt(abs(x))}"


def sp_(x, dp=1):
    if x is None:
        return "n/a"
    return f"{'+' if x >= 0 else '−'}{abs(x) * 100:.{dp}f}%"


def short_name(label: str) -> str:
    """'Date & Milk Shake 250ml x12' -> 'Date & Milk Shake' (drop pack size)."""
    words = []
    for w in label.split():
        if any(ch.isdigit() for ch in w):
            break
        words.append(w)
    return " ".join(words) or label


def col(v):
    return GREY if v is None or abs(v) < 0.5 else (GREEN if v > 0 else RED)


# ------------------------------------------------------------------ primitives
class Deck:
    def __init__(self, entity_label: str, prepared_by: str):
        self.prs = Presentation()
        self.prs.slide_width, self.prs.slide_height = W, H
        self.blank = self.prs.slide_layouts[6]
        self.entity = entity_label
        self.prepared_by = prepared_by
        self.n = 0

    def save(self, path):
        self.prs.save(path)

    # text box
    def text(self, s, x, y, w, h, txt, size=14, bold=False, color=INK, align=PP_ALIGN.LEFT,
             anchor=MSO_ANCHOR.TOP, italic=False, name=None):
        tb = s.shapes.add_textbox(x, y, w, h)
        if name:
            tb.name = name
        tf = tb.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = Inches(0.05)
        tf.margin_top = tf.margin_bottom = Inches(0.03)
        tf.vertical_anchor = anchor
        runs = txt if isinstance(txt, list) else [txt]
        for i, para in enumerate(runs):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.alignment = align
            parts = para if isinstance(para, list) else [(para, {})]
            for part, opt in parts:
                r = p.add_run()
                r.text = part
                f = r.font
                f.name = FONT
                f.size = Pt(opt.get("size", size))
                f.bold = opt.get("bold", bold)
                f.italic = opt.get("italic", italic)
                f.color.rgb = opt.get("color", color)
        return tb

    def bullets(self, s, x, y, w, h, items, size=14, color=INK, space=6, name=None):
        tb = s.shapes.add_textbox(x, y, w, h)
        if name:
            tb.name = name
        tf = tb.text_frame
        tf.word_wrap = True
        tf.margin_left = Inches(0.05)
        for i, it in enumerate(items):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            pPr = p._p.get_or_add_pPr()
            pPr.set("marL", str(Emu(Inches(0.22))))
            pPr.set("indent", str(-Emu(Inches(0.2))))
            bu = pPr.makeelement("{http://schemas.openxmlformats.org/drawingml/2006/main}buChar", {"char": "•"})
            pPr.append(bu)
            p.space_after = Pt(space)
            parts = it if isinstance(it, list) else [(it, {})]
            for part, opt in parts:
                r = p.add_run()
                r.text = part
                r.font.name = FONT
                r.font.size = Pt(opt.get("size", size))
                r.font.bold = opt.get("bold", False)
                r.font.color.rgb = opt.get("color", color)
        return tb

    def box(self, s, x, y, w, h, fill=LIGHT, line=None, rounded=True, name=None):
        shp = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE, x, y, w, h)
        if rounded:
            shp.adjustments[0] = 0.06
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill
        if line is None:
            shp.line.fill.background()
        else:
            shp.line.color.rgb = line
            shp.line.width = Pt(1)
        shp.shadow.inherit = False
        if name:
            shp.name = name
        return shp

    # slide frame
    def slide(self, kicker: str, title: str, notes: str | None = None):
        s = self.prs.slides.add_slide(self.blank)
        self.n += 1
        self.text(s, Inches(0.5), Inches(0.28), Inches(10.5), Inches(0.32), kicker.upper(), size=11, bold=True,
                  color=TEAL, name="Kicker")
        self.text(s, Inches(0.5), Inches(0.58), Inches(11.4), Inches(0.7), title,
                  size=26 if len(title) <= 66 else 22, bold=True, color=NAVY, name="Title")
        self.text(s, Inches(11.3), Inches(0.28), Inches(1.55), Inches(0.35), [[("FAI", {"bold": True, "color": NAVY,
                  "size": 14}), (" · Finance AI", {"color": GREY, "size": 10})]], align=PP_ALIGN.RIGHT, name="Brand")
        self.text(s, Inches(0.5), Inches(7.05), Inches(10), Inches(0.3),
                  f"Synthetic demo data – fictional companies · {self.prepared_by} · numbers calculated by code, "
                  f"commentary checked against the data", size=9, color=GREY, name="Footer")
        self.text(s, Inches(12.2), Inches(7.05), Inches(0.65), Inches(0.3), str(self.n), size=9, color=GREY,
                  align=PP_ALIGN.RIGHT, name="Page number")
        if notes:
            s.notes_slide.notes_text_frame.text = notes
        return s

    # KPI tile
    def kpi(self, s, x, y, w, h, label, value, sub, var_txt, var_val, name):
        self.box(s, x, y, w, h, fill=LIGHT, name=name)
        self.text(s, x + Inches(0.2), y + Inches(0.15), w - Inches(0.4), Inches(0.3), label.upper(), size=11,
                  bold=True, color=GREY)
        tb = self.text(s, x + Inches(0.2), y + Inches(0.45), w - Inches(0.4), Inches(0.7), value,
                       size=32 if len(value) <= 10 else 27, bold=True, color=NAVY)
        arrow = "▲" if var_val > 0 else ("▼" if var_val < 0 else "■")
        self.text(s, x + Inches(0.2), y + Inches(1.15), w - Inches(0.4), Inches(0.35),
                  [[(f"{arrow} {var_txt}", {"bold": True, "color": col(var_val), "size": 14})]])
        self.text(s, x + Inches(0.2), y + Inches(1.5), w - Inches(0.4), Inches(0.35), sub, size=11, color=GREY)

    # table
    def table(self, s, x, y, w, rows, col_w, header_fill=NAVY, size=11, bold_rows=(), color_cells=None,
              row_h=0.3, first_left=True, name="Table"):
        nr, nc = len(rows), len(rows[0])
        gt = s.shapes.add_table(nr, nc, x, y, w, Inches(row_h * nr))
        gt.name = name
        t = gt.table
        tblPr = t._tbl.tblPr
        for attr in ("bandRow", "firstRow"):
            tblPr.set(attr, "0")
        style = tblPr.find("{http://schemas.openxmlformats.org/drawingml/2006/main}tableStyleId")
        if style is None:
            style = tblPr.makeelement("{http://schemas.openxmlformats.org/drawingml/2006/main}tableStyleId", {})
            tblPr.append(style)
        style.text = "{5940675A-B579-460E-94D1-54222C63F5DA}"   # No style, table grid
        tot = sum(col_w)
        for i, cw in enumerate(col_w):
            t.columns[i].width = int(w * cw / tot)
        for r in range(nr):
            t.rows[r].height = Inches(row_h)
            for c in range(nc):
                cell = t.cell(r, c)
                cell.margin_left = cell.margin_right = Inches(0.06)
                cell.margin_top = cell.margin_bottom = Inches(0.02)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                tf = cell.text_frame
                tf.word_wrap = True
                p = tf.paragraphs[0]
                p.alignment = PP_ALIGN.LEFT if (c == 0 and first_left) else PP_ALIGN.RIGHT
                run = p.add_run()
                run.text = str(rows[r][c])
                f = run.font
                f.name = FONT
                f.size = Pt(size)
                cell.fill.solid()
                if r == 0:
                    cell.fill.fore_color.rgb = header_fill
                    f.bold = True
                    f.color.rgb = WHITE
                else:
                    cell.fill.fore_color.rgb = LIGHT if r in bold_rows else WHITE
                    f.bold = r in bold_rows
                    f.color.rgb = INK
                    if color_cells and (r, c) in color_cells:
                        f.color.rgb = color_cells[(r, c)]
                # thin bottom border
                tcPr = cell._tc.get_or_add_tcPr()
                for tag in ("a:lnL", "a:lnR", "a:lnT", "a:lnB"):
                    ln = tcPr.makeelement("{http://schemas.openxmlformats.org/drawingml/2006/main}" + tag[2:],
                                          {"w": "6350" if tag == "a:lnB" else "0"})
                    if tag == "a:lnB":
                        sf = ln.makeelement("{http://schemas.openxmlformats.org/drawingml/2006/main}solidFill", {})
                        clr = sf.makeelement("{http://schemas.openxmlformats.org/drawingml/2006/main}srgbClr",
                                             {"val": "D5DAE3"})
                        sf.append(clr)
                        ln.append(sf)
                    else:
                        ln.append(ln.makeelement("{http://schemas.openxmlformats.org/drawingml/2006/main}noFill", {}))
                    tcPr.append(ln)
        return gt

    # charts
    def _style_chart(self, ch, legend=False, size=11):
        ch.has_title = False
        ch.font.name = FONT
        ch.font.size = Pt(size)
        ch.font.color.rgb = GREY
        ch.has_legend = legend
        if legend:
            ch.legend.position = XL_LEGEND_POSITION.TOP
            ch.legend.include_in_layout = False
            ch.legend.font.size = Pt(size)

    def waterfall(self, s, x, y, w, h, start, steps, end, unit=1e6, dp=2, name="Bridge chart"):
        """start/end = (label, value); steps = [(label, delta)]; values in AED."""
        cats, base, up, down, tot = [], [], [], [], []
        run = start[1]
        cats.append(start[0]); base.append(0); up.append(0); down.append(0); tot.append(start[1] / unit)
        for lab, d in steps:
            lo = min(run, run + d)
            cats.append(lab); base.append(lo / unit); tot.append(0)
            up.append(d / unit if d > 0 else 0); down.append(-d / unit if d < 0 else 0)
            run += d
        cats.append(end[0]); base.append(0); up.append(0); down.append(0); tot.append(end[1] / unit)
        # zoom: shift the axis so small steps are visible
        floor = min([v for v in base[1:-1] if v] + [start[1] / unit, end[1] / unit])
        biggest = max(abs(d) for _, d in steps) / unit if steps else 1
        axis_min = max(0, floor - biggest * 1.2)
        cd = CategoryChartData()
        cd.categories = cats
        cd.add_series("base", [b if b else None for b in base])
        cd.add_series("Total", [t if t else None for t in tot])
        cd.add_series("Increase", [u if u else None for u in up])
        cd.add_series("Decrease", [d if d else None for d in down])
        gf = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_STACKED, x, y, w, h, cd)
        gf.name = name
        ch = gf.chart
        self._style_chart(ch)
        plot = ch.plots[0]
        plot.gap_width = 45
        plot.overlap = 100
        colors = [None, NAVY, GREEN, RED]
        fmt = [None, f'#,##0.{"0" * dp}', f'"+"#,##0.{"0" * dp}', f'"−"#,##0.{"0" * dp}']
        for i, ser in enumerate(plot.series):
            if i == 0:
                ser.format.fill.background()
                ser.format.line.fill.background()
                continue
            ser.format.fill.solid()
            ser.format.fill.fore_color.rgb = colors[i]
            ser.data_labels.show_value = True
            ser.data_labels.number_format = fmt[i]
            ser.data_labels.number_format_is_linked = False
            ser.data_labels.position = XL_LABEL_POSITION.INSIDE_END if i == 1 else XL_LABEL_POSITION.CENTER
            ser.data_labels.font.size = Pt(11)
            ser.data_labels.font.bold = True
            ser.data_labels.font.color.rgb = WHITE
        va = ch.value_axis
        va.minimum_scale = round(axis_min, 1)
        va.has_major_gridlines = True
        va.major_gridlines.format.line.color.rgb = LINE
        va.format.line.fill.background()
        va.tick_labels.font.size = Pt(10)
        va.tick_labels.number_format = "#,##0.0"
        va.tick_labels.number_format_is_linked = False
        ca = ch.category_axis
        ca.tick_labels.font.size = Pt(10)
        ca.format.line.color.rgb = LINE
        ca.tick_label_position = XL_TICK_LABEL_POSITION.LOW
        return gf

    def bars(self, s, x, y, w, h, cats, series, colors, horizontal=False, fmt="#,##0.0", legend=True,
             labels=True, name="Bar chart", gap=60, size=11):
        cd = CategoryChartData()
        cd.categories = cats
        for nm, vals in series:
            cd.add_series(nm, vals)
        t = XL_CHART_TYPE.BAR_CLUSTERED if horizontal else XL_CHART_TYPE.COLUMN_CLUSTERED
        gf = s.shapes.add_chart(t, x, y, w, h, cd)
        gf.name = name
        ch = gf.chart
        self._style_chart(ch, legend=legend and len(series) > 1, size=size)
        plot = ch.plots[0]
        plot.gap_width = gap
        plot.overlap = -10 if len(series) > 1 else 0
        for i, ser in enumerate(plot.series):
            ser.format.fill.solid()
            ser.format.fill.fore_color.rgb = colors[i]
            ser.invert_if_negative = False
            if labels:
                ser.data_labels.show_value = True
                ser.data_labels.number_format = fmt
                ser.data_labels.number_format_is_linked = False
                ser.data_labels.font.size = Pt(size - 1)
                ser.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
        va = ch.value_axis
        va.has_major_gridlines = False
        va.visible = False
        ca = ch.category_axis
        ca.tick_labels.font.size = Pt(size)
        ca.format.line.color.rgb = LINE
        ca.tick_label_position = XL_TICK_LABEL_POSITION.LOW
        if horizontal:
            ca.reverse_order = True
        return gf

    def variance_bars(self, s, x, y, w, h, cats, vals, fmt='#,##0;(#,##0)', name="Variance chart", size=11):
        gf = self.bars(s, x, y, w, h, cats, [("Variance", vals)], [NAVY], horizontal=True, fmt=fmt, legend=False,
                       name=name, gap=40, size=size)
        va = gf.chart.value_axis
        lo, hi = min(min(vals), 0), max(max(vals), 0)
        span = (hi - lo) or 1
        va.minimum_scale = lo - span * 0.22 if lo < 0 else 0
        va.maximum_scale = hi + span * 0.22 if hi > 0 else 0
        ser = gf.chart.plots[0].series[0]
        for i, v in enumerate(vals):
            pt = ser.points[i]
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = GREEN if v >= 0 else RED
        return gf


# ====================================================================== shared slides
def cover(d: Deck, entity, subtitle, period, status, prepared):
    s = d.prs.slides.add_slide(d.blank)
    d.n += 1
    bg = s.background.fill
    bg.solid()
    bg.fore_color.rgb = NAVY
    d.text(s, Inches(0.8), Inches(0.6), Inches(6), Inches(0.4), [[("FAI", {"bold": True, "color": WHITE, "size": 20}),
           ("  ·  Finance AI", {"color": RGBColor(0xCA, 0xDC, 0xFC), "size": 14})]])
    d.text(s, Inches(0.8), Inches(2.4), Inches(11), Inches(1.0), entity, size=44, bold=True, color=WHITE)
    d.text(s, Inches(0.8), Inches(3.4), Inches(11), Inches(0.6), subtitle, size=24, color=RGBColor(0xCA, 0xDC, 0xFC))
    d.text(s, Inches(0.8), Inches(4.1), Inches(11), Inches(0.5), period, size=18, color=WHITE)
    tag = d.box(s, Inches(0.8), Inches(5.0), Inches(5.6), Inches(0.5), fill=TEAL, name="Status")
    tag.text_frame.text = status
    for p in tag.text_frame.paragraphs:
        for r in p.runs:
            r.font.name, r.font.size, r.font.bold, r.font.color.rgb = FONT, Pt(13), True, WHITE
    d.text(s, Inches(0.8), Inches(6.6), Inches(11.5), Inches(0.4),
           f"{prepared} · Synthetic demo data – fictional companies · Confidential", size=11,
           color=RGBColor(0xCA, 0xDC, 0xFC))
    return s


# ------------------------------------------------------------------ balance sheet (actuals)
def bs_view(pkg: dict, com: dict | None):
    if not pkg.get("balance_sheet"):
        return None
    import fai_bs_view
    return fai_bs_view.view(pkg["balance_sheet"], com)


def tone(good):
    return GREY if good is None else (GREEN if good else RED)


def mini_tile(d: "Deck", s, x, y, w, h, t, name):
    d.box(s, x, y, w, h, fill=LIGHT, name=name)
    d.text(s, x + Inches(0.12), y + Inches(0.06), w - Inches(0.2), Inches(0.26), t["lab"].upper(), size=9, bold=True,
           color=GREY)
    d.text(s, x + Inches(0.12), y + Inches(0.28), w - Inches(0.2), Inches(0.4), t["val"], size=17, bold=True,
           color=NAVY)
    d.text(s, x + Inches(0.12), y + Inches(0.66), w - Inches(0.2), Inches(0.3), t["delta"], size=10, bold=True,
           color=tone(t["good"]))


def panel_title(d, s, x, y, w, txt):
    d.text(s, x, y, w, Inches(0.32), txt, size=12, bold=True, color=TEAL)


def bs_appendix(d: "Deck", v: dict, short: str):
    """Balance sheet and cash flow tables: appendix (MIS review 9 Dec)."""
    raw = v["raw"]
    cf = raw["cash_flow"]
    s = d.slide(f"Appendix · Balance sheet & cash flow | {short}", v["head"]["cash"],
                notes="Indirect method: operating profit adjusted for non-cash items and working-capital movements. "
                      "Every line reconciles to the balance sheet (check BS-12).")
    panel_title(d, s, Inches(0.5), Inches(1.45), Inches(6), "BALANCE SHEET, AED M")
    rows = [["", v["open_lbl"], v["close_lbl"], "Movement"]]
    bold, cc = [], {}
    for r in v["bs_rows"]:
        if r["kind"] == "sec":
            continue
        rows.append([r["label"], r["open"], r["close"], r["mv"]])
        if r["kind"] in ("tot",):
            bold.append(len(rows) - 1)
        if r["kind"] == "memo":
            for ci in range(4):
                cc[(len(rows) - 1, ci)] = GREY
    d.table(s, Inches(0.5), Inches(1.8), Inches(6.1), rows, [2.6, 1.15, 1.15, 1.1], size=11, bold_rows=tuple(bold),
            color_cells=cc, row_h=0.295, name="Balance sheet table")
    panel_title(d, s, Inches(6.95), Inches(1.45), Inches(6), "CASH FLOW YTD, AED M")
    rows = [["", f"YTD {v['close_lbl'][-8:]}"]]
    bold = []
    for r in v["cf_rows"]:
        rows.append([r["label"], r["amt"]])
        if r["kind"] == "tot":
            bold.append(len(rows) - 1)
    d.table(s, Inches(6.95), Inches(1.8), Inches(5.88), rows, [4.3, 1.4], size=11, bold_rows=tuple(bold),
            row_h=0.275, name="Cash flow table")



def bs_slides(d: "Deck", v: dict, short: str):
    raw = v["raw"]
    cf, wc = raw["cash_flow"], raw["working_capital_days"]
    o, c = wc["open"], wc["close"]

    # ---- A. financial position dashboard
    s = d.slide(f"Financial position | {short}", v["head"]["position"],
                notes="Balance sheet actuals (no budget). Tiles compare the period end with 31 December. "
                      + v["notes"]["days_basis"])
    tw = Inches(2.3)
    for i, t in enumerate(v["tiles"]):
        x = Inches(0.5) + i * (tw + Inches(0.2075))
        d.box(s, x, Inches(1.45), tw, Inches(1.6), fill=LIGHT, name=f"Tile {t['lab']}")
        d.text(s, x + Inches(0.15), Inches(1.55), tw - Inches(0.3), Inches(0.3), t["lab"].upper(), size=10, bold=True,
               color=GREY)
        d.text(s, x + Inches(0.15), Inches(1.85), tw - Inches(0.3), Inches(0.5), t["val"], size=22, bold=True,
               color=NAVY)
        d.text(s, x + Inches(0.15), Inches(2.35), tw - Inches(0.3), Inches(0.3), t["delta"], size=12, bold=True,
               color=tone(t["good"]))
        d.text(s, x + Inches(0.15), Inches(2.65), tw - Inches(0.3), Inches(0.35), t["sub"], size=10, color=GREY)
    # working-capital days chart
    panel_title(d, s, Inches(0.5), Inches(3.3), Inches(4.0), "WORKING CAPITAL DAYS")
    d.bars(s, Inches(0.5), Inches(3.6), Inches(4.0), Inches(3.0), ["DSO", "DIO", "DPO", "Cash cycle"],
           [(v["open_lbl"], [o["dso"], o["dio"], o["dpo"], o["ccc"]]),
            (v["close_lbl"], [c["dso"], c["dio"], c["dpo"], c["ccc"]])], [BUD, NAVY], fmt="0", name="Days chart",
           gap=70, size=11)
    d.text(s, Inches(0.5), Inches(6.62), Inches(4.0), Inches(0.35),
           "YTD basis; after intercompany elimination" if raw.get("ic_elimination") else
           "YTD basis; includes intercompany balances", size=10, color=GREY)
    # ageing chart
    panel_title(d, s, Inches(4.75), Inches(3.3), Inches(4.0), "AGEING BY INVOICE DATE, AED M")
    ar_t, ap_t = raw["receivables"]["ageing_total"], raw["payables"]["ageing_total"]
    keys = ["0_30", "31_60", "61_90", "over_90"]
    d.bars(s, Inches(4.75), Inches(3.6), Inches(4.0), Inches(3.0), ["0–30", "31–60", "61–90", "Over 90"],
           [("Receivables", [ar_t[k_] / 1e6 for k_ in keys]), ("Payables", [ap_t[k_] / 1e6 for k_ in keys])],
           [NAVY, TEAL], fmt="0.00", name="Ageing chart", gap=60, size=11)
    d.text(s, Inches(4.75), Inches(6.62), Inches(4.0), Inches(0.35), v["notes"]["receivables"], size=10, color=GREY)
    # cash bridge
    panel_title(d, s, Inches(9.0), Inches(3.3), Inches(3.83), "CASH BRIDGE YTD, AED M")
    op_items = {x["item"]: x["amount"] for x in cf["operating"]}
    profit_nc = op_items.get("Operating profit", 0) + op_items.get("Depreciation", 0) + \
        op_items.get("End-of-service charge less payments", 0)
    wc_mv = cf["cash_from_operations"] - profit_nc
    d.waterfall(s, Inches(9.0), Inches(3.6), Inches(3.83), Inches(3.0), ("Opening", cf["opening_cash"]),
                [("Profit +\nnon-cash", profit_nc), ("Working\ncapital", wc_mv),
                 ("Capex", cf["investing"][0]["amount"]), ("Dividend", cf["financing"][0]["amount"])],
                ("Closing", cf["closing_cash"]), name="Cash bridge")
    d.text(s, Inches(9.0), Inches(6.62), Inches(3.83), Inches(0.35),
           f"Cash from operations {cf['cash_conversion_pct']:.0f}% of operating profit", size=10, color=GREY)

    # ---- C. receivables and payables
    s = d.slide(f"Receivables & payables | {short}", v["head"]["ledgers"],
                notes="Ageing by invoice date. Customer credit terms shown so overdue amounts can be judged. "
                      "The 'all other' line groups smaller ledger accounts.")
    y = Inches(1.45)
    for title, lrows, note in (("TOP 5 CUSTOMERS – AGEING, AED K", v["ar_rows"], v["notes"]["receivables"]),
                               ("TOP 5 SUPPLIERS – AGEING, AED K", v["ap_rows"], v["notes"]["payables"])):
        panel_title(d, s, Inches(0.5), y, Inches(8.5), title)
        rows = [["", "Terms", "0–30", "31–60", "61–90", "Over 90", "Total", "Share"]]
        cc = {}
        for r in lrows:
            rows.append([r["name"], str(r["terms"]), r["b0"], r["b1"], r["b2"], r["b3"], r["tot"], r["share"]])
            i = len(rows) - 1
            if r["kind"] == "memo":
                for ci in range(8):
                    cc[(i, ci)] = GREY
            elif r["kind"] == "" and r["b3"] not in ("–", "0"):
                cc[(i, 5)] = RED
        d.table(s, Inches(0.5), y + Inches(0.33), Inches(8.6), rows, [3.3, 0.7, 0.9, 0.9, 0.9, 0.9, 0.95, 0.75],
                size=11, bold_rows=(len(rows) - 1,), color_cells=cc, row_h=0.27, name=title.title())
        y += Inches(0.33 + 0.27 * len(rows) + 0.2)
    d.box(s, Inches(9.4), Inches(1.45), Inches(3.43), Inches(5.4), fill=LIGHT, name="Notes panel")
    d.text(s, Inches(9.6), Inches(1.55), Inches(3.1), Inches(0.35), "WHAT THE LEDGERS SHOW", size=12, bold=True,
           color=TEAL)
    pts = [v["notes"]["receivables"], v["notes"]["payables"],
           f"Receivable days {c['dso']} vs {o['dso']} at {v['open_lbl']}; payable days {c['dpo']} vs {o['dpo']}.",
           f"Top 5 customers {raw['receivables']['top5_share_pct']:.0f}% and top 5 suppliers "
           f"{raw['payables']['top5_share_pct']:.0f}% of balances."]
    d.bullets(s, Inches(9.6), Inches(1.95), Inches(3.1), Inches(4.8), pts, size=13, space=8, name="Ledger notes")

    # ---- D. stock near expiry (headcount by nationality now sits with payroll on the opex slide)
    s = d.slide(f"Stock near expiry | {short}", v["head"]["stock"], notes=v["notes"]["expiry_method"])
    panel_title(d, s, Inches(0.5), Inches(1.45), Inches(9), "STOCK WITHIN 90 DAYS OF EXPIRY, AED K")
    rows = [["Product", "Expiry", "Days left", "Value", "Days of sales", "At risk"]]
    cc = {}
    for r in v["exp_rows"]:
        rows.append([r["name"], r["expiry"], str(r["days_left"]), r["value"], str(r["days_sales"]), r["risk"]])
        if r["flag"]:
            cc[(len(rows) - 1, 5)] = RED
    ex = raw["near_expiry"]
    rows.append([f"Total ({ex['batches']} batches)", "", "", f"{ex['total'] / 1e3:,.0f}", "",
                 f"{ex['at_risk_total'] / 1e3:,.0f}"])
    d.table(s, Inches(0.5), Inches(1.8), Inches(8.6), rows, [3.9, 1.4, 1.0, 0.9, 1.2, 0.9], size=13,
            bold_rows=(len(rows) - 1,), color_cells=cc, row_h=0.42, name="Near-expiry table")
    d.box(s, Inches(9.4), Inches(1.45), Inches(3.43), Inches(5.4), fill=LIGHT, name="Method box")
    d.text(s, Inches(9.6), Inches(1.55), Inches(3.1), Inches(0.35), "HOW TO READ IT", size=12, bold=True, color=TEAL)
    d.bullets(s, Inches(9.6), Inches(1.95), Inches(3.1), Inches(4.8),
              [v["notes"]["expiry"], "At risk: batch value not sold before its expiry date at the year-to-date "
               "daily sales rate, oldest batch sold first.", "Days of sales: how long the batch lasts at that rate."],
              size=13, space=8, name="Expiry notes")

def actions_slide(d: Deck, kicker, title, decisions):
    s = d.slide(kicker, title, notes="How these are chosen: FAI selects decisions by fixed rules (management levers "
                "from the sensitivity, headcount above budget, new SKUs or accounts without budget, discontinued "
                "SKUs, control findings, receivables over 90 days, stock near expiry). Code calculates the impact and states whether the forecast includes it; "
                "AI only words the decision; the Finance Manager approves.")
    rows = [["#", "Decision", "Why it is here", "Impact", "In forecast?", "Owner"]]
    for i, a in enumerate(decisions, 1):
        rows.append([str(i), a["action"], a["source"], a["impact"], a["in_forecast"], a["owner"]])
    rh, sz = (0.7, 13) if len(rows) <= 5 else (0.62, 12)      # up to 6 decisions (4 P&L + 2 balance sheet)
    gt = d.table(s, Inches(0.5), Inches(1.55), Inches(12.33), rows, [0.35, 3.7, 2.2, 2.6, 1.7, 1.6], size=sz,
                 row_h=rh, first_left=True, name="Decisions table")
    t = gt.table
    for r in range(len(rows)):
        for c in range(1, 6):
            t.cell(r, c).text_frame.paragraphs[0].alignment = PP_ALIGN.LEFT
        t.cell(r, 0).text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        if r and t.cell(r, 4).text_frame.paragraphs[0].runs[0].text == "No":
            t.cell(r, 4).text_frame.paragraphs[0].runs[0].font.color.rgb = AMBER
            t.cell(r, 4).text_frame.paragraphs[0].runs[0].font.bold = True
    d.text(s, Inches(0.5), Inches(1.65 + rh * len(rows)), Inches(12.3), Inches(0.6),
           "Selected by FAI's rules: management levers (not in the forecast), headcount above budget, items without "
           "budget, discontinued SKUs, control findings, receivables over 90 days and stock near expiry. Impact "
           "calculated by code; wording by AI; approved by the Finance Manager.", size=11, color=GREY, italic=True)
    return s


# ====================================================================== subsidiary deck

# ---------------------------------------------------------------- Arabic executive summary (right to left)
AR_FONT = "Arial"   # ships with Office on Windows and Mac and has Arabic glyphs


def _rtl_para(p, txt, size, bold=False, color=INK):
    from pptx.oxml.ns import qn
    pPr = p._p.get_or_add_pPr()
    pPr.set("rtl", "1")
    pPr.set("algn", "r")
    r = p.add_run()
    r.text = txt
    r.font.name = AR_FONT
    r.font.size = Pt(size)
    r.font.bold = bold
    r.font.color.rgb = color
    rPr = r._r.get_or_add_rPr()
    rPr.set("lang", "ar-AE")
    rPr.append(rPr.makeelement(qn("a:cs"), {"typeface": AR_FONT}))
    return r


def arabic_slide(d, com: dict, label: str):
    """Executive summary in Arabic, translated by FAI from the approved English (numbers checked by code)."""
    ar = com.get("executive_summary_ar")
    if not ar:
        return
    import fai_arabic
    from pptx.oxml.ns import qn
    s = d.slide(f"Executive summary in Arabic | {label}", "",
                notes="Arabic executive summary for the owners and board. " + fai_arabic.NOTE_EN)
    for shp in list(s.shapes):           # the standard title box stays empty on this slide
        if shp.name == "Title":
            shp._element.getparent().remove(shp._element)
    tb = s.shapes.add_textbox(Inches(0.5), Inches(0.6), Inches(12.33), Inches(0.6))
    tb.name = "Title (Arabic)"
    tb.text_frame.word_wrap = True
    _rtl_para(tb.text_frame.paragraphs[0], "الملخص التنفيذي", 28, bold=True, color=NAVY)
    d.box(s, Inches(0.5), Inches(1.4), Inches(12.33), Inches(1.15), fill=LIGHT, name="Headline box (Arabic)")
    hb = s.shapes.add_textbox(Inches(0.7), Inches(1.5), Inches(11.93), Inches(0.95))
    hb.name = "Headline (Arabic)"
    hb.text_frame.word_wrap = True
    hb.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    _rtl_para(hb.text_frame.paragraphs[0], ar["headline"], 20, bold=True, color=NAVY)
    kb = s.shapes.add_textbox(Inches(0.5), Inches(2.8), Inches(12.33), Inches(3.9))
    kb.name = "Key messages (Arabic)"
    tf = kb.text_frame
    tf.word_wrap = True
    for i, m in enumerate(ar["key_messages"]):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        pPr = p._p.get_or_add_pPr()
        pPr.set("marL", str(Emu(Inches(0.3))))   # start side: the right, in a right-to-left paragraph
        pPr.set("indent", str(-Emu(Inches(0.25))))
        pPr.append(pPr.makeelement(qn("a:buChar"), {"char": "•"}))
        p.space_after = Pt(12)
        _rtl_para(p, m, 17)
    nb = s.shapes.add_textbox(Inches(0.5), Inches(6.62), Inches(12.33), Inches(0.35))
    nb.name = "Translation note (Arabic)"
    nb.text_frame.word_wrap = True
    _rtl_para(nb.text_frame.paragraphs[0], fai_arabic.NOTE_AR, 11, color=GREY)

def _fm_line(pkg: dict) -> str:
    """Who explained the variances, for the approval panel."""
    fi = pkg.get("fm_input")
    if not fi:
        return f"{len(pkg.get('fm_reasons', {}))} reasons and assumptions"
    import fai_report
    return f"{fi['reasons_given']} of {fi['items']} items, {fai_report.stamp(fi['at'], year=False)}"


def sub_deck(pkg: dict, com: dict, out: Path):
    h, p, fc = pkg["header"], pkg["pnl_summary"], pkg.get("forecast")
    name = h["company_name"]
    short = name.replace(" LLC", "").replace(" FZE", "")
    per = f"YTD {MONTHS[h['period_to'] - 1]}-{h['fiscal_year']}"
    d = Deck(short, "Prepared by FAI Sub. Agent")

    # 1 cover
    cover(d, short, "Business Review Meeting", f"{per} · Actual vs budget · AED",
          f"Approved by {h.get('approved_by') or 'Finance Manager'} · v{h['report_version']}",
          f"Company {h['company_code']} · {h['parent']}")

    # 2 executive summary dashboard
    es = com["executive_summary"]
    s = d.slide(f"Executive summary | {short}", es["headline"],
                notes="KPI tiles show YTD actual vs budget; the outlook tile shows the full-year latest estimate.")
    gm = p["gp_margin_pct"]
    tiles = [
        ("Revenue", f"AED {m(p['revenue']['actual'])}m", f"Budget AED {m(p['revenue']['budget'])}m",
         f"{sm(p['revenue']['variance'])} ({sp_(p['revenue']['variance_pct'])})", p["revenue"]["variance"]),
        ("Gross profit", f"AED {m(p['gross_profit']['actual'])}m", f"Margin {gm['actual']:.1f}% vs {gm['budget']:.1f}%",
         f"{sm(p['gross_profit']['variance'])} ({sp_(p['gross_profit']['variance_pct'])})", p["gross_profit"]["variance"]),
        ("Operating profit", f"AED {m(p['operating_result']['actual'])}m",
         f"Budget AED {m(p['operating_result']['budget'])}m",
         f"{sm(p['operating_result']['variance'])} ({sp_(p['operating_result']['variance_pct'])})",
         p["operating_result"]["variance"]),
    ]
    if fc:
        o = fc["pnl"]["operating_result"]
        tiles.append(("Full-year outlook", f"AED {m(o['latest_estimate'])}m", f"Op. profit; FY budget AED {m(o['fy_budget'])}m",
                      f"{sm(o['le_vs_budget'])} ({sp_(o['le_vs_budget'] / abs(o['fy_budget']))})", o["le_vs_budget"]))
    tw = Inches(2.9)
    bsv = bs_view(pkg, com)
    ty = Inches(1.45 if bsv else 1.55)
    for i, (lab, val, sub, vt, vv) in enumerate(tiles):
        d.kpi(s, Inches(0.5) + i * (tw + Inches(0.243)), ty, tw, Inches(1.85 if bsv else 1.95), lab, val, sub, vt, vv,
              name=f"KPI {lab}")
    top = Inches(3.75)
    if bsv:   # financial position strip (balance sheet actuals at the period end)
        mw = Inches(1.93)
        for i, t in enumerate(bsv["tiles"] + [bsv["people_tile"]]):
            mini_tile(d, s, Inches(0.5) + i * (mw + Inches(0.15)), Inches(3.45), mw, Inches(1.0), t,
                      name=f"Position {t['lab']}")
        top = Inches(4.62)
    d.text(s, Inches(0.5), top, Inches(6), Inches(0.35), "KEY MESSAGES", size=12, bold=True, color=TEAL)
    d.bullets(s, Inches(0.5), top + Inches(0.35), Inches(7.6), Inches(6.95 if bsv else 6.6) - top - Inches(0.35),
              es["key_messages"], size=12 if bsv else 15, space=3 if bsv else 8, name="Key messages")
    materiality = ("Materiality: variances above 5% and above AED 50k are commented on; status lights compare YTD "
                   "actual with budget.")
    if bsv:   # no room for the note: it goes to the speaker notes
        s.notes_slide.notes_text_frame.text += (f" {materiality} Position tiles are balance sheet actuals at "
                                                f"{bsv['close_lbl']}, compared with {bsv['open_lbl']}.")
    else:
        d.text(s, Inches(0.5), Inches(6.62), Inches(7.6), Inches(0.35), [[("Materiality: ", {"bold": True}),
               (materiality.split(": ", 1)[1], {})]], size=11, color=GREY, name="Materiality note")
    # status panel
    ph = Inches(6.88) - top
    d.box(s, Inches(8.3), top, Inches(4.53), ph, fill=LIGHT, name="Status panel")
    d.text(s, Inches(8.5), top + Inches(0.08), Inches(4.2), Inches(0.35), "STATUS VS BUDGET (YTD)", size=12, bold=True,
           color=TEAL)
    step = 0.36 if bsv else 0.48
    for i, key in enumerate(["revenue", "gross_profit", "ga_expenses", "payroll", "operating_result"]):
        v = p[key]
        pct = v["variance_pct"] or 0
        fav = v["direction"] == "favourable"
        status = ("On track", GREEN) if fav or abs(pct) <= 0.02 else (("Watch", AMBER) if abs(pct) <= 0.05 else
                                                                      ("Off track", RED))
        yy = top + Inches(0.5 + i * step)
        dot = s.shapes.add_shape(MSO_SHAPE.OVAL, Inches(8.55), yy + Inches(0.08), Inches(0.2), Inches(0.2))
        dot.fill.solid(); dot.fill.fore_color.rgb = status[1]; dot.line.fill.background()
        d.text(s, Inches(8.85), yy, Inches(2.0), Inches(0.36), LABELS[key], size=13, color=INK)
        d.text(s, Inches(10.8), yy, Inches(1.9), Inches(0.36), [[(status[0], {"bold": True, "color": status[1]})]],
               size=13, align=PP_ALIGN.RIGHT)

    # 3 actions
    arabic_slide(d, com, short)
    import fai_decisions as dec
    decisions = dec.merge(dec.sub_candidates(pkg), com.get("actions", []))
    if decisions:
        actions_slide(d, f"Decisions for this meeting | {short}", f"{len(decisions)} decisions for management",
                      decisions)

    # 4 P&L
    secs = com["sections"]
    ov = p["operating_result"]["variance"]
    pl_title = (f"Operating profit AED {abs(ov) / 1e6:,.2f}m {'ahead of' if ov >= 0 else 'behind'} budget at "
                f"{per}")   # built by code from the data
    s = d.slide(f"Financial performance | {short}", pl_title,
                notes="P&L YTD vs budget. Ach% = actual / budget. KPIs are % of revenue.")
    rows = [["AED m", "YTD actual", "YTD budget", "Variance", "Ach %"]]
    cc = {}
    for key in ["revenue", "cogs", "gross_profit", "ga_expenses", "payroll", "operating_result"]:
        sg = SIGN[key]
        a, b = sg * p[key]["actual"], sg * p[key]["budget"]
        v = a - b
        rows.append([LABELS[key], m(a), m(b), m(v), f"{a / b * 100:.1f}%" if b else "n/a"])
        cc[(len(rows) - 1, 3)] = col(v)
    rows.append(["KPIs (% of revenue)", "", "", "", ""])
    for key, lab in (("gross_profit", "Gross margin"), ("ga_expenses", "G&A"), ("payroll", "Payroll"),
                     ("operating_result", "Operating margin")):
        a = p[key]["actual"] / p["revenue"]["actual"]
        b = p[key]["budget"] / p["revenue"]["budget"]
        better = (a - b) * (1 if key in ("gross_profit", "operating_result") else -1)
        rows.append([f"  {lab} %", f"{a * 100:.1f}%", f"{b * 100:.1f}%", f"{(a - b) * 100:+.1f}%", ""])
        cc[(len(rows) - 1, 3)] = col(better * 1e6)
    d.table(s, Inches(0.5), Inches(1.55), Inches(7.3), rows, [2.6, 1.3, 1.3, 1.2, 0.9], size=13,
            bold_rows=(3, 6, 7), color_cells=cc, row_h=0.42, name="P&L table")
    # commentary callouts
    callouts = [("Revenue", secs["revenue"]["overview"]), ("Gross profit", secs["gross_profit"]["overview"]),
                ("Opex", f"{secs['ga']['overview']} {secs['payroll']['overview']}")]
    for i, (lab, txt) in enumerate(callouts):
        yy = Inches(1.55 + i * 1.78)
        d.box(s, Inches(8.1), yy, Inches(4.73), Inches(1.6), fill=LIGHT, name=f"Callout {lab}")
        d.text(s, Inches(8.3), yy + Inches(0.1), Inches(4.4), Inches(0.32), lab.upper(), size=12, bold=True,
               color=TEAL)
        d.text(s, Inches(8.3), yy + Inches(0.42), Inches(4.4), Inches(1.15), txt, size=14, color=INK)

    # 5 outlook
    if fc:
        ol = com["outlook"]
        hz = fc["horizon_label"]
        s = d.slide(f"Full-year outlook ({hz} forecast) | {short}", ol["title"],
                    notes="Latest estimate = YTD actual + forecast. Forecast calculated by code from YTD trends and "
                          "the Finance Manager's assumptions; approved by the Finance Manager.")
        rows = [["AED m", "YTD actual", f"{hz} fcst", "Latest est.", "FY budget", "Variance", "Ach %"]]
        cc = {}
        for key in ["revenue", "gross_profit", "ga_expenses", "payroll", "operating_result"]:
            sg, v = SIGN[key], fc["pnl"][key]
            le, fb = sg * v["latest_estimate"], sg * v["fy_budget"]
            rows.append([LABELS[key], m(sg * v["ytd_actual"]), m(sg * v["forecast"]), m(le), m(fb), m(le - fb),
                         f"{le / fb * 100:.1f}%"])
            cc[(len(rows) - 1, 5)] = col(le - fb)
        d.table(s, Inches(0.5), Inches(1.55), Inches(7.3), rows, [2.0, 1.1, 1.1, 1.15, 1.1, 1.05, 0.9], size=13,
                bold_rows=(2, 5), color_cells=cc, row_h=0.42, name="Rolling forecast table")
        o = fc["pnl"]["operating_result"]
        d.waterfall(s, Inches(8.0), Inches(1.45), Inches(4.85), Inches(2.75),
                    ("FY budget", o["fy_budget"]),
                    [("YTD var.", o["ytd_actual"] - o["ytd_budget"]), (f"{hz} var.", o["forecast"] - o["rest_budget"])],
                    ("Latest est.", o["latest_estimate"]), name="Outlook bridge")
        d.text(s, Inches(8.0), Inches(4.2), Inches(4.85), Inches(0.3), "Operating profit, AED m", size=10, color=GREY,
               align=PP_ALIGN.CENTER)
        d.text(s, Inches(0.5), Inches(4.25), Inches(7.3), Inches(0.35), "RISKS AND ASSUMPTIONS", size=12, bold=True,
               color=TEAL)
        d.bullets(s, Inches(0.5), Inches(4.6), Inches(7.3), Inches(1.6), ol["risks_opportunities"], size=14, space=6,
                  name="Risks")
        d.box(s, Inches(0.5), Inches(6.1), Inches(12.33), Inches(0.8), fill=RGBColor(0xE5, 0xF4, 0xE4),
              name="Sensitivity")
        d.text(s, Inches(0.7), Inches(6.15), Inches(12.0), Inches(0.7),
               [[("Sensitivity: ", {"bold": True, "color": GREEN}), (ol["sensitivity"], {})]], size=15,
               anchor=MSO_ANCHOR.MIDDLE)
        d.text(s, Inches(8.0), Inches(4.6), Inches(4.85), Inches(1.4), ol["overview"], size=13, color=INK)

    # 6 revenue
    rb = pkg["revenue_bridge_total"]
    s = d.slide(f"Revenue | {short}", secs["revenue"]["title"], notes=secs["revenue"]["overview"])
    d.waterfall(s, Inches(0.5), Inches(1.5), Inches(6.3), Inches(3.6), ("Budget", p["revenue"]["budget"]),
                [("Volume", rb["volume"]), ("Mix", rb["mix"]), ("Price", rb["price"]),
                 ("New/lost SKUs", rb["new_or_lost_skus"])], ("Actual", p["revenue"]["actual"]),
                name="Revenue bridge")
    d.text(s, Inches(0.5), Inches(5.1), Inches(6.3), Inches(0.3), "Revenue bridge, AED m (axis does not start at zero)",
           size=10, color=GREY, align=PP_ALIGN.CENTER)
    cats = [c for c in pkg["revenue_by_category"] if c["category"] != "Intercompany"]
    cats.sort(key=lambda c: -c["revenue"]["actual"])
    d.bars(s, Inches(7.0), Inches(1.5), Inches(5.85), Inches(3.6), [c["category"] for c in cats],
           [("Actual", [c["revenue"]["actual"] / 1e6 for c in cats]),
            ("Budget", [c["revenue"]["budget"] / 1e6 for c in cats])], [NAVY, BUD], name="Revenue by category",
           size=11)
    d.text(s, Inches(7.0), Inches(5.1), Inches(5.85), Inches(0.3), "Revenue by category, AED m", size=10, color=GREY,
           align=PP_ALIGN.CENTER)
    d.box(s, Inches(0.5), Inches(5.55), Inches(12.33), Inches(1.3), fill=LIGHT, name="Revenue takeaway")
    top3 = secs["revenue"]["drivers"][:3]
    d.bullets(s, Inches(0.7), Inches(5.65), Inches(12.0), Inches(1.2), [t["text"] for t in top3], size=13, space=3,
              name="Revenue drivers")

    # 7 gross profit
    gb = pkg["gp_bridge_total"]
    s = d.slide(f"Gross profit & margin | {short}", secs["gross_profit"]["title"],
                notes=secs["gross_profit"]["overview"])
    d.waterfall(s, Inches(0.5), Inches(1.5), Inches(6.3), Inches(3.6), ("Budget", p["gross_profit"]["budget"]),
                [("Volume & mix", gb["volume"]), ("Price", gb["price"]), ("Unit cost", gb["unit_cost"]),
                 ("New/lost SKUs", gb["new_or_lost_skus"])], ("Actual", p["gross_profit"]["actual"]),
                name="GP bridge")
    d.text(s, Inches(0.5), Inches(5.1), Inches(6.3), Inches(0.3), "Gross profit bridge, AED m (axis does not start at zero)",
           size=10, color=GREY, align=PP_ALIGN.CENTER)
    mc = [c for c in cats if c["gp_margin"]["budget"]]
    d.bars(s, Inches(7.0), Inches(1.5), Inches(5.85), Inches(3.6), [c["category"] for c in mc],
           [("Actual", [c["gp_margin"]["actual"] / 100 for c in mc]),
            ("Budget", [c["gp_margin"]["budget"] / 100 for c in mc])], [NAVY, BUD], fmt="0.0%",
           name="Margin by category", size=11)
    d.text(s, Inches(7.0), Inches(5.1), Inches(5.85), Inches(0.3), "Gross margin by category", size=10, color=GREY,
           align=PP_ALIGN.CENTER)
    d.box(s, Inches(0.5), Inches(5.55), Inches(12.33), Inches(1.3), fill=LIGHT, name="GP takeaway")
    d.bullets(s, Inches(0.7), Inches(5.65), Inches(12.0), Inches(1.2),
              [t["text"] for t in secs["gross_profit"]["drivers"][:3]], size=13, space=3, name="GP drivers")

    # 8 top drivers
    s = d.slide(f"Top 5 drivers | {short}", "What moved the numbers, and why (reasons from the Finance Manager)",
                notes="Top 5 material drivers by absolute AED variance (materiality: >5% and >AED 50k). "
                      "Reasons supplied by the Finance Manager.")
    for j, (area, lab) in enumerate((("revenue", "Revenue"), ("gross_profit", "Gross profit"))):
        x0 = Inches(0.5 + j * 6.33)
        top = pkg["drivers"]["revenue_by_sku" if area == "revenue" else "gross_profit_by_sku"]["top_drivers"]
        d.text(s, x0, Inches(1.45), Inches(6), Inches(0.35), f"{lab.upper()} – VARIANCE VS BUDGET, AED K", size=12,
               bold=True, color=TEAL)
        names = [short_name(t["label"]) for t in top]
        d.variance_bars(s, x0, Inches(1.8), Inches(6.0), Inches(1.85), names, [t["variance"] / 1e3 for t in top],
                        name=f"{lab} drivers chart", size=11)
        texts = [dd["text"].split(": ", 1)[-1] for dd in secs[area]["drivers"]]
        rows = [["Driver", "Why"]] + [[n, t] for n, t in zip(names, texts)]
        gt = d.table(s, x0, Inches(3.75), Inches(6.0), rows, [1.4, 4.6], size=11, row_h=0.46,
                     name=f"{lab} drivers table")
        for r in range(len(rows)):
            gt.table.cell(r, 1).text_frame.paragraphs[0].alignment = PP_ALIGN.LEFT

    # 9 opex & human capital
    s = d.slide(f"Opex & human capital | {short}",
                f"{secs['payroll']['title']}; {secs['ga']['title'][0].lower()}{secs['ga']['title'][1:]}"
                if len((secs['payroll']['title'] + secs['ga']['title']).split()) <= 14 else secs["payroll"]["title"],
                notes=f"{secs['ga']['overview']} {secs['payroll']['overview']}")
    ga = sorted(pkg["ga_by_account"], key=lambda g: -abs(g["variance"]))[:6]
    d.text(s, Inches(0.5), Inches(1.45), Inches(6), Inches(0.35), "G&A – LARGEST VARIANCES VS BUDGET, AED K "
           "(positive = favourable)", size=12, bold=True, color=TEAL)
    d.variance_bars(s, Inches(0.5), Inches(1.8), Inches(6.0), Inches(3.0), [g["description"] for g in ga],
                    [-g["variance"] / 1e3 for g in ga], name="G&A variance chart", size=11)
    d.bullets(s, Inches(0.5), Inches(5.0), Inches(6.0), Inches(1.9), [t["text"] for t in secs["ga"]["drivers"]][:3],
              size=13, space=4, name="G&A drivers")
    pay = sorted(pkg["payroll_by_dept"], key=lambda x: -abs(x["variance"]))
    hcn = {x["cost_center"]: x for x in (pkg.get("balance_sheet") or {}).get("headcount", {}).get("by_department", [])}
    em = bool(hcn)     # MIS review 9 Dec: headcount by nationality sits with payroll
    rows = [["Department", "HC act", "HC bud"] + (["Emirati"] if em else []) + ["Cost act", "Cost bud", "Variance"]]
    cc = {}
    vc = len(rows[0]) - 1
    for x in pay:
        rows.append([x["department"], str(x["headcount_closing"]["actual"]), str(x["headcount_closing"]["budget"])]
                    + ([str(hcn.get(x["cost_center"], {}).get("emirati", "–"))] if em else [])
                    + [k(-x["actual"]), k(-x["budget"]), k(-x["variance"])])
        cc[(len(rows) - 1, vc)] = col(-x["variance"])
    hct = (pkg.get("balance_sheet") or {}).get("headcount", {})
    rows.append(["Total", str(p["headcount_closing"]["actual"]), str(p["headcount_closing"]["budget"])]
                + ([f"{hct['emirati']} ({hct['emirati_pct']:.1f}%)"] if em else [])
                + [k(-p["payroll"]["actual"]), k(-p["payroll"]["budget"]), k(-p["payroll"]["variance"])])
    cc[(len(rows) - 1, vc)] = col(-p["payroll"]["variance"])
    d.text(s, Inches(6.83), Inches(1.45), Inches(6), Inches(0.35), "PAYROLL & HEADCOUNT – YTD, AED K", size=12,
           bold=True, color=TEAL)
    d.table(s, Inches(6.83), Inches(1.8), Inches(6.0), rows,
            [2.1, 0.65, 0.65, 1.05, 0.85, 0.85, 0.85] if em else [2.3, 0.8, 0.8, 1.0, 1.0, 1.0], size=11 if em else 12,
            bold_rows=(len(rows) - 1,), color_cells=cc, row_h=0.34 if em else 0.38, name="Payroll table")
    rh = 0.34 if em else 0.38
    d.bullets(s, Inches(6.83), Inches(1.9 + rh * len(rows)), Inches(6.0), Inches(6.95 - 1.9 - rh * len(rows)),
              [secs["payroll"]["overview"]] + [t["text"] for t in secs["payroll"]["drivers"]][:3], size=12, space=3,
              name="Payroll drivers")

    # 9a-9d balance sheet, cash flow, working capital (actuals only)
    if bsv:
        bs_slides(d, bsv, short)

    # 10 controls
    s = d.slide(f"Controls & data quality | {short}", "Every number checked before it reached this deck",
                notes="FAI differentiator: deterministic checks, AI commentary verified against data, human approval.")
    checks = [(c["check"], c["status"]) for c in pkg["validation"] if not str(c["id"]).startswith("BS-")]
    bs_chk = [c for c in pkg["validation"] if str(c["id"]).startswith("BS-")]
    if bs_chk:    # 15 balance sheet checks summarised on one line so the slide still fits
        n_ok = sum(c["status"] == "PASS" for c in bs_chk)
        worst = "FAIL" if any(c["status"] == "FAIL" for c in bs_chk) else (
            "WARN" if n_ok < len(bs_chk) else "PASS")
        checks.append((f"Balance sheet: {n_ok} of {len(bs_chk)} checks passed (balances, ledgers, cash flow, ageing)",
                       worst))
    cchk = pkg.get("commentary_check", {})
    checks.append((f"Commentary checked against data ({cchk.get('numbers_checked', 0)} numbers)",
                   cchk.get("status", "PASS")))
    d.text(s, Inches(0.5), Inches(1.45), Inches(6), Inches(0.35), "AUTOMATED CHECKS", size=12, bold=True, color=TEAL)
    for i, (txt, st) in enumerate(checks):
        yy = Inches(1.85 + i * 0.5)
        dot = s.shapes.add_shape(MSO_SHAPE.OVAL, Inches(0.55), yy + Inches(0.07), Inches(0.24), Inches(0.24))
        dot.fill.solid(); dot.fill.fore_color.rgb = GREEN if st == "PASS" else (AMBER if st == "WARN" else RED)
        dot.line.fill.background()
        d.text(s, Inches(0.95), yy, Inches(6.2), Inches(0.42), txt, size=13)
    d.box(s, Inches(7.5), Inches(1.45), Inches(5.33), Inches(2.3), fill=LIGHT, name="Approval panel")
    d.text(s, Inches(7.7), Inches(1.55), Inches(5), Inches(0.35), "HUMAN APPROVAL", size=12, bold=True, color=TEAL)
    d.text(s, Inches(7.7), Inches(1.95), Inches(5), Inches(1.7), [
        [("Approved by: ", {"bold": True}), (h.get("approved_by") or "Pending", {})],
        [("Approved at: ", {"bold": True}), ((h.get("approved_at") or "")[:16].replace("T", " ") + " UTC", {})],
        [("Report version: ", {"bold": True}), (str(h["report_version"]), {})],
        [("FM reasons: ", {"bold": True}), (_fm_line(pkg), {})]],
        size=14)
    ic = pkg["intercompany"][0] if pkg["intercompany"] else None
    d.box(s, Inches(7.5), Inches(3.95), Inches(5.33), Inches(2.0), fill=LIGHT, name="IC panel")
    d.text(s, Inches(7.7), Inches(4.05), Inches(5), Inches(0.35), "INTERCOMPANY (AS RECORDED)", size=12, bold=True,
           color=TEAL)
    if ic:
        d.text(s, Inches(7.7), Inches(4.45), Inches(5), Inches(1.4), [
            [(f"{'Sales to' if ic['side'] == 'sales' else 'Purchases from'} {ic['partner_company']}: ",
              {"bold": True}), (f"AED {ic['ytd_amount']:,.0f}", {})],
            [("Open balance: ", {"bold": True}), (f"AED {ic['open_balance']:,.0f}", {})],
            [("Reconciled by FAI Grp. Agent before consolidation", {"color": GREY, "size": 12})]], size=14)


    # 11 appendix
    s = d.slide(f"Appendix | {short}", "Material revenue lines (variance >5% and >AED 50k)",
                notes="Full list of material lines in the MIS report appendix.")
    allm = pkg["drivers"]["revenue_by_sku"]["all_material"][:12]
    rows = [["#", "SKU", "Actual", "Budget", "Variance", "Var %"]]
    cc = {}
    for t in allm:
        rows.append([str(t["rank"]), t["label"] + ("" if t.get("status") in (None, "active") else f"  ({t['status']})"),
                     k(t["actual"]), k(t["budget"]), k(t["variance"]), pc(t["variance_pct"])])
        cc[(len(rows) - 1, 4)] = col(t["variance"]); cc[(len(rows) - 1, 5)] = col(t["variance"])
    gt = d.table(s, Inches(0.5), Inches(1.5), Inches(12.33), rows, [0.4, 6.0, 1.3, 1.3, 1.3, 1.0], size=12,
                 color_cells=cc, row_h=0.38, name="Material lines table")
    for r in range(len(rows)):
        gt.table.cell(r, 0).text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        gt.table.cell(r, 1).text_frame.paragraphs[0].alignment = PP_ALIGN.LEFT
    d.text(s, Inches(0.5), Inches(1.6 + 0.38 * len(rows)), Inches(12), Inches(0.3), "AED k", size=10, color=GREY)
    if bsv:
        bs_appendix(d, bsv, short)
    d.save(out)
    return d.n


# ====================================================================== group deck
def group_deck(cons: dict, com: dict, rev1: dict, out: Path):
    h, P, o = cons["header"], cons["pnl"], cons.get("outlook")
    G = P["group"]
    codes = list(P["entities"].keys())
    names = {c: x["entity_name"] for c, x in zip(codes, cons["contribution"])}
    per = f"YTD {MONTHS[h['period_to'] - 1]}-{h['fiscal_year']}"
    d = Deck(h["group_name"], "Prepared by FAI Grp. Agent")
    T = com["titles"]

    cover(d, h["group_name"], "Group Business Review Meeting", f"{per} · Consolidated actual vs budget · AED",
          f"Group review: {cons['review']['status']} · both subsidiary packages approved",
          f"Consolidation of {', '.join(names.values())}")

    # dashboard
    es = com["executive_summary"]
    s = d.slide("Executive summary | Group", es["headline"])
    gm = P["gp_margin_pct"]
    tiles = [("Revenue", G["revenue"], f"Budget AED {m(G['revenue']['budget'])}m"),
             ("Gross profit", G["gross_profit"], f"Margin {gm['actual']:.1f}% vs {gm['budget']:.1f}%"),
             ("Operating profit", G["operating_result"], f"Budget AED {m(G['operating_result']['budget'])}m")]
    tw = Inches(2.9)
    bsv = bs_view(cons, com)
    ty, th = Inches(1.45 if bsv else 1.55), Inches(1.85 if bsv else 1.95)
    for i, (lab, v, sub) in enumerate(tiles):
        d.kpi(s, Inches(0.5) + i * (tw + Inches(0.243)), ty, tw, th, lab, f"AED {m(v['actual'])}m",
              sub, f"{sm(v['variance'])} ({sp_(v['variance_pct'])})", v["variance"], name=f"KPI {lab}")
    if o:
        ol = o["group"]["operating_result"]
        d.kpi(s, Inches(0.5) + 3 * (tw + Inches(0.243)), ty, tw, th, "Full-year outlook",
              f"AED {m(ol['latest_estimate'])}m", f"Op. profit; FY budget AED {m(ol['fy_budget'])}m",
              f"{sm(ol['le_vs_budget'])} ({sp_(ol['le_vs_budget_pct'])})", ol["le_vs_budget"], name="KPI outlook")
    top = Inches(3.75)
    if bsv:
        mw = Inches(1.93)
        for i, t in enumerate(bsv["tiles"] + [bsv["people_tile"]]):
            mini_tile(d, s, Inches(0.5) + i * (mw + Inches(0.15)), Inches(3.45), mw, Inches(1.0), t,
                      name=f"Position {t['lab']}")
        top = Inches(4.62)
    d.text(s, Inches(0.5), top, Inches(6), Inches(0.35), "KEY MESSAGES", size=12, bold=True, color=TEAL)
    d.bullets(s, Inches(0.5), top + Inches(0.35), Inches(7.2), Inches(6.95 if bsv else 6.6) - top - Inches(0.35),
              es["key_messages"], size=12 if bsv else 15, space=3 if bsv else 8, name="Key messages")
    if bsv:
        s.notes_slide.notes_text_frame.text = ("Group materiality: variances above 5% and above AED 75k (subsidiaries: "
                                               "5% and AED 50k). Position tiles: group balance sheet after "
                                               "intercompany elimination.")
    else:
        d.text(s, Inches(0.5), Inches(6.62), Inches(7.2), Inches(0.35), [[("Group materiality: ", {"bold": True}),
               ("variances above 5% and above AED 75k (subsidiaries: 5% and AED 50k).", {})]],
               size=11, color=GREY, name="Materiality note")
    d.text(s, Inches(7.9), top, Inches(5), Inches(0.35), "OPERATING RESULT VS BUDGET BY ENTITY, AED M", size=12,
           bold=True, color=TEAL)
    cats = [x["entity_name"] for x in cons["contribution"]]
    d.bars(s, Inches(7.9), top + Inches(0.3), Inches(4.93), Inches(6.9) - top - Inches(0.3), cats,
           [("Actual", [x["operating_result"]["actual"] / 1e6 for x in cons["contribution"]]),
            ("Budget", [x["operating_result"]["budget"] / 1e6 for x in cons["contribution"]])], [NAVY, BUD],
           fmt="#,##0.00", name="Entity operating profit")

    arabic_slide(d, com, "Group")
    import fai_decisions as dec
    decisions = dec.merge(dec.group_candidates(cons), com.get("actions", []))
    if decisions:
        actions_slide(d, "Decisions for this meeting | Group", f"{len(decisions)} decisions for the Group CFO",
                      decisions)

    # group P&L
    s = d.slide("Financial performance | Group", T["pnl"],
                notes="Entity columns are YTD actuals; eliminations remove intercompany sales and purchases.")
    rows = [["AED m"] + [names[c] for c in codes] + ["Elims", "Group act.", "Group bud.", "Variance", "Ach %"]]
    cc = {}
    for key in ["revenue", "cogs", "gross_profit", "ga_expenses", "payroll", "operating_result"]:
        e = P["eliminations"][key]["actual"]
        a, b = G[key]["actual"], G[key]["budget"]
        rows.append([LABELS[key]] + [m(P["entities"][c][key]["actual"]) if P["entities"][c][key]["actual"] else "–"
                                     for c in codes] +
                    [m(e) if e else "–", m(a), m(b), m(a - b), f"{a / b * 100:.1f}%"])
        cc[(len(rows) - 1, len(codes) + 4)] = col(a - b)
    rows.append(["Gross margin %"] + [(f"{P['entities'][c]['gross_profit']['actual'] / P['entities'][c]['revenue']['actual'] * 100:.1f}%"
                                       if P['entities'][c]['revenue']['actual'] else "–")
                                      for c in codes] + ["", f"{gm['actual']:.1f}%", f"{gm['budget']:.1f}%",
                                                         f"{gm['variance_pts']:+.1f}%", ""])
    cc[(len(rows) - 1, len(codes) + 4)] = col(gm["variance_pts"] * 1e6)
    d.table(s, Inches(0.5), Inches(1.55), Inches(12.33), rows,
            [2.1] + [1.35] * len(codes) + [0.85, 1.2, 1.2, 1.1, 0.85], size=14 if len(codes) < 3 else 12,
            bold_rows=(3, 6), color_cells=cc, row_h=0.5, name="Group P&L")
    d.box(s, Inches(0.5), Inches(5.55), Inches(12.33), Inches(1.3), fill=LIGHT, name="P&L takeaway")
    d.bullets(s, Inches(0.7), Inches(5.65), Inches(12.0), Inches(1.2), es["key_messages"][:2], size=14, space=4)

    # outlook
    if o:
        ol = com["outlook"]
        hz = o["horizon_label"]
        s = d.slide(f"Full-year outlook ({hz} forecast) | Group", ol["title"],
                    notes="Latest estimate = YTD actual + forecast, after intercompany eliminations.")
        rows = [["AED m", "FY budget", "Latest est.", "Variance", "Ach %", f"{hz} fcst", f"{hz} bud."]]
        cc = {}
        for key in ["revenue", "gross_profit", "ga_expenses", "payroll", "operating_result"]:
            v = o["group"][key]
            rows.append([LABELS[key], m(v["fy_budget"]), m(v["latest_estimate"]), m(v["le_vs_budget"]),
                         f"{v['latest_estimate'] / v['fy_budget'] * 100:.1f}%", m(v["forecast"]), m(v["rest_budget"])])
            cc[(len(rows) - 1, 3)] = col(v["le_vs_budget"])
        d.table(s, Inches(0.5), Inches(1.55), Inches(7.3), rows, [2.0, 1.1, 1.15, 1.1, 0.9, 1.05, 1.05], size=13,
                bold_rows=(2, 5), color_cells=cc, row_h=0.42, name="Group rolling forecast")
        ents = o["entities"]
        d.text(s, Inches(8.1), Inches(1.45), Inches(4.7), Inches(0.35), "FULL-YEAR OPERATING RESULT, AED M", size=12,
               bold=True, color=TEAL)
        d.bars(s, Inches(8.1), Inches(1.8), Inches(4.73), Inches(2.6), [e["entity_name"] for e in ents],
               [("Latest estimate", [e["operating_result"]["latest_estimate"] / 1e6 for e in ents]),
                ("FY budget", [e["operating_result"]["fy_budget"] / 1e6 for e in ents])], [NAVY, BUD], fmt="#,##0.00",
               name="Entity outlook")
        d.text(s, Inches(0.5), Inches(4.25), Inches(7.3), Inches(0.35), "RISKS AND ASSUMPTIONS", size=12, bold=True,
               color=TEAL)
        d.bullets(s, Inches(0.5), Inches(4.6), Inches(12.3), Inches(1.5), ol["risks_opportunities"], size=14, space=5)
        d.box(s, Inches(0.5), Inches(6.1), Inches(12.33), Inches(0.8), fill=RGBColor(0xE5, 0xF4, 0xE4),
              name="Sensitivity")
        d.text(s, Inches(0.7), Inches(6.15), Inches(12.0), Inches(0.7),
               [[("Sensitivities: ", {"bold": True, "color": GREEN}), (ol["sensitivity"], {})]], size=15,
               anchor=MSO_ANCHOR.MIDDLE)

    # entity contribution bridge
    s = d.slide("Entity contribution | Group", T["entities"], notes=com["sections"]["entities"])
    steps = []
    for x in cons["contribution"]:
        if x["revenue"]["actual"] or x["revenue"]["budget"]:      # the head office has no gross profit
            steps.append((f"{x['entity_name'].split()[0]} GP", x["gross_profit"]["variance"]))
    for c in codes:
        e = P["entities"][c]
        steps.append((("HO costs" if names[c] == "Head office" else f"{names[c].split()[0]} opex"),
                      (e["ga_expenses"]["actual"] - e["ga_expenses"]["budget"]) +
                      (e["payroll"]["actual"] - e["payroll"]["budget"])))
    d.waterfall(s, Inches(0.5), Inches(1.5), Inches(8.0), Inches(4.0), ("Budget", G["operating_result"]["budget"]),
                steps, ("Actual", G["operating_result"]["actual"]), name="Operating profit bridge")
    d.text(s, Inches(0.5), Inches(5.5), Inches(8.0), Inches(0.3), "Group operating profit bridge, AED m "
           "(axis does not start at zero)", size=10, color=GREY, align=PP_ALIGN.CENTER)
    n_ = len(cons["contribution"])
    bh, gap = (1.8, 2.0) if n_ <= 2 else (1.3, 1.42)
    for i, x in enumerate(cons["contribution"]):
        yy = Inches(1.5 + i * gap)
        d.box(s, Inches(8.85), yy, Inches(3.98), Inches(bh), fill=LIGHT, name=f"Share {x['entity_name']}")
        d.text(s, Inches(9.05), yy + Inches(0.06), Inches(3.6), Inches(0.3), x["entity_name"].upper(), size=11,
               bold=True, color=TEAL)
        d.text(s, Inches(9.05), yy + Inches(0.33), Inches(3.6), Inches(0.6), f"{x['share_of_group_variance'] * 100:.1f}%",
               size=36 if n_ <= 2 else 28, bold=True, color=NAVY)
        d.text(s, Inches(9.05), yy + Inches(bh - 0.42), Inches(3.6), Inches(0.4),
               f"of the shortfall · {sm(x['operating_result']['variance'])} ({sp_(x['operating_result']['variance_pct'])})",
               size=11, color=GREY)
    d.box(s, Inches(0.5), Inches(5.9), Inches(12.33), Inches(0.95), fill=LIGHT, name="Entities takeaway")
    d.text(s, Inches(0.7), Inches(5.95), Inches(12.0), Inches(0.85), com["sections"]["entities"], size=14,
           anchor=MSO_ANCHOR.MIDDLE)

    # revenue & GP drivers
    rg = com["sections"]["revenue_gp"]
    s = d.slide("Revenue & gross profit | Group", T["revenue_gp"], notes=rg["overview"])
    cat = [x for x in cons["revenue_by_entity_category"] if not x["eliminated"]]
    cat.sort(key=lambda x: x["gross_profit"]["variance"])
    d.text(s, Inches(0.5), Inches(1.45), Inches(6), Inches(0.35), "GROSS PROFIT VARIANCE BY CATEGORY, AED K", size=12,
           bold=True, color=TEAL)
    d.variance_bars(s, Inches(0.5), Inches(1.8), Inches(6.2), Inches(5.0),
                    [f"{x['category']} ({x['entity_name'].split()[0]})" for x in cat],
                    [x["gross_profit"]["variance"] / 1e3 for x in cat], name="GP by category", size=11)
    d.text(s, Inches(7.0), Inches(1.45), Inches(5.8), Inches(0.35), "TOP 5 GROUP GROSS PROFIT DRIVERS", size=12,
           bold=True, color=TEAL)
    rows = [["Item", "Entity", "Var. AED k"]]
    cc = {}
    for dd in cons["drivers"]["gross_profit"]:
        rows.append([dd["item"], dd["entity_name"], k(dd["variance"])])
        cc[(len(rows) - 1, 2)] = col(dd["variance"])
    gt = d.table(s, Inches(7.0), Inches(1.8), Inches(5.83), rows, [3.0, 1.8, 1.0], size=12, color_cells=cc,
                 row_h=0.42, name="Group GP drivers")
    for r in range(len(rows)):
        gt.table.cell(r, 1).text_frame.paragraphs[0].alignment = PP_ALIGN.LEFT
    d.box(s, Inches(7.0), Inches(4.6), Inches(5.83), Inches(2.25), fill=LIGHT, name="Revenue GP takeaway")
    d.bullets(s, Inches(7.2), Inches(4.7), Inches(5.5), Inches(2.1),
              [rg["overview"]] + [f"{short_name(x['item'])}: {x['text']}" for x in rg["drivers"]
                                  if x["area"] == "gross_profit"][:2], size=12, space=4)

    # opex
    s = d.slide("Operating costs | Group", T["costs"], notes=com["sections"]["costs"])
    ga = sorted(cons["ga_by_group_account"], key=lambda x: x["variance"])[:6]
    d.text(s, Inches(0.5), Inches(1.45), Inches(6), Inches(0.35), "G&A BY GROUP ACCOUNT – VARIANCE, AED K", size=12,
           bold=True, color=TEAL)
    d.variance_bars(s, Inches(0.5), Inches(1.8), Inches(6.2), Inches(3.5), [x["name"] for x in ga],
                    [x["variance"] / 1e3 for x in ga], name="Group G&A variance", size=11)
    ghc = {int(x["cost_center"]): x for x in ((cons.get("balance_sheet") or {}).get("headcount") or {})
           .get("by_department", [])}
    em = bool(ghc)
    rows = [["Payroll by entity", "HC act", "HC bud"] + (["Emirati"] if em else []) + ["Cost AED k", "Variance"]]
    cc = {}
    vc = len(rows[0]) - 1
    for x in cons["payroll_by_entity"]:
        e = ghc.get(int(x["entity"]))
        rows.append([x["entity_name"], str(x["closing_headcount"]["actual"]), str(x["closing_headcount"]["budget"])]
                    + ([f"{e['emirati']} ({e['emirati'] / e['total'] * 100:.0f}%)" if e else "–"] if em else [])
                    + [k(x["actual"]), k(x["variance"])])
        cc[(len(rows) - 1, vc)] = col(x["variance"])
    gp_ = G["payroll"]
    hct = (cons.get("balance_sheet") or {}).get("headcount") or {}
    rows.append(["Group", str(sum(x["closing_headcount"]["actual"] for x in cons["payroll_by_entity"])),
                 str(sum(x["closing_headcount"]["budget"] for x in cons["payroll_by_entity"]))]
                + ([f"{hct['emirati']} ({hct['emirati_pct']:.1f}%)"] if em else [])
                + [k(gp_["actual"]), k(gp_["variance"])])
    cc[(len(rows) - 1, vc)] = col(gp_["variance"])
    d.table(s, Inches(7.0), Inches(1.8), Inches(5.83), rows,
            [1.9, 0.7, 0.7, 1.1, 1.0, 0.9] if em else [2.2, 0.8, 0.8, 1.1, 1.0], size=12 if em else 13,
            color_cells=cc, bold_rows=(len(rows) - 1,), row_h=0.45, name="Payroll by entity")
    d.box(s, Inches(0.5), Inches(5.55), Inches(12.33), Inches(1.3), fill=LIGHT, name="Costs takeaway")
    d.text(s, Inches(0.7), Inches(5.6), Inches(12.0), Inches(1.2), com["sections"]["costs"], size=14,
           anchor=MSO_ANCHOR.MIDDLE)

    # eliminations & review
    if bsv:   # group balance sheet, cash flow and working capital (after intercompany elimination)
        bs_slides(d, bsv, "Group")
    s = d.slide("Eliminations & group review | Group", T["eliminations"],
                notes=com["sections"]["review"])
    ic = cons["ic_reconciliation"][0]
    rows = [["Intercompany, AED", "Seller", "Buyer", "Difference"],
            ["Sales / purchases YTD", f"{ic['seller_sales']:,.0f}", f"{ic['buyer_purchases']:,.0f}",
             f"{ic['difference']:,.0f}"],
            ["Receivable / payable", f"{ic['seller_receivable']:,.0f}", f"{ic['buyer_payable']:,.0f}",
             f"{ic['balance_difference']:,.0f}"]]
    d.table(s, Inches(0.5), Inches(1.55), Inches(6.0), rows, [2.4, 1.2, 1.2, 1.1], size=13, row_h=0.45,
            name="IC reconciliation")
    d.text(s, Inches(0.5), Inches(3.05), Inches(6.0), Inches(0.8), com["sections"]["eliminations"], size=13, color=GREY)
    d.text(s, Inches(0.5), Inches(3.9), Inches(6), Inches(0.35), "GROUP REVIEW CHECKS (FINAL RUN)", size=12, bold=True,
           color=TEAL)
    for i, c in enumerate(cons["review"]["checks"]):
        yy = Inches(4.3 + i * 0.42)
        dot = s.shapes.add_shape(MSO_SHAPE.OVAL, Inches(0.55), yy + Inches(0.07), Inches(0.22), Inches(0.22))
        dot.fill.solid(); dot.fill.fore_color.rgb = GREEN if c["status"] == "PASS" else RED; dot.line.fill.background()
        d.text(s, Inches(0.9), yy, Inches(5.7), Inches(0.4), c["check"], size=12)
    d.text(s, Inches(7.0), Inches(1.45), Inches(5.8), Inches(0.35), "ISSUES RAISED BY FAI AND RESOLVED", size=12,
           bold=True, color=TEAL)
    rows = [["ID", "Entity", "Issue", "Status"]]
    for r in cons["review"]["resolution_log"]:
        rows.append([r["id"], r["entity_name"], r["title"], r["status"]])
    gt = d.table(s, Inches(7.0), Inches(1.8), Inches(5.83), rows, [0.5, 1.2, 3.3, 0.9], size=11, row_h=0.62,
                 name="Resolution log")
    for r in range(len(rows)):
        for c in (1, 2):
            gt.table.cell(r, c).text_frame.paragraphs[0].alignment = PP_ALIGN.LEFT
        if r:
            gt.table.cell(r, 3).text_frame.paragraphs[0].runs[0].font.color.rgb = GREEN
            gt.table.cell(r, 3).text_frame.paragraphs[0].runs[0].font.bold = True
    d.box(s, Inches(7.0), Inches(5.15), Inches(5.83), Inches(1.7), fill=LIGHT, name="Review takeaway")
    d.text(s, Inches(7.2), Inches(5.2), Inches(5.5), Inches(1.6), com["sections"]["review"], size=14,
           anchor=MSO_ANCHOR.MIDDLE)
    if bsv:
        bs_appendix(d, bsv, "Group")
    d.save(out)
    return d.n


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "sub":
        pkg = json.loads(Path(sys.argv[2]).read_text())
        com = json.loads(Path(sys.argv[3]).read_text())
        print("slides:", sub_deck(pkg, com, Path(sys.argv[4])))
    else:
        cons = json.loads(Path(sys.argv[2]).read_text())
        com = json.loads(Path(sys.argv[3]).read_text())
        rev1 = json.loads(Path(sys.argv[4]).read_text())
        print("slides:", group_deck(cons, com, rev1, Path(sys.argv[5])))
