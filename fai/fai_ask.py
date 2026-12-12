"""
Ask FAI - a CFO can question the approved numbers in plain language.

Claude does not calculate here either. It answers by calling FAI's own tools:
read-only look-ups on the approved packs and consolidation, and a what-if tool
that re-runs the Nov-Dec forecast in code. Every number in the answer is then
traced back to what the tools returned (same checker as the reports). An answer
that fails the check gets one rewrite; if it still fails, it is withheld.
"""
from __future__ import annotations

import json
import re
import time

import fai_arabic
import fai_commentary_check as chk
import fai_llm as llm
from fai_format import aed, amt

MAX_TOOL_ROUNDS = 6
LINES = [("revenue", "Revenue", 1), ("cogs", "Cost of goods sold", -1), ("gross_profit", "Gross profit", 1),
         ("ga_expenses", "G&A", -1), ("payroll", "Payroll", -1), ("operating_result", "Operating profit", 1)]
AREAS = {"revenue": "revenue_by_sku", "gross_profit": "gross_profit_by_sku", "ga": "ga_by_account",
         "payroll": "payroll_by_dept"}

SYSTEM = """You are Ask FAI, the question-and-answer assistant inside FAI (Finance AI), a month-end reporting agent.
A CFO or Finance Manager asks about the year-to-date (YTD) results, the balance sheet, cash flow and working capital
(receivables, payables, stock near expiry) and the full-year outlook of Falcon Crest Group and its subsidiaries
(synthetic demo data, amounts in AED, period YTD Oct-2026, balances at 31 Oct 2026).

How you work:
- Get every figure from the tools. Never calculate, add, subtract, convert or estimate a number yourself; if you
  need a figure the tools do not return, say that FAI does not have it.
- For "what if" questions call what_if; it re-runs the forecast months in code. If the user names a start month
  ("from December"), pass it as start_month; otherwise the change starts on 1 November. For "how do we reach / what
  would it take" questions (a target margin, budget, a profit figure) call goal_seek. Say which months the scenario
  covers (as the tool's "months" field gives them) and that it is not in the approved forecast. Give both options (price and
  cost) when the tool returns both, and say plainly when a change is unrealistic.
- "Margin on a category" (e.g. carbonates): item_detail returns category_total; quote it.
- Reasons ("why") come only from the Finance Manager's reasons in the tool results. If there is none, say the
  reason has not been confirmed by the Finance Manager.
- Copy amounts exactly as the tools give them (AED 1.47m, AED 158k): never change m to k, and drop a minus sign
  when the words carry the direction ("AED 1.56m behind budget"). Percentages with one decimal. Say
  "operating profit", never "operating result".
- Answer like a finance professional briefing a CFO: lead with the answer, then 2-4 short supporting points.
  At most 150 words. Plain text or short bullet points; no tables, no headings.
- Earlier answers in this conversation were built from tool results and passed FAI's number check; trust them.
  Never tell the user an earlier answer was made up. Call a tool again only if you need a figure you do not have.
- If the question is not about these results, say briefly that Ask FAI only answers questions on the reported
  numbers.
""" + fai_arabic.ASK_RULE


def _A(x):
    return None if x is None else "AED 0" if abs(x) < 0.5 else aed(abs(x))


def _V(x):
    return None if x is None else aed(x, signed=True)


def _P(x):
    return None if x is None else f"{x * 100:.1f}%"


class Data:
    """Read-only view of the approved session data handed to the tools."""

    HQ_NAMES = ("head office", "head-office", "headoffice", "hq", "headquarters", "group head office",
                "falcon crest head office", "falcon crest group (head office)", "holding company", "parent")

    def __init__(self, packs: dict, entities: dict, cons: dict | None = None, review: dict | None = None,
                 emails: list | None = None):
        self.packs, self.entities, self.cons, self.review, self.emails = packs, entities, cons, review, emails or []
        self.hq = None
        if cons and (cons.get("header") or {}).get("head_office"):
            import fai_hq
            self.hq = fai_hq.load()

    def entity(self, ref) -> int | str:
        r = str(ref or "").strip().lower()
        if r in self.HQ_NAMES or r.startswith("head office"):
            if not self.hq:
                raise ValueError("The head office is available once the group is consolidated in this session")
            return "hq"
        if r in ("group", "falcon crest", "falcon crest group", "consolidated", "1000"):
            return "group"
        for code, e in self.entities.items():
            if r in (str(code), e["name"].lower(), e["short"].lower()) or (r and r in e["name"].lower()):
                return code
        raise ValueError(f"Unknown entity {ref!r}. Use one of: group, "
                         + ", ".join(f"{e['short']} ({c})" for c, e in self.entities.items())
                         + (", Head office" if self.hq else ""))

    def name(self, code) -> str:
        return "Falcon Crest Group (head office)" if code == "hq" else self.entities[code]["name"]

    def short(self, code) -> str:
        return "Head office" if code == "hq" else self.entities[code]["short"]

    def pack(self, code):
        if code == "hq":
            return self.hq
        if code not in self.packs:
            raise ValueError(f"{self.entities[code]['short']} has no pack yet in this session")
        return self.packs[code]


# ------------------------------------------------------------------ tools
def t_list_entities(d: Data, **_):
    out = []
    for code, e in d.entities.items():
        p = d.packs.get(code)
        out.append({"entity": e["short"], "code": code,
                    "status": p["header"]["status"] if p else "not run",
                    "report_version": p["header"]["report_version"] if p else None})
    ho = (d.cons or {}).get("header", {}).get("head_office")
    return {"subsidiaries": out, "group_consolidated": d.cons is not None,
            "head_office": None if not ho else {
                "name": ho["name"], "note": "Books kept by Group Finance (no Sub. Agent package). Its costs are in "
                                            "group operating profit; its dividend income from the subsidiaries is "
                                            "eliminated."},
            "group_review": d.review["status"] if d.review else "not run",
            "materiality": "Subsidiary: above 5% and above AED 50k. Group: above 5% and above AED 75k."}


def t_pnl(d: Data, entity, **_):
    code = d.entity(entity)
    if code == "group":
        if not d.cons:
            raise ValueError("The group has not been consolidated yet in this session")
        g = d.cons["pnl"]["group"]
        lines = {lab: {"actual": _A(g[k]["actual"]), "budget": _A(g[k]["budget"]),
                       "variance": _V(g[k]["variance"]), "variance_pct": _P(g[k]["variance_pct"]),
                       "direction": g[k]["direction"]} for k, lab, _s in LINES}
        m = d.cons["pnl"]["gp_margin_pct"]
        return {"entity": "Falcon Crest Group (consolidated, after intercompany elimination)", "period": "YTD Oct-2026",
                "lines": lines, "gross_margin": {"actual": f"{m['actual']:.1f}%", "budget": f"{m['budget']:.1f}%"}}
    p = d.pack(code)["pnl_summary"]
    lines = {}
    for k, lab, s in LINES:
        v = p[k]
        if code == "hq" and k in ("revenue", "cogs", "gross_profit"):
            continue
        if code == "hq" and k == "operating_result":
            lab = "Operating loss (= head-office costs)"
        lines[lab] = {"actual": _A(v["actual"]), "budget": _A(v["budget"]),
                      "variance": _V(s * v["variance"]), "variance_pct": _P(None if v["variance_pct"] is None
                                                                            else s * v["variance_pct"]),
                      "direction": v["direction"], "position": v["position"], "material": v["material"]}
    m = p["gp_margin_pct"]
    out = {"entity": d.name(code), "period": "YTD Oct-2026", "lines": lines,
           "gross_margin": None if m["actual"] is None else {
               "actual": f"{m['actual']:.1f}%", "budget": f"{m['budget']:.1f}%", "change": f"{m['variance_pts']:.1f}%"},
           "closing_headcount": p["headcount_closing"]}
    if code == "hq":
        out["note"] = ("The head office has no revenue: G&A and payroll are its costs, so its operating profit is a "
                       "loss equal to those costs. Its dividend income from the subsidiaries is below operating "
                       "profit and eliminated on consolidation.")
        out["head_office_costs"] = {"actual": _A(p["ga_expenses"]["actual"] + p["payroll"]["actual"]),
                                    "budget": _A(p["ga_expenses"]["budget"] + p["payroll"]["budget"])}
    return out


