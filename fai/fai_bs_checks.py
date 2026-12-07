"""
Reasonableness checks on balance sheet detail against the P&L (code, not Claude).

Each check compares a balance with the activity that could have created it, e.g. receivables invoiced in the last
30 days cannot exceed October sales. Used by the data builder's self-test and, from task 17, by FAI Sub. Agent's
validation step, so a ledger that cannot be true is caught before anyone writes commentary on it.
"""
from __future__ import annotations

import pandas as pd

BUCKETS = ["CURRENT_0_30_AED", "DAYS_31_60_AED", "DAYS_61_90_AED", "OVER_90_AED"]
LABELS = ["0-30 days", "31-60 days", "61-90 days", "over 90 days"]
NOT_SUPPLIER = "depreciation|rent|rental|bank|licen|insurance"
MAX_COVER_MONTHS = 4.0       # stock of any one product above this many months of its sales is implausible
CLOSE_COL, OPEN_COL = "BALANCE_2026-10-31", "BALANCE_2025-12-31"


BS_SHEETS = ["BS_BALANCES", "CASH_FLOW_ITEMS", "PRIOR_YEAR_PL", "AR_AGEING", "AP_AGEING", "INVENTORY_BATCHES",
             "HEADCOUNT_NATIONALITY"]


def load(path) -> dict:
    """P&L sheets via the engine plus the balance sheet sheets."""
    import fai_sub_engine as eng
    raw = eng.load_extract(path)
    xl = pd.ExcelFile(path)
    raw.update({s: pd.read_excel(xl, s) for s in BS_SHEETS if s in xl.sheet_names})
    return raw


def _act(raw, sheet):
    d = raw[sheet]
    return d[d.VERSION == "ACT"]


def monthly_sales(raw) -> pd.Series:
    r = _act(raw, "REV_COGS_SKU")
    return r[r.SALES_CHANNEL != "Intercompany"].groupby("PERIOD").NET_REVENUE_AED.sum()


def monthly_purchases(raw) -> pd.Series:
    """Cost of sales (less depreciation inside it) + average stock build + overheads bought on supplier credit."""
    r = _act(raw, "REV_COGS_SKU")
    cogs = r.groupby("PERIOD").COGS_AED.sum()
    ga = _act(raw, "GA_EXP_NATURE")
    ga = ga[~ga.GL_DESCRIPTION.str.contains(NOT_SUPPLIER, case=False)].groupby("PERIOD").AMOUNT_AED.sum()
    bs = raw["BS_BALANCES"]
    inv = bs[bs.BS_LINE == "Inventory"]
    build = (inv[CLOSE_COL].sum() - inv[OPEN_COL].sum()) / 10
    cf = raw["CASH_FLOW_ITEMS"]
    dep = float(cf.loc[cf.ITEM == "DEPRECIATION_COGS", "AMOUNT_AED"].sum()) / 10
    return cogs - dep + build + ga.reindex(cogs.index, fill_value=0)


def _ageing_checks(ledger, activity, what, activity_name):
    out = []
    months = [10, 9, 8]
    names = ["October", "September", "August"]
    for col, label, m, mname in zip(BUCKETS[:3], LABELS[:3], months, names):
        bal, cap = float(ledger[col].sum()), float(activity[m])
        out.append(dict(check=f"{what} {label} vs {mname} {activity_name}", balance=round(bal), limit=round(cap),
                        ratio=round(bal / cap, 3), ok=bal <= cap))
    older = float(activity[[m for m in activity.index if m <= 7]].sum())
    bal = float(ledger[BUCKETS[3]].sum())
    out.append(dict(check=f"{what} over 90 days vs Jan-Jul {activity_name}", balance=round(bal), limit=round(older),
                    ratio=round(bal / older, 3) if older else 0, ok=bal <= older))
    for _, row in ledger.iterrows():                      # a ledger row must add across its buckets
        if abs(sum(row[b] for b in BUCKETS) - row.BALANCE_AED) > 1:
            out.append(dict(check=f"{what} buckets add up: {row.iloc[3]}", balance=round(row.BALANCE_AED),
                            limit=round(sum(row[b] for b in BUCKETS)), ratio=None, ok=False))
    return out


