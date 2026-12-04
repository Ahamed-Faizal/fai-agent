"""
Back-test of the FAI forecast method.

Pretend the books closed at the end of July (P07), forecast Aug-Oct (P08-P10) with
the default method only (no Finance Manager input, which would not have been
known), and compare with the Aug-Oct actuals. A naive "budget as forecast" is the
benchmark. SYNTHETIC data: this demonstrates the method, not real-world accuracy.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import fai_forecast as fc
import fai_sub_engine as eng

AS_OF, TO = 7, 10


def actuals(extract, months):
    d = eng.load_extract(extract)
    r, g, p = d["REV_COGS_SKU"], d["GA_EXP_NATURE"], d["PAYROLL_DEPT"]
    sel = lambda df, v: df[(df.VERSION == v) & df.PERIOD.isin(months)]  # noqa: E731
    out = {}
    for v, key in (("ACT", "actual"), ("BUD", "budget")):
        rev, cogs = sel(r, v).NET_REVENUE_AED.sum(), sel(r, v).COGS_AED.sum()
        ga, pay = sel(g, v).AMOUNT_AED.sum(), sel(p, v).TOTAL_PAYROLL_AED.sum()
        out[key] = {"revenue": rev, "cogs": cogs, "gross_profit": rev - cogs, "ga_expenses": ga,
                    "payroll": pay, "operating_result": rev - cogs - ga - pay}
    sku_act = sel(r, "ACT").groupby("SKU_CODE").NET_REVENUE_AED.sum().to_dict()
    sku_bud = sel(r, "BUD").groupby("SKU_CODE").NET_REVENUE_AED.sum().to_dict()
    return out, sku_act, sku_bud


def run(extract) -> dict:
    f = fc.forecast(extract, as_of=AS_OF, horizon_to=TO)
    months = list(range(AS_OF + 1, TO + 1))
    act, sku_act, sku_bud = actuals(extract, months)
    lines = {}
    for k in ("revenue", "gross_profit", "ga_expenses", "payroll", "operating_result"):
        a, fcv, b = act["actual"][k], f["pnl"][k]["forecast"], act["budget"][k]
        lines[k] = {"actual": a, "fai_forecast": fcv, "budget": b,
                    "fai_error_pct": (fcv - a) / abs(a), "budget_error_pct": (b - a) / abs(a)}
    # SKU-level weighted absolute percentage error (WAPE) on revenue
    skus = set(sku_act) | {s["id"] for s in f["sku"]}
    fsku = {s["id"]: s["forecast"]["revenue"] for s in f["sku"]}
    tot = sum(abs(sku_act.get(s, 0.0)) for s in skus)
    wape_fai = sum(abs(fsku.get(s, 0.0) - sku_act.get(s, 0.0)) for s in skus) / tot
    wape_bud = sum(abs(sku_bud.get(s, 0.0) - sku_act.get(s, 0.0)) for s in skus) / tot
    return {"company_code": f["company_code"], "company_name": f["company_name"],
            "as_of": "P07 (Jul)", "forecast_window": "P08-P10 (Aug-Oct)", "lines": lines,
            "sku_revenue_wape": {"fai": wape_fai, "budget": wape_bud},
            "note": "Synthetic data. Default method only; no Finance Manager adjustments."}


if __name__ == "__main__":
    out = [run(p) for p in sys.argv[1:]]
    for r in out:
        print(f"== {r['company_name']}  as of {r['as_of']}, forecasting {r['forecast_window']}")
        for k, v in r["lines"].items():
            print(f"  {k:17} actual {v['actual']:>13,.0f}  FAI {v['fai_forecast']:>13,.0f} ({v['fai_error_pct']:+.1%})"
                  f"  budget {v['budget']:>13,.0f} ({v['budget_error_pct']:+.1%})")
        print(f"  SKU revenue WAPE: FAI {r['sku_revenue_wape']['fai']:.1%} vs budget {r['sku_revenue_wape']['budget']:.1%}")
    Path(Path(__file__).parent / "out" / "backtest.json").write_text(json.dumps(out, indent=2, default=float))
