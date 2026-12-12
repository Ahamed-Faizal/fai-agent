"""
FAI Grp. Agent - consolidated HQ MIS/BRM report renderer (HTML + PDF).

Usage:
    python fai_grp_report.py <consolidation.json> <commentary.json> <round1_review.json> <emails.json> <out.html> [--pdf]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import fai_arabic
from jinja2 import Environment

import fai_commentary_check as chk
import fai_grp_prompt as gp
from fai_format import amt
from fai_report import BS_A, BS_B, BS_CSS, BS_HC, fm, fk, fp, cls, to_pdf, waterfall

LINES = [("revenue", "Revenue"), ("cogs", "Cost of goods sold"), ("gross_profit", "Gross profit"),
         ("ga_expenses", "G&A expenses"), ("payroll", "Payroll"), ("operating_result", "Operating profit")]

TEMPLATE = r"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>{{ h.group_name }} – Consolidated MIS/BRM report YTD P{{ '%02d' % h.period_to }} FY{{ h.fiscal_year }}</title>
<style>
 @page { size: A4; margin: 14mm 13mm; }
 * { box-sizing: border-box; }
 body { font-family: Arial, Helvetica, sans-serif; color: #1d2330; font-size: 10pt; line-height: 1.38; margin: 0; }
 .page { max-width: 900px; margin: 0 auto; padding: 24px 28px; }
 .banner { background: #FFF4E5; border: 1px solid #F0C58A; color: #7A4B00; padding: 6px 10px; font-size: 9pt; border-radius: 4px; }
 header.cover { border-bottom: 3px solid #1F3864; padding: 8px 0 6px; margin-bottom: 6px; }
 .brand { color: #1F3864; font-weight: 700; letter-spacing: .5px; font-size: 9pt; text-transform: uppercase; }
 h1 { font-size: 20pt; margin: 4px 0 2px; color: #1F3864; }
 .sub { color: #5b6475; font-size: 10pt; }
 .meta { display: flex; gap: 18px; flex-wrap: wrap; font-size: 8.5pt; color: #5b6475; margin-top: 8px; }
 .status { display: inline-block; background: #FCE4D6; color: #8A3B12; font-weight: 700; padding: 2px 8px; border-radius: 10px; font-size: 8.5pt; }
 .ok { display: inline-block; background: #E5F4E4; color: #1E6B48; font-weight: 700; padding: 2px 8px; border-radius: 10px; font-size: 8.5pt; }
 h2 { font-size: 13.5pt; color: #1F3864; border-bottom: 1px solid #d5dae3; padding-bottom: 4px; margin: 12px 0 8px; page-break-after: avoid; }
 h3 { font-size: 10.5pt; margin: 9px 0 4px; color: #2b3445; page-break-after: avoid; }
 p { margin: 6px 0; }
 .headline { font-size: 11.5pt; font-weight: 700; background: #EEF2F8; border-left: 4px solid #1F3864; padding: 8px 12px; margin: 10px 0; }
 ul.km { margin: 4px 0 4px 18px; padding: 0; } ul.km li { margin: 2px 0; }
 table { border-collapse: collapse; width: 100%; margin: 8px 0 10px; font-size: 9.3pt; page-break-inside: avoid; }
 th { background: #1F3864; color: #fff; font-weight: 600; padding: 5px 6px; text-align: right; white-space: nowrap; }
 th.grp { background: #2E4A7D; }
 th:first-child, td:first-child { text-align: left; }
 td { padding: 4px 6px; border-bottom: 1px solid #e4e8ef; text-align: right; white-space: nowrap; }
 td.l { text-align: left; white-space: normal; }
 td.g { background: #F3F6FB; font-weight: 600; }
 tr.tot td { font-weight: 700; border-top: 1.5px solid #1F3864; background: #F5F7FB; }
 tr.elim td { color: #5b6475; font-style: italic; }
 .fav { color: #1E6B48; } .adv { color: #A3271B; }
 .tag { display: inline-block; font-size: 7.5pt; padding: 1px 6px; border-radius: 8px; background: #EDEFF3; color: #4a5263; }
 .tag.res { background: #E5F4E4; color: #1E6B48; }
 .note { font-size: 8.5pt; color: #5b6475; }
 .pass { color: #1E6B48; font-weight: 700; } .fail { color: #A3271B; font-weight: 700; }
 svg.wf { width: 100%; max-width: 640px; height: auto; display: block; margin: 4px 0 2px; }
 svg.wf .wv { font: 600 9px Arial; fill: #1d2330; } svg.wf .wl { font: 9px Arial; fill: #4a5263; }
 svg.wf .wc { stroke: #9aa3b2; stroke-dasharray: 3 2; }
 .pb { page-break-before: always; }
 .tiles { display: grid; gap: 8px; margin: 8px 0 12px; }
 .tile { background: #F3F5F9; border-radius: 8px; padding: 8px 10px; }
 .tile .lab { font-size: 7.5pt; font-weight: 700; color: #5b6475; text-transform: uppercase; }
 .tile .val { font-size: 13.5pt; font-weight: 700; color: #1F3864; margin: 2px 0; white-space: nowrap; }
 .tile .var { font-weight: 700; } .tile .sub { font-size: 8pt; color: #5b6475; }
 section.sec { break-inside: avoid; page-break-inside: avoid; padding-top: 2px; }
 .tiles.four { grid-template-columns: repeat(4, 1fr); } .tile .val.big { font-size: 15pt; }
 .tiles.six .tile { padding: 6px 8px; } .tiles.six .lab { font-size: 7pt; } .tiles.six .val { font-size: 12pt; }
 .tiles.six .var, .tiles.six .sub { font-size: 7.5pt; }
 table.dec { font-size: 8pt; } table.dec td { padding: 2px 5px; }
 .two { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; align-items: start; }
 ul { margin: 4px 0 6px 16px; padding: 0; }
[[BS_CSS]]
 footer { margin-top: 26px; border-top: 1px solid #d5dae3; padding-top: 6px; font-size: 8pt; color: #7a8292; }
 /* Arabic executive summary (right to left) */
 section.ar { direction: rtl; text-align: right; font-family: "Noto Naskh Arabic", "Noto Sans Arabic", Arial, "DejaVu Sans", sans-serif; }
 section.ar .kicker, section.ar .ltr { direction: ltr; text-align: left; font-family: Arial, Helvetica, sans-serif; }
 section.ar h2.ar-title { font-size: 16pt; }
 section.ar .headline { font-size: 14pt; line-height: 1.7; }
 section.ar ul { margin: 4px 18px 6px 0; padding: 0; }
 section.ar li { font-size: 12pt; line-height: 1.8; margin: 4px 0; }
 section.ar .note { font-size: 9pt; }
</style></head><body><div class="page">
<div class="banner">Synthetic demo data – fictional companies. Prepared by FAI Grp. Agent from Finance Manager-approved subsidiary packages; figures calculated by code, commentary drafted by AI and checked against the data.</div>
<header class="cover">
 <div class="brand">FAI · Finance AI · Group consolidation</div>
 <h1>{{ h.group_name }} – Consolidated report</h1>
 <div class="sub">MIS / Business Review report · Year to date {{ period_label }} · Actual vs budget ({{ h.budget_version }}) · AED</div>
 <div class="meta">
  <span class="status">DRAFT – pending Group Finance Manager review</span>
  <span class="ok">Group review: {{ review_status }}</span>
  {% for code, s in h.sources.items() %}<span>{{ names[code] }} v{{ s.report_version }} approved {{ s.approved_at[:10] }}</span>{% endfor %}
 </div>
</header>

<section class="sec">
<h2>1. Executive summary</h2>
<div class="headline">{{ c.executive_summary.headline }}</div>
<div class="tiles four">{% for t in kpis %}<div class="tile"><div class="lab">{{ t.lab }}</div><div class="val big">{{ t.val }}</div>
 <div class="var {{ t.cls }}">{{ t.arrow }} {{ t.var }}</div><div class="sub">{{ t.sub }}</div></div>{% endfor %}</div>
{% if bsv %}<h3>Financial position and people at {{ bsv.close_lbl }} (group, after intercompany elimination; change since {{ bsv.open_lbl }})</h3>
<div class="tiles six">{% for t in bsv.tiles + [bsv.people_tile] %}<div class="tile"><div class="lab">{{ t.lab }}</div><div class="val">{{ t.val }}</div>
 <div class="var {{ t.cls }}">{{ t.delta }}</div><div class="sub">{{ t.sub }}</div></div>{% endfor %}</div>{% endif %}
<h3>Key messages</h3>
<ul class="km">{% for m in c.executive_summary.key_messages %}<li>{{ m }}</li>{% endfor %}</ul>
{% if decisions %}
<h3>Decisions for the Group CFO <span class="note" style="font-weight:400">– selected by FAI's rules, worded by AI, reviewed by the Group Finance Manager</span></h3>
<table class="dec"><tr><th>#</th><th style="text-align:left">Decision</th><th style="text-align:left">Why it is here</th><th style="text-align:left">Impact</th><th style="text-align:left">In forecast?</th><th style="text-align:left">Owner</th></tr>
{% for a in decisions %}<tr><td>{{ loop.index }}</td><td class="l">{{ a.action }}</td><td class="l">{{ a.source }}</td><td class="l">{{ a.impact }}</td><td class="l">{{ a.in_forecast }}</td><td class="l">{{ a.owner }}</td></tr>{% endfor %}</table>
{% endif %}
<p class="note">Group materiality: variances above 5% and above AED 75k (subsidiaries: 5% and AED 50k).</p>

{% if c.executive_summary_ar %}
</section><section class="sec ar" dir="rtl" lang="ar"><h2 class="ltr">1A. Executive summary in Arabic</h2>
<h2 class="ar-title">الملخص التنفيذي</h2>
<div class="headline">{{ c.executive_summary_ar.headline }}</div>
<ul>{% for m in c.executive_summary_ar.key_messages %}<li>{{ m }}</li>{% endfor %}</ul>
<p class="note">{{ note_ar }}</p><p class="note ltr">{{ note_en }}</p>
{% endif %}
</section><section class="sec"><h2>2. Profit and loss</h2>
<div class="headline" style="font-size:12pt">{{ c.titles.pnl }}</div>
<table>
 <tr><th>AED m</th>{% for code in codes %}<th>{{ names[code] }}</th>{% endfor %}<th>Eliminations</th><th class="grp">Group actual</th><th class="grp">Group budget</th><th class="grp">Variance</th><th class="grp">Var %</th></tr>
 {% for r in pnl_rows %}
 <tr class="{{ 'tot' if r.total else '' }}"><td>{{ r.label }}</td>{% for v in r.ents %}<td>{{ v }}</td>{% endfor %}<td>{{ r.elim }}</td>
  <td class="g">{{ r.act }}</td><td>{{ r.bud }}</td><td class="{{ r.cls }}">{{ r.var }}</td><td class="{{ r.cls }}">{{ r.pct }}</td></tr>
 {% endfor %}
 <tr><td>Gross margin %</td>{% for code in codes %}<td>{{ ent_gm[code] }}</td>{% endfor %}<td></td><td class="g">{{ '%.1f' % gm.actual }}%</td><td>{{ '%.1f' % gm.budget }}%</td>
  <td class="{{ 'fav' if gm.variance_pts > 0 else 'adv' }}">{{ '%+.1f' % gm.variance_pts }}%</td><td></td></tr>
</table>
<p class="note">Entity columns show actuals. Sign convention: revenue positive, expenses negative (in brackets); a positive variance is favourable.</p>

{% if ol %}
</section><section class="sec"><h2>3. Full-year outlook ({{ ol.horizon }} forecast)</h2>
<p>{{ c.outlook.overview }}</p>
<table>
 <tr><th>AED m</th><th>FY budget</th><th>Latest estimate</th><th>LE vs budget</th><th>%</th><th>{{ ol.horizon }} forecast</th><th>{{ ol.horizon }} budget</th></tr>
 {% for r in ol.rows %}<tr class="{{ 'tot' if r.total else '' }}"><td>{{ r.label }}</td><td>{{ r.fyb }}</td><td class="g">{{ r.le }}</td><td class="{{ r.cls }}">{{ r.var }}</td><td class="{{ r.cls }}">{{ r.pct }}</td><td>{{ r.fc }}</td><td>{{ r.rb }}</td></tr>{% endfor %}
</table>
<table>
 <tr><th>Operating profit by entity (AED m)</th><th>FY budget</th><th>Latest estimate</th><th>Gap</th><th style="text-align:left">Sensitivity</th><th>Impact (AED k)</th></tr>
 {% for e in ol.ents %}<tr><td>{{ e.name }}</td><td>{{ e.fyb }}</td><td>{{ e.le }}</td><td class="{{ e.cls }}">{{ e.var }}</td><td class="l">{{ e.sens }}</td><td class="fav">{{ e.imp }}</td></tr>{% endfor %}
</table>
<p class="note">Latest estimate = YTD actual + {{ ol.horizon }} forecast, after intercompany eliminations. Each subsidiary forecast was calculated by FAI Sub. Agent from YTD trends and approved by its Finance Manager.</p>
<ul class="km">{% for t in c.outlook.risks_opportunities %}<li>{{ t }}</li>{% endfor %}</ul>
<div class="headline" style="font-weight:400"><b>Sensitivities.</b> {{ c.outlook.sensitivity }}</div>
{% endif %}

</section><section class="sec"><h2>4. Entity contribution</h2>
<p>{{ c.sections.entities }}</p>
<h3>Operating profit bridge: group budget to actual (AED m)</h3>
{{ op_wf|safe }}
<table>
 <tr><th>Entity</th><th>Revenue var</th><th>GP var</th><th>Op. result actual</th><th>Op. result budget</th><th>Variance</th><th>Var %</th><th>Share of group variance</th></tr>
 {% for r in contrib %}<tr><td>{{ r.name }}</td><td class="{{ r.rcls }}">{{ r.rvar }}</td><td class="{{ r.gcls }}">{{ r.gvar }}</td><td>{{ r.act }}</td><td>{{ r.bud }}</td><td class="{{ r.cls }}">{{ r.var }}</td><td class="{{ r.cls }}">{{ r.pct }}</td><td>{{ r.share }}</td></tr>{% endfor %}
</table>
<p class="note">AED m.</p>

</section><section class="sec"><h2>5. Revenue</h2>
<p>{{ c.sections.revenue_gp.overview }}</p>
<table>
 <tr><th>Entity</th><th style="text-align:left">Category</th><th>Revenue actual</th><th>Revenue var</th><th>Var %</th><th>GP var</th></tr>
 {% for r in cat_rows %}<tr class="{{ 'elim' if r.elim else '' }}"><td>{{ r.ent }}</td><td class="l">{{ r.cat }}{% if r.elim %} <span class="tag">eliminated</span>{% endif %}</td><td>{{ r.act }}</td><td class="{{ r.cls }}">{{ r.var }}</td><td class="{{ r.cls }}">{{ r.pct }}</td><td class="{{ r.gcls }}">{{ r.gvar }}</td></tr>{% endfor %}
</table>
<p class="note">AED m.</p>
{% for area, title in [('revenue', 'Top 5 group revenue drivers'), ('gross_profit', 'Top 5 group gross profit drivers')] %}
{% if area == 'gross_profit' %}</section><section class="sec"><h2>6. Gross profit</h2>
<p>Gross margin {{ '%.1f' % gm.actual }}% vs {{ '%.1f' % gm.budget }}% budget. {{ c.titles.revenue_gp }}.</p>{% endif %}
<h3>{{ title }}</h3>
<table><tr><th>#</th><th style="text-align:left">Item</th><th style="text-align:left">Entity</th><th>Actual</th><th>Budget</th><th>Variance</th><th>Var %</th></tr>
{% for d in drivers[area] %}<tr><td>{{ loop.index }}</td><td class="l">{{ d.item }}{% if d.status != 'active' %} <span class="tag">{{ d.status }}</span>{% endif %}</td><td class="l">{{ d.ent }}</td><td>{{ d.act }}</td><td>{{ d.bud }}</td><td class="{{ d.cls }}">{{ d.var }}</td><td class="{{ d.cls }}">{{ d.pct }}</td></tr>{% endfor %}
</table>
<ul class="km">{% for t in texts[area] %}<li>{{ t }}</li>{% endfor %}</ul>
{% endfor %}

</section><section class="sec"><h2>7. Operating costs and headcount</h2>
<p>{{ c.sections.costs }}</p>
<h3>G&amp;A by group account – material accounts</h3>
<table><tr><th>Group account</th>{% for code in codes %}<th>{{ names[code] }}</th>{% endfor %}<th class="grp">Group actual</th><th class="grp">Group budget</th><th class="grp">Variance</th><th class="grp">Var %</th><th></th></tr>
{% for r in ga_rows %}<tr class="{{ 'memo' if r.other else '' }}"><td class="l">{{ r.code }} {{ r.name }}</td>{% for v in r.ents %}<td>{{ v }}</td>{% endfor %}<td class="g">{{ r.act }}</td><td>{{ r.bud }}</td><td class="{{ r.cls }}">{{ r.var }}</td><td class="{{ r.cls }}">{{ r.pct }}</td><td></td></tr>{% endfor %}
<tr class="tot"><td>Total G&amp;A</td>{% for v in ga_tot.ents %}<td>{{ v }}</td>{% endfor %}<td>{{ ga_tot.act }}</td><td>{{ ga_tot.bud }}</td><td class="{{ ga_tot.cls }}">{{ ga_tot.var }}</td><td class="{{ ga_tot.cls }}">{{ ga_tot.pct }}</td><td></td></tr>
</table>
<p class="note">AED k. Material = variance above 5% and above AED 75k; all other accounts are shown as one line (full list in the subsidiary reports). Local accounts mapped to the group chart of accounts; Mirage Sips' Sundry Expenses were reclassified locally in version 2.</p>
<h3>Payroll by entity</h3>
<table><tr><th>Entity</th><th>Closing HC actual</th><th>Closing HC budget</th><th>Actual</th><th>Budget</th><th>Variance</th><th>Var %</th></tr>
{% for r in pay_rows %}<tr><td>{{ r.name }}</td><td>{{ r.hca }}</td><td>{{ r.hcb }}</td><td>{{ r.act }}</td><td>{{ r.bud }}</td><td class="{{ r.cls }}">{{ r.var }}</td><td class="{{ r.cls }}">{{ r.pct }}</td></tr>{% endfor %}
<tr class="tot"><td>Group</td><td>{{ pay_tot.hca }}</td><td>{{ pay_tot.hcb }}</td><td>{{ pay_tot.act }}</td><td>{{ pay_tot.bud }}</td><td class="{{ pay_tot.cls }}">{{ pay_tot.var }}</td><td class="{{ pay_tot.cls }}">{{ pay_tot.pct }}</td></tr>
</table>
<p class="note">AED k.</p>

{% if bsv %}
[[BS_HC]]
</section><section class="sec"><h2>8. Receivables, payables and stock</h2>
<div class="headline">{{ bsv.head.ledgers }}</div>
{% if c.working_capital and c.working_capital.overview %}<p class="note" style="font-size:10pt">{{ c.working_capital.overview }}</p>{% endif %}
[[BS_B]]
{% endif %}
</section><section class="sec"><h2>{{ 9 if bsv else 8 }}. Eliminations and intercompany</h2>
<p>{{ c.sections.eliminations }}</p>
<table><tr><th style="text-align:left">Entry</th><th style="text-align:left">Debit</th><th style="text-align:left">Credit</th><th>Actual (AED)</th><th>Budget (AED)</th></tr>
{% for e in elims %}<tr><td class="l">{{ e.description }}</td><td class="l">{{ e.dr }}</td><td class="l">{{ e.cr }}</td><td>{{ '{:,.2f}'.format(e.actual) }}</td><td>{{ '{:,.2f}'.format(e.budget) }}</td></tr>{% endfor %}
</table>
<table><tr><th style="text-align:left">Intercompany reconciliation</th><th>Seller</th><th>Buyer</th><th>Difference</th></tr>
{% for p in ic %}
<tr><td class="l">Sales / purchases YTD</td><td>{{ '{:,.2f}'.format(p.seller_sales) }}</td><td>{{ '{:,.2f}'.format(p.buyer_purchases) }}</td><td>{{ '{:,.2f}'.format(p.difference) }}</td></tr>
<tr><td class="l">Receivable / payable</td><td>{{ '{:,.2f}'.format(p.seller_receivable) }}</td><td>{{ '{:,.2f}'.format(p.buyer_payable) }}</td><td>{{ '{:,.2f}'.format(p.balance_difference) }}</td></tr>
{% endfor %}</table>
<p class="note">AED. Matched invoice by invoice after Mirage Sips recorded invoice SI-1100-2610017 in version 2. {{ h.assumptions[0] }}</p>

</section><section class="sec"><h2>{{ 10 if bsv else 9 }}. Group review and approvals</h2>
<p>{{ c.sections.review }}</p>
<h3>Group review checks (final run)</h3>
<table><tr><th>#</th><th style="text-align:left">Check</th><th>Result</th></tr>
{% for x in checks %}<tr><td>{{ x.id }}</td><td class="l">{{ x.check }}</td><td class="{{ 'pass' if x.status == 'PASS' else 'fail' }}">{{ x.status }}</td></tr>{% endfor %}
<tr><td>G7</td><td class="l">Group commentary checked against the consolidated data</td><td class="{{ 'pass' if gcheck.status == 'PASS' else 'fail' }}">{{ gcheck.status }}</td></tr>
</table>
<h3>Issues raised and resolved</h3>
<table><tr><th>ID</th><th style="text-align:left">Entity</th><th style="text-align:left">Issue</th><th style="text-align:left">Raised</th><th style="text-align:left">Status</th></tr>
{% for r in resolution %}<tr><td>{{ r.id }}</td><td class="l">{{ r.entity_name }}</td><td class="l">{{ r.title }}</td><td class="l">{{ r.raised_at[:10] }}</td><td class="l"><span class="tag {{ 'res' if r.status == 'Resolved' else '' }}">{{ r.status }}{% if r.how %} – {{ r.how }}{% endif %}</span></td></tr>{% endfor %}
</table>
<h3>Approval trail</h3>
<table><tr><th style="text-align:left">Step</th><th style="text-align:left">By</th><th style="text-align:left">When (UTC)</th></tr>
{% for a in trail %}<tr><td class="l">{{ a.step }}</td><td class="l">{{ a.by }}</td><td class="l">{{ a.at }}</td></tr>{% endfor %}
</table>
<p class="note">{{ h.assumptions[1] }}</p>
{% if bsv %}
</section><section class="sec"><h2>Appendix · Group financial position and cash flow (actuals)</h2>
<div class="headline">{{ bsv.head.position }}</div>
[[BS_A]]
<p class="note">{{ bsv.raw.basis }}</p>
{% endif %}
</section>
<footer>FAI Grp. Agent · {{ h.data_notice }} · Draft for Group Finance Manager review before release to HQ management.</footer>
</div></body></html>"""


