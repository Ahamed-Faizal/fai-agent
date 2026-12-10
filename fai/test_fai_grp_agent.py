"""Test log for FAI Grp. Agent (review, query emails, consolidation).

Run:  python test_fai_grp_agent.py
"""
import copy
import json
from pathlib import Path

import fai_commentary_check as chk
import fai_grp_engine as grp
import fai_grp_prompt as gpp
import fai_workflow as wf
import scenario_month_end as sc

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


DDF, MSF1, REV1, EMAILS, BLOCKED = sc.round1()
MSF2, REV2, CONS = sc.round2(DDF, REV1)
MAP = sc.MAPPING


def cats(rev):
    return sorted(d["category"] for d in rev["discrepancies"])


# ------------------------------------------------------------- standard cases
@case("Round 1 finds exactly the 4 planted issues at Mirage Sips", "Standard")
def _():
    assert cats(REV1) == ["Account mapping", "Commentary", "Intercompany", "Report integrity"], cats(REV1)
    assert {d["entity"] for d in REV1["discrepancies"]} == {1200}


@case("IC mismatch pinpoints invoice SI-1100-2610017 for AED 45,000", "Standard")
def _():
    d = next(d for d in REV1["discrepancies"] if d["category"] == "Intercompany")
    assert "SI-1100-2610017" in d["detail"] and d["amounts"]["difference"] == 45000.0


@case("Payroll override of AED 12,000 is caught and linked to the audit log", "Standard")
def _():
    d = next(d for d in REV1["discrepancies"] if d["category"] == "Report integrity")
    assert abs(d["amounts"]["difference"]) == 12000.0 and "manual edit" in d["detail"]


@case("Consolidation is blocked while discrepancies are open", "Standard")
def _():
    assert BLOCKED and "blocked" in BLOCKED


@case("Query email lists all 4 items and waits for Group FM approval", "Standard")
def _():
    drafts = grp.draft_emails(REV1, sc.PERIOD)
    assert len(drafts) == 1 and len(drafts[0]["discrepancy_ids"]) == 4
    assert drafts[0]["status"].startswith("Draft")
    assert EMAILS[0]["status"].startswith("Approved") and EMAILS[0]["approved_by"]


@case("Group FM override consolidates with open items noted", "Standard")
def _():
    c = grp.consolidate([DDF, MSF1], MAP, REV1, override_by="Group Finance Manager")
    assert c["header"]["override_by"] and len(c["header"]["open_items"]) == 4
    assert c["unmapped_accounts"] and c["unmapped_accounts"][0]["gl_account"] == "71190"


@case("Round 2 is clean and all 4 issues are marked resolved", "Standard")
def _():
    assert REV2["status"] == "Clean"
    assert all(r["status"] == "Resolved" for r in REV2["resolution_log"]) and len(REV2["resolution_log"]) == 4


@case("Group revenue = entities less IC elimination; op. result = sum of entities", "Standard")
def _():
    g, e = CONS["pnl"]["group"], CONS["pnl"]["entities"]
    rev = e["1100"]["revenue"]["actual"] + e["1200"]["revenue"]["actual"] - 450000
    assert abs(g["revenue"]["actual"] - rev) < 1
    op = e["1100"]["operating_result"]["actual"] + e["1200"]["operating_result"]["actual"] + \
        e["1000"]["operating_result"]["actual"]          # head-office costs are part of group operating profit
    assert abs(g["operating_result"]["actual"] - op) < 1 and e["1000"]["revenue"]["actual"] == 0


@case("Group G&A by group account adds back to entity totals (actual and budget)", "Standard")
def _():
    tot_a = sum(x["actual"] for x in CONS["ga_by_group_account"])
    tot_b = sum(x["budget"] for x in CONS["ga_by_group_account"])
    g = CONS["pnl"]["group"]["ga_expenses"]
    assert abs(tot_a - g["actual"]) < 1 and abs(tot_b - g["budget"]) < 1
    assert not CONS["unmapped_accounts"]


@case("IC reconciliation is nil after resubmission", "Standard")
def _():
    p = CONS["ic_reconciliation"][0]
    assert p["difference"] == 0 and p["balance_difference"] == 0


@case("Group commentary passes the number check", "Standard")
def _():
    com = json.loads((sc.ROOT / "commentary" / "FCG_1000_FY2026_P10.commentary.json").read_text())
    r = chk.check_numbers(com, gpp.build_payload(CONS))
    assert r["status"] == "PASS", r["errors"][:3]