def _sku_detail(s, reason):
    return {"id": s["sku_code"], "item": s["description"], "category": s["category"], "status": s["status"],
            "revenue": {"actual": _A(s["revenue"]["actual"]), "budget": _A(s["revenue"]["budget"]),
                        "variance": _V(s["revenue"]["variance"]), "variance_pct": _P(s["revenue"]["variance_pct"])},
            "gross_profit": {"actual": _A(s["gross_profit"]["actual"]), "budget": _A(s["gross_profit"]["budget"]),
                             "variance": _V(s["gross_profit"]["variance"]),
                             "variance_pct": _P(s["gross_profit"]["variance_pct"])},
            "gross_margin": {"actual": f"{s['gp_margin']['actual']:.1f}%",
                             "budget": None if s["gp_margin"]["budget"] is None else f"{s['gp_margin']['budget']:.1f}%"},
            "quantity": {"actual": round(s["qty"]["actual"]), "budget": round(s["qty"]["budget"])},
            "average_price": {"actual": f"AED {s['avg_price']['actual']:.2f}", "budget": f"AED {s['avg_price']['budget']:.2f}"},
            "unit_cost": {"actual": f"AED {s['unit_cost']['actual']:.2f}", "budget": f"AED {s['unit_cost']['budget']:.2f}"},
            "revenue_effects": {k: _V(v) for k, v in s["revenue_effects"].items()},
            "gross_profit_effects": {("higher_unit_cost" if k == "unit_cost" else k): _V(v)
                                     for k, v in s["gp_effects"].items()},
            "finance_manager_reason": reason or "not supplied"}


def t_drivers(d: Data, entity, area, **_):
    code = d.entity(entity)
    if code == "hq":
        raise ValueError("The head office has no driver analysis: use item_detail for its accounts and departments")
    if area not in AREAS:
        raise ValueError("area must be one of revenue, gross_profit, ga, payroll")
    if code == "group":
        if not d.cons:
            raise ValueError("The group has not been consolidated yet in this session")
        if area in ("revenue", "gross_profit"):
            return {"entity": "Falcon Crest Group", "area": area, "top_drivers": [
                {"entity": x["entity_name"], "item": x["item"], "actual": _A(x["actual"]), "budget": _A(x["budget"]),
                 "variance": _V(x["variance"]), "variance_pct": _P(x["variance_pct"]), "status": x["status"]}
                for x in d.cons["drivers"][area]]}
        if area == "ga":
            return {"entity": "Falcon Crest Group", "area": "ga", "group_accounts": [
                {"account": x["name"], "actual": _A(x["actual"]), "budget": _A(x["budget"]),
                 "variance": _V(x["variance"]), "variance_pct": _P(x["variance_pct"]), "material": x["material"],
                 "actual_by_company": {d.short(_company_ref(c)): _A(v) for c, v in x.get("by_entity", {}).items()}}
                for x in d.cons["ga_by_group_account"][:6]],
                "next_step": "For reasons and budget by company, call item_detail with entity 'group' and the account"}
        return {"entity": "Falcon Crest Group", "area": "payroll", "by_subsidiary": [
            {"entity": x["entity_name"], "actual": _A(x["actual"]), "budget": _A(x["budget"]),
             "variance": _V(x["variance"]), "variance_pct": _P(x["variance_pct"]),
             "closing_headcount": x["closing_headcount"]} for x in d.cons["payroll_by_entity"]]}
    p = d.pack(code)
    reasons = p.get("fm_reasons", {})
    sign = -1 if area in ("ga", "payroll") else 1
    tops = p["drivers"][AREAS[area]]["top_drivers"]
    out = []
    for t in tops:
        row = {"id": t["id"], "item": t["label"], "actual": _A(t["actual"]), "budget": _A(t["budget"]),
               "variance": _V(sign * t["variance"]), "variance_pct": _P(None if t["variance_pct"] is None
                                                                       else sign * t["variance_pct"]),
               "direction": t["direction"], "position": t["position"],
               "finance_manager_reason": reasons.get(t["id"], "not supplied")}
        if area in ("revenue", "gross_profit"):
            s = next(x for x in p["revenue_by_sku"] if x["sku_code"] == t["id"])
            eff = s["revenue_effects"] if area == "revenue" else s["gp_effects"]
            row["effects"] = {("higher_unit_cost" if k == "unit_cost" else k): _V(v) for k, v in eff.items() if v}
        if area == "payroll":
            dpt = next(x for x in p["payroll_by_dept"] if x["cost_center"] == t["id"])
            row["headcount_closing"] = dpt["headcount_closing"]
            row["overtime"] = {"actual": _A(dpt["overtime"]["actual"]), "budget": _A(dpt["overtime"]["budget"])}
        out.append(row)
    return {"entity": d.entities[code]["name"], "area": area,
            "material_lines": f"{p['drivers'][AREAS[area]]['material_count']} of {p['drivers'][AREAS[area]]['line_count']}",
            "top_drivers": out}


def _full_year(p, kind, item_id):
    """Full-year view of one product, account or department: YTD actual + Nov-Dec forecast vs full-year budget."""
    f = p.get("forecast") or {}
    r = next((x for x in f.get(kind, []) if x["id"] == item_id), None)
    if not r:
        return None
    if kind == "sku":
        le, fy = r["ytd_actual"]["revenue"] + r["forecast"]["revenue"], r["fy_budget"]["revenue"]
        return {"measure": "revenue", "nov_dec_forecast": _A(r["forecast"]["revenue"]), "latest_estimate": _A(le),
                "full_year_budget": _A(fy), "vs_budget": _V(le - fy), "forecast_assumption": r["assumption"]}
    le, fy = r["ytd_actual"] + r["forecast"], r["fy_budget"]
    return {"measure": "cost", "nov_dec_forecast": _A(r["forecast"]), "latest_estimate": _A(le),
            "full_year_budget": _A(fy), "vs_budget": _V(fy - le), "forecast_assumption": r["assumption"],
            "note": "vs_budget positive = under budget (favourable)"}


def _company_ref(code: str):
    return "hq" if str(code) == "1000" else int(code)


