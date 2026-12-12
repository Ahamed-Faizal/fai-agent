"""
FAI Sub. Agent - balance sheet, cash flow and working capital (code calculates; Claude only interprets).

Actuals only (no budget): opening balance sheet at 31-Dec of the prior year, closing at the period end.

  validate(d, period_to)  15 checks: the sheet balances, ledgers tie to it, movements explain it, and the ageing
                          is possible given the monthly sales and purchases. FAIL blocks the run like the P&L checks;
                          WARN (unusual but possible) is reported and does not block.
  analyse(d, period_to)   statement, indirect cash flow, working-capital days, top 5 receivables / payables with
                          ageing, top 5 stock near expiry with the value at risk, Emirati / expatriate headcount and
                          rule-based decision candidates.

Working-capital days (YTD basis, agreed 7 Dec):
  DSO = (trade + intercompany receivables) / revenue x days     DIO = inventory / cost of sales x days
  DPO = (trade + intercompany payables) / cost of sales x days   CCC = DSO + DIO - DPO
  days = calendar days to the period end (304 for Oct); opening uses the prior full year and 365.
"""
from __future__ import annotations

import calendar
from datetime import date

import pandas as pd

import fai_bs_checks as bc

BS_SHEETS = bc.BS_SHEETS
TOL = 1.0
NEAR_EXPIRY_DAYS = 90
OVERDUE_DECISION_AED = 250_000     # a customer with more than this over 90 days becomes a decision
AT_RISK_DECISION_AED = 50_000      # stock likely to expire unsold above this becomes a decision
TOP_N = 5
MIN_RISK_LISTED = 10_000           # smaller amounts at risk are counted in the total but not named

LINE_ORDER = ["Cash and bank", "Trade receivables", "Intercompany receivables", "Inventory",
              "Prepayments and other receivables", "Property, plant and equipment", "Investment in subsidiaries",
              "Trade payables",
              "Intercompany payables", "Accruals and other payables", "End-of-service benefits", "Share capital",
              "Retained earnings", "Profit for the period"]
WORKING_CAPITAL = {"Trade receivables": 1, "Intercompany receivables": 1, "Inventory": 1,
                   "Prepayments and other receivables": 1, "Trade payables": -1, "Intercompany payables": -1,
                   "Accruals and other payables": -1}


def r2(x):
    return round(float(x) + 0.0, 2)


def has_bs(d: dict) -> bool:
    return all(s in d for s in BS_SHEETS)


def period_dates(fy: int, period_to: int):
    close = date(fy, period_to, calendar.monthrange(fy, period_to)[1])
    return date(fy - 1, 12, 31), close, (close - date(fy - 1, 12, 31)).days


def _cols(d):
    bs = d["BS_BALANCES"]
    cols = sorted(c for c in bs.columns if c.startswith("BALANCE_"))
    return bs, cols[0], cols[1]


def _line(bs, col, name):
    return float(bs.loc[bs.BS_LINE == name, col].sum())


def _ytd(d, sheet, period_to):
    x = d[sheet]
    return x[(x.VERSION == "ACT") & (x.PERIOD <= period_to)]


def _pnl(d, period_to):
    r = _ytd(d, "REV_COGS_SKU", period_to)
    ga = _ytd(d, "GA_EXP_NATURE", period_to)
    pay = _ytd(d, "PAYROLL_DEPT", period_to)
    rev, cogs = float(r.NET_REVENUE_AED.sum()), float(r.COGS_AED.sum())
    dep_ga = float(ga[ga.GL_DESCRIPTION.str.contains("depreciation", case=False)].AMOUNT_AED.sum())
    return dict(revenue=rev, cogs=cogs, operating_profit=rev - cogs - float(ga.AMOUNT_AED.sum())
                - float(pay.TOTAL_PAYROLL_AED.sum()), dep_ga=dep_ga, eosb_charge=float(pay.EOSB_ACCRUAL_AED.sum()))


def _cf_item(d, item):
    cf = d["CASH_FLOW_ITEMS"]
    return float(cf.loc[cf.ITEM == item, "AMOUNT_AED"].sum())


