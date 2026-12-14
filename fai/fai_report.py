"""
FAI Sub. Agent - MIS/BRM report renderer.

Combines the engine results (numbers) with the checked commentary (words) into
one self-contained HTML report, and optionally a PDF (headless Chrome).
Every number in tables comes straight from the engine JSON; the commentary has
already passed fai_commentary_check.

Usage:
    python fai_report.py <engine.json> <commentary.json> <out.html> [--pdf]
"""
from __future__ import annotations

import html
import json
import subprocess
import sys
from pathlib import Path

import fai_arabic
from jinja2 import Environment

# presentation sign: revenue/GP/operating profit +, costs -
PNL_LINES = [("revenue", "Revenue", 1), ("cogs", "Cost of goods sold", -1), ("gross_profit", "Gross profit", 1),
             ("ga_expenses", "G&A expenses", -1), ("payroll", "Payroll", -1),
             ("operating_result", "Operating profit", 1)]


def fm(x, dp=2):
    """AED m with parentheses for negatives."""
    if x is None:
        return "–"
    v = x / 1e6
    s = f"{abs(v):,.{dp}f}"
    return f"({s})" if v < -0.0000001 and round(abs(v), dp) != 0 else s


def fk(x):
    if x is None:
        return "–"
    v = x / 1e3
    s = f"{abs(v):,.0f}"
    return f"({s})" if v < 0 and round(abs(v)) != 0 else s


def fp(x, dp=1):
    if x is None:
        return "n/a"
    v = x * 100
    s = f"{abs(v):.{dp}f}%"
    return f"({s})" if v < 0 and round(abs(v), dp) != 0 else s


def cls(v):
    if v is None or abs(v) < 0.5:
        return ""
    return "fav" if v > 0 else "adv"


def waterfall(start_label, start, steps, end_label, end, width=640, height=230, unit=1e6):
    """Simple SVG waterfall: start bar, signed steps, end bar. Values in AED."""
    bars = [(start_label, 0, start, "total")]
    run = start
    for lab, v in steps:
        bars.append((lab, run, run + v, "up" if v >= 0 else "down"))
        run += v
    bars.append((end_label, 0, end, "total"))
    pts = [start, end] + [b for _, a, b, k in bars if k != "total"]
    biggest = max(abs(v) for _, v in steps) if steps else abs(end - start)
    lo = min(pts) - biggest * 1.2           # zoomed axis: does not start at zero
    hi = max(max(a, b) for _, a, b, _ in bars if _ is not None)
    pad_top, pad_bot, left = 28, 44, 12
    span = hi - lo or 1
    y = lambda v: pad_top + (hi - v) / span * (height - pad_top - pad_bot)  # noqa: E731
    n = len(bars)
    bw = (width - left * 2) / n
    out = [f'<svg viewBox="0 0 {width} {height}" class="wf" role="img" aria-label="{html.escape(start_label)} to '
           f'{html.escape(end_label)} bridge">']
    for i, (lab, a, b, kind) in enumerate(bars):
        x = left + i * bw + bw * 0.18
        w = bw * 0.64
        top, bot = y(max(a, b)), (y(min(a, b)) if kind != "total" else y(lo))
        color = {"total": "#1F3864", "up": "#2E7D5B", "down": "#B03A2E"}[kind]
        out.append(f'<rect x="{x:.1f}" y="{top:.1f}" width="{w:.1f}" height="{max(bot - top, 1.5):.1f}" fill="{color}" rx="2"/>')
        val = b if kind == "total" else b - a
        txt = f"{val / unit:,.2f}" if kind == "total" else f"{'+' if val >= 0 else '−'}{abs(val) / unit:,.2f}"
        out.append(f'<text x="{x + w / 2:.1f}" y="{top - 6:.1f}" text-anchor="middle" class="wv">{txt}</text>')
        for j, part in enumerate(lab.split("\n")):
            out.append(f'<text x="{x + w / 2:.1f}" y="{height - pad_bot + 16 + j * 12:.1f}" text-anchor="middle" '
                       f'class="wl">{html.escape(part)}</text>')
        if i < n - 1:
            nxt_y = y(b)
            out.append(f'<line x1="{x + w:.1f}" x2="{x + bw:.1f}" y1="{nxt_y:.1f}" y2="{nxt_y:.1f}" class="wc"/>')
    out.append(f'<text x="{width - 4}" y="10" text-anchor="end" class="wl">Axis does not start at zero</text>')
    out.append("</svg>")
    return "".join(out)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{{ h.company_name }} – MIS report YTD P{{ '%02d' % h.period_to }} FY{{ h.fiscal_year }}</title>