def run(raw) -> list[dict]:
    """All reasonableness checks for one subsidiary extract. Returns a list of {check, balance, limit, ratio, ok}."""
    checks = []
    checks += _ageing_checks(raw["AR_AGEING"], monthly_sales(raw), "Receivables", "sales")
    checks += _ageing_checks(raw["AP_AGEING"], monthly_purchases(raw), "Payables", "purchases")

    # stock cover per product
    r = _act(raw, "REV_COGS_SKU")
    cogs_sku = r.groupby("SKU_CODE").COGS_AED.sum() / r.PERIOD.max()
    inv = raw["INVENTORY_BATCHES"].groupby("SKU_CODE").VALUE_AED.sum()
    for sku, val in inv.items():
        cover = val / cogs_sku.get(sku, float("nan"))
        if not cover <= MAX_COVER_MONTHS:
            checks.append(dict(check=f"Stock cover {sku}", balance=round(val), limit=round(cogs_sku.get(sku, 0) * MAX_COVER_MONTHS),
                               ratio=round(cover, 1), ok=False))
    checks.append(dict(check=f"Every product holds at most {MAX_COVER_MONTHS:g} months of stock", balance=None,
                       limit=None, ratio=round(float((inv / cogs_sku.reindex(inv.index)).max()), 1),
                       ok=bool((inv / cogs_sku.reindex(inv.index)).max() <= MAX_COVER_MONTHS)))

    # depreciation rate on cost
    bs = raw["BS_BALANCES"]
    ppe = bs[bs.BS_LINE == "Property, plant and equipment"]
    cost = float(ppe[ppe[CLOSE_COL] > 0][CLOSE_COL].sum())
    cf = raw["CASH_FLOW_ITEMS"]
    ga = _act(raw, "GA_EXP_NATURE")
    dep = float(ga[(ga.PERIOD <= 10) & ga.GL_DESCRIPTION.str.contains("depreciation", case=False)].AMOUNT_AED.sum())
    dep += float(cf.loc[cf.ITEM == "DEPRECIATION_COGS", "AMOUNT_AED"].sum())
    rate = dep / 10 * 12 / cost
    checks.append(dict(check="Annual depreciation 5-20% of asset cost", balance=round(dep), limit=round(cost),
                       ratio=round(rate, 3), ok=0.05 <= rate <= 0.20))

    # headcount by nationality ties to payroll, Emirati share
    hc = raw["HEADCOUNT_NATIONALITY"]
    pay = _act(raw, "PAYROLL_DEPT")
    pay_hc = int(pay[pay.PERIOD == pay.PERIOD.max()].HEADCOUNT.sum())
    checks.append(dict(check="Nationality split ties to payroll headcount", balance=int(hc.TOTAL.sum()), limit=pay_hc,
                       ratio=None, ok=int(hc.TOTAL.sum()) == pay_hc and bool((hc.EMIRATI + hc.EXPATRIATE == hc.TOTAL).all())
                       and bool((hc.EMIRATI >= 0).all())))
    share = hc.EMIRATI.sum() / hc.TOTAL.sum()
    checks.append(dict(check="Emirati share of headcount", balance=int(hc.EMIRATI.sum()), limit=int(hc.TOTAL.sum()),
                       ratio=round(float(share), 3), ok=True))

    # the balance sheet balances at both dates
    for col in (OPEN_COL, CLOSE_COL):
        checks.append(dict(check=f"Balance sheet balances at {col[-10:]}", balance=round(float(bs[col].sum()), 2),
                           limit=0, ratio=None, ok=abs(float(bs[col].sum())) < 1))
    return checks