# ----------------------------------------------------------------- validation
def validate(d: dict, period_to: int) -> list[dict]:
    checks = []

    def add(cid, name, ok, detail, warn=False):
        checks.append({"id": f"BS-{cid}", "check": name,
                       "status": "PASS" if ok else ("WARN" if warn else "FAIL"), "detail": detail})

    bs, o, c = _cols(d)
    p = _pnl(d, period_to)
    for i, col in ((1, o), (2, c)):
        s = float(bs[col].sum())
        add(i, f"Balance sheet balances at {col[-10:]}", abs(s) <= TOL,
            "Assets equal liabilities and equity" if abs(s) <= TOL else f"Out of balance by AED {s:,.2f}")

    pfp = -_line(bs, c, "Profit for the period")
    add(3, "Profit for the period equals YTD operating profit", abs(pfp - p["operating_profit"]) <= TOL,
        f"Balance sheet AED {pfp:,.2f} vs P&L AED {p['operating_profit']:,.2f}")

    for i, sheet, bs_line, sign, what in ((4, "AR_AGEING", "Trade receivables", 1, "Customer ledger"),
                                          (5, "AP_AGEING", "Trade payables", -1, "Supplier ledger")):
        led = float(d[sheet].BALANCE_AED.sum())
        bal = sign * _line(bs, c, bs_line)
        add(i, f"{what} ties to {bs_line.lower()}", abs(led - bal) <= TOL,
            f"Ledger AED {led:,.2f} vs balance sheet AED {bal:,.2f}")

    inv = float(d["INVENTORY_BATCHES"].VALUE_AED.sum())
    add(6, "Stock batches tie to inventory", abs(inv - _line(bs, c, "Inventory")) <= TOL,
        f"Batches AED {inv:,.2f} vs balance sheet AED {_line(bs, c, 'Inventory'):,.2f}")

    icb = d["IC_BALANCES"]
    ic_led = float(icb.BALANCE_AED.sum())
    ic_bs = _line(bs, c, "Intercompany receivables") - _line(bs, c, "Intercompany payables")
    add(7, "Intercompany balance on the balance sheet equals the IC ledger", abs(abs(ic_led) - abs(ic_bs)) <= TOL,
        f"IC ledger AED {ic_led:,.2f} vs balance sheet AED {abs(ic_bs):,.2f}")

    hc = d["HEADCOUNT_NATIONALITY"]
    pay = _ytd(d, "PAYROLL_DEPT", period_to)
    pay_hc = int(pay[pay.PERIOD == period_to].HEADCOUNT.sum())
    ok = int(hc.TOTAL.sum()) == pay_hc and bool((hc.EMIRATI + hc.EXPATRIATE == hc.TOTAL).all())
    add(8, "Emirati + expatriate headcount ties to payroll", ok,
        f"Nationality split {int(hc.TOTAL.sum())} vs payroll {pay_hc} at period end")

    ppe = bs[bs.BS_LINE == "Property, plant and equipment"]
    cost_mv = float(ppe[ppe[c] > 0][c].sum() - ppe[ppe[o] > 0][o].sum())
    dep_mv = -float(ppe[ppe[c] < 0][c].sum() - ppe[ppe[o] < 0][o].sum())
    capex, dep = -_cf_item(d, "CAPEX"), p["dep_ga"] + _cf_item(d, "DEPRECIATION_COGS")
    add(9, "Fixed asset movement = capex and depreciation", abs(cost_mv - capex) <= TOL and abs(dep_mv - dep) <= TOL,
        f"Cost +AED {cost_mv:,.0f} vs capex AED {capex:,.0f}; depreciation AED {dep_mv:,.0f} vs P&L AED {dep:,.0f}")

    eosb_mv = -(_line(bs, c, "End-of-service benefits") - _line(bs, o, "End-of-service benefits"))
    eosb_exp = p["eosb_charge"] + _cf_item(d, "EOSB_PAID")
    add(10, "End-of-service provision movement = charge less payments", abs(eosb_mv - eosb_exp) <= TOL,
        f"Provision +AED {eosb_mv:,.0f} vs charge less paid AED {eosb_exp:,.0f}")

    re_mv = -(_line(bs, c, "Retained earnings") - _line(bs, o, "Retained earnings"))
    add(11, "Retained earnings movement = dividends paid", abs(re_mv - _cf_item(d, "DIVIDEND")) <= TOL,
        f"Retained earnings AED {re_mv:,.0f} vs dividends AED {_cf_item(d, 'DIVIDEND'):,.0f}")

    known = set(LINE_ORDER)
    unknown = sorted(set(bs.BS_LINE) - known)
    cf = cash_flow(d, period_to)
    add(12, "Cash flow explains the movement in cash", not unknown and abs(cf["difference"]) <= TOL,
        f"Unmapped balance sheet lines: {', '.join(unknown)}" if unknown else
        f"Cash flow AED {cf['net_movement']:,.0f} vs cash movement AED {cf['cash_movement']:,.0f}")

    # reasonableness (review 7 Dec): no ageing bucket can exceed the month's sales or purchases that created it
    for i, sheet, act, what in ((13, "AR_AGEING", bc.monthly_sales(d), "Receivables"),
                                (14, "AP_AGEING", bc.monthly_purchases(d), "Payables")):
        res = bc._ageing_checks(d[sheet], act, what, "sales" if what == "Receivables" else "purchases")
        bad = [x for x in res if not x["ok"]]
        add(i, f"{what} ageing is possible given monthly {'sales' if i == 13 else 'purchases'}", not bad,
            "Each bucket is within the month that created it (highest: "
            f"{max(x['ratio'] for x in res if x['ratio'] is not None):.0%})" if not bad else
            "; ".join(f"{x['check']}: AED {x['balance']:,} vs AED {x['limit']:,}" for x in bad))

    r = _ytd(d, "REV_COGS_SKU", period_to)
    per_month = r.groupby("SKU_CODE").COGS_AED.sum() / period_to
    stock = d["INVENTORY_BATCHES"].groupby("SKU_CODE").VALUE_AED.sum()
    cover = (stock / per_month.reindex(stock.index)).fillna(float("inf"))
    high = cover[cover > bc.MAX_COVER_MONTHS]
    add(15, f"No product holds more than {bc.MAX_COVER_MONTHS:g} months of stock", high.empty,
        f"Highest cover {cover.max():.1f} months ({cover.idxmax()})" if high.empty else
        "; ".join(f"{k}: {v:.1f} months" for k, v in high.items()), warn=True)
    return checks


