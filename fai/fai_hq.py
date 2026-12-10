"""
FAI Grp. Agent - head office (Falcon Crest Group, 1000).

The head office has no ERP extract and no Sub. Agent package: Group Finance keeps its books, and FAI Grp.
Agent reads them directly and shapes them like a subsidiary package so the consolidation can treat all three
companies the same way. Code calculates everything here; nothing is estimated.

Head office P&L: head-office G&A and payroll (operating costs) plus dividend income from the subsidiaries,
which is below operating profit and eliminated on consolidation.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

HQ_FILE = Path(__file__).resolve().parent.parent / "data" / "FCG_1000_HQ_FY2026_P10.xlsx"
CODE, SHORT = 1000, "Head office"
OPEN, CLOSE = "BALANCE_2025-12-31", "BALANCE_2026-10-31"
ZERO = {"actual": 0.0, "budget": 0.0, "variance": 0.0, "variance_pct": None, "direction": "on budget",
        "position": "on budget", "material": False, "unbudgeted": False}


def _line(a, b, cost=False):
    v = a - b
    fav = (v < 0) if cost else (v > 0)
    return {"actual": round(a, 2), "budget": round(b, 2), "variance": round(v, 2),
            "variance_pct": (v / abs(b)) if b else None,
            "direction": "on budget" if abs(v) < 0.5 else ("favourable" if fav else "adverse"),
            "position": "on budget" if abs(v) < 0.5 else (("under budget" if v < 0 else "over budget") if cost else
                                                          ("ahead of budget" if v > 0 else "behind budget")),
            "material": False, "unbudgeted": b == 0 and a != 0}


def load(path: Path | str = HQ_FILE) -> dict | None:
    """Head-office package, or None when the group has no head-office file (subsidiaries only)."""
    path = Path(path)
    if not path.exists():
        return None
    x = pd.read_excel(path, sheet_name=None, dtype={"GL_ACCOUNT": str})
    info = dict(zip(x["REPORT_INFO"].FIELD, x["REPORT_INFO"].VALUE))
    fy, period_to = int(info["FISCAL_YEAR"]), int(info["PERIOD_TO"])
    ga, pay, bs, cfi = x["GA"], x["PAYROLL"], x["BS_BALANCES"], x["CASH_FLOW_ITEMS"]
    ga_a, ga_b = float(ga.YTD_ACTUAL_AED.sum()), float(ga.YTD_BUDGET_AED.sum())
    pay_a, pay_b = float(pay.YTD_ACTUAL_AED.sum()), float(pay.YTD_BUDGET_AED.sum())
    items = dict(zip(cfi.ITEM, cfi.AMOUNT_AED))
    dividends = {int(k.rsplit("_", 1)[1]): float(v) for k, v in items.items() if k.startswith("DIVIDEND_RECEIVED_")}
    div_in = sum(dividends.values())

    pnl = {"revenue": dict(ZERO), "cogs": dict(ZERO), "gross_profit": dict(ZERO),
           "ga_expenses": _line(ga_a, ga_b, cost=True), "payroll": _line(pay_a, pay_b, cost=True),
           "operating_result": _line(-(ga_a + pay_a), -(ga_b + pay_b)),
           "gp_margin_pct": {"actual": None, "budget": None, "variance_pts": None},
           "headcount_closing": {"actual": int(pay.HEADCOUNT_ACTUAL.sum()), "budget": int(pay.HEADCOUNT_BUDGET.sum())}}

    # forecast: Nov-Dec head-office costs at budget
    fy_ga, fy_pay = float(ga.FY_BUDGET_AED.sum()), float(pay.FY_BUDGET_AED.sum())
    fc = {}
    for key, ytd_a, ytd_b, fyb in (("ga_expenses", ga_a, ga_b, fy_ga), ("payroll", pay_a, pay_b, fy_pay)):
        rest = fyb - ytd_b
        fc[key] = {"ytd_actual": ytd_a, "ytd_budget": ytd_b, "forecast": rest, "rest_budget": rest,
                   "fy_budget": fyb, "latest_estimate": ytd_a + rest, "le_vs_budget": ytd_a + rest - fyb}
    for key in ("revenue", "cogs", "gross_profit"):
        fc[key] = {k: 0.0 for k in fc["ga_expenses"]}
    fc["operating_result"] = {k: -(fc["ga_expenses"][k] + fc["payroll"][k]) for k in fc["ga_expenses"]}
    fc["operating_result"]["le_vs_budget"] = (fc["operating_result"]["latest_estimate"]
                                              - fc["operating_result"]["fy_budget"])

    # balance sheet in presentation sign (assets, liabilities and equity positive)
    lines = []
    for r in bs.itertuples():
        sg = 1 if r.BS_SECTION == "Assets" else -1
        o, c = sg * float(bs.loc[r.Index, OPEN]), sg * float(bs.loc[r.Index, CLOSE])
        lines.append({"section": r.BS_SECTION, "line": r.BS_LINE, "open": round(o, 2), "close": round(c, 2),
                      "movement": round(c - o, 2)})
    L = {l["line"]: l for l in lines}
    tot = {s.lower(): {k: round(sum(l[k] for l in lines if l["section"] == s), 2) for k in ("open", "close", "movement")}
           for s in ("Assets", "Liabilities", "Equity")}
    nwc = {k: round(L["Prepayments and other receivables"][k] - L["Accruals and other payables"][k], 2)
           for k in ("open", "close", "movement")}
    eosb_charge = float(pay.EOSB_ACCRUAL_AED.sum())
    op = pnl["operating_result"]["actual"]
    operating = [{"item": "Operating profit", "amount": round(op, 2)},
                 {"item": "Depreciation", "amount": 0.0},
                 {"item": "End-of-service charge less payments", "amount": L["End-of-service benefits"]["movement"]},
                 {"item": "(Increase) in prepayments", "amount": -L["Prepayments and other receivables"]["movement"]},
                 {"item": "Increase in accruals", "amount": L["Accruals and other payables"]["movement"]}]
    cfo = sum(i["amount"] for i in operating)
    paid = float(items.get("DIVIDEND_PAID", 0.0))
    net = cfo + div_in + paid
    cash = L["Cash and bank"]
    cash_flow = {"operating": operating, "cash_from_operations": round(cfo, 2), "cash_conversion_pct": None,
                 "investing": [{"item": "Dividends received from subsidiaries", "amount": round(div_in, 2),
                                "intra_group": True}],
                 "financing": [{"item": "Dividends paid to shareholders", "amount": round(paid, 2)}],
                 "free_cash_flow": round(cfo, 2), "net_movement": round(net, 2), "opening_cash": cash["open"],
                 "closing_cash": cash["close"], "cash_movement": cash["movement"],
                 "difference": round(net - cash["movement"], 2)}
    empty_ledger = {"total": 0.0, "accounts": 0, "ageing_total": {k: 0.0 for k in ("0_30", "31_60", "61_90", "over_90")},
                    "top5_share_pct": 0.0, "top": [], "ledger": []}
    em = int(pay.EMIRATI.sum())
    tot_hc = int(pay.HEADCOUNT_ACTUAL.sum())
    balance_sheet = {
        "statement": {"as_at": {"open": OPEN[-10:], "close": CLOSE[-10:]}, "lines": lines, "totals": tot,
                      "net_working_capital": nwc},
        "cash_flow": cash_flow,
        "working_capital_days": {"open": {"revenue": 0.0, "cogs": 0.0, "days_in_period": 365},
                                 "close": {"revenue": 0.0, "cogs": 0.0, "days_in_period": 304}},
        "receivables": dict(empty_ledger), "payables": dict(empty_ledger),
        "near_expiry": {"window_days": 90, "total": 0.0, "at_risk_total": 0.0, "batches": 0, "top": [],
                        "method": ""},
        "headcount": {"emirati": em, "expatriate": tot_hc - em, "total": tot_hc,
                      "emirati_pct": round(em / tot_hc * 100, 1),
                      "by_department": [{"cost_center": r.COST_CENTER, "department": r.DEPARTMENT,
                                         "emirati": int(r.EMIRATI), "expatriate": int(r.EXPATRIATE),
                                         "total": int(r.HEADCOUNT_ACTUAL)} for r in pay.itertuples()]},
        "dividend_income": round(div_in, 2),
        "dividends_by_subsidiary": dividends,
        "decision_candidates": [],
    }
    checks = [
        {"id": "HQ-1", "check": "Head-office balance sheet balances at both dates",
         "status": "PASS" if all(abs(tot["assets"][k] - tot["liabilities"][k] - tot["equity"][k]) < 1
                                 for k in ("open", "close")) else "FAIL"},
        {"id": "HQ-2", "check": "Profit for the period = dividend income less head-office costs",
         "status": "PASS" if abs(L["Profit for the period"]["close"] - (div_in + op)) < 1 else "FAIL"},
        {"id": "HQ-3", "check": "Head-office cash flow explains the movement in cash",
         "status": "PASS" if abs(cash_flow["difference"]) < 1 else "FAIL"},
    ]
    return {
        "is_head_office": True,
        "header": {"company_code": CODE, "company_name": info["COMPANY_NAME"], "fiscal_year": fy,
                   "period_to": period_to, "budget_version": info["BUDGET_VERSION"], "report_version": 1,
                   "approved_by": "Group Finance", "approved_at": "", "run_id": "head-office"},
        "pnl_summary": pnl,
        "ga_by_account": [{"gl_account": r.GL_ACCOUNT, "description": r.GL_DESCRIPTION,
                           **_line(float(r.YTD_ACTUAL_AED), float(r.YTD_BUDGET_AED), cost=True)}
                          for r in ga.itertuples()],
        "payroll_by_dept": [{"cost_center": r.COST_CENTER, "department": r.DEPARTMENT,
                             **_line(float(r.YTD_ACTUAL_AED), float(r.YTD_BUDGET_AED), cost=True),
                             "headcount_closing": {"actual": int(r.HEADCOUNT_ACTUAL),
                                                   "budget": int(r.HEADCOUNT_BUDGET)},
                             "overtime": {"actual": 0.0, "budget": 0.0},
                             "cost_per_head_month": {
                                 "actual": float(r.YTD_ACTUAL_AED) / max(int(r.HEADCOUNT_ACTUAL), 1) / period_to,
                                 "budget": float(r.YTD_BUDGET_AED) / max(int(r.HEADCOUNT_BUDGET), 1) / period_to}}
                            for r in pay.itertuples()],
        "revenue_by_category": [], "revenue_by_sku": [], "always_explain": [],
        "fm_reasons": {**{r.GL_ACCOUNT: r.REASON for r in ga.itertuples() if isinstance(r.REASON, str) and r.REASON},
                       **{r.COST_CENTER: r.REASON for r in pay.itertuples()
                          if isinstance(r.REASON, str) and r.REASON}},
        "forecast": {"horizon_label": "Nov-Dec", "pnl": fc, "sku": [], "sensitivity": None,
                     "method": info["FORECAST_METHOD"], "assumptions_applied": [],
                     "ga": [{"id": r.GL_ACCOUNT, "item": r.GL_DESCRIPTION, "assumption": "budget",
                             "ytd_actual": float(r.YTD_ACTUAL_AED), "forecast": float(r.FY_BUDGET_AED - r.YTD_BUDGET_AED),
                             "rest_budget": float(r.FY_BUDGET_AED - r.YTD_BUDGET_AED),
                             "fy_budget": float(r.FY_BUDGET_AED)} for r in ga.itertuples()],
                     "payroll": [{"id": r.COST_CENTER, "item": r.DEPARTMENT, "assumption": "budget",
                                  "ytd_actual": float(r.YTD_ACTUAL_AED),
                                  "forecast": float(r.FY_BUDGET_AED - r.YTD_BUDGET_AED),
                                  "rest_budget": float(r.FY_BUDGET_AED - r.YTD_BUDGET_AED),
                                  "fy_budget": float(r.FY_BUDGET_AED)} for r in pay.itertuples()]},
        "balance_sheet": balance_sheet,
        "checks": checks,
    }