def _group_item(d: Data, query):
    """Group view of an item: each company's matching lines and, for G&A accounts and payroll departments, a total
    added up here so Claude never adds figures itself (live run 10 Dec, log 6: 'YTD rent expense?').
    G&A follows the group chart of accounts once consolidated, so 'professional fees' finds every local account
    mapped to group Professional Fees, whatever each company calls it (log 8: Mirage 'Audit & Consultancy Fees',
    head office 'Audit & Legal Fees' were missed by a name search)."""
    q = str(query).lower().strip()
    companies = [c for c in d.entities if c in d.packs] + (["hq"] if d.hq else [])
    group_acc = [g for g in ((d.cons or {}).get("ga_by_group_account") or [])
                 if q == g["group_account"].lower() or q in g["name"].lower()]
    picks = []  # (company, kind, item_id)
    if group_acc:
        for g in group_acc:
            for la in g["local_accounts"]:
                code, gl = la.split(" ", 1)[0].split(":")
                picks.append((_company_ref(code), "ga", gl))
    for c in companies:
        p = d.pack(c)
        if not group_acc:
            picks += [(c, "ga", g["gl_account"]) for g in p["ga_by_account"]
                      if q in g["gl_account"] or q in g["description"].lower()]
        picks += [(c, "payroll", x["cost_center"]) for x in p["payroll_by_dept"]
                  if q in x["cost_center"].lower() or q in x["department"].lower()]
    per = []
    tots = {k: {"actual": 0.0, "budget": 0.0, "le": 0.0, "fy": 0.0, "fy_ok": True, "n": 0} for k in ("ga", "payroll")}
    for c in companies:
        mine = [(k, i) for cc, k, i in picks if cc == c]
        if mine:
            res = {"entity": d.name(c), "matches": []}
            for k, i in mine:
                res["matches"] += [m for m in t_item(d, c, i)["matches"] if m.get("id") == i]
            per.append(res)
        else:  # products only (no totals: intercompany sales would double count)
            try:
                r = t_item(d, c, query)
            except ValueError:
                continue
            per.append(r)
        p = d.pack(c)
        for kind, item_id in mine:
            row = next(x for x in (p["ga_by_account"] if kind == "ga" else p["payroll_by_dept"])
                       if (x.get("gl_account") if kind == "ga" else x.get("cost_center")) == item_id)
            tot = tots[kind]
            tot["actual"] += row["actual"]
            tot["budget"] += row["budget"]
            tot["n"] += 1
            f = next((x for x in (p.get("forecast") or {}).get(kind, []) if x["id"] == item_id), None)
            if f:
                tot["le"] += f["ytd_actual"] + f["forecast"]
                tot["fy"] += f["fy_budget"]
            else:
                tot["fy_ok"] = False
    if not per:
        raise ValueError(f"No product, G&A account or department matches {query!r} in any company")
    out = {"entity": "Falcon Crest Group (all companies)", "by_company": per}
    if group_acc:
        out["group_account"] = [{"group_account": g["name"], "local_accounts_mapped": g["local_accounts"]}
                                for g in group_acc]
    for kind, key, what in (("ga", "group_total_costs", "G&A accounts (by the group chart of accounts)"),
                            ("payroll", "group_total_payroll", "payroll departments")):
        tot = tots[kind]
        if not tot["n"]:
            continue
        out["group_total_payroll" if kind == "payroll" and tots["ga"]["n"] else key] = {
            "lines_added": tot["n"], "ytd_actual": _A(tot["actual"]), "ytd_budget": _A(tot["budget"]),
            "ytd_variance": _V(tot["budget"] - tot["actual"]),
            "full_year_latest_estimate": _A(tot["le"]) if tot["fy_ok"] else "not available",
            "full_year_budget": _A(tot["fy"]) if tot["fy_ok"] else "not available",
            "full_year_vs_budget": _V(tot["fy"] - tot["le"]) if tot["fy_ok"] else "not available",
            "note": f"Sum of the matching {what} across companies, before eliminations. Variance positive = "
                    "under budget (favourable)."}
    return out


def t_item(d: Data, entity, query, **_):
    code = d.entity(entity)
    if code == "group":
        return _group_item(d, query)
    p = d.pack(code)
    q = str(query).lower().strip()
    reasons = p.get("fm_reasons", {})
    hits = []
    for s in p["revenue_by_sku"]:
        if q in s["sku_code"].lower() or q in s["description"].lower() or q == s["category"].lower():
            hits.append({"type": "product", **_sku_detail(s, reasons.get(s["sku_code"])),
                         "full_year": _full_year(p, "sku", s["sku_code"])})
    for g in p["ga_by_account"]:
        if q in g["gl_account"] or q in g["description"].lower():
            hits.append({"type": "G&A account", "id": g["gl_account"], "item": g["description"],
                         "actual": _A(g["actual"]), "budget": _A(g["budget"]), "variance": _V(-g["variance"]),
                         "variance_pct": _P(None if g["variance_pct"] is None else -g["variance_pct"]),
                         "position": g["position"], "material": g["material"],
                         "finance_manager_reason": reasons.get(g["gl_account"], "not supplied"),
                         "full_year": _full_year(p, "ga", g["gl_account"])})
    for x in p["payroll_by_dept"]:
        if q in x["cost_center"].lower() or q in x["department"].lower():
            hits.append({"type": "payroll department", "id": x["cost_center"], "item": x["department"],
                         "actual": _A(x["actual"]), "budget": _A(x["budget"]), "variance": _V(-x["variance"]),
                         "variance_pct": _P(None if x["variance_pct"] is None else -x["variance_pct"]),
                         "position": x["position"], "material": x["material"],
                         "headcount_closing": x["headcount_closing"],
                         "overtime": {"actual": _A(x["overtime"]["actual"]), "budget": _A(x["overtime"]["budget"])},
                         "cost_per_head_month": {"actual": f"AED {x['cost_per_head_month']['actual']:,.0f}",
                                                 "budget": f"AED {x['cost_per_head_month']['budget']:,.0f}"},
                         "finance_manager_reason": reasons.get(x["cost_center"], "not supplied"),
                         "full_year": _full_year(p, "payroll", x["cost_center"])})
    if not hits:
        raise ValueError(f"No product, G&A account or department matches {query!r} in {d.short(code)}")
    out = {"entity": d.name(code), "matches": hits[:6]}
    cat = [x for x in p["revenue_by_sku"] if q == x["category"].lower()]
    if cat:  # log 9: "what is the margin on carbonates?" - the category total, added up in code
        ra, rb = sum(x["revenue"]["actual"] for x in cat), sum(x["revenue"]["budget"] for x in cat)
        ga, gb = sum(x["gross_profit"]["actual"] for x in cat), sum(x["gross_profit"]["budget"] for x in cat)
        out["category_total"] = {
            "category": cat[0]["category"], "products": len(cat), "revenue": _A(ra), "revenue_budget": _A(rb),
            "revenue_variance": _V(ra - rb), "gross_profit": _A(ga), "gross_profit_budget": _A(gb),
            "gross_profit_variance": _V(ga - gb),
            "gross_margin": f"{ga / ra * 100:.1f}%" if ra else None,
            "gross_margin_budget": f"{gb / rb * 100:.1f}%" if rb else None,
            "gross_margin_change_pts": f"{(ga / ra - gb / rb) * 100:+.1f}" if ra and rb else None}
    return out


def _entity_outlook(e: dict) -> dict:
    """One company's full-year line in the group outlook. The head office has no sales: its line is a cost, shown
    as such (live run 12 Dec: it was quoted as 'Head office: AED 5.87m' operating profit)."""
    r = e["operating_result"]
    if str(e.get("entity_code")) == "1000" or "head office" in e["entity_name"].lower() or r["latest_estimate"] < 0:
        return {"entity": e["entity_name"], "head_office_costs_latest_estimate": _A(r["latest_estimate"]),
                "head_office_costs_full_year_budget": _A(r["fy_budget"]),
                "costs_vs_budget": (f"{_A(r['le_vs_budget'])} over budget" if r["le_vs_budget"] < 0 else
                                    f"{_A(r['le_vs_budget'])} under budget"),
                "note": "Head-office costs (an operating loss), not a profit; they reduce group operating profit."}
    return {"entity": e["entity_name"], "operating_profit_latest_estimate": _A(r["latest_estimate"]),
            "full_year_budget": _A(r["fy_budget"]), "vs_budget": _V(r["le_vs_budget"]),
            "sensitivity": (e.get("sensitivity") or {}).get("name"),
            "sensitivity_operating_profit": _V((e.get("sensitivity") or {}).get("impact", {}).get("operating_result"))}


def t_outlook(d: Data, entity, **_):
    code = d.entity(entity)
    if code == "group":
        if not d.cons:
            raise ValueError("The group has not been consolidated yet in this session")
        o = d.cons["outlook"]
        g = o["group"]
        return {"entity": "Falcon Crest Group", "horizon": "full year 2026 (YTD Oct actuals + Nov-Dec forecast)",
                "lines": {lab: {"latest_estimate": _A(g[k]["latest_estimate"]), "full_year_budget": _A(g[k]["fy_budget"]),
                                "vs_budget": _V(g[k]["le_vs_budget"]), "vs_budget_pct": _P(g[k]["le_vs_budget_pct"])}
                          for k, lab, _s in LINES},
                "by_subsidiary": [_entity_outlook(e) for e in o["entities"]],
                "sensitivities_total_operating_profit": _V(o.get("sensitivities_total_op"))}
    p = d.pack(code)
    f = p["forecast"]
    lines = {}
    for k, lab, s in LINES:
        v = f["pnl"][k]
        if code == "hq" and k in ("revenue", "cogs", "gross_profit"):
            continue
        if code == "hq" and k == "operating_result":
            lab = "Operating loss (= head-office costs)"
        lines[lab] = {"ytd_actual": _A(v["ytd_actual"]), "nov_dec_forecast": _A(v["forecast"]),
                      "latest_estimate": _A(v["latest_estimate"]), "full_year_budget": _A(v["fy_budget"]),
                      "vs_budget": _V(s * v["le_vs_budget"])}
    sens = f.get("sensitivity") or {}
    return {"entity": d.name(code), "method": f["method"], "lines": lines,
            "finance_manager_assumptions": [{"item": a["item"], "assumption": a["description"], "reason": a["reason"],
                                             "operating_profit_vs_trend": _V(a["impact_vs_trend_op"])}
                                            for a in f.get("assumptions_applied", [])
                                            if abs(a["impact_vs_trend_op"]) >= 500],
            "sensitivity": {"name": sens.get("name"), "description": sens.get("description"),
                            "operating_profit_impact": _V(sens.get("impact", {}).get("operating_result")),
                            "operating_profit_latest_estimate_with_it": _A(sens.get("operating_result_le"))} if sens else None}