# ----------------------------------------------------------------- analysis
def statement(d: dict) -> dict:
    bs, o, c = _cols(d)
    g = bs.groupby(["BS_SECTION", "BS_LINE"], sort=False)[[o, c]].sum().reset_index()
    g["order"] = g.BS_LINE.map({k: i for i, k in enumerate(LINE_ORDER)})
    lines = []
    for _, x in g.sort_values("order").iterrows():
        sign = 1 if x.BS_SECTION == "Assets" else -1      # show liabilities and equity as positive amounts
        lines.append({"section": x.BS_SECTION, "line": x.BS_LINE, "open": r2(sign * x[o]), "close": r2(sign * x[c]),
                      "movement": r2(sign * (x[c] - x[o]))})
    tot = {}
    for sec in ("Assets", "Liabilities", "Equity"):
        tot[sec.lower()] = {k: r2(sum(l[k] for l in lines if l["section"] == sec)) for k in ("open", "close", "movement")}
    nwc = {k: r2(sum(WORKING_CAPITAL[l["line"]] * l[k] for l in lines if l["line"] in WORKING_CAPITAL))
           for k in ("open", "close", "movement")}
    return {"as_at": {"open": o[-10:], "close": c[-10:]}, "lines": lines, "totals": tot, "net_working_capital": nwc}


def cash_flow(d: dict, period_to: int) -> dict:
    bs, o, c = _cols(d)
    p = _pnl(d, period_to)

    def mv(name):
        return _line(bs, c, name) - _line(bs, o, name)
    dep = p["dep_ga"] + _cf_item(d, "DEPRECIATION_COGS")
    items = [
        ("Operating profit", p["operating_profit"]),
        ("Depreciation", dep),
        ("End-of-service charge less payments", -mv("End-of-service benefits")),
        ("(Increase) in trade receivables", -mv("Trade receivables")),
        ("(Increase) in intercompany receivables", -mv("Intercompany receivables")),
        ("(Increase) in inventory", -mv("Inventory")),
        ("(Increase) in prepayments", -mv("Prepayments and other receivables")),
        ("Increase in trade payables", -mv("Trade payables")),
        ("Increase in intercompany payables", -mv("Intercompany payables")),
        ("Increase in accruals", -mv("Accruals and other payables")),
    ]
    items = [(k, v) for k, v in items if abs(v) > 0.005 or k in ("Operating profit", "Depreciation")]
    cfo = sum(v for _, v in items)
    capex, div = _cf_item(d, "CAPEX"), _cf_item(d, "DIVIDEND")
    net = cfo + capex + div
    cash_mv = mv("Cash and bank")
    return {"operating": [{"item": k, "amount": r2(v)} for k, v in items],
            "cash_from_operations": r2(cfo),
            "cash_conversion_pct": round(cfo / p["operating_profit"] * 100, 1) if p["operating_profit"] else None,
            "investing": [{"item": "Purchase of property, plant and equipment", "amount": r2(capex)}],
            "financing": [{"item": "Dividend paid to parent", "amount": r2(div)}],
            "free_cash_flow": r2(cfo + capex),
            "net_movement": r2(net), "opening_cash": r2(_line(bs, o, "Cash and bank")),
            "closing_cash": r2(_line(bs, c, "Cash and bank")), "cash_movement": r2(cash_mv),
            "difference": r2(net - cash_mv)}


