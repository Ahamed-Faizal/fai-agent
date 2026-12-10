"""
Balance sheet presentation layer: turns the engine's balance_sheet block into display-ready rows and
factual headlines, shared by the MIS (HTML/PDF) and the BRM (PowerPoint) so both show identical figures.

Headlines here are statements of fact computed from the numbers (no interpretation). When the commentary
has a 'working_capital' section (written by Claude, checked by code), its titles replace these.
"""
from __future__ import annotations

from fai_format import aed, amt

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def fm(x, dp=2):
    v = x / 1e6
    s = f"{abs(v):,.{dp}f}"
    return f"({s})" if v < 0 and round(abs(v), dp) else s


def fk(x):
    v = x / 1e3
    s = f"{abs(v):,.0f}"
    return f"({s})" if v < 0 and round(abs(v)) else ("–" if round(abs(v)) == 0 else s)


def signed(x):
    return f"{'+' if x >= 0 else '−'}{amt(abs(x))}"


def label_date(iso):
    y, mth, d = iso.split("-")
    return f"{int(d)} {MONTHS[int(mth) - 1]} {y}"


def short_name(label: str) -> str:
    """'Stuffed Dates Gift Tray 750g' -> 'Stuffed Dates Gift Tray' (drop pack size)."""
    words = []
    for w in label.split():
        if any(ch.isdigit() for ch in w):
            break
        words.append(w)
    return " ".join(words) or label