def _match_skus(rows, target):
    t = str(target).lower().strip()
    if t in ("all", "everything", "all products"):
        return rows
    hit = [r for r in rows if t == r["id"].lower() or t in r["item"].lower()]
    return hit or [r for r in rows if t in r["category"].lower()]


MONTH_NAMES = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def _start(f: dict, start_month=None) -> tuple[list[int], str]:
    """Forecast months a scenario covers, from start_month to the year end (live run 10 Dec: 'from December').
    Returns ([11, 12], 'November-December') etc."""
    fm = [MONTH_NAMES.index(m.lower()[:3]) + 1 for m in f["forecast_months"]]
    if start_month in (None, "", 0):
        n = fm[0]
    else:
        t = str(start_month).lower().strip()
        if re.search(r"20(2[7-9]|[3-9]\d)", t):
            raise ValueError("The forecast runs to December 2026 only; scenarios can start in "
                             + " or ".join(m for m in f["forecast_months"]) + " 2026")
        hit = [i + 1 for i, m in enumerate(MONTH_NAMES) if m in t]
        num = re.fullmatch(r"(?:20\d\d[-/])?(\d{1,2})", t)
        n = hit[0] if hit else int(num.group(1)) if num else None
        if n not in fm:
            raise ValueError(f"start_month must be one of the forecast months: {', '.join(f['forecast_months'])} "
                             "2026 (YTD actuals cannot change)")
    months = [m for m in fm if m >= n]
    full = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
            "November", "December"]
    label = full[months[0] - 1] + ("" if len(months) == 1 else "-" + full[months[-1] - 1])
    return months, label


def _sum_months(row: dict, months: list[int], key: str) -> float:
    return sum(v[key] for k, v in row["by_month"].items() if int(k) in months)


def t_what_if(d: Data, entity, changes=None, headcount_changes=None, start_month=None, **_):
    """Re-run the forecast months in code from start_month with % changes to price / unit cost / volume,
    and headcount changes."""
    code = d.entity(entity)
    if code == "hq":
        raise ValueError("Scenarios work on the subsidiaries' products and headcount, not the head office")
    codes = list(d.entities) if code == "group" else [code]
    changes, headcount_changes = changes or [], headcount_changes or []
    if not changes and not headcount_changes:
        raise ValueError("Give at least one change")
    total, detail, rev_total = 0.0, [], 0.0
    base_le = 0.0
    months, label = _start(d.pack(codes[0])["forecast"], start_month)
    for c in codes:
        p = d.pack(c)
        f = p["forecast"]
        base_le += f["pnl"]["operating_result"]["latest_estimate"]
        for ch in changes:
            lever, pct = ch.get("lever"), float(ch.get("pct", 0)) / 100
            if lever not in ("price", "unit_cost", "volume"):
                raise ValueError("lever must be price, unit_cost or volume")
            rows = _match_skus(f["sku"], ch.get("target", "all"))
            if not rows:
                if code == "group":
                    continue
                raise ValueError(f"No product or category matches {ch.get('target')!r} in {d.entities[c]['short']}")
            rev = sum(_sum_months(r, months, "revenue") for r in rows)
            cogs = sum(_sum_months(r, months, "cogs") for r in rows)
            d_rev = rev * pct if lever in ("price", "volume") else 0.0
            d_cogs = cogs * pct if lever in ("unit_cost", "volume") else 0.0
            d_op = d_rev - d_cogs
            total += d_op
            rev_total += d_rev
            detail.append({"entity": d.entities[c]["short"], "change": f"{lever.replace('_', ' ')} {ch.get('pct'):+g}%",
                           "items": [r["item"] for r in rows], "months": label,
                           "forecast_revenue_in_those_months_before": _A(rev), "revenue_change": _V(d_rev),
                           "cost_of_goods_change": _V(d_cogs), "operating_profit_change": _V(d_op)})
        for hc in headcount_changes:
            q = str(hc.get("department", "")).lower()
            rows = [r for r in f["payroll"] if q and (q in r["item"].lower() or q == r["id"].lower())]
            if not rows:
                if code == "group":
                    continue
                raise ValueError(f"No department matches {hc.get('department')!r} in {d.entities[c]['short']}")
            r = rows[0]
            staffed = [m for m in r["by_month"].values() if m["headcount"]]
            per_head = sum(m["cost"] / m["headcount"] for m in staffed) / len(staffed)
            n = float(hc.get("change", 0))
            d_op = -per_head * n * len(months)
            total += d_op
            detail.append({"entity": d.entities[c]["short"],
                           "change": f"{r['item']} headcount {n:+g} from {label.split('-')[0]}",
                           "months": label, "months_counted": len(months),
                           "cost_per_head_month": f"AED {per_head:,.0f}", "operating_profit_change": _V(d_op)})
    if not detail:
        raise ValueError("Nothing in the data matches those changes")
    budget = sum(d.pack(c)["forecast"]["pnl"]["operating_result"]["fy_budget"] for c in codes)
    if code == "group" and d.hq:      # group totals include head-office costs
        base_le += d.hq["forecast"]["pnl"]["operating_result"]["latest_estimate"]
        budget += d.hq["forecast"]["pnl"]["operating_result"]["fy_budget"]
    return {"scope": "Falcon Crest Group" if code == "group" else d.entities[code]["name"],
            "applies_to": f"{label} 2026 forecast only (from 1 {label.split('-')[0]}); YTD actuals and earlier "
                          "forecast months unchanged; not part of the approved forecast",
            "changes": detail, "operating_profit_change_total": _V(total),
            "operating_profit_latest_estimate_before": _A(base_le),
            "operating_profit_latest_estimate_after": _A(base_le + total),
            "full_year_budget": _A(budget), "after_vs_budget": _V(base_le + total - budget),
            **_revenue_effect(d, code, codes, rev_total)}


def _revenue_effect(d: Data, code, codes, rev_total) -> dict:
    """Full-year revenue before and after the scenario (log 10: 'forecast revenue if Dune & Date loses Nov-Dec')."""
    if not rev_total:
        return {}
    out = {"revenue_change_total": _V(rev_total)}
    sub_le = sum(d.pack(c)["forecast"]["pnl"]["revenue"]["latest_estimate"] for c in codes)
    if code != "group":
        out.update({"full_year_revenue_latest_estimate_before": _A(sub_le),
                    "full_year_revenue_latest_estimate_after": _A(sub_le + rev_total)})
    if d.cons and d.cons.get("outlook"):
        g = d.cons["outlook"]["group"]["revenue"]["latest_estimate"]
        out.update({"group_full_year_revenue_latest_estimate_before": _A(g),
                    "group_full_year_revenue_latest_estimate_after": _A(g + rev_total),
                    "group_revenue_note": "Group revenue after intercompany elimination; the change assumes the "
                                          "products affected are sold to third parties."})
    return out


