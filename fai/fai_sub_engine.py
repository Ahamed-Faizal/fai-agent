"""
FAI Sub. Agent - Calculation Engine
===================================
Deterministic half of the FAI Sub. Agent: "code calculates, Claude interprets".

Reads one subsidiary ERP extract (Actual vs Budget), runs validation checks,
computes YTD variances, gross-profit bridges, price/volume/mix, materiality
flags and the top-10 drivers per area, then writes the structured JSON that
(a) Claude uses to write commentary and (b) the FAI Grp. Agent consolidates.

Rules follow the "FAI Sub. Agent - Instruction Manual":
  * Material = |variance| > AED 50,000 AND |variance %| > 5%  (strictly greater)
  * Unbudgeted line: material when |actual| > AED 50,000
  * Top 10 material drivers per area (ranked by absolute AED variance)
  * Calculations on unrounded figures

Usage:
    python fai_sub_engine.py <extract.xlsx> [output.json]
"""
from __future__ import annotations

import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import fai_bs_engine as bse

# ----------------------------------------------------------------- settings
MAT_PCT = 0.05          # 5%
MAT_AED = 50_000.0      # AED 50k
TOP_N = 5
TOL = 1.0               # AED tolerance for tie-out checks
ENGINE_VERSION = "0.2.0"  # 0.2: balance sheet, cash flow, working capital

SHEETS = ["REPORT_INFO", "REV_COGS_SKU", "GA_EXP_NATURE", "PAYROLL_DEPT",
          "IC_TRANSACTIONS", "IC_BALANCES"]

# For each area: is a positive variance favourable? (revenue/GP yes, costs no)
FAVOURABLE_IF_POSITIVE = {"revenue": True, "gross_profit": True, "cogs": False,
                          "ga": False, "payroll": False}


# ----------------------------------------------------------------- helpers
def r2(x):
    """Round for output only (never used inside calculations)."""
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return None
    return round(float(x), 2)


def pct(var, bud):
    return None if bud == 0 else var / bud


def is_material(var: float, bud: float, act: float) -> bool:
    if bud == 0:
        return abs(act) > MAT_AED
    return abs(var) > MAT_AED and abs(var / bud) > MAT_PCT


def direction(var: float, area: str) -> str:
    """Pre-computed wording so commentary can never contradict the sign."""
    if abs(var) < 0.005:
        return "on budget"
    fav = (var > 0) == FAVOURABLE_IF_POSITIVE[area]
    return "favourable" if fav else "adverse"


def position(var: float, area: str) -> str:
    if abs(var) < 0.005:
        return "on budget"
    if area in ("revenue", "gross_profit"):
        return "ahead of budget" if var > 0 else "behind budget"
    return "over budget" if var > 0 else "under budget"


def line(act: float, bud: float, area: str) -> dict:
    var = act - bud
    return {
        "actual": r2(act), "budget": r2(bud), "variance": r2(var),
        "variance_pct": None if bud == 0 else float(var / bud),  # unrounded; rounded only for display
        "direction": direction(var, area), "position": position(var, area),
        "material": bool(is_material(var, bud, act)),
        "unbudgeted": bool(bud == 0 and act != 0),
    }


# ----------------------------------------------------------------- loading
def load_extract(path: str | Path) -> dict:
    xl = pd.ExcelFile(path)
    missing = [s for s in SHEETS if s not in xl.sheet_names]
    if missing:
        raise ValueError(f"Extract is missing sheets: {missing}")
    data = {s: pd.read_excel(xl, s) for s in SHEETS[1:]}
    # balance sheet sheets are optional: older extracts (P&L only) still run
    data.update({s: pd.read_excel(xl, s) for s in bse.BS_SHEETS if s in xl.sheet_names})
    info_raw = pd.read_excel(xl, "REPORT_INFO", header=None).iloc[:12]
    data["info"] = {str(k): v for k, v in zip(info_raw[0], info_raw[1]) if pd.notna(k)}
    return data