def view(bs: dict, com: dict | None = None) -> dict:
    st, cf, wc = bs["statement"], bs["cash_flow"], bs["working_capital_days"]
    dash, ar, ap, exp, hc = bs["dashboard"], bs["receivables"], bs["payables"], bs["near_expiry"], bs["headcount"]
    o, c, ch = wc["open"], wc["close"], wc["change"]
    open_lbl, close_lbl = label_date(st["as_at"]["open"]), label_date(st["as_at"]["close"])
    short_open = open_lbl.split(" ", 1)[1].replace(" ", "-")      # 'Dec 2025' -> 'Dec-2025'

    # ---- dashboard tiles (good: True = green, False = red, None = neutral)
    tiles = [
        dict(lab="Cash and bank", val=f"AED {amt(dash['cash']['close'])}",
             delta=f"{signed(dash['cash']['movement'])} since {open_lbl[:-5]}", good=dash["cash"]["movement"] >= 0,
             # MIS review 10 Dec: a dividend note fits a subsidiary, not the group (it is paid to head office)
             sub=(f"Cash from operations {aed(cf['cash_from_operations'])}" if bs.get("ic_elimination") else
                  f"After {aed(-cf['financing'][0]['amount'])} dividend" if cf["financing"][0]["amount"] else "")),
        dict(lab="Trade receivables", val=f"AED {amt(dash['trade_receivables']['close'])}",
             delta=f"DSO {c['dso']} days ({ch['dso']:+d})", good=ch["dso"] <= 0,
             sub=f"Over 90 days {aed(ar['ageing_total']['over_90'])}"),
        dict(lab="Inventory", val=f"AED {amt(dash['inventory']['close'])}",
             delta=f"DIO {c['dio']} days ({ch['dio']:+d})", good=ch["dio"] <= 0,
             sub=f"Near expiry {aed(exp['total'])}, at risk {aed(exp['at_risk_total'])}"),
        dict(lab="Trade payables", val=f"AED {amt(dash['trade_payables']['close'])}",
             delta=f"DPO {c['dpo']} days ({ch['dpo']:+d})", good=None,
             sub=f"Over 60 days {aed(ap['ageing_total']['61_90'] + ap['ageing_total']['over_90'])}"),
        dict(lab="Cash conversion cycle", val=f"{c['ccc']} days",
             delta=f"{ch['ccc']:+d} days vs {open_lbl[:-5]}", good=ch["ccc"] <= 0,
             sub=f"{o['ccc']} days at {open_lbl}"),
    ]
    for t in tiles:
        t["cls"] = "" if t["good"] is None else ("fav" if t["good"] else "adv")
    # MIS review 9 Dec: Emiratisation on the executive summary
    people_tile = dict(lab="Emiratisation", val=f"{hc['emirati_pct']:.1f}%",
                       delta=f"{hc['emirati']} Emirati of {hc['total']} employees", good=None, cls="",
                       sub=f"{hc['expatriate']} expatriate employees")

    # ---- factual headlines
    late = max(ar["top"], key=lambda x: x["ageing"]["over_90"]) if ar["top"] else None
    head = {
        "position": (f"Cash {'up' if dash['cash']['movement'] >= 0 else 'down'} {aed(abs(dash['cash']['movement']))} "
                     f"to {aed(dash['cash']['close'])}; cash cycle {abs(ch['ccc'])} days "
                     f"{'longer' if ch['ccc'] > 0 else 'shorter'} at {c['ccc']} days"),
        "cash": (f"Operations generated {aed(cf['cash_from_operations'])} cash, {cf['cash_conversion_pct']:.0f}% of "
                 f"operating profit; free cash flow {aed(cf['free_cash_flow'])}"),
        "ledgers": (f"{' '.join(late['name'].split()[:2])}: {aed(late['ageing']['over_90'])} over 90 days; top 5 "
                    f"customers hold {ar['top5_share_pct']:.0f}% of receivables"
                    if late and late["ageing"]["over_90"] > 0 else
                    f"Top 5 customers hold {ar['top5_share_pct']:.0f}% of receivables; nothing over 90 days"),
        "stock_people": (f"{aed(exp['at_risk_total'])} of stock likely to expire unsold; Emiratis are "
                         f"{hc['emirati_pct']:.1f}% of headcount"),
        "stock": (f"{aed(exp['at_risk_total'])} of the {aed(exp['total'])} expiring within {exp['window_days']} days "
                  f"is likely to go unsold"),
    }
    wcom = (com or {}).get("working_capital") or {}
    for key in head:
        if wcom.get(f"{key}_title"):
            head[key] = wcom[f"{key}_title"]

    # ---- balance sheet rows
    lines = st["lines"]
    rows = []

    def add(label, o_, c_, mv, kind=""):
        rows.append(dict(label=label, open=fm(o_), close=fm(c_), mv=fm(mv), kind=kind,
                         cls="" if abs(mv) < 5_000 else ("pos" if mv > 0 else "neg")))
    for sec, total_label in (("Assets", "Total assets"), ("Liabilities", "Total liabilities"),
                             ("Equity", "Total equity")):
        rows.append(dict(label=sec, kind="sec"))
        for l in [x for x in lines if x["section"] == sec]:
            if abs(l["open"]) < 0.5 and abs(l["close"]) < 0.5:
                continue
            add(l["line"], l["open"], l["close"], l["movement"])
        t = st["totals"][sec.lower()]
        add(total_label, t["open"], t["close"], t["movement"], "tot")
    nwc = st["net_working_capital"]
    add("Net working capital", nwc["open"], nwc["close"], nwc["movement"], "memo")

    # ---- cash flow rows (amount as it affects cash)
    cfr = [dict(label=x["item"], amt=fm(x["amount"]), kind="") for x in cf["operating"]]
    cfr.append(dict(label="Cash from operations", amt=fm(cf["cash_from_operations"]), kind="tot"))
    cfr += [dict(label=x["item"], amt=fm(x["amount"]), kind="") for x in cf["investing"]]
    cfr.append(dict(label="Free cash flow", amt=fm(cf["free_cash_flow"]), kind="tot"))
    cfr += [dict(label=x["item"], amt=fm(x["amount"]), kind="") for x in cf["financing"]]
    cfr.append(dict(label="Net movement in cash", amt=fm(cf["net_movement"]), kind="tot"))
    cfr.append(dict(label=f"Cash at {open_lbl}", amt=fm(cf["opening_cash"]), kind=""))
    cfr.append(dict(label=f"Cash at {close_lbl}", amt=fm(cf["closing_cash"]), kind="tot"))

    days = [dict(label=lab, open=o[k_], close=c[k_], chg=f"{ch[k_]:+d}",
                 cls="" if ch[k_] == 0 else ("adv" if (ch[k_] > 0) != (k_ == "dpo") else "fav"))
            for k_, lab in (("dso", "Receivable days (DSO)"), ("dio", "Inventory days (DIO)"),
                            ("dpo", "Payable days (DPO)"), ("ccc", "Cash conversion cycle"))]

    def ledger(lg, kind):
        out = []
        for x in lg["top"]:
            a = x["ageing"]
            name = x["name"]
            if x.get("entities"):      # group view: which subsidiaries trade with this counterparty
                name += " (both companies)" if "," in x["entities"] else f" ({x['entities']})"
            out.append(dict(name=name, terms=x["credit_terms_days"], b0=fk(a["0_30"]), b1=fk(a["31_60"]),
                            b2=fk(a["61_90"]), b3=fk(a["over_90"]), tot=fk(x["balance"]),
                            share=f"{x['share_of_total_pct']:.0f}%", flag=a["over_90"] > 0 or a["61_90"] > 0.15 * x["balance"],
                            kind=""))
        top_sum = {b: sum(x["ageing"][b] for x in lg["top"]) for b in ("0_30", "31_60", "61_90", "over_90")}
        rest = {b: lg["ageing_total"][b] - top_sum[b] for b in top_sum}
        n_rest = lg["accounts"] - len(lg["top"])
        out.append(dict(name=f"All other {kind} ({n_rest} ledger lines)", terms="", b0=fk(rest["0_30"]),
                        b1=fk(rest["31_60"]), b2=fk(rest["61_90"]), b3=fk(rest["over_90"]),
                        tot=fk(lg["total"] - sum(x["balance"] for x in lg["top"])),
                        share=f"{100 - lg['top5_share_pct']:.0f}%", flag=False, kind="memo"))
        t = lg["ageing_total"]
        out.append(dict(name="Total", terms="", b0=fk(t["0_30"]), b1=fk(t["31_60"]), b2=fk(t["61_90"]),
                        b3=fk(t["over_90"]), tot=fk(lg["total"]), share="100%", flag=False, kind="tot"))
        pct = {b: (t[b] / lg["total"] * 100 if lg["total"] else 0) for b in t}
        return out, pct

    ar_rows, ar_pct = ledger(ar, "customers")
    ap_rows, ap_pct = ledger(ap, "suppliers")

    exp_rows = [dict(name=short_name(x["description"]) + (f" ({x['description'].rsplit('[', 1)[1][:-1]})"
                                                         if x["description"].endswith("]") else ""), expiry=label_date(x["expiry_date"]), days_left=x["days_left"],
                     value=fk(x["value"]), days_sales=x["days_of_sales"] if x["days_of_sales"] is not None else "–",
                     risk=fk(x["at_risk"]), flag=x["at_risk"] >= 10_000) for x in exp["top"]]
    hc_rows = [dict(dept=x["department"], em=x["emirati"], ex=x["expatriate"], tot=x["total"],
                    pct=f"{x['emirati'] / x['total'] * 100:.0f}%" if x["total"] else "–")
               for x in sorted(hc["by_department"], key=lambda x: -x["total"])]
    hc_rows.append(dict(dept="Total", em=hc["emirati"], ex=hc["expatriate"], tot=hc["total"],
                        pct=f"{hc['emirati_pct']:.1f}%", kind="tot"))

    notes = {
        "receivables": (f"Over 90 days: {aed(ar['ageing_total']['over_90'])} ({ar_pct['over_90']:.0f}% of "
                        f"receivables)" + (f", of which {late['name']} {aed(late['ageing']['over_90'])}"
                                           if late and late["ageing"]["over_90"] > 0 else "") + "."),
        "payables": (f"Nothing over 90 days; 61–90 days {aed(ap['ageing_total']['61_90'])}."
                     if ap["ageing_total"]["over_90"] < 1 else
                     f"Over 90 days {aed(ap['ageing_total']['over_90'])}."),
        "expiry": (f"{exp['batches']} batches expire within {exp['window_days']} days: {aed(exp['total'])} "
                   f"({exp['share_of_inventory_pct']:.1f}% of inventory). {aed(exp['at_risk_total'])} is unlikely "
                   f"to sell before expiry at the current sales rate."),
        "expiry_method": ("At risk = batch value not sold before its expiry date at the year-to-date daily sales "
                          "rate, oldest batch sold first. Days of sales = how long the batch lasts at that rate."),
        "days_basis": (wc["basis"] if bs.get("ic_elimination") else f"Year-to-date basis: balance ÷ YTD revenue or cost of sales × {c['days_in_period']} days "
                       f"(opening: FY{int(open_lbl[-4:])} × 365). Receivable and payable days include "
                       f"intercompany balances."),
    }
    return dict(open_lbl=open_lbl, close_lbl=close_lbl, short_open=short_open, tiles=tiles, people_tile=people_tile,
                head=head,
                bs_rows=rows, cf_rows=cfr, days=days, ar_rows=ar_rows, ap_rows=ap_rows, ar_pct=ar_pct,
                ap_pct=ap_pct, exp_rows=exp_rows, hc_rows=hc_rows, notes=notes, raw=bs)
