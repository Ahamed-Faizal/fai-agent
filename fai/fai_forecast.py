"""
FAI Sub. Agent - Forecast engine (full-year latest estimate)
============================================================
Builds the rest-of-year forecast (e.g. Nov-Dec after a P10 close) in three layers:

  1. Baseline (code): the remaining-months BUDGET carries seasonality; each line is
     adjusted for its YTD performance vs budget:
        SKU      qty = budget qty x YTD volume ratio; price and unit cost at YTD average
        G&A      budget x YTD actual/budget ratio (unbudgeted: YTD monthly average)
        Payroll  latest-month run-rate (cost per head x headcount, incl. overtime)
     Auto rules: SKU with no sales in the last 2 closed months -> zero (discontinued);
     SKU with no budget -> latest-month run-rate.
  2. Finance Manager assumptions (structured, quantified here, approved by the FM).
  3. Commentary (Claude) explains the outlook; numbers come only from this output.

Latest estimate (LE) = YTD actual + forecast. One sensitivity per entity.
Everything is in natural sign (revenue +, costs +) like the engine; presentation
sign is applied in the report.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pandas as pd

import fai_sub_engine as eng

ASSUMPTION_TYPES = {
    # SKU (revenue/COGS)
    "trend": "Continue YTD trend",
    "budget_pct": "Budget volume plus or minus a percentage (price and cost at YTD level)",
    "run_rate": "Latest-month run-rate (optional uplift)",
    "zero": "Zero (discontinued)",
    "price_to_budget_from": "Price back to budget from a month (cost and volume trend)",
    # G&A
    "budget": "Back to budget",
    "budget_plus": "Budget plus a fixed amount spread over the forecast months",
    "one_off_budget": "YTD overspend is one-off; forecast months at budget",
    "volume_to_budget": "Volume back to budget (price and cost at YTD level) - used for sensitivities",
    # payroll
    "current": "Continue at current headcount and cost per head",
    "no_overtime": "Current headcount, no overtime",
    "headcount_to_budget_from": "Headcount back to budget from a month",
}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def describe(a: dict) -> str:
    """Readable label for an assumption, with its parameters."""
    t = a["type"]
    mon = lambda k: MONTHS[a[k] - 1]  # noqa: E731
    if t == "budget_pct":
        return f"Budget volume {a.get('pct', 0):+.0%}; price and cost at YTD level"
    if t == "run_rate":
        up = a.get("uplift_pct", 0)
        return "Latest-month run-rate" + (f" {up:+.0%}" if up else "")
    if t == "price_to_budget_from":
        return f"Price back to budget from {mon('from_month')}; volume and cost on YTD trend"
    if t == "budget_plus":
        return ("Budget plus catch-up of the YTD underspend" if a["amount"] == "ytd_underspend"
                else f"Budget plus AED {a['amount']:,.0f}")
    if t == "headcount_to_budget_from":
        return f"Headcount back to budget from {mon('from_month')}"
    return {"trend": "Continue YTD trend", "zero": "Zero (discontinued)", "budget": "Back to budget",
            "one_off_budget": "YTD overspend one-off; forecast months at budget",
            "current": "Current headcount and cost per head", "no_overtime": "Current headcount, no overtime",
            "volume_to_budget": "Volume back to budget"}.get(t, ASSUMPTION_TYPES.get(t, t))


def _months(as_of, horizon_to):
    return list(range(as_of + 1, horizon_to + 1))


# ------------------------------------------------------------------ revenue
def _sku_forecast(rev, as_of, months, a):
    """Returns {month: (qty, revenue, cogs)} for one SKU under assumption a."""
    ya = rev[(rev.VERSION == "ACT") & (rev.PERIOD <= as_of)]
    yb = rev[(rev.VERSION == "BUD") & (rev.PERIOD <= as_of)]
    qa, ra, ca = ya.SALES_QTY.sum(), ya.NET_REVENUE_AED.sum(), ya.COGS_AED.sum()
    qb = yb.SALES_QTY.sum()
    last = ya[ya.PERIOD == as_of]
    lq, lr, lc = last.SALES_QTY.sum(), last.NET_REVENUE_AED.sum(), last.COGS_AED.sum()
    price, cost = (ra / qa, ca / qa) if qa else (0.0, 0.0)
    lprice, lcost = (lr / lq, lc / lq) if lq else (price, cost)
    typ = a["type"]
    out = {}
    for m in months:
        b = rev[(rev.VERSION == "BUD") & (rev.PERIOD == m)]
        bq, br, bc = b.SALES_QTY.sum(), b.NET_REVENUE_AED.sum(), b.COGS_AED.sum()
        bp = br / bq if bq else price
        if typ == "zero":
            q, p, c = 0.0, 0.0, 0.0
        elif typ == "run_rate":
            q, p, c = lq * (1 + a.get("uplift_pct", 0.0)), lprice, lcost
        elif typ == "budget_pct":
            q, p, c = bq * (1 + a.get("pct", 0.0)), price, cost
        elif typ == "price_to_budget_from":
            q = bq * (qa / qb) if qb else lq
            p = bp if m >= a["from_month"] else price
            c = cost
        elif typ == "volume_to_budget":            # sensitivity
            q, p, c = bq, price, cost
        else:                                       # trend
            q, p, c = (bq * (qa / qb), price, cost) if qb else (lq, lprice, lcost)
        if a.get("price_increase_pct") and m >= a.get("price_increase_from", 13):   # sensitivity
            p = p * (1 + a["price_increase_pct"])
        out[m] = (q, q * p, q * c)
    return out


def _default_sku_assumption(rev, as_of):
    ya = rev[(rev.VERSION == "ACT") & (rev.PERIOD <= as_of)]
    qb = rev[(rev.VERSION == "BUD") & (rev.PERIOD <= as_of)].SALES_QTY.sum()
    recent = ya[ya.PERIOD > as_of - 2].SALES_QTY.sum()
    if ya.SALES_QTY.sum() > 0 and recent == 0:
        return {"type": "zero", "auto": "no sales in the last 2 closed months"}
    if qb == 0:
        return {"type": "run_rate", "auto": "no budget: latest-month run-rate"}
    return {"type": "trend"}


# ------------------------------------------------------------------ G&A
def _ga_forecast(ga, as_of, months, a):
    ya = ga[(ga.VERSION == "ACT") & (ga.PERIOD <= as_of)].AMOUNT_AED.sum()
    yb = ga[(ga.VERSION == "BUD") & (ga.PERIOD <= as_of)].AMOUNT_AED.sum()
    typ = a["type"]
    out = {}
    for m in months:
        b = ga[(ga.VERSION == "BUD") & (ga.PERIOD == m)].AMOUNT_AED.sum()
        if typ == "zero":
            v = 0.0
        elif typ in ("budget", "one_off_budget"):
            v = b
        elif typ == "budget_plus":
            amt = (yb - ya) if a["amount"] == "ytd_underspend" else a["amount"]
            v = b + amt / len(months)
        elif yb == 0:
            v = ya / as_of
        else:
            v = b * ya / yb
        out[m] = v
    return out


# ------------------------------------------------------------------ payroll
def _pay_forecast(pay, as_of, months, a):
    last = pay[(pay.VERSION == "ACT") & (pay.PERIOD == as_of)]
    hc = last.HEADCOUNT.sum()
    base = (last.BASIC_SALARY_AED + last.ALLOWANCES_AED + last.EOSB_ACCRUAL_AED).sum()
    per_head = base / hc if hc else 0.0
    ot = last.OVERTIME_AED.sum()
    typ = a["type"]
    out = {}
    for m in months:
        bhc = pay[(pay.VERSION == "BUD") & (pay.PERIOD == m)].HEADCOUNT.sum()
        h = bhc if (typ == "headcount_to_budget_from" and m >= a["from_month"]) else hc
        o = 0.0 if typ in ("no_overtime", "headcount_to_budget_from") else ot
        out[m] = (h, h * per_head + o, o)
    return out


# ------------------------------------------------------------------ main
def forecast(extract, as_of: int | None = None, horizon_to: int = 12,
             assumptions: dict | None = None, sensitivity: dict | None = None) -> dict:
    """assumptions: {item_id: {"type": ..., params..., "reason": ...}}"""
    assumptions = assumptions or {}
    d = eng.load_extract(extract)
    rev, ga, pay = d["REV_COGS_SKU"], d["GA_EXP_NATURE"], d["PAYROLL_DEPT"]
    closed = int(rev.loc[rev.VERSION == "ACT", "PERIOD"].max())
    as_of = as_of or closed
    months = _months(as_of, horizon_to)
    known_ids = set(rev.SKU_CODE) | set(ga.GL_ACCOUNT.astype(str)) | set(pay.COST_CENTER)
    unknown = [k for k in assumptions if k not in known_ids]
    if unknown:
        raise ValueError(f"Assumptions refer to unknown items: {unknown}")
    for k, a in assumptions.items():
        if a["type"] not in ASSUMPTION_TYPES:
            raise ValueError(f"{k}: unknown assumption type {a['type']!r}")

    def fy_bud(df, col):
        return df[df.VERSION == "BUD"][col].sum()

    # ---- SKUs
    sku_rows, applied = [], []
    for code, g in rev.groupby("SKU_CODE"):
        default = _default_sku_assumption(g, as_of)
        a = assumptions.get(code, default)
        f = _sku_forecast(g, as_of, months, a)
        fd = f if a is default else _sku_forecast(g, as_of, months, default)
        ya = g[(g.VERSION == "ACT") & (g.PERIOD <= as_of)]
        desc = g.SKU_DESCRIPTION.iloc[0]
        row = {"id": code, "item": desc, "category": g.PRODUCT_CATEGORY.iloc[0],
               "assumption": a["type"], "auto": a.get("auto"),
               "ytd_actual": {"qty": ya.SALES_QTY.sum(), "revenue": ya.NET_REVENUE_AED.sum(), "cogs": ya.COGS_AED.sum()},
               "forecast": {"qty": sum(v[0] for v in f.values()), "revenue": sum(v[1] for v in f.values()),
                            "cogs": sum(v[2] for v in f.values())},
               "rest_budget": {"qty": g[(g.VERSION == "BUD") & g.PERIOD.isin(months)].SALES_QTY.sum(),
                               "revenue": g[(g.VERSION == "BUD") & g.PERIOD.isin(months)].NET_REVENUE_AED.sum(),
                               "cogs": g[(g.VERSION == "BUD") & g.PERIOD.isin(months)].COGS_AED.sum()},
               "fy_budget": {"revenue": fy_bud(g, "NET_REVENUE_AED"), "cogs": fy_bud(g, "COGS_AED")},
               "by_month": {m: {"qty": v[0], "revenue": v[1], "cogs": v[2]} for m, v in f.items()}}
        sku_rows.append(row)
        if code in assumptions:
            gp_a = row["forecast"]["revenue"] - row["forecast"]["cogs"]
            gp_d = sum(v[1] - v[2] for v in fd.values())
            applied.append({"area": "revenue", "id": code, "item": desc, "type": a["type"],
                            "description": describe(a), "params": {k: v for k, v in a.items()
                                                                                    if k not in ("type", "reason")},
                            "reason": a.get("reason"), "impact_vs_trend_op": gp_a - gp_d})

    # ---- G&A
    ga_rows = []
    for gl, g in ga.groupby(ga.GL_ACCOUNT.astype(str)):
        a = assumptions.get(gl, {"type": "trend"})
        f = _ga_forecast(g, as_of, months, a)
        fd = _ga_forecast(g, as_of, months, {"type": "trend"})
        desc = g.GL_DESCRIPTION.iloc[0]
        row = {"id": gl, "item": desc, "assumption": a["type"],
               "ytd_actual": g[(g.VERSION == "ACT") & (g.PERIOD <= as_of)].AMOUNT_AED.sum(),
               "forecast": sum(f.values()),
               "rest_budget": g[(g.VERSION == "BUD") & g.PERIOD.isin(months)].AMOUNT_AED.sum(),
               "fy_budget": fy_bud(g, "AMOUNT_AED"), "by_month": f}
        ga_rows.append(row)
        if gl in assumptions:
            applied.append({"area": "ga", "id": gl, "item": desc, "type": a["type"],
                            "description": describe(a),
                            "params": {k: v for k, v in a.items() if k not in ("type", "reason")},
                            "reason": a.get("reason"), "impact_vs_trend_op": sum(fd.values()) - sum(f.values())})

    # ---- payroll
    pay_rows = []
    for (cc, dept), g in pay.groupby(["COST_CENTER", "DEPARTMENT"]):
        a = assumptions.get(cc, {"type": "current"})
        f = _pay_forecast(g, as_of, months, a)
        fd = _pay_forecast(g, as_of, months, {"type": "current"})
        row = {"id": cc, "item": dept, "assumption": a["type"],
               "ytd_actual": g[(g.VERSION == "ACT") & (g.PERIOD <= as_of)].TOTAL_PAYROLL_AED.sum(),
               "forecast": sum(v[1] for v in f.values()),
               "rest_budget": g[(g.VERSION == "BUD") & g.PERIOD.isin(months)].TOTAL_PAYROLL_AED.sum(),
               "fy_budget": fy_bud(g, "TOTAL_PAYROLL_AED"),
               "closing_headcount_forecast": f[months[-1]][0] if months else None,
               "closing_headcount_budget": g[(g.VERSION == "BUD") & (g.PERIOD == horizon_to)].HEADCOUNT.sum(),
               "by_month": {m: {"headcount": v[0], "cost": v[1], "overtime": v[2]} for m, v in f.items()}}
        pay_rows.append(row)
        if cc in assumptions:
            applied.append({"area": "payroll", "id": cc, "item": dept, "type": a["type"],
                            "description": describe(a),
                            "params": {k: v for k, v in a.items() if k not in ("type", "reason")},
                            "reason": a.get("reason"),
                            "impact_vs_trend_op": sum(v[1] for v in fd.values()) - row["forecast"]})

    # ---- P&L: YTD actual, forecast, LE, rest-of-year budget, FY budget
    def tot(rows, path):
        s = 0.0
        for r in rows:
            v = r
            for p in path:
                v = v[p]
            s += v
        return s

    lines = {
        "revenue": {k: tot(sku_rows, [k, "revenue"]) for k in ("ytd_actual", "forecast", "rest_budget")},
        "cogs": {k: tot(sku_rows, [k, "cogs"]) for k in ("ytd_actual", "forecast", "rest_budget")},
        "ga_expenses": {k: tot(ga_rows, [k]) for k in ("ytd_actual", "forecast", "rest_budget")},
        "payroll": {k: tot(pay_rows, [k]) for k in ("ytd_actual", "forecast", "rest_budget")},
    }
    lines["revenue"]["fy_budget"] = tot(sku_rows, ["fy_budget", "revenue"])
    lines["cogs"]["fy_budget"] = tot(sku_rows, ["fy_budget", "cogs"])
    lines["ga_expenses"]["fy_budget"] = tot(ga_rows, ["fy_budget"])
    lines["payroll"]["fy_budget"] = tot(pay_rows, ["fy_budget"])
    for k in ("ytd_actual", "forecast", "rest_budget", "fy_budget"):
        lines.setdefault("gross_profit", {})[k] = lines["revenue"][k] - lines["cogs"][k]
        lines.setdefault("operating_result", {})[k] = (lines["gross_profit"][k] - lines["ga_expenses"][k]
                                                       - lines["payroll"][k])
    for k, v in lines.items():
        v["latest_estimate"] = v["ytd_actual"] + v["forecast"]
        v["le_vs_budget"] = v["latest_estimate"] - v["fy_budget"]
        v["ytd_budget"] = v["fy_budget"] - v["rest_budget"]

    res = {"as_of_period": as_of, "forecast_months": [MONTHS[m - 1] for m in months],
           "horizon_label": f"{MONTHS[months[0] - 1]}-{MONTHS[months[-1] - 1]}" if months else "",
           "company_code": int(d["info"]["Company Code"]), "company_name": d["info"]["Company Name"],
           "method": "Remaining budget adjusted for YTD volume, price and cost trends; G&A at YTD actual/budget "
                     "ratio; payroll at latest-month run-rate; Finance Manager assumptions applied on top.",
           "pnl": lines, "sku": sku_rows, "ga": ga_rows, "payroll": pay_rows,
           "assumptions_applied": applied,
           "auto_rules_applied": [{"id": r["id"], "item": r["item"], "rule": r["auto"]} for r in sku_rows if r["auto"]]}

    # ---- sensitivity (one per entity): re-run with the extra assumption on top
    if sensitivity:
        extra = copy.deepcopy(assumptions)
        for item in sensitivity["items"]:
            base = extra.get(item, _default_sku_assumption(rev[rev.SKU_CODE == item], as_of))
            extra[item] = {**base, **sensitivity["change"]}
            if sensitivity["change"].get("type"):
                extra[item]["type"] = sensitivity["change"]["type"]
        alt = forecast(extract, as_of, horizon_to, extra, None)
        res["sensitivity"] = {
            "name": sensitivity["name"], "items": sensitivity["items"], "description": sensitivity["description"],
            "impact": {k: alt["pnl"][k]["latest_estimate"] - lines[k]["latest_estimate"]
                       for k in ("revenue", "gross_profit", "operating_result")},
            "operating_result_le": alt["pnl"]["operating_result"]["latest_estimate"]}
    return res


def load_assumptions(path) -> tuple[dict, dict | None, dict]:
    """Assumption file -> (assumptions, sensitivity, fm_reasons)."""
    j = json.loads(Path(path).read_text())
    assumptions = {k: v for k, v in j["assumptions"].items() if v.get("type")}
    reasons = {k: v["reason"] for k, v in j["assumptions"].items() if v.get("reason")}
    return assumptions, j.get("sensitivity"), reasons


if __name__ == "__main__":
    import sys
    a, s, _ = load_assumptions(sys.argv[2]) if len(sys.argv) > 2 else ({}, None, {})
    r = forecast(sys.argv[1], assumptions=a, sensitivity=s)
    for k, v in r["pnl"].items():
        print(f"{k:17} FYbud {v['fy_budget']:>14,.0f}  YTD {v['ytd_actual']:>14,.0f}  FC {v['forecast']:>13,.0f}"
              f"  RestBud {v['rest_budget']:>13,.0f}  LE {v['latest_estimate']:>14,.0f}  LEvsB {v['le_vs_budget']:>12,.0f}")
    for x in r["assumptions_applied"]:
        print("  ", x["id"], x["item"], x["type"], round(x["impact_vs_trend_op"]))
    print(r["auto_rules_applied"])
    if "sensitivity" in r:
        print(r["sensitivity"])