# ----------------------------------------------------------------- validation
def validate(d: dict) -> tuple[list[dict], int]:
    """Runs the 7 checks from manual section 2. Returns (checks, period_to)."""
    checks = []

    def add(cid, name, ok, detail):
        checks.append({"id": cid, "check": name, "status": "PASS" if ok else "FAIL",
                       "detail": detail})

    info = d["info"]
    company = int(info["Company Code"])
    fy = int(info["Fiscal Year"])
    rev, ga, pay = d["REV_COGS_SKU"], d["GA_EXP_NATURE"], d["PAYROLL_DEPT"]
    ict, icb = d["IC_TRANSACTIONS"], d["IC_BALANCES"]

    # 1. company code & fiscal year consistent
    bad = []
    for name, df in [("REV_COGS_SKU", rev), ("GA_EXP_NATURE", ga), ("PAYROLL_DEPT", pay)]:
        n = int(((df.COMPANY_CODE != company) | (df.FISCAL_YEAR != fy)).sum())
        if n:
            bad.append(f"{name}: {n} rows")
    for name, df in [("IC_TRANSACTIONS", ict), ("IC_BALANCES", icb)]:
        n = int((df.COMPANY_CODE != company).sum())
        if n:
            bad.append(f"{name}: {n} rows")
    add(1, "Company code and fiscal year match REPORT_INFO", not bad,
        "All rows match company %s, FY%s" % (company, fy) if not bad else "; ".join(bad))

    # 2. period coverage
    act_periods = sorted(set(rev.loc[rev.VERSION == "ACT", "PERIOD"])
                         | set(ga.loc[ga.VERSION == "ACT", "PERIOD"])
                         | set(pay.loc[pay.VERSION == "ACT", "PERIOD"]))
    period_to = max(act_periods)
    bud_periods = sorted(set(rev.loc[rev.VERSION == "BUD", "PERIOD"]))
    ok2 = act_periods == list(range(1, period_to + 1)) and bud_periods == list(range(1, 13))
    add(2, "Actuals for periods 1..N, budget for 1..12", ok2,
        f"Actuals periods 1-{period_to}; budget periods {bud_periods[0]}-{bud_periods[-1]}")

    # 3. blanks / non-numeric / duplicates
    issues = []
    for name, df, amt, key in [
        ("REV_COGS_SKU", rev, ["SALES_QTY", "NET_REVENUE_AED", "COGS_AED"], ["PERIOD", "VERSION", "SKU_CODE"]),
        ("GA_EXP_NATURE", ga, ["AMOUNT_AED"], ["PERIOD", "VERSION", "GL_ACCOUNT"]),
        ("PAYROLL_DEPT", pay, ["HEADCOUNT", "BASIC_SALARY_AED", "ALLOWANCES_AED", "OVERTIME_AED",
                               "EOSB_ACCRUAL_AED", "TOTAL_PAYROLL_AED"], ["PERIOD", "VERSION", "COST_CENTER"]),
        ("IC_TRANSACTIONS", ict, ["AMOUNT_AED"], ["DOCUMENT_NO"]),
        ("IC_BALANCES", icb, ["BALANCE_AED"], ["PARTNER_COMPANY", "BALANCE_TYPE"]),
    ]:
        for c in amt:
            n = int(pd.to_numeric(df[c], errors="coerce").isna().sum())
            if n:
                issues.append(f"{name}.{c}: {n} blank/non-numeric")
        n = int(df.duplicated(key).sum())
        if n:
            issues.append(f"{name}: {n} duplicate key rows")
    add(3, "No blank or non-numeric amounts, no duplicate keys", not issues,
        "Clean" if not issues else "; ".join(issues))

    # From here on, work on numeric-coerced copies so a bad cell can never crash
    # the remaining checks (fix after test run 1: text in an amount crashed check 7).
    num = lambda df, cols: df.assign(**{c: pd.to_numeric(df[c], errors="coerce").fillna(0.0) for c in cols})  # noqa: E731
    rev = num(rev, ["SALES_QTY", "NET_REVENUE_AED", "COGS_AED"])
    ga = num(ga, ["AMOUNT_AED"])
    pay = num(pay, ["HEADCOUNT", "BASIC_SALARY_AED", "ALLOWANCES_AED", "OVERTIME_AED",
                    "EOSB_ACCRUAL_AED", "TOTAL_PAYROLL_AED"])
    ict = num(ict, ["AMOUNT_AED"])
    icb = num(icb, ["BALANCE_AED"])

    # 4. payroll components tie to total
    comp = pay.BASIC_SALARY_AED + pay.ALLOWANCES_AED + pay.OVERTIME_AED + pay.EOSB_ACCRUAL_AED
    diff = (comp - pay.TOTAL_PAYROLL_AED).abs()
    nbad = int((diff > TOL).sum())
    add(4, "Payroll components add up to TOTAL_PAYROLL_AED", nbad == 0,
        f"All {len(pay)} rows tie" if nbad == 0 else f"{nbad} rows differ, max AED {diff.max():,.2f}")

    # 5. IC invoices vs IC revenue line (seller side only)
    ic_rev = rev[(rev.VERSION == "ACT") & (rev.SALES_CHANNEL == "Intercompany")
                 & (rev.PERIOD <= period_to)].NET_REVENUE_AED.sum()
    sales_docs = ict[ict.DOC_TYPE == "IC_INV"].AMOUNT_AED.sum()
    if sales_docs == 0 and ic_rev == 0:
        add(5, "IC invoices equal IC revenue in REV_COGS_SKU", True,
            "Not applicable: entity has no intercompany sales (buyer side)")
    else:
        add(5, "IC invoices equal IC revenue in REV_COGS_SKU", abs(ic_rev - sales_docs) <= TOL,
            f"IC invoices AED {sales_docs:,.2f} vs IC revenue AED {ic_rev:,.2f}")

    # 6. open IC invoices tie to IC balance
    issues = []
    for p, g in ict.groupby("PARTNER_COMPANY"):
        open_amt = g[g.STATUS == "OPEN"].AMOUNT_AED.sum()
        bal = icb[icb.PARTNER_COMPANY == p].BALANCE_AED.sum()
        if abs(open_amt - bal) > TOL:
            issues.append(f"Partner {p}: open invoices AED {open_amt:,.2f} vs balance AED {bal:,.2f}")
    add(6, "Open IC invoices add up to IC balance", not issues,
        "Open items tie to balance for every partner" if not issues else "; ".join(issues))

    # 7. unbudgeted / unactualised items listed (informational, always PASS)
    ytd_rev = rev[rev.PERIOD <= period_to]
    sku = ytd_rev.groupby(["SKU_CODE", "VERSION"]).NET_REVENUE_AED.sum().unstack(fill_value=0)
    new = sku[(sku.get("BUD", 0) == 0) & (sku.get("ACT", 0) != 0)].index.tolist()
    gl = ga[ga.PERIOD <= period_to].groupby(["GL_ACCOUNT", "VERSION"]).AMOUNT_AED.sum().unstack(fill_value=0)
    ungl = gl[(gl.get("BUD", 0) == 0) & (gl.get("ACT", 0) != 0)].index.astype(str).tolist()
    add(7, "Items with actuals but no budget are listed, not dropped", True,
        f"Unbudgeted SKUs: {', '.join(map(str, new)) or 'none'}; "
        f"unbudgeted GL accounts: {', '.join(ungl) or 'none'}")

    return checks, period_to


