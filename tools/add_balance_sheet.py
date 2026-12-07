"""
Adds balance sheet data to the synthetic ERP extracts (all companies fictional, all figures synthetic).

New sheets, consistent with each extract's own P&L:
  BS_BALANCES          trial-balance style balances at 31-Dec-2025 and 31-Oct-2026 (debit +, credit -)
  CASH_FLOW_ITEMS      YTD cash items the balance sheet cannot show: capex paid, dividends paid, EOSB paid
  PRIOR_YEAR_PL        FY2025 revenue and COGS (working-capital days at 31-Dec-2025)
  AR_AGEING            customer ledger at 31-Oct-2026 with ageing buckets (ties to trade receivables)
  AP_AGEING            supplier ledger at 31-Oct-2026 with ageing buckets (ties to trade payables)
  INVENTORY_BATCHES    stock by batch with expiry date (ties to inventory)
  HEADCOUNT_NATIONALITY  Emirati / expatriate split of closing headcount by department

Design: closing cash is the balancing figure of the closing balance sheet, retained earnings of the opening one.
Opening working capital is set from target days on FY2025 (365 days). Closing receivables and payables are BUILT
from the monthly P&L (review 7 Dec): each customer's unpaid share of its Oct, Sep and Aug invoices by credit terms,
so the 0-30 bucket can never exceed October sales (likewise 31-60 vs September, 61-90 vs August). Payables use
monthly purchases = cost of sales + stock build + supplier-paid overheads. No VAT is modelled (all figures net).
"""
from __future__ import annotations

import random
import sys
from datetime import date, timedelta
from pathlib import Path

import openpyxl
import pandas as pd
from openpyxl.styles import Font, PatternFill

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fai"))
import fai_sub_engine as eng  # noqa: E402

DATA = ROOT / "data"
OPEN, CLOSE = "2025-12-31", "2026-10-31"
CLOSE_D = date(2026, 10, 31)
DAYS_YTD, DAYS_FY = 304, 365
HEAD_FILL = PatternFill("solid", fgColor="DDEBF7")
# unpaid share of the invoices raised 0-30 / 31-60 / 61-90 days ago, by credit terms
PAID_PATTERN = {30: (.90, .12, .02), 45: (.94, .50, .04), 60: (.95, .70, .08)}
NOT_SUPPLIER = "depreciation|rent|rental|bank|licen|insurance"   # overheads not bought on supplier credit

