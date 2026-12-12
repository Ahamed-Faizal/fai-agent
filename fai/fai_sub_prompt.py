"""
Builds the input Claude receives for FAI Sub. Agent commentary.

Claude never sees raw ERP rows. It gets a compact, pre-calculated package:
P&L summary, bridges, category table, the top-10 drivers per area with their
calculated effects, always-explain items, borderline items and any reasons the
Finance Manager has supplied. Every number Claude may quote is in this package,
already rounded the way the report shows it, so the checker can verify it.
"""
from __future__ import annotations

import json
from pathlib import Path

PROMPT_FILE = Path(__file__).resolve().parent / "prompts" / "fai_sub_commentary_system.md"

# Presentation sign: revenue/GP/operating result positive, costs negative
AREA_SIGN = {"revenue": 1, "gross_profit": 1, "ga": -1, "payroll": -1}
SIGN = {"revenue": 1, "cogs": -1, "gross_profit": 1, "ga_expenses": -1, "payroll": -1, "operating_result": 1}


from fai_format import amt, tidy_keys


def _old_m(x):
    """AED millions, 2 dp (as shown in report)."""
    return None if x is None else round(x / 1e6, 2)


def _old_k(x):
    """AED thousands, 0 dp."""
    return None if x is None else round(x / 1e3)


m = k = amt          # every amount is shown in house style (m >= 1m, else k)


def r1(x):
    """Margins and margin changes to one decimal, as the report shows them (house style)."""
    if isinstance(x, dict):
        return {k_: r1(v) for k_, v in x.items()}
    return None if x is None else round(float(x), 1)


def pctv(x):
    return None if x is None else round(x * 100, 1)


def _sku_index(res):
    return {s["sku_code"]: s for s in res["revenue_by_sku"]}