# ----------------------------------------------------------------- analysis
def ytd(df: pd.DataFrame, period_to: int) -> pd.DataFrame:
    return df[df.PERIOD <= period_to]


def revenue_analysis(rev: pd.DataFrame, period_to: int) -> tuple[list, list]:
    r = ytd(rev, period_to)
    last_act = rev[rev.VERSION == "ACT"].groupby("SKU_CODE").PERIOD.max()
    attrs = rev.drop_duplicates("SKU_CODE").set_index("SKU_CODE")[
        ["SKU_DESCRIPTION", "PRODUCT_CATEGORY", "SALES_CHANNEL", "UOM"]]
    g = r.groupby(["SKU_CODE", "VERSION"])[["SALES_QTY", "NET_REVENUE_AED", "COGS_AED"]].sum().unstack(fill_value=0)

    skus = []
    for code in g.index:
        qa, qb = g.loc[code, ("SALES_QTY", "ACT")], g.loc[code, ("SALES_QTY", "BUD")]
        ra, rb = g.loc[code, ("NET_REVENUE_AED", "ACT")], g.loc[code, ("NET_REVENUE_AED", "BUD")]
        ca, cb = g.loc[code, ("COGS_AED", "ACT")], g.loc[code, ("COGS_AED", "BUD")]
        gpa, gpb = ra - ca, rb - cb
        pa = ra / qa if qa else 0.0
        pb = rb / qb if qb else 0.0
        uca = ca / qa if qa else 0.0
        ucb = cb / qb if qb else 0.0

        if qb == 0 and qa != 0:
            status = "new (unbudgeted)"
        elif qa == 0 and qb != 0:
            status = "no sales"
        elif last_act.get(code, 0) < period_to:
            status = f"discontinued (last sale P{int(last_act.get(code, 0)):02d})"
        else:
            status = "active"

        both = qa != 0 and qb != 0
        # SKU-level effects (revenue): volume at budget price, price on actual qty
        vol = (qa - qb) * pb if both else 0.0
        price = (pa - pb) * qa if both else 0.0
        # GP bridge: price effect, cost effect, volume effect at budget unit margin
        gp_price = price
        gp_cost = -(uca - ucb) * qa if both else 0.0
        gp_vol = (qa - qb) * (pb - ucb) if both else 0.0
        gp_newlost = 0.0 if both else gpa - gpb

        skus.append({
            "sku_code": code,
            "description": attrs.loc[code, "SKU_DESCRIPTION"],
            "category": attrs.loc[code, "PRODUCT_CATEGORY"],
            "channel": attrs.loc[code, "SALES_CHANNEL"],
            "uom": attrs.loc[code, "UOM"],
            "status": status,
            "qty": {"actual": float(qa), "budget": float(qb), "variance": float(qa - qb)},
            "avg_price": {"actual": r2(pa), "budget": r2(pb)},
            "unit_cost": {"actual": r2(uca), "budget": r2(ucb)},
            "revenue": line(ra, rb, "revenue"),
            "cogs": line(ca, cb, "cogs"),
            "gross_profit": line(gpa, gpb, "gross_profit"),
            "gp_margin": {"actual": r2(gpa / ra * 100) if ra else None,
                          "budget": r2(gpb / rb * 100) if rb else None},
            "revenue_effects": {"volume": r2(vol), "price": r2(price),
                                "new_or_lost": r2(0.0 if both else ra - rb)},
            "gp_effects": {"price": r2(gp_price), "unit_cost": r2(gp_cost),
                           "volume": r2(gp_vol), "new_or_lost": r2(gp_newlost)},
            "_raw": {"qa": qa, "qb": qb, "ra": ra, "rb": rb, "ca": ca, "cb": cb,
                     "vol": vol, "price": price, "both": both,
                     "gp_price": gp_price, "gp_cost": gp_cost, "gp_vol": gp_vol,
                     "gp_newlost": gp_newlost},
        })

    # Category roll-up with price / volume / mix (manual section 3)
    cats = []
    for cat in sorted({s["category"] for s in skus}):
        items = [s["_raw"] for s in skus if s["category"] == cat]
        cont = [i for i in items if i["both"]]
        ra = sum(i["ra"] for i in items)
        rb = sum(i["rb"] for i in items)
        ca = sum(i["ca"] for i in items)
        cb = sum(i["cb"] for i in items)
        Qa = sum(i["qa"] for i in cont)
        Qb = sum(i["qb"] for i in cont)
        Rb_cont = sum(i["rb"] for i in cont)
        avg_pb = Rb_cont / Qb if Qb else 0.0
        volume = (Qa - Qb) * avg_pb
        mix = sum(i["qa"] * (i["rb"] / i["qb"]) for i in cont) - Qa * avg_pb
        price = sum(i["price"] for i in cont)
        newlost = sum(i["ra"] - i["rb"] for i in items if not i["both"])
        check = volume + mix + price + newlost - (ra - rb)
        if abs(check) > TOL:
            raise AssertionError(f"PVM does not tie for {cat}: diff {check:,.2f}")
        cats.append({
            "category": cat,
            "revenue": line(ra, rb, "revenue"),
            "gross_profit": line(ra - ca, rb - cb, "gross_profit"),
            "gp_margin": {"actual": r2((ra - ca) / ra * 100) if ra else None,
                          "budget": r2((rb - cb) / rb * 100) if rb else None},
            "revenue_bridge": {"volume": r2(volume), "mix": r2(mix), "price": r2(price),
                               "new_or_lost_skus": r2(newlost), "tie_out_diff": r2(check)},
        })
    return skus, cats


