"""
FAI pipeline - the steps the web app calls, kept free of any UI code so they can be tested.

FAI Sub. Agent : prepare_sub -> write commentary (live Claude or demo) -> submit -> FM approve / reject
FAI Grp. Agent : group_review -> query emails -> (resubmission) -> consolidate -> group commentary -> reports
"""
from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path

import fai_backtest as bt
import fai_commentary_check as chk
import fai_deck as deck
import fai_forecast as fc
import fai_grp_engine as grp
import fai_grp_prompt as gp
import fai_grp_report as grep_
import fai_llm as llm
import fai_report as rep
import fai_sub_engine as eng
import fai_sub_prompt as sp
import fai_workflow as wf

ROOT = Path(__file__).resolve().parent


def _git_head() -> str:
    """Commit the running code was loaded from. Set once, when this module is imported, so a hosted app that
    pulled new code without restarting still shows the old commit (live run 10 Dec: stale modules)."""
    try:
        import subprocess
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                             text=True, timeout=3)
        return out.stdout.strip() or "unknown"
    except Exception:  # noqa: BLE001 - no git on the host is fine
        return "unknown"


BUILD = _git_head()
DATA = ROOT.parent / "data"
MAPPING_FILE = DATA / "FCG_1000_Group_GL_Mapping.xlsx"
PERIOD = "YTD Oct-2026 (P10)"
PERIOD_SHORT = "Oct-2026"

ENTITIES = {
    1100: {"name": "Dune & Date Foods LLC", "short": "Dune & Date Foods",
           "fm": "Finance Manager, Dune & Date Foods",
           "versions": {1: {"extract": "DDF_1100_ERP_Extract_FY2026_P10.xlsx",
                            "assumptions": "DDF_1100_FY2026_P10.assumptions.json",
                            "demo_commentary": "DDF_1100_FY2026_P10.commentary.json",
                            "label": "Month-end extract"}}},
    1200: {"name": "Mirage Sips FZE", "short": "Mirage Sips",
           "fm": "Finance Manager, Mirage Sips",
           "versions": {1: {"extract": "MSF_1200_ERP_Extract_FY2026_P10.xlsx",
                            "assumptions": "MSF_1200_FY2026_P10.assumptions.json",
                            "demo_commentary": "MSF_1200_FY2026_P10.commentary.json",
                            "label": "Month-end extract (first submission)"},
                        2: {"extract": "MSF_1200_ERP_Extract_FY2026_P10_v2.xlsx",
                            "assumptions": "MSF_1200_FY2026_P10_v2.assumptions.json",
                            "demo_commentary": "MSF_1200_FY2026_P10_v2.commentary.json",
                            "label": "Corrected extract (resubmission)"}}},
}
GROUP = {"code": 1000, "name": "Falcon Crest Group", "fm": "Group Finance Manager, Falcon Crest Group",
         "demo_commentary": "FCG_1000_FY2026_P10.commentary.json"}


def plain(obj):
    return json.loads(json.dumps(obj, default=float))


def mapping():
    return grp.load_mapping(MAPPING_FILE)


def demo_assumptions(code: int, version: int) -> dict:
    return json.loads((ROOT / "assumptions" / ENTITIES[code]["versions"][version]["assumptions"]).read_text())


def demo_commentary(code: int | None, version: int = 1) -> dict:
    name = GROUP["demo_commentary"] if code is None else ENTITIES[code]["versions"][version]["demo_commentary"]
    return json.loads((ROOT / "commentary" / name).read_text())


def demo_summary_ar(code: int | None) -> dict | None:
    """Pre-written Arabic executive summary for demo mode (checked against the demo English like a live one)."""
    name = (GROUP["demo_commentary"] if code is None else ENTITIES[code]["versions"][1]["demo_commentary"])
    f = ROOT / "commentary" / name.replace(".commentary.json", ".summary_ar.json")
    return json.loads(f.read_text()) if f.exists() else None


def arabic_summary(commentary: dict, client=None, model: str = llm.DEFAULT_MODEL, demo: dict | None = None) -> dict:
    """Arabic translation of the checked English executive summary; numbers must match the English exactly."""
    import fai_arabic
    return fai_arabic.translate(client, commentary["executive_summary"], model=model, demo=demo)