CFG = {
    1100: dict(
        fy25_revenue=105_900_000, fy25_cogs=71_480_000,
        dso=45, dio=(58, 68), dpo=45,          # opening days at 31-Dec-2025; closing DIO target
        ic_rec_open=121_500.00,
        prepay=(905_000, 1_118_400), ppe=(6_800_000, None), capex=648_000, dividends=3_000_000,
        accruals=(2_104_000, 2_587_600), eosb_open=2_412_000, eosb_paid=346_800,
        share_capital=5_000_000, cash_open=5_215_000,
        accounts=dict(cash=[("100100", "Cash at bank - operating account", .78), ("100200", "Cash at bank - collections account", .215), ("100900", "Petty cash", .005)],
                      trade_rec=("120100", "Trade receivables"), ic_rec=("130500", "Intercompany receivable - MSB"),
                      inv=("140100", "Inventory - finished goods"), prepay=("150100", "Prepayments and other receivables"),
                      ppe_cost=("160100", "Property, plant & equipment - cost"), ppe_dep=("160900", "Accumulated depreciation"),
                      trade_pay=("200100", "Trade payables"), accruals=("210100", "Accrued expenses and other payables"),
                      eosb=("220100", "Provision for end-of-service benefits"), share=("300100", "Share capital"),
                      re=("310100", "Retained earnings"), cyp=("390000", "Profit for the period")),
        ppe_cost_open=11_950_000,
        # customers: id, name, revenue channel, terms, share of that channel's monthly sales,
        #            unpaid share of Oct / Sep / Aug invoices (None = normal for the terms), over-90 balance
        customers=[
            ("C-1001", "Saffron Bay Hypermarkets", "Retail", 60, .24, (.96, 1.0, .125), 1_150_000),  # disputed promo deductions
            ("C-1002", "Palmgrove Retail LLC", "Retail", 60, .17, None, 0),
            ("C-1003", "Oryx Hospitality Group", "HoReCa", 45, .20, (.94, .85, .45), 0),           # slow since summer
            ("C-1004", "Falaj Fresh Markets", "Retail", 60, .10, None, 0),
            ("C-1005", "Crescent Catering Services", "HoReCa", 45, .15, None, 38_500),
            ("C-1006", "Lantern Lane Grocers", "Retail", 45, .07, None, 0),
            ("C-1007", "Dhow Harbour Hotels", "HoReCa", 45, .12, None, 0),
            ("C-1008", "Sandpiper Convenience Stores", "Retail", 30, .06, None, 0),
            ("C-1009", "Ghaf Tree Supermarkets", "Retail", 60, .05, None, 0),
            ("C-1010", "Al Qudra Event Caterers", "HoReCa", 30, .06, (.90, .35, .15), 0),
            ("C-1011", "Blue Lagoon Resorts", "HoReCa", 45, .05, None, 0),
            ("C-1012", "Corniche Mini Marts", "Retail", 30, .03, None, 0),
            ("C-1013", "Sundial Office Pantries", "HoReCa", 30, .03, None, 0)],
        other_customers=("C-1099", "Other customers (41 accounts)", 30, 24_600),
        # suppliers: id, name, category, share of monthly purchases, terms, unpaid pattern (None = normal)
        suppliers=[
            ("V-2001", "Golden Paddy Exports", "Rice", .26, 60, None),
            ("V-2002", "Riverbend Grains Trading", "Rice & grains", .16, 60, None),
            ("V-2003", "Medina Palm Date Farms", "Dates", .14, 45, None),
            ("V-2004", "Arabian Pack Solutions", "Packaging", .07, 60, None),
            ("V-2005", "Coastline Logistics FZE", "Logistics", .05, 30, None),
            ("V-2006", "Highland Nut Traders", "Nuts", .06, 45, None),
            ("V-2007", "Spice Route Importers", "Spices", .04, 45, (.94, .60, .25)),   # invoices on hold: short weights
            ("V-2008", "Durra Facilities Management", "Services", .02, 30, None)],
        other_suppliers=("V-2099", "Other suppliers (63 accounts)", 30),
        dep_in_cogs=70_000,  # monthly depreciation of warehouse racking, forklifts and delivery vans (inside cost of sales)
        near_expiry={  # sku: (share of inventory, days to expiry) - the stories behind the top 5
            "DDF-1003": (0.035, 58), "DDF-5001": (0.0075, 34), "DDF-5002": (0.014, 71),
            "DDF-1004": (0.012, 83), "DDF-4003": (0.006, 49)},
        long_life={"DDF-2001": 0.24, "DDF-2002": 0.16},  # rice bought ahead of supplier price rises
        emirati={"CC-ADM": 5, "CC-FIN": 6, "CC-HR": 5, "CC-LOG": 5, "CC-SAL": 10, "CC-WHS": 6},
    ),
    1200: dict(
        fy25_revenue=84_100_000, fy25_cogs=48_520_000,
        dso=48, dio=(38, 41), dpo=50,
        ic_rec_open=0.0,
        prepay=(702_000, 846_300), ppe=(4_600_000, None), capex=1_920_000, dividends=2_000_000,
        accruals=(1_812_000, 2_298_500), eosb_open=2_104_000, eosb_paid=298_400,
        share_capital=4_000_000, cash_open=3_812_000,
        accounts=dict(cash=[("10110", "Bank - current account", .83), ("10120", "Bank - payroll account", .165), ("10190", "Cash on hand", .005)],
                      trade_rec=("11200", "Accounts receivable - trade"), ic_pay=("21550", "Due to related party - DDF"),
                      inv=("13100", "Inventory - raw materials and finished goods"), prepay=("14100", "Prepayments and deposits"),
                      ppe_cost=("15100", "Plant, machinery & equipment - cost"), ppe_dep=("15900", "Accumulated depreciation"),
                      trade_pay=("21100", "Accounts payable - trade"), accruals=("22100", "Accruals and other payables"),
                      eosb=("23100", "Employees' end-of-service benefits"), share=("31100", "Share capital"),
                      re=("32100", "Retained earnings"), cyp=("39000", "Profit for the period")),
        ppe_cost_open=9_250_000,
        customers=[
            ("CU-3001", "Swift Stop Convenience", "Retail", 45, .30, (.94, .70, .20), 548_000),   # disputed rebate
            ("CU-3002", "Horizon Petroleum Retail", "Retail", 60, .22, None, 0),
            ("CU-3003", "Bright Minds School Catering", "HoReCa", 60, .25, (.96, .90, .70), 0),  # pays after term fees
            ("CU-3004", "Saffron Bay Hypermarkets", "Retail", 60, .14, (.96, .82, .15), 246_000),
            ("CU-3005", "Marina Lights Hotels", "HoReCa", 45, .22, None, 0),
            ("CU-3006", "Palmgrove Retail LLC", "Retail", 60, .09, None, 0),
            ("CU-3007", "Urban Fit Gyms", "Retail", 30, .04, None, 0),
            ("CU-3008", "Desert Rose Cafes", "HoReCa", 30, .10, None, 0),
            ("CU-3009", "Seaview Cinema Concessions", "Retail", 45, .03, None, 0)],
        other_customers=("CU-3099", "Other customers (58 accounts)", 30, 31_200),
        suppliers=[
            ("SU-4001", "ClearForm PET Packaging", "Packaging", .22, 60, None),
            ("SU-4002", "Sunfield Sugar Refinery", "Sugar", .15, 45, None),
            ("SU-4003", "Citrus Coast Concentrates", "Concentrates", .13, 60, (.95, .75, .30)),  # quality claim open
            ("SU-4004", "Polar Gas & CO2 Supplies", "CO2", .06, 30, None),
            ("SU-4005", "Wadi Cartons Industries", "Packaging", .06, 45, None),
            ("SU-4006", "Tea Leaf Trading House", "Tea & coffee", .05, 45, None),
            ("SU-4007", "Coldline Fleet Services", "Logistics", .05, 30, None),
            ("SU-4008", "Gulf Label Printers", "Packaging", .04, 45, None)],
        other_suppliers=("SU-4099", "Other suppliers (48 accounts)", 30),
        dep_in_cogs=80_000,  # monthly depreciation of bottling lines and chillers (inside cost of sales)
        near_expiry={
            "MSB-4002": (0.055, 39), "MSB-2004": (0.036, 26), "MSB-2001": (0.024, 18),
            "MSB-5002": (0.020, 64), "MSB-5001": (0.013, 77)},
        long_life={"MSB-1001": 0.10, "MSB-3001": 0.09},
        emirati={"BV-FIN": 6, "BV-HR": 6, "BV-LOGS": 6, "BV-PLANT": 8, "BV-QA": 3, "BV-SALES": 11},
    ),
}


