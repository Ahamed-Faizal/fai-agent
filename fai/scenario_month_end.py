"""
Month-end demo scenario (synthetic data), end to end:

Round 1
  1. FAI Sub. Agent runs for both subsidiaries and submits checked commentary.
  2. Dune & Date Foods FM approves as-is.
  3. Mirage Sips FM makes two manual edits during review, then approves:
       - types over the HR & Admin payroll figure (+AED 12,000)
       - rewrites key message 1 to say revenue is "slightly ahead of budget"
  4. FAI Grp. Agent reviews both packages -> discrepancies + draft query email.
  5. Group FM approves the email (simulated send).
Round 2
  6. Mirage Sips corrects the ERP (records the missing IC invoice, reclassifies
     Sundry Expenses), re-runs FAI Sub. Agent and re-approves without edits.
  7. FAI Grp. Agent reviews again -> clean -> consolidation.
"""
import json
from pathlib import Path

import fai_forecast as fc
import fai_grp_engine as grp
import fai_sub_engine as eng
import fai_workflow as wf

ROOT = Path(__file__).resolve().parent
DATA = ROOT.parent / "data"
OUT = ROOT / "out" / "scenario"
OUT.mkdir(parents=True, exist_ok=True)
MAPPING = grp.load_mapping(DATA / "FCG_1000_Group_GL_Mapping.xlsx")
COM = {1100: json.loads((ROOT / "commentary" / "DDF_1100_FY2026_P10.commentary.json").read_text()),
       1200: json.loads((ROOT / "commentary" / "MSF_1200_FY2026_P10.commentary.json").read_text())}
PERIOD = "YTD Oct-2026 (P10)"


def save(name, obj):
    (OUT / name).write_text(json.dumps(obj, indent=2, default=str))


COM_V2 = {1200: json.loads((ROOT / "commentary" / "MSF_1200_FY2026_P10_v2.commentary.json").read_text())}


ASSUMPTIONS = {(1100, 1): ROOT / "assumptions" / "DDF_1100_FY2026_P10.assumptions.json",
               (1200, 1): ROOT / "assumptions" / "MSF_1200_FY2026_P10.assumptions.json",
               (1200, 2): ROOT / "assumptions" / "MSF_1200_FY2026_P10_v2.assumptions.json"}


def sub_run(extract, code, version=1):
    """FAI Sub. Agent: engine -> FM answers -> forecast -> commentary -> submit for approval."""
    res = eng.run(extract)
    res["header"]["report_version"] = version
    a, sens, reasons = fc.load_assumptions(ASSUMPTIONS[(code, version)])
    forecast = fc.forecast(extract, assumptions=a, sensitivity=sens)
    return wf.submit_for_approval(res, (COM_V2 if version == 2 else COM)[code], forecast, reasons)


def round1():
    ddf = wf.approve(sub_run(DATA / "DDF_1100_ERP_Extract_FY2026_P10.xlsx", 1100),
                     "Finance Manager, Dune & Date Foods")
    msf = sub_run(DATA / "MSF_1200_ERP_Extract_FY2026_P10.xlsx", 1200)
    hr = next(i for i, d in enumerate(msf["payroll_by_dept"]) if d["cost_center"] == "BV-HR")
    old = msf["payroll_by_dept"][hr]["actual"]
    wf.fm_manual_edit(msf, ["payroll_by_dept", hr, "actual"], round(old + 12000, 2),
                      "Finance Manager, Mirage Sips", "accrual for HR consultant added in the report")
    wf.fm_manual_edit(msf, ["commentary", "executive_summary", "key_messages", 0],
                      "Revenue AED 74.63m, slightly ahead of budget; Karak Chai launch adds AED 1.88m.",
                      "Finance Manager, Mirage Sips", "softened wording")
    msf = wf.approve(msf, "Finance Manager, Mirage Sips")
    save("DDF_1100_v1_approved.json", ddf)
    save("MSF_1200_v1_approved.json", msf)
    rev = grp.review([ddf, msf], MAPPING)
    emails = grp.draft_emails(rev, PERIOD)
    emails = [grp.approve_email(e, "Group Finance Manager, Falcon Crest Group") for e in emails]
    save("group_review_round1.json", rev)
    save("query_emails_round1.json", emails)
    try:
        grp.consolidate([ddf, msf], MAPPING, rev)
        blocked = False
    except PermissionError as e:
        blocked = str(e)
    return ddf, msf, rev, emails, blocked


def round2(ddf, rev1):
    msf = wf.approve(sub_run(DATA / "MSF_1200_ERP_Extract_FY2026_P10_v2.xlsx", 1200, version=2),
                     "Finance Manager, Mirage Sips")
    save("MSF_1200_v2_approved.json", msf)
    rev = grp.review([ddf, msf], MAPPING)
    rev["resolution_log"] = grp.resolution_log(rev1, rev, {1200: "v2 resubmitted and re-approved"})
    save("group_review_round2.json", rev)
    cons = grp.consolidate([ddf, msf], MAPPING, rev)
    save("FCG_1000_consolidation_FY2026_P10.json", cons)
    return msf, rev, cons


if __name__ == "__main__":
    ddf, msf, rev, emails, blocked = round1()
    print("ROUND 1:", rev["status"], "| consolidation blocked:", bool(blocked))
    for c in rev["checks"]:
        print(f"  {c['id']} {c['status']}  {c['check']}")
    for d in rev["discrepancies"]:
        print(f"  {d['id']} [{d['entity_name']}] {d['title']}\n      {d['detail']}")
    print("\nEMAIL DRAFT:\n", emails[0]["subject"], "\n", emails[0]["body"])
    if (DATA / "MSF_1200_ERP_Extract_FY2026_P10_v2.xlsx").exists():
        msf2, rev2, cons = round2(ddf, rev)
        print("\nROUND 2:", rev2["status"])
        for r in rev2["resolution_log"]:
            print("  ", r["id"], r["title"], "->", r["status"])
        g = cons["pnl"]["group"]
        for k, v in g.items():
            print(f"  {k:18} {v['actual']:>16,.2f} {v['budget']:>16,.2f} {v['variance']:>14,.2f}")