def _known_ids(extract) -> set:
    d = eng.load_extract(extract)
    return (set(d["REV_COGS_SKU"].SKU_CODE) | set(d["GA_EXP_NATURE"].GL_ACCOUNT.astype(str))
            | set(d["PAYROLL_DEPT"].COST_CENTER))


# ---------------------------------------------------------------- Finance Manager reasons (before Claude writes)
# Forecast methods a Finance Manager can pick in the app without extra parameters, by kind of item. A method with
# parameters (for example "budget volume +5%") comes from the Finance Manager's assumptions file and is kept as is.
METHOD_CHOICES = {"sku": ["trend", "run_rate", "zero"], "ga": ["trend", "budget", "one_off_budget", "zero"],
                  "payroll": ["current", "no_overtime"]}
AREA_LABEL = {"sku": "Revenue & gross profit", "ga": "G&A", "payroll": "Payroll"}


def _aed(x: float) -> str:
    x = abs(x)
    return f"AED {x / 1e6:.2f}m" if x >= 1e6 else f"AED {x / 1e3:.0f}k"


def reasons_request(extract, assumptions_file: dict | None = None) -> dict:
    """What FAI asks the Finance Manager before Claude writes anything: every top driver and every
    always-explain item (new, discontinued, unbudgeted), plus any item the Finance Manager already has a forecast
    assumption for. Each row is prefilled from assumptions_file (in the demo: the synthetic Finance Manager's
    sample answers). Returns {'blocked', 'rows', 'sensitivity'}; rows keep the order a reader expects."""
    res = eng.run(extract)
    if res["header"]["status"].startswith("Blocked"):
        return {"blocked": True, "rows": [], "sensitivity": None}
    d = eng.load_extract(extract)
    sku_ids = set(d["REV_COGS_SKU"].SKU_CODE)
    ga_lab = {g["gl_account"]: g["description"] for g in res["ga_by_account"]}
    pay_lab = {x["cost_center"]: x["department"] for x in res["payroll_by_dept"]}
    sku_lab = {x["sku_code"]: x["description"] for x in res["revenue_by_sku"]}
    j = assumptions_file or {"assumptions": {}}
    rows: dict = {}

    def area_of(i):
        return "sku" if i in sku_ids else ("ga" if i in ga_lab else ("payroll" if i in pay_lab else None))

    def add(i, label, why):
        r = rows.setdefault(i, {"id": i, "area": area_of(i), "item": label, "why": []})
        if why not in r["why"]:
            r["why"].append(why)

    for key, lab in (("revenue_by_sku", "Revenue"), ("gross_profit_by_sku", "Gross profit"),
                     ("ga_by_account", "G&A"), ("payroll_by_dept", "Payroll")):
        for t in res["drivers"][key]["top_drivers"]:
            add(t["id"], t["label"], f"{lab} {_aed(t['variance'])} {t['position']}")
    for a in res["always_explain"]:
        add(a["id"], a["label"], a["reason"])
    for k in j.get("assumptions", {}):
        if k not in rows and area_of(k):
            add(k, sku_lab.get(k) or ga_lab.get(k) or pay_lab.get(k) or k, "forecast assumption (no material variance)")
    order = {"sku": 0, "ga": 1, "payroll": 2}
    out = []
    for r in sorted(rows.values(), key=lambda r: order.get(r["area"], 3)):
        given = j.get("assumptions", {}).get(r["id"]) or {}
        a = {k: v for k, v in given.items() if k != "reason"} if given.get("type") else None
        out.append({**r, "why": "; ".join(r["why"]), "assumption": a, "reason": given.get("reason", "")})
    sens = j.get("sensitivity")
    if sens and any(i not in rows and not area_of(i) for i in sens.get("items", [])):
        sens = None
    return {"blocked": False, "rows": out, "sensitivity": sens}


def method_label(a: dict | None, area: str) -> str:
    return fc.describe(a or {"type": "current" if area == "payroll" else "trend"})


def method_options(rows: list) -> dict:
    """{label: assumption} for the method picker: each row's own method (with its parameters) plus the
    parameter-free methods for its kind of item."""
    opts = {}
    for r in rows:
        if r["assumption"]:
            opts[fc.describe(r["assumption"])] = r["assumption"]
        for t in METHOD_CHOICES.get(r["area"], []):
            opts.setdefault(fc.describe({"type": t}), {"type": t})
    return opts