def working_capital_days(d: dict, period_to: int, days_ytd: int) -> dict:
    bs, o, c = _cols(d)
    p = _pnl(d, period_to)
    py = d["PRIOR_YEAR_PL"].set_index("LINE").AMOUNT_AED

    def calc(col, rev, cogs, days):
        rec = _line(bs, col, "Trade receivables") + _line(bs, col, "Intercompany receivables")
        pay = -(_line(bs, col, "Trade payables") + _line(bs, col, "Intercompany payables"))
        inv = _line(bs, col, "Inventory")
        dso, dio, dpo = rec / rev * days, inv / cogs * days, pay / cogs * days
        return {"dso": round(dso), "dio": round(dio), "dpo": round(dpo), "ccc": round(dso) + round(dio) - round(dpo),  # from the rounded days so the table adds up (MIS review 9 Dec)
                "days_in_period": days, "revenue": r2(rev), "cogs": r2(cogs)}
    op = calc(o, float(py["REVENUE"]), float(py["COGS"]), 365)
    cl = calc(c, p["revenue"], p["cogs"], days_ytd)
    return {"basis": f"YTD: balances / YTD revenue or cost of sales x {days_ytd} days; opening on the prior year x 365",
            "open": op, "close": cl, "change": {k: cl[k] - op[k] for k in ("dso", "dio", "dpo", "ccc")}}


def _ledger_top(df, id_col, name_col, extra):
    rows = df[~df[name_col].str.startswith("Other ")].sort_values("BALANCE_AED", ascending=False).head(TOP_N)
    total = float(df.BALANCE_AED.sum())
    out = []
    for _, x in rows.iterrows():
        out.append({"id": x[id_col], "name": x[name_col], **{k: x[v] for k, v in extra.items()},
                    "credit_terms_days": int(x.CREDIT_TERMS_DAYS), "balance": r2(x.BALANCE_AED),
                    "share_of_total_pct": round(x.BALANCE_AED / total * 100, 1),
                    "ageing": {lab: r2(x[b]) for lab, b in zip(("0_30", "31_60", "61_90", "over_90"), bc.BUCKETS)}})
    ageing = {lab: r2(df[b].sum()) for lab, b in zip(("0_30", "31_60", "61_90", "over_90"), bc.BUCKETS)}
    ledger = [{"id": x[id_col], "name": x[name_col], "credit_terms_days": int(x.CREDIT_TERMS_DAYS),
               "balance": r2(x.BALANCE_AED),
               "ageing": {lab: r2(x[b]) for lab, b in zip(("0_30", "31_60", "61_90", "over_90"), bc.BUCKETS)}}
              for _, x in df.iterrows()]
    return {"total": r2(total), "accounts": len(df), "ageing_total": ageing,
            "top5_share_pct": round(sum(r["balance"] for r in out) / total * 100, 1), "top": out,
            "ledger": ledger}


def near_expiry(d: dict, period_to: int, close: date, days_ytd: int) -> dict:
    b = d["INVENTORY_BATCHES"].copy()
    b["days_left"] = (pd.to_datetime(b.EXPIRY_DATE) - pd.Timestamp(close)).dt.days
    r = _ytd(d, "REV_COGS_SKU", period_to)
    daily = r.groupby("SKU_CODE").COGS_AED.sum() / days_ytd
    rows = []
    for sku, g in b.sort_values("days_left").groupby("SKU_CODE", sort=False):
        sold_by_day = daily.get(sku, 0.0)
        cum = 0.0
        risk_so_far = 0.0
        for _, x in g.sort_values("days_left").iterrows():      # first-expiry, first-out
            cum += x.VALUE_AED
            risk = max(0.0, cum - sold_by_day * max(x.days_left, 0)) - risk_so_far
            risk_so_far += risk
            if x.days_left <= NEAR_EXPIRY_DAYS:
                rows.append({"sku": sku, "description": x.SKU_DESCRIPTION, "batch": x.BATCH_NO,
                             "location": x.LOCATION, "value": r2(x.VALUE_AED), "expiry_date": str(x.EXPIRY_DATE)[:10],
                             "days_left": int(x.days_left),
                             "days_of_sales": round(x.VALUE_AED / sold_by_day) if sold_by_day else None,
                             "sold_per_day": r2(sold_by_day), "at_risk": r2(risk)})
    rows.sort(key=lambda x: -x["value"])
    return {"window_days": NEAR_EXPIRY_DAYS, "total": r2(sum(x["value"] for x in rows)),
            "at_risk_total": r2(sum(x["at_risk"] for x in rows)), "batches": len(rows),
            "share_of_inventory_pct": round(sum(x["value"] for x in rows) / float(b.VALUE_AED.sum()) * 100, 1),
            "method": "At risk = value not sold before expiry at the YTD daily sales rate, oldest batch sold first",
            "top": rows[:TOP_N], "all": sorted(rows, key=lambda x: (x["sku"], x["days_left"]))}