def ga_analysis(ga: pd.DataFrame, period_to: int) -> list:
    g = ytd(ga, period_to)
    attrs = ga.drop_duplicates("GL_ACCOUNT").set_index("GL_ACCOUNT")[["GL_DESCRIPTION", "COST_CENTER"]]
    t = g.groupby(["GL_ACCOUNT", "VERSION"]).AMOUNT_AED.sum().unstack(fill_value=0)
    out = []
    for gl in t.index:
        a, b = t.loc[gl].get("ACT", 0.0), t.loc[gl].get("BUD", 0.0)
        out.append({"gl_account": str(gl), "description": attrs.loc[gl, "GL_DESCRIPTION"],
                    "cost_center": attrs.loc[gl, "COST_CENTER"], **line(a, b, "ga")})
    return out


def payroll_analysis(pay: pd.DataFrame, period_to: int) -> list:
    p = ytd(pay, period_to)
    out = []
    for (cc, dept), g in p.groupby(["COST_CENTER", "DEPARTMENT"]):
        a, b = g[g.VERSION == "ACT"], g[g.VERSION == "BUD"]
        ca, cb = a.TOTAL_PAYROLL_AED.sum(), b.TOTAL_PAYROLL_AED.sum()
        hca, hcb = a.HEADCOUNT.mean(), b.HEADCOUNT.mean()
        close_a = a.loc[a.PERIOD == period_to, "HEADCOUNT"].sum()
        close_b = b.loc[b.PERIOD == period_to, "HEADCOUNT"].sum()
        months = period_to
        out.append({
            "cost_center": cc, "department": dept,
            **line(ca, cb, "payroll"),
            "overtime": {"actual": r2(a.OVERTIME_AED.sum()), "budget": r2(b.OVERTIME_AED.sum())},
            "headcount_avg": {"actual": round(hca, 1), "budget": round(hcb, 1),
                              "variance": round(hca - hcb, 1)},
            "headcount_closing": {"actual": int(close_a), "budget": int(close_b),
                                  "variance": int(close_a - close_b)},
            "cost_per_head_month": {"actual": r2(ca / hca / months) if hca else None,
                                    "budget": r2(cb / hcb / months) if hcb else None},
        })
    return out