def _realism(x: float, lever: str, n_months: int = 2) -> str:
    """Plain label for a % change needed within the scenario months."""
    if lever == "unit_cost" and x <= -1:
        return "impossible (cost would fall below zero)"
    a = abs(x)
    if a <= 0.05:
        return "modest (5% or less)"
    if a <= 0.15:
        return "large (5-15%)"
    return f"unrealistic in {'one month' if n_months == 1 else f'{n_months} months'} (over 15%)"


def t_goal_seek(d: Data, entity, metric, target, items="all", start_month=None, **_):
    """Work back from a target, in code: the price or unit cost change needed on the chosen products."""
    code = d.entity(entity)
    if code == "hq":
        raise ValueError("Goal seek works on the subsidiaries' products, not the head office")
    codes = list(d.entities) if code == "group" else [code]
    months, label = _start(d.pack(codes[0])["forecast"], start_month)
    nm = len(months)
    rev_of = lambda r: _sum_months(r, months, "revenue")  # noqa: E731
    cogs_of = lambda r: _sum_months(r, months, "cogs")  # noqa: E731
    rows, ytd = [], []
    for c in codes:
        rows += _match_skus(d.pack(c)["forecast"]["sku"], items)
        ytd += d.pack(c)["revenue_by_sku"]
    if not rows:
        raise ValueError(f"No product or category matches {items!r}")
    le = sum(d.pack(c)["forecast"]["pnl"]["operating_result"]["latest_estimate"] for c in codes)
    fy = sum(d.pack(c)["forecast"]["pnl"]["operating_result"]["fy_budget"] for c in codes)
    if code == "group" and d.hq:      # group totals include head-office costs
        le += d.hq["forecast"]["pnl"]["operating_result"]["latest_estimate"]
        fy += d.hq["forecast"]["pnl"]["operating_result"]["fy_budget"]
    out = {"entity": "Falcon Crest Group" if code == "group" else d.entities[code]["name"],
           "items": [r["item"] for r in rows],
           "months": label,
           "applies_to": f"{label} 2026 forecast, as a change from 1 {label.split('-')[0]}; not part of the "
                         "approved forecast"}

    def _per_unit(r):
        q = _sum_months(r, months, "qty") or 1
        return rev_of(r) / q, cogs_of(r) / q

    if metric == "gross_margin":
        m = float(target) / 100
        if not 0 < m < 1:
            raise ValueError("target gross margin must be between 0 and 100 (%)")
        per_item = []
        for r in rows:
            R, K = rev_of(r), cogs_of(r)
            if R <= 0:
                continue
            price_x = K / (R * (1 - m)) - 1
            cost_y = R * (1 - m) / K - 1
            p_u, c_u = _per_unit(r)
            s = next((x for x in ytd if x["sku_code"] == r["id"]), None)
            per_item.append({
                "item": r["item"],
                "ytd_gross_margin": f"{s['gp_margin']['actual']:.1f}%" if s else None,
                "forecast_gross_margin_in_those_months": f"{(R - K) / R * 100:.1f}%",
                "option_price": {"price_change_needed": f"{price_x * 100:+.1f}%",
                                 "realism": _realism(price_x, "price", nm),
                                 "price_per_unit": f"AED {p_u:.2f} to AED {p_u * (1 + price_x):.2f}",
                                 "operating_profit_change": _V(R * price_x)},
                "option_cost": {"unit_cost_change_needed": f"{cost_y * 100:+.1f}%",
                                "realism": _realism(cost_y, "unit_cost", nm),
                                "cost_per_unit": f"AED {c_u:.2f} to AED {c_u * (1 + cost_y):.2f}",
                                "operating_profit_change": _V(-K * cost_y)}})
        R = sum(rev_of(r) for r in rows)
        K = sum(cogs_of(r) for r in rows)
        px, cy = K / (R * (1 - m)) - 1, R * (1 - m) / K - 1
        out.update({"target": f"{m * 100:.1f}% gross margin", "per_item": per_item,
                    "all_items_together": {"forecast_gross_margin_in_those_months": f"{(R - K) / R * 100:.1f}%",
                                           "price_change_needed": f"{px * 100:+.1f}%",
                                           "price_option_operating_profit_change": _V(R * px),
                                           "or_unit_cost_change_needed": f"{cy * 100:+.1f}%",
                                           "cost_option_operating_profit_change": _V(-K * cy)},
                    "note": "Already at or above target if the change needed is zero or negative."})
        return out
    if metric == "operating_profit":
        t = str(target).lower().replace(",", "").strip()
        rel = re.fullmatch(r"\+?(-?\d+(?:\.\d+)?)\s*%", t)
        if t in ("budget", "full-year budget"):
            goal = fy
        elif rel:  # "+10%": relative to the latest estimate (log 8: "increase the forecasted profit by 10%")
            goal = le * (1 + float(rel.group(1)) / 100)
            out["target_basis"] = f"latest estimate {_A(le)} {float(rel.group(1)):+g}%"
        else:
            goal = float(t)
        gap = goal - le
        R = sum(rev_of(r) for r in rows)
        K = sum(cogs_of(r) for r in rows)
        GP = R - K
        out.update({"target": f"full-year operating profit {_A(goal)}",
                    "latest_estimate": _A(le), "gap_to_close": _V(gap),
                    "forecast_revenue_of_items_in_those_months": _A(R),
                    "options": {
                        "price": {"change_needed": f"{gap / R * 100:+.1f}%",
                                  "realism": _realism(gap / R, "price", nm)} if R else None,
                        "unit_cost": {"change_needed": f"{-gap / K * 100:+.1f}%",
                                      "realism": _realism(-gap / K, "unit_cost", nm)} if K else None,
                        "volume": {"change_needed": f"{gap / GP * 100:+.1f}%",
                                   "realism": _realism(gap / GP, "volume", nm)} if GP > 0 else None}})
        return out
    raise ValueError("metric must be gross_margin or operating_profit")


def t_review(d: Data, **_):
    if not d.review:
        return {"group_review": "not run yet"}
    r = d.review
    return {"status": r["status"], "checks": [{"id": c["id"], "check": c["check"], "status": c["status"]}
                                              for c in r["checks"]],
            "discrepancies": [{"id": x["id"], "entity": x["entity_name"], "issue": x["title"], "detail": x["detail"]}
                              for x in r["discrepancies"]],
            "resolved_from_previous_review": [{"id": x["id"], "issue": x["title"], "status": x["status"]}
                                              for x in r.get("resolution_log", [])],
            "query_emails": [{"subject": e["subject"], "status": e["status"]} for e in d.emails]}


def t_contribution(d: Data, **_):
    if not d.cons:
        raise ValueError("The group has not been consolidated yet in this session")
    def row(c):
        if not (c["revenue"]["actual"] or c["revenue"]["budget"]):      # head office: a cost centre
            return {"entity": c["entity_name"], "head_office_costs": _A(c["operating_result"]["actual"]),
                    "budget_costs": _A(c["operating_result"]["budget"]),
                    "variance": _V(c["operating_result"]["variance"]),
                    "share_of_group_variance": _P(c["share_of_group_variance"]),
                    "note": "no revenue; its costs reduce group operating profit"}
        return {"entity": c["entity_name"], "operating_profit": _A(c["operating_result"]["actual"]),
                "budget": _A(c["operating_result"]["budget"]), "variance": _V(c["operating_result"]["variance"]),
                "share_of_group_variance": _P(c["share_of_group_variance"])}
    return {"operating_profit_variance_by_company": [row(c) for c in d.cons["contribution"]],
        "intercompany_eliminations": [{"entry": e["description"], "amount": _A(e["actual"]),
                                       "balance_sheet": e["balance_sheet"]} for e in d.cons["elimination_entries"]],
        "new_unbudgeted_products": [{"entity": n["entity_name"], "item": n["item"], "revenue": _A(n["actual"])}
                                    for n in d.cons["new_skus"]]}


# ------------------------------------------------------------------ balance sheet (live run 10 Dec, log 7)
AGE = (("0_30", "0-30 days"), ("31_60", "31-60 days"), ("61_90", "61-90 days"), ("over_90", "over 90 days"))