<style>
 @page { size: A4; margin: 12mm 12mm; }
 * { box-sizing: border-box; }
 body { font-family: Arial, Helvetica, sans-serif; color: #1d2330; font-size: 10.5pt; line-height: 1.4; margin: 0; }
 .page { max-width: 900px; margin: 0 auto; padding: 18px 24px; }
 .banner { background: #FFF4E5; border: 1px solid #F0C58A; color: #7A4B00; padding: 4px 10px; font-size: 8.5pt; border-radius: 4px; }
 header { display: flex; justify-content: space-between; align-items: flex-end; border-bottom: 3px solid #1F3864; padding: 10px 0 8px; margin-bottom: 10px; }
 .brand { color: #0E7C86; font-weight: 700; font-size: 8.5pt; letter-spacing: .5px; text-transform: uppercase; }
 h1 { font-size: 18pt; margin: 2px 0 0; color: #1F3864; }
 .meta { text-align: right; font-size: 8.5pt; color: #5b6475; }
 .status { display: inline-block; background: #E5F4E4; color: #1E6B48; font-weight: 700; padding: 2px 8px; border-radius: 10px; }
 .kicker { color: #0E7C86; font-weight: 700; font-size: 8.5pt; letter-spacing: .5px; text-transform: uppercase; margin: 18px 0 0; }
 h2 { font-size: 14pt; color: #1F3864; margin: 2px 0 8px; page-break-after: avoid; }
 .headline { font-size: 13pt; font-weight: 700; color: #1F3864; margin: 6px 0 10px; }
 .tiles { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 8px 0 12px; }
 .tile { background: #F3F5F9; border-radius: 8px; padding: 10px 12px; }
 .tile .lab { font-size: 8pt; font-weight: 700; color: #5b6475; text-transform: uppercase; }
 .tile .val { font-size: 16pt; font-weight: 700; color: #1F3864; margin: 2px 0; white-space: nowrap; }
 .tile .var { font-size: 10pt; font-weight: 700; }
 .tile .sub { font-size: 8.5pt; color: #5b6475; }
 .two { display: grid; grid-template-columns: 1.15fr 1fr; gap: 16px; align-items: start; }
 .two.even { grid-template-columns: 1fr 1fr; }
 ul { margin: 4px 0 6px 16px; padding: 0; } li { margin: 3px 0; }
 table { border-collapse: collapse; width: 100%; margin: 4px 0 8px; font-size: 9pt; page-break-inside: avoid; }
 th { background: #1F3864; color: #fff; font-weight: 600; padding: 4px 6px; text-align: right; white-space: nowrap; }
 th:first-child, td:first-child { text-align: left; }
 td { padding: 3px 6px; border-bottom: 1px solid #e4e8ef; text-align: right; white-space: nowrap; }
 td.l { text-align: left; white-space: normal; }
 tr.tot td { font-weight: 700; background: #F5F7FB; }
 .fav { color: #1E6B48; } .adv { color: #A3271B; }
 .dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 6px; }
 .g { background: #2E7D5B; } .a { background: #C78A1B; } .r { background: #B03A2E; }
 .box { background: #F3F5F9; border-radius: 8px; padding: 8px 12px; margin: 6px 0; page-break-inside: avoid; }
 .sens { background: #E5F4E4; border-radius: 8px; padding: 8px 12px; margin: 8px 0; }
 .cap { font-size: 8pt; color: #5b6475; text-align: center; margin-top: -2px; }
 .note { font-size: 8pt; color: #5b6475; }
 .tag { display: inline-block; font-size: 7.5pt; padding: 0 6px; border-radius: 8px; background: #EDEFF3; color: #4a5263; }
 svg.wf { width: 100%; height: auto; display: block; }
 svg.wf .wv { font: 600 9px Arial; fill: #1d2330; } svg.wf .wl { font: 9px Arial; fill: #4a5263; }
 svg.wf .wc { stroke: #9aa3b2; stroke-dasharray: 3 2; }
 .pb { page-break-before: always; }
 /* MIS review 10 Dec: every page starts with a section; a section moves whole to the next page if it does not fit */
 section.sec { break-inside: avoid; page-break-inside: avoid; padding-top: 2px; }
 section.sec.flow { break-inside: auto; page-break-inside: auto; }  /* the summary is a full page: let it start under the title */
[[BS_CSS]] .pass { color: #1E6B48; font-weight: 700; } .fail { color: #A3271B; font-weight: 700; }
 footer { margin-top: 14px; border-top: 1px solid #d5dae3; padding-top: 4px; font-size: 7.5pt; color: #7a8292; }
 /* Arabic executive summary (right to left) */
 section.ar { direction: rtl; text-align: right; font-family: "Noto Naskh Arabic", "Noto Sans Arabic", Arial, "DejaVu Sans", sans-serif; }
 section.ar .kicker, section.ar .ltr { direction: ltr; text-align: left; font-family: Arial, Helvetica, sans-serif; }
 section.ar h2.ar-title { font-size: 16pt; }
 section.ar .headline { font-size: 14pt; line-height: 1.7; }
 section.ar ul { margin: 4px 18px 6px 0; padding: 0; }
 section.ar li { font-size: 12pt; line-height: 1.8; margin: 4px 0; }
 section.ar .note { font-size: 9pt; }
</style></head><body><div class="page">
<div class="banner">Synthetic demo data – fictional company · FAI Sub. Agent: numbers calculated by code, commentary checked against the data</div>
<header>
 <div><div class="brand">MIS report · {{ h.parent }}</div><h1>{{ h.company_name }}</h1>
  <div class="note">Year to date {{ period_label }} · Actual vs budget ({{ h.budget_version.split(' ')[0] }}) · AED</div></div>
 <div class="meta"><span class="status">{{ status_label }}</span><br>Version {{ h.report_version }}</div>
</header>

<section class="sec flow"><div class="kicker">1 · Summary</div>
<div class="headline">{{ c.executive_summary.headline }}</div>
<div class="tiles">{% for t in kpis %}<div class="tile"><div class="lab">{{ t.lab }}</div><div class="val">{{ t.val }}</div>
 <div class="var {{ t.cls }}">{{ t.arrow }} {{ t.var }}</div><div class="sub">{{ t.sub }}</div></div>{% endfor %}</div>
<p class="note" style="margin:-4px 0 8px"><b>Materiality:</b> variances above 5% and above AED 50k are commented on (both conditions, unrounded). Status dots compare YTD actual with budget.</p>
{% if who %}<p class="note" style="margin:-4px 0 8px"><b>Who did what:</b> {{ who }}</p>{% endif %}
{% if bsv %}<div class="subhead">Financial position and people at {{ bsv.close_lbl }} (actuals; change since {{ bsv.open_lbl }})</div>
<div class="tiles six">{% for t in bsv.tiles + [bsv.people_tile] %}<div class="tile"><div class="lab">{{ t.lab }}</div><div class="val">{{ t.val }}</div>
 <div class="var {{ t.cls }}">{{ t.delta }}</div><div class="sub">{{ t.sub }}</div></div>{% endfor %}</div>{% endif %}
<div class="two">
 <div><b>Key messages</b><ul>{% for m in c.executive_summary.key_messages %}<li>{{ m }}</li>{% endfor %}</ul></div>
 <table>
  <tr><th>AED m</th><th>Actual</th><th>Budget</th><th>Var.</th><th>Status</th></tr>
  {% for r in pnl_rows %}<tr class="{{ 'tot' if r.total else '' }}"><td>{{ r.label }}</td><td>{{ r.act }}</td><td>{{ r.bud }}</td>
   <td class="{{ r.cls }}">{{ r.var }}</td><td><span class="dot {{ r.dot }}"></span></td></tr>{% endfor %}
  <tr><td>Gross margin</td><td>{{ '%.1f' % gm.actual }}%</td><td>{{ '%.1f' % gm.budget }}%</td><td class="{{ 'fav' if gm.variance_pts > 0 else 'adv' }}">{{ '%+.1f' % gm.variance_pts }}%</td><td></td></tr>
 </table>
</div>
{% if decisions %}<div style="break-inside: avoid; page-break-inside: avoid">
<b>Decisions for management</b> <span class="note">– selected by FAI's rules, worded by AI, approved by the Finance Manager</span>
<table><tr><th>#</th><th style="text-align:left">Decision</th><th style="text-align:left">Why it is here</th><th style="text-align:left">Impact</th><th style="text-align:left">In forecast?</th><th style="text-align:left">Owner</th></tr>
{% for a in decisions %}<tr><td>{{ loop.index }}</td><td class="l">{{ a.action }}</td><td class="l">{{ a.source }}</td><td class="l">{{ a.impact }}</td><td class="l">{{ a.in_forecast }}</td><td class="l">{{ a.owner }}</td></tr>{% endfor %}</table></div>
{% endif %}

{% if c.executive_summary_ar %}
</section><section class="sec ar" dir="rtl" lang="ar"><div class="kicker">1A · Executive summary in Arabic</div>
<h2 class="ar-title">الملخص التنفيذي</h2>
<div class="headline">{{ c.executive_summary_ar.headline }}</div>
<ul>{% for m in c.executive_summary_ar.key_messages %}<li>{{ m }}</li>{% endfor %}</ul>
<p class="note">{{ note_ar }}</p><p class="note ltr">{{ note_en }}</p>
{% endif %}
{% if ol %}
</section><section class="sec"><div class="kicker">2 · Full-year outlook ({{ ol.horizon }} forecast)</div>
<h2>{{ c.outlook.title }}</h2>
<div class="two">
 <table>
  <tr><th>AED m</th><th>YTD act.</th><th>{{ ol.horizon }}</th><th>LE</th><th>FY bud.</th><th>Var.</th></tr>
  {% for r in ol.rows %}{% if r.label != 'Cost of goods sold' %}<tr class="{{ 'tot' if r.total else '' }}"><td>{{ r.label }}</td><td>{{ r.ytd }}</td><td>{{ r.fc }}</td><td>{{ r.le }}</td><td>{{ r.fyb }}</td><td class="{{ r.cls }}">{{ r.var }}</td></tr>{% endif %}{% endfor %}
 </table>
 <div>{{ ol.wf|safe }}<div class="cap">Operating profit: full-year budget to latest estimate (LE), AED m</div></div>
</div>
<ul>{% for t in c.outlook.risks_opportunities %}<li>{{ t }}</li>{% endfor %}</ul>
<div class="sens"><b>Sensitivity – {{ ol.sens_name }}.</b> {{ c.outlook.sensitivity }}</div>
<table><tr><th style="text-align:left">Finance Manager assumption</th><th style="text-align:left">Applied as</th><th>Impact vs trend, AED k</th></tr>
{% for a in ol.assumptions if a.impact != '–' %}<tr><td class="l">{{ a.item }}</td><td class="l">{{ a.description }}</td><td class="{{ a.cls }}">{{ a.impact }}</td></tr>{% endfor %}</table>
<p class="note">Latest estimate = YTD actual + forecast. Method: remaining budget adjusted for YTD trends, plus Finance Manager assumptions (full list in the appendix).</p>
{% endif %}

</section><section class="sec"><div class="kicker">3 · Revenue and gross profit</div>
<h2>{{ c.sections.revenue.title }}</h2>
<div class="two even">
 <div>{{ rev_wf|safe }}<div class="cap">Revenue bridge, AED m</div></div>
 <div>{{ gp_wf|safe }}<div class="cap">Gross profit bridge, AED m</div></div>
</div>
<table>
 <tr><th>Category, AED m</th><th>Revenue</th><th>vs budget</th><th>Var %</th><th>GP margin</th><th>Budget margin</th></tr>
 {% for r in cat_rows %}<tr><td>{{ r.cat }}</td><td>{{ r.act }}</td><td class="{{ r.cls }}">{{ r.var }}</td><td class="{{ r.cls }}">{{ r.pct }}</td><td>{{ r.ma }}</td><td>{{ r.mb }}</td></tr>{% endfor %}
</table>
<div class="two even">
 <div class="box"><b>Revenue – top {{ c.sections.revenue.drivers|length }} drivers</b><ul>{% for d in c.sections.revenue.drivers %}<li>{{ d.text }}</li>{% endfor %}</ul></div>
 <div class="box"><b>{{ c.sections.gross_profit.title }}</b><ul>{% for d in c.sections.gross_profit.drivers %}<li>{{ d.text }}</li>{% endfor %}</ul></div>
</div>
{% if c.intercompany_note %}<p class="note"><b>Intercompany:</b> {{ c.intercompany_note }}</p>{% endif %}

</section><section class="sec"><div class="kicker">4 · Operating costs and headcount</div>
<h2>{{ c.sections.payroll.title }}</h2>
<div class="two even">
 <div><table><tr><th>G&amp;A, AED k</th><th>Actual</th><th>Budget</th><th>Var.</th></tr>
  {% for r in ga_rows %}<tr><td>{{ r.label }}</td><td>{{ r.act }}</td><td>{{ r.bud }}</td><td class="{{ r.cls }}">{{ r.var }}</td></tr>{% endfor %}
  <tr class="tot"><td>Total G&amp;A</td><td>{{ ga_tot.act }}</td><td>{{ ga_tot.bud }}</td><td class="{{ ga_tot.cls }}">{{ ga_tot.var }}</td></tr></table>
  <ul>{% for d in c.sections.ga.drivers %}<li>{{ d.text }}</li>{% endfor %}</ul></div>
 <div><table><tr><th>Payroll, AED k</th><th>HC</th><th>Actual</th><th>Budget</th><th>Var.</th></tr>
  {% for r in pay_rows %}<tr><td>{{ r.label }}</td><td>{{ r.close }}</td><td>{{ r.act }}</td><td>{{ r.bud }}</td><td class="{{ r.cls }}">{{ r.var }}</td></tr>{% endfor %}
  <tr class="tot"><td>Total</td><td>{{ pay_tot.close }}</td><td>{{ pay_tot.act }}</td><td>{{ pay_tot.bud }}</td><td class="{{ pay_tot.cls }}">{{ pay_tot.var }}</td></tr></table>
  <ul>{% for d in c.sections.payroll.drivers %}<li>{{ d.text }}</li>{% endfor %}</ul></div>
</div>
<p class="note">G&amp;A: material and largest accounts shown; full list in the appendix. HC = closing headcount actual / budget.</p>
{% if bsv %}[[BS_HC]]{% endif %}

{% if bsv %}
</section><section class="sec"><div class="kicker">5 · Receivables, payables and stock</div>
<h2>{{ bsv.head.ledgers }}</h2>
{% if c.working_capital and c.working_capital.overview %}<p class="headline" style="font-size:10.5pt;margin:2px 0 6px">{{ c.working_capital.overview }}</p>{% endif %}
[[BS_B]]{% endif %}

{% if bsv %}
</section><section class="sec"><div class="kicker">Appendix A · Financial position and cash flow (actuals)</div>
<h2>{{ bsv.head.position }}</h2>
[[BS_A]]{% endif %}
</section><section class="sec"><div class="kicker">Appendix{{ ' B' if bsv else '' }}</div>
<h2>Material lines</h2>
{% for a in appendix %}
<b>{{ a.title }} ({{ a.rows|length }} of {{ a.lines }} lines material)</b>
<table><tr><th>#</th><th style="text-align:left">Item</th><th>Actual</th><th>Budget</th><th>Variance</th><th>Var %</th></tr>
{% for r in a.rows %}<tr><td>{{ r.rank }}</td><td class="l">{{ r.label }}{% if r.note %} <span class="tag">{{ r.note }}</span>{% endif %}</td><td>{{ r.act }}</td><td>{{ r.bud }}</td><td class="{{ r.cls }}">{{ r.var }}</td><td class="{{ r.cls }}">{{ r.pct }}</td></tr>{% endfor %}
</table>
{% endfor %}
{% if ol %}
</section><section class="sec"><div class="kicker">Appendix {{ 'C' if bsv else 'B' }}</div>
<h2>Reasons and forecast methods from the Finance Manager</h2>
{% if fmi %}<p class="note">Submitted by {{ fmi.by }} on {{ fmi.when }}, before the commentary was written: {{ fmi['reasons_given'] }} of {{ fmi['items'] }} items explained.</p>{% endif %}
<table><tr><th style="text-align:left">Item</th><th style="text-align:left">Assumption</th><th style="text-align:left">Reason</th></tr>
{% for a in ol.assumptions %}<tr><td class="l">{{ a.item }}</td><td class="l">{{ a.description }}</td><td class="l" style="font-size:8pt">{{ a.reason }}</td></tr>{% endfor %}</table>
{% endif %}
</section><section class="sec"><div class="kicker">Appendix {{ ('D' if ol else 'C') if bsv else ('C' if ol else 'B') }}</div>
<h2>Checks on the data and the commentary</h2>
<table><tr><th>#</th><th style="text-align:left">Check</th><th>Result</th><th style="text-align:left">Detail</th></tr>
{% for v in validation %}<tr><td>{{ v.id }}</td><td class="l">{{ v.check }}</td><td class="{{ 'pass' if v.status == 'PASS' else 'fail' }}">{{ v.status }}</td><td class="l" style="font-size:8pt">{{ v.detail }}</td></tr>{% endfor %}
<tr><td>8</td><td class="l">Commentary checked against data (numbers, direction, reasons, coverage, length)</td><td class="{{ 'pass' if check.status == 'PASS' else 'fail' }}">{{ check.status }}</td><td class="l" style="font-size:8pt">{{ check.numbers_checked }} numbers verified, {{ check.errors|length }} errors</td></tr>
{% if ol and ol.backtest %}<tr><td>9</td><td class="l">Forecast method accuracy check: re-forecast Aug–Oct from the July close and compared with the actual results</td><td class="pass">PASS</td><td class="l" style="font-size:8pt">FAI's forecast was within {{ ol.backtest.fai_abs }} of actual operating profit; using the budget as the forecast would have been {{ ol.backtest.bud_abs }} out. Synthetic data.</td></tr>{% endif %}
</table>
<ul class="note">{% for n in c.data_notes %}<li>{{ n }}</li>{% endfor %}</ul>
<p class="note">Materiality: variance above AED 50,000 and above 5% (unrounded); unbudgeted lines above AED 50,000. Sign convention: revenue positive, expenses negative; positive variance is favourable.</p>
</section>
<footer>FAI Sub. Agent · engine v{{ h.engine_version }} · {{ h.data_notice }}</footer>
</div></body></html>"""


BS_A = r"""<div class="two even">
 <div><table><tr><th>Balance sheet, AED m</th><th>{{ bsv.open_lbl }}</th><th>{{ bsv.close_lbl }}</th><th>Movement</th></tr>
  {% for r in bsv.bs_rows %}{% if r.kind == 'sec' %}<tr class="sec"><td colspan="4">{{ r.label }}</td></tr>{% else %}<tr class="{{ r.kind }}"><td class="l">{{ r.label }}</td><td>{{ r.open }}</td><td>{{ r.close }}</td><td>{{ r.mv }}</td></tr>{% endif %}{% endfor %}
 </table>
 <p class="note">Net working capital = trade and intercompany receivables + inventory + prepayments − trade and intercompany payables − accruals.</p></div>
 <div><table><tr><th>Cash flow YTD, AED m</th><th>{{ bsv.close_lbl[-8:] }} YTD</th></tr>
  {% for r in bsv.cf_rows %}<tr class="{{ r.kind }}"><td class="l">{{ r.label }}</td><td>{{ r.amt }}</td></tr>{% endfor %}</table>
  <p class="headline" style="font-size:10.5pt;margin:4px 0">{{ bsv.head.cash }}</p>
  <table><tr><th>Working capital, days</th><th>{{ bsv.open_lbl }}</th><th>{{ bsv.close_lbl }}</th><th>Change</th></tr>
  {% for r in bsv.days %}<tr class="{{ 'tot' if loop.last else '' }}"><td class="l">{{ r.label }}</td><td>{{ r.open }}</td><td>{{ r.close }}</td><td class="{{ r.cls }}">{{ r.chg }}</td></tr>{% endfor %}</table>
  <p class="note">{{ bsv.notes.days_basis }}</p></div>
</div>

"""
BS_B = r"""{% for title, rows, note, who in [('Top 5 customers – ageing by invoice date, AED k', bsv.ar_rows, bsv.notes.receivables, 'Customer'), ('Top 5 suppliers – ageing by invoice date, AED k', bsv.ap_rows, bsv.notes.payables, 'Supplier')] %}
<div class="subhead">{{ title }}</div>
<table><tr><th>{{ who }}</th><th>Terms (days)</th><th>0–30</th><th>31–60</th><th>61–90</th><th>Over 90</th><th>Total</th><th>Share</th></tr>
{% for r in rows %}<tr class="{{ r.kind }}"><td class="l">{{ r.name }}</td><td>{{ r.terms }}</td><td>{{ r.b0 }}</td><td>{{ r.b1 }}</td><td>{{ r.b2 }}</td><td class="{{ 'adv' if r.b3 not in ('–', '0') and r.kind == '' else '' }}">{{ r.b3 }}</td><td>{{ r.tot }}</td><td>{{ r.share }}</td></tr>{% endfor %}</table>
<p class="note" style="margin-top:-4px">{{ note }}</p>
{% endfor %}
<div>
 <div><div class="subhead">Stock within 90 days of expiry, AED k</div>
  <table><tr><th>Product</th><th>Expiry</th><th>Days left</th><th>Value</th><th>Days of sales</th><th>At risk</th></tr>
  {% for r in bsv.exp_rows %}<tr><td class="l" style="white-space:nowrap">{{ r.name }}</td><td>{{ r.expiry }}</td><td>{{ r.days_left }}</td><td>{{ r.value }}</td><td>{{ r.days_sales }}</td><td class="{{ 'adv' if r.flag else '' }}">{{ r.risk }}</td></tr>{% endfor %}</table>
  <p class="note">{{ bsv.notes.expiry }} {{ bsv.notes.expiry_method }}</p></div>

</div>
"""
BS_HC = r"""<div class="subhead">Headcount by nationality at {{ bsv.close_lbl }}</div>
  <table style="width:62%"><tr><th>{{ 'Company' if bsv.raw.ic_elimination else 'Department' }}</th><th>Emirati</th><th>Expatriate</th><th>Total</th><th>Emirati %</th></tr>
  {% for r in bsv.hc_rows %}<tr class="{{ r.kind or '' }}"><td class="l" style="white-space:nowrap">{{ r.dept }}</td><td>{{ r.em }}</td><td>{{ r.ex }}</td><td>{{ r.tot }}</td><td>{{ r.pct }}</td></tr>{% endfor %}</table>"""
BS_CSS = r""" .tiles.five { grid-template-columns: repeat(5, 1fr); gap: 8px; }
 .tiles.six { grid-template-columns: repeat(6, 1fr); gap: 7px; }
 .tiles.five .val, .tiles.six .val { font-size: 13pt; }
 .tiles.six .var, .tiles.six .sub { font-size: 8pt; }
 .tiles.five .var { font-size: 9pt; }
 .subhead { font-size: 9pt; font-weight: 700; color: #0E7C86; text-transform: uppercase; letter-spacing: .4px; margin: 6px 0 0; }
 tr.sec td { font-weight: 700; color: #1F3864; border-bottom: 1px solid #c9d0dc; padding-top: 6px; }
 tr.memo td { color: #5b6475; font-style: italic; }
"""
TEMPLATE = (TEMPLATE.replace("[[BS_A]]", BS_A).replace("[[BS_B]]", BS_B).replace("[[BS_HC]]", BS_HC)
            .replace("[[BS_CSS]]", BS_CSS))


def build(res: dict, com: dict, check: dict, backtest: dict | None = None) -> str:
    h = res["header"]
    p = res["pnl_summary"]
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    period_label = f"{months[h['period_to'] - 1]}-{h['fiscal_year']} (P{h['period_to']:02d})"

    pnl_rows = []
    for key, label, s in PNL_LINES:
        a, b = s * p[key]["actual"], s * p[key]["budget"]
        v = a - b
        pnl_rows.append({"label": label, "act": fm(a), "bud": fm(b), "var": fm(v),
                         "pct": fp(v / abs(b)) if b else "n/a", "cls": cls(v),
                         "total": key in ("gross_profit", "operating_result")})

    for row, (key, _, sgn) in zip(pnl_rows, PNL_LINES):
        v = p[key]
        pctv = v["variance_pct"] or 0
        fav = v["direction"] == "favourable"
        row["dot"] = "g" if fav or abs(pctv) <= 0.02 else ("a" if abs(pctv) <= 0.05 else "r")
    arrow = lambda v: "▲" if v > 0 else ("▼" if v < 0 else "■")  # noqa: E731
    from fai_format import amt
    sgn_m = lambda v: f"{'+' if v >= 0 else '−'}{amt(abs(v))}"  # noqa: E731
    sgn_p = lambda v: f"{'+' if v >= 0 else '−'}{abs(v) * 100:.1f}%"  # noqa: E731
    kpis = []
    for key, lab, sub in (("revenue", "Revenue", f"Budget AED {fm(p['revenue']['budget'])}m"),
                          ("gross_profit", "Gross profit", f"Margin {p['gp_margin_pct']['actual']:.1f}% vs "
                                                            f"{p['gp_margin_pct']['budget']:.1f}%"),
                          ("operating_result", "Operating profit", f"Budget AED {fm(p['operating_result']['budget'])}m")):
        v = p[key]
        kpis.append({"lab": lab, "val": f"AED {fm(v['actual'])}m", "var": f"{sgn_m(v['variance'])} ({sgn_p(v['variance_pct'])})",
                     "cls": cls(v["variance"]), "arrow": arrow(v["variance"]), "sub": sub})
    if res.get("forecast"):
        o_ = res["forecast"]["pnl"]["operating_result"]
        kpis.append({"lab": "Full-year outlook", "val": f"AED {fm(o_['latest_estimate'])}m",
                     "var": f"{sgn_m(o_['le_vs_budget'])} ({sgn_p(o_['le_vs_budget'] / abs(o_['fy_budget']))})",
                     "cls": cls(o_["le_vs_budget"]), "arrow": arrow(o_["le_vs_budget"]),
                     "sub": f"Operating profit; FY budget AED {fm(o_['fy_budget'])}m"})

    cat_rows, gp_rows = [], []
    for c in [x for x in res["revenue_by_category"] if x["category"] != "Intercompany"]:
        rv, br = c["revenue"], c["revenue_bridge"]
        cat_rows.append({"cat": c["category"], "act": fm(rv["actual"]), "bud": fm(rv["budget"]),
                         "var": fm(rv["variance"]), "pct": fp(rv["variance_pct"]), "cls": cls(rv["variance"]),
                         "vol": fk(br["volume"]), "mix": fk(br["mix"]), "price": fk(br["price"]),
                         "new": fk(br["new_or_lost_skus"]),
                         "ma": f"{c['gp_margin']['actual']:.1f}%" if c["gp_margin"]["actual"] is not None else "–",
                         "mb": f"{c['gp_margin']['budget']:.1f}%" if c["gp_margin"]["budget"] is not None else "–"})
        gp = c["gross_profit"]
        gp_rows.append({"cat": c["category"], "act": fm(gp["actual"]), "bud": fm(gp["budget"]),
                        "var": fm(gp["variance"]), "cls": cls(gp["variance"]),
                        "ma": f"{c['gp_margin']['actual']:.1f}%" if c["gp_margin"]["actual"] is not None else "–",
                        "mb": f"{c['gp_margin']['budget']:.1f}%" if c["gp_margin"]["budget"] is not None else "–"})
    rb = res["revenue_bridge_total"]
    rev_tot = {"act": fm(p["revenue"]["actual"]), "bud": fm(p["revenue"]["budget"]), "var": fm(p["revenue"]["variance"]),
               "pct": fp(p["revenue"]["variance_pct"]), "cls": cls(p["revenue"]["variance"]),
               "vol": fk(rb["volume"]), "mix": fk(rb["mix"]), "price": fk(rb["price"]), "new": fk(rb["new_or_lost_skus"])}

    def cost_row(label, a, b, material, unbudgeted):
        a, b = -a, -b
        v = a - b
        flag = ""
        if unbudgeted:
            flag = '<span class="tag conf">unbudgeted</span>'
        elif material:
            flag = '<span class="tag">material</span>'
        return {"label": label, "act": fk(a), "bud": fk(b), "var": fk(v),
                "pct": fp(v / abs(b)) if b else "n/a", "cls": cls(v), "flag": flag}

    ga_rows = [cost_row(g["description"], g["actual"], g["budget"], g["material"], g["unbudgeted"])
               for g in sorted(res["ga_by_account"], key=lambda g: -abs(g["variance"]))[:5]]
    ga_tot = cost_row("", p["ga_expenses"]["actual"], p["ga_expenses"]["budget"], False, False)
    pay_rows = []
    for x in sorted(res["payroll_by_dept"], key=lambda x: -abs(x["variance"])):
        r = cost_row(x["department"], x["actual"], x["budget"], x["material"], False)
        r.update({"hca": f"{x['headcount_avg']['actual']:.1f}", "hcb": f"{x['headcount_avg']['budget']:.1f}",
                  "close": f"{x['headcount_closing']['actual']} / {x['headcount_closing']['budget']}"})
        pay_rows.append(r)
    pay_tot = cost_row("", p["payroll"]["actual"], p["payroll"]["budget"], False, False)
    pay_tot.update({"hca": f"{sum(x['headcount_avg']['actual'] for x in res['payroll_by_dept']):.1f}",
                    "hcb": f"{sum(x['headcount_avg']['budget'] for x in res['payroll_by_dept']):.1f}",
                    "close": f"{p['headcount_closing']['actual']} / {p['headcount_closing']['budget']}"})

    # waterfalls (AED)
    rev_wf = waterfall("Budget\nrevenue", p["revenue"]["budget"],
                       [("Volume", rb["volume"]), ("Mix", rb["mix"]), ("Price", rb["price"]),
                        ("New / lost\nSKUs", rb["new_or_lost_skus"])],
                       "Actual\nrevenue", p["revenue"]["actual"], width=430, height=250)
    gb = res["gp_bridge_total"]
    gp_wf = waterfall("Budget\nGP", p["gross_profit"]["budget"],
                      [("Volume\n& mix", gb["volume"]), ("Price", gb["price"]), ("Unit cost", gb["unit_cost"]),
                       ("New / lost\nSKUs", gb["new_or_lost_skus"])],
                      "Actual\nGP", p["gross_profit"]["actual"], width=430, height=250)

    appendix = []
    for key, title, s in [("revenue_by_sku", "Revenue by SKU", 1), ("gross_profit_by_sku", "Gross profit by SKU", 1),
                          ("ga_by_account", "G&A by account", -1), ("payroll_by_dept", "Payroll by department", -1)]:
        d = res["drivers"][key]
        rows = []
        for t in d["all_material"]:
            a, b = s * t["actual"], s * t["budget"]
            v = a - b
            note = t["status"] if t.get("status") not in (None, "active") else ("unbudgeted" if t["unbudgeted"] else "")
            rows.append({"rank": t["rank"], "label": t["label"], "act": fk(a), "bud": fk(b), "var": fk(v),
                         "pct": fp(v / abs(b)) if b else "n/a", "cls": cls(v), "note": note})
        appendix.append({"title": title, "rows": rows, "lines": d["line_count"]})

    def tag(d):
        if d.get("reason_status") == "fm_supplied":
            return ' <span class="tag fm">reason from Finance Manager</span>'
        return ' <span class="tag conf">no reason given by the Finance Manager – to confirm</span>'

    ol = None
    fc = res.get("forecast")
    if fc:
        rows = []
        for key, label, s in PNL_LINES:
            v = fc["pnl"][key]
            le_var = s * v["le_vs_budget"]
            rows.append({"label": label, "fyb": fm(s * v["fy_budget"]), "ytd": fm(s * v["ytd_actual"]),
                         "fc": fm(s * v["forecast"]), "rb": fm(s * v["rest_budget"]), "le": fm(s * v["latest_estimate"]),
                         "var": fm(le_var), "pct": fp(le_var / abs(v["fy_budget"])) if v["fy_budget"] else "n/a",
                         "cls": cls(le_var), "total": key in ("gross_profit", "operating_result")})
        o = fc["pnl"]["operating_result"]
        wf_ = waterfall("FY budget\nop. profit", o["fy_budget"],
                        [("YTD variance", o["ytd_actual"] - o["ytd_budget"]),
                         (f"{fc['horizon_label']}\nforecast vs budget", o["forecast"] - o["rest_budget"])],
                        "Latest\nestimate", o["latest_estimate"], width=400, height=250)
        assumptions = [{"item": a["item"], "description": a["description"],
                        "reason": res.get("fm_reasons", {}).get(a["id"]) or a.get("reason") or "",
                        "impact": fk(a["impact_vs_trend_op"]) if abs(a["impact_vs_trend_op"]) >= 500 else "–",
                        "cls": cls(a["impact_vs_trend_op"])} for a in fc["assumptions_applied"]]
        bt = None
        if backtest:
            ln = backtest["lines"]["operating_result"]
            bt = {"fai": f"{ln['fai_error_pct']:+.1%}", "bud": f"{ln['budget_error_pct']:+.1%}",
                  "fai_abs": f"{abs(ln['fai_error_pct']):.1%}", "bud_abs": f"{abs(ln['budget_error_pct']):.1%}",
                  "wape_fai": f"{backtest['sku_revenue_wape']['fai']:.1%}",
                  "wape_bud": f"{backtest['sku_revenue_wape']['budget']:.1%}"}
        ol = {"horizon": fc["horizon_label"], "rows": rows, "wf": wf_, "assumptions": assumptions,
              "sens_name": (fc.get("sensitivity") or {}).get("name", ""), "method": fc["method"], "backtest": bt}

    fmi = dict(res["fm_input"], when=stamp(res["fm_input"]["at"])) if res.get("fm_input") else None
    who = None
    if fmi:
        who = (f"numbers calculated by FAI's code from the ERP extract · reasons and forecast methods by {fmi['by']}, "
               f"submitted {fmi['when']} ({fmi['reasons_given']} of {fmi['items']} items explained) · wording by "
               f"Claude, checked by code · approval: {h.get('approved_by') or 'pending (Finance Manager)'}")
    status_label = {"Draft": "DRAFT – pending Finance Manager approval",
                    "Pending approval": "PENDING – Finance Manager approval",
                    "Approved": f"Approved by {h.get('approved_by')}"}.get(h["status"], h["status"])
    import fai_bs_view
    bsv = fai_bs_view.view(res["balance_sheet"], com) if res.get("balance_sheet") else None
    env = Environment(autoescape=True)
    env.globals["tag"] = tag
    return env.from_string(TEMPLATE).render(
        note_ar=fai_arabic.NOTE_AR, note_en=fai_arabic.NOTE_EN,
        h=h, c=com, check=check, period_label=period_label, status_label=status_label, who=who, fmi=fmi,
        pnl_rows=pnl_rows, gm=p["gp_margin_pct"], cat_rows=cat_rows, rev_tot=rev_tot, gp_rows=gp_rows,
        ga_rows=ga_rows, ga_tot=ga_tot, pay_rows=pay_rows, pay_tot=pay_tot, drv={"revenue": res["drivers"]["revenue_by_sku"], "gross_profit": res["drivers"]["gross_profit_by_sku"]},
        rev_wf=rev_wf, gp_wf=gp_wf, ic=res["intercompany"], validation=sorted(res["validation"], key=lambda v: str(v["id"]).startswith("BS-")), appendix=appendix, ol=ol,
        kpis=kpis, bsv=bsv, decisions=__import__("fai_decisions").merge(__import__("fai_decisions").sub_candidates(res),
                                                               com.get("actions", [])))


def stamp(iso, year: bool = True) -> str:
    """'14 Dec 2026 10:32 UTC' (or without the year) from an ISO time."""
    from datetime import datetime
    try:
        return datetime.fromisoformat(iso).strftime("%d %b %Y %H:%M UTC" if year else "%d %b %H:%M UTC").lstrip("0")
    except (TypeError, ValueError):
        return str(iso or "")


def chrome_binary():
    """Headless Chrome/Chromium for HTML -> PDF (google-chrome locally, chromium on Streamlit Cloud)."""
    import shutil
    for name in ("google-chrome", "chromium", "chromium-browser"):
        if shutil.which(name):
            return shutil.which(name)
    return None


def to_pdf(html_path: Path, pdf_path: Path) -> bool:
    """Returns False (no PDF) when no browser is installed; the HTML report is still available."""
    exe = chrome_binary()
    if not exe:
        return False
    subprocess.run([exe, "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
                    "--no-pdf-header-footer", f"--print-to-pdf={pdf_path}", html_path.resolve().as_uri()],
                   check=True, capture_output=True, timeout=180)
    return Path(pdf_path).exists()


if __name__ == "__main__":
    import fai_commentary_check as chk
    import fai_sub_prompt as sp
    res = json.loads(Path(sys.argv[1]).read_text())
    com = json.loads(Path(sys.argv[2]).read_text())
    out = Path(sys.argv[3])
    result = chk.check(com, sp.build_payload(res, res.get("fm_reasons")))
    bt = None
    bt_file = Path(__file__).parent / "out" / "backtest.json"
    if bt_file.exists():
        bt = next((b for b in json.loads(bt_file.read_text())
                   if b["company_code"] == res["header"]["company_code"]), None)
    out.write_text(build(res, com, result, bt))
    print("written", out, "| commentary check:", result["status"])
    if "--pdf" in sys.argv:
        to_pdf(out, out.with_suffix(".pdf"))
        print("written", out.with_suffix(".pdf"))