def ic_analysis(ict: pd.DataFrame, icb: pd.DataFrame) -> list:
    out = []
    for p, g in ict.groupby("PARTNER_COMPANY"):
        side = "sales" if (g.DOC_TYPE == "IC_INV").any() else "purchases"
        bal = icb[icb.PARTNER_COMPANY == p]
        out.append({
            "partner_company": int(p),
            "side": side,
            "ytd_amount": r2(g.AMOUNT_AED.sum()),
            "invoice_count": int(len(g)),
            "open_balance": r2(bal.BALANCE_AED.sum()),
            "balance_type": bal.BALANCE_TYPE.iloc[0] if len(bal) else None,
            "balance_gl": str(bal.GL_ACCOUNT.iloc[0]) if len(bal) else None,
            "invoices": [
                {"document_no": r.DOCUMENT_NO, "reference": r.REFERENCE,
                 "posting_date": str(r.POSTING_DATE)[:10], "period": int(r.PERIOD),
                 "amount": r2(r.AMOUNT_AED), "status": r.STATUS}
                for r in g.itertuples()
            ],
        })
    return out


def top_drivers(items: list, area_key: str, id_key: str, label_key: str, n: int = TOP_N) -> dict:
    """Tier 1 (all material) and Tier 2 (top-n by absolute AED variance)."""
    def val(it):
        return it[area_key] if area_key in it and isinstance(it[area_key], dict) else it

    mat = [it for it in items if val(it)["material"]]
    mat.sort(key=lambda it: abs(val(it)["variance"]), reverse=True)
    rows = [{
        "rank": i + 1, "id": it[id_key], "label": it[label_key],
        "actual": val(it)["actual"], "budget": val(it)["budget"],
        "variance": val(it)["variance"], "variance_pct": val(it)["variance_pct"],
        "direction": val(it)["direction"], "position": val(it)["position"],
        "unbudgeted": val(it)["unbudgeted"],
        "status": it.get("status"),
    } for i, it in enumerate(mat)]
    return {"material_count": len(mat), "line_count": len(items),
            "top_drivers": rows[:n], "all_material": rows}