def method_allowed(a: dict, area: str) -> bool:
    return a["type"] in METHOD_CHOICES.get(area, []) or a["type"] in {
        "sku": ("budget_pct", "price_to_budget_from"), "ga": ("budget_plus",),
        "payroll": ("headcount_to_budget_from",)}.get(area, ())


def fm_answers(rows: list, by: str, at: str, sensitivity: dict | None = None) -> dict:
    """The Finance Manager's submitted answers in the assumptions-file shape prepare_sub reads, stamped with who
    submitted them and when."""
    assumptions = {}
    for r in rows:
        a = dict(r["assumption"]) if r.get("assumption") else {}
        if (r.get("reason") or "").strip():
            a["reason"] = r["reason"].strip()
        if a:
            assumptions[r["id"]] = a
    given = sum(1 for r in rows if (r.get("reason") or "").strip())
    return {"assumptions": assumptions, "sensitivity": sensitivity,
            "fm_input": {"by": by, "at": at, "items": len(rows), "reasons_given": given,
                         "methods_given": sum(1 for r in rows if r.get("assumption"))}}


# ---------------------------------------------------------------- FAI Sub. Agent
def prepare_sub(extract, assumptions_file: dict | None, version: int = 1) -> dict:
    """Validate + calculate + forecast + back-test. Returns {'blocked', 'res', 'payload', ...}."""
    res = eng.run(extract)
    res["header"]["report_version"] = version
    if res["header"]["status"].startswith("Blocked"):
        return {"blocked": True, "res": plain(res), "warnings": []}
    warnings = []
    j = assumptions_file or {"assumptions": {}}
    known = _known_ids(extract)
    unknown = [k for k in j.get("assumptions", {}) if k not in known]
    if unknown:
        warnings.append(f"Assumptions ignored for items not in this extract: {', '.join(unknown)}")
    rows = {k: v for k, v in j.get("assumptions", {}).items() if k in known}
    assumptions = {k: v for k, v in rows.items() if v.get("type")}
    reasons = {k: v["reason"] for k, v in rows.items() if v.get("reason")}
    sens = j.get("sensitivity")
    if sens and any(i not in known for i in sens.get("items", [])):
        warnings.append("Sensitivity ignored: it refers to items not in this extract")
        sens = None
    forecast = plain(fc.forecast(extract, assumptions=assumptions, sensitivity=sens))
    try:
        backtest = plain(bt.run(extract))
    except Exception as e:  # back-test needs Jan-Oct actuals; skip if the extract is shorter
        backtest, _ = None, warnings.append(f"Back-test skipped: {e}")
    res = plain(res)
    pkg = copy.deepcopy(res)
    pkg["forecast"] = forecast
    payload = sp.build_payload(pkg, reasons)
    return {"blocked": False, "res": res, "forecast": forecast, "reasons": reasons,
            "payload": payload, "backtest": backtest, "warnings": warnings, "fm_input": j.get("fm_input")}


def sub_commentary(prep: dict, client=None, model: str = llm.DEFAULT_MODEL, demo: dict | None = None,
                   effort: str | None = llm.DEFAULT_EFFORT) -> dict:
    """Live Claude (client given) or the pre-written demo commentary, both through the checker."""
    if client is not None:
        return llm.write_commentary(client, "sub", prep["payload"], chk.check, model=model, effort=effort)
    check = chk.check(demo, prep["payload"])
    return {"status": "PASS" if check["status"] == "PASS" else "needs_person", "commentary": demo,
            "check": check, "calls": []}


def revise_sub(prep: dict, client, model: str = llm.DEFAULT_MODEL, effort: str | None = llm.DEFAULT_EFFORT) -> dict:
    """A person sends the failed draft back to Claude with the checker's findings."""
    prev = prep["commentary_result"]
    return llm.revise(client, "sub", prep["payload"], prev["commentary"], prev["check"], chk.check,
                      model=model, effort=effort, prev_attempts=len(prev.get("calls", [])))


def submit(prep: dict, commentary: dict, carry_audit: list | None = None) -> dict:
    pkg = wf.submit_for_approval(prep["res"], commentary, prep["forecast"], prep["reasons"])
    if carry_audit:  # rejections from earlier versions count towards the 3-rejection escalation
        pkg["audit_log"] = carry_audit + pkg["audit_log"]
    if prep.get("backtest"):
        pkg["backtest"] = prep["backtest"]
    if prep.get("fm_input"):
        pkg["fm_input"] = prep["fm_input"]
    return plain(pkg)