def headcount(d: dict) -> dict:
    hc = d["HEADCOUNT_NATIONALITY"]
    em, tot = int(hc.EMIRATI.sum()), int(hc.TOTAL.sum())
    return {"emirati": em, "expatriate": int(hc.EXPATRIATE.sum()), "total": tot,
            "emirati_pct": round(em / tot * 100, 1) if tot else None,
            "by_department": [{"cost_center": x.COST_CENTER, "department": x.DEPARTMENT, "emirati": int(x.EMIRATI),
                               "expatriate": int(x.EXPATRIATE), "total": int(x.TOTAL)} for x in hc.itertuples()]}


def decision_candidates(ledger: pd.DataFrame, exp: dict) -> list[dict]:
    from fai_format import aed
    out = []
    named = ledger[~ledger.CUSTOMER_NAME.str.startswith("Other ")].sort_values("OVER_90_AED", ascending=False)
    late = [{"name": x.CUSTOMER_NAME, "ageing": {"over_90": float(x.OVER_90_AED)}}
            for x in named.itertuples() if x.OVER_90_AED >= OVERDUE_DECISION_AED]
    if late:
        out.append({"id": "AR90", "source": "Receivables over 90 days",
                    "item": ", ".join(f"{x['name']} {aed(x['ageing']['over_90'])}" for x in late),
                    # live run 12 Dec: say these are the named customers, not all receivables over 90 days
                    "impact": f"{aed(sum(x['ageing']['over_90'] for x in late))} over 90 days at the customers named "
                              f"(all customers: {aed(float(ledger.OVER_90_AED.sum()))})",
                    "in_forecast": "n/a (balance sheet)", "owner": "Commercial / Credit control"})
    risky = [x for x in exp["top"] if x["at_risk"] >= MIN_RISK_LISTED]
    if exp["at_risk_total"] >= AT_RISK_DECISION_AED:
        out.append({"id": "EXP", "source": "Stock near expiry",
                    "item": ", ".join(f"{x['description']} ({x['days_left']} days)" for x in risky),
                    "impact": f"{aed(exp['at_risk_total'])} stock likely to expire unsold",
                    "in_forecast": "No (no write-off assumed)", "owner": "Supply chain / Commercial"})
    return out


def analyse(d: dict, period_to: int, fiscal_year: int) -> dict:
    _, close, days_ytd = period_dates(fiscal_year, period_to)
    ar = _ledger_top(d["AR_AGEING"], "CUSTOMER_ID", "CUSTOMER_NAME", {"channel": "CHANNEL"})
    ap = _ledger_top(d["AP_AGEING"], "SUPPLIER_ID", "SUPPLIER_NAME", {"category": "CATEGORY"})
    exp = near_expiry(d, period_to, close, days_ytd)
    st = statement(d)
    cash = {k: next(l for l in st["lines"] if l["line"] == "Cash and bank")[k] for k in ("open", "close", "movement")}
    kpi = {}
    for key, ln in (("trade_receivables", "Trade receivables"), ("trade_payables", "Trade payables"),
                    ("inventory", "Inventory")):
        x = next(l for l in st["lines"] if l["line"] == ln)
        kpi[key] = {k: x[k] for k in ("open", "close", "movement")}
    return {
        "basis": "Actuals only (no budget). Opening 31-Dec prior year; closing at period end.",
        "days_in_period": days_ytd,
        "statement": st,
        "dashboard": {"cash": cash, **kpi, "net_working_capital": st["net_working_capital"]},
        "cash_flow": cash_flow(d, period_to),
        "working_capital_days": working_capital_days(d, period_to, days_ytd),
        "receivables": ar,
        "payables": ap,
        "near_expiry": exp,
        "headcount": headcount(d),
        "decision_candidates": decision_candidates(d["AR_AGEING"], exp),
    }


# ----------------------------------------------------------------- group (FAI Grp. Agent)
BUCKET_KEYS = ("0_30", "31_60", "61_90", "over_90")


