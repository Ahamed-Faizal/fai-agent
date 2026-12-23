"""
fai_wc.py - working-capital commentary: what Claude is given and how its text is checked.

Claude writes the balance sheet headlines (the titles of the financial position, cash flow, receivables and
stock pages and slides) and a short overview, from facts calculated here. Code checks them on top of the
general number check: every "N days" must be a calculated figure, direction words must match the signs
(cash up / down, cycle longer / shorter), and each title must stay short enough for a slide.
If the section is missing or fails, the reports fall back to the factual headlines in fai_bs_view.
"""
from __future__ import annotations

import re

from fai_format import amt

KEYS = ("position_title", "cash_title", "ledgers_title", "stock_title", "overview")
TITLE_WORDS, OVERVIEW_WORDS = 14, 32

PROMPT = """
## Working capital (balance sheet headlines)

The data package has a `working_capital` block: the financial position, cash flow, working capital days,
receivables, payables and stock near expiry, calculated by code. Write a `working_capital` object:

- `position_title`: headline for the financial position page: what happened to cash and the cash cycle, and why.
- `cash_title`: headline for the cash flow: how much cash operations generated and where it went.
- `ledgers_title`: headline for receivables and payables: the overdue exposure that needs action.
- `stock_title`: headline for stock near expiry: how much is at risk and where.
- `overview`: one or two sentences for management linking the points above.

Rules: each title at most 14 words, the overview at most 32. Use only figures in the `working_capital` block
(amounts as written, days as whole numbers). Say "cash up" only if cash rose, "cycle longer" only if the cash
conversion cycle rose. No reasons that are not in the data: you may connect facts (for example, the cycle is
longer because receivable days rose), but do not guess why a customer pays late.
"""


def payload(bs: dict) -> dict:
    """The facts Claude may use, amounts in house style."""
    d, cf, wc = bs["dashboard"], bs["cash_flow"], bs["working_capital_days"]
    ar, ap, exp, hc = bs["receivables"], bs["payables"], bs["near_expiry"], bs["headcount"]
    days = {k: {"opening": wc["open"][k], "closing": wc["close"][k], "change": wc["change"][k]}
            for k in ("dso", "dio", "dpo", "ccc")}
    return {
        "dates": {"opening": bs["statement"]["as_at"]["open"], "closing": bs["statement"]["as_at"]["close"]},
        "position": {k: {"opening": amt(v["open"]), "closing": amt(v["close"]), "movement": amt(v["movement"])}
                     for k, v in d.items()},
        "cash_flow": {"cash_from_operations": amt(cf["cash_from_operations"]),
                      "cash_conversion_of_operating_profit_pct": round(cf["cash_conversion_pct"], 0),
                      "free_cash_flow": amt(cf.get("free_cash_flow")),
                      "investing": [{"item": x["item"], "amount": amt(x["amount"])} for x in cf["investing"]],
                      "financing": [{"item": x["item"], "amount": amt(x["amount"])} for x in cf["financing"]],
                      "net_movement": amt(cf.get("net_movement"))},
        "working_capital_days": {"note": "dso receivable days, dio inventory days, dpo payable days, ccc cash "
                                         "conversion cycle = dso + dio - dpo; a rise in dso, dio or ccc is adverse",
                                 **days},
        "receivables": {"total": amt(ar["total"]), "over_90_days": amt(ar["ageing_total"]["over_90"]),
                        "top5_share_pct": round(ar["top5_share_pct"], 0),
                        "largest_overdue": [{"customer": x["name"], "over_90_days": amt(x["ageing"]["over_90"])}
                                            for x in sorted(ar["top"], key=lambda x: -x["ageing"]["over_90"])
                                            if x["ageing"]["over_90"] > 0.5][:3]},
        "payables": {"total": amt(ap["total"]),
                     "over_60_days": amt(ap["ageing_total"]["61_90"] + ap["ageing_total"]["over_90"])},
        "stock_near_expiry": {"window_days": exp["window_days"], "value": amt(exp["total"]),
                              "at_risk_of_expiring_unsold": amt(exp["at_risk_total"]),
                              "largest_at_risk": [{"product": x["description"], "at_risk": amt(x["at_risk"]),
                                                   "days_left": x["days_left"]}
                                                  for x in sorted(exp.get("all") or exp["top"],
                                                                  key=lambda x: -x["at_risk"])
                                                  if x["at_risk"] > 0.5][:3]},
        "emiratisation_pct": round(hc["emirati_pct"], 1),
    }