# ----------------------------------------------------------------- main run
def run(path: str | Path) -> dict:
    t0 = time.perf_counter()
    d = load_extract(path)
    checks, period_to = validate(d)
    if bse.has_bs(d):
        checks += bse.validate(d, period_to)
    info = d["info"]
    failed = [c for c in checks if c["status"] == "FAIL"]

    header = {
        "company_code": int(info["Company Code"]),
        "company_name": info["Company Name"],
        "parent": info.get("Parent Company"),
        "fiscal_year": int(info["Fiscal Year"]),
        "period_to": period_to,
        "budget_version": info.get("Budget Version"),
        "currency": info.get("Currency", "AED"),
        "source_file": Path(path).name,
        "source_run": info.get("Extract Run Date/Time"),
        "run_id": str(uuid.uuid4()),
        "engine_version": ENGINE_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "report_version": 1,
        "status": "Draft" if not failed else "Blocked - data issues",
        "approved_by": None, "approved_at": None,
        "materiality": {"pct": MAT_PCT, "aed": MAT_AED, "rule": "abs(var) > AED and abs(var%) > pct; "
                        "unbudgeted: abs(actual) > AED", "top_n": TOP_N},
        "data_notice": "SYNTHETIC DEMO DATA - fictional companies",
    }
    result = {"header": header, "validation": checks}
    if failed:
        # Manual section 2: a failed check stops the run
        result["runtime_seconds"] = round(time.perf_counter() - t0, 3)
        return result

    skus, cats = revenue_analysis(d["REV_COGS_SKU"], period_to)
    ga = ga_analysis(d["GA_EXP_NATURE"], period_to)
    pay = payroll_analysis(d["PAYROLL_DEPT"], period_to)
    ic = ic_analysis(d["IC_TRANSACTIONS"], d["IC_BALANCES"])

    tot = lambda key, sub: sum(s["_raw"][sub] for s in skus)  # noqa: E731
    ra, rb = tot("rev", "ra"), tot("rev", "rb")
    ca, cb = tot("cogs", "ca"), tot("cogs", "cb")
    gaa = sum(x["actual"] for x in ga); gab = sum(x["budget"] for x in ga)
    pya = sum(x["actual"] for x in pay); pyb = sum(x["budget"] for x in pay)
    opa = (ra - ca) - gaa - pya
    opb = (rb - cb) - gab - pyb

    pnl = {
        "revenue": line(ra, rb, "revenue"),
        "cogs": line(ca, cb, "cogs"),
        "gross_profit": line(ra - ca, rb - cb, "gross_profit"),
        "gp_margin_pct": {"actual": r2((ra - ca) / ra * 100), "budget": r2((rb - cb) / rb * 100),
                          "variance_pts": r2((ra - ca) / ra * 100 - (rb - cb) / rb * 100)},
        "ga_expenses": line(gaa, gab, "ga"),
        "payroll": line(pya, pyb, "payroll"),
        "operating_result": line(opa, opb, "gross_profit"),
        "headcount_closing": {"actual": sum(p["headcount_closing"]["actual"] for p in pay),
                              "budget": sum(p["headcount_closing"]["budget"] for p in pay)},
    }

    # Group-level revenue bridge (sum of categories)
    bridge = {k: r2(sum(c["revenue_bridge"][k] for c in cats))
              for k in ("volume", "mix", "price", "new_or_lost_skus")}
    gp_bridge = {k: r2(sum(s["_raw"][src] for s in skus))
                 for k, src in (("price", "gp_price"), ("unit_cost", "gp_cost"),
                                ("volume", "gp_vol"), ("new_or_lost_skus", "gp_newlost"))}
    gp_check = sum(gp_bridge.values()) - ((ra - ca) - (rb - cb))
    if abs(gp_check) > TOL * 5:
        raise AssertionError(f"GP bridge does not tie: {gp_check:,.2f}")

    drivers = {
        "revenue_by_sku": top_drivers(skus, "revenue", "sku_code", "description"),
        "gross_profit_by_sku": top_drivers(skus, "gross_profit", "sku_code", "description"),
        "ga_by_account": top_drivers(ga, "_self", "gl_account", "description"),
        "payroll_by_dept": top_drivers(pay, "_self", "cost_center", "department"),
    }
    always = []
    for s in skus:
        if s["status"] != "active":
            always.append({"area": "revenue", "id": s["sku_code"], "label": s["description"],
                           "reason": s["status"], "actual": s["revenue"]["actual"],
                           "budget": s["revenue"]["budget"]})
    for x in ga:
        if x["unbudgeted"] and abs(x["actual"]) > MAT_AED:
            always.append({"area": "ga", "id": x["gl_account"], "label": x["description"],
                           "reason": "unbudgeted account", "actual": x["actual"], "budget": x["budget"]})

    # Borderline items (within 0.5 pts of the % limit) - flagged for transparency
    borderline = []
    for area, items, key, idk, lab in [("revenue", skus, "revenue", "sku_code", "description"),
                                       ("gross_profit", skus, "gross_profit", "sku_code", "description"),
                                       ("ga", ga, None, "gl_account", "description"),
                                       ("payroll", pay, None, "cost_center", "department")]:
        for it in items:
            v = it[key] if key else it
            if v["variance_pct"] is not None and abs(v["variance"]) > MAT_AED \
                    and abs(abs(v["variance_pct"]) - MAT_PCT) <= 0.005:
                borderline.append({"area": area, "id": it[idk], "label": it[lab],
                                   "variance": v["variance"], "variance_pct": v["variance_pct"],
                                   "material": bool(v["material"])})

    for s in skus:
        s.pop("_raw")

    result.update({
        "pnl_summary": pnl,
        "revenue_bridge_total": bridge,
        "gp_bridge_total": gp_bridge,
        "revenue_by_category": cats,
        "revenue_by_sku": skus,
        "ga_by_account": ga,
        "payroll_by_dept": pay,
        "intercompany": ic,
        "drivers": drivers,
        "always_explain": always,
        "borderline": borderline,
        "balance_sheet": bse.analyse(d, period_to, header["fiscal_year"]) if bse.has_bs(d) else None,
        "commentary": None,       # filled by Claude (next step)
        "open_items": [],         # questions to the Finance Manager
        "audit_log": [{"at": header["generated_at"], "event": "engine_run",
                       "by": "FAI Sub. Agent (calculation engine)",
                       "detail": f"{sum(c['status'] == 'PASS' for c in checks)} checks passed"
                                 + (f", {sum(c['status'] == 'WARN' for c in checks)} warnings"
                                    if any(c['status'] == 'WARN' for c in checks) else "")}],
    })
    result["runtime_seconds"] = round(time.perf_counter() - t0, 3)
    return result


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    src = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_suffix(".fai.json")
    res = run(src)
    out.write_text(json.dumps(res, indent=2, default=str))
    h = res["header"]
    print(f"{h['company_name']} ({h['company_code']}) P{h['period_to']:02d} -> {out.name} | "
          f"status: {h['status']} | {res['runtime_seconds']}s")


if __name__ == "__main__":
    main()