def _pc(x):
    return None if x is None else f"{x:.1f}%"


def _bs(d: Data, entity):
    code = d.entity(entity)
    if code == "hq":
        raise ValueError("The head office has no trading balances in Ask FAI (no customers, suppliers or stock). "
                         "Ask about the group or a subsidiary.")
    if code == "group":
        if not d.cons or not d.cons.get("balance_sheet"):
            raise ValueError("The group has not been consolidated yet in this session")
        return "Falcon Crest Group (consolidated)", d.cons["balance_sheet"]
    b = d.pack(code).get("balance_sheet")
    if not b:
        raise ValueError(f"{d.short(code)} has no balance sheet in this pack")
    return d.name(code), b


def t_balance_sheet(d: Data, entity, **_):
    name, b = _bs(d, entity)
    code_is_group = d.entity(entity) == "group"
    cf, wc = b["cash_flow"], b["working_capital_days"]
    days = {k: {"opening": f"{wc['open'][k]} days", "closing": f"{wc['close'][k]} days",
                "change": f"{wc['change'][k]:+d} days"} for k in ("dso", "dio", "dpo", "ccc")}
    return {"entity": name, "as_at": b["statement"]["as_at"]["close"], "opening_date": b["statement"]["as_at"]["open"],
            "basis": b["basis"],
            "position": {k: {"opening": _A(v["open"]), "closing": _A(v["close"]), "movement": _V(v["movement"])}
                         for k, v in b["dashboard"].items()},
            "statement_closing": [{"section": x["section"], "line": x["line"], "closing": _A(x["close"]),
                                   "movement": _V(x["movement"])} for x in b["statement"]["lines"]],
            "cash_flow_ytd": {"cash_from_operations": _V(cf["cash_from_operations"]),
                              "cash_conversion_of_operating_profit": _pc(cf["cash_conversion_pct"]),
                              "free_cash_flow": _V(cf.get("free_cash_flow")),
                              "investing": [{"item": x["item"], "amount": _V(x["amount"])} for x in cf["investing"]],
                              "financing": [{"item": x["item"], "amount": _V(x["amount"])} for x in cf["financing"]],
                              "net_cash_movement": _V(cf.get("net_movement"))},
            "working_capital_days": {"basis": wc["basis"], "note": "dso = days sales outstanding, dio = days "
                                     "inventory outstanding, dpo = days payables outstanding, ccc = cash conversion "
                                     "cycle", **days},
            "headcount": {"total": b["headcount"]["total"], "emirati": b["headcount"]["emirati"],
                          "emirati_share": _pc(b["headcount"]["emirati_pct"]),
                          "by_company" if code_is_group else "by_department": [
                              {"name": x["department"], "emirati": x["emirati"], "expatriate": x["expatriate"],
                               "total": x["total"]} for x in b["headcount"].get("by_department", [])]},
            "flags": [{"issue": x["source"], "item": x["item"], "impact": x["impact"]}
                      for x in b.get("decision_candidates", [])],
            "note": "Balance sheet figures are actuals only; there is no balance sheet budget or forecast."}


def _acct(x, kind):
    r = {"name": x["name"], "balance": _A(x["balance"]),
         "credit_terms": f"{x['credit_terms_days']} days" if x.get("credit_terms_days") not in (None, "") else None,
         "ageing": {lab: _A(x["ageing"][k]) for k, lab in AGE}}
    if x.get("share_of_total_pct") is not None:
        r["share_of_total"] = _pc(x["share_of_total_pct"])
    for k in ("channel", "category", "entities"):
        if x.get(k):
            r[k] = x[k]
    return r


BUCKETS = (("0_30", 0, 30), ("31_60", 31, 60), ("61_90", 61, 90), ("over_90", 91, 10 ** 6))


def _past_terms(d: Data, entity, side) -> dict:
    """Balances older than each account's credit terms, from every account in the subsidiaries' ledgers
    (log 10: 'any overdue payments to any supplier?'). Ageing buckets are 30 days wide, so a bucket that straddles
    the terms (e.g. 31-60 days on 45-day terms) is reported as 'possibly' past terms, not added to the total."""
    code = d.entity(entity)
    codes = [c for c in d.entities if c in d.packs] if code == "group" else [code]
    rows, definite, possible = [], 0.0, 0.0
    for c in codes:
        L = ((d.pack(c).get("balance_sheet") or {}).get(side) or {})
        for x in L.get("ledger") or []:
            t = x.get("credit_terms_days")
            if t in (None, ""):
                continue
            t = int(t)
            sure = sum(x["ageing"][k] for k, lo, hi in BUCKETS if lo > t)
            maybe = sum(x["ageing"][k] for k, lo, hi in BUCKETS if lo <= t < hi and t > lo)
            if sure > 0.5 or maybe > 0.5:
                rows.append({"name": x["name"], "company": d.short(c), "credit_terms": f"{t} days",
                             "past_terms": _A(sure), "possibly_past_terms": _A(maybe) if maybe > 0.5 else None,
                             "_s": sure})
                definite += sure
                possible += maybe
    rows.sort(key=lambda r: -r["_s"])
    for r in rows:
        r.pop("_s")
    return {"total_past_terms": _A(definite), "possibly_past_terms_total": _A(possible),
            "accounts": len(rows), "largest": rows[:8],
            "method": "From each account's ageing and credit terms in the subsidiaries' ledgers. 'Possibly' = the "
                      "part of a 30-day ageing bucket that straddles the terms (exact due dates not held)."}


def t_ledger(d: Data, entity, side="receivables", name=None, **_):
    if side not in ("receivables", "payables"):
        raise ValueError("side must be 'receivables' (customers) or 'payables' (suppliers)")
    ent, b = _bs(d, entity)
    L = b[side]
    rows = L.get("ledger") or L["top"]
    kind = "customer" if side == "receivables" else "supplier"
    out = {"entity": ent, "side": f"trade {side}", "total": _A(L["total"]), "accounts": L["accounts"],
           "ageing_total": {lab: _A(L["ageing_total"][k]) for k, lab in AGE},
           "top5_share_of_total": _pc(L["top5_share_pct"]),
           "largest_first": [_acct(x, kind) for x in L["top"]]}
    out["past_credit_terms"] = _past_terms(d, entity, side)
    over = [x for x in rows if x["ageing"]["over_90"] > 0.5]
    out["accounts_over_90_days"] = [{"name": x["name"], "over_90_days": _A(x["ageing"]["over_90"])}
                                    for x in sorted(over, key=lambda x: -x["ageing"]["over_90"])]
    if name:
        q = str(name).lower().strip()
        hit = [x for x in rows if q in x["name"].lower()]
        if not hit:
            raise ValueError(f"No {kind} matches {name!r} in {ent}"
                             + ("" if L.get("ledger") else " (the group view lists the largest accounts only)"))
        out["matches"] = [_acct(x, kind) for x in hit]
    if entity and d.entity(entity) == "group":
        out["note"] = "Group view after intercompany elimination; one customer or supplier may appear in several " \
                      "companies (see 'entities')."
    return out


def _expiry_rows(d: Data, entity):
    code = d.entity(entity)
    codes = [c for c in d.entities if c in d.packs] if code == "group" else [code]
    rows = []
    for c in codes:
        e = (d.pack(c).get("balance_sheet") or {}).get("near_expiry") or {}
        for x in e.get("all") or e.get("top", []):
            rows.append({**x, "company": d.short(c)})
    return rows


