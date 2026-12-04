"""Test log for the FAI forecast layer (latest estimate, assumptions, sensitivity, back-test).

Run:  python test_fai_forecast.py
"""
import json
from pathlib import Path

import fai_backtest as bt
import fai_forecast as fc
import fai_sub_engine as eng
import scenario_month_end as sc

ROOT = Path(__file__).resolve().parent
DATA = ROOT.parent / "data"
DDF = DATA / "DDF_1100_ERP_Extract_FY2026_P10.xlsx"
MSF = DATA / "MSF_1200_ERP_Extract_FY2026_P10_v2.xlsx"
results = []


def case(name, kind):
    def deco(fn):
        try:
            fn()
            results.append((kind, name, "PASS", ""))
        except AssertionError as e:
            results.append((kind, name, "FAIL", str(e)))
        except Exception as e:
            results.append((kind, name, "FAIL", f"{type(e).__name__}: {e}"))
        return fn
    return deco


A_D, S_D, _ = fc.load_assumptions(ROOT / "assumptions" / "DDF_1100_FY2026_P10.assumptions.json")
A_M, S_M, _ = fc.load_assumptions(ROOT / "assumptions" / "MSF_1200_FY2026_P10_v2.assumptions.json")
F_D = fc.forecast(DDF, assumptions=A_D, sensitivity=S_D)
F_M = fc.forecast(MSF, assumptions=A_M, sensitivity=S_M)
E_D = eng.run(DDF)


def sku(f, code):
    return next(s for s in f["sku"] if s["id"] == code)


# ------------------------------------------------------------- standard cases
@case("Latest estimate = YTD actual + forecast on every line (both entities)", "Standard")
def _():
    for f in (F_D, F_M):
        for k, v in f["pnl"].items():
            assert abs(v["latest_estimate"] - v["ytd_actual"] - v["forecast"]) < 1, k


@case("Forecast YTD actuals agree with the calculation engine", "Standard")
def _():
    for k in ("revenue", "cogs", "ga_expenses", "payroll"):
        assert abs(F_D["pnl"][k]["ytd_actual"] - E_D["pnl_summary"][k]["actual"]) < 1, k


@case("Forecast covers Nov-Dec only after a P10 close", "Standard")
def _():
    assert F_D["forecast_months"] == ["Nov", "Dec"] and F_D["as_of_period"] == 10


@case("Discontinued pasta SKU forecast at zero", "Standard")
def _():
    assert sku(F_D, "DDF-5001")["forecast"]["revenue"] == 0


@case("Without FM input the pasta SKU is auto-detected as discontinued", "Standard")
def _():
    f = fc.forecast(DDF)
    assert sku(f, "DDF-5001")["forecast"]["revenue"] == 0
    assert any(a["id"] == "DDF-5001" for a in f["auto_rules_applied"])


@case("Quinoa run-rate = October quantity for each forecast month", "Standard")
def _():
    s = sku(F_D, "DDF-5002")
    d = eng.load_extract(DDF)["REV_COGS_SKU"]
    oct_q = d[(d.SKU_CODE == "DDF-5002") & (d.VERSION == "ACT") & (d.PERIOD == 10)].SALES_QTY.sum()
    assert abs(s["forecast"]["qty"] - 2 * oct_q) < 1e-6


@case("Gift tray forecast = budget volume +5%", "Standard")
def _():
    s = sku(F_D, "DDF-1003")
    assert abs(s["forecast"]["qty"] - 1.05 * s["rest_budget"]["qty"]) < 1e-6


@case("Finance headcount back to budget in December only", "Standard")
def _():
    p = next(x for x in F_D["payroll"] if x["id"] == "CC-FIN")
    assert p["by_month"][11]["headcount"] == 11 and p["by_month"][12]["headcount"] == 12


@case("Marketing catch-up = Nov-Dec budget + YTD underspend", "Standard")
def _():
    g = next(x for x in F_D["ga"] if x["id"] == "611300")
    ytd_bud = g["fy_budget"] - g["rest_budget"]
    assert abs(g["forecast"] - (g["rest_budget"] + (ytd_bud - g["ytd_actual"]))) < 1


@case("Rice sensitivity = 5% of December rice revenue", "Standard")
def _():
    dec = sum(sku(F_D, c)["by_month"][12]["revenue"] for c in ("DDF-2001", "DDF-2002"))
    assert abs(F_D["sensitivity"]["impact"]["operating_result"] - 0.05 * dec) < 1


@case("Carbonates sensitivity moves volume to budget, at YTD margin", "Standard")
def _():
    imp = F_M["sensitivity"]["impact"]
    assert imp["revenue"] > imp["gross_profit"] > 0
    assert abs(imp["gross_profit"] - imp["operating_result"]) < 1


@case("Group latest estimate = sum of entity LEs; IC elimination AED 540k", "Standard")
def _():
    ddf, msf, rev1, emails, _ = sc.round1()
    _, _, cons = sc.round2(ddf, rev1)
    o = cons["outlook"]
    assert abs(o["group"]["operating_result"]["latest_estimate"]
               - sum(e["operating_result"]["latest_estimate"] for e in o["entities"])) < 1
    assert abs(o["ic_elimination"]["latest_estimate"] - 540000) < 1
    assert abs(o["group"]["revenue"]["latest_estimate"] -
               (F_D["pnl"]["revenue"]["latest_estimate"] + F_M["pnl"]["revenue"]["latest_estimate"] - 540000)) < 1


@case("Back-test: FAI beats budget-as-forecast on operating result and SKU revenue", "Standard")
def _():
    for p in (DDF, MSF):
        r = bt.run(p)
        ln = r["lines"]["operating_result"]
        assert abs(ln["fai_error_pct"]) < abs(ln["budget_error_pct"]), r["company_name"]
        assert r["sku_revenue_wape"]["fai"] < r["sku_revenue_wape"]["budget"]


# ---------------------------------------------------------- challenging cases
@case("Assumption on an unknown item is refused", "Challenging")
def _():
    try:
        fc.forecast(DDF, assumptions={"DDF-9999": {"type": "trend"}})
    except ValueError as e:
        assert "DDF-9999" in str(e)
        return
    raise AssertionError("unknown item accepted")


@case("Unknown assumption type is refused", "Challenging")
def _():
    try:
        fc.forecast(DDF, assumptions={"DDF-1001": {"type": "guess"}})
    except ValueError:
        return
    raise AssertionError("unknown type accepted")


@case("Forecast from an earlier close (P07) covers Aug-Dec and still ties", "Challenging")
def _():
    f = fc.forecast(DDF, as_of=7)
    assert f["forecast_months"] == ["Aug", "Sep", "Oct", "Nov", "Dec"]
    for v in f["pnl"].values():
        assert abs(v["latest_estimate"] - v["ytd_actual"] - v["forecast"]) < 1


if __name__ == "__main__":
    w = max(len(r[1]) for r in results)
    for kind, name, status, detail in results:
        print(f"[{status}] {kind:<11} {name:<{w}} {detail}")
    n_pass = sum(r[2] == "PASS" for r in results)
    print(f"\n{n_pass}/{len(results)} passed")
    (ROOT / "out" / "test_log_forecast.json").write_text(json.dumps(
        [dict(zip(["type", "case", "result", "detail"], r)) for r in results], indent=2))
