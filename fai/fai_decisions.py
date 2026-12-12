"""
Decisions for management - selected by RULES in code, worded by Claude, approved by the FM.

Why this exists (CFO review): the BRM should end in decisions, and the reader must
know where each one comes from and whether the forecast already includes it.

Rules (in priority order, max 4 per entity):
  LEVER   The sensitivity: a management action that is NOT in the base-case forecast.
  HEAD    Departments whose closing headcount is above budget (approval / budget reset).
  NEW     New SKUs sold without a budget (add to next budget; forecast uses run-rate).
  GL      Unbudgeted G&A accounts (reclassify or budget).
  DISC    Discontinued SKUs with budget left (release the remaining budget).
Group:   CTRL  issues found at first submission (month-end control improvement).
Balance sheet (after the P&L rules, max 2): AR90 receivables over 90 days; EXP stock likely to expire unsold
(group: G-AR90, G-EXP), from the balance sheet engine.
"""
from __future__ import annotations

from fai_format import aed

MAX_DECISIONS = 4          # P&L rules
MAX_BS_DECISIONS = 2       # balance sheet rules, added after them


def sub_candidates(pkg: dict) -> list[dict]:
    fc = pkg.get("forecast") or {}
    out = []
    sens = fc.get("sensitivity")
    if sens:
        out.append({"id": "LEVER", "source": "Sensitivity (management lever)", "item": sens["name"],
                    "impact": f"{aed(sens['impact']['operating_result'], signed=True)} full-year operating profit",
                    "in_forecast": "No", "owner": "Commercial"})
    over = [p for p in pkg["payroll_by_dept"] if p["headcount_closing"]["actual"] > p["headcount_closing"]["budget"]]
    if over:
        names = ", ".join(f"{p['department']} (+{p['headcount_closing']['actual'] - p['headcount_closing']['budget']})"
                          for p in over)
        cost = sum(p["variance"] for p in over)
        out.append({"id": "HEAD", "source": "Headcount above budget", "item": names,
                    "impact": f"Payroll {aed(cost)} over budget YTD in these departments",
                    "in_forecast": "Yes (current headcount continues)", "owner": "HR / Finance"})
    for a in pkg.get("always_explain", []):
        if a["reason"].startswith("new"):
            out.append({"id": f"NEW:{a['id']}", "source": "New SKU without budget", "item": a["label"],
                        "impact": f"{aed(a['actual'])} revenue YTD", "in_forecast": "Yes (latest-month run-rate)",
                        "owner": "Commercial / Finance"})
    for a in pkg.get("always_explain", []):
        if a["area"] == "ga":
            out.append({"id": f"GL:{a['id']}", "source": "Unbudgeted account", "item": a["label"],
                        "impact": f"{aed(a['actual'])} YTD", "in_forecast": "Yes", "owner": "Finance"})
    for a in pkg.get("always_explain", []):
        if a["reason"].startswith("discontinued"):
            rest = next((s["rest_budget"]["revenue"] for s in fc.get("sku", []) if s["id"] == a["id"]), None)
            out.append({"id": f"DISC:{a['id']}", "source": "Discontinued SKU", "item": a["label"],
                        "impact": (f"{aed(rest)} remaining budget revenue" if rest else "Remaining budget"),
                        "in_forecast": "Yes (zero sales)", "owner": "Finance"})
    return out[:MAX_DECISIONS] + _bs(pkg.get("balance_sheet"))


def _bs(bs: dict | None) -> list[dict]:
    return [dict(c) for c in ((bs or {}).get("decision_candidates") or [])][:MAX_BS_DECISIONS]


def group_candidates(cons: dict, packages: list[dict] | None = None) -> list[dict]:
    out = []
    o = cons.get("outlook") or {}
    levers = [e for e in o.get("entities", []) if e.get("sensitivity")]
    if levers:
        tot = sum(e["sensitivity"]["impact"]["operating_result"] for e in levers)
        out.append({"id": "G-LEVER", "source": "Subsidiary sensitivities (management levers)",
                    "item": "; ".join(f"{e['entity_name']}: {e['sensitivity']['name']}" for e in levers),
                    "impact": f"{aed(tot, signed=True)} full-year group operating profit", "in_forecast": "No",
                    "owner": "Group CFO"})
    over = [x for x in cons["payroll_by_entity"]
            if x["closing_headcount"]["actual"] > x["closing_headcount"]["budget"]]
    if over:
        out.append({"id": "G-HEAD", "source": "Headcount above budget",
                    "item": ", ".join(f"{x['entity_name']} (+{x['closing_headcount']['actual'] - x['closing_headcount']['budget']})"
                                      for x in over),
                    "impact": f"Payroll {aed(-sum(x['variance'] for x in over))} over budget YTD",
                    "in_forecast": "Yes", "owner": "Group HR / Finance"})
    new = cons.get("new_skus") or [d for d in cons["drivers"]["revenue"] if d["status"].startswith("new")]
    if new:
        out.append({"id": "G-NEW", "source": "New SKUs without budget",
                    "item": ", ".join(f"{d['item']} ({d['entity_name']})" for d in new),
                    "impact": f"{aed(sum(d['actual'] for d in new))} revenue YTD", "in_forecast": "Yes",
                    "owner": "Group Finance"})
    res = [r for r in cons["review"].get("resolution_log", []) if r["status"] == "Resolved"]
    if res:
        out.append({"id": "G-CTRL", "source": "Group review findings",
                    "item": f"{len(res)} issues at first submission ({', '.join(sorted({r['entity_name'] for r in res}))})",
                    "impact": "Clean first submission next month", "in_forecast": "n/a",
                    "owner": "Subsidiary Finance Managers"})
    return out[:MAX_DECISIONS] + _bs(cons.get("balance_sheet"))


def merge(candidates: list[dict], actions: list[dict]) -> list[dict]:
    """Join Claude's wording (by id) onto the rule-based facts."""
    words = {a["id"]: a["action"] for a in actions or []}
    return [{**c, "action": words.get(c["id"], c["item"])} for c in candidates]