@case("Group materiality is 5% and AED 75k: Vehicle & Fleet (AED 68k) not material", "Standard")
def _():
    assert grp.MAT_AED == 75_000 and grp.MAT_PCT == 0.05
    mat = {x["name"] for x in CONS["ga_by_group_account"] if x["material"]}
    assert mat == {"Repairs & Maintenance", "Marketing & Advertising", "Utilities", "Professional Fees"}, mat


# ---------------------------------------------------------- challenging cases
@case("Unapproved package -> G1 fails", "Challenging")
def _():
    m = copy.deepcopy(MSF2)
    m["header"]["status"] = "Pending approval"
    r = grp.review([DDF, m], MAP)
    assert any(c["id"] == "G1" and c["status"] == "FAIL" for c in r["checks"])


@case("Different reporting period -> G2 fails", "Challenging")
def _():
    m = copy.deepcopy(MSF2)
    m["header"]["period_to"] = 9
    r = grp.review([DDF, m], MAP)
    assert any(c["id"] == "G2" and c["status"] == "FAIL" for c in r["checks"])


@case("Balance mismatch only (amounts agree) -> G6 fails", "Challenging")
def _():
    m = copy.deepcopy(MSF2)
    m["intercompany"][0]["open_balance"] -= 10000
    r = grp.review([DDF, m], MAP)
    d = [x for x in r["discrepancies"] if x["category"] == "Intercompany"]
    assert d and d[0]["amounts"]["balance_difference"] == 10000.0


@case("New unmapped account at Dune & Date Foods -> G5 fails for 1100", "Challenging")
def _():
    d = copy.deepcopy(DDF)
    d["ga_by_account"][0]["gl_account"] = "619999"
    r = grp.review([d, MSF2], MAP)
    assert any(x["category"] == "Account mapping" and x["entity"] == 1100 for x in r["discrepancies"])


@case("Number changed in commentary after approval -> G4 fails", "Challenging")
def _():
    d = copy.deepcopy(DDF)
    km = d["commentary"]["executive_summary"]["key_messages"]
    km[0] = km[0].replace("AED 1.47m", "AED 1.57m")
    r = grp.review([d, MSF2], MAP)
    assert any(x["category"] == "Commentary" for x in r["discrepancies"])


@case("'Operating result ahead of budget' when behind -> G4 fails", "Challenging")
def _():
    d = copy.deepcopy(DDF)
    d["commentary"]["executive_summary"]["headline"] = "Operating result is AED 6.97m, ahead of budget."
    r = grp.review([d, MSF2], MAP)
    assert any(x["title"] == "Commentary contradicts the numbers" for x in r["discrepancies"])


@case("Third rejection escalates to the Group Finance Manager", "Challenging")
def _():
    p = copy.deepcopy(MSF2)
    for i in range(3):
        p["header"]["status"] = "Pending approval"
        p = wf.reject(p, "Finance Manager, Mirage Sips", f"round {i + 1}")
    assert p["header"]["status"].startswith("Escalated")


@case("Approving a pack that is not pending approval is refused", "Challenging")
def _():
    try:
        wf.approve(copy.deepcopy(MSF2), "someone")
    except ValueError:
        return
    raise AssertionError("approval of an already-approved pack was accepted")


@case("Live run 10 Dec: a headline whose second clause is about revenue is not a contradiction", "Challenging")
def _():
    ddf2 = copy.deepcopy(DDF)
    ddf2["commentary"]["executive_summary"]["headline"] = (
        "Operating profit AED 1.61m behind budget at AED 6.97m: higher rice purchase costs outweighed revenue "
        "AED 1.47m ahead of budget.")
    r = grp.review([ddf2, MSF2], MAP)
    assert not any(x["title"] == "Commentary contradicts the numbers" and x["entity"] == 1100
                   for x in r["discrepancies"]), r["discrepancies"]


if __name__ == "__main__":
    w = max(len(r[1]) for r in results)
    for kind, name, status, detail in results:
        print(f"[{status}] {kind:<11} {name:<{w}} {detail}")
    n_pass = sum(r[2] == "PASS" for r in results)
    print(f"\n{n_pass}/{len(results)} passed")
    Path("out/test_log_grp.json").write_text(json.dumps(
        [dict(zip(["type", "case", "result", "detail"], r)) for r in results], indent=2))