def _expiry_scenario(d: Data, entity, product, sales_change_pct, days_of_stock_sold):
    """Re-runs the at-risk calculation (oldest batch first) at a different sales rate, in code.
    days_of_stock_sold: 'we sell N days of the current stock before expiry' (log 9: 42 days of Pomegranate Juice)."""
    rows = _expiry_rows(d, entity)
    if product:
        q = str(product).lower()
        rows = [x for x in rows if q in x["description"].lower() or q == x["sku"].lower()]
        if not rows:
            raise ValueError(f"No near-expiry batch matches {product!r}")
    if not all("sold_per_day" in x for x in rows):
        raise ValueError("This pack was built before FAI kept daily sales rates; re-run the subsidiary")
    out, before, after = [], 0.0, 0.0
    for sku in dict.fromkeys(x["sku"] for x in rows):
        g = sorted([x for x in rows if x["sku"] == sku], key=lambda x: x["days_left"])
        rate = g[0]["sold_per_day"]
        if days_of_stock_sold is not None:
            if not product:
                raise ValueError("days_of_stock_sold needs a product")
            first = max(g[0]["days_left"], 1)
            mult = float(days_of_stock_sold) / first
        else:
            mult = 1 + float(sales_change_pct or 0) / 100
        cum = risk_so_far = 0.0
        for x in g:
            cum += x["value"]
            risk = max(0.0, cum - rate * mult * max(x["days_left"], 0)) - risk_so_far
            risk_so_far += risk
            before += x["at_risk"]
            after += risk
            out.append({"product": x["description"], "company": x["company"], "batch": x["batch"],
                        "value": _A(x["value"]), "days_left": x["days_left"], "at_risk_now": _A(x["at_risk"]),
                        "at_risk_in_scenario": _A(risk)})
        sales = f"{(mult - 1) * 100:+.1f}%"
    return {"scenario": (f"{days_of_stock_sold} days of current sales sold before the first batch expires"
                         if days_of_stock_sold is not None else f"daily sales rate {float(sales_change_pct):+g}%"),
            "implied_sales_rate_change": sales if len(out) and days_of_stock_sold is not None else None,
            "batches": out, "at_risk_now_total": _A(before), "at_risk_in_scenario_total": _A(after),
            "reduction": _V(before - after),
            "method": "Oldest batch sold first; sales rate = YTD daily cost of sales for the product, changed as "
                      "stated. Stock values at cost. Not part of the approved forecast."}


def t_expiry(d: Data, entity, product=None, sales_change_pct=None, days_of_stock_sold=None, **_):
    if sales_change_pct is not None or days_of_stock_sold is not None:
        return _expiry_scenario(d, entity, product, sales_change_pct, days_of_stock_sold)
    ent, b = _bs(d, entity)
    e = b["near_expiry"]
    if product:
        rows = [x for x in _expiry_rows(d, entity) if str(product).lower() in x["description"].lower()]
        if not rows:
            raise ValueError(f"No near-expiry batch matches {product!r}")
        return {"entity": ent, "window": f"expiring within {e['window_days']} days", "method": e["method"],
                "batches_list": [{"product": x["description"], "company": x["company"], "batch": x["batch"],
                                  "value": _A(x["value"]), "expiry_date": x["expiry_date"],
                                  "days_left": x["days_left"], "days_of_sales_held": x["days_of_sales"],
                                  "at_risk": _A(x["at_risk"])} for x in rows]}
    return {"entity": ent, "window": f"expiring within {e['window_days']} days", "value_near_expiry": _A(e["total"]),
            "share_of_inventory": _pc(e["share_of_inventory_pct"]), "batches": e["batches"],
            "value_at_risk_of_expiring_unsold": _A(e["at_risk_total"]), "method": e["method"],
            "batches_list": [{"product": x["description"], "batch": x["batch"], "value": _A(x["value"]),
                              "expiry_date": x["expiry_date"], "days_left": x["days_left"],
                              "days_of_sales_held": x["days_of_sales"], "at_risk": _A(x["at_risk"])}
                             for x in e["top"]]}


ENT = {"type": "string", "description": "'group', a subsidiary ('Dune & Date Foods', 'Mirage Sips'), or 'Head office' "
       "(Falcon Crest's own costs: group executive office, finance, HR & legal)"}
TOOLS = [
    {"name": "balance_sheet", "description": "Financial position at 31 Oct 2026 vs 31 Dec 2025 (cash, trade "
     "receivables, payables, inventory, net working capital, every balance sheet line), YTD cash flow (cash from "
     "operations, cash conversion, free cash flow, dividends), working capital days (DSO, DIO, DPO, cash conversion "
     "cycle), headcount and Emiratisation, and balance sheet flags. Subsidiary or 'group'.",
     "input_schema": {"type": "object", "properties": {"entity": ENT}, "required": ["entity"]}},
    {"name": "receivables_payables", "description": "Trade receivables (customers) or trade payables (suppliers): "
     "total, ageing buckets, the largest accounts with their ageing and credit terms, balances past their "
     "credit terms (overdue) across all accounts, and accounts over 90 days. "
     "Pass name to look up one customer or supplier. Subsidiary or 'group'.",
     "input_schema": {"type": "object", "properties": {"entity": ENT, "side": {"type": "string",
                      "enum": ["receivables", "payables"]}, "name": {"type": "string",
                      "description": "Optional customer or supplier name, e.g. 'Saffron Bay'"}},
                      "required": ["entity", "side"]}},
    {"name": "stock_near_expiry", "description": "Stock expiring within 90 days: value, share of inventory, "
     "batches, and the value at risk of expiring unsold at the current sales rate. Subsidiary or 'group'. "
     "Scenario, in code: pass sales_change_pct (e.g. 50 for selling 50% faster) or days_of_stock_sold with a product "
     "(e.g. 42: 'we sell 42 days of current stock before it expires') to get the at-risk value in that case.",
     "input_schema": {"type": "object", "properties": {
         "entity": ENT,
         "product": {"type": "string", "description": "Optional product name or code, e.g. 'pomegranate'"},
         "sales_change_pct": {"type": "number", "description": "Optional % change to the daily sales rate"},
         "days_of_stock_sold": {"type": "number", "description": "Optional: days of current-rate sales sold "
                                "before the first batch of the product expires"}},
         "required": ["entity"]}},
    {"name": "list_entities", "description": "Which subsidiaries have packs, their approval status, whether the group "
     "is consolidated, and the materiality rules.", "input_schema": {"type": "object", "properties": {}}},
    {"name": "pnl_summary", "description": "YTD P&L (revenue, COGS, gross profit, G&A, payroll, operating profit) "
     "actual vs budget with variances and gross margin, for a subsidiary or the consolidated group.",
     "input_schema": {"type": "object", "properties": {"entity": ENT}, "required": ["entity"]}},
    {"name": "top_drivers", "description": "Top variance drivers for one area, with price/volume/cost effects and the "
     "Finance Manager's reasons. Areas: revenue, gross_profit, ga, payroll.",
     "input_schema": {"type": "object", "properties": {"entity": ENT, "area": {"type": "string",
                      "enum": ["revenue", "gross_profit", "ga", "payroll"]}}, "required": ["entity", "area"]}},
    {"name": "item_detail", "description": "Full detail for a product (SKU), product category, G&A account or "
     "payroll department in one company (a subsidiary or the head office): YTD vs budget, quantity, price, unit "
     "cost, effects, headcount, reason, and the full-year view (Nov-Dec forecast, latest estimate vs full-year "
     "budget). With entity 'group' it returns each company's matches and, for G&A accounts and payroll departments, a "
     "group total (YTD and full year) added up for you: quote that total, never add figures yourself.",
     "input_schema": {"type": "object", "properties": {"entity": ENT, "query": {"type": "string",
                      "description": "Name, code or category, e.g. 'basmati', 'rice', 'DDF-1001', 'legal', 'Finance'"}},
                      "required": ["entity", "query"]}},
    {"name": "full_year_outlook", "description": "Full-year latest estimate (YTD actuals + Nov-Dec forecast) vs "
     "full-year budget, the Finance Manager's forecast assumptions and the sensitivity.",
     "input_schema": {"type": "object", "properties": {"entity": ENT}, "required": ["entity"]}},
    {"name": "what_if", "description": "Scenario run in code on the forecast months (Nov-Dec 2026), from a chosen "
     "start month: % change to price, unit cost or volume for products, a category or 'all', and/or headcount "
     "changes by department. Returns the change in full-year operating profit. Use for every 'what if' question.",
     "input_schema": {"type": "object", "properties": {
         "entity": ENT,
         "changes": {"type": "array", "items": {"type": "object", "properties": {
             "target": {"type": "string", "description": "Product name/code, category (e.g. 'rice', 'Carbonates') or 'all'"},
             "lever": {"type": "string", "enum": ["price", "unit_cost", "volume"]},
             "pct": {"type": "number", "description": "Percent change, e.g. 10 for +10%, -5 for -5%"}},
             "required": ["target", "lever", "pct"]}},
         "headcount_changes": {"type": "array", "items": {"type": "object", "properties": {
             "department": {"type": "string"}, "change": {"type": "number", "description": "e.g. -2 or 1"}},
             "required": ["department", "change"]}},
         "start_month": {"type": "string", "description": "First month the change applies: 'November' (default) or "
                         "'December' 2026. Use the month the user names ('from December')."}},
         "required": ["entity"]}},
    {"name": "goal_seek", "description": "Work back from a target, in code, for a subsidiary or the group: the price "
     "or unit cost change needed on chosen products from a chosen start month (default 1 November) to reach a target gross margin (%) or a full-year operating profit "
     "(AED amount or 'budget'). Use for every 'how do we reach / what do we need' question.",
     "input_schema": {"type": "object", "properties": {
         "entity": ENT,
         "metric": {"type": "string", "enum": ["gross_margin", "operating_profit"]},
         "target": {"type": "string", "description": "Gross margin in %, e.g. '20'; or operating profit in AED, "
                    "e.g. '9000000', 'budget', or a % change on the latest estimate, e.g. '+10%'"},
         "items": {"type": "string", "description": "Product name/code, category (e.g. 'rice') or 'all'"},
         "start_month": {"type": "string", "description": "First month the change applies: 'November' (default) or "
                         "'December' 2026."}},
         "required": ["entity", "metric", "target"]}},
    {"name": "group_review_status", "description": "Latest FAI Grp. Agent review: checks G1-G6, discrepancies, items "
     "resolved since the previous review and query emails.", "input_schema": {"type": "object", "properties": {}}},
    {"name": "group_contribution", "description": "How much each subsidiary contributed to the group operating profit "
     "variance, intercompany eliminations and new unbudgeted products.",
     "input_schema": {"type": "object", "properties": {}}},
]
FUNCS = {"balance_sheet": t_balance_sheet, "receivables_payables": t_ledger, "stock_near_expiry": t_expiry,
         "list_entities": t_list_entities, "pnl_summary": t_pnl, "top_drivers": t_drivers, "item_detail": t_item,
         "full_year_outlook": t_outlook, "what_if": t_what_if, "goal_seek": t_goal_seek, "group_review_status": t_review,
         "group_contribution": t_contribution}


