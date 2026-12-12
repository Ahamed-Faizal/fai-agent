"""Data package and prompt for FAI Grp. Agent commentary (consolidated HQ report).

Same conventions as the Sub. Agent so the same checker verifies the text:
*_m = AED millions (2 dp), *_k = AED thousands, *_pct = percent (1 dp), presentation
sign (revenue/GP/operating result positive, costs negative, positive variance favourable).
"""
from __future__ import annotations

import json
from pathlib import Path

PROMPT_FILE = Path(__file__).resolve().parent / "prompts" / "fai_grp_commentary_system.md"
LINES = ["revenue", "cogs", "gross_profit", "ga_expenses", "payroll", "operating_result"]


from fai_format import amt, tidy_keys


def _old_m(x):
    return None if x is None else round(x / 1e6, 2)


def _old_k(x):
    return None if x is None else round(x / 1e3)


m = k = amt


def pct(x):
    return None if x is None else round(x * 100, 1)


def build_payload(cons: dict) -> dict:
    p = cons["pnl"]
    g = p["group"]
    ents = {}
    for code, lines in p["entities"].items():
        ents[code] = {ln: {"actual_m": m(v["actual"]), "budget_m": m(v["budget"]),
                           "variance_m": m(v["actual"] - v["budget"]),
                           "variance_pct": pct((v["actual"] - v["budget"]) / abs(v["budget"])) if v["budget"] else None}
                      for ln, v in lines.items()}
    import fai_decisions as dec
    cands = [{k_: c[k_] for k_ in ("id", "source", "item", "impact", "in_forecast")} for c in dec.group_candidates(cons)]
    wc = None
    if cons.get("balance_sheet"):                    # Claude writes the group balance sheet headlines (fai_wc)
        import fai_wc
        wc = fai_wc.payload(cons["balance_sheet"])
    return tidy_keys({
        "working_capital": wc,
        "decision_candidates": cands,
        "group": {"name": cons["header"]["group_name"], "period": f"YTD P{cons['header']['period_to']:02d} "
                  f"FY{cons['header']['fiscal_year']}", "currency": "AED"},
        "sign_convention": "Revenue, GP and operating profit positive; costs negative. Positive variance = favourable.",
        "group_pnl": {ln: {"actual_m": m(g[ln]["actual"]), "budget_m": m(g[ln]["budget"]),
                           "variance_m": m(g[ln]["variance"]), "variance_pct": pct(g[ln]["variance_pct"]),
                           "direction": g[ln]["direction"]} for ln in LINES},
        "gp_margin_pct": {k_: (None if v is None else round(float(v), 1)) for k_, v in p["gp_margin_pct"].items()},
        "entities": {code: {"name": c["entity_name"], "pnl": ents[code],
                            "share_of_group_operating_variance_pct": pct(c["share_of_group_variance"])}
                     for code, c in zip(p["entities"], cons["contribution"])},
        "eliminations": [{"description": e["description"], "actual_k": k(e["actual"]), "budget_k": k(e["budget"]),
                          "balance_sheet": e["balance_sheet"]} for e in cons["elimination_entries"]],
        "categories": [{"entity": x["entity_name"], "category": x["category"],
                        "revenue_actual_m": m(x["revenue"]["actual"]), "revenue_variance_k": k(x["revenue"]["variance"]),
                        "revenue_variance_pct": pct(x["revenue"]["variance_pct"]),
                        "gp_variance_k": k(x["gross_profit"]["variance"]), "eliminated": x["eliminated"]}
                       for x in cons["revenue_by_entity_category"]],
        "drivers": {area: [{"entity": d["entity_name"], "id": d["id"], "item": d["item"],
                            "variance_m": m(d["variance"]), "variance_k": k(d["variance"]),
                            "variance_pct": pct(d["variance_pct"]), "direction": d["direction"],
                            "status": d["status"], "fm_reason": d.get("fm_reason"),
                            "subsidiary_commentary": d.get("subsidiary_commentary")} for d in cons["drivers"][area]]
                    for area in ("revenue", "gross_profit")},
        "ga_by_group_account": [{"group_account": x["group_account"], "name": x["name"],
                                 "actual_k": k(x["actual"]), "budget_k": k(x["budget"]),
                                 "variance_k": k(x["variance"]), "variance_pct": pct(x["variance_pct"]),
                                 "material": x["material"]} for x in cons["ga_by_group_account"]],
        "payroll_by_entity": [{"entity": x["entity_name"], "actual_m": m(x["actual"]), "budget_m": m(x["budget"]),
                               "variance_k": k(x["variance"]), "variance_pct": pct(x["variance_pct"]),
                               "closing_headcount_actual": x["closing_headcount"]["actual"],
                               "closing_headcount_budget": x["closing_headcount"]["budget"]}
                              for x in cons["payroll_by_entity"]],
        "outlook": None if not cons.get("outlook") else {
            "forecast_months": cons["outlook"]["horizon_label"],
            "group": {ln: {"fy_budget_m": m(v["fy_budget"]), "latest_estimate_m": m(v["latest_estimate"]),
                           "forecast_m": m(v["forecast"]), "rest_of_year_budget_m": m(v["rest_budget"]),
                           "le_vs_budget_m": m(v["le_vs_budget"]), "le_vs_budget_pct": pct(v["le_vs_budget_pct"]),
                           "direction": "favourable" if v["le_vs_budget"] > 0 else "adverse"}
                      for ln, v in cons["outlook"]["group"].items()},
            "entities": [{"entity": e["entity_name"],
                          "operating_result_le_m": m(e["operating_result"]["latest_estimate"]),
                          "operating_result_fy_budget_m": m(e["operating_result"]["fy_budget"]),
                          "operating_result_le_vs_budget_m": m(e["operating_result"]["le_vs_budget"]),
                          "sensitivity": None if not e["sensitivity"] else {
                              "name": e["sensitivity"]["name"],
                              "impact_operating_result_k": k(e["sensitivity"]["impact"]["operating_result"])}}
                         for e in cons["outlook"]["entities"]],
            "ic_elimination_le_k": k(cons["outlook"]["ic_elimination"]["latest_estimate"]),
            "sensitivities_total_op_k": k(cons["outlook"]["sensitivities_total_op"]),
            "operating_result_le_with_both_sensitivities_m": m(cons["outlook"]["group"]["operating_result"]["latest_estimate"]
                                                                + cons["outlook"]["sensitivities_total_op"]),
        },
        "head_office": None if not (cons["header"].get("head_office")) else {
            "name": cons["header"]["head_office"]["name"],
            "role": "Owns the subsidiaries, receives their dividends and runs group functions. Its costs are part "
                    "of group operating profit; its dividend income is eliminated.",
            "dividend_income_m": m(cons["balance_sheet"]["head_office_eliminations"]["dividends"])
            if cons.get("balance_sheet") else None,
            "investment_in_subsidiaries_m": m(cons["balance_sheet"]["head_office_eliminations"]["investment"]["close"])
            if cons.get("balance_sheet") else None,
            "reasons": cons["header"]["head_office"]["reasons"],
            "forecast_method": cons["header"]["head_office"]["forecast_method"]},
        "review": {"status": cons["review"]["status"],
                   "resolved": [{"id": r["id"], "entity": r["entity_name"], "title": r["title"]}
                                for r in cons["review"]["resolution_log"] if r["status"] == "Resolved"]},
    })


if __name__ == "__main__":
    import sys
    print(json.dumps(build_payload(json.loads(Path(sys.argv[1]).read_text())), indent=1))