def r2(x):
    return round(float(x) + 0.0, 2)


def split(total: float, weights: list[float]) -> list[float]:
    """Split total by weights into 2-dp amounts that add up exactly."""
    w = sum(weights)
    parts = [r2(total * x / w) for x in weights]
    parts[-1] = r2(total - sum(parts[:-1]))
    return parts


def build(path: Path, version_note: str = ""):
    res = eng.run(path)
    raw = eng.load_extract(path)
    code = res["header"]["company_code"]
    c = CFG[code]
    rng = random.Random(code)
    p = res["pnl_summary"]
    rev, cogs, op = p["revenue"]["actual"], p["cogs"]["actual"], p["operating_result"]["actual"]
    dep = sum(g["actual"] for g in res["ga_by_account"] if g["description"].lower().startswith("depreciation"))
    pay = raw["PAYROLL_DEPT"]
    eosb_accrual = float(pay[pay.VERSION == "ACT"].EOSB_ACCRUAL_AED.sum())
    ic = res["intercompany"][0]
    ic_open_close = r2(ic["open_balance"])
    a = c["accounts"]

    # --- monthly actuals that the ledgers are built from
    act = raw["REV_COGS_SKU"][raw["REV_COGS_SKU"].VERSION == "ACT"]
    sales = act[act.SALES_CHANNEL != "Intercompany"].groupby(["SALES_CHANNEL", "PERIOD"]).NET_REVENUE_AED.sum()
    cogs_m = act.groupby("PERIOD").COGS_AED.sum()
    ga = raw["GA_EXP_NATURE"][raw["GA_EXP_NATURE"].VERSION == "ACT"]
    supplier_ga = ga[~ga.GL_DESCRIPTION.str.contains(NOT_SUPPLIER, case=False)].groupby("PERIOD").AMOUNT_AED.sum()
    inv_open = r2(c["fy25_cogs"] / DAYS_FY * c["dio"][0])
    inv_close = r2(cogs / DAYS_YTD * c["dio"][1])
    build_m = (inv_close - inv_open) / 10
    purchases = {m: float(cogs_m[m]) - c["dep_in_cogs"] + build_m + float(supplier_ga.get(m, 0)) for m in (8, 9, 10)}

    ar_open = r2(c["fy25_revenue"] / DAYS_FY * c["dso"])
    ap_open = r2(c["fy25_cogs"] / DAYS_FY * c["dpo"])
    is_seller = ic["side"] == "sales"
    ic_rec_close = ic_open_close if is_seller else 0.0
    ic_pay_close = 0.0 if is_seller else ic_open_close
    misposted = 0.0
    if not is_seller and ic["ytd_amount"] < 450_000:   # v1: IC bill booked to a trade supplier account
        misposted = r2(450_000 - ic["ytd_amount"])

    # --- customer ledger: unpaid share of each month's invoices
    ar_rows, used = [], {}
    for cid, name, ch, terms, share, pattern, over90 in c["customers"]:
        f = pattern or PAID_PATTERN[terms]
        b = [r2(share * sales[(ch, m)] * f[i]) for i, m in enumerate((10, 9, 8))] + [r2(over90)]
        used[ch] = used.get(ch, 0) + share
        ar_rows.append([code, CLOSE, cid, name, ch, terms, r2(sum(b)), *b])
    oid, oname, oterms, o90 = c["other_customers"]
    f = PAID_PATTERN[oterms]
    b = [r2(sum((1 - used.get(ch, 0)) * sales[(ch, m)] for ch in sales.index.levels[0]) * f[i])
         for i, m in enumerate((10, 9, 8))] + [r2(o90)]
    ar_rows.append([code, CLOSE, oid, oname, "Various", oterms, r2(sum(b)), *b])
    ar = pd.DataFrame(ar_rows, columns=["COMPANY_CODE", "AS_AT_DATE", "CUSTOMER_ID", "CUSTOMER_NAME", "CHANNEL",
                                        "CREDIT_TERMS_DAYS", "BALANCE_AED", "CURRENT_0_30_AED", "DAYS_31_60_AED",
                                        "DAYS_61_90_AED", "OVER_90_AED"])
    ar_close = r2(ar.BALANCE_AED.sum())
    # --- supplier ledger (v1 Mirage Sips: the DDF date-syrup bill sits here as a trade supplier)
    ap_rows = []
    rest = 1 - sum(x[3] for x in c["suppliers"])
    oid, oname, oterms = c["other_suppliers"]
    for sid, name, cat, share, terms, pattern in c["suppliers"] + [(oid, oname, "Various", rest, oterms, None)]:
        f = pattern or PAID_PATTERN[terms]
        b = [r2(share * purchases[m] * f[i]) for i, m in enumerate((10, 9, 8))] + [0.0]
        ap_rows.append([code, CLOSE, sid, name, cat, terms, r2(sum(b)), *b])
    if misposted:
        ap_rows.append([code, CLOSE, "SU-4050", "Dune & Date Foods LLC (trade supplier account)", "Date syrup", 30,
                        misposted, misposted, 0.0, 0.0, 0.0])
    ap = pd.DataFrame(ap_rows, columns=["COMPANY_CODE", "AS_AT_DATE", "SUPPLIER_ID", "SUPPLIER_NAME", "CATEGORY",
                                        "CREDIT_TERMS_DAYS", "BALANCE_AED", "CURRENT_0_30_AED", "DAYS_31_60_AED",
                                        "DAYS_61_90_AED", "OVER_90_AED"])
    ap_close = r2(ap.BALANCE_AED.sum() - misposted)
    dep_cogs = c["dep_in_cogs"] * 10
    ppe_dep_open = r2(c["ppe_cost_open"] - c["ppe"][0])
    ppe_cost_close = r2(c["ppe_cost_open"] + c["capex"])
    ppe_dep_close = r2(ppe_dep_open + dep + dep_cogs)
    eosb_close = r2(c["eosb_open"] + eosb_accrual - c["eosb_paid"])
    ic_rec_open = c["ic_rec_open"] if is_seller else 0.0
    ic_pay_open = 0.0 if is_seller else CFG[1100]["ic_rec_open"]   # must equal the seller's opening receivable (group check)

    # --- opening balance sheet: retained earnings balance it
    assets_open = c["cash_open"] + ar_open + ic_rec_open + inv_open + c["prepay"][0] + c["ppe_cost_open"] - ppe_dep_open
    liab_open = ap_open + ic_pay_open + c["accruals"][0] + c["eosb_open"]
    re_open = r2(assets_open - liab_open - c["share_capital"])
    re_close = r2(re_open - c["dividends"])
    # --- closing balance sheet: cash balances it
    liab_close = ap_close + misposted + ic_pay_close + c["accruals"][1] + eosb_close
    equity_close = c["share_capital"] + re_close + op
    noncash = ar_close + ic_rec_close + inv_close + c["prepay"][1] + ppe_cost_close - ppe_dep_close
    cash_close = r2(liab_close + equity_close - noncash)

    rows = []

    def line(acc, section, bs_line, o, cl):
        rows.append([code, acc[0], acc[1], section, bs_line, r2(o), r2(cl)])
    for (acc, desc, share), o, cl in zip(a["cash"], split(c["cash_open"], [x[2] for x in a["cash"]]),
                                         split(cash_close, [x[2] for x in a["cash"]])):
        line((acc, desc), "Assets", "Cash and bank", o, cl)
    line(a["trade_rec"], "Assets", "Trade receivables", ar_open, ar_close)
    if is_seller:
        line(a["ic_rec"], "Assets", "Intercompany receivables", ic_rec_open, ic_rec_close)
    line(a["inv"], "Assets", "Inventory", inv_open, inv_close)
    line(a["prepay"], "Assets", "Prepayments and other receivables", c["prepay"][0], c["prepay"][1])
    line(a["ppe_cost"], "Assets", "Property, plant and equipment", c["ppe_cost_open"], ppe_cost_close)
    line(a["ppe_dep"], "Assets", "Property, plant and equipment", -ppe_dep_open, -ppe_dep_close)
    line(a["trade_pay"], "Liabilities", "Trade payables", -ap_open, -(ap_close + misposted))
    if not is_seller:
        line(a["ic_pay"], "Liabilities", "Intercompany payables", -ic_pay_open, -ic_pay_close)
    line(a["accruals"], "Liabilities", "Accruals and other payables", -c["accruals"][0], -c["accruals"][1])
    line(a["eosb"], "Liabilities", "End-of-service benefits", -c["eosb_open"], -eosb_close)
    line(a["share"], "Equity", "Share capital", -c["share_capital"], -c["share_capital"])
    line(a["re"], "Equity", "Retained earnings", -re_open, -re_close)
    line(a["cyp"], "Equity", "Profit for the period", 0.0, -op)
    bs = pd.DataFrame(rows, columns=["COMPANY_CODE", "GL_ACCOUNT", "GL_DESCRIPTION", "BS_SECTION", "BS_LINE",
                                     f"BALANCE_{OPEN}", f"BALANCE_{CLOSE}"])
    assert abs(bs[f"BALANCE_{OPEN}"].sum()) < 0.02 and abs(bs[f"BALANCE_{CLOSE}"].sum()) < 0.02

    cf = pd.DataFrame([
        [code, 2026, 1, 10, "CAPEX", "Purchase of property, plant and equipment", -c["capex"]],
        [code, 2026, 1, 10, "DIVIDEND", "Dividend paid to Falcon Crest Group", -c["dividends"]],
        [code, 2026, 1, 10, "EOSB_PAID", "End-of-service benefits paid to leavers", -c["eosb_paid"]],
        [code, 2026, 1, 10, "DEPRECIATION_COGS", "Depreciation charged within cost of sales (non-cash)", dep_cogs]],
        columns=["COMPANY_CODE", "FISCAL_YEAR", "PERIOD_FROM", "PERIOD_TO", "ITEM", "DESCRIPTION", "AMOUNT_AED"])
    py = pd.DataFrame([[code, 2025, "REVENUE", c["fy25_revenue"]], [code, 2025, "COGS", c["fy25_cogs"]]],
                      columns=["COMPANY_CODE", "FISCAL_YEAR", "LINE", "AMOUNT_AED"])

    # --- inventory batches with expiry
    skus = {s["sku_code"]: s for s in res["revenue_by_sku"] if s["status"].startswith(("active", "new", "discontinued"))
            and s["category"] != "Intercompany"}
    shares = dict(c["near_expiry"])
    rest = [k for k in skus if k not in shares]
    fixed = sum(v[0] for v in shares.values()) + sum(c["long_life"].values())
    base = {k: skus[k]["cogs"]["actual"] for k in rest}
    for k, v in c["long_life"].items():
        base.pop(k, None)
    free = 1 - fixed
    tot = sum(base.values())
    plan = {k: (v / tot * free, None) for k, v in base.items()}
    plan.update({k: (v, None) for k, v in c["long_life"].items()})
    plan.update(shares)
    values = split(inv_close, [plan[k][0] for k in plan])
    inv_rows = []
    for (sku, (share, near_days)), val in zip(plan.items(), values):
        s = skus[sku]
        unit = s["unit_cost"]["actual"] or 1
        if near_days is not None:
            batches = [(val, near_days)]
        else:
            n = 2 if val > 300_000 else 1
            parts = split(val, [0.6, 0.4][:n] if n == 2 else [1])
            batches = [(pv, rng.randint(150, 520)) for pv in parts]
        for i, (pv, days) in enumerate(batches, 1):
            qty = int(round(pv / unit))
            exp = CLOSE_D + timedelta(days=days)
            inv_rows.append([code, CLOSE, sku, s["description"], f"{sku}-B{exp:%y%m}{i}",
                             "Main warehouse" if i == 1 else "Overflow store", qty, r2(unit), r2(pv), exp.isoformat()])
    inv = pd.DataFrame(inv_rows, columns=["COMPANY_CODE", "AS_AT_DATE", "SKU_CODE", "SKU_DESCRIPTION", "BATCH_NO",
                                          "LOCATION", "QTY", "UNIT_COST_AED", "VALUE_AED", "EXPIRY_DATE"])
    assert abs(inv.VALUE_AED.sum() - inv_close) < 0.02
    # --- headcount by nationality
    hc = pd.DataFrame([[code, CLOSE, x["cost_center"], x["department"], c["emirati"][x["cost_center"]],
                        x["headcount_closing"]["actual"] - c["emirati"][x["cost_center"]],
                        x["headcount_closing"]["actual"]] for x in res["payroll_by_dept"]],
                      columns=["COMPANY_CODE", "AS_AT_DATE", "COST_CENTER", "DEPARTMENT", "EMIRATI", "EXPATRIATE",
                               "TOTAL"])

    sheets = {"BS_BALANCES": bs, "CASH_FLOW_ITEMS": cf, "PRIOR_YEAR_PL": py, "AR_AGEING": ar, "AP_AGEING": ap,
              "INVENTORY_BATCHES": inv, "HEADCOUNT_NATIONALITY": hc}
    wb = openpyxl.load_workbook(path)
    for name, df in sheets.items():
        if name in wb.sheetnames:
            del wb[name]
        ws = wb.create_sheet(name)
        ws.append(list(df.columns))
        for row in df.itertuples(index=False):
            ws.append([None if (isinstance(v, float) and v != v) else (v.item() if hasattr(v, "item") else v)
                       for v in row])
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = HEAD_FILL
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = max(12, min(44, max(len(str(x.value or "")) for x in col) + 2))
        ws.freeze_panes = "A2"
    wb.save(path)
    return dict(code=code, file=path.name, op=op, cash=(c["cash_open"], cash_close), ar=(ar_open, ar_close),
                ic=(ic_rec_open or ic_pay_open, ic_open_close), inv=(inv_open, inv_close), ap=(ap_open, ap_close + misposted),
                ppe=(c["ppe"][0], ppe_cost_close - ppe_dep_close), eosb=(c["eosb_open"], eosb_close),
                re=(re_open, re_close), misposted=misposted, eosb_accrual=eosb_accrual, dep=dep + dep_cogs,
                purchases={m: round(v) for m, v in purchases.items()})


def _split_zero(total, buckets):
    idx = [i for i, b in enumerate(buckets) if b]
    parts = split(total, [buckets[i] for i in idx])
    out = [0.0] * len(buckets)
    for i, v in zip(idx, parts):
        out[i] = v
    return out


if __name__ == "__main__":
    for f in ["DDF_1100_ERP_Extract_FY2026_P10.xlsx", "MSF_1200_ERP_Extract_FY2026_P10.xlsx",
              "MSF_1200_ERP_Extract_FY2026_P10_v2.xlsx"]:
        s = build(DATA / f)
        print(s)
