"""
Balance sheet engine tests: checks, statement, cash flow, working-capital days, top 5 lists,
near-expiry value at risk, headcount and rule-based decisions. Figures recomputed by hand where it matters.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

import openpyxl

sys.argv = sys.argv[:1]
import fai_bs_engine as bse  # noqa: E402
import fai_sub_engine as eng  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
DDF = DATA / "DDF_1100_ERP_Extract_FY2026_P10.xlsx"
MSF1 = DATA / "MSF_1200_ERP_Extract_FY2026_P10.xlsx"
MSF2 = DATA / "MSF_1200_ERP_Extract_FY2026_P10_v2.xlsx"
RUN = {p.name: eng.run(p) for p in (DDF, MSF1, MSF2)}
results = []


def case(name, kind="Standard"):
    def deco(fn):
        try:
            fn()
            results.append((kind, name, "PASS", ""))
        except Exception as e:  # noqa: BLE001
            results.append((kind, name, "FAIL", f"{type(e).__name__}: {e}"))
        return fn
    return deco


def raw(p=DDF):
    return eng.load_extract(p)


def bs_checks(d):
    return {c["id"]: c["status"] for c in bse.validate(d, 10)}


def edited_copy(src, edit):
    tmp = Path(tempfile.mkdtemp()) / src.name
    shutil.copy(src, tmp)
    wb = openpyxl.load_workbook(tmp)
    edit(wb)
    wb.save(tmp)
    return tmp


for p in (DDF, MSF1, MSF2):
    @case(f"All 15 balance sheet checks pass and the run is not blocked: {p.name}")
    def _(p=p):
        r = RUN[p.name]
        bs = [c for c in r["validation"] if str(c["id"]).startswith("BS-")]
        assert len(bs) == 15 and all(c["status"] == "PASS" for c in bs), [c for c in bs if c["status"] != "PASS"]
        assert r["header"]["status"] == "Draft"


@case("A P&L-only extract still runs (balance sheet sheets are optional)", "Standard")
def _():
    def drop(wb):
        for s in bse.BS_SHEETS:
            del wb[s]
    r = eng.run(edited_copy(DDF, drop))
    assert r["header"]["status"] == "Draft" and r["balance_sheet"] is None
    assert not any(str(c["id"]).startswith("BS-") for c in r["validation"])


@case("An out-of-balance closing balance sheet blocks the run", "Challenging")
def _():
    def edit(wb):
        ws = wb["BS_BALANCES"]
        ws.cell(2, 7).value = ws.cell(2, 7).value + 10_000
    r = eng.run(edited_copy(DDF, edit))
    st = {c["id"]: c["status"] for c in r["validation"]}
    assert st["BS-2"] == "FAIL" and st["BS-12"] == "FAIL" and r["header"]["status"] == "Blocked - data issues"
    assert "balance_sheet" not in r


@case("Review 7 Dec: a ledger that ties but ages 0-30 days above October sales is blocked", "Challenging")
def _():
    d = raw()
    ar = d["AR_AGEING"].copy()
    ar.loc[0, ["CURRENT_0_30_AED", "BALANCE_AED"]] += 1_000_000
    d["AR_AGEING"] = ar
    bs = d["BS_BALANCES"].copy()        # book it on the balance sheet too, against cash, so every tie-out passes
    c = [x for x in bs.columns if x.startswith("BALANCE_")][-1]
    bs.loc[bs.BS_LINE == "Trade receivables", c] += 1_000_000
    i = bs.index[bs.BS_LINE == "Cash and bank"][0]
    bs.loc[i, c] -= 1_000_000
    d["BS_BALANCES"] = bs
    st = bs_checks(d)
    assert st["BS-4"] == "PASS" and st["BS-2"] == "PASS" and st["BS-13"] == "FAIL", st


@case("Profit for the period that differs from the P&L fails BS-3", "Challenging")
def _():
    d = raw()
    bs = d["BS_BALANCES"].copy()
    c = [x for x in bs.columns if x.startswith("BALANCE_")][-1]
    bs.loc[bs.BS_LINE == "Profit for the period", c] -= 5_000
    bs.loc[bs.BS_LINE == "Retained earnings", c] += 5_000
    d["BS_BALANCES"] = bs
    st = bs_checks(d)
    assert st["BS-3"] == "FAIL" and st["BS-2"] == "PASS"


@case("Too much stock of one product is a warning, not a block", "Challenging")
def _():
    d = raw()
    b = d["INVENTORY_BATCHES"].copy()
    i = b.index[b.SKU_CODE == "DDF-4003"][0]
    b.loc[i, "VALUE_AED"] += 900_000
    d["INVENTORY_BATCHES"] = b
    bs = d["BS_BALANCES"].copy()
    c = [x for x in bs.columns if x.startswith("BALANCE_")][-1]
    bs.loc[bs.BS_LINE == "Inventory", c] += 900_000
    bs.loc[bs.index[bs.BS_LINE == "Cash and bank"][0], c] -= 900_000
    d["BS_BALANCES"] = bs
    st = bs_checks(d)
    assert st["BS-15"] == "WARN" and st["BS-6"] == "PASS"


@case("Cash flow: operating profit + depreciation + EOSB - working capital = cash from operations", "Standard")
def _():
    cf = RUN[DDF.name]["balance_sheet"]["cash_flow"]
    assert abs(sum(x["amount"] for x in cf["operating"]) - cf["cash_from_operations"]) < 0.02
    assert abs(cf["cash_from_operations"] - 648_000 - 3_000_000 - cf["cash_movement"]) < 0.02
    assert abs(cf["difference"]) < 0.01


@case("Working-capital days recomputed by hand (YTD x 304, opening FY2025 x 365)", "Standard")
def _():
    r = RUN[DDF.name]
    b, p = r["balance_sheet"], r["pnl_summary"]
    lines = {x["line"]: x for x in b["statement"]["lines"]}
    rec = lines["Trade receivables"]["close"] + lines["Intercompany receivables"]["close"]
    assert b["days_in_period"] == 304
    w = b["working_capital_days"]
    assert w["close"]["dso"] == round(rec / p["revenue"]["actual"] * 304)
    assert w["close"]["dio"] == round(lines["Inventory"]["close"] / p["cogs"]["actual"] * 304)
    assert w["open"]["dso"] == round(lines["Trade receivables"]["open"] / 105_900_000 * 365 +
                                     lines["Intercompany receivables"]["open"] / 105_900_000 * 365)
    assert w["close"]["ccc"] == w["close"]["dso"] + w["close"]["dio"] - w["close"]["dpo"] or \
        abs(w["close"]["ccc"] - (w["close"]["dso"] + w["close"]["dio"] - w["close"]["dpo"])) <= 1


@case("Top 5 receivables and payables exclude the 'Other ...' bucket and add up their ageing", "Standard")
def _():
    b = RUN[DDF.name]["balance_sheet"]
    for side in ("receivables", "payables"):
        top = b[side]["top"]
        assert len(top) == 5 and not any(x["name"].startswith("Other ") for x in top)
        assert all(abs(sum(x["ageing"].values()) - x["balance"]) < 0.02 for x in top)
        assert top == sorted(top, key=lambda x: -x["balance"])
    assert b["receivables"]["top"][0]["name"] == "Saffron Bay Hypermarkets"


@case("Near expiry: value at risk = stock not sold before expiry at the YTD daily rate (pasta by hand)", "Standard")
def _():
    r = RUN[DDF.name]
    exp = r["balance_sheet"]["near_expiry"]
    pasta = next(x for x in exp["top"] if x["sku"] == "DDF-5001")
    sku = next(s for s in r["revenue_by_sku"] if s["sku_code"] == "DDF-5001")
    daily = sku["cogs"]["actual"] / 304
    assert abs(pasta["at_risk"] - (pasta["value"] - daily * pasta["days_left"])) < 0.05
    assert all(x["days_left"] <= 90 for x in exp["top"]) and len(exp["top"]) <= 5


@case("Headcount: Emirati share 21.8% (Dune & Date) and 22.9% (Mirage Sips)", "Standard")
def _():
    assert RUN[DDF.name]["balance_sheet"]["headcount"]["emirati_pct"] == 21.8
    assert RUN[MSF2.name]["balance_sheet"]["headcount"]["emirati_pct"] == 22.9


@case("Decisions come from rules: over-90 receivables and stock at risk", "Standard")
def _():
    ddf = {c["id"]: c for c in RUN[DDF.name]["balance_sheet"]["decision_candidates"]}
    msf = {c["id"]: c for c in RUN[MSF2.name]["balance_sheet"]["decision_candidates"]}
    assert "Saffron Bay" in ddf["AR90"]["item"] and "Swift Stop" in msf["AR90"]["item"]
    assert "Pomegranate" in msf["EXP"]["item"] and "Durum Pasta" in ddf["EXP"]["item"]
    assert "Gift Tray" not in ddf["EXP"]["item"]      # sells through before expiry: listed, not a decision


@case("Mirage Sips v1 and v2 give the same balance sheet dashboard", "Standard")
def _():
    a, b = (RUN[p.name]["balance_sheet"]["dashboard"] for p in (MSF1, MSF2))
    assert a["cash"] == b["cash"] and a["trade_receivables"] == b["trade_receivables"]


if __name__ == "__main__":
    w = max(len(r[1]) for r in results)
    for kind, name, status, detail in results:
        print(f"[{status}] {kind:<11} {name:<{w}} {detail}")
    n_pass = sum(r[2] == "PASS" for r in results)
    print(f"\n{n_pass}/{len(results)} passed")
    Path("out").mkdir(exist_ok=True)
    Path("out/test_log_bs_engine.json").write_text(json.dumps(
        [dict(zip(["type", "case", "result", "detail"], r)) for r in results], indent=2))
