"""
FAI Grp. Agent - review and consolidation engine
================================================
Takes the APPROVED packages from FAI Sub. Agent (one per subsidiary) and:

  1. Reviews them for discrepancies (deterministic checks G1-G6)
  2. Drafts one query email per subsidiary for the Group Finance Manager to approve
  3. Consolidates only when every package is clean (or the Group FM overrides
     with open items noted), mapping local G&A accounts to the group chart and
     eliminating intercompany sales and purchases.

Same principle as the Sub. Agent: code finds and calculates, Claude writes,
people approve.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import fai_commentary_check as chk
import fai_sub_prompt as sp

TOL = 1.0
MAT_PCT, MAT_AED, TOP_N = 0.05, 75_000.0, 5   # group materiality: > 5% and > AED 75k (user decision)
GROUP = {"code": 1000, "name": "Falcon Crest Group"}
ENTITY_SHORT = {1100: "Dune & Date Foods", 1200: "Mirage Sips", 1000: "Head office"}
FM_NAMES = {1100: "Finance Manager, Dune & Date Foods", 1200: "Finance Manager, Mirage Sips",
            1000: "Group Finance Manager, Falcon Crest Group"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_mapping(path) -> pd.DataFrame:
    m = pd.read_excel(path, "GL_MAPPING", dtype={"LOCAL_GL_ACCOUNT": str})
    m["COMPANY_CODE"] = m["COMPANY_CODE"].astype(int)
    return m


def poss(name):
    return name + ("'" if name.endswith("s") else "'s")


def aed(x):
    return f"AED {x:,.2f}"


# ===================================================================== review
def review(packages: list[dict], mapping: pd.DataFrame) -> dict:
    checks, disc = [], []
    n = [0]

    def add_disc(entity, category, title, detail, action, amounts=None, severity="Blocking"):
        n[0] += 1
        disc.append({"id": f"D{n[0]:02d}", "entity": entity, "entity_name": ENTITY_SHORT.get(entity, entity),
                     "severity": severity, "category": category, "title": title, "detail": detail,
                     "action": action, "amounts": amounts or {}, "status": "Open"})

    def add_check(cid, name, issues):
        checks.append({"id": cid, "check": name, "status": "PASS" if not issues else "FAIL",
                       "detail": "OK" if not issues else f"{len(issues)} issue(s)"})

    by_code = {p["header"]["company_code"]: p for p in packages}

    # G1 - only approved packs
    iss = []
    for c, p in by_code.items():
        if p["header"]["status"] != "Approved":
            iss.append(c)
            add_disc(c, "Workflow", "Package not approved",
                     f"Status is '{p['header']['status']}'. Only Finance Manager-approved packages can be consolidated.",
                     "Finance Manager to review and approve the package.")
    add_check("G1", "All packages approved by the subsidiary Finance Manager", iss)

    # G2 - same period, year, budget version, currency
    keys = {c: (p["header"]["fiscal_year"], p["header"]["period_to"], p["header"]["budget_version"],
                p["header"]["currency"]) for c, p in by_code.items()}
    iss = []
    if len(set(keys.values())) > 1:
        ref = list(keys.values())[0]
        for c, k in keys.items():
            if k != ref:
                iss.append(c)
                add_disc(c, "Consistency", "Reporting basis differs from the group",
                         f"Year/period/budget/currency {k} vs group {ref}.", "Resubmit on the group reporting basis.")
    add_check("G2", "Same fiscal year, period, budget version and currency", iss)

    # G3 - internal tie-outs: summary totals vs detail (catches manual overrides)
    iss = []
    for c, p in by_code.items():
        s = p["pnl_summary"]
        ties = [
            ("Revenue", s["revenue"]["actual"], sum(x["revenue"]["actual"] for x in p["revenue_by_sku"]), "SKU detail"),
            ("COGS", s["cogs"]["actual"], sum(x["cogs"]["actual"] for x in p["revenue_by_sku"]), "SKU detail"),
            ("G&A expenses", s["ga_expenses"]["actual"], sum(x["actual"] for x in p["ga_by_account"]), "account detail"),
            ("Payroll", s["payroll"]["actual"], sum(x["actual"] for x in p["payroll_by_dept"]), "department detail"),
            ("Operating profit", s["operating_result"]["actual"],
             s["gross_profit"]["actual"] - s["ga_expenses"]["actual"] - s["payroll"]["actual"],
             "GP less G&A and payroll"),
        ]
        for label, total, detail, what in ties:
            if abs(total - detail) > TOL:
                iss.append((c, label))
                manual = [e for e in p.get("audit_log", []) if e["event"] == "manual_edit"]
                hint = f" The audit log shows a manual edit by {manual[0]['by']}." if manual else ""
                add_disc(c, "Report integrity", f"{label} in the report does not tie to the {what}",
                         f"Report shows {aed(total)}; the {what} adds up to {aed(detail)} "
                         f"(difference {aed(total - detail)}).{hint}",
                         f"Correct the {label.lower()} total so that it agrees with the {what}, or post the "
                         f"adjustment in the ERP and re-run FAI Sub. Agent.",
                         {"report": round(total, 2), "detail": round(detail, 2), "difference": round(total - detail, 2)})
    add_check("G3", "Report totals tie to the detailed data", iss)

    # G4 - commentary re-checked after approval (FM edits) + P&L direction words
    iss = []
    line_words = {"revenue": "revenue", "gross profit": "gross_profit", "operating profit": "operating_result",
                  "operating result": "operating_result",
                  "g&a": "ga_expenses", "payroll": "payroll"}
    opposite = {"ahead of budget": ["behind budget", "below budget"], "behind budget": ["ahead of budget", "above budget"]}
    for c, p in by_code.items():
        com = p.get("commentary") or {}
        res = chk.check(com, sp.build_payload(p, p.get("fm_reasons")))
        for e in res["errors"]:
            iss.append(c)
            add_disc(c, "Commentary", "Commentary no longer agrees with the data",
                     f"{e['where']}: {e['detail']}.", "Correct the commentary and re-approve.")
        # sentence-level direction for P&L lines in the executive summary
        es = com.get("executive_summary", {})
        texts = [("headline", es.get("headline", ""))] + [(f"key message {i + 1}", t)
                                                          for i, t in enumerate(es.get("key_messages", []))]
        for where, t in texts:
            for sent in re.split(r"(?<=[.;])\s+", t):
                # only the opening clause states the line's own direction (live run 10 Dec: "Operating profit
                # AED 1.61m behind budget at AED 6.97m: ... outweighed revenue AED 1.47m ahead of budget")
                low = re.split(r"[:;]\s| as | but | while | although | whereas | outweigh| offset",
                               sent.lower().strip(), maxsplit=1)[0]
                key = next((k for w, k in line_words.items() if low.startswith(w)), None)
                if key is None or key in ("ga_expenses", "payroll"):
                    continue
                v = p["pnl_summary"][key]["variance"]
                truth = "ahead of budget" if v > 0 else "behind budget"
                bad = next((b for b in opposite[truth] if b in low), None)
                if bad:
                    iss.append(c)
                    word = next(w for w, k in line_words.items() if k == key)
                    add_disc(c, "Commentary", "Commentary contradicts the numbers",
                             f"Executive summary ({where}) says {word} is '{bad}', but {word} is "
                             f"{aed(abs(v))} {truth}: \"{sent.strip()}\"",
                             "Correct the wording and re-approve.", {"variance": round(v, 2)})
    add_check("G4", "Commentary still agrees with the data after approval", iss)

    # G5 - every local G&A account maps to the group chart
    iss = []
    for c, p in by_code.items():
        mapped = set(mapping.loc[mapping.COMPANY_CODE == c, "LOCAL_GL_ACCOUNT"])
        for g in p["ga_by_account"]:
            if g["gl_account"] not in mapped:
                iss.append((c, g["gl_account"]))
                add_disc(c, "Account mapping", f"Account {g['gl_account']} {g['description']} has no group mapping",
                         f"{aed(g['actual'])} year to date (budget {aed(g['budget'])}) cannot be placed in the group "
                         f"chart of accounts.",
                         "Reclassify the entries to a mapped account, or ask Group Finance to add a mapping.",
                         {"actual": g["actual"], "budget": g["budget"]})
    add_check("G5", "Every local G&A account maps to a group account", iss)

    # G6 - intercompany reconciliation (totals, balances, invoice by invoice)
    iss = []
    ic_pairs = []
    for c, p in by_code.items():
        for ic in p["intercompany"]:
            if ic["side"] != "sales":
                continue
            buyer = by_code.get(ic["partner_company"])
            if buyer is None:
                continue
            b_ic = next((x for x in buyer["intercompany"] if x["partner_company"] == c), None)
            b_amt = b_ic["ytd_amount"] if b_ic else 0.0
            b_bal = b_ic["open_balance"] if b_ic else 0.0
            b_refs = {inv["reference"]: inv for inv in (b_ic["invoices"] if b_ic else [])}
            unmatched = [inv for inv in ic["invoices"] if inv["document_no"] not in b_refs]
            amt_diff = ic["ytd_amount"] - b_amt
            bal_diff = ic["open_balance"] - b_bal
            pair = {"seller": c, "buyer": ic["partner_company"], "seller_sales": ic["ytd_amount"],
                    "buyer_purchases": b_amt, "difference": round(amt_diff, 2),
                    "seller_receivable": ic["open_balance"], "buyer_payable": b_bal,
                    "balance_difference": round(bal_diff, 2), "unmatched_invoices": unmatched}
            ic_pairs.append(pair)
            if abs(amt_diff) > TOL or abs(bal_diff) > TOL or unmatched:
                iss.append(pair)
                inv_txt = "; ".join(f"{u['document_no']} dated {u['posting_date']} for {aed(u['amount'])} "
                                    f"({u['status'].lower()})" for u in unmatched)
                add_disc(ic["partner_company"], "Intercompany",
                         f"Intercompany mismatch with {ENTITY_SHORT[c]} ({c})",
                         f"{ENTITY_SHORT[c]} records sales of {aed(ic['ytd_amount'])} to "
                         f"{ENTITY_SHORT[ic['partner_company']]}, which records purchases of {aed(b_amt)} "
                         f"(difference {aed(amt_diff)}). Receivable {aed(ic['open_balance'])} vs payable "
                         f"{aed(b_bal)} (difference {aed(bal_diff)}). "
                         + (f"Invoice not found in {poss(ENTITY_SHORT[ic['partner_company']])} records: {inv_txt}."
                            if unmatched else ""),
                         f"Locate and record invoice {', '.join(u['document_no'] for u in unmatched)} as an "
                         f"intercompany purchase from {ENTITY_SHORT[c]} (or confirm it is disputed), then "
                         f"re-run FAI Sub. Agent and resubmit.",
                         {"seller_sales": ic["ytd_amount"], "buyer_purchases": b_amt, "difference": round(amt_diff, 2),
                          "receivable": ic["open_balance"], "payable": b_bal, "balance_difference": round(bal_diff, 2)})
    add_check("G6", "Intercompany sales, purchases and balances agree (invoice level)", iss)

    blocking = [d for d in disc if d["severity"] == "Blocking"]
    return {"reviewed_at": now(), "status": "Clean" if not blocking else "Discrepancies found",
            "entities": {c: {"name": p["header"]["company_name"], "report_version": p["header"]["report_version"],
                             "approved_by": p["header"].get("approved_by"), "approved_at": p["header"].get("approved_at"),
                             "status": p["header"]["status"]}
                         for c, p in by_code.items()},
            "checks": checks, "discrepancies": disc, "ic_pairs": ic_pairs}


# ===================================================================== emails
def draft_emails(review_res: dict, period_label: str) -> list[dict]:
    """One draft per subsidiary with open blocking items. Status: awaiting Group FM approval."""
    out = []
    by_ent = defaultdict(list)
    for d in review_res["discrepancies"]:
        if d["status"] == "Open":
            by_ent[d["entity"]].append(d)
    for ent, items in by_ent.items():
        name = ENTITY_SHORT.get(ent, str(ent))
        lines = [f"Dear Finance Manager,", "",
                 f"Thank you for submitting the {name} MIS/BRM package for {period_label}. Before we can "
                 f"consolidate, FAI's group review found {len(items)} item(s) that need your action:", ""]
        for i, d in enumerate(items, 1):
            lines += [f"{i}. {d['title']} [{d['id']}]", f"   What we found: {d['detail']}",
                      f"   Action needed: {d['action']}", ""]
        lines += ["Please correct these items and resubmit the package through FAI. The group consolidation "
                  "will run as soon as a clean package is received.", "",
                  "Kind regards,", "Group Finance Manager", "Falcon Crest Group"]
        out.append({"id": f"Q-{ent}-{review_res['reviewed_at'][:10]}", "to": FM_NAMES[ent], "from": FM_NAMES[1000],
                    "subject": f"Action needed before consolidation: {name} {period_label} package "
                               f"({len(items)} item{'s' if len(items) > 1 else ''})",
                    "body": "\n".join(lines), "discrepancy_ids": [d["id"] for d in items],
                    "status": "Draft - awaiting Group Finance Manager approval",
                    "created_at": now(), "channel": "Simulated email (in-app notification)"})
    return out


def approve_email(email: dict, approver: str, delivered: dict | None = None) -> dict:
    """Group FM approves the draft. delivered = {"to", "email_id"} when FAI sent it as a real email
    (Resend); otherwise the send is simulated as an in-app notification."""
    e = dict(email)
    e["approved_by"] = approver
    e["sent_at"] = now()
    if delivered:
        e["status"] = "Approved and sent (email)"
        e["channel"] = "Email via Resend"
        e["email_id"] = delivered.get("email_id")
    else:
        e["status"] = "Approved and sent (simulated)"
    return e


def resolution_log(prev: dict, new: dict, note: dict | None = None) -> list[dict]:
    """Marks each earlier discrepancy as resolved or still open after a resubmission."""
    note = note or {}
    still = {(d["entity"], d["category"], d["title"]) for d in new["discrepancies"]}
    out = []
    for d in prev["discrepancies"]:
        open_ = (d["entity"], d["category"], d["title"]) in still
        out.append({"id": d["id"], "entity": d["entity"], "entity_name": d["entity_name"], "title": d["title"],
                    "raised_at": prev["reviewed_at"], "status": "Open" if open_ else "Resolved",
                    "resolved_at": None if open_ else new["reviewed_at"],
                    "how": None if open_ else note.get(d["entity"], "resubmitted")})
    return out


# ============================================================== consolidation
def _line(act, bud, fav_if_pos=True):
    var = act - bud
    return {"actual": round(act, 2), "budget": round(bud, 2), "variance": round(var, 2),
            "variance_pct": None if bud == 0 else float(var / abs(bud)),
            "direction": ("on budget" if abs(var) < 0.005 else
                          ("favourable" if (var > 0) == fav_if_pos else "adverse"))}


def consolidate(packages: list[dict], mapping: pd.DataFrame, review_res: dict,
                override_by: str | None = None, head_office: dict | None | str = "default") -> dict:
    """Presentation sign throughout: revenue/GP/operating result +, costs -.
    head_office: the head-office books (fai_hq); "default" loads data/FCG_1000_HQ_*.xlsx when it exists."""
    open_items = [d for d in review_res["discrepancies"] if d["status"] == "Open" and d["severity"] == "Blocking"]
    if open_items and not override_by:
        raise PermissionError(f"{len(open_items)} open discrepancies: consolidation blocked until resolved "
                              f"(or the Group Finance Manager overrides with open items noted).")
    if head_office == "default":
        import fai_hq
        head_office = fai_hq.load()
    by_code = {p["header"]["company_code"]: p for p in packages}
    sub_codes = sorted(by_code)
    if head_office:                      # head office last, after the operating subsidiaries
        by_code[head_office["header"]["company_code"]] = head_office
    codes = sub_codes + ([head_office["header"]["company_code"]] if head_office else [])
    h0 = by_code[codes[0]]["header"]

    # --- P&L by entity (presentation sign)
    ent = {}
    for c in codes:
        s = by_code[c]["pnl_summary"]
        ent[c] = {k: {"actual": sg * s[k]["actual"], "budget": sg * s[k]["budget"]}
                  for k, sg in sp.SIGN.items()}

    # --- intercompany elimination (sales of seller vs purchases in buyer COGS)
    elim = {k: {"actual": 0.0, "budget": 0.0} for k in sp.SIGN}
    elim_entries = []
    for pair in review_res["ic_pairs"]:
        seller = by_code[pair["seller"]]
        ic_cat = next((x for x in seller["revenue_by_category"] if x["category"] == "Intercompany"), None)
        bud = ic_cat["revenue"]["budget"] if ic_cat else 0.0
        act = pair["seller_sales"]
        elim["revenue"]["actual"] -= act
        elim["revenue"]["budget"] -= bud
        elim["cogs"]["actual"] += act      # COGS is negative in presentation: adding reduces cost
        elim["cogs"]["budget"] += bud
        elim_entries.append({
            "description": f"Eliminate intercompany sales {ENTITY_SHORT[pair['seller']]} to "
                           f"{ENTITY_SHORT[pair['buyer']]}",
            "dr": f"Revenue - {ENTITY_SHORT[pair['seller']]}", "cr": f"COGS - {ENTITY_SHORT[pair['buyer']]}",
            "actual": act, "budget": bud,
            "balance_sheet": f"Receivable {aed(pair['seller_receivable'])} offset against payable "
                             f"{aed(pair['buyer_payable'])}"})
    for k in ("gross_profit", "operating_result"):
        elim[k]["actual"] = elim["revenue"]["actual"] + elim["cogs"]["actual"]
        elim[k]["budget"] = elim["revenue"]["budget"] + elim["cogs"]["budget"]
    if head_office:   # below operating profit: dividends and the investment in subsidiaries (balance sheet)
        hb = head_office["balance_sheet"]
        for sub, amt_ in sorted(hb["dividends_by_subsidiary"].items()):
            elim_entries.append({
                "description": f"Eliminate dividend paid by {ENTITY_SHORT[sub]} to the head office",
                "dr": "Dividend income - Head office", "cr": f"Retained earnings - {ENTITY_SHORT[sub]}",
                "actual": amt_, "budget": amt_,
                "balance_sheet": "Intra-group: no effect on group cash or operating profit"})
        inv = next(l for l in hb["statement"]["lines"] if l["line"] == "Investment in subsidiaries")
        elim_entries.append({
            "description": "Eliminate the head office's investment against the subsidiaries' share capital",
            "dr": "Share capital - subsidiaries", "cr": "Investment in subsidiaries - Head office",
            "actual": inv["close"], "budget": inv["close"],
            "balance_sheet": "Investment at cost equals share capital: no goodwill"})

    group = {}
    for k in sp.SIGN:
        a = sum(ent[c][k]["actual"] for c in codes) + elim[k]["actual"]
        b = sum(ent[c][k]["budget"] for c in codes) + elim[k]["budget"]
        group[k] = _line(a, b)
    gm = {"actual": round(group["gross_profit"]["actual"] / group["revenue"]["actual"] * 100, 2),
          "budget": round(group["gross_profit"]["budget"] / group["revenue"]["budget"] * 100, 2)}
    gm["variance_pts"] = round(gm["actual"] - gm["budget"], 2)

    # tie-out: group operating result = sum of entity operating results + elimination effect (zero)
    tie = group["operating_result"]["actual"] - sum(ent[c]["operating_result"]["actual"] for c in codes)
    if abs(tie - elim["operating_result"]["actual"]) > TOL:
        raise AssertionError("Consolidation does not tie")

    # --- G&A by group account
    mp = {(r.COMPANY_CODE, r.LOCAL_GL_ACCOUNT): (r.GROUP_ACCOUNT, r.GROUP_ACCOUNT_NAME) for r in mapping.itertuples()}
    ga = defaultdict(lambda: {"actual": 0.0, "budget": 0.0, "by_entity": defaultdict(float), "local": []})
    unmapped = []
    for c in codes:
        for g in by_code[c]["ga_by_account"]:
            key = mp.get((c, g["gl_account"]))
            if key is None:
                key = ("UNMAPPED", "Unmapped (open item)")
                unmapped.append({"entity": c, **{k: g[k] for k in ("gl_account", "description", "actual", "budget")}})
            ga[key]["actual"] -= g["actual"]
            ga[key]["budget"] -= g["budget"]
            ga[key]["by_entity"][c] -= g["actual"]
            ga[key]["local"].append(f"{c}:{g['gl_account']} {g['description']}")
    ga_rows = []
    for (code, name), v in sorted(ga.items(), key=lambda kv: kv[1]["actual"] - kv[1]["budget"]):
        ln = _line(v["actual"], v["budget"])
        ga_rows.append({"group_account": code, "name": name, **ln,
                        "material": bool(abs(v["actual"]) > MAT_AED if v["budget"] == 0 else
                                        abs(ln["variance"]) > MAT_AED and abs(ln["variance"] / v["budget"]) > MAT_PCT),
                        "by_entity": {str(k): round(x, 2) for k, x in v["by_entity"].items()},
                        "local_accounts": v["local"]})

    # --- revenue & GP by entity + category (IC category eliminated)
    cats = []
    for c in codes:
        for x in by_code[c]["revenue_by_category"]:
            cats.append({"entity": c, "entity_name": ENTITY_SHORT[c], "category": x["category"],
                         "revenue": _line(x["revenue"]["actual"], x["revenue"]["budget"]),
                         "gross_profit": _line(x["gross_profit"]["actual"], x["gross_profit"]["budget"]),
                         "eliminated": x["category"] == "Intercompany"})

    # --- payroll by entity
    pay = [{"entity": c, "entity_name": ENTITY_SHORT[c],
            **_line(-by_code[c]["pnl_summary"]["payroll"]["actual"], -by_code[c]["pnl_summary"]["payroll"]["budget"]),
            "closing_headcount": by_code[c]["pnl_summary"]["headcount_closing"]} for c in codes]

    # --- group top drivers: SKU GP and revenue across entities, G&A group accounts, payroll by entity
    def top_skus(area):
        rows = []
        for c in codes:
            for s in by_code[c]["revenue_by_sku"]:
                if s["category"] == "Intercompany":
                    continue
                v = s[area]
                grp_material = (abs(v["actual"]) > MAT_AED if v["budget"] == 0 else
                                abs(v["variance"]) > MAT_AED and abs(v["variance"] / v["budget"]) > MAT_PCT)
                if grp_material:
                    rows.append({"entity": c, "entity_name": ENTITY_SHORT[c], "id": s["sku_code"],
                                 "item": s["description"], "actual": v["actual"], "budget": v["budget"],
                                 "variance": v["variance"], "variance_pct": v["variance_pct"],
                                 "direction": v["direction"], "status": s["status"],
                                 # MIS review 10 Dec: group driver commentary explains why, from the subsidiary
                                 "fm_reason": (by_code[c].get("fm_reasons") or {}).get(s["sku_code"]),
                                 "subsidiary_commentary": next(
                                     (d["text"] for d in ((by_code[c].get("commentary") or {}).get("sections", {})
                                                          .get(area, {}).get("drivers", []))
                                      if d.get("id") == s["sku_code"]), None)})
        rows.sort(key=lambda r: -abs(r["variance"]))
        return rows[:TOP_N]

    contribution = []
    for c in codes:
        o = ent[c]["operating_result"]
        contribution.append({"entity": c, "entity_name": ENTITY_SHORT[c],
                             "revenue": _line(ent[c]["revenue"]["actual"], ent[c]["revenue"]["budget"]),
                             "gross_profit": _line(ent[c]["gross_profit"]["actual"], ent[c]["gross_profit"]["budget"]),
                             "operating_result": _line(o["actual"], o["budget"]),
                             "share_of_group_variance": round((o["actual"] - o["budget"]) /
                                                              (group["operating_result"]["variance"] or 1), 4)})

    # --- full-year outlook (latest estimate) when every package carries a forecast
    outlook = None
    if all(by_code[c].get("forecast") for c in codes):
        ol_lines = {}
        ic = {"ytd": 0.0, "fc": 0.0, "fyb": 0.0, "rb": 0.0}
        for pair in review_res["ic_pairs"]:
            for s in by_code[pair["seller"]]["forecast"]["sku"]:
                if s["category"] == "Intercompany":
                    ic["ytd"] += s["ytd_actual"]["revenue"]
                    ic["fc"] += s["forecast"]["revenue"]
                    ic["fyb"] += s["fy_budget"]["revenue"]
                    ic["rb"] += s["rest_budget"]["revenue"]
        for k, sg in sp.SIGN.items():
            tot = {kk: sum(sg * by_code[c]["forecast"]["pnl"][k][kk] for c in codes)
                   for kk in ("latest_estimate", "fy_budget", "forecast", "rest_budget")}
            if k in ("revenue", "cogs"):      # revenue down, COGS (negative) up: offsetting
                s_ = -1 if k == "revenue" else 1
                tot["latest_estimate"] += s_ * (ic["ytd"] + ic["fc"])
                tot["fy_budget"] += s_ * ic["fyb"]
                tot["forecast"] += s_ * ic["fc"]
                tot["rest_budget"] += s_ * ic["rb"]
            tot["le_vs_budget"] = tot["latest_estimate"] - tot["fy_budget"]
            tot["le_vs_budget_pct"] = tot["le_vs_budget"] / abs(tot["fy_budget"]) if tot["fy_budget"] else None
            ol_lines[k] = tot
        ic_le, ic_fyb = ic["ytd"] + ic["fc"], ic["fyb"]
        outlook = {
            "horizon_label": by_code[codes[0]]["forecast"]["horizon_label"],
            "group": ol_lines,
            "ic_elimination": {"latest_estimate": ic_le, "fy_budget": ic_fyb},
            "entities": [{"entity": c, "entity_name": ENTITY_SHORT[c],
                          "operating_result": {kk: by_code[c]["forecast"]["pnl"]["operating_result"][kk]
                                               for kk in ("fy_budget", "latest_estimate", "le_vs_budget", "forecast",
                                                          "rest_budget")},
                          "sensitivity": by_code[c]["forecast"].get("sensitivity")} for c in codes],
        }
        outlook["sensitivities_total_op"] = sum((e["sensitivity"] or {}).get("impact", {}).get("operating_result", 0.0)
                                                for e in outlook["entities"])

    import fai_bs_engine as bse
    balance_sheet = bse.consolidate([by_code[c] for c in codes], group, {c: ENTITY_SHORT[c] for c in codes})
    hq_code = head_office["header"]["company_code"] if head_office else None
    return {
        "balance_sheet": balance_sheet,
        "outlook": outlook,
        "header": {"group_code": GROUP["code"], "group_name": GROUP["name"], "fiscal_year": h0["fiscal_year"],
                   "period_to": h0["period_to"], "budget_version": h0["budget_version"], "currency": "AED",
                   "generated_at": now(), "status": "Draft - pending Group Finance Manager review",
                   "override_by": override_by, "open_items": [d["id"] for d in open_items],
                   "data_notice": "SYNTHETIC DEMO DATA - fictional companies",
                   "sources": {str(c): {"report_version": by_code[c]["header"]["report_version"],
                                        "approved_by": by_code[c]["header"]["approved_by"],
                                        "approved_at": by_code[c]["header"]["approved_at"],
                                        "run_id": by_code[c]["header"]["run_id"]} for c in sub_codes},
                   "head_office": None if not head_office else {
                       "code": hq_code, "name": head_office["header"]["company_name"],
                       "checks": head_office["checks"], "forecast_method": head_office["forecast"]["method"],
                       "reasons": head_office["fm_reasons"]},
                   "assumptions": ["Intercompany goods are assumed sold on to third parties within the period, "
                                   "so no unrealised profit in inventory is eliminated.",
                                   "Group materiality: variance above AED 75,000 and above 5% (unrounded); unbudgeted lines above AED 75,000. Subsidiary reports use AED 50,000 and 5%."]
                   + (["Head office (1000): books kept by Group Finance and read directly. Its dividend income from "
                       "the subsidiaries is below operating profit and eliminated; its investment in the "
                       "subsidiaries is eliminated against their share capital."] if head_office else [])},
        "pnl": {"entities": {str(c): {k: {kk: round(vv, 2) for kk, vv in v.items()} for k, v in ent[c].items()}
                             for c in codes},
                "eliminations": {k: {kk: round(vv, 2) for kk, vv in v.items()} for k, v in elim.items()},
                "group": group, "gp_margin_pct": gm},
        "contribution": contribution,
        "elimination_entries": elim_entries,
        "ic_reconciliation": [{k: v for k, v in pr.items() if k != "unmatched_invoices"} for pr in review_res["ic_pairs"]],
        "revenue_by_entity_category": cats,
        "ga_by_group_account": ga_rows,
        "unmapped_accounts": unmapped,
        "new_skus": [{"entity": c, "entity_name": ENTITY_SHORT[c], "id": a["id"], "item": a["label"], "actual": a["actual"]}
                     for c in codes for a in by_code[c].get("always_explain", []) if a["reason"].startswith("new")],
        "payroll_by_entity": pay,
        "drivers": {"revenue": top_skus("revenue"), "gross_profit": top_skus("gross_profit")},
        "materiality": {"pct": MAT_PCT, "aed": MAT_AED, "top_n": TOP_N},
        "review": {"status": review_res["status"], "checks": review_res["checks"],
                   "discrepancies": review_res["discrepancies"],
                   "resolution_log": review_res.get("resolution_log", [])},
    }


if __name__ == "__main__":
    import sys
    pk = [json.loads(Path(p).read_text()) for p in sys.argv[1:-1]]
    r = review(pk, load_mapping(sys.argv[-1]))
    print(json.dumps({k: r[k] for k in ("status", "checks")}, indent=1))
    for d in r["discrepancies"]:
        print(d["id"], d["entity"], d["title"], "|", d["detail"])