TEMPLATE = (TEMPLATE.replace("[[BS_A]]", BS_A).replace("[[BS_B]]", BS_B).replace("[[BS_HC]]", BS_HC)
            .replace("[[BS_CSS]]", BS_CSS))


def build(cons, com, rev1, emails, gcheck):
    h = cons["header"]
    codes = list(cons["pnl"]["entities"].keys())
    names = {code: c["entity_name"] for code, c in zip(codes, cons["contribution"])}
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    period_label = f"{months[h['period_to'] - 1]}-{h['fiscal_year']} (P{h['period_to']:02d})"
    P = cons["pnl"]
    pnl_rows = []
    for key, label in LINES:
        g = P["group"][key]
        pnl_rows.append({"label": label, "ents": [fm(P["entities"][c][key]["actual"])
                                                  if P["entities"][c][key]["actual"] else "–" for c in codes],
                         "elim": fm(P["eliminations"][key]["actual"]) if P["eliminations"][key]["actual"] else "–",
                         "act": fm(g["actual"]), "bud": fm(g["budget"]), "var": fm(g["variance"]),
                         "pct": fp(g["variance_pct"]), "cls": cls(g["variance"]),
                         "total": key in ("gross_profit", "operating_result")})
    ent_gm = {c: (f"{P['entities'][c]['gross_profit']['actual'] / P['entities'][c]['revenue']['actual'] * 100:.1f}%"
                  if P['entities'][c]['revenue']['actual'] else "–") for c in codes}

    contrib = []
    for x in cons["contribution"]:
        o = x["operating_result"]
        contrib.append({"name": x["entity_name"], "rvar": fm(x["revenue"]["variance"]), "rcls": cls(x["revenue"]["variance"]),
                        "gvar": fm(x["gross_profit"]["variance"]), "gcls": cls(x["gross_profit"]["variance"]),
                        "act": fm(o["actual"]), "bud": fm(o["budget"]), "var": fm(o["variance"]),
                        "pct": fp(o["variance_pct"]), "cls": cls(o["variance"]),
                        "share": f"{x['share_of_group_variance'] * 100:.1f}%"})
    steps = []
    for x in cons["contribution"]:
        if x["revenue"]["actual"] or x["revenue"]["budget"]:     # the head office has no gross profit
            steps.append((f"{x['entity_name']}\nGP", x["gross_profit"]["variance"]))
    for c in codes:
        e = P["entities"][c]
        steps.append((f"{names[c]}\nG&A + payroll",
                      (e["ga_expenses"]["actual"] - e["ga_expenses"]["budget"]) + (e["payroll"]["actual"] - e["payroll"]["budget"])))
    op_wf = waterfall("Budget\nop. profit", P["group"]["operating_result"]["budget"], steps,
                      "Actual\nop. profit", P["group"]["operating_result"]["actual"], width=700)

    cat_rows = [{"ent": x["entity_name"], "cat": x["category"], "act": fm(x["revenue"]["actual"]),
                 "var": fm(x["revenue"]["variance"]), "pct": fp(x["revenue"]["variance_pct"]),
                 "cls": cls(x["revenue"]["variance"]), "gvar": fm(x["gross_profit"]["variance"]),
                 "gcls": cls(x["gross_profit"]["variance"]), "elim": x["eliminated"]}
                for x in sorted(cons["revenue_by_entity_category"], key=lambda r: (r["eliminated"], -abs(r["revenue"]["variance"])))]
    drivers = {a: [{"item": d["item"], "ent": d["entity_name"], "status": d["status"], "act": fk(d["actual"]),
                    "bud": fk(d["budget"]), "var": fk(d["variance"]), "pct": fp(d["variance_pct"]),
                    "cls": cls(d["variance"])} for d in cons["drivers"][a]] for a in ("revenue", "gross_profit")}
    texts = {a: [d["text"] for d in com["sections"]["revenue_gp"]["drivers"] if d["area"] == a]
             for a in ("revenue", "gross_profit")}

    ga_rows = []
    for x in sorted([x for x in cons["ga_by_group_account"] if x["material"]], key=lambda r: r["variance"]):
        ga_rows.append({"code": x["group_account"], "name": x["name"],
                        "ents": [fk(x["by_entity"].get(c, 0.0)) for c in codes],
                        "act": fk(x["actual"]), "bud": fk(x["budget"]), "var": fk(x["variance"]),
                        "pct": fp(x["variance_pct"]), "cls": cls(x["variance"]), "other": False})
    rest = [x for x in cons["ga_by_group_account"] if not x["material"]]
    if rest:   # MIS review 10 Dec: non-material accounts in one line
        tot = {k_: sum(x[k_] for x in rest) for k_ in ("actual", "budget", "variance")}
        ga_rows.append({"code": "", "name": f"All other G&A accounts ({len(rest)})",
                        "ents": [fk(sum(x["by_entity"].get(c, 0.0) for x in rest)) for c in codes],
                        "act": fk(tot["actual"]), "bud": fk(tot["budget"]), "var": fk(tot["variance"]),
                        "pct": fp(tot["variance"] / abs(tot["budget"]) if tot["budget"] else None),
                        "cls": cls(tot["variance"]), "other": True})
    gg = P["group"]["ga_expenses"]
    ga_tot = {"ents": [fk(P["entities"][c]["ga_expenses"]["actual"]) for c in codes],
              "act": fk(gg["actual"]), "bud": fk(gg["budget"]), "var": fk(gg["variance"]),
              "pct": fp(gg["variance_pct"]), "cls": cls(gg["variance"])}
    pay_rows = [{"name": x["entity_name"], "hca": x["closing_headcount"]["actual"], "hcb": x["closing_headcount"]["budget"],
                 "act": fk(x["actual"]), "bud": fk(x["budget"]), "var": fk(x["variance"]), "pct": fp(x["variance_pct"]),
                 "cls": cls(x["variance"])} for x in cons["payroll_by_entity"]]
    pg = P["group"]["payroll"]
    pay_tot = {"hca": sum(x["closing_headcount"]["actual"] for x in cons["payroll_by_entity"]),
               "hcb": sum(x["closing_headcount"]["budget"] for x in cons["payroll_by_entity"]),
               "act": fk(pg["actual"]), "bud": fk(pg["budget"]), "var": fk(pg["variance"]),
               "pct": fp(pg["variance_pct"]), "cls": cls(pg["variance"])}

    trail = []
    ts = lambda x: (x or "")[:19].replace("T", " ")  # noqa: E731
    for code, e in rev1["entities"].items():
        trail.append({"step": f"{names[str(code)]} package v{e['report_version']} approved", "by": e["approved_by"],
                      "at": ts(e.get("approved_at"))})
    n_open = len(rev1["discrepancies"])
    trail.append({"step": f"Group review round 1: {n_open} discrepancies found, consolidation blocked",
                  "by": "FAI Grp. Agent", "at": ts(rev1["reviewed_at"])})
    for e in emails:
        trail.append({"step": f"Query email approved and sent: {e['subject']}", "by": e.get("approved_by", ""),
                      "at": ts(e.get("sent_at"))})
    for code, s in h["sources"].items():
        if s["report_version"] > 1:
            trail.append({"step": f"{names[code]} package v{s['report_version']} resubmitted and approved",
                          "by": s["approved_by"], "at": ts(s["approved_at"])})
    trail.append({"step": "Group review round 2: clean; consolidation run", "by": "FAI Grp. Agent",
                  "at": ts(h["generated_at"])})

    ol = None
    if cons.get("outlook"):
        o = cons["outlook"]
        rows = []
        for key, label in LINES:
            v = o["group"][key]
            rows.append({"label": label, "fyb": fm(v["fy_budget"]), "le": fm(v["latest_estimate"]),
                         "var": fm(v["le_vs_budget"]), "pct": fp(v["le_vs_budget_pct"]), "cls": cls(v["le_vs_budget"]),
                         "fc": fm(v["forecast"]), "rb": fm(v["rest_budget"]),
                         "total": key in ("gross_profit", "operating_result")})
        ents = [{"name": e["entity_name"], "fyb": fm(e["operating_result"]["fy_budget"]),
                 "le": fm(e["operating_result"]["latest_estimate"]), "var": fm(e["operating_result"]["le_vs_budget"]),
                 "cls": cls(e["operating_result"]["le_vs_budget"]),
                 "sens": (e["sensitivity"] or {}).get("name", "–"),
                 "imp": fk((e["sensitivity"] or {}).get("impact", {}).get("operating_result"))} for e in o["entities"]]
        ol = {"horizon": o["horizon_label"], "rows": rows, "ents": ents}
    review_status = cons["review"]["status"]
    # executive summary tiles, same layout as the subsidiary MIS (MIS review 10 Dec)
    arrow = lambda v: "▲" if v > 0 else ("▼" if v < 0 else "■")  # noqa: E731
    sgn_m = lambda v: f"{'+' if v >= 0 else '−'}{amt(abs(v))}"  # noqa: E731
    sgn_p = lambda v: f"{'+' if v >= 0 else '−'}{abs(v) * 100:.1f}%"  # noqa: E731
    G = P["group"]
    kpis = []
    for key, lab, sub in (("revenue", "Revenue", f"Budget AED {fm(G['revenue']['budget'])}m"),
                          ("gross_profit", "Gross profit", f"Margin {P['gp_margin_pct']['actual']:.1f}% vs "
                                                            f"{P['gp_margin_pct']['budget']:.1f}%"),
                          ("operating_result", "Operating profit", f"Budget AED {fm(G['operating_result']['budget'])}m")):
        v = G[key]
        kpis.append({"lab": lab, "val": f"AED {fm(v['actual'])}m",
                     "var": f"{sgn_m(v['variance'])} ({sgn_p(v['variance_pct'])})", "cls": cls(v["variance"]),
                     "arrow": arrow(v["variance"]), "sub": sub})
    if cons.get("outlook"):
        o_ = cons["outlook"]["group"]["operating_result"]
        kpis.append({"lab": "Full-year outlook", "val": f"AED {fm(o_['latest_estimate'])}m",
                     "var": f"{sgn_m(o_['le_vs_budget'])} ({sgn_p(o_['le_vs_budget'] / abs(o_['fy_budget']))})",
                     "cls": cls(o_["le_vs_budget"]), "arrow": arrow(o_["le_vs_budget"]),
                     "sub": f"Operating profit; FY budget AED {fm(o_['fy_budget'])}m"})
    import fai_decisions as dec
    decisions = dec.merge(dec.group_candidates(cons), com.get("actions", []))
    return Environment(autoescape=True).from_string(TEMPLATE).render(
        note_ar=fai_arabic.NOTE_AR, note_en=fai_arabic.NOTE_EN,
        h=h, c=com, codes=codes, names=names, period_label=period_label, pnl_rows=pnl_rows, ent_gm=ent_gm,
        gm=P["gp_margin_pct"], contrib=contrib, op_wf=op_wf, cat_rows=cat_rows, drivers=drivers, texts=texts,
        ga_rows=ga_rows, ga_tot=ga_tot, pay_rows=pay_rows, pay_tot=pay_tot, elims=cons["elimination_entries"],
        ic=rev1_pairs_final(cons), checks=cons["review"]["checks"], gcheck=gcheck,
        resolution=cons["review"]["resolution_log"], trail=trail, review_status=review_status, ol=ol,
        kpis=kpis, decisions=decisions,
        bsv=__import__("fai_bs_view").view(cons["balance_sheet"], com) if cons.get("balance_sheet") else None)


def rev1_pairs_final(cons):
    return cons.get("ic_reconciliation", [])


if __name__ == "__main__":
    cons = json.loads(Path(sys.argv[1]).read_text())
    com = json.loads(Path(sys.argv[2]).read_text())
    rev1 = json.loads(Path(sys.argv[3]).read_text())
    emails = json.loads(Path(sys.argv[4]).read_text())
    out = Path(sys.argv[5])
    gcheck = chk.check_numbers(com, gp.build_payload(cons))
    out.write_text(build(cons, com, rev1, emails, gcheck))
    print("written", out, "| group commentary check:", gcheck["status"], gcheck["numbers_checked"])
    if "--pdf" in sys.argv:
        to_pdf(out, out.with_suffix(".pdf"))
        print("written", out.with_suffix(".pdf"))