def run_tool(d: Data, name: str, args: dict) -> dict:
    try:
        return {"ok": True, "result": FUNCS[name](d, **(args or {}))}
    except Exception as e:  # tool errors go back to Claude as text, it can retry or explain
        return {"ok": False, "error": str(e)}


# ------------------------------------------------------------------ answer check
# Arabic answers: "4.71 مليون درهم", "158 ألف درهم", "250 درهم", and "%18.8" where right-to-left typing puts % first
AR_M_RE = re.compile(r"(?<![\d.,])([\d,]+(?:\.\d+)?)\s?مليون")
AR_K_RE = re.compile(r"(?<![\d.,])([\d,]+(?:\.\d+)?)\s?(?:ألف|آلاف)")
AR_AED_RE = re.compile(r"(?<![\d.,])([\d,]+(?:\.\d+)?)\s?درهم")
AR_PCT_RE = re.compile(r"%\s?(\d+(?:\.\d+)?)(?![\d.])")
def check_answer(text: str, tool_results: list, said_by_user: list | None = None) -> dict:
    """said_by_user: the question and earlier verified answers; a target the CFO typed ("20% margin") is
    theirs to quote back."""
    allowed = chk.allowed_numbers({"tool_results": tool_results, "conversation": said_by_user or []})
    errors, n = [], 0
    if fai_arabic.ARABIC_INDIC.search(text):
        errors.append({"rule": "digits", "where": "answer", "detail": "use Western digits 0-9 only"})
    for rx, unit, tol in ((chk.M_RE, "m", 0.0051), (chk.K_RE, "k", 0.51), (chk.AED_RE, "aed", 0.0051),
                          (chk.PCT_RE, "pct", 0.051), (AR_M_RE, "m", 0.0051), (AR_K_RE, "k", 0.51),
                          (AR_AED_RE, "aed", 0.0051), (AR_PCT_RE, "pct", 0.051)):
        for mt in rx.finditer(text):
            n += 1
            if not chk._in(chk._num(mt.group(1)), allowed[unit], tol):
                errors.append({"rule": "number_not_in_data", "where": "answer",
                               "detail": f"'{mt.group(0)}' is not in what FAI's tools returned"})
    # The forecast wording rule ("say what is forecast") applies to the MIS and BRM, where a sentence is read on its
    # own; in Ask FAI the question gives the context, and the rule held back correct answers (live runs 10-11 Dec).
    errors += [e for e in chk.style_errors([("answer", text, None)]) if e["rule"] != "vague_forecast"]
    if len(text.split()) > 180:
        errors.append({"rule": "too_long", "where": "answer", "detail": f"{len(text.split())} words (limit 150)"})
    return {"status": "PASS" if not errors else "FAIL", "numbers_checked": n, "errors": errors}


# ------------------------------------------------------------------ the loop
def ask(client, question: str, d: Data, history: list | None = None, model: str = llm.DEFAULT_MODEL,
        effort: str | None = "low") -> dict:
    """Returns {"status": PASS | withheld, "answer", "check", "steps": [tool calls], "calls": [usage]}."""
    msgs = [m for m in (history or [])][-6:] + [{"role": "user", "content": question}]
    steps, results, calls = [], [], []
    rewrites = 0
    for _round in range(MAX_TOOL_ROUNDS + 2):
        t0 = time.perf_counter()
        extra = {"output_config": {"effort": effort}} if effort else None
        resp = client.messages.create(model=model, max_tokens=8000, system=SYSTEM, tools=TOOLS, messages=msgs,
                                      extra_body=extra)
        usage = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
        calls.append({"attempt": len(calls) + 1, "model": model, "effort": effort, **usage,
                      "seconds": round(time.perf_counter() - t0, 1), "cost_usd": llm.cost_usd(model, usage),
                      "stop_reason": resp.stop_reason})
        uses = [b for b in resp.content if getattr(b, "type", "") == "tool_use"]
        if uses and len(steps) < MAX_TOOL_ROUNDS * 3:
            msgs = msgs + [{"role": "assistant", "content": resp.content}]
            out = []
            for u in uses:
                r = run_tool(d, u.name, u.input)
                steps.append({"tool": u.name, "input": u.input, "ok": r["ok"],
                              "error": r.get("error")})
                results.append(r)
                out.append({"type": "tool_result", "tool_use_id": u.id,
                            "content": json.dumps(r, ensure_ascii=False, default=str)})
            msgs = msgs + [{"role": "user", "content": out}]
            continue
        text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text").strip()
        check = check_answer(text, results, [question] + [m["content"] for m in (history or [])
                                                          if isinstance(m.get("content"), str)])
        calls[-1]["check"] = check["status"]
        calls[-1]["error_detail"] = "; ".join(e["detail"] for e in check["errors"][:5])
        if check["status"] == "PASS" or rewrites >= 1:
            return {"status": "PASS" if check["status"] == "PASS" else "withheld", "answer": text, "check": check,
                    "steps": steps, "calls": calls}
        rewrites += 1
        msgs = msgs + [{"role": "assistant", "content": resp.content},
                       {"role": "user", "content": "FAI's checker found these issues. Rewrite the answer: use only "
                        "figures the tools returned (call a tool again if needed) and follow each rule named:\n"
                        + json.dumps(check["errors"], ensure_ascii=False)}]
    return {"status": "withheld", "answer": "", "check": {"status": "FAIL", "errors": [
        {"rule": "too_many_steps", "where": "answer", "detail": "no answer after the maximum number of steps"}]},
        "steps": steps, "calls": calls}