def render_sub(pkg: dict, outdir: Path, pdf: bool = True) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    short = ENTITIES.get(pkg["header"]["company_code"], {}).get("short", pkg["header"]["company_name"])
    base = f"{short} - {{}} {PERIOD_SHORT}"
    html_p = outdir / (base.format("MIS") + ".html")
    html_p.write_text(rep.build(pkg, pkg["commentary"], pkg["commentary_check"], pkg.get("backtest")))
    files = {"mis_html": html_p}
    if pdf:
        try:
            if rep.to_pdf(html_p, html_p.with_suffix(".pdf")):
                files["mis_pdf"] = html_p.with_suffix(".pdf")
        except Exception:
            pass
    pptx_p = outdir / (base.format("BRM") + ".pptx")
    deck.sub_deck(pkg, pkg["commentary"], pptx_p)
    files["brm_pptx"] = pptx_p
    return files


def pack_attachments(files: dict) -> tuple[list[tuple[str, bytes]], str]:
    """What the Finance Manager's approval email carries: the MIS report (PDF, or the HTML when no PDF could be
    made) and the BRM deck (PowerPoint). Returns ([(file name, bytes)], 'MIS report and BRM deck')."""
    att, labels = [], []
    for keys, label in ((("mis_pdf", "mis_html"), "MIS report"), (("brm_pptx",), "BRM deck")):
        f = next((Path(files[k]) for k in keys if files.get(k) and Path(files[k]).exists()), None)
        if f:
            att.append((f.name, f.read_bytes()))
            labels.append(label)
    return att, " and ".join(labels)


# ---------------------------------------------------------------- FAI Grp. Agent
def group_review(packages: list[dict], previous: dict | None = None) -> dict:
    rev = plain(grp.review(packages, mapping()))
    if previous is not None:
        rev["resolution_log"] = grp.resolution_log(previous, rev, {})
    return rev


def query_emails(review: dict) -> list[dict]:
    return grp.draft_emails(review, PERIOD)


def approve_email(email: dict, approver: str | None = None, delivered: dict | None = None) -> dict:
    return grp.approve_email(email, approver or GROUP["fm"], delivered)


def consolidate(packages: list[dict], review: dict, override_by: str | None = None) -> dict:
    return plain(grp.consolidate(packages, mapping(), review, override_by=override_by))


def group_commentary(cons: dict, client=None, model: str = llm.DEFAULT_MODEL, demo: dict | None = None,
                     effort: str | None = llm.DEFAULT_EFFORT) -> dict:
    payload = gp.build_payload(cons)
    if client is not None:
        return llm.write_commentary(client, "grp", payload, chk.check_numbers, model=model, effort=effort)
    check = chk.check_numbers(demo, payload)
    return {"status": "PASS" if check["status"] == "PASS" else "needs_person", "commentary": demo,
            "check": check, "calls": []}


def revise_group(cons: dict, previous: dict, client, model: str = llm.DEFAULT_MODEL,
                 effort: str | None = llm.DEFAULT_EFFORT) -> dict:
    return llm.revise(client, "grp", gp.build_payload(cons), previous["commentary"], previous["check"],
                      chk.check_numbers, model=model, effort=effort, prev_attempts=len(previous.get("calls", [])))


def render_group(cons: dict, com: dict, check: dict, first_review: dict, emails: list, outdir: Path,
                 pdf: bool = True) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    html_p = outdir / f"{GROUP['name']} - Group MIS {PERIOD_SHORT}.html"
    html_p.write_text(grep_.build(cons, com, first_review, emails, check))
    files = {"mis_html": html_p}
    if pdf:
        try:
            if rep.to_pdf(html_p, html_p.with_suffix(".pdf")):
                files["mis_pdf"] = html_p.with_suffix(".pdf")
        except Exception:
            pass
    pptx_p = outdir / f"{GROUP['name']} - Group BRM {PERIOD_SHORT}.pptx"
    deck.group_deck(cons, com, first_review, pptx_p)
    files["brm_pptx"] = pptx_p
    return files


def new_workdir() -> Path:
    return Path(tempfile.mkdtemp(prefix="fai_"))