DAYS_RE = re.compile(r"(\d+)\s*(?:-|\s)?days?\b")
CASH_UP = re.compile(r"\bcash\b[^.;,]*\b(up|rose|rising|increased|higher|grew)\b")
CASH_DOWN = re.compile(r"\bcash\b[^.;,]*\b(down|fell|falling|decreased|lower|dropped)\b")
CYCLE_LONG = re.compile(r"\b(cycle|ccc)\b[^.;,]*\b(longer|lengthened|up|rose|worse)\b"
                        r"|\b(longer|lengthened)\b[^.;,]*\b(cycle|ccc)\b")
CYCLE_SHORT = re.compile(r"\b(cycle|ccc)\b[^.;,]*\b(shorter|shortened|down|fell|better)\b"
                         r"|\b(shorter|shortened)\b[^.;,]*\b(cycle|ccc)\b")


def _signed(a: str | None) -> float:
    if not a:
        return 0.0
    v = float(a[:-1])
    return v * (1e6 if a.endswith("m") else 1e3)


def check(wc: dict | None, facts: dict) -> list[dict]:
    """Checks on top of the general number check (which covers the AED amounts and %).
    facts = the payload's working_capital block (what Claude was given)."""
    if not wc:
        return [{"rule": "missing_section", "where": "working_capital", "detail": "write the working_capital object"}]
    errs = []
    w = facts["working_capital_days"]
    allowed_days = {abs(int(w[k][p])) for k in ("dso", "dio", "dpo", "ccc") for p in ("opening", "closing", "change")}
    exp = facts["stock_near_expiry"]
    allowed_days |= {int(exp["window_days"])} | {int(x["days_left"]) for x in exp["largest_at_risk"]}
    allowed_days |= {30, 60, 90}   # the ageing buckets in the data package ("over 60 days", "over 90 days")
    cash_mv = _signed(facts["position"]["cash"]["movement"])
    ccc_ch = w["ccc"]["change"]
    for k in KEYS:
        t = (wc.get(k) or "").strip()
        where = f"working_capital.{k}"
        if not t:
            errs.append({"rule": "missing_section", "where": where, "detail": "empty"})
            continue
        lim = OVERVIEW_WORDS if k == "overview" else TITLE_WORDS
        if len(t.split()) > lim:
            errs.append({"rule": "too_long", "where": where, "detail": f"{len(t.split())} words (limit {lim})"})
        low = t.lower()
        for mt in DAYS_RE.finditer(low):
            if int(mt.group(1)) not in allowed_days:
                errs.append({"rule": "number_not_in_data", "where": where,
                             "detail": f"'{mt.group(0)}' is not a calculated number of days"})
        if cash_mv < 0 and CASH_UP.search(low) or cash_mv > 0 and CASH_DOWN.search(low):
            errs.append({"rule": "direction", "where": where,
                         "detail": f"cash {'fell' if cash_mv < 0 else 'rose'} by {amt(abs(cash_mv))}"})
        if ccc_ch < 0 and CYCLE_LONG.search(low) or ccc_ch > 0 and CYCLE_SHORT.search(low):
            errs.append({"rule": "direction", "where": where,
                         "detail": f"the cash conversion cycle is {abs(ccc_ch)} days "
                                   f"{'shorter' if ccc_ch < 0 else 'longer'}"})
    return errs


def texts(com: dict):
    """(location, text, None) for the general checker."""
    wc = com.get("working_capital") or {}
    for k in KEYS:
        if wc.get(k):
            yield f"working_capital.{k}", wc[k], None