def _merge_ledgers(packs, side, short):
    """Combine the subsidiaries' ledgers by counterparty name (e.g. Saffron Bay buys from both)."""
    merged = {}
    for p in packs:
        code = p["header"]["company_code"]
        for x in p["balance_sheet"][side]["ledger"]:
            if x["name"].startswith("Other ") or x["name"].startswith(tuple(short.values())):
                key = f"{x['name']} [{short[code]}]"      # 'other' buckets and IC-related lines stay per entity
            else:
                key = x["name"]
            m = merged.setdefault(key, {"name": key, "entities": [], "terms": set(), "balance": 0.0,
                                        "ageing": {k: 0.0 for k in BUCKET_KEYS}})
            m["entities"].append(short[code])
            m["terms"].add(x["credit_terms_days"])
            m["balance"] += x["balance"]
            for k in BUCKET_KEYS:
                m["ageing"][k] += x["ageing"][k]
    rows = list(merged.values())
    total = sum(r["balance"] for r in rows)
    named = sorted([r for r in rows if not r["name"].startswith("Other ")], key=lambda r: -r["balance"])[:TOP_N]
    top = [{"id": r["name"], "name": r["name"], "entities": ", ".join(r["entities"]),
            "credit_terms_days": "/".join(str(t) for t in sorted(r["terms"])), "balance": r2(r["balance"]),
            "share_of_total_pct": round(r["balance"] / total * 100, 1),
            "ageing": {k: r2(v) for k, v in r["ageing"].items()}} for r in named]
    ageing = {k: r2(sum(r["ageing"][k] for r in rows)) for k in BUCKET_KEYS}
    return {"total": r2(total), "accounts": len(rows), "ageing_total": ageing,
            "top5_share_pct": round(sum(t["balance"] for t in top) / total * 100, 1), "top": top}