def build_payload(res: dict, fm_reasons: dict | None = None) -> dict:
    """fm_reasons: {item_id: "reason text"} supplied by the Finance Manager."""
    fm_reasons = fm_reasons or {}
    h, p = res["header"], res["pnl_summary"]
    sku = _sku_index(res)
    ga = {g["gl_account"]: g for g in res["ga_by_account"]}
    pay = {x["cost_center"]: x for x in res["payroll_by_dept"]}

    pnl = {}
    for key in SIGN:
        v = p[key]
        pnl[key] = {"actual_m": m(SIGN[key] * v["actual"]), "budget_m": m(SIGN[key] * v["budget"]),
                    "variance_m": m(SIGN[key] * v["actual"] - SIGN[key] * v["budget"]),
                    "variance_pct": pctv(None if v["variance_pct"] is None else SIGN[key] * v["variance_pct"]),
                    "direction": v["direction"]}
    pnl["gp_margin_pct"] = r1(p["gp_margin_pct"])

    def sku_driver(t, area):
        s = sku[t["id"]]
        d = {"id": t["id"], "item": t["label"], "category": s["category"], "status": s["status"],
             "actual_m": m(t["actual"]), "budget_m": m(t["budget"]), "variance_m": m(t["variance"]),
             "variance_k": k(t["variance"]), "variance_pct": pctv(t["variance_pct"]),
             "direction": t["direction"], "position": t["position"],
             "qty_actual": s["qty"]["actual"], "qty_budget": s["qty"]["budget"],
             "qty_variance_pct": pctv(s["qty"]["variance"] / s["qty"]["budget"]) if s["qty"]["budget"] else None,
             "avg_price_actual": s["avg_price"]["actual"], "avg_price_budget": s["avg_price"]["budget"],
             "unit_cost_actual": s["unit_cost"]["actual"], "unit_cost_budget": s["unit_cost"]["budget"]}
        if area == "revenue":
            d["effects_k"] = {"volume": k(s["revenue_effects"]["volume"]), "price": k(s["revenue_effects"]["price"]),
                              "new_or_lost": k(s["revenue_effects"]["new_or_lost"])}
        else:
            d["gp_margin_actual"] = r1(s["gp_margin"]["actual"])
            d["gp_margin_budget"] = r1(s["gp_margin"]["budget"])
            d["gp_actual_m"], d["gp_budget_m"] = m(t["actual"]), m(t["budget"])
            d["effects_k"] = {"price": k(s["gp_effects"]["price"]), "unit_cost": k(s["gp_effects"]["unit_cost"]),
                              "volume": k(s["gp_effects"]["volume"]), "new_or_lost": k(s["gp_effects"]["new_or_lost"])}
        d["fm_reason"] = fm_reasons.get(t["id"])
        return d

    def ga_driver(t):
        g = ga[t["id"]]
        return {"id": t["id"], "item": t["label"], "cost_center": g["cost_center"],
                "actual_k": k(-g["actual"]), "budget_k": k(-g["budget"]), "variance_k": k(-t["variance"]),
                "variance_pct": pctv(None if t["variance_pct"] is None else -t["variance_pct"]), "direction": t["direction"], "position": t["position"],
                "unbudgeted": t["unbudgeted"], "fm_reason": fm_reasons.get(t["id"])}

    def pay_driver(t):
        x = pay[t["id"]]
        return {"id": t["id"], "item": t["label"], "actual_k": k(-x["actual"]), "budget_k": k(-x["budget"]),
                "variance_k": k(-t["variance"]), "variance_pct": pctv(-t["variance_pct"]),
                "direction": t["direction"], "position": t["position"],
                "avg_headcount_actual": x["headcount_avg"]["actual"], "avg_headcount_budget": x["headcount_avg"]["budget"],
                "closing_headcount_actual": x["headcount_closing"]["actual"],
                "closing_headcount_budget": x["headcount_closing"]["budget"],
                "overtime_cost_k_actual": k(x["overtime"]["actual"]), "overtime_cost_k_budget": k(x["overtime"]["budget"]),
                "cost_per_head_month_actual": x["cost_per_head_month"]["actual"],
                "cost_per_head_month_budget": x["cost_per_head_month"]["budget"],
                "fm_reason": fm_reasons.get(t["id"])}

    dr = res["drivers"]
    payload = {
        "entity": {"company_code": h["company_code"], "company_name": h["company_name"],
                   "period": f"YTD P{h['period_to']:02d} FY{h['fiscal_year']}", "currency": "AED",
                   "budget_version": h["budget_version"]},
        "materiality": "Material = |variance| > AED 50,000 AND |variance %| > 5%; unbudgeted lines: |actual| > AED 50,000",
        "sign_convention": "Revenue, GP and operating profit positive; COGS, G&A and payroll negative. "
                           "Positive variance = favourable.",
        "pnl_summary": pnl,
        "revenue_bridge_k": {kk: k(v) for kk, v in res["revenue_bridge_total"].items()},
        "gp_bridge_k": {kk: k(v) for kk, v in res["gp_bridge_total"].items()},
        "categories": [{"category": c["category"], "revenue_actual_m": m(c["revenue"]["actual"]),
                        "revenue_budget_m": m(c["revenue"]["budget"]), "revenue_variance_k": k(c["revenue"]["variance"]),
                        "revenue_variance_pct": pctv(c["revenue"]["variance_pct"]),
                        "gp_margin_actual": r1(c["gp_margin"]["actual"]), "gp_margin_budget": r1(c["gp_margin"]["budget"]),
                        "bridge_k": {kk: k(v) for kk, v in c["revenue_bridge"].items() if kk != "tie_out_diff"}}
                       for c in res["revenue_by_category"]],
        "drivers": {
            "revenue": {"material_count": dr["revenue_by_sku"]["material_count"],
                        "line_count": dr["revenue_by_sku"]["line_count"],
                        "top": [sku_driver(t, "revenue") for t in dr["revenue_by_sku"]["top_drivers"]]},
            "gross_profit": {"material_count": dr["gross_profit_by_sku"]["material_count"],
                             "line_count": dr["gross_profit_by_sku"]["line_count"],
                             "top": [sku_driver(t, "gp") for t in dr["gross_profit_by_sku"]["top_drivers"]]},
            "ga": {"material_count": dr["ga_by_account"]["material_count"],
                   "line_count": dr["ga_by_account"]["line_count"],
                   "top": [ga_driver(t) for t in dr["ga_by_account"]["top_drivers"]]},
            "payroll": {"material_count": dr["payroll_by_dept"]["material_count"],
                        "line_count": dr["payroll_by_dept"]["line_count"],
                        "top": [pay_driver(t) for t in dr["payroll_by_dept"]["top_drivers"]]},
        },
        "always_explain": [{"area": a["area"], "id": a["id"], "item": a["label"], "reason": a["reason"],
                            "actual_k": k(AREA_SIGN[a["area"]] * a["actual"]),
                            "budget_k": k(AREA_SIGN[a["area"]] * a["budget"]),
                            "fm_reason": fm_reasons.get(a["id"])} for a in res["always_explain"]],
        "borderline": [{"area": b["area"], "id": b["id"], "item": b["label"],
                        "variance_k": k(AREA_SIGN[b["area"]] * b["variance"]),
                        "variance_pct_unrounded": round(AREA_SIGN[b["area"]] * b["variance_pct"] * 100, 3),
                        "material": b["material"]} for b in res["borderline"]],
        "intercompany": [{"partner": i["partner_company"], "side": i["side"], "ytd_aed": amt(i["ytd_amount"]),
                          "open_balance_aed": amt(i["open_balance"])} for i in res["intercompany"]],
    }
    fc = res.get("forecast")
    if fc:
        def ln(key):
            v, s = fc["pnl"][key], SIGN[key]
            le_v = s * v["le_vs_budget"]
            return {"fy_budget_m": m(s * v["fy_budget"]), "ytd_actual_m": m(s * v["ytd_actual"]),
                    "forecast_m": m(s * v["forecast"]), "rest_of_year_budget_m": m(s * v["rest_budget"]),
                    "latest_estimate_m": m(s * v["latest_estimate"]), "le_vs_budget_m": m(le_v),
                    "le_vs_budget_pct": pctv(le_v / abs(v["fy_budget"])) if v["fy_budget"] else None,
                    "direction": "favourable" if le_v > 0 else "adverse"}
        sens = fc.get("sensitivity")
        payload["outlook"] = {
            "forecast_months": fc["horizon_label"],
            "method": fc["method"],
            "pnl": {key: ln(key) for key in SIGN},
            "le_gp_margin_pct": round((fc["pnl"]["gross_profit"]["latest_estimate"] /
                                       fc["pnl"]["revenue"]["latest_estimate"]) * 100, 1),
            "fy_budget_gp_margin_pct": round((fc["pnl"]["gross_profit"]["fy_budget"] /
                                             fc["pnl"]["revenue"]["fy_budget"]) * 100, 1),
            "assumptions": [{"id": a["id"], "item": a["item"], "assumption": a["description"],
                             "params": a["params"], "impact_vs_trend_op_k": k(a["impact_vs_trend_op"])}
                            for a in fc["assumptions_applied"]],
            "auto_rules": fc["auto_rules_applied"],
            "sensitivity": None if not sens else {
                "name": sens["name"], "description": sens["description"],
                "impact_revenue_k": k(sens["impact"]["revenue"]), "impact_gp_k": k(sens["impact"]["gross_profit"]),
                "impact_operating_result_k": k(sens["impact"]["operating_result"]),
                "operating_result_le_with_sensitivity_m": m(sens["operating_result_le"])},
        }
    # Decisions for management: chosen by rules in code (fai_decisions); Claude only words them
    import fai_decisions as dec
    payload["decision_candidates"] = [{k_: c[k_] for k_ in ("id", "source", "item", "impact", "in_forecast")}
                                      for c in dec.sub_candidates(res)]
    # CFO review: a large move that is not material by % (e.g. AED 165k at 3%) must still be mentioned
    # when it is bigger than a driver we comment on.
    lnm = []
    groups = [("revenue", [(s["sku_code"], s["description"], s["revenue"], 1) for s in res["revenue_by_sku"]]),
              ("gross_profit", [(s["sku_code"], s["description"], s["gross_profit"], 1) for s in res["revenue_by_sku"]]),
              ("ga", [(g["gl_account"], g["description"], g, -1) for g in res["ga_by_account"]]),
              ("payroll", [(x["cost_center"], x["department"], x, -1) for x in res["payroll_by_dept"]])]
    dkey = {"revenue": "revenue_by_sku", "gross_profit": "gross_profit_by_sku", "ga": "ga_by_account",
            "payroll": "payroll_by_dept"}
    for area, rows in groups:
        top = res["drivers"][dkey[area]]["top_drivers"]
        floor = min((abs(t["variance"]) for t in top), default=0)
        cand = [(i, lab, v, sg) for i, lab, v, sg in rows if not v["material"] and abs(v["variance"]) > 50_000
                and abs(v["variance"]) > floor]
        if cand:
            # MIS review 9 Dec: the largest move gets full driver commentary in its section (e.g. Sales & Marketing
            # payroll AED 165k favourable at 3.0%), not just a mention. It goes last, flagged below materiality.
            i, lab, v, sg = max(cand, key=lambda r: abs(r[2]["variance"]))
            t = {"id": i, "label": lab, **{f: v[f] for f in ("actual", "budget", "variance", "variance_pct",
                                                             "direction", "position", "unbudgeted")}}
            area_key = {"revenue": "revenue", "gross_profit": "gross_profit", "ga": "ga", "payroll": "payroll"}[area]
            drv = (sku_driver(t, "revenue" if area == "revenue" else "gp") if area in ("revenue", "gross_profit")
                   else ga_driver(t) if area == "ga" else pay_driver(t))
            drv["below_materiality"] = True
            payload["drivers"][area_key]["top"].append(drv)
    payload["largest_moves_not_material"] = lnm      # kept empty for older checkers: such moves are drivers now
    if res.get("balance_sheet"):                     # Claude writes the balance sheet headlines (fai_wc)
        import fai_wc
        payload["working_capital"] = fai_wc.payload(res["balance_sheet"])
    return tidy_keys(payload)


def build_messages(res: dict, fm_reasons: dict | None = None) -> tuple[str, list]:
    """Returns (system_prompt, messages) ready for the Claude Messages API."""
    system = PROMPT_FILE.read_text()
    payload = build_payload(res, fm_reasons)
    user = ("Write the commentary for this subsidiary's YTD MIS/BRM report. Use only the figures in the "
            "data package. Return JSON only, in the schema from your instructions.\n\n<data_package>\n"
            + json.dumps(payload, indent=1) + "\n</data_package>")
    return system, [{"role": "user", "content": user}]


if __name__ == "__main__":
    import sys
    res = json.loads(Path(sys.argv[1]).read_text())
    print(json.dumps(build_payload(res), indent=1))