def consolidate(packages: list[dict], group_pnl: dict, short: dict) -> dict | None:
    """Group balance sheet = sum of the subsidiaries with intercompany balances eliminated.
    The parent company (1000) is not modelled, so equity is the subsidiaries' combined equity and dividends
    paid to the parent leave the group."""
    packs = [p for p in packages if p.get("balance_sheet")]
    if len(packs) != len(packages) or not packs:
        return None
    sts = [p["balance_sheet"]["statement"] for p in packs]
    lines = {}
    for st in sts:
        for l in st["lines"]:
            g = lines.setdefault(l["line"], {"section": l["section"], "line": l["line"], "open": 0.0, "close": 0.0})
            g["open"] += l["open"]
            g["close"] += l["close"]
    elim = {}
    for col in ("open", "close"):
        rec = lines.get("Intercompany receivables", {}).get(col, 0.0)
        pay = lines.get("Intercompany payables", {}).get(col, 0.0)
        elim[col] = {"receivable": r2(rec), "payable": r2(pay), "difference": r2(rec - pay)}
    for name in ("Intercompany receivables", "Intercompany payables"):
        lines.pop(name, None)
    # head office: investment in subsidiaries against their share capital; dividends received against
    # the subsidiaries' retained earnings (the dividend income is inside the head office's profit)
    hq = next((p for p in packs if p.get("is_head_office")), None)
    subs = [p for p in packs if not p.get("is_head_office")]
    inv_elim = {"open": 0.0, "close": 0.0}
    div_elim = 0.0
    if hq:
        inv = lines.pop("Investment in subsidiaries", {"open": 0.0, "close": 0.0})
        sub_sc = {col: sum(l[col] for p in subs for l in p["balance_sheet"]["statement"]["lines"]
                           if l["line"] == "Share capital") for col in ("open", "close")}
        for col in ("open", "close"):
            inv_elim[col] = inv[col]
            lines["Share capital"][col] -= sub_sc[col]
            if abs(inv[col] - sub_sc[col]) > TOL:      # shown openly; BS-G5 fails
                lines.setdefault("Goodwill / investment difference", {
                    "section": "Assets", "line": "Goodwill / investment difference", "open": 0.0, "close": 0.0})
                lines["Goodwill / investment difference"][col] = inv[col] - sub_sc[col]
        div_elim = hq["balance_sheet"]["dividend_income"]
        lines["Profit for the period"]["close"] -= div_elim
        lines["Retained earnings"]["close"] += div_elim
    if any(abs(elim[c]["difference"]) > TOL for c in elim):       # only possible with an override: shown openly
        lines["Intercompany difference (unreconciled)"] = {
            "section": "Assets", "line": "Intercompany difference (unreconciled)",
            "open": elim["open"]["difference"], "close": elim["close"]["difference"]}
    order = {k: i for i, k in enumerate(LINE_ORDER + ["Intercompany difference (unreconciled)"])}
    out_lines = [{**l, "open": r2(l["open"]), "close": r2(l["close"]), "movement": r2(l["close"] - l["open"])}
                 for l in sorted(lines.values(), key=lambda l: order.get(l["line"], 99))]
    tot = {sec.lower(): {k: r2(sum(l[k] for l in out_lines if l["section"] == sec)) for k in ("open", "close", "movement")}
           for sec in ("Assets", "Liabilities", "Equity")}
    nwc = {k: r2(sum(WORKING_CAPITAL.get(l["line"], 0) * l[k] for l in out_lines)) for k in ("open", "close", "movement")}
    statement_ = {"as_at": sts[0]["as_at"], "lines": out_lines, "totals": tot, "net_working_capital": nwc}

    # cash flow: add up; intercompany movements cancel out
    cfs = [p["balance_sheet"]["cash_flow"] for p in packs]
    op_items = {}
    for cf in cfs:
        for x in cf["operating"]:
            if "intercompany" in x["item"]:
                continue
            op_items[x["item"]] = op_items.get(x["item"], 0.0) + x["amount"]
    ic_net = sum(x["amount"] for cf in cfs for x in cf["operating"] if "intercompany" in x["item"])
    if abs(ic_net) > TOL:
        op_items["Intercompany settlement difference"] = ic_net
    cfo = sum(op_items.values())
    capex = sum(x["amount"] for cf in cfs for x in cf["investing"] if not x.get("intra_group"))
    if hq:    # the subsidiaries' dividends go to the head office: eliminated; only the head office pays out
        div = sum(x["amount"] for x in hq["balance_sheet"]["cash_flow"]["financing"])
    else:
        div = sum(cf["financing"][0]["amount"] for cf in cfs)
    cash = next(l for l in out_lines if l["line"] == "Cash and bank")
    op_profit = op_items.get("Operating profit", 0.0)
    cash_flow_ = {"operating": [{"item": k, "amount": r2(v)} for k, v in op_items.items()],
                  "cash_from_operations": r2(cfo),
                  "cash_conversion_pct": round(cfo / op_profit * 100, 1) if op_profit else None,
                  "investing": [{"item": "Purchase of property, plant and equipment", "amount": r2(capex)}],
                  "financing": [{"item": "Dividends paid to shareholders" if hq else
                                 "Dividends paid to head office (outside this report)", "amount": r2(div)}],
                  "free_cash_flow": r2(cfo + capex), "net_movement": r2(cfo + capex + div),
                  "opening_cash": cash["open"], "closing_cash": cash["close"], "cash_movement": cash["movement"],
                  "difference": r2(cfo + capex + div - cash["movement"])}

    # days on the eliminated group figures (trade balances only; group revenue and cost of sales after IC elimination)
    wcs = [p["balance_sheet"]["working_capital_days"] for p in packs]
    days_ytd = wcs[0]["close"]["days_in_period"]
    rev, cogs = group_pnl["revenue"]["actual"], abs(group_pnl["cogs"]["actual"])
    rev_o, cogs_o = sum(w["open"]["revenue"] for w in wcs), sum(w["open"]["cogs"] for w in wcs)
    L = {l["line"]: l for l in out_lines}

    def days(col, rv, cg, n):
        dso = L["Trade receivables"][col] / rv * n
        dio = L["Inventory"][col] / cg * n
        dpo = L["Trade payables"][col] / cg * n
        return {"dso": round(dso), "dio": round(dio), "dpo": round(dpo), "ccc": round(dso) + round(dio) - round(dpo),  # from the rounded days so the table adds up (MIS review 9 Dec)
                "days_in_period": n, "revenue": r2(rv), "cogs": r2(cg)}
    o, c = days("open", rev_o, cogs_o, 365), days("close", rev, cogs, days_ytd)
    wc_ = {"basis": f"Group, after intercompany elimination: trade balances / YTD revenue or cost of sales x "
                    f"{days_ytd} days; opening on FY2025 x 365", "open": o, "close": c,
           "change": {k: c[k] - o[k] for k in ("dso", "dio", "dpo", "ccc")}}

    ar = _merge_ledgers(packs, "receivables", short)
    ap = _merge_ledgers(packs, "payables", short)
    exps = [p["balance_sheet"]["near_expiry"] for p in packs]
    top_exp = sorted([{**x, "description": f"{x['description']} [{short[p['header']['company_code']]}]"}
                      for p in packs for x in p["balance_sheet"]["near_expiry"]["top"]], key=lambda x: -x["value"])
    inv_close = L["Inventory"]["close"]
    exp_ = {"window_days": NEAR_EXPIRY_DAYS, "total": r2(sum(e["total"] for e in exps)),
            "at_risk_total": r2(sum(e["at_risk_total"] for e in exps)), "batches": sum(e["batches"] for e in exps),
            "share_of_inventory_pct": round(sum(e["total"] for e in exps) / inv_close * 100, 1),
            "method": exps[0]["method"], "top": top_exp[:TOP_N],
            "all": [{**x, "description": f"{x['description']} [{short[p['header']['company_code']]}]"}
                    for p in packs for x in (p["balance_sheet"]["near_expiry"].get("all")
                                             or p["balance_sheet"]["near_expiry"]["top"])]}
    hcs = [(p["header"], p["balance_sheet"]["headcount"]) for p in packs]
    em, tot_hc = sum(h["emirati"] for _, h in hcs), sum(h["total"] for _, h in hcs)
    hc_ = {"emirati": em, "expatriate": tot_hc - em, "total": tot_hc, "emirati_pct": round(em / tot_hc * 100, 1),
           "by_department": [{"cost_center": str(hd["company_code"]), "department": short[hd["company_code"]],
                              "emirati": h["emirati"], "expatriate": h["expatriate"], "total": h["total"]}
                             for hd, h in hcs]}

    from fai_format import aed
    dec = []
    late = [x for x in ar["top"] if x["ageing"]["over_90"] >= OVERDUE_DECISION_AED]
    if late:
        dec.append({"id": "G-AR90", "source": "Receivables over 90 days",
                    "item": ", ".join(f"{x['name']} {aed(x['ageing']['over_90'])} ({x['entities']})" for x in late),
                    "impact": f"{aed(sum(x['ageing']['over_90'] for x in late))} over 90 days at the customers named "
                              f"(all customers: {aed(ar['ageing_total']['over_90'])})",
                    "in_forecast": "n/a (balance sheet)", "owner": "Group CFO / Commercial"})
    if exp_["at_risk_total"] >= AT_RISK_DECISION_AED:
        dec.append({"id": "G-EXP", "source": "Stock near expiry",
                    "item": ", ".join(x["description"] for x in top_exp if x["at_risk"] >= MIN_RISK_LISTED),
                    "impact": f"{aed(exp_['at_risk_total'])} stock likely to expire unsold",
                    "in_forecast": "No (no write-off assumed)", "owner": "Supply chain"})
    checks = ([
        {"id": "BS-G5", "check": "Head office investment eliminated against the subsidiaries' share capital",
         "status": "PASS" if "Goodwill / investment difference" not in lines else "FAIL",
         "detail": f"Investment AED {inv_elim['close']:,.0f}; dividends of AED {div_elim:,.0f} eliminated against "
                   f"retained earnings"}] if hq else [])
    checks = [
        {"id": "BS-G1", "check": "Group balance sheet balances at both dates",
         "status": "PASS" if all(abs(tot["assets"][k] - tot["liabilities"][k] - tot["equity"][k]) <= TOL * 2
                                 for k in ("open", "close")) else "FAIL",
         "detail": f"Assets AED {tot['assets']['close']:,.0f} = liabilities and equity "
                   f"AED {tot['liabilities']['close'] + tot['equity']['close']:,.0f}"},
        {"id": "BS-G2", "check": "Intercompany balances eliminate in full",
         "status": "PASS" if all(abs(elim[k]["difference"]) <= TOL for k in elim) else "FAIL",
         "detail": f"Receivable AED {elim['close']['receivable']:,.0f} vs payable AED {elim['close']['payable']:,.0f} "
                   f"at close; AED {elim['open']['receivable']:,.0f} vs AED {elim['open']['payable']:,.0f} at open"},
        {"id": "BS-G3", "check": "Group profit for the period equals group operating profit",
         "status": "PASS" if abs(L["Profit for the period"]["close"] - group_pnl["operating_result"]["actual"]) <= TOL * 2
         else "FAIL",
         "detail": f"Balance sheet AED {L['Profit for the period']['close']:,.0f} vs P&L "
                   f"AED {group_pnl['operating_result']['actual']:,.0f}"},
        {"id": "BS-G4", "check": "Group cash flow explains the movement in cash",
         "status": "PASS" if abs(cash_flow_["difference"]) <= TOL * 2 else "FAIL",
         "detail": f"Cash flow AED {cash_flow_['net_movement']:,.0f} vs movement AED {cash['movement']:,.0f}"},
    ] + checks
    return {"basis": ("Group = head office (1000) + Dune & Date Foods + Mirage Sips, with intercompany balances, "
                      "the investment in subsidiaries and intra-group dividends eliminated." if hq else
                      "Group = Dune & Date Foods + Mirage Sips with intercompany balances eliminated. The parent "
                      "(1000) is not modelled: equity is the subsidiaries' combined equity."),
            "head_office_eliminations": {"investment": inv_elim, "dividends": r2(div_elim)} if hq else None,
            "days_in_period": days_ytd, "statement": statement_,
            "dashboard": {"cash": {k: cash[k] for k in ("open", "close", "movement")},
                          **{key: {k: L[ln][k] for k in ("open", "close", "movement")}
                             for key, ln in (("trade_receivables", "Trade receivables"),
                                             ("trade_payables", "Trade payables"), ("inventory", "Inventory"))},
                          "net_working_capital": nwc},
            "cash_flow": cash_flow_, "working_capital_days": wc_, "receivables": ar, "payables": ap,
            "near_expiry": exp_, "headcount": hc_, "decision_candidates": dec, "ic_elimination": elim,
            "checks": checks}
